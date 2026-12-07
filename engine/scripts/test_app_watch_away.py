#!/usr/bin/env python3
"""app_watch 的「手机在外面」判断（读看门狗记的状态）：路径在私网外面（down / 绕中继）且看门狗自己还在跑，才算在外面；
私网通、看门狗状态过期、没记离开时刻、读不到都不算。只测 watchdog_away 这个函数，用临时文件，不连手机、不发消息。python3 scripts/test_app_watch_away.py"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app_watch as W  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


now = time.time()
path = os.path.join(tempfile.mkdtemp(), "watchdog_state.json")


def put(**kw):
    st = {"last_check": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 60)), "last_kind": "derp", "away_since": now - 2 * 3600}
    st.update(kw)
    json.dump(st, open(path, "w"))
    return W.watchdog_away(now, path)


r = put()
check("绕中继、离开 2 小时：在外面，返回离开时刻", r is not None and abs(r - (now - 2 * 3600)) < 1, r)
check("路径 down 也算在外面", put(last_kind="down") is not None)
check("私网直连：不算在外面（adb 连不上就是真故障，照旧 30 分钟报）", put(last_kind="direct") is None)
check("看门狗状态 1 小时没更新（看门狗自己没在跑）：不信它", put(last_check=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600))) is None)
check("没记离开时刻：不算", put(away_since=None) is None)
check("离开时刻在未来（时钟乱了）：不算", put(away_since=now + 600) is None)
check("状态文件不在：不算", W.watchdog_away(now, path + ".nope") is None)
open(path, "w").write("not json")
check("状态文件坏了：不算", W.watchdog_away(now, path) is None)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
