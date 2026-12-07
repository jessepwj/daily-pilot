"""test_edit：核对 skel/edit.py（综合判断的规整、核对、修补）、skel/ledger.py（待办账本）、开关的纯逻辑。不读硬盘上的真数据、不调模型
（重做一次的流程用假的 ask 走一遍）。
  cd scripts && python3 -m skel.test_edit
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import copy
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core  # noqa: E402


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0

COMP = {"decisions": [{"text": "周日培训不做", "time": "11:32", "with": "老陈", "src": "B04", "quote": "那就确定不做", "ids": ["a1"]},
                      {"text": "同意王姐留饭", "time": "17:31", "with": "王姐", "src": "微信", "quote": "要的", "ids": ["a2"]}],
        "todos": [{"text": "通知已付费的两人退钱", "who": "老陈", "when": "", "kind": "待办", "src": "B04", "quote": "", "ids": ["a1"]},
                  {"text": "把钱转给吴洋，每号每月 200 元", "who": "本人", "when": "", "kind": "承诺", "src": "微信吴洋", "quote": "我把钱转给他", "ids": ["a3"]}]}


def good():
    return E.norm_edit({
        "headline": "一句话", "threads": [
            {"id": "T1", "title": "培训取消", "time": "10:26–11:44", "place": "公司", "who": "老陈", "summary": "定了不做。", "result": "周日培训不做，已付费两人退钱", "anchor": "11:32", "steps": [{"time": "11:32", "text": "定了"}], "level": "main", "ids": ["a1"]},
            {"id": "T2", "title": "接王姐", "time": "17:26–19:12", "place": "", "who": "王姐", "summary": "每天固定。", "result": "", "anchor": "17:31", "steps": [], "level": "routine", "ids": ["a2"]},
            {"id": "T3", "title": "账号费用", "time": "17:15–19:54", "place": "微信", "who": "吴洋", "summary": "定了每号 200。", "result": "账号经吴洋转付，每号每月 200 元", "anchor": "17:30", "steps": [], "level": "main", "ids": ["a3"]}],
        "decisions": [{"text": "周日培训不做", "thread": "T1", "time": "11:32", "with": "老陈", "src": "B04", "quote": "那就确定不做", "ids": ["a1"], "status": "定了", "show": True, "fold_reason": ""},
                      {"text": "同意王姐留饭", "thread": "T2", "time": "17:31", "with": "王姐", "src": "微信", "quote": "要的", "ids": ["a2"], "status": "定了", "show": False, "fold_reason": "每天固定的事，已办"}],
        "todos": [{"text": "通知已付费的两人退钱", "thread": "T1", "who": "老陈", "when": "", "kind": "待办", "src": "B04", "quote": "", "ids": ["a1"], "show": False, "fold_reason": "老陈已办"},
                  {"text": "把钱转给吴洋，每号每月 200 元", "thread": "T3", "who": "本人", "when": "", "kind": "承诺", "src": "微信吴洋", "quote": "我把钱转给他", "ids": ["a3"], "show": True, "fold_reason": "", "ledger_id": ""}],
        "questions": [{"q": "钱转给吴洋了吗？", "thread": "T3", "about": "", "why": "没转就是待办"}],
        "ledger": [{"ledger_id": "", "text": "把钱转给吴洋", "who": "本人", "status": "open", "change": "new", "note": "微信吴洋", "show": True}],
        "people": [], "misc": []})


def codes(issues, sev=None):
    return sorted(i["code"] for i in issues if sev is None or i["sev"] == sev)


def main():
    # 账本指到临时文件：AI 代办开着时，飞书正文会读账本，不指开的话读到的是真账本，「另有 N 条…」那两条检查就随真数据变（2026-10-20）
    os.environ["SKEL_LEDGER"] = os.path.join(tempfile.mkdtemp(prefix="skel-edit-test-"), "_ledger.json")
    # 1 干净的输出：没有严重问题，候选一一对上
    ed = good()
    iss, mp = E.analyze(COMP, ed, [], {"a1", "a2", "a3"})
    check("干净的输出没有严重问题", not E.severe(iss), str(codes(iss)))
    check("决定、待办都对上了候选", len(mp["decisions"]) == 2 and len(mp["todos"]) == 2, str(mp))

    # 2 问题挂在已办的条目上（折叠原因写已办）→ 严重
    ed = good()
    ed["questions"] = [{"q": "退款通知了吗？", "thread": "T1", "about": "通知已付费的两人退钱", "why": "已办就不用管"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("问题挂在折叠成已办的待办上：严重", "question_on_done" in codes(iss, "severe"), str(codes(iss)))

    # 3 账本里是 done 的待办上挂问题 → 严重
    ed = good()
    ed["todos"][1]["ledger_id"] = "L1"
    ed["ledger"] = [{"ledger_id": "L1", "text": "把钱转给吴洋", "who": "本人", "status": "done", "change": "done", "note": "已转", "show": False}]
    ed["questions"] = [{"q": "钱转了吗？", "thread": "T3", "about": "把钱转给吴洋", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, ["L1"], None)
    check("问题挂在账本里已 done 的待办上：严重", "question_on_done" in codes(iss, "severe"), str(codes(iss)))

    # 4 问题挂在每天固定的主线上 → 严重
    ed = good()
    ed["questions"] = [{"q": "接王姐了吗？", "thread": "T2", "about": "", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("问题挂在 routine 主线上：严重", "question_on_routine" in codes(iss, "severe"), str(codes(iss)))

    # 5 候选丢了 → 严重；repair 补回折叠的
    ed = good()
    ed["todos"] = [t for t in ed["todos"] if t["text"] != "把钱转给吴洋，每号每月 200 元"]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("成稿里的待办没有着落：严重", codes(iss, "severe") == ["lost_todo"], str(codes(iss)))
    reps = E.repair(COMP, ed, iss)
    iss2, _ = E.analyze(COMP, ed, [], None)
    check("repair 补回后核对通过，补的是折叠的", not E.severe(iss2) and any(t["text"].startswith("把钱转给吴洋") and not t["show"] for t in ed["todos"]) and len(reps) == 1, str(reps))
    check("补回的条目挂在 T0，T0 主线自动建出来", any(t["id"] == "T0" for t in ed["threads"]))

    # 6 quote 被改了：照候选恢复（一字不差）
    ed = good()
    ed["decisions"][0]["quote"] = "那就确定不做了吧"
    iss, _ = E.analyze(COMP, ed, [], None)
    check("quote 和候选不一致：恢复成候选的", ed["decisions"][0]["quote"] == "那就确定不做" and "quote_changed" in codes(iss, "fixed"), str(codes(iss)))

    # 7 ids 不存在：去掉
    ed = good()
    ed["threads"][0]["ids"] = ["a1", "zzz"]
    ed["decisions"][0]["ids"] = ["zzz"]
    iss, _ = E.analyze(COMP, ed, [], {"a1", "a2", "a3"})
    check("不存在的 ids 去掉", ed["threads"][0]["ids"] == ["a1"] and ed["decisions"][0]["ids"] == [], str(codes(iss)))

    # 8 问题超过 3 个：只留 3 个；问题的 thread 不存在：改挂到问的那条所在的主线
    ed = good()
    ed["questions"] = [{"q": f"问题{i}", "thread": "T3", "about": "", "why": "x"} for i in range(5)]
    ed["questions"][0].update(thread="T9", about="把钱转给吴洋")
    iss, _ = E.analyze(COMP, ed, [], None)
    check("问题超过 3 个只留 3 个", len(ed["questions"]) == 3 and "too_many_questions" in codes(iss, "fixed"))
    check("问题的 thread 不存在：改挂到问的那条待办所在的 T3", ed["questions"][0]["thread"] == "T3" and "question_thread" in codes(iss, "fixed"), str(codes(iss)))

    # 9 同一条待办既放出又问「办没办」：脚本自动改成 待确认、不放出，并记下来（不再只警告）
    ed = good()
    ed["questions"] = [{"q": "钱转了吗？", "thread": "T3", "about": "把钱转给吴洋", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    td = next(t for t in ed["todos"] if t["text"].startswith("把钱转给吴洋"))
    check("放出的待办上挂「办没办」的问题：改成待确认、不放出，记 fixed", td["status"] == "待确认" and not td["show"] and "question_on_shown_todo" in codes(iss, "fixed") and not E.severe(iss), str(codes(iss)))
    iss_b, _ = E.analyze(COMP, ed, [], None)
    check("再核一遍（check 步）不再有 fixed：改动是幂等的", not codes(iss_b, "fixed"), str(codes(iss_b)))
    ed["todos"][1]["fold_reason"] = "已转告待确认"       # 折叠原因里有「已转告」，待确认的不算已办
    iss_c, _ = E.analyze(COMP, ed, [], None)
    check("待确认的待办折叠原因里写了「已…」也不算已办（问题不被当成严重）", not E.severe(iss_c), str(codes(iss_c)))

    # 9b status=待确认 却 show=true → 改成不放出
    ed = good()
    ed["todos"][1].update(status="待确认", show=True)
    iss, _ = E.analyze(COMP, ed, [], None)
    check("待确认却 show=true：改成不放出", not ed["todos"][1]["show"] and "todo_unconfirmed" in codes(iss, "fixed") and ed["todos"][1]["fold_reason"], str(codes(iss)))

    # 9c main 超过 5 件：多的降成 minor
    ed = good()
    for k in range(4, 9):
        ed["threads"].append({"id": f"T{k}", "title": f"事{k}", "time": "", "anchor": "", "place": "", "who": "", "result": "r", "summary": "", "steps": [], "level": "main", "ids": []})
    iss, _ = E.analyze(COMP, ed, [], None)
    check("main 超过 5 件：降到 5 件，记 fixed", sum(1 for t in ed["threads"] if t["level"] == "main") == 5 and codes(iss, "fixed").count("main_many") == 2 and {"T1", "T3"} <= {t["id"] for t in ed["threads"] if t["level"] == "main"}, str(codes(iss)))

    # 9d 问题的 about 对不上任何条目：留在它自己的 thread 上；thread 不存在或是零散时按内容挂到最像的那件事，认不出才 T0
    ed = good()
    ed["questions"] = [{"q": "给吴洋的钱是每号每月 200 元那笔吗？", "thread": "T3", "about": "完全对不上的一句话", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("about 对不上：问题留在原来的 T3，不丢进零散，只警告", ed["questions"][0]["thread"] == "T3" and "question_about" in codes(iss, "warn") and not any(t["id"] == "T0" for t in ed["threads"]), str(codes(iss)))
    ed = good()
    ed["questions"] = [{"q": "给吴洋转账的每号每月 200 元是哪笔？", "thread": "T0", "about": "", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("thread 是 T0 又没 about：按内容挂到最像的 T3（账号费用）", ed["questions"][0]["thread"] == "T3" and "question_thread" in codes(iss, "fixed") and not any(t["id"] == "T0" for t in ed["threads"]), str(ed["questions"]) + str(codes(iss)))
    ed = good()
    ed["questions"] = [{"q": "天气怎么样", "thread": "T9", "about": "", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, [], None)
    check("实在认不出才挂 T0", ed["questions"][0]["thread"] == "T0", str(ed["questions"]))
    ed = good()
    ed["ledger"] = [{"ledger_id": "L7", "text": "把钱转给吴洋（挂着的）", "who": "本人", "status": "open", "change": "progress", "note": "", "show": False}]
    ed["questions"] = [{"q": "转给吴洋的钱是这笔吗？", "thread": "T3", "about": "把钱转给吴洋（挂着的 L7", "why": "x"}]
    iss, _ = E.analyze(COMP, ed, ["L7"], None)
    check("about 指的是账本里挂着的事：不报 about 警告", "question_about" not in codes(iss), str(codes(iss)))

    # 10 挂着的事没处理：警告
    ed = good()
    iss, _ = E.analyze(COMP, ed, ["L9"], None)
    check("挂着的事没处理：警告", "ledger_unhandled" in codes(iss, "warn"))

    # 11 重做一次的流程（假的 ask）：第一次有严重问题，第二次修好 → 采用第二次；第二次还不行 → repair
    import understand as U
    bad_raw = {"headline": "h", "threads": [{"id": "T1", "title": "a", "level": "main", "time": "10:00–11:00", "summary": "s"}],
               "decisions": [], "todos": [], "questions": [], "ledger": []}      # 候选全丢
    good_raw = {k: v for k, v in good().items()}
    calls = []

    def fake_ask(run, step, label, prompt, as_json=False, model=None, effort=None):
        calls.append(label)
        return (bad_raw if len(calls) == 1 else good_raw), {"cost": 0.1, "calls": 1}

    class FakeRun:
        day, mode, cutoff, run_id, cutoff_txt, out = "2026-10-14", "night", None, "t", "24:00", tempfile.mkdtemp()

        def p(self, *a):
            return os.path.join(self.out, *a)

        def record(self, **kw):
            pass

    old = (U.ask, U.build_prompt, U.valid_event_ids, U.comp_hash, L.load, U.M.write)
    os.makedirs(FakeRun.out, exist_ok=True)
    U.ask, U.build_prompt, U.valid_event_ids, U.comp_hash = fake_ask, (lambda *a, **k: "P"), (lambda r: None), (lambda p: "h")
    L.load = lambda p=None: {"version": 1, "items": []}
    try:
        U._edit(FakeRun(), COMP)
        saved = U.core.load_json(FakeRun().p("05b_综合.json"))
        check("第一次丢了候选 → 带着问题清单重做一次（共 2 次调用）", calls == ["edit", "edit（重做）"], str(calls))
        check("采用重做后的结果，_meta 记了 attempts=2、没有脚本修补", saved["_meta"]["attempts"] == 2 and not saved["_meta"]["repairs"])
        calls.clear()
        good_raw = bad_raw          # 两次都不行
        U._edit(FakeRun(), COMP)
        saved = U.core.load_json(FakeRun().p("05b_综合.json"))
        check("两次都丢候选 → 最多重做一次，剩下的脚本补（4 条补回）", calls == ["edit", "edit（重做）"] and len(saved["_meta"]["repairs"]) == 4, str(saved["_meta"]["repairs"]))
    finally:
        U.ask, U.build_prompt, U.valid_event_ids, U.comp_hash = old[:4]
        L.load = old[4]

    # 12 账本
    led = {"version": 1, "items": []}
    ed = good()
    new, ch = L.plan_update(led, ed, "2026-10-14", "night")
    check("账本：new 加进去、这次放出的 last_reported 记这次", len(new["items"]) == 1 and new["items"][0]["last_reported"] == "2026-10-14 night" and new["items"][0]["thread"] == "账号费用", str(new["items"]))
    check("试运行（plan_update）不改传进去的账本", led == {"version": 1, "items": []})
    lid = new["items"][0]["id"]
    ed2 = good()
    ed2["ledger"] = [{"ledger_id": lid, "text": "把钱转给吴洋", "who": "本人", "status": "open", "change": "unchanged", "note": "", "show": False}]
    ed2["todos"][1].update(ledger_id=lid, show=False, fold_reason="中午报过没变化")
    new2, ch2 = L.plan_update(new, ed2, "2026-10-14", "night")
    check("账本：同一天中午报过、凌晨没变化的，last_reported 不变、last_checked 更新", new2["items"][0]["last_reported"] == "2026-10-14 night" and new2["items"][0]["last_checked"] == "2026-10-14 night" and len(new2["items"]) == 1)
    new2b, _ = L.plan_update(new, ed2, "2026-10-15", "noon")
    check("账本：第二天没变化也不改 last_reported（还是首次报的那次）", new2b["items"][0]["last_reported"] == "2026-10-14 night" and new2b["items"][0]["last_checked"] == "2026-10-15 noon")
    ed3 = good()
    ed3["ledger"] = [{"ledger_id": lid, "text": "把钱转给吴洋", "who": "本人", "status": "done", "change": "done", "note": "已转", "show": False}]
    ed3["todos"][1].update(ledger_id=lid, show=False)
    new3, _ = L.plan_update(new, ed3, "2026-10-15", "noon")
    check("账本：done 更新状态并记 history，不再算挂着的", new3["items"][0]["status"] == "done" and new3["items"][0]["history"][-1]["change"] == "done" and not L.open_items(new3, "2026-10-15"))
    ed4 = good()
    new4, _ = L.plan_update(new, ed4, "2026-10-14", "night")
    check("账本：同一次整理重发（--force）不重复加条目", len(new4["items"]) == 1)
    check("edit 看到的挂着的事：这天之前（含同一天中午）open、waiting 的，不含之后的", len(L.open_items(new, "2026-10-14")) == 1 and not L.open_items(new, "2026-10-13"))
    ed5 = good()
    ed5["ledger"] = []                    # edit 没给账本条目，但放出了待办：脚本补
    new5, ch5 = L.plan_update({"version": 1, "items": []}, ed5, "2026-10-14", "night")
    check("账本：放出的待办没有账本条目，脚本补一条", len(new5["items"]) == 1 and "脚本补" in str(ch5))

    # 12b 已关闭（done、dropped）的条目 edit 不许改（2026-10-17：试运行里 edit 把本人标了「不用做了」的 L20261016-08 改成了 done）
    def mk_item(i, text, status, closed=""):
        it = {"id": i, "text": text, "who": "本人", "since": "2026-10-16", "status": status, "thread": "", "last_reported": "2026-10-16 night", "last_checked": "2026-10-16 night",
              "history": [{"day": "2026-10-16", "mode": "night", "change": "new", "note": "", "status": "open"}]}
        if closed:
            it["closed"] = closed
            it["history"].append({"day": closed, "mode": "learn", "change": status, "note": "本人在反馈里说的", "status": status, "source": "om_x"})
        return it

    led_c = {"version": 1, "items": [mk_item("L1", "问老陈对账号成本的看法", "dropped", "2026-10-17"), mk_item("L2", "取消抖音上的退货单", "done", "2026-10-17"),
                                     mk_item("L3", "回复贺静宇的报价", "open"), mk_item("L4", "给旧站续费", "open"), mk_item("L5", "问任勇的报价", "waiting")]}
    led_c0 = copy.deepcopy(led_c)
    ed_c = {"threads": [], "todos": [], "ledger": [
        {"ledger_id": "L1", "text": "问老陈对账号成本的看法", "who": "本人", "status": "done", "change": "done", "note": "本人说账号成本不用管了", "show": False},
        {"ledger_id": "L2", "text": "取消抖音上的退货单", "who": "本人", "status": "open", "change": "progress", "note": "今天又出现同一件事", "show": False},
        {"ledger_id": "L3", "text": "回复贺静宇的报价", "who": "本人", "status": "waiting", "change": "progress", "note": "等对方回", "show": False},
        {"ledger_id": "L4", "text": "给旧站续费", "who": "本人", "status": "done", "change": "done", "note": "续费了", "show": False},
        {"ledger_id": "L5", "text": "问任勇的报价", "who": "本人", "status": "open", "change": "progress", "note": "", "show": False}]}
    new_c, ch_c = L.plan_update(led_c, ed_c, "2026-10-18", "noon")
    by_c = {x["id"]: x for x in new_c["items"]}
    check("账本：dropped 的条目遇到 change=done，仍是 dropped，closed 不动", by_c["L1"]["status"] == "dropped" and by_c["L1"]["closed"] == "2026-10-17", str(by_c["L1"]))
    check("账本：dropped 的条目只记 history（写明 edit 给了什么）和 last_checked", len(by_c["L1"]["history"]) == len(led_c0["items"][0]["history"]) + 1 and by_c["L1"]["history"][-1]["change"] == "done"
          and by_c["L1"]["history"][-1]["status"] == "dropped" and "dropped" in by_c["L1"]["history"][-1]["note"] and "done" in by_c["L1"]["history"][-1]["note"] and "本人说账号成本不用管了" in by_c["L1"]["history"][-1]["note"]
          and by_c["L1"]["last_checked"] == "2026-10-18 noon", str(by_c["L1"]["history"][-1]))
    check("账本：done 的条目遇到 progress（edit 想标 open），仍是 done，closed 不动", by_c["L2"]["status"] == "done" and by_c["L2"]["closed"] == "2026-10-17" and by_c["L2"]["history"][-1]["status"] == "done", str(by_c["L2"]))
    check("账本：open 的条目 change=progress 给 waiting → waiting（照常改）", by_c["L3"]["status"] == "waiting" and "closed" not in by_c["L3"] and by_c["L3"]["history"][-1]["note"] == "等对方回")
    check("账本：open 的条目 change=done → done、closed 记这天（照常改）", by_c["L4"]["status"] == "done" and by_c["L4"]["closed"] == "2026-10-18" and by_c["L4"]["history"][-1]["status"] == "done")
    check("账本：没关闭的 waiting 条目 change=progress、edit 给 open → 按 edit 给的改成 open（照常改，只拦已关闭的）", by_c["L5"]["status"] == "open" and "closed" not in by_c["L5"])
    by_ch = {c["id"]: c for c in ch_c}
    check("账本：被拦下的两条在变更列表里是 touch，前后状态相同，why 写明状态不动；照常改的是 update", by_ch["L1"]["op"] == "touch" and by_ch["L1"]["status_before"] == by_ch["L1"]["status_after"] == "dropped" and "状态不动" in by_ch["L1"]["why"]
          and by_ch["L2"]["op"] == "touch" and by_ch["L3"]["op"] == "update" and by_ch["L4"]["op"] == "update", str(ch_c))
    check("账本：plan_update 不改传进去的账本（已关闭条目也是）", led_c == led_c0)
    ed_c["ledger"] = [{"ledger_id": "L1", "text": "问老陈对账号成本的看法", "who": "本人", "status": "open", "change": "new", "note": "又提到", "show": True}]
    new_c2, _ = L.plan_update(led_c, ed_c, "2026-10-18", "noon")
    check("账本：change=new 带着已关闭条目的编号也不重开（只刷新 last_checked、放出的记 last_reported）", {x["id"]: x for x in new_c2["items"]}["L1"]["status"] == "dropped" and len(new_c2["items"]) == 5)
    # 本人明确说的重开路径保持能用：learn 反馈里说「还在等」、网页标签「还在等」「撤销」
    led_r = copy.deepcopy(led_c0)
    it, why = L.learn_apply(led_r, {"ledger_id": "L1", "text": "", "change": "waiting", "note": "老陈其实还没回", "who": "老陈", "source": "om_re", "date": "2026-10-18"})
    check("重开：本人在反馈里说「还在等」→ 已关闭的条目回到 waiting，closed 去掉", it["status"] == "waiting" and "closed" not in it and it["history"][-1]["mode"] == "learn", str(it))
    L.web_apply(led_r, {"id": "web-r1", "at": "2026-10-18 09:00", "day": "2026-10-18", "tag": "还在等", "ledger_id": "L2", "text": "x", "prev_status": "done"})
    check("重开：本人在网页标「还在等」→ 已办的条目回到 waiting", {x["id"]: x for x in led_r["items"]}["L2"]["status"] == "waiting" and "closed" not in {x["id"]: x for x in led_r["items"]}["L2"])

    # 14 飞书新格式（publish.feishu_markdown_edit）：只列 main、按 anchor 排、要你做的不含待确认、≤600 字、最后一行「另有 N 条已折叠、M 件次要的事」
    from skel import publish as P
    from tl import webcfg
    URL = webcfg.page_url("2026-10-14")          # 飞书里的链接是本机网页服务（tl/serve.py）；默认只在本机（REMOTE=False），开了才是 Tailscale 地址
    HOST = webcfg.TAILSCALE_IP if webcfg.REMOTE else webcfg.LOOPBACK
    check("网页地址：本机（或 Tailscale）地址 + 端口 + 日期页", URL == f"http://{HOST}:{webcfg.PORT}/2026-10-14.html" and webcfg.page_url("index.html").endswith("/index.html"), URL)
    ed = good()
    ed["threads"][0]["anchor"] = "18:00"          # T1 关键时刻晚于 T3（17:30）：按 anchor 排，T3 在前
    ed["threads"].append({"id": "T4", "title": "次要的事", "time": "08:00–22:00", "anchor": "09:00", "place": "", "who": "", "result": "不该进飞书", "summary": "", "steps": [], "level": "minor", "ids": []})
    ed["todos"][1]["show"] = True
    ed["todos"].append({"text": "确认退款通知了没有", "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "", "quote": "", "ids": [], "status": "待确认", "show": False, "fold_reason": "待确认"})
    ed["todos"].append({"text": "显示但状态待确认的", "thread": "T1", "who": "本人", "when": "", "kind": "待办", "src": "", "quote": "", "ids": [], "status": "待确认", "show": True, "fold_reason": ""})
    ed["questions"] = [{"q": "退款通知了吗？", "thread": "T1", "about": "确认退款通知了没有", "why": "x"}]
    md, qs = P.feishu_markdown_edit("2026-10-14", "night", None, ed, URL, [])
    check("飞书：最后一行带的是网页地址（http://…），不是文件路径", md.splitlines()[-1].endswith("，在网页里：" + URL) and "/Volumes/" not in md and "Mac 外接硬盘" not in md, md.splitlines()[-1])
    check("飞书：今天的事只列 main，按 anchor 排（T3 在 T1 前），次要的不进", md.index("账号费用") < md.index("培训取消") and "次要的事" not in md.split("另有")[0] and "不该进飞书" not in md)
    check("飞书：每件一行「时间 地点 和谁：result」，时间用 anchor", "**账号费用**　17:30 微信 和吴洋：账号经吴洋转付，每号每月 200 元" in md)
    check("飞书：要你做的不含待确认的", "确认退款通知了没有" not in md.split("要你确认")[0] and "显示但状态待确认的" not in md)
    check("飞书：要你确认前面带那件事的标题", "1. 〔培训取消〕退款通知了吗？" in md and qs == ["〔培训取消〕退款通知了吗？"])
    check("飞书：最后一行是「另有 N 条已折叠、M 件次要的事，在网页里」", md.splitlines()[-1].startswith("另有 ") and "条已折叠" in md.splitlines()[-1] and "2 件次要的事，在网页里" in md.splitlines()[-1], md.splitlines()[-1])
    ed["threads"][0]["result"] = ""              # result 缺了才退回概述第一句
    md2, _ = P.feishu_markdown_edit("2026-10-14", "night", None, ed, URL, [])
    check("飞书：result 缺了退回概述的第一句", "**培训取消**　18:00 公司 和老陈：定了不做" in md2)
    big = good()
    big["threads"] = [dict(big["threads"][0], id=f"T{k}", title=f"第{k}件事的标题", result="一件事的结局写得很长很长很长很长很长很长很长很长很长很长很长很长很长", place="公司（多元总部国际1号）", who="老陈、吴洋、赵工、卢祥", level="main") for k in range(1, 6)]
    big["decisions"], big["todos"], big["questions"] = [], [], []
    big["todos"] = [{"text": f"第{k}条待办写得相当长相当长相当长相当长相当长相当长相当长相当长", "thread": "T1", "who": "本人", "when": "2026-10-16 00:00 前", "kind": "待办", "src": "", "quote": "", "ids": [],
                     "status": "未办", "show": True, "fold_reason": ""} for k in range(8)]
    rep = {}
    md3, _ = P.feishu_markdown_edit("2026-10-14", "night", None, big, URL, ["1 条放出的原话在原文没找到（网页里有✗）"], budget=600, report=rep)      # 短版；默认 10-22 起是完整版
    check("飞书：超预算按档砍，砍到 ≤600 字；要你做的最多 5 条", rep["chars"] <= 600 and rep["trim_level"] > 0 and md3.count("待办写得") <= 5, str(rep))
    check("飞书：result 不砍（超预算时五件事的 result 都还在）", md3.count("一件事的结局写得很长") == 5)
    check("飞书：放不下的待办记进最后一行", "条待办放不下" in md3.splitlines()[-1] or md3.count("待办写得") == 8)
    check("飞书：600 字预算不算链接（链接本身 ≥ 30 字符也不影响）", rep["chars"] == len(md3.replace("**", "").replace(URL, "")) and len(URL) >= 30 and URL in md3)
    ed_none = good()
    ed_none["threads"] = [t for t in ed_none["threads"] if t["level"] == "main"]
    ed_none["decisions"] = [d for d in ed_none["decisions"] if d["show"]]
    ed_none["todos"] = [t for t in ed_none["todos"] if t["show"]]
    md4, _ = P.feishu_markdown_edit("2026-10-14", "night", None, ed_none, URL, [])
    check("飞书：没有折叠、次要的事时，最后一行是「时间线网页：地址」", md4.splitlines()[-1] == "时间线网页：" + URL, md4.splitlines()[-1])
    legacy_md, _ = P.feishu_markdown("2026-10-14", "night", None, {"decisions": [], "todos": [], "questions": []}, URL, [])
    check("飞书旧格式（edit 开关关着时）：最后一行也是网页地址", legacy_md.splitlines()[-1] == "时间线网页：" + URL and "Mac 外接硬盘" not in legacy_md, legacy_md.splitlines()[-1])

    # 14b 放出（show=true）的待办、决定没有原话 → 进 problems（2026-10-17：「17:00 前交总验收页」放出了、没有原话，飞书和 problems 里没有任何提示）
    edq = good()
    edq["decisions"][1]["show"] = True                           # 第二条决定也放出
    edq["decisions"][1]["quote"] = ""                            # 放出的决定没写原话
    edq["todos"][0].update(show=True, quote="", text="17:00 前电脑 AI 交出整理总验收页，到点去看")       # 放出的待办没写原话（核对结果 no_quote）
    edq["todos"][1]["quote"] = "我把钱转给他"                      # 这条有原话、核对 exact
    edq["_meta"] = {"map": {"decisions": {"0": 0, "1": 1}, "todos": {"0": 0, "1": 1}}}
    idx_q = {("decisions", 0): {"status": "exact"}, ("decisions", 1): {"status": "no_quote"}, ("todos", 0): {"status": "no_quote"}, ("todos", 1): {"status": "exact"}}
    rows_q = P.unquoted_shown(idx_q, edq)
    check("放出没有原话：决定第 2 条（放出的里排第 2）、待办第 1 条都查出来；有原话的不报", rows_q == [("决定", 2, "同意王姐留饭"), ("待办", 1, "17:00 前电脑 AI 交出整理总验收页，到点去看")], str(rows_q))
    probs_q = P.unquoted_problems(rows_q)
    check("放出没有原话：problems 一句话写清是哪几条，不复述正文，没有「…」", probs_q == ["放出的决定第 2 条，待办第 1 条没有原话，没法核对（网页里看）"]
          and not any("…" in x for x in probs_q), str(probs_q))
    edq["decisions"][1]["show"] = False
    edq["todos"][0]["show"] = False
    check("放出没有原话：没放出的（折叠的）没有原话不报", P.unquoted_shown(idx_q, edq) == [])
    edq["todos"][0].update(show=True, quote="她说她会交")
    idx_q[("todos", 0)] = {"status": "exact"}
    check("放出没有原话：有原话且核对 exact 不报", P.unquoted_shown(idx_q, edq) == [])
    idx_q.pop(("todos", 0))
    edq["todos"][0]["quote"] = ""
    check("放出没有原话：没有核对结果但 quote 为空也报（候选对不上 06_check 时不漏）", P.unquoted_shown({}, edq) == [("待办", 1, "17:00 前电脑 AI 交出整理总验收页，到点去看")])
    # 模型从账本带过来的提醒（src「账本 L…」+ ledger_id，没有今天的原话）不算没原话；没带 ledger_id 的、src 不是账本的、有原话但没核到的仍照报
    led = {"text": "给电瓶车充电", "who": "本人", "kind": "提醒", "src": "账本 L20261118-21", "quote": "", "ledger_id": "L20261118-21", "show": True}
    edl = {"decisions": [], "todos": [dict(led), dict(led, ledger_id="", text="没编号"), dict(led, src="短信 11:19", text="短信来的"), dict(led, quote="我会去充", text="有原话")],
           "_meta": {"map": {"todos": {"0": 0, "1": 1, "2": 2, "3": 3}}}}
    idx_l = {("todos", 3): {"status": "missing"}}
    rows_l = P.unquoted_shown(idx_l, edl)
    check("放出没有原话：账本带来的提醒（src「账本 L…」+ ledger_id、没原话）不报；没编号的、src 不是账本的照报；有原话的不归这条管",
          [(k, n, t) for k, n, t in rows_l] == [("待办", 2, "没编号"), ("待办", 3, "短信来的")], str(rows_l))
    many = [("待办", k, f"第{k}条待办写得相当长相当长相当长相当长相当长相当长相当长相当长相当长相当长") for k in range(1, 6)]
    pm = P.unquoted_problems(many)
    check("放出没有原话：条数再多也只一句，只列第几条，不带正文", pm == ["放出的待办第 1、2、3、4、5 条没有原话，没法核对（网页里看）"], str(pm))
    check("放出没有原话：没有这类条目时 problems 是空的", P.unquoted_problems([]) == [])
    # 走一遍真的 publish（试运行；时间线重建、手机目录、网页地址换成假的）：problems、飞书「⚠️」行里都有，飞书其余部分和没这句时一字不差
    import json
    tmp_pub = tempfile.mkdtemp(prefix="test_edit_pub_")
    wd_pub = os.path.join(tmp_pub, "理解", "2026-10-17")
    os.makedirs(wd_pub)
    core_ = P.core
    core_.save_json(os.path.join(wd_pub, "05_meta.json"), {"mode": "noon", "cutoff": "13:00"})
    core_.save_json(os.path.join(wd_pub, "06_check.json"), {"items": [{"kind": "todos", "idx": 0, "text": "x", "quote": "", "status": "no_quote"}, {"kind": "todos", "idx": 1, "text": "y", "quote": "我把钱转给他", "status": "exact"}], "missing": 0})
    edp = good()
    edp["todos"][0].update(show=True, quote="", text="17:00 前电脑 AI 交出整理总验收页，到点去看", status="未办")
    edp["_meta"] = {"map": {"decisions": {"0": 0, "1": 1}, "todos": {"0": 0, "1": 1}}}
    saved = (core_.need_disk, P.work_dir, P.skel_narr.load_edit, P.rebuild, P.phone_base, P.pub.local_answers, P.webcfg.page_url, P.features.on, os.environ.get("SKEL_LEDGER"))
    core_.need_disk, P.work_dir = (lambda: None), (lambda d: wd_pub)
    P.skel_narr.load_edit = lambda d, m=None: (copy.deepcopy(edp), "")
    P.rebuild = lambda *a, **k: ({"narrated_by": "skel", "skel": {}, "events": [], "decisions": [], "todos": [], "questions": []}, os.path.join(wd_pub, "x.html"))
    P.phone_base, P.pub.local_answers, P.webcfg.page_url, P.features.on = (lambda: os.path.join(tmp_pub, "phone")), (lambda base: {}), (lambda d: "http://127.0.0.1:8765/x.html"), (lambda name: True)
    os.environ["SKEL_LEDGER"] = os.path.join(tmp_pub, "_ledger.json")
    saved_rc = P.features.reconcile_on
    P.features.reconcile_on = lambda: False          # 2026-10-21：不桩它，真 features.json 里 reconcile 开着，publish 会经对账真调 claude -p
    try:
        out_p = P.publish("2026-10-17", "noon", dry_run=True)
        fz_p = open(out_p["feishu_file"], encoding="utf-8").read()
        edp["todos"][0]["quote"] = "她说她会交"
        core_.save_json(os.path.join(wd_pub, "06_check.json"), {"items": [{"kind": "todos", "idx": 0, "text": "x", "quote": "她说她会交", "status": "exact"}, {"kind": "todos", "idx": 1, "text": "y", "quote": "我把钱转给他", "status": "exact"}], "missing": 0})
        out_q = P.publish("2026-10-17", "noon", dry_run=True)
        fz_q = open(out_q["feishu_file"], encoding="utf-8").read()
    finally:
        (core_.need_disk, P.work_dir, P.skel_narr.load_edit, P.rebuild, P.phone_base, P.pub.local_answers, P.webcfg.page_url, P.features.on, old_led) = saved
        P.features.reconcile_on = saved_rc
        if old_led is None:
            os.environ.pop("SKEL_LEDGER", None)
        else:
            os.environ["SKEL_LEDGER"] = old_led
    want_p = "放出的待办第 1 条没有原话，没法核对（网页里看）"
    check("publish 试运行：放出的待办没有原话 → 结果的 problems 里有这句（第几条）", want_p in out_p["problems"] and len(out_p["problems"]) == 1, str(out_p["problems"]))
    check("publish 试运行：飞书正文的「⚠️」行里有这句，且仍在预算内", ("⚠️ " + want_p) in fz_p and out_p["feishu_size"]["chars"] <= 600, fz_p[:160])
    check("publish 试运行：有原话、核对 exact 的不报（problems 空、没有「⚠️」行）；飞书其余部分一字不差", out_q["problems"] == [] and "⚠️" not in fz_q
          and "\n".join(x for x in fz_p.splitlines() if not x.startswith("⚠️")) == "\n".join(fz_q.splitlines()), fz_q[:160])
    import shutil
    shutil.rmtree(tmp_pub, ignore_errors=True)

    # 15 网页标签（tl/serve.py）和 learn 的 ledger 更新：skel/ledger.py 的纯函数
    led = {"version": 1, "items": [{"id": "L1", "text": "回复 Vijay：是否已和团队商定干这个项目", "who": "本人", "since": "2026-10-14", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
                                   {"id": "L2", "text": "转告新零售培训客户小吴接不了", "who": "本人", "since": "2026-10-14", "status": "done", "closed": "2026-10-15", "thread": "", "last_reported": "", "last_checked": "", "history": []}]}
    check("按文字找账本条目：页面上的待办原文和账本文字相似就找到", L.find_item(led, "", "回复 Vijay：是否已和团队商定干这个项目，全天未回")["id"] == "L1")
    check("按文字找账本条目：不像的找不到", L.find_item(led, "", "给 Claude 账号使用群里的对方发登录链接") is None)
    check("按编号找账本条目", L.find_item(led, "L2", "")["id"] == "L2")
    r1 = {"id": "web-1", "at": "2026-10-15 19:50", "day": "2026-10-15", "tag": "已办", "ledger_id": "L1", "created": False, "text": "回复 Vijay", "prev_status": "open"}
    it = L.web_apply(led, r1)
    check("网页标已办：账本 done、closed 记日期、history 记「本人 19:50 在网页标了…」", it["status"] == "done" and it["closed"] == "2026-10-15" and it["history"][-1]["note"] == "本人 19:50 在网页标了「已办」" and it["history"][-1]["mode"] == "web", str(it["history"]))
    n_hist = len(it["history"])
    L.web_apply(led, r1)
    check("网页标签：幂等（同一条记录重放不重复记）", len(led["items"][0]["history"]) == n_hist)
    check("已办的不再是挂着的事（edit 看不到）", not [x for x in L.open_items(led, "2026-10-15") if x["id"] == "L1"])
    L.web_apply(led, {"id": "web-2", "at": "2026-10-15 19:51", "day": "2026-10-15", "tag": "还在等", "ledger_id": "L1", "text": "x", "prev_status": "done"})
    check("网页标还在等：waiting，closed 去掉，又成了挂着的事", led["items"][0]["status"] == "waiting" and "closed" not in led["items"][0] and L.open_items(led, "2026-10-15")[0]["id"] == "L1")
    L.web_apply(led, {"id": "web-3", "at": "2026-10-15 19:52", "day": "2026-10-15", "tag": "不用做了", "ledger_id": "L1", "text": "x", "prev_status": "waiting", "note": "对方说取消"})
    check("网页标不用做了：dropped，备注进 history", led["items"][0]["status"] == "dropped" and led["items"][0]["history"][-1]["note"].endswith("：对方说取消"))
    L.web_apply(led, {"id": "web-4", "at": "2026-10-15 19:53", "day": "2026-10-15", "tag": "写一句", "ledger_id": "L1", "text": "x", "note": "口头回了"})
    check("网页写一句：只记历史，状态不变", led["items"][0]["status"] == "dropped" and led["items"][0]["history"][-1]["change"] == "note")
    L.web_apply(led, {"id": "web-5", "at": "2026-10-15 19:54", "day": "2026-10-15", "tag": "撤销", "ledger_id": "L1", "text": "x", "restore_status": "waiting", "undo_tag": "不用做了"})
    check("网页撤销：恢复到标签之前的状态", led["items"][0]["status"] == "waiting" and "「不用做了」" in led["items"][0]["history"][-1]["note"])
    rn = {"id": "web-6", "at": "2026-10-15 19:55", "day": "2026-10-15", "tag": "已办", "ledger_id": "LW20261015-195500", "created": True, "text": "给 Aochuang 培训通话录音", "who": "本人", "prev_status": "open"}
    L.web_apply(led, rn)
    new_it = [x for x in led["items"] if x["id"] == "LW20261015-195500"][0]
    check("找不到对应条目就新建（LW 开头的编号），再标", new_it["status"] == "done" and new_it["source"] == "web" and new_it["since"] == "2026-10-15" and new_it["text"].startswith("给 Aochuang"))
    check("LW 编号不会和 plan_update 的 L<日期>-<序号> 撞", L.web_new_id(led["items"], "2026-10-15 19:55:00") != "L20261015-01" and L.web_new_id(led["items"], "2026-10-15 19:55:00").startswith("LW"))
    check("条目不见了又不是网页新建的：不重建", L.web_apply({"items": []}, r1) is None)
    lost = {"version": 1, "items": []}          # publish 写回的账本里没有发布期间本人标的：reapply_web 补回（含新建的条目）
    lost, n = L.reapply_web(lost, [rn])
    check("reapply_web：发布期间网页新建的条目被补回", n == 1 and lost["items"][0]["id"] == "LW20261015-195500" and lost["items"][0]["status"] == "done")
    lost, n2 = L.reapply_web(lost, [rn])
    check("reapply_web：已经在历史里的不重复补", n2 == 0 and len(lost["items"]) == 1 and len(lost["items"][0]["history"]) == 1)
    led2 = copy.deepcopy(led)
    chg = {"ledger_id": "L1", "text": "", "change": "done", "note": "本人说已经办了，更新慢了", "source": "om_x", "date": "2026-10-16"}
    it, why = L.learn_apply(led2, chg)
    check("learn 的 ledger：说办了 → done、记 history（mode=learn）", it["status"] == "done" and it["history"][-1]["mode"] == "learn" and it["history"][-1]["source"] == "om_x", why)
    it, why = L.learn_apply(led2, chg)
    check("learn 的 ledger：同一条反馈不重复记", "记过" in why and sum(1 for h in it["history"] if h.get("source") == "om_x") == 1, why)
    it, why = L.learn_apply(led2, {"ledger_id": "", "text": "转告新零售培训客户小吴接不了", "change": "waiting", "who": "新零售客户", "note": "在等对方回话", "source": "om_y", "date": "2026-10-16"})
    check("learn 的 ledger：按文字找到、在等谁 → waiting 并换 who", it and it["id"] == "L2" and it["status"] == "waiting" and it["who"] == "新零售客户" and "closed" not in it, str(it))
    it, why = L.learn_apply(led2, {"ledger_id": "", "text": "完全不相干的另一件事 xyz", "change": "done", "source": "om_z"})
    check("learn 的 ledger：找不到对应的事 → 不改、说明原因", it is None and "找不到" in why, why)
    it, why = L.learn_apply(led2, {"ledger_id": "L1", "change": "progress", "note": "有进展：已约下周", "source": "om_p", "date": "2026-10-16"})
    check("learn 的 ledger：progress 只记进展，状态不变", it["status"] == "done" and it["history"][-1]["change"] == "progress")

    # 13 开关：用一份全关的临时 features.json 测（真文件 10-15 验收后已打开，不能拿它当默认）
    old_env = os.environ.pop("SKEL_FEATURES", None)
    old_path, tmpf = features.PATH, tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    tmpf.write('{"edit": false, "learn": false}')
    tmpf.close()
    features.PATH = tmpf.name
    f = features.load()
    check("features.json 全关时读出全关", f == {"edit": False, "learn": False}, str(f))
    features.set_cli("edit")
    check("--features edit 只打开 edit", features.load() == {"edit": True, "learn": False})
    os.environ.pop("SKEL_FEATURES", None)
    check("开关全关时 priors、规矩不进提示词（和旧版一字不差）", U.priors_text() == "" and U.rules_text() == "")
    features.PATH = old_path
    os.unlink(tmpf.name)
    if old_env:
        os.environ["SKEL_FEATURES"] = old_env

    # 14 账本要放出、却没有待办接着：脚本补（2026-11-16）
    def _led(lid, text, show=True, change="unchanged", status="open", who="本人", note="提醒日到了"):
        return {"ledger_id": lid, "text": text, "who": who, "status": status, "change": change, "note": note, "show": show}

    def _todo(text, lid="", show=False, status="未办", fold=""):
        return {"text": text, "who": "本人", "when": "", "kind": "提醒", "src": "", "quote": "", "ledger_id": lid, "status": status, "thread": "T0",
                "ids": [], "show": show, "fold_reason": fold}

    ed = {"threads": [], "decisions": [], "questions": [],
          "todos": [_todo("给老刘演示回复功能，今天下班前", show=True),           # 已放出：不补
                    _todo("核对第二批报销单", "L1", show=False, fold="和账本 L1 是同一件事，在那条放出"),     # 配对的折叠着：改成放出
                    _todo("周五前把合同寄回去", "L5", show=False, status="待确认")],                           # 待确认由问题带出：不补
          "ledger": [_led("L0", "给老刘演示回复功能，今天下班前"),
                     _led("L1", "核对第二批报销单"),
                     _led("L2", "等小周把样张发过来", who="小周"),                     # 没有任何待办：补一条，等对方
                     _led("L3", "每周一交周报", show=False),                         # 没放出：不管
                     _led("L4", "已经办完的事", change="done", status="done"),          # 关了：不补
                     _led("L5", "周五前把合同寄回去"),
                     _led("", "今天新出现的", change="new")]}                        # 没有编号：不补
    added = E.ensure_shown_todos(ed)
    shown_l1 = [t for t in ed["todos"] if t["ledger_id"] == "L1" and t["show"]]
    folded_l1 = [t for t in ed["todos"] if t["ledger_id"] == "L1" and not t["show"]]
    check("账本放出、配对的待办折叠着：按账本文字补一条，旧的仍折叠", len(shown_l1) == 1 and shown_l1[0]["text"] == "核对第二批报销单" and shown_l1[0]["src"].startswith("账本（")
          and len(folded_l1) == 1 and folded_l1[0]["fold_reason"], str(shown_l1))
    new2 = [t for t in ed["todos"] if t["ledger_id"] == "L2"]
    check("账本放出、没有待办：补一条放出的，别人的写等对方，src 写账本", len(new2) == 1 and new2[0]["show"] and new2[0]["kind"] == "等对方" and new2[0]["who"] == "小周"
          and new2[0]["src"].startswith("账本（") and new2[0]["thread"] == "T0", str(new2))
    byl = {t["ledger_id"] for t in ed["todos"] if t["ledger_id"]}
    check("已放出的、没放出的账本、已关的、待确认的、没有编号的不补", len(ed["todos"]) == 5 and "L0" not in byl and "L3" not in byl and "L4" not in byl
          and not [t for t in ed["todos"] if t["ledger_id"] == "L5" and t["show"]], f"{len(ed['todos'])} 条")
    check("补了几条都写进说明", len(added) == 2, str(added))
    check("再跑一遍不重复补", E.ensure_shown_todos(ed) == [] and len(ed["todos"]) == 5)
    from skel import publish as _P  # noqa: E402
    ed["todos"][-1]["quote"] = ""
    rows = _P.unquoted_shown({}, {"decisions": [], "todos": ed["todos"], "_meta": {}})
    check("账本补的待办没有原话不算「放出的没有原话」", all(not txt.startswith(("等小周", "核对第二批")) for _, _, txt in rows), str(rows))

    print("全部通过" if not check.failed else f"失败 {check.failed} 项")
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
