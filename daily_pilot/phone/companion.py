"""Install, grant permissions, self-test, fix, and pull data from Daily Pilot Android Companion."""

from __future__ import annotations

import base64
import contextlib
import json
import re
import subprocess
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
    ("android.permission.RECORD_AUDIO", 23, 99),
    ("android.permission.ACCESS_FINE_LOCATION", 23, 99),
    ("android.permission.ACCESS_COARSE_LOCATION", 23, 99),
    ("android.permission.ACCESS_BACKGROUND_LOCATION", 29, 99),
    ("android.permission.POST_NOTIFICATIONS", 33, 99),
    ("android.permission.READ_PHONE_STATE", 23, 99),
    ("android.permission.ACTIVITY_RECOGNITION", 29, 99),
    ("android.permission.WRITE_SECURE_SETTINGS", 23, 99),
    ("android.permission.READ_EXTERNAL_STORAGE", 23, 32),
    ("android.permission.READ_MEDIA_AUDIO", 33, 99),
    ("android.permission.BLUETOOTH_SCAN", 31, 99),          # the glasses: finding them, talking to them,
    ("android.permission.BLUETOOTH_CONNECT", 31, 99),       # and joining their hotspot to fetch photos
    ("android.permission.NEARBY_WIFI_DEVICES", 33, 99),
]

# SMS read is OPT-IN ONLY (disabled by default for user privacy)
OPTIONAL_SMS_PERMISSIONS = [
    ("android.permission.READ_SMS", 23, 99),
]

APPOPS_ALLOW = [
    "SYSTEM_ALERT_WINDOW",
    "GET_USAGE_STATS",
    "RUN_IN_BACKGROUND",
    "RUN_ANY_IN_BACKGROUND",
    "SCHEDULE_EXACT_ALARM",
    "RECORD_AUDIO",
    "REQUEST_INSTALL_PACKAGES",
]


def _version_key(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text or "")[:4]) or (0,)


def find_bundled_artifact(filename: str, dev_out_dir: str, state_version_key: str) -> tuple[Path, str] | None:
    """Locate a phone-side file without touching the network.

    Order: a developer's fresh build (made after the copy in `prebuilt/`; an older one was left lying around), then
    whichever is newer of the copy shipped in `prebuilt/` and the copy a previous `daily-pilot update` downloaded.
    """
    shipped = REPO_ROOT / "prebuilt" / filename
    since = shipped.stat().st_mtime if shipped.is_file() else 0.0
    for cand in (REPO_ROOT / "dist" / filename, REPO_ROOT / dev_out_dir / filename):
        if cand.is_file() and cand.stat().st_mtime > since:
            return cand, "local_build"
    fetched = bin_dir() / filename
    if shipped.is_file() and fetched.is_file():
        shipped_ver = (REPO_ROOT / "prebuilt" / "VERSION").read_text(encoding="utf-8").strip() if (REPO_ROOT / "prebuilt" / "VERSION").is_file() else __version__
        fetched_ver = str(load_state().get(state_version_key) or "")
        return (fetched, "downloaded") if _version_key(fetched_ver) > _version_key(shipped_ver) else (shipped, "bundled")
    if shipped.is_file():
        return shipped, "bundled"
    if fetched.is_file():
        return fetched, "downloaded"
    return None


def find_or_download_apk(apk_path: str | None = None) -> dict[str, Any]:
    if apk_path:
        p = Path(apk_path).expanduser()
        if p.is_file():
            return {"ok": True, "path": str(p), "source": "explicit"}
        return {"ok": False, "error": f"指定的 APK 不存在：{p}"}

    found = find_bundled_artifact("daily-pilot-companion.apk", "apps/android-companion/out", "downloaded_apk_version")
    if found:
        return {"ok": True, "path": str(found[0]), "source": found[1]}

    # Last resort (a checkout without `prebuilt/`): fetch the released APK
    cfg = load_config()
    repo = cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot")
    url = f"https://github.com/{repo}/releases/latest/download/daily-pilot-companion.apk"
    dest = bin_dir() / "daily-pilot-companion.apk"
    try:
        from daily_pilot.net import download

        got = download(url, dest, timeout=60)
        return {"ok": True, "path": str(dest), "source": "github_release", "via": got["via"]}
    except Exception as exc:
        return {
            "ok": False,
            "code": "ERR_NO_APK",
            "error": f"本地没有手机 App 安装包，联网下载也失败了：{exc}",
            "hint": "重新下载一份完整的 Daily Pilot（里面的 prebuilt 文件夹自带安装包），或检查网络后重试。",
        }


_SILENT = "手机没有回话（网络卡住了）"


def _ask(args: list[str], serial: str, timeout: float = 8.0) -> subprocess.CompletedProcess[Any]:
    """`adb shell` to a phone that may be far away: through a relay it falls silent for some seconds now and then. It is
    asked once more then, and after that the rest goes on, for an install left half way is an app without its microphone."""
    for _ in range(2):
        try:
            return run_adb(["shell", *args], serial=serial, timeout=timeout)
        except subprocess.TimeoutExpired:
            pass
    return subprocess.CompletedProcess(args, 1, "", _SILENT)


def installed_app_version(serial: str) -> str:
    """The companion app's versionName on the phone ("" when it is not installed or the phone does not answer)."""
    try:
        proc = run_adb(["shell", "dumpsys", "package", APP_PACKAGE], serial=serial, timeout=20)
    except Exception:
        return ""
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("versionName="):
            return line.split("=", 1)[1].strip()
    return ""


