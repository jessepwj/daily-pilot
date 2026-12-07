"""A busy WeChat day is read whole and handed to the organizer without silently losing its afternoon; a missed day
fetched from the Windows computer is that day, not the last few hours."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from daily_pilot.record import packer


def test_share_budget_gives_small_chats_all_and_big_ones_the_rest() -> None:
    assert packer.share_budget([100, 200], 1000) == [100, 200]
    out = packer.share_budget([100, 5000, 9000], 3000)
    assert out[0] == 100 and out[1] == out[2] == 1450 and sum(out) == 3000
    assert packer.share_budget([10_000] * 100, 1000, floor=50) == [50] * 100


def test_fit_lines_keeps_both_ends_and_says_what_is_left_out() -> None:
    lines = [f"[{h:02d}:00] 张三：第{h}句" + "话" * 20 for h in range(24)]
    assert packer.fit_lines(lines, 100_000) == (lines, 0)
    kept, left_out = packer.fit_lines(lines, 400)
    assert kept[0] == lines[0] and kept[-1] == lines[-1]               # how it started, and how it ended
    gap = [x for x in kept if "省略" in x]
    assert len(gap) == 1 and str(left_out) in gap[0]
    assert len(kept) - 1 + left_out == len(lines)
    assert sum(len(x) + 1 for x in kept if x not in gap) <= 400


def _day(tmp_path: Path, chats: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    data = tmp_path / "data"
    (data / "wechat").mkdir(parents=True)
    (data / "wechat" / "2026-12-06.json").write_text(json.dumps({"ok": True, "chats": chats}, ensure_ascii=False), encoding="utf-8")
    from daily_pilot.config import apply_answers

    apply_answers({"paths.data_dir": str(data), "paths.output_dir": str(tmp_path / "out")})
    res = packer.pack_day_bundle("2026-12-06")
    assert res["ok"], res
    return Path(res["bundle_md"]).read_text(encoding="utf-8")


def _msgs(n: int, who: str, start_h: int = 8) -> list[dict[str, Any]]:
    return [{"id": i, "ts": 0, "time": f"2026-12-06 {start_h + i * 12 // max(n, 1):02d}:{i % 60:02d}:00",
             "from_me": i % 3 == 0, "sender": who, "text": f"第{i}条" + "内容" * 30} for i in range(n)]


def test_a_busy_chat_keeps_its_evening_and_a_quiet_one_is_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    busy = {"username": "wxid_a", "display_name": "工作群", "is_group": True, "messages": _msgs(900, "李四")}
    quiet = {"username": "wxid_b", "display_name": "王五", "is_group": False, "messages": _msgs(3, "王五")}
    md = _day(tmp_path, [busy, quiet], monkeypatch)
    assert "第899条" in md                                     # the end of the day is there (it used to be the first 200 only)
    assert "第0条" in md
    assert "中间省略了" in md and "（群聊，900 条，这里放不下全部" in md
    assert all(f"第{i}条" in md for i in range(3))             # the one-to-one chat is whole
    assert md.index("### 王五") < md.index("### 工作群")          # one-to-one chats first


def test_reader_reads_the_whole_window_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real read through the reader, over two database shards holding the same busy chat (decryption stubbed)."""
    import hashlib
    import sqlite3

    from daily_pilot.wechat import exporter

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    who = "wxid_busy"
    tbl = f"Msg_{hashlib.md5(who.encode()).hexdigest()}"
    (tmp_path / "db_storage" / "message").mkdir(parents=True)
    for shard, ids in (("message_0.db", range(0, 600, 2)), ("message_1.db", range(1, 600, 2))):
        con = sqlite3.connect(tmp_path / "db_storage" / "message" / shard)
        con.execute(f'CREATE TABLE "{tbl}" (local_id INTEGER, local_type INTEGER, create_time INTEGER, real_sender_id INTEGER, '
                    "message_content BLOB, WCDB_CT_message_content INTEGER)")
        con.execute("CREATE TABLE Name2Id (user_name TEXT)")
        con.executemany(f'INSERT INTO "{tbl}" VALUES (?,?,?,?,?,?)', [(i, 1, 1_000_000 + i, 0, f"m{i}", 0) for i in ids])
        con.commit()
        con.close()
    monkeypatch.setattr(exporter, "decrypt_db_in_memory", lambda path, key: sqlite3.connect(path))
    reader = exporter.LocalWeChatReader(db_dir=tmp_path / "db_storage", keys={
        "message/message_0.db": {"enc_key": "k"}, "message/message_1.db": {"enc_key": "k"}})
    monkeypatch.setattr(reader, "load_contacts_with_meta", lambda: ({who: "忙碌的人"}, {}))
    monkeypatch.setattr(reader, "_load_session_usernames", lambda: set())
    monkeypatch.setattr(reader, "_detect_self_username", lambda contacts: "wxid_me")
    res = reader.pull_messages(start_ts=0, end_ts=2_000_000)
    msgs = res["chats"][0]["messages"]
    assert len(msgs) == 600 and [m["id"] for m in msgs] == list(range(600))      # all of it, in time order across shards
    assert "truncated" not in res["chats"][0]
    capped = reader.pull_messages(start_ts=0, end_ts=2_000_000, limit_per_chat=100)
    assert capped["chats"][0]["truncated"] == 400                                   # a cap is said, never silent


def test_remote_pull_asks_for_that_day_and_waits_long_enough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    from daily_pilot.config import apply_answers
    from daily_pilot.wechat import exporter

    apply_answers({"wechat": {"enabled": True, "mode": "remote", "remote_host": "winbox", "remote_user": "me"}})
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen["cmd"], seen["timeout"] = cmd, kw.get("timeout")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"ok": True, "chats": []}), stderr="")

    monkeypatch.setattr(exporter.subprocess, "run", fake_run)
    assert exporter.pull_wechat(date_str="2026-12-05")["ok"]
    assert "--date 2026-12-05" in seen["cmd"][-1] and "--hours" not in seen["cmd"][-1]
    assert seen["timeout"] == 600
    exporter.pull_wechat(hours=6)
    assert "--hours 6" in seen["cmd"][-1]

    def slow(cmd: list[str], **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(exporter.subprocess, "run", slow)
    res = exporter.pull_wechat(date_str="2026-12-05")
    assert res["ok"] is False and res["code"] == "ERR_WECHAT_REMOTE_TIMEOUT" and "remote_timeout" in res["user_action"]
