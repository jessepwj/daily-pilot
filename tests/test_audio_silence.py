"""Only completely decoded, all-zero audio may be classified as digital silence."""
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest


RATE = 16000
FRAMES = 16384


@pytest.fixture
def check(tmp_path, monkeypatch):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Audio verification requires ffmpeg and ffprobe")
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    from daily_pilot.audio.silence import is_digital_silence

    return is_digital_silence


def write_wav(path: Path, channels: int, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm)


@pytest.mark.parametrize("channels", [1, 2])
def test_all_samples_zero(check, tmp_path, channels):
    path = tmp_path / "静音 01.wav"
    write_wav(path, channels, bytes(FRAMES * channels * 2))
    assert check(path) is True


@pytest.mark.parametrize(("channels", "offset", "samples"), [
    pytest.param(1, FRAMES - 1, [1], id="last-sample-one-bit"),
    pytest.param(1, FRAMES // 2, [-1, 1] * 16, id="brief-faint-signal"),
    pytest.param(2, FRAMES // 2, [0, 1], id="right-channel-only"),
    pytest.param(2, 0, [1000, -1000] * 32, id="anti-phase-cancels-if-downmixed"),
])
def test_nonzero_sample_in_any_channel_must_be_kept(check, tmp_path, channels, offset, samples):
    pcm = bytearray(FRAMES * channels * 2)
    struct.pack_into(f"<{len(samples)}h", pcm, offset * channels * 2, *samples)
    path = tmp_path / "quiet.wav"
    write_wav(path, channels, bytes(pcm))
    assert check(path) is False


@pytest.mark.parametrize("case", ["missing", "empty", "no-frames", "truncated", "damaged"])
def test_incomplete_audio_is_not_proof_of_silence(check, tmp_path, case):
    path = tmp_path / "broken.wav"
    if case == "empty":
        path.touch()
    elif case == "no-frames":
        write_wav(path, 1, b"")
    elif case == "truncated":
        write_wav(path, 1, bytes(FRAMES * 2))
        # The remaining audio is all zero, but the declared final sample is absent.
        path.write_bytes(path.read_bytes()[:-2])
    elif case == "damaged":
        path.write_bytes(b"RIFF\x00\x00\x00\x00WAVE" + bytes(256))
    assert check(path) is False


@pytest.mark.parametrize("silent", [True, False], ids=["aac-silence", "aac-tone"])
def test_aac_in_m4a(check, tmp_path, silent):
    source = tmp_path / "source.wav"
    output = tmp_path / "recording.m4a"
    # A 1 kHz square wave at 16 kHz survives lossy encoding.
    period = bytes(32) if silent else struct.pack("<16h", *([8192] * 8 + [-8192] * 8))
    write_wav(source, 1, period * (FRAMES // 16))
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-c:a", "aac", "-b:a", "64k", str(output)],
        check=True, timeout=20,
    )
    assert check(output) is silent


def test_no_tools_or_timeout_are_not_silence(tmp_path, monkeypatch):
    import daily_pilot.audio.silence as silence

    f = tmp_path / "clip.wav"
    write_wav(f, 1, bytes(FRAMES * 2))
    monkeypatch.setattr(silence, "find_ffmpeg", lambda: None)
    monkeypatch.setattr(silence, "find_ffprobe", lambda: None)
    assert not silence.is_digital_silence(f)

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("probe", 15)
    monkeypatch.setattr(subprocess, "run", timeout)
    assert not silence.is_digital_silence(f, ffmpeg="ffmpeg", ffprobe="ffprobe")


def test_file_changed_during_decode_is_kept(check, tmp_path, monkeypatch):
    f = tmp_path / "clip.wav"
    write_wav(f, 1, bytes(FRAMES * 2))
    run = subprocess.run
    def changed(args, **kwargs):
        result = run(args, **kwargs)
        if "-af" in args:
            write_wav(f, 1, b"\x01\x00" * 10)
        return result
    monkeypatch.setattr(subprocess, "run", changed)
    assert not check(f)


def test_retention_respects_publication_age_and_real_signal(check, tmp_path):
    from datetime import date
    from daily_pilot import config
    from daily_pilot.record.retention import run_pc_retention

    data, root = tmp_path / "data", tmp_path / "vault"
    config.save_config({"paths": {"data_dir": str(data), "output_dir": str(root)}})
    daily = root / "wiki" / "daily"
    daily.mkdir(parents=True)
    for iso in ("2025-01-01", "2025-02-28"):
        (daily / (iso + ".md")).write_text("daily", encoding="utf-8")
    raw = data / "phone" / "rec"
    transcripts = data / "phone" / "transcripts"
    raw.mkdir(parents=True)
    transcripts.mkdir()
    for stem in ("silent_20250101", "faint_20250101", "unpublished_20250102", "recent_20250228"):
        f = raw / (stem + ".wav")
        tail = b"\x01\x00" if stem.startswith("faint") else b"\0\0"
        write_wav(f, 1, bytes(FRAMES * 2) + tail)
        (transcripts / (stem + ".json")).write_text('{"ok": true, "text": ""}', encoding="utf-8")
    for dry in (True, False):
        report = run_pc_retention(dry, data, root, date(2025, 3, 1))
        assert report["ok"] and report["deleted_files"] == 1
        assert report["kept_back"]["untranscribed_audio"] == ["faint_20250101.wav"]
        assert (raw / "silent_20250101.wav").exists() == dry
        assert (raw / "faint_20250101.wav").exists()
        assert (raw / "unpublished_20250102.wav").exists()
        assert (raw / "recent_20250228.wav").exists()
        assert len(list(transcripts.glob("*.json"))) == 4
