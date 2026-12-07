#!/usr/bin/env python3
"""close_review：待办自动关账（2026-12-06 加；开关 skel/features.json 的 close_review，缺省关；要和 judge、edit 一起开）。

为什么：研判、事项归并、夜里核对判出「已了结 / 该关 / 办完了」，却被两条保守规矩压回「继续挂」——条目文字里有钱、承诺、账号一类字（judge.OWNER_RE）把握不到高，
或证据来自会话记录把握不到高——然后没有任何一步请本人确认：11-15 以来 67 条，到 12-06 还挂着 17 条，11 条是本人自己去网页一条条点掉的（调查报告 .scratch/todo-lifecycle/REPORT.md 第二、四节）。
这个模块把「被压住的关账」变成一个有出口的状态，不再只是挂着：

  待确认关账   账本条目多一个 close_proposal 字段（状态仍是 open / waiting，别的步骤照旧看得见它）：{since 首次提出的整理日、source judge|matter|dream|quick、basis 依据一句话、
               kind plain|money|promise|account|review、verdict done|dropped、nights 出现在「整天」整理（night 那一轮）里的日期、hist_n 提出时 history 有几笔}。
               推送（飞书、知识库日页、网页）多一节「我看已经办完了」，一行一条写依据；这些条目不再放在「要你做的」「AI 替你办」「在等别人」里重复列。
  普通事       连续两个 night 整理（相隔一天）都在这一节、本人没说「还没」、期间研判也没改口判成还没办完 → 自动关，条目历史写「自动关了（两轮没说还没）：依据」。
  钱、承诺、账号  永远不自动关（kind 不是 plain；判法就是 ledger_dream.sensitive_kind：judge.OWNER_RE / MONEY_RE、研判标了你来定、交给 AI 起草准备发消息的），只等本人回「都对」或「N 还没」。
               挂了 STALE_DAYS 天没人回的撤回、回到普通待办（并记一笔「还没」，免得马上又被提出来）。
  有直接证据的  照旧当场关（研判去留、edit、事项归并走账本原来的路），关了在推送里写「自动关了：某某（依据）」，网页上点「撤销」能改回来：
               关账时在网页标签记录（tags.jsonl）里记一行 auto=True 的标签（prev_status 是关之前的状态），撤销走 tl/serve.py 原来的撤销，不另造一套。
  本人回复     飞书回复推送那条消息「都对」「全对」「N 还没」「N,M 还没」（也认「其余都对」，两种可以连着说），learn.py 在学反馈之前用 parse_reply 确定性解析（不调模型），
               解析不了的仍走原来的流程。序号对应哪一次推送的哪一节：推送成功后写 理解/<日>/07_close_proposals_<mode>.json（{items:[{n, ledger_id, …}]}），同样的清单也存进
               pushes.json 的 by_msg[消息编号].close_items，daily_publish.collect_answers 收回复时带在回复记录上（和 advice_items 一样）；会话里手写的 manual-* 记录和网页反馈没有消息编号，
               按它的 day 找那天最后一次推送的清单。那次推送还问了问题时「都对」可能是在回答问题，不当关账确认（「N 还没」不受影响，那是更保守的方向）。
  网页         点标签（已办 / 不用做了 / 还在等 / 写一句）就是本人表态，下一轮撤回待确认；自动关了的条目点「撤销」。

流程（publish.py 里）：understand 的 judge.attach / matter_apply / matter_link 把信号写进 05b 顶层的 close_signals（{ledger_id, action propose|close|refute, source, basis}）；
publish 在重建网页、渲染推送之前调 plan_round（读信号和账本、算出这一节的清单、哪些自动关、哪些撤回，写 edit["close_review"]，并把清单里的条目从别的列表收起来），
再算账本时调 land（plan_update 之后：把决定落进账本、列出这一轮当场关掉的）。夜里核对 ledger_dream 判了办完却不够关的，直接在账本条目上记 close_proposal（它在 publish 之后跑，下一次发布才列出来）。
开关关着：什么都不做，推送、网页、账本和没有这个模块时逐字一样。

  python3 skel/close_review.py reply "2 还没，其余都对" --n 3   # 只试解析（不碰账本）
"""
import copy
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import ledger as L  # noqa: E402

