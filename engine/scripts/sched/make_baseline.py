#!/usr/bin/env python3
"""make_baseline：从自用版的 launchd plist 目录生成脱敏的基线快照 selfuse_baseline.json（只留名字、脚本相对路径、参数、触发条件）。

给维护 Daily Pilot 的人用：自用版的定时任务改了以后重新生成一份，test_sched_jobs.py 就会指出 jobs.py 里哪个任务和自用版对不上。
  python3 scripts/sched/make_baseline.py --plists <含 *.plist 的目录> --label-prefix <自用版标签前缀> [--extra-json 额外任务.json]
--extra-json：只装在自用机 LaunchAgents、目录里没有 plist 的任务，格式同输出里的 tasks。
"""
import argparse
import glob
import json
import os
import plistlib
import re
import sys

MARKERS = (("/scripts/wechat_line/", "wechat_line/"), ("/pcline/", "pcline/"), ("/scripts/", "scripts/"))


def load_plist(path):
    raw = open(path, "rb").read()
    try:
        return plistlib.loads(raw)
    except Exception:       # 有的 plist 的 XML 注释里带了 "--"，不合法；去掉注释再读
        return plistlib.loads(re.sub(rb"<!--.*?-->", b"", raw, flags=re.S))


def rel_script(path):
    for marker, rel in MARKERS:
        if marker in path:
            return rel + path.split(marker, 1)[1]
    raise SystemExit(f"认不出脚本路径：{path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plists", required=True)
    ap.add_argument("--label-prefix", required=True)
    ap.add_argument("--extra-json")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "selfuse_baseline.json"))
    a = ap.parse_args()
    tasks = {}
    pre = a.label_prefix.rstrip(".") + "."
    for f in sorted(glob.glob(os.path.join(a.plists, "*.plist"))):
        d = load_plist(f)
        if not d["Label"].startswith(pre):
            continue
        pa = d["ProgramArguments"]
        e = {"script": rel_script(pa[1]), "args": pa[2:]}
        if "StartInterval" in d:
            e["interval"] = d["StartInterval"]
        if "StartCalendarInterval" in d:
            sci = d["StartCalendarInterval"]
            sci = sci if isinstance(sci, list) else [sci]
            e["calendar"] = [[x.get("Hour"), x.get("Minute")] for x in sci]
        if d.get("RunAtLoad"):
            e["run_at_load"] = True
        if d.get("KeepAlive"):
            e["keep_alive"] = True
        tasks[d["Label"][len(pre):]] = e
    if a.extra_json:
        tasks.update(json.load(open(a.extra_json, encoding="utf-8")))
    doc = {"_说明": "自用版 launchd 任务的基线快照（脱敏：只留名字、脚本相对路径、参数、触发条件）。test_sched_jobs.py 用它核对：缺省配置下 jobs.py 渲染出的任务和自用版逐项一致。"
                  "由 make_baseline.py 从自用版的 plist 目录生成。",
           "tasks": tasks}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print(f"写了 {len(tasks)} 个任务到 {a.out}")


if __name__ == "__main__":
    sys.exit(main())
