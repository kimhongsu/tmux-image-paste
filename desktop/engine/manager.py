"""Owns the servers, their workers and the shared components. The API calls into this."""

import threading
from dataclasses import asdict

from desktop import core, remote
from desktop.engine.components import Clipboard, Clock, Keys
from desktop.engine.ssh import ServerError, Ssh, key_commands
from desktop.engine.store import (
    ApiError,
    Server,
    check_host,
    check_ssh_port,
    check_user,
)
from desktop.engine.worker import (
    Worker,
    account_of,
    check_f12,
    check_platform,
    check_tmux,
    read_probe,
)

SLEEP_GAP = 15
MANUAL_CLEANUP = (
    "서버에 남은 파일은 직접 지우세요: ~/.local/share/tmux-image-paste 폴더와 "
    "tmux 설정의 source-file ~/.local/share/tmux-image-paste/tmux.conf 줄"
)


class Engine:
    def __init__(self, store, log, ui_exe="", ssh=None, clock=None, commands=None):
        commands = commands or {}
        self.store, self.log, self.ui_exe = store, log, ui_exe
        self.remote = remote
        self.clock = clock or Clock()
        self.ssh = ssh or Ssh(commands.get("ssh"))
        self.lock = threading.RLock()
        self.workers = {}
        self.closing = threading.Event()
        self.clipboard = Clipboard(
            store.base,
            log.write,
            self.clock,
            store,
            log,
            commands.get("clipboard"),
        )
        self.keys = Keys(
            store.base,
            log.write,
            self.clock,
            lambda: store.settings["local_port"],
            commands.get("keys"),
        )
        self.components = {"clipboard": self.clipboard, "keys": self.keys}

    def start(self):
        for level, text in self.store.notices:
            self.log.write(level, text)
        self.log.write("info", f"엔진 {core.VERSION} 시작")
        self._apply_autostart(self.store.settings["autostart"], quiet=True)
        self.clipboard.want(True)
        for component in self.components.values():
            component.start()
        for server in self.store.servers:
            if server.enabled:
                if self.store.settings["autoconnect"]:
                    self._start_worker(server.id)
                else:
                    self.update_quietly(server.id, enabled=False)
        threading.Thread(target=self._watch_sleep, daemon=True, name="sleep").start()

    def stop(self):
        self.closing.set()
        with self.lock:
            workers = list(self.workers.values())
        for worker in workers:
            worker.stop()
        for component in self.components.values():
            component.close()
        for item in [*workers, *self.components.values()]:
            if item.is_alive():
                item.join(10)
        self.log.write("info", "엔진 종료")

    # State

    def state(self):
        with self.lock:
            servers = [self._describe(server) for server in self.store.servers]
        counts = dict.fromkeys(("connected", "connecting", "error", "off"), 0)
        for server in servers:
            counts[server["phase"]] += 1
        components = {name: item.status() for name, item in self.components.items()}
        phases = {server["phase"] for server in servers if server["enabled"]}
        if not all(item["ok"] for item in components.values()):
            phases.add("error")
        overall = next((p for p in ("error", "connecting", "connected") if p in phases), "off")
        return {
            "version": core.VERSION,
            "overall": overall,
            "counts": counts,
            "components": components,
            "servers": servers,
            "settings": self.store.settings,
        }

    def _describe(self, server):
        worker = self.workers.get(server.id)
        if worker and not server.enabled and not worker.is_alive():
            worker = None  # It had stopped on an error before the user turned it off.
        data = asdict(server)
        del data["account"]
        data["phase"] = worker.phase if worker else "off"
        data["error"] = worker.error if worker else None
        return data

    # Called by workers

    def phase_changed(self):
        with self.lock:
            connected = any(worker.phase == "connected" for worker in self.workers.values())
        self.keys.want(connected)

    def claim_account(self, server_id, account):
        """Two entries for one account would overwrite each other's port on the server."""
        if not account:
            return
        with self.lock:
            for other in self.store.servers:
                if other.id != server_id and other.account == account:
                    raise ServerError(
                        "duplicate_account",
                        f"이미 추가한 서버와 같은 계정입니다: {other.label}",
                        server=other.id,
                    )
            self.update_quietly(server_id, account=account)

    def update_quietly(self, server_id, **changes):
        try:
            self.store.update(server_id, **changes)
        except OSError as error:
            self.log.write("warn", f"설정을 저장하지 못했습니다: {error}", server_id)

    # Servers

    def add_server(self, user, host, ssh_port, connect):
        with self.lock:
            server = self.store.add(user, host, ssh_port)
            if connect:
                self._enable(server.id)
            return self._describe(self.store.get(server.id))

    def edit_server(self, server_id, changes):
        with self.lock:
            before = self.store.get(server_id)
            after = self.store.update(server_id, **changes)
            if before != after and after.enabled:
                self._start_worker(server_id)
            return self._describe(after)

    def connect(self, server_id):
        with self.lock:
            self.store.get(server_id)
            self._enable(server_id)

    def disconnect(self, server_id):
        with self.lock:
            self.store.update(server_id, enabled=False)
            if server_id in self.workers:
                self.workers[server_id].stop()

    def connect_all(self):
        for server in self.store.servers:
            self.connect(server.id)

    def disconnect_all(self):
        for server in self.store.servers:
            self.disconnect(server.id)

    def trust_host(self, server_id, fingerprint):
        with self.lock:
            self.store.get(server_id)
            worker = self.workers.get(server_id)
            error = (worker and worker.error) or {}
            shown = error.get("detail", {}).get("fingerprint")
            if error.get("code") != "host_key_unknown" or not shown or shown != fingerprint:
                raise ApiError(
                    "invalid_request", "확인할 fingerprint가 바뀌었습니다. 다시 확인하세요.", 409
                )
            self._start_worker(server_id, fingerprint)

    def delete_server(self, server_id, cleanup):
        with self.lock:
            server = self.store.remove(server_id)
            worker = self.workers.pop(server_id, None)
            if worker:
                worker.stop()
        self.phase_changed()
        if worker:
            worker.join(15)
        cleaned, message = False, "목록에서 삭제했습니다."
        if cleanup:
            cleaned, message = self._clean(server)
        self.log.write("info", f"{server.label} 삭제: {message}")
        self.clipboard.rotate()
        return {"cleaned": cleaned, "message": message}

    def _clean(self, server):
        try:
            if not server.account:
                # It may be another name for an account that is still in the list.
                server.account = account_of(read_probe(self.ssh, self.remote, server))
            others = {other.account for other in self.store.servers}
            if server.account and server.account in others:
                return False, "같은 계정을 쓰는 다른 항목이 있어 서버의 파일은 그대로 두었습니다."
            code, stdout, stderr = self.ssh.script(
                server, self.remote.uninstall_script(self.store.client_id), timeout=90
            )
        except ServerError as error:
            return False, f"{error.message} 목록에서만 삭제했습니다. {MANUAL_CLEANUP}"
        removed = self.remote.parse_probe(stdout).get("removed")
        if code or removed not in ("client", "all"):
            self.log.write("warn", stderr or f"종료 코드 {code}")
            return False, f"서버의 파일을 제거하지 못했습니다. {MANUAL_CLEANUP}"
        if removed == "client":
            return (
                True,
                "이 PC의 등록을 제거했습니다. 다른 PC가 함께 쓰는 파일은 그대로 두었습니다.",
            )
        return True, "서버에 설치한 파일과 tmux 설정을 제거했습니다."

    def _enable(self, server_id):
        self.store.update(server_id, enabled=True)
        worker = self.workers.get(server_id)
        if not worker or not worker.is_alive() or worker.stopped or worker.phase != "connected":
            self._start_worker(server_id)

    def _start_worker(self, server_id, fingerprint=""):
        if self.closing.is_set():
            return
        old = self.workers.get(server_id)
        if old:
            old.stop()
        worker = Worker(self, server_id, old, fingerprint)
        self.workers[server_id] = worker
        worker.start()

    # Everything else

    def test(self, user, host, ssh_port):
        server = Server("", check_user(user), check_host(host), check_ssh_port(ssh_port))
        checks = [
            {
                "name": name,
                "ok": None,
                "code": "",
                "message": "앞 단계가 실패해 확인하지 않았습니다.",
            }
            for name in ("ssh", "platform", "tmux", "f12")
        ]
        probe = {}

        def login():
            probe.update(read_probe(self.ssh, self.remote, server))
            return "SSH로 로그인했습니다."

        def platform():
            check_platform(probe)
            return f"{probe['os']} {probe['arch']}"

        def tmux():
            check_tmux(probe)
            return "tmux가 설치되어 있습니다."

        def f12():
            check_f12(probe)
            return "F12를 쓸 수 있습니다."

        for check, action in zip(checks, (login, platform, tmux, f12)):
            try:
                check.update(ok=True, message=action())
            except ServerError as error:
                check.update(ok=False, **error.as_dict())
                break
        return {"checks": checks}

    def edit_settings(self, changes):
        before = self.store.settings
        after = self.store.update_settings(changes)
        if after["autostart"] != before["autostart"]:
            try:
                self._apply_autostart(after["autostart"])
            except ApiError:
                self.store.update_settings({"autostart": before["autostart"]})
                raise
        if after["local_port"] != before["local_port"]:
            self.clipboard.restart()
            self.keys.restart()
        return after

    def _apply_autostart(self, enable, quiet=False):
        if not self.ui_exe:
            return
        try:
            core.startup(enable, self.ui_exe)
        except Exception as error:
            text = f"컴퓨터를 켤 때 시작하는 설정을 바꾸지 못했습니다: {error}"
            self.log.write("error", text)
            if not quiet:
                raise ApiError("unknown", text, 500) from error

    def restart_component(self, name):
        if name not in self.components:
            raise ApiError("not_found", "알 수 없는 구성 요소입니다.", 404)
        self.components[name].restart()

    def ssh_key(self):
        return key_commands()

    def _watch_sleep(self):
        before = self.clock.time()
        while not self.closing.wait(1):
            now = self.clock.time()
            # Threads do not run during sleep, so the wall clock jumps between two ticks.
            if now - before > SLEEP_GAP:
                self.log.write("info", "절전 모드에서 깨어나 연결을 다시 확인합니다.")
                with self.lock:
                    for worker in self.workers.values():
                        worker.resume()
            before = now
