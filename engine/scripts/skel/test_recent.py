"""test_recent：核对 skel/recent.py（整理时带前几天的内容：发生了什么、决定、待办、注意事项；不重复账本已经喂过的待办；近的天多、远的天少；上限）。
全部在临时目录里跑，不碰外接硬盘上的真数据，不调模型。
  cd scripts && python3 -m skel.test_recent
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import datetime as dt
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="recent-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
from skel import ledger as L  # noqa: E402
from skel import recent as R  # noqa: E402
from tl import core  # noqa: E402


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:200]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0
BASE = os.path.join(TMP, "base")
DAY = "2026-10-20"


def shift(day, n):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def thread(tid, title, level="main", who="", result="", time="10:00–11:00", place="", summary="", steps=()):
    return {"id": tid, "title": title, "time": time, "anchor": "10:30", "place": place, "who": who, "result": result, "summary": summary,
            "steps": [{"time": "10:10", "text": s} for s in steps], "level": level, "ids": ["rec1000"]}


def todo(text, who="本人", kind="待办", status="未办", show=True, fold="", ledger_id="", when=""):
    return {"text": text, "who": who, "when": when, "kind": kind, "src": "SRC_出处", "quote": "QUOTE_原话", "ledger_id": ledger_id, "status": status,
            "thread": "T1", "ids": ["rec1000"], "show": show, "fold_reason": fold}


def put_day(day, ed, base=BASE):
    core.save_json(os.path.join(base, day, "05b_综合.json"), ed, indent=1)


def full_day(day, k=1, extra_todos=()):
    """一天的 05b：每个字段都有，内容里带编号 k，方便在输出里找。"""
    return {"headline": f"第{k}天的一句话",
            "threads": [thread("T1", f"第{k}天主线", "main", "甲", f"第{k}天主线的结果", place="公司", summary=f"第{k}天主线的概述一，概述二。", steps=[f"STEP_{k}"]),
                        thread("T2", f"第{k}天次要事", "minor", "乙", f"第{k}天次要的结果", summary=f"第{k}天次要的概述。"),
                        thread("T3", f"第{k}天固定的事", "routine", "王姐", "ROUTINE_结果"),
                        thread("T0", "零散", "minor", "", "不属于上面哪件事的零碎条目")],
            "decisions": [{"text": f"第{k}天定了一件事", "with": "甲", "status": "定了", "show": True, "fold_reason": "", "quote": "QUOTE_决定", "src": "SRC", "ids": []},
                          {"text": f"第{k}天折叠的小决定", "with": "", "status": "定了", "show": False, "fold_reason": "折叠了"}],
            "todos": [todo(f"第{k}天放出的新待办", show=True), todo(f"第{k}天折叠的待办", who="对方丙", kind="等对方", show=False, fold="对方在做，本人已知", when="下周"),
                      *extra_todos],
            "questions": [{"q": f"第{k}天的问题？", "thread": "T1", "about": "某件事", "why": f"答案会改变第{k}天的结论"}],
            "ledger": [{"ledger_id": "L1", "text": "LEDGER_字段", "who": "本人", "status": "open", "change": "unchanged", "note": "NOTE_账本备注", "show": False}],
            "people": [{"when": "10:00–11:00", "who": "PEOPLE_字段", "confidence": "确定", "basis": "BASIS_依据"}],
            "misc": [f"第{k}天的杂项备注一条。"],
            "_meta": {"cutoff": None, "mode": "night"}}


def lines_of(t):
    return t.split("\n") if t else []


# ---------------------------------------------------------------- 1 内容：带什么、不带什么
def test_content():
    day = "2026-10-20"
    covered_by_id = todo("甲：账本里有（按编号对上）", ledger_id="L9", show=True)
    covered_by_text = todo("把 OpenCode Go 的 key 和地址发给吴洋使用，不限制模型", show=False, fold="已办")
    only_here = todo("只有这里有的、没进账本的待办", who="对方丙", kind="等对方", show=False, fold="对方在做")
    ed = full_day(shift(day, -1), 1, extra_todos=[covered_by_id, covered_by_text, only_here])
    put_day(shift(day, -1), ed)
    ledger = {"items": [{"id": "L9", "text": "完全不同的文字", "status": "open", "since": "2026-10-18"},
                        {"id": "L10", "text": "把 OpenCode Go 的 key 和地址发给吴洋用，不限制模型", "status": "done", "since": "2026-10-19", "closed": "2026-10-19"}]}
    t = R.recent_text(day, base=BASE, ledger=ledger)
    ls = lines_of(t)
    check("第一行是日期、星期、一句话", ls[0] == "【10-19（周一）】第1天的一句话", ls[0])
    check("main 的事：标题、时间、在哪、和谁、result，概述接在后面",
          "- 第1天主线（10:00–11:00，在公司，和甲）：第1天主线的结果。第1天主线的概述一，概述二。" in ls, t[:400])
    check("次要的事带上，标「（次要）」", any(x.startswith("- （次要）第1天次要事（10:00–11:00，和乙）：第1天次要的结果。第1天次要的概述。") for x in ls))
    check("固定的事（routine）和零散（T0）不带", "ROUTINE_" not in t and "固定的事" not in t and "零碎条目" not in t)
    check("放出的决定带上、折叠的决定不带", "- 决定[定了]：第1天定了一件事（和甲）" in ls and "折叠的小决定" not in t)
    check("不带原文：steps、quote、src、ids、people、账本字段", not any(x in t for x in ("STEP_", "QUOTE_", "SRC", "rec1000", "PEOPLE_", "BASIS_", "LEDGER_字段", "NOTE_")), t)
    check("待办：放出的新待办带上，写明当时放到本人面前", any(x.startswith("- 待办[待办·未办]：本人：第1天放出的新待办（当时放到本人面前）") for x in ls), t)
    check("待办：折叠的带上，写明折叠原因和时间，文字里已有对方名字时不重复名字",
          "- 待办[等对方·未办]：对方丙：第1天折叠的待办（时间 下周；当时折叠、没放到本人面前，原因：对方在做，本人已知）" in ls, t)
    check("待办：ledger_id 对得上账本的不重复带（账本已经在「挂着的事」里喂了最新状态）", "账本里有（按编号对上）" not in t)
    check("待办：文字和账本条目像的不重复带（已办、关掉的也一样）", "OpenCode Go 的 key" not in t)
    check("待办：账本里没有的照带", any("只有这里有的、没进账本的待办" in x for x in ls))
    check("当天问了本人：问题和答案会改变什么", "- 当天问了本人：第1天的问题？（答案会改变：答案会改变第1天的结论）" in ls)
    check("备注带上", "- 备注：第1天的杂项备注一条。" in ls)
    check("没有「…」，也没有半截的行", "…" not in t and all(x.startswith(("【", "- ")) for x in ls))
    # 账本是空的 / 读不出来：什么都不当作账本已有，待办全带
    t2 = R.recent_text(day, base=BASE, ledger={})
    check("账本是空的：待办全带", "账本里有（按编号对上）" in t2 and "OpenCode Go 的 key" in t2)
    t3 = R.recent_text(day, base=BASE)            # 不给账本：读 SKEL_LEDGER（临时的、不存在 = 空账本）
    check("不给账本、正式账本读不到内容：待办全带，不报错", "账本里有（按编号对上）" in t3)
    real = L.load
    try:
        def boom(*a, **k):
            raise OSError("账本读不了")
        L.load = boom
        t4 = R.recent_text(day, base=BASE)
        check("账本读出错：不影响，待办全带", "账本里有（按编号对上）" in t4)
    finally:
        L.load = real
    check("ledger_index 只认有文字的条目", R.ledger_index({"items": [{"id": "A", "text": "x"}, {"id": "B"}, "坏的"]}) == [("A", "x")] and R.ledger_index(None) == [])
    # 中午版注明
    ed2 = full_day(shift(day, -2), 2)
    ed2["_meta"]["cutoff"] = "13:00"
    put_day(shift(day, -2), ed2)
    check("中午版注明只到 13:00", "【10-18（周日）（只到 13:00）】第2天的一句话" in R.recent_text(day, base=BASE, ledger={}))
    check("result 和概述一样或互相包含时只写一遍", R._sentence("甲和乙见面", "甲和乙见面，定了价") == "甲和乙见面，定了价" and R._sentence("甲和乙见面", "甲和乙见面") == "甲和乙见面"
          and R._sentence("结果。", "概述") == "结果。概述" and R._sentence("结果", "") == "结果")


# ---------------------------------------------------------------- 2 近的天多、远的天少
def test_tiers():
    day = "2026-11-20"
    base = os.path.join(TMP, "tiers")
    for k in range(1, 8):
        put_day(shift(day, -k), full_day(shift(day, -k), k), base=base)
    t = R.recent_text(day, base=base, ledger={})
    blocks, cur = {}, None
    for ln in lines_of(t):
        if ln.startswith("【"):
            cur = ln[1:6]
            blocks[cur] = []
        blocks[cur].append(ln)
    check("七天都在，近的在前", len(blocks) == 7 and list(blocks) == [shift(day, -k)[5:] for k in range(1, 8)], list(blocks))
    for k in range(1, 8):
        b = "\n".join(blocks[shift(day, -k)[5:]])
        tier = R.TIERS[k - 1]
        has = lambda s: s in b
        if tier == 0:
            ok = has("次要事") and has("放出的新待办") and has("折叠的待办") and has("的问题？") and has("杂项备注") and has("概述一")
        elif tier == 1:
            ok = has("概述一") and has("放出的新待办") and has("定了一件事") and not (has("次要事") or has("折叠的待办") or has("的问题？") or has("杂项备注"))
        else:
            ok = has("主线的结果") and has("定了一件事") and not (has("概述一") or has("在公司") or has("次要事") or has("新待办") or has("的问题？") or has("杂项备注"))
        check(f"距今第 {k} 天（档 {tier}）带的内容对", ok, b[:300])
    check("档 2 的 main 事回到第一版的写法", "- 第6天主线（10:00–11:00，和甲）：第6天主线的结果" in blocks[shift(day, -6)[5:]])
    check("档 1 的待办只带放出的，不带折叠的", "第3天放出的新待办" in t and "第3天折叠的待办" not in t)


# ---------------------------------------------------------------- 3 上限
def test_limit():
    day = "2026-11-20"
    base = os.path.join(TMP, "tiers")                  # 沿用上面七天
    every = set()
    for k in range(1, 8):
        ed = core.load_json(os.path.join(base, shift(day, -k), "05b_综合.json"))
        for lv in range(R.LEVELS):
            every |= set(R.day_lines(shift(day, -k), ed, lv))
    t = R.recent_text(day, base=base, ledger={})
    check("默认上限放宽到 12000，七天全带也在上限内", R.LIMIT == 12000 and len(t) <= R.LIMIT, len(t))
    full = len(t)
    t2 = R.recent_text(day, base=base, ledger={}, limit=full - 1)
    check("只超一点：先让最远的、还能降的那天（第 5 天，档 1）降到档 2，别的天不动，七天都在",
          len(t2) <= full - 1 and t2.count("【") == 7 and "第5天主线的概述" not in t2 and "第5天主线的结果" in t2 and "第4天主线的概述" in t2
          and "第1天的杂项备注" in t2 and "第2天的杂项备注" in t2, (len(t2), t2.count("【")))
    t2b = R.recent_text(day, base=base, ledger={}, limit=full - 330)
    check("超得多一些：远的天一档档降下来，近一天（第 1 天）的备注最后才动", len(t2b) <= full - 330 and t2b.count("【") == 7 and "第1天的杂项备注" in t2b, (len(t2b), "第2天的杂项备注" in t2b))
    t3 = R.recent_text(day, base=base, ledger={}, limit=300)
    heads = [x for x in lines_of(t3) if x.startswith("【")]
    check("上限很紧：砍最早的整天，近的天留下", len(t3) <= 300 and heads and heads[0].startswith("【11-19") and len(heads) < 7, (len(t3), heads))
    check("砍完每一行都是完整的一行（没有在半句截断）", all(x in every for x in lines_of(t3)), [x for x in lines_of(t3) if x not in every][:2])
    t4 = R.recent_text(day, base=base, ledger={}, limit=60)
    check("只剩最近一天还超：从末尾整行砍，标题行保留，没有别的天",
          len(t4) <= 60 and t4.startswith("【11-19") and t4.count("【") == 1 and len(lines_of(t4)) < len(lines_of(R.recent_text(day, base=base, ledger={}, limit=300)))
          and all(x in every for x in lines_of(t4)), t4)
    check("一天都没有就是空串", R.recent_text("2026-09-01", base=base, ledger={}) == "")


# ---------------------------------------------------------------- 4 没有整理结果的日子
def test_gaps():
    day = "2026-12-20"
    base = os.path.join(TMP, "gaps")
    for d in ("2026-12-19", "2026-12-16", "2026-12-15"):
        put_day(d, full_day(d, int(d[-2:])), base=base)
    t = R.recent_text(day, base=base, ledger={})
    ls = lines_of(t)
    check("夹在有结果的天中间的空档写在末尾一行", ls[-1] == "（12-18、12-17 没有整理结果，不是没发生事）", ls[-1])
    check("最早那天之前、最近那天之后的空档不写", "12-14" not in ls[-1] and "12-20" not in ls[-1])
    check("连着的天没有空档行", "没有整理结果" not in R.recent_text("2026-12-17", base=base, ledger={}))
    check("只有一天有结果时不写空档行", "没有整理结果" not in R.recent_text("2026-12-20", base=base, ledger={}, days=2))
    t2 = R.recent_text(day, base=base, ledger={}, limit=1000)
    check("砍掉的天之后的空档不写，写了的话总长也不超上限", len(t2) <= 1000 and ("没有整理结果" not in t2 or "12-17" in t2.split("\n")[-1]), (len(t2), t2[-60:]))
    t5 = R.recent_text(day, base=base, ledger={}, limit=len(t))
    check("空档行占的字数算在上限里（降档腾出位置，总长不超，空档行还在）", len(t5) <= len(t) and "没有整理结果" in t5, (len(t5), len(t)))


# ---------------------------------------------------------------- 5 接进 edit 的提示词和材料
def test_prompt_and_section():
    prompt = open(os.path.join(SCRIPTS, "skel", "prompts", "edit.md"), encoding="utf-8").read()
    check("edit.md 说明了新带的内容怎么用", all(x in prompt for x in ("只列账本里没有的", "当天问了本人", "「备注」", "当时折叠", "前几天已折叠，今天没变化", "不是今天发生的")))
    import understand as U
    os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
    old = R.PH.UNDERSTAND_ROOT
    try:
        R.PH.UNDERSTAND_ROOT = BASE
        s = U.recent_section("2026-10-20")
        check("edit 材料的新一节标题没变、内容带上了待办和问题", s.startswith("\n\n## 前几天的主线和结论（只作背景：") and "- 待办[" in s and "- 当天问了本人：" in s, s[:200])
        check("前几天没有结果时不加这一节", U.recent_section("2026-01-01") == "")
    finally:
        R.PH.UNDERSTAND_ROOT = old


if __name__ == "__main__":
    for fn in (test_content, test_tiers, test_limit, test_gaps, test_prompt_and_section):
        print(f"\n== {fn.__name__}")
        fn()
    print("\n失败 %d 项" % check.failed if check.failed else "\n全部通过")
    sys.exit(1 if check.failed else 0)
