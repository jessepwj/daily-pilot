#!/usr/bin/env python3
"""微信分身「发现」页读屏检查（真机，只读）：候选里「听一听」「看一看」各是各的，没有一个名字同时带两个入口。
2026-10-12 查出的毛病：微信主页是翻页容器，四个标签页的视图都在树里、都标着可见；不在「微信」标签时，聊天列表的行还标着可点击，
和发现页的文字行错位——一个框盖住「听一听」加半个「扫一扫」，go 想点「看一看」点不进去。修法在 vtree.fuse 的 chat_list_classes（只在底栏当前标签不是第一个时丢聊天列表行）。
用法：python3 scripts/wx_discover_check.py    先 wx tab 发现，读屏，检查，再回「微信」标签。输出末尾 WXDISCOVER OK 或 WXDISCOVER FAIL。"""
import os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
PC.need_phone("wx_discover_check.py")  # 没配手机：打印「[跳过]」退出 0
PH = [sys.executable, os.path.join(HERE, "ph.py")]


def run(*a, t=90):
    p = subprocess.run(PH + list(a), capture_output=True, text=True, timeout=t)
    return p.stdout + p.stderr


run("wx", "open")
run("wx", "tab", "发现")
time.sleep(2.5)
out = ""
for _ in range(3):  # 标签切换偶尔晚一拍或被吞：没看到「发现★」就再切再读（最多三次）
    out = run("audit")
    if re.search(r"发现★", out):
        break
    run("wx", "tab", "发现")  # 标签没切过去（点击偶发被吞）：再切一次
    time.sleep(2.5)
names = [re.sub(r"\s{2,}.*", "", l[12:]).strip() for l in out.splitlines() if re.match(r"^e\d+\s", l)]
problems = []
if not any("发现★" in n for n in names):
    problems.append("底栏「发现」没带选中标记（★）")
for want in ("朋友圈", "视频号", "听一听", "看一看", "搜一搜"):
    if not any(n.startswith(want) for n in names):
        problems.append(f"候选里没有「{want}」")
for n in names:
    if "听一听" in n and "看一看" in n or "扫一扫" in n and "直播" in n:
        problems.append(f"一个名字里带了两个入口：{n}")
run("wx", "tab", "微信")
print("候选：" + " | ".join(names[:22]))
print("WXDISCOVER OK" if not problems else "WXDISCOVER FAIL：" + "；".join(problems))
sys.exit(0 if not problems else 1)
