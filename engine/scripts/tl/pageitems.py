"""pageitems：本人交网页反馈那一刻，那天页面上放着的决定、待办、问题，按页面上的顺序编号。

为什么要：本人在网页反馈框里是看着页面、按顺序一条条说的（「第一个登录链接已经做了，第二个已经拒绝他了……」，10-15 20:24 那条就是这样），
学反馈的那一步不知道页面上的顺序就对不上；凌晨整理会重出页面、顺序会变，所以要在交反馈时存下来（tl/serve.py 写进 answers.jsonl 的 page_items）。
旧记录没有快照的，learn 退回读当前页面（页面还没被重出时一样准）。

返回 [{"n": 1, "kind": "待办|决定|问题", "text": "…", "thread": "所属那件事（新格式才有）", "folded": True/False, "ledger_id": "对上的账本条目（待办才有，annotate 加）"}]，按页面从上到下的顺序。
新格式（有 threads 的竖向时间图）：按 anchor 排（零散 T0 最后），每件事里先放出的决定、待办、问题，再折叠的决定、待办，和 tl/view.py 的 buildVT 一致。
AI 代办开着（payload 的 agent 是数组，2026-10-20）：研判说 owner=AI、对方 的放出的待办不在各件事下面，网页把它们单列到后面两块——先是「AI 替你办」（agent 的每一行），再是「在等别人」
（放出的、owner=对方 的待办，按 shown.todos 的顺序），所以这里也照这个顺序放在最后（tl/view.py 的 aiHtml、waitHtml）；没有 agent 键的页面一字不变。
旧格式（「决定和待办」两张卡）：待办、决定、问题各自一串（本人说「第几个」多半指待办那张卡）。
总览页（index.html，2026-10-16 起也能交反馈）：页面里嵌的 payload 是 {"data": {"page": "index", "items": [{day, who, text, when, kind}]}}，
条目就是「近几天的待办和提醒」那一块从上到下的待办，每条带所属日期（day）；items_from 照 payload 的顺序编号，thread 写「MM-DD 那天的待办」，day 记所属日期。
annotate(items, ledger, day)：给待办配账本条目（ledger_id），learn 靠它把「第几个办了」直接对到账本编号，网页状态标记（tl/status.py）也靠它。
"""
import json
import os
import re

from tl import core

MAX_TEXT = 90


def html_path(page):
    """page：'2026-10-15' 或 'index'。"""
    return os.path.join(core.TL_ROOT, "html", f"{page}.html")


