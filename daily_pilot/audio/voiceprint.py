"""Ultra-light zero-PyTorch speaker voiceprint enrollment & scoring (CAM++ ONNX via sherpa-onnx).

Total footprint is ~65MB (sherpa-onnx wheel + 28MB CAM++ Chinese 16k ONNX model),
supporting Windows and macOS CPU with zero PyTorch / FunASR dependencies.
"""

from __future__ import annotations

import json
import math
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.audio.ffmpeg_util import detect_speech_segments, find_ffmpeg
from daily_pilot.config import home_dir, load_config

MODEL_FILENAME = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
MODEL_URLS = [
    "https://hf-mirror.com/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
    "https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
]
SR = 16000
MIN_ENROLL_SPEECH_SEC = 8.0
RECOMMENDED_ENROLL_SEC = 25.0
DEFAULT_THRESHOLD = 0.52

_EXTRACTOR: Any = None


def model_path() -> Path:
    d = home_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d / MODEL_FILENAME


def voiceprint_dir() -> Path:
    cfg = load_config()
    d = Path(cfg["paths"]["data_dir"]).expanduser() / "voiceprint"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _has_sherpa() -> bool:
    try:
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401

        return True
    except ImportError:
        return False


def list_enrolled_profiles() -> list[dict[str, Any]]:
    vdir = voiceprint_dir()
    out: list[dict[str, Any]] = []
    for fp in sorted(vdir.glob("*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("prototypes"):
                out.append({
                    "name": data.get("name", fp.stem),
                    "prototypes_count": len(data.get("prototypes", [])),
                    "total_speech_sec": round(float(data.get("total_speech_sec", 0.0)), 1),
                    "updated_at": data.get("updated_at", ""),
                    "path": str(fp),
                })
        except Exception:
            continue
    return out


def voiceprint_status() -> dict[str, Any]:
    mp = model_path()
    profiles = list_enrolled_profiles()
    return {
        "ok": True,
        "deps_installed": _has_sherpa(),
        "model_ready": mp.is_file() and mp.stat().st_size > 1_000_000,
        "model_path": str(mp),
        "ffmpeg_ready": bool(find_ffmpeg()),
        "enrolled": profiles,
        "has_self_profile": any(p["name"] in ("本人", "me", "self") for p in profiles),
        "install_hint": "运行 `pip install -r requirements-voiceprint.txt` 后执行 `daily-pilot voiceprint setup`（全程不到 80MB，无需 PyTorch）。",
    }


def download_model(force: bool = False) -> dict[str, Any]:
    mp = model_path()
    if mp.is_file() and mp.stat().st_size > 1_000_000 and not force:
        return {"ok": True, "path": str(mp), "cached": True, "size_mb": round(mp.stat().st_size / 1e6, 2)}

    errors: list[str] = []
    tmp = mp.with_suffix(".onnx.part")
    for url in MODEL_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"daily-pilot/{__version__}"})
            with urllib.request.urlopen(req, timeout=90) as resp, tmp.open("wb") as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            if tmp.stat().st_size > 1_000_000:
                tmp.replace(mp)
                return {
                    "ok": True,
                    "path": str(mp),
                    "url": url,
                    "size_mb": round(mp.stat().st_size / 1e6, 2),
                }
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    return {
        "ok": False,
        "code": "ERR_VOICEPRINT_MODEL_DOWNLOAD",
        "error": "CAM++ ONNX 声纹模型下载失败",
        "details": errors,
    }


def setup_voiceprint() -> dict[str, Any]:
    """Verify lightweight deps and ensure the 28MB CAM++ ONNX model is downloaded."""
    if not _has_sherpa():
        return {
            "ok": False,
            "code": "ERR_NO_VOICEPRINT_DEPS",
            "title": "未安装轻量声纹依赖（sherpa-onnx + numpy，约 35MB，无需 PyTorch）",
            "user_action": "请先执行 `pip install -r requirements-voiceprint.txt`，再重新运行 `daily-pilot voiceprint setup`。",
        }
    dl = download_model()
    if not dl.get("ok"):
        return dl
    return {
        "ok": True,
        "model": dl,
        "status": voiceprint_status(),
        "next_step": "现在让用户录一段 30 秒左右的清晰语音（m4a/mp3/wav 均可），运行 `daily-pilot voiceprint enroll <音频路径> --name 本人` 即可完成建档。",
    }


def _get_extractor() -> Any:
    global _EXTRACTOR
    if _EXTRACTOR is not None:
        return _EXTRACTOR
    import sherpa_onnx  # type: ignore

    mp = model_path()
    if not mp.is_file():
        raise RuntimeError(f"声纹模型不存在：{mp}，请先运行 `daily-pilot voiceprint setup`")
    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(mp),
        num_threads=2,
        debug=False,
        provider="cpu",
    )
    _EXTRACTOR = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
    return _EXTRACTOR


