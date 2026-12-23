"""Child processes that never outlive the engine."""

import os
import platform
import subprocess
import sys
import threading
import time

WINDOWS = os.name == "nt"
_job = None


class Cancelled(Exception):
    pass


def contain():
    """Put this process in a job object that kills every member when its last handle closes.

    Children join automatically, so nothing can start between spawn and assignment.
    """
    global _job
    if not WINDOWS or _job:
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64),
            ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD),
            ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t),
            ("peak_job_memory", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (
        not job
        or not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        or not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    _job = job  # Never closed here: the OS closes it when this process ends.


def _linux_preexec():
    import ctypes

    prctl = ctypes.CDLL(None, use_errno=True).prctl
    parent = os.getpid()

    def die_with_parent():
        prctl(1, 9)  # PR_SET_PDEATHSIG, SIGKILL
        if os.getppid() != parent:
            os._exit(1)

    return die_with_parent


def child_env(extra=None):
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and not WINDOWS:
        # PyInstaller's bundled libraries must not leak into the system's ssh.
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = env.pop(name + "_ORIG", None)
            env.pop(name, None)
            if original:
                env[name] = original
    env.update(extra or {})
    return env


def spawn(args, **kwargs):
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    kwargs.setdefault("env", child_env())
    if WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    elif platform.system() == "Linux":
        # The signal follows the spawning thread, so that thread must own the child.
        kwargs["preexec_fn"] = _linux_preexec()
    return subprocess.Popen(args, **kwargs)


def stop(process, timeout=5):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout)


def decode(data):
    """ssh mixes its own UTF-8 text with OS messages in the local code page."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("mbcs" if WINDOWS else "latin-1", errors="replace")


def run(args, data=b"", timeout=40, cancelled=lambda: False):
    """Return (exit code, stdout, stderr). Raises Cancelled or TimeoutError after killing it."""
    process = spawn(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + timeout
    while True:
        try:
            stdout, stderr = process.communicate(data, timeout=0.1)
            return process.returncode, decode(stdout), decode(stderr)
        except subprocess.TimeoutExpired:
            data = None
        if cancelled() or time.monotonic() > deadline:
            stop(process)
            if cancelled():
                raise Cancelled
            raise TimeoutError


def follow(stream, handle):
    """Pass each line of a child's output to handle until the stream closes."""

    def read():
        with stream:
            for line in stream:
                handle(decode(line).rstrip())

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    return thread
