"""Lightweight ASR:
1. MiniMax /v1/speech_to_text (default recommended, cheapest plan works)
2. Any OpenAI-compatible /audio/transcriptions API (SiliconFlow SenseVoice, OpenAI, Groq, etc.)
3. Ultra-light local CPU fallback (<1GB disk & RAM, zero PyTorch: faster-whisper int8 + built-in VAD)
"""

from __future__ import annotations

import json
import os
import tempfile
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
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
    prefix = bytes(body)
    suffix = f"\r\n--{boundary}--\r\n".encode()
    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    # Keep a fixed Content-Length for providers that do not accept chunked requests.
    # Bound the read to this snapshot even if recording continues during the upload.
    with file_path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        req_headers["Content-Length"] = str(len(prefix) + size + len(suffix))

        def chunks() -> Iterator[bytes]:
            yield prefix
            remaining = size
            while remaining:
                chunk = source.read(min(128 * 1024, remaining))
                if not chunk:
                    raise OSError("音频文件在上传期间被截短")
                remaining -= len(chunk)
                yield chunk
            yield suffix

        req = urllib.request.Request(url, data=chunks(), headers=req_headers, method="POST")
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))


def parse_minimax_segments(res: dict[str, Any], offset_sec: float = 0.0) -> list[dict[str, Any]]:
    """Extract structured sentence segments (`start`, `end`, `speaker`, `text`) from ASR JSON."""
    segs = res.get("segments")
    out: list[dict[str, Any]] = []
    if isinstance(segs, list) and segs:
        for s in segs:
            if not isinstance(s, dict):
                continue
            txt = str(s.get("text", "")).strip()
            if not txt:
                continue
            item: dict[str, Any] = {
                "start": round(float(s.get("start", 0.0) or 0.0) + offset_sec, 2),
                "end": round(float(s.get("end", 0.0) or 0.0) + offset_sec, 2),
                "text": txt,
            }
            spk = str(s.get("speaker") or s.get("spk") or "").strip()
            if spk:
                item["speaker"] = spk
            out.append(item)
    return out


def parse_minimax_response(res: dict[str, Any]) -> str:
    """Extract clean transcript text from MiniMax `verbose_json` or `text` payload."""
    segs = parse_minimax_segments(res)
    if segs:
        return "\n".join(s["text"] for s in segs)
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
            "user_action": "请填写 MiniMax API Key（最便宜的套餐即可），或改用其他兼容套餐（`asr.provider=openai_compat`）或 <1GB 纯本地识别（`asr.provider=local`）。",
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


