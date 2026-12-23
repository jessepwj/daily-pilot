"""What the phone shows is exactly what the conversation holds: nothing twice, nothing missing."""

from __future__ import annotations

import json
import threading
import time

import pytest

from daily_pilot.hub import ax_bridge
from daily_pilot.hub.adapters.antigravity import AntigravityAdapter
from daily_pilot.hub.adapters.codex import _heartbeat
from daily_pilot.hub.adapters.gemini import GeminiAdapter
from daily_pilot.hub.html_md import html_to_markdown
from daily_pilot.hub.models import make_message, make_session, slice_messages
from daily_pilot.hub.server import HubService


class App:
    def __init__(self, *texts, status="idle"):
        self.status = status
        self.updated_ms = 1
        self.show(*texts)

    def show(self, *texts):
        self.msgs = [make_message(seq=i, role="user" if i % 2 else "assistant", markdown=t) for i, t in enumerate(texts, 1)]

    def list_sessions(self, limit):
        return []

    def read_session(self, session_id, limit=40, after_seq=0, from_seq=0, before_seq=0):
        part, meta = slice_messages(self.msgs, limit=limit, after_seq=after_seq, from_seq=from_seq, before_seq=before_seq)
        ses = make_session(tool="codex", session_id="s", title="t", status=self.status, updated_ms=self.updated_ms)
        return {"ok": True, "session": ses, "messages": part, "status": self.status, **meta}


def hub(app):
    return HubService(adapters={"codex": app})


def read(svc, **kw):
    r = svc.read_session("codex", "s", compact=True, **kw)
    return r, [m["markdown"] for m in r["messages"]]


def test_new_messages_follow_the_one_both_sides_know():
    app = App("一", "二", "正在执行…")
    svc = hub(app)
    held = read(svc)[0]["messages"]
    mark = f"2:{held[1]['key']}"
    app.show("一", "二", "三", "四")
    res, texts = read(svc, from_seq=3, known=mark)
    assert texts == ["三", "四"] and res["incremental"] and res["after_seq"] == 2
    app.show("一", "二")  # the placeholder is gone and nothing took its place
    res, texts = read(svc, from_seq=3, known=mark)
    assert texts == [] and res["after_seq"] == 2


def test_a_different_list_is_sent_whole_instead_of_being_mixed_in():
    app = App("一", "二", "三")
    svc = hub(app)
    mark = f"2:{read(svc)[0]['messages'][1]['key']}"
    for texts in (["甲", "乙", "丙", "丁"], ["甲"]):  # another conversation on screen, or the numbers moved
        app.show(*texts)
        res, got = read(svc, from_seq=3, known=mark, limit=18)
        assert got == texts and not res["incremental"] and not res.get("after_seq")


def test_reply_text_that_is_still_on_its_way_is_not_reported_as_missing():
    app = App("问", "")
    app.msgs[1]["steps"] = [{"tool": "x", "summary": "y"}]
    svc = hub(app)
    item = {"watch_id": "w", "tool": "codex", "session_id": "s", "sent_at_ms": int(time.time() * 1000) - 5000, "saw_running": True}
    app.updated_ms = int(time.time() * 1000)
    assert not svc.watch_check({"items": [item]})["results"][0]["done"]
    app.updated_ms -= 60_000
    done = svc.watch_check({"items": [item]})["results"][0]
    assert done["done"] and done["kind"] == "silent" and "一个字没写" in done["preview"]


def test_the_computer_keeps_the_question_until_there_is_an_answer():
    app = App("问", "")
    app.msgs.pop()
    app.updated_ms = int(time.time() * 1000)
    svc = hub(app)
    item = {"watch_id": "w", "tool": "codex", "session_id": "s", "title": "", "sent_at_ms": app.updated_ms, "saw_running": True, "baseline_user_seq": 1}
    ask = lambda wait: svc.watch_wait({"items": [dict(item)]}, wait, "phone")
    start = time.monotonic()
    res = ask(0.3)
    assert res["held"] and not res["results"][0]["done"] and 0.2 < time.monotonic() - start < 1.5
    got = []
    waiting = threading.Thread(target=lambda: got.append(ask(20)))
    waiting.start()
    time.sleep(0.3)
    app.show("问", "答")
    waiting.join(5)
    assert got and got[0]["results"][0]["done"] and got[0]["results"][0]["preview"] == "答"
    # A new question of the same phone (its list has changed) lets go of the old one.
    app.show("问")
    old = threading.Thread(target=lambda: got.append(ask(20)))
    old.start()
    time.sleep(0.2)
    ask(0.1)
    old.join(4)
    assert not old.is_alive()
    assert svc.watch_wait({"items": []}, 20, "phone") == {"ok": True, "results": [], "held": True}


