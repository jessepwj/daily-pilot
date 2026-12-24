"""The phone's PC page, used the way a person does: `phone_page.py` opens the real page in a browser without a window.

Each of these went wrong once on a real phone or in a review. They need Chrome or Chromium and run wherever releases are
made; a shared CI machine is too uneven for them."""

import json
import os
import sys
import time
from urllib.parse import parse_qs, urlparse

import phone_page
import pytest
from daily_pilot.hub.models import slice_messages
from phone_page import LOST, OWN, Computer, Phone, row, talk

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform == "win32" or not phone_page.browser(), reason="needs Chrome, not on CI")


@pytest.fixture
def phone():
    made = []

    def start(**kw):
        made.append(Phone(**kw))
        return made[-1]

    yield start
    for p in made:
        errors = p.js("window.errors || []")
        p.close()
        assert not errors


def computer(**more):
    c = Computer(claude=[row("claude", "m1", "对话甲"), row("claude", "m2", "对话乙")], codex=[row("codex", "c1", "代码")], **more)
    c.talks = {"m1": talk("claude", "对话甲", "甲"), "m2": talk("claude", "对话乙", "乙"), "c1": talk("codex", "代码", "码")}
    return c


def says(c, sid, *words, role="user"):
    rows = c.talks[sid]["messages"]
    for w in words:
        rows.append({"seq": rows[-1]["seq"] + 1, "role": role, "markdown": w, "ts_ms": int(time.time() * 1000), "end": role == "assistant"})


# ---- sending


def test_a_message_that_arrived_after_all_is_not_shown_as_failed(phone):
    mac = computer()
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")

    def lost(method, path, body):
        if path == "/hub/send":
            says(mac, "m1", body["text"])
            says(mac, "m1", "删好了", role="assistant")
            return dict(LOST)

    mac.instead = lost
    p.send("帮我把这个文件删掉")
    p.shows("删好了")
    p.until("!document.querySelector('[data-opt-retry]')")
    assert p.stream.count("帮我把这个文件删掉") == 1


def test_taken_back_and_sent_again_unchanged_it_is_the_same_message(phone):
    mac = computer()
    mac.instead = lambda method, path, body: dict(LOST) if path == "/hub/send" else None
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.send("第二句")
    p.tap("[data-opt-edit]")
    assert p.text == "第二句"
    p.send()
    p.until_sent(2)
    p.tap("[data-opt-edit]")
    p.send("第二句改过")
    first, again, other = p.until_sent(3)
    assert first["client_msg_id"] == again["client_msg_id"] != other["client_msg_id"]


def test_taken_back_and_deleted_it_is_another_message_the_next_time(phone):
    """The computer sends an id only once, and would have said "sent" to the second one without sending it."""
    mac = computer()
    lost = [True]
    mac.instead = lambda m, path, b: dict(LOST) if path == "/hub/send" and lost.pop(0) else None
    for wipe in (True, False):  # deleted, or left in the box while the conversation shows that it had arrived
        lost[:] = [True, False]
        p = phone(mac=mac).load()
        p.go("claude", "m1", "对话甲")
        p.shows("答：甲")
        n = len(p.sent())
        p.send("继续")
        p.until_sent(n + 1)
        p.tap("[data-opt-edit]")
        says(mac, "m1", "继续")
        says(mac, "m1", "写完了" + str(wipe), role="assistant")
        p.js("dpPcRefresh()")
        p.shows("写完了" + str(wipe))
        if wipe:
            p.write("")
        time.sleep(0.8)
        p.send("继续")
        p.until_sent(n + 2)
        first, second = [b["client_msg_id"] for _, b in p.sent()][-2:]
        assert first != second


def test_a_queued_message_without_an_answer_stays_one_message(phone):
    """Put back into the text box it was sent a second time under another id, and the computer had two."""
    mac = computer()
    mac.talks["m1"]["status"] = "running"
    mac.instead = lambda method, path, body: dict(LOST) if path == "/hub/send" else None
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.send("再跑一遍测试")
    p.shows("没收到电脑确认", "重发")
    assert p.text == ""
    p.tap("[data-opt-retry]")
    first, again = p.until_sent(2)
    assert first["client_msg_id"] == again["client_msg_id"] and again["mode"] == "queue"
    mac.talks["m1"]["queued"] = [{"id": "q1", "text": "再跑一遍测试", "attachment_count": 0, "client_msg_id": first["client_msg_id"]}]
    p.until("!document.querySelector('[data-opt-retry]') && document.getElementById('queueBar').innerText.indexOf('再跑一遍测试') >= 0")


