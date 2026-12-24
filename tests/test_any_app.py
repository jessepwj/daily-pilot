"""Remote control of an app nobody wrote an adapter for: right conversation, nothing lost, nothing sent twice."""

from __future__ import annotations

import threading
import time

import pytest

from daily_pilot.hub import apps, images, uimap
from daily_pilot.hub.adapters import any_app
from daily_pilot.hub.adapters.any_app import AnyAppAdapter, Seen, _same_chat, merge_history
from daily_pilot.hub.server import HubService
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


def test_a_former_name_is_still_known_after_a_restart(start, monkeypatch, tmp_path):
    app, ad = start()
    sid = ad.create_session("帮我写一份年终总结的提纲")["session_id"]
    app.names_after_answer = "年终总结提纲"
    app.answer("第一部分写成绩")
    app.sleep(5)
    said(ad, sid)
    ad.history.save(force=True)
    app.open = app.chats[2]
    again = use(monkeypatch, tmp_path, app)  # the Hub was started anew
    assert said(again, sid) == [("user", "帮我写一份年终总结的提纲"), ("assistant", "第一部分写成绩")]
    app.open = app.chats[2]
    assert again.send_message(sid, "再细一点")["ok"] and app.sent[-1][:2] == ("年终总结提纲", "再细一点")
    assert len([r for r in again.list_sessions() if r["title"] == "年终总结提纲"]) == 1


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


def test_wide_and_narrow_marks_make_the_same_title(start):
    app, ad = start()
    app.chats[1]["title"] = "只回复：好，别的（先）不用！"  # as it was typed; the app's own file has it with narrow marks
    assert ad.driver.deliver("再来一次", key="c-1", title="只回复:好,别的(先)不用!")["ok"]
    assert app.sent == [("只回复：好，别的（先）不用！", "再来一次", 0)]


def test_a_sign_in_page_is_called_one(start):
    """Not "the button was not recognized, let an AI put it right"."""
    app, ad = start(signed_out=True)
    for got in (ad.create_session("你好"), ad.send_message("周报怎么写", "你好"), ad.send_message(ad.CURRENT, "你好")):
        assert got["code"] == "signed_out" and "登录" in got["error"] and "AI" not in got["error"], got
    assert ad.problems(ad.driver.look())[0]["part"] == "login" and not app.sent and not app.did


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
        ("w u:你好 a:思考中", "u:你好 a:这里有三点", None),  # w: read while it was being written. So little said: could be either
        ("w u:请帮我把这份周报改得更清楚 a:正在看原文", "u:请帮我把这份周报改得更清楚 a:正在看原文，一共三页", True),
        ("w u:请帮我把这份周报改得更清楚 a:正在看原文", "u:请帮我把这份周报改得更清楚 a:这里有三点", None),  # drawn anew, or the one of last week
        ("w u:请帮我把这份周报改得更清楚 a:好的，先说说原来那份的问题 u:继续 a:正在看", "u:请帮我把这份周报改得更清楚 a:好的，先说说原来那份的问题 u:继续 a:这里有三点", True),
        ("w a:请帮我把这份周报改得更清楚 a:正在看", "a:请帮我把这份周报改得更清楚 a:这里有三点", None),  # nothing tells who said what
        ("u:检查一下所有网站的状态 a:昨天全部正常", "u:检查一下所有网站的状态 a:今天官网打不开", False),  # every day the same task
        ("u:检查一下所有网站的状态 a:全部正常", "u:检查一下所有网站的状态 a:全部正常 u:好 a:嗯", True),
        ("u:检查一下所有网站的状态 a:先看看 a:全部正常", "u:检查一下所有网站的状态 a:全部正常", True),  # its steps were folded away
        ("w u:检查一下所有网站的状态 a:昨天全部正常 u:再来 a:嗯", "u:检查一下所有网站的状态 a:今天官网打不开 u:再来 a:嗯", False),
        ("u:检查一下所有网站现在的状态 a:全部正常", "u:检查一下所有网站现在的状态", None),  # asked anew in another one, and no answer yet
        ("w u:检查一下所有网站现在的状态 a:正在", "u:检查一下所有网站现在的状态", None),
        ("u:检查一下所有网站的状态", "u:检查一下所有网站的状态", True),
        ("u:列三点 a:1.**甲**[链接](http://x.cn/1)-乙", "u:列三点 a:1.甲链接-乙", True),  # Markdown out of a file, and as it is drawn
        ("u:甲甲甲 a:好的 u:乙乙乙 a:好的", "u:丙丙丙 a:好的 u:丁丁丁 a:好的", False),
        ("u:甲甲甲 a:一 u:乙乙乙 a:二", "u:乙乙乙 a:二 u:再来 a:三", True),
        ("", "u:你好", False),
        ("u:你好", "", None),
        ("u:你好 a:你好呀", "a:你好呀，有什么", None),
    ],
)
def test_same_conversation_or_not(old, new, same):
    def chat(s):
        return any_app._said([Message({"u": "user", "a": "assistant"}[p[0]], p[2:]) for p in s.split() if ":" in p])

    assert _same_chat(Seen(chat(old), old.startswith("w")), chat(new)) is same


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


def test_an_app_with_a_record_of_its_own_has_stopped_when_that_says_so(start):
    app, ad = start()
    sid = ids(ad)["写一个排序函数"]
    app.slow = 0.01  # to read the window takes a while, as it does
    took = []
    for ended in (None, lambda: not app.running, lambda: False):  # the last one has a record that says nothing of it
        ad.send_message(sid, "从一数到一百")
        for part in ("一、二、", "三、四、"):
            app.answer(part, more=True)
            ad.driver.look()
        then = app.now
        assert ad.stop_session(sid, ended=ended)["ok"] and not app.running
        took.append(app.now - then)
        app.sleep(9)
    assert took[1] < 1.6 < 2.0 < took[0] < took[2] < 4.0, took  # else one waits for what it may still write


@pytest.mark.parametrize("stays", [False, True])
def test_a_message_that_comes_back_on_stopping_goes_to_the_phone(start, stays):
    app, ad = start(takes_back="copy" if stays else True)
    sid = ids(ad)["写一个排序函数"]
    ad.send_message(sid, "先别答")
    res = ad.stop_session(sid)
    assert res["ok"] and res.get("withdrawn") == (None if stays else "先别答") and app.box == ""


