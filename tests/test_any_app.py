"""Remote control of an app nobody wrote an adapter for: right conversation, nothing lost, nothing sent twice."""

from __future__ import annotations

import threading
import time

import pytest

from daily_pilot.hub import apps, uimap
from daily_pilot.hub.adapters import any_app
from daily_pilot.hub.adapters.any_app import AnyAppAdapter, _same_chat, merge_history
from daily_pilot.hub.uimap import Message
from fake_app import IMAGE, FakeApp


def use(monkeypatch, tmp_path, app: FakeApp) -> AnyAppAdapter:
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(any_app, "home_dir", lambda: tmp_path / "home")
    monkeypatch.setattr(apps, "home_dir", lambda: tmp_path / "home")
    monkeypatch.setattr(any_app, "ui_bridge", app)
    monkeypatch.setattr(any_app, "time", app)
    return AnyAppAdapter(apps.App("chatter", app.name, app.bundle))


@pytest.fixture
def start(monkeypatch, tmp_path):
    def go(**how) -> tuple[FakeApp, AnyAppAdapter]:
        app = FakeApp(**how)
        return app, use(monkeypatch, tmp_path, app)

    return go


def ids(ad: AnyAppAdapter) -> dict[str, str]:
    return {r["title"]: r["id"] for r in ad.list_sessions()}


def said(ad: AnyAppAdapter, sid: str) -> list[tuple[str, str]]:
    return [(m["role"], m["markdown"]) for m in ad.read_session(sid)["messages"]]


# ---- looking

def test_lists_reads_and_names_nothing_wrong(start):
    app, ad = start()
    rows = ad.list_sessions()
    assert [(r["title"], r["is_active"]) for r in rows] == [("写一个排序函数", True), ("周报怎么写", False), ("旅行计划", False)]
    got = ad.read_session(rows[0]["id"])
    assert got["ok"] and got["status"] == "idle" and not got["problems"]
    assert [(m["role"], m["markdown"]) for m in got["messages"]] == app.chats[0]["said"]
    assert app.did == []


def test_a_window_that_slept_for_hours_gets_some_seconds(start):
    app, ad = start(minimized=True, blank=9)
    assert ad.create_session("帮我想个名字")["ok"]  # not "the button cannot be recognized"
    assert app.sent == [("新对话", "帮我想个名字", 0)]
    assert app.lived[0] is True  # it only fills while it is shown


def test_a_window_that_shows_its_frame_first_is_not_called_unknown(start):
    app, ad = start(bare=6)
    got = ad.read_session()
    assert got["ok"] and not got["problems"] and got["messages"]
    app.bare = 6
    assert ad.create_session("帮我想个名字")["ok"]
    assert app.sent == [("新对话", "帮我想个名字", 0)]


def test_a_window_without_a_chat_is_waited_for_once(start):
    app, ad = start(bare=999)
    then = app.now
    assert ad.detect()["problems"]
    first, then = app.now - then, app.now
    ad.detect()
    ad.read_session()
    assert 5.0 < first < 12.0 and app.now - then < 1.0


def test_a_window_minimized_again_is_shown_again_before_sending(start):
    app, ad = start(minimized=True)
    sid = ids(ad)["周报怎么写"]
    assert ad.send_message(sid, "再短一点")["ok"] and not app.minimized
    app.minimized = True  # by the user, or by whoever else looks after it
    app.running = False
    assert ad.send_message(sid, "两句话就行")["ok"] and app.lived == [True, True]


def test_a_window_is_not_minimized_while_something_is_being_sent(start):
    app, ad = start(minimized=True)
    assert ad.send_message(ids(ad)["周报怎么写"], "再短一点")["ok"]
    app.now += 500
    d = ad.driver
    with d.lock:  # another thread is at it
        t = threading.Thread(target=d.rest)
        t.start()
        t.join()
    assert not app.minimized
    d.rest()
    assert app.minimized


def test_a_window_that_stays_empty_is_called_empty(start):
    app, ad = start(minimized=True, blank=999)
    t0 = app.now
    got = ad.create_session("在吗")
    assert (got["ok"], got["code"]) == (False, "still_blank") and "空白" in got["error"]
    assert app.now - t0 < 12 and app.did == []


def test_background_checks_never_switch_what_the_computer_shows(start):
    app, ad = start()
    assert ad.read_shown(ids(ad)["旅行计划"])["code"] == "not_displayed"
    assert app.did == [] and app.open is app.chats[0]


# ---- the right conversation