def test_a_queued_message_that_surely_did_not_go_is_back_in_the_box(phone):
    mac = computer()
    mac.talks["m1"]["status"] = "running"
    mac.instead = lambda method, path, body: dict(phone_page.OFFLINE) if path == "/hub/send" else None
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.send("第三句")
    p.until("document.getElementById('chatInput').value === '第三句'")


def test_a_quick_double_tap_does_not_stop_what_was_just_sent(phone):
    mac = computer()
    mac.slow = {"/hub/send": 0.3}
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.write("第一条")
    p.js("new Promise(done => { const b = document.getElementById('btnSend'); b.click(); setTimeout(() => { b.click(); setTimeout(done, 300); }, 180); })")
    assert [b["text"] for b in p.until_sent(1)] == ["第一条"] and not p.sent("/hub/stop")
    time.sleep(0.6)
    p.send()  # a tap of its own is meant
    p.until_sent(1, "/hub/stop")


def test_a_new_conversation_for_another_app_is_another_one(phone):
    mac = computer()
    mac.instead = lambda method, path, body: dict(LOST) if path == "/hub/new" else None
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")

    def new():
        p.tap("#btnNew")
        p.js("(() => { const e = document.getElementById('newPrompt'); if (!e.value) e.value = '写个周报'; e.oninput(); })()")
        p.tap("#btnNewSubmit")

    new()
    p.until_sent(1, "/hub/new")
    p.until("!document.getElementById('btnNewSubmit').disabled")
    p.tap("#btnNewSubmit")  # the same once more: the computer must see that it is the same
    p.until_sent(2, "/hub/new")
    p.until("!document.getElementById('btnNewSubmit').disabled")
    p.tap("#btnNewCancel")
    p.tab("codex")
    p.shows("答：码")
    new()
    first, same, other = p.until_sent(3, "/hub/new")
    assert first["client_msg_id"] == same["client_msg_id"] != other["client_msg_id"]
    assert [b["tool"] for b in (first, same, other)] == ["claude", "claude", "codex"]


def test_pictures_come_back_with_a_queued_message(phone):
    mac = computer()
    mac.talks["m1"]["status"] = "running"
    queue = mac.talks["m1"]["queued"] = []

    def answer(method, path, body):
        if path == "/hub/send":
            queue.append({"id": f"q{len(p.sent())}", "text": body["text"], "attachment_count": len(body["attachment_ids"]), "client_msg_id": body["client_msg_id"]})
            return {"ok": True, "queued": True, "queue_id": queue[-1]["id"], "queued_items": list(queue)}
        if path == "/hub/queue/action":
            queue.clear()
            return {"ok": True, "cancelled_text": "看图", "attachment_ids": ["on-the-computer.jpg"], "queued_items": []}

    mac.instead = answer
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.js("window.upMs = 700")
    p.pick("pic1")
    p.send("看图")
    p.tap("[data-qact=edit]")  # still on its way up
    assert (p.text, p.pics) == ("看图", 1)
    p.until_sent(1, "/hub/queue/action")
    p.send()
    assert p.until_sent(2)[1]["attachment_ids"] == ["mac-pic1"]
    p.load()  # the page was closed meanwhile
    p.tap("[data-qact=edit]")
    p.until("document.querySelectorAll('.att-chip').length === 1")
    assert p.text == "看图"
    p.send()
    assert p.until_sent(3)[2]["attachment_ids"] == ["on-the-computer.jpg"]


# ---- the right conversation, on the right computer


def two():
    mac, win = computer(), Computer(claude=[row("claude", "w1", "那台的")], workbuddy=[row("workbuddy", "新对话", "新对话")])
    mac.rows["workbuddy"], mac.talks["新对话"] = [row("workbuddy", "新对话", "新对话")], talk("workbuddy", "新对话", "这台")
    win.talks = {"w1": talk("claude", "那台的", "那台"), "新对话": talk("workbuddy", "新对话", "那台的新对话")}
    return {"mac": mac, "win": win}


def test_the_same_name_on_two_computers_is_two_conversations(phone):
    p = phone(**two()).load()
    p.js("localStorage.setItem('dp_ai_drafts_v1', JSON.stringify({'workbuddy:新对话': '以前写的'}))")
    p.load("workbuddy")
    p.shows("答：这台")
    p.until("document.getElementById('chatInput').value === '以前写的'")  # from before there was more than one
    p.write("只给这台的半句")
    p.pick("pic1")
    p.go("workbuddy", "新对话", "新对话", "win")
    p.shows("答：那台的新对话")
    assert (p.text, p.pics) == ("", 0)
    p.send("给那台的")
    p.until_sent(1)
    assert [(host, b["text"], b["attachment_ids"]) for host, b in p.sent()] == [("win", "给那台的", [])]
    assert p.js("told.setActiveSession.slice(-1)[0]") == ["workbuddy", "新对话", "win"]
    p.go("workbuddy", "新对话", "新对话", "mac")
    p.shows("答：这台")
    assert (p.text, p.pics) == ("只给这台的半句", 1)


