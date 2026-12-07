"""ledger_gate：账本建条的源头（2026-10-20 加；计划《个人记录整理·记忆层改造计划》第 13 节；开关见 gate_on()，默认开，关了和没有这个功能时逐字一样）。

为什么：2026-10-20 的调查（.scratch/why-ask-1020/报告.md 2.2）抽查账本里「交给 AI」「AI 等本人」「由该会话找本人」类条目 14 条，9 条在被推给本人或挂着的时候，
事情已经办完、本人早答过，或者当初就建错了：本人对语音助手顺口说的、自言自语的被建成了「交给 AI」；一个 Stop 钩子 9 月 28 日就配好了还建了条；
几个会话在等本人的事被并成一条没有原话、没有会话名的「电脑上 AI 还在等本人拍板的几项」；带着「待确认」「是否本人所说」的猜测也被建成了条目（脚本补）。
这些条目建的时候没有出处，没有先查账本里有没有同一件事、是不是已经办了，也没有分「本人交代的」和「AI 自己说要做的」。

做什么（不调模型；只读；出错只记日志，不挡整次运行）：edit 之后、保存 05b 之前（understand.py 的 _edit），对**将要新建**的这类条目逐条定 action，写在 05b 条目的 gate 上：
  - 先用 ledger.plan_update 试算一遍，找出会「新加」的条目（edit 给的 ledger 条目，或放出 / 待确认的待办脚本补的条目），只管认得出是这三类的：
      handoff       交给 AI：本人口头交代要 AI 去做的事（录音、通话里）
      ai_wait       AI 等本人 / 由该会话找本人：电脑上 AI 会话停在向本人提问上
      ai_promise    AI 答应要做、结果未见：AI 自己说「我会去做」，本人没交代，是 AI 欠本人的，不是本人的待办
  - 每条按顺序过：
      1. 只建本人明确交代的（handoff）：出处写着自言自语 / 语音助手 / 外放 / 播报，或原话里看不出是对 AI 说的（没有 AI、会话、「你去…」「帮我…」这类对象），
         或只是打算、没定、出处自己写着没确认是不是本人说的 → skip（待办折叠，降成一行杂项提示）。
      2. 同一件事账本里已经有了 → merge（挂着的，或最近 14 天关掉的；不新建，在那条上记一笔）；这一轮里前面已经决定建的也算。
      3. 出处（origin）必须有：原话（逐字，规整后至少 6 个字）、时刻、哪条线；缺任何一样 → skip。edit 给了原文核对函数时，原话在原文里找不到 → skip；
         handoff 的原话其实是本人发给电脑上会话的（电脑线 human.jsonl 里前后十分钟有对应的话）→ skip（已经交出去了）。
      4. 已经办了 → done（建成已办，证据写进 history，不放到本人面前）：研判（judge）给了已了结 / 本人已回复 / 该关、把握不低；
         「钩子 / 语音提醒」这类本机配置已经存在（settings.json 里对应事件的钩子脚本在，且名字对得上）。
      5. ai_wait 没有研判核对过、又不涉及钱 / 对外承诺 / 账号凭证 → skip（那个会话自己会找本人，账本里不留会过时的副本）；
         ai_promise → promise（记成 AI 欠本人的事：who=AI（会话名）、status=waiting、不放到本人面前）。
      6. 都过了 → create，条目记 origin = {quote, at, where, session, by, quote_status, checks}。
  - skip 的待办（handoff 一律；ai_* 不涉及钱 / 承诺 / 账号时）折叠，fold_reason 写原因；done / promise 的待办也折叠；skip 掉的在 05b 的 misc 里留一行提示（≤4 行）。
  - 决定写在 05b 条目的 gate 上（action、why、into、origin），ledger.plan_update 照着建；整轮的统计和每条的决定放进 05b 的 _meta["ledger_gate"]。

重放 / 测试：vet() 的 check_quote（原话核对）、prober（核对证据，judge_probe.Prober）、settings_files 都能换成假的。

开关：环境变量 LEDGER_GATE=0/off 关；否则看 skel/features.json 的 ledger_gate（有这个键就听它的）；都没有 = 开。
"""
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
from skel import ledger as L  # noqa: E402
from skel import judge_probe as PB  # noqa: E402

