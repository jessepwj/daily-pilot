"""Quick reading of the phone's screen, several steps in one command, and which way to the phone is used."""

from __future__ import annotations

import gzip
import socket
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest


def done(out: Any = "", rc: int = 0) -> subprocess.CompletedProcess[Any]:
    return subprocess.CompletedProcess([], rc, stdout=out, stderr="")


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    return tmp_path


# ---- plfd: one server on the phone serves many commands ----

class Plfd:
    """The phone's side of the wire: a real socket that answers like pl.fastdev.Server."""

    def __init__(self) -> None:
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port, self.token, self.seen, self.refuse_first = self.srv.getsockname()[1], "", [], 0
        self.answers = {"ping": b"pong", "tap": b"ok 41", "idle": b"stable 230 44", "screenshot": b"\xff\xd8" + b"x" * 20000, "key": b"ERR:key"}
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    def _one(self, c: socket.socket) -> None:
        from daily_pilot.phone.fastdev import recv_frame, send_frame

        with c:
            try:
                token = recv_frame(c).decode()
                if self.refuse_first:                  # adb accepted the connection, but the server does not listen yet
                    self.refuse_first -= 1
                    return
                if token != self.token:
                    return
                send_frame(c, b"ok")
                while True:
                    cmd = recv_frame(c).decode()
                    self.seen.append(cmd)
                    if self.answers[cmd.split()[0]] is None:      # it did what it was told, then the line went dead
                        return
                    send_frame(c, self.answers[cmd.split()[0]])
            except (EOFError, OSError):
                return


@pytest.fixture()
def plfd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Plfd:
    import daily_pilot.phone.fastdev as fd

    phone, jar = Plfd(), tmp_path / "plfd.jar"
    jar.write_bytes(b"jar")
    phone.starts = 0

    def adb(args: list[str], serial: str | None = None, timeout: float = 20, binary: bool = False):
        if args[0] == "shell" and "pl.fastdev.Main" in args[1]:
            phone.starts += 1
            phone.token = args[1].split("--token=")[1].split()[0]
        if args[:2] == ["forward", "tcp:0"]:
            return done(f"{phone.port}\n")
        return done("ok\n")

    monkeypatch.setattr(fd, "find_adb", lambda: "/adb")
    monkeypatch.setattr(fd, "find_or_download_plfd", lambda: jar)
    monkeypatch.setattr(fd, "run_adb", adb)
    return phone


def test_a_started_channel_serves_the_next_command_too(plfd: Plfd, tmp_path: Path) -> None:
    from daily_pilot.phone.fastdev import Channel, _state_file, fast_screenshot

    plfd.refuse_first = 2
    with Channel("p:1") as ch:
        assert ch.call("ping") == b"pong"
        seq = ch.act("tap x=1 y=2")
        assert seq == 41 and ch.settle(seq) == "stable"
        assert ch.act("key nothing") is None and ch.call("ping") == b"pong"       # refused, still usable
    assert fast_screenshot("p:1", tmp_path / "a.jpg") and (tmp_path / "a.jpg").stat().st_size > 16000
    assert plfd.starts == 1 and "screenshot max=1 q=80 fmt=jpeg" in plfd.seen       # full size: taps use the picture's pixels
    f = _state_file("p:1")
    assert plfd.token in f.read_text(encoding="utf-8") and (f.stat().st_mode & 0o077 == 0 or __import__("os").name == "nt")


def test_a_channel_that_went_away_is_started_again(plfd: Plfd) -> None:
    from daily_pilot.phone.fastdev import Channel

    Channel("p:1").close()
    plfd.token = "gone"
    with Channel("p:1", start=False) as ch:
        assert ch.sock is None and ch.call("ping") is None and ch.settle(3) == ""
    with Channel("p:1") as ch:
        assert ch.call("ping") == b"pong"
    assert plfd.starts == 2


