"""Comprehensive unit & end-to-end tests for Daily Pilot."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from daily_pilot import CONFIG_SCHEMA_VERSION, REPO_ROOT, __version__
from daily_pilot.audio.transcribe import classify_minimax_http_error, parse_minimax_response
from daily_pilot.cli import build_parser
from daily_pilot.config import (
    apply_answers,
    load_config,
    load_secrets,
    load_state,
    migrate_config,
    show_redacted_config,
)
from daily_pilot.phone.brands import detect_brand_key, translate_adb_error
from daily_pilot.phone.fastdev import recv_frame, send_frame
from daily_pilot.record import phoneday
from daily_pilot.record.packer import pack_day_bundle
from daily_pilot.record.publisher import publish_daily_record
from daily_pilot.record.vault import init_vault, query_vault
from daily_pilot.skill_sync import SKILL_NAMES, check_skills_status, install_skills
from daily_pilot.updater import run_full_update
from daily_pilot.verify import run_verify
from daily_pilot.version_check import get_update_notice, refresh_cache
from daily_pilot.wechat.dpapi import load_keys, save_keys
from daily_pilot.wechat.exporter import parse_wechat_message
from daily_pilot.wechat.wal import PAGE_SIZE, checksum, committed_frames


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_user_home = tmp_path / "user_home"
    fake_user_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_user_home))
    monkeypatch.setenv("USERPROFILE", str(fake_user_home))
    dp_home = tmp_path / "dp_home"
    monkeypatch.setenv("DAILY_PILOT_HOME", str(dp_home))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    return dp_home


def test_config_answers_and_secret_masking(isolated_home: Path) -> None:
    res = apply_answers({
        "user.name": "Alice",
        "asr.provider": "minimax",
        "secrets": {"MINIMAX_API_KEY": "mm_test_secret_12345678"},
    })
    assert res["ok"] is True
    cfg = load_config()
    assert cfg["user"]["name"] == "Alice"
    assert load_secrets()["MINIMAX_API_KEY"] == "mm_test_secret_12345678"

    redacted = show_redacted_config()
    assert redacted["secrets"]["MINIMAX_API_KEY"] == "mm_t...5678"
    assert "1234" not in json.dumps(redacted)

    mig = migrate_config()
    assert mig["schema_version"] == CONFIG_SCHEMA_VERSION


def test_skill_install_and_drift_detection(isolated_home: Path, tmp_path: Path) -> None:
    target = tmp_path / "codex_skills"
    res = install_skills(targets=[str(target)], prefer_symlink=False)
    assert res["ok"] is True
    assert len(res["installed"]) == len(SKILL_NAMES)

    st = check_skills_status()
    assert st["installed"] is True
    assert len(st["outdated"]) == 0
    assert len(st["missing"]) == 0

    # Simulate stale skill drift
    setup_md = target / "daily-pilot-setup" / "SKILL.md"
    setup_md.write_text("# old content\n", encoding="utf-8")
    st2 = check_skills_status()
    assert len(st2["outdated"]) == 1

    # Notice should immediately surface local skill drift
    notice = get_update_notice(allow_bg_refresh=False)
    assert notice is not None
    assert "Skill" in notice["message"]


def test_version_notice_and_full_update_e2e(isolated_home: Path, tmp_path: Path) -> None:
    skill_dir = tmp_path / "ai_skills"
    install_skills(targets=[str(skill_dir)])

    # Create mock v1.1.0 artifacts & manifest
    fake_apk = tmp_path / "daily-pilot-companion.apk"
    fake_apk.write_bytes(b"PK\x03\x04mock-apk-v1.1.0")
    fake_plfd = tmp_path / "plfd.jar"
    fake_plfd.write_bytes(b"PK\x03\x04mock-plfd-v1.1.0")

    manifest_file = tmp_path / "release-manifest.json"
    manifest = {
        "schema": 1,
        "version": "9.9.0",
        "tag": "v9.9.0",
        "components": {
            "cli_version": "9.9.0",
            "skills_version": "9.9.0",
            "android_apk_version": "9.9.0",
            "plfd_jar_version": "9.9.0",
        },
        "artifacts": {
            "companion_apk": {
                "version": "9.9.0",
                "url": str(fake_apk),
                "sha256": hashlib.sha256(fake_apk.read_bytes()).hexdigest(),
            },
            "plfd_jar": {
                "version": "9.9.0",
                "url": str(fake_plfd),
                "sha256": hashlib.sha256(fake_plfd.read_bytes()).hexdigest(),
            },
        },
    }
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")

    # 1. Refresh cache & verify tool-run notice triggers
    ref = refresh_cache(manifest_url=str(manifest_file))
    assert ref["ok"] is True
    notice = get_update_notice(allow_bg_refresh=False)
    assert notice is not None
    assert notice["latest_version"] == "9.9.0"
    assert "[UPDATE_AVAILABLE]" in notice["message"]

    # 2. Run full update (skip git pull in unit test; test deps + config + skills + SHA256 artifacts + pending phone flag)
    upd = run_full_update(manifest_url=str(manifest_file), skip_code=True, push_phone=False)
    assert upd["ok"] is True
    assert upd["steps"]["skills"]["ok"] is True
    assert "companion_apk" in upd["steps"]["artifacts"]
    assert "plfd_jar" in upd["steps"]["artifacts"]
    assert load_state()["pending_phone_apk_update"] == "9.9.0"


def test_brand_guides_and_adb_error_translation() -> None:
    assert detect_brand_key("Xiaomi", "Redmi") == "xiaomi"
    assert detect_brand_key("HUAWEI", "HONOR") == "huawei"
    assert detect_brand_key("OnePlus", "OPPO") == "oppo"

    e1 = translate_adb_error("error: device unauthorized.", "xiaomi")
    assert e1["code"] == "ERR_UNAUTHORIZED"

    e2 = translate_adb_error("Failure [INSTALL_FAILED_USER_RESTRICTED]", "xiaomi")
    assert e2["code"] == "ERR_USB_INSTALL_RESTRICTED"
    assert "USB 安装" in e2["user_action"]

    e3 = translate_adb_error("java.lang.SecurityException: Injecting to another application requires INJECT_EVENTS", "xiaomi")
    assert e3["code"] == "ERR_INJECT_EVENTS"


def test_wal_strict_checksum_and_committed_frames() -> None:
    salt1, salt2 = 0x11223344, 0x55667788
    hdr_prefix = struct.pack(">6I", 0x377F0682, 3007000, PAGE_SIZE, 1, salt1, salt2)
    c1, c2 = checksum(hdr_prefix, (0, 0), "<")
    wal = bytearray(hdr_prefix + struct.pack(">2I", c1, c2))

    # Frame 1 (committed, db_size=2)
    page1 = bytes([0xAB]) * PAGE_SIZE
    f1_head8 = struct.pack(">2I", 1, 2)
    s1 = checksum(f1_head8, (c1, c2), "<")
    s1 = checksum(page1, s1, "<")
    wal.extend(f1_head8 + struct.pack(">4I", salt1, salt2, s1[0], s1[1]) + page1)

    # Frame 2 (uncommitted, db_size=0) -> must be ignored!
    page2 = bytes([0xCD]) * PAGE_SIZE
    f2_head8 = struct.pack(">2I", 2, 0)
    s2 = checksum(f2_head8, s1, "<")
    s2 = checksum(page2, s2, "<")
    wal.extend(f2_head8 + struct.pack(">4I", salt1, salt2, s2[0], s2[1]) + page2)

    frames, db_pages = committed_frames(bytes(wal))
    assert len(frames) == 1
    assert frames[0][0] == 1
    assert db_pages == 2

    # Corrupt 1 byte inside page1 -> checksum must fail loudly
    bad = bytearray(wal)
    bad[32 + 24 + 10] ^= 0xFF
    with pytest.raises(ValueError, match="checksum"):
        committed_frames(bytes(bad))


def test_wechat_keys_storage_and_message_parser(isolated_home: Path) -> None:
    sample_keys = {"contact/contact.db": {"enc_key": "00" * 32}}
    p = save_keys(sample_keys)
    assert p.exists()
    assert load_keys() == sample_keys

    assert parse_wechat_message(1, "你好世界", False) == ("text", "你好世界")
    assert parse_wechat_message(1, "wxid_abc:\n群里说一句", True) == ("text", "群里说一句")
    kind, txt = parse_wechat_message(
        (2000 << 32) | 49,
        "<msg><appmsg><wcpayinfo><feedesc>￥200.00</feedesc><pay_memo>聚餐AA</pay_memo></wcpayinfo></appmsg></msg>",
        False,
    )
    assert kind == "transfer"
    assert "200.00" in txt


def test_vault_pack_and_publish_second_brain(isolated_home: Path, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    vault_dir = tmp_path / "obsidian_vault"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(vault_dir)})

    v = init_vault(vault_dir)
    assert v["ok"] is True
    assert (vault_dir / ".obsidian" / "app.json").is_file()
    assert (vault_dir / "AGENTS.md").is_file()

    # Seed mock PC presence & WeChat data
    (data_dir / "pc").mkdir(parents=True)
    (data_dir / "pc" / "2026-12-04.jsonl").write_text(
        json.dumps({"ts": 1, "time": "10:00:00", "app": "VSCode", "title": "daily-pilot"}) + "\n",
        encoding="utf-8",
    )
    (data_dir / "wechat").mkdir(parents=True)
    (data_dir / "wechat" / "2026-12-04.json").write_text(
        json.dumps({
            "chats": [{
                "username": "wxid_demo",
                "display_name": "张三",
                "is_group": False,
                "messages": [{"time": "2026-12-04 10:15:00", "text": "周五下午三点开会"}],
            }]
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    packed = pack_day_bundle("2026-12-04")
    assert packed["ok"] is True
    assert packed["coverage"]["pc_samples"] == 1
    assert packed["coverage"]["wechat_chats"] == 1
    assert "张三" in Path(packed["bundle_md"]).read_text(encoding="utf-8")

    pub = publish_daily_record({
        "date": "2026-12-04",
        "summary": "敲定了 Daily Pilot 初版架构。",
        "timeline": [{"time": "10:15", "title": "沟通会议", "detail": "和张三确认周五三点开会"}],
        "todos": ["周五 15:00 参加 [[张三]] 的对齐会"],
        "decisions": ["统一采用 Obsidian 第二大脑作为记录落点"],
        "people": [{"name": "张三", "note": "约了周五下午三点开会"}],
    })
    assert pub["ok"] is True
    assert Path(pub["daily_md"]).is_file()
    assert Path(pub["timeline_html"]).is_file()
    assert (vault_dir / "wiki" / "people" / "张三.md").is_file()

    q = query_vault("周五")
    assert q["ok"] is True
    assert len(q["hits"]) >= 2


def test_cli_subprocess_smoke(isolated_home: Path) -> None:
    env = dict(os.environ, DAILY_PILOT_HOME=str(isolated_home), DAILY_PILOT_NO_BG_UPDATE_CHECK="1")
    for cmd in (
        [sys.executable, "-m", "daily_pilot", "--json", "doctor"],
        [sys.executable, "-m", "daily_pilot", "doctor", "--json"],
    ):
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)  # a home that is new: on a Mac it builds its helper first
        data = json.loads(p.stdout)
        assert data["version"] == __version__
        assert isinstance(data["checks"], list) and len(data["checks"]) >= 6


def test_output_is_utf8_whatever_the_code_page_and_input_files_may_carry_a_bom_or_be_utf16(isolated_home: Path, tmp_path: Path) -> None:
    """A Chinese Windows pipes GBK while the AI assistant on the other end reads UTF-8, and one emoji in a title used
    to end the command with UnicodeEncodeError. The day's result may come from PowerShell: UTF-16, or UTF-8 with a BOM."""
    from daily_pilot.textio import read_text_any

    day = {
        "date": "2026-12-04",
        "summary": "和李姐把周五的范围定了。",
        "story": {"title": "找到了😆", "mood": "超开心😆", "panels": [{"time": "09:30", "scene": "meeting", "caption": "上午和李姐开会。"}]},
    }
    text = json.dumps(day, ensure_ascii=False)
    files = {}
    for name, enc in (("plain", "utf-8"), ("bom", "utf-8-sig"), ("utf16", "utf-16")):
        files[name] = tmp_path / f"{name}.json"
        files[name].write_text(text, encoding=enc)
        assert json.loads(read_text_any(files[name])) == day
    notepad = tmp_path / "gbk.txt"
    notepad.write_bytes("周五只交第一版".encode("gbk"))
    assert read_text_any(notepad) == "周五只交第一版"
    for enc in ("utf-16-le", "utf-16-be", "utf-32"):   # no BOM at all, four bytes a character
        files["plain"].write_bytes(text.encode(enc))
        assert json.loads(read_text_any(files["plain"])) == day, enc
    plain_day = {"date": "2026-12-04", "summary": "和李姐把周五的范围定了。", "people": [{"name": "张三"}]}   # GBK has no emoji
    files["plain"].write_bytes(json.dumps(plain_day, ensure_ascii=False).encode("gbk"))
    assert json.loads(read_text_any(files["plain"])) == plain_day
    # one byte lost in the middle of a character: that character is gone, everything else is still read as UTF-8
    # (an even run of UTF-8 bytes passes as GBK, so "try GBK next" would turn the whole file into garbage)
    raw = text.encode("utf-8")
    at = raw.index("定".encode("utf-8"))
    files["plain"].write_bytes(raw[:at + 2] + raw[at + 3:])
    hurt = json.loads(read_text_any(files["plain"]))
    assert hurt["story"] == day["story"] and hurt["summary"].startswith("和李姐把周五的范围") and "\ufffd" in hurt["summary"]
    files["plain"].write_bytes(text.encode("utf-16")[:-1])   # cut off: comes back with a mark in it, does not raise
    assert read_text_any(files["plain"]).startswith('{"date": "2026-12-04"')
    files["plain"].write_text(text, encoding="utf-8")

    # the settings file an AI edited through PowerShell has a BOM in front: it is still the user's settings
    apply_answers({"user.name": "Alice"})
    cfg_file = isolated_home / "config.json"
    cfg_file.write_text(cfg_file.read_text(encoding="utf-8"), encoding="utf-8-sig")
    assert load_config()["user"]["name"] == "Alice"

    # a day handed over inline, longer than a file name may be: it is JSON, not "a file name too long"
    from daily_pilot.cli import _load_json_arg
    from daily_pilot.story.commands import _load_json

    inline = json.dumps({"date": "2026-12-04", "summary": "一" * 400}, ensure_ascii=False)
    assert _load_json(inline)["date"] == "2026-12-04" and _load_json_arg(inline)["date"] == "2026-12-04"

    env = dict(os.environ, DAILY_PILOT_HOME=str(isolated_home), DAILY_PILOT_NO_BG_UPDATE_CHECK="1", PYTHONIOENCODING="gbk")
    env.pop("PYTHONUTF8", None)
    for name in ("bom", "utf16"):
        cmd = [sys.executable, "-m", "daily_pilot", "--json", "story", "demo", "--input", str(files[name])]
        p = subprocess.run(cmd, capture_output=True, env=env, timeout=60)
        assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-400:]
        data = json.loads(p.stdout.decode("utf-8"))
        assert data["ok"] is True and data["title"] == "找到了😆"
    # a shell that reads output in the system code page can ask for it: the emoji is replaced, the command still ends well
    for wanted in ("gbk", "locale"):
        cmd = [sys.executable, "-m", "daily_pilot", "--json", "story", "demo", "--input", str(files["bom"])]
        p = subprocess.run(cmd, capture_output=True, env=dict(env, DAILY_PILOT_OUTPUT_ENCODING=wanted), timeout=60)
        assert p.returncode == 0, p.stderr.decode("gbk", "replace")[-400:]
        assert json.loads(p.stdout.decode("gbk"))["title"] == "找到了?"