FEATURES = os.path.join(HERE, "features.json")
KIND_NAMES = {"handoff": "交给 AI", "ai_wait": "AI 等本人", "ai_promise": "AI 答应要做", "voice_cmd": "语音指令"}
VOICE_CMD_RE = re.compile(r"VC-\d{4}-[0-9A-Za-z]{2,8}-[0-9a-f]{4}")
OPEN = L.OPEN
CLOSED_STAGES = ("已了结", "本人已回复", "该关")
QUOTE_MIN = 6                  # 原话规整（去标点空格）后至少这么多字才算原话
DUP_SIM = 0.6                  # 和账本里已有的条目文字这么像，就当同一件事（真实账本 67 条两两比，不同的事最高 0.52，同一件事 0.64）
DUP_CLOSED_DAYS = 14           # 最近这么多天内关掉的也算已有；更早关掉的要像到 DUP_OLD_SIM 才算
DUP_OLD_SIM = 0.75
DELIVER_WINDOW = 600           # handoff：原话前后这么多秒内，本人在电脑上对哪个会话说过相关的话，就算已经交出去了
MAX_HINTS = 4                  # 一轮最多往 misc 里留几行「没建」的提示

# ---------------------------------------------------------------- 认
HANDOFF_RE = re.compile(r"^\s*交给\s*AI|交给\s*AI\s*[：:]")          # 只认「交给 AI：…」这个标签（待办正文里别处出现的「让 AI…」「AI 猜」不算）
GUESS_RE = re.compile(r"[（(]AI 猜[：:][^）)]*[）)]")                    # 自查（selfcheck）在待办末尾补的「（AI 猜：…）」不参与认类
PROMISE_RE = re.compile(r"AI\s*(?:答应|承诺)|答应要做|AI\s*(?:说|称|表示)了?(?:会|要|将|接下来)|结果未见")
WAIT_RE = re.compile(r"AI\s*(?:还)?(?:在)?等本人|电脑\s*AI.{0,8}(?:等|拍板)|等本人(?:拍板|点头|确认|回答|选|定|批准)|由.{0,10}会话.{0,6}找本人|该会话|AI\s*等拍板|会话.{0,8}(?:在等|等本人)")
# handoff 不建的理由
SELF_TALK_RE = re.compile(r"自言自语|自己嘀咕|自己念叨|自说自话|语音助手|小爱|小度|Siri|对手机说|对着手机|外放|播报|旁白|直播间|解说|歌词|广播|电视里|视频里说")
NOT_TO_AI_RE = re.compile(r"不是(?:跟|对|和|给)你说|不是说给|没有对象|没人该接|对象不明|没有收件")
INTENT_ONLY_RE = re.compile(r"只是打算|是打算|打算，不是|不是已定|还没定|尚未决定|只是想|只是说说|随口说|只是倾向|考虑一下")
UNSURE_RE = re.compile(r"待确认|待本人确认|要本人确认|是否本人(?:所)?说|是不是本人|是否发出|疑似|项目指哪个|指哪个待确认")
ADDR_RE = re.compile(r"AI|ai|Claude|克劳德|Codex|会话|助手|让它|叫它|给它|你(?:去|来|帮|给|把|先|再|以后|记得|要|可以|直接|自己|查|看|做|写|改|整理|盯)|帮我|替我|麻烦你|拜托")
TIME_RE = PB.CLOCK_RE
WHERE_TOKENS = (("电脑线", "电脑线"), ("后台", "电脑线"), ("录音", "录音"), ("通话", "通话"), ("电话", "通话"), ("微信", "微信"), ("飞书", "飞书"), ("短信", "短信"),
                ("通知", "通知"), ("眼镜", "眼镜"), ("网页", "网页反馈"), ("本人补充", "本人补充"), ("反馈", "反馈"))
