"""test_hidden_dup：新建账本条目之前的查重要把「还没到提醒日、在页面上隐藏」的挂着的条目也算进去（2026-10-21 第 2 条）。
起因（10-20）：L20261019-14（open，remind_on 10-26，页面上看不见它，研判也不给它编号）和研判新建的 L20261020-11 是同一件事——
「约 10-26 告诉陆远升级高级版和补差价金额」对「约 10-26 告诉陆远升级高级版和补差价的金额，本人要求到时直接发飞书提醒他」，文字相似 0.73，没到 SIM_NEW（0.75），agent_todo.land 就新建了一条。
  一、ledger.find_hidden_dup：隐藏的条目相似 ≥ 0.6 算同一件事；有旁证（同一个提醒日 / 同一个所属事件加同一个人）≥ 0.5 算；没有旁证的 0.5~0.6 不算；不隐藏的、已关的、不同的事不算
  二、agent_todo.land（真出事的那条路）：隐藏条目在，不新建，提醒挂在它身上
  三、ledger.plan_update：edit 给的新条目和隐藏条目是同一件事 → 并进去（merge），不新建
  四、ledger_gate.find_existing：同一个提醒日的旁证
  五、ledger.add_tasks（学反馈新建待办）：同一个提醒日的旁证
全在内存里，不碰账本文件和外接盘，不调模型。
  cd scripts && python3 -m skel.test_hidden_dup
"""
import copy
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="hidden-dup-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")

from skel import agent_todo as A  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_gate as G  # noqa: E402

FAILS = []
DAY = "2026-10-20"
HID_TEXT = "约 10-26 告诉陆远升级高级版和补差价金额"                                   # L20261019-14 当时的文字
NEW_TEXT = "约 10-26 告诉陆远升级高级版和补差价的金额，本人要求到时直接发飞书提醒他"      # 研判 C9 的文字


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {str(info)[:300]}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def item(iid, text, **kw):
    d = {"id": iid, "text": text, "who": "本人", "since": "2026-10-19", "status": "open", "thread": "软件订阅合买", "last_reported": "", "last_checked": "2026-10-20 noon",
         "history": [{"day": "2026-10-19", "mode": "night", "change": "new", "note": "微信 12:56", "status": "open"}]}
    d.update(kw)
    return d


def hidden_ledger(**kw):
    return {"version": 1, "items": [item("L20261019-14", HID_TEXT, remind_on="2026-10-26", **kw)]}


def t_find():
    items = hidden_ledger()["items"]
    check("相似度确实落在 SIM_NEW 之下（0.73），这才是 10-20 重复建条的原因", 0.7 < L.sim(HID_TEXT, NEW_TEXT) < L.SIM_NEW, L.sim(HID_TEXT, NEW_TEXT))
    hit = L.find_hidden_dup(items, NEW_TEXT, DAY)
    check("隐藏条目（remind_on 10-26 > 今天）相似 0.73 ≥ 0.6 → 认成同一件事", hit is not None and hit["id"] == "L20261019-14")
    check("提醒日已到的（remind_on ≤ 今天）不算隐藏：这个函数不管它（它在 open_items 里，本来就走原来的查重）", L.find_hidden_dup([dict(items[0], remind_on="2026-10-20")], NEW_TEXT, DAY) is None)
    check("已关掉的隐藏条目不算", L.find_hidden_dup([dict(items[0], status="done")], NEW_TEXT, DAY) is None)
    check("不同的事不算（相似度低）", L.find_hidden_dup(items, "给老陈发拍摄安排", DAY) is None)
    mid = "到 10-26 提醒我跟陆远说升级的差价"           # 相似度 0.5~0.6 之间
    sc = L.sim(HID_TEXT, mid)
    check("（前提）这条测试文字相似度在 0.5~0.6 之间", 0.5 <= sc < 0.6, sc)
    check("相似 0.5~0.6、没有旁证：不算同一件事（宁可多一条，不误并）", L.find_hidden_dup(items, mid, DAY) is None)
    check("同一个提醒日是旁证：0.5 起就算", L.find_hidden_dup(items, mid, DAY, remind_on="2026-10-26") is not None)
    check("提醒日不同不是旁证", L.find_hidden_dup(items, mid, DAY, remind_on="2026-10-27") is None)
    check("同一个所属事件 + 同一个人是旁证", L.find_hidden_dup(items, mid, DAY, who="本人", thread="软件订阅合买") is not None)
    check("所属事件相同但是人不同：不是旁证", L.find_hidden_dup(items, mid, DAY, who="陆远", thread="软件订阅合买") is None)
    check("所属事件是脚本给的统称（AI 代办）：同名不是旁证", L.find_hidden_dup([dict(items[0], thread="AI 代办")], mid, DAY, who="本人", thread="AI 代办") is None)
    ai = dict(items[0], owner="AI")
    ai.pop("remind_on")
    check("交给 AI 办的（owner=AI）也算隐藏", L.find_hidden_dup([ai], NEW_TEXT, DAY) is not None)
    check("since 在今天之后的不算", L.find_hidden_dup([dict(items[0], since="2026-10-25")], NEW_TEXT, DAY) is None)


