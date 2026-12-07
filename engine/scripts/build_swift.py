#!/usr/bin/env python3
"""build_swift：把 scripts/*.swift 现编成 scripts/bin/ 下的读屏小程序（只 macOS 需要；仓库里不带编好的二进制）。

  python3 scripts/build_swift.py             编译还没编或源码比程序新的（缺啥编啥）
  python3 scripts/build_swift.py --force     全部重编
  python3 scripts/build_swift.py --check     只看现在每个工具能不能用，不编（退出码：有缺的 1）
  python3 scripts/build_swift.py --dry-run   只打印会执行的编译命令

四个程序：ocr（文字识别）、vision（微信读屏：文字加两侧底色加红点）、ink（框内像素占比）、annotate（调试标注图）。
要装 Xcode 命令行工具：xcode-select --install。Windows/Linux 不编：文字识别走 Windows 自带 OCR（scripts/ocr_win.ps1），
ink、annotate、vision 的取色用 Pillow（pip install Pillow）；都没有时读屏降级，不崩。详见 imgtools.py。
编译命令和各 .swift 文件头里写的一样（swiftc -O x.swift -o bin/x）。
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imgtools  # noqa: E402

NAMES = imgtools.NAMES


def need_build(name, force):
    src, out = os.path.join(HERE, name + ".swift"), os.path.join(imgtools.BIN_DIR, name)
    if force or not os.path.exists(out):
        return True
    return os.path.getmtime(src) > os.path.getmtime(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        bad = 0
        for n in NAMES:
            ok = imgtools.have(n)
            print(f"{'[绿]' if imgtools.exe(n) else ('[黄]' if ok else '[红]')} {n:9s} {imgtools.status()[n]}")
            bad += 0 if ok else 1
        return 1 if bad else 0
    if sys.platform != "darwin":
        print("[跳过] 不是 macOS，不编 Swift。Windows 的文字识别走 scripts/ocr_win.ps1，ink/annotate/vision 的取色用 Pillow（pip install Pillow）。")
        return 0
    swiftc = shutil.which("swiftc")
    if not swiftc:
        print("[失败] 找不到 swiftc：先装 Xcode 命令行工具（xcode-select --install），再重跑本脚本。读屏会降级（没有 OCR，ink/annotate 用 Pillow）。")
        return 1
    if not a.dry_run:
        os.makedirs(imgtools.BIN_DIR, exist_ok=True)
    rc = 0
    for n in NAMES:
        src, out = os.path.join(HERE, n + ".swift"), os.path.join(imgtools.BIN_DIR, n)
        if not os.path.exists(src):
            print(f"[失败] 找不到 {src}")
            rc = 1
            continue
        if not need_build(n, a.force):
            print(f"[已是最新] {n}")
            continue
        cmd = [swiftc, "-O", src, "-o", out]
        print("编译", n, "：", " ".join(cmd), flush=True)
        if a.dry_run:
            continue
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"[失败] {n}：{(r.stderr or r.stdout)[-400:]}")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
