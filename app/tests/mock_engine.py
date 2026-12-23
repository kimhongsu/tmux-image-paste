"""A stand-in for the engine's HTTP API, to look at every screen without SSH.

    TMUX_IMAGE_PASTE_HOME=<temp folder> python app/tests/mock_engine.py --servers 10

It writes control.json there; start the app with the same variable and it attaches. A request
to POST /mock with {"logs": 5} or {"state": {...}} changes things while the app runs.
"""

import argparse
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FINGERPRINT = "SHA256:q3Vd0c1Jm8WcZb5sYt2nLr7uXe9oPa4iGkHf6TzQwRE"
HOSTS = [
    ("minji", "devserver", 0),
    ("ubuntu", "build-01.internal.example.com", 0),
    ("deploy", "203.0.113.24", 2222),
    ("", "nas", 0),
    ("research", "gpu-a100-seoul.example.com", 0),
    ("pi", "homelab.example.net", 0),
    ("ec2-user", "ec2-198-51-100-7.ap-northeast-2.compute.amazonaws.com", 0),
    ("admin", "staging", 0),
    ("dev", "devbox", 10022),
    ("postgres-maintainer", "db-replica", 0),
]
MIXED = [None, "connecting", "auth_failed", "off", None, "host_key_unknown", None, "tmux_missing"]
ERRORS = {
    "auth_failed": ("SSH key로 로그인하지 못했습니다.", {}),
    "host_key_unknown": ("처음 연결하는 서버입니다.", {"fingerprint": FINGERPRINT}),
    "host_key_changed": ("서버의 host key가 바뀌었습니다.", {}),
    "unreachable": ("ssh: connect to host port 22: Connection timed out", {}),
    "unsupported_platform": ("지원하지 않는 서버입니다: FreeBSD amd64", {}),
    "tmux_missing": ("서버에 tmux가 없습니다.", {}),
    "f12_conflict": ("tmux에서 이미 F12를 씁니다.", {"binding": "bind-key -T root F12 split-window"}),
    "duplicate_account": ("이미 등록한 서버와 같은 계정입니다.", {"server": "00000000"}),
    "ports_exhausted": ("서버에 빈 터널 포트가 없습니다.", {}),
    "install_failed": ("서버에 설치하지 못했습니다: No space left on device", {}),
    "unknown": ("알 수 없는 오류: exit status 255", {}),
}
PROBLEMS = {
    "keys_failed": ("keys", "단축키 도우미가 1분에 3번 종료되었습니다."),
    "clipboard_failed": ("clipboard", "이미지 전달 서비스가 종료되었습니다."),
    "port_in_use": ("clipboard", "18339 포트를 다른 프로그램이 쓰고 있습니다."),
}


def fault(code):
    message, detail = ERRORS[code]
    return {"code": code, "message": message, "detail": detail}


