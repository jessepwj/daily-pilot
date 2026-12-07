#!/usr/bin/env python3
"""agent_step：心跳会话（方式 B）跑整理时用的命令（2026-10-17 加）。设计见 skel/DESIGN.md「两种跑法」。

  python3 skel/agent_step.py status [--day YYYY-MM-DD] --mode noon|night [--json]
  python3 skel/agent_step.py next   [--day ...] --mode noon --wait 540      # 等到有活（有请求要答 / 都答完了可以接着跑 / 已发布），最多等这么多秒，每 30 秒看一次
  python3 skel/agent_step.py resume [--day ...] --mode noon                  # 检查都答了 → 调 run_understand.py --mode … --day … --agent-resume --runner session，输出直接打出来，跑完再打一次 status

day 不给：noon = 今天，night = 昨天（和 run_understand.default_day 一样）。路径跟着 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT 走（tl/core.py 的 understand_root()），
在隔离目录里试跑时不碰正式数据。

背景：方式 B 里 understand.py 跑到要模型回答的那一步，不调 `claude -p`，把材料和提示词写成请求文件（理解/<日期>/_agent/<步骤>-<键>.request.md）就退出码 4 停下
（run_understand.py 返回 4，不算失败，不发提醒、不发布）。开着的会话（Claude Code 之类，没有 `-p` 的 AI 工具也行）读请求、写回答文件（<步骤>-<键>.response.md），
再让脚本接着跑。这个脚本就是会话和整理脚本之间的接口。

心跳会话怎么用它（循环，直到发布）：
  1. `python3 skel/agent_step.py next --mode noon --wait 540`   等到有活。（一次 Bash 调用最长约 10 分钟，所以 --wait 别超过 540；还没有就再调一次。）
       退出码 0  = 有请求要答（输出里每个请求一行：步骤、建议的模型和强度、要不要读文件、几张图、提示词多少字、请求文件和回答文件的路径、答了没有）
       退出码 12 = 请求都答完了，可以 resume
       退出码 10 = 这次整理已经发布了，收工
       退出码 11 = 有整理正在跑（还没停到等模型）；13 = 这天这个 mode 还没开始、或者不是心跳会话跑法（没有 _agent/state.json）。等满了还是这两个，说明还没到点或者没在跑，下一次心跳再 next。
  2. 退出码 0：读每个没答的请求文件，把回答写进它指定的回答文件（只写回答；要 JSON 的只写一个 JSON 对象，不要代码块）。
     能开子智能体就一个请求一个、并行分出去，按请求里「建议模型」那一档选；派活时写明：写完先自己检查（JSON 能不能解析、该有的字段有没有、格式是不是材料里要求的），查到没问题再交。
     回答文件先写成 `.tmp` 再改名，免得脚本读到一半。
  3. 全部答完（`status` 退出码 12）：`python3 skel/agent_step.py resume --mode noon`。它会跑很久（后面的块、串联、核对、成稿、发布都在里面），放后台跑。
       resume 退出码：0 = 跑完并发布了；4 = 又停在等模型（新的请求要答，回到 1）；1 = 还有没答的请求（只列出来，没调 run_understand）；
       3 = 整理锁被占用（多半是 14:47 的命令行兜底在跑，会话不用接了）；10 = 已经发布，不用接；11 = 有整理正在跑；13 = 没有可接的状态；其余 = run_understand 失败的退出码（看日志）。
  4. 回到 1，直到退出码 10。
  14:47（之后还有 15:17、15:47）skel/retry_unpublished.py 会自动重跑没发布的整理：这天有 _agent/state.json 就从停下的那一步接着跑，会话答了的请求直接用，没答的用命令行补。

status 的退出码：0 = 有请求要答；10 = 已发布，不用做；11 = 整理正在跑、还没到等模型；12 = 都答完了，可以 resume；13 = 这天这个 mode 还没开始或不是心跳会话跑法（没有 state.json，
或 state.json 记的是另一个 mode，或有 state.json 却缺 pending.json）。判断顺序：已发布 > 有整理在跑 > 没有可接的状态 > 有没答的 > 都答完了。
"有整理在跑" 用 run_understand.acquire_lock(mode, write_pid=False) 探测（同一个 mode 同时只允许一个整理，flock 锁）。
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import run_understand as RU  # noqa: E402
from skel import llm  # noqa: E402
from tl import core  # noqa: E402

EXIT_REQUESTS, EXIT_PUBLISHED, EXIT_RUNNING, EXIT_ALL_ANSWERED, EXIT_NOT_STARTED = 0, 10, 11, 12, 13
EXIT_UNANSWERED = 1            # resume：还有没答的
POLL_SECONDS = 30              # next 每隔多久看一次
ACTIVE_CODES = (EXIT_REQUESTS, EXIT_PUBLISHED, EXIT_ALL_ANSWERED)      # next 等到这几种就返回（有活）


def work_dir(day):
    """理解/<日期>/（tl/core.py 的 understand_root()：SKEL_UNDERSTAND_ROOT 优先，没有就 <TL_ROOT>/理解）。"""
    return os.path.join(core.understand_root(), day)


def isolated():
    """在隔离拷贝里跑（设了 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT，skel/sandbox.py 建的那种）。"""
    return bool(os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT"))


def default_lock_dir(lock_dir=None):
    """探测「有整理在跑」用哪个锁目录。隔离拷贝里跑的都是试运行，试运行不拿锁，探正式的锁既没用、又会和正式的中午整理抢同一把锁（10-17 方式 B 验收发现）：
    隔离时改探拷贝里的 <TL_ROOT>/_locks/。"""
    if lock_dir:
        return lock_dir
    return os.path.join(core.TL_ROOT, "_locks") if isolated() else None


def state_hint():
    """整理日志所在目录（paths.state_dir；提示里写实际路径，不写死某个目录名）。"""
    import prconfig
    return prconfig.path("paths.state_dir") or "~/.local/state/daily-pilot-full"


def env_hint():
    """隔离拷贝里跑时，给「下一步」命令前面加一句先 source 哪份 env.sh（照着复制不加就会跑到正式目录）。"""
    if not isolated():
        return ""
    envsh = os.path.join(os.path.dirname(os.path.abspath(core.TL_ROOT)), "env.sh")
    return f"（隔离拷贝：同一个终端里先 source '{envsh}'）" if os.path.exists(envsh) else "（隔离拷贝：先设好同样的 SKEL_TL_ROOT 等环境变量）"


def lock_busy(mode, lock_dir=None):
    """有没有整理正在跑：拿一下 run_understand 的 flock 锁，拿不到就是有（只探测，不写 pid；和 retry_unpublished.lock_busy 一样）。"""
    f = RU.acquire_lock(mode, lock_dir, write_pid=False)
    if f is None:
        return True
    f.close()
    return False


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def collect(day, mode, lock_dir=None):
    """这天这个 mode 的整理现在是什么状态。返回 dict：
    day、mode、code（退出码 0/10/11/12/13）、published、marker、running、state（state.json 内容或 None）、pending（pending.json 内容或 None）、state_ok（state.json 在且 mode 对得上）、
    requests（pending.json 里的每个请求 + answered：回答文件存在且去掉空白后非空）、unanswered（没答的个数）、why13（13 时说明为什么）、next（下一步该做什么，一句话）。"""
    wd = work_dir(day)
    marker = os.path.join(wd, f"07_published_{mode}.json")
    adir = os.path.join(wd, RU.AGENT_DIR_NAME)
    state, pending = _load(os.path.join(adir, "state.json")), _load(os.path.join(adir, "pending.json"))
    state_ok = isinstance(state, dict) and state.get("mode") == mode
    pend_ok = isinstance(pending, dict) and pending.get("mode", mode) == mode and bool(pending.get("step"))
    published, running = os.path.exists(marker), lock_busy(mode, default_lock_dir(lock_dir))
    done_dirs = sorted(n for n in (os.listdir(wd) if os.path.isdir(wd) else []) if n.startswith(RU.AGENT_DIR_NAME + ".done-"))
    done_state = _load(os.path.join(wd, done_dirs[-1], "state.json")) if done_dirs else None
    dry_done = (not published and state is None and isinstance(done_state, dict) and done_state.get("mode") == mode and bool(done_state.get("dry"))
                and os.path.isdir(os.path.join(wd, "07_publish_dryrun")))      # 试运行跑完：没有正式的发布标记，_agent/ 已改名成 _agent.done-<时间>
    reqs = []
    if state_ok and pend_ok:
        for r in pending.get("requests") or []:
            if not isinstance(r, dict) or not r.get("request"):
                continue
            resp = r.get("response") or r["request"].replace(".request.md", ".response.md")
            reqs.append({**r, "response": resp, "answered": bool(llm.read_response(resp))})
    unanswered = sum(1 for r in reqs if not r["answered"])
    why13 = ""
    if published or dry_done:
        code = EXIT_PUBLISHED
    elif running:
        code = EXIT_RUNNING
    elif not (state_ok and pend_ok):
        code, why13 = EXIT_NOT_STARTED, (
            "没有 _agent/state.json（这天这个 mode 还没开始，或者不是心跳会话跑法）" if state is None else
            f"state.json 记的是 {state.get('mode') if isinstance(state, dict) else '?'} 的整理，不是 {mode}" if not state_ok else
            "有 state.json 但 pending.json 不在或不完整，接不了（understand 没来得及写停下的位置）")
    elif unanswered:
        code = EXIT_REQUESTS
    else:
        code = EXIT_ALL_ANSWERED
    cmd_resume = f"python3 {os.path.join(HERE, 'agent_step.py')} resume --mode {mode} --day {day}" + env_hint()
    nxt = {
        EXIT_PUBLISHED: (f"这次试运行已经跑完了（发布那一步写进了 07_publish_dryrun/，请求和回答留在 {done_dirs[-1] if done_dirs else ''}/），不用做什么。" if dry_done
                         else "这次整理已经发布了，不用做什么。"),
        EXIT_RUNNING: "有整理正在跑（launchd 的整理、14:47 的命令行兜底，或刚发出去的 resume），还没停到等模型。过几分钟再 next / status。",
        EXIT_NOT_STARTED: f"{why13}。还没到点就等下一次心跳；到点了没跑、或者跑失败了（失败会有飞书提醒，14:47 / 15:17 / 15:47 或 04:37 / 05:37 / 06:37 自动重跑），看日志 {os.path.join(state_hint(), 'understand_' + mode + '.log')}；"
                          f"要手动开始：python3 scripts/run_understand.py --mode {mode} --day {day} --runner session。",
        EXIT_REQUESTS: f"读上面「没答」的请求文件，把回答写进各自的回答文件（能开子智能体就一个请求一个并行分出去，按建议的模型选档，写完先自检再交）；全答完后跑 {cmd_resume}",
        EXIT_ALL_ANSWERED: f"请求都有回答了，跑 {cmd_resume}（会跑很久，放后台）。",
    }[code]
    return {"day": day, "mode": mode, "code": code, "published": published, "marker": marker, "running": running, "state": state if state_ok else None,
            "pending": pending if pend_ok else None, "state_ok": state_ok, "requests": reqs, "unanswered": unanswered, "why13": why13, "next": nxt,
            "agent_dir": adir, "dry_done": dry_done}


def _req_line(i, r):
    """一个请求一行（加两行路径）：步骤、建议模型和强度、要不要读文件、几张图、提示词多少字、答了没有。"""
    model = f"{r.get('model') or '?'} / {r.get('effort') or '?'}"
    files = "要读文件（" + "、".join(r.get("tools") or []) + "）" if r.get("tools") else "不读文件"
    imgs = f"{r['images']} 张图" if r.get("images") is not None else "图数未知"
    chars = f"提示词约 {r['prompt_chars']} 字" if r.get("prompt_chars") is not None else "提示词字数未知"
    tag = "已答" if r["answered"] else "没答"
    return [f"  [{tag}] {i}. {r.get('step', '?')}｜建议 {model}｜{files}｜{imgs}｜{chars}",
            f"        请求：{r['request']}", f"        回答：{r['response']}"]


def render(info):
    """给人看的中文状态。"""
    st, pend = info["state"], info["pending"]
    lines = [f"【理解 {info['day']} {info['mode']}】",
             f"已发布：{'是（' + info['marker'] + '）' if info['published'] else ('试运行跑完了（07_publish_dryrun/）' if info.get('dry_done') else '否')}",
             f"有整理正在跑：{'是' if info['running'] else '否'}",
             ("state.json：在（记于 " + str(st.get("at")) + f"，跑法 {st.get('runner', '?')}，{'试运行' if st.get('dry') else '正式'}）" if st else "state.json：不在（或不是这个 mode 的）")
             + "；" + (f"pending.json：在（停在 {pend.get('step')}，这一阶段 {'、'.join(pend.get('stage') or [])}，记于 {pend.get('at')}）" if pend else "pending.json：不在")]
    if info["requests"]:
        lines.append(f"请求 {len(info['requests'])} 个，没答 {info['unanswered']} 个：")
        for i, r in enumerate(info["requests"], 1):
            lines += _req_line(i, r)
    elif info["state"] and info["pending"]:
        lines.append("请求：pending.json 里没有记请求（都当答完了）。")
    lines.append("下一步：" + info["next"])
    return "\n".join(lines)


def emit(info, as_json=False, out=print):
    if as_json:
        out(json.dumps({**info, "exit_code": info["code"]}, ensure_ascii=False, indent=1))
    else:
        out(render(info))


def cmd_status(a, out=print):
    info = collect(a.day, a.mode, a.lock_dir)
    emit(info, a.json, out)
    return info["code"]


def cmd_next(a, sleep=time.sleep, clock=time.time, out=print):
    """等到有活或等满 a.wait 秒；返回最后一次看到的 status 退出码（等满了还是 11/13 就返回 11/13）。"""
    deadline = clock() + max(0, a.wait)
    if a.wait > 0:
        print(f"等活：最多 {a.wait} 秒，每 {POLL_SECONDS} 秒看一次（{a.day} {a.mode}）……", file=sys.stderr, flush=True)
    while True:
        info = collect(a.day, a.mode, a.lock_dir)
        if info["code"] in ACTIVE_CODES or clock() >= deadline:
            if info["code"] not in ACTIVE_CODES:
                info["next"] = f"等了 {a.wait} 秒还没有活。" + info["next"]
            emit(info, a.json, out)
            return info["code"]
        sleep(min(POLL_SECONDS, max(1, deadline - clock())))


def resume_command(day, mode, py=None):
    """resume 调的命令。显式带 --runner session：不管 run_config.json 现在配的是什么，会话接手就必须用 file 后端，不能悄悄变成花钱的命令行。"""
    return [py or sys.executable, os.path.join(SCRIPTS, "run_understand.py"), "--mode", mode, "--day", day, "--agent-resume", "--runner", "session"]


def record_resumed(mode, lock_dir=None):
    """会话接着跑完、已发布（resume 退出码 0）后，补一条这个整理任务的运行记录：定时任务那次跑到「等模型」停下时记的是退出码 4，
    daily-pilot full status / doctor 不补这一条就会一直显示「失败」。隔离拷贝里跑的（试运行）不记；记不下来不影响 resume。"""
    if isolated() or lock_dir:
        return
    try:
        import prconfig
        from sched import plan as SP, runner as SR
        t = SR.now_text()
        name = f"understand-{mode}"
        SR.record_run(SP.log_dir(prconfig.config()), name, {"job": name, "start": t, "end": t, "secs": 0, "rc": 0, "resumed": "心跳会话接着跑完并发布"})
    except Exception:  # noqa: BLE001
        pass


def cmd_resume(a, runner=None, out=print):
    info = collect(a.day, a.mode, a.lock_dir)
    if info["code"] in (EXIT_PUBLISHED, EXIT_RUNNING, EXIT_NOT_STARTED):
        out(render(info))
        out("resume 没有调 run_understand：" + info["next"])
        return info["code"]
    if info["unanswered"]:
        out(f"还有 {info['unanswered']} 个请求没有回答，先答完再 resume（没调 run_understand）：")
        for i, r in enumerate(info["requests"], 1):
            if not r["answered"]:
                for ln in _req_line(i, r):
                    out(ln)
        return EXIT_UNANSWERED
    cmd = resume_command(a.day, a.mode)
    out(f"▶ {' '.join(cmd)}")
    sys.stdout.flush()
    rc = (runner or (lambda c: subprocess.run(c, cwd=RU.ROOT).returncode))(cmd)
    if rc == RU.BUSY_RC:
        out(f"整理锁被占用（understand_{a.mode}.lock）：命令行兜底（14:47 起的自动重跑）多半正在跑，会读你已经写好的回答接着做，不用接了（也可能是另一个 resume 在跑）。过一会儿 status 看是不是已发布。")
    elif rc == RU.AGENT_WAIT_RC:
        out("又停在等模型了：有新的请求要答（回到 next）。")
    elif rc == 0:
        out("run_understand 跑完了（退出码 0）。")
        record_resumed(a.mode, a.lock_dir)
    else:
        out(f"run_understand 退出码 {rc}（失败或没跑起来，看 {os.path.join(state_hint(), 'understand_' + a.mode + '.log')}）。")
    out("--- 现在的状态 ---")
    emit(collect(a.day, a.mode, a.lock_dir), False, out)
    return rc


def main(argv=None, **kw):
    ap = argparse.ArgumentParser(description="心跳会话（方式 B）跑整理时用的命令：status / next / resume")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, hp in (("status", "看现在是什么状态、有哪些请求、下一步做什么"), ("next", "等到有活（有请求要答 / 都答完了 / 已发布）"), ("resume", "请求都答完了，接着往下跑")):
        sp = sub.add_parser(name, help=hp, description=hp)
        sp.add_argument("--mode", choices=["noon", "night"], required=True)
        sp.add_argument("--day", help="日期（不给：noon=今天，night=昨天）")
        sp.add_argument("--lock-dir", help="测试用：整理锁放这个目录（默认放 state_dir 下）")
        if name != "resume":
            sp.add_argument("--json", action="store_true", help="给机器看的 JSON")
        if name == "next":
            sp.add_argument("--wait", type=int, default=540, help="最多等多少秒（默认 540：一次 Bash 调用最长约 10 分钟；还没有就再调一次）")
    a = ap.parse_args(argv)
    a.day = a.day or RU.default_day(a.mode)
    if a.cmd == "resume":
        a.json = False
        return cmd_resume(a, runner=kw.get("runner"))
    if a.cmd == "next":
        return cmd_next(a, sleep=kw.get("sleep", time.sleep), clock=kw.get("clock", time.time))
    return cmd_status(a)


if __name__ == "__main__":
    sys.exit(main())
