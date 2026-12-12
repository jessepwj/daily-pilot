"""Re-read automatic transfer settings on each route. No real phone is required."""
from pathlib import Path

import pytest

from daily_pilot import config, tiers
from daily_pilot.record import followup
from daily_pilot.story import push


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    config.save_config({"story": {"phone_sync": True}}, backup=False)
    config.save_devices({"devices": {"local": {"model": "test"}}})
    config.update_state(story_push_pending=True, todos_push_pending=True, unrelated=12)


@pytest.fixture
def sends(monkeypatch):
    calls = []

    def fake_album(root, **opts):
        calls.append(("album", opts))
        return {"ok": True}

    def fake_file(*args, **kwargs):
        calls.append(("todos", {}))
        return None  # Stop before any transport.

    monkeypatch.setattr(push, "push_story", fake_album)
    monkeypatch.setattr(push, "_todos_file", fake_file)
    return calls


def exercise(root):
    return [push.push_after_publish(root), push.push_if_pending(root), push.push_todos(root)]


@pytest.mark.parametrize("value", [False, "false", "0", "true", None, 1, [], {"on": 1}])
def test_non_boolean_or_disabled_never_prepares_a_push(tmp_path, sends, value):
    config.save_config({"story": {"phone_sync": value}}, backup=False)
    before = config.load_state()
    results = exercise(tmp_path)
    assert sends == []
    assert all(r.get("skipped") for r in results)
    assert config.load_state() == before


@pytest.mark.parametrize("broken", [None, "{", "[]", '"oops"', '{"story":null}', '{"story":0}'])
def test_unreadable_settings_do_not_reenable_a_pending_transfer(tmp_path, sends, broken):
    if broken is None:
        config.config_path().unlink()
    else:
        config.config_path().write_text(broken, encoding="utf-8")
    before = config.load_state()
    results = exercise(tmp_path)
    assert sends == []
    assert all(r.get("skipped") for r in results)
    assert before == config.load_state()
    assert isinstance(config.load_config(), dict)  # Legacy readers remain tolerant.


@pytest.mark.parametrize("devices", [{}, None, ["old"], "old"])
def test_disconnect_then_opt_in(tmp_path, sends, devices):
    config.save_devices({"devices": devices})
    assert all(r.get("skipped") for r in exercise(tmp_path))
    assert sends == []
    assert config.load_state()[push.PENDING_KEY]
    config.save_devices({"devices": {"local": {"model": "test"}}})
    assert push.push_if_pending(tmp_path)["ok"]
    assert sends == [("album", {"notify": True, "allow_adb": True})]


def test_old_partial_config_and_publication_flags(tmp_path, sends):
    config.config_path().write_text('{"schema_version":2}', encoding="utf-8-sig")
    assert push.push_after_publish(tmp_path, notify=False)["ok"]
    config.update_state(story_push_pending=False)
    assert push.push_if_pending(tmp_path)["skipped"]
    push.push_todos(tmp_path)
    assert sends == [("album", {"notify": False, "allow_adb": False}), ("todos", {})]


@pytest.mark.parametrize("demo,full,expected", [(False, False, True), (True, False, False), (True, True, False), (False, True, False)])
def test_retry_only_an_unreadable_personal_list(tmp_path: Path, monkeypatch, demo, full, expected):
    from daily_pilot import full_tier

    def transient(*args):
        raise OSError("temporary read failure")

    config.update_state(todos_push_pending=False)
    monkeypatch.setattr(tiers, "full_active", lambda: full)
    monkeypatch.setattr(full_tier, "todos_doc", lambda: None)
    monkeypatch.setattr(followup, "todos_json", transient)
    assert push._todos_file(tmp_path, tmp_path, demo=demo) is None
    assert not (tmp_path / push.TODOS_FILE).exists()
    state = config.load_state()
    assert state[push.TODOS_PENDING_KEY] is expected
    assert state[push.PENDING_KEY] and state["unrelated"] == 12
