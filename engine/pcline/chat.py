"""电脑线·对话采集：Claude Code 和 Codex 里「本人发给 AI 的话」必须 100% 拿到，加 AI 每轮最后的回复。

只读，不碰会话。产物（都是 python 对象，由 collect.py 落盘）：
  human    本人的话。kind: prompt（直接发的）queued（AI 干活时排队发的）command（斜杠命令）
           answer（回答 AI 的提问/批准计划）deny（拒绝工具调用并给了理由）interrupt（按了停止）
           forwarded（别处转进来的本人原话，见 pc.chat.forward_patterns）bash（! 开头的命令）queued_unmatched（排队记录里有、投递处找不到，保留待查）
  machine  不是本人发的：心跳、定时、会话间消息、任务通知、claude -p 脚本（只记时间和一个短标签，不存正文）
  replies  AI 每轮最后一条回复（短版），挂在引起它的那句本人的话下面
  spans    每个会话里 AI 在干活的时间段（用来标「AI 在后台」）
  sessions 会话登记（标题、目录、来源）
  checks   查漏数字：排队记录对不上的、Codex rollout 与数据库条数对不上的

Claude 本人发言有三处，缺一处就漏（2026-10-14 实测：只看 user 行会漏 36%）：
  ① type=user 且 origin.kind=="human"；
  ② type=attachment 且 attachment.type=="queued_command"（本人在 AI 干活时排队发的）；
  ③ type=queue-operation 的 enqueue（无来源标记，只用来查漏）。
"""
import glob
import json
import os
import pathlib
import re
import sqlite3
import sys

import lib
import prconfig

TEXT_CAP = 20000  # 本人一条话超过这个长度（多半是贴了大段日志）只留前面一截并标 truncated
# 别处（聊天机器人等）转进 AI 会话里的本人原话：识别正则在配置 pc.chat.forward_patterns（缺省没有），必须匹配在消息开头，第 1 组是原话；
# {owner} 换成 owner.name、owner.aliases 和「本人」。不能是正文里提到这句话（有会话在讨论这个机制时会引用它）
_FORWARD = None


def forward_res():
    global _FORWARD
    if _FORWARD is None:
        names = ["本人"]
        for k in ("owner.name", "owner.aliases"):
            try:
                v = prconfig.get(k)
            except KeyError:
                continue
            names += [x for x in ([v] if isinstance(v, str) else v) if isinstance(x, str) and x.strip() and "REPLACE_ME" not in x]
        alt = "(?:" + "|".join(re.escape(n) for n in dict.fromkeys(names)) + ")"
        _FORWARD = []
        for pat in lib.pc("chat.forward_patterns") or []:
            try:
                _FORWARD.append(re.compile(pat.replace("{owner}", alt), re.S))
            except re.error:
                pass
    return _FORWARD
CMD_RE = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)
PEER_NAME_RE = re.compile(r'(?:from-name|name)="([^"]{1,60})"')
COMPACT_PREFIX = "This session is being continued from a previous conversation"
INTERRUPT_PREFIX = "[Request interrupted by user"
DENY_MARK = "The user doesn't want to"


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()[:60]


def _text_of(content):
    """message.content / prompt（字符串或块列表）→ (文字, 图片数)。"""
    if isinstance(content, str):
        return content, 0
    texts, imgs = [], 0
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            texts.append(b.get("text", ""))
        elif t in ("image", "localImage", "input_image"):
            imgs += 1
    return "\n".join(texts), imgs


def _cap(text):
    if len(text) > TEXT_CAP:
        return text[:TEXT_CAP], True
    return text, False


# ───────────────────────── Claude Code ─────────────────────────

def claude_registry():
    """cliSessionId → 桌面 App 里的会话登记（标题、目录、创建、最后活动）。/clear 或压缩前的旧文件也映射到同一个会话。"""
    reg = {}
    files = [f for d in lib.claude_app_session_dirs() for f in glob.glob(os.path.join(d, "*", "*", "local_*.json"))]
    for f in files:
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        info = {"app_session": d.get("sessionId"), "title": d.get("title"), "previous_titles": d.get("previousTitles") or [],
                "cwd": d.get("cwd"), "created": (d.get("createdAt") or 0) / 1000, "last_activity": (d.get("lastActivityAt") or 0) / 1000,
                "archived": bool(d.get("isArchived"))}
        for cid in [d.get("cliSessionId")] + list(d.get("priorCliSessionIds") or []):
            if cid:
                reg[cid] = info
    return reg


def _claude_files(start, end):
    out = []
    for p in glob.glob(os.path.join(lib.CLAUDE_PROJECTS, "*", "*.jsonl")):
        try:
            st = os.stat(p)
        except OSError:
            continue
        born = getattr(st, "st_birthtime", 0) or 0
        # 创建时间晚于窗口结束，里面不可能有窗口内的行；但文件是拷贝/恢复来的（创建时间晚于最后修改时间）时创建时间不可信，不能据此跳过
        if st.st_mtime < start or (born and born >= end and born <= st.st_mtime):
            continue
        out.append(p)
    return sorted(out)


