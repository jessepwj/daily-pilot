"""test_weekly：核对 skel/recent.py（整理时参考前几天的结论）、skel/weekly.py（最近 7 天 / 周报 / 聊得多但没声纹的人）、tl/view.py 总览页上的「最近 7 天」。
全部在临时目录里跑，不碰外接硬盘上的真数据（SKEL_UNDERSTAND_ROOT、core.TL_ROOT、view.TL_ROOT 换成临时的），不调模型（模型用假的 ask）。
  cd scripts && python3 -m skel.test_weekly
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="weekly-test-")
UND = os.path.join(TMP, "理解")
os.environ["SKEL_UNDERSTAND_ROOT"] = UND
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
from tl import core  # noqa: E402
core.TL_ROOT = os.path.join(TMP, "tl")
from skel import ledger as L  # noqa: E402
from skel import recent as R  # noqa: E402
from skel import weekly as W  # noqa: E402
from tl import pageitems, view  # noqa: E402
view.TL_ROOT = core.TL_ROOT
BACKUP_VIEW = "/Users/linzhi/rizhi/scratch/weekly-20261016/backup/tl/view.py"


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:160]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def put(path, obj):
    core.save_json(path, obj, indent=1)


def thread(tid, title, level="main", who="", result="", time="10:00–11:00", ids=(), summary="", steps=()):
    return {"id": tid, "title": title, "time": time, "anchor": "10:30", "place": "", "who": who, "result": result, "summary": summary,
            "steps": [{"time": "10:10", "text": s} for s in steps], "level": level, "ids": list(ids)}


def dec(text, show=True, status="定了", w="", thread_id="T1"):
    return {"text": text, "thread": thread_id, "time": "10:30", "with": w, "status": status, "show": show, "fold_reason": "" if show else "折叠了"}


def put_day(day, headline, threads, decisions=(), todos=(), cutoff=None):
    put(os.path.join(UND, day, "05b_综合.json"), {"headline": headline, "threads": list(threads), "decisions": list(decisions), "todos": list(todos),
                                                  "questions": [], "ledger": [], "people": [], "misc": [], "_meta": {"cutoff": cutoff, "mode": "night"}})


def put_events(day, evs):
    put(core.events_path(day), {"day": day, "events": evs})


def shift(day, n):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


# ---------------------------------------------------------------- 1 recent：只含结论
def test_recent():
    day = "2026-10-20"
    put_day("2026-10-19", "定了甲和乙", [
        thread("T1", "甲项目报价", "main", "客户甲", "报价 5000 元，对方先研究", "10:00–11:00", summary="STEPS_SUMMARY_秘密细节", steps=["STEP_细节一"]),
        thread("T2", "次要的杂事", "minor", "乙", "不该出现的次要结果"),
        thread("T3", "每天接人", "routine", "王姐", "不该出现的固定事")],
        [dec("甲项目报价 5000 元", True, "定了", "客户甲"), dec("折叠掉的小决定", False)],
        [{"text": "不该出现的待办", "who": "本人", "kind": "待办", "show": True}])
    put_day("2026-10-17", "丙事有进展", [thread("T1", "丙事", "main", "丙", "丙已确认")], [dec("丙的价格定 300", True, "未确认")])
    # 10-18 没有 05b（跳过）；10-12 在 7 天窗口之外（10-20 往前 7 天是 10-13）
    put_day("2026-10-12", "窗口外的一天", [thread("T1", "窗口外的事", "main", "丁", "丁的结果")])
    t = R.recent_text(day)
    check("recent 有近一天的一句话和 main 的事", "定了甲和乙" in t and "甲项目报价（10:00–11:00，和客户甲）：报价 5000 元，对方先研究" in t, t[:200])
    check("recent 有放出的决定（text 和 status）", "决定[定了]：甲项目报价 5000 元（和客户甲）" in t and "决定[未确认]：丙的价格定 300" in t)
    # 2026-10-17 起 recent 带得更多（见 skel/test_recent.py）：概述、次要的事、待办、问题、备注都带，仍然不带 steps、固定的事、折叠的决定
    check("recent 不含 steps、固定的事、折叠的决定", not any(x in t for x in ("STEP_细节", "每天接人", "折叠掉的小决定")), t)
    check("recent 带概述、次要的事、待办（第二版）", "对方先研究。STEPS_SUMMARY_秘密细节" in t and "- （次要）次要的杂事" in t and "- 待办[待办·未办]：本人：不该出现的待办" in t, t)
    check("recent 没有 05b 的天（10-18）跳过、窗口外的天（10-12）不要", "【10-18" not in t and "窗口外" not in t and "10-17" in t and "10-19" in t, t)
    check("recent 近的天在前", t.index("10-19") < t.index("10-17"))
    t19 = R.recent_text("2026-10-19")
    check("recent 不含当天自己和之后的天", "【10-19" not in t19 and "【10-17" in t19 and "【10-12" in t19, t19[:80])
    check("recent 一天都没有就是空串", R.recent_text("2026-09-01") == "")
    put_day("2026-10-18", "只到中午的一天", [thread("T1", "上午的事", "main", "戊", "戊的结果")], cutoff="13:00")
    check("recent 中午版注明只到 13:00", "（只到 13:00）" in R.recent_text(day))
    os.remove(os.path.join(UND, "2026-10-18", "05b_综合.json"))


def test_recent_limit():
    day = "2026-11-20"
    base = os.path.join(TMP, "limit")
    full = []
    for k in range(1, 8):
        d = shift(day, -k)
        ths = [thread(f"T{j}", f"第{k}天的第{j}件事", "main", "某人", "结果" * 12 + f"{k}{j}") for j in range(1, 6)]
        decs = [dec(f"第{k}天的第{j}个决定，" + "内容" * 14, True) for j in range(1, 5)]
        put(os.path.join(base, d, "05b_综合.json"), {"headline": f"第{k}天的一句话", "threads": ths, "decisions": decs})
        full += R.day_lines(d, core.load_json(os.path.join(base, d, "05b_综合.json")))
    lim = 1800                  # 2026-10-17 起默认上限放宽到 12000，这里的假数据 7 天才 3.6k，所以用 limit 参数模拟「超了」（默认上限的行为见 skel/test_recent.py）
    t = R.recent_text(day, base=base, limit=lim)
    lines = t.split("\n")
    check("recent 总长不超过上限", len(t) <= lim, str(len(t)))
    check("recent 超了先砍更早的天（近的天在，最早的天没了）", "第1天的一句话" in t and "第7天的一句话" not in t)
    check("recent 每一行都是完整的一行（没有在半句截断）", all(ln in set(full) for ln in lines))
    check("recent 没超上限的不砍：窗口里 7 天全留不了，但至少留下最近两天", "第2天的一句话" in t)
    t2 = R.recent_text(day, base=base, limit=300)
    check("只剩最近一天还超：从末尾整行砍，标题行保留", len(t2) <= 300 and t2.startswith("【") and "第1天的一句话" in t2 and "第2天" not in t2 and all(ln in set(full) for ln in t2.split("\n")), t2)


def test_understand_section():
    import understand as U
    s = U.recent_section("2026-10-20")
    check("edit 材料的新一节有标题和内容", s.startswith("\n\n## 前几天的主线和结论（只作背景：") and "不要把前几天的事当成今天发生的写进来" in s and "甲项目报价" in s)
    check("前几天没有结论时不加这一节", U.recent_section("2026-09-01") == "")
    prompt = open(os.path.join(SCRIPTS, "skel", "prompts", "edit.md"), encoding="utf-8").read()
    check("edit.md 有怎么用这一节的说明", "前几天的主线和结论" in prompt and "接 05-12 的场地费用" in prompt and "不是今天发生的" in prompt)


# ---------------------------------------------------------------- 2 weekly：人名、声纹建议
def test_names():
    check("names_of 拆顿号、分号、及，去括号", W.names_of("老陈、赵工") == ["老陈", "赵工"] and W.names_of("Aochuang（毛奥翔）；熊欣海") == ["Aochuang", "熊欣海"]
          and W.names_of("吴洋及Claude账号使用群") == ["吴洋", "Claude账号使用群"], str(W.names_of("吴洋及Claude账号使用群")))
    check("names_of 去掉「」里的群名", W.names_of("群「林老师AI指导」") == ["群"])
    selfs = {"本人", "林知"}
    ok = [W.is_person(n, selfs) for n in ("老陈", "SF小周", "Kai")]
    bad = [W.is_person(n, selfs) for n in ("本人", "林知", "电脑 AI", "电脑AI", "群", "Claude账号使用群", "文件传输助手", "对方", "朋友", "未知", "某客服", "AI", "小")]
    check("is_person 真人留下，本人、电脑 AI、群、泛称排除", all(ok) and not any(bad), f"{ok} {bad}")


def setup_voice():
    """14 天窗口的数据：end = 2026-10-31。"""
    end = "2026-10-31"
    put(os.path.join(core.TL_ROOT, "people.json"), {"people": [
        {"name": "林知", "role": "本人", "aliases": ["本人", "林知"], "voiceprint": "本人"},
        {"name": "老陈", "role": "合伙人", "aliases": ["明哥"], "wechat": ["青禾老陈"], "voiceprint": "老陈"},
        {"name": "任勇", "aliases": ["阮勇"], "voiceprint": None},
        {"name": "赵工", "role": "表妹", "voiceprint": None},
        {"name": "孟冉", "aliases": ["冉冉"]}]})
    days = [shift(end, -k) for k in range(0, 16)]      # 10-31 往前 16 天；窗口只看 14 天
    for k, d in enumerate(days):
        ths = []
        evs = []
        if k in (0, 3, 9):                              # 任勇：当面对话 3 天（其中一天写成称呼「阮勇」），另一天同一天两件事
            ths.append(thread("T1", "任勇谈事", "main", "阮勇" if k == 3 else "任勇", ids=[f"talk{k}a", "wx1"]))
            evs.append({"id": f"talk{k}a", "kind": "talk", "meta": {"who": "阮勇" if k == 3 else "任勇"}})
            if k == 0:
                ths.append(thread("T2", "任勇又谈", "minor", "任勇", ids=["talk0b"]))
                evs.append({"id": "talk0b", "kind": "talk", "meta": {"who": "任勇"}})
        if k in (1, 4, 6):                              # 赵工只在微信里；当面谈的是老陈 → 赵工不算
            ths.append(thread("T3", "采购", "main", "老陈、赵工", ids=[f"talk{k}c", "wx2"]))
            evs.append({"id": f"talk{k}c", "kind": "talk", "meta": {"who": "老陈"}})
        if k in (0, 2, 5, 7):                           # 康航：电话 ≥30 秒 4 天
            ths.append(thread("T4", "康航通话", "minor", "康航（苏州团队）", ids=[f"tel{k}"]))
            evs.append({"id": f"tel{k}", "kind": "call", "meta": {"name": "", "sec": 300}})
        if k in (0, 2, 5):                              # 短信 3 天、响一声的电话 3 天：不算聊过
            ths.append(thread("T5", "短信往来", "minor", "银行客服小王", ids=[f"tel{k}s"]))
            evs.append({"id": f"tel{k}s", "kind": "sms", "meta": {}})
            ths.append(thread("T6", "骚扰电话", "minor", "推销员小李", ids=[f"tel{k}x"]))
            evs.append({"id": f"tel{k}x", "kind": "call", "meta": {"sec": 3}})
        if k in (0, 1, 2, 3):                           # 电脑 AI、群、本人：当面对话 4 天也不算人
            ths.append(thread("T7", "和 AI 讨论", "minor", "电脑 AI", ids=[f"talk{k}d"]))
            ths.append(thread("T8", "群里聊", "minor", "群「林老师AI指导」", ids=[f"talk{k}e"]))
            ths.append(thread("T9", "自己想", "minor", "本人", ids=[f"talk{k}f"]))
            evs += [{"id": f"talk{k}{c}", "kind": "talk", "meta": {"who": ""}} for c in "def"]
        if k in (0, 1, 2, 3, 4):                        # 老陈当面 5 天，但他有声纹
            ths.append(thread("T10", "老陈吃饭", "routine", "老陈", ids=[f"talk{k}g"]))
            evs.append({"id": f"talk{k}g", "kind": "talk", "meta": {"who": "老陈"}})
        if k in (0, 1, 2, 3, 4, 5):                     # 孟冉：只在微信里 6 天 → 不算
            ths.append(thread("T11", "孟冉聊天", "minor", "孟冉", ids=["wx9"]))
        if k in (14, 15) or k == 5:                     # 蒋欣：当面 3 次，但 2 次在 14 天窗口之外 → 窗口里只 1 天
            ths.append(thread("T12", "蒋欣面谈", "minor", "蒋欣", ids=[f"talk{k}h"]))
            evs.append({"id": f"talk{k}h", "kind": "talk", "meta": {"who": "蒋欣"}})
        if ths:
            put_day(d, f"{d} 的一天", ths)
            put_events(d, evs)
    return end


def test_voice():
    end = setup_voice()
    ppl = W.load_people()
    check("People 查到称呼、微信昵称对应的人物卡", ppl.canon("阮勇") == "任勇" and ppl.canon("青禾老陈") == "老陈" and ppl.has_voiceprint("明哥") and not ppl.has_voiceprint("阮勇"))
    check("People 认出本人", "林知" in ppl.selfs and "林知" in ppl.selfs)
    sg = {s["name"]: s for s in W.voiceprint_suggest(W.R.root(), end, ppl)}
    check("任勇：3 天当面（含称呼「阮勇」、同一天两件事只算一天）→ 建议", "任勇" in sg and sg["任勇"]["days"] == 3, str(sg.get("任勇")))
    check("建议的话是「建议给 X 建声纹：最近 14 天有 N 天当面或电话聊过」", sg["任勇"]["text"] == "建议给任勇建声纹：最近 14 天有 3 天当面或电话聊过")
    check("康航：4 天电话 → 建议，括号里的说明去掉", "康航" in sg and sg["康航"]["days"] == 4)
    check("赵工：只在微信里、当面谈的是老陈 → 不建议", "赵工" not in sg)
    check("老陈有声纹（称呼、微信昵称也对得上）→ 不建议", "老陈" not in sg)
    check("本人、电脑 AI、群 → 不建议", not any(k in sg for k in ("本人", "电脑 AI", "群", "林知")))
    check("短信、响一声的电话 → 不算聊过", "银行客服小王" not in sg and "推销员小李" not in sg)
    check("只在微信里的人 → 不建议", "孟冉" not in sg)
    check("14 天窗口之外的不算（蒋欣窗口里只有 1 天）", "蒋欣" not in sg)
    check("按天数多的在前", [s["name"] for s in W.voiceprint_suggest(W.R.root(), end, ppl)][:2] == ["康航", "任勇"])
    row = W.voiceprint_suggest(W.R.root(), end, ppl, min_days=1)
    check("min_days 可调，day_list 是日期", any(r["name"] == "蒋欣" and r["day_list"] == [shift(end, -5)] for r in row))
    # 缺了 events 文件：只认 talk*，tel* 不认（不知道是不是通话）
    os.rename(core.events_path(shift(end, 0)), core.events_path(shift(end, 0)) + ".bak")
    sg2 = {s["name"]: s for s in W.voiceprint_suggest(W.R.root(), end, ppl)}
    check("缺 events 文件：talk 仍按事的 who 算，tel 不算", sg2.get("任勇", {}).get("days") == 3 and sg2.get("康航", {}).get("days") == 3, str({k: v["days"] for k, v in sg2.items()}))
    os.rename(core.events_path(shift(end, 0)) + ".bak", core.events_path(shift(end, 0)))


# ---------------------------------------------------------------- 3 账本、整理、存盘
def item(i, text, who="本人", since="2026-10-14", status="open", **kw):
    return dict({"id": i, "text": text, "who": who, "since": since, "status": status, "history": []}, **kw)


LEDGER = {"items": [
    item("L1", "这周新开的待办", since="2026-10-15"),
    item("L2", "前一周开、这周办完", since="2026-10-05", status="done", closed="2026-10-14"),
    item("L3", "这周开、这周不用做了", since="2026-10-13", status="dropped", closed="2026-10-15"),
    item("L4", "上个月开、办完在这周之前", since="2026-09-01", status="done", closed="2026-09-05"),
    item("L5", "等老陈回话", who="老陈", status="waiting"),
    item("L6", "AI 代办", who="AI", owner="AI", remind_on="2026-10-19"),
    item("L7", "提醒日没到", remind_on="2026-10-22"),
    item("L8", "end 之后才开的", since="2026-10-16"),
    item("L9", "end 之后才办完", since="2026-10-10", status="done", closed="2026-10-16"),
    item("L10", "没有 closed 日期的办完项", since="2026-10-10", status="done", history=[{"day": "2026-10-13", "status": "open"}, {"at": "2026-10-14 09:00", "note": "办了"}]),
    item("L11", "很早以前挂着到现在", since="2026-08-01")]}


def test_ledger_view():
    lv = W.ledger_view(LEDGER, "2026-10-09", "2026-10-15")
    ids = lambda k: sorted(x["id"] for x in lv[k])
    check("账本：这周新开的", ids("new") == ["L1", "L10", "L3", "L5", "L6", "L7", "L9"], str(ids("new")))
    check("账本：这周办完或不用做了的（含没有 closed 日期的、按 history 最后一天）", ids("closed") == ["L10", "L2", "L3"], str(ids("closed")))
    check("账本：还挂着要本人处理的（end 之后才办完的不算）", ids("pending") == ["L1", "L11"], str(ids("pending")))
    check("账本：在等别人的", ids("waiting") == ["L5"])
    check("账本：已安排好的（AI 代办、提醒日没到）", ids("scheduled") == ["L6", "L7"])
    check("账本：end 之后才开的不看", all(x["id"] != "L8" for k in lv for x in lv[k]))


def good_raw(**kw):
    raw = {"summary": "这周只有 10-14、10-15 两天有记录：账号费用落定，采购未拍板。",
           "decided": [{"text": "每号每月 200 元经吴洋转付", "day": "2026-10-14", "with": "吴洋"}],
           "progress": [{"title": "Mac mini 采购", "text": "10-14 同意赵工代购，10-15 转向 DGX 的账，还没拍板。", "state": "推进中", "days": ["10-14", "10-15"]}],
           "pending": [{"text": "回复秦承泽有没有报价模板", "since": "10-15", "ledger_id": "L1"}],
           "waiting": [{"text": "24G Mac mini 预计 10-24 发货", "who": "赵工", "since": "10-14", "ledger_id": ""}],
           "people": [{"who": "老陈", "why": "商量培训取消和 Mac mini 采购", "days": 99}],
           "ahead": [{"text": "10-22 提醒 Claude 账号群那位升级 max", "when": "10-22"}]}
    raw.update(kw)
    return raw


def test_norm():
    n = W.norm_weekly(good_raw())
    check("norm：日期去掉年份、键齐全", n["decided"][0]["day"] == "10-14" and all(k in n for k in W.LIST_KEYS) and n["summary"].startswith("这周"))
    n = W.norm_weekly({"summary": 5, "decided": "不是列表", "progress": [None, {"title": "只有标题"}, {"text": "有字", "days": "x"}], "people": [{"who": "甲"}], "pending": [{"text": ""}]})
    check("norm：类型错的、空的条目都去掉，不崩", n["summary"] == "5" and n["decided"] == [] and len(n["progress"]) == 1 and n["progress"][0]["days"] == [] and n["people"] == [] and n["pending"] == [], str(n))
    big = {"decided": [{"text": f"第{k}条"} for k in range(30)]}
    check("norm：超过上限按条截（不截句子）", len(W.norm_weekly(big)["decided"]) == W.LIMITS["decided"])
    d = W.fix_people_days(W.norm_weekly(good_raw()), [{"who": "老陈", "days": 2, "titles": []}])
    check("people 的天数以脚本数的为准", d["people"][0]["days"] == 2)
    check("truncated：以「…」结尾的字段被点名", W.truncated(W.norm_weekly(good_raw(summary="这周的总括被截断了…"))) == ["summary.text"])
    check("truncated：完整的话没有告警", W.truncated(W.norm_weekly(good_raw())) == [])


def test_collect_and_run():
    base = os.path.join(TMP, "run")
    end = "2026-10-15"                                   # 周四
    put(os.path.join(base, "2026-10-14", "05b_综合.json"), {"headline": "培训取消", "threads": [
        thread("T1", "培训取消", "main", "老陈", "周日培训取消退钱", ids=["talk1"], summary="上午面谈", steps=["STEP_ONLY_秘密"])], "decisions": [dec("周日培训不做", True, "定了", "老陈")], "todos": [
        {"text": "通知两人退钱", "who": "老陈", "kind": "待办", "when": "", "show": True}]})
    put(os.path.join(base, "2026-10-15", "05b_综合.json"), {"headline": "采购未拍板", "threads": [thread("T1", "Mac 采购", "main", "老陈、赵工", "未拍板", ids=["talk2"])]})
    ppl = W.People({"people": [{"name": "老陈", "voiceprint": "老陈"}]})
    c = W.collect(end, base, LEDGER, ppl)
    mat = c["material"]
    check("材料：有整理结果的天和缺的天写明", "有整理结果的天：10-14、10-15" in mat and "没有整理结果的天" in mat and "10-09" in mat)
    check("材料：只有结论，没有 steps", "STEP_ONLY_秘密" not in mat and "周日培训取消退钱" in mat and "周日培训不做" in mat)
    check("材料：账本分堆都在", "这周新开的" in mat and "等老陈回话" in mat and "AI 代办" in mat and "已安排好" in mat)
    check("材料：这周出现的人由脚本数", "- 老陈：2 天" in mat and "- 赵工：1 天" in mat)

    calls = []

    def fake_ask(prompt, cwd):
        calls.append((prompt, cwd))
        return good_raw(), {"cost": 0.0123, "seconds": 4.2, "calls": 1}

    before = set(os.listdir(base))
    check("--dry-run：返回 None、不调模型、不写文件", W.run(end, True, ask_fn=fake_ask, base=base, ledger=LEDGER, ppl=ppl, index=False) is None and not calls
          and set(os.listdir(base)) == before and not os.path.exists(W.weekly_dir(base)))
    doc = W.run(end, False, ask_fn=fake_ask, base=base, ledger=LEDGER, ppl=ppl, index=False)
    wd = W.weekly_dir(base)
    check("调一次模型，cwd 是 _weekly 目录，提示词有材料和规矩（第 8 条）", len(calls) == 1 and calls[0][1] == wd and "===== 材料 =====" in calls[0][0] and "单独读也看得懂的完整的话" in calls[0][0]
          and "2026-10-09" in calls[0][0])
    check("存了 rolling.json", os.path.exists(os.path.join(wd, "rolling.json")) and core.load_json(os.path.join(wd, "rolling.json"))["end"] == end)
    check("周四不另存周报", sorted(os.listdir(wd)) == ["rolling.json"], str(os.listdir(wd)))
    r = core.load_json(os.path.join(wd, "rolling.json"))
    check("rolling 内容：起止、有数据的天、总括、人天数用脚本的、花费", r["start"] == "2026-10-09" and r["days_with_data"] == ["2026-10-14", "2026-10-15"] and r["summary"].startswith("这周只有")
          and r["people"][0]["days"] == 2 and r["_meta"]["cost"] == 0.0123 and r["kind"] == "rolling", json.dumps(r["_meta"], ensure_ascii=False))
    check("rolling 带声纹建议字段（可以为空）", isinstance(r["voiceprint_suggest"], list))

    # 周日（10-18）：另存周报 <ISO 年-W周>.json 和 .md，覆盖周一到周日
    put(os.path.join(base, "2026-10-17", "05b_综合.json"), {"headline": "周六", "threads": [thread("T1", "周六的事", "main", "丙", "丙的结果")]})
    W.run("2026-10-18", False, ask_fn=fake_ask, base=base, ledger=LEDGER, ppl=ppl, index=False)
    names = sorted(os.listdir(wd))
    check("周日：rolling 之外另存周报 json 和 md", names == ["2026-W42.json", "2026-W42.md", "rolling.json"], str(names))
    wk = core.load_json(os.path.join(wd, "2026-W42.json"))
    md = open(os.path.join(wd, "2026-W42.md"), encoding="utf-8").read()
    check("周报覆盖周一到周日、标明是周报和周数", wk["kind"] == "weekly" and wk["iso"] == "2026-W42" and wk["start"] == "2026-10-12" and wk["end"] == "2026-10-18"
          and core.load_json(os.path.join(wd, "rolling.json"))["kind"] == "rolling")
    check("周报 md 有各板块", md.startswith("# 2026-W42 周报（2026-10-12 至 2026-10-18）") and "## 这周定了什么" in md and "## 还挂着，要你处理" in md and "## 下周要留意" in md and "10-14 每号每月 200 元" in md, md[:300])
    check("周日那次也调了一次模型（共两次）", len(calls) == 2)

    # 失败不动已有的 rolling.json
    old = open(os.path.join(wd, "rolling.json"), encoding="utf-8").read()

    def bad_ask(prompt, cwd):
        raise RuntimeError("模型挂了")
    try:
        W.run("2026-10-19", False, ask_fn=bad_ask, base=base, ledger=LEDGER, ppl=ppl, index=False)
        raised = False
    except RuntimeError:
        raised = True
    check("模型失败：抛错、rolling.json 一字不动", raised and open(os.path.join(wd, "rolling.json"), encoding="utf-8").read() == old)
    check("一天结果都没有：不调模型、不出周报", W.run("2026-12-31", False, ask_fn=bad_ask, base=base, ledger=LEDGER, ppl=ppl, index=False) is None)


# ---------------------------------------------------------------- 4 总览页
def mini_day(day):
    return {"day": day, "phone": "main", "events": [], "summary": {}, "story": f"{day} 这天的故事。", "core": [], "decisions": [], "todos": [
        {"text": f"{day} 的待办一", "who": "本人", "kind": "待办"}, {"text": f"{day} 的待办二", "who": "老陈", "kind": "待办", "when": "明天"}]}


def load_old_view():
    if not os.path.exists(BACKUP_VIEW):
        return None
    spec = importlib.util.spec_from_file_location("tl.view_old", BACKUP_VIEW)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def mask(s):
    return re.sub(r"生成于 \d{4}-\d{2}-\d{2} \d{2}:\d{2}", "生成于 X", s)


def payload_items(html):
    m = re.search(r'<script type="application/json" id="payload">(.*?)</script>', html, re.S)
    return pageitems.items_from((json.loads(m.group(1)) or {}).get("data"))


def test_view():
    days = [mini_day("2026-10-14"), mini_day("2026-10-15"), mini_day("2026-10-16")]
    wdir = os.path.join(core.TL_ROOT, "理解", "_weekly")
    check("准备：测试用的总览目录里没有 rolling.json", not os.path.exists(os.path.join(wdir, "rolling.json")))
    no_wk = view.render_index(days)
    old = load_old_view()
    if old:
        check("没有 rolling.json：和改之前的 render_index 一字不差", mask(old.render_index(days)) == mask(no_wk))
    else:
        print("跳过 和改之前的 render_index 逐字对比（没找到备份 view.py）")
    check("没有 rolling.json：页面里没有这一块的任何痕迹", not any(x in no_wk for x in ("wk-recent", "wkb", "最近 7 天", "往期周报")))
    # 坏的 rolling.json 也当没有
    os.makedirs(wdir, exist_ok=True)
    open(os.path.join(wdir, "rolling.json"), "w", encoding="utf-8").write("{坏的")
    check("rolling.json 坏了：当没有，页面一字不差", mask(view.render_index(days)) == mask(no_wk))
    put(os.path.join(wdir, "rolling.json"), {"summary": "没有起止日期的不算"})
    check("rolling.json 缺起止日期：当没有", mask(view.render_index(days)) == mask(no_wk))
    # 有 rolling.json
    r = W.norm_weekly(good_raw(summary="这周只有 10-14、10-15 两天有记录：账号费用落定，采购未拍板，下周一要跟进蒋凤兰，另有一件事需要本人决定要不要继续做下去。"))
    r.update(version=1, kind="rolling", start="2026-10-09", end="2026-10-15", days_with_data=["2026-10-14", "2026-10-15"], generated="2026-10-16T11:00:00",
             voiceprint_suggest=[{"name": "任勇", "days": 3, "day_list": [], "text": "建议给任勇建声纹：最近 14 天有 3 天当面或电话聊过"}])
    put(os.path.join(wdir, "rolling.json"), r)
    html = view.render_index(days)
    check("有 rolling.json：出现「最近 7 天」，在待办汇总上面", "最近 7 天" in html and html.index('id="wk-recent"') < html.index('id="tdr"') < html.index('class="grid"'))
    check("标题旁有起止、有记录天数、整理时间", "10-09 至 10-15 · 有记录 2 天 · 10-16 11:00 整理" in html)
    for must in ("这周只有 10-14、10-15 两天有记录", "每号每月 200 元经吴洋转付", "Mac mini 采购", "同意赵工代购，10-15 转向 DGX 的账，还没拍板。", "回复秦承泽有没有报价模板",
                 "24G Mac mini 预计 10-24 发货", "商量培训取消和 Mac mini 采购", "10-22 提醒 Claude 账号群那位升级 max", "建议给任勇建声纹：最近 14 天有 3 天当面或电话聊过"):
        check(f"页面有（全文，不截断）：{must[:18]}", must in html)
    check("各板块标题", all(x in html for x in ("这周定了什么", "各件事的进展", "还挂着，要你处理", "在等别人", "下周要留意", "往来多的人", "建议建声纹")))
    check("块里没有省略号截断", "…" not in html[html.index('id="wk-recent"'):html.index('id="tdr"')])
    check("没有往期周报时，展开处写明", "往期周报" in html and "还没有往期周报" in html)
    check("加了这一块的 CSS", ".wkb-card" in html and ".wkb-card" not in no_wk)
    # 待办条目快照不被打乱
    check("待办条目快照（pageitems）有无周报块都一样", payload_items(html) == payload_items(no_wk) and len(payload_items(html)) > 0)
    li = lambda s: re.findall(r'<li data-n="(\d+)" data-t="([^"]*)"', s)
    check("待办汇总的 li[data-n] 序号和内容有无周报块都一样", li(html) == li(no_wk) and len(li(html)) == 6, str(li(html)))
    check("周报块里没有 data-n、id=tdr", 'data-n' not in html[html.index('id="wk-recent"'):html.index('id="tdr"')])
    # 往期周报
    put(os.path.join(wdir, "2026-W41.json"), dict(r, kind="weekly", iso="2026-W41", start="2026-10-05", end="2026-10-11", summary="上一周：培训取消、账号费用落定。"))
    put(os.path.join(wdir, "2026-W40.json"), dict(r, kind="weekly", iso="2026-W40", start="2026-09-28", end="2026-10-04", summary="再上一周：国庆。"))
    open(os.path.join(wdir, "不是周报.json"), "w").write("{}")
    html2 = view.render_index(days)
    check("往期周报：份数、新的在前、各自可展开", "往期周报（2 份）" in html2 and html2.index("2026-W41") < html2.index("2026-W40") and "上一周：培训取消、账号费用落定。" in html2
          and html2.count('class="wkb-one"') == 2)
    check("往期周报里的待办汇总序号仍然不变", li(html2) == li(no_wk) and payload_items(html2) == payload_items(no_wk))
    # 没有任何一天时不显示
    check("没有任何一天的数据：总览页是空页，不显示这一块", "wk-recent" not in view.render_index([]))
    # 恶意文字被转义
    r2 = dict(r, summary="<script>alert(1)</script>")
    put(os.path.join(wdir, "rolling.json"), r2)
    check("文字都转义", "<script>alert(1)</script>" not in view.render_index(days) and "&lt;script&gt;alert(1)&lt;/script&gt;" in view.render_index(days))
    put(os.path.join(wdir, "rolling.json"), r)


def test_view_closed():
    """「最近 7 天」按现在的账本去掉已办、不用做了的待办（checks-report 2026-10-17 §二.1）；往期周报是快照，不改；账本读不到照旧全显示。"""
    days = [mini_day("2026-10-14"), mini_day("2026-10-15"), mini_day("2026-10-16")]
    wdir = os.path.join(core.TL_ROOT, "理解", "_weekly")
    lp = os.environ["SKEL_LEDGER"]
    keep_led = open(lp, "rb").read() if os.path.exists(lp) else None

    def item(i, st):
        return {"id": i, "text": f"账本条目{i}", "who": "本人", "since": "2026-10-16", "status": st, "thread": "", "last_reported": "", "last_checked": "", "history": []}

    def put_led(pairs):
        put(lp, {"version": 1, "items": [item(i, st) for i, st in pairs]})

    base = W.norm_weekly(good_raw())
    base.update(version=1, kind="rolling", start="2026-10-09", end="2026-10-15", days_with_data=["2026-10-14", "2026-10-15"], generated="2026-10-16T11:00:00")
    rolling = dict(base,
                   pending=[{"text": "待办甲被放弃了", "since": "10-16", "ledger_id": "LA"}, {"text": "待办乙已经办了", "since": "10-16", "ledger_id": "LB"},
                            {"text": "待办丙还挂着", "since": "10-16", "ledger_id": "LC"}, {"text": "待办丁没有编号", "since": "10-16", "ledger_id": ""},
                            {"text": "待办戊编号不在账本里", "since": "10-16", "ledger_id": "LZ"}],
                   waiting=[{"text": "等待己还在等", "who": "老陈", "since": "10-16", "ledger_id": "LD"}, {"text": "等待庚已放弃", "who": "任勇", "since": "10-15", "ledger_id": "LE"}])
    put(os.path.join(wdir, "rolling.json"), rolling)
    put(os.path.join(wdir, "2026-W41.json"), dict(rolling, kind="weekly", iso="2026-W41", start="2026-10-05", end="2026-10-11", summary="上一周快照。"))
    blk = lambda h: h[h.index('id="wk-recent"'):h.index('id="wk-past"')]            # 「最近 7 天」那一块（不含往期周报）
    sec_of = lambda b, title: b[b.index(title):b.index("</details>", b.index(title))]

    # 账本不存在 / 坏了：照旧全显示，没有说明那句
    if os.path.exists(lp):
        os.remove(lp)
    h0 = view.render_index(days)
    b0 = blk(h0)
    check("最近 7 天：账本读不到 → 照旧全显示，没有「已办或不用做了」那句", all(x in b0 for x in ("待办甲被放弃了", "待办乙已经办了", "等待庚已放弃")) and "这几天已办或不用做了" not in h0)
    open(lp, "w", encoding="utf-8").write("{坏的")
    check("最近 7 天：账本坏了 → 照旧全显示（页面一字不差）", mask(view.render_index(days)) == mask(h0))
    # 账本里都还挂着：一字不差
    put_led([("LA", "open"), ("LB", "waiting"), ("LC", "open"), ("LD", "waiting"), ("LE", "open")])
    check("最近 7 天：账本里这些条目都还挂着 → 和读不到账本时一字不差", mask(view.render_index(days)) == mask(h0))
    # 有已办、放弃的
    put_led([("LA", "dropped"), ("LB", "done"), ("LC", "open"), ("LD", "waiting"), ("LE", "dropped")])
    h1 = view.render_index(days)
    b1 = blk(h1)
    pend, wait = sec_of(b1, "还挂着，要你处理"), sec_of(b1, "在等别人")
    check("最近 7 天：账本里 dropped、done 的待办不列；还挂着的、没有编号的、编号不在账本里的照常列", "待办甲被放弃了" not in b1 and "待办乙已经办了" not in b1 and "待办丙还挂着" in pend and "待办丁没有编号" in pend and "待办戊编号不在账本里" in pend)
    check("最近 7 天：「在等别人」也去掉已放弃的", "等待庚已放弃" not in b1 and "等待己还在等" in wait)
    check("最近 7 天：节末加一句浅色小字，写去掉了几条", '<p class="wkb-m wkb-gone">另有 2 条这几天已办或不用做了</p>' in pend and '<p class="wkb-m wkb-gone">另有 1 条这几天已办或不用做了</p>' in wait and ".wkb-gone" in h1)
    check("最近 7 天：节标题里的条数是剩下的条数（3 条、1 条），小字不算进去", "还挂着，要你处理 <span class=\"wkb-m\">· 3</span>" in pend and "在等别人 <span class=\"wkb-m\">· 1</span>" in wait)
    check("最近 7 天：其他板块（这周定了什么、下周要留意…）不受影响，块里没有省略号", all(x in b1 for x in ("每号每月 200 元经吴洋转付", "10-22 提醒 Claude 账号群那位升级 max", "Mac mini 采购")) and "…" not in b1)
    check("往期周报是当时的快照，不改：里面仍有被放弃、已办的那几条", all(x in h1[h1.index('id="wk-past"'):] for x in ("待办甲被放弃了", "待办乙已经办了", "等待庚已放弃")) and "这几天已办或不用做了" not in h1[h1.index('id="wk-past"'):])
    check("待办汇总的 li[data-n] 序号不受影响（周报块里没有 data-n）", "data-n" not in b1)
    # 整节都关了：只剩说明那句
    put_led([("LA", "dropped"), ("LB", "done"), ("LC", "done"), ("LD", "waiting"), ("LE", "done")])
    rolling2 = dict(rolling, pending=[x for x in rolling["pending"] if x["ledger_id"] in ("LA", "LB", "LC")])
    put(os.path.join(wdir, "rolling.json"), rolling2)
    b2 = blk(view.render_index(days))
    pend2 = sec_of(b2, "还挂着，要你处理")
    check("最近 7 天：一节里的待办全关了 → 这一节只剩一句「另有 3 条这几天已办或不用做了」，没有空列表", "另有 3 条这几天已办或不用做了" in pend2 and "<ul>" not in pend2 and "<li>" not in pend2 and "· 0" in pend2, pend2)
    # 重新打开（账本现在是 open）→ 又显示
    put_led([("LA", "open"), ("LB", "done"), ("LC", "done"), ("LD", "waiting"), ("LE", "done")])
    put(os.path.join(wdir, "rolling.json"), rolling)
    b3 = blk(view.render_index(days))
    check("最近 7 天：按现在的账本——被本人重新打开的（open）又显示", "待办甲被放弃了" in b3 and "待办乙已经办了" not in b3)
    # write_index（总览页只重出这一页）也是这个口径
    for d in ("2026-10-14", "2026-10-15"):
        put(core.events_path(d), mini_day(d))
    put_led([("LA", "dropped"), ("LB", "done"), ("LC", "open"), ("LD", "waiting"), ("LE", "dropped")])
    html_idx = open(view.write_index(), encoding="utf-8").read()
    check("write_index：重出的总览页里，已关闭的待办不再列", "待办甲被放弃了" not in blk(html_idx) and "待办丙还挂着" in blk(html_idx) and "另有 2 条这几天已办或不用做了" in blk(html_idx))
    # 还原
    shutil.rmtree(os.path.join(core.TL_ROOT, "html"), ignore_errors=True)
    if keep_led is None:
        if os.path.exists(lp):
            os.remove(lp)
    else:
        open(lp, "wb").write(keep_led)
    for fn in ("2026-W41.json",):
        os.remove(os.path.join(wdir, fn))
    put(os.path.join(wdir, "rolling.json"), W.norm_weekly(good_raw()) | dict(version=1, kind="rolling", start="2026-10-09", end="2026-10-15", days_with_data=["2026-10-14", "2026-10-15"], generated="2026-10-16T11:00:00"))


def test_write_index():
    for d in ("2026-10-14", "2026-10-15"):
        put(core.events_path(d), mini_day(d))
    html_dir = os.path.join(core.TL_ROOT, "html")
    os.makedirs(html_dir, exist_ok=True)
    keep = os.path.join(html_dir, "2026-10-14.html")
    open(keep, "w", encoding="utf-8").write("<html>日页别碰</html>")
    ev_before = {fn: open(os.path.join(core.TL_ROOT, "events", fn), "rb").read() for fn in os.listdir(os.path.join(core.TL_ROOT, "events"))}
    p = W.rebuild_index()
    html = open(p, encoding="utf-8").read()
    check("write_index：只写 index.html，含「最近 7 天」", p == os.path.join(html_dir, "index.html") and "最近 7 天" in html and "2026-10-15" in html)
    check("write_index：不碰日页、不改 events", open(keep, encoding="utf-8").read() == "<html>日页别碰</html>" and sorted(os.listdir(html_dir)) == ["2026-10-14.html", "index.html"]
          and {fn: open(os.path.join(core.TL_ROOT, "events", fn), "rb").read() for fn in os.listdir(os.path.join(core.TL_ROOT, "events"))} == ev_before)


def main():
    test_recent()
    test_recent_limit()
    test_understand_section()
    test_names()
    test_voice()
    test_ledger_view()
    test_norm()
    test_collect_and_run()
    test_view()
    test_view_closed()
    test_write_index()
    print(f"\n{'全部通过' if not check.failed else str(check.failed) + ' 项失败'}")
    if not check.failed:
        shutil.rmtree(TMP, ignore_errors=True)
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
