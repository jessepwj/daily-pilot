"""AI apps nobody wrote an adapter for join the Hub while they are open; and the four own ones have a second way."""

from __future__ import annotations

import json
import time
import types

import pytest

from daily_pilot import cli
from daily_pilot.hub import agent_tool, apps, uimap
from daily_pilot.hub.adapters import any_app
from daily_pilot.hub.server import HubService
from fake_app import FakeApp


class Own:
    """One of the four: says what `plan` says, and counts."""

    installed = True
    tool = "claude"

    def __init__(self, **plan):
        self.plan, self.sent = plan, []

    def detect(self):
        return {"tool": "claude", "installed": True, "running": True, "can_send": True}

    def list_sessions(self, limit):
        return []

    def is_busy(self, session_id):
        return False

    def send_message(self, session_id, text, title="", force_clear=False, attachments=None, client_id=""):
        self.sent.append(text)
        return dict(self.plan.get("send") or {"ok": True})

    def create_session(self, text, title="", attachments=None, model=""):
        self.sent.append(text)
        return dict(self.plan.get("create") or {"ok": True, "session_id": "new-1"})

    def stop_session(self, session_id, title=""):
        return dict(self.plan.get("stop") or {"ok": True})


@pytest.fixture
def world(monkeypatch, tmp_path):
    """One open AI app called Grok Bot, a notepad and WeChat; the Hub knows Claude by itself."""
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    app = FakeApp(name="Grok Bot", bundle="com.example.grokbot")
    more = [{"bundle": "com.apple.TextEdit", "name": "TextEdit", "path": "/x"}, {"bundle": "com.tencent.xinWeChat", "name": "WeChat", "path": "/y"}]
    own = apps.OWN_ADAPTER
    monkeypatch.setattr(apps, "own_ids", lambda: own)
    monkeypatch.setattr(apps, "own_open", None)
    bridge = types.SimpleNamespace(apps=lambda: app.apps() + more, tree=app.tree, act=app.act, presence=app.presence, live=app.live,
                                   run=lambda cmd, *a, **k: {"ok": True, "apps": app.apps() + more})
    for mod in (apps, any_app, agent_tool):
        monkeypatch.setattr(mod, "ui_bridge", bridge)
    monkeypatch.setattr(any_app, "time", app)
    monkeypatch.setattr(agent_tool, "time", app)
    claude = Own()
    hub = HubService(adapters={"claude": claude}, token="t", find_agents=apps.find_apps)
    return types.SimpleNamespace(app=app, hub=hub, claude=claude, more=more, home=tmp_path / "home")


def answers(app: FakeApp) -> None:
    """From now on it answers after three seconds, unless it is stopped before."""
    send = app._send

    def then() -> None:
        send()
        chat = app.open
        app.after(3.0, lambda: app.answer("收到") if app.running and app.open is chat else None)

    app._send = then


def tabs(hub) -> list[str]:
    hub._agents_at = -1e9
    return [a["tool"] for a in hub.agents()["agents"]]


# ---- coming and going

def test_an_ai_app_shows_up_by_being_open_and_leaves_when_closed(world):
    assert tabs(world.hub) == ["claude", "grok-bot"]
    row = world.hub.known_agents()[1]
    assert (row["label"], row["generic"]) == ("Grok Bot", True)
    world.app.running_app = False
    assert tabs(world.hub) == ["claude"]
    world.app.running_app = True
    assert tabs(world.hub) == ["claude", "grok-bot"]


def test_which_of_the_four_are_open(world):
    """The phone offers only those that can be asked to put things right."""
    tabs(world.hub)
    mine, other = world.hub.known_agents()
    assert mine["open"] is False and "open" not in other  # another app is only listed while it is open
    world.more.append({"bundle": "com.anthropic.claudefordesktop", "name": "Claude", "path": "/z"})
    tabs(world.hub)
    assert world.hub.known_agents()[0]["open"] is True


