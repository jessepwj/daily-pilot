"""What the person said on the phone while looking at a comic (the 「说一句」 button).

The app keeps each line in `say/notes.jsonl` ({id, at ms, day, page, text}) until it sees the id listed in
`story/todos.json`'s `said_received`; the background tick pulls the file into `<data>/phone/say/notes.jsonl` and
`take` copies the new lines into `<data>/said/said.jsonl` (kept for good, one line each). The day bundle shows the
last few days of them, so the AI organizing the day fixes what was drawn wrong and keeps to what was asked.
The full tier routes the same lines to its own organizer instead (engine/scripts/phone_todos.py).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

KEEP_IDS = 500          # ids listed back to the phone (it deletes those lines)
SHOW_DAYS = 3           # how far back the day bundle shows them


def _log(data_dir: Path) -> Path:
    return Path(data_dir) / "said" / "said.jsonl"


def read_lines(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return out
    for ln in text.splitlines():
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        if isinstance(o, dict) and str(o.get("id") or "").strip() and str(o.get("text") or "").strip():
            out.append(o)
    return out


def take(data_dir: Path) -> dict[str, Any]:
    """New lines from the pulled phone file into the log here. Returns {"new": n, "held": m}: held = lines the phone
    still keeps although they were taken before (it has not had the list back yet: send it again)."""
    data_dir = Path(data_dir)
    pulled = read_lines(data_dir / "phone" / "say" / "notes.jsonl")
    if not pulled:
        return {"new": 0, "held": 0}
    log = _log(data_dir)
    known = {str(o["id"]) for o in read_lines(log)}
    fresh = [o for o in pulled if str(o["id"]) not in known]
    held = len(pulled) - len(fresh)
    if fresh:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            for o in fresh:
                f.write(json.dumps({k: o.get(k) for k in ("id", "at", "day", "page", "text")}, ensure_ascii=False) + "\n")
    return {"new": len(fresh), "held": held}


def received_ids(data_dir: Path) -> list[str]:
    return [str(o["id"]) for o in read_lines(_log(data_dir))][-KEEP_IDS:]


def _when(o: dict[str, Any]) -> datetime | None:
    try:
        at = float(o.get("at") or 0)
    except (TypeError, ValueError):
        return None
    if at <= 0:
        return None
    return datetime.fromtimestamp(at / 1000 if at > 1e11 else at)


def recent(data_dir: Path, days: int = SHOW_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
    since = (now or datetime.now()) - timedelta(days=days)
    return [o for o in read_lines(_log(data_dir)) if (_when(o) or since) >= since]


MAX_SHOWN = 20          # lines in one day's bundle
MAX_CHARS = 300         # characters of each


def _shown_path(data_dir: Path) -> Path:
    return Path(data_dir) / "said" / "shown.json"


def _first_shown(data_dir: Path, ids: list[str], day: str) -> dict[str, str]:
    """Each line goes into the bundle of one day only: the first day it was packed for (packing that day again shows
    it again). Otherwise every bundle for three days would carry it and the AI would redo the same fix each time."""
    p = _shown_path(data_dir)
    try:
        seen = json.loads(p.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    changed = False
    for i in ids:
        if i not in seen:
            seen[i] = day
            changed = True
    if changed:
        keep = dict(list(seen.items())[-2000:])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
        seen = keep
    return seen


def _about(day: str) -> str:
    try:
        return f"{int(day[5:7])} 月 {int(day[8:10])} 日那一篇" if len(day) == 10 and day[4] == "-" else "连环画"
    except ValueError:
        return "连环画"


def bundle_lines(data_dir: Path, day: str = "") -> list[str]:
    """The section of `day`'s bundle; nothing when there is nothing new for it."""
    rows = recent(data_dir)
    if not rows:
        return []
    if day:
        first = _first_shown(data_dir, [str(o["id"]) for o in rows], day)
        rows = [o for o in rows if first.get(str(o["id"])) == day]
    rows = rows[-MAX_SHOWN:]
    if not rows:
        return []
    out = [f"## 用户在手机上说的（看连环画时点「说一句」说的，还没照着改过；说哪一天画错了、漏了的，改那一天；"
           "说以后怎么画的，记进用户的要求，以后都照做）"]
    for o in rows:
        w = _when(o)
        text = " ".join(str(o.get("text") or "").split())
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "…"
        out.append(f"- {w.strftime('%m-%d %H:%M') if w else ''} 说{_about(str(o.get('day') or ''))}：{text}")
    out.append("")
    return out
