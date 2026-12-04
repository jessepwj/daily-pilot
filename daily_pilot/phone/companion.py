"""Install, grant permissions, self-test, fix, and pull data from Daily Pilot Android Companion."""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from daily_pilot import APP_PACKAGE, APP_PROVIDER_AUTHORITY, REPO_ROOT, __version__
from daily_pilot.config import bin_dir, load_config, load_state, update_state
from daily_pilot.phone.adb import probe_device_info, resolve_target_serial, run_adb
from daily_pilot.phone.brands import get_brand_guide, translate_adb_error

RUNTIME_PERMISSIONS = [
    ("android.permission.RECORD_AUDIO", 23),
    ("android.permission.ACCESS_FINE_LOCATION", 23),
    ("android.permission.ACCESS_COARSE_LOCATION", 23),
    ("android.permission.ACCESS_BACKGROUND_LOCATION", 29),
    ("android.permission.POST_NOTIFICATIONS", 33),
    ("android.permission.READ_PHONE_STATE", 23),
    ("android.permission.READ_CALL_LOG", 23),
    ("android.permission.ACTIVITY_RECOGNITION", 29),
    ("android.permission.WRITE_SECURE_SETTINGS", 23),
]

# SMS read is OPT-IN ONLY (disabled by default for user privacy)
OPTIONAL_SMS_PERMISSIONS = [
    ("android.permission.READ_SMS", 23),
]

APPOPS_ALLOW = [
    "SYSTEM_ALERT_WINDOW",
    "GET_USAGE_STATS",
    "RUN_IN_BACKGROUND",
    "RUN_ANY_IN_BACKGROUND",
    "SCHEDULE_EXACT_ALARM",
    "RECORD_AUDIO",
]


def find_or_download_apk(apk_path: str | None = None) -> dict[str, Any]:
    if apk_path:
        p = Path(apk_path).expanduser()
        if p.is_file():
            return {"ok": True, "path": str(p), "source": "explicit"}
        return {"ok": False, "error": f"指定的 APK 不存在：{p}"}

    for cand in (
        bin_dir() / "daily-pilot-companion.apk",
        REPO_ROOT / "dist" / "daily-pilot-companion.apk",
        REPO_ROOT / "apps" / "android-companion" / "out" / "daily-pilot-companion.apk",
    ):
        if cand.is_file():
            return {"ok": True, "path": str(cand), "source": "local"}

    # Auto-download prebuilt APK from GitHub Releases
    cfg = load_config()
    repo = cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot")
    url = f"https://github.com/{repo}/releases/latest/download/daily-pilot-companion.apk"
    dest = bin_dir() / "daily-pilot-companion.apk"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"daily-pilot/{__version__}"})
        with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as out:
            out.write(resp.read())
        return {"ok": True, "path": str(dest), "source": "github_release"}
    except Exception as exc:
        return {
            "ok": False,
            "code": "ERR_NO_APK",
            "error": f"本地没有预编译 APK 且从 GitHub Release 下载失败：{exc}",
            "hint": "如果是开发者本地测试，可运行 `python scripts/build_android.py` 编译；普通用户请检查网络后重试。",
        }


def install_apk(apk_path: str | None = None, serial: str | None = None) -> dict[str, Any]:
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    info = probe_device_info(dev_serial)
    brand_key = info.get("brand_key", "generic")

    apk_res = find_or_download_apk(apk_path)
    if not apk_res.get("ok"):
        return apk_res

    proc = run_adb(["install", "-r", "-g", apk_res["path"]], serial=dev_serial, timeout=90)
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0 or "success" not in combined.lower():
        # Retry once without -g for ROMs that reject -g
        proc2 = run_adb(["install", "-r", apk_res["path"]], serial=dev_serial, timeout=90)
        combined2 = (proc2.stdout + "\n" + proc2.stderr).strip()
        if proc2.returncode != 0 or "success" not in combined2.lower():
            return {"ok": False, "device": info, **translate_adb_error(combined2 or combined, brand_key)}

    grant_res = grant_permissions(serial=dev_serial, brand_key=brand_key)
    update_state(installed_apk_version=__version__, pending_phone_apk_update="")
    return {
        "ok": True,
        "device": info,
        "apk": apk_res["path"],
        "grants": grant_res,
        "keep_alive_tips": get_brand_guide(brand_key)["keep_alive"],
    }


