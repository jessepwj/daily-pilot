#!/usr/bin/env python3
"""phone_conf：手机端脚本（拉取、转写、看门狗、手机控制）共用的配置读取和跨平台小工具（Daily Pilot 通用化加的，只用标准库）。

这些脚本原来各自写死包名、数据盘、飞书 ID、作息时刻、锁和进程命令。现在都从这里取，缺省值是给新用户的（prconfig.DEFAULTS["phone"] 和 quiet.*）；
作者自用版的值写在他本机的配置里，不在代码里。import 本身不读配置、不碰手机。

  App 约定        app_package() app_authority() app_files_dir() app_action(名) app_log_name() app_source_dir()
  手机            device(required=True) 当前这台；NoPhone 没配手机；need_phone() 命令行入口用：没配就打印「没配手机」并退出码 0
                  adb_targets(d) 按 phone.connect.order 排出的 adb 目标；adb_target(d) 选一个在线的（USB 优先，其次局域网、私网）
  数据盘          data_root() phones_root() tl_root() need_disk() phone_base(d)
  通知            notify(文字, key)：按 notify.kind 发飞书 / 写 <state_dir>/outbox 文件 / 只打印
  作息            quiet_window("phone_rec"|"phone_away"|"alerts") 解析 quiet.* 的 HH:MM；in_window(窗口, 分钟数)
  开关            allow_send() mobilecli() jev_enabled() xiaomi_recorder() gpslogger()
  跨平台          try_lock(路径) process_running(正则) tmp_dir()
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import prconfig  # noqa: E402

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
SEND_DISABLED_EXIT = 7          # 替主人给真人发消息的能力没打开时的退出码（phone_send / phone_task / wx / ph 共用）
NO_PHONE_EXIT = 0               # 没配手机：这条线没开，不算故障，退出码 0（体检里画黄）


# ============================================================================ App 约定（电脑端依赖的 App 侧约定都从这里出）
def app_package():
    """Daily Pilot 安卓 App 的包名。"""
    return prconfig.get("phone.app_package")


def app_authority():
    """App 命令接口（ContentProvider）的 authority：content call --uri content://<authority> --method <名> [--arg …]。"""
    return prconfig.get("phone.app_authority") or app_package() + ".ctl"


def app_files_dir():
    """App 在手机上的文件目录（timeline/notif/events/shots/power/rec/raw/confirmed 都在里面，状态文件 status.json、health.json 也在）。"""
    return (prconfig.get("phone.app_files_dir") or "").rstrip("/") or f"/sdcard/Android/data/{app_package()}/files"


def app_action(name):
    """App 自定义广播的 action：<包名>.<名>，如 RELAUNCH。"""
    return f"{app_package()}.{name}"


def app_log_name():
    """App 在 files/ 下写的运行日志文件名。"""
    return prconfig.get("phone.app_log_name")


def app_source_dir():
    """仓库里 App 源码目录（绝对路径）。"""
    p = os.path.expanduser(prconfig.get("phone.app_source_dir"))
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


# ============================================================================ 手机
class NoPhone(Exception):
    """没配手机（设备清单没写、读不出来，或还是 REPLACE_ME 占位）。"""


NO_PHONE_MSG = ("没配手机：还没有手机清单。照 config/devices.example.json 写一份，在配置里用 devices.file 指过去（见 docs/安装.md），"
                "再跑 daily-pilot full doctor 看。手机线先当没开，不报错。")


def _placeholder(v):
    return isinstance(v, str) and prconfig.PLACEHOLDER in v


def _stub():
    return {"key": "none", "name": "（没配手机）", "label": "none", "usb": "", "ts_ip": "", "lan": None, "size": [1080, 2400],
            "suffix": "_none", "remote": "", "configured": False}


def _raw_device():
    import devices
    try:
        return dict(devices.cur())
    except KeyError:      # 没写 ts_ip 的（只插线、只走局域网）：devices.cur() 要拼 remote 会 KeyError，这里自己取
        k = devices.key()
        d = dict(devices.all_devices()[k])
        d["key"] = k
        return d