@pytest.mark.parametrize("before", ["继续", "好的，继续吧"])
def test_words_that_were_said_before_and_come_back_are_not_lost(start, before):
    """Taken out of the box and called "still in the conversation", for the same words stood there from earlier."""
    app, ad = start(takes_back=True)
    sid = ids(ad)["写一个排序函数"]
    ad.send_message(sid, before)
    app.answer("第一次的回答")
    app.running = False
    app.sleep(9)
    ad.send_message(sid, "继续")
    assert ad.stop_session(sid).get("withdrawn") == "继续" and app.box == ""


def test_pictures_go_with_the_text(start):
    app, ad = start()
    res = ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])
    assert res["ok"] and "warning" not in res
    assert app.sent == [("写一个排序函数", "看图", 1)]
    assert IMAGE not in [n.label for n in ad.driver.look().attached]


@pytest.mark.parametrize("how", [{}, {"names": False}, {"presses_send": False, "deaf": {"send": 99}}, {"presses_send": False, "return_sends": False}])
@pytest.mark.parametrize("text", ["看图", ""])
def test_a_picture_that_is_a_tag_among_the_words(start, how, text):
    app, ad = start(inline=True, **how)
    app.box = "写了一半"
    res = ad.send_message(ids(ad)["写一个排序函数"], text, attachments=["/tmp/a.png", "/tmp/b.png"])
    assert res["ok"] and "warning" not in res
    assert app.sent == [("写一个排序函数", text, 2)] and app.box == "写了一半"


@pytest.mark.parametrize("plain", [False, True])
@pytest.mark.parametrize("text", ["看图", ""])
def test_a_picture_shown_by_the_name_of_its_file_is_shown_as_one(start, text, plain):
    app, ad = start(inline=True, plain=plain)
    names = ["20261223-133434-c7594fc8", "20261223-133435-0a1b2c3d"]
    files = [images.uploads_dir() / f"{n}.png" for n in names]
    for k, f in enumerate(files):
        f.write_bytes(b"\x89PNG%d" % k)
    sid = ids(ad)["写一个排序函数"]
    assert ad.send_message(sid, text, attachments=[str(f) for f in files], client_id="c1")["ok"]
    assert ad.was_delivered(sid, text, "c1", 0)
    m = ad.read_session(sid)["messages"][-1]
    assert (m["role"], m["markdown"], m["image_refs"]) == ("user", f"[已附图片] {text}".strip(), [f"{n}:0" for n in names])
    assert [ad.load_image(sid, n, 0) for n in names] == [b"\x89PNG0", b"\x89PNG1"]
    assert next(r for r in ad.list_sessions() if r["id"] == sid)["last_preview"] == f"[已附图片] {text}".strip()
    assert ad.load_image(sid, "20261223-133434-ffffffff", 0) is None and ad.load_image(sid, "..", 0) is None
    app.open["said"].append(("assistant", f"我看了 {names[0]}.png，是绿色"))
    app.running, app.now = False, app.now + 60
    m = ad.read_session(sid)["messages"][-1]
    assert m["markdown"] == f"我看了 {names[0]}.png，是绿色" and "image_refs" not in m  # words of an answer stay as they are
    app.open = app.chats[1]
    assert ad.send_message(sid, "再看一次")["ok"] and app.sent[-1][:2] == ("写一个排序函数", "再看一次")


@pytest.mark.parametrize("inline", [True, False])
@pytest.mark.parametrize("text", ["看图", ""])
def test_a_picture_that_never_arrives_is_not_called_sent(start, inline, text):
    app, ad = start(inline=inline, loses="pictures")
    app.box = "写了一半"
    res = ad.send_message(ids(ad)["写一个排序函数"], text, attachments=["/tmp/a.png"])
    assert res["code"] == "image_failed" and app.sent == [] and app.box == "写了一半"


def test_a_picture_that_takes_the_place_of_the_words(start):
    app, ad = start(loses="words")
    assert ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])["ok"]
    assert app.sent == [("写一个排序函数", "看图", 1)]


@pytest.mark.parametrize("inline", [True, False])
def test_nothing_of_a_picture_stays_behind_when_it_could_not_be_sent(start, inline):
    app, ad = start(inline=inline, presses_send=False, return_sends=False, deaf={"send": 99})
    res = ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])
    assert res["code"] == "submit_failed" and "warning" not in res
    assert app.sent == [] and app.files == [] and app.box == ""


@pytest.mark.parametrize("inline", [True, False])
def test_a_picture_that_went_in_though_the_answer_was_lost(start, inline):
    app, ad = start(inline=inline)
    app.box = "写了一半"
    act = app.act

    def hangs(bundle, op, ref, **kw):
        res = act(bundle, op, ref, **kw)
        return {"ok": False, "code": "ax_timeout", "error": "软件没有反应"} if op == "images" else res

    app.act = hangs
    res = ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])
    assert res["code"] == "image_failed" and "warning" not in res
    assert app.sent == [] and app.files == [] and app.box == "写了一半"


def test_what_could_not_be_taken_out_of_the_box_is_not_a_draft(start):
    """The text went in from behind; for the picture the window would have to come to the front, where somebody is typing."""
    app, ad = start()
    act, busy = app.act, {"on": True}

    def acts(bundle, op, ref, **kw):
        if busy["on"] and (op == "images" or (op == "fill" and kw.get("text") == "")):
            return {"ok": False, "code": "user_active"}
        return act(bundle, op, ref, **kw)

    app.act = acts
    sid = ids(ad)["写一个排序函数"]
    res = ad.send_message(sid, "看图", attachments=["/tmp/a.png"])
    assert res["code"] == "user_active" and "还留在" in res["warning"] and app.box == "看图"
    busy["on"] = False
    assert ad.send_message(sid, "看图", attachments=["/tmp/a.png"])["ok"]
    assert app.sent == [("写一个排序函数", "看图", 1)] and app.box == ""


def test_a_tag_somebody_left_in_the_box_is_not_lost(start):
    app, ad = start(inline=True)
    app.files = ["private.png"]
    assert ad.send_message(ids(ad)["写一个排序函数"], "只发这句", force_clear=True)["code"] == "draft_files"
    assert app.files == ["private.png"] and app.sent == [] and not any(op == "fill" for op, _ in app.did)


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
    assert ad.send_message("0193-the-second-one", "再加一天", title="新对话", record={"messages": record})["ok"]  # what was said there tells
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


# ---- which conversation a message was written for

DAILY = "检查一下所有网站的状态，有问题告诉我"