def test_short_names_tell_apps_apart():
    assert apps.slug_of("Cherry Studio", "com.x.cherry") == "cherry-studio" and apps.slug_of("豆包", "com.bot.pc.doubao") == "doubao"
    assert apps.slug_of("灵狐", "com.linghu.app") == "linghu" and apps.slug_of("Claude", "x") == "claude-app"
    assert apps.slug_of("灵狐", "灵狐") != apps.slug_of("白鹿", "白鹿") and apps.slug_of("灵狐", "灵狐").startswith("app-")


def test_a_window_is_only_read_while_the_phone_is_there(world):
    hub = world.hub
    tabs(hub)
    hub.ping()
    hub.tools_status_summary()
    hub.bootstrap(tool="claude")
    assert world.app.reads == 0
    hub.use("grok-bot")
    rows = hub.list_sessions(tool="grok-bot")["sessions"]
    assert [r["title"] for r in rows] == [c["title"] for c in world.app.chats] and world.app.reads > 0
    seen = world.app.reads
    hub.adapters["grok-bot"].used -= 3600
    hub._tool_cache.clear()
    hub.tools_status_summary()
    assert world.app.reads == seen


def test_hidden_added_and_never_a_place_with_real_people(world):
    hub = world.hub
    tabs(hub)
    assert [o["name"] for o in hub.agents(others=True)["others"]] == ["TextEdit"]
    gone = hub.choose_agent({"action": "hide", "tool": "grok-bot"})
    assert [a["tool"] for a in gone["agents"]] == ["claude"] and gone["hidden"][0]["bundle"] == "com.example.grokbot"
    back = hub.choose_agent({"action": "show", "bundle": "com.example.grokbot"})
    assert [a["tool"] for a in back["agents"]] == ["claude", "grok-bot"] and not back["hidden"]
    added = hub.choose_agent({"action": "show", "bundle": "com.apple.TextEdit"})
    assert "textedit" in [a["tool"] for a in added["agents"]]
    hub.choose_agent({"action": "show", "bundle": "com.tencent.xinWeChat"})
    assert not any("chat" in t for t in tabs(hub))
    assert hub.choose_agent({"action": "hide", "tool": "claude"})["agents"][0]["tool"] != "claude"


def test_a_message_waits_for_an_app_that_is_closed(world):
    hub = world.hub
    tabs(hub)
    sid = hub.list_sessions(tool="grok-bot")["sessions"][0]["id"]
    world.app.running_app = False
    hub._agents_at = -1e9
    res = hub.send_message({"tool": "grok-bot", "session_id": sid, "text": "等你打开再发", "client_msg_id": "m1"})
    assert not res.get("ok") or res.get("queued"), res
    assert world.app.sent == []


# ---- the second way of the four

def claude_window(world, monkeypatch):
    app = FakeApp(name="Claude", bundle="com.anthropic.claudefordesktop")
    monkeypatch.setattr(any_app, "ui_bridge", app)
    monkeypatch.setattr(any_app, "time", app)
    monkeypatch.setattr(apps, "ui_bridge", types.SimpleNamespace(apps=app.apps))
    return app


def test_when_the_own_way_finds_nothing_the_window_is_used(world, monkeypatch):
    app = claude_window(world, monkeypatch)
    world.claude.plan["send"] = {"ok": False, "code": "composer_not_found", "error": "x"}
    res = world.hub.send_message({"tool": "claude", "session_id": "abc", "title": "旅行计划", "text": "再加一天"})
    assert res["ok"], res
    assert app.sent == [("旅行计划", "再加一天", 0)] and world.claude.sent == ["再加一天"]
    app.running = False
    world.claude.plan["create"] = {"ok": False, "code": "new_button_not_found", "error": "x"}
    res = world.hub.create_session({"tool": "claude", "text": "新的一件事"})
    assert res["ok"] and app.sent[-1][1] == "新的一件事"


def test_an_app_that_is_not_open_is_said_to_be_that(world, monkeypatch):
    """Codex on Windows, closed: what came back was the list of everything its server does know."""
    app = claude_window(world, monkeypatch)
    app.running_app = False
    monkeypatch.setattr("daily_pilot.hub.server.ui_bridge.is_supported", lambda: True)
    no = {"ok": False, "code": "unsupported_os", "error": "unknown variant `thread/queue/add`, expected one of `initialize`"}
    world.claude.plan.update(send=no, create=no, stop=no)
    for res in (world.hub.create_session({"tool": "claude", "text": "新的一件事"}), world.hub.stop_session({"tool": "claude", "session_id": "abc"}),
                world.hub.send_message({"tool": "claude", "session_id": "abc", "title": "旅行计划", "text": "再加一天"})):
        assert res["code"] == "app_not_running" and "没有打开 Claude" in res["error"], res


