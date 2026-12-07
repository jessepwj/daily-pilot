"""judge：研判（2026-10-19 加，开关 skel/features.json 的 judge；要和 edit 一起开）。

为什么：edit（opus）只看当天材料、账本、前 7 天每天一句话，不读人物页、项目页、微信原文，格式里只有 status；
结果是本人已经回过的事（老陈借钱）被拆成新待办，一次性的帮忙（帮小周开电脑）在账本里挂了 5 天。
本人要的：每条事项先说清现在到哪了；了结的写结论；还剩的给方案建议和判断。这一步要读很多上下文，不让 opus 读（贵），
放在 compose 和 edit 之间多加一轮 sonnet，edit 只吃研判的精简结果。

做什么（这个模块不调模型，调模型在 understand.py 的 step_judge，每包一次 `claude -p`）：
  prepare   备「相关上下文」，再按上下文分组、装包（并查集 + 按字数装）：
              事项   05_成稿.json 的 todos（编号 C<序号>）、账本里挂着的事（open_items，编号用账本编号）；
                     不研判的：由该会话找本人的、本人已在网页打过标签的、营销短信和陌生来电（skipped，记原因）
              认人认项目  people.json、wiki 人物页名、近 7 天微信聊天名；writeback_map.json 的项目 + 关键词
              每个人  query.py 的已有决定和挂着的事（近 30 天，函数调用）、近 7 天微信原文最后几十条、day_facts 里提到他的
              微信来源的候选待办  同一聊天里这条之后的后续消息，标出来源消息是不是本人自己发的
              账本事项  每天的记录、挂了几天、几天没动静
              分组  材料有重叠就并成一组（同一个人、同一个项目、账本和候选接着的同一件事），同一组不拆（一组自己超了才拆）；
                    组和组按字数装包，每包约 4 万字；包间并行最多 4 个
            每包的材料另存 理解/<日期>/judge/<包号>.material.md
  norm_pack 规整模型输出（枚举、日期、basis 原话要能在这一包的材料里找到、涉及钱/承诺/账号的写明「你来定，AI 不会代办」）
  merge     各包合成 05a_研判.json
  section_for_edit / rules_for_edit  edit 材料里的「研判结果」一节（几千字内）和只在有研判时加的规则
  attach    edit 之后，按 id 和 ledger_id 把研判字段挂到 05b 的 todos 和 ledger 上；账本去留（关掉、到某天再提醒）落进 ledger 条目；
            已了结、本人已回复的待办不进「要你做的」（edit 没照做又没写推翻理由的，脚本补）；对不上的记进 _meta
  check     研判的 basis 原话能在包材料里找到（用 understand.check_quote）
出错只记日志、跳过研判，不挡整次运行。

核对证据（2026-10-20 加，skel/judge_probe.py，默认开，关法见该文件开头）：备材料时，事项文字（含账本每天的记录）里提到事件单号、会话（标题、「xxx会话」、「电脑线 10:04」）、
  本机配置（钩子、定时任务、launchd、语音提醒）的，脚本先去取那边的最新状态（事件单的当前状态和方案、会话最近的回复和本人在里面说的话、钩子和任务是否已存在），
  作为「核对证据」放进该组材料（group_md）；有证据的那一包，材料开头多一段怎么用它的规则（probe_rules，来自 prompts/judge_probe.md，不进 rules_for_judge 的 extra）：
  办完的写已了结并附证据，没办的写卡在哪。取不到写「没取到」，不影响整轮。靠会话记录判了结、该关而把握不到「高」的（事件单、本机配置这类现成状态不在此列），norm_item 降成「把握低」（不强制折叠、不强制关账本；原话记在 confidence_model）。
  同时「由该会话找本人」的条目不再跳过（skip_reason 的 session_ok），纳入研判核对；牵连同一个会话或事件单的事项并成一组（证据只放一份）。

AI 代办（2026-10-20 加，开关 skel/features.json 的 agent_todo，要和 judge、edit 一起开，细节在 skel/agent_todo.py 开头）：
  提示词多一段（prompts/judge_agent.md，rules_for_judge）：每条还剩的事定谁来办 owner（本人 / AI / 对方 / 无），ai_action 扩成查资料、起草、准备、提醒、发消息几类；
  norm_item 规整时把硬规则写在代码里（涉及钱、承诺、账号、发布上线、删除的不许发消息，只许起草、准备、查资料、提醒，并标 owner_decides；不认识的 kind 丢掉）；
  attach 在 05b 顶层多挂 agent（交给 AI 办的事项），publish 据此落进账本、写「AI 替你办」；edit 材料里每条多一个「办：AI / 对方」，规则多一段（prompts/edit_judge_agent.md）。
  开关关着：提示词、规整、挂接、edit 材料都和没有这个功能时逐字一样。
"""
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import features  # noqa: E402
from skel import judge_probe as PB  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core  # noqa: E402

PACK_CHARS = 40000            # 每包材料约这么多字
PAR_PACKS = 4                 # 包间并行最多这么多个
WX_DAYS = 7                   # 微信原文看近几天
WX_LAST = 40                  # 每个人只留最后这么多条
WX_CHARS = 5200               # 每个人的微信原文最多这么多字
WX_MSG = 150                  # 每条消息最多这么多字
QUERY_LIMIT = 12              # 每个人 query 最多这么多行
QUERY_DAYS = 30
FACT_LINES = 8                # day_facts 里提到他的，每个人最多这么多条
FOLLOW_N = 8                  # 来源消息之后的后续消息，最多这么多条
HIST_N = 10                   # 账本事项每天的记录，最多这么多条
HOT_KEY = 8                   # 一个人或项目牵连的事项超过这么多，就不拿它当并组的依据（太泛了），只给上下文
MIN_NAME = 2

STAGES = ("已了结", "本人已回复", "还剩", "等对方", "该关")
CLOSED_STAGES = ("已了结", "本人已回复", "该关")
VERDICTS = ("建议接受", "建议拒绝", "先等", "不用你管")
CONFS = ("高", "中", "低")
KEEPS = ("继续挂", "关掉", "到某天再提醒")
# 涉及钱、对别人的承诺、账号三类字（OWNER_RE 是三类合起来，写法和以前一样；分开放是为了说得出一条属于哪一类，close_review 的清单、审计脚本用）
OWNER_MONEY = r"借钱|借款|贷款|付款|付钱|转账|转钱|还钱|给钱|退钱|垫钱|出钱|收款|付费|\d\s*元|打钱|汇款|支付|预支|垫付|充值|报销|发票|欠|价格|报价|打折"
OWNER_PROMISE = r"承诺|答应|保证|签约|合同"
OWNER_ACCOUNT = r"密钥|密码|账号|账户|登录|授权|验证码|轮换|API|key"
# 「答应」收窄（2026-12-06）：「AI 答应：……」是 AI 答应本人的事，「答应」是这类条目的名字、不是本人对别人的承诺（夜里核对 ledger_dream.is_sensitive 一直这样处理，这里是同一句，两处共用）；
# 「某某答应发图」是别人答应本人的事，也不算本人的承诺。其余沾钱、账号的照旧算。只在文字开头认（条目文字都是「谁 + 答应 + 什么」的写法），中间出现的「答应」照旧算
AI_PROMISE_RE = re.compile(r"^AI ?答应[：:]?\s*")
OTHER_PROMISE_RE = re.compile(r"^([^\s，,；;。：:（()）答]{2,6})答应")
NOT_A_NAME_RE = re.compile(r"^(?:本人|我|自己|用户|AI|已|还|没|不|未|先|再|曾|将|会|要|该|应|需|须|别|勿|想|可|能|如何|怎么)|是否|能否|可否|是不是|要不要|考虑|决定|拒绝|同意|接受")      # 开头或中间有这些字的不当成人名（本人答应、是否答应……仍按本人的承诺算，宁可多拦）


def own_promise_text(text):
    """判「涉及钱、对别人的承诺、账号」之前先把「别人的答应」拿掉：开头是「AI 答应：」的去掉这个前缀，开头是「某某答应……」的去掉「答应」两个字（某某得像个人名：2–6 个字、不含本人 / 是否 / 要不要这类字，拿不准就不拿掉，仍按本人的承诺算）。"""
    t = str(text or "")
    t2 = AI_PROMISE_RE.sub("", t, count=1)
    if t2 != t:
        return t2
    m = OTHER_PROMISE_RE.match(t)
    if m and not NOT_A_NAME_RE.search(m.group(1)):
        return m.group(1) + t[m.end():]
    return t


class NarrowRe:
    """正则的包装：只有 search，先 own_promise_text 再查（OWNER_RE、MONEY_RE 的调用方都只用 .search，调用方式不变）。"""

    def __init__(self, pattern, flags=0):
        self.pattern = pattern
        self._re = re.compile(pattern, flags)

    def search(self, text, *a, **kw):
        return self._re.search(own_promise_text(text), *a, **kw)


OWNER_RE = NarrowRe("|".join((OWNER_MONEY, OWNER_PROMISE, OWNER_ACCOUNT)), re.I)
_OWNER_RE_OLD = re.compile("|".join((OWNER_MONEY, OWNER_PROMISE, OWNER_ACCOUNT)), re.I)      # 收窄前的写法