def test_verify_gate_blocks_until_actually_working(isolated_home: Path, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    vault_dir = tmp_path / "vault"
    apply_answers({
        "paths.data_dir": str(data_dir),
        "paths.output_dir": str(vault_dir),
        "phone.enabled": False,
        "wechat.enabled": False,
        "asr.provider": "none",
    })

    # Before skills/vault/first publish are ready -> MUST block exit!
    v1 = run_verify(module="record", require_published_note=True, require_scheduler=False)
    assert v1["ready_to_exit"] is False
    blocker_names = {b["check"] for b in v1["blockers"]}
    assert "skills_synced" in blocker_names
    assert "obsidian_vault" in blocker_names
    assert "publish_and_query" in blocker_names

    # Now actually install skills, init vault, and publish a real trial daily record
    install_skills(targets=[str(tmp_path / "skills_root")])
    init_vault(vault_dir)
    publish_daily_record({
        "date": "2026-12-04",
        "summary": "首次试运行验收记录。",
        "timeline": [{"time": "14:00", "title": "验收", "detail": "确认第二大脑与时间线可用"}],
        "todos": ["试用一次手机控制"],
        "decisions": ["通关验收不过不退场"],
        "people": [],
    })

    # Re-run verify gate -> now ready_to_exit must be True!
    v2 = run_verify(module="all", require_published_note=True, require_scheduler=False, live_asr=False)
    assert v2["ready_to_exit"] is True
    assert v2["blockers"] == []


def test_plfd_length_prefixed_frame_roundtrip() -> None:
    """Verify exact 4-byte big-endian wire framing matching pl.fastdev.Server.java."""
    s1, s2 = socket.socketpair()
    try:
        token = b"0123456789abcdef01234567"
        fake_jpg = b"\xff\xd8\xff\xe0" + b"J" * 2048

        def server() -> None:
            got_tok = recv_frame(s2)
            assert got_tok == token
            send_frame(s2, b"ok")
            cmd = recv_frame(s2)
            assert cmd == b"screenshot q=80 fmt=jpeg"
            send_frame(s2, fake_jpg)

        t = threading.Thread(target=server, daemon=True)
        t.start()
        send_frame(s1, token)
        assert recv_frame(s1) == b"ok"
        send_frame(s1, b"screenshot q=80 fmt=jpeg")
        assert recv_frame(s1) == fake_jpg
        t.join(timeout=3)
    finally:
        s1.close()
        s2.close()


def test_minimax_response_and_error_classification() -> None:
    verbose = {
        "segments": [
            {"id": 0, "start": 0.0, "end": 2.5, "text": "今天上午开了产品会"},
            {"id": 1, "start": 2.6, "end": 5.0, "text": "确定周五发布初版"},
        ]
    }
    assert "今天上午开了产品会" in parse_minimax_response(verbose)
    assert "确定周五发布初版" in parse_minimax_response(verbose)

    # 422 No clear speaker (711) -> empty ok, NOT a broken key
    no_spk = classify_minimax_http_error(422, '{"error":"No clear speaker (711)"}')
    assert no_spk["ok"] is True and no_spk.get("no_speaker") is True

    # 401 -> auth error; 402 -> quota error
    assert classify_minimax_http_error(401, "invalid api key")["code"] == "ERR_MINIMAX_AUTH"
    assert classify_minimax_http_error(402, "insufficient balance")["code"] == "ERR_MINIMAX_RATE_LIMIT"


def test_openai_compat_asr_live_http_roundtrip(isolated_home: Path, tmp_path: Path) -> None:
    """Spin up a local HTTP server mimicking SiliconFlow/OpenAI /v1/audio/transcriptions and verify end-to-end call."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from daily_pilot.audio.transcribe import transcribe_audio

    received: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received["path"] = self.path
            received["auth"] = self.headers.get("Authorization", "")
            received["has_model"] = "FunAudioLLM/SenseVoiceSmall" in body.decode("utf-8", errors="ignore")
            resp = json.dumps({"text": "测试兼容语音接口成功"}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        apply_answers({
            "asr.provider": "openai_compat",
            "asr.openai_base_url": f"http://127.0.0.1:{port}/v1",
            "asr.openai_model": "FunAudioLLM/SenseVoiceSmall",
            "secrets": {"ASR_API_KEY": "test_compat_key_999"},
        })
        sample = tmp_path / "mini.mp3"
        sample.write_bytes(b"ID3mock-mp3-payload")
        res = transcribe_audio(sample)
        assert res["ok"] is True
        assert res["text"] == "测试兼容语音接口成功"
        assert received["path"] == "/v1/audio/transcriptions"
        assert received["auth"] == "Bearer test_compat_key_999"
        assert received["has_model"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def _ms(hh: int, mm: int, day: tuple[int, int, int] = (2026, 12, 4)) -> int:
    from datetime import datetime

    return int(datetime(*day, hh, mm).timestamp() * 1000)


def _jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def test_chat_notices_say_who_wrote_and_step_aside_for_the_real_chat_records(isolated_home: Path, tmp_path: Path) -> None:
    """Notif.java, chat apps: a new message is a private row that also carries who it came from and its first line."""
    data_dir = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(tmp_path / "vault")})

    def chat(h: int, m: int, title: str, text: str, pkg: str = "com.tencent.mm") -> dict:
        return {"ts": _ms(h, m), "ev": "post", "pkg": pkg, "key": f"0|{pkg}|{title}", "cat": "msg",
                "private": True, "preview": True, "title": title, "text": text, "count": 1}

    (data_dir / "phone" / "notif").mkdir(parents=True)
    (data_dir / "phone" / "notif" / "20261204.jsonl").write_text(_jsonl([
        chat(9, 12, "张三", "周末一起吃饭吗"),
        chat(9, 13, "张三", "[2条]张三: 你定地方"),
        chat(9, 13, "张三", "[2条]张三: 你定地方"),                       # the same notice shown again
        chat(10, 0, "项目群", "李四: 明天十点开会"),
        chat(11, 0, "张三", "[3条]张三: 川菜行吗"),
        chat(12, 0, "张三", "[4条]张三: 那就周六"),
        chat(18, 40, "张三", "[5条]张三: 到时候见"),
        chat(13, 0, "微信", "你收到了一条消息"),                           # message details switched off in WeChat
        {"ts": _ms(14, 0), "ev": "post", "pkg": "com.tencent.mm", "key": "k9", "private": True, "count": 9},   # an older app, or the preview switched off
        chat(15, 0, "王经理", "报价单发你了", pkg="com.tencent.wework"),
        {"ts": _ms(15, 1), "ev": "remove", "pkg": "com.tencent.mm", "key": "0|com.tencent.mm|张三", "private": True, "reason": 1},
        chat(20, 9, "李四", "[2条]好的"),                                  # written out of order: rows are read by their time
        chat(20, 0, "李四", "好的"),
        chat(20, 5, "李四", "好的"),                                       # the same word again five minutes later is a message
        chat(13, 30, "微信", "[微信]你收到了 2 条新消息"),                  # says nothing, in another wording
    ]), encoding="utf-8")

    packed = pack_day_bundle("2026-12-04")
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "## 谁发来过消息" in md
    assert "- [09:12–18:40] 张三（微信，5 条）：周末一起吃饭吗 / 你定地方 / … / 那就周六 / 到时候见" in md
    assert "- [10:00] 项目群（微信，1 条）：李四: 明天十点开会" in md
    assert "- [15:00] 王经理（企业微信，1 条）：报价单发你了" in md
    assert "- [20:00–20:09] 李四（微信，3 条）：好的 / 好的 / 好的" in md       # three messages, not one shown three times
    assert "只记了数量、没记内容的（按隐私设置）：微信 3 条" in md and "你收到了" not in md
    assert packed["coverage"]["phone_chat_people"] == 4 and packed["coverage"]["phone_notifs"] == 14
    bundle = json.loads(Path(packed["bundle_json"]).read_text(encoding="utf-8"))
    assert [c["who"] for c in bundle["phone_chats"]] == ["张三", "项目群", "王经理", "李四"]
    assert bundle["phone_chats"][0]["count"] == 5 and bundle["phone_chats"][0]["span"] == "09:12–18:40"
    assert not any(h["id"] == "chat_preview_off" for h in packed["optimization_hints"])     # the phone already says who wrote

    # more people wrote than are listed: the bundle says so instead of dropping them silently
    limit, phoneday.CHAT_LIMIT = phoneday.CHAT_LIMIT, 3
    try:
        md = Path(pack_day_bundle("2026-12-04")["bundle_md"]).read_text(encoding="utf-8")
    finally:
        phoneday.CHAT_LIMIT = limit
    assert "另有 1 个人或群也发来过消息" in md and "王经理（企业微信，1 条）" not in md   # the three who wrote most are listed

    # The day's real WeChat record of one conversation is there: it tells that one better, so that one steps aside.
    # Only that one: the group and the others are not in the computer's record, and the phone is all there is on them.
    (data_dir / "wechat").mkdir(parents=True)
    (data_dir / "wechat" / "2026-12-04.json").write_text(json.dumps({"chats": [{"display_name": "张三", "is_group": False, "messages": [
        {"time": "2026-12-04 09:12:00", "text": "周末一起吃饭吗"}, {"time": "2026-12-04 09:20:00", "text": "[我] 好，你定地方"}]}]}, ensure_ascii=False), encoding="utf-8")
    packed = pack_day_bundle("2026-12-04")
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "## 微信聊天摘录" in md and "张三（微信，5 条）" not in md and "下面「微信聊天摘录」里有的会话不在这里重复" in md
    assert "项目群（微信，1 条）" in md and "李四（微信，3 条）" in md and "王经理（企业微信，1 条）" in md
    assert packed["coverage"]["phone_chat_people"] == 3

    # A phone that keeps only the count (someone who had the app before it could keep who wrote): with no computer
    # records to fill the gap, the organizer is given one suggestion to put to the user, and a way to drop it for good.
    (data_dir / "wechat" / "2026-12-04.json").unlink()
    (data_dir / "phone" / "notif" / "20261204.jsonl").write_text(_jsonl([
        {"ts": _ms(9, n), "ev": "post", "pkg": "com.tencent.mm", "key": f"k{n}", "private": True, "count": n} for n in (1, 2, 3)
    ]), encoding="utf-8")
    packed = pack_day_bundle("2026-12-04")
    hint = next(h for h in packed["optimization_hints"] if h["id"] == "chat_preview_off")
    assert hint["command"] == "daily-pilot phone privacy set --chat-preview on" and "3 条微信或企业微信消息" in hint["reason"]
    assert build_parser().parse_args(["phone", "privacy", "set", "--chat-preview", "off"]).chat_preview == "off"
    assert build_parser().parse_args(["phone", "setup", "--chat-preview", "off"]).chat_preview == "off"   # said before installing: count only from the start
    assert build_parser().parse_args(["phone", "setup"]).chat_preview is None
    assert build_parser().parse_args(["phone", "setup"]).recording is None   # not given: on for a fresh install only
    assert build_parser().parse_args(["phone", "setup", "--recording", "off"]).recording == "off"


def test_phone_setup_default_night_quiet_stops_everywhere_not_only_at_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own default is "stop at night only when at home", which never stops when no home is set.
    `phone setup` promises "23:00-07:00 not recorded", so it has to ask for the unconditional kind."""
    from daily_pilot.phone import bridge, companion
    from daily_pilot.record import retention

    seen: dict = {"rec": [], "privacy": None}
    ok_proc = type("P", (), {"returncode": 0, "stdout": "Success", "stderr": ""})()
    monkeypatch.setattr(companion, "resolve_target_serial", lambda s=None: {"ok": True, "serial": "S1"})
    monkeypatch.setattr(companion, "probe_device_info", lambda s: {"brand_key": "generic"})
    monkeypatch.setattr(companion, "find_or_download_apk", lambda p=None: {"ok": True, "path": "x.apk"})
    monkeypatch.setattr(companion, "run_adb", lambda *a, **k: ok_proc)
    monkeypatch.setattr(companion, "grant_permissions", lambda **k: {"ok": True})
    monkeypatch.setattr(bridge, "pair_bridge_via_adb", lambda **k: {"ok": True})
    monkeypatch.setattr(retention, "sync_phone_cleanup_config", lambda **k: {"ok": True})
    monkeypatch.setattr(companion, "rec_control", lambda action, **k: seen["rec"].append(action) or {"ok": True})
    monkeypatch.setattr(companion, "ctl_call", lambda *a, **k: {"ok": True, "data": {"config": {}}})   # fresh install: nothing set yet
    monkeypatch.setattr(companion, "configure_privacy", lambda **k: seen.update(privacy=k) or {"ok": True})
    monkeypatch.setattr(companion, "update_state", lambda **k: None)
    monkeypatch.setattr(companion, "installed_app_version", lambda s: "test")
    phone_has_app: dict = {"v": False}   # asked before the install: False = not there yet, True = there, None = could not ask
    monkeypatch.setattr(companion, "app_on_phone", lambda s: phone_has_app["v"])

    # `phone setup` with no --recording on a phone that never had the app: recording on, quiet 23:00-07:00 everywhere
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert res["ok"] and seen["rec"] == ["on"] and "warning" not in res
    assert seen["privacy"]["night_range"] == "23:00-07:00" and seen["privacy"]["night_home_only"] is False

    # the same command again once the app is there (repairing a connection): whatever the user chose stays
    seen.update(rec=[], privacy=None)
    phone_has_app["v"] = True
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert res["ok"] and seen["rec"] == [] and seen["privacy"] is None and "recording" not in res and "warning" not in res

    # adb could not answer "is it installed?": a hiccup is not a first install, so nothing is switched on, and it is said
    phone_has_app["v"] = None
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert res["ok"] and seen["rec"] == [] and seen["privacy"] is None and "没有改动录音设置" in res["warning"]

    # a night quiet the user already set is not overwritten
    phone_has_app["v"] = False
    monkeypatch.setattr(companion, "ctl_call", lambda *a, **k: {"ok": True, "data": {"config": {"mod_rec_cfg": {"night_enabled": False}}}})
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert seen["rec"] == ["on"] and seen["privacy"] is None
    monkeypatch.setattr(companion, "ctl_call", lambda *a, **k: {"ok": True, "data": {"config": {}}})

    # recording did not switch on / the quiet hours did not get written: the install still stands, but it says so
    seen.update(rec=[], privacy=None)
    monkeypatch.setattr(companion, "rec_control", lambda action, **k: seen["rec"].append(action) or {"ok": False, "error": "x"})
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert res["ok"] and "全天录音或夜间" in res["warning"]
    monkeypatch.setattr(companion, "rec_control", lambda action, **k: seen["rec"].append(action) or {"ok": True})
    monkeypatch.setattr(companion, "configure_privacy", lambda **k: {"ok": False, "error": "x"})
    res = companion.install_apk(serial="S1", recording_on_fresh=True)
    assert res["ok"] and "全天录音或夜间" in res["warning"]
    monkeypatch.setattr(companion, "configure_privacy", lambda **k: seen.update(privacy=k) or {"ok": True})
    seen.update(rec=[], privacy=None)

    # said out loud: --recording on / off are followed either way
    res = companion.install_apk(serial="S1", enable_recording=True)
    assert seen["rec"] == ["on"] and seen["privacy"]["night_home_only"] is False
    seen.update(rec=[], privacy=None)
    res = companion.install_apk(serial="S1", enable_recording=False)
    assert res["ok"] and seen["rec"] == ["off"] and seen["privacy"] is None


def test_after_an_update_it_is_told_whether_recording_came_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """12-23: installed while the phone slept, "ok", and nothing was recorded for two minutes."""
    from daily_pilot.phone import companion

    now = [0.0]
    phone = {"enabled": True, "should_record": True, "state": "recording", "last_beat_ms": 5000, "beats": False}  # what it said last before the update

    def status(*_a, **_k):
        if phone["beats"]:
            phone["last_beat_ms"] = 5000 + int(now[0] * 1000)
        return {"ok": True, "data": dict(phone)}

    monkeypatch.setattr(companion, "time", type("T", (), {"monotonic": lambda: now[0], "sleep": lambda s: now.__setitem__(0, now[0] + s)}))
    monkeypatch.setattr(companion, "ctl_call", status)
    assert companion._recording_is_back("S1") is False and now[0] >= 30
    now[0], phone["beats"] = 1.0, True
    assert companion._recording_is_back("S1") is True and now[0] < 5
    phone["should_record"] = False  # at night
    assert companion._recording_is_back("S1") is None
    monkeypatch.setattr(companion, "ctl_call", lambda *a, **k: {"ok": False, "error": "x"})
    assert companion._recording_is_back("S1") is None


def test_phone_setup_command_hands_the_recording_choice_to_the_installer(monkeypatch: pytest.MonkeyPatch, isolated_home: Path) -> None:
    from daily_pilot import cli

    got: list[dict] = []
    monkeypatch.setattr(cli, "ensure_adb", lambda auto_download=False: {"ok": True})
    monkeypatch.setattr(cli, "install_apk", lambda **k: got.append(k) or {"ok": True})
    monkeypatch.setattr(cli, "_emit", lambda result, as_json, **k: 0)
    for argv in (["phone", "setup"], ["phone", "setup", "--recording", "on"], ["phone", "setup", "--recording", "off"]):
        assert cli.main(argv) == 0
    # nothing said: on for a first install only; said out loud: exactly that, whether or not the app was there
    assert [(k["enable_recording"], k["recording_on_fresh"]) for k in got] == [(None, True), (True, False), (False, False)]


def test_packer_reads_what_the_phone_app_really_writes(isolated_home: Path, tmp_path: Path) -> None:
    """Line formats copied from the app's own code: Notif.java (the `row` object) and Timeline.java (`addAt`)."""
    data_dir = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(tmp_path / "vault")})

    (data_dir / "phone" / "notif").mkdir(parents=True)
    (data_dir / "phone" / "notif" / "20261204.jsonl").write_text(_jsonl([
        {"ts": _ms(9, 15), "ev": "post", "pkg": "com.android.mms", "key": "0|com.android.mms|1|null|10", "app": "短信", "id": 1,
         "ongoing": False, "title": "李四", "text": "合同已发邮箱", "count": 1},
        {"ts": _ms(9, 16), "ev": "remove", "pkg": "com.android.mms", "key": "0|com.android.mms|1|null|10", "reason": 1},
        {"ts": _ms(9, 30), "ev": "post", "pkg": "com.tencent.mm", "key": "0|com.tencent.mm|2|null|10", "private": True, "count": 1},
        {"ts": _ms(9, 31), "ev": "post", "pkg": "com.tencent.mm", "key": "0|com.tencent.mm|2|null|10", "private": True, "count": 2},
        {"ts": _ms(9, 40), "ev": "post", "pkg": "com.netease.cloudmusic", "key": "k", "app": "音乐", "id": 3, "ongoing": True, "title": "正在播放", "text": "某首歌"},
        {"ts": _ms(1, 5), "ev": "post", "pkg": "com.shop", "key": "k1", "app": "某商城", "id": 4, "ongoing": False, "title": "限时优惠", "text": "降价了", "count": 1},
        {"ts": _ms(2, 5), "ev": "post", "pkg": "com.shop", "key": "k2", "app": "某商城", "id": 5, "ongoing": False, "title": "限时优惠", "text": "降价了", "count": 2},
    ]), encoding="utf-8")
    (data_dir / "phone" / "timeline").mkdir(parents=True)
    (data_dir / "phone" / "timeline" / "20261204.jsonl").write_text(_jsonl([
        {"ts": _ms(7, 12), "source": "screen", "kind": "on", "data": {}},
        {"ts": _ms(7, 12), "source": "screen", "kind": "unlock", "data": {}},
        {"ts": _ms(7, 13), "source": "app", "kind": "fg", "data": {"pkg": "com.tencent.mm", "app": "微信"}},
        {"ts": _ms(7, 33), "source": "app", "kind": "bg", "data": {"pkg": "com.tencent.mm", "app": "微信"}},
        {"ts": _ms(7, 40), "source": "loc", "kind": "mode", "data": {"mode": "move", "why": "steps"}},
        {"ts": _ms(8, 52), "source": "steps", "kind": "segment", "data": {"from_ts": _ms(7, 40), "to_ts": _ms(8, 52), "steps": 1200}},
        {"ts": _ms(8, 48), "source": "loc", "kind": "fix", "data": {"lat": 31.2304, "lon": 121.4737, "acc": 18, "provider": "gps", "mode": "still"}},
        {"ts": _ms(8, 50), "source": "loc", "kind": "mode", "data": {"mode": "still", "why": "arrived"}},
        {"ts": _ms(11, 10), "source": "call", "kind": "phone_call", "data": {"start_ts": _ms(11, 2), "end_ts": _ms(11, 10), "dur_s": 480, "dir": "in"}},
        {"ts": _ms(12, 0), "source": "power", "kind": "hour", "data": {"level": 80}},
        {"ts": _ms(18, 35), "source": "loc", "kind": "mode", "data": {"mode": "move", "why": "steps"}},
        {"ts": _ms(23, 18), "source": "screen", "kind": "off", "data": {}},
    ]), encoding="utf-8")

    (data_dir / "pc").mkdir(parents=True)
    (data_dir / "pc" / "2026-12-04.jsonl").write_text(_jsonl([
        {"ts": 1, "time": "09:00:02", "app": "Excel", "title": "预算表.xlsx - Excel", "platform": "Windows"},
        {"ts": 2, "time": "09:30:02", "app": "Excel", "title": "报销单.xlsx - Excel", "platform": "Windows"},
        {"ts": 3, "time": "10:00:01", "app": "微信", "title": "微信", "platform": "Windows"},
    ]), encoding="utf-8")

    packed = pack_day_bundle("2026-12-04")
    assert packed["coverage"]["phone_notifs"] == 5           # two posts with words (one came twice) and two private ones
    assert packed["coverage"]["phone_timeline"] == 12
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "## 手机上的一天" in md and "07:12 第一次点亮" in md and "23:18 最后一次熄屏" in md
    assert "步数：1200 步" in md and "11:02 打进来的电话，8 分钟" in md and "微信 20 分钟" in md
    assert "08:48–18:35 上班的地方" in md                      # one fix, then nothing moved until 18:35
    assert "[09:15] 短信 李四：合同已发邮箱" in md and "微信 2 条" in md
    assert "同样的来了 2 次" in md and "正在播放" not in md      # repeats are one line, the player's standing notice is left out
    assert "[] " not in md and "/\n" not in md
    assert "- 09:00–09:30 Excel：预算表.xlsx、报销单.xlsx" in md and "- 10:00 微信\n" in md
    bundle = json.loads(Path(packed["bundle_json"]).read_text(encoding="utf-8"))
    assert bundle["phone_day"]["steps"] == 1200 and bundle["phone_day"]["places"][0]["how"] == "guess"