# ---- Gemini


@pytest.fixture
def gemini(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path))
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    ad = GeminiAdapter()
    ad.rows = []
    ad.copied = []
    monkeypatch.setattr(ax_bridge, "gemini_read", lambda: {"ok": True, "windowTitle": "Gemini - 算数", "messages": ad.rows})
    html = '<pre><code class="language-python">x = 1\n</code></pre><p>完</p>'
    monkeypatch.setattr(ax_bridge, "gemini_copy", lambda title, seq: ad.copied.append((title, seq)) or {"ok": True, "html": html, "text": "x = 1"})
    return ad


def test_gemini_messages_keep_the_number_of_their_row(gemini):
    gemini.rows = [{"seq": 1, "role": "user", "markdown": "问"}, {"seq": 4, "role": "assistant", "markdown": "答"}]
    assert [m["seq"] for m in gemini.read_session("active")["messages"]] == [1, 4]


def test_gemini_code_is_copied_once_from_the_finished_answer(gemini):
    row = {"seq": 2, "role": "assistant", "markdown": "\ufffc\n\n完", "embedded": True}
    gemini.rows = [row]
    assert gemini.read_session("active")["messages"][0]["markdown"] == "完" and not gemini.copied
    row["finished"] = True
    for _ in range(2):
        gemini._invalidate_read_cache()
        assert gemini.read_session("active")["messages"][0]["markdown"] == "```python\nx = 1\n```\n\n完"
    assert gemini.copied == [("算数", 2)]
    again = GeminiAdapter()  # remembered across a restart
    assert again._full_answer("算数", 2, row["markdown"], True).startswith("```python")
    assert len(gemini.copied) == 1


def test_html_to_markdown():
    html = (
        "<p>先<strong>看</strong> <code>a&lt;b</code></p><h3>标题</h3><ul><li><p>甲</p><ul><li><p>子</p></li></ul></li><li><p>乙</p></li></ul>"
        '<ol start="2"><li>二</li></ol><table><tr><th><p>名</p></th><th>值</th></tr><tr><td>a|b</td><td><code>1</code></td></tr></table>'
        '<pre><code class="language-sh">ls\n\n\npwd</code></pre><p><a href="https://x.y">链接</a></p>'
    )
    assert html_to_markdown(html) == (
        "先**看** `a<b`\n\n### 标题\n- 甲\n  - 子\n- 乙\n\n2. 二\n\n| 名 | 值 |\n| --- | --- |\n| a\\|b | `1` |\n\n"
        "```sh\nls\n\n\npwd\n```\n\n[链接](https://x.y)"
    )


# ---- what the others used to swallow or show raw


def ag_log(tmp_path, *rows, mode="w"):
    logs = tmp_path / "brain" / "c1" / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "transcript.jsonl").open(mode, encoding="utf-8") as f:
        f.writelines(json.dumps({"created_at": "2026-12-14T15:26:47Z", **r}, ensure_ascii=False) + "\n" for r in rows)


def ag_said(ad):
    r = ad.read_session("c1")
    return r["status"], [(m["seq"], m["role"], m["markdown"].split("\n")[0]) for m in r["messages"]]


NO_NET = {"type": "ERROR_MESSAGE", "source": "SYSTEM", "status": "DONE", "error": 'API error (attempt 3): request failed: Post "https://x.example/v1:stream?alt=sse": write tcp 1.2.3.4:5->6.7.8.9:443: use of closed network connection'}
FULL = {"type": "ERROR_MESSAGE", "error": "API error (attempt 1): transport error (Unavailable, HTTP 503): No capacity available for model gemini-4-neon-high on the server: UNAVAILABLE (code 503): No capacity available for model gemini-4-neon-high on the server"}


