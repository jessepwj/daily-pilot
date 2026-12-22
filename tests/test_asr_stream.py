"""Exercise the ASR upload body without contacting a transcription service."""

import builtins
import io
import urllib.request
from email.message import Message
from pathlib import Path

import pytest

from daily_pilot.audio.transcribe import _multipart_post


def test_multipart_stream_has_exact_length_and_preserves_audio(tmp_path, monkeypatch):
    audio = tmp_path / "短录音 01.m4a"
    payload = bytes(range(256)) * 3072 + b"\x00\r\nend"
    audio.write_bytes(payload)
    fields = {"model": "demo", "prompt": "中文\nsecond line"}

    def receive(req, timeout):
        assert timeout == 180
        assert req.get_method() == "POST"
        assert req.get_header("X-test") == "asr"
        headers = Message()
        headers["Content-Type"] = req.get_header("Content-type")
        assert headers.get_content_type() == "multipart/form-data"
        boundary = headers.get_boundary()
        assert boundary
        assert not isinstance(req.data, (bytes, bytearray, memoryview))
        chunks = list(req.data)
        assert all(isinstance(chunk, bytes) and len(chunk) <= 256 * 1024 for chunk in chunks)
        actual = b"".join(chunks)
        assert req.get_header("Content-length") == str(len(actual))
        expected = "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
            for key, value in fields.items()
        )
        expected += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="{audio.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        assert actual == expected.encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        return io.BytesIO('{"text":"测试"}'.encode())

    monkeypatch.setattr(urllib.request, "urlopen", receive)
    result = _multipart_post("https://example.invalid/asr", {"X-Test": "asr"}, fields, "audio", audio)
    assert result == {"text": "测试"}


def test_multipart_closes_audio_on_interrupted_upload(tmp_path, monkeypatch):
    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"x" * (1024 * 1024))
    opened = []
    pending = []
    real_open = io.open

    def track_open(file, *args, **kwargs):
        handle = real_open(file, *args, **kwargs)
        if isinstance(file, (str, Path)) and Path(file) == audio:
            opened.append(handle)
        return handle

    def interrupt(req, timeout):
        # Keep the iterator alive so garbage collection cannot hide a leaked file.
        assert not isinstance(req.data, (bytes, bytearray, memoryview))
        stream = iter(req.data)
        pending.append(stream)
        received = 0
        for chunk in stream:
            received += len(chunk)
            if received >= 4096:
                raise ConnectionResetError("upload interrupted")
        pytest.fail("No audio bytes received")

    monkeypatch.setattr(builtins, "open", track_open)
    monkeypatch.setattr(io, "open", track_open)
    monkeypatch.setattr(urllib.request, "urlopen", interrupt)
    with pytest.raises(ConnectionResetError, match="upload interrupted"):
        _multipart_post("https://example.invalid/asr", {}, {}, "file", audio)
    assert opened and all(handle.closed for handle in opened)