def scan_claude_file(path, start, end, slack):
    sid = os.path.basename(path)[:-6]
    proj = os.path.basename(os.path.dirname(path))
    horizon = end + slack
    human, machine, trig, asst, act, enq, delivered = [], [], [], [], [], [], {}
    titles = []          # (出现时刻, 标题)
    pending = {}         # tool_use_id → 工具名（AskUserQuestion / ExitPlanMode）
    pend_info = {}       # tool_use_id → {ts, name, text}：AI 提的问题/计划摘要，用来查「AI 在等本人」
    answered = set()
    cwd = entry = None
    n_tool = 0           # 整个文件里 AI 调过几次工具（不限窗口）：0 次的 claude -p 是纯文字问答
    last_ep = start
    n_lines = 0

    def add_human(ep, kind, text, ln, imgs=0, extra=None):
        t, trunc = _cap(text)
        rec = {"ts": ep, "tool": "claude", "session_id": sid, "kind": kind, "text": t, "images": imgs,
               "src": {"file": f"{proj}/{sid}.jsonl", "line": ln}}
        if trunc:
            rec["truncated"] = True
        if extra:
            rec.update(extra)
        human.append(rec)
        trig.append((ep, "human", len(human) - 1))
        delivered[_norm(text)] = "human"

    def add_machine(ep, kind, label, text=""):
        machine.append({"ts": ep, "tool": "claude", "session_id": sid, "kind": kind, "label": label})
        trig.append((ep, "machine", len(machine) - 1))
        if text:
            delivered[_norm(text)] = "machine"

    with open(path, "rb") as f:
        for ln, line in enumerate(f, 1):
            n_lines += 1
            ep = lib.line_epoch(line)
            if ep is None:
                if b'"custom-title"' in line:
                    try:
                        titles.append((last_ep, json.loads(line).get("customTitle")))
                    except Exception:
                        pass
                continue
            last_ep = ep
            if b'"type":"assistant"' in line and b'"type":"tool_use"' in line:
                n_tool += 1
            if ep < start or ep >= horizon:
                continue
            in_window = ep < end
            if cwd is None and b'"cwd":"' in line:
                try:
                    d0 = json.loads(line)
                    cwd, entry = d0.get("cwd"), d0.get("entrypoint")
                except Exception:
                    pass
            if b'"type":"assistant"' in line:
                act.append(ep)
                if b'"name":"AskUserQuestion"' in line or b'"name":"ExitPlanMode"' in line:
                    try:
                        for b in json.loads(line)["message"]["content"]:
                            if b.get("type") == "tool_use" and b.get("name") in ("AskUserQuestion", "ExitPlanMode"):
                                pending[b["id"]] = b["name"]
                                inp = b.get("input") or {}
                                if b["name"] == "AskUserQuestion":
                                    qs = inp.get("questions") or []
                                    txt = "；".join(f"{q.get('question', '')}（选项：{'/'.join(o.get('label', '') for o in (q.get('options') or [])[:4])}）" for q in qs if isinstance(q, dict))
                                else:
                                    txt = str(inp.get("plan") or "")
                                pend_info[b["id"]] = {"ts": ep, "tool": "claude", "session_id": sid, "name": b["name"], "text": txt[:600]}
                    except Exception:
                        pass
                if b'"type":"text"' in line:
                    try:
                        blocks = json.loads(line)["message"]["content"]
                        txt = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
                        if txt:
                            asst.append((ep, txt))
                    except Exception:
                        pass
                continue
            if b'"type":"queue-operation"' in line:
                if b'"operation":"enqueue"' in line and in_window:
                    try:
                        enq.append((ep, json.loads(line).get("content") or "", ln))
                    except Exception:
                        pass
                continue
            if b'"type":"attachment"' in line:
                if b"queued_command" not in line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                a = d.get("attachment") or {}
                if a.get("type") != "queued_command":
                    continue
                o = a.get("origin") or {}
                text, imgs = _text_of(a.get("prompt"))
                kind = o.get("kind")
                if kind == "human" or kind is None:
                    if in_window and text.strip():
                        add_human(ep, "bash" if a.get("commandMode") == "bash" else "queued", text, ln, imgs,
                                  None if kind == "human" else {"low_confidence": True})
                elif in_window:
                    add_machine(ep, kind.replace("-", "_"), _norm(text)[:40], text)
                continue
            if b'"type":"user"' not in line:
                continue
            # —— user 行 ——
            if b'"tool_result"' in line:
                act.append(ep)
                hit = [t for t in pending if t.encode() in line]
                if hit or (DENY_MARK.encode() in line and len(line) < 30000):
                    try:
                        d = json.loads(line)
                        for b in d["message"]["content"]:
                            if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                                continue
                            ct = b.get("content")
                            s = ct if isinstance(ct, str) else "\n".join(x.get("text", "") for x in ct if isinstance(x, dict))
                            if b.get("tool_use_id") in pending:
                                answered.add(b["tool_use_id"])
                            if b.get("tool_use_id") in pending and in_window and not b.get("is_error"):
                                add_human(ep, "answer", f"[{pending[b['tool_use_id']]}] {s}", ln)
                            elif s.startswith(DENY_MARK) and in_window:
                                add_human(ep, "deny", s, ln)
                    except Exception:
                        pass
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("isSidechain"):
                continue
            m = d.get("message") or {}
            text, imgs = _text_of(m.get("content"))
            o = d.get("origin")
            okind = o.get("kind") if isinstance(o, dict) else None
            tor = d.get("turnOrigin") or d.get("promptSource")
            # isMeta 里既有钩子输出、技能展开（不记），也有会话间消息、定时唤醒（要当作「机器触发」记下来）
            if d.get("isMeta") and okind not in ("peer", "task-notification") and tor != "scheduled":
                continue
            if not in_window:
                continue
            if text.startswith(COMPACT_PREFIX):
                add_machine(ep, "compact", "压缩续接")
                continue
            if text.startswith(INTERRUPT_PREFIX):
                add_human(ep, "interrupt", text.strip(), ln)
                continue
            ts_ = text.lstrip()
            if okind in (None, "human") and ts_.startswith(("<local-command-stdout>", "<local-command-caveat>", "<command-message>", "<bash-stdout>", "<bash-stderr>")) and "<command-name>" not in ts_[:200]:
                continue  # 本地命令的输出回显，不是本人说的话
            if okind in (None, "human") and ts_.startswith("<bash-input>"):
                add_human(ep, "bash", re.sub(r"</?bash-input>", "", ts_).strip(), ln)
                continue
            cm = CMD_RE.search(text) if ts_.startswith("<command-name>") else None
            if cm and okind in (None, "human"):
                add_human(ep, "command", (cm.group(1) + " " + (cm.group(2) or "")).strip(), ln)
                continue
            if okind == "human":
                if text.strip() or imgs:
                    add_human(ep, "prompt", text, ln, imgs)
                continue
            if okind == "peer":
                body = text.split(">", 1)[1] if "<cross-session-message" in text[:300] and ">" in text[:600] else text
                fm = next((m for m in (r.match(body) for r in forward_res()) if m), None)
                if fm:  # 别处转进来的本人原话
                    add_human(ep, "forwarded", fm.group(1).strip(), ln, 0, {"via": "forward"})
                    continue
                nm = PEER_NAME_RE.search(text[:400])
                add_machine(ep, "peer", (nm.group(1) if nm else (o or {}).get("name") or "?")[:40], text)
                continue
            if okind == "task-notification":
                add_machine(ep, "task_notification", "后台任务通知", text)
                continue
            if tor == "scheduled":
                add_machine(ep, "scheduled", _norm(text)[:40], text)
                continue
            if tor == "sdk" or d.get("entrypoint") == "sdk-cli":
                add_machine(ep, "sdk", _norm(text)[:40], text)
                continue
            if okind is None and text.strip():  # 旧版本没有 origin：按内容兜底，标低把握，保证不丢
                add_human(ep, "prompt", text, ln, imgs, {"low_confidence": True})
                continue
            if text.strip():
                add_machine(ep, str(okind or tor or "other"), _norm(text)[:40], text)

    # 标题行每轮都会重复写一遍，只留「换了名字」的那几处
    tt = []
    for pos, t in titles:
        if t and (not tt or tt[-1][1] != t):
            tt.append((pos, t))
    titles = tt

    # 排队记录查漏
    unmatched = []
    for ep, content, ln in enq:
        key = _norm(content)
        if key in delivered:
            continue
        s = content.lstrip()
        if s.startswith("/"):  # 本人敲的斜杠命令
            if not any(h["kind"] == "command" and abs(h["ts"] - ep) < 180 for h in human):
                add_human(ep, "command", content.strip(), ln)
            continue
        if s.startswith(("<task-notification", "<cross-session-message", "<agent-message")):
            continue
        if not s:   # 空内容的排队记录：多半是只发了图片。附近有带图的本人消息就算对上
            if any(h.get("images") and abs(h["ts"] - ep) < 180 for h in human):
                continue
            add_human(ep, "queued", "[空内容，多半是只发了图片/附件]", ln, 0, {"low_confidence": True})
            continue
        unmatched.append({"ts": ep, "session_id": sid, "text": content[:200], "line": ln})
        add_human(ep, "queued_unmatched", content, ln, 0, {"low_confidence": True})

    # 同一句话被 user 行和 queued_command 各记一次时去重
    seen, dedup = {}, []
    for h in sorted(human, key=lambda r: r["ts"]):
        if h["kind"] in ("prompt", "queued", "queued_unmatched"):
            k, gap = ("msg", _norm(h["text"])), 600
        elif h["kind"] == "command":
            k, gap = ("cmd", _norm(h["text"])), 10
        else:
            k, gap = None, 0
        if k and k in seen and h["ts"] - seen[k] < gap:
            continue
        if k:
            seen[k] = h["ts"]
        dedup.append(h)
    human = dedup

    # 每句本人的话 → 它引出的那轮最后一条 AI 回复
    trig.sort(key=lambda x: x[0])
    asst.sort(key=lambda x: x[0])
    times = [t[0] for t in trig]
    replies = []
    for h in human:
        if h["kind"] in ("interrupt", "command", "deny"):
            continue
        nxt = min((t for t in times if t > h["ts"] + 0.001), default=horizon)
        cand = [a for a in asst if h["ts"] <= a[0] < nxt]
        if cand:
            ep, txt = cand[-1]
            replies.append({"ts": ep, "tool": "claude", "session_id": sid, "to_ts": h["ts"], "chars": len(txt),
                            "text": lib.shorten(txt), "src": {"file": h["src"]["file"]}})
    # 机器触发（心跳/定时/会话间消息/任务通知）引出的那轮最后回复：只用来查「后台里有没有要本人处理的事」
    bg_replies = []
    for ep_t, tag, idx in trig:
        if tag != "machine" or machine[idx]["kind"] == "compact":
            continue
        nxt = min((t for t in times if t > ep_t + 0.001), default=horizon)
        cand = [a for a in asst if ep_t <= a[0] < nxt]
        if cand:
            ep, txt = cand[-1]
            bg_replies.append({"ts": ep, "tool": "claude", "session_id": sid, "to_ts": ep_t, "trigger": machine[idx]["kind"],
                               "label": machine[idx]["label"], "chars": len(txt), "text": lib.shorten(txt, 700, 500)})
    pending_q = [v for i, v in pend_info.items() if i not in answered and start <= v["ts"] < end]
    # AI 干活的时间段
    spans = merge_spans([a for a in act if start <= a < end], gap=300)
    kind_of_session = "sdk" if entry == "sdk-cli" else ("desktop" if entry and "desktop" in entry else (entry or "?"))
    last_title = None
    for pos, t in titles:
        last_title = t
    info = {"session_id": sid, "tool": "claude", "project_dir": proj, "cwd": cwd, "entrypoint": entry, "kind": kind_of_session, "n_tool_uses": n_tool,
            "title_in_transcript": last_title, "titles": [{"from": p, "title": t} for p, t in titles][-8:]}
    # 给每句话标上当时的会话名（转录里最近一次 custom-title），没有再由 collect 用登记补
    def title_at(ep):
        cur = None
        for pos, t in titles:
            if pos <= ep:
                cur = t
        return cur
    for h in human:
        h["title"] = title_at(h["ts"]) or last_title
    for mm in machine:
        mm["title"] = title_at(mm["ts"]) or last_title
    return {"human": human, "machine": machine, "replies": replies, "bg_replies": bg_replies, "pending_q": pending_q, "spans": spans, "unmatched": unmatched, "info": info,
            "stats": {"lines": n_lines, "assistant_active_min": sum(e - s for s, e in spans) / 60}}


