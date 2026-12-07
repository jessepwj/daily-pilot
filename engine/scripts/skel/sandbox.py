#!/usr/bin/env python3
"""sandbox：给「看效果、验收、试新改动」建一份隔离拷贝，在里面整套重跑某一天，不动正式产物（2026-10-17 加）。

为什么要它：run_understand.py --dry-run 只管住发布那一步，理解照样往 理解/<日期>/ 写（05_成稿、05b 都会换掉），
所以已经发布过的天不能原地试运行（run_understand 会直接拒绝）。以前要自己拷目录、设四个环境变量、记得跳过哪些步骤，
skill 盲测时子智能体读了七八个文件才拼出来，这里一条命令做完。

  python3 skel/sandbox.py --day 2026-10-16 --mode night [--runner cli|session] [--dir 目录] [--keep-day]

做的事：
  1. 把 盘/时间线/ 拷到 <目录>/时间线/（默认目录 scratch/sandbox-<日期>-<mode>-<时间>/）：
     不带这一天的 理解/<日期>/（否则模型步骤命中旧缓存，就不是「用现在的代码重出」）；night 只带回 01_plan_noon.json
     （正式的夜里会沿用中午切好的块，这样对得上）；--keep-day 整个带上（只想从某一步接着跑时用）。不带 写回/。
  2. 写 <目录>/env.sh：SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT、SKEL_LEDGER、SKEL_DISPATCH_QUEUE 都指向拷贝；
     验收工具的「只记录写入」壳在的话也挂上（写入记到 <目录>/logs/writes.log）。
  3. 打印接下来要跑的命令（不替你跑：一次几美元、几十分钟，跑不跑由你定）。

拷贝里的待办账本、两条线的摘要、人物卡都是现在的版本，不是那天开跑前的：重出过去某一天时条目会有些差别，看结构和要点。
要严格复现得把账本倒推回开跑前。
用完删掉整个目录（里面有从原文整理出来的材料，scratch/ 不入库）。只读正式文件，只写 <目录>。"""
import argparse
import os
import subprocess
import sys
import time

SKEL = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(SKEL)
LAB = os.path.dirname(SCRIPTS)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
DISK = prconfig.path("paths.data_root")
TL = prconfig.path("paths.tl_root")
HARNESS = os.path.join(LAB, "scratch", "acceptance-20261017", "tools", "harness-ro")      # 只记录写入、不拦的壳（sitecustomize.py）
SKIP = "glasses,pull,audio,events,learn"        # 不连手机、不拉不转写（会写手机目录）、不重建事件（用拷贝里那天的）、不学反馈


def main(argv=None):
    ap = argparse.ArgumentParser(description="建一份隔离拷贝整套重跑某一天（不动正式产物），打印要跑的命令")
    ap.add_argument("--day", required=True, help="日期 YYYY-MM-DD")
    ap.add_argument("--mode", required=True, choices=["noon", "night"], help="noon = 到 13 点的中午版；night = 整天版（对外最终的是这个）")
    ap.add_argument("--runner", default="cli", choices=["cli", "session"], help="cli = claude -p 回答（默认）；session = 心跳会话回答（方式 B）")
    ap.add_argument("--dir", help="拷贝放哪（默认 scratch/sandbox-<日期>-<mode>-<时间>/，必须还不存在）")
    ap.add_argument("--keep-day", action="store_true", help="连这一天的 理解/<日期>/ 一起拷（只想从某一步接着跑时用）")
    a = ap.parse_args(argv)
    if not os.path.isdir(TL):
        print(f"✗ 时间线目录不在（{TL} 打不开；数据目录没配对，或外接硬盘没插？）", file=sys.stderr)
        return 2
    d = os.path.abspath(a.dir or os.path.join(LAB, "scratch", f"sandbox-{a.day}-{a.mode}-{time.strftime('%Y%m%d-%H%M')}"))
    if os.path.exists(d):
        print(f"✗ {d} 已经存在，换一个目录（不覆盖别人的拷贝）", file=sys.stderr)
        return 2
    tl2 = os.path.join(d, "时间线")
    os.makedirs(os.path.join(d, "logs"))
    excl = ["--exclude", "/写回/"] + ([] if a.keep_day else ["--exclude", f"/理解/{a.day}/"])
    subprocess.run(["rsync", "-a", *excl, TL + "/", tl2 + "/"], check=True)
    notes = []
    if not a.keep_day:
        noon_plan = os.path.join(TL, "理解", a.day, "01_plan_noon.json")
        if a.mode == "night" and os.path.exists(noon_plan):
            os.makedirs(os.path.join(tl2, "理解", a.day), exist_ok=True)
            subprocess.run(["cp", "-p", noon_plan, os.path.join(tl2, "理解", a.day, "")], check=True)
            notes.append("带上了中午切好的块（01_plan_noon.json），夜里沿用它，和正式的一样")
        elif a.mode == "night":
            notes.append("这天中午没留切好的块（01_plan_noon.json，10-18 起才有），夜里会自己从头切块")
    env = {"SKEL_TL_ROOT": tl2, "SKEL_UNDERSTAND_ROOT": os.path.join(tl2, "理解"),
           "SKEL_LEDGER": os.path.join(tl2, "理解", "_ledger.json"), "SKEL_DISPATCH_QUEUE": os.path.join(tl2, "理解", "_dispatch", "queue.jsonl")}
    if os.path.isdir(HARNESS):
        env.update({"PYTHONPATH": HARNESS, "ACCEPT_RECORD_LOG": os.path.join(d, "logs", "writes.log"), "ACCEPT_REPLAY_ROOT": d})
        notes.append(f"挂了只记录写入的壳：跑完看 {os.path.join(d, 'logs', 'writes.log')}，拷贝以外的写入只该有 state_dir（{prconfig.path('paths.state_dir')}）下的试运行日志")
    with open(os.path.join(d, "env.sh"), "w", encoding="utf-8") as f:
        f.write(f"# sandbox.py {time.strftime('%Y-%m-%d %H:%M')} 建：{a.day} {a.mode}\n")
        for k, v in env.items():
            f.write(f"export {k}='{v}'\n")
    run = (f"python3 run_understand.py --mode {a.mode} --day {a.day} --dry-run --skip {SKIP} --runner {a.runner}")
    print(f"✓ 隔离拷贝建好了：{d}")
    for n in notes:
        print(f"  - {n}")
    print("接下来（一次几美元、几十分钟，放后台跑；产物在拷贝的 理解/<日期>/，发布那步写 07_publish_dryrun/）：")
    print(f"  source '{os.path.join(d, 'env.sh')}' && cd '{SCRIPTS}' && nohup {run} > '{os.path.join(d, 'logs', 'run.log')}' 2>&1 &")
    print(f"  看进度：tail -f {prconfig.path('paths.state_dir')}/understand_{a.mode}.dryrun.log")
    if a.runner == "session":
        print(f"  方式 B：同一个 env.sh 下跑 python3 skel/agent_step.py next --mode {a.mode} --day {a.day} --wait 540（答请求、resume 的循环见 skill 的 runners.md 第 3 节）")
    print(f"  对照正式的：{os.path.join(TL, '理解', a.day)}/（拷贝里的账本和两条线摘要是现在的版本，条数不同是正常的，看结构和要点）")
    print(f"  用完：rm -rf '{d}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
