import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "app/updater/tests/fixtures"
spec = importlib.util.spec_from_file_location("sign_release", ROOT / "scripts/sign_release.py")
sign_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sign_release)


def run(*args, answers=()):
    """Return (exit code, all output). `answers` are the typed passphrases."""
    output = io.StringIO()
    with (
        mock.patch("getpass.getpass", side_effect=list(answers)),
        contextlib.redirect_stdout(output),
        contextlib.redirect_stderr(output),
    ):
        try:
            sign_release.main([str(arg) for arg in args])
            code = 0
        except SystemExit as error:
            code = error.code
            if isinstance(code, str):
                output.write(code)
                code = 1
    return code, output.getvalue()


def rust_key(text):
    return bytes(
        int(value, 16) for value in re.findall(r"0x([0-9a-f]{2})\b", text.split("[u8; 32]")[-1])
    )


class SignReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.key = self.dir / "release.pem"
        self.installer = self.dir / "setup.exe"
        self.installer.write_bytes(b"installer")
        self.out = self.dir / "out"

    def sign(self, *extra, answers=(), **changes):
        options = {
            "key": self.key,
            "version": "0.4.0",
            "notes-url": "https://example.invalid/notes",
            "file": f"windows-x86_64={self.installer}",
            "base-url": "https://example.invalid/v0.4.0/",
            "out": self.out,
            **{name.replace("_", "-"): value for name, value in changes.items()},
        }
        args = [part for name, value in options.items() for part in (f"--{name}", value)]
        return run("sign", *args, *extra, answers=answers)

    def test_keygen_and_sign(self):
        code, text = run("keygen", "--out", self.key, answers=["", ""])
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r"\[u8; 32\] = \[")
        public = rust_key(text)
        private = serialization.load_pem_private_key(self.key.read_bytes(), None)
        self.assertEqual(public, private.public_key().public_bytes_raw())

        code, text = self.sign()
        self.assertEqual(code, 0, text)
        latest = (self.out / "latest.json").read_bytes()
        signature = base64.b64decode((self.out / "latest.json.sig").read_bytes(), validate=False)
        self.assertEqual(len(signature), 64)
        private.public_key().verify(signature, latest)
        self.assertEqual(
            json.loads(latest),
            {
                "version": "0.4.0",
                "notes_url": "https://example.invalid/notes",
                "files": {
                    "windows-x86_64": {
                        "url": "https://example.invalid/v0.4.0/setup.exe",
                        "sha256": hashlib.sha256(b"installer").hexdigest(),
                        "size": 9,
                    }
                },
            },
        )

    def test_passphrase_protects_the_key(self):
        code, text = run("keygen", "--out", self.key, answers=["비밀 문구", "비밀 문구"])
        self.assertEqual(code, 0, text)
        self.assertIn(b"BEGIN ENCRYPTED PRIVATE KEY", self.key.read_bytes())
        self.assertNotIn("비밀 문구", text)
        self.assertEqual(self.sign(answers=["비밀 문구"])[0], 0)
        (self.out / "latest.json").unlink()
        code, text = self.sign(answers=["wrong"])
        self.assertNotEqual(code, 0)
        self.assertNotIn("wrong", text)
        self.assertFalse((self.out / "latest.json").exists())

    def test_passphrases_must_match(self):
        self.assertNotEqual(run("keygen", "--out", self.key, answers=["a", "b"])[0], 0)
        self.assertFalse(self.key.exists())

    def test_passphrase_is_not_an_argument(self):
        for option in ["--passphrase", "--password"]:
            self.assertEqual(run("keygen", "--out", self.key, option, "x")[0], 2)

    def test_private_key_is_never_printed(self):
        text = run("keygen", "--out", self.key, answers=["", ""])[1] + self.sign()[1]
        private = serialization.load_pem_private_key(self.key.read_bytes(), None)
        raw = private.private_bytes_raw()
        body = self.key.read_text().splitlines()[1]
        for secret in [
            body,
            raw.hex(),
            base64.b64encode(raw).decode(),
            f"0x{raw[0]:02x}, 0x{raw[1]:02x}, 0x{raw[2]:02x}",
        ]:
            self.assertNotIn(secret, text)

    def test_existing_key_is_not_overwritten(self):
        self.key.write_text("precious")
        self.assertNotEqual(run("keygen", "--out", self.key, answers=["", ""])[0], 0)
        self.assertEqual(self.key.read_text(), "precious")

    def test_keys_inside_a_repo_are_refused(self):
        other = self.dir / "clone"
        (other / ".git").mkdir(parents=True)
        for path in [ROOT / "x.pem", ROOT / "app/../.build/x.pem", other / "sub/x.pem"]:
            with self.subTest(path=path):
                code, text = run("keygen", "--out", path, answers=["", ""])
                self.assertNotEqual(code, 0)
                self.assertIn("repo", text)
                self.assertFalse(path.exists())
        run("keygen", "--out", self.key, answers=["", ""])
        inside = other / "x.pem"
        inside.write_bytes(self.key.read_bytes())
        code, text = self.sign(key=inside)
        self.assertNotEqual(code, 0)
        self.assertIn("repo", text)
        self.assertFalse(self.out.exists())

    def test_bad_values_are_refused(self):
        run("keygen", "--out", self.key, answers=["", ""])
        spaced = self.dir / "my setup.exe"
        spaced.write_bytes(b"x")
        for change in [
            {"version": "v0.4.0"},
            {"version": "0.4"},
            {"version": "0.04.0"},
            {"notes_url": "http://example.invalid"},
            {"base_url": "http://example.invalid"},
            {"file": "windows-x86_64"},
            {"file": f"windows-x86_64={self.dir / 'missing.exe'}"},
            {"file": f"windows-x86_64={spaced}"},
        ]:
            with self.subTest(change=change):
                self.assertNotEqual(self.sign(**change)[0], 0)
        duplicate = self.sign("--file", f"windows-x86_64={self.installer}")
        self.assertNotEqual(duplicate[0], 0)
        self.assertFalse(self.out.exists())

    def test_every_released_platform_name_is_accepted(self):
        # The names app/src/update.rs builds, including the Arch package's.
        run("keygen", "--out", self.key, answers=["", ""])
        names = ["windows-x86_64", "windows-aarch64", "linux-x86_64", "linux-arch-x86_64"]
        files = []
        for name in names:
            path = self.dir / f"{name}.bin"
            path.write_bytes(name.encode())
            files.append(f"{name}={path}")
        extra = [part for file in files[1:] for part in ("--file", file)]
        code, text = self.sign(*extra, file=files[0])
        self.assertEqual(code, 0, text)
        latest = json.loads((self.out / "latest.json").read_bytes())
        self.assertEqual(sorted(latest["files"]), sorted(names))
        for bad in ["linux-", "-x86_64", "linux--x86_64", "linux-a-b-x86_64", "Linux-x86_64"]:
            with self.subTest(bad=bad):
                self.assertNotEqual(self.sign(file=f"{bad}={self.installer}")[0], 0)

    def test_output_matches_what_the_rust_updater_verifies(self):
        # Ed25519 is deterministic. The Rust tests verify these same files.
        private = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        self.key.write_bytes(
            private.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        self.assertEqual(self.sign()[0], 0)
        for name in ["latest.json", "latest.json.sig"]:
            self.assertEqual((self.out / name).read_bytes(), (FIXTURES / name).read_bytes())
        self.assertEqual(
            rust_key((FIXTURES / "public_key.rs").read_text()),
            private.public_key().public_bytes_raw(),
        )

    def test_missing_cryptography_is_explained(self):
        code = "import sys; sys.modules['cryptography'] = None; import runpy; runpy.run_path(sys.argv[1])"
        result = subprocess.run(
            [sign_release.sys.executable, "-c", code, str(ROOT / "scripts/sign_release.py")],
            capture_output=True,
            encoding="utf-8",
            env={**sign_release.os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cryptography", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
