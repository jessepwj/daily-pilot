"""Stereo call/VoIP recording speaker-side attribution (`对方` / `本方` / `双方`).

Android system app-call recordings (e.g. Xiaomi/HyperOS WeChat voice recordings) are stereo:
- Left channel: remote caller (`对方`)
- Right channel: local microphone (`本方`)

By comparing per-segment L/R RMS energy with a remote-channel liveness guard (to avoid false
attribution when calls switch to speakerphone), we attribute who spoke with zero ML models.
"""

from __future__ import annotations

import array
import bisect
import math
import subprocess
from pathlib import Path
from typing import Any

from daily_pilot.audio.ffmpeg_util import find_ffmpeg, find_ffprobe

SR = 8000
QUIET = 150.0
RATIO = 3.0
LIVE = 300.0
LIVE_WIN = 60
FRAME = SR // 2


def is_stereo(audio_path: str | Path) -> bool:
    ffprobe = find_ffprobe()
    if not ffprobe:
        return False
    try:
        proc = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=channels",
                "-of", "csv=p=0",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
        )
        return proc.stdout.strip().startswith("2")
    except Exception:
        return False


def _decode_stereo_pcm(audio_path: Path) -> tuple[Any, Any] | None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    proc = subprocess.run(
        [
            ffmpeg, "-v", "quiet",
            "-i", str(audio_path),
            "-f", "s16le", "-acodec", "pcm_s16le",
            "-ar", str(SR), "-ac", "2", "-",
        ],
        capture_output=True,
        timeout=120,
    )
    raw = proc.stdout[: len(proc.stdout) // 4 * 4]
    if not raw:
        return None
    try:
        import numpy as np  # type: ignore

        arr = np.frombuffer(raw, dtype="<i2").astype("float64")
        return arr[0::2], arr[1::2]
    except ImportError:
        arr = array.array("h")
        arr.frombytes(raw)
        return arr[0::2], arr[1::2]


def _rms(seq: Any, start_idx: int, end_idx: int) -> float:
    seg = seq[max(0, start_idx) : max(0, end_idx)]
    n = len(seg)
    if not n:
        return 0.0
    if hasattr(seg, "dot"):
        return float(math.sqrt(seg.dot(seg) / n))
    return math.sqrt(sum(v * v for v in seg) / n)


def classify_side(left_rms: float, right_rms: float) -> str:
    if max(left_rms, right_rms) < QUIET:
        return ""
    if left_rms >= RATIO * right_rms:
        return "对方"
    if right_rms >= RATIO * left_rms:
        return "本方"
    return "双方"


def annotate_stereo_segments(
    audio_path: str | Path,
    segments: list[dict[str, Any]],
) -> dict[str, int]:
    """Annotate segment dicts in-place with `side` (`对方`/`本方`/`双方`) if audio is stereo."""
    p = Path(audio_path)
    counts = {"对方": 0, "本方": 0, "双方": 0, "未判": 0}
    if not p.is_file() or not segments or not is_stereo(p):
        return counts

    pcm = _decode_stereo_pcm(p)
    if pcm is None:
        return counts
    left, right = pcm
    total_frames = len(left) // FRAME
    remote_talk = [
        k for k in range(total_frames)
        if _rms(left, k * FRAME, (k + 1) * FRAME) >= LIVE
    ]

    for seg in segments:
        st = float(seg.get("start", 0.0) or 0.0)
        en = float(seg.get("end", 0.0) or 0.0)
        if en <= st:
            counts["未判"] += 1
            continue
        i = int(st * SR)
        j = max(i + 1, int(en * SR))
        side = classify_side(_rms(left, i, j), _rms(right, i, j))
        if side == "本方":
            # Guard against speakerphone bleeding: require remote activity within +-LIVE_WIN seconds
            mid_frame = int(((st + en) / 2.0) * SR) // FRAME
            win_frames = LIVE_WIN * 2
            idx_before = bisect.bisect_right(remote_talk, mid_frame) - 1
            idx_after = bisect.bisect_left(remote_talk, mid_frame)
            has_before = idx_before >= 0 and (mid_frame - remote_talk[idx_before]) <= win_frames
            has_after = idx_after < len(remote_talk) and (remote_talk[idx_after] - mid_frame) <= win_frames
            if not (has_before or has_after):
                side = ""
        if side:
            seg["side"] = side
            counts[side] += 1
        else:
            counts["未判"] += 1
    return counts
