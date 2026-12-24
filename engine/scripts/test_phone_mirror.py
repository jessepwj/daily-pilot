#!/usr/bin/env python3
"""phone_mirror（投屏接入点，强制）：没配手机时什么都不做；投屏没开起来就给拒绝说明（调用方据此不动手机）；
engine 配置里的 enabled、环境变量都关不掉；配置从 prconfig 来；实现炸了、找不到实现也是拒绝，不是放行。
不碰手机、不起 scrcpy（用假的实现）。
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


check("没有设备：什么都不做、不拒绝", M.require("") == (None, "") and M.require(None) == (None, ""))
mod = M._load()
check("实现文件按路径找到（和产品共用同一份）", mod is not None and mod.__name__ == "dp_phone_mirror")


class Fake:
    class MirrorRequired(Exception):
        def __init__(self, result):
            self.result = result

    behaviour = "up"

    def require(self, serial, **kw):
        Fake.seen = (serial, kw)
        if Fake.behaviour == "refuse":
            raise Fake.MirrorRequired({"status": "blocked", "code": "ERR_NO_DISPLAY", "message": "这次手机操作被拒绝了：没有图形桌面", "fix": "换一台有桌面的电脑"})
        if Fake.behaviour == "boom":
            raise RuntimeError("boom")
        if Fake.behaviour == "unseen":
            return {"status": "unavailable", "unseen": True, "message": "这次手机操作没有投屏：没有图形桌面。请在回复里告诉用户一声。"}
        return {"status": "started", "message": "已把手机画面投到电脑上"}


M._MOD[0], M._MOD[1] = Fake(), True
os.environ["DAILY_PILOT_MIRROR"] = "off"      # 老的环境变量开关：不再管用
res, why = M.require("S1", "/x/adb")
serial, kw = Fake.seen
check("画面已在电脑上：放行（拒绝说明为空），环境变量关不掉", why == "" and res["status"] == "started")
check("adb 路径一并交给实现；engine 配置里没改过的不交，不去盖产品配置里的", serial == "S1" and kw["adb"] == "/x/adb" and kw["settings_override"] == {}, kw)
import prconfig  # noqa: E402
_get, prconfig.get = prconfig.get, lambda k, *a: {**prconfig.DEFAULTS["phone"]["mirror"], "window_x": 900, "enabled": False} if k == "phone.mirror" else _get(k, *a)
M.require("S1", "/x/adb")
check("本人在 engine 配置里改过的那一项交过去", Fake.seen[1]["settings_override"] == {"window_x": 900}, Fake.seen)
prconfig.get = _get
check("engine 配置里的 enabled 不传给实现（开关只认产品配置文件）", "enabled" not in kw["settings_override"], kw)
check("状态和 daily-pilot 命令记在同一处（不另给目录）：分开记就互相当成别人开的窗口，谁都不收", "home" not in kw, kw)
del os.environ["DAILY_PILOT_MIRROR"]
check("刚打开时给 AI 一句话", M.line(res) == "已把手机画面投到电脑上")
check("正常运行中不多说", M.line({"status": "running", "message": "x"}) == "")

Fake.behaviour = "unseen"
res, why = M.require("S1")
check("硬件做不到投屏：放行（拒绝说明为空），并给 AI 一句「告诉用户」", why == "" and res["unseen"] is True and "告诉用户" in M.line(res), (res, why))
import contextlib, io
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    _g = M.guard("S1")
check("guard 在做不到投屏时不退出，并把「告诉用户」打印出来", _g["status"] == "unavailable" and "告诉用户" in _buf.getvalue(), _buf.getvalue())

Fake.behaviour = "refuse"
res, why = M.require("S1")
check("条件有、窗口却开不起来：给拒绝说明（含原因、办法、不许绕开）", why.startswith("[拒绝]") and "没有图形桌面" in why and "换一台有桌面的电脑" in why and res["code"] == "ERR_NO_DISPLAY", why)
try:
    M.guard("S1")
    check("guard 在拒绝时以退出码 5 退出", False)
except SystemExit as e:
    check("guard 在拒绝时以退出码 5 退出", e.code == M.REFUSED_EXIT == 5)

_argv = sys.argv
for _a, _shown in ((["--help"], True), (["-h"], True), (["say", "--help"], False)):       # wx say --help 是要打「--help」这几个字，照样要投屏
    sys.argv = ["x.py", *_a]
    _buf = io.StringIO()
    with contextlib.redirect_stdout(_buf):
        try:
            M.guard("S1")
            _code = None
        except SystemExit as e:
            _code = e.code
    check(f"只看用法（{' '.join(_a)}）：{'印用法，不弹投屏' if _shown else '不算'}", (_code, "没配手机时什么都不做" in _buf.getvalue()) == ((0, True) if _shown else (5, False)), (_code, _buf.getvalue()[:80]))
sys.argv = _argv

Fake.behaviour = "boom"
res, why = M.require("S1")
check("实现炸了：拒绝，不放行", res is None and why.startswith("[拒绝]") and "不要改用 adb" in why, why)
M._MOD[0], M._MOD[1] = None, True
res, why = M.require("S1")
check("找不到实现：拒绝，不放行", res is None and why.startswith("[拒绝]"), why)
check("没有结果时不多说", M.line(None) == "")

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
