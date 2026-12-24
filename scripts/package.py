#!/usr/bin/env python3
import argparse
import json
import os
import platform
import plistlib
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
MACOS_VERSION = "13.0"
MAC_ARCH = None  # Set by main() on a Mac.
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
    if MAC_ARCH:
        return {"arm64": "aarch64", "x86_64": "x86_64"}[MAC_ARCH] + "-apple-darwin"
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
    target = ["--target", rust_target()] if MAC_ARCH else []
    # The Arch build updates from its own file in latest.json (app/src/update.rs).
    env = {**os.environ, "TMUX_IMAGE_PASTE_PACKAGE": LINUX_FORMAT or ""}
    run("cargo", "build", "--release", "--locked", *target, cwd=ROOT / "app", env=env)
    suffix = ".exe" if platform.system() == "Windows" else ""
    return Path(
        cargo_metadata("--no-deps")["target_directory"],
        *target[1:],
        "release/tmux-image-paste" + suffix,
    )


def check_mac_programs(app):
    """Every program and library must run on the wanted CPU, and Apple Silicon needs signatures."""
    checked, problems = 0, []
    for path in app.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as file:
            if file.read(4) not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                continue
        found = subprocess.run(
            ["lipo", "-archs", str(path)], check=True, capture_output=True, text=True
        ).stdout.split()
        if MAC_ARCH not in found:
            problems.append(f"{path.relative_to(app)}: {MAC_ARCH}용이 아닙니다: {found}")
        signature = subprocess.run(
            ["codesign", "--verify", "--strict", "--all-architectures", str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
        if signature.returncode:
            problems.append(signature.stderr.strip())
        checked += 1
    if problems or not checked:
        sys.exit("\n".join(["Mac 실행 파일 확인에 실패했습니다:", *problems]))
    print(f"{MAC_ARCH} 실행 파일과 library {checked}개를 확인했습니다")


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


def package_macos(engine, payload, version, releases, stem):
    app = ROOT / "dist/desktop" / f"{NAME}.app"
    shutil.rmtree(app, ignore_errors=True)
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    program = contents / "MacOS" / NAME
    shutil.copy2(build_ui(), program)
    add_resources(contents / "Resources", engine, payload)
    icon = contents / "Resources/app.icns"
    run("sips", "-s", "format", "icns", str(ROOT / "docs/images/icon.png"), "--out", str(icon))
    helper = contents / "Helpers/tmux Image Paste Keys.app"
    shutil.copytree(ROOT / "dist/PasteBridge.app", helper, symlinks=True)
    info = {
        "CFBundleIdentifier": "com.panghuli.tmux-image-paste",
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleExecutable": NAME,
        "CFBundleIconFile": "app",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": MACOS_VERSION,
        # The app itself shows a Dock icon while its window is open.
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    # PyInstaller signs the library in a framework, but not the framework around it.
    for framework in list(app.rglob("*.framework")):
        run("codesign", "--force", "--sign", "-", str(framework))
    run("codesign", "--force", "--sign", "-", str(app))
    run("codesign", "--verify", "--deep", "--strict", str(app))
    check_mac_programs(app)
    # For scripts/sign_macos.py, which needs an Apple certificate.
    archive = ROOT / "dist/desktop" / f"{stem}.zip"
    run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(archive))
    disk = ROOT / ".build/disk"
    shutil.rmtree(disk, ignore_errors=True)
    disk.mkdir()
    run("ditto", str(app), str(disk / app.name))
    (disk / "Applications").symlink_to("/Applications")
    image = releases / f"{stem}.dmg"
    run(
        *["hdiutil", "create", "-ov", "-volname", NAME, "-srcfolder", str(disk)],
        *["-format", "UDZO", str(image)],
    )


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


PACKAGERS = {"Windows": package_windows, "Darwin": package_macos, "Linux": package_linux}


def main():
    from desktop.core import VERSION

    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    system = platform.system()
    if system == "Darwin":
        # An Intel Mac can build for Apple Silicon.
        parser.add_argument("--mac-arch", choices=["arm64", "x86_64"], default=platform.machine())
    if system == "Linux":
        # Arch Linux gets a pacman package, other systems the .deb.
        default = "arch" if Path("/etc/arch-release").exists() else "deb"
        parser.add_argument("--linux-format", choices=["deb", "arch"], default=default)
    args = parser.parse_args()
    global MAC_ARCH, LINUX_FORMAT
    MAC_ARCH = getattr(args, "mac_arch", None)
    LINUX_FORMAT = getattr(args, "linux_format", None)
    check_versions(VERSION)
    if not args.skip_build:
        target = ["--mac-arch", MAC_ARCH] if MAC_ARCH else []
        run(sys.executable, str(ROOT / "scripts/build.py"), *target)
    machine = (MAC_ARCH or platform.machine()).lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64"
    target = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}[system]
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
        "LICENSE.pngpaste",
    ]:
        shutil.copy2(ROOT / "dist" / name, payload / name)
    for name in ["tmux-image-paste", "tmux.conf"]:
        shutil.copy2(ROOT / "src" / name, payload / name)
    for license_file in ROOT.glob("LICENSE*"):
        shutil.copy2(license_file, payload / license_file.name)
    if system == "Darwin":
        shutil.copy2(ROOT / "dist/pngpaste", payload / "pngpaste")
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
        command.append("--windowed")  # On a Mac this would make a second app.
    if MAC_ARCH:
        command.extend(["--target-arch", MAC_ARCH])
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
