"""Shared test setup.

Every operation on the phone's screen is forced to show the phone on the computer first (`mirror.require`). The tests
that are about something else must not start scrcpy or be refused for lack of a desktop, so `require` answers "up" for
them; `tests/test_phone_mirror.py` tests the real thing and keeps it.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# What reaches out of a test into the desktop, the phone or the settings of whoever runs it. Real screenshots out of these
# tests, with the display off, once hung the window server and took the whole computer down. None of them runs for real here:
# in their place stands a script that fails. Asking is all right (nothing answers); a test that does something is told so.
_HANDS_OFF = ("caffeinate", "defaults", "killall", "launchctl", "open", "pbcopy", "pkill", "say", "screencapture")
_NOBODY_THERE = ("adb", "osascript", "pbpaste", "scrcpy", "tailscale")
_stand_ins = None


def pytest_configure(config):
    global _stand_ins
    if sys.platform == "win32" or _stand_ins:
        return
    _stand_ins = Path(tempfile.mkdtemp(prefix="dp-hands-off-"))
    for name in _HANDS_OFF + _NOBODY_THERE:
        f = _stand_ins / name
        note = f'echo "{name} $*" >> "{_stand_ins}/calls"\n' if name in _HANDS_OFF else ""
        f.write_text(f"#!/bin/sh\n{note}exit 1\n")
        f.chmod(0o755)
    os.environ["PATH"] = f"{_stand_ins}{os.pathsep}{os.environ.get('PATH', '')}"


def pytest_unconfigure(config):
    if _stand_ins:
        shutil.rmtree(_stand_ins, ignore_errors=True)


@pytest.fixture(autouse=True)
def _hands_off_the_desktop():
    calls = _stand_ins / "calls" if _stand_ins else None
    before = len(calls.read_text().splitlines()) if calls and calls.is_file() else 0
    yield
    new = calls.read_text().splitlines()[before:] if calls and calls.is_file() else []
    if new:
        pytest.fail("this test ran a real program of the computer it is on: " + "; ".join(x[:160] for x in new[:4]))


@pytest.fixture(autouse=True)
def _mirror_is_up_unless_under_test(request, monkeypatch):
    if request.module.__name__.endswith("test_phone_mirror"):
        return
    from daily_pilot.phone import control, mirror

    monkeypatch.setattr(mirror, "require", lambda serial, **kw: {"status": "running", "serial": serial, "message": "test"})
    monkeypatch.setattr(control, "list_connected_devices", lambda: [])     # never ask the real adb which phones are online
