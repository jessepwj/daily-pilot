"""Shared test setup.

Every operation on the phone's screen is forced to show the phone on the computer first (`mirror.require`). The tests
that are about something else must not start scrcpy or be refused for lack of a desktop, so `require` answers "up" for
them; `tests/test_phone_mirror.py` tests the real thing and keeps it.
"""

import pytest


@pytest.fixture(autouse=True)
def _mirror_is_up_unless_under_test(request, monkeypatch):
    if request.module.__name__.endswith("test_phone_mirror"):
        return
    from daily_pilot.phone import control, mirror

    monkeypatch.setattr(mirror, "require", lambda serial, **kw: {"status": "running", "serial": serial, "message": "test"})
    monkeypatch.setattr(control, "list_connected_devices", lambda: [])     # never ask the real adb which phones are online
