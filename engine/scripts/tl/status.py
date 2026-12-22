"""status：网页上「已办 / 已处理 / 已反馈」标记的数据（tl/serve.py 的 GET /api/status 用，2026-10-16 加）。

为什么要：本人 10-16 08:35 说「反馈在什么页面都要有；已经处理好、已经决定好的事要标记；我已经反馈了的事也要标记；我多补反馈可以，
但你不要显示得让我以为没反馈、你没收到没处理，这样会导致我重复反馈」。所以每个页面（日页、总览页、别的页）打开时都读这个接口，实时标出来，
不能只在发布时写死进 HTML（反馈常常在发布之后才交、才被 learn 读）。

接口给什么（build 的返回）：
  feedback  这个页面上相关的已交反馈（日页 = 在这一天的日页交的；总览页 = 在总览页交的；别的页同理），格式兼容旧的 /api/feedback，另带 page、state、result。
            会话里说的、飞书回复、别的页面交的不进这个列表（本人 10-17：日页只放这一页的反馈），它们在 elsewhere
  recent    这一页最近交的几条（同 feedback 的范围，只是最近 30 天、最多 RECENT_N 条），页面顶部「我的反馈」小条用：时间、在哪页交的、处理状态、处理结果（逐条写全）、原话
  elsewhere 别处来的反馈（会话里说的、飞书回复、别的页面交的）：日页 = 针对这一天的；总览页和别的页 = 最近 7 天的。页面上单列一块折叠着，免得丢信息又不混进这一页自己的反馈
  items     这个页面上的条目（pageitems 的编号，日页 = 决定/待办/问题，总览页 = 近几天的待办），每条带
              ledger_id  对上的账本条目
              st         账本状态徽标：已办 / 不用做了 / 在等谁 / 已安排（AI 去办、定了提醒日）；还要本人处理的没有
                         AI 代办（2026-10-20）：AI 在办（不对外的）/ AI 已备好（带 note=一句摘要，agent_text=结果全文，网页可展开）/ AI 没办成（note=原因）
              fb         本人反馈里指到它的标记 [{at, state processed|received, done_at, text}]
  tags      网页待办标签状态（和旧的 /api/feedback 一样）
  run       日页才有：这一天最近一次正式发布的「这次整理的问题」problems 和「没理解到的时段」missing_blocks（run_info，实时读 理解/<日>/07_published_*.json；没有就是 null）
一条反馈的状态：learn 读过（learned.jsonl 有这条）= 已处理，处理结果取自 理解/_learn/results/<ts>.json 里这条反馈对应的账本改动、当天事实、新待办、转告、常识、人物、规矩，一件一句完整的话（result_lines，不截断、不只报条数）；
没读过 = 已收到，下次整理处理。哪些条目被反馈指到：读过的，看 learn 结果里的账本改动（ledger_id）和当天事实里引的「页面待办『…』」；
没读过的没法知道指到哪几条（实测：10-15 20:24 那条交的反馈，原话和页面条目文字的重合度，14 条真被提到的里一条也分不出来，语音输入太口语），
所以不在条目上乱标，改成页面级提示（pending_page：这页有几条反馈已收到、等下次整理处理）加顶部「我的反馈」小条，免得本人以为没收到。
"""
import datetime as dt
import json
import os
import re
import time

from skel import ledger as L
from tl import core, pageitems

RECENT_DAYS = 30            # 「我的反馈」小条里往前看多少天
RECENT_N = 6                # 小条里最多几条
ELSE_DAYS = 7               # 总览页「别处来的反馈」往前看几天
ELSE_N = 20                 # 「别处来的反馈」最多几条
KEEP_PER_ITEM = 2           # 一个条目上最多挂几条反馈标记
SIM_FACT = 0.5              # 当天事实里引的页面条目文字，和页面条目这么像就算指到它
SIM_QUESTION = 0.6          # 回答里引的问题原文，和页面上的问题这么像就算答的是它
SKIP_TEXT = "只是应一声，没有要处理的"
PENDING_TEXT = "已收到，下次整理时处理"


# ---------------------------------------------------------------- 路径和读文件（函数而不是常量：测试时可以换 core.TL_ROOT）
def answers_path():
    return os.path.join(core.phone_base(os.environ.get("PHONE_ID", "main")), "reports", "answers.jsonl")


