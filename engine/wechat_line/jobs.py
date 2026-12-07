# -*- coding: utf-8 -*-
"""微信线 · 要装哪些定时任务（给 daily-pilot full schedule / jobs 用的清单，和平台无关）。

时刻读 schedule.lines.wechat（缺省见 wxl_config.SCHED_DEFAULT）；没装微信线（wechat.mode 留空）时 enabled 全是 False，一个都不用装。
每一条：name（任务名）、argv（接在 run_line.py 后面的参数）、at（HH:MM）、enabled、what。
先后关系（和整理起跑 schedule.noon.run_at / schedule.night.run_at 的咬合）：
  中午：am-pre 11:50 → am-final 12:30（交付 12:45 前要齐）→ guard-am 12:46（看门）→ am-retry 13:55（没交齐才补）→ 整理 13:00 起跑
  凌晨：night 00:40（交付 01:45 前要齐）→ night-retry 01:10 / 03:10 / 06:10（没交齐才补）→ guard-night 01:40（看门）→ 整理 02:07 起跑
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wxl_config as wc  # noqa: E402

RUN_LINE = Path(__file__).resolve().parent / "run_line.py"

# (任务名, run_line.py 的参数, schedule.lines.wechat 里的键 [, 列表下标], 做什么)
SPEC = [
    ("am-pre", ["--auto", "am-pre"], "am_pre", None, "上午预跑：导出今天 0 点到现在，转写语音，逐人摘要"),
    ("am-final", ["--auto", "am-final"], "am_final", None, "上午定稿：增量导出，只重做有新消息的人，串联，交付"),
    ("guard-am", ["--auto", "guard-am"], "guard_am", None, "看门：查上午交付在不在，不在就通知本人，不重跑"),
    ("night", ["--auto", "night"], "night", None, "昨天全天：整天导出、转写、增量摘要、串联"),
    ("night-retry", ["--auto", "night-retry"], "night_retry", 0, "昨天没交齐才补跑（交齐了一行日志就退出）"),
    ("night-retry2", ["--auto", "night-retry"], "night_retry", 1, "同上，夜里第二次补跑"),
    ("night-retry3", ["--auto", "night-retry"], "night_retry", 2, "同上，夜里第三次补跑"),
    ("am-retry", ["--auto", "am-retry"], "am_retry", None, "上午没交齐或有会话没摘要出来才补跑，否则一行日志就退出"),
    ("guard-night", ["--auto", "guard-night"], "guard_night", None, "看门：查昨天全天交付在不在"),
]


def jobs() -> list:
    out = []
    for name, argv, key, idx, what in SPEC:
        v = wc.sched(key)
        if idx is not None:   # 补跑时刻是列表：配几个就装几个（只写一个字符串当一个）
            lst = v if isinstance(v, list) else [v]
            v = lst[idx] if idx < len(lst) else None
        if not v:
            continue
        out.append({"name": name, "line": "微信", "argv": list(argv), "at": str(v), "enabled": wc.enabled(), "what": what})
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(jobs(), ensure_ascii=False, indent=1))
