"""What only happens on Windows, checked anywhere: the startup list, the keeper that restarts the Hub, windows that must
not flash, the small helper program, the certificate made without openssl."""

from __future__ import annotations

import contextlib
import json
import os
import re
import ssl
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from daily_pilot import scheduler, winproc
from daily_pilot.hub import claude_log, daemon, selfcert, server, ui_bridge


@pytest.fixture
def windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The registry's startup list as a dict; everything the Hub's service code asks Windows for."""
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    entries: dict[str, str] = {}

    class Key:
        def __enter__(self): return self
        def __exit__(self, *a): return None

    def gone(_key, name):
        if name not in entries:
            raise FileNotFoundError(name)
        return entries[name]

    reg = types.SimpleNamespace(HKEY_CURRENT_USER=1, KEY_READ=1, KEY_WRITE=2, REG_SZ=1, CreateKeyEx=lambda *a: Key(),
                                SetValueEx=lambda _k, name, _r, _t, v: entries.__setitem__(name, v),
                                DeleteValue=lambda k, name: (gone(k, name), entries.pop(name)),
                                QueryValueEx=lambda k, name: (gone(k, name), 1))
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setattr(daemon, "_WINDOWS", True)
    monkeypatch.setattr(daemon.platform, "system", lambda: "Windows")
    monkeypatch.setattr(daemon, "firewall_open", lambda port=None: False)
    monkeypatch.setattr(daemon.time, "sleep", lambda s: None)
    return entries


# ---- the Hub at login

def test_the_hub_goes_into_the_startup_list_and_out_again(windows, monkeypatch):
    up = {"on": False}
    began: list[list[str]] = []
    monkeypatch.setattr(daemon, "_port_open", lambda port: up["on"])
    monkeypatch.setattr(daemon, "_local_ping", lambda port: {"ok": True})
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda cmd, **k: (began.append(cmd), up.update(on=True)))
    got = daemon.start_hub()
    assert got["ok"] and got["autostart"] and "open-firewall" in got["next"]
    assert len(began) == 1 and "hub.pyw" in windows["DailyPilotHub"]
    keeper = Path(began[0][-1])
    compile(keeper.read_text(encoding="utf-8"), "hub.pyw", "exec")

    up["on"] = False
    stopped = daemon.stop_hub()
    assert stopped["ok"] and stopped["autostart"] and "uninstall-service" in stopped["note"] and windows
    gone = daemon.stop_hub(for_good=True)
    assert gone["ok"] and not gone["autostart"] and "note" not in gone and not windows and not keeper.exists()


def test_a_trial_with_a_home_of_its_own_does_not_take_the_place_of_the_hub(windows, tmp_path, monkeypatch):
    up = {"on": False}
    monkeypatch.setattr(daemon, "_port_open", lambda port: up["on"])
    monkeypatch.setattr(daemon, "_local_ping", lambda port: {"ok": True})
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda cmd, **k: up.update(on=True))
    assert daemon.start_hub()["ok"]
    before = dict(windows)
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "a trial"))
    got = daemon.install_service()
    assert got["code"] == "other_home" and str(tmp_path / "home") in got["error"] and windows == before
    daemon.stop_hub(for_good=True)
    assert daemon.install_service()["ok"] and "a trial" in windows["DailyPilotHub"]


def test_a_hub_that_ends_is_started_again(windows, monkeypatch):
    runs: list[list[str]] = []

    def run(cmd, **kw):
        runs.append(cmd)
        if len(runs) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(daemon, "_port_open", lambda port: False)
    monkeypatch.setattr(daemon.subprocess, "run", run)
    with pytest.raises(KeyboardInterrupt):
        daemon.keep_running(18766)
    assert len(runs) == 3 and runs[0][-5:] == ["pc", "hub", "serve", "--port", "18766"]
    runs.clear()
    monkeypatch.setattr(daemon, "_port_open", lambda port: True)  # there is one already
    daemon.keep_running(18766)
    assert not runs


def test_an_update_ends_the_old_hub_but_only_where_something_starts_the_new_one(tmp_path, monkeypatch):
    f = tmp_path / "VERSION"
    f.write_text("99.0.0", encoding="utf-8")
    monkeypatch.setattr(server, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setenv("DAILY_PILOT_HUB_KEPT", "1")
    assert not server.HubService._updated()  # the rest of the files may still be on their way
    os.utime(f, (time.time() - 90, time.time() - 90))
    assert server.HubService._updated()
    monkeypatch.delenv("DAILY_PILOT_HUB_KEPT")
    assert not server.HubService._updated()


# ---- no black windows

def test_programs_started_without_a_console_get_none(monkeypatch):
    seen: list[int] = []

    class Popen:
        def __init__(self, cmd, **kw):
            seen.append(kw.get("creationflags", 0))

    console = {"window": 0}
    monkeypatch.setattr(winproc.sys, "platform", "win32")
    monkeypatch.setattr(winproc.subprocess, "Popen", Popen)
    monkeypatch.setitem(sys.modules, "ctypes", types.SimpleNamespace(windll=types.SimpleNamespace(kernel32=types.SimpleNamespace(GetConsoleWindow=lambda: console["window"]))))
    console["window"] = 7
    winproc.quiet_children()  # in a terminal: as always
    winproc.subprocess.Popen("adb")
    console["window"] = 0
    winproc.quiet_children()
    winproc.quiet_children()
    winproc.subprocess.Popen("adb")
    winproc.subprocess.Popen("adb", creationflags=winproc.NEW_GROUP)
    winproc.subprocess.Popen("adb", creationflags=winproc.DETACHED)
    assert seen == [0, winproc.NO_WINDOW, winproc.NO_WINDOW | winproc.NEW_GROUP, winproc.DETACHED]


# ---- the collector's task

def test_the_collector_runs_on_battery_too(monkeypatch):
    ran: list[list[str]] = []

    def run(cmd, **kw):
        ran.append(cmd)
        if cmd[0] == "powershell":
            raise subprocess.TimeoutExpired(cmd, 1)  # no reason to say that it is not installed
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(scheduler.subprocess, "run", run)
    assert scheduler._install_windows(30)["ok"]
    assert [c[0] for c in ran] == ["schtasks", "powershell"]
    assert "DisallowStartIfOnBatteries = $false" in ran[1][-1] and "StopIfGoingOnBatteries = $false" in ran[1][-1]


# ---- where the Claude app keeps its conversations

def test_the_claude_app_from_the_store_keeps_them_elsewhere(tmp_path, monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    store = tmp_path / "AppData" / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc"
    store.mkdir(parents=True)
    dirs = claude_log.app_dirs(tmp_path, True)
    assert tmp_path / "AppData" / "Roaming" / "Claude" in dirs and store / "LocalCache" / "Roaming" / "Claude" in dirs


# ---- the helper program that looks at windows

@pytest.fixture
def helper(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("needs a script that can be run")
    exe = tmp_path / "helper"
    exe.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n" + '''
if sys.argv[1] != "serve":
    print(json.dumps({"ok": True, "how": "alone", "args": sys.argv[1:]})); sys.exit()
for line in sys.stdin:
    a = json.loads(line)
    if a[0] == "die": os._exit(3)
    if a[0] == "hang": time.sleep(60)
    print(json.dumps({"ok": True, "how": "serving", "pid": os.getpid(), "args": a}), flush=True)
''', encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setattr(ui_bridge.platform, "system", lambda: "Windows")
    monkeypatch.setattr(ui_bridge, "_windows_binary", lambda: exe)
    monkeypatch.setattr(ui_bridge, "_HELPERS", {})
    monkeypatch.setattr(ui_bridge, "_dismiss_idle", lambda: None)
    monkeypatch.setattr(ui_bridge, "_NO_WINDOW", 0)
    yield exe
    for h in ui_bridge._HELPERS.values():
        h.proc.kill()
        h.close()


@pytest.mark.skipif(sys.platform != "win32", reason="takes the C# compiler that is part of Windows")
def test_the_helper_is_built_from_its_source_and_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_bridge, "home_dir", lambda: tmp_path)
    monkeypatch.setattr(ui_bridge, "_HELPERS", {})
    got = ui_bridge.run("ui-tree", "--bundle", "no-such-program")
    for h in ui_bridge._HELPERS.values():
        h.proc.kill()
        h.close()
    assert got.get("code") == "app_not_running", got


def test_a_key_right_after_ours_is_nobody_at_the_computer():
    """An input method presses one when a text box is used for the first time. Somebody who is there goes on."""
    p = ui_bridge._Person()
    p.ours = 100.0
    p.saw(101.2)
    assert p.seen < 0
    p.saw(101.8)
    assert p.seen == 101.8


@pytest.mark.parametrize("took", [0.4, 1.4, 1.6, 2.0, 2.5, 2.8, 3.5, 9.0])
def test_the_screen_is_never_taken_from_somebody_who_goes_on_typing(monkeypatch, took):
    """What is tried from behind first may take seconds, and keys pressed meanwhile are taken for ours."""
    now = [1000.0]
    monkeypatch.setattr(ui_bridge.platform, "system", lambda: "Windows")
    monkeypatch.setattr(ui_bridge, "time", types.SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    monkeypatch.setattr(ui_bridge, "_PERSON", ui_bridge._Person())
    idle = [0.1]

    def helper(cmd, *args, timeout):
        now[0] += took if cmd == "ui-act" else 0.01
        return {"ok": True, "idleBefore": idle[0]} if cmd == "ui-act" else {"ok": True, "idleSeconds": idle[0], "locked": False}

    monkeypatch.setattr(ui_bridge, "_run_on_windows", helper)
    ui_bridge.run("ui-act")
    assert ui_bridge._hold() == "user_active"
    idle[0] = 600.0  # nobody there: not a moment is lost
    ui_bridge._PERSON.seen = -1e9
    ui_bridge.run("ui-act")
    at = now[0]
    assert ui_bridge._hold() == "" and now[0] - at < 0.1


def test_no_window_is_opened_through_the_translator():
    """Old Chromium has only the older interface. .NET translates, and its translator has the app ask every window of the
    desktop: a single one that hangs (the updater of VS Code, for hours) froze WorkBuddy for as long as it was read.
    UiaWindow and MsaaPage decide; nothing else may open a window."""
    src = ui_bridge._CS_SRC.read_text(encoding="utf-8")
    assert re.findall(r"AutomationElement\.(From\w+)\((\w+)\)", src) == [("FromHandle", "from")] * 2
    assert not re.search(r"AutomationElement\.(RootElement|FocusedElement)", src)
    assert 'Arg("--via") == "uia"' not in src  # what was true of a window once is asked again: a page may have come into it
    assert len(re.findall(r"from = page != IntPtr\.Zero \? \S+ : UiaWindow\(h\);\s+if \(from == IntPtr\.Zero\) (Bare|Finish)\(", src)) == 2


def test_one_helper_answers_many_questions_and_each_app_has_its_own(helper):
    a, b = ui_bridge.run("ui-tree", "--bundle", "A"), ui_bridge.run("ui-tree", "--bundle", "A")
    c = ui_bridge.run("ui-tree", "--bundle", "B", "--find", "你好")
    assert a["how"] == "serving" and a["pid"] == b["pid"] != c["pid"] and c["args"][3:5] == ["--find", "你好"]


def test_a_helper_is_told_to_be_done_before_it_is_ended(helper):
    """It has the clipboard and the front of the screen to give back."""
    for given, told in ((20.0, "18.5"), (2.0, "1.0")):
        args = ui_bridge.run("ui-act", "--bundle", "A", timeout=given)["args"]
        assert args[-2:] == ["--within", told]


def test_a_helper_that_died_is_replaced_but_nothing_is_done_twice(helper):
    first = ui_bridge.run("ui-tree", "--bundle", "A")["pid"]
    assert ui_bridge.run("die", "--bundle", "A")["how"] == "alone"  # looking once more does no harm
    assert ui_bridge.run("ui-tree", "--bundle", "A")["pid"] != first

    dead = ui_bridge._HELPERS["A"].proc
    dead.kill()
    dead.wait()
    dead.poll = lambda: None  # not noticed yet
    assert ui_bridge.run("ui-act", "--bundle", "A")["code"] == "ax_empty"  # it may have been pressed already
    with contextlib.suppress(OSError):
        dead.stdin.close()


def test_a_helper_that_hangs_is_ended(helper):
    ui_bridge.run("ui-tree", "--bundle", "A")
    stuck = ui_bridge._HELPERS["A"].proc
    assert ui_bridge.run("hang", "--bundle", "A", timeout=0.3)["code"] == "ax_timeout"
    stuck.wait(5)
    assert ui_bridge.run("ui-tree", "--bundle", "A")["ok"]
    with contextlib.suppress(OSError):
        stuck.stdin.close()


# ---- the certificate

def test_the_certificate_made_without_openssl_carries_a_connection(tmp_path):
    cert, key = selfcert.make("书房的电脑")
    (tmp_path / "c.pem").write_text(cert, encoding="ascii")
    (tmp_path / "c.key").write_text(key, encoding="ascii")
    there = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    there.load_cert_chain(tmp_path / "c.pem", tmp_path / "c.key")
    here = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    here.check_hostname = False
    here.load_verify_locations(tmp_path / "c.pem")  # its own signature holds
    a, b, c, d = (ssl.MemoryBIO() for _ in range(4))
    ends = [there.wrap_bio(a, b, server_side=True), here.wrap_bio(c, d)]
    done = set()
    for _ in range(12):
        for i, end in enumerate(ends):
            if i not in done:
                try:
                    end.do_handshake()
                    done.add(i)
                except ssl.SSLWantReadError:
                    pass
            a.write(d.read())
            c.write(b.read())
    assert done == {0, 1}
    ends[1].write(json.dumps({"ok": True}).encode())
    a.write(d.read())
    assert json.loads(ends[0].read(100)) == {"ok": True}


def test_only_one_keeps_the_hub_going(windows, monkeypatch):
    runs: list[list[str]] = []
    monkeypatch.setattr(daemon, "_port_open", lambda port: False)
    monkeypatch.setattr(daemon.subprocess, "run", lambda cmd, **k: runs.append(cmd))
    held = daemon._only_keeper()
    assert held is not None and daemon._only_keeper() is None
    daemon.keep_running(18766)
    assert not runs and not daemon._read_pid()
    held.close()
    assert daemon._only_keeper() is not None
