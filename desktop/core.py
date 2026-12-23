import json
import os
import platform
import re
import shlex
import socket
import subprocess
import sys
from pathlib import Path

VERSION = "0.2.1"
REMOTE = ".local/share/tmux-image-paste"
LABEL = "com.panghuli.tmux-image-paste.desktop"
# Non-interactive SSH commands skip .zshrc/.bashrc, where Nix and Homebrew usually set PATH.
REMOTE_PATH = (
    'export PATH="$PATH:$HOME/.nix-profile/bin:/etc/profiles/per-user/$USER/bin'
    ":/run/current-system/sw/bin:/nix/var/nix/profiles/default/bin"
    ':/home/linuxbrew/.linuxbrew/bin:$HOME/.local/bin:/usr/local/bin"'
)


def base_dir():
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "tmux-image-paste"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "tmux-image-paste"


def payload_dir():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "payload"


def macos_helper():
    if getattr(sys, "frozen", False):
        return (
            Path(sys.executable).parents[1]
            / "Helpers/tmux Image Paste Keys.app/Contents/MacOS/PasteBridge"
        )
    return Path(__file__).resolve().parents[1] / "dist/PasteBridge.app/Contents/MacOS/PasteBridge"


def executable_args(*args):
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).with_name("main.py")), *args]


def validate_config(config):
    host = config["host"].strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]*", host):
        raise ValueError(
            "SSH alias 또는 user@example.com 형식으로 입력하세요. 공백이나 명령 옵션은 넣을 수 없습니다."
        )
    result = {"host": host}
    for key, default in [("port", 18339), ("remote_port", 18339), ("ssh_port", 0)]:
        value = int(config.get(key) or default)
        if (key == "ssh_port" and value == 0) or 1024 <= value <= 65535:
            result[key] = value
        elif key == "ssh_port" and 1 <= value <= 65535:
            result[key] = value
        else:
            raise ValueError("SSH 포트는 1–65535, 터널 포트는 1024–65535 범위여야 합니다.")
    return result