def learn_dir():
    return os.path.join(core.TL_ROOT, "理解", "_learn")


def learned_path():
    return os.path.join(learn_dir(), "learned.jsonl")


_cache = {}


def read_jsonl(p):
    """读 jsonl（文件没变就用上次读的：answers.jsonl 里每条反馈都带页面条目快照，越攒越大）。"""
    try:
        st = os.stat(p)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    hit = _cache.get(p)
    if hit and hit[0] == key:
        return hit[1]
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        return []
    _cache[p] = (key, out)
    return out


def load_result(rel):
    """learn 一次的完整结果（理解/_learn/results/<ts>.json）。读不到返回 {}。"""
    if not rel or ".." in str(rel):
        return {}
    p = os.path.join(learn_dir(), str(rel))
    try:
        st = os.stat(p)
        key = (st.st_mtime_ns, st.st_size)
        hit = _cache.get(p)
        if hit and hit[0] == key:
            return hit[1]
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    d = d if isinstance(d, dict) else {}
    _cache[p] = (key, d)
    return d


# ---------------------------------------------------------------- 小工具
def today_str():
    return time.strftime("%Y-%m-%d")


def short_at(ts, today=None):
    """'2026-10-16 08:31' 或 '2026-10-16T08:39:49' → 今天的写 '08:31'，别的日子写 '10-15 20:24'。认不出原样返回。"""
    ts = str(ts or "")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", ts)
    if not m:
        return md(ts) if re.match(r"^\d{4}-\d{2}-\d{2}$", ts) else ts
    d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return f"{m.group(4)}:{m.group(5)}" if d == (today or today_str()) else f"{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}"


def short(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n] + "…"


def md(day):
    day = str(day or "")
    return day[5:10] if re.match(r"^\d{4}-\d{2}-\d{2}", day) else day


# ---------------------------------------------------------------- 账本状态徽标
STATE_LABEL = {"done": "已办", "dropped": "不用做了"}


def ledger_state(item, today, learned_at=None):
    """账本条目 → 徽标 {id, status, label, tone, at, note}。还要本人处理的（open、没安排）返回 None。
    tone：done 已办 / drop 不用做了 / wait 在等谁 / sched 已安排（AI 去办、定了提醒日）。"""
    if not isinstance(item, dict):
        return None
    status, owner, remind = item.get("status"), item.get("owner", "本人"), str(item.get("remind_on") or "")
    prep = item.get("prepared") if isinstance(item.get("prepared"), dict) and item["prepared"].get("kind") != "提醒" else None        # AI 办好的结果（AI 代办，skel/agent_todo.py）；提醒是脚本设的提醒日，走下面「再提醒」
    fail = item.get("agent_fail") if isinstance(item.get("agent_fail"), dict) else None
    if status == "done":
        label, tone = ("AI 已备好" if prep else "已办"), "done"
    elif status == "dropped":
        label, tone = "不用做了", "drop"
    elif status == "waiting":
        who = str(item.get("who") or "").strip()
        label, tone = ("在等" + who) if who and who not in ("本人", "AI") else "还在等", "wait"
    elif status == "open" and owner == "AI":
        direct = (item.get("action") or {}).get("kind") in L.AGENT_DIRECT          # 不对外的 AI 马上办，没有日子
        label, tone = ("AI 在办" if direct else "AI 去办" + (f"（{md(remind)}）" if remind else "")), "sched"
    elif status == "open" and prep:
        label, tone = "AI 已备好", "sched"
    elif status == "open" and remind > today:
        label, tone = f"{md(remind)} 再提醒", "sched"
    elif status == "open" and fail:
        label, tone = "AI 没办成", "wait"
    else:
        return None
    hist = [h for h in (item.get("history") or []) if not (isinstance(h, dict) and h.get("mode") == "web" and h.get("change") in ("agree", "disagree"))]      # 对研判建议点的「同意 / 不同意」不算这条是怎么办的、什么时候办的
    last = hist[-1] if hist and isinstance(hist[-1], dict) else {}
    when = str(last.get("at") or "")
    if not when and last.get("source") and learned_at and learned_at.get(last["source"]):
        when = learned_at[last["source"]]
    if not when:
        when = str(item.get("closed") or last.get("day") or "")
    out = {"id": item.get("id", ""), "status": status, "label": label, "tone": tone, "at": short_at(when, today) if when and tone != "sched" else "",
           "note": re.sub(r"\s+", " ", str(last.get("note") or "")).strip(), "by": "web" if last.get("mode") == "web" else ("learn" if last.get("mode") == "learn" else "")}
    if prep:          # AI 办好的：一句摘要当备注，全文（结果文件）网页上可展开看
        out["note"] = re.sub(r"\s+", " ", str(prep.get("summary") or "")).strip()
        out["agent_text"] = prepared_text(prep)
    elif fail and label == "AI 没办成":
        out["note"] = re.sub(r"\s+", " ", str(fail.get("note") or "")).strip()
    return out