def test_a_conversation_that_gets_its_name_is_still_the_one_in_view(phone):
    """The app has to know the new name as well, or it announces an answer that is being read."""
    mac = two()["mac"]
    p = phone(mac=mac).load("workbuddy")
    p.shows("答：这台")
    p.write("半句")
    mac.talks["写提纲"] = {**mac.talks["新对话"], "title": "写提纲"}
    mac.instead = lambda method, path, body: mac._talk("写提纲") if path.startswith("/hub/session?") else None
    p.js("dpPcRefresh()")
    p.until("(told.setActiveSession || []).slice(-1)[0][1] === '写提纲'")
    p.until("document.getElementById('metaTitle').textContent === '写提纲'")
    assert p.text == "半句"


def test_older_messages_that_come_late_leave_no_gap(phone):
    """Coming back, the page shows the last ones it kept and asks for those before them. Meanwhile the newest arrive and take
    their place, and what was asked for no longer reaches up to them."""
    c = two()
    mac, said = c["mac"], c["mac"].talks["m1"]["messages"]

    def work(n):
        for _ in range(n):
            says(mac, "m1", "", role="assistant")
            said[-1].update(steps=[{"tool": "Bash", "summary": "跑一下", "kind": "cmd"}], end=False)

    def paged(method, path, body):
        q = {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}
        if q.get("id") != "m1" or "limit" not in q:
            return None
        before = int(q.get("before_seq", 0))
        part, meta = slice_messages(said, limit=int(q["limit"]), before_seq=before, from_seq=int(q.get("from_seq", 0)))
        time.sleep(0.8 if before else 0.2)
        detail = {**mac._talk("m1"), "messages": part, **meta}
        return detail if path.startswith("/hub/session") else {"ok": True, "sessions": mac.rows["claude"], "active_id": "m1", "detail": detail, "agents": mac.agents}

    mac.instead = paged
    work(40)
    p = phone(**c).load()
    p.go("claude", "m1", "对话甲")
    p.shows("问：甲")
    p.go("claude", "w1", "那台的", "win")
    p.shows("答：那台")
    work(9)
    says(mac, "m1", "中间插的一句")
    work(18)
    p.go("claude", "m1", "对话甲", "mac")
    p.shows("问：甲", "中间插的一句")


def test_one_tap_on_earlier_brings_something_to_read(phone):
    """Hours of work are hundreds of messages in one folded line: thirty more of those looked as if nothing had come."""
    mac = computer()
    said = mac.talks["m1"]["messages"] = [{"seq": 1, "role": "user", "markdown": "最早的一问", "ts_ms": 1}, {"seq": 2, "role": "assistant", "markdown": "最早的一答", "ts_ms": 1, "end": True}]
    says(mac, "m1", "去做一件大事")
    for i in range(150):
        says(mac, "m1", "", role="assistant")
        said[-1].update(steps=[{"tool": "Bash", "summary": f"第 {i} 步", "kind": "cmd"}], end=False)
    says(mac, "m1", "大事做完了", role="assistant")
    for i in range(20):
        says(mac, "m1", f"再问 {i}")
        says(mac, "m1", f"再答 {i}" + "，说得细一点" * 20, role="assistant")

    def paged(method, path, body):
        q = {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}
        if q.get("id") != "m1" or "limit" not in q:
            return None
        part, meta = slice_messages(said, limit=int(q["limit"]), before_seq=int(q.get("before_seq", 0)), from_seq=int(q.get("from_seq", 0)))
        detail = {**mac._talk("m1"), "messages": part, **meta}
        return detail if path.startswith("/hub/session") else {"ok": True, "sessions": mac.rows["claude"], "active_id": "m1", "detail": detail, "agents": mac.agents}

    mac.instead = paged
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("再答 19")
    first = "document.querySelector('#stream .u-bub, #stream .a-body').innerText"
    seen = [p.js(first)]
    while p.js("!!document.getElementById('btnLoadMore')"):
        assert "条" not in p.js("document.getElementById('btnLoadMore').innerText")   # hundreds, most of them folded away: the number only alarmed
        p.js("document.getElementById('btnLoadMore').click()")
        p.until(f"{first} !== {json.dumps(seen[-1])} && !/加载中/.test(document.body.innerText)")
        seen.append(p.js(first))
    assert seen[-1] == "最早的一问" and len(seen) <= 5, seen


