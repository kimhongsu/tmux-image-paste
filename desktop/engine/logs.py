import re
import threading
from collections import deque

from desktop.engine.store import utc_now

MAX_BYTES = 5 * 1024 * 1024
FILES = 3
MEMORY_LINES = 5000
MAX_LINE = 4000
HIDDEN = "[가림]"
LONG_HEX = re.compile(r"[0-9A-Fa-f]{40,}")
CONTROL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]")


class LogBook:
    def __init__(self, base):
        self.base = base
        self.lock = threading.Lock()
        self.lines = deque(maxlen=MEMORY_LINES)
        self.last = 0
        self.secrets = set()
        base.mkdir(parents=True, exist_ok=True, mode=0o700)

    def redact(self, secret):
        if secret:
            with self.lock:
                self.secrets.add(secret)

    def write(self, level, text, server=""):
        with self.lock:
            for secret in self.secrets:
                text = text.replace(secret, HIDDEN)
            written = []
            for line in LONG_HEX.sub(HIDDEN, text).splitlines():
                line = CONTROL.sub("", line).rstrip()[:MAX_LINE]
                if not line:
                    continue
                self.last += 1
                entry = {
                    "n": self.last,
                    "ts": utc_now(),
                    "level": level,
                    "server": server,
                    "text": line,
                }
                self.lines.append(entry)
                written.append(f"{entry['ts']} {level.upper():5} {server or '-':8} {line}\n")
            try:
                self._append("".join(written).encode("utf-8", errors="replace"))
            except OSError:
                pass  # A full disk must not stop the connections; memory still has the lines.

    def read(self, server="", after=0):
        with self.lock:
            if after > self.last:
                after = 0  # The caller's number came from an earlier engine process.
            return {
                "next": self.last,
                "lines": [
                    dict(line)
                    for line in self.lines
                    if line["n"] > after and (not server or line["server"] == server)
                ],
            }

    def _append(self, data):
        if not data:
            return
        path = self.base / "engine.log"
        try:
            full = path.stat().st_size + len(data) > MAX_BYTES
        except FileNotFoundError:
            full = False
        if full:
            for number in range(FILES - 1, 0, -1):
                source = path if number == 1 else self.base / f"engine.{number - 1}.log"
                if source.exists():
                    source.replace(self.base / f"engine.{number}.log")
        with open(path, "ab") as file:
            file.write(data)
