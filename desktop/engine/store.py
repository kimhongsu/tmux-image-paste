import json
import platform
import re
import secrets
import threading
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone

from desktop.engine.files import retry_io, write_private

MAX_SERVERS = 10
FIRST_PORT = 18339
DEFAULTS = {
    "autostart": True,
    "autoconnect": True,
    "theme": "system",
    "update_check": True,
    "local_port": FIRST_PORT,
}
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,63}")


class ApiError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class Server:
    id: str
    user: str
    host: str
    ssh_port: int = 0
    remote_port: int = FIRST_PORT
    enabled: bool = False
    last_connected: str | None = None
    account: str = ""  # "machine_id:uid", known after the first connection

    @property
    def label(self):
        return f"{self.user}@{self.host}" if self.user else self.host


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_host(value):
    if not isinstance(value, str) or not HOST.fullmatch(value.strip()):
        raise ApiError(
            "invalid_host",
            "서버 주소나 SSH alias를 입력하세요. 영문, 숫자, '.', '-', '_'만 쓸 수 있습니다.",
        )
    return value.strip()


def check_user(value):
    if not isinstance(value, str) or (value.strip() and not USER.fullmatch(value.strip())):
        raise ApiError(
            "invalid_user", "사용자 이름에는 영문, 숫자, '.', '-', '_', '+'만 쓸 수 있습니다."
        )
    return value.strip()


def check_port(value, low=1024):
    if type(value) is not int or not low <= value <= 65535:
        raise ApiError("invalid_port", f"포트는 {low}–65535 범위의 숫자여야 합니다.")
    return value


def check_ssh_port(value):
    return 0 if type(value) is int and value == 0 else check_port(value, 1)


def check_settings(changes):
    if not isinstance(changes, dict):
        raise ApiError("invalid_request", "설정 형식이 올바르지 않습니다.")
    for name, value in changes.items():
        if name == "local_port":
            check_port(value)
        elif name == "theme":
            if value not in ("system", "light", "dark"):
                raise ApiError("invalid_request", "테마는 system, light, dark 중 하나여야 합니다.")
        elif name not in DEFAULTS or type(value) is not bool:
            raise ApiError("invalid_request", f"알 수 없는 설정입니다: {name}")
    return changes