def _daily(app: FakeApp, *names: str) -> None:
    """A task that runs every day: the same words to begin with, and by themselves they are the name."""
    for i, (name, answer) in enumerate(zip(names, ("10 月 1 日：全部正常", "10 月 2 日：官网打不开，证书过期"))):
        app.chats[2 * i] = {"title": name, "said": [("user", DAILY), ("assistant", answer)]}
    app.open = app.chats[1]


def test_the_same_question_is_not_the_same_conversation(start):
    app, ad = start()
    _daily(app, DAILY, DAILY)
    first = ad.list_sessions()[0]["id"]
    said(ad, first)
    app.sleep(5)
    app.chats.insert(0, {"title": DAILY, "said": [("user", DAILY), ("assistant", "10 月 3 日：数据库挂了")]})  # a new day
    app.open = app.chats[2]
    assert ad.send_message(first, "不用管")["ok"]
    assert app.chats[1]["said"][-1] == ("user", "不用管") and app.chats[0]["said"][-1][0] == "assistant"


@pytest.mark.parametrize("day", [0, 2])
def test_the_record_of_one_day_finds_that_day(start, day):
    app, ad = start()
    _daily(app, DAILY, DAILY)
    record = {"status": "idle", "messages": [{"role": r, "markdown": t.replace("：", "：**") + "**" if r == "assistant" else t} for r, t in app.chats[day]["said"]]}
    assert ad.send_message("0193-its-own-number", "把证书续上", title=DAILY, record=record)["ok"]
    assert app.chats[day]["said"][-1] == ("user", "把证书续上") and app.chats[2 - day]["said"][-1][0] == "assistant"


def test_two_that_say_the_same_are_not_guessed_between(start):
    app, ad = start()
    _daily(app, DAILY, DAILY)
    app.chats[2]["said"] = list(app.chats[0]["said"])
    record = {"messages": [{"role": r, "markdown": t} for r, t in app.chats[0]["said"]]}
    assert ad.send_message("0193-its-own-number", "发错就糟了", title=DAILY, record=record)["code"] == "wrong_conversation" and app.sent == []


def test_another_day_in_an_app_that_marks_nothing(start):
    app, ad = start(marks=False)
    _daily(app, "十月一日", "十月二日")
    app.open = app.chats[0]
    said(ad, "active")
    app.open = app.chats[2]
    app.sleep(5)
    assert ad.send_message("active", "不用管了")["code"] == "wrong_conversation"
    assert ad.send_message(ids(ad)["十月一日"], "好")["ok"] and app.sent == [("十月一日", "好", 0)]


def _hub(ad: AnyAppAdapter, tmp_path, **how) -> HubService:
    return HubService(adapters={"chatter": ad, **how}, queue_path=tmp_path / "q.json")


def _wait_in_line(hub: HubService, sid: str, text: str, **more) -> dict:
    assert hub.send_message({"tool": "chatter", "session_id": sid, "text": text, "mode": "queue", **more})["queued"]
    return hub._queue[-1]


def test_a_queued_message_goes_where_it_was_written(start, tmp_path):
    app, ad = start(marks=False)
    app.running = True
    hub = _hub(ad, tmp_path)
    hub.read_session("chatter", "active")
    item = _wait_in_line(hub, "active", "再快一点")
    app.sleep(5)
    app.open, app.running = app.chats[2], False  # somebody at the computer goes elsewhere, and the phone follows
    app.sleep(5)
    hub.read_session("chatter", "active")
    app.sleep(5)
    hub._send_by_itself(item)
    assert app.sent == [] and hub._queue[0]["code"] == "wrong_conversation"
    app.open = app.chats[0]
    app.sleep(5)
    assert hub.queue_action({"tool": "chatter", "session_id": "active", "queue_id": item["id"], "action": "send_now"})["ok"]
    assert app.sent == [("写一个排序函数", "再快一点", 0)]


def test_what_was_queued_under_the_old_name_is_queued_under_the_new_one(start, tmp_path):
    """Two messages were waiting and the phone showed one: in between, the app had given the conversation its name."""
    app, ad = start(names_after_answer="年终总结提纲")
    hub = _hub(ad, tmp_path)
    old = hub.create_session({"tool": "chatter", "text": "写个年终总结的提纲"})["session_id"]
    first = _wait_in_line(hub, old, "再补一句：甲")
    app.answer("第一部分", more=False)
    app.running = True
    app.sleep(5)
    new = hub.read_session("chatter", old)["session"]["id"]
    assert new != old
    _wait_in_line(hub, new, "再补一句：乙")
    app.sleep(5)
    for sid in (old, new):
        assert [q["text"] for q in hub.read_session("chatter", sid)["queued_items"]] == ["再补一句：甲", "再补一句：乙"]
        assert hub.has_pending_send("chatter", sid) == (True, 2)
    assert [it["id"] for it in hub._next_due()] == [first["id"]]  # one conversation, one after the other
    for q in list(hub._queue):
        assert hub.queue_action({"tool": "chatter", "session_id": new, "queue_id": q["id"], "action": "cancel"})["ok"]
    app.running = False
    app.sleep(5)
    watch = {"watch_id": "w", "tool": "chatter", "session_id": old, "title": "Chatter", "sent_at_ms": 1}
    [told] = hub.watch_check({"items": [watch]})["results"]
    assert (told["done"], told["session_id"], told["title"]) == (True, new, "年终总结提纲")


def test_out_of_the_queue_it_is_shown_as_going_until_the_conversation_has_it(tmp_path):
    class App:
        tool, said = "x", [{"seq": 1, "role": "user", "markdown": "先前的"}]

        def send_message(self, session_id, text, title="", force_clear=False, attachments=None):
            return {"ok": True}

        def list_sessions(self, limit=30):
            return []

        def read_session(self, session_id, limit=40, after_seq=0, from_seq=0, before_seq=0):
            return {"ok": True, "session": {"id": session_id}, "status": "running", "messages": [m for m in self.said if m["seq"] >= from_seq]}

    app = App()
    hub = HubService(adapters={"x": app}, queue_path=tmp_path / "q.json")
    hub.send_message({"tool": "x", "session_id": "s", "text": "再补一句", "mode": "queue"})
    hub._send_queued(hub._queue[0])
    shown = lambda **how: [(q["text"], q["sending"]) for q in hub.read_session("x", "s", **how)["queued_items"]]
    assert shown() == [("再补一句", True)] and hub.read_session("x", "s")["queued_count"] == 0
    app.said = [*app.said, {"seq": 2, "role": "user", "markdown": "再补一句"}, {"seq": 3, "role": "assistant", "markdown": "好"}]
    assert shown() == [] == shown(from_seq=3)


