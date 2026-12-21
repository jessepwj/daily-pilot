"""Tests for shared voice_commands scanner and simple-tier pack/publish integration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from daily_pilot import config
from daily_pilot.record import packer, publisher, voice_commands as VC


def test_match_trigger_exact_alias_homophone_fuzzy():
    triggers = ["助理派活"]
    aliases = ["派活口令"]

    m1 = VC.match_trigger("刚才看到一个好工具，助理派活帮我调研一下", triggers, aliases)
    assert m1 and m1["match_type"] == "exact" and m1["trigger"] == "助理派活"

    m2 = VC.match_trigger("派活口令 查一下下周机票", triggers, aliases)
    assert m2 and m2["match_type"] == "alias"

    # Homophone ASR error: 助力派货 -> matches homophone groups
    m3 = VC.match_trigger("嗯助力派货帮我查一下这个开源项目", triggers, aliases)
    assert m3 and m3["match_type"] == "homophone"

    # 1-char fuzzy error on 4-char Chinese trigger: 助理派伙 / 助理买活
    m4 = VC.match_trigger("助理买活 整理一下刚才看到的资料", triggers, aliases)
    assert m4 and m4["match_type"] == "fuzzy"

    # Normal chatter should not match
    assert VC.match_trigger("今天中午咱们吃什么面条", triggers, aliases) is None
    assert VC.match_trigger("助理下午开会", triggers, aliases) is None


def test_scan_rows_window_silence_and_dedup():
    rows = [
        {"t": 36000.0, "e": 36004.0, "who": "本人", "text": "刚才在刷一个很有意思的项目"},
        {"t": 36010.0, "e": 36015.0, "who": "本人", "text": "助理派活，帮我调研一下这个开源仓库的架构"},
        {"t": 36018.0, "e": 36023.0, "who": "本人", "text": "重点看它的插件机制和性能"},
        {"t": 36025.0, "e": 36028.0, "who": "本人", "text": "对了助理派活再看看有没有替代品"},
        # 50s silence gap -> should stop before this unrelated sentence
        {"t": 36080.0, "e": 36084.0, "who": "他人", "text": "中午去吃火锅吧"},
    ]
    cands = VC.scan_rows(rows, "2026-12-07", ["助理派活"], pre_sec=60, post_sec=240, silence_gap=30)
    assert len(cands) == 1
    c = cands[0]
    assert c["cmd_id"].startswith("VC-1207-1000-")
    assert "很有意思的项目" in c["snippet"]
    assert "插件机制和性能" in c["snippet"]
    assert "替代品" in c["snippet"]
    assert "火锅" not in c["snippet"]

    # Deterministic ID on re-scan
    cands2 = VC.scan_rows(rows, "2026-12-07", ["助理派活"], pre_sec=60, post_sec=240, silence_gap=30)
    assert cands2[0]["cmd_id"] == c["cmd_id"]


def test_simple_tier_pack_and_publish_continuity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "vault"
    cfg = config.default_config()
    cfg["paths"]["data_dir"] = str(data_dir)
    cfg["paths"]["output_dir"] = str(out_dir)
    cfg["story"]["enabled"] = False
    cfg["retention"]["auto_cleanup_on_publish"] = False
    cfg["voice_commands"] = {
        "enabled": True,
        "triggers": ["助理派活"],
        "aliases": [],
        "pre_seconds": 60,
        "post_seconds": 240,
        "silence_gap_seconds": 30,
    }
    config.save_config(cfg, backup=False)

    tdir = data_dir / "phone" / "transcripts"
    tdir.mkdir(parents=True)
    (tdir / "rec_20261207_143000.json").write_text(
        json.dumps(
            {
                "source_kind": "rec",
                "file_mtime": "2026-12-07T14:32:00",
                "text": "刚才看到一个很有意思的笔记软件。助理派活，帮我调研一下它的同步机制和定价。另外演示一下，助力派货就是用来触发功能的。",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    packed = packer.pack_day_bundle("2026-12-07")
    assert packed["ok"]
    assert packed["voice_commands_pending"] >= 1
    md = Path(packed["bundle_md"]).read_text(encoding="utf-8")
    assert "## 语音关键词指令（程序预扫）" in md
    bundle = json.loads(Path(packed["bundle_json"]).read_text(encoding="utf-8"))
    cmd_id = bundle["voice_commands"][0]["cmd_id"]

    # 1. Publishing without voice_commands_review surfaces unreviewed hint
    res_unrev = publisher.publish_daily_record(
        {"date": "2026-12-07", "summary": "下午调研笔记软件。", "timeline": [], "todos": [], "decisions": [], "people": []},
        vault_dir=str(out_dir),
    )
    assert res_unrev["ok"]
    assert res_unrev["voice_commands_unreviewed"][0]["cmd_id"] == cmd_id

    # 2. Publishing with accept verdict writes AI todo and updates cross-round state
    res_acc = publisher.publish_daily_record(
        {
            "date": "2026-12-07",
            "summary": "下午调研笔记软件。",
            "timeline": [],
            "todos": [],
            "decisions": [],
            "people": [],
            "voice_commands_review": [
                {
                    "id": cmd_id,
                    "verdict": "accept",
                    "task": "调研某笔记软件的同步机制和定价",
                    "quote": "助理派活，帮我调研一下它的同步机制和定价。",
                    "risk": False,
                }
            ],
        },
        vault_dir=str(out_dir),
    )
    assert res_acc["ok"]
    assert "voice_commands_unreviewed" not in res_acc
    assert len(res_acc["voice_commands_accepted"]) == 1
    assert res_acc["voice_commands_accepted"][0]["todo_id"]
    todos_md = (out_dir / "wiki" / "todos.md").read_text(encoding="utf-8")
    assert "【语音指令】调研某笔记软件的同步机制和定价" in todos_md

    # 3. Re-packing the same day marks the command as already handled (no duplicate dispatch)
    packed2 = packer.pack_day_bundle("2026-12-07")
    assert packed2["voice_commands_pending"] == 0
    md2 = Path(packed2["bundle_md"]).read_text(encoding="utf-8")
    assert "本日已处理过的语音关键词片段" in md2


def test_natural_idea_triggers_with_fuzzy_off():
    triggers = ["有个想法", "记一个想法", "记个想法", "有个灵感", "记个灵感"]
    aliases = ["记下想法", "有个点子"]

    # Exact hits
    assert VC.match_trigger("我刚才突然有个想法，可以做个小工具", triggers, aliases, fuzzy=False)["match_type"] == "exact"
    assert VC.match_trigger("记个想法，明天试一下新方案", triggers, aliases, fuzzy=False)["match_type"] == "exact"
    assert VC.match_trigger("嗯有个灵感关于视频开头", triggers, aliases, fuzzy=False)["match_type"] == "exact"
    assert VC.match_trigger("记下想法，回头整理成文档", triggers, aliases, fuzzy=False)["match_type"] == "alias"

    # Homophone ASR errors still match with fuzzy=False
    m_h1 = VC.match_trigger("有个想发回头写下来", triggers, aliases, fuzzy=False)
    assert m_h1 and m_h1["match_type"] == "homophone" and m_h1["trigger"] == "有个想法"
    m_h2 = VC.match_trigger("记个想发把界面简化", triggers, aliases, fuzzy=False)
    assert m_h2 and m_h2["match_type"] == "homophone" and m_h2["trigger"] == "记个想法"
    m_h3 = VC.match_trigger("油个铃感可以拍成短视频", triggers, aliases, fuzzy=False)
    assert m_h3 and m_h3["match_type"] == "homophone" and m_h3["trigger"] == "有个灵感"

    # Noisy 1-char-diff casual phrases must NOT match when fuzzy=False
    for neg in ("我有个办法能省事", "这个看法挺客观", "今天完全没有灵感", "他有个说法不太对"):
        assert VC.match_trigger(neg, triggers, aliases, fuzzy=False) is None, f"unexpected match for: {neg}"
