#!/usr/bin/env python3
"""run_understand：理解骨架的定时外壳（launchd 13:00 跑 noon、02:07 跑 night）。

  python3 scripts/run_understand.py --mode noon|night [--day YYYY-MM-DD] [--dry-run] [--force] [--skip pull,audio,events,understand]

  noon   日期 = 今天，截止 13:00
  night  日期 = 昨天，全天

noon 在拉取前先让眼镜照片到位（13:00 前的照片可能还在眼镜里没传）：`PHONE_ID=main python3 scripts/app.py sync`（立即传一次）→ 等 30 秒 → `python3 scripts/glasses_pull.py --force`
（把手机上攒的照片拉到硬盘，生成清单、覆盖、inbox）。失败只记问题（正文里注明「画面可能不全」），不中断；试运行（--dry-run）不做这一步。--skip glasses 可跳过。

顺序：等别的拉取、转写跑完 → capture_pull.py → phone_extra.py（查这天的通话、短信、照片；以前是 04:30 日报顺带查的，日报撤了以后在这里查）→ audio_proc.py（capture_pull、audio_proc 一行不改，原样调用，失败只记问题继续用硬盘上已有的）
→ 刷新当天时间线事件 → understand.py（理解）→ skel/publish.py（重建时间线网页、night 写知识库日页、推飞书）。
失败：提醒本人哪一步失败、为什么停（understand.py 停下时写在 理解/<日期>/05_degraded.json 的 stop）、日志在哪（走 notifier：notify.kind = none | file | lark）。
night 主动停下的文案是「凌晨整理停下了，没发布：原因。后面的步骤没跑。04:37 会自动重跑（之后还有 05:37、06:37…）。」（noon 是 14:47、15:17、15:47）；崩了没有原因的还是「凌晨整理失败：…」。
少数块没理解到、个别步骤降级（understand.py 的降级发布）不算失败：照常发布，缺的时段写进飞书「⚠️」行。
预期内的等待（2026-11-10 加）：understand 因「这天有录音文件没转写成文字」停下（手机在外面没拉回来、转写没跑完、转写额度暂时用尽），后面还有重跑窗口时只写日志（⏳ 预期内的等待，不发提醒），
不发「停下了，没发布」；窗口都用完了才提醒。audio_proc 退出码 75 = 转写限流（额度暂时用尽），不是失败：往问题里写一句「转写额度暂时用尽」，整理照常往下做。
自动重跑（2026-10-17 加，同日改成每次最多三次；10-22 起 plist 不再自己定时，由保底 takeover_guard 在 14:47 / 04:37 起 retry_unpublished.py --persist，到点再看后面的窗口）：skel/retry_unpublished.py --mode night|noon（定时任务 phone-understand-night-retry 04:37、05:37、06:37，-noon-retry 14:47、15:17、15:47，时刻见 schedule.retry）：
该次整理没发布（理解/<日期>/07_published_<mode>.json 不在）、而且没有整理正在跑，才调一次 run_understand.py --retry（失败的提醒由重跑脚本统一发，这里不再发）。同一个 mode 同时只允许一个 run_understand 在跑（<state_dir>/understand_<mode>.lock，flock），
撞上的退出码 3、不发提醒。
开跑前看微信线、电脑线交齐没有（wait_for_lines，--skip lines 跳过）：该日的 覆盖/<日期>.json 和 摘要/<日期>.md 在不在、生成时间是不是在本次截止之后（night：次日 0 点以后；noon：当天 12:00 以后）；
缺了最多等 15 分钟（每分钟看一次），还缺就照跑，把「微信线 / 电脑线 X 点该交的没交到，用的是 Y 时的旧版 / 没有可用的」写进 problems（进飞书「⚠️」行和 07_published 的 problems）。眼镜线不看（不出摘要）。
交到了、但覆盖说明自己写着 status=partial / blocked（比如微信线模型超时只交了规则版）：不等，照跑，problems 里写「微信线交了但不全（partial）：第一条说明」。
不再有「失败退回旧版（MiniMax 整理）」的兜底；MiniMax 只做转文字（audio_proc.py），理解全部由 claude -p 做。
--dry-run：understand 照跑，publish 只写 07_publish_dryrun/，不发飞书、不写知识库、不写标记；失败不发提醒；不学反馈；日志写 understand_<mode>.dryrun.log（不追加正式的 understand_<mode>.log）。
  understand 照跑就是照样改写 理解/<日期>/，所以已经发布过的天（noon 或 night 有一个发布过）不能原地试运行，要设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT 在隔离拷贝里跑，否则退出码 2（2026-10-17 加）。
整套重跑（不动正式产物）要同时设 SKEL_TL_ROOT（拷贝出来的「时间线」目录）和 SKEL_UNDERSTAND_ROOT（它下面的「理解」目录），见 skel/DESIGN.md；pull、audio 这类写手机目录的步骤仍要 --skip。

新功能开关（skel/features.json：edit、learn；命令行 --features edit,learn 临时打开，不改文件；两个都关时和以前完全一样）：
  learn 开着：understand 之前先跑 skel/learn.py --collect（先 collect_answers 从飞书收新回复，再学反馈）。学失败只记日志，不挡后面。--dry-run 时不跑 learn（日志写「试运行不学反馈」）。
             最后跑 skel/dispatch.py：把学反馈排进队列的转告发给别的会话、把到期的 AI 代办交给整理会话（夜里的留到 08:33）；试运行不跑。
  edit 开着：understand.py 多一步综合判断，publish.py 按新格式发；edit 没出结果（失败、过期、核对不合格）publish.py 自己退回旧格式，不算整次失败。

night 发布成功之后（不是 --dry-run）再跑一次 skel/weekly.py --end <那天>：总览页「最近 7 天」，整理的是周日时另存上一周的周报（超时 10 分钟；失败只记日志，不算整次失败，也不发提醒）。
再跑 skel/writeback.py --day <那天>：放出来的决定和待办写回人物页、项目页、本人决策账本（2026-10-17 加；超时 10 分钟，失败只记日志；隔离目录跑、没设 SKEL_WB_VAULT 时不跑）。
再跑 skel/sms_money.py --day <那天> --back 1 --write（2026-10-20 第 8 步加；skel/features.json 的 money_write 开着才跑，缺省关，开了还要配 paths.vault 并建好账户表；只 night、不是 --dry-run、理解没失败；--skip money 可跳过）：
把那天（和前一天，给微信线晚到留第二次机会）的银行、国网、运营商短信和微信转账消息解析成候选行，去重、校验后追加写进钱表 data/money/money.jsonl；money_llm 开着时用途再让 haiku 补（--llm）。
超时 15 分钟；失败只记日志，不算整次失败。退出码 3 = 有问题挡住了写入（校验有 ERROR、表本身有 ERROR…）：发一条飞书提醒，报告在 时间线/写回/钱/<日>.md。隔离目录跑（设了 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）、没设 SKEL_MONEY_DIR 时不跑，免得写进正式的表。

最后跑 skel/ledger_dream.py --day <那天>（2026-11-12 加；开关 ledger_dream 开着才跑，缺省关；只 night、不是 --dry-run、理解没失败；--skip ledger_dream 可跳过）：夜里核对账本，
还挂着的事（含交给 AI 办的、提醒日没到的）对一遍建账之后的记录，按亲口说的话关掉已办、不用办的，记进下一次飞书「账本核对」。超时 25 分钟（模型批过了 15 分钟就不再开新的），失败只记日志，不算整次失败。

两种跑法（2026-10-17 加，skel/run_config.json 里按 noon / night 各配一个，命令行 --runner cli|session 临时覆盖，不改文件；两次都先写 cli）：
  cli      方式 A：understand.py 里每一步模型调用都是 `claude -p`（现在的跑法，什么都不用设）。
  session  方式 B「心跳会话」：只给 understand 子进程的环境加 SKEL_LLM_BACKEND=file（learn、dispatch、weekly 照旧走配置里的后端，不加）。understand.py 跑到要模型回答的那一步，
           把材料和提示词写成请求文件（理解/<日期>/_agent/*.request.md）就退出码 4 停下——这不是失败：不发飞书提醒、不跑 publish，run_understand 返回 4。
           同时在 理解/<日期>/_agent/state.json 记下 {mode, day, dry, problems, features, at}（pending.json 是 understand.py 写的：停在哪一步、哪些请求没回答）。
           开着的会话（Claude Code 之类）读请求、写回答，再用 `python3 skel/agent_step.py resume --mode …`（它调下面的 --agent-resume）接着跑，直到发布。
  --agent-resume  接着上次等模型的那一步跑：要求 _agent/state.json 和 pending.json 都在（不在退出 2）；跳过 glasses、pull（含 extra、app_pull）、audio、lines、events、learn，
           understand 带 --from-step <pending.json 的 step>；problems、dry、开关从 state.json 读回；--runner session 时仍加 SKEL_LLM_BACKEND=file，
           又停下就更新 state.json、返回 4，跑完（退出码 0）照常 publish、dispatch、weekly，发布成功后 _agent/ 改名成 _agent.done-<时间>（留着备查，不删）。
           拿锁、已发布就退出、失败发提醒（--retry 时不发）这些逻辑跟正常跑是同一套。
  --retry（自动重跑兜底）永远按 cli 跑，不看配置、不看 --runner。14:47 等自动重跑发现这天有 _agent/state.json（上次是心跳会话跑法、停在等模型），
           skel/retry_unpublished.py 会改成 `--retry --agent-resume --runner cli`，并给子进程环境加 SKEL_LLM_BACKEND=file、SKEL_AGENT_FALLBACK=claude：
           会话已经答了的直接用，没答的命令行补，从停下的那一步接着跑，不从头拉数据。所以 --runner cli 时脚本自己不加 SKEL_LLM_BACKEND，但外面传进来的原样带给 understand 子进程；
           learn、publish、dispatch、weekly 的子进程里则去掉 file 后端和兜底变量（只有 understand.py 懂得「等回答」，别的脚本遇到 file 后端会当场崩）。

日志：<state_dir>/understand_<mode>.log（试运行是 understand_<mode>.dryrun.log；state_dir 缺省 ~/.local/state/daily-pilot-full，老机器上已有 ~/.local/state/phone-lab 的继续用它）。不写在「文稿」下面：launchd 新任务把日志写在 ~/Documents 下会以 78 退出（见 phone_health --morning 的教训）。
用 python 不用 sh 当外壳：launchd 起的 /bin/sh 没有「文稿」目录的访问权限。
"""
import argparse
import datetime as dt
from portable import fcntl  # 跨平台：Windows 上用 msvcrt 实现同样的 flock
import json
import re
import os
import subprocess
import sys
import time

