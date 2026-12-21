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
    state: dict[str, Any] = {"granted": set(), "calls": [], "refuse": False, "forwards": [], "next_port": 41234}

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
            new = state["next_port"]
            state["next_port"] += 1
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
    assert res == {"ok": True, "lost": ["android.permission.RECORD_AUDIO"], "granted_again": ["android.permission.RECORD_AUDIO"],
                   "still_missing": [], "left_alone": ["android.permission.READ_PHONE_STATE"],
                   "left_alone_new": ["android.permission.READ_PHONE_STATE"]}        # said once, not on every pull
    grants = [c for c in phone["calls"] if c[:3] == ["shell", "pm", "grant"]]
    assert grants == [["shell", "pm", "grant", "app.dailypilot.companion", "android.permission.RECORD_AUDIO"]]
    assert not any(c[:2] in (["shell", "appops"], ["shell", "cmd"]) for c in phone["calls"])   # no other settings redone
    phone["calls"].clear()
    assert companion.heal_permissions() == {"ok": True, "lost": [], "left_alone": ["android.permission.READ_PHONE_STATE"]}


def test_quiet_pulls_do_not_rewrite_the_state_and_each_phone_keeps_its_own(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_pilot.config as config

    companion.heal_permissions()
    companion.heal_permissions()            # sees what was granted back
    writes: list[dict[str, Any]] = []
    real = companion.update_state
    monkeypatch.setattr(companion, "update_state", lambda **kw: (writes.append(kw), real(**kw))[1])
    for _ in range(3):
        companion.heal_permissions()
    assert writes == []
    seen = config.load_state()["phone_permissions_seen"]
    assert isinstance(seen, dict) and len(seen) == 1 and "android.permission.RECORD_AUDIO" in next(iter(seen.values()))
    # another phone has seen nothing yet: the glasses permissions given on the first are not pushed onto it
    assert companion._seen_permissions("another") == set()


def test_a_phone_that_refuses_is_not_asked_again_every_pull(phone: dict[str, Any]) -> None:
    phone["refuse"] = True
    first = companion.heal_permissions()
    assert first["ok"] is False and first["still_missing"] == ["android.permission.RECORD_AUDIO"]
    phone["calls"].clear()
    again = companion.heal_permissions()
    assert again["skipped"] and not any(c[:3] == ["shell", "pm", "grant"] for c in phone["calls"])
    # granted by hand later: the next pull sees nothing missing, and the doctor stops saying so
    from daily_pilot.config import load_state

    phone["granted"].add("android.permission.RECORD_AUDIO")
    assert companion.heal_permissions()["lost"] == [] and load_state()["phone_permissions_heal"]["still_missing"] == []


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


def test_a_forward_that_stopped_passing_anything_is_made_again_and_the_old_ones_dropped(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    phone["forwards"] += [40000, 40001]                              # left from before the network changed
    monkeypatch.setattr(bridge, "_http_json", lambda host, port, *a, **kw: {"ok": True} if port == 41234 else (_ for _ in ()).throw(OSError("stale")))
    ep = bridge.resolve_bridge(allow_arp_scan=False)
    assert ep["ok"] and ep["port"] == 41234 and phone["forwards"] == [41234]


def test_forwards_do_not_pile_up_while_the_bridge_is_not_up(phone: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.config import update_state

    monkeypatch.setattr(bridge, "_http_json", lambda *a, **kw: (_ for _ in ()).throw(OSError("down")))
    update_state(bridge_last_kind="adb_forward")                     # it went through adb last time: tried first, and only once
    for _ in range(5):
        bridge._BRIDGE_CACHE.clear()
        phone["calls"].clear()
        assert bridge.resolve_bridge(allow_arp_scan=False)["ok"] is False
        assert sum(1 for c in phone["calls"] if c[:2] == ["forward", "tcp:0"]) == 1
        assert phone["forwards"] == []


def test_wireless_debugging_on_a_random_port_is_still_this_phone(monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_pilot.phone.adb as adb

    monkeypatch.setattr(adb, "_registered_serials", lambda: {"ABC123", "192.168.1.20:5555"})
    monkeypatch.setattr(adb, "_registered_hw_ids", lambda: {"ABC123"})
    monkeypatch.setattr(adb, "_hw_serial", lambda s: {"192.168.1.20:37123": "ABC123"}.get(s, "OTHER"))
    monkeypatch.setattr(adb, "_learn_address", lambda *a, **k: None)
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [{"serial": "192.168.1.99:5555", "state": "device"},
                                                                 {"serial": "192.168.1.20:37123", "state": "device"}])
    assert adb.connected_registered_serial() == "192.168.1.20:37123"
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [{"serial": "192.168.1.99:5555", "state": "device"}])
    assert adb.connected_registered_serial() == ""


def test_bridge_pull_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    downloaded: list[str] = []
    monkeypatch.setattr(bridge, "resolve_bridge", lambda **kw: {"ok": True, "host": "127.0.0.1", "port": 18765, "address": "127.0.0.1:18765", "token": "t" * 20})
    monkeypatch.setattr(bridge, "load_config", lambda: {"paths": {"data_dir": str(tmp_path / "data")}, "phone": {"pull_system_call_rec": True}})

    def fake_json(host, port, token, path, **kw):
        if path.startswith("/files?"):
            if "dir=timeline" in path:
                return {"ok": True, "entries": [{"path": "../../etc/passwd", "size": 10}, {"path": "timeline/ok.jsonl", "size": 5}]}
            return {"ok": True, "entries": []}
        if path == "/call_rec/list":
            return {"ok": True, "entries": [{"src": "../escape", "name": "a.m4a", "size": 10}, {"src": "phone", "name": "safe.m4a", "size": 10}]}
        return {"ok": True}

    def fake_dl(host, port, token, rel, local_file):
        downloaded.append(str(rel))
        return True

    def fake_open_direct(req, timeout=60.0):
        downloaded.append(f"call:{req.full_url}")

        class _Resp:
            def __init__(self):
                self._done = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def read(self, n=65536):
                if self._done:
                    return b""
                self._done = True
                return b"audio"

        return _Resp()

    monkeypatch.setattr(bridge, "_http_json", fake_json)
    monkeypatch.setattr(bridge, "_http_download", fake_dl)
    monkeypatch.setattr(bridge, "open_direct", fake_open_direct)

    res = bridge.bridge_pull(data_dir=tmp_path / "phone")
    assert res["ok"] is True
    assert "timeline/ok.jsonl" in downloaded
    assert any("src=phone" in d and "name=safe.m4a" in d for d in downloaded)
    assert not any(".." in d or "passwd" in d or "escape" in d for d in downloaded)


def test_pull_small_preserves_local_file_on_adb_disconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_pilot.record.retention as retention

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    base_dir = tmp_path / "phone"
    marks = base_dir / "todo" / "marks.jsonl"
    marks.parent.mkdir(parents=True)
    marks.write_text('{"id":"t1"}\n', encoding="utf-8")

    def fake_adb(args, serial=None, timeout=20.0, binary=False):
        if args[:2] == ["shell", "ls"]:
            return done("timeline\n")
        if args[:2] == ["shell", "test"]:
            if "marks.jsonl" in args[2] or "notes.jsonl" in args[2]:
                return subprocess.CompletedProcess([], 1, stdout="", stderr="device offline")
            return done("no\n")
        return done()

    monkeypatch.setattr(companion, "run_adb", fake_adb)
    monkeypatch.setattr(companion, "resolve_target_serial", lambda serial=None: {"ok": True, "serial": "phone:5555"})
    monkeypatch.setattr(companion, "load_config", lambda: {"phone": {"pull_system_call_rec": False}})
    monkeypatch.setattr(companion, "load_state", lambda: {"phone_pull_since": "2026-01-01T00:00:00+00:00"})
    monkeypatch.setattr(retention, "confirm_pulled_phone_files", lambda **kw: {"ok": True})

    res = companion.pull_companion_data(serial="phone:5555", data_dir=base_dir)
    assert res["ok"] is True
    assert marks.exists() and marks.read_text(encoding="utf-8") == '{"id":"t1"}\n'


def test_fastdev_run_plfd_command_retries_on_eof(monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_pilot.phone.fastdev as fd

    class _FakeProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    class _FakeSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def settimeout(self, t):
            pass

    recv_calls = {"n": 0}

    def fake_recv(sock):
        recv_calls["n"] += 1
        if recv_calls["n"] == 1:
            raise EOFError("not bound yet")
        if recv_calls["n"] == 2:
            return b"ok"
        return b"payload"

    monkeypatch.setattr(fd, "find_adb", lambda: "/tmp/adb")
    monkeypatch.setattr(fd, "run_adb", lambda *a, **kw: done("ok\n"))
    monkeypatch.setattr(fd.subprocess, "Popen", lambda *a, **kw: _FakeProc())
    monkeypatch.setattr(fd.socket, "create_connection", lambda *a, **kw: _FakeSock())
    monkeypatch.setattr(fd, "send_frame", lambda s, b: None)
    monkeypatch.setattr(fd, "recv_frame", fake_recv)
    monkeypatch.setattr(fd.time, "sleep", lambda s: None)

    out = fd._run_plfd_command("phone:5555", "ping")
    assert out == b"payload"
    assert recv_calls["n"] == 3


def test_unlock_pattern_cfg_ignores_non_resolution_keys() -> None:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine" / "scripts"))
    import unlock as eng_unlock

    assert eng_unlock.pattern_cfg({"note": {"y8": 1, "side": "right"}, "badxkey": {}}, 1220, 2712) is None
    res = eng_unlock.pattern_cfg({"note": "meta", "1080x2400": {"y8": 2000, "side": "right"}}, 1220, 2712)
    assert res == {"y8": round(2000 * 2712 / 2400), "side": "right"}
