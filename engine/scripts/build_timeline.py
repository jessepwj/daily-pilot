#!/usr/bin/env python3
"""build_timeline：出某天（或最近几天）的个人时间线，存 <数据根>/个人记录/时间线/events/日期.json 和网页。

  python3 scripts/build_timeline.py                 昨天
  python3 scripts/build_timeline.py 2026-10-13      指定哪天
  python3 scripts/build_timeline.py --days 7        最近 7 天（含今天）重出
  python3 scripts/build_timeline.py --no-html       只出事件文件
  python3 scripts/build_timeline.py --recall        为已出日页生成跨天回看，不重建事件
只读硬盘上已有的数据，不连手机，不调任何模型（2026-10-15 起 MiniMax 只做转文字：通知分类是纯规则，叙述沿用这天已有的骨架叙述，没有就不写概述）。
对话泳道来自骨架成稿（理解/<日期>/05_成稿.json），要先跑过 understand.py 才有。设计见知识库《个人时间线底座》，整理流程和教训见《个人记录整理流程与经验教训》。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tl import build as tlb, core  # noqa: E402
import phone_conf as PC  # noqa: E402


def main():
    if "--recall" in sys.argv:
        if sys.argv[1:] != ["--recall"]:
            sys.exit("--recall 单独使用，不与日期或重建参数混用")
        from tl import view

        view.write_index(enable_recall=True)
        print(os.path.join(core.TL_ROOT, "html", "recall.html"))
        return 0
    dev = PC.need_phone("build_timeline")     # 没配手机：打印「[跳过]」说明，退出码 0
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--days" in sys.argv:
        n = int(sys.argv[sys.argv.index("--days") + 1])
        days = [(dt.date.today() - dt.timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]
    elif args and args[0][:2] == "20":
        days = [args[0]]
    else:
        days = [(dt.date.today() - dt.timedelta(days=1)).isoformat()]
    for d in days:
        data = tlb.build(d, dev["key"], narrate="keep")
        if "--no-html" not in sys.argv:
            try:
                from tl import view
                print(view.write(data))
            except ImportError:
                core.log("视图模块还没有（tl/view.py），只出了事件文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
