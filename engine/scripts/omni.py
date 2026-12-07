#!/usr/bin/env python3
"""给 Jev 请求备图：没有名字的图标靠看图认。

Jev 只有一个、请求只有一套（jev.decide）。清单里有没名字的图标（名字是「图标·xxx」，或 OCR 把图标读成「Q」这类符号）时，
同一个请求多带一张压缩截图：整屏图压成长边 800（没名字的 >= 3 个时 1200），没名字的图标在图上画红框、框上写清单里的键；
清单里这些行写成 icon (red box)。其余（菜单、规则、概率怎么取、闸门）和纯文字请求完全一样。
（2026-10-31 前这里是另一套选项和提示词的「Omni」，和文字 Jev 并行问两次、再由 nav 仲裁；已并成一个请求，重放 32 步选图标 32/32 和旧 Omni 一致、判完成更准。）

nav.decide_once 调 prepare()；画框用 scripts/marks.swift 编出来的 bin/marks（macOS）。环境变量 OMNI_MARKS=0 不画红框（对照用）。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin", "marks")
LONG_SIDE = int(os.environ.get("OMNI_LONG_SIDE", "800"))   # 压缩截图的长边（ph.py screenshot --max-size 800）
JPEG_Q = int(os.environ.get("OMNI_JPEG_Q", "60"))          # 压缩质量（ph.py 同款 60）
LONG_SIDE_MANY = int(os.environ.get("OMNI_LONG_SIDE_MANY", "1200"))  # 没名字的图标多的页面用的长边
MANY = int(os.environ.get("OMNI_MANY", "3"))                        # 几个没名字的图标算多
MARK_Q = int(os.environ.get("OMNI_MARK_Q", "60"))   # 画完红框重新编码的 JPEG 质量；请求越大上传越慢（经代理 10–16 KB/s 时 114KB 的图要 5 秒以上），q85 把 q60 的 55KB 图变成 114KB
LINE_W = float(os.environ.get("OMNI_LINE_W", "1.5"))
FONT = float(os.environ.get("OMNI_FONT", "11"))
LABEL = os.environ.get("OMNI_LABEL", "auto")   # 红框的键写在框正上方居中（center）还是左上角外侧（left）；auto：图放大到 1200 时用 center、800 时用 left（微信搜索页离线对比：1200 居中 0.92–0.94 对左上角 0.82–0.85，800 反过来 0.64–0.77 对 0.86–0.91；真机 12 次都是 1200+居中）


class OmniError(RuntimeError):
    pass


def available():
    """bin/marks 在不在（macOS 才有）。不在返回原因，在返回空串。"""
    if os.path.isfile(BIN) and os.access(BIN, os.X_OK):
        return ""
    src = os.path.join(HERE, "marks.swift")
    if sys.platform == "darwin" and os.path.isfile(src):
        r = subprocess.run(["swiftc", "-O", src, "-o", BIN], capture_output=True, text=True)
        if r.returncode == 0:
            return ""
        return "marks 编译失败：" + r.stderr[:200]
    return "没有 bin/marks（macOS 上 swiftc -O scripts/marks.swift -o scripts/bin/marks）"


def compress(src, out, long_side=LONG_SIDE, quality=JPEG_Q):
    """整屏图 → ph.py 同款压缩图（macOS 用 sips）。返回 (宽, 高)。"""
    r = subprocess.run(["sips", "-Z", str(long_side), "--setProperty", "format", "jpeg", "--setProperty", "formatOptions", str(quality), src, "--out", out],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out):
        raise OmniError("sips 压缩失败：" + r.stderr[:200])
    q = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", out], capture_output=True, text=True).stdout
    w = int(q.split("pixelWidth:")[1].split()[0])
    h = int(q.split("pixelHeight:")[1].split()[0])
    return w, h


def draw_marks(img_in, img_out, boxes, scale, quality=None, label=None):
    """boxes: [(键, [x,y,w,h] 真机像素)]；真机像素 ÷ scale = 压缩图像素（scale 是真实高 ÷ 压缩图高，ph.py 的 shot_scale）。"""
    spec = [{"x": b[0] / scale, "y": b[1] / scale, "w": max(b[2] / scale, 3), "h": max(b[3] / scale, 3), "label": key} for key, b in boxes]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
        sp = f.name
    try:
        r = subprocess.run([BIN, img_in, sp, img_out, str(quality or MARK_Q), str(LINE_W), str(FONT), (label or (LABEL if LABEL != "auto" else "left"))], capture_output=True, text=True, timeout=20)
        if r.returncode != 0 or not os.path.exists(img_out):
            raise OmniError("marks 画框失败：" + r.stderr[:200])
    finally:
        os.unlink(sp)


_GLYPH_NAME = re.compile(r"^(?:[^\u4e00-\u9fff0-9\s]|[^\u4e00-\u9fff\w\s]{2})$")   # 一个非汉字非数字的字符（Q、O、+），或两个符号（<<、··）；OK、Go 这类真文字不算


def is_unnamed(c, nodes=None):
    """没名字的图标：名字是「图标·xxx」，或者小框的名字其实是 OCR 把图标笔画读成的一两个符号/字母（真机 2026-10-29：微信放大镜被读成「Q」，没画红框，Omni 在它和加号之间五五开）。
    nodes：读屏的节点表（候选里只有 idx，类名和框大小在节点里）；离线实验的候选自带 cls、box。"""
    if c.get("_unnamed"):
        return True
    n = str(c.get("name", ""))
    if n.startswith("图标·"):
        return True
    nd = nodes[c["idx"]] if nodes is not None and c.get("idx") is not None else None
    cls = (nd or {}).get("cls") or c.get("cls")
    if nd:
        w, h = nd["w"], nd["h"]
    else:
        box = c.get("box") or [0, 0, 9999, 9999]
        w, h = box[2], box[3]
    return c.get("kind") == "button" and cls in ("Button", "Icon") and bool(_GLYPH_NAME.match(n)) and w <= 220 and h <= 220


def _png_height(path):
    q = subprocess.run(["sips", "-g", "pixelHeight", path], capture_output=True, text=True).stdout
    return int(q.split("pixelHeight:")[1].split()[0])



KEEP_DIR = os.environ.get("OMNI_KEEP_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scratch", "omni_imgs"))


def _keep(img):
    """把这次真正发给 Jev-Omni 的图留一份（出问题时对着看它到底看见了什么）；只留最近 300 张。"""
    try:
        import shutil
        os.makedirs(KEEP_DIR, exist_ok=True)
        dst = os.path.join(KEEP_DIR, time.strftime("%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}.jpg")
        shutil.copyfile(img, dst)
        fs = sorted(os.listdir(KEEP_DIR))
        for f in fs[:-300]:
            os.unlink(os.path.join(KEEP_DIR, f))
        return dst
    except Exception:  # noqa: BLE001
        return None



def prepare(png, nodes, cands, out_dir, marks=None):
    """给统一请求（jev.decide 的 image/marked）备图：整屏图压成长边 800（没名字的图标 >= MANY 个时 1200），没名字的图标画红框和键。
    返回 (图片路径, 红框键的元组)。没有 bin/marks 时抛 OmniError，调用方退回纯文字。"""
    why = available()
    if why:
        raise OmniError(why)
    if marks is None:
        marks = os.environ.get("OMNI_MARKS", "1") != "0"
    unnamed = [c for c in cands if is_unnamed(c, nodes)]
    comp = os.path.join(out_dir, "c.jpg")
    _w, h = compress(png, comp, long_side=LONG_SIDE_MANY if len(unnamed) >= MANY else LONG_SIDE)
    if not (marks and unnamed):
        return comp, ()
    scale = _png_height(png) / h
    boxes = []
    for c in unnamed:
        if nodes is not None and c.get("idx") is not None:
            nd = nodes[c["idx"]]
            boxes.append((c["key"], (nd["x"], nd["y"], nd["w"], nd["h"])))
        else:
            boxes.append((c["key"], tuple(c["box"])))
    img = os.path.join(out_dir, "m.jpg")
    draw_marks(comp, img, boxes, scale, label=LABEL if LABEL != "auto" else ("center" if len(unnamed) >= MANY else "left"))
    return img, tuple(c["key"] for c in unnamed)


if __name__ == "__main__":
    print(__doc__)