@pytest.mark.parametrize("marks", [True, False])
def test_sends_into_the_conversation_that_was_asked_for(start, marks):
    app, ad = start(marks=marks)
    sid = ids(ad)["旅行计划"]
    res = ad.send_message(sid, "再加一天", client_id="c1")
    assert res["ok"], res
    assert app.sent == [("旅行计划", "再加一天", 0)]
    assert ad.was_delivered(sid, "再加一天", "c1", 0)
    assert ad.is_busy(sid)
    did = len(app.did)
    assert ad.stop_session(sid)["ok"]
    assert not app.running
    assert app.did[did:] == [("press", "stop")]  # it knew where it was, nothing in the list was pressed again


def test_two_conversations_with_the_same_answer_are_told_apart(start):
    app, ad = start(marks=False)
    for c in app.chats:
        c["said"][-1] = ("assistant", "收到，这是一条自动回复")
    res = ad.send_message(ids(ad)["周报怎么写"], "短一点")
    assert res["ok"], res
    assert app.sent == [("周报怎么写", "短一点", 0)]


def test_nothing_is_sent_when_the_list_does_not_react(start):
    app, ad = start(marks=False, deaf={"chat": 99})
    res = ad.send_message(ids(ad)["旅行计划"], "不该发出")
    assert res["code"] == "not_displayed"
    assert app.sent == [] and app.box == ""


def test_an_answer_that_goes_on_is_no_proof_of_having_switched(start):
    app, ad = start(marks=False, deaf={"chat": 99})
    app.open["said"].append(("user", "解释一下"))
    app.running = True
    for k in range(60):
        app.after(0.3 * k, lambda k=k: app.answer(f"第{k}句。", more=True))
    res = ad.send_message(ids(ad)["旅行计划"], "不该发出")
    assert res["code"] == "not_displayed" and app.sent == []


def test_a_conversation_named_after_its_first_answer_stays_the_same_one(start):
    app, ad = start()
    res = ad.create_session("帮我写一份年终总结的提纲")
    assert res["ok"], res
    sid = res["session_id"]
    assert ("user", "帮我写一份年终总结的提纲") in said(ad, sid)
    app.names_after_answer = "年终总结提纲"
    app.answer("第一部分写成绩")
    app.sleep(5)
    assert said(ad, sid) == [("user", "帮我写一份年终总结的提纲"), ("assistant", "第一部分写成绩")]
    assert ad.read_session(sid)["session"]["title"] == "年终总结提纲"
    assert app.open["title"] == "年终总结提纲" and len(app.chats) == 4
    assert ad.send_message(sid, "再细一点")["ok"]
    assert app.sent[-1][:2] == ("年终总结提纲", "再细一点")


def test_a_new_name_may_be_on_the_page_long_before_it_is_in_the_list(start):
    app, ad = start(marks=False, heads=True, list_lags=15.0)
    res = ad.create_session("帮我写一份年终总结的提纲")
    assert res["ok"], res
    sid = res["session_id"]
    app.names_after_answer = "年终总结提纲"
    app.answer("第一部分写成绩")
    app.sleep(3)
    did = len(app.did)
    assert ad.send_message(sid, "再细一点")["ok"]
    assert app.sent[-1][1] == "再细一点" and ("press", "chat") not in app.did[did:]
    app.answer("好，分三级")
    app.sleep(20)
    assert ad.read_session(sid)["session"]["title"] == "年终总结提纲"
    assert ad.stop_session(sid)["code"] == "not_generating"
    assert ad.send_message(ids(ad)["旅行计划"], "再加一天")["ok"]
    assert ad.send_message(sid, "最后再短一点")["ok"]
    assert [x[1] for x in app.sent] == ["帮我写一份年终总结的提纲", "再细一点", "再加一天", "最后再短一点"]
    assert app.sent[-1][0] == "年终总结提纲"


def test_the_page_may_call_a_conversation_something_else_than_the_list(start):
    app, ad = start(marks=False, heads=True)
    app.chats[1]["head"] = "怎样写一份周报"
    sid = ids(ad)["周报怎么写"]
    then = app.now
    assert ad.send_message(sid, "再短一点")["ok"] and app.sent == [("周报怎么写", "再短一点", 0)]
    assert app.now - then < 5.0 and [d for d in app.did if d[1] == "chat"] == [("press", "chat")]
    assert ad.read_session(sid)["session"]["id"] == sid


def test_a_page_with_the_name_of_another_conversation_is_not_the_right_one(start):
    app, ad = start(marks=False, heads=True)
    sid = ids(ad)["周报怎么写"]
    app.chats[1]["head"] = "旅行计划"  # whatever was opened, it is not what was asked for
    got = ad.send_message(sid, "再短一点")
    assert got["code"] == "not_displayed" and not app.sent