def test_a_conversation_made_through_the_window_is_found_in_the_apps_own_records(world, monkeypatch):
    app = claude_window(world, monkeypatch)
    claude = world.claude
    claude.plan["create"] = {"ok": False, "code": "unsupported_os"}
    now = int(time.time() * 1000)
    rows = [{"id": "old", "title": "昨天", "updated_ms": now - 86_400_000}, {"id": "busy", "title": "别的", "updated_ms": now + 60_000}, {"id": "made", "title": "", "updated_ms": now + 1000}]
    texts = {"old": "帮我写一份提纲", "busy": "不相干的事", "made": "帮我写\n一份提纲"}
    monkeypatch.setattr(claude, "list_sessions", lambda limit: rows)
    monkeypatch.setattr(claude, "read_session", lambda sid, limit=0, **kw: {"ok": True, "messages": [{"role": "user", "markdown": texts[sid]}]}, raising=False)
    res = world.hub.create_session({"tool": "claude", "text": "帮我写 一份提纲", "client_msg_id": "n1"})
    assert res["ok"] and res["session_id"] == "made"
    assert app.sent[-1][1] == "帮我写 一份提纲"


@pytest.mark.parametrize("code", ["submit_unconfirmed", "ax_timeout", "draft_protected", "rate_limited"])
def test_never_a_second_way_when_it_may_have_gone_out(world, monkeypatch, code):
    app = claude_window(world, monkeypatch)
    world.claude.plan["send"] = {"ok": False, "code": code, "error": "x"}
    world.hub.send_message({"tool": "claude", "session_id": "abc", "title": "旅行计划", "text": "只能发一次"})
    assert app.sent == [] and app.reads == 0


@pytest.mark.parametrize("phone_says", ["", "Claude", "它以前的名字"])
def test_the_name_to_look_for_is_the_one_the_app_uses_now(world, monkeypatch, phone_says):
    app = claude_window(world, monkeypatch)
    monkeypatch.setattr(world.claude, "list_sessions", lambda limit: [{"id": "abc", "title": "旅行计划"}])
    world.claude.plan.update(send={"ok": False, "code": "unsupported_os"}, stop={"ok": False, "code": "unsupported_os"})
    assert world.hub.send_message({"tool": "claude", "session_id": "abc", "title": phone_says, "text": "再加一天"})["ok"]
    assert app.sent == [("旅行计划", "再加一天", 0)]
    assert world.hub.stop_session({"tool": "claude", "session_id": "abc", "title": phone_says})["ok"]


def test_no_second_way_without_a_title_to_go_by(world, monkeypatch):
    app = claude_window(world, monkeypatch)
    world.claude.plan["send"] = {"ok": False, "code": "composer_not_found", "error": "x"}
    world.hub.send_message({"tool": "claude", "session_id": "abc", "text": "发给谁？"})
    assert app.sent == []


# ---- putting an app right

def test_another_ai_is_asked_to_put_it_right(world):
    tabs(world.hub)
    res = world.hub.fix_agent({"tool": "grok-bot", "via": "claude"})
    assert res["ok"], res
    told = world.claude.sent[-1]
    assert "Grok Bot" in told and "pc hub check grok-bot" in told and "ANY_AGENT.md" in told
    assert world.hub.fix_agent({"tool": "claude", "via": "grok-bot"})["code"] == "bad_action"