def device(required=True):
    """当前这台手机（devices.cur()，补齐缺的字段）。没配手机：required=True 抛 NoPhone；False 返回占位字典（configured=False）。"""
    try:
        c = _raw_device()
    except (Exception, SystemExit) as e:
        if required:
            raise NoPhone(f"{NO_PHONE_MSG}（{type(e).__name__}: {str(e)[:120]}）") from None
        return _stub()
    key = str(c.get("key", "main"))
    for k, v in (("name", key), ("label", key), ("usb", ""), ("ts_ip", ""), ("size", [1080, 2400]), ("suffix", "_" + key)):
        if c.get(k) is None or (c.get(k) == "" and k != "suffix"):      # suffix 写成空串是有意的（状态文件不带后缀），不补
            c[k] = v
    c.setdefault("lan", None)
    for k in ("usb", "ts_ip", "lan"):
        if _placeholder(c.get(k)):
            c[k] = None if k == "lan" else ""
    c.setdefault("remote", with_port(c["ts_ip"]) if c["ts_ip"] else "")
    c["configured"] = bool(c.get("usb") or c.get("ts_ip") or c.get("lan"))
    if not c["configured"]:
        if required:
            raise NoPhone(NO_PHONE_MSG)
    return c


def all_devices():
    """设备清单（key → 字典）。没配或读不出来返回 {}。"""
    try:
        import devices
        return dict(devices.all_devices())
    except (Exception, SystemExit):
        return {}


def need_phone(what=""):
    """命令行入口用：返回当前这台手机；没配手机就打印「没配手机」说明并退出（退出码 0，这条线当没开）。"""
    try:
        return device(required=True)
    except NoPhone as e:
        print(f"[跳过] {what + '：' if what else ''}{e}", flush=True)
        sys.exit(NO_PHONE_EXIT)


def adb_port():
    return int(prconfig.get("phone.connect.adb_port"))


def with_port(host):
    """补端口：已经带冒号（含 host:37123 这种无线调试端口）原样用。"""
    host = (host or "").strip()
    return host if not host or ":" in host else f"{host}:{adb_port()}"


def adb_targets(d=None):
    """按 phone.connect.order 排出的 adb 目标 [(方式, 地址)]；设备清单里没写的方式跳过。方式：usb 序列号、lan 局域网地址、tailscale 私网地址。"""
    d = d or device(required=False)
    out = []
    for kind in prconfig.get("phone.connect.order"):
        if kind == "usb" and d.get("usb"):
            out.append(("usb", d["usb"]))
        elif kind == "lan" and d.get("lan"):
            out.append(("lan", with_port(d["lan"])))
        elif kind in ("tailscale", "ts") and d.get("ts_ip"):
            out.append(("tailscale", with_port(d["ts_ip"])))
    return out


def net_host(d=None):
    """手机的网络地址（不带端口）：优先私网，其次局域网；都没有返回 ""。扫无线调试端口等要用。"""
    d = d or device(required=False)
    return (d.get("ts_ip") or (d.get("lan") or "").split(":")[0] or "")


