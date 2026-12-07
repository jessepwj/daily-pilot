"""recent：整理一天时，给综合判断（edit 一步）看的「前几天发生了什么、定了什么、还有什么要留意」。

演变：
- 2026-10-16 第一版只带结论（本人：「今天的整理要和前面的一些信息做联合推理，但是只参考一些结论结果，细节可能就没那么重要了。」）：
  每天的一句话、main 级的事（标题、时间、和谁、result 一句）、放出来的决定。上限 3000 字。
- 2026-10-17 带得更多（本人 10-16 16:58：「光是结论会不会少了？会不会可以稍微多一点点？比如待办事项、注意事项、发生了什么？这种其实并不消耗 token，
  只要不把原始的内容发一起看的话应该还好吧。」）：在结论之外多带「发生了什么」（事的 summary、次要的事）、待办、注意事项（当时问本人的问题、杂项备注）。
  仍然只带摘要，不带原文：不要 steps、quote、src、ids、people、固定的事（routine）、账本字段。上限放宽到 12000 字。

  recent_text(day)  → 一段文字（没有可用的前几天就是空串，edit 材料里就不加这一节）

每天（近的在前）一段，每行一条，行首的词说明这是什么：
  【MM-DD（周X）】一句话
  - 标题（时间，在哪，和谁）：result。summary          main 的事（概述接在后面）
  - （次要）标题（时间，在哪，和谁）：result。summary        minor 的事
  - 决定[定了|未确认]：text（和谁）                        放出来的决定
  - 待办[kind·status]：谁：text（时间；当时放出 / 没放出，原因）   待办（见下面「不重复」）
  - 当天问了本人：q（答案会改变：why）                     注意事项之一：当时的问题（本人答过的在「本人补充过的事实」里）
  - 备注：misc                                             注意事项之二：杂项里的零碎

不重复（先查过 edit 材料里已经有什么）：
- 待办账本里的事已经由 edit 的「挂着的事」（open、waiting）、「最近本人说办了、不用办了的」（3 天内关掉的）、「已经安排好的」（AI 代办、提醒日没到）三节
  带着最新状态喂过了，前几天 05b 里的待办快照是当天的状态、可能已经过时。所以前几天的待办只带账本里没有的（ledger_id 对不上、文字也和任何账本条目不像，相似度 < SIM_LEDGER）：
  折叠了没进账本的（已办、由该会话找本人、对方在做、固定的事……）和账本建立之前的日子。账本里有的待办，这里不再列。
- 决定、事的经过不在账本里，照常带。

规矩：
- 只看 day 之前最多 7 天；那天没有 05b_综合.json 的跳过（没跑、失败、退回旧格式都没有）；夹在有结果的日子中间的空档在末尾写一行，免得把「没整理」当成「没发生事」。
- 近的天带得多、远的天带得少（TIERS，按距今第几天）：最近两天全带（档 0）；第 3–5 天档 1 = main 的事（带概述）、放出的决定、账本里没有的放出的待办，
  不带次要的事、折叠的待办、当天的问题、备注；第 6、7 天档 2 = 第一版的结论（main 的 result、放出的决定）。
  次要的事里零散（T0，「不属于哪件事的零碎条目」）一律不带。
- 总长 ≤ LIMIT 字：超了先让最早的天再降一档，再不够才整天整天地砍最早的；只剩最近一天还超，就从它的末尾一行一行地砍，不在半句里截断。
- 05b 是中午那版（有 cutoff）的，那天标题后面注明「只到 13:00」。
"""
import datetime as dt
import os

from skel import ledger as L
from skel import photos as PH
from tl import core

DAYS = 7
LIMIT = 12000
SIM_LEDGER = 0.5            # 前几天的待办和账本条目文字这么像（或 ledger_id 对得上），就当账本已经有了
LEVELS = 3
TIERS = [0, 0, 1, 1, 1, 2, 2]   # 按距今第几天（0 = 昨天）带多少：0 全带，1 只带事、决定和放出的待办，2 只带结论；超出的天按 2
WEEK = "一二三四五六日"
GAP_RESERVE = 90            # 给「没有整理结果的日子」那一行留的字数


