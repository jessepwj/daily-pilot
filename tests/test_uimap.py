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


# ---- a Windows app read control by control while the page moves: x is right, y may be that of a moment ago


class Moving(Page):
    def put(self, up: int, text: str, x: int, y: int, w: int = 0, h: int = 21, role: str = "Text") -> int:
        return self.add(up, role, text, (x, y, w or 15 * len(text), h))

    def box(self, up: int, x: int = 600, y: int = 100, w: int = 900, h: int = 28) -> int:
        return self.add(up, "Group", box=(x, y, w, h))

    def turn(self, question: str, state: str, y: int = 100) -> int:
        """A question at the right with its time and a button below; the answer's box, with what stands above every answer."""
        if self.count.get(self.win) is None:
            self.log = self.add(self.win, "Document", "Worker", (560, 60, 980, 660))
            self.add(self.win, "Edit", "输入消息", (600, 730, 900, 40), flags=FOCUSABLE)
        mine = self.box(self.log, y=y, h=60)
        self.put(self.box(mine, 1500 - 15 * len(question) - 20, y, 15 * len(question) + 20), question, 1500 - 15 * len(question) - 10, y + 4)
        row = self.add(mine, "ToolBar", box=(1434, y + 32, 66, 28))
        self.put(row, "16:55", 1434, y + 36, 34)
        self.put(row, "复制", 1475, y + 34, 25, 25, "Button")
        answer = self.box(self.log, y=y + 70, h=500)
        self.put(answer, "Worker", 640, y + 72, 81)
        self.put(answer, state, 600, y + 100, 72)
        return answer

    def under(self, answer: int, y: int, *more: tuple[str, int, int]) -> None:
        for k, name in enumerate(("复制", "点赞", "点踩")):
            self.put(answer, name, 600 + 32 * k, y, 25, 25, "Button")
        for text, x, at in more:
            self.put(answer, text, x, at, 40)

    def read(self, **kw: Any) -> uimap.UIMap:
        return uimap.analyse({"ok": True, "os": "windows", "via": "msaa", "window": "Worker", "rows": self.rows}, app="Worker", **kw)


def told(m: uimap.UIMap) -> list[tuple[str, str]]:
    return [(x.role, x.markdown) for x in m.messages]


def test_tips_beside_the_line_that_says_it_is_working_are_no_part_of_the_answer():
    p = Moving()
    a = p.turn("露水是怎么来的", "已处理 34s")
    p.put(p.box(a, y=220), "夜里地面散热快，贴地的空气先凉下来。", 600, 224)
    p.put(a, "生成回复中", 600, 195, 76)  # the page moved before the rest of this line was read
    p.put(p.box(a, 683, 600, 5), "|", 683, 600, 5)
    p.put(a, "已消耗", 695, 602, 46)
    p.put(a, "1.75", 760, 602, 30)
    p.put(a, "长流程任务再切换到更强的模型", 809, 602, 210)
    p.put(a, "不再显示", 1034, 600, 61, 27, "Button")
    m = p.read()
    assert told(m) == [("user", "露水是怎么来的"), ("assistant", "夜里地面散热快，贴地的空气先凉下来。")]
    assert m.messages[-1].steps == ["已处理 34s"] and m.working


def thinking(p: Moving, a: int) -> None:
    box = p.box(a, y=230, h=200)
    p.put(p.box(box, y=230, w=61), "深度思考", 600, 234, 61)
    inside = p.box(p.box(box, y=260, h=160), y=264, h=150)
    p.put(p.box(inside, 616, 90, 880), "The user wants a short text about dew.", 616, 94, 300)
    points = p.add(inside, "List", box=(616, 300, 880, 60))
    item = p.add(points, "ListItem", box=(635, 300, 860, 27))
    p.put(item, "• ", 617, 300, 8)
    p.put(item, "no tools", 635, 303, 80)