def test_a_name_that_changed_while_nobody_looked_is_found_by_its_messages(start, monkeypatch, tmp_path):
    app, ad = start()
    app.chats[0]["said"][0] = ("user", "写一个快速排序，要能处理重复的数字")
    sid = ids(ad)["写一个排序函数"]
    said(ad, sid)
    ad.history.save(force=True)
    app.chats[0]["title"] = "快速排序"
    again = use(monkeypatch, tmp_path, app)  # the Hub was started anew
    assert again.read_session(sid)["session"]["title"] == "快速排序"
    assert again.send_message(sid, "换成归并")["ok"] and app.sent == [("快速排序", "换成归并", 0)]
    app.chats[1]["title"] = "别的事"
    assert again.read_session("周报怎么写")["code"] == "not_listed"


@pytest.mark.parametrize("marks", [True, False])
def test_every_new_conversation_is_called_the_same_at_first(start, marks):
    app, ad = start(marks=marks, heads=not marks)
    app.chats.insert(0, {"title": "新对话", "said": [("user", "上周没说完的一件事情，先放着"), ("assistant", "好的")]})
    old = ids(ad)["新对话"]
    assert ("user", "上周没说完的一件事情，先放着") in said(ad, old)
    new = ad.create_session("帮我写一份年终总结的提纲")
    assert new["ok"], new
    assert said(ad, new["session_id"])[0] == ("user", "帮我写一份年终总结的提纲")
    app.names_after_answer = "年终总结提纲"
    app.answer("第一部分写成绩")
    app.sleep(5)
    rows = ids(ad)
    assert rows["新对话"] != new["session_id"]  # what the phone calls the new one no longer means the old one
    assert said(ad, new["session_id"])[-1] == ("assistant", "第一部分写成绩")
    assert ad.send_message(new["session_id"], "再细一点")["ok"]
    assert app.sent[-1][:2] == ("年终总结提纲", "再细一点")
    app.sleep(5)
    assert said(ad, rows["新对话"])[0] == ("user", "上周没说完的一件事情，先放着")
    assert ad.send_message(rows["新对话"], "接着说")["ok"]
    assert app.sent[-1][:2] == ("新对话", "接着说")


def test_whatever_is_open_must_still_be_what_the_phone_shows(start):
    app, ad = start(marks=False)
    assert ad.read_session("active")["ok"]
    app.open = app.chats[2]  # somebody opened another one at the computer
    assert ad.send_message("active", "发错就糟了")["code"] == "wrong_conversation" and app.sent == []
    app.sleep(5)
    ad.read_session("active")
    assert ad.send_message("active", "现在对了")["ok"] and app.sent == [("旅行计划", "现在对了", 0)]


# ---- a long conversation in an app that is slow to answer

def long_one(start, **how):
    app, ad = start(**how)
    app.open["said"] = [(role, f"第{k}条，说了些什么") for k in range(80) for role in ("user", "assistant")]
    app.slow = 0.004  # an old Electron app on Windows: about 2 s for this window
    return app, ad


def test_a_long_conversation_is_not_read_again_for_a_look_at_the_buttons(start):
    app, ad = long_one(start)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "再说一点")["ok"]
    app.answer("好", more=True)
    app.sleep(5)
    assert ad.read_session(sid)["status"] == "running"
    began, read = app.now, app.rows_read
    assert ad.stop_session(sid)["ok"] and not app.running
    assert app.now - began < 9.0 and app.rows_read - read < 2.6 * 520


def test_a_page_that_was_rearranged_is_read_in_full_again(start):
    app, ad = long_one(start)
    ids(ad)
    d = ad.driver
    log = d._log
    assert log[0] and d.look(messages=False).transcript is None
    d._log = (log[0].rsplit(".", 1)[0] + ".1", *log[1:])  # now the text box is there
    m = d.look(messages=False)
    assert m.composer is not None and d._log[0] == ""


def test_a_slow_app_gets_time_to_breathe(start):
    app, ad = long_one(start)
    sid = ids(ad)["写一个排序函数"]
    app.running = True
    ad.read_session(sid)
    began, reads = app.now, app.reads
    while app.now - began < 30.0:
        ad.read_session(sid)
        app.sleep(0.7)
    assert app.reads - reads <= 30.0 / (2.0 * ad.driver._took) + 1


