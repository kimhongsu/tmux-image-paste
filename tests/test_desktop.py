import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from desktop import core, hooks


class DesktopTests(unittest.TestCase):
    def test_busy_local_port_is_rejected(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            with self.assertRaises(RuntimeError):
                core.check_local_port(server.getsockname()[1])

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
                    patch("desktop.core.base_dir", return_value=base),
                    patch("desktop.hooks.load_config", return_value={"port": server.server_port}),
                ):
                    self.assertTrue(hooks.clipboard_has_image())
        finally:
            server.shutdown()
            server.server_close()

    @unittest.skipIf(os.name == "nt", "Bash health probe runs on the Linux SSH host")
    def test_health_probe_checks_service_identity(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"service":"cc-clip"}\n')

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            result = subprocess.run(
                shlex.split(core.health_probe_command(server.server_port)), check=False, timeout=5
            )
            self.assertEqual(result.returncode, 0)
        finally:
            server.shutdown()
            server.server_close()

    def test_destination_and_ssh_port_are_separate_arguments(self):
        config = core.validate_config({"host": "person@example.com", "ssh_port": 2222})
        self.assertEqual(core.ssh_args(config)[-2:], ["-p", "2222"])
        self.assertEqual(core.ssh_args(config, copy=True)[-2:], ["-P", "2222"])

    def test_ssh_alias_keeps_its_configured_port(self):
        config = core.validate_config({"host": "work-vps"})
        self.assertNotIn("-p", core.ssh_args(config))

    def test_shell_metacharacters_are_rejected(self):
        for host in ["-Fmalicious", "example.com;id", "host $(id)", "a\nb"]:
            with self.assertRaises(ValueError):
                core.validate_config({"host": host})

    def test_nonprivileged_channel_ports(self):
        with self.assertRaises(ValueError):
            core.validate_config({"host": "work", "port": 22})
        self.assertEqual(core.validate_config({"host": "work", "ssh_port": 22})["ssh_port"], 22)

    def test_command_input_keeps_unix_line_endings(self):
        echo = "import sys; print(sys.stdin.buffer.read().hex())"
        received = core.run([sys.executable, "-c", echo], input="set -eu\necho ok\n")
        self.assertEqual(bytes.fromhex(received), b"set -eu\necho ok\n")

    def test_remote_payload_uses_unix_line_endings(self):
        source = Path(__file__).resolve().parents[1] / "src"
        for name in ["tmux-image-paste", "tmux.conf"]:
            with self.subTest(name=name):
                self.assertNotIn(b"\r", (source / name).read_bytes())

    def test_user_messages_are_not_chinese(self):
        root = Path(__file__).resolve().parents[1]
        for folder in ["desktop", "scripts", "src", "packaging"]:
            for path in sorted((root / folder).iterdir()):
                if path.is_file():
                    with self.subTest(path=path.name):
                        found = re.findall("[\u4e00-\u9fff]+", path.read_text(encoding="utf-8"))
                        self.assertEqual(found, [])

    def test_windows_uses_local_application_data(self):
        with (
            patch("desktop.core.platform.system", return_value="Windows"),
            patch.dict(os.environ, {"LOCALAPPDATA": "/tmp/local-app-data"}),
        ):
            self.assertEqual(core.base_dir(), Path("/tmp/local-app-data/tmux-image-paste"))

    def test_configuration_is_private_and_round_trips(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("desktop.core.base_dir", return_value=Path(directory)),
        ):
            config = core.validate_config({"host": "work", "port": 29339, "remote_port": 39339})
            core.save_config(config)
            self.assertEqual(core.load_config(), config)
            if os.name != "nt":
                self.assertEqual((Path(directory) / "config.json").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
