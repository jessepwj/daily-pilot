"""Commands that used to say too little, or something that was not so. Whoever runs them is mostly an AI that acts on it."""

from __future__ import annotations

import http.server
import json
import os
import plistlib
import subprocess
import sys
import tarfile
import threading
import time
import types
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from daily_pilot import cli, config, doctor, scheduler, updater
from daily_pilot.hub import agent_tool, apps, daemon, server
from daily_pilot.phone import bridge, companion, control
from daily_pilot.record import organize
from daily_pilot.wechat import exporter


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    user = tmp_path / "user"
    user.mkdir()
    for k in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(k, str(user))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    return tmp_path / "home"


def run(capsys: Any, *args: str) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    rc = cli.main(["--json", *args])
    return rc, json.loads(capsys.readouterr().out)


# ---- values and files given on the command line

def test_none_is_a_word_and_null_is_nothing(capsys):
    assert companion.parse_kv_pairs(["asr.provider=none", "x=null"]) == {"asr.provider": "none", "x": None}
    assert run(capsys, "setup", "set", "asr.provider=none")[0] == 0
    assert config.load_config()["asr"]["provider"] == "none"


def test_json_that_is_none_is_explained(capsys, tmp_path):
    for given, say in ((r"{user:{name:A}}", "吃掉引号"), ("no-such-file.json", "没有这个文件")):
        rc, got = run(capsys, "setup", "apply", "--json-data", given)
        assert rc == 1 and got["code"] == "ERR_BAD_JSON" and say in got["error"]
    f = tmp_path / "a.json"
    f.write_text("{", encoding="utf-8")
    assert "a.json 里的内容" in run(capsys, "setup", "apply", "--json-data", str(f))[1]["error"]
    f.write_text('{"user": {"name": "小航"}}', encoding="utf-8-sig")  # as Windows programs save it
    assert run(capsys, "setup", "apply", "--json-data", str(f))[0] == 0
    assert config.load_config()["user"]["name"] == "小航"


def test_steps_for_the_phone_may_come_from_a_file(capsys, tmp_path, monkeypatch):
    did: list[Any] = []
    monkeypatch.setattr(cli, "do_steps", lambda steps, serial=None: (did.append(steps), {"ok": True})[1])
    f = tmp_path / "steps.json"
    f.write_text('[{"open": "设置"}]', encoding="utf-8-sig")
    assert run(capsys, "phone", "do", str(f))[0] == 0 and did == [[{"open": "设置"}]]
    assert run(capsys, "phone", "do", "[{open:设置}]")[1]["code"] == "ERR_BAD_STEPS"


def test_a_todo_that_is_not_there_is_not_reported_as_done(capsys, tmp_path):
    config.apply_answers({"paths": {"output_dir": str(tmp_path / "vault")}})
    assert run(capsys, "record", "todos", "--add", "周五前把报表发给李姐")[0] == 0
    rc, got = run(capsys, "record", "todos", "--done", "买菜去", "报表")
    assert rc == 1 and not got["changed"] and "没找到「买菜去」" in got["error"] and "少于三个字" in got["error"]
    rc, got = run(capsys, "record", "todos", "--done", "买菜去", "报表发给")
    assert rc == 1 and len(got["changed"]) == 1 and "其余的已经改好" in got["error"]


# ---- behind with the daily page?

def test_a_day_with_nothing_in_it_is_not_waiting_to_be_written_up(tmp_path):
    config.apply_answers({"paths": {"data_dir": str(tmp_path / "data"), "output_dir": str(tmp_path / "vault")}})
    d = tmp_path / "data" / "bundles"
    d.mkdir(parents=True)
    (d / "2026-12-21.json").write_text(json.dumps({"coverage": {"pc_samples": 0, "phone_notifs": 0}}), encoding="utf-8")
    (d / "2026-12-22.json").write_text(json.dumps({"coverage": {"pc_samples": 0, "phone_notifs": 4}}), encoding="utf-8")
    assert organize._pending_days(datetime(2026, 12, 23, 9)) == ["2026-12-22"]


