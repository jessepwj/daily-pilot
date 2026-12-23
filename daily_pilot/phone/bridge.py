"""Zero-daemon LAN / Tailscale wireless bridge to Daily Pilot Android Companion (PcBridge + PilotA11y).

When ADB 5555 is unavailable (e.g. Huawei/Honor EMUI kills adbd on USB unplug, or Android 8-10
reboots without Android 11+ wireless debugging), Daily Pilot transparently falls back to this
token-authenticated private-network bridge for BOTH data sync AND AccessibilityService screen control.
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import APP_PACKAGE
from daily_pilot.config import home_dir, load_config, load_devices, upsert_device
from daily_pilot.phone.adb import probe_device_info, resolve_target_serial, run_adb
from daily_pilot.phone.ocr import run_ocr

DEFAULT_BRIDGE_PORT = 18765
A11Y_COMPONENT = f"{APP_PACKAGE}/{APP_PACKAGE}.PilotA11y"
_BRIDGE_CACHE: dict[str, Any] = {"ts": 0.0, "ep": None}


# The phone is on the same network or the same tailnet, so these requests must go straight to it. Left to
# urllib's defaults, a system proxy (Clash and the like, very common where this is used) or an exported
# `http_proxy` gets the request instead and answers 502 for an address only this computer can reach.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def open_direct(req: urllib.request.Request, timeout: float):
    """`urllib.request.urlopen` for the phone's bridge: never through a proxy."""
    return _DIRECT.open(req, timeout=timeout)


def _default_device_entry() -> tuple[str, dict[str, Any]]:
    reg = load_devices()
    alias = str(reg.get("default", "") or "")
    devs = reg.get("devices", {}) if isinstance(reg.get("devices"), dict) else {}
    if alias and alias in devs and isinstance(devs[alias], dict):
        return alias, devs[alias]
    for k, v in devs.items():
        if isinstance(v, dict):
            return str(k), v
    return "", {}


