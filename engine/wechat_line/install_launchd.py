#!/usr/bin/env python3
"""微信线 · 在 macOS 上安装/卸载 launchd 任务（只动 <launchd.label_prefix>.wxl-* 这几个，不碰别的）。

  install_launchd.py install [--dry-run]    写 plist 并 bootstrap（--dry-run 只打印 plist，不写不装）
  install_launchd.py uninstall              bootout 并删 plist
  install_launchd.py status

任务清单和时刻来自 jobs.py（读 schedule.lines.wechat）。整套 Daily Pilot 的定时任务统一由 `daily-pilot full schedule install` 按配置生成，
这个文件是微信线单独装的备用入口（只在 macOS 上有用；没装微信线 wechat.mode 留空时拒绝安装）。

launchd 的坑：直接用 python 起 py 脚本，不经 sh 外壳（文稿目录里的脚本经 /bin/bash 会被 macOS 隐私保护静默拦下）；PATH 里要有 node（claude 是 node 脚本）；
手动跑通不算数，要用 launchctl kickstart 走和定时同一条路径验证；别手动删了重建 launchd 的日志文件。
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs as jobs_mod  # noqa: E402
import wxl_config as wc  # noqa: E402
import prconfig  # noqa: E402  （wxl_config 已把 <仓库>/scripts 放进 sys.path 末尾）

SCRIPT = str(jobs_mod.RUN_LINE)


def agents_dir():
    return prconfig.path("launchd.agents_dir") or os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")


def label(n):
    return f"{prconfig.get('launchd.label_prefix', 'app.dailypilot.full')}.wxl-{n}"


def plist(job):
    py = prconfig.tool("python")
    path = prconfig.child_path(skip=("~/.local/npm-global/bin",))
    h, m = [int(x) for x in job["at"].split(":")]
    argv = "".join(f"    <string>{a}</string>\n" for a in [py, SCRIPT] + job["argv"])
    log = wc.log_dir() / f"{job['name']}.log"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label(job['name'])}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>{path}</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
{argv}  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>{h}</integer><key>Minute</key><integer>{m}</integer></dict>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True)


def main():
    args = sys.argv[1:]
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    cmd = args[0] if args else "status"
    if cmd == "install" and not wc.enabled():
        print("微信线没装（wechat.mode 留空），不装定时任务。")
        return 2
    if sys.platform != "darwin" and not dry:
        print("launchd 只有 macOS 有；别的平台用 daily-pilot full schedule install。")
        return 2
    uid = os.getuid() if hasattr(os, "getuid") else 0
    jobs = jobs_mod.jobs()
    if cmd == "install" and not dry:
        os.makedirs(wc.log_dir(), exist_ok=True)
    for job in jobs:
        n = job["name"]
        path = os.path.join(agents_dir(), label(n) + ".plist")
        if cmd == "install":
            if dry:
                print(f"# {path}\n{plist(job)}")
                continue
            sh("launchctl", "bootout", f"gui/{uid}/{label(n)}")      # 单独一条，不和 bootstrap 写在一起（T5）
            open(path, "w", encoding="utf-8").write(plist(job))
            r = sh("launchctl", "bootstrap", f"gui/{uid}", path)
            print(n, "bootstrap", r.returncode, r.stderr.strip())
        elif cmd == "uninstall":
            sh("launchctl", "bootout", f"gui/{uid}/{label(n)}")
            if os.path.exists(path):
                os.remove(path)
            print(n, "removed")
        else:
            r = sh("launchctl", "print", f"gui/{uid}/{label(n)}")
            print(n, "loaded" if r.returncode == 0 else "not loaded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