def test_the_first_screen_is_filled_each_time_a_conversation_is_opened(phone):
    """Folded, forty messages can be three lines. The second time it was opened it stayed at those."""
    mac = computer()
    said = mac.talks["m1"]["messages"]
    for i in range(12):
        says(mac, "m1", f"再问 {i}")
        says(mac, "m1", f"再答 {i}", role="assistant")
    says(mac, "m1", "去做一件大事")
    for i in range(60):
        says(mac, "m1", "", role="assistant")
        said[-1].update(steps=[{"tool": "Bash", "summary": f"第 {i} 步", "kind": "cmd"}], end=False)
    says(mac, "m1", "大事做完了", role="assistant")

    def paged(method, path, body):
        q = {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}
        if q.get("id") != "m1" or "limit" not in q:
            return None
        part, meta = slice_messages(said, limit=int(q["limit"]), before_seq=int(q.get("before_seq", 0)), from_seq=int(q.get("from_seq", 0)))
        detail = {**mac._talk("m1"), "messages": part, **meta}
        return detail if path.startswith("/hub/session") else {"ok": True, "sessions": mac.rows["claude"], "active_id": "m1", "detail": detail, "agents": mac.agents}

    mac.instead = paged
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    for _ in range(3):
        p.shows("大事做完了")
        p.until("document.getElementById('stream').scrollHeight > document.getElementById('stream').clientHeight + 60 && document.getElementById('stream').innerText.indexOf('再答 11') >= 0")
        p.tab("codex")
        p.until("document.getElementById('stream').innerText.indexOf('大事做完了') < 0")
        p.tab("claude")


def test_details_that_come_late_stay_with_their_conversation(phone):
    mac = computer()
    for sid, w in (("m1", "甲"), ("m2", "乙")):
        mac.talks[sid]["messages"][1]["steps"] = [{"tool": "Bash", "summary": f"跑命令-{w}", "kind": "cmd", "lazy": True}]

    def step(method, path, body):
        if path.startswith("/hub/step"):
            time.sleep(0.8 if "id=m1" in path else 0)
            return {"ok": True, "detail": "x", "output": "甲的输出" if "id=m1" in path else "乙的输出"}

    mac.instead = step
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.tap("[data-fold]")
    p.tap(".tool-card [data-toggle]")
    p.go("claude", "m2", "对话乙")
    p.shows("答：乙")
    time.sleep(1.0)
    assert "甲的输出" not in p.stream
    p.tap("[data-fold]")
    p.tap(".tool-card [data-toggle]")
    p.shows("乙的输出")


def test_a_notification_opens_its_conversation_and_no_other(phone):
    mac = computer()
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.tab("codex")
    p.shows("答：码")
    mac.rows["claude"].insert(0, row("claude", "new9", "刚回复的"))
    mac.talks["new9"] = talk("claude", "刚回复的", "九")
    mac.away = True
    p.go("claude", "new9", "刚回复的")
    p.shows("暂时连不上")
    assert p.title == "刚回复的" and "甲" not in p.stream
    p.send("好，就这么办")
    assert p.text == "好，就这么办" and not p.sent()
    mac.away = False
    p.shows("答：九")
    p.send()
    assert [b["session_id"] for b in p.until_sent(1)] == ["new9"]


def test_a_conversation_the_list_does_not_have_is_asked_for_by_name(phone):
    mac = computer()
    mac.talks["old7"] = talk("claude", "很久以前的", "七")
    p = phone(mac=mac).load()
    p.tab("codex")
    p.shows("答：码")
    p.go("claude", "old7", "很久以前的")
    p.shows("答：七")
    p.tab("codex")
    p.go("claude", "gone", "删掉了的")
    p.shows("打不开这个对话", "未找到会话记录")
    p.tap("#btnNewest")
    p.shows("答：甲")


def test_what_is_written_while_it_loads_is_kept_where_it_belongs(phone):
    mac = computer()
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.write("旧草稿")
    mac.slow = {"/hub/bootstrap": 0.8}
    p.load("claude", forget=True)
    p.until("document.getElementById('chatInput').value === '旧草稿'")
    p.write("旧草稿，又补了一段")
    p.shows("答：甲")
    assert p.text == "旧草稿，又补了一段"
    p.go("claude", "m2", "对话乙")
    p.shows("答：乙")
    assert p.text == ""
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    mac.rows["claude"] = [row("claude", "m2", "对话乙")]  # gone from the list since
    p.load("claude", forget=True)
    p.shows("答：乙")
    assert p.text == ""  # an old draft does not turn up in another conversation


# ---- the computer or the app is not there


