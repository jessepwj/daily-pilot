#!/usr/bin/env python3
"""agent_todo：AI 替本人把待办办掉（2026-10-20 加，开关 skel/features.json 的 agent_todo；要和 judge、edit 一起开）。

本人 10-20 定：待办不只是告诉他，要真的被办掉。每条待办分清谁来办；AI 能办的先办好；对外发出去的要本人审过（点同意）再发；
项目和应用的上线发布、钱（借钱付款转账）、对别人的承诺、账号安全，AI 只准备、不动手。做成通用的，不只「过几天发一条微信跟进」这一种。

  python3 skel/agent_todo.py list [--day 日期] [--json]
      列出：① AI 该做、还没做的不对外事项（编号、哪件待办、kind 和参数、建议用什么模型的子智能体）；② 对外的、在等本人同意的；③ 已同意、等到期由 dispatch 发的。
      负责这一轮的会话（「个人记录整理」）每轮发布后跑一次：① 里每条起一个子智能体去办（查资料和简单起草 haiku，要判断的起草和准备 sonnet），
      子智能体做完自己检查、满意了再交，交时附上查了什么和证据。
  python3 skel/agent_todo.py done <编号> --file 结果文件 [--summary "一句话"] [--keep-open]
      把结果挂到账本条目上（字段 prepared：kind、summary、file、at；history 记一笔），结果文件复制到 <理解目录>/_agent_todo/<编号>.md。
      查资料办完这件事就了结了（status 变 done）；起草、准备办完，本人还要审、要用，条目还给本人继续挂着（owner 去掉）；--keep-open 让查资料也不关。
  python3 skel/agent_todo.py fail <编号> --note "原因"
      没办成：条目还给本人，记 agent_fail 和 history；同一件事失败 2 次以后研判再交给 AI 也不接（MAX_FAILS）。
  python3 skel/agent_todo.py fast-send [--dry-run]
      本人在网页点「同意建议」后 tl/serve.py 在后台起它（对外发消息的建议、不涉及钱承诺账号、不在 00:00–08:00 才起）：只处理表态（learn.run_votes，不调模型）把同意了的排成 owner=AI 的待办，
      再把到期的交出去（dispatch）。夜里点的同意留到早上：08:33 的 dispatch 开头会先处理表态。飞书回「N 同意」的照旧在下一次学反馈时处理。

「谁来办」的字段在研判里（skel/judge.py）：owner = 本人 | AI | 对方 | 无；ai_action 是通用的几类（norm_action 规整）：
  不对外、AI 直接做   查资料 {question, scope}　起草 {what, for_whom, brief}　准备 {what}　提醒 {when, text}
  对外、本人同意才做  发消息 {to, channel（默认微信）, when, message, skip_if}（旧数据里的 kind=微信跟进 照常认，等于发消息 + 微信）
硬规则写在代码里，不靠模型自觉：涉及钱、承诺、账号安全、发布或上线项目和应用、删除的，只允许 起草 / 准备 / 查资料 / 提醒，不允许 发消息（norm_action 的 risky 参数），
研判再标 owner_decides；不认识的 kind 丢掉。对外的发出去之前一定是本人点了同意：网页「同意建议」、飞书回「N 同意」，由 skel/learn.py 排成 owner=AI 的账本待办，再由 skel/dispatch.py 派发。

账本里的样子（owner=AI 的条目）：owner、kind、action{kind, 参数…, model}、owner_decides、judge_id（研判里的编号）；办完加 prepared{kind, summary, file, at, reported}。
提醒由脚本自己办（land 时直接写条目的 remind_on，prepared 也一并写上），不用子智能体。
"""
import argparse
import copy
import datetime as dt
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import ledger as L  # noqa: E402
from skel import registry as R  # noqa: E402
from tl import core  # noqa: E402