# ---- services: what is there, what is running

@pytest.fixture
def launchd(monkeypatch):
    state = {"loaded": False, "calls": []}

    def ctl(cmd, **kw):
        state["calls"].append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if cmd[1] != "print" or state["loaded"] else 113, "", "")

    for mod in (daemon, scheduler):
        monkeypatch.setattr(mod.subprocess, "run", ctl)
        monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(mod.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(daemon, "_WINDOWS", False)
    monkeypatch.setattr(daemon, "_port_open", lambda port: False)
    return state


def test_a_schedule_the_system_did_not_take_is_not_called_installed(launchd, tmp_path):
    f = tmp_path / "user" / "Library" / "LaunchAgents" / f"{scheduler.MAC_LABEL}.plist"
    f.parent.mkdir(parents=True)
    assert scheduler.scheduler_status()["installed"] is False and "error" not in scheduler.scheduler_status()
    f.write_text("x")
    got = scheduler.scheduler_status()
    assert got["installed"] is False and "没有载入" in got["error"]
    launchd["loaded"] = True
    assert scheduler.scheduler_status()["installed"] is True


def test_stopping_the_hub_for_now_and_for_good(launchd):
    f = daemon._plist_path()
    f.parent.mkdir(parents=True)
    f.write_text("x")
    assert daemon.hub_status()["autostart"] is True and daemon.hub_status()["launch_agent"] is False
    got = daemon.stop_hub()
    assert got["ok"] and got["autostart"] and "uninstall-service" in got["note"] and f.exists()
    got = daemon.stop_hub(for_good=True)
    assert got["ok"] and not got["autostart"] and "note" not in got and not f.exists()


def test_an_old_hub_is_replaced_by_the_update_and_no_other(launchd, tmp_path, monkeypatch):
    """The updater of 1.12 ends with `migrate_config`, run by the new code: the only place from where it can be done."""
    from daily_pilot.config import migrate_config

    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    migrate_config()  # nothing there yet
    launchd["loaded"] = True
    seen = {}
    monkeypatch.setattr(daemon, "_port_open", lambda port: "version" in seen)
    monkeypatch.setattr(daemon, "_local_ping", lambda port: {"ok": True, **seen})

    def starts():
        launchd["calls"].clear()
        assert migrate_config()["schema_version"]
        return [c[1:] for c in launchd["calls"] if c[1] == "kickstart"]

    for there, replaced in (({}, False), ({"version": "1.12.7"}, True), ({"version": "1.13.0"}, False), ({"version": "1.14.2"}, False), ({"version": ""}, False)):
        seen.clear()
        seen.update(there)
        assert starts() == ([["kickstart", "-k", f"gui/501/{daemon.LAUNCH_AGENT_LABEL}"]] if replaced else []), there
    seen.update(version="1.12.7")
    launchd["loaded"] = False  # started by hand
    done = []
    monkeypatch.setattr(daemon, "stop_hub", lambda: done.append("stop"))
    monkeypatch.setattr(daemon, "start_hub", lambda **kw: done.append(kw))
    assert starts() == [] and done == ["stop", {"use_service": False}]
    monkeypatch.setattr(daemon, "stop_hub", lambda: 1 / 0)
    assert migrate_config()["schema_version"]  # the update goes on


def test_another_copy_of_the_program_leaves_the_hub_that_starts_at_login_alone(launchd, tmp_path, monkeypatch):
    """Somebody tried something with a home of its own: the phone was cut off, and the entry pointed to the trial from then on."""
    monkeypatch.setattr(daemon, "_wait_started", lambda port, method, extra=None: {"ok": True, **(extra or {})})
    monkeypatch.setattr(daemon, "permissions", lambda ask=False: {})
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "first"))
    assert daemon.start_hub()["ok"]
    before = daemon._plist_path().read_bytes()
    assert plistlib.loads(before)["EnvironmentVariables"]["DAILY_PILOT_HOME"] == str(tmp_path / "first")  # not only while this shell is open
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "trial"))
    monkeypatch.setattr(daemon, "_port_open", lambda port: True)
    launchd["calls"].clear()
    got = daemon.start_hub()
    assert not got["ok"] and got["code"] == "other_home" and str(tmp_path / "first") in got["error"]
    assert str(tmp_path / "first") in daemon.stop_hub()["note"]
    assert daemon._plist_path().read_bytes() == before and not any("bootout" in c for c in launchd["calls"])
    daemon.stop_hub(for_good=True)
    assert daemon.start_hub()["ok"] and str(tmp_path / "trial") in daemon._plist_path().read_text(encoding="utf-8")


