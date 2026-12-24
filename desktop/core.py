import os
import platform
import subprocess
import sys
from pathlib import Path

VERSION = "0.4.0"
LABEL = "com.panghuli.tmux-image-paste.desktop"


def base_dir():
    override = os.environ.get("TMUX_IMAGE_PASTE_HOME")
    if override:
        return Path(override)
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "tmux-image-paste"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "tmux-image-paste"


def payload_file(name):
    """A bundled file. Source checkouts use the build output and src/ directly."""
    root = Path(__file__).resolve().parents[1]
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", root)) / "payload" / name
    return root / ("src" if name in ("tmux-image-paste", "tmux.conf") else "dist") / name


def macos_helper():
    if getattr(sys, "frozen", False):
        return (
            Path(sys.executable).parents[2]
            / "Helpers/tmux Image Paste Keys.app/Contents/MacOS/PasteBridge"
        )
    return Path(__file__).resolve().parents[1] / "dist/PasteBridge.app/Contents/MacOS/PasteBridge"


def executable_args(*args):
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).with_name("main.py")), *args]


def startup_path():
    if platform.system() == "Darwin":
        return Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
    return Path.home() / ".config/autostart/tmux-image-paste.desktop"


def startup(enable, ui_exe):
    """Start the UI in the tray at login. Replaces the entry written by v0.2."""
    args = [str(ui_exe), "--tray"]
    system = platform.system()
    if system == "Darwin":
        import plistlib

        # The file alone takes effect at the next login. Unloading the job now would end the
        # running app, because launchd started it.
        path = startup_path()
        if enable:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(
                plistlib.dumps({"Label": LABEL, "ProgramArguments": args, "RunAtLoad": True})
            )
        else:
            path.unlink(missing_ok=True)
    elif system == "Windows":
        import winreg

        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
        ) as key:
            if enable:
                winreg.SetValueEx(
                    key, "TmuxImagePaste", 0, winreg.REG_SZ, subprocess.list2cmdline(args)
                )
            else:
                try:
                    winreg.DeleteValue(key, "TmuxImagePaste")
                except FileNotFoundError:
                    pass
    else:
        path = startup_path()
        if enable:
            path.parent.mkdir(parents=True, exist_ok=True)
            quoted = " ".join(
                '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"' for arg in args
            )
            path.write_text(
                f"[Desktop Entry]\nType=Application\nName=tmux Image Paste\nExec={quoted}\nTerminal=false\n"
            )
        else:
            path.unlink(missing_ok=True)