def _old_owner_press(text):
    """收窄前会压住、收窄后不压的（「AI 答应：…」「某某答应…」），把握不到「高」时：close_review 开着就仍压成待确认，
    进「我看已经办完了」，两晚没说「还没」才自动关；不靠把握中当场关（这类事本来就是为不再一直挂着才收窄的，但先过目更稳）。"""
    from skel import features as F
    return F.close_review_on() and _OWNER_RE_OLD.search(text or "") is not None


def owner_kind(text):
    """这段文字涉及哪一类：money 钱 | promise 对别人的承诺 | account 账号；都不涉及返回 ""。一段话涉及几类时钱优先，其次承诺、账号。"""
    t = own_promise_text(text)
    if re.search(OWNER_MONEY + r"|花钱|购买|下单", t, re.I):
        return "money"
    if re.search(OWNER_PROMISE, t, re.I):
        return "promise"
    if re.search(OWNER_ACCOUNT, t, re.I):
        return "account"
    return ""


OWNER_SAY = "你来定，AI 不会代办"
# 研判明说「不自动关」的两种话（norm_item 里加的）：涉及钱、承诺、账号把握不到高；靠会话记录判的了结把握不到高。attach 看到这两句，edit 不能把条目关成 done / dropped
NO_AUTO_CLOSE_MARKS = ("涉及钱、对别人的承诺或账号，把握不到高，不自动关", "靠会话记录判的了结，把握不到高，只当线索，不自动关")

# 不研判的事项
SKIP_SESSION_RE = re.compile(r"由该会话|该会话自己|AI\s*等本人|等本人拍板|电脑线\s*S\d+.*等本人|AI\s*在等本人")
MONEY_RE = NarrowRe(r"付款|付钱|花钱|购买|下单|\d[\d,]*\s*元|转账|打钱|充值|承诺|答应")        # 涉及花钱或对别人的承诺的，不算「由该会话找本人」（同 prompts/edit.md）；「答应」同 OWNER_RE 收窄
SKIP_AD_STRONG_RE = re.compile(r"推广短信|营销短信|陌生(?:号码|来电|人)|骚扰|未接来电")          # 文字本身就说了来源是营销短信、陌生号码、骚扰来电：照旧跳过
SKIP_AD_RE = re.compile(r"营销|推广短信|广告|陌生(?:号码|来电|人)|骚扰|未接来电|验证码|外卖红包|霸王餐")      # 只有「广告」「验证码」这类字：要来源是短信或陌生号码才跳过（2026-12-06；旧规则下「跟进广告投放的活」「等朋友发验证码」这类真事也被当营销短信跳过了）
SMS_SOURCE_RE = re.compile(r"短信|陌生(?:号码|来电|人)|未接来电|骚扰电话")

STOP_NAMES = {"本人", "用户", "电脑", "手机", "微信", "对方", "客户", "朋友", "老板", "老师", "同学", "家人", "AI", "ai",
              "OK", "ok", "我", "你", "他", "她", "群里", "小红书", "抖音", "官方",
              "账号"}             # 微信联系人名带后缀（如「账号-平台」）截成「账号」，会把所有说到账号的事都认成这个人

# 项目的关键词：key / title 本身 + about 里长度 ≥4 的英文词 + 配置里补的词（writeback_map.json 里项目的 words 字段；没列的项目只用前两样）
PROJECT_EXTRA = {}


def owner_names():
    """本人的名字和自称（配置 owner.name / owner.aliases）：从人物里剔除本人用。没配返回空集合。"""
    out = set()
    try:
        n = prconfig.get("owner.name", "")
        if isinstance(n, str) and n.strip() and prconfig.PLACEHOLDER not in n:
            out.add(n.strip())
        for a in prconfig.get("owner.aliases", []) or []:
            if isinstance(a, str) and a.strip() and prconfig.PLACEHOLDER not in a:
                out.add(a.strip())
    except Exception:  # noqa: BLE001
        pass
    return out


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


SECRET_RE = re.compile(r"(?i)(?:\b(?:sk|oc_sk|ak|pk|api[_-]?key|token|ghp|xox[bp])[-_][A-Za-z0-9_\-]{10,})|(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{28,}(?![A-Za-z0-9_\-])")


def scrub(s):
    """进材料的外部文字（微信原文、知识库行…）：密钥一类的长串隐去、卡号、身份证号这类长数字遮中间，手机号不遮（同 material.mask）。密钥进了提示词就会进缓存、日志和 runs。"""
    from skel import material as M
    return SECRET_RE.sub("〔密钥已隐去〕", M.mask(str(s or "")))


def clip(s, n):
    s = scrub(re.sub(r"\s+", " ", str(s or "")).strip())
    return s if len(s) <= n else s[:n].rstrip() + "…"


def wx_root():
    return os.path.join(core.DISK, "个人记录", "微信", "原料")


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def jsonl(path):
    out = []
    for ln in read(path).splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def hm_of(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def md_of(ts):
    return time.strftime("%m-%d", time.localtime(ts))


# ---------------------------------------------------------------- 微信原文
class Wechat:
    """近 WX_DAYS 天的微信聊天（原料/<日期>/chats/*.json），按聊天名找人的消息。"""

    def __init__(self, day):
        self.day = day
        self.chats = []         # {day, name, nick, remark, type, msgs:[{ts, me, who, text}]}
        d0 = dt.date.fromisoformat(day)
        for k in range(WX_DAYS - 1, -1, -1):
            d = (d0 - dt.timedelta(days=k)).isoformat()
            cdir = os.path.join(wx_root(), d, "chats")
            try:
                files = sorted(os.listdir(cdir))
            except OSError:
                continue
            for fn in files:
                if not fn.endswith(".json"):
                    continue
                c = core.load_json(os.path.join(cdir, fn))
                if not isinstance(c, dict):
                    continue
                msgs = []
                for m in c.get("messages") or []:
                    if not isinstance(m, dict):
                        continue
                    me = m.get("from") == "me"
                    text = str(m.get("text") or "").strip() or (f"[{m.get('kind')}]" if m.get("kind") else "")
                    if text:
                        msgs.append({"ts": m.get("ts") or 0, "me": me, "who": "本人" if me else (m.get("from") or c.get("name") or ""), "text": text})
                msgs.sort(key=lambda x: x["ts"])
                self.chats.append({"day": d, "file": fn, "name": c.get("name") or "", "nick": c.get("nick") or "", "remark": c.get("remark") or "",
                                   "type": c.get("type") or "", "msgs": msgs})

    def names(self):
        """私聊的显示名（备注、名字、昵称）→ 给认人用。"""
        out = []
        for c in self.chats:
            if c["type"] == "group":
                continue
            for n in (c["remark"], c["name"], c["nick"]):
                if n and n not in out:
                    out.append(n)
        return out

    def chats_of(self, aliases):
        res = []
        for c in self.chats:
            names = [n for n in (c["remark"], c["name"], c["nick"]) if n]
            if any(a and (a in n or n in a) and min(len(a), len(n)) >= MIN_NAME for a in aliases for n in names):
                res.append(c)
        return res

    def last_lines(self, aliases, day_end_ts=None):
        """这个人近几天的消息（所有他的聊天合起来按时间排），最后 WX_LAST 条、总字数不超过 WX_CHARS。返回行列表。"""
        rows = []
        for c in self.chats_of(aliases):
            tag = "" if c["type"] != "group" else f"［群：{clip(c['name'], 12)}］"
            for m in c["msgs"]:
                if day_end_ts is None or m["ts"] <= day_end_ts:
                    rows.append((m["ts"], f"{md_of(m['ts'])} {hm_of(m['ts'])[:5]} {tag}{m['who']}：{clip(m['text'], WX_MSG)}"))
        rows.sort()
        lines = [r[1] for r in rows[-WX_LAST:]]
        while lines and sum(len(x) + 1 for x in lines) > WX_CHARS:
            lines.pop(0)
        return lines


# ---------------------------------------------------------------- 认人、认项目
def load_cards():
    d = core.load_json(os.path.join(core.TL_ROOT, "people.json"), {}) or {}
    return [c for c in d.get("people") or [] if isinstance(c, dict) and c.get("name")]


def alias_ok(a):
    a = str(a or "").strip()
    if len(a) < MIN_NAME or a in STOP_NAMES or "@" in a or re.fullmatch(r"[\d\W_]+", a):
        return False
    if re.fullmatch(r"[A-Za-z0-9 .\-_]+", a) and len(a) < 3:
        return False
    return True


class People:
    """别名 → 人名。来源（越靠前越优先）：people.json 人物卡、wiki 人物页名、近 7 天私聊名。"""

    def __init__(self, wx):
        self.alias = {}              # 小写别名 → 人名
        self.aliases = {}            # 人名 → [别名…]
        self.cards = {c["name"]: c for c in load_cards()}

        def add(a, canon):
            a = str(a or "").strip()
            if not alias_ok(a) or not alias_ok(canon):
                return
            key = a.lower()
            if key not in self.alias:
                self.alias[key] = canon
            lst = self.aliases.setdefault(canon, [])
            if a not in lst:
                lst.append(a)
        for c in load_cards():
            if c["name"] in owner_names() or c.get("role") == "本人":
                continue
            for a in [c["name"]] + list(c.get("aliases") or []) + list(c.get("wechat") or []):
                add(a, c["name"])
        try:
            from skel import query as Q
            for fam in Q.build_people_index():
                short = Q.first_segment(fam)
                canon = self.alias.get(short.lower()) or self.alias.get(fam.lower()) or short
                add(fam, canon)
                add(short, canon)
        except Exception as e:  # noqa: BLE001
            log(f"  研判：wiki 人物页名没读成（只用人物卡和聊天名认人）：{type(e).__name__}: {e}")
        for n in wx.names():
            short = re.split(r"[-（(\s]", n)[0]
            canon = self.alias.get(n.lower()) or self.alias.get(short.lower()) or short
            add(n, canon)
            add(short, canon)
        self._order = sorted(self.alias, key=len, reverse=True)

    def find(self, text):
        """文字里提到的人（人名列表，按出现顺序）。较长的别名先匹配，匹配过的位置不再匹配（「老陈头」不再单独算「老陈」又一次）。"""
        t = str(text or "")
        low = t.lower()
        taken = [False] * len(low)
        hits = []
        for a in self._order:
            if re.fullmatch(r"[a-z0-9 .\-_]+", a):
                pat = re.compile(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])")
            else:
                pat = re.compile(re.escape(a))
            for m in pat.finditer(low):
                if any(taken[m.start():m.end()]):
                    continue
                for i in range(m.start(), m.end()):
                    taken[i] = True
                hits.append((m.start(), self.alias[a]))
        out = []
        for _, n in sorted(hits):
            if n not in out:
                out.append(n)
        return out


