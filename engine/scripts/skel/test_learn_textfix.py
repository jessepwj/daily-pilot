"""test_learn_textfix：本人在网页上对某条待办「写一句」更正了待办的内容，要回写账本条目的 text，旧文字进 history（2026-10-21 第 3 条）。
起因：10-20 14:35 本人对 L20261019-12「10-21 晚饭后和老陈定拍哪二三十个博主」写「注意这个不是定二30个博主设定二30个作品，每一个博主可能有五个作品左右」，
这句只进了 history 的 note，条目 text 没改，写回页面一直用旧文字（要等整理会话 10-21 手工改）。学反馈当时还明说「账本已经当场改好，不要再写 ledger」，模型写了也会被 norm_result 丢掉。
  一、norm_result：网页「写一句」标签的那句话，模型给了 new_text 的 ledger 变更放行（强制目标是打标签的那条、强制 progress，不动状态）；没有 new_text 的、别的标签（已办……）的照旧丢
  二、ledger.learn_apply / text_fix：改文字的条件（new_text 非空、不一样、和原文字像、不超长、本人原话逐字对得上），拿不准就不改；旧文字进 history（text_before）；同一条反馈不重复改；状态不动
  三、learn.apply_ledger 端到端（假的模型回复、临时账本）：改了文字；试运行不落盘
  四、提示词：「写一句」的标签带上账本里这条现在的文字，说明有更正待办内容这个例外；别的标签没有
全在临时目录里，不碰真账本和真 answers.jsonl，不调模型。
  cd scripts && python3 -m skel.test_learn_textfix
"""
import json
import os
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
TMP = tempfile.mkdtemp(prefix="learn-textfix-test-")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ.setdefault("PHONE_ID", "main")
from skel import learn as LN  # noqa: E402
from skel import ledger as L  # noqa: E402

FAILS = []
OLD = "10-21 晚饭后和老陈定拍哪二三十个博主"
NEW = "10-21 晚饭后和老陈定拍哪二三十个作品（每个博主约五个作品）"
NOTE = "注意这个不是定二30个博主设定二30个作品，每一个博主可能有五个作品左右"
QUOTE = "注意这个不是定二30个博主设定二30个作品"


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {str(info)[:300]}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


def fresh(status="open"):
    L.save({"version": 1, "items": [
        {"id": "L20261019-12", "text": OLD, "who": "本人", "since": "2026-10-19", "status": status, "thread": "视频内容安排", "last_reported": "", "last_checked": "",
         "history": [{"day": "2026-10-19", "mode": "night", "change": "new", "note": "当面录音 17:31:55", "status": "open"}]},
        {"id": "L20261019-14", "text": "约 10-26 告诉陆远升级高级版和补差价金额", "who": "本人", "since": "2026-10-19", "status": "open", "thread": "软件订阅合买", "last_reported": "", "last_checked": "", "history": []}]})


def tag_rec(**kw):
    r = {"day": "2026-10-20", "time": "2026-10-20 14:35", "message_id": "web-1792478100286", "text": f"【网页标签】本人在网页上给待办「{OLD}」写了一句：{NOTE}",
         "source": "web", "kind": "tag", "tag": "写一句", "ledger_id": "L20261019-12", "applied": True, "note": NOTE}
    r.update(kw)
    return r


def model_out(**over):
    x = {"ledger_id": "L20261019-12", "text": OLD, "change": "progress", "who": "", "note": "", "new_text": NEW, "source": "web-1792478100286", "quote": QUOTE}
    x.update(over)
    return {"day_facts": [], "priors": [], "people": [], "rules": [], "tasks": [], "relay": [], "conflicts": [], "ledger": [x]}


def item(iid="L20261019-12"):
    return next(x for x in L.load()["items"] if x["id"] == iid)


def t_norm_result():
    a = tag_rec()
    res = LN.norm_result(model_out(), [a])
    check("norm_result：网页「写一句」标签、模型给了 new_text 的 ledger 变更放行（旧代码把网页标签的 ledger 一律丢掉）", len(res["ledger"]) == 1 and res["ledger"][0]["new_text"] == NEW, str(res["ledger"]))
    x = res["ledger"][0] if res["ledger"] else {}
    check("norm_result：放行的变更强制 change=progress（不动状态）、目标是打标签的那条", x.get("change") == "progress" and x.get("ledger_id") == "L20261019-12" and x.get("who") == "", str(x))
    res2 = LN.norm_result(model_out(change="done", ledger_id="L20261019-14"), [a])
    check("norm_result：模型把 change 写成 done、编号写错：改回 progress、改回打标签的那条", res2["ledger"] and res2["ledger"][0]["change"] == "progress" and res2["ledger"][0]["ledger_id"] == "L20261019-12", str(res2["ledger"]))
    res3 = LN.norm_result(model_out(new_text=""), [a])
    check("norm_result：没有 new_text 的 ledger 变更照旧丢（网页标签账本已当场改好）", res3["ledger"] == [])
    res4 = LN.norm_result(model_out(), [tag_rec(tag="已办", note="")])
    check("norm_result：「已办」这类别的标签带 new_text 也丢", res4["ledger"] == [])
    res5 = LN.norm_result(model_out(), [tag_rec(applied=False)])
    check("norm_result：不是 applied 的记录不走这条例外，按普通反馈处理（保留）", len(res5["ledger"]) == 1)
    res6 = LN.norm_result(model_out(quote=QUOTE), [tag_rec()])
    check("norm_result：quote 是本人原话里的逐字片段 → quote_ok", res6["ledger"][0]["quote_ok"] is True)


