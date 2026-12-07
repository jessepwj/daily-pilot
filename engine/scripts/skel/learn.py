#!/usr/bin/env python3
"""learn：学反馈（skel/prompts/learn.md）。把本人在飞书里的新回复（和会话里亲口交代、手写进 answers.jsonl 的 manual-*）拆成几类，落到以后每一步都能用的地方。

  python3 skel/learn.py [--dry-run] [--collect] [--features edit,learn]

  --collect  先从飞书收新回复（daily_publish.collect_answers，进 answers.jsonl）再学；run_understand.py 在 understand 之前就是 --collect
  --dry-run  只出结果：调模型、打印 JSON 和「会怎么落盘」，结果存 理解/_learn/dryrun/；不改 profile.json、people.json、rules_learned.md、内容标准、账本，
             也不记 learned.jsonl（下次还会再学）。和 --collect 一起用时不收飞书回复（收回复要往 answers.jsonl 追加），只学已存下的；也不往 理解/_learn/runs.jsonl 追加调用记录。
             run_understand.py --dry-run 干脆不跑 learn.py（2026-10-17 验收时发现原来的 --dry-run 并不是只读）。
  路径：理解目录（_learn、_dispatch）认环境变量 SKEL_UNDERSTAND_ROOT，不设就是 <TL_ROOT>/理解；profile.json、people.json 在 TL_ROOT 下，环境变量 SKEL_TL_ROOT 可换（整套重跑、测试用）
  不加 --dry-run：真落盘（见下）。直接在命令行跑 learn.py 是明确的手动操作，不看 skel/features.json 的 learn 开关；开关管的是 run_understand.py 要不要自动跑这一步。

读哪些回复：<手机>/reports/answers.jsonl 里 message_id 还没出现在 理解/_learn/learned.jsonl 的。以 message_id 为准，manual-*（会话里手写的）也算；
只是应一声的（好的、收到）不学，记一笔「跳过」免得下次重看。每条回复带上它回复的那次推送当时问的问题（answers.jsonl 里的 questions，collect_answers 存的）。
再带上现有 priors、人物卡、规矩，调 claude（skel/llm.py，step 名 learn，sonnet、medium），按 prompts/learn.md 出 JSON：

  priors     → 追加进 时间线/profile.json 的 priors（text、applies、since、source、quote）；和已有的太像就不加
  people     → 补进 时间线/people.json：只追加或补字段，不删不改已有的值；和已有的值对不上的写进 conflicts；找不到这个人就新建一张
  rules      → 追加进 skel/rules_learned.md，并同步追加到知识库《个人记录整理·内容标准》3.9 小节末尾（格式照已有的几条）
  tasks      → status=open 的新条目进待办账本（skel/ledger.py）；带 remind_on 的到那天才放给本人；owner=AI 的（替本人发微信跟进之类）带 action，
               skel/dispatch.py 到期交给整理会话起子智能体去办（微信跟进的日期落在周末挪到下周一）
  relay      → 本人回答、拍板了别的 AI 会话在等的事（或说「你自己决定」）：排进 理解/_dispatch/queue.jsonl，skel/dispatch.py 用 claude_send / codex_thread 发过去
  ledger     → 反馈里说某件挂着的事办了（done）、不用办了（dropped）、在等谁（waiting，可带 who）、有进展（progress）、交给 AI 去办（assign_ai，带 what 和本人逐字原话；
               条目 owner 改成 AI，进 agent_todo list 第一类，见 ledger.learn_apply）：按 ledger_id 或文字找到账本里的条目，
               更新状态并在 history 记一笔（mode=learn）；找不到对应的事不新建，记进 ledger_unmatched。「你更新慢了」这类按事实处理：对应的事关掉，不写成规矩
  day_facts  → 存进 理解/_learn/day_facts.jsonl（网页反馈是「第一个……第二个……」按页面顺序说的，原话单独看不懂；逐条拆成单独读也懂的事实，understand.facts_text 和原话一起喂给核对和成稿）
  conflicts  → 记进 理解/_learn/conflicts.jsonl
每条都带 source（message_id）和日期（本人说这句话的日期）。学过的记进 理解/_learn/learned.jsonl，每次的完整结果存 理解/_learn/results/。

网页反馈（tl/serve.py 写进 answers.jsonl，message_id 是 web-<毫秒时间戳>，source=web，day=针对哪天的页面）和飞书回复一样处理：
  - kind=feedback：本人在网页反馈框里用语音输入一次说完的一大段（哪些办了、哪些不对、哪些不想看、补充什么），按上面各类拆；
    记录里的 page_items 是交反馈那一刻页面上的条目和顺序（tl/pageitems.py），一起给模型对「第一个、第二个」；旧记录没有就读当前页面；
  - kind=tag：本人给某条待办打的标签（已办 / 不用做了 / 还在等 / 写一句）。账本已经当场改好（applied=true），所以 learn 不再改账本；没有备注的纯标签只记「跳过」，有备注的（写一句）才送去学。
研判（skel/judge.py，开关 judge）：网页上点「同意建议 / 不同意建议」（kind=tag）、飞书里回复「1 同意」「2 不同意」「全部同意」（answers.jsonl 的 advice_items 对上是哪一条建议），
不送模型，直接按规矩落：账本条目记一笔（网页点的 serve 已经记过，不重记）、存一条当天事实（本人对哪条建议是什么态度）；同意了、而且建议本身是「过几天由 AI 发一条微信跟进」
（05a_研判.json 里 advice.ai_action，且不涉及钱、承诺、账号）的，排进待办账本走原来的 owner=AI 派发；其余同意的只记成本人的决定，不代办。不同意的只记。
网页反馈带 refs（本人点条目旁边的「引」引用进反馈框的条目）的，写进提示词，模型才知道〔…〕指的是哪件事、对应哪个账本编号。
--votes-only（2026-10-20 加，AI 代办）：只处理对研判建议的表态（网页点的「同意建议 / 不同意建议」、飞书回的「N 同意」），不调模型、不碰别的回复：同意了的对外发消息建议当场排成 owner=AI 的账本待办，
这样网页上点完同意，tl/serve.py 能在后台立刻跑它再派发（agent_todo.py fast-send），不用等下一次整理开跑前的学反馈。除了表态还说了别的话的回复留给正常的学反馈（表态和别的话一起处理，不重复）。
AI 代办开着时学反馈整个过程上一把文件锁（理解/_learn/.lock），快路径和整理开跑前的学反馈不会同时处理同一条表态；关着不上锁。
--answers-file 只给试运行用：读这个文件而不是真的 answers.jsonl，用来模拟一条网页反馈看拆得对不对（必须同时加 --dry-run）。
--print-prompt 只把拼好的提示词打印出来、不调模型、什么都不写（可以配 --answers-file）：看模型拿到了什么，比如网页反馈是在哪个页面交的、页面上的条目和账本编号。

网页反馈带 page（tl/serve.py 记的：在哪个页面交的——日页、总览页或别的页；日页的日期、#片段、展开的区块、当时看到哪一块）和 page_items（那个页面上的条目；
待办配了账本编号）。2026-10-16 起，反馈框每个页面都有：在日页交的针对那天，在总览页交的「第几个」指总览页「近几天的待办和提醒」从上到下的第几条（带所属日期），
这些都写进提示词（feedback_header、page_context_lines），模型才知道本人说的是哪些事；条目带账本编号的，办了、不用做了、在等就直接用那个编号写 ledger。
"""
import argparse
import contextlib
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
from portable import fcntl  # noqa: E402  跨平台：Windows 上用 msvcrt 实现同样的 flock
from skel import agent_todo as A  # noqa: E402
from skel import features, llm  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core  # noqa: E402

