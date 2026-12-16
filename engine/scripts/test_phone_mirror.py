#!/usr/bin/env python3
"""phone_mirror（投屏接入点）：出任何错都不影响手机操作、环境变量能关、配置从 prconfig 来、没有手机或找不到实现时静默。
不碰手机、不起 scrcpy（环境变量关掉，或用假的实现）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_mirror as M  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


check("没有设备：什么都不做", M.ensure("") is None and M.ensure(None) is None)

os.environ["DAILY_PILOT_MIRROR"] = "off"
r = M.ensure("emulator-5554", "adb")
mod = M._load()
check("实现文件按路径找到（和产品共用同一份）", mod is not None and mod.__name__ == "dp_phone_mirror")
check("环境变量 DAILY_PILOT_MIRROR=off：状态 off，不起窗口", bool(r) and r["status"] == "off", r)
check("off 时不给 AI 多说一句", M.line(r) == "")

del os.environ["DAILY_PILOT_MIRROR"]


class Fake:
    def note(self, serial, **kw):
        Fake.seen = (serial, kw)
        return {"status": "started", "message": "已把手机画面投到电脑上"}


M._MOD[0], M._MOD[1] = Fake(), True
r = M.ensure("S1", "/x/adb")
serial, kw = Fake.seen
check("配置来自 prconfig 的 phone.mirror，adb 路径一并交给实现", serial == "S1" and kw["adb"] == "/x/adb" and kw["settings_override"]["allow_control"] is False and "always_on_top" in kw["settings_override"], kw)
check("刚打开时给 AI 一句话", M.line(r) == "已把手机画面投到电脑上")
check("正常运行中不多说", M.line({"status": "running", "message": "x"}) == "")


class Boom:
    def note(self, *a, **k):
        raise RuntimeError("boom")


M._MOD[0] = Boom()
check("实现炸了：吞掉，返回 None，手机操作照常", M.ensure("S1") is None)
M._MOD[0], M._MOD[1] = None, True
check("找不到实现：静默返回 None", M.ensure("S1") is None and M.line(None) == "")

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