FIELD = "close_proposal"
MODE = "close_review"                      # 这一步写进账本 history 的 mode（不在 judge.web_tagged_ids、ledger_dream.USER_MODES、matter_completion_current 认的「本人动过」里）
NIGHTS_TO_CLOSE = 2                        # 普通事连续这么多个 night 整理都在这一节才自动关
DECLINE_DAYS = 7                           # 本人回「还没」之后这么多天内，同一条不再被提出来
STALE_DAYS = 14                            # 钱、承诺、账号类挂在这一节这么多天没人回，撤回、回到普通待办
USER_MODES = ("web", "learn", "manual")    # history 里本人亲手动的（同 ledger_dream.USER_MODES）
ACTIONS = ("propose", "close", "refute")
KIND_ZH = {"plain": "", "money": "钱", "promise": "承诺", "account": "账号", "review": "要你把关"}
SOURCE_ZH = {"judge": "研判", "matter": "事项归并", "dream": "夜里核对", "quick": "白天快报"}
AUTO_HOW = "两轮没说还没"
TITLE = "我看已经办完了"
HINT = ("回复「都对」全部收掉，或「2 还没」「1,3 还没」；普通事连续两晚都在这里、你没说「还没」就自动关，"
        "钱、承诺、账号类不自动关，等你回")
AUTO_WEB_HINT = "网页上点「撤销」能改回来"
MARK_STALE = "挂在这一节太久没人回，撤回、回到普通待办"
FOLD_REASON = f"我看已经办完了，在「{TITLE}」一节等你确认"
RECORD = "07_close_proposals_{mode}.json"


def _s(x):
    return str(x if x is not None else "").strip()


def on():
    return features.close_review_on()


# ---------------------------------------------------------------- 条目上的状态
def kind_of(x):
    """这条挂着的事要不要本人把关：plain 普通事 | money 钱 | promise 对别人的承诺 | account 账号 | review 研判标了「你来定」或交给 AI 起草、准备、发消息的。
    判法就是夜里核对的（ledger_dream.sensitive_kind，用 judge.OWNER_RE、MONEY_RE），不另造一套。"""
    from skel import ledger_dream as D
    return D.sensitive_kind(x) or "plain"


def proposal(x):
    p = x.get(FIELD) if isinstance(x, dict) else None
    return p if isinstance(p, dict) else None


def acted_after(x, p):
    """提出之后本人亲手动过这一条（网页标签、学反馈、手记）：他已经表态了，待确认作废。"""
    n = p.get("hist_n")
    if not isinstance(n, int) or isinstance(n, bool):
        return False
    return any(h.get("mode") in USER_MODES for h in (x.get("history") or [])[n:])


def declined_recently(x, day):
    """本人回过「还没」（history 里 close_decline）、或亲手撤销 / 重开过这一条（网页「撤销」、学反馈里的重开；自动关错了点撤销就是这个），DECLINE_DAYS 天内：同一条不再提出来。"""
    return any((h.get("close_decline") or (h.get("mode") in USER_MODES and h.get("change") in ("undo", "reopen"))) and 0 <= L.days_between(_s(h.get("day"))[:10], day) <= DECLINE_DAYS
               for h in x.get("history") or [])


def consecutive(nights):
    """nights 的最后 NIGHTS_TO_CLOSE 个是相邻的日子（一天挨着一天）。"""
    if len(nights) < NIGHTS_TO_CLOSE:
        return False
    tail = nights[-NIGHTS_TO_CLOSE:]
    return all(L.days_between(a, b) == 1 for a, b in zip(tail, tail[1:]))


def bump(nights, day):
    """这一轮是 night：day 记进 nights；和上一个不相邻（中间漏了一晚）就重新从这一晚数起。"""
    nights = list(nights or [])
    if nights and nights[-1] == day:
        return nights
    if nights and L.days_between(nights[-1], day) != 1:
        return [day]
    return nights + [day]


def new_proposal(source, day, basis, verdict="done", kind="plain"):
    return {"since": day, "source": source, "basis": J.clip(basis, 160), "kind": kind, "verdict": verdict if verdict in ("done", "dropped") else "done", "nights": [], "hist_n": 0}


