#!/usr/bin/env python3
"""电脑线·无人值守总入口（macOS 由 launchd、Windows 由计划任务用 python 直接起；时刻在配置 schedule.lines.pc.*，任务清单见 jobs.py）。

  run.py midday              午间：今天 00:00 到启动时刻（缺省 12:28 起跑，覆盖到 12:28），12:45 前交齐
  run.py night               凌晨：昨天全天。缺省 00:20 起跑，01:45 前交齐
  run.py day 2026-10-14      补跑某一天（可加 --until 12:28）
  run.py watchdog midday|night   缺省 12:40 / 01:30 查交付，缺了补跑，补不上按 notify.kind 通知本人
  加 --dry-run（midday / night / day / watchdog 都认）：不调模型、不发通知、不清理，也不动正式的交付目录——
      day 类只跑 采集 + 清单(脚本版) + 覆盖(脚本版)，写到 <状态目录>/dry-run/ 下，最后打印覆盖说明的路径和缺口；watchdog 只打印交付和质量检查的结果。
      新机器装好后先跑一次 `run.py day <今天> --dry-run` 看覆盖说明，就知道这台电脑上哪些来源拿得到。

每次跑：采集（原料）→ 清单（先出一版纯脚本的）→ 覆盖说明 → 理解（AI）→ 清单（带上决定/待办标记）→ 覆盖说明（带上摘要状态）。
理解失败不影响前面几样：原料、清单、覆盖照常交，摘要写成「未理解」的兜底版并在覆盖说明里标出。
一次只跑一个（文件锁）；每次的步骤、耗时、花费记在 <状态目录>/runs/（缺省 ~/.local/state/pc-line/）。
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect  # noqa: E402
import coverage  # noqa: E402
import events  # noqa: E402
import lib  # noqa: E402
import plat  # noqa: E402
import prconfig  # noqa: E402  （lib 已经把 scripts/ 放进 sys.path 末尾）
import understand as U  # noqa: E402
import verify  # noqa: E402

TRIAL = bool(os.environ.get("PCLINE_BASE"))   # 试跑（install.py test 等）：输出到别处，日志和运行记录也分开，不混进正式的
DRY = False                                   # --dry-run：同样分开记
LOCK = os.path.join(lib.STATE, "run.lock")
LARK = prconfig.tool("lark_cli")


def _runs_dir():
    return os.path.join(lib.STATE, "runs-test" if (TRIAL or DRY) else "runs")


def _run_log():
    return os.path.join(lib.STATE, "run-test.log" if (TRIAL or DRY) else "run.log")


def log(msg):
    os.makedirs(lib.STATE, exist_ok=True)
    line = f"[{dt.datetime.now():%F %T}] {msg}"
    print(line, flush=True)
    with open(_run_log(), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def notify(text, key):
    """叫本人（只在交付缺了、补不上时用），按 notify.kind：lark 发飞书（用 lark-cli 的原生二进制，定时任务的环境里多半没有 node）；
    file 写到 <状态目录>/outbox/<key>.md；none 只写日志。dry-run 不发。返回有没有送出去。"""
    if DRY:
        log(f"[dry-run] 不发通知：{text[:100]}")
        return False
    kind = prconfig.get("notify.kind")
    try:
        if kind == "lark":
            r = subprocess.run([LARK, "im", "+messages-send", "--as", prconfig.get("notify.lark.as") or "bot", "--user-id", prconfig.require("notify.lark.owner_open_id"),
                                "--markdown", text, "--idempotency-key", key],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, cwd=tempfile.gettempdir())
            log(f"飞书通知 rc={r.returncode} {r.stdout[:80]} {r.stderr[:120]}")
            return r.returncode == 0
        if kind == "file":
            out = os.path.join(prconfig.path("paths.state_dir") or lib.STATE, "outbox")
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "".join(c if c.isalnum() or c in "-_" else "_" for c in key) + ".md"), "w", encoding="utf-8") as f:
                f.write(text + "\n")
            log(f"通知写到 {out}（notify.kind=file）：{text[:80]}")
            return True
        log(f"通知只写日志（notify.kind={kind}）：{text}")
        return False
    except Exception as e:  # noqa: BLE001  通知失败不能让看门狗崩
        log(f"通知失败：{e}")
        return False


def targets(mode):
    """midday：今天，覆盖到「现在」（启动时刻，取到分钟）；night：昨天全天。"""
    now = dt.datetime.now()
    if mode == "midday":
        return now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    if mode == "night":
        return (now - dt.timedelta(days=1)).strftime("%Y-%m-%d"), None
    raise ValueError(mode)


def deliverables(day, mode):
    """四样交齐了没有（看文件在不在、是不是在该交的时间点之后写的）：返回 {名字: 是否好}。
    midday：文件要是今天 schedule.lines.pc.fresh_after（缺省 12:00）以后写的；night：要是 day 结束（次日 0 点）以后写的。"""
    after = lib.window(day)[1] if mode == "night" else lib.window(day)[0] + prconfig.time("schedule.lines.pc.fresh_after").minutes * 60
    paths = {"原料": os.path.join(lib.PC_BASE, "原料", day, "manifest.json"), "清单": os.path.join(lib.INBOX, day + ".jsonl"),
             "覆盖": os.path.join(lib.PC_BASE, "覆盖", day + ".json"), "摘要": os.path.join(lib.PC_BASE, "摘要", day + ".md")}
    ok = {}
    for k, p in paths.items():
        ok[k] = os.path.exists(p) and os.stat(p).st_mtime >= after
    if ok["摘要"]:
        ok["摘要"] = "status: not_understood" not in open(paths["摘要"], encoding="utf-8").read(400)
    return ok


def run_day(day, until, workers=4):
    t0 = time.time()
    rec = {"day": day, "until": until, "started": lib.iso(t0), "steps": {}}

    def step(name, fn):
        s = time.time()
        try:
            out = fn()
            rec["steps"][name] = {"ok": True, "secs": round(time.time() - s, 1), "out": out if isinstance(out, (str, int, float, dict, list)) or out is None else str(out)}
            log(f"{day} {name} 完成 {rec['steps'][name]['secs']}s")
            return out
        except Exception as e:
            rec["steps"][name] = {"ok": False, "secs": round(time.time() - s, 1), "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-800:]}
            log(f"{day} {name} 失败：{e}")
            return None

    rawdir = os.path.join(lib.PC_BASE, "原料", day)
    if not DRY:
        lib.need_disk()
    man = step("采集", lambda: collect.collect(day, until))
    if man is None:
        rec["ok"] = False
        _save(rec, t0)
        return rec
    if man.get("errors"):   # 有来源读失败：别让「结束 ok=True」把它盖过去（10-17 00:20 的 vault 就是这样漏的）
        log(f"{day} 采集有来源读失败：{man['errors']}")
        rec["source_errors"] = man["errors"]
    kcs = (man.get("appusage_knowledgeC") or {}).get("status")
    if kcs and kcs not in ("ok", "n/a"):    # n/a = 不是 macOS，没有 knowledgeC，前台软件本来就只靠采样器
        log(f"{day} 前台软件没读到 knowledgeC（{kcs}），退回{'缓存和' if kcs == 'cache' else ''}采样器：{man.get('appusage_knowledgeC')}。多半是运行定时任务的 python 没有完全磁盘访问（换了 python 路径要重新给权限）")
    if man.get("retried"):
        log(f"{day} 采集有来源重试后才读到：{man['retried']}")
    work = os.path.join(U.WORK, day)
    step("清单(脚本版)", lambda: _events(day, until, rawdir, work, with_ai=False))
    step("覆盖(脚本版)", lambda: _coverage(day, until, rawdir, work))
    if DRY:     # 干跑到这里：不调模型
        rec["ok"] = all(v["ok"] for v in rec["steps"].values()) and not man.get("errors")
        rec["dry_run"] = True
        _save(rec, t0)
        return rec
    res = step("理解", lambda: U.run_all(day, until, rawdir, workers))
    if res is None:     # 理解整步出错（比如没配 owner.name）：摘要照样交一份「未理解」的兜底版，别让四样缺一
        step("兜底摘要", lambda: U.fallback_summary(day, until, U.load_raw(rawdir), "理解阶段出错，原因见运行记录"))
    step("引文核对", lambda: {k: v for k, v in verify.verify_day(day, work, rawdir).items() if k != "by_segment"})
    step("清单(带理解)", lambda: _events(day, until, rawdir, work, with_ai=True))
    step("覆盖(带摘要状态)", lambda: _coverage(day, until, rawdir, work))
    rec["ok"] = all(v["ok"] for v in rec["steps"].values()) and bool(res and res.get("ok")) and not man.get("errors")
    rec["understand"] = res
    _save(rec, t0)
    return rec


def _events(day, until, rawdir, work, with_ai):
    evs = events.build(day, until, rawdir, work if with_ai else None)
    out = os.path.join(lib.INBOX, day + ".jsonl")
    lib.write_jsonl(out, evs)
    return len(evs)


def _coverage(day, until, rawdir, work):
    cov = coverage.build(day, until, rawdir, work, os.path.join(lib.PC_BASE, "摘要", day + ".md"))
    lib.write_json(os.path.join(lib.PC_BASE, "覆盖", day + ".json"), cov)
    return {"gaps": len(cov["gaps"]), "summary": cov["summary"]["status"]}


def _save(rec, t0):
    rec["finished"] = lib.iso(time.time())
    rec["total_secs"] = round(time.time() - t0, 1)
    lib.write_json(os.path.join(_runs_dir(), f"{rec['day']}-{dt.datetime.now():%H%M%S}.json"), rec)


def retention():
    """清理过期的浏览记录原件（retention.ego_days，缺省 15 天）和本机中间文件（retention.work_days，缺省 30 天）。只删这两类，别的不动；本人的话、AI 回复、摘要长期留。"""
    EGO_KEEP_DAYS, WORK_KEEP_DAYS = prconfig.get("retention.ego_days"), prconfig.get("retention.work_days")
    now = time.time()
    removed = []
    base = os.path.join(lib.PC_BASE, "原料")
    if os.path.isdir(base):
        for d in sorted(os.listdir(base)):
            try:
                age = (now - lib.window(d)[0]) / 86400
            except ValueError:
                continue
            if age > EGO_KEEP_DAYS:
                for f in ("ego-visits.jsonl", "ego-windows.json"):
                    p = os.path.join(base, d, f)
                    if os.path.exists(p):
                        os.remove(p)
                        removed.append(p)
    wbase = U.WORK
    if os.path.isdir(wbase):
        import shutil
        for d in os.listdir(wbase):
            try:
                age = (now - lib.window(d)[0]) / 86400
            except ValueError:
                continue
            if age > WORK_KEEP_DAYS:
                shutil.rmtree(os.path.join(wbase, d), ignore_errors=True)
                removed.append(os.path.join(wbase, d))
    log(f"清理过期文件 {len(removed)} 个")
    return removed


def with_lock(fn):
    os.makedirs(lib.STATE, exist_ok=True)
    f = plat.try_lock(LOCK)
    if f is None:
        log("已有一次在跑，这次退出")
        return None
    try:
        return fn()
    finally:
        plat.unlock(f)


def quality(day):
    """四样交齐以外的毛病（只读已写好的覆盖说明和 manifest，不重跑）：返回 [(种类, 说明)]，空表示没毛病。
    种类 retry＝再跑一次可能好（失败的段、来源读失败）；owner＝要本人动手（前台软件读不到 knowledgeC，多半是 python3.13 的完全磁盘访问丢了）。
    不靠别的会话的心跳，交付后的质量由看门狗自己查。"""
    try:
        with open(os.path.join(lib.PC_BASE, "覆盖", day + ".json"), encoding="utf-8") as f:
            cov = json.load(f)
        with open(os.path.join(lib.PC_BASE, "原料", day, "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError) as e:
        return [("retry", f"读不了覆盖说明或 manifest：{e}")]
    out = []
    summ = cov.get("summary") or {}
    if summ.get("status") != "ok":
        out.append(("retry", f"摘要状态 {summ.get('status')}"))
    if summ.get("segments_failed"):
        out.append(("retry", f"摘要有失败的段：{summ['segments_failed']}"))
    if man.get("errors"):
        out.append(("retry", f"采集有来源读失败：{list(man['errors'])}"))
    au = (cov.get("sources") or {}).get("app_usage") or {}
    if au.get("degraded") or au.get("knowledgeC_status") not in (None, "ok", "unknown", "n/a"):
        out.append(("owner", f"前台软件没读到 knowledgeC（{au.get('knowledgeC_status')}），退回了采样器；多半是运行定时任务的 python 没有完全磁盘访问（换了 python 路径要重新给权限）"))
    return out


def watchdog(mode):
    day, until = targets(mode)
    why = lib.disk_problem()
    if why:
        log(why + "，电脑线交不了")
        notify(f"【电脑线】{why}，{day}{'（午间）' if until else ''}的四样交不了。盘恢复后我会自动补跑（看门狗下一次）；也可手动：{'py -3' if plat.is_win() else 'python3'} {os.path.join(lib.PCLINE, 'run.py')} day {day}。——电脑线",
               f"pcline-disk-{mode}-{day}-{dt.datetime.now():%H%M}")
        return
    ok = deliverables(day, mode)
    log(f"看门狗 {mode} {day} 交付：{ok}")
    if DRY:     # 干跑只看不动
        log(f"[dry-run] 质量检查：{quality(day) if all(ok.values()) else '（四样没交齐，不查质量）'}")
        return
    if all(ok.values()):
        probs = quality(day)
        if not probs:
            log(f"看门狗 {mode} {day} 质量：无毛病")
            return
        log(f"看门狗 {mode} {day} 质量：{probs}")
        if any(k == "retry" for k, _ in probs):
            log("有再跑可能好的毛病，补跑一次")
            with_lock(lambda: run_day(day, until))
            probs = quality(day)
            log(f"补跑后质量：{probs or '无毛病'}")
        if probs:
            notify(f"【电脑线】{day}{'（午间）' if until else ''}四样交齐了，但有毛病：" + "；".join(t for _, t in probs) + f"。日志 {_run_log()}。——电脑线",
                   f"pcline-q-{mode}-{day}")
        return
    log("缺东西，补跑一次")
    rec = with_lock(lambda: run_day(day, until))
    ok = deliverables(day, mode)
    log(f"补跑后 {ok}")
    if not all(ok.values()):
        missing = "、".join(k for k, v in ok.items() if not v)
        notify(f"【电脑线】{day}{'（午间）' if until else ''}还缺：{missing}。补跑过一次没成，日志 {_run_log()}。——电脑线",
               f"pcline-{mode}-{day}-{dt.datetime.now():%H%M}")


def main():
    global DRY
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["midday", "night", "day", "watchdog"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--until")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true", help="不调模型、不发通知、不清理、不动正式的交付目录；见文件头")
    a = ap.parse_args()
    DRY = a.dry_run
    if DRY and a.mode != "watchdog":      # 干跑的产物放到状态目录下，不碰正式的交付目录
        lib.PC_BASE = os.path.join(lib.STATE, "dry-run", "电脑")
        lib.INBOX = os.path.join(lib.STATE, "dry-run", "inbox", "电脑")
    if a.mode == "watchdog":
        return watchdog(a.arg)
    if a.mode == "day":
        day, until = a.arg, a.until
        if not day:
            ap.error("day 要给日期：run.py day 2026-10-14")
    else:
        day, until = targets(a.mode)
    log(f"开始 {a.mode} {day} until={until}" + (" [dry-run]" if DRY else ""))
    rec = with_lock(lambda: run_day(day, until, a.workers))
    if rec:
        log(f"结束 ok={rec['ok']} {rec['total_secs']}s 理解={rec.get('understand')}")
        if DRY:
            cov = os.path.join(lib.PC_BASE, "覆盖", day + ".json")
            print(f"\n[dry-run] 覆盖说明：{cov}")
            if os.path.exists(cov):
                with open(cov, encoding="utf-8") as f:
                    c = json.load(f)
                print(f"  平台 {plat.label()}；缺口 {len(c['gaps'])} 处：" + ("；".join(f"{g['from']}–{g['to']} {g['what']}（{g['why'][:50]}）" for g in c["gaps"][:6]) or "无"))
                print("  来源状态：" + "、".join(f"{k}={v.get('status')}" for k, v in c["sources"].items()))
            return
        if a.mode == "night":
            try:
                retention()
            except Exception as e:  # noqa: BLE001
                log(f"清理失败：{e}")
        if not rec.get("ok"):       # 任何一步没成（模型调用失败、摘要退成「未理解」、来源读失败）都不能让定时任务显示成功：status 和 doctor 看的就是退出码
            log("本次没有全部成功（摘要不完整或来源读失败），退出码 1；原因看上面几行和 电脑/摘要 里的说明。模型调用失败多半是 claude 没登录：daily-pilot full doctor --live")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
