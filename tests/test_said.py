"""「说一句」 on the simple tier: what was said on the phone while looking at a comic is taken once, shown in the day
bundle for the AI organizing the day, and listed back to the phone so it can let go of it."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from daily_pilot.record import said


def _phone_file(data: Path, rows: list[dict]) -> None:
    p = data / "phone" / "say" / "notes.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + "{broken\n", encoding="utf-8")


def test_taken_once_shown_in_the_bundle_and_listed_back(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    rows = [{"id": "s-1", "at": now, "day": "2026-12-06", "page": "story/2026-12-06.html", "text": "第 3 格那句话不是我说的"},
            {"id": "s-2", "at": now + 1, "day": "", "page": "story/index.html", "text": "以后别画这么长"}]
    _phone_file(tmp_path, rows)
    assert said.take(tmp_path) == {"new": 2, "held": 0}
    assert said.take(tmp_path) == {"new": 0, "held": 2}               # the same file again: nothing new
    assert said.received_ids(tmp_path) == ["s-1", "s-2"]
    lines = said.bundle_lines(tmp_path)
    assert lines[0].startswith("## 用户在手机上说的")
    assert any("12 月 6 日那一篇：第 3 格那句话不是我说的" in x for x in lines)
    assert any("说连环画：以后别画这么长" in x for x in lines)


def test_old_ones_drop_out_of_the_bundle(tmp_path: Path) -> None:
    old = int((time.time() - 10 * 86400) * 1000)
    _phone_file(tmp_path, [{"id": "s-9", "at": old, "day": "", "page": "", "text": "很久以前说的"}])
    said.take(tmp_path)
    assert said.bundle_lines(tmp_path) == [] and said.received_ids(tmp_path) == ["s-9"]


def test_the_phone_list_carries_what_was_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot.record import followup

    monkeypatch.setattr(said, "received_ids", lambda data_dir: ["s-1"])
    assert followup._said_received() == ["s-1"]


def test_each_line_goes_into_one_days_bundle(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    _phone_file(tmp_path, [{"id": "s-1", "at": now, "day": "2026-12-06", "page": "", "text": "第 3 格不对"}])
    said.take(tmp_path)
    assert any("第 3 格不对" in x for x in said.bundle_lines(tmp_path, "2026-12-07"))
    assert any("第 3 格不对" in x for x in said.bundle_lines(tmp_path, "2026-12-07"))     # packing that day again: still there
    assert said.bundle_lines(tmp_path, "2026-12-08") == []                               # the next day: already handled


def test_the_phone_hears_again_while_it_still_keeps_taken_lines(tmp_path: Path) -> None:
    now = int(time.time() * 1000)
    _phone_file(tmp_path, [{"id": "s-1", "at": now, "day": "", "page": "", "text": "x"}])
    assert said.take(tmp_path) == {"new": 1, "held": 0}
    assert said.take(tmp_path) == {"new": 0, "held": 1}                                  # not let go yet: send the list again


def test_prebuilt_app_matches_its_source_version() -> None:
    """The app in prebuilt/ is the one the manifest describes: a release that changes the app ships the new build."""
    import re

    from daily_pilot import REPO_ROOT

    m = re.search(r'android:versionName="([^"]+)"', (REPO_ROOT / "apps" / "android-companion" / "AndroidManifest.xml").read_text(encoding="utf-8"))
    assert m and (REPO_ROOT / "prebuilt" / "VERSION").read_text(encoding="utf-8").strip() == m.group(1)