def payload(page):
    """页面里嵌的数据（view.py 写的 <script type="application/json" id="payload">）。读不到返回 None。"""
    if page != "index" and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(page)):
        return None
    try:
        s = open(html_path(page), encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', s, re.S)
    if not m:
        return None
    try:
        return (json.loads(m.group(1)) or {}).get("data") or None
    except ValueError:
        return None


def _cut(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + "…"


def _key(t):
    m = re.search(r"(\d{1,2}):(\d{2})", str(t.get("anchor") or "")) or re.search(r"(\d{1,2}):(\d{2})", str(t.get("time") or ""))
    return (1 if t.get("id") == "T0" else 0, int(m.group(1)) * 60 + int(m.group(2)) if m else 10 ** 9)


def _who(x):
    w = str(x.get("who") or "").strip()
    return f"{w}：" if w and w != "本人" else ""


def index_items_from(data):
    """总览页的条目：「近几天的待办和提醒」那一块从上到下的待办，带所属日期。"""
    out = []
    for x in data.get("items") or []:
        if isinstance(x, dict) and str(x.get("text") or "").strip():
            d = str(x.get("day") or "")
            it = {"n": len(out) + 1, "kind": x.get("kind") or "待办", "text": _cut(_who(x) + str(x["text"])), "thread": f"{d[5:]} 那天的待办" if d else "", "folded": False, "day": d}
            if x.get("ledger_id"):
                it["ledger_id"] = str(x["ledger_id"])
            out.append(it)
    return out


def items_from(data):
    if not isinstance(data, dict):
        return []
    if data.get("page") == "index":
        return index_items_from(data)
    out = []

    def add(kind, text, thread="", folded=False, lid=""):
        if str(text or "").strip():
            out.append({"n": len(out) + 1, "kind": kind, "text": _cut(text), "thread": thread, "folded": folded})
            if lid:
                out[-1]["ledger_id"] = str(lid)

    arr = lambda v: [x for x in (v if isinstance(v, list) else []) if isinstance(x, dict)]
    threads = [t for t in arr(data.get("threads")) if t.get("title")]
    if threads:
        sh, fd = data.get("shown") or {}, data.get("folded") or {}
        agent_on = isinstance(data.get("agent"), list)
        owner = lambda x: ((x.get("judge") or {}).get("owner") if agent_on and isinstance(x.get("judge"), dict) else "") or ""
        for t in sorted(threads, key=_key):
            mine = lambda lst: [x for x in arr(lst) if x.get("thread") == t.get("id")]
            title = "零散" if t.get("id") == "T0" else t["title"]
            for d in mine(sh.get("decisions")):
                add("决定", d.get("text"), title)
            for x in mine(sh.get("todos")):
                if owner(x) in ("AI", "对方"):
                    continue          # 单列在最后（AI 替你办、在等别人）
                add("待办", _who(x) + str(x.get("text") or ""), title, lid=x.get("ledger_id"))
            for q in mine(sh.get("questions")):
                add("问题", q.get("q"), title)
            for d in mine(fd.get("decisions")):
                add("决定", d.get("text"), title, True)
            for x in mine(fd.get("todos")):
                add("待办", _who(x) + str(x.get("text") or ""), title, True, x.get("ledger_id"))
        if agent_on:
            for r in arr(data.get("agent")):
                if str(r.get("text") or "").strip() and isinstance(r.get("action"), dict):
                    add("待办", _who(r) + str(r["text"]), "AI 替你办", lid=r.get("ledger_id"))
            for x in arr(sh.get("todos")):
                if owner(x) == "对方":
                    add("待办", _who(x) + str(x.get("text") or ""), "在等别人", lid=x.get("ledger_id"))
        return out
    for x in arr(data.get("todos")):
        add("待办", _who(x) + str(x.get("text") or ""), lid=x.get("ledger_id"))
    for d in arr(data.get("decisions")):
        add("决定", d.get("text"))
    for q in (data.get("questions") or []):
        add("问题", q.get("q") if isinstance(q, dict) else q)
    return out


def page_items(page):
    """page：日期或 'index'。"""
    return items_from(payload(page))


# ---------------------------------------------------------------- 待办对账本
SIM_PAGE = 0.6             # 页面上的待办和账本条目文字这么像，就当同一件事（和 ledger.SIM_WEB 一样）
SIM_PAGE_SCHED = 0.45      # 已经安排好的（AI 代办、定了提醒日）放宽一点：edit 常把它们改写成「X 先梳理……下周再沟通」


def annotate(items, ledger, day=""):
    """给待办条目配账本条目，写进 item["ledger_id"]（原地改，返回 items）。
    条目自己带的 ledger_id（events 文件里 edit 给的）只要账本里有就用；其余按文字相似度一对一配：先 ≥0.6 的，再给「已安排」的（owner=AI 或有 remind_on）放宽到 ≥0.45。
    只配这天（总览页的条目用各自所属的日期）或之前开始的账本条目：10-16 学反馈新加的事，不会配给 10-15 页面上更早的条目。"""
    from skel import ledger as L
    led = [x for x in (ledger or {}).get("items") or [] if isinstance(x, dict) and x.get("id")]
    ids = {x["id"] for x in led}
    used = {it["ledger_id"] for it in items if it.get("ledger_id") in ids}
    for it in items:
        if it.get("ledger_id") and it["ledger_id"] not in ids:
            it.pop("ledger_id")
    cand = []
    for k, it in enumerate(items):
        if it.get("kind") != "待办" or it.get("ledger_id"):
            continue
        d = it.get("day") or day
        for x in led:
            if d and str(x.get("since") or "") > d:
                continue
            sc = L.sim(it["text"], x.get("text", ""))
            sched = x.get("owner") == "AI" or bool(x.get("remind_on"))
            if sc >= SIM_PAGE or (sched and sc >= SIM_PAGE_SCHED):
                cand.append((sc, k, x["id"]))
    for sc, k, lid in sorted(cand, reverse=True):
        if lid in used or items[k].get("ledger_id"):
            continue
        items[k]["ledger_id"] = lid
        used.add(lid)
    return items


def _lid(x):
    return f"［账本 {x['ledger_id']}］" if x.get("ledger_id") else ""


def prompt_lines(items):
    """给 learn 看的编号清单。旧格式各类分开编号（页面上是分开的卡片），新格式整页一串；配上账本条目的待办末尾带「［账本 编号］」。"""
    if not items:
        return []
    if any(x.get("thread") for x in items):
        out, cur = [], None
        for x in items:
            if x["thread"] != cur:
                cur = x["thread"]
                out.append(f"【{cur}】")
            out.append(f"  {x['n']}. {x['kind']}{'（折叠）' if x.get('folded') else ''}：{x['text']}{_lid(x)}")
        return out
    out = []
    for kind in ("待办", "决定", "问题"):
        sub = [x for x in items if x["kind"] == kind]
        if sub:
            out.append(f"{kind}（页面上这一栏从上到下）：")
            out += [f"  {k}. {x['text']}{_lid(x)}" for k, x in enumerate(sub, 1)]
    return out
