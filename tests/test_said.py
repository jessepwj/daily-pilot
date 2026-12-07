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
    assert said.take(tmp_path) == {"new": 2}
    assert said.take(tmp_path) == {"new": 0}                          # the same file again: nothing new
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
