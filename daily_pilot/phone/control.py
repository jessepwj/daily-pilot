"""High-level Android UI control: look, screenshot, tap/tap-text, swipe, type, SMS codes, wireless ADB."""

from __future__ import annotations

import concurrent.futures
import re
import shlex
import socket
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir, load_config, load_devices, upsert_device
from daily_pilot.phone.adb import list_connected_devices, prefer_lan, probe_device_info, resolve_target_serial, run_adb
from daily_pilot.phone.brands import translate_adb_error
from daily_pilot.phone.fastdev import fast_screenshot
from daily_pilot.phone.ocr import run_ocr


def resolve_for_screen(serial: str | None = None) -> dict[str, Any]:
    """`resolve_target_serial` for anything that looks at or moves the phone's screen. The phone's picture must be on
    the computer first (daily_pilot/phone/mirror.py `require`). Where the hardware allows it and the window still does
    not come up, `MirrorRequired` is raised and the operation does not happen at all (not even through the wireless
    bridge); where it cannot be shown at all (no ADB connection, no desktop) the operation goes on and the command's
    `mirror` field says that nobody could see it."""
    from daily_pilot.phone import mirror

    target = resolve_target_serial(serial)
    if not target.get("ok") and mirror.settings()["enabled"]:
        try:
            on_adb = [d["serial"] for d in list_connected_devices() if d.get("state") == "device"]
        except Exception:
            on_adb = []
        if on_adb:      # a phone IS reachable over ADB (so it could be shown), just not the one asked for: do not slip to the bridge unseen
            raise mirror.MirrorRequired(mirror._blocked(
                "ERR_MIRROR_WRONG_TARGET", f"没找到你指定的手机，而电脑上有别的 ADB 手机在线（{', '.join(on_adb)}）；不走无线桥接，因为桥接的操作看不到画面",
                "去掉 --serial，或换成在线手机的序列号，再重试"))
    if target.get("ok") and not serial:
        near = prefer_lan(target["serial"])
        if near != target["serial"]:
            target = {**target, "serial": near, "transport": "wireless"}
    mirror.require(target["serial"] if target.get("ok") else None)
    return target


def _shot_dir() -> Path:
    d = home_dir() / "shots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def screen_size(serial: str) -> tuple[int, int]:
    """(width, height) of the screen as it is held now; taps use the same pixels."""
    out = run_adb(["shell", "wm size; dumpsys input | grep -m1 -o 'orientation=[0-3]'"], serial=serial, timeout=8).stdout
    sizes = re.findall(r"(\d+)x(\d+)", out)
    w, h = map(int, sizes[-1]) if sizes else (1080, 2400)
    return (h, w) if re.search(r"orientation=[13]", out) else (w, h)


def is_screen_interactive(serial: str) -> bool:
    p = run_adb(["shell", "dumpsys power | grep -E 'mWakefulness=|Display Power: state='"], serial=serial, timeout=8)
    return "mWakefulness=Awake" in p.stdout or "Display Power: state=ON" in p.stdout


def take_screenshot(serial: str | None = None, out_path: str | None = None, use_fastdev: bool = True) -> dict[str, Any]:
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_look

        view = bridge_look(with_ocr=False)
        if view.get("ok") and view.get("screenshot"):
            return {"ok": True, "path": view["screenshot"], "method": "companion_bridge_a11y", "serial": view.get("serial", "")}
        return target
    dev_serial = target["serial"]

    dest = Path(out_path).expanduser().resolve() if out_path else (_shot_dir() / "latest.png")
    dest.parent.mkdir(parents=True, exist_ok=True)

    if use_fastdev:
        jpg = dest.with_suffix(".jpg")
        if fast_screenshot(dev_serial, jpg):
            return {"ok": True, "path": str(jpg), "method": "plfd", "serial": dev_serial}

    p = run_adb(["exec-out", "screencap", "-p"], serial=dev_serial, timeout=15, binary=True)
    if p.returncode != 0 or len(p.stdout) < 500:
        return {"ok": False, "error": "screencap 失败", "raw": p.stderr.decode("utf-8", errors="ignore")}
    dest.write_bytes(p.stdout)
    return {"ok": True, "path": str(dest), "method": "adb_screencap", "serial": dev_serial}


