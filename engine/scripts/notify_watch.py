#!/usr/bin/env python3
"""盯手机通知：定时读系统通知列表，只在出现新通知或通知内容更新时输出一行 JSON。
脚本自己盯，不耗模型 token；模型只在有输出时才需要介入。

  notify_watch.py [--interval 2] [--seconds 0] [--pkgs com.tencent.mm,com.ss.android.ugc.aweme] [--include-existing]

  --seconds 0 表示一直跑；--pkgs 不写表示所有 App；包含分身空间的通知（user=999）。
输出字段：t 脚本发现的时间、when 通知自己的时间、latency_s 两者之差（含轮询间隔）、
pkg、user、title、text。微信同一个会话的新消息会更新同一条通知，所以用 key+when+正文 判重。

说明：mobilecli 本身没有读通知的功能，这里用 adb 的 `dumpsys notification --noredact`（只读）。
读到的内容受 App 的通知设置限制：系统里对该 App 关了通知，或 App 设了隐藏消息详情，这里就读不到。
"""
import argparse, json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phonelab import DEV  # 按 phone.connect.order 选在线的（缺省 USB，其次局域网）
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")


def dump():
    p = subprocess.run([ADB, "-s", DEV, "shell", "dumpsys", "notification", "--noredact"],
                       capture_output=True, text=True, errors="ignore", timeout=30)
    return p.stdout


def unwrap(v):
    """dumpsys 把文字包成 `String (内容)` 或 `SpannableString (内容)`，这里取出内容。"""
    m = re.match(r"^\w+ \((.*)\)$", v.strip(), re.S)
    return m.group(1) if m else v.strip()


def parse(text):
    out = []
    for blk in re.split(r"\n(?=\s*NotificationRecord\()", text)[1:]:
        key = re.search(r"\bkey=(\S+)", blk)
        pkg = re.search(r"pkg=(\S+)", blk)
        user = re.search(r"user=UserHandle\{(\d+)\}", blk)
        when = re.search(r"\bwhen=(\d+)", blk)
        title = re.search(r"android\.title=([^\n]*)", blk)
        body = re.search(r"android\.text=([^\n]*)", blk)
        if not (key and pkg):
            continue
        out.append({
            "key": key.group(1), "pkg": pkg.group(1), "user": user.group(1) if user else "?",
            "when": int(when.group(1)) if when else 0,
            "title": (unwrap(title.group(1)) if title else ""), "text": (unwrap(body.group(1)) if body else ""),
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--seconds", type=float, default=0)
    ap.add_argument("--pkgs", default="")
    ap.add_argument("--include-existing", action="store_true")
    a = ap.parse_args()
    PC.need_phone("notify_watch")      # --help 已在 parse_args 里处理；没配手机就在这里干净退出
    want = {x for x in a.pkgs.split(",") if x}
    seen = set()
    first = True
    end = time.time() + a.seconds if a.seconds else None
    while end is None or time.time() < end:
        t_poll = time.time()
        for n in parse(dump()):
            if want and n["pkg"] not in want:
                continue
            sig = (n["key"], n["when"], n["text"])
            if sig in seen:
                continue
            seen.add(sig)
            if first and not a.include_existing:
                continue
            now = time.time()
            n["t"] = round(now, 3)
            n["latency_s"] = round(now - n["when"] / 1000, 2) if n["when"] else None
            print(json.dumps(n, ensure_ascii=False), flush=True)
        first = False
        time.sleep(max(0, a.interval - (time.time() - t_poll)))


if __name__ == "__main__":
    main()
