"""State updates under interruptions, concurrent writers and partial transfers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os

import pytest

from daily_pilot import config
from daily_pilot.story import push


@pytest.fixture(autouse=True)
def state_home(monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))


@pytest.mark.parametrize("old", ["[", "null", "[]", '"not a mapping"'])
def test_refuse_to_replace_unreadable_state(old):
    path = config.state_path()
    path.write_text(old, encoding="utf-8")
    assert config.load_state() == {}
    with pytest.raises(ValueError):
        config.update_state(new_field="no")
    assert path.read_text(encoding="utf-8") == old


def test_failure_before_replace_keeps_the_last_complete_file(monkeypatch):
    config.update_state(first="preserve me")
    dest = config.state_path()
    before = dest.read_bytes()
    replace = os.replace

    def interrupted(src, dst):
        if Path(dst) == dest:
            assert Path(src).parent == dest.parent
            assert json.loads(Path(src).read_text(encoding="utf-8"))["second"] == "new"
            raise OSError("interrupted")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            config.update_state(second="new")
    assert before == dest.read_bytes()
    assert not list(dest.parent.glob(".state-*"))
    assert config.update_state(second="retry") == {"first": "preserve me", "second": "retry"}


def test_concurrent_updates_keep_unrelated_fields():
    config.update_state(start=0)
    with ThreadPoolExecutor(max_workers=4) as writers:
        list(writers.map(lambda n: config.update_state(**{f"key-{n}": n}), range(32)))
    result = config.load_state()
    assert result == {"start": 0, **{f"key-{n}": n for n in range(32)}}


@pytest.mark.parametrize("include_todos,demo", [(False, False), (True, False), (True, True)])
def test_success_only_confirms_what_was_sent(tmp_path, monkeypatch, include_todos, demo):
    from daily_pilot.story import render

    config.update_state(todos_push_pending=True, story_push_pending=True)
    monkeypatch.setattr(render, "ensure_current", lambda _: False)
    monkeypatch.setattr(push, "load_config", lambda: {})
    monkeypatch.setattr(push, "_latest", lambda _: ("2026-12-12", "example"))
    monkeypatch.setattr(push, "_taste", lambda _: "simple")
    monkeypatch.setattr(push, "_extra", lambda _: {})
    monkeypatch.setattr(push, "plan_files", lambda *a: {"index.html": tmp_path / "index.html"})
    monkeypatch.setattr(push, "_todos_file", lambda *a, **kw: tmp_path / "items" if include_todos else None)
    calls = []

    def transfer(files, *args):
        calls.append(push.TODOS_FILE in files)
        return {"ok": True, "transport": "fixture"}

    monkeypatch.setattr(push, "_push_via_bridge", transfer)
    assert push.push_story(tmp_path, allow_adb=False, demo=demo)["ok"]
    assert calls == [include_todos]
    data = config.load_state()
    assert data["todos_push_pending"] is (demo or not include_todos)
    assert data["story_push_pending"] is demo


@pytest.mark.skipif(os.name == "nt", reason="A local, unprivileged symlink is not always available on Windows.")
def test_symlinked_state_keeps_its_destination(tmp_path):
    path = config.state_path()
    shared = tmp_path / "prior-state.json"
    shared.write_text('{"previous":true}', encoding="utf-8")
    path.symlink_to(shared)
    config.update_state(latest=12)
    assert path.is_symlink()
    assert json.loads(shared.read_text(encoding="utf-8")) == {"previous": True, "latest": 12}


def test_exception_during_edit_does_not_commit_and_lock_is_released():
    config.update_state(saved=True)
    with pytest.raises(RuntimeError, match="stop"):
        with config.edit_state() as current:
            current["saved"] = False
            raise RuntimeError("stop")
    assert config.update_state(second=True) == {"saved": True, "second": True}