def test_packer_still_reads_older_hand_written_lines(isolated_home: Path, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(tmp_path / "vault")})
    (data_dir / "phone" / "notif").mkdir(parents=True)
    (data_dir / "phone" / "notif" / "20261204.jsonl").write_text(
        json.dumps({"iso": "2026-12-04T09:15:00", "app": "微信", "title": "李四", "text": "合同已发邮箱"}, ensure_ascii=False) + "\n", encoding="utf-8")
    (data_dir / "phone" / "timeline").mkdir(parents=True)
    (data_dir / "phone" / "timeline" / "20261204.jsonl").write_text(
        json.dumps({"iso": "2026-12-04T09:20:00", "m": "office", "k": "arrive"}, ensure_ascii=False) + "\n", encoding="utf-8")
    packed = pack_day_bundle("2026-12-04")
    assert packed["coverage"]["phone_notifs"] == 1 and packed["coverage"]["phone_timeline"] == 1
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "[09:15] 微信 李四：合同已发邮箱" in md and "[09:20] office/arrive" in md


_SKILL_PLACEHOLDERS = {
    "<品牌>": "xiaomi", "<路径>": "/tmp/demo", "<模式>": "merge", "<音频路径>": "/tmp/demo.m4a", "<音频>": "/tmp/demo.m4a",
    "<hint_id>": "rec_night_privacy", "<xxx>": "phone", "YYYY-MM-DD": "2026-12-04",
    "<dir>": "/tmp/demo", "<mode>": "subvault", "<id>": "comic",
}


