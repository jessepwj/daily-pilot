"""Missing or unreadable settings must not start a new capture using defaults."""
import json

import pytest

from daily_pilot import config, tiers
from daily_pilot.record import collector


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tiers, "full_active", lambda cfg: False)

    def refused(*args, **kwargs):
        pytest.fail("collector continued without readable settings")

    for name in ("record_presence_tick", "pull_companion_data", "pull_wechat",
                 "transcribe_audio", "pack_day_bundle", "update_state"):
        monkeypatch.setattr(collector, name, refused)


@pytest.mark.parametrize("bad", [
    None, "{", "[]", "false", '{"record":null}', '{"record":{"collect_phone":"false"}}',
    '{"record":{"collect_wechat":1}}', '{"record":{"collect_pc_presence":[]}}',
    '{"phone":{"enabled":"0"}}', '{"wechat":{"enabled":{}}}',
])
def test_unreadable_or_ambiguous_sources_do_not_start_a_collection(bad):
    if bad is not None:
        config.config_path().write_text(bad, encoding="utf-8")
    for action in (collector.run_collect_tick, collector.backfill_recent_days):
        result = action()
        assert result.get("ok") is False and result["code"] == "ERR_COLLECT_CONFIG"
        assert "sources" not in result and "skipped" not in result
    assert not config.state_path().exists()


def test_backfill_stops_when_settings_go_away_before_the_first_tick(monkeypatch):
    config.save_config({"wechat": {"enabled": True}}, backup=False)
    real = collector.load_config
    calls = []

    def during_update(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            config.config_path().write_bytes(b"{")
        return real(*args, **kwargs)

    monkeypatch.setattr(collector, "load_config", during_update)
    assert collector.backfill_recent_days()["code"] == "ERR_COLLECT_CONFIG"
    assert len(calls) == 2


def test_old_partial_config_keeps_its_declared_preferences():
    config.config_path().write_text(json.dumps({"record": {"collect_phone": False}}), encoding="utf-8-sig")
    cfg = collector._collection_config()
    assert cfg["record"]["collect_phone"] is False
    assert cfg["record"]["collect_pc_presence"] is True