def dump_ui_tree(serial: str) -> list[dict[str, Any]]:
    """The accessibility tree through `uiautomator`: about 4 seconds, with every text and description the app gives."""
    res = run_adb(
        ["shell", "rm -f /sdcard/dp_ui.xml && uiautomator dump /sdcard/dp_ui.xml >/dev/null 2>&1 && cat /sdcard/dp_ui.xml"],
        serial=serial,
        timeout=14,
    )
    xml_text = res.stdout.strip()
    if res.returncode != 0 or not xml_text.startswith("<"):
        return []
    elements: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    bounds_re = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        clickable = node.attrib.get("clickable") == "true"
        bounds = node.attrib.get("bounds") or ""
        if not text and not desc and not clickable:
            continue
        m = bounds_re.match(bounds)
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        if x2 <= x1 or y2 <= y1:
            continue
        elements.append({
            "text": text,
            "desc": desc,
            "label": text or desc,
            "clickable": clickable,
            "cx": (x1 + x2) // 2,
            "cy": (y1 + y2) // 2,
            "bounds": [x1, y1, x2, y2],
        })
    return elements


def _shoot_and_read(serial: str, with_ocr: bool) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """(screenshot, OCR rows, engine). The rows are in the phone's own pixels, which taps use."""
    shot = take_screenshot(serial=serial, use_fastdev=True)
    if not with_ocr or not shot.get("ok"):
        return shot, [], "skipped"
    res = run_ocr(shot["path"])
    return shot, res.get("rows", []), res.get("engine", "none")


def look_screen(serial: str | None = None, with_ocr: bool = True, full: bool = False) -> dict[str, Any]:
    """Controls + screenshot + OCR of the current screen (ADB first, seamless Bridge fallback).

    Normally the controls come from the view tree and take their names from the OCR text (`fastlook`), about a second in
    all. `full`, no OCR on this computer, or a screen where neither gives anything: the accessibility tree instead, which
    takes some 4 seconds more and also knows descriptions that are not on the screen ("返回", "更多")."""
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_look

        br = bridge_look(with_ocr=with_ocr)
        if br.get("ok"):
            return br
        return target
    dev_serial = target["serial"]

    from daily_pilot.phone import fastlook

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_view = ex.submit(fastlook.read_view, dev_serial)
        shot, ocr_rows, ocr_engine = _shoot_and_read(dev_serial, with_ocr)
        view = f_view.result()

    note = view["why"]
    if full or not ocr_rows:
        tree, source = dump_ui_tree(dev_serial), "uiautomator"
        note = "" if tree else note
    else:
        tree, source = (fastlook.elements(view, ocr_rows), "view") if view["ok"] else ([], "none")
    screen_on = view["screen_on"]
    return {
        "ok": True,
        "serial": dev_serial,
        "screen_on": is_screen_interactive(dev_serial) if screen_on is None else screen_on,
        "package": view["package"],
        "activity": view["activity"],
        "screenshot": shot.get("path", ""),
        "tree_source": source,
        **({"note": note} if note else {}),
        "tree_count": len(tree),
        "elements": tree[:80],
        "ocr_engine": ocr_engine,
        "ocr_rows": ocr_rows[:80],
    }


def find_on_screen(view: dict[str, Any], query: str) -> dict[str, Any] | None:
    """Where `query` is on a screen that was read: {cx, cy, matched, source}. The exact words win over a longer text that
    contains them, a control over plain text."""
    q = query.strip().lower()
    if not q:
        return None
    best: tuple[tuple[int, int, int], dict[str, Any]] | None = None
    for kind, items in enumerate((view.get("elements", []), view.get("ocr_rows", []))):
        for it in items:
            label = str((it.get("label") if kind == 0 else it.get("text")) or "").strip()
            low = label.lower()
            if q not in low:
                continue
            rank = (0 if low == q else 1, kind, len(low) if low != q else 0)
            if best is None or rank < best[0]:
                best = (rank, {"cx": int(it["cx"]), "cy": int(it["cy"]), "matched": label, "source": "ui_tree" if kind == 0 else "ocr"})
    return best[1] if best else None


