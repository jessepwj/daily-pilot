#!/usr/bin/env python3
"""phone_mirror：把手机画面投到电脑上，而且是强制的。手机操作脚本（phonelab.run、ph.py、wx.py、unlock.py 等）一动手机就调 require()。

实现只有一份，在 Daily Pilot 的 daily_pilot/phone/mirror.py（scrcpy 只读窗口；停手 1 分钟自己收起，人也可以随时关，没开着就再弹；缺 scrcpy 会现场装固定版本）。
这里只负责：按路径加载那份实现（engine 脚本是直接运行的，不一定能 import daily_pilot 包）、把配置（prconfig 的 phone.mirror）和 adb 路径交给它。
铁律：条件做得到（有 ADB、有桌面、scrcpy 有或能装）却没开起来，这次手机操作就不做（返回拒绝说明，调用方照原样告诉本人，不许改用别的办法绕开）；
条件本来就做不到（只有无线桥接、没有桌面、没有 scrcpy 安装包）的不拦，结果里 status=unavailable、unseen=True，由 line() 提示 AI 告诉用户这次没投屏。也绝不通过投屏窗口去点、去输入。
唯一的开关是产品配置文件里的 phone.mirror.enabled，只有本人手工改；engine 配置里的同名项、环境变量都不管用。
"""
import importlib.util
import os
import sys

_MOD = [None, False]
REFUSED_EXIT = 5      # 和执行器模式的拒绝同一个退出码：这条命令被代码拦住了


def _load():
    if _MOD[1]:
        return _MOD[0]
    _MOD[1] = True
    try:
        here = os.path.dirname(os.path.realpath(__file__))
        path = os.path.join(os.path.dirname(os.path.dirname(here)), "daily_pilot", "phone", "mirror.py")
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("dp_phone_mirror", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _MOD[0] = mod
    except Exception:
        _MOD[0] = None
    return _MOD[0]


def _refusal(res):
    """给 AI 和本人看的拒绝说明：原因、怎么办，以及不许绕开。"""
    res = res or {}
    text = "[拒绝] " + str(res.get("message") or "投屏没有开起来，这次手机操作没做。投屏是强制的，请如实告诉本人，不要改用 adb 或别的办法绕开。")
    if res.get("fix"):
        text += " 办法：" + str(res["fix"])
    return text


def require(dev, adb=None):
    """强制投屏。返回 (结果字典, 拒绝说明)：拒绝说明为空 = 画面已在电脑上（或本人在配置文件里手工关了），可以动手机；
    不为空 = 这次操作不能做，原样告诉本人。没配手机（dev 为空）时什么都不做。"""
    if not dev:
        return None, ""
    mod = _load()
    if mod is None:
        return None, _refusal({"message": "投屏程序（daily_pilot/phone/mirror.py）找不到或加载不了，所以这次手机操作没做。投屏是强制的，请如实告诉本人，不要改用 adb 或别的办法绕开。"})
    try:
        import prconfig
        usual = prconfig.DEFAULTS["phone"]["mirror"]      # 只交本人在 engine 配置里真改过的：把缺省值也交过去，会盖掉产品配置里的，两套命令轮流按各自的设置关窗重开
        override = {k: v for k, v in dict(prconfig.get("phone.mirror")).items() if k != "enabled" and v != usual.get(k)}   # 开关只认产品配置文件，engine 配置里的 enabled 不算
        return mod.require(dev, settings_override=override, adb=adb), ""     # 状态和 daily-pilot 命令记在同一处：分开记就会互相当成别人开的窗口，谁都不去收
    except mod.MirrorRequired as exc:
        return exc.result, _refusal(exc.result)
    except Exception as exc:
        return None, _refusal({"message": f"投屏检查自己出错了（{type(exc).__name__}: {exc}），所以这次手机操作没做。投屏是强制的，请如实告诉本人，不要改用 adb 或别的办法绕开。"})


def guard(dev, adb=None):
    """独立命令的入口用：投屏没开起来就打印拒绝说明并以退出码 5 退出；否则返回结果字典。"""
    if sys.argv[1:] in (["-h"], ["--help"]):        # 只看用法：印出来就走，不动手机，也不弹投屏
        print((sys.modules["__main__"].__doc__ or "").strip())
        sys.exit(0)
    res, why = require(dev, adb)
    if why:
        print(why)
        sys.exit(REFUSED_EXIT)
    note = line(res)
    if note:
        print(note)         # 刚弹出窗口 / 这次做不到投屏：让调用的 AI 看到，并转告本人
    return res


def line(res):
    """给 AI 看的一句话：只在刚打开、被关后重开、这次做不到投屏时说；一切正常或被关掉时返回空串。"""
    try:
        if not res:
            return ""
        if res.get("status") in ("started", "failed", "unavailable"):
            return str(res.get("message") or "")
    except Exception:
        pass
    return ""


if __name__ == "__main__":
    # python3 phone_mirror.py guard <设备> [adb]   给 shell 脚本用：投屏没开起来就打印拒绝说明并退出 5
    if len(sys.argv) >= 3 and sys.argv[1] == "guard":
        guard(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
