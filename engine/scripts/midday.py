#!/usr/bin/env python3
"""midday：白天每 2 小时一次的「拉取 → 转写 → 查通话短信 → 重出今天的时间线」（录音不能等到第二天凌晨才处理，
不然白天聊的对话到晚上时间线上还是空的）。

MiniMax 只做转文字，白天不再有任何 MiniMax 理解：不出日报、不让 MiniMax 提炼对话和想法、不写一天概述。理解只在骨架里（understand.py 的 noon、night 两次，claude -p）。
1. capture_pull.py --throttle：3 小时内「完整」拉过就什么都不做；否则增量拉新录音、定位、应用使用（不在 Wi-Fi 也拉，移动数据不设上限）。
   拉取不完整（有文件没拉成，或手机连不上）时 capture_pull 退出码是 3、不更新「上次完整拉完」的时刻，所以下一次定时任务照常重拉，不会被 3 小时节流跳过；
   这一轮拉到了新东西就照常往下转写、重出时间线，没拉到就只记一行原因。看门狗（ts_watchdog.py）发现手机回到直连网络时也会叫起一次 `midday.py --force`。
2. 有新录音拉下来，就用 asr/.venv 转写（只处理这台手机；audio_proc 是增量的，接着上次处理到的位置往下做）。这是这个脚本里唯一调 MiniMax 的地方，也只做转文字。
   上次转写被限流停了（audio_proc 留下熔断记号 asr_limited.json，见 asr_limit.py）的话，这一轮没拉到新录音也再转一次：额度恢复后不用等下一批新录音（拉取 3 小时才一次），
   还限流着就是一次请求、立刻停（退出码 75），不会白耗时间；这种情况只重出今天的时间线，不碰手机（2026-11-10 加）。
3. 拉到了东西：phone_extra.py 查今天的通话、短信、新增照片（以前是日报顺带查的，日报撤了以后在这里查），再重出今天的时间线：
   不调任何模型，通知分类是纯规则，叙述沿用骨架 noon 稿（13:00 以后有），没有就不写概述；对话泳道来自骨架成稿，13:00 以前没有骨架就没有这条泳道。
   不写知识库页、不推飞书，那些由 run_understand.py 的 night 对前一天做一次。
没有拉到东西就什么都不重出，小时任务 collect_hourly.py 照常更新步数和今天的时间线。
用法：PHONE_ID=main python3 scripts/midday.py [--force] [--dry-run]
  --force    不管 3 小时限制，现在就拉
  --dry-run  不拉取、不转写、不连手机，只把今天的时间线重出到 <临时目录>/dpfull-midday-dryrun/（不动正式的事件文件和网页）
同一台手机同时只跑一个 midday（scratch/remote/midday<后缀>.lock）：定时任务和看门狗叫起的撞上时，后到的直接退出，免得起两个转写。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import asr_limit  # noqa: E402

C = PC.need_phone("midday")      # 没配手机就在 import tl 之前干净退出（--dry-run 也一样）
from tl import core  # noqa: E402

VENV_PY = PC.python_for("asr")
force = "--force" in sys.argv
DRY = "--dry-run" in sys.argv
DRY_DIR = os.path.join(PC.tmp_dir(), "dpfull-midday-dryrun")


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def rebuild_today():
    """重出今天的时间线（不调模型）。--dry-run 写到 DRY_DIR，不动正式文件。失败只记日志，不影响拉取和转写的结果。"""
    try:
        from tl import build as tlb, view
        day = dt.date.today().isoformat()
        if DRY:
            os.makedirs(DRY_DIR, exist_ok=True)
            data = tlb.build(day, C["key"], narrate="keep", out_path=os.path.join(DRY_DIR, f"events_{day}.json"))
            path = os.path.join(DRY_DIR, f"{day}.html")
            open(path, "w", encoding="utf-8").write(view.render_day(data))
        else:
            data = tlb.build(day, C["key"], narrate="keep")
            path = view.write(data)
        log(f"今天的时间线已重出（{data['narrated_by']}）：{path}")
    except (Exception, SystemExit) as e:
        log(f"今天的时间线没出来：{type(e).__name__}: {e}")


def transcribe():
    """调 audio_proc 转写。退出码 75 = 转写额度还没恢复（限流，下次再来）：它自己已经提醒过一次、记好熔断记号了，这里只写一行。"""
    r = subprocess.run([VENV_PY, "-W", "ignore", os.path.join(HERE, "audio_proc.py"), "--phone", C["key"]])
    if r.returncode == 75:
        log("转写额度还没恢复（限流，下次再来）")


def read_pull_state(path):
    try:
        v = json.load(open(path, encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def main():
    PC.need_disk()
    if DRY:
        log("试运行：不拉取、不转写、不连手机，只重出时间线")
        rebuild_today()
        return 0
    lock = PC.try_lock(os.path.join(ROOT, "scratch", "remote", f"midday{C['suffix']}.lock"))
    if lock is None:
        log("别的 midday 在跑（拉取或转写还没完），这次不重复起")
        return 0
    base = PC.phone_base(C)
    state = os.path.join(base, ".audio_last_pull.json")
    before = os.path.getmtime(state) if os.path.exists(state) else 0
    args = [sys.executable, os.path.join(HERE, "capture_pull.py")] + ([] if force else ["--throttle"])
    rc = subprocess.run(args, env=dict(os.environ)).returncode
    pulled = (os.path.getmtime(state) if os.path.exists(state) else 0) > before
    st = read_pull_state(state)
    failed = "；".join((st.get("failed") or [])[:3])
    if not pulled and asr_limit.read():      # 上次转写被限流停了：没有新录音也再试一次转写；只重出时间线，不碰手机
        log(f"这一轮没拉新录音，但{asr_limit.describe(asr_limit.read())}：再试一次转写，恢复了就接着转")
        transcribe()
        log("重出今天的时间线…")
        rebuild_today()
        return 0
    if not pulled:
        if rc:
            log(f"拉取没跑完（capture_pull 退出码 {rc}），不处理；这一轮不算「拉过」，下次定时任务会再拉")
        else:
            log("这一轮没拉（3 小时内完整拉过，被节流跳过；或没连 Wi-Fi），不处理")
        return 0
    if rc and not st.get("pulled"):
        log(f"拉取不完整、没拉到新录音（没拉成 {len(st.get('failed') or [])} 件：{failed}），不处理；这一轮不算「拉过」，下次定时任务会再拉")
        return 0
    if rc:
        log(f"拉取不完整：拉到 {st.get('pulled')} 个，没拉成 {len(st.get('failed') or [])} 件（{failed}）；先处理拉到的，没拉成的下次定时任务再拉")
    log("转写新录音…")
    transcribe()
    log("查今天的通话、短信、照片…")
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "phone_extra.py"), dt.date.today().isoformat()], env=dict(os.environ),
                           capture_output=True, text=True, timeout=180)
        log((r.stdout.strip() or r.stderr.strip() or f"退出码 {r.returncode}")[-200:])
    except subprocess.TimeoutExpired:
        log("查通话短信超时，沿用已有的")
    log("重出今天的时间线…")
    rebuild_today()
    return 0


if __name__ == "__main__":
    sys.exit(main())