def test_the_python_that_was_given_the_permissions_stays(launchd, tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "_wait_started", lambda port, method, extra=None: {"ok": True, **(extra or {})})
    monkeypatch.setattr(daemon, "permissions", lambda ask=False: {})
    monkeypatch.setattr(daemon.sys, "executable", "/first/python3")
    assert daemon.start_hub()["ok"]
    monkeypatch.setattr(daemon.sys, "executable", "/second/python3")
    assert daemon.start_hub()["ok"] and plistlib.loads(daemon._plist_path().read_bytes())["ProgramArguments"][0] == "/first/python3"
    ctl = daemon.subprocess.run
    monkeypatch.setattr(daemon.subprocess, "run", lambda cmd, **k: ctl(cmd, **k) if cmd[0] != "/first/python3" else subprocess.CompletedProcess(cmd, 1))
    assert daemon.start_hub()["ok"] and plistlib.loads(daemon._plist_path().read_bytes())["ProgramArguments"][0] == "/second/python3"  # it is no longer there


def test_what_macos_does_not_allow_is_told_by_the_hub_itself(monkeypatch):
    said: list[Any] = []
    monkeypatch.setattr(server.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(server.ax_bridge, "run_ax", lambda *a, **k: (said.append(a), {"ok": True, "trusted": False})[1])
    monkeypatch.setattr(server.screen, "state", lambda ask=False: (said.append(ask), {"allowed": True})[1])
    hub = server.HubService(adapters={}, token="t")
    monkeypatch.setattr(daemon, "_ask", lambda port, path, body=None, timeout=8.0: hub.permissions(json.loads(body)))
    got = daemon.permissions()
    assert got["ok"] is False and got["missing"] == ["辅助功能"] and "permissions --ask" in got["next"]
    assert said == [("trust",), False]  # nothing pops up by itself
    assert "打开系统设置" in daemon.permissions(ask=True)["next"] and said[2:] == [("trust", "--ask"), True]
    monkeypatch.setattr(daemon, "hub_status", lambda: {"token_configured": True, "listening": True, "port": 1, "log_file": ""})
    assert doctor._remote_control()["level"] == "red"
    monkeypatch.setattr(daemon, "_ask", lambda *a, **k: None)
    assert "没在运行" in daemon.permissions()["error"]


def test_a_hub_that_only_runs_for_now_says_so(launchd, monkeypatch):
    monkeypatch.setattr(daemon, "install_service", lambda port=None: {"ok": False, "error": "launchctl bootstrap 失败：5"})
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda *a, **k: types.SimpleNamespace(pid=4711))
    monkeypatch.setattr(daemon, "_wait_started", lambda port, method, extra=None: {"ok": True, **(extra or {})})
    got = daemon.start_hub()
    assert got["ok"] and got["autostart"] is False and "bootstrap 失败" in got["warning"]


