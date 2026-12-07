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

open(os.environ["PR_CONFIG"], "w").write(json.dumps({"phone_todos": {"enabled": False}}))
import importlib  # noqa: E402
import prconfig  # noqa: E402
importlib.reload(prconfig)
check("开关关着：不导出（Daily Pilot 推连环画时也不碰手机上的待办单）", not T.enabled())

print(json.dumps({"failed": FAILS}, ensure_ascii=False) if FAILS else "全部通过")
sys.exit(1 if FAILS else 0)