def tap_xy(x: int, y: int, serial: str | None = None) -> dict[str, Any]:
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_tap

        br = bridge_tap(x=x, y=y)
        if br.get("ok"):
            return br
        return target
    dev_serial = target["serial"]
    p = run_adb(["shell", "input", "tap", str(x), str(y)], serial=dev_serial, timeout=10)
    if p.returncode != 0 or "securityexception" in (p.stderr + p.stdout).lower():
        return {"ok": False, **translate_adb_error(p.stderr or p.stdout)}
    return {"ok": True, "action": "tap", "x": x, "y": y, "serial": dev_serial}


def tap_text(query: str, serial: str | None = None) -> dict[str, Any]:
    """Find text on screen and tap its centre; what the quick reading does not show is looked up in the accessibility tree."""
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_tap

        br = bridge_tap(text=query)
        if br.get("ok"):
            return br
    view = look_screen(serial=serial, with_ocr=True)
    if not view.get("ok"):
        return view
    dev_serial = view["serial"]
    over_bridge = view.get("transport") == "companion_bridge"
    hit = find_on_screen(view, query)
    if hit is None and not over_bridge and view.get("tree_source") != "uiautomator":
        hit = find_on_screen({"elements": dump_ui_tree(dev_serial)}, query)
    if hit is not None:
        res = tap_xy(hit["cx"], hit["cy"], serial=None if over_bridge else dev_serial)
        res["matched"] = hit["matched"]
        res["source"] = hit["source"]
        return res
    return {
        "ok": False,
        "error": f"当前屏幕上未找到包含「{query}」的文字",
        "screenshot": view.get("screenshot", ""),
    }


def swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300, serial: str | None = None) -> dict[str, Any]:
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_swipe

        br = bridge_swipe(x1, y1, x2, y2, duration_ms=duration_ms)
        if br.get("ok"):
            return br
        return target
    dev_serial = target["serial"]
    p = run_adb(
        ["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)],
        serial=dev_serial,
        timeout=10,
    )
    if p.returncode != 0 or "securityexception" in (p.stderr + p.stdout).lower():
        return {"ok": False, **translate_adb_error(p.stderr or p.stdout)}
    return {"ok": True, "action": "swipe", "serial": dev_serial}


def input_text(text: str, serial: str | None = None) -> dict[str, Any]:
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_type

        br = bridge_type(text)
        if br.get("ok"):
            return br
        return target
    dev_serial = target["serial"]
    # ASCII uses input text; non-ASCII prefers PilotA11y native setText if bridge is alive, else broadcast
    if all(ord(ch) < 128 for ch in text):
        escaped = shlex.quote(text.replace(" ", "%s"))
        p = run_adb(["shell", f"input text {escaped}"], serial=dev_serial, timeout=10)
        if p.returncode != 0:
            return {"ok": False, **translate_adb_error(p.stderr or p.stdout)}
        return {"ok": True, "action": "type", "method": "adb_input_text", "serial": dev_serial}
    from daily_pilot.phone.adb import is_registered_phone
    from daily_pilot.phone.bridge import bridge_type

    why = "这台不是和电脑配对的那部手机，伴侣 App 的输入通道用不上"
    if is_registered_phone(dev_serial):      # the companion's channel always reaches the paired phone, whatever --serial says
        br = bridge_type(text)
        if br.get("ok"):
            return br
        why = str(br.get("error") or "伴侣 App 的输入通道没做成")
    ime = run_adb(["shell", "settings", "get", "secure", "default_input_method"], serial=dev_serial, timeout=5).stdout or ""
    if "adbkeyboard" not in ime.lower():     # nobody listens to the broadcast then: nothing would be typed
        return {"ok": False, "action": "type", "serial": dev_serial, "code": "ERR_TYPE_UNICODE",
                "error": f"中文没有打进去：{why}",
                "user_action": "先点一下输入框再试；还不行就检查伴侣 App 的无障碍权限（daily-pilot phone bridge status）。"}
    run_adb(["shell", f"am broadcast -a ADB_INPUT_TEXT --es msg {shlex.quote(text)}"], serial=dev_serial, timeout=8)
    return {"ok": True, "action": "type", "method": "adb_broadcast", "serial": dev_serial}


def press_key(keycode: str, serial: str | None = None) -> dict[str, Any]:
    aliases = {
        "home": "KEYCODE_HOME",
        "back": "KEYCODE_BACK",
        "enter": "KEYCODE_ENTER",
        "power": "KEYCODE_POWER",
        "recents": "KEYCODE_APP_SWITCH",
        "wakeup": "KEYCODE_WAKEUP",
    }
    code = aliases.get(keycode.lower(), keycode)
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_key

        br = bridge_key(keycode)
        if br.get("ok"):
            return br
        return target
    p = run_adb(["shell", "input", "keyevent", code], serial=target["serial"], timeout=10)
    if p.returncode != 0:
        return {"ok": False, **translate_adb_error(p.stderr or p.stdout)}
    return {"ok": True, "action": "key", "keycode": code, "serial": target["serial"]}


APP_ALIASES: dict[str, str] = {
    "wechat": "com.tencent.mm",
    "微信": "com.tencent.mm",
    "wecom": "com.tencent.wework",
    "企业微信": "com.tencent.wework",
    "feishu": "com.ss.android.lark",
    "飞书": "com.ss.android.lark",
    "alipay": "com.eg.android.AlipayGphone",
    "支付宝": "com.eg.android.AlipayGphone",
    "douyin": "com.ss.android.ugc.aweme",
    "抖音": "com.ss.android.ugc.aweme",
    "xhs": "com.xingin.xhs",
    "小红书": "com.xingin.xhs",
    "bilibili": "tv.danmaku.bili",
    "b站": "tv.danmaku.bili",
    "meituan": "com.sankuai.meituan",
    "美团": "com.sankuai.meituan",
    "taobao": "com.taobao.taobao",
    "淘宝": "com.taobao.taobao",
    "jd": "com.jingdong.app.mall",
    "京东": "com.jingdong.app.mall",
    "pdd": "com.xunmeng.pinduoduo",
    "拼多多": "com.xunmeng.pinduoduo",
    "amap": "com.autonavi.minimap",
    "高德": "com.autonavi.minimap",
    "settings": "com.android.settings",
    "设置": "com.android.settings",
    "dailypilot": "app.dailypilot.companion",
    "daily-pilot": "app.dailypilot.companion",
    "tailscale": "com.tailscale.ipn",
}

MULTI_APP_ALIASES: dict[str, list[str]] = {
    "phone": ["com.android.contacts", "com.huawei.contacts", "com.hihonor.contacts", "com.oplus.dialer", "com.samsung.android.dialer", "com.android.dialer", "com.google.android.dialer"],
    "电话": ["com.android.contacts", "com.huawei.contacts", "com.hihonor.contacts", "com.oplus.dialer", "com.samsung.android.dialer", "com.android.dialer", "com.google.android.dialer"],
    "dialer": ["com.android.contacts", "com.huawei.contacts", "com.hihonor.contacts", "com.oplus.dialer", "com.samsung.android.dialer", "com.android.dialer"],
    "recorder": ["com.android.soundrecorder", "com.huawei.soundrecorder", "com.hihonor.soundrecorder", "com.coloros.soundrecorder", "com.oneplus.soundrecorder", "com.android.bbksoundrecorder", "com.vivo.soundrecorder", "com.sec.android.app.voicenote"],
    "录音机": ["com.android.soundrecorder", "com.huawei.soundrecorder", "com.hihonor.soundrecorder", "com.coloros.soundrecorder", "com.oneplus.soundrecorder", "com.android.bbksoundrecorder", "com.vivo.soundrecorder", "com.sec.android.app.voicenote"],
}


def long_press(x: int, y: int, duration_ms: int = 800, serial: str | None = None) -> dict[str, Any]:
    """Long-press at (x, y) for duration_ms (ADB first, seamless Companion Bridge fallback)."""
    dur = max(400, min(5000, int(duration_ms)))
    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_long_press

        br = bridge_long_press(x, y, duration_ms=dur)
        if br.get("ok"):
            return br
        return target
    dev_serial = target["serial"]
    p = run_adb(["shell", "input", "swipe", str(x), str(y), str(x), str(y), str(dur)], serial=dev_serial, timeout=10)
    if p.returncode != 0 or "securityexception" in (p.stderr + p.stdout).lower():
        return {"ok": False, **translate_adb_error(p.stderr or p.stdout)}
    return {"ok": True, "action": "long_press", "x": x, "y": y, "ms": dur, "serial": dev_serial}


def open_app(target_app: str, serial: str | None = None) -> dict[str, Any]:
    """Launch any Android app (by alias like '微信'/'电话'/'录音机'/'settings' or package name) or URL over ADB or Bridge."""
    raw = (target_app or "").strip()
    if not raw:
        return {"ok": False, "error": "请指定要打开的应用名、包名或链接"}
    is_url = raw.startswith(("http://", "https://", "weixin://", "alipays://"))
    candidates = MULTI_APP_ALIASES.get(raw.lower()) or MULTI_APP_ALIASES.get(raw)
    if not candidates:
        candidates = ["" if is_url else APP_ALIASES.get(raw.lower(), APP_ALIASES.get(raw, raw))]

    target = resolve_for_screen(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_open_app

        last_br: dict[str, Any] = {}
        for pkg in candidates:
            br = bridge_open_app(package=pkg, url=raw if is_url else "")
            if br.get("ok"):
                return br
            last_br = br
        return last_br or target

    dev_serial = target["serial"]
    if is_url:
        p = run_adb(["shell", f"am start -a android.intent.action.VIEW -d {shlex.quote(raw)}"], serial=dev_serial, timeout=10)
        return {"ok": p.returncode == 0, "action": "open_url", "url": raw, "serial": dev_serial, "output": (p.stdout + p.stderr).strip()}

    last_out = ""
    for pkg in candidates:
        p = run_adb(["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"], serial=dev_serial, timeout=10)
        last_out = (p.stdout + p.stderr).strip()
        ok = p.returncode == 0 and "no activities found" not in last_out.lower()
        if not ok and pkg == "com.android.settings":
            p2 = run_adb(["shell", "am", "start", "-a", "android.settings.SETTINGS"], serial=dev_serial, timeout=10)
            ok = p2.returncode == 0
        if ok:
            return {"ok": True, "action": "open_app", "package": pkg, "serial": dev_serial, "output": last_out}
    return {"ok": False, "action": "open_app", "package": candidates[0], "serial": dev_serial, "output": last_out}


def list_apps(query: str = "", serial: str | None = None) -> dict[str, Any]:
    """List installed launchable apps (prefers Companion Bridge for Chinese labels; falls back to ADB pm list)."""
    from daily_pilot.phone.bridge import bridge_list_apps

    br = bridge_list_apps(query=query)
    if br.get("ok"):
        return br

    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    p = run_adb(["shell", "pm", "list", "packages", "-3"], serial=dev_serial, timeout=12)
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr or p.stdout).strip()}
    q = query.strip().lower()
    apps = []
    for line in p.stdout.splitlines():
        s = line.strip()
        if s.startswith("package:"):
            pkg = s.split(":", 1)[1].strip()
            if not q or q in pkg.lower():
                apps.append({"package": pkg, "label": ""})
    return {"ok": True, "transport": "adb", "serial": dev_serial, "count": len(apps), "apps": apps}