def test_what_it_thinks_is_not_what_it_answers():
    p = Moving()
    a = p.turn("露水是怎么来的", "已处理 9s")
    thinking(p, a)
    p.add(p.win, "Button", "停止生成", (1460, 740, 30, 30), flags=FOCUSABLE)
    m = p.read()
    assert told(m) == [("user", "露水是怎么来的"), ("assistant", "")]
    assert m.messages[-1].steps == ["已处理 9s", "深度思考"] and "short text about dew" in m.messages[-1].thinking and "no tools" in m.messages[-1].thinking
    p.put(p.box(a, y=440), "夜里地面散热快。", 600, 444)
    assert told(p.read())[-1] == ("assistant", "夜里地面散热快。") and "dew" in p.read().messages[-1].thinking


def test_over_and_nothing_but_thoughts_they_are_shown():
    p = Moving()
    thinking(p, p.turn("露水是怎么来的", "已完成 9s"))
    m = p.read()
    assert "short text about dew" in m.messages[-1].markdown and not m.messages[-1].thinking


def test_an_answer_of_nothing_but_code_is_no_thought():
    p = Page()
    log = p.add(p.win, "AXGroup", box=(280, 60, 860, 600), cls="log")
    p.add(p.add(log, "AXGroup", box=(840, 80, 300, 30)), "AXStaticText", value="给我一段代码，不要解释", box=(845, 80, 290, 20))
    a = p.add(log, "AXGroup", box=(300, 120, 840, 200))
    p.add(p.add(a, "AXGroup", box=(300, 120, 120, 24)), "AXStaticText", value="已深度思考（用时 3 秒）", box=(300, 120, 160, 20))
    code = p.add(a, "AXGroup", box=(300, 150, 840, 80), cls="code-block language-python")
    p.add(code, "AXStaticText", value="for i in range(3):\n    print(i)", box=(320, 160, 300, 60))
    p.composer("输入消息")
    m = p.read()
    assert m.messages[-1].markdown == "```python\nfor i in range(3):\n    print(i)\n```" and not m.messages[-1].thinking


def test_time_and_cost_beside_the_buttons_of_an_answer_that_is_moving():
    p = Moving()
    a = p.turn("用一个词回答", "已完成 9s")
    p.put(p.box(a, y=220), "绿色", 600, 224)
    p.under(a, 260, ("共消耗", 700, 305), ("0.78", 752, 305), ("某个模型", 803, 305), ("16:11", 860, 305))
    p.turn("再来一个", "已完成 3s", y=400)
    assert told(p.read())[:3] == [("user", "用一个词回答"), ("assistant", "绿色"), ("user", "再来一个")]


def test_a_question_as_wide_as_the_page_is_mine_by_the_row_under_it():
    """Typed at the computer, so nobody here knows the words; and its bubble is as wide as an answer."""
    p = Moving()
    a = p.turn("在吗", "已完成 2s")
    p.put(p.box(a, y=220), "在的，请说。", 600, 224)
    p.under(a, 260)
    long = "写一篇文章讲讲云的十个属，要有小标题、一个编号清单和一张三列的表格，最后给一段画云的代码"
    b = p.turn(long, "已完成 40s", y=320)
    p.put(p.box(b, y=440), "云的十个属", 600, 444)
    p.under(b, 480)
    m = p.read()
    assert told(m) == [("user", "在吗"), ("assistant", "在的，请说。"), ("user", long), ("assistant", "云的十个属")]


@pytest.mark.parametrize("late, seen", [
    ([("它", 960), ("呈", 975), ("丝", 990)], "由冰晶组成，成行成排，像细鳞般铺开。它呈丝"),
    ([("成", 885), ("排", 900), ("。", 915)], "由冰晶组成，成行成排，像细鳞般铺开。"),  # they are in the text before them already
    ([("它", 960), ("区", 1300), ("分", 1315)], "由冰晶组成，成行成排，像细鳞般铺开。它"),  # what stood between was gone when it was read
])
def test_letters_that_fade_in_while_they_are_read(late, seen):
    p = Moving()
    a = p.turn("卷积云什么样", "已处理 5s")
    line = p.box(a, y=300)
    p.put(p.add(line, "Edit", box=(600, 304, 90, 21)), "卷积云", 600, 304, 90)
    p.put(line, "由冰晶组成，成行成排，像细鳞般铺开。", 690, 304, 270)
    for t, x in late:
        p.put(line, t, x, 304, 16)
    p.put(a, "生成回复中", 600, 600, 76)
    assert told(p.read())[-1] == ("assistant", "卷积云" + seen)