def app_on_phone(serial: str) -> bool | None:
    """True / False when the phone itself says the companion app is / is not installed; None when it could not be
    asked (adb hiccup). Unlike `installed_app_version`, "could not ask" is not mistaken for "not installed"."""
    try:
        proc = run_adb(["shell", "pm", "list", "packages", APP_PACKAGE], serial=serial, timeout=20)
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return f"package:{APP_PACKAGE}" in (proc.stdout or "").split()


def _recording_is_back(serial: str, wait_s: float = 30.0) -> bool | None:
    """Did the recorder come back after an update? None: it is not meant to record now, or cannot be asked. A phone that
    sleeps gives the microphone back only once the app has lit the screen for a moment. For some seconds it still says
    "recording" from before; a recorder that lives goes on counting."""
    end, before = time.monotonic() + wait_s, None
    while True:
        got = ctl_call("rec", payload={"cmd": "status"}, serial=serial).get("data")
        if not isinstance(got, dict) or not got.get("enabled") or not got.get("should_record"):
            return None
        beat = float(got.get("last_beat_ms") or 0)
        if got.get("state") == "recording" and before is not None and beat > before:
            return True
        if time.monotonic() > end:
            return False
        before = beat
        time.sleep(2.0)


def install_apk(
    apk_path: str | None = None,
    serial: str | None = None,
    chat_preview: bool | None = None,
    enable_recording: bool | None = None,
    recording_on_fresh: bool = False,
) -> dict[str, Any]:
    """Install the companion app and grant what it needs. `chat_preview=False`: the user said beforehand that
    chat notices should be counted only, so that is written before the app is allowed to read notifications.
    `enable_recording=True` (used by `phone setup`): turn on all-day recording and default 23:00-07:00 quiet hours.
    `recording_on_fresh=True` with `enable_recording=None`: do that only when the app was not on the phone yet, so
    running `phone setup` again to repair a connection never turns back on what the user switched off."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    info = probe_device_info(dev_serial)
    brand_key = info.get("brand_key", "generic")

    apk_res = find_or_download_apk(apk_path)
    if not apk_res.get("ok"):
        return apk_res
    default_on_if_fresh = recording_on_fresh and enable_recording is None
    app_was_there = app_on_phone(dev_serial) if default_on_if_fresh else None   # asked before `install -r` puts it there

    try:
        proc = run_adb(["install", "-r", "-g", apk_res["path"]], serial=dev_serial, timeout=240)
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0 or "success" not in combined.lower():
            # Retry once without -g for ROMs that reject -g
            proc2 = run_adb(["install", "-r", apk_res["path"]], serial=dev_serial, timeout=240)
            combined2 = (proc2.stdout + "\n" + proc2.stderr).strip()
            if proc2.returncode != 0 or "success" not in combined2.lower():
                return {"ok": False, "device": info, **translate_adb_error(combined2 or combined, brand_key)}
    except subprocess.TimeoutExpired:
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            heal_permissions(dev_serial)      # it may have been installed all the same, and then without them; but not its access to notices: chat_preview is not written yet
        return {"ok": False, "device": info, "code": "ERR_INSTALL_SLOW", "error": "往手机传安装包，传了四分钟还没传完。",
                "fix": "把手机用数据线连上电脑，或者让手机和电脑连同一个 Wi-Fi，再运行一次同样的命令。"}

    chat_res: dict[str, Any] | None = None
    if chat_preview is not None:     # before the notification access is granted: nothing is kept that was not agreed to
        chat_res = ctl_call("set_config", payload={"mod_notif_cfg.chat_preview": bool(chat_preview)}, serial=dev_serial)
        if chat_preview is False and not chat_res.get("ok"):
            return {"ok": False, "device": info, "code": "ERR_CHAT_PREVIEW_NOT_SET",
                    "error": "App 装上了，但没能先把「微信消息只记条数」写进去，所以还没有给它读通知的权限。",
                    "fix": "再运行一次同样的命令；还不行就先不带 --chat-preview 装好，再运行 daily-pilot phone privacy set --chat-preview off。",
                    "detail": chat_res}
    grant_res = grant_permissions(serial=dev_serial, brand_key=brand_key)
    from daily_pilot.phone.bridge import pair_bridge_via_adb
    from daily_pilot.record.retention import sync_phone_cleanup_config

    warnings: list[str] = []
    try:      # what the phone says it has, not what was sent to it
        healed = heal_permissions(dev_serial)
        missing = healed.get("still_missing") or ([] if healed.get("ok") else healed.get("lost")) or []
        told = True
    except (subprocess.TimeoutExpired, OSError):
        missing, told = [], False
    if not told:
        warnings.append("App 装好了，但手机一直没回话，没能核对权限补全了没有。等手机连稳了再运行一次同样的命令，或用 daily-pilot doctor 核对。")
    if missing:
        warnings.append("App 装好了，但手机没让它拿回这些权限：" + "、".join(p.rsplit(".", 1)[-1] for p in missing)
                        + "。在手机的「设置 → 应用 → Daily Pilot → 权限」里打开，再用 daily-pilot doctor 核对。")
    bridge_res = pair_bridge_via_adb(serial=dev_serial)
    cleanup_sync = sync_phone_cleanup_config(serial=dev_serial)
    if default_on_if_fresh:
        if app_was_there is False:
            enable_recording = True
        elif app_was_there is None:   # could not tell a first install from a repair: leave what the user chose alone
            warnings.append("没能确认这部手机以前有没有装过 App，所以没有改动录音设置。要开录音请运行 daily-pilot phone rec on 和 "
                            "daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false；不想开就不用管。")
    rec_res: dict[str, Any] | None = None
    if enable_recording is True:
        rec_res = rec_control("on", serial=dev_serial)
        try:
            cur_cfg = ((ctl_call("get_config", serial=dev_serial).get("data") or {}).get("config") or {})
            rec_cfg = cur_cfg.get("mod_rec_cfg") if isinstance(cur_cfg.get("mod_rec_cfg"), dict) else {}
            if "night_enabled" not in rec_cfg:
                # night_home_only=False: the app's own default is "stop only when at home", and with no home set it never
                # stops; the promise to the user is "23:00-07:00 not recorded", so stop at night wherever they are.
                rec_res["night_quiet"] = configure_privacy(serial=dev_serial, night_range="23:00-07:00", night_home_only=False)
        except Exception as exc:
            rec_res["night_quiet"] = {"ok": False, "error": f"没能设夜间停录：{exc}"}
        night = rec_res.get("night_quiet")
        if not rec_res.get("ok") or (isinstance(night, dict) and not night.get("ok", True)):
            warnings.append("App 装好了，但全天录音或夜间 23:00-07:00 停录没设成功：请再运行 daily-pilot phone rec on 和 "
                            "daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false，然后用 daily-pilot phone rec status 核对。")
    elif enable_recording is False:
        rec_res = rec_control("off", serial=dev_serial)
    if not warnings and enable_recording is not False and _recording_is_back(dev_serial) is False:
        warnings.append("App 装好了，但录音还没接着录：把手机解锁、打开一次 Daily Pilot 就会恢复，再用 daily-pilot phone rec status 核对。")
    update_state(installed_apk_version=installed_app_version(dev_serial), pending_phone_apk_update="")   # unknown stays "": the next update asks the phone
    if chat_preview is False:
        try:   # they said no before it was installed: the organizer is not to suggest it again
            from daily_pilot.record.packer import dismiss_optimization_hint

            dismiss_optimization_hint("chat_preview_off")
        except Exception:
            pass
    return {
        **({"chat_preview": bool(chat_preview)} if chat_preview is not None else {}),
        **({"recording": rec_res} if rec_res is not None else {}),
        **({"warning": " ".join(warnings)} if warnings else {}),
        "ok": True,
        "device": info,
        "apk": apk_res["path"],
        "grants": grant_res,
        "wireless_bridge": bridge_res,
        "cleanup_sync": cleanup_sync,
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
    silent = 0

    def ask(args: list[str], serial: str) -> subprocess.CompletedProcess[Any]:
        """Three times without a word: it is gone, and a hundred more questions of sixteen seconds do not bring it back."""
        nonlocal silent
        if silent >= 3:
            return subprocess.CompletedProcess(args, 1, "", _SILENT)
        r = _ask(args, serial)
        silent = silent + 1 if r.stderr == _SILENT else 0
        return r

    sdk_out = ask(["getprop", "ro.build.version.sdk"], dev_serial).stdout.strip()
    dev_sdk = int(sdk_out) if sdk_out.isdigit() else 34
    eff_brand = brand_key
    if not eff_brand or eff_brand == "generic":
        try:
            eff_brand = str(probe_device_info(dev_serial).get("brand_key") or "generic")
        except Exception:
            eff_brand = "generic"
    all_candidates = list(RUNTIME_PERMISSIONS) + (OPTIONAL_SMS_PERMISSIONS if want_sms else [])
    perms_to_grant = [perm for perm, min_api, max_api in all_candidates if min_api <= dev_sdk <= max_api]

    granted: list[str] = []
    failed: list[str] = []

    # HyperOS sometimes resets permissions right after install; wait briefly and apply twice if Xiaomi
    attempts = 2 if eff_brand == "xiaomi" else 1
    miui_ops = list(get_brand_guide(eff_brand).get("miui_appops", []))
    for i in range(attempts):
        if i > 0:
            time.sleep(2.5)
        granted.clear()
        failed.clear()
        for perm in perms_to_grant:
            p = ask(["pm", "grant", pkg, perm], dev_serial)
            if p.returncode == 0:
                granted.append(perm)
            else:
                failed.append(f"{perm}: {(p.stderr or p.stdout).strip()}")

        for op in APPOPS_ALLOW:
            ask(["appops", "set", pkg, op, "allow"], dev_serial)
            if op == "SYSTEM_ALERT_WINDOW":
                # Android 13+/14 HyperOS may evaluate Settings.canDrawOverlays() against the UID-scoped op.
                ask(["appops", "set", "--uid", pkg, op, "allow"], dev_serial)

        if dev_sdk >= 33:
            ask(["appops", "set", pkg, "ACCESS_RESTRICTED_SETTINGS", "allow"], dev_serial)

        for mop in miui_ops:
            ask(["appops", "set", pkg, mop, "allow"], dev_serial)
            ask(["appops", "set", "--uid", pkg, mop, "allow"], dev_serial)

        ask(["cmd", "notification", "allow_listener", f"{pkg}/{pkg}.Notif"], dev_serial)
        ask(["dumpsys", "deviceidle", "whitelist", f"+{pkg}"], dev_serial)

    return {
        "ok": True,
        "package": pkg,
        "brand_key": eff_brand,
        "sms_permission_granted": want_sms,
        "granted_count": len(granted),
        "failed": failed,
    }


# Added in 1.6.1 for the glasses: granted back only on phones where they were seen granted before (not pushed on
# people who never gave them)
_GLASSES_PERMISSIONS = {"android.permission.BLUETOOTH_SCAN", "android.permission.BLUETOOTH_CONNECT", "android.permission.NEARBY_WIFI_DEVICES"}
HEAL_RETRY_S = 6 * 3600


def permission_state(serial: str, pkg: str | None = None) -> dict[str, Any] | None:
    """The app's runtime permissions for the phone's main user: {"granted": [...], "taken": [...]}, where "taken"
    are ours, for this Android version, not granted, and not turned off by the person (USER_SET / USER_FIXED).
    None when it cannot be read. Some phones (HyperOS) take them all back after a restart, and recording then
    stops without a word until someone grants them again."""
    pkg = pkg or load_config().get("phone", {}).get("app_package", APP_PACKAGE)
    out = run_adb(["shell", "dumpsys", "package", pkg], serial=serial, timeout=15).stdout or ""
    m = re.search(r"(?ms)^\s*User 0:.*?(?=^\s*User \d+:|\Z)", out)     # not a second space (Xiaomi's XSpace, user 999)
    if not m or "runtime permissions:" not in m.group(0):
        return None
    sdk_out = run_adb(["shell", "getprop", "ro.build.version.sdk"], serial=serial, timeout=8).stdout.strip()
    sdk = int(sdk_out) if sdk_out.isdigit() else 34
    ours = {perm for perm, lo, hi in RUNTIME_PERMISSIONS if lo <= sdk <= hi}
    granted, taken, off = [], [], []
    for perm, ok, flags in re.findall(r"(android\.permission\.[A-Z_]+): granted=(true|false)(?:, flags=\[([^\]]*)\])?", m.group(0)):
        if perm not in ours:
            continue
        if ok == "true":
            granted.append(perm)
        elif "USER_SET" not in flags and "USER_FIXED" not in flags:
            taken.append(perm)          # what HyperOS takes back on a restart carries no USER_SET (seen on a real phone)
        else:
            off.append(perm)
    return {"granted": sorted(set(granted)), "taken": sorted(set(taken)), "left_alone": sorted(set(off))}


def lost_permissions(serial: str, pkg: str | None = None) -> list[str] | None:
    """What a restart took back and should be granted again (None when it cannot be read)."""
    st = permission_state(serial, pkg)
    if st is None:
        return None
    seen = _seen_permissions(_phone_key(serial))
    return [p for p in st["taken"] if p not in _GLASSES_PERMISSIONS or p in seen]


def _phone_key(serial: str) -> str:
    """Which phone: the alias it was set up under (its serial changes between USB and wireless), else the serial."""
    try:
        from daily_pilot.config import load_devices

        return str(load_devices().get("default") or "") or serial
    except Exception:
        return serial


def _seen_permissions(key: str) -> set[str]:
    seen = load_state().get("phone_permissions_seen") or {}
    if isinstance(seen, list):          # 1.6.1 before release kept one list for every phone
        return set(seen)
    return set(seen.get(key) or []) if isinstance(seen, dict) else set()


def heal_permissions(serial: str | None = None) -> dict[str, Any]:
    """Grant again only what was taken back, only on this computer's own phone when adb already has it, and not
    the same failure again within HEAL_RETRY_S (a phone that refuses `pm grant` would otherwise be asked every pull)."""
    from daily_pilot.phone.adb import connected_registered_serial

    dev_serial = serial or connected_registered_serial()
    if not dev_serial:
        return {"ok": True, "skipped": "no adb"}
    pkg = load_config().get("phone", {}).get("app_package", APP_PACKAGE)
    st = permission_state(dev_serial, pkg)
    if st is None:
        return {"ok": False, "error": "读不到 App 的权限（没装、或 dumpsys 出错）"}
    key = _phone_key(dev_serial)
    before = _seen_permissions(key)
    seen = before | set(st["granted"])
    raw = load_state().get("phone_permissions_seen")
    if seen != before or not isinstance(raw, dict):
        allseen = dict(raw) if isinstance(raw, dict) else {}
        allseen[key] = sorted(seen)
        update_state(phone_permissions_seen=allseen)
    lost = [p for p in st["taken"] if p not in _GLASSES_PERMISSIONS or p in seen]
    # turned off by the person: not touched. Said once when that changes (recording does not work without the
    # microphone, say), not on every pull: it is the person's own choice.
    quiet: dict[str, Any] = {"left_alone": st["left_alone"]} if st["left_alone"] else {}
    told = sorted(load_state().get("phone_permissions_left_alone") or [])
    if told != st["left_alone"]:
        update_state(phone_permissions_left_alone=st["left_alone"])
        if [p for p in st["left_alone"] if p not in told]:
            quiet["left_alone_new"] = [p for p in st["left_alone"] if p not in told]
    if not lost:
        if (load_state().get("phone_permissions_heal") or {}).get("still_missing"):
            update_state(phone_permissions_heal={"t": time.time(), "still_missing": []})     # doctor stops saying so
        return {"ok": True, "lost": [], **quiet}
    last = load_state().get("phone_permissions_heal") or {}
    if sorted(last.get("still_missing") or []) == lost and time.time() - float(last.get("t") or 0) < HEAL_RETRY_S:
        return {"ok": False, "lost": lost, "skipped": "上次补授没成功，6 小时内不再试"}
    failed = []
    for perm in lost:
        p = _ask(["pm", "grant", pkg, perm], dev_serial)
        if p.returncode != 0:
            failed.append(f"{perm}: {(p.stderr or p.stdout).strip()[:120]}")
    after = permission_state(dev_serial, pkg) or {"taken": lost}
    still = [p for p in lost if p in after["taken"]]
    update_state(phone_permissions_heal={"t": time.time(), "still_missing": still})
    return {"ok": not still, "lost": lost, "granted_again": [p for p in lost if p not in still], "still_missing": still,
            **({"failed": failed} if failed else {}), **quiet}


def ctl_call(
    method: str,
    payload: dict[str, Any] | None = None,
    serial: str | None = None,
    raw_arg: str | None = None,
    allow_bridge_fallback: bool = True,
) -> dict[str, Any]:
    """Call companion ContentProvider (`Ctl`) over ADB, falling back to LAN/Tailscale Bridge if ADB is offline."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        if allow_bridge_fallback:
            from daily_pilot.phone.bridge import bridge_ctl

            br = bridge_ctl(method, payload=payload, raw_arg=raw_arg)
            if br.get("ok"):
                return br
        return target
    dev_serial = target["serial"]

    cmd = ["shell", "content", "call", "--uri", f"content://{APP_PROVIDER_AUTHORITY}", "--method", method]
    if raw_arg is not None:
        cmd.extend(["--arg", raw_arg])
    elif payload is not None:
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
    """Safely pull companion logs/locations/notifications/recordings (ADB first, seamless Bridge fallback)."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_pull

        br = bridge_pull(data_dir=data_dir)
        if br.get("ok"):
            return br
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

    # small files the app keeps until it sees them taken (not under any of the folders above): the to-dos ticked on
    # the phone, and what was said on a comic
    def pull_small(rel: str) -> str:
        local = base_dir / rel
        has = run_adb(["shell", f"test -f '{remote_root}/{rel}' && echo __YES || echo __NO"], serial=dev_serial, timeout=8)
        out = has.stdout or ""
        if has.returncode == 0 and "__YES" in out:
            local.parent.mkdir(parents=True, exist_ok=True)
            tmp = local.with_suffix(".part")
            if run_adb(["pull", f"{remote_root}/{rel}", str(tmp)], serial=dev_serial, timeout=30).returncode == 0 and tmp.is_file():
                tmp.replace(local)
                return "pulled"
            return "failed"
        if has.returncode == 0 and "__NO" in out:
            try:
                local.unlink()
            except OSError:
                pass
            return "absent"
        return "failed"

    todo_marks = pull_small("todo/marks.jsonl")
    said = pull_small("say/notes.jsonl")

    call_rec_res: dict[str, Any] = {"pulled_sources": [], "skipped": True}
    if cfg.get("phone", {}).get("pull_system_call_rec", True):
        call_rec_res = pull_call_recordings(serial=dev_serial, data_dir=base_dir)

    from daily_pilot.record.retention import confirm_pulled_phone_files

    confirm_res = confirm_pulled_phone_files(base_dir=base_dir, serial=dev_serial)

    return {
        "ok": True,
        "serial": dev_serial,
        "dest": str(base_dir),
        "pulled_folders": pulled,
        "todo_marks": todo_marks,
        "said": said,
        "call_recordings": call_rec_res,
        "phone_confirm": confirm_res,
        "delete_after_pull": bool(cfg.get("retention", {}).get("phone_confirm_after_pull", True)),
    }


def _candidate_call_rec_dirs(brand_key: str) -> list[tuple[str, str]]:
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for key in (brand_key, "generic"):
        for src, path in get_brand_guide(key).get("call_rec_dirs", []):
            if path not in seen:
                seen.add(path)
                out.append((src, path))
    return out


def pull_call_recordings(serial: str | None = None, data_dir: Path | None = None) -> dict[str, Any]:
    """Pull system-built-in Phone / WeChat call recordings (read-only, never deletes phone files)."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    info = probe_device_info(dev_serial)
    brand_key = info.get("brand_key", "generic")
    cfg = load_config()
    base_dir = data_dir or (Path(cfg["paths"]["data_dir"]).expanduser() / "phone")
    call_root = base_dir / "call_rec"

    pulled_sources: list[dict[str, Any]] = []
    for src_name, remote_dir in _candidate_call_rec_dirs(brand_key):
        chk = run_adb(["shell", "test", "-d", remote_dir, "&&", "echo", "yes"], serial=dev_serial, timeout=8)
        if "yes" not in chk.stdout:
            continue
        ls = run_adb(["shell", "ls", remote_dir], serial=dev_serial, timeout=10)
        files = [f.strip() for f in ls.stdout.splitlines() if f.strip()]
        if not files:
            continue
        local_dest = call_root / src_name
        local_dest.mkdir(parents=True, exist_ok=True)
        p = run_adb(["pull", f"{remote_dir}/.", str(local_dest)], serial=dev_serial, timeout=180)
        if p.returncode == 0:
            pulled_sources.append({
                "source": src_name,
                "remote_dir": remote_dir,
                "local_dir": str(local_dest),
                "file_count": len(files),
            })

    return {
        "ok": True,
        "brand": brand_key,
        "pulled_sources": pulled_sources,
        "has_call_recordings": len(pulled_sources) > 0,
    }


