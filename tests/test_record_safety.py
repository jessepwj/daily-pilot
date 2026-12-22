"""Use only synthetic recordings, temporary stores and a private test config."""
from datetime import date, datetime
import json
import os
from pathlib import Path

import pytest

from daily_pilot import config
from daily_pilot.audio.ffmpeg_util import detect_speech_segments
from daily_pilot.record import retention, vault


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    data, root = tmp_path / "data", tmp_path / "vault"
    config.save_config({"paths": {"data_dir": str(data), "output_dir": str(root)}})
    daily = root / "wiki" / "daily"
    daily.mkdir(parents=True)
    (daily / "2025-01-01.md").write_text("# Test", encoding="utf-8")
    transcripts = data / "phone" / "transcripts"
    transcripts.mkdir(parents=True)
    return data, root, transcripts


def preview(data, root):
    return retention.run_pc_retention(True, data, root, date(2025, 3, 1))


@pytest.mark.parametrize("content", [
    "{", "null", "[]", '{"ok":false,"text":"partial"}', '{"ok":true,"provider":"none","text":""}',
    '{"ok":true,"text":" "}', '{"ok":true,"text":"old","file_mtime":"2020-01-01"}',
    '{"ok":true,"text":"test","file":"another.m4a"}', '{"ok":true,"text":"test","source_kind":"call"}',
])
def test_incomplete_or_unrelated_transcripts_cannot_release_audio(store, content):
    data, root, transcripts = store
    audio = data / "phone" / "rec" / "rec_20250101_090000.m4a"
    audio.parent.mkdir()
    audio.write_bytes(b"audio")
    (transcripts / (audio.stem + ".json")).write_text(content, encoding="utf-8")
    report = preview(data, root)
    assert report["ok"] and report["deleted_files"] == 0
    assert report["kept_back"]["untranscribed_audio"] == [audio.name]


def test_only_exact_call_transcript_counts(store):
    data, root, transcripts = store
    audio = data / "phone" / "call_rec" / "app" / "meeting_20250101.m4a"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"audio")
    day = datetime.fromtimestamp(audio.stat().st_mtime).strftime("%Y%m%d")
    payload = json.dumps({"ok": True, "text": "example", "file": str(audio.resolve())})
    (transcripts / f"call_{day}_{audio.stem}.json").write_text(payload, encoding="utf-8")
    assert preview(data, root)["deleted_files"] == 0
    (transcripts / f"app_call_{day}_{audio.stem}.json").write_text(payload, encoding="utf-8")
    assert preview(data, root)["deleted_files"] == 1
    assert audio.exists()


def test_permanent_folders_excluded_from_stale_temp_scan(store):
    data, root, transcripts = store
    for parent in (transcripts, data / "timeline", data / "wiki", data / "voiceprint", data / "xwechat_files", data / "cache"):
        parent.mkdir(exist_ok=True)
        path = parent / "old.tmp"
        path.write_bytes(b"temporary")
        os.utime(path, (1, 1))
    result = preview(data, root)
    assert result["by_category"]["stale_temp"]["sample"] == ["cache/old.tmp"]


@pytest.mark.parametrize("value", ['{', '{"retention":{"require_transcribed_audio":null}}'])
def test_invalid_policy_stops_retention(store, monkeypatch, value):
    config.config_path().write_text(value, encoding="utf-8")
    monkeypatch.setattr(retention, "confirm_pulled_phone_files", lambda **kw: pytest.fail("unexpected receipt"))
    result = retention.run_full_retention()
    assert not result["ok"] and result["pc"]["deleted_files"] == 0 and result["phone"]["skipped"]


@pytest.mark.parametrize("target, save", [
    (config.config_path, config.save_config), (config.devices_path, config.save_devices),
    (config.secrets_path, config.save_secrets),
])
def test_interruption_preserves_previous_file(store, monkeypatch, target, save):
    path = target()
    path.write_bytes(b"previous")
    def interrupt(src, dst):
        assert Path(dst) == path.resolve()
        assert Path(src).parent == path.parent.resolve()
        if os.name != "nt":
            assert not (Path(src).stat().st_mode & 0o077)
        raise OSError("interrupted")
    monkeypatch.setattr(os, "replace", interrupt)
    monkeypatch.setattr(config, "load_secrets", lambda: {})
    with pytest.raises(OSError, match="interrupted"):
        save({"demo": "new"})
    assert path.read_bytes() == b"previous"
    assert not list(path.parent.glob(f".{path.stem}-*"))


def test_search_stream_preserves_unicode_lines_and_limit(store, monkeypatch):
    _, root, _ = store
    page = root / "wiki" / "a.md"
    page.write_bytes("skip\r\n\n开头\u2028NeEdle\rneedle 2\n".encode())
    original = Path.read_text
    def no_full_read(self, *args, **kwargs):
        assert self != page
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", no_full_read)
    hits = vault.query_vault("needle", str(root), limit=1)["hits"]
    assert [(h["line"], h["snippet"]) for h in hits] == [(4, "NeEdle")]


def test_invalid_chunk_length_cannot_start_processing(tmp_path):
    with pytest.raises(ValueError, match="max_chunk_sec"):
        detect_speech_segments(tmp_path / "clip.m4a", max_chunk_sec=0)
