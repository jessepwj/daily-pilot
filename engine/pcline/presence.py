#!/usr/bin/env python3
"""电脑线·在不在电脑前：每分钟采一次。macOS：launchd StartInterval=60 每分钟起一次（一次一行）；
Windows：Daily Pilot 装的任务计划同样每分钟起一次（`daily-pilot full run pc-presence`，只在用户登录时运行），实现见 presence_win.py；`--loop` 是常驻小循环的写法，Daily Pilot 自己不用，手动前台跑着看可以。
命令行：presence.py [--print] [--loop [--max-samples N]]    不带参数 = 采一次就退出（两个平台都认）；--loop = 每分钟一次一直采，单实例（已有一个在跑就退出）。

记什么（一分钟一行，不记窗口标题、不截屏）：
  t     采样时刻（epoch 秒）
  hid   物理键盘鼠标闲置多久（秒，HID 硬件层；AI 的合成输入、远程桌面注入的不算）
  ses   会话层闲置多久（秒，含合成输入）。ses 明显小于 hid = 有软件在替人点，多半是 AI 操控或远程桌面
  lock  屏幕是否锁定（0/1）
  con   本用户是否在控制台（0/1；快速切换用户时为 0）
  dsl   显示器是否休眠（0/1）
  app   前台软件 bundle id
  name  前台软件显示名

写到 ~/.local/state/pc-line/presence/日期.jsonl（本机，不依赖外接硬盘）；每天由 collect 搬一份到硬盘。
没有这一行 = 那一分钟没采到（电脑睡眠、关机、程序出错），不要当成「不在」。
"""
import ctypes
import ctypes.util
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402

OUT = lib.PRESENCE_DIR
INTERVAL = 60
ANY = 0xFFFFFFFF
UTF8 = 0x08000100


def _frameworks():
    asv = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    asv.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
    asv.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    asv.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
    asv.CGMainDisplayID.restype = ctypes.c_uint32
    asv.CGDisplayIsAsleep.restype = ctypes.c_int32
    asv.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFDictionaryGetValue.restype = ctypes.c_void_p
    cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFBooleanGetValue.restype = ctypes.c_ubyte
    cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    return asv, cf


def _flag(cf, d, key):
    """session 字典里的布尔键；键不存在返回 None。"""
    k = cf.CFStringCreateWithCString(None, key.encode(), UTF8)
    try:
        v = cf.CFDictionaryGetValue(d, k)
        return None if not v else int(cf.CFBooleanGetValue(v))
    finally:
        cf.CFRelease(k)


def front_app():
    try:
        asn = subprocess.run(["/usr/bin/lsappinfo", "front"], capture_output=True, text=True, timeout=5).stdout.strip()
        if not asn:
            return "", ""
        out = subprocess.run(["/usr/bin/lsappinfo", "info", "-only", "bundleid", "-only", "name", asn],
                             capture_output=True, text=True, timeout=5).stdout
        b = re.search(r'"CFBundleIdentifier"="([^"]*)"', out)
        n = re.search(r'"LSDisplayName"="([^"]*)"', out)
        return (b.group(1) if b else ""), (n.group(1) if n else "")
    except Exception:
        return "", ""


def sample():
    asv, cf = _frameworks()
    now = time.time()
    rec = {"t": int(now),
           "hid": round(asv.CGEventSourceSecondsSinceLastEventType(1, ANY), 1),
           "ses": round(asv.CGEventSourceSecondsSinceLastEventType(0, ANY), 1)}
    d = asv.CGSessionCopyCurrentDictionary()
    if d:
        locked = _flag(cf, d, "CGSSessionScreenIsLocked")
        console = _flag(cf, d, "kCGSSessionOnConsoleKey")
        cf.CFRelease(d)
        rec["lock"] = locked or 0
        rec["con"] = 1 if console is None else console
    else:  # 取不到会话字典：多半没有图形会话（登录窗口、SSH）
        rec["lock"] = 0
        rec["con"] = 0
    rec["dsl"] = int(asv.CGDisplayIsAsleep(asv.CGMainDisplayID()))
    rec["app"], rec["name"] = front_app()
    return rec


def sample_now():
    """按平台采一次。Linux 没实现：返回 None（main 说明原因后退出）。"""
    which = plat.current()
    if which == "mac":
        return sample()
    if which == "win":
        import presence_win
        return presence_win.sample(want_title=bool(lib.pc("presence.window_title")), skip_apps=lib.pc("presence.title_skip_apps") or ())
    return None


def record(rec):
    os.makedirs(OUT, exist_ok=True)
    day = dt.datetime.fromtimestamp(rec["t"]).strftime("%Y-%m-%d")
    with open(os.path.join(OUT, day + ".jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")


def once(echo=False):
    try:
        rec = sample_now()
    except Exception as e:  # noqa: BLE001  读不到（Windows 上多半是不在交互会话里）：说清原因，不打一屏 traceback
        print(f"这一分钟没采到：{type(e).__name__}: {e}", file=sys.stderr)
        return 4
    if rec is None:
        print(f"{plat.label()} 还没有在不在电脑前的采样实现，什么也没记", file=sys.stderr)
        return 3
    record(rec)
    if echo:
        print(json.dumps(rec, ensure_ascii=False))
    return 0


def loop(max_samples=None, interval=INTERVAL, sleep=time.sleep, clock=time.time):
    """常驻：每个整分钟采一次。单实例（presence.lock）。某一次采样出错只记到 presence.err 然后继续，不退出。
    睡眠/休眠醒来后接着采，睡着的那段没有行 = 没采到（collect 的缺口检测会标出来）。sleep / clock 可注入，测试用。"""
    lock = plat.try_lock(os.path.join(lib.STATE, "presence.lock"))
    if lock is None:
        print("已经有一个采样循环在跑，这个退出", file=sys.stderr)
        return 0
    n = 0
    try:
        while max_samples is None or n < max_samples:
            try:
                rec = sample_now()
                if rec is None:
                    print(f"{plat.label()} 还没有在不在电脑前的采样实现", file=sys.stderr)
                    return 3
                record(rec)
            except Exception as e:  # noqa: BLE001  采样出错不能让常驻循环死掉
                os.makedirs(lib.STATE, exist_ok=True)
                with open(os.path.join(lib.STATE, "presence.err"), "a", encoding="utf-8") as f:
                    f.write(f"[{dt.datetime.now():%F %T}] {type(e).__name__}: {e}\n")
            n += 1
            now = clock()
            sleep(max(1.0, (int(now) // interval + 1) * interval - now))
    finally:
        plat.unlock(lock)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--loop" in argv:
        m = None
        if "--max-samples" in argv:
            m = int(argv[argv.index("--max-samples") + 1])
        return loop(m)
    return once("--print" in argv)


if __name__ == "__main__":
    sys.exit(main())
