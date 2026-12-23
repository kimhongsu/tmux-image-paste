import json
import os
import platform
import secrets
import signal
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from desktop.core import (
    REMOTE,
    base_dir,
    executable_args,
    health_probe_command,
    load_config,
    payload_dir,
    run,
    ssh_args,
)


def control(action):
    try:
        data = json.loads((base_dir() / "control.json").read_text())
        request = urllib.request.Request(
            f"http://127.0.0.1:{data['port']}/{action}",
            headers={"Authorization": "Bearer " + data["token"]},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)
    except (OSError, ValueError):
        return {"running": False}


def stop_background():
    control("stop")
    deadline = time.monotonic() + 15
    while control("status").get("running"):
        if time.monotonic() >= deadline:
            raise RuntimeError(
                "백그라운드 서비스가 아직 종료되지 않았습니다. 로그를 확인한 뒤 다시 시도하세요."
            )
        time.sleep(0.2)


def main():
    if control("status").get("running"):
        return
    config = load_config()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    auth = secrets.token_hex(32)
    state = {"phase": "starting", "connected": False}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + auth:
                self.send_error(403)
                return
            if self.path == "/stop":
                stop.set()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"running": True, **state}).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    path = base_dir() / "control.json"
    path.write_text(json.dumps({"port": server.server_port, "token": auth}))
    path.chmod(0o600)
    env = {
        **os.environ,
        "HOME": str(base_dir() / "state/home"),
        "PATH": str(payload_dir()) + os.pathsep + os.environ.get("PATH", ""),
    }
    if platform.system() == "Windows":
        env["USERPROFILE"] = env["HOME"]
    children = []
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if platform.system() == "Windows" else {}

    def start(args, child_env=None):
        child = subprocess.Popen(args, env=child_env, stdin=subprocess.DEVNULL, **flags)
        children.append(child)
        return child

    try:
        suffix = ".exe" if platform.system() == "Windows" else ""
        daemon = start(
            [str(payload_dir() / ("cc-clip" + suffix)), "serve", "--port", str(config["port"])], env
        )
        token_file = base_dir() / "state/home/.cache/cc-clip/session.token"
        for _ in range(40):
            if daemon.poll() is not None:
                raise RuntimeError(
                    "클립보드 서비스를 시작하지 못했습니다. 포트가 사용 중인지 확인하세요."
                )
            if token_file.exists():
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{config['port']}/health", timeout=1
                    ):
                        break
                except OSError:
                    pass
            stop.wait(0.25)
        else:
            raise RuntimeError("클립보드 서비스가 준비되지 않았습니다.")
        keys = start(executable_args("--keys"))
        while not stop.is_set():
            state.update(phase="connecting", connected=False)
            children[:] = [child for child in children if child.poll() is None]
            if daemon.poll() is not None:
                raise RuntimeError(
                    "클립보드 서비스가 종료되었습니다. 로그를 확인하고 다시 설치하세요."
                )
            script = f'umask 077; cat > "$HOME/{REMOTE}/state/home/.cache/cc-clip/session.token"'
            tunnel = None
            try:
                run([*ssh_args(config), config["host"], script], input=token_file.read_text())
                tunnel = start(
                    [
                        *ssh_args(config),
                        "-N",
                        "-T",
                        "-o",
                        "ExitOnForwardFailure=yes",
                        "-o",
                        "ServerAliveInterval=15",
                        "-o",
                        "ServerAliveCountMax=3",
                        "-R",
                        f"127.0.0.1:{config['remote_port']}:127.0.0.1:{config['port']}",
                        config["host"],
                    ]
                )
                for attempt in range(3):
                    try:
                        run(
                            [
                                *ssh_args(config),
                                config["host"],
                                health_probe_command(config["remote_port"]),
                            ]
                        )
                        break
                    except RuntimeError:
                        if attempt == 2 or tunnel.poll() is not None:
                            raise
                        stop.wait(0.5)
                state.update(phase="ready", connected=True, error="")
                while not stop.wait(0.5) and tunnel.poll() is None:
                    if daemon.poll() is not None:
                        raise RuntimeError("클립보드 서비스가 종료되었습니다.")
                    if platform.system() in ("Darwin", "Windows") and keys.poll() is not None:
                        raise RuntimeError(
                            "단축키 감지가 종료되었습니다. 로그와 시스템 권한을 확인하세요."
                        )
            except (OSError, RuntimeError) as error:
                state.update(phase="error", connected=False, error=str(error))
                if tunnel is not None and tunnel.poll() is None:
                    tunnel.terminate()
                    tunnel.wait(timeout=5)
                print(str(error), flush=True)
            if not stop.is_set():
                stop.wait(10)
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
        server.shutdown()
        path.unlink(missing_ok=True)