import notifier
import prconfig
import portable

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
os.environ.setdefault("PHONE_ID", prconfig.get("devices.default"))
import devices  # noqa: E402
VENV_PY = prconfig.tool("asr_python")
LOG_DIR = prconfig.path("paths.state_dir")
DISK = prconfig.path("paths.data_root")
TL_ROOT = prconfig.path("paths.tl_root")       # 和 tl/core.py 同一个口径：SKEL_TL_ROOT 只给整套重跑、测试用，不设就是正式的那份
TITLE = {"noon": "上午整理（到 13:00）", "night": "昨天整理"}
RETRY_AT = {m: [str(t) for t in prconfig.times(f"schedule.retry.{m}")] for m in ("night", "noon")}       # skel/retry_unpublished.py 的定时时刻（schedule.retry.*，缺省 night 04:37、05:37、06:37；noon 14:47、15:17、15:47；2026-10-17 起每次最多三次）
LINE_ROOT = os.path.join(DISK, prconfig.get("paths.base_dir_name"))
CHECK_LINES = ("微信", "电脑")          # 开跑前可能要等的线；眼镜线不出摘要，只看 inbox 和清单，不在这里等。实际等哪几条按配置定，见 enabled_check_lines()
CHECK_LINE_KEY = {"微信": "wechat", "电脑": "pc"}      # 线的中文名 → sched/jobs.py 里的线名（lines.wechat / lines.pc 开关、任务清单都用它）
LINES_WAIT_MIN = 15                      # 缺了最多等这么多分钟（每分钟看一次）
BUSY_RC = 3                              # 同一个 mode 已经有一个在跑：退出码 3，不发提醒
AUDIO_LIMITED_RC = 75                    # audio_proc.py 的 RATE_LIMIT_RC：转写被限流、额度暂时用尽（EX_TEMPFAIL）。不是整理失败
AGENT_WAIT_RC = 4                        # understand.py 停下等心跳会话回答（方式 B）：不是失败，不发提醒、不发布；本脚本也返回 4（和 understand.py 的 AGENT_WAIT_RC 同一个值）
RUN_CONFIG_PATH = os.path.join(SCRIPTS, "skel", "run_config.json")       # {"noon": "cli", "night": "cli"}：哪个 mode 用哪种跑法
RUNNERS = ("cli", "session")
AGENT_DIR_NAME = "_agent"                # 理解/<日期>/_agent/：state.json（本脚本写）、pending.json 和请求回答文件（understand.py、llm.py 写）
TIMEOUT = {"app_sync": 3 * 60, "glasses_pull": 10 * 60, "pull": 45 * 60, "app_pull": 10 * 60, "audio": 120 * 60, "events": 10 * 60, "learn": 15 * 60, "understand": 120 * 60, "publish": 15 * 60, "extra": 5 * 60, "dispatch": 20 * 60, "weekly": 10 * 60, "writeback": 10 * 60, "money": 15 * 60, "ledger_dream": 25 * 60, "kbindex": 3 * 60}

_logf = None
LOG_PATH = ""


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    if _logf:
        _logf.write(line + "\n")
        _logf.flush()


def run(name, cmd, env=None, timeout=None):
    """子进程输出直接进日志文件。返回 (退出码, 说明)；超时杀掉返回 (124, ...)。"""
    log(f"▶ {name}：{' '.join(cmd)}")
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, stdout=_logf, stderr=subprocess.STDOUT, env=env or dict(os.environ), timeout=timeout or TIMEOUT.get(name))
        rc, why = p.returncode, f"退出码 {p.returncode}"
    except subprocess.TimeoutExpired:
        rc, why = 124, f"超时（{(timeout or TIMEOUT.get(name)) // 60} 分钟）被终止"
    except OSError as e:
        rc, why = 127, f"起不来：{type(e).__name__}: {e}"
    if name == "understand" and rc == 4:         # 心跳会话跑法：停下等模型回答，不是失败
        log(f"⏸ {name}：退出码 4（停下等心跳会话回答，不是失败），{time.time() - t0:.0f} 秒")
        return rc, why
    log(f"{'✓' if rc == 0 else '✗'} {name}：{why}，{time.time() - t0:.0f} 秒")
    return rc, why