def grant_permissions(
    serial: str | None = None,
    brand_key: str = "generic",
    include_sms: bool | None = None,
) -> dict[str, Any]:
    """Grant runtime permissions, appops, notification listener, and battery whitelist (SMS is opt-in)."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    cfg = load_config().get("phone", {})
    pkg = cfg.get("app_package", APP_PACKAGE)
    want_sms = bool(cfg.get("allow_sms_read", False)) if include_sms is None else bool(include_sms)
    sdk_out = run_adb(["shell", "getprop", "ro.build.version.sdk"], serial=dev_serial, timeout=8).stdout.strip()
    dev_sdk = int(sdk_out) if sdk_out.isdigit() else 34
    all_candidates = list(RUNTIME_PERMISSIONS) + (OPTIONAL_SMS_PERMISSIONS if want_sms else [])
    perms_to_grant = [perm for perm, min_api in all_candidates if dev_sdk >= min_api]

    granted: list[str] = []
    failed: list[str] = []

    # HyperOS sometimes resets permissions right after install; wait briefly and apply twice if Xiaomi
    attempts = 2 if brand_key == "xiaomi" else 1
    for i in range(attempts):
        if i > 0:
            time.sleep(2.5)
        granted.clear()
        failed.clear()
        for perm in perms_to_grant:
            p = run_adb(["shell", "pm", "grant", pkg, perm], serial=dev_serial, timeout=8)
            if p.returncode == 0:
                granted.append(perm)
            else:
                failed.append(f"{perm}: {(p.stderr or p.stdout).strip()}")

        for op in APPOPS_ALLOW:
            run_adb(["shell", "appops", "set", pkg, op, "allow"], serial=dev_serial, timeout=8)

        for mop in get_brand_guide(brand_key).get("miui_appops", []):
            run_adb(["shell", "appops", "set", pkg, mop, "allow"], serial=dev_serial, timeout=8)

        run_adb(
            ["shell", "cmd", "notification", "allow_listener", f"{pkg}/{pkg}.Notif"],
            serial=dev_serial,
            timeout=8,
        )
        run_adb(["shell", "dumpsys", "deviceidle", "whitelist", f"+{pkg}"], serial=dev_serial, timeout=8)

    return {
        "ok": True,
        "package": pkg,
        "sms_permission_granted": want_sms,
        "granted_count": len(granted),
        "failed": failed,
    }


def ctl_call(method: str, payload: dict[str, Any] | None = None, serial: str | None = None) -> dict[str, Any]:
    """Call companion ContentProvider (`Ctl`) over ADB without opening any network port."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]

    cmd = ["shell", "content", "call", "--uri", f"content://{APP_PROVIDER_AUTHORITY}", "--method", method]
    if payload is not None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        b64 = base64.b64encode(raw).decode("ascii")
        # Ctl.java expects "b64:<base64>" for JSON arguments
        cmd.extend(["--arg", f"b64:{b64}"])

    proc = run_adb(cmd, serial=dev_serial, timeout=20)
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout).strip()}

    out = proc.stdout.strip()
    m_b64 = re.search(r"b64=([A-Za-z0-9+/=]+)", out)
    if m_b64:
        try:
            decoded = base64.b64decode(m_b64.group(1)).decode("utf-8", errors="replace")
            data = json.loads(decoded)
            return {"ok": bool(data.get("ok", True)) if isinstance(data, dict) else True, "data": data}
        except Exception:
            pass
    m_json = re.search(r"json=(\{.*\})", out, re.DOTALL)
    if m_json:
        try:
            data = json.loads(m_json.group(1))
            return {"ok": bool(data.get("ok", True)) if isinstance(data, dict) else True, "data": data}
        except Exception:
            pass
    return {"ok": False, "error": "伴侣 App 未返回预期协议数据（可能未安装或未打开）", "raw": out}


def pull_companion_data(serial: str | None = None, data_dir: Path | None = None) -> dict[str, Any]:
    """Safely pull companion logs/locations/notifications/recordings (never deletes old files by default)."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    cfg = load_config()
    pkg = cfg.get("phone", {}).get("app_package", APP_PACKAGE)
    base_dir = data_dir or (Path(cfg["paths"]["data_dir"]).expanduser() / "phone")
    base_dir.mkdir(parents=True, exist_ok=True)

    # Set non-destructive `pull_since` watermark on first run so existing personal recordings are never touched
    st = load_state()
    if not st.get("phone_pull_since"):
        since_iso = datetime.now(timezone.utc).isoformat()
        update_state(phone_pull_since=since_iso)

    remote_root = f"/sdcard/Android/data/{pkg}/files"
    ls_proc = run_adb(["shell", "ls", remote_root], serial=dev_serial, timeout=10)
    if ls_proc.returncode != 0:
        return {
            "ok": False,
            "error": "手机上未找到 Daily Pilot 数据目录（请先安装并打开一次 Daily Pilot App）",
            "raw": (ls_proc.stderr or ls_proc.stdout).strip(),
        }

    pulled: list[str] = []
    # Exact subdirs created by Store.dir(...) in Android companion app
    for sub in ("timeline", "notif", "rec", "events", "health"):
        check = run_adb(["shell", "test", "-d", f"{remote_root}/{sub}", "&&", "echo", "yes"], serial=dev_serial, timeout=8)
        if "yes" not in check.stdout:
            continue
        local_sub = base_dir / sub
        local_sub.mkdir(parents=True, exist_ok=True)
        p = run_adb(["pull", f"{remote_root}/{sub}/.", str(local_sub)], serial=dev_serial, timeout=120)
        if p.returncode == 0:
            pulled.append(sub)

    return {
        "ok": True,
        "serial": dev_serial,
        "dest": str(base_dir),
        "pulled_folders": pulled,
        "delete_after_pull": bool(cfg.get("phone", {}).get("delete_after_pull", False)),
    }
