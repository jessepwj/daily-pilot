#!/usr/bin/env python3
"""手机上的待办（scripts/phone_todos.py）不碰手机的部分：账本 → 手机 App 的 todos.json，手机上的勾选写回账本（每个只用一次，
走网页标签那条路：tags.jsonl 有记录、账本历史写明是手机上点的、整理能看到反馈），撤销恢复原状态，关掉开关就不导出。python3 scripts/test_phone_todos.py"""
import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


TMP = tempfile.mkdtemp(prefix="dpfull-todos-")
LEDGER = os.path.join(TMP, "理解", "_ledger.json")
os.environ.update(HOME=os.path.join(TMP, "home"), PR_LEGACY="0", PR__PATHS__DATA_ROOT=os.path.join(TMP, "data"),
                  PR__PATHS__STATE_DIR=os.path.join(TMP, "state"), PR_CONFIG=os.path.join(TMP, "config.json"), SKEL_LEDGER=LEDGER)
os.makedirs(os.environ["HOME"], exist_ok=True)
open(os.environ["PR_CONFIG"], "w").write("{}")
sys.path.insert(0, HERE)
import phone_todos as T  # noqa: E402
from skel import ledger as L  # noqa: E402

today = dt.date.today()
d = lambda n: (today - dt.timedelta(days=n)).isoformat()  # noqa: E731
os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
L.save({"items": [
    {"id": "L1", "text": "周五前把报价发给老陈", "who": "本人", "since": d(3), "status": "open", "thread": "报价", "history": []},
    {"id": "L2", "text": "等小周寄回合同", "who": "小周", "since": d(5), "status": "waiting", "thread": "", "history": []},
    {"id": "L3", "text": "查一下发票", "who": "本人", "since": d(1), "status": "open", "owner": "AI", "history": []},
    {"id": "L4", "text": "退押金", "who": "本人", "since": d(9), "status": "open",
     "close_proposal": {"since": d(1), "basis": "聊天里说已经退了", "kind": "money", "verdict": "done"}, "history": []},
    {"id": "L5", "text": "下周再提的事", "who": "本人", "since": d(2), "status": "open", "remind_on": (today + dt.timedelta(days=3)).isoformat(), "history": []},
    {"id": "L6", "text": "昨天办完的", "who": "本人", "since": d(4), "status": "done", "closed": d(1),
     "history": [{"by": "整理", "note": "通话里说办了", "status": "done"}]},
    {"id": "L7", "text": "很久以前关的", "who": "本人", "since": d(40), "status": "done", "closed": d(30), "history": []},
]}, LEDGER)

doc = T.export()
st = {t["id"]: t["state"] for t in doc["items"]}
check("挂着的都在、提醒日没到的不放", set(st) == {"L1", "L2", "L3", "L4"}, st)
check("状态对应：open、waiting 照搬，AI 办的是 ai，待确认关账是 maybe", st == {"L1": "open", "L2": "waiting", "L3": "ai", "L4": "maybe"}, st)
check("排序：maybe 在最前", doc["items"][0]["id"] == "L4", [t["id"] for t in doc["items"]])
l4 = next(t for t in doc["items"] if t["id"] == "L4")
check("maybe 带依据、钱的事标出来、不许诺自动收起", l4["why"] == "聊天里说已经退了" and l4["money_or_promise"] and l4["no_auto"])
check("在等谁：写对方，本人自己的不写", next(t for t in doc["items"] if t["id"] == "L2")["who"] == "小周"
      and next(t for t in doc["items"] if t["id"] == "L1")["who"] == "")
check("最近三天关的进 recent_closed，老的不进", [t["id"] for t in doc["recent_closed"]] == ["L6"], doc["recent_closed"])
check("计数和 auto_confirm_days=0", doc["counts"] == {"mine": 1, "maybe": 1, "waiting": 1, "ai": 1} and doc["auto_confirm_days"] == 0, doc["counts"])

now_ms = int(dt.datetime.now().timestamp() * 1000)
marks = [{"mark": "m1", "id": "L1", "action": "done", "at": now_ms, "text": "报价"},
         {"mark": "m2", "id": "L2", "action": "drop", "at": now_ms + 1},
         {"mark": "m3", "id": "NOPE", "action": "done", "at": now_ms + 2}]