@pytest.mark.parametrize(("words", "w", "h", "x", "whole"), [
    ("雨后、清晨或傍晚，太阳高度低，", 496, 21, 1096, False),  # room for 32 characters, and it says 15
    ("雨后、清晨或傍晚，太阳高度低，", 231, 21, 831, True),
    ("雨后的天空" * 12, 960, 73, 900, False),  # room for two lines and a third
    ("雨后的天空" * 28, 960, 73, 900, True),
    ("Rain and sun, low above the horizon, ", 290, 21, 890, True),
])
def test_words_that_were_read_before_their_box_grew(words, w, h, x, whole):
    """Letters are put together with the sentence before them. Its words were read before that and its box afterwards: what
    is missing in between must not look like the end of it."""
    p = Moving()
    a = p.turn("彩虹什么时候有", "已处理 5s")
    line = p.box(a, y=300)
    p.put(line, words, 600, 304, w, h)
    for n, t in enumerate("到贴近地"):
        p.put(line, t, x + 15 * n, 304 + h - 21, 16)
    p.put(a, "生成回复中", 600, 600, 76)
    assert told(p.read())[-1] == ("assistant", (words + "到贴近地" if whole else words).strip())


def test_a_sentence_read_while_it_moves_stays_one():
    p = Moving()
    a = p.turn("云有哪些", "已处理 5s")
    line = p.box(a, y=300)
    p.put(line, "以水滴云为主。层", 600, 330, 120)
    p.put(line, "积", 720, 304, 16)
    p.put(line, "云", 735, 304, 16)
    p.put(a, "生成回复中", 600, 600, 76)
    assert told(p.read())[-1] == ("assistant", "以水滴云为主。层积云")


@pytest.mark.parametrize("words", ["请用中文回答", "先别回复", "Tell me what he said"])
def test_my_words_may_end_like_the_name_of_a_speaker(words):
    p = Moving()
    p.put(p.box(p.turn(words, "已完成 2s"), y=220), "好的，照做。", 600, 224)
    assert told(p.read()) == [("user", words), ("assistant", "好的，照做。")]


# ---- buttons at the right that belong to an answer all the same

def _answer(p: Page, log: int, y: int) -> int:
    """My message, and the box of the answer below it."""
    p.add(p.add(log, "AXGroup", box=(840, y, 300, 30)), "AXStaticText", value="写个循环", box=(1070, y + 5, 60, 20))
    return p.add(log, "AXGroup", box=(300, y + 50, 840, 300))


def _line(p: Page, up: int, text: str, y: int) -> None:
    p.add(p.add(up, "AXGroup", box=(300, y, 840, 24)), "AXStaticText", value=text, box=(300, y, 15 * len(text), 20))


def _buttons(p: Page, up: int, x: int, y: int, *names: str) -> None:
    row = p.add(up, "AXGroup", box=(x, y, 40 * len(names), 24))
    for n, name in enumerate(names):
        p.add(row, "AXButton", name, (x + 40 * n, y, 24, 24), flags=FOCUSABLE)


@pytest.mark.parametrize("label", ["python", ""])
@pytest.mark.parametrize("between", ["", "再来一段长一点的："])
def test_the_copy_button_of_a_piece_of_code_does_not_make_the_words_above_it_mine(label, between):
    p = Page()
    a = _answer(p, p.add(p.win, "AXGroup", box=(280, 60, 870, 640), cls="log"), 80)
    _line(p, a, "可以，代码如下：", 130)
    for n, y in enumerate((160, 290)):
        if n and between:
            _line(p, a, between, 260)
        block = p.add(a, "AXGroup", box=(300, y, 840, 90))
        head = p.add(block, "AXGroup", box=(300, y, 840, 30))
        if label:
            p.add(head, "AXStaticText", value=label, box=(312, y + 5, 50, 20))
        _buttons(p, head, 1060, y, "复制", "下载")
        p.add(p.add(block, "AXGroup", box=(300, y + 30, 840, 60)), "AXStaticText", value=f"print({n})", box=(312, y + 40, 100, 20))
    _buttons(p, a, 300, 400, "复制", "重新生成")
    p.composer("输入消息")
    m = p.read()
    assert [x.role for x in m.messages] == ["user", "assistant"] and m.messages[1].markdown.startswith("可以，代码如下：")


