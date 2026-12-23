"""Stands in for ssh, scp, ssh-keyscan, cc-clip and the shortcut helper in engine tests.

It starts hundreds of times per run, so rarely used modules are imported late.

Usage: fake_ssh.py <state folder> <tool> <arguments>

<state folder>/<host>.json sets how a host behaves. Every call is saved in calls/.
"""

import json
import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(sys.argv[1])
TOOL, ARGS = sys.argv[2], sys.argv[3:]
CLOSED = "Connection to host closed by remote host."


def fail(text, code=255):
    sys.stderr.buffer.write(text.encode() if isinstance(text, str) else text)
    sys.stderr.buffer.write(b"\n")
    sys.stderr.flush()
    sys.exit(code)


def read(path, default=None):
    for _ in range(50):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (PermissionError, ValueError):
            time.sleep(0.01)
    return default


def write(path, data):
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    for _ in range(50):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            time.sleep(0.01)


def record(kind, host="", **data):
    folder = ROOT / "calls"
    folder.mkdir(exist_ok=True)
    call = {"kind": kind, "host": host, "args": ARGS, "pid": os.getpid(), **data}
    write(folder / f"{time.time_ns()}-{os.getpid()}.json", call)


def public_key(host):
    import base64

    seed = read(ROOT / f"{host}.json", {}).get("key", host)
    return base64.b64encode(b"\0\0\0\x0bssh-ed25519" + seed.encode()).decode()


def destination():
    """The first argument that is neither an option nor the value of one."""
    index = 0
    while ARGS[index].startswith("-"):
        index += 2 if ARGS[index] in ("-o", "-p", "-P", "-R") else 1
    return index, ARGS[index]


def forward(remote_port, local_port):
    """A real TCP tunnel, for the test that runs the real scripts."""
    import socket

    def pump(source, target):
        try:
            while data := source.recv(65536):
                target.sendall(data)
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    listener = socket.create_server(("127.0.0.1", remote_port))
    while True:
        client, _ = listener.accept()
        server = socket.create_connection(("127.0.0.1", local_port))
        for pair in [(client, server), (server, client)]:
            threading.Thread(target=pump, args=pair, daemon=True).start()


def ssh():
    if "-G" in ARGS:
        host = ARGS[-1].rpartition("@")[2]
        config = read(ROOT / f"{host}.json", {})
        known = ROOT / "known hosts" / "known_hosts"
        port = ARGS[ARGS.index("-p") + 1] if "-p" in ARGS else config.get("port", "22")
        print(f"hostname {config.get('hostname', host)}\nport {port}")
        print("hostkeyalgorithms ssh-ed25519-cert-v01@openssh.com,ssh-ed25519,rsa-sha2-512")
        print(f"userknownhostsfile {known} {known}2")
        for line in config.get("ssh_config", []):
            print(line)
        return
    index, target = destination()
    host = target.rpartition("@")[2]
    config = read(ROOT / f"{host}.json", {})
    time.sleep(config.get("delay", 0))
    if config.get("needs_trust"):
        known = ROOT / "known hosts" / "known_hosts"
        if not known.exists() or public_key(host) not in known.read_text():
            record("refused", host)
            fail("No ED25519 host key is known for host.\r\nHost key verification failed.")
    if "fail" in config:
        record("refused", host)
        fail(config["fail"])
    tunnel_file, registered_file = ROOT / f"{host}.tunnel", ROOT / f"{host}.registered"
    if "-N" in ARGS:
        _, remote_port, _, local_port = ARGS[ARGS.index("-R") + 1].split(":")
        record("tunnel", host, port=int(remote_port))
        if int(remote_port) in config.get("busy", []):
            fail(f"Error: remote port forwarding failed for listen port {remote_port}")
        if "exec" in config:
            forward(int(remote_port), int(local_port))
        write(tunnel_file, {"port": int(remote_port), "local_port": int(local_port)})
        while not (ROOT / f"{host}.drop").exists():
            time.sleep(0.03)
        (ROOT / f"{host}.drop").unlink()
        fail(CLOSED)
    raw = sys.stdin.buffer.read()
    script = raw.decode()
    assert ARGS[index + 1 :] == ["sh -s"] and b"\r" not in raw
    if "exec" in config:
        import shutil
        import subprocess

        home = config["exec"]
        env = {
            **os.environ,
            "HOME": home,
            "TMUX_TMPDIR": home,
            "SSH_CONNECTION": "192.0.2.7 50000 192.0.2.1 22",
            "PATH": f"{home}/bin{os.pathsep}{os.environ['PATH']}",
        }
        for name in ("TMUX", "XDG_CONFIG_HOME"):
            env.pop(name, None)
        # sh rather than bash.exe, which may be WSL on Windows.
        sys.exit(
            subprocess.run([shutil.which("sh"), "-s"], input=raw, env=env, check=False).returncode
        )
    if "put session.token" in script:
        port = int(re.search(r"^put port (\d+)", script, re.M)[1])
        token = re.search(r"^put session.token (\S+)", script, re.M)[1]
        record("register", host, port=port, token=token)
        write(registered_file, {"port": port})
    elif "probe-identity" in script:
        record("check", host)
        tunnel, registered = read(tunnel_file, {}), read(registered_file, {})
        sys.exit(
            0 if tunnel.get("port") == registered.get("port") and not config.get("dead") else 1
        )
    elif "removed=all" in script:
        record("uninstall", host)
        print("removed=" + config.get("removed", "all"))
    elif "installed=" in script:
        record("install", host)
        if config.get("install_error"):
            fail(config["install_error"], 1)
        write(ROOT / f"{host}.version", re.search(r"^version=(\S+)", script, re.M)[1])
    elif "mktemp -d" in script:
        record("prepare", host)
        print("upload=/home/me/upload.123")
    else:
        record("probe", host)
        version = read(ROOT / f"{host}.version", config.get("version", ""))
        print("Welcome! os=banner")
        for key, value in {
            "os": config.get("os", "Linux"),
            "arch": config.get("arch", "x86_64"),
            "tmux": config.get("tmux", "/usr/bin/tmux"),
            "machine_id": config.get("machine_id", host),
            "uid": "1000",
            "version": version,
            "f12": config.get("f12", ""),
        }.items():
            print(f"{key}={value}")


