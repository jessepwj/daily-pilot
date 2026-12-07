#!/usr/bin/env python3
"""ts_watchdog 的「手机回来了就叫一次拉取」：离开网络超过 15 分钟再回到直连、或上一轮拉取没拉完且线路是直连，才叫起 midday.py --force；
刚离开不久、还在外面、拉取正在跑、两次叫得太近、开关关了都不叫；没拉完的最多连叫 3 次。全用假的进程表和假的拉取状态，不起任何进程。python3 scripts/test_ts_watchdog_kick.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ts_watchdog as W  # noqa: E402
import portable  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


SPAWNED = []
portable.spawn_detached = lambda argv, **k: SPAWNED.append(list(argv)) or None
W.PC.process_running = lambda regex: []
PULL = {}
W.pull_state = lambda: PULL
NOW = 1_800_000_000


def kick(state, kind="direct", now=NOW):
    SPAWNED.clear()
    return W.maybe_kick_pull(state, kind, now), len(SPAWNED)


check("路径分类", [W.path_kind(x) for x in ("direct:192.0.2.8:45065", "derp:hkg", "down", "error:x")] == ["direct", "derp", "down", "other"])
r, n = kick({"away_since": NOW - 2 * 3600})
check("离开 2 小时后回到直连：叫起一次 midday.py --force", n == 1 and "离开网络约 120 分钟" in r and SPAWNED[0][-2:] == [os.path.join(W.ROOT, "scripts", "midday.py"), "--force"], (r, SPAWNED))
st = {"away_since": NOW - 5 * 60}
r, n = kick(st)
check("只离开 5 分钟（网络抖一下）：不叫，离开标记清掉", n == 0 and "away_since" not in st, (r, st))
st = {"away_since": NOW - 2 * 3600}
r, n = kick(st, kind="derp")
check("还在外面（绕中继）：不叫，离开标记留着", n == 0 and "away_since" in st)
st = {"away_since": NOW - 2 * 3600, "last_kick": NOW - 5 * 60}
r, n = kick(st)
check("5 分钟前刚叫过：不叫", n == 0)
W.PC.process_running = lambda regex: ["123"]
r, n = kick({"away_since": NOW - 2 * 3600})
check("拉取正在跑：不重复叫，日志写明", n == 0 and "正在跑" in r, r)
W.PC.process_running = lambda regex: []
PULL.update({"complete": False, "failed": ["a：b", "c：d"]})
st = {}
r, n = kick(st)
check("没离开过，但上一轮拉取没拉完、线路是直连：叫", n == 1 and "没拉完（2 件没拉成）" in r and st["incomplete_kicks"] == 1, (r, st))
for i in range(2):
    kick(st, now=NOW + (i + 1) * 3600)
r, n = kick(st, now=NOW + 5 * 3600)
check("没拉完的最多连叫 3 次，之后交给定时任务", n == 0 and st["incomplete_kicks"] == 3, (r, st))
PULL.clear()
PULL.update({"complete": True, "failed": []})
r, n = kick(st, now=NOW + 6 * 3600)
check("拉完整了：计数清零，不叫", n == 0 and st["incomplete_kicks"] == 0, st)
PULL.clear()
r, n = kick({}, now=NOW)
check("读不到拉取状态（硬盘没插）：不叫", n == 0)
W.prconfig.get = (lambda orig: lambda k, d=None: False if k == "phone.watchdog.kick_pull" else orig(k, d))(W.prconfig.get)
r, n = kick({"away_since": NOW - 2 * 3600})
check("phone.watchdog.kick_pull=false：不叫", n == 0)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
