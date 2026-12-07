#!/usr/bin/env python3
"""steps_read：读一次「小米运动健康」首页的今日步数、卡路里、活动时长，追加到 <数据根>/steps/steps.csv。
安卓 16 把计步传感器的数值遮掉了，没有不碰界面的读法，所以只能打开应用读首页那张卡片。

手动工具，没有定时任务调它（每小时的步数由 collect_hourly.py 读计步服务写进同一个 steps.csv）；想补读首页卡片上的卡路里、活动时长时手动跑。
只适用小米手机的「小米运动健康」（com.mi.health）；要文字识别（imgtools 的 ocr）。

用法：PHONE_ID=main python3 scripts/steps_read.py          读一次（本人正在用手机就跳过）
      PHONE_ID=main python3 scripts/steps_read.py --force  本人正在用手机也照读（手动）

只碰运动健康应用的首页，不打开任何聊天界面。本人正在用手机（亮屏且没锁）时跳过，不打断；读完回桌面并恢复原来的亮灭屏。
csv 列：time,day,steps,kcal,active_min,note
"""
import csv, json, os, re, subprocess, sys, time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import imgtools  # noqa: E402
import unlock  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
C = PC.device(required=False)    # 没配手机时是占位，main 里先 PC.need_phone 干净退出
D = PC.adb_target(C)
PKG = "com.mi.health"


def sh(c, t=30):
    return subprocess.run([ADB, "-s", D, "shell", c], capture_output=True, text=True, timeout=t).stdout


def base_dir():
    return PC.phone_base(C)    # 数据目录名取设备清单里的 label（和 app_pull、capture_pull 同一个）


def to_int(s):
    s = re.sub(r"[^\d]", "", (s or "").replace("O", "0").replace("o", "0"))
    return int(s) if s else None


def parse(nodes):
    """从 OCR 节点里找「步数」下面那个数字（卡路里、步数、活动时长三列并排，数字在标签正下方）。"""
    def label(keys):
        for n in nodes:
            if any(k in n["text"] for k in keys):
                return n
    out = {}
    for key, keys in (("steps", ("步数", "步效", "步数》")), ("kcal", ("卡路里",)), ("active_min", ("活动时长",))):
        lb = label(keys)
        if not lb:
            continue
        cands = [n for n in nodes if re.fullmatch(r"[\dOo,]+", n["text"].strip()) and 0 < n["cy"] - lb["cy"] < 160
                 and abs(n["cx"] - lb["cx"]) < 260]
        if cands:
            near = min(cands, key=lambda n: (n["cy"] - lb["cy"]) + abs(n["cx"] - lb["cx"]) * 0.3)
            out[key] = to_int(near["text"])
    return out


def on_wifi():
    m = re.search(r"\bdev (\w+)", sh("ip -o route get 223.5.5.5 2>/dev/null; true"))
    return bool(m and m.group(1).startswith("wlan"))


def main():
    PC.need_phone("steps_read")
    if not imgtools.have("ocr"):      # 读首页卡片靠文字识别，没有就别去碰手机
        print("[跳过] steps_read：" + imgtools.install_hint("ocr"), flush=True)
        return 0
    force = "--force" in sys.argv
    if not force and not on_wifi():   # 截图每张约 3MB，省流量：不在 Wi-Fi 就等下一个时间点
        print("手机走移动数据，跳过（省流量）", flush=True)
        return 5
    awake, kg = unlock.state(D)
    user_active = awake and not kg
    if user_active and not force:
        print("本人正在用手机，跳过", flush=True)
        return 4
    was_awake = awake
    if not unlock.ensure_unlocked(D):
        print("解不开锁", flush=True)
        return 2
    try:
        sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; sleep 4")
        shot = os.path.join(PC.tmp_dir(), f"steps_{C['key']}.png")
        vals = {}
        for _ in range(4):
            with open(shot, "wb") as f:
                f.write(subprocess.run([ADB, "-s", D, "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
            nodes = json.loads(imgtools.run("ocr", shot, timeout=60) or "[]")
            vals = parse(nodes)
            if vals.get("steps") is not None:
                break
            time.sleep(4)
        os.remove(shot)
    finally:
        sh(f"input keyevent KEYCODE_HOME; am force-stop {PKG}")   # 读完就关：它自带 KeepAliveService 会常驻耗电，计步本身由系统服务做
        if not user_active:
            subprocess.run([sys.executable, os.path.join(HERE, "unlock.py"), "--sleep"], capture_output=True, timeout=30,
                           env=dict(os.environ, PHONE_ID=C["key"]))
    now = datetime.now()
    note = "ok" if vals.get("steps") is not None else "没读到步数"
    out_dir = os.path.join(base_dir(), "steps")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "steps.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "day", "steps", "kcal", "active_min", "note"])
        w.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d"), vals.get("steps", ""),
                    vals.get("kcal", ""), vals.get("active_min", ""), note])
    print(now.strftime("%H:%M:%S"), vals, note, flush=True)
    return 0 if note == "ok" else 3


if __name__ == "__main__":
    sys.exit(main())
