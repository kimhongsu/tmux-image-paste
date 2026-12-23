"""Start the packaged app with an empty data folder, take a picture of it and quit it.

python tests/smoke.py <program> [screenshot.png]
"""

import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main():
    program = sys.argv[1]
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "TMUX_IMAGE_PASTE_HOME": home}
        app = subprocess.Popen([program], env=env)
        try:
            control = Path(home) / "control.json"
            deadline = time.monotonic() + 60
            while not control.exists():
                assert app.poll() is None, f"the app ended with {app.returncode}"
                assert time.monotonic() < deadline, "the engine did not start"
                time.sleep(0.2)
            print("engine", json.loads(control.read_text())["version"], flush=True)
            time.sleep(6)
            if len(sys.argv) > 2:
                take = (
                    ["screencapture", "-x"]
                    if platform.system() == "Darwin"
                    else ["import", "-window", "root"]
                )
                subprocess.run([*take, sys.argv[2]], check=False)
            second = subprocess.run([program], env=env, timeout=20, check=False)
            assert second.returncode == 0, "a second launch did not hand over to the first"
            assert app.poll() is None, f"the app ended with {app.returncode}"
            quit_code = subprocess.run([program, "--quit"], env=env, timeout=40, check=False)
            assert quit_code.returncode == 0, "--quit failed"
            assert app.wait(10) == 0, f"the app ended with {app.returncode}"
            assert not control.exists(), "the engine is still running"
        finally:
            if app.poll() is None:
                app.kill()
            for log in Path(home).rglob("engine.log"):
                print(log.read_text(encoding="utf-8"))
    print("OK")


if __name__ == "__main__":
    main()
