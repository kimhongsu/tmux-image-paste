import hashlib
import os
import selectors
import shlex
import socket
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

from Xlib import XK, X, display
from Xlib.ext import xtest

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def png():
    def chunk(name, data):
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 20, 20, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\0\0" * 20) * 20))
        + chunk(b"IEND", b"")
    )


def main():
    children = []
    socket_name = "image-paste-x11-check"
    try:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            base = temp / "data/tmux-image-paste"
            (base / "state/home").mkdir(parents=True)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            (base / "port").write_text(str(port))
            (base / "cc-clip").symlink_to(ROOT / "dist/cc-clip")
            (base / "tmux-image-paste").symlink_to(ROOT / "src/tmux-image-paste")
            env = {
                **os.environ,
                "TMUX_IMAGE_PASTE_HOME": str(base),
                "TMUX_IMAGE_PASTE_PORT": str(port),
                "XDG_SESSION_TYPE": "x11",
            }
            env.pop("WAYLAND_DISPLAY", None)
            daemon_env = {**env, "HOME": str(base / "state/home")}
            daemon = subprocess.Popen(
                [str(base / "cc-clip"), "serve", "--port", str(port)],
                env=daemon_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            children.append(daemon)
            token = base / "state/home/.cache/cc-clip/session.token"
            for _ in range(80):
                if token.exists():
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("clipboard daemon not ready")
            image = png()

            def clipboard(data, mime):
                owner = subprocess.Popen(
                    ["xclip", "-selection", "clipboard", "-t", mime, "-quiet"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                owner.stdin.write(data)
                owner.stdin.close()
                children.append(owner)
                return owner

            owner = clipboard(image, "image/png")
            received = temp / "received"
            run(
                "tmux",
                "-L",
                socket_name,
                "new-session",
                "-d",
                "-s",
                "check",
                "cat > " + shlex.quote(str(received)),
            )
            command = (
                "TMUX_IMAGE_PASTE_DIR="
                + shlex.quote(str(base))
                + " "
                + shlex.quote(str(base / "tmux-image-paste"))
                + ' "#{socket_path}" "#{pane_id}" F12'
            )
            run("tmux", "-L", socket_name, "bind-key", "-n", "F12", "run-shell", "-b", command)
            term = subprocess.Popen(
                [
                    "xterm",
                    "-class",
                    "XTerm",
                    "-xrm",
                    "*VT100.translations: #override Ctrl Shift<Key>V: insert-selection(CLIPBOARD)",
                    "-e",
                    "tmux",
                    "-L",
                    socket_name,
                    "attach",
                    "-t",
                    "check",
                ],
                env=env,
            )
            children.append(term)
            connection = display.Display()
            for _ in range(80):
                windows = [
                    window
                    for window in connection.screen().root.query_tree().children
                    if "XTerm" in (window.get_wm_class() or ())
                    and window.get_attributes().map_state == X.IsViewable
                ]
                if windows:
                    windows[0].set_input_focus(X.RevertToParent, X.CurrentTime)
                    connection.sync()
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("xterm not ready")
            for name in ("t", "Return"):
                code = connection.keysym_to_keycode(XK.string_to_keysym(name))
                xtest.fake_input(connection, X.KeyPress, code)
                xtest.fake_input(connection, X.KeyRelease, code)
            connection.sync()
            time.sleep(0.3)
            assert received.read_text().strip() == "t", (
                "test terminal did not receive ordinary keyboard input"
            )
            hook = subprocess.Popen(
                [str(ROOT / "dist/desktop/tmux Image Paste/tmux Image Paste"), "--keys"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            children.append(hook)
            selector = selectors.DefaultSelector()
            selector.register(hook.stdout, selectors.EVENT_READ)
            assert selector.select(20), "hook startup timed out"
            assert b"X11 keyboard hook ready" in hook.stdout.readline(), "hook failed"

            def key(name, pressed):
                xtest.fake_input(
                    connection,
                    X.KeyPress if pressed else X.KeyRelease,
                    connection.keysym_to_keycode(XK.string_to_keysym(name)),
                )

            def paste(hold=False):
                for name in ("Control_L", "Shift_L", "v"):
                    key(name, True)
                connection.sync()
                if hold:
                    time.sleep(0.8)
                    pane = run("tmux", "-L", socket_name, "capture-pane", "-p")
                    assert "/" in pane, (
                        "image paste did not reach terminal while modifiers were held"
                    )
                for name in ("v", "Shift_L", "Control_L"):
                    key(name, False)
                connection.sync()
                time.sleep(2)
                key("Return", True)
                key("Return", False)
                connection.sync()
                time.sleep(0.5)

            paste(hold=True)
            path = received.read_text().strip().splitlines()[-1]
            if not path.startswith("/"):
                print("Focused X11 window:", connection.get_input_focus().focus, flush=True)
                print(
                    "tmux pane:", run("tmux", "-L", socket_name, "capture-pane", "-p"), flush=True
                )
                print("tmux messages:", run("tmux", "-L", socket_name, "show-messages"), flush=True)
                print("Hook return code:", hook.poll(), flush=True)
                if hook.poll() is not None:
                    print(hook.stdout.read().decode(), flush=True)
                elif selector.select(0):
                    print(os.read(hook.stdout.fileno(), 8192).decode(), flush=True)
                result = subprocess.run(
                    [str(base / "cc-clip"), "paste", "--port", str(port)],
                    env=daemon_env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                print(
                    "Direct clipboard fetch:",
                    result.returncode,
                    result.stdout,
                    result.stderr,
                    flush=True,
                )
            assert path.startswith("/"), repr(path)
            assert (
                hashlib.sha256(Path(path).read_bytes()).digest() == hashlib.sha256(image).digest()
            )
            owner.terminate()
            owner.wait(timeout=3)
            clipboard(b"ordinary text", "UTF8_STRING")
            paste()
            assert received.read_text().splitlines()[-1] == "ordinary text", received.read_text()
            print(
                "X11: frozen shortcut helper → tmux image attachment path and ordinary text paste both passed"
            )
    finally:
        subprocess.run(["tmux", "-L", socket_name, "kill-server"], check=False, capture_output=True)
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()


if __name__ == "__main__":
    main()
