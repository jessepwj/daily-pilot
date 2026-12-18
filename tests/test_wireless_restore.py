from __future__ import annotations

import platform
import plistlib
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

from daily_pilot import scheduler
from daily_pilot.phone import adb as adb_mod
from daily_pilot.phone import control
from daily_pilot.record import collector


def test_find_adb_falls_back_to_local_bin_when_path_minimal(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    local_adb = fake_home / ".local" / "bin" / ("adb.exe" if platform.system() == "Windows" else "adb")
    local_adb.parent.mkdir(parents=True)
    local_adb.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(adb_mod, "bin_dir", lambda: tmp_path / "dp-bin")
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setattr(adb_mod.shutil, "which", lambda name: None)

    found = adb_mod.find_adb()
    assert found == str(local_adb)


def test_macos_scheduler_writes_env_path_and_adb_agent(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    local_adb = fake_home / ".local" / "bin" / "adb"
    local_adb.parent.mkdir(parents=True)
    local_adb.write_text("#!/bin/sh\n", encoding="utf-8")

    dp_home = tmp_path / "dp-home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(scheduler, "home_dir", lambda: dp_home)
    monkeypatch.setattr(scheduler.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(adb_mod, "find_adb", lambda: str(local_adb))
    monkeypatch.setattr(scheduler.os, "getuid", lambda: 501, raising=False)

    launchctl_calls: list[list[str]] = []

    def _fake_run(argv, **kwargs):
        launchctl_calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(scheduler.subprocess, "run", _fake_run)

    res = scheduler.install_scheduler(15)
    assert res["ok"] is True
    collect_plist = fake_home / "Library" / "LaunchAgents" / "app.dailypilot.collect.plist"
    adb_plist = fake_home / "Library" / "LaunchAgents" / "app.dailypilot.adb.plist"
    assert collect_plist.is_file()
    assert adb_plist.is_file()

    collect_data = plistlib.loads(collect_plist.read_bytes())
    assert str(local_adb.parent) in collect_data["EnvironmentVariables"]["PATH"]
    adb_data = plistlib.loads(adb_plist.read_bytes())
    assert adb_data["Label"] == "app.dailypilot.adb"
    assert adb_data["ProgramArguments"] == [str(local_adb), "start-server"]
    assert adb_data["RunAtLoad"] is True

    rm = scheduler.uninstall_scheduler()
    assert rm["ok"] is True
    assert not collect_plist.exists()
    assert not adb_plist.exists()
    assert any(cmd[:2] == ["launchctl", "bootout"] and "app.dailypilot.adb" in cmd[-1] for cmd in launchctl_calls)


def test_kickstart_macos_adb_server_uses_launchagent_and_bootstraps(tmp_path: Path, monkeypatch) -> None:
    fake_home = tmp_path / "home"
    agents_dir = fake_home / "Library" / "LaunchAgents"
    agents_dir.mkdir(parents=True)
    plist_file = agents_dir / "app.dailypilot.adb.plist"
    plist_file.write_text("<plist/>", encoding="utf-8")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(adb_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(adb_mod, "find_adb", lambda: "/usr/local/bin/adb")
    monkeypatch.setattr(adb_mod.os, "getuid", lambda: 501, raising=False)

    seen: list[list[str]] = []

    def _fake_run(argv, **kwargs):
        seen.append(list(argv))
        if argv[:2] == ["launchctl", "kickstart"] and sum(1 for c in seen if c[:2] == ["launchctl", "kickstart"]) == 1:
            return subprocess.CompletedProcess(argv, 113, "", "Could not find service")
        return subprocess.CompletedProcess(argv, 0, "", "")

    class _Sock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=0.15: _Sock())

    assert adb_mod.kickstart_macos_adb_server() is True
    assert ["/usr/local/bin/adb", "kill-server"] in seen
    assert ["launchctl", "bootstrap", "gui/501", str(plist_file)] in seen


def test_connect_registered_recovers_or_reports_local_network_block(monkeypatch) -> None:
    entry = {"lan_ip": "192.168.10.8", "tailscale_ip": "100.64.0.8", "brand_key": "xiaomi"}
    monkeypatch.setattr(adb_mod, "host_reachable", lambda host, port=5555, timeout=0.6: host == "192.168.10.8")

    # Case 1: LAN No route to host recovers after kickstart
    kick_count = {"n": 0}
    monkeypatch.setattr(adb_mod, "kickstart_macos_adb_server", lambda: kick_count.__setitem__("n", kick_count["n"] + 1) or True)

    def _fake_run_recover(args, timeout=6):
        if kick_count["n"] == 0:
            return SimpleNamespace(returncode=1, stdout="", stderr="failed to connect to '192.168.10.8:5555': No route to host")
        return SimpleNamespace(returncode=0, stdout="connected to 192.168.10.8:5555", stderr="")

    monkeypatch.setattr(adb_mod, "run_adb", _fake_run_recover)
    ok_res = adb_mod._connect_registered(entry)
    assert ok_res == {"ok": True, "serial": "192.168.10.8:5555", "transport": "lan"}
    assert kick_count["n"] == 1

    # Case 2: Persistent No route to host on reachable LAN returns ERR_ADB_LOCAL_NETWORK even when Tailscale also fails
    monkeypatch.setattr(adb_mod, "kickstart_macos_adb_server", lambda: False)
    monkeypatch.setattr(
        adb_mod,
        "run_adb",
        lambda args, timeout=6: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="failed to connect to '192.168.10.8:5555': No route to host" if "192.168.10.8" in str(args) else "timed out",
        ),
    )
    err_res = adb_mod._connect_registered(entry)
    assert err_res["ok"] is False
    assert err_res["code"] == "ERR_ADB_LOCAL_NETWORK"

    # Case 3: Kickstart succeeds -> retry reveals Connection refused -> ERR_WIRELESS_5555_LOST
    refused_kick = {"n": 0}
    monkeypatch.setattr(adb_mod, "kickstart_macos_adb_server", lambda: refused_kick.__setitem__("n", 1) or True)

    def _fake_run_refused(args, timeout=6):
        if "192.168.10.8" in str(args) and refused_kick["n"] == 0:
            return SimpleNamespace(returncode=1, stdout="", stderr="failed to connect to '192.168.10.8:5555': No route to host")
        return SimpleNamespace(returncode=1, stdout="", stderr="failed to connect to '192.168.10.8:5555': Connection refused")

    monkeypatch.setattr(adb_mod, "run_adb", _fake_run_refused)
    ref_res = adb_mod._connect_registered({"lan_ip": "192.168.10.8", "brand_key": "xiaomi"})
    assert ref_res["ok"] is False
    assert ref_res["code"] == "ERR_WIRELESS_5555_LOST"


def test_restore_wireless_prefers_lan_mdns_and_handles_local_network_block(monkeypatch) -> None:
    monkeypatch.setattr(
        control,
        "load_devices",
        lambda: {"default": "main", "devices": {"main": {"lan_ip": "192.168.10.8", "tailscale_ip": "100.64.0.8"}}},
    )
    monkeypatch.setattr(adb_mod, "host_reachable", lambda host, port=5555, timeout=0.6: host == "192.168.10.8")
    monkeypatch.setattr(control, "_discover_mdns_wireless_ports", lambda host: [42755] if host == "192.168.10.8" else [])
    monkeypatch.setattr(adb_mod, "kickstart_macos_adb_server", lambda: False)

    def _raise_refused(addr, timeout=0.6):
        raise ConnectionRefusedError()

    monkeypatch.setattr(control.socket, "create_connection", _raise_refused)

    calls: list[list[str]] = []

    def _fake_adb_ok(args, serial=None, timeout=10):
        calls.append(list(args))
        if args[0] == "connect":
            return SimpleNamespace(returncode=0, stdout=f"connected to {args[1]}", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(control, "run_adb", _fake_adb_ok)
    res = control.restore_wireless_after_reboot()
    assert res["ok"] is True
    assert res["discovered_port"] == 42755
    assert res["wireless_address"] == "192.168.10.8:5555"
    assert res["adb_wifi_closed"] is True

    # Persistent No route to host returns ERR_ADB_LOCAL_NETWORK
    monkeypatch.setattr(
        control,
        "run_adb",
        lambda args, serial=None, timeout=10: SimpleNamespace(
            returncode=1, stdout="", stderr="failed to connect to '192.168.10.8:42755': No route to host"
        ),
    )
    blocked = control.restore_wireless_after_reboot()
    assert blocked["ok"] is False
    assert blocked["code"] == "ERR_ADB_LOCAL_NETWORK"


def test_collector_propagates_err_adb_local_network(tmp_path: Path, monkeypatch) -> None:
    from daily_pilot import autoupdate, tiers
    from daily_pilot.phone import companion

    cfg = {
        "record": {"collect_pc_presence": False, "collect_phone": True, "collect_wechat": False},
        "phone": {"enabled": True},
        "wechat": {"enabled": False},
        "paths": {"data_dir": str(tmp_path)},
    }
    monkeypatch.setattr(autoupdate, "kick_from_schedule", lambda: None)
    monkeypatch.setattr(tiers, "full_active", lambda c: False)
    monkeypatch.setattr(collector, "_collection_config", lambda: cfg)
    monkeypatch.setattr(collector, "pull_companion_data", lambda: {"ok": False, "code": "ERR_WIRELESS_5555_LOST", "title": "lost"})
    monkeypatch.setattr(control, "restore_wireless_after_reboot", lambda: {"ok": False, "code": "ERR_ADB_LOCAL_NETWORK", "title": "blocked"})
    monkeypatch.setattr(companion, "heal_permissions", lambda: {"ok": True})
    monkeypatch.setattr(collector, "sync_todos", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(collector, "update_state", lambda **k: None)

    res = collector.run_collect_tick()
    assert res["sources"]["phone"]["ok"] is False
    assert res["sources"]["phone"]["code"] == "ERR_ADB_LOCAL_NETWORK"
