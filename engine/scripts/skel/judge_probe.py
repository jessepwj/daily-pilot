"""judge_probe：研判前的「核对证据」（2026-10-20 加；开关见 probe_on()，默认开，关了就和没有这个功能时逐字一样）。

为什么：2026-10-20 的调查（.scratch/why-ask-1020/报告.md）查 88 条推给本人的问题，发现一大类是「答案在别的会话里」——
账本里写着「交给 AI」「AI 等本人」「由值班会话找本人」，可那件事早就被别的会话办完了、本人早就在那个会话里答了、事件单早就关了、
钩子早就装好了，研判只看账本和微信原文，看不到这些，就把办完的事又挂给本人（游客下载那条本人 10-19 08:07 已点 B 并上线关单，
语音提醒 9 月 28 日就在响）。「由该会话找本人」的条目更是被整条跳过，根本没人核对。

做什么（这个模块不调模型，只读，取不到不抛）：研判备材料时，对每条事项的文字（含账本每天的记录），认出它提到的
  - 事件单号（20261018-002 这样）→ 取事件单的状态、「当前状态与下一步」，没关单再取「待本人决定」里的方案；
  - 会话：① 文字里直接写了会话标题；② 「xxx会话」「电脑线 xxx 08:47」里的名字（模糊对上标题，要对得上且唯一）；
          ③ 「电脑线 10:04」这类时刻，在电脑线原料的 AI 回复里找当时是哪个会话在回复。
          取那个会话最近 3 轮 AI 的回复、之后本人在里面说的话、有没有停在向本人提问上（Claude 读 ~/.claude/projects，Codex 读 ~/.codex/sessions）；
  - 本机配置：提到钩子、定时任务、launchd、语音提醒这类的，列 ~/.claude/settings.json 的钩子（脚本在不在、最近一次 Stop 钩子实际执行的记录）、
          launchctl list 里的任务、~/.claude/scheduled-tasks；
作为「核对证据」放进研判材料（judge.py 的 group_md），研判按 prompts/judge_probe.md 的规矩用它。
取不到写「没取到：原因」，不影响整轮；任何一类取证出错都只记日志。
通用：会话名、事件单号全从条目文字里认，会话名单来自电脑线 sessions.json、Claude 桌面版登记、Codex 会话索引，代码里没有任何具体会话名。

重放用：环境变量 JUDGE_PROBE_ASOF="2026-10-20 13:06" 把会话记录截到这个时刻（重跑过去某一轮时，让证据和当时能看到的一样）；不设 = 现在。
"""
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from tl import core  # noqa: E402

HOME = os.path.expanduser("~")
CLAUDE_PROJECTS = os.path.join(HOME, ".claude", "projects")
CLAUDE_APP_SESSIONS = os.path.join(HOME, "Library", "Application Support", "Claude-3p", "claude-code-sessions")
CODEX_HOME = os.path.join(HOME, ".codex")
SCHEDULED_DIR = os.path.join(HOME, ".claude", "scheduled-tasks")
FEATURES = os.path.join(HERE, "features.json")


def settings_files():
    return [os.path.join(HOME, ".claude", "settings.json"), os.path.join(core.VAULT, ".claude", "settings.json"),
            os.path.join(core.VAULT, ".claude", "settings.local.json")]


def pc_raw():
    """电脑线原料根（<盘>/个人记录/电脑/原料）。"""
    return os.path.join(core.DISK, "个人记录", "电脑", "原料")


# ---------------------------------------------------------------- 限额
PC_DAYS = 4                    # 会话名单、按时刻找会话看近几天的电脑线原料
TAIL_BYTES = 3_000_000         # 会话记录只读尾部这么多字节
TAIL_REPLIES = 3               # 取最后几轮 AI 回复
REPLY_CHARS = 440              # 每轮回复最多这么多字（长的留头尾：结论和提问多在最后）
HUMAN_CHARS = 220
HUMAN_MAX = 4                  # 回复之间本人说的话最多这么多条
SESSION_CHARS = 2200           # 一个会话的证据总字数上限
TICKET_STATUS_CHARS = 1000
TICKET_OPTIONS_CHARS = 1400
CONFIG_CHARS = 1600
MAX_SESSIONS = 3               # 一条事项最多取几个会话
MAX_TICKETS = 2
TIME_WINDOW = 180              # 「电脑线 10:04」前后几秒内的 AI 回复算那个会话的
TIME_MAX = 6                   # 一条事项最多看几个时刻
FUZZY_MIN = 0.75               # 「xxx会话」里的名字和标题的二字组重合度
FUZZY_GAP = 0.15               # 第一名要比第二名高这么多
MIN_CJK_TITLE = 5              # 标题直接出现在文字里算数，要么紧挨着「电脑线」或后面跟着「会话」，要么标题里至少有这么多汉字（「chatmath」这种产品名撞上标题不算）
REL_TIME = 5                   # 按时刻找到的 AI 回复，和事项文字的相似度至少这么高才算同一件事（同一分钟常有好几个会话在回复，低了会认错）
REL_KEYWORD = 9                # 按关键词在近几天 AI 回复里找，相似度至少这么高（2 × 共有的英文词数字 + 共有的汉字二字组数；调参见 .scratch/step5-judge/说明.md）
COMMON_DF = 0.06               # 二字组出现在这么多比例以上的回复里，算常用词，不计分
COMMON_MIN_DOCS = 30           # 回复少于这么多条时数不出常用词（不过滤）
KEYWORD_MAX = 2

