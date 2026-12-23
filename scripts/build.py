#!/usr/bin/env python3
import argparse
import os
import platform
import plistlib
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
    "pngpaste": (
        "https://github.com/jcsalterego/pngpaste.git",
        "67c39829fedb97397b691617f10a68af75cf0867",
    ),
}


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mac-arch", choices=["arm64", "x86_64"], default=platform.machine())
    mac_arch = parser.parse_args().mac_arch
    mac = platform.system() == "Darwin"
    local = {"GOARCH": "arm64" if mac_arch == "arm64" else "amd64"} if mac else {}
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
        ("cc-clip.exe" if platform.system() == "Windows" else "cc-clip", local),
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
    if not mac:
        print("빌드 완료: dist/")
        return
    run(
        "clang",
        *["-arch", mac_arch, "-mmacosx-version-min=13.0"],
        "-Wall",
        "-Werror",
        "-O3",
        "-ObjC",
        "-framework",
        "Foundation",
        "-framework",
        "AppKit",
        "-o",
        str(DIST / "pngpaste"),
        str(SOURCES / "pngpaste/pngpaste.m"),
    )
    app = DIST / "PasteBridge.app/Contents"
    (app / "MacOS").mkdir(parents=True, exist_ok=True)
    with (app / "Info.plist").open("wb") as file:
        plistlib.dump(
            {
                "CFBundleIdentifier": "com.panghuli.tmux-image-paste.keys",
                "CFBundleName": "tmux Image Paste Keys",
                "CFBundleDisplayName": "tmux Image Paste Keys",
                "CFBundleExecutable": "PasteBridge",
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": "1",
                "LSUIElement": True,
            },
            file,
        )
    run(
        "swiftc",
        "-warnings-as-errors",
        "-target",
        f"{mac_arch}-apple-macos13.0",
        str(ROOT / "src/PasteBridge.swift"),
        "-o",
        str(app / "MacOS/PasteBridge"),
    )
    run(
        "codesign",
        "--force",
        "--sign",
        "-",
        "--identifier",
        "com.panghuli.tmux-image-paste.keys",
        str(app.parent),
    )
    print("빌드 완료: dist/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
