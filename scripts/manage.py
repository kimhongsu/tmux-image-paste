#!/usr/bin/env python3
import argparse
import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = Path.home() / ".local/share/tmux-image-paste"
LABEL = "com.panghuli.tmux-image-paste"
SOURCE_LINE = "source-file ~/.local/share/tmux-image-paste/tmux.conf"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def port(value):
    value = int(value)
    if not 1024 <= value <= 65535:
        raise argparse.ArgumentTypeError("포트는 1024–65535 범위여야 합니다")
    return value


def host_alias(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise argparse.ArgumentTypeError("~/.ssh/config에 있는 host alias를 사용하세요")
    return value


def service_configs(base, config, python):
    common = {
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "EnvironmentVariables": {"PATH": f"{base}:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }
    commands = {
        "clipboard": [str(base / "cc-clip"), "serve", "--port", str(config["port"])],
        "tunnel": [python, str(base / "runtime.py")],
        "keys": [str(base / "PasteBridge.app/Contents/MacOS/PasteBridge")],
    }
    result = {}
    for name, args in commands.items():
        env = dict(common["EnvironmentVariables"])
        if name == "clipboard":
            env["HOME"] = str(base / "state/home")
        result[name] = {
            **common,
            "Label": f"{LABEL}.{name}",
            "ProgramArguments": args,
            "EnvironmentVariables": env,
            "StandardOutPath": str(base / f"{name}.log"),
            "StandardErrorPath": str(base / f"{name}.log"),
        }
    return result


def remote_install(remote_port):
    return f"""set -eu
if [ ! -e "$HOME/.tmux.conf" ] && [ -f "${{XDG_CONFIG_HOME:-$HOME/.config}}/tmux/tmux.conf" ]; then
    echo 'Existing XDG tmux configuration is not supported by this installer; nothing was replaced.' >&2
    exit 1
fi
base="$HOME/.local/share/tmux-image-paste"
umask 077
mkdir -p "$base/state/home/.cache/cc-clip"
mv "$base/cc-clip.new" "$base/cc-clip"
chmod 700 "$base/cc-clip" "$base/tmux-image-paste"
printf '%s\\n' {remote_port} > "$base/port"
line='{SOURCE_LINE}'
touch ~/.tmux.conf
if ! grep -Fqx "$line" ~/.tmux.conf; then
    cp -p ~/.tmux.conf "$base/tmux.conf.before"
    printf '\\n%s\\n' "$line" >> ~/.tmux.conf
fi
if tmux list-sessions >/dev/null 2>&1; then
    tmux source-file "$base/tmux.conf"
fi
"""


def stop_services():
    for name in ["keys", "tunnel", "clipboard"]:
        path = Path.home() / f"Library/LaunchAgents/{LABEL}.{name}.plist"
        if path.exists():
            subprocess.run(
                ["launchctl", "bootout", f"gui/{os.getuid()}", str(path)],
                check=False,
                capture_output=True,
            )


def install(args):
    dist = ROOT / "dist"
    if not (dist / "PasteBridge.app").exists():
        raise SystemExit("먼저 python3 scripts/build.py를 실행하세요")
    target = run(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        args.host,
        "uname -s; uname -m; command -v tmux; command -v python3",
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    if len(target) != 4 or target[0] != "Linux" or target[1] not in ["x86_64", "aarch64", "arm64"]:
        raise SystemExit("원격 서버는 tmux와 Python 3이 설치된 Linux amd64/arm64여야 합니다")
    binding = run(
        "ssh",
        args.host,
        "tmux list-keys -T root C-v 2>/dev/null || true",
        capture_output=True,
        text=True,
    ).stdout
    if binding and ".local/share/tmux-image-paste/tmux-image-paste" not in binding:
        raise SystemExit(
            "원격 tmux에 이미 Control+V 설정이 있어 중단했습니다. 기존 설정은 바꾸지 않았습니다"
        )
    arch = "amd64" if target[1] == "x86_64" else "arm64"
    config = {"host": args.host, "port": args.port, "remote_port": args.remote_port or args.port}
    run("ssh", args.host, "umask 077; mkdir -p ~/.local/share/tmux-image-paste")
    for source, name in [
        (dist / f"cc-clip-linux-{arch}", "cc-clip.new"),
        (ROOT / "src/tmux-image-paste", "tmux-image-paste"),
        (ROOT / "src/tmux.conf", "tmux.conf"),
    ]:
        run("scp", str(source), f"{args.host}:.local/share/tmux-image-paste/{name}")
    run("ssh", args.host, "sh -s", input=remote_install(config["remote_port"]), text=True)
    stop_services()
    BASE.mkdir(parents=True, exist_ok=True)
    (BASE / "state/home").mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ["cc-clip", "pngpaste", "LICENSE.cc-clip", "LICENSE.pngpaste"]:
        shutil.copy2(dist / name, BASE / name)
    shutil.copytree(dist / "PasteBridge.app", BASE / "PasteBridge.app", dirs_exist_ok=True)
    shutil.copy2(ROOT / "scripts/runtime.py", BASE / "runtime.py")
    (BASE / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    agents = Path.home() / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    for name, service in service_configs(BASE, config, sys.executable).items():
        path = agents / f"{LABEL}.{name}.plist"
        with path.open("wb") as file:
            plistlib.dump(service, file)
        run("launchctl", "bootstrap", f"gui/{os.getuid()}", str(path))
    print(f"설치 위치: {BASE}")
    print("시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용에서 PasteBridge를 허용하세요.")
    print("이미지를 복사하고 원격 tmux에서 ⌘V를 누르세요. 일반 텍스트 붙여넣기는 그대로입니다.")


def uninstall():
    config = json.loads((BASE / "config.json").read_text())
    script = """set -eu
python3 - <<'PY'
from pathlib import Path
path = Path.home() / '.tmux.conf'
if path.exists():
    line = 'source-file ~/.local/share/tmux-image-paste/tmux.conf'
    path.write_text(''.join(row for row in path.read_text().splitlines(keepends=True) if row.strip() != line))
PY
binding=$(tmux list-keys -T root C-v 2>/dev/null || true)
case "$binding" in
    *'.local/share/tmux-image-paste/tmux-image-paste'*) tmux unbind-key -n C-v ;;
esac
"""
    run("ssh", config["host"], "sh -s", input=script, text=True)
    stop_services()
    for name in ["keys", "tunnel", "clipboard"]:
        (Path.home() / f"Library/LaunchAgents/{LABEL}.{name}.plist").unlink(missing_ok=True)
    print(
        "백그라운드 서비스와 tmux 설정을 제거했습니다. 이미지, token, 소스 파일은 남아 있으니 필요하면 직접 삭제하세요."
    )


def doctor():
    config = json.loads((BASE / "config.json").read_text())
    for name in ["clipboard", "tunnel", "keys"]:
        result = run(
            "launchctl",
            "print",
            f"gui/{os.getuid()}/{LABEL}.{name}",
            capture_output=True,
            text=True,
        )
        if "state = running" not in result.stdout:
            raise SystemExit(
                f"{name}이(가) 실행 중이 아닙니다. 로그를 확인하세요: {BASE / (name + '.log')}"
            )
        print(f"{name}: 실행 중")
    code = f'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:{config["remote_port"]}/health", timeout=5).read().decode())'
    run("ssh", config["host"], "python3 -c " + shlex.quote(code))


def main():
    parser = argparse.ArgumentParser(description="Mac → SSH → tmux 이미지 붙여넣기")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install", help="이 Mac과 지정한 Linux 서버에 설치")
    setup.add_argument("--host", required=True, type=host_alias, help="SSH 설정의 host alias")
    setup.add_argument("--port", type=port, default=18339, help="로컬 클립보드 서비스 포트")
    setup.add_argument("--remote-port", type=port, help="원격 SSH 터널 포트(기본값은 로컬과 동일)")
    commands.add_parser("doctor", help="서비스와 SSH 터널 확인")
    commands.add_parser("uninstall", help="서비스와 단축키 제거(업로드한 이미지는 유지)")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("이 스크립트는 로컬 macOS와 원격 Linux만 지원합니다")
    if args.command == "install":
        install(args)
    elif args.command == "doctor":
        doctor()
    else:
        uninstall()


if __name__ == "__main__":
    main()