# 路径跟着环境变量走（不设就和原来一字不差）：理解目录认 SKEL_UNDERSTAND_ROOT / TL_ROOT（SKEL_TL_ROOT），profile、people 跟 TL_ROOT；整套重跑才不会写到正式的那份
LEARN_DIR = os.path.join(core.understand_root(), "_learn")
PROFILE = os.path.join(core.TL_ROOT, "profile.json")
PEOPLE = os.path.join(core.TL_ROOT, "people.json")
RULES = prconfig.path("paths.rules_learned")        # 学反馈攒下的规矩，在数据目录里（个人数据、不进仓库）；文件不在 = 没有规矩
PROMPT = os.path.join(HERE, "prompts", "learn.md")
STANDARD = os.path.join(core.VAULT, prconfig.get("paths.vault_standard_page", "")) if (core.VAULT and prconfig.get("paths.vault_standard_page", "")) else ""          # 规矩同步追加到知识库里的内容标准页（配置 paths.vault_standard_page，库里的相对路径）；没配知识库或没配这一页 = 不同步
STD_HEAD = "### 3.9"
DUP = 0.75                 # 和已有的 priors、规矩文字这么像，就当重复
KEYS = ("day_facts", "priors", "people", "rules", "tasks", "ledger", "relay", "conflicts")
DISPATCH_QUEUE = os.environ.get("SKEL_DISPATCH_QUEUE") or os.path.join(core.understand_root(), "_dispatch", "queue.jsonl")   # relay 进这里，skel/dispatch.py 发
DAY_FACTS = os.path.join(LEARN_DIR, "day_facts.jsonl")                             # 网页反馈逐条拆出的当天事实，understand.facts_text 读


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def read(p, default=""):
    try:
        return open(p, encoding="utf-8").read()
    except OSError:
        return default


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


# ---------------------------------------------------------------- 读回复
def base():
    return core.phone_base(os.environ.get("PHONE_ID", "main"))


ANSWERS_FILE = None          # --answers-file（试运行模拟反馈用）


def answers():
    out = []
    for ln in read(ANSWERS_FILE or os.path.join(base(), "reports", "answers.jsonl")).splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def msg_date(rec):
    """本人说这句话的日期：time 是 "YYYY-MM-DD HH:MM"（飞书回复）或毫秒时间戳（会话里手写的）；都不是就用它说的是哪天（day）。"""
    t = str(rec.get("time") or "")
    if re.match(r"\d{4}-\d{2}-\d{2}", t):
        return t[:10]
    if t.isdigit():
        return dt.datetime.fromtimestamp(int(t) / (1000 if len(t) > 10 else 1)).strftime("%Y-%m-%d")
    return rec.get("day") or time.strftime("%Y-%m-%d")


def learned_ids():
    ids = set()
    for ln in read(os.path.join(LEARN_DIR, "learned.jsonl")).splitlines():
        try:
            ids.add(json.loads(ln)["message_id"])
        except (ValueError, KeyError):
            pass
    return ids


VOTE_TAGS = tuple(getattr(L, "WEB_VOTES", ("同意建议", "不同意建议")))          # 网页上对研判建议点的态度
VOTE_ONE = re.compile(r"(?<![\d.])第?\s*(\d{1,2})\s*[条个项]?\s*[、.．:：,，\-—]?\s*(不同意|同意)")
VOTE_ALL = re.compile(r"^\s*(全部|都|全)\s*(不同意|同意)")