AGENT_TEXT_MAX = 20000


def prepared_text(prep):
    """AI 办好的结果文件（理解/_agent_todo/<编号>.md）的全文，最多 AGENT_TEXT_MAX 字；只读那个目录里的文件，读不到返回空串。"""
    root = os.path.abspath(os.path.join(core.understand_root(), "_agent_todo")) + os.sep
    p = os.path.abspath(str(prep.get("file") or ""))
    if not prep.get("file") or not p.startswith(root):
        return ""
    try:
        txt = open(p, encoding="utf-8").read()
    except OSError:
        return ""
    return txt if len(txt) <= AGENT_TEXT_MAX else txt[:AGENT_TEXT_MAX].rstrip() + "\n（太长，后面的在结果文件里）"


# ---------------------------------------------------------------- 反馈：learn 读过没有、读出了什么
def learned_map():
    """message_id → learned.jsonl 里最后一条记录（读过的，包括只是应一声而跳过的）。"""
    out = {}
    for r in read_jsonl(learned_path()):
        if r.get("message_id"):
            out[r["message_id"]] = r
    return out


def outcome(a, lrow):
    """learn 读这条反馈得到的东西：账本改动、当天事实、新待办、转告、常识、人物、规矩、和旧记录对不上的地方（都按 source = 这条的编号挑出来）。
    常识、规矩、新待办、转告取「真落了盘的」（applied），重复没加的不算；人物取 result 里的，再看 people_changes 里有没有这个值（没有 = 原来就有）。"""
    mid = a.get("message_id")
    res = load_result(lrow.get("result")) if lrow else {}
    r, ap = res.get("result") or {}, res.get("applied") or {}

    def pick(lst):
        return [x for x in (lst if isinstance(lst, list) else []) if isinstance(x, dict) and x.get("source") == mid]
    ledger = pick(ap.get("ledger_changes"))
    asked = {x.get("ledger_id"): x for x in pick(r.get("ledger"))}
    for c in ledger:                        # applied 里没有 who（在等谁），从 learn 给的原条目补上
        if not c.get("who") and asked.get(c.get("ledger_id"), {}).get("who"):
            c["who"] = asked[c["ledger_id"]]["who"]
    pch = [x for x in ap.get("people_changes") or [] if isinstance(x, str)]
    people = [x for x in pick(r.get("people")) if x.get("value") and any(str(x["value"])[:20] in s for s in pch)]
    return {"ledger": ledger, "unmatched": pick(ap.get("ledger_unmatched")), "facts": pick(r.get("day_facts")),
            "tasks": pick(ap.get("tasks_added")), "relay": pick(ap.get("relay_queued")), "priors": pick(ap.get("priors_added")),
            "people": people, "rules": pick(ap.get("rules_added")), "conflicts": pick(ap.get("conflicts")), "counts": (lrow or {}).get("counts") or {}}


CHANGE_TXT = {"done": "改成已办", "dropped": "改成不用做了", "waiting": "改成在等", "progress": "记了一笔进展"}
PEOPLE_FIELD = {"aliases": "别名", "notes": "备注", "job": "职业", "workplace": "上班的地方", "relation": "和本人的关系", "scenes": "常见场合",
                "role": "身份", "company": "公司", "phone": "电话", "wechat": "微信名"}


def _end(s):
    """一句话收尾：去掉末尾的标点再补一个句号。"""
    s = re.sub(r"\s+", " ", str(s or "")).strip().rstrip("。；;，, ")
    return s + "。" if s else ""