def _forwards(serial: str, port: int) -> list[int]:
    """Local ports of every adb forward from this computer to `port` on that phone."""
    listed = run_adb(["forward", "--list"], timeout=5)
    out: list[int] = []
    for line in (listed.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == serial and parts[2] == f"tcp:{port}" and parts[1].startswith("tcp:") and parts[1][4:].isdigit():
            out.append(int(parts[1][4:]))
    return out


def _drop_forward(serial: str, local: int) -> None:
    try:
        run_adb(["forward", "--remove", f"tcp:{local}"], serial=serial, timeout=5)
    except Exception:
        pass


def _last_kind() -> str:
    try:
        from daily_pilot.config import load_state

        return str(load_state().get("bridge_last_kind") or "")
    except Exception:
        return ""


def _remember_kind(kind: str) -> None:
    try:
        from daily_pilot.config import load_state, update_state

        if load_state().get("bridge_last_kind") != kind:
            update_state(bridge_last_kind=kind)
    except Exception:
        pass


def _via_adb_forward(alias: str, port: int, token: str, timeout: float) -> dict[str, Any] | None:
    """The bridge through an adb forward on this computer's own phone, or None. An existing forward is used when it
    answers; otherwise one new forward is tried (a forward left from before the phone's network changed can stop
    passing anything). At most one forward is left behind, and none when the bridge does not answer at all."""
    from daily_pilot.phone.adb import connected_registered_serial

    try:
        serial = connected_registered_serial()
        if not serial:
            return None
        existing = _forwards(serial, port)
    except Exception:
        return None

    def answers(local: int) -> dict[str, Any]:
        try:
            ping = _http_json("127.0.0.1", local, token, "/ping", timeout=max(timeout, 3.0))
            return ping if ping.get("ok") else {}
        except Exception:
            return {}

    use, ping = 0, {}
    if existing:
        ping = answers(existing[0])
        if ping:
            use = existing[0]
    if not use:
        try:
            made = run_adb(["forward", "tcp:0", f"tcp:{port}"], serial=serial, timeout=8)
            lines = [ln.strip() for ln in (made.stdout or "").splitlines() if ln.strip()]
            new = int(lines[-1]) if lines and lines[-1].isdigit() else 0
        except Exception:
            new = 0
        if new:
            ping = answers(new)
            if ping:
                use = new
            else:
                _drop_forward(serial, new)
    for local in existing:
        if local != use:
            _drop_forward(serial, local)
    if not use:
        return None
    ep = {"ok": True, "alias": alias, "host": "127.0.0.1", "port": use, "bridge_port": port, "token": token,
          "kind": "adb_forward", "transport": "companion_bridge", "address": f"bridge://127.0.0.1:{use}", "ping": ping}
    _BRIDGE_CACHE["ts"] = time.time()
    _BRIDGE_CACHE["ep"] = ep
    _remember_kind("adb_forward")
    return ep


def _http_json(
    host: str,
    port: int,
    token: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    url = f"http://{host}:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-DailyPilot-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with open_direct(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {"ok": True, "data": obj}


def _http_download(host: str, port: int, token: str, rel_path: str, dest: Path, timeout: float = 60.0) -> bool:
    q = urllib.parse.urlencode({"path": rel_path})
    url = f"http://{host}:{port}/file?{q}"
    req = urllib.request.Request(url, headers={"X-DailyPilot-Token": token}, method="GET")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with open_direct(req, timeout=timeout) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        tmp.replace(dest)
        return True
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        return False


def _arp_lan_candidates() -> list[str]:
    """Read local ARP neighbors for fast DHCP IP rediscovery if the phone changed LAN IP."""
    try:
        proc = subprocess.run(["arp", "-a"], capture_output=True, text=True, errors="replace", timeout=4)
        ips = re.findall(r"\b(?:192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b", proc.stdout)
        seen: set[str] = set()
        out: list[str] = []
        for ip in ips:
            if ip.endswith(".255") or ip.endswith(".0") or ip in seen:
                continue
            seen.add(ip)
            out.append(ip)
        return out[:48]
    except Exception:
        return []


def resolve_bridge(timeout: float = 1.8, allow_arp_scan: bool = True, use_cache: bool = True,
                   allow_adb_forward: bool = True) -> dict[str, Any]:
    """Where the phone's bridge answers. `allow_adb_forward=False` for checks that ask whether the phone can be
    reached without adb (pairing, `verify --require-wireless`): there an adb forward must not count."""
    alias, entry = _default_device_entry()
    token = str(entry.get("bridge_token", "") or "").strip()
    port = int(entry.get("bridge_port", DEFAULT_BRIDGE_PORT) or DEFAULT_BRIDGE_PORT)
    if len(token) < 16:
        return {
            "ok": False,
            "code": "ERR_BRIDGE_UNPAIRED",
            "error": "尚未配对免 ADB 无线桥接（请插一次 USB 线运行 `daily-pilot phone setup` 或 `daily-pilot phone wireless` 完成自动配对）",
        }

    cached = _BRIDGE_CACHE.get("ep")
    if (
        use_cache
        and isinstance(cached, dict)
        and (time.time() - float(_BRIDGE_CACHE.get("ts", 0.0))) < 25.0
        and cached.get("token") == token
        and cached.get("bridge_port", cached.get("port")) == port
        and (allow_adb_forward or cached.get("kind") != "adb_forward")
    ):
        return cached

    candidates: list[tuple[str, str]] = []
    if entry.get("lan_ip"):
        candidates.append(("lan", str(entry["lan_ip"])))
    if entry.get("tailscale_ip"):
        candidates.append(("tailscale", str(entry["tailscale_ip"])))

    forward_tried = False
    if allow_adb_forward and _last_kind() == "adb_forward":      # the addresses did not answer last time: don't wait on them first
        forward_tried = True
        ep = _via_adb_forward(alias, port, token, timeout)
        if ep:
            return ep

    for kind, host in candidates:
        try:
            ping = _http_json(host, port, token, "/ping", timeout=timeout)
            if ping.get("ok"):
                ep = {
                    "ok": True,
                    "alias": alias,
                    "host": host,
                    "port": port,
                    "token": token,
                    "kind": kind,
                    "transport": "companion_bridge",
                    "address": f"bridge://{host}:{port}",
                    "ping": ping,
                }
                _BRIDGE_CACHE["ts"] = time.time()
                _BRIDGE_CACHE["ep"] = ep
                _remember_kind(kind)
                return ep
        except Exception:
            continue

    # The phone answers adb but not the bridge's own address: for example the app is excluded from a VPN such as
    # Tailscale (app split tunneling, needed for the glasses' hotspot), so connections over the VPN never reach it.
    # adb itself is a system service the exclusion does not touch: reach the bridge through an adb port forward.
    if allow_adb_forward and not forward_tried:
        ep = _via_adb_forward(alias, port, token, timeout)
        if ep:
            return ep

    if allow_arp_scan:
        tried = {h for _, h in candidates}
        arp_ips = [ip for ip in _arp_lan_candidates() if ip not in tried]

        def _probe(ip: str) -> tuple[str, dict[str, Any]] | None:
            try:
                p = _http_json(ip, port, token, "/ping", timeout=0.45)
                if p.get("ok"):
                    return ip, p
            except Exception:
                return None
            return None

        if arp_ips:
            with concurrent.futures.ThreadPoolExecutor(max_workers=24) as ex:
                for hit in ex.map(_probe, arp_ips):
                    if hit is not None:
                        new_ip, ping = hit
                        if alias:
                            upsert_device(alias, {"lan_ip": new_ip}, make_default=True)
                        res = {
                            "ok": True,
                            "alias": alias,
                            "host": new_ip,
                            "port": port,
                            "token": token,
                            "kind": "lan_rediscovered",
                            "transport": "companion_bridge",
                            "address": f"bridge://{new_ip}:{port}",
                            "ping": ping,
                        }
                        _BRIDGE_CACHE["ts"] = time.time()
                        _BRIDGE_CACHE["ep"] = res
                        _remember_kind("lan")
                        return res

    return {
        "ok": False,
        "code": "ERR_BRIDGE_UNREACHABLE",
        "error": f"免 ADB 无线桥接暂不可达（已尝试 {[h for _, h in candidates]}:{port}{'，以及经 adb 转发' if allow_adb_forward else ''}）。请确认手机与电脑同 Wi-Fi（或已开 Tailscale）且 Daily Pilot 在后台运行。",
    }


def enable_a11y_via_adb(serial: str) -> dict[str, Any]:
    """Non-destructively append Daily Pilot PilotA11y to Android enabled_accessibility_services."""
    cur = run_adb(["shell", "settings", "get", "secure", "enabled_accessibility_services"], serial=serial, timeout=8)
    raw = (cur.stdout or "").strip()
    if raw in ("null", "None"):
        raw = ""
    parts = [p.strip() for p in raw.split(":") if p.strip()]
    if A11Y_COMPONENT not in parts:
        parts.append(A11Y_COMPONENT)
    joined = ":".join(parts)
    p1 = run_adb(["shell", "settings", "put", "secure", "enabled_accessibility_services", joined], serial=serial, timeout=8)
    p2 = run_adb(["shell", "settings", "put", "secure", "accessibility_enabled", "1"], serial=serial, timeout=8)
    return {
        "ok": p1.returncode == 0 and p2.returncode == 0,
        "component": A11Y_COMPONENT,
        "services": joined,
    }


def pair_bridge_via_adb(serial: str | None = None, port: int = DEFAULT_BRIDGE_PORT) -> dict[str, Any]:
    """One-time USB/ADB pairing: write 32-char token to companion, start service, enable PilotA11y, verify ping."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    info = probe_device_info(dev_serial)
    alias = info.get("alias", "android_phone")

    reg = load_devices()
    existing = reg.get("devices", {}).get(alias, {}) if isinstance(reg.get("devices"), dict) else {}
    from daily_pilot.phone.companion import ctl_call

    # The phone has one password for all computers. What is on the phone counts, whatever this computer remembers:
    # writing another one would cut off the computer that was paired before.
    cur = ctl_call("get_config", serial=dev_serial, allow_bridge_fallback=False)
    cfg = (cur.get("data") or {}).get("config") if isinstance(cur.get("data"), dict) else None
    token = str((cfg or {}).get("bridge_token") or "").strip()
    if len(token) < 32:
        token = str(existing.get("bridge_token", "") or "").strip()
    if len(token) < 32:
        token = secrets.token_hex(16)

    # Start CamService so PcBridge binds immediately
    pkg = load_config().get("phone", {}).get("app_package", APP_PACKAGE)
    run_adb(["shell", "am", "start-foreground-service", "-n", f"{pkg}/{pkg}.CamService"], serial=dev_serial, timeout=8)
    run_adb(["shell", "am", "startservice", "-n", f"{pkg}/{pkg}.CamService"], serial=dev_serial, timeout=8)

    # Write bridge_token + bridge_port into companion config via Ctl (triggers PcBridge.sync immediately)
    cfg_res = ctl_call("set_config", payload={"bridge_token": token, "bridge_port": int(port)}, serial=dev_serial, allow_bridge_fallback=False)
    a11y_res = enable_a11y_via_adb(dev_serial)

    upsert_device(
        alias,
        {
            "bridge_token": token,
            "bridge_port": int(port),
            "lan_ip": info.get("lan_ip") or existing.get("lan_ip", ""),
            "tailscale_ip": info.get("tailscale_ip") or existing.get("tailscale_ip", ""),
        },
        make_default=True,
    )

    # Wait briefly for ServerSocket + PilotA11y to bind, then verify live over LAN/Tailscale
    time.sleep(1.2)
    live = resolve_bridge(timeout=2.0, allow_arp_scan=False, use_cache=False, allow_adb_forward=False)
    return {
        "ok": bool(cfg_res.get("ok") and live.get("ok")),
        "paired": bool(cfg_res.get("ok")),
        "live": bool(live.get("ok")),
        "address": live.get("address", ""),
        "a11y_enabled": bool(a11y_res.get("ok")),
        "a11y_ready": bool((live.get("ping") or {}).get("a11y_ready", False)),
        "ping": live.get("ping"),
        "error": "" if live.get("ok") else (live.get("error") or cfg_res.get("error", "")),
    }


def bridge_ping() -> dict[str, Any]:
    """Whether the phone's bridge answers without adb (an adb forward does not count: this is the wireless check)."""
    return resolve_bridge(timeout=2.0, allow_arp_scan=True, allow_adb_forward=False)


def bridge_get_json(path: str, timeout: float = 8.0, allow_adb_forward: bool = True) -> dict[str, Any]:
    """Generic GET helper over the authenticated LAN/Tailscale companion bridge."""
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True, allow_adb_forward=allow_adb_forward)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(ep["host"], ep["port"], ep["token"], path, method="GET", timeout=timeout)
        res.setdefault("transport", "companion_bridge")
        res.setdefault("address", ep["address"])
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_post_json(path: str, body: dict[str, Any], timeout: float = 10.0, allow_adb_forward: bool = True) -> dict[str, Any]:
    """Generic POST JSON helper over the authenticated LAN/Tailscale companion bridge."""
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True, allow_adb_forward=allow_adb_forward)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(ep["host"], ep["port"], ep["token"], path, method="POST", body=body, timeout=timeout)
        res.setdefault("transport", "companion_bridge")
        res.setdefault("address", ep["address"])
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_ctl(method: str, payload: dict[str, Any] | None = None, raw_arg: str | None = None) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    arg_val: str | None = raw_arg
    if arg_val is None and payload is not None:
        b64 = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
        arg_val = f"b64:{b64}"
    try:
        data = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/ctl",
            method="POST",
            body={"method": method, "arg": arg_val},
            timeout=15.0,
        )
        return {
            "ok": bool(data.get("ok", True)),
            "transport": "companion_bridge",
            "address": ep["address"],
            "data": data,
        }
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_look(with_ocr: bool = True) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/a11y/look",
            method="POST",
            body={"screenshot": True},
            timeout=12.0,
        )
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}

    if not res.get("ok"):
        return res

    shot_path = ""
    ocr_rows: list[dict[str, Any]] = []
    ocr_engine = "skipped"
    b64_img = res.get("screenshot_jpeg_b64")
    if isinstance(b64_img, str) and len(b64_img) > 200:
        shots = home_dir() / "shots"
        shots.mkdir(parents=True, exist_ok=True)
        out_jpg = shots / "latest.jpg"
        out_jpg.write_bytes(base64.b64decode(b64_img))
        shot_path = str(out_jpg)
        if with_ocr:
            ocr_res = run_ocr(shot_path)
            ocr_rows = ocr_res.get("rows", [])
            ocr_engine = ocr_res.get("engine", "none")

    raw_nodes = res.get("ui_nodes") if isinstance(res.get("ui_nodes"), list) else []
    elements = [
        {
            "text": n.get("text", ""),
            "desc": n.get("desc", ""),
            "label": n.get("text") or n.get("desc") or "",
            "clickable": bool(n.get("clickable", False)),
            "cx": int(n.get("cx", 0)),
            "cy": int(n.get("cy", 0)),
            "bounds": n.get("bounds", []),
        }
        for n in raw_nodes
        if isinstance(n, dict)
    ]

    return {
        "ok": True,
        "serial": ep["address"],
        "transport": "companion_bridge",
        "screen_on": bool(res.get("screen_on", True)),
        "screenshot": shot_path,
        "tree_count": len(elements),
        "elements": elements[:80],
        "ocr_engine": ocr_engine,
        "ocr_rows": ocr_rows[:80],
    }


