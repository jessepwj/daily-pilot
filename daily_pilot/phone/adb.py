"""Cross-platform ADB discovery, automatic platform-tools download, and device routing."""

from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import stat
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from daily_pilot.config import bin_dir, load_devices, upsert_device
from daily_pilot.phone.brands import detect_brand_key, translate_adb_error

PLATFORM_TOOLS_URLS = {
    "Windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "Darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
    "Linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
}


def find_adb() -> str | None:
    exe = "adb.exe" if platform.system() == "Windows" else "adb"
    local_adb = bin_dir() / "platform-tools" / exe
    if local_adb.is_file():
        return str(local_adb)
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    for env_var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        root = os.environ.get(env_var)
        if root:
            p = Path(root).expanduser() / "platform-tools" / exe
            if p.is_file():
                return str(p)
    guesses = [
        Path.home() / ".local" / "bin" / exe,
        Path.home() / ".local" / "share" / "platform-tools" / exe,
        Path.home() / "Library" / "Android" / "sdk" / "platform-tools" / exe,
        Path.home() / "Android" / "Sdk" / "platform-tools" / exe,
        Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk" / "platform-tools" / exe,
    ]
    if platform.system() != "Windows":
        guesses.extend([
            Path("/opt/homebrew/bin") / exe,
            Path("/usr/local/bin") / exe,
        ])
    for guess in guesses:
        if guess.is_file():
            return str(guess)
    return None