def merge_spans(epochs, gap=300):
    spans = []
    for e in sorted(epochs):
        if spans and e - spans[-1][1] <= gap:
            spans[-1][1] = e
        else:
            spans.append([e, e])
    return spans


def _tmp_dirs():
    import tempfile
    d = {"/tmp", "/private/tmp", "/var/folders", "/private/var/folders"}
    try:
        t = tempfile.gettempdir()
        d.add(t)
        d.add(os.path.realpath(t))
    except Exception:  # noqa: BLE001
        pass
    return {os.path.normcase(os.path.normpath(x)) for x in d}


TMP_CWD = _tmp_dirs()


def is_script_call(r):
    """脚本或人手工起的一次性 claude -p（探测参数、小工具）：无头运行、没有界面，没有人能在里面答复，
    它报的「要批准」「卡住」是写给调用它的脚本的，不是哪个会话在等本人。要同时满足：
    触发是 sdk（turnOrigin/promptSource=sdk 或入口 sdk-cli；从桌面 App 环境里起的 -p，入口会写成 claude-desktop-3p，所以不能只看入口）、
    窗口内本人一句话都没说、没有会话标题（值班这类有名字的不算），并且 cwd 在临时目录，或整个会话一次工具都没调（纯文字问答）。
    干了实事但没起名的（如 10-14 的「ChatSRS 用户反馈处理」临时替身：51 轮、20 次 Bash）不算，仍进后台查漏。"""
    info = r["info"]
    headless = info.get("entrypoint") == "sdk-cli" or any(m["kind"] == "sdk" for m in r["machine"])
    if not headless or r["human"] or info.get("title"):
        return False
    cwd = os.path.normcase(os.path.normpath(info.get("cwd") or "x"))
    in_tmp = any(cwd == t or cwd.startswith(t + os.sep) or cwd.startswith(t + "/") for t in TMP_CWD)
    return in_tmp or not info.get("n_tool_uses")