def _decode_mono_f32(audio_path: Path) -> Any:
    import numpy as np  # type: ignore

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法解码音频用于声纹提取")
    proc = subprocess.run(
        [
            ffmpeg, "-v", "error",
            "-i", str(audio_path),
            "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", str(SR), "-",
        ],
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg 解码失败：{proc.stderr.decode('utf-8', errors='replace')[:200]}")
    n = len(proc.stdout) // 4 * 4
    return np.frombuffer(proc.stdout[:n], dtype=np.float32).copy()


def _unit(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) + 1e-9
    return [float(v / norm) for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) + 1e-9
    nb = math.sqrt(sum(y * y for y in b)) + 1e-9
    return float(dot / (na * nb))


def _compute_embedding(samples: Any) -> list[float]:
    extractor = _get_extractor()
    stream = extractor.create_stream()
    stream.accept_waveform(sample_rate=SR, waveform=samples)
    stream.input_finished()
    if not extractor.is_ready(stream):
        raise RuntimeError("音频片段太短，无法提取声纹特征")
    emb = extractor.compute(stream)
    return _unit([float(x) for x in emb])


def enroll_voiceprint(
    audio_path: str | Path,
    name: str = "本人",
    append: bool = False,
) -> dict[str, Any]:
    """Enroll a speaker voiceprint from a clean 30s+ single-speaker audio clip."""
    p = Path(audio_path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"音频文件不存在：{p}"}
    if not _has_sherpa():
        return setup_voiceprint()
    if not model_path().is_file():
        dl = download_model()
        if not dl.get("ok"):
            return dl

    wav = _decode_mono_f32(p)
    total_dur = len(wav) / SR
    segs = detect_speech_segments(p, silence_db=-35, min_silence_sec=0.8, max_chunk_sec=15.0)
    if not segs:
        segs = [(0.0, total_dur)]

    speech_sec = sum(max(0.0, en - st) for st, en in segs)
    if speech_sec < MIN_ENROLL_SPEECH_SEC:
        return {
            "ok": False,
            "code": "ERR_SPEECH_TOO_SHORT",
            "error": f"有效人声仅 {speech_sec:.1f} 秒（至少需要 {MIN_ENROLL_SPEECH_SEC:.0f} 秒，建议 30 秒以上清晰朗读或说话）",
        }

    # Duration-weighted average across speech chunks
    acc: list[float] | None = None
    used_chunks = 0
    for st, en in segs:
        if en - st < 1.5:
            continue
        i = max(0, int(st * SR))
        j = min(len(wav), int(en * SR))
        if j - i < int(1.5 * SR):
            continue
        emb = _compute_embedding(wav[i:j])
        weight = min(30.0, en - st)
        if acc is None:
            acc = [x * weight for x in emb]
        else:
            acc = [a + b * weight for a, b in zip(acc, emb)]
        used_chunks += 1

    if acc is None:
        acc = _compute_embedding(wav)
        used_chunks = 1

    proto = _unit(acc)
    out_file = voiceprint_dir() / f"{name}.json"
    existing: dict[str, Any] = {}
    if append and out_file.is_file():
        try:
            existing = json.loads(out_file.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    prototypes: list[dict[str, Any]] = list(existing.get("prototypes", [])) if append else []
    prototypes.append({
        "source": p.name,
        "speech_sec": round(speech_sec, 1),
        "chunks": used_chunks,
        "created_at": datetime.now().isoformat(),
        "vector": [round(x, 6) for x in proto],
    })
    payload = {
        "name": name,
        "model": MODEL_FILENAME,
        "dim": len(proto),
        "total_speech_sec": round(sum(float(pr.get("speech_sec", 0.0)) for pr in prototypes), 1),
        "updated_at": datetime.now().isoformat(),
        "prototypes": prototypes,
    }
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    warning = ""
    if speech_sec < RECOMMENDED_ENROLL_SEC:
        warning = f"已建档，但本次有效人声仅 {speech_sec:.1f} 秒（建议 30 秒以上）；后续可用 `--append` 再补一段不同环境下的语音提升准度。"

    return {
        "ok": True,
        "name": name,
        "profile_path": str(out_file),
        "speech_sec": round(speech_sec, 1),
        "prototypes_count": len(prototypes),
        "warning": warning,
    }


def _load_all_prototypes() -> list[tuple[str, list[list[float]]]]:
    vdir = voiceprint_dir()
    out: list[tuple[str, list[list[float]]]] = []
    for fp in sorted(vdir.glob("*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            vecs = [pr["vector"] for pr in data.get("prototypes", []) if isinstance(pr, dict) and pr.get("vector")]
            if vecs:
                out.append((str(data.get("name", fp.stem)), vecs))
        except Exception:
            continue
    return out


def annotate_voiceprint_segments(
    audio_path: str | Path,
    segments: list[dict[str, Any]],
    threshold: float = DEFAULT_THRESHOLD,
) -> dict[str, Any]:
    """Score transcript segments against enrolled voiceprints in-place (no-op if not enrolled)."""
    profiles = _load_all_prototypes()
    if not profiles or not segments or not _has_sherpa() or not model_path().is_file():
        return {"applied": False, "matched": 0}

    p = Path(audio_path)
    if not p.is_file():
        return {"applied": False, "matched": 0}

    try:
        wav = _decode_mono_f32(p)
    except Exception as exc:
        return {"applied": False, "error": str(exc), "matched": 0}

    matched = 0
    for seg in segments:
        st = float(seg.get("start", 0.0) or 0.0)
        en = float(seg.get("end", 0.0) or 0.0)
        if en - st < 1.5:
            continue
        i = max(0, int(st * SR))
        j = min(len(wav), int(en * SR))
        if j - i < int(1.5 * SR):
            continue
        try:
            emb = _compute_embedding(wav[i:j])
        except Exception:
            continue
        best_name = ""
        best_score = -1.0
        for pname, vecs in profiles:
            sc = max(cosine_similarity(emb, v) for v in vecs)
            if sc > best_score:
                best_score = sc
                best_name = pname
        seg["speaker_score"] = round(best_score, 3)
        if best_score >= threshold and best_name:
            seg["speaker_match"] = best_name
            matched += 1
    return {"applied": True, "matched": matched, "profiles": [p[0] for p in profiles]}
