"""The phone's screen is shown on the computer while an AI operates it (scrcpy). It never controls the phone, and it is
mandatory: an operation on the phone's screen is refused when the window cannot be put up, and nothing an AI can run
switches that off."""

from __future__ import annotations

import io
import itertools
import json
import os
import stat
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from daily_pilot.phone import control, mirror

# A serial no real phone or emulator has: the module recognises windows by scanning the process list for it, so a
# real serial here would make these tests adopt (and, on teardown, kill) a real scrcpy that happens to be running.
SERIAL = f"dp-test-{os.getpid()}"
_SERIALS = itertools.count()   # each test gets its own, so a window still on its way out from the test before is never adopted

FAKE_SCRCPY = """#!/usr/bin/env python3
import json, os, sys, time
if "--version" in sys.argv:
    print("scrcpy 5.0.1 (stand-in)")
    sys.exit(0)
log = os.environ["FAKE_SCRCPY_LOG"]
with open(log, "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "adb": os.environ.get("ADB", ""), "sdl": os.environ.get("SDL_WINDOW_ACTIVATE_WHEN_SHOWN", "")}) + "\\n")
if os.environ.get("FAKE_SCRCPY_FAIL"):
    print("ERROR: Could not find any ADB device")
    sys.exit(1)
print("[server] INFO: Device: [Fake] Phone (Android 16)", flush=True)
time.sleep(120)
"""

# The same stand-in for Windows, where a script cannot be started as scrcpy.exe: a real little exe, built once per test
# run with the C# compiler that ships with Windows (.NET Framework), so the process really is called scrcpy.exe.
FAKE_SCRCPY_CS = r"""
using System;
using System.IO;
using System.Text;
using System.Threading;
class FakeScrcpy {
    static string J(string s) { return (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\""); }
    static int Main(string[] a) {
        if (Array.IndexOf(a, "--version") >= 0) { Console.WriteLine("scrcpy 5.0.1 (stand-in)"); return 0; }
        var log = Environment.GetEnvironmentVariable("FAKE_SCRCPY_LOG");
        var parts = new string[a.Length];
        for (int i = 0; i < a.Length; i++) parts[i] = "\"" + J(a[i]) + "\"";
        File.AppendAllText(log, "{\"argv\": [" + string.Join(", ", parts) + "], \"adb\": \"" + J(Environment.GetEnvironmentVariable("ADB"))
            + "\", \"sdl\": \"" + J(Environment.GetEnvironmentVariable("SDL_WINDOW_ACTIVATE_WHEN_SHOWN")) + "\"}\n", new UTF8Encoding(false));
        if (!string.IsNullOrEmpty(Environment.GetEnvironmentVariable("FAKE_SCRCPY_FAIL"))) { Console.WriteLine("ERROR: Could not find any ADB device"); return 1; }
        Console.WriteLine("[server] INFO: Device: [Fake] Phone (Android 16)");
        Console.Out.Flush();
        Thread.Sleep(120000);
        return 0;
    }
}
"""