def collect_claude(start, end, slack=1800):
    reg = claude_registry()
    out = {"human": [], "machine": [], "replies": [], "bg_replies": [], "pending_q": [], "spans": {}, "unmatched": [], "sessions": {}, "stats": {},
           "script_calls": [], "available": os.path.isdir(lib.CLAUDE_PROJECTS)}
    for p in _claude_files(start, end):
        r = scan_claude_file(p, start, end, slack)
        sid = r["info"]["session_id"]
        reg_info = reg.get(sid, {})
        r["info"].update({"app_session": reg_info.get("app_session"), "title": reg_info.get("title") or r["info"]["title_in_transcript"],
                          "previous_titles": reg_info.get("previous_titles", []), "archived": reg_info.get("archived")})
        if not (r["human"] or r["machine"] or r["spans"]):
            continue
        if is_script_call(r):   # 它的回复和提问不进「后台查漏」；触发记录仍留在 machine（标 script_call）
            r["info"]["script_call"] = True
            out["script_calls"].append({"session_id": sid, "cwd": r["info"]["cwd"], "n_tool_uses": r["info"]["n_tool_uses"],
                                        "dropped_bg_replies": len(r["bg_replies"]), "dropped_pending_q": len(r["pending_q"])})
            r["bg_replies"], r["pending_q"] = [], []
            for m in r["machine"]:
                m["script_call"] = True
        for h in r["human"]:
            h["session_title"] = h.pop("title", None) or r["info"]["title"]
            h["cwd"] = r["info"]["cwd"]
        for m in r["machine"]:
            m["session_title"] = m.pop("title", None) or r["info"]["title"]
        for b in r["bg_replies"] + r["pending_q"]:
            b["session_title"] = r["info"]["title"]
        out["bg_replies"] += r["bg_replies"]
        out["pending_q"] += r["pending_q"]
        out["human"] += r["human"]
        out["machine"] += r["machine"]
        out["replies"] += r["replies"]
        out["unmatched"] += r["unmatched"]
        out["spans"][sid] = r["spans"]
        out["sessions"][sid] = r["info"]
        out["stats"][sid] = r["stats"]
    for k in ("human", "machine", "replies", "bg_replies", "pending_q"):
        out[k].sort(key=lambda x: x["ts"])
    return out


