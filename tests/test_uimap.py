"""What the controls of a window are taken for, one rule at a time. Whole windows of real apps: test_agent_samples.py."""

from __future__ import annotations

from typing import Any

import pytest

from daily_pilot.hub import uimap

FOCUSABLE = uimap.FOCUSABLE


class Page:
    """A window put together control by control."""

    def __init__(self, name: str = "Chatter") -> None:
        self.rows: list[list[Any]] = []
        self.count: dict[int, int] = {}
        self.win = self.add(-1, "AXWindow", name, (0, 0, 1200, 800))

    def add(self, up: int, role: str, name: str = "", box: tuple[int, int, int, int] = (0, 0, 0, 0), *, value: str = "", cls: str = "", hint: str = "", ident: str = "", flags: int = 0) -> int:
        nth = self.count.get(up, 0)
        self.count[up] = nth + 1
        self.rows.append([up, nth, role, "", name, "", value, "", ident, "", cls, hint, "", *box, flags])
        return len(self.rows) - 1

    def entry(self, up: int, text: str, y: int, cls: str = "cell", flags: int = FOCUSABLE) -> None:
        e = self.add(up, "AXGroup", box=(10, y, 230, 36), cls=cls, flags=flags)
        self.add(e, "AXStaticText", value=text, box=(20, y + 8, 14 * len(text), 20))

    def composer(self, hint: str = "") -> None:
        self.add(self.win, "AXTextArea", box=(300, 720, 800, 44), hint=hint, flags=FOCUSABLE)

    def said(self, *texts: str, y: int = 80) -> int:
        log = self.add(self.win, "AXGroup", box=(280, 60, 860, 600), cls="log")
        for t in texts:
            self.add(log, "AXStaticText", value=t, box=(300, y, 600, 20))
            y += 50
        return log

    def read(self, **kw: Any) -> uimap.UIMap:
        return uimap.analyse({"ok": True, "os": "macos", "window": "Chatter", "rows": self.rows}, app="Chatter", **kw)


def titles(m: uimap.UIMap) -> list[str]:
    return [r.title for r in m.rows]


@pytest.mark.parametrize("flags", [FOCUSABLE, 0])
def test_a_short_list_is_not_one_entry(flags):
    p = Page()
    side = p.add(p.win, "AXGroup", box=(10, 100, 231, 108), cls="chats")
    for k, t in enumerate(("写一个排序函数", "周报怎么写", "旅行计划")):
        p.entry(side, t, 100 + 36 * k, flags=flags)
    p.composer()
    assert titles(p.read()) == ["写一个排序函数", "周报怎么写", "旅行计划"]


def test_features_that_look_like_conversations_stand_in_a_frame_of_their_own():
    p = Page()
    side = p.add(p.win, "AXGroup", box=(0, 0, 260, 800))
    top, low = p.add(side, "AXGroup", box=(0, 0, 260, 200)), p.add(side, "AXGroup", box=(0, 200, 260, 400))
    for k, t in enumerate(("开一局", "万花筒", "模板库", "好物", "回收站")):
        p.entry(top, t, 10 + 36 * k)
    for k, t in enumerate(("写一个排序函数", "周报怎么写", "旅行计划")):
        p.entry(low, t, 210 + 36 * k)
    p.composer()
    assert titles(p.read()) == ["写一个排序函数", "周报怎么写", "旅行计划"]


def test_the_name_above_the_messages_may_begin_like_a_feature():
    p = Page()
    side = p.add(p.win, "AXList", box=(0, 0, 260, 800), cls="history")
    for k, t in enumerate(("写一个排序函数", "翻译这段英文", "旅行计划")):
        p.add(side, "AXLink", t, (10, 90 + 36 * k, 240, 34), cls="chat-item", flags=FOCUSABLE)
    p.add(p.win, "AXStaticText", value="翻译这段英文", box=(300, 20, 200, 20))
    p.said("帮我翻译一下", "好的，译文如下")
    p.composer("输入消息")
    assert p.read().current().title == "翻译这段英文"