def call_rec_status(serial: str | None = None) -> dict[str, Any]:
    """Check system Phone/WeChat call recordings (ADB or Wireless Bridge) and return AI auto-configure plan."""
    from daily_pilot.config import load_devices

    target = resolve_target_serial(serial)
    found: list[dict[str, Any]] = []
    info: dict[str, Any] = {}
    brand_key = "generic"

    if target.get("ok"):
        dev_serial = target["serial"]
        info = probe_device_info(dev_serial)
        brand_key = info.get("brand_key", "generic")
        for src_name, remote_dir in _candidate_call_rec_dirs(brand_key):
            chk = run_adb(["shell", "test", "-d", remote_dir, "&&", "echo", "yes"], serial=dev_serial, timeout=8)
            if "yes" not in chk.stdout:
                continue
            ls = run_adb(["shell", "ls", remote_dir], serial=dev_serial, timeout=10)
            audio_files = [
                f.strip() for f in ls.stdout.splitlines()
                if f.strip().lower().endswith((".mp3", ".m4a", ".wav", ".aac", ".amr", ".opus", ".ogg"))
            ]
            found.append({"source": src_name, "remote_dir": remote_dir, "audio_count": len(audio_files)})
    else:
        from daily_pilot.phone.bridge import _http_json, resolve_bridge

        ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)
        if not ep.get("ok"):
            return target
        reg = load_devices()
        entry = reg.get("devices", {}).get(reg.get("default", ""), {})
        brand_key = str(entry.get("brand_key", "generic") or "generic")
        info = entry
        try:
            cl = _http_json(ep["host"], ep["port"], ep["token"], "/call_rec/list", timeout=10.0)
            counts: dict[str, int] = {}
            for item in (cl.get("entries") or []):
                s = str(item.get("src", "call"))
                counts[s] = counts.get(s, 0) + 1
            for s, c in counts.items():
                found.append({"source": s, "remote_dir": f"bridge://{s}", "audio_count": c})
        except Exception:
            pass

    guide = get_brand_guide(brand_key)
    return {
        "ok": True,
        "device": info,
        "brand": brand_key,
        "detected_dirs": found,
        "has_recordings": any(d["audio_count"] > 0 for d in found),
        "why_system_recorder": (
            "Android 系统限制第三方 App 在通话/微信语音期间获取对方声音（伴侣 App 会自动暂停并在挂断后续录）。"
            "开启手机自带「普通电话自动录音 + 微信/应用通话自动录音」后，Daily Pilot（ADB 和免 ADB 无线通道均可）会自动拉取并按双声道区分对方与本方。"
        ),
        "ai_auto_configure_plan": {
            "rule": "请由 AI 直接操控手机打开下面对应 App 的设置页替用户开启开关（不要把步骤丢给用户自己翻菜单）；只有亲自核实该机型系统确实没有某项开关时，才如实告知用户。",
            "dialer_pkgs": guide.get("dialer_pkgs", []),
            "recorder_pkgs": guide.get("recorder_pkgs", []),
            "steps": guide.get("call_recording", []),
        },
        "enable_guide": guide.get("call_recording", []),
    }


