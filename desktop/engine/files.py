import os
import secrets
import time


def retry_io(action, attempts=20):
    """Windows briefly locks files that antivirus or another process has open."""
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError:
            if os.name != "nt" or attempt == attempts - 1:
                raise
            time.sleep(0.05)


def write_private(path, data):
    """Replace path in one step so readers never see a partial file."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        retry_io(lambda: os.replace(temporary, path))
    finally:
        temporary.unlink(missing_ok=True)