def transcribe_file_openai_compat(audio_path: Path) -> dict[str, Any]:
    """Call any OpenAI-compatible /audio/transcriptions endpoint (SiliconFlow, OpenAI, Groq, etc.)."""
    cfg = load_config().get("asr", {})
    secrets = load_secrets()
    api_key = (secrets.get("ASR_API_KEY") or secrets.get("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return {
            "ok": False,
            "code": "ERR_NO_ASR_KEY",
            "title": "未配置通用语音转写 API Key（ASR_API_KEY / OPENAI_API_KEY）",
            "user_action": "请把你已有套餐的 API Key 写入 `ASR_API_KEY`，并确认 `asr.openai_base_url` 与 `asr.openai_model`。",
        }

    base_url = str(cfg.get("openai_base_url") or "https://api.siliconflow.cn/v1").rstrip("/")
    url = base_url if base_url.endswith("/audio/transcriptions") else f"{base_url}/audio/transcriptions"
    model = str(cfg.get("openai_model") or "FunAudioLLM/SenseVoiceSmall")
    fields = {"model": model}
    lang = str(cfg.get("language") or "zh").strip()
    if lang:
        fields["language"] = lang

    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        res = _multipart_post(url, headers, fields, "file", audio_path)
        text = parse_minimax_response(res)
        return {"ok": True, "provider": "openai_compat", "endpoint": url, "model": model, "text": text, "raw": res}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        if exc.code == 401:
            return {
                "ok": False,
                "code": "ERR_ASR_AUTH",
                "title": "语音转写 API Key 鉴权失败（HTTP 401）",
                "user_action": "请核对 API Key 和接口地址是否匹配。",
                "raw": body[:300],
            }
        return {"ok": False, "code": "ERR_ASR_HTTP", "error": f"HTTP {exc.code}: {body[:300]}"}
    except Exception as exc:
        return {"ok": False, "code": "ERR_ASR_FAILED", "error": str(exc)}


def transcribe_file_local(audio_path: Path) -> dict[str, Any]:
    """Ultra-light local CPU ASR (<1GB disk & RAM, zero PyTorch) via faster-whisper int8 + built-in VAD."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return {
            "ok": False,
            "code": "ERR_NO_LOCAL_ASR",
            "title": "未安装轻量本地语音识别依赖（faster-whisper，约 120MB，无需 PyTorch）",
            "user_action": "运行 `pip install -r requirements-local-asr.txt` 安装；首次运行会自动下载约 245MB 的 int8 模型（总占用 <1GB）。",
        }
    cfg = load_config().get("asr", {})
    mirror = str(cfg.get("local_hf_mirror") or "").strip()
    if mirror and not os.environ.get("HF_ENDPOINT"):
        os.environ["HF_ENDPOINT"] = mirror

    model_name = str(cfg.get("local_model") or "small")
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(audio_path), language=str(cfg.get("language") or "zh"), vad_filter=True)
    text = " ".join(s.text.strip() for s in segs if s.text.strip())
    return {"ok": True, "provider": "local", "model": model_name, "text": text}


def _format_transcript_lines(segments: list[dict[str, Any]], fallback_text: str = "") -> str:
    if not segments:
        return fallback_text
    lines: list[str] = []
    for s in segments:
        txt = str(s.get("text", "")).strip()
        if not txt:
            continue
        tag = s.get("side") or s.get("speaker_match") or s.get("speaker") or ""
        if tag:
            lines.append(f"[{tag}] {txt}")
        else:
            lines.append(txt)
    return "\n".join(lines) if lines else fallback_text


def _postprocess_segments(audio_path: Path, segments: list[dict[str, Any]], source_kind: str = "rec") -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if not segments:
        return meta
    try:
        from daily_pilot.audio.call_sides import annotate_stereo_segments, is_stereo

        if source_kind in ("call", "app_call") or is_stereo(audio_path):
            side_stats = annotate_stereo_segments(audio_path, segments)
            if any(side_stats.get(k, 0) > 0 for k in ("对方", "本方", "双方")):
                meta["stereo_sides"] = side_stats
    except Exception:
        pass
    try:
        from daily_pilot.audio.voiceprint import annotate_voiceprint_segments

        vp_stats = annotate_voiceprint_segments(audio_path, segments)
        if vp_stats.get("applied"):
            meta["voiceprint"] = vp_stats
    except Exception:
        pass
    return meta


def transcribe_audio(audio_path: str | Path, source_kind: str = "rec") -> dict[str, Any]:
    """Split long audio with ffmpeg silencedetect and transcribe each speech chunk."""
    p = Path(audio_path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"音频文件不存在：{p}"}

    cfg = load_config().get("asr", {})
    provider = str(cfg.get("provider") or "minimax").strip().lower()
    if provider == "none":
        return {"ok": True, "provider": "none", "file": str(p), "source_kind": source_kind, "segments": [], "text": ""}

    if provider == "local":
        fn = transcribe_file_local
    elif provider == "openai_compat":
        fn = transcribe_file_openai_compat
    else:
        fn = transcribe_file_minimax

    # Short files (<2 MB) or missing ffmpeg -> direct transcribe
    if p.stat().st_size < 2 * 1024 * 1024 or not find_ffmpeg():
        res = fn(p)
        if res.get("ok"):
            raw_obj = res.get("raw") if isinstance(res.get("raw"), dict) else {}
            out_segs = parse_minimax_segments(raw_obj, offset_sec=0.0)
            if not out_segs and res.get("text"):
                out_segs = [{"start": 0.0, "end": 0.0, "text": res["text"]}]
            extra = _postprocess_segments(p, out_segs, source_kind=source_kind)
            return {
                "ok": True,
                "provider": provider,
                "file": str(p),
                "source_kind": source_kind,
                "segments": out_segs,
                "text": _format_transcript_lines(out_segs, res.get("text", "")),
                **extra,
            }
        return res

    segs = detect_speech_segments(
        p,
        silence_db=int(cfg.get("silence_db", -35)),
        min_silence_sec=float(cfg.get("min_silence_sec", 1.2)),
        max_chunk_sec=float(cfg.get("max_chunk_sec", 240)),
    )
    if not segs:
        return {"ok": True, "provider": provider, "file": str(p), "source_kind": source_kind, "segments": [], "text": ""}

    out_segs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="dp-asr-") as td:
        for idx, (st, en) in enumerate(segs):
            chunk_mp3 = export_mp3_chunk(p, st, en, Path(td) / f"chunk_{idx:03d}.mp3")
            r = fn(chunk_mp3)
            if not r.get("ok"):
                return r
            raw_obj = r.get("raw") if isinstance(r.get("raw"), dict) else {}
            sub_segs = parse_minimax_segments(raw_obj, offset_sec=st)
            if sub_segs:
                out_segs.extend(sub_segs)
            elif r.get("text"):
                out_segs.append({"start": round(st, 1), "end": round(en, 1), "text": r["text"]})

    extra = _postprocess_segments(p, out_segs, source_kind=source_kind)
    full_text = _format_transcript_lines(out_segs)
    return {
        "ok": True,
        "provider": provider,
        "file": str(p),
        "source_kind": source_kind,
        "segments": out_segs,
        "text": full_text,
        **extra,
    }
