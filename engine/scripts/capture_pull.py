#!/usr/bin/env python3
"""capture_pull：把手机上攒的个人记录按需拉到电脑的数据盘。不定时，想要时手动跑：

  python3 scripts/capture_pull.py            拉应用使用明细和定位记录
  python3 scripts/capture_pull.py --dry-run  只看会拉什么，不写不删
  python3 scripts/capture_pull.py --import <dumpsys 输出文件>  把以前存下的 usagestats 输出合并进来

拉什么：
- 应用使用明细：`dumpsys usagestats --checkin`（磁盘上约 10 天）加 `dumpsys usagestats`（最近 24 小时，补上还没落盘的当天），
  原文压缩存 usage/raw/，解析出打开/切走、亮灭屏、解锁、通知事件，按天合并去重存 usage/events/YYYY-MM-DD.csv。
  手机只留约 10 天，所以至少一周拉一次，否则中间会断档（脚本会提示）。
  坑：`--checkin` 是增量的，系统把输出过的日文件标成已读（改名加 -c），下次不再给；所以原文一拿到就先落盘，
  也别在别处随手跑 `dumpsys usagestats --checkin`，否则那几天的明细就只在那次输出里了（可用 --import 补进来）。
- 定位记录（配置 phone.gpslogger=true 才拉）：GPSLogger 每天一个 CSV/GPX 文件，拉到 location/。校验一致后删掉手机上今天以前的文件
  （拉了就可以删除，只限这类记录文件）；今天的文件还在写，只复制不删。
- 录音：App 自己的全天录音（rec/ 目录）一直拉。小米自带录音机的全天录音（MP3 低档，崩了也不坏），以及电话和微信等应用通话的自动录音，
  只有配置 phone.xiaomi_recorder=true 才拉，拉到 audio/<来源>/。
  校验一致后删手机上的；录音机正在录的那个文件增量追加成本地 .partial（只拉新增的字节），手机上不删，录完再补齐改名。
  不区分 Wi-Fi 和移动数据、不设流量上限（App 录音一天约 200MB）；每个文件先拉到 .pulling、校验过才改名，
  移动数据下断了下次接着重拉。不想拉录音加 --no-audio；只想在 Wi-Fi 下拉加 --wifi-only；定时任务用 --throttle（3 小时内「完整」拉过就跳过）。

出错怎么办（2026-11-10 起）：每个文件各自处理，一个失败（adb 报错、超时、校验不一致、写盘出错）不拦后面的：清掉它的 .pulling 半成品、记下原因、接着拉下一个，
App 录音（全天主录）先拉、小米录音机和通话录音后拉，后者出什么事都拦不住前者；连续 3 个失败就停手（手机多半走远了，再试每个文件都要等超时）。
一轮结束打印「拉取汇总」（成功几个、没拉成几个、哪些），有没拉成的退出码是 3（=不完整，0 = 完整；其他 = 脚本自己崩了）。
.audio_last_pull.json 的 last 只在「完整」的一轮才更新，--throttle 看的就是它：不完整的一轮不算「3 小时内拉过」，下一次定时任务照常重拉；
文件里另有 attempt（这轮几点结束）、complete、pulled（这轮拉到几个）、failed（没拉成的）。开跑前清掉上次崩溃留下的陈旧 .pulling（10 分钟没人写、且没有别的 capture_pull 在跑）。

存到：<数据根>/个人记录/手机/<设备清单里的 label>/。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import csv, datetime as dt, gzip, hashlib, json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phonelab import DEV  # noqa: E402  自动选 USB 或 Tailscale 远程
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
GPS_DIR = "/storage/emulated/0/Android/data/com.mendhak.gpslogger/files"
# 录音机文件只有这些目录（HyperOS 录音机把自己录的放在 Android/data 下，通话录音的位置等真实通话后再核实）
AUDIO_DIRS = {
    "recorder": "/sdcard/Android/data/com.android.soundrecorder/files",
    "call": "/sdcard/MIUI/sound_recorder/call_rec",
    "app_call": "/sdcard/MIUI/sound_recorder/app_rec",
    "call2": "/sdcard/Android/data/com.android.soundrecorder/files/call_rec",
    "app_call2": "/sdcard/Android/data/com.android.soundrecorder/files/app_rec",
}
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".aac", ".amr", ".opus", ".ogg")
KEEP_TYPES = {
    "ACTIVITY_RESUMED", "ACTIVITY_PAUSED", "ACTIVITY_STOPPED",
    "SCREEN_INTERACTIVE", "SCREEN_NON_INTERACTIVE", "KEYGUARD_SHOWN", "KEYGUARD_HIDDEN",
    "NOTIFICATION_INTERRUPTION", "NOTIFICATION_SEEN", "SHORTCUT_INVOCATION",
}
FIELDS = ["time", "ms", "user", "type", "package", "class"]
DRY = "--dry-run" in sys.argv


def sh(cmd, binary=False):
    r = subprocess.run([ADB, "-s", DEV, "shell", cmd], capture_output=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"adb shell {cmd!r} 失败：{r.stderr.decode(errors='replace')[:200]}")
    return r.stdout if binary else r.stdout.decode("utf-8", errors="replace")


def device_label():
    return PC.device(required=False)["label"]     # 数据目录名取设备清单里的 label（和 app_pull、phone_extra 同一个）


def parse_events(text):
    """两种格式：checkin 是 time=<毫秒>，默认 dump 是 time="YYYY-MM-DD HH:MM:SS"（本地时间，只到秒）。"""
    user, rows = "0", []
    for line in text.splitlines():
        m = re.match(r"\s*user=(\d+)", line)
        if m:
            user = m.group(1)
            continue
        m = re.search(r'time=(?:(\d{13})|"([^"]+)") type=(\w+)(?: package=(\S+))?(?: class=(\S+))?', line)
        if not m or m.group(3) not in KEEP_TYPES:
            continue
        ms_raw, local, typ, pkg, cls = m.groups()
        if ms_raw:
            ms = int(ms_raw)
        else:
            ms = int(dt.datetime.strptime(local, "%Y-%m-%d %H:%M:%S").timestamp() * 1000)
        t = dt.datetime.fromtimestamp(ms / 1000)
        rows.append({"time": t.strftime("%Y-%m-%d %H:%M:%S"), "ms": ms if ms_raw else "",
                     "user": user, "type": typ, "package": pkg or "", "class": cls or ""})
    return rows


def merge_day(path, rows):
    """按 (秒, user, type, package, class) 去重；同一事件两种来源都有时留带毫秒的。"""
    merged = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                merged[(r["time"], r["user"], r["type"], r["package"], r["class"])] = r
    before = len(merged)
    for r in rows:
        k = (r["time"], r["user"], r["type"], r["package"], r["class"])
        if k not in merged or (r["ms"] and not merged[k]["ms"]):
            merged[k] = r
    if not DRY:
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(sorted(merged.values(), key=lambda r: (r["time"], str(r["ms"]))))
    return len(merged) - before


def pull_usage(base, texts=None):
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    raw_dir, ev_dir = os.path.join(base, "usage", "raw"), os.path.join(base, "usage", "events")
    old_days = sorted(f[:10] for f in os.listdir(ev_dir)) if os.path.isdir(ev_dir) else []
    if texts is None:
        # 先拿 checkin 并立刻落盘（它是一次性的），再拿默认 dump
        texts = {"checkin": sh("dumpsys usagestats --checkin")}
        if not DRY:
            os.makedirs(raw_dir, exist_ok=True)
            with gzip.open(os.path.join(raw_dir, f"{stamp}-checkin.txt.gz"), "wt", encoding="utf-8") as f:
                f.write(texts["checkin"])
        texts["default"] = sh("dumpsys usagestats")
    rows = []
    for name, text in texts.items():
        if not DRY and not os.path.exists(os.path.join(raw_dir, f"{stamp}-{name}.txt.gz")):
            os.makedirs(raw_dir, exist_ok=True)
            with gzip.open(os.path.join(raw_dir, f"{stamp}-{name}.txt.gz"), "wt", encoding="utf-8") as f:
                f.write(text)
        rows += parse_events(text)
    if not rows:
        print("应用使用：没解析到事件，检查 dumpsys 输出格式是否变了")
        return
    by_day = {}
    for r in rows:
        by_day.setdefault(r["time"][:10], []).append(r)
    if not DRY:
        os.makedirs(ev_dir, exist_ok=True)
    added = {d: merge_day(os.path.join(ev_dir, f"{d}.csv"), rs) for d, rs in sorted(by_day.items())}
    days = sorted(by_day)
    new = "、".join(f"{d[5:]} {n} 条" for d, n in added.items() if n) or "无"
    print(f"应用使用：手机上有 {days[0]} 到 {days[-1]}，共 {len(days)} 天；新增事件 {new}")
    if old_days and old_days[-1] < days[0] and "import" not in texts:
        print(f"  注意：上次拉到 {old_days[-1]}，这次最早 {days[0]}，中间断档了（手机只留约 10 天）")


def sha256_local(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- 一轮拉取的账：单个文件失败不拦后面的（2026-11-10：一个通话录音 adb pull 失败，整轮崩掉，App 全天录音一个没拉） ----
INCOMPLETE_EXIT = 3        # 退出码：这一轮有没拉成的（0 = 完整）
MAX_CONSEC_FAIL = 3        # 连续这么多个失败就停手：手机多半走远了，再试每个文件都要等超时
PULL_TIMEOUT = 1800        # 单个文件 adb pull 最长等多久（秒）
RETRY_WAIT = 8             # adb pull 报错后隔几秒再试一次（链路抖一下常能过）
STALE_PULLING_SEC = 600    # .pulling 半成品这么久没被写，才认定是上次崩溃留下的
PULLED = 0                 # 这一轮拉到并校验过的文件数
FAILED = []                # 这一轮没拉成的："来源/文件名：原因"
_consec = 0


class Mismatch(RuntimeError):
    """拉下来的文件和手机上的 sha256 对不上。"""


PULL_ERRORS = Exception    # 拉一个文件时抛的任何异常（adb 报错、超时、写盘出错、解析不了…）都算「这个没拉成」，不能让它带崩整轮


def describe(e):
    """一句人话：这个异常是什么原因（adb 报错带上它的 stderr 末尾）。"""
    if isinstance(e, subprocess.CalledProcessError):
        err = (e.stderr or b"")
        err = err.decode("utf-8", errors="replace") if isinstance(err, bytes) else str(err)
        last = (err.strip().splitlines() or [""])[-1]
        return f"adb 退出码 {e.returncode}：{last[:160] or '没有输出'}"
    if isinstance(e, subprocess.TimeoutExpired):
        return f"超时（{int(e.timeout)} 秒没完）"
    if isinstance(e, Mismatch):
        return "校验不一致（拉取中途手机上的文件变了，或传输不全）"
    return f"{type(e).__name__}: {str(e)[:120]}"


def note_ok():
    global PULLED, _consec
    PULLED += 1
    _consec = 0


def note_fail(label, e):
    """记一个没拉成的（label 是「来源/文件名」）。"""
    global _consec
    why = e if isinstance(e, str) else describe(e)
    FAILED.append(f"{label}：{why}")
    _consec += 1
    print(f"  {label} 没拉成（{why}），已清掉半成品，继续下一个", flush=True)


def giving_up():
    """连续失败太多就别再试了（一次只提示一回）。"""
    if _consec >= MAX_CONSEC_FAIL:
        if not any(x.startswith("(停手)") for x in FAILED):
            FAILED.append(f"(停手)连续 {MAX_CONSEC_FAIL} 个失败，手机多半连不稳或走远了，这一轮剩下的不拉了，下次定时任务再来")
            print("  " + FAILED[-1][len("(停手)"):], flush=True)
        return True
    return False


def rm_quiet(path):
    try:
        os.remove(path)
    except OSError:
        pass


def pull_verified(remote, local, label):
    """拉一个文件并校验：先拉到 local.pulling，和手机上的 sha256 一致才改成正式名。成功返回 True；
    没拉成（adb 报错、超时、校验不一致、写盘出错）返回 False：半成品清掉、原因记进 FAILED，由调用方接着拉下一个。
    adb 报错（不是超时）先隔几秒重试一次；校验不一致不重试（文件多半还在被写，下一轮再来）。"""
    tmp = local + ".pulling"
    try:
        for attempt in (1, 2):
            try:
                subprocess.run([ADB, "-s", DEV, "pull", "-a", remote, tmp], capture_output=True, timeout=PULL_TIMEOUT, check=True)
                break
            except subprocess.CalledProcessError:
                if attempt == 2:
                    raise
                time.sleep(RETRY_WAIT)
        if sha256_local(tmp) != sh(f"sha256sum '{remote}'").split()[0]:
            raise Mismatch()
        os.replace(tmp, local)
    except PULL_ERRORS as e:
        rm_quiet(tmp)
        note_fail(label, e)
        return False
    note_ok()
    return True


def other_capture_running():
    """别的 capture_pull.py 进程在不在跑（不含自己）。"""
    return bool(PC.process_running(r"capture_pull\.py"))


def clean_stale_pulling(base):
    """清掉上次崩溃、被杀留下的 .pulling 半成品（audio/*/ 和 location/ 下）。只在没有别的 capture_pull 在跑、且文件 10 分钟没再被写时才清，
    正在拉的不碰。半成品留着有害：处理流程和「这天有几个录音没转写」的检查会把它当成一个录音文件（11-10 就因此多算了一个）。返回清掉的个数。"""
    if other_capture_running():
        return 0
    now, n = time.time(), 0
    dirs = [os.path.join(base, "location")]
    audio = os.path.join(base, "audio")
    if os.path.isdir(audio):
        dirs += [os.path.join(audio, d) for d in sorted(os.listdir(audio))]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if not name.endswith(".pulling") or not os.path.isfile(p):
                continue
            try:
                if now - os.path.getmtime(p) < STALE_PULLING_SEC:
                    continue
                if not DRY:
                    os.remove(p)
                n += 1
                print(f"  清掉上次留下的半成品：{os.path.relpath(p, base)}" + ("（试运行，没删）" if DRY else ""), flush=True)
            except OSError:
                pass
    return n


def app_primary():
    """全天录音和定位已经由自写 App 负责（10-15 19:30 起；标记文件 scratch/remote/app_rec_primary<后缀>，和 phone_health.py 同一个）：
    小米录音机、GPSLogger 不在录是正常的，不再提示「没在录」，免得看日志的人以为出了事（10-16 凌晨的日志就这样误报了两句）。"""
    suf = PC.device(required=False)["suffix"]
    return os.path.exists(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scratch", "remote", f"app_rec_primary{suf}"))


def pull_location(base):
    listing = sh(f"ls {GPS_DIR} 2>/dev/null || true").split()      # 目录不在（应用数据被清过）当没有记录，不报错
    files = [f for f in listing if re.fullmatch(r"\d{8}\.(csv|gpx)", f)]
    if not files:
        print("定位：GPSLogger 没有记录文件（定位已由 App 负责，正常）" if app_primary() else "定位：手机上没有 GPSLogger 记录文件（GPSLogger 没在记？）")
        return
    today = dt.date.today().strftime("%Y%m%d")
    loc_dir = os.path.join(base, "location")
    pulled, deleted = [], []
    for name in sorted(files):
        if giving_up():
            break
        remote, local = f"{GPS_DIR}/{name}", os.path.join(loc_dir, name)
        if DRY:
            pulled.append(name)
            continue
        os.makedirs(loc_dir, exist_ok=True)
        if not pull_verified(remote, local, f"location/{name}"):
            continue          # 没拉成（原因已记）：手机上的不删，下一轮再拉
        pulled.append(name)
        if name[:8] < today:
            try:
                sh(f"rm {remote}")
                deleted.append(name)
            except PULL_ERRORS as e:
                note_fail(f"location/{name}（删手机上的）", e)
    print(f"定位：拉了 {len(pulled)} 个文件（{', '.join(pulled)}）；校验后删掉手机上 {len(deleted)} 个今天以前的" +
          ("（试运行，没拉没删）" if DRY else ""))


def fetch(remote, part):
    """把手机文件同步到本地 part：本地已有的前缀和手机一致就只拉后面新增的字节，否则整个重拉。"""
    rsize = int(sh(f"stat -c %s '{remote}'").strip())
    lsize = os.path.getsize(part) if os.path.exists(part) else 0
    if 0 < lsize <= rsize:
        head = sh(f"head -c {lsize} '{remote}' | sha256sum").split()[0]
        if head == sha256_local(part):
            if lsize < rsize:
                with open(part, "ab") as f:
                    subprocess.run([ADB, "-s", DEV, "exec-out", f"tail -c +{lsize + 1} '{remote}'"],
                                   stdout=f, timeout=1800, check=True)
            mtime = int(sh(f"stat -c %Y '{remote}'").strip())  # 处理流程靠修改时间推算开始时刻
            os.utime(part, (mtime, mtime))
            return
    subprocess.run([ADB, "-s", DEV, "pull", "-a", remote, part], capture_output=True, timeout=1800, check=True)


def recorder_busy():
    out = sh("dumpsys activity services com.android.soundrecorder")
    return "isForeground=true" in out


def audio_since():
    """机型的「从这一刻起才算个人记录」时间（epoch 秒）。主力机上原来就有用户自己的老录音和通话录音，
    绝不能当成今天的记录拉走（拉完会校验后删手机上的！）。配置在 scratch/device_since.json：{"<机型目录名>": "YYYY-MM-DD HH:MM:SS"}；没配就不过滤。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scratch", "device_since.json")
    try:
        v = json.load(open(p, encoding="utf-8")).get(device_label())
        return int(dt.datetime.strptime(v, "%Y-%m-%d %H:%M:%S").timestamp()) if v else 0
    except (OSError, ValueError):
        return 0


REC_LOG_DIR = "/sdcard/Android/data/com.android.soundrecorder/files/debug_log"


def pull_rec_log(base):
    """从录音机自己的调试日志里抽出「开始录音/暂停/恢复/停止」几类行（在手机上 grep，只回传几十 KB，不拉整个 6–10MB 的日志），
    合并进 <数据根>/audio/.rec_events.json。录音机被微信通话、来电、语音输入等占用麦克风就会暂停，文件那段不写，
    audio_proc 靠这些事件才能把「文件第几秒」换算成真实时刻（见 rec_clock.py）。在拉完录音之后调用：存档记的「截至时刻」要晚于录音文件的最后修改。"""
    import rec_clock
    t_pull = time.time()
    out = sh(f"cd '{REC_LOG_DIR}' 2>/dev/null && grep -hE '{rec_clock.PHONE_GREP}' "
             "com.android.soundrecorder.log.1 com.android.soundrecorder.log 2>/dev/null; true")
    events = rec_clock.parse_log_lines(out)
    if not events:
        print("录音机日志：没抽到开始/暂停/恢复事件（日志被关了？格式变了？），新录音的时间会退回估算（偏早）")
        return
    n = rec_clock.merge_store(base, events, pulled=t_pull)
    print(f"录音机日志：抽到 {len(events)} 条开始/暂停/恢复事件，存档共 {n} 条")


APP_REC_DIR = PC.app_files_dir() + "/rec"   # 自写 App 的全天录音（10-15 起）：rec/<YYYYMMDD>/rec_<YYYYMMDD>_<HHMMSS>.m4a
RECONFIRM_AFTER = 86400   # 确认过的录音手机上超过这么久还在，就再发一次确认（手机每 30 分钟清一轮，正常一天内早删了）
APP_REC_SETTLE = 120    # 修改时间在这么多秒内的当作还在录（m4a 停下才写索引，录到一半的拉了也解不开），下次再拉


def pull_app_rec(base):
    """App 录音：每次暂停后恢复都开新文件，文件名就是开始的真实时刻，文件内连续，不用录音机日志换算。
    手机上不直接删：拉完核对后交 app.py confirm 写确认行（files/confirmed/），App 的清理据此删（Cleanup 的 dry_run 关掉之前只记不删）。
    rec/ab/ 是音源对比的测试文件，不拉。每个文件各自 try（pull_verified），一个失败不拦后面的。"""
    days = [x for x in sh(f"ls -1 '{APP_REC_DIR}' 2>/dev/null; true").split() if re.fullmatch(r"20\d{6}", x)]
    out_dir = os.path.join(base, "audio", "apprec")
    pulled, names, to_confirm = 0, [], []
    conf_path = os.path.join(out_dir, ".confirmed")
    confirmed = set(open(conf_path, encoding="utf-8").read().split()) if os.path.exists(conf_path) else set()
    now = int(sh("date +%s").strip() or 0)
    for day in sorted(days):
        if giving_up():
            break
        d = f"{APP_REC_DIR}/{day}"
        try:
            listing = sh(f"cd '{d}' && stat -c '%Y|%s|%n' *.m4a 2>/dev/null; true").splitlines()
        except PULL_ERRORS as e:
            note_fail(f"apprec/{day}（列目录）", e)
            continue
        for ln in listing:
            parts = ln.split("|", 2)
            if len(parts) != 3 or not parts[0].isdigit():
                continue
            mt, size, name = int(parts[0]), int(parts[1] or 0), parts[2]
            local = os.path.join(out_dir, name)
            if now - mt < APP_REC_SETTLE or size == 0:
                continue
            if os.path.exists(local) and os.path.getsize(local) == size:
                # 本地记过「已确认」、手机上却放了一天还在：确认行在手机上丢了（10-21 以前 app_pull 每小时整份覆盖 files.txt），重发；手机端同一行不重复记
                if name not in confirmed or now - mt > RECONFIRM_AFTER:
                    to_confirm.append(f"rec/{day}/{name}={local}")
                continue
            if DRY:
                pulled += 1
                continue
            if giving_up():
                break
            os.makedirs(out_dir, exist_ok=True)
            if not pull_verified(f"{d}/{name}", local, f"apprec/{name}"):
                continue
            pulled += 1
            names.append(name)
            to_confirm.append(f"rec/{day}/{name}={local}")
    nconf = 0
    if to_confirm and not DRY:
        # 交给 App 的确认流程：app.py confirm 会再核一遍本地和手机上的大小、sha256，一致才写确认行，App 的清理据此删手机上的
        try:
            r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), "confirm"] + to_confirm,
                               capture_output=True, text=True, timeout=300, env=dict(os.environ))
            ok_conf, tail = r.returncode == 0, (r.stdout + r.stderr)[-200:]
        except (subprocess.SubprocessError, OSError) as e:
            ok_conf, tail = False, describe(e)
        if ok_conf:
            with open(conf_path, "a", encoding="utf-8") as f:
                for x in to_confirm:
                    f.write(os.path.basename(x.split("=", 1)[0]) + "\n")
            nconf = len(to_confirm)
        else:
            print(f"  App 录音确认没传成（下次再传）：{tail}")
    print(f"App 录音：拉了 {pulled} 个，确认 {nconf} 个（手机上由 App 按确认删）" + ("（试运行）" if DRY else ""))
    return pulled, names


def pull_app_rec_bridge(base):
    """ADB 断开时走 PcBridge（18765 端口）拉取 App 全天录音。"""
    import phone_bridge
    ep = phone_bridge.resolve()
    if not ep.get("ok"):
        raise RuntimeError(ep.get("error", "PcBridge 不可达"))
    res = phone_bridge.list_files("rec", need_sha=False, timeout=120.0)
    now = int(res.get("now_sec") or (ep.get("ping") or {}).get("now_sec") or time.time())
    out_dir = os.path.join(base, "audio", "apprec")
    conf_path = os.path.join(out_dir, ".confirmed")
    confirmed = set(open(conf_path, encoding="utf-8").read().split()) if os.path.exists(conf_path) else set()
    pulled, names, to_confirm = 0, [], []
    for it in res.get("entries") or []:
        rel = str(it.get("path") or "")
        parts = rel.split("/")
        if len(parts) != 3 or parts[0] != "rec" or not re.fullmatch(r"20\d{6}", parts[1]) or not parts[2].endswith(".m4a"):
            continue
        day, name = parts[1], parts[2]
        mt, size = int(it.get("mtime") or 0), int(it.get("size") or 0)
        if now - mt < APP_REC_SETTLE or size == 0:
            continue
        local = os.path.join(out_dir, name)
        if os.path.exists(local) and os.path.getsize(local) == size:
            if name not in confirmed or now - mt > RECONFIRM_AFTER:
                to_confirm.append(f"{rel}={local}")
            continue
        if DRY:
            pulled += 1
            continue
        os.makedirs(out_dir, exist_ok=True)
        part = local + ".pulling"
        ok_dl, err_dl = phone_bridge.pull_file(rel, part, timeout=600.0)
        if not ok_dl or not os.path.exists(part) or os.path.getsize(part) != size:
            if os.path.exists(part):
                os.remove(part)
            note_fail(f"apprec/{name}(bridge)", RuntimeError(err_dl or "大小不一致"))
            continue
        os.replace(part, local)
        pulled += 1
        names.append(name)
        to_confirm.append(f"{rel}={local}")
    nconf = 0
    if to_confirm and not DRY:
        try:
            r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), "confirm"] + to_confirm,
                               capture_output=True, text=True, timeout=300, env=dict(os.environ))
            ok_conf, tail = r.returncode == 0, (r.stdout + r.stderr)[-200:]
        except (subprocess.SubprocessError, OSError) as e:
            ok_conf, tail = False, describe(e)
        if ok_conf:
            with open(conf_path, "a", encoding="utf-8") as f:
                for x in to_confirm:
                    f.write(os.path.basename(x.split("=", 1)[0]) + "\n")
            nconf = len(to_confirm)
        else:
            print(f"  App 录音确认没传成（下次再传）：{tail}")
    print(f"App 录音（无线桥接）：拉了 {pulled} 个，确认 {nconf} 个" + ("（试运行）" if DRY else ""))
    return pulled, names


def pull_recorder_dirs(base):
    """小米录音机的全天录音和通话录音（phone.xiaomi_recorder=true 才有）。返回 (拉了几个, 删了几个, 正在录的文件名, 录音机现在是不是在录)。
    每个目录、每个文件各自 try：一个通话录音 adb pull 失败，不拦后面的，更不拦 App 录音（它在 pull_audio 里先拉）。"""
    busy = recorder_busy()
    since = audio_since()
    pulled, deleted, kept = 0, 0, []
    for src, d in AUDIO_DIRS.items():
        if giving_up():
            break
        try:
            listing = sh(f"ls -1 '{d}' 2>/dev/null; true")
            names = [n for n in listing.splitlines() if n.lower().endswith(AUDIO_EXT)]
            if since and names:  # 只留修改时间不早于起点的；更早的是本人原有的录音，不拉不删
                mt = {}
                for ln in sh(f"cd '{d}' && stat -c '%Y|%n' * 2>/dev/null; true").splitlines():
                    t, _, n = ln.partition("|")
                    if t.isdigit():
                        mt[n] = int(t)
                names = [n for n in names if mt.get(n, 0) >= since]
            if not names:
                continue
            # 只有全天录音目录有「正在录」的文件；通话录音挂断就写完了
            newest = (sh(f"ls -1t '{d}' 2>/dev/null; true").splitlines() or [None])[0] if busy and src == "recorder" else None
        except PULL_ERRORS as e:
            note_fail(f"{src}（列目录）", e)
            continue
        out_dir = os.path.join(base, "audio", src)
        for name in sorted(names):
            if giving_up():
                break
            remote, local = f"{d}/{name}", os.path.join(out_dir, name)
            if DRY:
                pulled += 1
                continue
            try:
                os.makedirs(out_dir, exist_ok=True)
                if name == newest:  # 正在录：增量追加到 .partial（处理流程会增量处理它），手机上不删
                    fetch(remote, local + ".partial")
                    note_ok()
                    kept.append(name)
                    pulled += 1
                    continue
                if os.path.exists(local + ".partial"):  # 录完了：在已有的 .partial 后面补齐、改名，再整体校验
                    fetch(remote, local + ".partial")
                    os.replace(local + ".partial", local)
                    if sha256_local(local) != sh(f"sha256sum '{remote}'").split()[0]:
                        os.replace(local, local + ".partial")      # 退回 .partial：不留一个看起来完整的坏文件，下一轮 fetch 会接着对齐
                        raise Mismatch()
                    note_ok()
                elif not pull_verified(remote, local, f"{src}/{name}"):   # 先拉到临时名，校验通过才改成正式名：拉到一半被打断不会留下「看起来完整」的残缺文件
                    continue
                pulled += 1
                sh(f"rm '{remote}'")
                deleted += 1
            except PULL_ERRORS as e:
                note_fail(f"{src}/{name}", e)
    return pulled, deleted, kept, busy


def pull_audio(base):
    xm = PC.xiaomi_recorder()     # 小米录音机、通话录音这些目录只有小米手机有：没开 phone.xiaomi_recorder 就不拉（App 自己的 rec 目录照拉）
    pulled, deleted, kept, busy = 0, 0, [], None
    # App 录音是全天主录，先拉；小米录音机和通话录音那边出什么事都不能拦住它（11-10 14:24 一个微信通话录音拉失败，整轮崩掉，App 录音一个没拉）
    try:
        a_pulled, a_names = pull_app_rec(base)
        pulled += a_pulled
    except PULL_ERRORS as e:      # 单个文件的失败 pull_app_rec 里已逐个处理；这里只接列不出目录、手机整个不应答这类
        note_fail("App 录音", e)
    if xm and not giving_up():
        try:
            p, deleted, kept, busy = pull_recorder_dirs(base)
            pulled += p
        except PULL_ERRORS as e:
            note_fail("小米录音机", e)
    if not DRY and xm and not giving_up():
        try:
            pull_rec_log(base)
        except Exception as e:   # 抽不到不影响录音本身，只是时间要退回估算
            print(f"录音机日志没抽到：{type(e).__name__}: {str(e)[:150]}")
    msg = f"录音：拉了 {pulled} 个，校验后删掉手机上 {deleted} 个"
    if kept:
        msg += f"；正在录的 {kept[0]} 只复制没删"
    if xm and busy is False and not app_primary():
        msg += "；注意录音机现在没在录（重启过或被停了？要在手机上打开录音机点开始）"
    print(msg + ("（试运行，没拉没删）" if DRY else ""))


def on_wifi():
    """手机现在走 Wi-Fi 还是移动数据：adb shell 的默认路由出口是 wlan 就是 Wi-Fi，rmnet 是移动数据。"""
    out = sh("ip -o route get 223.5.5.5 2>/dev/null; true")
    m = re.search(r"\bdev (\w+)", out)
    return bool(m and m.group(1).startswith("wlan"))


def audio_state_path(base):
    return os.path.join(base, ".audio_last_pull.json")


def read_audio_state(base):
    try:
        v = json.load(open(audio_state_path(base), encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def audio_days_since(base):
    """离最近一次「完整」拉完过了几天（读 last；不完整的一轮不动 last，所以失败之后不会被节流跳过）。读不到按 99 天。"""
    try:
        return (dt.datetime.now() - dt.datetime.fromisoformat(read_audio_state(base)["last"])).total_seconds() / 86400
    except (ValueError, KeyError, TypeError):
        return 99


def write_audio_state(base, complete):
    """.audio_last_pull.json：last＝最近一次完整拉完的时刻（--throttle、run_understand 看它）；这一轮不完整就沿用上一个 last；
    attempt＝这一轮结束的时刻；complete、pulled（这一轮拉到几个）、failed（没拉成的，最多 20 条）给 midday.py 和看门狗用。原子写。"""
    now = dt.datetime.now().isoformat(timespec="seconds")
    st = {"last": now if complete else read_audio_state(base).get("last", ""), "attempt": now, "complete": complete,
          "pulled": PULLED, "failed": FAILED[:20]}
    path = audio_state_path(base)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def finish_round(base, write_state=True):
    """一轮收尾：打印汇总（成功几个、没拉成几个、哪些），写状态，返回退出码（0 = 完整，INCOMPLETE_EXIT = 有没拉成的）。"""
    complete = not FAILED
    if complete:
        print("拉取汇总：试运行，没真拉，没发现问题" if DRY else f"拉取汇总：成功 {PULLED} 个，没有失败")
    else:
        shown = [x for x in FAILED if not x.startswith("(停手)")]
        print(f"拉取汇总：成功 {PULLED} 个，没拉成 {len(shown)} 个：" + "；".join(shown[:8]) + (f" 等" if len(shown) > 8 else "")
              + "。这一轮不完整，不算「3 小时内拉过」，下次定时任务会再拉" + ("（试运行）" if DRY else ""))
    if write_state and not DRY:
        try:
            write_audio_state(base, complete)
        except OSError as e:
            print(f"  拉取状态没写进去（{e}），下次定时任务会照常再拉")
    return 0 if complete else INCOMPLETE_EXIT


def phone_reachable():
    """手机现在连得上吗：返回 (是否, 原因)。连不上时 adb_ensure 给人话原因（不在私网、陈旧条目、5555 被拒…），能自动恢复的它已经恢复了。"""
    try:
        if sh("echo ok").strip() == "ok":
            return True, ""
    except Exception as e:
        err = str(e)[:120]
    else:
        err = "adb 没回应"
    global DEV
    try:
        import adb_ensure
        r = adb_ensure.ensure(PC.device(required=False))
        if r.ok:
            DEV = r.serial       # 原来选的通道不在线、ensure 另找到（或重连出）了在线的：后面的命令改用它
            return True, ""
        return False, r.reason
    except Exception:
        return False, err


def main():
    PC.need_phone("capture_pull")
    PC.need_disk()
    base = os.path.join(PC.phones_root(), device_label())
    print(f"设备 {DEV} → {base}" + ("（试运行）" if DRY else ""))
    if "--import" in sys.argv:
        src = sys.argv[sys.argv.index("--import") + 1]
        pull_usage(base, {"import": open(src, encoding="utf-8", errors="replace").read()})
        return 0
    if "--wifi-only" in sys.argv:     # 手动选项：只在 Wi-Fi 下拉；定时任务不用它（10-17 起移动数据也拉）
        try:
            wifi = on_wifi()
        except Exception:
            wifi = False
        if not wifi:
            print("不在 Wi-Fi，按 --wifi-only 跳过")
            return 0
    if "--throttle" in sys.argv and audio_days_since(base) < 3 / 24:     # 定时补拉用：3 小时内「完整」拉过就不重复
        print("3 小时内拉过，跳过")
        return 0
    ok, why = phone_reachable()
    if not ok:      # 手机在外面或链路不通：先试 PcBridge 无线桥接拉 App 录音，再结束本轮
        try:
            import phone_bridge
            if phone_bridge.has_token() and "--no-audio" not in sys.argv:
                ep = phone_bridge.resolve()
                if ep.get("ok"):
                    print(f"ADB 连不上（{why}），改走 PcBridge 无线桥接拉取 App 录音…")
                    clean_stale_pulling(base)
                    pull_app_rec_bridge(base)
                    return finish_round(base)
        except Exception as e:
            note_fail("无线桥接", e)
        note_fail("手机", "连不上：" + why)
        return finish_round(base)
    clean_stale_pulling(base)
    try:
        pull_usage(base)
    except Exception as e:          # 应用使用也是附带的一路，手机半通不通时不能拦住后面拉录音
        note_fail("应用使用", e)
    if PC.gpslogger() and not giving_up():
        try:
            pull_location(base)
        except Exception as e:          # 定位只是附带的一路，出错不能拦住后面拉录音（10-29 两轮因此整轮没拉录音）
            note_fail("定位", e)
    if "--no-audio" in sys.argv:
        return finish_round(base, write_state=False)
    if not giving_up():
        try:
            if not on_wifi():
                print("录音：手机走移动数据，照拉（不设流量上限）")
        except Exception:
            pass
        pull_audio(base)
    return finish_round(base)


if __name__ == "__main__":
    sys.exit(main())
