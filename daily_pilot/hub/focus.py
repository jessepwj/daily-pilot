"""Is someone using the computer right this second?

Most sends never need the screen: Antigravity and Codex take messages through their own local interfaces, and Claude
and Gemini accept typing into a window that is merely covered by others. What is left (a minimized Claude window, pasting
a picture, stopping a Codex turn that is not on screen) has to bring the app to the front for a moment and then puts
everything back. The one time not to do that is while somebody is typing: their keystrokes would land in the wrong
window. So wait for a short pause first; when it does not come, or the screen is locked, the message is kept in the
queue and sent later. Remote-desktop input counts: it arrives as ordinary mouse and keyboard events.
"""

from __future__ import annotations

import platform
import time

PAUSE_S = 3.0
MAX_WAIT_S = 6.0
ALONE_S = 20.0  # so long after the last key or move of the mouse, nobody minds a window that shows up for a moment

# "Nothing was sent, it can still be sent later": such a message stays in the queue and is never dropped.
HOLD_REASONS = {
    "user_active": "电脑正在有人操作，停手后自动发",
    "screen_locked": "电脑锁屏了，解锁后自动发",
    "draft_protected": "电脑上正有人在这个对话里打字，停手后自动发。点「立即发送」现在就发，打了一半的字会放回去",
    "window_covered": "这个软件在电脑上被别的窗口完全盖住了，电脑正有人在用，停手后自动发",
}
RETRY_S = {"user_active": 5.0, "screen_locked": 15.0, "draft_protected": 20.0, "window_covered": 15.0}


def wait_for_pause(max_wait_s: float = MAX_WAIT_S) -> str:
    """Return "" when the screen may be used briefly, otherwise the reason to hold the message."""
    if platform.system() != "Darwin":
        return ""
    from daily_pilot.hub import ax_bridge

    deadline = time.monotonic() + max_wait_s
    while True:
        p = ax_bridge.presence()
        if p.get("locked"):
            return "screen_locked"
        idle = float(p.get("idleSeconds") or 0.0) if p.get("ok") else PAUSE_S
        if idle >= PAUSE_S:
            return ""
        if time.monotonic() + (PAUSE_S - idle) > deadline:
            return "user_active"
        time.sleep(max(0.2, PAUSE_S - idle))
