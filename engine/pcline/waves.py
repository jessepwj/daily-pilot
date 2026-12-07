#!/usr/bin/env python3
"""电脑线·工作段由脚本切（不让 AI 切，免得同一天重跑一次分 13 段、一次分 16 段）。

两层：
  波次 wave   本人在同一个会话里连着说话的一段。同一会话里，下一句话离上一波结束超过 30 分钟就另起一波。
              s = 这一波第一句本人的话；e = 最后一句话那一轮 AI 回复结束的时刻（取 AI 干活时间段的末尾，没有就最后一句 + 1 分钟）。
  工作段 seg  摘要里的一段 = 一个会话当天所有的波次（所以每段列得出「实际的几个时段」）。
              本人在某会话里一共只说了 ≤2 句的，几个这样的小会话凑成一段「零散小事」（每段最多 5 个会话），免得每个都单独调一次模型。
清单（inbox）里每一波一条工作事件，AI 只负责写每一波「做了什么」。

编号：本人的话 m001…（按 human.jsonl 的顺序，和摘要里的引文编号一致）；波次 W01…、工作段 S01…都按开始时间排。
"""
import collections
import sys

import lib

GAP_S = 1800          # 同会话两句话隔这么久（从上一波的结束算起）就断成两波
POOL_MAX_MSGS = 2     # 一个会话当天本人一共说了不超过这么多句 → 归进「零散小事」
POOL_MAX_SESSIONS = 5


def group_key(raw, h):
    """会话分组键。Codex 长对话会换新 rollout 接着写，同一个根会话的几个线程算一个会话。"""
    k = f"{h['tool']}:{h['session_id']}"
    r = raw["sessions"].get(k, {}).get("root_session")
    return f"codex:{r}" if r else k


def _spans_by_group(raw):
    out = collections.defaultdict(list)
    for k, spans in raw["spans"].items():
        s = raw["sessions"].get(k, {})
        gk = f"codex:{s['root_session']}" if s.get("root_session") else k
        out[gk] += [tuple(x) for x in spans]
    return out


def _turn_end(spans, t):
    """t 那一刻所在的 AI 干活时间段的末尾；不在任何时间段里返回 t + 60。"""
    best = None
    for s, e in spans:
        if s - 30 <= t <= e + 1:
            best = e if best is None else max(best, e)
    return max(best, t + 60) if best is not None else t + 60


def build(raw):
    """→ (waves, segments)。mid 编号按 raw['human'] 顺序。"""
    human = raw["human"]
    spans = _spans_by_group(raw)
    by = collections.defaultdict(list)
    for i, h in enumerate(human, 1):
        by[group_key(raw, h)].append((f"m{i:03d}", h))
    waves = []
    for gk, items in by.items():
        items.sort(key=lambda x: x[1]["ts"])
        cur = None
        for mid, h in items:
            end = _turn_end(spans.get(gk, []), h["ts"])
            if cur and h["ts"] - cur["e"] < GAP_S:
                cur["e"] = max(cur["e"], end)
                cur["message_ids"].append(mid)
            else:
                cur = {"key": gk, "s": h["ts"], "e": end, "message_ids": [mid]}
                waves.append(cur)
    waves.sort(key=lambda w: (w["s"], w["key"]))
    for i, w in enumerate(waves, 1):
        w["id"] = f"W{i:02d}"
        w["s_hm"], w["e_hm"] = hm(w["s"]), hm(w["e"])
    # 工作段：每个会话一段；小会话凑堆
    sess = collections.OrderedDict()
    for w in waves:
        sess.setdefault(w["key"], []).append(w)
    big, small = [], []
    for gk, ws in sess.items():
        n = sum(len(w["message_ids"]) for w in ws)
        (small if n <= POOL_MAX_MSGS else big).append((gk, ws))
    groups = [{"keys": [gk], "waves": ws, "pooled": False} for gk, ws in big]
    for i in range(0, len(small), POOL_MAX_SESSIONS):
        chunk = small[i:i + POOL_MAX_SESSIONS]
        groups.append({"keys": [gk for gk, _ in chunk], "waves": [w for _, ws in chunk for w in ws], "pooled": True})
    for g in groups:
        g["waves"].sort(key=lambda w: w["s"])
        g["s"], g["e"] = g["waves"][0]["s"], max(w["e"] for w in g["waves"])
    groups.sort(key=lambda g: g["s"])
    segments = []
    for i, g in enumerate(groups, 1):
        sid = f"S{i:02d}"
        for w in g["waves"]:
            w["seg"] = sid
        segments.append({"id": sid, "keys": g["keys"], "pooled": g["pooled"], "start": hm(g["s"]), "end": hm(g["e"]),
                         "s": g["s"], "e": g["e"], "wave_ids": [w["id"] for w in g["waves"]],
                         "message_ids": [m for w in g["waves"] for m in w["message_ids"]]})
    return waves, segments


def hm(ep):
    import datetime as dt
    return dt.datetime.fromtimestamp(ep).strftime("%H:%M")


if __name__ == "__main__":
    import json
    import os
    import understand as U
    rawdir = sys.argv[1]
    raw = U.load_raw(rawdir)
    waves, segs = build(raw)
    lab = U.session_labels(raw)
    print(len(waves), "波次", len(segs), "段")
    for s in segs:
        names = "、".join((lab.get(k, {}).get("title") or k)[:16] for k in s["keys"])
        print(s["id"], s["start"], s["end"], "池" if s["pooled"] else "  ", len(s["message_ids"]), "句", names)
        for wid in s["wave_ids"]:
            w = next(x for x in waves if x["id"] == wid)
            print("   ", wid, w["s_hm"], w["e_hm"], len(w["message_ids"]), (lab.get(w["key"], {}).get("title") or "")[:14])
