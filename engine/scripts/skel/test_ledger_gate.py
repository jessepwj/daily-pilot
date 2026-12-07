"""test_ledger_gate：核对 2026-10-20 加的「账本建条的源头」把关（skel/ledger_gate.py，计划第 13 节）。
  一、认得出三类：交给 AI / AI 等本人（含「由该会话找本人」）/ AI 答应要做；本人自己的待办、普通等对方不归它管
  二、缺原话（或缺时刻、缺出处）不建，待办折叠、杂项留一行提示；涉及钱 / 承诺 / 账号的 AI 等本人不替本人藏起来
  三、只建本人明确交代的：自言自语、语音助手、外放、只是打算、出处写着没确认、原话里看不出是对 AI 说的，都不建
  四、查重：账本里挂着的、最近关掉的同一件事并进去不新建；这一轮里重复的不建；老的（超过 14 天）要更像才算
  五、已办不建：研判已了结、本机钩子已配好 → 建成已办（证据写进 history），待办折叠；原话其实已经发给电脑上的会话 → 不建
  六、AI 等本人没经研判核对又不涉及钱的不建；AI 自己答应的记成 AI 欠本人的事（waiting、who=AI（会话）、不放到本人面前）
  七、建出来的条目带出处 origin；没有 gate 的 05b、开关关着，plan_update 和以前一样；norm_edit 不丢 gate
  八、learn.add_tasks：账本里已有同一件事不新建（在那条上记一笔）；带原话记 origin
  九、understand.ledger_gate 包装：出错 05b 照旧；提示词里写了规矩
不读硬盘上的真数据、不调模型。
  cd scripts && python3 -m skel.test_ledger_gate
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import copy
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="skel-ledger-gate-test-")
os.environ.setdefault("PHONE_ID", "main")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
from skel import edit as E  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_gate as G  # noqa: E402
from skel import judge_probe as PB  # noqa: E402

DAY = "2026-10-20"
PDIR = os.path.join(SCRIPTS, "skel", "prompts")


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def todo(text, src, quote, kind="待办", who="本人", show=True, status="未办", judge=None, **kw):
    d = {"text": text, "thread": "T1", "who": who, "when": "", "kind": kind, "src": src, "quote": quote, "ids": [], "show": show, "fold_reason": "", "status": status, "ledger_id": ""}
    if judge:
        d["judge"] = judge
    d.update(kw)
    return d


def led(text, note="", show=False, **kw):
    d = {"ledger_id": "", "text": text, "who": "本人", "status": "open", "change": "new", "note": note, "show": show}
    d.update(kw)
    return d


def mk(todos=None, ledger=None, misc=None):
    return E.norm_edit({"headline": "x", "threads": [{"id": "T1", "title": "某件事", "level": "minor"}], "decisions": [], "todos": todos or [], "questions": [],
                        "ledger": ledger or [], "people": [], "misc": misc or []})


def exact(q):
    return {"status": "exact", "where": "手机文字稿", "at": "14:05:12"}


def vet(ed, ledger=None, **kw):
    kw.setdefault("check_quote", exact)
    led0 = ledger or {"version": 1, "items": []}
    rep = G.vet(ed, led0, DAY, "night", **kw)
    new, ch = L.plan_update(led0, ed, DAY, "night")
    return rep, new, ch


class FakeProber:
    """假的 Prober：认会话、算相关度，不读硬盘上的会话记录。"""

    def __init__(self, title="某调研会话", rel=0):
        self.title, self.rel = title, rel

    def find_sessions(self, texts):
        return [({"tool": "claude", "title": self.title, "base": self.title, "sids": {"s1"}}, "文字里写了会话标题")] if self.title else []

    def relevance(self, a, b):
        return self.rel


HAND_SRC, HAND_Q = "录音 14:05:12（车上）", "回头让 AI 查一下这个报价是不是合理"
HAND_T = "交给 AI：查一下这个报价是不是合理，再回复本人"


def main():
    # ============================================================ 一、认得出三类
    def cand(text, kind="待办", who="本人", src="", note="", fold=""):
        return G.build_cand("todo", {"text": text, "kind": kind, "who": who, "src": src, "quote": "", "fold_reason": fold, "show": True, "status": "未办"}, None) | {"note": note}
    check("认类：「交给 AI：…」是 handoff", G.classify(cand("交给 AI：整理流程改成每两小时一遍")) == "handoff")
    check("认类：电脑线里 AI 在等本人拍板（kind=等本人）是 ai_wait；「由该会话找本人」也是", G.classify(cand("某游戏试跑用哪个号", "等本人", src="电脑线 某会话 12:27")) == "ai_wait"
          and G.classify(cand("要不要提交", note="由该会话找本人")) == "ai_wait")
    check("认类：AI 答应要做（等对方 + who 是 AI）是 ai_promise", G.classify(cand("复验结果出来会告诉本人", "等对方", who="AI（某会话）")) == "ai_promise"
          and G.classify(cand("AI 答应：加固做完后告诉本人")) == "ai_promise")
    check("认类：本人自己的待办、对真人的等对方不归它管", G.classify(cand("回复刘某的报价")) == "" and G.classify(cand("等何某回消息", "等对方", who="何某")) == ""
          and G.classify(cand("张某等本人回电话", "等本人", src="微信 张某 10:03")) == "")

    # ============================================================ 二、缺原话不建
    ed = mk([todo("交给 AI：整理流程梳理齐全后改成每两小时整理一遍", "录音 23:22:48（车上）", "")],
            [led("交给 AI：整理流程梳理齐全后改成每两小时整理一遍", "录音 23:22:48")])
    rep, new, ch = vet(ed)
    check("缺原话：handoff 不建条目，gate=skip，原因写缺原话", not new["items"] and ed["ledger"][0]["gate"]["action"] == "skip" and "缺原话" in ed["ledger"][0]["gate"]["why"], json.dumps(ed["ledger"][0], ensure_ascii=False))
    check("缺原话：待办折叠（fold_reason 写原因）、杂项留一行提示", ed["todos"][0]["show"] is False and "未建账本条目" in ed["todos"][0]["fold_reason"]
          and any("疑似「交给 AI」" in m and "缺原话" in m for m in ed["misc"]), str(ed["misc"]))
    check("缺原话：变更列表里是 skip，不是 add", any(c["op"] == "skip" for c in ch) and not any(c["op"] == "add" for c in ch), str(ch))

    lump = "电脑上 AI 还在等本人拍板的几项：视频标签栏是否打码；弹窗文案去留"
    ed = mk([todo(lump, "电脑线 11:39–12:27（S04）、21:14（S17）", "", kind="等本人")], [led(lump, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed)
    check("缺原话：几个会话并成一条、没有原话的「AI 等本人」不建，待办折叠", not new["items"] and ed["todos"][0]["show"] is False and rep["counts"].get("skip") == 1, str(rep))
    stake = "AI 在等本人拍板：数据库密码是否轮换（账号凭证）"
    ed = mk([todo(stake, "电脑线 17:00（S09）", "", kind="等本人")], [led(stake, "电脑线")])
    rep, new, ch = vet(ed)
    check("缺原话但涉及账号凭证：不建条目，但待办不折叠（不替本人藏起来）、不留杂项提示", not new["items"] and ed["todos"][0]["show"] is True and not ed["misc"], str(ed["todos"][0]))

    ed = mk([todo(HAND_T, "录音", HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed)
    check("缺时刻：出处里没有时刻也不建", not new["items"] and "时刻" in ed["ledger"][0]["gate"]["why"], ed["ledger"][0]["gate"]["why"])
    ed = mk([todo(HAND_T, HAND_SRC, "让 AI")], [led(HAND_T)])
    rep, new, ch = vet(ed)
    check("原话太短（规整后不到 6 个字）当没有原话", not new["items"] and "原话" in ed["ledger"][0]["gate"]["why"])
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, check_quote=lambda q: {"status": "missing", "where": None})
    check("原话在原文里找不到：不建", not new["items"] and "找不到" in ed["ledger"][0]["gate"]["why"])
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, check_quote=lambda q: {"status": "partial", "where": "手机文字稿"})
    check("原话只找到大半：照建，origin 记下 quote_status=partial", len(new["items"]) == 1 and new["items"][0]["origin"]["quote_status"] == "partial")

    # ============================================================ 三、只建本人明确交代的
    cases = [("自言自语", todo("交给 AI：给 Claude Code 设一个任务结束就有语音提醒的钩子", "录音 21:13:31（本人自言自语）", "让 AI 设一个结束之后有个语音提醒"), "自言自语"),
             ("对语音助手", todo(HAND_T, "录音 10:06:54（对手机语音助手说的）", HAND_Q), "语音助手"),
             ("外放", todo(HAND_T, "录音 20:10:00（外放的短视频）", HAND_Q), "外放"),
             ("只是打算", todo("交给 AI：整理流程改成每两小时整理一遍。这是打算，不是已定", "录音 23:22:48", "回头让 AI 两个小时整理一遍"), "打算"),
             ("没确认", todo("交给 AI：整理时能用便宜的模型就用便宜的（09:48 一句话是否本人所说，要本人确认）", "录音 09:48:12", "让 AI 用最便宜的模型"), "没确认"),
             ("没有对象", todo("交给 AI：以后剪辑文案别写得宽泛夸张", "录音 10:06:54", "以后剪辑视频的文案别写得宽泛夸张"), "对 AI")]
    for name, t, word in cases:
        ed = mk([t], [led(t["text"])])
        rep, new, ch = vet(ed)
        check(f"不是本人明确交代的（{name}）：不建，待办折叠，杂项留提示", not new["items"] and ed["ledger"][0]["gate"]["action"] == "skip" and word in ed["ledger"][0]["gate"]["why"]
              and ed["todos"][0]["show"] is False and ed["misc"], json.dumps(ed["ledger"][0].get("gate"), ensure_ascii=False))
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q, status="待确认", show=False)], [])
    rep, new, ch = vet(ed)
    check("待确认的 handoff（脚本补的那条路）也不建：之前 10-16、10-17 的两条就是这么建出来的", not new["items"] and ed["todos"][0]["gate"]["action"] == "skip")

    # 正常建
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T, "本人 14:05 口头交代")])
    rep, new, ch = vet(ed)
    it = new["items"][0] if new["items"] else {}
    o = it.get("origin") or {}
    check("正常的 handoff：建条，kind=交给 AI，origin 记原话、时刻、哪条线、谁说的、核对结果",
          len(new["items"]) == 1 and it["kind"] == "交给 AI" and o.get("quote") == HAND_Q and o.get("at") == "14:05:12" and o.get("where") == "录音" and o.get("by") == "本人"
          and o.get("quote_status") == "exact" and o.get("day") == DAY, json.dumps(it, ensure_ascii=False))
    check("正常的 handoff：history 第一行带上出处；变更列表是 add 并带 gate=create", "出处：录音 14:05:12" in it["history"][0]["note"] and any(c["op"] == "add" and c.get("gate") == "create" for c in ch), str(ch))
    check("正常的 handoff：待办照常放出", ed["todos"][0]["show"] is True)
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q, show=True)], [])
    rep, new, ch = vet(ed)
    check("edit 没给账本条目、放出的待办脚本补一条时，也走把关并记出处", len(new["items"]) == 1 and new["items"][0]["origin"]["quote"] == HAND_Q)

    # ============================================================ 四、查重
    base = {"version": 1, "items": [{"id": "L20261019-17", "text": "查一下那个报价合不合理", "who": "本人", "since": "2026-10-19", "status": "open", "thread": "", "last_reported": "", "last_checked": "",
                                     "history": [{"day": "2026-10-19", "mode": "night", "change": "new", "note": "", "status": "open"}]}]}
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, copy.deepcopy(base))
    ex = new["items"][0]
    check("查重：账本里挂着同一件事 → merge，不新建，在那条上记一笔（带出处），状态不动", len(new["items"]) == 1 and ed["ledger"][0]["gate"]["action"] == "merge" and ed["ledger"][0]["gate"]["into"] == "L20261019-17"
          and ex["status"] == "open" and len(ex["history"]) == 2 and "同一件事" in ex["history"][-1]["note"] and "录音 14:05:12" in ex["history"][-1]["note"], json.dumps(ex, ensure_ascii=False))
    check("查重：挂着的同一件事，待办不折叠（照 edit 的判断放不放）", ed["todos"][0]["show"] is True)
    near = copy.deepcopy(base)
    near["items"][0]["text"] = "交给 AI：回头查一下这个报价是不是合理"
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, near)
    check("查重：文字几乎一样（相似度 ≥ 0.75）的，plan_update 原有的合并先拦下，不经过把关，也不新建", len(new["items"]) == 1 and "gate" not in ed["ledger"][0])
    closed = copy.deepcopy(base)
    closed["items"][0].update(status="done", closed="2026-10-18")
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, closed)
    check("查重：最近刚关掉（办了）的同一件事 → merge，不重开，待办折叠成已办", len(new["items"]) == 1 and new["items"][0]["status"] == "done" and ed["todos"][0]["show"] is False
          and "已办" in ed["todos"][0]["fold_reason"] and ed["todos"][0]["status"] == "已办", json.dumps(ed["todos"][0], ensure_ascii=False))
    old = copy.deepcopy(base)
    old["items"][0].update(status="done", closed="2026-09-01", text="交给 AI：回头查一下这个报价")
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, old)
    check("查重：一个多月前关掉的、文字只是有点像，不算同一件事 → 照建", len(new["items"]) == 2 and ed["ledger"][0]["gate"]["action"] == "create", str(ed["ledger"][0].get("gate")))
    byq = copy.deepcopy(base)
    byq["items"][0].update(text="完全不同的写法", origin={"quote": HAND_Q, "at": "09:00", "where": "录音", "by": "本人"})
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, byq)
    check("查重：原话和已有条目的出处原话一样，文字再不像也是同一件事", ed["ledger"][0]["gate"]["action"] == "merge" and len(new["items"]) == 1)
    t2 = "交给 AI：帮忙核实报价是否合理再回复本人"
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q), todo(t2, "录音 14:06:00", "你也帮我查一下这个报价合不合理")], [led(HAND_T), led(t2)])
    rep, new, ch = vet(ed)
    check("查重：这一轮里同一件事写了两条，只建第一条，第二条不建也不留杂项提示", len(new["items"]) == 1 and ed["ledger"][1]["gate"]["action"] == "skip" and "这一轮里" in ed["ledger"][1]["gate"]["why"] and not ed["misc"], str(ed["misc"]))
    different = copy.deepcopy(base)
    different["items"][0]["text"] = "给何某发微信问进展"
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed, different)
    check("查重：不是同一件事的不会被并", len(new["items"]) == 2)

    # ============================================================ 五、已办不建
    jd = {"id": "C3", "stage": "已了结", "confidence": "高", "conclusion": "9 月 28 日起 Stop 钩子已配好，今天 14:43 还在响"}
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q, judge=jd)], [led(HAND_T)])
    rep, new, ch = vet(ed)
    it = new["items"][0] if new["items"] else {}
    check("已办：研判已了结（把握不低）→ 建成已办，closed 记这天，证据写进 history，不放到本人面前",
          len(new["items"]) == 1 and it["status"] == "done" and it["closed"] == DAY and it["last_reported"] == "" and "Stop 钩子已配好" in it["history"][0]["note"] and it["history"][0]["status"] == "done"
          and ed["todos"][0]["show"] is False and ed["todos"][0]["status"] == "已办", json.dumps(it, ensure_ascii=False))
    check("已办：建成已办的条目不再算挂着的，但算最近关掉的（edit 下次看到同一件事别再列）", not L.open_items(new, DAY) and L.recent_closed(new, DAY))
    jd_low = dict(jd, confidence="低")
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q, judge=jd_low)], [led(HAND_T)])
    rep, new, ch = vet(ed)
    check("已办：研判把握低不算（照建）", new["items"][0]["status"] == "open")

    hook_dir = os.path.join(TMP, "hooks")
    os.makedirs(hook_dir, exist_ok=True)
    script = os.path.join(hook_dir, "tts_hook_stop.py")
    open(script, "w").write("print('x')\n")
    git_script = os.path.join(hook_dir, "git_sync.py")
    open(git_script, "w").write("print('x')\n")
    sf = os.path.join(TMP, "settings.json")
    json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f'python3 "{script}"'}]}], "Notification": [{"hooks": [{"type": "command", "command": f"python3 {git_script}"}]}]}}, open(sf, "w"))
    HOOK_T = "交给 AI：给 Claude Code 设一个任务结束时的语音提醒钩子"
    HOOK_Q = "让 AI 设一个任务结束之后有个语音提醒"
    ed = mk([todo(HOOK_T, "录音 21:13:31", HOOK_Q)], [led(HOOK_T)])
    rep, new, ch = vet(ed, settings_files=[sf])
    it = new["items"][0] if new["items"] else {}
    check("已办：本机 Stop 钩子已配好（脚本在、名字对得上语音提醒）→ 建成已办并写明证据", it.get("status") == "done" and "Stop 钩子已配置" in it["history"][0]["note"] and "tts_hook_stop.py" in it["history"][0]["note"], json.dumps(it, ensure_ascii=False))
    os.remove(script)
    ed = mk([todo(HOOK_T, "录音 21:13:31", HOOK_Q)], [led(HOOK_T)])
    rep, new, ch = vet(ed, settings_files=[sf])
    check("已办：钩子脚本不在了不算已配好 → 照建", new["items"][0]["status"] == "open")
    open(script, "w").write("print('x')\n")
    json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"python3 {git_script}"}]}]}}, open(sf, "w"))
    ed = mk([todo(HOOK_T, "录音 21:13:31", HOOK_Q)], [led(HOOK_T)])
    rep, new, ch = vet(ed, settings_files=[sf])
    check("已办：Stop 事件上有钩子、但名字对不上「语音提醒」（是 git 同步）→ 不算已配好，照建", new["items"][0]["status"] == "open")
    check("hook_done：说的不是钩子 → (None, '')", G.hook_done("交给 AI：查一下这个报价", [sf]) == (None, ""))

    # 原话其实是发给电脑上的会话的
    pc = os.path.join(TMP, "pcraw")
    os.makedirs(os.path.join(pc, DAY), exist_ok=True)
    base_ts = G.epoch_of(DAY, "14:05:12")
    with open(os.path.join(pc, DAY, "human.jsonl"), "w") as f:
        f.write(json.dumps({"ts": base_ts + 120, "session_id": "s9", "text": "帮我查一下这个报价是不是合理"}, ensure_ascii=False) + "\n")
    old_pc = PB.pc_raw
    PB.pc_raw = lambda: pc
    try:
        ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
        rep, new, ch = vet(ed, prober=FakeProber(rel=9))
        check("已经交出去了：原话前后十分钟本人在电脑上对会话说过相关的话 → 不建", not new["items"] and "已经交出去" in ed["ledger"][0]["gate"]["why"], str(ed["ledger"][0].get("gate")))
        ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
        rep, new, ch = vet(ed, prober=FakeProber(rel=1))
        check("已经交出去：相关度不够的话不算 → 照建", len(new["items"]) == 1)
    finally:
        PB.pc_raw = old_pc

    # ============================================================ 六、AI 等本人 / AI 答应
    W_Q = "用哪个号、怎么测得你点头"
    W_T = "实机试跑用哪个小号、怎么测，AI 在等本人点头（涉及封号）"
    ed = mk([todo(W_T, "电脑线 某调研会话 12:27", W_Q, kind="等本人", show=False)], [led(W_T, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed, prober=FakeProber("某调研会话"))
    it = new["items"][0] if new["items"] else {}
    check("AI 等本人（涉及封号 / 账号，没经研判）：照建，origin 记会话名和 AI 的原话，by=AI，checks 写明没经研判核对",
          len(it) and it["kind"] == "等本人" and it["origin"]["session"] == "某调研会话" and it["origin"]["by"] == "AI" and it["origin"]["quote"] == W_Q and any("没经研判" in x for x in it["origin"]["checks"]), json.dumps(it, ensure_ascii=False))
    W2 = "视频标签栏是否打码、AI 在等本人拍板"
    ed = mk([todo(W2, "电脑线 发布 21:14", "画面里的浏览器标签栏能看到内部系统名", kind="等本人", show=False)], [led(W2, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed, prober=FakeProber("发布"))
    check("AI 等本人（不涉及钱 / 承诺 / 账号，没经研判，edit 也折叠了）：不建，该会话自己会找本人", not new["items"] and "自己会找本人" in ed["ledger"][0]["gate"]["why"], str(ed["ledger"][0].get("gate")))
    ed = mk([todo(W2, "电脑线 发布 21:14", "画面里的浏览器标签栏能看到内部系统名", kind="等本人", show=True)], [led(W2, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed, prober=FakeProber("发布"))
    check("AI 等本人（没经研判、不涉及钱，但 edit 放出给本人了）：照建，checks 写明没经研判核对；待办不动", len(new["items"]) == 1 and new["items"][0]["origin"]["checks"] and ed["todos"][0]["show"] is True)
    ed = mk([todo(W2, "电脑线 发布 21:14", "画面里的浏览器标签栏能看到内部系统名", kind="等本人", show=False, judge={"id": "C0", "stage": "还剩", "confidence": "中", "remaining": "AI 在等本人拍板是否打码"})],
            [led(W2, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed, prober=FakeProber("发布"))
    check("AI 等本人（研判核对过、还剩）：建，origin.session 是认出的会话", len(new["items"]) == 1 and new["items"][0]["origin"]["session"] == "发布")
    ed = mk([todo(W2, "电脑线 发布 21:14", "画面里的浏览器标签栏能看到内部系统名", kind="等本人", show=False, judge={"id": "C0", "stage": "已了结", "confidence": "高", "conclusion": "本人 21:30 在该会话答了：不用打码"})],
            [led(W2, "电脑线，由该会话找本人")])
    rep, new, ch = vet(ed, prober=FakeProber("发布"))
    check("AI 等本人（研判说本人已经答了）：建成已办", len(new["items"]) == 1 and new["items"][0]["status"] == "done")

    P_T = "AI 答应加固做完后真机复验并告诉本人结果"
    ed = mk([todo(P_T, "电脑线 个人记录整理 18:56", "加固这轮做完、真机复验过以后，我再告诉你结果", kind="等对方", who="AI", show=True)], [led(P_T, "电脑线")])
    rep, new, ch = vet(ed, prober=FakeProber("个人记录整理"))
    it = new["items"][0] if new["items"] else {}
    check("AI 自己答应的：记成 AI 欠本人的事（kind=AI承诺、waiting、who=AI（会话）、text 以「AI 答应」开头），不放到本人面前",
          len(it) and it["kind"] == "AI承诺" and it["status"] == "waiting" and it["who"] == "AI（个人记录整理）" and it["text"].startswith("AI 答应") and it["last_reported"] == "", json.dumps(it, ensure_ascii=False))
    check("AI 自己答应的：待办 kind 改成等对方、who 是 AI 会话，不是本人要做的", ed["todos"][0]["kind"] == "等对方" and ed["todos"][0]["who"] == "AI（个人记录整理）")
    check("AI 自己答应的：不在「挂着的事」里当成本人的待办之外也能被 edit 看到（open_items 含 waiting）", any(x["id"] == it["id"] for x in L.open_items(new, DAY)))

    # 提示词要求 AI 自己的承诺写 kind=等对方、who=会话名（不带 AI 字样）：出处是电脑线就认作 ai_promise；对方是真人（微信、录音）的等对方不归把关管
    P2_T = "到点把拍照间隔阈值统一，备份、跑测试、回执"
    ed = mk([todo(P2_T, "电脑线 个人记录·手机眼镜线 11:39", "到点做整理线定的阈值统一，和 DAY_START 改 07:00。", kind="等对方", who="个人记录·手机眼镜线", show=False)],
            [dict(led(P2_T, ""), kind="等对方", who="个人记录·手机眼镜线", src="电脑线 个人记录·手机眼镜线 11:39", quote="到点做整理线定的阈值统一，和 DAY_START 改 07:00。")])
    rep, new, ch = vet(ed, prober=FakeProber("个人记录·手机眼镜线"))
    it = new["items"][0] if new["items"] else {}
    check("AI 的承诺（等对方、who 写会话名、出处电脑线）：认作 ai_promise，记成 AI 欠本人的事并带 origin",
          rep["counts"] == {"promise": 1} and it.get("kind") == "AI承诺" and it.get("who") == "AI（个人记录·手机眼镜线）" and it.get("origin", {}).get("quote_status") == "exact" and it["origin"]["at"] == "11:39", json.dumps(rep["counts"]) + json.dumps(it, ensure_ascii=False)[:300])
    ed = mk([todo("备好两位师兄的联系方式，客户选定后拉人", "录音 16:42:33", "确定哪一个我就给你拉哪个师兄嘛", kind="等对方", who="老陈", show=False)],
            [dict(led("备好两位师兄的联系方式，客户选定后拉人", ""), kind="等对方", who="老陈")])
    rep, new, ch = vet(ed)
    check("真人答应的等对方（录音、who 是人名）不归把关管：照旧建、没有 gate", rep["candidates"] == 0 and len(new["items"]) == 1 and "origin" not in new["items"][0])

    # ============================================================ 七、没有 gate / 开关
    ed = mk([todo(HAND_T, HAND_SRC, "")], [led(HAND_T)])
    new0, ch0 = L.plan_update({"version": 1, "items": []}, ed, DAY, "night")
    check("没有 gate 的 05b：plan_update 和以前一样（缺原话的也建，不加 origin、kind）", len(new0["items"]) == 1 and "origin" not in new0["items"][0] and "kind" not in new0["items"][0])
    old_f, old_env = G.FEATURES, os.environ.get("LEDGER_GATE")
    try:
        os.environ.pop("LEDGER_GATE", None)
        G.FEATURES = os.path.join(TMP, "no-such.json")
        check("开关：没有键、没有环境变量 = 开", G.gate_on() is True)
        json.dump({"ledger_gate": False}, open(os.path.join(TMP, "f.json"), "w"))
        G.FEATURES = os.path.join(TMP, "f.json")
        check("开关：features.json 写 ledger_gate=false 关", G.gate_on() is False)
        os.environ["LEDGER_GATE"] = "0"
        json.dump({"ledger_gate": True}, open(os.path.join(TMP, "f.json"), "w"))
        check("开关：环境变量 LEDGER_GATE=0 优先关", G.gate_on() is False)
    finally:
        G.FEATURES = old_f
        if old_env is None:
            os.environ.pop("LEDGER_GATE", None)
        else:
            os.environ["LEDGER_GATE"] = old_env
    ed = mk([todo(HAND_T, HAND_SRC, "")], [led(HAND_T)])
    G.vet(ed, {"version": 1, "items": []}, DAY, "night", check_quote=exact)
    ed2 = E.norm_edit(json.loads(json.dumps(ed)))
    edt = mk([todo(HAND_T, HAND_SRC, "", status="待确认", show=False)], [])
    G.vet(edt, {"version": 1, "items": []}, DAY, "night", check_quote=exact)
    edt2 = E.norm_edit(json.loads(json.dumps(edt)))
    check("norm_edit 不丢 gate（publish 是读 05b 再 norm_edit 的）：ledger 条目和待办（脚本补的那条路）都是", ed2["ledger"][0].get("gate", {}).get("action") == "skip" and edt2["todos"][0].get("gate", {}).get("action") == "skip", str(ed2["ledger"][0]))
    ed3 = E.norm_edit({"ledger": [{"text": "x", "kind": "交给 AI", "src": "录音 14:05", "quote": "q"}]})
    check("norm_edit 带过 ledger 条目的 kind、src、quote；没写的就没有这几个键", ed3["ledger"][0].get("kind") == "交给 AI" and ed3["ledger"][0]["quote"] == "q"
          and not {"kind", "src", "quote"} & set(E.norm_edit({"ledger": [{"text": "x"}]})["ledger"][0]))
    # 重跑：旧 gate 先清掉
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    G.vet(ed, {"version": 1, "items": []}, DAY, "night", check_quote=lambda q: {"status": "missing"})
    G.vet(ed, {"version": 1, "items": []}, DAY, "night", check_quote=exact)
    check("重跑 vet：旧的 gate 先清掉（第二次的结果为准）", ed["ledger"][0]["gate"]["action"] == "create")
    # 把关出错：这一条照旧
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep = G.vet(ed, {"version": 1, "items": []}, DAY, "night", check_quote=lambda q: (_ for _ in ()).throw(RuntimeError("boom")))
    check("原话核对函数出错：当没核对（unchecked）继续往下，不抛", ed["ledger"][0]["gate"]["action"] == "create" and ed["ledger"][0]["gate"]["origin"]["quote_status"] == "unchecked")

    # ============================================================ 八、learn.add_tasks
    led0 = {"version": 1, "items": [{"id": "L20261019-16", "text": "交给 AI：Claude Code 任务结束时语音提醒", "who": "本人", "since": "2026-10-19", "status": "done", "closed": "2026-10-20", "thread": "", "last_reported": "",
                                     "last_checked": "", "history": [{"day": "2026-10-19", "mode": "night", "change": "new", "note": "", "status": "open"}]}]}
    new, added = L.add_tasks(led0, [{"text": "查 Claude Code 任务结束时语音提醒是否已经做了；没做就做，做了就不用管", "owner": "AI", "kind": "待办", "day": "2026-10-20", "source": "web-1792478148004",
                                     "quote": "这个东西应该已经做了对吧", "quote_ok": True}])
    check("add_tasks：账本里已有同一件事（最近关掉的，文字相似 0.64）不新建，在那条上记一笔（带原话）", not added and len(new["items"]) == 1 and new["items"][0]["history"][-1]["change"] == "note"
          and "没有新建" in new["items"][0]["history"][-1]["note"] and "这个东西应该已经做了" in new["items"][0]["history"][-1]["note"] and new["items"][0]["status"] == "done", json.dumps(new["items"][0], ensure_ascii=False))
    new2, _ = L.add_tasks(new, [{"text": "查 Claude Code 任务结束时语音提醒是否已经做了；没做就做，做了就不用管", "owner": "AI", "day": "2026-10-20", "source": "web-1792478148004"}], in_place=False)
    check("add_tasks：同一条反馈不重复记", len(new2["items"][0]["history"]) == len(new["items"][0]["history"]))
    new3, added3 = L.add_tasks({"version": 1, "items": []}, [{"text": "下周一提醒我问进展", "owner": "本人", "day": "2026-10-20", "source": "om_1", "quote": "下周一提醒我问进展", "quote_ok": True},
                                                          {"text": "考虑买 Mac mini", "day": "2026-10-20", "source": "om_1"}])
    check("add_tasks：带原话的记 origin（quote、反馈、quote_status）；模型没给原话的 quote 空、来源记那条反馈，没有来源也没原话的不加 origin",
          added3[0]["origin"]["quote"] == "下周一提醒我问进展" and added3[0]["origin"]["where"] == "反馈" and added3[0]["origin"]["quote_status"] == "exact"
          and added3[1]["origin"] == {"quote": "", "at": "2026-10-20", "where": "反馈", "by": "本人", "source": "om_1", "day": "2026-10-20", "quote_status": "none", "checks": []}
          and "origin" not in L.add_tasks({"version": 1, "items": []}, [{"text": "没来源的待办", "day": "2026-10-20"}])[1][0])
    check("prompt_text：origin 里没有原话的（反馈来源）不写「出处」", "出处" not in L.prompt_text(L.open_items(new3, "2026-10-20"), "2026-10-20") or "下周一提醒我问进展" in L.prompt_text(L.open_items(new3, "2026-10-20"), "2026-10-20"))
    check("high_stake：Sub2API 这种产品名不算涉及账号（不像 judge.OWNER_RE 把 API 当关键词），封号 / 密码 / 转账算", not G.high_stake("视频标签栏露出 Sub2API 是否打码") and G.high_stake("实机试跑涉及封号") and G.high_stake("数据库密码是否轮换") and G.high_stake("转账 3000 元"))
    old_item = {"id": "L1", "text": "给旧站续费", "who": "本人", "since": "2026-08-01", "status": "done", "closed": "2026-08-02", "history": []}
    _, a4 = L.add_tasks({"version": 1, "items": [old_item]}, [{"text": "给旧站续费一下", "day": "2026-10-20", "source": "om_2"}])
    check("add_tasks：很久以前关掉的，只有像到 0.75 才算同一件事（0.6 左右不算，可以重新交代）", len(a4) == 1 or L.sim("给旧站续费一下", "给旧站续费") >= 0.75)

    # ============================================================ 九、渲染、包装、提示词
    ed = mk([todo(HAND_T, HAND_SRC, HAND_Q)], [led(HAND_T)])
    rep, new, ch = vet(ed)
    check("prompt_text：条目带出处时写「出处：…」，没有出处的和以前一样", "出处：录音 14:05:12" in L.prompt_text(L.open_items(new, DAY), DAY) and "出处" not in L.prompt_text(L.open_items(base, DAY), DAY))
    ed = mk([todo(HAND_T, HAND_SRC, "")], [led(HAND_T)])
    rep, new, ch = vet(ed)
    check("changes_md：不建的写「不建」和原因", "**不建**" in L.changes_md(DAY, "night", ch, {"items": []}, new) and "缺原话" in L.changes_md(DAY, "night", ch, {"items": []}, new))

    import understand as U
    old_vet, old_on, old_bc, old_cq, old_load = U.LG.vet, U.LG.gate_on, U.build_corpus, U.check_quote, U.L.load
    calls = []

    class R:
        day, mode = DAY, "night"

    try:
        U.L.load = lambda p=None: {"version": 1, "items": []}
        U.LG.gate_on = lambda: False
        check("understand.ledger_gate：开关关着返回 {}（05b 一字不变）", U.ledger_gate(R(), mk()) == {})
        U.LG.gate_on = lambda: True
        U.LG.vet = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        out = U.ledger_gate(R(), mk())
        check("understand.ledger_gate：把关出错只记日志、返回 error，不抛", out.get("error", "").startswith("RuntimeError"), str(out))

        def fake_vet(ed, ledger, day, mode, check_quote=None, prober=None, say=None, **k):
            calls.append(check_quote("q"))
            return {"on": True, "candidates": 0, "counts": {}, "decisions": [], "hints": 0}
        U.LG.vet = fake_vet
        built = []
        U.build_corpus = lambda run: built.append(1) or [("手机文字稿", "q", None)]
        U.check_quote = lambda corpus, q: {"status": "exact", "where": corpus[0][0]}
        U.ledger_gate(R(), mk())
        check("understand.ledger_gate：原话核对用和 check 步同一份语料（用到才建）", calls and calls[0]["where"] == "手机文字稿" and len(built) == 1)
    finally:
        U.LG.vet, U.LG.gate_on, U.build_corpus, U.check_quote, U.L.load = old_vet, old_on, old_bc, old_cq, old_load

    def prompt(n):
        return open(os.path.join(PDIR, n), encoding="utf-8").read()
    c, cp, cr, ed_md, jd_md, ln = (prompt(n) for n in ("common.md", "compose.md", "cross.md", "edit.md", "judge.md", "learn.md"))
    check("common：旧的「电脑线找不到对应指令就列成交给 AI」那句没了，改成第 9 条", "找不到对应指令的，就是还没交出去" not in c and "9. 「AI 等本人」「交给 AI」「AI 答应要做」" in c)
    check("common 第 9 条：要有出处（原话、时刻、哪条线或会话）；缺了不写成待办", "原话（quote，逐字抄原文）、时刻、哪条线或哪个会话（src）" in c and "缺原话、缺时刻就不写成待办" in c)
    check("common 第 9 条：交给 AI 只写本人明确交代的，列了不算交代的几种（语音助手、自言自语、外放、对别人说、打算、事后说不是跟你说的）",
          all(w in c for w in ("对手机语音助手说的", "自言自语", "外放", "对别人说的", "只是打算或想法", "不是跟你说的")) and "只写本人明确交代的" in c)
    check("common 第 9 条：AI 自己答应的是 AI 欠本人的，kind 写等对方、who 写会话名，不是本人的待办", "AI 欠本人的，不是本人的待办" in c and "kind 写「等对方」，who 写那个 AI 的会话名" in c)
    check("common 第 9 条：AI 等本人每个会话一条、写标题不只写段号；先看再写（已办的、账本已有的不再写）", "不把几个会话并成「几项」" in c and "不只写段号" in c and "账本里已有的同一件事，用它的编号" in c)
    check("compose / cross：要求每个会话每件事一条、带标题时刻和 AI 原话；没有原话不写待办", "共用规矩第 9 条" in cp and "没有原话就不写这条待办" in cp and "每个会话每件事一行" in cr and "不要只写段号" in cr)
    check("edit：新写账本条目要带 kind / src / quote；没有原话时刻不写；自言自语等不写；先查已有的；由该会话找本人的不写（涉及钱 / 承诺 / 账号除外）；AI 的承诺 kind=等对方",
          all(w in ed_md for w in ("加 kind（交给 AI / 等本人 / 等对方）、src", "没有原话、没有时刻的，不写账本条目", "自言自语、对语音助手说的、外放里的话、只是打算", "用它的编号（change 写 unchanged 或 progress），不要写 new",
                                   "折叠成「由该会话找本人」的，不写账本条目", "涉及钱、对外承诺、账号凭证的除外", "kind=等对方，show=false", "脚本会再核一遍")) and '"kind":"只有交给 AI' in ed_md)
    check("judge：12 条——先判是不是本人对 AI 说的、是不是已办、账本是否已有；AI 自己答应的 owner 写对方", "12. 「交给 AI：…」" in jd_md and "不是本人对 AI 交代的" in jd_md and "same_as 写它" in jd_md and "owner 写对方" in jd_md)
    check("learn：tasks 只记本人明确交代的、要带 quote；说挂着的事的下落写 ledger，不新建", "只记本人明确交代的，要带 quote" in ln and "不新建 task，写 ledger" in ln)
    check("提示词：没有重新引入「交给本人确认」（test_ask_rules 的规矩）", "交给本人确认" not in c)

    print()
    print("全部通过" if not check.failed else f"有 {check.failed} 项失败")
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
