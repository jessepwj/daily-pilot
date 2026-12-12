"""Read-only links from drawn stories to the simple tier's existing to-do ledger.

Normal albums only see opaque references, never the live ledger or its change
log. A separate, explicitly requested desktop snapshot can show transitions.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
import re

from daily_pilot.record import followup
from daily_pilot.story.model import clean_text
from daily_pilot.story.recall import day_ok, fingerprint, seq, text

Row = dict[str, Any]
TASK_FIELDS = (("todos", "todo"), ("carry_todos", "carry"), ("done_todos", "done"))


def _permitted(root: Path, name: str) -> bool:
    folder = root / "wiki"
    path = folder / name
    return not folder.is_symlink() and not path.is_symlink() and path.is_file()


def _sentences(story: Row):
    day = story.get("date")
    if not day_ok(day):
        return
    for field, kind in TASK_FIELDS:
        for row in seq(story.get(field)):
            value = text(row.get("text")) if isinstance(row, dict) else text(row)
            since = text(row.get("since")) if kind == "carry" and isinstance(row, dict) else ""
            if not value or (kind == "carry" and not (day_ok(since) and since < day)):
                continue
            yield fingerprint(day, kind, value, since), kind, since or day, value


def retain_bindings(story: Row, previous: Row, links: dict[str, str]) -> dict[str, str]:
    """An unchanged entry keeps its old identity even if a different task reuses its wording."""
    out = dict(links)
    for token, _, _, _ in _sentences(story):
        value = text(previous.get(token))
        if re.fullmatch("[a-f0-9]{24}", value):
            out[token] = value
    return out


class TaskIndex:
    """Resolve an exact (event day, displayed sentence) only when unique."""

    def __init__(self, root: Path):
        self.root = root
        rows = followup.read_todos(root) if _permitted(root, "todos.md") else []
        ids = Counter(row.get("id") for row in rows)
        self.rows: dict[str, Row] = {}
        self.starts: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.ends: dict[tuple[str, str], list[str]] = defaultdict(list)
        for row in rows:
            day, tid = row.get("day"), text(row.get("id"))
            value = clean_text(row.get("text"))
            if not day_ok(day) or not value:
                continue
            # Legacy IDs are computed from the wording and would break on rename.
            # An unusable row still counts towards the ambiguity of its sentence.
            key = ""
            if row.get("has_id") and tid and ids[tid] == 1:
                key = fingerprint("story-task", day, tid)
                self.rows[key] = row
            self.starts[day, value].append(key)
            end = row.get("closed_on")
            if row.get("state") == "done" and day_ok(end) and end >= day:
                self.ends[end, value].append(key)

    def bindings(self, story: Row) -> dict[str, str]:
        """Only bind a sentence already drawn. Never follow a reference from user input."""
        links = {}
        for token, kind, origin, value in _sentences(story):
            source = self.ends if kind == "done" else self.starts
            hits = source.get((origin, value), [])
            if len(hits) == 1 and hits[0]:
                links[token] = hits[0]
        return links

    def snapshot(self, days: list[Row]) -> Row:
        """Just typed transitions for references in this view. Exclude notes, quotes and ledger text."""
        log = followup.read_log(self.root) if _permitted(self.root, "todos-log.md") else {}
        keys = {r["group"] for d in days for r in d["items"] if r.get("group")}
        tasks = {}
        for key in sorted(keys):
            item = self.rows.get(key)
            if not item or item.get("state") not in followup.STATE_CN:
                continue
            events = []
            gap = False
            for step in log.get(item["id"], []):
                at = text(step.get("at"))
                if not re.fullmatch(r"\d{4}-\d\d-\d\d (?:[01]\d|2[0-3]):[0-5]\d", at) or not day_ok(at[:10]) or at[:10] < item["day"]:
                    gap = True
                    continue
                old, new = step.get("from"), step.get("to")
                if old not in followup.STATE_CN or new not in followup.STATE_CN or old == new:
                    gap = True
                    continue
                if events and (at < events[-1]["at"] or old != events[-1]["to"]):
                    gap = True
                by = step.get("by")
                events.append({"at": at, "from": old, "to": new, "by": by if by in ("user", "auto", "ai") else ""})
            if events and events[-1]["to"] != item["state"]:
                gap = True
            tasks[key] = {"start": item["day"], "state": item["state"], "changes": events, "gap": gap}
        return {"asOf": datetime.now().astimezone().isoformat(timespec="minutes"), "tasks": tasks}