def _normalize_skill_command(raw: str) -> str:
    """Turn a command as written for humans in a SKILL.md into something argparse can check."""
    raw = re.sub(r"\s+#\s.*$", "", raw.strip())  # trailing explanation
    for k, v in _SKILL_PLACEHOLDERS.items():
        raw = raw.replace(k, v)
    raw = re.sub(r"<([^<>|]+)\|[^<>]*>", r"\1", raw)  # <a|b|c> -> a
    if "{" not in raw:
        raw = re.sub(r"\[([^\[\]]+)\]", r"\1", raw)  # [--maybe this]
        raw = re.sub(r"([^\s|]+)(?:\|[^\s|]+)+", r"\1", raw)  # a|b|c -> a
    return re.sub(r"<[^<>]+>", "x", raw)  # any other fill-in-the-blank


def test_all_skill_cli_commands_are_valid() -> None:
    """Parse every `daily-pilot ...` command in the skills, their references and the guides against cli.build_parser()."""
    parser = build_parser()
    cmd_re = re.compile(r"`(daily-pilot [^`]+)`")
    block_re = re.compile(r"```bash\n(.*?)```", re.DOTALL)
    checked = 0
    guides = [*(REPO_ROOT / "skills").glob("*/SKILL.md"), *(REPO_ROOT / "skills").glob("*/references/*.md"),
              REPO_ROOT / "README.md", REPO_ROOT / "AGENTS.md", REPO_ROOT / "docs" / "ANY_AGENT.md"]
    for sk in guides:
        text = sk.read_text(encoding="utf-8")
        # 1. Every full command inside ```bash blocks must parse as-is
        for bm in block_re.finditer(text):
            for line in bm.group(1).splitlines():
                s = line.strip()
                if not s.startswith("daily-pilot "):
                    continue
                s = _normalize_skill_command(s)
                tokens = [t for t in shlex.split(s)[1:] if t != "--json"]
                args = parser.parse_args(tokens)
                assert args.cmd
                checked += 1
        # 2. Inline code references must also match real subcommands
        for m in cmd_re.finditer(text):
            raw = m.group(1).strip()
            if raw == "daily-pilot record publish":
                raw += " --input /tmp/demo.json"
            if raw == "daily-pilot setup apply":
                raw += " --json-data '{}'"
            raw = _normalize_skill_command(raw)
            tokens = [t for t in shlex.split(raw)[1:] if t != "--json"]
            args = parser.parse_args(tokens)
            assert args.cmd
            checked += 1
    assert checked >= 20