# ---------------------------------------------------------------- 认
TICKET_RE = re.compile(r"(?<![\dA-Za-z-])(20\d{6}-\d{3})(?!\d)")
NAME_RE = re.compile(r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff·\- ]{0,22}?)会话")
QUOTE_RE = re.compile(r"[「『“\"]([^」』”\"\n]{2,24})[」』”\"]")
ASCII_TOK_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}|\d{3,}")
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
CLAUSE_END = "，,；;。\n"
CLOCK_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)")
HOOK_RE = re.compile(r"钩子|hook|语音提醒|语音播报|提示音|播报|任务结束|完成时|结束时|settings\.json|statusline|状态栏", re.I)
LAUNCHD_RE = re.compile(r"launchd|launchctl|plist|定时任务|定时跑|开机自启|自启|常驻|守护|com\.[A-Za-z0-9._\-]+", re.I)
SCHED_RE = re.compile(r"定时任务|心跳|cron|定时", re.I)
HANDOFF_RE = re.compile(r"交给\s*AI|AI\s*等本人|AI\s*在等本人|电脑\s*AI|电脑上.{0,6}AI|由.{0,8}会话|该会话|会话.{0,8}(?:在等|等本人|找本人)|等本人(?:拍板|点头|确认|回答|选)|回答电脑")
EVENT_WORDS = (("Stop", re.compile(r"任务结束|结束时|完成时|做完时|回复结束|Stop")), ("Notification", re.compile(r"提问|权限|等待|批准|通知")),
               ("SessionStart", re.compile(r"开始时|启动时|新会话")), ("UserPromptSubmit", re.compile(r"提交|发送时")), ("PreToolUse", re.compile(r"调用工具|工具前")),
               ("PostToolUse", re.compile(r"工具后")))
AGENT_REMIND_RE = re.compile(r"(?:Claude Code|Codex|Claude|电脑\s*AI)", re.I)
REMIND_VERB_RE = re.compile(r"提醒|通知|语音|播报|提示")
GENERIC_X = {"该", "别的", "其他", "这个", "那个", "电脑", "电脑线", "电脑上", "AI", "ai", "对话", "本人", "每个", "另一个", "同一个", "新", "旧", "后台", "这边", "那边", "当前",
             "原", "老", "上一个", "下一个", "前一个", "哪个", "各个", "某个", "对应", "相关", "子", "主", "该会", "一个", "每"}
SECRET_KV_RE = re.compile(r"(?i)((?:password|passwd|pwd|secret|token|api[_-]?key|密码|口令|密钥)\s*[:=：为是]\s*[\"'「]?)([^\s\"'」,，;；]{4,})")
URL_CRED_RE = re.compile(r"(://[^/\s:@]+:)([^@\s/]{3,})(@)")


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def probe_on():
    """开关：环境变量 JUDGE_PROBE=0/off 关；否则看 skel/features.json 的 judge_probe（有这个键就听它的）；都没有 = 开。"""
    if str(os.environ.get("JUDGE_PROBE", "")).strip().lower() in ("0", "off", "false", "no"):
        return False
    try:
        f = json.load(open(FEATURES, encoding="utf-8"))
    except (OSError, ValueError):
        f = {}
    v = f.get("judge_probe") if isinstance(f, dict) else None
    return True if v is None else bool(v)


def scrub(s, n=None):
    """进材料的外部文字：先照 judge.clip 隐去密钥、遮长数字，再隐去「密码：xxx」「://用户:密码@」这类（会话里偶尔会把密码打印出来）。n 给了就截断。"""
    from skel import judge as J
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    s = URL_CRED_RE.sub(r"\1〔已隐去〕\3", SECRET_KV_RE.sub(lambda m: m.group(1) + "〔已隐去〕", s))
    s = J.scrub(s)
    return s if n is None or len(s) <= n else s[:n].rstrip() + "…"


def head_tail(s, n):
    """超长的回复留头和尾（结论、提问多在最后）。"""
    s = scrub(s)
    if len(s) <= n:
        return s
    h = n * 2 // 5
    return s[:h].rstrip() + "……" + s[-(n - h):].lstrip()


def fmt_ts(ts):
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def parse_asof(v):
    """'2026-10-20 13:06' / ISO / epoch → epoch 秒；空或读不懂 = None（不截）。"""
    v = str(v or "").strip()
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        pass
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return time.mktime(time.strptime(v, f))
        except ValueError:
            pass
    return None


