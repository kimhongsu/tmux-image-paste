"""Loopback HTTP API for the UI. Every request needs the bearer token from control.json."""

import hmac
import json
import re
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from desktop.engine.store import ApiError

MAX_BODY = 64 * 1024
SERVER_FIELDS = {"user", "host", "ssh_port", "remote_port"}


def bad_request(message="요청 형식이 올바르지 않습니다."):
    return ApiError("invalid_request", message)


def number(text):
    if not re.fullmatch(r"[0-9]{1,15}", text):
        raise bad_request()
    return int(text)


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def do_GET(self):
        self._answer("GET")

    def do_POST(self):
        self._answer("POST")

    def do_PATCH(self):
        self._answer("PATCH")

    def do_DELETE(self):
        self._answer("DELETE")

    def log_message(self, *_):
        pass

    def _answer(self, method):
        quitting = False
        try:
            try:
                length = number(self.headers.get("Content-Length") or "0")
                if length > MAX_BODY:
                    raise bad_request("요청이 너무 큽니다.")
                raw = self.rfile.read(length)
                expected = "Bearer " + self.server.token
                given = self.headers.get("Authorization") or ""
                if not hmac.compare_digest(given.encode(), expected.encode()):
                    raise ApiError("unauthorized", "인증에 실패했습니다.", 401)
                status, data = self._route(method, raw)
                quitting = method == "POST" and self.path == "/quit"
            except ApiError as error:
                status, data = error.status, {"code": error.code, "message": error.message}
            except Exception as error:
                text = f"요청을 처리하지 못했습니다: {error}"
                self.server.engine.log.write(
                    "error", f"{method} {urlsplit(self.path).path}: {text}"
                )
                status, data = 500, {"code": "unknown", "message": text}
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # The UI went away.
        finally:
            if quitting:
                self.server.engine.closing.set()

    def _route(self, method, raw):
        engine = self.server.engine
        url = urlsplit(self.path)
        query = parse_qs(url.query)

        def argument(name, default):
            return query.get(name, [default])[-1]

        def body(allowed=None, required=()):
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, RecursionError):
                raise bad_request() from None
            if not isinstance(data, dict):
                raise bad_request()
            if allowed is not None and not set(data) <= set(allowed):
                raise bad_request("알 수 없는 항목이 있습니다.")
            if not set(required) <= set(data):
                raise bad_request("필요한 항목이 없습니다.")
            return data

        parts = url.path.strip("/").split("/")
        if parts[0] == "servers" and len(parts) > 1:
            return self._server_route(method, parts[1], parts[2:], argument, body)
        if parts[0] == "components" and parts[2:] == ["restart"] and method == "POST":
            engine.restart_component(parts[1])
            return 202, {}
        route = f"{method} {url.path}"
        if route == "GET /state":
            return 200, engine.state()
        if route == "GET /logs":
            return 200, engine.log.read(argument("server", ""), number(argument("after", "0")))
        if route == "GET /ssh-key":
            return 200, engine.ssh_key()
        if route == "POST /servers":
            data = body({"user", "host", "ssh_port", "connect"}, {"host"})
            connect = data.get("connect", False)
            if type(connect) is not bool:
                raise bad_request()
            return 201, engine.add_server(
                data.get("user", ""), data["host"], data.get("ssh_port", 0), connect
            )
        if route == "POST /test":
            data = body({"user", "host", "ssh_port"}, {"host"})
            return 200, engine.test(data.get("user", ""), data["host"], data.get("ssh_port", 0))
        if route == "PATCH /settings":
            return 200, engine.edit_settings(body())
        if route == "POST /connect-all":
            engine.connect_all()
            return 202, {}
        if route == "POST /disconnect-all":
            engine.disconnect_all()
            return 202, {}
        if route == "POST /quit":
            return 200, {}
        raise ApiError("not_found", "알 수 없는 요청입니다.", 404)

    def _server_route(self, method, server_id, action, argument, body):
        engine = self.server.engine
        if (method, action) == ("PATCH", []):
            return 200, engine.edit_server(server_id, body(SERVER_FIELDS))
        if (method, action) == ("DELETE", []):
            cleanup = argument("cleanup", "0")
            if cleanup not in ("0", "1"):
                raise bad_request()
            return 200, engine.delete_server(server_id, cleanup == "1")
        if (method, action) == ("POST", ["connect"]):
            engine.connect(server_id)
        elif (method, action) == ("POST", ["disconnect"]):
            engine.disconnect(server_id)
        elif (method, action) == ("POST", ["trust-host"]):
            engine.trust_host(server_id, body(required={"fingerprint"})["fingerprint"])
        else:
            raise ApiError("not_found", "알 수 없는 요청입니다.", 404)
        return 202, {}


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, engine, token):
        super().__init__(("127.0.0.1", 0), Handler)
        self.engine, self.token = engine, token

    def server_bind(self):
        # HTTPServer also looks up the name of 127.0.0.1, which takes seconds on a Mac.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def close(self):
        self.shutdown()  # Otherwise the serving thread keeps using the closed socket.
        self.server_close()