def parse_votes(text, items):
    """飞书回复里的「1 同意」「2 不同意」「全部同意」→ ({条目的 n: 'agree'|'disagree'}, 剩下的话)。n 必须是那次推送里带建议的条目（items = answers.jsonl 的 advice_items），对不上的数字不算、留在剩下的话里。"""
    text = str(text or "")
    ns = {int(x["n"]) for x in items if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
    kind = {"同意": "agree", "不同意": "disagree"}
    votes, rest = {}, text
    m = VOTE_ALL.match(text)
    if m and ns:
        votes = {n: kind[m.group(2)] for n in ns}
        rest = text[m.end():]
    spans = []
    for m in VOTE_ONE.finditer(rest):
        if int(m.group(1)) in ns:
            votes[int(m.group(1))] = kind[m.group(2)]
            spans.append(m.span())
    for a, b in reversed(spans):
        rest = rest[:a] + " " + rest[b:]
    return votes, rest


def vote_items(a):
    """这条回复里本人对研判建议的态度：[(态度 agree|disagree, 条目 dict)]；还有剩下的话（飞书回复里除了「1 同意」还说了别的）。
    网页上点的（kind=tag、tag 是同意建议/不同意建议）：条目就是记录里的 advice（do、verdict、judge_id）加上 ledger_id、待办原文。
    飞书回复：要这条回复回的那次推送带了 advice_items（collect_answers 存的）。认不出来的返回 ([], 原文)。"""
    if a.get("source") == "web" and a.get("kind") == "tag" and a.get("tag") in VOTE_TAGS:
        adv = a.get("advice") if isinstance(a.get("advice"), dict) else {}
        m = re.search(r"待办「(.*?)」的建议", str(a.get("text") or ""))
        it = {"text": m.group(1) if m else "", "do": adv.get("do", ""), "verdict": adv.get("verdict", ""), "judge_id": adv.get("judge_id", ""),
              "ledger_id": a.get("ledger_id", ""), "web": True}
        return [("agree" if a["tag"] == "同意建议" else "disagree", it)], ""
    items = a.get("advice_items") if isinstance(a.get("advice_items"), list) else []
    if not items:
        return [], str(a.get("text") or "")
    votes, rest = parse_votes(a.get("text", ""), items)
    by_n = {int(x["n"]): x for x in items if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
    return [(v, by_n[n]) for n, v in sorted(votes.items())], rest


def only_votes(rest):
    """扣掉「1 同意」之后剩下的话是不是没有别的内容（只剩标点、应一声）。"""
    import daily_publish as pub
    r = str(rest or "").strip()
    return len(norm(r)) < 2 or bool(pub.ACK.match(r))


def pending_all():
    """(要学的回复, 只是应一声要跳过的回复, 对研判建议表了态的回复)。表态的回复（网页点的同意/不同意建议、飞书回复「1 同意」）不送模型，由 apply_votes 直接落；
    飞书回复除了表态还说了别的话，就两边都要：表态的直接落，别的话送去学。"""
    import daily_publish as pub
    seen = learned_ids()
    new, skip, votes = [], [], []
    for a in answers():
        if not a.get("message_id") or a["message_id"] in seen:
            continue
        vs, rest = vote_items(a)
        if vs:
            votes.append((a, vs))
            if a.get("source") == "web" or (only_votes(rest) and not a.get("questions")):      # 那次推送还问了问题的：「1 同意」也可能是在回答第 1 个问题，态度照记，同时送去按问题的意思再拆
                continue
            a["_votes_done"] = [(v, it) for v, it in vs]            # 剩下的话还要学：提示词里说明「N 同意/不同意」已经另外记了
        if a.get("source") == "web" and a.get("kind") == "tag" and not a.get("note"):
            a["_skip"] = "网页标签（账本已当场更新）"        # 纯标签没有新信息；有备注的（写一句）才送去学
            skip.append(a)
        else:
            (skip if pub.ACK.match(a.get("text", "").strip()) else new).append(a)
    return new, skip, votes


def pending():
    """(要学的回复, 只是应一声要跳过的回复)。"""
    return pending_all()[:2]


def close_replies(dry=False):
    """待确认关账的回复（skel/close_review.py，开关 close_review）：「都对」「全对」「N 还没」「N,M 还没」（也认「其余都对」）这几种，不送模型，用确定性解析直接落账本——
    「都对」：那次推送「我看已经办完了」一节里的条目（除了说「还没」的）关掉；「N 还没」：撤回待确认、记一笔（DECLINE_DAYS 天内不再提）。
    序号对应哪一次推送的哪一节：飞书回复带着 close_items（daily_publish.collect_answers 存的），会话里手写的 manual-* 和网页反馈按 day 找那天最后一次推送落盘的清单（理解/<日>/07_close_proposals_<mode>.json）。
    解析不了的（多说了别的话、序号不在清单里、那次推送还问了问题时的「都对」）原样留给后面的学反馈。dry：只算不写。返回 (处理了的回复, 落账本的结果列表)；开关关着返回 ([], [])。"""
    from skel import close_review as CR
    if not features.close_review_on():
        return [], []
    seen = learned_ids()
    todo = []
    for a in answers():
        if not a.get("message_id") or a["message_id"] in seen:
            continue
        items = CR.reply_items(a)
        parsed = CR.parse_reply(a.get("text"), items, bool(a.get("questions"))) if items else None
        if parsed:
            todo.append((a, items, parsed))
    if not todo:
        return [], []
    results = []
    with L.file_lock():
        led = L.load()
        work = copy.deepcopy(led) if dry else led
        for a, items, parsed in todo:
            res = CR.apply_reply(work, items, parsed, msg_date(a), source=a["message_id"])
            results += [dict(r, source=a["message_id"]) for r in res]
            a["_skip"] = "待确认关账的回复（脚本直接处理，没送模型）：" + "、".join(f"{r['text'][:16]}→{ {'confirm': '关掉', 'decline': '还没', 'skip': '已不挂着'}[r['action']] }" for r in res)[:200]
        if not dry and any(r["action"] != "skip" for r in results):
            L.save(led)
    return [a for a, _, _ in todo], results


# ---------------------------------------------------------------- 提示词
def priors():
    return (core.load_json(PROFILE, {}) or {}).get("priors") or []


def places_text():
    prof = core.load_json(PROFILE, {}) or {}
    out = [f"- {p['name']}（{p.get('detail', '')}）：{p.get('note', '')}" for p in prof.get("places", [])]
    out += [f"- {'—'.join(r['between'])}：{r['mode']}（{r.get('note', '')}）" for r in prof.get("routes", [])]
    return "\n".join(out) or "（没有）"


def page_type(a):
    """网页反馈在哪种页面交的：day | index | other（旧记录没有 page，都是日页）。"""
    p = a.get("page") if isinstance(a.get("page"), dict) else {}
    return p.get("type") if p.get("type") in ("day", "index", "other") else "day"


def thread_names(day):
    """日页里「th-T6」这类区块编号 → 那件事的标题（读当前页面，读不到就空）。"""
    from tl import pageitems as PI
    data = PI.payload(day) or {}
    return {f"th-{t.get('id')}": t.get("title", "") for t in (data.get("threads") or []) if isinstance(t, dict) and t.get("id")}


def page_where(a):
    """交反馈那一刻页面上的位置：地址里的 #片段、展开了哪些块、当时看到哪一块（拿得到才写）。返回几句话的列表。"""
    p = a.get("page") if isinstance(a.get("page"), dict) else {}
    pt = page_type(a)
    names = thread_names(a.get("day", "")) if pt == "day" else {}

    def nm(x):
        m = re.match(r"^done-(\d{4}-\d{2}-\d{2})$", x) if pt == "index" else None      # 总览页：展开了某天下面的「已处理」
        if m:
            return f"{m.group(1)[5:]} 那天的「已处理」"
        m = re.match(r"^(\d{4}-\d{2}-\d{2})#(\d+)$", x) if pt == "index" else None         # 总览页：屏幕上看到的是某天的第 n 条（总览序号）
        if m:
            return f"总览序号 {m.group(2)}（{m.group(1)[5:]} 那天的待办）"
        return f"「{names[x]}」" if names.get(x) else x
    out = []
    if p.get("open"):
        out.append("页面上展开着：" + "、".join(nm(x) for x in p["open"][:8]))
    if p.get("view"):
        out.append("交的时候屏幕上看到的是：" + nm(p["view"]))
    if p.get("hash"):
        out.append(f"地址里的片段：{p['hash']}")
    return out


def feedback_header(a):
    d = msg_date(a)
    if a.get("via") == "phone":         # scripts/phone_todos.py 取走的：看连环画时点「说一句」说的
        about = (a.get("page") or {}).get("day") if isinstance(a.get("page"), dict) else ""
        return (f"### 反馈编号 {a['message_id']}（本人 {d} 在手机 App 看连环画时点「说一句」说的，"
                + (f"说的是 {about} 那一篇连环画；「第几格」指连环画里的第几格）" if about else "说的是连环画整体，不针对哪一天）"))
    if a.get("source") == "web":
        p = a.get("page") if isinstance(a.get("page"), dict) else {}
        pt = page_type(a)
        if pt == "index":
            where = "在**总览页**（index.html，各天页面的汇总，没有「针对哪天」）上交的"
        elif pt == "other":
            where = f"在别的页面（{p.get('path', '')}）上交的"
        else:
            where = f"在 {a.get('day', '')} 日页上交的，针对那天的页面"
        if a.get("kind") == "tag":
            note = "；他写的那一句如果明显是在更正这条待办的内容，可以写一条带 new_text 的 ledger（见「更正待办内容」）；如果是在说这件事交给 AI 去办，写 change=assign_ai 的 ledger（见 ledger 一节）" if a.get("tag") == "写一句" and a.get("note") else ""
            return (f"### 反馈编号 {a['message_id']}（本人 {d} 在网页上给待办打的标签，{where}；账本已经当场改好，不要再写改状态的 ledger 变更{note}）")
        return f"### 反馈编号 {a['message_id']}（本人 {d} 在网页反馈框里说的，{where}）"
    return f"### 反馈编号 {a['message_id']}（本人 {d} 说的；回复的是 {a.get('day', '')} 那天的推送）"


def page_context_lines(a):
    """网页反馈：交的那一刻页面上的位置，和页面上的条目（按页面从上到下编号；待办末尾的［账本 编号］是对上的账本条目）。"""
    from tl import pageitems as PI
    pt = page_type(a)
    items = a.get("page_items")
    if not items and pt != "other":              # 旧记录没存快照：读当前页面，待办现配账本编号
        items = PI.annotate(PI.page_items("index" if pt == "index" else a.get("day", "")), L.load(), a.get("day", ""))
    out = ["本人交反馈时所在的页面：" + {"index": "总览页", "other": "别的页面", "day": f"{a.get('day', '')} 日页"}[pt] + "。" + "；".join(page_where(a))]
    if not items:
        return out
    if pt == "index":
        out.append("本人交反馈时总览页上的待办（按页面从上到下；【MM-DD 那天的待办】是这些待办所属的那一天，" 
                   "说「第几个」指这里从上到下的序号，不是某一天页面里的；末尾［账本 编号］是对上的账本条目，办了、不用做了、在等就直接用那个编号写 ledger）：")
    else:
        out.append("本人交反馈时页面上的条目（按页面从上到下；本人是看着这些一条条往下说的" + ("；末尾［账本 编号］是对上的账本条目，直接用那个编号写 ledger" if any(x.get("ledger_id") for x in items) else "") + "）：")
    return out + PI.prompt_lines(items)


def refs_lines(a):
    """网页反馈里本人点「引」引用进反馈框的条目（answers.jsonl 的 refs）：话里〔…〕括起来的就是引用的标记，这里列出每个标记指哪件事、对应哪个账本编号。没有 refs 返回空（提示词和以前一样）。"""
    refs = [r for r in (a.get("refs") if isinstance(a.get("refs"), list) else []) if isinstance(r, dict) and str(r.get("label") or "").strip()]
    if not refs:
        return []
    out = ["本人在这段话里用页面上条目旁边的「引」按钮引用了下面这些条目（话里〔…〕括起来的就是引用的标记，标记后面跟着的话是他对这一条的意见；"
           "每个标记指哪件事、原文是什么写在下面；带［账本 编号］的，办了、不用做了、在等就直接用那个编号写 ledger）："]
    for k, r in enumerate(refs, 1):
        out.append(f"{k}. {str(r['label']).strip()}　原文：{str(r.get('text') or '').strip() or '（没记）'}" + (f"　［账本 {r['ledger_id']}］" if r.get("ledger_id") else ""))
    return out


def tag_item_lines(a):
    """网页给待办「写一句」的标签：这句话是写在账本里哪条待办上的——编号和现在的文字（模型认出本人在更正待办内容时，new_text 要在它的基础上改）。其余标签返回空。"""
    if not (a.get("source") == "web" and a.get("kind") == "tag" and a.get("tag") == "写一句" and a.get("ledger_id") and str(a.get("note") or "").strip()):
        return []
    it = L.find_item(L.load(), str(a["ledger_id"]))
    if it is None:
        return []
    return [f"这句话写在账本里的这一条待办上：［账本 {it['id']}］现在的文字是「{it.get('text', '')}」（状态 {it.get('status', '')}）。"
            "他的话如果明显是在更正这条待办写错的内容，ledger 的 new_text 就在这句文字的基础上改。"]


def votes_done_lines(a):
    """飞书回复里除了「1 同意」这类态度，还说了别的话：态度已经另外记下了，提示词里说明，免得模型再拆一遍。"""
    vs = [(v, it) for v, it in (a.get("_votes_done") or [])]
    lst = "；".join(f"{it.get('n', '')}号「{str(it.get('do') or it.get('text') or '')[:40]}」{'同意' if v == 'agree' else '不同意'}" for v, it in vs)
    if a.get("questions"):
        return ["（这条回复回的那次推送既有带 → 的建议，也有问题。回复里的「N 同意 / N 不同意」按他对建议的态度已经另外记下：" + lst +
                "；但其中的数字如果其实是在回答上面第 N 个问题，就按问题的意思照常拆）"]
    return ["（这条回复里的「N 同意 / N 不同意」是他对研判建议的态度，已经另外记下，下面不用再处理它们，只拆其余的话：" + lst + "）"]


RECENT_DREAM_DAYS = 3          # 夜里核对账本（skel/ledger_dream.py）几天内按原话关掉的条目，也列给学反馈：本人说关错了，好改回来


def ledger_text():
    """「账本里挂着的事」：放到本人面前的那些，再加两类平时看不见的（2026-11-12 加）——交给 AI 办的、提醒日没到的（ledger.is_hidden），
    以前不列，本人说「那个已经弄了」对不上编号，条目就一直挂着（这是修漏洞，不看 ledger_dream 开关）；以及最近几天夜里核对账本按原话关掉的
    （本人说关错了要能改回来；开关关着时没有这种条目，这一节自然是空的）。"""
    today = time.strftime("%Y-%m-%d")
    led = L.load()
    out = L.prompt_text(L.open_items(led, today), today)
    hid = [x for x in led.get("items", []) if L.is_hidden(x, today)]
    if hid:
        out += ("\n\n（下面这些也还挂着，只是平时不放到本人面前：交给 AI 办的，或本人定的提醒日还没到。本人说其中某件办了、不用办了、有进展，照样写 ledger 变更，ledger_id 用这里的编号）\n"
                + L.prompt_text(hid, today))
    closed = []
    for x in led.get("items", []):
        if x.get("status") not in ("done", "dropped"):
            continue
        hit = [h for h in x.get("history") or [] if h.get("mode") in ("dream", "quick") and h.get("change") in ("done", "dropped")
               and 0 <= L.days_between(str(h.get("day") or ""), today) <= RECENT_DREAM_DAYS]
        if hit:
            closed.append((x, hit[-1]))
    if closed:
        out += ("\n\n（下面这些是最近几天夜里核对账本、白天快报按原话关掉的。本人说关错了、其实还没办完或还在等，写 ledger 变更 waiting 把它重新挂上（在等谁写在 who，note 写他的原话）；没提到就不用管）\n"
                + "\n".join(f"- {x['id']}｜{x.get('who', '')}｜{x['text']}｜已关（{x['status']}）｜{h.get('note', '')}" for x, h in closed))
    return out


def build_prompt(new):
    import understand as U
    body = U.fill(prconfig.fill_owner(read(PROMPT)), day="", cutoff="")
    pri = priors()
    ctx = ["你在帮本人（" + prconfig.owner_name() + "）把他对每天整理结果的反馈，变成以后整理能用上的依据。注意：下面「新反馈」里手写的 manual-* 条目，往往就是主会话已经整理进作息、人物卡、地点的原话，已经在「已知」里的不要再写一遍；"
           "飞书里本人的回复（om_ 开头）和网页反馈（web- 开头）才是这次要重点拆的。", "",
           "已知的常识和规律（profile.json 的 priors）：", "\n".join(f"- {x['text']}（适用：{x.get('applies', '')}）" for x in pri) or "（还没有）", "",
           "本人工作日的一般作息（已知。它是按时间排的一张表，表里已经有的时刻和事，不要再抄成 priors；回复里讲到的、表里没有的规律——比如怎么用它理解微信里的话、某人的上班地点、每天都有——才写成 priors）：", U.routine_text(), "",
           "已知的地点和出行方式（profile.json，已知，不要重复写成 priors）：", places_text(), "",
           "人物卡（已知。人物卡里已经有的事实不要重复写；人物卡里没有的才补）：", U.people_text(), "",
           "账本里挂着的事（本人反馈里说其中某件办了、不用办了、在等谁、有进展，才写 ledger 变更，ledger_id 用这里的编号；没有对应的就不写，不要硬凑）：", ledger_text(), "",
           "已有的整理规矩（rules_learned.md 全文，已知）：", read(RULES).strip()]
    fb = []
    for a in new:
        d = msg_date(a)
        fb += [feedback_header(a), "本人原话：", a["text"].strip()]
        if a.get("source") == "web" and a.get("kind") == "feedback":
            fb += page_context_lines(a)
            fb += refs_lines(a)
        fb += tag_item_lines(a)
        if a.get("_votes_done"):
            fb += votes_done_lines(a)
        if a.get("questions"):
            fb += ["这条回复回的那次推送当时问了这几个问题（本人没有按题号答，要按意思对应）：", *[f"{k}. {q}" for k, q in enumerate(a["questions"], 1)]]
        fb.append("")
    try:
        from skel import dispatch as DP
        names = [c["title"] for c in DP.sessions()]
    except Exception:  # noqa: BLE001
        names = []
    if names:
        ctx += ["", "电脑上近几天开着的 AI 会话（relay 的 to 照抄其中一个完整标题；条目里写的名字和标题不完全一样时，按意思挑最对的那个）：", "、".join(names)]
    wk = "一二三四五六日"[dt.date.today().weekday()]
    ctx.append(f"\n今天是 {time.strftime('%Y-%m-%d')}（星期{wk}）；「下周四」「过几天」这类时间按今天算成具体日期。")
    return "\n".join(ctx) + "\n\n" + body + "\n\n===== 新反馈 =====\n" + "\n".join(fb)


def ask(prompt, dry=False):
    """调一次；出错或 JSON 不合法各重试一次。返回 (dict, 汇总用量)。dry=True（试运行）不往 _learn/runs.jsonl 追加调用记录。"""
    import understand as U
    tot = {"cost": 0.0, "calls": 0, "seconds": 0.0, "output_tokens": 0}
    extra = ""
    for k in range(3):
        res = llm.run("learn", prompt + extra, cwd=LEARN_DIR)
        tot["calls"] += 1
        for key in ("cost", "seconds", "output_tokens"):
            tot[key] += res.get(key) or 0
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "step": "learn", "model": res["model"], "effort": res["effort"], "ok": res["ok"],
               "seconds": res["seconds"], "cost": res["cost"], "input_tokens": res["input_tokens"], "output_tokens": res["output_tokens"], "error": res["error"]}
        if not dry:
            with open(os.path.join(LEARN_DIR, "runs.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if not res["ok"]:
            log(f"  learn 出错：{res['error'][:160]}")
            time.sleep(15)
            continue
        try:
            return U.extract_json(res["result"]), tot
        except ValueError as e:
            log(f"  learn 输出不是合法 JSON：{str(e)[:120]}")
            extra = f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
    raise RuntimeError("learn 调用失败（出错或两次都没给出合法 JSON）")


# ---------------------------------------------------------------- 结果规整
def norm_result(res, new):
    """规整模型输出：补齐键、source 必须是这批回复里的编号（只有一条回复时缺省用它）、quote 核对是不是原话里的。"""
    ids = {a["message_id"]: a for a in new}
    only = new[0]["message_id"] if len(new) == 1 else ""

    def src(x):
        s = str(x.get("source") or "").strip()
        if s in ids:
            return s
        q = norm(x.get("quote"))
        for mid, a in ids.items():
            if q and q in norm(a["text"]):
                return mid
        return only

    def quote_ok(x, s):
        parts = [norm(p) for p in re.split(r"[…⋯]+|\.{2,}|[｜|；;]", str(x.get("quote") or "")) if len(norm(p)) >= 3]
        return bool(s in ids and parts and all(p in norm(ids[s]["text"]) for p in parts))

    def fix_quote(x, s):
        """模型的 quote 不是原话里的逐字片段（把「ASr二做理解」顺成了「ASR理解」之类）：换成原话里最像的那一小句（一字不差），模型的写法留在 quote_model。"""
        if s not in ids or not norm(x.get("quote")):
            return
        clauses = [c.strip() for c in re.split(r"[，。！？,.;；\n]", ids[s]["text"]) if len(norm(c)) >= 3]
        cand = clauses + [a + "，" + b for a, b in zip(clauses, clauses[1:])]
        best = max(cand, key=lambda c: L.sim(x["quote"], c), default="")
        if best and L.sim(x["quote"], best) >= 0.4:
            x["quote_model"], x["quote"], x["quote_ok"] = x["quote"], best, True

    out = {k: [x for x in (res.get(k) if isinstance(res.get(k), list) else []) if isinstance(x, dict)] for k in KEYS}
    for k in ("priors", "people", "rules", "tasks", "conflicts", "day_facts", "ledger", "relay"):
        for x in out[k]:
            x["source"] = src(x)
            x["date"] = msg_date(ids[x["source"]]) if x["source"] in ids else ""
            if k in ("priors", "people", "rules", "tasks", "ledger"):          # tasks：2026-10-20 加，建条要有本人的原话（账本条目的出处 origin.quote）
                x["quote_ok"] = quote_ok(x, x["source"])
                if not x["quote_ok"]:
                    fix_quote(x, x["source"])
    # 网页上打的标签，账本已经当场改好了：模型多写的 ledger 变更不再落盘（免得被「撤销」之后又改回去）。
    # 唯一的例外（2026-10-21）：本人在「写一句」里明显是更正这条待办的内容，模型给了 new_text（改正后的整句）——只放行这一件事：
    # 目标强制是打标签的那条（ledger_id 取记录里的），change 强制 progress（不动状态），new_text 是否真的写回由 ledger.text_fix 把关
    kept = []
    for x in out["ledger"]:
        a = ids.get(x["source"])
        if not (a and a.get("applied")):
            kept.append(x)
        elif a.get("kind") == "tag" and a.get("tag") == "写一句" and a.get("ledger_id") and str(a.get("note") or "").strip() and str(x.get("new_text") or "").strip():
            kept.append(dict(x, ledger_id=a["ledger_id"], change="progress", who="", note=""))
        elif a.get("kind") == "tag" and a.get("tag") == "写一句" and a.get("ledger_id") and str(a.get("note") or "").strip() and x.get("change") == "assign_ai":
            kept.append(dict(x, ledger_id=a["ledger_id"], who=""))          # 2026-11-13：「写一句」里本人说这件事交给 AI：状态不动，只改 owner，放行（目标强制是打标签的那条）
    out["ledger"] = kept
    return out


# ---------------------------------------------------------------- 落盘
def sim(a, b):
    return L.sim(a, b)


def apply_priors(items, dry):
    prof = core.load_json(PROFILE, {}) or {}
    new_key = "priors" not in prof
    cur = prof.setdefault("priors", [])
    added, dup = [], []
    for x in items:
        text = str(x.get("text") or "").strip()
        if not text:
            continue
        if any(sim(text, p["text"]) >= DUP for p in cur):
            dup.append(text)
            continue
        row = {"text": text, "applies": str(x.get("applies") or "").strip(), "since": x["date"], "source": x["source"], "quote": str(x.get("quote") or "").strip()}
        cur.append(row)
        added.append(row)
    if (added or new_key) and not dry:        # 没有新的也把 priors 键建出来（空列表），之后 understand.py 的 priors_text() 才读得到
        core.save_json(PROFILE, prof, indent=2)      # profile.json 原来就是 2 空格缩进，不改格式
    return added, dup


def find_person(doc, name):
    n = norm(name)
    for p in doc["people"]:
        names = [p["name"]] + list(p.get("aliases") or []) + list(p.get("asr_variants") or []) + list(p.get("wechat") or [])
        if any(norm(x) == n for x in names):
            return p
    return None


def apply_people(items, dry):
    """只追加或补字段，不删不改已有的值。返回 (变更说明列表, 冲突列表)。"""
    doc = core.load_json(PEOPLE, {}) or {}
    doc.setdefault("people", [])
    changes, conflicts = [], []
    for x in items:
        name, field, value = str(x.get("name") or "").strip(), str(x.get("field") or "").strip(), str(x.get("value") or "").strip()
        if field in ("relation", "aliases", "wechat"):        # 这几项要短：括号里的说明（模型爱写「按意思判断，置信度…」）去掉
            value = re.sub(r"[（(].*?[）)]", "", value).strip() or value
            if field == "relation":
                value = re.split(r"[。；;]", value)[0].strip() or value
        if not (name and field and value):
            continue
        p = find_person(doc, name)
        tag = f"（本人 {x['date']} 说）"
        if p is None:
            p = {"name": name, "voiceprint": None}
            doc["people"].append(p)
            changes.append(f"新建人物卡「{name}」")
        if field == "relation":
            cur = str(p.get("role") or "")
            if not cur:
                p["role"] = value
                changes.append(f"{name}：role 补上「{value}」")
            elif norm(value) in norm(cur) or norm(cur) in norm(value):
                changes.append(f"{name}：role 已有「{cur}」，和「{value}」一致，不动")
            else:
                conflicts.append({"existing": f"{name} 的 role 是「{cur}」", "new": f"本人说是「{value}」", "source": x["source"], "date": x["date"]})
        elif field in ("aliases", "wechat"):
            lst = p.setdefault(field, [])
            if any(norm(v) == norm(value) for v in lst) or norm(value) == norm(p["name"]):
                changes.append(f"{name}：{field} 已有「{value}」，不动")
            else:
                lst.append(value)
                changes.append(f"{name}：{field} 追加「{value}」")
        elif field in ("scenes", "notes"):
            cur = str(p.get(field) or "")
            if cur and (norm(value) in norm(cur) or sim(value, cur) >= 0.6):
                changes.append(f"{name}：{field} 里已经有这层意思，不动")
            else:
                p[field] = (cur + "；" if cur else "") + value + tag
                changes.append(f"{name}：{field} 追加「{value}」")
        else:
            changes.append(f"{name}：不认识的字段 {field}，没写")
    if changes and not dry:
        core.save_json(PEOPLE, doc, indent=1)
    return changes, conflicts


def rule_lines():
    return [ln for ln in read(RULES).splitlines() if ln.startswith("- ")]


def apply_rules(items, dry):
    existing = [ln.split("｜")[1] if ln.count("｜") >= 2 else ln for ln in rule_lines()]
    std = read(STANDARD) if STANDARD else ""
    added, dup = [], []
    for x in items:
        rule = str(x.get("rule") or "").strip().rstrip("。")
        if not rule:
            continue
        if any(sim(rule, e) >= DUP for e in existing):
            dup.append(rule)
            continue
        quote = str(x.get("quote") or "").strip()
        existing.append(rule)
        added.append({"date": x["date"], "rule": rule, "quote": quote, "source": x["source"]})
    if added and not dry:
        text = read(RULES).rstrip("\n") + "\n" + "\n".join(f"- {a['date']}｜{a['rule']}。｜「{a['quote']}」" for a in added) + "\n"
        os.makedirs(os.path.dirname(RULES) or ".", exist_ok=True)
        open(RULES, "w", encoding="utf-8").write(text)
        if not STANDARD or not std:
            pass                                  # 没配内容标准页（或那一页读不到）：规矩只写进 rules_learned.md
        elif STD_HEAD in std:
            open(STANDARD, "w", encoding="utf-8").write(append_to_section(std, [f"- {a['date']}：{a['rule']}。依据：「{a['quote']}」。" for a in added]))
        else:
            log(f"⚠️ 内容标准里没找到「{STD_HEAD}」，规矩只写进了 rules_learned.md")
    return added, dup


def append_to_section(text, lines):
    """把 lines 追加到「### 3.9」小节的末尾（下一个标题之前最后一条非空行的后面；没有下一个标题就是文件末尾）。"""
    ls = text.split("\n")
    start = next(i for i, ln in enumerate(ls) if ln.startswith(STD_HEAD))
    end = next((i for i in range(start + 1, len(ls)) if re.match(r"^#{1,3} ", ls[i])), len(ls))
    last = max(i for i in range(start, end) if ls[i].strip())
    return "\n".join(ls[:last + 1] + lines + ls[last + 1:])


def weekday_or_next(day):
    """微信跟进不在周六周日发（本人 10-15：「只要不是星期六星期天」）：落在周末挪到下周一。"""
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return ""
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d.isoformat()


def apply_tasks(items, dry):
    tasks = []
    for x in items:
        if not str(x.get("text") or "").strip():
            continue
        t = {"text": x.get("text", ""), "source": x["source"], "day": x["date"], "owner": x.get("owner") or "本人", "kind": x.get("kind") or "",
             "remind_on": str(x.get("remind_on") or "").strip()}
        if str(x.get("quote") or "").strip():          # 本人的原话（出处）：账本条目记 origin.quote；quote_ok = 在那条反馈里逐字找得到
            t["quote"], t["quote_ok"] = str(x["quote"]).strip(), bool(x.get("quote_ok"))
        act = x.get("action") if isinstance(x.get("action"), dict) else {}
        if str(t["owner"]).upper() == "AI":
            keys = ("to", "when", "message", "skip_if") + (("channel",) if str(act.get("channel") or "").strip() else ())      # 发消息带渠道（微信跟进没有这个键，和以前一样）
            t["action"] = {"kind": t["kind"] or "微信跟进", **{k: str(act.get(k) or "").strip() for k in keys}}
            if t["action"]["kind"] in A.OUT_KINDS and (t["action"].get("channel") or "微信") == "微信" and t["remind_on"]:
                t["remind_on"] = weekday_or_next(t["remind_on"])
        tasks.append(t)
    led = L.load()
    new, added = L.add_tasks(led, tasks)
    if (added or new != led) and not dry:          # 没新建、但并进了已有的（账本里已有同一件事，在那条上记了一笔）也要存
        L.save(new)
    return added


def apply_ledger(items, dry):
    """反馈里说某件挂着的事办了、不用办了、在等谁、有进展：更新账本（试运行只算不写）。返回 (改了的, 找不到对应的事的)。"""
    if not items:
        return [], []
    changed, unmatched = [], []
    with L.file_lock():
        led = L.load()
        work = copy.deepcopy(led) if dry else led
        for x in items:
            ch = {"ledger_id": str(x.get("ledger_id") or "").strip(), "text": str(x.get("text") or "").strip(), "change": str(x.get("change") or "").strip(),
                  "note": str(x.get("note") or "").strip(), "who": str(x.get("who") or "").strip(), "source": x["source"], "date": x["date"]}
            if str(x.get("new_text") or "").strip():          # 本人更正了这条待办的内容：改正后的整句 + 本人原话是否逐字对得上（ledger.text_fix 把关）
                ch.update(new_text=str(x["new_text"]).strip(), quote=str(x.get("quote") or "").strip(), quote_ok=bool(x.get("quote_ok")))
            old_item = L.find_item(work, ch["ledger_id"], ch["text"]) or {}
            if ch["change"] == "assign_ai":          # 本人亲口交给 AI（2026-11-13）：要有他的逐字原话；含发布、删除、上线的降成「准备」（只准备、不动手）
                what = str(x.get("what") or "").strip()
                owner_who = str(old_item.get("who") or "").strip()
                if old_item and (old_item.get("kind") == "AI承诺" or (owner_who and not A._is_owner(owner_who))):          # 别人（别的 AI 会话、某个人）答应的事：本人说「你来做」是对那个人说的，不是交给整理会话；要催的用 relay 转告对方
                    unmatched.append({"ledger_id": ch["ledger_id"], "text": ch["text"], "change": ch["change"], "note": ch["note"], "source": ch["source"],
                                      "why": "这条是别人（别的会话、某个人）答应的事，不交给整理会话；要催他的用 relay 转告"})
                    continue
                if not ch["ledger_id"]:          # 只认账本编号，不按文字猜：猜错了会把别的待办交给 AI、从本人面前藏起来
                    unmatched.append({"ledger_id": "", "text": ch["text"], "change": ch["change"], "note": ch["note"], "source": ch["source"], "why": "交给 AI 要对上账本编号，没写编号，仍是本人的"})
                    continue
                if not x.get("quote_ok"):
                    unmatched.append({"ledger_id": ch["ledger_id"], "text": ch["text"], "change": ch["change"], "note": ch["note"], "source": ch["source"],
                                      "why": "交给 AI 要有本人的逐字原话，这条对不上，仍是本人的"})
                    continue
                ch.update(what=what, quote=str(x.get("quote") or "").strip(), kind="准备" if A.RELEASE_RE.search(f"{what} {old_item.get('text', '')}") else "代办")
            before, text_before = old_item.get("status"), old_item.get("text")
            item, why = L.learn_apply(work, ch)
            if item is None:
                unmatched.append({"ledger_id": ch["ledger_id"], "text": ch["text"], "change": ch["change"], "note": ch["note"], "source": ch["source"], "why": why})
            else:
                changed.append({"ledger_id": item["id"], "text": item["text"], "change": ch["change"], "status_before": before, "status_after": item["status"],
                                "note": ch["note"], "source": ch["source"], "why": why, **({"text_before": text_before} if text_before != item["text"] else {})})
        if changed and not dry:
            L.save(led)
    return changed, unmatched


def apply_relay(items, dry):
    """转告别的 AI 会话的话：进 理解/_dispatch/queue.jsonl（status=pending），skel/dispatch.py 去发（凌晨跑出来的留到早上 8 点后）。同一会话同样的话不重复排。"""
    if not items:
        return []
    have = []
    for ln in read(DISPATCH_QUEUE).splitlines():
        try:
            have.append(json.loads(ln))
        except ValueError:
            pass
    out = []
    for x in items:
        to, msg = str(x.get("to") or "").strip(), str(x.get("message") or "").strip()
        if not to or not msg or any(h.get("to") == to and sim(h.get("message", ""), msg) >= DUP for h in have + out):
            continue
        out.append({"id": f"R{time.strftime('%Y%m%d%H%M%S')}-{len(out) + 1}", "kind": "relay", "to": to, "message": msg, "about": str(x.get("about") or ""),
                    "source": x["source"], "date": x["date"], "quote": str(x.get("quote") or ""), "status": "pending", "created": time.strftime("%Y-%m-%dT%H:%M:%S")})
    if out and not dry:
        os.makedirs(os.path.dirname(DISPATCH_QUEUE), exist_ok=True)
        with open(DISPATCH_QUEUE, "a", encoding="utf-8") as f:
            for r in out:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return out


def apply_day_facts(items, new, dry):
    """逐条拆出的当天事实存进 _learn/day_facts.jsonl：凌晨、中午整理时 understand.facts_text 和本人原话一起给 cross、verify、compose、edit 看。"""
    days = {a["message_id"]: a.get("day") or msg_date(a) for a in new}
    out = [{"day": str(x.get("day") or days.get(x["source"]) or x["date"])[:10], "text": str(x.get("text") or "").strip(), "source": x["source"], "date": x["date"]}
           for x in items if str(x.get("text") or "").strip()]
    if out and not dry:
        with open(DAY_FACTS, "a", encoding="utf-8") as f:
            for r in out:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return out


def judge_advice(day, judge_id):
    """理解/<day>/05a_研判.json 里这条（judge_id）的 advice；找不到返回 {}。"""
    doc = core.load_json(os.path.join(core.understand_root(), str(day), "05a_研判.json"), {}) or {}
    for it in doc.get("items") or []:
        if isinstance(it, dict) and it.get("id") == judge_id:
            return it.get("advice") if isinstance(it.get("advice"), dict) else {}
    return {}


def ai_task(it, adv, date):
    """同意了的建议本身是「过几天由 AI 发一条消息」（05a_研判.json 的 advice.ai_action：发消息，旧数据是微信跟进；judge 已排除涉及钱、承诺、账号、发布上线、删除的）：
    返回 apply_tasks 要的待办（owner=AI、带 action）；不是返回 None。不对外的（查资料、起草、准备、提醒）不走这里，不用本人同意，研判时 publish 就落进账本了（skel/agent_todo.py）。"""
    ac = adv.get("ai_action") if isinstance(adv, dict) and isinstance(adv.get("ai_action"), dict) else None
    if not ac or adv.get("owner_decides") or it.get("owner_decides") or it.get("verdict") == "建议拒绝":
        return None
    to, msg, when = (str(ac.get(k) or "").strip() for k in ("to", "message", "when"))
    try:
        ok = dt.date.fromisoformat(when) >= dt.date.fromisoformat(date)
    except ValueError:
        ok = False
    kind = str(ac.get("kind") or "")
    if kind not in A.OUT_KINDS or not (to and msg and ok):
        return None
    action = {"to": to, "when": when, "message": msg, "skip_if": str(ac.get("skip_if") or "").strip()}
    if kind == "微信跟进":          # 旧叫法：任务文字和做法与以前一字不差
        return {"text": f"给{to}发微信跟进：{str(it.get('do') or '').strip()}", "owner": "AI", "kind": "微信跟进", "remind_on": when, "action": action}
    channel = str(ac.get("channel") or "").strip() or "微信"
    return {"text": f"给{to}发{channel}消息：{str(it.get('do') or '').strip()}", "owner": "AI", "kind": "发消息", "remind_on": when, "action": dict(action, channel=channel)}


def vote_results(votes):
    """对研判建议的态度 → 和模型输出同样形状的几类（day_facts、ledger、tasks），source = 那条回复的编号，直接交 apply_all。
    网页点的：账本 serve 已经记过，这里不再记；飞书回复的：条目有账本编号就记一笔（change=progress，状态不动）。
    同意：存一条当天事实；建议本身是 AI 去发消息的（发消息，旧数据是微信跟进），再排一条 owner=AI 的待办（走原来的派发）。其余同意的只记成本人的决定，不代办。不同意：只记。"""
    out = {"day_facts": [], "ledger": [], "tasks": []}
    for a, vs in votes:
        mid, date, day = a["message_id"], msg_date(a), str(a.get("day") or msg_date(a))[:10]
        for v, it in vs:
            todo, do, verdict = (str(it.get(k) or "").strip() for k in ("text", "do", "verdict"))
            lid = str(it.get("ledger_id") or "").strip()
            if not todo and lid:
                todo = str((L.find_item(L.load(), lid, "") or {}).get("text") or "")
            adv = judge_advice(day, it["judge_id"]) if it.get("judge_id") else {}
            owner = bool(it.get("owner_decides") or adv.get("owner_decides"))
            who = "同意" if v == "agree" else "不同意"
            fact = f"本人 {date} {who}了对待办「{todo or '（原文没留下）'}」的建议：{do or '（建议原文没留下）'}" + (f"（判断：{verdict}）" if verdict else "")
            task = ai_task(it, adv, date) if v == "agree" else None
            if v == "agree":
                fact += "。这件事涉及钱、承诺或账号，是本人自己拍板，只记下他的决定，AI 不代办" if owner else ("，已排进待办，到那天由 AI 去发" if task else "，只记下他的决定")
            else:
                fact += "，这件事不按这个建议办"
            if a.get("note"):
                fact += f"（他补了一句：{str(a['note']).strip()}）"
            out["day_facts"].append({"day": day, "text": fact + "。", "source": mid, "date": date})
            if not it.get("web") and lid:
                out["ledger"].append({"ledger_id": lid, "text": todo, "change": "progress", "who": "", "source": mid, "date": date, "quote": "", "quote_ok": True,
                                      "note": f"本人 {date} 在飞书回复里{who}了建议" + (f"：{do}" if do else "")})
            if task:
                out["tasks"].append(dict(task, source=mid, date=date))
    return out


def apply_all(res, dry, new=()):
    p_add, p_dup = apply_priors(res["priors"], dry)
    ch, people_conf = apply_people(res["people"], dry)
    r_add, r_dup = apply_rules(res["rules"], dry)
    t_add = apply_tasks(res["tasks"], dry)
    l_chg, l_miss = apply_ledger(res["ledger"], dry)
    relays = apply_relay(res["relay"], dry)
    facts = apply_day_facts(res["day_facts"], list(new), dry)
    conflicts = [dict(c, date=c.get("date") or "") for c in res["conflicts"]] + people_conf
    return {"priors_added": p_add, "priors_duplicate": p_dup, "people_changes": ch, "rules_added": r_add, "rules_duplicate": r_dup, "tasks_added": t_add,
            "ledger_changes": l_chg, "ledger_unmatched": l_miss, "relay_queued": relays, "day_facts_saved": facts, "conflicts": conflicts}


def record(new, skip, res, applied, ts):
    os.makedirs(os.path.join(LEARN_DIR, "results"), exist_ok=True)
    core.save_json(os.path.join(LEARN_DIR, "results", f"{ts}.json"), {"ts": ts, "messages": [a["message_id"] for a in new], "result": res, "applied": applied}, indent=1)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(os.path.join(LEARN_DIR, "learned.jsonl"), "a", encoding="utf-8") as f:
        for a in new:
            n = {k: sum(1 for x in res[k] if x.get("source") == a["message_id"]) for k in KEYS}
            f.write(json.dumps({"message_id": a["message_id"], "date": msg_date(a), "day": a.get("day"), "learned_at": now, "result": f"results/{ts}.json", "counts": n}, ensure_ascii=False) + "\n")
        for a in skip:
            f.write(json.dumps({"message_id": a["message_id"], "date": msg_date(a), "day": a.get("day"), "learned_at": now, "skipped": a.get("_skip") or "只是应一声"}, ensure_ascii=False) + "\n")
    if applied["conflicts"]:
        with open(os.path.join(LEARN_DIR, "conflicts.jsonl"), "a", encoding="utf-8") as f:
            for c in applied["conflicts"]:
                f.write(json.dumps(dict(c, recorded_at=now), ensure_ascii=False) + "\n")


@contextlib.contextmanager
def learn_lock(force=False):
    """学反馈整个过程的文件锁：整理开跑前的学反馈和快路径（--votes-only）不会同时处理同一条表态。
    只有 AI 代办开着（才有快路径）或明确要求（force）才上锁；关着时什么也不多做，理解/_learn/ 里也不会多出锁文件。"""
    if not (force or features.agent_todo_on()):
        yield
        return
    os.makedirs(LEARN_DIR, exist_ok=True)
    fd = os.open(os.path.join(LEARN_DIR, ".lock"), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def run_votes(dry_run=False):
    """只处理对研判建议的表态（不调模型）：同意了的对外发消息建议排成 owner=AI 的账本待办，当天事实和账本记一笔。
    除了表态还说了别的话的回复不动（留给正常的学反馈，表态和别的话一起处理）。返回 {"votes": 条数, "tasks": 排上的待办, "applied": …}；没有要处理的返回 None。"""
    core.need_disk()
    with learn_lock(force=True):
        _, _, votes = pending_all()
        pure = [(a, vs) for a, vs in votes if not a.get("_votes_done")]
        if not pure:
            return None
        res = {k: [] for k in KEYS}
        for k, lst in vote_results(pure).items():
            res[k] = res[k] + lst
        new = [a for a, _ in pure]
        applied = apply_all(res, dry=dry_run, new=new)
        ts = time.strftime("%Y%m%dT%H%M%S")
        if not dry_run:
            record(new, [], res, applied, ts)
        log(f"只处理表态{'（试运行，没落盘）' if dry_run else ''}：{len(pure)} 条回复，待办 +{len(applied['tasks_added'])}，day_facts {len(res['day_facts'])}")
        return {"votes": len(pure), "tasks": applied["tasks_added"], "applied": applied}


def run(dry_run=False, collect=False):
    with learn_lock():
        return _run(dry_run, collect)


def _run(dry_run=False, collect=False):
    core.need_disk()
    os.makedirs(LEARN_DIR, exist_ok=True)
    if collect and dry_run:       # 试运行只读不写：收回复会往正式的 answers.jsonl 追加，所以不收，只学已经存下的
        log("试运行不从飞书收新回复（收回复会往 answers.jsonl 追加），只看已存下的")
    elif collect:
        try:
            import daily_publish as pub
            pub.collect_answers(base())
            # 只有飞书通道才会去飞书取回复（daily_publish.collect_answers 同样按它判断）；其余通道回答只来自网页反馈，不能写成「从飞书收回」
            log("已从飞书收回新回复" if str(prconfig.get("notify.kind") or "file").strip().lower() == "lark" else "没接飞书：回复只来自网页反馈，不用另外收")
        except Exception as e:  # noqa: BLE001  收不到不影响学已有的
            log(f"从飞书收回复失败（用已存下的）：{type(e).__name__}: {e}")
    closed, closed_res = close_replies(dry_run)          # 待确认关账的回复先于模型：确定性解析、直接落账本，记成已学（下面的 pending_all 就不再看到它们）
    if closed:
        log(f"待确认关账的回复 {len(closed)} 条（不送模型）：确认关掉 {sum(1 for r in closed_res if r['action'] == 'confirm')}、本人说还没 {sum(1 for r in closed_res if r['action'] == 'decline')}、已经不挂着 {sum(1 for r in closed_res if r['action'] == 'skip')}"
            + ("（试运行，没落盘）" if dry_run else ""))
        if not dry_run:
            record([], closed, {k: [] for k in KEYS}, {"conflicts": []}, time.strftime("%Y%m%dT%H%M%S") + "c")
    new, skip, votes = pending_all()
    log(f"还没学过的回复 {len(new)} 条（只是应一声、跳过 {len(skip)} 条）" + (f"；对研判建议表了态的 {len(votes)} 条（不送模型，直接记）" if votes else ""))
    if not new and not votes:
        if skip and not dry_run:
            record([], skip, {k: [] for k in KEYS}, {"conflicts": []}, time.strftime("%Y%m%dT%H%M%S"))
        return None
    if new:
        prompt = build_prompt(new)
        log(f"调 claude（learn，提示词 {len(prompt)} 字）")
        raw, tot = ask(prompt, dry=True) if dry_run else ask(prompt)
        res = norm_result(raw, new)
    else:
        res, tot = {k: [] for k in KEYS}, {"cost": 0.0, "calls": 0, "seconds": 0.0, "output_tokens": 0}
    if votes:
        vres = vote_results(votes)
        for k, lst in vres.items():
            res[k] = res[k] + lst
        new = new + [a for a, _ in votes if not any(a is n for n in new)]          # 只表了态的也记进已学（learned.jsonl）；和别的话一起说的已经在 new 里
    applied = apply_all(res, dry=dry_run, new=new)
    ts = time.strftime("%Y%m%dT%H%M%S")
    out = {"ts": ts, "dry_run": dry_run, "messages": [{"message_id": a["message_id"], "date": msg_date(a), "day": a.get("day")} for a in new], "result": res, "applied": applied,
           "usage": tot}
    if dry_run:
        os.makedirs(os.path.join(LEARN_DIR, "dryrun"), exist_ok=True)
        core.save_json(os.path.join(LEARN_DIR, "dryrun", f"{ts}.json"), out, indent=1)
    else:
        record(new, skip, res, applied, ts)
    log(f"学完{'（试运行，没落盘）' if dry_run else ''}：priors +{len(applied['priors_added'])}（重复 {len(applied['priors_duplicate'])}），人物 {len(applied['people_changes'])} 处，"
        f"规矩 +{len(applied['rules_added'])}（重复 {len(applied['rules_duplicate'])}），待办 +{len(applied['tasks_added'])}，"
        f"账本更新 {len(applied['ledger_changes'])}（对不上 {len(applied['ledger_unmatched'])}），冲突 {len(applied['conflicts'])}；"
        f"转告 {len(applied['relay_queued'])} 条进队列，day_facts {len(res['day_facts'])}；费用 ${tot['cost']:.3f}")
    return out


def main():
    ap = argparse.ArgumentParser(description="学反馈：把本人的新回复拆成常识、人物、规矩、待办，落到以后每一步都能用的地方")
    ap.add_argument("--dry-run", action="store_true", help="只出结果，不落盘、不记已学")
    ap.add_argument("--collect", action="store_true", help="先从飞书收新回复")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔）；learn.py 手动跑不看开关，这个参数只为让下面的提示词拼装和 run_understand 一致")
    ap.add_argument("--answers-file", help="试运行用：读这个 jsonl 而不是真的 answers.jsonl（模拟一条网页反馈），必须同时加 --dry-run（只配 --print-prompt 时不用）")
    ap.add_argument("--print-prompt", action="store_true", help="只打印拼好的提示词（不调模型、不写任何东西），看模型拿到了什么")
    ap.add_argument("--votes-only", action="store_true", help="只处理对研判建议的表态（网页「同意建议」、飞书「N 同意」），不调模型、不碰别的回复；tl/serve.py 点同意后的快路径用它")
    a = ap.parse_args()
    if a.answers_file:
        if not (a.dry_run or a.print_prompt):
            sys.exit("--answers-file 只能和 --dry-run 一起用（免得把模拟的反馈记成已学）")
        global ANSWERS_FILE
        ANSWERS_FILE = a.answers_file
    features.set_cli(a.features)
    if a.print_prompt:
        new, _ = pending()
        print(build_prompt(new) if new else "（没有还没学过的回复）")
        return
    if a.votes_only:
        out = run_votes(a.dry_run)
        print(json.dumps(out, ensure_ascii=False, indent=1) if out else "（没有要处理的表态）")
        return
    out = run(a.dry_run, a.collect)
    if out:
        print("\n===== 学反馈结果（模型输出，已规整）=====")
        print(json.dumps(out["result"], ensure_ascii=False, indent=1))
        print(f"\n===== {'会怎么落盘（试运行没有写）' if a.dry_run else '已落盘'} =====")
        print(json.dumps(out["applied"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