def bridge_tap(x: int | None = None, y: int | None = None, text: str | None = None) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    body: dict[str, Any] = {"text": text} if text else {"x": int(x or 0), "y": int(y or 0)}
    try:
        res = _http_json(ep["host"], ep["port"], ep["token"], "/a11y/tap", method="POST", body=body, timeout=10.0)
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/a11y/swipe",
            method="POST",
            body={"x1": x1, "y1": y1, "x2": x2, "y2": y2, "ms": duration_ms},
            timeout=10.0,
        )
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_type(text: str) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/a11y/type",
            method="POST",
            body={"text": text},
            timeout=10.0,
        )
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_key(key: str) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/a11y/key",
            method="POST",
            body={"key": key},
            timeout=10.0,
        )
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_long_press(x: int, y: int, duration_ms: int = 800) -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/a11y/long-press",
            method="POST",
            body={"x": int(x), "y": int(y), "ms": int(duration_ms)},
            timeout=10.0,
        )
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_open_app(package: str = "", url: str = "") -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        res = _http_json(
            ep["host"],
            ep["port"],
            ep["token"],
            "/app/open",
            method="POST",
            body={"package": package, "url": url},
            timeout=10.0,
        )
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_list_apps(query: str = "") -> dict[str, Any]:
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    try:
        qs = f"?{urllib.parse.urlencode({'query': query})}" if query else ""
        res = _http_json(ep["host"], ep["port"], ep["token"], f"/app/list{qs}", method="GET", timeout=12.0)
        res.setdefault("serial", ep["address"])
        res.setdefault("transport", "companion_bridge")
        return res
    except Exception as exc:
        return {"ok": False, "transport": "companion_bridge", "error": str(exc)}