def test_a_tap_whose_answer_got_lost_is_not_called_undone(plfd: Plfd) -> None:
    from daily_pilot.phone.fastdev import Channel, LostReply

    plfd.answers["tap"] = None
    with Channel("p:1") as ch, pytest.raises(LostReply):
        ch.act("tap x=1 y=2")
    with Channel("p:1") as ch:                                    # reading may simply be asked again
        plfd.answers["screenshot"] = None
        assert ch.call("screenshot max=1") is None and plfd.seen.count("tap x=1 y=2") == 1


def test_a_channel_the_phone_closed_while_nobody_asked_is_opened_again(plfd: Plfd) -> None:
    from daily_pilot.phone.fastdev import Channel

    with Channel("p:1") as ch:
        ch.used -= 100
        ch.sock.close()
        assert ch.act("tap x=1 y=2") == 41 and plfd.seen.count("tap x=1 y=2") == 1


def test_a_black_picture_is_left_to_screencap(plfd: Plfd, tmp_path: Path) -> None:
    from daily_pilot.phone.fastdev import fast_screenshot

    plfd.answers["screenshot"] = b"\xff\xd8" + b"0" * 9000
    assert not fast_screenshot("p:1", tmp_path / "b.jpg") and not (tmp_path / "b.jpg").exists()


# ---- the view tree ----

TREE = """  mCurrentFocus=Window{a1 u0 com.demo/com.demo.Main}
  mWakefulness=Awake
TASK 1 id=2
  ACTIVITY com.demo/.Main a1 pid=9
    View Hierarchy:
      DecorView@1[Main]
      com.android.internal.policy.DecorView{aa V.E...... R....... 0,0-1000,2000}
        android.widget.LinearLayout{ab V.E...... ........ 0,0-1000,2000}
          android.widget.Button{ac VFED..C.. ........ 100,200-900,300 #7f01 app:id/btn_login}
          android.widget.ImageView{ad VFED..C.. ........ 20,40-120,140 #7f02 app:id/iv_search}
          android.widget.ImageView{ae VFED..C.. ........ 880,40-980,140 #7f03 app:id/kfy}
          android.widget.EditText{af VFED..CL. ........ 100,400-900,500 #7f04 app:id/input}
          android.widget.Button{b0 GFED..C.. ........ 100,600-900,700 #7f05 app:id/hidden}
"""


