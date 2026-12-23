import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from desktop import core

LINE = "source-file ~/.local/share/tmux-image-paste/tmux.conf"
OH_MY_TMUX = "# : << 'EOF'\n# Oh my tmux!\nset -g mouse on\n# EOF\n#\n# \"$@\"\n"


@unittest.skipUnless(shutil.which("sh"), "requires a POSIX shell")
class RemoteInstallTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.config = self.home / ".config/tmux/tmux.conf"
        self.config.parent.mkdir(parents=True)

    def shell(self, script):
        # Isolate HOME and the tmux socket so a developer's own tmux is never touched.
        env = {**os.environ, "HOME": self.home.as_posix(), "TMUX_TMPDIR": self.home.as_posix()}
        for name in ["XDG_CONFIG_HOME", "TMUX"]:
            env.pop(name, None)
        return subprocess.run(
            ["sh", "-s"], input=script.encode(), env=env, capture_output=True, check=False
        )

    def install(self):
        base = self.home / core.REMOTE
        base.mkdir(parents=True, exist_ok=True)
        for name in ["cc-clip.new", "tmux-image-paste", "tmux.conf"]:
            (base / name).write_bytes(b"")
        result = self.shell(core.remote_install_script(18339))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_plain_configuration_gets_the_line_at_the_end(self):
        self.config.write_bytes(b"set -g mouse on\n")
        self.install()
        self.assertEqual(self.config.read_text(), f"set -g mouse on\n\n{LINE}\n")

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

    def test_tmux_installed_by_nix_is_found(self):
        tmux = self.home / ".nix-profile/bin/tmux"
        tmux.parent.mkdir(parents=True)
        tmux.write_bytes(b"#!/bin/sh\n")
        tmux.chmod(0o755)
        result = self.shell(f"PATH=/usr/bin:/bin; {core.REMOTE_PATH}\ncommand -v tmux\n")
        self.assertIn(b"tmux", result.stdout)


if __name__ == "__main__":
    unittest.main()