def test_a_queued_message_goes_out_after_a_restart(start, tmp_path):
    app, ad = start(marks=False)
    app.running = True
    hub = _hub(ad, tmp_path)
    hub.read_session("chatter", "active")
    _wait_in_line(hub, "active", "再快一点")
    app.answer("，用三路划分")
    app.sleep(5)
    later = _hub(AnyAppAdapter(ad.app), tmp_path)
    later._load_queue()
    app.sleep(5)
    later._send_by_itself(later._queue[0])
    assert app.sent == [("写一个排序函数", "再快一点", 0)] and later._queue == []


def test_two_messages_on_an_empty_page(start, tmp_path):
    """The second one waits while the phone is locked: nobody reads the page any more."""
    app, ad = start(marks=False)
    app.open = None
    hub = _hub(ad, tmp_path)
    hub.read_session("chatter", "active")
    assert hub.send_message({"tool": "chatter", "session_id": "active", "text": "写个提纲"})["ok"]
    item = _wait_in_line(hub, "active", "再补一句")
    app.sleep(5)
    app.answer("第一部分写成绩")
    app.sleep(20)
    ad.read_shown("active")
    app.sleep(5)
    hub._send_by_itself(item)
    assert [t for _, t, _ in app.sent] == ["写个提纲", "再补一句"] and hub._queue == []


def test_a_conversation_opened_for_a_message_is_not_busy_for_that(start, tmp_path):
    """Its end is another one than that of the conversation before, which says nothing in an app whose stop button is not known."""
    app, ad = start(names=False)
    hub = _hub(ad, tmp_path)
    item = _wait_in_line(hub, ids(ad)["旅行计划"], "再加一天")
    hub._send_by_itself(item)
    assert app.sent == [("旅行计划", "再加一天", 0)] and app.did.count(("press", "chat")) == 1


def test_one_that_is_written_when_it_is_opened_is_waited_for(start, tmp_path):
    app, ad = start(names=False)
    app.chats[2]["said"] += [("user", "第三天呢"), ("assistant", "")]

    def write() -> None:
        role, text = app.chats[2]["said"][-1]
        if role == "assistant" and len(text) < 40:
            app.chats[2]["said"][-1] = (role, text + "去")
            app.after(0.3, write)

    write()
    hub = _hub(ad, tmp_path)
    item = _wait_in_line(hub, ids(ad)["旅行计划"], "再加一天")
    hub._send_by_itself(item)
    assert app.sent == [] and item["state"] == "waiting"
    app.chats[2]["said"][-1] = ("assistant", "去灵隐" * 20)
    app.sleep(60)
    for _ in range(8):  # the queue looks about once a second
        if hub._queue:
            hub._send_by_itself(item)
            app.sleep(0.8)
    assert app.sent == [("旅行计划", "再加一天", 0)]


def test_a_mere_look_does_not_search_for_a_conversation(start):
    app, ad = start()
    for c in app.chats:
        c["title"] = "新对话"
    third = ad.list_sessions()[2]["id"]
    before = said(ad, third)
    del app.chats[2]
    app.open = app.chats[0]
    app.did.clear()
    for _ in range(5):
        app.sleep(5)
        got = ad.read_session(third)
    assert app.did == [] and "分不清" in got["note"] and [(m["role"], m["markdown"]) for m in got["messages"]] == before


def test_nothing_is_switched_under_somebodys_hands(start):
    app, ad = start()
    sid = ids(ad)["旅行计划"]
    app.idle, app.front = 0.5, app.bundle
    app.sleep(5)
    assert ad.send_message(sid, "再加一天")["code"] == "user_active" and ad.read_session(sid)["code"] == "user_active"
    assert app.did == [] and app.open is app.chats[0]
    app.idle = 30.0
    assert ad.send_message(sid, "再加一天")["ok"]


def test_messages_that_are_drawn_late_were_said_before(start, tmp_path):
    app, ad = start(presses_send=False, return_sends=False, deaf={"send": 99})
    app.chats[1]["said"] = [("user", "继续"), ("assistant", "好的")]
    tree, act, late = app.tree, app.act, {"until": 0.0, "hang": 1}

    def acts(bundle, op, ref, **kw):
        was = app.open
        res = act(bundle, op, ref, **kw)
        if app.open is not was:
            late["until"] = app.now + 0.8
        return res

    def looks(*a, **k):
        if app.did[-1:] == [("press", "send")] and late.pop("hang", 0):
            return {"ok": False, "code": "ax_timeout"}
        if app.now >= late["until"]:
            return tree(*a, **k)
        chat, app.open = app.open, {**app.open, "said": []}
        app.chats[1] = app.open
        try:
            return tree(*a, **k)
        finally:
            app.chats[1] = app.open = chat

    app.act, app.tree = acts, looks
    hub = _hub(ad, tmp_path)
    item = _wait_in_line(hub, ids(ad)["周报怎么写"], "继续", client_msg_id="m1")
    hub._send_by_itself(item)
    app.sleep(3)
    hub._look_again(item)
    assert app.sent == [] and [q["code"] for q in hub._queue] == ["submit_unconfirmed"]


def test_the_same_words_sent_later_do_not_confirm_the_first(start, tmp_path):
    app, ad = start()
    hub = _hub(ad, tmp_path)
    sid = ids(ad)["写一个排序函数"]
    item = _wait_in_line(hub, sid, "继续", client_msg_id="m1")
    tree, lost = app.tree, {"on": True}
    app.presses_send = app.return_sends = False
    app.tree = lambda *a, **k: {"ok": False, "code": "ax_timeout"} if lost["on"] and app.did[-1:] == [("press", "send")] else tree(*a, **k)
    hub._send_by_itself(item)
    assert item["code"] == "submit_unconfirmed" and app.sent == []
    lost["on"], app.presses_send, app.return_sends, app.box = False, True, True, ""
    assert hub.send_message({"tool": "chatter", "session_id": sid, "text": "继续", "client_msg_id": "m2"})["ok"]
    hub._look_again(item)
    assert hub._queue == [item] and len(app.sent) == 1


