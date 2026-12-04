"""Lightweight ASR: MiniMax API by default (no heavy PyTorch), optional local faster-whisper."""

from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from daily_pilot.audio.ffmpeg_util import detect_speech_segments, export_mp3_chunk, find_ffmpeg
from daily_pilot.config import load_config, load_secrets


def _multipart_post(url: str, headers: dict[str, str], fields: dict[str, str], file_field: str, file_path: Path) -> dict[str, Any]:
    boundary = f"----DailyPilot{uuid.uuid4().hex}"
    body = bytearray()
    for k, v in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: audio/mpeg\r\n\r\n".encode("utf-8")
    )
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(url, data=bytes(body), headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def transcribe_file_minimax(audio_path: Path) -> dict[str, Any]:
    cfg = load_config().get("asr", {})
    secrets = load_secrets()
    api_key = secrets.get("MINIMAX_API_KEY", "").strip()
    if not api_key:
        return {
            "ok": False,
            "code": "ERR_NO_MINIMAX_KEY",
            "title": "未配置 MINIMAX_API_KEY",
            "user_action": "请填写 MiniMax API Key（最便宜的套餐即可），或把 `asr.provider` 改为 `local` 使用本地模型。",
        }

    model = cfg.get("minimax_model", "asr-1.0")
    url = "https://api.minimax.chat/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        res = _multipart_post(url, headers, {"model": model}, "file", audio_path)
        text = res.get("text") or res.get("data", {}).get("text") or ""
        return {"ok": True, "provider": "minimax", "text": text.strip(), "raw": res}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        if exc.code == 429:
            return {
                "ok": False,
                "code": "ERR_MINIMAX_RATE_LIMIT",
                "title": "MiniMax 语音转写额度已达上限（HTTP 429）",
                "user_action": "请检查 MiniMax 套餐余额，或稍后自动重试。",
                "raw": body[:400],
            }
        return {"ok": False, "code": "ERR_MINIMAX_HTTP", "error": f"HTTP {exc.code}: {body[:400]}"}
    except Exception as exc:
        return {"ok": False, "code": "ERR_MINIMAX_FAILED", "error": str(exc)}


def transcribe_file_local(audio_path: Path) -> dict[str, Any]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {
            "ok": False,
            "code": "ERR_NO_LOCAL_ASR",
            "title": "未安装本地语音识别依赖（faster-whisper）",
            "user_action": "如需纯本地识别，运行 `pip install -r requirements-local-asr.txt`；推荐改为轻量 MiniMax API（免装大模型）。",
        }
    model_name = load_config().get("asr", {}).get("local_model", "small")
    model = WhisperModel(model_name, device="auto", compute_type="int8")
    segs, _ = model.transcribe(str(audio_path), language="zh")
    text = " ".join(s.text.strip() for s in segs if s.text.strip())
    return {"ok": True, "provider": "local", "text": text}


def transcribe_audio(audio_path: str | Path) -> dict[str, Any]:
    """Split long audio with ffmpeg silencedetect and transcribe each speech chunk."""
    p = Path(audio_path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"音频文件不存在：{p}"}

    cfg = load_config().get("asr", {})
    provider = cfg.get("provider", "minimax")
    fn = transcribe_file_local if provider == "local" else transcribe_file_minimax

    # Short files (<2 MB) or missing ffmpeg -> direct transcribe
    if p.stat().st_size < 2 * 1024 * 1024 or not find_ffmpeg():
        res = fn(p)
        if res.get("ok"):
            return {
                "ok": True,
                "provider": provider,
                "file": str(p),
                "segments": [{"start": 0.0, "end": 0.0, "text": res["text"]}],
                "text": res["text"],
            }
        return res

    segs = detect_speech_segments(
        p,
        silence_db=int(cfg.get("silence_db", -35)),
        min_silence_sec=float(cfg.get("min_silence_sec", 1.2)),
        max_chunk_sec=float(cfg.get("max_chunk_sec", 240)),
    )
    if not segs:
        return {"ok": True, "provider": provider, "file": str(p), "segments": [], "text": ""}

    out_segs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="dp-asr-") as td:
        for idx, (st, en) in enumerate(segs):
            chunk_mp3 = export_mp3_chunk(p, st, en, Path(td) / f"chunk_{idx:03d}.mp3")
            r = fn(chunk_mp3)
            if not r.get("ok"):
                return r
            if r.get("text"):
                out_segs.append({"start": round(st, 1), "end": round(en, 1), "text": r["text"]})

    full_text = "\n".join(s["text"] for s in out_segs)
    return {
        "ok": True,
        "provider": provider,
        "file": str(p),
        "segments": out_segs,
        "text": full_text,
    }
