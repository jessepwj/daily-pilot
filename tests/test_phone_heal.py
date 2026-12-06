"""A restarted phone that took the app's permissions back is granted them again; a bridge the VPN cannot reach is
reached through adb (but never counts as reachable without adb)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from daily_pilot.phone import bridge, companion

DUMPSYS = """Packages:
  Package [app.dailypilot.companion] (abc):
    install permissions:
      android.permission.INTERNET: granted=false
    User 0: ceDataInode=1 installed=true
      runtime permissions:
        android.permission.RECORD_AUDIO: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.ACCESS_FINE_LOCATION: granted=true, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.READ_PHONE_STATE: granted=false, flags=[ USER_SET|USER_SENSITIVE_WHEN_GRANTED]
        android.permission.BLUETOOTH_SCAN: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.SOMETHING_ELSE: granted=false, flags=[ ]
    User 999: ceDataInode=0 installed=false
      runtime permissions:
        android.permission.ACTIVITY_RECOGNITION: granted=false, flags=[ USER_SENSITIVE_WHEN_GRANTED]
"""


def done(out: str = "", rc: int = 0) -> subprocess.CompletedProcess[Any]:
    return subprocess.CompletedProcess([], rc, stdout=out, stderr="" if rc == 0 else "SecurityException")


@pytest.fixture()
def phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    state: dict[str, Any] = {"granted": set(), "calls": [], "refuse": False, "forwards": []}

    def run_adb(args: list[str], serial: str | None = None, timeout: float = 20.0, binary: bool = False):
        state["calls"].append(args)
        if args[:3] == ["shell", "dumpsys", "package"]:
            text = DUMPSYS
            for p in state["granted"]:
                text = text.replace(f"{p}: granted=false", f"{p}: granted=true")
            return done(text)
        if args[:3] == ["shell", "pm", "grant"]:
            if state["refuse"]:
                return done(rc=1)
            state["granted"].add(args[4])
        if args == ["forward", "--list"]:
            return done("".join(f"phone:5555 tcp:{p} tcp:18765\r\n" for p in state["forwards"]))
        if args[:2] == ["forward", "tcp:0"]:
            new = 41234 + len(state["forwards"])
            state["forwards"].append(new)
            return done(f"{new}\n")
        if args[:2] == ["forward", "--remove"]:
            state["forwards"].remove(int(args[2][4:]))
        return done()

    import daily_pilot.phone.adb as adb

    monkeypatch.setattr(companion, "run_adb", run_adb)
    monkeypatch.setattr(bridge, "run_adb", run_adb)
    monkeypatch.setattr(adb, "connected_registered_serial", lambda: "phone:5555")
    monkeypatch.setattr(bridge, "_default_device_entry", lambda: ("main", {"tailscale_ip": "100.1.2.3", "bridge_token": "t" * 20, "bridge_port": 18765}))
    bridge._BRIDGE_CACHE.clear()
    return state


def test_what_a_restart_took_back_is_granted_again_and_nothing_else(phone: dict[str, Any]) -> None:
    # READ_PHONE_STATE was turned off by the person (USER_SET); BLUETOOTH_SCAN was never seen granted; user 999 is not ours
    assert companion.lost_permissions("phone:5555") == ["android.permission.RECORD_AUDIO"]
    res = companion.heal_permissions()
    assert res == {"ok": True, "lost": ["android.permission.RECORD_AUDIO"], "granted_again": ["android.permission.RECORD_AUDIO"], "still_missing": []}
    grants = [c for c in phone["calls"] if c[:3] == ["shell", "pm", "grant"]]
    assert grants == [["shell", "pm", "grant", "app.dailypilot.companion", "android.permission.RECORD_AUDIO"]]
    assert not any(c[:2] in (["shell", "appops"], ["shell", "cmd"]) for c in phone["calls"])   # no other settings redone
    phone["calls"].clear()
    assert companion.heal_permissions() == {"ok": True, "lost": []}


def test_a_phone_that_refuses_is_not_asked_again_every_pull(phone: dict[str, Any]) -> None:
    phone["refuse"] = True
    first = companion.heal_permissions()
    assert first["ok"] is False and first["still_missing"] == ["android.permission.RECORD_AUDIO"]
    phone["calls"].clear()
    again = companion.heal_permissions()
    assert again["skipped"] and not any(c[:3] == ["shell", "pm", "grant"] for c in phone["calls"])


def test_glasses_permissions_come_back_only_where_they_were_given_before(phone: dict[str, Any]) -> None:
    from daily_pilot.config import update_state

    update_state(phone_permissions_seen=["android.permission.BLUETOOTH_SCAN"])
    assert companion.lost_permissions("phone:5555") == ["android.permission.BLUETOOTH_SCAN", "android.permission.RECORD_AUDIO"]


def test_the_bridge_is_reached_through_adb_when_its_address_is_not(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    tried: list[tuple[str, int]] = []

    def http_json(host: str, port: int, token: str, path: str, **kw: Any) -> dict[str, Any]:
        tried.append((host, port))
        if host == "127.0.0.1" and port in phone["forwards"]:
            return {"ok": True}
        raise OSError("no route")

    monkeypatch.setattr(bridge, "_http_json", http_json)
    ep = bridge.resolve_bridge(allow_arp_scan=False)
    assert ep["ok"] and ep["kind"] == "adb_forward" and (ep["host"], ep["port"]) == ("127.0.0.1", 41234)
    assert tried == [("100.1.2.3", 18765), ("127.0.0.1", 41234)]
    # the same process: from the cache, nothing probed again
    tried.clear()
    assert bridge.resolve_bridge(allow_arp_scan=False)["port"] == 41234 and tried == []
    # a later process: the forward is tried first, not the address that did not answer
    bridge._BRIDGE_CACHE.clear()
    assert bridge.resolve_bridge(allow_arp_scan=False)["port"] == 41234 and tried == [("127.0.0.1", 41234)]
    # the wireless check does not count adb
    bridge._BRIDGE_CACHE.clear()
    assert bridge.bridge_ping()["ok"] is False


def test_a_forward_that_stopped_passing_anything_is_made_again_and_only_then_dropped(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    phone["forwards"].append(40000)                                  # left from before the network changed
    monkeypatch.setattr(bridge, "_http_json", lambda host, port, *a, **kw: {"ok": True} if port == 41235 else (_ for _ in ()).throw(OSError("stale")))
    ep = bridge.resolve_bridge(allow_arp_scan=False)
    assert ep["ok"] and ep["port"] == 41235 and phone["forwards"] == [41235]


def test_a_new_forward_to_a_bridge_that_is_not_up_is_not_made_twice(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bridge, "_http_json", lambda *a, **kw: (_ for _ in ()).throw(OSError("down")))
    assert bridge.resolve_bridge(allow_arp_scan=False)["ok"] is False
    assert sum(1 for c in phone["calls"] if c[:2] == ["forward", "tcp:0"]) == 1
