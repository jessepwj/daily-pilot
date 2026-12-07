#!/usr/bin/env python3
"""电脑线·按时间的清单：把原料（和理解后的工作段）写成时间线 inbox 里的事件，网页自动出现。

写到 <硬盘>/个人记录/时间线/inbox/电脑/日期.jsonl，每行一个事件，字段同《个人时间线底座》：
  lane（固定「电脑」）、kind、title、s/e（距当天 0 点的秒数）、imp（0 噪音默认折叠、1 普通、2 要紧、3 当天核心）、detail、meta（meta.path 指向摘要或原料）
一天只放 20～40 条（上限 40 是硬的：超了按价值从低到高把相邻的事件合并，见 wave_events），本人看一眼就知道几点在电脑前、在干什么；逐句的话在原料 human.jsonl（骨架直接读），不进清单。
kind：
  work     工作事件 = 一波（本人在同一会话里连着说话的一段，同会话隔 30 分钟断开；脚本切的）。s = 这波第一句，e = 最后一句那轮 AI 回复结束。
           title = 这波做了什么（理解阶段写；没有理解时用会话名 + 第一句）；imp 2 = 这波里有候选决定，1 = 普通，0 = 只有斜杠命令。
           detail 里带：本人在这期间浏览的域名、知识库的重点提交。说话很少的小波（≤2 句、不到 10 分钟）相邻的合成一条「零散小事」。
  present  在电脑前的一块。采样器覆盖的时段用键鼠闲置/锁屏（强证据）；采样器没覆盖的时段（比如开始记之前）用前台软件 + 本人发话时刻推断，标「弱证据」。
  ai_bg    AI 后台干活：每天最多 3 条（上午 / 下午 / 晚上各一条，「AI 后台 N 次」），只记次数和时段。
用法：python3 events.py 2026-10-14 [--until 12:28] [--raw 原料目录] [--out 输出文件]
"""
import argparse
import collections
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ego as egomod  # noqa: E402
import lib  # noqa: E402
import understand as U  # noqa: E402
import waves as waves_mod  # noqa: E402

LANE = "电脑"
TINY_MSGS, TINY_SECS, TINY_JOIN = 2, 600, 1200     # 小波：≤2 句、不到 10 分钟；相邻（隔不超过 20 分钟）的合成一条
EVENT_CAP, MIN_WORK_LIMIT = 40, 15                 # 一天清单的硬上限；工作事件至少留 15 条。超了就把价值最低的相邻两条合成一条
PRESENT_MERGE_S = 600                              # 在电脑前的块，隔不到 10 分钟的合并
WEAK_MERGE_S, WEAK_MIN_S = 900, 300                # 弱证据块，隔不到 15 分钟的合并；不到 5 分钟的丢（含本人发话的除外）


def sod(ep, day0):
    return int(round(ep - day0))


def ev(kind, title, s, e, imp, day0, detail=None, meta=None):
    d = {"lane": LANE, "kind": kind, "title": title, "s": sod(s, day0), "e": sod(e, day0), "imp": imp}
    if detail:
        d["detail"] = detail
    if meta:
        d["meta"] = meta
    return d


def decision_todo_ids(md):
    """从某段的摘要里取出「候选决定」「候选待办（本人要做）」两项里引用的消息编号。"""
    dec, todo = set(), set()
    m = re.search(r"\*\*候选决定\*\*[：:](.*?)(?=\n- \*\*候选待办|\Z)", md, re.S)
    if m:
        dec = set(re.findall(r"m\d{3}", m.group(1)))
    m = re.search(r"\*\*候选待办和提醒[^*]*\*\*[：:](.*?)(?=\n- \*\*AI 在等本人|\n- \*\*出现的人|\Z)", md, re.S)
    if m:
        todo = set(re.findall(r"m\d{3}", m.group(1)))
    return dec, todo


def hm(ep):
    return dt.datetime.fromtimestamp(ep).strftime("%H:%M")


# ───────────── 区间小工具 ─────────────

