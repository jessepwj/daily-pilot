#!/usr/bin/env python3
"""app_watch：盯手机上 Daily Pilot App 的运行状况（电脑侧看护，定时任务每 10 分钟跑一次，job 名 app-watch），异常按 notify.kind 提醒（飞书 / 写文件 / 只打印）。纯脚本，不花 token。

  PHONE_ID=main python3 scripts/app_watch.py             检查一次，异常/恢复发提醒（PHONE_ID 不设就按设备清单的默认设备）
  python3 scripts/app_watch.py --dry-run                 只打印，不发提醒；状态默认不落盘（给了 --state 才写）。没配手机：「[跳过] 没配手机」退出码 0
  python3 scripts/app_watch.py --dry-run --fixture DIR   不连手机：读 DIR 里的 status.json / health.json（可选 df.txt、now.txt；
                                                         pid.txt = pidof 的输出，缺省当 App 进程在；xm_rec.txt 写 1 = 小米录音机已在录；incall.txt 写 1 = 正在通话）
                                                         加 --via tailscale|usb 指定"这次是怎么连上手机的"（默认 usb）
  --dry-run 只打印将要做的 adb 动作命令和提醒，不执行、不发；读手机（status/health、pidof、dumpsys 这类只读探测）照常；用 --fixture 时完全不连手机

读什么：经 adb（phonelab.DEV）读手机 files/status.json、files/health.json、剩余空间。
查什么（都只发提醒，不动手机）：
  1) adb 连不上超过 30 分钟（quiet.phone_away 配了时段的话，时段里不报：带手机离开后连不上是常态；时段过了还连不上照常报；缺省没配 = 一直报）。
     看门狗（ts_watchdog）说手机在私网外面（路径 down 或绕海外中继，即出门了、没网、关机）时，不是 adb 的事、也没法操作，先不报，连不上满 3 小时才报，并写明手机离线了多久
     （2026-11-10：本人带手机外出，被一条条「adb 连不上」吓到）；看门狗说私网是通的、adb 却连不上（5555 被拒、手机重启过）照旧 30 分钟报。
  2) status.json 超过 15 分钟没更新（白天 07:00–22:00，且已过它自己写的 next_wake 5 分钟）
  3) health 里有模块报错（最近 30 分钟内），或通知监听断开
  4) 被看护的应用（GPSLogger / 小米录音机 / Tailscale，App 的 care 模块在看的那几个）「掉了」超过 10 分钟；care 模块自己停摆
  5) needs_mac 非空：手机自己拉不起来、要靠 Mac/本人去点的
  6) 手机剩余空间低于阈值（默认 10GB，--min-free-gb）
  7) 待传照片超过 3 小时没传出去（白天）
  8) 全天录音（health.mods.rec）：rec_red 为真，或「该录」且 state 是 down/error 超过 10 分钟 → 视为「App 录音红了」
     → 发提醒（key rec_red，「App 录音停了 N 分钟」）；phone.xiaomi_recorder=true 时再用 adb 拉起小米录音机兜底（复用 phone_health 的开录入口，提醒写「已用小米录音机兜底」）。
     只在红了才拉；拉之前先查小米录音机是不是已经在录，在录就不重复拉；通话中不碰；夜间在家按规矩停着（state=night，或 phone_health 的 quiet 状态）不算红也不拉。
     结果（时间、成功/失败）写进状态文件的 rec_fallback。App 录音恢复（state=recording 持续 2 分钟）只发「已恢复」，不自动关小米录音机。
     不碰系统通话录音。
  9) App 进程不在：status.json 超过 15 分钟没更新（且已过它自己写的 next_wake 5 分钟，或录音该录）而且 pidof <App 包名> 为空
     → 先经 adb 发广播拉起 App（am broadcast -n .../.Boot，会拉起 CamService 与各模块含录音），记进状态文件的 relaunch，下一轮核对；
     拉起 10 秒后重读一次，读到 status.json 恢复更新就不会再因为这件事报 status_stale。同一个事 30 分钟内最多拉一次。
     注意：不能用 -a android.intent.action.BOOT_COMPLETED（手机 shell 发受保护广播会 SecurityException），用自定义 action（<App 包名>.RELAUNCH）。
  10) 顺带（不发提醒）：保证手机上「时间线」的本机中转在跑（tl_relay.ensure，127.0.0.1:中转端口 → 电脑的 tl-serve）；不在就用 shell 身份重起，结果记进备注。
  11) 电脑确认积压：health.mods.cleanup 里最老的未确认文件满 2 天（白天）就报，写明录音、jsonl 各由谁确认、先看哪几个日志
  12) 补回被系统收走的 App 权限（每轮、连得上 adb 就做，--dry-run / --fixture 不做）：小米 HyperOS 手机重启后会把 App 的运行时权限全收回，
     录音就悄悄停了（2026-12-06 15:53–16:27）。调 Daily Pilot 发布版的 heal_permissions：只补系统收走的，本人自己关的不动；
     补回了就发广播让 App 马上再试录音、只记备注；补不回（6 小时内不重试）才报 perm_lost。Daily Pilot 程序和设置目录读配置
     daily_pilot.app / daily_pilot.home，缺省 ~/.local/share/daily-pilot-release、~/.config/personal-record/daily-pilot。
     （2026-12-07 个人记录合成 Daily Pilot 一套的第一步：手机这段以后整段走 Daily Pilot，先把补权限接上。）
免打扰/去误报：
  - 录音机在「夜间在家按规矩停着」时（phone_health 的 quiet_state）不报录音机掉了
  - 这次是经 Tailscale 读到的 health，而 health 说 Tailscale 掉了：互相矛盾，判成误报，不发
发信规则：同一个事 2 小时内最多发一次（持续不好最多再提醒 3 次）；好了发一条「已恢复」；同一轮的多件事合并成一条消息。
状态存 scratch/app/watch-state.json。提醒走 phone_conf.notify（notify.kind：lark 发飞书 / file 写 <state_dir>/outbox / none 只打印）；--profile/--chat-id/--lark 已弃用，改配 notify.*。
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DEFAULT = os.path.join(ROOT, "scratch", "app", "watch-state.json")
ADB = prconfig.tool("adb")
PKG = PC.app_package()
PD = PC.app_files_dir()

DP_APP_DEFAULT = "~/.local/share/daily-pilot-release"      # Daily Pilot 发布版（钉在某个标签的一份，不用开发目录）
DP_HOME_DEFAULT = "~/.config/personal-record/daily-pilot"  # 产品设置目录（登记了这台手机、记着见过哪些权限）

COOLDOWN = 2 * 3600            # 同一个事最少隔这么久才再提醒
MAX_REMINDERS = 3              # 持续不好时，首发之外最多再提醒几次
ADB_DOWN_SEC = 30 * 60
# 本人带手机离开（下班回家、周末）后 adb 就连不上，这是常态不是故障：quiet.phone_away 配了时段，时段里 adb 连不上不报；
# 时段过后还连不上，照常从第一次连不上算起报。缺省没配 = 不静默（连不上超过 30 分钟就报）。
AWAY = PC.quiet_window("phone_away")
AWAY_NOTE = "每天 " + PC.window_text(AWAY) if AWAY else "没配 quiet.phone_away"


def phone_away_expected(ts):
    return PC.in_window(AWAY, PC.now_minute(ts))


ADB_AWAY_HOLD_SEC = 3 * 3600      # 看门狗说手机在私网外面时，adb 连不上满这么久才报
WATCHDOG_STATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scratch", "remote", f"watchdog_state{PC.device(required=False)['suffix']}.json")


def watchdog_away(now, path=None):
    """ts_watchdog 记着的「手机现在在私网外面」：返回离开时刻（epoch 秒），不在外面（私网通）、看门狗自己没在跑（状态超过 15 分钟没更新）、读不到都返回 None。"""
    try:
        with open(path or WATCHDOG_STATE, encoding="utf-8") as f:
            st = json.load(f)
        checked = time.mktime(time.strptime(st["last_check"], "%Y-%m-%d %H:%M:%S"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if now - checked > 15 * 60 or st.get("last_kind") not in ("down", "derp"):
        return None
    since = st.get("away_since")
    return float(since) if isinstance(since, (int, float)) and since <= now else None
STATUS_STALE_SEC = 15 * 60
APP_DOWN_SEC = 10 * 60
MOD_ERR_WINDOW = 30 * 60
BACKLOG_DAYS = 2              # 手机上最老的未确认文件放了这么多天就报（正常几小时内确认）
PENDING_SEC = 3 * 3600
DAY_START, DAY_END = 7 * 60, 22 * 60   # 白天：和眼镜拍摄窗口一致，07:00–22:00（10-17 起从 07:00 算，原为 08:00）
REC_DOWN_MS = 10 * 60 * 1000   # 该录而没在录（down/error）超过这么久 = App 录音红
REC_RECOVER_SEC = 2 * 60       # state=recording 持续这么久才算恢复
REC_NOT_RED_STATES = ("night", "off", "stopped", "recording")   # 夜间在家按规矩不录 / 模块关 / 人工停 / 已经在录：都不算红
XM_PKG = "com.android.soundrecorder"
XM_RETRY_SEC = 30 * 60         # 兜底拉起失败后，隔多久再试
XM_MAX_TRIES = 3               # 一次「红」期间最多真拉几次
RELAUNCH_COOLDOWN = 30 * 60    # 经 adb 拉起 App 的最小间隔
RELAUNCH_CMD = f"am broadcast -n {PKG}/.Boot -a {PC.app_action('RELAUNCH')}"   # Boot 是 exported receiver；不能带 BOOT_COMPLETED（shell 发受保护广播被拒）


def log(msg):
    print(f"{time.strftime('%m-%d %H:%M:%S')} {msg}", flush=True)


# ---------------------------------------------------------------------------
# 读手机

class PhoneRead:
    """一次读取的结果。ok=False 时 err 写原因。"""
    def __init__(self):
        self.ok = False
        self.err = ""
        self.now = time.time()        # 手机的当前时刻（epoch 秒），用它算年龄，免得 Mac 和手机钟差
        self.status = None
        self.health = None
        self.free_gb = None
        self.via = "usb"              # tailscale | usb（含局域网）
        self.dev = ""
        self.fx = None                # --fixture 时是夹具目录；这时所有探测都读夹具文件，不连手机


def adb_read():
    """经 adb 读 status.json、health.json、df。一次 shell 调用，用标记分段。"""
    r = PhoneRead()
    try:
        from phonelab import DEV     # 导入时会解析设备（可能 adb connect），所以放在这里而不是文件开头
        r.dev = DEV
        ts_ip = PC.device(required=False)["ts_ip"]
        r.via = "tailscale" if ts_ip and DEV.split(":")[0] == ts_ip else "usb"
    except Exception as e:           # 连设备解析都失败，按 adb 不通处理
        r.err = f"设备解析失败：{type(e).__name__}: {e}"
        return r
    script = (f"date +%s; echo @@status; cat {PD}/status.json 2>/dev/null; echo; echo @@health; cat {PD}/health.json 2>/dev/null; "
              f"echo; echo @@df; df /sdcard | tail -1")
    for attempt in (1, 2):
        try:
            p = subprocess.run([ADB, "-s", r.dev, "shell", script], capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            r.err = "adb 命令超时"
            return r
        out = p.stdout.decode("utf-8", errors="replace")
        if p.returncode != 0 or not out.strip():
            r.err = (p.stderr.decode("utf-8", errors="replace") or out or f"adb 退出码 {p.returncode}").strip()[:200]
            return r
        parse_blob(r, out)
        if attempt == 1 and (r.status is None or r.health is None):
            time.sleep(2)   # 文件缺失/半截可能是刚好撞上手机在写（它是先写临时文件再改名，一般不会），多读一次再下结论
            continue
        break
    return r


def parse_blob(r, out):
    head, _, rest = out.partition("@@status")
    if head.strip().isdigit():
        r.now = int(head.strip())
    st, _, rest = rest.partition("@@health")
    hl, _, df = rest.partition("@@df")
    r.status = load_json(st)
    r.health = load_json(hl)
    cols = df.strip().split()
    if len(cols) > 3 and cols[3].isdigit():
        r.free_gb = int(cols[3]) / 1024 / 1024
    r.ok = True


def load_json(text):
    try:
        return json.loads(text) if text.strip() else None
    except ValueError:
        return None


def fixture_read(d, via):
    r = PhoneRead()
    r.via = via
    r.dev = "fixture"
    r.fx = d

    def rd(name):
        p = os.path.join(d, name)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else ""
    r.status, r.health = load_json(rd("status.json")), load_json(rd("health.json"))
    cols = rd("df.txt").split()
    if len(cols) > 3 and cols[3].isdigit():
        r.free_gb = int(cols[3]) / 1024 / 1024
    n = rd("now.txt").strip()
    if n.isdigit():
        r.now = int(n)
    r.ok = True
    return r


# ---------------------------------------------------------------------------
# 判断

class Issue:
    """label 是恢复通知里用的稳定名字（title 里常带"已 X 分钟"这种会变的数字）。"""
    def __init__(self, key, title, detail, label=None):
        self.key, self.title, self.detail, self.label = key, title, detail, label or title


def iso_ts(s):
    try:
        return dt.datetime.fromisoformat(s).timestamp()
    except (TypeError, ValueError):
        return None


def human(sec):
    sec = int(max(0, sec))
    if sec < 90:
        return f"{sec} 秒"
    if sec < 5400:
        return f"{sec // 60} 分钟"
    return f"{sec / 3600:.1f} 小时"


def hhmm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def is_day(now):
    t = time.localtime(now)
    m = t.tm_hour * 60 + t.tm_min
    return DAY_START <= m < DAY_END


def recorder_parked(now, override="auto"):
    """录音机是不是在「夜间在家按规矩停着」（phone_health 的规则）。优先直接问 phone_health，导入不了就按它的状态文件自己算。"""
    if override in ("yes", "no"):
        return override == "yes"
    try:
        import phone_health
        return bool(phone_health.quiet_parked())
    except Exception:
        pass
    try:
        q = json.load(open(os.path.join(ROOT, "scratch", "remote", f"quiet_state{PC.device(required=False)['suffix']}.json"), encoding="utf-8"))
        d = dt.datetime.fromtimestamp(now)
        m = d.hour * 60 + d.minute
        win = PC.quiet_window("phone_rec")
        sess = None
        if PC.in_window(win, m):
            sess = (d.date() - dt.timedelta(days=1)).isoformat() if win[0] > win[1] and m < win[1] else d.date().isoformat()
        return bool(sess and q.get("stopped") and q.get("session") == sess and not q.get("tries"))
    except Exception:
        return False


APP_NAME = {"gpslogger": "GPSLogger（定位）", "recorder": "录音机", "tailscale": "Tailscale "}   # 英文名后带空格，拼"掉了"时好看


def evaluate(r, min_free_gb, parked_override="auto"):
    """返回 (issues 列表, 备注列表)。备注只打印，不发。"""
    issues, notes = [], []
    now = r.now
    day = is_day(now)
    st, hl = r.status, r.health

    # 2) status.json 太久没更新（白天）
    if st is None:
        notes.append("status.json 读不到（眼镜服务从没写过状态，或文件损坏）")
        if day:
            issues.append(Issue("status_missing", "眼镜服务没有状态文件", "手机上读不到 status.json，GlassCam 服务可能没在跑。", label="眼镜服务没有状态文件"))
    else:
        upd = iso_ts(st.get("now_iso"))
        nxt = iso_ts(st.get("next_wake"))
        if upd is not None and day:
            age = now - upd
            overdue = nxt is None or now > nxt + 5 * 60
            if age > STATUS_STALE_SEC and overdue:
                issues.append(Issue("status_stale", f"眼镜服务已 {human(age)} 没动静",
                                    f"status.json 最后更新 {hhmm(upd)}，约定的下次醒来是 {hhmm(nxt) if nxt else '未知'}，已过 5 分钟还没醒。服务可能被系统杀了或卡住（JobScheduler 兜底会每 15 分钟试着拉起）。"))
        # 7) 待传太久（白天）
        pend = st.get("pending") or 0
        lt = iso_ts(st.get("last_transfer"))
        if day and pend > 0 and lt is not None and now - lt > PENDING_SEC:
            extra = ""
            if not st.get("connected"):
                extra = f"眼镜当前没连上（连接失败 {st.get('connect_fails', 0)} 次）。"
            elif st.get("xfer_fails"):
                extra = f"传输已失败 {st.get('xfer_fails')} 次。"
            issues.append(Issue("pending_stale", f"{pend} 张照片已 {human(now - lt)} 没传出来",
                                f"上次传输 {hhmm(lt)}，待传 {pend} 张。{extra}", label="待传照片积压"))

    # 6) 空间
    if r.free_gb is not None and r.free_gb < min_free_gb:
        issues.append(Issue("low_space", f"手机剩余空间只有 {r.free_gb:.1f}GB", f"低于阈值 {min_free_gb:g}GB；清理模块（Cleanup）可能没跑或还在 dry_run。", label="手机空间不足"))

    # 3)(4)(5) health
    if hl is None:
        notes.append("health.json 读不到（旧版 APK 还没装模块，或服务没跑过模块）")
        return issues, notes
    upd_h = hl.get("updated")
    mods = hl.get("mods") or {}
    for name, m in mods.items():
        if m.get("errors") and m.get("last_error") and m.get("last_error_at") and now - m["last_error_at"] / 1000 < MOD_ERR_WINDOW:
            issues.append(Issue(f"mod_error:{name}", f"模块 {name} 报错",
                                f"累计 {m['errors']} 次，最近一次 {hhmm(m['last_error_at'] / 1000)}：{str(m['last_error'])[:160]}", label=f"模块 {name} 报错"))
    notif = hl.get("notif")
    if isinstance(notif, dict) and notif.get("enabled", True) and notif.get("connected") is False and now - (notif.get("ts") or 0) / 1000 < 30 * 60:
        issues.append(Issue("notif_disconnected", "通知监听断开了", "Notif 没连着系统的通知监听，通知记录会漏（授权被撤或被系统停了）。", label="通知监听断开"))

    # 11) 电脑确认积压：手机上的文件（多半是录音）放了 BACKLOG_DAYS 天还没被电脑确认（白天）。正常几小时内就确认、手机按确认删；
    #     积压说明拉取或确认那一环断了（2026-10-21：app_pull 每小时覆盖 files.txt 冲掉录音确认，攒了 5 天、241 个才被本人在 App 首页看到）
    cl = mods.get("cleanup")
    if isinstance(cl, dict) and day:
        od = cl.get("oldest_unconfirmed_age_days")
        if isinstance(od, (int, float)) and od >= BACKLOG_DAYS:
            rec_n, all_n = cl.get("rec_unconfirmed_files") or 0, cl.get("unconfirmed_files") or 0
            issues.append(Issue("confirm_backlog", f"手机上 {all_n} 个文件已 {int(od)} 天没被电脑确认",
                                f"其中录音 {rec_n} 个（{cl.get('rec_unconfirmed_mb', 0)} MB），共 {cl.get('unconfirmed_mb', 0)} MB；满 {cl.get('unconfirmed_days', 7)} 天没确认手机会照删。"
                                "录音由 capture_pull.py 拉完交 app.py confirm 写 confirmed/files.txt，jsonl 由 app_pull.py 写 confirmed/app_pull.txt；"
                                "先看 `daily-pilot full status` 里 phone-collect、app-pull 两个任务最近跑得怎样（日志在哪、报什么），再看手机连不连得上、数据目录在不在。", label="电脑确认积压"))

    care = mods.get("care")
    if isinstance(care, dict):
        lt = (care.get("last_tick") or 0) / 1000
        if care.get("running") and day and lt and now - lt > 20 * 60:
            issues.append(Issue("care_stale", "看护模块停摆", f"care 最后一次运行是 {hhmm(lt)}（{human(now - lt)}前）。", label="看护模块停摆"))
        apps = care.get("apps") or {}
        need = list(care.get("needs_mac") or [])
        parked = recorder_parked(now, parked_override)
        covered = set()
        for app, a in apps.items():
            if a.get("status") != "掉了":
                continue
            since = (a.get("down_since") or a.get("checked") or 0) / 1000
            down_for = now - since if since else 0
            if app == "tailscale" and r.via == "tailscale":
                notes.append("health 说 Tailscale 掉了，但这次正是经 Tailscale 读到的 health：判为误报，忽略")
                covered.add(app)
                continue
            if app == "recorder" and parked:
                notes.append("录音机掉了，但处于夜间在家按规矩停着的状态：不报")
                covered.add(app)
                continue
            if down_for < APP_DOWN_SEC:
                notes.append(f"{app} 掉了 {human(down_for)}，未满 10 分钟，先不报")
                covered.add(app)
                continue
            how = "手机自己拉不起来，需要 Mac/本人处理" if app in need else "手机在自动处理"
            issues.append(Issue(f"app_down:{app}", f"{APP_NAME.get(app, app)}掉了 {human(down_for)}",
                                f"{a.get('basis', '')}（{how}）", label=f"{APP_NAME.get(app, app)}掉了"))
            covered.add(app)
        for item in need:
            if item in covered:
                continue
            if item == "recorder" and parked:
                continue
            if item == "tailscale" and r.via == "tailscale":
                continue
            issues.append(Issue(f"needs_mac:{item}", f"{APP_NAME.get(item, item)}需要 Mac/本人处理",
                                "health.needs_mac 里有它：手机侧的自救办法用完了或根本没有。", label=f"{APP_NAME.get(item, item)}需要处理"))
        for n, why in (care.get("sub_errors") or {}).items():
            notes.append(f"care 子项出错 {n}: {why}")
    elif "care" not in mods:
        notes.append("health 里没有 care 模块（模块没开或旧版 APK）")
    if upd_h:
        notes.append(f"health 更新于 {hhmm(upd_h / 1000)}")
    return issues, notes


# ---------------------------------------------------------------------------
# 探测手机（只读）。--fixture 时读夹具目录里的文件，不连手机。

def adb_sh(r, cmd, timeout=40):
    """在手机上跑一条 shell（只读探测或动作都走这里）。返回 (退出码, 输出文本)；超时/出错返回 (None, 原因)。"""
    try:
        p = subprocess.run([ADB, "-s", r.dev, "shell", cmd], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "adb 命令超时"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", errors="replace")


def fixture_text(r, name, default=""):
    p = os.path.join(r.fx, name)
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else default


def truthy(t):
    return t.strip().lower() in ("1", "yes", "true", "on", "recording", "是")


def probe_pid(r):
    """App 进程的 pid 文本；空串 = 进程不在；None = 探测失败（不能下结论）。"""
    if r.fx:
        return fixture_text(r, "pid.txt", "4242")
    rc, out = adb_sh(r, f"pidof {PKG}", timeout=20)
    if rc is None:
        return None
    return out.strip() if rc == 0 else ("" if not out.strip() else None)


def xm_recording(r):
    """小米录音机是不是已经在录（前台服务 isForeground=true，phone_health 同一套判断）。"""
    if r.fx:
        return truthy(fixture_text(r, "xm_rec.txt", "0"))
    rc, out = adb_sh(r, f"dumpsys activity services {XM_PKG}", timeout=30)
    return rc is not None and "isForeground=true" in out


def in_call(r):
    """有明确迹象在通话（含微信语音）才算，和 phone_health.in_call_now 一致。"""
    if r.fx:
        return truthy(fixture_text(r, "incall.txt", "0"))
    rc1, c = adb_sh(r, "dumpsys telephony.registry | grep -m1 mCallState=", timeout=30)
    rc2, a = adb_sh(r, "dumpsys audio 2>/dev/null | grep -m1 'Actual mode'", timeout=30)
    c = (c or "").replace(" ", "")
    return "mCallState=1" in c or "mCallState=2" in c or bool((a or "").strip() and "MODE_NORMAL" not in a)


# ---------------------------------------------------------------------------
# 8) App 录音红 → 小米录音机兜底

def rec_info(r):
    """从 health.mods.rec（没有就用 status.rec）判断 App 录音红不红。没有录音数据返回 None。"""
    rec = ((r.health or {}).get("mods") or {}).get("rec")
    src = "health.mods.rec"
    if not isinstance(rec, dict):
        rec, src = (r.status or {}).get("rec"), "status.rec"
    if not isinstance(rec, dict):
        return None
    state = str(rec.get("state") or "")
    down_ms = rec.get("down_ms") if isinstance(rec.get("down_ms"), (int, float)) else 0
    should = bool(rec.get("should_record"))
    red, why = False, ""
    if state in REC_NOT_RED_STATES:
        why = f"state={state}：按规则不录/人工停/已在录，不算红"
    elif rec.get("rec_red"):
        red, why = True, f"rec_red=true（state={state}，down_ms={int(down_ms)}）"
    elif should and state in ("down", "error") and down_ms > REC_DOWN_MS:
        red, why = True, f"该录但 state={state} 已 {human(down_ms / 1000)}（>10 分钟）"
    else:
        why = f"state={state}，should_record={should}，down_ms={int(down_ms)}：没到红"
    since = rec.get("since_ms") if isinstance(rec.get("since_ms"), (int, float)) and rec.get("since_ms") > 0 else None
    return {"state": state, "red": red, "why": why, "down_ms": down_ms, "should": should, "src": src, "since_ms": since,
            "reason": str(rec.get("state_reason") or ""), "rec_red_flag": bool(rec.get("rec_red"))}


def fallback_plan(r):
    """兜底要做的 adb 动作（给 dry-run 打印；真执行走 phone_health.open_recording，同一套）。"""
    x, y = 540, 2172
    try:
        import devices
        x, y = devices.rec_button(PC.device(required=False))
    except Exception:
        pass
    d = r.dev
    return [
        f"adb -s {d} shell dumpsys activity services {XM_PKG}   # 先查：已在录（isForeground=true）就不拉",
        f"adb -s {d} shell dumpsys telephony.registry | grep -m1 mCallState=   # 通话中不碰，等挂断",
        f"（有图案锁先 unlock.ensure_unlocked）adb -s {d} shell input keyevent KEYCODE_WAKEUP; am start -a miui.intent.action.DIRECT_RECORD -n {XM_PKG}/.SoundRecorder",
        f"（等 6 秒查前台服务+mp3 在长；没出新文件才点录音按钮）adb -s {d} shell input tap {x} {y}",
        f"adb -s {d} shell input keyevent KEYCODE_HOME   # 原来灭屏的再 KEYCODE_SLEEP",
    ]


def xiaomi_fallback(r, args):
    """拉起小米录音机兜底。返回 (result, detail)：
    started 拉起成功 / failed 没拉起来 / already_recording 本来就在录 / in_call 通话中没碰 / would_start dry-run 或夹具，只打印。"""
    if xm_recording(r):
        return "already_recording", "小米录音机本来就在录（前台服务在），不重复拉起"
    if in_call(r):
        return "in_call", "正在通话（含微信语音），不碰录音机，下一轮再看"
    if args.dry_run or r.fx:
        log("[dry-run] 会拉起小米录音机兜底（只在 App 录音红了才拉）：" if args.dry_run else "[夹具] 会拉起小米录音机兜底（夹具模式不连手机，不执行）：")
        for c in fallback_plan(r):
            log("    " + c)
        return "would_start", "只打印了要执行的命令，没有执行"
    try:
        import phone_health
        ok, text = phone_health.open_recording(r.dev)
    except Exception as e:
        return "failed", f"拉起时出错：{type(e).__name__}: {e}"
    return ("started", text) if ok else ("failed", "没拉起来：" + text)


def rec_title(res, mins):
    if res == "no_fallback":
        return f"App 录音停了 {mins} 分钟"
    if res == "failed":
        return f"App 录音停了 {mins} 分钟，小米录音机兜底没成功"
    if res == "in_call":
        return f"App 录音停了 {mins} 分钟（正在通话，挂断后再拉小米录音机兜底）"
    if res == "parked":
        return f"App 录音停了 {mins} 分钟（夜间在家按规矩停着，没拉小米录音机）"
    if res == "would_start":
        return f"App 录音停了 {mins} 分钟，会用小米录音机兜底（dry-run，没执行）"
    return f"App 录音停了 {mins} 分钟，已用小米录音机兜底"


def rec_guard(r, state, now, args, log_path):
    """App 录音红 → 兜底 + 发信；恢复（recording 持续 2 分钟）→ 只让「已恢复」走；返回 (issues, notes)。状态记在 state['rec_fallback']。"""
    rec = rec_info(r)
    if rec is None:
        return [], []
    notes = [f"录音：{rec['why']}（来源 {rec['src']}）"]
    rf = state.setdefault("rec_fallback", {})
    a = (state.get("alerts") or {}).get("rec_red")
    active = bool(a and a.get("active"))
    watch_started = lambda: "（小米录音机兜底还开着，不自动关）" if rf.get("started_by_watch") else ""

    if rec["red"]:
        rf["ok_since"] = 0
        if not rf.get("episode_start"):
            rf.update(episode_start=int(now), tries=0, started_by_watch=False)
        mins = max(10, int(rec["down_ms"] / 60000))
        last = rf.get("result")
        res, detail = last, rf.get("detail", "")
        if last == "failed" and (rf.get("tries", 0) >= XM_MAX_TRIES or now - rf.get("time", 0) < XM_RETRY_SEC):
            notes.append(f"小米录音机上次没拉起来（已试 {rf.get('tries', 0)} 次，{human(now - rf.get('time', 0))}前），先不重试")
        else:
            if not PC.xiaomi_recorder():
                res, detail = "no_fallback", "没开小米录音机兜底（phone.xiaomi_recorder=false），只提醒"
            elif recorder_parked(now, args.recorder_parked):
                res, detail = "parked", "夜间在家按规矩停着（phone_health 的 quiet 状态），不拉小米录音机"
            else:
                res, detail = xiaomi_fallback(r, args)
            rf.update(time=int(now), iso=dt.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"), result=res, detail=detail)
            if res in ("started", "failed"):
                rf["tries"] = rf.get("tries", 0) + 1
            if res == "started":
                rf["started_by_watch"] = True
            log(f"小米录音机兜底：{res}：{detail}")
            if not args.dry_run and not r.fx and res in ("started", "failed", "in_call"):
                try:
                    with open(log_path, "a", encoding="utf-8") as f:
                        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} App 录音红（{rec['why']}）→ 兜底 {res}：{detail}\n")
                except OSError:
                    pass
        detail_txt = f"state={rec['state']}" + (f"（{rec['reason']}）" if rec["reason"] else "") + f"，{rec['why']}。" + (
            f"小米录音机：{detail}。App 恢复后只发「已恢复」，不自动关小米录音机。" if res != "no_fallback" else "App 恢复后会发「已恢复」。")
        return [Issue("rec_red", rec_title(res, mins), detail_txt, label="App 录音停了" + watch_started())], notes

    if not (active or rf.get("episode_start")):
        return [], notes
    # 上一轮红过，这一轮不红了
    if rec["state"] == "recording":
        if rec["since_ms"]:
            ok_for = now - rec["since_ms"] / 1000
        else:
            rf["ok_since"] = rf.get("ok_since") or int(now)
            ok_for = now - rf["ok_since"]
        if ok_for >= REC_RECOVER_SEC:
            notes.append(f"App 录音已恢复（recording 持续 {human(ok_for)}）：让「已恢复」走；小米录音机{'（本程序拉起的）' if rf.get('started_by_watch') else ''}不自动关")
            rf.update(episode_start=0, tries=0, ok_since=0, recovered=int(now), started_by_watch=False)
            return [], notes
        notes.append(f"App 录音已是 recording，观察中（才 {human(ok_for)}，满 2 分钟才算恢复）")
    elif rec["state"] in ("night", "off", "stopped"):
        notes.append(f"state={rec['state']}（按规则不录/人工停）：红的情形已结束，静默收掉，不发「已恢复」")
        if a:
            a["active"] = False
        rf.update(episode_start=0, tries=0, ok_since=0, started_by_watch=False)
        return [], notes
    else:
        rf["ok_since"] = 0
        notes.append(f"state={rec['state']}，上一轮红过，还没恢复到 recording，继续观察")
    return [Issue("rec_red", f"App 录音恢复观察中（state={rec['state']}）", f"之前红过，现在 state={rec['state']}，等 recording 满 2 分钟再发「已恢复」。", label="App 录音停了" + watch_started())], notes


# ---------------------------------------------------------------------------
# 9) App 进程不在 → 先经 adb 拉起

def relaunch_step(r, state, now, args):
    """status.json 超过 15 分钟没更新、且进程不在 → 经 adb 广播拉起 App。拉起后 10 秒重读一次。返回（可能是重读后的）PhoneRead。
    上一次拉起的记录在 state['relaunch']，这里先核对它。"""
    st = r.status
    rl = state.get("relaunch")
    if isinstance(rl, dict) and not rl.get("dry_run") and not rl.get("verified") and rl.get("ts") and now - rl["ts"] >= 120:
        upd0 = iso_ts((st or {}).get("now_iso")) if st else None
        if upd0 and upd0 > rl["ts"]:
            rl.update(verified="ok", verified_at=int(now), verified_note=f"status.json 在 {hhmm(upd0)} 恢复更新")
        else:
            pid = probe_pid(r)
            rl.update(verified="process_only" if pid else "failed", verified_at=int(now),
                      verified_note="进程在了，但 status.json 还没更新" if pid else "进程还是不在，拉起没成功")
        log(f"核对上次拉起（{hhmm(rl['ts'])}）：{rl['verified']}，{rl['verified_note']}")
    if st is None:
        return r
    upd = iso_ts(st.get("now_iso"))
    if upd is None or now - upd <= STATUS_STALE_SEC:
        return r
    nxt = iso_ts(st.get("next_wake"))
    rec = rec_info(r)
    overdue = nxt is None or now > nxt + 5 * 60
    if not overdue and not (rec and rec["should"]):
        return r                 # 还没到它自己约定的醒来时间（比如暂停拍照到明天），而且录音也不要求常驻：进程不在是正常的
    pid = probe_pid(r)
    if pid is None:
        log("status.json 很久没更新，但探测 pidof 失败，不下结论")
        return r
    if pid:
        log(f"status.json 已 {human(now - upd)} 没更新，但 App 进程还在（pid {pid}）：不拉起，原有 status_stale 检查照常")
        return r
    if isinstance(rl, dict) and not rl.get("dry_run") and now - rl.get("ts", 0) < RELAUNCH_COOLDOWN:
        log(f"App 进程不在，但 {human(now - rl['ts'])} 前刚拉起过（{rl.get('verified') or '待核对'}），冷却 {human(RELAUNCH_COOLDOWN)} 内不重复拉")
        return r
    log(f"App 进程不在，status.json 已 {human(now - upd)} 没更新 → 先经 adb 拉起")
    rec_rl = {"ts": int(now), "iso": dt.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"), "cmd": RELAUNCH_CMD,
              "status_age_min": int((now - upd) / 60), "verified": None, "tries": (rl.get("tries", 0) if isinstance(rl, dict) else 0) + 1}
    if args.dry_run or r.fx:
        log(f"[dry-run] 会执行：adb -s {r.dev} shell {RELAUNCH_CMD}" if args.dry_run else f"[夹具] 会执行（夹具模式不执行）：adb -s {r.dev} shell {RELAUNCH_CMD}")
        state["relaunch"] = {**rec_rl, "dry_run": True, "result": "只打印，没有执行"}
        return r
    rc, out = adb_sh(r, RELAUNCH_CMD, timeout=30)
    bad = rc != 0 or "Exception" in (out or "") or "Error" in (out or "")
    rec_rl.update(rc=rc, output=(out or "").strip()[-200:], sent=not bad)
    log(f"拉起广播{'失败' if bad else '已发出'}：{(out or '').strip()[-160:]}")
    time.sleep(10)
    pid2 = probe_pid(r)
    rec_rl["pid_after"] = pid2 or ""
    r2 = adb_read()
    if r2.ok:
        upd2 = iso_ts((r2.status or {}).get("now_iso"))
        if upd2 and upd2 > now:
            rec_rl.update(verified="ok", verified_at=int(time.time()), verified_note=f"拉起后 status.json 在 {hhmm(upd2)} 更新了")
            log(f"拉起后 status.json 已更新（{hhmm(upd2)}）：拉起成功")
        else:
            log(f"拉起后 10 秒：进程 {'在（pid ' + pid2 + '）' if pid2 else '仍不在'}，status.json 还没更新，下一轮再核对")
    state["relaunch"] = rec_rl
    try:
        with open(os.path.join(os.path.dirname(args.state or STATE_DEFAULT), "rec-fallback.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} App 进程不在（status.json {int((now - upd) / 60)} 分钟没更新）→ adb 拉起：{'失败' if bad else '已发出'} {(out or '').strip()[-100:]}\n")
    except OSError:
        pass
    return r2 if r2.ok else r


# ---------------------------------------------------------------------------
# 状态、发信

def load_state(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {"alerts": {}, "adb_fail_since": 0}


def save_state(path, s):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(s, open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def slug(s):
    return re.sub(r"[^A-Za-z0-9_-]+", "-", s).strip("-")[:40] or "x"


def send(text, key, args):
    """发一条提醒：按 notify.kind（lark / file / none），见 phone_conf.notify。--dry-run 时不真发。"""
    if args.dry_run:
        log("[dry-run] 不发提醒。会发：" + text.replace("\n", " ")[:200])
        return True
    return PC.notify(text, key)


def apply_alerts(state, issues, now, args, partial=False):
    """按冷却规则决定发什么，更新 state。partial=True 表示这一轮只看到了一部分（adb 不通），别把没看的当成恢复。
    返回 (本轮提醒的 issue 列表, 本轮恢复的条目列表)。"""
    alerts = state.setdefault("alerts", {})
    keys = {i.key: i for i in issues}
    to_send, recovered = [], []
    stamp = time.strftime("%Y%m%d%H%M", time.localtime(now))
    for k, i in keys.items():
        a = alerts.get(k)
        if a is None or not a.get("active"):
            # 新出现；如果是刚恢复不久（2 小时内）又坏了，先不重复发，等冷却过了仍没好再发
            silent = bool(a and now - a.get("last_sent", 0) < COOLDOWN)
            alerts[k] = {"first": now, "last_sent": a.get("last_sent", 0) if silent else now, "active": True,
                         "silent": silent, "reminders": 0, "title": i.title, "label": i.label}
            if not silent:
                to_send.append((i, False))
        else:
            a["title"], a["label"] = i.title, i.label
            due = now - a.get("last_sent", 0) >= COOLDOWN
            if a.get("silent") and due:
                a.update(silent=False, last_sent=now, reminders=0)
                to_send.append((i, False))
            elif not a.get("silent") and due and a.get("reminders", 0) < MAX_REMINDERS:
                a.update(last_sent=now, reminders=a.get("reminders", 0) + 1)
                to_send.append((i, True))
    if not partial:
        for k, a in list(alerts.items()):
            if k in keys:
                continue
            if a.get("active"):
                a["active"] = False
                if not a.get("silent"):
                    recovered.append((k, a))
            elif now - a.get("last_sent", 0) > 24 * 3600:
                del alerts[k]     # 恢复超过一天的记录清掉
    if to_send:
        lines = [f"- **{i.title}**{'（仍未恢复）' if again else ''}：{i.detail}" for i, again in to_send]
        text = f"【手机看护】{len(to_send)} 件事需要留意\n" + "\n".join(lines)
        key = "app-watch-" + "+".join(slug(i.key) for i, _ in to_send)[:60] + "-" + stamp
        if not send(text, key, args):
            for i, again in to_send:        # 没发出去：下一轮重试，别算成已提醒
                if again:
                    alerts[i.key].update(last_sent=now - COOLDOWN, reminders=max(0, alerts[i.key].get("reminders", 1) - 1))
                else:
                    alerts.pop(i.key, None)
    if recovered:
        lines = [f"- {a.get('label') or a.get('title', k)}（从 {hhmm(a.get('first', now))} 起，持续 {human(now - a.get('first', now))}）" for k, a in recovered]
        text = "【手机看护】已恢复\n" + "\n".join(lines)
        send(text, "app-watch-ok-" + "+".join(slug(k) for k, _ in recovered)[:60] + "-" + stamp, args)
    return [i for i, _ in to_send], recovered


PERM_LABEL = {"RECORD_AUDIO": "麦克风（全天录音）", "ACCESS_FINE_LOCATION": "精确定位", "ACCESS_COARSE_LOCATION": "大致定位",
              "ACCESS_BACKGROUND_LOCATION": "后台定位", "READ_SMS": "读短信", "READ_PHONE_STATE": "电话状态",
              "READ_CALL_LOG": "通话记录", "POST_NOTIFICATIONS": "发通知", "CAMERA": "相机"}


def perm_words(perms):
    names = [PERM_LABEL.get(p.rsplit(".", 1)[-1], p.rsplit(".", 1)[-1]) for p in perms]
    return "、".join(names[:6]) + (f" 等 {len(names)} 项" if len(names) > 6 else "")


def heal_step(r, args):
    """第 12 项：经 Daily Pilot 补回系统收走的 App 权限。返回 (issues, notes)。出什么错都只记备注，不影响别的检查。"""
    if args.fixture or args.dry_run or not r.dev:
        return [], []
    app = os.path.expanduser(prconfig.get("daily_pilot.app", None) or DP_APP_DEFAULT)
    home = os.path.expanduser(prconfig.get("daily_pilot.home", None) or DP_HOME_DEFAULT)
    if not os.path.isdir(os.path.join(app, "daily_pilot")) or not os.path.isdir(home):
        return [], [f"补权限：没找到 Daily Pilot 程序或设置目录（{app}、{home}），跳过"]
    code = ("import json, sys\nfrom daily_pilot.phone.companion import heal_permissions\n"
            "print(json.dumps(heal_permissions(sys.argv[1]), ensure_ascii=False))")
    env = dict(os.environ, PYTHONPATH=app, DAILY_PILOT_HOME=home, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               PATH=os.path.dirname(ADB) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"))
    try:
        p = subprocess.run([sys.executable, "-c", code, r.dev], capture_output=True, text=True, timeout=120, env=env, cwd=home)
        res = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        return [], [f"补权限：没跑成 {type(e).__name__}: {str(e)[:120]}（stderr：{(locals().get('p') and p.stderr or '')[-160:]}）"]
    notes, issues = [], []
    if res.get("skipped") and not res.get("lost"):
        notes.append(f"补权限：跳过（{res['skipped']}）")
    elif res.get("error"):
        notes.append(f"补权限：{res['error']}")
    if res.get("granted_again"):
        notes.append(f"补权限：系统收走了 {perm_words(res['granted_again'])}（多半是手机重启过），已补回")
        adb_sh(r, f"am broadcast -n {PKG}/.Tick >/dev/null 2>&1", timeout=20)     # 让 App 马上再试录音，不等它自己的重试
    if res.get("left_alone_new"):
        notes.append(f"补权限：{perm_words(res['left_alone_new'])} 是手机上手动关掉的，按规矩不动（对应功能用不了）")
    missing = res.get("still_missing") or (res.get("lost") if not res.get("ok") else [])
    if missing:
        why = f"{res['skipped']}。" if res.get("skipped") else ""
        fails = "；".join(res.get("failed") or [])[:200]
        issues.append(Issue("perm_lost", f"App 的 {perm_words(missing)} 权限被系统收走了，没补回来",
                            f"{why}{('pm grant 报错：' + fails + '。') if fails else ''}录音、定位这些会停着。"
                            f"手动补：adb -s {r.dev} shell pm grant {PKG} android.permission.<权限名>，或在手机设置里打开。",
                            label="App 权限被收走"))
    return issues, notes


def main():
    ap = argparse.ArgumentParser(description="手机看护（电脑侧）：读 Daily Pilot App 的 status/health，异常提醒")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不发提醒；状态默认不落盘")
    ap.add_argument("--fixture", help="不连手机：从这个目录读 status.json/health.json/df.txt/now.txt")
    ap.add_argument("--via", choices=["usb", "tailscale"], default="usb", help="配合 --fixture：这次是怎么连上手机的")
    ap.add_argument("--state", default=None, help=f"状态文件（默认 {STATE_DEFAULT}）")
    ap.add_argument("--min-free-gb", type=float, default=10.0, help="手机剩余空间低于这个就报（默认 10）")
    ap.add_argument("--recorder-parked", choices=["auto", "yes", "no"], default="auto", help="测试用：假装录音机夜间停着/没停")
    ap.add_argument("--now", type=int, default=None, help="测试用：假装现在是这个 epoch 秒（覆盖手机时钟）")
    ap.add_argument("--profile", default=None, help="（已弃用，改配 notify.lark.profile）")
    ap.add_argument("--chat-id", default=None, help="（已弃用，改配 notify.lark.chat_id）")
    ap.add_argument("--lark", default=None, help="（已弃用，改配 tools.lark_cli）")
    args = ap.parse_args()
    if not args.fixture:
        PC.need_phone("app_watch")      # 没配手机：「[跳过] …没配手机」退出码 0（--dry-run 同）

    state_path = args.state or STATE_DEFAULT
    persist = not (args.dry_run and args.state is None)
    state = load_state(state_path)

    r = fixture_read(args.fixture, args.via) if args.fixture else adb_read()
    if args.now:
        r.now = args.now
    now = args.now or (r.now if r.ok else time.time())
    log(f"读取 {'成功' if r.ok else '失败'}（设备 {r.dev or '?'}，通道 {r.via}）" + ("" if r.ok else f"：{r.err}"))

    if not r.ok:
        # adb 不通：记起点，超过 30 分钟才报；别的检查没数据，不动它们的状态
        if not state.get("adb_fail_since"):
            state["adb_fail_since"] = now
        down = now - state["adb_fail_since"]
        issues = []
        away_since = watchdog_away(now)
        if down >= ADB_DOWN_SEC and phone_away_expected(now):
            log(f"adb 不通 {human(down)}：现在是本人带手机离开的时段（{AWAY_NOTE}），连不上是正常的，不报")
        elif down >= ADB_DOWN_SEC and away_since is not None and now - away_since < ADB_AWAY_HOLD_SEC:
            log(f"adb 不通 {human(down)}：看门狗说手机在私网外面（离开约 {human(now - away_since)}，出门、没网或关机），不是 adb 的问题，满 {ADB_AWAY_HOLD_SEC // 3600} 小时才报")
        elif down >= ADB_DOWN_SEC:
            away_txt = f"看门狗记着手机离开私网约 {human(now - away_since)}（出门、没网或关机）。" if away_since is not None else ""
            issues.append(Issue("adb_down", f"手机 adb 连不上已 {human(down)}", f"{r.err[:120]}。{away_txt}手机可能关机、没网、Tailscale 掉了或出了局域网（Mac 的 ts_watchdog 会自救）。", label="adb 连不上"))
        else:
            log(f"adb 不通 {human(down)}，未满 30 分钟，先不报")
        apply_alerts(state, issues, now, args, partial=True)
    else:
        state["adb_fail_since"] = 0
        heal_issues, heal_notes = heal_step(r, args)   # 先补权限（手机重启后系统会收走），再看进程、录音
        r = relaunch_step(r, state, now, args)        # 进程不在先拉起；拉起后重读过就用新读到的
        if args.now:
            r.now = args.now
        now = args.now or r.now
        issues, notes = evaluate(r, args.min_free_gb, args.recorder_parked)
        issues += heal_issues
        notes += heal_notes
        rec_issues, rec_notes = rec_guard(r, state, now, args, os.path.join(os.path.dirname(state_path), "rec-fallback.log"))
        issues += rec_issues
        notes += rec_notes
        if not args.fixture:
            try:      # 手机上的「时间线」本机中转（App 被排除在 Tailscale 外，靠它读电脑；见 tl_relay.py），不在就起，只记备注不发提醒
                import tl_relay
                notes.append("时间线中转：" + tl_relay.ensure(r.dev, dry_run=args.dry_run))
            except Exception as e:
                notes.append(f"时间线中转：检查失败 {type(e).__name__}: {e}")
        rl = state.get("relaunch")
        if isinstance(rl, dict) and not rl.get("dry_run") and now - rl.get("ts", 0) < 2 * 3600:
            for i in issues:
                if i.key == "status_stale":
                    i.detail += f" 已在 {hhmm(rl['ts'])} 经 adb 拉起过 App（{rl.get('verified') or '待核对'}）。"
        for n in notes:
            log("备注：" + n)
        if issues:
            for i in issues:
                log(f"异常 [{i.key}] {i.title}：{i.detail}")
        else:
            log("一切正常")
        to_send, recovered = apply_alerts(state, issues, now, args)
        log(f"本轮发信：提醒 {len(to_send)} 件，恢复 {len(recovered)} 件")
    state["last_run"] = int(now)
    if persist:
        save_state(state_path, state)


if __name__ == "__main__":
    main()