def project_defs():
    try:
        from skel import query as Q
        projs = Q.norm_projects(Q.load_json(Q.map_path()) or [])
    except Exception:  # noqa: BLE001
        projs = []
    out = []
    for p in projs:
        words = [p["key"], p["title"]] + re.findall(r"[A-Za-z][A-Za-z0-9\-]{3,}", p.get("about") or "") + PROJECT_EXTRA.get(p["key"], []) + list(p.get("words") or [])
        words = [w for w in dict.fromkeys(w.strip() for w in words) if len(w) >= 2]
        out.append({"key": p["key"], "title": p["title"], "words": words})
    return out


def find_projects(projects, text):
    low = str(text or "").lower().replace(" ", "")
    return [p["key"] for p in projects if any(w.lower().replace(" ", "") in low for w in p["words"])]


# ---------------------------------------------------------------- query.py（已有决定和挂着的事）
def query_rows(day, person=None, project=None, q=None, days=QUERY_DAYS, limit=QUERY_LIMIT):
    """import query.py 直接调（不起子进程）。它把结果打印到 stdout，这里接住当 JSON 读。认不出人、出错都返回空列表，不抛。"""
    from skel import query as Q
    if core.VAULT:
        os.environ.setdefault("QUERY_VAULT", core.VAULT)
    argv = ["--days", str(days), "--limit", str(limit), "--json", "--today", day]
    if person:
        argv += ["--person", person]
    if project:
        argv += ["--project", project]
    if q:
        argv += ["--q", q]
    buf = io.StringIO()
    try:
        args = Q.build_parser().parse_args(argv)
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = Q.run(args)
        if rc not in (0, None):
            return []
        doc = json.loads(buf.getvalue() or "{}")
    except (Exception, SystemExit):      # noqa: BLE001  query 里 argparse 出错会 SystemExit
        return []
    rows = []
    for r in doc.get("rows") or []:
        if str(r.get("date") or "") > day:
            continue
        rows.append(f"{r.get('date', '')} {r.get('time', '')}｜{r.get('who', '')}｜{r.get('kind', '')}：{clip(r.get('event'), 120)}｜{r.get('status') or '—'}")
    return rows


# ---------------------------------------------------------------- 事项
def hist_lines(item, n=HIST_N):
    out = []
    for h in (item.get("history") or [])[-n:]:
        out.append(f"{str(h.get('day', ''))[5:]} {h.get('mode', '')} {h.get('change', '')} → {h.get('status', '')}：{clip(h.get('note'), 150)}")
    return out


QUIET_RE = re.compile(r"没有动静|没有变化|没动静|无动静|无变化|没有任何")


def quiet_days(item, day):
    """账本事项几天没动静：最近一条「有实质内容」的记录（不是「今天材料没有动静」）距今几天；没有实质记录就从 since 算。"""
    last = str(item.get("since") or day)[:10]
    for h in item.get("history") or []:
        note = str(h.get("note") or "")
        if h.get("change") in ("new", "progress", "done", "agree", "disagree", "note", "dropped", "waiting") and not QUIET_RE.search(note):
            last = max(last, str(h.get("day") or "")[:10] or last)
    return L.days_between(last, day)


def sms_source(item):
    """这条事项的来源是短信或陌生号码吗（「营销短信或陌生来电」这条跳过规则只用在这样的事项上）。
    成稿候选看 src（出处）；账本事项看建账时记的出处（origin 的 where、source）、第一笔记录和 who（整串是号码的算陌生号码）。别的来源（会话、微信、录音……）不算，哪怕文字里有「广告」「验证码」。"""
    x = item.get("ledger") or {}
    o = x.get("origin") if isinstance(x.get("origin"), dict) else {}
    first = (x.get("history") or [{}])[0] if x.get("history") else {}
    parts = [item.get("src"), o.get("where"), o.get("source"), first.get("note") if item.get("kind_of") == "ledger" else "", x.get("source")]
    if SMS_SOURCE_RE.search(" ".join(str(p or "") for p in parts)):
        return True
    return bool(re.fullmatch(r"\+?\d[\d\s-]{6,}", str(item.get("who") or "").strip()))


def skip_reason(item, ledger_items, web_ids, session_ok=False):
    """不研判的理由（空 = 要研判）。item：{id, text, who, kind, src, note, ...}。
    session_ok：核对证据开着时为真——「由该会话找本人」的不再跳过（要去那个会话、事件单、本机配置里核对是不是已经办完，见 skel/judge_probe.py）。"""
    blob = " ".join(str(item.get(k) or "") for k in ("text", "src", "note", "thread", "last_note"))
    if not MONEY_RE.search(blob) and not session_ok:
        if item.get("kind_of") == "todo" and item.get("kind") == "等本人" and "电脑线" in str(item.get("src") or ""):
            return "由该会话找本人"
        if SKIP_SESSION_RE.search(blob):
            return "由该会话找本人"
    if not item.get("people") and (SKIP_AD_STRONG_RE.search(blob) or (SKIP_AD_RE.search(blob) and sms_source(item))):
        return "营销短信或陌生来电"
    lid = item.get("ledger_id") or (item["id"] if item.get("kind_of") == "ledger" else "")
    if lid and lid in web_ids:
        return "本人已在网页打过标签"
    return ""


def web_tagged_ids(ledger, day, days=3):
    """最近几天本人在网页打过标签的账本条目。"""
    ids = set()
    for x in ledger.get("items", []):
        for h in x.get("history") or []:
            if h.get("mode") == "web" and h.get("change") in ("done", "dropped", "waiting", "note", "agree", "disagree") and 0 <= L.days_between(str(h.get("day") or "")[:10], day) <= days:
                ids.add(x["id"])
    return ids


def all_open(ledger, day):
    """这天或之前开始、还 open / waiting 的全部条目（含交给 AI 办的、提醒日没到的）。"""
    return [x for x in ledger.get("items", []) if x.get("status") in L.OPEN and str(x.get("since", "")) <= day]


def why_hidden(x, day):
    if x.get("owner") == "AI":
        return "交给 AI 办的，平时不放到本人面前"
    return f"本人定的提醒日 {x.get('remind_on')} 还没到，平时不放到本人面前"


def collect_items(day, comp, ledger):
    """要研判和不研判的事项。返回 (items, skipped)。item：
    {id, kind_of "todo"|"ledger", text, who, kind, when, src, quote, ids, ledger_id(候选配上的账本条目), item(账本条目原样)…}"""
    led_open = L.open_items(ledger, day)
    web_ids = web_tagged_ids(ledger, day)
    items, skipped = [], []
    session_ok = PB.probe_on()
    # close_review 开着：研判看全部挂着的（提醒日没到的、交给 AI 办的也看），提醒日、owner 只管放不放到本人面前，不再让研判看不见（2026-12-06）
    led_judged = all_open(ledger, day) if features.close_review_on() else led_open
    for k, t in enumerate(comp.get("todos") or []):
        if not isinstance(t, dict) or not str(t.get("text") or "").strip():
            continue
        it = {"id": f"C{k}", "kind_of": "todo", "idx": k, "text": str(t.get("text") or "").strip(), "who": str(t.get("who") or ""), "kind": str(t.get("kind") or ""),
              "when": str(t.get("when") or ""), "src": str(t.get("src") or ""), "quote": str(t.get("quote") or ""), "ids": list(t.get("ids") or [])}
        if isinstance(t.get("selfcheck"), dict):          # 上一步自查（skel/selfcheck.py，开关 selfcheck）查到、推断出的结论；关着时 comp 里没有这个字段，材料和以前一字不差
            it["selfcheck"] = t["selfcheck"]
        near = max(((L.sim(it["text"], x.get("text", "")), x) for x in led_open), default=(0, None), key=lambda p: p[0])
        it["ledger_near"] = near[1]["id"] if near[1] is not None and near[0] >= 0.5 else ""
        it["ledger_id"] = it["ledger_near"]
        items.append(it)
    for x in led_judged:
        last = (x.get("history") or [{}])[-1]
        row = {"id": x["id"], "kind_of": "ledger", "text": x.get("text", ""), "who": x.get("who", ""), "kind": "", "src": "", "quote": "", "ids": [],
               "note": last.get("note", ""), "last_note": last.get("note", ""), "thread": x.get("thread", ""), "ledger": x, "ledger_id": x["id"]}
        if L.is_hidden(x, day):          # 平时不放到本人面前的（交给 AI 办的、提醒日没到的）：研判只判办完了没有，别的不动
            row["hidden"] = why_hidden(x, day)
        items.append(row)
    keep = []
    for it in items:
        why = skip_reason(it, led_open, web_ids, session_ok=session_ok)
        if why:
            skipped.append({"id": it["id"], "reason": why, "text": clip(it["text"], 60)})
        else:
            keep.append(it)
    return keep, skipped


