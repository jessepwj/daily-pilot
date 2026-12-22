"""Positive evidence of digital silence, independent of transcription and VAD."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from daily_pilot.audio.ffmpeg_util import find_ffmpeg, find_ffprobe


class RecordingIdentity(NamedTuple):
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int


def recording_identity(path: Path) -> RecordingIdentity | None:
    """A recording being written, replaced or removed must be checked again later."""
    try:
        s = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(s.st_mode) or not s.st_size:
        return None
    return RecordingIdentity(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def is_digital_silence(path: Path, *, ffmpeg: str | None = None, ffprobe: str | None = None) -> bool:
    """Require a successful full decode, all channels exactly zero, and a stable source.

    Never resample, downmix, use a noise threshold or decide from a short excerpt.
    Unavailable tools, unsupported formats and ambiguous output mean keep the file.
    """
    path = Path(path).absolute()
    before = recording_identity(path)
    if not before or path.suffix.lower() not in {".wav", ".m4a", ".mp3", ".aac", ".amr", ".ogg", ".opus"}:
        return False
    try:
        decoder, probe = ffmpeg or find_ffmpeg(), ffprobe or find_ffprobe()
        if not decoder or not probe:
            return False
        env = dict(os.environ, AV_LOG_FORCE_NOCOLOR="1")
        info = subprocess.run(
            [probe, "-v", "error", "-select_streams", "a", "-show_entries",
             "stream=sample_rate,channels,duration_ts,time_base,codec_name", "-of", "json", str(path)],
            capture_output=True, timeout=15, check=True, env=env, stdin=subprocess.DEVNULL,
        )
        if info.stderr.strip():
            return False
        track, = json.loads(info.stdout)["streams"]
        rate, channels = int(track["sample_rate"]), int(track["channels"])
        expected = int(track["duration_ts"]) * Fraction(track["time_base"]) * rate
        if rate <= 0 or channels < 1 or expected <= 0:
            return False
        # Disable layout guessing for WAVs without a speaker layout. Channel count
        # is preserved. Measure in double precision. No sample data leaves
        # the decoder. A negative-infinite overall peak is digital zero only.
        result = subprocess.run(
            [decoder, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "level+info",
             "-xerror", "-err_detect", "explode", "-guess_layout_max", "0", "-i", str(path), "-map", "0:a:0",
             "-af", "aformat=sample_fmts=dblp,astats=reset=0:measure_perchannel=none:"
             "measure_overall=Peak_level+Number_of_samples+Number_of_NaNs+Number_of_Infs+Number_of_denormals",
             "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120, check=True, env=env,
        )
        log = result.stderr.decode("utf-8", errors="replace")
        if re.search(r"\[(?:warning|error|fatal|panic)\]", log):
            return False
        prefix = r"^\[Parsed_astats_\d+ @ [^\]]+\] \[info\] "

        def reading(name: str) -> str:
            value, = re.findall(prefix + re.escape(name) + r": (\S+)\s*$", log, re.MULTILINE)
            return value

        if reading("Peak level dB") != "-inf":
            return False
        if any(float(reading("Number of " + key)) != 0 for key in ("NaNs", "Infs", "denormals")):
            return False
        count = int(reading("Number of samples"))
        # AAC decoders can emit padding to finish the last 1024-sample frame.
        padding = 1023 if track["codec_name"] == "aac" else 0
        return expected <= count <= expected + padding and recording_identity(path) == before
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, OverflowError,
            subprocess.SubprocessError, RecursionError):
        return False