def scp():
    _, path = ARGS[-1].split(":", 1)
    host = ARGS[-1].split(":", 1)[0].rpartition("@")[2]
    sources = [arg for arg in ARGS[:-1] if os.path.isabs(arg)]
    record("scp", host, names=[Path(source).name for source in sources], path=path)
    home = read(ROOT / f"{host}.json", {}).get("exec")
    if home:
        import shutil

        # Git's sh reports /tmp/... for a folder that Windows programs know by another name.
        path = home + "/.local/" + path.partition("/.local/")[2]
        for source in sources:
            if Path(source).name == "cc-clip-linux-amd64":
                source = ROOT / "cc-clip"
            shutil.copy(source, path)


def keyscan():
    host = ARGS[-1]
    record("keyscan", host)
    for path in ROOT.glob("*.json"):  # Hosts behind an alias are found by hostname.
        if read(path, {}).get("hostname") == host:
            host = path.stem
            break
    print(f"# {ARGS[-1]}:22 SSH-2.0-OpenSSH_9.6")
    print(f"{ARGS[-1]} ssh-rsa AAAA")
    print(f"{ARGS[-1]} ssh-ed25519 {public_key(host)}")


def clipboard():
    import secrets
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import TCPServer

    record("clipboard", env={k: v for k, v in os.environ.items() if k.startswith("CC_CLIP_")})
    if (ROOT / "clipboard-crash").exists():
        fail("clipboard broke", 3)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"service":"cc-clip"}')

        def log_message(self, *_):
            pass

    class Server(HTTPServer):
        def server_bind(self):
            # Without the slow name lookup, as in the engine's own server.
            TCPServer.server_bind(self)

    server = Server(("127.0.0.1", int(ARGS[ARGS.index("--port") + 1])), Handler)
    path = Path(os.environ["HOME"], ".cache/cc-clip/session.token")
    path.parent.mkdir(parents=True, exist_ok=True)
    if "--rotate-token" in ARGS or not path.exists():
        path.write_text(secrets.token_hex(32) + "\n2027-01-01T00:00:00Z\n")
    server.serve_forever()


def keys():
    record("keys")
    if (ROOT / "keys-crash").exists():
        fail("hook broke", 3)
    time.sleep(600)


if __name__ == "__main__":
    {
        "ssh": ssh,
        "scp": scp,
        "ssh-keyscan": keyscan,
        "clipboard": clipboard,
        "keys": keys,
    }[TOOL]()
