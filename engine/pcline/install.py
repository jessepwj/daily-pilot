#!/usr/bin/env python3
"""电脑线·装 launchd 任务（只在 macOS 用；Windows 的计划任务由 Daily Pilot 的 `daily-pilot full schedule install` 按 jobs.py 的清单装）。
从模板生成 plist，幂等：已装的先 bootout 再 bootstrap。全部用配置 tools.python 直接起，不用 sh 外壳。任务清单和时刻在 jobs.py（时刻取配置 schedule.lines.pc.*），标签前缀取配置 launchd.label_prefix。

  install.py presence        每分钟采样（已在用，重装不丢数据）
  install.py schedule        午间、凌晨的跑批 + 各自的看门狗
  install.py all
  install.py uninstall       全拆（采样器也拆）
  install.py test 2026-10-11 一次性试跑：走和正式一样的 launchd 路径，输出写到临时目录，不碰数据盘（经验教训 E3）
"""
import os
import subprocess
import sys
import tempfile

HOME = os.path.expanduser("~")
CODE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, CODE)
import jobs as J  # noqa: E402
import lib  # noqa: E402
import plat  # noqa: E402
import prconfig  # noqa: E402

PY = prconfig.tool("python")
AGENTS = prconfig.path("launchd.agents_dir") or os.path.join(HOME, "Library/LaunchAgents")
STATE = lib.STATE
UID = os.getuid() if hasattr(os, "getuid") else 0     # launchd 只有 macOS 有，别的系统上 import 本模块不报错（真用会在 main 里退出）
PATH = prconfig.child_path()
PREFIX = prconfig.get("launchd.label_prefix")


def _launchd_jobs():
    """jobs.py 的清单 → launchd 的写法（StartInterval / StartCalendarInterval / RunAtLoad）。"""
    out = {}
    for j in J.jobs("mac"):
        t = j["trigger"]
        d = {"label": f"{PREFIX}.{j['name']}", "args": [j["script"], *j["args"]], "note": j["note"]}
        if t["type"] == "interval":
            d.update(interval=t["every_s"], run_at_load=t.get("run_at_load", False))
        else:
            hh, mm = t["at"].split(":")
            d["cal"] = [{"Hour": int(hh), "Minute": int(mm)}]
        out[j["key"]] = d
    return out


JOBS = _launchd_jobs()


def plist(job, env_extra=None):
    items = [f"<string>{PY}</string>"] + [f"<string>{os.path.join(CODE, a) if a.endswith('.py') else a}</string>" for a in job["args"]]
    env = {"PATH": PATH, "HOME": HOME, "LANG": "zh_CN.UTF-8", "PYTHONUNBUFFERED": "1", **(env_extra or {})}
    envx = "".join(f"<key>{k}</key><string>{v}</string>" for k, v in env.items())
    sched = ""
    if job.get("interval"):
        sched += f"<key>StartInterval</key><integer>{job['interval']}</integer>"
    if job.get("cal"):
        sched += "<key>StartCalendarInterval</key><array>" + "".join(
            "<dict>" + "".join(f"<key>{k}</key><integer>{v}</integer>" for k, v in c.items()) + "</dict>" for c in job["cal"]) + "</array>"
    if job.get("run_at_load"):
        sched += "<key>RunAtLoad</key><true/>"
    out = os.path.join(STATE, f"launchd-{job['label'].split('.')[-1]}.out")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- {job['note']}。说明见 {CODE}/jobs.py -->
<plist version="1.0"><dict>
<key>Label</key><string>{job['label']}</string>
<key>ProgramArguments</key><array>{''.join(items)}</array>
<key>EnvironmentVariables</key><dict>{envx}</dict>
{sched}
<key>ProcessType</key><string>Background</string>
<key>StandardOutPath</key><string>{out}</string>
<key>StandardErrorPath</key><string>{out}</string>
</dict></plist>
"""


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True)


def install(name, env_extra=None, label_suffix=""):
    job = dict(JOBS[name])
    job["label"] += label_suffix
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(AGENTS, job["label"] + ".plist")
    open(path, "w", encoding="utf-8").write(plist(job, env_extra))
    sh("plutil", "-lint", path)
    sh("launchctl", "bootout", f"gui/{UID}/{job['label']}")     # 分开两条命令（经验教训 T5）
    r = sh("launchctl", "bootstrap", f"gui/{UID}", path)
    print(job["label"], "bootstrap rc=", r.returncode, r.stderr.strip()[:120])
    return job["label"]


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd and not plat.is_mac():
        sys.exit(f"install.py 只装 macOS 的 launchd 任务；{plat.label()} 的任务清单见 jobs.py（jobs.py win 打印），由 daily-pilot full schedule install 装")
    if cmd in ("presence", "all"):
        install("presence")
    if cmd in ("schedule", "all"):
        for n in ("midday", "night", "wd-midday", "wd-night"):
            install(n)
    if cmd == "uninstall":
        for n, j in JOBS.items():
            sh("launchctl", "bootout", f"gui/{UID}/{j['label']}")
            p = os.path.join(AGENTS, j["label"] + ".plist")
            if os.path.exists(p):
                os.remove(p)
            print("拆掉", j["label"])
    if cmd == "test":
        day = sys.argv[2]
        tmp = os.path.join(tempfile.gettempdir(), "pcl-test")
        job = {"label": f"{PREFIX}.pc-line-test", "args": ["run.py", "day", day], "run_at_load": True, "note": "电脑线试跑（一次性，跑完拆）"}
        JOBS["test"] = job
        label = install("test", {"PCLINE_BASE": tmp, "PCLINE_INBOX": os.path.join(tmp, "inbox"), "PCLINE_WORK": os.path.join(tmp, "work")})
        print(f"已起，看 {STATE}/launchd-pc-line-test.out 和 run-test.log（试跑的日志不进正式 run.log）；跑完后 install.py untest")
    if cmd == "untest":
        sh("launchctl", "bootout", f"gui/{UID}/{PREFIX}.pc-line-test")
        p = os.path.join(AGENTS, f"{PREFIX}.pc-line-test.plist")
        if os.path.exists(p):
            os.remove(p)
        print("试跑任务已拆")


if __name__ == "__main__":
    main()