def ssh_args(config, copy=False):
    args = ["scp" if copy else "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    if config.get("ssh_port"):
        args.extend(["-P" if copy else "-p", str(config["ssh_port"])])
    return args


def run(args, **kwargs):
    if platform.system() == "Windows":
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    # Text-mode pipes on Windows turn "\n" into "\r\n", which breaks scripts sent to Linux.
    if "input" in kwargs:
        kwargs["input"] = kwargs["input"].encode("utf-8")
    result = subprocess.run(args, capture_output=True, timeout=180, check=False, **kwargs)
    stdout, stderr = (
        data.decode("utf-8", errors="replace").strip() for data in (result.stdout, result.stderr)
    )
    if result.returncode:
        raise RuntimeError(stderr or stdout or f"프로그램 종료 코드: {result.returncode}")
    return stdout


def remote_install_script(remote_port):
    return f"""{REMOTE_PATH}
set -eu
base="$HOME/{REMOTE}"
umask 077
mkdir -p "$base/state/home/.cache/cc-clip"
rc="$HOME/.tmux.conf"
xdg="${{XDG_CONFIG_HOME:-$HOME/.config}}/tmux/tmux.conf"
if [ ! -e "$rc" ] && [ -f "$xdg" ]; then rc="$xdg"; fi
# Oh my tmux! forbids editing its main file; customizations belong in the .local copy.
if grep -qF 'Oh my tmux!' "$rc" 2>/dev/null; then rc="$rc.local"; fi
mv "$base/cc-clip.new" "$base/cc-clip"
chmod 700 "$base/cc-clip" "$base/tmux-image-paste"
printf '%s\\n' {remote_port} > "$base/port"
printf '%s\\n' "$rc" > "$base/rc-path"
line='source-file ~/.local/share/tmux-image-paste/tmux.conf'
touch "$rc"
if ! grep -Fqx "$line" "$rc"; then
    cp -p "$rc" "$base/tmux.conf.before"
    if head -n 1 "$rc" | grep -q '^# : <<'; then
        # The end of this file is also run as a shell script, so insert after its first line.
        {{ head -n 1 "$rc"; printf '%s\\n' "$line"; tail -n +2 "$rc"; }} > "$base/tmux.conf.new"
        cat "$base/tmux.conf.new" > "$rc"
        rm "$base/tmux.conf.new"
    else
        printf '\\n%s\\n' "$line" >> "$rc"
    fi
fi
if tmux list-sessions >/dev/null 2>&1; then tmux source-file "$base/tmux.conf"; fi
"""


def install_remote(config, progress):
    progress("SSH 서버에 연결하는 중…")
    args = ssh_args(config)
    target = run(
        [*args, config["host"], f"{REMOTE_PATH}; uname -s; uname -m; command -v tmux"]
    ).splitlines()
    if len(target) != 3 or target[0] != "Linux" or target[1] not in ("x86_64", "aarch64", "arm64"):
        raise RuntimeError("원격 서버는 tmux가 설치된 Linux x86_64/arm64여야 합니다.")
    binding = run(
        [*args, config["host"], f"{REMOTE_PATH}; tmux list-keys -T root F12 2>/dev/null || true"]
    )
    if binding and f"{REMOTE}/tmux-image-paste" not in binding:
        raise RuntimeError(
            "원격 tmux의 F12에 이미 다른 기능이 지정되어 있어 설치를 중단했습니다. 기존 설정은 바꾸지 않았습니다."
        )
    progress("원격 구성 요소를 업로드하는 중…")
    run([*args, config["host"], f'umask 077; mkdir -p "$HOME/{REMOTE}"'])
    arch = "amd64" if target[1] == "x86_64" else "arm64"
    for source, name in [
        (f"cc-clip-linux-{arch}", "cc-clip.new"),
        ("tmux-image-paste", "tmux-image-paste"),
        ("tmux.conf", "tmux.conf"),
    ]:
        run(
            [
                *ssh_args(config, copy=True),
                str(payload_dir() / source),
                f"{config['host']}:{REMOTE}/{name}",
            ]
        )
    run([*args, config["host"], "sh -s"], input=remote_install_script(config["remote_port"]))


def check_local_port(port, owned_port=None):
    if port == owned_port:
        return
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    except OSError as error:
        raise RuntimeError(
            "로컬 터널 포트가 이미 사용 중입니다. 포트를 바꾸거나 이전 버전을 중지하세요."
        ) from error


def health_probe_command(port):
    script = f"""exec 3<>/dev/tcp/127.0.0.1/{int(port)}
printf 'GET /health HTTP/1.0\\r\\n\\r\\n' >&3
for ((i=0; i<24; i++)); do
    IFS= read -r -t 3 line <&3 || exit 1
    case "$line" in *'"service":"cc-clip"'*) exit 0;; esac
done
exit 1"""
    return "bash -c " + shlex.quote(script)


def save_config(config):
    base = base_dir()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    (base / "state/home").mkdir(parents=True, exist_ok=True, mode=0o700)
    path = base / "config.json"
    path.write_text(json.dumps(config, indent=2) + "\n")
    path.chmod(0o600)


def load_config():
    return validate_config(json.loads((base_dir() / "config.json").read_text()))


def startup_path():
    if platform.system() == "Darwin":
        return Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
    return Path.home() / ".config/autostart/tmux-image-paste.desktop"


def startup(enable):
    args = executable_args("--background")
    system = platform.system()
    if system == "Darwin":
        import plistlib

        path = startup_path()
        if path.exists():
            subprocess.run(
                ["launchctl", "bootout", f"gui/{os.getuid()}", str(path)],
                check=False,
                capture_output=True,
            )
            path.unlink()
        if enable:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "Label": LABEL,
                "ProgramArguments": args,
                "RunAtLoad": True,
                "KeepAlive": True,
                "ThrottleInterval": 10,
                "StandardOutPath": str(base_dir() / "background.log"),
                "StandardErrorPath": str(base_dir() / "background.log"),
            }
            path.write_bytes(plistlib.dumps(data))
            run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)])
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


def launch_background():
    log = (base_dir() / "background.log").open("ab")
    options = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
    if platform.system() == "Windows":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    subprocess.Popen(executable_args("--background"), **options)