def merge_iv(ivs, gap=0):
    out = []
    for s, e in sorted(ivs):
        if out and s - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def subtract(base, cut):
    """base 区间列表去掉 cut 区间列表。"""
    out = []
    for s, e in base:
        cur = [[s, e]]
        for cs, ce in cut:
            nxt = []
            for a, b in cur:
                if ce <= a or cs >= b:
                    nxt.append([a, b])
                else:
                    if cs > a:
                        nxt.append([a, cs])
                    if ce < b:
                        nxt.append([ce, b])
            cur = nxt
        out += cur
    return out


def overlap(a, b):
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


# ───────────── 工作事件（波次） ─────────────

def wave_events(day, raw, waves, segs, workdir, day0, rel_raw, limit=None):
    metas, dec_by_seg = {}, {}
    if workdir:
        mp = os.path.join(workdir, "metas.json")
        if os.path.exists(mp):
            metas = json.load(open(mp, encoding="utf-8"))
        for sg in segs:
            p = os.path.join(workdir, f"{sg['id']}.md")
            if os.path.exists(p):
                dec_by_seg[sg["id"]], _ = decision_todo_ids(open(p, encoding="utf-8").read())
    mid_h = {f"m{i:03d}": h for i, h in enumerate(raw["human"], 1)}
    lab = U.session_labels(raw)
    items = []
    for w in waves:
        hs = [mid_h[m] for m in w["message_ids"]]
        sess = lab.get(w["key"], {})
        title = (metas.get(w.get("seg"), {}).get("waves") or {}).get(w["id"])
        only_cmd = all(h["kind"] in ("command", "interrupt") for h in hs)
        if not title:
            first = re.sub(r"\s+", " ", next((h["text"] for h in hs if h["kind"] not in ("command", "interrupt")), hs[0]["text"])).strip()
            title = f"《{(sess.get('title') or '')[:14]}》{first[:28]}"
        dec = dec_by_seg.get(w.get("seg"), set())
        imp = 2 if any(m in dec for m in w["message_ids"]) else (0 if only_cmd else 1)
        items.append({"w": w, "title": title, "imp": imp, "hs": hs, "sess": sess, "only_cmd": only_cmd})
    # 小波合并：相邻的小波合成「零散小事」
    def make_group(group):
        flat = [x for g in group for x in g.get("merged", [g])]
        s_ = min(g["w"]["s"] for g in flat)
        e_ = max(g["w"]["e"] for g in flat)
        return {"w": {"id": "+".join(g["w"]["id"] for g in flat), "s": s_, "e": e_, "message_ids": [m for g in flat for m in g["w"]["message_ids"]],
                      "seg": flat[0]["w"].get("seg"), "segs": sorted({g["w"].get("seg") for g in flat if g["w"].get("seg")})},
                "title": "零散小事：" + "；".join(g["title"] for g in flat)[:90], "imp": max(g["imp"] for g in flat),
                "hs": [h for g in flat for h in g["hs"]], "sess": None, "merged": flat, "only_cmd": all(g["only_cmd"] for g in flat)}

    out, group = [], []

    def flush():
        nonlocal group
        if len(group) == 1:
            out.append(group[0])
        elif group:
            out.append(make_group(group))
        group = []
    for it in sorted(items, key=lambda x: x["w"]["s"]):
        w = it["w"]
        tiny = len(w["message_ids"]) <= TINY_MSGS and w["e"] - w["s"] < TINY_SECS and it["imp"] < 2
        if tiny and group and w["s"] - max(g["w"]["e"] for g in group) <= TINY_JOIN:
            group.append(it)
            continue
        flush()
        if tiny:
            group = [it]
        else:
            out.append(it)
    flush()
    # 硬上限：清单总数超 EVENT_CAP 时，把「价值最低」的相邻两条合成一条（价值 = 重要度×12 + 本人句数 + 时长/15 分钟，加上两条之间的间隔），
    # 价值高的（有决定、说话多、时间长）最后才动；合并后的条价值是累加的，不会越滚越大。同样的输入每次得到同样的结果。
    if limit is not None:
        def cost(x):
            return x["imp"] * 12 + len(x["w"]["message_ids"]) + (x["w"]["e"] - x["w"]["s"]) / 900
        out.sort(key=lambda x: (x["w"]["s"], x["w"]["e"]))
        while len(out) > max(limit, MIN_WORK_LIMIT):
            k = min(range(len(out) - 1), key=lambda i: (cost(out[i]) + cost(out[i + 1]) + max(0, out[i + 1]["w"]["s"] - out[i]["w"]["e"]) / 1800, i))
            out[k:k + 2] = [make_group([out[k], out[k + 1]])]
    evs = []
    commits = [c for c in raw["vault"].get("commits", []) if c.get("files", 0) <= 40]
    for it in out:
        w = it["w"]
        lo, hi = w["s"], w["e"] + 600
        # 本人浏览（只记域名和标题，AI 窗口不进）
        vis = [v for v in raw["ego"] if v["who"] == "human" and lo - 300 <= v["ts"] <= hi]
        doms = collections.Counter(v["domain"] for v in vis)
        det = []
        sess = it["sess"]
        if sess:
            det.append(f"{sess.get('tool', '')}《{sess.get('title', '')}》 {w.get('s_hm', hm(w['s']))}–{w.get('e_hm', hm(w['e']))}，本人 {len(w['message_ids'])} 句（{w['id']}）")
        else:
            det.append(f"{w['id']}，本人 {len(w['message_ids'])} 句；" + "；".join(f"{(g['sess'] or {}).get('title', '')[:12]}：{g['title'][:30]}" for g in it["merged"])[:420])
        det.append(it["title"] if sess else "")
        if doms:
            det.append("本人浏览：" + "、".join(f"{d}×{n}" for d, n in doms.most_common(5)))
        cs = [c for c in commits if w["s"] <= c["ts"] <= hi + 900]
        if cs:
            det.append("知识库：" + "；".join(c["subject"][:46] for c in cs[:3]) + (f"（共 {len(cs)} 次提交）" if len(cs) > 3 else ""))
        mids = w["message_ids"]
        evs.append(ev("work", it["title"], w["s"], max(w["e"], w["s"] + 60), it["imp"], day0, detail="\n".join(x for x in det if x),
                      meta={"path": f"电脑/摘要/{day}.md", "segment": w.get("seg"), **({"segments": w["segs"]} if w.get("segs") else {}), "waves": w["id"], "messages": len(mids),
                            "human_path": f"{rel_raw}/human.jsonl", "mids": [mids[0], mids[-1]]}))
    return evs