def root():
    """<时间线>/理解；环境变量 SKEL_UNDERSTAND_ROOT 只给测试用（和 material、photos 同一个）。"""
    return PH.UNDERSTAND_ROOT


def _tidy(s):
    return " ".join(str(s or "").split())


def _who(s):
    """「老陈；小吴」「老陈;小吴」统一成「老陈、小吴」。"""
    return _tidy(s).replace("；", "、").replace(";", "、")


def ledger_index(ledger):
    """账本 → [(编号, 文字)]。读不出来（None、坏了）就是空：什么都不当作「账本已有」，前几天的待办照带。"""
    items = (ledger or {}).get("items") if isinstance(ledger, dict) else None
    return [(_tidy(x.get("id")), _tidy(x.get("text"))) for x in items or [] if isinstance(x, dict) and _tidy(x.get("text"))]


def in_ledger(todo, idx):
    """这条 05b 待办账本里是不是已经有了（edit 的三节账本材料里已经带着最新状态）：ledger_id 对得上，或文字和某条账本条目像。"""
    lid = _tidy(todo.get("ledger_id"))
    if lid and any(lid == i for i, _ in idx):
        return True
    t = _tidy(todo.get("text"))
    return bool(t) and any(L.sim(t, tx) >= SIM_LEDGER for _, tx in idx)


def _sentence(res, summ):
    """result 和 summary 合成一段完整的话：summary 已经包含 result（或反过来）就只留长的那个，不重复。"""
    res, summ = _tidy(res), _tidy(summ)
    if not summ or summ in res:
        return res
    if not res or res in summ:
        return summ
    return res.rstrip("。") + "。" + summ


def _thread_line(t, summary):
    bits = [x for x in (_tidy(t.get("time")), ("在" + _tidy(t["place"])) if _tidy(t.get("place")) and summary else "",
                        ("和" + _who(t["who"])) if _who(t.get("who")) else "") if x]
    body = _sentence(t.get("result"), t.get("summary")) if summary else _tidy(t.get("result"))
    return f"{_tidy(t['title'])}" + (f"（{'，'.join(bits)}）" if bits else "") + (f"：{body}" if body else "")


def _todo_line(x):
    bits = []
    if _tidy(x.get("when")):
        bits.append("时间 " + _tidy(x["when"]))
    if x.get("show"):
        bits.append("当时放到本人面前")
    else:
        bits.append("当时折叠、没放到本人面前" + (f"，原因：{_tidy(x.get('fold_reason'))}" if _tidy(x.get("fold_reason")) else ""))
    text, who = _tidy(x["text"]), _who(x.get("who")) or "本人"
    who_part = "" if (who != "本人" and who in text) else f"{who}："      # 文字里已经写了对方的名字就不再重复
    return f"待办[{_tidy(x.get('kind')) or '待办'}·{_tidy(x.get('status')) or '未办'}]：{who_part}{text}（{'；'.join(bits)}）"