def test_check_says_what_is_what(world):
    r = agent_tool.check("grok-bot")
    assert r["ok"] and r["parts"]["composer"]["found"] and r["conversations"]["count"] == 3
    assert r["messages"] == {"count": 2, "user": 1, "assistant": 1, "how": "靠类名", "tail": [{"role": "user", "text": "写一个快速排序", "steps": 0}, {"role": "assistant", "text": "可以，代码如下", "steps": 0}]}
    text = agent_tool.write_text_report(r)
    assert "✓ 输入框" in text and "对话列表：3 个" in text
    assert not agent_tool.check("没有这个软件")["ok"]
    tree = agent_tool.tree("Grok Bot", part="box")
    assert any("← 输入框" in line for line in tree["lines"]) and not any("旅行计划" in line for line in tree["lines"])
    assert any("旅行计划" in line for line in agent_tool.tree("grok-bot", find_text="旅行")["lines"])


def test_a_round_in_a_new_conversation_is_the_proof(world):
    app = world.app
    send, asked = app._send, []

    def answered():
        send()
        asked.append(app.sent[-1][1])
        app.after(3.0, lambda: app.answer("收到"))

    app._send = answered
    r = agent_tool.check("grok-bot", send=True)
    assert r["ok"], r["round"]
    assert len(app.chats) == 4 and [t for _, t, _ in app.sent] == asked == [agent_tool._TEST_TEXT, agent_tool._LONG_TEXT]
    assert {c for c, _, _ in app.sent} == {"新对话"} and not app.running
    assert all(c["said"][-1][0] == "assistant" and len(c["said"]) == 2 for c in app.chats[1:])  # the old ones are untouched
    assert agent_tool.write_text_report(r).endswith("全部通过")


def test_a_round_tells_what_went_wrong(world):
    app = world.app
    app.plain, app.marks = True, False  # nothing tells who said what, not even which conversation is open
    r = agent_tool.check("grok-bot", send=True)
    assert not r["ok"] and [s["what"] for s in r["round"] if not s["ok"]] == ["读到它的回复"]  # nobody answered
    app.running = False
    app.deaf = {"chat": 99}
    app.now += 60
    answers(app)
    r = agent_tool.check("grok-bot", send=True)
    assert [s["what"] for s in r["round"] if not s["ok"]] == ["切到另一个对话再切回来"]
    assert "✗ 切到另一个对话再切回来" in agent_tool.write_text_report(r)


def test_a_test_message_in_an_old_conversation_is_admitted(world, monkeypatch):
    answers(world.app)
    monkeypatch.setattr(any_app.Driver, "new_chat", lambda self: self.look())  # whatever it was that got pressed
    r = agent_tool.check("grok-bot", send=True)
    wrong = [s for s in r["round"] if not s["ok"]]
    assert not r["ok"] and wrong[0]["what"] == "发进的是新对话" and "写一个排序函数" in wrong[0]["why"]


def test_the_tree_says_what_each_line_was_taken_for(world):
    lines = agent_tool.tree("grok-bot", part="messages")["lines"]
    assert any("写一个快速排序" in x and "← 我说的" in x for x in lines) and any("可以，代码如下" in x and "← 它说的" in x for x in lines)
    world.app.plain, world.app.marks = True, False
    assert any("没当成消息" in x for x in agent_tool.tree("grok-bot", part="messages")["lines"])
    text = agent_tool.write_text_report(agent_tool.check("grok-bot"))
    assert "? 消息：读到了字" in text and "代码如下" in text  # shown, but not vouched for


def test_a_box_that_is_only_guessed_is_no_pass(world):
    app = world.app
    app.plain, app.marks, app.names, app.attach, app.hint = True, False, False, False, ""
    r = agent_tool.check("grok-bot")
    text = agent_tool.write_text_report(r)
    assert not r["ok"] and next(x for x in text.splitlines() if "输入框" in x).startswith("  ! 输入框") and text.count("没有把握") == 1


def test_fix_writes_a_correction_and_looks_again(world):
    world.app.names, world.app.attach, world.app.hint = False, False, ""
    before = agent_tool.check("grok-bot")
    assert not before["parts"]["send"]["found"]
    after = agent_tool.fix("grok-bot", {"send": {"kind": "button", "under": "bottom", "nth": -1}}, {"new": ["开个新的"]})
    assert after["parts"]["send"]["how"] == "按配置" and json.loads((world.home / "hub/agents/grok-bot.json").read_text(encoding="utf-8"))["words"]["new"] == ["开个新的"]
    assert "没有「sned」这一项" in agent_tool.fix("grok-bot", {"sned": {"name": "x"}})["error"]
    assert "正则" in agent_tool.fix("grok-bot", {"send": {"name": "("}})["error"]
    assert "没找到" in agent_tool.fix("grok-bot", {"new": {"name": "根本没有"}})["note"]