# ---------------------------------------------------------------- 分组（并查集）
class UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[b] = a


def group_items(items):
    """items 里每条有 people（人名列表）、projects（项目 key 列表）。材料有重叠就并成一组：同一个人、同一个项目、
    候选和它配上的账本条目（接着的同一件事）。牵连事项太多的人或项目（> HOT_KEY）太泛，不拿来并组。返回 [[item…]]，组按最早的事项在前。"""
    n = len(items)
    uf = UF(n)
    keys = {}
    for i, it in enumerate(items):
        for p in it.get("people") or []:
            keys.setdefault("p:" + p, []).append(i)
        for j in it.get("projects") or []:
            keys.setdefault("j:" + j, []).append(i)
        for x in it.get("probe_keys") or []:                 # 牵连同一个会话、同一张事件单的并一组（核对证据只放一份）
            keys.setdefault("x:" + x, []).append(i)
    for k, idx in keys.items():
        if 1 < len(idx) <= HOT_KEY:
            for i in idx[1:]:
                uf.union(idx[0], i)
    pos = {it["id"]: i for i, it in enumerate(items)}
    for i, it in enumerate(items):
        lid = it.get("ledger_near")
        if lid and lid in pos:
            uf.union(i, pos[lid])
    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(items[i])
    return sorted(groups.values(), key=lambda g: min(items.index(x) for x in g))


# ---------------------------------------------------------------- 材料
class Ctx:
    """一次 prepare 里共用的东西（缓存：同一个人只查一次）。"""

    def __init__(self, day, cutoff, comp, ledger):
        self.day, self.cutoff = day, cutoff
        self.comp, self.ledger = comp, ledger
        self.wx = Wechat(day)
        self.people = People(self.wx)
        self.projects = project_defs()
        self.facts = jsonl(os.path.join(core.understand_root(), "_learn", "day_facts.jsonl"))
        self.prober = PB.Prober(day, say=log) if PB.probe_on() else None          # 核对证据（skel/judge_probe.py）；关着是 None
        self._person, self._project = {}, {}
        self.day_end = self.cutoff_ts()

    def cutoff_ts(self):
        c = self.cutoff or "24:00"
        try:
            h, m = (int(x) for x in c.split(":")[:2])
            base = dt.datetime.strptime(self.day, "%Y-%m-%d")
            return (base + dt.timedelta(hours=h, minutes=m)).timestamp()
        except ValueError:
            return None

    def person_block(self, name):
        if name in self._person:
            return self._person[name]
        als = self.people.aliases.get(name) or [name]
        rows = query_rows(self.day, person=name) or query_rows(self.day, q=name, limit=8)
        wx = self.wx.last_lines(als, self.day_end)
        facts = []
        for f in self.facts:
            if lo_day(self.day, 14) <= str(f.get("day", ""))[:10] <= self.day and any(a.lower() in str(f.get("text", "")).lower() for a in als):
                facts.append(f"（{str(f.get('day', ''))[5:10]}）{clip(f.get('text'), 260)}")
        out = [f"**人：{name}**" + (f"（别名：{'、'.join(a for a in als if a != name)[:80]}）" if len(als) > 1 else "")]
        card = self.people.cards.get(name)
        if card:
            out.append(f"人物卡：{clip(card.get('role'), 40)}；{clip(card.get('notes') or card.get('scenes'), 240)}")
        out.append("已有决定和挂着的事（个人记录整理写进知识库的，近 30 天）：" if rows else "已有决定和挂着的事：（知识库里没查到）")
        out += [f"  - {r}" for r in rows]
        out.append(f"近 {WX_DAYS} 天和他的微信原文（最后 {len(wx)} 条；「本人」= {prconfig.owner_name()}）：" if wx else "近 7 天和他的微信原文：（没有）")
        out += [f"  {r}" for r in wx]
        if facts:
            out.append("本人亲口补充过的、提到他的（day_facts）：")
            out += [f"  - {r}" for r in facts[-FACT_LINES:]]
        blk = "\n".join(out)
        self._person[name] = blk
        return blk

    def project_block(self, key):
        if key in self._project:
            return self._project[key]
        rows = query_rows(self.day, project=key, days=14, limit=8)
        blk = f"**项目：{key}**\n" + ("\n".join(f"  - {r}" for r in rows) if rows else "  （知识库里没查到近 14 天的）")
        self._project[key] = blk
        return blk


def lo_day(day, n):
    return (dt.date.fromisoformat(day) - dt.timedelta(days=n)).isoformat()