DIRECT = L.AGENT_DIRECT                     # 不对外、AI 直接做
OUTBOUND = ("发消息",)                      # 对外，本人同意才做
LEGACY_OUT = "微信跟进"                     # 旧数据里的叫法 = 发消息 + 微信
OUT_KINDS = OUTBOUND + (LEGACY_OUT,)
KINDS = DIRECT + OUTBOUND
OWNERS = ("本人", "AI", "对方", "无")
LEDGER_REF = re.compile(r"(?<![A-Za-z0-9])L\d{8}-\d+(?!\d)")    # 出处文字里引用的账本编号，如「账本 L20261030-05」
MAX_FAILS = 2                               # 同一件事 AI 办失败这么多次，研判再交给 AI 也不接
BOARD_DAYS = 3                              # 「AI 替你办」里已备好、没办成的留几天
RELEASE_RE = re.compile(r"发布|发版|上线|部署|上架|提交审核|推送到生产|删除|删掉|清空|卸载|下架")        # 项目和应用的上线发布、删除：AI 只准备、不动手（和 judge.OWNER_RE 的钱、承诺、账号合起来用）
HARD_MODEL = re.compile(r"方案|对比|权衡|策略|谈判|报价|合同|复杂|取舍|风险|评估")                       # 起草里带这些词的要判断，用 sonnet
SIMPLE_DRAFT = 80                           # 起草的说明超过这么多字算要判断的
FEISHU_RE = re.compile(r"飞书|feishu|lark", re.I)                               # 渠道写的是飞书
SELF_TO = ("本人", "我", "自己", "我自己")                                         # 收件人是本人自己
INTERNAL_RE = re.compile(r"同事|员工|合伙人|同在公司|公司内|同公司|团队成员")        # 名册 relation 里这样写的，当公司内的人（飞书发得到）


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def s(x):
    return str(x if x is not None else "").strip()


def is_out(kind):
    return s(kind) in OUT_KINDS


def is_direct(kind):
    return s(kind) in DIRECT


# ---------------------------------------------------------------- 规整 ai_action
def _date_after(d, day):
    """YYYY-MM-DD 且晚于 day 才算有效日期；否则返回空串。"""
    d = s(d)
    try:
        ok = dt.date.fromisoformat(d) > dt.date.fromisoformat(day)
    except ValueError:
        return ""
    return d if ok else ""


def _is_owner(to):
    """收件人是本人自己？（本人、我、自己，或名册里 kind=self 的名字、别名，或配置里的本人姓名。）"""
    to = s(to)
    if to in SELF_TO:
        return True
    try:
        import prconfig
        if to == s(prconfig.owner_name()):
            return True
    except Exception:  # noqa: BLE001  没配置本人姓名不影响判断
        pass
    m = R.load().find(to)
    return m["status"] == "ok" and (m["person"] or {}).get("kind") == "self"


def channel_problem(to, channel):
    """渠道选对了吗（2026-10-21）：飞书只发得到本人和公司内的人，公司外的人走平时聊天的渠道（多半是微信）。
    10-20 研判把「到时候你就直接给我发飞书提醒我」读成了「到时候发飞书提醒他」（他是合买群里的海外同学，平时在微信聊）。
    渠道是飞书、收件人不是本人、名册里也查不到是公司内的人（relation 里没有同事 / 员工 / 合伙人 / 同在公司……）→ 返回原因；没问题返回空串。
    名册没有这个人的也拦：飞书发不到不认识的人，宁可退回成本人自己处理。"""
    if not FEISHU_RE.search(s(channel)) or _is_owner(to):
        return ""
    m = R.load().find(s(to))
    p = m["person"] if m["status"] == "ok" else None
    if p is not None and INTERNAL_RE.search(s(p.get("relation"))):
        return ""
    who = f"名册里的「{p['name']}」（{s(p.get('relation'))[:30]}）" if p is not None else f"「{s(to)}」（名册里认不出是公司内的人）"
    return f"飞书只发得到本人和公司内的人，{who}不是；公司外的人走平时聊天的渠道（多半是微信）"


