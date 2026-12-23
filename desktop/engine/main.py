import json
import os
import secrets
import signal
import sys
import threading
import time
import urllib.request

from desktop.core import VERSION, base_dir, startup
from desktop.engine import procs
from desktop.engine.api import ApiServer
from desktop.engine.components import DIRECT
from desktop.engine.files import write_private
from desktop.engine.logs import LogBook
from desktop.engine.manager import Engine
from desktop.engine.store import Store

STOP_SECONDS = 20


class InstanceLock:
    """The OS releases this lock however the process ends, unlike control.json."""

    def __init__(self, base):
        self.file = open(base / "engine.lock", "a+b")

    def acquire(self):
        try:
            if procs.WINDOWS:
                import msvcrt

                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def release(self):
        self.file.close()


def read_control(base):
    try:
        data = json.loads((base / "control.json").read_text(encoding="utf-8"))
        return data if data.get("port") and data.get("token") else None
    except (OSError, ValueError, AttributeError):
        return None


def request(control, method, path):
    """Whether the engine described by control.json accepts the request."""
    try:
        call = urllib.request.Request(
            f"http://127.0.0.1:{int(control['port'])}{path}",
            headers={"Authorization": f"Bearer {control['token']}"},
            method=method,
        )
        with DIRECT.open(call, timeout=3) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def stop_v02(base):
    """v0.2 holds the port and deletes control.json as its very last step."""
    control = read_control(base)
    if not control or "version" in control or not request(control, "POST", "/stop"):
        return
    deadline = time.monotonic() + STOP_SECONDS
    while (base / "control.json").exists() and time.monotonic() < deadline:
        time.sleep(0.2)


def stop_engine():
    """Used by the uninstaller."""
    if not os.environ.get("TMUX_IMAGE_PASTE_HOME"):
        startup(False, "")
    base = base_dir()
    if not base.is_dir():
        return 0
    stop_v02(base)
    control = read_control(base)
    if control:
        request(control, "POST", "/quit")
    lock = InstanceLock(base)
    deadline = time.monotonic() + STOP_SECONDS
    while not lock.acquire():
        if time.monotonic() > deadline:
            return 1
        time.sleep(0.2)
    lock.release()
    return 0


def acquire_or_find(base, lock):
    """True when this process should run, False when another engine already does."""
    deadline = time.monotonic() + STOP_SECONDS
    while not lock.acquire():
        control = read_control(base)
        if control and request(control, "GET", "/state"):
            return False
        # The other engine is starting or shutting down.
        if time.monotonic() > deadline:
            raise SystemExit("다른 엔진이 응답하지 않습니다.")
        time.sleep(0.2)
    return True


def main(arguments):
    ui_exe = ""
    if "--ui-exe" in arguments[:-1]:
        ui_exe = arguments[arguments.index("--ui-exe") + 1]
    if os.environ.get("TMUX_IMAGE_PASTE_HOME"):
        ui_exe = ""  # A test folder must never change the real autostart entry.
    base = base_dir()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = InstanceLock(base)
    if not acquire_or_find(base, lock):
        return 0
    log = LogBook(base)

    def crashed(kind, error, *_):
        log.write("error", f"엔진 오류: {kind.__name__}: {error}")

    sys.excepthook = crashed
    threading.excepthook = lambda details: crashed(details.exc_type, details.exc_value)
    try:
        procs.contain()
    except OSError as error:
        log.write("warn", f"하위 프로세스 보호를 설정하지 못했습니다: {error}")
    stop_v02(base)
    # Tests replace ssh, cc-clip and the keyboard hook with harmless programs.
    commands = json.loads(os.environ.get("TMUX_IMAGE_PASTE_COMMANDS", "{}"))
    engine = Engine(Store(base), log, ui_exe, commands=commands)
    token = secrets.token_hex(32)
    log.redact(token)
    server = ApiServer(engine, token)
    for name in ("SIGTERM", "SIGINT"):
        signal.signal(getattr(signal, name), lambda *_: engine.closing.set())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    path = base / "control.json"
    try:
        engine.start()
        control = {
            "port": server.server_port,
            "token": token,
            "pid": os.getpid(),
            "version": VERSION,
        }
        write_private(path, json.dumps(control))
        while not engine.closing.wait(1):
            pass  # Waking up lets Python run signal handlers on Windows.
    finally:
        path.unlink(missing_ok=True)
        engine.stop()
        server.server_close()
        lock.release()
    return 0
