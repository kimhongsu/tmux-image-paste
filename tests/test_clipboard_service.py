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
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        service = subprocess.Popen(
            [str(BINARY), "serve", "--port", str(self.port)],
            env={**os.environ, "HOME": directory.name, "USERPROFILE": directory.name},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(service.wait)
        self.addCleanup(service.kill)
        token = Path(directory.name) / ".cache/cc-clip/session.token"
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
        for path in ["/clipboard/type", "/clipboard/image"]:
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path, "wrong"), 401)
                self.assertNotIn(self.request("GET", path, self.token), [None, 401, 403, 404])


if __name__ == "__main__":
    unittest.main()
