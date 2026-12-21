"""Cross-platform OCR for phone screenshots (Windows native WinRT OCR / macOS Vision / graceful fallback)."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def run_ocr(image_path: str | Path) -> dict[str, Any]:
    img = Path(image_path).expanduser().resolve()
    if not img.is_file():
        return {"ok": False, "engine": "none", "rows": [], "error": f"图片不存在：{img}"}

    system = platform.system()
    if system == "Windows":
        return _ocr_windows(img)
    if system == "Darwin":
        return _ocr_macos(img)
    return {
        "ok": False,
        "engine": "none",
        "rows": [],
        "hint": "Linux 未内置系统 OCR，可直接把截图交给多模态 AI 查看。",
    }


def _ocr_windows(img: Path) -> dict[str, Any]:
    ps1 = HERE / "ocr_win.ps1"
    ps = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        return {"ok": False, "engine": "windows_ocr", "rows": [], "error": "未找到 Windows PowerShell 5.1"}
    proc = subprocess.run(
        [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), str(img)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        hint = "请在 Windows「设置 → 时间和语言 → 语言」中确认已安装中文语言包。" if "NO_OCR_LANGUAGE_PACK" in err else ""
        return {"ok": False, "engine": "windows_ocr", "rows": [], "error": err, "hint": hint}
    try:
        rows = json.loads(proc.stdout.strip() or "[]")
        if isinstance(rows, dict):
            rows = [rows]
        return {"ok": True, "engine": "windows_ocr", "rows": rows}
    except Exception as exc:
        return {"ok": False, "engine": "windows_ocr", "rows": [], "error": str(exc)}


def _ocr_macos(img: Path) -> dict[str, Any]:
    swift = shutil.which("swift")
    if not swift:
        return {"ok": False, "engine": "none", "rows": [], "hint": "未安装 Xcode Command Line Tools，可直接把截图交给 AI 看图。"}

    swift_code = r"""
import Foundation
import Vision
import AppKit

let path = CommandLine.arguments[1]
guard let nsImg = NSImage(contentsOfFile: path),
      let cgImg = nsImg.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    print("[]"); exit(0)
}
let W = cgImg.width
let H = cgImg.height
let req = VNRecognizeTextRequest()
req.recognitionLanguages = ["zh-Hans", "en-US"]
req.recognitionLevel = .accurate
let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
try? handler.perform([req])
var rows: [[String: Any]] = []
for obs in req.results ?? [] {
    guard let top = obs.topCandidates(1).first else { continue }
    let bb = obs.boundingBox
    let x = Int(bb.origin.x * Double(W))
    let y = Int((1.0 - bb.origin.y - bb.size.height) * Double(H))
    let w = Int(bb.size.width * Double(W))
    let h = Int(bb.size.height * Double(H))
    rows.append([
        "text": top.string,
        "conf": Double(top.confidence),
        "x": x, "y": y, "w": w, "h": h,
        "cx": x + w / 2, "cy": y + h / 2,
        "W": W, "H": H
    ])
}
if let data = try? JSONSerialization.data(withJSONObject: rows, options: []),
   let s = String(data: data, encoding: .utf8) {
    print(s)
} else {
    print("[]")
}
"""
    # Compile once and cache by source hash (~1.5–3s faster per OCR call than `swift -`)
    import hashlib
    from daily_pilot.config import home_dir

    bin_path = None
    swiftc = shutil.which("swiftc")
    if swiftc:
        h = hashlib.sha256(swift_code.encode("utf-8")).hexdigest()[:8]
        cache_dir = home_dir() / "cache" / "ocr"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cand = cache_dir / f"dp-ocr-{h}"
        if cand.is_file() and cand.stat().st_mode & 0o111:
            bin_path = cand
        else:
            src_tmp = cache_dir / f"dp-ocr-{h}.swift"
            out_tmp = cache_dir / f"dp-ocr-{h}.tmp"
            try:
                src_tmp.write_text(swift_code, encoding="utf-8")
                cp = subprocess.run([swiftc, "-O", str(src_tmp), "-o", str(out_tmp)], capture_output=True, text=True, timeout=60)
                if cp.returncode == 0 and out_tmp.is_file():
                    out_tmp.chmod(0o755)
                    out_tmp.replace(cand)
                    bin_path = cand
            except Exception:
                pass
            finally:
                src_tmp.unlink(missing_ok=True)
                out_tmp.unlink(missing_ok=True)

    if bin_path is not None:
        proc = subprocess.run([str(bin_path), str(img)], capture_output=True, text=True, errors="replace", timeout=25)
    else:
        proc = subprocess.run(
            [swift, "-", str(img)],
            input=swift_code,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=25,
        )
    if proc.returncode != 0:
        return {"ok": False, "engine": "macos_vision", "rows": [], "error": proc.stderr.strip()}
    try:
        rows = json.loads(proc.stdout.strip() or "[]")
        return {"ok": True, "engine": "macos_vision", "rows": rows}
    except Exception as exc:
        return {"ok": False, "engine": "macos_vision", "rows": [], "error": str(exc)}
