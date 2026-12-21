#!/usr/bin/env python3
"""phone_health：查手机上记录有没有在正常记，能远程修的顺手修。纯脚本，不花 token。

  python3 scripts/phone_health.py          查一次，打印结果（能修的会修）
  python3 scripts/phone_health.py --resume 只查录音机是否被通话打断后停着，是就重开（只在 phone.xiaomi_recorder=true 时有用）
  python3 scripts/phone_health.py --rotate 轮换全天录音文件（只在 phone.xiaomi_recorder=true 时有用），失败提醒
  python3 scripts/phone_health.py --watch  （每次还会查录音机是不是被通话打断后停着，是就自动重开）  给看门狗用：每 15 分钟最多查一次，问题连续两次都在才提醒，好了也说一声
  python3 scripts/phone_health.py --morning 早上开一个新录音文件（只在 phone.xiaomi_recorder=true 时有用；夜里在家停过的录音由它接回来，不在家也照开）
  python3 scripts/phone_health.py --dry-run --at 23:30 [--home yes|no|unknown] [--rec yes|no] [--stopped yes|no] [--mode resume|rotate|morning]
                                           只打印「在这个时刻、这种情况下三个任务会做什么」，不动手机；不给的条件读手机和状态文件的真实值
  python3 scripts/phone_health.py --dry-run --matrix   把各种组合打成表
  （只供测试）--resume --force-quiet-home / --force-quiet-away：假装现在是夜里且人在家（停）/ 不在家（开回来），真动手机；
              停完 120 秒内正常的 --resume、看门狗不会抢着重开，免得和测试撞车

查什么：
- 录音：全天录音由 Daily Pilot App 主录时（scratch/remote/app_rec_primary<后缀> 文件在，10-15 19:30 起）查 App 的录音状态（App 命令接口 rec status：state、should_record、down_ms、svc_alive，
  正在录时再看当前段文件有没有在长），只有 App 真没在录才提醒：该录而没在录（down/error）超过 10 分钟、模块被关、被占麦暂停超过 60 分钟、说在录但文件 5 分钟没长。
  夜间在家按规则不录（state=night）、人工停（stopped）、刚起（starting）、短暂暂停都不算问题。小米录音机这时只是兜底，在不在录只记进信息，不再单独触发提醒
  （11-10 因此对着正常的手机反复发「录音机没在录」又「恢复正常」，把本人吓到）。
  没有 App 主录标记时（老办法）：录音机（phone.xiaomi_recorder=true 才查，只有小米手机有）前台服务在、最新录音文件 3 分钟内还在长。停了修不了（要在手机上点开始），只提醒。
- 读不到手机（链路差、手机在外面、adb 命令超时）不是故障：这一轮记为「读不到」，上次的提醒状态原样保留，不提醒、也不算「恢复正常」。手机外出时的断线归 ts_watchdog / app_watch 管。
- 提醒的去重：问题文字里的数字不参与比较（「最新点 4 分钟前」变成「5 分钟前」还是同一个问题）；连续两次都在才提醒；连续两次都没了才发「恢复正常」；
  quiet.alerts 配的时段里不发，过了时段还在的照发。
- 定位：手机上 Daily Pilot App 的最新定位点 25 分钟内有新的就没事。phone.gpslogger=true 时，App 没在出点才轮到老的 GPSLogger 当后备：服务在、最新记录 20 分钟内有新点；
  服务没了、或服务在但没出点，都发广播重启（不用 logonce，它会把常驻记录停掉）。GPSLogger 退役后，建一个 scratch/remote/gpslogger_retired_<机器后缀> 文件（touch 即可），
  体检就彻底不管它、也不再重启它，定位只看 App。
- 空间少于 phone.health.free_gb_alert GB、电量低于 phone.health.battery_alert_pct% 且没充电（设 0 = 不提醒）。

夜间在家就停（可选，缺省不启用：quiet.phone_rec.start / end 留空）：
- 安静时段由 quiet.phone_rec 配，如 23:00–07:00。在家（定位优先），四档依次看，前一档有结论就不看后一档：① App 最近 20 分钟内的定位点
  （精度不超过家的半径；离家 ≤ 半径算在家，否则不在家；家取自 profile.json 的 places，kind=home）；② App 自己判的 status.home
  （只在它依据的是新鲜定位、home_basis 以 loc: 开头时采用）；③ GPSLogger 最近 20 分钟内的点（同样的规则；GPSLogger 停了就落空）；
  ④ 都没有新鲜可用的定位才看 Wi-Fi（连着 phone.home_wifi 名单里的，或 profile.json 里家的 wifi，算在家）；
  全都证明不了就当「不在家」，照常录（宁可多录，不能漏录）。
- --resume：安静时段且在家 → 录音机在录就停掉并保存一次（记状态，之后每分钟只看不动，不会又重开）；不在家 → 照常恢复，
  停过之后人离开家（或定位不可用）就把录音开回来；回到家再停（一晚最多停 quiet.phone_rec.max_stops 次，缺省 3，防定位忽有忽无来回折腾）。
- --rotate：安静时段且在家就跳过，不把录音开起来。--morning：开新文件，不管在不在家。
- 通话中（含微信语音）不碰录音机，等挂断。电话录音、微信等应用通话录音是系统另录的，不受影响。
- 状态在 scratch/remote/quiet_state*.json（和 health_state 分开存，免得被看门狗的整体回写盖掉）。
"""
import base64, csv, datetime as dt, glob, json, math, os, re, shlex, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prconfig  # noqa: E402
ADB = prconfig.tool("adb")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import devices  # noqa: E402  只用 devices.rec_button（按屏幕尺寸算录音按钮位置）；选哪台手机走 phone_conf
import phone_conf as PC  # noqa: E402
_D = PC.device(required=False)    # 没配手机时是占位字典；真动手机的入口先 PC.need_phone()
STATE = os.path.join(ROOT, "scratch", "remote", f"health_state{_D['suffix']}.json")
REC_DIR = "/sdcard/Android/data/com.android.soundrecorder/files"
GPS_DIR = "/storage/emulated/0/Android/data/com.mendhak.gpslogger/files"
GPS_CMD = "am broadcast -a com.mendhak.gpslogger.TASKER_COMMAND -n com.mendhak.gpslogger/.TaskerReceiver"
APP_AUTH = PC.app_authority()                     # 手机上 Daily Pilot App 的命令接口（和 app.py 同一个）
APP_LOC_MAX_AGE = 25 * 60                         # 体检：App 最新定位点超过 25 分钟没出新的就算没在记（静止时它 15 分钟取一次点）
INTERVAL = 15 * 60
# 夜间在家就停（可选，quiet.phone_rec 留空 = 不启用）
QUIET = PC.quiet_window("phone_rec")              # (开始分钟, 结束分钟)，None = 不启用
QUIET_START, QUIET_END = QUIET if QUIET else (0, 0)
DEMO_WINDOW = (23 * 60, 7 * 60)                  # 只给 --dry-run 演示规则用（quiet.phone_rec 没配时）
HOME_MAX_AGE = 20 * 60                            # 定位点超过 20 分钟就当拿不到
QUIET_MAX_STOPS = int(prconfig.get("quiet.phone_rec.max_stops", 0) or 3)   # 一晚最多停几次（定位忽有忽无时防来回折腾）
HOME_WIFI = list(prconfig.get("phone.home_wifi", []) or [])   # 家里的 Wi-Fi 名称（和眼镜线统一的「在家」定义；公司的别放进来）
try:
    PROFILE_JSON = os.path.join(PC.tl_root(), "profile.json")
except Exception:                                 # 数据根没配：读不到家的位置，用缓存
    PROFILE_JSON = ""