_NET_ADDR = re.compile(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?$")


def adb_list(adb=None, timeout=12):
    """`adb devices` 的 [(序列号, 状态)]；adb 出错返回 []。"""
    adb = adb or prconfig.tool("adb")
    try:
        out = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return []
    return [tuple(ln.split()[:2]) for ln in out.splitlines()[1:] if len(ln.split()) >= 2]


def safe_connect(adb, target, timeout=12):
    """adb connect，只给 IPv4[:端口]，返回 adb 的输出；别的（USB 序列号、主机名）不连，返回 ""。
    USB 序列号（如 AB12CD34）原样传给 adb connect 时，adb 补上 :5555 当主机名去解析；本机 DNS 把任何名字都解析成假地址（198.18.x.x），
    于是 `adb devices` 里就多出 `AB12CD34:5555 offline` 这样的僵尸条目，没加 -s 的命令会报 more than one device 或误判（2026-11-10 查出）。"""
    if not _NET_ADDR.match(target or ""):
        return ""
    try:
        r = subprocess.run([adb or prconfig.tool("adb"), "connect", target], capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def adb_own_addrs(d=None):
    """这台手机的所有 adb 地址（USB 序列号、局域网、私网，不管 order 里排没排），清僵尸时留着不动。"""
    d = d or device(required=False)
    return [a for a in (d.get("usb"), with_port(d.get("lan") or ""), with_port(d.get("ts_ip") or "")) if a]


def adb_zombies(entries, keep=()):
    """entries 里该清掉的陈旧条目：状态 offline 的网络条目（带冒号），主机不是 IPv4 的（USB 序列号被补了端口）一定清；
    IPv4 的不在 keep 里（别的手机的旧地址）也清；keep 里的是这台手机自己的地址，留给连接逻辑重连，不算僵尸。"""
    keep = set(keep)
    return [s for s, st in entries if st == "offline" and ":" in s and s not in keep]


def adb_target(d=None, adb=None, connect=True, timeout=12):
    """选一个在线的 adb 目标：按 order 依次看，USB 序列号在 adb devices 里就用，网络地址先 adb connect 再看；都不在线返回第一个候选（命令照常失败，由调用方报）。
    一个候选都没有（没配手机）返回 ""。要连不上时的人话原因、自动恢复，用 adb_ensure.ensure()。
    顺手清掉僵尸条目（见 safe_connect），这台手机自己的地址处于 offline 时先 disconnect 再 connect（陈旧条目重连）。"""
    d = d or device(required=False)
    cands = adb_targets(d)
    if not cands:
        return ""
    adb = adb or prconfig.tool("adb")

    def online():
        return {s for s, st in adb_list(adb, timeout) if st == "device"}
    try:
        entries = adb_list(adb, timeout)
        if connect:
            for z in adb_zombies(entries, keep=adb_own_addrs(d)):
                subprocess.run([adb, "disconnect", z], capture_output=True, text=True, timeout=timeout)
        on = {s for s, st in entries if st == "device"}
        stale = {s for s, st in entries if st == "offline"}
        for kind, t in cands:
            if t in on:
                return t
            if kind != "usb" and connect:
                if t in stale:
                    subprocess.run([adb, "disconnect", t], capture_output=True, text=True, timeout=timeout)
                safe_connect(adb, t, timeout)
                if t in online():
                    return t
    except Exception:
        pass
    return cands[0][1]


# ============================================================================ 数据盘
def data_root():
    """数据根目录（paths.data_root，已展开 ~）；没配抛 ConfigMissing。"""
    p = prconfig.path("paths.data_root")
    if not p:
        prconfig.require("paths.data_root")
    return p


def phones_root():
    return prconfig.path("paths.phones_root") or os.path.join(data_root(), prconfig.get("paths.base_dir_name"), "手机")


def tl_root():
    return prconfig.path("paths.tl_root") or os.path.join(data_root(), prconfig.get("paths.base_dir_name"), "时间线")


def phone_base(d=None):
    """某台手机的数据根：<手机根>/<label>。"""
    d = d or device(required=True)
    return os.path.join(phones_root(), d["label"])


def need_disk():
    """数据盘要在：外接硬盘（data_root 在 /Volumes/ 下，或 paths.require_mount=true）没挂上就退出；普通目录不检查挂载。"""
    root = data_root()
    rm = prconfig.get("paths.require_mount", None)
    if rm is None:
        rm = root.startswith("/Volumes/")
    if rm and not os.path.ismount(root):
        sys.exit(f"外接硬盘没插：{root} 不在")
    return root


def state_dir():
    return prconfig.path("paths.state_dir") or os.path.expanduser("~/.local/state/daily-pilot-full")


def tmp_dir():
    return tempfile.gettempdir()


# ============================================================================ 开关
def allow_send():
    """是否允许替主人给真人发消息。缺省 false。"""
    return bool(prconfig.get("phone.control.allow_send", False))


SEND_OFF_MSG = ("替主人给真人发消息的能力没打开（phone.control.allow_send=false，新用户缺省关）。"
                "要用就在 ~/.config/personal-record/config.json 里设 {\"phone\": {\"control\": {\"allow_send\": true}}}；打开后仍然只经 phone_send.py 的闸门发，每条消息要主人确认过的任务文件。")


def require_send(who=""):
    """没打开就打印说明并退出（退出码 7）。"""
    if not allow_send():
        print(f"[拒绝] {who + '：' if who else ''}{SEND_OFF_MSG}", file=sys.stderr, flush=True)
        sys.exit(SEND_DISABLED_EXIT)


def mobilecli():
    """mobilecli（可选依赖，FSL 许可，不随仓库发）的路径；没装返回 ""。"""
    p = os.path.expanduser(prconfig.get("phone.control.mobilecli_path", "") or "")
    if p:
        return p if os.path.exists(p) else ""
    return shutil.which("mobilecli", path=os.pathsep.join([os.environ.get("PATH", ""), prconfig.child_path()])) or ""


MOBILECLI_HINT = "mobilecli 没装（可选依赖，FSL 许可，不随仓库发；装法：npm i -g mobilecli，或在配置 phone.control.mobilecli_path 里指路径）。没有它时读界面树不可用，改用 adb 点按、adb 截图和 OCR。"


def jev_enabled():
    return bool(prconfig.get("phone.control.jev", False))


def wx_user(d=None):
    """微信所在的 Android 用户（微信分身常在别的用户下，如小米的 999）：环境变量 WX_USER → 设备清单里这台手机的 wx_user → 0（原版）。"""
    v = os.environ.get("WX_USER")
    if v not in (None, ""):
        return int(v)
    d = d or device(required=False)
    return int(d.get("wx_user") or 0)


def xiaomi_recorder():
    return bool(prconfig.get("phone.xiaomi_recorder", False))


def gpslogger():
    return bool(prconfig.get("phone.gpslogger", False))


# ============================================================================ 作息（quiet.*）
def parse_hm(text):
    """'HH:MM' → 当天的分钟数；空、占位、写错返回 None。"""
    if not isinstance(text, str):
        return None
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text)
    if not m or prconfig.PLACEHOLDER in text:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return h * 60 + mi if (0 <= h <= 24 and 0 <= mi <= 59) else None


def quiet_window(name):
    """quiet.<name>.start / end → (开始分钟, 结束分钟)；没配（空）返回 None，代表不启用。可以跨零点。"""
    a, b = parse_hm(prconfig.get(f"quiet.{name}.start", "")), parse_hm(prconfig.get(f"quiet.{name}.end", ""))
    return None if a is None or b is None else (a, b)


def in_window(win, minute):
    """minute（0..1439）在不在窗口里；win 为 None（不启用）永远 False；start == end 当作整天。"""
    if not win:
        return False
    a, b = win
    if a == b:
        return True
    return (a <= minute < b) if a < b else (minute >= a or minute < b)


def now_minute(ts=None):
    t = time.localtime(time.time() if ts is None else ts)
    return t.tm_hour * 60 + t.tm_min


def window_text(win):
    return "" if not win else f"{win[0] // 60:02d}:{win[0] % 60:02d}–{win[1] // 60:02d}:{win[1] % 60:02d}"


# ============================================================================ 通知（统一出口）
def _outbox_dir():
    return os.path.join(state_dir(), "outbox")


def _safe(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", s or "msg").strip("-")[:60] or "msg"


def notify(text, key=None, *, dry_run=False):
    """发一条提醒。按 notify.kind：lark = 经 lark-cli 发飞书（要 notify.lark.chat_id 或 owner_open_id，缺了退成写文件）；
    file = 写 <state_dir>/outbox/<时间>-<key>.md；none = 只打印。返回是否送出（none 恒为 False）。不抛异常。
    notify.prefix 不在这里加，调用方的文字自己带。"""
    key = key or "phone-" + time.strftime("%Y%m%d%H%M%S")
    stamp = time.strftime("%m-%d %H:%M:%S")
    try:
        kind = prconfig.get("notify.kind", "file")
    except Exception:
        kind = "file"
    if kind == "none":
        print(stamp, "[通知·none]", text[:300], flush=True)
        return False
    if kind == "lark":
        ok, why = _lark_send(text, key, dry_run)
        if ok:
            return True
        print(stamp, f"飞书提醒没发出去（{why}），改写到文件", flush=True)
    if dry_run:
        print(stamp, "[dry-run] 不写通知文件：", text[:200], flush=True)
        return False
    try:
        os.makedirs(_outbox_dir(), exist_ok=True)
        path = os.path.join(_outbox_dir(), f"{time.strftime('%Y%m%d-%H%M%S')}-{_safe(key)}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n")
        print(stamp, "[通知·文件]", path, flush=True)
        return True
    except OSError as e:
        print(stamp, "通知文件也没写成：", e, flush=True)
        return False


def _lark_send(text, key, dry_run=False):
    lark = prconfig.tool("lark_cli")
    chat = (prconfig.get("notify.lark.chat_id", "") or "").strip()
    user = (prconfig.get("notify.lark.owner_open_id", "") or "").strip()
    chat = "" if _placeholder(chat) else chat
    user = "" if _placeholder(user) else user
    if not (chat or user):
        return False, "notify.lark.chat_id / owner_open_id 没配"
    if not (lark and os.path.exists(lark)):
        return False, "找不到 lark-cli"
    cmd = [lark]
    profile = (prconfig.get("notify.lark.profile", "") or "").strip()
    if profile:
        cmd += ["--profile", profile]
    cmd += ["im", "+messages-send", "--as", prconfig.get("notify.lark.as", "bot") or "bot"]
    cmd += ["--chat-id", chat] if chat else ["--user-id", user]
    cmd += ["--markdown", text, "--idempotency-key", key]
    if dry_run:
        print("[dry-run] 不发飞书。会执行：" + " ".join(repr(c) if " " in c or "\n" in c else c for c in cmd), flush=True)
        return True, ""
    try:
        r = subprocess.run(cmd, cwd=tmp_dir(), capture_output=True, text=True, timeout=60)
        return (r.returncode == 0), (r.stdout + r.stderr)[:200]
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


# ============================================================================ 跨平台小工具
def try_lock(path):
    """非阻塞独占锁：拿到返回打开的文件对象（关掉文件就释放），别人持有返回 None。macOS/Linux 用 flock，Windows 用 msvcrt。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    f = open(path, "a+", encoding="utf-8")
    try:
        if IS_WIN:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def process_running(regex):
    """有没有命令行匹配 regex 的进程（不含自己）。macOS/Linux 用 pgrep -f，Windows 用 PowerShell 的 Win32_Process。查不出来按没有算。"""
    try:
        if IS_WIN:
            ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '%s' -and $_.ProcessId -ne %d -and $_.ProcessId -ne $PID } | "
                  "Select-Object -ExpandProperty ProcessId" % (regex.replace("'", "''"), os.getpid()))      # $PID = 这个 powershell 自己（它的命令行里就带着 regex，不排除会自己匹配上自己）
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20).stdout
        else:
            out = subprocess.run(["pgrep", "-f", regex], capture_output=True, text=True, timeout=10).stdout
        return [p for p in out.split() if p.isdigit() and int(p) != os.getpid()]
    except Exception:
        return []


def python_for(name):
    """跑某个需要重依赖的脚本用的 Python：tools.asr_python（venv）在就用它，否则当前解释器。"""
    p = prconfig.path("tools.asr_python") if name == "asr" else ""
    return p if p and os.path.exists(p) else sys.executable


def today():
    return dt.date.today().isoformat()