def bridge_update_status() -> dict[str, Any]:
    """What the phone's app says about its own update (`update_status`): the version it runs now and the state of the
    last update it was handed (installed / installing / pending_user = the system waits for a tap / failed / rejected)."""
    res = bridge_ctl("update_status")
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    if not res.get("ok") or not data:
        return {"ok": False, "error": str(res.get("error") or "手机没有回应")}
    upd = data.get("update") if isinstance(data.get("update"), dict) else {}
    return {"ok": True, "installed_name": str(data.get("installed_name") or ""), "state": str(upd.get("state") or ""),
            "reason": str(upd.get("reason") or ""), "to_name": str(upd.get("to_name") or ""),
            "silent_allowed": data.get("silent_allowed")}       # False = the system refused an install without a tap, the app asks the person from now on


def bridge_wait_update(expected: str, seconds: float = 25.0, step: float = 2.0) -> dict[str, Any]:
    """After an APK was handed to the phone: wait until it is installed, or the system asks for a tap, or it failed.
    `outcome`: installed / needs_tap / failed / unknown (no answer yet). While the app restarts itself the bridge does not
    answer for a few seconds; that is not a failure."""
    deadline = time.time() + max(0.0, seconds)
    last: dict[str, Any] = {"ok": False}
    while True:
        st = bridge_update_status()
        if st.get("ok"):
            last = st
            if expected and st["installed_name"] == expected:
                return {"outcome": "installed", **st}
            if st["to_name"] in ("", expected):
                if st["state"] == "pending_user":
                    return {"outcome": "needs_tap", **st}
                if st["state"] in ("failed", "rejected"):
                    return {"outcome": "failed", **st}
        if time.time() >= deadline:
            break
        time.sleep(step)
    return {"outcome": "unknown", **last}