# ───────────────────────── Codex ─────────────────────────

# 文本以这些开头的「用户消息」不是本人发的
CODEX_NOT_HUMAN = (
    ("<heartbeat>", "heartbeat"), ("【来自", "peer"), ("<subagent_notification>", "subagent"), ("<codex_delegation>", "delegation"),
    ("# AGENTS.md instructions", "inject"), ("<environment_context>", "inject"), ("<external_codex_apps_open_page>", "inject"),
    ("<in-app-browser-context", "inject"), ("<model_switch>", "inject"), ("<turn_aborted>", "inject"), ("<user_action>", "inject"),
)
HEARTBEAT_ID_RE = re.compile(r"<automation_id>([^<]+)</automation_id>")


def codex_db(prefix):
    """~/.codex 下 <prefix>_<版本号>.sqlite，取版本号最大的（Codex 升级会换版本号）；没有返回 None。"""
    best, bn = None, -1
    for p in glob.glob(os.path.join(lib.CODEX_HOME, prefix + "_*.sqlite")):
        m = re.fullmatch(re.escape(prefix) + r"_(\d+)\.sqlite", os.path.basename(p))
        if m and int(m.group(1)) > bn:
            best, bn = p, int(m.group(1))
    return best


def _ro(prefix):
    """只读打开 Codex 的某个数据库（prefix: state / thread_history）。用 file: URI 而不是拼字符串，Windows 盘符和中文、空格路径才对。"""
    p = codex_db(prefix)
    if not p:
        raise FileNotFoundError(f"{lib.CODEX_HOME} 下没有 {prefix}_*.sqlite")
    return sqlite3.connect(pathlib.Path(p).resolve().as_uri() + "?mode=ro", uri=True)


def codex_threads(ids):
    """thread_id → 登记（来源、标题、目录）。数据库里没有的线程回退读 rollout 第一行。"""
    try:
        st = _ro("state")
    except FileNotFoundError:     # 没有 state 库：全部线程走 rollout 第一行
        st = None
    idx = {}
    try:
        for line in open(os.path.join(lib.CODEX_HOME, "session_index.jsonl"), encoding="utf-8"):
            try:
                d = json.loads(line)
                idx[d["id"]] = d.get("thread_name")
            except Exception:
                pass
    except OSError:
        pass
    out = {}
    for tid in ids:
        r = st.execute("select source,thread_source,title,name,cwd,archived,originator,created_at from threads where id=?", (tid,)).fetchone() if st else None
        if r:
            src, tsrc, title, name, cwd, arch, orig, created = r
            sub = isinstance(src, str) and src.startswith("{")
            out[tid] = {"thread_id": tid, "tool": "codex", "source": "subagent" if sub else src, "thread_source": "subagent" if sub else tsrc,
                        "title": idx.get(tid) or name or (title or "")[:40], "cwd": cwd, "archived": bool(arch), "originator": orig, "from": "state_5"}
            continue
        meta = _rollout_meta(tid)
        out[tid] = meta or {"thread_id": tid, "tool": "codex", "source": "?", "thread_source": "?", "title": idx.get(tid) or "", "cwd": None, "from": "none"}
        nm = idx.get(tid) or idx.get(out[tid].get("root_session") or "")
        if nm:
            out[tid]["title"] = nm
    if st:
        st.close()
    return out