def iso_epoch(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _sh(cmd, timeout=6):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout


def _tail_lines(path, nbytes=TAIL_BYTES):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        start = max(0, size - nbytes)
        f.seek(start)
        data = f.read()
    lines = data.split(b"\n")
    if start > 0 and lines:
        lines = lines[1:]            # 第一行多半被截断了
    return [ln for ln in lines if ln.strip()]


ABS_PATH = r"(?:[A-Za-z]:[\\/]|/)"            # 命令里的绝对路径开头：POSIX 的 / 或 Windows 的盘符（C:\ 或 C:/）


def cmd_name(cmd):
    """钩子命令 → 脚本文件名（命令里带路径取路径的文件名，否则原样截短）。"""
    c = str(cmd or "").strip()
    paths = re.findall(r"(" + ABS_PATH + r"[^\s\"']+)", c)
    return os.path.basename(paths[0].replace("\\", "/")) if paths else scrub(c, 40) or "（空）"


def bigrams(s):
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


# ---------------------------------------------------------------- 证据对象
def ev(key, label, kind, ok, text):
    return {"key": key, "label": label, "kind": kind, "ok": ok, "text": text}


# ---------------------------------------------------------------- 会话记录的尾部
def _claude_text(content):
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def claude_events(path, asof=None):
    """Claude 会话记录尾部 → (turns, humans, pending, last_ts)。
    turns：[(ts, 这一轮最后一条 AI 文字)]（一轮 = 从一次触发（本人、别的会话、任务通知）到下一次触发）；humans：[(ts, 本人亲自发的话)]；
    pending：停在 AskUserQuestion / ExitPlanMode 上没回答的 [(ts, 摘要)]。asof：只看这个时刻之前的。"""
    turns, humans, pend = [], [], {}
    cur = None                           # (ts, text)
    last_ts = None

    def flush():
        nonlocal cur
        if cur and cur[1].strip():
            turns.append(cur)
        cur = None
    for raw in _tail_lines(path):
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        t = o.get("type")
        ts = iso_epoch(o.get("timestamp"))
        if ts is None or (asof is not None and ts > asof):
            continue
        if o.get("isSidechain"):
            continue
        if t == "assistant":
            last_ts = ts
            msg = o.get("message") or {}
            txt = _claude_text(msg.get("content")).strip()
            if txt:
                cur = (ts, txt)
            for b in msg.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("AskUserQuestion", "ExitPlanMode"):
                    inp = b.get("input") or {}
                    if b["name"] == "AskUserQuestion":
                        qs = inp.get("questions") or []
                        summ = "；".join(f"{q.get('question', '')}（选项：{'/'.join(str(x.get('label', '')) for x in (q.get('options') or [])[:4] if isinstance(x, dict))}）" for q in qs if isinstance(q, dict))
                    else:
                        summ = "提交了计划等本人批准：" + str(inp.get("plan") or "")
                    pend[b.get("id")] = (ts, summ)
        elif t == "user":
            msg = o.get("message") or {}
            content = msg.get("content")
            if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        pend.pop(b.get("tool_use_id"), None)
                continue
            last_ts = ts
            flush()
            kind = (o.get("origin") or {}).get("kind") if isinstance(o.get("origin"), dict) else None
            txt = _claude_text(content).strip()
            if kind == "human" and txt and not txt.startswith("<"):
                humans.append((ts, txt))
        elif t == "attachment":
            att = o.get("attachment") or {}
            if att.get("type") == "queued_command" and str(att.get("prompt") or "").strip():
                humans.append((ts, str(att["prompt"]).strip()))
    flush()
    return turns, humans, sorted(pend.values()), last_ts


def codex_events(path, asof=None):
    """Codex 会话记录（rollout-*.jsonl）尾部 → 同 claude_events。pending 恒为空。"""
    turns, humans = [], []
    cur = None
    last_ts = None
    boiler = ("<INSTRUCTIONS>", "<environment_context>", "<recommended_plugins>", "<user_instructions>", "# AGENTS.md")
    for raw in _tail_lines(path):
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        ts = iso_epoch(o.get("timestamp"))
        if ts is None or (asof is not None and ts > asof):
            continue
        pl = o.get("payload") if isinstance(o.get("payload"), dict) else {}
        if o.get("type") == "response_item" and pl.get("type") == "message" and pl.get("role") in ("user", "assistant"):
            txt = " ".join((c.get("text") or "") for c in (pl.get("content") or []) if isinstance(c, dict)).strip()
            if not txt or txt.startswith(boiler):
                continue
            last_ts = ts
            if pl["role"] == "assistant":
                cur = (ts, txt)
            else:
                if cur and cur[1].strip():
                    turns.append(cur)
                cur = None
                if not txt.startswith("【来自"):
                    humans.append((ts, txt))
                else:
                    humans.append((ts, "（别的会话转来）" + txt))
    if cur and cur[1].strip():
        turns.append(cur)
    return turns, humans, [], last_ts


def render_tail(title, tool, mtime, turns, humans, pend, last_ts, asof=None):
    """会话尾部 → 一段证据文字（旧→新）。截到 asof 时「记录最后更新」也不超过 asof（方式 B 每次 resume 重建提示词，会话记录一直在长，不截的话请求指纹每次都变、答过的又被重问）。"""
    if asof and mtime:
        mtime = min(mtime, asof)
    lines = [f"会话「{title}」（{tool}；记录最后更新 {fmt_ts(mtime)}" + (f"，已截到 {fmt_ts(asof)} 之前" if asof else "") + "）最近的来往（AI = 该会话里的助手，本人 = 本人亲自发给它的话）："]
    last = turns[-TAIL_REPLIES:]
    if not last:
        lines.append("  （记录尾部没找到 AI 的文字回复）")
    t0 = last[0][0] if last else 0
    rows = [(ts, "AI", head_tail(txt, REPLY_CHARS)) for ts, txt in last]
    hs = [(ts, "本人", head_tail(txt, HUMAN_CHARS)) for ts, txt in humans if ts >= t0 - 600][-HUMAN_MAX:]
    rows += hs
    rows.sort(key=lambda r: r[0])
    for ts, who, txt in rows:
        lines.append(f"  {fmt_ts(ts)} {who}：{txt}")
    if pend:
        lines.append(f"  【停在向本人提问上、本人还没答】{fmt_ts(pend[-1][0])} {scrub(pend[-1][1], 300)}")
    elif turns:
        after = [h for h in humans if h[0] > turns[-1][0]]
        lines.append("  （最后一轮 AI 回复之后" + ("本人又说了话，见上" if after else "没有新的动静") + "）")
    text = "\n".join(lines)
    return text if len(text) <= SESSION_CHARS else text[:SESSION_CHARS].rstrip() + "…"


def tokens(s):
    """(英文词和数字串的集合, 汉字二字组的集合)，英文小写；找相似用。"""
    s = str(s or "")
    asc = {w.lower() for w in ASCII_TOK_RE.findall(s) if not re.fullmatch(r"20\d{6}", w)}          # 8 位日期（事件单号的前半）不算词
    bg = set()
    for run in CJK_RE.findall(s):
        for i in range(len(run) - 1):
            bg.add(run[i:i + 2])
    return asc, bg


def clock_refs(text):
    """文字里「电脑线」前后同一个分句里的时刻（11:39–12:27、21:14）→ [(时, 分, 秒或空)]。"""
    text = str(text or "")
    out = []
    for m in re.finditer("电脑线", text):
        seg_end = min([i for i in (text.find(c, m.end()) for c in CLAUSE_END) if i >= 0] or [len(text)])
        seg_start = max(text.rfind(c, 0, m.start()) for c in CLAUSE_END) + 1
        for seg in (text[m.end():seg_end][:80], text[seg_start:m.start()][-40:]):
            out += CLOCK_RE.findall(seg)
    return out


# ---------------------------------------------------------------- 取证者
class Prober:
    """一次研判里共用（缓存：同一个会话、同一张事件单只取一次）。"""

    def __init__(self, day, asof=None, say=log):
        self.day = day
        self.asof = parse_asof(os.environ.get("JUDGE_PROBE_ASOF")) if asof is None else asof
        self.say = say
        self._sessions = None
        self._pc = None
        self._common = None
        self._cache = {}
        self.stats = {"tickets": 0, "sessions": 0, "config": 0, "missing": 0}

    # ---- 会话名单
    def sessions(self):
        """已知会话：[{tool, title, base, sids:set}]，同一工具同一标题并成一个。来源：电脑线 sessions.json（近几天）、Claude 桌面版登记、Codex 会话索引。"""
        if self._sessions is not None:
            return self._sessions
        recs = {}

        def add(tool, sid, title):
            base = re.split(r"[⏰｜]", str(title or ""))[0].strip()
            if not base or base == "None" or not sid:
                return
            r = recs.setdefault((tool, base), {"tool": tool, "title": base, "base": base, "sids": set()})
            r["sids"].add(sid)
        d0 = dt.date.fromisoformat(self.day)
        for k in range(PC_DAYS):
            d = (d0 - dt.timedelta(days=k)).isoformat()
            data = _read_json(os.path.join(pc_raw(), d, "sessions.json"), {})
            for s in (data.values() if isinstance(data, dict) else data or []):
                if isinstance(s, dict):
                    add(s.get("tool") or "claude", s.get("session_id"), s.get("title") or s.get("title_in_transcript"))
        for f in glob.glob(os.path.join(CLAUDE_APP_SESSIONS, "*", "*", "local_*.json")):
            d = _read_json(f, {})
            if not isinstance(d, dict):
                continue
            for cid in [d.get("cliSessionId")] + list(d.get("priorCliSessionIds") or []):
                add("claude", cid, d.get("title"))
        for o in _read_jsonl(os.path.join(CODEX_HOME, "session_index.jsonl")):
            add("codex", o.get("id"), o.get("thread_name"))
        self._sessions = list(recs.values())
        return self._sessions

    def sid_map(self):
        """session_id → 名单里的记录（按时刻找会话用）。"""
        return {sid: r for r in self.sessions() for sid in r["sids"]}

    # ---- 从文字里认会话
    def find_sessions(self, texts):
        """texts：[(day, 文字)]。返回 [(会话记录, 怎么认出来的)]，去重、最多 MAX_SESSIONS 个。
        先按名字认（标题、「xxx会话」，认准了就是），再按「电脑线 10:04」这类时刻找当时回复的会话，最后按关键词在近几天 AI 回复里找；
        后两种只是线索，要和事项文字相似度够高才留（relevance），证据里会写明是怎么对上的。"""
        blob = "\n".join(t for _, t in texts)
        nblob = norm(blob)
        recs = self.sessions()
        found, seen = [], set()

        def take(r, how):
            k = (r["tool"], r["base"])
            if k not in seen:
                seen.add(k)
                found.append((r, how))
        # ① 标题直接出现在文字里：紧挨着「电脑线」、后面跟「会话」、加了引号，或者标题够具体（汉字够多）
        cand = []
        for r in recs:
            nb = norm(r["base"])
            if len(nb) < 2 or nb not in nblob:
                continue
            ncjk = len(CJK_RE.findall(nb) and "".join(CJK_RE.findall(r["base"])))
            near = bool(re.search(r"电脑线\s*" + re.escape(r["base"]) + r"|" + re.escape(r["base"]) + r"\s*会话|[「『“\"]" + re.escape(r["base"]) + r"[」』”\"]", blob))
            if near or (ncjk >= MIN_CJK_TITLE and len(nb) >= 4):
                cand.append(r)
        cand = [r for r in cand if not any(r is not o and norm(r["base"]) != norm(o["base"]) and norm(r["base"]) in norm(o["base"]) for o in cand)]
        for r in cand:
            take(r, "文字里写了会话标题")
        # ② 「xxx会话」里的名字
        for m in NAME_RE.finditer(blob):
            x = m.group(1)
            r = self.match_name(x)
            if r is not None:
                take(r, f"按「{scrub(x.strip(), 20)}会话」对上")
        if len(found) < MAX_SESSIONS:
            # ③ 「电脑线 10:04」这类时刻
            for r, tm in self.by_time(texts):
                take(r, f"按电脑线 {tm} 当时回复的会话对上（回复内容和这条事相似）")
        if not found and not TICKET_RE.search(blob):
            # ④ 关键词：只有前面都没认出、也没有事件单时才找
            main = texts[0][1] if texts else ""
            since = min((d for d, _ in texts), default=self.day)
            for r, sc in self.by_keyword(main, since):
                take(r, f"按关键词在近几天电脑线 AI 回复里找到（相似度 {sc}，不一定是同一件事）")
        return found[:MAX_SESSIONS]

    def match_name(self, x):
        """「xxx会话」里的 xxx（可能连前面的『电脑线 』一起抓进来）→ 唯一对上的会话记录或 None。从长到短试后缀。"""
        x = x.strip()
        recs = self.sessions()
        for i in range(len(x)):
            suf = x[i:].strip()
            nsuf = norm(suf)
            if len(nsuf) < 2 or suf in GENERIC_X or nsuf in {norm(g) for g in GENERIC_X}:
                continue
            exact = [r for r in recs if norm(r["base"]) == nsuf]
            if len(exact) == 1:
                return exact[0]
            if len(nsuf) >= 2:
                sub = [r for r in recs if nsuf in norm(r["base"])]
                # 同一个标题可能有 Claude、Codex 两条：只算一个标题
                if len({norm(r["base"]) for r in sub}) == 1 and len(sub) == 1:
                    return sub[0]
            if len(nsuf) >= 3:
                bg = bigrams(suf)
                if not bg:
                    continue
                sc = sorted(((len(bg & bigrams(r["base"])) / len(bg), r) for r in recs), key=lambda p: -p[0])
                if sc and sc[0][0] >= FUZZY_MIN and (len(sc) == 1 or sc[0][0] - sc[1][0] >= FUZZY_GAP):
                    return sc[0][1]
        return None

    # ---- 电脑线原料里的 AI 回复和本人的话（按时刻、关键词找会话用）
    def pc_docs(self):
        """近 PC_DAYS 天电脑线原料里的回复（replies、bg-replies）和本人的话（human）：[{ts, to_ts, sid, text}]，截到 asof。"""
        if self._pc is not None:
            return self._pc
        rows = []
        d0 = dt.date.fromisoformat(self.day)
        for k in range(PC_DAYS):
            d = (d0 - dt.timedelta(days=k)).isoformat()
            for fn in ("replies.jsonl", "bg-replies.jsonl", "human.jsonl"):
                for o in _read_jsonl(os.path.join(pc_raw(), d, fn)):
                    if isinstance(o, dict) and o.get("ts") and o.get("session_id") and o.get("text"):
                        if self.asof is not None and float(o["ts"]) > self.asof:
                            continue
                        rows.append({"ts": float(o["ts"]), "to_ts": float(o.get("to_ts") or 0), "sid": o["session_id"], "text": str(o["text"])})
        self._pc = rows
        return rows

    def common_bigrams(self):
        """近几天回复里到处都是的二字组（「已经」「需要」…）：自己从这批回复里数出来，出现在 COMMON_DF 以上比例的回复里就算，不写死词表。"""
        if self._common is None:
            docs = self.pc_docs()
            df = {}
            for d in docs:
                for t in tokens(d["text"])[1]:
                    df[t] = df.get(t, 0) + 1
            n = max(len(docs), 1)
            self._common = {t for t, c in df.items() if c / n >= COMMON_DF} if len(docs) >= COMMON_MIN_DOCS else set()      # 样本太少数不出常用词
        return self._common

    def relevance(self, a, b):
        """两段文字的相似度：2 × 共有的英文词/数字串 + 共有的汉字二字组（去掉常用的）。"""
        ta, ba = tokens(a)
        tb, bb = tokens(b)
        com = self.common_bigrams()
        return 2 * len(ta & tb) + len((ba & bb) - com)

    def by_time(self, texts):
        """「电脑线 10:04、10:09」（时刻在「电脑线」前后都认）→ 那天这些时刻前后 TIME_WINDOW 秒内有动静的会话，取回复内容和事项文字最像的（至少 REL_TIME）。返回 [(会话记录, 'HH:MM')]。"""
        out = []
        sm = None
        n = 0
        main = " ".join(t for _, t in texts)
        for day, text in texts:
            for h, mi, s in clock_refs(text):
                n += 1
                if n > TIME_MAX:
                    return out
                try:
                    base = dt.datetime.strptime(f"{day} {int(h):02d}:{mi}:{s or '00'}", "%Y-%m-%d %H:%M:%S").timestamp()
                except ValueError:
                    continue
                if sm is None:
                    sm = self.sid_map()
                best = None
                for d in self.pc_docs():
                    r = sm.get(d["sid"])
                    if r is None or not (abs(d["ts"] - base) <= TIME_WINDOW or abs(d["to_ts"] - base) <= TIME_WINDOW):
                        continue
                    rel = self.relevance(main, d["text"])
                    if rel >= REL_TIME and (best is None or rel > best[0]):
                        best = (rel, r)
                if best:
                    out.append((best[1], f"{int(h):02d}:{mi}"))
        return out

    def by_keyword(self, text, since_day):
        """事项文字和近几天（since_day 起）AI 回复、本人的话的相似度排名，每个会话取最高的一条，达到 REL_KEYWORD 的最多 KEYWORD_MAX 个。返回 [(会话记录, 相似度)]。"""
        sm = self.sid_map()
        since = time.mktime(time.strptime(since_day[:10], "%Y-%m-%d")) if re.match(r"\d{4}-\d\d-\d\d", str(since_day)[:10]) else 0
        best = {}
        for d in self.pc_docs():
            r = sm.get(d["sid"])
            if r is None or d["ts"] < since:
                continue
            rel = self.relevance(text, d["text"])
            k = (r["tool"], r["base"])
            if rel >= REL_KEYWORD and (k not in best or rel > best[k][0]):
                best[k] = (rel, r)
        return [(r, rel) for rel, r in sorted(best.values(), key=lambda p: -p[0])[:KEYWORD_MAX]]

    # ---- 会话尾部
    def transcript(self, rec):
        """这个会话名下最新的一份记录文件（同一个会话清空、压缩后会换新文件）。返回 (路径, mtime) 或 None。"""
        best = None
        for sid in rec["sids"]:
            if rec["tool"] == "codex":
                cands = glob.glob(os.path.join(CODEX_HOME, "sessions", "**", f"rollout-*-{sid}.jsonl"), recursive=True) \
                    + glob.glob(os.path.join(CODEX_HOME, "sessions", "**", f"rollout-*-{sid}_*.jsonl"), recursive=True)
            else:
                cands = glob.glob(os.path.join(CLAUDE_PROJECTS, "*", f"{sid}.jsonl"))
            for p in cands:
                try:
                    m = os.stat(p).st_mtime
                except OSError:
                    continue
                if best is None or m > best[1]:
                    best = (p, m)
        return best

    def session_evidence(self, rec, how):
        key = f"session:{rec['tool']}:{rec['base']}"
        if key in self._cache:
            return self._cache[key]
        label = f"会话「{rec['title']}」"
        tool = "Claude" if rec["tool"] == "claude" else "Codex"
        try:
            tr = self.transcript(rec)
            if tr is None:
                e = ev(key, label, "session", False, f"没取到：找不到会话「{rec['title']}」的记录文件（{tool}）。")
            else:
                path, mtime = tr
                turns, humans, pend, last_ts = (codex_events if rec["tool"] == "codex" else claude_events)(path, self.asof)
                e = ev(key, label, "session", True, render_tail(rec["title"], tool, mtime, turns, humans, pend, last_ts, self.asof))
        except Exception as ex:  # noqa: BLE001
            e = ev(key, label, "session", False, f"没取到：读会话「{rec['title']}」的记录出错（{type(ex).__name__}）。")
        self._cache[key] = e
        return e

    # ---- 事件单
    def ticket_file(self, tid):
        for pat in (os.path.join(core.VAULT, "wiki", "**", f"{tid}-*.md"), os.path.join(core.VAULT, "wiki", "**", f"{tid}.md")):
            hits = sorted(glob.glob(pat, recursive=True))
            if hits:
                return hits[0]
        return None

    def ticket_evidence(self, tid):
        key = f"ticket:{tid}"
        label = f"事件单 {tid}"
        if key in self._cache:
            return self._cache[key]
        try:
            p = self.ticket_file(tid)
            if not p:
                e = ev(key, label, "ticket", False, f"没取到：知识库里找不到事件单 {tid} 的页面。")
            else:
                e = ev(key, label, "ticket", True, self.ticket_text(tid, p))
        except Exception as ex:  # noqa: BLE001
            e = ev(key, label, "ticket", False, f"没取到：读事件单 {tid} 出错（{type(ex).__name__}）。")
        self._cache[key] = e
        return e

    @staticmethod
    def section(body, head_re):
        m = re.search(rf"^##\s*(?:{head_re})[^\n]*\n", body, re.M)
        if not m:
            return ""
        rest = body[m.end():]
        n = re.search(r"^##\s", rest, re.M)
        return (rest[:n.start()] if n else rest).strip()

    def ticket_text(self, tid, path):
        raw = open(path, encoding="utf-8", errors="ignore").read()
        fm = {}
        m = re.match(r"---\n(.*?)\n---\n", raw, re.S)
        body = raw
        if m:
            body = raw[m.end():]
            for ln in m.group(1).splitlines():
                k, _, v = ln.partition(":")
                if v.strip() and not ln.startswith((" ", "-")):
                    fm[k.strip()] = v.strip().strip('"')
        status = fm.get("status", "")
        closed = status.lower() in ("resolved", "closed", "done", "已关单", "已解决", "wontfix")
        cur = self.section(body, r"当前状态") or self.section(body, r"摘要")
        opts = self.section(body, r"待本人决定|待决定|方案")
        out = [f"事件单 {tid}《{scrub(fm.get('title', ''), 60)}》：状态 {status or '未知'}（{'已关单' if closed else '没关单'}；更新 {fm.get('updated', '未知')}；{fm.get('severity', '')} {fm.get('class', '')}）".replace("  ）", "）"),
               "当前状态与下一步：" + scrub(cur, TICKET_STATUS_CHARS) if cur else "（页面里没有「当前状态」一节）"]
        if opts and not closed:
            out.append("待本人决定 / 方案（原文，各方案的内容要写进待办正文）：" + scrub(opts, TICKET_OPTIONS_CHARS))
        elif opts and closed:
            decided = [ln.strip() for ln in opts.splitlines() if "已决定" in ln]
            if decided:
                out.append("待本人决定一节：" + scrub(decided[0], 200))
        return "\n".join(out)

    # ---- 本机配置
    def hooks_text(self, blob=""):
        events = {}
        existing = []
        for f in settings_files():
            d = _read_json(f, None)
            if not isinstance(d, dict) or not isinstance(d.get("hooks"), dict):
                continue
            for evname, groups in d["hooks"].items():
                for g in groups if isinstance(groups, list) else []:
                    for h in (g.get("hooks") or []) if isinstance(g, dict) else []:
                        cmd = str(h.get("command") or "")
                        if cmd:
                            events.setdefault(evname, []).append((cmd, os.path.basename(f)))
            existing.append(f)
        if not events:
            return "Claude Code 钩子：settings.json 里没有 hooks（或读不到）。"
        lines = ["Claude Code 钩子（" + "、".join(p.replace(HOME, "~") for p in existing) + "）："]
        want = [n for n, rx in EVENT_WORDS if rx.search(blob)]           # 文字里说到哪类事件就只列那几类（Stop 连带 SubagentStop、StopFailure）；说不到就全列
        shown = [n for n in events if not want or any(n == w or n.startswith(w) for w in want)] or list(events)
        for evname in shown:
            cmds = events[evname]
            parts = []
            for cmd, _ in cmds:
                paths = re.findall(r"(" + ABS_PATH + r"[^\s\"']+\.(?:py|sh|js|swift|ps1|bat|cmd)|" + ABS_PATH + r"[^\s\"']*cc-status)", cmd)
                p = paths[0] if paths else ""
                if p:
                    try:
                        parts.append(f"{os.path.basename(p)}（脚本{'在' if os.path.exists(p) else '不存在'}" + (f"，改于 {fmt_ts(os.stat(p).st_mtime)}）" if os.path.exists(p) else "）"))
                    except OSError:
                        parts.append(f"{os.path.basename(p)}（读不到）")
                else:
                    parts.append(scrub(cmd, 60))
            lines.append(f"  {evname}：" + "；".join(dict.fromkeys(parts)))
        last = self.last_stop_hook() if "Stop" in shown else ""
        if last:
            lines.append(last)
        cx = self.codex_hooks()
        if cx:
            lines.append(cx)
        return "\n".join(lines)

    def codex_hooks(self):
        try:
            lines = [ln.strip() for ln in open(os.path.join(CODEX_HOME, "config.toml"), encoding="utf-8", errors="ignore") if re.match(r"\s*(notify\s*=|\[+hooks)", ln)]
        except OSError:
            return ""
        return ("Codex 配置（~/.codex/config.toml）：" + "；".join(scrub(x, 100) for x in lines[:4])) if lines else ""

    def last_stop_hook(self):
        """会话记录里最近一次 Stop 钩子实际执行的记录（stop_hook_summary）：证明钩子不只是配了，而且真在跑。"""
        files = []
        for p in glob.glob(os.path.join(CLAUDE_PROJECTS, "*", "*.jsonl")):
            try:
                files.append((os.stat(p).st_mtime, p))
            except OSError:
                pass
        best = None
        for _, p in sorted(files, reverse=True)[:8]:
            try:
                for raw in _tail_lines(p, 900_000):
                    if b"stop_hook_summary" not in raw:
                        continue
                    try:
                        o = json.loads(raw)
                    except ValueError:
                        continue
                    ts = iso_epoch(o.get("timestamp"))
                    if o.get("subtype") == "stop_hook_summary" and ts and (self.asof is None or ts <= self.asof) and (best is None or ts > best[0]):
                        best = (ts, o)
            except OSError:
                continue
        if not best:
            return "最近的会话记录里没找到 Stop 钩子的执行记录。"
        ts, o = best
        cmds = "；".join(cmd_name(h.get("command")) + (f"（{h['durationMs'] / 1000:.1f} 秒）" if isinstance(h.get("durationMs"), (int, float)) else "")
                         for h in o.get("hookInfos") or [] if isinstance(h, dict))
        errs = o.get("hookErrors") or []
        return f"最近一次 Stop 钩子实际执行：{fmt_ts(ts)}（会话记录里的 stop_hook_summary）：{cmds or '（无命令信息）'}；出错：{scrub(json.dumps(errs, ensure_ascii=False), 120) if errs else '无'}。"

    def launchd_text(self, blob):
        try:
            out = _sh(["launchctl", "list"])
        except Exception as ex:  # noqa: BLE001
            return f"launchctl list 没取到（{type(ex).__name__}）。"
        rows = []
        for ln in out.splitlines()[1:]:
            parts = ln.split("\t")
            if len(parts) >= 3:
                rows.append((parts[2].strip(), parts[0].strip(), parts[1].strip()))
        pre = (prconfig.get("launchd.label_prefix", "") or "app.dailypilot.full").strip(".")           # Daily Pilot 自己装的定时任务的标签前缀
        named = set(re.findall(r"(?:com|app)\.[A-Za-z0-9._\-]+", blob))
        toks = {t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9\-]{3,}", blob)} - {"claude", "code", "codex", "launchd", "launchctl", "plist", "cron", "hook", "hooks"}
        mine = [r for r in rows if r[0].startswith(pre + ".") or r[0] in named]
        pick = [r for r in mine if r[0] in named or any(t in r[0].lower() for t in toks)]
        lines = [f"launchctl list（本机 {pre}.* 共 {len([r for r in rows if r[0].startswith(pre + '.')])} 个）："]
        for lab in sorted(named):
            hit = [r for r in rows if r[0] == lab]
            lines.append(f"  {lab}：" + (f"已加载（PID {hit[0][1]}，上次退出码 {hit[0][2]}）" if hit else "没有这个任务"))
        for lab, pid, st in pick:
            if lab not in named:
                lines.append(f"  {lab}：已加载（PID {pid}，上次退出码 {st}）")
        if not pick and not named:
            lines.append("  没有名字和这条文字里的关键词对得上的任务；全部：" + "、".join(r[0].replace(pre + ".", "") for r in mine[:30]))
        return "\n".join(lines[:16])

    def scheduled_text(self):
        try:
            names = sorted(n for n in os.listdir(SCHEDULED_DIR) if os.path.isdir(os.path.join(SCHEDULED_DIR, n)))
        except OSError:
            return ""
        return ("~/.claude/scheduled-tasks 里的定时任务：" + "、".join(names[:20])) if names else ""

    def config_evidence(self, blob):
        want_hook = bool(HOOK_RE.search(blob)) or (bool(AGENT_REMIND_RE.search(blob)) and bool(REMIND_VERB_RE.search(blob)))
        want_launchd = bool(LAUNCHD_RE.search(blob))
        want_sched = bool(SCHED_RE.search(blob))
        if not (want_hook or want_launchd or want_sched):
            return None
        events = [n for n, rx in EVENT_WORDS if rx.search(blob)] if want_hook else []
        labels = sorted(set(re.findall(r'com\.[A-Za-z0-9._-]+', blob)))        # 正则里有反斜杠，Python 3.10/3.11 不让写进 f-string 的花括号里
        key = f"config:{int(want_hook)}{int(want_launchd)}{int(want_sched)}:{events}:{labels}"
        if key in self._cache:
            return self._cache[key]
        parts = []
        try:
            if want_hook:
                parts.append(self.hooks_text(blob))
            if want_launchd:
                parts.append(self.launchd_text(blob))
            if want_sched:
                parts.append(self.scheduled_text())
            text = "\n".join(p for p in parts if p)
            e = ev(key, "本机配置", "config", True, text if len(text) <= CONFIG_CHARS else text[:CONFIG_CHARS].rstrip() + "…")
        except Exception as ex:  # noqa: BLE001
            e = ev(key, "本机配置", "config", False, f"没取到：读本机配置出错（{type(ex).__name__}）。")
        self._cache[key] = e
        return e

    # ---- 一条事项
    def evidence_for(self, texts):
        """texts：[(day, 文字)]（事项自己的文字、出处、账本每天的记录；day 是文字所属的那天，按时刻找会话用）。返回证据列表（共享对象，按 key 去重由调用方做）。出错只记日志。"""
        out = []
        try:
            blob = "\n".join(t for _, t in texts)
            for tid in list(dict.fromkeys(TICKET_RE.findall(blob)))[:MAX_TICKETS]:
                out.append(self.ticket_evidence(tid))
            for rec, how in self.find_sessions(texts):
                out.append(dict(self.session_evidence(rec, how), how=how))          # 复制一份：怎么认出来的(how)每条事项各写各的，取到的正文共用缓存
            cfg = self.config_evidence(blob)
            if cfg:
                out.append(cfg)
            if not out and HANDOFF_RE.search(blob):
                out.append(ev("unresolved:" + norm(blob)[:40], "会话", "unresolved", False,
                              "没取到：这条说的是别的 AI 会话在等本人或要交给 AI 的事，但文字里没有能认出是哪个会话的标题，也对不上电脑线的时刻，所以没去取那边的状态。"))
        except Exception as ex:  # noqa: BLE001
            self.say(f"  研判取证：这一条出错，按没有证据走：{type(ex).__name__}: {ex}"[:200])
        return out

    def summary(self, evs):
        """统计去重后的证据个数。"""
        seen = {}
        for e in evs:
            seen[e["key"]] = e
        st = {"tickets": 0, "sessions": 0, "config": 0, "missing": 0}
        for e in seen.values():
            st["tickets" if e["kind"] == "ticket" else "sessions" if e["kind"] in ("session", "unresolved") else "config"] += 1
            if not e["ok"]:
                st["missing"] += 1
        return st