def outcome_lines(oc):
    """处理结果，一件一句完整的话：哪件事改成什么、为什么，记下的事实、常识、人物、规矩写出原文。
    本人 10-16：「你想要缩减我同意，但是至少是一个完整的话、完整的说明，不能是这种省略的，我有时候忘记了就看不懂」——
    所以不用「…」截断，也不只报「记下 1 条当天事实」这种条数（过几天回来看，想不起是哪条）。"""
    out = []
    for c in sorted(oc["ledger"], key=lambda c: c.get("change") == "progress"):
        ch = c.get("change")
        lab = CHANGE_TXT.get(ch, "有变动") + (c.get("who") or "" if ch == "waiting" else "")
        out.append(_end(f"待办「{_end(c.get('text')).rstrip('。')}」{lab}" + (f"：{c['note']}" if c.get("note") else "")))
    for t in oc["tasks"]:
        who = "AI 去办" if (t.get("owner") or t.get("who")) == "AI" else "你要做的"
        out.append(_end(f"新记一件待办（{who}" + (f"，{md(t['remind_on'])} 提醒" if t.get("remind_on") else "") + f"）：{t.get('text')}"))
    for x in oc["relay"]:
        out.append(_end(f"转告给「{x.get('to')}」会话：{x.get('message')}"))
    for x in oc["unmatched"]:
        out.append(_end(f"你说的「{_end(x.get('text')).rstrip('。')}」在账本里没找到对应的事，没改" + (f"（你说的是：{x['note']}）" if x.get("note") else "")))
    led_txt = [c.get("text") or "" for c in oc["ledger"]]
    for f in oc["facts"]:
        seg, _ = quoted(f.get("text"))
        if seg and any(L.sim(seg, t) >= SIM_FACT for t in led_txt):       # 说的就是上面改了的那件待办，不重复写
            continue
        out.append(_end(f"记下 {md(f.get('day'))} 的事：{f.get('text')}" if f.get("day") else f"记下一件事：{f.get('text')}"))
    for x in oc["priors"]:
        out.append(_end(f"记住一条常识：{x.get('text')}"))
    for x in oc["people"]:
        lab = PEOPLE_FIELD.get(x.get("field"), x.get("field") or "资料")
        out.append(_end(f"人物卡「{x.get('name')}」的{lab}加上：{x.get('value')}"))
    for x in oc["rules"]:
        out.append(_end(f"以后照这条做：{x.get('rule')}"))
    for x in oc["conflicts"]:              # learn 记的「和原来对不上 / 拿不准、请核对」；原来那半写的是账本编号的，本人看不懂，不带
        old = _end(x.get("existing")).rstrip("。")
        out.append(_end(f"顺带说明：{_end(x.get('new')).rstrip('。')}" + (f"（原来记的是：{old}）" if old and not re.search(r"L\d{8}-\d{2}", old) else "")))
    return out


def outcome_line(oc):
    """处理结果的全文（一行一件，接口里 result 字段）；读过但什么都没改的写一句。"""
    return "\n".join(outcome_lines(oc)) or "读过了：说的内容之前已经记下了，这次没有要再改的。"


def page_label(page, day):
    t = (page or {}).get("type") or "day"
    app = "手机 App · " if (page or {}).get("via") == "app" else ""      # 手机 App「时间线」标签里交的（页面脚本认出 App 的 User-Agent，交反馈时带 via=app）
    if t == "index":
        return app + "总览页"
    if t == "other":
        return app + "其他页 " + ((page or {}).get("path") or "")
    if t == "feishu":
        return f"飞书回复（{md(day)}）"
    if t == "session":
        return f"会话里说的（{md(day)}）"
    return f"{app}日页 {md(day)}"


def source_page(a):
    """一条反馈记录 → 在哪交的 {type day|index|other|feishu|session, via app|"", day}。没有来源信息（记录是空的）返回 None。
    网页交的看 page（老记录没有 page 的是日页，那时只有日页有反馈框）；不是网页交的：manual-* 是本人在会话里亲口交代、手写进来的，别的（om_…）是飞书引用回复。"""
    if not isinstance(a, dict) or not a.get("message_id"):
        return None
    if a.get("source") != "web":
        return {"type": "session" if str(a.get("message_id", "")).startswith("manual-") else "feishu", "via": "", "day": a.get("day") or ""}
    page = a.get("page") if isinstance(a.get("page"), dict) else {}
    return {"type": page.get("type") or "day", "via": "app" if page.get("via") == "app" else "", "day": a.get("day") or page.get("day") or ""}


