"""电脑线·要装哪些定时任务：平台无关的清单，装任务的人（macOS 的 install.py、Windows 由 Daily Pilot 的 `daily-pilot full schedule install` 转成计划任务）照它装。
本模块只描述，不装任何东西。时刻都取自配置 schedule.lines.pc.*（缺省 12:28 / 00:20 / 12:40 / 01:30）。

每个任务：
  name       任务名（macOS 的 launchd 标签 = launchd.label_prefix + "." + name）
  key        install.py 的子命令用
  script     pcline/ 下的脚本；args 是它的参数。完整命令用 command(job)
  trigger    {"type": "daily", "at": "HH:MM"} 每天一次
             {"type": "interval", "every_s": 60, "run_at_load": True} 每 N 秒一次（macOS 采样器）
             {"type": "logon"} 用户登录时起，常驻（Windows 采样器）
  user_session   True = 必须以「只在用户登录时运行」的方式跑（采样器要读前台窗口、键鼠闲置，会话 0 没有交互桌面，什么都读不到）
  windowless     True = Windows 上用 pythonw.exe 跑，不弹黑窗口
  run_missed     True = 电脑那个点正好睡着/关机，开机后尽快补跑（计划任务的「错过后尽快运行」；launchd 本身会补一次）
  restart_on_failure  True = 挂了自动再拉起（常驻的采样循环）
  needs_network  True = 要联网、调 claude（模型）
  note       一句话说明
"""
import os
import sys

import lib
import plat
import prconfig


def _at(key):
    return str(prconfig.time("schedule.lines.pc." + key))


def jobs(platform=None):
    """要装的任务列表。platform 缺省取当前平台（mac / win）。"""
    which = platform or plat.current()
    if which == "win":
        sampler = {"name": "pc-presence", "key": "presence", "script": "presence.py", "args": ["--loop"], "trigger": {"type": "logon"},
                   "user_session": True, "windowless": True, "restart_on_failure": True, "run_missed": False, "needs_network": False,
                   "note": "个人记录·电脑线：登录后常驻，每分钟采一次在不在电脑前、前台软件（单实例，已有一个在跑就退出）。"
                           "替代做法：不用常驻，改成每 1 分钟重复一次的触发器，命令去掉 --loop（每次采一行就退出）"}
    else:
        sampler = {"name": "pc-presence", "key": "presence", "script": "presence.py", "args": [], "trigger": {"type": "interval", "every_s": 60, "run_at_load": True},
                   "user_session": True, "windowless": False, "restart_on_failure": False, "run_missed": False, "needs_network": False,
                   "note": "个人记录·电脑线：每分钟采一次在不在电脑前"}
    cron = lambda name, key, args, at, note, net: {  # noqa: E731
        "name": name, "key": key, "script": "run.py", "args": args, "trigger": {"type": "daily", "at": _at(at)}, "user_session": False,
        "windowless": False, "restart_on_failure": False, "run_missed": True, "needs_network": net, "note": note}
    return [
        sampler,
        cron("pc-line-midday", "midday", ["midday"], "midday", "个人记录·电脑线：午间跑批，覆盖到启动时刻，整理起跑前交齐", True),
        cron("pc-line-night", "night", ["night"], "night", "个人记录·电脑线：凌晨跑批，昨天全天，整理起跑前交齐", True),
        cron("pc-line-wd-midday", "wd-midday", ["watchdog", "midday"], "watchdog_midday", "个人记录·电脑线：午间看门狗，缺了补跑，补不上通知本人", False),
        cron("pc-line-wd-night", "wd-night", ["watchdog", "night"], "watchdog_night", "个人记录·电脑线：凌晨看门狗，缺了补跑，补不上通知本人", False),
    ]


def python_for(job):
    """跑这个任务用的 python：正在用的这个解释器；Windows 上 windowless 的任务换成同目录的 pythonw.exe（有的话）。"""
    py = sys.executable
    if job.get("windowless") and os.name == "nt":
        w = os.path.join(os.path.dirname(py), "pythonw.exe")
        if os.path.exists(w):
            return w
    return py


def command(job, python=None):
    """任务的完整命令行（argv 列表）：[python, 脚本绝对路径, *参数]。"""
    return [python or python_for(job), os.path.join(lib.PCLINE, job["script"]), *job["args"]]


if __name__ == "__main__":
    import json
    print(json.dumps([{**j, "command": command(j)} for j in jobs(sys.argv[1] if len(sys.argv) > 1 else None)], ensure_ascii=False, indent=1))
