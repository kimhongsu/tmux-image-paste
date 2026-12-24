import base64
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from desktop.core import VERSION
from desktop.engine import procs, ssh, worker
from desktop.engine.api import ApiServer
from desktop.engine.components import Clock, Keys
from desktop.engine.logs import LogBook
from desktop.engine.manager import Engine
from desktop.engine.store import ApiError, Server, Store

ROOT = Path(__file__).resolve().parents[1]
FAKE = [sys.executable, "-S", "-E", str(ROOT / "tests/fake_ssh.py")]
CC_CLIP = ROOT / "dist" / ("cc-clip.exe" if os.name == "nt" else "cc-clip")
DENIED = "me@host: Permission denied (publickey,password)."
REFUSED = "ssh: connect to host h port 22: Connection refused"
CHANGED = "@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed."


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fingerprint_of(host):
    blob = b"\0\0\0\x0bssh-ed25519" + host.encode()
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def alive(pid):
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class FastClock(Clock):
    """Shortens waits of a second or more and remembers them per thread."""

    def __init__(self):
        self.waits = defaultdict(list)
        self.offset = 0
        self.uptime = 0

    def time(self):
        return time.time() + self.offset

    def monotonic(self):
        return time.monotonic() + self.uptime

    def wait(self, event, seconds):
        if seconds >= 100:
            return event.wait(seconds)
        if seconds >= 1:
            self.waits[threading.current_thread().name].append(seconds)
            return event.wait(0.02)
        return event.wait(min(seconds, 0.03))


