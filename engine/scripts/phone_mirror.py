#!/usr/bin/env python3
"""phone_mirror：把手机画面投到电脑上（旁路，只给人看）。手机操作脚本（phonelab.run、ph.py）一动手机就调 ensure()。

实现只有一份，在 Daily Pilot 的 daily_pilot/phone/mirror.py（scrcpy 只读窗口；窗口由人自己关，没开着就再弹；找不到 scrcpy 不现场下载）。
这里只负责：按路径加载那份实现（engine 脚本是直接运行的，不一定能 import daily_pilot 包）、把配置（prconfig 的 phone.mirror）和 adb 路径交给它。
铁律：任何出错都吞掉，绝不影响手机操作；也绝不通过投屏窗口去点、去输入。环境变量 DAILY_PILOT_MIRROR=off 关闭。
"""
import importlib.util
import os

_MOD = [None, False]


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


def ensure(dev, adb=None):
    """确保投屏窗口开着；返回结果字典（status: running/started/off/unavailable/failed…），出任何错返回 None。不等窗口出现。"""
    if not dev:
        return None
    try:
        mod = _load()
        if mod is None:
            return None
        import prconfig
        state = prconfig.path("paths.state_dir") or None
        return mod.note(dev, settings_override=dict(prconfig.get("phone.mirror")), home=state, adb=adb)
    except Exception:
        return None


def line(res):
    """给 AI 看的一句话：只在刚打开、被关后重开、没开成时说；一切正常或被关掉时返回空串。"""
    try:
        if not res:
            return ""
        if res.get("status") in ("started", "failed", "unavailable"):
            return str(res.get("message") or "")
    except Exception:
        pass
    return ""