def test_what_a_thought_line_tells_and_what_it_does_not():
    p = Page()
    p.said("写一个快速排序", "已思考 3 秒", "可以，代码如下", "12:31 · 128 tokens", "换成归并", "再短一点", "已思考 1 秒", "好的", "12:32 · 64 tokens")
    p.composer()
    m = p.read()
    assert [(x.role, x.markdown) for x in m.messages] == [("user", "写一个快速排序"), ("assistant", "可以，代码如下"), ("user", "换成归并\n\n再短一点"), ("assistant", "好的")]
    assert m.how["user"] == "guess" and not any(q["part"] == "user" for q in m.problems)
    p = Page()  # an agent that thinks again in the middle of its work: what it wrote before is not mine
    p.said("修一下登录", "已思考 3 秒", "先看代码。", "问题在这里。", "已思考 2 秒", "改好了。")
    p.composer()
    assert [(x.role, x.markdown) for x in p.read().messages] == [("user", "修一下登录"), ("assistant", "先看代码。\n\n问题在这里。"), ("assistant", "改好了。")]


def test_time_and_cost_are_left_out_but_an_answer_about_them_is_not():
    p = Page()
    p.said("这段话多长", "已思考 3 秒", "大约 128 tokens", "12:31 · 128 tokens · 2.1s")
    p.composer()
    assert p.read().messages[-1].markdown == "大约 128 tokens"


def test_two_messages_of_mine_in_a_row_stay_two():
    p = Page()
    p.said("先说一件事情", "再说一件事情")
    p.composer()
    assert [(x.role, x.markdown) for x in p.read(sent=["先说一件事情", "再说一件事情"]).messages] == [("user", "先说一件事情"), ("user", "再说一件事情")]


def test_a_text_without_any_sign_of_who_said_it_is_kept_aside_or_warned_about():
    p = Page()
    p.said("写一个快速排序", "可以，代码如下")
    p.composer()
    m = p.read()
    assert m.messages == [] and "代码如下" in m.greeting[0].markdown  # may be an empty page with a greeting
    p = Page()
    p.said(*[f"第{k}段，说了一些具体的内容，" + "很长" * 40 for k in range(9)])
    p.composer()
    assert [q["part"] for q in p.read().problems if q["part"] == "user"] == ["user"]


def test_small_nameless_boxes_beside_the_text_box():
    p = Page()
    p.said("你好")
    p.composer()
    wrap = p.add(p.win, "AXGroup", box=(1106, 724, 36, 36))
    p.add(wrap, "AXGroup", box=(1106, 724, 36, 36), cls="go", flags=FOCUSABLE)
    p.add(p.win, "AXGroup", box=(270, 724, 28, 28), cls="clip", flags=FOCUSABLE)  # on the left: something to attach
    p.add(p.win, "AXGroup", box=(1106, 100, 36, 36), cls="far", flags=FOCUSABLE)
    assert [n.cls for n in p.read().near] == ["go"]


@pytest.mark.parametrize("rule", [{"under": "chats"}, {"kind": "group", "under": "chats"}, {"class": "cell"}])
def test_a_rule_for_the_list_need_not_name_the_level(rule):
    p = Page()
    side = p.add(p.win, "AXGroup", box=(10, 100, 231, 108), cls="chats")
    inner = p.add(side, "AXGroup", box=(10, 100, 231, 108))
    for k, t in enumerate(("写一个排序函数", "周报怎么写", "旅行计划")):
        p.entry(inner, t, 100 + 36 * k)
    p.composer()
    assert titles(p.read(profile={"pick": {"conversation": rule}})) == ["写一个排序函数", "周报怎么写", "旅行计划"]


def test_a_rule_that_spells_out_a_whole_word_finds_it():
    p = Page()
    side = p.add(p.win, "AXGroup", box=(10, 100, 231, 108), cls="chats-rail wide")
    for k, t in enumerate(("写一个排序函数", "周报怎么写", "旅行计划")):
        p.entry(side, t, 100 + 36 * k, cls="cell lit" if k == 1 else "cell ")
    p.composer()
    m = p.read(profile={"pick": {"conversation": {"class": "^cell$", "under": "^chats-rail$"}}})
    assert len(m.rows) == 3 and m.how["conversations"] == "profile"


def test_a_list_that_only_looks_like_one_is_called_a_guess():
    p = Page()
    side = p.add(p.win, "AXGroup", box=(10, 100, 231, 400))
    for k, t in enumerate(("开个新的", "万花筒", "百宝箱", "心愿单")):
        p.entry(side, t, 100 + 36 * k)
    p.composer()
    assert p.read().how["conversations"] == "guess"


