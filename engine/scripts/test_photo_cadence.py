#!/usr/bin/env python3
"""test_photo_cadence：photo_cadence.py（拍照间隔表在电脑侧的单一来源）和手机端 Cfg.java / ShotPolicy.java 对得上，
并且电脑侧各处的「断开阈值」都取自它，没人再写死数字。
  cd scripts && python3 test_photo_cadence.py
"""
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PHONE_ID", "main")
import photo_cadence as P  # noqa: E402
import phone_conf  # noqa: E402  下面 PC 是 photoclean 的别名，所以这里不用简称


def find_java(name):
    """Java 包目录会改名，所以在 App 源码目录的 src 下按文件名找；找不到返回 ""。"""
    return next(iter(sorted(glob.glob(os.path.join(phone_conf.app_source_dir(), "src", "**", name), recursive=True))), "")


CFG = find_java("Cfg.java")
POL = find_java("ShotPolicy.java")
FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


if CFG and POL:
    cfg = open(CFG, encoding="utf-8").read()
    java = {m.group(1): int(m.group(2)) for m in re.finditer(r"int\s+ivl([A-Za-z]+)Sec\s*=\s*(\d+)\s*;", cfg)}
    java = {k[0].lower() + k[1:]: v for k, v in java.items()}
    fixed = java.pop("fixed", None)
    mn = java.pop("min", None)
    check("Cfg.java 里读到了拍照间隔默认值", len(java) >= 10 and fixed == 0 and mn is not None, str(java))
    check("基础间隔表和 Cfg.java 的 ivl*Sec 默认值完全一致（手机配置改了要同步 photo_cadence.BASE_SEC）", java == P.BASE_SEC, f"java={java} py={P.BASE_SEC}")
    check("最短间隔和 Cfg.java 的 ivlMinSec 一致", mn == P.IVL_MIN_SEC, f"{mn} vs {P.IVL_MIN_SEC}")
    scale = re.search(r"double\s+ivlScale\s*=\s*([0-9.]+)", cfg)
    check("整体快慢和 Cfg.java 的 ivlScale 默认值一致", scale and float(scale.group(1)) == P.IVL_SCALE, str(scale and scale.group(1)))
    pol = open(POL, encoding="utf-8").read()
    f1 = re.search(r"battSlowPct\)\s*d\.factor\s*=\s*([0-9.]+)", pol)
    f2 = re.search(r"battSlow2Pct\)\s*d\.factor\s*=\s*([0-9.]+)", pol)
    check("电量放慢系数（<60% ×1.3、<40% ×1.8）和 ShotPolicy.java 一致", f1 and f2 and float(f1.group(1)) == P.BATT_SLOW_FACTOR and float(f2.group(1)) == P.BATT_SLOW2_FACTOR, f"{f1 and f1.group(1)} {f2 and f2.group(1)}")
else:
    print(f"[跳过] 和 Cfg.java / ShotPolicy.java 的对照：在 {os.path.join(phone_conf.app_source_dir(), 'src')} 下找不到"
          "（App 源码目录由配置 phone.app_source_dir 指定）；只做下面不依赖 Java 源码的检查")

check("最长正常间隔 = 最长基础间隔 × 电量 <40% 系数 × 整体快慢 = 27 分钟", P.LONGEST_NORMAL_SEC == 900 * 1.8 == 1620, str(P.LONGEST_NORMAL_SEC))
check("断开阈值 = 最长正常间隔 + 余量，且比最长正常间隔长", P.GAP_SEC == P.LONGEST_NORMAL_SEC + P.MARGIN_SEC and P.GAP_SEC > P.LONGEST_NORMAL_SEC, str(P.GAP_SEC))
check("文案「30 分钟」，非整分钟向上取整", P.GAP_TEXT == "30 分钟" and P.minutes_text(1500) == "25 分钟" and P.minutes_text(1501) == "26 分钟")

from skel import photoclean as PC, photos as PH  # noqa: E402
import glasses_pull as GP  # noqa: E402
check("场景合并（photoclean / photos）和拍摄段（glasses_pull）都取 photo_cadence.GAP_SEC，不再各写各的", PC.SCENE_GAP == PH.SCENE_GAP == GP.SPAN_GAP == P.GAP_SEC, f"{PC.SCENE_GAP} {PH.SCENE_GAP} {GP.SPAN_GAP}")
check("最长正常间隔内（27 分钟）的相邻两张不会被判成断开", P.LONGEST_NORMAL_SEC <= PC.SCENE_GAP and P.LONGEST_NORMAL_SEC <= GP.SPAN_GAP)

import app_watch  # noqa: E402
check("app_watch 白天从 07:00 起算，和眼镜拍摄窗口一致", app_watch.DAY_START == 7 * 60 and app_watch.DAY_END == 22 * 60)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