def test_sms_disabled_by_default_and_permissions_explainer(isolated_home: Path) -> None:
    from daily_pilot.phone.brands import PERMISSION_EXPLAINER
    from daily_pilot.phone.control import read_sms_codes

    cfg = load_config()
    assert cfg["phone"]["allow_sms_read"] is False
    assert cfg["phone"]["remote_tailscale"] is False

    res = read_sms_codes()
    assert res["ok"] is False
    assert res["code"] == "ERR_SMS_DISABLED"

    ids = {p["id"] for p in PERMISSION_EXPLAINER}
    assert "sms_read_opt_in" in ids
    assert "usb_debug_and_inject" in ids


def test_backfill_recent_days_packs_multiple_days(isolated_home: Path, tmp_path: Path) -> None:
    from daily_pilot.record.collector import backfill_recent_days

    apply_answers({
        "paths.data_dir": str(tmp_path / "data"),
        "paths.output_dir": str(tmp_path / "vault"),
        "phone.enabled": False,
        "wechat.enabled": False,
    })
    res = backfill_recent_days(days=3)
    assert res["ok"] is True
    assert res["days"] == 3
    assert len(res["bundles"]) == 3
    for b in res["bundles"]:
        assert Path(b["bundle_md"]).is_file()
        assert Path(b["bundle_json"]).is_file()
    # a fresh install has nothing from the days before: the result says so instead of inviting three blank pages
    assert [b["has_material"] for b in res["bundles"][:2]] == [False, False]
    assert set(res["with_material"]) <= {res["dates"][-1]} and ("不用补" in res["hint"] or res["dates"][-1] in res["hint"])


def test_empty_past_day_is_not_drawn_and_first_day_gets_its_panel(isolated_home: Path, tmp_path: Path) -> None:
    from datetime import datetime, timedelta

    from daily_pilot.story.render import WELCOME_CAPTION

    vault = tmp_path / "vault"
    apply_answers({"paths.data_dir": str(tmp_path / "data"), "paths.output_dir": str(vault)})
    today = datetime.now().date()
    yesterday, tomorrow = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()

    skipped = publish_daily_record({"date": yesterday}, vault_dir=str(vault))
    assert skipped["ok"] and skipped["skipped"] and not (vault / "story" / "data" / f"{yesterday}.json").exists()
    assert not (vault / "wiki" / "daily" / f"{yesterday}.md").exists()

    day = {"date": today.isoformat(), "summary": "下午把 Daily Pilot 装好了，晚上和李姐对了报表。",
           "story": {"title": "装好的第一天", "panels": [{"time": "00:01", "caption": "和李姐对了报表。"}]}}
    for _ in range(2):                                               # the noon and the evening run of the same day
        assert publish_daily_record(day, vault_dir=str(vault))["ok"]
    story = json.loads((vault / "story" / "data" / f"{today.isoformat()}.json").read_text(encoding="utf-8"))
    assert [p["caption"] for p in story["panels"]] == ["和李姐对了报表。", WELCOME_CAPTION] and story["first_day"]
    assert [p["n"] for p in story["panels"]] == [1, 2]

    nxt = {"date": tomorrow, "summary": "第二天。", "story": {"panels": [{"time": "09:00", "caption": "第二天照常上班。"}]}}
    assert publish_daily_record(nxt, vault_dir=str(vault))["ok"]
    story2 = json.loads((vault / "story" / "data" / f"{tomorrow}.json").read_text(encoding="utf-8"))
    assert len(story2["panels"]) == 1 and not story2.get("first_day")


def test_first_page_panel_goes_by_the_clock_and_knows_a_late_first_run(isolated_home: Path, tmp_path: Path) -> None:
    from datetime import datetime, timedelta

    from daily_pilot.config import update_state
    from daily_pilot.story.render import FIRST_PAGE_CAPTION, WELCOME_CAPTION

    apply_answers({"paths.data_dir": str(tmp_path / "data"), "paths.output_dir": str(tmp_path / "vault")})
    today = datetime.now().date()
    day = {"date": today.isoformat(), "summary": "x",
           "story": {"panels": [{"time": "8:05", "caption": "早上出门。"}, {"time": "21:30", "caption": "晚上回家。"}]}}

    def panels(vault: Path, date: str) -> list[str]:
        return [p["caption"] for p in json.loads((vault / "story" / "data" / f"{date}.json").read_text(encoding="utf-8"))["panels"]]

    # set up today at ten: the panel sits between 8:05 and 21:30 (as plain strings "8:05" sorts after "21:30")
    update_state(first_seen_at=f"{today.isoformat()}T10:00:00")
    assert publish_daily_record(day, vault_dir=str(tmp_path / "vault"))["ok"]
    assert panels(tmp_path / "vault", today.isoformat()) == ["早上出门。", WELCOME_CAPTION, "晚上回家。"]

    # set up last night, first page drawn today: it says "your first page", not "today you set it up"
    late = tmp_path / "late"
    update_state(first_seen_at=f"{(today - timedelta(days=1)).isoformat()}T23:50:00")
    assert publish_daily_record(day, vault_dir=str(late))["ok"]
    assert panels(late, today.isoformat()) == ["早上出门。", "晚上回家。", FIRST_PAGE_CAPTION]
    # a day from before the set-up, drawn afterwards from older material, is not where it began
    old = (today - timedelta(days=3)).isoformat()
    older = {"date": old, "summary": "x", "story": {"panels": [{"time": "09:00", "caption": "补画的一天。"}]}}
    assert publish_daily_record(older, vault_dir=str(late))["ok"]
    assert panels(late, old) == ["补画的一天。"]


def test_a_lone_sentence_about_an_empty_past_day_is_not_drawn_and_window_titles_lose_identifiers(isolated_home: Path, tmp_path: Path) -> None:
    from datetime import datetime, timedelta

    from daily_pilot.record.packer import pc_day_lines, tidy_title

    vault, data = tmp_path / "vault", tmp_path / "data"
    apply_answers({"paths.data_dir": str(data), "paths.output_dir": str(vault)})
    past = (datetime.now().date() - timedelta(days=2)).isoformat()
    (data / "bundles").mkdir(parents=True)
    cov = {"pc_samples": 0, "phone_transcripts": 0, "phone_notifs": 0, "phone_timeline": 0, "wechat_chats": 0}
    (data / "bundles" / f"{past}.json").write_text(json.dumps({"date": past, "coverage": cov}), encoding="utf-8")
    res = publish_daily_record({"date": past, "summary": "这一天没有留下记录。"}, vault_dir=str(vault))
    assert res["ok"] and res["skipped"] and not (vault / "story" / "data" / f"{past}.json").exists()
    # the same kind of sentence about a day that did leave something behind is a quiet day of this person: drawn
    (data / "bundles" / f"{past}.json").write_text(json.dumps({"date": past, "coverage": {**cov, "phone_timeline": 40}}), encoding="utf-8")
    res = publish_daily_record({"date": past, "summary": "在家歇了一天。"}, vault_dir=str(vault))
    assert res["ok"] and not res.get("skipped") and (vault / "story" / "data" / f"{past}.json").exists()

    assert tidy_title("收件箱 - li.wang@corp.com") == "收件箱 - （邮箱）"
    assert tidy_title("订单 20261205883311 详情") == "订单 （一串数字） 详情"
    assert tidy_title("信用卡 6225 8801 2345 6789 账单") == "信用卡 （一串数字） 账单"
    assert tidy_title("2026-12-05  周报.docx") == "2026-12-05 周报.docx"          # dates and small numbers stay
    assert pc_day_lines([{"time": "09:30:00", "app": "Outlook", "title": "收件箱 - li.wang@corp.com - Outlook"}]) == ["09:30 Outlook：收件箱 - （邮箱）"]


