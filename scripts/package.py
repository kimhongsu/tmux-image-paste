#!/usr/bin/env python3
import argparse
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(*args):
    subprocess.run(args, check=True)


def main():
    from desktop.core import VERSION

    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    args = parser.parse_args()
    if not args.skip_build:
        run(sys.executable, str(ROOT / "scripts/build.py"))
    system = platform.system()
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"
    target = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}[system]
    payload = ROOT / ".build/payload"
    payload.mkdir(parents=True, exist_ok=True)
    suffix = ".exe" if system == "Windows" else ""
    for name in [
        "cc-clip" + suffix,
        "cc-clip-linux-amd64",
        "cc-clip-linux-arm64",
        "LICENSE.cc-clip",
        "LICENSE.pngpaste",
    ]:
        shutil.copy2(ROOT / "dist" / name, payload / name)
    for name in ["tmux-image-paste", "tmux.conf"]:
        shutil.copy2(ROOT / "src" / name, payload / name)
    for license_file in ROOT.glob("LICENSE*"):
        shutil.copy2(license_file, payload / license_file.name)
    if system == "Darwin":
        shutil.copy2(ROOT / "dist/pngpaste", payload / "pngpaste")
        (payload / "PasteBridge").unlink(missing_ok=True)
        shutil.rmtree(payload / "tmux Image Paste Keys.app", ignore_errors=True)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "tmux Image Paste",
        "--paths",
        str(ROOT),
        "--distpath",
        str(ROOT / "dist/desktop"),
        "--workpath",
        str(ROOT / ".build/frozen"),
        "--specpath",
        str(ROOT / ".build"),
        "--add-data",
        str(payload) + os.pathsep + "payload",
    ]
    if system == "Darwin":
        command.extend(["--osx-bundle-identifier", "com.panghuli.tmux-image-paste"])
    if system == "Linux":
        command.extend(["--collect-submodules", "Xlib"])
    run(*command, str(ROOT / "desktop/main.py"))
    releases = ROOT / "dist/release"
    releases.mkdir(parents=True, exist_ok=True)
    stem = f"tmux-image-paste-{VERSION}-{target}-{arch}"
    binary_dir = ROOT / "dist/desktop/tmux Image Paste"
    if system == "Darwin":
        app = ROOT / "dist/desktop/tmux Image Paste.app"
        info_path = app / "Contents/Info.plist"
        info = plistlib.loads(info_path.read_bytes())
        info.update(
            CFBundleShortVersionString=VERSION,
            CFBundleVersion=VERSION,
            LSMinimumSystemVersion="13.0",
        )
        info_path.write_bytes(plistlib.dumps(info))
        helpers = app / "Contents/Helpers"
        helpers.mkdir(exist_ok=True)
        shutil.copytree(ROOT / "dist/PasteBridge.app", helpers / "tmux Image Paste Keys.app")
        run("codesign", "--force", "--sign", "-", str(app))
        run("codesign", "--verify", "--deep", "--strict", str(app))
        run(
            "ditto",
            "-c",
            "-k",
            "--sequesterRsrc",
            "--keepParent",
            str(app),
            str(releases / (stem + ".zip")),
        )
    elif system == "Windows":
        shutil.make_archive(str(releases / stem), "zip", binary_dir)
        nsis = shutil.which("makensis") or r"C:\Program Files (x86)\NSIS\makensis.exe"
        installer = ROOT / ".build/installer.nsi"
        template = (ROOT / "packaging/windows.nsi").read_text()
        template = (
            template.replace("@VERSION@", VERSION)
            .replace("@SOURCE@", str(binary_dir))
            .replace("@OUTPUT@", str(releases / (stem + "-setup.exe")))
        )
        installer.write_text(template)
        run(nsis, str(installer))
    else:
        with tarfile.open(releases / (stem + ".tar.gz"), "w:gz") as archive:
            archive.add(binary_dir, arcname="tmux-image-paste")
        package = ROOT / ".build/deb"
        if package.exists():
            shutil.rmtree(package)
        control = package / "DEBIAN"
        control.mkdir(parents=True)
        (control / "control").write_text(
            f"Package: tmux-image-paste\nVersion: {VERSION}\nArchitecture: {arch}\nMaintainer: Panghuli Studio\nDepends: openssh-client, xclip, libx11-6, libxext6, libxft2, libxrender1, libxss1\nDescription: Clipboard images for remote tmux coding agents\n"
        )
        shutil.copytree(binary_dir, package / "opt/tmux-image-paste", symlinks=True)
        desktop = package / "usr/share/applications"
        desktop.mkdir(parents=True)
        (desktop / "tmux-image-paste.desktop").write_text(
            '[Desktop Entry]\nType=Application\nName=tmux Image Paste\nExec="/opt/tmux-image-paste/tmux Image Paste"\nTerminal=false\nCategories=Utility;\n'
        )
        run(
            "dpkg-deb",
            "--root-owner-group",
            "--build",
            str(package),
            str(releases / (stem + ".deb")),
        )
    print(f"설치 파일: {releases}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
