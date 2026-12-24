import argparse
import importlib.util
import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manage", ROOT / "scripts/manage.py")
manage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manage)


class ConfigurationTests(unittest.TestCase):
    def test_xdg_configuration_is_not_shadowed_by_a_new_tmux_conf(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".config/tmux/tmux.conf"
            config.parent.mkdir(parents=True)
            config.write_text("set -g mouse on\n")
            result = subprocess.run(
                ["sh"],
                input=manage.remote_install(19339),
                text=True,
                env={**os.environ, "HOME": directory, "XDG_CONFIG_HOME": str(home / ".config")},
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((home / ".tmux.conf").exists())
            self.assertEqual(config.read_text(), "set -g mouse on\n")

    def test_ports_reject_privileged_and_out_of_range_values(self):
        for value in ["0", "22", "65536"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                manage.port(value)
        self.assertEqual(manage.port("19339"), 19339)

    def test_host_must_be_an_ssh_alias(self):
        for value in ["-oProxyCommand=bad", "a; touch /tmp/bad", "a b", "user@host"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                manage.host_alias(value)
        self.assertEqual(manage.host_alias("my-vps"), "my-vps")

    def test_custom_ports_and_paths_survive_plist_serialization(self):
        base = Path("/tmp/with spaces/image paste")
        config = {"host": "example-vps", "port": 19339, "remote_port": 29339}
        services = manage.service_configs(base, config, "/usr/bin/python3")
        for service in services.values():
            self.assertEqual(plistlib.loads(plistlib.dumps(service)), service)
        self.assertEqual(services["clipboard"]["ProgramArguments"][-1], "19339")
        self.assertEqual(
            services["clipboard"]["EnvironmentVariables"]["HOME"], str(base / "state/home")
        )
        self.assertNotIn("HOME", services["tunnel"]["EnvironmentVariables"])

    def test_remote_configuration_preserves_other_tmux_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            base = home / ".local/share/tmux-image-paste"
            base.mkdir(parents=True)
            binary = base / "cc-clip.new"
            binary.write_text("#!/bin/sh\nexit 0\n")
            (base / "tmux-image-paste").write_text("#!/bin/sh\n")
            original = "set -g mouse on\n"
            (home / ".tmux.conf").write_text(original)
            fake = home / "bin"
            fake.mkdir()
            (fake / "tmux").write_text("#!/bin/sh\nexit 1\n")
            (fake / "tmux").chmod(0o700)
            env = {**os.environ, "HOME": directory, "PATH": str(fake) + ":" + os.environ["PATH"]}
            for _ in range(2):
                binary.write_text("#!/bin/sh\nexit 0\n")
                subprocess.run(
                    ["sh"], input=manage.remote_install(29339), text=True, env=env, check=True
                )
            content = (home / ".tmux.conf").read_text()
            self.assertTrue(content.startswith(original))
            self.assertEqual(content.count(manage.SOURCE_LINE), 1)
            self.assertEqual((base / "tmux.conf.before").read_text(), original)
            self.assertEqual((base / "port").read_text(), "29339\n")


class PasteTests(unittest.TestCase):
    def invoke(self, status):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / "runtime"
            base.mkdir()
            (base / "port").write_text("29339\n")
            (base / "cc-clip").write_text(
                f'#!/bin/sh\nprintf "/tmp/image with spaces.png"\nexit {status}\n'
            )
            (base / "cc-clip").chmod(0o700)
            (root / "tmux").write_text(
                '#!/usr/bin/env python3\nimport os,sys,json\nwith open(os.environ["TEST_LOG"],"a") as f: f.write(json.dumps(sys.argv[1:])+"\\n")\n'
            )
            (root / "tmux").chmod(0o700)
            log = root / "calls"
            env = {
                **os.environ,
                "PATH": str(root) + ":" + os.environ["PATH"],
                "TMUX_IMAGE_PASTE_DIR": str(base),
                "TEST_LOG": str(log),
            }
            result = subprocess.run(
                ["bash", str(ROOT / "src/tmux-image-paste"), "/tmp/socket with spaces", "%7"],
                env=env,
                check=False,
            )
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            return result.returncode, calls

    def test_image_uses_original_socket_and_pane_without_enter(self):
        status, calls = self.invoke(0)
        self.assertEqual(status, 0)
        self.assertTrue(all(call[:2] == ["-S", "/tmp/socket with spaces"] for call in calls))
        self.assertEqual(calls[0][-1], "/tmp/image with spaces.png")
        self.assertEqual(calls[1][-2:], ["-t", "%7"])
        self.assertIn("-p", calls[1])
        self.assertFalse(any("send-keys" in call for call in calls))

    def test_non_image_passes_original_control_v(self):
        status, calls = self.invoke(10)
        self.assertEqual(status, 0)
        self.assertEqual(calls, [["-S", "/tmp/socket with spaces", "send-keys", "-t", "%7", "C-v"]])

    def test_upload_failure_reports_error_without_pasting(self):
        status, calls = self.invoke(11)
        # tmux would show its own message for any other status.
        self.assertEqual(status, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], "display-message")


if __name__ == "__main__":
    unittest.main()
