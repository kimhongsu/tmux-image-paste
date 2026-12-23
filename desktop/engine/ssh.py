import base64
import binascii
import hashlib
import os
import re
import shlex
import shutil
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from desktop.engine import procs

OPTIONS = {
    "BatchMode": "yes",
    "ConnectTimeout": "10",
    "ServerAliveInterval": "15",
    "ServerAliveCountMax": "3",
    # Settings meant for the user's own terminal sessions.
    "ControlMaster": "no",
    "ControlPath": "none",
    "ForwardAgent": "no",
    "PermitLocalCommand": "no",
    "RemoteCommand": "none",
    "RequestTTY": "no",
}
MESSAGES = {
    "auth_failed": "SSH key로 로그인할 수 없습니다. 서버에 SSH key가 등록되어 있는지 확인하세요.",
    "host_key_unknown": "처음 연결하는 서버입니다. fingerprint를 확인한 뒤 등록하세요.",
    "host_key_changed": "서버의 host key가 저장된 값과 다릅니다. 서버를 다시 설치했는지 관리자에게 확인하세요.",
    "unreachable": "서버에 연결할 수 없습니다. 주소, 네트워크, VPN을 확인하세요.",
}
# Checked in order: a changed key also prints "Host key verification failed".
PATTERNS = [
    ("host_key_changed", r"HOST IDENTIFICATION HAS CHANGED|host key for .* has changed|REVOKED"),
    ("host_key_unknown", r"Host key verification failed|No \S+ host key is known for"),
    (
        "auth_failed",
        r"Permission denied \(|Too many authentication failures|No supported authentication methods",
    ),
    (
        "unreachable",
        r"Could not resolve hostname|connect to host|Connection (refused|reset|closed|timed out)"
        r"|Connection to .* (closed|timed out)|timed out|No route to host|Network is unreachable"
        r"|kex_exchange_identification|banner exchange|Broken pipe|client_loop|not responding",
    ),
]


class ServerError(Exception):
    def __init__(self, code, message="", **detail):
        self.code = code
        self.message = message or MESSAGES.get(code, "알 수 없는 오류가 발생했습니다.")
        self.detail = detail
        super().__init__(self.message)

    def as_dict(self):
        return {"code": self.code, "message": self.message, "detail": self.detail}


@dataclass
class HostKey:
    name: str  # as ssh looks it up in known_hosts
    kind: str
    blob: str
    path: Path

    @property
    def fingerprint(self):
        digest = hashlib.sha256(base64.b64decode(self.blob, validate=True)).digest()
        return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def classify(stderr):
    for code, pattern in PATTERNS:
        if re.search(pattern, stderr, re.IGNORECASE):
            return ServerError(code)
    line = last_line(stderr)
    return ServerError("unknown", f"SSH 연결에 실패했습니다: {line}" if line else "")


