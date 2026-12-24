#!/usr/bin/env python3
"""unlock：唤醒手机并解锁（图案锁）。图案形状放在 scratch/lockprobe/pattern.json（600，不入库），脚本里不写。
用法：python3 scripts/unlock.py          唤醒并解锁（已解锁则只唤醒）
      python3 scripts/unlock.py --sleep  熄屏（相当于重新锁上）；正在通话就不熄
设备跟 phonelab.resolve_device() 一样：按 phone.connect.order（缺省 USB、局域网，可加 tailscale）选在线的。
原理：图案屏幕是安全窗口，截图是黑的，看不到点位；但中间一列三点 x 恒为屏幕中线，
竖着扫过去、再沿底行横扫到边缘，不用知道点的精确位置就能连出「2-5-8-9」这类形状。
少于 4 个点的图案不计失败次数，所以试探不会触发锁定。
解锁失败（ensure_unlocked 返回 False）时，把现场写进 scratch/unlock_fail.jsonl（一行一条 JSON）：哪一步失败、亮屏 / 锁屏状态的前后变化，
以及 dumpsys 里 power / window / lock_settings / keyguard 相关的行（有没有重试倒计时、锁屏是不是被别的窗口盖着），事后查原因用。只记录，不重试、不多划图案。
"""
import json, os, re, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prconfig  # noqa: E402
ADB = prconfig.tool("adb")

def device():
    try:
        import phonelab
        return phonelab.resolve_device()
    except Exception:
        import phone_conf
        return phone_conf.adb_target()

def sh(d, c, t=60):
    return subprocess.run([ADB, "-s", d, "shell", c], capture_output=True, text=True, timeout=t).stdout

def in_call(d):
    """在响铃或通话，微信语音这类也算。"""
    return bool(sh(d, "dumpsys telephony.registry | grep -E 'mCallState=[12]'; dumpsys audio | grep -E 'Actual mode = MODE_(IN_|RING)'").strip())

def locked(d):
    return "isKeyguardShowing=true" in sh(d, "dumpsys window displays | grep -i isKeyguardShowing")

PROBE = {}   # 最近一次 state() 的原始输出（含前台 App 和焦点窗口两行）：同一条命令刚跑完的前台包名、微信焦点检查直接用，省两次 adb 往返（PHONELAB_PROBE_SHARE=0 关）


def state(d):
    """一次往返读亮灭屏和锁屏：返回 (awake, keyguard_showing)。顺带读前台 App（mFocusedApp）和焦点窗口（mCurrentFocus）两行，存在 PROBE 里给 phonelab.fg_pkg_adb、nav.in_clone 用。"""
    out = sh(d, "dumpsys power | grep mWakefulness=; dumpsys window displays | grep -i isKeyguardShowing; dumpsys window | grep -E 'mFocusedApp=|mCurrentFocus='")
    PROBE.clear()
    PROBE.update(t=time.time(), d=d, out=out)
    return "mWakefulness=Awake" in out, "isKeyguardShowing=true" in out


def fresh_probe(d, max_age=1.0):
    """刚读过的 state() 输出（亮屏、没锁屏才算数），超过 max_age 秒或设备不同返回空串。"""
    if os.environ.get("PHONELAB_PROBE_SHARE") == "0":
        return ""
    out = PROBE.get("out", "")
    if PROBE.get("d") == d and time.time() - PROBE.get("t", 0) <= max_age and "mWakefulness=Awake" in out and "isKeyguardShowing=true" not in out:
        return out
    return ""


FAIL_LOG = os.path.join(ROOT, "scratch", "unlock_fail.jsonl")
FAIL_PROBES = {   # 解锁失败时读这些（只读，每条最多 8 秒）；lock_settings 只留跟锁定、重试、倒计时有关的行
    "power": "dumpsys power | grep -E 'mWakefulness=|mWakefulnessChanging|Display Power|mHoldingDisplaySuspendBlocker|mUserActivityTimeout'",
    "window": "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp|isKeyguardShowing|mDreamingLockscreen|mShowingDream|keyguardOccluded|mKeyguardGoingAway|mLockScreenShown'",
    "lock_settings": "dumpsys lock_settings | grep -i -E 'lockout|attempt|deadline|failed|retry|countdown|timeout' | head -20",
    "keyguard": "dumpsys activity activities | grep -i -E 'keyguard|lockscreen' | head -10",
}


