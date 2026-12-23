"""Never lose, repeat, or misdirect a message sent from the phone."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import threading
import time
import types
import urllib.error

import pytest

from daily_pilot.hub import ax_bridge, codex_queue, focus
from daily_pilot.hub.adapters.antigravity import AntigravityAdapter
from daily_pilot.hub.adapters.claude import ClaudeAdapter
from daily_pilot.hub.adapters.codex import CodexAdapter
from daily_pilot.hub.adapters.gemini import GeminiAdapter
from daily_pilot.hub.claude_log import ClaudeLog
from daily_pilot.hub.records import new_lines
from daily_pilot.hub.server import HubService


class Fake:
    """Answers each send with the next result in `plan` (the last one repeats)."""

    def __init__(self, *plan, busy=False, stop=None):
        self.plan = list(plan) or [{"ok": True}]
        self.busy = busy
        self.stop = stop or {"ok": True}
        self.sent: list[str] = []
        self.stopped: list[str] = []
        self.gate: threading.Event | None = None

    def list_sessions(self, limit):
        return []

    def is_busy(self, session_id):
        return self.busy

    def send_message(self, session_id, text, title="", force_clear=False, attachments=None, client_id=""):
        if self.gate:
            self.gate.wait(5)
        self.sent.append(text)
        res = self.plan.pop(0) if len(self.plan) > 1 else self.plan[0]
        if isinstance(res, Exception):
            raise res
        return dict(res)

    def stop_session(self, session_id, title=""):
        self.stopped.append(session_id)
        return dict(self.stop)


def msg(text, sid="s1", **kw):
    return {"tool": "codex", "session_id": sid, "text": text, **kw}


def until(cond, wait=6.0):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.03)
    return False


@pytest.fixture
def hub(tmp_path):
    made = []

    def make(fake, **kw):
        svc = HubService(adapters={"codex": fake}, queue_path=tmp_path / "q.json", **kw)
        made.append(svc)
        return svc

    yield make
    for s in made:
        s.stop_worker()


# ---- not twice


def test_repeated_request_sends_once(hub):
    fake = Fake()
    svc = hub(fake)
    a = svc.send_message(msg("你好", client_msg_id="m1"))
    b = svc.send_message(msg("你好", client_msg_id="m1"))
    assert a["ok"] and b["ok"] and fake.sent == ["你好"]
    svc.send_message(msg("你好", client_msg_id="m2"))
    assert fake.sent == ["你好", "你好"]


def test_repeat_while_the_first_is_still_running_waits_for_it(hub):
    fake = Fake()
    fake.gate = threading.Event()
    svc = hub(fake)
    out = []
    ts = [threading.Thread(target=lambda: out.append(svc.send_message(msg("一次", client_msg_id="m1")))) for _ in range(2)]
    [t.start() for t in ts]
    time.sleep(0.2)
    fake.gate.set()
    [t.join(5) for t in ts]
    assert [r["ok"] for r in out] == [True, True] and fake.sent == ["一次"]


def test_a_send_that_certainly_failed_may_be_repeated(hub):
    fake = Fake({"ok": False, "code": "app_not_running"}, {"ok": True})
    svc = hub(fake)
    assert not svc.send_message(msg("a", client_msg_id="m1"))["ok"]
    assert svc.send_message(msg("a", client_msg_id="m1"))["ok"]


@pytest.mark.parametrize("answer", [{"ok": False, "code": "ax_timeout"}, RuntimeError("boom")])
def test_a_send_cut_off_half_way_is_never_repeated_by_itself(hub, answer):
    fake = Fake(answer)
    svc = hub(fake)
    assert svc.send_message(msg("a", client_msg_id="m1"))["code"] == "submit_unconfirmed"
    svc.send_message(msg("a", client_msg_id="m1"))
    assert fake.sent == ["a"]
    svc.send_message(msg("b", mode="queue"))
    svc.start_worker()
    assert until(lambda: fake.sent == ["a", "b"])
    time.sleep(2.0)
    assert fake.sent == ["a", "b"]
    assert "先看一眼" in svc.list_queued("codex", "s1")[0]["held"]


def test_the_conversation_itself_settles_a_lost_answer(hub):
    fake = Fake({"ok": False, "code": "ax_timeout"})
    fake.was_delivered = lambda sid, text, cid, since: text in fake.sent
    svc = hub(fake)
    assert svc.send_message(msg("到了"))["transport"] == "confirmed_by_record"


def test_a_queued_message_can_be_told_by_its_id_and_sent_again_once_taken_back(hub):
    fake = Fake(busy=True)
    svc = hub(fake)
    body = msg("排着", client_msg_id="c1", mode="queue")
    svc.send_message(body)  # say the answer got lost: the phone sees in the queue that it is there
    [waiting] = svc.list_queued("codex", "s1")
    assert (waiting["client_msg_id"], svc.send_message(body)["queue_id"]) == ("c1", waiting["id"])
    assert len(svc.list_queued("codex", "s1")) == 1
    assert svc.queue_action({"tool": "codex", "session_id": "s1", "queue_id": waiting["id"], "action": "cancel"})["ok"]
    svc.send_message(body)  # not "already there" any more
    assert [q["text"] for q in svc.list_queued("codex", "s1")] == ["排着"]


def test_an_app_nobody_has_opened_is_named_as_such(hub):
    svc = hub(Fake())
    assert svc.read_session("workbuddy", "x")["code"] == "app_not_running"


def test_adapter_type_error_is_not_answered_with_a_second_call(hub):
    fake = Fake(TypeError("inside the adapter"))
    assert not hub(fake).send_message(msg("x"))["ok"]
    assert fake.sent == ["x"]


# ---- not lost


@pytest.mark.parametrize("code", sorted(focus.HOLD_REASONS))
def test_message_that_cannot_go_now_is_queued_with_the_reason(hub, code):
    svc = hub(Fake({"ok": False, "code": code}))
    res = svc.send_message(msg("等等"))
    assert res["ok"] and res["queued"] and res["held"] == focus.HOLD_REASONS[code]
    assert svc.list_queued("codex", "s1")[0]["held"] == focus.HOLD_REASONS[code]


def test_queue_survives_a_restart(hub):
    first = hub(Fake(busy=True))
    first.send_message(msg("重启前", mode="queue"))
    fake = Fake()
    second = hub(fake)
    second.start_worker()
    assert until(lambda: fake.sent == ["重启前"] and not second.queued_count("codex", "s1"))
    assert json.loads(second._queue_path.read_text(encoding="utf-8")) == []
    if os.name == "posix":
        assert second._queue_path.stat().st_mode & 0o777 == 0o600


def test_restart_in_the_middle_of_a_send_does_not_send_again(hub, tmp_path):
    svc = hub(Fake(busy=True))
    svc.send_message(msg("半路", mode="queue"))
    rows = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
    rows[0].update(state="sending", tried_ms=1)
    (tmp_path / "q.json").write_text(json.dumps(rows), encoding="utf-8")

    unsure = Fake()
    svc2 = hub(unsure)
    svc2._load_queue()
    assert "中断" in svc2.list_queued("codex", "s1")[0]["held"] and not svc2._next_due()

    (tmp_path / "q.json").write_text(json.dumps(rows), encoding="utf-8")
    arrived = Fake()
    arrived.was_delivered = lambda *a: True
    svc3 = hub(arrived)
    svc3._load_queue()
    assert svc3.queued_count("codex", "s1") == 0


def test_very_old_message_waits_for_a_word(hub, tmp_path):
    svc = hub(Fake(busy=True))
    svc.send_message(msg("昨天的", mode="queue"))
    rows = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
    rows[0]["queued_at"] -= 13 * 3600 * 1000
    (tmp_path / "q.json").write_text(json.dumps(rows), encoding="utf-8")
    fake = Fake()
    svc2 = hub(fake)
    svc2._load_queue()
    qid = svc2.list_queued("codex", "s1")[0]["id"]
    assert not svc2._next_due()
    assert svc2.queue_action({"queue_id": qid, "action": "send_now"})["ok"] and fake.sent == ["昨天的"]


def test_order_is_kept_and_a_stuck_message_does_not_block_the_rest(hub):
    fake = Fake({"ok": False, "code": "session_not_in_app", "error": "不在桌面版里"}, {"ok": True})
    svc = hub(fake)
    svc.send_message(msg("一", mode="queue"))
    assert svc.send_message(msg("二"))["queued"]  # would overtake "一" otherwise
    svc.start_worker()
    assert until(lambda: fake.sent == ["一", "二"] and svc.queued_count("codex", "s1") == 1)
    assert svc.list_queued("codex", "s1")[0]["held"] == "不在桌面版里"
    assert not svc.send_message(msg("三")).get("queued")


def test_what_was_left_from_yesterday_does_not_go_along(hub):
    no = {"ok": False, "code": "signed_out", "error": "停在登录页"}
    fake = Fake(no, no, no, *[{"ok": True}] * 3)
    svc = hub(fake)
    for t in ("昨天的", "刚才的", "这条"):
        svc.send_message(msg(t, mode="queue"))
    svc.start_worker()
    assert until(lambda: len([q for q in svc.list_queued("codex", "s1") if q["held"]]) == 3)
    svc._queue[0]["queued_at"] -= 20 * 3600 * 1000
    assert svc.queue_action({"queue_id": svc.list_queued("codex", "s1")[2]["id"], "action": "send_now"})["ok"]
    assert until(lambda: fake.sent[3:] == ["这条", "刚才的"])
    assert [q["text"] for q in svc.list_queued("codex", "s1")] == ["昨天的"]


def test_failed_send_now_keeps_the_message(hub):
    svc = hub(Fake({"ok": False, "code": "app_not_running", "error": "没开"}))
    qid = svc.send_message(msg("别丢", mode="queue"))["queue_id"]
    res = svc.queue_action({"queue_id": qid, "action": "send_now"})
    assert not res["ok"] and res["queued_count"] == 1


def test_message_on_its_way_cannot_be_taken_back(hub):
    fake = Fake()
    fake.gate = threading.Event()
    svc = hub(fake)
    qid = svc.send_message(msg("路上", mode="queue"))["queue_id"]
    svc.start_worker()
    assert until(lambda: svc.list_queued("codex", "s1") and svc.list_queued("codex", "s1")[0]["sending"])
    assert svc.queue_action({"queue_id": qid, "action": "cancel"})["code"] == "sending"
    fake.gate.set()
    assert until(lambda: not svc.queued_count("codex", "s1"))
    assert fake.sent == ["路上"]


# ---- interrupting


def test_interrupt_does_not_send_into_a_turn_that_keeps_running(hub, monkeypatch):
    monkeypatch.setattr(HubService, "_wait_until_idle", lambda self, a, s, max_wait_s=0: False)
    fake = Fake(busy=True)
    res = hub(fake).send_message(msg("打断", mode="interrupt"))
    assert res["code"] == "still_running" and fake.sent == []


def test_interrupt_while_the_screen_is_taken_waits_in_the_queue(hub):
    fake = Fake(busy=True, stop={"ok": False, "code": "user_active"})
    svc = hub(fake)
    res = svc.send_message(msg("打断", mode="interrupt"))
    assert res["ok"] and res["queued"] and fake.sent == [] and svc.queued_count("codex", "s1") == 1
    assert "再点一次" in svc.stop_session({"tool": "codex", "session_id": "s1"})["error"]


def test_send_now_tapped_twice_stops_and_sends_once(hub):
    fake = Fake(busy=True)
    held = threading.Event()

    def stop(session_id, title=""):
        fake.stopped.append(session_id)
        held.wait(5)
        fake.busy = False
        return {"ok": True}

    fake.stop_session = stop
    svc = hub(fake)
    qid = svc.send_message(msg("就一次", mode="queue"))["queue_id"]
    out = []
    first = threading.Thread(target=lambda: out.append(svc.queue_action({"queue_id": qid, "action": "send_now"})))
    first.start()
    assert until(lambda: fake.stopped)
    assert svc.queue_action({"queue_id": qid, "action": "send_now"})["on_its_way"]
    held.set()
    first.join(5)
    assert out[0]["ok"] and out[0]["interrupted"] and fake.stopped == ["s1"] and fake.sent == ["就一次"]


def test_an_app_that_reads_along_is_not_stopped_unless_asked(hub):
    fake = Fake(busy=True)
    fake.joins_running_turn = True
    svc = hub(fake)
    qid = svc.send_message(msg("插一句", mode="queue"))["queue_id"]
    res = svc.queue_action({"queue_id": qid, "action": "send_now"})
    assert res["ok"] and not res["interrupted"] and fake.stopped == [] and fake.sent == ["插一句"]

    fake.stop_session = lambda sid, title="": fake.stopped.append(sid) or setattr(fake, "busy", False) or {"ok": True}
    qid = svc.send_message(msg("别做了", mode="queue"))["queue_id"]
    assert svc.queue_action({"queue_id": qid, "action": "send_now", "interrupt": True})["interrupted"]
    assert fake.stopped == ["s1"] and fake.sent == ["插一句", "别做了"]


def test_queued_message_joins_a_running_turn_unless_it_should_wait(hub):
    fake = Fake(busy=True)
    fake.joins_running_turn = True
    svc = hub(fake)
    svc.start_worker()
    svc.send_message(msg("做完再看", sid="s2", mode="queue", after_turn=True))
    svc.send_message(msg("现在看", mode="queue"))
    assert until(lambda: fake.sent == ["现在看"])
    time.sleep(1.2)
    assert fake.sent == ["现在看"] and svc.queued_count("codex", "s2") == 1
    fake.busy = False
    assert until(lambda: fake.sent == ["现在看", "做完再看"]) and fake.stopped == []


def test_second_stop_right_after_the_first_is_not_pressed(hub):
    fake = Fake(busy=True, stop={"ok": True, "withdrawn": "还没答的话"})
    svc = hub(fake)
    assert svc.stop_session({"tool": "codex", "session_id": "s1"})["withdrawn"] == "还没答的话"
    # The app has started its own queued message by now; only the first answer gives the text back.
    assert svc.stop_session({"tool": "codex", "session_id": "s1"}) == {"ok": True}
    svc.stop_session({"tool": "codex", "session_id": "s2"})
    assert fake.stopped == ["s1", "s2"]


def test_message_the_app_took_back_goes_along_with_the_next(hub):
    fake = Fake(busy=True)
    fake.stop_session = lambda sid, title="": setattr(fake, "busy", False) or {"ok": True, "withdrawn": "先查一下"}
    svc = hub(fake)
    qid = svc.send_message(msg("再改一下", mode="queue"))["queue_id"]
    assert svc.queue_action({"queue_id": qid, "action": "send_now"})["ok"]
    assert fake.sent == ["先查一下\n\n再改一下"]


def test_send_now_that_cannot_stop_goes_back_to_waiting(hub):
    fake = Fake(busy=True, stop={"ok": False, "code": "user_active", "error": "有人在用"})
    svc = hub(fake)
    qid = svc.send_message(msg("等会儿", mode="queue"))["queue_id"]
    res = svc.queue_action({"queue_id": qid, "action": "send_now"})
    assert not res["ok"] and res["queued_count"] == 1 and not res["queued_items"][0]["sending"]
    fake.busy = False
    svc.start_worker()
    assert until(lambda: fake.sent == ["等会儿"])


def test_actions_are_recorded_without_their_content(hub, tmp_path):
    svc = hub(Fake())
    for sid in ("01234567-89ab-cdef-0123-456789abcdef", "离婚协议怎么写"):  # an app without ids: its title is all there is
        body = msg("私密的话", sid=sid, mode="queue")
        svc.note("send", body, svc.send_message(body), time.monotonic())
    raw = (tmp_path / "hub_actions.jsonl").read_text(encoding="utf-8")
    row, titled = map(json.loads, raw.splitlines())
    assert row["do"] == "send" and row["session"] == "01234567-89ab" and row["chars"] == 4 and row["queued"]
    assert titled["session"].startswith("#") and "私密" not in raw and "离婚" not in raw


# ---- waiting inside the desktop app


def _app_line(what, ago=0):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago)) + " [info] " + what + "\n"


def _handed(where, text, how, ago=0):
    n = len(text.encode("utf-16-le")) // 2
    return _app_line(f"LocalSessions.sendMessage: sessionId={where}, messageLength={n}, imageCount=0, toolStates=0, priority={how}", ago)


def test_app_log_follows_what_is_still_unread(tmp_path):
    path = tmp_path / "main.log"
    log = ClaudeLog([tmp_path / "missing.log", path])
    assert log.waiting("local_a") == []

    def add(*lines):
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(lines))
        return [(r["size"], r["how"]) for r in log.waiting("local_a")]

    assert add(_handed("local_a", "一", "(default)"), _handed("local_a", "插话", "next"), _handed("local_b", "别处", "next")) == [(2, "next")]
    assert add(_handed("local_a", "等会儿", "later"), _handed("local_a", "再等会儿", "later")) == [(2, "next"), (3, "later"), (4, "later")]
    assert add(_app_line("[LocalSessionManager] flushed held steers (1 steer(s)) for local_a")) == [(3, "later"), (4, "later")]
    assert add(_app_line("LocalSessions.promoteQueuedMessage: sessionId=local_a, uuid=x")) == [(3, "next"), (4, "later")]
    assert add(_app_line("[LocalSessionManager] drained 1 deferred send(s) as 1 message(s) for local_a")) == []
    assert add(_handed("local_a", "删掉", "later"), _app_line("LocalSessions.cancelQueuedMessage: sessionId=local_a, uuid=y")) == []
    assert add(_handed("local_a", "一条", "later"), _handed("local_a", "两条了", "later"),
               _app_line("[LocalSessionManager] drained 2 deferred send(s) as 1 message(s) (2 merged into 1) for local_a")) == []
    # Which of several was taken out: ours is known, somebody else's is settled by the list in the window.
    add(_handed("local_a", "一一", "later", ago=3), _handed("local_a", "二二二", "later", ago=2), _handed("local_a", "三三三三", "later", ago=1))
    log.acting_on("local_a", *[(r["at_ms"], r["size"]) for r in log.waiting("local_a") if r["size"] == 2][0])
    assert add(_app_line("LocalSessions.cancelQueuedMessage: sessionId=local_a, uuid=z")) == [(3, "later"), (4, "later")] and not log.unsure("local_a")
    add(_app_line("LocalSessions.cancelQueuedMessage: sessionId=local_a, uuid=z"), _handed("local_a", "五五五五五", "later"))
    assert log.unsure("local_a")
    assert [r["size"] for r in log.settle("local_a", [5, 3])] == [5, 3] and not log.unsure("local_a")
    assert log.settle("local_a", []) == [] == log.waiting("local_a")
    # Half a line is read when the rest arrives, and a new file starts from the beginning.
    whole = _handed("local_a", "断开的", "later")
    assert add(whole[:40]) == [] and add(whole[40:]) == [(3, "later")]
    path.unlink()
    assert add(_app_line("Loaded 3 persisted sessions from here")) == []
    assert log.waiting("local_b") == []


def test_messages_the_model_has_not_read_are_shown(tmp_path, monkeypatch):
    log = tmp_path / "main.log"
    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[], app_logs=[log])
    ad._load_registry = lambda: {"cli-1": {"app_session": "local_one", "title": "甲", "cwd": "", "model": "", "mode": ""}}
    looked = []
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Darwin")
    monkeypatch.setattr(ax_bridge, "claude_status", lambda ttl=0: {"ok": True, "generating": True, "activeSession": "local_one"})

    def window(session_id, title="", do="", text=""):
        looked.append((do, text))
        return {"ok": True, "waiting": ["电脑上 打的"]}

    monkeypatch.setattr(ax_bridge, "claude_waiting", window)

    def send(**kw):
        with open(log, "a", encoding="utf-8") as f:
            f.write(_handed("local_one", kw["text"], "next"))
        return {"ok": True}

    monkeypatch.setattr(ax_bridge, "claude_send", send)
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    (tmp_path / "p").mkdir()
    record = tmp_path / "p" / "cli-1.jsonl"
    record.write_text(json.dumps({"type": "user", "timestamp": now, "message": {"role": "user", "content": "先做这个"}}) + "\n", encoding="utf-8")
    assert ad.send_message("cli-1", "手机插一句")["ok"]
    rows = ad.read_session("cli-1")["waiting"]
    assert [(r["text"], r["next"], r["acts"]) for r in rows] == [("手机插一句", True, [])] and looked == []

    with open(log, "a", encoding="utf-8") as f:
        f.write(_handed("local_one", "电脑上\n打的", "later"))
    assert ad.read_session("cli-1")["waiting"][1]["text"] == ""  # not known yet; the window is read meanwhile
    assert until(lambda: ad.read_session("cli-1")["waiting"][1]["text"] == "电脑上 打的") and looked == [("", "")]
    later = ad.read_session("cli-1")["waiting"][1]
    assert ad.waiting_action("cli-1", later["id"], "cancel")["cancelled_text"] == "电脑上 打的" and looked[-1] == ("remove", "电脑上 打的")
    assert ad.waiting_action("cli-1", "app:1-2", "send_now")["code"] == "queue_item_not_found"

    # Once the model has it, it is in the record and no longer waiting.
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "attachment", "timestamp": now, "attachment": {"type": "queued_command", "prompt": "手机插一句"}}) + "\n")
    assert [r["text"] for r in ad.read_session("cli-1")["waiting"]] == ["电脑上 打的"]

    # Nor does it come back when the same turn goes on for long afterwards.
    with open(record, "a", encoding="utf-8") as f:
        for i in range(90):
            f.write(json.dumps({"type": "assistant", "timestamp": now, "message": {"id": f"m{i}", "role": "assistant", "content": [{"type": "text", "text": f"第 {i} 步"}]}}) + "\n")
    got = ad.read_session("cli-1")
    assert got["total_messages"] > 60 and [r["text"] for r in got["waiting"]] == ["电脑上 打的"]


def test_codex_queue_is_shown_and_can_be_taken_back(tmp_path, monkeypatch):
    con = sqlite3.connect(tmp_path / "queue_1.sqlite")
    con.execute("CREATE TABLE queued_items (id TEXT, thread_id TEXT, payload_json TEXT, queue_order INTEGER, created_at_ms INTEGER)")
    body = {"UserInput": {"content": [{"type": "text", "text": "排在 Codex 里"}, {"type": "localImage", "path": "/x.png"}]}}
    con.execute("INSERT INTO queued_items VALUES ('q1', 't1', ?, 0, 5)", (json.dumps(body),))
    con.execute("INSERT INTO queued_items VALUES ('q2', 't2', 'broken', 0, 6)")
    con.commit()
    con.close()
    assert codex_queue.pending(tmp_path, "t1") == [{"id": "q1", "text": "排在 Codex 里", "images": 1, "at_ms": 5}]
    assert codex_queue.pending(tmp_path, "t2")[0]["text"] == "" and codex_queue.pending(tmp_path / "none", "t1") == []
    ad = CodexAdapter.__new__(CodexAdapter)
    ad.codex_home = tmp_path
    monkeypatch.setattr(codex_queue, "delete", lambda home, tid, qid: (tid, qid) == ("t1", "q1"))
    assert ad.waiting_action("t1", "app:q1", "cancel") == {"ok": True, "cancelled_text": "排在 Codex 里"}
    assert ad.waiting_action("t1", "app:gone", "cancel")["code"] == "queue_item_not_found"


def test_queue_action_reaches_the_app(hub):
    fake = Fake()
    fake.waiting_action = lambda sid, wid, action: {"ok": True, "cancelled_text": f"{sid} {wid}"}
    svc = hub(fake)
    res = svc.queue_action({"tool": "codex", "session_id": "s1", "queue_id": "app:1-2", "action": "cancel"})
    assert res == {"ok": True, "cancelled_text": "s1 app:1-2", "action": "cancel"}


# ---- is it still at it, and what was an answer


def _record(tmp_path, log_lines="", app="local_one"):
    """A Claude conversation written line by line: say(kind, text, ...) -> what the phone gets."""
    log = tmp_path / "main.log"
    log.write_text(log_lines, encoding="utf-8")
    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[], app_logs=[log])
    ad._load_registry = lambda: {"cli-1": {"app_session": app, "title": "甲", "cwd": "", "model": "", "mode": ""}}
    (tmp_path / "p").mkdir()
    path = tmp_path / "p" / "cli-1.jsonl"
    path.touch()

    def say(kind, text="", stop="end_turn", ago=0.0, **more):
        at = time.time() - ago
        row = {"type": kind, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.", time.gmtime(at)) + f"{int(at % 1 * 1000):03d}Z", **more}
        if kind == "assistant":
            blocks = [{"type": "text", "text": text}] if text else [{"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "ls"}}]
            row["message"] = {"role": "assistant", "stop_reason": stop if text else "tool_use", "content": blocks}
        elif kind == "user":
            row["message"] = {"role": "user", "content": text or [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        os.utime(path, (at, at))
        return ad.read_session("cli-1")

    return say, log, ad


def test_answers_and_what_the_app_says_in_my_place_are_marked(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    say, _, _ = _record(tmp_path)
    say("user", "几点上线")
    say("assistant", "我查一下", stop="tool_use")
    say("assistant", "今晚三点")
    say("user", "【巡检】看一眼", isMeta=True, turnOrigin="scheduled", wakeupSource="schedule_wakeup")
    say("assistant", "正常")
    say("user", "Stop hook feedback: 存盘", isMeta=True)
    rows = say("assistant", "已存")["messages"]
    assert [(m["markdown"], m["tag"], bool(m.get("end"))) for m in rows] == [
        ("几点上线", "", False), ("我查一下", "", False), ("今晚三点", "", True),
        ("【巡检】看一眼", "定时", False), ("正常", "", True),
        ("Stop hook feedback: 存盘", "系统", False), ("已存", "", True),
    ]


def test_a_run_on_the_command_line_is_named_after_its_first_words(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    monkeypatch.setattr(ax_bridge, "window_status", lambda *a, **k: {"ok": False})
    say, _, ad = _record(tmp_path)
    ad._load_registry = lambda *a: {}
    say("user", "检查一下\n权限，" + "然后告诉我结果" * 10)
    assert say("assistant", "好" * 2000)["session"]["title"] == ("检查一下 权限，" + "然后告诉我结果" * 10)[:40]
    [row] = ad.list_sessions()
    assert row["title"].startswith("检查一下 权限")


def test_claude_state_follows_the_record_and_the_app_log(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    closed = "[CCD CycleHealth] healthy cycle for local_one (12s, hadFirstResponse=true)"
    say, log, ad = _record(tmp_path, _app_line(closed, ago=3000))
    listed = lambda: next(s["status"] for s in ad.list_sessions(5) if s["id"] == "cli-1")
    # Thinking or a command for ten minutes without a line: the app has not closed the turn, so it is running.
    say("user", "想清楚再说", ago=700)
    assert say("assistant", ago=600)["status"] == listed() == "running" and ad.is_busy("cli-1")
    # A tool answered and then nothing: as long as the app says so, too. A day later that is no turn any more.
    assert say("user", ago=590)["status"] == "running"
    assert say("user", ago=4000)["status"] == "idle"
    # It has answered: free right away, whatever hooks still run.
    assert say("assistant", "好了", ago=2)["status"] == listed() == "idle" and not ad.is_busy("cli-1")
    # Its next turn fails inside the app: the log closes it although the record just stops.
    assert say("user", "再来", ago=1.2)["status"] == "running"
    with open(log, "a", encoding="utf-8") as f:
        f.write(_app_line(closed.replace("healthy", "unhealthy")))
    assert ad.read_session("cli-1")["status"] == listed() == "idle"


def test_what_is_written_down_after_the_answer_is_not_more_of_it(tmp_path, monkeypatch):
    """Claude names a new conversation a few seconds after its first answer: "thinking" came up once more on the phone."""
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    say, _, ad = _record(tmp_path)
    say("user", "在吗", ago=9)
    assert say("assistant", "在", ago=5)["status"] == "idle"
    record = ad._find_session_file("cli-1")
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "ai-title", "aiTitle": "问候", "sessionId": "cli-1"}) + "\n")
    os.utime(record)
    assert ad.read_session("cli-1")["status"] == ad.list_sessions(5)[0]["status"] == "idle"


def test_the_list_goes_on_showing_what_was_said_last_while_a_tool_says_a_lot(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    say, _, ad = _record(tmp_path)
    shown = lambda: ad.list_sessions(5)[0]["last_preview"]
    say("user", "看看日志", ago=30)
    say("assistant", "我先看最近的", ago=20)
    assert shown() == "我先看最近的"
    record = ad._find_session_file("cli-1")
    for size in (90_000, 1_500_000):  # further back than is read at first; further than is read at all
        with open(record, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "行" * size}]}}) + "\n")
        assert shown() == "我先看最近的"


def test_a_conversation_just_begun_is_not_called_read_only(tmp_path, monkeypatch):
    """Which of its conversations a record belongs to, the app writes down some seconds later."""
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    monkeypatch.setattr(ax_bridge, "window_status", lambda *a, **k: {"ok": True})
    say, _, ad = _record(tmp_path)
    ad._load_registry = lambda *a: {}
    res = say("user", "新的一件事", ago=3)
    assert (res["can_send"], res["send_hint"]) == (True, "")
    (tmp_path / "old").mkdir()
    say2, _, old = _record(tmp_path / "old")
    old._load_registry = lambda *a: {}
    res = say2("user", "命令行里跑的", ago=300)
    assert (res["can_send"], res["send_hint"]) == (False, "不是在桌面版里开的，只能看")


def test_the_window_is_not_read_for_what_the_log_already_tells(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Darwin")
    monkeypatch.setattr(ax_bridge, "app_ready", lambda bundle: True)
    looked = []
    monkeypatch.setattr(ax_bridge, "claude_status", lambda ttl=0: looked.append(ttl) or {"ok": True, "generating": True, "activeSession": "local_one"})
    say, log, ad = _record(tmp_path, _app_line("[CCD CycleHealth] healthy cycle for local_one (12s, hadFirstResponse=true)", ago=3000))
    res = say("assistant", "好了", ago=30)
    assert res["status"] == "idle" and res["can_send"] and not ad.is_busy("cli-1") and looked == []
    log.write_text("", encoding="utf-8")  # an app that writes other things: then the window has to do
    ad.app_log._over.clear()
    assert ad.read_session("cli-1")["status"] == "running" and looked


def test_without_the_app_log_silence_means_idle_after_a_while(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    say, _, _ = _record(tmp_path, app="")
    assert say("user", "你好", ago=100)["status"] == "running"
    assert say("user", "你好", ago=200)["status"] == "idle"
    # Commands of the app itself often get no answer; an error of the service is one.
    assert say("user", "<command-name>/compact</command-name>", ago=0)["status"] == "running"
    failed = say("assistant", "API Error: 500", isApiErrorMessage=True)
    assert failed["status"] == "error" and failed["messages"][-1]["role"] == "error"
    assert say("assistant", "刚才那句「API Error: 500」是服务器的问题")["status"] == "running"  # just said, not yet quiet
    assert say("user", "[Request interrupted by user]")["status"] == "idle"


def test_long_records_are_read_piece_by_piece(tmp_path):
    path = tmp_path / "r.jsonl"
    rows = [json.dumps({"n": i, "text": "甲\u2028乙" * (i % 7)}, ensure_ascii=False) for i in range(60)]
    path.write_bytes(("\n".join(rows) + '\n{"half": ').encode())  # as text, Windows would make \r\n of it
    pieces = list(new_lines(path, 0, block=97))
    assert len(pieces) > 5 and [ln for p in pieces for ln in p.decode("utf-8").split("\n") if ln] == rows
    end = sum(map(len, pieces))
    assert list(new_lines(path, end)) == []
    with open(path, "a", encoding="utf-8") as f:
        f.write("1}")  # complete now, though its newline is still missing
    assert b"".join(new_lines(path, end)) == b'{"half": 1}' and list(new_lines(tmp_path / "none", 0)) == []


def test_line_separators_inside_a_message_do_not_lose_it(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.claude.platform.system", lambda: "Windows")
    say, _, ad = _record(tmp_path)
    path = tmp_path / "p" / "cli-1.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "一\u2028二\x85三"}}, ensure_ascii=False) + "\n", encoding="utf-8")
    assert ad.read_session("cli-1")["messages"][0]["markdown"] == "一\u2028二\x85三"


def test_codex_says_which_message_is_the_answer():
    ad, rows = CodexAdapter.__new__(CodexAdapter), []
    for n, phase in enumerate(("commentary", "final_answer")):
        row = {"item_type": "agentMessage", "created_at_ms": n, "item_json": json.dumps({"text": phase, "phase": phase})}
        ad._apply_codex_row(row, rows, [], [], n, "")
    assert [m.get("end") for m in rows] == [None, True]


# ---- right conversation


def test_message_that_ended_up_elsewhere_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(ax_bridge, "claude_send", lambda **kw: {"ok": True})

    def send(n, lines):
        log = tmp_path / f"{n}.log"
        log.write_text(lines, encoding="utf-8")
        ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[], app_logs=[tmp_path / "none.log", log])
        ad._load_registry = lambda: {
            "cli-1": {"app_session": "local_one", "title": "甲"}, "cli-2": {"app_session": "local_two", "title": "乙"},
        }
        return ad.send_message("cli-1", "你好")

    res = send(0, _handed("local_two", "你好", "next"))
    assert res["code"] == "wrong_conversation" and "乙" in res["error"]
    # Somebody else's message, an old one, or no record at all says nothing about ours.
    others = _handed("local_two", "别的一条消息", "next"), _handed("local_two", "你好", "next", ago=60), "", _handed("local_two", "你好", "next") + _handed("local_one", "你好", "next")
    for n, lines in enumerate(others, 1):
        assert send(n, lines)["ok"]


def test_claude_addresses_the_conversation_by_id(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(ax_bridge, "claude_send", lambda **kw: seen.update(kw) or {"ok": True})
    monkeypatch.setattr(ax_bridge, "claude_stop", lambda **kw: seen.update(stop=kw) or {"ok": True})
    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[], app_logs=[])
    ad._load_registry = lambda: {"cli-1": {"app_session": "local_abc", "title": "Claude 相关"}}
    assert ad.send_message("cli-1", "hi")["ok"]
    assert seen["session_id"] == "local_abc"
    ad.stop_session("cli-1")
    assert seen["stop"]["session_id"] == "local_abc"
    # Started in a terminal: there is no window to type into, and guessing by title is how messages went astray.
    assert ad.send_message("cli-2", "hi")["code"] == "session_not_in_app"
    assert ad.stop_session("cli-2")["code"] == "session_not_in_app"


PARTS = {"tools": [{"name": "read_file"}, {"name": "enter_plan_mode"}, {"name": "exit_plan_mode"}], "promptSections": [{"builtinName": "identity"}, {"builtinName": "plan_execute_protocol"}],
         "preToolHooks": [{"name": "plan_mode_gate"}], "preInvocationHooks": [{"name": "plan_mode_review"}, {"name": "message_delivery"}], "forceDisableFundamentalComponents": True}
WITHOUT_PLAN = {"tools": [{"name": "read_file"}], "promptSections": [{"builtinName": "identity"}], "preToolHooks": [], "preInvocationHooks": [{"name": "message_delivery"}], "forceDisableFundamentalComponents": True}
CFG = {"plannerConfig": {"planModel": "M-GOOD", "declarativeMixinConfig": PARTS, "planExecuteConfig": {"executionModel": "M-SMALL"}, "toolConfig": {"runCommand": "eager"}}, "executorConfig": {"useCoreDirect": True}}


def antigravity(monkeypatch, fail=None, cfg=CFG):
    ad = AntigravityAdapter()
    calls = []

    def ls(daemon, method, payload, timeout=6.0):
        calls.append((method, payload))
        if fail and method == fail[0]:
            raise fail[1]
        if method == "GetCascadeTrajectorySteps":
            return {"steps": [{"userInput": {"userConfig": cfg, "clientMessageId": "known"}}, {"metadata": {}}]}
        if method == "GetCascadeModelConfigData":
            return {"clientModelConfigs": [{"label": lb, "modelOrAlias": {"model": m}} for lb, m in (
                ("Neon (High)", "M-NEON"), ("Gemini Carbon (High)", "M-CARBON"), ("Orchestrator (Carbon)", "M-O"), ("Gemini Helium (High)", "M-HELIUM"))]}
        if method == "StartCascade":
            return {"cascadeId": "new-1"}
        return {}

    monkeypatch.setattr(ad, "discover_daemon", lambda: {"pid": 1, "http_port": 9, "csrf_token": "t"})
    monkeypatch.setattr(ad, "_ls", ls)
    monkeypatch.setattr(ad, "_read_db_summaries", lambda limit=80: {"old-1": {}})
    monkeypatch.setattr(ad, "_recent_place", lambda: {"projectEnvConfig": {"projectId": "p1", "defaultProjectEnvironment": {}}})
    return ad, calls


def test_antigravity_keeps_the_model_of_the_conversation(monkeypatch):
    ad, calls = antigravity(monkeypatch)
    monkeypatch.setattr(ax_bridge, "run_ax", lambda *a, **k: pytest.fail("no window needed"))
    assert ad.send_message("cid", "继续", client_id="c1")["ok"]
    method, payload = calls[-1]
    assert method == "SendUserCascadeMessage"
    assert payload["cascadeId"] == "cid" and payload["cascadeConfig"] == CFG and payload["clientMessageId"] == "c1"
    assert ad.was_delivered("cid", "", "known", 0) and not ad.was_delivered("cid", "", "other", 0)


def test_antigravity_new_conversation_uses_the_picked_model(monkeypatch):
    """Sent as the window sends it: where the user works, the model, what it may do. Which parts that takes is not ours to say:
    with the parts of a "plan first" conversation and a plain model it stopped before it began."""
    ad, calls = antigravity(monkeypatch)
    res = ad.create_session("开始", model="neon high")
    assert res["ok"] and res["session_id"] == "new-1" and "model_warning" not in res and res["selected_model"] == "Neon (High)"
    assert calls[-2][0] == "StartCascade" and calls[-2][1]["projectEnvConfig"]["projectId"] == "p1"
    sent = calls[-1][1]
    assert sent["cascadeConfig"] == {"plannerConfig": {"planModel": "M-NEON", "toolConfig": {"runCommand": "eager"}}, "executorConfig": {"useCoreDirect": True}}
    assert "planExecute" not in sent["customAgentSpec"]["builtinAgent"]["defaultAgent"]
    assert "没有" in ad.create_session("开始", model="不存在的模型")["model_warning"]
    # nothing picked: as the latest conversation, planning first
    sent = calls[-1][1]
    assert sent["cascadeConfig"]["plannerConfig"]["planExecuteConfig"] == {"executionModel": "M-SMALL"} and sent["customAgentSpec"]["builtinAgent"]["defaultAgent"]["planExecute"] is True


def test_antigravity_orchestrator_is_a_pair_of_models(monkeypatch):
    ad, calls = antigravity(monkeypatch, cfg={"plannerConfig": {"planModel": "M-NEON", "declarativeMixinConfig": WITHOUT_PLAN}})
    assert ad.create_session("开始", model="Orchestrator (Carbon)")["selected_model"] == "Orchestrator · Gemini Carbon (High)"
    pc = calls[-1][1]["cascadeConfig"]["plannerConfig"]
    assert pc["planModel"] == "M-CARBON" and pc["planExecuteConfig"] == {"executionModel": "M-HELIUM"} and calls[-1][1]["customAgentSpec"]["builtinAgent"]["defaultAgent"]["planExecute"]


def test_antigravity_of_another_version_gets_the_parts_without_those_for_planning(monkeypatch):
    ad, calls = antigravity(monkeypatch)
    real = ad._ls

    def older(daemon, method, payload, timeout=6.0):
        if "customAgentSpec" in payload or "projectEnvConfig" in payload:
            calls.append((method, payload))
            raise urllib.error.HTTPError("u", 400, "unknown field", {}, None)
        return real(daemon, method, payload, timeout)

    monkeypatch.setattr(ad, "_ls", older)
    assert ad.create_session("开始", model="neon high", client_id="c9")["ok"]
    assert [m for m, _ in calls if m[0] == "S"] == ["StartCascade", "StartCascade", "SendUserCascadeMessage", "SendUserCascadeMessage"]
    assert calls[-1][1]["cascadeConfig"]["plannerConfig"]["declarativeMixinConfig"] == WITHOUT_PLAN and calls[-1][1]["clientMessageId"] == "c9"


def test_antigravity_conversation_that_could_not_start_goes_on(monkeypatch):
    """Its settings are the ones that kept it from starting: with the next message they are put right."""
    broken = {"plannerConfig": {"planModel": "M-NEON", "declarativeMixinConfig": PARTS}}
    ad, calls = antigravity(monkeypatch, cfg=broken)
    assert ad.send_message("cid", "再试一次")["ok"]
    assert calls[-1][1]["cascadeConfig"] == {"plannerConfig": {"planModel": "M-NEON", "declarativeMixinConfig": WITHOUT_PLAN}}
    assert broken["plannerConfig"]["declarativeMixinConfig"]["tools"][1] == {"name": "enter_plan_mode"}


@pytest.mark.parametrize("projects", [True, False], ids=["with projects", "older"])
def test_antigravity_new_conversation_starts_where_the_user_works(tmp_path, projects):
    ad = AntigravityAdapter(base_dir=tmp_path)
    assert ad._recent_place() == {}
    con = sqlite3.connect(ad.db_path)
    con.execute(f"create table conversation_summaries (conversation_id, {'project_id,' if projects else ''} workspace_uris, last_modified_time, nesting_depth, killed)")

    def add(when, project, uris, depth=0):
        con.execute(f"insert into conversation_summaries values ({','.join('?' * (6 if projects else 5))})", ("c", *([project] if projects else []), uris, when, depth, 0))
        con.commit()

    add("2026-12-01", "outside-of-project", "")
    add("2026-12-02", "p1", '["file:///w"]')
    add("2026-12-03", "default-cli-project", "[]")   # from the terminal, not the window
    add("2026-12-04", "", "")                        # one that was started without any
    add("2026-12-05", "p2", '["file:///sub"]', depth=1)
    assert ad._recent_place() == ({"projectEnvConfig": {"projectId": "p1", "defaultProjectEnvironment": {}}} if projects else {"workspaceUris": ["file:///w"]})
    if projects:
        add("2026-12-06", "outside-of-project", "")
        assert ad._recent_place() == {}
    con.close()


def test_antigravity_lost_answer_is_not_called_a_failure(monkeypatch):
    ad, _ = antigravity(monkeypatch, fail=("SendUserCascadeMessage", TimeoutError("timed out")))
    assert ad.send_message("cid", "x")["code"] == "submit_unconfirmed"
    ad, _ = antigravity(monkeypatch, fail=("SendUserCascadeMessage", urllib.error.HTTPError("u", 500, "no", {}, None)))
    assert ad.send_message("cid", "x")["code"] == "send_failed"


# ---- Codex queue


@pytest.fixture
def codex(tmp_path, monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    ad = CodexAdapter(codex_home=tmp_path)
    ad.log = []
    monkeypatch.setattr(ad, "is_busy", lambda sid: False)
    monkeypatch.setattr(codex_queue, "add", lambda home, sid, text, imgs, cid: ad.log.append(("add", sid, cid)) or "q1")
    monkeypatch.setattr(codex_queue, "delete", lambda home, sid, qid: ad.log.append(("delete", qid)) or True)
    monkeypatch.setattr("subprocess.run", lambda args, **kw: ad.log.append(("open", args[-1])))
    monkeypatch.setattr(ax_bridge, "run_ax", lambda cmd, *a, **k: ad.log.append((cmd,)) or {"ok": True, "frontPid": 7, "minimized": True})
    monkeypatch.setattr(focus, "wait_for_pause", lambda *a: "")
    return ad


def test_codex_loaded_conversation_is_not_even_woken(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: True)
    assert codex.send_message("t1", "hi", client_id="c1")["frontmost_unchanged"] is True
    assert codex.log == [("add", "t1", "c1")]


def test_codex_wakes_a_conversation_without_touching_the_screen(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: ("open", "codex://threads/wake/t1") in codex.log)
    assert codex.send_message("t1", "hi")["frontmost_unchanged"] is True
    assert [x[0] for x in codex.log] == ["add", "open"]


def test_codex_without_the_wake_link_opens_the_window_and_puts_it_back(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: ("open", "codex://threads/t1") in codex.log)
    assert codex.send_message("t1", "hi")["ok"]
    assert [x[0] for x in codex.log] == ["add", "open", "screen-save", "open", "screen-restore"]


def test_codex_takes_the_message_back_when_somebody_is_typing(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: False)
    monkeypatch.setattr(focus, "wait_for_pause", lambda *a: "user_active")
    assert codex.send_message("t1", "hi")["code"] == "user_active"
    assert [x[0] for x in codex.log] == ["add", "open", "delete"]


def test_codex_after_a_stop_types_instead_of_waiting_in_the_paused_queue(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: False)
    monkeypatch.setattr(codex, "_latest_turn_status", lambda ids: {ids[0]: ("interrupted", "")})
    monkeypatch.setattr(ax_bridge, "codex_send", lambda **kw: codex.log.append(("type", kw["on_screen"])) or {"ok": True})
    assert codex.send_message("t1", "hi", title="标题")["ok"]
    # Taken back first: the same words must not also come out of the queue later.
    assert [x[0] for x in codex.log] == ["add", "open", "screen-save", "open", "delete", "type", "screen-restore"]


def test_codex_new_conversation_keeps_the_users_settings_and_the_picked_model(codex, monkeypatch):
    monkeypatch.setattr(codex_queue, "wait_taken", lambda *a: True)
    monkeypatch.setattr(codex_queue, "models", lambda home: [("GPT-6-Luna", "gpt-6-luna")])
    monkeypatch.setattr(codex, "_last_settings", lambda: ("/work", {"model": "gpt-x", "approvalPolicy": "never"}, "gpt-x"))
    made = []
    monkeypatch.setattr(codex_queue, "start_thread", lambda home, name, cwd, settings: made.append((name, cwd, dict(settings))) or "new-1")
    res = codex.create_session("看看  日志\n然后汇报", model="gpt 6 luna", client_id="c9")
    assert res["ok"] and res["session_id"] == "new-1" and res["selected_model"] == "gpt-6-luna"
    assert made == [("看看 日志 然后汇报", "/work", {"model": "gpt-6-luna", "approvalPolicy": "never"})]
    assert ("add", "new-1", "c9") in codex.log


def test_codex_stop_counts_only_when_the_turn_really_ended(codex, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(ax_bridge, "codex_stop", lambda title="": {"ok": True, "stopped": True})
    monkeypatch.setattr(codex, "is_busy", lambda sid: True)
    assert codex.stop_session("t1", title="标题")["code"] == "still_running"
    monkeypatch.setattr(codex, "is_busy", lambda sid: False)
    assert codex.stop_session("t1", title="标题")["ok"]


def test_codex_does_not_type_a_message_the_queue_may_already_have(codex, monkeypatch):
    def lost(*a):
        raise codex_queue.CodexNoAnswer("timeout")

    monkeypatch.setattr(codex_queue, "add", lost)
    monkeypatch.setattr(ax_bridge, "codex_send", lambda **kw: pytest.fail("would send twice"))
    assert codex.send_message("t1", "hi")["code"] == "submit_unconfirmed"


# ---- the screen


def test_screen_is_only_taken_after_the_covered_window_was_not_enough(monkeypatch):
    calls = []

    def run(cmd, *args, timeout=0):
        calls.append(args)
        return {"ok": True} if "--allow-foreground" in args else {"ok": False, "code": "needs_foreground"}

    monkeypatch.setattr(ax_bridge, "run_ax", run)
    monkeypatch.setattr(focus, "wait_for_pause", lambda *a: "")
    assert ax_bridge.claude_stop(session_id="local_1")["ok"]
    assert len(calls) == 2 and "--allow-foreground" not in calls[0]
    calls.clear()
    monkeypatch.setattr(focus, "wait_for_pause", lambda *a: "screen_locked")
    assert ax_bridge.claude_stop(session_id="local_1")["code"] == "screen_locked" and len(calls) == 1


def test_wait_for_pause(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    for answer, want in (
        ({"ok": True, "locked": True, "idleSeconds": 99}, "screen_locked"),
        ({"ok": True, "idleSeconds": 10}, ""),
        ({"ok": False}, ""),
    ):
        monkeypatch.setattr(ax_bridge, "presence", lambda a=answer: a)
        assert focus.wait_for_pause() == want
    monkeypatch.setattr(ax_bridge, "presence", lambda: {"ok": True, "idleSeconds": 0.0})
    assert focus.wait_for_pause(1.0) == "user_active"


def test_claude_turn_ends_the_moment_it_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(ax_bridge, "claude_status", lambda **kw: {"ok": True, "sidebar": []})
    proj = tmp_path / "p"
    proj.mkdir()
    f = proj / "sess-stop.jsonl"
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def row(typ, content=None, **kw):
        body = {"message": {"role": typ, "content": content, **kw}} if content else kw
        with f.open("a", encoding="utf-8") as h:
            h.write(json.dumps({"type": typ, "timestamp": now, **body}, ensure_ascii=False) + "\n")

    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[])
    row("user", "写长文")
    row("assistant", [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}], stop_reason="tool_use")
    assert ad.is_busy("sess-stop")
    row("user", [{"type": "text", "text": "[Request interrupted by user]"}])
    res = ad.read_session("sess-stop")
    assert not ad.is_busy("sess-stop") and res["status"] != "running"
    assert res["messages"][-1]["markdown"] == "（已停止）"
    row("user", "再来")
    assert ad.is_busy("sess-stop") and ad.read_session("sess-stop")["status"] == "running"
    row("assistant", [{"type": "text", "text": "好"}], stop_reason="end_turn")
    row("system", subtype="turn_duration")
    assert not ad.is_busy("sess-stop")
    row("user", [{"type": "image", "source": {}}, {"type": "text", "text": "什么颜色"}])
    row("user", [{"type": "text", "text": "[Image: source: /tmp/1.png]"}])
    users = [m["markdown"] for m in ad.read_session("sess-stop")["messages"] if m["role"] == "user"]
    assert users[-1] == "[已附图片] 什么颜色"


def test_send_now_past_a_draft_asks_the_app_to_put_it_back(hub):
    fake = Fake({"ok": False, "code": "draft_protected"}, {"ok": True})
    seen = []
    real = fake.send_message
    fake.send_message = lambda session_id, text, force_clear=False, **kw: seen.append(force_clear) or real(session_id, text)
    svc = hub(fake)
    qid = svc.send_message(msg("先发"))["queue_id"]
    assert svc.queue_action({"queue_id": qid, "action": "send_now"})["ok"] and seen == [False, True]


def test_files_left_in_the_box_wait_for_somebody(hub):
    fake = Fake({"ok": False, "code": "draft_files", "error": "放着图片"}, {"ok": True})
    svc = hub(fake)
    svc.start_worker()
    qid = svc.send_message(msg("排着", mode="queue"))["queue_id"]
    assert until(lambda: [q["held"] for q in svc.list_queued("codex", "s1")] == ["放着图片"])
    time.sleep(1.2)
    assert len(fake.sent) == 1  # no trying again behind their back
    assert svc.queue_action({"queue_id": qid, "action": "send_now"})["ok"]


@pytest.mark.parametrize("code, sent", [("draft_files", ["一", "二", "一", "二"]), ("submit_unconfirmed", ["一", "二", "一"])])
def test_what_held_one_message_holds_the_next_no_longer(hub, code, sent):
    """Both waited for the same thing: one tap is enough. But whether the other one went out as well, only a look tells."""
    no = {"ok": False, "code": code, "error": "先看一眼"}
    fake = Fake(no, no, {"ok": True}, {"ok": True})
    svc = hub(fake)
    svc.send_message(msg("一", mode="queue"))
    svc.send_message(msg("二", mode="queue"))
    svc.start_worker()
    assert until(lambda: [q["held"] for q in svc.list_queued("codex", "s1")] == ["先看一眼"] * 2)
    assert svc.queue_action({"queue_id": svc.list_queued("codex", "s1")[0]["id"], "action": "send_now"})["ok"]
    until(lambda: len(fake.sent) == 4, 2.0)
    assert fake.sent == sent


SHELL = pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for the Mac's helper")


@SHELL
def test_draft_that_could_not_go_back_is_kept(tmp_path, monkeypatch):
    left = tmp_path / "daily-pilot-draft-1.txt"
    left.write_text("写了一半", encoding="utf-8")
    monkeypatch.setattr(ax_bridge, "home_dir", lambda: tmp_path / "home")
    helper = tmp_path / "ax"
    helper.write_text("#!/bin/sh\necho '" + json.dumps({"ok": True, "draftFile": str(left)}) + "'\n", encoding="utf-8")
    helper.chmod(0o755)
    monkeypatch.setattr(ax_bridge, "ensure_binary", lambda: helper)
    monkeypatch.setattr(ax_bridge.platform, "system", lambda: "Darwin")
    res = ax_bridge.run_ax("claude-send")
    kept = tmp_path / "home" / "run" / "drafts" / left.name
    assert kept.read_text(encoding="utf-8") == "写了一半" and str(kept) in res["warning"] and "draftFile" not in res


NOTICE = ("<task-notification>\n<task-id>b1</task-id>\n<output-file>/tmp/x/tasks/b1.output</output-file>\n"
          "<status>completed</status>\n<summary>Background command \"build\" completed (exit code 0)</summary>\n</task-notification>")


def _claude_record(tmp_path, rows):
    proj = tmp_path / "-Users-x"
    proj.mkdir()
    (proj / "s-1.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[])
    return ad.read_session("s-1")["messages"]


def test_the_apps_own_notices_are_not_shown_as_the_persons_messages(tmp_path):
    def queued(prompt, mode, n):
        return {"type": "attachment", "timestamp": f"2026-12-22T14:0{n}:00Z", "attachment": {"type": "queued_command", "commandMode": mode, "prompt": prompt}}

    msgs = _claude_record(tmp_path, [
        {"type": "user", "timestamp": "2026-12-22T14:00:00Z", "message": {"content": "开始吧"}},
        queued(NOTICE, "task-notification", 1),
        queued("做完再测一遍", "prompt", 2),
        {"type": "user", "timestamp": "2026-12-22T14:03:00Z", "message": {"content": NOTICE}},
        {"type": "user", "timestamp": "2026-12-22T14:04:00Z", "message": {"content": "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated event.\n\n" + NOTICE}},
        {"type": "user", "timestamp": "2026-12-22T14:05:00Z", "message": {"content": "<system-reminder>a <b>bold</b> note</system-reminder>\n真正的话"}},
        {"type": "assistant", "timestamp": "2026-12-22T14:06:00Z", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "好了"}]}},
    ])
    assert [(m["role"], m["markdown"], m.get("tag") or "") for m in msgs] == [
        ("user", "开始吧", ""), ("user", "做完再测一遍", "排队发送"), ("user", "真正的话", ""), ("assistant", "好了", "")]


def test_what_was_done_before_a_message_in_between_stands_before_it(tmp_path):
    msgs = _claude_record(tmp_path, [
        {"type": "user", "timestamp": "2026-12-22T14:00:00Z", "message": {"content": "等一会儿"}},
        {"type": "assistant", "timestamp": "2026-12-22T14:00:02Z", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "sleep 50", "description": "等待"}}]}},
        {"type": "user", "timestamp": "2026-12-22T14:00:11Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "转到后台了"}]}},
        {"type": "attachment", "timestamp": "2026-12-22T14:00:10Z", "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "插一句"}},
        {"type": "assistant", "timestamp": "2026-12-22T14:00:13Z", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "看到了"}]}},
    ])
    assert [(m["seq"], m["role"], m["markdown"], len(m.get("steps") or [])) for m in msgs] == [
        (1, "user", "等一会儿", 0), (2, "assistant", "", 1), (3, "user", "插一句", 0), (4, "assistant", "看到了", 0)]
    assert msgs[1]["steps"][0]["output"] == "转到后台了"


def test_a_person_may_still_quote_a_notice(tmp_path):
    msgs = _claude_record(tmp_path, [
        {"type": "attachment", "timestamp": "2026-12-22T14:00:00Z",
         "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "手机上显示了这个：\n" + NOTICE}},
        {"type": "assistant", "timestamp": "2026-12-22T14:06:00Z", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "看到了"}]}},
    ])
    assert msgs[0]["markdown"] == "手机上显示了这个：" and msgs[0]["tag"] == "排队发送"


# ---- when nobody can tell whether it went out

class Unsure(Fake):
    """Took the message, or not: the bridge to it broke off, and its record does not have it (yet)."""

    joins_running_turn = True
    known = False

    def was_delivered(self, *_a):
        return self.known

    def create_session(self, text, **_k):
        self.sent.append(text)
        return dict(self.plan[0])


@pytest.mark.parametrize("code", ["ax_timeout", "ax_empty", "exception"])
def test_what_may_have_gone_out_never_goes_again_by_itself(hub, code):
    fake = Unsure(OSError("gone") if code == "exception" else {"ok": False, "code": code, "error": "x"})
    svc = hub(fake)
    svc.send_message(msg("一次", mode="queue"))
    item = svc._queue[0]
    svc._send_by_itself(item)
    assert fake.sent == ["一次"] and not svc._next_due() and "没确认" in svc.list_queued("codex", "s1")[0]["held"]
    fake.known = True  # the conversation shows it a little later: nothing left to decide
    svc.start_worker()
    assert until(lambda: not svc._queue) and fake.sent == ["一次"]


def test_a_new_conversation_with_an_unknown_outcome_is_not_made_twice(hub):
    fake = Unsure({"ok": False, "code": "ax_timeout", "error": "x"})
    svc = hub(fake)
    svc._made = lambda *a: ""
    body = {"tool": "codex", "text": "新的", "client_msg_id": "n1"}
    assert [svc.create_session(dict(body))["code"] for _ in range(2)] == ["submit_unconfirmed"] * 2
    assert fake.sent == ["新的"]


def test_one_message_id_for_two_apps_is_two_messages(tmp_path):
    a, b = Unsure({"ok": True, "session_id": "a"}), Unsure({"ok": True, "session_id": "b"})
    svc = HubService(adapters={"claude": a, "codex": b})
    got = [svc.create_session({"tool": t, "text": "同一段话", "client_msg_id": "n1"})["session_id"] for t in ("claude", "codex", "codex")]
    assert got == ["a", "b", "b"] and (a.sent, b.sent) == (["同一段话"], ["同一段话"])


def test_codex_has_it_even_when_that_cannot_be_watched(tmp_path, monkeypatch):
    added = []
    monkeypatch.setattr(codex_queue, "add", lambda *a: (added.append(a[2]), "q1")[1])
    monkeypatch.setattr(codex_queue, "_queue_db", lambda h: tmp_path / "none.sqlite")  # as if locked
    svc = HubService(adapters={"codex": CodexAdapter(codex_home=tmp_path)}, queue_path=tmp_path / "q.json")
    svc.send_message(msg("一次", mode="queue"))
    svc._send_by_itself(svc._queue[0])
    assert added == ["一次"] and not svc._queue


def test_the_log_of_claude_tells_what_its_record_does_not_yet(tmp_path, monkeypatch):
    app = tmp_path / "app" / "a" / "b"
    app.mkdir(parents=True)
    (app / "local_x.json").write_text(json.dumps({"sessionId": "local_x", "cliSessionId": "cli1", "title": "工作"}), encoding="utf-8")
    rec = tmp_path / "proj" / "p"
    rec.mkdir(parents=True)
    (rec / "cli1.jsonl").write_text(json.dumps({"type": "user", "uuid": "1", "message": {"content": "开始"}}) + "\n", encoding="utf-8")
    log = tmp_path / "main.log"
    log.write_text("", encoding="utf-8")
    pressed = []

    def cut_off(text, **_k):
        pressed.append(text)
        log.write_text(_handed("local_x", text, "next"), encoding="utf-8")
        return {"ok": False, "code": "ax_timeout", "error": "x"}

    monkeypatch.setattr(ax_bridge, "claude_send", cut_off)
    ad = ClaudeAdapter(projects_dir=tmp_path / "proj", app_session_dirs=[tmp_path / "app"], app_logs=[log])
    assert ad.send_message("cli1", "只发一次")["ok"] and pressed == ["只发一次"]


# ---- nothing gets stuck

def test_an_error_while_stopping_does_not_block_the_conversation(hub):
    fake = Fake(busy=True)

    def stop(session_id, title=""):
        raise PermissionError(13, "learned.json")

    fake.stop_session = stop
    svc = hub(fake)
    qid = svc.send_message(msg("a", mode="queue"))["queue_id"]
    act = {"tool": "codex", "session_id": "s1", "queue_id": qid}
    assert svc.queue_action({**act, "action": "send_now"})["code"] == "exception"
    assert not svc._inflight_sends and svc.list_queued("codex", "s1")[0]["sending"] is False
    assert svc.queue_action({**act, "action": "cancel"})["ok"] and fake.sent == []


def test_a_stop_of_codex_that_hangs(tmp_path, monkeypatch):
    ad = CodexAdapter(codex_home=tmp_path)
    monkeypatch.setattr(ad, "is_busy", lambda sid: True)
    monkeypatch.setattr(ad, "_title_of", lambda sid: "t")
    monkeypatch.setattr(ax_bridge, "codex_stop", lambda title="": {"ok": False, "code": "not_displayed"})
    monkeypatch.setattr(ax_bridge, "screen", lambda b: contextlib.nullcontext(types.SimpleNamespace(hold="", touched=False)))

    def hang(*_a, **_k):
        raise subprocess.TimeoutExpired("open", 8)

    monkeypatch.setattr("daily_pilot.hub.adapters.codex.subprocess.run", hang)
    svc = HubService(adapters={"codex": ad}, queue_path=tmp_path / "q.json")
    qid = svc.send_message(msg("a", mode="queue"))["queue_id"]
    assert not svc.queue_action({"tool": "codex", "session_id": "s1", "queue_id": qid, "action": "send_now"})["ok"]
    assert not svc._inflight_sends and svc.queue_action({"tool": "codex", "session_id": "s1", "queue_id": qid, "action": "cancel"})["ok"]


def test_a_slow_app_does_not_hold_up_the_others(tmp_path):
    slow, quick = Fake(), Fake()
    slow.is_busy = lambda sid: time.sleep(3) or False
    svc = HubService(adapters={"codex": slow, "claude": quick}, queue_path=tmp_path / "q.json")
    for tool in ("codex", "claude"):
        svc.send_message({"tool": tool, "session_id": "s", "text": "a", "mode": "queue"})
    svc.start_worker()
    try:
        assert until(lambda: quick.sent, 2.0) and not slow.sent
    finally:
        svc.stop_worker()


def test_a_look_that_fails_does_not_end_the_care_for_the_others(monkeypatch):
    class App:
        generic, open, used, installed, rests = True, True, -1e9, True, 0

        def rest(self):
            App.rests += 1
            raise RuntimeError("dictionary changed size during iteration")

        def list_sessions(self, limit):
            return []

    svc = HubService(adapters={"x": App()})
    svc._stop_evt.wait = lambda s, wait=svc._stop_evt.wait: wait(min(s, 0.02))
    t = threading.Thread(target=svc._warmer_loop, daemon=True)
    t.start()
    assert until(lambda: App.rests > 2) and t.is_alive()
    svc._stop_evt.set()


# ---- after a restart

def test_a_message_asked_about_again_after_a_restart(hub):
    first = hub(Fake(busy=True))
    first.send_message(msg("一次", mode="queue", client_msg_id="m1"))
    again = hub(Fake(busy=True))
    again._load_queue()
    assert again.send_message(msg("一次", mode="queue", client_msg_id="m1"))["ok"] and again.queued_count("codex", "s1") == 1

    for how in ({"ok": True}, {"ok": True, "transport": "codex_native", "queued": True}):  # the second: waiting in Codex itself
        fake = Fake(how)
        direct = hub(fake)
        body = msg("直接发", sid="s2", client_msg_id=f"m2{len(how)}")
        direct.note("send", body, direct.send_message(body), time.monotonic())
        later = hub(fake)
        later._load_queue()
        assert later.send_message(dict(body))["ok"] and fake.sent == ["直接发"]


def test_trying_again_goes_on_after_a_restart(hub):
    first = hub(Fake())
    first.send_message(msg("一次", mode="queue"))
    first._hold(first._queue[0], "app_not_running", "没发出去，正在重试", retry_in=1.0)
    first._save_queue()
    again = hub(Fake())
    again._load_queue()
    assert [x["text"] for x in again._next_due()] == ["一次"]


# ---- reading what others wrote, once

def test_an_older_look_at_a_growing_record_does_not_read_all_of_it_again(tmp_path):
    p = tmp_path / "p" / "s.jsonl"
    p.parent.mkdir()
    row = lambda i: json.dumps({"type": "user", "uuid": str(i), "message": {"content": f"第{i}句"}}) + "\n"  # noqa: E731
    p.write_text("".join(row(i) for i in range(500)), encoding="utf-8")
    ad = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[], app_logs=[])
    read, real = [], ad._apply_chunk
    ad._apply_chunk = lambda state, text: (read.append(len(text)), real(state, text))[1]
    early = p.stat()
    with p.open("a", encoding="utf-8") as f:
        f.write(row(500))
    ad._read_incremental(p, p.stat(), "", "")
    whole = sum(read)
    ad._read_incremental(p, early, "", "")  # measured before the other one, and has its turn after it
    assert sum(read) == whole


def test_an_answer_that_cannot_be_copied_is_left_alone_for_a_while(tmp_path, monkeypatch):
    monkeypatch.setattr("daily_pilot.hub.adapters.gemini.home_dir", lambda: tmp_path)
    tried = []
    monkeypatch.setattr(ax_bridge, "gemini_copy", lambda t, s: (tried.append(s), {"ok": False, "code": "copy_failed"})[1])
    ad = GeminiAdapter()
    for _ in range(20):
        assert ad._full_answer("t", 2, "\ufffc 正文", True)
    assert tried == [2]  # each try borrows somebody's clipboard


@pytest.mark.parametrize("generating", [True, False])
def test_what_gemini_shows_while_it_thinks_is_not_what_i_said(monkeypatch, generating):
    monkeypatch.setattr("daily_pilot.hub.adapters.gemini.platform.system", lambda: "Darwin")
    rows = [("user", "写一篇文章"), ("user", "正在深入思考")]
    monkeypatch.setattr(ax_bridge, "gemini_read", lambda: {"ok": True, "windowTitle": "Gemini - 文章", "generating": generating, "messages": [{"role": r, "markdown": t} for r, t in rows]})
    said = [(m["role"], m["markdown"], m.get("thinking") or "") for m in GeminiAdapter().read_session("active")["messages"]]
    assert said == [("user", "写一篇文章", ""), ("assistant", "", "正在深入思考") if generating else ("user", "正在深入思考", "")]


@pytest.mark.parametrize("asked, back", [("@my-rules 写一篇文章\u00a0两千字", None), ("上一句", "写一篇文章 两千字")])
def test_gemini_gives_a_stopped_question_back_and_keeps_it_as_well(monkeypatch, asked, back):
    """Into its text box, that is. What the conversation still shows is not written once more on the phone, or sent twice."""
    monkeypatch.setattr(ax_bridge, "gemini_stop", lambda title="": {"ok": True, "stopped": True, "withdrawn": "写一篇文章 两千字"})
    monkeypatch.setattr(ax_bridge, "gemini_read", lambda: {"ok": True, "messages": [{"role": "user", "markdown": asked}, {"role": "assistant", "markdown": "你已让系统停止回答"}]})
    res = GeminiAdapter().stop_session("active")
    assert res["ok"] and res.get("withdrawn") == back


@SHELL
def test_a_helper_that_is_cut_off_says_where_the_draft_is(tmp_path, monkeypatch):
    monkeypatch.setattr(ax_bridge, "home_dir", lambda: tmp_path / "home")
    helper = tmp_path / "ax"
    helper.write_text(f"#!/bin/sh\necho 写了一半 > {tmp_path}/daily-pilot-draft-1-$$.txt\nexec sleep 30\n", encoding="utf-8")
    helper.chmod(0o755)
    monkeypatch.setattr(ax_bridge, "ensure_binary", lambda: helper)
    monkeypatch.setattr(ax_bridge.platform, "system", lambda: "Darwin")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    res = ax_bridge.run_ax("claude-send", timeout=3.0)
    kept = list((tmp_path / "home" / "run" / "drafts").iterdir())
    assert res["code"] == "ax_timeout" and kept[0].read_text(encoding="utf-8").strip() == "写了一半" and str(kept[0]) in res["warning"]


# ---- an app that names its conversations after the first answer

class _Names:
    """Goes by names, like the adapter for any app; the conversation gets its own just while something is sent to it."""

    generic = False

    def __init__(self, answer: dict) -> None:
        self.lock, self.now, self.sent, self.answer = threading.RLock(), {}, [], answer

    def id_now(self, sid):
        return self.now.get(sid, sid)

    def list_sessions(self, limit=30):
        return []

    def is_busy(self, sid):
        with self.lock:
            return False

    def send_message(self, session_id, text, **_):
        with self.lock:
            self.now["新对话"] = "年终总结"
            self.sent.append(text)
            time.sleep(1.5)
            return dict(self.answer)


def test_named_while_a_message_goes_out_it_is_not_sent_again(tmp_path):
    app = _Names({"ok": False, "code": "submit_unconfirmed", "error": "没收到确认"})
    hub = HubService(adapters={"x": app}, queue_path=tmp_path / "q.json")
    hub.send_message({"tool": "x", "session_id": "新对话", "text": "再短一点", "mode": "queue"})
    hub.start_worker()
    try:
        time.sleep(4.5)
    finally:
        hub.stop_worker()
    assert app.sent == ["再短一点"]


def test_a_second_phone_waits_for_what_goes_out_under_the_name_before(tmp_path):
    app = _Names({"ok": True})
    hub = HubService(adapters={"x": app}, queue_path=tmp_path / "q.json")
    first = threading.Thread(target=hub.send_message, args=({"tool": "x", "session_id": "新对话", "text": "甲"},))
    first.start()
    time.sleep(0.4)
    assert hub.has_pending_send("x", "年终总结")[0]
    assert hub.send_message({"tool": "x", "session_id": "年终总结", "text": "乙"})["queued"]
    first.join()


def test_waiting_for_one_gemini_conversation_is_not_answered_by_another(tmp_path, monkeypatch):
    """Whatever is open there has the id "active"."""
    from daily_pilot.hub.adapters import gemini

    monkeypatch.setattr(gemini, "home_dir", lambda: tmp_path)
    chats = {"旅行计划": [("user", "去杭州两天"), ("assistant", "")], "年终总结": [("user", "写个提纲"), ("assistant", "提纲一二三，已经写好了")]}
    now = {"open": "旅行计划", "generating": True}
    monkeypatch.setattr(gemini.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ax_bridge, "gemini_status", lambda ttl=0: {"ok": True, "windowTitle": now["open"], "generating": now["generating"]})
    monkeypatch.setattr(ax_bridge, "gemini_read", lambda *a, **k: {"ok": True, "windowTitle": now["open"], "generating": now["generating"],
                                                                 "messages": [{"seq": i, "role": r, "markdown": t} for i, (r, t) in enumerate(chats[now["open"]], 1)]})
    hub = HubService(adapters={"gemini": GeminiAdapter()}, queue_path=tmp_path / "q.json")
    w = {"watch_id": "w", "tool": "gemini", "session_id": "旅行计划", "title": "旅行计划", "sent_at_ms": int(time.time() * 1000) - 9000,
         "baseline_seq": 0, "baseline_user_seq": 0, "saw_running": False}
    [r] = hub.watch_check({"items": [w]})["results"]
    assert not r["done"]
    w.update(session_id=r["session_id"], title=r["title"], saw_running=r["saw_running"])  # as the phone keeps it
    now.update(open="年终总结", generating=False)  # somebody at the computer went to another one
    time.sleep(2.0)
    [r] = hub.watch_check({"items": [w]})["results"]
    assert not r["done"] and r["session_id"] == "旅行计划"
