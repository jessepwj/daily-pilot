#!/usr/bin/env python3
"""smoke：新机器冒烟——空的临时 HOME、空的数据目录、PR_LEGACY=0，把 rizhi.py 的入口都跑一遍，确认：
  都能跑完不崩（退出码只能是 0，doctor 可以是 1 = 有红）、不碰作者的真实路径、缺东西时报清楚；
  只 --dry-run，不装任何定时任务，不连手机，不发消息，不调模型。
CI 的每个系统都跑它，本机也能跑：
  python scripts/sched/smoke.py [all|setup|doctor|schedule|run]
退出码：0 全部通过；1 有一步不对。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
RIZHI = os.path.join(REPO, "rizhi.py")


class Smoke:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="rizhi-smoke-")
        self.home = os.path.join(self.root, "home")
        self.data = os.path.join(self.root, "data")
        os.makedirs(self.home)
        os.makedirs(self.data)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PR_", "PR__", "SKEL_", "PCLINE_", "WXL_", "QUERY_")) and k != "PHONE_ID"}
        # 故意不设 PYTHONUTF8 / PYTHONIOENCODING：真用户的 Windows 多半是 GBK 之类的默认编码，rizhi.py 自己要能在那种环境里跑完
        # （它启动时会给自己的子进程设 UTF-8 模式）；这里设了就测不出来了
        for k in ("PYTHONUTF8", "PYTHONIOENCODING"):
            env.pop(k, None)
        env.update(HOME=self.home, USERPROFILE=self.home, PR_LEGACY="0", PR__PATHS__DATA_ROOT=self.data)
        self.env = env
        self.failed = []

    def run(self, title, *args, ok=(0,), expect=(), stdin=None, env=None):
        r = subprocess.run([sys.executable, RIZHI, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=env or self.env, input=stdin, timeout=300, cwd=self.root)
        good = r.returncode in ok and all(e in r.stdout + r.stderr for e in expect)
        print(f"{'ok  ' if good else 'FAIL'} {title}：rizhi.py {' '.join(args)}  （退出码 {r.returncode}）", flush=True)
        if not good:
            self.failed.append(title)
            print((r.stdout + r.stderr)[-3000:], flush=True)
        return r

    def check(self, title, cond, detail=""):
        print(f"{'ok  ' if cond else 'FAIL'} {title}", flush=True)
        if not cond:
            self.failed.append(title)
            if detail:
                print(detail, flush=True)

    # ---------------------------------------------------------------- 各组
    def basics(self):
        self.run("帮助", "--help", expect=("doctor", "schedule", "setup"))
        self.run("任务清单", "jobs", expect=("understand-noon", "tl-serve"))
        d = json.loads(self.run("任务清单（JSON）", "jobs", "--json").stdout)
        self.check("清单里至少 29 个任务", len(d["jobs"]) >= 29, str(len(d["jobs"])))

    def doctor(self):
        self.run("体检（空机器：有红是正常的，不崩就行）", "doctor", "--skip", "adb", ok=(0, 1), expect=("合计：",))
        d = json.loads(self.run("体检（JSON）", "doctor", "--skip", "adb", "--json", ok=(0, 1)).stdout)
        text = json.dumps(d, ensure_ascii=False)
        self.check("体检没有碰外接盘路径", "/Volumes/" not in text)
        reds = [i["text"] for i in d["items"] if i["level"] == "bad"]
        # 没配本人姓名一定是红；定时任务没装：macOS / Windows 上是红，Linux 不自动安装（只预览 crontab），是黄
        self.check("空机器上确实有红（没配本人姓名" + ("" if sys.platform.startswith("linux") else "、没装定时任务") + "），不是静默通过",
                   len(reds) >= (1 if sys.platform.startswith("linux") else 2), "\n".join(reds))

    def setup(self):
        ans = {"owner_name": "林知", "data_dir": self.data, "lines": ["phone", "calls"], "notify": {"kind": "file"}, "asr_api_key": "sk-smoke-not-real"}
        r = self.run("setup（按答案写配置）", "setup", "--answers", "-", stdin=json.dumps(ans, ensure_ascii=False))
        self.check("setup 没把密钥打印出来", "sk-smoke-not-real" not in r.stdout + r.stderr)
        cfg = os.path.join(self.home, ".config", "personal-record", "config.json")
        self.check("配置写在临时 HOME 下", os.path.isfile(cfg), cfg)
        env = dict(self.env)
        env.pop("PR__PATHS__DATA_ROOT")
        d = json.loads(self.run("setup 之后体检", "doctor", "--skip", "adb", "--json", ok=(0, 1), env=env).stdout)
        bad = [i["text"] for i in d["items"] if i["level"] == "bad" and i["group"] in ("配置", "个人类键", "数据盘")]
        self.check("setup 之后配置、个人类键、数据盘三段没有红", not bad, "\n".join(bad))
        self.run("setup 重复跑不出错", "setup", "--answers", "-", stdin=json.dumps(ans, ensure_ascii=False), expect=("没有变化",))

    def schedule(self):
        self.run("定时任务预览（本机系统）", "schedule", "install", "--dry-run", expect=("[dry-run]", "没有写任何系统位置"))
        for plat in ("macos", "windows", "linux"):
            out = os.path.join(self.root, "render-" + plat)
            self.run(f"定时任务预览（{plat} 格式）", "schedule", "install", "--dry-run", "--platform", plat, "--out", out, expect=("[dry-run]",))
            n = len(os.listdir(out)) if os.path.isdir(out) else 0
            self.check(f"{plat} 预览渲染出了文件", n > 10, str(n))
        if sys.platform in ("darwin", "win32"):
            self.run("定时任务状态（只读）", "schedule", "status")
        self.check("预览没有在 HOME 下建 LaunchAgents", not os.path.exists(os.path.join(self.home, "Library", "LaunchAgents")))

    def run_one(self):
        self.run("run --dry-run", "run", "--dry-run", "understand-noon", expect=("run_understand.py",))
        self.run("run 不存在的任务报清楚", "run", "no-such-job", ok=(2,), expect=("没有这个任务",))
        self.run("status", "status")


def main(argv) -> int:
    for st in (sys.stdout, sys.stderr):            # 本脚本自己打印中文：默认编码装不下时（Windows 的 cp1252/GBK 管道）不能崩
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    which = argv[0] if argv else "all"
    sm = Smoke()
    print(f"新机器冒烟：Python {sys.version.split()[0]} / {sys.platform}；临时目录 {sm.root}", flush=True)
    steps = {"basics": sm.basics, "setup": sm.setup, "doctor": sm.doctor, "schedule": sm.schedule, "run": sm.run_one}
    if which == "all":
        for f in steps.values():
            f()
    elif which in steps:
        steps[which]()
    else:
        print(f"不认识的步骤 {which}（可用：all {' '.join(steps)}）")
        return 2
    if sm.failed:
        print(f"\n冒烟失败 {len(sm.failed)} 项：{'；'.join(sm.failed)}")
        return 1
    print("\n冒烟全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
