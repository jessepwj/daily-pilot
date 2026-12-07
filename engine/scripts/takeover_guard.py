#!/usr/bin/env python3
"""可选功能：每一轮整理由「整理会话」主导——会话的定时唤醒到点叫醒它，它用本脚本开跑、等跑完，再按 skill 查、修、报告。
缺省不启用：没配 bridge.organizer_session / bridge.claude_send（找不到会话）时，guard 只做保底——这一轮没发布就直接用命令行开跑。
系统定时（daily-pilot full schedule 装的 understand-noon / understand-night）照样按点启动整理；本脚本是在它们前面加一道「会话是不是醒了」的检查。

  python3 takeover_guard.py start --mode night|noon      # 定时唤醒的第一步：写接手记号，开跑（已发布或正在跑就不重复开）
  python3 takeover_guard.py wait  --mode night|noon      # 等这一轮跑完（放后台命令里等，跑完会叫醒会话），打印结果摘要
  python3 takeover_guard.py mark  --mode night|noon      # 只写接手记号（手动接手时用）
  python3 takeover_guard.py guard --mode auto [--dry-run]   # 保底：装在系统定时上，在 night / noon 开跑后的两个时刻各跑一次（--mode auto：12 点前算 night）

guard 做什么（第一个时刻之后一两小时再跑第二个时刻）：
  - 没有接手记号 理解/<日期>/09_takeover_<mode>.json → 会话的定时唤醒没来：用 bridge.claude_send 把消息送进会话叫它开跑；
    会话叫不到（没配、送不到）→ 自己用命令行跑法（--runner cli，不等会话回答）开跑，不让这一天落空，并提醒本人。
    「送到」不等于「接手」：送进去后最多等 TAKEOVER_WAIT 秒看接手记号（或开跑、发布）出现，没出现就当叫不到，照上面保底开跑；
    第二个时刻还没有记号，说明第一次的消息没人接，不再只送消息，直接保底开跑。
  - 有记号、停在等会话回答（方式 B，理解/<日期>/_agent/ 有 state.json 和 pending.json）：第一个时刻不管，
    第二个时刻还停着 → 叫会话赶紧答完；叫不到 → skel/retry_unpublished.py 用命令行从停下的那一步接着跑完。
  - 有记号、还没发布、也没在跑、也不在等回答 → 叫会话来查和重跑；叫不到：第一个时刻提醒本人；第二个时刻（04:37、14:47）改用命令行重跑，
    起 skel/retry_unpublished.py --persist（11-10 起；以前只提醒「请打开会话说一句接手」，14:47 实际没有任何东西去重跑：10-22 起 retry 的 plist 不再自己定时）。
    这个进程不退出，照 schedule.retry 的后续时刻（15:17、15:47 / 05:37、06:37）到点再看，转写没补齐之类预期内的等待不发提醒，最后一个窗口还不行才提醒、写清原因。
  - 已发布或正在跑 → 什么都不做。
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPTS = os.path.dirname(os.path.realpath(__file__))      # 软链进来的也要解开，才找得到仓库里的 scripts/
sys.path.insert(0, SCRIPTS)
import portable  # noqa: E402
import prconfig  # noqa: E402
import run_understand as RU  # noqa: E402

REPO = os.path.dirname(SCRIPTS)
SEND = prconfig.path("bridge.claude_send")                  # claude_send.py 的路径；空 = 没有（叫不到会话，guard 直接保底开跑）
SESSION = str(prconfig.get("bridge.organizer_session") or "")      # 整理会话的名字；空 = 没配
TL_ROOT = RU.TL_ROOT
HEART = {"night": str(prconfig.get("schedule.night.run_at") or "02:07"), "noon": str(prconfig.get("schedule.noon.run_at") or "13:00")}      # 定时唤醒的时刻，只用在消息文字里
TAKEOVER_WAIT = 600                 # 保底消息送进会话后等它接手多久（秒）；送到不等于接手，会话可能卡在别的回合里


def log(msg):
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def und(day, name):
    return os.path.join(TL_ROOT, "理解", day, name)


def mark_path(day, mode):
    return und(day, f"09_takeover_{mode}.json")


def published(day, mode):
    return os.path.exists(und(day, f"07_published_{mode}.json"))


def running(mode):
    f = RU.acquire_lock(mode, write_pid=False)
    if f is None:
        return True
    f.close()
    return False


def write_mark(day, mode, by):
    os.makedirs(os.path.dirname(mark_path(day, mode)), exist_ok=True)
    with open(mark_path(day, mode), "w") as f:
        json.dump({"day": day, "mode": mode, "by": by, "at": dt.datetime.now().isoformat(timespec="seconds")}, f, ensure_ascii=False)


def agent_waiting(day, mode):
    from skel import retry_unpublished as RT
    return RT.agent_waiting(TL_ROOT, day, mode)


def agent_sig(day):
    """方式 B 等回答的进度指纹：_agent 下 state.json、pending.json 的修改时间（会话在答，它们就会变）。"""
    sig = []
    for name in ("state.json", "pending.json"):
        try:
            sig.append(os.stat(und(day, os.path.join("_agent", name))).st_mtime)
        except OSError:
            sig.append(None)
    return tuple(sig)


def taken_over(day, mode, had_mark, waiting, pend0):
    """保底消息送进去以后，会话接手了没有：开跑了、发布了；原来没记号的看记号出现；停在等回答的看答题有进展。"""
    if published(day, mode) or running(mode):
        return True
    if not had_mark:
        return os.path.exists(mark_path(day, mode))
    if waiting:
        return agent_sig(day) != pend0
    return False


def start_cli(mode, day):
    """会话叫不到时的保底开跑：直接起 run_understand.py --runner cli（不等会话回答），输出另存一份 understand_<mode>.takeover.log。"""
    portable.spawn_detached([portable.console_python(), os.path.join(SCRIPTS, "run_understand.py"), "--mode", mode, "--day", day, "--runner", "cli"],
                            log_path=os.path.join(RU.LOG_DIR, f"understand_{mode}.takeover.log"), cwd=REPO)
    return True, ""


def kickstart(mode):
    """开跑这一轮：和系统定时走同一条路，在后台起，不等它跑完。
    定时任务是完整档装的（有 prconfig.full_schedule_marker 的标记）→ full.py run understand-<mode>；
    否则（手工装的 launchd、代码只带了 scripts/）直接起 run_understand.py，和那种定时任务跑的是同一个脚本。"""
    entry = os.path.join(REPO, "full.py")
    via_full = os.path.exists(entry) and os.path.exists(prconfig.full_schedule_marker())
    cmd = ([portable.console_python(), entry, "run", f"understand-{mode}"] if via_full
           else [portable.console_python(), os.path.join(SCRIPTS, "run_understand.py"), "--mode", mode])
    try:
        portable.spawn_detached(cmd, log_path=os.path.join(RU.LOG_DIR, f"understand_{mode}.takeover.log"), cwd=REPO)
    except OSError as e:
        return False, str(e)
    return True, ""


def summary(day, mode):
    lines = []
    pub = und(day, f"07_published_{mode}.json")
    if not os.path.exists(pub) and agent_waiting(day, mode):
        lines.append(f"停在等会话回答（方式 B）：跑 `python3 skel/agent_step.py next --mode {mode}` 看要答哪些")
    if os.path.exists(pub):
        d = json.load(open(pub))
        lines.append(f"已发布 {d.get('published_at', '')}；缺块 {len(d.get('missing_blocks') or [])}；降级步骤 {d.get('degraded_steps') or '无'}；问题 {d.get('problems') or '无'}")
    else:
        lines.append("没发布")
    try:
        deg = json.load(open(und(day, "05_degraded.json")))
        if deg.get("stop"):
            lines.append(f"停下原因：{deg['stop']}")
    except (OSError, ValueError):
        pass
    try:
        rs = [json.loads(x) for x in open(und(day, "runs.jsonl"))]
        last = rs[-1]["run"] if rs else None
        calls = [r for r in rs if r.get("run") == last and r.get("kind") == "call"]
        bad = [f"{r.get('step')}/{r.get('label')}" for r in rs if r.get("run") == last and r.get("ok") is False]
        lines.append(f"本次 run {last}：调用 {len(calls)} 次，${sum(r.get('cost') or 0 for r in calls):.2f}，失败 {bad or '无'}")
    except (OSError, ValueError, KeyError):
        pass
    try:
        with open(os.path.join(RU.LOG_DIR, f"understand_{mode}.log"), encoding="utf-8", errors="replace") as f:
            tail = "".join(f.readlines()[-4:])
    except OSError:
        tail = ""
    lines.append("日志尾：\n" + tail.rstrip())
    return "\n".join(lines)


def send_session(msg):
    if not (SEND and SESSION):
        return False, "没配会话转告（bridge.organizer_session / bridge.claude_send）"
    try:
        r = subprocess.run([sys.executable, SEND, SESSION, msg, "--from", "takeover_guard"], cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:   # 会话被停或卡住时送消息会挂住；超时当叫不到，不能让 guard 崩掉、漏了保底开跑
        return False, "送消息 180 秒超时（会话可能被停了或卡在别的回合里）"
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0 and "发送成功" in out, out[-200:]


def ask_takeover(streak=0):
    """飞书里叫本人的那句。streak = 到这一轮为止连续几轮是保底代跑的（含这一轮）：连着 2 轮以上多半不是偶然卡住，是会话进程已经不在了
    （2026-11-20 07:52 Claude App 退出重启，把 18 个会话全部停掉，之后不会自动恢复；这一条线 11-20 中午到 11-24 共 10 轮保底代跑、没人查，
    本人连收 10 条「请打开会话说一句接手」没动：只说「接手」没讲后果，也没说连了几轮）。把原因、轮数、后果、怎么做一次说清。"""
    if not SESSION:
        return "请看一下这一轮的日志。"
    if streak >= 2:
        return (f"已经连续 {streak} 轮会话没在了，这几轮发布照常，但「查、修、办待办」没人做。多半是 Claude App 退出重启后，会话进程不会自动回来；"
                f"请打开 Claude App，点开「{SESSION}」会话，随便说一个字就行，它会自己补查前面这几轮。")
    return f"请打开「{SESSION}」会话说一句「接手」。"


def prev_round(day, mode):
    """上一轮：noon(D) 的上一轮是 night(D-1)，night(D) 的上一轮是 noon(D)。"""
    if mode == "noon":
        return (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat(), "night"
    return day, "noon"


def guard_streak(day, mode, limit=40):
    """从上一轮往前，连续几轮的接手记号是保底写的（会话当时不在、没人查过）→ [(日期, 轮), ...]，最近的在前；上一轮不是保底的 → []。
    只数连续的：中间有一轮是会话接手的，更早的就不算了（那一轮的会话已经补查过它之前的）。"""
    out = []
    d, m = day, mode
    for _ in range(limit):
        d, m = prev_round(d, m)
        try:
            by = json.load(open(mark_path(d, m))).get("by")
        except (OSError, ValueError):
            break
        if by != "guard":
            break
        out.append((d, m))
    return out


def prev_by_guard(day, mode):
    """上一轮的接手记号是保底写的（会话当时不在、没人查过那一轮）→ (日期, 轮)；不是或读不出 → None。"""
    st = guard_streak(day, mode, limit=1)
    return st[0] if st else None


def cmd_start(day, mode):
    streak = guard_streak(day, mode)
    prev = streak[0] if streak else None
    if prev:                            # 会话进程夜里被停时，唤醒和保底消息都进不去，保底代跑发布后没人查，要等本人打开会话才补
        log(f"注意：上一轮 {prev[0]} {prev[1]} 是保底代跑的（会话当时不在）。还没查过的话，这轮跑着时先按 operations 第 1 节补查那一轮、补报告和收尾复盘")
        if len(streak) > 1:
            log(f"注意：连续 {len(streak)} 轮都是保底代跑的（{streak[-1][0]} {streak[-1][1]} 到 {prev[0]} {prev[1]}）：每一轮都要补查，"
                "另外 `skel/agent_todo.py list` 里这几天积下来的「AI 该做」要逐条对照最新状态（过时的标掉，要的备稿），再汇报")
    write_mark(day, mode, "session")
    if published(day, mode):
        log(f"{day} {mode} 已经发布过，不重复开跑（要重发用 run_understand.py --force）")
        return 0
    if running(mode):
        log(f"{day} {mode} 正在跑，不重复开，直接等")
        return 0
    ok, out = kickstart(mode)
    log(f"已开跑 {mode} 那轮" if ok else f"开跑失败：{out}")
    return 0 if ok else 1


def cmd_wait(day, mode, max_min=180):
    t0 = time.time()
    time.sleep(20)                      # kickstart 后进程要一会儿才拿到锁
    while running(mode) and time.time() - t0 < max_min * 60:
        time.sleep(30)
    log(f"{day} {mode} 等了 {(time.time() - t0) / 60:.0f} 分钟" + ("（到上限还在跑）" if running(mode) else "，已结束"))
    print(summary(day, mode))
    return 0


def cmd_guard(day, mode, dry):
    has_mark = os.path.exists(mark_path(day, mode))
    if published(day, mode) or running(mode):
        log(f"{day} {mode} {'已发布' if published(day, mode) else '正在跑'}，不用管")
        return 0
    late = dt.datetime.now().hour in (4, 14)          # 第二个时刻：04:37、14:47
    waiting = has_mark and agent_waiting(day, mode)
    if waiting and not late:
        log(f"{day} {mode} 停在等会话回答（方式 B），还早，不催")
        return 0
    if waiting:
        msg = (f"【保底叫醒·{mode}】{dt.datetime.now():%H:%M} {day} 这轮还停在等会话回答（方式 B）。请马上 `python3 {SCRIPTS}/skel/agent_step.py next --mode {mode}` 答完、resume；"
               f"赶不上就跑 `python3 {SCRIPTS}/skel/retry_unpublished.py --mode {mode}`，用命令行从停下的那一步接着跑完。在会话里报告。")
    elif not has_mark:
        msg = (f"【保底叫醒·{mode}】{dt.datetime.now():%H:%M} 没看到 {day} 这轮的接手记号，这一轮由保底消息叫醒你（不建心跳，本人 11-12 定）。"
               f"请现在按 skill 主导这一轮：`python3 {SCRIPTS}/takeover_guard.py start --mode {mode}`，"
               f"后台命令跑 `wait --mode {mode}` 等完，查、修、替本人办、在会话里报告；报告里顺带看一眼 `~/.local/state/phone-lab/quick.launchd.log` 和当天 `理解/<日>/quick/` 有没有失败。")
    else:
        msg = (f"【保底叫醒·{mode}】{dt.datetime.now():%H:%M} {day} 这轮已接手但还没发布、也没在跑。请按 skill 查原因、修好重跑"
               f"（重跑：`python3 {SCRIPTS}/skel/retry_unpublished.py --mode {mode}`），在会话里报告。")
    if dry:
        log("dry-run，会发：" + msg)
        return 0
    if late and not has_mark:
        ok, out = False, "第二次保底还没有接手记号，前一次送进会话的消息没人接（会话可能卡在别的回合里），这次不再只送消息"
    else:
        pend0 = agent_sig(day)
        ok, out = send_session(msg)
        if ok:
            deadline = time.time() + TAKEOVER_WAIT
            while time.time() < deadline:
                time.sleep(30)
                if taken_over(day, mode, has_mark, waiting, pend0):
                    log("已送进会话，会话已接手")
                    return 0
            ok, out = False, f"消息送进会话 {TAKEOVER_WAIT // 60} 分钟还没接手（会话可能卡在别的回合里）"
    log(f"会话没接手（{out}）")
    streak_n = len(guard_streak(day, mode)) + (0 if has_mark else 1)          # 连续几轮由保底代跑（含这一轮；这一轮会话已接过手的不算）
    if waiting:
        portable.spawn_detached([portable.console_python(), os.path.join(SCRIPTS, "skel", "retry_unpublished.py"), "--mode", mode, "--day", day], cwd=REPO)
        log("会话叫不到，保底用命令行从停下的那一步接着跑")
        text = f"【个人记录整理】{day} {mode} 这轮停在等会话回答、会话叫不到，已由保底改用命令行接着跑完。" + ask_takeover(streak_n)
    elif not has_mark:
        write_mark(day, mode, "guard")
        ok2, out2 = start_cli(mode, day)
        log("会话叫不到，保底自己用命令行开跑" if ok2 else f"保底开跑也失败：{out2}")
        text = f"【个人记录整理】{day} {mode} 这轮保底消息没叫到会话（会话没在跑或卡住），{'已由保底任务用命令行在后台开跑' if ok2 else '保底开跑也失败了'}。" + ask_takeover(streak_n)
    elif late:
        # 已接手、没发布、没在跑，第二个时刻会话还是叫不到：保底改用命令行重跑，起一个不退出的重跑进程把后面的窗口也守住。
        # 这个时候没发布多半是在等东西（手机在外面、转写没补齐），重跑自己会判断：预期内的等待不吓人，窗口用完还不行才提醒、写清原因。
        portable.spawn_detached([portable.console_python(), os.path.join(SCRIPTS, "skel", "retry_unpublished.py"), "--mode", mode, "--day", day, "--persist"], cwd=REPO)
        log("会话叫不到，保底改用命令行重跑（--persist：不退出，按后面的窗口到点再看）")
        text = (f"【个人记录整理】{day} {mode} 这轮还没发布，会话叫不到，已由保底改用命令行重跑（最迟到 {RU.RETRY_AT[mode][-1]}）。"
                "转写没补齐、手机不在线这类等待不会再提醒，窗口用完还不行才会说清原因。")
    else:
        text = f"【个人记录整理】{day} {mode} 这轮没发布，会话叫不到。" + ask_takeover(streak_n)
    RU.alert(text, f"takeover-{mode}-{day}")
    send_session(f"【保底已接管·{mode}】{dt.datetime.now():%H:%M} {text.replace('【个人记录整理】', '')} 会话空下来后按 skill 查这一轮、在会话里报告。")
    return 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("start", "wait", "mark", "guard"))
    p.add_argument("--mode", choices=("night", "noon", "auto"), required=True, help="auto：12 点前算 night，之后算 noon（系统定时用）")
    p.add_argument("--day", help="不给：night=昨天，noon=今天")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    mode = ("night" if dt.datetime.now().hour < 12 else "noon") if a.mode == "auto" else a.mode
    day = a.day or RU.default_day(mode)
    if a.action == "mark":
        write_mark(day, mode, "session")
        print(mark_path(day, mode))
        return 0
    if a.action == "start":
        return cmd_start(day, mode)
    if a.action == "wait":
        return cmd_wait(day, mode)
    return cmd_guard(day, mode, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
