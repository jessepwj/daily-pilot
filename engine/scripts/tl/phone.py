"""phone：不碰界面、只用 adb 读手机上的东西（通知列表、系统计步服务）。全是后台命令，不亮屏、不开应用。"""
import datetime as dt
import os
import re
import subprocess

import phone_conf as PC
import prconfig

from .core import devices

ADB = prconfig.tool("adb")


def sh(cmd, dev=None, timeout=60):
    dev = dev or devices.cur()["remote"]
    return subprocess.run([ADB, "-s", dev, "shell", cmd], capture_output=True, text=True, errors="replace", timeout=timeout).stdout


def connect(dev=None):
    dev = dev or devices.cur()["remote"]
    PC.safe_connect(ADB, dev, 15)      # 只连 IP[:端口]；USB 序列号交给 adb connect 会造出僵尸条目（见 phone_conf.safe_connect）
    return sh("echo ok", dev, 15).strip() == "ok"


def _unwrap(v):
    """dumpsys 把文字包成 `String (内容)` 或 `SpannableString (内容)`，取出内容。"""
    m = re.match(r"^\w+ \((.*)\)$", v.strip(), re.S)
    return m.group(1) if m else v.strip()


def parse_notifications(text):
    """`dumpsys notification --noredact` → 通知列表。每条：key pkg user when title text flags(set) channel imp。"""
    out = []
    for blk in re.split(r"\n(?=\s*NotificationRecord\()", text)[1:]:
        key = re.search(r"\bkey=(\S+)", blk)
        pkg = re.search(r"pkg=(\S+)", blk)
        if not (key and pkg):
            continue
        user = re.search(r"user=UserHandle\{(\d+)\}", blk)
        when = re.search(r"\bwhen=(\d+)", blk)
        title = re.search(r"android\.title=([^\n]*)", blk)
        body = re.search(r"android\.text=([^\n]*)", blk)
        big = re.search(r"android\.bigText=([^\n]*)", blk)
        flags = re.search(r"\bflags=([A-Z_|]+)", blk)
        chan = re.search(r"Notification\(channel=(\S+)", blk)
        imp = re.search(r"importance=(\d+)", blk)
        t = _unwrap(title.group(1)) if title else ""
        x = _unwrap(body.group(1)) if body else ""
        b = _unwrap(big.group(1)) if big else ""
        out.append({
            "key": key.group(1), "pkg": pkg.group(1), "user": user.group(1) if user else "0",
            "when": int(when.group(1)) if when else 0,
            "title": "" if t == "null" else t, "text": "" if x == "null" else (b if len(b) > len(x) and b != "null" else x),
            "flags": sorted((flags.group(1) if flags else "").split("|")) if flags else [],
            "channel": chan.group(1) if chan else "", "imp": int(imp.group(1)) if imp else 0,
        })
    return out


def read_notifications(dev=None):
    return parse_notifications(sh("dumpsys notification --noredact", dev, 60))


STEP_BOUT = re.compile(r"^\s*\d+ Steps: (\d+), Mode: (\d+), BeginTime: (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d):\d+, EndTime: (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d):\d+", re.M)
STEP_TOTAL = re.compile(r"Today Total steps: (\d+), walk: (\d+), run: (\d+), treadmill: (\d+)")


def read_steps(dev=None):
    """系统计步服务 `dumpsys miui_step_counter_service`：今天的总步数和每一段走路（起止时间、步数、模式）。
    模式 2 是走路（本机实测，跑步的编号等有数据再核）。返回 {total, walk, run, treadmill, bouts:[[begin,end,steps,mode],...]} 或 None。"""
    text = sh("dumpsys miui_step_counter_service", dev, 30)
    m = STEP_TOTAL.search(text)
    if not m:
        return None
    return {"total": int(m.group(1)), "walk": int(m.group(2)), "run": int(m.group(3)), "treadmill": int(m.group(4)),
            "bouts": [[b, e, int(n), int(md)] for n, md, b, e in STEP_BOUT.findall(text)]}
