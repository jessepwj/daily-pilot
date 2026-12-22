"""Hub cache and page boundaries, without real desktop adapters."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, local
from unittest.mock import Mock, call

import pytest

from daily_pilot.hub import server
from daily_pilot.hub.models import slice_messages


@pytest.fixture(autouse=True)
def local_host(monkeypatch):
    monkeypatch.setattr(server, "_host_display_name", lambda: "test-host")


def rows(limit):
    return [{"id": str(i), "tool": "codex", "updated_ms": 1000 - i} for i in range(limit)]


def test_concurrent_cold_reads_share_one_adapter_call(monkeypatch):
    adapter = Mock()
    adapter.list_sessions.side_effect = rows
    hub = server.HubService({"codex": adapter})
    readers = 12
    cold = Barrier(readers, timeout=5)
    worker = local()
    lookup = hub._cached_rows

    def simultaneous_misses(tool, limit):
        result = lookup(tool, limit)
        # Let all readers observe a miss before anyone can populate the cache.
        if not getattr(worker, "started", False):
            worker.started = True
            cold.wait()
        return result

    monkeypatch.setattr(hub, "_cached_rows", simultaneous_misses)
    with ThreadPoolExecutor(max_workers=readers) as pool:
        requests = [pool.submit(hub.list_sessions, tool="codex", limit=35) for _ in range(readers)]
        for request in requests:
            assert request.result(timeout=10)["sessions"] == rows(35)
    adapter.list_sessions.assert_called_once_with(35)


def test_cached_limits_expand_and_never_exceed_the_public_cap():
    adapter = Mock()
    adapter.list_sessions.side_effect = rows
    hub = server.HubService({"codex": adapter})
    assert hub.list_sessions()["sessions"] == rows(35)
    for requested, expected in [(35, 35), (80, 80), (700, 100), (35, 35)]:
        assert hub.list_sessions(tool="codex", limit=requested)["sessions"] == rows(expected)
    assert adapter.list_sessions.call_args_list == [call(35), call(80), call(100)]


@pytest.mark.parametrize("scope", ["codex", None])
def test_invalidating_during_fresh_read_rejects_stale_cache_write(scope):
    started, release = Event(), Event()
    old, stale, new = ([{"tool": "codex", "id": key}] for key in ("old", "stale", "new"))
    adapter = Mock()
    hub = server.HubService({"codex": adapter})
    adapter.list_sessions.return_value = old
    assert hub.list_sessions("codex")["sessions"] == old

    def refresh(limit):
        started.set()
        assert release.wait(timeout=5)
        return stale

    adapter.list_sessions.side_effect = refresh
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(hub.list_sessions, "codex", fresh=True)
        try:
            assert started.wait(timeout=5)
            hub.invalidate_sessions(scope)
        finally:
            release.set()
        assert pending.result(timeout=5)["sessions"] == stale

    adapter.list_sessions.side_effect = None
    adapter.list_sessions.return_value = new
    assert hub.list_sessions("codex")["sessions"] == new
    assert hub.list_sessions("codex")["sessions"] == new
    assert adapter.list_sessions.call_count == 3


def test_parallel_tools_retry_only_the_failed_read():
    both_reading = Barrier(2, timeout=5)
    codex, claude = Mock(), Mock()

    def success(limit):
        both_reading.wait()
        return rows(limit)

    def failure(limit):
        both_reading.wait()
        raise OSError("temporary failure")

    codex.list_sessions.side_effect = success
    claude.list_sessions.side_effect = failure
    hub = server.HubService({"codex": codex, "claude": claude})
    first = hub.list_sessions()
    assert first["sessions"] == rows(35)
    assert first["tools_status"]["claude"]["error"] == "temporary failure"

    claude.list_sessions.side_effect = None
    claude.list_sessions.return_value = [{"id": "recovered", "tool": "claude"}]
    second = hub.list_sessions()
    assert second["tools_status"]["claude"]["ok"]
    assert second["sessions"] == rows(35) + claude.list_sessions.return_value
    assert claude.list_sessions.call_count == 2
    codex.list_sessions.assert_called_once_with(35)


@pytest.mark.parametrize("seqs", [[], [3], [3, 6, 11, 20, 24]])
@pytest.mark.parametrize("mode", ["before_seq", "from_seq", "after_seq"])
def test_page_boundaries_match_linear_filtering(seqs, mode):
    messages = [{"seq": seq} for seq in seqs]
    for cursor in (1, 3, 4, 6, 11, 22, 24, 25):
        if mode == "before_seq":
            expected = [n for n in seqs if n < cursor][-2:]
        elif mode == "from_seq":
            expected = [n for n in seqs if n >= cursor]
        else:
            expected = [n for n in seqs if n > cursor]
        page, meta = slice_messages(messages, limit=2, **{mode: cursor})
        assert [row["seq"] for row in page] == expected
        assert meta[mode] == cursor
        assert meta["total_messages"] == len(seqs)
        assert meta["incremental"] == (mode != "before_seq")
        assert meta["has_more"] == bool(expected and expected[0] > seqs[0])
        assert meta["first_seq"] == (expected[0] if expected else 0)
        if expected:
            assert meta["last_seq"] == expected[-1]
