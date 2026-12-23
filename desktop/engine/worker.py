"""One thread per server. Nothing here waits for another server."""

import re
import threading

from desktop.core import VERSION, payload_file
from desktop.engine import procs
from desktop.engine.ssh import ServerError, classify, last_line
from desktop.engine.store import ApiError, utc_now

DELAYS = (5, 10, 20, 40, 60)
STABLE_SECONDS = 60
CONFIRM_SECONDS = 20
PORT_ATTEMPTS = 20
ARCHITECTURES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
PERMANENT = {
    "host_key_changed",
    "host_key_unknown",
    "tmux_missing",
    "f12_conflict",
    "unsupported_platform",
    "duplicate_account",
}


def check_platform(probe):
    if probe["os"] != "Linux" or probe["arch"] not in ARCHITECTURES:
        found = " ".join(filter(None, [probe["os"], probe["arch"]])) or "확인할 수 없음"
        raise ServerError(
            "unsupported_platform", f"Linux x86_64 또는 arm64 서버만 쓸 수 있습니다. 현재: {found}"
        )


def check_tmux(probe):
    if not probe["tmux"]:
        raise ServerError("tmux_missing", "서버에 tmux가 없습니다. tmux를 설치한 뒤 연결하세요.")


def check_f12(probe):
    if probe["f12"]:
        raise ServerError(
            "f12_conflict",
            "서버 tmux의 F12에 다른 기능이 지정되어 있습니다. 기존 설정은 바꾸지 않았습니다.",
            binding=probe["f12"],
        )


def read_probe(ssh, remote, server, cancelled=lambda: False):
    code, stdout, stderr = ssh.script(server, remote.probe_script(), cancelled)
    probe = remote.parse_probe(stdout)
    if code and probe["os"] in ("", "Linux"):
        if not probe["os"] and re.search(r"not recognized|not found|No such file", stderr):
            return probe  # No POSIX shell, so check_platform explains it.
        raise ServerError("unknown", f"서버 확인에 실패했습니다: {last_line(stderr) or code}")
    return probe


def account_of(probe):
    return f"{probe['machine_id']}:{probe['uid']}" if probe["machine_id"] and probe["uid"] else ""


def version_key(text):
    return tuple(int(part) for part in re.findall(r"\d+", text)[:4])