def _rollout_meta(tid):
    """数据库里没有的线程：读 rollout 第一行（含 7 天内的 sessions 和 archived_sessions；长对话会换新 rollout 文件接着写，
    meta.session_id 指向最初那个线程，标题取它的）。"""
    pats = [os.path.join(lib.CODEX_HOME, "sessions", "*", "*", "*", f"*{tid}.jsonl"),
            os.path.join(lib.CODEX_HOME, "archived_sessions", f"*{tid}.jsonl")]
    for pat in pats:
        for p in glob.glob(pat):
            try:
                with open(p, "rb") as f:
                    m = json.loads(f.readline())["payload"]
            except Exception:
                continue
            src = m.get("source")
            root = m.get("session_id")
            title, cwd = "", m.get("cwd")
            if root:
                try:
                    con = _ro("state")
                    try:
                        r = con.execute("select title,name,cwd from threads where id=?", (root,)).fetchone()
                    finally:
                        con.close()
                    if r:
                        title, cwd = (r[1] or r[0] or "")[:40], r[2] or cwd
                except Exception:
                    pass
            return {"thread_id": tid, "tool": "codex", "source": "subagent" if isinstance(src, dict) else src,
                    "thread_source": "subagent" if isinstance(src, dict) else m.get("thread_source"), "title": title, "cwd": cwd,
                    "originator": m.get("originator"), "root_session": root, "from": "rollout:" + os.path.basename(os.path.dirname(p))}
    return None


def _codex_classify(text, th):
    """→ (是不是本人, 种类/不是本人的原因)"""
    src, tsrc = th.get("source"), th.get("thread_source")
    if src in ("exec",) or tsrc == "subagent" or src == "subagent":
        return False, "script" if src == "exec" else "subagent"
    s = text.lstrip()
    for pre, why in CODEX_NOT_HUMAN:
        if s.startswith(pre):
            return False, why
    if s.startswith("<send_user_message_question_reply>"):
        return True, "answer"
    return True, "prompt"


def collect_codex(start, end, slack=1800):
    hs = _ro("thread_history")
    ms0, ms1, ms2 = int(start * 1000), int(end * 1000), int((end + slack) * 1000)
    rows = hs.execute("select thread_id,turn_id,item_id,created_at_ms,item_json from thread_items where item_type='userMessage' "
                      "and created_at_ms>=? and created_at_ms<? order by created_at_ms", (ms0, ms1)).fetchall()
    threads = codex_threads({r[0] for r in rows})
    human, machine, replies, bg_replies = [], [], [], []
    for tid, turn, iid, ms, js in rows:
        d = json.loads(js)
        text, imgs = _text_of(d.get("content"))
        th = threads[tid]
        ok, why = _codex_classify(text, th)
        ep = ms / 1000
        if not ok:
            label = why
            if why == "heartbeat":
                m = HEARTBEAT_ID_RE.search(text)
                label = "heartbeat:" + (m.group(1) if m else "?")
            elif why == "peer":
                label = "peer:" + text[:30].replace("\n", " ")
            machine.append({"ts": ep, "tool": "codex", "session_id": tid, "kind": why, "label": label, "session_title": th["title"]})
            if why in ("heartbeat", "peer", "subagent", "delegation"):
                rr = hs.execute("select item_json,created_at_ms from thread_items where thread_id=? and turn_id=? and item_type='agentMessage' "
                                "order by created_at_ms", (tid, turn)).fetchall()
                fin = [(json.loads(j), c) for j, c in rr if json.loads(j).get("phase") == "final_answer"]
                if fin:
                    j, c = fin[-1]
                    bg_replies.append({"ts": c / 1000, "tool": "codex", "session_id": tid, "to_ts": ep, "trigger": why, "label": label,
                                       "session_title": th["title"], "chars": len(j.get("text", "")), "text": lib.shorten(j.get("text", ""), 700, 500)})
            continue
        t, trunc = _cap(text)
        rec = {"ts": ep, "tool": "codex", "session_id": tid, "kind": why, "text": t, "images": imgs, "session_title": th["title"],
               "cwd": th["cwd"], "src": {"db": "thread_history_1.sqlite", "turn_id": turn, "item_id": iid}}
        if trunc:
            rec["truncated"] = True
        if th.get("thread_source") == "agent_created_thread":
            rec["note"] = "AI 建的线程，本人后来在里面发的话"
        human.append(rec)
        # 这一轮的最终回复（phase=final_answer）
        r = hs.execute("select item_json,created_at_ms from thread_items where thread_id=? and turn_id=? and item_type='agentMessage' "
                       "order by created_at_ms", (tid, turn)).fetchall()
        finals = [(json.loads(j), c) for j, c in r if json.loads(j).get("phase") == "final_answer"]
        if finals:
            j, c = finals[-1]
            replies.append({"ts": c / 1000, "tool": "codex", "session_id": tid, "to_ts": ep, "chars": len(j.get("text", "")),
                            "text": lib.shorten(j.get("text", "")), "src": {"db": "thread_history_1.sqlite", "turn_id": turn}})
    # 同一轮多条本人的话共用一条最终回复：只保留一份
    seen, rep2 = set(), []
    for r in sorted(replies, key=lambda x: x["ts"]):
        k = (r["session_id"], r["src"]["turn_id"])
        if k in seen:
            continue
        seen.add(k)
        rep2.append(r)
    # AI 干活的时间段（任一类条目的时间）
    act = {}
    for tid, ms in hs.execute("select thread_id,created_at_ms from thread_items where created_at_ms>=? and created_at_ms<?", (ms0, ms1)):
        act.setdefault(tid, []).append(ms / 1000)
    spans = {tid: merge_spans(v, 300) for tid, v in act.items()}
    all_threads = codex_threads(set(spans) | {r[0] for r in rows})
    hs.close()
    sessions = {tid: t for tid, t in all_threads.items() if t.get("thread_source") != "subagent" and t.get("source") != "exec"
                or tid in {h["session_id"] for h in human}}
    return {"human": human, "machine": machine, "replies": rep2, "bg_replies": bg_replies, "spans": spans, "sessions": sessions,
            "threads_all": all_threads, "item_ids": {r[2] for r in rows}, "stats": {"user_items": len(rows)}}