def source_phrase(a):
    """转告别的会话时「本人在哪说的」：「时间线网页日页（10-16）的反馈里」「手机 App 的时间线总览页反馈里」「飞书回复里」「会话里」。
    记录找不到、没有来源信息的返回空串（调用方写「本人反馈」，不编渠道）。skel/dispatch.py 用。"""
    sp = source_page(a)
    if not sp:
        return ""
    t, app = sp["type"], sp["via"] == "app"
    if a.get("via") == "phone" and str((a.get("page") or {}).get("path") or "").startswith("/连环画/"):
        return "手机 App 看连环画时点「说一句」"       # scripts/phone_todos.py 取走的
    if t == "feishu":
        return "飞书回复里"
    if t == "session":
        return "会话里"
    where = {"index": "总览页", "other": "别的页面"}.get(t) or f"日页（{md(sp['day'])}）"
    return f"手机 App 的时间线{where}反馈里" if app else f"时间线网页{where}的反馈里"


def norm_time(t):
    """反馈的交的时间：手写进来的 manual-* 有的记成毫秒时间戳（1791959477704），换成 'YYYY-MM-DD HH:MM'，别的原样。"""
    if isinstance(t, (int, float)) and not isinstance(t, bool) or re.fullmatch(r"\d{12,13}", str(t or "")):
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(t) / 1000))
        except (ValueError, OverflowError, OSError):
            pass
    return t or ""


def feedback_row(a, learned, today):
    """一条网页反馈 → 接口里的一行。"""
    a = dict(a, time=norm_time(a.get("time")))
    page = a.get("page") if isinstance(a.get("page"), dict) else {}
    day = a.get("day") or page.get("day") or ""
    if a.get("source") != "web":            # 飞书引用回复（om_…）、本人在会话里亲口交代、手写进来的（manual-…）
        page = {"type": source_page(a)["type"]}
    page = dict(page, type=page.get("type") or "day")
    lrow = learned.get(a.get("message_id"))
    row = {"id": a.get("message_id"), "at": a.get("time", ""), "at_short": short_at(a.get("time"), today), "day": day, "text": a.get("text", ""),
           "page": dict(page, label=page_label(page, day)), "processed": bool(lrow), "processed_at": (lrow or {}).get("learned_at", ""),
           "state": "processed" if lrow else "received", "oc": None,
           "asked": [q for q in (a.get("questions") or []) if isinstance(q, str)]}     # 飞书回复的那次推送当时问的问题（collect_answers 存的）
    if lrow:
        row["done_at"] = short_at(lrow.get("learned_at"), today)
        if lrow.get("skipped"):
            row["result"] = SKIP_TEXT
        else:
            row["oc"] = outcome(a, lrow)
            row["result_lines"] = outcome_lines(row["oc"])
            row["result"] = outcome_line(row["oc"])
    else:
        row["done_at"], row["result"] = "", PENDING_TEXT
    return row


def web_feedback(today=None, web_only=True):
    """网页反馈（kind=feedback），新的在前（旧接口 /api/feedback 用）。web_only=False 再加上飞书引用回复、会话里亲口说的（manual-*），
    给 /api/status：本人 10-16 在会话里答了页面上的问题，页面上那条问题还挂着，会以为没收到。网页标签都不算（账本当场改了，徽标上已有）。"""
    today = today or today_str()
    learned = learned_map()
    rows = [feedback_row(a, learned, today) for a in read_jsonl(answers_path())
            if a.get("message_id") and (a.get("kind") == "feedback" if a.get("source") == "web" else (not web_only and a.get("kind") != "tag"))]
    rows.sort(key=lambda r: (str(r["at"]), str(r["id"])), reverse=True)      # 新的在前：先看交的时间（分钟），同一分钟看编号（毫秒时间戳）
    return rows


def public_row(r):
    """给接口的行（去掉内部的 oc、asked）。处理结果逐条写全在 result_lines 里，页面直接列出来。"""
    return {k: v for k, v in r.items() if k not in ("oc", "asked")}


