import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SH = shutil.which("sh")
# On Windows a bare "bash" may be WSL, so use the one next to sh.
BASH = SH and shutil.which("bash", path=str(Path(SH).parent))
A, B, C = "a" * 32, "b" * 32, "c" * 32

FAKE_CC_CLIP = """#!/bin/sh
printf '%s %s max=%s fetch=%s\\n' "$(basename "$CC_CLIP_TOKEN_DIR")" "$*" \\
    "${CC_CLIP_MAX_IMAGE_MB:-}" "${CC_CLIP_FETCH_TIMEOUT_MS:-}" >> "$FAKE_LOG/cc-clip"
age=$(cat "$CC_CLIP_TOKEN_DIR/age" 2>/dev/null)
if [ "$1" = paste-age ]; then
    case "$age" in
        dead) exit 11 ;;
        hang) sleep "$((CC_CLIP_FETCH_TIMEOUT_MS / 1000)).$((CC_CLIP_FETCH_TIMEOUT_MS % 1000))"; exit 13 ;;
        *) printf '%s\\n' "$age"; exit 0 ;;
    esac
fi
if [ -e "$CC_CLIP_TOKEN_DIR/exit" ]; then
    echo 'cc-clip: bad #(touch pwned) 100%' >&2
    exit "$(cat "$CC_CLIP_TOKEN_DIR/exit")"
fi
printf '/images/%s.png\\n' "$(basename "$CC_CLIP_TOKEN_DIR")"
"""
FAKE_TMUX = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_LOG/tmux"
"""


@unittest.skipUnless(BASH, "requires bash")
class PasteSelectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / "base"
        self.log = self.root / "log"
        self.proc = self.root / "proc"
        for path in [self.base, self.log, self.proc / "42", self.root / "bin"]:
            path.mkdir(parents=True)
        self.executable(self.base / "cc-clip", FAKE_CC_CLIP)
        self.executable(self.root / "bin/tmux", FAKE_TMUX)

    def executable(self, path, text):
        path.write_bytes(text.encode())
        path.chmod(0o755)

    def pc(self, client_id, age, ip="", port=18339, exit_code=None):
        path = self.base / "clients" / client_id
        path.mkdir(parents=True)
        files = {"port": port, "session.token": "secret", "name": "PC", "ip": ip, "age": age}
        if exit_code is not None:
            files["exit"] = exit_code
        for name, value in files.items():
            (path / name).write_bytes(f"{value}\n".encode())

    def terminal(self, *entries):
        (self.proc / "42/environ").write_bytes(b"".join(e.encode() + b"\0" for e in entries))

    def terminal_ip(self, ip):
        self.terminal("HOME=/home/me", f"SSH_CONNECTION={ip} 50000 10.0.0.1 22")

    def press(self, *extra):
        env = {
            **os.environ,
            "PATH": os.pathsep.join(
                [str(self.root / "bin"), str(Path(BASH).parent), os.environ["PATH"]]
            ),
            "TMUX_IMAGE_PASTE_DIR": self.base.as_posix(),
            "TMUX_IMAGE_PASTE_PROC": self.proc.as_posix(),
            "FAKE_LOG": self.log.as_posix(),
        }
        args = extra or ("F12", "42")
        self.result = subprocess.run(
            [BASH, (ROOT / "src/tmux-image-paste").as_posix(), "/tmp/sock", "%1", *args],
            env=env,
            cwd=self.root,
            capture_output=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(self.result.stderr, b"")

    def calls(self, name):
        path = self.log / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def assert_pasted_from(self, client_id):
        buffers = [line for line in self.calls("tmux") if "set-buffer" in line]
        self.assertEqual(len(buffers), 1, self.calls("tmux"))
        self.assertTrue(buffers[0].endswith(f"-- /images/{client_id}.png"), buffers)
        self.assertTrue(any("paste-buffer -p -d" in line for line in self.calls("tmux")))
        pasted = [line for line in self.calls("cc-clip") if " paste --port" in line]
        self.assertEqual([line.split()[0] for line in pasted], [client_id])

    def assert_only_message(self, text):
        self.assertFalse([line for line in self.calls("cc-clip") if " paste --port" in line])
        self.assert_message(text)

    def assert_message(self, text):
        calls = self.calls("tmux")
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("display-message", calls[0])
        self.assertIn(text, calls[0])

    def test_single_pc_is_used_whatever_its_age(self):
        for age in ["9000", "none", "dead"]:
            with self.subTest(age=age):
                shutil.rmtree(self.base / "clients", ignore_errors=True)
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.pc(A, age, port=18345)
                self.press()
                self.assert_pasted_from(A)
                self.assertEqual(
                    self.calls("cc-clip"), [f"{A} paste --port 18345 max=50 fetch=30000"]
                )

    def test_the_pc_that_pressed_the_key_is_used(self):
        for other in ["none", "9000", "3001"]:
            with self.subTest(other=other):
                shutil.rmtree(self.base / "clients", ignore_errors=True)
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.pc(A, other)
                self.pc(B, "120")
                self.press()
                self.assert_pasted_from(B)

    def test_a_working_key_record_beats_the_ip(self):
        self.pc(A, "9000", ip="10.0.0.5")
        self.pc(B, "120", ip="10.0.0.6")
        self.terminal_ip("10.0.0.5")
        self.press()
        self.assert_pasted_from(B)

    def test_simultaneous_presses_are_resolved_by_ip(self):
        self.pc(A, "120", ip="10.0.0.5")
        self.pc(B, "300", ip="10.0.0.6")
        self.terminal_ip("10.0.0.6")
        self.press()
        self.assert_pasted_from(B)

    def test_simultaneous_presses_without_an_ip_paste_nothing(self):
        self.pc(A, "120", ip="10.0.0.5")
        self.pc(B, "300", ip="10.0.0.6")
        self.press()
        self.assert_only_message("거의 동시에")

    def test_same_ip_pastes_nothing(self):
        self.pc(A, "120", ip="10.0.0.5")
        self.pc(B, "300", ip="10.0.0.5")
        self.terminal_ip("10.0.0.5")
        self.press()
        self.assert_only_message("붙여넣지 않았습니다")

    def test_ip_is_used_when_no_key_was_recorded(self):
        self.pc(A, "none", ip="10.0.0.5")
        self.pc(B, "none", ip="fe80::1")
        self.terminal_ip("fe80::1")
        self.press()
        self.assert_pasted_from(B)

    def test_unknown_client_pastes_nothing(self):
        for args in [("F12", "42"), ("F12", ""), ("F12",), ("F12", "../42")]:
            with self.subTest(args=args):
                shutil.rmtree(self.base / "clients", ignore_errors=True)
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.pc(A, "none", ip="")
                self.pc(B, "none", ip="10.0.0.6")
                self.press(*args)
                self.assert_only_message("붙여넣지 않았습니다")

    def test_environment_inherited_from_another_tmux_is_not_trusted(self):
        self.pc(A, "none", ip="10.0.0.5")
        self.pc(B, "none", ip="10.0.0.6")
        self.terminal("SSH_CONNECTION=10.0.0.5 1 10.0.0.1 22", "TMUX_PANE=%3")
        self.press()
        self.assert_only_message("붙여넣지 않았습니다")

    def test_dead_tunnel_leaves_the_other_pc_only_with_evidence(self):
        cases = [
            ("120", "", A),
            ("none", "10.0.0.5", A),
            ("none", "", None),
            ("9000", "10.0.0.9", None),
            # The terminal belongs to the PC that cannot answer.
            ("120", "10.0.0.6", None),
        ]
        for age, ip, expected in cases:
            with self.subTest(age=age, ip=ip):
                shutil.rmtree(self.base / "clients", ignore_errors=True)
                shutil.rmtree(self.log)
                self.log.mkdir()
                self.pc(A, age, ip="10.0.0.5")
                self.pc(B, "dead", ip="10.0.0.6")
                self.terminal_ip(ip) if ip else self.terminal()
                self.press()
                if expected:
                    self.assert_pasted_from(expected)
                else:
                    self.assert_only_message("붙여넣지 않았습니다")

    def test_disconnected_pc_found_by_ip_is_reported(self):
        self.pc(A, "none", ip="10.0.0.5")
        self.pc(B, "dead", ip="10.0.0.6")
        self.terminal_ip("10.0.0.6")
        self.press()
        self.assert_only_message("연결이 끊겨")

    def test_dead_tunnels_are_queried_in_parallel(self):
        self.pc(A, "120")
        for index in range(6):
            self.pc(f"{index:032x}", "hang")
        start = time.monotonic()
        self.press()
        self.assertLess(time.monotonic() - start, 6)
        self.assert_pasted_from(A)

    def test_no_image_sends_the_original_key(self):
        self.pc(A, "120", exit_code=10)
        self.pc(B, "none")
        self.press()
        self.assertEqual(self.calls("tmux"), ["-S /tmp/sock send-keys -t %1 F12"])

    def test_failure_text_cannot_run_tmux_formats(self):
        self.pc(A, "120", exit_code=13)
        self.press()
        self.assert_message("이미지를 가져오지 못했습니다")
        self.assertNotIn("#", self.calls("tmux")[0])
        self.assertEqual(self.calls("tmux")[0].count("%"), 1)  # the pane id
        # A failing run-shell command would cover the pane with its own output.
        self.assertEqual((self.result.returncode, self.result.stdout), (0, b""))

    def test_no_registered_pc_is_reported(self):
        self.press()
        self.assert_only_message("연결된 PC가 없습니다")

    def test_single_pc_layout_of_older_installers_still_works(self):
        (self.base / "port").write_bytes(b"18350\n")
        token = self.base / "state/home/.cache/cc-clip"
        token.mkdir(parents=True)
        self.press()
        self.assertEqual(self.calls("cc-clip"), ["cc-clip paste --port 18350 max=50 fetch=30000"])

    def test_tmux_passes_the_client_process(self):
        for line in (ROOT / "src/tmux.conf").read_text().splitlines():
            self.assertTrue(line.endswith('"#{socket_path}" "#{pane_id}" F12 "#{client_pid}"\''))


if __name__ == "__main__":
    unittest.main()
