import json
import os
import platform
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SUFFIX = ".exe" if platform.system() == "Windows" else ""
BINARY = Path(__file__).resolve().parents[1] / "dist" / ("cc-clip" + SUFFIX)


@unittest.skipUnless(BINARY.exists(), "run scripts/build.py first")
class ClipboardServiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.stamp = self.home / "last-paste"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        service = subprocess.Popen(
            [str(BINARY), "serve", "--port", str(self.port)],
            env={
                **os.environ,
                "HOME": directory.name,
                "USERPROFILE": directory.name,
                "CC_CLIP_TOKEN_DIR": str(self.home / "token"),
                "CC_CLIP_PASTE_STAMP": str(self.stamp),
            },
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(service.wait)
        self.addCleanup(service.kill)
        token = self.home / "token/session.token"
        deadline = time.monotonic() + 10
        while not token.exists() or self.request("GET", "/health", "") != 200:
            if time.monotonic() > deadline:
                self.fail("clipboard service did not start")
            time.sleep(0.1)
        self.token = token.read_text().splitlines()[0]

    def request(self, method, path, token):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            # An empty body never reaches the real clipboard, even without the patch.
            data=b"" if method == "POST" else None,
            headers={"Authorization": "Bearer " + token, "User-Agent": "cc-clip/test"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                self.body = response.read()
                return response.status
        except urllib.error.HTTPError as error:
            with error:
                return error.code
        except OSError:
            return None

    def test_remote_cannot_read_clipboard_text(self):
        self.assertEqual(self.request("GET", "/clipboard/text", self.token), 404)

    def test_remote_cannot_write_clipboard_text(self):
        self.assertEqual(self.request("POST", "/clipboard/text", self.token), 404)

    def test_image_endpoints_still_require_the_token(self):
        # A valid token would read the developer's real clipboard.
        for path in ["/clipboard/type", "/clipboard/image"]:
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path, "wrong"), 401)

    def test_paste_age_requires_the_token(self):
        self.stamp.touch()
        self.assertEqual(self.request("GET", "/paste/recent", "wrong"), 401)

    def test_paste_age_follows_the_stamp_file(self):
        self.assertIsNone(self.paste_age())
        self.assertEqual(self.paste_age_command(), "none")
        self.stamp.touch()
        self.assertLess(self.paste_age(), 3000)
        self.assertLess(int(self.paste_age_command()), 3000)
        old = time.time() - 60
        os.utime(self.stamp, (old, old))
        self.assertAlmostEqual(self.paste_age(), 60000, delta=5000)
        # A changed clock must not look like a key pressed just now.
        future = time.time() + 60
        os.utime(self.stamp, (future, future))
        self.assertIsNone(self.paste_age())

    def test_paste_age_command_fails_for_another_pc(self):
        other = self.home / "other"
        other.mkdir()
        (other / "session.token").write_text("f" * 64 + "\n")
        self.assertEqual(self.command(other).returncode, 12)

    def test_identity_probe_needs_the_matching_token(self):
        other = self.home / "other"
        other.mkdir()
        (other / "session.token").write_text("f" * 64 + "\n")
        probe = ("tunnel", "probe-identity")
        self.assertIn(b"cc-clip-identity:ok:", self.command(self.home / "token", *probe).stdout)
        self.assertIn(b"cc-clip-identity:token-invalid", self.command(other, *probe).stdout)

    def paste_age(self):
        self.assertEqual(self.request("GET", "/paste/recent", self.token), 200)
        return json.loads(self.body)["age_ms"]

    def paste_age_command(self):
        result = self.command(self.home / "token")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode().strip()

    def command(self, token_dir, *args):
        return subprocess.run(
            [str(BINARY), *(args or ("paste-age",)), "--port", str(self.port)],
            env={**os.environ, "CC_CLIP_TOKEN_DIR": str(token_dir)},
            capture_output=True,
            check=False,
            timeout=20,
        )


if __name__ == "__main__":
    unittest.main()
