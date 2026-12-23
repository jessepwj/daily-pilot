#!/usr/bin/env python3
"""publish：把理解骨架（understand.py）的成稿发出去。

  python3 scripts/skel/publish.py <日期> --mode noon|night [--dry-run] [--force] [--problem 文字 ...]

做的事（顺序）：
  1. 用 <时间线>/理解/<日期>/05_成稿.json 当叙述，重建 events/日期.json 和网页（tl.build narrate="skel"；事件编号按泳道、标题、时间重新对到现在的事件）。
  2. night：写知识库日页 wiki/reflections/个人记录/<日期> 个人记录.md（复用 daily_publish.write_wiki 的路径和结构，原来 MiniMax 提炼的那几节换成骨架成稿：
     决定、待办和提醒、一天、核心事件、分小时、人、要问本人的、杂项，每条带出处和原话核对；统计行沿用）。noon 不写知识库。
  3. noon、night 都推飞书（提醒机器人和本人的单聊，同旧日报）：标题「上午整理（到 13:00）」「昨天整理」，正文决定、待办、要问本人的，都编号，再附网页链接
     （http://127.0.0.1:8765/<日期>.html，tl/serve.py 提供；默认只在这台 Mac 上能开，网页里能交反馈、给待办打标签）。
     推送的消息编号记进 reports/pushes.json[日期]["msg_ids"]，本人引用（回复）这条消息，daily_publish.collect_answers 就能收回并对上是哪天。
  4. 成功后写标记 理解/<日期>/07_published_<mode>.json（时间、发了什么、飞书消息编号）。（04:30 的 run_daily.py 兜底 10-15 已卸载。）
     降级发布（2026-10-17）：理解/<日期>/05_degraded.json（understand.py 写）里记着少数块没理解到、某些步骤重试后仍失败而降级：problems 里加上写给本人看的完整句子
     （飞书「⚠️」行、07_published 的 problems），07_published 另有结构化字段 "missing_blocks": [{"start": "HH:MM", "end": "HH:MM", "why": "一句话原因"}]（没有缺失是空列表，
     网页按这个字段名和格式显示）和 "degraded_steps"（降级的步骤名列表）。
     放出（show=true）的决定、待办没有原话的（06_check.json 是 no_quote，或候选的 quote 为空）：每条在 problems 里加一句「放出的待办第 N 条「正文」没有原话，没法核对」（最多逐条写 3 条，多的合成一句只说条数）（新格式；和 ✗ 的条数那句并列）。

--dry-run：不发飞书、不写正式知识库页、不写标记、不动 pushes.json；飞书 markdown 和日页写到 理解/<日期>/07_publish_dryrun/ 并打印。
（旧格式：时间线事件文件和网页照常重建：它们每小时本来就在重建，试运行也要看叙述有没有真的接上。
  新格式：事件文件和网页也写到 07_publish_dryrun/，不动正式的，免得本人验收前网页就变了。）
已经发布过（有 07_published_<mode>.json）不重复发，除非 --force。

新格式（skel/features.json 的 edit 开着，或命令行 --features edit；2026-10-15 加）：用 05b_综合.json（综合判断，见 skel/edit.py）发布——
  飞书（第二轮 2026-10-15 改；2026-10-22 起默认完整版，不限字数、不砍档、不硬截，今天的事后面多「定下的事」，待办、AI 代办、在等别人全列，下面的 600 字和砍档只在显式给 budget 时用）：一句话 → 今天的事（只列 level=main，按关键时刻 anchor 排，每件一行「标题　时间 地点 和谁：result」，
        result 缺了才退回概述第一句）→ 要你做的（show 且 status 不是待确认，最多 5 条）→ 要你确认（≤3，每个前面带那件事的标题）
        → 最后一行「另有 N 条已折叠、M 件次要的事，在网页里」。超过 600 字按 TRIM_LEVELS 一档档砍 result 以外的东西（待办的时间、地点、人、待办字数……）。
        折叠的、次要的、日常的不进飞书。问题照旧存进 pushes.json 的 by_msg，collect_answers 照旧收回。
  知识库日页：一句话 → 主线 → 要你做 → 要你确认 → 折叠的细节 → 人 → 杂项 → 分小时 → 当天数据 → 原文。
  网页：顶部竖向时间图（tl/view.py）：按 anchor 排；每件事默认只显示标题、时间地点和谁、result、放出的决定和待办的小标签、要确认的问题；概述和经过收进 details（main 展开、minor 收起）；routine 只占一行灰字。events 文件存 threads、headline、shown、folded。
  账本（skel/ledger.py）：正式发布成功后按 05b 的 ledger 更新；--dry-run 不改，把「会怎么改」写到 07_publish_dryrun/ledger_changes_<mode>.{json,md}。
  edit 没出结果（失败、过期、核对不合格）：自动退回旧格式，原因写进日志和 06_check.json 的 edit_fallback。
  AI 代办（2026-10-20 加，开关 agent_todo，见 skel/agent_todo.py）：研判定了 owner 的待办分开写——owner=AI 的不放进「要你做的」，单列「AI 替你办」
        （等你同意的：发给谁、发什么、回复「N 同意」就发；已备好的：一句结果摘要；在办的、没办成的各一行），owner=对方 的归「在等别人」；知识库日页同样多这两节（不限字数）。
        发布成功后 05b 的 agent 落进账本（A.land）、飞书里写过的「已备好」「没办成」记上已报告（不重复写）。开关关着，飞书、日页、账本和以前逐字一样。
  硬截（2026-10-21 加，第 5 条）：飞书正文走完 TRIM_LEVELS 仍超 600 字，而「AI 替你办」「在等别人」里有标点收不住、被整句留着的长句时（cut 的老办法：收不住就整句留着，档位越低上限越小反而越容易收不住，
        10-20 晚两行各 77 字），把整套档位再走一遍，这一遍这些行硬截到该档上限（末尾「…」算进上限），取第一个进预算的档；report 多 hard_cut=True。没超预算的仍然话写完整、不加「…」。
  去重（同日）：「AI 替你办」里已备好的摘要，关键数字（≥3 位、至少 2 个不同的）本人当天自己的话（answers.jsonl）里都说过的，不再列、记上已报告，report 多 said_skipped；日页、网页照旧全列。
  发布前对账（2026-10-20 加，开关 reconcile，见 skel/reconcile.py）：读进综合判断之后、重建网页和渲染飞书之前，把要推给本人的待办、问题和截止之后新出现的证据
        （本人的回复、对电脑 AI 说的话、账本现在的状态、别的会话的结果）对一遍：判了「已办 / 已回答 / 不用做了」的不再放进「要你做的」「要你确认」，飞书多一小节「已对上账」，
        网页折叠并写依据，日页多「已了结（对账）」一节，发布成功后账本同步。出错只记日志、原样发布。开关关着，飞书、网页、日页、账本和以前逐字一样（对账模块都不会被导入）。
"""
import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
import daily_publish as pub  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core, skel_narr, webcfg  # noqa: E402
from tl.export import _clean  # noqa: E402   号码、长数字打码

MODE_TITLE = {"noon": "上午整理（到 {cutoff}）", "night": "昨天整理"}


def mode_title(mode, cutoff):
    """飞书标题。noon 截止比 13:00 晚（白天加跑，run_understand.py --cutoff）就不叫「上午」了。"""
    if mode == "noon" and cutoff and str(cutoff) > "13:00":
        return f"今天整理（到 {cutoff}）"
    return MODE_TITLE[mode].format(cutoff=cutoff)
CHECK_MARK = {"exact": "✓ 原文找到", "partial": "≈ 只找到大半", "missing": "✗ 原文没找到"}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _rc():
    """发布前对账模块（开关 reconcile 开着、edit 里有对账结果时才用到；关着时 publish 不导入它）。"""
    from skel import reconcile as RC
    return RC


def _cr():
    from skel import close_review
    return close_review


def _ld():
    """夜里核对账本模块（开关 ledger_dream 开着才有要写的；关着时 feishu_lines 返回空、一个字不加）。"""
    from skel import ledger_dream as LD
    return LD


def work_dir(day):
    return skel_narr.work_dir(day)


def phone_base():
    return core.phone_base(os.environ.get("PHONE_ID", "main"))


# ---------------------------------------------------------------- 渲染
def check_index(day):
    """06_check.json → {(decisions|todos, 正文): 核对结果}。"""
    chk = core.load_json(os.path.join(work_dir(day), "06_check.json"), {}) or {}
    return {(i["kind"], str(i.get("text", "")).strip()): i for i in chk.get("items", [])}, chk


def check_txt(item):
    if not item or item.get("status") not in CHECK_MARK:
        return ""
    t = CHECK_MARK[item["status"]]
    if item.get("weak"):
        return "（原话太短，不能算核实）"
    return t + (f"（{item['at']}）" if item.get("at") else "")


def ev_chips(data, ids, n=6):
    by = {e["id"]: e for e in data["events"]}
    out = []
    for i in ids[:n]:
        e = by.get(i)
        if e:
            out.append(f"{e['lane']} {core.hhmm(e['s'])} {_clean(e['title'])}")
    return "；".join(out)


def decision_lines(data, chk, with_source=True):
    out = []
    for k, d in enumerate(data.get("decisions") or [], 1):
        tail = "，".join(x for x in (d.get("time"), ("和" + d["with"]) if d.get("with") else "") if x)
        out.append(f"{k}. **{_clean(d['text'])}**" + (f"（{_clean(tail)}）" if tail else ""))
        if with_source:
            if d.get("src"):
                out.append(f"   - 出处：{_clean(d['src'])}")
            if d.get("quote"):
                out.append(f"   - 原话：「{_clean(d['quote'])}」{check_txt(chk.get(('decisions', d['text'].strip())))}")
    return out or ["（今天没有听出定下的事）"]


def todo_lines(data, chk, with_source=True):
    out = []
    for k, t in enumerate(data.get("todos") or [], 1):
        who = "" if not t.get("who") or t["who"] == "本人" else _clean(t["who"]) + "："
        out.append(f"{k}. " + (f"[{t['kind']}] " if t.get("kind") else "") + who + f"**{_clean(t['text'])}**"
                   + (f"　时间：{_clean(t['when'])}" if t.get("when") else ""))
        if with_source:
            if t.get("src"):
                out.append(f"   - 出处：{_clean(t['src'])}")
            if t.get("quote"):
                out.append(f"   - 原话：「{_clean(t['quote'])}」{check_txt(chk.get(('todos', t['text'].strip())))}")
    return out or ["（今天没有听出要做的事）"]


