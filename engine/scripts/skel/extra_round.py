#!/usr/bin/env python3
"""白天加跑一轮：当天想多整理几次时用（比如每隔几个小时整理一次到那一刻）。

  python3 skel/extra_round.py --cutoff 16:00 [--day 2026-10-24] [--dry-run]

做三件事，跑完打印结果摘要（同 takeover_guard.py wait）：
  1 微信线、电脑线按同一截止补交一次（run_line.py --date D --until HH:MM、pcline/run.py day D --until HH:MM，两条一起跑，各最多 20 分钟）。
    补交失败不挡：run_understand 开跑前会看各线交没交，截止前 1 小时以后没交的写进飞书「⚠️」（还是中午那版）。
  2 备份 理解/<日>/ 到 理解/_备份/<日>-<截止>-<时刻>/：已发布的天照理不原地重跑（skill 红线 6），加跑是本人点了头的，照规矩先整个备份。
  3 run_understand.py --mode noon --force --cutoff HH:MM --runner cli：重出到截止为止的整理，飞书标题是「今天整理（到 HH:MM）」（13:00 前的叫「上午整理」）。
     带截止的这一轮整天重新切块（不沿用中午的切法），块边界一变缓存就对不上，块笔记基本要重算，一次的花费和中午那轮差不多
     （2026-11-12 查 10-24 四次加跑：块缓存 0 命中）；同一个 noon 锁，撞上正在跑的那轮就退出（退出码 3）。
     白天想勤一点看新东西，用白天快报（skel/quick.py，只看刚过去这一段、一次一角钱上下），不用它。
  截止早于 13:00：发布后把 07_published_noon.json 改名成 07_published_noon.<HHMM>.json，
  不然 13:00 那轮（takeover_guard start、系统定时、自动重跑）都会当这天中午已经发过、不跑。
  已经发过的版本截止不早于这次要的（比如 16:00 发过了又要 11:00）：不跑，免得拿早的盖掉晚的。
手动跑，或由整理会话的定时唤醒调（只当天的几次），不进系统定时。--dry-run 只打印要跑的命令。
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import run_understand as RU  # noqa: E402
import takeover_guard as G  # noqa: E402

REPO = os.path.dirname(SCRIPTS)


def wechat_script():
    """微信线的 run_line.py：Daily Pilot 仓库里在 <根>/wechat_line，作者的知识库里在 <知识库>/scripts/wechat_line（同 run_tests.py）。
    按真实路径找：定时任务经软链路径启动时，软链的上一级不是知识库。"""
    real = os.path.dirname(os.path.realpath(SCRIPTS))
    for d in (os.path.join(REPO, "wechat_line"), os.path.join(real, "wechat_line"), os.path.join(os.path.dirname(real), "scripts", "wechat_line")):
        if os.path.exists(os.path.join(d, "run_line.py")):
            return os.path.join(d, "run_line.py")
    return os.path.join(REPO, "wechat_line", "run_line.py")


WECHAT = wechat_script()
PCLINE = os.path.join(REPO, "pcline", "run.py")
LINE_TIMEOUT = 20 * 60


def log(msg):
    print(f"{dt.datetime.now():%H:%M:%S} {msg}", flush=True)


def line_cmds(day, cutoff):
    py = sys.executable
    cmds = {"微信": [py, WECHAT, "--date", day, "--until", cutoff], "电脑": [py, PCLINE, "day", day, "--until", cutoff]}
    return {k + "线": v for k, v in cmds.items() if k in RU.enabled_check_lines()}      # 只补交开着的线


def run_lines(day, cutoff):
    procs = {name: subprocess.Popen(cmd, cwd=tempfile.gettempdir(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
             for name, cmd in line_cmds(day, cutoff).items()}
    for name, p in procs.items():
        try:
            out, _ = p.communicate(timeout=LINE_TIMEOUT)
            tail = " / ".join(x.strip() for x in (out or "").strip().splitlines()[-2:])
            log(f"{name}补交：退出码 {p.returncode}；{tail[:300]}")
        except subprocess.TimeoutExpired:
            p.kill()
            log(f"{name}补交超过 {LINE_TIMEOUT // 60} 分钟，停掉，用它上一次交的")


def backup(day, cutoff):
    src = G.und(day, "")
    if not os.path.isdir(src):
        log(f"{src} 还没有，不用备份")
        return None
    dst = os.path.join(RU.TL_ROOT, "理解", "_备份", f"{day}-{cutoff.replace(':', '')}-{dt.datetime.now():%H%M%S}")
    shutil.copytree(src, dst)
    log(f"已备份 {src} → {dst}")
    return dst


def published_cutoff(day):
    """当天 07_published_noon.json 记的截止（HH:MM）；没有、读不出 → None。"""
    try:
        d = json.load(open(G.und(day, "07_published_noon.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return str(d.get("cutoff") or "13:00")


def set_aside(day, cutoff):
    """截止早于 13:00 的加跑发布后，把发布记号改名，让 13:01 那轮照常跑。"""
    src = G.und(day, "07_published_noon.json")
    if cutoff < "13:00" and os.path.exists(src):
        dst = G.und(day, f"07_published_noon.{cutoff.replace(':', '')}.json")
        os.replace(src, dst)
        log(f"截止早于 13:00：发布记号改名成 {os.path.basename(dst)}，13:01 那轮照常跑")


def understand_cmd(day, cutoff):
    return [sys.executable, os.path.join(SCRIPTS, "run_understand.py"), "--mode", "noon", "--day", day, "--force", "--cutoff", cutoff, "--runner", "cli"]


def main(argv=None):
    ap = argparse.ArgumentParser(description="白天加跑一轮（noon 跑法，截止不是 13:00）")
    ap.add_argument("--cutoff", required=True, help="HH:MM，不是 13:00")
    ap.add_argument("--day", help="不给是今天")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"(?:0[6-9]|1\d|2[0-3]):[0-5]\d", a.cutoff) or a.cutoff == "13:00":
        ap.error("--cutoff 写成 HH:MM（06:00 到 23:59），不能是 13:00（那是定时的半天那轮）")
    day = a.day or dt.date.today().isoformat()
    done = published_cutoff(day)
    if done and done >= a.cutoff:
        log(f"{day} 已经发过到 {done} 的版本，不拿到 {a.cutoff} 的盖掉它")
        return 0
    if a.dry_run:
        for name, cmd in line_cmds(day, a.cutoff).items():
            log(f"会跑 {name}：{' '.join(cmd)}")
        log(f"会备份 {G.und(day, '')}；会跑：{' '.join(understand_cmd(day, a.cutoff))}")
        return 0
    log(f"白天加跑 {day} 到 {a.cutoff}：先让微信线、电脑线补交")
    run_lines(day, a.cutoff)
    backup(day, a.cutoff)
    log(f"开跑整理（日志 {os.path.join(RU.LOG_DIR, 'understand_noon.log')}）")
    rc = subprocess.run(understand_cmd(day, a.cutoff), cwd=os.path.dirname(SCRIPTS)).returncode
    log(f"整理退出码 {rc}" + ("（另一个 noon 整理正在跑，这次没跑）" if rc == RU.BUSY_RC else ""))
    print(G.summary(day, "noon"))
    if rc == 0:
        set_aside(day, a.cutoff)
    return rc


if __name__ == "__main__":
    sys.exit(main())
