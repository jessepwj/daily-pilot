#!/usr/bin/env python3
"""photo_cadence：眼镜拍照间隔的 Python 侧单一来源。

手机端按 App 源码里 Cfg.java（src 下按文件名找）的 ivl*Sec 默认值和 ShotPolicy 的电量系数决定拍照间隔；
电脑这边凡是要判断「相邻两张照片隔多久算正常 / 算断了」的地方（拍摄段、场景合并、缺口标灰）都从这里取，不各写各的数字。

  最长正常间隔 LONGEST_NORMAL_SEC = 最长基础间隔 × 眼镜电量<40% 的放慢系数 × 整体快慢
                                  = 900 × 1.8 × 1 = 1620 秒（27 分钟，公司没怎么动且眼镜电量低时）
  断开阈值     GAP_SEC            = 最长正常间隔 + 余量 MARGIN_SEC（3 分钟，给闹钟抖动、拍照耗时、眼镜忙重试）= 1800 秒（30 分钟）
  相邻两张隔得比 GAP_SEC 久，才算「中间漏了」；不超过的都是正常间隔。

改手机配置（ivl_*_sec、ivl_scale、batt_slow2_pct 的系数）后，来这里同步表和 IVL_SCALE；
test_photo_cadence.py 会拿 Cfg.java 的默认值对一遍，对不上就报错。
"""

# 基础间隔（秒），键 = Cfg.java 字段名去掉 ivl 和 Sec，首字母小写
BASE_SEC = {
    "work": 900,          # 在公司没怎么动
    "workMove": 600,      # 在公司走动
    "known": 600,         # 其他标记点（医院、眼镜店等）
    "out": 300,           # 户外没怎么动
    "outMove": 120,       # 户外走路
    "outTalk": 120,       # 户外周围有人说话
    "outBoth": 100,       # 户外边走边聊
    "transit": 180,       # 户外在车上
    "unknown": 420,       # 位置不明
    "unknownMove": 180,   # 位置不明但在走
}
BATT_SLOW_FACTOR = 1.3    # 眼镜电量 < battSlowPct(60) 时
BATT_SLOW2_FACTOR = 1.8   # 眼镜电量 < battSlow2Pct(40) 时（ShotPolicy.java：d.factor）
IVL_SCALE = 1.0           # 整体快慢（手机配置 ivl_scale，默认 1；大于 1 更省电）
IVL_MIN_SEC = 90          # 任何情况都不比这更密
MARGIN_SEC = 180          # 余量：闹钟抖动、拍照耗时、眼镜忙时的重试

LONGEST_NORMAL_SEC = int(round(max(BASE_SEC.values()) * BATT_SLOW2_FACTOR * IVL_SCALE))
GAP_SEC = LONGEST_NORMAL_SEC + MARGIN_SEC


def minutes_text(sec):
    """秒数 → 文案里的「30 分钟」（不是整分钟的向上取整）。"""
    return f"{-(-int(sec) // 60)} 分钟"


GAP_TEXT = minutes_text(GAP_SEC)