res = T.apply(marks)
led = {x["id"]: x for x in L.load(LEDGER)["items"]}
check("勾选写回：办了 → done、不用做了 → dropped", led["L1"]["status"] == "done" and led["L2"]["status"] == "dropped", res)
check("关掉的记了关账日期", led["L1"].get("closed") == today.isoformat())
h = led["L1"]["history"][-1]
check("账本历史写明是手机上点的", h["by"] == "本人（手机）" and "在手机上" in h["note"] and "网页" not in h["note"], h)
check("账本里没有的编号只记下来", res["not_found"] == ["NOPE"] and len(res["applied"]) == 3, res)
tags = [json.loads(x) for x in open(L.web_tags_path(), encoding="utf-8")]
check("每次勾选也记进网页标签记录（发布前 reapply_web 照它补）", [t["id"] for t in tags] == ["phone-m1", "phone-m2"], tags)
ans = os.path.join(os.environ["PR__PATHS__DATA_ROOT"])
found = [os.path.join(r, f) for r, _, fs in os.walk(ans) for f in fs if f == "answers.jsonl"]
check("整理能看到反馈（answers.jsonl 两条）", found and sum(1 for _ in open(found[0], encoding="utf-8")) == 2, found)

again = T.apply(marks)
check("同一批勾选再来一次：一条都不再用", not again["applied"] and again["already_known"] == 3, again)
check("用过的编号回给手机（marks_applied）", {"m1", "m2", "m3"} <= set(T.export()["marks_applied"]))

T.apply([{"mark": "m4", "id": "L1", "action": "undo", "at": now_ms + 10}])
led = {x["id"]: x for x in L.load(LEDGER)["items"]}
check("撤销：恢复成点之前的 open、关账日期去掉", led["L1"]["status"] == "open" and "closed" not in led["L1"], led["L1"])
T.apply([{"mark": "m5", "id": "L3", "action": "undo", "at": now_ms + 11}])
check("手机上没改过的条目撤销不了", {x["id"]: x for x in L.load(LEDGER)["items"]}["L3"]["status"] == "open")
T.apply([{"mark": "m6", "id": "L2", "action": "open", "at": now_ms + 12}])
check("重新打开：dropped → open", {x["id"]: x for x in L.load(LEDGER)["items"]}["L2"]["status"] == "open")

# 复核第二轮：整理关掉的也能在手机上撤销；「看起来办完了」点「还没」当场生效；recent_closed 写清谁关的、撤回哪；反馈不让 learn 再调模型
led = L.load(LEDGER)
for x in led["items"]:
    if x["id"] == "L6":
        x["history"] = [{"status": "waiting", "mode": "noon", "note": "建账"}, {"status": "done", "mode": "night", "note": "通话里说办了"}]
L.save(led, LEDGER)
rc = {t["id"]: t for t in T.export()["recent_closed"]}
check("recent_closed：整理关的写 ai、撤回到关之前的 waiting", rc["L6"]["how"] == "ai" and rc["L6"]["back"] == "waiting", rc.get("L6"))
check("recent_closed：手机上点的写 user", rc.get("L2", {}).get("how", "user") == "user")
T.apply([{"mark": "m7", "id": "L6", "action": "undo", "at": now_ms + 20}])
check("整理关掉的，手机上撤销 = 放回单子（回到 waiting）", {x["id"]: x for x in L.load(LEDGER)["items"]}["L6"]["status"] == "waiting")
cp_item = {x["id"]: x for x in L.load(LEDGER)["items"]}["L4"]
cp_item_hist_n = len(cp_item.get("history") or [])
led = L.load(LEDGER)
for x in led["items"]:
    if x["id"] == "L4":
        x["close_proposal"]["hist_n"] = cp_item_hist_n
L.save(led, LEDGER)
T.apply([{"mark": "m8", "id": "L4", "action": "open", "at": now_ms + 21}])
l4 = {x["id"]: x for x in L.load(LEDGER)["items"]}["L4"]
check("「看起来办完了」点「还没」：待确认撤回、记一笔不再提、状态不变", "close_proposal" not in l4 and l4["status"] == "open"
      and any(h.get("close_decline") for h in l4["history"]), l4)
check("……手机下一份单子里它回到「我要做」", next(t for t in T.export()["items"] if t["id"] == "L4")["state"] == "open")
rows = [json.loads(x) for x in open(found[0], encoding="utf-8")]
check("反馈记成网页标签同款（source=web、via=phone），learn 不再调模型", all(r["source"] == "web" and r.get("via") == "phone" for r in rows), rows[-1])

# 复核第三轮：「在等别人」点错了撤回；关掉之后又追加的说明行不改「谁关的」；坏了的小账本也不当空账本
T.apply([{"mark": "m11", "id": "L1", "action": "wait", "at": now_ms + 25}, {"mark": "m12", "id": "L1", "action": "open", "at": now_ms + 26}])
check("「在等别人」撤回：回到 open", {x["id"]: x for x in L.load(LEDGER)["items"]}["L1"]["status"] == "open")
led = L.load(LEDGER)
for x in led["items"]:
    if x["id"] == "L6":
        x["status"], x["closed"] = "done", today.isoformat()
        x["history"] += [{"status": "done", "mode": "web", "by": "本人（网页）", "note": "本人标了已办"},
                         {"status": "done", "mode": "close_review", "note": "待确认关账撤回：已经不是挂着的了"}]