class EngineCase(unittest.TestCase):
    def setUp(self):
        real = worker.payload_file

        def payload_file(name):
            """A fresh checkout has no build output, and most tests only copy the files."""
            path = real(name)
            if not path.exists():
                path = self.root / "payload" / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"not built")
            return path

        patcher = patch.object(worker, "payload_file", payload_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "fake"
        self.state.mkdir()
        self.base = self.root / "home"
        self.commands = {
            "ssh": [*FAKE, str(self.state)],
            "clipboard": [*FAKE, str(self.state), "clipboard"],
            "keys": [*FAKE, str(self.state), "keys"],
        }
        self.clock = FastClock()

    def open(self, start=True):
        self.store = Store(self.base)
        if self.store.settings["local_port"] == 18339:
            self.store.update_settings({"local_port": free_port()})
        self.log = LogBook(self.base)
        self.engine = Engine(self.store, self.log, clock=self.clock, commands=self.commands)
        self.addCleanup(self.engine.stop)
        if start:
            self.engine.start()
        return self.engine

    def behave(self, host, **config):
        (self.state / f"{host}.json").write_text(json.dumps(config))

    def add(self, host, user="me", connect=True, **config):
        if config or not (self.state / f"{host}.json").exists():
            self.behave(host, **{"version": VERSION, **config})
        return self.engine.add_server(user, host, 0, connect)["id"]

    def server(self, server_id):
        return next(s for s in self.engine.state()["servers"] if s["id"] == server_id)

    def calls(self, kind=None, host=None):
        found = []
        for path in sorted(self.state.glob("calls/*.json")):
            call = json.loads(path.read_text())
            if kind in (None, call["kind"]) and host in (None, call["host"]):
                found.append(call)
        return found

    def until(self, condition, message="", seconds=15):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                logs = "\n".join(line["text"] for line in self.log.read()["lines"][-30:])
                self.fail(f"{message or 'timed out'}\n{self.engine.state()}\n{logs}")
            time.sleep(0.02)

    def until_phase(self, server_id, phase, code=None):
        def reached():
            server = self.server(server_id)
            return server["phase"] == phase and (
                code is None or (server["error"] or {}).get("code") == code
            )

        self.until(reached, f"{server_id} did not become {phase} {code}")
        return self.server(server_id)


class ConnectionTests(EngineCase):
    def test_ten_servers_connect_and_one_failure_stays_alone(self):
        self.open()
        bad = self.add("host0", fail=REFUSED)
        good = [self.add(f"host{index}") for index in range(1, 10)]
        for server_id in good:
            self.assertIsNone(self.until_phase(server_id, "connected")["error"])
        self.until_phase(bad, "error", "unreachable")
        state = self.engine.state()
        self.assertEqual(state["counts"], {"connected": 9, "connecting": 0, "error": 1, "off": 0})
        self.assertEqual(state["overall"], "error")
        pids = {call["host"]: call["pid"] for call in self.calls("tunnel")}
        time.sleep(0.5)
        self.assertEqual(len(self.calls("tunnel")), 9)
        self.assertTrue(all(alive(pid) for pid in pids.values()))
        self.engine.disconnect(bad)
        self.until(lambda: self.engine.state()["overall"] == "connected")

    def test_a_slow_server_does_not_delay_another(self):
        self.open()
        slow = self.add("slow", delay=5)
        self.until_phase(self.add("quick"), "connected")
        self.assertEqual(self.server(slow)["phase"], "connecting")
        started = time.monotonic()
        self.engine.disconnect(slow)
        self.until_phase(slow, "off")
        self.assertLess(time.monotonic() - started, 3)

    def test_retry_intervals(self):
        self.open()
        server_id = self.add("host", fail=REFUSED)
        name = f"server-{server_id}"
        self.until(lambda: len(self.clock.waits[name]) >= 7)
        self.assertEqual(self.clock.waits[name][:7], [5, 10, 20, 40, 60, 60, 60])

    def test_known_server_is_retrying_before_it_turns_red(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        phases = []
        original = self.engine.phase_changed

        def watch():
            current = self.engine.workers[server_id]
            phases.append((current.phase, (current.error or {}).get("code")))
            original()

        self.engine.phase_changed = watch
        self.behave("host", fail=REFUSED)
        (self.state / "host.drop").touch()
        self.until_phase(server_id, "error", "unreachable")
        self.assertEqual(phases[:4], [("connecting", "unreachable")] * 4)
        self.behave("host", version=VERSION)
        self.until_phase(server_id, "connected")
        self.assertNotIn(("connecting", None), phases)

    def test_first_auth_failure_stops(self):
        self.open()
        server_id = self.add("host", fail=DENIED)
        self.until_phase(server_id, "error", "auth_failed")
        time.sleep(0.3)
        self.assertEqual(len(self.calls("refused")), 1)
        self.engine.disconnect(server_id)
        self.assertIsNone(self.until_phase(server_id, "off")["error"])
        self.behave("host", version=VERSION)
        self.engine.connect(server_id)
        self.until_phase(server_id, "connected")

    def test_auth_failure_after_boot_recovers_by_itself(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        self.engine.stop()
        self.behave("host", fail=DENIED)
        self.clock = FastClock()
        self.open()
        self.until_phase(server_id, "error", "auth_failed")
        name = f"server-{server_id}"
        self.until(lambda: len(self.clock.waits[name]) >= 3)
        self.assertEqual(set(self.clock.waits[name]), {60})
        self.behave("host", version=VERSION)
        self.until_phase(server_id, "connected")

    def test_permanent_errors_stop(self):
        self.open()
        cases = {
            "host_key_changed": {"fail": CHANGED},
            "tmux_missing": {"tmux": ""},
            "f12_conflict": {"f12": "bind-key -T root F12 kill-server"},
            "unsupported_platform": {"os": "Darwin", "arch": "arm64"},
        }
        ids = {}
        for number, (code, config) in enumerate(cases.items()):
            ids[code] = self.add(f"host{number}", **config)
        for code, server_id in ids.items():
            error = self.until_phase(server_id, "error", code)["error"]
            self.assertTrue(error["message"])
            self.assertFalse(self.clock.waits[f"server-{server_id}"])
        binding = self.server(ids["f12_conflict"])["error"]["detail"]["binding"]
        self.assertIn("kill-server", binding)
        self.assertEqual(self.calls("register"), [])

    def test_same_account_under_two_names_is_rejected(self):
        self.open()
        first = self.add("alias", machine_id="m1")
        self.until_phase(first, "connected")
        second = self.add("10.0.0.1", machine_id="m1")
        error = self.until_phase(second, "error", "duplicate_account")["error"]
        self.assertEqual(error["detail"]["server"], first)
        self.assertEqual(self.server(first)["phase"], "connected")
        # Cleaning up the duplicate would disconnect the entry that works.
        result = self.engine.delete_server(second, True)
        self.assertFalse(result["cleaned"])
        self.assertEqual(self.calls("uninstall"), [])

    def test_busy_remote_port_moves_to_the_next_one(self):
        self.open()
        server_id = self.add("host", busy=[18339, 18340])
        self.until_phase(server_id, "connected")
        self.assertEqual(self.server(server_id)["remote_port"], 18341)
        self.assertEqual(self.calls("register")[-1]["port"], 18341)
        self.assertEqual(Store(self.base).get(server_id).remote_port, 18341)

    def test_ports_exhausted(self):
        self.assertEqual(worker.PORT_ATTEMPTS, 20)
        attempts = patch("desktop.engine.worker.PORT_ATTEMPTS", 4)
        attempts.start()
        self.addCleanup(attempts.stop)
        self.open()
        server_id = self.add("host", busy=list(range(18339, 18400)))
        self.until_phase(server_id, "error", "ports_exhausted")
        self.engine.disconnect(server_id)
        self.until_phase(server_id, "off")
        self.assertEqual(self.calls("tunnel")[3]["port"], 18342)
        self.assertEqual(self.server(server_id)["remote_port"], 18339)

    def test_install_only_replaces_older_components(self):
        self.open()
        old = self.add("old", version="0.2.9")
        new = self.add("newer", version="9.0.0")
        none = self.add("fresh", version="", arch="aarch64")
        for server_id in (old, new, none):
            self.until_phase(server_id, "connected")
        self.assertEqual({call["host"] for call in self.calls("install")}, {"old", "fresh"})
        uploads = self.calls("scp", "fresh")
        self.assertEqual(uploads[0]["names"], ["cc-clip-linux-arm64"])
        self.assertEqual(uploads[0]["path"], "/home/me/upload.123/cc-clip")
        self.assertEqual(uploads[1]["names"], ["tmux-image-paste", "tmux.conf"])

    def test_install_failure_shows_the_reason(self):
        self.open()
        server_id = self.add("host", version="", install_error="디스크 공간 부족")
        error = self.until_phase(server_id, "error", "install_failed")["error"]
        self.assertIn("디스크 공간 부족", error["message"])

    def test_waking_from_sleep_retries_at_once(self):
        self.open()
        server_id = self.add("host", fail=REFUSED)
        waits = self.clock.waits[f"server-{server_id}"]
        self.until(lambda: len(waits) >= 6)
        self.clock.offset += 3600
        self.until(lambda: 5 in waits[6:], "backoff was not reset")

    def test_waking_from_sleep_replaces_a_dead_tunnel(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        self.behave("host", version=VERSION, dead=True)
        self.clock.offset += 3600
        self.until_phase(server_id, "connecting")
        self.behave("host", version=VERSION)
        self.until_phase(server_id, "connected")
        self.assertEqual(len(self.calls("tunnel")), 2)

    def test_deleting_a_server_rotates_the_token(self):
        self.open()
        gone, stays = self.add("gone"), self.add("stays")
        off = self.add("off", connect=False)
        for server_id in (gone, stays):
            self.until_phase(server_id, "connected")
        old = self.calls("register", "stays")[-1]["token"]
        result = self.engine.delete_server(gone, True)
        self.assertTrue(result["cleaned"], result)
        self.assertEqual(len(self.calls("uninstall", "gone")), 1)
        self.until(lambda: self.calls("register", "stays")[-1]["token"] != old)
        self.assertEqual(self.server(stays)["phase"], "connected")
        self.assertEqual(len(self.calls("tunnel", "stays")), 1)
        self.assertFalse(Store(self.base).rotate_token)
        self.assertEqual({s["id"] for s in self.engine.state()["servers"]}, {stays, off})

    def test_rotation_survives_a_crash(self):
        self.open(start=False)
        self.store.rotate_token = True
        self.store.save()
        self.engine.start()
        self.until(lambda: self.calls("clipboard"))
        self.assertIn("--rotate-token", self.calls("clipboard")[0]["args"])
        self.until(lambda: not Store(self.base).rotate_token)

    def test_deleting_an_unreachable_server_explains_manual_cleanup(self):
        self.open()
        server_id = self.add("host", connect=False, fail=REFUSED)
        result = self.engine.delete_server(server_id, True)
        self.assertFalse(result["cleaned"])
        self.assertIn("tmux-image-paste", result["message"])
        self.assertEqual(self.engine.state()["servers"], [])

    def test_token_never_appears_in_arguments_or_logs(self):
        self.open()
        self.until_phase(self.add("host", version=""), "connected")
        token = self.calls("register")[0]["token"]
        self.assertRegex(token, r"\A[0-9a-f]{64}\Z")
        for call in self.calls():
            self.assertNotIn(token, " ".join(call["args"]))
            if call["kind"] not in ("clipboard", "keys", "keyscan"):
                self.assertIn("BatchMode=yes", call["args"])
        self.assertNotIn(token, (self.base / "engine.log").read_text(encoding="utf-8"))

    def test_autoconnect_off_starts_disconnected(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        self.engine.edit_settings({"autoconnect": False})
        self.engine.stop()
        self.open()
        time.sleep(0.2)
        self.assertEqual(self.server(server_id)["phase"], "off")
        self.assertEqual(self.engine.state()["overall"], "off")

    def test_editing_the_address_reconnects(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        self.behave("elsewhere", version=VERSION)
        self.engine.edit_server(server_id, {"host": "elsewhere"})
        self.until(lambda: self.calls("tunnel", "elsewhere"))
        self.until_phase(server_id, "connected")
        self.assertFalse(alive(self.calls("tunnel", "host")[0]["pid"]))


class HostKeyTests(EngineCase):
    def setUp(self):
        super().setUp()
        self.known = self.state / "known hosts/known_hosts"

    def test_unknown_host_is_registered_after_approval(self):
        self.open()
        server_id = self.add("host", needs_trust=True, hostname="10.0.0.9", port="2222")
        error = self.until_phase(server_id, "error", "host_key_unknown")["error"]
        shown = error["detail"]["fingerprint"]
        self.assertEqual(shown, fingerprint_of("host"))
        self.assertFalse(self.known.exists())
        with self.assertRaises(ApiError):
            self.engine.trust_host(server_id, "SHA256:other")
        self.known.parent.mkdir()
        self.known.write_text("old ssh-rsa AAAA")
        self.engine.trust_host(server_id, shown)
        self.until_phase(server_id, "connected")
        first, second = self.known.read_text().splitlines()
        self.assertEqual(first, "old ssh-rsa AAAA")
        self.assertTrue(second.startswith("[10.0.0.9]:2222 ssh-ed25519 "))

    def test_key_that_changed_after_approval_is_refused(self):
        self.open()
        server_id = self.add("host", needs_trust=True)
        shown = self.until_phase(server_id, "error")["error"]["detail"]["fingerprint"]
        self.behave("host", needs_trust=True, key="attacker")
        self.engine.trust_host(server_id, shown)
        self.until(lambda: len(self.calls("keyscan")) == 2)
        error = self.until_phase(server_id, "error", "host_key_unknown")["error"]
        self.assertEqual(error["detail"]["fingerprint"], fingerprint_of("attacker"))
        self.assertFalse(self.known.exists())

    def test_host_key_alias_and_proxy(self):
        client = ssh.Ssh(self.commands["ssh"])
        server = Server("", "me", "host")
        self.behave("host", ssh_config=["hostkeyalias Work"], port="2222")
        self.assertEqual(client.host_key(server).name, "work")
        self.behave("host", ssh_config=["proxyjump bastion"])
        with self.assertRaises(ssh.ServerError) as caught:
            client.host_key(server)
        self.assertEqual(caught.exception.code, "host_key_unknown")
        self.assertEqual(caught.exception.detail, {})

    @unittest.skipUnless(shutil.which("ssh-keygen"), "requires OpenSSH")
    def test_fingerprint_matches_ssh_keygen(self):
        path = self.root / "key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        kind, blob = path.with_name("key.pub").read_text().split()[:2]
        shown = subprocess.run(
            ["ssh-keygen", "-lf", str(path) + ".pub"], check=True, capture_output=True, text=True
        ).stdout.split()[1]
        self.assertEqual(ssh.HostKey("h", kind, blob, path).fingerprint, shown)


class ComponentTests(EngineCase):
    def test_shortcut_helper_runs_only_while_connected(self):
        self.open()
        server_id = self.add("host", connect=False)
        self.until(lambda: self.engine.clipboard.token)
        self.assertEqual(self.calls("keys"), [])
        self.engine.connect(server_id)
        self.until(lambda: self.calls("keys"))
        pid = self.calls("keys")[0]["pid"]
        self.assertTrue(alive(pid))
        self.engine.disconnect(server_id)
        self.until(lambda: not alive(pid))
        self.assertTrue(self.engine.state()["components"]["keys"]["ok"])

    def test_shortcut_helper_gives_up_but_the_tunnel_stays(self):
        self.open()
        (self.state / "keys-crash").touch()
        server_id = self.add("host")
        self.until(lambda: not self.engine.state()["components"]["keys"]["ok"])
        state = self.engine.state()
        self.assertEqual(state["components"]["keys"]["code"], "keys_failed")
        self.assertEqual(state["overall"], "error")
        self.assertEqual(self.server(server_id)["phase"], "connected")
        self.assertEqual(len(self.calls("keys")), 3)
        (self.state / "keys-crash").unlink()
        self.engine.restart_component("keys")
        self.until(lambda: self.engine.state()["components"]["keys"]["ok"])
        self.assertEqual(len(self.calls("tunnel")), 1)

    def test_clipboard_service_restarts_and_gives_up(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        environment = self.calls("clipboard")[0]["env"]
        self.assertEqual(environment["CC_CLIP_PASTE_STAMP"], str(self.base / "last-paste"))
        self.assertEqual(environment["CC_CLIP_MAX_IMAGE_MB"], "50")
        os.kill(self.calls("clipboard")[0]["pid"], 9)
        self.until(lambda: len(self.calls("clipboard")) == 2 and self.engine.clipboard.token)
        self.assertEqual(self.server(server_id)["phase"], "connected")
        (self.state / "clipboard-crash").touch()
        os.kill(self.calls("clipboard")[1]["pid"], 9)
        self.until(lambda: not self.engine.state()["components"]["clipboard"]["ok"])
        self.assertEqual(self.engine.state()["components"]["clipboard"]["code"], "clipboard_failed")

    def test_busy_local_port(self):
        with socket.create_server(("127.0.0.1", 0)) as other:
            self.open(start=False)
            self.store.update_settings({"local_port": other.getsockname()[1]})
            self.engine.start()
            server_id = self.add("host")
            self.until(
                lambda: self.engine.state()["components"]["clipboard"]["code"] == "port_in_use"
            )
            self.assertEqual(self.server(server_id)["phase"], "connecting")
            self.engine.edit_settings({"local_port": free_port()})
            self.until_phase(server_id, "connected")
        self.assertTrue(self.engine.state()["components"]["clipboard"]["ok"])

    def test_changing_the_local_port_moves_the_tunnels(self):
        self.open()
        server_id = self.add("host")
        self.until_phase(server_id, "connected")
        port = free_port()
        self.engine.edit_settings({"local_port": port})
        self.until(lambda: len(self.calls("tunnel")) == 2)
        self.until_phase(server_id, "connected")
        self.assertIn(f"127.0.0.1:18339:127.0.0.1:{port}", self.calls("tunnel")[1]["args"])


class PermissionTests(unittest.TestCase):
    def test_mac_asks_for_the_permission_once(self):
        keys = Keys(Path("unused"), None, None, lambda: 1)
        with (
            patch("desktop.engine.components.platform.system", return_value="Darwin"),
            patch("desktop.engine.components.subprocess.run") as run,
        ):
            run.return_value.returncode = 77
            self.assertEqual(keys.blocked()[0], "accessibility_required")
            self.assertEqual(keys.blocked()[0], "accessibility_required")
            run.return_value.returncode = 0
            self.assertIsNone(keys.blocked())
        options = [call.args[0][1] for call in run.call_args_list]
        self.assertEqual(
            options, ["--request-permissions", "--check-permissions", "--check-permissions"]
        )


class ClassifyTests(unittest.TestCase):
    def test_ssh_messages(self):
        cases = {
            DENIED: "auth_failed",
            "Received disconnect from h: Too many authentication failures": "auth_failed",
            CHANGED: "host_key_changed",
            "No ED25519 host key is known for h\nHost key verification failed.": "host_key_unknown",
            REFUSED: "unreachable",
            "ssh: Could not resolve hostname h: 알려진 호스트가 없습니다.": "unreachable",
            "ssh: connect to host h port 22: Permission denied": "unreachable",
            "ssh: connect to host h port 22: \ufffd\ufffd": "unreachable",
            "Bad owner or permissions on config": "unknown",
            "": "unknown",
        }
        for text, code in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ssh.classify(text).code, code)

    def test_undecodable_output(self):
        for data in [b"\xbf\xac\xb0\xe1", b"\xff\xfe\x00", "연결".encode()]:
            self.assertIsInstance(procs.decode(data), str)
        self.assertEqual(procs.decode("연결".encode()), "연결")

    def test_known_hosts_path_with_spaces(self):
        path = r"C:\Users\Hong Su/.ssh/known_hosts"
        self.assertEqual(ssh.known_hosts_path(f"{path} {path}2"), Path(path))
        self.assertEqual(ssh.known_hosts_path("/a/b /c/d"), Path("/a/b"))
        for value in ["none", "/dev/null", ""]:
            with self.assertRaises(ssh.ServerError):
                ssh.known_hosts_path(value)

    def test_key_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertFalse(ssh.key_commands(home)["exists"])
            (home / ".ssh").mkdir()
            (home / ".ssh/id_rsa.pub").touch()
            for windows in (True, False):
                result = ssh.key_commands(home, windows)
                self.assertTrue(result["exists"])
                self.assertIn("id_rsa.pub", result["register_command"])
                self.assertIn("{target}", result["register_command"])


class ApiTests(EngineCase):
    def setUp(self):
        super().setUp()
        self.open(start=False)
        self.api = ApiServer(self.engine, "secret")
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)
        threading.Thread(target=self.api.serve_forever, daemon=True).start()

    def call(self, method, path, body=None, token="secret"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.api.server_port}{path}",
            data=body if isinstance(body, bytes) else body and json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_every_request_needs_the_token(self):
        for method, path in [("GET", "/state"), ("POST", "/quit"), ("POST", "/servers")]:
            for token in ["wrong", "", "secret2"]:
                status, body = self.call(method, path, {"host": "h"}, token)
                self.assertEqual((status, body["code"]), (401, "unauthorized"))
        self.assertFalse(self.engine.closing.is_set())
        self.assertEqual(self.api.server_address[0], "127.0.0.1")

    def test_servers(self):
        new = {"user": "me", "host": "host", "ssh_port": 0, "connect": False}
        status, server = self.call("POST", "/servers", new)
        self.assertEqual(status, 201)
        self.assertEqual(
            server,
            {
                "id": server["id"],
                "user": "me",
                "host": "host",
                "ssh_port": 0,
                "remote_port": 18339,
                "enabled": False,
                "last_connected": None,
                "phase": "off",
                "error": None,
            },
        )
        path = f"/servers/{server['id']}"
        self.assertEqual(self.call("POST", "/servers", new)[1]["code"], "duplicate")
        self.assertEqual(self.call("PATCH", path, {"ssh_port": 22})[1]["ssh_port"], 22)
        for body, code in [
            ({"host": "-oProxyCommand=x"}, "invalid_host"),
            ({"user": "a;b"}, "invalid_user"),
            ({"remote_port": 1}, "invalid_port"),
            ({"enabled": True}, "invalid_request"),
        ]:
            status, answer = self.call("PATCH", path, body)
            self.assertEqual((status, answer["code"]), (400, code))
        self.assertEqual(self.call("POST", path + "/trust-host", {"fingerprint": "x"})[0], 409)
        self.assertEqual(self.call("DELETE", path + "?cleanup=0")[1]["cleaned"], False)
        for method, tail in [("DELETE", ""), ("PATCH", ""), ("POST", "/connect")]:
            self.assertEqual(self.call(method, path + tail, {})[1]["code"], "not_found")

    def test_connecting_through_the_api(self):
        self.engine.start()
        self.behave("host", version=VERSION)
        _, server = self.call("POST", "/servers", {"user": "me", "host": "host", "connect": True})
        self.until_phase(server["id"], "connected")
        self.assertEqual(self.call("POST", "/disconnect-all"), (202, {}))
        self.until_phase(server["id"], "off")
        self.assertEqual(self.call("POST", "/connect-all"), (202, {}))
        self.until_phase(server["id"], "connected")

    def test_connection_test_reports_each_step(self):
        self.behave("good", version="")
        self.behave("notmux", tmux="")
        self.behave("denied", fail=DENIED)

        def check(host):
            _, body = self.call("POST", "/test", {"user": "me", "host": host, "ssh_port": 0})
            return [(c["name"], c["ok"], c["code"]) for c in body["checks"]]

        names = ["ssh", "platform", "tmux", "f12"]
        self.assertEqual(check("good"), [(name, True, "") for name in names])
        self.assertEqual(
            check("notmux"),
            [
                ("ssh", True, ""),
                ("platform", True, ""),
                ("tmux", False, "tmux_missing"),
                ("f12", None, ""),
            ],
        )
        self.assertEqual(check("denied")[0], ("ssh", False, "auth_failed"))
        self.assertEqual(self.engine.state()["servers"], [])

    def test_settings_logs_and_bad_requests(self):
        self.assertEqual(self.call("PATCH", "/settings", {"theme": "dark"})[1]["theme"], "dark")
        self.assertEqual(
            self.call("PATCH", "/settings", {"theme": 1})[1]["code"], "invalid_request"
        )
        self.log.write("warn", "hello", "abc")
        status, logs = self.call("GET", "/logs?server=abc&after=0")
        self.assertEqual((status, logs["lines"][-1]["text"]), (200, "hello"))
        for method, path, body in [
            ("POST", "/servers", b"{"),
            ("POST", "/servers", b"[]"),
            ("POST", "/servers", b"\xff"),
            ("POST", "/servers", {"user": "x"}),
            ("GET", "/logs?after=x", None),
        ]:
            status, answer = self.call(method, path, body)
            self.assertEqual((status, answer["code"]), (400, "invalid_request"))
        for method, path in [("GET", "/nope"), ("POST", "/components/x/restart"), ("GET", "/quit")]:
            self.assertEqual(self.call(method, path)[0], 404)
        self.assertEqual(self.call("POST", "/components/keys/restart"), (202, {}))
        self.assertEqual(self.call("POST", "/quit"), (200, {}))
        self.assertTrue(self.engine.closing.wait(5))

    def test_starting_needs_no_name_lookup(self):
        with patch("socket.getfqdn", side_effect=AssertionError):
            api = ApiServer(self.engine, "secret")
        api.server_close()
        self.assertGreater(api.server_port, 0)

    def test_closing_ends_the_serving_thread_without_an_error(self):
        api = ApiServer(self.engine, "secret")
        errors = []
        with patch("threading.excepthook", errors.append):
            thread = threading.Thread(target=api.serve_forever, daemon=True)
            thread.start()
            urllib.request.urlopen(
                urllib.request.Request(
                    f"http://127.0.0.1:{api.server_port}/state",
                    headers={"Authorization": "Bearer secret"},
                )
            ).close()
            api.close()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

    def test_autostart_registers_the_ui(self):
        self.engine.ui_exe = r"C:\Apps\tmux Image Paste.exe"
        with patch("desktop.core.startup") as startup:
            self.call("PATCH", "/settings", {"autostart": False})
            startup.assert_called_once_with(False, self.engine.ui_exe)
            startup.side_effect = OSError("denied")
            self.assertEqual(self.call("PATCH", "/settings", {"autostart": True})[0], 500)
        self.assertFalse(self.store.settings["autostart"])


class ProcessTests(EngineCase):
    """Runs the engine the way the UI does."""

    def setUp(self):
        super().setUp()
        self.log = LogBook(self.root / "unused")
        store = Store(self.base)
        store.update_settings({"local_port": free_port()})
        self.behave("host", version=VERSION)
        store.update(store.add("me", "host", 0).id, enabled=True)
        self.env = {
            **os.environ,
            "TMUX_IMAGE_PASTE_HOME": str(self.base),
            "TMUX_IMAGE_PASTE_COMMANDS": json.dumps(self.commands),
        }

    def launch(self, wait=True):
        # On Windows a venv's python.exe starts the real one, which has another process id.
        python = getattr(sys, "_base_executable", sys.executable)
        process = subprocess.Popen(
            [python, str(ROOT / "desktop/main.py"), "--engine", "--ui-exe", "unused.exe"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        if wait:
            self.eventually(lambda: self.control().get("pid") == process.pid)
            self.eventually(
                lambda: (
                    self.ask("GET", "/state")["servers"][0]["phase"] == "connected"
                    and self.calls("keys")
                )
            )
        return process

    def eventually(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            if time.monotonic() > deadline:
                log = self.base / "engine.log"
                self.fail(log.read_text(encoding="utf-8") if log.exists() else "no log")
            time.sleep(0.05)

    def control(self):
        try:
            return json.loads((self.base / "control.json").read_text())
        except OSError:
            return {}

    def ask(self, method, path):
        control = self.control()
        request = urllib.request.Request(
            f"http://127.0.0.1:{control['port']}{path}",
            headers={"Authorization": "Bearer " + control["token"]},
            method=method,
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def children(self):
        pids = {c["pid"] for kind in ("tunnel", "clipboard", "keys") for c in self.calls(kind)}
        self.assertGreaterEqual(len(pids), 3)
        return pids

    def test_quit_leaves_nothing_behind(self):
        process = self.launch()
        self.assertEqual(self.control()["version"], VERSION)
        second = self.launch(wait=False)
        self.assertEqual(second.wait(15), 0)
        self.assertEqual(self.control()["pid"], process.pid)
        pids = self.children()
        self.assertTrue(all(map(alive, pids)))
        self.ask("POST", "/quit")
        self.assertEqual(process.wait(20), 0)
        self.assertFalse(any(map(alive, pids)))
        self.assertEqual(self.control(), {})

    @unittest.skipIf(sys.platform == "darwin", "no kill-on-exit support")
    def test_killed_engine_takes_its_children_along(self):
        process = self.launch()
        pids = self.children()
        process.kill()
        process.wait()
        self.eventually(lambda: not any(map(alive, pids)))
        self.assertTrue(self.control())
        # The leftover control.json must not block a new engine.
        restarted = self.launch()
        stopped = subprocess.run(
            [sys.executable, str(ROOT / "desktop/main.py"), "--stop"],
            env=self.env,
            check=False,
            timeout=30,
        )
        self.assertEqual(stopped.returncode, 0)
        self.assertEqual(restarted.wait(5), 0)


@unittest.skipUnless(shutil.which("sh") and CC_CLIP.exists(), "requires sh and scripts/build.py")
class RealScriptTests(EngineCase):
    def test_whole_path_with_the_real_scripts_and_service(self):
        home = self.root / "server"
        (home / "bin").mkdir(parents=True)
        for name, text in {
            "uname": 'case "$1" in -s) echo Linux;; *) echo x86_64;; esac',
            "tmux": "exit 1",
        }.items():
            path = home / "bin" / name
            path.write_bytes(f"#!/bin/sh\n{text}\n".encode())
            path.chmod(0o755)
        shutil.copy(CC_CLIP, self.state / "cc-clip")
        remote_port = free_port()
        self.behave("host", exec=home.as_posix())
        self.commands["clipboard"] = [str(CC_CLIP)]
        self.open()
        server_id = self.add("host", connect=False)
        self.engine.edit_server(server_id, {"remote_port": remote_port})
        self.engine.connect(server_id)
        self.until_phase(server_id, "connected")
        shared = home / ".local/share/tmux-image-paste"
        client = shared / "clients" / self.store.client_id
        self.assertEqual((shared / "version").read_text().strip(), VERSION)
        self.assertEqual((client / "port").read_text().strip(), str(remote_port))
        self.assertEqual((client / "ip").read_text().strip(), "192.0.2.7")
        self.assertIn("source-file", (home / ".tmux.conf").read_text())
        self.assertEqual(list(shared.glob("upload.*")), [])
        old = (client / "session.token").read_text()
        other = self.add("other", connect=False)
        self.engine.delete_server(other, False)

        def token_changed():
            try:
                return (client / "session.token").read_text() != old
            except PermissionError:
                return False  # Windows blocks reading while the file is being replaced.

        self.until(token_changed)
        self.until(lambda: self.engine.workers[server_id]._check(self.store.get(server_id)))
        result = self.engine.delete_server(server_id, True)
        self.assertTrue(result["cleaned"], result)
        self.assertFalse(shared.exists())
        self.assertFalse(re.search("tmux-image-paste", (home / ".tmux.conf").read_text()))


if __name__ == "__main__":
    unittest.main()