def test_a_new_password_counts_at_once_in_a_running_hub(monkeypatch):
    old = server.get_or_create_hub_token()
    srv, _ = server.create_server(host="127.0.0.1", port=0, token=old, adapters={}, enable_tls=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(daemon, "hub_port", lambda: srv.server_address[1])
        got = daemon.rotate_token()
        assert got["ok"] and "pc pair" in got["next"]
        new = config.load_secrets()[server.HUB_TOKEN_SECRET_KEY]
        assert new != old and daemon._local_ping(srv.server_address[1])["ok"]
        config.save_secrets({server.HUB_TOKEN_SECRET_KEY: old})
        assert daemon._local_ping(srv.server_address[1]) is None  # the old one is worth nothing any more
        assert daemon.rotate_token()["ok"] is False  # and nothing is claimed that did not happen
    finally:
        srv.shutdown()
        srv.server_close()


# ---- the phone

def test_a_phone_with_a_new_address_is_found_and_remembered(monkeypatch):
    asked: list[str] = []

    def http(host, port, token, path, **kw):
        asked.append(host)
        if host != "192.168.1.44":
            raise OSError("no route")
        return {"ok": True}

    monkeypatch.setattr(bridge, "_default_device_entry", lambda: ("main", {"lan_ip": "192.168.1.8", "bridge_token": "t" * 32, "bridge_port": 18765}))
    monkeypatch.setattr(bridge, "_http_json", http)
    monkeypatch.setattr(bridge, "_arp_lan_candidates", lambda: ["192.168.1.7", "192.168.1.44"])
    monkeypatch.setattr(bridge, "upsert_device", lambda alias, new, make_default=False: None)
    bridge._BRIDGE_CACHE.clear()
    assert bridge.resolve_bridge(allow_adb_forward=False)["host"] == "192.168.1.44"
    asked.clear()
    assert bridge.resolve_bridge(allow_adb_forward=False)["host"] == "192.168.1.44" and asked == []
    bridge._BRIDGE_CACHE.clear()


@pytest.mark.parametrize("on_phone", ["a" * 32, ""])
def test_a_second_computer_takes_the_phones_password_instead_of_changing_it(monkeypatch, on_phone):
    written: list[dict[str, Any]] = []

    def ctl(method, payload=None, **kw):
        if method == "set_config":
            written.append(payload)
        return {"ok": True, "data": {"ok": True, "config": {"bridge_token": on_phone}}}

    monkeypatch.setattr(bridge, "resolve_target_serial", lambda s=None: {"ok": True, "serial": "p:5555"})
    monkeypatch.setattr(bridge, "probe_device_info", lambda s: {"alias": "main"})
    monkeypatch.setattr(bridge, "run_adb", lambda *a, **k: subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(companion, "ctl_call", ctl)
    monkeypatch.setattr(bridge, "resolve_bridge", lambda **k: {"ok": True, "address": "x"})
    monkeypatch.setattr(bridge.time, "sleep", lambda s: None)
    assert bridge.pair_bridge_via_adb()["ok"]
    got = written[0]["bridge_token"]
    assert got == on_phone if on_phone else len(got) == 32
    assert config.load_devices()["devices"]["main"]["bridge_token"] == got


# ---- updates, the other computer's WeChat, the health check

def test_a_copy_that_was_not_cloned_gets_the_guides_too(tmp_path, monkeypatch):
    new = tmp_path / "daily-pilot-9"
    (new / "docs").mkdir(parents=True)
    (new / "daily_pilot").mkdir()
    for name, text in (("docs/ANY_AGENT.md", "guide"), ("daily_pilot/a.py", "new"), ("AGENTS.md", "rules"), ("VERSION", "9")):
        (new / name).write_text(text, encoding="utf-8")
    with tarfile.open(tmp_path / "r.tar.gz", "w:gz") as t:
        t.add(new, arcname=new.name)
    here = tmp_path / "here"
    (here / "daily_pilot").mkdir(parents=True)
    (here / "daily_pilot" / "gone.py").write_text("old", encoding="utf-8")
    os.utime(new / "VERSION", (1, 1))
    with tarfile.open(tmp_path / "r.tar.gz", "w:gz") as t:
        t.add(new, arcname=new.name)
    order: list[str] = []
    copy = updater.shutil.copy2
    monkeypatch.setattr(updater.shutil, "copy2", lambda a, b, **k: (order.append(Path(b).name), copy(a, b, **k))[1])
    monkeypatch.setattr(updater, "REPO_ROOT", here)
    assert updater._update_code_tarball(str(tmp_path / "r.tar.gz"))["ok"]
    assert (here / "docs" / "ANY_AGENT.md").read_text(encoding="utf-8") == "guide" and (here / "AGENTS.md").is_file()
    assert (here / "daily_pilot" / "a.py").is_file() and not (here / "daily_pilot" / "gone.py").exists()
    # A running Hub starts anew a minute after the number changed: by then everything has to be there.
    assert order[-1] == "VERSION" and time.time() - (here / "VERSION").stat().st_mtime < 60


def test_the_name_of_a_chat_is_no_command_on_the_other_computer(monkeypatch):
    config.apply_answers({"wechat": {"enabled": True, "mode": "remote", "remote_host": "winbox"}})
    ran: list[str] = []
    chats = [{"username": "a@chatroom", "display_name": '装修" & del *', "messages": [1, 2]}, {"username": "b", "display_name": "李姐", "messages": [3]}]

    def ssh(cmd, **kw):
        ran.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "chats": chats}), "")

    monkeypatch.setattr(exporter.subprocess, "run", ssh)
    exporter.pull_wechat(chat_filter="项目 群(2)")
    assert ran[-1].endswith('--json --chat "项目 群(2)"')
    got = exporter.pull_wechat(chat_filter='装修" & del *')
    assert "del" not in ran[-1] and [c["username"] for c in got["chats"]] == ["a@chatroom"] and got["message_count"] == 2


