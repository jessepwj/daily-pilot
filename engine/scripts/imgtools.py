#!/usr/bin/env python3
"""imgtools：读屏用的图像小工具（文字识别 ocr、微信读屏 vision、框内像素 ink、调试标注 annotate）。

原来是四个 Swift 小程序（ocr/vision/ink/annotate.swift，编译产物放 scripts/bin/）。仓库里不带编好的程序：
  - macOS：安装时 `python3 scripts/build_swift.py` 从 .swift 现编（要装 Xcode 命令行工具）；编好就用它，输出和以前逐字节相同。
  - Windows：ocr 用系统自带的 Windows.Media.Ocr（scripts/ocr_win.ps1 经 PowerShell 调，要装对应语言包，如中文）；
    ink、annotate、vision 的取色部分用 Pillow 实现（pip install Pillow）；vision 的红点扫描只在装了 Pillow 时做，没有就不报红点。
  - 哪样都没有：have(name) 为 False，run() 抛 ToolMissing（RuntimeError 的子类，带怎么装的说明）。调用方要么 try/except 降级，要么先 have()。
读屏链路缺 OCR 时降级（只用视图树或让模型看截图），不崩。

  imgtools.have("ocr")                       这个工具现在能不能用
  imgtools.run("ocr", 图片, "accurate")        返回 stdout 文字（JSON），用法和原来的命令行程序一样
  imgtools.status()                          {名字: 说明} 给体检和 build_swift.py 看
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(HERE, "bin")
NAMES = ("ocr", "vision", "ink", "annotate")
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
OCR_PS1 = os.path.join(HERE, "ocr_win.ps1")


class ToolMissing(RuntimeError):
    """读屏小工具没有（没编译、没装对应的系统功能）。消息里写了怎么装。"""


def exe(name):
    """编好的程序路径；没有返回 ""。"""
    p = os.path.join(BIN_DIR, name + (".exe" if IS_WIN else ""))
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else ""


def _pillow():
    try:
        import PIL.Image  # noqa: F401
        return True
    except Exception:
        return False


def install_hint(name):
    if name in ("ocr", "vision") and IS_MAC:
        return f"{name} 还没编译：在仓库里跑 python3 scripts/build_swift.py（需要 Xcode 命令行工具 xcode-select --install）"
    if name in ("ocr", "vision") and IS_WIN:
        return "Windows 文字识别不可用：需要 Windows 10/11 自带的 OCR（设置 → 时间和语言 → 语言，装中文语言包），并用 Windows PowerShell 5.1"
    if name in ("ocr", "vision"):
        return "这个平台没有文字识别：读屏退回视图树和模型看截图"
    return f"{name} 需要 Pillow（pip install Pillow），或在 macOS 上 python3 scripts/build_swift.py"


def have(name):
    if exe(name):
        return True
    if name == "ocr":
        return IS_WIN and os.path.exists(OCR_PS1)
    if name == "vision":
        return have("ocr") and _pillow()     # 替代实现要取色，没有 Pillow 就不冒充（微信读屏靠底色分左右）
    return _pillow()


def status():
    out = {}
    for n in NAMES:
        if exe(n):
            out[n] = "已编译（Swift）"
        elif have(n):
            out[n] = "用替代实现（Windows OCR / Pillow）"
        else:
            out[n] = "没有：" + install_hint(n)
    return out


_ocrd_spawned = False


def _daemon_line(line, timeout):
    """向常驻识别进程 ocrd（见 ocrd.py）发一行请求、收一行回应；连不上、出错、不支持返回 None，调用方退回老办法。
    第一次连不上时顺手在后台拉起守护（每个进程只拉一次），这一次仍走老办法。"""
    global _ocrd_spawned
    if IS_WIN or os.environ.get("PHONELAB_NO_OCRD") == "1" or not hasattr(os, "getuid") or "\n" in line:
        return None
    import socket
    sock = os.path.join(tempfile.gettempdir(), f"ocrd-{os.getuid()}.sock")
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(min(timeout, 12) + 1)
    try:
        s.connect(sock)
        s.sendall((line + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
    except OSError:
        if not _ocrd_spawned:
            _ocrd_spawned = True
            try:
                subprocess.Popen([sys.executable, os.path.join(HERE, "ocrd.py")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                pass
        return None
    finally:
        s.close()
    return buf.decode("utf-8", "replace").strip() or None


def _ocr_daemon(path, mode, timeout):
    """OCR 走常驻进程：省掉每次起新进程加 Vision 初始化的约 0.14 秒。返回识别结果 JSON 文字，不行返回 None。"""
    if "\t" in path:
        return None
    out = _daemon_line(f"{mode}\t{os.path.abspath(path)}", timeout)
    return out if out and out.startswith("[") else None


def img_diff(a, b, timeout=5):
    """两张截图的差异：缩到 96x216 灰度、6x6 一块，块内平均差 >6 灰度算变了，返回变了的块占比（0 到 1）；做不了返回 None。
    光标闪烁、状态栏时钟只动一两块（<1%），页面转场、弹出内容动一大片（实测两个不同页面 15%）。"""
    if "\t" in a or "\t" in b:
        return None
    out = _daemon_line(f"diff\t{os.path.abspath(a)}\t{os.path.abspath(b)}", timeout)
    if out:
        try:
            return float(json.loads(out)["diff"])
        except Exception:
            pass
    bin_ = exe("ocr")
    if not bin_:
        return None
    try:
        return float(subprocess.run([bin_, "--diff", a, b], capture_output=True, text=True, timeout=timeout).stdout.strip())
    except Exception:
        return None


def run(name, *args, timeout=15):
    """相当于原来的 subprocess.run([bin/<name>, *args], capture_output=True, text=True).stdout。没有这个工具抛 ToolMissing。"""
    b = exe(name)
    if name == "ocr" and b:
        r = _ocr_daemon(str(args[0]), str(args[1]) if len(args) > 1 else "accurate", timeout)
        if r is not None:
            return r
    if b:
        return subprocess.run([b, *map(str, args)], capture_output=True, text=True, timeout=timeout).stdout
    if name == "ocr" and IS_WIN and os.path.exists(OCR_PS1):
        return _ocr_win(str(args[0]), timeout)
    if name == "vision":
        if not have("vision"):
            raise ToolMissing(install_hint("vision") + ("；非 macOS 还要 Pillow（pip install Pillow）" if not IS_MAC else ""))
        return _vision_py(str(args[0]), "reds" in args[1:], timeout)
    if name == "ink":
        if not _pillow():
            raise ToolMissing(install_hint("ink"))
        return _ink_py([str(a) for a in args])
    if name == "annotate":
        if not _pillow():
            raise ToolMissing(install_hint("annotate"))
        return _annotate_py([str(a) for a in args])
    raise ToolMissing(install_hint(name))


# ---------------------------------------------------------------- Windows 文字识别
def _ocr_win(path, timeout):
    ps = "powershell.exe"
    r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", OCR_PS1, os.path.abspath(path)],
                       capture_output=True, text=True, encoding="utf-8", timeout=max(timeout, 20))
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out.startswith("["):
        raise ToolMissing(f"Windows OCR 没跑通：{(r.stderr or out)[:200]}。{install_hint('ocr')}")
    return out


# ---------------------------------------------------------------- Pillow 实现
def _open_rgb(path):
    from PIL import Image
    return Image.open(path).convert("RGB")


def _ink_py(a):
    """ink [--red] 图片 x,y,w,h ... → JSON 数组（和 ink.swift 同一算法）。"""
    red = bool(a) and a[0] == "--red"
    if red:
        a = a[1:]
    if len(a) < 2:
        return "[]"
    img = _open_rgb(a[0])
    W, H = img.size
    px = img.load()
    out = []
    for s in a[1:]:
        try:
            p = [int(v) for v in s.split(",")]
        except ValueError:
            p = []
        if len(p) != 4:
            out.append(1)
            continue
        x0, y0, x1, y1 = max(0, p[0] + 2), max(0, p[1] + 2), min(W, p[0] + p[2] - 2), min(H, p[1] + p[3] - 2)
        if x1 <= x0 or y1 <= y0:
            out.append(1)
            continue
        step = max(1, int(((x1 - x0) * (y1 - y0) / 4000.0) ** 0.5))
        pts = [px[x, y] for y in range(y0, y1, step) for x in range(x0, x1, step)]
        if red:
            n = sum(1 for r, g, b in pts if r > 190 and g < 100 and b < 130 and r - g > 110)
            out.append(round(n / max(1, len(pts)), 4))
            continue
        bins = {}
        for r, g, b in pts:
            k = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
            bins[k] = bins.get(k, 0) + 1
        mode = max(bins, key=bins.get)
        mr, mg, mb = ((mode >> 8) & 15) * 16 + 8, ((mode >> 4) & 15) * 16 + 8, (mode & 15) * 16 + 8
        n = sum(1 for r, g, b in pts if max(abs(r - mr), abs(g - mg), abs(b - mb)) > 28)
        out.append(round(n / max(1, len(pts)), 4))
    return "[" + ",".join(str(v) for v in out) + "]"


def _font(size):
    from PIL import ImageFont
    for p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "/System/Library/Fonts/PingFang.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _annotate_py(a):
    """annotate 输入图 规格.json 输出图 [最大宽度]（样式见 annotate.swift：cand 蓝框、chosen 粗红框、tap 绿十字、dim 灰框）。成功返回空串。"""
    from PIL import ImageDraw
    img = _open_rgb(a[0])
    spec = json.load(open(a[1], encoding="utf-8"))
    W, H = img.size
    d = ImageDraw.Draw(img, "RGBA")
    font = _font(max(18, W // 48))

    def label(text, x, y, fg, bg):
        l, t, r, b = d.textbbox((0, 0), text, font=font)
        x = max(0, min(x, W - (r - l) - 6))
        y = max(0, y)
        d.rectangle([x, y, x + (r - l) + 6, y + (b - t) + 6], fill=bg)
        d.text((x + 3 - l, y + 3 - t), text, font=font, fill=fg)
    for s in spec:
        x, y, w, h = (float(s.get(k, 0) or 0) for k in ("x", "y", "w", "h"))
        text, style = s.get("label", ""), s.get("style", "cand")
        if style == "tap":
            r = 36
            d.ellipse([x - r, y - r, x + r, y + r], outline=(0, 204, 51, 255), width=5)
            d.line([x - r - 14, y, x + r + 14, y], fill=(0, 204, 51, 255), width=5)
            d.line([x, y - r - 14, x, y + r + 14], fill=(0, 204, 51, 255), width=5)
            if text:
                label(text, x + r + 8, y - 12, (255, 255, 255, 255), (0, 140, 38, 230))
        elif style == "chosen":
            d.rectangle([x, y, x + w, y + h], outline=(255, 26, 26, 255), width=6)
            if text:
                label(text, x, y - max(18, W // 48) - 6, (255, 255, 255, 255), (217, 0, 0, 235))
        elif style == "dim":
            d.rectangle([x, y, x + w, y + h], outline=(128, 128, 128, 180), width=2)
        else:
            d.rectangle([x, y, x + w, y + h], outline=(26, 115, 255, 230), width=3)
            if text:
                label(text, x + 2, y + 2, (255, 255, 255, 255), (13, 77, 217, 217))
    if len(a) >= 5 and a[4].isdigit() and int(a[4]) < W:
        mw = int(a[4])
        img = img.resize((mw, H * mw // W))
    out = a[2]
    if out.lower().endswith((".jpg", ".jpeg")):
        img.save(out, "JPEG", quality=80)
    else:
        img.save(out, "PNG")
    return ""


def _vision_py(path, reds, timeout):
    """vision 的替代：文字识别（ocr）加两样像素信息（文字框左右 12 像素处的底色 bl/br、两侧头像探测 lv/rv），可选红点扫描。"""
    rows = json.loads(run("ocr", path, "accurate", timeout=timeout))
    out = {"rows": [], "reds": [], "W": 0, "H": 0}
    img = _open_rgb(path)
    W, H = img.size
    px = img.load()
    S = W / 1080.0

    def sc(v):
        return int(round(v * S))

    def at(x, y):
        return px[max(0, min(W - 1, x)), max(0, min(H - 1, y))]

    def hx(c):
        return "%02X%02X%02X" % c

    def non_bg(xa, xb, ya, yb):
        n = tot = 0
        for yy in range(max(0, ya), min(H, yb), 4):
            for xx in range(max(0, xa), min(W, xb), 4):
                c = px[xx, yy]
                if abs(c[0] - 237) > 30 or abs(c[1] - 237) > 30 or abs(c[2] - 237) > 30:
                    n += 1
                tot += 1
        return 0 if tot == 0 else n / tot
    for r in rows:
        cy = r["cy"]
        out["rows"].append(dict(r, bl=hx(at(r["x"] - sc(12), cy)), br=hx(at(r["x"] + r["w"] + sc(12), cy)),
                                lv=non_bg(sc(50), sc(130), cy - sc(40), cy + sc(40)), rv=non_bg(sc(950), sc(1030), cy - sc(40), cy + sc(40))))
    out["W"], out["H"] = W, H
    if reds:
        def is_red(c):
            return c[0] > 215 and c[1] < 120 and c[2] < 120 and c[0] - c[1] > 110
        seen = set()
        for y0 in range(0, H, 2):
            for x0 in range(0, W, 2):
                if (x0, y0) in seen or not is_red(px[x0, y0]):
                    continue
                stack, seen_add = [(x0, y0)], seen.add
                seen_add((x0, y0))
                mnx = mxx = x0
                mny = mxy = y0
                area = 0
                while stack:
                    cx, cy = stack.pop()
                    area += 1
                    mnx, mxx, mny, mxy = min(mnx, cx), max(mxx, cx), min(mny, cy), max(mxy, cy)
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < W and 0 <= ny < H and (nx, ny) not in seen and is_red(px[nx, ny]):
                            seen_add((nx, ny))
                            stack.append((nx, ny))
                if round(60 * S * S) <= area <= round(4000 * S * S):
                    out["reds"].append({"cx": (mnx + mxx) // 2, "cy": (mny + mxy) // 2, "w": mxx - mnx + 1, "h": mxy - mny + 1, "area": area})
    return json.dumps(out, ensure_ascii=False)


# ---------------------------------------------------------------- 图片转换（原来靠 macOS 的 sips）
def convert(src, out, crop=None, max_size=None):
    """src（PNG）→ out：可选裁剪 crop=(x, y, w, h)、长边缩到 max_size、后缀 .jpg 时转 JPEG。macOS 有 sips 就用它（和以前一样），否则用 Pillow。
    都没有返回 False。"""
    import shutil
    if shutil.which("sips"):
        if crop:
            cx, cy, cw, ch = crop
            subprocess.run(["sips", "--cropToHeightWidth", str(ch), str(cw), "--cropOffset", str(cy), str(cx), src], capture_output=True)
        if not out.lower().endswith(".png"):
            cmd = ["sips", "-s", "format", "jpeg", src, "--out", out]
            if max_size:
                cmd[1:1] = ["-Z", str(max_size)]
            subprocess.run(cmd, capture_output=True)
        elif out != src:
            shutil.copyfile(src, out)
        return os.path.exists(out)
    if not _pillow():
        return False
    from PIL import Image
    im = Image.open(src)
    if crop:
        cx, cy, cw, ch = crop
        im = im.crop((cx, cy, cx + cw, cy + ch))
    if max_size and max(im.size) > int(max_size):
        k = int(max_size) / max(im.size)
        im = im.resize((max(1, round(im.size[0] * k)), max(1, round(im.size[1] * k))))
    if out.lower().endswith((".jpg", ".jpeg")):
        im.convert("RGB").save(out, "JPEG", quality=85)
    else:
        im.save(out, "PNG")
    return os.path.exists(out)


# ---------------------------------------------------------------- 照片基础操作（眼镜线「画面」一步：skel/photos.py、skel/photoclean.py）
# 这几个只在没有 sips 的系统上用（macOS 上调用方仍然直接用 sips，结果和以前一字不差）；没有 Pillow 就抛 RuntimeError，和 sips 失败是同一种错，调用方本来就接着。
def _need_pillow():
    if not _pillow():
        raise RuntimeError("需要 Pillow 才能处理照片：pip install Pillow（macOS 上用系统自带的 sips，不需要）")
    from PIL import Image
    return Image


def photo_size(path):
    """图片的 (宽, 高)。"""
    Image = _need_pillow()
    with Image.open(path) as im:
        return im.size


def photo_save_jpeg(src, dst, size=None, quality=80, long_side=None):
    """src → dst（JPEG）：size=(宽, 高) 缩到这个尺寸，或 long_side 把长边缩到这个像素（不放大）；都不给就只转格式。"""
    Image = _need_pillow()
    with Image.open(src) as im:
        im = im.convert("RGB")
        if size:
            im = im.resize((int(size[0]), int(size[1])), Image.Resampling.LANCZOS)
        elif long_side and max(im.size) > long_side:
            k = long_side / max(im.size)
            im = im.resize((max(1, round(im.size[0] * k)), max(1, round(im.size[1] * k))), Image.Resampling.LANCZOS)
        im.save(dst, "JPEG", quality=int(quality))


def photo_gray(path, w, h):
    """缩成 w×h 的灰度，返回行优先、自上而下的二维列表（亮度 0–255，系数 299/587/114，和 sips 路径一致）。"""
    Image = _need_pillow()
    with Image.open(path) as im:
        g = im.convert("L").resize((int(w), int(h)), Image.Resampling.BILINEAR)
        data = list(g.getdata())
    return [data[y * w:(y + 1) * w] for y in range(h)]


if __name__ == "__main__":
    for k, v in status().items():
        print(f"{k:9s} {v}")