REMOTE_DIR = os.path.join(ROOT, "scratch", "remote")
HOME_CACHE = os.path.join(REMOTE_DIR, "home_place.json")   # profile.json 读到过的家，硬盘没挂上时用
GPS_RETIRED = os.path.join(REMOTE_DIR, f"gpslogger_retired{_D['suffix']}")   # 这个文件在 = GPSLogger 已退役（定位全靠 App）：体检不再管它、不再重启它
QUIET_STATE = os.path.join(REMOTE_DIR, f"quiet_state{_D['suffix']}.json")
APP_PRIMARY = os.path.join(REMOTE_DIR, f"app_rec_primary{_D['suffix']}")   # 这个文件在 = 全天录音由 App 主录（10-15 19:30 起）：小米录音机不再由这里停开；App 掉了由 app_watch.py 拉起小米兜底
APP_REC_DIR = PC.app_files_dir() + "/rec"          # App 全天录音目录：rec/<YYYYMMDD>/rec_<日期>_<时分秒>.aac（正在录）/.m4a（段结束转好），rec/state.json 每 10 秒刷新
APP_REC_DOWN_ALERT = 10 * 60                      # 该录而没在录（down/error）超过这么久才算问题（和 App 的 rec_red、app_watch 的 10 分钟一致）
APP_REC_PAUSE_ALERT = 60 * 60                     # 被占麦/暂停超过这么久才算问题（电话、微信通话、语音输入几分钟是常事）
APP_REC_FILE_STALE = 5 * 60                       # App 说在录，当前段文件超过这么久没长才算问题（正在录的 .aac 每秒在长）
UNREADABLE = "读不到"                              # check() 的信息里有这一项 = 这一轮没读成手机（链路差、命令超时），不是故障，不能当问题也不能当「恢复」
ALERT_CLEAR_N = 2                                 # 已提醒的问题要连续这么多次体检都没了，才发「恢复正常」
FORCE_HOLD = 120                                  # 测试强制停录音后，别的任务让手的秒数


def sh(dev, cmd, timeout=30):
    r = subprocess.run([ADB, "-s", dev, "shell", cmd], capture_output=True, text=True, timeout=timeout)
    return r.stdout


def newest_age(dev, d, now):
    """目录里最新文件离现在多少秒；没有文件返回 None。"""
    out = sh(dev, f"cd '{d}' 2>/dev/null && for f in $(ls -1t | head -1); do stat -c %Y \"$f\"; done").strip()
    return now - int(out) if out.isdigit() else None


class LinkError(Exception):
    """读手机时链路不通（adb 不通、命令超时）：不是手机的故障，check() 记为「读不到」。"""


def _adb_alive(dev):
    try:
        return sh(dev, "echo ok", timeout=10).strip() == "ok"
    except Exception:
        return False


def check(dev):
    """返回 (问题列表, 信息, 做了的修复)。读不到手机（adb 不通、命令超时）不算问题：问题列表为空、信息里 UNREADABLE 一项写原因，
    watch() 看到它就不动提醒状态（以前把「体检命令出错」当成一个问题，已提醒的真问题就被算成「恢复正常」，下一轮又重新提醒）。"""
    try:
        return _check(dev)
    except LinkError as e:
        return [], {UNREADABLE: str(e)}, []
    except Exception as e:  # 手机半通不通时某条命令超时
        return [], {UNREADABLE: f"体检命令出错（{type(e).__name__}），手机可能连不稳"}, []


def judge_app_rec(st, now_ms, file_age=None):
    """App 录音状态 → (问题列表, 一句信息)。纯函数。st：rec status 的回包（缺的字段按没有；state.json 也能凑出这几个字段）；
    now_ms：手机现在的毫秒数；file_age：当前段文件多少秒没长了（None = 不知道）。
    state：off 模块关 / recording / paused 被占麦或人工暂停 / night 夜间在家按规则不录 / stopped 人工停 / down 该录但服务不在 / starting / error。
    只有 App 真没在录才算问题：模块关着、该录而 down/error 超过 10 分钟、暂停超过 60 分钟、说在录但服务没心跳或文件 5 分钟没长。night、stopped、starting 都正常。"""
    state, reason = str(st.get("state") or ""), str(st.get("state_reason") or "")
    problems = []
    if state == "off" or st.get("enabled") is False:
        problems.append("App 录音模块是关着的（全天录音由 App 主录，要在 App 里把录音打开）")
    elif state == "recording":
        if st.get("svc_alive") is False:
            problems.append("App 录音状态是在录，但录音服务的心跳断了")
        elif file_age is not None and file_age > APP_REC_FILE_STALE:
            problems.append(f"App 说在录，但当前录音文件已 {int(file_age // 60)} 分钟没长")
    elif state == "paused":
        ps = st.get("pause_since_ms") or 0
        if ps and (now_ms - ps) / 1000 > APP_REC_PAUSE_ALERT:
            problems.append(f"App 录音被占麦或暂停了 {int((now_ms - ps) / 60000)} 分钟（{st.get('pause_reason') or reason or '不明'}）")
    elif state in ("down", "error"):
        down_s = (st.get("down_ms") or 0) / 1000
        if st.get("should_record", True) and down_s > APP_REC_DOWN_ALERT:
            problems.append(f"App 录音停了 {int(down_s // 60)} 分钟（{reason or state}）")
    cn = {"recording": "在录", "paused": "暂停中", "night": "夜间按规则不录", "stopped": "人工停着", "down": "掉线了", "error": "出错", "off": "模块关着", "starting": "正在启动"}
    text = f"App {cn.get(state, state or '状态不明')}" + (f"（{reason}）" if reason and state not in ("night",) else "")
    if st.get("today_rec_ms"):
        text += f"，今天已录 {st['today_rec_ms'] / 3600000:.1f} 小时"
    if file_age is not None and state == "recording":
        text += f"，当前段 {int(file_age)} 秒前还在长"
    return problems, text


def app_rec_file_age(dev, st, now):
    """App 正在录的那一段文件离现在多少秒没长；找不到文件返回 None。status 里的 file 是 .m4a 名，正在录时实际是同名 .aac。"""
    m = re.fullmatch(r"(rec_(\d{8})_\d{6})\.(?:m4a|aac)", str(st.get("file") or ""))
    if not m:
        return None
    stem, day = m.group(1), m.group(2)
    out = sh(dev, f"cd '{APP_REC_DIR}/{day}' 2>/dev/null && stat -c %Y {stem}.aac {stem}.m4a 2>/dev/null | sort -n | tail -1", timeout=20).strip()
    return max(0, now - int(out)) if out.isdigit() else None


def check_app_rec(dev, now):
    """App 主录时的录音检查，返回 (问题列表, 信息)。先问 App 的命令接口（rec status）；App 不应答、adb 还通，就读它自己写的 rec/state.json；
    都读不到、adb 又通：算一个问题（App 没回包）。adb 不通：抛 LinkError（读不到，不是问题）。"""
    now_ms = now * 1000
    try:
        st, _ = app_ctl(dev, "rec", '{"cmd":"status"}', timeout=25)
    except Exception as e:
        if not _adb_alive(dev):
            raise LinkError(f"读 App 录音状态时 adb 不通（{type(e).__name__}）")
        raw = sh(dev, f"cat '{APP_REC_DIR}/state.json' 2>/dev/null", timeout=15)
        try:
            st = json.loads(raw)
            st["svc_alive"] = now_ms - (st.get("last_beat_ms") or 0) < 40_000
            st.setdefault("down_ms", 0 if st["svc_alive"] else now_ms - (st.get("last_beat_ms") or now_ms))
            if not st["svc_alive"] and st.get("state") == "recording":
                st["state"] = "down"        # 心跳断了还写着 recording = 服务已经没了
        except ValueError:
            return ["App 录音状态读不出（App 的命令接口没回包，rec/state.json 也读不到，但 adb 是通的）"], "App 录音状态读不出"
    age = app_rec_file_age(dev, st, now) if st.get("state") == "recording" else None
    return judge_app_rec(st, now_ms, age)