def test_what_did_not_go_stays_in_its_conversation(phone):
    """The one looked at last is not among the newest any more. Only what is written while the page loads goes to the one shown."""
    mac = computer()
    mac.instead = lambda m, path, b: {"ok": False, "code": "submit_failed", "error": "没发出去"} if path == "/hub/send" else None
    p = phone(mac=mac).load()
    p.go("claude", "m2", "对话乙")
    p.shows("答：乙")
    p.send("给乙的")
    p.shows("没发出去")
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.send("只给甲的一句话")
    p.shows("没发出去")
    p.write("甲的草稿")
    mac.rows["claude"] = [r for r in mac.rows["claude"] if r["id"] != "m1"]
    mac.slow = {"/hub/bootstrap": 1.0}
    p.load("claude", forget=True)
    p.write("甲的草稿\n加载时打的字")
    p.shows("答：乙")
    p.until("document.getElementById('chatInput').value === '加载时打的字'")
    assert "只给甲的一句话" not in p.stream and "给乙的" in p.stream
    p.go("claude", "m1", "对话甲")
    p.shows("只给甲的一句话")
    assert p.text == "甲的草稿" and "给乙的" not in p.stream


def test_the_dialog_for_a_new_conversation_stays_with_its_app(phone):
    mac = computer()
    mac.away = True
    p = phone(mac=mac).load("claude", forget=True)
    p.shows("暂时连不上")
    p.tap("#btnNew")
    p.js("(() => { const e = document.getElementById('newPrompt'); e.value = '给 Claude 的新任务'; e.oninput(); })()")
    mac.agents = [a for a in OWN if a["tool"] != "claude"]
    mac.rows["claude"] = []
    mac.away = False
    p.shows("没有打开 Claude", seconds=20)
    assert "Claude" in p.js("document.getElementById('newModalTitle').textContent")
    p.asked.clear()
    p.tap("#btnReloadModels")
    p.until("document.getElementById('btnReloadModels').textContent === '刷新'")
    assert [path for _, path, _ in p.asked if path.startswith("/hub/models")] == ["/hub/models?tool=claude&live=1"]
    p.tap("#btnNewSubmit")
    p.until_sent(1, "/hub/new")
    assert p.sent("/hub/new")[0][1]["tool"] == "claude"


def test_a_picture_keeps_its_own_small_one(phone):
    mac = computer()
    mac.talks["m1"]["status"] = "running"
    mac.talks["m1"]["queued"] = [{"id": "q1", "text": "看图", "attachment_count": 1}]

    def answer(method, path, body):
        if path == "/hub/queue/action":
            mac.talks["m1"]["queued"] = []
            return {"ok": True, "cancelled_text": "看图", "attachment_ids": ["old.jpg"]}
        if path == "/hub/send":
            return {"ok": False, "code": "x", "error": "没发出去"}

    mac.instead = answer
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.tap("[data-qact=edit]")
    p.until("document.querySelectorAll('.att-chip').length === 1")
    p.pick("new1")
    small = "[...document.querySelectorAll('.att-chip')].map(c => !!c.querySelector('img')).join()"
    p.until(f"{small} === 'false,true'")
    p.send()
    p.until_sent(1)
    p.until("document.querySelectorAll('.att-chip').length === 2")
    assert p.js(small) == "false,true"


def test_a_picture_that_is_up_is_not_said_to_be_on_its_way_up(phone):
    mac = computer()
    mac.slow = {"/hub/send": 1.5}  # typing it into the app takes longer than the picture did
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.pick("new1")
    p.send("看图")
    p.shows("上传图片中")
    p.until("document.querySelector('.opt-status').textContent === '发送中…'", 1.4)


def test_a_turn_without_a_word_can_be_told_to_go_on(phone):
    mac = computer()
    rows = mac.talks["m1"]["messages"]
    rows += [{"seq": rows[-1]["seq"] + 1, "role": "user", "markdown": "查一下", "ts_ms": 1}, {"seq": rows[-1]["seq"] + 2, "role": "assistant", "markdown": "", "thinking": "想了很多", "ts_ms": 2, "end": True}]
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("一个字没写")
    p.write("别的")
    p.tap("[data-go-on]")
    time.sleep(0.3)
    assert p.sent() == [] and p.text == "别的"
    p.write("")
    p.tap("[data-go-on]")
    p.until_sent(1)
    assert p.sent()[0][1]["text"] == "继续"


def test_a_turn_that_ended_with_an_error_says_why_and_can_go_on(phone):
    mac = computer()
    says(mac, "m1", "画一张图")
    says(mac, "m1", "它连不上自己的服务器，网络断过。网好了回一句「继续」。\nrequest failed: Post", role="error")
    mac.talks["m1"]["status"] = "error"
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("画一张图", "网络断过")
    assert "\n" in p.js("document.querySelector('.err-box').innerText")
    p.tap("[data-go-on]")
    p.until_sent(1)
    assert p.sent()[0][1]["text"] == "继续"


