#!/usr/bin/env python3
"""phone_cleanup：每天清一遍会越攒越大的日志和临时文件（日志必须定时删，每台手机都要）。

清什么：
  手机上（设备清单里每台都清，连不上的跳过；retired 有值的退役手机不碰；只清小米录音机的日志，phone.xiaomi_recorder=true 才有这一项）：
    - 录音机的调试日志 files/debug_log/com.android.soundrecorder.log：超过 10MB 才处理（录音机用追加方式写，清空后继续写，实测不会变稀疏文件）。
      两种录音机行为（2026-10-15 在两台手机上实测）：
        · 新版录音机（如 7.8.9.9）自己按 10MiB 滚动，留 .log.1～.log.3，目录里有 .log.1；滚动点在两行日志之间，不是我们清出来的。
          这种机器日志封顶在约 10MB，不需要清，这里也不清（capture_pull 每小时读 .log.1 + .log，滚走的事件也在）。
        · 旧版录音机（如 7.8.8.2）从来不滚动，每天长约 54～65MB，攒到过 1.1GB，内容全是 `skip sendData` 噪音。这种才清。
      清之前先在手机上 grep 出开始/暂停/恢复/停止事件，并进 <数据根>/audio/.rec_events.json（rec_clock 的 PHONE_GREP / parse_log_lines /
      merge_store），存好了才清；连不上、grep 出错、数据根不在（硬盘没插）、存档写失败，都本次不清，明天再试。
      清空动作本身在手机上和「最后一次增量里有没有新事件」的检查放在同一条命令里，新事件落在抽取和清空之间的空档里不会丢。
  Mac 上：
    - scratch/remote/*.log、*.out 超过 5MB 的只留最后 1MB。

不清什么（交给别处，别在这里重复）：
  - 录音、通话录音、定位文件、应用使用明细：capture_pull.py 拉到外接硬盘、校验一致后才删手机上的。
  - 外接硬盘上的人声音频和原始录音超过 15 天删：daily_publish.py。文字稿、日报、声纹长期留。
  - 手机上本人原有的东西（旧录音、MIUI/debug_log 里 7 月的 bugreport 等）一律不碰。

用法：python3 scripts/phone_cleanup.py            清一遍
      python3 scripts/phone_cleanup.py --dry-run  只列要清什么
"""
import glob, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
DRY = "--dry-run" in sys.argv
PHONE_LOGS = ["/sdcard/Android/data/com.android.soundrecorder/files/debug_log/com.android.soundrecorder.log"]
PHONE_MAX = 10 * 1024 * 1024
MAC_MAX, MAC_KEEP = 5 * 1024 * 1024, 1024 * 1024


def sh(d, c, t=40):
    return subprocess.run([ADB, "-s", d, "shell", c], capture_output=True, text=True, timeout=t).stdout.strip()


def sh_strict(d, c, t=60):
    """和 sh 一样跑 adb shell，但 adb 报错、超时都抛异常（调用方据此「不清」）。"""
    r = subprocess.run([ADB, "-s", d, "shell", c], capture_output=True, text=True, timeout=t)
    if r.returncode != 0:
        raise RuntimeError(f"adb shell 返回 {r.returncode}：{r.stderr.strip()[:200]}")
    return r.stdout


def _marks(out):
    """取命令末尾我们自己回显的 __rc=<grep 返回码> __n=<字节数>，返回 (前面的内容, rc, n)；没有这一行就是命令没跑完。"""
    m = re.search(r"__rc=(\d+) __n=(\d+)\s*$", out)
    if not m:
        raise RuntimeError("手机上的命令没回显结果行：" + out[-200:])
    return out[:m.start()], int(m.group(1)), int(m.group(2))


