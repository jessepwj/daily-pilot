"""chunk：切块规则里「脚本做的那一半」。plan 步骤让模型按提示词（prompts/plan.md）切块，这里负责三件事：

  1. 算出「不能切开的事件链」和「允许切的位置（可切点）」，写进骨架（material.skeleton_md）给模型看；
  2. 模型切完以后核对和修整（fit）：落在事件链里的边界挪到最近的可切点，太小的块并进相邻块，太大的块在最合适的停顿处切开；
  3. 夜里沿用中午已经切好的块（carry）：中午那次的块边界、导读不变，块笔记直接用（句子没变就不重跑）。

事件链 = 一次不该切开的事：
  - 通话：一通电话（录音起止）；
  - 行程：两次「长停留」（≥ LONG_STAY）之间的路上和中途的短停留连起来算一次行程，整个放进同一块
    （比如 离开公司→路上打电话→到店配眼镜→开车去聚会）；
  - 连续对话：一个语音段（相邻句间隔 ≤ 3 分钟），只要不大（块大小 ≤ W_SOFT）就不切开；大的才在停顿处切。
  事件链总量超过 W_HARD 的不再强制（只能切），日志里写明。

块大小 W = 字数 + 句数 × SENT_W。三个门槛是按 10-15、10-16 两天 24 个块的真实笔记定的（统计脚本 scratch/chunking-20261017/tools/block_stats.py）：
  块越大笔记越薄——W ≤ 1.2 万的块笔记中位 3.2k 字、每万 W 约 29 个时刻引用；1.2–1.8 万 4.3k 字、26 个；> 1.8 万 4.8k 字、20 个（最薄的 2.6 万的块每万 W 只有 11 个）；
  笔记长度几乎不随材料增长（模型每次最多写出 4–6 千字），所以 W_SOFT 1.3 万（超过就该切）、W_HARD 1.8 万（超过脚本强制切）；
  不到 W_MIN 3000 的块（几十字的短电话、只有外放的零碎段）并进相邻块，每块固定开销约 5 千 token。

这个模块不调模型、不读硬盘，只吃 material.Day（或测试里的假对象：sents、segs、stays、moves、cut）。
"""
import math
import re

SENT_W = 10                  # 块大小 = 字数 + 句数 × SENT_W（块材料的字数约 1.4 × 字数 + 16 × 句数）
W_SOFT = 13000               # 超过这个就该切（提示词里这么说；一个语音段超过它，段内的停顿才算可切点）
W_HARD = 18000               # 超过这个脚本强制切
W_MIN = 3000                 # 不到这个并进相邻块
LONG_STAY = 40 * 60          # 停留 ≥ 40 分钟算长停留，行程以长停留为界；更短的停留算行程中途
ONGOING_SLACK = 15 * 60      # 截止时刻前 15 分钟内还没结束的停留，当作长停留（截止后怎么样不知道）
CUT_MIN_GAP = 4              # 可切点：句间空隙至少这么多秒
SEG_GAP = 180                # 和 material.SEG_GAP 一致：空隙超过 3 分钟就是语音段的边界
LOC_BONUS, SEG_BONUS = 300, 200
SPLIT_WINDOW = 0.35          # 强制切开时，在理想位置前后这么多（占一块大小的比例）里挑停顿最长的


def wsum(rows):
    return sum(len(re.sub(r"\s+", "", r["text"])) + SENT_W for r in rows)


