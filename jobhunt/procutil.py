"""Process helpers that behave the same on macOS, Linux and Windows."""

from __future__ import annotations

import os


def pid_alive(pid: int) -> bool:
    """True if a process with this pid is running.

    On POSIX this is the usual `os.kill(pid, 0)` probe. Never use that probe on Windows:
    there signal 0 is CTRL_C_EVENT, which interrupts every process in the console group,
    this one included. Windows asks the kernel for the process's exit code instead."""
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # exists but not ours (EPERM etc.): treat as alive
    return True


def _windows_pid_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        # Access denied means it exists but belongs to someone else.
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)