def norm_action(raw, day, risky=False, notes=None):
    """模型给的 ai_action → 规整后的 dict；不认识的 kind、缺必要参数、违反硬规则的返回 None。
    risky：这件事涉及钱、承诺、账号安全、发布或上线项目和应用、删除（judge 判断）：发消息不允许，其余三类可以（只准备、不动手）。
    kind=微信跟进 是旧叫法，规整成 发消息 + 微信。发消息的渠道是飞书、收件人却不是本人也不是公司内的人：丢掉（channel_problem），原因追加进 notes（给了 list 才记）。"""
    if not isinstance(raw, dict):
        return None
    kind = s(raw.get("kind"))
    legacy = kind == LEGACY_OUT
    if legacy:
        kind = "发消息"
    if kind not in KINDS:
        return None
    if kind == "发消息":
        if risky:
            return None
        to, msg, when = s(raw.get("to")), s(raw.get("message")), _date_after(raw.get("when"), day)
        if not (to and msg and when):
            return None
        bad = channel_problem(to, raw.get("channel"))
        if bad:
            if notes is not None:
                notes.append(bad)
            return None
        return {"kind": "发消息", "to": to, "channel": s(raw.get("channel")) or "微信", "when": when, "message": msg, "skip_if": s(raw.get("skip_if"))}
    if kind == "查资料":
        q = s(raw.get("question"))
        return {"kind": kind, "question": q, "scope": s(raw.get("scope"))} if q else None
    if kind == "起草":
        what = s(raw.get("what"))
        return {"kind": kind, "what": what, "for_whom": s(raw.get("for_whom")), "brief": s(raw.get("brief"))} if what else None
    if kind == "准备":
        what = s(raw.get("what"))
        return {"kind": kind, "what": what} if what else None
    when, text = _date_after(raw.get("when"), day), s(raw.get("text"))          # 提醒
    return {"kind": kind, "when": when, "text": text} if when and text else None


def detail(act):
    """做法的内容，不带「起草：」这类开头（已经在别处写了做法的名字时用，免得「AI 在办（起草）：起草：…」）。"""
    k = s(act.get("kind"))
    if k == "查资料":
        return f"{act.get('question', '')}" + (f"（范围：{act['scope']}）" if act.get("scope") else "")
    if k == "起草":
        return f"{act.get('what', '')}" + (f"（给{act['for_whom']}）" if act.get("for_whom") else "")
    if k in ("准备", "代办", "语音指令"):
        return s(act.get("what"))
    return describe(act)


def describe(act):
    """一句话说清 AI 要做什么（给 advice.do 补位、给 list 和网页、飞书用）。"""
    k = s(act.get("kind"))
    if k in OUT_KINDS:
        return f"给{act.get('to', '')}发{act.get('channel') or '微信'}：{act.get('message', '')}（{act.get('when', '')}）"
    if k in ("查资料", "起草", "准备", "代办", "语音指令"):
        return f"{k}：{detail(act)}"
    if k == "提醒":
        return f"{act.get('when', '')} 提醒你：{act.get('text', '')}"
    return k


def model_for(act, owner_decides=False):
    """建议起什么模型的子智能体：查资料和简单起草 haiku，要判断的起草（涉及钱、承诺这类，或说明长、带方案对比这类词）和准备、代办、语音指令 sonnet；提醒脚本自己办。"""
    k = s(act.get("kind"))
    if k == "查资料":
        return "haiku"
    if k == "起草":
        text = s(act.get("what")) + s(act.get("brief"))
        return "sonnet" if owner_decides or len(text) > SIMPLE_DRAFT or HARD_MODEL.search(text) else "haiku"
    if k in ("准备", "代办", "语音指令"):
        return "sonnet"
    return ""


# ---------------------------------------------------------------- 落进账本（publish 在 plan_update 之后调）
def _hist(item, day, mode, change, note):
    item.setdefault("history", []).append({"day": day, "mode": mode, "change": change, "note": note, "status": item.get("status", "open")})


def _find_carrier(items, row, day):
    """这条研判对应的账本条目：先按账本编号，再按文字找最像的还开着的（防止同一件事一天一条）；找不到返回 None。"""
    by_id = {x["id"]: x for x in items}
    for lid in (row.get("ledger_id"), row.get("id")):
        if lid and lid in by_id:
            return by_id[lid]
    best = max(((L.sim(row.get("text", ""), x.get("text", "")), x) for x in items if x.get("status") in L.OPEN and str(x.get("since", "")) <= day), default=(0, None), key=lambda p: p[0])
    if best[0] >= L.SIM_NEW:
        return best[1]
    # 提醒日没到、页面上隐藏的挂着的条目放宽认（10-20：研判新建的 L20261020-11 和 L20261019-14 是同一件事，相似 0.73 没到 0.75，重复建了条）
    act = row.get("action") or {}
    return L.find_hidden_dup(items, row.get("text", ""), day, remind_on=s(act.get("when")) if s(act.get("kind")) == "提醒" else "", who=s(row.get("who")))


