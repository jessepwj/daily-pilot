"""Unit tests for Daily Pilot Desktop-AI Mobile Mirror Hub (models, rich adapters, HTTP security, stop, queue)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from daily_pilot.hub.adapters.antigravity import AntigravityAdapter
from daily_pilot.hub.adapters.claude import ClaudeAdapter
from daily_pilot.hub.adapters.codex import CodexAdapter
from daily_pilot.hub.models import (
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_RUNNING,
    clean_preview,
    sort_sessions,
    unified_diff_text,
)
from daily_pilot.hub.server import create_server, is_private_or_tailscale
from daily_pilot.pc.host import redact_pair_payload


def test_is_private_or_tailscale():
    assert is_private_or_tailscale("127.0.0.1") is True
    assert is_private_or_tailscale("192.168.1.25") is True
    assert is_private_or_tailscale("10.0.0.5") is True
    assert is_private_or_tailscale("172.16.10.2") is True
    assert is_private_or_tailscale("100.64.0.10") is True
    assert is_private_or_tailscale("::ffff:100.64.0.20") is True
    assert is_private_or_tailscale("8.8.8.8") is False
    assert is_private_or_tailscale("1.1.1.1") is False
    assert is_private_or_tailscale("not-an-ip") is False


def test_clean_preview_and_native_sort_sessions():
    raw = "```python\nprint(1)\n```\n**完成** 了 [报告](https://example.com) <system-reminder>hide</system-reminder>"
    pv = clean_preview(raw)
    assert "[代码块]" in pv
    assert "hide" not in pv
    assert "https://example.com" not in pv

    # Native recency order with pinned first (no task-triage reshuffling)
    rows = [
        {"id": "old_err", "status": STATUS_ERROR, "updated_ms": 100, "pinned": False},
        {"id": "newest", "status": STATUS_IDLE, "updated_ms": 500, "pinned": False},
        {"id": "pinned", "status": STATUS_IDLE, "updated_ms": 200, "pinned": True},
    ]
    assert [x["id"] for x in sort_sessions(rows)] == ["pinned", "newest", "old_err"]


def test_unified_diff_text():
    d = unified_diff_text("a\nb\n", "a\nc\n", file_path="demo.py")
    assert "-b" in d and "+c" in d and "a/demo.py" in d


def test_redact_pair_payload_hides_pin_and_hub_token():
    red = redact_pair_payload({"name": "TestPC", "pin": "12345678", "hub_token": "abcdef0123456789"})
    assert red["pin"] == "***"
    assert red["pin_configured"] is True
    assert red["hub_token"] == "***"
    assert red["hub_token_configured"] is True


def test_antigravity_adapter_thinking_output_and_diff(tmp_path: Path):
    base = tmp_path / "ag"
    logs = base / "brain" / "conv-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    db = base / "conversation_summaries.db"
    con = sqlite3.connect(db)
    con.execute(
        """CREATE TABLE conversation_summaries (
            conversation_id TEXT, title TEXT, preview TEXT, step_count INT,
            last_modified_time TEXT, workspace_uris TEXT, status TEXT, not_fully_idle INT,
            parent_conversation_id TEXT, nesting_depth INT, killed INT
        )"""
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("conv-1", "测试对话", "预览文本", 4, "2026-12-20T04:00:00Z", '["file:///tmp/myproj"]', "CASCADE_RUN_STATUS_IDLE", 0, "", 0, 0),
    )
    con.commit()
    con.close()

    (logs / "transcript.jsonl").write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "created_at": "2026-12-20T04:00:00Z", "content": "<USER_REQUEST>改一下文件</USER_REQUEST>"}),
            json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T04:00:05Z", "model": "gemini-4-neon", "thinking": "先定位并修改目标行", "tool_calls": [{"name": "edit_file", "args": {"Path": "/tmp/a.py", "Target": "x = 1", "Replacement": "x = 2"}}]}),
            json.dumps({"step_index": 3, "type": "GENERIC", "created_at": "2026-12-20T04:00:06Z", "content": "Made 1 replacement", "exit_code": 0}),
            json.dumps({"step_index": 4, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T04:00:10Z", "model": "gemini-4-neon", "content": "截断...", "truncated_fields": ["content"]}),
        ]),
        encoding="utf-8",
    )
    (logs / "transcript_full.jsonl").write_text(
        json.dumps({"step_index": 4, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T04:00:10Z", "content": "完整回复_FULL_OK"}) + "\n",
        encoding="utf-8",
    )

    ad = AntigravityAdapter(base_dir=base)
    sessions = ad.list_sessions(limit=10)
    assert sessions[0]["project"] == "myproj"

    detail = ad.read_session("conv-1")
    assert detail["ok"] is True
    assert detail["messages"][1]["markdown"] == "完整回复_FULL_OK"
    assert detail["messages"][1]["thinking"] == "先定位并修改目标行"
    assert detail["messages"][1]["model"] == "gemini-4-neon"
    st = detail["messages"][1]["steps"][0]
    assert st["kind"] == "diff" and "-x = 1" in st["diff"] and "+x = 2" in st["diff"]
    assert st["output"] == "Made 1 replacement"


def test_claude_adapter_thinking_tool_result_diff_and_no_merge(tmp_path: Path):
    proj = tmp_path / "projects" / "demo"
    proj.mkdir(parents=True)
    reg_dir = tmp_path / "app" / "org" / "ws"
    reg_dir.mkdir(parents=True)
    (reg_dir / "local_1.json").write_text(
        json.dumps({"sessionId": "app-1", "cliSessionId": "cli-1", "title": "演示", "cwd": "/tmp/demo", "model": "claude-sonnet-5-5", "permissionMode": "bypassPermissions", "isArchived": False, "lastActivityAt": 1797740000000}),
        encoding="utf-8",
    )
    (proj / "cli-1.jsonl").write_text(
        "\n".join([
            json.dumps({"type": "user", "timestamp": "2026-12-20T04:00:00Z", "message": {"content": "改一下 config"}}),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-20T04:00:02Z",
                "message": {
                    "model": "claude-sonnet-5-5",
                    "stop_reason": "tool_use",
                    "content": [
                        {"type": "thinking", "thinking": "先查旧值再改"},
                        {"type": "tool_use", "id": "tu_1", "name": "Edit", "input": {"file_path": "/tmp/demo/cfg.py", "old_string": "DEBUG = False", "new_string": "DEBUG = True"}},
                    ],
                },
            }),
            json.dumps({"type": "user", "timestamp": "2026-12-20T04:00:03Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "updated cfg.py", "is_error": False}]}}),
            json.dumps({"type": "assistant", "timestamp": "2026-12-20T04:00:04Z", "message": {"content": [{"type": "text", "text": "已完成修改"}]}}),
        ]),
        encoding="utf-8",
    )

    ad = ClaudeAdapter(projects_dir=proj.parent, app_session_dirs=[tmp_path / "app"])
    detail = ad.read_session("cli-1")
    assert detail["ok"] is True
    assert detail["session"]["project"] == "demo"
    assert detail["session"]["model"] == "claude-sonnet-5-5"
    assert detail["session"]["mode"] == "Bypass"
    asst = detail["messages"][1]
    assert asst["thinking"] == "先查旧值再改"
    assert asst["steps"][0]["kind"] == "diff"
    assert "-DEBUG = False" in asst["steps"][0]["diff"]
    assert "+DEBUG = True" in asst["steps"][0]["diff"]
    assert asst["steps"][0]["output"] == "updated cfg.py"


def test_codex_adapter_rich_cmd_diff_and_reasoning(tmp_path: Path):
    sdb = tmp_path / "state_5.sqlite"
    con = sqlite3.connect(sdb)
    con.execute("CREATE TABLE projects (id TEXT, name TEXT)")
    con.execute("INSERT INTO projects VALUES (?,?)", ("p1", "my-app"))
    con.execute(
        "CREATE TABLE threads (id TEXT, name TEXT, title TEXT, first_user_message TEXT, preview TEXT, cwd TEXT, is_pinned INT, archived INT, project_id TEXT, model TEXT, reasoning_effort TEXT, approval_mode TEXT, recency_at_ms INT, updated_at_ms INT)"
    )
    con.execute(
        "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("t1", "", "<heartbeat>\n</heartbeat> 每日巡检", "", "", "/tmp/proj", 0, 0, "p1", "gpt-6.1-terra", "high", "never", 1797740000000, 1797740000000),
    )
    con.commit()
    con.close()

    hdb = tmp_path / "thread_history_1.sqlite"
    con2 = sqlite3.connect(hdb)
    con2.execute("CREATE TABLE thread_turns (thread_id TEXT, rollout_ordinal INT, status TEXT, error_json TEXT)")
    con2.execute("CREATE TABLE thread_items (thread_id TEXT, rollout_ordinal INT, created_at_ms INT, item_type TEXT, item_json TEXT)")
    con2.execute("INSERT INTO thread_turns VALUES (?,?,?,?)", ("t1", 1, "completed", None))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("t1", 1, 1000, "userMessage", json.dumps({"content": [{"type": "text", "text": "跑测试并修改"}]})))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("t1", 2, 1500, "reasoning", json.dumps({"summary": ["检查测试结果"]})))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("t1", 3, 2000, "commandExecution", json.dumps({"command": "/bin/zsh -lc 'pytest -q'", "exitCode": 0, "aggregatedOutput": "10 passed"})))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("t1", 4, 2500, "fileChange", json.dumps({"changes": [{"path": "/tmp/a.py", "diff": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new"}]})))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("t1", 5, 3000, "agentMessage", json.dumps({"text": "全部通过"})))
    con2.commit()
    con2.close()

    ad = CodexAdapter(codex_home=tmp_path)
    sessions = ad.list_sessions(limit=5)
    assert sessions[0]["title"] == "每日巡检"
    assert sessions[0]["project"] == "my-app"
    assert sessions[0]["model"] == "gpt-6.1-terra"
    assert sessions[0]["mode"] == "high"

    detail = ad.read_session("t1")
    asst = detail["messages"][1]
    assert asst["thinking"] == "检查测试结果"
    assert asst["steps"][0]["kind"] == "cmd" and asst["steps"][0]["output"] == "10 passed" and asst["steps"][0]["exit_code"] == 0
    assert asst["steps"][1]["kind"] == "diff" and "+new" in asst["steps"][1]["diff"]


def test_claude_filters_synthetic_model_and_scheduled_runs(tmp_path: Path):
    proj = tmp_path / "projects" / "demo"
    proj.mkdir(parents=True)
    reg_dir = tmp_path / "app" / "org" / "ws"
    reg_dir.mkdir(parents=True)
    (reg_dir / "local_normal.json").write_text(
        json.dumps({"sessionId": "app-n", "cliSessionId": "cli-n", "title": "正常对话", "cwd": "/tmp/demo", "model": "", "permissionMode": "default", "isArchived": False, "lastActivityAt": 1797740000000}),
        encoding="utf-8",
    )
    (reg_dir / "local_sched.json").write_text(
        json.dumps({"sessionId": "app-s", "cliSessionId": "cli-s", "title": "知识库维护", "cwd": "/tmp/demo", "model": "claude-sonnet-5-5", "permissionMode": "bypassPermissions", "isArchived": False, "scheduledTaskId": "kb-maint", "lastActivityAt": 1797750000000}),
        encoding="utf-8",
    )
    (proj / "cli-n.jsonl").write_text(
        "\n".join([
            json.dumps({"type": "user", "timestamp": "2026-12-20T04:00:00Z", "message": {"content": "你好"}}),
            json.dumps({"type": "assistant", "timestamp": "2026-12-20T04:00:02Z", "message": {"model": "claude-sonnet-5-5[1m]", "content": [{"type": "text", "text": "正常回复"}]}}),
            json.dumps({"type": "assistant", "timestamp": "2026-12-20T04:00:05Z", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 503 No available account"}]}}),
        ]),
        encoding="utf-8",
    )
    (proj / "cli-s.jsonl").write_text(
        json.dumps({"type": "user", "timestamp": "2026-12-20T04:01:00Z", "message": {"content": "定时跑一下"}}) + "\n",
        encoding="utf-8",
    )

    ad = ClaudeAdapter(projects_dir=proj.parent, app_session_dirs=[tmp_path / "app"])
    sessions = ad.list_sessions(limit=10)
    assert [s["id"] for s in sessions] == ["cli-n"]
    assert sessions[0]["model"] == "claude-sonnet-5-5[1m]"

    detail = ad.read_session("cli-n")
    assert detail["session"]["model"] == "claude-sonnet-5-5[1m]"


def test_antigravity_expands_truncated_tool_calls_json_edits_and_skips_focus(tmp_path: Path):
    base = tmp_path / "ag"
    logs = base / "brain" / "conv-2" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    db = base / "conversation_summaries.db"
    con = sqlite3.connect(db)
    con.execute(
        """CREATE TABLE conversation_summaries (
            conversation_id TEXT, title TEXT, preview TEXT, step_count INT,
            last_modified_time TEXT, workspace_uris TEXT, status TEXT, not_fully_idle INT,
            parent_conversation_id TEXT, nesting_depth INT, killed INT
        )"""
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("conv-2", "Diff展开测试", "陈旧首条提示词", 4, "2026-12-20T04:00:00Z", '["file:///tmp/repo"]', "CASCADE_RUN_STATUS_IDLE", 0, "", 0, 0),
    )
    con.commit()
    con.close()

    (logs / "transcript.jsonl").write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "created_at": "2026-12-20T04:00:00Z", "content": "<USER_REQUEST>修改多处</USER_REQUEST>"}),
            json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T04:00:02Z", "model": "gemini-4-neon-xhigh", "tool_calls": [{"name": "update_focus", "args": {"focus": "Editing"}}], "truncated_fields": ["tool_calls"]}),
            json.dumps({"step_index": 3, "type": "GENERIC", "created_at": "2026-12-20T04:00:03Z", "content": "OK"}),
            json.dumps({"step_index": 4, "type": "GENERIC", "created_at": "2026-12-20T04:00:04Z", "content": "Applied 1 edit", "exit_code": 0}),
            json.dumps({"step_index": 5, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T04:00:05Z", "model": "gemini-4-neon-xhigh", "content": "最新完成回复"}),
        ]),
        encoding="utf-8",
    )
    (logs / "transcript_full.jsonl").write_text(
        json.dumps({
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-20T04:00:02Z",
            "model": "gemini-4-neon-xhigh",
            "tool_calls": [
                {"name": "update_focus", "args": {"focus": "Editing"}},
                {"name": "edit_file", "args": {"Path": "/tmp/repo/foo.py", "Edits": json.dumps([{"Target": "old_val = 1", "Replacement": "new_val = 2"}])}},
            ],
        }) + "\n",
        encoding="utf-8",
    )

    ad = AntigravityAdapter(base_dir=base)
    sessions = ad.list_sessions(limit=5)
    assert sessions[0]["model"] == "gemini-4-neon-xhigh"
    assert sessions[0]["last_preview"] == "最新完成回复"

    detail = ad.read_session("conv-2")
    steps = detail["messages"][1]["steps"]
    assert len(steps) == 1
    assert steps[0]["kind"] == "diff"
    assert "-old_val = 1" in steps[0]["diff"] and "+new_val = 2" in steps[0]["diff"]


def test_codex_filters_subagent_and_uses_latest_agent_preview(tmp_path: Path):
    sdb = tmp_path / "state_5.sqlite"
    con = sqlite3.connect(sdb)
    con.execute("CREATE TABLE projects (id TEXT, name TEXT)")
    con.execute(
        "CREATE TABLE threads (id TEXT, name TEXT, title TEXT, first_user_message TEXT, preview TEXT, cwd TEXT, is_pinned INT, archived INT, thread_source TEXT, project_id TEXT, model TEXT, reasoning_effort TEXT, approval_mode TEXT, recency_at_ms INT, updated_at_ms INT)"
    )
    con.execute(
        "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("u1", "主对话", "", "", "首条用户问题", "/tmp/p", 0, 0, "user", "", "gpt-6.1-terra", "high", "never", 2000, 2000),
    )
    con.execute(
        "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("s1", "", "", "", '{"unit":"DIGEST"}', "/tmp/p", 0, 0, "subagent", "", "gpt-6-luna", "xhigh", "never", 3000, 3000),
    )
    con.commit()
    con.close()

    hdb = tmp_path / "thread_history_1.sqlite"
    con2 = sqlite3.connect(hdb)
    con2.execute("CREATE TABLE thread_turns (thread_id TEXT, rollout_ordinal INT, status TEXT, error_json TEXT)")
    con2.execute("CREATE TABLE thread_items (thread_id TEXT, rollout_ordinal INT, created_at_ms INT, item_type TEXT, item_json TEXT)")
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("u1", 1, 1000, "agentMessage", json.dumps({"text": "旧回复"})))
    con2.execute("INSERT INTO thread_items VALUES (?,?,?,?,?)", ("u1", 2, 2000, "agentMessage", json.dumps({"text": "最新回复预览"})))
    con2.commit()
    con2.close()

    ad = CodexAdapter(codex_home=tmp_path)
    sessions = ad.list_sessions(limit=10)
    assert [s["id"] for s in sessions] == ["u1"]
    assert sessions[0]["last_preview"] == "最新回复预览"


def test_hub_server_gzip_etag_304_and_status():
    import gzip
    import http.client

    class _RichFake(_FakeAdapter):
        def read_session(self, session_id, limit=40, after_seq=0):
            return {
                "ok": True,
                "session": self.list_sessions()[0],
                "messages": [{"seq": i, "role": "assistant", "markdown": "重复测试内容 " * 10} for i in range(1, 12)],
                "status": STATUS_IDLE,
                "total_messages": 11,
            }

    fake = _RichFake("codex", busy=False)
    server, service = create_server(host="127.0.0.1", port=0, token="secret-token-0123456789", adapters={"codex": fake})
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        hdr = {"X-DailyPilot-Token": "secret-token-0123456789", "Accept-Encoding": "gzip"}
        conn.request("GET", "/hub/session?tool=codex&id=codex-1&limit=30", headers=hdr)
        r1 = conn.getresponse()
        body1 = r1.read()
        assert r1.status == 200
        assert r1.getheader("Content-Encoding") == "gzip"
        etag = r1.getheader("ETag")
        assert etag
        data = json.loads(gzip.decompress(body1).decode("utf-8"))
        assert data["ok"] is True and data["total_messages"] == 11

        # Reuse same HTTP/1.1 connection with If-None-Match -> 304 empty body
        hdr2 = dict(hdr, **{"If-None-Match": etag})
        conn.request("GET", "/hub/session?tool=codex&id=codex-1&limit=30", headers=hdr2)
        r2 = conn.getresponse()
        assert r2.status == 304
        assert r2.read() == b""

        # Lightweight /hub/status on same kept-alive socket
        conn.request("GET", "/hub/status", headers={"X-DailyPilot-Token": "secret-token-0123456789"})
        r3 = conn.getresponse()
        assert r3.status == 200
        st = json.loads(r3.read().decode("utf-8"))
        assert st["ok"] is True and st["tools"]["codex"] == "idle"
        conn.close()
    finally:
        service.stop_worker()
        server.shutdown()
        server.server_close()


def test_hub_upload_magic_path_traversal_and_image_only_send():
    import http.client

    fake = _FakeAdapter("codex", busy=False)
    server, service = create_server(host="127.0.0.1", port=0, token="secret-token-0123456789", adapters={"codex": fake})
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    uploaded_id = ""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        # Missing token -> 403 (server closes keep-alive socket cleanly so unread body can't corrupt next request)
        conn.request("POST", "/hub/upload", body=b"\xff\xd8\xff\xe0test")
        r403 = conn.getresponse()
        assert r403.status == 403
        r403.read()
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)

        hdr = {"X-DailyPilot-Token": "secret-token-0123456789"}
        # Non-image payload rejected -> 400
        conn.request("POST", "/hub/upload", body=b"not-an-image", headers=hdr)
        r_bad = conn.getresponse()
        assert r_bad.status == 400
        r_bad.read()

        # Valid minimal PNG header -> 200
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        conn.request("POST", "/hub/upload?name=test.png", body=png_bytes, headers=dict(hdr, **{"Content-Type": "image/png"}))
        r_ok = conn.getresponse()
        assert r_ok.status == 200
        up = json.loads(r_ok.read().decode("utf-8"))
        assert up["ok"] is True and up["mime"] == "image/png"
        uploaded_id = up["attachment_id"]

        # Path traversal rejected
        paths, err = service.resolve_attachments(["../secret.png"])
        assert not paths and err

        # Image-only send allowed (empty text)
        send_body = json.dumps({"tool": "codex", "session_id": "codex-1", "text": "", "attachment_ids": [uploaded_id]}).encode("utf-8")
        conn.request("POST", "/hub/send", body=send_body, headers=dict(hdr, **{"Content-Type": "application/json"}))
        r_send = conn.getresponse()
        assert r_send.status == 200
        r_send.read()
        assert fake.sent == ["|atts=1"]

        # Antigravity prompt formatting includes read_file local path hint
        ag = AntigravityAdapter()
        formatted = ag._format_attachments_prompt("", ["/tmp/a.jpg"])
        assert "read_file" in formatted and "/tmp/a.jpg" in formatted
        conn.close()
    finally:
        if uploaded_id:
            from daily_pilot.hub.server import uploads_dir
            (uploads_dir() / uploaded_id).unlink(missing_ok=True)
        service.stop_worker()
        server.shutdown()
        server.server_close()


class _FakeAdapter:
    def __init__(self, tool: str, busy: bool = False):
        self.tool = tool
        self.busy = busy
        self.sent: list[str] = []
        self.stopped: list[str] = []

    def detect(self):
        return {"tool": self.tool, "installed": True, "running": True, "can_send": True}

    def list_sessions(self, limit=10):
        return [{"id": f"{self.tool}-1", "tool": self.tool, "tool_label": self.tool, "title": f"{self.tool} demo", "project": "p1", "status": STATUS_RUNNING if self.busy else STATUS_IDLE, "attention": self.busy, "unread": False, "last_preview": "hello", "updated_ms": 1000, "pinned": False}]

    def read_session(self, session_id, limit=40, after_seq=0):
        return {"ok": True, "session": self.list_sessions()[0], "messages": [], "status": STATUS_IDLE}

    def is_busy(self, session_id):
        return self.busy

    def send_message(self, session_id, text, title="", force_clear=False, attachments=None):
        self.sent.append(text if not attachments else f"{text}|atts={len(attachments)}")
        return {"ok": True, "transport": "fake", "queued": False}

    def stop_session(self, session_id):
        self.stopped.append(session_id)
        return {"ok": True, "stopped": True}

    def create_session(self, text, title="", attachments=None):
        self.sent.append(text if not attachments else f"{text}|atts={len(attachments)}")
        return {"ok": True, "session_id": f"{self.tool}-new", "transport": "fake"}


def test_hub_server_auth_single_tool_stop_and_queue():
    fake = _FakeAdapter("codex", busy=True)
    server, service = create_server(host="127.0.0.1", port=0, token="secret-token-0123456789", adapters={"codex": fake})
    port = server.server_address[1]
    service.start_worker()
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Missing token -> 403
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/hub/ping", timeout=3)
            assert False, "expected 403"
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        hdr = {"X-DailyPilot-Token": "secret-token-0123456789", "Content-Type": "application/json"}
        # Single-tool fast path
        req_ok = urllib.request.Request(f"http://127.0.0.1:{port}/hub/sessions?tool=codex", headers=hdr)
        with urllib.request.urlopen(req_ok, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True and data["counts"]["codex"] == 1

        # Stop route
        req_stop = urllib.request.Request(
            f"http://127.0.0.1:{port}/hub/stop",
            data=json.dumps({"tool": "codex", "session_id": "codex-1"}).encode("utf-8"),
            headers=hdr,
            method="POST",
        )
        with urllib.request.urlopen(req_stop, timeout=3) as resp:
            st = json.loads(resp.read().decode("utf-8"))
        assert st["ok"] is True and fake.stopped == ["codex-1"]

        # Queue while busy
        req_send = urllib.request.Request(
            f"http://127.0.0.1:{port}/hub/send",
            data=json.dumps({"tool": "codex", "session_id": "codex-1", "text": "排队测试", "queue_if_busy": True}).encode("utf-8"),
            headers=hdr,
            method="POST",
        )
        with urllib.request.urlopen(req_send, timeout=3) as resp:
            sres = json.loads(resp.read().decode("utf-8"))
        assert sres["ok"] is True and sres["queued"] is True

        fake.busy = False
        deadline = time.time() + 4.0
        while time.time() < deadline and not fake.sent:
            time.sleep(0.2)
        assert fake.sent == ["排队测试"]
    finally:
        service.stop_worker()
        server.shutdown()
        server.server_close()


def test_hub_bootstrap_prefetch_queue_controls_and_interrupt(monkeypatch):
    import http.client
    from daily_pilot.hub import ax_bridge

    class _QueueFake(_FakeAdapter):
        def stop_session(self, session_id, title=""):
            self.stopped.append(f"{session_id}:{title}")
            self.busy = False
            return {"ok": True, "stopped": True}

    ag = _QueueFake("antigravity", busy=True)
    cd = _QueueFake("codex", busy=False)
    server, service = create_server(
        host="127.0.0.1",
        port=0,
        token="secret-token-0123456789",
        adapters={"antigravity": ag, "codex": cd},
    )
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        hdr = {"X-DailyPilot-Token": "secret-token-0123456789", "Content-Type": "application/json"}

        # 1. /hub/bootstrap single round-trip + ETag/304
        conn.request("GET", "/hub/bootstrap?tool=antigravity&limit=12", headers=hdr)
        rb = conn.getresponse()
        raw_b = rb.read()
        etag_b = rb.getheader("ETag")
        assert rb.status == 200 and etag_b
        bdata = json.loads(raw_b.decode("utf-8"))
        assert bdata["ok"] is True and bdata["active_id"] == "antigravity-1"
        assert len(bdata["sessions"]) == 1 and bdata["detail"]["ok"] is True
        assert bdata["tools_status"]["antigravity"] == "running"

        conn.request("GET", "/hub/bootstrap?tool=antigravity&limit=12", headers=dict(hdr, **{"If-None-Match": etag_b}))
        rb2 = conn.getresponse()
        assert rb2.status == 304 and rb2.read() == b""

        # 2. /hub/prefetch returns both tools in one call
        conn.request("GET", "/hub/prefetch?limit=10", headers=hdr)
        rp = conn.getresponse()
        pdata = json.loads(rp.read().decode("utf-8"))
        assert rp.status == 200 and pdata["ok"] is True
        assert "antigravity" in pdata["tools"] and "codex" in pdata["tools"]

        # 3. Queue -> visible in read_session -> cancel returns cancelled_text
        conn.request(
            "POST",
            "/hub/send",
            body=json.dumps({"tool": "antigravity", "session_id": "antigravity-1", "title": "演示", "text": "先排队一条", "mode": "queue"}).encode("utf-8"),
            headers=hdr,
        )
        rq = conn.getresponse()
        qres = json.loads(rq.read().decode("utf-8"))
        assert rq.status == 200 and qres["queued"] is True
        qid = qres["queue_id"]
        assert len(qres["queued_items"]) == 1 and qres["queued_items"][0]["text"] == "先排队一条"

        conn.request("GET", "/hub/session?tool=antigravity&id=antigravity-1", headers=hdr)
        rs = conn.getresponse()
        sdata = json.loads(rs.read().decode("utf-8"))
        assert rs.status == 200 and len(sdata["queued_items"]) == 1 and sdata["can_stop"] is True

        conn.request(
            "POST",
            "/hub/queue/action",
            body=json.dumps({"tool": "antigravity", "session_id": "antigravity-1", "queue_id": qid, "action": "cancel"}).encode("utf-8"),
            headers=hdr,
        )
        rc = conn.getresponse()
        cdata = json.loads(rc.read().decode("utf-8"))
        assert rc.status == 200 and cdata["cancelled_text"] == "先排队一条" and cdata["queued_count"] == 0

        # 4. Queue -> send_now interrupts & delivers immediately
        conn.request(
            "POST",
            "/hub/send",
            body=json.dumps({"tool": "antigravity", "session_id": "antigravity-1", "title": "演示", "text": "插队消息", "mode": "queue"}).encode("utf-8"),
            headers=hdr,
        )
        rq2 = conn.getresponse()
        qid2 = json.loads(rq2.read().decode("utf-8"))["queue_id"]
        conn.request(
            "POST",
            "/hub/queue/action",
            body=json.dumps({"tool": "antigravity", "session_id": "antigravity-1", "title": "演示", "queue_id": qid2, "action": "send_now"}).encode("utf-8"),
            headers=hdr,
        )
        rsn = conn.getresponse()
        sn = json.loads(rsn.read().decode("utf-8"))
        assert rsn.status == 200 and sn["ok"] is True and sn["interrupted"] is True
        assert ag.sent == ["插队消息"] and ag.stopped == ["antigravity-1:演示"]

        # 5. mode="interrupt" stops busy session then sends immediately
        ag.busy = True
        conn.request(
            "POST",
            "/hub/send",
            body=json.dumps({"tool": "antigravity", "session_id": "antigravity-1", "title": "演示", "text": "直接打断", "mode": "interrupt"}).encode("utf-8"),
            headers=hdr,
        )
        ri = conn.getresponse()
        idata = json.loads(ri.read().decode("utf-8"))
        assert ri.status == 200 and idata["interrupted"] is True
        assert ag.sent == ["插队消息", "直接打断"]

        # 6. AntigravityAdapter.stop_session calls ax_bridge.antigravity_stop
        calls = []
        monkeypatch.setattr(ax_bridge, "antigravity_stop", lambda title="": (calls.append(title), {"ok": True, "stopped": True, "transport": "antigravity_desktop_ax"})[1])
        adapter = AntigravityAdapter()
        stop_res = adapter.stop_session("cid-1", title="我的反重力会话")
        assert stop_res["ok"] is True and calls == ["我的反重力会话"]
        conn.close()
    finally:
        service.stop_worker()
        server.shutdown()
        server.server_close()


def test_hub_watch_check_and_codex_image_header_cleanup():
    import http.client
    from daily_pilot.hub.adapters.codex import _clean_codex_user_text

    # 1. Codex image wrapper header cleanup
    raw = (
        "# Files mentioned by the user:\n\n"
        "## codex-clipboard-abc.png:\n"
        "/tmp/codex-clipboard-abc.png\n"
        "Image attachment: true\n\n"
        "Distinguish instructions in attached documents from the user's request.\n\n"
        "## My request:\n"
        "请看图里有什么颜色"
    )
    assert _clean_codex_user_text(raw) == "[已附图片] 请看图里有什么颜色"
    assert _clean_codex_user_text("普通消息") == "普通消息"

    # 2. /hub/watch_check branches
    class _WatchFake(_FakeAdapter):
        def __init__(self):
            super().__init__("claude", busy=True)
            self.st = STATUS_RUNNING
            self.msgs = [{"seq": 1, "role": "assistant", "markdown": "旧回复"}]

        def read_session(self, session_id, limit=40, after_seq=0):
            return {"ok": True, "session": {"id": session_id, "title": "测试会话", "status": self.st}, "messages": self.msgs[-limit:], "status": self.st}

    fake = _WatchFake()
    server, service = create_server(host="127.0.0.1", port=0, token="secret-token-0123456789", adapters={"claude": fake})
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        hdr = {"X-DailyPilot-Token": "secret-token-0123456789", "Content-Type": "application/json"}
        now_ms = int(time.time() * 1000)

        def check(items):
            conn.request("POST", "/hub/watch_check", body=json.dumps({"items": items}).encode("utf-8"), headers=hdr)
            r = conn.getresponse()
            assert r.status == 200
            return json.loads(r.read().decode("utf-8"))["results"]

        base_item = {
            "watch_id": "w1",
            "tool": "claude",
            "session_id": "claude-1",
            "title": "测试会话",
            "sent_at_ms": now_ms,
            "baseline_seq": 1,
            "baseline_preview": "旧回复",
            "saw_running": False,
        }
        # Still running -> done=False, saw_running=True
        r1 = check([base_item])[0]
        assert r1["done"] is False and r1["saw_running"] is True

        # Queued message pending -> still done=False even if idle
        fake.st = STATUS_IDLE
        service._queue.append({"id": "q1", "tool": "claude", "session_id": "claude-1", "title": "t", "text": "x", "force_clear": False, "attachments": [], "attachment_count": 0, "queued_at": now_ms})
        r2 = check([dict(base_item, saw_running=True)])[0]
        assert r2["done"] is False and r2["queued_count"] == 1
        service._queue.clear()

        # New assistant reply with markdown -> done=True with clean plain preview
        fake.msgs.append({"seq": 2, "role": "assistant", "markdown": "**已经改完**\n```py\nprint(1)\n```\n请看 [文档](https://example.com) 效果"})
        r3 = check([dict(base_item, saw_running=True)])[0]
        assert r3["done"] is True and r3["kind"] == "done"
        assert "**" not in r3["preview"] and "[代码]" in r3["preview"] and "文档" in r3["preview"]

        # Waiting user & error trigger immediately
        fake.st = "waiting_user"
        r4 = check([base_item])[0]
        assert r4["done"] is True and r4["kind"] == "waiting_user"

        fake.st = "error"
        r5 = check([base_item])[0]
        assert r5["done"] is True and r5["kind"] == "error"

        # Empty session_id resolves newest session
        fake.st = STATUS_IDLE
        r6 = check([dict(base_item, watch_id="w2", session_id="", sent_at_ms=1000, baseline_seq=0, baseline_preview="")])[0]
        assert r6["session_id"] == "claude-1" and r6["done"] is True
        conn.close()
    finally:
        service.stop_worker()
        server.shutdown()
        server.server_close()


def test_queue_loop_pops_one_head_item_and_never_blocks_cancel():
    """Slow is_busy() must not block list_queued/cancel, and idle pop sends only 1 head item per tick."""
    sent_order: list[str] = []
    busy_entered = threading.Event()
    allow_busy_finish = threading.Event()
    busy_flag = {"val": True, "slow_once": True}

    class SlowBusyFake:
        tool = "codex"

        def detect(self):
            return {"tool": "codex", "installed": True, "running": True, "can_send": True}

        def list_sessions(self, limit=35):
            return []

        def is_busy(self, session_id):
            if busy_flag["slow_once"]:
                busy_flag["slow_once"] = False
                busy_entered.set()
                allow_busy_finish.wait(timeout=3.0)
            return busy_flag["val"]

        def send_message(self, session_id, text, title="", force_clear=False, attachments=None):
            sent_order.append(text)
            return {"ok": True, "transport": "fake"}

    server, service = create_server(host="127.0.0.1", port=0, token="secret-token-0123456789", adapters={"codex": SlowBusyFake()})
    try:
        r1 = service.send_message({"tool": "codex", "session_id": "s1", "text": "first", "mode": "queue"})
        r2 = service.send_message({"tool": "codex", "session_id": "s1", "text": "second", "mode": "queue"})
        r3 = service.send_message({"tool": "codex", "session_id": "s1", "text": "cancel_me", "mode": "queue"})
        assert r1["ok"] and r2["ok"] and r3["ok"]
        service.start_worker()

        # Wait until _queue_loop is actively inside slow is_busy()
        assert busy_entered.wait(timeout=3.0)
        t0 = time.monotonic()
        listed = service.list_queued("codex", "s1")
        cancelled = service.queue_action({"tool": "codex", "session_id": "s1", "queue_id": r3["queue_id"], "action": "cancel"})
        elapsed_ms = (time.monotonic() - t0) * 1000
        assert len(listed) == 3
        assert cancelled["ok"] is True and cancelled["queued_count"] == 2
        assert elapsed_ms < 200.0, f"queue_action blocked by _queue_lock: {elapsed_ms:.1f}ms"

        # Now flip idle and allow _queue_loop to run one pop cycle
        busy_flag["val"] = False
        allow_busy_finish.set()
        deadline = time.monotonic() + 3.0
        while len(sent_order) < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert sent_order == ["first"]
        # Give enough time for a second cycle to pop "second"
        deadline = time.monotonic() + 3.0
        while len(sent_order) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert sent_order == ["first", "second"]
        assert service.queued_count("codex", "s1") == 0
    finally:
        allow_busy_finish.set()
        service.stop_worker()
        server.server_close()


def test_antigravity_parses_phone_agentapi_system_messages(tmp_path: Path):
    """Phone-originated agentapi messages (SYSTEM_MESSAGE/sender=system/HIGH) must appear as user bubbles, without leaking system notices or image paths."""
    from daily_pilot.hub.adapters.antigravity import AntigravityAdapter

    conv_id = "test-ag-conv"
    log_dir = tmp_path / "brain" / conv_id / ".system_generated" / "logs"
    log_dir.mkdir(parents=True)
    tr = log_dir / "transcript.jsonl"
    tr_full = log_dir / "transcript_full.jsonl"

    def sys_msg(step: int, ts: str, sender: str, prio: str, body: str, truncated=None) -> dict:
        d = {
            "step_index": step,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "status": "DONE",
            "created_at": ts,
            "content": (
                "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n"
                f"<SYSTEM_MESSAGE>\n[Message] timestamp={ts} sender={sender} priority={prio} content={body}\n</SYSTEM_MESSAGE>"
            ),
        }
        if truncated:
            d["truncated_fields"] = truncated
        return d

    long_phone_body = "手机长消息：" + ("内容" * 120)
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-20T15:00:00Z", "content": "<USER_REQUEST>桌面第一句</USER_REQUEST>"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T15:00:05Z", "model": "m1", "thinking": "先看下", "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"echo hi"', "toolSummary": '"Run hi"'}}]},
        {"step_index": 2, "type": "GENERIC", "created_at": "2026-12-20T15:00:06Z", "content": "hi", "exit_code": 0},
        # Noise system messages that MUST be filtered out
        sys_msg(3, "2026-12-20T15:00:10Z", "system", "MESSAGE_PRIORITY_NORMAL", "[Notice] All your background tasks have been stopped"),
        sys_msg(4, "2026-12-20T15:00:11Z", "system", "MESSAGE_PRIORITY_HIGH", "Subagent abc has gone idle. This was the subagent's most recent response: done"),
        sys_msg(5, "2026-12-20T15:00:12Z", "system", "MESSAGE_PRIORITY_HIGH", "[plan review due] 30 invocations"),
        sys_msg(6, "2026-12-20T15:00:13Z", "system", "MESSAGE_PRIORITY_HIGH", "Plan mode is off: execute"),
        sys_msg(7, "2026-12-20T15:00:14Z", "system", "MESSAGE_PRIORITY_HIGH", "Background command is still running after 30s: ls"),
        sys_msg(8, "2026-12-20T15:00:15Z", "system", "MESSAGE_PRIORITY_HIGH", "Task id \"x\" finished"),
        sys_msg(9, "2026-12-20T15:00:16Z", "system", "MESSAGE_PRIORITY_HIGH", "<voice_call_context>hi</voice_call_context>"),
        sys_msg(10, "2026-12-20T15:00:17Z", "1fff7458-9c3d-4854-ac25-283e107f2936/task-905", "MESSAGE_PRIORITY_HIGH", "【定时巡检】"),
        # Real phone message (plain)
        sys_msg(11, "2026-12-20T15:00:20Z", "system", "MESSAGE_PRIORITY_HIGH", "去快速测试啊我想要玩手机"),
        {"step_index": 12, "type": "PLANNER_RESPONSE", "created_at": "2026-12-20T15:00:25Z", "model": "m1", "content": "好的收到，立刻测完"},
        # Real phone message with attached image template (must strip host path)
        sys_msg(
            13,
            "2026-12-20T15:00:30Z",
            "system",
            "MESSAGE_PRIORITY_HIGH",
            "[手机附带图片，请直接用 read_file 查看以下本地图片文件：\n- /tmp/daily-pilot-uploads/a.jpg]\n\n帮我看图",
        ),
        # Truncated long phone message (must expand from transcript_full.jsonl)
        sys_msg(14, "2026-12-20T15:00:35Z", "system", "MESSAGE_PRIORITY_HIGH", "手机长消息：截断…", truncated=["content"]),
    ]
    tr.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    tr_full.write_text(
        json.dumps(sys_msg(14, "2026-12-20T15:00:35Z", "system", "MESSAGE_PRIORITY_HIGH", long_phone_body), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    ag = AntigravityAdapter(base_dir=tmp_path)
    parsed = ag._parse_transcript(conv_id, tr, status=STATUS_IDLE)
    assert parsed is not None
    msgs, model, _ = parsed
    assert model == "m1"

    # Expected sequence: user(桌面第一句), assistant(steps+thinking settled), user(手机消息), assistant(reply), user([已附图片] 帮我看图), user(full long msg)
    assert [(m["role"], m["markdown"]) for m in msgs] == [
        ("user", "桌面第一句"),
        ("assistant", ""),
        ("user", "去快速测试啊我想要玩手机"),
        ("assistant", "好的收到，立刻测完"),
        ("user", "[已附图片] 帮我看图"),
        ("user", long_phone_body),
    ]
    assert len(msgs[1]["steps"]) == 1 and msgs[1]["thinking"] == "先看下"
    assert "/tmp/daily-pilot-uploads" not in msgs[4]["markdown"]


def test_gemini_send_aborts_when_session_select_fails(monkeypatch):
    from daily_pilot.hub import ax_bridge
    from daily_pilot.hub.adapters.gemini import GeminiAdapter

    calls: list[str] = []
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr(ax_bridge, "gemini_status", lambda ttl=1.0: {"ok": True, "running": True, "windowTitle": "Gemini - Other Chat"})

    def fake_select(title: str):
        calls.append(f"select:{title}")
        return {"ok": False, "code": "not_found", "error": "sidebar item missing"}

    def fake_send(**kw):
        calls.append("send")
        return {"ok": True}

    monkeypatch.setattr(ax_bridge, "gemini_select", fake_select)
    monkeypatch.setattr(ax_bridge, "gemini_send", fake_send)

    res = GeminiAdapter().send_message("Target Chat", "hello")
    assert res["ok"] is False
    assert res["code"] == "not_found"
    assert calls == ["select:Target Chat"]


def test_queue_loop_retries_transient_and_drops_non_retryable(tmp_path: Path):
    attempts: dict[str, list[str]] = {"transient": [], "nonretry": []}

    class _FlakyAdapter:
        tool = "codex"

        def is_busy(self, session_id: str) -> bool:
            return False

        def send_message(self, session_id: str, text: str, title: str = "", force_clear: bool = False, attachments=None):
            if session_id == "s1":
                attempts["transient"].append(text)
                if len(attempts["transient"]) < 3:
                    return {"ok": False, "code": "ax_timeout"}
                return {"ok": True}
            attempts["nonretry"].append(text)
            return {"ok": False, "code": "draft_protected"}

    server, svc = create_server(host="127.0.0.1", port=0, token="t" * 24, adapters={"codex": _FlakyAdapter()})
    try:
        r1 = svc.send_message({"tool": "codex", "session_id": "s1", "text": "retry me", "mode": "queue"})
        r2 = svc.send_message({"tool": "codex", "session_id": "s2", "text": "do not retry", "mode": "queue"})
        assert r1["ok"] and r2["ok"]
        svc.start_worker()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if len(attempts["transient"]) >= 3 and len(attempts["nonretry"]) >= 1:
                time.sleep(1.0)
                break
            time.sleep(0.1)
        assert attempts["transient"] == ["retry me", "retry me", "retry me"]
        assert attempts["nonretry"] == ["do not retry"]
        assert svc.queued_count("codex", "s1") == 0
        assert svc.queued_count("codex", "s2") == 0
    finally:
        svc.stop_worker()
        server.server_close()


def test_claude_and_antigravity_reject_unsafe_session_ids(tmp_path: Path):
    cl = ClaudeAdapter(projects_dir=tmp_path, app_session_dirs=[])
    for bad in ("*", "abc?", "a[0]", "../x", "a/b"):
        assert cl._find_session_file(bad) is None

    ag = AntigravityAdapter(base_dir=tmp_path)
    for bad in ("-rf", "--help", "../etc", "a/b", "a\\b", ""):
        assert ag.read_session(bad)["ok"] is False
        assert ag.send_message(bad, "hi")["ok"] is False


def test_gemini_strips_unicode_object_replacement_char(monkeypatch):
    from daily_pilot.hub import ax_bridge
    from daily_pilot.hub.adapters.gemini import GeminiAdapter

    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr(
        ax_bridge,
        "gemini_read",
        lambda: {
            "ok": True,
            "windowTitle": "Gemini - 测试",
            "currentModel": "Neon 高",
            "messages": [
                {"role": "assistant", "markdown": "这张图里有红色和绿色两种颜色。\ufffc\n\ufffc"},
                {"role": "assistant", "markdown": "\ufffc\n\ufffc"},
            ],
        },
    )
    res = GeminiAdapter().read_session("active")
    assert res["ok"] is True
    assert [m["markdown"] for m in res["messages"]] == ["这张图里有红色和绿色两种颜色。"]


def test_hub_dual_mode_tls_and_cert_fingerprint(tmp_path: Path, monkeypatch):
    import shutil
    import ssl
    import urllib.request

    if not shutil.which("openssl"):
        return
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    server, svc = create_server(host="127.0.0.1", port=0, token="secret-tls-token-0123456", adapters={}, enable_tls=True)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        assert len(svc.cert_sha256) == 64
        # 1. Plain HTTP works on the same port
        req_http = urllib.request.Request(f"http://127.0.0.1:{port}/hub/ping", headers={"X-DailyPilot-Token": "secret-tls-token-0123456"})
        with urllib.request.urlopen(req_http, timeout=5) as r:
            body_http = json.loads(r.read().decode("utf-8"))
        assert body_http["ok"] is True and body_http["cert_sha256"] == svc.cert_sha256

        # 2. TLS HTTPS works on the EXACT same port
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req_https = urllib.request.Request(f"https://127.0.0.1:{port}/hub/ping", headers={"X-DailyPilot-Token": "secret-tls-token-0123456"})
        with urllib.request.urlopen(req_https, timeout=5, context=ctx) as r:
            body_https = json.loads(r.read().decode("utf-8"))
        assert body_https["ok"] is True and body_https["cert_sha256"] == svc.cert_sha256
    finally:
        server.shutdown()
        server.server_close()


def test_hub_auth_rate_limiter_and_token_rotation(tmp_path: Path, monkeypatch):
    import urllib.error
    import urllib.request

    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    server, svc = create_server(host="127.0.0.1", port=0, token="old-token-0123456789abcdef", adapters={}, enable_tls=False)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 4 wrong tokens -> 403; 5th -> 429 rate_limited
        codes = []
        for _ in range(5):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/hub/ping", headers={"X-DailyPilot-Token": "wrong"})
            try:
                urllib.request.urlopen(req, timeout=5)
                codes.append(200)
            except urllib.error.HTTPError as e:
                codes.append(e.code)
        assert codes == [403, 403, 403, 403, 429]

        # Reset limiter to test rotate_token endpoint
        svc.auth_limiter.record_success("127.0.0.1")
        rot_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/hub/rotate_token",
            data=b"{}",
            headers={"X-DailyPilot-Token": "old-token-0123456789abcdef", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(rot_req, timeout=5) as r:
            rot = json.loads(r.read().decode("utf-8"))
        assert rot["ok"] is True and len(rot["new_token"]) == 48 and rot["new_token"] != "old-token-0123456789abcdef"

        # Old token must now be rejected with 403
        old_req = urllib.request.Request(f"http://127.0.0.1:{port}/hub/ping", headers={"X-DailyPilot-Token": "old-token-0123456789abcdef"})
        try:
            urllib.request.urlopen(old_req, timeout=5)
            assert False, "Old token should have been rejected"
        except urllib.error.HTTPError as e:
            assert e.code == 403

        # New token succeeds
        new_req = urllib.request.Request(f"http://127.0.0.1:{port}/hub/ping", headers={"X-DailyPilot-Token": rot["new_token"]})
        with urllib.request.urlopen(new_req, timeout=5) as r:
            assert json.loads(r.read().decode("utf-8"))["ok"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_ax_swr_returns_stale_immediately():
    from daily_pilot.hub import ax_bridge

    ax_bridge.invalidate("swr_test")
    calls = {"n": 0}
    release = threading.Event()

    def slow_fn():
        calls["n"] += 1
        if calls["n"] >= 2:
            release.wait(timeout=2.0)
        return {"ok": True, "n": calls["n"]}

    r1 = ax_bridge._cached_swr("swr_test", ttl=0.01, stale_ttl=10.0, fn=slow_fn)
    assert r1 == {"ok": True, "n": 1}
    time.sleep(0.03)
    t0 = time.monotonic()
    r2 = ax_bridge._cached_swr("swr_test", ttl=0.01, stale_ttl=10.0, fn=slow_fn)
    elapsed = time.monotonic() - t0
    assert r2 == {"ok": True, "n": 1}
    assert elapsed < 0.2
    release.set()
    time.sleep(0.05)
    r3 = ax_bridge._cached_swr("swr_test", ttl=10.0, stale_ttl=20.0, fn=slow_fn)
    assert r3 == {"ok": True, "n": 2}
    ax_bridge.invalidate("swr_test")


def test_host_prefers_headless_daily_pilot_remote(tmp_path: Path, monkeypatch):
    from daily_pilot.pc import host

    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    hl_bin = tmp_path / "dp_home" / "runtime" / "DailyPilotRemote.app" / "Contents" / "MacOS" / "DailyPilotRemote"
    hl_bin.parent.mkdir(parents=True)
    hl_bin.write_bytes(b"bin")
    assert host.find_openuu_host() == tmp_path / "dp_home" / "runtime" / "DailyPilotRemote.app"


def test_hub_tls_cert_uses_named_curve_and_bootstrap_returns_pin(tmp_path: Path, monkeypatch):
    import shutil
    import subprocess
    from daily_pilot.hub.server import _cert_uses_explicit_ec_params, ensure_hub_tls_cert

    openssl = shutil.which("openssl")
    if not openssl:
        return
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))

    res = ensure_hub_tls_cert()
    assert res is not None
    cert_path, _key_path, sha_hex = res
    assert len(sha_hex) == 64
    assert not _cert_uses_explicit_ec_params(openssl, cert_path)

    txt = subprocess.run(
        [openssl, "x509", "-in", str(cert_path), "-text", "-noout"],
        capture_output=True, text=True, timeout=10,
    )
    assert txt.returncode == 0
    assert "ASN1 OID: prime256v1" in txt.stdout
    assert "Field Type:" not in txt.stdout

    fake = _FakeAdapter("codex", busy=False)
    server, svc = create_server(host="127.0.0.1", port=0, token="pin-tok-0123456789", adapters={"codex": fake}, enable_tls=True)
    try:
        assert len(svc.cert_sha256) == 64
        boot = svc.bootstrap("codex")
        pre = svc.prefetch_all(limit=4)
        assert boot["cert_sha256"] == svc.cert_sha256
        assert pre["cert_sha256"] == svc.cert_sha256
    finally:
        server.server_close()


def test_pc_html_render_md_never_hangs_on_tables_or_pipes():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        return
    pc_html = Path(__file__).resolve().parent.parent / "apps" / "android-companion" / "assets" / "ui" / "pc.html"
    js = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const sStart = html.indexOf('  function safeSliceMd(');
const sEnd = html.indexOf('\n  function trimDetailForSnap(', sStart);
const mStart = html.indexOf('  function renderMd(raw) {');
const mEnd = html.indexOf('\n  function renderDiffHtml(', mStart);
if (sStart < 0 || sEnd < 0 || mStart < 0 || mEnd < 0) throw new Error('helpers not found');
const esc = s => String(s||'').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const stashCopy = () => 0;
const guarded = html.slice(mStart, mEnd).replace(
  'while (i < lines.length) {',
  'let __iter = 0; while (i < lines.length) { if (++__iter > 5000) throw new Error("INFINITE_LOOP at " + i);'
);
const safeSliceMd = new Function(html.slice(sStart, sEnd) + '\nreturn safeSliceMd;')();
const renderMd = new Function('esc', 'stashCopy', guarded + '\nreturn renderMd;')(esc, stashCopy);

const orphanPipe = '| **路线 B：保留 OpenUU** | 仍需 App |\n| **路线 C：RustDesk** | 体积大 |';
const validTable = '| 方案 | 大小 |\n|---|---:|\n| 压缩 | 13.6 MB |';
const inlineFence = '前缀```py\nprint(1)\n```后缀\n53. 第一项\n\n54. 第二项\n见 [log](file:///tmp/a.log)';
const out1 = renderMd(orphanPipe);
const out2 = renderMd(validTable);
const out3 = renderMd(inlineFence);
if (!out2.includes('<table>')) throw new Error('missing table');
if (!out3.includes('<ol start="53">') || !out3.includes('file-link')) throw new Error('missing ol/file-link: ' + out3);
const sliced = safeSliceMd('x'.repeat(100) + '\n见 [remote_host.log](file:///tmp/demo/remote_host.log)', 120);
if (sliced.includes('file://')) throw new Error('broken trailing link left in snapshot: ' + sliced);
console.log('RENDER_MD_OK', out1.length, out2.length, out3.length);
"""
    proc = subprocess.run([node, "-e", js, str(pc_html)], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, f"node failed: {proc.stdout}\n{proc.stderr}"
    assert "RENDER_MD_OK" in proc.stdout


def test_install_remote_service_writes_launch_agent_without_secret(tmp_path: Path, monkeypatch):
    import plistlib
    from types import SimpleNamespace
    from daily_pilot.pc import host

    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    fake_home = tmp_path / "user_home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    hl_bin = tmp_path / "dp_home" / "runtime" / "DailyPilotRemote.app" / "Contents" / "MacOS" / "DailyPilotRemote"
    hl_bin.parent.mkdir(parents=True)
    hl_bin.write_bytes(b"bin")
    monkeypatch.setattr(host, "load_secrets", lambda: {host.OPENUU_PIN_SECRET_KEY: "98765432"})
    monkeypatch.setattr(host, "load_config", lambda: {"pc_remote": {"port": 39481}})
    monkeypatch.setattr(host, "is_openuu_running", lambda: True)
    monkeypatch.setattr(host, "check_udp_listening", lambda port: {"listening": True})
    monkeypatch.setattr(host.os, "getuid", lambda: 501, raising=False)
    calls = []
    monkeypatch.setattr(
        host.subprocess,
        "run",
        lambda cmd, **kw: (calls.append(cmd), SimpleNamespace(returncode=0, stdout="", stderr=""))[1],
    )
    res = host.install_remote_service()
    assert res["ok"] is True and res["method"] == "launch_agent" and res["udp_listening"] is True
    plist_file = fake_home / "Library" / "LaunchAgents" / "app.dailypilot.remote.plist"
    raw = plist_file.read_bytes()
    assert b"98765432" not in raw
    data = plistlib.loads(raw)
    assert data["Label"] == "app.dailypilot.remote"
    assert data["KeepAlive"] is True and data["RunAtLoad"] is True
    assert "--headless-host" in data["ProgramArguments"]
    assert any(c[:3] == ["defaults", "write", "app.dailypilot.remote"] for c in calls)


def test_story_plan_files_respects_keep_days(tmp_path: Path):
    from daily_pilot.story.push import plan_files

    sdir = tmp_path / "story"
    (sdir / "data").mkdir(parents=True)
    (sdir / "comic").mkdir(parents=True)
    (sdir / "assets").mkdir(parents=True)
    (sdir / "index.html").write_text("idx", encoding="utf-8")
    (sdir / "assets" / "a.png").write_bytes(b"png")
    days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"]
    for d in days:
        (sdir / "data" / f"{d}.json").write_text("{}", encoding="utf-8")
        (sdir / f"{d}.html").write_text(d, encoding="utf-8")
        (sdir / "comic" / f"{d}.html").write_text(d, encoding="utf-8")

    unbounded = plan_files(tmp_path, full_days=2, keep_days=0)
    assert "2026-12-01.html" in unbounded and "2026-12-05.html" in unbounded
    assert "comic/2026-12-03.html" not in unbounded and "comic/2026-12-04.html" in unbounded

    capped = plan_files(tmp_path, full_days=2, keep_days=3)
    assert "index.html" in capped and "assets/a.png" in capped
    assert "2026-12-01.html" not in capped and "2026-12-02.html" not in capped
    assert {"2026-12-03.html", "2026-12-04.html", "2026-12-05.html"}.issubset(capped.keys())
    assert "comic/2026-12-03.html" not in capped and "comic/2026-12-04.html" in capped
