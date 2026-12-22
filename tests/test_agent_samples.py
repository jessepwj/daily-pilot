"""Every app somebody made Daily Pilot recognise stays recognised.

tests/agents/<app>-<system>.json.gz is one window with every private word replaced, plus what is to be found in it.
`daily-pilot pc hub submit <app>` makes them (docs/ANY_AGENT.md)."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from daily_pilot.hub import agent_tool, apps, uimap

SAMPLES = sorted((Path(__file__).parent / "agents").glob("*.json.gz"))


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.name.split(".")[0])
def test_recognised_as_before(path):
    sample = agent_tool.read_sample(path)
    profile = apps.merge_profiles({}, apps._read(apps.SHIPPED / f"{sample['slug']}.json"))
    assert agent_tool.judge_sample(sample, profile) == []
    assert sample["expect"]["composer"]


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.name.split(".")[0])
def test_carries_nothing_private_and_little_weight(path):
    sample = agent_tool.read_sample(path)
    text = "\n".join(str(c) for r in sample["tree"]["rows"] for c in r[4:13] if c) + str(sample["tree"].get("window"))
    assert not re.search(r"/Users/|/home/|\\Users\\|sk-\w{8}", text)
    assert path.stat().st_size < 120_000


def test_a_big_window_is_understood_quickly():
    sample = max((agent_tool.read_sample(p) for p in SAMPLES), key=lambda s: len(s["tree"]["rows"]))
    took = []
    for _ in range(3):
        t = time.perf_counter()
        uimap.analyse(sample["tree"], app=sample["app"])
        took.append(time.perf_counter() - t)
    assert min(took) < 0.4  # about 0.03 s on an ordinary computer; it is done once a second while somebody watches