def test_antigravity_says_when_a_turn_ended_with_an_error(tmp_path, monkeypatch):
    ad = AntigravityAdapter(base_dir=tmp_path)
    monkeypatch.setattr(ad, "discover_daemon", lambda: None)
    ag_log(tmp_path, {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>画图</USER_REQUEST>"}, {"type": "PLANNER_RESPONSE", "content": "在画"}, FULL)
    assert ag_said(ad) == ("error", [(1, "user", "画图"), (2, "assistant", "在画"), (3, "error", "这个模型现在人太多，没排上。换个模型，或者过一会儿回一句「继续」。")])
    assert ad.read_session("c1")["messages"][-1]["markdown"].endswith("\nNo capacity available for model gemini-4-neon-high on the server")
    ses = ad.list_sessions(5) or [ad.read_session("c1")["session"]]
    assert ses[0]["status"] == "error" and "人太多" in ses[0]["last_preview"]
    # Mostly it tries again by itself and gets there: then there is nothing to tell.
    ag_log(tmp_path, {"type": "PLANNER_RESPONSE", "content": "画好了"}, mode="a")
    assert ag_said(ad) == ("idle", [(1, "user", "画图"), (2, "assistant", "在画"), (3, "assistant", "画好了")])
    # One that stopped it for good stays where it was, whatever is written after it.
    ag_log(tmp_path, {"type": "USER_INPUT", "content": "<USER_REQUEST>再来</USER_REQUEST>"}, NO_NET, mode="a")
    ended = ag_said(ad)
    assert ended[0] == "error" and ended[1][-1] == (5, "error", "它连不上自己的服务器，网络断过。网好了回一句「继续」。")
    ag_log(tmp_path, {"type": "USER_INPUT", "content": "<USER_REQUEST>继续</USER_REQUEST>"}, mode="a")
    assert ag_said(ad)[1][-2:] == [ended[1][-1], (6, "user", "继续")]


def test_antigravity_while_it_tries_again_says_so(tmp_path, monkeypatch):
    ad = AntigravityAdapter(base_dir=tmp_path)
    monkeypatch.setattr(ad, "discover_daemon", lambda: {"http_port": 1})
    monkeypatch.setattr(ad, "_rpc", lambda *a, **k: {"state": {"runState": "RUN_STATE_RUNNING"}})
    monkeypatch.setattr(ax_bridge, "antigravity_status", lambda **k: {})
    ag_log(tmp_path, {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>画图</USER_REQUEST>"}, NO_NET)
    r = ad.read_session("c1")
    assert r["status"] == "running" and r["messages"][-1]["role"] == "assistant" and r["messages"][-1]["steps"][-1]["summary"].endswith("它在自己重试")


def test_going_on_after_an_error_is_not_told_as_that_error_again(tmp_path, monkeypatch):
    ad = AntigravityAdapter(base_dir=tmp_path)
    monkeypatch.setattr(ad, "discover_daemon", lambda: {"http_port": 1})
    monkeypatch.setattr(ax_bridge, "antigravity_status", lambda **k: {})
    ag_log(tmp_path, {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>画图</USER_REQUEST>"}, NO_NET)
    svc = HubService(adapters={"antigravity": ad}, queue_path=tmp_path / "q.json")
    monkeypatch.setattr(ad, "_rpc", lambda *a, **k: {"state": {"runState": "RUN_STATE_IDLE"}})
    last = ad.read_session("c1")["messages"][-1]
    w = {"watch_id": "w", "tool": "antigravity", "session_id": "c1", "sent_at_ms": int(time.time() * 1000), "baseline_seq": last["seq"], "baseline_user_seq": 1, "saw_running": False}

    def busy(*a, **k):
        raise TimeoutError("busy")

    for rpc in (lambda *a, **k: {"state": {"runState": "RUN_STATE_RUNNING"}}, busy):  # at it again; then one question without an answer, before what I wrote is in the record
        monkeypatch.setattr(ad, "_rpc", rpc)
        ad._conv_cache.clear()
        [r] = svc.watch_check({"items": [w]})["results"]
        assert not r["done"]
        w["saw_running"] = r["saw_running"]


def test_an_error_without_words_does_not_say_none(tmp_path, monkeypatch):
    ad = AntigravityAdapter(base_dir=tmp_path)
    monkeypatch.setattr(ad, "discover_daemon", lambda: None)
    ag_log(tmp_path, {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>画图</USER_REQUEST>"}, {"type": "PLANNER_RESPONSE", "status": "ERROR"})
    assert "None" not in ad._tail_transcript_meta("c1")[2]


def test_antigravity_that_never_began_is_not_an_empty_page(tmp_path, monkeypatch):
    """It keeps no transcript then: what was written and why nothing came of it are asked for."""
    ad = AntigravityAdapter(base_dir=tmp_path)
    steps = [{"userInput": {"userResponse": "把二维码发我"}, "metadata": {"createdAt": "2026-12-23T14:57:41Z"}},
             {"errorMessage": {"error": {"userErrorMessage": "Agent execution terminated due to error.", "modelErrorMessage": "failed to construct executor: x"}}, "metadata": {"createdAt": "2026-12-23T14:57:42Z"}}]
    monkeypatch.setattr(ad, "discover_daemon", lambda: {"http_port": 1})
    monkeypatch.setattr(ad, "_rpc", lambda *a, **k: {"state": {"runState": "RUN_STATE_IDLE"}})
    monkeypatch.setattr(ad, "_ls", lambda d, method, payload, timeout=6.0: {"steps": steps})
    monkeypatch.setattr(ad, "_read_db_summary_one", lambda cid: {"title": "二维码", "step_count": len(steps)})
    monkeypatch.setattr(ax_bridge, "antigravity_status", lambda **k: {})
    assert ag_said(ad) == ("error", [(1, "user", "把二维码发我"), (2, "error", "它出错停下了。")])
    svc = HubService(adapters={"antigravity": ad})
    got = svc.watch_check({"items": [{"watch_id": "w", "tool": "antigravity", "session_id": "c1", "sent_at_ms": 1}]})["results"][0]
    assert got["done"] and got["kind"] == "error" and "出错" in got["preview"]
    # The next message gets it going: from there on there is a transcript, which begins in the middle.
    ag_log(tmp_path, {"step_index": 2, "type": "USER_INPUT", "content": "<USER_REQUEST>再试</USER_REQUEST>"}, {"step_index": 3, "type": "PLANNER_RESPONSE", "content": "好"})
    assert ag_said(ad) == ("idle", [(1, "user", "把二维码发我"), (2, "error", "它出错停下了。"), (3, "user", "再试"), (4, "assistant", "好")])


def test_antigravity_plan_is_shown_as_the_reply(tmp_path):
    logs = tmp_path / "brain" / "c1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\n做个方案\n</USER_REQUEST>"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "thinking": "想想", "tool_calls": [{"name": "exit_plan_mode", "args": {"plan": json.dumps("## 步骤\n1. 查")}}]},
        {"step_index": 2, "type": "GENERIC", "content": "Plan mode is off."},
        {"step_index": 3, "type": "PLANNER_RESPONSE", "content": "做完了"},
    ]
    (logs / "transcript.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    msgs = AntigravityAdapter(base_dir=tmp_path).read_session("c1")["messages"]
    assert [(m["markdown"], m.get("tag") or "") for m in msgs] == [("做个方案", ""), ("## 步骤\n1. 查", "方案"), ("做完了", "")]
    assert msgs[1]["thinking"] == "想想" and not msgs[2]["steps"]


def test_codex_scheduled_runs_are_readable():
    assert _heartbeat("普通") == ("普通", "")
    assert _heartbeat("<heartbeat>\n<automation_id>a</automation_id>\n<instructions>\n查一下\n</instructions></heartbeat>") == ("查一下", "定时任务")
    out = "<heartbeat><automation_id>a</automation_id><decision>DONT_NOTIFY</decision><message>没事</message></heartbeat>"
    assert _heartbeat(out) == ("没事", "定时任务 · 不用处理")
