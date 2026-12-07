"""test_quick：白天快报（skel/quick.py、prompts/quick.md；2026-11-12 加）。
不调模型（judge_fn 换成假的）、不拉手机和微信、不读真实会话记录、不推消息（send_fn 换成假的），账本和收据都在临时目录。
最重要的几组：
  - 「看哪一段」：接着上一轮快报的截止、今天中午整理发布了就从它的截止起；太短、中午凌晨的整理正在跑就不做，状态不推进；
  - 「核对」：原话在那段材料里逐字找得到才留；和账本里已有的像就不新建；关账本照账本核对的规矩（录音的话要把握高，钱和承诺只记请你确认）；
  - 「落账本」：新条目 thread 白天快报、history mode=quick、出处带原话；本人亲手改过以后的话才算；同一句原话和夜里核对之间也不重复记；
  - 「消息」：没有新东西不推；交给 AI 的并成一行；试运行不改账本、不推、不推进状态。
  cd scripts && python3 -m skel.test_quick
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人
import contextlib
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="quick-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_LLM_BACKEND", None)
os.environ.pop("SKEL_FEATURES", None)
os.environ.pop("RECONCILE_ASOF", None)
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)
os.makedirs(os.environ["SKEL_TL_ROOT"], exist_ok=True)

from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_dream as D  # noqa: E402
from skel import quick as Q  # noqa: E402
from skel import reconcile as R  # noqa: E402

FAILS = []
DAY = "2026-11-12"
FLAGS = {"edit": True, "learn": False}
features._file = lambda: dict(FLAGS)          # 开关只看这里（不读本机配置）
SENT = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


@contextlib.contextmanager
def flags(**kw):
    old = dict(FLAGS)
    FLAGS.update(kw)
    try:
        yield
    finally:
        FLAGS.clear()
        FLAGS.update(old)


def ts(s):
    return R.parse_ts(s)


def item(id_, text, since, status="open", who="本人", **kw):
    x = {"id": id_, "text": text, "who": who, "since": since, "status": status, "thread": "", "last_reported": "", "last_checked": "",
         "history": [{"day": since, "mode": "night", "change": "new", "note": "新建", "status": status}]}
    x.update(kw)
    return x


def ledger():
    return {"version": 1, "items": [
        item("L1", "整理书房的旧书", "2026-11-08"),
        item("L2", "给老周转 4500 元房租", "2026-11-08"),
        item("L3", "AI 答应：11-12 08:17 核对定时备份，通过后关单", "2026-11-11", who="AI", kind="AI承诺"),
        item("L4", "下周三前把报价单发给老周", "2026-11-10"),
    ]}


def doc(src, when, who, where, text, **kw):
    return D.mk(src, ts(f"{DAY} {when}"), who, where, text, **kw)


def pool():
    return [
        Q.rec_doc(ts(f"{DAY} 09:10"), "录音", "公司", ["09:10:01 [S1·本人·本0.71] 书房那些旧书我昨天已经全部整理完了", "09:10:09 [S2·他人] 好的"]),
        doc("pc_human", "09:30", "本人", "会话「报价」", "明天上午我要把合同初稿发给小陈，你提醒我", title="报价"),
        doc("pc_reply", "09:40", "AI", "会话「备份」", "复核通过，已关单 resolved，job-done 也跑完了"),
        doc("wechat_other", "10:00", "老周", "微信·老周", "我周五前把旅游照片发给你", title="老周"),
        doc("pc_human", "10:05", "本人", "会话「房租」", "老周的房租我刚转过去了，4500 已经付了", title="房租"),
    ]


def fake_judge(prompt):
    labels = {}
    for line in prompt.splitlines():
        if line.startswith("[E"):
            labels[line.split("]")[0][1:]] = line
    e = {k: v for k, v in labels.items()}
    pick = lambda word: next(k for k, v in e.items() if word in v)      # noqa: E731
    return ({"decisions": [{"text": "合同初稿明天上午发给小陈", "e": pick("合同初稿"), "quote": "明天上午我要把合同初稿发给小陈"},
                           {"text": "编出来的决定", "e": pick("合同初稿"), "quote": "这句话材料里没有出现过"}],
             "todos": [{"text": "明天上午把合同初稿发给小陈", "who": "本人", "remind_on": "2026-11-13", "e": pick("合同初稿"), "quote": "明天上午我要把合同初稿发给小陈"},
                       {"text": "老周周五前发来旅游照片", "who": "老周", "remind_on": "昨天", "e": pick("旅游照片"), "quote": "我周五前把旅游照片发给你"},
                       {"text": "下周三前把报价单发给老周", "who": "本人", "e": pick("合同初稿"), "quote": "明天上午我要把合同初稿发给小陈"}],
             "ledger": [{"id": "L1", "verdict": "done", "confidence": "中", "answer": "说整理完了", "evidence": [{"e": pick("旧书"), "quote": "书房那些旧书我昨天已经全部整理完了"}]},
                        {"id": "L2", "verdict": "done", "confidence": "高", "answer": "本人说转了", "evidence": [{"e": pick("房租"), "quote": "老周的房租我刚转过去了"}]},
                        {"id": "L3", "verdict": "done", "confidence": "高", "answer": "复核通过已关单", "evidence": [{"e": pick("复核通过"), "quote": "复核通过，已关单 resolved"}]}]},
            {"calls": 1, "seconds": 1, "cost": 0.01, "input_tokens": 0, "output_tokens": 0})


INJ = {"rec_fn": lambda a, b: [d for d in pool() if d["src"] == "rec" and a < d["ts"] <= b],
       "pc_fn": lambda a, b: [d for d in pool() if d["src"].startswith("pc") and a < d["ts"] <= b],
       "wx_fn": lambda a, b: [d for d in pool() if d["src"].startswith("wechat") and a < d["ts"] <= b],
       "ans_fn": lambda a, b: [], "busy_fn": lambda: "", "judge_fn": fake_judge,
       "send_fn": lambda text, key: SENT.append((key, text)) or {"ok": True}}

# ---------------------------------------------------------------- 看哪一段
end = ts(f"{DAY} 11:05")
s0, e0 = Q.window(DAY, end, {})
check("当天第一轮：从 0 点起（最长 MAX_SPAN）", s0 == max(ts(f"{DAY} 00:00"), end - Q.MAX_SPAN) and e0 == end, f"{R.mdhm(s0)}")
s1, _ = Q.window(DAY, end, {DAY: {"end": ts(f"{DAY} 09:05")}})
check("接着上一轮的截止", s1 == ts(f"{DAY} 09:05"))
wd = os.path.join(os.environ["SKEL_UNDERSTAND_ROOT"], DAY)
os.makedirs(wd, exist_ok=True)
json.dump({"cutoff": "16:00"}, open(os.path.join(wd, "05_meta.json"), "w"))          # 一次更晚截止的重跑没发布出去：meta 改了，发布记号还是 13:00 那版
json.dump({"cutoff": "13:00"}, open(os.path.join(wd, "07_published_noon.json"), "w"))
s2, _ = Q.window(DAY, ts(f"{DAY} 15:05"), {DAY: {"end": ts(f"{DAY} 11:05")}})
check("中午整理发布了：从发布那一版的截止起（读发布记号，不读 05_meta）", s2 == ts(f"{DAY} 13:00"), R.mdhm(s2))
os.remove(os.path.join(wd, "07_published_noon.json"))

# ---------------------------------------------------------------- 材料
long_reply = doc("pc_reply", "09:41", "AI", "会话「x」", "长" * 3000)
self_prompt = doc("pc_human", "09:42", "本人", "会话「x」", "你是林知的白天快报员。……")
docs, st = Q.gather(DAY, ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), say=lambda m: None,
                    rec_fn=lambda a, b: [], pc_fn=lambda a, b: [long_reply, self_prompt], wx_fn=lambda a, b: [], ans_fn=lambda a, b: [])
check("整理自己的提示词不当材料、AI 长回复截短", len(docs) == 1 and len(docs[0]["text"]) == Q.PC_REPLY_MAX, str([(d["src"], len(d["text"])) for d in docs]))
old_max = Q.TOTAL_MAX
Q.TOTAL_MAX = 900
many = [doc("pc_reply", f"09:{10 + k}", "AI", "会话「x」", f"回复{k}" + "字" * 400) for k in range(3)] + [doc("pc_human", "09:50", "本人", "会话「x」", "本人" + "说" * 400)]
docs, st = Q.gather(DAY, ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), say=lambda m: None,
                    rec_fn=lambda a, b: [], pc_fn=lambda a, b: many, wx_fn=lambda a, b: [], ans_fn=lambda a, b: [])
Q.TOTAL_MAX = old_max
check("超了总字数：先丢最早的 AI 回复，本人的话留着", any(d["src"] == "pc_human" for d in docs) and st.get("dropped", 0) >= 2 and docs[0]["text"].startswith(("回复2", "本人")), str([(d["src"], d["text"][:3]) for d in docs]))

# ---------------------------------------------------------------- 核对
P = sorted(pool(), key=lambda d: d["ts"])
prompt = Q.build_prompt(DAY, ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), P, ledger())
check("提示词：主人、窗口、账本、编号材料都在", "林知" in prompt and "09:00 到 11:00" in prompt and "[L1]" in prompt and "[E5]" in prompt and "{owner_name}" not in prompt)
raw, _ = fake_judge(prompt)
ans = Q.norm_answer(raw, P, DAY)
check("原话核不上的决定丢掉", len(ans["decisions"]) == 1 and any(k == "决定" for k, _, _ in ans["dropped"]), str(ans["dropped"]))
td = {t["text"]: t for t in ans["todos"]}
check("提醒日只认今天以后的日期", td["明天上午把合同初稿发给小陈"]["remind_on"] == "2026-11-13" and td["老周周五前发来旅游照片"]["remind_on"] == "", str(td))
check("谁：对方名字原样、本人归一", td["老周周五前发来旅游照片"]["who"] == "老周" and Q.norm_who("我") == "本人" and Q.norm_who("AI（某会话）") == "AI")

led = ledger()
L.save(led)
adds, dups, rows = Q.plan(led, ans, DAY, f"{DAY} 11:05:00")
new_ai = Q.new_item(led["items"], {"text": "交给 AI：整理客户名单", "who": "AI", "remind_on": "", "quote": "整理客户名单", "doc": P[1]}, DAY, f"{DAY} 11:05:00")
check("交给 AI 的：kind 交给 AI、不设 owner", new_ai.get("kind") == "交给 AI" and "owner" not in new_ai, str(new_ai))
check("和账本里已有的像：不新建", [d["id"] for d in dups] == ["L4"] and len(adds) == 2, f"{dups} {[a['text'] for a in adds]}")
act = {r["id"]: r["action"] for r in rows}
check("录音里的话、把握中：不关", "L1" not in act, str(act))
check("钱：本人亲口、把握高 → 关（要本人把关的规矩）", act.get("L2") == "close", str(act))
check("AI 答应的事：AI 说做完、把握高 → 关（「答应」是条目名字，不算对别人的承诺）", act.get("L3") == "close" and not D.is_sensitive(led["items"][2]), str(act))
check("AI 答应的事里有钱：仍要本人把关", D.is_sensitive(item("Lx", "AI 答应：替本人付 300 元续费", DAY, kind="AI承诺")))
raw_mid = json.loads(json.dumps({k: v for k, v in raw.items()}))
raw_mid["ledger"] = [dict(raw["ledger"][1], confidence="中")]
_, _, rows_mid = Q.plan(led, Q.norm_answer(raw_mid, P, DAY), DAY, f"{DAY} 11:05:00")
check("钱：把握中 → 只记请你确认", [r["action"] for r in rows_mid] == ["confirm"], str(rows_mid))
led_floor = ledger()
led_floor["items"][1]["history"].append({"day": DAY, "mode": "web", "change": "waiting", "note": "本人在网页上点了还在等", "status": "waiting", "at": f"{DAY} 10:30"})
_, _, rows_floor = Q.plan(led_floor, ans, DAY, f"{DAY} 11:05:00")
check("本人 10:30 亲手改过：10:05 的话不再拿来关", "L2" not in {r["id"] for r in rows_floor}, str(rows_floor))

# ---------------------------------------------------------------- 落账本
check("快报建的交给 AI 的条目不是到期的 AI 代办（dispatch 不会去执行）", not L.due_actions({"items": adds + [new_ai]}, "2026-11-20"))
try:
    Q.apply(adds, dups, rows, DAY, f"{DAY} 11:05:00", busy_fn=lambda: "noon")
    check("写账本前中午整理开跑了：不写", False)
except Q.Busy:
    check("写账本前中午整理开跑了：不写", L.load()["items"] == ledger()["items"])
added, changes = Q.apply(adds, dups, rows, DAY, f"{DAY} 11:05:00", busy_fn=lambda: "")
led2 = L.load()
new = [x for x in led2["items"] if x.get("thread") == "白天快报"]
check("新条目：thread 白天快报、mode quick、出处带原话", len(new) == 2 and all(x["history"][0]["mode"] == "quick" and x["origin"]["quote"] for x in new), str(new[:1]))
check("等对方的建成 waiting", any(x["who"] == "老周" and x["status"] == "waiting" for x in new))
st2 = {x["id"]: x["status"] for x in led2["items"]}
check("关账本：L2、L3 done，history mode quick", st2["L2"] == "done" and st2["L3"] == "done" and led2["items"][1]["history"][-1]["mode"] == "quick", str(st2))
check("重复的待办：在原条目上记一笔（带原话指纹）", any(h.get("mode") == "quick" and h.get("change") == "note" for h in led2["items"][3]["history"]), str(led2["items"][3]["history"]))
again, ch2 = Q.apply(adds, dups, rows, DAY, f"{DAY} 11:06:00", busy_fn=lambda: "")
check("重来一次：新条目不重复建、同一句原话不重复记", again == [] and ch2 == [], f"{again} {ch2}")
led3 = ledger()
led3["items"][0]["history"].append({"day": DAY, "mode": "dream", "change": "note", "note": "x", "status": "open", "ref": D.ref_of("书房那些旧书我昨天已经全部整理完了")})
rq = [{"id": "L1", "text": "x", "action": "close", "verdict": "done", "basis": "b", "answer": "", "evidence": [{"quote": "书房那些旧书我昨天已经全部整理完了", "ts": ts(f"{DAY} 09:10")}]}]
check("夜里核对记过的原话，快报不再记", D.apply_ledger(led3, {"asof": f"{DAY} 11:05", "items": rq}, DAY, mode="quick", tag="白天快报") == [])

# ---------------------------------------------------------------- 消息
msg = Q.message(ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), ans, added, changes, rows)
check("消息：标题、定下的事、新待办、办掉的", "**白天快报 09:00–11:00**" in msg and "合同初稿明天上午发给小陈" in msg and "（等老周）" in msg and "账本里办掉的" in msg, msg)
ai_it = dict(new[0], who="AI", text="交给 AI：整理客户名单")
EMPTY = {"decisions": [], "todos": [], "ledger": [], "dropped": []}
check("只有交给 AI 的新条目：不推", Q.message(ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), EMPTY, [ai_it], [], []) == "")
own_it = dict(new[0], who="本人", text="明天上午把合同初稿发给小陈")
msg_ai = Q.message(ts(f"{DAY} 09:00"), ts(f"{DAY} 11:00"), EMPTY, [own_it, ai_it], [], [], note="手机录音只拉到 10:00，下一轮补看")
check("交给 AI 的并成一行、手机缺口写在末尾", "另记下交给 AI 的 1 件：整理客户名单" in msg_ai and "手机录音只拉到 10:00" in msg_ai, msg_ai)
check("什么都没有：不推", Q.message(0, 1, EMPTY, [], [], []) == "")

# ---------------------------------------------------------------- 一轮
L.save(ledger())
Q.save_state({})
d1 = Q.run(f"{DAY} 11:05", dry=True, pull=False, say=lambda m: None, **INJ)
check("试运行：不改账本、不推、不推进状态，收据 .dryrun", d1 and L.load()["items"] == ledger()["items"] and not SENT and Q.load_state() == {}
      and os.path.exists(os.path.join(wd, "quick", "1105.dryrun.md")))
d2 = Q.run(f"{DAY} 11:05", dry=False, pull=False, say=lambda m: None, **INJ)
check("正式跑：改账本、推一条、状态推进到截止", d2 and len(SENT) == 1 and SENT[0][0] == f"quick-{DAY}-1105" and Q.load_state()[DAY]["end"] == ts(f"{DAY} 11:05")
      and L.load()["items"][1]["status"] == "done" and os.path.exists(os.path.join(wd, "quick", "1105.md")), str(SENT))
check("刚跑过：窗口太短不做", Q.run(f"{DAY} 11:15", pull=False, say=lambda m: None, **INJ) is None)
busy = dict(INJ, busy_fn=lambda: "noon")
check("中午整理正在跑：不做、状态不动", Q.run(f"{DAY} 13:30", pull=False, say=lambda m: None, **busy) is None and Q.load_state()[DAY]["end"] == ts(f"{DAY} 11:05"))
quiet = dict(INJ, judge_fn=lambda p: ({"decisions": [], "todos": [], "ledger": []}, {"cost": 0.01}))
n0 = len(SENT)
d3 = Q.run(f"{DAY} 13:00", pull=False, say=lambda m: None, **quiet)
check("没新东西：不推，状态照样推进", d3 and len(SENT) == n0 and Q.load_state()[DAY]["end"] == ts(f"{DAY} 13:00"))
bad = dict(INJ, judge_fn=lambda p: (_ for _ in ()).throw(RuntimeError("模型挂了")),
           rec_fn=lambda a, b: [doc("rec", "14:00", "录音", "公司", "14:00:00 [S1·本人] 下午这段说了点事情")])
check("模型没答成：不改不推，状态不推进", Q.run(f"{DAY} 15:05", pull=False, say=lambda m: None, **bad) is None and Q.load_state()[DAY]["end"] == ts(f"{DAY} 13:00"))
with flags():
    check("命令行：开关关着不跑", Q.main([]) == 0)

# ---------------------------------------------------------------- 复核补的几组
its = [item("A", "老周周五前发来旅游照片", DAY, status="waiting", who="老周"), item("B", "给老周发报价单", "2026-11-09", status="done")]
check("查重：两个不同的人不算同一件", Q.find_open_dup(its, {"text": "老李周五前发来旅游照片", "who": "老李"}) is None)
check("查重：关掉的不算（关了又冒出来是新的一次）", Q.find_open_dup(its, {"text": "给老周发报价单", "who": "本人"}) is None)
check("查重：同一个人同一件算", Q.find_open_dup(its, {"text": "老周周五前发来旅游照片", "who": "老周"})["id"] == "A")
rows_ = [{"i": 0, "t": 100, "who": "他人"}, {"i": 1, "t": 150, "who": "本人"}, {"i": 2, "t": 300, "who": "他人"}, {"i": 3, "t": 5000, "who": "他人"}, {"i": 4, "t": 6000, "who": "他人"}]
kept = [r["i"] for r in Q.owner_rows(rows_, {4: {"kind": "call"}})]
check("录音只留本人在说话的那几段：本人前后 90 秒内的、通话整段", kept == [0, 1, 4], str(kept))
rec_d = Q.rec_doc(ts(f"{DAY} 09:20"), "录音", "公司", ["09:20:01 [S2·他人·本0.10] 旧书都已经全部整理完了", "09:20:09 [S1·本人·本0.70] 书房那些旧书都处理完了"])
check("录音原话那一行要标着本人", Q.owner_line(rec_d, "书房那些旧书都处理完了") and not Q.owner_line(rec_d, "旧书都已经全部整理完了"))
L.save(ledger())
row_rec = D.norm_row({"verdict": "done", "confidence": "高", "evidence": [{"e": "E1", "quote": "旧书都已经全部整理完了"}]}, [(0, rec_d, rec_d["text"])])
_, _, rr = Q.plan(ledger(), {"todos": [], "ledger": [("L1", row_rec)]}, DAY, f"{DAY} 11:05:00")
check("录音里别人说的话、把握高也不拿来关", rr == [], str(rr))
echo = doc("pc_reply", "09:50", "AI", "会话「x」", "账本里挂着：整理书房的旧书；给老周转 4500 元房租；核对定时备份通过后关单；下周三前把报价单发给老周")
kept_docs, n_echo = Q.drop_echo([echo, P[1]], ledger(), DAY)
check("把账本列一遍的 AI 回复丢掉", n_echo == 1 and kept_docs == [P[1]], str(n_echo))

# 手机没拉到：状态只推进到最后拉成功的时刻；重看那段里报过的决定不再报；推送失败留到下一轮；模型连败提醒一次
L.save(ledger())
Q.save_state({})
SENT.clear()
gap = dict(INJ, refresh_fn=lambda day, end: {"手机": "退出码 3"}, pulled_fn=lambda: ts(f"{DAY} 09:00"),
           send_fn=lambda text, key: SENT.append((key, text)) or {"ok": False, "note": "飞书超时"})
g1 = Q.run(f"{DAY} 11:05", pull=True, say=lambda m: None, **gap)
st_ = Q.load_state()
check("手机没拉到：状态只推进到最后拉成功的 09:00", g1 and st_[DAY]["end"] == ts(f"{DAY} 09:00") and "09:00" in g1["phone_gap"], str(st_.get(DAY)))
check("推送失败：消息留到下一轮", st_.get("pending", {}).get("msg", "").startswith("**白天快报"), str(st_.get("pending")))
ok_send = dict(INJ, refresh_fn=lambda day, end: {}, pulled_fn=lambda: ts(f"{DAY} 13:00"))
g2 = Q.run(f"{DAY} 13:00", pull=True, say=lambda m: None, **ok_send)
check("下一轮：报过的决定不再报（重看的一段）", g2 and g2["answer"]["repeat"] == 1 and not g2["answer"]["decisions"], str(g2 and g2["answer"]))
check("下一轮：把上次没推出去的一起推、清掉", "没推出去的快报" in SENT[-1][1] and "pending" not in Q.load_state(), SENT[-1][1][:80])
ALERTS = []
fail = dict(INJ, judge_fn=lambda p: (_ for _ in ()).throw(RuntimeError("模型挂了")), alert_fn=lambda text, key: ALERTS.append(text),
            rec_fn=lambda a, b: [doc("rec", "14:00", "录音", "公司", "14:00:00 [S1·本人] 下午这段说了点事情")])
for k in range(4):
    Q.run(f"{DAY} {15 + k}:05", pull=False, say=lambda m: None, **fail)
check("模型连续 3 轮没答成：提醒一次（不是每轮）", len(ALERTS) == 1 and Q.load_state()["fails"] == 4, f"{ALERTS} {Q.load_state().get('fails')}")

# ---------------------------------------------------------------- 配置
check("开关名认得", "quick" in features.EXTRA)
check("模型配置有 quick 这一步", "quick" in json.load(open(os.path.join(SCRIPTS, "skel", "llm_config.json"), encoding="utf-8"))["steps"])
check("账本核对的名字去掉「AI 答应：」前缀", D.label("AI 答应：11-12 08:17 核对定时备份，通过后关单") == "11-12 08:17 核对定时备份")

print(f"\n{'全部通过' if not FAILS else f'{len(FAILS)} 项失败：' + '、'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