def test_an_empty_page_looks_again_by_itself(phone):
    mac = computer()
    mac.away = True
    p = phone(mac=mac).load()
    p.shows("暂时连不上")
    mac.away = False
    p.shows("答：甲", seconds=7)
    mac.away = True
    p.load("claude", forget=True)
    p.shows("暂时连不上")
    mac.away = False
    p.tap("#btnRefresh")
    p.shows("答：甲", seconds=2)
    mac.away = True
    p.load("claude", forget=True)
    p.shows("暂时连不上")
    mac.away = False
    p.js("dpPcVisible(false); dpPcVisible(true)")
    p.shows("答：甲", seconds=2)


def test_an_app_that_is_not_open_is_not_a_computer_that_is_away(phone):
    c = two()["mac"]
    p = phone(mac=c).load()
    p.go("workbuddy", "新对话", "新对话")
    p.shows("答：这台")
    c.agents = OWN
    not_open = {"ok": False, "code": "app_not_running", "error": "电脑上没有打开这个软件"}

    def closed(method, path, body):
        if "tool=workbuddy" in path:
            return dict(not_open) if "/hub/session?" in path else {"ok": True, "tool": "workbuddy", "trouble": not_open["error"], "agents": OWN, "sessions": [], "active_id": "", "detail": None}

    c.instead = closed
    p.js("dpPcRefresh()")
    p.until("document.getElementById('metaLink').textContent.indexOf('软件没打开') >= 0")
    assert "答：这台" in p.stream  # what was read stays
    p.load("workbuddy", forget=True)
    p.shows("答：甲")  # on to one that is open


def test_an_app_that_is_closed_is_not_offered(phone):
    mac = two()["mac"]
    mac.agents = [{**a, "open": a["tool"] != "codex"} if not a["generic"] else a for a in mac.agents]
    mac.talks["新对话"]["problems"] = [{"part": "send", "label": "发送按钮", "why": "按了发送，字还在输入框里"}]
    mac.talks["c1"].update(messages=[], hint="电脑上没有打开 Codex")
    p = phone(mac=mac).load("workbuddy")
    p.shows("答：这台")
    p.tap("#btnFixGo")
    assert p.js("[...document.querySelectorAll('#appsBox [data-act=fix]')].map(b => b.dataset.tool)") == ["claude", "antigravity"]
    p.tap("#btnAppsClose")
    p.tab("codex")
    p.shows("电脑上没有打开 Codex")
    assert "直接在下方输入" not in p.stream and p.js("document.getElementById('chatInput').placeholder") == "电脑上没有打开 Codex"


# ---- what is on the screen