L.save(led, LEDGER)
rc = {t["id"]: t for t in T.export()["recent_closed"]}
check("关掉以后追加的说明行不改「谁关的」", rc["L6"]["how"] == "user" and "已办" in rc["L6"]["why"], rc["L6"])

# 复核第四轮
led = L.load(LEDGER)
led["items"].append({"id": "W1", "text": "等老陈回话", "who": "老陈", "since": d(2), "status": "waiting", "history": [{"status": "waiting"}],
                     "close_proposal": {"since": d(1), "basis": "像是回了", "kind": "plain", "verdict": "done", "hist_n": 1}})
led["items"].append({"id": "R1", "text": "重复点的", "who": "本人", "since": d(2), "status": "open", "history": []})
led["items"].append({"id": "D1", "text": "先办了后来不用做", "who": "本人", "since": d(2), "status": "dropped", "closed": today.isoformat(),
                     "history": [{"status": "open"}, {"status": "done", "mode": "night", "note": "整理说办了"},
                                 {"status": "dropped", "mode": "web", "by": "本人（网页）", "note": "本人标了不用做了"}]})
L.save(led, LEDGER)
T.apply([{"mark": "w1", "id": "W1", "action": "open", "at": now_ms + 50}])
w1 = {x["id"]: x for x in L.load(LEDGER)["items"]}["W1"]
check("在等别人的「看起来办完了」点「还没」：照样在等，待确认撤回", w1["status"] == "waiting" and "close_proposal" not in w1, w1)
T.apply([{"mark": "r1", "id": "R1", "action": "done", "at": now_ms + 51}, {"mark": "r2", "id": "R1", "action": "done", "at": now_ms + 52},
         {"mark": "r3", "id": "R1", "action": "undo", "at": now_ms + 53}])
check("重复点「办了」再撤销：一次就回到 open", {x["id"]: x for x in L.load(LEDGER)["items"]}["R1"]["status"] == "open")
rc = {t["id"]: t for t in T.export()["recent_closed"]}
check("先办了、后来本人改成不用做了：算本人那一下", rc["D1"]["how"] == "user" and rc["D1"]["back"] == "open", rc["D1"])
last, before = T._closing({"status": "done", "history": [{"status": "waiting"}, {"status": "done", "mode": "web", "by": "本人（网页）"},
                                                         {"mode": "dream", "note": "只是一句说明"}]})
check("末尾没写状态的说明行不算谁关的", last.get("mode") == "web" and before == "waiting", (last, before))
j = os.path.join(TMP, "x.jsonl")
open(j, "w").write(json.dumps({"_meta": {"v": 1}}) + "\n")
check("新格式只有 _meta：是一本空账", T._really_empty(j))
open(j, "a").write('{"id": "L1", "text": "半')
check("新格式有半行：不是空账", not T._really_empty(j))

calls = []
T._pull_marks, T._push, T._adb_device = (lambda folder, rel=T.MARKS_REL: "failed"), (lambda: calls.append("push") or {"ok": True}), (lambda: False)
open(os.environ["PR_CONFIG"], "w").write("{}")
r = T.sync()
check("手机局域网和数据线都连不上：不白送", calls == [] and r["pushed"].get("skipped"), r)
T._adb_device = lambda: True
T.sync()
check("局域网不通但插着线：照送", calls == ["push"])
calls.clear()
T.sync()
check("送过、什么都没变：下个钟头不再送", calls == [])

# 看连环画时「说一句」：每句只收一次，记成网页反馈框同款（learn 照着改），取走的编号回给手机
said = [{"id": "s-1", "at": now_ms + 60, "day": "2026-12-06", "page": "story/2026-12-06.html", "text": "第 3 格那句话不是我说的"},
        {"id": "s-2", "at": now_ms + 61, "day": "", "page": "story/index.html", "text": "以后别画这么长"}]
check("说一句：两句都收下", T.take_said(said) == 2)
check("说一句：再来一遍不重复收", T.take_said(said) == 0)
rows = [json.loads(x) for x in open(found[0], encoding="utf-8") if '"via": "phone"' in x and '"feedback"' in x]
check("说一句：记成网页反馈框同款，页面写明是连环画、哪一天", len(rows) == 2 and rows[0]["source"] == "web" and rows[0]["kind"] == "feedback"
      and rows[0]["page"]["path"] == "/连环画/2026-12-06.html" and rows[0]["day"] == "2026-12-06" and rows[0]["message_id"].startswith("web-"), rows[:1])