def set_proposal(x, p, day, note_row=True):
    """把待确认关账记在账本条目上（原地改）。note_row：同时在 history 记一笔「待确认关账（来源）：依据」，依据这句以后就在条目历史里。"""
    x[FIELD] = p
    h = x.setdefault("history", [])
    if note_row:
        h.append({"day": day, "mode": MODE, "change": "note", "status": x.get("status", ""),
                  "note": f"待确认关账（{SOURCE_ZH.get(p['source'], p['source'])}）：{p['basis']}"})
    p["hist_n"] = len(h)
    return p


def clear_proposal(x, day, why, decline=False, source=""):
    """撤回待确认关账。decline=True：本人回了「还没」（或挂太久撤回），记一笔 close_decline，DECLINE_DAYS 天内不再提出来。"""
    x.pop(FIELD, None)
    row = {"day": day, "mode": "learn" if decline and source else MODE, "change": "note", "status": x.get("status", ""), "note": f"待确认关账撤回：{why}"}
    if decline:
        row["close_decline"] = True
    if source:
        row["source"] = source
    x.setdefault("history", []).append(row)


# ---------------------------------------------------------------- 发布前：算这一节
def _basis_of(sigs):
    return next((s["basis"] for s in sigs if s.get("basis")), "")


def plan_round(edit, ledger, day, mode):
    """publish 在重建网页、渲染推送之前调。读 edit["close_signals"]（judge.attach、matter_apply 写的）和账本里已有的待确认关账，算出这一轮：
      rows    这一节的清单（编号 n 从 1 起，飞书回「N 还没」就是这个 n）；
      create / nights / clear / close / direct  要落进账本的决定（land 照着做，这里不改账本）。
    结果写进 edit["close_review"] = {day, mode, rows, auto:[], _plan:{…}}，清单里的条目在 edit 里收起来（不再放进「要你做的」「AI 替你办」「在等别人」）。开关关着返回 None、edit 不动。"""
    if not on() or not isinstance(edit, dict):
        return None
    items = [x for x in ledger.get("items") or [] if isinstance(x, dict) and x.get("id")]
    sigs = {}
    for s in edit.get("close_signals") or []:
        sigs.setdefault(s["ledger_id"], []).append(s)
    web = J.web_tagged_ids(ledger, day)
    plan = {"create": {}, "nights": {}, "clear": {}, "close": {}, "direct": {}, "hold": []}
    remain = {}                  # ledger_id → (条目, 待确认关账 dict)
    for x in items:
        lid, p = x["id"], proposal(x)
        if x.get("status") not in L.OPEN:
            if p:
                plan["clear"][lid] = ("已经不是挂着的了", False)
            continue
        S = sigs.get(lid, [])
        affirm = [s for s in S if s["action"] in ("propose", "close")]
        refute = any(s["action"] == "refute" for s in S)
        kind = kind_of(x)
        if p:
            if acted_after(x, p):
                plan["clear"][lid] = ("本人已经表态了", False)
            elif refute and not affirm:
                plan["clear"][lid] = ("这一轮研判判的是还没办完", False)
            elif kind != "plain" and L.days_between(p.get("since") or day, day) > STALE_DAYS:
                plan["clear"][lid] = (MARK_STALE, True)
            elif refute:
                plan["hold"].append(lid)               # 研判前后说法不一：留在这一节，但这一晚不算数
                remain[lid] = (x, dict(p, kind=kind), False)
            elif (p.get("source") or "judge") == "judge" and not affirm:
                plan["hold"].append(lid)               # 研判来源的：这一晚研判没再说「办完了」，留在这一节但不算数（防研判来回摇摆时被两晚关掉）
                remain[lid] = (x, dict(p, kind=kind), False)
            else:
                remain[lid] = (x, dict(p, kind=kind), True)
            continue
        if not affirm or refute or lid in web or declined_recently(x, day):
            continue
        direct = [s for s in affirm if s["action"] == "close"]
        if direct and kind == "plain":
            plan["direct"][lid] = {"basis": _basis_of(direct), "verdict": "done"}
            continue
        src = (affirm[0].get("source") or "judge")
        p = new_proposal(src, day, _basis_of(affirm), "done", kind)
        plan["create"][lid] = p
        remain[lid] = (x, p, True)
    rows = []
    for lid, (x, p, count) in sorted(remain.items(), key=lambda kv: (kv[1][1].get("since") or "", kv[0])):
        nights = list(p.get("nights") or [])
        if mode == "night" and count:
            nights = bump(nights, day)
        plan["nights"][lid] = nights
        kind = p.get("kind") or "plain"
        if kind == "plain" and mode == "night" and count and consecutive(nights):
            plan["close"][lid] = {"basis": p.get("basis", ""), "verdict": p.get("verdict") or "done"}
            continue
        rows.append({"n": len(rows) + 1, "ledger_id": lid, "text": x.get("text", ""), "who": x.get("who", ""), "kind": kind, "kind_zh": KIND_ZH.get(kind, ""),
                     "basis": p.get("basis", ""), "since": p.get("since", ""), "source": p.get("source", ""), "verdict": p.get("verdict") or "done"})
    edit["close_review"] = {"day": day, "mode": mode, "rows": rows, "auto": [], "_plan": plan}
    _fold(edit, {r["ledger_id"] for r in rows})
    return edit["close_review"]