def t_land():
    """真出事的那条路：研判 C9 交给 AI 一个「提醒」，候选待办没有账本编号，land 按文字找账本条目。"""
    led = hidden_ledger()
    row = {"id": "C9", "kind_of": "todo", "text": NEW_TEXT, "who": "本人", "ledger_id": "",
           "action": {"kind": "提醒", "when": "2026-10-26", "text": "今天要告诉陆远升级高级版，并说明补差价金额"}, "owner_decides": True}
    before = copy.deepcopy(led)
    new, ch = A.land(led, [row], DAY, "night")
    check("land：纯函数，不改传进来的账本", led == before)
    check("land：隐藏的 L20261019-14 在，不再新建一条（账本还是 1 条）", len(new["items"]) == 1, [x["id"] for x in new["items"]])
    x = new["items"][0]
    check("land：提醒挂在 L20261019-14 上：remind_on、prepared、history 记一笔，不变成 AI 的条目",
          x["id"] == "L20261019-14" and x["remind_on"] == "2026-10-26" and x["prepared"]["kind"] == "提醒" and "owner" not in x and x["history"][-1]["mode"] == "agent", str(x))
    check("land：变更列表是 progress（挂到已有的），不是 new", [c["change"] for c in ch] == ["progress"] and ch[0]["id"] == "L20261019-14", str(ch))
    # 不是同一件事照旧新建
    other = dict(row, id="C8", text="给老陈发拍摄安排的飞书", action={"kind": "提醒", "when": "2026-10-27", "text": "x"})
    n2, _ = A.land(led, [other], DAY, "night")
    check("land：不同的事照旧新建", len(n2["items"]) == 2)
    # 再跑一遍（下一轮又研判到）不重复
    n3, c3 = A.land(new, [row], DAY, "night")
    check("land：重发不再变", c3 == [] and len(n3["items"]) == 1)
    # board() 也用同一个查找：这件事是「已设提醒」挂在 L20261019-14 上，不是另一条
    rows = A.board(new, [row], DAY, only_new=False)
    check("board：这条在 AI 替你办里算已备好（挂的是 L20261019-14），不会再因为找不到账本条目而另写一行「已设提醒」", [r["state"] for r in rows] == ["已备好"] and rows[0]["ledger_id"] == "L20261019-14", str(rows))


def t_plan_update():
    led = hidden_ledger()
    ed = {"threads": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [],
          "ledger": [{"ledger_id": "", "text": NEW_TEXT, "who": "本人", "status": "open", "change": "new", "note": "本人 10-20 说到时发飞书提醒", "show": True}]}
    new, ch = L.plan_update(led, ed, DAY, "night")
    check("plan_update：edit 给的新条目和隐藏的 L20261019-14 是同一件事 → 并进去，不新建", len(new["items"]) == 1 and any(c["op"] == "merge" and c["id"] == "L20261019-14" for c in ch), str(ch))
    check("plan_update：并进去记一笔 history（进展），状态不动", new["items"][0]["status"] == "open" and new["items"][0]["history"][-1]["change"] == "progress")
    ed2 = {"threads": [], "decisions": [], "todos": [], "questions": [], "people": [], "misc": [],
           "ledger": [{"ledger_id": "", "text": "给老陈发拍摄安排的飞书", "who": "本人", "status": "open", "change": "new", "note": "", "show": True}]}
    n2, _ = L.plan_update(led, ed2, DAY, "night")
    check("plan_update：不同的事照旧新建", len(n2["items"]) == 2)
    # 放出的待办没有账本条目（脚本补）这一条路
    ed3 = {"threads": [], "decisions": [], "questions": [], "people": [], "misc": [], "ledger": [],
           "todos": [{"text": NEW_TEXT, "who": "本人", "thread": "T0", "show": True, "status": "未办", "kind": "提醒", "ledger_id": ""}]}
    n3, c3 = L.plan_update(led, ed3, DAY, "night")
    check("plan_update：放出的待办 edit 没给账本条目，脚本补的时候也先认隐藏的那条，不新建", len(n3["items"]) == 1 and any(c["op"] == "touch" and c["id"] == "L20261019-14" for c in c3), str(c3))


def t_gate():
    mid = "到 10-26 提醒我跟陆远说升级的差价"
    led = hidden_ledger()
    c = {"text": mid, "who": "本人", "obj": {"remind_on": "2026-10-26"}}
    ex, sc = G.find_existing(led, c, DAY, "")
    check("ledger_gate：同一个提醒日的旁证，隐藏的条目 0.5 起认成同一件事（并进去）", ex is not None and ex["id"] == "L20261019-14", (ex, sc))
    ex2, _ = G.find_existing(led, {"text": mid, "who": "本人", "obj": {}}, DAY, "")
    check("ledger_gate：没有旁证的 0.5~0.6 不认", ex2 is None)


def t_add_tasks():
    mid = "到 10-26 提醒我跟陆远说升级的差价"
    led = hidden_ledger()
    new, added = L.add_tasks(led, [{"text": mid, "source": "web-1", "day": DAY, "owner": "本人", "remind_on": "2026-10-26", "kind": "提醒"}])
    check("add_tasks（学反馈新建待办）：同一个提醒日的旁证，并进隐藏的条目、不新建", added == [] and len(new["items"]) == 1 and new["items"][0]["history"][-1]["mode"] == "learn", str(added))
    new2, added2 = L.add_tasks(led, [{"text": mid, "source": "web-1", "day": DAY, "owner": "本人", "remind_on": "2026-10-30", "kind": "提醒"}])
    check("add_tasks：提醒日不同就是另一件事，新建", len(added2) == 1 and len(new2["items"]) == 2)


def main():
    for name, fn in (("find_hidden_dup", t_find), ("land", t_land), ("plan_update", t_plan_update), ("ledger_gate", t_gate), ("add_tasks", t_add_tasks)):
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
