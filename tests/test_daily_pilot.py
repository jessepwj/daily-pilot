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

from daily_pilot import REPO_ROOT, __version__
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
    assert mig["schema_version"] == 1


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
        p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20)
        data = json.loads(p.stdout)
        assert data["version"] == __version__
        assert isinstance(data["checks"], list) and len(data["checks"]) >= 6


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


def test_packer_reads_companion_yyyymmdd_notif_and_timeline(isolated_home: Path, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    apply_answers({"paths.data_dir": str(data_dir), "paths.output_dir": str(tmp_path / "vault")})

    (data_dir / "phone" / "notif").mkdir(parents=True)
    (data_dir / "phone" / "notif" / "20261204.jsonl").write_text(
        json.dumps({"iso": "2026-12-04T09:15:00+08:00", "app": "微信", "title": "李四", "text": "合同已发邮箱"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (data_dir / "phone" / "timeline").mkdir(parents=True)
    (data_dir / "phone" / "timeline" / "20261204.jsonl").write_text(
        json.dumps({"iso": "2026-12-04T09:20:00+08:00", "m": "loc", "k": "arrive_office"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    packed = pack_day_bundle("2026-12-04")
    assert packed["coverage"]["phone_notifs"] == 1
    assert packed["coverage"]["phone_timeline"] == 1
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "合同已发邮箱" in md


def test_all_skill_cli_commands_are_valid() -> None:
    """Parse every `daily-pilot ...` command mentioned in the 4 SKILL.md files against cli.build_parser()."""
    parser = build_parser()
    cmd_re = re.compile(r"`(daily-pilot [^`]+)`")
    block_re = re.compile(r"```bash\n(.*?)```", re.DOTALL)
    checked = 0
    for sk in (REPO_ROOT / "skills").glob("*/SKILL.md"):
        text = sk.read_text(encoding="utf-8")
        # 1. Every full command inside ```bash blocks must parse as-is
        for bm in block_re.finditer(text):
            for line in bm.group(1).splitlines():
                s = line.strip()
                if not s.startswith("daily-pilot "):
                    continue
                s = (
                    s.replace("<品牌>", "xiaomi")
                    .replace("<路径>", "/tmp/demo")
                    .replace("<音频路径>", "/tmp/demo.m4a")
                    .replace("<hint_id>", "rec_night_privacy")
                    .replace("<xxx>", "phone")
                    .replace("YYYY-MM-DD", "2026-12-04")
                )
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
            raw = (
                raw.replace("<品牌>", "xiaomi")
                .replace("<路径>", "/tmp/demo")
                .replace("<模式>", "merge")
                .replace("<音频路径>", "/tmp/demo.m4a")
                .replace("<hint_id>", "rec_night_privacy")
                .replace("<xxx>", "phone")
                .replace("YYYY-MM-DD", "2026-12-04")
            )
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
        json.dumps({"iso": "2026-12-04T10:00:00+08:00", "m": "call", "k": "voip_call"}) + "\n"
        + json.dumps({"iso": "2026-12-04T10:05:00+08:00", "m": "loc", "k": "fix"}) + "\n",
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
    monkeypatch.setattr(skill_sync, "load_state", lambda: {})
    monkeypatch.setattr(skill_sync, "update_state", lambda **kw: kw)

    res = skill_sync.install_skills()
    roots = set(res["roots"])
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