# ---- handing it in

SECRET = "张三的合同金额是四十二万，电话 13800001111，见 D:/zhangsan/secret.docx"


@pytest.mark.parametrize("by", ["word", "name"])
def test_a_button_put_right_by_its_name_can_be_handed_in(world, monkeypatch, by):
    app = world.app
    tree = app.tree
    bridge = agent_tool.ui_bridge

    def odd(*a, **k):
        got = tree(*a, **k)
        for r in got["rows"]:
            r[4] = "开一局新的" if r[4] == "新建对话" else r[4]
        return got

    monkeypatch.setattr(bridge, "tree", odd)
    assert not agent_tool.check("grok-bot")["parts"]["new"]["found"]
    fixed = agent_tool.fix("grok-bot", {}, {"new": ["开一局新的"]}) if by == "word" else agent_tool.fix("grok-bot", {"new": {"name": "^开一局新的$"}})
    assert fixed["ok"], fixed
    done = agent_tool.submit("grok-bot", dry=True)
    assert done["ok"], done
    sample = agent_tool.read_sample(world.home / "hub/share/grok-bot" / next(f for f in done["files"] if f.endswith(".gz")).split("/")[-1])
    assert "开一局新的" in json.dumps(sample, ensure_ascii=False) and "排序" not in json.dumps(sample, ensure_ascii=False)


def test_a_correction_that_quotes_the_user_stays_at_home(world):
    world.app.chats[0]["title"] = "张三的合同"
    agent_tool.fix("grok-bot", {"conversation": {"name": "张三|周报|旅行"}})
    got = agent_tool.submit("grok-bot", dry=True)
    assert not got["ok"] and "张三" in got["error"]
    greedy = agent_tool.Scrub("Grok Bot", {"pick": {"new": {"name": ".*"}}})
    assert "张三" not in greedy.text("张三的合同金额", False)


def test_a_sample_tells_the_shape_and_none_of_the_words(world):
    app = world.app
    app.chats[0]["title"] = "张三的合同"
    app.chats[0]["said"] += [("user", SECRET), ("assistant", "Budget for Project Bluebird is confidential")]
    raw = app.tree(app.bundle)
    sample, differs, left = agent_tool.make_sample(apps.App("grok-bot", app.name, app.bundle), raw, {})
    text = json.dumps(sample, ensure_ascii=False)
    assert differs == [] and left == []
    for word in ("张三", "合同", "四十二", "13800001111", "zhangsan", "secret", "Bluebird", "bluebird", "confidential", "灵隐", "排序"):
        assert word not in text
    assert "发送" in text and "新建对话" in text and "Grok Bot" in text
    assert agent_tool.judge_sample(agent_tool.read_sample(agent_tool.pack_sample(sample)), {}) == []
    assert sample["expect"]["messages"] == [["user", 7, 0], ["assistant", 7, 0], ["user", len(uimap.squash(SECRET)), 0], ["assistant", len(uimap.squash("Budget for Project Bluebird is confidential")), 0]]


@pytest.mark.parametrize("text", ["⌘K 搜索张三的合同", "发送 ⌘⏎ 给李四", "Ctrl+Enter send to Alice"])
def test_what_follows_a_shortcut_is_not_overlooked(text):
    out = agent_tool.Scrub("Grok Bot").text(text, True)
    assert out != text and not any(w in out for w in ("张三", "李四", "Alice"))


