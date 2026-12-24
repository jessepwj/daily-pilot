"""Programs starting programs on Windows, where that opens black windows and a process id says little."""

from __future__ import annotations

import re
import subprocess
import sys

NO_WINDOW = 0x08000000
DETACHED = 0x00000008
NEW_GROUP = 0x00000200
_HAS_ITS_OWN = 0x00000010 | DETACHED | NO_WINDOW


def quoted(text: object) -> str:
    """One piece of text in a line for PowerShell, whatever is in it: C:\\Users\\O'Neil, "50% off", $5."""
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", str(text)) + "'"  # the curly ones end it as well


def quiet_children() -> None:
    """Something that runs without a console (a scheduled task, a service) would open one for every adb or ffmpeg it
    calls. In a terminal nothing changes."""
    if sys.platform != "win32" or getattr(subprocess.Popen, "_quiet", False):
        return
    import ctypes

    if ctypes.windll.kernel32.GetConsoleWindow():
        return
    start = subprocess.Popen.__init__

    def init(self, *args, **kw):  # noqa: ANN001, ANN002, ANN003
        flags = kw.get("creationflags", 0)
        if not flags & _HAS_ITS_OWN:
            kw["creationflags"] = flags | NO_WINDOW
        start(self, *args, **kw)

    subprocess.Popen.__init__ = init  # type: ignore[method-assign]
    subprocess.Popen._quiet = True  # type: ignore[attr-defined]


def program_of(pid: int) -> str:
    """The program behind a process id, "" when nothing runs under it. (os.kill(pid, 0) does not ask on Windows: it
    presses Ctrl+C.)"""
    import ctypes

    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    h = ctypes.c_void_p(h)
    try:
        code, size = ctypes.c_ulong(), ctypes.c_ulong(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return ""
        return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else "?"
    finally:
        k32.CloseHandle(h)
