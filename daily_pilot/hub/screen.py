"""Whether this Mac's screen can be photographed right now, asked without taking a picture.

A screenshot taken while the display is off can hang the window server: its drawing never comes back from the graphics
driver, and two minutes later macOS restarts the whole computer. Somebody looking at the desktop from a phone is away from
it, so off is what the display usually is. Hence: the display is switched on first, one picture at a time, and never one
just to find out whether it would work.

Asked in a process of its own (this file, run directly): macOS answers the permission question once per process, and a hub
that runs for weeks would keep the first answer.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_WAKE_S = 5.0        # a monitor needs a second or two
_SETTLE_S = 1.2      # "on" is reported before the first frame is drawn
_SHOOT_S = 6.0
_KEEP_OFF_S = 300.0  # after a picture that never came
_one_at_a_time = threading.Lock()
_stuck_until = 0.0


def _ask() -> dict[str, Any]:
    import ctypes

    cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cg.CGMainDisplayID.restype = ctypes.c_uint32
    may = cg.CGRequestScreenCaptureAccess if sys.argv[1:] == ["ask"] else cg.CGPreflightScreenCaptureAccess
    may.restype = ctypes.c_bool
    for fn in (cg.CGDisplayIsAsleep, cg.CGDisplayIsActive):
        fn.argtypes, fn.restype = [ctypes.c_uint32], ctypes.c_uint32
    ids, n = (ctypes.c_uint32 * 16)(), ctypes.c_uint32(0)
    cg.CGGetOnlineDisplayList(16, ids, ctypes.byref(n))
    main = cg.CGMainDisplayID()
    on = [i for i in ids[: n.value] if cg.CGDisplayIsActive(i) and not cg.CGDisplayIsAsleep(i)]
    return {"allowed": bool(may()), "on": main in on, "displays": n.value}


def state(ask: bool = False) -> dict[str, Any]:
    """{"allowed", "on", "displays"}; empty when it cannot be told. ask: when it is not allowed, macOS asks the user."""
    try:
        p = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), *(["ask"] if ask else [])], capture_output=True, text=True, timeout=5)
        return json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def wake() -> bool:
    """Switch the display on, as moving the mouse would, and keep it from going off for a moment. True once it is on."""
    try:
        subprocess.Popen(["caffeinate", "-u", "-t", str(int(_WAKE_S + _SETTLE_S + 8))], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    if state().get("on"):
        return True
    end = time.monotonic() + _WAKE_S
    while time.monotonic() < end:
        time.sleep(0.4)
        if state().get("on"):
            time.sleep(_SETTLE_S)
            return bool(state().get("on"))
    return False


def _no(code: str, error: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "error": error}


def shoot(path: str) -> dict[str, Any] | None:
    """Put a picture of the main display into `path`. None when it is there, else why not. A dark display is switched on."""
    global _stuck_until
    stuck = _no("peek_stuck", "电脑的屏幕服务没有反应，先不截屏，过几分钟再试")
    if time.monotonic() < _stuck_until or not _one_at_a_time.acquire(timeout=_SHOOT_S + _WAKE_S):
        return stuck
    try:
        if not wake():
            return _no("display_off", "电脑的显示器关着，没能点亮，看不到桌面")
        now = state()
        if not now.get("on"):  # it went off just now, or nobody can tell
            return _no("display_off", "电脑的显示器刚好熄了，再点一次试试")
        if not now.get("allowed"):
            return _no("screen_permission_required", "电脑上还没给屏幕录制权限，已自动改用 OpenUU 单帧抓取")
        proc = subprocess.Popen(["screencapture", "-x", "-t", "jpg", path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            err = (proc.communicate(timeout=_SHOOT_S)[1] or "").strip()
        except subprocess.TimeoutExpired:
            # Asking again is what makes it worse. Not waited for either: a process stuck in the driver never goes away.
            _stuck_until = time.monotonic() + _KEEP_OFF_S
            proc.kill()
            return stuck
        if proc.returncode or not Path(path).is_file() or not Path(path).stat().st_size:
            return _no("screen_permission_required", err or "截屏失败，已自动改用 OpenUU 单帧抓取")
        return None
    finally:
        _one_at_a_time.release()


if __name__ == "__main__":
    print(json.dumps(_ask()))
