"""test_judge_probe：核对研判前的「核对证据」（skel/judge_probe.py，以及 judge.py、prompts/judge_probe.md 里和它相关的部分）。
不调模型、不碰正式账本和外接盘（会话记录、电脑线原料、知识库事件单、settings.json、launchctl 全部换成临时目录里的假数据或假函数），不发飞书。
  cd scripts && python3 -m skel.test_judge_probe
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import datetime as dt
import json
import os
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="judge-probe-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)
os.environ.pop("JUDGE_PROBE", None)
os.environ.pop("JUDGE_PROBE_ASOF", None)

import prconfig  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import judge_probe as PB  # noqa: E402
from tl import core  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


DAY = "2026-10-20"


def epoch(hm, day=DAY):
    return time.mktime(time.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M:%S" if hm.count(":") == 2 else "%Y-%m-%d %H:%M"))


def utc_iso(ts):
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")


def jl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def claude_rows(spec, sid):
    """spec：[(时刻 'HH:MM', 种类, 内容)]。种类：human（本人）、ai（AI 文字回复）、tool_result、ask（AskUserQuestion）、answer（回答提问的 tool_result）、peer、stop_hook。"""
    rows = []
    for k, (hm, kind, content) in enumerate(spec):
        ts = utc_iso(epoch(hm))
        base = {"isSidechain": False, "timestamp": ts, "sessionId": sid}
        if kind == "human":
            rows.append(dict(base, type="user", message={"role": "user", "content": content}, origin={"kind": "human"}))
        elif kind == "peer":
            rows.append(dict(base, type="user", message={"role": "user", "content": content}, origin={"kind": "peer"}))
        elif kind == "ai":
            rows.append(dict(base, type="assistant", message={"role": "assistant", "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": content}]}))
        elif kind == "ask":
            rows.append(dict(base, type="assistant", message={"role": "assistant", "content": [{"type": "text", "text": "我需要你选一个"}, {"type": "tool_use", "id": f"tu{k}", "name": "AskUserQuestion",
                             "input": {"questions": [{"question": content, "options": [{"label": "A 方案"}, {"label": "B 方案"}]}]}}]}))
        elif kind == "answer":
            rows.append(dict(base, type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": content, "content": "A"}]}))
        elif kind == "tool_result":
            rows.append(dict(base, type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": content}]}))
        elif kind == "stop_hook":
            rows.append(dict(base, type="system", subtype="stop_hook_summary", hookInfos=[{"command": "python3 \"/x/tts_hook_stop.py\"", "durationMs": 5871}], hookErrors=[]))
    return rows


def setup_world():
    """假的电脑线原料、会话记录、Claude 登记、Codex 索引、知识库、settings.json。"""
    PB.CLAUDE_PROJECTS = os.path.join(TMP, "claude", "projects")
    PB.CLAUDE_APP_SESSIONS = os.path.join(TMP, "claude", "app-sessions")
    PB.CODEX_HOME = os.path.join(TMP, "codex")
    PB.SCHEDULED_DIR = os.path.join(TMP, "claude", "scheduled-tasks")
    core.DISK = os.path.join(TMP, "disk")
    core.VAULT = os.path.join(TMP, "vault")
    hook_dir = os.path.join(TMP, "hooks")
    os.makedirs(hook_dir, exist_ok=True)
    open(os.path.join(hook_dir, "tts_hook_stop.py"), "w").write("# x")
    sets = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"python3 \"{hook_dir}/tts_hook_stop.py\""}]}],
                      "Notification": [{"hooks": [{"type": "command", "command": f"{hook_dir}/missing_hook.sh"}]}]}}
    sf = os.path.join(TMP, "settings.json")
    json.dump(sets, open(sf, "w"))
    PB.settings_files = lambda: [sf]
    PB.HOME = TMP
    # 会话：发布（Claude 桌面版，登记里有）、研判示例会话 B、Codex 会话
    pub, bsid, cx = "aaaa1111-0000-0000-0000-000000000001", "bbbb2222-0000-0000-0000-000000000002", "01a1cccc-0000-7000-8000-000000000003"
    os.makedirs(os.path.join(PB.CLAUDE_PROJECTS, "-proj"), exist_ok=True)
    jl(os.path.join(PB.CLAUDE_PROJECTS, "-proj", f"{pub}.jsonl"), claude_rows([
        ("09:00:00", "human", "把视频发出去"), ("09:30:00", "ai", "四个平台都派出去了"), ("10:00:00", "human", "好"),
        ("10:20:00", "tool_result", "ok"), ("10:30:00", "ai", "视频号已在 10:29:51 提交，抖音审核中。" + "很长的过程" * 200 + "最后一句：全部提交完成"),
        ("11:00:00", "human", "再确认一下小红书"), ("11:10:00", "ai", "小红书也提交了"), ("12:00:00", "ai", "12 点复核：全部在线"), ("13:30:00", "ai", "13:30 之后才有的回复"),
        ("12:10:00", "stop_hook", "")], pub))
    jl(os.path.join(PB.CLAUDE_PROJECTS, "-proj", f"{bsid}.jsonl"), claude_rows([
        ("08:00:00", "human", "帮我选方案"), ("08:10:00", "ask", "用 A 还是 B？"), ], bsid))
    os.makedirs(os.path.join(PB.CLAUDE_APP_SESSIONS, "u", "v"), exist_ok=True)
    json.dump({"sessionId": "local_1", "cliSessionId": pub, "title": "发布", "priorCliSessionIds": []}, open(os.path.join(PB.CLAUDE_APP_SESSIONS, "u", "v", "local_1.json"), "w"))
    json.dump({"sessionId": "local_2", "cliSessionId": bsid, "title": "AI博主研究与多维表格", "priorCliSessionIds": []}, open(os.path.join(PB.CLAUDE_APP_SESSIONS, "u", "v", "local_2.json"), "w"))
    os.makedirs(PB.CODEX_HOME, exist_ok=True)
    jl(os.path.join(PB.CODEX_HOME, "session_index.jsonl"), [{"id": cx, "thread_name": "内容项目-剪辑", "updated_at": "2026-10-20T01:00:00Z"}])
    rd = os.path.join(PB.CODEX_HOME, "sessions", "2026", "10", "20")
    os.makedirs(rd, exist_ok=True)
    jl(os.path.join(rd, f"rollout-2026-10-20T09-00-00-{cx}.jsonl"), [
        {"timestamp": utc_iso(epoch("09:00:00")), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "剪这条"}]}},
        {"timestamp": utc_iso(epoch("09:20:00")), "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "剪好了，v3 已导出"}]}},
        {"timestamp": utc_iso(epoch("09:30:00")), "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "可以，发布吧"}]}}])
    # 电脑线原料
    raw = os.path.join(core.DISK, "个人记录", "电脑", "原料", DAY)
    os.makedirs(raw, exist_ok=True)
    json.dump({f"claude:{pub}": {"session_id": pub, "tool": "claude", "title": "发布"}, f"claude:{bsid}": {"session_id": bsid, "tool": "claude", "title": "AI博主研究与多维表格"},
               f"codex:{cx}": {"session_id": cx, "tool": "codex", "title": "内容项目-剪辑⏰09:00"}}, open(os.path.join(raw, "sessions.json"), "w"), ensure_ascii=False)
    jl(os.path.join(raw, "replies.jsonl"), [
        {"ts": epoch("10:30:00"), "tool": "claude", "session_id": pub, "to_ts": epoch("10:00:00"), "text": "视频号已在 10:29:51 提交，抖音审核中，小红书 B站 还在排队发布"},
        {"ts": epoch("08:10:00"), "tool": "claude", "session_id": bsid, "to_ts": epoch("08:00:00"), "text": "多维表格建好了，博主样本表共 20 行，要不要加来源列"}])
    jl(os.path.join(raw, "bg-replies.jsonl"), [])
    jl(os.path.join(raw, "human.jsonl"), [{"ts": epoch("08:00:00"), "tool": "claude", "session_id": bsid, "kind": "prompt", "text": "帮我选方案"}])
    # 事件单
    ev = os.path.join(core.VAULT, "wiki", "projects", "值班", "事件")
    os.makedirs(ev, exist_ok=True)
    open(os.path.join(ev, "20261018-002-游客下载.md"), "w", encoding="utf-8").write(
        "---\ntype: incident\ntitle: \"游客点下载必然失败\"\nincident_id: 20261018-002\nupdated: 2026-10-19\nstatus: resolved\nseverity: P2\nclass: 取舍\n---\n\n# x\n\n## 摘要\n摘要文字\n\n"
        "## 当前状态与下一步\n- 状态：**已关单（resolved，10-19 10:3x）**。上线 914ef71e，三次复核全过。\n\n## 待本人决定\n- **已决定：10-19 08:07 本人点 B**\n- **A** 游客也能下载\n- **B** 点下载弹注册框\n- **C** 先不动\n\n## 会话记录\n- x\n")
    open(os.path.join(ev, "20261020-009-开着的单.md"), "w", encoding="utf-8").write(
        "---\ntype: incident\ntitle: \"开着的单\"\nstatus: open\nupdated: 2026-10-20\n---\n\n## 当前状态与下一步\n- 状态：**待本人选**。\n\n## 待本人决定\n- **A** 现在改，代价半天\n- **B** 下周改\n")
    return pub, bsid, cx


def mk(iid, kind_of="todo", text="x", **kw):
    it = {"id": iid, "kind_of": kind_of, "text": text, "who": "", "kind": "", "when": "", "src": "", "quote": "", "ids": [], "people": [], "projects": []}
    it.update(kw)
    return it


# ---------------------------------------------------------------- 1. 开关
def t_switch():
    old = PB.FEATURES
    try:
        os.environ.pop("JUDGE_PROBE", None)
        PB.FEATURES = os.path.join(TMP, "no-such-features.json")
        check("开关：features.json 读不到 / 没有 judge_probe 键 = 开", PB.probe_on())
        fp = os.path.join(TMP, "f.json")
        PB.FEATURES = fp
        json.dump({"edit": True, "judge": True}, open(fp, "w"))
        check("开关：文件里没有 judge_probe 键 = 开", PB.probe_on())
        json.dump({"judge_probe": False}, open(fp, "w"))
        check("开关：judge_probe=false 关", not PB.probe_on())
        json.dump({"judge_probe": True}, open(fp, "w"))
        check("开关：judge_probe=true 开", PB.probe_on())
        os.environ["JUDGE_PROBE"] = "0"
        check("开关：环境变量 JUDGE_PROBE=0 压过文件，关", not PB.probe_on())
        os.environ.pop("JUDGE_PROBE", None)
        real = json.load(open(old, encoding="utf-8"))
        check("正式 skel/features.json 里 judge_probe 要么没有、要么是布尔值", isinstance(real.get("judge_probe", True), bool), str(real))
    finally:
        PB.FEATURES = old
        os.environ.pop("JUDGE_PROBE", None)


# ---------------------------------------------------------------- 2. 不再跳过「由该会话找本人」
def t_skip():
    skip = J.skip_reason
    it = mk("C1", kind="等本人", src="电脑线 S3")
    check("跳过：核对证据没开时（session_ok=False，原样）「由该会话找本人」照旧跳过", skip(it, [], set()) == "由该会话找本人")
    check("纳入：核对证据开着（session_ok=True）「由该会话找本人」不再跳过", skip(it, [], set(), session_ok=True) == "")
    check("纳入：账本里写着「由该会话找本人」的条目", skip(mk("L1", "ledger", text="AI 等本人拍板：x", note="由该会话找本人"), [], set(), session_ok=True) == "")
    check("仍跳过：营销短信、本人已打过标签的，开着核对证据也一样",
          skip(mk("C2", text="陌生来电问贷款"), [], set(), session_ok=True) == "营销短信或陌生来电" and skip(mk("L1", "ledger"), [], {"L1"}, session_ok=True) == "本人已在网页打过标签")
    os.environ["JUDGE_PROBE"] = "0"
    try:
        led = {"items": []}
        items, skipped = J.collect_items(DAY, {"todos": [{"text": "回答电脑 AI：要不要提交", "kind": "等本人", "src": "电脑线 S3"}]}, led)
        check("collect_items：核对证据关着，「由该会话找本人」照旧进 skipped", not items and skipped and skipped[0]["reason"] == "由该会话找本人")
    finally:
        os.environ.pop("JUDGE_PROBE", None)
    items, skipped = J.collect_items(DAY, {"todos": [{"text": "回答电脑 AI：要不要提交", "kind": "等本人", "src": "电脑线 S3"}]}, {"items": []})
    check("collect_items：核对证据开着，同一条进了要研判的", len(items) == 1 and not skipped)


# ---------------------------------------------------------------- 3. 事件单
def t_ticket():
    setup_world()
    pr = PB.Prober(DAY)
    check("事件单号：认出 20261018-002", PB.TICKET_RE.findall("见事件单 20261018-002，已关") == ["20261018-002"])
    check("事件单号：账本编号 L20261015-01 / C20261015-11 不是事件单号", PB.TICKET_RE.findall("L20261015-01 和 C20261015-123") == [])
    evs = pr.evidence_for([(DAY, "游客下载不了 AI 生成的文件（事件单 20261018-002），在 A、B、C 三个方案里选一个")])
    t = [e for e in evs if e["kind"] == "ticket"]
    check("事件单：取到了一条", len(t) == 1 and t[0]["ok"], str(evs))
    txt = t[0]["text"] if t else ""
    check("事件单：写明状态 resolved 和已关单", "resolved" in txt and "已关单" in txt, txt)
    check("事件单：带「当前状态与下一步」的内容", "三次复核全过" in txt, txt)
    check("事件单：已关单：只带「已决定」那一行，不带各方案（选项已不用选了）", "已决定：10-19 08:07 本人点 B" in txt and "点下载弹注册框" not in txt, txt)
    evs = pr.evidence_for([(DAY, "事件单 20261020-009 等本人")])
    txt = [e for e in evs if e["kind"] == "ticket"][0]["text"]
    check("事件单：没关单：带上待本人决定里的各方案", "没关单" in txt and "A** 现在改" in txt and "B** 下周改" in txt, txt)
    evs = pr.evidence_for([(DAY, "事件单 20261001-777 怎么样了")])
    e = [e for e in evs if e["kind"] == "ticket"][0]
    check("事件单：找不到页面写「没取到」，不抛", (not e["ok"]) and e["text"].startswith("没取到"), str(e))


# ---------------------------------------------------------------- 4. 会话
def t_sessions():
    pub, bsid, cx = setup_world()
    pr = PB.Prober(DAY, asof=epoch("13:00:00"))
    names = {(r["tool"], r["base"]) for r in pr.sessions()}
    check("会话名单：电脑线 sessions.json、Claude 登记、Codex 索引合起来，⏰ 后缀去掉", ("claude", "发布") in names and ("codex", "内容项目-剪辑") in names and ("claude", "AI博主研究与多维表格") in names, str(names))
    f = pr.find_sessions([(DAY, "视频号亲自登录 电脑线发布 10:30 之后没有答复")])
    check("认会话：「电脑线」后面紧跟标题", any(r["base"] == "发布" for r, _ in f), str(f))
    f = pr.find_sessions([(DAY, "发布后要不要打码")])
    check("认会话：短标题（发布）只是文字里出现这个词，不算", not any(r["base"] == "发布" for r, _ in f), str(f))
    f = pr.find_sessions([(DAY, "等发布会话回复")])
    check("认会话：「发布会话」认到标题「发布」", any(r["base"] == "发布" for r, _ in f), str(f))
    f = pr.find_sessions([(DAY, "电脑线 AI博主研究会话 08:10，之后没有答复")])
    check("认会话：「AI博主研究会话」模糊对上「AI博主研究与多维表格」", any(r["base"] == "AI博主研究与多维表格" for r, _ in f), str(f))
    f = pr.find_sessions([(DAY, "这个会话没写名字，由该会话找本人")])
    check("认会话：写了「该会话」却没有名字：认不出就是认不出，不乱对", f == [], str(f))
    f = pr.find_sessions([(DAY, "电脑 AI 等本人拍板：视频号 MFA；电脑线 10:30 的回复里提了视频号提交、抖音审核、小红书、B站发布")])
    check("认会话：「电脑线 10:30」对上当时回复、且回复内容和这条事相似的会话", any(r["base"] == "发布" and "10:30" in how for r, how in f), str(f))
    f = pr.find_sessions([(DAY, "电脑线 10:30，AI 在等；要换密码吗")])
    check("认会话：时刻对上了但回复内容和这条事毫不相干：不算", not any(r["base"] == "发布" for r, _ in f), str(f))
    f = pr.find_sessions([(DAY, "博主样本表要不要加来源列，多维表格里博主样本共 20 行")])
    check("认会话：关键词在近几天回复里找，相似度够高才留，写明只是线索", any(r["base"] == "AI博主研究与多维表格" and "关键词" in how for r, how in f), str(f))
    f = pr.find_sessions([(DAY, "今天天气不错")])
    check("认会话：不相干的文字什么也找不到", f == [], str(f))
    f = pr.find_sessions([(DAY, "20261018-002 的事"), ])
    check("认会话：文字里有事件单号时不再按关键词乱找（事件单已经是证据）", f == [], str(f))
    # 时刻在「电脑线」前后都认
    check("时刻：电脑线前后的时刻都认（09:24–09:32 电脑线、电脑线 11:39–12:27、21:14）",
          PB.clock_refs("09:24–09:32 电脑线 S05；由该会话找本人") == [("09", "32", ""), ("09", "24", "")] or sorted(PB.clock_refs("09:24–09:32 电脑线 S05")) == [("09", "24", ""), ("09", "32", "")])
    check("时刻：没有「电脑线」不取", PB.clock_refs("08:21 飞书推送，11:47 仍在登录页") == [])
    check("时刻：电脑线 11:39–12:27、21:14，由该会话", sorted(PB.clock_refs("电脑线 11:39–12:27、21:14，由该会话找本人")) == [("11", "39", ""), ("12", "27", ""), ("21", "14", "")])


def t_tail():
    pub, bsid, cx = setup_world()
    pr = PB.Prober(DAY, asof=epoch("13:00:00"))
    rec = [r for r in pr.sessions() if r["base"] == "发布"][0]
    e = pr.session_evidence(rec, "x")
    txt = e["text"]
    check("会话尾部：取到了，写明会话标题和工具", e["ok"] and "会话「发布」" in txt and "Claude" in txt, txt)
    check("会话尾部：最后 3 轮的最后一条 AI 回复（一轮 = 本人两次说话之间；这里是 09:30、10:30、12:00），中间的 11:10 不重复，更早的本人 09:00 不带", "09:30 AI" in txt and "10:30 AI" in txt and "12:00 AI" in txt and "11:10" not in txt and "09:00 本人" not in txt, txt)
    check("会话尾部：截到 asof（13:30 的回复不进）", "13:30 之后才有" not in txt, txt)
    check("会话尾部：本人在里面说的话也带上（11:00 再确认一下小红书）", "本人：再确认一下小红书" in txt, txt)
    check("会话尾部：长回复留头尾（结论在最后），不超长", "全部提交完成" in txt and len(txt) <= PB.SESSION_CHARS + 5, str(len(txt)))
    check("会话尾部：后面没有新动静的写明", "没有新的动静" in txt, txt)
    pr2 = PB.Prober(DAY)
    e2 = pr2.session_evidence(rec, "x")
    check("会话尾部：不设 asof 就取到最新（13:30 的回复在）", "13:30 之后才有" in e2["text"])
    brec = [r for r in pr.sessions() if r["base"] == "AI博主研究与多维表格"][0]
    eb = pr.session_evidence(brec, "x")
    check("会话尾部：停在向本人提问上、没回答：写明停在提问上和问题", "停在向本人提问上" in eb["text"] and "用 A 还是 B" in eb["text"], eb["text"])
    # 提问已回答
    sp = os.path.join(PB.CLAUDE_PROJECTS, "-proj", f"{bsid}.jsonl")
    rows = [json.loads(ln) for ln in open(sp, encoding="utf-8")]
    ask_id = [b["id"] for r in rows if r["type"] == "assistant" for b in r["message"]["content"] if b.get("type") == "tool_use"][0]
    jl(sp, rows + claude_rows([("08:20:00", "answer", ask_id), ("08:30:00", "ai", "好，按 A 做了")], bsid))
    eb = PB.Prober(DAY, asof=epoch("13:00:00")).session_evidence(brec, "x")
    check("会话尾部：提问回答了就不再写「停在提问上」", "停在向本人提问上" not in eb["text"] and "按 A 做了" in eb["text"], eb["text"])
    crec = [r for r in pr.sessions() if r["tool"] == "codex"][0]
    ec = pr.session_evidence(crec, "x")
    check("会话尾部：Codex 会话也能取（AI 回复、本人的话）", ec["ok"] and "v3 已导出" in ec["text"] and "可以，发布吧" in ec["text"] and "Codex" in ec["text"], ec["text"])
    ghost = {"tool": "claude", "title": "没有记录的会话", "base": "没有记录的会话", "sids": {"nope"}}
    eg = pr.session_evidence(ghost, "x")
    check("会话尾部：找不到记录文件：写「没取到」，不抛", (not eg["ok"]) and eg["text"].startswith("没取到"), str(eg))
    open(os.path.join(PB.CLAUDE_PROJECTS, "-proj", "cccc.jsonl"), "w").write("not json\n{\"type\":\"assistant\"\n")
    eg = pr.session_evidence({"tool": "claude", "title": "坏记录", "base": "坏记录", "sids": {"cccc"}}, "x")
    check("会话尾部：记录是坏的：不抛（写没找到文字回复或没取到）", eg["kind"] == "session" and isinstance(eg["text"], str))


# ---------------------------------------------------------------- 5. 本机配置、密钥
def t_config():
    setup_world()
    PB._sh = lambda cmd, timeout=6: "PID\tStatus\tLabel\n123\t0\tapp.dailypilot.full.skel-dispatch\n-\t0\tapp.dailypilot.full.pc-line-midday\n-\t0\tcom.apple.x\n"
    pr = PB.Prober(DAY)
    evs = pr.evidence_for([(DAY, "交给 AI：Claude Code 任务结束时语音提醒")])
    c = [e for e in evs if e["kind"] == "config"]
    check("本机配置：提到任务结束时语音提醒，列出钩子", len(c) == 1 and c[0]["ok"] and "Stop：tts_hook_stop.py（脚本在" in c[0]["text"], str(c))
    check("本机配置：只列文字里说到的事件（任务结束 → Stop），不带别的事件", "Notification" not in c[0]["text"], c[0]["text"])
    check("本机配置：最近一次 Stop 钩子实际执行的记录（从会话记录 stop_hook_summary 里取）", "最近一次 Stop 钩子实际执行" in c[0]["text"] and "tts_hook_stop.py（5.9 秒）" in c[0]["text"], c[0]["text"])
    evs = pr.evidence_for([(DAY, "装一个钩子")])
    c = [e for e in evs if e["kind"] == "config"][0]
    check("本机配置：没说哪类事件就全列，脚本不存在的标出来", "Notification：missing_hook.sh（脚本不存在）" in c["text"], c["text"])
    evs = pr.evidence_for([(DAY, "launchd 任务 app.dailypilot.full.skel-dispatch 和 app.dailypilot.full.nope 在不在")])
    c = [e for e in evs if e["kind"] == "config"][0]
    check("本机配置：launchd 里有的写已加载，没有的写没有这个任务", "app.dailypilot.full.skel-dispatch：已加载" in c["text"] and "app.dailypilot.full.nope：没有这个任务" in c["text"], c["text"])
    check("本机配置：和事项无关的文字不取配置", not [e for e in pr.evidence_for([(DAY, "缴电费")]) if e["kind"] == "config"])

    def boom(cmd, timeout=6):
        raise OSError("no launchctl")
    PB._sh = boom
    evs = PB.Prober(DAY).evidence_for([(DAY, "launchd 任务 app.dailypilot.full.x")])
    c = [e for e in evs if e["kind"] == "config"][0]
    check("本机配置：launchctl 取不到：写没取到，不抛，其他部分照常", "launchctl list 没取到" in c["text"])
    secret = PB.scrub("连接是 postgres://admin:Sup3rSecretPw@example.com/x ，另外 密码：Abc12345xyz 和 password=hunter2hunter2 、token: ghp_abcdefghijklmnop12345")
    check("隐去密钥：URL 里的密码、「密码：xxx」、password=xxx、token", all(x not in secret for x in ("Sup3rSecretPw", "Abc12345xyz", "hunter2hunter2", "ghp_abcdefghijklmnop12345")) and "〔已隐去〕" in secret, secret)
    check("隐去密钥：普通文字不动", PB.scrub("视频号已提交 10:29") == "视频号已提交 10:29")


# ---------------------------------------------------------------- 6. 失败不影响
def t_robust():
    setup_world()
    pr = PB.Prober(DAY, say=lambda m: None)

    def bad():
        raise RuntimeError("坏了")
    pr.sessions = bad
    evs = pr.evidence_for([(DAY, "电脑线发布 10:30，事件单 20261018-002")])
    check("出错：会话名单取不到时，整条事项取证不抛（事件单那部分可能已取到）", isinstance(evs, list))
    pr3 = PB.Prober(DAY, say=lambda m: None)
    pr3.ticket_evidence = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("坏了"))
    check("出错：事件单取证抛了也只吞掉、返回列表", pr3.evidence_for([(DAY, "20261018-002")]) == [])
    pr4 = PB.Prober(DAY)
    evs = pr4.evidence_for([(DAY, "回答电脑 AI：要不要提交")])
    check("没认出是哪个会话但文字是「回答电脑 AI」：写一条「没取到」说明，让研判知道没核对", len(evs) == 1 and not evs[0]["ok"] and "没有能认出是哪个会话" in evs[0]["text"], str(evs))
    check("普通事项（没触发取证）：没有任何证据", PB.Prober(DAY).evidence_for([(DAY, "买菜")]) == [])


# ---------------------------------------------------------------- 7. 进研判材料
class FakeWx:
    chats = []

    def chats_of(self, aliases):
        return []


class FakePeople:
    aliases = {}


class FakeCtx:
    day = DAY
    day_end = None
    comp = {"decisions": []}
    ledger = {"items": []}
    wx = FakeWx()
    people = FakePeople()

    def person_block(self, n):
        return ""

    def project_block(self, k):
        return ""


def t_material():
    setup_world()
    PB._sh = lambda cmd, timeout=6: ""
    pr = PB.Prober(DAY, asof=epoch("13:00:00"))
    a = mk("C1", text="视频号亲自登录", src="电脑线发布 10:30")
    b = mk("L1", "ledger", text="发布会话在等：小红书", ledger={"id": "L1", "text": "x", "status": "open", "since": "2026-10-19", "history": [{"day": "2026-10-20", "note": "电脑线发布会话 11:10"}]})
    c = mk("C2", text="买菜")
    for it in (a, b, c):
        it["evidence"] = pr.evidence_for(J.probe_parts(it, DAY))
        it["probe_keys"] = [e["key"] for e in it["evidence"] if e["ok"] and e["kind"] in ("ticket", "session")]
    check("材料：probe_parts 候选取文字+出处；账本取文字+每天的记录（带日期）", J.probe_parts(a, DAY) == [(DAY, "视频号亲自登录"), (DAY, "电脑线发布 10:30")]
          and J.probe_parts(b, DAY)[1] == (DAY, "电脑线发布会话 11:10"))
    check("材料：两条牵连同一个会话的事项取到同一份证据（key 相同）", a["evidence"] and b["evidence"] and a["evidence"][0]["key"] == b["evidence"][0]["key"], f"{a['evidence']} {b['evidence']}")
    gs = J.group_items([a, c, b])
    check("分组：牵连同一个会话的并一组，不相干的单独", [[x["id"] for x in g] for g in gs] == [["C1", "L1"], ["C2"]], str([[x["id"] for x in g] for g in gs]))
    md = J.group_md(FakeCtx(), [a, b], 1)
    check("材料：证据正文在该组末尾「核对证据」里，同一个会话只放一份", md.count("[E1] 会话「发布」（涉及：C1、L1") == 1 and "### 核对证据" in md and md.count("最近的来往") == 1, md[-1500:])
    check("材料：每条事项下面有一行「核对证据：[E1] …」", md.count("核对证据：[E1] 会话「发布」") == 2, md)
    check("材料：证据标题行里写了是怎么认出这个会话的", "文字里写了会话标题" in md.split("### 核对证据")[1])
    md_c = J.group_md(FakeCtx(), [c], 2)
    check("材料：没有证据的事项，材料里没有任何核对证据字样", "核对证据" not in md_c)
    # 取不到的
    d = mk("C3", text="回答电脑 AI：要不要提交")
    d["evidence"] = pr.evidence_for(J.probe_parts(d, DAY))
    md_d = J.group_md(FakeCtx(), [d], 3)
    check("材料：没取到的证据也列出来，事项下面标「（没取到）」", "（没取到）" in md_d and "没有能认出是哪个会话" in md_d, md_d)
    # 规则只放进有证据的包
    check("规则：probe_rules 读 prompts/judge_probe.md，有内容", "核对证据" in J.probe_rules() and "没取到" in J.probe_rules())
    check("提示词：rules_for_judge（extra）不含核对证据规则（规则放在有证据的包的材料开头）", "核对证据" not in J.rules_for_judge())
    pj = open(os.path.join(J.HERE, "prompts", "judge.md"), encoding="utf-8").read()
    check("judge.md：有「要本人在几个方案里选，方案写进待办正文」的规矩", "把每个方案的内容逐个写出来" in pj and "方案必须写在这儿" in pj)
    _rl = prconfig.path("paths.rules_learned")                 # 作者自己攒的规矩文件（个人数据，不在仓库里）：有才核对，没有就跳过
    if _rl and os.path.exists(_rl):
        check("rules_learned.md：本人 10-20 的这条规矩已经有", "各方案的内容直接写在页面那一条里" in open(_rl, encoding="utf-8").read())
    else:
        print("跳过 rules_learned.md 里本人 10-20 那条规矩的核对（没有这份个人数据文件）")


def t_norm():
    setup_world()
    it = mk("L1", "ledger", text="游客下载（事件单 20261018-002）选方案")
    it["evidence"] = [{"key": "ticket:20261018-002", "label": "事件单 20261018-002", "kind": "ticket", "ok": True, "text": "t"},
                      {"key": "session:claude:发布", "label": "会话「发布」", "kind": "session", "ok": False, "text": "没取到"}]
    pack = {"n": 1, "text": "事件单：本人点 B，已关单", "items": ["L1"]}
    res, miss = J.norm_pack({"items": [{"id": "L1", "stage": "已了结", "conclusion": "10-19 08:07 本人点 B，同日上线关单", "keep": "关掉", "keep_why": "已关单", "confidence": "高"}]}, pack, {"L1": it}, DAY)
    r = res["L1"]
    check("规整：研判结果里留下取了哪些证据（label、ok），不含正文", r.get("evidence") == [{"label": "事件单 20261018-002", "ok": True}, {"label": "会话「发布」", "ok": False}], str(r.get("evidence")))
    check("规整：挂到 05b 的字段（public）不带 evidence", "evidence" not in J.public(r))
    doc = {"day": DAY, "mode": "noon", "created": "x", "items": [r], "skipped": [], "failed_packs": []}
    md = J.render_md(doc)
    check("05a_研判.md：每条写核对证据和没取到的", "核对证据：事件单 20261018-002；会话「发布」（没取到）" in md, md)
    res, _ = J.norm_pack({"items": [{"id": "L1", "stage": "还剩"}]}, pack, {"L1": mk("L1", "ledger", text="x")}, DAY)
    check("规整：没有证据的事项，输出里没有 evidence 字段（和以前一样）", "evidence" not in res["L1"])
    # 靠核对证据判了结，把握不到高：降成低（attach 不强制折叠、不强制关账本），账本去留改成继续挂
    its = mk("L1", "ledger", text="某事")                 # 只有会话记录作证据
    its["evidence"] = [{"key": "session:claude:发布", "label": "会话「发布」", "kind": "session", "ok": True, "text": "s"}]
    res, _ = J.norm_pack({"items": [{"id": "L1", "stage": "已了结", "conclusion": "会话往下做了别的", "keep": "关掉", "keep_why": "好像办完了", "confidence": "中"}]}, pack, {"L1": its}, DAY)
    r = res["L1"]
    check("规整：只有会话记录作证据、判已了结、把握中 → 降成低，账本继续挂，留痕", r["confidence"] == "低" and r["keep"] == "继续挂" and r.get("close_suggested") is True and r.get("confidence_model") == "中", str(r))
    check("规整：降级的原话留在 05a，不挂到 05b（public 不带 confidence_model）", "confidence_model" not in J.public(r))
    check("规整：把握低的了结不会被 attach 强制关账本（keep 已不是关掉）", r["keep"] != "关掉")
    res, _ = J.norm_pack({"items": [{"id": "L1", "stage": "已了结", "conclusion": "关单", "keep": "关掉", "confidence": "高"}]}, pack, {"L1": it}, DAY)
    check("规整：有证据、把握高 → 原样，关掉", res["L1"]["confidence"] == "高" and res["L1"]["keep"] == "关掉" and "confidence_model" not in res["L1"], str(res["L1"]))
    itt = mk("L4", "ledger", text="游客下载（事件单 20261018-002）")      # 事件单、本机配置取到了：是现成的状态，中的了结不降级
    itt["evidence"] = [{"key": "ticket:x", "label": "事件单 x", "kind": "ticket", "ok": True, "text": "t"}, {"key": "session:claude:发布", "label": "会话「发布」", "kind": "session", "ok": True, "text": "s"}]
    res, _ = J.norm_pack({"items": [{"id": "L4", "stage": "已了结", "conclusion": "关单", "keep": "关掉", "confidence": "中"}]}, {"n": 1, "text": "x", "items": ["L4"]}, {"L4": itt}, DAY)
    check("规整：事件单取到了 → 中的了结不降级，账本照关", res["L4"]["confidence"] == "中" and res["L4"]["keep"] == "关掉", str(res["L4"]))
    itt["evidence"] = [{"key": "config", "label": "本机配置", "kind": "config", "ok": True, "text": "hooks"}]
    res, _ = J.norm_pack({"items": [{"id": "L4", "stage": "已了结", "conclusion": "钩子在", "keep": "关掉", "confidence": "中"}]}, {"n": 1, "text": "x", "items": ["L4"]}, {"L4": itt}, DAY)
    check("规整：本机配置取到了 → 中的了结不降级", res["L4"]["confidence"] == "中" and "confidence_model" not in res["L4"], str(res["L4"]))
    itt["evidence"] = [{"key": "ticket:x", "label": "事件单 x", "kind": "ticket", "ok": False, "text": "没取到"}, {"key": "session:claude:发布", "label": "会话「发布」", "kind": "session", "ok": True, "text": "s"}]
    res, _ = J.norm_pack({"items": [{"id": "L4", "stage": "该关", "conclusion": "会话说了", "keep": "关掉", "confidence": "中"}]}, {"n": 1, "text": "x", "items": ["L4"]}, {"L4": itt}, DAY)
    check("规整：事件单没取到、只有会话 → 中的了结降成低", res["L4"]["confidence"] == "低" and res["L4"]["keep"] == "继续挂", str(res["L4"]))
    it2 = mk("L2", "ledger", text="别的事")           # 没有证据的事项：中的了结按原有规矩，不降级
    res, _ = J.norm_pack({"items": [{"id": "L2", "stage": "已了结", "conclusion": "办完", "keep": "关掉", "confidence": "中"}]}, {"n": 1, "text": "x", "items": ["L2"]}, {"L2": it2}, DAY)
    check("规整：没有证据的事项，中的了结不降级（原有逻辑不变）", res["L2"]["confidence"] == "中" and res["L2"]["keep"] == "关掉", str(res["L2"]))
    itc = mk("C3", "todo", text="某事")
    itc["evidence"] = its["evidence"]
    res, _ = J.norm_pack({"items": [{"id": "C3", "stage": "已了结", "conclusion": "会话说做完了", "confidence": "中"}]}, {"n": 1, "text": "x", "items": ["C3"]}, {"C3": itc}, DAY)
    check("规整：候选待办只有会话记录作证据、判了结、把握中 → 降成低，没有 keep 字段", res["C3"]["confidence"] == "低" and "keep" not in res["C3"], str(res["C3"]))


def main():
    for name, fn in (("开关", t_switch), ("跳过规则", t_skip), ("事件单", t_ticket), ("认会话", t_sessions), ("会话尾部", t_tail), ("本机配置和密钥", t_config),
                     ("失败不影响", t_robust), ("进材料", t_material), ("规整和留痕", t_norm)):
        print(f"--- {name}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{name}：没有异常", False, f"{type(e).__name__}: {e}")
    print()
    print("全部通过" if not FAILS else f"失败 {len(FAILS)} 条：{FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