SESSION_BAD = re.compile(r"^(?:[SC]\d{1,3}|后台(?:清单)?|电脑线?|本人|AI|会话|未知|无)$")
LABEL_RE = re.compile(r"^\s*(?:交给\s*AI|AI\s*(?:还)?(?:在)?等本人(?:拍板)?|电脑\s*AI\s*等(?:本人)?(?:拍板)?|AI\s*答应)\s*[：:，,]?\s*")
REMIND_KIND_RE = re.compile(r"语音|播报|提示音|声音|提醒音|读出来|念出来|朗读")
REMIND_CMD_RE = re.compile(r"tts|voice|speak|say|sound|audio|afplay|语音|播报|notify|bell|chime|alert", re.I)
STAKE_RE = re.compile(r"付款|付钱|花钱|购买|下单|\d[\d,]*\s*元|转账|打钱|充值|预支|垫付|报价|价格|借钱|借款|还钱|收款|发票|报销|承诺|答应|签约|合同|预算|"
                      r"密码|密钥|口令|验证码|轮换|登录|授权|账号|账户|封号|小号|删除|删掉|发布|上线|生产环境")          # 涉及钱、对外承诺、账号凭证、删除、发布上线（不像 judge.OWNER_RE 那样把「API」「key」当关键词：Sub2API 是产品名）


def gate_on():
    """开关：环境变量 LEDGER_GATE=0/off 关；否则看 skel/features.json 的 ledger_gate（有这个键就听它的）；都没有 = 开。"""
    if str(os.environ.get("LEDGER_GATE", "")).strip().lower() in ("0", "off", "false", "no"):
        return False
    try:
        f = json.load(open(FEATURES, encoding="utf-8"))
    except (OSError, ValueError):
        f = {}
    v = f.get("ledger_gate") if isinstance(f, dict) else None
    return True if v is None else bool(v)


def norm(s):
    return L.norm(s)


def _s(x):
    return str(x if x is not None else "").strip()


def clip(s, n):
    s = re.sub(r"\s+", " ", _s(s))
    return s if len(s) <= n else s[:n].rstrip() + "…"


def strip_label(text):
    """去掉「交给 AI：」「AI 等本人拍板：」这类开头的标签再比文字，免得两条不同的事因为标签一样被认成同一件。"""
    return LABEL_RE.sub("", _s(text), count=1)


def high_stake(*texts):
    """涉及钱、对外承诺、账号凭证、封号、删除、发布上线的（STAKE_RE）：不因为缺出处就替本人藏起来。"""
    return bool(STAKE_RE.search(" ".join(_s(t) for t in texts)))


def classify(c):
    """候选 → voice_cmd / handoff / ai_wait / ai_promise / ""。c：build_cand 的结果。"""
    if c.get("kind") == "语音指令" or VOICE_CMD_RE.search(" ".join([_s(c.get("text")), _s(c.get("todo_text")), _s(c.get("src")), _s(c.get("note"))])):
        return "voice_cmd"
    texts = [GUESS_RE.sub("", c["text"]), GUESS_RE.sub("", c.get("todo_text", ""))]
    if any(HANDOFF_RE.search(t) for t in texts if t):
        return "handoff"
    # 等对方 + 对方是 AI（who 写 AI / Claude / Codex，或出处是电脑线：那条线上「对方」只可能是会话；提示词要求 AI 自己的承诺写 kind=等对方、who=会话名）
    if c.get("kind") == "等对方" and (re.match(r"\s*(?:AI|Claude|Codex|电脑)", _s(c.get("who"))) or re.search(r"电脑线", _s(c.get("src")))) or any(PROMISE_RE.search(t) for t in texts if t):
        return "ai_promise"
    blob = GUESS_RE.sub("", " ".join([c["text"], c.get("todo_text", ""), c.get("note", ""), c.get("fold", "")]))
    if WAIT_RE.search(blob) or (c.get("kind") == "等本人" and re.search(r"电脑线|AI|会话|后台", " ".join([c.get("src", ""), blob]))):
        return "ai_wait"
    return ""


def first_time(*texts):
    for t in texts:
        m = TIME_RE.search(_s(t))
        if m:
            return f"{int(m.group(1)):02d}:{m.group(2)}" + (f":{m.group(3)}" if m.group(3) else "")
    return ""