def day_lines(day, ed, level=0, idx=None):
    """某一天的内容，一行一条（第一行是这天的标题行）。ed = 那天的 05b_综合.json。
    level：0 全带；1 去掉次要的事、折叠的待办、当天的问题、备注；2 只带第一版的结论（main 事的 result、放出的决定）。idx = ledger_index：给了就不带账本里已有的待办。"""
    meta = ed.get("_meta") or {}
    d = dt.date.fromisoformat(day)
    note = f"（只到 {meta['cutoff']}）" if meta.get("cutoff") else ""
    lines = [f"【{day[5:]}（周{WEEK[d.weekday()]}）{note}】{_tidy(ed.get('headline'))}"]
    full = level < 2
    for t in ed.get("threads") or []:
        if not isinstance(t, dict) or not _tidy(t.get("title")) or t.get("id") == "T0":      # T0 = 零散：不属于哪件事的零碎条目，没有内容
            continue
        if t.get("level") == "main":
            lines.append("- " + _thread_line(t, full))
        elif t.get("level") == "minor" and level == 0:
            lines.append("- （次要）" + _thread_line(t, True))
    for x in ed.get("decisions") or []:
        if isinstance(x, dict) and x.get("show") and _tidy(x.get("text")):
            who = f"（和{_who(x['with'])}）" if _who(x.get("with")) else ""
            lines.append(f"- 决定[{_tidy(x.get('status')) or '定了'}]：{_tidy(x['text'])}{who}")
    if full:
        for x in ed.get("todos") or []:
            if not isinstance(x, dict) or not _tidy(x.get("text")) or (level > 0 and not x.get("show")):
                continue
            if idx is not None and in_ledger(x, idx):
                continue
            lines.append("- " + _todo_line(x))
    if level == 0:
        for q in ed.get("questions") or []:
            if isinstance(q, dict) and _tidy(q.get("q")):
                why = f"（答案会改变：{_tidy(q['why'])}）" if _tidy(q.get("why")) else ""
                lines.append(f"- 当天问了本人：{_tidy(q['q'])}{why}")
        for m in ed.get("misc") or []:
            if _tidy(m):
                lines.append(f"- 备注：{_tidy(m)}")
    return lines


def _size(blocks):
    return sum(len(ln) + 1 for b in blocks for ln in b)


def _gaps(days_found, window):
    """窗口里夹在有结果的日子中间、没有 05b 的日子（最早和最晚有结果的那两天之间）。"""
    if len(days_found) < 2:
        return []
    lo, hi = min(days_found), max(days_found)
    return [d for d in window if lo < d < hi and d not in days_found]


def _gap_line(gaps):
    if not gaps:
        return ""
    return "（" + "、".join(g[5:] for g in sorted(gaps, reverse=True)) + " 没有整理结果，不是没发生事）"


def recent_text(day, base=None, days=DAYS, limit=LIMIT, ledger=None):
    """day 之前最多 days 天的内容，近的天在前、远的在后。base = 「理解」目录，默认正式的；ledger = 待办账本（dict），不给就读正式的，读不出来就不去重。"""
    base = base or root()
    if ledger is None:
        try:
            ledger = L.load()
        except Exception:  # noqa: BLE001  账本读不出来不影响：前几天的待办照带
            ledger = None
    idx = ledger_index(ledger) if ledger is not None else None
    d0 = dt.date.fromisoformat(day)
    window = [(d0 - dt.timedelta(days=k)).isoformat() for k in range(1, days + 1)]
    found = []                                         # [(日期, 05b)]，近的天在前
    for dd in window:
        ed = core.load_json(os.path.join(base, dd, "05b_综合.json"))
        if isinstance(ed, dict) and (ed.get("headline") or ed.get("threads")):
            found.append((dd, ed))
    if not found:
        return ""
    gaps = _gaps({d for d, _ in found}, window)
    budget = limit - (GAP_RESERVE if gaps else 0)
    lv = [TIERS[min(max((d0 - dt.date.fromisoformat(d)).days - 1, 0), len(TIERS) - 1)] for d, _ in found]     # 按距今第几天定档

    def render():
        return [day_lines(d, ed, lv[i], idx) for i, (d, ed) in enumerate(found)]

    blocks = render()
    for i in reversed(range(len(found))):              # 超了：先让最早的天再降一档、再降一档，然后才轮到更近的天
        for lvl in range(lv[i] + 1, LEVELS):
            if _size(blocks) <= budget:
                break
            lv[i] = lvl
            blocks = render()
    while len(blocks) > 1 and _size(blocks) > budget:
        blocks.pop()                                   # 全降到最低还不够：砍最早的整天
    if blocks and _size(blocks) > budget:
        while len(blocks[0]) > 1 and _size(blocks) > budget:
            blocks[0].pop()                            # 只剩最近一天还超：从末尾一行一行砍（整行，不截断）
    kept = {found[i][0] for i in range(len(blocks))}
    out = [ln for b in blocks for ln in b]
    gl = _gap_line(_gaps(kept, window))
    return "\n".join(out + ([gl] if gl else []))