def wiki_body(day, mode, cutoff, data, chk):
    q = data.get("questions") or []
    out = ["## 决定", ""] + decision_lines(data, chk) + ["", "## 待办和提醒", ""] + todo_lines(data, chk)
    out += ["", "## 一天", "", _clean(data.get("story") or "（没有）")]
    out += ["", "## 核心事件", ""]
    for c in data.get("core") or []:
        ch = ev_chips(data, c.get("ids") or [])
        out.append(f"- **{c.get('time', '')} {_clean(c.get('title', ''))}**：{_clean(c.get('summary', ''))}" + (f"　〔依据：{ch}〕" if ch else ""))
    if not data.get("core"):
        out.append("（没有）")
    out += ["", "## 分小时", ""] + [f"- {h} 点：{_clean(t)}" for h, t in sorted((data.get("hours") or {}).items())]
    out += ["", "## 人", ""] + ([f"- {p.get('when', '')}　**{_clean(p.get('who', ''))}**（{p.get('confidence', '')}）：{_clean(p.get('basis', ''))}"
                                for p in data.get("people") or []] or ["（没有）"])
    out += ["", "## 要问本人的", ""] + ([f"{k}. {_clean(x)}" for k, x in enumerate(q, 1)] or ["（没有）"])
    out += ["", "## 杂项", ""] + ([f"- {_clean(m)}" for m in data.get("misc") or []] or ["（没有）"])
    return out


def stats_lines(day, base):
    """「当天数据」几行，沿用 daily.py 的算法（去过、手机、录音、微信）。"""
    import daily
    daily.DAY = day          # daily.py 的函数读模块级 DAY
    loc, use = daily.stays(base), daily.app_usage(base)
    lines, speech, _ = daily.transcript_lines(base)
    _, wx_note = daily.wechat_text()
    fm = daily.fmt_min
    return [("去过：" + "；".join(f"{dt.datetime.fromtimestamp(g['start']):%H:%M}–{dt.datetime.fromtimestamp(g['end']):%H:%M} {g['name']}"
                               for g in loc["stays"])) if loc and loc["stays"] else "去过：没有定位记录",
            (f"手机：亮屏 {fm(use['screen_on'])}；" + "，".join(f"{c} {fm(v['sec'])}" for c, v in
             sorted(use["cats"].items(), key=lambda kv: -kv[1]["sec"]) if v["sec"] >= 300)) if use else "手机：没有使用记录",
            f"录音：有效人声 {fm(speech)}", f"微信：{wechat_line_note(day) or wx_note}"]


def wechat_line_note(day):
    """「当天数据」的微信一行：先看微信线交的当天摘要（个人记录/微信/摘要/<日>.md 的头部：status、covered_until、persons）。
    旧的 Windows 微信事件账本 10-17 起就不再更新，只看它会天天报「账本最新到 10-16，整理可能停了」，其实微信内容已经由微信线交来了
    （10-26 复盘时发现）。微信线没交这天的摘要才退回旧说法。"""
    path = os.path.join(core.DISK, "个人记录", "微信", "摘要", f"{day}.md")
    try:
        head = open(path, encoding="utf-8").read().split("\n---", 1)[0]
    except OSError:
        return ""
    meta = dict(re.findall(r"^(\w+):\s*\"?([^\"\n]*)\"?\s*$", head, re.M))
    if not meta:
        return ""
    st = {"complete": "已交齐", "partial": "只交了一部分"}.get(meta.get("status", ""), meta.get("status") or "状态不明")
    who = f"，{meta['persons']} 个人或群" if meta.get("persons") else ""
    until = f"，覆盖到 {meta['covered_until']}" if meta.get("covered_until") else ""
    return f"微信线当天摘要{st}{who}{until}。"


def feishu_markdown(day, mode, cutoff, data, link, problems):
    title = mode_title(mode, cutoff)
    qs = [_clean(x) for x in (data.get("questions") or [])]
    msg = [f"【个人记录日报】{day} {title}"]
    if problems:
        msg.append("⚠️ " + "；".join(problems))
    msg += ["", "**决定**"] + decision_lines(data, {}, with_source=False)
    msg += ["", "**待办和提醒**"] + todo_lines(data, {}, with_source=False)
    if qs:
        msg += ["", "**想问你**（**引用这条消息**回答，一句话就行）："] + [f"{k}. {x}" for k, x in enumerate(qs, 1)]
    msg.append("")
    if mode == "night":
        msg.append(f"全文在知识库《{day} 个人记录》")
    msg.append(f"时间线网页：{link}")
    return "\n".join(msg), qs


