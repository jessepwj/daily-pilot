"""The phone this computer was set up with is recognised however it is connected (cable, home Wi-Fi, Tailscale, a
random wireless-debugging port), by its own serial number when the address is new; and never mistaken for another
device on the same adb (an emulator, a second phone)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest


def done(out: str = "", rc: int = 0) -> subprocess.CompletedProcess[Any]:
    return subprocess.CompletedProcess([], rc, stdout=out, stderr="")


@pytest.fixture()
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    import daily_pilot.phone.adb as adb

    w: dict[str, Any] = {"online": [], "serialno": {}, "getprop_calls": []}

    def fake_run_adb(args: list[str], serial: str | None = None, timeout: float = 20.0, binary: bool = False):
        if args[:3] == ["shell", "getprop", "ro.serialno"]:
            w["getprop_calls"].append(serial)
            return done(w["serialno"].get(serial, "") + "\n")
        return done("")

    monkeypatch.setattr(adb, "run_adb", fake_run_adb)
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [{"serial": s, "state": "device"} for s in w["online"]])
    adb._HW_SERIALS.clear()
    w["adb"] = adb
    return w


def register(entry: dict[str, Any], alias: str = "main") -> None:
    from daily_pilot.config import save_devices

    save_devices({"default": alias, "devices": {alias: entry}})


def registered(alias: str = "main") -> dict[str, Any]:
    from daily_pilot.config import load_devices

    return load_devices()["devices"][alias]


def test_set_up_over_tailscale_now_on_the_home_wifi(world: dict[str, Any]) -> None:
    adb = world["adb"]
    register({"serial": "", "usb_serial": "", "lan_ip": "", "tailscale_ip": "100.74.1.2", "hw_serial": "PHONE1"})
    world["online"] = ["emulator-5554", "192.168.1.8:5555", "192.168.1.10:5555"]
    world["serialno"] = {"emulator-5554": "EMULATOR36X", "192.168.1.8:5555": "PHONE1", "192.168.1.10:5555": "PHONE2"}
    assert adb.connected_registered_serial() == "192.168.1.8:5555"
    assert registered()["lan_ip"] == "192.168.1.8"            # remembered: next time the address alone is enough
    world["getprop_calls"].clear()
    adb._HW_SERIALS.clear()
    assert adb.connected_registered_serial() == "192.168.1.8:5555"
    assert world["getprop_calls"] == []


def test_an_older_set_up_learns_the_serial_number_while_it_still_matches_by_address(world: dict[str, Any]) -> None:
    adb = world["adb"]
    register({"serial": "", "usb_serial": "", "lan_ip": "", "tailscale_ip": "100.74.1.2"})
    world["online"] = ["100.74.1.2:5555"]
    world["serialno"] = {"100.74.1.2:5555": "PHONE1"}
    assert adb.connected_registered_serial() == "100.74.1.2:5555"
    assert registered()["hw_serial"] == "PHONE1"
    # later at home, Tailscale down: the LAN connection is still this phone
    world["online"] = ["192.168.1.8:5555", "emulator-5554"]
    world["serialno"] = {"192.168.1.8:5555": "PHONE1", "emulator-5554": "EMULATOR36X"}
    adb._HW_SERIALS.clear()
    assert adb.connected_registered_serial() == "192.168.1.8:5555"


def test_on_a_cable_the_usb_serial_is_the_serial_number(world: dict[str, Any]) -> None:
    adb = world["adb"]
    register({"serial": "", "usb_serial": "", "lan_ip": "192.168.1.8", "tailscale_ip": "", "hw_serial": "c106193d"})
    world["online"] = ["c106193d", "emulator-5554"]
    world["serialno"] = {"c106193d": "c106193d", "emulator-5554": "EMULATOR36X"}
    assert adb.connected_registered_serial() == "c106193d"
    assert registered()["usb_serial"] == "c106193d"


def test_never_guesses_another_device(world: dict[str, Any]) -> None:
    adb = world["adb"]
    register({"serial": "", "usb_serial": "", "lan_ip": "", "tailscale_ip": "100.74.1.2", "hw_serial": "PHONE1"})
    world["online"] = ["192.168.1.10:5555"]                    # only someone else's phone is on adb
    world["serialno"] = {"192.168.1.10:5555": "PHONE2"}
    assert adb.connected_registered_serial() == ""
    world["serialno"] = {}                                    # and one that cannot be asked: still no guess
    adb._HW_SERIALS.clear()
    assert adb.connected_registered_serial() == ""
    assert "lan_ip" not in registered() or registered()["lan_ip"] == ""


def test_nothing_registered_uses_the_only_phone(world: dict[str, Any]) -> None:
    adb = world["adb"]
    world["online"] = ["c106193d"]
    assert adb.connected_registered_serial() == "c106193d"
    world["online"] = ["c106193d", "emulator-5554"]
    assert adb.connected_registered_serial() == ""


def test_several_devices_resolve_to_the_registered_phone(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    adb = world["adb"]
    monkeypatch.setattr(adb, "find_adb", lambda: "adb")
    monkeypatch.setattr(adb, "cleanup_offline_zombies", lambda: [])
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [
        {"serial": "emulator-5554", "state": "device", "transport": "usb"},
        {"serial": "192.168.1.8:5555", "state": "device", "transport": "wifi"}])
    register({"serial": "", "usb_serial": "", "lan_ip": "", "tailscale_ip": "100.74.1.2", "hw_serial": "PHONE1"})
    world["serialno"] = {"emulator-5554": "EMULATOR36X", "192.168.1.8:5555": "PHONE1"}
    assert adb.resolve_target_serial()["serial"] == "192.168.1.8:5555"


def test_a_probe_that_cannot_see_something_does_not_erase_it(world: dict[str, Any]) -> None:
    from daily_pilot.config import upsert_device

    register({"serial": "c106193d", "usb_serial": "c106193d", "lan_ip": "192.168.1.8", "tailscale_ip": "100.74.1.2",
              "bridge_token": "t" * 32})
    upsert_device("main", {"serial": "", "usb_serial": "", "lan_ip": "", "tailscale_ip": "100.74.1.3", "hw_serial": "c106193d"})
    e = registered()
    assert (e["serial"], e["usb_serial"], e["lan_ip"]) == ("c106193d", "c106193d", "192.168.1.8")
    assert e["tailscale_ip"] == "100.74.1.3" and e["hw_serial"] == "c106193d" and e["bridge_token"] == "t" * 32
    upsert_device("fresh", {"serial": "", "lan_ip": ""})          # a new entry still gets its (empty) keys
    from daily_pilot.config import load_devices

    assert json.loads(json.dumps(load_devices()["devices"]["fresh"])) == {"serial": "", "lan_ip": ""}


def test_probe_records_the_serial_number(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    adb = world["adb"]
    props = {"ro.serialno": "PHONE1", "ro.product.model": "2312CRAD3C", "ro.product.manufacturer": "Xiaomi",
             "ro.build.version.sdk": "36"}

    def fake_run_adb(args: list[str], serial: str | None = None, timeout: float = 20.0, binary: bool = False):
        if args[:2] == ["shell", "getprop"]:
            return done(props.get(args[2], "") + "\n")
        if args[:3] == ["shell", "ip", "-f"] and "wlan0" in args:
            return done("    inet 192.168.1.8/24 brd 192.168.1.255 scope global wlan0\n")
        return done("")

    monkeypatch.setattr(adb, "run_adb", fake_run_adb)
    info = adb.probe_device_info("192.168.1.8:5555")
    e = registered(info["alias"])
    assert e["hw_serial"] == "PHONE1" and e["lan_ip"] == "192.168.1.8" and e["serial"] == ""


@pytest.mark.parametrize("ids,expected", [
    (["PHONE1", "PHONE1"], "usb"),
    (["PHONE1", "PHONE2"], ""),
    (["PHONE1", "PHONE1", ""], ""),
    (["unknown", "unknown"], ""),
    (["0123456789abcdef", "0123456789abcdef"], ""),
])
def test_multiple_routes_only_count_as_one_phone_with_matching_hardware(world, ids, expected):
    world["online"] = ["usb", "wifi", "other"][:len(ids)]
    world["serialno"] = dict(zip(world["online"], ids))
    assert world["adb"].connected_registered_serial() == expected
