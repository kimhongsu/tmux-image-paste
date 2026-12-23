import json
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from desktop.core import VERSION


def main():
    if "--self-test" in sys.argv:
        import platform
        import subprocess

        from desktop.core import payload_file

        suffix = ".exe" if platform.system() == "Windows" else ""
        for name in [
            "cc-clip" + suffix,
            "cc-clip-linux-amd64",
            "cc-clip-linux-arm64",
            "tmux-image-paste",
            "tmux.conf",
        ]:
            if not payload_file(name).is_file():
                raise RuntimeError(f"설치 패키지에 빠진 구성 요소: {name}")
        import desktop.engine.main  # noqa: F401

        subprocess.run(
            [str(payload_file("cc-clip" + suffix)), "--version"],
            check=True,
            capture_output=True,
        )
        if platform.system() == "Darwin":
            import plistlib

            from desktop.core import macos_helper

            helper = macos_helper()
            info = plistlib.loads((helper.parents[1] / "Info.plist").read_bytes())
            if info["CFBundleIdentifier"] != "com.panghuli.tmux-image-paste.keys":
                raise RuntimeError("단축키 도우미의 권한 식별자가 올바르지 않습니다.")
            subprocess.run([str(helper), "--self-test"], check=True, capture_output=True)
        if platform.system() == "Windows":
            from desktop.hooks import windows_keys

            windows_keys(smoke=True)
        Path(sys.argv[sys.argv.index("--self-test") + 1]).write_text(
            json.dumps({"version": VERSION, "ok": True})
        )
    elif "--engine" in sys.argv:
        from desktop.engine.main import main as engine

        sys.exit(engine(sys.argv[1:]))
    elif "--stop" in sys.argv:
        from desktop.engine.main import stop_engine

        sys.exit(stop_engine())
    elif "--keys" in sys.argv:
        from desktop.hooks import main as keys

        keys()
    else:
        sys.exit("사용법: --engine [--ui-exe <화면 프로그램 경로>] | --stop")


if __name__ == "__main__":
    main()