def test_conversations_with_one_name_are_not_mixed_up(start):
    app, ad = start()
    app.chats[1]["title"] = app.chats[2]["title"] = "新对话"
    rows = ad.list_sessions()
    second = rows[2]["id"]
    assert rows[1]["id"] != second
    assert ("user", "去杭州两天") in said(ad, second)
    app.chats.insert(1, {"title": "新对话", "said": [("user", "完全不相干的一件别的事情"), ("assistant", "嗯")]})  # now everything stands one lower
    app.open = app.chats[0]
    assert ad.send_message(second, "再加一天", title="新对话")["ok"]  # found again by what was said there
    assert app.sent == [("新对话", "再加一天", 0)] and app.chats[3]["said"][-1] == ("user", "再加一天")
    app.sleep(5)
    app.running = False
    del app.chats[3]
    app.open = app.chats[0]
    res = ad.send_message(second, "发错就糟了", title="新对话")
    assert res["code"] == "wrong_conversation" and len(app.sent) == 1


@pytest.mark.parametrize(
    ("old", "new", "same"),
    [
        ("u:你好 a:好的", "u:你好 a:好的，马上", True),
        ("u:你好 a:思考中", "u:你好 a:这里有三点", None),  # so little said: could be either
        ("u:请帮我把这份周报改得更清楚 a:思考中", "u:请帮我把这份周报改得更清楚 a:这里有三点", True),
        ("u:甲甲甲 a:好的 u:乙乙乙 a:好的", "u:丙丙丙 a:好的 u:丁丁丁 a:好的", False),
        ("u:甲甲甲 a:一 u:乙乙乙 a:二", "u:乙乙乙 a:二 u:再来 a:三", True),
        ("", "u:你好", False),
        ("u:你好", "", None),
        ("u:你好 a:你好呀", "a:你好呀，有什么", None),
    ],
)
def test_same_conversation_or_not(old, new, same):
    def chat(s):
        return [({"u": "user", "a": "assistant"}[p[0]], p[2:]) for p in s.split()]

    assert _same_chat(chat(old), chat(new)) is same


# ---- what somebody else left in the text box

def test_a_draft_steps_aside_and_comes_back(start):
    app, ad = start()
    app.box = "写了一半"
    res = ad.send_message(ids(ad)["写一个排序函数"], "插一句")
    assert res["ok"] and not res.get("warning")
    assert app.sent == [("写一个排序函数", "插一句", 0)] and app.box == "写了一半"


def test_somebody_writing_right_now_is_left_alone(start):
    app, ad = start(front="com.example.chatter")
    app.front, app.idle, app.box = app.bundle, 5.0, "正在打的字"
    assert ad.send_message(ids(ad)["写一个排序函数"], "不该发出")["code"] == "draft_protected"
    assert app.box == "正在打的字" and app.sent == []


def test_a_file_in_the_box_is_not_sent_along(start):
    app, ad = start()
    app.files = ["a.png"]
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "不该发出")["code"] == "draft_files"
    assert app.files == ["a.png"] and app.sent == []


def test_the_hint_of_an_empty_box_is_no_draft(start):
    app, ad = start(hint_as_value=True)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "第一条")["ok"]
    assert app.sent == [("写一个排序函数", "第一条", 0)] and app.box == ""
    app.answer()
    app.front, app.idle = app.bundle, 5.0  # with a draft this would be held back
    assert ad.send_message(sid, "第二条")["ok"]


# ---- buttons that say little

def test_nameless_buttons_are_found_and_the_stop_button_is_learned(start):
    app, ad = start(names=False)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "你好")["ok"]
    assert app.sent == [("写一个排序函数", "你好", 0)]
    assert ad.driver.learned.get("stop")["empty"]
    assert ad.is_busy(sid)
    assert ad.stop_session(sid)["ok"] and not app.running
    app.sleep(6)
    assert not ad.is_busy(sid)


def test_a_box_that_could_be_anything_is_not_typed_into(start):
    app, ad = start(names=False, attach=False, hint="", plain=True)
    assert ad.send_message(ids(ad)["写一个排序函数"], "不该发出")["code"] == "unsure_composer"
    assert app.box == "" and app.sent == []


def test_a_nameless_box_right_under_a_conversation_is_the_one(start):
    app, ad = start(names=False, attach=False, hint="")
    assert ad.driver.look().how["composer"] == "chat"
    assert ad.create_session("帮我想个名字")["ok"]  # also on an empty page, where nothing stands above it
    assert app.sent == [("新对话", "帮我想个名字", 0)]