def test_claude_obsidian_three_layer_and_non_destructive_attach(isolated_home: Path, tmp_path: Path) -> None:
    vault = tmp_path / "existing_vault"
    (vault / "wiki").mkdir(parents=True)
    custom_agents = "# My Existing Custom Vault Rules\n"
    (vault / "AGENTS.md").write_text(custom_agents, encoding="utf-8")

    res = init_vault(vault)
    assert res["ok"] is True
    assert res["claude_obsidian_compatible"] is True
    # Must preserve existing user files untouched
    assert (vault / "AGENTS.md").read_text(encoding="utf-8") == custom_agents
    # Must create standard claude-obsidian layers
    assert (vault / ".raw").is_dir()
    assert (vault / "wiki" / "hot.md").is_file()
    assert (vault / "wiki" / "overview.md").is_file()
    assert (vault / "wiki" / "concepts").is_dir()
    assert (vault / "CLAUDE.md").is_file()

    # Publish must refresh wiki/hot.md
    publish_daily_record({
        "date": "2026-12-04",
        "summary": "对齐了 claude-obsidian 三层知识库。",
        "timeline": [],
        "todos": ["实测荣耀手机接入"],
        "decisions": [],
        "people": [],
    }, vault_dir=str(vault))
    hot = (vault / "wiki" / "hot.md").read_text(encoding="utf-8")
    assert "对齐了 claude-obsidian 三层知识库" in hot
    assert "实测荣耀手机接入" in hot


def test_call_sides_and_voiceprint_cosine() -> None:
    from daily_pilot.audio.call_sides import classify_side
    from daily_pilot.audio.voiceprint import cosine_similarity

    assert classify_side(100.0, 100.0) == ""
    assert classify_side(1200.0, 200.0) == "对方"
    assert classify_side(200.0, 1200.0) == "本方"
    assert classify_side(800.0, 700.0) == "双方"

    assert round(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 4) == 1.0
    assert round(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 4) == 0.0


def test_optimization_hints_and_dismiss(isolated_home: Path, tmp_path: Path) -> None:
    from daily_pilot.record.packer import dismiss_optimization_hint

    data_dir = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(tmp_path / "vault")})

    (data_dir / "phone" / "timeline").mkdir(parents=True)
    (data_dir / "phone" / "timeline" / "20261204.jsonl").write_text(
        _jsonl([
            {"ts": _ms(10, 5), "source": "call", "kind": "voip_call", "data": {"start_ts": _ms(10, 0), "end_ts": _ms(10, 5), "dur_s": 300}},
            {"ts": _ms(10, 6), "source": "loc", "kind": "fix", "data": {"lat": 31.2304, "lon": 121.4737, "acc": 18}},
        ]),
        encoding="utf-8",
    )
    (data_dir / "phone" / "transcripts").mkdir(parents=True)
    (data_dir / "phone" / "transcripts" / "rec_20261204_101500.json").write_text(
        json.dumps({"ok": True, "source_kind": "rec", "text": "讨论下午方案"}, ensure_ascii=False),
        encoding="utf-8",
    )

    p1 = pack_day_bundle("2026-12-04")
    hint_ids = {h["id"] for h in p1["optimization_hints"]}
    assert "rec_night_privacy" in hint_ids
    assert "call_recording_missing" in hint_ids

    dismiss_optimization_hint("rec_night_privacy")
    p2 = pack_day_bundle("2026-12-04")
    hint_ids2 = {h["id"] for h in p2["optimization_hints"]}
    assert "rec_night_privacy" not in hint_ids2


def test_check_update_script_and_ego_style_notice(isolated_home: Path, tmp_path: Path) -> None:
    manifest = tmp_path / "release-manifest.json"
    manifest.write_text(
        json.dumps({"version": "9.9.9", "notes": "新增通话分边与轻量声纹", "components": {}}),
        encoding="utf-8",
    )
    env = dict(os.environ, DAILY_PILOT_HOME=str(isolated_home), DAILY_PILOT_NO_BG_UPDATE_CHECK="1")
    p = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_update.py"), "--force", "--manifest-url", str(manifest)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=20,
    )
    assert p.returncode == 0
    assert "[daily-pilot:update]" in p.stdout
    assert "9.9.9" in p.stdout
    assert "新增通话分边与轻量声纹" in p.stdout


def test_companion_bridge_dual_channel_fallback(isolated_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify PC transparently falls back to token-authenticated Companion Bridge when ADB has no device."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from daily_pilot.config import upsert_device
    from daily_pilot.phone import adb as adb_mod
    from daily_pilot.phone.bridge import bridge_ping
    from daily_pilot.phone.companion import ctl_call, pull_companion_data
    from daily_pilot.phone.control import look_screen, tap_xy

    expected_tok = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    sample_content = b'{"iso":"2026-12-04T16:40:00+08:00","m":"loc","k":"fix"}\n'

    class MockBridge(BaseHTTPRequestHandler):
        def _auth(self) -> bool:
            return self.headers.get("X-DailyPilot-Token") == expected_tok

        def _json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._auth():
                self._json(403, {"ok": False, "error": "unauthorized"})
                return
            if self.path == "/ping":
                self._json(200, {"ok": True, "bridge": True, "a11y_ready": True, "sdk": 28})
            elif self.path.startswith("/files?dir=timeline"):
                self._json(200, {"ok": True, "entries": [{"path": "timeline/20261204.jsonl", "size": len(sample_content)}]})
            elif self.path.startswith("/files"):
                self._json(200, {"ok": True, "entries": []})
            elif self.path.startswith("/file?path=timeline%2F20261204.jsonl"):
                self.send_response(200)
                self.send_header("Content-Length", str(len(sample_content)))
                self.end_headers()
                self.wfile.write(sample_content)
            else:
                self._json(404, {"ok": False})

        def do_POST(self) -> None:
            if not self._auth():
                self._json(403, {"ok": False, "error": "unauthorized"})
                return
            ln = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(ln) if ln else b""
            if self.path == "/update/upload":
                self._json(200, {"ok": True, "state": "installing", "received_bytes": len(raw_body)})
                return
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            if self.path == "/ctl":
                self._json(200, {"ok": True, "light": "green", "red": 0, "method": body.get("method")})
            elif self.path == "/a11y/look":
                self._json(200, {
                    "ok": True,
                    "screen_on": True,
                    "ui_nodes": [{"text": "发送", "desc": "", "clickable": True, "cx": 900, "cy": 1800, "bounds": [850, 1750, 950, 1850]}],
                })
            elif self.path == "/a11y/tap":
                self._json(200, {"ok": True, "x": body.get("x"), "y": body.get("y")})
            else:
                self._json(404, {"ok": False})

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), MockBridge)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        upsert_device("honor_20", {"lan_ip": "127.0.0.1", "bridge_token": expected_tok, "bridge_port": port}, make_default=True)
        # Simulate ADB completely offline (e.g. Honor 20 unplugged USB and killed port 5555!)
        monkeypatch.setattr(adb_mod, "list_connected_devices", lambda: [])
        monkeypatch.setattr("daily_pilot.phone.companion.resolve_target_serial", lambda s=None: {"ok": False, "code": "ERR_NO_DEVICE"})
        monkeypatch.setattr("daily_pilot.phone.control.resolve_target_serial", lambda s=None: {"ok": False, "code": "ERR_NO_DEVICE"})

        p = bridge_ping()
        assert p["ok"] is True and p["ping"]["a11y_ready"] is True

        v = look_screen(with_ocr=False)
        assert v["ok"] is True and v["transport"] == "companion_bridge" and v["tree_count"] == 1

        tp = tap_xy(900, 1800)
        assert tp["ok"] is True and tp["transport"] == "companion_bridge"

        ct = ctl_call("selftest")
        assert ct["ok"] is True and ct["transport"] == "companion_bridge" and ct["data"]["light"] == "green"

        pl = pull_companion_data(data_dir=tmp_path / "pulled_phone")
        assert pl["ok"] is True and pl["transport"] == "companion_bridge" and pl["downloaded_files"] == 1
        assert (tmp_path / "pulled_phone" / "timeline" / "20261204.jsonl").read_bytes() == sample_content

        from daily_pilot.phone.bridge import bridge_push_apk

        fake_apk = tmp_path / "update.apk"
        fake_apk.write_bytes(b"PK\x03\x04" + b"A" * 2048)
        ota = bridge_push_apk(fake_apk)
        assert ota["ok"] is True and ota["pushed"] is True and ota["updater"]["received_bytes"] == 2052
    finally:
        srv.shutdown()
        srv.server_close()


def test_flexible_cli_config_and_kv_parsing(isolated_home: Path) -> None:
    from daily_pilot.phone.companion import parse_kv_pairs

    parsed = parse_kv_pairs([
        "mod_rec_cfg.bitrate_kbps=48",
        "mod_loc_cfg.move_gps=false",
        "ivl_scale=1.5",
        'home_ssids=["MyWiFi","Office"]',
        "mod_rec_cfg.night_from=23:30",
        "old_key=null",
    ])
    assert parsed["mod_rec_cfg.bitrate_kbps"] == 48
    assert parsed["mod_loc_cfg.move_gps"] is False
    assert parsed["ivl_scale"] == 1.5
    assert parsed["home_ssids"] == ["MyWiFi", "Office"]
    assert parsed["mod_rec_cfg.night_from"] == "23:30"
    assert parsed["old_key"] is None

    parser = build_parser()
    for cmd in (
        ["setup", "set", "record.tick_interval_minutes=15", "asr.silence_db=-30"],
        ["phone", "ctl", "set_config", "--json-data", '{"mod_rec_cfg.bitrate_kbps":48}'],
        ["phone", "ctl", "module", "--arg", "loc:on"],
        ["phone", "config", "schema", "--group", "rec"],
        ["phone", "config", "get", "mod_rec_cfg.bitrate_kbps"],
        ["phone", "config", "set", "mod_rec_cfg.bitrate_kbps=48", "mod_loc_cfg.quality=high"],
        ["phone", "config", "reset", "mod_rec_cfg.bitrate_kbps"],
        ["phone", "module", "rec", "on"],
        ["phone", "open", "微信"],
        ["phone", "list-apps", "--query", "微信"],
        ["phone", "current-app"],
        ["phone", "long-press", "540", "1200", "--ms", "900"],
        ["phone", "app-log", "--lines", "50"],
        ["phone", "timeline"],
        ["phone", "power", "--days", "3"],
        ["phone", "tap", "取消"],
        ["phone", "unlock", "status"],
        ["phone", "unlock", "config", "--mode", "swipe"],
        ["phone", "unlock", "run"],
        ["phone", "unlock", "sleep"],
        ["vault", "info"],
        ["vault", "init", "--dir", "/tmp/demo", "--mode", "merge"],
    ):
        ns = parser.parse_args(cmd)
        assert ns.cmd in ("setup", "phone", "vault")