# ───────────── 在电脑前 ─────────────

def present_events(raw, start, end_eff, day0, rel_raw):
    pres = raw["presence"]
    man = raw["manifest"]
    ps = man.get("presence_sampler") or {}
    covered = []
    if ps.get("samples"):
        f = dt.datetime.fromisoformat(ps["first"]).timestamp()
        l = dt.datetime.fromisoformat(ps["last"]).timestamp() + 60
        covered = subtract([[f, l]], [[g["s"], g["e"]] for g in pres.get("gaps", [])])
    evs = []
    # 强证据：采样器块，隔不到 10 分钟的并成一块
    blocks = merge_iv([(b["s"], b["e"]) for b in pres.get("blocks", [])], gap=PRESENT_MERGE_S)
    for s, e in blocks:
        bs = [b for b in pres.get("blocks", []) if b["s"] >= s - 1 and b["e"] <= e + 1]
        apps = collections.Counter()
        for b in bs:
            for k, v in b["apps"].items():
                apps[k] += v
        act = sum(b["active_min"] for b in bs)
        if e - s < 180:
            continue
        evs.append(ev("present", "在电脑前", s, e, 1 if e - s >= 1800 else 0, day0,
                      detail="；".join(f"{k} {v}分" for k, v in apps.most_common(4)) + f"；动过键鼠 {act} 分", meta={"path": f"{rel_raw}/presence.json", "evidence": "采样器"}))
    # 弱证据：采样器没覆盖的时段，用前台软件区间 + 本人发话时刻
    unc = subtract([[start, end_eff]], covered)
    weak = []
    for u in raw["appusage"]:
        for cs, ce in unc:
            a, b = max(u["s"], cs), min(u["e"], ce)
            if b > a:
                weak.append((a, b))
    msg_iv = []
    for h in raw["human"]:
        for cs, ce in unc:
            if cs <= h["ts"] < ce:
                msg_iv.append((h["ts"], min(h["ts"] + 60, ce)))
    for s, e in merge_iv(weak + msg_iv, gap=WEAK_MERGE_S):
        n_msg = sum(1 for h in raw["human"] if s <= h["ts"] <= e)
        if e - s < WEAK_MIN_S and not n_msg:
            continue
        apps = collections.Counter()
        for u in raw["appusage"]:
            o = overlap((u["s"], u["e"]), (s, e))
            if o >= 60:
                apps[u["name"]] += o / 60
        evs.append(ev("present", "有软件在前台用（无键鼠采样，弱证据）", s, max(e, s + 60), 1 if e - s >= 1800 else 0, day0,
                      detail="；".join(f"{k} {v:.0f}分" for k, v in apps.most_common(4)) + (f"；本人发话 {n_msg} 句" if n_msg else ""),
                      meta={"path": f"{rel_raw}/presence.json", "evidence": "前台软件区间+发话时刻"}))
    return evs