def test_a_question_with_a_clock_in_it(start):
    app, ad = start(marks=False)
    tree = app.tree

    def asking(*a, **k):
        t = tree(*a, **k)
        rows = t["rows"]
        box = len(rows)
        rows.append([0, 9, "AXGroup", "", "", "", "", "", "", "", "ask", "", "", 300, 450, 600, 60, 0])
        rows.append([box, 0, "AXStaticText", "", "", "", app.wants.format(int(app.now)), "", "", "", "", "", "", 300, 450, 400, 20, 0])
        rows.append([box, 1, "AXButton", "", "允许", "", "", "", "", "", "", "", "", 300, 480, 60, 24, 64])
        rows.append([box, 2, "AXButton", "", "拒绝", "", "", "", "", "", "", "", "", 400, 480, 60, 24, 64])
        app._at["9.1"] = ("AXButton", "允许", ("allow", None))
        return t

    app.tree, app.wants = asking, "删除 3 个文件？已等待 {} 秒"
    ad.read_session("active")
    app.sleep(4)
    assert ad.desktop_action("active", "允许")["ok"]
    ad.read_session("active")
    app.wants = "删除 300 个文件？已等待 {} 秒"
    app.sleep(4)
    assert ad.desktop_action("active", "允许")["code"] == "action_changed"


def test_history_with_the_same_words_again_and_again():
    say = [("user", "写一篇长文"), ("assistant", "第一段"), ("user", "继续"), ("assistant", "第二段"), ("user", "继续"), ("assistant", "第三段"), ("user", "继续")]
    old = [Message(r, t) for r, t in say]
    assert merge_history(old, old[-3:]) == old
    assert merge_history(old, [*old[-3:], Message("assistant", "第四段")]) == [*old, Message("assistant", "第四段")]
    assert merge_history(old, old[2:5], at_end=False) == old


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


# ---- looks like it, and is not

DAILY = "帮我整理今天的新闻并写成一份日报"


@pytest.mark.parametrize("marks", [True, False])
@pytest.mark.parametrize("names", [("12-23 日报", "12-22 日报"), (DAILY[:9], DAILY[:9])])
def test_a_queued_message_does_not_follow_somebody_into_one_that_begins_alike(start, tmp_path, marks, names):
    app, ad = start(marks=marks)
    today, before = ({"title": n, "said": [("user", DAILY), ("assistant", a)]} for n, a in zip(names, ("正在看今天的", "昨天的日报：一、二、三")))
    app.chats, app.open, app.running = [today, before, app.chats[2]], today, True
    hub = _hub(ad, tmp_path)
    sid = ad.list_sessions()[0]["id"]
    ad.read_session(sid)
    item = _wait_in_line(hub, sid, "再加上体育新闻")
    for _ in range(3):
        app.sleep(1)
        hub._send_by_itself(item)
    app.open, app.running = before, False
    for _ in range(400):  # out of sight, today's is taken to go on for some minutes
        if hub._queue and not hub._waits_for_user(item):
            app.sleep(1)
            hub._send_by_itself(item)
    assert len(before["said"]) == 2 and (app.sent == [(names[0], "再加上体育新闻", 0)] or item["code"] == "wrong_conversation")


@pytest.mark.parametrize("writing", [True, False])
def test_two_of_one_name_changed_places_in_the_list(start, writing):
    app, ad = start()
    a, b = ({"title": "日报", "said": [("user", DAILY), ("assistant", x)]} for x in ("正在看今天的", "昨天的：一二三"))
    app.chats, app.open, app.running = [a, b, app.chats[2]], a, writing
    sid = ad.list_sessions()[0]["id"]
    ad.read_session(sid)
    a["said"][-1] = ("assistant", "正在看今天的" + "新闻，写完了" * writing)
    b["said"] += [("user", "再补两条"), ("assistant", "补好了")]
    app.chats, app.open, app.running = [b, a, app.chats[2]], app.chats[2], False
    app.sleep(60)
    ad.send_message(sid, "再加体育")
    assert ("user", "再加体育") not in b["said"]


def test_a_short_greeting_is_no_proof(start):
    app, ad = start(marks=False)
    a, b = ({"title": n, "said": [("user", "你好"), ("assistant", x)]} for n, x in (("聊聊一", "你好！我"), ("聊聊二", "在的，请说")))
    app.chats, app.open, app.running = [a, b], a, True
    ad.read_session("active")
    app.sleep(1)
    app.open, app.running = b, False
    app.sleep(1)
    assert ad.send_message("active", "删掉第三段")["code"] == "wrong_conversation" and app.sent == []


def _mute(app: FakeApp) -> None:
    """Its messages are drawn as a picture: there is nothing to read. Its list still shows which conversation is open."""
    real = app.tree

    def tree(*a, **k):
        t = real(*a, **k)
        rows = t.get("rows") or []
        log = next((i for i, r in enumerate(rows) if r[10] == "messages"), len(rows))
        for i, r in enumerate(rows[log + 1 :], start=log + 1):
            up = r[0]
            while up > log:
                up = rows[up][0]
            if up == log:
                r[2], r[4], r[6] = "AXGroup", "", ""
        return t

    app.tree = tree


@pytest.mark.parametrize("marks", [True, False])
def test_an_app_whose_messages_cannot_be_read(start, tmp_path, marks):
    app, ad = start(marks=marks)
    _mute(app)
    sid = ids(ad)["周报怎么写"]
    ad.read_session(sid)
    app.sleep(5)
    app.open, app.running = app.chats[2], True  # somebody at the computer goes elsewhere
    ad.read_shown(sid)
    app.sleep(5)
    ad.stop_session(sid)
    assert app.chats[2] is not app.open or app.running
    app.open, app.running = app.chats[2], False
    ad.read_shown(sid)
    app.sleep(5)
    res = ad.send_message(sid, "把第二段删掉")
    assert (res["ok"], [s[0] for s in app.sent]) == ((True, ["周报怎么写"]) if marks else (False, []))


# ---- somebody opens another conversation while a message is being put in

