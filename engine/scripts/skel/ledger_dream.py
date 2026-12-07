#!/usr/bin/env python3
"""ledger_dream：夜里核对账本（2026-11-12 加；开关 ledger_dream，缺省关；run_understand.py 在夜里那轮发布、写回之后跑）。

为什么：账本里有两类挂着的事每天的整理看不见——交给 AI 办的（owner=AI）和本人定的提醒日还没到的（remind_on）。研判、综合判断拿到的「挂着的事」
都是 ledger.open_items 给的，这两类不在里面。本人在别处说了「这个已经弄了」「不用管了」，没有一步会把这句话对到这些条目上，它们就一直挂着，
提醒日一到又被推给本人，别的会话查「还有什么没办」也照搬（2026-11 的实例：本人在一个会话里一口气交代了七八件已办和不用管，只有一件被销账，
其余几件隐藏条目又挂了好几天）。另外一条挂得久的事，后来的证据散在好几天的会话、微信里，每天的整理只看当天材料，也对不上。
借鉴「做梦」（Anthropic 2026-11 的文章 The components of agent memory）：在线时只轻量记录，两次运行之间回看原始记录，拿笔记（这里是账本）去对照原文，
改掉过时的；每处改动带日期和逐字原话，由脚本核对原话，改了什么写收据，本人能看到、能改回来。

做什么（除了 judge 一步分批调模型，别的都是脚本）：
  select    账本里还挂着（open / waiting）、建账早于这一天的条目；隐藏的（交给 AI 办的、提醒日没到的）排前面，再按几天没动静排；不再每晚只看 45 条（2026-12-06），
            MAX_ITEMS 只是防失控的安全上限（300 条约 50 次调用），平时账本挂着几十条、全部会核对
  window    每条的证据从哪天起：建账次日 0 点（建账那天的材料那天夜里已经看过）、本人最后一次亲手动它（网页标签、学反馈、手记）之后、最早不早于 WINDOW_DAYS 天前。
            本人把关掉的条目改回来以后，只有改回来之后的新证据才能再关它
  gather    证据（全是只读）：
              本人对电脑上 AI 说的话和 AI 每轮最后的回复（复用 skel/reconcile.read_pc → pcline/chat.py）；
              微信原料里的文字、语音转写、引用回复（本人发的、对方发的；营销号整段不读，群里和本人无关的上下文消息不算对方亲口）；
              answers.jsonl 里的回复（网页反馈、网页标签的备注、飞书回复、会话里手写的 manual-*）；
              之后每天整理定下的事（理解/<日>/05b_综合.json 的 decisions，整理写的，算 AI 的话）；
              知识库做梦交来的本人原话候选（配置 ledger_dream.dream_candidates，知识库里的相对路径；没配知识库或文件不在就跳过）
  shortlist 每条只留窗口里、和它最相关的几条：长段话按小句窗口打分（本人常一口气说好几件事）；口语里的「已经弄了」「不用管了」加分；
            做梦候选里写着这条编号的加分；一条 AI 回复同时沾上很多条账本的，当成「把账本列一遍」丢掉（不是证据）；最近的一条亲口的话一定带上（后来的说法以它为准）
  judge     分批调模型（skel/llm.py，步骤名 ledger_dream，prompts/ledger_dream.md），逐条判 done / dropped / progress / open，附证据编号和逐字原话
  check     原话必须在那条证据里逐字找得到、长度够；原话前后那几句还要真的说到这一条（和条目共有词，或做梦候选写着这条编号），对不上的不算依据
  decide    只用核过的依据：关（done / dropped）——本人或当事人亲口的话把握「中」以上，或只有 AI 的话把握「高」；
            要本人把关的（涉及钱、对别人的承诺、账号，研判标了「你来定」的，交给 AI 起草、准备、发消息的）：要本人亲口的话、把握「高」才关，
            否则只记一笔「请你确认」（每条最多一次）；progress：只记一笔（history），状态不动，证据要比账本最后一笔记录新。
            close_review 开着（skel/close_review.py）：判了办完却不够关的（上面的「请你确认」，和不敏感的事只有 AI 的话、把握「中」）不再只记一笔，
            记成待确认关账（账本条目的 close_proposal，推送里「我看已经办完了」一节列出来，普通事连续两晚没说「还没」自动关，钱、承诺、账号类等本人回「都对」）；把握低的照旧不动
  apply     加锁重读账本，再改：状态、closed、history（mode=dream，附依据和原话指纹 ref）；同一句原话不重复记。收据写 理解/<日>/08_账本核对.json、.md；
            真改了账本的（关掉的、请你确认的）记进 理解/_账本核对/unreported.json，下一次发布的飞书写「账本核对」一节（publish.py，只在新格式发布里有），发布成功后清掉
出错降级：任何一路证据读不了只记日志、那一路空着；一批模型调用失败或过了 DEADLINE 还没开始，这批条目不动；整步失败只记日志，不影响整理和发布。
开关关着：不跑、不读、不改任何东西，飞书一个字不加。

  python3 skel/ledger_dream.py --day YYYY-MM-DD [--dry-run] [--asof "YYYY-MM-DD HH:MM"] [--print-prompt]
  --dry-run   只判不改：收据写到 理解/<日>/08_账本核对.dryrun.json、.md，不动账本、不记 unreported
路径跟着环境变量走（SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT、SKEL_LEDGER），隔离拷贝里跑只写拷贝。
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import glob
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
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import llm  # noqa: E402
from skel import reconcile as R  # noqa: E402
from tl import core  # noqa: E402

STEP = "ledger_dream"
PROMPT = os.path.join(HERE, "prompts", "ledger_dream.md")
NAME = "08_账本核对"
STATE_DIR = "_账本核对"

WINDOW_DAYS = 14             # 证据最早往回看这么多天（建账更早的条目也只看这么多）
MAX_ITEMS = 300              # 一晚最多核对这么多条：只是防失控的安全上限，不是限制（以前是 45，挂着的 75 条里每晚总有一批看不到；2026-12-06 去掉）
BATCH = 6                    # 每次调模型最多这么多条
PAR = 3                      # 批间并行最多这么多个
DEADLINE = 15 * 60           # 从开跑算起过了这么多秒，还没开始的批就不开了（外壳给这一步 25 分钟）
USER_K = 4                   # 每条最多留几条亲口说的（本人、对方）
OTHER_K = 2                  # AI 的话（会话回复、整理定下的事）最多留几条
REL_MIN = 3                  # 亲口说的话和条目的相似度至少这么高才算沾边（同 reconcile：2 × 共有英文词 + 共有汉字二字组）
NOTE_MIN = 4                 # 整理定下的事要这么高
STATUS_BONUS = 3             # 亲口说的那几句里有「已经弄了」「不用管了」这类话，加这么多
STATUS_MIN = 2               # 有这类话时，相似度到这么多就加（本人说「那个订阅已经弄了」，和条目只共有一两个词）
GATE_MIN = 2                 # 关、请你确认的依据：引的那句原话前后，和条目的相似度至少这么多（说的是这一条，不是同一段里的别的事）
GATE_SPAN = 80               # 「原话前后」各取这么多字
QUOTE_MIN = 6                # 引的原话规整后至少这么多字（太短的「不需要了」在一段话里到处都是，说明不了是哪一条）
QUOTE_MAX = 120              # 至多这么多字（整段抄过来的不算引用）
ID_BOOST = 10                # 做梦候选里直接写着这条的编号
ECHO_REL = 6                 # 一条 AI 回复和某条账本的相似度到这个程度算「沾上」
ECHO_N = 4                   # 一条 AI 回复沾上这么多条账本：是在把账本列一遍，丢掉
DOC_MAX = 4000               # 一条证据原文最多读这么多字（本人语音一口气说的长段，交代的事常在中后段）
DOC_CHARS = 420              # 给模型的摘录最多这么多字
WIN_SENTS = 1                # 小句窗口：命中那一小句前后各带这么多句
FEISHU_MAX = 8               # 飞书「账本核对」最多列这么多条（其余写「另有 N 条」）

DIRECT_SRC = ("pc_human", "answer", "wechat_me", "wechat_other", "dream")      # 亲口说的（本人或对方原话）
OWNER_SRC = ("pc_human", "answer", "wechat_me", "dream")                        # 本人亲口说的
USER_MODES = ("web", "learn", "manual")                                         # 账本 history 里本人亲手动的（网页标签、学反馈、手记）
AI_REVIEW_KINDS = ("起草", "准备", "发消息", "微信跟进")                            # 交给 AI 办、办完要本人审或已批准外发的：AI 自己说办完不算数
VERDICTS = ("done", "dropped", "progress", "open")
CLOSE_VERDICTS = ("done", "dropped")
CONFS = ("高", "中", "低")
# 口语里的「办了 / 不用办了」（语音转写，同音字多，宁宽勿漏：只用来加分排序，判断交给模型）
STATUS_RE = re.compile(r"已经(?:弄|做|办|搞|买|发|交|付|转|装|登录|登|处理|完成|到|退|收|用)|弄好|弄完|做完|办完|搞定|买了|发了|到了|到账|收到|退了|付了|转了"
                       r"|不用(?:管|做|弄|再|了|办)|不需要|不要了|算了|不做了|放一放|暂时不|先不|取消|不弄了|没必要|不考虑")
OWN_WHO = ("", "本人", "我", "用户", "用户本人")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _s(x):
    return str(x if x is not None else "").strip()


def day_ts(d):
    return time.mktime(dt.date.fromisoformat(str(d)[:10]).timetuple())


def state_dir():
    return os.path.join(core.understand_root(), STATE_DIR)


def unreported_path():
    return os.path.join(state_dir(), "unreported.json")


def has_id(lid, text):
    """text 里写着这个账本编号（前后不接字母数字和连字符：L20261030-1 不算 L20261030-12 的命中）。"""
    return bool(lid) and re.search(rf"(?<![\w-]){re.escape(lid)}(?![\w-])", text or "") is not None


# ---------------------------------------------------------------- 要核对的条目
def ctx_of(x):
    """条目拿来找证据的文字：内容 + 谁（不是本人、AI 的）+ 所属事件（不是脚本给的统称）+ 出处的会话和原话。"""
    o = x.get("origin") if isinstance(x.get("origin"), dict) else {}
    who = _s(x.get("who"))
    bits = [_s(x.get("text")), who if who not in OWN_WHO and not who.startswith("AI") else "",
            _s(x.get("thread")) if _s(x.get("thread")) not in L.GENERIC_THREADS else "", _s(o.get("session")), _s(o.get("quote"))]
    return " ".join(b for b in bits if b)


def hidden_why(x, day):
    if x.get("owner") == "AI":
        return "交给 AI 办的，平时不放到本人面前"
    if _s(x.get("remind_on")) > day:
        return f"本人定的提醒日 {x['remind_on']} 还没到，平时不放到本人面前"
    return ""


def last_hist_day(x):
    days = [_s(h.get("day"))[:10] for h in x.get("history") or [] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", _s(h.get("day"))[:10])]
    return max(days) if days else _s(x.get("since"))[:10]


def hist_ts(h):
    """一笔 history 的时刻：有 at（网页标签、核对记的）用 at，只有日期就当那天结束。读不出返回 None。"""
    t = R.parse_ts(_s(h.get("at"))) if _s(h.get("at")) else None
    if t:
        return t
    d = _s(h.get("day"))[:10]
    return day_ts(d) + 86400 if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else None


def user_floor(x):
    """本人最后一次亲手动这一条（网页标签、学反馈、手记）的时刻；没动过返回 0。这之前的证据已经被本人的新说法盖过（比如关错了、他改回来了）。"""
    ts = [hist_ts(h) for h in x.get("history") or [] if h.get("mode") in USER_MODES]
    return max([t for t in ts if t] or [0])


def select(ledger, day, limit=MAX_ITEMS):
    """(items, over)：还挂着、建账早于 day 的条目。隐藏的排前面，再按几天没动静（judge.quiet_days）从久到近。item 是账本条目原样（不复制）。"""
    rows = []
    for x in ledger.get("items") or []:
        if x.get("status") not in L.OPEN or not _s(x.get("id")) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", _s(x.get("since"))[:10]):
            continue
        if _s(x.get("since"))[:10] >= day:          # 这一天才建的：这一轮刚看过
            continue
        rows.append((0 if hidden_why(x, day) else 1, -J.quiet_days(x, day), _s(x.get("since")), x))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [r[3] for r in rows[:limit]], [r[3]["id"] for r in rows[limit:]]


def sensitive_kind(x):
    """要本人把关、AI 不能凭别人的话关的是哪一类：money 钱 | promise 对别人的承诺 | account 账号（研判的 OWNER_RE、MONEY_RE，看文字、类型、所属事件、出处原话）；
    review = 研判标了「你来定」（owner_decides），或交给 AI 起草、准备、发消息的（办完要本人审，或是本人批准过的外发）；不敏感返回 ""。"""
    o = x.get("origin") if isinstance(x.get("origin"), dict) else {}
    text, kind = _s(x.get("text")), _s(x.get("kind"))
    if kind == "AI承诺" or text.startswith("AI 答应"):      # AI 答应本人的事：「答应」「承诺」是这类条目的名字，不是对别人的承诺；里面别的字（钱、账号）照样看（这个前缀的去法和 judge.OWNER_RE 共用 J.AI_PROMISE_RE）
        text, kind = J.AI_PROMISE_RE.sub("", text, count=1), ""
    blob = " ".join([text, kind, _s(x.get("thread")), _s(o.get("quote"))])
    if J.OWNER_RE.search(blob) or J.MONEY_RE.search(blob):
        return J.owner_kind(blob) or "money"
    if x.get("owner_decides") or (x.get("owner") == "AI" and _s(x.get("kind")) in AI_REVIEW_KINDS):
        return "review"
    return ""


def is_sensitive(x):
    """要本人把关、AI 不能凭别人的话关的（见 sensitive_kind）。"""
    return bool(sensitive_kind(x))


def make_item(x, day, floor):
    """账本条目 → 核对用的条目。证据从这几个时刻里最晚的算起：建账次日 0 点（建账那天的材料那天夜里已经看过，这条就是从那些材料里建出来的）、
    本人最后一次亲手动它、floor（现在往前 WINDOW_DAYS 天）。"""
    return {"id": x["id"], "led": x, "ctx": ctx_of(x), "since_ts": max(day_ts(x["since"]) + 86400, user_floor(x), floor), "hidden": hidden_why(x, day),
            "sensitive": is_sensitive(x)}


# ---------------------------------------------------------------- 证据（只读）
def mk(src, ts, who, where, text, **kw):
    d = {"src": src, "ts": ts, "who": who, "where": where, "text": R.PB.scrub(text, DOC_MAX)}
    d.update(kw)
    return d


def read_pc(since, until, say=log):
    """电脑上本人对 AI 说的话和 AI 的回复：复用 reconcile.read_pc，原文放宽到 DOC_MAX 字（本人一口气说的长段，交代的事常在后半段）。"""
    old = R.MAX_DOC
    R.MAX_DOC = max(old, DOC_MAX)
    try:
        return R.read_pc(since, until, say)
    finally:
        R.MAX_DOC = old


WX_KINDS = ("text", "voice", "quote")          # 文字、语音转写、引用回复（引用回复的 text 是回的那句话）


def read_wechat(since, until, root=None):
    """微信原料里的文字、语音转写和引用回复（本人发的 wechat_me、对方发的 wechat_other），时间在 (since, until]；同一个聊天里同一个人连着发的（间隔 ≤ reconcile.WX_GAP）并成一段。
    原料按天放（<微信>/原料/<日>/chats/*.json），同一条消息在两天的原料里都有的只留一条。营销号（ad=true）整个聊天不读。
    群里和本人无关、只作上下文的消息（role=context）标 context=True：不算当事人亲口说的。"""
    root = root or os.path.join(R.line_root(), "微信", "原料")
    out, seen = [], set()
    d, d1 = dt.date.fromtimestamp(since), dt.date.fromtimestamp(until)
    while d <= d1:
        for p in sorted(glob.glob(os.path.join(root, d.isoformat(), "chats", "*.json"))):
            try:
                j = json.load(open(p, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(j, dict) or j.get("ad"):
                continue
            name = _s(j.get("remark") or j.get("name") or j.get("nick") or os.path.basename(p).split("__")[0])
            group = j.get("type") == "group"
            msgs = []
            for m in j.get("messages") or []:
                if not isinstance(m, dict) or m.get("kind") not in WX_KINDS or not isinstance(m.get("ts"), (int, float)) or not since < m["ts"] <= until:
                    continue
                text = re.sub(r"^\[语音 \d+s\]\s*", "", _s(m.get("text")))
                key = (name, int(m["ts"]), text[:40])
                if not text or key in seen:
                    continue
                seen.add(key)
                me = m.get("from") == "me"
                msgs.append((float(m["ts"]), me, _s(m.get("from")) if not me else "本人", text, m.get("role") == "context"))
            msgs.sort()
            groups = []
            for t, me, who, x, ctxmsg in msgs:
                g = groups[-1] if groups else None
                if g and g["me"] == me and g["who"] == who and g["context"] == ctxmsg and t - g["rows"][-1][0] <= R.WX_GAP \
                        and sum(len(y) for _, y in g["rows"]) < DOC_MAX - 200:
                    g["rows"].append((t, x))
                else:
                    groups.append({"me": me, "who": who, "context": ctxmsg, "rows": [(t, x)]})
            for g in groups:
                rows = g["rows"]
                text = rows[0][1] if len(rows) == 1 else "\n".join(f"{R.hm(t)} {x}" for t, x in rows)
                who = "本人" if g["me"] else (g["who"] if group else name)
                where = f"微信·{name[:12]}" + ("（群）" if group else "")
                out.append(mk("wechat_me" if g["me"] else "wechat_other", rows[0][0], who, where, text, title=name, context=bool(g["context"] and not g["me"])))
        d += dt.timedelta(days=1)
    return out


def read_notes(since, until, today):
    """之后每天整理定下的事（理解/<日>/05b_综合.json 的 decisions）：整理写的，算 AI 的话。读 since 那天到 today（含）、已经出了综合判断的。"""
    out = []
    d, end = dt.date.fromtimestamp(since), min(dt.date.fromtimestamp(until), dt.date.fromisoformat(today))
    while d <= end:
        p = os.path.join(core.understand_root(), d.isoformat(), "05b_综合.json")
        doc = core.load_json(p, {}) if os.path.exists(p) else {}
        for x in (doc or {}).get("decisions") or []:
            if not isinstance(x, dict) or not _s(x.get("text")):
                continue
            tm = _s(x.get("time"))[:5]
            ts = R.parse_ts(f"{d.isoformat()} {tm}") if re.fullmatch(r"\d{1,2}:\d{2}", tm) else day_ts(d.isoformat()) + 12 * 3600
            text = _s(x.get("text")) + (f" 原话：「{_s(x.get('quote'))}」" if _s(x.get("quote")) else "")
            out.append(mk("notes", ts, "整理", f"{d.isoformat()[5:]} 整理·定下的事", text))
        d += dt.timedelta(days=1)
    return out


def dream_path():
    rel = _s(prconfig.get("ledger_dream.dream_candidates", ""))
    if not rel or not core.VAULT:
        return ""
    return rel if os.path.isabs(rel) else os.path.join(core.VAULT, rel)


DATE_IN_BODY = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")


def read_dream(since, until, path=None):
    """知识库做梦交来的候选（一行一条，kind=owner_candidate 的才读）：给模型看的文字只放候选里的本人原话（evidence.quote，做梦已回原始会话核过），
    标题、涉及谁和原话用来找条目（match；正文太长、沾边的词多，不拿来算相似度），正文只用来认里面写着的账本编号（ids_text）。
    时刻取正文里第一个日期（本人说那句话的那天，取当天中午），没有就用候选的 date。"""
    p = path or dream_path()
    out = []
    if not p or not os.path.exists(p):
        return out
    for ln in open(p, encoding="utf-8").read().splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("kind") != "owner_candidate":
            continue
        ev = r.get("evidence") if isinstance(r.get("evidence"), dict) else {}
        q = _s(ev.get("quote"))
        if len(R.norm(q)) < QUOTE_MIN:
            continue
        m = DATE_IN_BODY.search(_s(r.get("body")))
        d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else _s(r.get("date"))[:10]
        try:
            ts = day_ts(d) + 12 * 3600
        except ValueError:
            continue
        if not since < ts <= until + 86400:
            continue
        title = _s(r.get("title"))
        out.append(mk("dream", ts, "本人", f"做梦摘录·{title[:20]}", q, match=" ".join([title, _s(r.get("who")), q]), ids_text=_s(r.get("body")),
                      dream_id=_s(r.get("id")), dream_date=_s(r.get("date"))))
    return out


def gather(since, until, today, say=log, **inject):
    """所有证据 → (池, 统计)。每一路出错只记日志、这一路空着。inject：测试替换件（pc_fn、wx_fn、ans_fn、notes_fn、dream_fn）。
    去重：同一天同一句话（飞书转进电脑线的、AI 回复在两处各有一份的）只留一条；不同天说的同一句话都留（后来又说一遍是新证据）。"""
    pool, st = [], {}
    for key, fn in (("pc", inject.get("pc_fn") or (lambda a, b: read_pc(a, b, say))), ("wechat", inject.get("wx_fn") or read_wechat),
                    ("answer", inject.get("ans_fn") or (lambda a, b: R.read_answers(a, b))), ("notes", inject.get("notes_fn") or (lambda a, b: read_notes(a, b, today))),
                    ("dream", inject.get("dream_fn") or read_dream)):
        t0 = time.time()
        try:
            docs = fn(since, until)
        except Exception as e:  # noqa: BLE001
            say(f"  账本核对：读证据 {key} 出错（{type(e).__name__}: {e}），这一路没读")
            docs, st[key + "_error"] = [], f"{type(e).__name__}: {e}"[:160]
        st[key] = len(docs)
        pool += docs
        say(f"  账本核对：证据 {key}：{len(docs)} 条（{time.time() - t0:.1f} 秒）")
    seen, out = set(), []
    for d in sorted(pool, key=lambda d: d["ts"] or 0):
        k = (d["src"] in DIRECT_SRC, R.norm(d["text"])[:80], time.strftime("%Y-%m-%d", time.localtime(d["ts"] or 0)))
        if k in seen:
            continue
        seen.add(k)
        out.append(d)
    st["total"] = len(out)
    return out, st


# ---------------------------------------------------------------- 粗筛（每条证据只分一次词，存在 doc 里）
def score_tok(tok, dtok, common):
    return 2 * len(tok[0] & dtok[0]) + len((tok[1] & dtok[1]) - common)


def windows_of(text):
    """长段话切成小句窗口（命中那一小句前后各 WIN_SENTS 句）。"""
    sents = R.split_sentences(text)
    if len(sents) <= 1 + 2 * WIN_SENTS:
        return [text]
    return ["".join(sents[max(0, i - WIN_SENTS):i + WIN_SENTS + 1]) for i in range(len(sents))]


def _extra(d):
    """算相似度时证据文字后面接的：本人在某个会话里说的话接上会话标题（他是对着那个会话里 AI 的提问答的）。"""
    return " " + _s(d.get("title")) if d["src"] == "pc_human" else ""


def doc_tok(d):
    if "_tok" not in d:
        d["_tok"] = R.tokens((d.get("match") or d["text"]) + _extra(d))
    return d["_tok"]


def doc_wins(d):
    """[(窗口文字, 分词)]：亲口说的长段话切成小句窗口；短的就是整段。"""
    if "_wins" not in d:
        if d["src"] in DIRECT_SRC and d["src"] != "dream" and len(d["text"]) > DOC_CHARS:
            d["_wins"] = [(w, R.tokens(w + _extra(d))) for w in windows_of(d["text"])]
        else:
            d["_wins"] = [(d["text"], doc_tok(d))]
    return d["_wins"]


def relevance(item, tok, d, common):
    """(相似度, 最相关的那段文字)。亲口说的长段话按小句窗口取最高的；会话标题整个出现在条目文字里加 reconcile.TITLE_BOOST；
    亲口说的那段里有办完、不用办这类话加 STATUS_BONUS；做梦候选里写着这条编号加 ID_BOOST。"""
    r, best = max(((score_tok(tok, wt, common), w) for w, wt in doc_wins(d)), key=lambda p: p[0])
    title = _s(d.get("title"))
    if len(title) >= 2 and title in item["ctx"]:
        r += R.TITLE_BOOST
    if d["src"] in DIRECT_SRC and r >= STATUS_MIN and STATUS_RE.search(best):
        r += STATUS_BONUS
    if d["src"] == "dream" and has_id(item["id"], d.get("ids_text")):
        r += ID_BOOST
    return r, best


def echo_docs(items, pool, common):
    """把账本列一遍的 AI 回复（同时沾上 ECHO_N 条以上的账本条目）：返回它们在池里的下标集合。"""
    toks = [R.tokens(it["ctx"]) for it in items]
    out = set()
    for k, d in enumerate(pool):
        if d["src"] not in ("pc_reply", "notes"):
            continue
        dt_ = doc_tok(d)
        if sum(1 for tok in toks if score_tok(tok, dt_, common) >= ECHO_REL) >= ECHO_N:
            out.add(k)
    return out


def shortlist(item, pool, common, skip=frozenset()):
    """条目 → [(相似度, doc, 摘录)]，按时间先后：只看窗口里的；亲口说的最多 USER_K 条（另外最近的那条一定带上）、AI 的话最多 OTHER_K 条。
    AI 回复要相关度到 reconcile.PC_REPLY_MIN_REL，或明说做完了（reconcile.DONE_RE）到 reconcile.REL_DONE；整理定下的事到 NOTE_MIN。"""
    tok = R.tokens(item["ctx"])
    since = item["since_ts"]
    users, others = [], []
    for k, d in enumerate(pool):
        if k in skip or (d["ts"] or 0) <= since:
            continue
        rel, best = relevance(item, tok, d, common)
        if d["src"] == "pc_reply":
            if rel < R.PC_REPLY_MIN_REL and not (rel >= R.REL_DONE and R.DONE_RE.search(d["text"])):
                continue
        elif d["src"] == "notes":
            if rel < NOTE_MIN:
                continue
        elif rel < REL_MIN:
            continue
        row = (rel, d["ts"] or 0, d, best)
        (users if d["src"] in DIRECT_SRC else others).append(row)
    users.sort(key=lambda r: (-r[0], -r[1]))
    others.sort(key=lambda r: (-r[0], -r[1]))
    pick = users[:USER_K]
    newest = max(users, key=lambda r: r[1], default=None)
    if newest is not None and all(newest[2] is not p[2] for p in pick):          # 后来又说了什么，以它为准：最近的一条亲口的话一定给模型看
        pick.append(newest)
    pick += others[:OTHER_K]
    pick.sort(key=lambda r: r[1])          # 按时间先后给模型（判断要看先后）
    out = []
    for rel, _, d, best in pick:
        ex = d["text"] if len(d["text"]) <= DOC_CHARS else R.excerpt(best if len(best) <= DOC_CHARS else d["text"], tok, DOC_CHARS)
        out.append((rel, d, ex))
    return out


# ---------------------------------------------------------------- 调模型
def when(d):
    """证据的时刻：做梦摘录只知道是哪天（时刻是凑的中午），只写日期。"""
    return R.mdhm(d["ts"])[:5] if d["src"] == "dream" else R.mdhm(d["ts"])


def doc_label(d):
    return f"{when(d)} {d['who']}·{d['where']}" + ("（群里的上下文，不是对本人说的）" if d.get("context") else "")


def item_block(item, docs):
    x = item["led"]
    out = [f"#### [{x['id']}] 账本里挂着的事（{'在等' if x.get('status') == 'waiting' else '还没办'}）", f"文字：{R.iclip(x.get('text'), 220)}"]
    bits = [f"谁：{x['who']}" if _s(x.get("who")) not in OWN_WHO else "", f"建账：{_s(x.get('since'))[:10]}", f"类型：{x['kind']}" if _s(x.get("kind")) else "",
            f"所属：{x['thread']}" if _s(x.get("thread")) not in L.GENERIC_THREADS else ""]
    out.append("；".join(b for b in bits if b))
    if item.get("hidden"):
        out.append(f"注意：{item['hidden']}")
    if isinstance(x.get("origin"), dict) and x["origin"].get("quote"):
        out.append(f"出处：{R.iclip(L.origin_line(x['origin'], 60), 120)}")
    hist = [(_s(h.get("day"))[5:10], _s(h.get("note"))) for h in (x.get("history") or [])[-4:] if _s(h.get("note"))]
    if hist:
        out.append("账本里的记录：" + "；".join(f"{d} {R.iclip(n, 80)}" for d, n in hist))
    out.append("证据（都是账本最后一次被本人动过、并且建账次日之后才出现的，按时间先后）：")
    for n, (_, d, ex) in enumerate(docs, 1):
        out.append(f"[E{n}] {doc_label(d)}：{ex}")
    return "\n".join(out)


def read_prompt():
    with open(PROMPT, encoding="utf-8") as f:
        return prconfig.fill_owner(f.read())


def build_prompt(batch, asof):
    head = read_prompt().replace("{asof}", R.mdhm(asof))
    return head + "\n\n===== 材料 =====\n\n" + "\n\n".join(item_block(it, ds) for it, ds in batch)


def ask_json(prompt, cwd=None, attempts=2, step=STEP):
    """调一次模型、解析 JSON，出错或不是 JSON 再来一次（同 reconcile.ask_json，步骤名换成 ledger_dream；白天快报传 step=quick）。"""
    tot = {"seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0, "calls": 0}
    extra, last = "", ""
    for _ in range(attempts):
        res = llm.run(step, prompt + extra, cwd=cwd)
        tot["calls"] += 1
        for k in ("seconds", "cost", "input_tokens", "output_tokens"):
            tot[k] += res.get(k) or 0
        if not res.get("ok"):
            last = f"调用出错：{_s(res.get('error'))[:160]}"
            continue
        try:
            return R.extract_json(res["result"]), tot
        except ValueError as e:
            last = f"输出不是合法 JSON：{str(e)[:120]}"
            extra = f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
    raise RuntimeError(last or "没有结果")


def norm_row(raw, docs):
    """模型对一条的回答 → {verdict, answer, confidence, why, evidence[{doc, quote}], note}。原话在证据原文里逐字找不到的、太短太长的去掉；
    done / dropped / progress 没有核得上的证据就当 open。原话说的是不是这一条，留给 decide 核（要看条目）。"""
    raw = raw if isinstance(raw, dict) else {}
    v = _s(raw.get("verdict")).lower()
    v = {"已办": "done", "不用办了": "dropped", "不用做了": "dropped", "有进展": "progress", "answered": "done", "没变化": "open", "waiting": "progress"}.get(v, v)
    conf = _s(raw.get("confidence"))
    out = {"verdict": v if v in VERDICTS else "open", "answer": R.clip(raw.get("answer"), 140), "confidence": conf if conf in CONFS else "低",
           "why": R.clip(raw.get("why"), 100), "evidence": [], "note": ""}
    if out["verdict"] == "open":
        return out
    by_e = {f"E{n}": d for n, (_, d, _) in enumerate(docs, 1)}
    for ev in raw.get("evidence") or []:
        if not isinstance(ev, dict):
            continue
        d = by_e.get(_s(ev.get("e")).upper())
        q = _s(ev.get("quote"))
        if d is None:
            continue
        if not QUOTE_MIN <= len(R.norm(q)) <= QUOTE_MAX:
            out["note"] = (out["note"] + f"；引文太短或太长：{R.clip(q, 30)}").lstrip("；")
            continue
        if R.norm(q) not in R.norm(d["text"]):
            out["note"] = (out["note"] + f"；引文核不到：{R.clip(q, 30)}").lstrip("；")
            continue
        out["evidence"].append({"doc": d, "quote": q})
    if not out["evidence"]:
        out.update(verdict="open", confidence="低", note=(out["note"] + "；没有核得上的证据，当没变化").lstrip("；"))
    return out


def judge_batch(n, nb, batch, asof, cwd, say):
    prompt = build_prompt(batch, asof)
    say(f"  账本核对批 {n}/{nb} 开始（{len(batch)} 条，提示词 {len(prompt)} 字）")
    raw, tot = ask_json(prompt, cwd=cwd)
    say(f"  账本核对批 {n}/{nb} 完成 {tot['seconds']:.0f} 秒 ${tot['cost']:.3f}")
    got = {_s(r.get("id")): r for r in (raw.get("items") or []) if isinstance(r, dict)}
    return {it["id"]: (norm_row(got[it["id"]], ds) if it["id"] in got else None) for it, ds in batch}, tot


# ---------------------------------------------------------------- 决定和落账本
def near_quote(text, quote):
    """引的原话在证据里的前后各 GATE_SPAN 字（找不到原样位置就用含它的小句窗口）。"""
    i = text.find(quote)
    if i >= 0:
        return text[max(0, i - GATE_SPAN):i + len(quote) + GATE_SPAN]
    nq = R.norm(quote)
    for w in windows_of(text):
        if nq in R.norm(w):
            return w
    return text


def gated(item, e):
    """这条依据说的是不是这一条：做梦候选写着这条编号；或者引的原话前后那几句和条目共有词（≥ GATE_MIN，会话标题对上也算）。"""
    d = e["doc"]
    if d["src"] == "dream":
        if has_id(item["id"], d.get("ids_text")):
            return True
        text = d.get("match") or d["text"]
    else:
        text = near_quote(d["text"], e["quote"]) + _extra(d)
    r = score_tok(R.tokens(item["ctx"]), R.tokens(text), set())
    title = _s(d.get("title"))
    if len(title) >= 2 and title in item["ctx"]:
        r += R.TITLE_BOOST
    return r >= GATE_MIN


def voice(item, d):
    """依据是谁的话：owner（本人亲口）、other（当事人亲口：私聊里的对方，或群里点到名、和这条有关的人）、ai（AI 的回复、整理的笔记、群里的上下文、别人）。"""
    if d["src"] in OWNER_SRC:
        return "owner"
    if d["src"] == "wechat_other" and not d.get("context"):
        names = {re.split(r"[-_0-9（(|｜]", n)[0].strip() for n in (_s(d.get("who")), _s(d.get("title")))}          # 「林某1809」「小陈-抖音」这类备注名只取前面的人名
        blob = item["ctx"] + " " + _s(item["led"].get("who"))
        if any(len(n) >= 2 and n in blob for n in names):
            return "other"
    return "ai"


def decide(item, row):
    """→ (action close|note|confirm|propose|none, 说明, 用到的依据)。close = 改状态；note = 只记一笔进展；confirm = 证据说办完了但不够关，只记一笔「请你确认」；
    propose（close_review 开着才有）= 不敏感的事，证据说办完了、只有 AI 的话、把握中：记成待确认关账。
    只用说到这一条的依据（gated）；谁的话按 voice 定。"""
    if not row or row["verdict"] == "open" or not row["evidence"]:
        return "none", "", []
    ev = [e for e in row["evidence"] if gated(item, e)]
    if not ev:
        return "none", "引的原话前后没说到这一条，不算依据", []
    voices = {voice(item, e["doc"]) for e in ev}
    owner, direct = "owner" in voices, bool(voices & {"owner", "other"})
    conf = row["confidence"]
    if row["verdict"] == "progress":
        newest = max((e["doc"]["ts"] or 0) for e in ev)
        if newest < day_ts(last_hist_day(item["led"])) + 86400:
            return "none", "进展不比账本里最后一笔新", ev
        if not ((direct and conf in ("高", "中")) or conf == "高"):
            return "none", "只有 AI 的话、把握不高", ev
        return "note", "", ev
    if item["sensitive"]:
        if owner and conf == "高":
            return "close", "要本人把关的：本人亲口说的，把握高", ev
        if conf in ("高", "中"):
            return "confirm", "要本人把关的（钱、承诺、账号，或要本人审的）：要本人亲口的话、把握高才关", ev
        return "none", "把握低", ev
    if (direct and conf in ("高", "中")) or conf == "高":
        return "close", "", ev
    if conf == "中" and not direct and features.close_review_on():          # 不敏感的事，只有 AI 的话、把握中：不关，记成待确认关账（skel/close_review.py）
        return "propose", "只有 AI 的话，把握中：记成待确认关账，普通事连续两晚没说还没就关", ev
    return "none", "只有 AI 的话，把握不到高", ev


def said_how(d):
    """依据里「怎么说的」：在会话「X」里说 / 在微信里说 / 在网页上写 / AI 回复 / 整理记下 / 说（做梦摘录，不知道是哪个会话）。"""
    if d["src"] == "pc_human":
        return f"在{d['where']}里说"
    if d["src"] == "pc_reply":
        return f"{d['where']}里 AI 回复"
    if d["src"] in ("wechat_me", "wechat_other"):
        return "在微信里说"
    if d["src"] == "answer":
        return f"在{d['where']}里写"
    if d["src"] == "notes":
        return "整理记下"
    return "说"


def basis_text(ev, n=1):
    """依据一句话：「本人 11-09 10:06 在会话「X」里说「原话」」。ev = [{doc, quote}]。"""
    out = []
    for e in ev[:n]:
        d = e["doc"]
        out.append(f"{d['who'] if d['src'] != 'notes' else ''} {when(d)} {said_how(d)}「{R.tidy(e['quote'], 40)}」".strip())
    return "；".join(out)


def verdict_zh(v):
    return {"done": "已办", "dropped": "不用办了", "progress": "有进展", "open": "没变化"}.get(v, v)


def ref_of(quote):
    """原话指纹：规整后前 40 个字。history 里存它，同一句原话不重复记。"""
    return R.norm(quote)[:40]


def make_doc(day, asof, items, rows, tot, stats, pool_stats, over, model):
    out = []
    for it in items:
        x, row = it["led"], rows.get(it["id"])
        act, why, ev = decide(it, row) if row else ("none", "", [])
        rec = {"id": x["id"], "text": x.get("text", ""), "who": x.get("who", ""), "status": x.get("status"), "since": x.get("since"), "hidden": it.get("hidden", ""),
               "sensitive": it["sensitive"], "n_evidence": it.get("n_evidence", 0), "action": act, "action_why": why}
        if row:
            used = ev or row["evidence"]
            rec.update(verdict=row["verdict"], answer=row["answer"], confidence=row["confidence"], why=row["why"], note=row.get("note", ""),
                       evidence=[{"src": e["doc"]["src"], "at": when(e["doc"]), "ts": e["doc"]["ts"], "who": e["doc"]["who"], "where": e["doc"]["where"],
                                  "quote": e["quote"], "ref": ref_of(e["quote"])} for e in used])
            if act != "none":
                rec["basis"] = basis_text(ev)
        else:
            rec.update(verdict="open", answer="", confidence="", why="", evidence=[])
        out.append(rec)
    counts = {k: sum(1 for r in out if r["action"] == k) for k in ("close", "note", "confirm", "propose", "none")}
    counts["items"] = len(out)
    return {"version": 1, "day": day, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "asof": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(asof)),
            "model": model, "pool": pool_stats, "stats": stats, "usage": {k: round(v, 4) if isinstance(v, float) else v for k, v in tot.items()},
            "counts": counts, "over_limit": over, "items": out}


REF_MODES = ("dream", "quick")      # 按原话改账本的两步（夜里核对账本、白天快报 skel/quick.py）：同一句原话、「请你确认」两步之间也不重复记


def apply_ledger(ledger, doc, day, mode="dream", tag="账本核对"):
    """收据里 close / note / confirm 的条目落进账本（原地改）。只改还挂着的条目（核对期间被网页、别的步骤关掉的不动）；
    同一句原话（ref）记过的不重复记；「请你确认」每条最多记一次。mode、tag：history 里记成哪一步（白天快报复用这里）。返回变更列表（每条带 action）。"""
    changes = []
    at = doc["asof"][:16]
    for r in doc["items"]:
        if r["action"] not in ("close", "note", "confirm", "propose") or not r.get("evidence"):
            continue
        item = L.find_item(ledger, r["id"])
        if item is None or item.get("status") not in L.OPEN:
            continue
        hist = item.setdefault("history", [])
        ref = r["evidence"][0].get("ref") or ref_of(r["evidence"][0]["quote"])
        if any(h.get("mode") in REF_MODES and h.get("ref") == ref for h in hist):
            continue
        if r["action"] in ("confirm", "propose") and any(h.get("mode") in REF_MODES and h.get("confirm") for h in hist):
            continue
        if r["action"] == "close":
            note = R.clip(f"{tag}：{r['basis']}。{verdict_zh(r['verdict'])}" + (f"（{r['answer']}）" if r.get("answer") else ""), 240)
            change = r["verdict"]
        elif r["action"] == "note":
            note = R.clip(f"{tag}：{r['answer'] or '有进展'}。依据 {r['basis']}", 240)
            change = "progress"
        elif r["action"] == "propose":
            note = R.clip(f"{tag}：{r['basis']}，看起来{verdict_zh(r['verdict'])}；只有 AI 的话、把握中，状态没自动改，记成待确认关账", 240)
            change = "note"
        else:
            note = R.clip(f"{tag}：{r['basis']}，看起来{verdict_zh(r['verdict'])}；要本人把关的，状态没自动改，请你确认", 240)
            change = "note"
        before = item.get("status")
        row = {"day": day, "mode": mode, "change": change, "note": note, "status": before, "at": at, "ref": ref}
        if r["action"] in ("confirm", "propose"):
            row["confirm"] = True
        if r["action"] in ("confirm", "propose") and features.close_review_on():          # 待确认关账：账本条目记 close_proposal，下一次发布的「我看已经办完了」一节列出来
            from skel import close_review as CR
            CR.set_proposal(item, CR.new_proposal(mode, day, f"{r['basis']}（{verdict_zh(r['verdict'])}" + (f"：{r['answer']}" if r.get("answer") else "") + "）",
                                                  r["verdict"], CR.kind_of(item)), day, note_row=False)
            item[CR.FIELD]["hist_n"] = len(hist) + 1          # 下面马上记的这一笔也算提出的一部分
        if r["action"] == "close":
            item["status"] = r["verdict"]
            ts = r["evidence"][0].get("ts")
            item["closed"] = time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else day
            row["status"] = item["status"]
        hist.append(row)
        changes.append({"op": "update" if r["action"] == "close" else "touch", "id": item["id"], "text": item.get("text", ""), "change": change, "action": r["action"],
                        "status_before": before, "status_after": item.get("status"), "shown": False, "why": note})
    return changes


# ---------------------------------------------------------------- 渲染、飞书
def render_md(doc, dry=False):
    c = doc["counts"]
    out = [f"# 夜里核对账本 {doc['day']}（读到 {doc['asof']}）" + ("（试运行，没改账本）" if dry else ""), "",
           f"- 证据池：{json.dumps(doc['pool'], ensure_ascii=False)}；模型 {doc['model']}；用量 {json.dumps(doc['usage'], ensure_ascii=False)}",
           f"- 结果：核对 {c['items']} 条，关掉 {c['close']}、记进展 {c['note']}、请你确认 {c['confirm']}、" + (f"待确认关账 {c['propose']}、" if c.get("propose") else "") + f"没变化 {c['none']}"
           + (f"；超过上限没核对 {len(doc['over_limit'])} 条" if doc.get("over_limit") else "")
           + (f"；账本实际改了 {len(doc['ledger_changes'])} 处" if isinstance(doc.get("ledger_changes"), list) else ""), ""]
    act = {"close": "关掉", "note": "记一笔进展", "confirm": "只记一笔、请你确认", "propose": "记成待确认关账", "none": "不动"}
    for r in sorted(doc["items"], key=lambda r: ("close", "confirm", "propose", "note", "none").index(r["action"])):
        out.append(f"## [{r['id']}] {r['text']}")
        out.append(f"- 判断：{verdict_zh(r.get('verdict'))}（把握 {r.get('confidence') or '—'}）→ {act[r['action']]}" + (f"；{r['action_why']}" if r.get("action_why") else "")
                   + (f"；{r['hidden']}" if r.get("hidden") else "") + (f"；{r['note']}" if r.get("note") else ""))
        if r.get("answer"):
            out.append(f"- 结论：{r['answer']}")
        if r.get("why"):
            out.append(f"- 理由：{r['why']}")
        for e in r.get("evidence") or []:
            out.append(f"- 证据 {e['at']} {e['who']}·{e['where']}：「{e['quote']}」")
        if not r.get("evidence"):
            out.append(f"- 证据：{'没有沾边的' if not r.get('n_evidence') else '有 ' + str(r['n_evidence']) + ' 条沾边，没判出变化'}")
        out.append("")
    return "\n".join(out)


def load_unreported():
    d = core.load_json(unreported_path(), {}) if os.path.exists(unreported_path()) else {}
    return [x for x in (d or {}).get("items") or [] if isinstance(x, dict) and x.get("id")]


def add_unreported(doc, changes):
    """账本真改了的（关掉的、记了「请你确认」的）记进 unreported.json（同一编号只留最新一条），下一次发布的飞书写出来。返回记了几条。"""
    kinds = ("close",) if features.close_review_on() else ("close", "confirm")          # close_review 开着：「请你确认」的已经记成待确认关账，在「我看已经办完了」一节列，这里不再重复写
    acted = {c["id"]: c["action"] for c in changes or [] if c.get("action") in kinds}
    rows = [{"id": r["id"], "text": r["text"], "action": r["action"], "verdict": r["verdict"], "basis": r.get("basis", ""), "answer": r.get("answer", ""), "day": doc["day"]}
            for r in doc["items"] if acted.get(r["id"]) == r["action"]]
    if not rows:
        return 0
    have = {x["id"]: x for x in load_unreported()}
    for r in rows:
        have[r["id"]] = r
    os.makedirs(state_dir(), exist_ok=True)
    core.save_json(unreported_path(), {"updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": list(have.values())}, indent=1)
    return len(rows)


def label(text, n=40):
    """飞书里这条的名字：第一个冒号、逗号前面的话（时刻里的冒号不算）。"""
    t = re.sub(r"^(AI ?答应|交给 ?AI|AI)\s*[：:]\s*", "", _s(text)).strip() or _s(text)      # 「AI 答应：」「交给 AI：」这类前缀先去掉，不然名字就只剩前缀
    head = re.split(r"[：，,；;（(]|(?<!\d):(?!\d)", t)[0].strip() or t
    return R.tidy(head, n)


def feishu_lines(full=True):
    """飞书「账本核对」一节：(行, 写进去的编号)。开关关着或没有要报的返回 ([], [])。"""
    if not features.on("ledger_dream"):
        return [], []
    rows = load_unreported()
    if not rows:
        return [], []
    closed = [r for r in rows if r["action"] == "close"]
    confirm = [r for r in rows if r["action"] == "confirm"]
    cap = 10 ** 6 if full else FEISHU_MAX
    out = ["**账本核对**（夜里按你和对方说过的话，关掉了这些挂着的事；关错了引用这条回一句，会改回来）"]
    for r in closed[:cap]:
        out.append(f"· {label(r['text'])}：{verdict_zh(r['verdict'])}（{R.tidy(r['basis'], 70)}）")
    for r in confirm[:max(0, cap - len(closed))]:
        out.append(f"· {label(r['text'])}：看起来{verdict_zh(r['verdict'])}（{R.tidy(r['basis'], 70)}）。钱、承诺或账号类，没自动关，你回一句就关")
    more = len(closed) + len(confirm) - (len(out) - 1)
    if more > 0:
        out.append(f"· 另有 {more} 条，在网页「挂着的事」的记录里")
    return out, [r["id"] for r in rows]


def mark_reported(ids):
    """发布成功后：写过的从 unreported.json 里去掉。"""
    if not ids:
        return
    left = [x for x in load_unreported() if x["id"] not in set(ids)]
    core.save_json(unreported_path(), {"updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": left}, indent=1)


# ---------------------------------------------------------------- 主流程
def build_items(ledger, day, now):
    leds, over = select(ledger, day)
    floor = now - WINDOW_DAYS * 86400
    return [make_item(x, day, floor) for x in leds], over


def dream(day, ledger=None, asof=None, cwd=None, say=log, **inject):
    """只读：核对，返回收据 doc；没有要核对的返回 None。inject：测试替换件（pool、judge_fn，及 gather 的各路读函数）。"""
    ledger = ledger if ledger is not None else L.load()
    now = R.asof_ts(asof)
    t0 = time.time()
    items, over = build_items(ledger, day, now)
    if not items:
        say("账本核对：没有要核对的挂着的事")
        return None
    since = min(it["since_ts"] for it in items)
    say(f"账本核对：{len(items)} 条（隐藏的 {sum(1 for it in items if it['hidden'])} 条），证据从 {R.mdhm(since)} 读到 {R.mdhm(now)}" + (f"；超过上限没核对 {len(over)} 条" if over else ""))
    if "pool" in inject:
        pool, pst = inject["pool"], {"total": len(inject["pool"])}
    else:
        pool, pst = gather(since, now, day, say, **{k: v for k, v in inject.items() if k.endswith("_fn") and k != "judge_fn"})
    common = R.common_bigrams(pool)
    skip = echo_docs(items, pool, common)
    if skip:
        say(f"  账本核对：{len(skip)} 条 AI 回复在把账本列一遍，不当证据")
    stats = {"items": len(items), "no_evidence": 0, "to_model": 0, "failed_batches": 0, "late_batches": 0, "echo_dropped": len(skip)}
    rows, batch_in = {}, []
    for it in items:
        docs = shortlist(it, pool, common, skip)
        it["n_evidence"] = len(docs)
        if not docs:
            rows[it["id"]] = None
            stats["no_evidence"] += 1
            continue
        batch_in.append((it, docs))
    stats["to_model"] = len(batch_in)
    tot = {"calls": 0, "seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0}
    batches = [batch_in[i:i + BATCH] for i in range(0, len(batch_in), BATCH)]
    if batches:
        judge = inject.get("judge_fn") or (lambda n, b: judge_batch(n, len(batches), b, now, cwd, say))
        stop_at = t0 + inject.get("deadline", DEADLINE)

        def run_one(n, b):
            if time.time() > stop_at:          # 过了截止还没开始的批不开了，这批条目不动（已出的结果照常落账本）
                return None
            return judge(n, b)

        with cf.ThreadPoolExecutor(min(PAR, len(batches))) as ex:
            futs = {ex.submit(run_one, n, b): (n, b) for n, b in enumerate(batches, 1)}
            for f in cf.as_completed(futs):
                n, b = futs[f]
                try:
                    res = f.result()
                except Exception as e:  # noqa: BLE001  一批失败：这批的条目不动
                    stats["failed_batches"] += 1
                    say(f"  账本核对批 {n} 失败（这批条目不动）：{type(e).__name__}: {str(e)[:200]}")
                    continue
                if res is None:
                    stats["late_batches"] += 1
                    say(f"  账本核对批 {n} 过了截止没开（这批条目不动）")
                    continue
                r, t = res
                rows.update(r)
                for k in tot:
                    tot[k] += t.get(k, 0)
    doc = make_doc(day, now, items, rows, tot, stats, pst, over, llm.step_cfg(STEP).get("model", ""))
    doc["seconds"] = round(time.time() - t0, 1)
    c = doc["counts"]
    say(f"账本核对：{c['items']} 条 → 关掉 {c['close']}、记进展 {c['note']}、请你确认 {c['confirm']}、" + (f"待确认关账 {c['propose']}、" if c.get("propose") else "") + f"没变化 {c['none']}；送模型 {stats['to_model']} 条，"
        f"没有证据 {stats['no_evidence']} 条；${tot['cost']:.3f}，{doc['seconds']} 秒")
    return doc


def write_doc(doc, out_dir, dry=False):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, NAME + (".dryrun" if dry else ""))
    core.save_json(base + ".json", doc, indent=1)
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(render_md(doc, dry))
    return base + ".md"


def run(day, dry=False, asof=None, say=log):
    """核对并落账本（dry 只判不改）。先写收据再记下次飞书：记飞书出错不影响收据和账本。返回收据 doc 或 None。"""
    out_dir = os.path.join(core.understand_root(), day)
    doc = dream(day, asof=asof, cwd=out_dir if os.path.isdir(out_dir) else None, say=say)
    if doc is None:
        return None
    changes = []
    if not dry and any(r["action"] != "none" for r in doc["items"]):
        with L.file_lock():
            led = L.load()          # 加锁后重读：核对期间网页上可能改过
            changes = apply_ledger(led, doc, day)
            if changes:
                L.save(led)
        doc["ledger_changes"] = changes
        say(f"账本核对：账本改了 {len(changes)} 处（{L.store_path()}）")
    p = write_doc(doc, out_dir, dry)
    say(f"账本核对：收据 {p}")
    if changes:
        try:
            n = add_unreported(doc, changes)
            say(f"账本核对：{n} 条记进下次飞书")
        except Exception as e:  # noqa: BLE001
            say(f"账本核对：记进下次飞书失败（账本已改、收据已写）：{type(e).__name__}: {e}")
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description="夜里核对账本：还挂着的事（含交给 AI 办的、提醒日没到的）对一遍建账之后的记录，按亲口说的话关掉已办、不用办的")
    ap.add_argument("--day", required=True, help="这一轮整理的那一天（夜里那轮整理的是昨天）")
    ap.add_argument("--dry-run", action="store_true", help="只判不改：收据写 08_账本核对.dryrun.*，不动账本、不记下次飞书")
    ap.add_argument("--asof", help="「现在」（YYYY-MM-DD HH:MM），重放用")
    ap.add_argument("--print-prompt", action="store_true", help="只打印第一批会发给模型的提示词，不调模型")
    ap.add_argument("--features", help="临时打开开关（ledger_dream）")
    a = ap.parse_args(argv)
    features.set_cli(a.features)
    if not features.on("ledger_dream") and not a.dry_run and not a.print_prompt:
        log("开关 ledger_dream 关着：不核对（试运行加 --dry-run，或 --features ledger_dream）")
        return 0
    if a.print_prompt:
        now = R.asof_ts(a.asof)
        items, _ = build_items(L.load(), a.day, now)
        if not items:
            return 0
        pool, _ = gather(min(it["since_ts"] for it in items), now, a.day)
        common = R.common_bigrams(pool)
        skip = echo_docs(items, pool, common)
        batch = [(it, shortlist(it, pool, common, skip)) for it in items]
        print(build_prompt([b for b in batch if b[1]][:BATCH], now))
        return 0
    try:
        run(a.day, a.dry_run, a.asof)
    except Exception as e:  # noqa: BLE001
        log(f"✗ 账本核对失败：{type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