def _check(dev):
    problems, info, fixes = [], {}, []
    try:
        now = int(sh(dev, "date +%s", timeout=15).strip())
    except Exception:
        raise LinkError("连不上手机（adb 不通）")
    # 全天录音由 App 主录（标记文件在）：查 App 的录音状态；小米录音机只是兜底，在不在录记进信息，不再单独触发提醒
    if os.path.exists(APP_PRIMARY):
        rec_problems, rec_text = check_app_rec(dev, now)
        problems += rec_problems
        info["录音"] = rec_text
        if PC.xiaomi_recorder():
            try:
                fg = "isForeground=true" in sh(dev, "dumpsys activity services com.android.soundrecorder")
                info["小米录音机"] = "在录（兜底）" if fg else "没在录（正常：App 主录，它只是兜底）"
            except Exception:
                pass
    # 录音机（小米系统录音机，phone.xiaomi_recorder=true 才管；没有 App 主录标记时的老办法）。文件名带空格，ls -t 取最新要整行处理
    elif PC.xiaomi_recorder():
        rec_fg = "isForeground=true" in sh(dev, "dumpsys activity services com.android.soundrecorder")
        out = sh(dev, f"cd '{REC_DIR}' && f=$(ls -1t *.mp3 *.m4a 2>/dev/null | head -1) && stat -c %Y \"$f\"").strip()
        rec_age = now - int(out) if out.isdigit() else None
        info["录音"] = ("在录" if rec_fg else "没在录") + (f"，最新文件 {rec_age // 60} 分钟前更新" if rec_age is not None else "，没有录音文件")
        if not rec_fg or rec_age is None or rec_age > 180:
            if quiet_parked():  # 夜间在家按规矩停着，不是故障
                info["录音"] += "（夜间在家，按规矩停着）"
            else:
                problems.append("录音机没在录（要在手机上打开录音机点开始）")
    # 定位：App 优先（App 的定位是主来源）；GPSLogger 是老来源（phone.gpslogger=true 才管），退役（GPS_RETIRED 文件在）后不再管它
    retired = os.path.exists(GPS_RETIRED) or not PC.gpslogger()
    app_age, app_note = None, ""
    try:
        _, app_pts = app_loc_points(dev)
        app_age = now - app_pts[-1]["ts"] if app_pts else None
        app_note = ("App 定位最新点 %d 分钟前" % (app_age // 60)) if app_age is not None else "App 定位今天还没有点"
    except Exception as e:
        if not _adb_alive(dev):
            raise LinkError(f"读 App 定位时 adb 不通（{type(e).__name__}）")
        app_note = f"读 App 定位出错（{type(e).__name__}）"
    app_ok = app_age is not None and 0 <= app_age <= APP_LOC_MAX_AGE
    gps_fg = (not retired) and PC.gpslogger() and "isForeground=true" in sh(dev, "dumpsys activity services com.mendhak.gpslogger")
    gps_age = newest_age(dev, GPS_DIR, now) if ((not retired) and PC.gpslogger()) else None
    gps_note = ("GPSLogger 在跑" if gps_fg else "GPSLogger 没跑") + (f"，最新点 {gps_age // 60} 分钟前" if gps_age is not None else "，没有记录文件")
    gps_ok = gps_fg and gps_age is not None and gps_age <= 20 * 60
    if app_ok:
        info["定位"] = app_note + "；" + gps_note + ("（已退役，不再管）" if retired else "（后备，App 在出点就不管它）")
    elif retired:
        info["定位"] = app_note + "；GPSLogger 已退役（" + gps_note + "，不再管）"
        problems.append("定位没在记（" + app_note + "）")
    else:      # App 没在出点：GPSLogger 作后备，该重启就重启
        info["定位"] = app_note + "；" + gps_note
        if not gps_fg:
            sh(dev, f"{GPS_CMD} --ez immediatestart true")
            fixes.append("重启了 GPSLogger")
        elif gps_age is None or gps_age > 20 * 60:
            # 不能用 logonce：它记完一个点会把常驻记录停掉（10-10 踩过）
            sh(dev, f"{GPS_CMD} --ez immediatestop true; sleep 2; {GPS_CMD} --ez immediatestart true")
            fixes.append("重启了 GPSLogger（服务在但没出点）")
        if not gps_ok:
            problems.append("定位没在记")
        elif app_age is not None:                      # GPSLogger 还在记，数据没断；但 App 是主来源，它断了要知道
            problems.append("App 定位没出新点（" + app_note + "；GPSLogger 还在记）")
    # 空间、电量
    df = sh(dev, "df -Pk /sdcard | tail -1").split()
    free_gb = int(df[3]) / 1024 / 1024 if len(df) > 3 and df[3].isdigit() else None
    bat = sh(dev, "dumpsys battery")
    level = next((int(l.split(":")[1]) for l in bat.splitlines() if l.strip().startswith("level:")), None)
    charging = any(l.strip() in ("AC powered: true", "USB powered: true", "Wireless powered: true") for l in bat.splitlines())
    info["空间"] = f"剩 {free_gb:.0f}GB" if free_gb is not None else "读不出"
    info["电量"] = f"{level}%" + ("，充电中" if charging else "")
    min_gb, min_pct = float(prconfig.get("phone.health.free_gb_alert", 5.0)), int(prconfig.get("phone.health.battery_alert_pct", 20))
    if min_gb and free_gb is not None and free_gb < min_gb:
        problems.append(f"手机空间只剩 {free_gb:.1f}GB")
    if min_pct and level is not None and level < min_pct and not charging:
        problems.append(f"电量 {level}%，没充电")
    return problems, info, fixes


def recording(dev):
    """录音机前台服务在、且最新文件 10 秒内在长 → 返回文件名，否则 None。"""
    if "isForeground=true" not in sh(dev, "dumpsys activity services com.android.soundrecorder"):
        return None
    q = f"cd '{REC_DIR}' && f=$(ls -1t *.mp3 2>/dev/null | head -1) && echo \"$f\" && stat -c %s \"$f\""
    a = sh(dev, q).splitlines()
    time.sleep(10)
    b = sh(dev, q).splitlines()
    return b[0] if len(a) == 2 and len(b) == 2 and a[0] == b[0] and a[1].isdigit() and b[1].isdigit() and int(b[1]) > int(a[1]) else None


NEWEST_MP3 = f"cd '{REC_DIR}' && ls -1t *.mp3 2>/dev/null | head -1"


def open_new_file(dev, before, was_awake):
    """用「直接录音」入口开新录音文件（原 rotate 里的后半段，原样抽出来给 rotate 和夜间重开共用）：
    有图案锁先解锁，唤醒后开录；入口没自动开录（没出新文件）才点底部圆按钮，出了新文件却还没判到在长时不点，
    免得把正在录的停掉；最后回桌面（原来灭屏的再灭掉）。before 是开录前最新的文件名。返回在长的新文件名，没开起来返回 None。"""
    try:  # 有图案锁时先解锁（2026-10-13）
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import unlock
        unlock.ensure_unlocked(dev)
    except (Exception, SystemExit):
        pass
    sh(dev, "input keyevent KEYCODE_WAKEUP; am start -a miui.intent.action.DIRECT_RECORD -n com.android.soundrecorder/.SoundRecorder")
    time.sleep(6)
    new = recording(dev)
    if not new and sh(dev, NEWEST_MP3).strip() == before:
        # 1080x2400 下约 540,2172
        sh(dev, "input tap %d %d" % devices.rec_button(_D))
        time.sleep(4)
        new = recording(dev)
    sh(dev, "input keyevent KEYCODE_HOME" + ("" if was_awake else "; input keyevent KEYCODE_SLEEP"))
    return new


def rotate(dev):
    """轮换全天录音文件：强停录音机（MP3 被强停也完好，10-10 实测），再用「直接录音」入口开新文件。
    录音机不停文件就一直长、手机上也删不掉，所以每天凌晨轮换一次。灭屏时也能做（红米没锁屏密码时实测；
    日常机有锁屏密码要再测）；原来灭屏的做完再灭掉。断录约 8 秒。返回 (成功, 说明)。"""
    old = recording(dev)
    before = sh(dev, NEWEST_MP3).strip()
    was_awake = "mWakefulness=Awake" in sh(dev, "dumpsys power | grep mWakefulness=")
    sh(dev, "am force-stop com.android.soundrecorder")
    time.sleep(2)
    new = open_new_file(dev, before, was_awake)
    ok = bool(new) and new != old
    return ok, f"旧文件 {old or '无'} → 新文件 {new or '没开起来'}"


def notify(text, key):
    if _D["key"] != "test":  # 非测试机的提醒带上机名，免得和测试机混
        text, key = f"【{_D['name']}】{text}", f"{_D['key']}-{key}"
    PC.notify(text, key)      # 按 notify.kind：飞书 / 写文件 / 只打印


def load_state():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(STATE + ".tmp", STATE)


def resume_if_stalled(dev, state):
    """来电或微信通话会让录音机暂停，挂断后不自己恢复（10-10 实测）。看门狗每 3 分钟查一次：
    录音机还挂着但文件 1 分钟没长、且现在没在通话，就轮换一次把录音救回来。返回说明或 None。"""
    try:
        now = int(sh(dev, "date +%s", timeout=15).strip())
    except Exception:
        return None
    if "isForeground=true" not in sh(dev, "dumpsys activity services com.android.soundrecorder"):
        return None  # 录音机整个没了归 check 管（提醒本人）
    out = sh(dev, f"cd '{REC_DIR}' && f=$(ls -1t *.mp3 2>/dev/null | head -1) && stat -c %Y \"$f\"").strip()
    if not out.isdigit() or now - int(out) < 60:
        return None
    in_call = "mCallState=0" not in sh(dev, "dumpsys telephony.registry | grep -m1 mCallState=").replace(" ", "")
    audio_mode = sh(dev, "dumpsys audio 2>/dev/null | grep -m1 'Actual mode'")  # 微信语音时是 MODE_IN_COMMUNICATION
    if in_call or (audio_mode.strip() and "MODE_NORMAL" not in audio_mode):
        return None  # 还在通话，等挂断
    # 每分钟的 --resume 和看门狗都会走到这里：加锁，免得同时重开两次
    lock = PC.try_lock(STATE + ".lock")
    if lock is None:
        return None
    try:
        if time.time() - state.get("last_resume", 0) < 120:
            return None
        state["last_resume"] = time.time()
        ok, msg = rotate(dev)
        state.setdefault("resumes", []).append(time.strftime("%m-%d %H:%M") + (" 成功 " if ok else " 失败 ") + msg)
        state["resumes"] = state["resumes"][-30:]
        if not ok:
            notify("【手机记录体检】录音机通话后没恢复，自动重开也没成功，要在手机上打开录音机点开始。" + msg,
                   "phone-resume-" + time.strftime("%Y%m%d%H%M"))
        return msg
    finally:
        try:
            lock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 夜间在家就停（2026-10-15）。规则见文件开头的说明。


def _log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, flush=True)


def in_quiet(minute_of_day):
    return PC.in_window(QUIET, minute_of_day)       # quiet.phone_rec 没配 = 永远不在安静时段（夜间不停录音）


def quiet_session(now):
    """这一夜的编号＝安静时段开始那天的日期；不在安静时段返回 None。"""
    m = now.hour * 60 + now.minute
    if not in_quiet(m):
        return None
    if QUIET_START > QUIET_END and m < QUIET_END:     # 跨零点的窗口，零点之后算前一天开始的那一夜
        return (now.date() - dt.timedelta(days=1)).isoformat()
    return now.date().isoformat()


def home_place():
    """家的位置：profile.json 的 places 里 kind=home。读到就缓存一份，外接硬盘没挂上时用缓存；都没有返回 None。"""
    try:
        h = next(p for p in json.load(open(PROFILE_JSON, encoding="utf-8")).get("places", []) if p.get("kind") == "home")
        place = {"name": h.get("name", "家"), "lat": float(h["lat"]), "lon": float(h["lon"]), "radius": float(h["radius"]), "wifi": list(h.get("wifi", []))}
        try:
            if _read_json(HOME_CACHE) != place:
                os.makedirs(REMOTE_DIR, exist_ok=True)
                json.dump(place, open(HOME_CACHE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
                os.replace(HOME_CACHE + ".tmp", HOME_CACHE)
        except OSError:
            pass
        return place
    except Exception:
        return _read_json(HOME_CACHE) or None


def _read_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {}


def distance_m(lat1, lon1, lat2, lon2):
    p = math.radians
    a = math.sin(p(lat2 - lat1) / 2) ** 2 + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def app_ctl(dev, method, arg=None, timeout=30):
    """调手机上 App 的命令接口（content call），返回回包 JSON（b64 解码后）和手机当前秒数；解析不了抛 RuntimeError。"""
    cmd = f"content call --uri content://{APP_AUTH} --method {method}" + (f" --arg {shlex.quote(arg)}" if arg is not None else "")
    out = sh(dev, f"date +%s; {cmd}", timeout=timeout)
    first, _, rest = out.partition("\n")
    m = re.search(r"b64=([A-Za-z0-9+/]*={0,2})", re.sub(r"[\r\n]+", "", rest))
    if not first.strip().isdigit() or not m:
        raise RuntimeError("App 没回包（没装、没开，或 adb 不通）")
    s = m.group(1)
    return json.loads(base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-8")), int(first.strip())


def app_loc_points(dev, lines=300):
    """App 时间轴尾部的定位点（kind=fix 取点、passive 顺带点），按时间排。返回 (手机现在的秒数, [{ts 秒, lat, lon, acc, kind}])。
    今天文件里没有（刚过零点）就再看昨天的。"""
    pts, now = [], None
    for day in ("", time.strftime("%Y%m%d", time.localtime(time.time() - 86400))):
        obj, now = app_ctl(dev, "timeline", f"{day}:{lines}")
        for e in obj.get("lines") or []:
            if isinstance(e, dict) and e.get("source") == "loc" and e.get("kind") in ("fix", "passive"):
                d = e.get("data") or {}
                try:
                    pts.append({"ts": float(e["ts"]) / 1000, "lat": float(d["lat"]), "lon": float(d["lon"]), "kind": e["kind"],
                                "acc": float(d["acc"]) if isinstance(d.get("acc"), (int, float)) else None})
                except (KeyError, ValueError, TypeError):
                    continue
        if pts:
            break
    return now, sorted(pts, key=lambda p: p["ts"])


def app_point_home(dev):
    """用 App 的最新定位点判断（第一档）。返回 (状态, 说明)，规则和 gps_home 一样：新鲜（≤20 分钟）、精度不超过家的半径才算数。"""
    place = home_place()
    if not place:
        return "unknown", "家的位置读不到（profile.json 和缓存都没有）"
    try:
        now, pts = app_loc_points(dev)
    except Exception as e:
        return "unknown", f"读 App 定位出错（{type(e).__name__}：{str(e)[:60]}）"
    if not pts:
        return "unknown", "App 里还没有定位点"
    fresh = [p for p in pts if -120 <= now - p["ts"] <= HOME_MAX_AGE]
    if not fresh:
        return "unknown", f"App 最新定位点是 {(now - pts[-1]['ts']) / 60:.0f} 分钟前的，太旧"
    good = [p for p in fresh if p["acc"] is None or p["acc"] <= place["radius"]]
    if not good:
        return "unknown", f"App 最新定位点精度 {fresh[-1]['acc']:.0f} 米比半径还差，不算数"
    pt = good[-1]
    dist = distance_m(place["lat"], place["lon"], pt["lat"], pt["lon"])
    desc = f"App {'取点' if pt['kind'] == 'fix' else '顺带点'} {(now - pt['ts']) / 60:.0f} 分钟前，离{place['name']} {dist:.0f} 米（半径 {place['radius']:.0f}）"
    return ("yes" if dist <= place["radius"] else "no"), desc


def app_status_home(dev):
    """App 自己判的在不在家（第二档）：status.home，只在它依据的是新鲜定位（home_basis 以 loc: 开头）时采用；
    依据是 Wi-Fi 的归后面的 Wi-Fi 档，状态太旧或没有定位的不算。返回 (状态, 说明)。"""
    try:
        obj, now = app_ctl(dev, "status")
    except Exception as e:
        return "unknown", f"读 App 状态出错（{type(e).__name__}）"
    st = obj.get("status") or {}
    basis = str(st.get("home_basis") or "")
    try:
        age = now - dt.datetime.fromisoformat(st["now_iso"]).timestamp()
    except Exception:
        age = None
    desc = f"App 自己判 home={st.get('home')}，依据 {basis or '无'}" + (f"，状态 {age / 60:.0f} 分钟前" if age is not None else "")
    if basis.startswith("loc:") and age is not None and -120 <= age <= HOME_MAX_AGE and isinstance(st.get("home"), bool):
        return ("yes" if st["home"] else "no"), desc
    return "unknown", desc + "（不是新鲜定位，不采用）"


def last_gps_point(dev):
    """读 GPSLogger 最新 CSV 的最后几行。返回 (手机现在的秒数, 最新的有效点 {lat, lon, acc, ts} 或 None)。
    按表头找列（lat、lon、accuracy、timestamp_ms）；最后一行可能正在写，解析不了就跳过。"""
    out = sh(dev, f"date +%s; cd '{GPS_DIR}' 2>/dev/null && f=$(ls -1t *.csv 2>/dev/null | head -1) && [ -n \"$f\" ] && head -n 1 \"$f\" && tail -n 6 \"$f\"",
             timeout=20).splitlines()
    now = int(out[0].strip())
    if len(out) < 3:
        return now, None
    head = next(csv.reader([out[1]]))
    idx = {k: head.index(k) for k in ("lat", "lon", "accuracy", "timestamp_ms")}
    best = None
    for line in out[2:]:
        if line.startswith("time,"):
            continue
        try:
            r = next(csv.reader([line]))
            pt = {"lat": float(r[idx["lat"]]), "lon": float(r[idx["lon"]]), "ts": int(r[idx["timestamp_ms"]]) / 1000,
                  "acc": float(r[idx["accuracy"]]) if r[idx["accuracy"]] else None}
        except (ValueError, IndexError, StopIteration):
            continue
        if best is None or pt["ts"] >= best["ts"]:
            best = pt
    return now, best


def gps_home(dev):
    """用 GPSLogger 最新点判断。返回 (状态, 说明)：yes＝新鲜点在家的半径内；no＝新鲜点在半径外；
    unknown＝拿不到、太旧、精度比半径还差，或家的位置读不到。"""
    place = home_place()
    if not place:
        return "unknown", "家的位置读不到（profile.json 和缓存都没有）"
    try:
        now, pt = last_gps_point(dev)
    except Exception as e:
        return "unknown", f"读定位出错（{type(e).__name__}）"
    if pt is None:
        return "unknown", "手机上没有定位记录"
    age = now - pt["ts"]
    if age > HOME_MAX_AGE or age < -120:
        return "unknown", f"最新定位点是 {age / 60:.0f} 分钟前的，太旧"
    dist = distance_m(place["lat"], place["lon"], pt["lat"], pt["lon"])
    desc = f"最新定位点 {age / 60:.0f} 分钟前，离{place['name']} {dist:.0f} 米（半径 {place['radius']:.0f}）"
    if pt["acc"] is not None and pt["acc"] > place["radius"]:
        return "unknown", desc + f"，定位精度 {pt['acc']:.0f} 米比半径还差，不算数"
    return ("yes" if dist <= place["radius"] else "no"), desc


def wifi_ssid(dev):
    """手机当前连着的 Wi-Fi 名称；没连（或读不出）返回 None。"""
    m = re.search(r'connected to "(.*)"', sh(dev, "cmd wifi status 2>/dev/null | grep -m1 'Wifi is connected to'", timeout=15))
    return m.group(1) if m else None


def at_home(dev):
    """返回 (状态, 说明)。四档，前一档给得出结论（yes/no）就不看后一档（2026-10-15 App 成为主定位来源）：
    ① App 的最新定位点（20 分钟内、精度不超过家的半径）；② App 自己判的 status.home（依据是新鲜定位）；
    ③ GPSLogger 最新点（同样 20 分钟、精度规则；GPSLogger 停了就自然落空）；④ Wi-Fi：连着家里的算 yes，否则 unknown。
    只有 yes 算在家，no 和 unknown 都按不在家处理（宁可多录，不能漏录）。"""
    tried = []
    a, adesc = app_point_home(dev)
    if a in ("yes", "no"):
        return a, f"定位优先：{adesc}"
    tried.append(adesc)
    a2, a2desc = app_status_home(dev)
    if a2 in ("yes", "no"):
        return a2, f"定位优先：{a2desc}（{'；'.join(tried)}）"
    tried.append(a2desc)
    g, gdesc = gps_home(dev)
    if g in ("yes", "no"):
        return g, f"定位优先：GPSLogger {gdesc}（{'；'.join(tried)}）"
    tried.append("GPSLogger：" + gdesc)
    try:
        ssid, wnote = wifi_ssid(dev), ""
    except Exception as e:
        ssid, wnote = None, f"（读 Wi-Fi 出错 {type(e).__name__}）"
    mine = sorted(set(HOME_WIFI) | set((home_place() or {}).get("wifi", [])))
    nofresh = "没有新鲜定位（" + "；".join(tried) + "）"
    if ssid and ssid in mine:
        return "yes", f"{nofresh}，连着家里 Wi-Fi「{ssid}」"
    return "unknown", f"{nofresh}；Wi-Fi：{'连着「' + ssid + '」，不在家里名单' if ssid else '没连'}{wnote}"


def load_quiet():
    return _read_json(QUIET_STATE)


def save_quiet(q):
    os.makedirs(os.path.dirname(QUIET_STATE), exist_ok=True)
    json.dump(q, open(QUIET_STATE + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(QUIET_STATE + ".tmp", QUIET_STATE)


def mark_recording():
    """录音已经开回来了：清掉「夜间停着」的标记。"""
    q = load_quiet()
    if q.get("stopped") or q.get("hold_until"):
        q.update(stopped=False, hold_until=0, tries=0, last_try=0)
        save_quiet(q)


def quiet_parked():
    """现在是安静时段、这一夜我们按规矩把录音停着、也没有失败待处理 → 体检不把「没在录」当问题。"""
    q = load_quiet()
    sess = quiet_session(dt.datetime.now())
    return bool(sess and q.get("stopped") and q.get("session") == sess and not q.get("tries"))


def recorder_on(dev):
    return "isForeground=true" in sh(dev, "dumpsys activity services com.android.soundrecorder")


def in_call_now(dev):
    """有明确迹象在通话（含微信语音）才算：电话响铃或接通，或音频模式不是普通模式。读不出来不算在通话（不能因此一直不开录音）。"""
    c = sh(dev, "dumpsys telephony.registry | grep -m1 mCallState=").replace(" ", "")
    a = sh(dev, "dumpsys audio 2>/dev/null | grep -m1 'Actual mode'")
    return "mCallState=1" in c or "mCallState=2" in c or bool(a.strip() and "MODE_NORMAL" not in a)


def stop_recording(dev):
    """停掉全天录音并保存。先发录音机自己的停止广播（正常收尾），3 秒后前台服务还在就强停（MP3 被强停也完好）；
    再确认前台服务没了、文件不再变大。返回 (成功, 说明)。"""
    name = sh(dev, NEWEST_MP3).strip()
    size = lambda: sh(dev, f"stat -c %s '{REC_DIR}/{name}' 2>/dev/null").strip() if name else ""
    sh(dev, "am broadcast -a com.android.soundrecorder.RECORDING_STOP -n com.android.soundrecorder/.receiver.RecordingRequestReceiver")
    time.sleep(3)
    how = "停止广播"
    if recorder_on(dev):
        sh(dev, "am force-stop com.android.soundrecorder")
        time.sleep(2)
        how = "停止广播没停住，强停"
    a = size()
    time.sleep(2)
    b = size()
    still = recorder_on(dev)
    ok = not still and (not name or (a.isdigit() and a == b))
    mb = f"{int(b) / 1e6:.0f}MB" if b.isdigit() else "?"
    return ok, (f"已停 {name or '(无文件)'}（{mb}，{how}）" if ok else
                f"停不住：{name or '(无文件)'}，录音机" + ("还在前台" if still else "已退出") + f"，文件大小 {a}→{b}")


def open_recording(dev):
    """把录音开回来（新文件），复用 rotate 的开录逻辑。返回 (成功, 说明)。"""
    before = sh(dev, NEWEST_MP3).strip()
    was_awake = "mWakefulness=Awake" in sh(dev, "dumpsys power | grep mWakefulness=")
    new = open_new_file(dev, before, was_awake)
    return bool(new) and new != before, f"上一个文件 {before or '无'} → 新文件 {new or '没开起来'}"


ACTION_TEXT = {
    "stop": "停掉并保存录音（只停这一次）",
    "mark_stopped": "不动（录音机本来就没在录），记为已停，不重开",
    "hold": "不动（已经停过，保持停着，不重开）",
    "clear": "不动（录音机已经在录），清掉「停着」的标记",
    "reopen": "把录音开回来（开新文件）",
    "normal": "照常（原来的逻辑：录音机被通话打断卡住了才重开）",
    "skip": "跳过，不开录音",
    "rotate": "照常轮换（强停旧文件、开新文件）",
    "open": "开新录音文件（先强停旧的，再开新的）",
}


def decide(mode, quiet, home, rec, stopped, stops=0):
    """夜间规则的全部判断，纯函数，真跑和 --dry-run 用同一份。返回 (动作, 原因)。
    mode：resume（每分钟）/ rotate（凌晨轮换）/ morning（早上开新文件）。quiet：是否在安静时段（quiet.phone_rec）。
    home：yes / no / unknown（只在安静时段用）。rec：录音机前台服务是否在。stopped：这一夜是否已按规矩停着。stops：这一夜已停几次。"""
    if mode == "morning":
        return "open", "07:00 开新文件，不管在不在家（本来就该录）"
    if mode == "rotate":
        if quiet and home == "yes":
            return "skip", "安静时段且在家，04:03 不轮换，不把录音开起来"
        return "rotate", "不在安静时段" if not quiet else "安静时段但不在家（或定位拿不到），照常轮换"
    # resume
    if quiet and home == "yes":
        if stopped:
            return "hold", "夜间在家，已停过，保持停着"
        if stops >= QUIET_MAX_STOPS:
            return "normal", f"今晚已停 {stops} 次又被开回来，不再停，照常录"
        if rec:
            return "stop", "夜间在家，录音机在录"
        return "mark_stopped", "夜间在家，录音机本来没在录"
    why = ("不在家" if home == "no" else "定位和 Wi-Fi 都证明不了在家，按不在家算") if quiet else (f"不在安静时段（{PC.window_text(QUIET)} 之外）" if QUIET else "没配安静时段 quiet.phone_rec，夜间不停录音")
    if stopped:
        if rec:
            return "clear", f"{why}，录音机已经在录"
        return "reopen", f"{why}，把停着的录音开回来"
    return "normal", "不在安静时段" if not quiet else f"安静时段但{why}，照常录"


def _lock():
    return PC.try_lock(STATE + ".lock")


def _notify_once(q, kind, text):
    """同一种失败一夜（或一天）只提醒一次；成功后清掉记录。"""
    done = q.setdefault("notified", [])
    if kind not in done:
        done.append(kind)
        notify(text, f"phone-quiet-{kind}-" + time.strftime("%Y%m%d%H%M"))


def _load_for(sess):
    q = load_quiet()
    if sess and q.get("session") != sess:  # 新的一夜：计数清零；停着的标记留着（天亮前不在家的话照样会开回来）
        q.update(session=sess, stops=0, tries=0, last_try=0, notified=[])
    return q


def quiet_step(dev, now=None, force=None):
    """夜间规则的每分钟一步（--resume 和看门狗都先走这里）。返回 True＝这一轮归夜间规则管，调用方别再走原来的恢复逻辑；False＝照常。
    force 只供测试：{"home": "yes"/"no"}，假装现在是夜里、人在家/不在家。"""
    now = now or dt.datetime.now()
    sess = "force-test" if force else quiet_session(now)
    q = _load_for(sess)
    if sess is None and not q.get("stopped"):
        return False  # 白天又没停过：什么都不做，一次 adb 都不花
    if not force and time.time() < q.get("hold_until", 0):
        return True   # 测试刚停过，120 秒内别的任务让手
    lk = _lock()
    if lk is None:
        return True   # 别的任务正在动录音机，这一轮让它做完
    try:
        return _quiet_locked(dev, sess, force)
    finally:
        lk.close()


def _quiet_locked(dev, sess, force):
    q = _load_for(sess)
    quiet, stopped = sess is not None, bool(q.get("stopped"))
    detail = ""
    if force:
        home, detail = force["home"], "测试强制"
    elif quiet:
        home, detail = at_home(dev)
    else:
        home = None
    rec = recorder_on(dev) if (stopped or (quiet and home == "yes")) else None
    act, why = decide("resume", quiet, home, rec, stopped, q.get("stops", 0))
    stamp = time.strftime("%m-%d %H:%M")
    note = f"{why}（{detail}）" if detail else why
    if act in ("normal", "hold"):
        return act == "hold"
    if act == "clear":
        q.update(stopped=False, hold_until=0, tries=0)
        save_quiet(q)
        _log("夜间停录后：", note)
        return False
    if act == "mark_stopped":
        q.update(stopped=True, stopped_at=stamp)
        save_quiet(q)
        _log("夜间在家：", note, "，记为已停")
        return True
    # stop / reopen 要动录音机：失败后放慢重试；通话中（含微信语音）不碰，等挂断
    gap = 120 if q.get("tries", 0) < 5 else 1800
    if time.time() - q.get("last_try", 0) < gap or in_call_now(dev):
        return True
    q["last_try"] = time.time()
    if act == "stop":
        ok, msg = stop_recording(dev)
        if ok:
            q.update(stopped=True, stops=q.get("stops", 0) + 1, stopped_at=stamp, tries=0, last_try=0,
                     notified=[k for k in q.get("notified", []) if k != "stop"])
            if force:
                q["hold_until"] = time.time() + FORCE_HOLD
        else:
            q["tries"] = q.get("tries", 0) + 1
            _notify_once(q, "stop", "【手机记录体检】夜间在家要停录音，没停成功，录音在继续录（不影响数据，只是费电）。" + msg)
        save_quiet(q)
        _log("夜间在家停录音" + ("：" if ok else "没成功："), msg, f"（{note}）")
        return True
    ok, msg = open_recording(dev)  # reopen
    if ok:
        q.update(stopped=False, hold_until=0, tries=0, last_try=0, notified=[k for k in q.get("notified", []) if k != "reopen"])
    else:
        q["tries"] = q.get("tries", 0) + 1
        _notify_once(q, "reopen", "【手机记录体检】夜间停了录音，人离开家（或天亮）后要把录音开回来，没开成功，要在手机上打开录音机点开始。" + msg)
    save_quiet(q)
    _log("夜间停录后重开录音" + ("：" if ok else "没成功："), msg, f"（{note}）")
    return True


def app_rec_active():
    """手机 App（glasscam）的录音模块开着且在录、暂停或起录中时返回说明，否则 None。
    这时小米录音机让给 App：两个同时开麦，后开的抢到麦，小米会一直暂停；把它当「卡住」去重开只会把它杀掉（10-15 18:27 出过）。
    查不到（App 没装、命令出错）返回 None，照旧管小米。"""
    try:
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), "rec", "status"], capture_output=True, text=True, timeout=25,
                           env=dict(os.environ, PHONE_ID=os.environ.get("PHONE_ID", "main")))
        st = json.loads(r.stdout)
    except Exception:
        return None
    if st.get("enabled") and st.get("state") in ("recording", "paused", "starting"):
        return f"App 录音{st.get('state_reason') or st.get('state')}（{st.get('file') or '—'}）"
    return None


def resume_guarded(dev, state, force=None):
    """--resume 和看门狗的入口：先过夜间规则，归它管就不走原来的恢复逻辑。夜间规则出错不能耽误原来的恢复。
    App 主录（APP_PRIMARY 在）时什么都不做：夜间停开、通话后重开都归 App，App 掉了由 app_watch.py 拉起小米兜底（只留一处，免得两边都拉）；
    没切但 App 录音在跑时也不碰小米（见 app_rec_active）。"""
    if not PC.xiaomi_recorder():     # 没开小米录音机兜底：录音归 App，这里不管
        return None
    if os.path.exists(APP_PRIMARY):
        return None
    if app_rec_active():
        return None
    try:
        if quiet_step(dev, force=force):
            return None
    except Exception as e:
        _log("夜间规则出错，按原逻辑恢复：", type(e).__name__, str(e)[:150])
    return resume_if_stalled(dev, state)


def quiet_skip_reason(dev, mode):
    """--rotate 用：安静时段且在家返回跳过的说明，否则 None（读定位出错也照常轮换）。"""
    now = dt.datetime.now()
    if not in_quiet(now.hour * 60 + now.minute):
        return None
    home, detail = at_home(dev)
    act, why = decide(mode, True, home, None, False)
    return f"{why}（{detail}）" if act == "skip" else None


def morning(dev):
    """--morning：开一个新录音文件。拿同一把锁，免得和每分钟的 --resume、看门狗撞车；通话中不动，由每分钟的检查在挂断后补开。"""
    lk = None
    for _ in range(30):
        lk = _lock()
        if lk:
            break
        time.sleep(3)
    try:
        busy = "App 主录" if os.path.exists(APP_PRIMARY) else app_rec_active()
        if busy:
            _log("早上开新录音：", busy, "，小米录音机不开")
            return
        if in_call_now(dev):
            _log("早上开新录音：通话中，不碰录音机，挂断后由每分钟的检查接上")
            return
        try:
            ok, msg = rotate(dev)
        except Exception as e:  # 手机不回应时也要提醒，不能悄悄没了
            ok, msg = False, f"出错 {type(e).__name__}: {str(e)[:150]}"
    finally:
        if lk:
            lk.close()
    _log("早上开新录音" + ("成功：" if ok else "失败：") + msg)
    if ok:
        mark_recording()
    else:
        q = load_quiet()
        q["stopped"] = True  # 录音机多半已被强停：记成停着，让每分钟的检查接着试着开回来（挂断/没开成会放慢重试）
        _notify_once(q, "reopen", "【手机记录体检】早上 7 点开新录音文件没成功，录音机可能停着，要在手机上打开录音机点开始。" + msg)
        save_quiet(q)


# ---- dry-run：只打印，不动手机 ----

def _opt(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        return sys.argv[i + 1] if i + 1 < len(sys.argv) else default
    return default


def _yn(v):
    return None if v is None else v.lower() in ("yes", "y", "1", "true", "是")


def dry_run():
    if "--matrix" in sys.argv:
        return dry_matrix()
    now = dt.datetime.now()
    at = _opt("--at")
    minute = int(at.split(":")[0]) * 60 + int(at.split(":")[1]) if at else now.hour * 60 + now.minute
    quiet = in_quiet(minute) or (QUIET is None and PC.in_window(DEMO_WINDOW, minute))
    if QUIET is None:
        print(f"（quiet.phone_rec 没配，夜间不停录音；下面按 {PC.window_text(DEMO_WINDOW)} 演示规则会怎么判）")
    src = {}
    dev = None

    def real_dev():
        nonlocal dev
        if dev is None:
            PC.need_phone("phone_health --dry-run（要读手机的条件没给；给全 --home/--rec/--stopped 就不用连手机）")
            from phonelab import DEV
            dev = DEV
        return dev

    home = _opt("--home")
    if quiet and home is None:
        home, detail = at_home(real_dev())
        src["home"] = f"读手机：{detail}"
    elif home:
        src["home"] = "模拟"
    rec = _yn(_opt("--rec"))
    if rec is None:
        rec = recorder_on(real_dev())
        src["rec"] = "读手机"
    else:
        src["rec"] = "模拟"
    q = load_quiet()
    stopped = _yn(_opt("--stopped"))
    if stopped is None:
        stopped = bool(q.get("stopped"))
        src["stopped"] = "读状态文件"
    else:
        src["stopped"] = "模拟"
    stops = int(_opt("--stops", 0))  # 一晚已停几次；默认当第一次
    print(f"[{_D['name']}] 时刻 {minute // 60:02d}:{minute % 60:02d}（{'安静时段 ' + PC.window_text(QUIET or DEMO_WINDOW) if quiet else '非安静时段'}）｜"
          f"在家 {home if quiet else '不用看'}（{src.get('home', '不用看')}）｜录音机在录 {'是' if rec else '否'}（{src['rec']}）｜"
          f"夜里已停着 {'是' if stopped else '否'}（{src['stopped']}）｜已停 {stops} 次")
    for mode, flag in (("resume", "--resume "), ("rotate", "--rotate "), ("morning", "--morning")):
        if _opt("--mode", mode) not in (mode, "all"):
            continue
        act, why = decide(mode, quiet, home if quiet else None, rec, stopped, stops)
        print(f"  {flag}: [{act}] {ACTION_TEXT[act]} —— {why}")


def dry_matrix():
    print(f"[{_D['name']}] 判断表（decide() 的全部输出；录音机在录=rec，夜里已停着=parked）\n")
    homes = [("yes", "在家"), ("no", "不在家(新鲜定位点在半径外)"), ("unknown", "无新鲜定位且没连家里Wi-Fi")]
    print("--resume（launchd 每分钟）\n\n| 时刻 | 在家 | rec | parked | 动作 | 原因 |\n|---|---|---|---|---|---|")
    for t in ("22:59", "23:00", "02:00", "06:59", "07:00", "12:00"):
        minute = int(t[:2]) * 60 + int(t[3:])
        quiet = PC.in_window(QUIET or DEMO_WINDOW, minute)
        for h, hn in (homes if quiet else [(None, "—")]):
            for parked in (False, True):
                for rec in (True, False):
                    act, why = decide("resume", quiet, h, rec, parked)
                    print(f"| {t}{'（安静）' if quiet else ''} | {hn} | {'是' if rec else '否'} | {'是' if parked else '否'} | {act}：{ACTION_TEXT[act]} | {why} |")
    print("\n--rotate（04:03）和 --morning（07:00）\n\n| 任务 | 时刻 | 在家 | 动作 | 原因 |\n|---|---|---|---|---|")
    for h, hn in homes:
        act, why = decide("rotate", True, h, None, False)
        print(f"| --rotate | 04:03（安静） | {hn} | {act}：{ACTION_TEXT[act]} | {why} |")
    for h, hn in homes:
        act, why = decide("morning", False, h, None, False)
        print(f"| --morning | 07:00 | {hn} | {act}：{ACTION_TEXT[act]} | {why} |")
    print("\n--resume 一夜多次停（stops 已达 3）：", decide("resume", True, "yes", True, False, QUIET_MAX_STOPS))


def report_missing(state):
    """06:00 以后前一天的整理还没发布就提醒一次。2026-10-15 起整理是 02:07 的 run_understand.py --mode night（理解骨架），
    发布成功会写 理解/<前一天>/07_published_night.json；04:30 的旧日报任务已卸载，不再看 reports/日期.md。
    10-11 外壳被系统拦住没跑起来、自己的失败提醒也就没发，一晚上悄无声息，所以这里从外面兜一下。
    还在跑（run_understand.py 进程在）不提醒；run_understand.py 已经发过失败提醒（日志里有「飞书提醒已发」）的不重复发。"""
    if time.localtime().tm_hour < 6:
        return
    day = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    try:
        ur = prconfig.path("paths.understand_root")
    except Exception:
        return
    if not ur:
        return
    published = os.path.join(ur, day, "07_published_night.json")
    if state.get("report_alerted") == day or os.path.exists(published):
        return
    if PC.process_running(r"run_understand\.py|retry_unpublished\.py"):      # 重跑进程（--persist）在等后面的窗口也算在跑：窗口到 06:37，不能 06:00 就当没人管
        return
    state["report_alerted"] = day
    log = os.path.join(PC.state_dir(), "understand_night.log")
    try:
        tail = open(log, encoding="utf-8", errors="ignore").read()[-3000:]
        if dt.date.fromtimestamp(os.path.getmtime(log)) == dt.date.today() and "飞书提醒已发" in tail:
            return
    except OSError:
        pass
    root = prconfig.path("paths.data_root")
    disk = "" if os.path.isdir(root) else f"数据盘 {root} 没挂上，"
    night = prconfig.get("schedule.night.run_at", "凌晨")
    notify(f"【个人记录整理】{day} 的凌晨整理到现在还没发布，{disk}{night} 那次可能没跑起来，日志在 {log}",
           "daily-report-missing-" + day)


def norm_problem(p):
    """提醒去重用的键：问题文字里的数字换成 N（「最新点 4 分钟前」→「5 分钟前」还是同一个问题，不能算成新问题）。"""
    return re.sub(r"\d+(?:\.\d+)?", "N", p)


def alerts_quiet_now():
    """现在是不是 quiet.alerts 配的免打扰时段（缺省没配 = 否）。时段里不发体检提醒，过了时段问题还在的照发。"""
    try:
        return PC.in_window(PC.quiet_window("alerts"), PC.now_minute())
    except Exception:
        return False


def step_alerts(state, problems, quiet=False):
    """体检提醒的状态机（纯函数，改 state，返回 (要提醒的问题原文列表, 要报恢复的问题原文列表)）。
    - 键是去掉数字的问题文字；连续两次都在才提醒（换网抖一下不吵人）；
    - 已提醒的问题要连续 ALERT_CLEAR_N 次都没了才算恢复（一次漏看不报「恢复正常」，免得马上又来一条「又没在录」）；
    - quiet=True（免打扰时段）：什么都不发、已提醒/待恢复的状态原样留着，过了时段再发。"""
    cur = {norm_problem(p): p for p in problems}
    prev_seen = set(state.get("seen", []))
    alerted = set(state.get("alerted", []))
    texts = dict(state.get("texts", {}))
    clear = dict(state.get("clear", {}))
    for k in alerted:
        clear[k] = 0 if k in cur else clear.get(k, 0) + 1
    new_keys = sorted((set(cur) & prev_seen) - alerted)
    recovered_keys = sorted(k for k in alerted if clear.get(k, 0) >= ALERT_CLEAR_N)
    if quiet:
        new_keys, recovered_keys = [], []
    for k in new_keys:
        clear[k] = 0
    texts.update({k: cur[k] for k in cur})
    new_alerted = (alerted | set(new_keys)) - set(recovered_keys)
    state.update(seen=sorted(cur), alerted=sorted(new_alerted), clear={k: v for k, v in clear.items() if k in new_alerted},
                 texts={k: v for k, v in texts.items() if k in new_alerted or k in cur})
    return [cur[k] for k in new_keys], [texts.get(k, k) for k in recovered_keys]


def watch(dev):
    state = load_state()
    try:
        resumed = resume_guarded(dev, state)
    except Exception as e:
        resumed = None
        print("通话后重开出错：", type(e).__name__, e)
    if resumed:
        save_state(state)
    if time.time() - state.get("last", 0) < INTERVAL:
        return
    try:
        report_missing(state)
    except Exception as e:
        print("查日报出错：", type(e).__name__, e)
    problems, info, fixes = check(dev)
    if UNREADABLE in info:      # 这一轮没读成手机（链路差、手机在外面）：不是故障也不是恢复，提醒状态原样保留，15 分钟后再看
        state.update(last=time.time(), unreadable=info[UNREADABLE], unreadable_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                     checked=time.strftime("%Y-%m-%d %H:%M:%S") + "（读不到）")
        save_state(state)
        print(time.strftime("%m-%d %H:%M:%S"), "体检读不到手机：", info[UNREADABLE], "（不提醒，状态不动）", flush=True)
        return
    state.pop("unreadable", None)
    new_alerts, recovered = step_alerts(state, problems, quiet=alerts_quiet_now())
    stamp = time.strftime("%Y%m%d%H%M")
    if new_alerts:
        notify("【手机记录体检】" + "；".join(new_alerts) + "\n\n" + "；".join(f"{k}：{v}" for k, v in info.items()) +
               ("\n\n已自动：" + "、".join(fixes) if fixes else ""), f"phone-health-{stamp}")
    if recovered:
        notify("【手机记录体检】恢复正常：" + "；".join(recovered), f"phone-health-ok-{stamp}")
    state.update(last=time.time(), info=info, fixes=fixes, checked=time.strftime("%Y-%m-%d %H:%M:%S"))
    save_state(state)


def main():
    if "--dry-run" in sys.argv:  # 只打印，不动手机（没给的条件才去读手机）
        dry_run()
        return
    _D2 = PC.need_phone("phone_health")      # 没配手机：打印「[跳过] …没配手机」退出码 0
    if any(a in sys.argv for a in ("--resume", "--rotate", "--morning")) and not PC.xiaomi_recorder():
        print("[跳过] phone_health：phone.xiaomi_recorder=false，小米录音机不归这里管（录音归 App，看护是 app_watch.py）。", flush=True)
        return
    from phonelab import DEV
    force = {"home": "yes"} if "--force-quiet-home" in sys.argv else {"home": "no"} if "--force-quiet-away" in sys.argv else None  # 只供测试
    if "--resume" in sys.argv:  # 每分钟跑：先过夜间在家规则，再查录音机是不是被通话打断后停着
        state = load_state()
        msg = resume_guarded(DEV, state, force)
        if msg:
            save_state(state)
            print(time.strftime("%m-%d %H:%M:%S"), "通话后自动重开录音：", msg)
        return
    if "--rotate" in sys.argv:
        try:
            skip = quiet_skip_reason(DEV, "rotate")
        except Exception:
            skip = None
        skip = skip or ("App 主录，小米录音机不轮换" if os.path.exists(APP_PRIMARY) else app_rec_active())
        if skip:
            _log("轮换跳过：", skip)
            return
        try:
            ok, msg = rotate(DEV)
        except Exception as e:  # 手机不回应时也要提醒，不能悄悄没了
            ok, msg = False, f"出错 {type(e).__name__}: {str(e)[:150]}"
        print(time.strftime("%m-%d %H:%M:%S"), ("轮换成功：" if ok else "轮换失败：") + msg)
        if ok:
            mark_recording()
        else:
            notify("【手机记录体检】凌晨轮换录音没成功，录音机可能停了，要在手机上打开录音机点开始。" + msg,
                   "phone-rotate-" + time.strftime("%Y%m%d%H%M"))
        return
    if "--morning" in sys.argv:
        morning(DEV)
        return
    if "--watch" in sys.argv:
        watch(DEV)
        return
    problems, info, fixes = check(DEV)
    for k, v in info.items():
        print(f"{k}：{v}")
    print("问题：" + ("；".join(problems) if problems else ("无" if UNREADABLE not in info else "这一轮没读成手机，不算问题也不算没问题")))
    if fixes:
        print("已自动：" + "、".join(fixes))


if __name__ == "__main__":
    main()
