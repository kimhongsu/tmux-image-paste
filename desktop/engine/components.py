"""The two helpers shared by every server: the clipboard service and the shortcut helper."""

import json
import os
import platform
import socket
import subprocess
import threading
import time
import urllib.request
from collections import deque

from desktop.core import executable_args, macos_helper, payload_file
from desktop.engine import procs

MAX_CRASHES = 3
CRASH_WINDOW = 60
READY_SECONDS = 15
HEALTH_SECONDS = 60

# Never send loopback requests, which carry the token, through a configured proxy.
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Clock:
    """Tests replace this to run without real waiting."""

    def time(self):
        return time.time()

    def monotonic(self):
        return time.monotonic()

    def wait(self, event, seconds):
        return event.wait(seconds)


class Component(threading.Thread):
    """Keeps one child process running while it is wanted."""

    fail_code = ""
    fail_message = ""

    def __init__(self, base, log, clock):
        super().__init__(daemon=True, name=type(self).__name__)
        self.base, self.log, self.clock = base, log, clock
        self.changed = threading.Event()
        self.wanted = False
        self.closed = False
        self.failed = False
        self.restarting = False
        self.crashes = deque(maxlen=MAX_CRASHES)
        self.problem = ("", "")
        self.output = ""

    def status(self):
        code, message = self.problem
        return {"ok": not code, "code": code, "message": message}

    def want(self, wanted):
        if wanted != self.wanted:
            self.wanted = wanted
            self.changed.set()

    def restart(self):
        self.restarting = True
        self.changed.set()

    def close(self):
        self.closed = True
        self.changed.set()

    def blocked(self):
        """Return (code, message) while the child cannot run."""

    def launch(self):
        raise NotImplementedError

    def ready(self, process):
        """Called once after launch. Raises RuntimeError if the child is unusable."""

    def healthy(self):
        return True

    def finished(self, code):
        """Whether this exit code means there is nothing left to do."""
        return False

    def stopped(self):
        pass

    def report(self, code, message):
        if (code, message) != self.problem:
            self.problem = (code, message)
            if code:
                self.log("error", message)

    def leave(self):
        return self.closed or self.restarting or not self.wanted

    def run(self):
        while not self.closed:
            self.changed.clear()
            if self.restarting:
                self.restarting = self.failed = False
                self.crashes.clear()
            if self.closed:
                break
            if not self.wanted or self.failed:
                self.clock.wait(self.changed, 3600)
                continue
            reason = self.blocked()
            if reason:
                self.report(*reason)
                self.clock.wait(self.changed, 2)
                continue
            try:
                done = self._supervise()
            except (OSError, RuntimeError) as error:
                self._crashed(str(error))
            else:
                if done:
                    self.changed.wait()

    def _supervise(self):
        process = self.launch()
        try:
            self.ready(process)
            self.report("", "")
            checked = self.clock.monotonic()
            misses = 0
            while not self.leave():
                code = process.poll()
                if code is not None:
                    if self.finished(code):
                        return True
                    raise RuntimeError(f"종료 코드 {code}. {self.output}".strip())
                if self.clock.monotonic() - checked >= HEALTH_SECONDS:
                    checked = self.clock.monotonic()
                    misses = 0 if self.healthy() else misses + 1
                    if misses == MAX_CRASHES:
                        raise RuntimeError("응답 없음")
                self.clock.wait(self.changed, 0.3)
                if not self.leave():
                    self.changed.clear()
        finally:
            self.stopped()
            procs.stop(process)
        return False

    def _crashed(self, reason):
        if self.leave():
            return
        now = self.clock.monotonic()
        self.crashes.append(now)
        if len(self.crashes) == MAX_CRASHES and now - self.crashes[0] <= CRASH_WINDOW:
            self.failed = True
            self.report(self.fail_code, f"{self.fail_message} ({reason})")
        else:
            self.log("warn", f"{type(self).__name__}: 종료되어 다시 시작합니다. ({reason})")
            self.clock.wait(self.changed, 1)

    def spawn(self, args, env):
        self.output = ""
        process = procs.spawn(
            args,
            env=procs.child_env(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        def handle(line):
            self.output = line[:300]
            self.log("info", line)

        procs.follow(process.stdout, handle)
        return process


class Clipboard(Component):
    fail_code = "clipboard_failed"
    fail_message = "클립보드 서비스를 시작할 수 없습니다. 다시 시작을 눌러 보세요."

    def __init__(self, base, log, clock, store, book, command=None):
        super().__init__(base, log, clock)
        self.store, self.book = store, book
        self.command = command
        self.token = ""  # Empty while the service is down.
        self.port = 0

    def blocked(self):
        self.port = self.store.settings["local_port"]
        with socket.socket() as probe:
            if procs.WINDOWS:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", self.port))
            except OSError:
                return (
                    "port_in_use",
                    f"PC의 {self.port} 포트를 다른 프로그램이 쓰고 있습니다. 설정에서 터널 포트를 바꾸세요.",
                )

    def launch(self):
        home = self.base / "state/home"
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = "cc-clip.exe" if procs.WINDOWS else "cc-clip"
        args = [*(self.command or [str(payload_file(name))]), "serve", "--port", str(self.port)]
        self.rotating = self.store.rotate_token
        if self.rotating:
            args.append("--rotate-token")
        env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "PATH": str(payload_file(name).parent) + os.pathsep + os.environ.get("PATH", ""),
            "CC_CLIP_PASTE_STAMP": str(self.base / "last-paste"),
            "CC_CLIP_MAX_IMAGE_MB": "50",
        }
        return self.spawn(args, env)

    def ready(self, process):
        deadline = self.clock.monotonic() + READY_SECONDS
        while not self._get("/health"):
            if process.poll() is not None:
                raise RuntimeError(f"종료 코드 {process.returncode}. {self.output}")
            if self.leave():
                return
            if self.clock.monotonic() > deadline:
                raise RuntimeError("시작 시간 초과")
            time.sleep(0.05)
        # The service writes the token file before it starts answering.
        path = self.base / "state/home/.cache/cc-clip/session.token"
        token = path.read_text(encoding="ascii").split()[0]
        self.book.redact(token)
        if self.rotating:
            self.store.rotate_token = False
            self.store.save()
        self.token = token

    def stopped(self):
        self.token = ""

    def rotate(self):
        """Replace the token so that a removed server loses access."""
        self.store.rotate_token = True
        self.store.save()
        self.restart()

    def healthy(self):
        # An authenticated request also keeps the 30-day token from expiring.
        return self._get("/tunnel/identity")

    def _get(self, path):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            headers={"Authorization": "Bearer " + self.token, "User-Agent": "cc-clip/engine"},
        )
        try:
            with DIRECT.open(request, timeout=2) as response:
                return json.load(response).get("service") == "cc-clip"
        except (OSError, ValueError):
            return False


class Keys(Component):
    fail_code = "keys_failed"
    fail_message = "단축키 감지가 계속 종료되어 멈췄습니다. F12는 계속 쓸 수 있습니다."

    def __init__(self, base, log, clock, port, command=None):
        super().__init__(base, log, clock)
        self.port, self.command = port, command
        self.asked = False

    def blocked(self):
        if platform.system() != "Darwin" or self.command:
            return None
        # Asking puts the helper on the list in the system settings. Once is enough.
        option = "--check-permissions" if self.asked else "--request-permissions"
        self.asked = True
        check = subprocess.run([str(macos_helper()), option], capture_output=True, check=False)
        if check.returncode == 77:
            return (
                "accessibility_required",
                "단축키를 감지하려면 손쉬운 사용 권한이 필요합니다. 권한 설정에서 tmux Image Paste를 허용하세요.",
            )

    def launch(self):
        return self.spawn(
            self.command or executable_args("--keys"),
            {
                "CC_CLIP_PASTE_STAMP": str(self.base / "last-paste"),
                "TMUX_IMAGE_PASTE_PORT": str(self.port()),
            },
        )

    def finished(self, code):
        # Wayland has no key detection, so the helper explains that and exits.
        return code == 0 and platform.system() == "Linux"