def known_hosts_path(value):
    """ssh -G prints the file list without quotes, even when a path contains spaces."""
    value = value.strip()
    half = value[: (len(value) - 2) // 2]
    if value != f"{half} {half}2":
        half = value if Path(value).is_file() else value.split(" ")[0]
    if half in ("", "none", os.devnull, "/dev/null"):
        raise ServerError(
            "host_key_unknown", "SSH 설정에 known_hosts 파일이 없어 host key를 등록할 수 없습니다."
        )
    return Path(half).expanduser()


class Tunnel:
    def __init__(self, process, log):
        self.process = process
        self.lines = deque(maxlen=50)

        def handle(line):
            self.lines.append(line)
            log(line)

        self.reader = procs.follow(process.stderr, handle)

    def alive(self):
        return self.process.poll() is None

    def stderr(self):
        self.reader.join(2)
        return "\n".join(self.lines)

    def close(self):
        procs.stop(self.process)


class Ssh:
    def __init__(self, prefix=None):
        self.prefix = prefix  # Tests run "<prefix> ssh ..." in place of the real programs.

    def tool(self, name):
        if self.prefix:
            return [*self.prefix, name]
        system = Path(
            os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32/OpenSSH", name + ".exe"
        )
        path = str(system) if procs.WINDOWS and system.is_file() else shutil.which(name)
        if not path:
            raise ServerError("unknown", "OpenSSH client가 없습니다. 설치한 뒤 다시 연결하세요.")
        return [path]

    def args(self, server, name="ssh"):
        args = self.tool(name)
        for option, value in OPTIONS.items():
            args += ["-o", f"{option}={value}"]
        if server.ssh_port:
            args += ["-P" if name == "scp" else "-p", str(server.ssh_port)]
        return args

    def _run(self, *args, **kwargs):
        try:
            return procs.run(*args, **kwargs)
        except TimeoutError:
            raise ServerError("unreachable", "서버가 제시간에 응답하지 않았습니다.") from None

    def script(self, server, text, cancelled=lambda: False, timeout=40):
        """Run a script on the server. Raises ServerError only when ssh itself failed."""
        # Bytes keep LF line endings; the arguments stay free of tokens.
        code, stdout, stderr = self._run(
            [*self.args(server), "-o", "ClearAllForwardings=yes", server.label, "sh -s"],
            data=text.encode("utf-8"),
            timeout=timeout,
            cancelled=cancelled,
        )
        if code == 255:
            raise self._explain(classify(stderr), server, cancelled)
        return code, stdout, stderr

    def _explain(self, error, server, cancelled):
        if error.code == "host_key_unknown":
            try:
                error.detail["fingerprint"] = self.host_key(server, cancelled).fingerprint
            except ServerError as reason:
                return reason
        return error

    def copy(self, server, sources, destination, cancelled=lambda: False):
        code, _, stderr = self._run(
            [*self.args(server, "scp"), "-q", *map(str, sources), f"{server.label}:{destination}"],
            timeout=600,
            cancelled=cancelled,
        )
        if code:
            error = classify(stderr)
            if error.code == "unknown":
                error = ServerError(
                    "install_failed", f"파일을 업로드하지 못했습니다: {last_line(stderr)}"
                )
            raise error

    def tunnel(self, server, remote_port, local_port, log):
        process = procs.spawn(
            [
                *self.args(server),
                "-N",
                "-T",
                "-o",
                "ExitOnForwardFailure=yes",
                "-R",
                f"127.0.0.1:{remote_port}:127.0.0.1:{local_port}",
                server.label,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return Tunnel(process, log)

    def host_key(self, server, cancelled=lambda: False):
        """Ask the server for its host key, following aliases and ports in the SSH config."""
        manual = ServerError(
            "host_key_unknown",
            "host key를 자동으로 확인할 수 없습니다. 터미널에서 "
            f"ssh {server.label} 명령으로 한 번 접속해 host key를 등록한 뒤 다시 연결하세요.",
        )
        code, stdout, _ = self._run([*self.args(server), "-G", server.label], cancelled=cancelled)
        config = {}
        for line in stdout.splitlines():
            name, _, value = line.partition(" ")
            config.setdefault(name.lower(), value.strip())
        # ssh-keyscan connects directly, so behind a proxy it could reach the wrong machine.
        proxied = any(config.get(n, "none") != "none" for n in ("proxyjump", "proxycommand"))
        host, port = config.get("hostname", ""), config.get("port", "22")
        if code or proxied or not host or host.startswith("-"):
            raise manual
        path = known_hosts_path(config.get("userknownhostsfile", ""))
        code, stdout, _ = self._run(
            [*self.tool("ssh-keyscan"), "-T", "10", "-p", port, host], cancelled=cancelled
        )
        alias = config.get("hostkeyalias", "none")
        name = host if port == "22" else f"[{host}]:{port}"
        name = (name if alias == "none" else alias).lower()
        accepted = config.get("hostkeyalgorithms", "").replace("rsa-sha2-512", "ssh-rsa").split(",")
        keys = {}
        for line in stdout.splitlines():
            fields = line.split()
            if len(fields) == 3 and not line.startswith("#") and fields[1] in accepted:
                keys[fields[1]] = HostKey(name, fields[1], fields[2], path)
        for kind in accepted:  # The first match is the type ssh itself would ask for.
            if kind in keys:
                try:
                    if keys[kind].fingerprint:
                        return keys[kind]
                except binascii.Error:
                    pass
        raise manual

    def trust(self, server, fingerprint, cancelled=lambda: False):
        """Register the host key only if it is still the one the user approved."""
        key = self.host_key(server, cancelled)
        if key.fingerprint != fingerprint:
            raise ServerError(
                "host_key_unknown",
                "서버의 fingerprint가 확인한 값과 달라 등록하지 않았습니다. 새 fingerprint를 확인하세요.",
                fingerprint=key.fingerprint,
            )
        key.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(
            key.path, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600
        )
        with open(descriptor, "r+b", buffering=0) as file:
            separator = b""
            if file.seek(0, os.SEEK_END):
                file.seek(-1, os.SEEK_END)
                separator = b"" if file.read(1) == b"\n" else b"\n"
            file.write(separator + f"{key.name} {key.kind} {key.blob}\n".encode())


def key_commands(home=None, windows=procs.WINDOWS):
    """Commands the user can copy to create and register an SSH key."""
    folder = (home or Path.home()) / ".ssh"
    names = ["id_ed25519", "id_ecdsa", "id_rsa"]
    found = next((name for name in names if (folder / (name + ".pub")).is_file()), None)
    public = folder / ((found or names[0]) + ".pub")
    if windows:
        remote = (
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys"
            " && chmod 600 ~/.ssh/authorized_keys"
        )
        register = f'type "{public}" | ssh {{target}} "{remote}"'
    else:
        register = f"ssh-copy-id -i {shlex.quote(str(public))} {{target}}"
    return {
        "exists": found is not None,
        "create_command": "ssh-keygen -t ed25519",
        "register_command": register,
    }
