#!/usr/bin/env python3
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import manual  # noqa: E402

NAME = "tmux Image Paste"
ENGINE = "tmux-image-paste-engine"
APP_ID = "kimhongsu.tmux-image-paste"
LINUX_FORMAT = None  # "deb" or "arch", set by main() on Linux.
# Loaded while running, so they do not show up as linked libraries.
LINUX_DEPENDS = [
    "openssh-client",
    "xclip",
    "libvulkan1",
    # Loaded at run time, for a PC without a GPU.
    "libegl1",
    "libgl1-mesa-dri",
    "libxkbcommon-x11-0",
    "libwayland-client0",
]
# The same for the Arch Linux package.
ARCH_DEPENDS = [
    "openssh",
    "xclip",
    "vulkan-icd-loader",
    "libglvnd",
    "mesa",
    "libxkbcommon-x11",
    "wayland",
]
ARCH_OPTDEPENDS = [
    "wl-clipboard: images from the Wayland clipboard",
    "polkit: installing updates",
    "xdg-utils: opening links",
]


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


def rust_target():
    version = subprocess.run(["rustc", "-vV"], check=True, capture_output=True, text=True).stdout
    return next(line[6:] for line in version.splitlines() if line.startswith("host: "))


def rust_licenses():
    """License texts of every crate that ends up in the UI program."""
    target = rust_target()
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
    # The Arch build updates from its own file in latest.json (app/src/update.rs).
    env = {**os.environ, "TMUX_IMAGE_PASTE_PACKAGE": LINUX_FORMAT or ""}
    run("cargo", "build", "--release", "--locked", cwd=ROOT / "app", env=env)
    suffix = ".exe" if platform.system() == "Windows" else ""
    return Path(
        cargo_metadata("--no-deps")["target_directory"],
        "release/tmux-image-paste" + suffix,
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


def add_resources(folder, engine, payload):
    """What every system gets: the engine, the manual and the licenses."""
    shutil.copytree(engine, folder / "engine", symlinks=True)
    licenses = folder / "licenses"
    licenses.mkdir()
    for path in [*payload.glob("LICENSE*"), *(ROOT / "app/assets").rglob("LICENSE*")]:
        shutil.copy2(path, licenses / path.name)
    (licenses / "LICENSE.Rust-crates.txt").write_text(rust_licenses(), encoding="utf-8")
    manual.build(folder / "manual")


def package_windows(engine, payload, version, releases, stem):
    folder = ROOT / "dist/desktop" / NAME
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy2(build_ui(), folder / f"{NAME}.exe")
    add_resources(folder, engine, payload)
    windows_installer(folder, version, releases / f"{stem}-setup.exe")


def linked_packages(program):
    """The Debian packages that own the libraries the UI is linked with."""
    folder = ROOT / ".build/shlibdeps"
    (folder / "debian").mkdir(parents=True, exist_ok=True)
    (folder / "debian/control").write_text(
        "Source: tmux-image-paste\n\nPackage: tmux-image-paste\nArchitecture: any\n"
    )
    result = subprocess.run(
        ["dpkg-shlibdeps", "-O", str(program)],
        cwd=folder,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    return result.stdout.strip().removeprefix("shlibs:Depends=").split(", ")


def stage_linux(root):
    """The files both Linux packages install, under root."""
    folder = root / "opt/tmux-image-paste"
    folder.mkdir(parents=True)
    program = folder / "tmux-image-paste"
    shutil.copy2(build_ui(), program)
    # Wayland finds the window's icon by a desktop file with the name of the app id.
    desktop = root / f"usr/share/applications/{APP_ID}.desktop"
    desktop.parent.mkdir(parents=True)
    desktop.write_text(
        f"[Desktop Entry]\nType=Application\nName={NAME}\nExec=/opt/tmux-image-paste/tmux-image-paste\n"
        f"Icon={APP_ID}\nTerminal=false\nCategories=Utility;\nStartupWMClass={APP_ID}\n"
    )
    icon = root / f"usr/share/icons/hicolor/512x512/apps/{APP_ID}.png"
    icon.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "docs/images/icon.png", icon)
    return folder, program


def package_linux(engine, payload, version, releases, stem):
    if LINUX_FORMAT == "arch":
        package_arch(engine, payload, version, releases, stem)
        return
    package = ROOT / ".build/deb"
    shutil.rmtree(package, ignore_errors=True)
    folder, program = stage_linux(package)
    add_resources(folder, engine, payload)
    control = {
        "Package": "tmux-image-paste",
        "Version": version,
        "Architecture": stem.rsplit("-", 1)[1],
        "Maintainer": "tmux-image-paste <noreply@github.com>",
        "Depends": ", ".join([*LINUX_DEPENDS, *linked_packages(program)]),
        "Recommends": "wl-clipboard, pkexec | policykit-1, xdg-utils",
        "Description": "Clipboard images for remote tmux coding agents",
    }
    (package / "DEBIAN").mkdir()
    (package / "DEBIAN/control").write_text(
        "".join(f"{name}: {value}\n" for name, value in control.items())
    )
    output = releases / f"{stem}.deb"
    run("dpkg-deb", "--root-owner-group", "--build", str(package), str(output))


def arch_linked_packages(program):
    """The Arch packages that own the libraries the UI is linked with."""
    result = subprocess.run(["ldd", str(program)], check=True, capture_output=True, text=True)
    libraries = sorted(
        {
            parts[2]
            for line in result.stdout.splitlines()
            if len(parts := line.split()) >= 3 and parts[1] == "=>" and parts[2].startswith("/")
        }
    )
    owners = subprocess.run(
        ["pacman", "-Qqo", *libraries], check=True, capture_output=True, text=True
    )
    return sorted(set(owners.stdout.split()))


def package_arch(engine, payload, version, releases, stem):
    """An Arch Linux package made by makepkg from the same files as the .deb."""
    work = ROOT / ".build/arch"
    shutil.rmtree(work, ignore_errors=True)
    root = work / "root"
    folder, program = stage_linux(root)
    add_resources(folder, engine, payload)
    machine = {"amd64": "x86_64", "arm64": "aarch64"}[stem.rsplit("-", 1)[1]]
    depends = sorted({*ARCH_DEPENDS, *arch_linked_packages(program)})

    def array(items):
        return " ".join(f"'{item}'" for item in items)

    # The PyInstaller engine must not be stripped, and it has no debug symbols to split.
    (work / "PKGBUILD").write_text(
        "pkgname=tmux-image-paste\n"
        f"pkgver={version}\n"
        "pkgrel=1\n"
        "pkgdesc='Clipboard images for remote tmux coding agents'\n"
        f"arch=('{machine}')\n"
        "url='https://github.com/kimhongsu/tmux-image-paste'\n"
        "license=('MIT')\n"
        f"depends=({array(depends)})\n"
        f"optdepends=({array(ARCH_OPTDEPENDS)})\n"
        "options=('!strip' '!debug')\n"
        'package() {\n\tcp -a "$startdir/root/." "$pkgdir/"\n}\n'
    )
    built = work / "out"
    built.mkdir()
    env = {
        **os.environ,
        "PKGDEST": str(built),
        "BUILDDIR": str(work / "build"),
        "PKGEXT": ".pkg.tar.zst",
    }
    # --nodeps: the build machine does not need what the app needs at run time.
    run("makepkg", "--force", "--nodeps", "--noconfirm", cwd=work, env=env)
    (package,) = built.glob("*.pkg.tar.zst")
    output = releases / f"{stem}.pkg.tar.zst"
    shutil.move(package, output)


PACKAGERS = {"Windows": package_windows, "Linux": package_linux}


def main():
    from desktop.core import VERSION

    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    system = platform.system()
    if system not in PACKAGERS:
        # The source still has macOS code, but no macOS package is made or tested (v0.4.0).
        sys.exit(f"{system}용 설치 파일은 만들지 않습니다. Windows와 Linux만 지원합니다")
    if system == "Linux":
        # Arch Linux gets a pacman package, other systems the .deb.
        default = "arch" if Path("/etc/arch-release").exists() else "deb"
        parser.add_argument("--linux-format", choices=["deb", "arch"], default=default)
    args = parser.parse_args()
    global LINUX_FORMAT
    LINUX_FORMAT = getattr(args, "linux_format", None)
    check_versions(VERSION)
    if not args.skip_build:
        run(sys.executable, str(ROOT / "scripts/build.py"))
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64"
    target = {"Windows": "windows", "Linux": "linux"}[system]
    if LINUX_FORMAT == "arch":
        target = "arch-linux"
    payload = ROOT / ".build/payload"
    shutil.rmtree(payload, ignore_errors=True)
    payload.mkdir(parents=True)
    suffix = ".exe" if system == "Windows" else ""
    for name in [
        "cc-clip" + suffix,
        "cc-clip-linux-amd64",
        "cc-clip-linux-arm64",
        "LICENSE.cc-clip",
    ]:
        shutil.copy2(ROOT / "dist" / name, payload / name)
    for name in ["tmux-image-paste", "tmux.conf"]:
        shutil.copy2(ROOT / "src" / name, payload / name)
    for license_file in ROOT.glob("LICENSE*"):
        shutil.copy2(license_file, payload / license_file.name)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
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
    if system == "Windows":
        command.append("--windowed")
    if system == "Linux":
        command.extend(["--collect-submodules", "Xlib"])
    run(*command, str(ROOT / "desktop/main.py"))
    releases = ROOT / "dist/release"
    releases.mkdir(parents=True, exist_ok=True)
    stem = f"tmux-image-paste-{VERSION}-{target}-{arch}"
    PACKAGERS[system](ROOT / ".build/engine" / ENGINE, payload, VERSION, releases, stem)
    print(f"설치 파일: {releases}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
