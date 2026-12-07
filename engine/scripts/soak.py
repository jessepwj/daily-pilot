#!/usr/bin/env python3
"""浸泡测试：只读的混合操作连跑几轮，看稳定性（成功率、耗时分布、哪里掉链子）。不点赞、不关注、不发送、不输入到任何聊天。
用法：python3 scripts/soak.py [轮数]   结果追加到 scratch/soak.jsonl，最后打印汇总。"""
import json, os, subprocess, sys, time, statistics
import prconfig
import phone_conf as PC
PC.need_phone("soak.py")  # 没配手机：打印「[跳过]」退出 0
HERE = os.path.dirname(os.path.abspath(__file__))
PH = [sys.executable, os.path.join(HERE, "ph.py")]
os.environ["PATH"] = os.path.dirname(prconfig.tool("adb")) + os.pathsep + os.environ["PATH"]
WORDS = ["SPSS", "问卷分析", "数据分析", "回归分析", "论文统计", "量表信度"]
rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
rows = []


def run(name, cmd, expect, codes=(0,), timeout=120):
    t = time.time()
    try:
        p = subprocess.run(PH + cmd, capture_output=True, text=True, timeout=timeout)
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        out, rc = "TIMEOUT", -9
    dt = time.time() - t
    ok = rc in codes and any(e in out for e in expect)
    rows.append({"name": name, "ok": ok, "rc": rc, "s": round(dt, 1), "t": time.strftime("%F %T")})
    print(f"{'✓' if ok else '✗'} {name:<22} rc={rc:<3}{dt:>6.1f}s", flush=True)
    if not ok:
        print("   ", " | ".join(l for l in out.splitlines() if l.strip())[:200], flush=True)
    return ok


for i in range(rounds):
    w = WORDS[i % len(WORDS)]
    print(f"--- 第 {i + 1} 轮 词={w}")
    run("小红书 深链搜索", ["xhs-search", w, "--show", "2"], ["深链已打开"])
    run("小红书 go 开笔记", ["go", "open the first note in the search results", "--steps", "3", "--show", "2"], ["认为已完成", "不确定是否完成", "到此为止"], (0, 6))
    run("小红书 tab 我", ["tab", "小红书", "我", "--show", "2"], ["已点「我」"])
    run("小红书 tab 消息", ["tab", "小红书", "消息", "--show", "2"], ["已点「消息」"])
    run("抖音 深链搜索词", ["goto", "抖音", "搜索词", w, "--show", "2"], ["深链已打开"])
    run("抖音 tab 首页(OCR)", ["tab", "抖音", "首页", "--show", "2"], ["已点「首页」"])
    run("抖音 tab 消息", ["tab", "抖音", "消息", "--show", "2"], ["已点「消息」"])
    run("微信 wx unread", ["wx", "unread"], ["wx 列表"])
    run("微信 wx chat 文件传输助手", ["wx", "chat", "文件传输助手"], ["wx 会话"])
    subprocess.run(PH + ["home"], capture_output=True); time.sleep(1.2)
    run("桌面 go 设置WLAN", ["go", "open the WLAN settings page (inside the Settings app)", "--steps", "5", "--show", "2"], ["认为已完成", "不确定是否完成"], (0, 6))
    subprocess.run(PH + ["home"], capture_output=True)
    time.sleep(1.0)

with open(os.path.join(HERE, "..", "scratch", "soak.jsonl"), "a", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"\n通过 {sum(r['ok'] for r in rows)}/{len(rows)}")
by = {}
for r in rows:
    by.setdefault(r["name"], []).append(r["s"])
for k, v in by.items():
    print(f"{k:<24} n={len(v)} 中位 {statistics.median(v):.1f}s 最长 {max(v):.1f}s")
