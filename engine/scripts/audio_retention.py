"""Full-tier original recordings: require saved words or verified digital silence."""
import datetime as dt
import json
from pathlib import Path
import sys

import prconfig
import rec_clock

# This script also runs from the phone-lab symlink, outside the checkout.
_ROOT = Path(__file__).resolve().parents[2]
if (_ROOT / "daily_pilot").is_dir() and str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from daily_pilot.audio.silence import is_digital_silence, recording_identity  # noqa: E402


def _saved_words(path):
    """Index the recorded source and filename once for each relevant day."""
    sources = set()
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    return set()
                if any(isinstance(row.get(k), str) and row[k].strip() for k in ("text", "raw_text")):
                    sources.add((row.get("src"), row.get("file")))
    except (OSError, ValueError, TypeError, RecursionError):
        return set()
    return sources


def _has_words(base, source, name, state, cache):
    if state.get("blocked") or state.get("no_voice"):
        return False
    try:
        start = dt.date.fromtimestamp(state["start"])
        end = dt.date.fromtimestamp(rec_clock.clock_from_state(state).wall(state["done_sec"]))
        for offset in range((end - start).days + 1):
            day = start + dt.timedelta(days=offset)
            if day not in cache:
                cache[day] = _saved_words(Path(base) / "transcripts" / (day.isoformat() + ".jsonl"))
            if (source, name) in cache[day]:
                return True
    except (KeyError, IndexError, OSError, ValueError, TypeError, OverflowError):
        pass
    return False


def release_original(base, key, state, cache, *, dry, cutoff=None):
    """Return the size released (or releasable), zero if evidence is insufficient."""
    if not isinstance(state, dict) or state.get("finished") is not True or state.get("error"):
        return 0
    parts = key.split("/")
    if len(parts) != 2 or any(not part or part in (".", "..") or Path(part).name != part for part in parts):
        return 0
    source, name = parts
    path = Path(base) / "audio" / source / name
    before = recording_identity(path)
    if not before or path.parent.is_symlink() or path.parent.parent.is_symlink():
        return 0
    if path.suffix.lower() not in {".mp3", ".m4a", ".wav", ".aac", ".amr", ".opus", ".ogg"}:
        return 0
    if cutoff is not None and before.modified_ns >= cutoff * 1_000_000_000:
        return 0
    if not _has_words(base, source, name, state, cache) and not is_digital_silence(
        path, ffmpeg=prconfig.tool("ffmpeg"), ffprobe=prconfig.tool("ffprobe")
    ):
        return 0
    if recording_identity(path) != before:
        return 0
    if not dry:
        try:
            path.unlink()
        except OSError:
            return 0
        state["raw_deleted"] = True
    return before.size
