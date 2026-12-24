#!/usr/bin/env python3
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SOURCES = ROOT / ".build"
DEPENDENCIES = {
    "cc-clip": (
        "https://github.com/ShunmeiCho/cc-clip.git",
        "c7e25a177ca1b59169e26aef9e2a90b80b15a86b",
    ),
}


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def main():
    if platform.system() == "Darwin":
        # The source still has macOS code, but no macOS build is made or tested (v0.4.0).
        sys.exit("macOS용 build는 지원하지 않습니다")
    DIST.mkdir(exist_ok=True)
    SOURCES.mkdir(exist_ok=True)
    for name, (url, revision) in DEPENDENCIES.items():
        checkout = SOURCES / name
        if not checkout.exists():
            # LF sources keep patches applicable on Windows.
            run("git", "clone", "-c", "core.autocrlf=false", "--no-checkout", url, str(checkout))
        run("git", "fetch", "origin", revision, cwd=checkout)
        run("git", "checkout", "--force", "--detach", revision, cwd=checkout)
        # Files added by a patch would stop the same patch from applying again.
        run("git", "clean", "-fdq", cwd=checkout)
        for patch in sorted((ROOT / "patches").glob(f"{name}-*.patch")):
            run("git", "apply", str(patch), cwd=checkout)
        (DIST / f"LICENSE.{name}").write_bytes((checkout / "LICENSE").read_bytes())
    for name, env in [
        ("cc-clip.exe" if platform.system() == "Windows" else "cc-clip", {}),
        ("cc-clip-linux-amd64", {"GOOS": "linux", "GOARCH": "amd64"}),
        ("cc-clip-linux-arm64", {"GOOS": "linux", "GOARCH": "arm64"}),
    ]:
        run(
            "go",
            "build",
            "-trimpath",
            "-o",
            str(DIST / name),
            "./cmd/cc-clip",
            cwd=SOURCES / "cc-clip",
            env={**os.environ, **env, "CGO_ENABLED": "0"},
        )
    print("빌드 완료: dist/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
