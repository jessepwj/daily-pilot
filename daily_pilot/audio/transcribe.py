"""Lightweight ASR: MiniMax /v1/speech_to_text API by default (no PyTorch), optional local faster-whisper."""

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

QUOTA_MARKS = ("quota", "limit", "exhausted", "balance", "insufficient", "额度", "余额", "上限")


def _multipart_post(
    url: str,
    headers: dict[str, str],
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
) -> dict[str, Any]:
    boundary = f"----DailyPilot{uuid.uuid4().hex}"
    body = bytearray()
    for k, v in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
    )
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(url, data=bytes(body), headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_minimax_response(res: dict[str, Any]) -> str:
    """Extract clean transcript text from MiniMax `verbose_json` or `text` payload."""
    segs = res.get("segments")
    if isinstance(segs, list) and segs:
        parts = [str(s.get("text", "")).strip() for s in segs if isinstance(s, dict) and str(s.get("text", "")).strip()]
        if parts:
            return "\n".join(parts)
    direct = res.get("text") or (res.get("data", {}).get("text") if isinstance(res.get("data"), dict) else "")
    return str(direct or "").strip()


def classify_minimax_http_error(code: int, body: str) -> dict[str, Any]:
    """Classify MiniMax /speech_to_text HTTP errors consistently with production behavior."""
    low = body.lower()
    if code == 422 and ("no clear speaker" in low or "(711)" in body):
        return {"ok": True, "provider": "minimax", "text": "", "no_speaker": True}
    if code == 422 and ("new_sensitive" in low or "(1027)" in body):
        return {"ok": True, "provider": "minimax", "text": "", "blocked": "sensitive"}
    if code == 401:
        return {
            "ok": False,
            "code": "ERR_MINIMAX_AUTH",
            "title": "MiniMax API Key 无效（HTTP 401）",
            "user_action": "请检查你填写的 MINIMAX_API_KEY 是否复制完整，重新运行 `daily-pilot setup apply` 覆盖。",
            "raw": body[:300],
        }
    if code == 402 or (code in (429, 403) and any(m in low for m in QUOTA_MARKS)):
        return {
            "ok": False,
            "code": "ERR_MINIMAX_RATE_LIMIT",
            "title": f"MiniMax 语音转写额度不足或已达上限（HTTP {code}）",
            "user_action": "请检查 MiniMax 套餐余额或等待周期额度恢复。",
            "raw": body[:300],
        }
    return {"ok": False, "code": "ERR_MINIMAX_HTTP", "error": f"HTTP {code}: {body[:300]}"}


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

    base_url = str(cfg.get("base_url") or "https://api.minimax.cn/v1").rstrip("/")
    url = f"{base_url}/speech_to_text"
    fields = {
        "model": str(cfg.get("minimax_model") or "asr-1.0"),
        "response_format": "verbose_json",
        "timestamp_level": "sentence",
        "language": str(cfg.get("language") or "zh"),
    }
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        res = _multipart_post(url, headers, fields, "file", audio_path)
        text = parse_minimax_response(res)
        return {"ok": True, "provider": "minimax", "text": text, "raw": res}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        return classify_minimax_http_error(exc.code, body)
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
                "segments": [{"start": 0.0, "end": 0.0, "text": res["text"]}] if res.get("text") else [],
                "text": res.get("text", ""),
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