def _fold(edit, ids):
    """清单里的条目在 edit 里收起来：待办不放出、账本条目不记「放出过」、AI 代办和在等别人里也不列。"""
    if not ids:
        return
    for t in edit.get("todos") or []:
        if t.get("ledger_id") in ids and t.get("show"):
            t["show"] = False
            t["fold_reason"] = FOLD_REASON
    paired = L.pair_todos(edit)
    for j, e in enumerate(edit.get("ledger") or []):
        if e.get("ledger_id") in ids:
            e["show"] = False
            k = paired.get(j)
            if k is not None and edit["todos"][k].get("show"):
                edit["todos"][k]["show"] = False
                edit["todos"][k]["fold_reason"] = FOLD_REASON
    if edit.get("agent"):
        edit["agent"] = [a for a in edit["agent"] if a.get("ledger_id") not in ids and a.get("id") not in ids]


# ---------------------------------------------------------------- 算账本：落决定
def _tag_rec(x, day, mode, before):
    """自动关账记进网页标签（tags.jsonl）的那一行：撤销（tl/serve.py）弹掉它、恢复 prev_status。"""
    tag = "已办" if x.get("status") == "done" else "不用做了"
    return {"id": f"auto-{day}-{mode}-{x['id']}", "at": time.strftime("%Y-%m-%d %H:%M"), "day": day, "tag": tag, "ledger_id": x["id"], "key": "", "text": x.get("text", ""),
            "who": "", "note": "", "created": False, "prev_status": before, "auto": True}


def _close(x, day, mode, how, basis, verdict, before, source=""):
    """原地把条目自动关掉：状态、closed、history 一笔（带 id，和网页标签记录对上，replay 时不重复记），返回 change。"""
    verdict = verdict if verdict in ("done", "dropped") else "done"
    x["status"], x["closed"] = verdict, day
    x.pop(FIELD, None)
    rec = _tag_rec(x, day, mode, before)
    note = f"自动关了（{how}）：{J.clip(basis, 160)}" if basis else f"自动关了（{how}）"
    x.setdefault("history", []).append({"id": rec["id"], "day": day, "mode": MODE, "change": verdict, "status": verdict, "note": note,
                                        **({"source": source} if source else {})})
    return {"op": "update", "id": x["id"], "text": x.get("text", ""), "change": verdict, "status_before": before, "status_after": verdict, "shown": False, "why": note,
            "auto_close": rec}