def alert(text, key):
    """提醒本人（走 notifier：notify.kind = none | file | lark）；发没发出去都只记日志，不影响主流程。"""
    try:
        ok, note = notifier.alert(text, key)
        log(note or ("提醒已发" if ok else "提醒没发出去"))
        return ok
    except Exception as e:  # noqa: BLE001
        log(f"提醒没发出去：{type(e).__name__}: {e}")
        return False


def wait_idle(max_min=60):
    """midday.py（每 2 小时）可能正在拉取或转写；audio_proc、capture_pull 没有互斥锁，同时跑会抢状态文件。等它们跑完（最多 max_min 分钟）。"""
    t0 = time.time()
    while time.time() - t0 < max_min * 60:
        out = [str(pid) for pid, cmd in portable.list_processes() if pid != os.getpid() and ("audio_proc.py" in cmd or "capture_pull.py" in cmd)]      # 跨平台（Windows 没有 pgrep）
        if not out:
            return
        log(f"别的拉取或转写在跑（进程 {','.join(out)}），等 60 秒")
        time.sleep(60)
    log(f"等了 {max_min} 分钟别的拉取、转写还没结束，不等了")


def last_phone_pull():
    """硬盘上这台手机最后一次拉成功的时刻（epoch 秒；录音 .audio_last_pull.json 和 App 数据 .pull-state.json 取晚的），读不到返回 None。"""
    try:
        label = devices.all_devices()[os.environ["PHONE_ID"]]["label"]
    except (OSError, ValueError, KeyError):
        return None
    base, ts = os.path.join(DISK, prconfig.get("paths.base_dir_name"), "手机", label), []
    try:
        ts.append(dt.datetime.fromisoformat(json.load(open(os.path.join(base, ".audio_last_pull.json"), encoding="utf-8"))["last"]).timestamp())
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        ts += [float(f["pulled"]) for f in json.load(open(os.path.join(base, "app", ".pull-state.json"), encoding="utf-8"))["files"].values() if f.get("pulled")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return max(ts) if ts else None


def last_battery():
    """电量日志最后一条读到的电量（%），读不到返回 None。"""
    try:
        with open(os.path.join(ROOT, "scratch", "remote", f"battery_log{'_' + os.environ['PHONE_ID'] if os.environ['PHONE_ID'] != 'test' else ''}.out"), encoding="utf-8") as f:
            for line in reversed(f.readlines()[-400:]):
                v = line.split(",")[1:2]
                if v and v[0].strip().isdigit():
                    return int(v[0])
    except OSError:
        pass
    return None


def pull_fail_problem(day, mode):
    """拉数据失败写给本人的那句。硬盘上的数据比这次要整理到的时刻早一个多小时（每小时有 launchd 在拉，差一小时以内是常态），
    就写明从几点起没拉到、这份只到那时：10-18 手机 16:56 没电关机、重启后连不上，凌晨那次只用到 16:47，飞书只写了「用的是硬盘上已有的」，看不出晚上整段没进来。"""
    end = dt.datetime.strptime(day, "%Y-%m-%d") + (dt.timedelta(hours=13) if mode == "noon" else dt.timedelta(days=1))
    last = last_phone_pull()
    if last is None or end.timestamp() - last < 70 * 60:
        return "从手机拉数据没完全成功，用的是硬盘上已有的"
    t = dt.datetime.fromtimestamp(last)
    bat = last_battery()
    why = f"（最后读到的电量 {bat}%，多半没电关机了）" if bat is not None and bat <= 10 else ""
    return f"手机 {t:%m-%d %H:%M} 以后没连上{why}，之后的录音、定位、通知都没拉到，这份只整理到那时；手机连上后要补跑"


def glasses_prepull(py, problems):
    """noon 的拉取前：让手机上的 App 立即把眼镜照片传一次 → 等 30 秒 → glasses_pull.py --force 拉到硬盘。每一步失败都只记问题、不中断。"""
    env = dict(os.environ, PHONE_ID=os.environ.get("PHONE_ID", "main"))
    bad = []
    rc, why = run("app_sync", [py, os.path.join(SCRIPTS, "app.py"), "sync"], env=env)
    if rc:
        bad.append(f"让 App 立即传一次失败（{why}）")
    log("等 30 秒，让眼镜照片传到手机")
    time.sleep(30)
    rc, why = run("glasses_pull", [py, os.path.join(SCRIPTS, "glasses_pull.py"), "--force"], env=env)
    if rc:
        bad.append(f"拉眼镜照片失败（{why}）")
    if bad:
        log("⚠️ 眼镜照片这次没有全部到位：" + "；".join(bad) + "；用硬盘上已有的")
        problems.append("眼镜照片没有全部拉到（" + "；".join(bad) + "），13:00 前的画面可能不全")


def marker(day, mode):
    return os.path.join(TL_ROOT, "理解", day, f"07_published_{mode}.json")


# ---------------------------------------------------------------- 两种跑法（方式 A 命令行 / 方式 B 心跳会话）
def load_run_config(path=None):
    """skel/run_config.json → dict；读不出来返回空 dict（调用方按 cli 处理）。"""
    try:
        with open(path or RUN_CONFIG_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def pick_runner(mode, override=None, retry=False, path=None):
    """这次用哪种跑法，返回 (runner, 说明)；说明只在有话要说时非空（读不出配置、值不认识）。
    顺序：--retry 永远 cli（自动重跑是兜底，不能再等会话）> 命令行 --runner > run_config.json 里这个 mode 的值 > cli。配置读不出、值不是 cli|session，都退回 cli 并说明（宁可走老路，不能让整理停摆）。"""
    if retry:
        return "cli", ""
    if override:
        return override, ""
    cfg = load_run_config(path)
    v = cfg.get(mode)
    if v in RUNNERS:
        return v, ""
    return "cli", f"{RUN_CONFIG_PATH} 里 {mode} 的值 {v!r} 不是 cli|session（或文件读不出），按 cli 跑" if (cfg or os.path.exists(path or RUN_CONFIG_PATH)) else ""


def und_dir(day):
    """理解/<日期>/：和 understand.py、skel/material.py 同一个口径（SKEL_UNDERSTAND_ROOT 优先，没有就 <TL_ROOT>/理解）。"""
    return os.path.join(os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(TL_ROOT, "理解"), day)


def agent_dir(day):
    return os.path.join(und_dir(day), AGENT_DIR_NAME)


def agent_state_path(day):
    return os.path.join(agent_dir(day), "state.json")


def agent_pending_path(day):
    return os.path.join(agent_dir(day), "pending.json")


def read_agent_files(day, mode):
    """--agent-resume 要的两个文件。返回 (state, pending, 错误说明)；错误说明非空就是不能接着跑（退出 2）。state 里的 mode 要和这次的一致（同一天中午、凌晨共用一个目录）。"""
    sp, pp = agent_state_path(day), agent_pending_path(day)
    miss = [p for p in (sp, pp) if not os.path.exists(p)]
    if miss:
        return None, None, ("没有可以接着跑的状态：" + "、".join(miss) + " 不在。--agent-resume 只用来接「心跳会话跑法停在等模型」的那次整理"
                            "（先 `--runner session` 跑一次，停下后 _agent/ 里才有这两个文件；整理已经发布的话 _agent/ 已改名成 _agent.done-<时间>）")
    try:
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        with open(pp, encoding="utf-8") as f:
            pend = json.load(f)
    except (OSError, ValueError) as e:
        return None, None, f"state.json / pending.json 读不出来：{type(e).__name__}: {e}"
    if not isinstance(st, dict) or not isinstance(pend, dict) or not pend.get("step"):
        return None, None, f"state.json / pending.json 格式不对（要有 pending.json 的 step）：{sp}、{pp}"
    if st.get("mode") != mode:
        return None, None, f"{sp} 记的是 {st.get('mode')} 的整理，和这次的 --mode {mode} 不是同一个"
    return st, pend, ""


def write_agent_state(day, mode, dry, problems, feats, runner):
    """understand 返回 4（等心跳会话回答）时留给 --agent-resume 的状态：{mode, day, dry, problems, features, runner, at}。先写临时文件再改名。"""
    p = agent_state_path(day)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    doc = {"mode": mode, "day": day, "dry": bool(dry), "problems": list(problems), "features": dict(feats), "runner": runner, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:                                 # probe_asof：第一次停下等模型的时刻，之后每次 resume 沿用（见 understand_env）
        doc["probe_asof"] = json.load(open(p, encoding="utf-8")).get("probe_asof") or doc["at"]
    except (OSError, ValueError):
        doc["probe_asof"] = doc["at"]
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return p


def archive_agent_dir(day):
    """发布成功后把 _agent/ 改名成 _agent.done-<时间>（留着备查，不删）。返回新路径；没有 _agent/ 返回空串。"""
    src = agent_dir(day)
    if not os.path.isdir(src):
        return ""
    dst = f"{src}.done-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        os.rename(src, dst)
    except OSError as e:
        log(f"⚠️ {src} 没改名成功（{type(e).__name__}: {e}），留着不动；有 state.json 时自动重跑会误以为还在等模型，需要手动改名")
        return ""
    return dst


def understand_env(runner, probe_asof=""):
    """起 understand 子进程的环境。cli：返回 None，run() 用原样的 dict(os.environ)，跟以前一字不差——外面传进来的 SKEL_LLM_BACKEND、SKEL_AGENT_FALLBACK（14:47 自动重跑用）原样带给它，不加也不删；
    session：在原环境上加 SKEL_LLM_BACKEND=file。
    probe_asof（--agent-resume 时从 state.json 读）：外面没设 JUDGE_PROBE_ASOF 就设成它，研判那步读会话记录截到第一次停下的时刻。
    不截的话每次 resume 重建提示词时会话记录（包括正在答题的这个会话自己）又长了，请求指纹变了，答过的被重问（10-22 中午 judge 连出 3 个请求）。"""
    env = dict(os.environ, SKEL_LLM_BACKEND="file") if runner == "session" else None
    if probe_asof and not os.environ.get("JUDGE_PROBE_ASOF"):
        env = dict(env if env is not None else os.environ, JUDGE_PROBE_ASOF=probe_asof)
    return env


def other_env():
    """learn、publish、dispatch、weekly 子进程的环境：这几个脚本不懂得「等回答」（只有 understand.py 懂），遇到 file 后端会当场崩，所以去掉 file 后端和兜底变量（SKEL_LLM_BACKEND=claude|codex 是有意的，保留）。
    没有要去掉的返回 None（run() 用原样的 dict(os.environ)，方式 A 跟以前一字不差）。"""
    drop = [k for k, bad in (("SKEL_AGENT_FALLBACK", True), ("SKEL_LLM_BACKEND", os.environ.get("SKEL_LLM_BACKEND") == "file")) if bad and k in os.environ]
    return {k: v for k, v in os.environ.items() if k not in drop} if drop else None


def acquire_lock(mode, lock_dir=None, write_pid=True):
    """同一个 mode 同时只跑一个（flock，进程死了系统自动放）。返回打开的文件对象（要一直拿着直到退出）；有别的在跑返回 None。
    自动重跑（retry_unpublished.py）、launchd 的补跑（电脑休眠错过的整理醒来后补触发）、整理会话手动跑，撞在一起时只让一个跑。"""
    d = lock_dir or LOG_DIR
    os.makedirs(d, exist_ok=True)
    f = open(os.path.join(d, f"understand_{mode}.lock"), "a+", encoding="utf-8")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    if write_pid:        # 锁文件里写持有者的 pid 和时间，方便人看；只是探测（retry_unpublished 看有没有在跑）时不写
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.flush()
    return f


def default_day(mode, today=None):
    return ((today or dt.date.today()) - dt.timedelta(days=1 if mode == "night" else 0)).isoformat()


def _now():
    return dt.datetime.now()


def retry_times_left(mode, now=None):
    """今天还没到的自动重跑时刻（RETRY_AT[mode] 里晚于 now 的，按时间排）。"""
    hm = (now or _now()).strftime("%H:%M")
    return [t for t in RETRY_AT[mode] if t > hm]


def retry_slot(mode, now=None):
    """现在这次自动重跑对应哪个时刻：不晚于 now 的最后一个（launchd 可能晚几秒到几分钟才起）；都还没到就是第一个。"""
    hm = (now or _now()).strftime("%H:%M")
    return ([t for t in RETRY_AT[mode] if t <= hm] or RETRY_AT[mode][:1])[-1]


def retry_note(mode, now=None, day=None):
    """失败提醒里说下一次自动重跑的那句。还有没到的重跑时刻：「04:37 会自动重跑（之后还有 05:37、06:37 两次机会）」，只剩一个：「06:37 会自动重跑（这是最后一次）」；
    已经都过了（手动跑的、跑得很晚的）、或者这次跑的不是自动重跑会去看的那一天（手动指定了别的日期）：不许诺。"""
    times = RETRY_AT[mode]
    now = now or _now()
    if day and day != default_day(mode, now.date()):
        return f"这次是手动指定的日期（{day}），{times[0]} 起的自动重跑只看{'昨天' if mode == 'night' else '今天'}，不会重跑它，需要手动重跑"
    left = retry_times_left(mode, now)
    if not left:
        return f"今天的自动重跑（{'、'.join(times)}）都过了，不会再自动重跑，需要手动重跑"
    if len(left) == 1:
        return f"{left[0]} 会自动重跑（这是最后一次）"
    return f"{left[0]} 会自动重跑（之后还有 {'、'.join(left[1:])}，最多再试 {len(left)} 次）"


def _read_stop(day, tl_root=None, since=None):
    """理解/<日期>/05_degraded.json 里的 stop（understand.py 停下时写的）；没有、读不出、太旧都返回空 dict。
    since（时间戳）给了就只认这个时刻之后写的：understand.py 一开跑就重写这个文件（清掉旧的 stop），所以文件比 since 旧说明这次它根本没跑起来，旧原因不能算这次的。"""
    path = os.path.join(tl_root or TL_ROOT, "理解", day, "05_degraded.json")
    try:
        if since and os.path.getmtime(path) < since - 5:        # 减 5 秒：硬盘文件系统的修改时间可能只有 2 秒精度；旧文件至少隔了好几分钟，不会被误认
            return {}
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    st = d.get("stop") if isinstance(d, dict) else None
    return st if isinstance(st, dict) else {}


def stop_reason(day, tl_root=None, since=None):
    """understand.py 停下时写的原因（stop.why，一句人话）；没有返回空串。规则见 _read_stop。"""
    return str(_read_stop(day, tl_root, since).get("why") or "")


def stop_next(day, tl_root=None, since=None):
    """understand.py 停下时留的「下一步」命令（stop.next，给接手的 AI 看，只进日志、不进推送）；没有返回空串。"""
    return str(_read_stop(day, tl_root, since).get("next") or "")


def stop_waiting(day, tl_root=None, since=None):
    """understand.py 是不是因为「在等东西」停的（stop.wait，目前只有 transcribe = 这天有录音还没转写成文字）：这是预期内的等待，不是故障，不该发失败提醒。"""
    return str(_read_stop(day, tl_root, since).get("wait") or "")


# ---------------------------------------------------------------- 开跑前看微信线、电脑线交齐没有
def line_deadline(mode, day, cutoff=None):
    """这次整理要的东西，线上应该在这个时刻之后交：night = 次日 0 点（整天），noon = 当天 12:00（微信 12:30、电脑 12:28 交）。
    noon 截止不是 13:00（--cutoff，白天加跑）：截止前 1 小时，各线要先按同一截止补交一次，没补就是旧版，写进 problems。"""
    d = dt.date.fromisoformat(day)
    if mode == "night":
        return dt.datetime.combine(d + dt.timedelta(days=1), dt.time(0, 0))
    due = dt.datetime.combine(d, dt.time(12, 0))
    if cutoff and cutoff != "13:00":
        due = dt.datetime.combine(d, dt.time.fromisoformat(cutoff)) - dt.timedelta(hours=1)
    return due


def _local_naive(iso):
    t = dt.datetime.fromisoformat(iso)
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def line_status(line, day, deadline, root=None):
    """一条线该日交付物的状态：覆盖/<日期>.json（里面的 generated_at）和 摘要/<日期>.md（文件修改时间）在不在、是不是 deadline 之后生成的。
    返回 {line, ok, nothing（两样都没有）, missing[缺的], stale_at（旧版的生成时间，MM-DD HH:MM）}。"""
    root = root or LINE_ROOT
    cov, summ = os.path.join(root, line, "覆盖", f"{day}.json"), os.path.join(root, line, "摘要", f"{day}.md")
    missing, gens = [], []
    gen_cov, partial = None, ""
    if os.path.exists(cov):
        try:
            with open(cov, encoding="utf-8") as f:
                g = json.load(f).get("generated_at")
            gen_cov = _local_naive(g) if g else dt.datetime.fromtimestamp(os.path.getmtime(cov))
        except (OSError, ValueError, AttributeError):
            gen_cov = dt.datetime.fromtimestamp(os.path.getmtime(cov)) if os.path.exists(cov) else None
        if gen_cov:
            gens.append(gen_cov)
        try:
            with open(cov, encoding="utf-8") as f:
                cd = json.load(f)
            if str(cd.get("status") or "") in ("partial", "blocked"):
                why = [str(x) for x in (cd.get("errors") or []) + (cd.get("notes") or []) + (cd.get("gaps") or []) if x][:1]
                partial = f"{cd['status']}" + (f"：{why[0][:80]}" if why else "")
        except (OSError, ValueError, AttributeError, TypeError):
            pass
    else:
        missing.append("覆盖说明")
    gen_sum = None
    if os.path.exists(summ) and os.path.getsize(summ) > 0:
        gen_sum = dt.datetime.fromtimestamp(os.path.getmtime(summ))
        gens.append(gen_sum)
    else:
        missing.append("摘要")
    stale = [g for g in gens if g < deadline]
    shown = gen_cov or gen_sum
    return {"line": line, "ok": not missing and not stale, "nothing": len(missing) == 2,
            "missing": missing, "stale_at": shown.strftime("%m-%d %H:%M") if (stale and shown) else "", "partial": partial}


def line_problem(st, mode, day, cutoff=None):
    due = f"{(dt.date.fromisoformat(day) + dt.timedelta(days=1)).strftime('%m-%d')} 0 点" if mode == "night" else f"{day[5:]} {line_deadline(mode, day, cutoff).hour} 点"
    head = f"{st['line']}线 {due}该交的没交到"
    if st["nothing"]:
        return head + "，没有可用的（摘要和覆盖说明都不在）"
    bits = (["缺" + "、".join(st["missing"])] if st["missing"] else []) + ([f"用的是 {st['stale_at']} 时的旧版"] if st["stale_at"] else [])
    return head + "，" + "；".join(bits)


def enabled_check_lines():
    """开跑前要等的线：配置里开着、并且在这个系统上真有任务给它交材料的（sched/jobs.py 的任务清单说了算）。没开的线不等、不报缺交——
    只装电脑线的人不等微信线，只装手机线的人谁也不等。任务清单读不出来时保守地都看（宁可多等，不漏掉缺交）。"""
    try:
        from sched import jobs as J
        on = {s.job.line for s in J.job_states(prconfig.config(), portable.platform_name()) if s.enabled}
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ 读不出哪些线开着（{type(e).__name__}: {e}），微信线、电脑线都按开着看")
        return CHECK_LINES
    return tuple(l for l in CHECK_LINES if CHECK_LINE_KEY[l] in on)


def wait_for_lines(mode, day, dry=False, root=None, now_fn=None, sleep=None, max_min=None, lines=None, cutoff=None):
    """开着的微信线、电脑线交齐没有（哪几条见 enabled_check_lines，lines 可显式给）。缺了每分钟看一次，最多等 max_min 分钟（默认 15）；还缺就照跑，返回要写进 problems 的话。
    还没到该交的时刻（手动提前跑）不等不报；试运行（dry）看一眼，不等。"""
    now_fn, sleep = now_fn or dt.datetime.now, sleep or time.sleep
    max_min = LINES_WAIT_MIN if max_min is None else max_min
    lines = enabled_check_lines() if lines is None else tuple(lines)
    if not lines:
        log("微信线、电脑线都没开，不用等它们交材料")
        return []
    names = "、".join(l + "线" for l in lines)
    deadline = line_deadline(mode, day, cutoff)
    if now_fn() < deadline:
        log(f"{names}该交的时刻是 {deadline:%m-%d %H:%M}，现在还没到，不等")
        return []
    waited = 0
    while True:
        sts = [line_status(l, day, deadline, root) for l in lines]
        bad = [st for st in sts if not st["ok"]]
        part = [f"{st['line']}线交了但不全（{st['partial']}）" for st in sts if st["ok"] and st.get("partial")]
        for pr in part:
            log("⚠️ " + pr)
        if not bad:
            log(f"{names}该交的都已交齐" + (f"（等了 {waited} 分钟）" if waited else "") + ("，但有交了不全的" if part else ""))
            return part
        if dry or waited >= max_min:
            break
        log("还没交齐：" + "；".join(line_problem(st, mode, day, cutoff) for st in bad) + f"；等 60 秒（已等 {waited} 分钟，最多等 {max_min} 分钟）")
        sleep(60)
        waited += 1
    probs = [line_problem(st, mode, day, cutoff) for st in bad]
    for pr in probs:
        log("⚠️ " + pr + ("（试运行不等）" if dry else f"（等了 {waited} 分钟没等到，照跑）"))
    return probs + part


def main():
    global _logf, LOG_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["noon", "night"], required=True)
    ap.add_argument("--day", help="日期（不给：noon=今天，night=昨天）")
    ap.add_argument("--dry-run", action="store_true", help="试运行：只是不发布、不推送、不写知识库、不学反馈——前面的拉取、转写、理解（understand.py）照常做，会真调模型、会花钱。想只看会执行什么、不花钱：daily-pilot full run --dry-run <任务>")
    ap.add_argument("--force", action="store_true", help="已经发布过也重跑重发")
    ap.add_argument("--cutoff", help="只给 noon：截止时刻 HH:MM，不给是 13:00。白天想多整理几次时用（配 --force，先让微信线、电脑线按同一截止补交一次；现成的做法是 skel/extra_round.py）")
    ap.add_argument("--problem", action="append", help="写进飞书「⚠️」行的话，可给多次（手动 --force 补跑时说明为什么重发、补了什么）")
    ap.add_argument("--retry", action="store_true", help="由 skel/retry_unpublished.py 调用的自动重跑：失败的飞书提醒由它统一发，这里不发")
    ap.add_argument("--skip", default="", help="测试用：跳过这些步骤（逗号分隔：glasses pull audio lines events learn understand weekly writeback money ledger_dream kbindex）")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔：edit,learn），不改文件")
    ap.add_argument("--runner", choices=RUNNERS, help="临时指定跑法，不改 skel/run_config.json：cli = 命令行 claude -p（方式 A）；session = 心跳会话回答模型那一步（方式 B）。--retry 时无视，永远 cli")
    ap.add_argument("--agent-resume", action="store_true", help="接着上次心跳会话跑法停在「等模型」的那一步（要 理解/<日期>/_agent/ 里的 state.json 和 pending.json）：不重新拉数据，understand 从停下的那一步跑")
    a = ap.parse_args()
    if a.cutoff and (a.mode != "noon" or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", a.cutoff)):
        ap.error("--cutoff 只给 noon，写成 HH:MM（比如 16:00）")
    sys.path.insert(0, SCRIPTS)
    from skel import features
    features.set_cli(a.features)         # 写进环境变量，下面起的子进程（learn、understand、publish）都继承
    feats = features.load()
    skip = {x.strip() for x in a.skip.split(",") if x.strip()}
    mode, dry = a.mode, a.dry_run
    day = a.day or default_day(mode)
    resume, st, pend = a.agent_resume, None, None
    if resume:         # 接着跑：先读上次留下的状态（不在就报错退出 2，不动任何东西）；试运行与否、问题清单、开关都跟着上次走
        st, pend, err = read_agent_files(day, mode)
        if err:
            print(f"✗ --agent-resume 不能用：{err}", file=sys.stderr, flush=True)
            return 2
        if dry and not st.get("dry"):
            print(f"✗ --agent-resume 不能用：{agent_state_path(day)} 记的是正式跑，不能加 --dry-run 去接它（会把正式的等模型状态当试运行用）", file=sys.stderr, flush=True)
            return 2
        dry = bool(st.get("dry"))
        extra_feats = [n for n in features.NAMES if (st.get("features") or {}).get(n) and not feats[n]]
        if extra_feats:       # 上次是用 --features 临时打开的开关：这次也要开，不然前后两半的整理不是同一套
            features.set_cli(",".join(extra_feats))
            feats = features.load()
    runner, runner_note = pick_runner(mode, a.runner, a.retry)
    os.makedirs(LOG_DIR, exist_ok=True)
    # 试运行写 understand_<mode>.dryrun.log，不往正式的 understand_<mode>.log 里追加（2026-10-17 验收：三次试运行夹进了正式日志）
    LOG_PATH = os.path.join(LOG_DIR, f"understand_{mode}.dryrun.log" if dry else f"understand_{mode}.log")
    _logf = open(LOG_PATH, "a", encoding="utf-8")
    if dry and not resume:
        log("试运行：只管住发布、推送和写回；理解（understand.py）照常调模型，会花钱")
    log(f"===== 开始 {mode} 整理 {day}{'（试运行）' if dry else ''}{'（自动重跑）' if a.retry else ''}{'（心跳会话跑法）' if runner == 'session' else ''}"
        f"{'（接着上次等模型的那一步：' + pend['step'] + '）' if resume else ''}，pid {os.getpid()}；开关 {feats} =====")
    if runner_note:
        log(f"⚠️ {runner_note}")
    if runner == "session" and dry and not resume:       # 试运行也能用 session，但同一天的 _agent/ 只有一份：别盖掉正式跑留下的等模型状态（要试就用 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT 换隔离目录）
        old = {}
        try:
            old = json.load(open(agent_state_path(day), encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if isinstance(old, dict) and old and not old.get("dry"):
            print(f"✗ {agent_state_path(day)} 是正式跑留下的等模型状态，试运行不能用同一个 _agent/；试运行请设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT 换成隔离目录", file=sys.stderr, flush=True)
            log("✗ 试运行 + session 撞上正式跑留下的 _agent/ 状态，退出")
            return 2
    lock = None
    if not dry:       # 试运行（只读测试）不拿锁；正式跑同一个 mode 同时只一个
        lock = acquire_lock(mode)
        if lock is None:
            log(f"另一个 {mode} 整理正在跑（锁 {LOG_DIR}/understand_{mode}.lock 被占用），这次退出，不重复跑")
            return BUSY_RC
    cut = a.cutoff or "13:00"
    title = f"{day} {TITLE[mode]}" if mode == "night" or cut <= "13:00" else f"{day} 今天整理（到 {cut}）"
    py = sys.executable
    problems = list(a.problem or [])
    if resume:         # 接着跑：拉数据、转写、等线、刷新事件、学反馈都是上次已经做过的，不重做（understand 从停下的那一步往后，读已有文件）
        skip |= {"glasses", "pull", "audio", "lines", "events", "learn"}       # "pull" 同时管 capture_pull、phone_extra、app_pull 三个
        problems = list(st.get("problems") or [])
        log(f"接着上次等模型的那一步：跳过拉数据、转写、刷新事件、学反馈；问题清单沿用上次的 {len(problems)} 条；understand 从 {pend['step']} 起")

    def fail(step, why):
        """记下失败；返回失败说明，由调用方发飞书提醒。"""
        msg = f"{step}：{why}"
        log(f"✗✗ {title} 失败，{msg}")
        return msg

    problem = prconfig.disk_problem(DISK, create=True)         # /Volumes/ 下的数据目录要求是挂载点；普通目录存在就行（第一次运行建出来）
    if problem:
        msg = fail("数据目录", problem)
        if not dry:
            alert(f"【个人记录整理】{title} 没跑：{msg}。日志：{LOG_PATH}", f"understand-disk-{mode}-{day}")
        return 2
    if not (devices.configured() and (prconfig.get("lines.phone") or prconfig.get("lines.app"))):   # 没配手机：手机那条线画灰，不去拉、不去转写，也不当成问题
        skip |= {"glasses", "pull", "audio"}
        log("没配手机（或 lines.phone / lines.app 都关着）：跳过拉取、转写、眼镜")
    if os.path.exists(marker(day, mode)) and not a.force and not dry:
        log(f"{marker(day, mode)} 已存在，这次已经发布过，退出")
        return 0
    if dry and not resume and not (os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT")) and any(os.path.exists(marker(day, m)) for m in ("noon", "night")):
        # 试运行只管住发布那一步，理解照样往 理解/<日期>/ 写（05_成稿、05b 都会换掉）：发布过的天原地试运行会改掉网页显示的内容和明晚要读的「前几天结论」（2026-10-17 skill 盲测查出）
        msg = (f"{day} 已经发布过，不能原地试运行：试运行只管住发布，理解照样会改写 {os.path.join(TL_ROOT, '理解', day)}/ 里的成稿和综合判断。"
               "看效果请在隔离拷贝里跑（设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT，见 skel/DESIGN.md「整套重跑」）；真要重出用 --force，先备份那天的目录")
        print("✗ " + msg, file=sys.stderr, flush=True)
        log("✗ " + msg)
        return 2

    if mode == "noon" and not dry and "glasses" not in skip:
        glasses_prepull(py, problems)
    if "pull" not in skip:
        wait_idle()
        rc, why = run("pull", [py, os.path.join(SCRIPTS, "capture_pull.py")])
        if rc:
            problems.append(pull_fail_problem(day, mode))
        rc, why = run("extra", [py, os.path.join(SCRIPTS, "phone_extra.py"), day], env=dict(os.environ, PHONE_ID=os.environ.get("PHONE_ID", "main")))   # 手机不在线它自己退出，不会拿空结果盖掉已有的
        if rc:
            log(f"⚠️ 通话短信没查成（{why}），用硬盘上已有的")
        # 手机上自写 App 的定位和通知（2026-10-15 起是主来源，老的 GPSLogger / 通知栏采集会关）：每小时有 launchd 在拉，这里再拉一次，中午那次不至于差到一小时
        if not dry:
            rc, why = run("app_pull", [py, os.path.join(SCRIPTS, "app_pull.py")], env=dict(os.environ, PHONE_ID=os.environ.get("PHONE_ID", "main")))
            if rc:
                log(f"⚠️ App 数据没拉成（{why}），用硬盘上已有的（最多差一个小时）")
    if "audio" not in skip:
        wait_idle(10)
        rc, why = run("audio", [VENV_PY, "-W", "ignore", os.path.join(SCRIPTS, "audio_proc.py"), "--phone", os.environ["PHONE_ID"]])
        if rc == AUDIO_LIMITED_RC:      # 转写额度暂时用尽：不是整理失败，audio_proc 已经提醒过一次；额度恢复后会自动接着转，这份整理里没转的时段会缺内容
            log("⚠️ 转写额度暂时用尽（audio_proc 限流熔断），没转的录音先缺着；这不算整理失败")
            problems.append("转写额度暂时用尽（MiniMax 限流），部分录音还没转成文字，这份整理里相应时段可能缺内容；额度恢复后会自动接着转，到时要补跑一次整理")
        elif rc:
            problems.append("录音转写没跑完（多半是 MiniMax 出错或套餐到期），文字稿可能不全")
    if "lines" not in skip:      # 开跑前看微信线、电脑线交齐没有（缺了最多等 15 分钟，还缺照跑，记进问题）；放在刷新事件之前：等到的新交付才能进时间线事件
        problems += wait_for_lines(mode, day, dry, cutoff=a.cutoff)
    if "events" not in skip:     # 刷新这天的时间线事件（骨架的 compose 读 events/日期.json 的事件编号）；narrate=keep 不动已有的叙述；不调任何模型
        run("events", [py, "-c", "import sys;sys.path.insert(0,%r);from tl import build;build.build(%r,%r,use_llm=False,narrate='keep')" % (SCRIPTS, day, os.environ["PHONE_ID"])])
    if feats["learn"] and "learn" not in skip:      # 先收飞书里的新回复再学反馈：学到的常识、人物、规矩，understand 这一轮就能用上
        if dry:         # 试运行不学反馈：收回复会往正式的 answers.jsonl 追加，学反馈会往 _learn/runs.jsonl 追加（learn.py 自己的 --dry-run 也已改成不写这两处，这里是第二道）
            log("试运行不学反馈（不收飞书回复、不调 learn.py）")
        else:
            rc, why = run("learn", [py, os.path.join(SCRIPTS, "skel", "learn.py"), "--collect"], env=other_env())
            if rc:
                log(f"⚠️ 学反馈失败（{why}），不影响理解，下一轮再学")
    failure, reason, waiting = None, "", ""
    if "understand" not in skip:
        cmd = [py, "-u", os.path.join(SCRIPTS, "understand.py"), day, "--mode", mode] + (["--cutoff", cut] if mode == "noon" else [])
        if resume:
            cmd += ["--from-step", pend["step"]]
        t_understand = time.time()
        rc, why = run("understand", cmd, env=understand_env(runner, (st or {}).get("probe_asof", "") if resume else ""))
        if rc == AGENT_WAIT_RC:        # 方式 B：模型那一步在等心跳会话回答，不是失败：不发提醒、不跑 publish，把状态留给 --agent-resume，返回 4
            sp = write_agent_state(day, mode, dry, problems, feats, runner)
            log(f"等心跳会话接：{day} {mode} 的整理停在等模型（请求在 {agent_dir(day)}/）。会话读请求、写回答后跑 skel/agent_step.py resume --mode {mode} --day {day}"
                f"（= run_understand.py --agent-resume）接着做；状态已存 {sp}；{RETRY_AT[mode][0]} 起的自动重跑也会接（会话答了的直接用，没答的命令行补）")
            return AGENT_WAIT_RC
        if rc:
            reason = stop_reason(day, since=t_understand)       # understand.py 停下时写下的原因（块过半失败、没有可整理的材料、成稿失败…）：飞书里要说清为什么停
            waiting = stop_waiting(day, since=t_understand)     # 是不是在等东西（录音还没转写成文字）
            failure = fail("理解（understand.py）", f"{why}；停下的原因：{reason}" if reason else why)
            nxt = stop_next(day, since=t_understand)
            if nxt:
                log("下一步（给接手的 AI）：" + nxt)
        else:
            failure = None
    if not failure:
        cmd = [py, os.path.join(SCRIPTS, "skel", "publish.py"), day, "--mode", mode] + (["--dry-run"] if dry else []) + (["--force"] if a.force else [])
        for p in problems:
            cmd += ["--problem", p]
        rc, why = run("publish", cmd, env=other_env())
        failure = fail("发布（skel/publish.py）", why) if rc else None
        if not failure and (resume or not dry):         # 心跳会话跑法留下的 _agent/（请求、回答、状态）：发布成功后改名留着备查，免得自动重跑把它当成还在等模型（试运行不碰正式跑的）
            moved = archive_agent_dir(day)
            if moved:
                log(f"_agent/ 已改名成 {moved}（留着备查）")
    if feats["learn"] and "dispatch" not in skip and not dry:
        # 学反馈得出的转告（本人拍板了别的会话在等的事）和到期的 AI 代办（替本人发微信跟进之类）送出去；夜里的转告留到早上 08:33（app.dailypilot.full.skel-dispatch）
        rc, why = run("dispatch", [py, os.path.join(SCRIPTS, "skel", "dispatch.py")], env=other_env())
        if rc:
            log(f"⚠️ 转告或 AI 代办没送出去（{why}），08:33 和下次整理会再试")
    if mode == "night" and not dry and not failure and "weekly" not in skip:
        # 总览页的「最近 7 天」（整理的是周日时另存上一周的周报）：发布成功之后跑一次。失败（超时 10 分钟）只记日志，不算整次整理失败，也不发提醒；总览页保留上一次的
        rc, why = run("weekly", [py, os.path.join(SCRIPTS, "skel", "weekly.py"), "--end", day], env=other_env())
        if rc:
            log(f"⚠️ 最近 7 天（周报）没出成（{why}），不影响整理，总览页保留上一次的")
    if mode == "night" and not dry and not failure and "writeback" not in skip:
        # 放出来的决定和待办写回人物页、项目页、本人决策账本（skel/writeback.py，2026-10-17 加）。失败只记日志，不算整次失败、不发提醒；漏的那天下次补跑 --day 那天
        if not (prconfig.path("paths.vault") and prconfig.get("features.writeback", False)) and not os.environ.get("SKEL_WB_VAULT"):
            log("没配知识库（paths.vault）或没开 features.writeback：不写回人物页、项目页")
        elif (os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT")) and not os.environ.get("SKEL_WB_VAULT"):
            log("隔离目录在跑（设了 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）、没给 SKEL_WB_VAULT：不写回，免得写进正式知识库")
        else:
            rc, why = run("writeback", [py, os.path.join(SCRIPTS, "skel", "writeback.py"), "--day", day], env=other_env())
            if rc:
                log(f"⚠️ 写回人物页、项目页没做成（{why}），不影响整理；报告在 时间线/写回/，补跑 python3 skel/writeback.py --day {day}")
    if mode == "night" and not dry and not failure and "money" not in skip and features.on("money_write"):
        # 钱表自动写（skel/sms_money.py，2026-10-20 第 8 步；开关 money_write 默认关）：写回之后，把那天和前一天的短信、微信转账解析成新行追加进 data/money/money.jsonl。失败只记日志，不算整次失败
        if (os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT")) and not os.environ.get("SKEL_MONEY_DIR"):
            log("隔离目录在跑（设了 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）、没给 SKEL_MONEY_DIR：不写钱表，免得写进正式的表")
        else:
            mcmd = [py, os.path.join(SCRIPTS, "skel", "sms_money.py"), "--day", day, "--back", "1", "--write"] + (["--llm"] if features.on("money_llm") else [])
            rc, why = run("money", mcmd, env=other_env())
            if rc == 3:
                alert(f"【个人记录整理】{day} 钱表自动录入被挡住了，没写（或只写了一部分）：校验没过或表本身有错。详情见数据目录里 时间线/写回/钱/{day}.md 和日志 {LOG_PATH}", f"money-write-{day}")
            elif rc:
                log(f"⚠️ 钱表自动录入没做成（{why}），不影响整理；补跑 python3 skel/sms_money.py --day {day} --back 1 --write")
    if mode == "night" and not dry and not failure and "ledger_dream" not in skip and features.on("ledger_dream"):
        # 夜里核对账本（skel/ledger_dream.py，2026-11-12 加；开关 ledger_dream 默认关）：还挂着的事（含交给 AI 办的、提醒日没到的）对一遍建账之后的记录，
        # 按亲口说的话关掉已办、不用办的，记进下一次飞书。失败只记日志，不算整次失败、不发提醒
        rc, why = run("ledger_dream", [py, os.path.join(SCRIPTS, "skel", "ledger_dream.py"), "--day", day], env=other_env())
        if rc:
            log(f"⚠️ 夜里核对账本没做成（{why}），不影响整理；补跑 python3 skel/ledger_dream.py --day {day}")
    if not dry and not failure and "kbindex" not in skip and not (os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT")):
        # 本机全文索引增量更新（skel/kbindex.py，2026-10-21 接入）：日页、写回刚改了 wiki，下次自查、查询搜得到。约 0.1–1 秒，失败只记日志
        rc, why = run("kbindex", [py, os.path.join(SCRIPTS, "skel", "kbindex.py"), "update"], env=other_env())
        if rc:
            log(f"⚠️ 全文索引没更新成（{why}），不影响整理；每小时兜底会再更新")
    if not failure:
        log(f"===== 完成 {mode} 整理 {day}{'（试运行）' if dry else ''} =====")
        return 0
    if dry:
        return 1
    if a.retry:        # 自动重跑：失败的提醒（「重跑也失败了」）由 skel/retry_unpublished.py 统一发一条
        return 1
    note = retry_note(mode, day=day)
    what = f"{day} 凌晨整理" if mode == "night" else title
    if waiting and day == default_day(mode, _now().date()) and retry_times_left(mode):
        # 预期内的等待（手机在外面没拉回来、录音还没转写完、转写额度暂时用尽）：只写日志，不发失败提醒；后面还有重跑的窗口，窗口都用完了还不行才提醒、写清原因
        # （2026-11-10：下午 14:21 因为 6 个录音没转写发了「停下了，没发布」，其实是转写额度用尽、手机又不在线，窗口还没到就吓人）
        log(f"⏳ 预期内的等待，不发提醒：{reason}。{note}；最后一个窗口还不行才提醒、写清原因")
        return 1
    if reason:       # understand.py 主动停下的（不是崩了）：说清为什么停、没发布、后面贵的步骤没跑
        alert(f"【个人记录整理】{what}停下了，没发布：{reason}。后面的步骤没跑。{note}。日志：{LOG_PATH}", f"understand-fail-{mode}-{day}")
    else:
        alert(f"【个人记录整理】{what}失败：{failure}，{note}。日志：{LOG_PATH}", f"understand-fail-{mode}-{day}")
    return 1


if __name__ == "__main__":
    try:
        rc = main()
    except BaseException as e:  # noqa: BLE001  外壳自己崩了也要让本人知道
        import traceback
        msg = f"外壳崩了：{type(e).__name__}: {str(e)[:200]}"
        if _logf:
            log(msg + "\n" + traceback.format_exc())
        # 参数写错（argparse 报错退出 2，日志还没开）是在终端敲错命令，不是整理崩了，不发飞书（10-24 我试 --cutoff 报错，给本人发了两条「外壳崩了」）
        if not isinstance(e, SystemExit) or (e.code not in (0, None) and _logf):
            alert(f"【个人记录整理】{msg}。日志：{LOG_PATH or LOG_DIR}", "understand-crash")
        rc = 1
    sys.exit(rc)
