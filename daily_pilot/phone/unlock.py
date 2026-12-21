"""Opt-in Android screen unlock & calibrated gesture script runner (inspired by phone-lab/unlock.py).

Safety & privacy rules:
1. Disabled by default (`phone.allow_auto_unlock = false`). Only enabled when user explicitly opts in.
2. Credentials (PIN / password / pattern) stay strictly local in `~/.daily-pilot/unlock_profile.json`
   (chmod 600 on Unix; Windows DPAPI encrypted if secret) and are NEVER printed or committed.
3. Anti-lockout rule: NEVER auto-retries a failed unlock attempt (avoids triggering Android lockout
   countdown). On failure, writes a sanitized diagnostic snapshot to `~/.daily-pilot/unlock_fail.jsonl`.
4. Supports ADB AND Companion Wireless Bridge (`wakeup` + `swipe` + calibrated tap/script steps).
"""

from __future__ import annotations

import json
import os
import platform
import re
import stat
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, home_dir, load_config, load_secrets, save_secrets
from daily_pilot.phone.adb import resolve_target_serial, run_adb
from daily_pilot.phone.control import look_screen, press_key, resolve_for_screen, swipe, tap_xy

UNLOCK_SECRET_KEY = "PHONE_UNLOCK_PIN"


def profile_path() -> Path:
    return home_dir() / "unlock_profile.json"


def fail_log_path() -> Path:
    return home_dir() / "unlock_fail.jsonl"


def _protect_file(p: Path) -> None:
    if platform.system() != "Windows":
        try:
            os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def load_unlock_profile() -> dict[str, Any]:
    p = profile_path()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def unlock_status() -> dict[str, Any]:
    cfg = load_config()
    enabled = bool(cfg.get("phone", {}).get("allow_auto_unlock", False))
    prof = load_unlock_profile()
    has_pin = bool(load_secrets().get(UNLOCK_SECRET_KEY))
    return {
        "ok": True,
        "enabled": enabled,
        "configured": bool(prof.get("mode")),
        "mode": prof.get("mode", ""),
        "has_saved_secret": has_pin,
        "custom_steps_count": len(prof.get("steps") or []),
        "profile_path": str(profile_path()),
        "safety_notes": [
            "安全提示：锁屏界面属于 Android 安全窗口（FLAG_SECURE），截屏通常是黑屏，无法靠截图找数字键，需靠 ADB 文本输入、标准分辨率坐标或 AI 现场校准一次后存成步骤脚本。",
            "防锁机红线：单次解锁失败绝不自动重试，防止连续错 5 次触发系统倒计时锁定；失败现场只记状态不记密码。",
            "隐私建议：若开启自动解锁，建议开启操作后自动熄屏（`daily-pilot phone unlock sleep`），并且密码仅存本机受保护文件，绝不写入知识库或云端。",
        ],
    }