def land(after, changes, edit, day, mode):
    """算账本（publish 里 plan_update 之后、对账之前调）：把 plan_round 的决定落进 after（原地改），返回 (after, 这一步新加的 change 列表)。
    plan_update 当场关掉的（有直接证据）也在这里登记：写网页标签记录用的 auto_close，并加进 edit["close_review"]["auto"]（推送写「自动关了：某某（依据）」）。
    只动还挂着的条目（算账本期间被网页等关掉的不动）；after 是 plan_update 算出的副本，不是正式账本。"""
    cr = (edit or {}).get("close_review") if isinstance(edit, dict) else None
    plan = (cr or {}).get("_plan")
    if not plan:
        return after, []
    by_id = {x["id"]: x for x in after.get("items") or [] if x.get("id")}
    out = []
    cr["auto"] = []          # 同一份 edit 可能算两遍账本（发布时账本在这期间变了要重算），每遍都从头登记
    # 1) plan_update 当场关掉的：登记（网页能撤销、推送里写）
    for c in changes or []:
        x = by_id.get(c.get("id"))
        if x is None or c.get("status_before") not in L.OPEN or c.get("status_after") not in ("done", "dropped") or x.get("status") not in ("done", "dropped"):
            continue
        rec = _tag_rec(x, day, mode, c["status_before"])
        hist = x.get("history") or []
        if hist and not hist[-1].get("id"):
            hist[-1]["id"] = rec["id"]
        c["auto_close"] = rec
        x.pop(FIELD, None)
        cr["auto"].append({"ledger_id": x["id"], "text": x.get("text", ""), "basis": _last_note(x), "how": "直接证据"})
    # 2) 撤回
    for lid, (why, decline) in plan["clear"].items():
        x = by_id.get(lid)
        if x is not None and proposal(x):
            clear_proposal(x, day, why, decline=decline)
    # 3) 平时看不见的事项，研判判了结、没被压住：直接关
    for lid, d in plan["direct"].items():
        x = by_id.get(lid)
        if x is not None and x.get("status") in L.OPEN:
            out.append(_close(x, day, mode, "研判", d["basis"], d["verdict"], x["status"]))
            cr["auto"].append({"ledger_id": lid, "text": x.get("text", ""), "basis": d["basis"], "how": "直接证据"})
    # 4) 新提出的、这一轮 night 数过的、连续两晚的
    for lid, p in plan["create"].items():
        x = by_id.get(lid)
        if x is not None and x.get("status") in L.OPEN and not proposal(x):
            set_proposal(x, copy.deepcopy(p), day)
    for lid, nights in plan["nights"].items():
        x = by_id.get(lid)
        if x is None or x.get("status") not in L.OPEN or not proposal(x):
            continue
        x[FIELD]["nights"] = nights
        x[FIELD]["kind"] = kind_of(x)
        if lid in plan["close"]:
            d = plan["close"][lid]
            out.append(_close(x, day, mode, AUTO_HOW, d["basis"], d["verdict"], x["status"], source=x[FIELD].get("source", "")))
            cr["auto"].append({"ledger_id": lid, "text": x.get("text", ""), "basis": d["basis"], "how": AUTO_HOW})
    # 5) 这一轮已经关掉的（上面几步登记在 auto 里的），不再留在「等你确认」的清单里：以前提出过、这一轮又被研判当场关掉的条目会同时出现在「等你确认」和「自动关了」两处
    base = cr.setdefault("_rows0", [dict(r) for r in cr.get("rows") or []])      # 同一份 edit 重算账本时从最初的清单重新过滤
    closed = {a["ledger_id"] for a in cr["auto"]}
    cr["rows"] = [dict(r) for r in base if r["ledger_id"] not in closed]
    for n, r in enumerate(cr["rows"], 1):
        r["n"] = n
    return after, out


def _last_note(x):
    for h in reversed(x.get("history") or []):
        if _s(h.get("note")):
            return J.clip(h["note"], 120)
    return ""


# ---------------------------------------------------------------- 渲染
def public_view(cr):
    """给网页和事件文件的那一份（不带内部的 _plan）。没有内容返回 None。"""
    if not cr or not (cr.get("rows") or cr.get("auto")):
        return None
    return {k: cr[k] for k in ("day", "mode", "rows", "auto")}


def _label(text, n=40):
    from skel import ledger_dream as D
    return D.label(text, n)