def rec_control(action: str = "status", minutes: int = 0, serial: str | None = None) -> dict[str, Any]:
    """Enable/disable or control the companion app's all-day microphone recording module."""
    act = (action or "status").strip().lower()
    if act == "on":
        m = ctl_call("module", raw_arg="rec:on", serial=serial)
        if not m.get("ok"):
            return m
        r = ctl_call("rec", payload={"cmd": "start", "minutes": max(0, int(minutes))}, serial=serial)
        return {"ok": r.get("ok", True), "action": "on", "module": m.get("data"), "rec": r.get("data")}
    if act == "off":
        m = ctl_call("module", raw_arg="rec:off", serial=serial)
        return {"ok": m.get("ok", True), "action": "off", "module": m.get("data")}
    if act in ("status", "start", "stop", "pause", "resume"):
        payload: dict[str, Any] = {"cmd": act}
        if minutes and minutes > 0:
            payload["minutes"] = int(minutes)
        r = ctl_call("rec", payload=payload, serial=serial)
        return {"ok": r.get("ok", False), "action": act, "rec": r.get("data"), "error": r.get("error", "")}
    return {"ok": False, "error": f"不支持的录音动作：{action}（支持 on/off/status/start/stop/pause/resume）"}


def _probe_phone_wifi_and_location(serial: str) -> dict[str, Any]:
    """Best-effort read of phone's current Wi-Fi SSID and last known GPS/network coordinates."""
    ssid = ""
    lat: float | None = None
    lon: float | None = None

    wifi_proc = run_adb(["shell", "dumpsys", "wifi"], serial=serial, timeout=10)
    if wifi_proc.returncode == 0:
        for pat in (r'mWifiInfo[^\n]*SSID:\s*"([^"]+)"', r'SSID:\s*"([^"]+)"'):
            m = re.search(pat, wifi_proc.stdout)
            if m and m.group(1) and "<unknown" not in m.group(1).lower():
                ssid = m.group(1).strip()
                break

    loc_proc = run_adb(["shell", "dumpsys", "location"], serial=serial, timeout=10)
    if loc_proc.returncode == 0:
        m = re.search(r"Location\[[a-zA-Z0-9_]+\s+(-?\d+\.\d+),(-?\d+\.\d+)", loc_proc.stdout)
        if m:
            try:
                lat = round(float(m.group(1)), 6)
                lon = round(float(m.group(2)), 6)
            except ValueError:
                pass

    return {"ssid": ssid, "lat": lat, "lon": lon}