def test_buttons_that_nobody_called_buttons(start):
    app, ad = start(divs=True, return_sends=False)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "你好")["ok"] and app.sent == [("写一个排序函数", "你好", 0)]
    app.answer("一、二、", more=True)
    assert ad.is_busy(sid) and ad.stop_session(sid)["ok"] and not app.running
    then = app.now
    assert ad.send_message(sid, "再来")["ok"] and app.now - then < 4.0  # what worked is tried first


# ---- a new conversation really is a new one

@pytest.mark.parametrize("greets", ["", "有什么想聊的"])
def test_a_conversation_that_is_not_recognized_is_no_empty_page(start, greets):
    app, ad = start(plain=True, marks=False, greets=greets)
    assert ad.create_session("帮我想个名字")["ok"]
    assert app.sent == [("新对话", "帮我想个名字", 0)] and len(app.chats[1]["said"]) == 2


def test_nothing_is_sent_when_the_new_button_does_nothing(start):
    app, ad = start(plain=True, marks=False, deaf={"new": 99})
    res = ad.create_session("不该发出")
    assert (res["ok"], res["code"]) == (False, "new_unsure") and app.sent == [] and app.box == ""


def test_an_answer_that_grows_is_no_new_page(start):
    app, ad = start(plain=True, marks=False, deaf={"new": 99})
    app.open["said"], app.running = [("user", "数数"), ("assistant", "一")], True
    for k in range(80):
        app.after(0.3 * k, lambda k=k: app.answer("、又一个", more=True) if app.open is app.chats[0] else None)
    assert not ad.create_session("不该发出")["ok"] and app.sent == []


@pytest.mark.parametrize("greets", ["", "有什么想聊的"])
def test_an_app_never_seen_before_that_stands_on_its_empty_page(start, greets):
    app, ad = start(plain=True, marks=False, greets=greets)
    app.open = None
    assert ad.create_session("帮我想个名字")["ok"] and app.sent == [("新对话", "帮我想个名字", 0)]
    app.answer()
    app.open, did = None, len(app.did)
    assert ad.create_session("再想一个")["ok"] and app.sent[-1] == ("新对话", "再想一个", 0)
    assert ("press", "chat") not in app.did[did:]  # by now the button is known to work


def test_an_empty_page_is_used_as_it_is_in_an_app_that_is_known(start):
    app, ad = start()
    ids(ad)
    app.open = None
    assert ad.create_session("帮我想个名字")["ok"] and ("press", "new") not in app.did


# ---- an app that tells little

def test_what_stands_above_a_thought_was_the_question(start):
    app, ad = start(plain=True, thinks=True, marks=False)
    app.chats[0]["said"] += [("user", "换成归并"), ("assistant", "好的，改成归并")]
    got = ad.read_session()
    assert [(m["role"], m["markdown"]) for m in got["messages"]] == app.chats[0]["said"] and not got["problems"]
    assert ad.send_message("active", "再短一点")["ok"]
    app.answer("更短的写法")
    assert [(m["role"], m["markdown"]) for m in ad.read_session()["messages"]] == app.chats[0]["said"]


def test_what_cannot_be_told_apart_is_shown_all_the_same(start, monkeypatch, tmp_path):
    app, ad = start(plain=True, marks=False)
    got = ad.read_session()["messages"]
    assert [m["role"] for m in got] == ["assistant"] and "写一个快速排序" in got[0]["markdown"] and "代码如下" in got[0]["markdown"]
    assert ad.send_message("active", "写得再短一点好吗")["ok"]
    app.answer("更短的写法")
    ad.read_session()
    ad.history.save(force=True)
    again = use(monkeypatch, tmp_path, app)  # started anew, it still knows what I said
    assert ("user", "写得再短一点好吗") in [(m["role"], m["markdown"]) for m in again.read_session()["messages"]]


def test_the_mark_of_the_open_conversation_is_learned_by_switching(start):
    app, ad = start(marks=False, lit="glow")
    rows = ids(ad)
    assert ad.driver.look().current() is None
    assert ad.read_session(rows["旅行计划"])["ok"] and ad.driver.learned.get("on") == "glow"
    app.open = app.chats[1]  # by somebody at the computer
    app.sleep(5)
    assert [r["title"] for r in ad.list_sessions() if r["is_active"]] == ["周报怎么写"]


def test_an_answer_alone_on_the_page_is_no_reason_to_warn(start):
    app, ad = start()
    ids(ad)
    app.open["said"] = [("assistant", f"第{k}段") for k in range(5)]  # what I said is out of sight
    app.sleep(5)
    then = app.now
    assert not ad.read_session()["problems"] and app.now - then < 1.0


