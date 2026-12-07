"""test_extra_round：白天加跑（skel/extra_round.py，2026-10-24 加）里不跑模型的那几步。
  cd scripts && python3 -m skel.test_extra_round      （最后一行「全部通过」）
全部在临时目录里（换掉 takeover_guard 的 TL_ROOT），不碰真时间线。
"""
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import extra_round as X  # noqa: E402

FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + ("" if ok else f"：{info}"))
    if not ok:
        FAILED.append(name)


def main():
    tmp = tempfile.mkdtemp(prefix="xr-")
    saved = X.G.TL_ROOT
    try:
        X.G.TL_ROOT = tmp
        day = "2026-10-24"
        os.makedirs(X.G.und(day, ""))
        check("没发过：published_cutoff 是 None", X.published_cutoff(day) is None)
        json.dump({"cutoff": "11:00"}, open(X.G.und(day, "07_published_noon.json"), "w"))
        check("发过 11:00 的：published_cutoff 是 11:00", X.published_cutoff(day) == "11:00")
        X.set_aside(day, "11:00")
        check("截止早于 13:00：发布记号改名成 07_published_noon.1100.json，13:01 那轮看不到记号",
              not os.path.exists(X.G.und(day, "07_published_noon.json")) and os.path.exists(X.G.und(day, "07_published_noon.1100.json")))
        json.dump({"cutoff": "16:00"}, open(X.G.und(day, "07_published_noon.json"), "w"))
        X.set_aside(day, "16:00")
        check("截止晚于 13:00：记号不动", os.path.exists(X.G.und(day, "07_published_noon.json")))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = X.main(["--cutoff", "11:00", "--day", day])
        check("已经发过 16:00 的又要 11:00：不跑（退出码 0，说明为什么）", rc == 0 and "不拿到 11:00 的盖掉它" in buf.getvalue(), buf.getvalue())
        for bad in ("13:00", "25:00", "5:00"):
            try:
                with redirect_stdout(io.StringIO()):
                    X.main(["--cutoff", bad, "--dry-run"])
                ok = False
            except SystemExit as e:
                ok = e.code == 2
            check(f"--cutoff {bad} 不收", ok)
    finally:
        X.G.TL_ROOT = saved
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n全部通过" if not FAILED else f"\n有 {len(FAILED)} 项失败：{FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