def _remember_places(cfg: dict[str, Any]) -> None:
    """Keep a copy of the marked places (home, the office...) on the computer, so the day's material can say
    "到了公司" instead of a pair of numbers. The phone stays the one place they are edited."""
    try:
        places = [p for p in (cfg.get("places") or []) if isinstance(p, dict) and p.get("name")]
        lat, lon = float(cfg.get("home_lat", 0.0) or 0.0), float(cfg.get("home_lon", 0.0) or 0.0)
        if lat or lon:
            places = [{"name": "家", "kind": "home", "lat": lat, "lon": lon, "radius": int(cfg.get("home_radius", 300) or 300)}] + places
        if places != (load_state().get("phone_places") or []):
            update_state(phone_places=places)
    except Exception:
        pass


def get_privacy_settings(serial: str | None = None) -> dict[str, Any]:
    """Read recording quiet hours, home location/Wi-Fi, named places, and notification privacy rules."""
    r = ctl_call("get_config", serial=serial)
    if not r.get("ok"):
        return r
    cfg = (r.get("data") or {}).get("config") or {}
    rec_cfg = cfg.get("mod_rec_cfg") if isinstance(cfg.get("mod_rec_cfg"), dict) else {}
    notif_cfg = cfg.get("mod_notif_cfg") if isinstance(cfg.get("mod_notif_cfg"), dict) else {}
    _remember_places(cfg)
    return {
        "ok": True,
        "recording_enabled": bool(cfg.get("mod_rec", False)),
        "night_quiet": {
            "enabled": bool(rec_cfg.get("night_enabled", False)),
            "from": rec_cfg.get("night_from", ""),
            "to": rec_cfg.get("night_to", ""),
            "home_only": bool(rec_cfg.get("night_home_only", True)),
        },
        "home": {
            "lat": float(cfg.get("home_lat", 0.0) or 0.0),
            "lon": float(cfg.get("home_lon", 0.0) or 0.0),
            "radius_m": int(cfg.get("home_radius", 300) or 300),
            "ssids": list(cfg.get("home_ssids") or []),
            "at_home_stop_glasses": bool(cfg.get("at_home_stop", True)),
        },
        "places": list(cfg.get("places") or []),
        "notif_privacy": {
            "private_pkgs": list(notif_cfg.get("private_pkgs") or []),
            "skip_pkgs": list(notif_cfg.get("skip_pkgs") or []),
            # WeChat / WeCom notices: True = who wrote and the first line of every new message, False = only how many
            "chat_preview": notif_cfg.get("chat_preview", True) not in (False, 0, "false", "off", "0", "no"),
        },
        "cleanup_dry_run": bool((cfg.get("mod_cleanup_cfg") or {}).get("dry_run", True)),
    }