def bridge_push_apk(apk_path: str | Path, expected_version: str = "", wait_seconds: float = 25.0) -> dict[str, Any]:
    """Wirelessly push a signed companion APK over LAN/Tailscale Bridge and invoke Android PackageInstaller self-update.
    `ok`/`pushed` only say it was handed to the phone's installer. With `expected_version`, this also waits for the
    answer: `outcome` installed / needs_tap (the system wants a tap on the phone: a notice "Daily Pilot 新版已准备好"
    or a confirm box) / failed / unknown, and `installed` says whether the new version is really there."""
    p = Path(apk_path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"APK 文件不存在：{p}"}
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    data = p.read_bytes()
    url = f"http://{ep['host']}:{ep['port']}/update/upload"
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "X-DailyPilot-Token": ep["token"],
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)),
        },
        method="POST",
    )
    try:
        with open_direct(req, timeout=45.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            obj = json.loads(raw)
        ok = bool(isinstance(obj, dict) and obj.get("ok"))
        out: dict[str, Any] = {
            "ok": ok,
            "pushed": ok,
            "transport": "companion_bridge",
            "address": ep["address"],
            "apk": str(p),
            "updater": obj,
        }
        if not ok:
            return out
        outcome = "handed_over"
        if expected_version and wait_seconds > 0:
            waited = bridge_wait_update(expected_version, seconds=wait_seconds)
            outcome = waited["outcome"]
            out["phone_state"] = {k: waited.get(k, "") for k in ("installed_name", "state", "reason")}
        out["outcome"] = outcome
        out["installed"] = outcome == "installed"
        out["hint"] = {
            "installed": "新版手机 App 已装好。",
            "needs_tap": "新版已发到手机，但系统要在手机上点一下才装：手机上有通知「Daily Pilot 新版已准备好，点一下安装」（或系统「继续安装/安装/允许」确认框），点一下就装上。AI 能用 daily-pilot phone look / tap 帮着点，碰到安全弹窗或锁屏密码再请用户手点。",
            "failed": "手机拒绝或没装成：" + str((out.get("phone_state") or {}).get("reason") or "原因没有记录"),
            "unknown": "新版已发到手机，但还没等到装好的回音；下次会再核对。",
            "handed_over": "已通过免 ADB 无线通道把新版 APK 推给手机自更新；可再用 update_status 核对是否装上。",
        }[outcome]
        return out
    except Exception as exc:
        return {"ok": False, "pushed": False, "transport": "companion_bridge", "error": str(exc)}


TODO_MARKS_REL = "todo/marks.jsonl"   # the to-dos ticked on the phone, one line per tap (the app keeps it until it sees them applied)


SAID_REL = "say/notes.jsonl"          # what was said on the phone while looking at a comic (「说一句」), one line each


def _pull_todo_marks(ep: dict[str, Any], base_dir: Path, rel: str = TODO_MARKS_REL) -> str:
    """Bring `todo/marks.jsonl` (or another small file the app keeps until it sees it taken, like `say/notes.jsonl`)
    over: "pulled", "absent" (nothing there, or an app without the feature: the old copy here goes too) or "failed"
    (the copy here stays; using it again changes nothing)."""
    q = urllib.parse.urlencode({"path": rel})
    req = urllib.request.Request(f"http://{ep['host']}:{ep['port']}/file?{q}", headers={"X-DailyPilot-Token": ep["token"]}, method="GET")
    dest = base_dir / rel
    try:
        with open_direct(req, timeout=20.0) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            try:
                dest.unlink()
            except OSError:
                pass
            return "absent"
        return "failed"
    except Exception:
        return "failed"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return "pulled"


def bridge_pull(data_dir: Path | None = None) -> dict[str, Any]:
    """Incrementally pull timeline/notif/rec/events/health from companion App without ADB."""
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return ep
    cfg = load_config()
    base_dir = data_dir or (Path(cfg["paths"]["data_dir"]).expanduser() / "phone")
    base_dir.mkdir(parents=True, exist_ok=True)

    pulled_folders: list[str] = []
    downloaded = 0
    skipped = 0

    for sub in ("timeline", "notif", "rec", "events", "health"):
        try:
            listing = _http_json(
                ep["host"],
                ep["port"],
                ep["token"],
                f"/files?{urllib.parse.urlencode({'dir': sub})}",
                timeout=12.0,
            )
        except Exception:
            continue
        if not listing.get("ok"):
            continue
        entries = listing.get("entries") or []
        sub_touched = False
        base_resolved = base_dir.resolve()
        for item in entries:
            rel = str(item.get("path", "")).strip()
            size = int(item.get("size", -1) or -1)
            if not rel or rel.startswith(("/", "\\")):
                continue
            local_file = (base_resolved / rel).resolve()
            if not local_file.is_relative_to(base_resolved):
                continue
            if local_file.is_file() and size >= 0 and local_file.stat().st_size == size:
                skipped += 1
                sub_touched = True
                continue
            if _http_download(ep["host"], ep["port"], ep["token"], rel, local_file):
                downloaded += 1
                sub_touched = True
        if sub_touched:
            pulled_folders.append(sub)

    # Also pull system Phone / WeChat call recordings wirelessly if readable!
    call_downloaded = 0
    if cfg.get("phone", {}).get("pull_system_call_rec", True):
        try:
            cl = _http_json(ep["host"], ep["port"], ep["token"], "/call_rec/list", timeout=12.0)
            call_root = (base_dir / "call_rec").resolve()
            for item in (cl.get("entries") or []):
                src = str(item.get("src", "")).strip()
                name = str(item.get("name", "")).strip()
                size = int(item.get("size", -1) or -1)
                if not src or not name or "/" in src or "\\" in src or "/" in name or "\\" in name:
                    continue
                local_file = (call_root / src / name).resolve()
                if not local_file.is_relative_to(call_root):
                    continue
                if local_file.is_file() and size >= 0 and local_file.stat().st_size == size:
                    skipped += 1
                    continue
                q = urllib.parse.urlencode({"src": src, "name": name})
                url = f"http://{ep['host']}:{ep['port']}/call_rec/file?{q}"
                req = urllib.request.Request(url, headers={"X-DailyPilot-Token": ep["token"]}, method="GET")
                local_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = local_file.with_suffix(local_file.suffix + ".part")
                try:
                    with open_direct(req, timeout=60.0) as resp, tmp.open("wb") as out:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            out.write(chunk)
                    tmp.replace(local_file)
                    call_downloaded += 1
                except Exception:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
            if call_downloaded > 0:
                pulled_folders.append("call_rec")
        except Exception:
            pass

    todo_marks = _pull_todo_marks(ep, base_dir)
    said = _pull_todo_marks(ep, base_dir, SAID_REL)

    from daily_pilot.record.retention import confirm_pulled_phone_files

    confirm_res = confirm_pulled_phone_files(base_dir=base_dir)

    return {
        "ok": True,
        "transport": "companion_bridge",
        "todo_marks": todo_marks,
        "said": said,
        "serial": ep["address"],
        "dest": str(base_dir),
        "pulled_folders": pulled_folders,
        "downloaded_files": downloaded + call_downloaded,
        "call_rec_downloaded": call_downloaded,
        "unchanged_files": skipped,
        "phone_confirm": confirm_res,
        "delete_after_pull": bool(cfg.get("retention", {}).get("phone_confirm_after_pull", True)),
    }


def pull_phone_file(rel: str, base_dir: Path) -> str:
    """One small file from the phone app over the LAN bridge into base_dir/rel: "pulled", "absent" or "failed".
    Used by the full tier for the to-do taps and what was said on the comic."""
    if rel not in (TODO_MARKS_REL, SAID_REL):
        return "failed"
    ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
    if not ep.get("ok"):
        return "failed"
    return _pull_todo_marks(ep, Path(base_dir), rel)
