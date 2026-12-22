"""Cross-platform ffmpeg finder & lightweight silence-based audio chunking (zero PyTorch required)."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from daily_pilot.config import bin_dir


def find_ffmpeg() -> str | None:
    exe = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"
    local_bin = bin_dir() / exe
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("ffmpeg")


def find_ffprobe() -> str | None:
    exe = "ffprobe.exe" if platform.system() == "Windows" else "ffprobe"
    local_bin = bin_dir() / exe
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("ffprobe")


def probe_duration_sec(audio_path: Path) -> float:
    ffprobe = find_ffprobe()
    if not ffprobe:
        return 0.0
    p = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=15,
    )
    try:
        return float(p.stdout.strip())
    except ValueError:
        return 0.0


def detect_speech_segments(
    audio_path: Path,
    silence_db: int = -35,
    min_silence_sec: float = 1.2,
    max_chunk_sec: float = 240.0,
) -> list[tuple[float, float]]:
    """Use ffmpeg silencedetect to split long recordings into speech segments without PyTorch."""
    if max_chunk_sec <= 0:
        raise ValueError("max_chunk_sec 必须大于 0")
    ffmpeg = find_ffmpeg()
    duration = probe_duration_sec(audio_path)
    if not ffmpeg or duration <= 0:
        return [(0.0, duration)] if duration > 0 else []

    p = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostats",
            "-i", str(audio_path),
            "-af", f"silencedetect=n={silence_db}dB:d={min_silence_sec}",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in p.stderr.splitlines():
        ms = re.search(r"silence_start:\s*([0-9.]+)", line)
        if ms:
            cur_start = float(ms.group(1))
        me = re.search(r"silence_end:\s*([0-9.]+)", line)
        if me and cur_start is not None:
            silences.append((cur_start, float(me.group(1))))
            cur_start = None
    if cur_start is not None:
        silences.append((cur_start, duration))

    # Invert silences into speech intervals
    speech: list[tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start - cursor >= 0.8:
            speech.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if duration - cursor >= 0.8:
        speech.append((cursor, duration))

    if not speech:
        return []

    # Merge nearby speech intervals up to max_chunk_sec to minimize API calls
    merged: list[tuple[float, float]] = []
    for st, en in speech:
        if not merged:
            merged.append((st, en))
            continue
        prev_st, prev_en = merged[-1]
        if (en - prev_st) <= max_chunk_sec and (st - prev_en) <= 15.0:
            merged[-1] = (prev_st, en)
        else:
            merged.append((st, en))

    # Enforce hard max_chunk_sec cap
    final: list[tuple[float, float]] = []
    for st, en in merged:
        while en - st > max_chunk_sec:
            final.append((st, st + max_chunk_sec))
            st += max_chunk_sec
        if en - st >= 0.5:
            final.append((st, en))
    return final


def export_mp3_chunk(audio_path: Path, start_sec: float, end_sec: float, out_path: Path) -> Path:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，请先安装 ffmpeg（Windows: `winget install Gyan.FFmpeg`，macOS: `brew install ffmpeg`）")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_sec:.2f}",
        "-to", f"{end_sec:.2f}",
        "-i", str(audio_path),
        "-ac", "1", "-ar", "16000", "-b:a", "32k",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 转码失败：{proc.stderr.strip()}")
    return out_path