def configure_privacy(
    serial: str | None = None,
    night_range: str | None = None,
    night_home_only: bool | None = None,
    home_here: bool = False,
    home_wifi: str | None = None,
    home_radius: int | None = None,
    add_place: str | None = None,
    skip_notif_pkg: str | None = None,
    chat_preview: bool | None = None,
) -> dict[str, Any]:
    """Update companion app recording schedule, home no-record zone, named places, and notif filters."""
    target = resolve_target_serial(serial)
    dev_serial = target["serial"] if target.get("ok") else None

    cur_res = get_privacy_settings(serial=dev_serial)
    if not cur_res.get("ok"):
        return cur_res

    patch: dict[str, Any] = {}
    notes: list[str] = []

    if night_range is not None:
        nr = night_range.strip().lower()
        if nr in ("off", "none", "disable", "0"):
            patch["mod_rec_cfg.night_enabled"] = False
            notes.append("已关闭夜间停录（改为全天录）")
        else:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)\s*[-–~]\s*([01]?\d|2[0-3]):([0-5]\d)$", nr)
            if not m:
                return {"ok": False, "error": f"夜间时段格式不对：{night_range}（应如 23:00-07:00 或 off）"}
            n_from = f"{int(m.group(1)):02d}:{m.group(2)}"
            n_to = f"{int(m.group(3)):02d}:{m.group(4)}"
            patch["mod_rec_cfg.night_enabled"] = True
            patch["mod_rec_cfg.night_from"] = n_from
            patch["mod_rec_cfg.night_to"] = n_to
            notes.append(f"已开启夜间停录：{n_from}–{n_to}")

    if night_home_only is not None:
        patch["mod_rec_cfg.night_home_only"] = bool(night_home_only)
        notes.append("夜间仅在家停录" if night_home_only else "夜间无论在哪一律停录")

    ssids = list(cur_res["home"]["ssids"])
    probed: dict[str, Any] | None = None
    if home_here:
        if not dev_serial:
            return {
                "ok": False,
                "error": "当前走免 ADB 无线通道，请直接在手机 Daily Pilot App 设置页点「把现在位置设为家」，或传入 --home-wifi <家里Wi-Fi名>。",
            }
        probed = _probe_phone_wifi_and_location(dev_serial)
        if probed["lat"] is not None and probed["lon"] is not None:
            patch["home_lat"] = probed["lat"]
            patch["home_lon"] = probed["lon"]
            notes.append(f"已将当前位置设为家（{probed['lat']}, {probed['lon']}）")
        if probed["ssid"] and probed["ssid"] not in ssids:
            ssids.append(probed["ssid"])
            patch["home_ssids"] = ssids
            notes.append(f"已将当前 Wi-Fi「{probed['ssid']}」加入家里 Wi-Fi")
        if probed["lat"] is None and not probed["ssid"]:
            return {
                "ok": False,
                "error": "暂时未从手机读到定位或 Wi-Fi 名称（请打开定位/连上家里 Wi-Fi，或直接传 --home-wifi <Wi-Fi名>）",
            }

    if home_wifi:
        for s in [x.strip() for x in home_wifi.split(",") if x.strip()]:
            if s not in ssids:
                ssids.append(s)
        patch["home_ssids"] = ssids
        notes.append(f"已更新家里 Wi-Fi：{ssids}")

    if home_radius is not None and home_radius >= 50:
        patch["home_radius"] = int(home_radius)
        notes.append(f"家的判定半径设为 {int(home_radius)} 米")

    if add_place:
        # Format: "公司:work" or "健身房:known" or "公司"
        parts = [x.strip() for x in add_place.split(":", 1)]
        pname = parts[0]
        pkind = parts[1] if len(parts) > 1 and parts[1] in ("work", "known") else "known"
        if probed is None:
            probed = _probe_phone_wifi_and_location(dev_serial) if dev_serial else {"ssid": "", "lat": None, "lon": None}
        places = [p for p in cur_res["places"] if isinstance(p, dict) and p.get("name") != pname]
        entry: dict[str, Any] = {
            "name": pname,
            "kind": pkind,
            "lat": probed["lat"] if probed["lat"] is not None else 0.0,
            "lon": probed["lon"] if probed["lon"] is not None else 0.0,
            "radius": 300,
            "ssids": [probed["ssid"]] if probed["ssid"] else [],
        }
        places.append(entry)
        patch["places"] = places
        notes.append(f"已添加常用地点「{pname}」({pkind})")

    if skip_notif_pkg:
        skips = list(cur_res["notif_privacy"]["skip_pkgs"])
        for pkg in [x.strip() for x in skip_notif_pkg.split(",") if x.strip()]:
            if pkg not in skips:
                skips.append(pkg)
        patch["mod_notif_cfg.skip_pkgs"] = skips
        notes.append(f"已屏蔽通知记录包名：{skip_notif_pkg}")

    if chat_preview is not None:
        patch["mod_notif_cfg.chat_preview"] = bool(chat_preview)
        notes.append("微信、企业微信每来一条新消息，手机会记下是谁发的和这条消息开头的一行（最多 80 个字）" if chat_preview
                     else "微信、企业微信的消息改成只记条数，不记是谁、说了什么")
        if not chat_preview:
            try:   # a choice made in words: the organizer is not to suggest switching it on again
                from daily_pilot.record.packer import dismiss_optimization_hint

                dismiss_optimization_hint("chat_preview_off")
            except Exception:
                pass

    if not patch:
        return {"ok": True, "changed": [], "settings": cur_res, "note": "未传入要修改的参数，返回当前设置"}

    res = ctl_call("set_config", payload=patch, serial=dev_serial)
    if not res.get("ok"):
        return res
    return {
        "ok": True,
        "notes": notes,
        "changed": (res.get("data") or {}).get("changed", []),
        "settings": get_privacy_settings(serial=dev_serial),
    }