ROLLOUT_ID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")


def _blocks_text(content):
    """rollout 里一条消息的文字：content 是字符串，或块列表（块里取 text，不挑 type 的大小写）。"""
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content or [] if isinstance(b, dict) and isinstance(b.get("text"), str))


def _rollout_files(start):
    out = []
    for pat in (os.path.join(lib.CODEX_HOME, "sessions", "*", "*", "*", "*.jsonl"), os.path.join(lib.CODEX_HOME, "archived_sessions", "*.jsonl")):
        for p in glob.glob(pat):
            try:
                if os.stat(p).st_mtime >= start:
                    out.append(p)
            except OSError:
                pass
    return sorted(out)


def collect_codex_rollout(start, end, slack=1800):
    """Codex 数据库读不了（没有、版本变了、表结构变了）时的退路：直接解析 rollout（sessions 和 archived_sessions 下的 jsonl）。
    认两种写法的本人消息：payload.item.type=="UserMessage"，和 event_msg 的 user_message；AI 的回复同理（AgentMessage / agent_message）。
    回复取每句本人的话之后、下一句之前的最后一条 AI 消息。7 天前被压成 .zst 的读不了（只数在 manifest 里）。
    注意：这条路的格式是照 Codex 公开的 rollout 写法和旧版实测写的，没有在每个 Codex 版本上逐一核对。"""
    idx = {}
    try:
        for line in open(os.path.join(lib.CODEX_HOME, "session_index.jsonl"), encoding="utf-8"):
            try:
                d = json.loads(line)
                idx[d["id"]] = d.get("thread_name")
            except Exception:
                pass
    except OSError:
        pass
    human, machine, replies, bg_replies, spans, threads, item_ids = [], [], [], [], {}, {}, set()
    for path in _rollout_files(start):
        m = ROLLOUT_ID_RE.search(os.path.basename(path))
        tid = m.group(1) if m else os.path.basename(path)[:-6]
        th = {"thread_id": tid, "tool": "codex", "source": "?", "thread_source": "?", "title": idx.get(tid) or "", "cwd": None, "from": "rollout"}
        users, agents, acts = [], [], []
        with open(path, "rb") as f:
            for ln, line in enumerate(f, 1):
                ep = lib.line_epoch(line)
                if ln == 1:
                    try:
                        mp = json.loads(line).get("payload") or {}
                        src = mp.get("source")
                        th.update(source="subagent" if isinstance(src, dict) else (src or "?"), cwd=mp.get("cwd"), originator=mp.get("originator"),
                                  thread_source="subagent" if isinstance(src, dict) else mp.get("thread_source"))
                    except Exception:  # noqa: BLE001
                        pass
                if ep is None or not (start <= ep < end + slack):
                    continue
                if start <= ep < end:
                    acts.append(ep)
                if not any(k in line for k in (b"UserMessage", b'"user_message"', b"AgentMessage", b'"agent_message"')):
                    continue
                try:
                    d = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                p = d.get("payload") or {}
                it = p.get("item") if isinstance(p.get("item"), dict) else None
                if it and it.get("type") == "UserMessage":
                    users.append((ep, _blocks_text(it.get("content")), it.get("id") or f"{tid}:{ln}"))
                elif d.get("type") == "event_msg" and p.get("type") == "user_message":
                    users.append((ep, p.get("message") or "", f"{tid}:{ln}"))
                elif it and it.get("type") == "AgentMessage":
                    agents.append((ep, it.get("text") or _blocks_text(it.get("content"))))
                elif d.get("type") == "event_msg" and p.get("type") == "agent_message":
                    agents.append((ep, p.get("message") or ""))
        uniq, seen = [], set()      # 同一句话两种写法各记一次时去重
        for ep, text, iid in sorted(users):
            k = (round(ep), re.sub(r"\s+", "", text)[:80])
            if text.strip() and k not in seen:
                seen.add(k)
                uniq.append((ep, text, iid))
        agents.sort()
        if acts:
            spans[tid] = merge_spans(acts, 300)
        for i, (ep, text, iid) in enumerate(uniq):
            if not (start <= ep < end):
                continue
            ok, why = _codex_classify(text, th)
            item_ids.add(iid)
            nxt = uniq[i + 1][0] if i + 1 < len(uniq) else end + slack
            rep = [a for a in agents if ep <= a[0] < nxt]
            if not ok:
                label = why
                if why == "heartbeat":
                    mm = HEARTBEAT_ID_RE.search(text)
                    label = "heartbeat:" + (mm.group(1) if mm else "?")
                elif why == "peer":
                    label = "peer:" + text[:30].replace("\n", " ")
                machine.append({"ts": ep, "tool": "codex", "session_id": tid, "kind": why, "label": label, "session_title": th["title"]})
                if rep and why in ("heartbeat", "peer", "subagent", "delegation"):
                    bg_replies.append({"ts": rep[-1][0], "tool": "codex", "session_id": tid, "to_ts": ep, "trigger": why, "label": label, "session_title": th["title"],
                                       "chars": len(rep[-1][1]), "text": lib.shorten(rep[-1][1], 700, 500)})
                continue
            t, trunc = _cap(text)
            rec = {"ts": ep, "tool": "codex", "session_id": tid, "kind": why, "text": t, "images": 0, "session_title": th["title"], "cwd": th["cwd"],
                   "src": {"file": os.path.basename(path), "item_id": iid}}
            if trunc:
                rec["truncated"] = True
            human.append(rec)
            if rep:
                replies.append({"ts": rep[-1][0], "tool": "codex", "session_id": tid, "to_ts": ep, "chars": len(rep[-1][1]), "text": lib.shorten(rep[-1][1]),
                                "src": {"file": os.path.basename(path), "turn_id": iid}})
        threads[tid] = th
    used = {h["session_id"] for h in human} | {m["session_id"] for m in machine}
    sessions = {tid: t for tid, t in threads.items() if (t.get("thread_source") != "subagent" and t.get("source") != "exec" and tid in spans) or tid in used}
    return {"human": sorted(human, key=lambda r: r["ts"]), "machine": sorted(machine, key=lambda r: r["ts"]), "replies": sorted(replies, key=lambda r: r["ts"]),
            "bg_replies": sorted(bg_replies, key=lambda r: r["ts"]), "spans": spans, "sessions": sessions, "threads_all": threads, "item_ids": item_ids,
            "stats": {"user_items": len(human) + len(machine)}}


