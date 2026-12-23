import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from desktop import remote

ROOT = Path(__file__).resolve().parents[1]
LINE = "source-file ~/.local/share/tmux-image-paste/tmux.conf"
OH_MY_TMUX = "# : << 'EOF'\n# Oh my tmux!\nset -g mouse on\n# EOF\n#\n# \"$@\"\n"
A, B = "a" * 32, "b" * 32
TOKEN = "0123456789abcdef" * 4
SHELLS = [path for path in map(shutil.which, ["sh", "dash"]) if path]

FAKE_TMUX = """#!/bin/sh
if (: >&9) 2>/dev/null; then echo 'lock leaked' >> "$HOME/tmux.log"; fi
printf '%s\\n' "$*" >> "$HOME/tmux.log"
case "$1" in
    list-sessions) [ -e "$HOME/tmux-running" ] ;;
    list-keys) cat "$HOME/tmux-keys" 2>/dev/null ;;
esac
"""
FAKE_CC_CLIP = """#!/bin/sh
printf '%s %s\\n' "$(cat "$CC_CLIP_TOKEN_DIR/session.token")" "$*" >> "$HOME/cc-clip.log"
cat "$HOME/identity"
"""


@unittest.skipUnless(SHELLS, "requires a POSIX shell")
class RemoteTests(unittest.TestCase):
    shell_path = SHELLS[0] if SHELLS else None

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.base = self.home / remote.REMOTE
        self.config = self.home / ".config/tmux/tmux.conf"
        self.config.parent.mkdir(parents=True)
        # Fakes keep a developer's own tmux untouched.
        self.executable(self.home / "fake/tmux", FAKE_TMUX)
        if not shutil.which("flock"):
            self.executable(self.home / "fake/flock", "#!/bin/sh\nexit 0\n")

    def executable(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        path.chmod(0o755)

    def run_script(self, script, **extra):
        env = {
            **os.environ,
            "HOME": self.home.as_posix(),
            "TMUX_TMPDIR": self.home.as_posix(),
            "PATH": os.pathsep.join(
                [str(self.home / "fake"), str(Path(SHELLS[0]).parent), os.environ["PATH"]]
            ),
        }
        for name in ["XDG_CONFIG_HOME", "TMUX", "SSH_CONNECTION"]:
            env.pop(name, None)
        return subprocess.run(
            [self.shell_path, "-s"],
            input=script.encode(),
            env={**env, **extra},
            capture_output=True,
            check=False,
            timeout=60,
        )

    def output(self, script, **extra):
        result = self.run_script(script, **extra)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return remote.parse_probe(result.stdout.decode())

    def upload(self, content="new"):
        path = self.output(remote.prepare_script())["upload"]
        self.assertTrue(path.startswith("/"))
        target = next(self.base.glob("upload.*"))
        for name in ["cc-clip", "tmux-image-paste", "tmux.conf"]:
            (target / name).write_bytes(f"{content}\n".encode())
        return path

    def install(self, version="0.3.0", content="new"):
        return self.output(remote.install_script(version, self.upload(content)))

    def register(self, client_id, port=18339, name="PC", token=TOKEN, ip="10.0.0.5"):
        self.output(
            remote.register_script(client_id, name, port, token),
            SSH_CONNECTION=f"{ip} 50000 10.0.0.1 22",
        )

    def tmux_log(self):
        path = self.home / "tmux.log"
        return path.read_text().splitlines() if path.exists() else []

    # probe

    def test_probe_reports_the_server(self):
        self.install()
        found = self.output("printf 'Welcome! no newline'\n" + remote.probe_script())
        self.assertTrue(found["os"])
        self.assertTrue(found["arch"])
        self.assertTrue(found["tmux"].endswith("/fake/tmux"))
        self.assertTrue(found["uid"].isdigit())
        self.assertEqual(found["version"], "0.3.0")
        self.assertEqual(found["f12"], "")

    def test_probe_reports_only_foreign_f12_bindings(self):
        keys = self.home / "tmux-keys"
        ours = "bind-key -T root F12 run-shell -b '$HOME/.local/share/tmux-image-paste/tmux-image-paste'"
        foreign = "bind-key    -T root         F12                 select-window -t =1"
        other = "bind-key -T root F1 display-message F12\n"
        for text, expected in [(ours, ""), (foreign, foreign), (other, "")]:
            keys.write_bytes((other + text + "\n").encode())
            self.assertEqual(self.output(remote.probe_script())["f12"], expected)

    def test_probe_without_tmux_or_installation(self):
        found = remote.parse_probe("os=Linux\ntmux=\n")
        self.assertEqual((found["tmux"], found["version"], found["machine_id"]), ("", "", ""))

    def test_login_banner_is_ignored(self):
        text = "Welcome = home\r\nos=fake\nload: a=b\n\nos=Linux\r\narch=x86_64\nf12=bind a=b\n"
        found = remote.parse_probe(text)
        self.assertEqual((found["os"], found["arch"]), ("Linux", "x86_64"))
        self.assertEqual(found["f12"], "bind a=b")
        self.assertFalse({"Welcome ", "load: a"} & set(found))

    def test_tmux_installed_by_nix_is_found(self):
        self.executable(self.home / ".nix-profile/bin/tmux", "#!/bin/sh\n")
        result = self.run_script(f"PATH=/usr/bin:/bin; {remote.REMOTE_PATH}\ncommand -v tmux\n")
        self.assertIn(b"tmux", result.stdout)

    # install

    def test_install_puts_files_in_place(self):
        (self.base / "state/home/.cache/cc-clip").mkdir(parents=True)
        (self.base / "port").write_bytes(b"18339\n")
        self.assertEqual(self.install()["version"], "0.3.0")
        for name in ["cc-clip", "tmux-image-paste", "tmux.conf"]:
            self.assertEqual((self.base / name).read_text(), "new\n")
        self.assertEqual((self.base / "version").read_text(), "0.3.0\n")
        self.assertFalse((self.base / "state").exists())
        self.assertFalse((self.base / "port").exists())
        self.assertFalse(list(self.base.glob("upload.*")))
        if os.name == "posix":
            self.assertEqual((self.base / "cc-clip").stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.base.stat().st_mode & 0o777, 0o700)

    def test_newer_components_are_kept(self):
        self.install("0.10.0", "newer")
        for version in ["0.9.9", "0.3.0", "0.10"]:
            expected = "0.10.0" if version != "0.10" else "0.10"
            content = "newer" if version != "0.10" else "same"
            self.assertEqual(self.install(version, "same")["version"], expected)
            self.assertEqual((self.base / "cc-clip").read_text(), f"{content}\n")
        self.assertFalse(list(self.base.glob("upload.*")))

    def test_incomplete_upload_changes_nothing(self):
        self.install("0.3.0", "old")
        path = self.upload()
        (next(self.base.glob("upload.*")) / "tmux.conf").unlink()
        self.assertNotEqual(self.run_script(remote.install_script("0.4.0", path)).returncode, 0)
        self.assertEqual((self.base / "cc-clip").read_text(), "old\n")
        self.assertEqual((self.base / "version").read_text(), "0.3.0\n")

    def test_upload_outside_the_folder_is_rejected(self):
        victim = self.home / "victim"
        victim.mkdir()
        script = remote.install_script("0.3.0", victim.as_posix())
        self.assertNotEqual(self.run_script(script).returncode, 0)
        self.assertTrue(victim.exists())

    def test_running_tmux_is_updated_without_holding_the_lock(self):
        (self.home / "tmux-running").touch()
        self.install()
        self.assertTrue(any(line.startswith("source-file ") for line in self.tmux_log()))
        self.assertNotIn("lock leaked", self.tmux_log())

    @unittest.skipUnless(shutil.which("flock"), "requires flock")
    def test_install_waits_for_the_lock(self):
        path = self.upload()
        holder = subprocess.Popen(
            ["flock", str(self.base / "lock"), "sh", "-c", "echo ready; sleep 1; echo done"],
            stdout=subprocess.PIPE,
        )
        self.addCleanup(holder.stdout.close)
        holder.stdout.readline()
        self.output(remote.install_script("0.3.0", path))
        self.assertIsNotNone(holder.poll())

    # tmux configuration

    def test_plain_configuration_gets_the_line_at_the_end(self):
        self.config.write_bytes(b"set -g mouse on\n")
        self.install()
        self.assertEqual(self.config.read_text(), f"set -g mouse on\n\n{LINE}\n")
        self.assertEqual((self.base / "tmux.conf.before").read_text(), "set -g mouse on\n")

    def test_oh_my_tmux_main_file_is_not_modified(self):
        self.config.write_bytes(OH_MY_TMUX.encode())
        self.install()
        self.assertEqual(self.config.read_text(), OH_MY_TMUX)

    def test_oh_my_tmux_local_file_keeps_its_shell_section_last(self):
        self.config.write_bytes(OH_MY_TMUX.encode())
        local = self.config.with_name("tmux.conf.local")
        local.write_bytes(OH_MY_TMUX.encode())
        self.install()
        first, rest = OH_MY_TMUX.split("\n", 1)
        self.assertEqual(local.read_text(), f"{first}\n{LINE}\n{rest}")
        self.install()
        self.assertEqual(local.read_text().count(LINE), 1)
        self.output(remote.uninstall_script(A))
        self.assertEqual(local.read_text(), OH_MY_TMUX)
        self.assertEqual(self.config.read_text(), OH_MY_TMUX)

    # clients

    def test_registration_is_private_to_each_pc(self):
        self.install()
        self.register(A, name="홍수's PC\n$(touch pwned)")
        self.register(B, port=18340, ip="fe80::1")
        client = self.base / "clients" / A
        self.assertEqual((client / "port").read_text(), "18339\n")
        self.assertEqual((client / "session.token").read_text(), TOKEN + "\n")
        self.assertEqual(
            (client / "name").read_text(encoding="utf-8"), "홍수's PC $(touch pwned)\n"
        )
        self.assertEqual((client / "ip").read_text(), "10.0.0.5\n")
        self.assertEqual((self.base / "clients" / B / "port").read_text(), "18340\n")
        self.assertEqual((self.base / "clients" / B / "ip").read_text(), "fe80::1\n")
        self.assertEqual(
            {p.name for p in client.iterdir()}, {"port", "session.token", "name", "ip"}
        )
        if os.name == "posix":
            self.assertEqual((client / "session.token").stat().st_mode & 0o777, 0o600)

    def test_registration_replaces_old_values(self):
        self.register(A)
        self.register(A, port=18341, token="f" * 64)
        self.assertEqual((self.base / "clients" / A / "port").read_text(), "18341\n")
        self.assertEqual((self.base / "clients" / A / "session.token").read_text(), "f" * 64 + "\n")

    def test_invalid_values_are_rejected(self):
        calls = [
            lambda: remote.register_script("../x", "PC", 18339, TOKEN),
            lambda: remote.register_script(A, "PC", 80, TOKEN),
            lambda: remote.register_script(A, "PC", 18339, "a'; rm -rf ~"),
            lambda: remote.check_script(A.upper()),
            lambda: remote.uninstall_script(""),
            lambda: remote.install_script("0.3; x", "/tmp/x"),
        ]
        for index, call in enumerate(calls):
            with self.subTest(index=index), self.assertRaises(ValueError):
                call()

    def test_check_requires_an_authenticated_answer(self):
        self.executable(self.base / "cc-clip", FAKE_CC_CLIP)
        self.register(A, port=18345)
        identity = self.home / "identity"
        for text, code in [
            ('cc-clip-identity:ok:{"service":"cc-clip"}', 0),
            ("cc-clip-identity:token-invalid", 1),
            ("cc-clip-identity:unknown", 1),
        ]:
            identity.write_bytes(text.encode())
            self.assertEqual(self.run_script(remote.check_script(A)).returncode, code, text)
        self.assertNotEqual(self.run_script(remote.check_script(B)).returncode, 0)
        log = (self.home / "cc-clip.log").read_text().splitlines()
        self.assertEqual(log[0], f"{TOKEN} tunnel probe-identity --port 18345")

    # uninstall

    def test_removing_one_pc_keeps_shared_files(self):
        self.config.write_bytes(b"set -g mouse on\n")
        self.install()
        self.register(A)
        self.register(B, port=18340)
        self.assertEqual(self.output(remote.uninstall_script(A))["removed"], "client")
        self.assertFalse((self.base / "clients" / A).exists())
        self.assertTrue((self.base / "clients" / B / "session.token").exists())
        self.assertTrue((self.base / "cc-clip").exists())
        self.assertIn(LINE, self.config.read_text())

    def test_removing_the_last_pc_removes_everything(self):
        self.config.write_bytes(b"set -g mouse on\n")
        self.install()
        self.register(A)
        with self.config.open("ab") as file:
            file.write(b"set -g status off\n# " + LINE.encode() + b"\n")
        (self.home / "tmux-running").touch()
        (self.home / "tmux-keys").write_bytes(
            b"bind-key -T root F12 run-shell '$HOME/.local/share/tmux-image-paste/tmux-image-paste'\n"
        )
        self.assertEqual(self.output(remote.uninstall_script(A))["removed"], "all")
        self.assertFalse(self.base.exists())
        self.assertEqual(
            self.config.read_text(), f"set -g mouse on\n\nset -g status off\n# {LINE}\n"
        )
        self.assertIn("unbind-key -T root F12", self.tmux_log())
        self.assertNotIn("lock leaked", self.tmux_log())

    def test_foreign_bindings_survive_uninstall(self):
        self.install()
        (self.home / "tmux-running").touch()
        (self.home / "tmux-keys").write_bytes(b"bind-key -T root F12 select-window -t =1\n")
        self.output(remote.uninstall_script(A))
        self.assertFalse([line for line in self.tmux_log() if line.startswith("unbind-key")])

    def test_uninstall_without_an_installation(self):
        self.assertEqual(self.output(remote.uninstall_script(A))["removed"], "all")
        self.assertFalse(self.base.exists())

    def test_interrupted_transfer_runs_nothing(self):
        self.install()
        script = remote.uninstall_script(A)
        self.run_script(script[: script.rindex("}")])
        self.assertTrue((self.base / "cc-clip").exists())


@unittest.skipUnless(len(SHELLS) > 1, "requires dash")
class DashRemoteTests(RemoteTests):
    shell_path = SHELLS[-1] if SHELLS else None


if __name__ == "__main__":
    unittest.main()
