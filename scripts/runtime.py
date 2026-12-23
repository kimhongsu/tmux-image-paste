#!/usr/bin/env python3
import json
import os
import shlex
import subprocess
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
REMOTE = ".local/share/tmux-image-paste"


def main():
    config = json.loads((BASE / "config.json").read_text())
    host, port, remote_port = config["host"], config["port"], config["remote_port"]
    for _ in range(20):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                if json.load(response).get("service") == "cc-clip":
                    break
        except OSError:
            time.sleep(1)
    else:
        raise SystemExit("클립보드 서비스가 준비되지 않았습니다")
    token = BASE / "state/home/.cache/cc-clip/session.token"
    with token.open("rb") as data:
        script = f'umask 077; cat > "$HOME/{REMOTE}/state/home/.cache/cc-clip/session.token"'
        subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                host,
                "sh -c " + shlex.quote(script),
            ],
            stdin=data,
            check=True,
        )
    os.execv(
        "/usr/bin/ssh",
        [
            "ssh",
            "-N",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            "-o",
            "ConnectTimeout=10",
            "-R",
            f"127.0.0.1:{remote_port}:127.0.0.1:{port}",
            host,
        ],
    )


if __name__ == "__main__":
    main()