def test_vault_merge_preserves_existing_hot_md_and_unlock_safety(isolated_home: Path, tmp_path: Path) -> None:
    from daily_pilot.phone.unlock import configure_unlock, ensure_unlocked, unlock_status
    from daily_pilot.record.vault import update_hot_cache, vault_info

    # 1. Existing claude-obsidian vault with custom hot.md must NEVER be overwritten on merge/publish!
    existing_vault = tmp_path / "my_obsidian"
    (existing_vault / "wiki").mkdir(parents=True)
    custom_hot = "# 我的原有热缓存\n\n- 原有主线：做大做强\n"
    (existing_vault / "wiki" / "hot.md").write_text(custom_hot, encoding="utf-8")

    res = init_vault(existing_vault, mode="merge")
    assert res["ok"] is True and res["mode"] == "merge"
    update_hot_cache(existing_vault, "2026-12-04", "今天完成实测", ["明天复盘"])
    hot_after = (existing_vault / "wiki" / "hot.md").read_text(encoding="utf-8")
    assert "原有主线：做大做强" in hot_after
    assert "<!-- daily-pilot:hot:start -->" in hot_after
    assert "今天完成实测" in hot_after

    # Second refresh replaces ONLY the delimited block, still keeping user content intact
    update_hot_cache(existing_vault, "2026-12-05", "第二天新进展", [])
    hot_after2 = (existing_vault / "wiki" / "hot.md").read_text(encoding="utf-8")
    assert "原有主线：做大做强" in hot_after2
    assert "第二天新进展" in hot_after2
    assert "今天完成实测" not in hot_after2

    info = vault_info(str(existing_vault))
    assert info["ok"] is True and info["initialized"] is True

    # 2. Unlock MUST be disabled by default and refuse to run until opted in
    st0 = unlock_status()
    assert st0["enabled"] is False
    r0 = ensure_unlocked()
    assert r0["ok"] is False and r0["code"] == "ERR_UNLOCK_DISABLED"

    # Configure swipe unlock -> enables opt-in
    c1 = configure_unlock(mode="swipe")
    assert c1["ok"] is True and c1["enabled"] is True
    assert unlock_status()["mode"] == "swipe"


def test_vault_merge_and_subvault_idempotent(tmp_path: Path):
    from daily_pilot.record.vault import init_vault

    existing = tmp_path / "my-obsidian"
    existing.mkdir()
    (existing / "MyNote.md").write_text("# My Existing Note\n", encoding="utf-8")
    (existing / "AGENTS.md").write_text("# User Original Rules\nKeep this.\n", encoding="utf-8")
    (existing / "wiki").mkdir()
    (existing / "wiki" / "index.md").write_text("# Old Index\n", encoding="utf-8")

    res1 = init_vault(existing, mode="merge", save_to_config=False)
    assert res1["mode"] == "merge"
    assert (existing / "MyNote.md").read_text(encoding="utf-8") == "# My Existing Note\n"
    agents_txt = (existing / "AGENTS.md").read_text(encoding="utf-8")
    assert "# User Original Rules" in agents_txt
    assert "<!-- daily-pilot:start -->" in agents_txt
    assert "<!-- daily-pilot:start -->" in (existing / "wiki" / "index.md").read_text(encoding="utf-8")

    # Idempotent second call must not duplicate markers
    res2 = init_vault(existing, mode="merge", save_to_config=False)
    assert res2["merged"] == []
    assert (existing / "AGENTS.md").read_text(encoding="utf-8").count("<!-- daily-pilot:start -->") == 1

    # Subvault mode isolates into DailyPilot/
    sub_res = init_vault(existing, mode="subvault", save_to_config=False)
    assert sub_res["mode"] == "subvault"
    assert Path(sub_res["vault_dir"]) == existing / "DailyPilot"
    assert (existing / "DailyPilot" / "wiki" / "hot.md").is_file()


def test_skill_install_includes_universal_global_roots(tmp_path: Path, monkeypatch):
    from daily_pilot import skill_sync

    fake_home = tmp_path / "home"
    (fake_home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(fake_home / ".daily-pilot"))

    res = skill_sync.install_skills()
    roots = set(res["roots"])
    assert set(skill_sync.load_state()["installed_skill_roots"]) == roots
    assert str((fake_home / ".agents" / "skills").resolve()) in roots
    assert str((fake_home / ".codex" / "skills").resolve()) in roots
    assert str((fake_home / ".claude" / "skills").resolve()) in roots
    for r in roots:
        assert (Path(r) / "daily-pilot-record" / "SKILL.md").is_file()
        assert (Path(r) / "daily-pilot-setup" / "SKILL.md").is_file()


def test_pc_retention_auto_cleanup_on_publish_and_safety_guards(isolated_home: Path, tmp_path: Path) -> None:
    from datetime import date
    from daily_pilot.record.retention import retention_status, run_pc_retention

    data_dir = tmp_path / "data"
    vault_dir = tmp_path / "vault"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(vault_dir)})
    init_vault(vault_dir, save_to_config=False)

    # Published old day: 2026-11-10 (24 days before 2026-12-04)
    (vault_dir / "wiki" / "daily" / "2026-11-10.md").write_text("# 2026-11-10\n", encoding="utf-8")
    # Unpublished old day: 2026-11-05 (NO wiki/daily/2026-11-05.md!)

    # 1. Old audio WITH transcript on published day -> MUST BE DELETED
    rec_pub = data_dir / "phone" / "rec" / "20261110"
    rec_pub.mkdir(parents=True)
    f_audio_del = rec_pub / "rec_20261110_090000.m4a"
    f_audio_del.write_bytes(b"M4A" * 1024)
    trans_dir = data_dir / "phone" / "transcripts"
    trans_dir.mkdir(parents=True)
    f_transcript = trans_dir / "rec_20261110_090000.json"
    f_transcript.write_text('{"ok": true, "text": "hello"}', encoding="utf-8")

    # 2. Old audio WITHOUT transcript on published day -> MUST BE KEPT BACK
    f_audio_notrans = rec_pub / "rec_20261110_100000.m4a"
    f_audio_notrans.write_bytes(b"M4A" * 1024)

    # 3. Old raw phone log / wechat snapshot / bundle on published day -> MUST BE DELETED
    (data_dir / "phone" / "notif").mkdir(parents=True)
    f_notif_del = data_dir / "phone" / "notif" / "20261110.jsonl"
    f_notif_del.write_text('{"app":"wx"}\n', encoding="utf-8")
    (data_dir / "wechat").mkdir(parents=True)
    f_wx_del = data_dir / "wechat" / "2026-11-10.json"
    f_wx_del.write_text('{"ok":true}', encoding="utf-8")
    (data_dir / "bundles").mkdir(parents=True)
    f_bun_del = data_dir / "bundles" / "2026-11-10.md"
    f_bun_del.write_text("# bundle", encoding="utf-8")

    # 4. Old raw wechat snapshot on UNPUBLISHED day -> MUST BE KEPT BACK
    f_wx_unpub = data_dir / "wechat" / "2026-11-05.json"
    f_wx_unpub.write_text('{"ok":true}', encoding="utf-8")

    # 5. Recent audio within 15-day retention window -> MUST BE KEPT
    rec_recent = data_dir / "phone" / "rec" / "20261201"
    rec_recent.mkdir(parents=True)
    f_audio_recent = rec_recent / "rec_20261201_090000.m4a"
    f_audio_recent.write_bytes(b"M4A" * 512)
    (trans_dir / "rec_20261201_090000.json").write_text('{"ok": true}', encoding="utf-8")

    # Dry run first must not delete anything
    dry = run_pc_retention(dry_run=True, data_dir=data_dir, vault_dir=vault_dir, today=date(2026, 12, 4))
    assert dry["ok"] is True and dry["dry_run"] is True and dry["deleted_files"] == 4
    assert f_audio_del.exists() and f_wx_del.exists()

    # Publish today's record -> automatically triggers PC retention!
    pub_res = publish_daily_record({"date": "2026-12-04", "summary": "今日整理完成"}, vault_dir=str(vault_dir))
    assert pub_res["ok"] is True
    ret = pub_res["retention"]
    assert ret["ok"] is True and ret["deleted_files"] >= 4
    assert not f_audio_del.exists()
    assert not f_notif_del.exists()
    assert not f_wx_del.exists()
    assert not f_bun_del.exists()
    # Strictly protected items survive!
    assert f_transcript.exists()
    assert (vault_dir / "wiki" / "daily" / "2026-11-10.md").exists()
    assert f_audio_notrans.exists() and "rec_20261110_100000.m4a" in ret["kept_back"]["untranscribed_audio"]
    assert f_wx_unpub.exists() and "2026-11-05" in ret["kept_back"]["unpublished_days"]
    assert f_audio_recent.exists()

    st = retention_status(include_phone=False)
    assert st["ok"] is True and st["policy"]["auto_cleanup_on_publish"] is True