class Store:
    def __init__(self, base):
        self.base = base
        self.path = base / "config.json"
        self.lock = threading.RLock()
        self.notices = []  # (level, text) pairs for the log, which opens after the store
        self.client_name = platform.node() or "PC"
        self.settings = dict(DEFAULTS)
        self.rotate_token = False
        self._servers = []
        self.client_id = ""
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._load()
        self._load_client_id()

    @property
    def servers(self):
        with self.lock:
            return [replace(server) for server in self._servers]

    def get(self, server_id):
        with self.lock:
            return replace(self._servers[self._index(server_id)])

    def add(self, user, host, ssh_port):
        user, host, ssh_port = check_user(user), check_host(host), check_ssh_port(ssh_port)
        with self.lock:
            self._reject_duplicate(user, host, ssh_port)
            if len(self._servers) >= MAX_SERVERS:
                raise ApiError(
                    "limit_reached",
                    f"서버는 {MAX_SERVERS}개까지 저장할 수 있습니다. 쓰지 않는 서버를 삭제하세요.",
                    409,
                )
            port = self._free_port(host)
            server = Server(secrets.token_hex(4), user, host, ssh_port, port)
            self._commit([*self._servers, server])
            return replace(server)

    def update(self, server_id, **changes):
        checks = {
            "user": check_user,
            "host": check_host,
            "ssh_port": check_ssh_port,
            "remote_port": check_port,
        }
        changes = {
            name: checks[name](value) if name in checks else value
            for name, value in changes.items()
        }
        with self.lock:
            index = self._index(server_id)
            old = self._servers[index]
            new = replace(old, **changes)
            if (new.user, new.host.lower(), new.ssh_port) != (
                old.user,
                old.host.lower(),
                old.ssh_port,
            ):
                self._reject_duplicate(new.user, new.host, new.ssh_port, server_id)
                new.account, new.last_connected = "", None
            if new.remote_port in self.ports_on(new.host, server_id):
                if "remote_port" in changes:
                    raise ApiError(
                        "invalid_port", "같은 서버의 다른 항목이 이 터널 포트를 쓰고 있습니다."
                    )
                new.remote_port = self._free_port(new.host, server_id)
            self._commit([*self._servers[:index], new, *self._servers[index + 1 :]])
            return replace(new)

    def remove(self, server_id):
        with self.lock:
            index = self._index(server_id)
            server = self._servers[index]
            self._commit(self._servers[:index] + self._servers[index + 1 :])
            return server

    def update_settings(self, changes):
        check_settings(changes)
        with self.lock:
            old = self.settings
            self.settings = {**old, **changes}
            try:
                self.save()
            except OSError:
                self.settings = old
                raise
            return dict(self.settings)

    def ports_on(self, host, except_id=""):
        """Tunnel ports already assigned to other entries for the same host."""
        with self.lock:
            return {
                server.remote_port
                for server in self._servers
                if server.host.lower() == host.lower() and server.id != except_id
            }

    def save(self):
        with self.lock:
            self._write(self._servers)

    def _write(self, servers):
        data = {
            "version": 2,
            "client_id": self.client_id,
            "client_name": self.client_name,
            "rotate_token": self.rotate_token,
            "settings": self.settings,
            "servers": [asdict(server) for server in servers],
        }
        write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def _commit(self, servers):
        self._write(servers)
        self._servers = servers

    def _index(self, server_id):
        for index, server in enumerate(self._servers):
            if server.id == server_id:
                return index
        raise ApiError("not_found", "서버를 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.", 404)

    def _reject_duplicate(self, user, host, ssh_port, except_id=""):
        for server in self._servers:
            if server.id != except_id and (server.user, server.host.lower(), server.ssh_port) == (
                user,
                host.lower(),
                ssh_port,
            ):
                raise ApiError("duplicate", f"이미 추가한 서버입니다: {server.label}", 409)

    def _free_port(self, host, except_id=""):
        used = self.ports_on(host, except_id)
        return next(port for port in range(FIRST_PORT, 65536) if port not in used)

    def _load(self):
        try:
            raw = retry_io(self.path.read_bytes)
        except FileNotFoundError:
            return
        try:
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("최상위 값이 object가 아님")
            if "servers" in data:
                damaged = self._read_v2(data)
            else:
                self._migrate_v1(data, raw)
                damaged = []
        except (ApiError, ValueError, KeyError, TypeError) as error:
            self._servers, self.settings = [], dict(DEFAULTS)
            kept = self._keep_broken(raw)
            self.notices.append(
                (
                    "error",
                    f"설정 파일을 읽을 수 없어 기본값으로 시작합니다. 원래 파일: {kept} ({error})",
                )
            )
            return
        if damaged:
            kept = self._keep_broken(raw)
            self.notices.append(
                (
                    "warn",
                    f"설정 파일에서 잘못된 항목을 제외했습니다: {', '.join(damaged)}. 원래 파일: {kept}",
                )
            )
            self.save()

    def _read_v2(self, data):
        if not isinstance(data["servers"], list):
            raise ValueError("servers가 list가 아님")
        damaged = []
        settings = data.get("settings", {})
        for name in DEFAULTS:
            if not isinstance(settings, dict) or name not in settings:
                continue
            try:
                self.settings.update(check_settings({name: settings[name]}))
            except ApiError:
                damaged.append(name)
        for item in data["servers"][:MAX_SERVERS]:
            try:
                last = item.get("last_connected")
                server = Server(
                    item["id"],
                    check_user(item["user"]),
                    check_host(item["host"]),
                    check_ssh_port(item.get("ssh_port", 0)),
                    check_port(item.get("remote_port", FIRST_PORT)),
                    item.get("enabled") is True,
                    last if isinstance(last, str) else None,
                    str(item.get("account") or ""),
                )
                if not re.fullmatch(r"[0-9a-f]{8}", server.id):
                    raise ValueError("id")
                self._reject_duplicate(server.user, server.host, server.ssh_port)
                if any(server.id == other.id for other in self._servers):
                    raise ValueError("id")
            except (ApiError, AttributeError, KeyError, TypeError, ValueError):
                damaged.append("서버 항목")
                continue
            self._servers.append(server)
        self.rotate_token = data.get("rotate_token") is True
        if isinstance(data.get("client_id"), str):
            self.client_id = data["client_id"]
        return damaged

    def _migrate_v1(self, data, raw):
        user, _, host = data["host"].strip().rpartition("@")
        server = Server(
            secrets.token_hex(4),
            check_user(user),
            check_host(host),
            check_ssh_port(int(data.get("ssh_port") or 0)),
            check_port(int(data.get("remote_port") or FIRST_PORT)),
            enabled=True,
            # v1 saved its settings only after the remote installation had succeeded.
            last_connected=utc_now(),
        )
        self.settings["local_port"] = check_port(int(data.get("port") or FIRST_PORT))
        write_private(self.base / "config.v1.json", raw)
        self._servers = [server]
        self.save()
        self.notices.append(("info", f"v0.2 설정을 새 형식으로 옮겼습니다: {server.label}"))

    def _keep_broken(self, raw):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = self.base / f"config.broken-{stamp}.json"
        number = 1
        while path.exists():
            number += 1
            path = self.base / f"config.broken-{stamp}-{number}.json"
        write_private(path, raw)
        return path.name

    def _load_client_id(self):
        # Kept apart from config.json: a new id would register this PC twice on every server.
        path = self.base / "client-id"
        try:
            saved = path.read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            saved = ""
        for candidate in (saved, self.client_id, secrets.token_hex(16)):
            if re.fullmatch(r"[0-9a-f]{32}", candidate):
                self.client_id = candidate
                break
        if saved != self.client_id:
            write_private(path, self.client_id + "\n")
