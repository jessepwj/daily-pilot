"""Install, configure, inspect, and pair the OpenUU desktop host with Daily Pilot Android."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import platform
import plistlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir, load_config, load_secrets, save_config, save_secrets, secrets_path, set_nested
from daily_pilot.pc import win_host

OPENUU_VERSION = "0.12.3"
OPENUU_PORT = 39481
OPENUU_MAC_BUNDLE_ID = "ren.onekb.openuu"
REMOTE_MAC_BUNDLE_ID = "app.dailypilot.remote"
REMOTE_LAUNCH_AGENT_LABEL = "app.dailypilot.remote"
OPENUU_RELEASE_BASE = f"https://github.com/onekb/OpenUU/releases/download/v{OPENUU_VERSION}"
OPENUU_PIN_SECRET_KEY = "OPENUU_HOST_PIN"

OPENUU_ASSETS: dict[str, tuple[str, str]] = {
    "darwin_arm64": (
        f"OpenUU-v{OPENUU_VERSION}-macOS-arm64.dmg",
        "17a6c3d86abfa6d97a2ae2cc927d07613ac0cf8b35c81d618799497defe00e99",
    ),
    "darwin_x86_64": (
        f"OpenUU-v{OPENUU_VERSION}-macOS-x86_64.dmg",
        "1db9437f3c412f677e6f7207e528a6e55135d3689d694bb56e865f0a027519db",
    ),
    "win_amd64": (
        f"OpenUU-v{OPENUU_VERSION}-Windows-x64.zip",
        "9eae0f2bd8d9ed736ac65df40889153b842d533b81ed34bbd982501e040e7219",
    ),
}

_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_VIRTUAL_IFACE_PREFIXES = (
    "lo", "bridge", "vmnet", "vmenet", "awdl", "llw", "docker", "utun", "ap", "anpi", "gif", "stf",
)


def _parse_darwin_ifconfig(output: str) -> tuple[list[str], str]:
    """Parse macOS `ifconfig` output into (physical_lan_ips, tailscale_ip)."""
    iface = ""
    raw_lan: list[str] = []
    ts_ip = ""
    for line in (output or "").splitlines():
        m_if = re.match(r"^([A-Za-z0-9_.-]+):", line)
        if m_if:
            iface = m_if.group(1).lower()
            continue
        m_ip = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", line)
        if not m_ip:
            continue
        ip = m_ip.group(1)
        if not ts_ip and is_tailscale_ip(ip):
            ts_ip = ip
        elif not iface.startswith(_VIRTUAL_IFACE_PREFIXES):
            raw_lan.append(ip)
    return filter_lan_ips(raw_lan), ts_ip


def _parse_ipconfig(output: str) -> list[str]:
    """This computer's own addresses; the other lines are of the router and the like."""
    return re.findall(r"^.*IPv4.*?(\d+\.\d+\.\d+\.\d+)", output or "", re.M)


def _asset_key() -> str:
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    if sys_name == "darwin":
        return "darwin_arm64" if mach in ("arm64", "aarch64") else "darwin_x86_64"
    if sys_name == "windows":
        return "win_amd64"
    return ""


def _cache_dir() -> Path:
    d = home_dir() / "cache" / "openuu" / f"v{OPENUU_VERSION}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_asset(filename: str, expected_sha256: str) -> Path:
    dst = _cache_dir() / filename
    if dst.is_file() and _sha256_file(dst).lower() == expected_sha256.lower():
        return dst

    cfg = load_config()
    mirrors = list((cfg.get("update") or {}).get("github_mirrors") or [])
    direct = f"{OPENUU_RELEASE_BASE}/{filename}"
    urls = [direct] + [f"{m.rstrip('/')}/{direct}" for m in mirrors if m]

    tmp = dst.with_suffix(dst.suffix + ".part")
    last_err: Exception | None = None
    for n, url in enumerate(urls * 2):
        try:
            _fetch(url, tmp, patient=n >= len(urls))
            digest = _sha256_file(tmp)
            if digest.lower() != expected_sha256.lower():
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"SHA-256 mismatch for {filename}: got {digest}, expected {expected_sha256}")
            tmp.replace(dst)
            return dst
        except Exception as exc:
            last_err = exc
            print(f"这条路没下完，换一条接着下：{str(exc)[:160]}", file=sys.stderr, flush=True)
    raise RuntimeError(f"没下下来：{last_err}。也可以用别的办法把 {direct} 下到 {dst}（SHA-256 {expected_sha256}），再运行一次")


