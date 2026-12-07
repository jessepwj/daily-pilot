"""narrate：没有骨架叙述时的兜底叙述，以及给理解骨架看的事件流（stream）。
2026-10-15 起 MiniMax 不再写叙述、不再给通知分类（本人定：MiniMax 只做转文字，理解全部交给骨架的 claude -p）：
  一天的叙述 = 骨架的成稿（tl/skel_narr.py，build 里 narrate="skel"，或沿用已有的骨架叙述）；
  这天没有骨架叙述时：沿用上一次的老叙述（MiniMax 时期写下的老日子，只沿用不再新写），再没有就用规则兜底（不写概述）。
  通知分类见 notify.py，纯规则。这里不调任何模型。"""
from . import coverage
from .core import hhmm


# ---------------------------------------------------------------- 叙述
def stream(events, gaps=None, limit=420):
    """给 LLM 看的事件流：重要度 ≥1 的，按小时分段；每条带 id。有数据缺口的小时标出缺哪些来源。"""
    gaps = gaps or {}
    lines, cur_h = [], None
    hours = sorted({e["s"] // 3600 for e in events if e["imp"] >= 1 and e["kind"] != "screen"} |
                   {h for h in range(24) if coverage.hour_gap_note(gaps, h)})
    by_h = {}
    for e in events:
        if e["imp"] >= 1 and e["kind"] != "screen":
            by_h.setdefault(e["s"] // 3600, []).append(e)
    for h in hours:
        miss = coverage.hour_gap_note(gaps, h)
        lines.append(f"== {h:02d} 点 ==" + (f"（这小时没有数据的来源：{'、'.join(miss)}）" if miss else ""))
        for e in by_h.get(h, []):
            span = hhmm(e["s"]) if e["s"] == e["e"] else f"{hhmm(e['s'])}–{hhmm(e['e'])}"
            det = (e.get("detail") or "").replace("\n", " / ")[:110]
            flag = "〔不确定〕" if e.get("meta", {}).get("unsure") else ""
            lines.append(f"[{e['id']}] {span} {e['lane']}｜{flag}{e['title']}" + (f"｜{det}" if det and det != e["title"] else ""))
        if len(lines) >= limit:
            lines.append("（后面的事件省略）")
            break
    return "\n".join(lines)


def narrate(day, events, links, summary, gaps=None, prev=None):
    """没有骨架叙述时的叙述。沿用上一次的 AI 叙述（MiniMax 时期写下的老日子；编号是按时刻定的，还有效），没有就用规则兜底。不调模型。"""
    ids = {e["id"] for e in events}
    out = None
    if prev and prev.get("narrated_by") == "AI":
        out = {"story": prev.get("story", ""), "core": prev.get("core", []), "hours": prev.get("hours", {}), "links": [l for l in prev.get("links", []) if l.get("by") == "AI"],
               "decisions": prev.get("decisions", []), "todos": prev.get("todos", []),
               "narrated_at": prev.get("narrated_at") or prev.get("generated")}
    if out:
        core_ev = []
        for c in out.get("core", []):
            c["ids"] = [i for i in c.get("ids", []) if i in ids]
            if not c["ids"]:
                continue
            c["imp"] = int(c.get("imp", 2)) if str(c.get("imp", "")).isdigit() else 2
            core_ev.append(c)
        lk = [dict(l, by="AI") for l in out.get("links", []) if l.get("a") in ids and l.get("b") in ids]
        res = {"story": str(out.get("story", "")), "core": core_ev, "hours": {k: str(v) for k, v in (out.get("hours") or {}).items()},
               "decisions": _clean_items(out.get("decisions"), ids, ("text", "time", "with")),
               "todos": _clean_items(out.get("todos"), ids, ("text", "who", "when", "kind", "src"))[:14],
               "links": lk, "by": "AI", "narrated_at": out.get("narrated_at")}
    else:
        res = fallback(events, summary)
    # 位置、手机、录音都缺数据的小时：不管叙述怎么写，都标「还没有数据」
    nodata = [f"{h:02d}" for h in range(24) if len(coverage.hour_gap_note(gaps or {}, h)) >= 3 and "对话" not in [e["lane"] for e in events if e["s"] // 3600 == h]]
    for hh in nodata:
        res["hours"][hh] = "还没有数据"
    res["hours_nodata"] = nodata
    return res


def _clean_items(items, ids, keys):
    """沿用的老叙述里的 decisions/todos：只留字符串字段、有正文的，ids 只留真实存在的事件编号。"""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not str(it.get("text", "")).strip():
            continue
        d = {k: str(it.get(k, "") or "").strip() for k in keys}
        if d.get("when") in ("未定", "无", "没有", "不确定"):
            d["when"] = ""
        d["ids"] = [i for i in (it.get("ids") or []) if i in ids][:6]
        out.append(d)
    return out


def fallback(events, summary):
    """规则版：对话、长停留、通话、走路当核心事件；每小时一句靠位置和用得最多的应用。"""
    core_ev = []
    for e in events:
        if e["kind"] == "talk" and not e.get("meta", {}).get("unsure"):
            core_ev.append({"title": e["title"].split("：")[0][:12], "time": f"{hhmm(e['s'])}–{hhmm(e['e'])}", "summary": e["title"],
                            "ids": [e["id"]], "imp": 3})
        elif e["kind"] == "call" and e["imp"] >= 2:
            core_ev.append({"title": "通话", "time": f"{hhmm(e['s'])}–{hhmm(e['e'])}", "summary": e["title"], "ids": [e["id"]], "imp": 2})
        elif e["kind"] == "move" and e["e"] - e["s"] >= 900:
            core_ev.append({"title": "出行", "time": f"{hhmm(e['s'])}–{hhmm(e['e'])}", "summary": e["detail"], "ids": [e["id"]], "imp": 2})
    hours = {}
    for h in range(24):
        lo, hi = h * 3600, h * 3600 + 3600
        inh = [e for e in events if e["e"] > lo and e["s"] < hi]
        if not inh:
            continue
        bits = []
        stay = max((e for e in inh if e["kind"] == "stay"), key=lambda e: min(e["e"], hi) - max(e["s"], lo), default=None)
        if stay:
            bits.append(f"在{stay['title']}")
        mv = [e for e in inh if e["kind"] == "move"]
        if mv:
            bits.append(mv[0]["title"])
        tm = {}
        for e in inh:
            if e["kind"] == "app":
                tm[e["title"]] = tm.get(e["title"], 0) + min(e["e"], hi) - max(e["s"], lo)
        if tm:
            top = max(tm, key=tm.get)
            bits.append(f"用手机 {sum(tm.values()) // 60} 分钟（{top}最多）")
        tk = [e for e in inh if e["kind"] == "talk"]
        if tk:
            bits.append("对话：" + "；".join(e["title"].split("：")[0] for e in tk[:2]))
        hours[f"{h:02d}"] = "，".join(bits) or "有记录但没有明显活动"
    decisions = [{"text": d, "time": "", "with": "", "ids": []} for d in summary.get("rep_decisions", [])]
    todos = [{"text": t["text"], "who": t.get("who", ""), "when": t.get("when", ""), "kind": "待办", "src": t.get("src", ""), "ids": []}
             for t in summary.get("rep_todos", []) if isinstance(t, dict) and t.get("text")]
    seen = " ".join(t["text"] for t in todos)
    for e in events:        # 对话里记下的待办（日报没单列时也能带上）
        td = (e.get("meta") or {}).get("todo", "") if e["kind"] == "talk" else ""
        if td and td.strip("：: 无不确定没有。") and not e.get("meta", {}).get("unsure") and td[:12] not in seen:
            todos.append({"text": td[:120], "who": "", "when": "", "kind": "待办", "src": f"{hhmm(e['s'])} {e['title']}", "ids": [e["id"]]})
    for t in summary.get("notify_todos", []):
        todos.append({"text": t["text"], "who": "本人", "when": "", "kind": "提醒", "src": f"{t['time']} {t['app']}通知", "ids": []})
    return {"story": "", "core": core_ev[:8], "hours": hours, "links": [], "decisions": decisions, "todos": todos[:14], "by": "规则"}
