import platform
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import ttk

from desktop.background import control, stop_background
from desktop.core import (
    VERSION,
    check_local_port,
    install_remote,
    launch_background,
    load_config,
    macos_helper,
    save_config,
    startup,
    validate_config,
)


def main():
    root = tk.Tk()
    root.title("tmux Image Paste")
    root.geometry("600x480")
    root.minsize(460, 440)
    frame = ttk.Frame(root, padding=24)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="원격 tmux에 이미지 붙여넣기", font=("TkDefaultFont", 18, "bold")).pack(
        anchor="w", pady=(0, 8)
    )
    ttk.Label(
        frame,
        text="등록된 SSH key로 로그인합니다. 설치해도 열려 있는 터미널과 AI 도구 세션은 유지됩니다.",
        wraplength=520,
    ).pack(anchor="w", pady=(0, 20))
    try:
        config = load_config()
    except (OSError, ValueError, KeyError):
        config = {"host": "", "ssh_port": 0, "port": 18339, "remote_port": 18339}
    variables = {
        name: tk.StringVar(value=str(value) if value else "") for name, value in config.items()
    }
    fields = ttk.Frame(frame)
    fields.pack(fill="x")
    fields.columnconfigure(1, weight=1)
    labels = [
        ("host", "SSH 서버", "my-vps 또는 user@example.com"),
        ("ssh_port", "SSH 포트", "비워 두면 SSH 설정을 따름"),
        ("port", "로컬 터널 포트", "18339"),
        ("remote_port", "원격 터널 포트", "18339"),
    ]
    entries = []
    for row, (name, label, hint) in enumerate(labels):
        ttk.Label(fields, text=label).grid(
            row=row * 2, column=0, sticky="w", padx=(0, 16), pady=(5, 0)
        )
        entry = ttk.Entry(fields, textvariable=variables[name], width=28 if name == "host" else 8)
        entry.grid(row=row * 2, column=1, sticky="w", pady=(5, 0))
        ttk.Label(fields, text=hint).grid(row=row * 2 + 1, column=1, sticky="w", pady=(2, 4))
        entries.append(entry)
    events = queue.Queue()
    message = tk.StringVar(value="")
    ttk.Label(frame, textvariable=message, wraplength=520).pack(anchor="w", fill="x", pady=(16, 10))
    actions = ttk.Frame(frame)
    actions.pack(fill="x")

    def install():
        try:
            value = validate_config({key: variable.get() for key, variable in variables.items()})
        except (ValueError, KeyError) as error:
            message.set(str(error))
            return
        button.configure(state="disabled")

        def work():
            try:
                if platform.system() == "Darwin" and sys.executable.startswith("/Volumes/"):
                    raise RuntimeError(
                        "앱을 먼저 “응용 프로그램” 폴더로 옮긴 뒤 그곳에서 실행하세요."
                    )
                owned_port = load_config()["port"] if control("status").get("running") else None
                check_local_port(value["port"], owned_port)
                install_remote(value, lambda text: events.put(("status", text)))
                startup(False)
                stop_background()
                save_config(value)
                events.put(("status", "백그라운드 서비스를 시작하는 중…"))
                startup(True)
                if platform.system() != "Darwin":
                    launch_background()
                for _ in range(100):
                    state = control("status")
                    if state.get("connected"):
                        break
                    if state.get("phase") == "error":
                        raise RuntimeError(state.get("error", "SSH 터널을 만들지 못했습니다."))
                    time.sleep(0.3)
                else:
                    raise RuntimeError(
                        "백그라운드 서비스가 연결되지 않았습니다. 로그와 SSH 설정을 확인하세요."
                    )
                shortcut = (
                    "⌘V"
                    if platform.system() == "Darwin"
                    else "Ctrl+V / Ctrl+Shift+V"
                    if platform.system() == "Windows"
                    else "Ctrl+Shift+V(X11) 또는 prefix 키 다음 v(Wayland)"
                )
                events.put(
                    (
                        "done",
                        f"설치했습니다. 이미지를 복사하고 원격 tmux에서 {shortcut} 키를 누르세요. Mac에서는 처음에 손쉬운 사용 권한을 허용해야 합니다.",
                    )
                )
            except (OSError, RuntimeError, ValueError) as error:
                events.put(("done", str(error)))

        threading.Thread(target=work, daemon=True).start()

    def permissions():
        if platform.system() == "Darwin":
            subprocess.Popen([str(macos_helper()), "--open-permissions"])
            message.set("시스템 권한 화면을 열었습니다. tmux Image Paste Keys를 허용하세요.")
        else:
            webbrowser.open("https://github.com/kimhongsu/tmux-image-paste/blob/korean/README.md")

    def stop():
        startup(False)
        stop_background()
        message.set(
            "백그라운드 서비스를 중지했습니다. 업로드한 이미지는 남아 있으며, 다시 설치하면 사용할 수 있습니다."
        )

    button = ttk.Button(actions, text="연결 및 설치", command=install)
    button.pack(side="left")
    ttk.Button(
        actions,
        text="권한 설정 열기" if platform.system() == "Darwin" else "사용 설명서",
        command=permissions,
    ).pack(side="left", padx=8)
    ttk.Button(actions, text="중지", command=stop).pack(side="right")
    ttk.Label(
        frame, text=f"v{VERSION} · 로그인하면 자동 실행 · 이미지는 AI에게 자동 전송되지 않음"
    ).pack(anchor="w", side="bottom", pady=(16, 0))

    def poll():
        while not events.empty():
            kind, text = events.get_nowait()
            message.set(text)
            if kind == "done":
                button.configure(state="normal")
        root.after(150, poll)

    poll()
    root.mainloop()
