"""The tier follows what this computer has: simple by default, full once the full tier is set up here, and the
simple tier's background collector stands aside on a full-tier computer so the phone has one puller."""

from __future__ import annotations

from pathlib import Path

import pytest

from daily_pilot import full_tier, tiers


@pytest.fixture()
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    monkeypatch.setenv("PR_CONFIG", str(tmp_path / "full" / "config.json"))
    monkeypatch.setattr(tiers, "_ai_cli", lambda: "claude")
    monkeypatch.setattr(tiers.platform, "system", lambda: "Darwin")      # CI runs on Linux, where the full tier has no scheduler
    return tmp_path


def _full_set_up(machine: Path) -> None:
    (machine / "full").mkdir(exist_ok=True)
    (machine / "full" / "config.json").write_text("{}", encoding="utf-8")


def test_a_fresh_computer_is_simple_and_says_what_full_would_need(machine: Path) -> None:
    a = tiers.assess()
    assert a["current"] == "simple" and a["setting"] == "auto" and a["full_ready"] is False
    whats = [m["what"] for m in a["missing_for_full"]]
    assert "接好的安卓手机" in whats and "语音转写" in whats
    assert "简单档" in a["advice"]


def test_full_once_set_up_and_the_collector_stands_aside(machine: Path) -> None:
    from daily_pilot.record.collector import run_collect_tick

    _full_set_up(machine)
    a = tiers.assess()
    assert a["current"] == "full" and "daily-pilot full doctor" in a["advice"]
    out = run_collect_tick()
    assert out["ok"] and "完整档" in out["skipped"] and "sources" not in out


def test_simple_can_be_chosen_even_where_full_is_set_up(machine: Path) -> None:
    _full_set_up(machine)
    assert tiers.set_tier("simple")["current"] == "simple"
    assert tiers.full_active() is False
    assert tiers.set_tier("auto")["current"] == "full"


def test_full_cannot_be_chosen_without_the_engine(machine: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full_tier, "ENTRY", Path("/nonexistent/full.py"))
    res = tiers.set_tier("full")
    assert res["ok"] is False and "git 克隆" in res["error"]
    _full_set_up(machine)
    assert tiers.full_active() is False          # a leftover full-tier config does not switch on what is not there


def test_doctor_names_the_tier(machine: Path) -> None:
    from daily_pilot.doctor import run_doctor

    items = {c["name"]: c for c in run_doctor()["checks"]}
    assert items["tier"]["summary"].startswith("简单档")


def test_switching_tiers_does_not_leave_two_pullers_or_none(machine: Path) -> None:
    res = tiers.set_tier("full")                       # not set up: the collector would stop and nothing would collect
    assert res["ok"] is False and "full setup" in res["error"]
    _full_set_up(machine)
    state = machine / "home" / ".local" / "state" / "daily-pilot-full"
    state.mkdir(parents=True)
    (state / "full-schedule.json").write_text('{"installed_at": "2026-12-07 10:00:00", "jobs": []}', encoding="utf-8")
    res = tiers.set_tier("simple")                     # the full tier's jobs still run: both would pull the phone
    assert res["ok"] is False and "schedule remove" in res["error"]
    (state / "full-schedule.json").unlink()
    assert tiers.set_tier("simple")["current"] == "simple"
