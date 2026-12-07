#!/usr/bin/env python3
"""reconcile：发布前对账（2026-10-20 加；开关 skel/features.json 的 reconcile，默认关；要和 edit 一起开才跑）。

为什么：2026-10-20 的调查（.scratch/why-ask-1020/报告.md）查 88 条推给本人的问题和待办，一大类是「答案在，可是出问题的那一步拿不到」——
整理用的材料在某个时刻截止（中午那轮的电脑线是 12:28 的旧包；夜里那轮以 24:00 为界），截止之后到发布这一刻，本人已经在飞书、网页里答了，已经在电脑上对 AI 说了
「不用了」「已经办了」，别的会话已经把事办完（提交、上线、关单），整理却不知道，照样推给本人（#52 本人 12:51 已在会话里答了，13:31 又被推出来；#54 07:41 已回微信，09:58 补全版还在问；
#57、#82 事件单 10-19 08:07 本人点了 B、当天上线关单，账本没跟上）。本人的话（10-20）：「很多问题对我来讲是明确的……如果你有很多这样的疑问，我就没有办法继续让你去做某一些事情。」

位置：publish 里，综合判断（05b）读进来之后、重建网页和渲染飞书之前（publish.maybe_reconcile）。也能单独跑：python3 skel/reconcile.py <日期> --mode noon|night [--asof "YYYY-MM-DD HH:MM"]。

做什么（一步一函数，除了 judge 一步用 haiku 逐批判断，别的都是脚本）：
  collect       这一轮要推给本人的：放出的本人待办（todo_group 为本人、show、不是待确认）、要确认的问题、研判里「还剩」的挂着的事（网页「挂着的事」那一块，没配上放出的待办的）
  windows       「材料截止之后」从哪算起，每个来源各一个：电脑线 = 电脑线覆盖说明里这次交付的截止时刻（中午 12:28 的旧包就是 12:28，不是 13:00；没有覆盖说明就从当天 0 点起，
                当作整天都没看到），微信 = 微信线覆盖说明的截止，答复和账本 = 这一轮的材料截止（noon = 当天 13:00，night = 次日 0 点）。读到哪：asof（现在；重放用环境变量 RECONCILE_ASOF）
  gather        读证据，全是只读：
                  answers.jsonl 里时间晚于截止的回复（网页反馈、网页标签、飞书回复、会话里手写的 manual-*）；
                  本人对电脑上 AI 说的话和 AI 每轮最后的回复（复用 pcline/chat.py 的 collect_claude、collect_codex，不改 pcline、不重跑电脑线；窗口 = 电脑线截止 → asof）；
                  微信原料里本人自己发出的话（有这天的原料才有：Windows 那台每天 0:40、中午 12:30 才交，所以夜里 02:07 那轮读不到次日早上的微信，见说明）；
                  待办账本里这条或同一件事现在的状态（已办 / 不用做了 / 等对方；截止之后才变的才算）；
                  事件单状态、别的会话最近的回复、本机配置（复用 judge_probe.Prober，认事件单号和会话名）
  shortlist     先用关键词和人名粗筛：每条只留相似度最高的几条证据（长段落只留和这条最相关的几句），不把全部会话塞给模型
  judge         haiku（skel/llm.py，步骤名 reconcile），一批最多 BATCH 条，逐条判「已办 / 已回答（答案是什么）/ 不用做了 / 仍要本人」，附证据编号和原话。没有一条证据的条目不调模型
  check         脚本核对：证据原话必须在证据原文里逐字找得到（核不到就当没判）；用 AI 自己的话（会话回复、事件单、配置）判已了结的，把握要「高」才算；本人亲口说的，「中」也算
  decide        判「已办 / 已回答 / 不用做了」的：不再出现在「要你做的」「要你确认」，飞书多一小节「已对上账」一行一条写依据，网页折叠并注明依据，知识库日页多「已了结（对账）」一节；
                钱、对外承诺、账号、凭证这类（judge.OWNER_RE 认）：账本状态永远不自动改，只在条目历史里记一笔；本人自己的话说清了的，页面上仍然收起来（那是他自己的答案）；
                只有 AI 的话（会话回复、事件单）作依据的，不收起来，只在条目后面加一句「对账：……，请你确认」。判不准的照常推
  apply_ledger  发布成功后账本同步：已办 → done，不用做了 → dropped（都记 history，mode=reconcile，附依据）；已回答 → 只记一笔备注；钱和承诺类只记备注
出错降级：任何一步出错（读证据、调模型、解析）都只记日志、写 05c_对账.fail.json，原样发布（edit 一个字不动）；一批调用失败，这批的条目照常推。开关关着：不跑、不读、不改任何产出。

时刻都按本机时区（北京时间）。路径跟着环境变量走（SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT、SKEL_LEDGER），隔离拷贝里跑只写拷贝；读 answers.jsonl、会话记录、外接盘上的电脑线和微信原料都是只读。
重放：环境变量 RECONCILE_ASOF="2026-10-20 18:00" 把「现在」设成过去某一刻（会话记录、微信原料都截到这一刻）；RECONCILE_ANSWERS 换 answers.jsonl 的路径（测试用）。
"""
import argparse
import concurrent.futures as cf
import copy
import datetime as dt
import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import judge_probe as PB  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import llm  # noqa: E402
from tl import core  # noqa: E402

NAME = "05c_对账.json"
NAMES = ("05c_对账.json", "05c_对账.md", "05c_对账.fail.json")
PROMPT = os.path.join(HERE, "prompts", "reconcile.md")
STEP = "reconcile"

BATCH = 6                     # 每次调模型最多这么多条
PAR = 3                       # 批间并行最多这么多个
TOPK = 6                      # 每条最多留几条证据给模型
USER_K = 3                    # 其中本人亲口说的最多留几条
OTHER_K = 3                   # AI 的回复最多留几条（事件单、会话状态、本机配置另外加）
REL_MIN = 3                   # 证据和条目的相似度（2 × 共有的英文词 + 共有的汉字二字组）至少这么高才算沾边
DOC_CHARS = 420               # 一条证据最多给模型这么多字（长的只留和这条最相关的几句）
MAX_DOC = 1500                # 一条证据原文最多读这么多字（其余丢掉；核原话也在这段里核）
MAX_ITEMS = 40                # 一轮最多对账这么多条
WX_GAP = 20 * 60              # 本人给同一个人连着发的微信，间隔不超过这么多秒的并成一段
TITLE_BOOST = 3               # 证据的会话标题 / 微信联系人名整个出现在条目文字里，相似度加这么多（答案常常是在原来那个会话里、对着 AI 的提问答的，字面上和条目对不上）
PC_REPLY_MIN_REL = 8          # AI 的回复要更相关才留（回复多、话长，容易沾边）；明说「已完成」的放宽到 REL_DONE
REL_DONE = 5
OWN_WHO = ("", "本人", "我", "用户", "用户本人")
ACTIONS = ("settle", "annotate", "none")
VERDICTS = ("done", "answered", "dropped", "open")
SETTLED_VERDICTS = ("done", "answered", "dropped")
CONFS = ("高", "中", "低")
USER_SRC = ("answer", "pc_human", "wechat_me", "ledger")          # 本人亲口说的、亲手点的（优先于 AI 的转述）
AI_SRC = ("pc_reply", "ticket", "session", "config")
SRC_ZH = {"answer": "回复", "pc_human": "对电脑 AI 说", "pc_reply": "AI 回复", "wechat_me": "微信", "ledger": "账本", "ticket": "事件单", "session": "会话", "config": "本机配置"}
DONE_RE = re.compile(r"已提交|已发布|已完成|已上线|已修复|已部署|已合并|已装好|已配置|已关单|已删除|已发出|已发送|搞定|做完了|办完了|已经办|已办")
STOP_BIGRAMS = set("一个 这个 那个 可以 我们 你们 他们 已经 需要 没有 什么 不是 因为 所以 如果 但是 然后 就是 还是 之前 现在 今天 明天 昨天 本人 电脑 手机 微信 一下 问题 东西 时候 应该 可能 这样 那么 怎么 为什么 一些 需要 或者 以及 其实 还有 也是 不要 看看 知道 觉得 比如 一直 之后 以后 这些 那些 这种 里面 上面 下面 开始 结束 事情 事儿 已经".split())
STOP_ASCII = {"the", "and", "for", "with", "this", "that", "から", "http", "https", "www", "com"}
ASCII_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}|\d{3,}")
CJK_RE = re.compile(r"[一-鿿]+")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _s(x):
    return str(x if x is not None else "").strip()