@pytest.mark.parametrize("marks", [True, False])
@pytest.mark.parametrize("box", ["另一个对话里打了一半的草稿", ""])
@pytest.mark.parametrize("pics", [["/tmp/a.png"], None])
def test_a_message_is_not_left_in_another_conversation(start, pics, box, marks):
    app, ad = start(marks=marks, heads=not marks)
    sid = ids(ad)["写一个排序函数"]
    ad.read_session(sid)
    app.box = "这边也写了一半"
    act, armed = app.act, [True]

    def acts(bundle, op, ref, **kw):
        res = act(bundle, op, ref, **kw)
        if armed and op == ("images" if pics else "fill"):
            armed.clear()
            app.open, app.box, app.files = app.chats[1], box, []
        return res

    app.act = acts
    res = ad.send_message(sid, "看看这里哪里不对", attachments=pics)
    assert res["code"] == "wrong_conversation" and app.sent == [] and app.box == box
    assert "这边也写了一半" in (tmp := res["warning"]) or "草稿" in tmp


@pytest.mark.parametrize("why", ["user_active", "fill_failed"])
def test_a_draft_that_begins_like_my_message_is_not_mine(start, why):
    app, ad = start()
    sid = ids(ad)["写一个排序函数"]
    draft = app.box = "继续写第二部分，要点是一二三"
    act = app.act
    app.act = lambda bundle, op, ref, **kw: {"ok": False, "code": why, "error": ""} if op == "fill" else act(bundle, op, ref, **kw)
    assert ad.send_message(sid, "继续")["code"] == why and app.box == draft
    app.act = act
    app.sleep(5)
    assert ad.send_message(sid, "继续")["ok"] and app.box == draft and app.sent == [("写一个排序函数", "继续", 0)]


@pytest.mark.parametrize("text", ["好\n\n行", "第一行：带 `代码` 和 <标签>\n第二行：- 不是列表\n\n第四行 https://example.com/a?b=1 完"])
def test_the_hint_of_an_empty_line_is_not_part_of_the_text(start, text):
    app, ad = start(hint_as_value=True, hint_in_lines=True)
    assert ad.send_message(ids(ad)["周报怎么写"], text)["ok"] and app.sent == [("周报怎么写", text, 0)] and app.box == ""


def test_a_picture_that_takes_long_and_the_place_of_the_words(start):
    app, ad = start(loses="words")
    tree, since = app.tree, []

    def looks(*a, **k):
        t = tree(*a, **k)
        if app.files:
            since.append(app.now)
            done = int((app.now - since[0]) * 10)
            for r in t["rows"]:
                if r[4] == IMAGE and done < 99:
                    r[4] = f"上传中 {done}% a.png"
        return t

    app.tree = looks
    res = ad.send_message(ids(ad)["写一个排序函数"], "看看哪里不对", attachments=["/tmp/a.png"])
    assert (res["ok"], app.sent) == (True, [("写一个排序函数", "看看哪里不对", 1)]) or (res["code"], app.sent) == ("image_failed", [])


def test_a_picture_nobody_can_see_may_still_be_there(start):
    app, ad = start()
    tree = app.tree

    def looks(*a, **k):
        files, app.files = app.files, []
        try:
            return tree(*a, **k)
        finally:
            app.files = files

    app.tree = looks
    res = ad.send_message(ids(ad)["写一个排序函数"], "看图", attachments=["/tmp/a.png"])
    assert res["code"] == "image_failed" and "到电脑上看一眼" in res["error"] and app.sent == []


# ---- the window is hidden, and somebody is working in front of it

def test_a_covered_window_is_waited_for(start, tmp_path):
    app, ad = start()
    hub = _hub(ad, tmp_path)
    sid = ids(ad)["写一个排序函数"]
    app.sleep(20)
    tree, app.tree = app.tree, lambda *a, **k: {"ok": False, "code": "window_covered"}
    res = hub.send_message({"tool": "chatter", "session_id": sid, "text": "再快一点", "queue_if_busy": True})
    assert res["queued"] and "盖住" in res["held"]
    item = hub._queue[0]
    for _ in range(6):
        app.sleep(20)
        hub._send_by_itself(item)
    assert item["code"] == "window_covered" and not hub._waits_for_user(item)
    app.tree = tree
    app.sleep(20)
    hub._send_by_itself(item)
    assert app.sent == [("写一个排序函数", "再快一点", 0)] and hub._queue == []
    app.tree = lambda *a, **k: {"ok": False, "code": "window_covered"}
    app.sleep(20)
    for res in (hub.desktop_action({"tool": "chatter", "session_id": sid, "label": "允许"}), hub.create_session({"tool": "chatter", "text": "新的一件事"})):
        assert res["code"] == "window_covered" and "再点一次" in res["error"] and "自动" not in res["error"]


def test_an_app_that_hangs_is_asked_once_and_nothing_is_called_uncertain(start, tmp_path):
    """Every further question piles up on it. And it was found out before anything was typed: nothing went out."""
    app, ad = start()
    hub = _hub(ad, tmp_path)
    sid = ids(ad)["写一个排序函数"]
    driver, asked, tree = ad.driver, [], app.tree
    driver._via = "msaa"
    app.tree = lambda bundle, *a, **k: asked.append(k.get("via")) or {"ok": False, "code": "app_hung"}
    app.sleep(20)
    with pytest.raises(any_app.Trouble, match="卡住了"):
        driver.raw()
    assert asked == ["msaa"]
    app.sleep(20)
    say = {"tool": "chatter", "session_id": sid, "text": "再快一点", "queue_if_busy": True}
    res = hub.send_message(say)
    assert res["code"] == "app_hung" and "卡住了" in res["error"] and "没确认" not in res["error"] and hub._queue == []
    app.tree = tree
    app.sleep(20)
    assert hub.send_message(say)["ok"] and app.sent == [("写一个排序函数", "再快一点", 0)]


def test_an_app_that_hangs_has_not_stopped(start, tmp_path):
    """Nothing can be seen of it: that it is not seen to be busy does not mean that it is done."""
    app, ad = start()
    hub = _hub(ad, tmp_path)
    sid = ids(ad)["写一个排序函数"]
    app.tree = lambda *a, **k: {"ok": False, "code": "app_hung"}
    app.sleep(20)
    res = hub._stop_and_wait(ad, sid)
    assert not res["ok"] and res["code"] == "app_hung"


@pytest.mark.parametrize("code", ["window_covered", "app_hung", "ax_timeout"])
def test_a_new_conversation_that_cannot_be_seen_any_more_was_begun_all_the_same(start, tmp_path, code):
    app, ad = start()
    hub = _hub(ad, tmp_path)
    tree, deliver = app.tree, ad.driver.deliver

    def gone_after(*a, **k):
        res = deliver(*a, **k)
        app.tree = lambda *a, **k: {"ok": False, "code": code}
        return res

    ad.driver.deliver = gone_after
    say = {"tool": "chatter", "text": "帮我写一份年终总结的提纲", "client_msg_id": "m-1"}
    assert hub.create_session(say)["ok"]
    app.tree, ad.driver.deliver = tree, deliver
    app.sleep(20)
    hub.create_session(say)  # the phone asks again, as it does when the line broke
    assert [words for _, words, _ in app.sent] == ["帮我写一份年终总结的提纲"]


