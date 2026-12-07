#!/usr/bin/env python3
"""网页反馈处理标准（本人 2026-10-15 定）的离线测试：页面条目快照、账本的提醒日期和 AI 代办、learn 的转告和逐条事实、dispatch 找会话和送出。
不调模型、不发消息、不动真账本和真队列（SKEL_LEDGER、SKEL_DISPATCH_QUEUE 指到临时目录）。

  python3 skel/test_dispatch.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="test_dispatch_")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")

from tl import pageitems as PI  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import learn as LN  # noqa: E402
from skel import dispatch as D  # noqa: E402

D.ORGANIZER = "整理会话"        # 会话转告要配 bridge.organizer_session 才发；新机器上没配，测试里给一个

FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# 1. 页面条目：旧格式各栏按顺序，新格式按 anchor、零散最后、先放出的再折叠的
old = {"todos": [{"text": "发登录链接"}, {"text": "回复 Vijay", "who": "本人"}, {"text": "给骨架", "who": "蒋凤兰"}],
       "decisions": [{"text": "ep83 直接发"}], "questions": [{"q": "转吴洋的钱是账号费吗？"}]}
it = PI.items_from(old)
check("旧格式：待办、决定、问题按页面顺序编号", [x["text"] for x in it] == ["发登录链接", "回复 Vijay", "蒋凤兰：给骨架", "ep83 直接发", "转吴洋的钱是账号费吗？"] and [x["n"] for x in it] == [1, 2, 3, 4, 5], str(it))
lines = PI.prompt_lines(it)
check("旧格式提示：各栏分开从 1 编号", "待办（页面上这一栏从上到下）：" in lines and "  3. 蒋凤兰：给骨架" in lines and "  1. ep83 直接发" in lines, str(lines))
new = {"threads": [{"id": "T0", "title": "零散"}, {"id": "T2", "title": "下午的事", "anchor": "15:10"}, {"id": "T1", "title": "上午的事", "anchor": "09:05"}],
       "shown": {"todos": [{"text": "下午待办", "thread": "T2"}, {"text": "上午待办", "thread": "T1"}, {"text": "零散待办", "thread": "T0"}],
                 "questions": [{"q": "上午问题", "thread": "T1"}]},
       "folded": {"todos": [{"text": "上午折叠", "thread": "T1"}]}}
it = PI.items_from(new)
check("新格式：按关键时刻排、零散最后，每件里先放出的再折叠的", [x["text"] for x in it] == ["上午待办", "上午问题", "上午折叠", "下午待办", "零散待办"] and it[2]["folded"], str(it))
check("新格式提示：带所属那件事的标题", PI.prompt_lines(it)[0] == "【上午的事】" and "  3. 待办（折叠）：上午折叠" in PI.prompt_lines(it))

# 1b. 总览页条目、待办对账本编号（2026-10-16）
idx = {"page": "index", "items": [{"day": "2026-10-15", "who": "赵工", "text": "赵工代买的 24G Mac mini 预计 10-24 发货", "kind": "待办"},
                                  {"day": "2026-10-15", "who": "本人", "text": "回复秦承泽：有没有报价模板"},
                                  {"day": "2026-10-14", "who": "本人", "text": "把钱转给吴洋，每号每月 200 元"}]}
it = PI.items_from(idx)
check("总览页条目：按页面顺序编号，带所属日期，thread 写「MM-DD 那天的待办」", [x["n"] for x in it] == [1, 2, 3] and it[0]["day"] == "2026-10-15" and it[2]["thread"] == "10-14 那天的待办" and it[0]["text"].startswith("赵工："), str(it))
led_pi = {"items": [{"id": "L1", "text": "赵工代买的 24G Mac mini 预计 10-24 发货", "since": "2026-10-15", "status": "waiting"},
                    {"id": "L2", "text": "回复秦承泽有没有报价模板", "since": "2026-10-15", "status": "open"},
                    {"id": "L3", "text": "把钱转给吴洋，每号每月 200 元", "since": "2026-10-15", "status": "open"},
                    {"id": "L4", "text": "替本人给蒋凤兰发微信跟进：她 10-15 说先梳理 SKILL 的流程、下周再沟通开会", "since": "2026-10-15", "status": "open", "owner": "AI", "remind_on": "2026-10-19"}]}
PI.annotate(it, led_pi)
check("待办对账本：文字像的配上编号；账本条目比这天还晚开始的不配（10-14 的转钱不配 10-15 才有的 L3）", it[0].get("ledger_id") == "L1" and it[1].get("ledger_id") == "L2" and "ledger_id" not in it[2], str([x.get("ledger_id") for x in it]))
one = [{"n": 1, "kind": "待办", "text": "蒋凤兰：蒋凤兰先梳理 SKILL 流程，下周再沟通开会", "thread": "", "folded": True}]
PI.annotate(one, led_pi, "2026-10-15")
check("已安排的（AI 代办）放宽相似度也能配上，普通待办不放宽", one[0].get("ledger_id") == "L4", str(one))
lines = PI.prompt_lines(it)
check("总览页提示：按日期分组，配上账本的待办末尾带［账本 编号］", lines[0] == "【10-15 那天的待办】" and "  1. 待办：赵工：赵工代买的 24G Mac mini 预计 10-24 发货［账本 L1］" in lines and "  3. 待办：把钱转给吴洋，每号每月 200 元" in lines, str(lines))
dup = [{"n": 1, "kind": "待办", "text": "回复秦承泽：有没有报价模板", "thread": "", "folded": False}, {"n": 2, "kind": "待办", "text": "回复秦承泽：有没有报价模板（重复）", "thread": "", "folded": False}]
PI.annotate(dup, {"items": [led_pi["items"][1]]}, "2026-10-15")
check("一条账本条目只配一条页面待办（一对一）", [x.get("ledger_id") for x in dup].count("L2") == 1, str(dup))

# 2. 账本：提醒日期、AI 代办、最近关掉的
led = {"version": 1, "items": []}
led, added = L.add_tasks(led, [
    {"text": "下周四提醒本人要不要提醒对方升级", "day": "2026-10-15", "owner": "本人", "kind": "提醒", "remind_on": "2026-10-22", "source": "web-1"},
    {"text": "替本人给蒋凤兰发微信跟进约开会", "day": "2026-10-15", "owner": "AI", "kind": "微信跟进", "remind_on": "2026-10-19", "source": "web-1",
     "action": {"kind": "微信跟进", "to": "蒋凤兰-商城智能体", "when": "下午", "message": "您好，我是林老师（林知）的 AI 助理……", "skip_if": "已约好"}},
    {"text": "考虑买 Mac mini", "day": "2026-10-15", "source": "web-1"}])
rem, ai, plain = added
check("add_tasks：提醒日期、AI 代办和 action 都记上", rem.get("remind_on") == "2026-10-22" and ai.get("owner") == "AI" and ai["action"]["to"] == "蒋凤兰-商城智能体"
      and ai["who"] == "AI" and "owner" not in plain and "remind_on" not in plain, json.dumps(added, ensure_ascii=False))
ids = lambda xs: [x["id"] for x in xs]
check("open_items：AI 代办不给 edit；提醒日没到的不给", ids(L.open_items(led, "2026-10-16")) == [plain["id"]])
check("open_items：提醒日到了才给，并标「今天是本人定的提醒日」", ids(L.open_items(led, "2026-10-22")) == [rem["id"], plain["id"]] and "今天是本人定的提醒日" in L.prompt_text(L.open_items(led, "2026-10-22"), "2026-10-22"))
rem["last_reported"] = "2026-10-22 noon"
check("提醒日报过一次后不再标", not L.due_today(rem, "2026-10-22") and "提醒日" not in L.prompt_text([rem], "2026-10-23"))
sch = L.scheduled_text(L.scheduled_items(led, "2026-10-16"))
check("scheduled_items：AI 代办和提醒日没到的给 edit 当背景（不带编号）", "AI 代办，2026-10-19 由 AI 去办" in sch and "本人定了 2026-10-22 那天再提醒他" in sch
      and ai["id"] not in sch and "考虑买 Mac mini" not in sch, sch)
check("scheduled_items：提醒日到了就不算「已安排」（改由 open_items 放出）", rem["id"] not in ids(L.scheduled_items(led, "2026-10-22")) and ai["id"] in ids(L.scheduled_items(led, "2026-10-22")))
check("due_actions：AI 代办到日子才算", ids(L.due_actions(led, "2026-10-18")) == [] and ids(L.due_actions(led, "2026-10-19")) == [ai["id"]])
plain.update(status="done", closed="2026-10-15", history=plain["history"] + [{"note": "本人说已经做了"}])
check("recent_closed：3 天内本人说办了的给 edit，超过不给", ids(L.recent_closed(led, "2026-10-17")) == [plain["id"]] and L.recent_closed(led, "2026-10-20") == []
      and "已办（2026-10-15）｜本人说已经做了" in L.closed_text(L.recent_closed(led, "2026-10-16")))

# 3. learn：微信跟进不在周末；转告排队去重；逐条事实落盘
check("微信跟进落在周六挪到下周一", LN.weekday_or_next("2026-10-17") == "2026-10-19" and LN.weekday_or_next("2026-10-19") == "2026-10-19" and LN.weekday_or_next("坏日期") == "")
tasks = LN.apply_tasks([{"text": "周六给某人发跟进", "owner": "AI", "kind": "微信跟进", "remind_on": "2026-10-18", "action": {"to": "某人", "message": "您好"}, "source": "web-1", "date": "2026-10-15"}], dry=True)
check("apply_tasks：AI 微信跟进的日期挪到工作日、action 带上", tasks and tasks[0]["remind_on"] == "2026-10-19" and tasks[0]["action"]["kind"] == "微信跟进", json.dumps(tasks, ensure_ascii=False))
r1 = LN.apply_relay([{"to": "助理⏰每小时:07", "message": "本人说⑤可以做。原话：「可以做」", "source": "web-1", "date": "2026-10-15"}], dry=False)
r2 = LN.apply_relay([{"to": "助理⏰每小时:07", "message": "本人说⑤可以做。原话：「可以做」", "source": "web-2", "date": "2026-10-15"},
                     {"to": "", "message": "没写给谁", "source": "web-2", "date": "2026-10-15"}], dry=False)
q = D.read_jsonl(D.QUEUE)
check("apply_relay：进队列、pending；同一会话同样的话不重复排；没写给谁的不排", len(r1) == 1 and r2 == [] and len(q) == 1 and q[0]["status"] == "pending")
LN.DAY_FACTS = os.path.join(TMP, "day_facts.jsonl")
facts = LN.apply_day_facts([{"text": "10-15 页面待办「发登录链接」：本人说已经做了", "source": "web-1", "date": "2026-10-15"}, {"text": " ", "source": "web-1", "date": "2026-10-15"}],
                           [{"message_id": "web-1", "day": "2026-10-15"}], dry=False)
check("apply_day_facts：空的不写，日期取反馈针对的那天", len(facts) == 1 and D.read_jsonl(LN.DAY_FACTS)[0]["day"] == "2026-10-15")

# 4. dispatch：找会话
C = [{"title": "助理⏰每小时:07", "tool": "claude", "session_id": "a"}, {"title": "chatmath⏰01:00", "tool": "codex", "session_id": "b"},
     {"title": 'ChatMath 删除"24小时内发放"', "tool": "claude", "session_id": "c"}, {"title": "ChatSRM 用户反馈处理（接手 Codex）", "tool": "claude", "session_id": "d"},
     {"title": "停止备用手机远程控制", "tool": "claude", "session_id": "e"}, {"title": "日复盘⏰00:10", "tool": "codex", "session_id": "f"}]
res = lambda n: (D.resolve(n, C)[0] or {}).get("session_id")
check("找会话：完整标题、去掉 ⏰ 的名字都认", res("助理⏰每小时:07") == "a" and res("助理") == "a" and res("日复盘⏰00:10") == "f" and res('ChatMath 删除"24小时内发放"') == "c")
check("找会话：只差一个字的认（停备用→停止备用）", res("停备用手机远程控制") == "e")
check("找会话：认不准的不乱发（ChatSRM 竞态修复 不会落到 chatmath）", res("ChatSRM 竞态修复") is None and res("小红书") is None)
check("找会话：像好几个会话时不认", D.resolve("ChatSRM", C + [{"title": "ChatSRM 值守", "tool": "claude", "session_id": "g"}])[0] is None)

# 5. dispatch：转告的送出（试运行）和夜里不发
D.sessions = lambda days=3: C
real_hour = D.QUIET
D.QUIET = (0, 0)              # 测试里不受「夜里不发」影响
out = D.send_relays(dry=True)
check("send_relays 试运行：认出对方、不改队列", len(out) == 1 and out[0]["target"] == "助理⏰每小时:07" and D.read_jsonl(D.QUEUE)[0]["status"] == "pending", json.dumps(out, ensure_ascii=False))
D.QUIET = (0, 24)
check("夜里（安静时段）不发转告", D.send_relays(dry=True) == [] and len(D.send_relays(dry=True, force=True)) == 1)
D.QUIET = real_hour
# 5a. Codex 会话在名单里记的是 thread_id、不是 session_id（2026-11-13：以前只认 session_id，发给 Codex 会话的转告崩在 None 上、整批没发出去）；一条发不出去不拖垮整批
import importlib.util as _iu
_raw = os.path.join(TMP, "raw", "2026-11-13")
os.makedirs(_raw, exist_ok=True)
json.dump([{"title": "某 Codex 会话", "tool": "codex", "thread_id": "T-123"}, {"title": "某 Claude 会话", "tool": "claude", "session_id": "S-9"}], open(os.path.join(_raw, "sessions.json"), "w", encoding="utf-8"))
_spec = _iu.spec_from_file_location("dispatch_real", D.__file__)          # 上面把 D.sessions 换成了假名单，这里另载一份真的来测
RD = _iu.module_from_spec(_spec)
_spec.loader.exec_module(RD)
RD.PC_RAW = os.path.join(TMP, "raw")
RD.dt = type("FakeDT2", (), {"date": type("D", (), {"today": staticmethod(lambda: dt.date(2026, 11, 13)), "fromisoformat": staticmethod(dt.date.fromisoformat)}), "timedelta": dt.timedelta})
_c = {x["title"]: x for x in RD.sessions()}
check("sessions()：Codex 会话取 thread_id 当 session_id，Claude 会话照旧", _c["某 Codex 会话"]["session_id"] == "T-123" and _c["某 Claude 会话"]["session_id"] == "S-9", str(_c))
D.sessions = lambda days=3: [{"title": "某 Codex 会话", "tool": "codex", "session_id": None}, {"title": "某 Claude 会话", "tool": "claude", "session_id": "S-9"}]
_sent = []
D.send_claude = lambda title, msg: (_sent.append(title) or (True, "ok"))
D.write_jsonl(D.QUEUE, [{"id": "Rx1", "kind": "relay", "to": "某 Codex 会话", "message": "a", "status": "pending"}, {"id": "Rx2", "kind": "relay", "to": "某 Claude 会话", "message": "b", "status": "pending"}])
D.QUIET = (0, 0)
_out = D.send_relays()
_q = {r["id"]: r for r in D.read_jsonl(D.QUEUE)}
check("send_relays：Codex 会话没有 ID 只记这一条 failed，另一条照发、队列存下来（不崩）", _q["Rx1"]["status"] == "failed" and "没有这个 Codex 会话的 ID" in _q["Rx1"]["result"] and _q["Rx2"]["status"] == "sent" and _sent == ["某 Claude 会话"], str(_q))
D.QUIET = real_hour
# 5b. 转告正文的渠道按反馈记录的来源写，不写死「网页反馈」（本人 2026-10-17）
ANS = os.path.join(TMP, "answers.jsonl")
with open(ANS, "w", encoding="utf-8") as f:
    for rec in [
        {"day": "2026-10-15", "time": "2026-10-15 20:24", "message_id": "web-1", "text": "日页", "source": "web", "kind": "feedback", "page": {"type": "day", "path": "/2026-10-15.html", "day": "2026-10-15"}},
        {"day": "2026-10-16", "time": "2026-10-16 09:36", "message_id": "web-2", "text": "总览", "source": "web", "kind": "feedback", "page": {"type": "index", "path": "/index.html", "day": ""}},
        {"day": "2026-10-16", "time": "2026-10-16 10:00", "message_id": "web-3", "text": "App 日页", "source": "web", "kind": "feedback", "page": {"type": "day", "path": "/2026-10-16.html", "day": "2026-10-16", "via": "app"}},
        {"day": "2026-10-16", "time": "2026-10-16 10:01", "message_id": "web-4", "text": "App 总览", "source": "web", "kind": "feedback", "page": {"type": "index", "path": "/index.html", "day": "", "via": "app"}},
        {"day": "2026-10-14", "time": "2026-10-15 14:35", "message_id": "om_x1", "text": "飞书回复"},
        {"day": "2026-10-16", "time": "2026-10-16 08:35", "message_id": "manual-20261016-2", "text": "会话里说的"},
        {"day": "2026-10-15", "time": "2026-10-15 20:24", "message_id": "web-old", "text": "老记录没有 page", "source": "web", "kind": "feedback"},
        {"day": "2026-10-16", "time": "2026-10-16 11:00", "message_id": "web-5", "text": "别的页", "source": "web", "kind": "feedback", "page": {"type": "other", "path": "/x.html"}},
    ]:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
D.ANSWERS = ANS
check("转告正文：写明本人哪天在哪说的（web-1 是日页 10-15 交的）、不用回", D.relay_text(q[0]).startswith("本人 2026-10-15 在时间线网页日页（10-15）的反馈里说的：") and D.relay_text(q[0]).endswith("不用回我。"), D.relay_text(q[0]))

rt = lambda src: D.relay_text({"date": "2026-10-16", "message": "可以做", "source": src}).splitlines()[0]
check("转告渠道：网页日页写日页和日期", rt("web-1") == "本人 2026-10-16 在时间线网页日页（10-15）的反馈里说的：可以做", rt("web-1"))
check("转告渠道：网页总览页", rt("web-2") == "本人 2026-10-16 在时间线网页总览页的反馈里说的：可以做", rt("web-2"))
check("转告渠道：手机 App 的日页和总览页（页面脚本带 via=app）", rt("web-3") == "本人 2026-10-16 在手机 App 的时间线日页（10-16）反馈里说的：可以做" and rt("web-4") == "本人 2026-10-16 在手机 App 的时间线总览页反馈里说的：可以做", rt("web-3") + " / " + rt("web-4"))
check("转告渠道：飞书回复、会话里说的", rt("om_x1") == "本人 2026-10-16 在飞书回复里说的：可以做" and rt("manual-20261016-2") == "本人 2026-10-16 在会话里说的：可以做", rt("om_x1") + " / " + rt("manual-20261016-2"))
check("转告渠道：老记录没有 page 的网页反馈按日页算；别的页面不写死成网页反馈", rt("web-old") == "本人 2026-10-16 在时间线网页日页（10-15）的反馈里说的：可以做" and rt("web-5") == "本人 2026-10-16 在时间线网页别的页面的反馈里说的：可以做", rt("web-old") + " / " + rt("web-5"))
check("转告渠道：反馈记录找不到、或队列条目没有 source → 只写「本人反馈」，不写具体渠道", rt("web-不存在") == "本人反馈（2026-10-16）：可以做" and rt(None) == "本人反馈（2026-10-16）：可以做" and "网页" not in rt(None), rt("web-不存在") + " / " + rt(None))
check("转告正文：带上「关于」；认不准对象的那条转给整理会话时也用同一套写法", D.relay_text({"date": "2026-10-16", "message": "可以做", "about": "ChatSRM 竞态", "source": "web-2"}).startswith("本人 2026-10-16 在时间线网页总览页的反馈里说的（关于：ChatSRM 竞态）：可以做"))

# 6. dispatch：AI 代办什么时候交
check("AI 代办：下午的 13 点前不交、13 点后交；上午的 9 点后；夜里都不交",
      not D.due_now(ai, dt.datetime(2026, 10, 19, 10, 0)) and D.due_now(ai, dt.datetime(2026, 10, 19, 13, 40))
      and D.due_now({"action": {"when": "上午"}}, dt.datetime(2026, 10, 19, 9, 30)) and not D.due_now({"action": {}}, dt.datetime(2026, 10, 19, 3, 0)))
txt = D.action_text(ai)
check("交给整理会话的话：有草稿、不用发的情况、手机微信的做法、办完怎么关", "草稿：您好，我是林老师" in txt and "不用发的情况：已约好" in txt and "phone_task.py send" in txt and "熄屏" in txt and f"--close {ai['id']}" in txt, txt)
L.save(led)
D.dt = type("FakeDT", (), {"datetime": type("N", (), {"now": staticmethod(lambda: dt.datetime(2026, 10, 19, 13, 40))}), "date": dt.date, "timedelta": dt.timedelta})
h = D.hand_over(dry=True)
check("hand_over 试运行：到期的 AI 代办交出去、试运行不写账本", len(h) == 1 and h[0]["id"] == ai["id"] and not any(x.get("mode") == "dispatch" for x in L.find_item(L.load(), ai["id"])["history"]), json.dumps(h, ensure_ascii=False))

print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项"))
sys.exit(1 if FAILS else 0)