def configure_unlock(
    mode: str,
    pin: str | None = None,
    pattern_y8: int | None = None,
    pattern_side: str = "right",
    steps: list[dict[str, Any]] | None = None,
    screen_w: int = 1080,
    screen_h: int = 2400,
    disable: bool = False,
) -> dict[str, Any]:
    """Save opt-in unlock profile (and optional local-only PIN/pattern/calibrated steps)."""
    if disable:
        apply_answers({"phone.allow_auto_unlock": False})
        return {"ok": True, "enabled": False, "note": "已关闭 AI 自动解锁。"}

    m = (mode or "").strip().lower()
    if m not in ("swipe", "pin", "password", "pattern", "script"):
        return {"ok": False, "error": f"不支持的解锁模式：{mode}（支持 swipe / pin / password / pattern / script）"}

    prof: dict[str, Any] = {
        "mode": m,
        "screen_w": int(screen_w),
        "screen_h": int(screen_h),
        "updated_at": datetime.now().isoformat(),
    }
    if m in ("pin", "password"):
        if pin:
            save_secrets({UNLOCK_SECRET_KEY: pin})
        elif not load_secrets().get(UNLOCK_SECRET_KEY):
            return {"ok": False, "error": "pin/password 模式请传入 --pin <解锁密码>（仅保存在本机 secrets.env，绝不回显或入库）"}
    if m == "pattern":
        prof["pattern"] = {
            "y8": int(pattern_y8 or round(2000 * screen_h / 2400)),
            "side": "left" if str(pattern_side).lower() == "left" else "right",
        }
    if steps:
        prof["steps"] = steps

    p = profile_path()
    p.write_text(json.dumps(prof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _protect_file(p)
    apply_answers({"phone.allow_auto_unlock": True})

    return {
        "ok": True,
        "enabled": True,
        "mode": m,
        "profile_path": str(p),
        "secret_stored": bool(pin),
        "steps_count": len(steps or []),
        "note": "已保存本机自动解锁配置（密码绝不回显与入库）。建议立刻熄屏后跑一次 `daily-pilot phone unlock run` 实测验证。",
    }


def _adb_lock_state(serial: str) -> tuple[bool, bool, str]:
    out = run_adb(
        [
            "shell",
            "dumpsys power | grep mWakefulness=; dumpsys window displays | grep -i isKeyguardShowing",
        ],
        serial=serial,
        timeout=8,
    ).stdout
    awake = "mWakefulness=Awake" in out
    locked = "isKeyguardShowing=true" in out
    return awake, locked, out.strip()


def _adb_screen_size(serial: str) -> tuple[int, int]:
    out = run_adb(["shell", "wm", "size"], serial=serial, timeout=6).stdout
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


def _pattern_adb_cmds(w: int, h: int, y8: int, side: str) -> list[str]:
    """Reference center-column + bottom-row sweep pattern from phone-lab/scripts/unlock.py."""
    cx = w // 2
    y0 = round(950 * h / 2400)
    dy = max(80, round(100 * h / 2400))
    dx = max(100, round(120 * w / 1080))
    xend = w - round(60 * w / 1080) if side == "right" else round(60 * w / 1080)
    cmds = [
        f"input swipe {cx} {round(2000 * h / 2400)} {cx} {round(800 * h / 2400)} 250",
        "sleep 0.9",
        f"input motionevent DOWN {cx} {y0}",
    ]
    cmds.extend(f"input motionevent MOVE {cx} {y}" for y in range(y0 + dy, y8, dy))
    cmds.append(f"input motionevent MOVE {cx} {y8}")
    step = dx if xend > cx else -dx
    cmds.extend(f"input motionevent MOVE {x} {y8}" for x in range(cx + step, xend, step))
    cmds.extend([f"input motionevent MOVE {xend} {y8}", f"input motionevent UP {xend} {y8}", "sleep 1.1"])
    return cmds


def _log_unlock_failure(stage: str, detail: dict[str, Any]) -> None:
    try:
        rec = {"t": datetime.now().isoformat(), "stage": stage, **detail}
        with fail_log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _run_custom_steps(steps: list[dict[str, Any]], serial: str | None = None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for st in steps:
        act = str(st.get("action", "")).strip().lower()
        if act == "sleep":
            time.sleep(min(5.0, max(0.05, float(st.get("sec", 0.5)))))
            results.append({"action": "sleep", "ok": True})
        elif act == "wakeup":
            results.append(press_key("wakeup", serial=serial))
        elif act == "key":
            results.append(press_key(str(st.get("key", "home")), serial=serial))
        elif act == "swipe":
            results.append(
                swipe(
                    int(st.get("x1", 540)),
                    int(st.get("y1", 1900)),
                    int(st.get("x2", 540)),
                    int(st.get("y2", 700)),
                    int(st.get("ms", 260)),
                    serial=serial,
                )
            )
        elif act == "tap":
            results.append(tap_xy(int(st.get("x", 0)), int(st.get("y", 0)), serial=serial))
    return results


def sleep_screen(serial: str | None = None) -> dict[str, Any]:
    """Turn screen off / re-lock phone cleanly after finishing an automated task."""
    target = resolve_target_serial(serial)      # not gated: locking the phone again protects it, so it is never held back by the mirror
    if target.get("ok"):
        p = run_adb(["shell", "input", "keyevent", "KEYCODE_SLEEP"], serial=target["serial"], timeout=8)
        return {"ok": p.returncode == 0, "action": "sleep", "transport": "adb"}
    return press_key("power", serial=None)


def ensure_unlocked(serial: str | None = None) -> dict[str, Any]:
    """Wake phone and unlock once using the user's opt-in local profile (NEVER retries on failure)."""
    cfg = load_config()
    if not cfg.get("phone", {}).get("allow_auto_unlock", False):
        return {
            "ok": False,
            "code": "ERR_UNLOCK_DISABLED",
            "title": "AI 自动解锁默认关闭（保护设备安全）",
            "user_action": "如需启用锁屏自动解锁，请先确认安全注意事项，再运行 `daily-pilot phone unlock config --mode pin|pattern|swipe|script ...` 校准并开启。",
        }

    prof = load_unlock_profile()
    mode = str(prof.get("mode", "")).strip().lower()
    if not mode:
        return {"ok": False, "code": "ERR_UNLOCK_NOT_CONFIGURED", "error": "尚未保存解锁配置，请先运行 `daily-pilot phone unlock config`。"}

    target = resolve_for_screen(serial)
    if target.get("ok"):
        dev = target["serial"]
        awake, locked, _ = _adb_lock_state(dev)
        if awake and not locked:
            return {"ok": True, "already_unlocked": True, "transport": "adb"}
        if not awake:
            run_adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], serial=dev, timeout=8)
            time.sleep(0.9)
            awake, locked, _ = _adb_lock_state(dev)
        if not locked:
            return {"ok": True, "unlocked_by": "wakeup", "transport": "adb"}

        w, h = _adb_screen_size(dev)
        if mode == "script" and prof.get("steps"):
            _run_custom_steps(prof["steps"], serial=dev)
        elif mode == "swipe":
            run_adb(["shell", "input", "swipe", str(w // 2), str(round(h * 0.82)), str(w // 2), str(round(h * 0.30)), "260"], serial=dev, timeout=8)
            time.sleep(0.8)
        elif mode in ("pin", "password"):
            secret = load_secrets().get(UNLOCK_SECRET_KEY, "")
            if not secret:
                _log_unlock_failure("missing_secret", {"device": dev, "mode": mode})
                return {"ok": False, "code": "ERR_UNLOCK_NO_SECRET", "error": "缺少本机解锁密码，请重新配置。"}
            run_adb(["shell", "input", "swipe", str(w // 2), str(round(h * 0.82)), str(w // 2), str(round(h * 0.30)), "260"], serial=dev, timeout=8)
            time.sleep(0.9)
            import shlex

            run_adb(["shell", f"input text {shlex.quote(secret.replace(' ', '%s'))}"], serial=dev, timeout=8)
            time.sleep(0.3)
            run_adb(["shell", "input", "keyevent", "KEYCODE_ENTER"], serial=dev, timeout=8)
            time.sleep(1.1)
        elif mode == "pattern":
            pat = prof.get("pattern") or {}
            ref_h = int(prof.get("screen_h", h) or h)
            y8 = round(int(pat.get("y8", round(h * 0.83))) * h / ref_h)
            side = str(pat.get("side", "right"))
            run_adb(["shell", "; ".join(_pattern_adb_cmds(w, h, y8, side))], serial=dev, timeout=15)

        awake2, locked2, raw2 = _adb_lock_state(dev)
        if locked2:
            time.sleep(1.5)
            awake3, locked3, raw3 = _adb_lock_state(dev)
            if locked3:
                _log_unlock_failure("still_locked", {"device": dev, "mode": mode, "raw": raw3[:400]})
                return {
                    "ok": False,
                    "code": "ERR_UNLOCK_FAILED",
                    "error": "单次解锁未成功，按防锁机红线已立即停止（绝不自动重试，诊断已写入 unlock_fail.jsonl）。请检查解锁步骤或手动解锁。",
                }
        return {"ok": True, "unlocked_by": mode, "transport": "adb"}

    # Fallback: Companion Wireless Bridge (works cleanly for swipe / calibrated tap-script steps!)
    press_key("wakeup", serial=None)
    time.sleep(0.8)
    w = int(prof.get("screen_w", 1080) or 1080)
    h = int(prof.get("screen_h", 2400) or 2400)
    if mode == "script" and prof.get("steps"):
        step_res = _run_custom_steps(prof["steps"], serial=None)
        return {"ok": True, "unlocked_by": "script", "transport": "companion_bridge", "steps": len(step_res)}
    if mode == "swipe":
        swipe(w // 2, round(h * 0.82), w // 2, round(h * 0.30), 260, serial=None)
        time.sleep(0.8)
        view = look_screen(serial=None, with_ocr=False)
        return {"ok": bool(view.get("ok")), "unlocked_by": "swipe", "transport": "companion_bridge", "tree_count": view.get("tree_count", 0)}
    return {
        "ok": False,
        "code": "ERR_UNLOCK_BRIDGE_NEEDS_SCRIPT",
        "error": f"当前走免 ADB 无线桥接，{mode} 解锁建议先用 AI 校准一遍密码键盘坐标并保存为 `--mode script` 步骤脚本，或插线/在无线 ADB 模式下使用。",
    }