def link_rows(edit, changes):
    """把研判交给 AI 的事项（edit["agent"]）和 plan_update 刚给放出的待办建/碰的账本条目连起来，返回补好 ledger_id 的 agent 行（不改传进来的）。
    为什么要：研判读的是成稿里的待办文字，综合（edit）之后常把那句话改写了；land 只按账本编号和文字相似度找条目，文字对不上就另建一条，
    同一件事在账本里有两条（10-21 真模型验收：网页点「已办」只关掉一条，另一条的提醒还在）。edit["todos"][i]["judge"]["id"] 和 agent 行的 id 是同一个研判编号，
    plan_update 的变更里有 todo_idx（这条账本条目对应第几个待办），两头一接就知道 agent 行该挂在哪条账本条目上。"""
    todos = edit.get("todos") or []
    by_judge = {}
    for c in changes or []:
        ti = c.get("todo_idx")
        if c.get("id") and isinstance(ti, int) and 0 <= ti < len(todos):
            jid = (todos[ti].get("judge") or {}).get("id")
            if jid:
                by_judge.setdefault(jid, c["id"])
    matter_ids = {}
    for t in todos:                     # 待办出处里写着账本编号（「账本 L…」）也算连上：10-30 出处写了 L20261030-05，文字相似只有 0.47，又建了一条重复的
        jid = (t.get("judge") or {}).get("id")
        if jid and (t.get("matter_key") or t.get("matter_link_id") or t.get("matter_exclude_id")):
            # 新轮须等普通待办路径落账，不能让代办绕过建条把关。
            matter_ids[jid] = by_judge.get(jid) or t.get("ledger_id")
            continue
        if jid and jid not in by_judge:
            m = LEDGER_REF.search(f"{t.get('ledger_id') or ''} {t.get('src') or ''}")
            if m:
                by_judge[jid] = m.group(0)
    out = []
    for r in edit.get("agent") or []:
        if r.get("id") in matter_ids:
            lid = matter_ids[r["id"]]
            if lid:
                out.append(dict(r, ledger_id=lid))
            continue
        lid = by_judge.get(r.get("id") or "")
        out.append(dict(r, ledger_id=lid) if lid and not r.get("ledger_id") else r)
    return out