def test_the_other_computer_may_only_know_the_command(monkeypatch):
    config.apply_answers({"wechat": {"enabled": True, "mode": "remote", "remote_host": "winbox"}})
    ran: list[str] = []

    def ssh(cmd, **kw):
        ran.append(cmd[-1])
        ok = cmd[-1].startswith("daily-pilot ")
        return subprocess.CompletedProcess(cmd, 0 if ok else 1, '{"ok": true, "chats": []}' if ok else "", "No module named daily_pilot")

    monkeypatch.setattr(exporter.subprocess, "run", ssh)
    assert exporter.pull_wechat(hours=3)["ok"] and len(ran) == 2


def test_a_terminal_that_may_not_look_is_no_fault_of_the_app(monkeypatch):
    monkeypatch.setattr(daemon, "hub_status", lambda: {"token_configured": True, "listening": True, "port": 1, "log_file": ""})
    monkeypatch.setattr(daemon, "_local_ping", lambda port: {"tools": [{"tool": "claude", "running": True, "can_send": True}]})
    monkeypatch.setattr(daemon, "permissions", lambda ask=False: {"ok": True})
    monkeypatch.setattr(apps, "find_apps", lambda: [apps.App("cherry", "Cherry Studio", "x")])
    monkeypatch.setattr("daily_pilot.hub.adapters.AnyAppAdapter.detect", lambda self: {"error": "没给权限", "code": "ax_not_trusted"})
    got = doctor._remote_control()
    assert got["level"] == "green" and "Cherry Studio" in got["summary"] and "以手机上显示的为准" in got["summary"]


def test_the_request_names_a_command_that_exists(monkeypatch, tmp_path):
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "daily-pilot.cmd").write_text("@echo off")
    monkeypatch.setattr(agent_tool, "REPO", tmp_path)
    monkeypatch.setattr(agent_tool.platform, "system", lambda: "Windows")
    assert "daily-pilot.cmd pc hub check cherry" in agent_tool.request_for(apps.App("cherry", "Cherry Studio", "x"), [])