def test_a_send_button_that_ignores_a_press_is_followed_by_return_and_remembered(start):
    app, ad = start(presses_send=False)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "一")["how"] == "return"
    app.answer()
    did = len(app.did)
    assert ad.send_message(sid, "二")["how"] == "return"
    assert ("press", "send") not in app.did[did:]
    assert [t for _, t, _ in app.sent] == ["一", "二"]


def test_nothing_works_so_nothing_is_left_behind(start):
    app, ad = start(presses_send=False, return_sends=False, deaf={"send": 99})
    res = ad.send_message(ids(ad)["写一个排序函数"], "不该发出")
    assert res["code"] == "submit_failed" and app.box == "" and app.sent == []
    assert any(p["part"] == "send" for p in ad.detect()["problems"])


def test_a_press_that_got_lost_is_repeated(start):
    app, ad = start(deaf={"stop": 1})
    sid = ids(ad)["写一个排序函数"]
    ad.send_message(sid, "你好")
    assert ad.stop_session(sid)["ok"] and not app.running
    assert [d for d in app.did if d[1] == "stop"] == [("press", "stop")] * 2
    assert ad.stop_session(sid)["code"] == "not_generating"


@pytest.mark.parametrize("wipes_late", [False, True])
def test_stopping_with_a_draft_in_the_box(start, wipes_late):
    app, ad = start(hides_stop=True, wipes_late=wipes_late)
    app.box = "写了一半"
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, "从一数到一百")["ok"] and app.box == "写了一半"
    app.answer("一、二、", more=True)
    assert ad.is_busy(sid)
    assert ad.stop_session(sid)["ok"] and not app.running and app.box == "写了一半"
    app.sleep(8)
    assert not ad.is_busy(sid)
    assert ad.stop_session(sid)["code"] == "not_generating" and app.box == "写了一半"


def test_a_message_that_comes_back_on_stopping_goes_to_the_phone(start):
    app, ad = start(takes_back=True)
    sid = ids(ad)["写一个排序函数"]
    ad.send_message(sid, "先别答")
    res = ad.stop_session(sid)
    assert res["ok"] and res["withdrawn"] == "先别答" and app.box == ""


def test_pictures_go_with_the_text(start):
    app, ad = start()
    assert ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])["ok"]
    assert app.sent == [("写一个排序函数", "看图", 1)]
    assert IMAGE not in [n.label for n in ad.driver.look().attached]


# ---- closed, and what was read before

def test_a_closed_app_still_shows_what_was_read(start):
    app, ad = start()
    sid = ids(ad)["写一个排序函数"]
    before = said(ad, sid)
    app.running_app = False
    app.sleep(5)
    got = ad.read_session(sid)
    assert got["ok"] and "没有打开" in got["note"]
    assert [(m["role"], m["markdown"]) for m in got["messages"]] == before
    assert ad.send_message(sid, "x")["code"] == "app_not_running"


def test_history_keeps_its_numbers_when_the_window_drops_the_beginning():
    old = [Message("user" if i % 2 == 0 else "assistant", f"第{i}条说的话") for i in range(8)]
    new = [*old[5:], Message("user", "新的一条")]
    assert merge_history(old, new) == [*old, new[-1]]
    grown = [*old[:-1], Message("assistant", old[-1].markdown + "，还有")]
    assert len(merge_history(old, grown)) == 8
    other = [Message("user", "完全不同"), Message("assistant", "的对话")]
    assert merge_history(old, other) == other


def test_a_correction_for_one_app_is_used_at_once(start, tmp_path):
    app, ad = start(names=False, attach=False, hint="")
    assert ad.driver.look().send is None
    apps.save_profile("chatter", {"pick": {"send": {"kind": "button", "under": "bottom"}, "composer": {"kind": "input", "under": "bottom"}}})
    m = ad.driver.look()
    assert m.how["send"] == m.how["composer"] == "profile" and m.send.x == 1100
    assert ad.send_message(ids(ad)["写一个排序函数"], "现在可以")["ok"]
    apps.save_profile("chatter", {"pick": {"send": None}})
    assert "send" not in apps.load_profile("chatter")["pick"]


def test_words_with_a_shortcut_are_still_the_word():
    w = uimap.Words()
    assert w("new", "新建对话 (⌘N)") == 2 and w("stop", "停止生成 (Esc)") >= 1 and w("send", "发送报价单给客户张三，请他确认") == 0


# ---- what the phone was shown is what is acted on