def feishu_lines(cr, clean=lambda s: s):
    """飞书「我看已经办完了」一节（不限字数）：一行一条写依据；后面接这一轮「自动关了」的。没有内容返回 []。clean：号码、长数字打码（publish._clean）。"""
    if not cr or not (cr.get("rows") or cr.get("auto")):
        return []
    out = [f"**{TITLE}**（{HINT}）" if cr.get("rows") else f"**{TITLE}**"]
    for r in cr["rows"]:
        tag = f"〔{r['kind_zh']}，不自动关〕" if r["kind_zh"] else ""
        out.append(f"{r['n']}. {tag}{clean(_label(r['text'], 40))}：{clean(r['basis']) or '（没有记下依据）'}（{r['since'][5:]} 起在这里）")
    for a in cr["auto"]:
        out.append(f"· 自动关了：{clean(_label(a['text'], 40))}（{clean(a['basis']) or a['how']}）" + ("" if a["how"] == "直接证据" else f"　{a['how']}"))
    if cr.get("auto"):
        out.append(f"（自动关了的，{AUTO_WEB_HINT}）")
    return out


def wiki_lines(cr, clean=lambda s: s):
    """知识库日页的「我看已经办完了」一节（开头带空行，没有内容返回 []）。写在「AI 替你办」「在等别人」之后、「要你确认」之前，不在「## 要你做」里，连环画读到的格式不变。"""
    if not cr or not (cr.get("rows") or cr.get("auto")):
        return []
    out = ["", f"## {TITLE}", ""]
    for r in cr["rows"]:
        tag = f"〔{r['kind_zh']}，不自动关〕" if r["kind_zh"] else ""
        out.append(f"{r['n']}. {tag}{clean(r['text'])}：{clean(r['basis']) or '（没有记下依据）'}（{r['since']} 起在这里）")
    if not cr["rows"]:
        out.append("（这一轮没有等你确认的）")
    if cr.get("auto"):
        out += ["", "自动关了：", ""] + [f"- {clean(a['text'])}：{clean(a['basis']) or a['how']}" + ("" if a["how"] == "直接证据" else f"（{a['how']}）") for a in cr["auto"]]
    return out


def push_items(cr):
    """这次推送这一节的清单（落盘的记录和 pushes.json 的 by_msg 都存这份）：本人回复「N 还没」「都对」靠它对上是哪条。没有清单返回 []。"""
    return [{k: r[k] for k in ("n", "ledger_id", "text", "kind", "basis", "verdict")} for r in (cr or {}).get("rows") or []]


def record_path(day, mode, root=None):
    from tl import core
    return os.path.join(root or os.path.join(core.understand_root(), day), RECORD.format(mode=mode))