def t_text_fix():
    fresh()
    it = item()
    ok, why = L.text_fix(it, {"new_text": NEW, "quote": QUOTE, "quote_ok": True, "source": "web-1", "date": "2026-10-20"})
    check("text_fix：条件都满足 → 改了 text", ok and it["text"] == NEW, why)
    h = it["history"][-1]
    check("text_fix：旧文字进 history（text_before），记 mode=learn、source、本人原话", h["text_before"] == OLD and h["text_after"] == NEW and h["mode"] == "learn" and h["source"] == "web-1" and QUOTE in h["note"] and OLD in h["note"], str(h))
    check("text_fix：状态不动", it["status"] == "open")
    ok2, why2 = L.text_fix(it, {"new_text": NEW + "。", "quote": QUOTE, "quote_ok": True, "source": "web-1"})
    check("text_fix：同一条反馈（source）已经改过，不重复改", not ok2 and it["text"] == NEW and "已经改过" in why2, why2)
    fresh()
    it = item()
    for name, ch in (("改正后和原来一样", {"new_text": OLD, "quote_ok": True}), ("本人原话对不上（quote_ok 假）", {"new_text": NEW, "quote_ok": False}),
                     ("差太多（换成了另一件事）", {"new_text": "给陆远发微信问升级的事", "quote_ok": True}), ("太长", {"new_text": NEW + "，" * 3 + "很长" * 120, "quote_ok": True}),
                     ("太短", {"new_text": "拍", "quote_ok": True}), ("空", {"new_text": "  ", "quote_ok": True})):
        ok, why = L.text_fix(it, dict(ch, source="web-x"))
        check(f"text_fix：拿不准就不改——{name}", not ok and it["text"] == OLD and len(it["history"]) == 1, why)


def t_learn_apply():
    fresh()
    led = L.load()
    ch = {"ledger_id": "L20261019-12", "text": OLD, "change": "progress", "note": "", "who": "", "source": "web-1", "date": "2026-10-20", "new_text": NEW, "quote": QUOTE, "quote_ok": True}
    item_, why = L.learn_apply(led, ch)
    check("learn_apply：change=progress + new_text：改文字，没有别的话要记就不再多记一笔 progress", item_["text"] == NEW and len(item_["history"]) == 2 and "文字改为" in why, str(item_["history"]))
    item2, why2 = L.learn_apply(led, ch)
    check("learn_apply：同一条反馈再来一遍不变", item2["text"] == NEW and len(item2["history"]) == 2, why2)
    fresh()
    led = L.load()
    it3, why3 = L.learn_apply(led, dict(ch, change="done", note="已办", new_text=NEW))
    check("learn_apply：change=done 带 new_text：状态和文字都改，history 两笔", it3["status"] == "done" and it3["text"] == NEW and len(it3["history"]) == 3, str(it3["history"]))
    fresh()
    led = L.load()
    it4, why4 = L.learn_apply(led, dict(ch, new_text="给陆远发微信"))
    check("learn_apply：拿不准（差太多）不改文字，也不乱记 progress", it4["text"] == OLD and len(it4["history"]) == 1 and "没改文字" in why4, why4)
    fresh()
    led = L.load()
    it5, _ = L.learn_apply(led, {"ledger_id": "L20261019-12", "text": "", "change": "progress", "note": "有进展", "who": "", "source": "web-9", "date": "2026-10-20"})
    check("learn_apply：没有 new_text 时和以前一样（记一笔 progress）", it5["text"] == OLD and it5["history"][-1]["note"] == "有进展")


def t_apply_end_to_end():
    fresh()
    a = tag_rec()
    raw = model_out()
    res = LN.norm_result(raw, [a])
    chg, miss = LN.apply_ledger(res["ledger"], dry=True)
    check("端到端：试运行算出会改文字，账本文件一个字没动", chg and chg[0]["text"] == NEW and chg[0].get("text_before") == OLD and item()["text"] == OLD, str(chg))
    chg, miss = LN.apply_ledger(res["ledger"], dry=False)
    it = item()
    check("端到端：落盘后账本条目的 text 是改正后的、旧文字在 history、状态没动", it["text"] == NEW and it["status"] == "open" and it["history"][-1]["text_before"] == OLD and not miss, str(it))
    # 写回页面用的就是账本的 text
    check("端到端：另一条不受影响", item("L20261019-14")["text"].startswith("约 10-26"))


def t_prompt():
    fresh()
    a = tag_rec()
    lines = LN.tag_item_lines(a)
    check("提示词：「写一句」的标签带上账本编号和这条现在的文字", len(lines) == 1 and "L20261019-12" in lines[0] and OLD in lines[0], str(lines))
    check("提示词：别的标签（已办）、飞书回复、网页反馈框没有这几行", LN.tag_item_lines(tag_rec(tag="已办", note="")) == [] and LN.tag_item_lines({"message_id": "om_1", "text": "x"}) == []
          and LN.tag_item_lines({"message_id": "web-2", "source": "web", "kind": "feedback", "text": "x"}) == [])
    p = LN.build_prompt([a])
    check("提示词：build_prompt 里有这几行，且说明了更正待办内容这个例外和 new_text 字段", OLD in p and "更正待办内容" in p and "new_text" in p and "账本已经当场改好" in p, "")
    p2 = LN.build_prompt([tag_rec(tag="已办", note="")])
    check("提示词：「已办」标签的标题不提例外", "更正待办内容」）" not in LN.feedback_header(tag_rec(tag="已办", note="")) and "更正待办内容" in LN.feedback_header(a))
    check("提示词：learn.md 的输出格式里有 new_text", '"new_text"' in LN.read(LN.PROMPT))


def main():
    for name, fn in (("norm_result", t_norm_result), ("text_fix", t_text_fix), ("learn_apply", t_learn_apply), ("端到端", t_apply_end_to_end), ("提示词", t_prompt)):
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