def norm(s):
    return re.sub(r"[\W_]+", "", _s(s)).lower()


def clip(s, n):
    """进材料和结果文件的外部文字：隐去密钥、遮长数字；截断（只给模型和结果文件看，不给本人看的话不在这里截）。"""
    return PB.scrub(s, n)


def iclip(s, n):
    """条目自己的文字（整理出来、本来就要推给本人的）：只照研判的规矩遮密钥和长数字，不用 clip 里的「密码：xxx」那条（会把「数据库密码：08:47 AI 说……」里的时刻当成密码吞掉）。"""
    return J.clip(s, n)


def tidy(s, n):
    """给本人看的短句：不超过 n 字原样；超了退到 n 字以内最后一个标点处，没有标点就返回截断的前 n 字（不加省略号，本人不要半句）。"""
    s = re.sub(r"\s+", " ", _s(s))
    if len(s) <= n:
        return s
    cut = max((s.rfind(c, 0, n) for c in "。；;！!？?，,、"), default=-1)
    return s[:cut].rstrip("。；;！!？?，,、 ") if cut >= max(4, n // 3) else s[:n]


def hm(ts):
    return time.strftime("%H:%M", time.localtime(ts)) if ts else ""


def mdhm(ts):
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else ""


# ---------------------------------------------------------------- 时刻
def parse_ts(v, default_day=None):
    """epoch 秒 / 毫秒 / 'YYYY-MM-DD HH:MM[:SS]' / ISO / 'HH:MM'（要给 default_day）→ epoch 秒；读不懂返回 None。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return x / 1000 if x > 1e11 else x
    t = _s(v)
    if re.fullmatch(r"\d{9,13}(\.\d+)?", t):
        return parse_ts(float(t))
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return time.mktime(time.strptime(t[:19] if "T" in t or t.count(":") > 1 else t[:16], f))
        except ValueError:
            continue
    try:
        x = dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
        return x.timestamp() if x.tzinfo else time.mktime(x.timetuple())
    except ValueError:
        pass
    if default_day and re.fullmatch(r"\d{1,2}:\d{2}", t):
        return parse_ts(f"{default_day} {int(t.split(':')[0]):02d}:{t.split(':')[1]}")
    return None


def asof_ts(asof=None):
    """现在（重放时是 RECONCILE_ASOF）。asof 可以是 epoch、字符串。"""
    v = asof if asof is not None else os.environ.get("RECONCILE_ASOF")
    return parse_ts(v) if v else time.time()


def mode_cut_ts(day, mode, cutoff=None):
    """这一轮材料的截止：noon = 当天 cutoff（默认 13:00），night = 次日 0 点。"""
    if mode == "night" or not cutoff:
        d = dt.date.fromisoformat(day) + (dt.timedelta(days=1) if mode == "night" else dt.timedelta(0))
        return time.mktime(d.timetuple()) + (0 if mode == "night" else 13 * 3600)
    return parse_ts(f"{day} {cutoff}")


def line_root():
    return os.path.join(core.DISK, "个人记录")


def line_cut(line, day, fallback):
    """电脑线 / 微信线这次交付的截止（覆盖说明里的 window），返回 (epoch, 说明)。
    覆盖说明在、能读出截止：取它和 fallback（这一轮材料截止）里早的那个；不在或读不出：返回当天 0 点（当作这条线整天都没交），说明里写明。"""
    p = os.path.join(line_root(), line, "覆盖", f"{day}.json")
    day0 = time.mktime(dt.date.fromisoformat(day).timetuple())
    try:
        w = (json.load(open(p, encoding="utf-8")).get("window") or {})
    except (OSError, ValueError):
        return day0, f"{line}线 {day} 没有覆盖说明，按整天都没交付算（从当天 0 点起读）"
    end = parse_ts(w.get("to") or w.get("end"))
    if end is None:
        return day0, f"{line}线覆盖说明里读不出截止，按整天都没交付算"
    return min(end, fallback), f"{line}线这次交付到 {mdhm(end)}"


def windows(day, mode, cutoff=None, asof=None, pc_cut=None, wx_cut=None):
    """每个来源从哪个时刻算「截止之后」。返回 {asof, mode_cut, pc, wx, answers, notes}（epoch 秒）。pc_cut、wx_cut 可手动给（重放过去的中午那轮：覆盖说明已被夜里的版本盖掉时用）。"""
    now = asof_ts(asof)
    mc = mode_cut_ts(day, mode, cutoff)
    notes = []
    if pc_cut is not None:
        pc = parse_ts(pc_cut, day) if not isinstance(pc_cut, (int, float)) else float(pc_cut)
        notes.append(f"电脑线截止手动指定：{mdhm(pc)}")
    else:
        pc, n = line_cut("电脑", day, mc)
        notes.append(n)
    if wx_cut is not None:
        wx = parse_ts(wx_cut, day) if not isinstance(wx_cut, (int, float)) else float(wx_cut)
        notes.append(f"微信截止手动指定：{mdhm(wx)}")
    else:
        wx, n = line_cut("微信", day, mc)
        notes.append(n)
    return {"asof": now, "mode_cut": mc, "pc": pc, "wx": wx, "answers": mc, "notes": notes}


# ---------------------------------------------------------------- 证据：只读
def mk_doc(src, ts, who, where, text, **kw):
    d = {"src": src, "ts": ts, "who": who, "where": where, "text": clip(text, MAX_DOC)}
    d.update(kw)
    return d


def answers_path():
    p = os.environ.get("RECONCILE_ANSWERS")
    if p:
        return p
    return os.path.join(core.phone_base(os.environ.get("PHONE_ID", "main")), "reports", "answers.jsonl")


def answer_ts(rec):
    """一条回复的时刻。web-<毫秒>、om_ 开头的飞书回复（time 字段）、manual-YYYYMMDD-N（time 可能只有 HH:MM，日期从编号里取）。"""
    mid = _s(rec.get("message_id"))
    m = re.fullmatch(r"web-(\d{12,14})", mid)
    if m:
        return int(m.group(1)) / 1000
    day = None
    m = re.fullmatch(r"manual-(\d{4})(\d{2})(\d{2})-\d+", mid)
    if m:
        day = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    t = parse_ts(rec.get("time"), day or rec.get("day"))
    return t


def answer_where(rec):
    if _s(rec.get("kind")) == "tag":
        return "网页标签"
    if _s(rec.get("source")) == "web":
        return "网页反馈"
    if _s(rec.get("message_id")).startswith("manual-"):
        return "会话里说的"
    return "飞书回复"


def read_answers(since, until, path=None):
    """answers.jsonl 里时间在 (since, until] 的回复 → 证据。网页标签只作提示（账本当场就改了，账本那一路另有证据），仍然读进来：「写一句」的备注是本人的话。"""
    out = []
    try:
        with open(path or answers_path(), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        ts = answer_ts(r)
        if ts is None or not (since < ts <= until):
            continue
        text = _s(r.get("text"))
        if not text or _s(r.get("tag")) in L.WEB_VOTES:          # 对研判建议点「同意 / 不同意」只是表态，不是办完也不是答案（learn 另有处理）
            continue
        if _s(r.get("kind")) == "tag" and _s(r.get("note")):
            text = f"本人在网页上给待办「{_s(r.get('ledger_id'))}」写了一句：{_s(r.get('note'))}" if not text.startswith("【") else text
        out.append(mk_doc("answer", ts, "本人", answer_where(r), text, mid=_s(r.get("message_id")),
                          ledger_id=_s(r.get("ledger_id")), tag=_s(r.get("tag")),
                          kind=_s(r.get("kind")), applied=r.get("source") == "web" and r.get("applied") is True))
    return out


_CHAT = None


def pc_chat():
    """复用 pcline/chat.py（只读：Claude 读 ~/.claude/projects，Codex 读 ~/.codex 的库和 rollout）；不改 pcline。导入失败抛异常，由调用方降级。"""
    global _CHAT
    if _CHAT is None:
        d = os.path.join(ROOT, "pcline")
        if not os.path.isdir(d):
            raise RuntimeError(f"找不到 {d}")
        added = d not in sys.path
        if added:
            sys.path.append(d)                 # 放最后：scripts 里有同名的 understand.py、run.py，不能盖掉
        try:
            import chat as _c  # noqa: E402
        finally:
            if added and d in sys.path:
                sys.path.remove(d)
        _CHAT = _c
    return _CHAT


HUMAN_KINDS = ("prompt", "queued", "answer", "deny", "feishu", "forwarded", "queued_unmatched")      # forwarded：别处转进电脑会话的本人原话（pc.chat.forward_patterns 命中），和 feishu 一样算本人说的


def read_pc(since, until, say=log):
    """电脑上本人对 AI 说的话（Claude + Codex）和 AI 每轮最后的回复，窗口 (since, until]。出错返回已读到的部分并记日志。"""
    out = []
    try:
        chat = pc_chat()
    except Exception as e:  # noqa: BLE001
        say(f"  对账：读不了 pcline（{type(e).__name__}: {e}），电脑上的话没读")
        return out
    for tool, fn in (("claude", chat.collect_claude), ("codex", chat.collect_codex)):
        try:
            res = fn(since, until)
        except Exception as e:  # noqa: BLE001
            say(f"  对账：读 {tool} 会话记录出错（{type(e).__name__}: {e}），这一路没读")
            continue
        titles = {}
        for k in ("sessions", "threads_all"):
            for sid, info in (res.get(k) or {}).items():
                if isinstance(info, dict):
                    titles[sid] = _s(info.get("title") or info.get("title_in_transcript") or info.get("thread_name") or info.get("name"))
        for h in res.get("human") or []:
            if h.get("kind") not in HUMAN_KINDS or not _s(h.get("text")) or not (since < h["ts"] <= until):
                continue
            title = _s(h.get("session_title") or titles.get(h.get("session_id")) or "未命名")
            out.append(mk_doc("pc_human", h["ts"], "本人", f"会话「{title[:20]}」", h["text"], sid=h.get("session_id"), tool=tool, title=title))
        for r in (res.get("replies") or []) + (res.get("bg_replies") or []):
            if not _s(r.get("text")) or not (since < r["ts"] <= until):
                continue
            out.append(mk_doc("pc_reply", r["ts"], "AI", f"会话「{_s(r.get('session_title') or titles.get(r.get('session_id')) or '未命名')[:20]}」", r["text"], sid=r.get("session_id"), tool=tool))
    return out


def wx_raw_dirs(day, since, until):
    """微信原料里可能含 (since, until] 的日子：since 那天到 until 那天。"""
    d0, d1 = dt.date.fromtimestamp(since), dt.date.fromtimestamp(until)
    out, d = [], d0
    while d <= d1:
        out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def read_wechat(day, since, until):
    """微信原料里本人自己发出的话（from == me，文字），时间在 (since, until]。原料是 Windows 那台每天 0:40（整天）、中午 12:30 交的：还没交的那段读不到，不报错。"""
    out = []
    for d in wx_raw_dirs(day, since, until):
        for p in glob.glob(os.path.join(line_root(), "微信", "原料", d, "chats", "*.json")):
            try:
                j = json.load(open(p, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            name = _s(j.get("remark") or j.get("name") or j.get("nick") or os.path.basename(p).split("__")[0])
            mine = sorted(((float(m["ts"]), _s(m["text"])) for m in j.get("messages") or []
                           if m.get("from") == "me" and m.get("kind") == "text" and isinstance(m.get("ts"), (int, float)) and since < m["ts"] <= until and _s(m.get("text"))))
            groups = []
            for t, x in mine:                    # 同一个人、间隔不到 WX_GAP 的连着发的话并成一段（一句一条太碎，对不上条目；答案常常是连着几句）
                if groups and t - groups[-1][-1][0] <= WX_GAP and sum(len(y) for _, y in groups[-1]) < MAX_DOC - 200:
                    groups[-1].append((t, x))
                else:
                    groups.append([(t, x)])
            for g in groups:
                text = g[0][1] if len(g) == 1 else "\n".join(f"{hm(t)} {x}" for t, x in g)
                out.append(mk_doc("wechat_me", g[0][0], "本人", f"微信·{name[:12]}", text, title=name))
    return out


def gather(day, win, say=log, pc_fn=None, wx_fn=None, ans_fn=None):
    """所有「截止之后」的证据 → (池, 统计)。每个来源出错只记日志、这一路空着。去重：同一句话（飞书转进电脑线的）只留一条本人的。"""
    pool, st = [], {}
    now = win["asof"]
    for key, since, fn in (("answer", win["answers"], ans_fn or (lambda a, b: read_answers(a, b))), ("pc", win["pc"], pc_fn or (lambda a, b: read_pc(a, b, say))),
                           ("wechat", win["wx"], wx_fn or (lambda a, b: read_wechat(day, a, b)))):
        t0 = time.time()
        try:
            docs = fn(since, now)
        except Exception as e:  # noqa: BLE001
            say(f"  对账：读证据 {key} 出错（{type(e).__name__}: {e}），这一路没读")
            docs, st[key + "_error"] = [], f"{type(e).__name__}: {e}"[:160]
        st[key] = len(docs)
        pool += docs
        say(f"  对账：证据 {key}：{len(docs)} 条（{mdhm(since)} → {mdhm(now)}，{time.time() - t0:.1f} 秒）")
    seen, out = set(), []
    for d in sorted(pool, key=lambda d: d["ts"] or 0):
        k = (d["src"] in USER_SRC, norm(d["text"])[:80])         # 同一句话只留一条（飞书转进电脑线的；AI 回复在 replies 和 bg-replies 里各有一份）
        if k in seen:
            continue
        seen.add(k)
        out.append(d)
    st["total"] = len(out)
    return out, st


# ---------------------------------------------------------------- 要对账的条目
def is_sensitive(text, judge=None):
    """涉及钱、对外承诺、账号、凭证（同研判 judge.OWNER_RE），或研判说「你来定」：账本状态不自动改。"""
    if J.OWNER_RE.search(_s(text)):
        return True
    adv = (judge or {}).get("advice") if isinstance(judge, dict) else None
    return bool(isinstance(adv, dict) and adv.get("owner_decides"))


def todo_visible(t):
    """放进「要你做的」的：show、不是待确认、归本人（agent_todo 开着时 owner 为 AI / 对方的不算）。"""
    from skel import publish as P
    return bool(t.get("show")) and t.get("status") != "待确认" and P.todo_group(t) == "本人"


def thread_title(edit, tid):
    for t in edit.get("threads") or []:
        if t.get("id") == tid:
            return _s(t.get("title"))
    return ""


def ledger_of(edit, ledger, text, lid, entry=None):
    """条目在账本里的对应项（按编号，再按文字相似 ≥ 0.75）；没有返回 None。"""
    lid = lid or (entry or {}).get("ledger_id") or ""
    x = L.find_item(ledger, lid, text, min_sim=0.75)
    return x


def collect(edit, ledger, day):
    """(items, over)：要对账的条目。item = {id, kind_of: todo|question|ledger, ref（edit 里的位置）, text, ctx（给匹配用的文字）, hist（账本条目的记录）, led（账本里的对应项或 None）,
    sensitive, in_feishu}。编号：待办 T<序号>、问题 Q<序号>、挂着的事 G<序号>。"""
    items = []
    ledger = ledger or {"items": []}
    pair = L.pair_todos(edit)                       # 账本变化条目 → 待办
    entry_of_todo = {k: edit["ledger"][j] for j, k in pair.items()}
    paired_entries = set(pair)
    for k, t in enumerate(edit.get("todos") or []):
        if not todo_visible(t):
            continue
        e = entry_of_todo.get(k)
        led = ledger_of(edit, ledger, t.get("text"), t.get("ledger_id"), e)
        ctx = " ".join([t.get("text", ""), t.get("src", ""), thread_title(edit, t.get("thread")), t.get("who", "") if t.get("who") not in OWN_WHO else "",
                        ((t.get("judge") or {}).get("advice") or {}).get("do", "")])
        items.append({"id": f"T{k}", "kind_of": "todo", "ref": k, "text": t.get("text", ""), "ctx": ctx, "who": t.get("who", ""), "kind": t.get("kind", ""), "src": t.get("src", ""),
                      "when": t.get("when", ""), "judge": t.get("judge") or {}, "led": led, "entry": e, "sensitive": is_sensitive(t.get("text"), t.get("judge")) or t.get("kind") == "承诺",
                      "thread": thread_title(edit, t.get("thread")), "in_feishu": True})
    for k, q in enumerate(edit.get("questions") or []):
        txt = q.get("q", "")
        ctx = " ".join([txt, q.get("about", ""), q.get("why", ""), thread_title(edit, q.get("thread"))])
        items.append({"id": f"Q{k}", "kind_of": "question", "ref": k, "text": txt, "ctx": ctx, "about": q.get("about", ""), "why": q.get("why", ""), "guess": q.get("guess", ""),
                      "led": None, "entry": None, "judge": {}, "sensitive": is_sensitive(" ".join([txt, q.get("about", ""), q.get("why", "")])),
                      "thread": thread_title(edit, q.get("thread")), "in_feishu": True})
    for j, e in enumerate(edit.get("ledger") or []):
        jd = e.get("judge") or {}
        if j in paired_entries or jd.get("stage") != "还剩" or jd.get("owner") in ("AI", "对方") or e.get("change") == "done" or e.get("status") in ("done", "dropped"):
            continue
        led = ledger_of(edit, ledger, e.get("text"), e.get("ledger_id"), e)
        ctx = " ".join([e.get("text", ""), (jd.get("advice") or {}).get("do", ""), jd.get("remaining", "")[:80]])
        items.append({"id": f"G{j}", "kind_of": "ledger", "ref": j, "text": e.get("text", ""), "ctx": ctx, "who": e.get("who", ""), "judge": jd, "led": led, "entry": e,
                      "sensitive": is_sensitive(e.get("text"), jd), "thread": "", "in_feishu": False})
    over = [it["id"] for it in items[MAX_ITEMS:]]
    for it in items:
        it["hist"] = [(_s(h.get("day")), _s(h.get("note"))) for h in ((it.get("led") or {}).get("history") or [])[-4:] if _s(h.get("note"))]
    return items[:MAX_ITEMS], over


# ---------------------------------------------------------------- 粗筛
def tokens(text):
    """(英文词和数字串, 汉字二字组)，去掉很常用的。"""
    t = _s(text)
    asc = {w.lower() for w in ASCII_RE.findall(t) if not re.fullmatch(r"20\d{6}", w)} - STOP_ASCII
    bg = set()
    for run in CJK_RE.findall(t):
        for i in range(len(run) - 1):
            b = run[i:i + 2]
            if b not in STOP_BIGRAMS:
                bg.add(b)
    return asc, bg


def common_bigrams(pool):
    """到处都是的二字组（「可以」「我们」之类的口头语）：从本人亲口说的话里数，出现在 12% 以上的算，样本太少（< 20 条）不过滤。
    不拿 AI 的回复数：今天一直在聊的话题（比如「数据库密码」）在 AI 的回复里天天出现，数下来会被当成常用词，本人那句「密码不换了」就匹配不上了。"""
    docs = [d for d in pool if d["src"] in USER_SRC]
    if len(docs) < 20:
        return set()
    df = {}
    for d in docs:
        for b in tokens(d["text"])[1]:
            df[b] = df.get(b, 0) + 1
    return {b for b, c in df.items() if c / len(docs) >= 0.12}


def relevance(item_tok, doc, common, ctx=""):
    """条目和证据的相似度：2 × 共有的英文词 + 共有的汉字二字组（去掉口头语）。本人在某个会话里说的话，会话标题也算进证据文字（他是对着那个会话里 AI 的提问答的）；
    会话标题 / 微信联系人名整个出现在条目文字里的，再加 TITLE_BOOST。"""
    ia, ib = item_tok
    title = _s(doc.get("title"))
    da, db = tokens(doc["text"] + (" " + title if doc["src"] == "pc_human" else ""))
    r = 2 * len(ia & da) + len((ib & db) - common)
    if len(title) >= 2 and title in ctx:
        r += TITLE_BOOST
    return r


def split_sentences(text):
    """按标点切成小句（句号、问号、分号、换行、逗号都算；标点留在前一句末尾）。语音转写常常一个句号都没有，只按句号切就是一整坨。"""
    parts = [p for p in re.split(r"(?<=[。！？!?；;\n，,])", text) if p.strip()]
    return parts or [text]


def excerpt(text, item_tok, n=DOC_CHARS):
    """长证据只留和这条最相关的几小句（连带前后各一句，按原顺序拼）；不长原样返回。"""
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) <= n:
        return text
    sents = split_sentences(text)
    toks = [tokens(x) for x in sents]
    sc = [2 * len(item_tok[0] & a) + len(item_tok[1] & b) for a, b in toks]
    order = sorted(range(len(sents)), key=lambda i: -sc[i])
    keep, used = set(), 0
    for i in order:
        if sc[i] <= 0 and keep:
            break
        for j in (i, i - 1, i + 1):
            if 0 <= j < len(sents) and j not in keep and used + len(sents[j]) <= n * 1.15:
                keep.add(j)
                used += len(sents[j])
        if used >= n:
            break
    out = "".join(sents[i] for i in sorted(keep)).strip()
    return out if out else text[:n]


def shortlist(item, pool, common=None, k=TOPK):
    """条目 → 最相关的证据 [(相似度, doc)]：本人亲口说的最多留 USER_K 条、别的（AI 的回复）最多 OTHER_K 条，总共不超过 k 条。
    分开留是因为 AI 的回复又长又啰嗦，字面重合天然比本人一两句话高，混在一起排会把本人的话挤掉。AI 的回复要更相关、或明说「已完成」才留。"""
    common = common if common is not None else common_bigrams(pool)
    tok = tokens(item["ctx"])
    users, others = [], []
    for d in pool:
        rel = relevance(tok, d, common, item["ctx"])
        if d["src"] == "pc_reply":
            if rel < PC_REPLY_MIN_REL and not (rel >= REL_DONE and DONE_RE.search(d["text"])):
                continue
        elif rel < REL_MIN:
            continue
        (users if d["src"] in USER_SRC else others).append((rel, d["ts"] or 0, d))
    users.sort(key=lambda r: (-r[0], -r[1]))
    others.sort(key=lambda r: (-r[0], -r[1]))
    pick = users[:USER_K] + others[:max(0, min(OTHER_K, k - len(users[:USER_K])))]
    pick.sort(key=lambda r: (-r[0], -r[1]))
    return [(rel, d) for rel, _, d in pick[:k]]


# ---------------------------------------------------------------- 账本这一路（脚本判，不调模型）
def hist_closed_ts(led):
    """账本条目最后一次关掉（done / dropped）的时刻：最后一条 status 是关掉的记录有 at（网页标签）用 at，只有日期就算那天的最后一刻；没有记录用 closed 日期。"""
    for h in reversed(led.get("history") or []):
        if h.get("status") in ("done", "dropped"):
            t = parse_ts(h.get("at"))
            if t:
                return t
            d = _s(h.get("day"))[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                return parse_ts(f"{d} 23:59:59")
    d = _s(led.get("closed"))[:10]
    return parse_ts(f"{d} 23:59:59") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else None


def ledger_verdict(item, win):
    """账本里这条（或同一件事）现在的状态已变：已办 / 不用做了（截止之后才关的）→ 直接给结论，不调模型。等对方 → 只提示。没有变化返回 None。"""
    led = item.get("led")
    if not led:
        return None
    st = led.get("status")
    if st in ("done", "dropped"):
        ct = hist_closed_ts(led)
        if ct is None or ct <= win["answers"] or ct > win["asof"] + 1:
            return None
        last = next((h for h in reversed(led.get("history") or []) if h.get("status") == st), {})
        note = _s(last.get("note")) or ("已办" if st == "done" else "不用做了")
        doc = mk_doc("ledger", ct, "本人", "账本", f"账本里这条现在是{'已办' if st == 'done' else '不用做了'}：{note}", ledger_id=led.get("id"), note=note)
        return {"verdict": "done" if st == "done" else "dropped", "answer": note if len(note) <= 40 else ("已办" if st == "done" else "不用做了"), "confidence": "高",
                "evidence": [{"doc": doc, "quote": tidy(note, 30)}], "why": "账本里这条在截止之后被标成" + ("已办" if st == "done" else "不用做了"), "by": "ledger"}
    if st == "waiting" and item["kind_of"] == "todo" and item.get("kind") != "等对方":
        return {"verdict": "waiting", "answer": f"账本里这条现在是「在等{led.get('who') or '对方'}」", "confidence": "高", "evidence": [], "why": "账本状态是 waiting", "by": "ledger"}
    return None


# ---------------------------------------------------------------- 调模型
def doc_label(d):
    if d["src"] in ("ticket", "config", "session"):
        return f"{d['where'] or SRC_ZH[d['src']]}（截至现在的状态，不是某一刻说的话）"
    return f"{mdhm(d['ts'])} {d['who']}·{d['where']}"


def item_block(item, docs):
    """一条的材料：条目本身 + 证据 E1…（单读也看得懂）。"""
    kd = {"todo": "要推给本人的待办", "question": "要问本人的问题", "ledger": "网页上挂着的事（还剩）"}[item["kind_of"]]
    out = [f"#### [{item['id']}] {kd}", f"文字：{iclip(item['text'], 200)}"]
    if item["kind_of"] == "todo":
        bits = [x for x in (f"谁：{item['who']}" if item.get("who") and item["who"] not in OWN_WHO else "", f"类型：{item['kind']}" if item.get("kind") else "",
                            f"时间：{item['when']}" if item.get("when") else "", f"出处：{iclip(item['src'], 80)}" if item.get("src") else "") if x]
        if bits:
            out.append("；".join(bits))
    elif item["kind_of"] == "question":
        out += [f"问的是：{iclip(item['about'], 80)}" if item.get("about") else "", f"为什么问：{iclip(item['why'], 100)}" if item.get("why") else "", f"AI 的猜测：{iclip(item['guess'], 80)}" if item.get("guess") else ""]
    jd = item.get("judge") or {}
    if jd.get("remaining") or (jd.get("advice") or {}).get("do"):
        out.append(f"研判当时的说法：{iclip(jd.get('remaining'), 120)}" + (f"；建议：{iclip(jd['advice']['do'], 80)}" if (jd.get("advice") or {}).get("do") else ""))
    if item.get("hist"):
        out.append("账本里的记录：" + "；".join(f"{d} {iclip(n, 70)}" for d, n in item["hist"][-3:]))
    if item.get("ledger_hint"):
        out.append("账本现在的状态：" + item["ledger_hint"]["answer"])
    out.append("证据（都是整理材料截止之后才出现的）：")
    for n, (_, d, ex) in enumerate(docs, 1):
        out.append(f"[E{n}] {doc_label(d)}：{ex}")
    return "\n".join(x for x in out if x)


def read_prompt():
    with open(PROMPT, encoding="utf-8") as f:
        return prconfig.fill_owner(f.read())


def build_prompt(batch, day, mode, win):
    """batch = [(item, [(相似度, doc, 摘录)])]。"""
    head = read_prompt().replace("{day}", day).replace("{mode}", "中午" if mode == "noon" else "凌晨").replace("{asof}", mdhm(win["asof"])).replace("{cut}", mdhm(win["mode_cut"]))
    return head + "\n\n===== 材料 =====\n\n" + "\n\n".join(item_block(it, ds) for it, ds in batch)


def extract_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    err = "没有花括号"
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
            err = "顶层不是对象"
        except ValueError as e:
            err = str(e)
    raise ValueError(f"{err}；开头 {t[:60]!r}")


def ask_json(prompt, cwd=None, attempts=2):
    """调一次模型，解析 JSON；出错或解析失败再来一次（最多 attempts 次）。返回 (dict, 用量)；全失败抛 RuntimeError。"""
    tot = {"seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0, "calls": 0}
    extra, last = "", ""
    for _ in range(attempts):
        res = llm.run(STEP, prompt + extra, cwd=cwd)
        tot["calls"] += 1
        for k in ("seconds", "cost", "input_tokens", "output_tokens"):
            tot[k] += res.get(k) or 0
        if not res.get("ok"):
            last = f"调用出错：{_s(res.get('error'))[:160]}"
            continue
        try:
            return extract_json(res["result"]), tot
        except ValueError as e:
            last = f"输出不是合法 JSON：{str(e)[:120]}"
            extra = f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
    raise RuntimeError(last or "没有结果")


def norm_row(raw, item, docs):
    """模型对一条的回答 → 规整后的结论；证据原话在证据原文里逐字找不到的丢掉，没有可信证据的降成 open。返回 dict(verdict, answer, confidence, evidence[{doc, quote}], why, by, note)。"""
    verdict = _s(raw.get("verdict")).lower()
    verdict = {"settled": "done", "已办": "done", "已回答": "answered", "不用做了": "dropped", "仍要本人": "open", "waiting": "open"}.get(verdict, verdict)
    conf = _s(raw.get("confidence"))
    conf = conf if conf in CONFS else "低"
    out = {"verdict": verdict if verdict in VERDICTS else "open", "answer": clip(raw.get("answer"), 120), "confidence": conf, "evidence": [], "why": clip(raw.get("why"), 100), "by": "llm", "note": ""}
    if out["verdict"] == "open":
        return out
    by_e = {f"E{n}": d for n, (_, d, _) in enumerate(docs, 1)}
    for ev in raw.get("evidence") or []:
        if not isinstance(ev, dict):
            continue
        d = by_e.get(_s(ev.get("e")).upper())
        q = _s(ev.get("quote"))
        if d is None or len(norm(q)) < 4:
            continue
        if norm(q) not in norm(d["text"]):
            out["note"] = (out["note"] + f"；引文核不到：{clip(q, 30)}").lstrip("；")
            continue
        out["evidence"].append({"doc": d, "quote": q})
    if not out["evidence"]:
        out.update(verdict="open", note=(out["note"] + "；没有核得上的证据，按仍要本人处理").lstrip("；"), confidence="低")
        return out
    if out["verdict"] in ("answered",) and not out["answer"]:
        out.update(verdict="open", note="已回答但没写答案，按仍要本人处理", confidence="低")
    return out


def judge_batch(n, nb, batch, day, mode, win, cwd, say):
    prompt = build_prompt(batch, day, mode, win)
    say(f"  对账批 {n}/{nb} 开始（{len(batch)} 条，提示词 {len(prompt)} 字）")
    raw, tot = ask_json(prompt, cwd=cwd)
    say(f"  对账批 {n}/{nb} 完成 {tot['seconds']:.0f} 秒 ${tot['cost']:.3f}")
    rows = {}
    got = {_s(r.get("id")): r for r in (raw.get("items") or []) if isinstance(r, dict)}
    for it, ds in batch:
        r = got.get(it["id"])
        rows[it["id"]] = norm_row(r, it, ds) if r is not None else None
    return rows, tot


# ---------------------------------------------------------------- 决定
def decide(item, row):
    """规整后的结论 → 怎么处理：settle（收起来、写依据）| annotate（留着、加一句提示）| none。
    规矩：证据里有本人亲口说的（回复、对电脑 AI 说的、微信、账本里本人点的），把握「中」以上算数；只有 AI 的话（会话回复、事件单、本机配置），要「高」；
    涉及钱、承诺、账号、凭证的：账本状态永远不自动改；有本人亲口的话页面上收起来，只有 AI 的话就只加提示、不收起来。"""
    if not row or row["verdict"] not in SETTLED_VERDICTS or not row["evidence"]:
        return "none", False
    user_voice = any(e["doc"]["src"] in USER_SRC for e in row["evidence"])
    ok = row["confidence"] == "高" or (row["confidence"] == "中" and user_voice)
    if not ok:
        return "none", user_voice
    if item["sensitive"] and not user_voice:
        return "annotate", user_voice
    return "settle", user_voice


def basis_text(row, n=1):
    """依据一句话：「本人 14:31 网页反馈：「原话」」。"""
    out = []
    for e in row["evidence"][:n]:
        d = e["doc"]
        if d["src"] == "ledger":
            out.append(f"账本 {mdhm(d['ts'])} 本人标了：{tidy(d.get('note') or e['quote'], 30)}")
            continue
        who = "本人" if d["src"] in USER_SRC else d["who"]
        when = f"{mdhm(d['ts'])} " if d["ts"] else ""
        out.append(f"{who} {when}{d['where']}：「{tidy(e['quote'], 30)}」")
    return "；".join(out)


def src_short(row):
    """依据的来源短名，飞书里用：网页 / 飞书 / 会话 / 微信 / 账本 / 事件单。"""
    d = row["evidence"][0]["doc"]
    if d["src"] == "answer":
        return {"网页反馈": "网页", "网页标签": "网页", "会话里说的": "会话里说的", "飞书回复": "飞书"}.get(d["where"], d["where"])
    return {"pc_human": "会话", "pc_reply": "会话", "wechat_me": "微信", "ledger": "账本", "ticket": "事件单", "session": "会话", "config": "配置"}.get(d["src"], "")


def verdict_zh(row):
    return {"done": "已办", "answered": "已回答", "dropped": "不用做了"}.get(row["verdict"], "")


def short_label(item):
    """飞书「已对上账」里这条的名字：问题用它所属那件事的标题，待办取第一个冒号、逗号前面的话。"""
    if item["kind_of"] == "question" and item.get("thread"):
        return tidy(item["thread"], 16)
    head = re.split(r"[：:，,；;（(]", _s(item["text"]))[0]
    head = re.sub(r"^(交给 AI|回答电脑 AI|AI)\s*[：:]?", "", head).strip() or _s(item["text"])
    return tidy(head, 16)


def result_line(item, row):
    """「结果」一小句：已办 / 不用做了 / 答案是什么。"""
    ans = tidy(row.get("answer"), 26)
    if row["verdict"] == "done":
        return ans if ans and ans not in ("已办", "已完成") else "已办"
    if row["verdict"] == "dropped":
        return ans if ans and "不" in ans else (f"不用做了（{ans}）" if ans else "不用做了")
    return ans or "已回答"


# ---------------------------------------------------------------- 对账主流程（不改 edit）
def run_judge(items, pool, win, day, mode, cwd, say=log, ledger=None, prober=None, judge_fn=None):
    """对每条条目找证据、判。返回 (rows{id: row}, 用量, 统计)。judge_fn 给测试用（替掉调模型：judge_fn(batch) → (rows, tot)）。
    顺序：账本这一路（脚本判）→ 粗筛本人的话 / 池 → 事件单、会话、本机配置（Prober）→ 一条证据都没有的不调模型 → 其余分批调 haiku → 核对。"""
    common = common_bigrams(pool)
    rows, batch_in, tot = {}, [], {"calls": 0, "seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0}
    stats = {"items": len(items), "ledger_direct": 0, "no_evidence": 0, "to_model": 0, "failed_batches": 0}
    for it in items:
        lv = ledger_verdict(it, win)
        if lv is not None and lv["verdict"] in SETTLED_VERDICTS:
            rows[it["id"]] = lv
            stats["ledger_direct"] += 1
            continue
        if lv is not None:
            it["ledger_hint"] = lv
        sl = shortlist(it, pool, common)
        extra = []
        if prober is not None:
            try:
                parts = [(day, it["text"]), (day, it.get("src", "")), (day, (it.get("led") or {}).get("text", ""))] + [(d or day, n) for d, n in it.get("hist") or []]
                for ev in prober.evidence_for(parts):
                    if ev.get("ok"):
                        kind = {"ticket": "ticket", "session": "session", "config": "config"}.get(ev["kind"])
                        if kind:
                            extra.append(mk_doc(kind, None, "系统" if kind != "session" else "AI", ev.get("label", ""), ev["text"]))
            except Exception as e:  # noqa: BLE001
                say(f"  对账：{it['id']} 取事件单、会话证据出错（{type(e).__name__}），这一条只用别的证据")
        docs = [(s, d, excerpt(d["text"], tokens(it["ctx"]))) for s, d in sl] + [(0, d, excerpt(d["text"], tokens(it["ctx"]), 700)) for d in extra[:3]]
        it["n_evidence"] = len(docs)
        if not docs:
            rows[it["id"]] = None
            stats["no_evidence"] += 1
            continue
        batch_in.append((it, docs))
    stats["to_model"] = len(batch_in)
    batches = [batch_in[i:i + BATCH] for i in range(0, len(batch_in), BATCH)]
    if not batches:
        return rows, tot, stats
    run_one = judge_fn or (lambda n, b: judge_batch(n, len(batches), b, day, mode, win, cwd, say))
    with cf.ThreadPoolExecutor(min(PAR, len(batches))) as ex:
        futs = {ex.submit(run_one, n, b): (n, b) for n, b in enumerate(batches, 1)}
        for f in cf.as_completed(futs):
            n, b = futs[f]
            try:
                r, t = f.result()
            except Exception as e:  # noqa: BLE001  一批失败：这批的条目照常推
                stats["failed_batches"] += 1
                say(f"  对账批 {n} 失败（这批的条目照常推）：{type(e).__name__}: {str(e)[:200]}")
                for it, _ in b:
                    rows[it["id"]] = None
                continue
            rows.update(r)
            for k in tot:
                tot[k] += t.get(k, 0)
    return rows, tot, stats


def make_doc(day, mode, win, items, rows, tot, stats, pool_stats, over, model, ledger_note=""):
    """规整成 05c_对账.json 的内容。"""
    out_items = []
    for it in items:
        row = rows.get(it["id"])
        act, uv = decide(it, row) if row else ("none", False)
        if row and row["verdict"] in SETTLED_VERDICTS and act == "none" and row["evidence"]:
            act_note = "把握不够，照常推"
        else:
            act_note = ""
        rec = {"id": it["id"], "kind_of": it["kind_of"], "text": it["text"], "thread": it.get("thread", ""), "sensitive": it["sensitive"], "ledger_id": (it.get("led") or {}).get("id", ""),
               "in_feishu": it["in_feishu"], "n_evidence": it.get("n_evidence", 0)}
        if row:
            rec.update(verdict=row["verdict"], answer=row["answer"], confidence=row["confidence"], why=row["why"], by=row["by"], action=act, user_voice=uv, note=row.get("note", "") or act_note,
                       evidence=[{"src": e["doc"]["src"], "at": mdhm(e["doc"]["ts"]) if e["doc"]["ts"] else "", "ts": e["doc"]["ts"], "who": e["doc"]["who"], "where": e["doc"]["where"],
                                  "quote": e["quote"], "text": clip(e["doc"]["text"], 240)} for e in row["evidence"]])
            if act in ("settle", "annotate"):
                rec["label"] = short_label(it)
                rec["basis"] = basis_text(row)
                rec["result"] = result_line(it, row)
                rec["src_short"] = src_short(row)
                rec["when"] = hm(row["evidence"][0]["doc"]["ts"])
        else:
            rec.update(verdict="open", action="none", answer="", confidence="", why="", by="", evidence=[])
        out_items.append(rec)
    counts = {k: sum(1 for r in out_items if r.get("action") == k) for k in ACTIONS}
    counts.update(open=sum(1 for r in out_items if r.get("action") == "none"), items=len(out_items))
    return {"version": 1, "day": day, "mode": mode, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "asof": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(win["asof"])),
            "windows": {"材料截止": mdhm(win["mode_cut"]), "电脑线截止": mdhm(win["pc"]), "微信线截止": mdhm(win["wx"]), "回复和账本从": mdhm(win["answers"]), "读到": mdhm(win["asof"]), "说明": win["notes"]},
            "model": model, "pool": pool_stats, "stats": stats, "usage": {k: round(v, 4) if isinstance(v, float) else v for k, v in tot.items()}, "counts": counts,
            "over_limit": over, "items": out_items}


# ---------------------------------------------------------------- 落到 edit（原地改）
RC_KEY = "reconcile"


def judge_closed(old, stage, concl, conf):
    """已了结 / 本人已回复 的研判块（网页「挂着的事」和待办下面的小块用）：保留编号，去掉建议（建议没有意义了，也不再有「同意建议」按钮）。"""
    j = {"id": (old or {}).get("id", ""), "stage": stage, "conclusion": concl, "verdict": "不用你管", "confidence": conf, "reconcile": True}
    for k in ("same_as",):
        if (old or {}).get(k):
            j[k] = old[k]
    if not j["id"]:
        j.pop("id")
    return j


def apply_edit(edit, doc):
    """settle 的收起来（待办 show=false、status=已办、fold_reason 写依据；问题从 questions 拿掉；挂着的事研判改成已了结 / 本人已回复），annotate 的加提示。
    账本变化条目（edit["ledger"]）：只有不涉及钱、承诺的才改状态（已办 → done，不用做了 → dropped），其余只写备注。edit[RC_KEY] 记下做了什么，给飞书、日页用。原地改。"""
    settled, annotated, drop_q = [], [], []
    pair = L.pair_todos(edit)
    entry_of_todo = {k: edit["ledger"][j] for j, k in pair.items()}
    for r in doc["items"]:
        if r.get("action") not in ("settle", "annotate"):
            continue
        k = int(r["id"][1:])
        stage = "已了结" if r["verdict"] == "done" else "本人已回复"
        concl = clip(f"对账：{r['basis']}。{verdict_zh(r)}" + (f"：{r['answer']}" if r["verdict"] == "answered" and r.get("answer") else ""), 160)
        if r["action"] == "annotate":
            hint = f"对账：{r['when']} {r['evidence'][0]['who']}在{r['evidence'][0]['where']}说「{tidy(r['evidence'][0]['quote'], 16)}」，疑似{verdict_zh(r) or '已了结'}，请你确认"
            r["hint"] = hint
            if r["kind_of"] == "todo":
                edit["todos"][k][RC_KEY] = {"verdict": r["verdict"], "hint": hint}
            elif r["kind_of"] == "question":
                q = edit["questions"][k]
                q["guess"] = clip(f"{r['when']} {r['evidence'][0]['who']}在{r['evidence'][0]['where']}说「{tidy(r['evidence'][0]['quote'], 24)}」，应该是{result_line(r, r)}", 90)
            annotated.append(r)
            continue
        if r["kind_of"] == "todo":
            t = edit["todos"][k]
            t["show"], t["status"] = False, "已办"
            t["fold_reason"] = clip(f"对账已了结：{r['basis']}", 100)
            t[RC_KEY] = {"verdict": r["verdict"], "settled": True}
            t["judge"] = judge_closed(t.get("judge"), stage, concl, r["confidence"])
            e = entry_of_todo.get(k)
        elif r["kind_of"] == "question":
            drop_q.append(k)
            e = None
        else:
            e = edit["ledger"][k]
            e["judge"] = judge_closed(e.get("judge"), stage, concl, r["confidence"])
            e["show"] = False
        if e is not None:
            e["show"] = False
            e["note"] = clip(f"对账：{r['basis']}", 160)
            if not r["sensitive"]:
                if r["verdict"] == "done":
                    e["change"], e["status"] = "done", "done"
                elif r["verdict"] == "dropped":
                    e["change"], e["status"] = ("new" if e.get("change") == "new" else "progress"), "dropped"
            if isinstance(e.get("judge"), dict) and e["judge"]:          # 配上的账本条目也带研判：一起改成已了结，网页「挂着的事」里不再显示建议
                e["judge"] = judge_closed(e["judge"], stage, concl, r["confidence"])
        settled.append(r)
    for k in sorted(set(drop_q), reverse=True):
        del edit["questions"][k]
    if settled or annotated:
        edit[RC_KEY] = {"asof": doc["asof"], "settled": [{k: r.get(k) for k in ("id", "kind_of", "text", "label", "thread", "verdict", "result", "basis", "src_short", "when", "sensitive", "in_feishu", "ledger_id", "answer")} for r in settled],
                        "annotated": [{k: r.get(k) for k in ("id", "kind_of", "text", "verdict", "hint")} for r in annotated]}
    return edit


def rc_settled(edit):
    return list((edit.get(RC_KEY) or {}).get("settled") or [])


# ---------------------------------------------------------------- 落到账本（发布成功后）
def apply_ledger(ledger, doc, day, mode, in_place=True):
    """对账结论同步到账本：已办 → done，不用做了 → dropped（都记 history，mode=reconcile，附依据）；已回答 → 只记一笔；钱、承诺类 → 只记一笔，状态不动；已经是这个状态的只补备注。
    找账本里的条目：先按编号，再按文字相似（0.75）。幂等（同一天同一结论不重复记）。返回 (账本, 变更列表，格式同 ledger.plan_update)。"""
    new = ledger if in_place else copy.deepcopy(ledger)
    changes = []
    for r in doc.get("items") or []:
        if r.get("action") not in ("settle", "annotate") or not r.get("evidence"):
            continue
        item = L.find_item(new, r.get("ledger_id") or "", r["text"], min_sim=0.75) if r["kind_of"] != "question" else None
        if item is None:
            continue
        before = item.get("status")
        change = {"done": "done", "dropped": "dropped", "answered": "note"}.get(r["verdict"], "note")
        state_ok = r["action"] == "settle" and not r["sensitive"] and r["verdict"] in ("done", "dropped") and before in L.OPEN
        note = clip(f"对账：{r['basis']}" + (f"（{r['answer']}）" if r["verdict"] == "answered" and r.get("answer") else "") + ("；钱或承诺类，状态没自动改，等你确认" if r["sensitive"] and r["verdict"] in ("done", "dropped") and before in L.OPEN else ""), 220)
        hist = item.setdefault("history", [])
        row = {"day": day, "mode": "reconcile", "change": change, "note": note, "status": item.get("status"), "at": doc.get("asof", "")[:16]}
        if any(h.get("mode") == "reconcile" and h.get("change") == change and h.get("note") == note for h in hist):
            continue
        if state_ok:
            item["status"] = "done" if r["verdict"] == "done" else "dropped"
            item["closed"] = time.strftime("%Y-%m-%d", time.localtime(r["evidence"][0]["ts"])) if r["evidence"][0].get("ts") else day
            row["status"] = item["status"]
        hist.append(row)
        changes.append({"op": "update" if state_ok else "touch", "id": item["id"], "text": item["text"], "change": change, "status_before": before, "status_after": item.get("status"),
                        "shown": False, "why": note})
    return new, changes


# ---------------------------------------------------------------- 渲染（给飞书、日页、md）
def feishu_settled_lines(edit, level, header=True):
    """飞书「已对上账」一节的行（只写飞书里原来看得到的：待办、问题）。level 是 publish.TRIM_LEVELS 的档：越高写得越少；"F" = 完整版（publish.FULL），不限条数和字数。返回 (行列表, 放不下的条数)。没有就 ([], 0)。"""
    rows = [r for r in rc_settled(edit) if r.get("in_feishu")]
    if not rows:
        return [], 0
    cap_n = {"F": 10 ** 6, 0: 3, 1: 3, 2: 3, 3: 3, 4: 2, 5: 2, 6: 2, 7: 1, 8: 1, 9: 1}.get(level, 1)
    cap_t = {"F": 10 ** 6, 0: 20, 1: 20, 2: 18, 3: 18, 4: 16, 5: 14, 6: 12, 7: 12, 8: 10, 9: 10}.get(level, 10)
    cap_r = {"F": 10 ** 6, 0: 22, 1: 22, 2: 18, 3: 18, 4: 14, 5: 14, 6: 12, 7: 12, 8: 10, 9: 10}.get(level, 10)
    out = ["**已对上账**" + ("（你已办或答过，不用再管）" if header and (level == "F" or level <= 3) else "")]
    for r in rows[:cap_n]:
        tail = " ".join(x for x in (r.get("when") or "", r.get("src_short") or "") if x)
        out.append(f"· {tidy(r.get('label') or r['text'], cap_t)}：{tidy(r.get('result') or '', cap_r)}" + (f"（{tail}）" if tail else ""))
    return out, len(rows) - min(len(rows), cap_n)


def rc_hint(t, level):
    """待办后面的提示：只有 annotate 的待办有（钱、承诺类，依据只是 AI 的话）。高档（超预算还要砍）不写。"""
    h = (t.get(RC_KEY) or {}).get("hint")
    cap = {"F": 10 ** 6, 0: 52, 1: 52, 2: 44, 3: 44, 4: 36, 5: 30}.get(level, 0)
    return ("　（" + tidy(h, cap) + "）") if h and cap else ""


def wiki_lines(edit):
    """知识库日页的「已了结（对账）」一节：全写，带依据；annotate 的单列。没有就返回空列表。"""
    rc = edit.get(RC_KEY) or {}
    if not rc.get("settled") and not rc.get("annotated"):
        return []
    out = ["", f"## 已了结（对账）", "", f"发布前把这一轮要推给你的待办和问题，和整理材料截止之后新出现的证据（你的回复、你对电脑 AI 说的话、账本、别的会话的结果）对了一遍（读到 {rc.get('asof', '')}）。"
           "下面这些依据明确，没有推给你；钱、对外承诺类账本状态没自动改。"]
    for r in rc.get("settled") or []:
        out.append(f"- 〔{_s(r.get('thread')) or '挂着的事'}〕{_s(r.get('text'))}：{_s(r.get('result'))}　依据：{_s(r.get('basis'))}" + ("　（钱或承诺类，账本状态不会自动改）" if r.get("sensitive") else ""))
    for r in rc.get("annotated") or []:
        out.append(f"- （没收起来，请你确认）{_s(r.get('text'))}：{_s(r.get('hint'))}")
    return out


def render_md(doc):
    w = doc["windows"]
    out = [f"# 发布前对账 {doc['day']} {doc['mode']}（读到 {doc['asof']}）", "",
           f"- 截止：材料 {w['材料截止']}；电脑线 {w['电脑线截止']}；微信线 {w['微信线截止']}；回复和账本从 {w['回复和账本从']} 起。"
           + "".join(f"{x}；" for x in w["说明"]),
           f"- 证据池：{json.dumps(doc['pool'], ensure_ascii=False)}；模型 {doc['model']}；用量 {json.dumps(doc['usage'], ensure_ascii=False)}",
           f"- 结果：{doc['counts']['items']} 条，收起来 {doc['counts']['settle']}、只提示 {doc['counts']['annotate']}、照常推 {doc['counts']['none']}", ""]
    names = {"done": "已办", "answered": "已回答", "dropped": "不用做了", "open": "仍要本人"}
    act = {"settle": "收起来", "annotate": "只提示（钱/承诺类，依据是 AI 的话）", "none": "照常推"}
    for r in doc["items"]:
        out.append(f"## [{r['id']}] {r['text']}")
        out.append(f"- 判断：{names.get(r.get('verdict'), r.get('verdict'))}（{r.get('by') or '没送模型'}，把握 {r.get('confidence') or '—'}）→ {act.get(r.get('action'), '')}"
                   + ("；钱、承诺、账号类" if r.get("sensitive") else "") + (f"；{r['note']}" if r.get("note") else ""))
        if r.get("answer"):
            out.append(f"- 答案 / 结论：{r['answer']}")
        if r.get("why"):
            out.append(f"- 理由：{r['why']}")
        for e in r.get("evidence") or []:
            out.append(f"- 证据 {e['at']} {e['who']}·{e['where']}：「{e['quote']}」")
        if not r.get("evidence"):
            out.append(f"- 证据：{'没有沾边的' if not r.get('n_evidence') else '有 ' + str(r['n_evidence']) + ' 条沾边，但没判出已办或已回答'}")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- 入口
def make_prober(day, win):
    try:
        return PB.Prober(day, asof=win["asof"], say=lambda m: None) if PB.probe_on() else None
    except Exception:  # noqa: BLE001
        return None


def reconcile(day, mode, edit, cutoff=None, ledger=None, asof=None, pc_cut=None, wx_cut=None, cwd=None, say=log, **inject):
    """对账：只读 edit 和各路证据，返回对账结果 doc（含每条的结论和怎么处理），不改任何东西。inject：测试替换件（pool、win、prober、judge_fn、items）。
    没有条目要对账返回 None。出错抛异常（调用方降级）。"""
    ledger = ledger if ledger is not None else L.load()
    t0 = time.time()
    win = inject.get("win") or windows(day, mode, cutoff, asof, pc_cut, wx_cut)
    items, over = collect(edit, ledger, day)
    if over:
        say(f"  对账：要对账的超过 {MAX_ITEMS} 条，这些没对：{'、'.join(over)}")
    if not items:
        say("  对账：这一轮没有放给本人的待办和问题，不用对账")
        return None
    say(f"  对账：{len(items)} 条（待办 {sum(1 for i in items if i['kind_of'] == 'todo')}、问题 {sum(1 for i in items if i['kind_of'] == 'question')}、挂着的事 {sum(1 for i in items if i['kind_of'] == 'ledger')}）；"
        f"截止 材料 {mdhm(win['mode_cut'])}、电脑线 {mdhm(win['pc'])}、微信线 {mdhm(win['wx'])}，读到 {mdhm(win['asof'])}")
    for n in win["notes"]:
        say(f"  对账：{n}")
    if "pool" in inject:
        pool, pst = inject["pool"], {"total": len(inject["pool"])}
    else:
        pool, pst = gather(day, win, say, inject.get("pc_fn"), inject.get("wx_fn"), inject.get("ans_fn"))
    prober = inject["prober"] if "prober" in inject else make_prober(day, win)
    rows, tot, stats = run_judge(items, pool, win, day, mode, cwd, say, ledger, prober, inject.get("judge_fn"))
    sc = llm.step_cfg(STEP)
    doc = make_doc(day, mode, win, items, rows, tot, stats, pst, over, sc.get("model", ""))
    doc["seconds"] = round(time.time() - t0, 1)
    c = doc["counts"]
    say(f"对账：{c['items']} 条 → 收起来 {c['settle']}、只提示 {c['annotate']}、照常推 {c['none']}；送模型 {stats['to_model']} 条，账本直接判 {stats['ledger_direct']} 条，没有证据 {stats['no_evidence']} 条；"
        f"${tot['cost']:.3f}，{doc['seconds']} 秒")
    return doc


def write_doc(doc, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, NAME), doc, indent=1)
    with open(os.path.join(out_dir, "05c_对账.md"), "w", encoding="utf-8") as f:
        f.write(render_md(doc))
    fail = os.path.join(out_dir, "05c_对账.fail.json")
    if os.path.exists(fail):
        os.remove(fail)


def write_fail(out_dir, err, day, mode):
    try:
        os.makedirs(out_dir, exist_ok=True)
        core.save_json(os.path.join(out_dir, "05c_对账.fail.json"), {"error": err, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "day": day, "mode": mode}, indent=1)
        for n in ("05c_对账.json", "05c_对账.md"):          # 这次没成，别留着上次的结果让人误以为是这次的
            p = os.path.join(out_dir, n)
            if os.path.exists(p):
                os.remove(p)
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="发布前对账：把这一轮要推给本人的待办和问题，和材料截止之后新出现的证据对一遍（只读；结果写 05c_对账.json / .md，不改 05b、不改账本、不发布）")
    ap.add_argument("day")
    ap.add_argument("--mode", choices=["noon", "night"], required=True)
    ap.add_argument("--asof", help="「现在」，重放用（YYYY-MM-DD HH:MM）；不给就是现在或环境变量 RECONCILE_ASOF")
    ap.add_argument("--pc-cut", help="电脑线截止（HH:MM 或 YYYY-MM-DD HH:MM）；重放过去的中午那轮用（覆盖说明已被夜里的版本盖掉）")
    ap.add_argument("--wx-cut", help="微信线截止，同上")
    ap.add_argument("--edit-file", help="用这个 05b 形状的 json 当 edit，不读 理解/<日期>/05b_综合.json（重放过去被盖掉的那一轮用）")
    ap.add_argument("--ledger-file", help="用这个账本 json 代替正式账本（重放过去的一轮用：给「截至当时」的账本，免得后来的记录漏进来）")
    ap.add_argument("--out", help="结果写到这个目录（默认 理解/<日期>/；不是隔离环境（没设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）时必须给）")
    ap.add_argument("--features", help="临时打开开关（edit,reconcile）")
    ap.add_argument("--print-prompt", action="store_true", help="只打印会发给模型的提示词，不调模型")
    a = ap.parse_args(argv)
    features.set_cli(a.features)
    from tl import skel_narr
    isolated = bool(os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT"))
    out_dir = a.out or skel_narr.work_dir(a.day)
    if not a.out and not isolated:
        print("✗ 没设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT，也没给 --out：对账结果不写进正式的理解目录。", file=sys.stderr)
        return 2
    if a.edit_file:
        from skel import edit as E
        edit = E.norm_edit(core.load_json(a.edit_file, {}))
        why = ""
    else:
        edit, why = skel_narr.load_edit(a.day, a.mode)
    if edit is None:
        print(f"✗ 读不到综合判断：{why}", file=sys.stderr)
        return 2
    cutoff = (edit.get("_meta") or {}).get("cutoff") or ("13:00" if a.mode == "noon" else None)
    ledger = L.load(a.ledger_file)      # 给了 --ledger-file 就读它（.json 旧格式、.jsonl 新格式都行），没给读正式账本
    try:
        if a.print_prompt:
            win = windows(a.day, a.mode, cutoff, a.asof, a.pc_cut, a.wx_cut)
            items, _ = collect(edit, ledger, a.day)
            pool, _ = gather(a.day, win)
            common = common_bigrams(pool)
            batch = [(it, [(s, d, excerpt(d["text"], tokens(it["ctx"]))) for s, d in shortlist(it, pool, common)]) for it in items]
            print(build_prompt([b for b in batch if b[1]][:BATCH], a.day, a.mode, win))
            return 0
        doc = reconcile(a.day, a.mode, edit, cutoff, ledger=ledger, asof=a.asof, pc_cut=a.pc_cut, wx_cut=a.wx_cut, cwd=out_dir if os.path.isdir(out_dir) else None)
    except Exception as e:  # noqa: BLE001
        print(f"✗ 对账失败：{type(e).__name__}: {e}", file=sys.stderr)
        write_fail(out_dir, f"{type(e).__name__}: {e}", a.day, a.mode)
        return 1
    if doc is None:
        return 0
    write_doc(doc, out_dir)
    led, ch = apply_ledger(ledger, doc, a.day, a.mode, in_place=False)
    with open(os.path.join(out_dir, "05c_对账.ledger.md"), "w", encoding="utf-8") as f:
        f.write(L.changes_md(a.day, a.mode, ch, ledger, led))
    print(render_md(doc))
    print(f"→ {os.path.join(out_dir, NAME)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