@pytest.mark.parametrize("ids", [("V1StGXR8_Z5jdHi6B-myT", "p3Qk0aLmWz_9xTnVbC-e", "Uakgb_J5m9gK0lWvYpZqR"), ("budget-2026", "names-for-a-cat", "hangzhou")])
def test_entries_with_an_id_of_their_own_are_one_list(ids):
    p = Page()
    side = p.add(p.win, "AXGroup", box=(0, 0, 260, 800))
    for k, name in enumerate(("预算怎么排", "给猫取名字", "杭州两天")):
        p.add(side, "AXButton", name, (10, 90 + 40 * k, 230, 36), ident=f"conversation-item-{ids[k]}", flags=FOCUSABLE)
    p.said("你好", "你好，有什么可以帮你")
    p.composer("输入消息")
    assert titles(p.read()) == ["预算怎么排", "给猫取名字", "杭州两天"]


def test_the_time_beside_a_message_is_not_part_of_it():
    p = Page()
    log = p.add(p.win, "AXGroup", box=(280, 60, 860, 600), cls="log")
    for k, (who, text) in enumerate((("user", "几点开会"), ("assistant", "14:30"), ("user", "要多久"), ("assistant", "两小时"))):
        m = p.add(log, "AXGroup", box=(300, 80 + 60 * k, 800, 50), cls=f"message-{who}")
        p.add(m, "AXStaticText", value=text, box=(300, 80 + 60 * k, 200, 20))
        p.add(m, "AXStaticText", value="14:31", box=(300, 104 + 60 * k, 40, 14))
    lone = p.add(log, "AXGroup", box=(300, 340, 800, 50), cls="message-assistant")  # its answer has not come yet
    p.add(lone, "AXStaticText", value="14:32", box=(300, 340, 40, 14))
    p.composer("输入消息")
    assert [(m.role, m.markdown) for m in p.read().messages] == [("user", "几点开会"), ("assistant", "14:30"), ("user", "要多久"), ("assistant", "两小时")]


@pytest.mark.parametrize("below, status", [
    ("正在回复…", "running"), ("正在思考中", "running"), ("Generating response...", "running"), ("正在运行 3 个任务", "running"),
    ("运行中 · 12s", "running"), ("3 小时前 · 运行中", "running"), ("Running tests 3/5", "running"),
    ("等待确认", "waiting_user"), ("Waiting for approval", "waiting_user"), ("需要你确认：删除文件", "waiting_user"),
    ("执行失败", "error"), ("Failed 3m ago", "error"), ("失败 2 次", "error"),
    ("失败的原因有 3", ""), ("error on line 12", ""), ("出错了，见第 3", ""), ("思考 3 分钟", ""), ("完成了 12:30", ""), ("正在运行的程序太多了", ""), ("3 小时前 · 失败的原因", ""),
])
def test_the_line_below_a_title_tells_the_state_or_is_a_preview(below, status):
    p = Page()
    side = p.add(p.win, "AXGroup", box=(0, 0, 260, 800))
    for k, name in enumerate(("预算怎么排", "给猫取名字", "杭州两天")):
        e = p.add(side, "AXLink", box=(10, 90 + 60 * k, 230, 54), cls="chat-item", flags=FOCUSABLE)
        p.add(e, "AXStaticText", value=name, box=(20, 95 + 60 * k, 200, 18))
        p.add(e, "AXStaticText", value=below if k == 1 else "昨天说到这里", box=(20, 118 + 60 * k, 200, 16))
    p.composer("输入消息")
    assert [(r.title, r.status) for r in p.read().rows] == [("预算怎么排", ""), ("给猫取名字", status), ("杭州两天", "")]


@pytest.mark.parametrize("lines, draft", [
    ([("is-empty is-editor-empty", "回复 Chatter…")], ""),
    ([("", "写了一段")], "写了一段"),
    ([("", "写了一段"), ("is-empty", "按 / 选命令")], "写了一段按 / 选命令"),  # the cursor stands on an empty line below it
])
def test_the_hint_of_an_empty_line_does_not_make_the_box_empty(lines, draft):
    p = Page()
    p.said("你好", "你好，有什么可以帮你")
    box = p.add(p.win, "AXTextArea", box=(300, 700, 800, 64), value="".join(t for _, t in lines), cls="tiptap ProseMirror", flags=FOCUSABLE)
    for k, (cls, text) in enumerate(lines):
        line = p.add(box, "AXGroup", box=(300, 700 + 20 * k, 800, 20), cls=cls)
        p.add(line, "AXStaticText", value=text, box=(300, 700 + 20 * k, 200, 20))
    assert p.read().draft == draft