def save_events_then_clear(d, p, base, dry=False, max_rounds=4):
    """清空前先把日志里的开始/暂停/恢复/停止事件抽出来并进 <base>/audio/.rec_events.json，存好了才清。
    返回 (cleared, 说明)。cleared 为 False 就是没清（说明里写原因）；失败一律不清。"""
    import rec_clock
    pat = rec_clock.PHONE_GREP
    if not os.path.isdir(os.path.join(base, "audio")):
        return False, f"数据根 {base}/audio 不在（外接硬盘没插？），事件存不下来，不清"
    # 第 1 步：数据根在 → 才动手。整份日志只读 [0, n)，grep 的返回码 0 有事件、1 没有、其他是出错。
    t0 = time.time()
    out = sh_strict(d, f"n=$(stat -c %s '{p}') || {{ echo __rc=9 __n=0; exit; }}; "
                       f"head -c $n '{p}' | grep -hE '{pat}'; echo __rc=$? __n=$n", t=240)
    body, rc, n = _marks(out)
    if rc not in (0, 1):
        return False, f"手机上 grep 出错（返回码 {rc}），不清"
    events = rec_clock.parse_log_lines(body)
    if rc == 0 and not events:
        return False, "grep 有输出但一行都没解析出来（日志格式变了？），不清"
    total = len(events)
    if dry:
        return False, f"（试运行）抽到 {total} 条事件，没写存档也没清"
    if events:
        rec_clock.merge_store(base, events, pulled=t0)
    # 第 2 步：清空和「n 之后有没有新事件」在手机上同一条命令里做：没有新事件才清，有就把新事件带回来，存好再来一轮。
    for _ in range(max_rounds):
        t1 = time.time()
        out = sh_strict(d, f"n={n}; m=$(stat -c %s '{p}') || {{ echo __rc=9 __n=0; exit; }}; "
                           f"dl=$(tail -c +$((n+1)) '{p}' | grep -hE '{pat}'); rc=$?; "
                           f"if [ $rc -eq 1 ]; then : > '{p}' && echo __cleared; "
                           f"elif [ $rc -eq 0 ]; then printf '%s\\n' \"$dl\"; fi; echo __rc=$rc __n=$m")
        body, rc, m = _marks(out)
        if rc == 1:
            if "__cleared" in body:
                return True, f"事件已存档（本次抽到 {total} 条），已清空"
            return False, "事件已存档，但手机上清空命令没成功"
        if rc != 0:
            return False, f"清空前检查新事件出错（返回码 {rc}），不清"
        new = rec_clock.parse_log_lines(body)
        if not new:
            return False, "增量 grep 有输出但一行都没解析出来，不清"
        rec_clock.merge_store(base, new, pulled=t1)
        total += len(new)
        n = m
    return False, f"清空前一直有新事件进来（{max_rounds} 轮），事件已存档，本次不清，明天再试"


def clean_phone(name, d, label=None):
    PC.safe_connect(ADB, d, 15)       # d 可能是 USB 序列号（手机不在线时 adb_target 退回的第一个候选）：直接 adb connect 它会在 adb 里造出 `序列号:5555 offline` 的僵尸条目
    if sh(d, "echo ok") != "ok":
        print(f"{name}：连不上，跳过", flush=True)
        return
    for p in PHONE_LOGS:
        size = sh(d, f"stat -c %s '{p}' 2>/dev/null")
        size = int(size) if size.isdigit() else 0
        if size <= PHONE_MAX:
            print(f"{name}：{os.path.basename(p)} {size / 1e6:.1f}MB，不用清", flush=True)
            continue
        rolled = sh(d, f"stat -c %s '{p}.1' 2>/dev/null")
        if rolled.isdigit() and size <= 2 * PHONE_MAX:
            # 录音机自己会滚动（.log.1 是它滚出来的），超过 10MB 只可能是滚动前的一行之差；不清，清了反而会丢还没抽的事件
            print(f"{name}：{os.path.basename(p)} {size / 1e6:.1f}MB，录音机自己会滚动（有 .log.1），不清", flush=True)
            continue
        try:
            ok, msg = save_events_then_clear(d, p, os.path.join(PC.phones_root(), label or name), dry=DRY)
        except Exception as e:
            ok, msg = False, f"抽事件出错 {type(e).__name__}: {e}，不清"
        print(f"{name}：{os.path.basename(p)} {size / 1e6:.0f}MB，{msg}", flush=True)


XIAOMI_AUDIO_DIRS = ["/sdcard/Android/data/com.android.soundrecorder/files", "/sdcard/MIUI/sound_recorder/call_rec",
                     "/sdcard/MIUI/sound_recorder/app_rec", "/sdcard/Android/data/com.android.soundrecorder/files/call_rec",
                     "/sdcard/Android/data/com.android.soundrecorder/files/app_rec"]
GPSLOGGER_DIR = "/sdcard/Android/data/com.mendhak.gpslogger/files"


def audio_dirs():
    """要查「已拉取却留在手机上」的目录：小米录音机、GPSLogger 各自开了才查（App 自己的文件由 App 按确认协议清）。"""
    return (XIAOMI_AUDIO_DIRS if PC.xiaomi_recorder() else []) + ([GPSLOGGER_DIR] if PC.gpslogger() else [])


