"""Cross-platform OCR for phone screenshots (Windows native WinRT OCR / macOS Vision / graceful fallback)."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def run_ocr(image_path: str | Path) -> dict[str, Any]:
    img = Path(image_path).expanduser().resolve()
    if not img.is_file():
        return {"ok": False, "engine": "none", "rows": [], "error": f"图片不存在：{img}"}

    system = platform.system()
    try:
        if system == "Windows":
            return _ocr_windows(img)
        if system == "Darwin":
            return _ocr_macos(img)
    except subprocess.TimeoutExpired:
        return {"ok": False, "engine": "windows_ocr" if system == "Windows" else "macos_vision", "rows": [], "error": "这次认字没有按时答复：系统第一次用它要准备十几秒，电脑忙时更久。再试一次就好。"}
    return {
        "ok": False,
        "engine": "none",
        "rows": [],
        "hint": "Linux 未内置系统 OCR，可直接把截图交给多模态 AI 查看。",
    }


def _as_here(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """PowerShell cannot tell "W" from "w", so how large the picture is comes under other names."""
    return {"ok": True, "engine": "windows_ocr", "rows": [{**{k: v for k, v in r.items() if k not in ("wide", "high")}, "W": r["wide"], "H": r["high"]} for r in rows]}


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
        return _as_here(rows)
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
let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
func read(_ part: CGRect? = nil) -> [VNRecognizedTextObservation] {
    let req = VNRecognizeTextRequest()
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = false          // it changes no word here, but calls nonsense sure
    if let part = part { req.regionOfInterest = part }
    try? handler.perform([req])
    return req.results ?? []
}
func onItsHead(_ obs: VNRecognizedTextObservation) -> Bool {                // and not only written downwards
    (obs.topLeft.x - obs.topRight.x) * Double(W) > abs(obs.topLeft.y - obs.topRight.y) * Double(H)
}
let counts = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "¥$€%-"))
func said(_ t: VNRecognizedText) -> Int { t.string.unicodeScalars.filter(counts.contains).count }      // and no dot or bracket beside it
var rows: [[String: Any]] = []
let all = read()
var again = all.filter(onItsHead).count * 2 > all.count ? 0 : 10          // else the picture itself is upside down
for obs in all {
    guard var top = obs.topCandidates(1).first else { continue }
    let bb = obs.boundingBox
    // Now and then a line that is plain to read is taken for one that is upside down ("142" becomes "てャレ"), or some of it is
    // left out, and it is far too wide for the rest. By itself it is read right, but for what is no more than the edge of a line.
    let turned = onItsHead(obs), letters = top.string.unicodeScalars.reduce(0.0) { $0 + ($1.value > 0x2e80 ? 1 : $1 == " " ? 0.28 : 0.55) }
    if again > 0 && (turned || bb.width * Double(W) > 1.4 * max(1, letters) * bb.height * Double(H)) {
        again -= 1
        let part = bb.insetBy(dx: -0.01, dy: -0.003).intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        let better = read(part).filter({ !onItsHead($0) }).max(by: { $0.boundingBox.width < $1.boundingBox.width })?.topCandidates(1).first
        if better == nil && turned { continue }
        if let better = better, turned || said(better) > said(top) { top = better }
    }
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
        # The system gets its model ready once for every program whose name it has not seen, some 15 seconds: the name stays
        # the same from version to version, only the folder does not.
        cand = home_dir() / "cache" / "ocr" / h / "dp-ocr"
        if cand.is_file() and cand.stat().st_mode & 0o111:
            bin_path = cand
        else:
            cand.parent.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(dir=cand.parent))
            try:
                (work / "dp-ocr.swift").write_text(swift_code, encoding="utf-8")
                cp = subprocess.run([swiftc, "-O", str(work / "dp-ocr.swift"), "-o", str(work / "dp-ocr")], capture_output=True, text=True, timeout=60)
                if cp.returncode == 0 and (work / "dp-ocr").is_file():
                    (work / "dp-ocr").chmod(0o755)
                    (work / "dp-ocr").replace(cand)
                    bin_path = cand
            except Exception:
                pass
            finally:
                shutil.rmtree(work, ignore_errors=True)

    if bin_path is not None:
        proc = subprocess.run([str(bin_path), str(img)], capture_output=True, text=True, errors="replace", timeout=60)
    else:
        proc = subprocess.run(
            [swift, "-", str(img)],
            input=swift_code,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
    if proc.returncode != 0:
        return {"ok": False, "engine": "macos_vision", "rows": [], "error": proc.stderr.strip()}
    try:
        rows = json.loads(proc.stdout.strip() or "[]")
        return {"ok": True, "engine": "macos_vision", "rows": rows}
    except Exception as exc:
        return {"ok": False, "engine": "macos_vision", "rows": [], "error": str(exc)}