# ---------------------------------------------------------------- 哪些条目被反馈指到
def quoted(fact_text):
    """当天事实「页面待办『…』：本人说…」→ (引的页面条目文字, 后面本人怎么说的)。"""
    fact_text = fact_text or ""
    m = re.search(r"『([^』]{3,})』", fact_text) or re.search(r"「([^」]{3,})」", fact_text)      # 先认外层的『』（里面常嵌着「」）
    if not m:
        return "", ""
    tail = re.sub(r"^[：:，,\s]+", "", fact_text[m.end():])
    return m.group(1), tail


def item_marks(items, rows, today):
    """页面条目 items（已配过账本编号）上的「已反馈」标记。返回 {n: [mark, …]}，新的反馈在前，一个条目最多 KEEP_PER_ITEM 条。
    mark：{fb 反馈编号, at '08:31', state processed, done_at '08:39', text 一句话结果}。只标 learn 读过的；没读过的没法知道指到哪几条，见模块说明。"""
    out = {}

    def put(n, row, text=""):
        marks = out.setdefault(n, [])
        if any(m["fb"] == row["id"] for m in marks) or len(marks) >= KEEP_PER_ITEM:
            return
        marks.append({"fb": row["id"], "at": row["at_short"], "state": row["state"], "done_at": row.get("done_at", ""), "text": _end(text)})

    for row in rows:
        oc = row.get("oc")
        if row["state"] != "processed" or not oc:
            continue
        for c in oc["ledger"]:
            for it in items:
                if c.get("ledger_id") and it.get("ledger_id") == c["ledger_id"]:
                    lab = {"done": "已办", "dropped": "不用做了", "waiting": "在等", "progress": "有进展"}.get(c.get("change"), "")
                    put(it["n"], row, lab + (f"：{c['note']}" if c.get("note") else ""))
        for f in oc["facts"]:
            seg, tail = quoted(f.get("text"))
            if not seg:
                continue
            best = max(((L.sim(seg, it["text"]), it["n"]) for it in items), default=(0, None))
            if best[1] is not None and best[0] >= SIM_FACT:
                put(best[1], row, tail or f.get("text"))
    # 页面上的问题：回答里引了这个问题（「…」里的原文），或飞书回复的那次推送只问了这一个，就算答过（读没读过都标，没读过显示「已收到」）
    qs = [it for it in items if it.get("kind") == "问题"]
    for row in rows if qs else []:
        segs = re.findall(r"「([^」]{6,})」", row.get("text") or "") + (row.get("asked") if len(row.get("asked") or []) == 1 else [])
        for it in qs:
            if any(L.sim(sg, it["text"]) >= SIM_QUESTION for sg in segs):
                put(it["n"], row, "已回答：" + re.sub(r"^（[^）]*）", "", row.get("text") or ""))
    return out


# ---------------------------------------------------------------- 这次整理的问题、没理解到的时段（2026-10-17）
RUN_MODE_ZH = {"noon": "中午那次整理", "night": "夜里那次整理"}
RUN_MAX_ITEMS = 40          # 问题、时段各最多这么多条（防坏文件撑爆接口；正常一次整理只有几条）
RUN_MAX_TEXT = 2000         # 一句话最长（话写完整不截断，这只是防坏文件）
_HHMM = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


