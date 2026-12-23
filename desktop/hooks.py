import ctypes
import platform
import urllib.request

from desktop.core import load_config, macos_helper


def clipboard_has_image():
    try:
        import json

        from desktop.core import base_dir

        token = (base_dir() / "state/home/.cache/cc-clip/session.token").read_text().splitlines()[0]
        request = urllib.request.Request(
            f"http://127.0.0.1:{load_config()['port']}/clipboard/type",
            headers={"Authorization": "Bearer " + token, "User-Agent": "cc-clip/tmux-image-paste"},
        )
        with urllib.request.urlopen(request, timeout=0.8) as response:
            return json.load(response).get("type") == "image"
    except (OSError, ValueError):
        return False


def windows_keys(smoke=False):
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    longptr = ctypes.c_ssize_t
    callback_type = ctypes.WINFUNCTYPE(longptr, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class KeyEvent(ctypes.Structure):
        _fields_ = [
            ("vk", wintypes.DWORD),
            ("scan", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("extra", ctypes.c_size_t),
        ]

    class KeyboardInput(ctypes.Structure):
        _fields_ = [
            ("vk", wintypes.WORD),
            ("scan", wintypes.WORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("extra", ctypes.c_size_t),
        ]

    class InputUnion(ctypes.Union):
        _fields_ = [("keyboard", KeyboardInput), ("padding", ctypes.c_byte * 32)]

    class Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("value", InputUnion)]

    user32.CallNextHookEx.restype = longptr
    user32.CallNextHookEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int,
        callback_type,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    ]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
    terminals = {
        "windowsterminal.exe",
        "openconsole.exe",
        "conhost.exe",
        "warp.exe",
        "wezterm-gui.exe",
        "alacritty.exe",
        "mintty.exe",
        "tabby.exe",
        "hyper.exe",
    }

    def is_terminal():
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return False
        try:
            name = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(name))
            return (
                bool(kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)))
                and name.value.replace("\\", "/").split("/")[-1].lower() in terminals
            )
        finally:
            kernel32.CloseHandle(handle)

    swallowed = False

    def callback(code, message, pointer):
        nonlocal swallowed
        if code >= 0:
            event = ctypes.cast(pointer, ctypes.POINTER(KeyEvent)).contents
            if event.vk == 0x56 and not event.flags & 0x10:
                if message in (0x101, 0x105) and swallowed:
                    swallowed = False
                    return 1
                if message in (0x100, 0x104) and user32.GetAsyncKeyState(0x11) & 0x8000:
                    image = any(user32.IsClipboardFormatAvailable(fmt) for fmt in (2, 8, 17))
                    if image and is_terminal():
                        swallowed = True
                        modifiers = [
                            vk for vk in (0x11, 0x10) if user32.GetAsyncKeyState(vk) & 0x8000
                        ]
                        keys = (
                            [(vk, 2) for vk in modifiers]
                            + [(0x7B, 0), (0x7B, 2)]
                            + [(vk, 0) for vk in reversed(modifiers)]
                        )
                        inputs = (Input * len(keys))()
                        for item, (vk, flags) in zip(inputs, keys):
                            item.type = 1
                            item.value.keyboard = KeyboardInput(vk, 0, flags, 0, 0)
                        if user32.SendInput(len(inputs), inputs, ctypes.sizeof(Input)) != len(
                            inputs
                        ):
                            swallowed = False
                            return user32.CallNextHookEx(None, code, message, pointer)
                        return 1
        return user32.CallNextHookEx(None, code, message, pointer)

    function = callback_type(callback)
    hook = user32.SetWindowsHookExW(13, function, None, 0)
    if not hook:
        raise OSError("Windows 단축키 감지를 시작하지 못했습니다.")
    message = wintypes.MSG()
    if smoke:
        user32.SetTimer(None, 0, 300, None)
    try:
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if smoke and message.message == 0x113:
                break
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
    finally:
        user32.UnhookWindowsHookEx(hook)


def linux_keys():
    import os

    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        print(
            "Wayland: tmux prefix 키 다음 v를 누르거나 F12를 눌러 이미지를 붙여넣으세요.",
            flush=True,
        )
        return
    from Xlib import XK, X, display
    from Xlib.ext import xtest

    connection = display.Display()
    root = connection.screen().root
    v_key = connection.keysym_to_keycode(XK.string_to_keysym("v"))
    modifiers = X.ControlMask | X.ShiftMask
    for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
        root.grab_key(v_key, modifiers | extra, True, X.GrabModeAsync, X.GrabModeSync)
    connection.sync()
    print("X11 keyboard hook ready", flush=True)
    terminals = (
        "terminal",
        "kitty",
        "alacritty",
        "wezterm",
        "warp",
        "konsole",
        "xterm",
        "tilix",
        "ghostty",
    )
    while True:
        event = connection.next_event()
        if event.type != X.KeyPress:
            continue
        focused = connection.get_input_focus().focus
        name = ""
        for _ in range(12):
            if not hasattr(focused, "get_wm_class"):
                break
            name = " ".join(focused.get_wm_class() or ()).lower()
            if name or focused.id == root.id:
                break
            focused = focused.query_tree().parent
        image = clipboard_has_image()
        if not any(term in name for term in terminals) or not image:
            connection.allow_events(X.ReplayKeyboard, X.CurrentTime)
            connection.flush()
            continue
        connection.allow_events(X.AsyncKeyboard, X.CurrentTime)
        connection.ungrab_keyboard(X.CurrentTime)
        state = connection.query_keymap()
        candidates = [
            connection.keysym_to_keycode(XK.string_to_keysym(key))
            for key in ("Control_L", "Control_R", "Shift_L", "Shift_R")
        ]
        keys = [key for key in candidates if state[key // 8] & (1 << (key % 8))]
        for key in keys:
            xtest.fake_input(connection, X.KeyRelease, key)
        f12 = connection.keysym_to_keycode(XK.string_to_keysym("F12"))
        xtest.fake_input(connection, X.KeyPress, f12)
        xtest.fake_input(connection, X.KeyRelease, f12)
        for key in reversed(keys):
            xtest.fake_input(connection, X.KeyPress, key)
        connection.flush()


def main():
    system = platform.system()
    if system == "Darwin":
        import os

        executable = str(macos_helper())
        os.execv(executable, [executable])
    if system == "Windows":
        windows_keys()
    else:
        linux_keys()
