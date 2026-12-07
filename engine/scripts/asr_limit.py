#!/usr/bin/env python3
"""asr_limit：转文字服务（MiniMax asr）被限流、额度用尽时的「熔断记号」（2026-11-10 加）。只用标准库：audio_proc 在 asr 环境里写，
midday.py、skel/retry_unpublished.py、run_understand.py 在系统 Python 里读，不能互相依赖对方的环境。

记号文件 <state_dir>/asr_limited.json（没有这个文件 = 转写没被限流）：
  {"since": 第一次被限流的时刻, "last": 最近一次确认还在限流的时刻, "reason": 服务端回的原话（截断）, "alerted": 上次发提醒的时刻（没发过没有这项）}
谁写：audio_proc 遇到 429 额度用尽就 trip()；之后第一次转写成功、或者一轮跑完没有被限流，就 clear()。
谁读：
  - audio_proc：同一次限流 12 小时内只提醒一次（need_alert / mark_alerted），不然 midday 每 2 小时试一次就刷一次屏；
  - midday.py：有记号，没有新录音也再试一次转写（一次请求就知道额度回来没有），不用等 3 小时后下一批新录音；
  - 整理的重跑（retry_unpublished.py）：整理因为「录音没转写」停下时，在提醒里写清这是转写额度的事。
"""
import datetime as dt
import json
import os

import prconfig

NAME = "asr_limited.json"
ALERT_COOLDOWN_H = 12          # 同一次限流，隔多久才允许再提醒一次


def path():
    return os.path.join(prconfig.path("paths.state_dir"), NAME)


def _stamp(now=None):
    return (now or dt.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def _parse(s):
    try:
        return dt.datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def read():
    """记号内容（dict）；没有、读不出都返回 None（读不出当作没限流，宁可多试一次转写）。"""
    try:
        with open(path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("since") else None
    except (OSError, ValueError):
        return None


def _write(info):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def trip(reason, now=None):
    """确认被限流：第一次记 since，之后只更新 last 和 reason。返回记号内容。"""
    info = read() or {}
    info.setdefault("since", _stamp(now))
    info["last"], info["reason"] = _stamp(now), str(reason)[:300]
    _write(info)
    return info


def clear():
    """额度恢复（或这一轮没有被限流）：去掉记号。返回之前有没有。"""
    try:
        os.remove(path())
        return True
    except OSError:
        return False


def need_alert(info, now=None):
    """这次限流要不要提醒：没提醒过，或者上次提醒已经过了 ALERT_COOLDOWN_H 小时。"""
    last = _parse((info or {}).get("alerted"))
    return last is None or (now or dt.datetime.now()) - last >= dt.timedelta(hours=ALERT_COOLDOWN_H)


def mark_alerted(info, now=None):
    info["alerted"] = _stamp(now)
    _write(info)


def describe(info):
    """一句话：转写额度从几点起被限流（写进提醒、日志）。info 为空返回空串。"""
    if not info:
        return ""
    since, last = _parse(info.get("since")), _parse(info.get("last"))
    s = f"转写额度暂时用尽（MiniMax 限流），{since:%m-%d %H:%M} 起" if since else "转写额度暂时用尽（MiniMax 限流）"
    return s + (f"，{last:%H:%M} 还确认过没恢复" if last and since and last - since >= dt.timedelta(minutes=5) else "")