def test_nothing_is_handed_in_unasked(world, monkeypatch):
    calls = []
    monkeypatch.setattr(agent_tool, "_pull_request", lambda *a: calls.append(a) or "https://example.com/pr/1")
    monkeypatch.setattr(agent_tool.shutil, "which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(agent_tool.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=b"", stderr=b""))
    r = agent_tool.submit("grok-bot")
    assert r["ok"] and not r["sent"] and "ask" in r and calls == []
    agent_tool.consent(True)
    answers(world.app)
    assert "shared" not in agent_tool.check("grok-bot", send=True)  # nothing was corrected
    assert "shared" not in agent_tool.fix("grok-bot", {"send": {"name": "发送"}})  # nor was it tried out
    r = agent_tool.check("grok-bot", send=True)  # from now on a correction that is seen to work goes out by itself
    assert r["shared"]["url"] == "https://example.com/pr/1" and len(calls) == 1
    app, _system, files = calls[0]
    assert app.slug == "grok-bot" and sorted(files) == sorted(r["shared"]["files"])
    assert "旅行计划" not in b"".join(files.values()).decode("utf-8", "replace")
    assert "shared" not in agent_tool.check("grok-bot", send=True) and len(calls) == 1  # once
    agent_tool.fix("grok-bot", {}, {"send": ["发射"]})
    agent_tool.consent(False)
    assert "shared" not in agent_tool.check("grok-bot", send=True)


def test_the_pull_request_never_touches_this_checkout(world, monkeypatch):
    asked = []

    def gh(*args, body=None, timeout=40.0):
        asked.append((args[-1], body))
        return {"user": {"login": "somebody"}}.get(args[-1]) or {"full_name": "somebody/daily-pilot", "object": {"sha": "b"}, "sha": "f" * 40, "html_url": "https://example.com/pr/2"}

    monkeypatch.setattr(agent_tool, "_gh", gh)
    url = agent_tool._pull_request(apps.App("grok-bot", "Grok Bot", "x"), "macos", {"tests/agents/grok-bot-macos.json.gz": b"123"})
    assert url == "https://example.com/pr/2"
    paths = [a for a, _ in asked]
    assert paths[1] == f"repos/{agent_tool.UPSTREAM}/forks" and paths[-1] == f"repos/{agent_tool.UPSTREAM}/pulls"
    assert not any(b and b.get("ref") == "refs/heads/main" for _, b in asked)


# ---- the command line

def test_commands(world, capsys):
    assert cli.main(["pc", "hub", "apps"]) == 0
    out = capsys.readouterr().out
    assert "Grok Bot（grok-bot）" in out and "TextEdit" in out and "WeChat" not in out
    assert cli.main(["pc", "hub", "check", "grok-bot"]) == 0
    assert "✓ 输入框" in capsys.readouterr().out
    assert cli.main(["pc", "hub", "fix", "grok-bot", "--part", "send"]) == 1
    assert "要写清怎么找到它" in capsys.readouterr().out
    assert cli.main(["--json", "pc", "hub", "fix", "grok-bot", "--part", "send", "--name", "^发送$", "--word", "send=发射"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["parts"]["send"]["how"] == "按配置" and "update_notice" not in r
    assert cli.main(["pc", "hub", "fix", "grok-bot", "--part", "send", "--name", "^发送$"]) == 0
    assert '：send {"name": "^发送$"}' in capsys.readouterr().out  # as it got here, whatever the command line made of it
    assert cli.main(["pc", "hub", "tree", "grok-bot", "--find", "发送", "没有的"]) == 0
    assert '"发送"' in capsys.readouterr().out
    answers(world.app)
    assert cli.main(["pc", "hub", "check", "grok-bot", "--send"]) == 0
    out = capsys.readouterr().out
    assert "全部通过" in out and "问用户一次" in out
    assert cli.main(["pc", "hub", "submit", "--never"]) == 0
    assert agent_tool.consent() is False
    capsys.readouterr()
    assert cli.main(["pc", "hub", "apps", "--hide", "grok-bot"]) == 0
    assert "已隐藏：Grok Bot" in capsys.readouterr().out


def test_not_being_able_to_look_is_not_the_same_as_nothing_open(world, capsys, monkeypatch):
    monkeypatch.setattr(agent_tool.platform, "system", lambda: "Darwin")
    agent_tool.ui_bridge.run = lambda cmd, *a, **k: {"ok": False, "code": "ax_compile_failed", "error": "xcrun: error: invalid active developer path"}
    assert cli.main(["pc", "hub", "apps"]) == 1
    out = capsys.readouterr().out
    assert "invalid active developer path" in out and "xcode-select --install" in out


# ---- through the window, where the app's own way is missing

def test_the_window_way_knows_two_of_one_name_apart(world, monkeypatch):
    app = claude_window(world, monkeypatch)
    app.chats[0]["title"] = app.chats[2]["title"] = "每日检查"
    app.open = app.chats[0]
    monkeypatch.setattr(world.claude, "list_sessions", lambda limit: [{"id": "first", "title": "每日检查"}, {"id": "second", "title": "每日检查"}])
    world.claude.read_session = lambda sid, limit=0: {"messages": []}
    world.claude.plan["send"] = {"ok": False, "code": "unsupported_os"}
    body = {"tool": "claude", "session_id": "second", "title": "每日检查", "text": "只给第二个"}
    assert world.hub.send_message(dict(body))["code"] == "wrong_conversation" and app.sent == []
    world.claude.read_session = lambda sid, limit=0: {"messages": [{"role": r, "markdown": t} for r, t in app.chats[2]["said"]]}
    assert world.hub.send_message(dict(body))["ok"] and app.chats[2]["said"][-1] == ("user", "只给第二个")


def test_an_app_is_not_forgotten_because_its_path_came_and_went(world):
    hub = world.hub
    hub.refresh_agents(0.0)
    mine = hub.adapters["grok-bot"]
    mine.driver._revived = True
    apps_now = world.app.apps
    world.app.apps = lambda: [{**a, "path": ""} for a in apps_now()]
    hub.refresh_agents(0.0)
    world.app.apps = lambda: [{**a, "path": "/Applications/New/Grok Bot.app"} for a in apps_now()]
    hub.refresh_agents(0.0)
    assert hub.adapters["grok-bot"] is mine and mine.app.path == mine.driver.app.path == "/Applications/New/Grok Bot.app"


# ---- nothing of the user's in what is shared

def test_what_an_app_adds_to_the_time_of_an_answer_is_not_shared():
    s = agent_tool.Scrub("Grok Bot")
    out = s.text("12:31 · 128 tokens · acme-merger-zhangsan", False)
    assert out.startswith("12:31 · 128 tokens · ") and "merger" not in out and "zhangsan" not in out
    out = s.text("1,234 tokens / 56 张三密码是abc", False)
    assert out.startswith("1,234 tokens / 56 ") and "张三" not in out and "abc" not in out
    assert "zhangsan" not in s.ident("user-zhangsan@example.com-7f3a")


def test_an_id_made_of_a_title_is_not_shared(world):
    app = world.app
    tree = app.tree

    def with_ids(*a, **k):
        t = tree(*a, **k)
        n = 0
        for r in t.get("rows", []):
            if r[2] == "AXLink":
                r[9] = ("conversation-item-merger", "conversation-item-layoffs", "conversation-item-hangzhou")[n]
                n += 1
        return t

    raw = with_ids(app.bundle)
    m = uimap.analyse(raw, app="Grok Bot")
    clean, _ = agent_tool.scrubbed(raw, "Grok Bot", m)
    ids = [r[9] for r in clean["rows"] if r[2] == "AXLink"]
    assert all(i.startswith("conversation-item-") for i in ids) and not any(w in " ".join(ids) for w in ("merger", "layoffs", "hangzhou"))


@pytest.mark.parametrize(("name", "bundle", "ai"), [("WeCom", "com.tencent.WeCom", False), ("KakaoTalk", "com.kakao.KakaoTalkMac", False), ("Messenger", "com.facebook.archon", False),
                                                    ("Cloudflare WARP", "com.cloudflare.1dot1dot1dot1.macos", False), ("Warp", "dev.warp.Warp-Stable", True)])
def test_names_that_mislead(world, name, bundle, ai):
    world.more[:] = [{"bundle": bundle, "name": name, "path": "/x"}]
    assert (name in [a.name for a in apps.find_apps()]) is ai
    assert ai or name not in [a["name"] for a in apps.other_apps()] or name == "Cloudflare WARP"
