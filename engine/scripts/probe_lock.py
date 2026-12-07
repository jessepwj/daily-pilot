#!/usr/bin/env python3
"""probe_lock：新手机/新图案/新分辨率时，盲探图案锁的几何，找出让 unlock.py 能用的 pattern.json 条目。
图案屏是安全窗口，截图全黑、uiautomator 读不到，所以只能"划一下看开没开"。
前提：图案形状是"中线竖着 3 个点再横到底行一侧"（如 2-5-8-9）；其他形状要改 unlock.pattern_cmds()。
用法：python3 scripts/probe_lock.py right 2150 2260 2350   （side=right|left，后面是底行 y 候选，单位真实像素）
      设备用环境变量 MOBILECLI_DEVICE 指定（不设就按 phonelab 规则选）。
成功后把条目按分辨率写入 scratch/lockprobe/pattern.json（"宽x高"为键）。
少于 4 个点的试探不计入失败次数；候选 y 低于真实第三点时只连到 2 或 3 个点，也不计失败；每次试探前同条命令里唤醒、上滑、划，因为屏幕约 15 秒就熄。
"""
import os, subprocess, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC
import unlock

def attempt(y8, side):
    cmds = ["input keyevent KEYCODE_WAKEUP", "sleep 1.2"] + unlock.pattern_cmds(W, H, y8, side)
    unlock.sh(D, "; ".join(cmds))
    return not unlock.locked(D)

if __name__ == "__main__":
    if not os.environ.get("MOBILECLI_DEVICE"):    # 新手机可能还没写进设备清单，这时用 MOBILECLI_DEVICE 指定，不查清单
        PC.need_phone("probe_lock.py")            # 没配手机：打印「[跳过]」退出 0
    D = os.environ.get("MOBILECLI_DEVICE") or unlock.device()
    W, H = unlock.screen_size(D)
    side = sys.argv[1]
    print(f"设备 {D}，屏幕 {W}x{H}")
    for y8 in [int(a) for a in sys.argv[2:]]:
        ok = attempt(y8, side); print(side, y8, "解锁成功" if ok else "没开", flush=True)
        if ok:
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scratch", "lockprobe", "pattern.json")
            raw = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
            if "y8" in raw: raw = {"1080x2400": raw}
            raw[f"{W}x{H}"] = {"y8": y8, "side": side}
            json.dump(raw, open(p, "w", encoding="utf-8"), ensure_ascii=False); os.chmod(p, 0o600)
            print("已写入", os.path.normpath(p), raw); break