# ───────────── AI 在后台 ─────────────

def ai_bg_events(raw, day0, rel_raw):
    hum = collections.defaultdict(list)
    for h in raw["human"]:
        hum[f"{h['tool']}:{h['session_id']}"].append(h["ts"])
    buckets = {0: [], 1: [], 2: []}        # 上午 / 下午 / 晚上
    for key, spans in raw["spans"].items():
        title = raw["sessions"].get(key, {}).get("title") or key.split(":", 1)[1][:8]
        for s_ep, e_ep in spans:
            if e_ep - s_ep < 600 or any(s_ep - 900 <= t <= e_ep for t in hum.get(key, [])):
                continue
            h = dt.datetime.fromtimestamp(s_ep).hour
            buckets[0 if h < 12 else (1 if h < 18 else 2)].append((s_ep, e_ep, title))
    evs = []
    names = ["上午", "下午", "晚上"]
    bounds = [(0, 12), (12, 18), (18, 24)]
    for i, rows in buckets.items():
        if not rows:
            continue
        s, e = min(r[0] for r in rows), max(r[1] for r in rows)
        top = collections.Counter(r[2] for r in rows).most_common(4)
        lo, hi = day0 + bounds[i][0] * 3600, day0 + bounds[i][1] * 3600
        mt = sum(1 for m in raw["machine"] if lo <= m["ts"] < hi)
        evs.append(ev("ai_bg", f"AI 后台 {len(rows)} 次", s, e, 0, day0,
                      detail=f"{names[i]}：" + "、".join(f"《{t[:14]}》×{n}" for t, n in top) + f"；期间机器触发（心跳/定时/通知）{mt} 次；这些时段没有本人的话引起", meta={"path": f"{rel_raw}/ai-spans.json"}))
    return evs


def build(day, until, rawdir, workdir=None):
    start, end = lib.window(day, until)
    raw = U.load_raw(rawdir)
    day0 = lib.window(day)[0]
    rel_raw = f"电脑/原料/{day}"
    end_eff = min(end, dt.datetime.now().timestamp()) if dt.datetime.now().timestamp() > start else end
    sp = os.path.join(workdir, "segments.json") if workdir else None
    if sp and os.path.exists(sp):
        doc = json.load(open(sp, encoding="utf-8"))
        waves, segs = doc["waves"], doc["segments"]
    else:
        waves, segs = waves_mod.build(raw)
        workdir = None
    keep = lambda es: [e for e in es if 0 <= e["s"] < 86400 and day0 + e["s"] < end]  # noqa: E731
    others = keep(present_events(raw, start, end_eff, day0, rel_raw) + ai_bg_events(raw, day0, rel_raw))
    out = keep(wave_events(day, raw, waves, segs, workdir, day0, rel_raw, limit=EVENT_CAP - len(others))) + others
    out.sort(key=lambda e: (e["s"], e["e"]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--until")
    ap.add_argument("--raw")
    ap.add_argument("--out")
    ap.add_argument("--work", help="理解阶段的工作目录（有的话把每一波的标题和决定标记带进来）")
    a = ap.parse_args()
    rawdir = a.raw or os.path.join(lib.PC_BASE, "原料", a.day)
    work = a.work or os.path.join(U.WORK, a.day)
    evs = build(a.day, a.until, rawdir, work)
    out = a.out or os.path.join(lib.INBOX, a.day + ".jsonl")
    lib.write_jsonl(out, evs)
    print(out, len(evs), dict(collections.Counter(e["kind"] for e in evs)))


if __name__ == "__main__":
    main()