def test_nor_does_the_one_of_a_table():
    p = Page()
    a = _answer(p, p.add(p.win, "AXGroup", box=(280, 60, 870, 640), cls="log"), 80)
    _line(p, a, "三家的价格对比如下。", 130)
    _buttons(p, a, 1100, 160, "复制")
    t = p.add(a, "AXTable", box=(300, 190, 840, 60))
    for r in range(2):
        row = p.add(t, "AXRow", box=(300, 190 + 30 * r, 840, 30))
        for c in range(2):
            p.add(p.add(row, "AXCell", box=(300 + 400 * c, 190 + 30 * r, 400, 30)), "AXStaticText", value=f"格{r}{c}", box=(310 + 400 * c, 195 + 30 * r, 40, 20))
    _buttons(p, a, 300, 330, "复制", "重新生成")
    p.composer("输入消息")
    assert [x.role for x in p.read().messages] == ["user", "assistant"]


@pytest.mark.parametrize("out", [0, 8, 12])
def test_an_answer_that_begins_right_of_the_frame_of_the_button_above_it_is_no_thought(out):
    """"Thought for 3 s" is a button with some room around its words, moved to the left so that they stand above the answer."""
    p = Page()
    log = p.add(p.win, "AXGroup", box=(280, 60, 870, 640), cls="log")
    for y in (80, 300):
        a = _answer(p, log, y)
        b = p.add(a, "AXButton", "", (300 - out, y + 50, 120, 24), flags=FOCUSABLE)
        p.add(b, "AXStaticText", value="已思考 3 秒", box=(300, y + 52, 90, 20))
        _line(p, a, "回答在这里。", y + 80)
        _buttons(p, a, 300, y + 130, "复制", "重新生成")
    p.composer("输入消息")
    m = p.read()
    assert [x.markdown for x in m.messages if x.role == "assistant"] == ["回答在这里。"] * 2 and not any(x.thinking for x in m.messages)


def answered(first: str, *rest: tuple[str, bool], w: int = 0, lines: int = 1, at: int = 0) -> str:
    """One paragraph: a text, then pieces of code (True) and of text on its last line."""
    p = Moving()
    a = p.turn("怎么改", "已处理 5s")
    h = 21 + 26 * (lines - 1)
    line = p.box(a, y=300, h=h + 8)
    p.put(line, first, 600, 304, w, h)
    x, y = 600 + (at or 15 * len(first)), 304 + h - 21
    for t, code in rest:
        wide = (9 if code else 15) * len(t)
        p.put(p.add(line, "Group", box=(x, y, wide, 21)) if code else line, t, x, y, wide)
        x += wide
    p.under(a, 500)
    return told(p.read())[-1][1]


@pytest.mark.parametrize(("first", "rest", "more"), [
    ("把 ", [("config.py", True), (" 改成 ", False), ("settings.py", True), ("。", False)], {}),
    ("最后用到的是 ", [("config.toml", True), (" 而非 ", False), ("settings.json", True), ("。", False)], {}),
    ("这一段比较长，在窗口里折成了两行，后面跟着命令，中间只有很短的字，写完以后不会再变，读到的就是最后的样子，请照着下面这一条做：先运行",
     [("pnpm install --frozen-lockfile", True), ("再", False), ("pnpm test", True), ("。", False)], {"w": 960, "lines": 2, "at": 63}),
])
def test_short_words_between_code_are_not_taken_for_missing_ones(first, rest, more):
    assert answered(first, *rest, **more).replace(" ", "") == (first + "".join(t for t, _ in rest)).replace(" ", "")
