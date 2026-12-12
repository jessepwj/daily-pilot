"""Preserve unrelated text and concurrent edits in private notes. Use only isolated synthetic files."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os

import pytest

from daily_pilot import config
from daily_pilot.record import followup


DAY = "2026-12-13"


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    config.save_config({"paths": {"data_dir": str(tmp_path / "data")}}, backup=False)


def note(root, text):
    f = root / "wiki/todos.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text)
    return f


def test_live_writer_keeps_ownership_across_marker_expiry(tmp_path, monkeypatch):
    marker = config.home_dir() / "todos.lock"
    with followup._editing(tmp_path) as sh:
        sh.add(DAY, "核对发票")
        os.utime(marker, (1, 1))
        original = marker.stat()
        with monkeypatch.context() as m:
            m.setattr(followup.time, "monotonic", iter([1.0, 17.0]).__next__)
            with pytest.raises(TimeoutError):
                followup.add_todos(tmp_path, ["确认到货"], DAY)
        assert os.path.samestat(original, marker.stat())
    assert not marker.exists()
    followup.add_todos(tmp_path, ["确认到货"], DAY)
    assert {i["text"] for i in followup.read_todos(tmp_path)} == {"核对发票", "确认到货"}


def test_abandoned_legacy_lock_and_unrelated_replacement(tmp_path, monkeypatch):
    marker = config.home_dir() / "todos.lock"
    marker.write_bytes(b"")
    with monkeypatch.context() as m:
        m.setattr(followup.time, "monotonic", iter([1.0, 17.0]).__next__)
        with pytest.raises(TimeoutError):
            followup.add_pref(tmp_path, "等回复")
    os.utime(marker, (1, 1))
    assert followup.add_pref(tmp_path, "记签收时间")["ok"]
    assert not marker.exists()
    if os.name != "nt":
        with followup._locked():
            marker.rename(tmp_path / "detached")
            marker.write_bytes(b"other writer")
        assert marker.read_bytes() == b"other writer"


@pytest.mark.parametrize("before", [None, b"abc", b"header\r\n"])
def test_no_overwrite_if_external_bytes_changed(tmp_path, before):
    f = tmp_path / "wiki/todos.md"
    f.parent.mkdir()
    if before is not None:
        f.write_bytes(before)
    with pytest.raises(FileExistsError):
        with followup._editing(tmp_path) as sh:
            sh.add(DAY, "去仓库")
            f.write_bytes(b"def")
    assert f.read_bytes() == b"def"
    assert not list(f.parent.glob(".dp-tmp-*"))


def test_keep_unreadable_source_and_leave_no_staged_bytes(tmp_path, monkeypatch):
    f = note(tmp_path, b"\xff")
    with pytest.raises(UnicodeDecodeError):
        followup.add_todos(tmp_path, ["月结"], DAY)
    assert f.read_bytes() == b"\xff"
    f.write_bytes(b"initial")
    other = f.with_name(".todos.md.dp-tmp")
    other.write_bytes(b"other")
    replace = os.replace

    def interrupt(src, dst):
        if dst == f:
            raise PermissionError("synthetic interruption")
        return replace(src, dst)

    monkeypatch.setattr(followup.os, "replace", interrupt)
    with pytest.raises(PermissionError):
        followup.add_todos(tmp_path, ["月结"], DAY)
    assert not list(f.parent.glob(".dp-tmp-*"))
    assert f.read_bytes() == b"initial" and other.read_bytes() == b"other"


def test_preserve_prose_and_mixed_endings_in_preferences(tmp_path):
    f = tmp_path / "wiki/preferences.md"
    f.parent.mkdir()
    body = "\ufeff# 备注\r\n\r\n> 自己写的\n- 甲\r\n\r\n手写段落\n- 乙\r\n".encode()
    f.write_bytes(body)
    assert followup.remove_pref(tmp_path, 1)["removed"] == "甲"
    assert followup.add_pref(tmp_path, "丙")["preferences"] == ["乙", "丙"]
    assert f.read_bytes() == body.replace("- 甲\r\n".encode(), b"") + "- 丙\r\n".encode()


def test_distinct_first_backups_and_no_duplicate_for_a_retry(tmp_path, monkeypatch):
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 13, 8, 0, 0, tzinfo=tz)

    monkeypatch.setattr(followup, "datetime", Fixed)
    sources = [note(tmp_path / t, t.encode()) for t in ("first", "second")]
    for f in sources:
        for entry in ["确认装车", "等待回签"]:
            followup.add_todos(f.parents[1], [entry], DAY)
    folder = tmp_path / "data/backup"
    assert sorted(f.read_bytes() for f in folder.glob("todos-*.md")) == [b"first", b"second"]
    assert len(config.load_state()["todos_backups"]) == 2


def test_overlapping_preference_edits_do_not_lose_an_item(tmp_path):
    items = [f"合成偏好 {n}" for n in range(12)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(x["ok"] for x in pool.map(lambda s: followup.add_pref(tmp_path, s), items))
    assert sorted(followup.read_prefs(tmp_path)) == sorted(items)


def test_remove_first_preference_after_bom_keeps_encoding(tmp_path):
    f = tmp_path / "wiki/preferences.md"
    f.parent.mkdir()
    f.write_bytes("\ufeff- 甲\r\n- 乙\n".encode())
    assert followup.read_prefs(tmp_path) == ["甲", "乙"]
    assert followup.remove_pref(tmp_path, 1)["removed"] == "甲"
    assert f.read_bytes() == "\ufeff- 乙\n".encode()