# ---- small things that said something else than what was so

def test_a_tab_shows_what_needs_the_user_and_forgets_old_failures():
    hub = server.HubService(adapters={"claude": object(), "codex": object(), "gemini": object()}, token="t")
    now = int(time.time() * 1000)
    states = hub._summarize_tool_states({
        "claude": [{"status": "running"}, {"status": "waiting_user"}, {"status": "idle"}],
        "codex": [{"status": "error", "updated_ms": now - 3 * 86400_000}, {"status": "idle"}],
        "gemini": [{"status": "error", "updated_ms": now - 60_000}],
    })
    assert states == {"claude": "waiting_user", "codex": "idle", "gemini": "error"}


@pytest.mark.parametrize("window, activity, found", [
    ("  mCurrentFocus=null\n  mCurrentFocus=Window{e7 u0 app.demo/app.demo.MainActivity}", "", "app.demo"),
    ("  mCurrentFocus=Window{e7 u0 NotificationShade}", "    topResumedActivity=ActivityRecord{16 u0 com.x/.Main t61}", "com.x"),
    ("  mCurrentFocus=null", "  ResumedActivity: null", ""),
])
def test_the_app_in_front_is_found_on_phones_with_more_than_one_display(monkeypatch, window, activity, found):
    monkeypatch.setattr(control, "resolve_target_serial", lambda s=None: {"ok": True, "serial": "p:5555"})
    monkeypatch.setattr(control, "run_adb", lambda args, **k: subprocess.CompletedProcess(args, 0, window if args[2] == "window" else activity, ""))
    got = control.current_app()
    assert got["package"] == found and got["ok"] is bool(found)


def test_an_old_build_left_lying_around_does_not_replace_the_shipped_app(tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "REPO_ROOT", tmp_path)
    for d in ("dist", "prebuilt"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "a.apk").write_text(d)
    os.utime(tmp_path / "dist" / "a.apk", (1000, 1000))
    assert companion.find_bundled_artifact("a.apk", "out", "k")[1] == "bundled"
    os.utime(tmp_path / "dist" / "a.apk", (time.time() + 60, time.time() + 60))
    assert companion.find_bundled_artifact("a.apk", "out", "k")[1] == "local_build"


def test_the_display_is_switched_on_when_the_phone_is_about_to_look(monkeypatch):
    woke: list[int] = []
    monkeypatch.setattr(server.screen, "wake", lambda: woke.append(1) or True)
    hub = server.HubService(adapters={}, token="t")
    monkeypatch.setattr(server.platform, "system", lambda: "Darwin")
    assert hub.wake({})["ok"] and woke
    monkeypatch.setattr(server.ui_bridge, "wake", lambda: woke.append(2) or True)
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    assert hub.wake({}) == {"ok": True, "again_s": 60} and woke == [1, 2]  # there it stays on for as long as the phone says so


def test_stopping_the_hub_leaves_strangers_alone(tmp_path, monkeypatch):
    """The number in the file is from before the computer was restarted."""
    monkeypatch.setattr(daemon, "_plist_path", lambda: tmp_path / "none.plist")
    monkeypatch.setattr(daemon, "_port_open", lambda port: False)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        daemon._pid_file().write_text(str(other.pid), encoding="utf-8")
        daemon.stop_hub()
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_the_token_does_not_go_through_a_proxy(monkeypatch):
    got = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            got.append(self.headers.get("X-DailyPilot-Token"))
            self.send_response(502)
            self.end_headers()

        def log_message(self, *_a):
            pass

    s = http.server.HTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    for k in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setattr(daemon, "load_secrets", lambda: {"HUB_TOKEN": "x" * 20})
    assert daemon._ask(45999, "/hub/ping", timeout=2) is None and got == []
    s.shutdown()
    s.server_close()