class Worker(threading.Thread):
    def __init__(self, engine, server_id, predecessor=None, fingerprint=""):
        super().__init__(daemon=True, name=f"server-{server_id}")
        self.engine, self.id = engine, server_id
        self.predecessor, self.fingerprint = predecessor, fingerprint
        self.stopped = False
        self.resumed = False
        self.wake = threading.Event()
        self.phase, self.error = "connecting", None
        self.connected_at = None

    def stop(self):
        self.stopped = True
        self.wake.set()

    def resume(self):
        """The PC woke up: retry now and check that an open tunnel still works."""
        self.resumed = True
        self.wake.set()

    def cancelled(self):
        return self.stopped

    def log(self, level, text):
        self.engine.log.write(level, text, self.id)

    def set(self, phase, error=None):
        self.phase, self.error = phase, error
        self.engine.phase_changed()

    def run(self):
        if self.predecessor:
            self.predecessor.join()
            self.predecessor = None
        failures = 0
        last_message = ""
        while not self.stopped:
            self.connected_at = None
            try:
                self._session()
                failures, last_message = 0, ""
                if not self.stopped:
                    self.set("connecting")
                continue
            except procs.Cancelled:
                break
            except ServerError as caught:
                error = caught
            except ApiError as caught:  # The server was removed while this thread was busy.
                self.log("warn", caught.message)
                break
            except Exception as caught:
                error = ServerError("unknown", f"예상하지 못한 오류: {caught}")
            clock = self.engine.clock
            if self.connected_at is not None:
                if clock.monotonic() - self.connected_at >= STABLE_SECONDS:
                    failures = 0
            failures += 1
            delay = self._failed(error, failures)
            if error.message != last_message or failures <= len(DELAYS):
                retry = f" ({delay}초 뒤 다시 시도)" if delay else ""
                self.log("error", error.message + retry)
                last_message = error.message
            if delay is None:
                return
            clock.wait(self.wake, delay)
            self.wake.clear()
            if self.resumed:
                self.resumed = False
                failures = 0
        self.set("off")

    def _failed(self, error, failures):
        """Publish the error and return the seconds until the next attempt, or None to stop."""
        try:
            known = bool(self.engine.store.get(self.id).last_connected)
        except ApiError:
            return None  # Removed meanwhile.
        if error.code in PERMANENT or (error.code == "auth_failed" and not known):
            self.set("error", error.as_dict())
            return None
        # A server that worked before is "retrying" for about a minute before it turns red.
        red = (
            error.code == "auth_failed"
            or not known
            or self.phase == "error"
            or failures >= len(DELAYS)
        )
        self.set("error" if red else "connecting", error.as_dict())
        # Right after boot, ssh-agent may not be ready yet, so keep trying slowly.
        return 60 if error.code == "auth_failed" else DELAYS[min(failures, len(DELAYS)) - 1]

    def _session(self):
        """Connect and watch. Returns when stopped or when a new connection is needed."""
        engine = self.engine
        server = engine.store.get(self.id)
        if self.fingerprint:
            engine.ssh.trust(server, self.fingerprint, self.cancelled)
            self.log("info", f"host key를 등록했습니다: {self.fingerprint}")
            self.fingerprint = ""
        self.log("info", f"{server.label}에 연결하는 중")
        probe = read_probe(engine.ssh, engine.remote, server, self.cancelled)
        check_platform(probe)
        check_tmux(probe)
        check_f12(probe)
        engine.claim_account(self.id, account_of(probe))
        if version_key(probe["version"]) < version_key(VERSION):
            self._install(server, ARCHITECTURES[probe["arch"]])
        while not engine.clipboard.token:
            if self.stopped:
                return
            engine.clock.wait(self.wake, 0.2)
            self.wake.clear()
        local_port = engine.clipboard.port
        tunnel, token = self._open_tunnel(server, local_port)
        try:
            engine.update_quietly(self.id, last_connected=utc_now())
            self.connected_at = engine.clock.monotonic()
            self.resumed = False
            self.set("connected")
            self.log("info", "연결됨")
            self._watch(server, tunnel, token, local_port)
        finally:
            tunnel.close()

    def _install(self, server, arch):
        engine = self.engine
        self.log("info", f"서버 구성 요소 {VERSION}을 설치하는 중")
        files = [
            payload_file(n) for n in (f"cc-clip-linux-{arch}", "tmux-image-paste", "tmux.conf")
        ]
        for path in files:
            if not path.is_file():
                raise ServerError("install_failed", f"앱에 빠진 파일이 있습니다: {path.name}")
        remote = engine.remote
        upload = remote.parse_probe(self._remote(server, remote.prepare_script())).get("upload")
        if not upload:
            raise ServerError("install_failed", "서버에 업로드 폴더를 만들지 못했습니다.")
        engine.ssh.copy(server, files[:1], f"{upload}/cc-clip", self.cancelled)
        engine.ssh.copy(server, files[1:], f"{upload}/", self.cancelled)
        self._remote(server, remote.install_script(VERSION, upload), 120)

    def _remote(self, server, script, timeout=90):
        code, stdout, stderr = self.engine.ssh.script(server, script, self.cancelled, timeout)
        if code:
            reason = last_line(stderr) or f"종료 코드 {code}"
            raise ServerError("install_failed", f"서버 설정에 실패했습니다: {reason}")
        return stdout

    def _register(self, server, port, token):
        client = self.engine.store
        self._remote(
            server,
            self.engine.remote.register_script(client.client_id, client.client_name, port, token),
        )

    def _open_tunnel(self, server, local_port):
        engine = self.engine
        port = server.remote_port
        for _ in range(PORT_ATTEMPTS):
            taken = engine.store.ports_on(server.host, self.id)
            while port in taken:
                port += 1
            if port > 65535:
                break
            token = engine.clipboard.token
            if not token:
                raise ServerError("unknown", "PC의 클립보드 서비스가 다시 시작되고 있습니다.")
            self._register(server, port, token)
            tunnel = engine.ssh.tunnel(
                server, port, local_port, lambda line: self.log("warn", line)
            )
            try:
                usable = self._confirm(server, tunnel, port)
                if usable and port != server.remote_port:
                    engine.update_quietly(self.id, remote_port=port)
                    self.log("info", f"서버의 터널 포트를 {port}번으로 바꿨습니다.")
            except ApiError as error:
                if error.code != "invalid_port":
                    tunnel.close()
                    raise
                usable = False  # Another entry for this host took the port meanwhile.
            except BaseException:
                tunnel.close()
                raise
            if usable:
                return tunnel, token
            tunnel.close()
            port += 1
        raise ServerError(
            "ports_exhausted",
            "서버에서 쓸 수 있는 터널 포트를 찾지 못했습니다. 서버가 port forwarding을 막고 있을 수도 있습니다.",
        )

    def _confirm(self, server, tunnel, port):
        """True once the tunnel answers with our token, False if the remote port is taken."""
        clock = self.engine.clock
        deadline = clock.monotonic() + CONFIRM_SECONDS
        while True:
            answered = self._check(server)
            if not tunnel.alive():
                text = tunnel.stderr()
                if re.search(rf"port forwarding failed for listen port {port}\b", text):
                    return False
                raise classify(text)
            if answered:
                return True
            if clock.monotonic() > deadline:
                raise ServerError("unknown", "SSH는 연결되었지만 터널이 PC까지 이어지지 않습니다.")
            clock.wait(self.wake, 0.5)
            self.wake.clear()
            if self.stopped:
                raise procs.Cancelled

    def _check(self, server):
        engine = self.engine
        script = engine.remote.check_script(engine.store.client_id)
        try:
            return engine.ssh.script(server, script, self.cancelled)[0] == 0
        except ServerError:
            return False

    def _watch(self, server, tunnel, token, local_port):
        engine = self.engine
        while True:
            engine.clock.wait(self.wake, 0.5)
            self.wake.clear()
            if self.stopped:
                return
            if not tunnel.alive():
                text = tunnel.stderr()
                raise (
                    classify(text)
                    if text
                    else ServerError("unreachable", "서버와의 연결이 끊겼습니다.")
                )
            if engine.store.settings["local_port"] != local_port:
                return
            if self.resumed:
                self.resumed = False
                if not self._check(server):
                    self.log(
                        "warn", "절전 모드에서 깨어난 뒤 터널이 응답하지 않아 다시 연결합니다."
                    )
                    return
            current = engine.clipboard.token
            if current and current != token:
                self._register(server, engine.store.get(self.id).remote_port, current)
                token = current
                self.log("info", "새 token을 서버에 전달했습니다.")