def test_a_message_that_did_not_go_is_not_called_sent_because_it_was_said_before(start):
    app, ad = start(presses_send=False, return_sends=False, deaf={"send": 99})
    app.chats[1]["said"] = [("user", "继续"), ("assistant", "好的")]
    sid = ids(ad)["周报怎么写"]  # another conversation is on screen, in which it was never said
    assert not ad.send_message(sid, "继续", client_id="m1")["ok"]
    assert app.sent == [] and not ad.was_delivered(sid, "继续", "m1", 0)


def test_a_draft_survives_a_message_that_was_held(start):
    app, ad = start()
    sid = ids(ad)["写一个排序函数"]
    app.box = "写了一半的重要草稿"
    act, busy = app.act, {"on": True}
    app.act = lambda bundle, op, ref, **kw: {"ok": False, "code": "user_active"} if op == "images" and busy["on"] else act(bundle, op, ref, **kw)
    assert ad.send_message(sid, "看图", attachments=["/x/a.png"])["code"] == "user_active"
    busy["on"] = False
    assert ad.send_message(sid, "看图", attachments=["/x/a.png"])["ok"]  # the queue tries again
    assert app.sent == [("写一个排序函数", "看图", 1)] and app.box == "写了一半的重要草稿"


def test_a_picture_goes_out_without_the_draft_beside_it(start):
    app, ad = start()
    app.box = "写了一半"
    assert ad.send_message(ids(ad)["写一个排序函数"], "", attachments=["/x/a.png"])["ok"]
    assert app.sent == [("写一个排序函数", "", 1)] and app.box == "写了一半"


def test_a_picture_that_stays_in_the_box_was_not_sent(start):
    app, ad = start(presses_send=False, return_sends=False, deaf={"send": 99})
    assert ad.send_message(ids(ad)["写一个排序函数"], "", attachments=["/x/a.png"])["code"] == "submit_failed"
    assert app.sent == [] and app.files == []


@pytest.mark.parametrize("marks", [True, False])
def test_a_name_that_two_have_is_not_enough(start, marks):
    """The four own apps go by their window on Windows, with a number the window does not know."""
    app, ad = start(marks=marks, heads=True)
    app.chats[0]["title"] = app.chats[2]["title"] = "新对话"
    app.open, app.running = app.chats[0], True
    assert ad.send_message("0193-the-second-one", "发错就糟了", title="新对话")["code"] == "wrong_conversation"
    assert ad.stop_session("0193-the-second-one", "新对话")["code"] == "wrong_conversation"
    assert app.sent == [] and app.running
    app.running = False
    record = [{"role": "user", "markdown": "去杭州两天"}, {"role": "assistant", "markdown": "第一天西湖，第二天灵隐"}]
    assert ad.send_message("0193-the-second-one", "再加一天", title="新对话", record=record)["ok"]  # what was said there tells
    assert app.chats[2]["said"][-1] == ("user", "再加一天")


def test_the_second_of_two_names_is_gone(start):
    app, ad = start()
    app.chats[0]["title"] = app.chats[2]["title"] = "新对话"
    second = ad.list_sessions()[2]["id"]
    assert ("user", "去杭州两天") in said(ad, second)
    app.sleep(5)
    del app.chats[2]
    app.open = app.chats[0]
    assert ad.send_message(second, "发错就糟了", title="新对话")["code"] == "wrong_conversation" and app.sent == []


def test_a_new_page_in_an_app_that_marks_nothing(start):
    app, ad = start(marks=False)
    app.chats[0]["said"] = [("user", "请帮我把这份周报改得更清楚一点"), ("assistant", "好，先看第一段")]
    assert said(ad, "active")
    app.open = None
    app.sleep(10)
    assert ad.send_message("active", "第二段也改一下")["code"] == "wrong_conversation"  # the phone still shows the old one
    assert said(ad, "active") == []
    assert ad.send_message("active", "换个话题")["ok"] and app.sent == [("新对话", "换个话题", 0)]