def _hhmm_sec(x):
    m = _HHMM.match(str(x or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return h * 3600 + mi * 60 if (0 <= h <= 24 and 0 <= mi < 60 and h * 60 + mi <= 1440) else None


def run_info(day):
    """这一天最近一次正式发布（理解/<日>/07_published_<noon|night>.json，试运行 dry_run 的不算，取 published_at 最晚的）里给本人看的两样：
      problems        这次整理的问题，一句一句完整的话（skel/publish.py 写的，也是飞书「⚠️」那一行的来源）
      missing_blocks  这次没理解到的时段 [{start "HH:MM", end "HH:MM", why 一句话原因}]（另一个子智能体加的字段，老文件没有）
    返回 {mode, mode_zh, published_at, cutoff, problems [str], missing_blocks [{start, end, s, e, why}]}（s、e 是距 0 点的秒数，页面画图用）；
    没有发布过、文件读不了、两样都是空的，返回 None（页面什么都不显示）。字段缺了、格式不对的条目跳过，不报错。
    为什么实时读而不嵌进页面：页面是发布过程中出的，07_published 在页面之后才写，嵌进去的永远是上一次的。"""
    if not isinstance(day, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        return None
    best = None
    for mode in ("noon", "night"):
        d = core.load_json(os.path.join(core.TL_ROOT, "理解", day, f"07_published_{mode}.json"))
        if not isinstance(d, dict) or d.get("dry_run"):
            continue
        at = str(d.get("published_at") or "")
        if best is None or at > best[0]:
            best = (at, mode, d)
    if best is None:
        return None
    at, mode, d = best
    problems = [re.sub(r"\s+", " ", x).strip()[:RUN_MAX_TEXT] for x in (d.get("problems") if isinstance(d.get("problems"), list) else []) if isinstance(x, str) and x.strip()][:RUN_MAX_ITEMS]
    blocks = []
    for b in (d.get("missing_blocks") if isinstance(d.get("missing_blocks"), list) else []):
        if not isinstance(b, dict):
            continue
        s0, e0 = _hhmm_sec(b.get("start")), _hhmm_sec(b.get("end"))
        if s0 is None or e0 is None or e0 <= s0:
            continue
        why = re.sub(r"\s+", " ", str(b.get("why") or "")).strip()[:RUN_MAX_TEXT]
        blocks.append({"start": str(b["start"]).strip(), "end": str(b["end"]).strip(), "s": s0, "e": e0, "why": why})
    blocks = sorted(blocks, key=lambda b: (b["s"], b["e"]))[:RUN_MAX_ITEMS]
    if not problems and not blocks:
        return None
    return {"mode": mode, "mode_zh": RUN_MODE_ZH.get(mode, mode), "published_at": at, "cutoff": d.get("cutoff") or "", "problems": problems, "missing_blocks": blocks}


# ---------------------------------------------------------------- 组装
def page_items(page_type, day, ledger):
    """这个页面上的条目（配好账本编号）。日页读那天，总览页读 index.html 里嵌的条目，别的页没有条目。"""
    if page_type == "day":
        return pageitems.annotate(pageitems.page_items(day), ledger, day)
    if page_type == "index":
        return pageitems.annotate(pageitems.page_items("index"), ledger)
    return []


def build(page_type="index", day="", tags=None):
    """GET /api/status 的内容。page_type：day（要 day）| index | other。"""
    today = today_str()
    ledger = L.load()
    learned = learned_map()
    learned_at = {mid: r.get("learned_at", "") for mid, r in learned.items()}
    rows = web_feedback(today, web_only=False)
    cut = (dt.date.today() - dt.timedelta(days=RECENT_DAYS)).isoformat()
    # 这一页自己的反馈：在这个页面交的才算（日页还要是这一天的日页）；会话里说的、飞书回复、别的页面交的不算，放进 elsewhere
    mine = [r for r in rows if r["page"].get("type") == page_type and (page_type != "day" or r["day"] == day)]
    mine_ids = {r["id"] for r in mine}
    rest = [r for r in rows if r["id"] not in mine_ids]
    if page_type == "day":
        elsewhere = [r for r in rest if r["day"] == day]
    else:
        cut_else = (dt.date.today() - dt.timedelta(days=ELSE_DAYS)).isoformat()
        elsewhere = [r for r in rest if str(r["at"])[:10] >= cut_else]
    recent = [r for r in mine if str(r["at"])[:10] >= cut][:RECENT_N]
    items = page_items(page_type, day, ledger)
    by_id = {x.get("id"): x for x in ledger.get("items", [])}
    marks = item_marks(items, [r for r in rows if r["at"] and str(r["at"])[:10] >= (dt.date.today() - dt.timedelta(days=14)).isoformat()], today)
    for it in items:
        lid = it.get("ledger_id")
        it["st"] = ledger_state(by_id.get(lid), today, learned_at) if lid else None
        it["fb"] = marks.get(it["n"], [])
    pend = [r for r in mine if r["state"] == "received"]
    return {"ok": True, "now": time.strftime("%Y-%m-%d %H:%M"), "page": {"type": page_type, "day": day},
            "pending_page": {"n": len(pend), "last_at": pend[0]["at_short"] if pend else ""},
            "feedback": [public_row(r) for r in mine], "recent": [public_row(r) for r in recent], "elsewhere": [public_row(r) for r in elsewhere[:ELSE_N]], "elsewhere_n": len(elsewhere),
            "items": items, "tags": tags or {}, "run": run_info(day) if page_type == "day" else None}
