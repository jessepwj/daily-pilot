"""test_learn：核对 skel/learn.py 里和网页反馈、ledger 更新有关的纯逻辑（不调模型、不碰真账本和真 answers.jsonl）。
  cd scripts && python3 -m skel.test_learn
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import tempfile as _tf0
_os.environ.setdefault("PR__PATHS__DATA_ROOT", _tf0.mkdtemp(prefix="dpfull-test-data-"))      # 数据目录用临时的（直接跑这个测试时别在 ~ 下建目录）
import json
import os
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="learn-test-")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
from skel import learn as LN  # noqa: E402
from skel import ledger as L  # noqa: E402


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def main():
    REAL_ASK = LN.ask
    items = [{"id": "L1", "text": "把钱转给吴洋（每号每月200元）", "who": "本人", "since": "2026-10-14", "status": "open", "thread": "", "last_reported": "", "last_checked": "", "history": []},
             {"id": "L2", "text": "小周开完号后本人帮部署中转", "who": "SF小周", "since": "2026-10-14", "status": "waiting", "thread": "", "last_reported": "", "last_checked": "", "history": []}]
    L.save({"version": 1, "items": items})
    rows = [{"day": "2026-10-15", "time": "2026-10-15 19:55", "message_id": "web-1", "text": "吴洋的钱我转了，你更新慢了；小周那个不用做了", "source": "web", "kind": "feedback"},
            {"day": "2026-10-15", "time": "2026-10-15 19:56", "message_id": "web-2", "text": "【网页标签】本人在网页上把待办「X」标为「已办」", "source": "web", "kind": "tag", "tag": "已办", "ledger_id": "L1", "applied": True},
            {"day": "2026-10-15", "time": "2026-10-15 19:57", "message_id": "web-3", "text": "【网页标签】本人在网页上给待办「X」写了一句：口头回了", "source": "web", "kind": "tag", "tag": "写一句", "note": "口头回了", "ledger_id": "L1", "applied": True},
            {"day": "2026-10-14", "time": "2026-10-15 14:35", "message_id": "om_1", "text": "第一个问题，是我去接她"},
            {"day": "2026-10-14", "time": "2026-10-15 14:36", "message_id": "om_ack", "text": "好的"},
            {"day": "2026-10-14", "time": "2026-10-15 14:37", "message_id": "om_seen", "text": "已经学过的"}]
    af = os.path.join(TMP, "answers.jsonl")
    open(af, "w", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    LN.ANSWERS_FILE = af
    LN.learned_ids = lambda: {"om_seen"}
    new, skip = LN.pending()
    ids = [a["message_id"] for a in new]
    check("待学：网页反馈、有备注的网页标签、飞书回复都要学", ids == ["web-1", "web-3", "om_1"], str(ids))
    check("跳过：没有备注的纯网页标签（账本已当场改）、只应一声的；已学过的不再出现", sorted(a["message_id"] for a in skip) == ["om_ack", "web-2"] and not any(a["message_id"] == "om_seen" for a in new + skip))
    check("跳过的纯标签记了原因（learned.jsonl 里写这个）", [a.get("_skip") for a in skip if a["message_id"] == "web-2"] == ["网页标签（账本已当场更新）"])

    hd = LN.feedback_header(rows[0])
    check("网页反馈的标题写明来源和针对哪天", "网页反馈框" in hd and "2026-10-15" in hd and "web-1" in hd, hd)
    check("网页标签的标题写明账本已当场改好", "账本已经当场改好" in LN.feedback_header(rows[2]))
    check("飞书回复的标题照旧", "回复的是 2026-10-14 那天的推送" in LN.feedback_header(rows[3]))
    p = LN.build_prompt(new)
    check("提示词带上账本里挂着的事（带编号）、网页反馈的标题、ledger 一类的说明", "L1｜" in p and "L2｜" in p and "网页反馈框" in p and "6. ledger" in p and "你更新慢了" in p)

    raw = {"day_facts": [], "priors": [], "people": [], "rules": [], "tasks": [], "conflicts": [],
           "ledger": [{"ledger_id": "L1", "text": "", "change": "done", "note": "已转", "source": "web-1", "quote": "吴洋的钱我转了"},
                      {"ledger_id": "L2", "text": "", "change": "dropped", "note": "不用做了", "source": "web-1", "quote": "小周那个不用做了"},
                      {"ledger_id": "L1", "text": "", "change": "waiting", "note": "x", "source": "web-3", "quote": ""}]}
    res = LN.norm_result(raw, new)
    check("规整：ledger 键补齐，source 对得上，date 取本人说话的日期", all(x["source"] in ("web-1", "web-3") for x in res["ledger"]) and res["ledger"][0]["date"] == "2026-10-15" and res["ledger"][0]["quote_ok"])
    check("规整：网页标签（applied，有备注的 web-3）的 ledger 变更丢掉，不会重复改账本", not [x for x in res["ledger"] if x["source"] == "web-3"] and len(res["ledger"]) == 2, str([x["source"] for x in res["ledger"]]))
    check("规整：模型没给 ledger 也补一个空的", LN.norm_result({}, new)["ledger"] == [])

    before = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
    chg, miss = LN.apply_ledger(res["ledger"], dry=True)
    check("试运行：算出会怎么改，但账本文件一个字没动", len(chg) == 2 and before == open(os.environ["SKEL_LEDGER"], encoding="utf-8").read() and chg[0]["status_after"] == "done" and chg[1]["status_after"] == "dropped", str(chg))
    chg, miss = LN.apply_ledger(res["ledger"] + [{"ledger_id": "", "text": "完全不相干的另一件事 xyz", "change": "done", "note": "", "who": "", "source": "web-1", "date": "2026-10-15"}], dry=False)
    led = L.load()
    byid = {x["id"]: x for x in led["items"]}
    check("落盘：L1 done、L2 dropped，history 记 mode=learn 和来源", byid["L1"]["status"] == "done" and byid["L2"]["status"] == "dropped" and byid["L1"]["history"][-1]["mode"] == "learn" and byid["L1"]["history"][-1]["source"] == "web-1")
    check("落盘：对不上的事不新建，记进 unmatched", len(miss) == 1 and len(led["items"]) == 2 and "找不到" in miss[0]["why"], str(miss))
    chg2, _ = LN.apply_ledger(res["ledger"], dry=False)
    check("同一批再落一次：不重复记 history", len(L.load()["items"][0]["history"]) == len(led["items"][0]["history"]))

    # 完整的落盘路径（假的模型回复、临时目录）：ledger 更新、learned.jsonl 记账（含跳过的纯网页标签）、结果文件
    L.save({"version": 1, "items": items})
    LN.LEARN_DIR = os.path.join(TMP, "_learn")
    LN.PROFILE, LN.PEOPLE = os.path.join(TMP, "profile.json"), os.path.join(TMP, "people.json")
    LN.RULES, LN.STANDARD = os.path.join(TMP, "rules_learned.md"), os.path.join(TMP, "standard.md")
    # 2026-10-17 补：day_facts 和转告队列也换成临时的（以前漏了，每跑一次测试就往真的 理解/_learn/day_facts.jsonl 追加一行「吴洋的钱转了」，污染 edit 看到的本人补充事实）
    LN.DAY_FACTS, LN.DISPATCH_QUEUE = os.path.join(TMP, "day_facts.jsonl"), os.path.join(TMP, "queue.jsonl")
    LN.learned_ids = lambda: {json.loads(ln)["message_id"] for ln in LN.read(os.path.join(LN.LEARN_DIR, "learned.jsonl")).splitlines()} | {"om_seen"}
    LN.ask = lambda prompt: ({"day_facts": [{"day": "2026-10-15", "text": "吴洋的钱转了", "source": "web-1"}], "ledger": raw["ledger"]}, {"cost": 0.0, "calls": 1, "seconds": 0.0, "output_tokens": 0})
    L.save({"version": 1, "items": items})
    out = LN.run(dry_run=False)
    led = L.load()
    byid = {x["id"]: x for x in led["items"]}
    check("完整落盘：账本按 ledger 更新（L1 done、L2 dropped）", byid["L1"]["status"] == "done" and byid["L2"]["status"] == "dropped", str({k: v["status"] for k, v in byid.items()}))
    lj = [json.loads(ln) for ln in LN.read(os.path.join(LN.LEARN_DIR, "learned.jsonl")).splitlines()]
    kinds = {r["message_id"]: ("skipped" if r.get("skipped") else "learned") for r in lj}
    check("learned.jsonl：反馈和有备注的标签记已学，纯标签和应一声的记跳过（写明原因）", kinds == {"web-1": "learned", "web-3": "learned", "om_1": "learned", "web-2": "skipped", "om_ack": "skipped"}
          and [r["skipped"] for r in lj if r["message_id"] == "web-2"] == ["网页标签（账本已当场更新）"], str(kinds))
    check("学过的回复计数里有 ledger", [r["counts"]["ledger"] for r in lj if r["message_id"] == "web-1"] == [2], str([r.get("counts") for r in lj]))
    new2, _ = LN.pending()
    check("再跑一遍：没有新的要学", new2 == [])

    # 试运行只读（2026-10-17：learn.py --collect --dry-run 原来会往正式的 answers.jsonl、_learn/runs.jsonl 追加）：
    # --dry-run --collect 不收飞书回复，ask 不往 runs.jsonl 追加调用记录；账本、learned.jsonl、answers 一个字不动，结果只存 _learn/dryrun/。对照：不加 --dry-run 照常收回复、记 runs.jsonl。
    import daily_publish as dpub
    af3 = os.path.join(TMP, "answers-dry.jsonl")
    open(af3, "w", encoding="utf-8").write(json.dumps({"day": "2026-10-16", "time": "2026-10-16 10:00", "message_id": "om_dry", "text": "小周那件事不用做了，别再提"}, ensure_ascii=False) + "\n")
    LN.ANSWERS_FILE = af3
    LN.ask = REAL_ASK
    fake_json = json.dumps({"day_facts": [], "priors": [], "people": [], "rules": [], "tasks": [], "relay": [], "conflicts": [],
                            "ledger": [{"ledger_id": "L2", "text": "", "change": "dropped", "note": "不用做了", "source": "om_dry", "quote": "不用做了"}]}, ensure_ascii=False)
    llm_calls = []
    old_llm_run, old_collect, old_base = LN.llm.run, dpub.collect_answers, LN.base
    LN.llm.run = lambda step, prompt, **kw: (llm_calls.append(step) or {"ok": True, "result": fake_json, "error": "", "model": "fake", "effort": "low", "seconds": 0.1, "cost": 0.01,
                                                                          "input_tokens": 1, "output_tokens": 1})
    collected = []
    dpub.collect_answers = lambda b: collected.append(b) or {}
    LN.base = lambda: os.path.join(TMP, "phone")
    runs_p, learned_p = os.path.join(LN.LEARN_DIR, "runs.jsonl"), os.path.join(LN.LEARN_DIR, "learned.jsonl")
    try:
        L.save({"version": 1, "items": [dict(x) for x in items]})
        led_before = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
        snap = lambda: (open(af3, encoding="utf-8").read(), LN.read(learned_p), LN.read(runs_p, None), open(os.environ["SKEL_LEDGER"], encoding="utf-8").read())
        before = snap()
        out_d = LN.run(dry_run=True, collect=True)
        after = snap()
        check("learn --dry-run --collect：没有去飞书收回复（collect_answers 一次都没调）", collected == [], str(collected))
        check("learn --dry-run：调了模型，但 answers 文件、learned.jsonl、runs.jsonl、账本一个字都没动", llm_calls == ["learn"] and before == after, str((llm_calls, before[2], after[2])))
        check("learn --dry-run：算出了会怎么落盘（L2 → dropped），结果只存 _learn/dryrun/", out_d["applied"]["ledger_changes"][0]["status_after"] == "dropped" and len(os.listdir(os.path.join(LN.LEARN_DIR, "dryrun"))) >= 1)
        out_r = LN.run(dry_run=False, collect=True)
        check("对照：不加 --dry-run 照常收飞书回复（collect_answers 调了一次）", collected == [LN.base()], str(collected))
        check("对照：不加 --dry-run 会往 runs.jsonl 追加调用记录、账本真的改了", len(LN.read(runs_p).splitlines()) == 1 and {x["id"]: x for x in L.load()["items"]}["L2"]["status"] == "dropped")
    finally:
        LN.llm.run, dpub.collect_answers, LN.base = old_llm_run, old_collect, old_base
        LN.ANSWERS_FILE = af

    # 网页反馈在哪个页面交的：总览页、日页、别的页，提示词里写明（2026-10-16）
    idx = {"day": "2026-10-16", "time": "2026-10-16 09:00", "message_id": "web-9", "text": "总览上第二个办了，第三个不用做", "source": "web", "kind": "feedback",
           "page": {"type": "index", "path": "/index.html", "day": "", "hash": "#x", "open": ["done-2026-10-15"], "view": "2026-10-15#2"}, "page_type": "index",
           "page_items": [{"n": 1, "kind": "待办", "text": "甲事", "thread": "10-15 那天的待办", "folded": False, "day": "2026-10-15", "ledger_id": "L1"},
                          {"n": 2, "kind": "待办", "text": "乙事", "thread": "10-14 那天的待办", "folded": False, "day": "2026-10-14"}]}
    hd = LN.feedback_header(idx)
    ctx = "\n".join(LN.page_context_lines(idx))
    check("总览页反馈的标题写明在总览页交的、没有针对哪天", "网页反馈框" in hd and "总览页" in hd and "没有「针对哪天」" in hd and "web-9" in hd, hd)
    check("总览页反馈的上下文：写明页面类型、「第几个」指总览序号、条目带所属日期和账本编号、展开和看到的位置", "总览页" in ctx and "说「第几个」指这里从上到下的序号" in ctx and "【10-15 那天的待办】" in ctx
          and "  1. 待办：甲事［账本 L1］" in ctx and "10-15 那天的「已处理」" in ctx and "总览序号 2" in ctx, ctx)
    day_rec = dict(rows[0], page={"type": "day", "path": "/2026-10-15.html", "day": "2026-10-15", "hash": "", "open": ["th-T6"], "view": ""}, page_type="day",
                   page_items=[{"n": 1, "kind": "待办", "text": "丙事", "thread": "某件事", "folded": False, "ledger_id": "L2"}])
    ctx = "\n".join(LN.page_context_lines(day_rec))
    check("日页反馈的上下文：写明是哪天的日页、条目末尾带账本编号", "2026-10-15 日页" in ctx and "［账本 L2］" in ctx and "直接用那个编号写 ledger" in ctx and "页面上展开着：" in ctx and ("th-T6" in ctx or "「" in ctx), ctx)
    check("日页反馈的标题写明在哪天的日页交的", "在 2026-10-15 日页上交的" in LN.feedback_header(day_rec))
    other = dict(rows[0], page={"type": "other", "path": "/foo.html"}, page_type="other")
    check("别的页面的反馈：标题写路径，没有条目也不报错", "/foo.html" in LN.feedback_header(other) and "别的页面" in "\n".join(LN.page_context_lines(other)))
    check("旧记录没有 page 字段：按日页算", LN.page_type(rows[0]) == "day")
    p9 = LN.build_prompt([idx])
    check("提示词里能看到总览页的页面上下文（模型拿得到）", "【10-15 那天的待办】" in p9 and "总览页" in p9 and "［账本 L1］" in p9 and "总览页（各天页面的汇总" in p9)
    af2 = os.path.join(TMP, "answers-sim.jsonl")
    open(af2, "w", encoding="utf-8").write(json.dumps(idx, ensure_ascii=False) + "\n")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "skel", "learn.py"), "--print-prompt", "--answers-file", af2], capture_output=True, text=True)
    check("--print-prompt --answers-file：只打印提示词（含总览页上下文和账本编号），不调模型、不要求 --dry-run", r.returncode == 0 and "web-9" in r.stdout and "［账本 L1］" in r.stdout and "===== 新反馈 =====" in r.stdout, (r.stderr + r.stdout)[-300:])

    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "skel", "learn.py"), "--answers-file", af], capture_output=True, text=True)
    check("--answers-file 不带 --dry-run 直接拒绝（免得把模拟的反馈记成已学）", r.returncode != 0 and "--dry-run" in (r.stderr + r.stdout))

    # ---- assign_ai（2026-11-13）：本人亲口说这件挂着的事交给 AI 去办（owner 改成 AI，进 agent_todo list 第一类；状态不动）
    from skel import agent_todo as AT
    base_item = {"who": "本人", "since": "2026-11-11", "thread": "", "last_reported": "", "last_checked": "", "history": []}
    L.save({"version": 1, "items": [dict(base_item, id="L14", text="AI 答应：明早检查线上版本", who="AI（某会话）", kind="AI承诺", status="waiting"),
                                    dict(base_item, id="L15", text="等小李把方案发来", who="小李", status="waiting"),
                                    dict(base_item, id="L10", text="让财务查收对方已付的 6000 元预付款", status="open"),
                                    dict(base_item, id="L11", text="把新版本发布到应用商店", status="open"),
                                    dict(base_item, id="L12", text="已经办完的事", status="done"),
                                    dict(base_item, id="L13", text="整理一份报价对比", status="open")]})
    new_a = [{"day": "2026-11-12", "time": "2026-11-12 16:30", "message_id": "web-a1", "text": "财务是小王你可以帮我做；新版本你来发布；那件事你来做", "source": "web", "kind": "feedback"},
             {"day": "2026-11-12", "time": "2026-11-12 16:31", "message_id": "web-a2", "text": "随便说一句别的", "source": "web", "kind": "feedback"},
             {"day": "2026-11-12", "time": "2026-11-12 16:38", "message_id": "web-a3", "text": "【网页标签】本人在网页上给待办「整理一份报价对比」写了一句：这种应该是你来做的", "source": "web", "kind": "tag", "tag": "写一句",
              "ledger_id": "L13", "note": "这种应该是你来做的", "applied": True}]
    raw_a = {"ledger": [{"ledger_id": "L10", "change": "assign_ai", "what": "飞书通知财务（小王）查收这笔 6000 元预付款，到账后告诉本人", "note": "本人说财务是小王，交给 AI", "source": "web-a1", "quote": "财务是小王你可以帮我做"},
                        {"ledger_id": "L11", "change": "assign_ai", "what": "把新版本发布到应用商店", "source": "web-a1", "quote": "新版本你来发布"},
                        {"ledger_id": "L12", "change": "assign_ai", "what": "再做一遍", "source": "web-a1", "quote": "那件事你来做"},
                        {"ledger_id": "L10", "change": "assign_ai", "what": "换一种做法", "source": "web-a2", "quote": "这句话原文里没有"},
                        {"ledger_id": "L13", "change": "assign_ai", "what": "整理报价对比表", "source": "web-a3", "quote": "这种应该是你来做的"},
                        {"ledger_id": "", "text": "让财务查收对方已付的 6000 元预付款", "change": "assign_ai", "what": "没有编号的不交", "source": "web-a1", "quote": "你可以帮我做"},
                        {"ledger_id": "L14", "change": "assign_ai", "what": "别的会话答应的事不归整理会话", "source": "web-a1", "quote": "那件事你来做"},
                        {"ledger_id": "L15", "change": "assign_ai", "what": "某个人答应的事不归整理会话", "source": "web-a1", "quote": "那件事你来做"}]}
    res_a = LN.norm_result(raw_a, new_a)
    check("规整：assign_ai 的变更照常带 quote_ok；网页「写一句」标签里的 assign_ai 放行（目标强制是打标签的那条）、状态变更仍丢掉",
          [x["change"] for x in res_a["ledger"]] == ["assign_ai"] * 8 and [x["quote_ok"] for x in res_a["ledger"]] == [True, True, True, False, True, True, True, True], str([(x["change"], x["quote_ok"]) for x in res_a["ledger"]]))
    drop_chk = LN.norm_result({"ledger": [{"ledger_id": "L13", "change": "done", "source": "web-a3", "quote": ""}]}, new_a)
    check("规整：网页标签（账本已当场改好）里的 done 照旧丢掉", drop_chk["ledger"] == [])
    before_a = open(os.environ["SKEL_LEDGER"], encoding="utf-8").read()
    chg_d, _ = LN.apply_ledger(res_a["ledger"], dry=True)
    check("assign_ai 试运行：算出来但账本一个字没动", len(chg_d) == 4 and before_a == open(os.environ["SKEL_LEDGER"], encoding="utf-8").read(), str(chg_d))
    chg_a, miss_a = LN.apply_ledger(res_a["ledger"], dry=False)
    byid_a = {x["id"]: x for x in L.load()["items"]}
    l10, l11, l12, l13 = byid_a["L10"], byid_a["L11"], byid_a["L12"], byid_a["L13"]
    check("assign_ai：L10 owner 改成 AI、kind=代办、做法和本人原话记在 action，状态不动，history 记 mode=learn",
          l10["owner"] == "AI" and l10["kind"] == "代办" and l10["status"] == "open" and l10["action"]["what"].startswith("飞书通知财务") and l10["action"]["quote"] == "财务是小王你可以帮我做"
          and l10["history"][-1]["mode"] == "learn" and l10["history"][-1]["change"] == "assign_ai" and "交给 AI" in l10["history"][-1]["note"], str(l10))
    check("assign_ai：含发布的降成「准备」（只准备、不动手）", l11["owner"] == "AI" and l11["kind"] == "准备" and "只准备" in l11["history"][-1]["note"], str(l11))
    check("assign_ai：已经办完的不交给 AI（owner 不变）", "owner" not in l12 and l12["status"] == "done" and any("已经关了" in c["why"] for c in chg_a if c["ledger_id"] == "L12"), str((l12, chg_a)))
    check("assign_ai：本人原话对不上的不交（记进对不上，原来交的做法不被覆盖）", any("逐字原话" in m["why"] for m in miss_a) and l10["action"]["what"].startswith("飞书通知财务"), str(miss_a))
    check("assign_ai：没写账本编号的不按文字猜（记进对不上）；已经交给 AI 的条目不改写", any("账本编号" in m["why"] for m in miss_a) and l10["action"]["what"].startswith("飞书通知财务"), str(miss_a))
    b14, b15 = byid_a["L14"], byid_a["L15"]
    check("assign_ai：别的 AI 会话、别的人答应的事不交给整理会话（owner 不变，记进对不上，提示用 relay）", "owner" not in b14 and "owner" not in b15 and len([m for m in miss_a if "别人" in m["why"]]) == 2, str(miss_a))
    check("assign_ai：网页标签里说的也交了（L13）", l13["owner"] == "AI" and l13["kind"] == "代办" and l13["action"]["what"] == "整理报价对比表", str(l13))
    LN.apply_ledger(res_a["ledger"], dry=False)
    check("同一批再落一次：不重复记 history", len([h for h in {x["id"]: x for x in L.load()["items"]}["L10"]["history"] if h.get("change") == "assign_ai"]) == 1)
    check("交给 AI 的条目不再放到本人面前（is_hidden）", L.is_hidden(l10, "2026-11-13") and l10["id"] not in [x["id"] for x in L.open_items(L.load(), "2026-11-13")])
    doc = AT.collect("2026-11-13")
    pend = {p["id"]: p for p in doc["pending"]}
    check("agent_todo list 第一类能看到：L10 代办（sonnet）、L11 准备、L13 代办", set(pend) == {"L10", "L11", "L13"} and pend["L10"]["kind"] == "代办" and pend["L10"]["model"] == "sonnet" and pend["L11"]["kind"] == "准备", str(pend))
    txt = AT.render_list(doc)
    check("list 里代办带上办事的边界提醒（通知内部的人可发、外部的只备草稿、不动钱）", "本人亲口交给 AI" in txt and "只备草稿" in txt and "不动钱" in txt)
    check("describe / model_for 认得代办", AT.describe({"kind": "代办", "what": "通知财务"}) == "代办：通知财务" and AT.model_for({"kind": "代办", "what": "x"}) == "sonnet")
    pa = LN.build_prompt([new_a[0]])
    check("提示词里有 assign_ai 的说明和字段", "change=assign_ai" in pa and "assign_ai" in pa.split("只回一个 JSON")[1] and '"what"' in pa)

    print("全部通过" if not check.failed else f"失败 {check.failed} 项")
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