def collect_codex_any(start, end):
    """Codex 会话：先走数据库（thread_history 的 userMessage，毫秒精度）；没有数据库或读不了就退回解析 rollout。
    返回 collect_codex 同样的结构，另加 via（db / rollout）、db_error、available（~/.codex 在不在）。"""
    if not os.path.isdir(lib.CODEX_HOME):
        return {"human": [], "machine": [], "replies": [], "bg_replies": [], "pending_q": [], "spans": {}, "unmatched": [], "sessions": {}, "stats": {},
                "threads_all": {}, "item_ids": set(), "available": False, "via": None}
    err = None
    try:
        out = collect_codex(start, end)
        out["via"] = "db"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"[:200]
        out = collect_codex_rollout(start, end)
        out["via"], out["db_error"] = "rollout", err
    out["available"] = True
    return out


def crosscheck_codex(start, end, got_ids):
    """用 rollout 原文再数一遍 UserMessage，和数据库对不对得上。.zst（7 天前的）本机没法读，只记数。"""
    n_roll, n_zst, missing = 0, 0, []
    for p in glob.glob(os.path.join(lib.CODEX_HOME, "sessions", "*", "*", "*", "*.jsonl")):
        try:
            if os.stat(p).st_mtime < start:
                continue
        except OSError:
            continue
        with open(p, "rb") as f:
            for line in f:
                if b'"UserMessage"' not in line:
                    continue
                ep = lib.line_epoch(line)
                if ep is None or not (start <= ep < end):
                    continue
                try:
                    d = json.loads(line)
                    it = d["payload"]["item"]
                    if it.get("type") != "UserMessage":
                        continue
                    n_roll += 1
                    if it.get("id") not in got_ids:
                        missing.append({"file": os.path.basename(p), "item_id": it.get("id"), "ts": ep})
                except Exception:
                    pass
    for p in glob.glob(os.path.join(lib.CODEX_HOME, "sessions", "*", "*", "*", "*.zst")):
        if os.stat(p).st_mtime >= start:
            n_zst += 1
    return {"rollout_user_messages": n_roll, "missing_in_db": missing, "zst_files_touching_window": n_zst}