check("说一句：没说哪一天的算交的那天、页面是连环画首页", rows[1]["page"]["path"] == "/连环画/" and rows[1]["day"] == today.isoformat(), rows[1])
check("说一句：取走的编号回给手机", {"s-1", "s-2"} <= set(T.export()["said_received"]))

mt = os.path.getmtime(LEDGER)
T.apply([{"mark": "m9", "id": "NOPE2", "action": "done", "at": now_ms + 30}])
check("什么都没改：账本不重写", os.path.getmtime(LEDGER) == mt)

good = open(LEDGER, encoding="utf-8").read()
os.remove(LEDGER)
try:
    T.export()
    check("账本不见了：不导出（免得把手机上的单子清空）", False)
except T.LedgerUnreadable:
    check("账本不见了：不导出（免得把手机上的单子清空）", True)
r = T.apply([{"mark": "m10", "id": "L1", "action": "done", "at": now_ms + 40}])
check("账本不见了：勾选不写、不算用过（下次再用）", r.get("ok") is False and "m10" not in T._load_state()["applied"] and not os.path.exists(LEDGER), r)
open(LEDGER, "w", encoding="utf-8").write(good[:len(good) // 3])
r = T.apply([{"mark": "m10", "id": "L1", "action": "done", "at": now_ms + 40}])
check("账本坏了（截断）：读出来是空的也不当空账本，不动", r.get("ok") is False and open(LEDGER, encoding="utf-8").read() == good[:len(good) // 3], r)
open(LEDGER, "w", encoding="utf-8").write(json.dumps({"items": []}))
check("真的是一本空账：照常导出（空单）", T.export()["items"] == [])
open(LEDGER, "w", encoding="utf-8").write(good)
check("账本回来以后那一下照用", T.apply([{"mark": "m10", "id": "L1", "action": "done", "at": now_ms + 40}])["applied"] == ["m10"])

open(os.environ["PR_CONFIG"], "w").write(json.dumps({"phone_todos": {"enabled": False}}))
import importlib  # noqa: E402
import prconfig  # noqa: E402
importlib.reload(prconfig)
check("开关关着：不导出（Daily Pilot 推连环画时也不碰手机上的待办单）", not T.enabled())

# 完整档 _push() 覆盖 P.load_config 时必须透传 strict=True 等参数，不能在 _skip_auto_push 里报 TypeError 被吞掉
dp_repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
if os.path.isfile(os.path.join(dp_repo, "daily_pilot", "story", "push.py")):
    import subprocess  # noqa: E402
    dp_home = os.path.join(TMP, "dp-home")
    os.makedirs(dp_home, exist_ok=True)
    open(os.path.join(dp_home, "config.json"), "w", encoding="utf-8").write(json.dumps({"story": {"phone_sync": False}}))
    open(os.path.join(dp_home, "devices.json"), "w", encoding="utf-8").write(json.dumps({"devices": {"main": {"model": "test"}}}))
    captured = []
    orig_dp, orig_push = T._dp, T._push
    import importlib as _il  # noqa: E402
    _pt = _il.reload(T)
    _pt._dp = lambda code, timeout=180: captured.append(code) or {"ok": True}
    _pt._push()
    _pt._dp = orig_dp
    check("完整档 _push() 产出可探测代码", len(captured) == 1 and "P.push_todos(" in captured[0], captured)
    probe = "import json\n" + captured[0].replace("P.push_todos(get_vault_dir(), allow_adb=True)", "{'skip': P._skip_auto_push()}")
    env = {**os.environ, "PYTHONPATH": dp_repo, "DAILY_PILOT_HOME": dp_home, "PYTHONUTF8": "1"}
    res_ok = json.loads(subprocess.check_output([sys.executable, "-c", probe], env=env, text=True).strip())
    check("完整档 _push() 透传 strict=True：story.phone_sync=false 时不跳过待办推送", res_ok["skip"] is None, res_ok)
    open(os.path.join(dp_home, "config.json"), "w", encoding="utf-8").write("{")
    res_bad = json.loads(subprocess.check_output([sys.executable, "-c", probe], env=env, text=True).strip())
    check("完整档 _push() 遇到损坏配置仍停止推送", isinstance(res_bad["skip"], dict) and res_bad["skip"].get("skipped") is True, res_bad)

print(json.dumps({"failed": FAILS}, ensure_ascii=False) if FAILS else "全部通过")
sys.exit(1 if FAILS else 0)
