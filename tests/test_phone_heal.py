"""A restarted phone that took the app's permissions back is granted them again; a bridge the VPN cannot reach is
reached through adb."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from daily_pilot.phone import bridge, companion

DUMPSYS = """Packages:
  Package [app.dailypilot.companion] (abc):
    User 0: ceDataInode=1 installed=true
      runtime permissions:
        android.permission.RECORD_AUDIO: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.ACCESS_FINE_LOCATION: granted=true, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.BLUETOOTH_SCAN: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.SOMETHING_ELSE: granted=false, flags=[ ]
    User 999: ceDataInode=0 installed=false
      runtime permissions:
        android.permission.READ_PHONE_STATE: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
"""


def done(out: str = "", rc: int = 0) -> subprocess.CompletedProcess[Any]:
    return subprocess.CompletedProcess([], rc, stdout=out, stderr="")


@pytest.fixture()
def phone(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"granted": set(), "calls": []}

    def run_adb(args: list[str], serial: str | None = None, timeout: float = 20.0, binary: bool = False):
        state["calls"].append(args)
        if args[:3] == ["shell", "dumpsys", "package"]:
            text = DUMPSYS
            for p in state["granted"]:
                text = text.replace(f"{p}: granted=false", f"{p}: granted=true")
            return done(text)
        if args[:3] == ["shell", "pm", "grant"]:
            state["granted"].add(args[4])
        if args[:1] == ["forward"]:
            return done("" if args[1] == "--list" else "41234\n")
        return done()

    monkeypatch.setattr(companion, "run_adb", run_adb)
    monkeypatch.setattr(companion, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": "phone:5555"})
    monkeypatch.setattr(companion, "probe_device_info", lambda serial: {"brand_key": "generic"})
    monkeypatch.setattr(companion, "load_config", lambda: {"phone": {}})
    import daily_pilot.phone.adb as adb

    monkeypatch.setattr(adb, "run_adb", run_adb)
    monkeypatch.setattr(adb, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": "phone:5555"})
    return state


def test_lost_permissions_of_the_main_user_are_granted_again(phone: dict[str, Any]) -> None:
    assert companion.lost_permissions("phone:5555") == ["android.permission.BLUETOOTH_SCAN", "android.permission.RECORD_AUDIO"]
    res = companion.heal_permissions()
    assert res["ok"] and res["lost"] == res["granted_again"] and res["still_missing"] == []
    # a second look finds nothing to do and grants nothing
    phone["calls"].clear()
    assert companion.heal_permissions() == {"ok": True, "lost": []}
    assert not any(c[:3] == ["shell", "pm", "grant"] for c in phone["calls"])


def test_the_bridge_is_reached_through_adb_when_its_address_is_not(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bridge, "_default_device_entry", lambda: ("main", {"tailscale_ip": "100.1.2.3", "bridge_token": "t" * 20, "bridge_port": 18765}))
    tried: list[tuple[str, int]] = []

    def http_json(host: str, port: int, token: str, path: str, **kw: Any) -> dict[str, Any]:
        tried.append((host, port))
        if host == "127.0.0.1" and port == 41234:
            return {"ok": True, "version": "1.6.1"}
        raise OSError("no route")

    monkeypatch.setattr(bridge, "_http_json", http_json)
    ep = bridge.resolve_bridge(use_cache=False, allow_arp_scan=False)
    assert ep["ok"] and ep["kind"] == "adb_forward" and (ep["host"], ep["port"]) == ("127.0.0.1", 41234)
    assert tried == [("100.1.2.3", 18765), ("127.0.0.1", 41234)]
    assert ["forward", "tcp:0", "tcp:18765"] in phone["calls"]


def test_a_forward_that_stopped_passing_anything_is_made_again(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bridge, "_default_device_entry", lambda: ("main", {"tailscale_ip": "100.1.2.3", "bridge_token": "t" * 20, "bridge_port": 18765}))
    import daily_pilot.phone.adb as adb

    real = adb.run_adb

    def run_adb(args: list[str], serial: str | None = None, timeout: float = 20.0, binary: bool = False):
        if args == ["forward", "--list"]:
            phone["calls"].append(args)
            return done("phone:5555 tcp:40000 tcp:18765\n")
        return real(args, serial=serial, timeout=timeout, binary=binary)

    monkeypatch.setattr(adb, "run_adb", run_adb)
    monkeypatch.setattr(bridge, "_http_json", lambda host, port, *a, **kw: {"ok": True} if port == 41234 else (_ for _ in ()).throw(OSError("stale")))
    ep = bridge.resolve_bridge(use_cache=False, allow_arp_scan=False)
    assert ep["ok"] and ep["port"] == 41234
    assert ["forward", "--remove", "tcp:40000"] in phone["calls"]