def write_record(cr, day, mode, message_id="", out_dir=None):
    """推送之后把这一节的清单落盘：理解/<日>/07_close_proposals_<mode>.json。清单是空的、自动关了也没有就不写。返回路径或 ""。"""
    from tl import core
    if not cr or not (cr.get("rows") or cr.get("auto")):
        return ""
    p = record_path(day, mode, out_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    core.save_json(p, {"day": day, "mode": mode, "message_id": message_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": push_items(cr),
                       "auto": [{k: a[k] for k in ("ledger_id", "text", "basis", "how")} for a in cr.get("auto") or []]}, indent=1)
    return p


def latest_record(day, root=None):
    """这一天最后一次推送的清单（night 优先，再 noon）；没有返回 None。manual-* 记录和网页反馈没有消息编号，靠它按 day 对上。"""
    from tl import core
    for mode in ("night", "noon"):
        p = record_path(day, mode, root)
        d = core.load_json(p, {}) if os.path.exists(p) else {}
        if isinstance(d, dict) and d.get("items"):
            return d
    return None


# ---------------------------------------------------------------- 本人的回复
_ALL = r"(?:其余|剩下的?)?(?:都|全)对(?:了|的|啦|吧)?"
_NO = r"(?:第\s*)?\d{1,2}(?:\s*[,，、和及]\s*(?:第\s*)?\d{1,2})*\s*(?:条|个|项)?\s*还没(?:有|呢|哦|呀|办|做)?"
_TOKEN = re.compile(rf"(?P<all>{_ALL})|(?P<no>{_NO})")
_SEP = re.compile(r"[\s,，。；;！!.、~～]*")
_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def parse_reply(text, items, has_questions=False):
    """飞书回复 → {"all": 是不是「都对」, "no": {还没的序号}}；认不出（说了别的话、序号不在清单里、什么都没有）返回 None，调用方走原来的流程。
    只认：「都对」「全对」「N 还没」「N,M 还没」，以及「其余都对」；几句可以连着说（「2 还没，其余都对」）。整段话必须全被这几种吃掉，多一个字都不算。
    has_questions：那次推送还问了问题。「都对」可能是在回答问题，不当关账确认（只有「N 还没」这种更保守的才认）。"""
    ns = {int(x["n"]) for x in items or [] if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
    t = _s(text).translate(_DIGITS)
    pos, allf, no = 0, False, set()
    pos = _SEP.match(t, pos).end()
    seen = 0
    while pos < len(t):
        m = _TOKEN.match(t, pos)
        if not m:
            return None
        seen += 1
        if m.group("all"):
            allf = True
        else:
            no |= {int(d) for d in re.findall(r"\d{1,2}", m.group("no"))}
        pos = _SEP.match(t, m.end()).end()
    if not seen or (no - ns) or not ns:
        return None
    if allf and has_questions:
        return None
    return {"all": allf, "no": no}


def apply_reply(ledger, items, parsed, date, source=""):
    """把解析出的回复落进账本（原地改）。「N 还没」：撤回待确认关账、记一笔 close_decline（DECLINE_DAYS 天内不再提）；「都对」：清单里除了「还没」的，还挂着的都关掉
    （状态按提出时的 verdict，history 记「本人回复「都对」，确认关账：依据」）。返回 [{ledger_id, text, action confirm|decline|skip, why}]。"""
    out = []
    for it in items:
        n, lid = int(it["n"]), it.get("ledger_id")
        x = L.find_item(ledger, lid or "")
        base = {"ledger_id": lid, "text": it.get("text", ""), "n": n}
        if x is None or x.get("status") not in L.OPEN:
            out.append(dict(base, action="skip", why="已经不是挂着的了"))
        elif n in parsed["no"]:
            clear_proposal(x, date, "本人回复「还没」，这条不关", decline=True, source=source or "close_review")
            out.append(dict(base, action="decline", why="本人回复「还没」"))
        elif parsed["all"]:
            p = proposal(x) or {}
            verdict = p.get("verdict") or it.get("verdict") or "done"
            verdict = verdict if verdict in ("done", "dropped") else "done"
            basis = p.get("basis") or it.get("basis") or ""
            x["status"], x["closed"] = verdict, date
            x.pop(FIELD, None)
            x.setdefault("history", []).append({"day": date, "mode": "learn", "change": verdict, "status": verdict, "source": source or "close_review",
                                                "note": "本人回复「都对」，确认关账" + (f"：{J.clip(basis, 160)}" if basis else "")})
            out.append(dict(base, action="confirm", why="本人回复「都对」"))
    return out


def reply_items(rec, root=None):
    """这条回复对应的清单：飞书回复带着 close_items（collect_answers 存的）；会话里手写的 manual-* 记录、网页反馈没有，按它的 day 找那天最后一次推送的落盘记录。"""
    its = rec.get("close_items")
    if isinstance(its, list) and its:
        return its
    mid = _s(rec.get("message_id"))
    if rec.get("via") == "phone":      # 看连环画时「说一句」说的（scripts/phone_todos.py）：说的是画，不是在回「看着已经办完了」那份清单
        return []
    if mid.startswith("manual-") or (rec.get("source") == "web" and rec.get("kind") == "feedback"):
        d = latest_record(_s(rec.get("day"))[:10], root)
        return (d or {}).get("items") or []
    return []


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="待确认关账：试解析一句回复（不碰账本）")
    ap.add_argument("cmd", choices=["reply"])
    ap.add_argument("text")
    ap.add_argument("--n", type=int, default=3, help="这一节有几条")
    ap.add_argument("--questions", action="store_true", help="那次推送还问了问题")
    a = ap.parse_args()
    print(parse_reply(a.text, [{"n": i} for i in range(1, a.n + 1)], a.questions))