def ensure_adb(auto_download: bool = True) -> dict[str, Any]:
    existing = find_adb()
    if existing:
        return {"ok": True, "adb": existing, "downloaded": False}
    if not auto_download:
        return {
            "ok": False,
            "code": "ERR_NO_ADB",
            "error": "未找到 adb 工具。运行 `daily-pilot phone ensure-adb` 可自动下载官方 platform-tools。",
        }
    system = platform.system()
    url = PLATFORM_TOOLS_URLS.get(system)
    if not url:
        return {"ok": False, "code": "ERR_NO_ADB", "error": f"不支持自动下载 {system} 版 platform-tools"}
    dest_root = bin_dir()
    zip_path = dest_root / "platform-tools.zip"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "daily-pilot"})
        with urllib.request.urlopen(req, timeout=120) as resp, zip_path.open("wb") as out:
            shutil.copyfileobj(resp, out)
        with zipfile.ZipFile(zip_path, "r") as zf:
            dest_resolved = dest_root.resolve()
            for n in zf.namelist():
                if not (dest_resolved / n).resolve().is_relative_to(dest_resolved):
                    raise ValueError(f"platform-tools zip 含越界路径：{n}")
            zf.extractall(dest_root)
        zip_path.unlink(missing_ok=True)
        exe = "adb.exe" if system == "Windows" else "adb"
        adb_path = dest_root / "platform-tools" / exe
        if system != "Windows" and adb_path.exists():
            adb_path.chmod(adb_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if adb_path.is_file():
            return {"ok": True, "adb": str(adb_path), "downloaded": True}
        return {"ok": False, "code": "ERR_NO_ADB", "error": "解压 platform-tools 后仍未找到 adb"}
    except Exception as exc:
        zip_path.unlink(missing_ok=True)
        return {"ok": False, "code": "ERR_NO_ADB", "error": f"自动下载 platform-tools 失败：{exc}"}


def run_adb(
    args: list[str],
    serial: str | None = None,
    timeout: float = 20.0,
    binary: bool = False,
) -> subprocess.CompletedProcess[Any]:
    adb = find_adb()
    if not adb:
        raise FileNotFoundError("ERR_NO_ADB: adb not found")
    cmd = [adb]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    if binary:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def list_connected_devices() -> list[dict[str, Any]]:
    adb = find_adb()
    if not adb:
        return []
    proc = subprocess.run(
        [adb, "devices", "-l"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    out: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: dict[str, str] = {}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                meta[k] = v
        out.append({
            "serial": serial,
            "state": state,
            "transport": "wireless" if ":" in serial else "usb",
            "model": meta.get("model", ""),
            "product": meta.get("product", ""),
        })
    return out


def cleanup_offline_zombies() -> list[str]:
    removed: list[str] = []
    for d in list_connected_devices():
        if d["state"] == "offline" and d["transport"] == "wireless":
            try:
                run_adb(["disconnect", d["serial"]], timeout=5)
                removed.append(d["serial"])
            except Exception:
                pass
    return removed


def probe_device_info(serial: str) -> dict[str, Any]:
    """Inspect Android manufacturer/model/SDK/resolution/LAN IP and save to devices.json."""
    def prop(name: str) -> str:
        p = run_adb(["shell", "getprop", name], serial=serial, timeout=8)
        return p.stdout.strip() if p.returncode == 0 else ""

    manufacturer = prop("ro.product.manufacturer")
    brand = prop("ro.product.brand")
    model = prop("ro.product.model")
    market_name = prop("ro.product.marketname") or prop("ro.config.marketing_name") or model
    android_ver = prop("ro.build.version.release")
    sdk_int = prop("ro.build.version.sdk")
    brand_key = detect_brand_key(manufacturer, brand)

    wm = run_adb(["shell", "wm", "size"], serial=serial, timeout=8).stdout
    m_size = re.search(r"(\d+)x(\d+)", wm)
    width, height = (int(m_size.group(1)), int(m_size.group(2))) if m_size else (1080, 2400)

    ip_out = run_adb(["shell", "ip", "-f", "inet", "addr", "show", "wlan0"], serial=serial, timeout=8).stdout
    m_ip = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", ip_out)
    lan_ip = m_ip.group(1) if m_ip else ""

    ts_out = run_adb(["shell", "ip", "-f", "inet", "addr"], serial=serial, timeout=8).stdout
    m_ts = re.search(r"inet\s+(100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)/", ts_out)
    tailscale_ip = m_ts.group(1) if m_ts else ""

    # The phone's own serial number: the same over USB, the LAN and Tailscale (its USB serial is usually this very
    # value), so the phone is still recognised when it comes in over a connection that was never registered.
    hw_serial = _real_hw(prop("ro.serialno")) or _real_hw(prop("ro.boot.serialno"))
    if hw_serial:
        _HW_SERIALS[serial] = hw_serial

    info = {
        "serial": serial if ":" not in serial else "",
        "usb_serial": serial if ":" not in serial else "",
        "hw_serial": hw_serial,
        "brand": brand,
        "manufacturer": manufacturer,
        "brand_key": brand_key,
        "model": model,
        "market_name": market_name,
        "android_version": android_ver,
        "sdk": int(sdk_int) if sdk_int.isdigit() else 0,
        "width": width,
        "height": height,
        "lan_ip": lan_ip,
        "tailscale_ip": tailscale_ip,
    }
    alias = re.sub(r"[^a-zA-Z0-9_-]+", "_", (market_name or serial)).strip("_").lower() or "main"
    upsert_device(alias, info, make_default=True)
    info["alias"] = alias
    return info


def resolve_target_serial(explicit: str | None = None) -> dict[str, Any]:
    """Select best active ADB serial (explicit -> USB -> LAN -> Tailscale) or return diagnostic error."""
    if not find_adb():
        return {
            "ok": False,
            "code": "ERR_NO_ADB",
            "title": "未安装 adb 工具",
            "user_action": "运行 `daily-pilot phone ensure-adb` 自动下载官方 ADB 工具。",
        }

    cleanup_offline_zombies()
    devs = list_connected_devices()
    if explicit:
        for d in devs:
            if d["serial"] == explicit:
                if d["state"] == "device":
                    return {"ok": True, "serial": explicit, "transport": d["transport"]}
                return {"ok": False, **translate_adb_error(d["state"])}
        # Allow alias lookup
        reg = load_devices().get("devices", {})
        if explicit in reg:
            entry = reg[explicit]
            return _connect_registered(entry)
        return {"ok": False, **translate_adb_error("device not found")}

    ready = [d for d in devs if d["state"] == "device"]
    if ready:
        # Prefer USB over wireless
        ready.sort(key=lambda x: 0 if x["transport"] == "usb" else 1)
        if len(ready) > 1:
            # Two phones, or a phone and an emulator: the one this computer was set up with wins, however it is connected.
            mine = connected_registered_serial()
            for d in ready:
                if d["serial"] == mine:
                    return {"ok": True, "serial": d["serial"], "transport": d["transport"]}
        return {"ok": True, "serial": ready[0]["serial"], "transport": ready[0]["transport"]}

    unauth = [d for d in devs if d["state"] == "unauthorized"]
    if unauth:
        return {"ok": False, **translate_adb_error("unauthorized")}

    # Try saved default device over LAN / Tailscale
    reg = load_devices()
    default_alias = reg.get("default", "")
    if default_alias and default_alias in reg.get("devices", {}):
        res = _connect_registered(reg["devices"][default_alias])
        if res.get("ok"):
            return res

    return {"ok": False, **translate_adb_error("no devices/emulators found")}


_HW_SERIALS: dict[str, str] = {}      # adb serial -> the phone's own serial number, read once per run


def _registered_entry() -> tuple[str, dict[str, Any]]:
    """(alias, entry) of the phone this computer was set up with; ("", {}) when there is none."""
    reg = load_devices()
    devs = reg.get("devices") if isinstance(reg.get("devices"), dict) else {}
    alias = str(reg.get("default", "") or "")
    entry = devs.get(alias) or {}
    return (alias, entry) if isinstance(entry, dict) else ("", {})


def _registered_serials() -> set[str]:
    """Every adb address the phone this computer was set up with can show up under."""
    _alias, entry = _registered_entry()
    out = {str(entry.get(k) or "") for k in ("serial", "usb_serial")}
    out |= {f"{entry[k]}:5555" for k in ("lan_ip", "tailscale_ip") if entry.get(k)}
    out.discard("")
    return out


def _registered_hw_ids() -> set[str]:
    """What the registered phone answers to `getprop ro.serialno`: the serial recorded at set-up, and its USB serial
    (on most phones the same value)."""
    _alias, entry = _registered_entry()
    out = {str(entry.get(k) or "") for k in ("hw_serial", "serial", "usb_serial")}
    out.discard("")
    return out


_PLACEHOLDER_HW = {"unknown", "0123456789abcdef", "0000000000000000", "null", "none"}


def _real_hw(v: str) -> str:
    """A serial number some phones report for every unit (emulators, some cheap builds) tells nothing apart: ignore it."""
    v = (v or "").strip()
    return "" if v.lower() in _PLACEHOLDER_HW or len(set(v)) <= 1 else v


def _hw_serial(serial: str) -> str:
    """The phone's own serial number behind an adb serial ("" when it cannot be read); cached for this run."""
    if serial not in _HW_SERIALS:
        try:
            p = run_adb(["shell", "getprop", "ro.serialno"], serial=serial, timeout=5)
            _HW_SERIALS[serial] = _real_hw(p.stdout) if p.returncode == 0 else ""
        except Exception:
            _HW_SERIALS[serial] = ""
    return _HW_SERIALS[serial]


def is_registered_phone(serial: str) -> bool:
    """Whether this adb serial is the phone this computer was set up with. Before any phone was set up, any one is."""
    if not _registered_entry()[1] or serial in _registered_serials():
        return True
    hw = _hw_serial(serial)
    return bool(hw) and hw in {_real_hw(v) for v in _registered_hw_ids()}


def _learn_address(serial: str, hw: str = "") -> None:
    """The registered phone just turned up as `serial`: remember its serial number and this address, so next time it
    is recognised by address alone without asking the phone."""
    alias, entry = _registered_entry()
    if not alias:
        return
    upd: dict[str, Any] = {}
    if hw and not entry.get("hw_serial"):
        upd["hw_serial"] = hw
    if ":" in serial:
        host, port = serial.rsplit(":", 1)
        if port == "5555" and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
            key = "tailscale_ip" if is_tailnet(host) else "lan_ip"
            if entry.get(key) != host:
                upd[key] = host
    elif not entry.get("usb_serial"):
        upd["usb_serial"] = serial
    if upd:
        try:
            upsert_device(alias, upd)
        except Exception:
            pass


def is_tailnet(host: str) -> bool:
    return bool(re.match(r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.", host))


def route_rank(serial: str) -> int:
    """0 a cable, 1 the local network, 2 the tailnet: often relayed through a far server, where a screenshot takes 3 to 9
    seconds instead of one."""
    return 0 if ":" not in serial else 2 if is_tailnet(serial) else 1


def _port_open(serial: str, timeout: float = 0.5) -> bool:
    host, port = serial.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


LAN_RETRY_SECONDS = 180


def prefer_lan(serial: str) -> str:
    """The same phone over the local network when it is in reach, else `serial`. Asks the phone for its Wi-Fi address,
    since that changes from place to place; after a miss it does not try again for some minutes."""
    if route_rank(serial) != 2:
        return serial
    from daily_pilot.config import load_state, update_state

    try:
        if time.time() - float(load_state().get("lan_route_missed_at") or 0) < LAN_RETRY_SECONDS:
            return serial
        shown = run_adb(["shell", "ip", "-f", "inet", "addr", "show", "wlan0"], serial=serial, timeout=5).stdout
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", shown)
        host = m.group(1) if m else ""
        near = f"{host}:5555"
        if host and is_private_lan_ip(host) and _port_open(near):
            run_adb(["connect", near], timeout=5)
            # Another network may have a different phone at that address: it has to be this very one.
            if _hw_serial(near) and _hw_serial(near) == _hw_serial(serial):
                if is_registered_phone(serial):       # another phone that came in over the tailnet keeps its address to itself
                    _learn_address(near)
                return near
            run_adb(["disconnect", near], timeout=4)
        update_state(lan_route_missed_at=time.time())
    except Exception:
        pass
    return serial


def connected_registered_serial() -> str:
    """The adb serial of the phone this computer was set up with, if adb already has it (never connects, so it is
    cheap when the phone is away). A computer set up without any address uses the only phone connected.

    The phone may come in over a connection that was never registered (set up over Tailscale, now on the home LAN;
    set up wirelessly, now on a cable): then the phone's own serial number tells, and the new address is remembered.
    When it cannot tell, it returns "" rather than guess: the wrong phone must never be worked on."""
    try:
        ready = [d["serial"] for d in list_connected_devices() if d.get("state") == "device"]
    except Exception:
        return ""
    mine = _registered_serials()
    hw_ids = _registered_hw_ids()
    if not mine and not hw_ids:
        if len(ready) < 2:
            return ready[0] if ready else ""
        # A cable and wireless debugging may expose the same physical phone.
        # All routes must report the same usable hardware id, including the last.
        first = _hw_serial(ready[0])
        return ready[0] if first and all(_hw_serial(s) == first for s in ready[1:]) else ""
    # Wireless debugging (Android 11+) connects as `ip:<random port>`: the phone's address is what identifies it.
    hosts = {m.rsplit(":", 1)[0] for m in mine if ":" in m}
    # The same phone is often there twice, over the local network and over the tailnet: take the direct way, unless the
    # phone has just left that network (adb goes on listing it for a while, and every command would hang).
    hits = sorted((s for s in ready if s in mine or (":" in s and s.rsplit(":", 1)[0] in hosts)), key=route_rank)
    if hits and hw_ids and route_rank(hits[0]) == 2:
        hits = [s for s in ready if route_rank(s) < 2 and _hw_serial(s) in hw_ids] + hits
        _learn_address(hits[0])
    hit = next((s for s in hits if len(hits) == 1 or route_rank(s) != 1 or _port_open(s)), hits[-1] if hits else "")
    if hit:
        _alias, entry = _registered_entry()
        if not entry.get("hw_serial"):
            _learn_address(hit, _hw_serial(hit))      # an older set-up without the serial number: learn it now
        return hit
    if hw_ids:
        for s in ready:
            hw = _hw_serial(s)
            if hw and hw in hw_ids:
                _learn_address(s, hw)
                return s
    return ""


def is_private_lan_ip(host: str) -> bool:
    """Return True for RFC 1918 / LAN private IPv4 addresses, excluding CGNAT/Tailscale 100.64.0.0/10."""
    import ipaddress

    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.version != 4 or not addr.is_private or addr.is_loopback or addr.is_link_local:
        return False
    return not (ipaddress.IPv4Address("100.64.0.0") <= addr <= ipaddress.IPv4Address("100.127.255.255"))


def host_reachable(host: str, port: int = 5555, timeout: float = 0.6) -> bool:
    """Check directly from Python/ICMP whether *host* is reachable on the network."""
    import socket
    import subprocess

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except ConnectionRefusedError:
        return True
    except OSError:
        pass
    if platform.system() != "Windows" and is_private_lan_ip(host):
        ping_exe = "/sbin/ping" if platform.system() == "Darwin" else (shutil.which("ping") or "ping")
        cmd = [ping_exe, "-c", "1", "-W", "800" if platform.system() == "Darwin" else "1", host]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=2.0)
            return r.returncode == 0
        except Exception:
            return False
    return False


def kickstart_macos_adb_server() -> bool:
    """Restart the macOS adb server via LaunchAgent (when available) to restore LAN access."""
    import socket
    import subprocess
    import time

    if platform.system() != "Darwin":
        return False
    adb = find_adb()
    if not adb:
        return False
    subprocess.run([adb, "kill-server"], capture_output=True, text=True, timeout=5)
    uid = os.getuid()
    plist_dir = Path.home() / "Library" / "LaunchAgents"
    candidates: list[Path] = []
    if plist_dir.is_dir():
        preferred = plist_dir / "app.dailypilot.adb.plist"
        if preferred.is_file():
            candidates.append(preferred)
        for p in sorted(plist_dir.glob("*.plist")):
            if p != preferred and p.stem.endswith((".adb", ".adb-server", "-adb")):
                candidates.append(p)
    restarted = False
    for plist_path in candidates:
        target = f"gui/{uid}/{plist_path.stem}"
        try:
            r = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True, timeout=8)
            if r.returncode != 0:
                subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True, timeout=8)
                r = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True, timeout=8)
            if r.returncode == 0:
                restarted = True
                break
        except (OSError, subprocess.SubprocessError):
            continue
    if not restarted:
        try:
            r = subprocess.run([adb, "start-server"], capture_output=True, text=True, timeout=8)
            restarted = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            restarted = False
    if restarted:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", 5037), timeout=0.15):
                    break
            except OSError:
                time.sleep(0.1)
    return restarted


def _connect_registered(entry: dict[str, Any]) -> dict[str, Any]:
    candidates: list[tuple[str, str, str]] = []
    if entry.get("lan_ip"):
        candidates.append((entry["lan_ip"], f"{entry['lan_ip']}:5555", "lan"))
    if entry.get("tailscale_ip"):
        candidates.append((entry["tailscale_ip"], f"{entry['tailscale_ip']}:5555", "tailscale"))
    last_err = "no devices/emulators found"
    lan_blocked_err = ""
    kickstarted = False
    for host, addr, mode in candidates:
        p = run_adb(["connect", addr], timeout=6)
        out = (p.stdout + " " + p.stderr).strip()
        low = out.lower()
        if p.returncode == 0 and ("connected to" in low or "already connected" in low):
            return {"ok": True, "serial": addr, "transport": mode}
        if mode == "lan" and "no route to host" in low and host_reachable(host, 5555):
            if not kickstarted:
                kickstarted = True
                if kickstart_macos_adb_server():
                    p2 = run_adb(["connect", addr], timeout=6)
                    out2 = (p2.stdout + " " + p2.stderr).strip()
                    low2 = out2.lower()
                    if p2.returncode == 0 and ("connected to" in low2 or "already connected" in low2):
                        return {"ok": True, "serial": addr, "transport": mode}
                    out = out2 or out
                    low = out.lower()
            if "no route to host" in low:
                lan_blocked_err = out
                continue
        last_err = out or last_err
    if lan_blocked_err:
        last_err = f"adb local network blocked: {lan_blocked_err}"
    return {"ok": False, **translate_adb_error(last_err, entry.get("brand_key", "generic"))}