def test_an_app_that_was_started_anew_is_found_out_again(start):
    app, ad = start()
    driver, tree, asked = ad.driver, app.tree, []
    driver.raw()
    driver._via, driver._pid = "msaa", -1
    app.tree = lambda bundle, *a, **k: asked.append(k.get("via", "")) or tree(bundle)
    assert driver.raw()["ok"] and asked == ["msaa", ""]


# ---- ordinary use: nobody goes anywhere, and nothing may be held back

STEPS, MORE, END = "我先查一下资料，然后读三个文件。", "读完了，再跑一遍测试看看。", "结论是第二组更好，差异显著，建议按第二组的做法来。"
DRAWN = {
    "grows": [END[:4], END[:12], END],
    "steps_go_when_it_is_done": [STEPS, STEPS + MORE, STEPS + MORE + END[:12], END],
}


def _answering(start, tmp_path, marks, twins, text="请帮我把这份周报改得更清楚一些"):
    app, ad = start(marks=marks)
    chat = {"title": "新对话", "said": [("user", text), ("assistant", STEPS)]}
    app.chats.insert(0, chat)
    if twins:
        app.chats.append({"title": "新对话", "said": [("user", "去年的事"), ("assistant", "已经整理好了，见上")]})
    app.open, app.running = chat, True
    sid = next(x["id"] for x in ad.list_sessions() if x["is_active"])
    ad.read_session(sid)
    return app, ad, _hub(ad, tmp_path), chat, sid