def parse_where(src, kind=""):
    best = None
    for tok, name in WHERE_TOKENS:
        i = _s(src).find(tok)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, name)
    if best:
        return best[1]
    return "电脑线" if kind in ("ai_wait", "ai_promise") and re.search(r"会话", _s(src)) else ""


def parse_session(src):
    """出处里写的会话名（《标题》、电脑线 标题 HH:MM）；写的是段号（S04、C5）或「后台」不算。"""
    src = _s(src)
    m = re.search(r"《([^》]{2,40})》", src)
    cands = [m.group(1)] if m else []
    cands += re.findall(r"电脑线\s*([^\d（(，,；;、:：《》]{2,30}?)\s*\d{1,2}:\d{2}", src)
    cands += re.findall(r"(?:^|[；;、，,]\s*)([^\d（(，,；;、:：《》/]{2,30}?)\s*\d{1,2}:\d{2}", src)
    for x in cands:
        x = x.strip(" /　")
        if x and not SESSION_BAD.match(x) and x not in ("电脑线",):
            return x
    return ""


class Lazy:
    """prober 可以是对象，也可以是 callable（第一次用才建，没用到 judge_probe 就不读会话名单）。"""

    def __init__(self, p):
        self._p, self._made = p, False

    def get(self):
        if not self._made:
            self._made = True
            try:
                self._p = self._p() if callable(self._p) else self._p
            except Exception:  # noqa: BLE001
                self._p = None
        return self._p


# ---------------------------------------------------------------- 本机配置：钩子是不是已经配好
def hook_done(blob, settings_files=None):
    """请求说的是「某事件发生时有个提醒 / 钩子」（任务结束时语音提醒这类），settings.json 里对应事件是不是已经有钩子、脚本在、名字对得上。
    返回 (把握, 证据文字)；说的不是钩子，或没找到：(None, "")。把握：高 = 事件对得上、脚本在、命令名对得上提醒的种类。"""
    blob = _s(blob)
    hooky = bool(PB.HOOK_RE.search(blob)) or (bool(PB.AGENT_REMIND_RE.search(blob)) and bool(PB.REMIND_VERB_RE.search(blob)))
    if not hooky:
        return None, ""
    events = [n for n, rx in PB.EVENT_WORDS if rx.search(blob)]
    if not events:
        return None, ""
    want_kind = bool(REMIND_KIND_RE.search(blob))
    for f in settings_files if settings_files is not None else PB.settings_files():
        d = PB._read_json(f, None)
        if not isinstance(d, dict) or not isinstance(d.get("hooks"), dict):
            continue
        for evname, groups in d["hooks"].items():
            if not any(evname == w or evname.startswith(w) for w in events):
                continue
            for g in groups if isinstance(groups, list) else []:
                for h in (g.get("hooks") or []) if isinstance(g, dict) else []:
                    cmd = _s(h.get("command"))
                    paths = re.findall(r"(" + PB.ABS_PATH + r"[^\s\"']+\.(?:py|sh|js|swift|ps1|bat|cmd)|~[\\/][^\s\"']+\.(?:py|sh|js|swift|ps1|bat|cmd))", cmd)
                    script = os.path.expanduser(paths[0]) if paths else ""
                    if not script or not os.path.exists(script):
                        continue
                    if want_kind and not REMIND_CMD_RE.search(cmd):
                        continue
                    return "高", f"{os.path.basename(f)} 的 {evname} 钩子已配置：{os.path.basename(script)}（脚本在，改于 {time.strftime('%m-%d %H:%M', time.localtime(os.stat(script).st_mtime))}）"
    return None, ""