def _bubbles(p: Page, *said: tuple[str, list[tuple[str, int]]]) -> None:
    """Answers across the page, my messages in a bubble at its right edge; nothing but the place tells them apart."""
    log, y = p.add(p.win, "AXGroup", box=(280, 60, 860, 600), cls="log"), 80
    for who, lines in said:
        high = 30 * len(lines)
        m = p.add(log, "AXGroup", box=(840, y, 300, high) if who == "user" else (300, y, 840, high))
        for k, (text, w) in enumerate(lines):
            line = p.add(m, "AXGroup", box=(840 if who == "user" else 300, y + 30 * k, 300 if who == "user" else 840, 30))
            p.add(line, "AXStaticText", value="\ufeff", box=(840 if who == "user" else 300, y + 30 * k, 0, 20))
            p.add(line, "AXStaticText", value=text, box=(840 if who == "user" else 300, y + 30 * k, w, 20))
        y += high + 30
    p.composer("输入消息")


def test_a_short_line_belongs_to_the_bubble_around_it():
    p = Page()
    _bubbles(p, ("user", [("下面几行只是测试格式，只回复两个字", 285), ("", 0), ("- 第二行", 60), ("1. 三", 30)]), ("assistant", [("收到", 30)]), ("user", [("好", 270)]), ("assistant", [("这里有一段比较长的回答，占满整行", 830)]))
    assert [(m.role, m.markdown) for m in p.read().messages] == [
        ("user", "下面几行只是测试格式，只回复两个字\n\n- 第二行\n\n1. 三"), ("assistant", "收到"), ("user", "好"), ("assistant", "这里有一段比较长的回答，占满整行"),
    ]


def test_the_right_one_of_two_cards_in_an_answer_is_not_mine():
    p = Page()
    log = p.add(p.win, "AXGroup", box=(280, 60, 860, 600), cls="log")
    for x, y, w, text, tw in ((840, 80, 300, "列两个方案，各说一句", 285), (300, 140, 840, "两个都行，第一个更省事，第二个更快", 830)):
        p.add(p.add(log, "AXGroup", box=(x, y, w, 30)), "AXStaticText", value=text, box=(x + 5, y, tw, 20))
    cards = p.add(log, "AXGroup", box=(300, 200, 840, 90))
    for x, words in ((300, "先手动改一遍"), (840, "写个脚本")):
        p.add(p.add(cards, "AXGroup", box=(x, 200, 300, 90)), "AXStaticText", value=words, box=(x + 10, 210, 90, 20))
    p.composer("输入消息")
    assert [m.role for m in p.read().messages] == ["user", "assistant"]


@pytest.mark.parametrize("x, words", [(388, ["季度报告.pdf", "2.3 MB"]), (380, ["引用的一句"]), (640, ["此致"]), (372, ["第三层甲项", "第三层乙项"])])
def test_an_indented_part_of_an_answer_is_not_mine(x, words):
    """What stands before it says nothing: a small picture, an icon, an empty cell. It goes on to the right edge all the same."""
    p = Page()
    log = p.add(p.win, "AXGroup", box=(300, 60, 680, 700), cls="log")
    p.add(p.add(log, "AXGroup", box=(820, 80, 160, 30)), "AXStaticText", value="给我一个计划", box=(825, 80, 150, 20))
    answer = p.add(log, "AXGroup", box=(300, 120, 680, 300))
    p.add(p.add(answer, "AXGroup", box=(300, 120, 680, 24)), "AXStaticText", value="可以，下面按阶段说，先列目标，再列要做的事和负责人", box=(300, 120, 670, 20))
    part = p.add(p.add(answer, "AXGroup", box=(300, 160, 680, 80)), "AXGroup", box=(x, 160, 980 - x, 80))
    for k, w in enumerate(words):
        p.add(part, "AXStaticText", value=w, box=(x, 165 + 30 * k, 14 * len(w), 20))
    p.composer("输入消息")
    assert [m.role for m in p.read().messages] == ["user", "assistant"]
