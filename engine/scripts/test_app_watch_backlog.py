#!/usr/bin/env python3
"""app_watch 的「电脑确认积压」提醒：手机上最老的未确认文件放满 2 天（白天）才报；不到、夜里、手机没报数都不报。
只测 evaluate 这个纯函数，用假的读数，不连手机、不发消息。python3 scripts/test_app_watch_backlog.py"""
import datetime as dt
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app_watch as W  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


def reading(hour, cleanup):
    now = dt.datetime(2026, 10, 14, hour, 0, 0).timestamp()
    return types.SimpleNamespace(now=now, status=None, health={"updated": now * 1000, "mods": {"cleanup": cleanup} if cleanup is not None else {}}, free_gb=None)


def backlog(r):
    issues, _ = W.evaluate(r, 5.0)
    return [i for i in issues if i.key == "confirm_backlog"]


CL = {"oldest_unconfirmed_age_days": 2.5, "unconfirmed_files": 241, "rec_unconfirmed_files": 230, "rec_unconfirmed_mb": 900, "unconfirmed_mb": 950, "unconfirmed_days": 7}
got = backlog(reading(14, CL))
check("白天、最老的未确认文件 2.5 天：报一条", len(got) == 1, str(got))
if got:
    check("标题写明文件数和天数；正文写明录音个数、谁确认", "241" in got[0].title and "2" in got[0].title and "230" in got[0].detail and "app_pull" in got[0].detail and "capture_pull" in got[0].detail, got[0].detail)
    check("正文指到 daily-pilot full status 和任务名，不写死某台机器的日志路径", "daily-pilot full status" in got[0].detail and "/Users" not in got[0].detail and "scratch/" not in got[0].detail)
check("不到 2 天（1.9）：不报", not backlog(reading(14, dict(CL, oldest_unconfirmed_age_days=1.9))))
check("刚好 2 天：报", len(backlog(reading(14, dict(CL, oldest_unconfirmed_age_days=2)))) == 1)
check("夜里（03:00）：不报", not backlog(reading(3, CL)))
check("手机没报这个字段（旧版 App）：不报，也不崩", not backlog(reading(14, {})) and not backlog(reading(14, None)))

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