def _fetch(url: str, part: Path, patient: bool, slow: float = 40_000.0) -> None:
    """Add to what is there already, and say how it goes. Not patient: give up on a server that sends next to nothing."""
    have = part.stat().st_size if part.is_file() else 0
    req = urllib.request.Request(url, headers={"User-Agent": f"daily-pilot/{OPENUU_VERSION}", **({"Range": f"bytes={have}-"} if have else {})})
    try:
        resp = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code == 416:  # nothing is left to fetch
            return
        raise
    with resp:
        if "html" in str(resp.headers.get("Content-Type") or ""):
            raise ConnectionError("回的是一张网页，不是这个文件")
        have = have if resp.status == 206 else 0
        whole = have + int(resp.headers.get("Content-Length") or 0)
        began = told = time.monotonic()
        got = 0
        with part.open("ab" if have else "wb") as out:
            while chunk := resp.read(128 * 1024):
                out.write(chunk)
                got += len(chunk)
                now = time.monotonic()
                if now - told >= 5.0:
                    told = now
                    print(f"正在下载 {(have + got) / 1e6:.0f} / {whole / 1e6:.0f} MB（{got / (now - began) / 1000:.0f} KB/s）", file=sys.stderr, flush=True)
                if not patient and now - began > 20.0 and got / (now - began) < slow:
                    raise TimeoutError(f"太慢（{got / (now - began) / 1000:.0f} KB/s）")
    if whole and have + got < whole:
        raise ConnectionError("中途断了")


def is_tailscale_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str.strip())
        return isinstance(ip, ipaddress.IPv4Address) and ip in _TAILSCALE_NET
    except ValueError:
        return False