def test_phone_confirm_after_pull_sha256_and_skip_active(isolated_home: Path, tmp_path: Path, monkeypatch) -> None:
    import base64
    import hashlib
    import os
    import time
    from datetime import date
    from daily_pilot.phone import companion
    from daily_pilot.record.retention import confirm_pulled_phone_files

    phone_dir = tmp_path / "phone"
    old_rec_dir = phone_dir / "rec" / "20261203"
    old_rec_dir.mkdir(parents=True)
    f_rec = old_rec_dir / "rec_20261203_120000.m4a"
    f_rec.write_bytes(b"finished-audio-payload")
    old_ts = time.time() - 600
    os.utime(f_rec, (old_ts, old_ts))

    # Active recording modified just now (<180s) -> must skip
    f_rec_fresh = old_rec_dir / "rec_20261203_120500.m4a"
    f_rec_fresh.write_bytes(b"active-audio")

    # Past-day JSONL -> confirm; Today's JSONL -> skip!
    notif_dir = phone_dir / "notif"
    notif_dir.mkdir(parents=True)
    f_notif_past = notif_dir / "20261203.jsonl"
    f_notif_past.write_text('{"k":1}\n', encoding="utf-8")
    f_notif_today = notif_dir / "20261204.jsonl"
    f_notif_today.write_text('{"k":2}\n', encoding="utf-8")

    captured: list[tuple[str, str]] = []

    def fake_ctl_call(method, payload=None, raw_arg=None, serial=None, allow_bridge_fallback=True):
        captured.append((method, raw_arg or ""))
        return {"ok": True, "data": {"added": 2, "duplicate": 0}}

    monkeypatch.setattr(companion, "ctl_call", fake_ctl_call)

    res1 = confirm_pulled_phone_files(base_dir=phone_dir, today=date(2026, 12, 4))
    assert res1["ok"] is True and res1["confirmed_new"] == 2 and res1["skipped_active"] == 2
    assert len(captured) == 1 and captured[0][0] == "confirm" and captured[0][1].startswith("b64:")
    lines = base64.b64decode(captured[0][1][4:]).decode("utf-8").strip().splitlines()
    assert len(lines) == 2
    rec_sha = hashlib.sha256(b"finished-audio-payload").hexdigest()
    assert any(f"rec/20261203/rec_20261203_120000.m4a\t{len(b'finished-audio-payload')}\t{rec_sha}" == ln for ln in lines)
    assert any(ln.startswith("notif/20261203.jsonl\t") for ln in lines)

    # Second run must not re-send already-confirmed files
    res2 = confirm_pulled_phone_files(base_dir=phone_dir, today=date(2026, 12, 4))
    assert res2["ok"] is True and res2["confirmed_new"] == 0 and res2["already_confirmed"] == 2
    assert len(captured) == 1

    # Retention CLI commands parse cleanly
    parser = build_parser()
    for cmd in (
        ["retention"],
        ["retention", "status", "--no-phone"],
        ["retention", "run", "--dry-run"],
        ["retention", "config", "--audio-days", "10", "--auto-on-publish", "on", "--phone-cleanup", "on"],
        ["retention", "confirm-phone"],
        ["retention", "sync-phone"],
    ):
        ns = parser.parse_args(cmd)
        assert ns.cmd == "retention"


def test_grant_permissions_autodetects_xiaomi_and_sets_uid_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.phone import companion

    calls: list[list[str]] = []

    def fake_adb(args: list[str], serial: str | None = None, timeout: int = 8):
        calls.append(list(args))
        out = "34\n" if "ro.build.version.sdk" in args else ""
        return type("P", (), {"returncode": 0, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(companion, "resolve_target_serial", lambda s=None: {"ok": True, "serial": "S1"})
    monkeypatch.setattr(companion, "probe_device_info", lambda s: {"brand_key": "xiaomi"})
    monkeypatch.setattr(companion, "run_adb", fake_adb)
    monkeypatch.setattr(companion, "load_config", lambda: {"phone": {"app_package": "app.dailypilot.companion", "allow_sms_read": False}})
    monkeypatch.setattr(companion.time, "sleep", lambda _s: None)

    res = companion.grant_permissions(serial="S1", brand_key="generic")
    assert res["ok"] is True and res["brand_key"] == "xiaomi"
    # HyperOS double-grant applies UID-scoped overlay, MIUIOPs, and ACCESS_RESTRICTED_SETTINGS.
    assert calls.count(["shell", "appops", "set", "--uid", "app.dailypilot.companion", "SYSTEM_ALERT_WINDOW", "allow"]) == 2
    assert calls.count(["shell", "appops", "set", "app.dailypilot.companion", "ACCESS_RESTRICTED_SETTINGS", "allow"]) == 2
    assert ["shell", "appops", "set", "--uid", "app.dailypilot.companion", "10020", "allow"] in calls
    assert ["shell", "appops", "set", "--uid", "app.dailypilot.companion", "10021", "allow"] in calls


def test_a_phone_that_falls_silent_during_an_install_keeps_its_microphone(monkeypatch: pytest.MonkeyPatch) -> None:
    """12-24: through a relay the phone went quiet for eight seconds in the middle of the granting. The install stopped
    there with a traceback, and HyperOS had just taken the microphone back."""
    import subprocess

    from daily_pilot.phone import bridge, companion
    from daily_pilot.record import retention

    pkg, has, quiet = "app.dailypilot.companion", set(), {"dumpsys deviceidle": 1, "pm grant": 1}

    def fake_adb(args: list[str], serial: str | None = None, timeout: float = 8):
        line = " ".join(args[1:])
        for k in quiet:
            if line.startswith(k) and quiet[k]:
                quiet[k] -= 1
                raise subprocess.TimeoutExpired(args, timeout)
        out = "Success"
        if "ro.build.version.sdk" in line:
            out = "34"
        elif line.startswith("pm grant"):
            has.add(args[-1])
        elif line == f"dumpsys package {pkg}":
            out = "    User 0: installed=true\n      runtime permissions:\n" + "".join(
                f"        {p}: granted={str(p in has).lower()}, flags=[ X]\n" for p, _lo, _hi in companion.RUNTIME_PERMISSIONS)
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(companion, "resolve_target_serial", lambda s=None: {"ok": True, "serial": "S1"})
    monkeypatch.setattr(companion, "probe_device_info", lambda s: {"brand_key": "generic"})
    monkeypatch.setattr(companion, "find_or_download_apk", lambda p=None: {"ok": True, "path": "x.apk"})
    monkeypatch.setattr(companion, "run_adb", fake_adb)
    monkeypatch.setattr(companion, "load_config", lambda: {"phone": {"app_package": pkg}})
    monkeypatch.setattr(companion, "load_state", dict)
    monkeypatch.setattr(companion, "update_state", lambda **k: None)
    monkeypatch.setattr(companion, "ctl_call", lambda *a, **k: {"ok": True, "data": {}})
    monkeypatch.setattr(bridge, "pair_bridge_via_adb", lambda **k: {"ok": True})
    monkeypatch.setattr(retention, "sync_phone_cleanup_config", lambda **k: {"ok": True})
    res = companion.install_apk(serial="S1")
    assert res["ok"] and "android.permission.RECORD_AUDIO" in has and "warning" not in res

    # one the phone will not give back, however often it is asked: that is said, by its name
    has.clear()
    real = fake_adb
    monkeypatch.setattr(companion, "run_adb", lambda args, **k: subprocess.CompletedProcess(args, 1, "", "SecurityException")
                        if args[-1] == "android.permission.RECORD_AUDIO" else real(args, **k))
    assert "RECORD_AUDIO" in companion.install_apk(serial="S1")["warning"]

    # the file itself takes for ever: said in words, and what may have been installed all the same gets its permissions
    has.clear()

    def slow(args: list[str], **k):
        if args[0] == "install":
            raise subprocess.TimeoutExpired(args, 1)
        return real(args, **k)

    asked: list[str] = []
    monkeypatch.setattr(companion, "run_adb", lambda args, **k: asked.append(" ".join(args)) or slow(args, **k))
    res = companion.install_apk(serial="S1", chat_preview=False)
    assert not res["ok"] and res["code"] == "ERR_INSTALL_SLOW" and "android.permission.RECORD_AUDIO" in has
    assert not any("allow_listener" in a for a in asked)      # "count the chat notices only" is not written yet: it is not to read them

    # gone right after the file was put on: not asked a hundred more times, and it is said that nobody knows
    def gone(args: list[str], timeout: float = 8, **k):
        asked.append(" ".join(args))
        if args[0] != "install":
            raise subprocess.TimeoutExpired(args, timeout)
        return subprocess.CompletedProcess(args, 0, "Success", "")

    asked.clear()
    monkeypatch.setattr(companion, "run_adb", gone)
    monkeypatch.setattr(companion, "_recording_is_back", lambda s: None)
    res = companion.install_apk(serial="S1")
    assert "没能核对" in res["warning"] and len(asked) < 15, asked


def test_android_orientation_follows_system_and_guards_direction_lock() -> None:
    import xml.etree.ElementTree as ET

    android_ns = "{http://schemas.android.com/apk/res/android}"
    manifest = ET.parse(REPO_ROOT / "apps" / "android-companion" / "AndroidManifest.xml").getroot()
    app = manifest.find("application")
    assert app is not None

    activities = {
        el.attrib[f"{android_ns}name"]: el
        for el in app.findall("activity")
    }
    # No activity hard-locks screenOrientation statically (keeps auto-rotate working and translucent API 26 safe)
    for name, el in activities.items():
        assert f"{android_ns}screenOrientation" not in el.attrib, f"{name} must not hardcode screenOrientation"

    for name in (".MainActivity", ".PcRemoteActivity"):
        cc = activities[name].attrib.get(f"{android_ns}configChanges", "")
        assert "orientation" in cc and "screenSize" in cc, f"{name} must handle orientation|screenSize"

    src_dir = REPO_ROOT / "apps" / "android-companion" / "src" / "app" / "dailypilot" / "companion"
    guard = (src_dir / "OrientationGuard.java").read_text(encoding="utf-8")
    assert "ACCELEROMETER_ROTATION" in guard
    assert "SCREEN_ORIENTATION_USER" in guard
    assert "SCREEN_ORIENTATION_PORTRAIT" in guard
    for fname in ("MainActivity.java", "PcRemoteActivity.java", "SettingsActivity.java", "LogActivity.java"):
        assert "OrientationGuard.attach" in (src_dir / fname).read_text(encoding="utf-8"), fname


def test_timeline_view_handles_ai_reader_overlay_back() -> None:
    src = (REPO_ROOT / "apps" / "android-companion" / "src" / "app" / "dailypilot" / "companion" / "TimelineView.java").read_text(encoding="utf-8")
    assert "window.dpOverlayOpen" in src
    assert "window.dpOverlayClose" in src
    assert "dpTlHost" in src