@pytest.mark.parametrize("skin", ["swiss", "aurora"])
def test_finished_work_is_one_line_and_the_last_answer(phone, skin):
    mac = computer()
    steps = [{"tool": "Bash", "summary": f"步骤{i}", "kind": "cmd", "lazy": True} for i in range(3)]
    now = int(time.time() * 1000)
    said = [("user", "改一下登录页", []), ("assistant", "我先看看。", steps), ("assistant", "找到了，写死在样式里。", steps), ("assistant", "登录页改好了。", steps)]
    mac.talks["m1"]["messages"] = [{"seq": i + 1, "role": r, "markdown": w, "steps": s, "ts_ms": now + i * 1000} for i, (r, w, s) in enumerate(said)]
    p = phone(skin=skin, mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("登录页改好了。")
    assert "我先看看" not in p.stream and "做了 9 步" in p.stream and "步骤1" not in p.stream
    p.tap("[data-fold]")
    p.shows("我先看看。", "找到了")
    p.tap("[data-fold]")
    p.until("document.getElementById('stream').innerText.indexOf('找到了') < 0")


def test_what_an_answer_contains_is_only_text(phone):
    mac = computer()
    bad = ["<img src=x onerror=window.ran=1>", "`<svg onload=window.ran=2>`", '```"><img src=x onerror=window.ran=3>\ncode\n```', "| <img src=x onerror=window.ran=4> | b |\n|---|---|\n| 1 | 2 |", "[a](javascript:window.ran=5)", '[a](https://x"onfocus=window.ran=7/autofocus) https://y"onfocus=window.ran=8/autofocus', "\0B9\0 \1C9\1"]
    says(mac, "m1", *bad, role="assistant")
    mac.talks["m1"]["messages"][-1]["steps"] = [{"tool": "Edit", "summary": "a", "kind": "diff", "added": "<img src=x onerror=window.ran=6>", "removed": 1, "diff": "+a"}]
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("B9")
    time.sleep(0.3)
    assert p.js("window.ran || 0") == 0 and p.js("document.querySelectorAll('#stream img, #stream script').length") == 0


@pytest.mark.parametrize("size", [(780, 360), (360, 380), (780, 170), (320, 568), (412, 892)])
def test_the_send_button_can_always_be_reached(phone, size):
    mac = computer()
    mac.talks["m1"].update(
        status="waiting_user",
        queued=[{"id": f"q{i}", "text": "排着的一条" * 6, "attachment_count": 1} for i in range(3)],
        actions=[{"label": n, "kind": "confirm"} for n in ("Allow", "Allow for this session", "Deny")],
    )
    says(mac, "m1", *["很长的回答。" * 60] * 4, role="assistant")
    p = phone(size=size, mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.until("document.getElementById('queueBar').innerText.indexOf('Deny') >= 0")
    p.pick("pic1")
    p.write("一行\n两行\n三行\n四行")
    time.sleep(0.2)  # the text box has grown, and the conversation has moved up with it
    p.js("document.getElementById('stream').scrollTop = 0")
    p.until("document.getElementById('btnToBottom').classList.contains('on')")
    time.sleep(0.2)
    box = json.loads(p.js("""(() => { const at = id => { const r = document.getElementById(id).getBoundingClientRect(); return {top: r.top, bottom: r.bottom}; };
      const b = document.getElementById('btnSend').getBoundingClientRect(), hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
      return JSON.stringify({send: at('btnSend'), bar: at('queueBar'), down: at('btnToBottom'), hit: hit && hit.closest('#btnSend') ? 1 : 0, wide: document.documentElement.scrollWidth - innerWidth}); })()"""))
    assert box["hit"] == 1 and box["send"]["bottom"] <= size[1] and box["wide"] <= 0, box
    assert box["down"]["bottom"] <= box["bar"]["top"], box  # "back to the newest" is not on top of the buttons


# ---- what was found going through it on a real phone


def test_two_messages_the_app_handed_on_as_one_are_there_once_each(phone):
    """Claude takes what comes in while it works and gives it to the model as one message. The second one stayed below it
    as a bubble of its own, "sent"."""
    mac = computer()
    mac.talks["m1"].update(status="running", joins=True)
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    for words in ("丙", "只回复一个字：丁", "继续", "继续"):
        p.send(words)
        p.shows(words)
    p.until_sent(4)
    says(mac, "m1", "丙\n\n只回复一个字：丁\n\n继续")
    p.js("dpPcRefresh()")
    p.until("document.getElementById('stream').innerText.split('只回复一个字：丁').length === 2")
    assert [p.stream.count(w) for w in ("丙", "只回复一个字：丁", "继续")] == [1, 1, 2]
    says(mac, "m1", "继续")
    p.js("dpPcRefresh()")
    p.until("document.getElementById('stream').innerText.indexOf('已送到') < 0")
    assert p.stream.count("继续") == 2


def test_the_page_stays_at_the_end_in_every_frame(phone):
    """It was moved there a moment after the new words were in: for one frame it showed another place, and the button to go
    back to the newest."""
    mac = computer()
    long = "\n\n".join(f"第 {i} 段，" + "说明文字" * 30 for i in range(12))
    says(mac, "m1", long, role="assistant")
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("第 11 段")
    p.js("""new Promise(r => setTimeout(r, 200)).then(() => {
        window.gaps = []; const s = document.getElementById('stream');
        (function look() { gaps.push(s.scrollHeight - s.scrollTop - s.clientHeight); requestAnimationFrame(look); })(); })""")
    p.send("再来一段")
    p.shows("再来一段")
    says(mac, "m1", "再来一段")
    says(mac, "m1", long.replace("说明", "补充"), role="assistant")
    p.js("dpPcRefresh()")
    p.shows("补充文字")
    p.go("codex", "c1", "代码")
    p.shows("答：码")
    p.go("claude", "m1", "对话甲")
    p.shows("补充文字")
    time.sleep(0.3)
    assert p.js("gaps.length") > 5 and p.js("Math.max(...gaps)") < 3


def test_a_keyboard_that_was_put_away_stays_away(phone):
    p = phone(mac=computer()).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.js("document.getElementById('chatInput').focus(); dpPcIme(true)")
    assert p.js("document.activeElement.id") == "chatInput"
    p.js("dpPcIme(false)")
    assert p.js("document.activeElement.id") != "chatInput"


def new_chat(p, words=None):
    p.tap("#btnNew")
    p.until("document.getElementById('newModal').classList.contains('on')")
    if words is not None:
        p.js(f"(() => {{ const e = document.getElementById('newPrompt'); e.value = {json.dumps(words)}; e.oninput(); }})()")
    return p.js("document.getElementById('newPrompt').value")


def test_a_new_conversation_shows_what_was_said_at_once_and_forgets_it_in_the_dialog(phone):
    """What had been sent stood in the dialog the next time, also in the one for another app: one tap from being sent twice."""
    mac = computer()

    def made(method, path, body):
        if path == "/hub/new":
            mac.talks["m3"] = {**talk("claude", "写个周报", "x", status="running"), "messages": [{"seq": 1, "role": "user", "markdown": "写个周报", "ts_ms": int(time.time() * 1000)}]}
            mac.slow["/hub/session"] = 1.5
            return {"ok": True, "session_id": "m3"}

    mac.instead = made
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    new_chat(p, "写个周报")
    p.tap("#btnNewSubmit")
    p.until("document.getElementById('stream').innerText.indexOf('写个周报') >= 0 && document.getElementById('stream').innerText.indexOf('答：甲') < 0", 1.2)
    p.until("document.getElementById('metaTitle').textContent === '写个周报'")
    p.until("document.getElementById('stream').innerText.indexOf('已送到') < 0")
    assert p.stream.count("写个周报") == 1
    p.js("window.dispatchEvent(new Event('pagehide'))")  # leaving the App keeps what stands in the dialog
    assert new_chat(p) == ""
    new_chat(p, "只写了一半")
    p.tap("#btnNewCancel")
    p.tab("codex")
    p.shows("答：码")
    assert new_chat(p) == ""
    p.tap("#btnNewCancel")
    p.tab("claude")
    p.shows("答：甲")
    assert new_chat(p) == "只写了一半"


def test_models_are_offered_where_there_are_any_and_kept_for_each_computer(phone):
    here, there = computer(), computer(workbuddy=[row("workbuddy", "w1", "对话")])
    there.talks["w1"] = talk("workbuddy", "对话", "乙")
    listed = {"ok": True, "current_model": "claude-opus-5-6", "models": ["claude-opus-5-6", "claude-sonnet-5-6[1m]", "Haiku 5.5"]}
    for c in (here, there):
        c.instead = lambda method, path, body: dict(listed) if path.startswith("/hub/models?tool=claude") else ({"ok": True, "current_model": "", "models": []} if path.startswith("/hub/models") else None)
    p = phone(mac=here, win=there).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    new_chat(p, "在吗")
    p.until("document.getElementById('newModel').options.length === 4")
    names = p.js("[...document.getElementById('newModel').options].map(o => o.text)")
    assert names == ["跟随电脑当前（Opus 5.6）", "Opus 5.6（当前）", "Sonnet 5.6 1M", "Haiku 5.5"]
    p.js("document.getElementById('newModel').value = 'claude-sonnet-5-6[1m]'")
    p.tap("#btnNewSubmit")
    assert p.until_sent(1, "/hub/new")[0]["model"] == "claude-sonnet-5-6[1m]"
    p.go("claude", "m1", "对话甲", "win")
    p.until("document.getElementById('metaLink').textContent.indexOf('WIN') >= 0")
    new_chat(p)
    p.until("document.getElementById('newModel').options.length === 4")
    assert p.js("document.getElementById('newModel').value") == ""  # chosen on the other computer
    p.tap("#btnNewCancel")
    p.tab("workbuddy")
    p.shows("答：乙")
    p.js("document.getElementById('toast').textContent = ''")
    new_chat(p)
    p.until("window.told && document.getElementById('newModelWrap').style.display === 'none'")
    time.sleep(0.4)
    assert p.toast == "" and [path for host, path, _ in p.asked if path.startswith("/hub/models?tool=workbuddy")] == ["/hub/models?tool=workbuddy&live=1"]
    p.tap("#btnNewCancel")
    new_chat(p)
    time.sleep(0.4)
    assert [path for host, path, _ in p.asked if path.startswith("/hub/models?tool=workbuddy")][1:] == ["/hub/models?tool=workbuddy"]


def test_live_control_says_so_where_it_is_not_installed(phone):
    mac = computer()
    state = {"ok": True, "ready": False, "why": "这台电脑还没装「整屏实时控制」。"}
    mac.instead = lambda method, path, body: dict(state) if path == "/hub/remote" else None
    p = phone(mac=mac).load()
    p.go("claude", "m1", "对话甲")
    p.shows("答：甲")
    p.tap("#btnPeekHandle")
    p.tap("#btnFullDesk")
    p.until("document.getElementById('appsModal').classList.contains('on')")
    assert "还没装" in p.js("document.getElementById('appsBox').innerText") and not p.js("told.openRemote")
    p.js("document.getElementById('btnAppsClose').click()")
    state.update(ready=True)
    p.js("document.getElementById('btnFullDesk').click()")
    p.until("(told.openRemote || []).length === 1")
    mac.instead = lambda method, path, body: {"ok": False, "error": "unknown route: /hub/remote"} if path == "/hub/remote" else None
    p.js("document.getElementById('btnFullDesk').click()")
    p.until("told.openRemote.length === 2")  # an older program over there: as before