@pytest.mark.parametrize("drawn", list(DRAWN))
@pytest.mark.parametrize("marks, twins", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("text", ["请帮我把这份周报改得更清楚一些", "你好"])
def test_a_queued_message_goes_out_when_the_answer_is_done(start, tmp_path, drawn, marks, twins, text):
    app, ad, hub, chat, sid = _answering(start, tmp_path, marks, twins, text)
    chat["said"][-1] = ("assistant", DRAWN[drawn][0])
    app.sleep(5)
    ad.read_session(sid)
    app.sleep(3)
    ad.read_session(sid)
    item = _wait_in_line(hub, sid, "再短一点")
    for k in range(60):
        if k < 2 * len(DRAWN[drawn]):
            chat["said"][-1] = ("assistant", DRAWN[drawn][k // 2])
        else:
            app.running = False
        app.sleep(1)
        if hub._queue:
            hub._send_by_itself(item)
    assert app.sent == [("新对话", "再短一点", 0)] and hub._queue == []


@pytest.mark.parametrize("marks, twins", [(False, False), (True, True)])
def test_what_the_phone_shows_counts_when_the_user_says_now(start, tmp_path, marks, twins):
    """All that was seen of the answer has gone. That may as well be another conversation, so somebody has to look."""
    app, ad, hub, chat, sid = _answering(start, tmp_path, marks, twins)
    item = _wait_in_line(hub, sid, "再短一点")
    chat["said"][-1], app.running = ("assistant", END), False
    app.sleep(2)
    for _ in range(3):
        hub._send_by_itself(item)
        app.sleep(10)
    assert app.sent == [] and item["code"] == "wrong_conversation"
    now = {"tool": "chatter", "session_id": sid, "queue_id": item["id"], "action": "send_now"}
    ad.read_session(sid)  # the phone has it open
    app.sleep(3)
    ad.read_session(sid)
    assert hub.queue_action(now)["ok"] and app.sent == [("新对话", "再短一点", 0)]
    item = _wait_in_line(hub, sid, "再来一版")
    app.running, app.open = False, app.chats[3]  # plainly another one: here the user is asked to look, too
    if not marks:
        app.sleep(5)
        ad.read_session(sid)
        assert hub.queue_action({**now, "queue_id": item["id"]})["code"] == "wrong_conversation" and len(app.sent) == 1


def test_an_empty_page_is_another_conversation(start, tmp_path):
    app, ad = start(marks=False)
    app.running = True
    hub = _hub(ad, tmp_path)
    hub.read_session("chatter", "active")
    item = _wait_in_line(hub, "active", "再快一点")
    app.open, app.running = None, False  # "new chat" on the computer, and the phone follows
    for _ in range(3):
        app.sleep(5)
        hub.read_session("chatter", "active")
    res = hub.queue_action({"tool": "chatter", "session_id": "active", "queue_id": item["id"], "action": "send_now"})
    assert res["code"] == "wrong_conversation" and app.sent == []


# ---- ids

@pytest.mark.parametrize("restart", [False, True])
def test_one_name_used_by_one_after_the_other(start, monkeypatch, tmp_path, restart):
    app, ad = start()
    known = {}
    for words, name in (("写年终总结的提纲", "年终总结"), ("去杭州怎么玩", "杭州攻略"), ("给猫取个名字", "猫的名字")):
        app.chats.insert(0, {"title": "新对话", "said": [("user", words), ("assistant", "好的，先看这几点")]})
        app.open = app.chats[0]
        app.sleep(3)
        sid = next(x["id"] for x in ad.list_sessions() if x["is_active"])
        assert sid not in known
        known[sid] = words
        ad.read_session(sid)
        app.chats[0]["title"] = name
        app.sleep(3)
        ad.read_session(sid)
    if restart:
        ad.history.save(force=True)
        ad = use(monkeypatch, tmp_path, app)
    for sid, words in known.items():
        assert said(ad, sid)[0] == ("user", words)
    app.chats[2]["title"] = "新对话"  # and back again
    app.open = app.chats[2]
    app.sleep(3)
    first = next(iter(known))
    assert said(ad, first)[0] == ("user", known[first])
    assert len({x["id"] for x in ad.list_sessions()}) == len(app.chats)


@pytest.mark.parametrize("title", ["帮我看看这个~", "版本~2", "第一章#2", "a‖b"])
def test_a_title_may_end_in_anything(start, title):
    app, ad = start()
    app.chats[1]["title"] = title
    sid = ids(ad)[title]
    assert said(ad, sid) == app.chats[1]["said"] and ad.send_message(sid, "再短一点")["ok"] and app.sent[-1][0] == title


# ---- what is mine in a text box, and what is not

@pytest.mark.parametrize("marks", [True, False])
@pytest.mark.parametrize("theirs", ["继续写第二部分，另一个对话的", "别的草稿"])
def test_what_somebody_has_in_another_conversation_stays(start, theirs, marks):
    """The picture has to wait for a pause; meanwhile somebody comes back and opens another conversation."""
    app, ad = start(marks=marks, heads=not marks)
    sid = ids(ad)["写一个排序函数"]
    ad.read_session(sid)
    act = app.act

    def acts(bundle, op, ref, **kw):
        if op == "images":
            app.open, app.box, app.files = app.chats[1], theirs, ["/tmp/theirs.png"]
            return {"ok": False, "code": "user_active"}
        return act(bundle, op, ref, **kw)

    app.act = acts
    res = ad.send_message(sid, "继续", attachments=["/tmp/a.png"])
    assert app.box == theirs and app.files == ["/tmp/theirs.png"] and app.sent == [] and "原来那个对话" in res["warning"]


@pytest.mark.parametrize("label", ["图片", "图片1", "Image", "[图片]"])
@pytest.mark.parametrize("text", ["看看这张图片", "看图", "Image ok?"])
def test_a_picture_may_be_called_what_the_message_says(start, text, label):
    app, ad = start(inline=True)
    assert ad.send_message(ids(ad)["写一个排序函数"], text, attachments=[f"/tmp/{label}"])["ok"]
    assert app.sent == [("写一个排序函数", text, 1)]


def test_a_word_somebody_adds_does_not_make_it_sent(start):
    app, ad = start(deaf={"send": 1})
    act = app.act

    def acts(bundle, op, ref, **kw):
        res = act(bundle, op, ref, **kw)
        if op == "press" and ref["name"] == "发送" and not app.sent:
            app.box += "写"
        return res

    app.act = acts
    res = ad.send_message(ids(ad)["写一个排序函数"], "继续")
    assert res["code"] == "submit_unconfirmed" and app.sent == []


def test_another_hint_after_sending_is_not_my_message(start):
    app, ad = start(hint_as_value=True)
    send = app._send

    def sends():
        send()
        app.hint = "继续提问，回车发送"

    app._send = sends
    assert ad.send_message(ids(ad)["写一个排序函数"], "继续")["ok"] and len(app.sent) == 1


@pytest.mark.parametrize("marks", [True, False])
def test_the_same_question_asked_in_a_new_one(start, tmp_path, marks):
    """Until its answer begins it reads like the old one, for which a message waits."""
    app, ad = start(marks=marks)
    app.chats[0]["said"], app.running = [("user", DAILY), ("assistant", "日报写好了：一、二、三")], True
    hub = _hub(ad, tmp_path)
    sid = ad.list_sessions()[0]["id"]
    ad.read_session(sid)
    item = _wait_in_line(hub, sid, "第二条再展开")
    hub._send_by_itself(item)
    new = app.open = {"title": "新对话", "said": [("user", DAILY)]}
    app.chats.insert(0, new)
    for n in range(400):
        if n == 4:
            app.answer("今天没有新消息")
        if hub._queue and not hub._waits_for_user(item):
            app.sleep(1)
            hub._send_by_itself(item)
    assert len(new["said"]) == 2 and (app.sent == [("写一个排序函数", "第二条再展开", 0)] or item["code"] == "wrong_conversation")


def _other_name(app: FakeApp) -> None:
    """Above its messages an open conversation has another name than in the list, where nothing shows that it is open."""
    app.open = app.chats[1]
    app.open["head"] = "周报的写法"
    app.open["said"] += [("user", "再短一点"), ("assistant", "三句话：做了什么，结果如何，接下来做什么")]


def test_the_open_conversation_is_listed_once(start):
    app, ad = start(marks=False, heads=True)
    _other_name(app)
    sid = ids(ad)["周报怎么写"]
    assert said(ad, sid)[-1][1].startswith("三句话")
    ad.rest()
    later = AnyAppAdapter(ad.app)  # started anew: it knows what was read, but not where the app is
    app.sleep(5)
    app.did.clear()
    rows = later.list_sessions()
    assert [(r["title"], r["is_active"]) for r in rows] == [("写一个排序函数", False), ("周报怎么写", True), ("旅行计划", False)]
    assert later.read_shown(sid)["ok"] and said(later, sid)[-1][1].startswith("三句话") and app.did == []
    # To send there takes more than that it reads the same.
    app.sleep(5)
    assert later.send_message(sid, "谢谢")["ok"] and app.sent == [("周报怎么写", "谢谢", 0)] and [w for _, w in app.did][:2] == ["chat", "chat"]


def test_what_reads_the_same_is_not_sent_to_without_going_there(start):
    app, ad = start(marks=False, heads=True)
    _other_name(app)
    sid = ids(ad)["周报怎么写"]
    said(ad, sid)
    ad.rest()
    later = AnyAppAdapter(ad.app)
    app.open = {"title": "旅行计划", "head": "别的", "said": list(app.chats[1]["said"])}
    app.chats[2] = app.open  # nobody has read this one from the phone
    app.sleep(5)
    said(later, sid)
    app.sleep(5)
    assert later.send_message(sid, "谢谢")["ok"] and app.sent == [("周报怎么写", "谢谢", 0)]


def test_one_that_only_begins_alike_or_fits_twice_is_not_told(start):
    app, ad = start(marks=False, heads=True)
    _other_name(app)
    app.chats[2]["said"][0] = ("user", "去杭州两天，帮我排个不累的行程")
    for title in ("周报怎么写", "旅行计划"):
        said(ad, ids(ad)[title])
        app.sleep(5)
    both = list(app.chats[1]["said"])
    app.open = {"title": "新对话", "head": "新的", "said": app.chats[2]["said"][:1]}  # the same first question, no answer yet
    app.chats.insert(0, app.open)
    app.sleep(5)
    assert ad.list_sessions()[0]["id"] == "active"
    app.chats.pop(0)
    app.open = app.chats[2]
    app.open["said"], app.open["head"] = both, "别的"
    app.sleep(5)
    said(ad, ids(ad)["旅行计划"])
    ad.rest()
    later = AnyAppAdapter(ad.app)
    app.sleep(5)
    assert [(r["id"], r["is_active"]) for r in later.list_sessions()][0] == ("active", True)  # it could be either