# ---------------------------------------------------------------- 候选
def build_cand(src_kind, obj, todo):
    """将要新建的条目（edit 的 ledger 条目，或放出 / 待确认的待办）→ 把关要看的信息。todo：配对的待办（ledger 条目没有就 None）。"""
    t = todo or {}
    is_led = src_kind == "ledger"
    return {"src_kind": src_kind, "obj": obj, "todo": todo, "text": _s(obj.get("text")), "todo_text": _s(t.get("text")) if is_led else "",
            "who": _s(obj.get("who") or t.get("who")), "kind": _s(t.get("kind") or obj.get("kind")),
            "src": _s(t.get("src") or obj.get("src")), "quote": _s(t.get("quote") or obj.get("quote")),
            "note": _s(obj.get("note")) if is_led else "", "fold": _s(obj.get("fold_reason") or t.get("fold_reason")),
            "show": bool(obj.get("show") or t.get("show")), "judge": obj.get("judge") if isinstance(obj.get("judge"), dict) else (t.get("judge") if isinstance(t.get("judge"), dict) else None),
            "status": _s(t.get("status") or obj.get("status"))}


def epoch_of(day, at):
    try:
        return time.mktime(time.strptime(f"{day} {at if at.count(':') == 2 else at + ':00'}", "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def delivered_row(pr, day, at, blob):
    """handoff：本人在电脑上有没有对哪个会话说过和这件事相关的话（原话前后 DELIVER_WINDOW 秒，电脑线 human.jsonl）。返回那一行或 None。"""
    p = pr.get() if pr is not None else None
    base = epoch_of(day, at)
    if p is None or base is None:
        return None
    rows = PB._read_jsonl(os.path.join(PB.pc_raw(), day, "human.jsonl"))
    best = None
    for o in rows:
        try:
            ts = float(o.get("ts"))
        except (TypeError, ValueError):
            continue
        if abs(ts - base) > DELIVER_WINDOW or not o.get("text"):
            continue
        rel = p.relevance(blob, str(o["text"]))
        if rel >= PB.REL_TIME and (best is None or rel > best[0]):
            best = (rel, o)
    return best[1] if best else None


def resolve_session(pr, day, at, src, quote, text):
    """AI 在等本人 / AI 答应要做的条目：认出是电脑上哪个会话（出处里写的标题，或「电脑线 HH:MM」当时回复的会话）。认不出返回 ""。"""
    p = pr.get() if pr is not None else None
    guess = parse_session(src)
    if p is None:
        return guess
    try:
        found = p.find_sessions([(day, f"电脑线 {at} {src} {quote} {text}")])
    except Exception:  # noqa: BLE001
        found = []
    for rec, how in found:
        if not _s(how).startswith("按关键词"):
            return rec["title"]
    return guess


# ---------------------------------------------------------------- 查重
def find_existing(ledger, c, day, quote):
    """账本里同一件事：挂着的像到 DUP_SIM；最近 DUP_CLOSED_DAYS 天内关掉的像到 DUP_SIM；更早关掉的像到 DUP_OLD_SIM。原话和已有条目的出处原话几乎一样也算。返回 (条目, 相似度) 或 (None, 0)。"""
    text = strip_label(c["text"]) or c["text"]
    best, best_sc = None, 0.0
    for x in ledger.get("items") or []:
        sc = L.sim(text, strip_label(x.get("text", "")) or x.get("text", ""))
        xo = x.get("origin") if isinstance(x.get("origin"), dict) else {}
        if quote and xo.get("quote") and L.sim(quote, xo["quote"]) >= 0.8:
            sc = max(sc, 0.95)
        if x.get("status") in OPEN:
            ok = sc >= DUP_SIM
        else:
            recent = L.days_between(_s(x.get("closed") or x.get("since"))[:10], day) <= DUP_CLOSED_DAYS
            ok = sc >= (DUP_SIM if recent else DUP_OLD_SIM)
        if ok and sc > best_sc:
            best, best_sc = x, sc
    if best is None:         # 提醒日没到、页面上隐藏的挂着的条目放宽认（同一个提醒日 / 同一个所属事件加同一个人，0.5 起；见 ledger.find_hidden_dup）
        obj = c.get("obj") or {}
        hid = L.find_hidden_dup(ledger.get("items") or [], text, day, remind_on=_s(obj.get("remind_on")), who=c.get("who", ""), thread=_s(obj.get("thread")))
        if hid is not None:
            return hid, L.sim(text, strip_label(hid.get("text", "")) or hid.get("text", ""))
    return best, best_sc


# ---------------------------------------------------------------- 一条的决定
def _skip(kind, why, origin):
    return {"kind": kind, "action": "skip", "why": why, "origin": origin}


def decide(c, kind, ctx):
    """一条将要新建的条目 → gate 字典 {kind, action, why, into, origin}。ctx：{ledger, day, check_quote, pr, settings_files, batch}。"""
    day, ledger = ctx["day"], ctx["ledger"]
    quote = c["quote"]
    src = c["src"]
    at = first_time(src, c["note"], c["fold"])
    where = parse_where(src, kind) or ("录音" if kind == "voice_cmd" else "")
    by = "本人" if kind in ("handoff", "voice_cmd") else "AI"
    origin = {"quote": quote, "at": at, "where": where, "session": "", "by": by, "day": day, "quote_status": "unchecked", "checks": []}
    blob_all = " ".join([c["text"], c["todo_text"], src, quote, c["note"], c["fold"]])
    if kind == "voice_cmd":
        m_vc = VOICE_CMD_RE.search(blob_all)
        cmd_id = m_vc.group(0) if m_vc else ""
        if cmd_id:
            origin["cmd_id"] = cmd_id
            for ex_it in ledger.get("items") or []:
                if ex_it.get("voice_cmd_id") == cmd_id or (ex_it.get("action") or {}).get("cmd_id") == cmd_id:
                    return {"kind": kind, "action": "merge", "into": ex_it["id"], "origin": origin,
                            "why": f"语音指令 {cmd_id} 账本里已有 {ex_it['id']}，不重复建"}
    # 1. handoff：只建本人明确交代的
    if kind == "handoff":
        m = SELF_TALK_RE.search(" ".join([src, c["note"], c["fold"], c["text"], c["todo_text"]])) or NOT_TO_AI_RE.search(blob_all)
        if m:
            return _skip(kind, f"不是本人对 AI 交代的（{m.group(0)}）", origin)
        m = INTENT_ONLY_RE.search(" ".join([c["text"], c["todo_text"], c["note"]]))
        if m:
            return _skip(kind, f"只是打算、没定（{m.group(0)}）", origin)
        m = UNSURE_RE.search(" ".join([c["text"], c["todo_text"], c["note"], c["status"]]))
        if m:
            return _skip(kind, f"出处自己写着没确认是不是本人交代的（{m.group(0)}）", origin)
    # 2. 查重：账本里已经有同一件事
    candidate = c.get("obj") or {}
    previous = candidate.get("matter_link_id") if re.fullmatch(r"ML[0-9a-f]{16}", candidate.get("matter_key") or "") else None
    exclude = candidate.get("matter_exclude_id")
    # 已确认的新一轮不能被前一轮吞掉。其他旧条目仍查重，授权和原文关口照旧。
    lookup = (dict(ledger, items=[row for row in ledger.get("items") or []
                                 if row.get("id") != exclude
                                 and (row.get("id") != previous or row.get("status") not in ("done", "dropped"))])
              if previous or exclude else ledger)
    ex, sc = find_existing(lookup, c, day, quote)
    if ex is not None:
        state = "挂着" if ex.get("status") in OPEN else f"{ex.get('closed') or ex.get('since')} 已{'办' if ex.get('status') == 'done' else '不用做了'}"
        return {"kind": kind, "action": "merge", "into": ex["id"], "origin": origin,
                "why": f"账本里已有同一件事 {ex['id']}（{state}；文字相似 {sc:.2f}），并进去不新建"}
    for b in ctx["batch"]:
        if b["kind"] == kind and L.sim(strip_label(c["text"]), strip_label(b["text"])) >= DUP_SIM:
            return _skip(kind, f"这一轮里已经有同一件事（{clip(b['text'], 24)}）", origin)
    # 3. 出处：原话、时刻、哪条线
    miss = [n for n, v in (("原话", len(norm(quote)) >= QUOTE_MIN), ("时刻", bool(at)), ("出处（哪条线）", bool(where))) if not v]
    if miss:
        return _skip(kind, "缺" + "、".join(miss) + "，不建", origin)
    cq = ctx.get("check_quote")
    if cq is not None:
        try:
            r = cq(quote) or {}
        except Exception:  # noqa: BLE001
            r = {}
        st = r.get("status") or "unchecked"
        origin["quote_status"] = st
        if st in ("missing", "no_quote"):
            return _skip(kind, "原话在原文里找不到，不建", origin)
        if st == "partial":
            origin["checks"].append("原话只找到大半")
    if kind == "voice_cmd":
        risky = high_stake(c["text"], c["todo_text"], quote, c["note"])
        return {"kind": kind, "action": "create", "origin": origin, "owner_decides": risky, "why": ""}
    if kind == "handoff":
        if not ADDR_RE.search(quote + " " + src):
            return _skip(kind, "原话里看不出是对 AI 说的（没有对象），不建", origin)
        row = delivered_row(ctx.get("pr"), day, at, quote + " " + c["text"])
        if row is not None:
            t = time.strftime("%H:%M", time.localtime(float(row["ts"])))
            return _skip(kind, f"电脑线里 {t} 本人已经对会话说过相关的话（已经交出去了），不建", origin)
    else:
        origin["session"] = resolve_session(ctx.get("pr"), day, at, src, quote, c["text"])
        if not origin["session"]:
            origin["checks"].append("没认出是电脑上哪个会话")
    # 4. 已经办了
    j = c["judge"]
    if j and j.get("stage") in CLOSED_STAGES and j.get("confidence") in ("高", "中"):
        return {"kind": kind, "action": "done", "origin": origin, "why": clip(f"研判：{j['stage']}。{_s(j.get('conclusion'))}", 140)}
    if kind == "handoff":
        conf, ev = hook_done(blob_all, ctx.get("settings_files"))
        if conf == "高":
            return {"kind": kind, "action": "done", "origin": origin, "why": "本机已经办好：" + ev}
    # 5. 按类处理
    if kind == "ai_promise":
        return {"kind": kind, "action": "promise", "origin": origin, "why": "AI 自己答应要做的事，是 AI 欠本人的，不是本人的待办"}
    if kind == "ai_wait":
        judged_open = bool(j) and j.get("stage") in ("还剩", "等对方") and j.get("confidence") in ("高", "中")
        stake = high_stake(c["text"], c["todo_text"], quote, c["note"])
        if not judged_open and not stake and not c["show"]:          # edit 折叠着的（该会话自己会找本人）又没人核对过：不留副本，副本会过时
            return _skip(kind, "没经研判核对、又不涉及钱 / 对外承诺 / 账号、edit 也折叠了，该会话自己会找本人，账本里不留副本", origin)
        if not judged_open:
            origin["checks"].append("没经研判核对（" + ("涉及钱 / 承诺 / 账号" if stake else "edit 放出了") + "，照建）")
    return {"kind": kind, "action": "create", "origin": origin, "why": ""}


# ---------------------------------------------------------------- 整轮
def _fold(obj, reason, status=None):
    obj["show"] = False
    obj["fold_reason"] = reason
    if status and "status" in obj:
        obj["status"] = status


def vet(edit, ledger, day, mode, check_quote=None, prober=None, settings_files=None, say=None):
    """对 edit（norm_edit 的结果，原地改）里将要新建的「交给 AI」「AI 等本人」「AI 答应要做」类条目逐条把关。返回统计 {on, candidates, counts, decisions, hints}。
    不改账本；决定写在条目的 gate 上，plan_update 照着建。"""
    say = say or (lambda m: None)
    for lst in (edit.get("ledger") or [], edit.get("todos") or []):
        for x in lst:
            x.pop("gate", None)
    _, changes = L.plan_update(ledger, edit, day, mode)
    pr = Lazy(prober) if prober is not None else None
    ctx = {"ledger": ledger, "day": day, "check_quote": check_quote, "pr": pr, "settings_files": settings_files, "batch": []}
    rep = {"on": True, "candidates": 0, "counts": {}, "decisions": [], "hints": 0}
    misc = edit.setdefault("misc", [])
    for ch in changes:
        if ch.get("op") != "add" or ch.get("src_kind") not in ("ledger", "todo"):
            continue
        lst = edit["ledger"] if ch["src_kind"] == "ledger" else edit["todos"]
        if ch["src_idx"] >= len(lst):
            continue
        obj = lst[ch["src_idx"]]
        ti = ch.get("todo_idx")
        todo = obj if ch["src_kind"] == "todo" else (edit["todos"][ti] if ti is not None and ti < len(edit["todos"]) else None)
        c = build_cand(ch["src_kind"], obj, todo)
        kind = classify(c)
        if not kind:
            continue
        rep["candidates"] += 1
        try:
            g = decide(c, kind, ctx)
        except Exception as ex:  # noqa: BLE001  把关出错：这一条照旧（不加 gate），记下来
            say(f"  建条把关：这一条出错，照旧处理：{type(ex).__name__}: {ex}"[:200])
            rep["decisions"].append({"kind": kind, "text": clip(c["text"], 50), "action": "error", "why": f"{type(ex).__name__}: {ex}"[:100]})
            rep["counts"]["error"] = rep["counts"].get("error", 0) + 1
            continue
        obj["gate"] = g
        if g["action"] in ("create", "done", "promise"):
            ctx["batch"].append({"kind": kind, "text": c["text"]})
        stake = high_stake(c["text"], c["todo_text"], c["quote"], c["note"])          # 出处（src）里的会话标题不算（会话叫「发布」不等于这件事涉及发布）
        hide = kind == "handoff" or not stake            # 缺出处也不替本人藏起来的：涉及钱 / 对外承诺 / 账号凭证的 AI 等本人（藏了他才真不知道）
        shown_todo = todo if todo is not None and todo.get("show") else None
        label = KIND_NAMES[kind]
        led_obj = obj if ch["src_kind"] == "ledger" else None
        if g["action"] == "skip":
            if hide:
                if shown_todo is not None:
                    _fold(shown_todo, f"未建账本条目：{g['why']}")
                if led_obj is not None:
                    led_obj["show"] = False
                if rep["hints"] < MAX_HINTS and not g["why"].startswith("这一轮里"):
                    rep["hints"] += 1
                    misc.append(f"疑似「{label}」的事没建账本条目（{g['why']}）：{c['todo_text'] or c['text']}")
        elif g["action"] == "merge":
            ex = next((x for x in ledger.get("items") or [] if x.get("id") == g.get("into")), None)
            if ex is not None and ex.get("status") not in OPEN and shown_todo is not None:          # 同一件事账本里已经办了、不用做了：别又放到本人面前
                _fold(shown_todo, f"账本 {ex['id']} 已{'办' if ex.get('status') == 'done' else '不用做了'}（{ex.get('closed') or ex.get('since')}）：" + g["why"], "已办")
        elif g["action"] == "done":
            if shown_todo is not None:
                _fold(shown_todo, g["why"], "已办")
            if led_obj is not None:
                led_obj["show"] = False
        elif g["action"] == "promise":          # AI 欠本人的事：待办改成「等对方」（who=AI 会话），不是本人要做的
            for o in {id(x): x for x in (todo, led_obj) if x is not None}.values():
                o["who"] = ("AI（" + g["origin"]["session"] + "）") if g["origin"].get("session") else "AI"
            if todo is not None:
                todo["kind"] = "等对方"
            if led_obj is not None:
                led_obj["show"] = False
        rep["counts"][g["action"]] = rep["counts"].get(g["action"], 0) + 1
        rep["decisions"].append({"kind": kind, "text": clip(c["text"], 50), "action": g["action"], "why": g["why"], "into": g.get("into", ""),
                                 "quote_status": g["origin"].get("quote_status", ""), "at": g["origin"].get("at", ""), "session": g["origin"].get("session", "")})
    say(f"建条把关：这类条目 {rep['candidates']} 条要新建，" + ("、".join(f"{k} {v}" for k, v in sorted(rep["counts"].items())) or "无") + f"；杂项提示 {rep['hints']} 行")
    return rep