def land(ledger, rows, day, mode):
    """研判交给 AI 的不对外事项（rows = 05b 的 agent，judge.attach 生成）落成账本里能被 list 找到的条目。纯函数：返回 (新账本, 变更列表)，不写盘。
    - 对外的（发消息）不落：等本人点同意，由 learn 排成 owner=AI 的待办；
    - 候选待办（C 开头）没有账本条目就新建一条，有就直接挂；已有账本条目（L 开头）直接挂；
    - 已经办过同一类（prepared）、已经交给 AI 同样的做法、同一件事 AI 已经失败 MAX_FAILS 次的，不再交；
    - 提醒由脚本自己办：写条目的 remind_on，prepared 一并写上，不用子智能体。"""
    new = copy.deepcopy(ledger)
    items, changes = new["items"], []
    for row in rows:
        act = row.get("action") or {}
        if not act or is_out(act.get("kind")):
            continue
        item = _find_carrier(items, row, day)
        created = item is None
        if created:
            item = {"id": L._new_id(items, day), "text": row.get("text", ""), "who": row.get("who") or "本人", "since": day, "status": "open", "thread": "AI 代办",
                    "last_reported": "", "last_checked": f"{day} {mode}", "source": "judge", "history": []}
            items.append(item)
        elif item.get("status") not in L.OPEN or int(item.get("agent_fails") or 0) >= MAX_FAILS:
            continue
        if (item.get("prepared") or {}).get("kind") == act["kind"] or (item.get("owner") == "AI" and (item.get("action") or {}).get("kind") == act["kind"] and not created):
            continue
        act = dict(act)
        if act["kind"] == "提醒":
            item["remind_on"] = act["when"]
            item["prepared"] = {"kind": "提醒", "summary": f"已设提醒：{act['when']} 提醒你「{act['text']}」", "file": "", "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _hist(item, day, "agent", "progress", f"研判交给 AI：{describe(act)}（脚本已设好提醒日）")
        else:
            act["model"] = model_for(act, bool(row.get("owner_decides")))
            item.update(owner="AI", kind=act["kind"], action=act, owner_decides=bool(row.get("owner_decides")), judge_id=row.get("id", ""))
            _hist(item, day, "agent", "progress", f"研判交给 AI：{describe(act)}")
        if created:
            item["history"].insert(0, {"day": day, "mode": "agent", "change": "new", "note": "研判里的事项交给 AI 办", "status": "open"})
        changes.append({"op": "agent", "id": item["id"], "text": item["text"], "change": "new" if created else "progress", "status_after": item["status"],
                        "why": f"研判 {row.get('id', '')} 交给 AI：{describe(act)}"})
    return new, changes


def mark_reported(ledger, ids, day, mode):
    """这次飞书里写过的「已备好」「没办成」（账本编号 ids）记上已报告，下一次不重复写。原地改，返回改了几条。"""
    n = 0
    for x in ledger.get("items", []):
        if x.get("id") not in ids:
            continue
        for key in ("prepared", "agent_fail"):
            p = x.get(key)
            if isinstance(p, dict) and not p.get("reported"):
                p["reported"] = f"{day} {mode}"
                n += 1
    return n


# ---------------------------------------------------------------- 「AI 替你办」的内容（飞书、知识库日页用）
def _recent(stamp, day, n=BOARD_DAYS):
    """办好 / 没办成的时间在 day 之前 n 天以内才算近；晚于 day 的（凌晨那轮整理的是昨天，办完的戳是今天）也算近。"""
    d = s(stamp)[:10]
    return bool(d) and L.days_between(d, day) <= n


def board(ledger, rows, day, only_new=True):
    """「AI 替你办」要写的几行。返回 [{state, text, kind, summary, row, ledger_id, ...}]，顺序：等你同意、已备好、没办成、在办、已设提醒。
    rows：这一轮 05b 的 agent（研判交给 AI 的事项，含对外的）；账本里已备好、没办成的是前几轮留下的，only_new 为真时只给还没报告过的。
      等你同意  对外的（发消息）：写清发给谁、发什么，点同意就发
      在办      不对外、这一轮刚交给 AI 的（账本里已有 prepared 的算已备好）；提醒由脚本落账本时直接设好，写成「已设提醒」
      已备好    账本条目上有 prepared（最近 BOARD_DAYS 天，只留没报告过的）
      没办成    账本条目上有 agent_fail（同上）"""
    by_id = {x["id"]: x for x in ledger.get("items", [])}
    out, seen = [], set()
    for row in rows or []:
        act = row.get("action") or {}
        if is_out(act.get("kind")):
            out.append({"state": "等你同意", "text": row.get("text", ""), "kind": "发消息", "action": act, "row": row})
            continue
        item = _find_carrier(list(by_id.values()), row, day)
        if item is not None:
            seen.add(item["id"])
        if item is not None and item.get("prepared"):
            continue                    # 下面按「已备好」写
        if act.get("kind") == "提醒":     # 提醒由脚本落账本时直接设好，不是「在办」
            out.append({"state": "已设提醒", "text": row.get("text", ""), "kind": "提醒", "action": act, "row": row, "summary": f"{s(act.get('when'))[5:]} 提醒你：{act.get('text', '')}",
                        "ledger_id": item["id"] if item else ""})
            continue
        out.append({"state": "在办", "text": row.get("text", ""), "kind": act.get("kind", ""), "action": act, "row": row, "ledger_id": item["id"] if item else ""})
    for x in by_id.values():
        if x.get("status") == "dropped":
            continue                    # 本人已经说不做了（学反馈关掉的），备好的东西不再报，免得像又在问他（10-20 数据库密码那条）
        p = x.get("prepared")
        if isinstance(p, dict) and _recent(p.get("at"), day) and not (only_new and p.get("reported")):
            out.append({"state": "已备好", "text": x.get("text", ""), "kind": p.get("kind", ""), "summary": p.get("summary", ""), "ledger_id": x["id"], "file": p.get("file", "")})
        f = x.get("agent_fail")
        if isinstance(f, dict) and _recent(f.get("at"), day) and not (only_new and f.get("reported")):
            out.append({"state": "没办成", "text": x.get("text", ""), "kind": (x.get("action") or {}).get("kind", ""), "summary": f.get("note", ""), "ledger_id": x["id"]})
    order = {"等你同意": 0, "已备好": 1, "没办成": 2, "在办": 3, "已设提醒": 4}
    return sorted(out, key=lambda r: order.get(r["state"], 9))


# ---------------------------------------------------------------- 命令行：list / done / fail
def agent_dir():
    return os.path.join(core.understand_root(), "_agent_todo")


def pending_direct(ledger):
    """AI 该做、还没做的不对外事项：owner=AI、做法是不对外的、没有 prepared。"""
    return [x for x in ledger.get("items", []) if x.get("owner") == "AI" and x.get("status") in L.OPEN and is_direct((x.get("action") or {}).get("kind")) and not x.get("prepared")]


def approved_out(ledger):
    """本人已同意、等到期由 dispatch 发的对外事项。"""
    return [x for x in ledger.get("items", []) if x.get("owner") == "AI" and x.get("status") in L.OPEN and is_out((x.get("action") or {}).get("kind"))]


def voted_ids(day):
    """这一天研判编号里本人已经表过态（同意 / 不同意）的：网页点的和飞书回的都算（读 answers.jsonl，同 learn.vote_items）。"""
    from skel import learn as LN
    ids = set()
    try:
        recs = LN.answers()
    except Exception:  # noqa: BLE001
        return ids
    for a in recs:
        for _, it in LN.vote_items(a)[0]:
            if it.get("judge_id") and str(a.get("day") or "")[:10] == day:
                ids.add(it["judge_id"])
    return ids


def latest_day(ledger_day=None):
    """默认看哪天的 05b：今天的有就用今天的，没有用昨天的（凌晨那轮整理的是昨天）。"""
    today = dt.date.today()
    for k in (0, 1):
        d = (today - dt.timedelta(days=k)).isoformat()
        if os.path.exists(os.path.join(core.understand_root(), d, "05b_综合.json")):
            return d
    return today.isoformat()


def awaiting(day):
    """这一天 05b 里对外、本人还没表态的事项。"""
    ed = core.load_json(os.path.join(core.understand_root(), day, "05b_综合.json"), {}) or {}
    voted = voted_ids(day)
    return [r for r in ed.get("agent") or [] if isinstance(r, dict) and is_out((r.get("action") or {}).get("kind")) and r.get("id") not in voted]


# ---------------------------------------------------------------- 点同意后的快路径（tl/serve.py 调）
QUIET = (0, 8)                 # 这几个小时不起快路径（本人在睡；对方也不该半夜收到消息），留到早上


def advice_for(day, judge_id):
    """理解/<day>/05a_研判.json 里这条（judge_id）的 advice；找不到返回 {}（同 learn.judge_advice，serve 不用为此 import 学反馈）。"""
    doc = core.load_json(os.path.join(core.understand_root(), str(day), "05a_研判.json"), {}) or {}
    for it in doc.get("items") or []:
        if isinstance(it, dict) and it.get("id") == judge_id:
            return it.get("advice") if isinstance(it.get("advice"), dict) else {}
    return {}


def fast_ok(adv, verdict="", hour=None):
    """网页点了「同意建议」之后能不能马上排上、派发：建议的 ai_action 是对外发消息（发消息 / 微信跟进）、不是 owner_decides（钱、承诺、账号、发布上线、删除）、
    本人没把判断写成建议拒绝、现在不在 00:00–08:00。不满足的照旧由下一次学反馈（或早上 08:33 的 dispatch）处理。"""
    ac = adv.get("ai_action") if isinstance(adv, dict) and isinstance(adv.get("ai_action"), dict) else None
    hour = time.localtime().tm_hour if hour is None else hour
    if not ac or not is_out(ac.get("kind")) or adv.get("owner_decides") or verdict == "建议拒绝":
        return False
    return not (QUIET[0] <= hour < QUIET[1])


def fast_send(dry=False):
    """快路径本体（后台进程跑）：只处理表态 → 转成 owner=AI 的代办 → 把到期的交出去。"""
    from skel import dispatch as D
    from skel import learn as LN
    v = LN.run_votes(dry_run=dry)
    r = D.send_relays(dry)
    h = D.hand_over(dry)
    return {"votes": (v or {}).get("votes", 0), "tasks": len((v or {}).get("tasks") or []), "relays": r, "actions": h}


def collect(day):
    led = L.load()
    pend = []
    for x in pending_direct(led):
        a = x.get("action") or {}
        pend.append({"id": x["id"], "text": x.get("text", ""), "who": x.get("who", ""), "kind": a.get("kind", ""), "args": {k: v for k, v in a.items() if k not in ("kind", "model")},
                     "model": a.get("model") or model_for(a, bool(x.get("owner_decides"))), "owner_decides": bool(x.get("owner_decides")), "judge_id": x.get("judge_id", ""),
                     "since": x.get("since", "")})
    wait = [{"id": r.get("id", ""), "text": r.get("text", ""), "action": r.get("action"), "ledger_id": r.get("ledger_id", "")} for r in awaiting(day)]
    appr = [{"id": x["id"], "text": x.get("text", ""), "action": x.get("action"), "remind_on": x.get("remind_on", "")} for x in approved_out(led)]
    return {"day": day, "pending": pend, "awaiting": wait, "approved": appr}


def render_list(doc):
    out = [f"【AI 代办】{doc['day']}"]
    out.append(f"一、AI 该做、还没做的（不对外）：{len(doc['pending'])} 条" + ("" if doc["pending"] else "（没有）"))
    for p in doc["pending"]:
        args = "；".join(f"{k}={v}" for k, v in p["args"].items() if v)
        out.append(f"  {p['id']}｜{p['kind']}｜建议 {p['model']} 子智能体｜{p['text']}")
        out.append(f"      参数：{args}" + ("　〔涉及钱、承诺、账号、上线发布或删除：只准备，不动手，不对外发〕" if p["owner_decides"] else ""))
        if p["kind"] == "代办":
            out.append("      〔本人亲口交给 AI 的，照他原话办：通知本人、公司内部的人（飞书）可以直接发，开头写明是 AI 助理代发；外部的人只备草稿等本人同意；不动钱，不替本人答应钱和新条件；不办发布、删除、账号安全〕")
        elif p["kind"] == "语音指令":
            out.append("      〔录音关键词明确派发的任务：先按需补查同时段上下文（录音/照片/手机/电脑记录），再由你按当前环境灵活安排执行——长任务或需后续交互的优先新开独立会话，简单一次性任务可直接派子智能体；涉及花钱/对外发/删除/账号/上线发布只准备不动手〕")
        out.append(f"      办完：python3 skel/agent_todo.py done {p['id']} --file 结果文件 --summary \"一句话\"　没办成：fail {p['id']} --note \"原因\"")
    out.append(f"二、对外的、在等本人同意：{len(doc['awaiting'])} 条" + ("（AI 不会自己发；本人在网页点「同意建议」或飞书回「N 同意」后才排上）" if doc["awaiting"] else "（没有）"))
    for r in doc["awaiting"]:
        out.append(f"  {r['id']}｜{r['text']}｜{describe(r.get('action') or {})}")
    out.append(f"三、已同意、等到期由 dispatch 发：{len(doc['approved'])} 条" + ("" if doc["approved"] else "（没有）"))
    for r in doc["approved"]:
        out.append(f"  {r['id']}｜{r['text']}｜{r['remind_on']}｜{describe(r.get('action') or {})}")
    return "\n".join(out)


def cmd_done(item_id, file, summary, keep_open=False):
    if not os.path.isfile(file):
        sys.exit(f"结果文件不在：{file}")
    with L.file_lock():
        led = L.load()
        x = L.find_item(led, item_id)
        if x is None or x.get("id") != item_id:
            sys.exit(f"账本里没有 {item_id}")
        kind = (x.get("action") or {}).get("kind") or x.get("kind") or ""
        os.makedirs(agent_dir(), exist_ok=True)
        dest = os.path.join(agent_dir(), f"{item_id}.md")
        if not (os.path.exists(dest) and os.path.samefile(file, dest)):   # 结果直接写在交付目录里时不用再拷（拷会报 SameFileError）
            shutil.copyfile(file, dest)
        today = time.strftime("%Y-%m-%d")
        summary = s(summary) or s(open(dest, encoding="utf-8").read())[:60]
        x["prepared"] = {"kind": kind, "summary": summary, "file": dest, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        x.pop("owner", None)                         # AI 的这一步办完了：起草、准备还要本人审、用，条目还给本人；查资料办完这件事就了结了
        # 例外：涉及钱、承诺、账号的（owner_decides）查完只是给本人的材料，事情本身（比如付款）还没办，条目照旧挂着（10-24 L20261022-02 查清报价后被连付款一起关掉）
        if kind == "查资料" and not keep_open and not x.get("owner_decides"):
            x["status"], x["closed"] = "done", today
        _hist(x, today, "agent", "done" if x["status"] == "done" else "progress", f"AI 办好了（{kind}）：{summary}")
        vc_id = x.get("voice_cmd_id") or (x.get("action") or {}).get("cmd_id")
        L.save(led)
    if vc_id:
        try:
            from skel import voice_cmd as VC
            VC.record_verdict(vc_id, day=x.get("since") or today, status="done", todo_id=item_id, task=x.get("text", ""), summary=summary)
        except Exception:  # noqa: BLE001
            pass
    print(f"{item_id} 已挂上结果：{summary}（{dest}）→ 状态 {x['status']}")


def cmd_fail(item_id, note):
    with L.file_lock():
        led = L.load()
        x = L.find_item(led, item_id)
        if x is None or x.get("id") != item_id:
            sys.exit(f"账本里没有 {item_id}")
        today = time.strftime("%Y-%m-%d")
        x["agent_fails"] = int(x.get("agent_fails") or 0) + 1
        x["agent_fail"] = {"note": s(note) or "没办成", "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        x.pop("owner", None)                         # 还给本人，别卡在 AI 那里
        _hist(x, today, "agent", "progress", f"AI 没办成：{x['agent_fail']['note']}")
        L.save(led)
    print(f"{item_id} 记为没办成（第 {x['agent_fails']} 次）：{x['agent_fail']['note']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI 替本人把待办办掉：列出该办的、挂上办好的结果、记没办成的")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("list", help="列出 AI 该做的、在等本人同意的")
    pl.add_argument("--day", help="看哪一天研判里对外的事项（默认今天，没有就昨天）")
    pl.add_argument("--json", action="store_true")
    pd = sub.add_parser("done", help="办好了：挂结果")
    pd.add_argument("id")
    pd.add_argument("--file", required=True, help="结果文件（复制到 理解/_agent_todo/<编号>.md）")
    pd.add_argument("--summary", default="", help="一句话结果，原样进本人的飞书和网页：写给本人看的大白话，不写文件名、内部代号")
    pd.add_argument("--keep-open", action="store_true", help="查资料办完也不关条目")
    px = sub.add_parser("fast-send", help="只处理表态，把同意了的对外消息排上并派发（serve 点同意后在后台起）")
    px.add_argument("--dry-run", action="store_true")
    pf = sub.add_parser("fail", help="没办成")
    pf.add_argument("id")
    pf.add_argument("--note", default="", help="原因")
    a = ap.parse_args(argv)
    core.need_disk()
    if a.cmd == "list":
        doc = collect(a.day or latest_day())
        print(json.dumps(doc, ensure_ascii=False, indent=1) if a.json else render_list(doc))
    elif a.cmd == "fast-send":
        print(json.dumps(fast_send(a.dry_run), ensure_ascii=False, indent=1))
    elif a.cmd == "done":
        cmd_done(a.id, a.file, a.summary, a.keep_open)
    else:
        cmd_fail(a.id, a.note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