def filter_lan_ips(ips: list[str]) -> list[str]:
    """Keep routable private LAN IPv4 addresses; drop loopback, link-local, Clash fake-IP, and Tailscale."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in ips:
        s = str(raw).strip()
        if not s or s in seen:
            continue
        try:
            ip = ipaddress.ip_address(s)
        except ValueError:
            continue
        if not isinstance(ip, ipaddress.IPv4Address):
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            continue
        if ip in _FAKE_IP_NET or ip in _TAILSCALE_NET:
            continue
        if not ip.is_private:
            continue
        seen.add(s)
        out.append(s)
    return out


def _detect_tailscale_cli() -> str:
    candidates = [
        shutil.which("tailscale") or "",
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "/usr/local/bin/tailscale",
        "/opt/homebrew/bin/tailscale",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return ""


def detect_network_ips() -> dict[str, Any]:
    raw_ips: list[str] = []
    ts_ip = ""

    # 1. Tailscale CLI
    ts_bin = _detect_tailscale_cli()
    if ts_bin:
        try:
            p = subprocess.run([ts_bin, "ip", "-4"], capture_output=True, text=True, timeout=4)
            if p.returncode == 0:
                for line in (p.stdout or "").splitlines():
                    cand = line.strip()
                    if is_tailscale_ip(cand):
                        ts_ip = cand
                        break
        except Exception:
            pass

    # 2. Interface scan
    sys_name = platform.system()
    if sys_name == "Darwin":
        try:
            p = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=4)
            lan_found, ts_found = _parse_darwin_ifconfig(p.stdout or "")
            raw_ips.extend(lan_found)
            if not ts_ip and ts_found:
                ts_ip = ts_found
        except Exception:
            pass
    elif sys_name == "Windows":
        try:
            p = subprocess.run(["ipconfig"], capture_output=True, text=True, errors="replace", timeout=4)
            for ip in _parse_ipconfig(p.stdout):
                if not ts_ip and is_tailscale_ip(ip):
                    ts_ip = ip
                else:
                    raw_ips.append(ip)
        except Exception:
            pass

    # 3. Fallback default-route probe
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local = s.getsockname()[0]
        s.close()
        if not ts_ip and is_tailscale_ip(local):
            ts_ip = local
        else:
            raw_ips.append(local)
    except Exception:
        pass

    return {
        "lan_ips": filter_lan_ips(raw_ips),
        "tailscale_ip": ts_ip,
    }


def _host_os_key() -> str:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "macos"
    if sys_name == "windows":
        return "windows"
    return "linux"


def find_openuu_host() -> Path | None:
    sys_name = platform.system()
    if sys_name == "Darwin":
        hl = headless_remote_app()
        if (hl / "Contents" / "MacOS" / "DailyPilotRemote").is_file():
            return hl
        for p in (Path("/Applications/OpenUU.app"), Path.home() / "Applications" / "OpenUU.app"):
            if p.is_dir():
                return p
        return None
    if sys_name == "Windows":
        exe = win_host.program(OPENUU_VERSION)
        return exe if exe.is_file() and win_host.state() else None
    return None


def install_openuu_host(force: bool = False) -> dict[str, Any]:
    existing = find_openuu_host()
    if existing and not force:
        return {"ok": True, "installed": True, "already_present": True, "path": str(existing), "version": OPENUU_VERSION}

    key = _asset_key()
    if key not in OPENUU_ASSETS:
        return {"ok": False, "error": f"暂不支持当前平台自动安装 OpenUU 主机端：{platform.system()} {platform.machine()}"}

    filename, sha = OPENUU_ASSETS[key]
    try:
        archive = _download_asset(filename, sha)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    sys_name = platform.system()
    if sys_name == "Darwin":
        mount_point = _cache_dir() / "mnt"
        mount_point.mkdir(parents=True, exist_ok=True)
        try:
            att = subprocess.run(
                ["hdiutil", "attach", str(archive), "-nobrowse", "-readonly", "-mountpoint", str(mount_point)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if att.returncode != 0:
                return {"ok": False, "error": f"hdiutil attach 失败：{att.stderr.strip() or att.stdout.strip()}"}
            src_app = mount_point / "OpenUU.app"
            if not src_app.is_dir():
                apps = list(mount_point.glob("*.app"))
                if not apps:
                    return {"ok": False, "error": "DMG 内未找到 OpenUU.app"}
                src_app = apps[0]
            dst_app = Path("/Applications/OpenUU.app")
            if dst_app.exists():
                subprocess.run(["osascript", "-e", 'tell application "OpenUU" to quit'], capture_output=True, timeout=10)
                time.sleep(1.0)
                shutil.rmtree(dst_app)
            cp = subprocess.run(["ditto", str(src_app), str(dst_app)], capture_output=True, text=True, timeout=90)
            if cp.returncode != 0:
                return {"ok": False, "error": f"ditto 复制失败：{cp.stderr.strip()}"}
            subprocess.run(["xattr", "-cr", str(dst_app)], capture_output=True, timeout=20)
            return {"ok": True, "installed": True, "already_present": False, "path": str(dst_app), "version": OPENUU_VERSION}
        finally:
            subprocess.run(["hdiutil", "detach", str(mount_point), "-quiet"], capture_output=True, timeout=20)
    if sys_name == "Windows":
        _get_or_create_pin()
        port = int((load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT)
        print("Windows 会弹出一个窗口问要不要允许更改，点「是」", file=sys.stderr, flush=True)
        done = win_host.install(archive, sha, OPENUU_VERSION, secrets_path(), OPENUU_PIN_SECRET_KEY, port)
        if not done["ok"]:
            return done
        shutil.rmtree(home_dir() / "tools" / "openuu", ignore_errors=True)  # where it was unpacked before 1.13, and never ran
        return {"ok": True, "installed": True, "already_present": False, "path": str(find_openuu_host() or ""), "version": OPENUU_VERSION}
    return {"ok": False, "error": "不支持的平台"}


def _identity_candidates() -> list[Path]:
    h = Path.home()
    out = [
        h / "Library" / "Application Support" / "OpenUU" / "identity.json",
        h / "Library" / "Application Support" / OPENUU_MAC_BUNDLE_ID / "identity.json",
        h / "Library" / "Containers" / OPENUU_MAC_BUNDLE_ID / "Data" / "Library" / "Application Support" / "OpenUU" / "identity.json",
        h / ".config" / "openuu" / "identity.json",
        h / ".openuu" / "identity.json",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(Path(appdata) / "OpenUU" / "identity.json")
    return out


def parse_identity_json(data: dict[str, Any]) -> dict[str, str]:
    """Normalize OpenUU identity.json keys across versions."""
    device_id = str(data.get("device_id") or data.get("deviceId") or data.get("id") or "").strip()
    raw_code = str(data.get("device_code") or data.get("deviceCode") or data.get("code") or "").strip()
    code_digits = re.sub(r"\D+", "", raw_code)
    pin = str(data.get("pin") or data.get("saved_pin") or data.get("access_code") or "").strip()
    return {
        "device_id": device_id,
        "device_code": code_digits if len(code_digits) == 9 else "",
        "pin": pin,
    }


def read_openuu_identity() -> dict[str, Any]:
    for p in _identity_candidates():
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    info = parse_identity_json(raw)
                    return {"found": True, "path": str(p), **info}
            except Exception:
                continue
    return {"found": False, "path": "", "device_id": "", "device_code": "", "pin": ""}


def _get_or_create_pin(explicit_pin: str | None = None) -> str:
    if explicit_pin and explicit_pin.strip():
        pin = explicit_pin.strip()
        save_secrets({OPENUU_PIN_SECRET_KEY: pin})
        return pin
    sec = load_secrets()
    existing = str(sec.get(OPENUU_PIN_SECRET_KEY, "")).strip()
    if existing:
        return existing
    if platform.system() == "Darwin":
        try:
            p = subprocess.run(
                ["defaults", "read", OPENUU_MAC_BUNDLE_ID, "openuu.host.savedPIN"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            cur = (p.stdout or "").strip()
            if p.returncode == 0 and len(cur) >= 4:
                save_secrets({OPENUU_PIN_SECRET_KEY: cur})
                return cur
        except Exception:
            pass
    # Generate a strong 8-character alphanumeric PIN (digits-friendly & easy to type if ever needed)
    pin = "".join(str(secrets.randbelow(10)) for _ in range(8))
    save_secrets({OPENUU_PIN_SECRET_KEY: pin})
    return pin


def _host_display_name() -> str:
    cfg = load_config()
    name = str((cfg.get("pc_remote") or {}).get("host_name") or "").strip()
    if name:
        return name
    if platform.system() == "Darwin":
        try:
            p = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=4)
            cn = (p.stdout or "").strip()
            if cn:
                return cn
        except Exception:
            pass
    return socket.gethostname() or "My PC"


def ensure_host_configured(pin: str | None = None, port: int = OPENUU_PORT, host_name: str | None = None) -> dict[str, Any]:
    resolved_pin = _get_or_create_pin(pin)
    name = (host_name or "").strip() or _host_display_name()

    cfg = load_config()
    set_nested(cfg, "pc_remote.enabled", True)
    set_nested(cfg, "pc_remote.host_name", name)
    set_nested(cfg, "pc_remote.port", int(port))
    save_config(cfg)

    applied_defaults: list[str] = []
    if platform.system() == "Darwin":
        writes = [
            ("openuu.host.autoStartOnLaunch", "-bool", "true"),
            ("openuu.host.savedPIN", "-string", resolved_pin),
            ("openuu.host.remoteAudioSync", "-bool", "true"),
            ("openuu.shared.clipboardSync", "-bool", "true"),
            ("openuu.host.suppressAntiFraudWarning", "-bool", "true"),
        ]
        if detect_network_ips().get("tailscale_ip"):
            writes.append(("ts.mode", "-string", "system"))
        for key, typ, val in writes:
            p = subprocess.run(["defaults", "write", OPENUU_MAC_BUNDLE_ID, key, typ, val], capture_output=True, text=True, timeout=6)
            if p.returncode == 0:
                applied_defaults.append(key)
        for key, typ, val in (
            ("openuu.host.savedPIN", "-string", resolved_pin),
            ("openuu.host.suppressAntiFraudWarning", "-bool", "true"),
        ):
            subprocess.run(["defaults", "write", REMOTE_MAC_BUNDLE_ID, key, typ, val], capture_output=True, text=True, timeout=6)

    return {
        "ok": True,
        "host_name": name,
        "port": int(port),
        "pin_configured": True,
        "applied_defaults": applied_defaults,
    }


def check_udp_listening(port: int = OPENUU_PORT) -> dict[str, Any]:
    sys_name = platform.system()
    if sys_name == "Darwin":
        try:
            p = subprocess.run(["lsof", "-nP", f"-iUDP:{port}"], capture_output=True, text=True, timeout=5)
            lines = [ln.strip() for ln in (p.stdout or "").splitlines()[1:] if ln.strip()]
            return {"listening": bool(lines), "lines": lines[:5]}
        except Exception as exc:
            return {"listening": False, "error": str(exc)}
    if sys_name == "Windows":
        try:
            p = subprocess.run(["netstat", "-ano", "-p", "UDP"], capture_output=True, text=True, errors="replace", timeout=5)
            hit = [ln.strip() for ln in (p.stdout or "").splitlines() if f":{port} " in ln]
            return {"listening": bool(hit), "lines": hit[:5]}
        except Exception as exc:
            return {"listening": False, "error": str(exc)}
    return {"listening": False}


def headless_remote_app() -> Path:
    return home_dir() / "runtime" / "DailyPilotRemote.app"


def _remote_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{REMOTE_LAUNCH_AGENT_LABEL}.plist"


def install_remote_service(port: int | None = None) -> dict[str, Any]:
    """Install a macOS LaunchAgent so headless DailyPilotRemote.app starts on login."""
    if platform.system() != "Darwin":
        return {"ok": False, "error": "LaunchAgent 仅支持 macOS"}
    headless_bin = headless_remote_app() / "Contents" / "MacOS" / "DailyPilotRemote"
    if not headless_bin.is_file():
        return {"ok": False, "error": f"未找到无头远控助手：{headless_bin}"}
    p = int(port or (load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT)
    sec = load_secrets()
    pin = str(sec.get(OPENUU_PIN_SECRET_KEY, "") or "").strip()
    if pin:
        subprocess.run(
            ["defaults", "write", REMOTE_MAC_BUNDLE_ID, "openuu.host.savedPIN", "-string", pin],
            capture_output=True,
            text=True,
            timeout=6,
        )
        subprocess.run(
            ["defaults", "write", REMOTE_MAC_BUNDLE_ID, "openuu.host.suppressAntiFraudWarning", "-bool", "true"],
            capture_output=True,
            text=True,
            timeout=6,
        )
    log_dir = home_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path_obj = log_dir / "remote_host.log"
    try:
        if log_path_obj.is_file() and log_path_obj.stat().st_size > 20 * 1024 * 1024:
            log_path_obj.write_bytes(b"")
    except OSError:
        pass
    log_path = str(log_path_obj)
    plist_file = _remote_plist_path()
    plist_file.parent.mkdir(parents=True, exist_ok=True)
    plist_data = {
        "Label": REMOTE_LAUNCH_AGENT_LABEL,
        "ProgramArguments": [str(headless_bin), "--headless-host", "--port", str(p)],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log_path,
        "StandardErrorPath": log_path,
        "ProcessType": "Interactive",
    }
    with plist_file.open("wb") as f:
        plistlib.dump(plist_data, f)
    uid = getattr(os, "getuid", lambda: 0)()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_file)], capture_output=True, timeout=8)
    boot = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_file)], capture_output=True, text=True, timeout=10)
    if boot.returncode != 0:
        return {"ok": False, "error": f"launchctl bootstrap 失败：{(boot.stderr or boot.stdout).strip()}", "plist": str(plist_file)}
    deadline = time.time() + 5.0
    running = False
    udp: dict[str, Any] = {"listening": False}
    while time.time() < deadline:
        running = is_openuu_running()
        udp = check_udp_listening(p)
        if running and udp.get("listening"):
            break
        time.sleep(0.4)
    return {
        "ok": running,
        "running": running,
        "headless": True,
        "method": "launch_agent",
        "plist": str(plist_file),
        "port": p,
        "udp_listening": bool(udp.get("listening")),
    }


def is_headless_host_installed() -> bool:
    if platform.system() != "Darwin":
        return False
    return (headless_remote_app() / "Contents" / "MacOS" / "DailyPilotRemote").is_file()


def is_openuu_running() -> bool:
    sys_name = platform.system()
    if sys_name == "Darwin":
        try:
            p = subprocess.run(
                ["pgrep", "-f", "(DailyPilotRemote\\.app/Contents/MacOS/DailyPilotRemote|OpenUU\\.app/Contents/MacOS/OpenUU)"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            return p.returncode == 0 and bool((p.stdout or "").strip())
        except Exception:
            return False
    if sys_name == "Windows":
        return win_host.state() == "running"
    return False


def start_openuu_host(wait_sec: float = 4.0, use_service: bool = True) -> dict[str, Any]:
    host_path = find_openuu_host()
    if not host_path:
        return {"ok": False, "error": "尚未安装远控主机端，请先运行 `daily-pilot pc install` 或编译无头助手 `scripts/build_headless_remote.sh`"}
    already = is_openuu_running()
    headless_bin = headless_remote_app() / "Contents" / "MacOS" / "DailyPilotRemote"
    using_headless = platform.system() == "Darwin" and host_path == headless_remote_app() and headless_bin.is_file()
    port = int((load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT)
    if not already:
        if using_headless and use_service:
            svc = install_remote_service(port=port)
            if svc.get("ok"):
                return svc
        if using_headless:
            sec = load_secrets()
            pin = str(sec.get(OPENUU_PIN_SECRET_KEY, "") or "").strip()
            env = dict(os.environ)
            if pin:
                env["DAILY_PILOT_REMOTE_PIN"] = pin
            log_dir = home_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "remote_host.log").open("ab") as lf:
                subprocess.Popen(
                    [str(headless_bin), "--headless-host", "--port", str(port)],
                    env=env,
                    stdout=lf,
                    stderr=lf,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
        elif platform.system() == "Darwin":
            subprocess.run(["open", "-g", "-a", str(host_path)], capture_output=True, timeout=15)
        elif platform.system() == "Windows":
            done = win_host.start()
            if not done["ok"]:
                return done
    deadline = time.time() + max(0.5, wait_sec)
    udp = {"listening": False}
    running = already
    while time.time() < deadline:
        running = is_openuu_running()
        udp = check_udp_listening(port)
        if running and udp.get("listening"):
            break
        time.sleep(0.5)
    return {
        "ok": running,
        "running": running,
        "already_running": already,
        "headless": using_headless,
        "path": str(host_path),
        "udp_listening": bool(udp.get("listening")),
    }


def stop_openuu_host() -> dict[str, Any]:
    if platform.system() == "Darwin":
        if _remote_plist_path().is_file():
            uid = getattr(os, "getuid", lambda: 0)()
            subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(_remote_plist_path())], capture_output=True, timeout=8)
        subprocess.run(["pkill", "-TERM", "-f", "DailyPilotRemote.app/Contents/MacOS/DailyPilotRemote"], capture_output=True, timeout=5)
        subprocess.run(["osascript", "-e", 'tell application "OpenUU" to quit'], capture_output=True, timeout=10)
        time.sleep(0.6)
        if is_openuu_running():
            subprocess.run(["pkill", "-f", "(DailyPilotRemote\\.app/Contents/MacOS/DailyPilotRemote|OpenUU\\.app/Contents/MacOS/OpenUU)"], capture_output=True, timeout=5)
    elif platform.system() == "Windows" and is_openuu_running():
        done = win_host.stop()
        if not done["ok"]:
            return {**done, "running": is_openuu_running()}
    return {"ok": not is_openuu_running(), "running": is_openuu_running()}


def remote_state(secret: bool = False) -> dict[str, Any]:
    """For the phone, before it opens the whole screen: can it, and if not, what to say to the AI on the computer.
    secret: with the PIN. A phone that was connected before this was installed never got one."""
    if is_openuu_running():
        pin = str(load_secrets().get(OPENUU_PIN_SECRET_KEY, "")).strip() if secret else ""
        port = int((load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT)
        return {"ok": True, "ready": True, "why": "", **({"pin": pin, "port": port} if pin else {})}
    there = find_openuu_host() is not None
    say = "「打开整屏实时控制」" if there else "「装上整屏实时控制」"
    return {"ok": True, "ready": False, "why": f"这台电脑{'上的「整屏实时控制」没在运行' if there else '还没装「整屏实时控制」'}。对电脑上的 AI 说{say}就行。看桌面静图、收发消息不受影响。"}


def pc_status() -> dict[str, Any]:
    cfg = load_config().get("pc_remote") or {}
    port = int(cfg.get("port") or OPENUU_PORT)
    host_path = find_openuu_host()
    net = detect_network_ips()
    ident = read_openuu_identity()
    running = is_openuu_running()
    udp = check_udp_listening(port)
    sec = load_secrets()
    pin_set = bool(str(sec.get(OPENUU_PIN_SECRET_KEY, "")).strip())
    permissions_needed = False
    permissions_hint = ""
    if platform.system() == "Darwin" and not udp.get("listening"):
        log_path = Path.home() / "Library" / "Logs" / "OpenUU" / "openuu.log"
        if log_path.is_file():
            try:
                raw = log_path.read_bytes()[-2048:].decode("utf-8", errors="ignore")
                if "缺少屏幕录制/辅助功能权限" in raw:
                    permissions_needed = True
                    permissions_hint = "请在「系统设置 → 隐私与安全性」里给 OpenUU 开启「屏幕录制」与「辅助功能」，然后重启 OpenUU。"
            except Exception:
                pass
    out: dict[str, Any] = {
        "ok": True,
        "engine": "openuu",
        "version": OPENUU_VERSION,
        "os": _host_os_key(),
        "host_name": _host_display_name(),
        "installed": host_path is not None,
        "path": str(host_path) if host_path else "",
        "running": running,
        "port": port,
        "udp_listening": bool(udp.get("listening")),
        "pin_configured": pin_set,
        "remote_launch_agent": platform.system() == "Darwin" and _remote_plist_path().is_file(),
        "identity_found": bool(ident.get("found")),
        "device_id": ident.get("device_id", ""),
        "device_code": ident.get("device_code", ""),
        "lan_ips": net["lan_ips"],
        "tailscale_ip": net["tailscale_ip"],
    }
    if permissions_needed:
        out["permissions_needed"] = True
        out["permissions_hint"] = permissions_hint
    try:
        from daily_pilot.hub.daemon import hub_status

        out["hub"] = hub_status()
    except Exception as exc:
        out["hub"] = {"ok": False, "running": False, "error": str(exc)}
    return out


def build_pair_payload(port: int = OPENUU_PORT, host_name: str | None = None, include_pin: bool = True) -> dict[str, Any]:
    from daily_pilot.hub.daemon import hub_port
    from daily_pilot.hub.server import get_or_create_hub_token

    net = detect_network_ips()
    ident = read_openuu_identity()
    sec = load_secrets()
    pin = str(sec.get(OPENUU_PIN_SECRET_KEY, "") or ident.get("pin") or "").strip()
    name = (host_name or "").strip() or _host_display_name()
    payload: dict[str, Any] = {
        "name": name,
        "os": _host_os_key(),
        "port": int(port),
        "hub_port": int(hub_port()),
        "lan_ips": net["lan_ips"],
        "tailscale_ip": net["tailscale_ip"],
        "device_id": ident.get("device_id", ""),
        "device_code": ident.get("device_code", ""),
    }
    if include_pin and pin:
        payload["pin"] = pin
    if include_pin:
        payload["hub_token"] = get_or_create_hub_token()
        from daily_pilot.hub.server import get_hub_cert_sha256
        cert_sha = get_hub_cert_sha256()
        if cert_sha:
            payload["hub_cert_sha256"] = cert_sha
    return payload


def redact_pair_payload(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    if "pin" in out:
        out["pin"] = "***"
        out["pin_configured"] = True
    if "hub_token" in out:
        out["hub_token"] = "***"
        out["hub_token_configured"] = True
    return out


def pair_with_phone(serial: str | None = None, host_name: str | None = None, port: int = OPENUU_PORT) -> dict[str, Any]:
    from daily_pilot.phone.bridge import bridge_get_json, bridge_post_json
    from daily_pilot.phone.companion import ctl_call

    payload = build_pair_payload(port=port, host_name=host_name, include_pin=True)
    if not payload.get("lan_ips") and not payload.get("tailscale_ip") and not payload.get("device_code"):
        return {"ok": False, "error": "本机未检测到可用局域网 IP、Tailscale IP 或 9 位设备码"}

    transport = ""
    pair_res = bridge_post_json("/pc/pair", payload, timeout=10.0)
    if pair_res.get("ok"):
        transport = "companion_bridge"
    else:
        ctl_res = ctl_call("pc_pair", payload=payload, serial=serial, allow_bridge_fallback=False)
        if ctl_res.get("ok"):
            pair_res = ctl_res.get("data") if isinstance(ctl_res.get("data"), dict) else ctl_res
            transport = "adb_ctl"
        else:
            b_err = str(pair_res.get("error") or "").strip()
            a_err = str(ctl_res.get("error") or "").strip()
            parts = []
            if b_err:
                parts.append(f"无线桥接：{b_err}")
            if a_err:
                parts.append(f"ADB：{a_err}")
            from daily_pilot.pc.link import ASK_USER, pc_link

            made = pc_link(open_page=False, start=False)
            scan = {k: made[k] for k in ("link", "page", "expires_in_s") if made.get("ok")}
            return {
                "ok": False,
                "error": "；".join(parts) if parts else "无法连接手机端完成配对",
                **{k: ctl_res[k] for k in ("title", "user_action") if ctl_res.get(k)},  # what the user has to do on the phone
                "payload": redact_pair_payload(payload),
                **scan,
                "next": f"不插线也能连：运行 `daily-pilot pc link`，电脑上会打开二维码，对用户说「{ASK_USER}」" + ("；或者把 link 单独发给他本人，粘贴到手机的同一页里" if scan else ""),
            }

    # Read back host list to verify persistence on phone
    verify_res: dict[str, Any] = {}
    if transport == "companion_bridge":
        verify_res = bridge_get_json("/pc/list", timeout=8.0)
    else:
        vr = ctl_call("pc_list", serial=serial, allow_bridge_fallback=False)
        verify_res = vr.get("data") if isinstance(vr.get("data"), dict) else vr

    hosts = verify_res.get("hosts") if isinstance(verify_res.get("hosts"), list) else []
    matched = any(h.get("id") == pair_res.get("host_id") or h.get("name") == payload["name"] for h in hosts if isinstance(h, dict))
    out = {
        "ok": bool(pair_res.get("ok") and matched),
        "transport": transport,
        "paired": bool(pair_res.get("ok")),
        "verified_on_phone": matched,
        "host_id": pair_res.get("host_id", ""),
        "host_count": len(hosts),
        "payload": redact_pair_payload(payload),
    }
    if len(hosts) > 1:
        out["hint"] = f"手机上现在有 {len(hosts)} 台电脑：「电脑」页右上角点电脑的名字就能换到「{payload['name']}」。"
    return out


def setup_pc_remote(
    pin: str | None = None,
    port: int = OPENUU_PORT,
    host_name: str | None = None,
    force_install: bool = False,
    serial: str | None = None,
    skip_pair: bool = False,
) -> dict[str, Any]:
    windows = platform.system() == "Windows"
    old_port, old_pin = int((load_config().get("pc_remote") or {}).get("port") or OPENUU_PORT), str(load_secrets().get(OPENUU_PIN_SECRET_KEY, "")).strip()
    if windows:  # the service is given the PIN and the port while it is installed
        cfg = ensure_host_configured(pin=pin, port=port, host_name=host_name)
    inst = install_openuu_host(force=force_install or windows and (bool(pin) or int(port) != old_port))
    if not inst.get("ok"):
        if windows and old_pin:  # the one that runs goes on with those
            ensure_host_configured(pin=old_pin, port=old_port, host_name=host_name)
        return {"ok": False, "step": "install", **inst}
    if not windows:
        cfg = ensure_host_configured(pin=pin, port=port, host_name=host_name)
    start = start_openuu_host(wait_sec=5.0)
    try:
        from daily_pilot.hub.daemon import start_hub

        hub = start_hub()
    except Exception as exc:
        hub = {"ok": False, "error": str(exc)}
    pair: dict[str, Any] = {"skipped": True}
    if not skip_pair:
        pair = pair_with_phone(serial=serial, host_name=cfg["host_name"], port=port)
    st = pc_status()
    hints: list[str] = []
    if platform.system() == "Darwin":
        hints.append("如手机连接后画面黑屏或鼠标点不动，请在「系统设置 → 隐私与安全性」里给 OpenUU 开启「屏幕录制」与「辅助功能」。")
    return {
        "ok": bool(inst.get("ok") and cfg.get("ok") and start.get("ok") and (skip_pair or pair.get("ok"))),
        "install": inst,
        "config": cfg,
        "host": start,
        "hub": hub,
        "pair": pair,
        "status": st,
        "hints": hints,
        **({"next": pair["next"]} if pair.get("next") else {}),
    }
