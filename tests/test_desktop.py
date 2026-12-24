import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from desktop import core, hooks


class DesktopTests(unittest.TestCase):
    def test_clipboard_request_satisfies_upstream_auth_contract(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                authorized = self.headers.get("Authorization") == "Bearer test-token"
                client = self.headers.get("User-Agent", "").startswith("cc-clip")
                self.send_response(200 if authorized and client else 403)
                self.end_headers()
                self.wfile.write(json.dumps({"type": "image"}).encode())

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                token = base / "state/home/.cache/cc-clip/session.token"
                token.parent.mkdir(parents=True)
                token.write_text("test-token\n")
                with (
                    patch.dict(
                        os.environ,
                        {
                            "TMUX_IMAGE_PASTE_HOME": directory,
                            "TMUX_IMAGE_PASTE_PORT": str(server.server_port),
                        },
                    ),
                ):
                    self.assertTrue(hooks.clipboard_has_image())
        finally:
            server.shutdown()
            server.server_close()

    def test_remote_payload_uses_unix_line_endings(self):
        source = Path(__file__).resolve().parents[1] / "src"
        for name in ["tmux-image-paste", "tmux.conf"]:
            with self.subTest(name=name):
                self.assertNotIn(b"\r", (source / name).read_bytes())

    def test_user_messages_are_not_chinese(self):
        root = Path(__file__).resolve().parents[1]
        for folder in ["desktop", "scripts", "src", "packaging"]:
            for path in sorted((root / folder).rglob("*.*")):
                if path.suffix != ".pyc" and path.is_file():
                    with self.subTest(path=path.name):
                        found = re.findall("[\u4e00-\u9fff]+", path.read_text(encoding="utf-8"))
                        self.assertEqual(found, [])

    def test_windows_uses_local_application_data(self):
        with (
            patch("desktop.core.platform.system", return_value="Windows"),
            patch.dict(os.environ, {"LOCALAPPDATA": "/tmp/local-app-data"}),
        ):
            os.environ.pop("TMUX_IMAGE_PASTE_HOME", None)
            self.assertEqual(core.base_dir(), Path("/tmp/local-app-data/tmux-image-paste"))

    def test_test_folder_override(self):
        with patch.dict(os.environ, {"TMUX_IMAGE_PASTE_HOME": "/tmp/elsewhere"}):
            self.assertEqual(core.base_dir(), Path("/tmp/elsewhere"))

    def test_windows_autostart_runs_the_ui_in_the_tray(self):
        values = {"TmuxImagePaste": "old.exe --background"}
        registry = MagicMock()
        registry.SetValueEx.side_effect = lambda _k, name, _r, _t, value: values.update(
            {name: value}
        )
        registry.DeleteValue.side_effect = lambda _k, name: values.pop(name)
        with (
            patch("desktop.core.platform.system", return_value="Windows"),
            patch.dict(sys.modules, {"winreg": registry}),
        ):
            core.startup(True, r"C:\Apps\tmux Image Paste.exe")
            self.assertEqual(values, {"TmuxImagePaste": r'"C:\Apps\tmux Image Paste.exe" --tray'})
            core.startup(False, "")
            self.assertEqual(values, {})

    def test_mac_and_linux_autostart_only_write_a_file(self):
        for system, name in [
            ("Darwin", f"Library/LaunchAgents/{core.LABEL}.plist"),
            ("Linux", ".config/autostart/tmux-image-paste.desktop"),
        ]:
            with (
                self.subTest(system=system),
                tempfile.TemporaryDirectory() as home,
                patch("desktop.core.platform.system", return_value=system),
                patch("desktop.core.Path.home", return_value=Path(home)),
                # launchctl would end the app that it started.
                patch("desktop.core.subprocess.run", side_effect=AssertionError),
            ):
                core.startup(True, "/opt/tip/tmux image paste")
                text = (Path(home) / name).read_text()
                self.assertIn("/opt/tip/tmux image paste", text)
                self.assertIn("--tray", text)
                core.startup(False, "")
                self.assertFalse((Path(home) / name).exists())
                core.startup(False, "")


class PasteKeyTests(unittest.TestCase):
    DOWN, UP = 0x100, 0x101
    V, F12 = 0x56, 0x7B

    def setUp(self):
        self.events = []
        self.control = self.image = self.terminal = self.sent = True
        self.keys = hooks.PasteKeys(
            control_down=lambda: self.control,
            has_image=lambda: self.image,
            is_terminal=lambda: self.terminal,
            send_f12=lambda: self.events.append("send") or self.sent,
            record=lambda: self.events.append("record"),
        )

    def test_paste_is_recorded_before_f12_is_sent(self):
        self.assertTrue(self.keys.handle(self.V, self.DOWN, False))
        self.assertEqual(self.events, ["record", "send"])
        self.assertTrue(self.keys.handle(self.V, self.UP, False))
        self.assertFalse(self.keys.handle(self.V, self.UP, False))

    def test_other_pastes_pass_through(self):
        for name in ("control", "image", "terminal"):
            with self.subTest(name=name):
                setattr(self, name, False)
                self.assertFalse(self.keys.handle(self.V, self.DOWN, False))
                self.assertEqual(self.events, [])
                setattr(self, name, True)

    def test_failed_input_keeps_the_original_key(self):
        self.sent = False
        self.assertFalse(self.keys.handle(self.V, self.DOWN, False))
        self.assertFalse(self.keys.handle(self.V, self.UP, False))

    def test_f12_pressed_in_a_terminal_is_recorded_and_passes(self):
        self.assertFalse(self.keys.handle(self.F12, self.DOWN, False))
        self.assertEqual(self.events, ["record"])
        self.assertFalse(self.keys.handle(self.F12, self.UP, False))
        self.assertFalse(self.keys.handle(self.F12, self.DOWN, True))
        self.terminal = False
        self.assertFalse(self.keys.handle(self.F12, self.DOWN, False))
        self.assertEqual(self.events, ["record"])

    def test_recording_updates_the_file_time_quickly(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"TMUX_IMAGE_PASTE_HOME": directory}),
        ):
            hooks.record_paste()
            path = Path(directory) / "last-paste"
            os.utime(path, (1, 1))
            started = time.perf_counter()
            for _ in range(100):
                hooks.record_paste()
            self.assertLess((time.perf_counter() - started) / 100, 0.02)
            self.assertLess(abs(time.time() - path.stat().st_mtime), 5)
        with patch.dict(os.environ, {"TMUX_IMAGE_PASTE_HOME": directory}):
            hooks.record_paste()  # A missing folder must not break the hook.


if __name__ == "__main__":
    unittest.main()