# ---------------------------------------------------------------- 新格式（综合判断）渲染
def _hm(text):
    m = re.search(r"(\d{1,2}):(\d{2})", text or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _start_key(t):
    m = _hm(t.get("time"))
    return (0, m) if m is not None else (1, 0)


def anchor_key(t):
    """时间图和飞书都按「关键时刻」排；没写 anchor 退回开始时间，再没有排最后。"""
    m = _hm(t.get("anchor"))
    if m is None:
        m = _hm(t.get("time"))
    return (0, m) if m is not None else (1, 0)


def anchor_text(t):
    return (t.get("anchor") or "").strip() or ((re.search(r"\d{1,2}:\d{2}", t.get("time") or "") or [""])[0])


def main_threads(ed):
    """进飞书「今天的事」的：只有 level=main 的（T0 零散不算一件事）；按关键时刻排。"""
    return sorted([t for t in ed["threads"] if t["level"] == "main" and t["id"] != "T0"], key=anchor_key)


def minor_threads(ed):
    return [t for t in ed["threads"] if t["level"] != "main" and t["id"] != "T0"]


def hard_cut(text, cap):
    """硬截：不管有没有标点，截在 cap 字（末尾的「…」算进 cap）。只在整套档位都走完、正文仍超预算时用（见 feishu_markdown_edit 的第二遍），
    飞书里只是摘要，网页有全文。cap 太小（<2）放不下「…」就只留前 cap 字。"""
    text = text.strip()
    if len(text) <= cap:
        return text
    if cap < 2:
        return text[:max(cap, 0)]
    return text[:cap - 1].rstrip("，、；：,;: 。！？") + "…"


def cut(text, cap, hard=False):
    """超过 cap 字：在 cap 以内最后一个句号、分号、逗号处收住（留下的是完整的一句或一个分句，不加「…」）；
    收不住（前一半里没有这些标点）就整句留着，宁可长一点也不发半句话。顿号不算：在列举中间收住会让人以为只有前几样。
    本人 10-16：「你想要缩减我同意，但是至少是一个完整的话、完整的说明，不能是这种省略的，我有时候忘记了就看不懂」。
    hard=True（第 5 条，2026-10-21）：上面「整句留着」的几种情形（标点太靠前、没有标点、前半句只是修饰）改成硬截到 cap 字（hard_cut，「…」算进 cap）；
    找得到合适标点的照旧在标点处收住、不加「…」。只有「AI 替你办」「在等别人」这类档位限字的行、而且整套档位走完仍超预算时才传。"""
    text = text.strip()
    if len(text) <= cap:
        return text
    head = text[:cap + 1]
    k = max(head.rfind(c) for c in "。！？；，;,")
    if k < cap // 2:
        return hard_cut(text, cap) if hard else text
    kept = text[:k].rstrip("，、；,; ")
    # 留下的只是个修饰的前半句（「按 14:01 电话里答应的」「为了赶上周五」），后半句才是要做的事：不切，整句留着（10-20 回放里见到）
    if re.search(r"[的地]$", kept) or re.match(r"(按|根据|照|依照|为了|等|趁|如果|因为|虽然|除了|关于|对于)", kept):
        return hard_cut(text, cap) if hard else text
    return kept


def shrink(text, cap, hard=False):
    """待办这类一句话压短：先去掉括号里的补充（「（引用了……）」之类），还超再在最近的句号、分号、逗号处收住（cut，不发半句）。hard 见 cut。"""
    text = text.strip()
    if len(text) <= cap:
        return text
    t2 = re.sub(r"\s{2,}", " ", re.sub(r"[（(][^（）()]*[）)]", "", text)).strip("，、；,; ")
    return t2 if len(t2) <= cap else cut(t2, cap, hard)


def first_sentences(text, cap=66, first=36, last=30):
    """result 缺了的退路：summary 是 1 到 2 句（发生了什么、结果）。只有一句就截到 cap 字；两句以上取第一句（截到 first 字）加最后一句（截到 last 字）。"""
    parts = [x.strip() for x in re.split(r"(?<=[。！？!?])", text.strip()) if x.strip()]
    if len(parts) <= 1:
        return cut(parts[0] if parts else "", cap)
    return cut(parts[0].rstrip("。"), first) + "；" + cut(parts[-1], last)


def short_who(who, n=2):
    names = [x.strip() for x in re.split(r"[、，,；;]", who.lstrip("和").strip()) if x.strip()]
    return "、".join(names[:n]) + ("等" if len(names) > n else "")


RESULT_CAP = 36        # result 约定 30 字内，留一点余量；超了在逗号处截


def thread_result(t):
    """飞书里一件事的「结果」：result 一句话；缺了才退回 summary 的第一句（再缺用标题）。"""
    r = (t.get("result") or "").strip()
    if r:
        return cut(r.rstrip("。"), RESULT_CAP + 8)
    parts = [x.strip() for x in re.split(r"(?<=[。！？!?])", (t.get("summary") or "").strip()) if x.strip()]
    return cut((parts[0] if parts else t.get("title", "")).rstrip("。"), RESULT_CAP + 8)


def thread_line(t, place=True, who_n=2):
    """「**标题**　时间 地点 和谁：result」。时间用关键时刻（anchor），没有用开始时间；地点只留名字（括号里的详细地址去掉）；人只留前 who_n 个，其余写「等」。"""
    who = short_who(t["who"], who_n) if who_n else ""
    pl = re.sub(r"[（(].*?[）)]", "", t["place"]).strip() if place else ""
    head = " ".join(x for x in (anchor_text(t), pl, ("和" + who) if who else "") if x)
    return f"**{_clean(t['title'])}**　" + (_clean(head) + "：" if head else "") + _clean(thread_result(t))


def todo_group(t):
    """待办归谁办：本人（默认，研判写无的也算）| AI | 对方。标了 [等对方]（kind=等对方）的一律归对方，不再混在「要你做的」里（2026-12-06；日页的连环画脚本按「## 要你做」里没标 [等对方] 的认本人的事，格式没变）；
    AI 代办开着、研判给了 owner 的，owner=AI 归 AI，owner=对方 归对方；别的是本人。关着 AI 代办时，除了 [等对方]，「要你做的」和以前一样。"""
    o = (t.get("judge") or {}).get("owner") if features.agent_todo_on() else None
    if o == "AI":
        return "AI"
    if o == "对方" or t.get("kind") == "等对方":
        return "对方"
    return "本人"


def todo_order(ed):
    """「要你做的」：show=true 且 status 不是待确认的（待确认的由问题带出），只放本人要做的，保持 edit 给的顺序。
    owner=AI 的归「AI 替你办」（AI 代办开着时）；等对方的（kind=等对方，或研判说球在对方手里）归「在等别人」，都不在这里。"""
    return [t for t in ed["todos"] if t["show"] and t.get("status") != "待确认" and todo_group(t) == "本人"]


def wait_todos(ed):
    """「在等别人」：放出的、标了 [等对方] 或研判说球在对方手里的待办。"""
    return [t for t in ed["todos"] if t["show"] and t.get("status") != "待确认" and todo_group(t) == "对方"]


# 「AI 替你办」（开关 agent_todo）：飞书里的几行。按 TRIM_LEVELS 的档限每行字数和条数（高档少写，仍超预算的由「另有 N 条放不下」兜住）
AI_CAPS = {"F": 10 ** 6, 0: 40, 1: 40, 2: 34, 3: 30, 4: 26, 5: 22, 6: 20, 7: 18, 8: 16, 9: 14}
AI_MAX = {"F": 10 ** 6, 0: 3, 1: 3, 2: 3, 3: 3, 4: 3, 5: 3, 6: 3, 7: 2, 8: 2, 9: 2}
WAIT_MAX = {"F": 10 ** 6, 0: 2, 1: 2, 2: 2, 3: 2, 4: 2, 5: 1, 6: 1, 7: 1, 8: 0, 9: 0}


def push_name():
    """日志和报错里推送通道的叫法：接了飞书叫「飞书」，其余（只存本机、不推）叫「推送」，免得只看网页的人读到「飞书已推送」。"""
    return "飞书" if str(prconfig.get("notify.kind") or "file").strip().lower() == "lark" else "推送"


def ai_line(r, cap, n=None, hard=False):
    """「AI 替你办」里的一行（A.board 的一条）。等你同意的带编号 n，回复「n 同意」就发；别的是不带编号的短句。话写完整，超长在标点处收住（shrink），不加「…」。
    hard=True（整套档位走完仍超预算时的第二遍，第 5 条）：收不住（标点太靠前、没有标点）的不再整句留着，硬截到 cap 字，末尾「…」算进 cap；
    cap 管的是正文那一段（等你同意要发的话；没办成的事和原因各算一段），前面「已备好（待办）：」这类标签、等你同意后面固定的「回复……」不算。"""
    st, act = r["state"], r.get("action") or {}
    if st == "等你同意":
        when = str(act.get("when") or "")[5:]
        return (f"{n}. 等你同意：给{_clean(act.get('to', ''))}发{act.get('channel') or '微信'}「{_clean(shrink(act.get('message', ''), cap, hard))}」"
                + (f"（{when} 发）" if when else "") + f"，回复「{n} 同意」就发，「{n} 不同意」就不发")
    if st in ("已备好", "已设提醒"):
        body = r.get("summary") or r.get("text", "")
        if r.get("kind") == "提醒" and str(body).startswith("已设提醒"):     # 提醒落账本后的 prepared.summary 自带「已设提醒：」，隔天再报就不叠成「已备好（提醒）：已设提醒：…」
            return _clean(shrink(body, cap, hard))
        return ((f"已备好（{r['kind']}）：" if r.get("kind") else "已备好：") if st == "已备好" else "已设提醒：") + _clean(shrink(body, cap, hard))
    if st == "没办成":
        return f"AI 没办成：{_clean(shrink(r.get('text', ''), cap, hard))}" + (f"（{_clean(shrink(r['summary'], cap, hard))}）" if r.get("summary") else "")
    return "AI 在办" + (f"（{r['kind']}）" if r.get("kind") else "") + f"：{_clean(shrink(A.detail(act) if act else r.get('text', ''), cap, hard))}"


def todo_line(t, titles=None, with_thread=False, cap=None, with_when=True, hard=False):
    """hard：见 ai_line；只有「在等别人」传（「要你做的」是本人自己要办的事，不硬截）。"""
    w = _clean(t.get("who") or "")
    who = "" if not w or w == "本人" or _clean(t["text"]).startswith(w) else w + "："     # text 开头已经是这个人，不重复
    text = shrink(t["text"], cap, hard) if cap else t["text"]
    return ((f"〔{_clean(titles.get(t['thread'], ''))}〕" if with_thread and titles and titles.get(t["thread"]) else "")
            + (f"[{t['kind']}] " if t.get("kind") else "") + who + f"**{_clean(text)}**" + (f"　时间：{_clean(t['when'])}" if with_when and t.get("when") else ""))


# 研判（skel/judge.py，开关 judge）：「要你做的」每条有建议的，后面接半句建议和判断；没有研判字段的待办什么都不加，飞书和以前逐字一样。
ADVICE_CAPS = {"F": 10 ** 6, 0: 26, 1: 26, 2: 20, 3: 20, 4: 14, 5: 14}          # 按 TRIM_LEVELS 的档：建议最多这么多字；更高的档（超预算还要砍）不写建议，也不写回复提示
ADVICE_HINT = "（带 → 的是建议，回复「1 同意」或「1 不同意」告诉我你的态度）"
ADVICE_HINT_WEB = "（带 → 的是建议，在网页上点「同意建议」或「不同意」告诉我你的态度）"          # notify.kind 不是 lark 时：没有飞书回复这条通道，反馈走网页


def advice_hint():
    """建议后面的那句回复提示：推飞书（lark）时回复「N 同意」，只写本机文件（file）或不推（none）时没有回复通道，改成网页上点按钮。"""
    return ADVICE_HINT if str(prconfig.get("notify.kind") or "file").strip().lower() == "lark" else ADVICE_HINT_WEB


# 飞书里判断的写法：「建议接受」读起来像要本人接受别人的提议，照做的建议直接写「建议」（2026-10-20）
VERDICT_SHOW = {"建议接受": "建议", "建议拒绝": "建议拒绝", "先等": "先等", "不用你管": "建议"}


def advice_part(t, level):
    """待办 t 的半句建议和判断（「　→ 建议拒绝：…」）；没有研判建议、或这一档不写建议返回空串。你来定的（涉及钱、承诺、账号）加「（你来定）」。"""
    cap = ADVICE_CAPS.get(level, 0)
    j = t.get("judge") or {}
    adv = j.get("advice") or {}
    if not cap or not adv.get("do"):
        return ""
    v = VERDICT_SHOW.get(j.get("verdict") or "", "建议")
    return "　→ " + v + "：" + _clean(shrink(adv["do"].rstrip("。"), cap)) + ("（你来定）" if adv.get("owner_decides") else "")


def question_strings(ed):
    """「〔那件事的标题〕问题　我猜：最佳猜测和依据」（没有 guess 的旧格式就没有后半）；也是存进 pushes.json、collect_answers 回答时带上的"当时问了什么"，
    所以猜测也在里面：本人只回「对」，后面的步骤也看得懂他认了什么。"""
    titles = {t["id"]: t["title"] for t in ed["threads"]}
    return [(f"〔{_clean(titles.get(q['thread'], ''))}〕" if titles.get(q["thread"]) else "") + _clean(q["q"]) + (f"　我猜：{_clean(q['guess'])}" if q.get("guess") else "")
            for q in ed["questions"]]


def folded_count(ed):
    return sum(1 for k in ("decisions", "todos") for it in ed[k] if not it["show"] and not (it.get("reconcile") or {}).get("settled"))        # 对账收起来的在「已对上账」一节另写，不再算进「已折叠」


# 「AI 替你办」去重（第 5 条，2026-10-21）：10-20 晚 AI 查出「尾号 4927 是旧居的电表、不用缴；丛树家是尾号 4791」写进「已备好」，可这两个户号本人当天 15:05
# 自己已经在反馈里说过了（answers.jsonl 的 manual-20261020-3），飞书又把同一个结果念了一遍。保守的规则：已备好的摘要里 ≥3 位的数字（户号尾号、金额）有至少 2 个不同的，
# 本人当天自己的话里也有 → 他已经知道了，不再列。没有数字、数字不够、他没说过的，一律照列。
FACT_NUM = re.compile(r"(?<!\d)\d{3,}(?!\d)")


def _fact_numbers(text):
    """文字里 ≥3 位的数字串（整串，不是更长号码的一截）；年份（2000~2039）、日期不算事实。"""
    return {n for n in FACT_NUM.findall(str(text or "")) if not re.fullmatch(r"20[0-3]\d", n)}


def owner_said_texts(day, recs):
    """本人 day 这天自己说过的话（answers.jsonl 记录里的 text）。时间是「YYYY-MM-DD HH:MM」或毫秒时间戳就以它的日期为准（同 learn.msg_date），否则看 day（他说的是哪天；会话里手写的）；
    网页点的标签（kind=tag）是对 AI 建议的态度，不是他给的事实，不算；空话、坏记录不算。"""
    out = []
    for a in recs or []:
        if not isinstance(a, dict) or a.get("kind") == "tag":
            continue
        text = str(a.get("text") or "").strip()
        t = str(a.get("time") or "")
        d = str(a.get("day") or "")[:10]
        if re.match(r"\d{4}-\d{2}-\d{2}", t):
            d = t[:10]
        elif t.isdigit():
            try:
                d = dt.datetime.fromtimestamp(int(t) / (1000 if len(t) > 10 else 1)).strftime("%Y-%m-%d")
            except (ValueError, OSError, OverflowError):
                pass
        if text and d == day:
            out.append(text)
    return out


def said_covers(summary, said):
    """已备好的摘要 summary 里 ≥3 位的数字，有 ≥2 个不同的，本人当天自己的话（said，owner_said_texts 的结果）里也说过 → True。"""
    nums = _fact_numbers(summary)
    if len(nums) < 2 or not said:
        return False
    have = set()
    for t in said:
        have |= _fact_numbers(t)
    return len(nums & have) >= 2


def owner_said_today(day):
    """生产路径用：读 answers.jsonl，取本人 day 这天自己说过的话。AI 代办没开、读不到都返回空（照旧全列）。"""
    if not features.agent_todo_on():
        return []
    try:
        from skel import learn as LN
        return owner_said_texts(day, LN.answers())
    except Exception as e:  # noqa: BLE001
        log(f"读本人当天的话失败（{type(e).__name__}: {e}），「AI 替你办」不去重")
        return []


FEISHU_BUDGET = None    # 不限字数：None = 完整版，不砍档、不硬截；给数字才按 TRIM_LEVELS 砍（测试、以后要短版时用）
FULL = "F"              # 完整版在 AI_CAPS / AI_MAX / WAIT_MAX / ADVICE_CAPS 里的键
MAX_TODOS = 5


def visible_len(md, path=""):
    return len(md.replace("**", "").replace(path, "")) if path else len(md.replace("**", ""))


# 超出预算时，按顺序一档一档砍；砍的都是 result 以外的东西。每档是 (地点, 人数, 待办字数上限, 待办带时间, 待办条数上限)
TRIM_LEVELS = [
    (True, 2, 60, True, MAX_TODOS),       # 全留
    (True, 2, 60, False, MAX_TODOS),      # 先去掉待办的时间
    (False, 2, 60, False, MAX_TODOS),     # 再去掉地点
    (False, 1, 60, False, MAX_TODOS),     # 人只留一个
    (False, 0, 60, False, MAX_TODOS),     # 不写人
    (False, 0, 46, False, MAX_TODOS),     # 待办压短
    (False, 0, 38, False, MAX_TODOS),
    (False, 0, 38, False, 3),             # 最多 3 条待办（等对方的排在最后，先被砍）
    (False, 0, 30, False, 3),
    (False, 0, 24, False, 3),
]


def _brief_todo_key(t):
    j = t.get("judge") or {}
    adv = j.get("advice") or {}
    owner_decides = bool(adv.get("owner_decides"))
    when = str(t.get("when") or "").strip()
    has_when = bool(when and when != "未定")
    return (0 if owner_decides else 1, 0 if has_when else 1)


def _brief_advice_part(t, cap=42):
    j = t.get("judge") or {}
    adv = j.get("advice") or {}
    if not adv.get("do"):
        return ""
    v = VERDICT_SHOW.get(j.get("verdict") or "", "建议")
    return "　→ " + v + "：" + _clean(shrink(adv["do"].rstrip("。"), cap, hard=True)) + ("（你来定）" if adv.get("owner_decides") else "")


def _brief_question_line(q, titles):
    head = f"〔{_clean(titles.get(q.get('thread', ''), ''))}〕" if titles.get(q.get("thread", "")) else ""
    guess = str(q.get("guess") or "").strip()
    tail = f"　我猜：{_clean(shrink(guess, 48, hard=True))}" if guess else ""
    return f"{head}{_clean(q.get('q', ''))}{tail}"


def _build_brief_feishu(day, mode, cutoff, ed, link, problems, *, ts, todos_all, brd, wait_all,
                        agent_on, said_skipped, cr_lines, dream_lines, dream_ids, n_fold, n_minor,
                        budget, report, brief_max_todos):
    title = mode_title(mode, cutoff)
    titles = {t["id"]: t["title"] for t in ed.get("threads") or []}
    qs = question_strings(ed)
    decs = [d for d in ed.get("decisions") or [] if d.get("show") and not (d.get("reconcile") or {}).get("settled")]
    n_decs = len(decs)
    active_todos = [t for t in todos_all if (t.get("judge") or {}).get("verdict") not in ("先等", "不用你管")]
    n_defer = len(todos_all) - len(active_todos)
    ordered = sorted(active_todos, key=_brief_todo_key)
    max_t = max(1, int(brief_max_todos or MAX_TODOS))
    todos = ordered[:max_t]
    extra = len(ordered) - len(todos)

    adv_items = []
    reported = [r["ledger_id"] for r in said_skipped if r.get("ledger_id")]
    msg = [f"【个人记录日报】{day} {title}"]
    if problems:
        msg.append("⚠️ " + "；".join(problems))
    msg += ["", f"**{_clean(cut(ed['headline'], 44, hard=True))}**", "", "**今天的事**"]
    msg += [f"{k}. **{_clean(t['title'])}**　{_clean(anchor_text(t))}：{_clean(thread_result(t))}" for k, t in enumerate(ts, 1)] or ["（今天没有串出主要的事）"]
    if todos:
        lines = []
        for k, t in enumerate(todos, 1):
            ap = _brief_advice_part(t, cap=42)
            if ap:
                j = t["judge"]
                adv_items.append({"n": k, "text": t["text"], "do": j["advice"]["do"], "verdict": j.get("verdict", ""),
                                  "judge_id": j.get("id", ""), "ledger_id": t.get("ledger_id", ""),
                                  "owner_decides": bool(j["advice"].get("owner_decides"))})
            lines.append(f"{k}. {todo_line(t, cap=44, with_when=True, hard=True)}{ap}" + (_rc().rc_hint(t, 0) if t.get("reconcile") else ""))
        msg += ["", "**要你做的**"] + lines + ([advice_hint()] if adv_items else [])
    n_ai_doing = 0
    if agent_on and brd:
        n_next = len(todos)
        ai_lines = []
        for r in brd:
            if r["state"] == "等你同意":
                n_next += 1
                row = r["row"]
                adv_items.append({"n": n_next, "text": r["text"], "do": row.get("do") or A.describe(r["action"]),
                                  "verdict": row.get("verdict", ""), "judge_id": row.get("id", ""),
                                  "ledger_id": row.get("ledger_id", ""), "owner_decides": False})
                ai_lines.append(ai_line(r, 32, n_next, hard=True))
            elif r["state"] in ("已备好", "没办成", "已设提醒"):
                ai_lines.append("· " + ai_line(r, 30, hard=True))
                if r.get("ledger_id") and r["state"] in ("已备好", "没办成"):
                    reported.append(r["ledger_id"])
            else:
                n_ai_doing += 1
        if ai_lines:
            msg += ["", "**AI 替你办**"] + ai_lines
    raw_qs = (ed.get("questions") or [])[:3]
    if raw_qs:
        msg += ["", "**要你确认**（**引用这条消息**回答，一句话就行）："] + [f"{k}. {_brief_question_line(q, titles)}" for k, q in enumerate(raw_qs, 1)]
    cr_obj = ed.get("close_review")
    if cr_obj and (cr_obj.get("rows") or []):
        brief_cr = ["**我看已经办完了**（回复「都对」全收，或「1 还没」）"]
        for r in cr_obj.get("rows") or []:
            tag_k = f"〔{r['kind_zh']}，不自动关〕" if r.get("kind_zh") else ""
            brief_cr.append(f"{r['n']}. {tag_k}{_clean(shrink(r.get('text', ''), 40, hard=True))}")
        msg += [""] + brief_cr
    elif cr_lines:
        msg += [""] + cr_lines
    if dream_lines:
        msg += [""] + dream_lines
    n_wait = len(wait_all)
    bits = (
        ([f"{n_decs} 条定下的事"] if n_decs else [])
        + ([f"{n_defer} 条先等/暂缓"] if n_defer else [])
        + ([f"{n_wait} 条在等别人"] if n_wait else [])
        + ([f"{n_ai_doing} 件 AI 在办"] if n_ai_doing else [])
        + ([f"{n_fold} 条已折叠"] if n_fold else [])
        + ([f"{n_minor} 件次要的事"] if n_minor else [])
        + ([f"{extra} 条待办放不下"] if extra else [])
    )
    msg += ["", (f"另有 {'、'.join(bits)}，完整时间线见：{link}" if bits else f"完整时间线见：{link}")]
    md = "\n".join(msg)
    if report is not None:
        report.update(brief=True, trim_level="B", chars=visible_len(md, link), budget=budget, over_budget=False)
        if said_skipped:
            report["said_skipped"] = [r["ledger_id"] for r in said_skipped if r.get("ledger_id")]
        if adv_items:
            report["advice_items"] = [dict(x) for x in adv_items]
        if reported:
            report["agent_reported"] = list(reported)
        if dream_lines:
            report["dream_reported"] = list(dream_ids)
    return md, qs


def feishu_markdown_edit(day, mode, cutoff, ed, link, problems, budget=FEISHU_BUDGET, report=None, ledger=None, owner_said=None, brief=False, brief_max_todos=MAX_TODOS):
    """新格式飞书正文：一句话 → 今天的事（只列 main，每件一行「时间 地点 和谁：result」）→ 要你做的（≤5，show 且不是待确认）→ 要你确认（≤3，带那件事的标题）
    → 最后一行「另有 N 条已折叠、M 件次要的事，在网页里」。正文超过 budget 字就按 TRIM_LEVELS 一档档砍 result 以外的东西。report（dict）有就写进用了哪一档、多少字。
    link 是网页地址（webcfg.page_url，默认 http://127.0.0.1:端口/<日期>.html，只在这台 Mac 上能开；webcfg.REMOTE 开了才是 Tailscale 地址），不算进字数预算。
    AI 代办开着（features.agent_todo_on()）：要你做的后面多「AI 替你办」「在等别人」两节（A.board 读账本里已备好、没办成的，加这一轮 05b 的 agent）；等你同意的编号接在要你做的后面，
    也存进 adv_items（本人回复「N 同意」，learn 靠它对上）；写过的已备好、没办成的 id 记进 report["agent_reported"]，发布成功后记上已报告。
    硬截（第 5 条）：TRIM_LEVELS 走到头正文仍超预算，AI 代办那几行（AI 替你办、在等别人）又有「整句留着」的长句时，把整套档位再走一遍，这一遍这些行收不住标点就硬截到该档上限（末尾「…」算进上限），
    取第一个进预算的档；report 多写 hard_cut=True。没超预算、或超了但没有可硬截的行，行为和以前一样。
    owner_said：本人当天自己说过的话（owner_said_texts 的结果）；「已备好」的摘要里的关键数字他当天已经说过的（said_covers）不再列，记上已报告，report 写 said_skipped。不传 = 不去重。"""
    title = mode_title(mode, cutoff)
    qs = question_strings(ed)
    ts = main_threads(ed)
    todos_all = todo_order(ed)
    n_fold, n_minor, n_cut = folded_count(ed), len(minor_threads(ed)), 0
    adv_items = []          # 最后一次 build 里带建议的待办（编号 = 在「要你做的」里的序号）：存进 pushes.json，本人回复「1 同意」时 learn 靠它对上
    agent_on = features.agent_todo_on()
    brd = A.board(ledger if ledger is not None else L.load(), ed.get("agent") or [], day) if agent_on else []
    said_skipped = [r for r in brd if r["state"] == "已备好" and owner_said and said_covers(r.get("summary") or "", owner_said)]          # 本人当天已经说过结果的，不再列
    if said_skipped:
        brd = [r for r in brd if r not in said_skipped]
    wait_all = wait_todos(ed)
    reported, cut_n = [], [0]       # 最后一次 build 里写过的已备好、没办成的账本编号；AI 替你办 / 在等别人 里放不下的条数

    full = budget is None
    cr_lines = _cr().feishu_lines(ed.get("close_review"), _clean) if ed.get("close_review") else []          # 待确认关账（开关 close_review）：「我看已经办完了」一节，关着或没有内容是空
    dream_lines, dream_ids = [], []
    if features.on("ledger_dream"):          # 账本核对（开关 ledger_dream）关掉的挂着的事：一行一条写依据；关着时不导入模块、飞书一个字不加
        try:
            dream_lines, dream_ids = _ld().feishu_lines(full)
        except Exception as e:  # noqa: BLE001  读不出来不挡发布
            log(f"账本核对那一节没写成：{type(e).__name__}: {e}")

    if brief:
        return _build_brief_feishu(
            day, mode, cutoff, ed, link, problems,
            ts=ts, todos_all=todos_all, brd=brd, wait_all=wait_all,
            agent_on=agent_on, said_skipped=said_skipped, cr_lines=cr_lines,
            dream_lines=dream_lines, dream_ids=dream_ids, n_fold=n_fold, n_minor=n_minor,
            budget=budget, report=report, brief_max_todos=brief_max_todos,
        )

    def build(level, hard=False):
        place, who_n, cap, when, max_t = (True, 9, None, True, len(todos_all)) if full else TRIM_LEVELS[level]
        lk = FULL if full else level          # 完整版：建议、AI 代办、在等别人都不限条数和字数
        todos = todos_all[:max_t]
        msg = [f"【个人记录日报】{day} {title}"]
        if problems:
            msg.append("⚠️ " + "；".join(problems))
        msg += ["", f"**{_clean(ed['headline'] if full else cut(ed['headline'], 40))}**", "", "**今天的事**"]
        msg += [f"{k}. {thread_line(t, place, who_n)}" for k, t in enumerate(ts, 1)] or ["（今天没有串出主要的事）"]
        decs = [d for d in ed.get("decisions") or [] if d.get("show") and not (d.get("reconcile") or {}).get("settled")] if full else []
        if decs:                               # 完整版按固定顺序先写决定（短版为了字数一直没放）
            msg += ["", "**定下的事**"] + [f"{k}. {_clean(d['text'])}" + (f"　{_clean(d['time'])}" if d.get("time") else "") for k, d in enumerate(decs, 1)]
        adv_items.clear()
        if todos:
            lines = []
            for k, t in enumerate(todos, 1):
                ap = advice_part(t, lk)
                if ap:
                    j = t["judge"]
                    adv_items.append({"n": k, "text": t["text"], "do": j["advice"]["do"], "verdict": j.get("verdict", ""), "judge_id": j.get("id", ""),
                                      "ledger_id": t.get("ledger_id", ""), "owner_decides": bool(j["advice"].get("owner_decides"))})
                lines.append(f"{k}. {todo_line(t, cap=cap, with_when=when)}{ap}" + (_rc().rc_hint(t, lk) if t.get("reconcile") else ""))
            msg += ["", "**要你做的**"] + lines + ([advice_hint()] if adv_items else [])
        reported.clear()
        reported.extend(r["ledger_id"] for r in said_skipped if r.get("ledger_id"))          # 没列但也记上已报告：明天不再冒出来
        cut_n[0] = 0
        ai, wt = (brd[:AI_MAX.get(lk, 2)] if agent_on else []), wait_all[:WAIT_MAX.get(lk, 0)]
        cut_n[0] = len(brd) - len(ai) + len(wait_all) - len(wt)
        if ai:
            n, lines = len(todos), []
            for r in ai:
                if r["state"] == "等你同意":
                    n += 1
                    row = r["row"]
                    adv_items.append({"n": n, "text": r["text"], "do": row.get("do") or A.describe(r["action"]), "verdict": row.get("verdict", ""), "judge_id": row.get("id", ""),
                                      "ledger_id": row.get("ledger_id", ""), "owner_decides": False})
                    lines.append(ai_line(r, AI_CAPS.get(lk, 14), n, hard=hard))
                else:
                    lines.append("· " + ai_line(r, AI_CAPS.get(lk, 14), hard=hard))
                    if r.get("ledger_id") and r["state"] in ("已备好", "没办成"):
                        reported.append(r["ledger_id"])
            msg += ["", "**AI 替你办**"] + lines
        if wt:
            msg += ["", "**在等别人**"] + ["· " + todo_line(t, cap=AI_CAPS.get(lk, 14), with_when=False, hard=hard) for t in wt]
        if qs:
            msg += ["", "**要你确认**（**引用这条消息**回答，一句话就行）："] + [f"{k}. {x}" for k, x in enumerate(qs, 1)]
        if cr_lines:
            msg += [""] + cr_lines
        rc_lines, rc_more = _rc().feishu_settled_lines(ed, lk) if ed.get("reconcile") else ([], 0)          # 发布前对账（开关 reconcile）收起来的：一行一条写依据
        if rc_lines:
            msg += [""] + rc_lines
        if dream_lines:
            msg += [""] + dream_lines
        extra = len(todos_all) - len(todos)
        bits = ([f"{n_fold} 条已折叠"] if n_fold else []) + ([f"{n_minor} 件次要的事"] if n_minor else []) + ([f"{extra} 条待办放不下"] if extra else []) + ([f"{cut_n[0]} 条 AI 代办或在等别人的放不下"] if cut_n[0] else []) \
            + ([f"{rc_more} 条已对上账的"] if rc_more else [])
        msg += ["", (f"另有 {'、'.join(bits)}，在网页里：{link}" if bits else f"时间线网页：{link}")]
        return "\n".join(msg)

    level = 0
    md = build(0)
    while not full and visible_len(md, link) > budget and level < len(TRIM_LEVELS) - 1:
        level += 1
        md = build(level)
    hard_used = False
    if not full and visible_len(md, link) > budget and (brd or wait_all):
        # 软的档位走完还超：AI 代办那几行里「标点太靠前、没有标点」的长句被整句留着了（档位越低上限越小，反而越容易找不到标点，10-20 晚两行各 77 字）。
        # 把整套档位再走一遍，这一遍这几行硬截到该档上限；取第一个进预算的档（都不进就停在最高档）。
        for lv in range(len(TRIM_LEVELS)):
            soft_md = build(lv)
            md = build(lv, hard=True)
            level, hard_used = lv, md != soft_md
            if visible_len(md, link) <= budget:
                break
    if report is not None:
        report.update(trim_level=FULL if full else level, chars=visible_len(md, link), budget=budget, over_budget=not full and visible_len(md, link) > budget)
        if hard_used:
            report["hard_cut"] = True
        if said_skipped:
            report["said_skipped"] = [r["ledger_id"] for r in said_skipped if r.get("ledger_id")]
        if adv_items:
            report["advice_items"] = [dict(x) for x in adv_items]
        if reported:
            report["agent_reported"] = list(reported)
        if dream_lines:
            report["dream_reported"] = list(dream_ids)
    return md, qs


def missing_shown(edit_idx, chk, ed):
    """放出的决定、待办里，原话在原文里没找到的条数（按候选对应到 06_check.json 的核对结果）。"""
    mp = (ed.get("_meta") or {}).get("map") or {}
    n = 0
    for kind in ("decisions", "todos"):
        inv = {j: int(i) for i, j in (mp.get(kind) or {}).items()}
        for j, it in enumerate(ed[kind]):
            c = edit_idx.get((kind, inv.get(j)))
            if it["show"] and c and c.get("status") == "missing":
                n += 1
    return n


def unquoted_shown(edit_idx, ed):
    """放出（show=true）的决定、待办里没有原话的：06_check.json 的核对结果是 no_quote，或候选里的 quote 是空的。
    返回 [(类型「决定」「待办」, 在放出的同类里排第几（1 起，按 05b 里的顺序）, 正文)]。
    10-17 试运行里「17:00 前电脑 AI 交出整理总验收页」放出了、没有原话，missing_shown 只数 ✗，飞书和 problems 里没有任何提示。"""
    mp = (ed.get("_meta") or {}).get("map") or {}
    out = []
    for kind, name in (("decisions", "决定"), ("todos", "待办")):
        inv = {j: int(i) for i, j in (mp.get(kind) or {}).items()}
        n = 0
        for j, it in enumerate(ed[kind]):
            if not it["show"] or (kind == "todos" and todo_group(it) != "本人"):      # 归 AI、对方的不在「要你做的」里，算进来编号就和飞书对不上（10-20 拷贝里换密码那条归了 AI，提示仍说「待办第 1 条」）
                continue
            n += 1
            c = edit_idx.get((kind, inv.get(j)))
            if kind == "todos" and str(it.get("src") or "").startswith("账本（"):          # 脚本从账本补的提醒（edit.ensure_shown_todos），本来就没有今天的原话
                continue
            if kind == "todos" and str(it.get("ledger_id") or "").strip() and str(it.get("src") or "").startswith("账本") and not str(it.get("quote") or "").strip():
                continue                  # 模型从账本带过来的提醒（src 写「账本 L…」、带 ledger_id）：原话在建账本那天核过，今天没有新原话；以前每天都被算成「没有原话」，11-19 一次报了 4 条
            if (c and c.get("status") == "no_quote") or not str(it.get("quote") or "").strip():
                out.append((name, n, it.get("text") or ""))
    return out


def unquoted_problems(rows):
    """unquoted_shown 的结果 → 一句话：放出的哪几条没有原话（只写第几条，不复述正文）。
    problems 进飞书「⚠️」行，10-17 验收逐条复述正文占了 154 字、把待办标题挤短；第几条在网页里一眼对得上。"""
    if not rows:
        return []
    parts = []
    for name in ("决定", "待办"):
        ns = [str(n) for k, n, _ in rows if k == name]
        if ns:
            parts.append(f"{name}第 {'、'.join(ns)} 条")
    return [f"放出的{'，'.join(parts)}没有原话，没法核对（网页里看）"]


def check_index_by_idx(day):
    chk = core.load_json(os.path.join(work_dir(day), "06_check.json"), {}) or {}
    return {(i["kind"], i["idx"]): i for i in chk.get("items", [])}


def wiki_item_lines(kind, it, ed, idx, titles, with_reason):
    mp = (ed.get("_meta") or {}).get("map") or {}
    inv = {j: int(i) for i, j in (mp.get(kind) or {}).items()}
    j = next((n for n, x in enumerate(ed[kind]) if x is it), None)
    chk = idx.get((kind, inv.get(j))) if j is not None else None
    if kind == "decisions":
        tail = "，".join(x for x in (it.get("time"), ("和" + it["with"]) if it.get("with") else "") if x)
        head = f"**{_clean(it['text'])}**" + (f"（{_clean(tail)}）" if tail else "") + (f"［{it['status']}］" if it.get("status") and it["status"] != "定了" else "")
    else:
        head = todo_line(it)
    out = [f"- 〔{_clean(titles.get(it['thread'], ''))}〕{head}" + (f"　折叠原因：{_clean(it['fold_reason'])}" if with_reason and it.get("fold_reason") else "")]
    if it.get("src"):
        out.append(f"  - 出处：{_clean(it['src'])}")
    if it.get("quote"):
        out.append(f"  - 原话：「{_clean(it['quote'])}」{check_txt(chk)}")
    return out


def wiki_agent_lines(day, ed, ledger):
    """知识库日页的「AI 替你办」（AI 代办开着才有）和「在等别人」（标了 [等对方] 的、研判说球在对方手里的；不限字数，已备好的写全摘要和结果文件位置）。返回行列表，两节都没有内容就是空。"""
    out = []
    brd = A.board(ledger if ledger is not None else L.load(), ed.get("agent") or [], day, only_new=False) if features.agent_todo_on() else []
    if brd:
        out += ["", "## AI 替你办", ""]
        for r in brd:
            act = r.get("action") or {}
            if r["state"] == "等你同意":
                out.append(f"- **等你同意**（{r['text']}）：{A.describe(act)}。网页点「同意建议」或飞书回复「N 同意」才会发，AI 不会自己发。")
            elif r["state"] == "已备好":
                out.append(f"- **已备好**（{r.get('kind', '')}）{r['text']}：{r.get('summary', '')}" + (f"　结果在 `{r['file']}`" if r.get("file") else ""))
            elif r["state"] == "没办成":
                out.append(f"- **AI 没办成** {r['text']}：{r.get('summary', '')}")
            else:
                out.append(f"- **AI 在办**（{r.get('kind', '')}）{r['text']}：{A.detail(act)}")
    wt = wait_todos(ed)
    if wt:
        out += ["", "## 在等别人", ""] + [f"- {todo_line(t)}" for t in wt]
    return out


def wiki_body_edit(day, mode, cutoff, data, ed, html_path, ledger=None):
    titles = {t["id"]: t["title"] for t in ed["threads"]}
    idx = check_index_by_idx(day)
    by_thread_ids = {t["id"]: t.get("ids") or [] for t in data.get("threads") or []}      # 重建后的事件编号（ed 里是 compose 当时的）
    out = ["## 一句话", "", _clean(ed["headline"]), "", "## 主线", ""]
    for t in sorted([t for t in ed["threads"] if t["id"] != "T0"], key=_start_key) + [t for t in ed["threads"] if t["id"] == "T0"]:
        who = t["who"].lstrip("和").strip()
        meta = " ｜ ".join(x for x in (t["time"], t["place"], ("和" + who) if who else "", {"main": "主要", "minor": "次要", "routine": "日常"}[t["level"]]) if x)
        out += [f"### {_clean(t['title'])}", "", _clean(meta), ""] + ([f"**结果：{_clean(t['result'])}**", ""] if t.get("result") else []) + [_clean(t["summary"]), ""]
        for st in t["steps"]:
            out.append(f"- {st['time']} {_clean(st['text'])}".rstrip())
        for kind, name in (("decisions", "决定"), ("todos", "待办")):
            for it in ed[kind]:
                if it["thread"] == t["id"] and it["show"]:
                    lines = wiki_item_lines(kind, it, ed, idx, titles, False)
                    out.append(f"- **{name}**：" + lines[0][len(f"- 〔{_clean(titles.get(it['thread'], ''))}〕"):])
                    out += ["  " + x for x in lines[1:]]
        ch = ev_chips(data, by_thread_ids.get(t["id"]) or [])
        if ch:
            out.append(f"- 〔依据：{ch}〕")
        out.append("")
    todos = todo_order(ed)
    out += ["## 要你做", ""] + ([f"{k}. {todo_line(t, titles, True)}" + (_rc().rc_hint(t, 0) if t.get("reconcile") else "") for k, t in enumerate(todos, 1)] or ["（没有）"])
    out += wiki_agent_lines(day, ed, ledger)
    out += _cr().wiki_lines(ed.get("close_review"), _clean) if ed.get("close_review") else []          # 待确认关账（开关 close_review）：「我看已经办完了」，不在「## 要你做」里
    out += ["", "## 要你确认", ""] + ([f"{k}. {x}" + (f"　（答案会改变：{_clean(q['why'])}）" if q.get("why") else "") for k, (x, q) in enumerate(zip(question_strings(ed), ed["questions"]), 1)] or ["（没有）"])
    if ed.get("reconcile"):
        out += _rc().wiki_lines(ed)          # 发布前对账（开关 reconcile）：已了结的待办、问题，带依据
    fd, ft = [d for d in ed["decisions"] if not d["show"] and not (d.get("reconcile") or {}).get("settled")], [t for t in ed["todos"] if not t["show"] and not (t.get("reconcile") or {}).get("settled")]
    out += ["", f"## 折叠的细节（决定 {len(fd)}、待办 {len(ft)}）", "", "没有放到面前、也没进飞书，但记录在这里，带折叠原因。", ""]
    if fd:
        out += ["### 决定", ""]
        for it in fd:
            out += wiki_item_lines("decisions", it, ed, idx, titles, True)
    if ft:
        out += ["", "### 待办和提醒", ""]
        for it in ft:
            out += wiki_item_lines("todos", it, ed, idx, titles, True)
    if not (fd or ft):
        out.append("（没有折叠的）")
    out += ["", "## 人", ""] + ([f"- {p.get('when', '')}　**{_clean(p.get('who', ''))}**（{p.get('confidence', '')}）：{_clean(p.get('basis', ''))}" for p in ed["people"]] or ["（没有）"])
    out += ["", "## 杂项", ""] + ([f"- {_clean(m)}" for m in ed["misc"]] or ["（没有）"])
    if data.get("hours"):
        out += ["", "## 分小时", ""] + [f"- {h} 点：{_clean(t)}" for h, t in sorted(data["hours"].items())]
    return out


def wiki_skel_edit(day, mode, cutoff, data, ed, html_path, ledger=None):
    sk = data.get("skel") or {}
    intro = ("> 由 Daily Pilot `understand.py` 和 `skel/publish.py` 每天凌晨自动生成：手机全天录音（MiniMax 只做转文字）、定位、应用使用、通知，"
             "加微信线、电脑线、眼镜线交来的摘要，由 Claude 命令行按总分总整理（分块理解、串联、回原文核对、收口成稿），最后「综合判断」一步把一天串成几件事、"
             "决定放出什么、折叠什么（折叠的在「折叠的细节」里，记录是全的）。转写有错字，说话人身份是推测；以「本人补充」为准。"
             "每条决定和待办带出处和原话，原话「✓ 原文找到」= 在原文里逐字找到，「✗ 原文没找到」= 没找到，要核对。"
             f"（{data.get('narrated_by')}；成稿于 {sk.get('composed_at', '')}；综合于 {(ed.get('_meta') or {}).get('edited_at', '')}）")
    origin = [f"- 成稿、综合和核对：`{work_dir(day)}/05_成稿.md`、`05b_综合.md`、`04_核对.md`、`06_check.json`（只在 Mac 外接硬盘）",
              f"- 逐句文字稿：`{phone_base()}/transcripts/{day}.md`（只在 Mac 外接硬盘）",
              f"- 时间线网页（竖向时间图、分小时泳道图、事件联系，只在 Mac 外接硬盘）：`{html_path}`"]
    return {"intro": intro, "body": wiki_body_edit(day, mode, cutoff, data, ed, html_path, ledger), "origin": origin}


def wiki_skel(day, mode, cutoff, data, chk, html_path):
    sk = data.get("skel") or {}
    intro = ("> 由 Daily Pilot `understand.py` 和 `skel/publish.py` 每天凌晨自动生成：手机全天录音（MiniMax 只做转文字）、定位、应用使用、通知，"
             "加微信线、电脑线、眼镜线交来的摘要，由 Claude 命令行按总分总整理（分块理解、串联、回原文核对、收口成稿）。"
             "转写有错字，说话人身份是推测；以「本人补充」为准。每条决定和待办带出处和原话，原话「✓ 原文找到」= 在原文里逐字找到，「✗ 原文没找到」= 没找到，要核对。"
             f"（{data.get('narrated_by')}；成稿于 {sk.get('composed_at', '')}）")
    origin = [f"- 成稿和核对：`{work_dir(day)}/05_成稿.md`、`04_核对.md`、`06_check.json`（只在 Mac 外接硬盘）",
              f"- 逐句文字稿：`{phone_base()}/transcripts/{day}.md`（只在 Mac 外接硬盘）",
              f"- 时间线网页（分小时泳道图、事件联系，只在 Mac 外接硬盘）：`{html_path}`"]
    return {"intro": intro, "body": wiki_body(day, mode, cutoff, data, chk), "origin": origin}


# ---------------------------------------------------------------- 发布前对账（开关 reconcile）
def maybe_reconcile(day, mode, cutoff, edit, wd, dry_run=False, dd=None, say=log):
    """开关开着、而且 edit 能用时，发布前对账（skel/reconcile.py）：成功就原地改 edit（收起来对上账的、加提示）并返回对账结果；没有可对的、关着、出错都返回 None，edit 一个字不动。
    出错只记日志、写 05c_对账.fail.json（试运行写在 07_publish_dryrun/），照原样发布。AgentPending 之类的 BaseException 不吞。"""
    if edit is None or not features.reconcile_on():
        return None
    out_dir = dd if (dry_run and dd) else wd
    try:
        from skel import reconcile as RC
        work = copy.deepcopy(edit)                          # 先在副本上改，改完整个成功才换回去：中途出错 edit 还是原样
        doc = RC.reconcile(day, mode, work, cutoff, cwd=wd if os.path.isdir(wd) else None, say=lambda m: log(m))
        if doc is None:
            return None
        RC.apply_edit(work, doc)
        RC.write_doc(doc, out_dir)
        edit.clear()
        edit.update(work)
        return doc
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        say(f"⚠️ 发布前对账出错，原样发布：{err[:300]}")
        try:
            from skel import reconcile as RC
            RC.write_fail(out_dir, err, day, mode)
        except Exception:  # noqa: BLE001
            pass
        return None


def rc_summary(doc):
    """07_published 里记一笔对账做了什么。"""
    c = doc["counts"]
    return {"asof": doc["asof"], "settled": c["settle"], "annotated": c["annotate"], "open": c["none"], "items": c["items"], "cost": doc["usage"].get("cost", 0), "seconds": doc.get("seconds")}


# ---------------------------------------------------------------- 主流程
def rebuild(day, mode, cutoff, edit=None, dry_dir=None):
    """重建时间线事件和网页。edit（skel_narr.load_edit 的结果）有就用新格式叙述；dry_dir 有（新格式的试运行）就把事件文件和网页写到那里，不动正式的。"""
    from tl import build as tlb, view
    # use_llm=False：骨架只用 claude -p 做理解，MiniMax 只做转文字，所以这里不调 MiniMax 分类通知（已经分过类的沿用缓存，没分过的用规则）
    out_events = os.path.join(dry_dir, f"events_{day}.json") if dry_dir else None
    data = tlb.build(day, os.environ.get("PHONE_ID", "main"), use_llm=False, narrate="skel", skel={"mode": mode, "cutoff": cutoff, "edit": edit}, out_path=out_events)
    if dry_dir:
        path = os.path.join(dry_dir, f"{day}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(view.render_day(data))
        return data, path
    return data, view.write(data)


def note_fallback(wd, mode, why, dry_run):
    """edit 不能用、退回旧格式：写进 06_check.json 的 edit_fallback（试运行不动 06_check.json，只在日志和结果里写）。"""
    if dry_run:
        return
    p = os.path.join(wd, "06_check.json")
    chk = core.load_json(p, {}) or {}
    chk["edit_fallback"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "mode": mode, "reason": why, "format": "旧格式"}
    core.save_json(p, chk, indent=1)


def fallback_problem(why):
    """edit（综合判断）没出结果、发布退回旧格式时，写进飞书「⚠️」行的一句话。"""
    why = re.sub(r"\s+", " ", str(why or "")).strip()
    return "综合判断这次没成功，发的是旧格式" + (f"（{why[:60]}）" if why else "")


def load_degraded(wd, mode):
    """understand.py 写的降级记录（理解/<日期>/05_degraded.json）→ (missing_blocks, problems, 降级的步骤名)。
    missing_blocks 格式固定 [{"start": "HH:MM", "end": "HH:MM", "why": 一句话原因}]，没有缺失是空列表（网页按这个字段名和格式显示，别改）；
    problems 是写给本人看的完整句子。没有这个文件（老日子、没跑过新版）或模式不符（同一天中午、凌晨共用一个目录）都当没有降级。"""
    d = core.load_json(os.path.join(wd, "05_degraded.json"), {}) or {}
    if not isinstance(d, dict) or (d.get("mode") and d["mode"] != mode):
        return [], [], []
    miss = [{"start": str(m.get("start", "")), "end": str(m.get("end", "")), "why": str(m.get("why", ""))}
            for m in d.get("missing_blocks") or [] if isinstance(m, dict)]
    probs = [str(x) for x in d.get("problems") or [] if str(x).strip()]
    return miss, probs, sorted((d.get("steps") or {}).keys())


def _cr_fallback(edit, snap, why):
    """待确认关账（close_review）出错：把 edit 还原成没有这个功能时的样子（没有快照就只去掉这一节），照常发布。"""
    edit.pop("close_review", None)
    if isinstance(snap, dict):
        edit.clear()
        edit.update(copy.deepcopy(snap))
    log(f"⚠️ 「我看已经办完了」{why}，这一轮按没有这个功能发布")


def ledger_plan(before, edit, day, mode, rc_doc, snap=None):
    after, changes = L.plan_update(before, edit, day, mode)
    if edit.get("close_review"):          # 待确认关账（开关 close_review）：落决定、登记这一轮当场关掉的（在 AI 代办、对账之前：只看 plan_update 自己关的）
        try:
            after, cr_changes = _cr().land(after, changes, edit, day, mode)
            changes += cr_changes
        except Exception as e:           # 同上：出错就按没有这个功能算账本，不让它拦住发布
            _cr_fallback(edit, snap, f"落账本没成（{type(e).__name__}: {e}）")
            after, changes = L.plan_update(before, edit, day, mode)
    if features.agent_todo_on() and edit.get("agent"):
        after, agent_changes = A.land(after, A.link_rows(edit, changes), day, mode)
        changes += agent_changes
    if rc_doc is not None:
        after, rc_changes = _rc().apply_ledger(after, rc_doc, day, mode)
        changes += rc_changes
    return after, changes


def publish(day, mode, dry_run=False, force=False, problems=()):
    core.need_disk()
    wd = work_dir(day)
    meta = core.load_json(os.path.join(wd, "05_meta.json"), {}) or {}
    if meta.get("mode") and meta["mode"] != mode and not force:
        raise RuntimeError(f"成稿是 {meta['mode']} 模式出的（截止 {meta.get('cutoff') or '全天'}），和 --mode {mode} 不符；确定要发就加 --force")
    cutoff = (meta.get("cutoff") or "13:00") if mode == "noon" else None
    marker = os.path.join(wd, f"07_published_{mode}.json")
    if os.path.exists(marker) and not dry_run and not force:
        raise RuntimeError(f"{marker} 已存在（发布过了）；要重发加 --force")
    problems = list(problems)
    missing_blocks, deg_problems, deg_steps = load_degraded(wd, mode)       # 少数块没理解到、某些步骤降级：照常发布，如实写明缺了什么
    problems += deg_problems
    for pr in deg_problems:
        log(f"⚠️ 降级发布：{pr}")
    log(f"发布 {day}（{mode}，截止 {cutoff or '全天'}）{'【试运行】' if dry_run else ''}")
    # 新格式：开着 edit 并且综合判断的结果能用；不能用就退回旧格式，原因写进日志、06_check.json 和结果
    edit, edit_why = (None, "")
    if features.on("edit"):
        edit, edit_why = skel_narr.load_edit(day, mode)
        if edit is None:
            log(f"⚠️ 综合判断不能用，退回旧格式发布：{edit_why}")
            note_fallback(wd, mode, edit_why, dry_run)
            problems.append(fallback_problem(edit_why))       # 进飞书「⚠️」行和 07_published 的 problems：本人看得到这次发的是旧格式、为什么
    dd = os.path.join(wd, "07_publish_dryrun")
    if dry_run:
        os.makedirs(dd, exist_ok=True)
    rc_doc = maybe_reconcile(day, mode, cutoff, edit, wd, dry_run, dd) if edit else None          # 发布前对账（开关 reconcile）：改 edit，要在重建网页、渲染飞书之前
    use_matters = bool(edit and (edit.get("_meta") or {}).get("matter_link"))
    if use_matters:
        from skel import matter_apply as MA
        MA.refresh(edit, L.load(), day)
    led_after = led_changes = None
    if edit:
        # 算账本（纯函数，不写）提前到重建网页、渲染推送之前：待确认关账这一节、「自动关了」要先知道哪些条目这一轮真的关了
        led_before = L.load()
        cr_snap = None
        if features.close_review_on():
            cr_snap = copy.deepcopy(edit)          # plan_round 会把清单里的条目在 edit 里收起来；出错要能原样还原，别让条目从推送里消失
            try:
                _cr().plan_round(edit, led_before, day, mode)          # 算「我看已经办完了」这一节（开关关着什么都不做）
            except Exception as e:                                    # 新功能出错不能拦住当天的发布：这一轮按没有它发布，错误留在日志
                _cr_fallback(edit, cr_snap, f"这一节没算成（{type(e).__name__}: {e}）")
        led_after, led_changes = ledger_plan(led_before, edit, day, mode, rc_doc, snap=cr_snap)
    data, html_path = rebuild(day, mode, cutoff, edit, dd if (dry_run and edit) else None)
    log(f"时间线已按骨架叙述重建（{'新格式：综合判断' if edit else '旧格式'}）：narrated_by={data['narrated_by']}，网页 {html_path}")
    items, chk = check_index(day)
    link = webcfg.page_url(day)          # 飞书里的网页链接：本机网页服务（tl/serve.py，默认只在本机），在网页里能交反馈
    if edit:
        edit_idx = check_index_by_idx(day)
        n = missing_shown(edit_idx, chk, edit)
        if n:
            problems.append(f"{n} 条放出的原话在原文没找到（网页有✗）")
        problems += unquoted_problems(unquoted_shown(edit_idx, edit))      # 放出的待办、决定没写原话：核对不了，也要让本人看到
        trim = {}
        md, qs = feishu_markdown_edit(
            day, mode, cutoff, edit, link, problems, report=trim, owner_said=owner_said_today(day),
            brief=bool(prconfig.get("notify.brief")),
            brief_max_todos=int(prconfig.get("notify.brief_max_todos") or MAX_TODOS),
        )
        adv_items = trim.get("advice_items") or []
        if trim.get("brief"):
            log(f"{push_name()}正文 {trim['chars']} 字（一屏幕僚简报）" + (f"；{len(trim['said_skipped'])} 条已备好本人当天已说过，没再列" if trim.get("said_skipped") else ""))
        else:
            log((f"{push_name()}正文 {trim['chars']} 字（完整版，不限字数）" if trim['budget'] is None else f"{push_name()}正文 {trim['chars']} 字（预算 {trim['budget']}），砍到第 {trim['trim_level']} 档") + ("，AI 代办行硬截" if trim.get("hard_cut") else "") + ("，仍超预算" if trim["over_budget"] else "")
                + (f"；{len(trim['said_skipped'])} 条已备好本人当天已说过，没再列" if trim.get("said_skipped") else ""))
    else:
        if chk.get("missing"):
            problems.append(f"{chk['missing']} 条决定/待办的原话在原文里没找到（成稿里有「✗」标记）")
        md, qs = feishu_markdown(day, mode, cutoff, data, link, problems)
    dropped = (data.get("skel") or {}).get("map", {}).get("dropped", [])   # 事件编号对不上的只记进结果，不打扰飞书
    out = {"day": day, "mode": mode, "cutoff": cutoff, "dry_run": dry_run, "narrated_by": data["narrated_by"], "html": html_path,
           "events": os.path.join(dd, f"events_{day}.json") if (dry_run and edit) else core.events_path(day), "problems": problems, "dropped_event_ids": dropped,
           "missing_blocks": missing_blocks, "degraded_steps": deg_steps}
    if features.on("edit"):       # 开关关着时结果文件和旧版一模一样
        out.update(format="edit" if edit else "legacy", edit_fallback=edit_why or None)
        if edit:
            out["feishu_size"] = trim
    if rc_doc is not None:
        out["reconcile"] = rc_summary(rc_doc)
    if edit:
        out["ledger"] = {"path": L.store_path(), "before": len(led_before["items"]), "after": len(led_after["items"]), "changes": len(led_changes)}
        if edit.get("close_review"):
            cr = edit["close_review"]
            out["close_review"] = {"proposals": len(cr["rows"]), "auto_closed": len(cr["auto"]), "items": _cr().push_items(cr)}
    base = phone_base()
    answers = pub.local_answers(base)
    if not dry_run:
        try:
            answers = pub.collect_answers(base)
        except Exception as e:  # noqa: BLE001  收不到回答不影响发布
            log(f"收回答失败：{type(e).__name__}: {e}")
    wiki_text = None
    if mode == "night":
        skel = wiki_skel_edit(day, mode, cutoff, data, edit, html_path) if edit else wiki_skel(day, mode, cutoff, data, items, html_path)
        stats = stats_lines(day, base)
        if dry_run:
            dd = os.path.join(wd, "07_publish_dryrun")
            os.makedirs(dd, exist_ok=True)
            wp = pub.write_wiki(day, "", stats, base, answers, skel=skel, out_path=os.path.join(dd, f"wiki_{day}.md"))
        else:
            wp = pub.write_wiki(day, "", stats, base, answers, skel=skel)
        if wp:                      # 没配知识库或没开 features.wiki_daypage：不写日页（wp 为空）
            wiki_text = open(wp, encoding="utf-8").read()
            out["wiki"] = wp
            log(f"知识库日页：{wp}")
    if dry_run:
        dd = os.path.join(wd, "07_publish_dryrun")
        os.makedirs(dd, exist_ok=True)
        fp = os.path.join(dd, f"feishu_{mode}.md")
        open(fp, "w", encoding="utf-8").write(md)
        out["feishu_file"] = fp
        core.save_json(os.path.join(dd, f"result_{mode}.json"), out, indent=1)
        print("\n===== 飞书 markdown（没发）=====\n" + md + "\n===== 飞书结束 =====")
        if edit:
            cj = {"day": day, "mode": mode, "ledger_path": L.store_path(), "dry_run": True, "before": led_before, "changes": led_changes, "after": led_after}
            core.save_json(os.path.join(dd, f"ledger_changes_{mode}.json"), cj, indent=1)
            lm = L.changes_md(day, mode, led_changes, led_before, led_after)
            open(os.path.join(dd, f"ledger_changes_{mode}.md"), "w", encoding="utf-8").write(lm)
            print("\n===== 账本会怎么改（试运行没有改）=====\n" + lm + "===== 账本结束 =====")
        if edit and edit.get("close_review"):
            _cr().write_record(edit["close_review"], day, mode, "", out_dir=dd)
        if wiki_text:
            print("\n===== 知识库日页（没写正式页，试运行文件 " + out["wiki"] + "）=====\n" + wiki_text + "\n===== 日页结束 =====")
        return out
    extra = dict(({"advice_items": adv_items} if edit and adv_items else {}), **({"close_items": _cr().push_items(edit["close_review"])} if edit and (edit.get("close_review") or {}).get("rows") else {}))
    mid, res = pub.push_md(base, day, md, qs, mode, **({"extra": extra} if extra else {}))
    if not mid:
        raise RuntimeError(f"{'飞书' if push_name() == '飞书' else ''}推送失败：{res.get('error') or res}")
    out.update({"published_at": dt.datetime.now().isoformat(timespec="seconds"), "feishu": {"message_id": mid, "markdown": md, "questions": qs},
                "src_hash": (data.get("skel") or {}).get("src_hash")})
    core.save_json(marker, out, indent=1)
    if edit and edit.get("close_review"):          # 这一节的清单落盘：本人回复「N 还没」「都对」对得上是哪一次推送的哪一节
        try:
            _cr().write_record(edit["close_review"], day, mode, mid if mid != "none" else "")
        except Exception as e:  # noqa: BLE001
            log(f"待确认关账的清单没写成（发布已成功，回复「N 还没」要等下次）：{type(e).__name__}: {e}")
    log((("飞书已推送" if push_name() == "飞书" else "推送已发出") + f"（消息 {mid}），标记 {marker}") if mid != "none" else f"notify.kind=none：消息没有发（只记了日志），这一轮照常算发布完成，标记 {marker}")
    if edit:                  # 账本只在正式发布成功后才改
        try:
            with L.file_lock():       # 发布期间本人在网页上标的（tl/serve.py）别被这次写回覆盖：写之前补回
                if use_matters:
                    current = L.load()
                    if current != led_before:
                        MA.refresh(edit, current, day)
                        led_after, led_changes = ledger_plan(current, edit, day, mode, rc_doc)
                led_after, n_web = L.reapply_web(led_after, L.web_tag_records())
                if trim.get("agent_reported"):          # 这次飞书里写过的已备好、没办成，记上已报告，下次不重复写
                    A.mark_reported(led_after, trim["agent_reported"], day, mode)
                L.save(led_after)
                for c in led_changes:          # 自动关掉的，记进网页标签记录：网页上点「撤销」走原来的撤销
                    if c.get("auto_close"):
                        L.append_web_tag(c["auto_close"])
                try:
                    from skel import voice_cmd as VC
                    by_id_after = {x.get("id"): x for x in led_after.get("items") or []}
                    for c in led_changes:
                        if c.get("op") != "add":
                            continue
                        it = by_id_after.get(c.get("id"))
                        cid = (it or {}).get("voice_cmd_id") or ((it or {}).get("action") or {}).get("cmd_id")
                        if cid:
                            VC.record_verdict(cid, day=day, status="accepted", by_round=f"{'中午' if mode == 'noon' else '凌晨'}整理",
                                              todo_id=it.get("id", ""), task=it.get("text", ""), quote=(it.get("origin") or {}).get("quote", ""))
                except Exception:  # noqa: BLE001
                    pass
            log(f"账本已更新：{L.store_path()}（{len(led_changes)} 处变更，共 {len(led_after['items'])} 条" + (f"；补回发布期间网页上的标签 {n_web} 条" if n_web else "") + "）")
        except Exception as e:  # noqa: BLE001  发布已经成功，账本写失败只记日志
            log(f"账本写失败（发布已成功）：{type(e).__name__}: {e}")
        if trim.get("dream_reported"):          # 飞书里写过的「账本核对」，记上已报告，下次不重复写
            try:
                _ld().mark_reported(trim["dream_reported"])
            except Exception as e:  # noqa: BLE001
                log(f"账本核对记已报告失败（发布已成功）：{type(e).__name__}: {e}")
    return out


def main():
    ap = argparse.ArgumentParser(description="把理解骨架的成稿发布：重建时间线和网页、写知识库日页（night）、推飞书")
    ap.add_argument("day", help="日期 YYYY-MM-DD")
    ap.add_argument("--mode", choices=["noon", "night"], required=True)
    ap.add_argument("--dry-run", action="store_true", help="不发飞书、不写正式知识库页、不写标记；产物写到 理解/<日期>/07_publish_dryrun/")
    ap.add_argument("--force", action="store_true", help="发布过了也重发；成稿模式和 --mode 不符也发")
    ap.add_argument("--problem", action="append", default=[], help="要写进飞书「⚠️」行的话（可多次），run_understand.py 用来带上拉取、转写的问题")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔：edit,learn），不改文件")
    a = ap.parse_args()
    features.set_cli(a.features)
    try:
        publish(a.day, a.mode, a.dry_run, a.force, a.problem)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        if isinstance(e, SystemExit) and e.code in (0, None):
            raise
        log(f"发布失败：{type(e).__name__}: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