def log_fail(d, stage, **extra):
    """解锁失败时留一份现场到 FAIL_LOG（一行一条 JSON）。本身出任何错都吞掉：不能因为记日志把解锁流程弄坏，也不重试、不多划图案。"""
    try:
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "device": d, "stage": stage, **extra}
        for k, cmd in FAIL_PROBES.items():
            try:
                rec[k] = sh(d, cmd, t=8).strip()[:800]
            except Exception as e:  # noqa: BLE001
                rec[k] = f"读不到：{type(e).__name__}"
        os.makedirs(os.path.dirname(FAIL_LOG), exist_ok=True)
        with open(FAIL_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def ensure_unlocked(d=None):
    """已亮屏且没锁就什么都不做（只花一次往返）；灭屏就唤醒；锁着就划图案。返回 True 表示现在能操作。
    没有 pattern.json（没设图案锁）时只唤醒。返回 False 之前会 log_fail 留现场（stage 说明是哪一步：没图案文件 / 没这个分辨率的配置 / 划完仍然锁着）。"""
    d = d or device()
    awake, kg = state(d)
    awake0, kg0 = awake, kg
    if awake and not kg:
        return True
    import phone_mirror
    phone_mirror.guard(d, ADB)       # 要唤醒、要划图案了：这也是动手机，先过投屏闸门（别的脚本把它当库用时也拦得住）
    cfg_path = os.path.join(ROOT, "scratch", "lockprobe", "pattern.json")
    if not awake:
        sh(d, "input keyevent KEYCODE_WAKEUP; sleep 1.2")
        awake, kg = state(d)
    if not kg:
        return True
    seen = {"awake_start": awake0, "keyguard_start": kg0, "awake_after_wake": awake, "keyguard_after_wake": kg}
    if not os.path.exists(cfg_path):
        log_fail(d, "no_pattern_file", **seen)
        return False
    W, H = screen_size(d)
    cfg = pattern_cfg(json.load(open(cfg_path, encoding="utf-8")), W, H)
    if not cfg:
        log_fail(d, "no_pattern_cfg", screen=f"{W}x{H}", **seen)
        return False
    sh(d, "; ".join(pattern_cmds(W, H, cfg["y8"], cfg["side"])))
    awake2, kg2 = state(d)
    if kg2:
        time.sleep(2)   # 只读：看看是不是过渡状态（动画还没完），不是重试
        awake3, kg3 = state(d)
        log_fail(d, "still_locked_after_pattern", screen=f"{W}x{H}", awake_after_pattern=awake2, keyguard_after_pattern=kg2, awake_2s_later=awake3, keyguard_2s_later=kg3, **seen)
        return False
    return True


def screen_size(d):
    m = re.search(r"(\d+)x(\d+)", sh(d, "wm size"))
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


def pattern_cfg(raw, W, H):
    """pattern.json 按分辨率分条：{"1080x2400": {"y8":2000,"side":"right"}, "1220x2712": {...}}。
    老格式（扁平的 y8/side）当作 1080x2400；没有这台分辨率的条目就按高度比例换算一个起点去试。"""
    if "y8" in raw:
        raw = {"1080x2400": raw}
    c = raw.get(f"{W}x{H}")
    if c:
        return c
    if raw:
        res_keys = [k for k in raw if "x" in k and k.split("x")[1].isdigit()]
        if res_keys:
            k = sorted(res_keys)[0]; kh = int(k.split("x")[1])
            return {"y8": round(raw[k]["y8"] * H / kh), "side": raw[k]["side"]}
    return None


def pattern_cmds(W, H, y8, side, with_swipe=True):
    """「竖着扫中线三点，再沿底行横扫到一侧」。节点位置按屏幕比例换算（基准 1080x2400：中线 540，第一点 y=950，步长 100）。"""
    cx = W // 2
    y0 = round(950 * H / 2400); dy = max(80, round(100 * H / 2400)); dx = max(100, round(120 * W / 1080))
    xend = W - round(60 * W / 1080) if side == "right" else round(60 * W / 1080)
    cmds = []
    if with_swipe:
        cmds += [f"input swipe {cx} {round(2000 * H / 2400)} {cx} {round(800 * H / 2400)} 250", "sleep 1.0"]
    cmds.append(f"input motionevent DOWN {cx} {y0}")
    cmds += [f"input motionevent MOVE {cx} {y}" for y in range(y0 + dy, y8, dy)]
    cmds.append(f"input motionevent MOVE {cx} {y8}")
    step = dx if xend > cx else -dx
    cmds += [f"input motionevent MOVE {x} {y8}" for x in range(cx + step, xend, step)]
    cmds += [f"input motionevent MOVE {xend} {y8}", f"input motionevent UP {xend} {y8}", "sleep 1.2"]
    return cmds


def main():
    import phone_conf
    phone_conf.need_phone("unlock")      # 没配手机：「[跳过] …没配手机」退出码 0
    d = device()
    if "--sleep" in sys.argv:
        if in_call(d):
            print("正在通话，没熄屏"); return
        sh(d, "input keyevent KEYCODE_SLEEP"); print("已熄屏"); return
    ok = ensure_unlocked(d)
    print("可以操作了" if ok else "解锁失败")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    if set(sys.argv[1:]) - {"--sleep"}:      # --help、写错的参数：只说用法，不动手机（以前照样解锁，误动过三次）
        print(__doc__.split("\n设备跟")[0]); sys.exit(0 if {"-h", "--help"} & set(sys.argv) else 2)
    import phone_conf
    import phone_mirror
    phone_conf.need_phone("unlock")          # 没配手机：「[跳过] …没配手机」退出码 0
    if "--sleep" not in sys.argv:            # 熄屏是保护动作，不受投屏限制
        phone_mirror.guard(device(), ADB)    # 强制投屏：画面没投到电脑上就不动手机（退出码 5）；只拦命令行入口
    main()
