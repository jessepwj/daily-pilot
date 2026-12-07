"""电脑线测试的公共部分：临时 HOME 和数据目录、造假的会话记录 / 浏览历史库 / 采样、换掉模型调用。
必须在 import lib 之前 import 它（它先把 HOME、数据目录等环境变量指到临时目录，lib 和 prconfig 在 import 时读环境变量）。
不碰作者的真实路径，不调任何真实的模型或外部命令。
"""
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="pctest-"))
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME, exist_ok=True)
for _k in list(os.environ):
    if _k.startswith(("PCLINE_", "PR__", "SKEL_")) or _k in ("PR_CONFIG", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        del os.environ[_k]
os.environ.update({"HOME": HOME, "USERPROFILE": HOME, "PR_LEGACY": "0", "PR__PATHS__DATA_ROOT": os.path.join(ROOT, "data"),
                   "PR__PATHS__PC_STATE_DIR": os.path.join(ROOT, "state"), "PR__OWNER__NAME": "林知", "APPDATA": os.path.join(HOME, "AppData", "Roaming"),
                   "LOCALAPPDATA": os.path.join(HOME, "AppData", "Local")})

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402

DAY = "2026-10-14"
D0 = lib.window(DAY)[0]          # 当天 0 点（本机时区）的 epoch


def at(hhmmss):
    """'10:23:41' → 当天这个时刻的 epoch 秒。"""
    h, m, *s = [int(x) for x in hhmmss.split(":")]
    return D0 + h * 3600 + m * 60 + (s[0] if s else 0)


def utc_iso(ep):
    return dt.datetime.fromtimestamp(ep, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def cleanup():
    shutil.rmtree(ROOT, ignore_errors=True)


@contextlib.contextmanager
def platform(name):
    """临时把电脑线当成 mac / win / linux（只影响 plat.current() 的判断）。"""
    old = os.environ.get("PCLINE_PLATFORM")
    os.environ["PCLINE_PLATFORM"] = name
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PCLINE_PLATFORM", None)
        else:
            os.environ["PCLINE_PLATFORM"] = old


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


@contextlib.contextmanager
def pc_config(**overrides):
    """临时改 pc.* 配置：pc_config(**{"sources.browser": True})。"""
    orig = lib.pc
    lib.pc = lambda key: overrides[key] if key in overrides else orig(key)
    try:
        yield
    finally:
        lib.pc = orig


def fresh_dir(name):
    p = os.path.join(ROOT, name)
    shutil.rmtree(p, ignore_errors=True)
    os.makedirs(p)
    return p


# ───────────── 造 Claude Code 会话记录 ─────────────

def _jl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")


def claude_session(projects_dir, sid, title="调试登录", cwd="/work/demo"):
    """一个有 4 种本人发话方式的 Claude 会话：直接发的、排队发的、斜杠命令，加一条心跳（机器）和 AI 回复。→ 路径"""
    def row(ep, **kw):
        return {"timestamp": utc_iso(ep), **kw}
    rows = [
        row(at("10:00:00"), type="user", origin={"kind": "human"}, cwd=cwd, entrypoint="cli", message={"role": "user", "content": "帮我看看这个登录报错是什么原因"}),
        row(at("10:00:20"), type="assistant", message={"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}),
        row(at("10:00:50"), type="assistant", message={"role": "assistant", "content": [{"type": "text", "text": "原因是 token 过期了，我改成了自动续期。要我顺便补测试吗？"}]}),
        row(at("10:03:00"), type="attachment", attachment={"type": "queued_command", "prompt": "好，补上测试，另外日志也加一行", "origin": {"kind": "human"}}),
        row(at("10:05:00"), type="user", origin={"kind": "human"}, message={"role": "user", "content": "<command-name>/clear</command-name><command-args></command-args>"}),
        row(at("10:30:00"), type="user", turnOrigin="scheduled", message={"role": "user", "content": "定时检查一下部署状态"}),
        row(at("10:30:30"), type="assistant", message={"role": "assistant", "content": [{"type": "text", "text": "部署正常，无需处理。"}]}),
        {"type": "custom-title", "customTitle": title},
    ]
    path = os.path.join(projects_dir, "demo-proj", sid + ".jsonl")
    _jl(path, rows)
    os.utime(path, (at("23:00:00"), at("23:00:00")))      # 最后修改时间放到当天晚上（文件看起来是那天写的）
    return path


# ───────────── 造 Codex 会话（数据库 / rollout 两种）─────────────

def codex_db(codex_home, tid="0198aaaa-1111-2222-3333-444455556666"):
    """thread_history_1.sqlite + state_5.sqlite：一句本人的话、一条最终回复、一条心跳。"""
    os.makedirs(codex_home, exist_ok=True)
    h = sqlite3.connect(os.path.join(codex_home, "thread_history_1.sqlite"))
    h.execute("create table thread_items(thread_id text, turn_id text, item_id text, created_at_ms integer, item_type text, item_json text)")
    rows = [(tid, "turn1", "i1", int(at("11:00:00") * 1000), "userMessage", json.dumps({"content": [{"type": "text", "text": "把部署脚本里的端口改成 8080"}]}, ensure_ascii=False)),
            (tid, "turn1", "i2", int(at("11:00:30") * 1000), "agentMessage", json.dumps({"text": "已经改成 8080。", "phase": "final_answer"}, ensure_ascii=False)),
            (tid, "turn2", "i3", int(at("11:30:00") * 1000), "userMessage", json.dumps({"content": [{"type": "text", "text": "<heartbeat><automation_id>daily-check</automation_id></heartbeat>"}]}))]
    h.executemany("insert into thread_items values(?,?,?,?,?,?)", rows)
    h.commit()
    h.close()
    s = sqlite3.connect(os.path.join(codex_home, "state_5.sqlite"))
    s.execute("create table threads(id text, source text, thread_source text, title text, name text, cwd text, archived integer, originator text, created_at integer)")
    s.execute("insert into threads values(?,?,?,?,?,?,?,?,?)", (tid, "cli", "user", "改端口", "改端口", "/work/demo", 0, "codex_cli", 0))
    s.commit()
    s.close()
    return tid


def codex_rollout(codex_home, tid="0198bbbb-1111-2222-3333-444455556666", style="both"):
    """只有 rollout、没有数据库的 Codex：style=item（payload.item.UserMessage）/ event（event_msg.user_message）/ both。"""
    d = os.path.join(codex_home, "sessions", "2026", "10", "14")
    os.makedirs(d, exist_ok=True)

    def row(ep, typ, payload):
        return {"timestamp": utc_iso(ep), "type": typ, "payload": payload}
    rows = [row(at("12:00:00"), "session_meta", {"id": tid, "cwd": "/work/other", "originator": "codex_cli_rs", "source": "cli"})]
    if style in ("item", "both"):
        rows.append(row(at("12:01:00"), "item_completed", {"item": {"type": "UserMessage", "id": "u1", "content": [{"type": "Text", "text": "给脚本加个 --dry-run 参数"}]}}))
        rows.append(row(at("12:01:40"), "item_completed", {"item": {"type": "AgentMessage", "id": "a1", "phase": "final_answer", "content": [{"type": "Text", "text": "加好了，默认不执行。"}]}}))
    if style in ("event", "both"):
        rows.append(row(at("12:01:00"), "event_msg", {"type": "user_message", "message": "给脚本加个 --dry-run 参数"}))
        rows.append(row(at("12:01:40"), "event_msg", {"type": "agent_message", "message": "加好了，默认不执行。"}))
    rows.append(row(at("12:02:30"), "event_msg", {"type": "user_message", "message": "再把帮助文字写清楚"}))
    path = os.path.join(d, f"rollout-2026-10-14T12-00-00-{tid}.jsonl")
    _jl(path, rows)
    return tid


# ───────────── 造 Chromium 系浏览历史库 ─────────────

WEBKIT = 11644473600


def chromium_history(path, visits, with_context=True):
    """visits: [(url, title, epoch, transition, window_id)]。造 urls / visits / context_annotations 三张表。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    con.execute("create table urls(id integer primary key, url text, title text)")
    con.execute("create table visits(id integer primary key, url integer, visit_time integer, transition integer, visit_duration integer)")
    if with_context:
        con.execute("create table context_annotations(visit_id integer, window_id integer, tab_id integer, total_foreground_duration integer)")
    for i, (url, title, ep, tr, win) in enumerate(visits, 1):
        con.execute("insert into urls values(?,?,?)", (i, url, title))
        con.execute("insert into visits values(?,?,?,?,?)", (i, i, int((ep + WEBKIT) * 1e6), tr, 30_000_000))
        if with_context:
            con.execute("insert into context_annotations values(?,?,?,?)", (i, win, 1, 20_000_000))
    con.commit()
    con.close()
    return path


# ───────────── 造采样（presence）─────────────

def presence_rows(platform_name, start="09:00", minutes=120, lock=None):
    """每分钟一行，形状同该平台的采样器。lock=(起分钟, 止分钟) 里标锁屏。mac 用 bundle id、有 dsl；win 用 exe 名、有 title、hid==ses。"""
    h, m = [int(x) for x in start.split(":")]
    t0 = at(f"{h}:{m}:00")
    rows = []
    for i in range(minutes):
        locked = 1 if lock and lock[0] <= i < lock[1] else 0
        idle = 3.0 if i % 10 < 6 else 120.0
        if platform_name == "mac":
            r = {"t": int(t0 + 60 * i), "hid": idle, "ses": idle, "lock": locked, "con": 1, "dsl": 0,
                 "app": "com.apple.loginwindow" if locked else ("com.google.Chrome" if i % 20 < 10 else "com.microsoft.VSCode"),
                 "name": "x"}
        else:
            r = {"t": int(t0 + 60 * i), "hid": idle, "ses": idle, "lock": locked, "con": 1, "plat": "win",
                 "app": "" if locked else ("chrome.exe" if i % 20 < 10 else "code.exe"), "name": ""}
            if not locked:
                r["title"] = "页面 A - Chrome" if i % 20 < 10 else "main.py - demo - Visual Studio Code"
        rows.append(r)
    return rows


def write_presence(rows):
    by_day = {}
    for r in rows:
        by_day.setdefault(dt.datetime.fromtimestamp(r["t"]).strftime("%Y-%m-%d"), []).append(r)
    for day, rs in by_day.items():
        _jl(os.path.join(lib.PRESENCE_DIR, day + ".jsonl"), rs)


# ───────────── 换掉模型调用 ─────────────

def fake_llm(prompt, model, **kw):
    """代替 understand.run_llm：按提示词的种类返回最小的合格输出，不调 claude。"""
    head = prompt[:80]
    if "收口员" in head:
        text = ("## 总览\n测试日的总览（S01）。\n\n## 候选决定汇总\n1. 无\n\n## 候选待办和提醒汇总\n### 本人要做的\n无\n"
                "### AI 在等本人（kind=等本人）\n无\n### AI 答应要做、结果未见\n无\n")
    elif "后台查漏员" in head:
        text = '{"items":[]}'
    else:
        waves = sorted(set(re.findall(r"^- (W\d\d) ", prompt, re.M)))
        sid = (re.search(r'"id":"(S\d\d)"', prompt) or re.search(r"段 (S\d\d)", prompt)).group(1)
        meta = {"id": sid, "imp": 1, "decisions": 0, "todos": 0, "waiting": 0, "promised": 0, "deep_reads": 0, "waves": {w: f"测试：{w} 做了一件事" for w in waves}}
        text = ("## 10:00–10:10 测试段\n- **时间和对象**：见各波\n- **发生了什么**：测试。\n- **候选决定**：\n  无\n- **候选待办和提醒（本人要做）**：\n  无\n"
                "- **AI 在等本人（kind=等本人）**：\n  无\n- **AI 答应要做、结果未见**：\n  无\n- **出现的人**：无\n- **拿不准的地方**：无\n- **线索（可能和别的线有关）**：无\n- **深读记录**：无\n\n"
                "META: " + json.dumps(meta, ensure_ascii=False))
    return {"ok": True, "text": text, "cost": 0.01, "secs": 0.1}
