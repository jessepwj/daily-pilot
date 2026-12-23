"""A picture of the desktop never risks the computer it is taken on (see daily_pilot/hub/screen.py)."""

import subprocess
import threading
import time

import pytest

from daily_pilot.hub import screen


class Mac:
    """A Mac with one display; `shots` counts what `screencapture` was really asked."""

    def __init__(self, monkeypatch, on=True, wakes=True, allowed=True, hangs=False):
        self.on, self.wakes, self.allowed, self.hangs, self.shots, self.killed, self.at_once, self.most = on, wakes, allowed, hangs, 0, 0, 0, 0
        monkeypatch.setattr(screen, "state", lambda: {"allowed": self.allowed, "on": self.on, "displays": 1})
        monkeypatch.setattr(screen.subprocess, "Popen", self.popen)
        monkeypatch.setattr(screen, "_stuck_until", 0.0)
        for k, v in {"_WAKE_S": 0.5, "_SETTLE_S": 0.01, "_SHOOT_S": 0.4}.items():
            monkeypatch.setattr(screen, k, v)

    def popen(self, cmd, **kw):
        mac = self
        if cmd[0] == "caffeinate":
            self.on = self.on or self.wakes
        else:
            assert self.on, "a screenshot of a dark display"
            self.shots += 1
            self.at_once += 1
            self.most = max(self.most, self.at_once)

        class P:
            returncode = 0

            def communicate(self, timeout=None):
                time.sleep(0.05)
                mac.at_once -= 1
                if mac.hangs:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                with open(cmd[-1], "wb") as f:
                    f.write(b"\xff\xd8jpeg")
                return None, ""

            def kill(self):
                mac.killed += 1

            def wait(self, *a, **k):
                raise AssertionError("a process stuck in the driver never goes away; waiting for it blocks this for good")

        return P()


def test_a_dark_display_is_switched_on_first(monkeypatch, tmp_path):
    mac = Mac(monkeypatch, on=False)
    assert screen.shoot(str(tmp_path / "a.jpg")) is None
    assert (mac.on, mac.shots) == (True, 1)


def test_no_picture_of_a_display_that_stays_dark(monkeypatch, tmp_path):
    mac = Mac(monkeypatch, on=False, wakes=False)
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "display_off"
    assert mac.shots == 0


def test_nothing_known_about_the_display_counts_as_dark(monkeypatch, tmp_path):
    mac = Mac(monkeypatch)
    monkeypatch.setattr(screen, "state", lambda: {})
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "display_off"
    assert mac.shots == 0


def test_a_picture_that_never_comes_is_not_asked_for_again(monkeypatch, tmp_path):
    mac = Mac(monkeypatch, hangs=True)
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "peek_stuck"
    assert (mac.shots, mac.killed) == (1, 1)
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "peek_stuck"
    assert mac.shots == 1


def test_one_picture_at_a_time(monkeypatch, tmp_path):
    mac = Mac(monkeypatch)
    ts = [threading.Thread(target=screen.shoot, args=(str(tmp_path / f"{i}.jpg"),)) for i in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert (mac.shots, mac.most) == (5, 1)


def test_without_the_permission_the_reason_is_told(monkeypatch, tmp_path):
    mac = Mac(monkeypatch, allowed=False)
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "screen_permission_required"
    assert mac.shots == 0


@pytest.mark.parametrize("allowed", [True, False])
def test_asking_whether_it_would_work_takes_no_picture(monkeypatch, allowed):
    """The hub used to try a screenshot to find out, whenever somebody asked for its status."""
    from daily_pilot.hub import server

    mac = Mac(monkeypatch, on=False, allowed=allowed)
    monkeypatch.setattr(server.platform, "system", lambda: "Darwin")
    hub = server.HubService(adapters={})
    assert hub._peek_available() is allowed
    assert (mac.shots, mac.on) == (0, False)


def test_windows_takes_it_through_its_own_helper(monkeypatch):
    from pathlib import Path

    from daily_pilot.hub import server

    asked = []

    def run(cmd, *args, timeout=0):
        asked.append((cmd, args[2:]))
        Path(args[1]).write_bytes(b"\xff\xd8win")
        return {"ok": True}

    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(server.ui_bridge, "run", run)
    data, meta = server.capture_peek_jpeg(1200, 60)
    assert (data, meta["ok"], asked) == (b"\xff\xd8win", True, [("ui-shot", ("--width", "1200", "--quality", "60"))])
    monkeypatch.setattr(server.ui_bridge, "run", lambda *a, **k: {"ok": False, "code": "screen_locked", "error": "电脑锁着屏，看不到桌面"})
    data, meta = server.capture_peek_jpeg()
    assert (data, meta["code"]) == (None, "screen_locked")


def test_no_picture_when_it_goes_dark_in_between(monkeypatch, tmp_path):
    mac = Mac(monkeypatch)
    looks = [{"allowed": True, "on": True}, {"allowed": True, "on": False}]
    monkeypatch.setattr(screen, "state", lambda: looks.pop(0) if len(looks) > 1 else looks[0])
    assert screen.shoot(str(tmp_path / "a.jpg"))["code"] == "display_off" and mac.shots == 0
