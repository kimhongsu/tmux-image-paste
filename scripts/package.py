#!/usr/bin/env python3
import argparse
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import manual  # noqa: E402

NAME = "tmux Image Paste"
ENGINE = "tmux-image-paste-engine"
WINDOWS_TARGET = "x86_64-pc-windows-msvc"


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def check_versions(version):
    """The updater compares the UI version with the release, so all three must agree."""
    for name, section in [("pyproject.toml", "project"), ("app/Cargo.toml", "package")]:
        found = tomllib.loads((ROOT / name).read_text(encoding="utf-8"))[section]["version"]
        if found != version:
            sys.exit(f"{name}의 버전이 다릅니다: {found} (desktop/core.py: {version})")


def cargo_metadata(*args):
    result = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked", *args],
        cwd=ROOT / "app",
        check=True,
        capture_output=True,
    )
    return json.loads(result.stdout)


def rust_licenses(target):
    """License texts of every crate that ends up in the UI program."""
    metadata = cargo_metadata("--filter-platform", target)
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    wanted, queue = set(), [metadata["resolve"]["root"]]
    while queue:
        package = queue.pop()
        if package not in wanted:
            wanted.add(package)
            queue += [
                dep["pkg"]
                for dep in nodes[package]["deps"]
                if any(kind["kind"] is None for kind in dep["dep_kinds"])
            ]
    parts = []
    for package in sorted(metadata["packages"], key=lambda item: item["name"]):
        if package["id"] not in wanted or package["source"] is None:
            continue
        folder = Path(package["manifest_path"]).parent
        texts = [
            path.read_text(encoding="utf-8", errors="replace").strip()
            for path in sorted(folder.iterdir())
            if path.is_file()
            and path.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))
        ]
        title = f"{package['name']} {package['version']} ({package['license'] or 'see below'})"
        source = package["repository"] or f"https://crates.io/crates/{package['name']}"
        parts.append("\n\n".join([f"{'=' * 78}\n{title}\n{source}", *texts]))
    return "\n\n".join(parts) + "\n"


def build_ui():
    run("cargo", "build", "--release", "--locked", cwd=ROOT / "app")
    suffix = ".exe" if platform.system() == "Windows" else ""
    return Path(
        cargo_metadata("--no-deps")["target_directory"], "release/tmux-image-paste" + suffix
    )


def windows_installer(source, version, output, name=NAME, key="TmuxImagePaste"):
    size = sum(path.stat().st_size for path in source.rglob("*") if path.is_file())
    values = {
        "NAME": name,
        "KEY": key,
        "VERSION": version,
        "PUBLISHER": "tmux-image-paste",
        "SOURCE": source,
        "OUTPUT": output,
        "ICON": ROOT / "app/assets/app.ico",
        "SIZE_KB": size // 1024,
    }
    script = (ROOT / "packaging/windows.nsi").read_text(encoding="utf-8")
    for placeholder, value in values.items():
        script = script.replace(f"@{placeholder}@", str(value))
    path = ROOT / ".build/installer.nsi"
    path.write_text(script, encoding="utf-8-sig")
    nsis = shutil.which("makensis") or r"C:\Program Files (x86)\NSIS\makensis.exe"
    run(nsis, "/V2", "/WX", str(path))


def package_windows(engine, payload, version, output):
    folder = ROOT / "dist/desktop" / NAME
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(engine, folder / "engine")
    shutil.copy2(build_ui(), folder / f"{NAME}.exe")
    licenses = folder / "licenses"
    licenses.mkdir()
    for path in [*payload.glob("LICENSE*"), *(ROOT / "app/assets").rglob("LICENSE*")]:
        shutil.copy2(path, licenses / path.name)
    (licenses / "LICENSE.Rust-crates.txt").write_text(
        rust_licenses(WINDOWS_TARGET), encoding="utf-8"
    )
    manual.build(folder / "manual")
    windows_installer(folder, version, output)


def main():
    from desktop.core import VERSION

    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Windows":
        sys.exit("v0.3.0의 새 화면은 아직 Windows 설치 파일만 만들 수 있습니다.")
    check_versions(VERSION)
    if not args.skip_build:
        run(sys.executable, str(ROOT / "scripts/build.py"))
    system = platform.system()
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"
    target = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}[system]
    payload = ROOT / ".build/payload"
    shutil.rmtree(payload, ignore_errors=True)
    payload.mkdir(parents=True)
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
        ENGINE,
        "--paths",
        str(ROOT),
        "--distpath",
        str(ROOT / ".build/engine"),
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
        package_windows(
            ROOT / ".build/engine" / ENGINE, payload, VERSION, releases / (stem + "-setup.exe")
        )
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
