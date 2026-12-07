#!/usr/bin/env python3
"""glasses_scenes：把一天的眼镜照片按相似度切成场景，挑关键帧并生成缩小的预览图，给后面「看图写摘要」省 token。

  uv run --quiet --with pillow --with numpy python3 scripts/glasses_scenes.py [YYYY-MM-DD]   默认今天
  加 --hist X --low Y   相似判据：颜色直方图相交度 ≥ X（默认 0.70）且低分辨率灰度差 ≤ Y（默认 1.0）；与上一张或本场景首张任一个像就并入
  加 --gap S   相邻两张相隔超过 S 秒算换场景（默认 1200，即 20 分钟）

输入：<数据根>/个人记录/眼镜/原料/<日期>/HHMMSS_mmm.jpg
输出：<数据根>/个人记录/眼镜/摘要/<日期>/scenes.json 与 preview/<原名>.jpg（关键帧，长边 1280）
  scenes.json 每个场景：起止秒、张数、关键帧（首、中、末，最多 3 张）、质量标记（偏暗 dark、模糊 blurry 的占比）。
纯本地计算，不发给任何外部模型。偏暗（挂在口袋、盖住镜头）或模糊的帧单独标记，看图时可以跳过。
"""
import json
import os
import re
import sys

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

BASE = os.path.join(PC.data_root(), prconfig.get("paths.base_dir_name"), "眼镜")


def arg(name, default, cast):
    if name in sys.argv:
        return cast(sys.argv[sys.argv.index(name) + 1])
    return default


HIST = arg("--hist", 0.70, float)    # 颜色直方图相交度不低于它才算像（1 为完全相同）
LOW = arg("--low", 1.0, float)       # 低分辨率灰度图（标准化后）平均差不高于它才算像
GAP = arg("--gap", 1200, int)


def feat(img):
    a = np.asarray(img.convert("RGB"), dtype=np.float32)
    q = (a // 64).astype(int).reshape(-1, 3)
    h = np.bincount(q[:, 0] * 16 + q[:, 1] * 4 + q[:, 2], minlength=64).astype(np.float32)
    h /= h.sum()
    lo = np.asarray(img.convert("L").resize((16, 12), Image.BILINEAR), dtype=np.float32)
    lo = (lo - lo.mean()) / (lo.std() + 1e-6)
    return h, lo


def similar(a, b):
    return float(np.minimum(a["h"], b["h"]).sum()) >= HIST and float(np.abs(a["lo"] - b["lo"]).mean()) <= LOW


def quality(img):
    g = np.asarray(img.convert("L").resize((400, 300), Image.BILINEAR), dtype=np.float32)
    lum = float(g.mean())
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return lum, float(lap.var())


def main():
    days = [a for a in sys.argv[1:] if re.match(r"^\d{4}-\d{2}-\d{2}$", a)]
    import datetime as dt
    day = days[0] if days else dt.date.today().isoformat()
    src = os.path.join(BASE, "原料", day)
    if not os.path.isdir(src):
        print(f"{src} 不存在")
        return 1
    frames = []
    for n in sorted(os.listdir(src)):
        m = re.match(r"^(\d{2})(\d{2})(\d{2})_(\d{3})\.jpe?g$", n, re.I)
        if not m:
            continue
        h, mi, s, ms = (int(x) for x in m.groups())
        img = ImageOps.exif_transpose(Image.open(os.path.join(src, n)))
        small = img.copy()
        small.thumbnail((640, 480))
        lum, lap = quality(small)
        fh, flo = feat(small)
        frames.append({"file": n, "s": h * 3600 + mi * 60 + s + ms / 1000, "h": fh, "lo": flo, "lum": lum, "sharp": lap})
    scenes = []
    for f in frames:
        if scenes:
            last = scenes[-1]
            prev = last["frames"][-1]
            if f["s"] - prev["s"] <= GAP and (similar(f, prev) or similar(f, last["frames"][0])):
                last["frames"].append(f)
                continue
        scenes.append({"frames": [f]})
    out = []
    pv = os.path.join(BASE, "摘要", day, "preview")
    os.makedirs(pv, exist_ok=True)
    for i, sc in enumerate(scenes, 1):
        fr = sc["frames"]
        dark = sum(1 for f in fr if f["lum"] < 25) / len(fr)
        blur = sum(1 for f in fr if f["sharp"] < 40) / len(fr)
        picks = [fr[0]] if len(fr) == 1 else ([fr[0], fr[-1]] if len(fr) == 2 else [fr[0], fr[len(fr) // 2], fr[-1]])
        # 关键帧优先挑清楚的：在候选附近换成同场景里更清楚的一张
        keys = []
        for p in picks:
            idx = fr.index(p)
            lo, hi = max(0, idx - 1), min(len(fr), idx + 2)
            best = max(fr[lo:hi], key=lambda x: x["sharp"])
            if best["file"] not in keys:
                keys.append(best["file"])
        for k in keys:
            dst = os.path.join(pv, k)
            if not os.path.exists(dst):
                im = ImageOps.exif_transpose(Image.open(os.path.join(src, k)))
                im.thumbnail((1280, 1280))
                im.convert("RGB").save(dst, quality=82)
        out.append({"id": i, "s": round(fr[0]["s"], 1), "e": round(fr[-1]["s"], 1), "n": len(fr),
                    "dark_share": round(dark, 2), "blurry_share": round(blur, 2), "key_frames": keys,
                    "files": [f["file"] for f in fr]})
    with open(os.path.join(BASE, "摘要", day, "scenes.json"), "w", encoding="utf-8") as f:
        json.dump({"date": day, "photos": len(frames), "scenes": len(out), "hist": HIST, "low": LOW, "gap_s": GAP, "items": out}, f, ensure_ascii=False, indent=1)
    keyn = sum(len(o["key_frames"]) for o in out)
    print(f"{day}：{len(frames)} 张 → {len(out)} 个场景，关键帧 {keyn} 张（预览在 摘要/{day}/preview/）")
    for o in out:
        print(f"  #{o['id']} {int(o['s'])//3600:02d}:{int(o['s'])%3600//60:02d}–{int(o['e'])//3600:02d}:{int(o['e'])%3600//60:02d} {o['n']}张 暗{o['dark_share']} 糊{o['blurry_share']} 关键{o['key_frames']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