@pytest.fixture(scope="session")
def fake_exe(tmp_path_factory: pytest.TempPathFactory) -> Path | None:
    if sys.platform != "win32":
        return None
    win = Path(os.environ.get("WINDIR", r"C:\Windows"))
    csc = next((p for p in (win / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
                            win / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe") if p.is_file()), None)
    if csc is None:
        pytest.skip("no C# compiler (.NET Framework csc.exe) to build the stand-in scrcpy.exe")
    d = tmp_path_factory.mktemp("fake_scrcpy")
    src, exe = d / "fake.cs", d / "scrcpy.exe"
    src.write_text(FAKE_SCRCPY_CS, encoding="utf-8")
    done = subprocess.run([str(csc), "/nologo", "/target:exe", f"/out:{exe}", str(src)], capture_output=True, text=True, timeout=180)
    assert done.returncode == 0 and exe.is_file(), done.stdout + done.stderr
    return exe


def make_fake(dest: Path, fake_exe: Path | None) -> Path:
    """A stand-in scrcpy at `dest` (a script on macOS/Linux, the compiled exe on Windows)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fake_exe is not None:
        import shutil

        shutil.copy(fake_exe, dest)
    else:
        dest.write_text(FAKE_SCRCPY)
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR)
    return dest


def fake_program(fake_exe: Path | None) -> bytes:
    """What goes into a fake release archive as the scrcpy executable: it answers `--version`."""
    return fake_exe.read_bytes() if fake_exe is not None else b"#!/bin/sh\necho scrcpy 5.0.1\n"


@pytest.fixture()
def box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_exe: Path | None):
    monkeypatch.setattr(sys.modules[__name__], "SERIAL", f"dp-test-{os.getpid()}-{next(_SERIALS)}")
    home = tmp_path / "dp_home"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(home))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    monkeypatch.delenv("FAKE_SCRCPY_FAIL", raising=False)
    fake = make_fake(tmp_path / "bin" / mirror._exe(), fake_exe)
    log = tmp_path / "starts.jsonl"
    monkeypatch.setenv("FAKE_SCRCPY_LOG", str(log))
    monkeypatch.setattr(mirror.shutil, "which", lambda name, *a, **k: None)  # no scrcpy on PATH unless a test says so
    monkeypatch.setattr(mirror, "no_display", lambda: False)  # a headless Linux runner has no DISPLAY; these tests start a fake scrcpy
    monkeypatch.setattr("daily_pilot.net.download", lambda *a, **k: (_ for _ in ()).throw(OSError("tests never download")))
    monkeypatch.setattr(control, "list_connected_devices", lambda: [])   # never ask the real adb which phones are online
    mirror.reset()
    mirror._CHILDREN.clear()

    class Box:
        pass

    b = Box()
    b.home, b.fake, b.log = home, fake, log
    b.override = {"scrcpy_path": str(fake)}
    b.starts = lambda: [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    b.ensure = lambda **kw: mirror.ensure_mirror(SERIAL, settings_override={**b.override, **kw.pop("override", {})}, adb="/usr/bin/true", **kw)
    b.require = lambda **kw: mirror.require(SERIAL, settings_override=kw.pop("settings_override", None) or {**b.override, **kw.pop("override", {})}, adb="/usr/bin/true", **kw)
    yield b
    mirror.stop_mirror()
    for _ in range(5):  # also anything a test left adopted
        pid = mirror._find_existing(SERIAL)[0]
        if not pid:
            break
        os.kill(pid, 9)
        wait_for(lambda: not mirror._pid_is_scrcpy(pid))
    mirror.reset()


def wait_for(cond, seconds: float = 5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def kill_window(pid: int) -> None:
    os.kill(pid, 9)
    assert wait_for(lambda: not mirror._pid_is_scrcpy(pid))


# ----------------------------------------------------------------------------- command line


def test_default_window_is_read_only_silent_and_does_not_wake_the_phone() -> None:
    cmd = mirror.build_command("scrcpy", "S1", "Daily Pilot · Phone", mirror.settings())
    assert cmd[:5] == ["scrcpy", "--serial", "S1", "--window-title", "Daily Pilot · Phone"]
    for flag in ("--no-control", "--no-audio", "--no-power-on", "--no-clipboard-autosync", "--always-on-top"):
        assert flag in cmd
    assert cmd[cmd.index("--window-height") + 1] == "800"
    assert cmd[cmd.index("--window-x") + 1] == "30" and cmd[cmd.index("--window-y") + 1] == "70"


def test_the_switch_that_lets_the_person_click_in_the_window_drops_no_control() -> None:
    s = mirror.settings({"allow_control": True, "always_on_top": False, "window_height": 0, "window_x": None})
    cmd = mirror.build_command("scrcpy", "S1", "t", s)
    assert "--no-control" not in cmd and "--always-on-top" not in cmd and "--window-height" not in cmd and "--window-x" not in cmd
    assert "--no-clipboard-autosync" in cmd  # still no clipboard sharing


def test_settings_come_from_the_config_file_and_survive_a_broken_one(box) -> None:
    box.home.mkdir(parents=True)
    (box.home / "config.json").write_text(json.dumps({"phone": {"mirror": {"max_fps": "15", "window_x": "oops", "allow_control": "false"}}}))
    s = mirror.settings()
    assert s["max_fps"] == 15 and s["window_x"] is None and s["allow_control"] is False
    (box.home / "config.json").write_text("{not json")
    assert mirror.settings()["enabled"] is True


def test_default_config_has_the_mirror_section_and_setup_set_can_change_it(box) -> None:
    from daily_pilot.cli import main
    from daily_pilot.config import default_config

    assert default_config()["phone"]["mirror"] == mirror.DEFAULTS
    assert main(["--json", "setup", "set", "phone.mirror.allow_control=true", "phone.mirror.window_height=700"]) == 0
    s = mirror.settings()
    assert s["allow_control"] is True and s["window_height"] == 700


# ----------------------------------------------------------------------------- start, one window, reopen


def test_first_operation_opens_the_window_without_waiting_and_later_ones_reuse_it(box) -> None:
    t = time.perf_counter()
    first = box.ensure()
    assert first["status"] == "started" and first["pid"] > 0
    assert time.perf_counter() - t < 3.0                    # it does not wait for the window (the stand-in sleeps for minutes)
    assert wait_for(lambda: len(box.starts()) == 1, 20)     # a slow, loaded machine takes a while to start a python script
    start = box.starts()[0]
    assert start["adb"] == "/usr/bin/true"  # scrcpy and Daily Pilot share one adb
    assert "--no-control" in start["argv"] and start["argv"][0:2] == ["--serial", SERIAL]
    assert start["sdl"] == "0"
    times = []
    for _ in range(5):
        t = time.perf_counter()
        res = box.ensure()
        times.append(time.perf_counter() - t)
        assert res["status"] == "running" and res["pid"] == first["pid"]
    assert max(times) < 1.5  # "a few tens of milliseconds" with a wide margin for a slow, loaded test machine
    time.sleep(0.3)
    assert len(box.starts()) == 1
    state = json.loads((box.home / "mirror" / f"{SERIAL}.json").read_text())
    assert state["serial"] == SERIAL and state["pid"] == first["pid"] and state["started_at"] and state["last_activity"]


def test_the_window_is_never_closed_by_the_program_and_only_the_person_closes_it(box) -> None:
    first = box.ensure()
    time.sleep(1.0)
    assert box.ensure()["status"] == "running"  # nothing auto-closes it, however long it stays open
    kill_window(first["pid"])  # the person closed the window
    again = box.ensure()
    assert again["status"] == "started" and again["reopened"] is True and again["pid"] != first["pid"]
    assert "关" in again["message"]
    assert box.ensure()["status"] == "running"
    assert wait_for(lambda: len(box.starts()) == 2)


def test_two_callers_at_once_still_open_one_window(box) -> None:
    box.home.mkdir(parents=True, exist_ok=True)
    lock = box.home / "mirror" / f"{SERIAL}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("")  # another process is in the middle of starting it
    assert box.ensure()["status"] == "starting"
    assert box.starts() == []


def test_a_window_started_by_someone_else_for_the_same_phone_is_not_duplicated(box, tmp_path: Path, fake_exe: Path | None) -> None:
    import subprocess

    other = make_fake(tmp_path / "other" / mirror._exe(), fake_exe)
    proc = subprocess.Popen([str(other), "--serial", SERIAL, "--no-audio"])
    try:
        assert wait_for(lambda: len(box.starts()) == 1)
        res = box.ensure()
        assert res["status"] == "running" and res["pid"] == proc.pid
        time.sleep(0.3)
        assert len(box.starts()) == 1
        mirror.stop_mirror()  # closing "ours" must not close the other one
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


def test_changing_the_computer_control_switch_reopens_the_window_with_the_new_setting(box) -> None:
    first = box.ensure()
    assert wait_for(lambda: len(box.starts()) == 1)
    res = box.ensure(override={"allow_control": True})
    assert res["status"] == "started" and res["pid"] != first["pid"] and "开关" in res["message"]
    assert wait_for(lambda: len(box.starts()) == 2)
    assert "--no-control" not in box.starts()[1]["argv"]
    assert box.ensure(override={"allow_control": True})["status"] == "running"


# ----------------------------------------------------------------------------- never in the way of the phone operation


def test_without_scrcpy_the_result_says_how_to_fix_and_nothing_is_downloaded(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: pytest.fail("must not download during an operation"))
    res = mirror.ensure_mirror(SERIAL, settings_override={"scrcpy_path": ""}, adb="/usr/bin/true")
    assert res["status"] == "unavailable" and res["code"] == "ERR_NO_SCRCPY"
    assert "phone mirror install" in res["fix"]


def test_without_adb_only_the_bridge_is_used_and_the_operation_goes_on_but_says_nobody_sees_it(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(control, "resolve_target_serial", lambda serial=None: {"ok": False, "code": "ERR_NO_ADB"})
    from daily_pilot.phone import bridge

    monkeypatch.setattr(bridge, "bridge_tap", lambda **kw: {"ok": True, "action": "tap", "transport": "companion_bridge"})
    mirror.reset()
    res = control.tap_xy(1, 2)
    assert res["ok"] is True  # the hardware cannot show it (scrcpy needs ADB): the operation is not held back
    note = mirror.last_result()
    assert note and note["status"] == "unavailable" and note["code"] == "ERR_MIRROR_NEEDS_ADB" and note["unseen"] is True
    assert "告诉用户" in note["message"]
    assert box.starts() == []


def test_a_broken_mirror_stops_the_operation_instead_of_letting_it_run_unseen(box, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(control, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(control, "run_adb", lambda *a, **k: ran.append(a) or __import__("subprocess").CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    monkeypatch.setattr(mirror, "_ensure", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    mirror.reset()
    with pytest.raises(mirror.MirrorRequired) as exc:
        control.tap_xy(5, 6, serial=SERIAL)
    assert exc.value.result["code"] == "ERR_MIRROR_INTERNAL" and ran == []   # the tap never reached the phone
    assert mirror.last_result()["status"] == "blocked"


def test_a_scrcpy_that_fails_to_start_is_reported_then_left_alone_for_a_while(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_SCRCPY_FAIL", "1")
    first = box.ensure()
    assert first["status"] == "started"
    assert wait_for(lambda: not mirror._pid_is_scrcpy(first["pid"]))
    second = box.ensure()
    assert second["status"] == "failed" and "ADB" in second["error"]
    assert box.ensure()["status"] == "failed"
    assert len(box.starts()) == 1  # no hot loop of restarts
    monkeypatch.delenv("FAKE_SCRCPY_FAIL")
    assert box.ensure(force=True)["status"] == "started"  # `phone mirror on` tries again at once


def test_only_the_config_file_turns_it_off_an_environment_variable_does_not(box, monkeypatch: pytest.MonkeyPatch) -> None:
    for value in ("off", "0", "false", "no"):
        monkeypatch.setenv("DAILY_PILOT_MIRROR", value)   # the old switch: it must do nothing now
        mirror.reset()
        assert box.ensure()["status"] in ("started", "running")
        assert box.require()["status"] in ("started", "running")
    assert box.ensure(override={"enabled": False})["status"] == "off"
    assert box.require(override={"enabled": False})["status"] == "off"   # what the person writes into the config by hand


def test_a_damaged_state_file_does_not_crash_and_is_replaced(box) -> None:
    d = box.home / "mirror"
    d.mkdir(parents=True)
    (d / f"{SERIAL}.json").write_text("{{{ not json")
    res = box.ensure()
    assert res["status"] == "started"
    json.loads((d / f"{SERIAL}.json").read_text())  # valid again
    (d / f"{SERIAL}.json").write_text(json.dumps({"pid": "abc", "started_at": "x"}))
    assert box.ensure()["status"] in ("started", "running", "failed")


def test_one_command_asks_once_and_still_reports_that_it_opened_the_window(box) -> None:
    mirror.reset()
    a = mirror.note(SERIAL, settings_override=box.override, adb="/usr/bin/true")
    b = mirror.note(SERIAL, settings_override=box.override, adb="/usr/bin/true")
    assert a["status"] == "started" and b["status"] == "started"
    assert mirror.last_result()["status"] == "started"
    assert wait_for(lambda: len(box.starts()) == 1)


def test_stop_closes_the_windows_it_opened(box) -> None:
    res = box.ensure()
    assert mirror.stop_mirror()["stopped"] == 1
    assert not mirror._pid_is_scrcpy(res["pid"])


DEAF_SCRCPY = """#!/usr/bin/env python3
# Like the real one while its picture stands still: it does not react to a signal sent to it alone, keeps a helper
# child for the phone, and leaves by itself once that helper is gone.
import os, signal, subprocess, sys, time
if "--version" in sys.argv:
    print("scrcpy 5.0.1 (stand-in)")
    sys.exit(0)
helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
signal.signal(signal.SIGTERM, signal.SIG_IGN)  # after the helper is started: an ignored signal would be inherited
with open(os.environ["FAKE_SCRCPY_LOG"], "a") as f:
    f.write(str(helper.pid) + "\\n")
while helper.poll() is None:
    time.sleep(0.05)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    out = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_closing_a_window_also_ends_the_helper_it_keeps_for_the_phone(box) -> None:
    box.fake.write_text(DEAF_SCRCPY)
    res = box.ensure()
    assert wait_for(lambda: box.log.exists() and box.log.read_text().strip().isdigit())
    helper = int(box.log.read_text().strip())
    began = time.time()
    assert mirror._terminate(res["pid"]) is True
    assert time.time() - began < 1.4  # it left on the first signal, no forced kill was needed
    assert not mirror._pid_is_scrcpy(res["pid"])
    assert wait_for(lambda: not _alive(helper), 3)  # nothing left that would keep the phone side running


def test_a_window_that_was_just_closed_is_not_taken_for_one_that_is_up(box) -> None:
    res = box.ensure()
    assert wait_for(lambda: len(box.starts()) == 1)
    pid, cmd = mirror._find_existing(SERIAL)
    assert pid == res["pid"] and mirror._is_ours(cmd)
    assert mirror._find_existing(SERIAL, exclude=res["pid"]) == (0, [])


# ----------------------------------------------------------------------------- commands


def run_cli(args: list[str], capsys) -> dict[str, Any]:
    from daily_pilot.cli import main

    main(["--json", *args])
    out = capsys.readouterr().out
    return json.loads(out[: out.rindex("}") + 1][out.index("{"):])


def test_phone_mirror_status_on_off(box, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    st = run_cli(["phone", "mirror", "status"], capsys)
    assert st["ok"] and st["enabled"] and st["scrcpy"] == str(box.fake) and st["windows"] == []
    off = run_cli(["phone", "mirror", "off"], capsys)
    assert off["ok"] is False and off["code"] == "ERR_MIRROR_FORCED" and off["enabled"] is True   # an AI cannot turn it off
    assert mirror.settings()["enabled"] is True
    assert run_cli(["phone", "mirror", "status"], capsys)["forced"] is True
    cfg = box.home / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"phone": {"mirror": {"enabled": False}}}))     # the person edits the file by hand
    st = run_cli(["phone", "mirror", "status"], capsys)
    assert st["enabled"] is False and st["forced"] is False and st["disabled_by"] == "config"
    assert mirror.doctor_info()["level"] == "yellow"      # the owner is told that nothing is shown any more
    cfg.write_text(json.dumps({"phone": {"mirror": {"enabled": True}}}))
    monkeypatch.setattr("daily_pilot.cli.resolve_target_serial", lambda s=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(mirror, "ensure_mirror", lambda serial, **k: {"status": "started", "serial": serial, "pid": 1})
    on = run_cli(["phone", "mirror", "on"], capsys)
    assert on["enabled"] is True and on["ok"] and on["mirror"]["status"] == "started"
    assert mirror.settings()["enabled"] is True


def test_screen_commands_carry_the_mirror_result_and_are_refused_without_it(box, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(control, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(control, "run_adb", lambda *a, **k: ran.append(a) or __import__("subprocess").CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: {"ok": False, "code": "ERR_MIRROR_DOWNLOAD", "error": "没网"})
    mirror.reset()
    out = run_cli(["phone", "tap", "--x", "1", "--y", "2"], capsys)
    assert out["ok"] is False and out["code"] == "ERR_MIRROR_REQUIRED" and out["mirror"]["code"] == "ERR_NO_SCRCPY"
    assert "不要改用 adb" in out["error"] and "phone mirror install" in out["fix"]
    assert ran == []                                  # not a single tap reached the phone
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))      # with the window up, the same command goes through
    mirror.reset()
    out = run_cli(["phone", "tap", "--x", "1", "--y", "2"], capsys)
    assert out["ok"] is True and out["mirror"]["status"] in ("started", "running") and ran


def test_doctor_says_yellow_not_red_when_scrcpy_is_missing(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)
    info = mirror.doctor_info()
    assert info["level"] == "yellow" and "phone mirror install" in info["fix"]
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    assert mirror.doctor_info()["level"] == "green"


# ----------------------------------------------------------------------------- install


def fake_release(tmp_path: Path, members: dict[str, bytes]) -> Path:
    archive = tmp_path / "pkg.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
    return archive


def test_install_verifies_the_official_checksum_then_unpacks(box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_exe: Path | None) -> None:
    exe = mirror._exe()
    archive = fake_release(tmp_path, {f"pkg/{exe}": fake_program(fake_exe), "pkg/scrcpy-server": b"x"})
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setitem(mirror.SCRCPY_ASSETS, "macos-aarch64", ("pkg.tar.gz", mirror._sha256(archive)))
    seen: list[str] = []

    def downloader(url: str, dest: Path, timeout: float = 60.0) -> dict[str, Any]:
        seen.append(url)
        dest.write_bytes(archive.read_bytes())
        return {"path": str(dest), "via": url, "mirrored": False}

    res = mirror.install_scrcpy(downloader=downloader)
    assert res["ok"] and Path(res["path"]).is_file() and os.access(res["path"], os.X_OK)
    assert seen == ["https://github.com/Genymobile/scrcpy/releases/download/v5.0.1/pkg.tar.gz"]
    assert mirror.find_scrcpy({"scrcpy_path": ""}) == res["path"]
    assert mirror.install_scrcpy(downloader=downloader)["installed"] is False  # already there


def test_install_refuses_a_file_that_does_not_match_the_official_checksum(box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = fake_release(tmp_path, {f"pkg/{mirror._exe()}": b"evil"})
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setitem(mirror.SCRCPY_ASSETS, "macos-aarch64", ("pkg.tar.gz", "0" * 64))
    res = mirror.install_scrcpy(downloader=lambda url, dest, timeout=60.0: dest.write_bytes(archive.read_bytes()) or {})
    assert res["ok"] is False and res["code"] == "ERR_MIRROR_CHECKSUM"
    assert not (mirror.installed_dir() / mirror._exe()).exists()


def test_install_refuses_paths_that_climb_out_of_the_folder(box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = fake_release(tmp_path, {"../escape.txt": b"x"})
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setitem(mirror.SCRCPY_ASSETS, "macos-aarch64", ("pkg.tar.gz", mirror._sha256(archive)))
    res = mirror.install_scrcpy(downloader=lambda url, dest, timeout=60.0: dest.write_bytes(archive.read_bytes()) or {})
    assert res["ok"] is False and res["code"] == "ERR_MIRROR_ARCHIVE"   # a message, not a stack trace
    assert not (tmp_path / "escape.txt").exists() and not mirror.installed_dir().exists()


def test_a_failed_reinstall_keeps_the_working_copy(box, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_exe: Path | None) -> None:
    exe = mirror._exe()
    archive = fake_release(tmp_path, {f"pkg/{exe}": fake_program(fake_exe), "pkg/scrcpy-server": b"x"})
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setitem(mirror.SCRCPY_ASSETS, "macos-aarch64", ("pkg.tar.gz", mirror._sha256(archive)))
    dl = lambda url, dest, timeout=60.0: dest.write_bytes(archive.read_bytes()) or {}
    assert mirror.install_scrcpy(downloader=dl)["ok"] is True
    kept = mirror.installed_dir() / exe
    assert kept.is_file()
    real_move = mirror.shutil.move
    monkeypatch.setattr(mirror.shutil, "move", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    res = mirror.install_scrcpy(force=True, downloader=dl)
    monkeypatch.setattr(mirror.shutil, "move", real_move)
    assert res["ok"] is False and res["code"] == "ERR_MIRROR_INSTALL" and kept.is_file()


def test_install_reports_a_failed_download(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")

    def broken(url: str, dest: Path, timeout: float = 60.0) -> dict[str, Any]:
        raise OSError("network down")

    res = mirror.install_scrcpy(downloader=broken)
    assert res["ok"] is False and res["code"] == "ERR_MIRROR_DOWNLOAD"


def test_the_pinned_release_table_is_complete_and_well_formed() -> None:
    assert set(mirror.SCRCPY_ASSETS) == {"macos-aarch64", "macos-x86_64", "linux-x86_64", "win64", "winarm64", "win32"}
    for name, sha in mirror.SCRCPY_ASSETS.values():
        assert mirror.SCRCPY_VERSION in name and len(sha) == 64 and int(sha, 16) >= 0


def test_the_engine_default_config_matches_the_product_default() -> None:
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "engine" / "scripts" / "prconfig.py"
    spec = importlib.util.spec_from_file_location("prconfig_for_mirror_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.DEFAULTS["phone"]["mirror"] == mirror.DEFAULTS


def test_phone_setup_brings_up_the_mirror_and_a_failure_does_not_stop_the_setup(box, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot import cli

    calls: list[str] = []
    monkeypatch.setattr(cli, "ensure_adb", lambda auto_download=True: {"ok": True, "adb": "adb"})
    monkeypatch.setattr(cli, "install_apk", lambda **kw: calls.append("install") or {"ok": True, "installed": True})
    monkeypatch.setattr(cli, "resolve_target_serial", lambda s=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: calls.append("install_scrcpy") or {"ok": False, "code": "ERR_MIRROR_DOWNLOAD"})
    mirror.reset()
    out = run_cli(["phone", "setup"], capsys)
    assert out["ok"] is True and calls == ["install_scrcpy", "install"]  # the app was installed regardless
    assert out["mirror"]["status"] == "unavailable"
    assert out["mirror"]["code"] == "ERR_MIRROR_DOWNLOAD"   # the real reason, not "no ADB"
    mirror.reset()
    calls.clear()
    monkeypatch.setattr(mirror, "no_display", lambda: True)   # ssh / service / CI: nothing is downloaded
    out = run_cli(["phone", "setup"], capsys)
    assert out["ok"] is True and calls == ["install"] and out["mirror"]["code"] == "ERR_NO_DISPLAY"
    monkeypatch.setattr(mirror, "no_display", lambda: False)
    monkeypatch.setattr(mirror, "note", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    calls.clear()
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    assert run_cli(["phone", "setup"], capsys)["ok"] is True and calls == ["install"]


# ----------------------------------------------------------------------------- the mirror is mandatory


def test_require_returns_only_once_the_window_is_up_and_reopens_it_when_the_person_closed_it(box) -> None:
    first = box.require()
    assert first["status"] == "started" and mirror._pid_is_scrcpy(first["pid"])
    assert mirror._log_ready(box.home / "mirror" / f"{SERIAL}.log")    # it waited until scrcpy reported the phone connected
    mirror.reset()
    assert box.require()["status"] == "running"
    kill_window(first["pid"])                         # the person closes the window
    mirror.reset()
    again = box.require()
    assert again["status"] == "started" and again["pid"] != first["pid"] and mirror._pid_is_scrcpy(again["pid"])
    assert len(box.starts()) == 2


def test_a_window_just_started_is_not_taken_for_gone_while_the_system_has_no_name_for_it(box, monkeypatch: pytest.MonkeyPatch) -> None:
    """On a slow Mac `ps` had "(python3)" for it a moment long: "it quit at once", said of one that was coming up."""
    assert box.require()["status"] == "started"
    proc = next(iter(mirror._CHILDREN.values()))
    monkeypatch.setattr(mirror.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "S (python3)\n", ""))
    assert mirror._pid_is_scrcpy(proc.pid)
    proc.kill()
    proc.wait(10)
    assert not mirror._pid_is_scrcpy(proc.pid)


# ----------------------------------------------------------------------------- closing by itself


def test_the_window_closes_a_minute_after_the_last_operation_unless_the_person_says_otherwise() -> None:
    """A mirrored phone draws every frame twice: left open, it made the phone stutter in its owner's hand."""
    assert mirror.settings({})["close_after"] == 60
    assert mirror.settings({"close_after": 0})["close_after"] == 0           # the person closes it, as before
    assert mirror.settings({"close_after": "off"})["close_after"] == 60      # not a number: the default
    assert mirror.settings({"close_after": 2})["close_after"] == mirror.CLOSE_AFTER_LEAST   # not between two steps
    assert mirror.settings({"allow_control": True})["close_after"] == 0      # the person works in it: not from under their hand


def test_an_idle_window_closes_by_itself_and_the_next_operation_opens_it_again(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "CLOSE_AFTER_LEAST", 1)
    first = box.require(settings_override={**box.override, "close_after": 2})
    assert first["status"] == "started" and mirror._pid_is_scrcpy(first["pid"])
    assert wait_for(lambda: not mirror._pid_is_scrcpy(first["pid"]), 12), "the window stayed open"
    path = mirror._state_path(SERIAL, None)
    assert wait_for(lambda: mirror._read_json(path).get("pid") == 0) and mirror._read_json(path)["closed_at"]
    mirror.reset()
    again = box.require()
    assert again["status"] == "started" and again["pid"] != first["pid"]
    assert not again.get("reopened") and "被关掉" not in again["message"]     # nobody closed it on the AI


def test_operations_keep_the_window_open(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "CLOSE_AFTER_LEAST", 1)
    first = box.require(settings_override={**box.override, "close_after": 3})
    for _ in range(5):
        time.sleep(1)
        mirror.reset()
        assert box.require()["pid"] == first["pid"]
    assert len(box.starts()) == 1


def test_an_operation_that_begins_while_the_window_closes_gets_one(box, monkeypatch: pytest.MonkeyPatch) -> None:
    """It noted its time after the closing had begun: either the window stays, or the operation waits and opens another."""
    first = box.require()
    path = mirror._state_path(SERIAL, None)
    path.with_suffix(".closing").touch()

    def closing():
        time.sleep(0.5)
        mirror._terminate(first["pid"])
        mirror._write_json(path, {**mirror._read_json(path), "pid": 0, "closed_at": time.time()})
        path.with_suffix(".closing").unlink()

    t = threading.Thread(target=closing)
    t.start()
    mirror.reset()
    again = box.require()
    t.join()
    assert again["pid"] != first["pid"] and mirror._pid_is_scrcpy(again["pid"])


def test_the_closer_lets_be_what_is_not_its_own_or_is_in_use(box, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = box.require(settings_override={**box.override, "close_after": 0})["pid"]
    path = mirror._state_path(SERIAL, None)
    assert not path.with_suffix(".closer").exists()                          # 0: nothing was started
    mirror._write_json(path, {**mirror._read_json(path), "last_activity": time.time() - 100})
    real = time.sleep

    def used_in_the_last_moment(seconds):                                    # an operation begins within the 0.3 s of grace
        if path.with_suffix(".closing").exists():
            mirror._write_json(path, {**mirror._read_json(path), "last_activity": time.time()})
            monkeypatch.setattr(mirror.time, "sleep", stop)
        real(0)

    def stop(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(mirror.time, "sleep", used_in_the_last_moment)
    with pytest.raises(KeyboardInterrupt):                                   # it went on waiting instead of closing
        mirror._closer(path, pid, 60)
    monkeypatch.setattr(mirror.time, "sleep", real)
    assert mirror._pid_is_scrcpy(pid) and not path.with_suffix(".closing").exists()
    nobody = 2 ** 22 + 12345                                                 # never `pid + 1`: that is a neighbour, and the end of the test closes it
    mirror._write_json(path, {**mirror._read_json(path), "pid": nobody})     # the state speaks of another window by now
    assert mirror._closer(path, pid, 0.1) == "gone" and mirror._pid_is_scrcpy(pid)


def test_a_window_of_an_older_version_gets_a_closer_with_the_next_operation(box, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = box.require(settings_override={**box.override, "close_after": 0})["pid"]
    begun: list[tuple] = []
    monkeypatch.setattr(mirror, "_close_when_idle", lambda *a: begun.append(a))
    mirror.reset()
    assert box.require()["pid"] == pid
    assert begun == [(mirror._state_path(SERIAL, None), pid, 60)]
    mirror._state_path(SERIAL, None).with_suffix(".closer").touch()          # one is there
    mirror.reset()
    box.require()
    assert len(begun) == 1


def test_a_window_of_ours_that_another_record_speaks_of_is_closed_too(box, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The engine's scripts kept a record of their own: each side took the window of the other for somebody else's, and nobody closed it."""
    pid = mirror.require(SERIAL, settings_override={**box.override, "close_after": 0}, adb="/usr/bin/true", home=tmp_path / "elsewhere")["pid"]
    begun: list[tuple] = []
    monkeypatch.setattr(mirror, "_close_when_idle", lambda *a: begun.append(a))
    mirror.reset()
    assert box.require()["pid"] == pid and len(box.starts()) == 1
    path = mirror._state_path(SERIAL, None)
    st = mirror._read_json(path)
    assert st["theirs"] is False and st["controls"] is False and begun == [(path, pid, 60)]
    st.pop("theirs")
    mirror._write_json(path, {**st, "adopted": True})                        # what 1.13.1 wrote for the same window
    mirror.reset()
    assert box.require()["pid"] == pid and len(box.starts()) == 1
    assert mirror._read_json(path)["theirs"] is False and "adopted" not in mirror._read_json(path) and len(begun) == 2


def test_a_window_somebody_opened_by_hand_is_used_and_left_alone(box, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    hand = subprocess.Popen([str(box.fake), "--serial", SERIAL, "--window-title", "my phone"])
    try:
        assert wait_for(lambda: mirror._find_existing(SERIAL)[0] == hand.pid, 15)
        begun: list[tuple] = []
        monkeypatch.setattr(mirror, "_close_when_idle", lambda *a: begun.append(a))
        assert box.require()["pid"] == hand.pid
        mirror.reset()
        assert box.require()["pid"] == hand.pid and begun == []
        assert mirror.stop_mirror()["left_running_not_ours"] == 1 and mirror._pid_is_scrcpy(hand.pid)
    finally:
        hand.kill()
        hand.wait()


def test_an_operation_through_the_other_address_of_the_phone_keeps_its_window_open(box, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = box.require()["pid"]
    path = mirror._state_path(SERIAL, None)
    mirror._write_json(path, {**mirror._read_json(path), "last_activity": 1.0})
    other = SERIAL + "-tailnet"
    monkeypatch.setattr("daily_pilot.phone.adb._registered_serials", lambda: {SERIAL, other})
    mirror.reset()
    assert mirror.require(other, settings_override=box.override, adb="/usr/bin/true")["pid"] == pid
    assert time.time() - mirror._read_json(path)["last_activity"] < 5


def test_require_refuses_when_the_window_cannot_come_up(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_SCRCPY_FAIL", "1")
    with pytest.raises(mirror.MirrorRequired) as exc:
        box.require()
    r = exc.value.result
    assert r["status"] == "blocked" and r["blocked"] is True and r["code"] == "ERR_MIRROR_FAILED" and "ADB" in r["reason"]
    assert "不要改用 adb" in r["message"] and r["fix"]
    with pytest.raises(mirror.MirrorRequired):        # and it keeps refusing; there is no 30 second grace period
        box.require()
    monkeypatch.delenv("FAKE_SCRCPY_FAIL")
    mirror.reset()
    assert box.require()["status"] == "started"       # as soon as scrcpy works again, operations are allowed again


def test_require_lets_the_operation_go_on_where_the_hardware_cannot_show_the_phone(box, monkeypatch: pytest.MonkeyPatch) -> None:
    res = mirror.require(None, settings_override=box.override)                    # a phone reached only through the wireless bridge
    assert res["status"] == "unavailable" and res["unseen"] is True and res["code"] == "ERR_MIRROR_NEEDS_ADB"
    monkeypatch.setattr(mirror, "no_display", lambda: True)                       # headless Linux
    res = box.require()
    assert res["status"] == "unavailable" and res["unseen"] is True and res["code"] == "ERR_NO_DISPLAY"
    monkeypatch.setattr(mirror, "no_display", lambda: False)
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)               # no official scrcpy package for this system
    monkeypatch.setattr(mirror, "platform_key", lambda: None)
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: pytest.fail("there is nothing to install"))
    res = box.require()
    assert res["status"] == "unavailable" and res["unseen"] is True and res["code"] == "ERR_MIRROR_UNSUPPORTED"
    assert box.starts() == []


def test_require_refuses_when_the_hardware_could_show_it_but_scrcpy_cannot_be_installed(box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: {"ok": False, "code": "ERR_MIRROR_DOWNLOAD", "error": "没网"})
    with pytest.raises(mirror.MirrorRequired) as exc:
        box.require()
    assert exc.value.result["code"] == "ERR_NO_SCRCPY" and "没网" in exc.value.result["reason"]
    assert box.starts() == []


def test_require_installs_the_pinned_scrcpy_on_the_spot_when_it_is_missing(box, monkeypatch: pytest.MonkeyPatch) -> None:
    state = {"installed": False}
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake) if state["installed"] else None)
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: state.update(installed=True) or {"ok": True, "installed": True})
    assert box.require()["status"] == "started" and state["installed"]


def test_a_command_that_looks_at_or_moves_the_screen_never_reaches_the_phone_when_the_window_fails(box, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import steps

    ran: list[Any] = []
    monkeypatch.setenv("FAKE_SCRCPY_FAIL", "1")                                   # the hardware is fine, the window does not come up
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    monkeypatch.setattr(control, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(control, "run_adb", lambda *a, **k: ran.append(a) or __import__("subprocess").CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(control, "fast_screenshot", lambda *a, **k: ran.append("shot") or True)
    mirror.reset()
    calls = [
        lambda: control.take_screenshot(SERIAL), lambda: control.look_screen(serial=SERIAL), lambda: control.tap_xy(1, 2, serial=SERIAL),
        lambda: control.tap_text("ok", serial=SERIAL), lambda: control.swipe(1, 2, 3, 4, serial=SERIAL),
        lambda: control.press_key("home", serial=SERIAL), lambda: control.open_app("settings", serial=SERIAL),
        lambda: control.long_press(1, 2, serial=SERIAL), lambda: steps.do_steps([{"click": [1, 2]}], serial=SERIAL),
    ]
    for call in calls:
        mirror.reset()
        with pytest.raises(mirror.MirrorRequired):
            call()
    assert ran == []


def test_one_phone_under_two_addresses_needs_one_window(box, monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_pilot.phone.adb as adb

    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    monkeypatch.setattr(adb, "_registered_serials", lambda: {"100.74.1.2:5555", "192.168.1.8:5555"})
    first = mirror.ensure_mirror("100.74.1.2:5555", home=box.home, force=True)
    mirror.reset()
    second = mirror.ensure_mirror("192.168.1.8:5555", home=box.home, force=True)
    assert first["status"] == "started" and (second["status"], second["pid"]) == ("running", first["pid"])
    other = mirror.ensure_mirror("192.168.1.9:5555", home=box.home, force=True)       # somebody else's phone gets its own
    assert other["status"] == "started" and other["pid"] != first["pid"]


def test_nothing_an_ai_can_run_turns_the_mirror_off(box, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.config import apply_answers, load_config

    for answers in ({"phone.mirror.enabled": False}, {"phone": {"mirror": {"enabled": False}}}, {"phone.mirror.enabled": "off"}):
        res = apply_answers(answers)
        assert res["ok"] is False and res["code"] == "ERR_MIRROR_FORCED", answers
        assert mirror.settings()["enabled"] is True
    assert apply_answers({"phone.mirror.window_height": 700})["ok"] is True       # the other mirror settings stay changeable
    assert load_config()["phone"]["mirror"]["window_height"] == 700 and load_config()["phone"]["mirror"]["enabled"] is True
    out = run_cli(["setup", "set", "phone.mirror.enabled=false"], capsys)
    assert out["ok"] is False and out["code"] == "ERR_MIRROR_FORCED" and mirror.settings()["enabled"] is True
    monkeypatch.setenv("DAILY_PILOT_MIRROR", "off")
    assert mirror.settings()["enabled"] is True
    # what the person does by hand is the one way: from then on nothing is refused and nothing is shown
    cfg = box.home / "config.json"
    cfg.write_text(json.dumps({"phone": {"mirror": {"enabled": False}}}))
    assert apply_answers({"phone.mirror.window_height": 650})["ok"] is True       # saving other things does not undo the person's choice
    assert mirror.settings()["enabled"] is False and mirror.require(SERIAL)["status"] == "off"


def test_the_engine_side_obeys_the_same_switch(box, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = Path(mirror.__file__).resolve().parents[2] / "engine" / "scripts"
    monkeypatch.syspath_prepend(str(engine))
    import importlib

    pm = importlib.import_module("phone_mirror")
    monkeypatch.setattr(pm, "_load", lambda: mirror)
    prconfig = importlib.import_module("prconfig")
    monkeypatch.setattr(prconfig, "get", lambda key, *a, **k: {"enabled": False, "scrcpy_path": box.override["scrcpy_path"]})   # engine config says off: ignored
    monkeypatch.setattr(prconfig, "path", lambda key, *a, **k: str(box.home))
    res, why = pm.require(SERIAL, "/usr/bin/true")
    assert why == "" and res["status"] in ("started", "running")
    assert pm.require("", None) == (None, "")                                  # no phone configured: nothing to show, nothing to refuse
    monkeypatch.setattr(mirror, "no_display", lambda: True)                    # nothing can be shown: the operation goes on, unseen
    mirror.reset()
    res, why = pm.require(SERIAL, "/usr/bin/true")
    assert why == "" and res["status"] == "unavailable" and res["unseen"] is True and "告诉用户" in pm.line(res)
    assert pm.guard(SERIAL, "/usr/bin/true")["status"] == "unavailable"
    monkeypatch.setattr(mirror, "no_display", lambda: False)                   # it could be shown but the window does not come up
    monkeypatch.setenv("FAKE_SCRCPY_FAIL", "1")
    mirror.stop_mirror()                                                       # the window opened above is closed, so a new one has to come up
    assert wait_for(lambda: not mirror._find_existing(SERIAL)[0])
    mirror.reset()
    res, why = pm.require(SERIAL, "/usr/bin/true")
    assert why.startswith("[拒绝]") and "不要改用 adb" in why and res["code"] == "ERR_MIRROR_FAILED"
    with pytest.raises(SystemExit) as stop:
        pm.guard(SERIAL, "/usr/bin/true")
    assert stop.value.code == pm.REFUSED_EXIT


def test_every_entry_that_moves_the_phone_goes_through_the_mirror_gate() -> None:
    """A tripwire: the gate must stay in the places an AI operates the phone from; taking it out must fail a test."""
    root = Path(mirror.__file__).resolve().parents[2]
    gates = {
        "daily_pilot/phone/control.py": "mirror.require(",
        "engine/scripts/phonelab.py": "phone_mirror.require(",
        "engine/scripts/ph.py": "phone_mirror.require(",
        "engine/scripts/unlock.py": "phone_mirror.guard(",
        "engine/scripts/wx.py": "phone_mirror.guard(",
        "engine/scripts/wx_voice.py": "phone_mirror.guard(",
        "engine/scripts/fastdev.py": "phone_mirror.guard(",
        "engine/scripts/vtree.py": "phone_mirror.guard(",
        "engine/scripts/shot.sh": 'phone_mirror.py" guard',
    }
    for rel, needle in gates.items():
        assert needle in (root / rel).read_text(encoding="utf-8"), f"{rel} no longer asks for the mirror before touching the phone"
    # the old "never raises, only reports" call must be gone from them
    for rel in gates:
        text = (root / rel).read_text(encoding="utf-8")
        assert "mirror.note(" not in text and "phone_mirror.ensure(" not in text, rel


def test_a_wrong_serial_does_not_slip_to_the_bridge_while_another_phone_is_on_adb(box, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import bridge

    monkeypatch.setattr(control, "resolve_target_serial", lambda serial=None: {"ok": False, "code": "ERR_DEVICE_NOT_FOUND"})
    monkeypatch.setattr(bridge, "bridge_tap", lambda **kw: pytest.fail("the bridge must not be used while a phone is reachable over ADB"))
    monkeypatch.setattr(control, "list_connected_devices", lambda: [{"serial": "emulator-5554", "state": "device"}, {"serial": "x", "state": "offline"}])
    mirror.reset()
    with pytest.raises(mirror.MirrorRequired) as exc:
        control.tap_xy(1, 2, serial="nope")
    assert exc.value.result["code"] == "ERR_MIRROR_WRONG_TARGET" and "emulator-5554" in exc.value.result["reason"]
    monkeypatch.setattr(control, "list_connected_devices", lambda: [{"serial": "x", "state": "unauthorized"}])   # nothing that could be shown
    monkeypatch.setattr(bridge, "bridge_tap", lambda **kw: {"ok": True, "transport": "companion_bridge"})
    assert control.tap_xy(1, 2, serial="nope")["ok"] is True
    assert mirror.last_result()["unseen"] is True


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script cannot stand in for scrcpy.exe")
def test_a_file_that_is_not_scrcpy_is_not_taken_for_the_window(box, tmp_path: Path) -> None:
    fake = tmp_path / "scrcpy-lookalike"
    fake.write_text("#!/bin/sh\nsleep 100\n")
    fake.chmod(0o755)
    res = mirror.ensure_mirror(SERIAL, settings_override={"scrcpy_path": str(fake)}, adb="/usr/bin/true")
    assert res["status"] == "unavailable" and res["code"] == "ERR_MIRROR_BAD_SCRCPY"
    with pytest.raises(mirror.MirrorRequired) as exc:
        mirror.require(SERIAL, settings_override={"scrcpy_path": str(fake)}, adb="/usr/bin/true")
    assert exc.value.result["code"] == "ERR_MIRROR_BAD_SCRCPY"
    assert mirror._find_existing(SERIAL) == (0, [])                             # nothing was started


def test_a_scrcpy_that_shows_nothing_is_not_adopted_as_the_window() -> None:
    assert mirror._serial_in_command(["scrcpy", "--serial", "S"], "S")
    assert not mirror._serial_in_command(["scrcpy", "--serial", "S", "--no-window"], "S")
    assert not mirror._serial_in_command(["scrcpy", "-N", "--serial", "S"], "S")
    assert not mirror._serial_in_command(["scrcpy", "--serial", "S", "--no-playback"], "S")


def test_require_waits_for_a_window_another_command_opened_a_moment_ago(box, monkeypatch: pytest.MonkeyPatch) -> None:
    first = box.ensure()                                                       # another command opens the window and does not wait
    assert first["status"] == "started"
    waited: list[float] = []
    monkeypatch.setattr(mirror, "_log_ready", lambda log: False)
    monkeypatch.setattr(mirror, "_wait_ready", lambda serial, home, wait: waited.append(wait))
    mirror.reset()
    assert box.require()["status"] == "running" and waited == [mirror.READY_WAIT_SECONDS]


def test_a_dead_pid_while_another_command_holds_the_lock_is_not_a_failure(box) -> None:
    d = box.home / "mirror"
    d.mkdir(parents=True)
    (d / f"{SERIAL}.json").write_text(json.dumps({"serial": SERIAL, "pid": 2 ** 22 + 12345, "started_at": time.time() - 100}))
    (d / f"{SERIAL}.lock").write_text("")                                      # somebody is opening the window right now
    t = time.time()
    why = mirror._wait_ready(SERIAL, box.home, 0.6)
    assert time.time() - t >= 0.5 and why is not None and "等了" in why           # waited, did not cry "exited at once"


def test_locking_the_phone_again_is_never_held_back_by_the_mirror(box, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import unlock

    ran: list[Any] = []
    monkeypatch.setenv("FAKE_SCRCPY_FAIL", "1")
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: str(box.fake))
    monkeypatch.setattr(unlock, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": SERIAL})
    monkeypatch.setattr(unlock, "run_adb", lambda *a, **k: ran.append(a) or __import__("subprocess").CompletedProcess([], 0, "", ""))
    assert unlock.sleep_screen(SERIAL)["ok"] is True and ran                    # screen off goes through although the window cannot come up


def test_a_failed_install_inside_an_operation_is_not_retried_at_once(box, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(mirror, "find_scrcpy", lambda s=None: None)
    monkeypatch.setattr(mirror, "platform_key", lambda: "macos-aarch64")
    monkeypatch.setattr(mirror, "install_scrcpy", lambda *a, **k: calls.append(1) or {"ok": False, "code": "ERR_MIRROR_DOWNLOAD", "error": "没网"})
    for _ in range(3):
        with pytest.raises(mirror.MirrorRequired) as exc:
            box.require()
    assert calls == [1] and "没网" in exc.value.result["reason"] and "phone mirror install" in exc.value.result["fix"]


def test_status_tells_the_person_where_the_one_switch_is(box, capsys) -> None:
    st = run_cli(["phone", "mirror", "status"], capsys)
    assert st["config_file"].endswith("config.json") and str(box.home) in st["config_file"]
    off = run_cli(["phone", "mirror", "off"], capsys)
    assert str(box.home) not in off["error"]                                     # the refusal does not hand the path to the AI