def find_source(ctx, it):
    """微信来源的候选待办：在 src 里认出聊天和时刻、在聊天里找来源消息。返回 (来源消息行, 后续消息行列表, 来源是不是本人发的) 或 None。"""
    src = it.get("src") or ""
    if not re.search(r"微信|消息|回复", src + it.get("text", "")) and not it.get("people"):
        return None
    names = [it.get("who", "")] + (it.get("people") or [])
    als = []
    for n in names:
        als += ctx.people.aliases.get(n, [n]) if n else []
    chats = [c for c in ctx.wx.chats_of([a for a in als if a]) if c["day"] == ctx.day and c["type"] != "group"] if als else []
    if not chats:
        return None
    q = norm(it.get("quote"))
    times = [int(h) * 60 + int(m) for h, m in re.findall(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)", src)]
    best = None
    for c in chats:
        for i, m in enumerate(c["msgs"]):
            tm = int(time.strftime("%H", time.localtime(m["ts"]))) * 60 + int(time.strftime("%M", time.localtime(m["ts"])))
            score = 0
            nt = norm(m["text"])
            if len(q) >= 3 and (q in nt or (len(nt) >= 3 and nt in q)):
                score += 3
            if times and any(abs(tm - t) <= 1 for t in times):
                score += 2
            if score and (best is None or score > best[0]):
                best = (score, c, i)
    if best is None:
        return None
    _, c, i = best
    m = c["msgs"][i]
    head = f"{md_of(m['ts'])} {hm_of(m['ts'])} {m['who']}（{'本人自己发的 is me' if m['me'] else '对方发的'}）：{clip(m['text'], 300)}"
    follow = [f"{md_of(x['ts'])} {hm_of(x['ts'])} {x['who']}：{clip(x['text'], WX_MSG)}" for x in c["msgs"][i + 1:i + 1 + FOLLOW_N]
              if ctx.day_end is None or x["ts"] <= ctx.day_end]
    return head, follow, m["me"], c["name"]


def evidence_line(it, emap):
    """事项下面的一行：它牵连的核对证据（正文在本组末尾「核对证据」里）。没有证据（没触发取证）返回空串，材料和没有这个功能时一样。"""
    evs = it.get("evidence") or []
    if not evs or not emap:
        return ""
    return "核对证据：" + "、".join(f"[{emap[e['key']]}] {e['label']}" + ("" if e["ok"] else "（没取到）") for e in evs if e["key"] in emap)


def item_md(ctx, it, emap=None):
    body = _item_md(ctx, it)
    line = evidence_line(it, emap)
    return body + ("\n" + line if line else "")


def _item_md(ctx, it):
    if it["kind_of"] == "todo":
        out = [f"#### [{it['id']}] 成稿待办｜{it['who'] or '本人'}｜{it['kind'] or '待办'}" + (f"｜时间：{it['when']}" if it["when"] else ""),
               f"文字：{it['text']}"]
        if it["src"]:
            out.append(f"出处：{it['src']}")
        if it["quote"]:
            out.append(f"原话：「{it['quote']}」")
        if it.get("ledger_near"):
            out.append(f"（可能和账本里挂着的 {it['ledger_near']} 是同一件事）")
        if it.get("selfcheck"):
            from skel import selfcheck as SC
            out.append(SC.judge_line(it["selfcheck"]))
        s = find_source(ctx, it)
        if s:
            head, follow, me, chat = s
            out.append(f"来源消息（微信「{chat}」，{'**本人自己发的（is me）：这是本人自己的回复或提议**' if me else '对方发的'}）：{head}")
            out.append("后续消息（同一聊天里这条之后的）：" if follow else "后续消息：（这条之后同一聊天里没有新消息）")
            out += [f"  - {r}" for r in follow]
        else:
            out.append("（没能在微信原文里定位到来源消息；看下面这个人近 7 天的微信原文）" if "微信" in it["src"] else "")
        return "\n".join(x for x in out if x != "")
    x = it["ledger"]
    q = quiet_days(x, ctx.day)
    out = [f"#### [{x['id']}] 账本挂着的事｜{x.get('who', '')}｜状态 {x['status']}｜{x.get('since', '')} 起已挂 {L.days_between(x.get('since', ctx.day), ctx.day)} 天"
           + f"｜上次放到本人面前：{x.get('last_reported') or '没放过'}｜{q} 天没有实质动静" + ("（3 天以上：必须给 keep 和理由）" if q >= 3 else ""),
           f"文字：{x['text']}"]
    if x.get("thread"):
        out.append(f"所属：{x['thread']}")
    if it.get("hidden"):
        out.append(f"注意：{it['hidden']}；这一条只请你判断办完了没有（stage、conclusion、keep 照常给），不用给建议和 ai_action")
    out.append("每天的记录（旧在前）：")
    out += [f"  - {r}" for r in hist_lines(x)] or ["  - （没有）"]
    return "\n".join(out)


def decisions_for(ctx, names):
    out = []
    for k, d in enumerate(ctx.comp.get("decisions") or []):
        blob = " ".join(str(d.get(f) or "") for f in ("text", "with", "src"))
        if names and any(n in ctx.people.find(blob) for n in names):
            out.append(f"  - [D{k}] {clip(d.get('text'), 200)}（{d.get('time', '')}，和{d.get('with', '')}；出处：{clip(d.get('src'), 60)}；原话：「{clip(d.get('quote'), 80)}」）")
    return out


def closed_for(ctx, names, group):
    out = []
    texts = [g["text"] for g in group]
    for x in L.recent_closed(ctx.ledger, ctx.day):
        blob = f"{x.get('who', '')} {x.get('text', '')}"
        hit = bool(set(ctx.people.find(blob)) & set(names)) or any(L.sim(t, x.get("text", "")) >= 0.3 for t in texts)
        if hit:
            last = (x.get("history") or [{}])[-1]
            out.append(f"  - {x['id']}｜{x.get('who', '')}｜{clip(x['text'], 90)}｜{'已办' if x['status'] == 'done' else '不用做了'}（{x.get('closed', '')}）｜最后一笔：{clip(last.get('note'), 140)}")
    return out


def group_md(ctx, group, n):
    names = []
    projs = []
    for it in group:
        for p in it.get("people") or []:
            if p not in names:
                names.append(p)
        for j in it.get("projects") or []:
            if j not in projs:
                projs.append(j)
    out = [f"### 组 G{n}：" + ("、".join(names + [f"项目「{j}」" for j in projs]) or "零散的事"), "", "### 要研判的事项", ""]
    slots = {}                       # 本组的核对证据：key → {n, e, ids}（同一个会话、事件单只放一份）
    for it in group:
        for e in it.get("evidence") or []:
            slot = slots.setdefault(e["key"], {"n": len(slots) + 1, "e": e, "ids": [], "hows": []})
            slot["ids"].append(it["id"])
            if e.get("how") and e["how"] not in slot["hows"]:
                slot["hows"].append(e["how"])
    emap = {k: f"E{v['n']}" for k, v in slots.items()}
    out += [item_md(ctx, it, emap) + "\n" for it in group]
    if slots:
        out += ["### 核对证据（脚本去取的最新状态。取到什么写什么；「没取到」= 去取了但取不到，不等于没有这回事）", ""]
        for v in slots.values():
            e = v["e"]
            out += [f"[E{v['n']}] {e['label']}（涉及：{'、'.join(dict.fromkeys(v['ids']))}" + (f"；{'；'.join(v['hows'])}" if v["hows"] else "") + "）",
                    "  " + e["text"].replace("\n", "\n  "), ""]
    dec = decisions_for(ctx, names)
    if dec:
        out += ["今天成稿里相关的决定（背景，不研判）：", *dec, ""]
    cl = closed_for(ctx, names, group)
    if cl:
        out += ["最近三天关掉的相关事项（背景，不研判；本人已办、不用做了的）：", *cl, ""]
    if names or projs:
        out.append("### 相关上下文")
        out.append("")
        for p in names:
            out += [ctx.person_block(p), ""]
        for j in projs:
            out += [ctx.project_block(j), ""]
    return "\n".join(out)


def pack_groups(blocks, cap=PACK_CHARS):
    """blocks：[(组, 材料文字)]。按字数装包（从大到小，放进第一个装得下的包；组不拆）。返回 [[(组, 文字)]]，包内按组原来的先后。"""
    order = sorted(range(len(blocks)), key=lambda i: -len(blocks[i][1]))
    packs = []
    for i in order:
        size = len(blocks[i][1])
        for p in packs:
            if p["size"] + size <= cap:
                p["idx"].append(i)
                p["size"] += size
                break
        else:
            packs.append({"idx": [i], "size": size})
    return [[blocks[i] for i in sorted(p["idx"])] for p in sorted(packs, key=lambda p: min(p["idx"]))]


def split_big(group, ctx, n, cap=PACK_CHARS):
    """一组自己就超过一包：按事项拆成几份，每份带着这组的上下文（重复），日志里说明。返回 [(组份, 材料)]。"""
    txt = group_md(ctx, group, n)
    if len(txt) <= cap or len(group) <= 1:
        return [(group, txt)]
    half = (len(group) + 1) // 2
    return split_big(group[:half], ctx, n, cap) + split_big(group[half:], ctx, n, cap)


def probe_parts(it, day):
    """给取证用的文字：[(这段文字说的是哪天, 文字)]。候选待办取文字和出处；账本事项取文字和每天的记录（「电脑线 10:04」要知道是哪天的 10:04）。"""
    if it["kind_of"] == "ledger":
        x = it["ledger"]
        return [(str(x.get("since") or day)[:10], x.get("text", ""))] + [(str(h.get("day") or day)[:10], str(h.get("note") or "")) for h in (x.get("history") or [])[-HIST_N:]]
    return [(day, it["text"]), (day, it.get("src", ""))]


def prepare(day, mode, cutoff, comp, ledger, out_dir=None, say=log):
    """备材料、分组、装包。返回 {packs: [{n, text, items:[id], groups, chars}], skipped, stats, items}；out_dir 给了就把每包材料写成 <out_dir>/<n>.material.md。"""
    t0 = time.time()
    ctx = Ctx(day, cutoff, comp, ledger)
    items, skipped = collect_items(day, comp, ledger)
    for it in items:
        blob = " ".join([it["text"], it.get("who", ""), it.get("note", ""), it.get("src", ""), it.get("thread", "")]
                        + [str(h.get("note") or "") for h in (it.get("ledger") or {}).get("history", [])[-3:]])
        it["people"] = ctx.people.find(blob)
        it["projects"] = find_projects(ctx.projects, blob)
    probe_stats = None
    if ctx.prober is not None:
        tp = time.time()
        all_ev = []
        for it in items:
            it["evidence"] = ctx.prober.evidence_for(probe_parts(it, day))
            it["probe_keys"] = [e["key"] for e in it["evidence"] if e["ok"] and e["kind"] in ("ticket", "session")]
            all_ev += it["evidence"]
        probe_stats = dict(ctx.prober.summary(all_ev), items=sum(1 for it in items if it["evidence"]), seconds=round(time.time() - tp, 1))
        say(f"研判取证：{probe_stats['items']} 条事项取了证据（事件单 {probe_stats['tickets']}、会话 {probe_stats['sessions']}、本机配置 {probe_stats['config']}，没取到 {probe_stats['missing']}），{probe_stats['seconds']} 秒")
    groups = group_items(items)
    blocks = []
    for n, g in enumerate(groups, 1):
        blocks += split_big(g, ctx, n)
    packs_raw = pack_groups(blocks)
    packs = []
    for pn, p in enumerate(packs_raw, 1):
        head = (f"# 研判材料：包 {pn}/{len(packs_raw)}｜{day} {'中午' if mode == 'noon' else '凌晨'}整理（截止 {cutoff or '24:00'}）\n\n"
                f"本包要研判的事项：{'、'.join(it['id'] for g, _ in p for it in g)}（每一条都要给结果）。\n"
                f"（「本人」= {prconfig.owner_name()}，微信原文里的 is me / 「本人」就是他自己发的。）\n\n")
        if any(it.get("evidence") for g, _ in p for it in g):
            head += probe_rules() + "\n\n"                      # 这一包有核对证据：开头说明怎么用
        text = head + "\n\n---\n\n".join(t for _, t in p)
        packs.append({"n": pn, "text": text, "items": [it["id"] for g, _ in p for it in g], "groups": [[it["id"] for it in g] for g, _ in p], "chars": len(text)})
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            with open(os.path.join(out_dir, f"{pn}.material.md"), "w", encoding="utf-8") as f:
                f.write(text)
    stats = {"items": len(items), "skipped": len(skipped), "groups": len(groups), "packs": len(packs), "chars": [p["chars"] for p in packs],
             "persons": sorted(ctx._person), "projects": sorted(ctx._project), "seconds": round(time.time() - t0, 1)}
    if probe_stats is not None:
        stats["probe"] = probe_stats
    say(f"研判材料：{len(items)} 条要研判（不研判 {len(skipped)} 条），{len(groups)} 组，装成 {len(packs)} 包（{'、'.join(str(p['chars']) for p in packs)} 字），"
        f"备材料 {stats['seconds']} 秒；认出的人 {len(ctx._person)} 个、项目 {len(ctx._project)} 个")
    return {"packs": packs, "skipped": skipped, "stats": stats, "items": {it["id"]: it for it in items}}


# ---------------------------------------------------------------- 规整模型输出
def _s(x):
    return str(x if x is not None else "").strip()


def _pick(v, allowed, default=""):
    v = _s(v)
    if v in allowed:
        return v
    for a in allowed:
        if a in v:
            return a
    return default


def valid_date(s, day):
    s = _s(s)
    try:
        d = dt.date.fromisoformat(s)
    except ValueError:
        return ""
    return s if d > dt.date.fromisoformat(day) else ""


def agent_owner(raw_owner, stage, act):
    """AI 代办开着时一条事项归谁办：已了结这几个阶段 = 无；有规整后的 ai_action = AI；否则取模型写的，写成 AI/无但没有可办的具体动作，退回按阶段（等对方 = 对方，其余 = 本人）。"""
    if stage in CLOSED_STAGES:
        return "无"
    if act:
        return "AI"
    o = _pick(raw_owner, A.OWNERS, "")
    if o in ("", "AI", "无"):
        o = "对方" if stage == "等对方" else "本人"
    return o


def is_risky(blob):
    """涉及钱、对别人的承诺、账号安全，或项目和应用的发布上线、删除：AI 只准备、不动手，不对外发（本人 10-20 定）。"""
    return OWNER_RE.search(blob) is not None or A.RELEASE_RE.search(blob) is not None


def action_blob(ac):
    """ai_action 里所有文字拼起来（判断是不是涉及钱、承诺这些，发出去的话本身也算）。"""
    return " ".join(str(v) for v in ac.values()) if isinstance(ac, dict) else ""


def norm_item(raw, it, day, pack_text, agent=None):
    """一条研判 → 字段齐全、枚举合法的 dict。basis 的原话不在这一包材料里的去掉（计数）。it：prepare 里的事项（用来判断是候选还是账本）。
    agent：AI 代办开关（None = 读 features.agent_todo_on()）；开着多一个 owner，ai_action 按 agent_todo.norm_action 规整（硬规则在那里和这里）。"""
    agent = features.agent_todo_on() if agent is None else agent
    raw = raw if isinstance(raw, dict) else {}
    is_ledger = it["kind_of"] == "ledger"
    out = {"id": it["id"], "kind_of": it["kind_of"], "text": it["text"],
           "stage": _pick(raw.get("stage"), STAGES, "还剩"), "conclusion": _s(raw.get("conclusion")), "remaining": _s(raw.get("remaining")),
           "verdict": _pick(raw.get("verdict"), VERDICTS, ""), "confidence": _pick(raw.get("confidence"), CONFS, "中"), "same_as": _s(raw.get("same_as"))}
    adv = raw.get("advice") if isinstance(raw.get("advice"), dict) else {}
    do = _s(adv.get("do"))
    corpus = norm(pack_text)
    basis, dropped = [], 0
    for b in adv.get("basis") if isinstance(adv.get("basis"), list) else []:
        if not isinstance(b, dict):
            continue
        q = _s(b.get("quote"))
        if q and norm(q) and norm(q) in corpus:
            basis.append({"src": _s(b.get("src")), "quote": q})
        elif q:
            dropped += 1
    if out["stage"] in CLOSED_STAGES:
        do = ""                        # 已了结的没有建议（advice 只给还剩本人要做的事）
    ac = adv.get("ai_action") if isinstance(adv.get("ai_action"), dict) else None
    act = None
    drops = []              # norm_action 丢掉动作的原因（渠道不对……），留痕给 05a
    if agent and out["stage"] not in CLOSED_STAGES:
        # AI 代办：ai_action 是通用的几类，规整 + 硬规则。涉及钱、承诺、账号、发布上线、删除的（风险词在事项文字、建议、理由、要发出去的话里任何一处）不许发消息，只许起草、准备、查资料、提醒
        act = A.norm_action(ac, day, risky=is_risky(" ".join([it["text"], do, _s(adv.get("why")), action_blob(ac)])), notes=drops)
        if act and not do:
            do = A.describe(act)       # 模型只写了 ai_action 没写 do：用动作本身的一句话补上，网页和飞书才有话可说
    if do:
        advice = {"do": do, "why": _s(adv.get("why")), "basis": basis}
        owner = OWNER_RE.search(" ".join([it["text"], do, advice["why"]])) is not None
        if agent:
            owner = is_risky(" ".join([it["text"], do, advice["why"], action_blob(ac)]))
        if owner:
            advice["owner_decides"] = True
            if OWNER_SAY not in do + advice["why"] and "AI 不会代办" not in do + advice["why"]:
                advice["why"] = (advice["why"] + " " if advice["why"] else "") + f"这件事{OWNER_SAY}。"
        if agent:
            if act:
                advice["ai_action"] = act
        elif ac and not owner and _s(ac.get("kind")) == "微信跟进" and _s(ac.get("to")) and valid_date(ac.get("when"), day):
            advice["ai_action"] = {"kind": "微信跟进", "to": _s(ac.get("to")), "when": valid_date(ac.get("when"), day), "message": _s(ac.get("message")), "skip_if": _s(ac.get("skip_if"))}
        if not basis:
            advice["basis_unverified"] = True
            if out["confidence"] != "低":
                out["confidence"] = "低"
        out["advice"] = advice
        if drops:
            out["ai_action_dropped"] = "；".join(drops)       # 渠道不对被脚本丢掉的动作（agent_todo.channel_problem），留痕给 05a
        if not out["verdict"]:
            out["verdict"] = "先等"
    elif out["stage"] in CLOSED_STAGES:
        out["verdict"] = "不用你管"
    if dropped:
        out["basis_dropped"] = dropped
    if agent:
        out["owner"] = agent_owner(raw.get("owner"), out["stage"], act)
    if is_ledger:
        keep = _pick(raw.get("keep"), KEEPS, "")
        if not keep:
            keep = "关掉" if out["stage"] in CLOSED_STAGES else "继续挂"
        out["keep"] = keep
        out["keep_why"] = _s(raw.get("keep_why"))
        if keep == "到某天再提醒":
            ro = valid_date(raw.get("remind_on"), day)
            if ro:
                out["remind_on"] = ro
            else:
                out["keep"] = "继续挂"
                out["keep_why"] = (out["keep_why"] + "；" if out["keep_why"] else "") + "（研判没给出有效的提醒日，改成继续挂）"
        # 涉及钱、对别人的承诺、账号的，把握不到「高」不自动关（例：试跑时把「买某渠道的账号」以把握中关掉，
        # 而同一天的另一条记录其实就是给这个渠道的，关了就悄悄丢了）。留着让 edit 和本人看到研判的理由。
        if out["keep"] == "关掉" and out["confidence"] != "高" and (OWNER_RE.search(it["text"]) or _old_owner_press(it["text"])):
            out["keep"] = "继续挂"
            out["close_suggested"] = True
            out["keep_why"] = (out["keep_why"] + "；" if out["keep_why"] else "") + "（涉及钱、对别人的承诺或账号，把握不到高，不自动关，等本人看）"
    if it.get("evidence") and out["stage"] in CLOSED_STAGES and out["confidence"] != "高" \
            and not any(e.get("ok") and e.get("kind") in ("ticket", "config") for e in it["evidence"]):
        # 靠会话记录（读尾部再推断）判了结、该关，把握不到「高」只当线索：看错一次，就会把 AI 还在等本人回答的事悄悄关掉（研判 prompts/judge_probe.md 也这么告诉模型）。
        # 事件单的当前状态、本机配置这类现成的状态不在此列（取到了就是事实，按研判自己的把握走）。
        # 置信度记成低（attach 对「把握低」的不强制折叠、不强制关账本），账本去留改成继续挂，close_suggested 留痕，模型原来的把握留在 confidence_model
        out["confidence_model"] = out["confidence"]
        out["confidence"] = "低"
        out["close_suggested"] = True
        if is_ledger and out.get("keep") == "关掉":
            out["keep"] = "继续挂"
            out["keep_why"] = (out["keep_why"] + "；" if out["keep_why"] else "") + "（靠会话记录判的了结，把握不到高，只当线索，不自动关，等本人看）"
    if it.get("hidden"):
        # 平时不放到本人面前的事项（交给 AI 办的、提醒日没到的，close_review 开着才会进研判）：只要「办完了没有」，不给建议、不派 AI、不改提醒日
        out["hidden"] = True
        for k in ("advice", "ai_action_dropped", "owner"):
            out.pop(k, None)
        if out.get("keep") == "到某天再提醒":
            out["keep"] = "继续挂"
            out.pop("remind_on", None)
    return out


def norm_pack(raw, pack, items, day):
    """一包的模型输出 → {id: 研判}。漏掉的事项不补（记在 missing 里）。"""
    res, missing = {}, []
    lst = raw.get("items") if isinstance(raw, dict) and isinstance(raw.get("items"), list) else []
    byid = {_s(x.get("id")): x for x in lst if isinstance(x, dict)}
    for iid in pack["items"]:
        r = byid.get(iid)
        if r is None:
            missing.append(iid)
            continue
        res[iid] = dict(norm_item(r, items[iid], day, pack["text"]), pack=pack["n"])
        evs = items[iid].get("evidence")
        if evs:
            res[iid]["evidence"] = [{"label": e["label"], "ok": e["ok"]} for e in evs]          # 05a 里留痕：这条取了哪些证据、哪些没取到（不挂到 05b）
    return res, missing


# ---------------------------------------------------------------- 05a_研判.json
def merge(day, mode, cutoff, src_hash, prep, results, failed, usage, model):
    items = []
    for pk in prep["packs"]:
        for iid in pk["items"]:
            if iid in results:
                items.append(results[iid])
    return {"day": day, "mode": mode, "cutoff": cutoff, "src_hash": src_hash, "model": model, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "items": items, "skipped": prep["skipped"], "failed_packs": failed, "stats": prep["stats"], "usage": usage}


def render_md(doc):
    out = [f"# {doc['day']} 研判（{doc['mode']}）", f"> 生成 {doc['created']}；{len(doc['items'])} 条；不研判 {len(doc['skipped'])} 条；失败的包 {doc['failed_packs'] or '无'}。", ""]
    for r in doc["items"]:
        out.append(f"## [{r['id']}] {clip(r['text'], 60)}")
        out.append(f"- 阶段：**{r['stage']}**；判断：{r.get('verdict') or '—'}；把握：{r['confidence']}" + (f"；去留：**{r['keep']}**" + (f"（{r.get('remind_on')}）" if r.get("remind_on") else "") + f"，{r.get('keep_why', '')}" if r.get("keep") else "")
                   + (f"；谁来办：**{r['owner']}**" if r.get("owner") else ""))
        if r.get("evidence"):
            out.append("- 核对证据：" + "；".join(e["label"] + ("" if e["ok"] else "（没取到）") for e in r["evidence"]))
        if r["conclusion"]:
            out.append(f"- 结论：{r['conclusion']}")
        if r["remaining"]:
            out.append(f"- 还剩：{r['remaining']}")
        adv = r.get("advice")
        if adv:
            out.append(f"- 建议：{adv['do']}（理由：{adv['why']}）" + ("　〔你来定，AI 不会代办〕" if adv.get("owner_decides") else ""))
            if adv.get("ai_action"):
                out.append(f"  - AI 去办：{A.describe(adv['ai_action'])}" + ("（对外，本人点同意才发）" if A.is_out(adv["ai_action"].get("kind")) else ""))
            out += [f"  - 依据 {b['src']}：「{b['quote']}」" for b in adv.get("basis", [])]
        if r.get("same_as"):
            out.append(f"- 和 {r['same_as']} 是同一件事")
    if doc["skipped"]:
        out += ["", "## 没研判的"] + [f"- {s['id']}：{s['text']}（{s['reason']}）" for s in doc["skipped"]]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 给 edit 看的精简结果
def one_line(r):
    adv = r.get("advice") or {}
    core_txt = clip(r["conclusion"], 70) if r["stage"] in CLOSED_STAGES and r["conclusion"] else clip(adv.get("do") or r["remaining"], 70)
    bits = [f"{r['id']}", r["stage"], core_txt or "—"]
    if r.get("verdict"):
        bits.append(r["verdict"])
    if r.get("keep"):
        bits.append("去留：" + r["keep"] + (f"（{r['remind_on']}）" if r.get("remind_on") else ""))
    if r.get("owner") in ("AI", "对方"):          # 只有 AI 代办开着才有 owner；本人办的是默认，不写
        bits.append("办：" + r["owner"])
    if r.get("same_as"):
        bits.append("同 " + r["same_as"])
    if r["confidence"] == "低":
        bits.append("把握低")
    return "- " + "｜".join(bits)


SECTION_TITLE = ("## 研判结果（上一步 sonnet 读了人物页、项目页、近 7 天微信原文后，对每条待办和挂着的事给的结论；"
                 "C 开头是上面「成稿候选」todos 的序号，L 开头是挂着的事的编号；结论、建议、判断这些字段脚本会原样挂到条目上，你不用重写，只管放不放、账本怎么变）")


def section_for_edit(doc):
    if not doc or not doc.get("items"):
        return ""
    return "\n\n" + SECTION_TITLE + "\n" + "\n".join(one_line(r) for r in doc["items"])


def rules_for_edit():
    """edit 提示词里「研判结果怎么用」的规则（prompts/edit_judge.md）；只在有研判结果时才加。AI 代办开着再多一段谁来办（prompts/edit_judge_agent.md）。"""
    txt = read(os.path.join(HERE, "prompts", "edit_judge.md"))
    return txt + read(os.path.join(HERE, "prompts", "edit_judge_agent.md")) if features.agent_todo_on() else txt


def rules_for_judge():
    """研判提示词里「谁来办、AI 代办」的补充规则（prompts/judge_agent.md）；只在 AI 代办开着时加，关着返回空串（提示词和没有这个功能时逐字一样）。"""
    return prconfig.fill_owner(read(os.path.join(HERE, "prompts", "judge_agent.md"))) if features.agent_todo_on() else ""


def probe_rules():
    """核对证据怎么用（prompts/judge_probe.md）。不进提示词的 extra，而是放在「有核对证据的那一包」材料开头（prepare），
    没有证据的包、核对证据关着时都没有这一段：提示词、其他包的材料和没有这个功能时逐字一样。"""
    txt = prconfig.fill_owner(read(os.path.join(HERE, "prompts", "judge_probe.md"))).strip("\n")
    return txt.replace("{pc_raw}", PB.pc_raw())


# ---------------------------------------------------------------- 挂到 05b 上
def parse_overrides(raw):
    out = {}
    for o in raw.get("judge_overrides") if isinstance(raw, dict) and isinstance(raw.get("judge_overrides"), list) else []:
        if isinstance(o, dict) and _s(o.get("id")) and _s(o.get("why")):
            out[_s(o["id"])] = _s(o["why"])
    return out


def no_auto_close(r):
    """这条账本事项的研判明说了「不自动关，等本人看」（2026-10-21 加）：留着（继续挂），close_suggested=True，或 keep_why 里有 NO_AUTO_CLOSE_MARKS 的话。
    这样的条目，edit 不管有没有写推翻理由，都不能把它关成 done / dropped——钱、对别人的承诺、账号的事，关早了就悄悄丢了（10-20 L20261020-04：
    研判把握低、继续挂，edit 在 judge_overrides 里写了理由改成 done，attach 把推翻理由当通行证放行，账本里被关掉了）。"""
    if r.get("kind_of") != "ledger" or r.get("keep") not in ("继续挂", "", None):
        return False
    return bool(r.get("close_suggested")) or any(m in str(r.get("keep_why") or "") for m in NO_AUTO_CLOSE_MARKS)


def public(r):
    """挂到条目上的 judge 字段：去掉内部用的（kind_of、text、pack）。"""
    return {k: v for k, v in r.items() if k not in ("kind_of", "text", "pack", "evidence", "confidence_model") and v not in ("", None)}


SIGNAL_BASIS = 120          # 一条信号的依据最多留这么多字


def suppressed(r):
    """研判明说了「不自动关，等本人看」（close_suggested，或 keep_why 里有 NO_AUTO_CLOSE_MARKS 的话）；成稿候选（kind_of=todo）也认。"""
    return bool(r.get("close_suggested")) or any(m in str(r.get("keep_why") or "") for m in NO_AUTO_CLOSE_MARKS)


def signal_basis(r):
    """待确认关账写的依据：研判自己写的结论（conclusion）；没有就用去留理由（去掉「不自动关」那句机器话）。不重新编。"""
    t = _s(r.get("conclusion"))
    if not t:
        t = _s(r.get("keep_why"))
        for m in NO_AUTO_CLOSE_MARKS:
            t = t.replace("（" + m + "，等本人看）", "").replace("（" + m + "）", "")
        t = t.strip("；; ")
    return clip(t, SIGNAL_BASIS)


def close_signals(ed, doc):
    """close_review 开着：把研判里「判了结、被压住」「判没办完」「平时看不见的判了结」整理成 05b 顶层的 close_signals，publish 的 skel/close_review.py 据此记待确认关账、撤回、关账。关着返回空列表。
    （不看开关的纯函数版是 signals_from，只读审计 skel/close_audit.py 用它回看已有的研判。）"""
    from skel import features as F
    if not F.close_review_on():
        return []
    return signals_from(ed, doc)


def signals_from(ed, doc):
    """研判结果 doc（05a）→ 信号列表，不看开关、不碰任何东西。每条 {ledger_id, action propose | close | refute, source judge, basis, hidden?}：
      propose  判了结（已了结 / 本人已回复 / 该关）却被「不自动关」压成继续挂（涉及钱、承诺、账号，或靠会话记录判的了结把握不到高）
      close    平时不放到本人面前的事项（edit 没看过，不能走账本去留）判了结、把握不低、没被压住：publish 直接关
      refute   判了还没办完（还剩 / 等对方）：撤回这条已有的待确认关账
    成稿候选（C…）对得上账本编号（待办的 ledger_id）的，也按它的编号出信号。"""
    by = {r["id"]: r for r in doc.get("items") or []}
    cands = [(r, r["id"]) for r in by.values() if r["kind_of"] == "ledger"]
    for t in ed.get("todos") or []:
        r = by.get((t.get("judge") or {}).get("id") or "")
        if r and r["kind_of"] == "todo" and t.get("ledger_id"):
            cands.append((r, t["ledger_id"]))
    out, seen = [], set()
    for r, lid in cands:
        closed = r["stage"] in CLOSED_STAGES
        if closed and suppressed(r):
            act = "propose"
        elif closed and r.get("hidden") and r.get("keep") == "关掉" and r["confidence"] == "高":
            act = "close"
        elif closed and r.get("hidden") and r.get("keep") == "关掉" and r["confidence"] == "中":
            act = "propose"          # 平时没人看的事，只有把握高才当场关；把握中先进「我看已经办完了」
        elif not closed:
            act = "refute"
        else:
            continue
        if (lid, act) in seen:
            continue
        seen.add((lid, act))
        row = {"ledger_id": lid, "action": act, "source": "judge", "basis": signal_basis(r) if act != "refute" else ""}
        if r.get("hidden"):
            row["hidden"] = True
        out.append(row)
    return out


def agent_rows(ed, doc, tmap):
    """AI 代办开着时：研判里 owner=AI 的事项（有规整后的 ai_action）→ 05b 顶层的 agent 列表，publish 据此落账本、写飞书和知识库日页的「AI 替你办」，网页也画它。
    候选待办和账本里挂着的事说的是同一件事（同 X）时只留账本那条。没有 owner 字段（开关关着）= 空列表，05b 一字不变。"""
    items = [r for r in doc.get("items") or [] if r.get("owner") == "AI" and isinstance((r.get("advice") or {}).get("ai_action"), dict)]
    ids = {r["id"] for r in items}
    todo_of = {f"C{k}": ed["todos"][j] for k, j in tmap.items() if j < len(ed["todos"])}
    rows = []
    for r in items:
        if r["kind_of"] == "todo" and r.get("same_as") in ids:
            continue
        adv = r["advice"]
        t = todo_of.get(r["id"]) or {}
        lid = r["id"] if r["kind_of"] == "ledger" else (t.get("ledger_id") or (r.get("same_as") if str(r.get("same_as")).startswith("L") else ""))
        rows.append({"id": r["id"], "kind_of": r["kind_of"], "text": r["text"], "who": t.get("who", ""), "ledger_id": lid or "", "action": adv["ai_action"],
                     "owner_decides": bool(adv.get("owner_decides")), "stage": r["stage"], "do": adv["do"], "why": adv.get("why", ""),
                     "verdict": r.get("verdict", ""), "confidence": r["confidence"], "judge": public(r)})
    return rows


def attach(ed, doc, mapping, day, overrides=None):
    """edit 之后：按候选序号（mapping["todos"]：候选下标 → 05b todos 下标）和 ledger_id 把研判挂到 05b 的 todos 和 ledger 上（原地改）。
    - 研判里的账本去留落到 ledger 条目：关掉 → change=done、status=done；到某天再提醒 → remind_on，show=false；
    - 已了结 / 本人已回复 / 该关、而且 edit 还放出（show=true）、又没写推翻理由的待办：脚本改成 show=false、status=已办，折叠原因写研判结论（把握低的不动）；
    - 研判里找不到条目的记进返回的 notes。返回 notes：{attached, unmatched, forced, overridden, no_ledger_entry}。"""
    overrides = overrides or {}
    by = {r["id"]: r for r in doc.get("items") or []}
    notes = {"attached": 0, "unmatched": [], "forced": [], "overridden": [], "no_ledger_entry": [], "conflicts": []}
    blocked = []        # 研判写了「不自动关」、edit 却想关掉的账本事项：脚本拦下（只有拦了才有 notes["blocked"]，没拦的 05b 的 _meta.judge 和以前一样）
    tmap = {int(k): v for k, v in ((mapping or {}).get("todos") or {}).items()}
    used = set()
    for k, j in tmap.items():
        r = by.get(f"C{k}")
        if r is None or j >= len(ed["todos"]):
            continue
        ed["todos"][j]["judge"] = public(r)
        used.add(r["id"])
        notes["attached"] += 1
    led_by_id = {}
    for e in ed["ledger"]:
        if e.get("ledger_id"):
            led_by_id.setdefault(e["ledger_id"], e)
    for rid, r in by.items():
        if r["kind_of"] != "ledger":
            continue
        e = led_by_id.get(rid)
        if e is None:
            if r.get("hidden"):          # 平时不放到本人面前的：edit 没看过它、05b 里没有它的条目；研判的结果只走 close_signals，不挂到页面上
                used.add(rid)
                notes["attached"] += 1
            else:
                notes["no_ledger_entry"].append(rid)
            continue
        e["judge"] = public(r)
        used.add(rid)
        notes["attached"] += 1
        why = overrides.get(rid)
        if no_auto_close(r) and (e.get("change") == "done" or e.get("status") in ("done", "dropped")):
            # 研判说不自动关，edit 却标了 done / dropped（不管有没有推翻理由）：改成记进展，状态留空 = 账本里原来是什么就是什么；edit 写的话留着，另加一句为什么没关
            blocked.append({"id": rid, "edit_change": e.get("change"), "edit_status": e.get("status"), "edit_why": why or ""})
            e["change"], e["status"] = "progress", ""
            e["note"] = (e.get("note", "") + "；" if e.get("note") else "") + "（研判：涉及钱、对别人的承诺或账号，或把握不到高，不自动关；edit 想关掉，脚本改成只记进展，等本人看）"
        elif why:
            notes["overridden"].append({"id": rid, "why": why})
        elif r.get("keep") == "关掉" and r["confidence"] != "低":
            if e["change"] != "done" or e["status"] not in ("done", "dropped"):
                notes["forced"].append({"id": rid, "what": "账本去留=关掉：change 改 done"})
            e["change"], e["status"], e["show"] = "done", "done", False
        elif r.get("keep") == "到某天再提醒" and r.get("remind_on"):
            e["remind_on"], e["show"] = r["remind_on"], False
            if e["change"] == "done":
                notes["conflicts"].append({"id": rid, "what": "研判要提醒日，edit 却标了 done"})
    for r in doc.get("items") or []:
        if r["id"] not in used:
            notes["unmatched"].append(r["id"])
    if blocked:
        notes["blocked"] = blocked
    sig = close_signals(ed, doc)
    if sig:
        ed["close_signals"] = sig
        notes["close_signals"] = len(sig)
    rows = agent_rows(ed, doc, tmap)
    if rows:
        ed["agent"] = rows
        notes["agent"] = [x["id"] for x in rows]
    # 账本条目对应的待办（todo 带 ledger_id，或候选配上的账本条目）：账本已关掉的，待办也不放出
    for t in ed["todos"]:
        lid = t.get("ledger_id")
        r = by.get((t.get("judge") or {}).get("id") or "") or (by.get(lid) if lid else None)
        if not r or r["confidence"] == "低":
            continue
        if t.get("judge") is None and lid and lid in by:
            t["judge"] = public(by[lid])
        tid = (t.get("judge") or {}).get("id") or ""
        if r["stage"] in CLOSED_STAGES and t.get("show") and not overrides.get(tid) and not overrides.get(lid or ""):
            t["show"], t["status"] = False, "已办"
            t["fold_reason"] = clip(f"研判：{r['stage']}。{r['conclusion']}", 90)
            notes["forced"].append({"id": r["id"], "what": f"待办「{clip(t['text'], 24)}」已了结，改成不放出"})
        elif r["stage"] in CLOSED_STAGES and t.get("show") and (overrides.get(tid) or overrides.get(lid or "")):
            notes["overridden"].append({"id": r["id"], "why": overrides.get(tid) or overrides.get(lid or "")})
    return notes


def attach_issues(ed, notes):
    """给 edit 的 issues 用的警告：脚本改了 edit 的什么。"""
    out = []
    for f in notes["forced"]:
        out.append({"sev": "warn", "code": "judge_forced", "msg": f"研判 {f['id']}：{f['what']}（edit 没照研判做，也没写推翻理由）"})
    for b in notes.get("blocked") or []:
        out.append({"sev": "warn", "code": "judge_close_blocked", "msg": f"研判 {b['id']}：研判写了「不自动关」，edit 想关掉（{b.get('edit_why') or '没写理由'}），脚本改成只记进展、留着"})
    return out


# ---------------------------------------------------------------- 核对
def check(doc, packs_text, check_quote_fn):
    """研判的 basis 原话能在包材料里找到（check_quote_fn 是 understand.check_quote）；keep 的提醒日是日期。返回核对结果 dict。"""
    corpus = [(f"包{n}", norm(t), None) for n, t in packs_text.items()]
    rows, bad = [], []
    for r in doc.get("items") or []:
        for b in (r.get("advice") or {}).get("basis") or []:
            c = check_quote_fn(corpus, b.get("quote"))
            rows.append({"id": r["id"], "status": c["status"], "quote": b.get("quote")})
            if c["status"] not in ("exact",):
                bad.append({"id": r["id"], "status": c["status"], "quote": b.get("quote")})
    ledger_no_keep = [r["id"] for r in doc.get("items") or [] if r["kind_of"] == "ledger" and not r.get("keep")]
    return {"ok": not bad, "checked": len(rows), "bad": bad, "ledger_without_keep": ledger_no_keep, "items": len(doc.get("items") or [])}


def keep_landed(ed, doc):
    """研判的账本去留是不是真的落进了 05b 的 ledger（edit 之后、check 时再看一遍）。返回没落地的列表。"""
    by = {e.get("ledger_id"): e for e in ed["ledger"] if e.get("ledger_id")}
    miss = []
    for r in doc.get("items") or []:
        if r["kind_of"] != "ledger" or r["confidence"] == "低" or r.get("hidden"):          # hidden：平时不放到本人面前的事项（close_review 开着才进研判），结果只走 close_signals，不落 05b 的 ledger
            continue
        e = by.get(r["id"])
        if e is None:
            miss.append({"id": r["id"], "why": "05b 的 ledger 里没有这条"})
        elif r.get("keep") == "关掉" and e["status"] not in ("done", "dropped") and e["change"] != "done" and not (e.get("judge") or {}).get("overridden"):
            miss.append({"id": r["id"], "why": "研判要关掉，ledger 里不是 done"})
        elif r.get("keep") == "到某天再提醒" and e.get("remind_on") != r.get("remind_on"):
            miss.append({"id": r["id"], "why": "研判要到某天再提醒，ledger 里没有提醒日"})
    return miss