def since_epoch(label):
    """起点之后产生的才算「我们的」记录；更早的是本人原有的，不碰也不报。起点记在 scratch/device_since.json（每台手机一项），
    没有就把第一次跑的时刻记下来当起点（试运行不写）。"""
    import datetime as dt, json
    path = os.path.join(ROOT, "scratch", "device_since.json")
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    v = data.get(label)
    if not v:
        v = time.strftime("%Y-%m-%d %H:%M:%S")
        if not DRY:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                data[label] = v
                json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            except OSError:
                pass
    return int(dt.datetime.strptime(v, "%Y-%m-%d %H:%M:%S").timestamp())


def check_leftover(name, d, label):
    """手机上起点之后产生、超过 2 天还没被拉走删掉的录音和定位文件：说明拉取任务没跑成，飞书提醒本人（防止悄悄攒着）。"""
    import time
    since, now, left = since_epoch(label), int(time.time()), []
    for dd in audio_dirs():
        for ln in sh(d, f"cd '{dd}' 2>/dev/null && stat -c '%Y|%n' * 2>/dev/null; true").splitlines():
            t, _, n = ln.partition("|")
            if t.isdigit() and int(t) >= since and now - int(t) > 2 * 86400 and n.lower().endswith((".mp3", ".m4a", ".aac", ".wav", ".csv", ".gpx")):
                left.append(n)
    if left:
        print(f"{name}：有 {len(left)} 个超过 2 天的记录文件还留在手机上（{left[0]} 等），拉取任务可能没跑成", flush=True)
        if not DRY:
            PC.notify(f"【手机清理】{name}上有 {len(left)} 个超过 2 天的记录文件没被拉走删除，拉取任务可能没跑成，看 scratch/remote/ 下的日志。",
                      f"cleanup-leftover-{label}-{time.strftime('%Y%m%d')}")
    else:
        print(f"{name}：没有已拉取却留在手机上的记录文件", flush=True)


def clean_mac():
    for p in glob.glob(os.path.join(ROOT, "scratch", "remote", "*.log")) + glob.glob(os.path.join(ROOT, "scratch", "remote", "*.out")):
        size = os.path.getsize(p)
        if size > MAC_MAX:
            if not DRY:
                with open(p, "rb") as f:
                    f.seek(-MAC_KEEP, os.SEEK_END)
                    tail = f.read()
                with open(p, "wb") as f:
                    f.write(tail)
            print(f"Mac：{'（试运行）' if DRY else ''}截短 {os.path.basename(p)}，{size / 1e6:.1f}MB → 1MB", flush=True)


def clean_old_scratch():
    """Mac 上的临时产物：scratch/debug 里超过 30 天的删；2026-10-14 起 scratch 里的调试和测试产物移到外接硬盘
    <手机>/_scratch-archive/<日期>/，那里超过 30 天的整个日期目录删（本人 2026-10-14 同意「移到外接硬盘，留一个月再删」）。"""
    import shutil, time
    cut = time.time() - 30 * 86400
    dbg = os.path.join(ROOT, "scratch", "debug")
    for root, _, files in os.walk(dbg):
        for f in files:
            fp = os.path.join(root, f)
            if os.path.getmtime(fp) < cut:
                if not DRY:
                    os.remove(fp)
                print(f"Mac：{'（试运行）' if DRY else ''}删 30 天前的调试产物 {f}", flush=True)
    try:
        arch = os.path.join(PC.phones_root(), "_scratch-archive")
    except Exception:       # 数据根没配
        arch = ""
    if arch and os.path.isdir(arch):
        for d in sorted(os.listdir(arch)):
            fp = os.path.join(arch, d)
            if os.path.isdir(fp) and os.path.getmtime(fp) < cut:
                if not DRY:
                    shutil.rmtree(fp)
                print(f"外接硬盘：{'（试运行）' if DRY else ''}删 30 天前的归档 {d}", flush=True)


def main():
    if not PC.all_devices():
        print("[跳过] 手机上的清理：没配手机（设备清单是空的）", flush=True)
    for k, v in PC.all_devices().items():
        if v.get("retired"):         # 退役的手机（devices.json 里 retired 有值）不连、不清、不提醒：连它只会在 adb 里留下僵尸条目、对着没人管的手机发「没拉走」的提醒
            continue
        try:
            d = PC.adb_target(v, ADB)
            if not d:
                continue
            if PC.xiaomi_recorder():     # 清的是小米录音机的调试日志
                clean_phone(v["name"], d, v["label"])
            check_leftover(v["name"], d, v["label"])
        except Exception as e:
            print(f"{v['name']}：出错 {type(e).__name__}: {e}", flush=True)
    clean_mac()
    clean_old_scratch()


if __name__ == "__main__":
    main()