class Rejected(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class Engine:
    def __init__(self, options):
        self.lock = threading.RLock()
        self.options = options
        self.lines, self.servers = [], []
        self.settings = {
            "autostart": True,
            "autoconnect": True,
            "theme": options.theme,
            "update_check": True,
            "local_port": 18339,
        }
        self.components = {
            name: {"ok": True, "code": "", "message": ""} for name in ("clipboard", "keys")
        }
        for code in options.problem:
            name, message = PROBLEMS[code]
            self.components[name] = {"ok": False, "code": code, "message": message}
        states = options.states.split(",") if options.states else MIXED
        for ix, (user, host, port) in enumerate(HOSTS[: options.servers]):
            server = self.make(user, host, port, f"{ix:08x}")
            state = states[ix % len(states)] or "connected"
            server["enabled"] = state != "off"
            if state in ERRORS:
                server["phase"], server["error"] = "error", fault(state)
            elif state == "retrying":
                server["phase"], server["error"] = "connecting", fault("unreachable")
            else:
                server["phase"] = state
            self.servers.append(server)
        start = datetime.now(timezone.utc) - timedelta(minutes=options.logs)
        for ix in range(options.logs):
            self.sample_log(ix, start + timedelta(minutes=ix))

    def make(self, user, host, port, server_id=None):
        return {
            "id": server_id or secrets.token_hex(4),
            "user": user,
            "host": host,
            "ssh_port": port,
            "remote_port": 18339,
            "enabled": False,
            "last_connected": None,
            "phase": "off",
            "error": None,
        }

    def sample_log(self, ix, when=None):
        chosen = self.servers[ix % len(self.servers)] if self.servers else {}
        server, host = chosen.get("id", ""), chosen.get("host", "devserver")
        samples = [
            ("info", server, "연결하는 중입니다."),
            ("info", server, "터널을 열었습니다: 127.0.0.1:18339 -> 127.0.0.1:18339"),
            ("warn", server, "응답이 없어 5초 뒤 다시 연결합니다."),
            ("info", "", "클립보드 서비스를 시작했습니다."),
            ("error", server, f"ssh: connect to host {host} port 22: Connection timed out"),
            ("info", server, "이미지 1개를 붙여넣었습니다: ~/.local/share/tmux-image-paste/images/"
             "2026-12-23/153012-clipboard-image.png (1.2 MB, 2560x1440)"),
        ]
        self.log(*samples[ix % len(samples)], when)

    def log(self, level, server, text, when=None):
        when = when or datetime.now(timezone.utc)
        with self.lock:
            self.lines.append(
                {
                    "n": len(self.lines) + 1,
                    "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "level": level,
                    "server": server,
                    "text": text,
                }
            )

    def state(self):
        phases = [s["phase"] for s in self.servers]
        counts = {p: phases.count(p) for p in ("connected", "connecting", "error", "off")}
        active = [s["phase"] for s in self.servers if s["enabled"]]
        overall = "off"
        for phase in ("connected", "connecting", "error"):
            if phase in active:
                overall = phase
        if not all(component["ok"] for component in self.components.values()):
            overall = "error"
        return {
            "version": "0.3.0",
            "overall": overall,
            "counts": counts,
            "components": self.components,
            "servers": self.servers,
            "settings": self.settings,
        }

    def find(self, server_id):
        for server in self.servers:
            if server["id"] == server_id:
                return server
        raise Rejected("not_found", "서버를 찾을 수 없습니다.", 404)

    def connect(self, server):
        if server["phase"] == "connected":
            return
        server.update(enabled=True, phase="connecting", error=None)
        self.log("info", server["id"], "연결하는 중입니다.")

        def finish():
            with self.lock:
                if server["enabled"] and server["phase"] == "connecting":
                    server["phase"] = "connected"
                    self.log("info", server["id"], "연결되었습니다.")

        threading.Timer(1.5, finish).start()

    def disconnect(self, server):
        server.update(enabled=False, phase="off", error=None)
        self.log("info", server["id"], "연결을 끊었습니다.")

    def check(self, data, ignore=None):
        host, user = data.get("host", ""), data.get("user", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}", host):
            raise Rejected("invalid_host", "서버 주소를 확인하세요.")
        for server in self.servers:
            if server is not ignore and (server["user"], server["host"]) == (user, host):
                raise Rejected("duplicate", "이미 등록한 서버입니다.", 409)

    def test(self, data):
        time.sleep(1.5)
        host = data["host"]
        code = {
            "new-host": "host_key_unknown",
            "no-key": "auth_failed",
            "no-tmux": "tmux_missing",
            "f12": "f12_conflict",
        }.get(host)
        failed_at = {"tmux_missing": 2, "f12_conflict": 3}.get(code, 0 if code else 4)
        good = ["SSH로 로그인했습니다.", "Linux x86_64", "tmux가 설치되어 있습니다.",
                "F12를 쓸 수 있습니다."]
        checks = []
        for ix, name in enumerate(("ssh", "platform", "tmux", "f12")):
            if ix < failed_at:
                checks.append({"name": name, "ok": True, "code": "", "message": good[ix]})
            elif ix == failed_at:
                checks.append({"name": name, "ok": False, **fault(code)})
            else:
                checks.append({"name": name, "ok": None, "code": "",
                               "message": "앞 단계가 실패해 확인하지 않았습니다."})
        return {"checks": checks}

    def route(self, method, path, query, data):
        parts = path.strip("/").split("/")
        with self.lock:
            if (method, path) == ("GET", "/state"):
                return 200, self.state()
            if (method, path) == ("GET", "/logs"):
                after = int(query.get("after", 0))
                lines = self.lines[after:][-5000:]
                return 200, {"next": len(self.lines), "lines": lines}
            if (method, path) == ("GET", "/ssh-key"):
                register = (
                    'Get-Content "$env:USERPROFILE\\.ssh\\id_ed25519.pub" | ssh {target} '
                    '"umask 077; mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"'
                )
                return 200, {
                    "exists": not self.options.no_key,
                    "create_command": "ssh-keygen -t ed25519",
                    "register_command": register,
                }
            if (method, path) == ("POST", "/servers"):
                self.check(data)
                if len(self.servers) >= 10:
                    raise Rejected("limit_reached", "서버는 10개까지 저장할 수 있습니다.", 409)
                server = self.make(data.get("user", ""), data["host"], data.get("ssh_port", 0))
                self.servers.append(server)
                if data.get("connect"):
                    self.connect(server)
                return 201, server
            if (method, path) == ("PATCH", "/settings"):
                self.settings.update(data)
                return 200, self.settings
            if path in ("/connect-all", "/disconnect-all"):
                for server in self.servers:
                    (self.connect if path == "/connect-all" else self.disconnect)(server)
                return 202, {}
            if parts[0] == "components":
                self.components[parts[1]] = {"ok": True, "code": "", "message": ""}
                return 202, {}
            if (method, path) == ("POST", "/mock"):
                for ix in range(data.get("logs", 0)):
                    self.sample_log(ix)
                for server_id, changes in data.get("servers", {}).items():
                    self.find(server_id).update(changes)
                return 200, {}
            if parts[0] == "servers" and len(parts) == 2 and method == "PATCH":
                server = self.find(parts[1])
                self.check({**server, **data}, ignore=server)
                server.update(data)
                return 200, server
            if parts[0] == "servers" and len(parts) == 3:
                server = self.find(parts[1])
                if parts[2] == "disconnect":
                    self.disconnect(server)
                else:
                    self.connect(server)
                return 202, {}
            if parts[0] == "servers" and method == "DELETE":
                server = self.find(parts[1])
                self.servers.remove(server)
        if parts[0] == "servers" and method == "DELETE":
            if query.get("cleanup") != "1":
                return 200, {"cleaned": False, "message": "목록에서 삭제했습니다."}
            time.sleep(2)
            if server["error"]:
                return 200, {
                    "cleaned": False,
                    "message": "서버에 연결할 수 없습니다. 목록에서만 삭제했습니다. 서버에 남은 "
                    "파일은 직접 지우세요: ~/.local/share/tmux-image-paste 폴더와 tmux 설정의 "
                    "source-file ~/.local/share/tmux-image-paste/tmux.conf 줄",
                }
            return 200, {"cleaned": True, "message": "서버에 설치한 파일을 제거했습니다."}
        if (method, path) == ("POST", "/test"):
            return 200, self.test(data)
        raise Rejected("not_found", "알 수 없는 요청입니다.", 404)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--servers", type=int, default=3)
    parser.add_argument("--states", default="", help="phases or error codes, by comma")
    parser.add_argument("--problem", action="append", default=[], choices=PROBLEMS)
    parser.add_argument("--logs", type=int, default=40)
    parser.add_argument("--theme", default="light", choices=("system", "light", "dark"))
    parser.add_argument("--no-key", action="store_true", help="this PC has no SSH key")
    options, _ = parser.parse_known_args()
    home = Path(os.environ["TMUX_IMAGE_PASTE_HOME"])
    engine, token = Engine(options), secrets.token_hex(32)

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            path, _, query = self.path.partition("?")
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length) or b"{}")
            try:
                if self.headers.get("Authorization") != f"Bearer {token}":
                    raise Rejected("unauthorized", "인증에 실패했습니다.", 401)
                if (self.command, path) == ("POST", "/quit"):
                    status, reply = 200, {}
                    threading.Timer(0.1, server.shutdown).start()
                else:
                    pairs = dict(pair.split("=", 1) for pair in query.split("&") if pair)
                    status, reply = engine.route(self.command, path, pairs, data)
            except Rejected as error:
                status, reply = error.status, {"code": error.code, "message": error.message}
            body = json.dumps(reply, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PATCH = do_DELETE = answer

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    home.mkdir(parents=True, exist_ok=True)
    control = {
        "port": server.server_port,
        "token": token,
        "pid": os.getpid(),
        "version": "0.3.0",
    }
    (home / "control.json").write_text(json.dumps(control))
    server.serve_forever()
    (home / "control.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