def row(text: str, x: int, y: int, w: int = 100, h: int = 30) -> dict[str, Any]:
    return {"text": text, "conf": 1.0, "x": x, "y": y, "w": w, "h": h, "cx": x + w // 2, "cy": y + h // 2}


def reads(monkeypatch: pytest.MonkeyPatch, text: str, zipped: bool = True) -> dict[str, Any]:
    from daily_pilot.phone import fastlook

    raw = text.encode()
    monkeypatch.setattr(fastlook, "run_adb", lambda *a, **k: done(gzip.compress(raw) if zipped else raw))
    return fastlook.read_view("p:1")


@pytest.mark.parametrize("zipped", [True, False])
def test_controls_take_the_words_inside_them(monkeypatch: pytest.MonkeyPatch, zipped: bool) -> None:
    from daily_pilot.phone.fastlook import elements

    v = reads(monkeypatch, TREE, zipped)
    assert v["ok"] and v["screen_on"] is True and (v["package"], v["width"], v["height"]) == ("com.demo", 1000, 2000)
    els = {e["id"]: e for e in elements(v, [row("登录", 450, 235), row("不相干", 100, 1500)])}
    assert (els["btn_login"]["label"], els["btn_login"]["cx"], els["btn_login"]["cy"]) == ("登录", 500, 250)
    assert els["iv_search"]["label"] == "search" and els["kfy"]["label"] == ""      # a shuffled id says nothing
    assert els["input"]["editable"] and "hidden" not in els


@pytest.mark.parametrize("text, why", [
    (TREE.replace("com.demo/com.demo.Main}", "PopupWindow:9f}"), "弹窗"),
    (TREE.replace("ACTIVITY com.demo/", "ACTIVITY com.other/"), "不是最前面"),
    (TREE.split("TASK")[0], "读不出"),
    ("", "弹窗"),
])
def test_what_it_cannot_see_it_says(monkeypatch: pytest.MonkeyPatch, text: str, why: str) -> None:
    v = reads(monkeypatch, text)
    assert v["ok"] is False and why in v["why"] and v["boxes"] == []


@pytest.fixture()
def phone(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """`control` over a phone made of plain values: what its screen shows, and what was done to it."""
    from daily_pilot.phone import control, fastlook, mirror, steps

    w: dict[str, Any] = {"rows": [row("登录", 450, 235)], "slow": [], "dumps": 0, "did": [], "tree": TREE, "on": True}
    monkeypatch.setattr(control, "resolve_for_screen", lambda serial=None: {"ok": True, "serial": "p:1"})
    monkeypatch.setattr(control, "take_screenshot", lambda **k: {"ok": True, "path": "/s.jpg"})
    monkeypatch.setattr(control, "run_ocr", lambda p: {"rows": list(w["rows"]), "engine": "test"})
    monkeypatch.setattr(control, "dump_ui_tree", lambda s: w.update(dumps=w["dumps"] + 1) or list(w["slow"]))
    monkeypatch.setattr(control, "is_screen_interactive", lambda s: w["on"])
    monkeypatch.setattr(control, "screen_size", lambda s: (1080, 2400))
    monkeypatch.setattr(fastlook, "run_adb", lambda *a, **k: done(w["tree"].encode()))
    monkeypatch.setattr(mirror, "last_result", lambda: None)

    class NoChannel:
        def __init__(self, serial: str) -> None: ...
        def act(self, cmd: str, takes_ms: int = 0) -> None: return w["channel"](cmd) if "channel" in w else None
        def settle(self, seq: int) -> str: return ""
        def close(self) -> None: ...

    monkeypatch.setattr(steps, "Channel", NoChannel)
    monkeypatch.setattr(steps.time, "sleep", lambda s: w["on_sleep"]() if "on_sleep" in w else None)
    for name in ("tap_xy", "swipe", "press_key", "input_text", "open_app", "long_press"):
        monkeypatch.setattr(control, name, lambda *a, _n=name, **k: w["did"].append((_n, *a)) or {"ok": True})
    return w


def test_look_is_quick_when_the_words_can_be_read(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.control import look_screen

    v = look_screen()
    assert v["tree_source"] == "view" and phone["dumps"] == 0 and v["screen_on"] and "登录" in [e["label"] for e in v["elements"]]
    phone["slow"] = [{"label": "返回", "text": "", "desc": "返回", "clickable": True, "cx": 1, "cy": 1, "bounds": [0, 0, 2, 2]}]
    assert look_screen(full=True)["elements"][0]["label"] == "返回" and phone["dumps"] == 1
    phone["rows"] = []                                        # no OCR on this computer, or a page without words
    assert look_screen()["tree_source"] == "uiautomator" and phone["dumps"] == 2


def test_the_exact_words_win(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.control import find_on_screen, tap_text

    rows = [row("发送给朋友", 0, 0), row("发送", 0, 100), row("已发送", 0, 200)]
    assert find_on_screen({"ocr_rows": rows}, "发送")["matched"] == "发送"
    assert find_on_screen({"ocr_rows": rows}, "朋友")["matched"] == "发送给朋友" and find_on_screen({"ocr_rows": rows}, " ") is None
    phone["slow"] = [{"label": "更多功能", "cx": 7, "cy": 8}]
    assert tap_text("更多功能")["ok"] and phone["did"] == [("tap_xy", 7, 8)]       # only the slow tree knows an icon's name
    assert tap_text("没有的字")["ok"] is False


# ---- several steps ----

def test_steps_run_in_order_and_stop_at_the_first_that_fails(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.steps import do_steps

    res = do_steps([{"open": "设置"}, {"tap": "登录"}, {"type": "你好"}, {"swipe": [1, 2, 3, 4]}, {"key": "back"}, {"click": "没有", "timeout": 0}, {"click": [5, 6]}])
    assert [d[0] for d in phone["did"]] == ["open_app", "tap_xy", "input_text", "swipe", "press_key"] and phone["did"][1][1:] == (500, 250)
    assert (res["ok"], res["done"], res["of"], res["failed"]["step"]) == (False, 5, 7, 6) and "没有" in res["error"]
    assert res["screen"]["ocr_rows"][0]["text"] == "登录"


def test_every_step_of_a_long_list_keeps_the_mirror_window_up(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A tap at a point and a pause go past everything that asks for the window: after a minute of them it closed, and
    the rest was done unseen, with nothing in the answer about it."""
    from daily_pilot.phone import mirror
    from daily_pilot.phone.steps import do_steps

    phone["channel"] = lambda cmd: phone["did"].append(cmd.split()[0]) or 7
    monkeypatch.setattr(mirror, "require", lambda serial, **k: phone["did"].append(serial))
    assert do_steps([{"click": [1, 2]}, {"sleep": 30}, {"swipe": "up"}, {"key": "back"}])["ok"]
    assert phone["did"] == ["p:1", "tap", "p:1", "p:1", "swipe", "p:1", "key"]


def test_waiting_for_words_to_come_and_go(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.steps import do_steps

    phone["on_sleep"] = lambda: phone.update(rows=[row("已连接", 0, 0)])
    res = do_steps([{"wait": "已连接"}, {"gone": "登录"}])
    assert res["ok"] and res["done"] == 2 and phone["dumps"] == 0
    assert do_steps([{"gone": "已连接", "timeout": 0}])["ok"] is False


@pytest.mark.parametrize("bad", [[], "x", [{"click": ""}], [{"click": [1]}], [{"swipe": "sideways"}], [{"fly": 1}], [{"click": "a", "type": "b"}],
                                 [{"sleep": 99}], [{"open": "设置"}, {"key": 3}], [{"open": "x"}, {"hold": [1, 2], "ms": "1s"}], [{"wait": "a", "timeout": "8s"}], [{"sleep": 0}] * 31])
def test_a_list_with_a_mistake_does_nothing_at_all(phone: dict[str, Any], bad: Any) -> None:
    from daily_pilot.phone.steps import do_steps

    assert do_steps(bad)["code"] == "ERR_BAD_STEPS" and phone["did"] == []


def test_a_step_that_may_have_happened_is_never_done_a_second_way(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.fastdev import LostReply
    from daily_pilot.phone.steps import do_steps

    def lost(cmd: str) -> None:
        raise LostReply("timed out")

    phone["channel"] = lost
    res = do_steps([{"open": "微信"}, {"click": "登录"}, {"key": "enter"}])
    assert phone["did"] == [("open_app", "微信")] and (res["done"], res["failed"]["unknown"]) == (1, True) and "不要直接重做" in res["error"]


def test_an_adb_that_hangs_still_says_how_far_it_got(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import control
    from daily_pilot.phone.steps import do_steps

    def hang(*a: Any, **k: Any) -> None:
        raise subprocess.TimeoutExpired("adb", 10)

    monkeypatch.setattr(control, "tap_xy", hang)
    res = do_steps([{"open": "微信"}, {"click": "登录"}, {"key": "enter"}])
    assert (res["ok"], res["done"], res["failed"]["step"], res["failed"]["unknown"]) == (False, 1, 2, True)


def test_a_mirror_that_breaks_midway_still_says_how_far_it_got(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import control, mirror
    from daily_pilot.phone.steps import do_steps

    def refuse(*a: Any, **k: Any) -> None:
        raise mirror.MirrorRequired({"status": "blocked", "reason": "窗口被关了"})

    monkeypatch.setattr(control, "tap_xy", refuse)
    res = do_steps([{"open": "微信"}, {"click": "登录"}])
    assert (res["ok"], res["done"], res["failed"]["mirror"]["status"]) == (False, 1, "blocked") and "没做" in res["error"]
    with pytest.raises(mirror.MirrorRequired):
        do_steps([{"click": "登录"}])


def test_a_screen_that_cannot_be_read_is_not_an_empty_one(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.steps import do_steps

    phone.update(rows=[], tree="")
    res = do_steps([{"gone": "登录", "timeout": 0}, {"click": [1, 2]}])
    assert res["done"] == 0 and "没法确认" in res["error"] and phone["did"] == []


@pytest.mark.parametrize("ime, paired, how", [
    ("com.xiaomi.inputmethod/.Ime", True, "error"), ("com.android.adbkeyboard/.AdbIME", True, "adb_broadcast"),
    ("com.android.adbkeyboard/.AdbIME", False, "adb_broadcast"), ("com.xiaomi.inputmethod/.Ime", False, "error")])
def test_chinese_is_typed_or_said_not_to_be(monkeypatch: pytest.MonkeyPatch, ime: str, paired: bool, how: str) -> None:
    from daily_pilot.phone import adb, bridge, control

    ran: list[str] = []
    asked: list[str] = []
    monkeypatch.setattr(control, "resolve_for_screen", lambda serial=None: {"ok": True, "serial": "p:1"})
    monkeypatch.setattr(control, "run_adb", lambda a, **k: ran.append(a[1]) or done(ime))
    monkeypatch.setattr(adb, "is_registered_phone", lambda s: paired)
    monkeypatch.setattr(bridge, "bridge_type", lambda t: asked.append(t) or {"ok": False, "error": "没有输入框"})
    res = control.input_text("你好")
    assert (res["ok"], res.get("method")) == ((True, how) if how == "adb_broadcast" else (False, None))
    assert asked == (["你好"] if paired else []) and any("broadcast" in r for r in ran) == res["ok"]


def test_steps_do_not_start_on_a_dark_screen(phone: dict[str, Any]) -> None:
    from daily_pilot.phone.steps import do_steps

    phone["on"] = False
    assert do_steps([{"click": [1, 2]}])["code"] == "ERR_SCREEN_OFF" and phone["did"] == []


def test_the_screen_is_measured_the_way_it_is_held(monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import control

    monkeypatch.setattr(control, "run_adb", lambda *a, **k: done("Physical size: 1220x2712\nOverride size: 1080x2400\norientation=1\n"))
    assert control.screen_size("p:1") == (2400, 1080)
    monkeypatch.setattr(control, "run_adb", lambda *a, **k: done("Physical size: 1220x2712\norientation=0\n"))
    assert control.screen_size("p:1") == (1220, 2712)


# ---- which way to the phone ----

FAR, NEAR = "100.74.1.2:5555", "192.168.1.8:5555"


@pytest.fixture()
def ways(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from daily_pilot.config import save_devices
    import daily_pilot.phone.adb as adb

    w: dict[str, Any] = {"online": [FAR], "hw": {FAR: "ME", NEAR: "ME"}, "open": {NEAR}, "wifi": "192.168.1.8", "ran": []}

    def run(args: list[str], serial: str | None = None, timeout: float = 20, binary: bool = False):
        w["ran"].append(args[0])
        if args[:3] == ["shell", "getprop", "ro.serialno"]:
            return done(w["hw"].get(serial, "") + "\n")
        if "wlan0" in args:
            return done(f"    inet {w['wifi']}/24 brd x scope global wlan0\n" if w["wifi"] else "")
        return done("connected")

    monkeypatch.setattr(adb, "run_adb", run)
    monkeypatch.setattr(adb, "_port_open", lambda s, timeout=0.5: s in w["open"])
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [{"serial": s, "state": "device"} for s in w["online"]])
    adb._HW_SERIALS.clear()
    save_devices({"default": "main", "devices": {"main": {"hw_serial": "ME", "tailscale_ip": "100.74.1.2", "lan_ip": ""}}})
    w["adb"] = adb
    return w


def test_the_local_network_goes_before_the_tailnet(ways: dict[str, Any]) -> None:
    adb = ways["adb"]
    ways["online"] = [FAR, NEAR]
    assert adb.connected_registered_serial() == NEAR
    ways["open"] = set()                                      # just left home: adb still lists the old address
    assert adb.connected_registered_serial() == FAR


def test_a_phone_seen_far_away_is_reached_over_wifi_when_it_is_near(ways: dict[str, Any]) -> None:
    adb = ways["adb"]
    assert adb.prefer_lan(FAR) == NEAR and adb.prefer_lan(NEAR) == NEAR and adb.prefer_lan("USB1") == "USB1"


def test_another_phone_at_that_address_is_not_taken_for_this_one(ways: dict[str, Any]) -> None:
    adb = ways["adb"]
    ways["hw"][NEAR] = "SOMEBODY"
    assert adb.prefer_lan(FAR) == FAR and "disconnect" in ways["ran"]
    ways["ran"].clear()
    assert adb.prefer_lan(FAR) == FAR and ways["ran"] == []       # and it does not ask again for a while


def test_another_phones_address_is_not_written_down_as_ours(ways: dict[str, Any]) -> None:
    from daily_pilot.config import load_devices

    other, near = "100.90.9.9:5555", "192.168.1.8:5555"
    ways["hw"].update({other: "OTHER", near: "OTHER"})
    assert ways["adb"].prefer_lan(other) == near and load_devices()["devices"]["main"]["lan_ip"] == ""
    assert not ways["adb"].is_registered_phone(other) and ways["adb"].is_registered_phone(FAR)


def test_the_words_in_a_picture_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With what this very system has for it, on a blank picture. On Windows a row with both "w" and "W" kept the whole script
    from being read: names are the same in capitals there."""
    import platform
    import re
    import shutil
    import struct

    from daily_pilot.phone import ocr

    row = re.search(r"\[ordered\]@\{(.*?)\n\s*\}", (ocr.HERE / "ocr_win.ps1").read_text(encoding="utf-8"), re.S)
    names = [n.lower() for n in re.findall(r"(\w+) = ", row[1])] if row else []
    assert len(names) == 10 and len(set(names)) == len(names)
    blank = tmp_path / "blank.bmp"
    blank.write_bytes(b"BM" + struct.pack("<IHHIIiiHHIIiiII", 54 + 3 * 200 * 100, 0, 0, 54, 40, 200, 100, 1, 24, 0, 0, 0, 0, 0, 0) + b"\xff" * 3 * 200 * 100)
    here = platform.system()
    if here == "Windows" or here == "Darwin" and shutil.which("swiftc"):
        got = ocr.run_ocr(blank)
        assert got["ok"] and got["rows"] == [] or "NO_OCR_LANGUAGE_PACK" in got["error"], got
    if here == "Darwin" and shutil.which("swiftc"):              # the system gets ready for a program by its name: that may not change
        assert [p.name for p in (tmp_path / "dp" / "cache" / "ocr").glob("*/*")] == ["dp-ocr"]

    def late(*a: Any, **k: Any) -> Any:
        raise subprocess.TimeoutExpired("reader", 60)

    for system, reader in (("Windows", "_ocr_windows"), ("Darwin", "_ocr_macos")):
        monkeypatch.setattr(platform, "system", lambda system=system: system)
        monkeypatch.setattr(ocr, reader, late)
        got = ocr.run_ocr(blank)
        assert not got["ok"] and got["rows"] == [] and "再试一次" in got["error"]