def test_stop_and_allow_mean_what_the_phone_showed(start):
    app, ad = start(marks=False)
    tree = app.tree

    def asking(*a, **k):
        t = tree(*a, **k)
        rows = t["rows"]
        box = len(rows)
        rows.append([0, 9, "AXGroup", "", "", "", "", "", "", "", "ask", "", "", 300, 450, 600, 60, 0])
        rows.append([box, 0, "AXStaticText", "", "", "", app.wants, "", "", "", "", "", "", 300, 450, 400, 20, 0])
        for j, (name, x) in enumerate((("允许", 300), ("拒绝", 400)), start=1):
            rows.append([box, j, "AXButton", "", name, "", "", "", "", "", "", "", "", x, 480, 60, 24, 64])
            app._at[f"9.{j}"] = ("AXButton", name, ("allow", None))
        return t

    app.tree, app.wants = asking, "看一眼文件夹"
    assert [a["label"] for a in ad.read_session("active")["desktop_actions"]] == ["允许", "拒绝"]
    app.wants = "清空文件夹"
    app.sleep(5)
    assert ad.desktop_action("active", "允许")["code"] == "action_changed"
    ad.read_session("active")
    app.open, app.running = app.chats[2], True  # somebody at the computer goes elsewhere
    app.sleep(5)
    assert ad.desktop_action("active", "允许")["code"] == "wrong_conversation"
    assert ad.stop_session("active")["code"] == "wrong_conversation" and app.running
    assert ("press", "allow") not in app.did
    ad.read_session("active")
    assert ad.desktop_action("active", "允许")["ok"] and ("press", "allow") in app.did


def test_files_somebody_left_in_the_box_are_not_sent_along(start):
    app, ad = start()
    app.files = ["private.png"]
    assert ad.send_message(ids(ad)["写一个排序函数"], "只发这句", force_clear=True)["code"] == "draft_files"
    assert app.files == ["private.png"] and app.sent == []


def test_a_window_somebody_uses_is_not_minimized(start):
    app, ad = start(minimized=True)
    sid = ids(ad)["写一个排序函数"]
    ad.read_session(sid)
    assert not app.minimized
    app.front, app.idle = app.bundle, 0.5
    app.now += 200
    ad.rest()
    assert not app.minimized
    app.minimized, app.front, app.idle = True, "com.apple.finder", 999.0
    app.sleep(5)
    ad.read_session(sid)
    app.now += 200
    ad.rest()
    assert app.minimized  # nobody was there: as it was before


def test_a_queued_message_waits_for_a_turn_out_of_sight(start):
    app, ad = start()
    sid = ids(ad)["写一个排序函数"]
    app.running = True
    app.sleep(1)
    assert ad.is_busy(sid)
    app.open, app.running = app.chats[1], False  # somebody looks at another one
    app.sleep(5)
    assert ad.is_busy(sid)
    act = app.act

    def still(bundle, op, ref, **kw):
        res = act(bundle, op, ref, **kw)
        app.running = app.open is app.chats[0]
        return res

    app.act = still
    assert ad.send_message(sid, "接着说", wait_turn=True)["code"] == "still_running" and app.sent == []
    app.act = act
    app.sleep(400)
    app.running = False
    assert ad.send_message(sid, "接着说", wait_turn=True)["ok"]


def test_several_readers_at_once_see_the_same_history(monkeypatch, tmp_path):
    monkeypatch.setattr(any_app, "home_dir", lambda: tmp_path / "home")
    old = [Message(r, f"第{i}条{r}，说了一些比较长的内容" * 6) for i in range(200) for r in ("user", "assistant")]
    h = any_app.History("x")
    h.merge("k", "t", list(old))
    got: list[int] = []
    threads = [threading.Thread(target=lambda: got.extend(len(h.merge("k", "t", [Message(m.role, m.markdown) for m in old[-20:]])["messages"]) for _ in range(20))) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == [400] * 60


def test_a_page_seen_again_costs_next_to_nothing():
    old = [Message(r, f"第{i}条{r}，" + "说了一些比较长的内容，" * 60) for i in range(250) for r in ("user", "assistant")]
    for shown, more in ((old, 0), (old[-60:], 0), ([*old[-58:], Message("user", "新的一句"), Message("assistant", "新的回答")], 2)):
        began = time.perf_counter()
        got = merge_history(old, [Message(m.role, m.markdown) for m in shown])
        assert time.perf_counter() - began < 0.25 and len(got) == len(old) + more


# ---- what a line in the list or a short answer says

@pytest.mark.parametrize("title", ["Working with pandas", "Running shoes", "Error handling in Go", "出错了怎么办", "思考中国经济", "失败的原因", "Error"])
def test_a_title_is_not_a_state(start, title):
    app, ad = start()
    app.chats[1]["title"] = title
    row = next(r for r in ad.list_sessions() if r["title"] == title)
    assert row["status"] == "idle" and not ad.is_busy(row["id"])


@pytest.mark.parametrize("answer", ["3天", "14:30", "昨天", "2 hours", "12月22日"])
def test_an_answer_may_be_a_time(start, answer):
    app, ad = start(thinks=True)  # with the time of the answer below it
    app.chats[0]["said"] = [("user", "要多久，几点"), ("assistant", answer)]
    assert said(ad, ids(ad)["写一个排序函数"])[-1] == ("assistant", answer)