def current_app(serial: str | None = None) -> dict[str, Any]:
    """Inspect current foreground Android package & activity."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_look

        v = bridge_look(with_ocr=False)
        if v.get("ok"):
            return {"ok": True, "transport": "companion_bridge", "screen_on": v.get("screen_on", True), "tree_count": v.get("tree_count", 0)}
        return target
    dev_serial = target["serial"]
    # A phone may have more than one display, each with its own line; those without anything in front say "null".
    for what, line in ((("window",), r"mCurrentFocus=Window\{\S+\s+\S+\s+([^/\s}]+)/([^\s}]+)"),
                       (("activity", "activities"), r"[rR]esumedActivity[:=]\s*ActivityRecord\{\S+\s+\S+\s+([^/\s}]+)/([^\s}]+)")):
        m = re.search(line, run_adb(["shell", "dumpsys", *what], serial=dev_serial, timeout=10).stdout or "")
        if m:
            return {"ok": True, "transport": "adb", "serial": dev_serial, "package": m.group(1), "activity": m.group(2)}
    return {"ok": False, "transport": "adb", "serial": dev_serial, "package": "", "activity": "", "error": "没看出现在是哪个 App（屏幕关着、锁着时就是这样）"}


def read_sms_codes(limit: int = 5, serial: str | None = None) -> dict[str, Any]:
    """Read recent SMS verification codes in background (opt-in only; disabled by default for privacy)."""
    if not load_config().get("phone", {}).get("allow_sms_read", False):
        return {
            "ok": False,
            "code": "ERR_SMS_DISABLED",
            "title": "短信读取权限默认已关闭（保护短信隐私）",
            "user_action": (
                "如需开启 AI 后台自动读验证码，运行 `daily-pilot setup apply --json-data '{\"phone.allow_sms_read\":true}'` "
                "并执行 `daily-pilot phone grant --with-sms` 即可开启。"
            ),
        }
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        return target
    dev_serial = target["serial"]
    p = run_adb(
        [
            "shell", "content", "query",
            "--uri", "content://sms/inbox",
            "--projection", "date:address:body",
            "--sort", "date DESC",
        ],
        serial=dev_serial,
        timeout=12,
    )
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr or p.stdout).strip()}

    items: list[dict[str, Any]] = []
    code_re = re.compile(r"(?<!\d)(\d{4,6})(?!\d)")
    for line in p.stdout.splitlines():
        if not line.startswith("Row:"):
            continue
        m_addr = re.search(r"address=([^,]+)", line)
        m_body = re.search(r"body=(.*)$", line)
        body = m_body.group(1).strip() if m_body else ""
        codes = code_re.findall(body)
        items.append({
            "address": m_addr.group(1).strip() if m_addr else "",
            "body": body,
            "codes": codes,
        })
        if len(items) >= limit:
            break
    return {"ok": True, "serial": dev_serial, "messages": items}


def enable_wireless(serial: str | None = None) -> dict[str, Any]:
    """Enable dual-channel wireless control: Companion Bridge (survives unplug/reboot on Android 8-16) + ADB tcpip 5555."""
    target = resolve_target_serial(serial)
    if not target.get("ok"):
        from daily_pilot.phone.bridge import bridge_ping

        br = bridge_ping()
        if br.get("ok"):
            return {
                "ok": True,
                "wireless_address": br["address"],
                "adb_wireless_ok": False,
                "companion_bridge": br,
                "hint": "当前免 ADB 伴侣无线通道已连通（不依赖 5555 端口，拔线或重启后依然可用）。",
            }
        return target
    dev_serial = target["serial"]
    info = probe_device_info(dev_serial)
    lan_ip = info.get("lan_ip", "")
    if not lan_ip:
        return {"ok": False, "error": "手机未获取局域网 Wi-Fi IP，请先让手机和电脑连到同一个 Wi-Fi。"}

    # 1. Pair & verify Companion Bridge + PilotA11y FIRST (never killed by Huawei unplug or Android 9 reboot!)
    from daily_pilot.phone.bridge import pair_bridge_via_adb

    bridge_res = pair_bridge_via_adb(serial=dev_serial)

    # 2. Also enable ADB tcpip 5555 as primary fast channel (with proper settle wait + timeout guard)
    adb_ok = False
    adb_out = ""
    addr = f"{lan_ip}:5555"
    try:
        p = run_adb(["tcpip", "5555"], serial=dev_serial, timeout=10)
        if p.returncode == 0:
            time.sleep(2.0)
            c = run_adb(["connect", addr], timeout=12)
            adb_out = (c.stdout + " " + c.stderr).strip()
            adb_ok = c.returncode == 0 and "connected" in c.stdout.lower()
        else:
            adb_out = (p.stderr or p.stdout).strip()
    except subprocess.TimeoutExpired:
        adb_out = "adb connect 5555 超时（已自动启用免 ADB 伴侣无线通道兜底）"
    except Exception as exc:
        adb_out = str(exc)

    upsert_device(info["alias"], {"lan_ip": lan_ip}, make_default=True)
    ok = bool(adb_ok or bridge_res.get("ok"))
    return {
        "ok": ok,
        "wireless_address": addr if adb_ok else bridge_res.get("address", addr),
        "adb_wireless_ok": adb_ok,
        "adb_output": adb_out,
        "companion_bridge": bridge_res,
        "hint": (
            "双通道无线均已打通！现在可以拔掉 USB 线；即便华为/老安卓拔线或重启导致 5555 断开，也会自动走免 ADB 伴侣无线通道继续同步和控屏。"
            if (adb_ok and bridge_res.get("ok"))
            else (
                "免 ADB 伴侣无线通道已打通（不依赖 5555 端口），现在可直接拔线使用。"
                if bridge_res.get("ok")
                else "无线 ADB 已连通，现在可以拔掉 USB 线。"
            )
        ),
    }


def _adb_connected(stdout: str) -> bool:
    low = stdout.lower()
    return "connected" in low and "not connected" not in low and "disconnected" not in low


def _discover_mdns_wireless_ports(host: str) -> list[int]:
    """Use macOS dns-sd to locate _adb-tls-connect._tcp ports on LAN in ~1-3s without port scanning."""
    import platform
    import re
    import subprocess

    from daily_pilot.phone.adb import is_private_lan_ip

    if platform.system() != "Darwin" or not is_private_lan_ip(host):
        return []

    def _run_bounded(cmd: list[str], wait_sec: float) -> str:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError:
            return ""
        try:
            out, _ = proc.communicate(timeout=wait_sec)
            return out or ""
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                out, _ = proc.communicate(timeout=1.5)
            except Exception:
                proc.kill()
                out = ""
            return out or ""

    out = _run_bounded(["dns-sd", "-B", "_adb-tls-connect._tcp", "local."], 1.5)
    names: list[str] = []
    for name in re.findall(r"_adb-tls-connect\._tcp\.\s+(\S+)", out):
        if name not in names:
            names.append(name)
    ports: list[int] = []
    for name in names[:4]:
        l_out = _run_bounded(["dns-sd", "-L", name, "_adb-tls-connect._tcp", "local."], 1.2)
        m = re.search(r"can be reached at\s+(\S+?):(\d+)", l_out)
        if not m:
            continue
        target_host, port = m.group(1).rstrip("."), int(m.group(2))
        ips: set[str] = set()
        try:
            for info in socket.getaddrinfo(target_host, None, socket.AF_INET):
                ips.add(info[4][0])
        except OSError:
            pass
        if ips and host in ips and port not in ports:
            ports.append(port)
    return ports


def restore_wireless_after_reboot(ip: str | None = None, port_start: int = 32768, port_end: int = 61000) -> dict[str, Any]:
    """After phone reboot, scan Android wireless debugging port (auto-opened by companion Care.tick) and restore tcpip 5555."""
    from daily_pilot.phone.adb import host_reachable, is_private_lan_ip, kickstart_macos_adb_server
    from daily_pilot.phone.brands import translate_adb_error

    brand_key = "generic"
    if ip:
        hosts = [ip]
    else:
        reg = load_devices()
        default_alias = reg.get("default", "")
        entry = reg.get("devices", {}).get(default_alias, {})
        brand_key = entry.get("brand_key", "generic")
        hosts = [h for h in (entry.get("lan_ip"), entry.get("tailscale_ip")) if h]
        hosts = list(dict.fromkeys(hosts))
    if not hosts:
        return {"ok": False, "error": "未找到已保存的手机 IP，请传入 --ip <手机局域网IP>"}

    def _connect_with_kickstart(addr: str, timeout: int, did_kickstart: list[bool]) -> tuple[Any, str]:
        proc = run_adb(["connect", addr], timeout=timeout)
        err_text = (proc.stdout + " " + proc.stderr).strip()
        if not (proc.returncode == 0 and _adb_connected(proc.stdout)):
            if "no route to host" in err_text.lower() and not did_kickstart[0]:
                did_kickstart[0] = True
                if kickstart_macos_adb_server():
                    proc = run_adb(["connect", addr], timeout=timeout)
                    err_text = (proc.stdout + " " + proc.stderr).strip()
        return proc, err_text

    lan_blocked_err = ""
    did_kickstart = [False]

    for host in hosts:
        if ip is None and (port_end - port_start) >= 1000 and not host_reachable(host, 5555):
            continue

        # Fast path: if 5555 already responds on TCP (e.g. only adb daemon lacked permission), connect directly.
        try:
            with socket.create_connection((host, 5555), timeout=0.6):
                c5555, err5555 = _connect_with_kickstart(f"{host}:5555", timeout=8, did_kickstart=did_kickstart)
                if c5555.returncode == 0 and _adb_connected(c5555.stdout):
                    return {
                        "ok": True,
                        "discovered_port": 5555,
                        "wireless_address": f"{host}:5555",
                        "adb_wifi_closed": False,
                        "already_open": True,
                    }
                if "no route to host" in err5555.lower():
                    lan_blocked_err = err5555
        except OSError:
            pass

        def _probe(port: int, target_host: str = host) -> int | None:
            try:
                with socket.create_connection((target_host, port), timeout=0.15):
                    return port
            except OSError:
                return None

        open_ports: list[int] = []
        if (port_end - port_start) >= 100 and is_private_lan_ip(host):
            open_ports.extend(_discover_mdns_wireless_ports(host))

        if not open_ports:
            with concurrent.futures.ThreadPoolExecutor(max_workers=256) as ex:
                for res in ex.map(_probe, range(port_start, port_end)):
                    if res is not None and res not in open_ports:
                        open_ports.append(res)

        for port in open_ports:
            addr = f"{host}:{port}"
            c, err_text = _connect_with_kickstart(addr, timeout=6, did_kickstart=did_kickstart)
            if c.returncode == 0 and _adb_connected(c.stdout):
                run_adb(["tcpip", "5555"], serial=addr, timeout=10)
                c2 = run_adb(["connect", f"{host}:5555"], timeout=8)
                restored = _adb_connected(c2.stdout)
                if restored:
                    # Close temporary wireless debugging port once 5555 is back (clean hygiene)
                    run_adb(["shell", "settings", "put", "global", "adb_wifi_enabled", "0"], serial=f"{host}:5555", timeout=6)
                run_adb(["disconnect", addr], timeout=5)
                return {
                    "ok": restored,
                    "discovered_port": port,
                    "wireless_address": f"{host}:5555",
                    "adb_wifi_closed": restored,
                }
            if "no route to host" in err_text.lower() and is_private_lan_ip(host):
                lan_blocked_err = err_text

    if lan_blocked_err:
        err_info = translate_adb_error(f"adb local network blocked: {lan_blocked_err}", brand_key)
        return {
            "ok": False,
            **err_info,
            "error": err_info.get("user_action", lan_blocked_err),
        }

    return {
        "ok": False,
        "code": "ERR_WIRELESS_5555_LOST",
        "error": f"未在 {' / '.join(hosts)} 发现开放的无线调试端口。手机重启后连上 Wi-Fi 时 App 后台会自动打开无线调试，也可手动点一下 App 里的「恢复远程控制」再重试。",
    }