def hms(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def hm(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"


def parse_clock(x, end=False):
    if isinstance(x, (int, float)):
        return float(x)
    p = [int(v) for v in str(x).strip().split(":")]
    sec = p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)
    return sec + (60 if end and len(p) < 3 else 0)


# ---------------------------------------------------------------- 事件链
def _is_long_stay(e, cut):
    if e["kind"] != "stay":
        return False
    if e["e"] - e["s"] >= LONG_STAY:
        return True
    return cut < 86400 and e["e"] >= cut - ONGOING_SLACK       # 截止时刻前还没结束：当作长停留


def _trip_label(run):
    bits = []
    for e in run:
        if e["kind"] == "move":
            bits.append("路上 " + e["title"].replace("：", " ").split(" 公里")[0].rsplit(" ", 1)[0])
        else:
            bits.append(f"停 {e.get('place') or e['title']} {max(1, round((e['e'] - e['s']) / 60))}分")
    return "；".join(bits)


def zones(ctx):
    """不能切开的时间段（事件链）[{kind: call|trip|conv, s, e, label, ids, w, on}]。on=False 的（总量超过上限）不强制。结果记在 ctx 上。"""
    got = getattr(ctx, "_chunk_zones", None)
    if got is not None:
        return got
    cut = ctx.cut
    out = []
    # 通话：每通电话的起止
    for sg in ctx.segs:
        if sg["kind"] == "call":
            out.append({"kind": "call", "s": float(sg["s"]), "e": float(sg["e"]), "label": f"{sg.get('call_type') or '通话'} {sg.get('contact') or ''}".strip(), "ids": [sg["id"]]})
    # 行程：长停留之间的所有事件连成一次
    evs = sorted(list(ctx.stays) + list(ctx.moves), key=lambda e: e["s"])
    run = []

    def flush():
        if run:
            out.append({"kind": "trip", "s": float(run[0]["s"]), "e": float(min(run[-1]["e"], cut)), "label": _trip_label(run), "ids": []})
        run.clear()

    for e in evs:
        if _is_long_stay(e, cut):
            flush()
        else:
            run.append(e)
    flush()
    # 连续对话：每个环境录音段
    for sg in ctx.segs:
        if sg["kind"] == "ambient":
            out.append({"kind": "conv", "s": float(sg["s"]), "e": float(sg["e"]), "label": "连续对话", "ids": [sg["id"]]})
    rows = ctx.sents
    for z in out:
        inside = [r for r in rows if z["s"] <= r["t"] < z["e"]]
        z["w"] = wsum(inside)
        z["n"] = len(inside)
        z["chars"] = z["w"] - SENT_W * z["n"]
        z["on"] = z["w"] <= (W_SOFT if z["kind"] == "conv" else W_HARD)
        z["ids"] = z["ids"] or [sg["id"] for sg in ctx.segs if sg["s"] < z["e"] and sg["e"] > z["s"]]
    ctx._chunk_zones = out
    return out


def units(ctx):
    """把互相重叠的（在起作用的）事件链连成一件事：[{s, e, ids, kinds, labels, w, n, chars}]，按时间排。只含跨了多个语音段，或带着通话、行程的。"""
    zs = sorted((z for z in zones(ctx) if z["on"]), key=lambda z: z["s"])
    comps = []
    for z in zs:
        if comps and z["s"] < comps[-1]["e"]:
            c = comps[-1]
            c["e"] = max(c["e"], z["e"])
            c["zs"].append(z)
        else:
            comps.append({"s": z["s"], "e": z["e"], "zs": [z]})
    out = []
    for c in comps:
        ids = sorted({i for z in c["zs"] for i in z["ids"]}, key=lambda i: next((sg["s"] for sg in ctx.segs if sg["id"] == i), 0))
        kinds = sorted({z["kind"] for z in c["zs"] if z["kind"] != "conv"})
        if len(ids) < 2 and not kinds:
            continue
        rows = [r for r in ctx.sents if c["s"] <= r["t"] < c["e"]]
        out.append({"s": c["s"], "e": c["e"], "ids": ids, "kinds": kinds, "labels": [z["label"] for z in c["zs"] if z["kind"] != "conv"],
                    "w": wsum(rows), "n": len(rows), "chars": wsum(rows) - SENT_W * len(rows)})
    return [u for u in out if u["n"]]


# ---------------------------------------------------------------- 可切点
def _loc_times(ctx):
    ts = []
    for e in list(ctx.stays) + list(ctx.moves):
        ts += [e["s"], e["e"]]
    return sorted(ts)


def candidates(ctx, rows, zs=None):
    """rows（按开始时刻排好的句子，已去掉 skip）里所有允许切的位置。
    位置 k = 切在 rows[k-1] 和 rows[k] 之间（k ≥ 1）；要求空隙 ≥ CUT_MIN_GAP 秒，且切的时刻不落在起作用的事件链里面。
    返回 {k: {k, a, b, gap, T, q, loc}}：a = 前面最晚的结束时刻，b = 后一句开始时刻，T = 建议切在的整秒时刻（块范围写这个），q = 质量（越大越适合切）。"""
    zs = [z for z in (zs if zs is not None else zones(ctx)) if z["on"]]
    locs = _loc_times(ctx)
    out, reach = {}, None
    for k, r in enumerate(rows):
        if k > 0:
            a, b = reach, r["t"]
            gap = b - a
            if gap >= CUT_MIN_GAP:
                T = _pick_T(a, b, zs)
                if T is not None:
                    loc = any(a < x < b for x in locs)
                    q = min(gap, 600) + (LOC_BONUS if loc else 0) + (SEG_BONUS if gap >= SEG_GAP else 0)
                    out[k] = {"k": k, "a": a, "b": b, "gap": gap, "T": T, "q": q, "loc": loc}
        reach = r["e"] if reach is None else max(reach, r["e"])
    return out


def _pick_T(a, b, zs):
    """空隙 (a, b] 里选一个整秒时刻 T：不在任何起作用的事件链内部（s < T < e），取最晚的那个（紧贴后一句；后一句在事件链里面时，取事件链的结束或开始）。"""
    def inside(t):
        return any(z["s"] < t < z["e"] for z in zs)
    opts = [math.floor(b)] + [math.ceil(z["e"]) for z in zs if a < z["e"] <= b] + [math.floor(z["s"]) for z in zs if a < z["s"] < b]
    ok = [t for t in opts if a < t <= b and not inside(t)]
    return max(ok) if ok else None


# ---------------------------------------------------------------- 骨架里的两节
def sec_chains(ctx):
    """「事件链」一节：跨了多个语音段、或带着通话和行程的，整条放进同一块。"""
    us = units(ctx)
    out = ["## 事件链（整条放进同一块，不要从中间切开）",
           f"一次行程（两次长停留之间的路上，含中途 {LONG_STAY // 60} 分钟以内的短停留）、一通电话、一段连续对话（一个语音段，不超过 {W_SOFT} 就不切开）都是一件事；"
           "互相重叠的连成一条。块大小 = 字数 + 句数×10。下面是跨了多个语音段、或带着通话和行程的事件链："]
    if not us:
        return out + ["- （没有）"]
    rows = []
    for k, u in enumerate(us, 1):
        what = "；".join(u["labels"]) or "连续的几段语音"
        rows.append(f"| E{k} | {hms(u['s'])}–{hms(u['e'])} | {what} | {'、'.join(u['ids'])} | {u['chars']} | {u['w']}" + (" 超过上限，只能在里面切" if u["w"] > W_HARD else "") + " |")
    return out + ["| 链 | 时间 | 内容 | 含语音段 | 字数 | 块大小 |", "|---|---|---|---|---|---|"] + rows


def sec_cuts(ctx, segs):
    """「可切点」一节：A. 语音段之间超过 3 分钟的空隙里能切的；B. 大段（块大小超过 W_SOFT）里面能切的停顿，每个大段列停顿最长的几处。"""
    rows = ctx.sents
    cands = candidates(ctx, rows)
    out = ["## 可切点（块的边界请选在这里；前一块的结束和后一块的开始都写「切在」的时刻）"]
    a_list = [c for c in cands.values() if c["gap"] >= SEG_GAP]
    out.append(f"A. 两个语音段之间空了 {SEG_GAP // 60} 分钟以上、而且不在事件链里面的空隙：")
    if a_list:
        for c in a_list:
            prev, nxt = rows[c["k"] - 1], rows[c["k"]]
            out.append(f"- {hms(c['a'])}–{hms(c['b'])} 空 {_dur(c['gap'])}，切在 {hms(c['T'])}" + ("（地点变了）" if c["loc"] else ""))
    else:
        out.append("- （没有）")
    bigs = [sg for sg in segs if wsum(sg["_rows"]) > W_SOFT]
    out.append(f"B. 大段（块大小超过 {W_SOFT}）里面的停顿（至少 8 秒），只列每段停顿最长的前 20 处，另每 10 分钟给一句预览：")
    if not bigs:
        out.append("- （没有超过的段）")
    for sg in bigs:
        lo, hi = sg["s"], sg["e"]
        mine = {r["i"] for r in sg["_rows"]}
        inner = sorted((c for c in cands.values() if rows[c["k"]]["i"] in mine and rows[c["k"] - 1]["i"] in mine and c["gap"] >= 8), key=lambda c: -c["q"])[:20]
        inner = sorted(inner, key=lambda c: c["k"])
        out += ["", f"### {sg['id']}（{sg['start_hms']}–{sg['end_hms']}，{sg['chars']} 字，块大小 {wsum(sg['_rows'])}，{'通话 ' + sg['contact'] if sg['kind'] == 'call' else '环境录音'}）"]
        cum, k0 = [], 0
        for r in sg["_rows"]:
            k0 += len(re.sub(r"\s+", "", r["text"]))
            cum.append((r["t"], k0))

        def chars_before(t):
            return max([c for tt, c in cum if tt < t] or [0])
        for c in inner:
            prev, nxt = rows[c["k"] - 1]["text"].strip()[:36], rows[c["k"]]["text"].strip()[:36]
            out.append(f"- {hms(c['a'])}–{hms(c['b'])} 停 {_dur(c['gap'])}，切在 {hms(c['T'])}，此前累计 {chars_before(c['b'])} 字；前：「{prev}」后：「{nxt}」")
        if not inner:
            out.append("- （没有可切的停顿）")
        seen = set()
        out.append("每 10 分钟的预览：")
        for r in sg["_rows"]:
            w = int(r["t"] // 600)
            if w not in seen:
                seen.add(w)
                out.append(f"- {hms(r['t'])} 「{r['text'].strip()[:50]}」")
    return out


def _dur(sec):
    sec = int(round(sec))
    if sec >= 3600:
        return f"{sec // 3600}小时{sec % 3600 // 60}分" if sec % 3600 >= 60 else f"{sec // 3600}小时"
    return f"{round(sec / 60)}分钟" if sec >= 90 else f"{sec}秒"


# ---------------------------------------------------------------- 模型切完以后核对、修整
def _carve(lo, hi, skip_ranges):
    """[lo, hi) 减去 skip 的时间范围，返回剩下的 [[起, 止], …]（整秒）。"""
    parts, cur = [], lo
    for a, b in sorted(skip_ranges):
        if b <= cur or a >= hi:
            continue
        if a > cur:
            parts.append([cur, min(a, hi)])
        cur = max(cur, b)
        if cur >= hi:
            break
    if cur < hi:
        parts.append([cur, hi])
    return parts


def _skip_intervals(skips):
    out = []
    for s in skips:
        for a, b in s["ranges"]:
            out.append((parse_clock(a), parse_clock(b, True)))
    return out


def fit(ctx, blocks, skips, assign, frozen_ids=(), frozen_until=0.0, log=None):
    """核对和修整模型切出来的块。
    blocks：norm_plan 规整过的块（id、ranges、kind、title、guide、who_hint）；skips：skip 列表；assign：material.assign_sentences（传进来，免得循环引用）。
    frozen_ids：中午沿用的块（范围一字不动，只在 frozen_until 之后的句子上修整）。
    返回 (块列表, 动作说明列表)；块只带 id、ranges、kind、title、guide、who_hint（n、chars、span 由 norm_plan 算）。动作说明是给日志看的。"""
    acts = []
    frozen_ids = set(frozen_ids)
    frozen = [b for b in blocks if b["id"] in frozen_ids]
    live = [b for b in blocks if b["id"] not in frozen_ids]
    if not live:
        return blocks, acts
    own, skip_sets, _ = assign(ctx, blocks, skips)
    skip_idx = set().union(*skip_sets) if skip_sets else set()
    frozen_idx = set().union(*(own[b["id"]] for b in frozen)) if frozen else set()
    rows = [r for r in ctx.sents if r["i"] not in skip_idx and r["i"] not in frozen_idx and r["t"] >= frozen_until]
    if not rows:
        return blocks, acts
    meta = {b["id"]: b for b in live}
    owner = {}
    for b in live:
        for i in own[b["id"]]:
            owner[i] = b["id"]
    seg_kind = {}
    for sg in ctx.segs:
        for r in sg["_rows"]:
            seg_kind[r["i"]] = sg["kind"]
    cands = candidates(ctx, rows)

    # 先切成「同一个块连着的一段」
    pieces = []
    for k, r in enumerate(rows):
        o = owner.get(r["i"])
        if pieces and pieces[-1]["owner"] == o:
            pieces[-1]["i1"] = k
        else:
            pieces.append({"owner": o, "i0": k, "i1": k, "titles": [], "notes": []})
    w_of = [len(re.sub(r"\s+", "", r["text"])) + SENT_W for r in rows]
    pre = [0]
    for w in w_of:
        pre.append(pre[-1] + w)

    def pw(p):
        return pre[p["i1"] + 1] - pre[p["i0"]]

    def label(p):
        return f"{hm(rows[p['i0']]['t'])}–{hm(rows[p['i1']]['e'])}"

    # A. 边界落在事件链里（或没有空隙）：挪到最近的可切点；挪不了就合并
    j = 1
    while j < len(pieces):
        k = pieces[j]["i0"]
        if k in cands:
            j += 1
            continue
        lo = pieces[j - 1]["i0"] + 1
        hi = pieces[j]["i1"]
        ok = [c for kk, c in cands.items() if lo <= kk <= hi]
        if ok:
            best = min(ok, key=lambda c: (abs(pre[c["k"]] - pre[k]), -c["q"]))
            acts.append(f"边界 {hm(rows[k]['t'])} 在事件链里面或没有停顿，挪到 {hms(best['T'])}")
            pieces[j - 1]["i1"], pieces[j]["i0"] = best["k"] - 1, best["k"]
            j += 1
        else:
            acts.append(f"{label(pieces[j - 1])} 和 {label(pieces[j])} 之间没有可切的地方，并成一块")
            _absorb(pieces, j - 1, j, meta, j - 1 if pw(pieces[j - 1]) >= pw(pieces[j]) else j, label(pieces[j]) if pw(pieces[j - 1]) >= pw(pieces[j]) else label(pieces[j - 1]))
    # B. 太小的并进相邻块
    while True:
        small = [(pw(p), n) for n, p in enumerate(pieces) if pw(p) < W_MIN and len(pieces) > 1]
        if not small:
            break
        done = False
        for _, n in sorted(small):
            opts = []
            for m in (n - 1, n + 1):
                if 0 <= m < len(pieces) and pw(pieces[m]) + pw(pieces[n]) <= W_HARD:
                    ka = pieces[max(n, m)]["i0"]
                    opts.append((cands[ka]["gap"] if ka in cands else 1e9, pw(pieces[m]), m))
            if opts:
                _, _, m = min(opts)
                acts.append(f"{label(pieces[n])}（块大小 {pw(pieces[n])}）太小，并进 {label(pieces[m])}")
                lo_n, hi_n = (m, n) if m < n else (n, m)
                _absorb(pieces, lo_n, hi_n, meta, m, label(pieces[n]))
                done = True
                break
        if not done:
            break
    # C. 太大的在最合适的停顿处切开
    n = 0
    while n < len(pieces):
        p = pieces[n]
        if pw(p) <= W_HARD:
            n += 1
            continue
        parts = max(2, math.ceil(pw(p) / W_SOFT))
        cuts = _split_points(p, parts, pre, cands)
        if not cuts:
            acts.append(f"{label(p)} 块大小 {pw(p)} 超过 {W_HARD}，但里面没有可切的停顿，只能整块留着")
            n += 1
            continue
        new, start = [], p["i0"]
        for c in cuts + [p["i1"] + 1]:
            new.append({"owner": p["owner"], "i0": start, "i1": c - 1, "titles": [], "notes": [], "part": len(new) + 1})
            start = c
        for q in new:
            q["parts"] = len(new)
        acts.append(f"{label(p)} 块大小 {pw(p)} 超过 {W_HARD}，在 {'、'.join(hms(cands[c]['T']) for c in cuts)} 切成 {len(new)} 块")
        pieces[n:n + 1] = new
    # D. 出块：id 接着中午沿用的往下编；范围用切点时刻，减去 skip
    sk = _skip_intervals(skips)
    num0 = max([int(re.sub(r"\D", "", b["id"]) or 0) for b in frozen] + [0])
    out = list(frozen)
    for n, p in enumerate(pieces):
        o = meta.get(p["owner"]) or next(iter(meta.values()))
        t0 = rows[p["i0"]]["t"] if n == 0 else cands[p["i0"]]["T"]
        t1 = (math.floor(rows[p["i1"]]["t"]) + 1) if n == len(pieces) - 1 else cands[pieces[n + 1]["i0"]]["T"]
        t0 = math.floor(t0)
        rngs = [[hms(a), hms(b)] for a, b in _carve(t0, t1, sk)]
        if not rngs:
            continue
        call_w = sum(w_of[k] for k in range(p["i0"], p["i1"] + 1) if seg_kind.get(rows[k]["i"]) == "call")
        title, guide = o["title"], o["guide"]
        for t, g, who in p["notes"]:
            guide += f"；并进来的一小段（{t}）：{g}" if g else f"；并进来一小段（{t}）"
        if p.get("parts"):
            title = f"{title}（{p['part']}/{p['parts']}）"
            guide += f"（这一整件事太长，切成 {p['parts']} 块，本块是第 {p['part']} 块" + ("，接着上一块往下" if p["part"] > 1 else "") + "）"
        who = o["who_hint"]
        for t, g, w2 in p["notes"]:
            if w2 and w2 not in who:
                who = f"{who}；{w2}" if who else w2
        out.append({"id": "", "ranges": rngs, "kind": "call" if call_w * 2 >= pw(p) and call_w else "ambient", "title": title, "guide": guide, "who_hint": who})
    # 编号：沿用的块不动，新块接着编（按时间）
    num = num0
    live_out = [b for b in out if b["id"] == ""]
    live_out.sort(key=lambda b: parse_clock(b["ranges"][0][0]))
    for b in live_out:
        num += 1
        b["id"] = f"B{num:02d}"
    return out, acts


def _absorb(pieces, lo, hi, meta, keep, when):
    """pieces[lo]、pieces[hi]（相邻）合成一块，以 pieces[keep] 的标题和导读为主。
    被并进来的那块（when = 它的时间范围）的导读和「可能是谁」记在 notes 里，出块时拼进导读。同一个块的两段（owner 相同）合在一起不用记。"""
    a, b = pieces[lo], pieces[hi]
    main, other = (a, b) if keep == lo else (b, a)
    notes = list(main["notes"]) + list(other["notes"])
    if other["owner"] != main["owner"]:
        om = meta.get(other["owner"]) or {}
        notes.append((when, om.get("guide", ""), om.get("who_hint", "")))
    pieces[lo:hi + 1] = [{"owner": main["owner"], "i0": a["i0"], "i1": b["i1"], "titles": [], "notes": notes}]


def _split_points(p, parts, pre, cands):
    """把块 p（i0..i1）切成 parts 块：在每个理想位置前后一个窗口里挑质量最高的可切点；窗口里没有就取最近的。返回切点位置（k）列表，切不出来返回 []。"""
    inner = {k: c for k, c in cands.items() if p["i0"] < k <= p["i1"]}
    if not inner:
        return []
    total = pre[p["i1"] + 1] - pre[p["i0"]]
    ideal = total / parts
    cuts = []
    for n in range(1, parts):
        target = pre[p["i0"]] + ideal * n
        lo_k = cuts[-1] + 1 if cuts else p["i0"] + 1
        pool = [c for k, c in inner.items() if k >= lo_k]
        if not pool:
            break
        near = [c for c in pool if abs(pre[c["k"]] - target) <= ideal * SPLIT_WINDOW]
        best = max(near, key=lambda c: (c["q"], -abs(pre[c["k"]] - target))) if near else min(pool, key=lambda c: abs(pre[c["k"]] - target))
        cuts.append(best["k"])
    return sorted(set(cuts))


# ---------------------------------------------------------------- 夜里沿用中午的块
def soft_lines(text):
    """块材料 → 「句子、电脑线消息、画面」三类行（去掉说话人声纹等括号标签和时间无关的背景行）：这三类没变，笔记就还成立。
    手机使用、位置、通话记录、走路、无语音、段边界这些背景行不比：它们会随数据补全小改（锁屏变成前台通话、地名重新解析）。"""
    out = []
    for ln in text.split("\n")[1:]:
        m = re.match(r"^(\d\d:\d\d:\d\d) (?:〔[^〕]*〕)?(?:\[[^\]]*\] )?(.*)$", ln)
        if m:
            out.append("S " + m.group(1) + " " + m.group(2).strip())
        elif ln.startswith("── ") and ("电脑：本人发给" in ln or " 画面（" in ln):
            out.append(re.sub(r"\s+", " ", ln))
    return out


def soft_hash(text):
    import hashlib
    h = hashlib.sha256()
    for ln in soft_lines(text):
        h.update(ln.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()[:16]


def open_tail(ctx, noon_blocks, cutoff_sec):
    """中午的块里，结尾落在一件还没做完的事中间的（夜里看，那件事在中午的最后一个块结束之后还在继续）：返回要「解冻」的块 id 列表（从最后一块往前，连着的）。
    判断：块的最后一个范围结束时刻 E 落在某个起作用的事件链里面（s < E < e），或某个语音段里面（段里有句子在 E 之前，也有在 E 之后）。"""
    zs = [z for z in zones(ctx) if z["on"]]
    bad = []
    for b in sorted(noon_blocks, key=lambda b: max(parse_clock(r[1], True) for r in b["ranges"]), reverse=True):
        E = max(parse_clock(r[1], True) for r in b["ranges"])
        crossing = any(z["s"] < E < z["e"] and z["kind"] != "conv" for z in zs)
        if not crossing:
            for sg in ctx.segs:
                ts = [r["t"] for r in sg["_rows"]]
                if ts and min(ts) < E <= max(ts) and sg["kind"] == "ambient":
                    crossing = True
                    break
        if crossing:
            bad.append(b["id"])
        else:
            break
    return bad