def parse_typed_value(raw: str) -> Any:
    """Parse CLI key=value string into bool / int / float / JSON / str cleanly."""
    s = raw.strip()
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    if re.match(r"^-?\d+$", s):
        return int(s)
    if re.match(r"^-?\d+\.\d+$", s):
        return float(s)
    if (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")):
        try:
            return json.loads(s)
        except Exception:
            return s
    return s


def parse_kv_pairs(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in pairs:
        if "=" not in item:
            raise ValueError(f"参数必须是 key=value 格式，收到：{item}")
        k, v = item.split("=", 1)
        out[k.strip()] = parse_typed_value(v)
    return out


def companion_config_schema(serial: str | None = None, group_filter: str = "") -> dict[str, Any]:
    """Introspect ALL ~90 configurable keys from the Companion App (Defaults.java) merged with live values."""
    ver = ctl_call("version", serial=serial)
    if not ver.get("ok"):
        return ver
    cfg_res = ctl_call("get_config", serial=serial)
    live_cfg = ((cfg_res.get("data") or {}).get("config") or {}) if cfg_res.get("ok") else {}

    vdata = ver.get("data") if isinstance(ver.get("data"), dict) else {}
    raw_keys = vdata.get("config_keys") or []
    grouped: dict[str, list[dict[str, Any]]] = {}
    gf = group_filter.strip().lower()

    for item in raw_keys:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", ""))
        grp = str(item.get("group") or "其他")
        if gf and gf not in grp.lower() and gf not in key.lower():
            continue
        if "." in key:
            parent, sub = key.split(".", 1)
            cur = (live_cfg.get(parent) or {}).get(sub) if isinstance(live_cfg.get(parent), dict) else None
        else:
            cur = live_cfg.get(key)
        entry = {
            "key": key,
            "label": item.get("label", ""),
            "type": item.get("type", ""),
            "default": item.get("default"),
            "current": item.get("default") if cur is None else cur,
            "is_default": cur is None,
        }
        grouped.setdefault(grp, []).append(entry)

    return {
        "ok": True,
        "transport": ver.get("transport", "adb"),
        "methods": vdata.get("methods", []),
        "modules": vdata.get("modules", []),
        "total_keys": sum(len(v) for v in grouped.values()),
        "groups": grouped,
    }


def companion_config_get(key: str | None = None, serial: str | None = None) -> dict[str, Any]:
    res = ctl_call("get_config", serial=serial)
    if not res.get("ok"):
        return res
    cfg = (res.get("data") or {}).get("config") or {}
    if not key:
        return {"ok": True, "transport": res.get("transport", "adb"), "config": cfg}
    if "." in key:
        parent, sub = key.split(".", 1)
        val = (cfg.get(parent) or {}).get(sub) if isinstance(cfg.get(parent), dict) else None
    else:
        val = cfg.get(key)
    return {"ok": True, "transport": res.get("transport", "adb"), "key": key, "value": val}


def companion_config_set(updates: dict[str, Any], serial: str | None = None) -> dict[str, Any]:
    if not updates:
        return {"ok": False, "error": "未提供要修改的配置项（使用 key=value 或 --json-data '{...}'）"}
    res = ctl_call("set_config", payload=updates, serial=serial)
    if not res.get("ok"):
        return res
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    return {
        "ok": True,
        "transport": res.get("transport", "adb"),
        "changed": data.get("changed", []),
        "config": data.get("config", {}),
    }


def companion_config_reset(keys: list[str], serial: str | None = None) -> dict[str, Any]:
    cleaned = [k.strip() for k in keys if k.strip()]
    if not cleaned:
        return {"ok": False, "error": "请指定至少一个要恢复默认的配置键名"}
    res = ctl_call("config_reset", raw_arg=" ".join(cleaned), serial=serial)
    if not res.get("ok"):
        return res
    return {"ok": True, "transport": res.get("transport", "adb"), "data": res.get("data")}


def companion_module(name: str | None = None, state: str | None = None, serial: str | None = None) -> dict[str, Any]:
    raw_arg = f"{name}:{state}" if (name and state) else None
    res = ctl_call("module", raw_arg=raw_arg, serial=serial)
    if not res.get("ok"):
        return res
    return {"ok": True, "transport": res.get("transport", "adb"), "data": res.get("data")}
