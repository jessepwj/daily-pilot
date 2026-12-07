#!/usr/bin/env python3
"""app：从 Mac 经 adb 管手机上的 GlassCam 底座（Ctl 接口，不开端口）。设备由 PHONE_ID 选（不设就是 main 主力机，见 devices.py）。

  PHONE_ID=main python3 scripts/app.py status                 总状态：status.json、summary、模块健康、待传张数、配置摘要、眼镜和手机电量
  PHONE_ID=main python3 scripts/app.py health                 各模块健康、服务上次/下次醒来、闹钟迟到次数、磁盘剩余、JobScheduler 兜底
  PHONE_ID=main python3 scripts/app.py get [键]               看 config.json（带键只看这一项的值）
  PHONE_ID=main python3 scripts/app.py set 键 值 [键 值…]     改配置（也可写 键=值）。值按 JSON 解析，解析不了就当字符串；值写 null 表示删掉这个键
  PHONE_ID=main python3 scripts/app.py module [名 [on|off]]   模块开关：glasses care events calllog loc cleanup notif alerts rec；不带参数列出现状
  PHONE_ID=main python3 scripts/app.py shoot                  立即拍一张（写 shoot_now 并叫醒服务）
  PHONE_ID=main python3 scripts/app.py sync                   立即传一次（写 transfer_now 并叫醒服务）
  PHONE_ID=main python3 scripts/app.py glass video_start|video_stop|audio_start|audio_stop   眼镜录像/录音（默认全关：先 set glass_video true / glass_audio true，用完关回去；录制期间不拍照，结束后下一次传输取回 mp4/wav）
  PHONE_ID=main python3 scripts/app.py log [N] [--json]       手机上 App 运行日志（files/ 下，文件名见 phone.app_log_name）最后 N 行（默认 200，去掉 <- 73 噪声）
  PHONE_ID=main python3 scripts/app.py timeline [日期] [N] [--text]   时间轴尾部（日期 20261015 / 2026-10-15 / yesterday，默认今天；N 默认 50）
  PHONE_ID=main python3 scripts/app.py ping                   连通性检查，带往返耗时和手机/Mac 时钟差
  PHONE_ID=main python3 scripts/app.py install [--build]      装 App：App 源码目录（配置 phone.app_source_dir）里有 deploy.sh 就用它（--build 先编译），
                                                              没有就交给 daily-pilot phone setup（Daily Pilot 自带的伴侣 App，装好并授全权限）

  PHONE_ID=main python3 scripts/app.py update --apk <路径> [--wait 秒] [--dry-run]   手机上的 Daily Pilot 比 apk 旧才更新：推到 App 自己的目录叫它装自己（老版本退回 adb install -r）；
                                                              退出码 0 = 装好了或本来就是新的，10 = 已推到手机、要主人在手机上点一下（App 已发通知），其他 = 失败；stdout 是 JSON 结果

  PHONE_ID=main python3 scripts/app.py report [--text]        状态报告（首页同一份数据：灯、眼镜、手机、记录、同步、模块、问题）；--text 给人看的几行
  PHONE_ID=main python3 scripts/app.py selftest [--text|--all] 自检：权限、闹钟、后台限制、通知监听、模块健康、空间、积压…；退出码 1 = 有红色问题
  PHONE_ID=main python3 scripts/app.py fix [--dry-run]        出了问题就跑它（核心）：①selftest ②有 fix_adb 的问题由 Mac 经 adb 执行（先打印命令）③让 App 做 App 内修复 ④再 selftest，打印修前/修后问题数；
                                                              --dry-run 只打印计划，不执行；进度和人话总结在 stderr，stdout 是 JSON 明细；修后还有红色问题退出码 1
  PHONE_ID=main python3 scripts/app.py version                版本、编译时间、支持的方法、配置键清单
  PHONE_ID=main python3 scripts/app.py power [天数] [--text]   耗电记录：今天、最近几天、今天逐小时（手机总电量较准；本应用的 mAh 是估算）
  PHONE_ID=main python3 scripts/app.py files [子目录]          列手机 files/ 下的文件（名字、大小、修改时间，最多 300 条）
  PHONE_ID=main python3 scripts/app.py restart                重启手机上的后台服务
  PHONE_ID=main python3 scripts/app.py pause [分钟|today|0]    暂停拍照：60、90m、2h；today 暂停到明天 window_start；0 恢复；不带参数看现状
  PHONE_ID=main python3 scripts/app.py reset 键 [键…]          把配置键恢复默认（从 config.json 删掉）；子参数写 mod_loc_cfg.interval_sec
  PHONE_ID=main python3 scripts/app.py confirm 手机路径[=本地文件]… [--dir 本地根目录] [--lines 文件] [--dry-run]   本地文件和手机上的大小+sha256 一致才上传确认行（app_pull 之外手工用）
  PHONE_ID=main python3 scripts/app.py rec status|start|stop|pause|resume [分钟]   全天录音：状态/开始/人工停/暂停/继续（走 Ctl rec，输出 JSON；stop 默认保持 60 分钟，pause 默认 10 分钟）
  PHONE_ID=main python3 scripts/app.py rec on|off             录音模块总开关（等价 module rec on|off）
  PHONE_ID=main python3 scripts/app.py rec files [日期] [--json]   列 rec/<日期>/ 的文件（大小、.aac 残留、正在录的段）和 segments.jsonl 每段起止/时长；日期默认今天
  PHONE_ID=main python3 scripts/app.py rec pull [日期] [--to 目录]   adb pull 当天所有 .m4a（和残留 .aac、segments.jsonl）到目录（默认 <临时目录>/rec_pull/<日期>/），不删手机上的
  PHONE_ID=main python3 scripts/app.py rec timeline [日期] [--json]   时间轴里 source=rec 的行，每行 `HH:MM:SS.mmm kind data`
  PHONE_ID=main python3 scripts/app.py synctime | battery     让眼镜校时 / 读电量（写 glass_cmd 并叫醒服务）
  PHONE_ID=main python3 scripts/app.py find                   找眼镜（眼镜协议里没发现响铃/亮灯指令，目前返回不支持）
  python3 scripts/app.py --selftest                           本地自测：用假回包测解析和分发，不碰真手机

输出都是 JSON（缩进、中文不转义），log 默认输出纯文本。成功退出码 0；手机返回 ok:false 退出码 1；adb 连不上或手机没装带 Ctl 的版本退出码 2；回包解析失败退出码 3。
底层：adb -s DEV shell content call --uri content://<authority> --method <名>（authority 缺省 <包名>.ctl，见 phone.app_authority） [--arg …]，回包里 b64 是 UTF-8 JSON 的 base64。
眼镜原来的 glasses_ctl.py 保留不动。
"""
import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
AUTH = PC.app_authority()
GLASSCAM_DIR = PC.app_source_dir()     # App 源码目录（配置 phone.app_source_dir）
MODULES = ["glasses", "care", "events", "calllog", "loc", "cleanup", "notif", "alerts", "rec"]
PKG = PC.app_package()
PD = PC.app_files_dir()
CONFIRM_CHUNK = 300     # 一次上传的确认行数（base64 后约 40KB，远小于 adb 命令行上限）

_DEV = None


class AppError(Exception):
    def __init__(self, msg, code=2, obj=None):
        super().__init__(msg)
        self.msg = msg
        self.code = code
        self.obj = obj          # 失败时要打印的 JSON（不给就只有 ok/error 两项）


def dev():
    """设备解析复用 phonelab.DEV；延迟到真正要用 adb 时才导入（--help 不碰 adb）。"""
    global _DEV
    if _DEV is None:
        from phonelab import DEV  # noqa: E402
        _DEV = DEV
    return _DEV


# ---------- 回包解析 ----------

B64_RE = re.compile(r"(?:^|[{\s,])b64=([A-Za-z0-9+/]*={0,2})(?=[,}\s]|$)")
NO_CTL_HINT = ("手机上的 GlassCam 还没有 Ctl 接口（装的是没带它的旧版）。先编译并安装新版：python3 scripts/app.py install --build，"
               "装完等几秒再试。")


def parse_result(out, err=""):
    """解析 `content call` 的输出 `Result: Bundle[{b64=..., ok=true}]`，返回 b64 解码后的 JSON 对象。"""
    text = (out or "") + "\n" + (err or "")
    compact = re.sub(r"[\r\n]+", "", out or "")   # 万一被换行截断，拼回去
    m = B64_RE.search(compact)
    if m:
        s = m.group(1)
        try:
            raw = base64.b64decode(s + "=" * (-len(s) % 4))
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise AppError(f"手机回包解码失败（{e}），原文前 200 字：{compact[:200]}", 3)
    low = text.lower()
    if re.search(r"result:\s*null", low) or "unknown url" in low or "no content provider" in low \
            or "unable to find provider" in low or "error while accessing provider" in low:
        raise AppError(NO_CTL_HINT, 2)
    if any(k in low for k in ("not found", "offline", "unauthorized", "no devices", "cannot connect", "closed", "protocol fault")):
        raise AppError(f"adb 连不上手机 {dev()}（PHONE_ID={os.environ.get('PHONE_ID', 'main')}）：{text.strip()[:200]}。"
                       "检查手机是否在线（USB 或 Tailscale），必要时 adb connect。", 2)
    raise AppError(f"手机回包里没有 b64：{text.strip()[:300]}", 3)


def call(method, arg=None, timeout=45):
    cmd = f"content call --uri content://{AUTH} --method {method}"
    if arg is not None:
        cmd += " --arg " + shlex.quote(arg)
    last = None
    for attempt in range(2):   # adb 偶尔抖一下，只对连接类错误重试一次
        try:
            r = subprocess.run([ADB, "-s", dev(), "shell", cmd], capture_output=True, timeout=timeout)
        except FileNotFoundError:
            raise AppError(f"找不到 adb（{ADB}）", 2)
        except subprocess.TimeoutExpired:
            raise AppError(f"adb 超时（{timeout} 秒没回）：手机可能离线或 adb 卡住了", 2)
        out = r.stdout.decode("utf-8", errors="replace")
        err = r.stderr.decode("utf-8", errors="replace")
        try:
            return parse_result(out, err)
        except AppError as e:
            last = e
            if e.code != 2 or e.msg == NO_CTL_HINT:
                raise
            time.sleep(1.5)
    try:
        import phone_bridge
        if phone_bridge.has_token():
            return phone_bridge.ctl(method, arg, timeout=timeout)
    except Exception:
        pass
    raise last


# ---------- 输入整理 ----------

def jdump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def parse_value(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def parse_set_tokens(tokens):
    """`键 值 键 值` 或 `键=值 键=值`，值按 JSON 解析，解析不了当字符串。返回 dict。"""
    if not tokens:
        raise AppError("set 需要 键 值（或 键=值）", 2)
    patch = {}
    if "=" in tokens[0]:
        for t in tokens:
            k, sep, v = t.partition("=")
            if not sep or not k:
                raise AppError(f"「{t}」不是 键=值 的写法", 2)
            patch[k] = parse_value(v)
    else:
        if len(tokens) % 2:
            raise AppError("set 的参数要成对：键 值 [键 值…]", 2)
        for i in range(0, len(tokens), 2):
            patch[tokens[i]] = parse_value(tokens[i + 1])
    return patch


def norm_state(s):
    s = s.strip().lower()
    if s in ("on", "true", "1", "yes", "开"):
        return "on"
    if s in ("off", "false", "0", "no", "关"):
        return "off"
    raise AppError(f"状态要写 on 或 off，收到「{s}」", 2)


def timeline_arg(tokens):
    """[日期] [N] → 手机端的 `日期:行数`。日期 20261015、2026-10-15、today、yesterday；单个短数字当行数。"""
    date, n = "", None
    toks = list(tokens)
    if len(toks) > 2:
        raise AppError("timeline 最多两个参数：[日期] [N]", 2)
    if len(toks) == 1 and re.fullmatch(r"\d{1,5}", toks[0]):
        n = int(toks[0])
        toks = []
    if toks:
        d = toks[0].strip().lower()
        if d in ("today", "今天"):
            date = ""
        elif d in ("yesterday", "昨天"):
            date = time.strftime("%Y%m%d", time.localtime(time.time() - 86400))
        else:
            d = d.replace("-", "")
            if not re.fullmatch(r"\d{8}", d):
                raise AppError(f"日期要写 20261015 或 2026-10-15，收到「{toks[0]}」", 2)
            date = d
    if len(toks) == 2:
        if not re.fullmatch(r"\d{1,5}", toks[1]):
            raise AppError(f"行数要写数字，收到「{toks[1]}」", 2)
        n = int(toks[1])
    return f"{date}:{n if n is not None else 50}"


def timeline_text(obj):
    out = []
    for e in obj.get("lines", []):
        if isinstance(e, dict):
            ts = e.get("ts")
            hm = time.strftime("%H:%M:%S", time.localtime(ts / 1000)) if isinstance(ts, (int, float)) else "??:??:??"
            out.append(f"{hm} {e.get('source', '?')}/{e.get('kind', '?')} {json.dumps(e.get('data', {}), ensure_ascii=False)}")
        else:
            out.append(str(e))
    return "\n".join(out)


# ---------- 子命令 ----------

def finish(obj):
    """打印 JSON 回包；手机说 ok:false 就退出码 1 并在 stderr 给人话。"""
    print(jdump(obj))
    if obj.get("ok") is True:
        return 0
    print(f"[失败] 手机返回：{obj.get('error', '未知原因')}", file=sys.stderr)
    return 1


def cmd_status(a):
    return finish(call("status"))


def cmd_health(a):
    return finish(call("health"))


def cmd_get(a):
    obj = call("get_config")
    if a.key and obj.get("ok"):
        cfg = obj.get("config", {})
        if a.key not in cfg:
            print(f"[提示] config.json 里没有「{a.key}」（没写就是代码里的缺省值）", file=sys.stderr)
            return 1
        print(jdump(cfg[a.key]))
        return 0
    return finish(obj)


def cmd_set(a):
    patch = parse_set_tokens(a.tokens)
    arg = "b64:" + base64.b64encode(json.dumps(patch, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return finish(call("set_config", arg))


def cmd_module(a):
    if not a.name:
        return finish(call("module"))
    name = a.name.lower()
    if name.startswith("mod_"):
        name = name[4:]
    if name not in MODULES and name not in ("enabled", "photo"):
        raise AppError(f"未知模块「{a.name}」，可用：{' '.join(MODULES)}", 2)
    if not a.state:
        obj = call("module")
        return finish(obj)
    return finish(call("module", f"{name}:{norm_state(a.state)}"))


def cmd_shoot(a):
    return finish(call("shoot_now"))


def cmd_sync(a):
    return finish(call("sync_now"))


def cmd_glass(a):
    return finish(call("glass", a.what))


def cmd_log(a):
    obj = call("export_log", str(a.n))
    if a.json or not obj.get("ok"):
        return finish(obj)
    print("\n".join(obj.get("lines", [])))
    return 0


def cmd_timeline(a):
    obj = call("timeline", timeline_arg(a.args))
    if a.text and obj.get("ok"):
        print(timeline_text(obj))
        return 0
    return finish(obj)


def cmd_ping(a):
    t0 = time.time()
    obj = call("ping")
    t1 = time.time()
    if obj.get("ok") and isinstance(obj.get("t"), (int, float)):
        obj["rtt_ms"] = round((t1 - t0) * 1000)
        obj["skew_ms"] = round(obj["t"] - (t0 + t1) / 2 * 1000)   # 手机时钟 - Mac 时钟（含半程网络延迟误差）
    return finish(obj)


def _install_via_daily_pilot():
    """App 源码目录里没有 deploy.sh（Daily Pilot 自带的是预编译好的伴侣 App）：交给 daily-pilot phone setup——装好、授全权限、拉起服务。"""
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))      # <Daily Pilot 仓库>/engine/scripts/app.py → 仓库根
    if not os.path.isfile(os.path.join(repo, "daily_pilot", "__init__.py")):
        raise AppError("这里不是 Daily Pilot 仓库，也没有 deploy.sh：装 App 请用 daily-pilot phone setup", 2)
    env = dict(os.environ, PYTHONPATH=repo + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""))
    r = subprocess.run([sys.executable, "-m", "daily_pilot", "phone", "setup", "--serial", dev(), "--json"], cwd=repo, env=env)
    if r.returncode != 0:
        raise AppError("daily-pilot phone setup 没装成（输出见上面）", 1)


def cmd_install(a):
    if not a.build and not os.path.isfile(os.path.join(GLASSCAM_DIR, "deploy.sh")):
        _install_via_daily_pilot()
        return 0
    bash = shutil.which("bash")
    if not bash:
        raise AppError("找不到 bash：build.sh、deploy.sh 是 bash 脚本。Windows 上先装 Git for Windows（自带 Git Bash）再试，或者自己 adb install 编好的 apk。", 2)
    env = dict(os.environ, ADB=ADB)     # deploy.sh、build.sh 用环境变量 ADB 找 adb
    if a.build:
        r = subprocess.run([bash, os.path.join(GLASSCAM_DIR, "build.sh")], cwd=GLASSCAM_DIR, env=env)
        if r.returncode != 0:
            raise AppError("编译失败，没有安装", 1)
    r = subprocess.run([bash, os.path.join(GLASSCAM_DIR, "deploy.sh"), dev()], env=env)    # deploy.sh 第一个参数 = adb 序列号或 ip:端口
    if r.returncode != 0:
        raise AppError("deploy.sh 失败", 1)
    for i in range(6):   # 装完进程要几秒才起来，等 Ctl 能回 ping
        time.sleep(3)
        try:
            obj = call("ping")
            if obj.get("ok"):
                print(jdump({"ok": True, "installed": True, "ctl": "ping 通了"}))
                return 0
        except AppError:
            pass
    raise AppError("装好了，但 Ctl 一直没回 ping：看 python3 scripts/glasses_ctl.py status", 1)


# ---------- App 自更新：电脑把新版 apk 推给手机，叫 App 自己装 ----------

UPDATE_POLL = 3          # 等安装结果时每几秒看一次手机上的版本
UPDATE_WAIT = 120        # 最多等几秒（--wait 可改）
UPDATE_RETRIES = 2       # 系统回 Permission denied（小米偶发）时最多重来几次
EXIT_WAIT_USER = 10      # 退出码：已推到手机，要主人在手机上点一下（0 = 装好了或本来就是新的，其他 = 失败）
APK_NAME_RE = re.compile(r"rizhi-recorder-(\d[\w.\-+]*?)\.apk$")


def _axml_strings(data, off):
    """二进制 xml 的字符串池（UTF-8 / UTF-16 两种都认）。"""
    _t, hsz, _sz, count, _sc, flags, s_start, _st = struct.unpack_from("<HHIIIIII", data, off)
    offs = struct.unpack_from(f"<{count}I", data, off + hsz)
    out = []
    for o in offs:
        p = off + s_start + o
        if flags & 0x100:
            n = data[p]
            p += 2 if n & 0x80 else 1                      # 字符数（1 或 2 字节），不用
            m = data[p]
            if m & 0x80:
                m = ((m & 0x7F) << 8) | data[p + 1]
                p += 1
            p += 1
            out.append(data[p:p + m].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", data, p)[0]
            p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p)[0]
                p += 2
            out.append(data[p:p + 2 * n].decode("utf-16-le", "replace"))
    return out


def axml_manifest(data):
    """读二进制 AndroidManifest.xml 的 <manifest> 标签：{"package", "code", "name"}（读不到的为 None）。格式不对抛 ValueError/struct.error/IndexError。"""
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != 0x0003:
        raise ValueError("不是二进制 xml")
    pos = struct.unpack_from("<H", data, 2)[0]
    strings = []
    while pos + 8 <= len(data):
        typ, _hsz, size = struct.unpack_from("<HHI", data, pos)
        if size < 8:
            break
        if typ == 0x0001:
            strings = _axml_strings(data, pos)
        elif typ == 0x0102:                                  # 第一个开始标签应该就是 manifest
            _ns, name, a_start, a_size, a_count = struct.unpack_from("<IIHHH", data, pos + 16)
            if name >= len(strings) or strings[name] != "manifest":
                break
            res = {}
            for k in range(a_count):
                _ans, aname, _raw, _s, _r, dtype, dval = struct.unpack_from("<IIIHBBI", data, pos + 16 + a_start + k * a_size)
                key = strings[aname] if aname < len(strings) else ""
                if dtype == 0x03 and dval < len(strings):
                    res[key] = strings[dval]
                elif dtype in (0x10, 0x11):
                    res[key] = dval
            return {"package": res.get("package"), "code": res.get("versionCode"), "name": res.get("versionName")}
        pos += size
    raise ValueError("没找到 manifest 标签")


def apk_version(path):
    """apk 的版本：先读 apk 里的清单（versionCode/versionName/包名），读不了就按文件名 rizhi-recorder-<versionName>.apk。
    返回 {"code": int|None, "name": str|None, "package": str|None, "source": "manifest"|"filename"|None}。"""
    try:
        with zipfile.ZipFile(path) as z:
            info = axml_manifest(z.read("AndroidManifest.xml"))
        if isinstance(info.get("code"), int) or info.get("name"):
            return dict(info, source="manifest")
    except (OSError, KeyError, ValueError, struct.error, IndexError, zipfile.BadZipFile):
        pass
    m = APK_NAME_RE.search(os.path.basename(path))
    if m:
        return {"code": None, "name": m.group(1), "package": None, "source": "filename"}
    return {"code": None, "name": None, "package": None, "source": None}


def version_key(name):
    """versionName 的比较键：开头的数字段，0.2.1-test → (0, 2, 1)。"""
    m = re.match(r"\d+(?:\.\d+)*", name or "")
    return tuple(int(x) for x in m.group(0).split(".")) if m else ()


def is_newer(new, cur):
    """apk（new）比手机上的（cur）新吗：两边都有 versionCode 就比 versionCode，否则比 versionName 的数字段。"""
    if isinstance(new.get("code"), int) and isinstance(cur.get("code"), int):
        return new["code"] > cur["code"]
    a, b = version_key(new.get("name")), version_key(cur.get("name"))
    return bool(a) and a > b


def adb_online():
    try:
        r = subprocess.run([ADB, "-s", dev(), "get-state"], capture_output=True, timeout=20)
    except FileNotFoundError:
        raise AppError(f"找不到 adb（{ADB}）", 2)
    except subprocess.TimeoutExpired:
        raise AppError(f"手机 {dev()} 不在线：adb 20 秒没回。检查 USB 线或无线调试，必要时 adb connect。", 2)
    if r.returncode != 0 or r.stdout.decode("utf-8", errors="replace").strip() != "device":
        why = (r.stderr + r.stdout).decode("utf-8", errors="replace").strip()[:150]
        raise AppError(f"手机 {dev()} 不在线（{why or 'adb get-state 不是 device'}）。检查 USB 线或无线调试，必要时 adb connect；这次没有更新。", 2)


def phone_version():
    """手机上已装的 Daily Pilot 版本 {"code", "name", "installer"}；没装返回 None。"""
    rc, out, err = adb_shell(f"dumpsys package {PKG}")
    m = re.search(r"^\s+versionCode=(\d+)", out, re.M)
    if not m:
        return None
    n = re.search(r"^\s+versionName=(\S+)", out, re.M)
    i = re.search(r"^\s+installerPackageName=(\S+)", out, re.M)
    return {"code": int(m.group(1)), "name": n.group(1) if n else None, "installer": i.group(1) if i and i.group(1) != "null" else None}


def adb_push(local, remote, timeout=180):
    try:
        r = subprocess.run([ADB, "-s", dev(), "push", local, remote], capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise AppError(f"找不到 adb（{ADB}）", 2)
    except subprocess.TimeoutExpired:
        raise AppError(f"adb push 超时（{timeout} 秒）", 2)
    return r.returncode, r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace")


def adb_install(apk, timeout):
    """adb install -r（先带 -i 让 Daily Pilot 成为安装来源，系统不认再退回普通装）。小米会弹「USB 安装提示」等人点，所以超时给得长。返回 (是否成功, 输出)。"""
    out = ""
    for extra in (["-i", PKG], []):
        try:
            r = subprocess.run([ADB, "-s", dev(), "install", "-r", *extra, apk], capture_output=True, timeout=timeout)
        except FileNotFoundError:
            raise AppError(f"找不到 adb（{ADB}）", 2)
        except subprocess.TimeoutExpired:
            return False, f"等了 {timeout} 秒没装完（手机上没点「继续安装」？）"
        out = (r.stdout + r.stderr).decode("utf-8", errors="replace").strip()
        if "Success" in out:
            return True, out
        if "USER_RESTRICTED" in out or "INSTALL_CANCELED" in out or "ABORTED" in out:
            break              # 人拒绝了或被系统禁了，换参数重试没用
    return False, out[-300:]


def update_result(state, ok, **kw):
    """成功/等人点的结果：打印一份 JSON 到 stdout。"""
    obj = {"ok": ok, "state": state}
    obj.update(kw)
    print(jdump(obj))


def fail_obj(state, **kw):
    """失败的结果 JSON（交给 AppError，由 main 打印，保证 stdout 只有一份 JSON）。"""
    return dict({"ok": False, "state": state}, **kw)


def cmd_update(a):
    """app.py update --apk <路径>：手机上的 Daily Pilot 比 apk 旧才更新。退出码：0 = 装好了或本来就是新的；10 = 已推到手机、要主人点一下（App 已发通知）；其他 = 失败。"""
    apk = os.path.abspath(os.path.expanduser(a.apk))
    if not os.path.isfile(apk):
        raise AppError(f"找不到 apk：{a.apk}", 2)
    new = apk_version(apk)
    if new["package"] and new["package"] != PKG:
        raise AppError(f"这个 apk 的包名是 {new['package']}，不是 Daily Pilot（{PKG}），不装", 1)
    if not isinstance(new["code"], int) and not new["name"]:
        raise AppError("读不出 apk 的版本：apk 里的清单读不了，文件名也不是 rizhi-recorder-<版本号>.apk", 2)
    adb_online()
    cur = phone_version()
    new_txt = f"{new['name'] or '?'}（{new['code']}）" if isinstance(new["code"], int) else str(new["name"])
    if cur is None:
        raise AppError(f"手机 {dev()} 上还没装 Daily Pilot。首次安装请用 python3 scripts/app.py install（它会装好并授权）；这次没有更新。", 1)
    cur_txt = f"{cur['name'] or '?'}（{cur['code']}）"
    base = {"package": PKG, "installed": cur, "apk": {k: new[k] for k in ("code", "name", "source")}}
    if not is_newer(new, cur):
        say(f"手机上已是 {cur_txt}，apk 是 {new_txt}，不比手机新，什么都不做。")
        update_result("up_to_date", True, **base)
        return 0
    try:
        self_update = "install_update" in (call("help").get("methods") or [])
    except AppError:
        self_update = False
    if a.dry_run:
        say(f"手机 {cur_txt} → apk {new_txt}：会{'推到手机并叫 Daily Pilot 自己装' if self_update else '用 adb install -r 装（手机上 Daily Pilot 太老，没有自更新能力）'}（--dry-run，没动手机）")
        update_result("would_update", True, via="self" if self_update else "adb_install", **base)
        return 0
    if not self_update:
        return update_by_adb(a, apk, new, cur, base)
    return update_by_app(a, apk, new, cur, base)


def update_by_adb(a, apk, new, cur, base):
    """手机上的 Daily Pilot 没有 install_update（0.1.0 这种老版本）：电脑用 adb install -r 装；小米会弹「USB 安装提示」，只提示、不替主人点。"""
    say(f"手机上的 Daily Pilot {cur['name']}（{cur['code']}）还没有自更新能力，改用 adb install -r。")
    say("手机上会弹「USB 安装提示」（小米/HyperOS 带 7 秒倒计时），请主人在手机上点「继续安装」；电脑不替你点。")
    ok, out = adb_install(apk, max(a.wait, 120))
    if not ok:
        raise AppError(f"adb install 没装上：{out}（装包要在手机上点「继续安装」；这次作废，下次更新会再弹一次）", 1,
                       fail_obj("install_failed", via="adb_install", error=out, needs_tap=True, **base))
    run_quiet(f"appops set {PKG} REQUEST_INSTALL_PACKAGES allow")      # 以后 Daily Pilot 自己装新版要这个开关
    now = phone_version()
    if not now or not is_newer(now, cur):
        raise AppError("adb 说装好了，但读回的版本没变，请看 adb shell dumpsys package " + PKG, 1,
                       fail_obj("install_failed", via="adb_install", error="adb 说装好了，但手机上版本没变", **base))
    say(f"已装好：{now.get('name')}（{now.get('code')}）{post_install_brief()}")
    update_result("installed", True, via="adb_install", now=now, **base)
    return 0


def post_install_brief():
    """装完等 App 起来读一次自检，返回一句话（读不到就空串；不影响更新结果）。小米装完会收走运行时权限：
    自检里有要 adb 授权的问题就跑一次 fix 补授（和 deploy.sh 装完补授权同一个意思）。"""
    import contextlib
    import io
    try:
        wait_ctl(40)
        st = call("selftest")
        red, yellow = count_levels(st)
        note = ""
        if (red or yellow) and any(p.get("fix_adb") for p in st.get("problems") or []):
            with contextlib.redirect_stdout(io.StringIO()):          # fix 的 JSON 明细不要混进更新结果的 JSON
                cmd_fix(argparse.Namespace(dry_run=False, wait=8))
            red, yellow = count_levels(call("selftest"))
            note = "（装完系统收走了权限，已自动补授）"
    except AppError:
        return ""
    return f"；自检：红 {red} 黄 {yellow}{note}" + ("（跑 python3 scripts/app.py fix 看怎么修）" if red else "")


def run_quiet(cmd):
    try:
        adb_shell(cmd, timeout=30)
    except AppError:
        pass


def push_and_install(apk):
    """把 apk 推到 App 的 update/ 目录并叫 App 装；返回 Ctl 回包（ok:false = App 核对没过）。"""
    remote_dir = f"{PD}/update"
    call("update_status", timeout=30)     # 让 App 自己建好 update/ 目录：adb shell 建的目录属于 shell，App 进不去、读不到推来的 apk
    run_quiet(f"rm -f {remote_dir}/*.apk")
    rc, out, err = adb_push(apk, f"{remote_dir}/update.apk")
    if rc != 0:
        raise AppError(f"adb push 失败：{(err or out).strip()[:200]}", 1)
    return call("install_update", "update.apk", timeout=90)


def update_by_app(a, apk, new, cur, base):
    """把 apk 推到 App 自己的 files/update/，叫 App 核对并用系统安装接口装自己；等着读回已装版本。
    小米 HyperOS 实测：系统偶尔回「INSTALL_FAILED_ABORTED: Permission denied」（隔一会重来就过），所以这一种失败最多重来 2 次。"""
    pending = False
    t0 = time.time()
    for attempt in range(UPDATE_RETRIES + 1):
        r = push_and_install(apk)
        if not r.get("ok"):
            run_quiet(f"rm -f {PD}/update/*.apk")
            raise AppError(f"Daily Pilot 拒绝了这个 apk：{r.get('error', '未知原因')}", 1, fail_obj("rejected", via="app", error=r.get("error"), app=r, **base))
        say(f"已推到手机，Daily Pilot 核对过了，交给系统安装{'（第 %d 次）' % (attempt + 1) if attempt else ''}……")
        retry = False
        steps = max(1, int(a.wait / UPDATE_POLL))
        for i in range(steps + 1):
            time.sleep(UPDATE_POLL)
            now = phone_version()
            if now and is_newer(now, cur):
                how = "主人点了确认后" if pending else "静默"
                say(f"已装好：{now['name']}（{now['code']}），{how}完成，用了约 {int(time.time() - t0)} 秒{post_install_brief()}。")
                update_result("installed", True, via="app", silent=not pending, now=now, **base)
                return 0
            try:
                st = (call("update_status", timeout=20).get("update") or {})
            except AppError:
                st = {}              # 进程正在被换，Ctl 暂时不通
            state = st.get("state")
            if state in ("failed", "rejected"):
                if "Permission denied" in str(st.get("reason")) and attempt < UPDATE_RETRIES:
                    say(f"系统这次回了 Permission denied（小米偶发），{UPDATE_POLL} 秒后重来一次。")
                    retry = True
                    break
                raise AppError(f"系统没装上：{st.get('reason') or state}", 1, fail_obj("failed", via="app", error=st.get("reason"), app=st, **base))
            if state == "pending_user" and not pending:
                pending = True
                say("系统要主人点一下确认：手机上已发通知「Daily Pilot 新版已准备好，点一下安装」，点它再点「继续」。")
            if time.time() - t0 > a.wait * (attempt + 1) + 30:
                break
        if not retry:
            break
        time.sleep(UPDATE_POLL)
    if pending:
        update_result("waiting_user", True, via="app", pending_user=True, **base)
        say(f"等了 {a.wait} 秒，主人还没点。新版已在系统里等着，点了通知就装上；下次更新会再核对。")
        return EXIT_WAIT_USER
    raise AppError(f"等了 {a.wait} 秒，手机上的版本没变，App 也没报结果。看 python3 scripts/app.py log 100", 1, fail_obj("timeout", via="app", **base))


# ---------- 诊断与修复 ----------

def say(msg):
    """进度和人话说明走 stderr，stdout 留给 JSON。"""
    print(msg, file=sys.stderr, flush=True)


LIGHT_CN = {"green": "绿", "yellow": "黄", "red": "红"}


def adb_shell(cmd, timeout=60):
    """在手机上执行一条 shell 命令（adb -s DEV shell <cmd>，命令在手机的 sh 里解释，可以带 ; &&）。返回 (退出码, stdout, stderr)。"""
    try:
        r = subprocess.run([ADB, "-s", dev(), "shell", cmd], capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise AppError(f"找不到 adb（{ADB}）", 2)
    except subprocess.TimeoutExpired:
        raise AppError(f"adb shell 超时（{timeout} 秒）：{cmd[:80]}", 2)
    return r.returncode, r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace")


def wait_ctl(max_s=25):
    """等 Ctl 能回 ping（权限变更或服务重启后进程可能被系统重新拉起）。"""
    t0 = time.time()
    last = None
    while True:
        try:
            if call("ping").get("ok"):
                return
        except AppError as e:
            last = e
        if time.time() - t0 > max_s:
            raise last or AppError("Ctl 一直不回 ping", 2)
        time.sleep(2)


def count_levels(obj):
    probs = obj.get("problems") or []
    red = sum(1 for p in probs if p.get("level") == "red")
    return red, len(probs) - red


def problem_line(p):
    tag = "红" if p.get("level") == "red" else "黄"
    fix = []
    if p.get("fix_adb"):
        fix.append("adb: " + p["fix_adb"])
    if p.get("fix_app"):
        fix.append("App: " + p["fix_app"])
    if p.get("hint"):
        fix.append("提示: " + p["hint"])
    return f"[{tag}] {p.get('id')}：{p.get('text')}" + (f"  （{'；'.join(fix)}）" if fix else "")


def selftest_text(obj):
    red, yellow = count_levels(obj)
    out = [f"灯：{LIGHT_CN.get(obj.get('light'), obj.get('light'))}（{obj.get('light_reason')}）  红 {red} 黄 {yellow}"]
    out += [problem_line(p) for p in obj.get("problems") or []]
    unchecked = obj.get("unchecked") or []
    if unchecked:
        out.append("App 内查不了的（需要人或界面控制去看）：")
        out += [f"  - {u.get('id')}：{u.get('text')}" for u in unchecked]
    return "\n".join(out)


def cmd_selftest(a):
    obj = call("selftest")
    if not obj.get("ok"):
        return finish(obj)
    if a.text:
        print(selftest_text(obj))
    else:
        out = {k: obj.get(k) for k in ("healthy", "light", "light_reason", "red", "yellow", "problems", "unchecked", "iso")}
        if a.all:
            out["checks"] = obj.get("checks")
        print(jdump(out))
    return 1 if count_levels(obj)[0] > 0 else 0


def plan_from(problems):
    """从问题清单得出：要 Mac 经 adb 执行的命令（去重、保持顺序）和 App 内修复项。"""
    adb, app = [], []
    seen = set()
    for p in problems:
        cmd = p.get("fix_adb")
        if cmd and cmd not in seen:
            seen.add(cmd)
            adb.append({"id": p.get("id"), "cmd": cmd})
        fa = p.get("fix_app")
        if fa and fa not in app:
            app.append(fa)
    return adb, app


ADB_ERR_RE = re.compile(r"exception|error:|unknown option|usage:|not found|denied|failed|inaccessible", re.I)


def cmd_fix(a):
    before = call("selftest")
    if not before.get("ok"):
        return finish(before)
    probs = before.get("problems") or []
    rb, yb = count_levels(before)
    say(f"修前：{LIGHT_CN.get(before.get('light'), '?')}灯，红 {rb} 黄 {yb}（{before.get('light_reason')}）")
    for p in probs:
        say("  " + problem_line(p))
    plan_adb, plan_app = plan_from(probs)
    result = {"ok": True, "dry_run": bool(a.dry_run), "before": {"light": before.get("light"), "red": rb, "yellow": yb, "problems": [p.get("id") for p in probs]},
              "adb": [], "app": None, "after": None, "summary": ""}
    if not probs:
        say("没有问题，什么都不用修。")
    for act in plan_adb:
        say(f"[adb] adb -s {dev()} shell {shlex.quote(act['cmd'])}    # {act['id']}")
        if a.dry_run:
            result["adb"].append({**act, "ran": False})
            continue
        rc, out, err = adb_shell(act["cmd"])
        text = (out + err).strip()
        ok = rc == 0 and not ADB_ERR_RE.search(text)
        result["adb"].append({**act, "ran": True, "ok": ok, "rc": rc, "output": text[:300]})
        say(f"      → {'成功' if ok else '失败'}" + (f"：{text[:200]}" if text else ""))
    if plan_adb and not a.dry_run:
        time.sleep(2)   # 权限/appops 变了，系统可能重启 App 进程
    if a.dry_run:
        say("[App] 会调 Ctl fix（App 内修复）：" + (("、".join(plan_app)) if plan_app else "没有 App 内修复项（以 fix 时再次自检为准）"))
        result["app"] = {"planned": plan_app}
        result["summary"] = f"试运行：修前 红 {rb} 黄 {yb}；会执行 {len(plan_adb)} 条 adb 命令、{len(plan_app)} 项 App 内修复"
        say(result["summary"])
        print(jdump(result))
        return 0
    wait_ctl()
    app_res = call("fix")
    result["app"] = app_res
    if app_res.get("ok") is False and not app_res.get("ran"):
        say(f"[App] 修复失败：{app_res.get('error', app_res.get('note', '未知'))}")
    for r in app_res.get("ran") or []:
        say(f"[App] {r.get('id')}：{'成功' if r.get('ok') else '失败'}，{r.get('note')}")
    if not app_res.get("ran"):
        say(f"[App] {app_res.get('note', '没有 App 内修复项')}")
    leftover = [x for x in (app_res.get("need_adb") or []) if x.get("cmd") not in {p["cmd"] for p in plan_adb}]
    if leftover:
        say("[提示] 修复后新出现、还需要 adb 的：" + "；".join(x["cmd"] for x in leftover) + "（再跑一次 fix）")
    time.sleep(a.wait)   # 服务重启/重排闹钟后需要几秒再跑一轮，自检才准
    wait_ctl()
    after = call("selftest")
    ra, ya = count_levels(after)
    result["after"] = {"light": after.get("light"), "red": ra, "yellow": ya, "problems": [p.get("id") for p in after.get("problems") or []]}
    result["summary"] = f"修前 红 {rb} 黄 {yb}  →  修后 红 {ra} 黄 {ya}（{LIGHT_CN.get(after.get('light'), '?')}灯：{after.get('light_reason')}）"
    say(result["summary"])
    left = after.get("problems") or []
    if left:
        say("修后还剩：")
        for p in left:
            say("  " + problem_line(p))
    result["ok"] = ra == 0
    print(jdump(result))
    return 0 if ra == 0 else 1


def fmt_hm(ms):
    return time.strftime("%H:%M", time.localtime(ms / 1000)) if isinstance(ms, (int, float)) and ms > 0 else "—"


def fmt_ago(ms):
    if not isinstance(ms, (int, float)) or ms <= 0:
        return "—"
    s = max(0, time.time() - ms / 1000)
    if s < 90:
        return "刚刚"
    if s < 3600:
        return f"{int(s // 60)} 分钟前"
    if s < 86400:
        return f"{int(s // 3600)} 小时前"
    return f"{int(s // 86400)} 天前"


def dash(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def report_text(rep):
    g, ph, rc, sy = rep.get("glasses") or {}, rep.get("phone") or {}, rep.get("records") or {}, rep.get("sync") or {}
    out = [f"[{LIGHT_CN.get(rep.get('light'), rep.get('light'))}灯] {rep.get('light_reason')}"]
    bat = g.get("battery_text") or "电量未知"
    out.append(f"眼镜：{bat}{'，充电中' if g.get('charging') else ''} · {g.get('link_text') or '—'} · {g.get('mode_text') or '—'}"
               f" · 信号 {dash(g.get('rssi'), 'dBm')} · 固件 {dash(g.get('firmware'))}")
    out.append(f"      今天 {dash(g.get('shots_today'))} 张 · 待传 {dash(g.get('pending'))} · 上次拍照 {fmt_hm(g.get('last_shot'))} · 上次传输 {fmt_hm(g.get('last_transfer'))}"
               f" · 下次检查 {fmt_hm(g.get('next_wake'))}" + (f" · {g.get('recording')}中" if g.get("recording") else ""))
    ts = ph.get("tailscale")
    out.append(f"手机：电量 {dash(ph.get('battery'), '%')}{'（充电）' if ph.get('charging') else ''} · 剩余 {dash(ph.get('free_gb'), ' GB')}{'（偏低）' if ph.get('free_low') else ''}"
               f" · {dash(ph.get('network'))} · Tailscale {'通' if ts is True else '断' if ts is False else '不明'}"
               f" · {'在家' if ph.get('home') else '不在家' if ph.get('home') is False else '在家状态不明'}")
    xm, rec, loc, nt = rc.get("recorder") or {}, rc.get("rec") or {}, rc.get("location") or {}, rc.get("notif") or {}
    parts = []
    if rec:   # 全天录音（App 自己录，10-15 19:30 起取代小米录音机）
        rs = {"recording": "录音中", "paused": "已暂停", "night": "夜间不录", "stopped": "人工停止", "down": "没在录", "error": "出错", "starting": "启动中", "off": "关"}.get(rec.get("state"), dash(rec.get("state")))
        mins = round((rec.get("today_rec_ms") or 0) / 60000)
        parts.append(f"全天录音 {rs}（今天 {mins} 分钟 · 暂停 {dash(rec.get('today_pause_count'))} 次）")
    if xm:    # 小米录音机只在被看护时才有
        parts.append(f"小米录音机 {dash(xm.get('state'))}")
    parts.append(f"定位 {fmt_ago(loc.get('last_ts'))}{'（精度 ' + str(loc.get('acc')) + 'm）' if loc.get('acc') is not None else ''}")
    if loc.get("gpslogger") in ("alive", "dead"):   # GPSLogger 已退役，只有被看护时才显示
        parts.append(f"GPSLogger {loc.get('gpslogger')}")
    parts.append(f"通知监听 {'已连' if nt.get('alive') else '没连' if nt.get('alive') is False else '不明'}，今天 {dash(nt.get('today'))} 条")
    out.append("记录：" + " · ".join(parts))
    out.append(f"同步：电脑上次来拉 {fmt_ago(sy.get('last_pull_ms'))} · 积压 {dash(sy.get('backlog_files'))} 个/{dash(sy.get('backlog_mb'), ' MB')}"
               f" · 最早 {dash(sy.get('oldest_days'), ' 天')}" + (f" · {sy.get('delete_date')} 起会清理" if sy.get("delete_date") else ""))
    mods = rep.get("modules") or []
    if mods:
        out.append("模块：" + " ".join(f"{m.get('label') or m.get('name')}{'开' if m.get('on') else '关'}" +
                                      ("" if m.get("running") in (None, True) or not m.get("on") else "(没运行)") for m in mods))
    probs = rep.get("problems") or []
    if probs:
        out.append("问题：")
        out += ["  " + problem_line(p) for p in probs]
    else:
        out.append("问题：无")
    return "\n".join(out)


def cmd_report(a):
    obj = call("report")
    if not obj.get("ok"):
        return finish(obj)
    rep = obj.get("report") or {}
    print(report_text(rep) if a.text else jdump(rep))
    return 0


def cmd_version(a):
    return finish(call("version"))


def power_text(obj):
    """耗电汇总的人话版：每天一行 + 今天逐小时。"""
    p = obj.get("power") or {}
    lines = []
    for d in sorted(p.get("days") or [], key=lambda x: x.get("day", "")):
        lines.append("%s  掉 %.1f%%（灭屏 %.1f%% 亮屏 %.1f%% 充入 %.1f%%）  本应用约 %.0f mAh = %.2f%%  录音 %.0f 分 GPS %.0f 分  %d 行%s" % (
            d.get("day"), d.get("drop_pct", 0), d.get("drop_off_pct", 0), d.get("drop_on_pct", 0), d.get("chg_pct", 0), d.get("app_mah", 0), d.get("app_pct", 0),
            d.get("rec_s", 0) / 60, d.get("gps_s", 0) / 60, d.get("rows", 0), "，部分小时只到整数%" if d.get("coarse_rows") else ""))
    hs = p.get("hours") or []
    if hs:
        lines.append("今天逐小时：")
        for h in hs:
            t = time.strftime("%H:%M", time.localtime(h.get("ts", 0) / 1000))
            lines.append("  %s 起 %s  掉 %.2f%%（灭屏 %.2f%%）亮屏 %.0f 分  本应用约 %.1f mAh" % (
                t, "(进行中)" if h.get("partial") else "", h.get("drop_pct", 0), h.get("drop_off_pct", 0), h.get("on_s", 0) / 60, h.get("app_mah", 0)))
    lines.append(p.get("notes", ""))
    return "\n".join(lines)


def cmd_power(a):
    obj = call("power", str(a.days) if a.days else None)
    if a.text and obj.get("ok"):
        print(power_text(obj))
        return 0
    return finish(obj)


def cmd_files(a):
    return finish(call("files", a.sub) if a.sub else call("files"))


def cmd_restart(a):
    return finish(call("restart"))


def cmd_find(a):
    return finish(call("find_glasses"))


def cmd_synctime(a):
    return finish(call("sync_time"))


def cmd_battery(a):
    return finish(call("read_battery"))


PAUSE_RE = re.compile(r"^(\d{1,5}[hm]?|today|今天|0|off|resume|恢复)$", re.I)


def cmd_pause(a):
    if a.arg is None:
        return finish(call("pause"))
    if not PAUSE_RE.match(a.arg.strip()):
        raise AppError(f"pause 参数要写 分钟数（60、90m、2h）、today 或 0，收到「{a.arg}」", 2)
    return finish(call("pause", a.arg.strip()))


KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,64}(\.[A-Za-z0-9_]{1,64})?$")


def cmd_reset(a):
    for k in a.keys:
        if not KEY_RE.match(k):
            raise AppError(f"键名「{k}」不合法（字母数字下划线，子参数用 mod_loc_cfg.interval_sec 的写法）", 2)
    return finish(call("config_reset", " ".join(a.keys)))


# ---- confirm：本地文件和手机上的大小、sha256 都一致，才上传确认行 ----

def valid_rel(rel):
    if not rel or rel.startswith("/") or "\\" in rel or "\0" in rel:
        return False
    return all(seg not in ("", ".", "..") for seg in rel.split("/"))


def sha_and_size(path):
    h = hashlib.sha256()
    n = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
    return n, h.hexdigest()


def phone_file_info(rel):
    """手机上该文件的 (大小, sha256)；不存在返回 None。"""
    q = shlex.quote(rel)
    rc, out, err = adb_shell(f"cd {PD} && [ -f {q} ] && echo $(stat -c %s {q}) $(sha256sum {q} | cut -d' ' -f1)")
    m = re.search(r"^(\d+) ([0-9a-f]{64})\s*$", out, re.M)
    return (int(m.group(1)), m.group(2)) if m else None


def valid_confirm_line(ln):
    p = ln.split("\t")
    return len(p) == 3 and valid_rel(p[0]) and p[1].isdigit() and re.fullmatch(r"[0-9a-fA-F]{64}", p[2]) is not None


def cmd_confirm(a):
    lines, skipped = [], []
    today = time.strftime("%Y%m%d")
    if a.lines:
        with open(a.lines, encoding="utf-8") as f:
            for i, ln in enumerate(f, 1):
                ln = ln.rstrip("\r\n")
                if not ln.strip():
                    continue
                if not valid_confirm_line(ln):
                    raise AppError(f"{a.lines} 第 {i} 行格式不对（要 相对路径<TAB>大小<TAB>sha256）", 2)
                lines.append(ln)
    for item in a.items:
        rel, sep, local = item.partition("=")
        if not valid_rel(rel):
            raise AppError(f"手机路径「{rel}」不合法（要 files/ 里的相对路径，如 timeline/20261014.jsonl）", 2)
        if not sep:
            if not a.dir:
                raise AppError(f"「{item}」没给本地文件：写 {rel}=本地路径，或加 --dir 本地根目录（本地文件 = 根目录/{rel}）", 2)
            local = os.path.join(a.dir, rel)
        if not os.path.isfile(local):
            skipped.append({"path": rel, "why": f"本地文件不存在：{local}"})
            continue
        m = re.search(r"(\d{8})\.jsonl$", rel)
        if m and m.group(1) >= today and not a.allow_today:
            skipped.append({"path": rel, "why": "今天的文件还在追加，不确认（确要加 --allow-today）"})
            continue
        lsize, lsha = sha_and_size(local)
        info = phone_file_info(rel)
        if info is None:
            skipped.append({"path": rel, "why": "手机上没有这个文件（可能已经被清理）"})
        elif info != (lsize, lsha):
            skipped.append({"path": rel, "why": f"和手机上的不一致：本地 {lsize}B/{lsha[:8]}，手机 {info[0]}B/{info[1][:8]}（手机文件可能还在追加，或拉取不完整）"})
        else:
            lines.append(f"{rel}\t{lsize}\t{lsha}")
    for s in skipped:
        say(f"[跳过] {s['path']}：{s['why']}")
    if not lines:
        print(jdump({"ok": False, "error": "没有可以确认的行", "skipped": skipped}))
        return 1
    if a.dry_run:
        for ln in lines:
            say("[dry-run] 会确认 " + ln.split("\t")[0])
        print(jdump({"ok": True, "dry_run": True, "lines": len(lines), "skipped": skipped}))
        return 0
    added = dup = 0
    for i in range(0, len(lines), CONFIRM_CHUNK):
        chunk = lines[i:i + CONFIRM_CHUNK]
        text = "\n".join(chunk) + "\n"
        obj = call("confirm", "b64:" + base64.b64encode(text.encode("utf-8")).decode("ascii"))
        if not obj.get("ok"):
            return finish(obj)
        added += obj.get("added", 0)
        dup += obj.get("duplicate", 0)
    print(jdump({"ok": True, "uploaded": len(lines), "added": added, "duplicate": dup, "skipped": skipped}))
    return 0 if not skipped else 1


# ---------- 全天录音模块（rec）：接口约定见 App 源码目录下的 RECORDING.md ----------

REC_CTL = ("status", "start", "stop", "pause", "resume")
REC_ACTIONS = REC_CTL + ("on", "off", "files", "pull", "timeline")
REC_DIR = f"{PD}/rec"
REC_NAME_RE = re.compile(r"^rec_\d{8}_\d{6}\.(m4a|aac)$")   # 设备上列出来的名字进本地路径前先过这一关
MINUTES_RE = re.compile(r"^(\d{1,5})([mh]?)$", re.I)
LS_RE = re.compile(r"^([-dl])\S*\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s+(.+?)\s*$")


def rec_minutes(tokens):
    """rec stop/pause 的保持时长：30、30m、2h → 分钟数；不给返回 None（手机用默认：stop 60、pause 10）。"""
    if not tokens:
        return None
    if len(tokens) > 1:
        raise AppError("分钟数只给一个，比如 rec pause 10、rec stop 2h", 2)
    m = MINUTES_RE.match(tokens[0].strip())
    if not m or int(m.group(1)) < 1:
        raise AppError(f"分钟数要写正整数（30、90m、2h），收到「{tokens[0]}」", 2)
    return int(m.group(1)) * (60 if m.group(2).lower() == "h" else 1)


def norm_date(tok):
    """20261015 / 2026-10-15 / today / yesterday → YYYYMMDD；不给 = 今天。"""
    if tok is None or not tok.strip() or tok.strip().lower() in ("today", "今天"):
        return time.strftime("%Y%m%d")
    d = tok.strip().lower()
    if d in ("yesterday", "昨天"):
        return time.strftime("%Y%m%d", time.localtime(time.time() - 86400))
    d = d.replace("-", "")
    if not re.fullmatch(r"\d{8}", d):
        raise AppError(f"日期要写 20261015 或 2026-10-15，收到「{tok}」", 2)
    return d


def fmt_bytes(n):
    if not isinstance(n, (int, float)):
        return "—"
    for unit, k in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= k:
            return f"{n / k:.1f}{unit}"
    return f"{int(n)}B"


def fmt_dur_ms(ms):
    if not isinstance(ms, (int, float)):
        return "—"
    s = ms / 1000
    if s < 60:
        return f"{s:.1f}s"
    h, rem = divmod(int(round(s)), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_clock(ms, millis=False):
    if not isinstance(ms, (int, float)) or ms <= 0:
        return "—"
    t = time.strftime("%H:%M:%S", time.localtime(ms / 1000))
    return f"{t}.{int(ms) % 1000:03d}" if millis else t


def rec_stem(name):
    return re.sub(r"\.(m4a|aac)$", "", name or "")


def parse_ls(text):
    """toybox `ls -l` → [{name, bytes, mtime}]（跳过目录和 total 行）。"""
    out = []
    for ln in text.splitlines():
        m = LS_RE.match(ln.strip())
        if m and m.group(1) == "-":
            out.append({"name": m.group(5), "bytes": int(m.group(2)), "mtime": f"{m.group(3)} {m.group(4)}"})
    return out


def parse_jsonl(text):
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    return out


def rec_day(date):
    """一次 adb 调用读：当天目录的 ls -l、segments.jsonl、rec/state.json、手机当前时间。返回整理好的 dict。"""
    d = f"{REC_DIR}/{date}"
    rc, out, err = adb_shell(f"ls -l {d} 2>&1; echo @@seg; cat {d}/segments.jsonl 2>/dev/null; echo @@state; cat {REC_DIR}/state.json 2>/dev/null; echo @@now; date +%s")
    if rc != 0 and "@@now" not in out:
        raise AppError(f"adb 连不上手机 {dev()}：{(err or out).strip()[:200]}", 2)
    ls_txt, _, rest = out.partition("@@seg")
    seg_txt, _, rest = rest.partition("@@state")
    st_txt, _, now_txt = rest.partition("@@now")
    exists = "No such file" not in ls_txt and "Not a directory" not in ls_txt
    state = None
    try:
        state = json.loads(st_txt) if st_txt.strip() else None
    except ValueError:
        pass
    now_ms = int(now_txt.strip()) * 1000 if now_txt.strip().isdigit() else int(time.time() * 1000)
    # 正在录的段：服务在跑、状态 recording、心跳 60 秒内
    cur = None
    if isinstance(state, dict) and state.get("service_running") and state.get("state") == "recording" and state.get("file") \
            and now_ms - (state.get("last_beat_ms") or 0) < 60_000:
        cur = rec_stem(state["file"])
    files = []
    for f in parse_ls(ls_txt):
        n = f["name"]
        kind = "m4a" if n.endswith(".m4a") else "aac" if n.endswith(".aac") else "segments" if n == "segments.jsonl" else "other"
        item = {**f, "kind": kind}
        if kind == "aac":
            item["recording_now"] = rec_stem(n) == cur
            item["residue"] = not item["recording_now"]      # 不是正在录的 .aac = 异常残留（Rec 下一轮会转成 m4a）
        files.append(item)
    files.sort(key=lambda x: x["name"])
    segs = []
    for e in parse_jsonl(seg_txt):
        segs.append({"file": e.get("file"), "start_ms": e.get("start_ms"), "end_ms": e.get("end_ms"), "dur_ms": e.get("dur_ms"), "bytes": e.get("bytes"),
                     "end_reason": e.get("end_reason"), "m4a": e.get("m4a"), "source": e.get("source")})
    m4a = [f for f in files if f["kind"] == "m4a"]
    return {"ok": True, "date": date, "dir": d, "exists": exists, "files": files, "segments": segs,
            "recording_now": cur, "rec_state": (state or {}).get("state") if isinstance(state, dict) else None,
            "totals": {"m4a_files": len(m4a), "m4a_bytes": sum(f["bytes"] for f in m4a), "residue_aac": sum(1 for f in files if f.get("residue")),
                       "segments": len(segs), "rec_ms": sum(s["dur_ms"] for s in segs if isinstance(s.get("dur_ms"), (int, float)))}}


def rec_files_text(info):
    out = [f"{info['date']}  {info['dir']}" + ("" if info["exists"] else "   （手机上没有这个目录）")]
    for f in info["files"]:
        tag = ""
        if f["kind"] == "aac":
            tag = "  [正在录]" if f["recording_now"] else "  [残留 .aac：异常，Rec 下一轮会转成 m4a；刚收尾的段转码时也会短暂出现]"
        out.append(f"  {f['name']:<30} {fmt_bytes(f['bytes']):>9}  {f['mtime'][11:]}{tag}")
    if info["segments"]:
        out.append(f"segments.jsonl：{len(info['segments'])} 段")
        for s in info["segments"]:
            out.append(f"  {fmt_clock(s.get('start_ms'), True)} → {fmt_clock(s.get('end_ms'), True)}  {fmt_dur_ms(s.get('dur_ms')):>8}  {fmt_bytes(s.get('bytes')):>9}"
                       f"  {s.get('end_reason') or '?'}{'' if s.get('m4a') else '（未转 m4a）'}  {s.get('file')}")
    t = info["totals"]
    out.append(f"合计：m4a {t['m4a_files']} 个 {fmt_bytes(t['m4a_bytes'])} · 段清单 {t['segments']} 段共 {fmt_dur_ms(t['rec_ms'])} · 残留 .aac {t['residue_aac']} 个"
               + (f" · 正在录 {info['recording_now']}" if info.get("recording_now") else f" · 录音状态 {info.get('rec_state') or '不明'}"))
    return "\n".join(out)


def cmd_rec_files(a):
    info = rec_day(norm_date(a.args[0] if a.args else None))
    print(jdump(info) if a.json else rec_files_text(info))
    return 0 if info["exists"] else 1


def adb_pull(remote, local, timeout=600):
    try:
        r = subprocess.run([ADB, "-s", dev(), "pull", remote, local], capture_output=True, timeout=timeout)
        rc, out, err = r.returncode, r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace")
    except FileNotFoundError:
        raise AppError(f"找不到 adb（{ADB}）", 2)
    except subprocess.TimeoutExpired:
        rc, out, err = 2, "", f"adb pull 超时（{timeout} 秒）：{remote}"
    if rc == 0 and os.path.exists(local):
        return rc, out, err
    pd = PC.app_files_dir().rstrip("/") + "/"
    if remote.startswith(pd):
        try:
            import phone_bridge
            if phone_bridge.has_token():
                ok, berr = phone_bridge.pull_file(remote[len(pd):], local, timeout=timeout)
                if ok:
                    return 0, "", ""
                err = f"{err}; bridge: {berr}"
        except Exception:
            pass
    if rc == 2 and "超时" in err and not out:
        raise AppError(err, 2)
    return rc, out, err


def cmd_rec_pull(a):
    date = norm_date(a.args[0] if a.args else None)
    info = rec_day(date)
    if not info["exists"]:
        raise AppError(f"手机上没有 {info['dir']}（那天没录或已被清理）", 1)
    dest = a.to or os.path.join(PC.tmp_dir(), "rec_pull", date)
    os.makedirs(dest, exist_ok=True)
    wanted, skipped = [], []
    for f in info["files"]:
        if f["kind"] == "m4a" or (f["kind"] == "aac" and f["residue"]) or f["kind"] == "segments":
            if f["kind"] != "segments" and not REC_NAME_RE.match(f["name"]):
                skipped.append({"name": f["name"], "why": "文件名不合规，不拉"})
                continue
            wanted.append(f)
        elif f["kind"] == "aac":
            skipped.append({"name": f["name"], "why": "正在录的段，还在写，不拉"})
    results, fail = [], 0
    for f in wanted:
        local = os.path.join(dest, f["name"])
        row = {"name": f["name"], "bytes": f["bytes"], "kind": f["kind"], "local": local}
        if os.path.isfile(local) and os.path.getsize(local) == f["bytes"]:
            row["status"] = "已有（大小一致，跳过）"
        else:
            rc, out, err = adb_pull(f"{info['dir']}/{f['name']}", local)
            got = os.path.getsize(local) if os.path.isfile(local) else None
            if rc != 0 or got != f["bytes"]:
                fail += 1
                row["status"] = f"失败：{(err or out).strip()[-120:] or '大小对不上'}" + ("" if got is None or got == f["bytes"] else f"（拉到 {got}B，手机上是 {f['bytes']}B，可能刚好在转码，稍后再拉）")
            else:
                row["status"] = "已拉"
        results.append(row)
    summary = {"ok": fail == 0, "date": date, "to": dest, "pulled": sum(1 for r in results if r["status"] == "已拉"), "failed": fail,
               "m4a": sum(1 for r in results if r["kind"] == "m4a"), "aac_residue": sum(1 for r in results if r["kind"] == "aac"),
               "bytes": sum(r["bytes"] for r in results if r["kind"] != "segments"), "files": results, "skipped": skipped}
    if a.json:
        print(jdump(summary))
    else:
        print(f"{date} → {dest}（手机上的文件不动）")
        for r in results:
            print(f"  {r['name']:<30} {fmt_bytes(r['bytes']):>9}  {r['status']}" + ("  [残留 .aac]" if r["kind"] == "aac" else ""))
        for s in skipped:
            print(f"  [跳过] {s['name']}：{s['why']}")
        print(f"共 {len(results)} 个文件（m4a {summary['m4a']} 个，残留 aac {summary['aac_residue']} 个，音频合计 {fmt_bytes(summary['bytes'])}），失败 {fail}")
    return 0 if fail == 0 else 1


def rec_timeline_rows(date):
    """手机上 timeline/<日期>.jsonl 里 source=rec 的行（先在手机上 grep 缩小，再在本地按 source 精确过滤）。"""
    rc, out, err = adb_shell(f"grep -F '\"rec\"' {PD}/timeline/{date}.jsonl 2>&1", timeout=60)
    if "No such file" in out:
        raise AppError(f"手机上没有 timeline/{date}.jsonl", 1)
    if rc not in (0, 1) and not out.strip():
        raise AppError(f"adb 连不上手机 {dev()}：{err.strip()[:200]}", 2)
    rows = [e for e in parse_jsonl(out) if e.get("source") == "rec"]
    rows.sort(key=lambda e: e.get("ts") or 0)
    return rows


def cmd_rec_timeline(a):
    date = norm_date(a.args[0] if a.args else None)
    rows = rec_timeline_rows(date)
    if a.json:
        print(jdump({"ok": True, "date": date, "count": len(rows), "lines": rows}))
        return 0
    for e in rows:
        print(f"{fmt_clock(e.get('ts'), True)} {e.get('kind', '?')} {json.dumps(e.get('data', {}), ensure_ascii=False, separators=(',', ':'))}")
    if not rows:
        say(f"{date} 的时间轴里没有 source=rec 的行")
    return 0


def cmd_rec(a):
    act = a.action
    if act in REC_CTL:
        minutes = rec_minutes(a.args)
        if minutes is not None and act not in ("stop", "pause"):
            raise AppError(f"{act} 不带分钟数（只有 stop/pause 可以指定保持多久）", 2)
        arg = {"cmd": act}
        if minutes is not None:
            arg["minutes"] = minutes
        return finish(call("rec", json.dumps(arg, separators=(",", ":"))))
    if act in ("on", "off"):
        return finish(call("module", f"rec:{act}"))
    if act == "files":
        return cmd_rec_files(a)
    if act == "pull":
        return cmd_rec_pull(a)
    if act == "timeline":
        return cmd_rec_timeline(a)
    raise AppError(f"rec 不认识「{act}」，可用：{' '.join(REC_ACTIONS)}", 2)


# ---------- 本地自测（假回包，不碰真手机）----------

SAMPLE_REPORT = {
    "t": 1792050000000, "iso": "2026-10-15T15:40:00.000+08:00", "version": "0.2", "light": "yellow", "light_reason": "眼镜已 50 分钟没连上：扫描中没找到",
    "problems": [{"id": "glasses_down", "level": "yellow", "module": "glasses", "text": "眼镜已 50 分钟没连上：扫描中没找到", "fix_app": None, "fix_adb": None, "hint": "确认眼镜开机"}],
    "glasses": {"link_state": "no_scan", "link_text": "扫描中没找到", "battery": 91, "charging": False, "battery_text": "上次读到 91%，14:31", "rssi": None, "firmware": None,
                "mode_text": "公司，约每 15 分钟拍一张", "last_shot": None, "shots_today": 12, "pending": 3, "last_transfer": 1792047112491, "next_wake": 1792050913689, "recording": None},
    "phone": {"battery": 70, "charging": False, "free_gb": 98.3, "free_low": False, "network": "家里Wi-Fi", "tailscale": None, "home": False},
    "records": {"recorder": {"state": "录音中", "evidence": "x"}, "location": {"last_ts": None, "acc": None, "age_s": None, "gpslogger": "alive"},
                "notif": {"alive": True, "today": 120, "last_ts": None}},
    "sync": {"last_pull_ms": None, "backlog_files": 12, "backlog_mb": 34.5, "oldest_days": 5, "delete_date": "10-16"},
    "modules": [{"name": "care", "label": "看护", "on": True, "running": True}, {"name": "loc", "label": "定位", "on": True, "running": False}],
    "power": {},
}


class _FakeCtl:
    GRANT_A = f"pm grant {PKG} android.permission.BLUETOOTH_SCAN"
    GRANT_B = f"pm grant {PKG} android.permission.BLUETOOTH_CONNECT"

    def __init__(self, grant_works=True):
        self.perm = False
        self.alarm = False
        self.grant_works = grant_works
        self.calls, self.shell, self.uploaded = [], [], []
        self.pfiles = {}

    def problems(self):
        ps = []
        if not self.perm:
            ps.append({"id": "perm_bluetooth_scan", "level": "red", "module": "glasses", "text": "蓝牙扫描权限被收了", "fix_app": None, "fix_adb": self.GRANT_A})
            ps.append({"id": "perm_bluetooth_connect", "level": "red", "module": "glasses", "text": "蓝牙连接权限被收了", "fix_app": None, "fix_adb": self.GRANT_B})
            ps.append({"id": "dup", "level": "yellow", "module": "glasses", "text": "同一条命令的第二个问题", "fix_app": None, "fix_adb": self.GRANT_A})
        if not self.alarm:
            ps.append({"id": "alarm_chain", "level": "yellow", "module": "glasses", "text": "后台服务 8 分钟没醒来了", "fix_app": "reschedule_alarm", "fix_adb": None})
        return ps

    def call(self, method, arg=None, timeout=45):
        self.calls.append((method, arg))
        if method == "ping":
            return {"ok": True, "t": 1}
        if method == "selftest":
            ps = self.problems()
            red = sum(1 for p in ps if p["level"] == "red")
            return {"ok": True, "healthy": not ps, "light": "red" if red else ("yellow" if ps else "green"), "light_reason": ps[0]["text"] if ps else "正常",
                    "red": red, "yellow": len(ps) - red, "problems": ps, "checks": [{"id": "x", "ok": True, "text": "x"}], "unchecked": [{"id": "miui", "text": "自启动查不了"}], "iso": "t"}
        if method == "fix":
            ran = []
            if not self.alarm:
                self.alarm = True
                ran.append({"ok": True, "id": "reschedule_alarm", "note": "已发 Tick 广播"})
            return {"ok": True, "ran": ran, "need_adb": [], "note": "ok"}
        if method == "report":
            return {"ok": True, "report": SAMPLE_REPORT}
        if method == "confirm":
            text = base64.b64decode(arg[4:]).decode("utf-8")
            lines = [l for l in text.split("\n") if l]
            self.uploaded.append(lines)
            return {"ok": True, "added": len(lines), "duplicate": 0}
        if method == "find_glasses":
            return {"ok": False, "error": "眼镜协议里没发现响铃/亮灯指令，暂不支持"}
        return {"ok": True, "method": method, "arg": arg}

    def sh(self, cmd, timeout=60):
        self.shell.append(cmd)
        if cmd.startswith("pm grant"):
            if self.grant_works:
                self.perm = True
                return 0, "", ""
            return 1, "", "Exception occurred while executing 'grant':\nSecurityException"
        m = re.search(r"\[ -f (\S+) \]", cmd)
        if m:
            data = self.pfiles.get(m.group(1))
            if data is None:
                return 1, "", ""
            return 0, f"{len(data)} {hashlib.sha256(data).hexdigest()}\n", ""
        return 0, "", ""


def local_selftest():
    import contextlib
    import io
    import tempfile
    fails = []

    def check(ok, msg):
        print(("  ok: " if ok else "  FAIL: ") + msg)
        if not ok:
            fails.append(msg)

    g = globals()
    saved = {k: g[k] for k in ("call", "adb_shell", "adb_pull", "dev")}
    saved_sleep = time.sleep

    def run(argv):
        so, se = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
            code = main(argv)
        return code, so.getvalue(), se.getvalue()

    try:
        time.sleep = lambda x: None
        g["dev"] = lambda: "FAKE:5555"

        print("== 1. 回包解析")
        payload = {"ok": True, "msg": "中文 and \"quotes\"", "n": [1, 2, 3]}
        b64 = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode()
        check(parse_result(f"Result: Bundle[{{b64={b64}, ok=true}}]") == payload, "b64 在前")
        check(parse_result(f"Result: Bundle[{{ok=true, b64={b64}}}]") == payload, "b64 在后")
        check(parse_result("Result: Bundle[{b64=" + b64[:20] + "\n" + b64[20:] + ", ok=true}]") == payload, "被换行截断也能拼回")
        try:
            parse_result("Result: null")
            check(False, "Result: null 应报没有 Ctl")
        except AppError as e:
            check(e.code == 2 and e.msg == NO_CTL_HINT, "Result: null → 没有 Ctl 的提示")

        print("== 2. selftest")
        f = _FakeCtl()
        g["call"] = f.call
        g["adb_shell"] = f.sh
        code, out, err = run(["selftest"])
        o = json.loads(out)
        check(code == 1 and o["red"] == 2 and o["yellow"] == 2 and len(o["problems"]) == 4 and "checks" not in o, "有红色问题 → 退出码 1，JSON 带 problems，默认不带 checks")
        code, out, err = run(["selftest", "--all"])
        check("checks" in json.loads(out), "--all 带 checks")
        code, out, err = run(["selftest", "--text"])
        check(code == 1 and "[红] perm_bluetooth_scan" in out and "adb: pm grant" in out and "自启动查不了" in out, "--text 一行一个问题，带修法和 unchecked")
        f.perm = True
        f.alarm = True
        code, out, err = run(["selftest"])
        check(code == 0 and json.loads(out)["healthy"] is True, "没问题 → 退出码 0")

        print("== 3. fix --dry-run")
        f = _FakeCtl()
        g["call"] = f.call
        g["adb_shell"] = f.sh
        code, out, err = run(["fix", "--dry-run"])
        o = json.loads(out)
        check(code == 0 and f.shell == [] and [c[0] for c in f.calls] == ["selftest"], f"只自检，不执行任何命令；调用={[c[0] for c in f.calls]}")
        adb_lines = [l for l in err.splitlines() if l.startswith("[adb]")]
        check(len(adb_lines) == 2 and f.GRANT_A in adb_lines[0] and f.GRANT_B in adb_lines[1] and "reschedule_alarm" in err, "打印了要执行的命令（重复的只列一次）和 App 内修复项")
        check(o["dry_run"] is True and len(o["adb"]) == 2 and o["adb"][0]["ran"] is False and o["app"]["planned"] == ["reschedule_alarm"], "JSON 明细")

        print("== 4. fix 真跑（假手机）")
        f = _FakeCtl()
        g["call"] = f.call
        g["adb_shell"] = f.sh
        code, out, err = run(["fix"])
        o = json.loads(out)
        check(f.shell == [f.GRANT_A, f.GRANT_B], f"adb 命令去重并按顺序执行：{f.shell}")
        order = [c[0] for c in f.calls]
        check(order == ["selftest", "ping", "fix", "ping", "selftest"], f"顺序 selftest → adb → fix → selftest：{order}")
        check(code == 0 and o["before"]["red"] == 2 and o["before"]["yellow"] == 2 and o["after"]["red"] == 0 and o["after"]["yellow"] == 0, "修前修后问题数")
        check("修前 红 2 黄 2  →  修后 红 0 黄 0" in err and f"adb -s FAKE:5555 shell {shlex.quote(f.GRANT_A)}" in err, "stderr 有先打印的命令和修前/修后总结")
        check(o["adb"][0]["ok"] is True and o["app"]["ran"][0]["id"] == "reschedule_alarm", "JSON 明细里有 adb 结果和 App 修复结果")

        f = _FakeCtl(grant_works=False)
        g["call"] = f.call
        g["adb_shell"] = f.sh
        code, out, err = run(["fix"])
        o = json.loads(out)
        check(code == 1 and o["adb"][0]["ok"] is False and o["after"]["red"] == 2 and "失败" in err, "adb 命令失败 → 修后仍有红色 → 退出码 1")

        f = _FakeCtl()
        f.perm = f.alarm = True
        g["call"] = f.call
        g["adb_shell"] = f.sh
        code, out, err = run(["fix"])
        check(code == 0 and f.shell == [] and "没有问题" in err, "没问题时什么都不执行")

        print("== 5. report --text / 空数据不崩")
        f = _FakeCtl()
        g["call"] = f.call
        code, out, err = run(["report", "--text"])
        check(code == 0 and "黄灯" in out and "上次读到 91%，14:31" in out and "积压 12 个/34.5 MB" in out and "10-16 起会清理" in out and "Tailscale 不明" in out and "定位开(没运行)" in out and "问题：" in out, "几行摘要")
        code, out, err = run(["report"])
        check(json.loads(out)["light"] == "yellow", "默认输出 JSON")
        check(report_text({}) != "", "空报告也能出文字")

        print("== 6. pause / reset / files / find")
        f = _FakeCtl()
        g["call"] = f.call
        code, out, err = run(["pause", "90m"])
        check(code == 0 and f.calls[-1] == ("pause", "90m"), "pause 90m")
        code, out, err = run(["pause", "today"])
        check(f.calls[-1] == ("pause", "today"), "pause today")
        code, out, err = run(["pause"])
        check(f.calls[-1] == ("pause", None), "pause 不带参数 = 看现状")
        n = len(f.calls)
        code, out, err = run(["pause", "明天吧"])
        check(code == 2 and len(f.calls) == n, "pause 参数不合法 → 退出码 2，不发给手机")
        code, out, err = run(["reset", "move_sec", "mod_loc_cfg.interval_sec"])
        check(code == 0 and f.calls[-1] == ("config_reset", "move_sec mod_loc_cfg.interval_sec"), "reset 多个键，含带点的子参数")
        n = len(f.calls)
        code, out, err = run(["reset", "a;rm -rf"])
        check(code == 2 and len(f.calls) == n, "reset 键名不合法 → 不发给手机")
        code, out, err = run(["files", "timeline"])
        check(f.calls[-1] == ("files", "timeline"), "files 子目录")
        code, out, err = run(["files"])
        check(f.calls[-1] == ("files", None), "files 不带参数")
        code, out, err = run(["find"])
        check(code == 1 and "暂不支持" in out, "find → 不支持，退出码 1")
        code, out, err = run(["restart"])
        check(f.calls[-1] == ("restart", None) and code == 0, "restart")
        code, out, err = run(["synctime"])
        check(f.calls[-1] == ("sync_time", None), "synctime")

        print("== 7. confirm")
        with tempfile.TemporaryDirectory() as t:
            f = _FakeCtl()
            g["call"] = f.call
            g["adb_shell"] = f.sh
            yday = time.strftime("%Y%m%d", time.localtime(time.time() - 86400))
            today = time.strftime("%Y%m%d")
            data = b'{"ts":1}\n{"ts":2}\n'
            os.makedirs(os.path.join(t, "timeline"))
            for name, content in ((f"{yday}.jsonl", data), (f"{today}.jsonl", b"x\n"), ("20200101.jsonl", b"local-different\n"), ("20200102.jsonl", b"gone\n")):
                with open(os.path.join(t, "timeline", name), "wb") as fh:
                    fh.write(content)
            f.pfiles[f"timeline/{yday}.jsonl"] = data
            f.pfiles[f"timeline/{today}.jsonl"] = b"x\n"
            f.pfiles["timeline/20200101.jsonl"] = b"phone-different\n"
            code, out, err = run(["confirm", "--dir", t, f"timeline/{yday}.jsonl", f"timeline/{today}.jsonl", "timeline/20200101.jsonl", "timeline/20200102.jsonl"])
            o = json.loads(out)
            check(len(f.uploaded) == 1 and f.uploaded[0] == [f"timeline/{yday}.jsonl\t{len(data)}\t{hashlib.sha256(data).hexdigest()}"], f"只上传一致的那一行：{f.uploaded}")
            whys = " ".join(x["why"] for x in o["skipped"])
            check(code == 1 and len(o["skipped"]) == 3 and "今天的文件" in whys and "和手机上的不一致" in whys and "手机上没有" in whys, "今天的、不一致的、手机上没有的都跳过并说明原因；有跳过退出码 1")
            check(any(f"cd {PD}" in c for c in f.shell), "用 adb shell 取了手机上的大小和 sha256")
            f.uploaded.clear()
            code, out, err = run(["confirm", "--dry-run", "--dir", t, f"timeline/{yday}.jsonl"])
            check(code == 0 and f.uploaded == [] and json.loads(out)["dry_run"] is True, "--dry-run 不上传")
            f.uploaded.clear()
            alt = os.path.join(t, "elsewhere.jsonl")
            with open(alt, "wb") as fh:
                fh.write(data)
            code, out, err = run(["confirm", f"timeline/{yday}.jsonl={alt}"])
            check(code == 0 and len(f.uploaded) == 1, "路径=本地文件 的写法")
            code, out, err = run(["confirm", f"timeline/{yday}.jsonl"])
            check(code == 2, "没给本地文件也没给 --dir → 退出码 2")
            code, out, err = run(["confirm", "../etc/passwd=" + alt])
            check(code == 2, "路径含 .. → 退出码 2")
            # --lines：650 行按 300 一批
            lf = os.path.join(t, "lines.txt")
            with open(lf, "w", encoding="utf-8") as fh:
                for i in range(650):
                    fh.write(f"timeline/2020{i:04d}.jsonl\t{i}\t{hashlib.sha256(str(i).encode()).hexdigest()}\n")
            f.uploaded.clear()
            code, out, err = run(["confirm", "--lines", lf])
            check(code == 0 and [len(x) for x in f.uploaded] == [300, 300, 50] and json.loads(out)["uploaded"] == 650, f"650 行分 3 批上传：{[len(x) for x in f.uploaded]}")
            with open(lf, "w", encoding="utf-8") as fh:
                fh.write("timeline/x.jsonl\tabc\tzzz\n")
            code, out, err = run(["confirm", "--lines", lf])
            check(code == 2, "--lines 格式不对 → 退出码 2")

        print("== 8. rec（假手机）")
        f = _FakeCtl()
        g["call"] = f.call
        for argv, want in ((["rec", "status"], '{"cmd":"status"}'), (["rec", "start"], '{"cmd":"start"}'), (["rec", "resume"], '{"cmd":"resume"}'),
                           (["rec", "pause", "10"], '{"cmd":"pause","minutes":10}'), (["rec", "stop", "2h"], '{"cmd":"stop","minutes":120}'),
                           (["rec", "stop", "45m"], '{"cmd":"stop","minutes":45}')):
            code, out, err = run(argv)
            check(code == 0 and f.calls[-1] == ("rec", want), f"{' '.join(argv)} → Ctl rec {want}")
        n = len(f.calls)
        for argv in (["rec", "resume", "5"], ["rec", "stop", "0"], ["rec", "pause", "abc"], ["rec", "pause", "1", "2"]):
            code, out, err = run(argv)
            check(code == 2 and len(f.calls) == n, f"{' '.join(argv)} → 参数不合法，退出码 2，不发给手机")
        code, out, err = run(["rec", "on"])
        check(code == 0 and f.calls[-1] == ("module", "rec:on"), "rec on → module rec:on")
        code, out, err = run(["rec", "off"])
        check(f.calls[-1] == ("module", "rec:off"), "rec off → module rec:off")
        code, out, err = run(["module", "rec", "on"])
        check(f.calls[-1] == ("module", "rec:on"), "module rec on 也认")

        now_s = int(time.time())
        date = time.strftime("%Y%m%d")
        seg1 = {"file": f"rec_{date}_120000.m4a", "start_ms": 1792054800000, "end_ms": 1792056600000, "dur_ms": 1800000, "bytes": 1234567, "end_reason": "rotate", "m4a": True}
        seg2 = {"file": f"rec_{date}_123000.m4a", "start_ms": 1792056600000, "end_ms": 1792057200123, "dur_ms": 600123, "bytes": 99999, "end_reason": "lost", "m4a": False}
        fake_state = {"service_running": True, "state": "recording", "file": f"rec_{date}_130000.m4a", "last_beat_ms": now_s * 1000 - 5000}
        listing = (f"total 44\n-rw-rw---- 1 u0_a265 ext_data_rw 1234567 2026-10-15 12:30 rec_{date}_120000.m4a\n"
                   f"-rw-rw---- 1 u0_a265 ext_data_rw   99999 2026-10-15 13:00 rec_{date}_123000.aac\n"
                   f"-rw-rw---- 1 u0_a265 ext_data_rw    5555 2026-10-15 13:01 rec_{date}_130000.aac\n"
                   "-rw-rw---- 1 u0_a265 ext_data_rw     400 2026-10-15 13:00 segments.jsonl\n"
                   "drwxrws--- 2 u0_a265 ext_data_rw    3452 2026-10-15 13:00 junk\n")
        shell_log, pulled = [], []

        def fake_sh(cmd, timeout=60):
            shell_log.append(cmd)
            if cmd.startswith("ls -l"):
                if "/20200101" in cmd:
                    return 0, "ls: /x/20200101: No such file or directory\n@@seg\n@@state\n@@now\n" + str(now_s) + "\n", ""
                return 0, (listing + "@@seg\n" + json.dumps(seg1) + "\n" + json.dumps(seg2) + "\nnot json\n@@state\n" + json.dumps(fake_state) + f"\n@@now\n{now_s}\n"), ""
            if cmd.startswith("grep -F"):
                if "/20200101" in cmd:
                    return 2, "grep: x: No such file or directory\n", ""
                rows = [{"ts": 1792054800000, "source": "rec", "kind": "rec_start", "data": {"file": seg1["file"], "offset_ms": 0}},
                        {"ts": 1792054000000, "source": "glasses", "kind": "x_rec", "data": {"note": "\"rec\""}},
                        {"ts": 1792056600000, "source": "rec", "kind": "rec_file_switch", "data": {"from": seg1["file"], "file": seg2["file"]}}]
                return 0, "\n".join(json.dumps(r) for r in rows[::-1]) + "\n", ""
            return 0, "", ""

        def fake_pull(remote, local, timeout=600):
            pulled.append(remote)
            size = {"m4a": 1234567, "aac": 99999, "segments.jsonl": 400}[("segments.jsonl" if remote.endswith("segments.jsonl") else remote[-3:])]
            with open(local, "wb") as fh:
                fh.write(b"x" * size)
            return 0, "1 file pulled", ""

        g["adb_shell"] = fake_sh
        g["adb_pull"] = fake_pull
        code, out, err = run(["rec", "files"])
        check(code == 0 and "[残留 .aac" in out and "[正在录]" in out and "1.2MB" in out and "junk" not in out, "rec files：残留 aac 和正在录的段分开标，目录不列")
        check("00:10:00" not in out and "10:00" in out and "30:00" in out and "（未转 m4a）" in out and "lost" in out, "rec files：segments.jsonl 每段时长和 end_reason，坏行跳过")
        code, out, err = run(["rec", "files", "--json"])
        o = json.loads(out)
        check(o["totals"]["m4a_files"] == 1 and o["totals"]["residue_aac"] == 1 and o["recording_now"] == f"rec_{date}_130000" and o["totals"]["segments"] == 2
              and o["totals"]["rec_ms"] == 2400123, f"rec files --json 合计：{o['totals']}")
        residue = [x["name"] for x in o["files"] if x.get("residue")]
        check(residue == [f"rec_{date}_123000.aac"], f"残留判定：{residue}")
        code, out, err = run(["rec", "files", "20200101"])
        check(code == 1 and "手机上没有这个目录" in out, "没有的日期 → 退出码 1")
        code, out, err = run(["rec", "files", "2026-10-15"])
        check(any("/rec/20261015" in c for c in shell_log), "日期 2026-10-15 规范成 20261015")
        code, out, err = run(["rec", "files", "10月15"])
        check(code == 2, "日期写错 → 退出码 2")

        with tempfile.TemporaryDirectory() as t:
            dest = os.path.join(t, "out")
            code, out, err = run(["rec", "pull", "--to", dest])
            names = sorted(os.listdir(dest))
            check(code == 0 and names == [f"rec_{date}_120000.m4a", f"rec_{date}_123000.aac", "segments.jsonl"], f"rec pull：m4a + 残留 aac + segments.jsonl，不拉正在录的段：{names}")
            check(len(pulled) == 3 and not any("rm " in c or "rm -" in c for c in shell_log), "只 pull，没有任何删除命令")
            check("[跳过] " + f"rec_{date}_130000.aac" in out and "正在录的段" in out, "正在录的段列为跳过并说明原因")
            pulled.clear()
            code, out, err = run(["rec", "pull", "--to", dest, "--json"])
            o = json.loads(out)
            check(code == 0 and pulled == [] and all("已有" in r["status"] for r in o["files"]), "再拉一次：大小一致的不重复拉")
            g["adb_pull"] = lambda remote, local, timeout=600: (1, "", "adb: error: failed to copy")
            os.remove(os.path.join(dest, "segments.jsonl"))
            code, out, err = run(["rec", "pull", "--to", dest])
            check(code == 1 and "失败" in out, "pull 失败 → 退出码 1")
            g["adb_pull"] = fake_pull
        code, out, err = run(["rec", "pull", "20200101"])
        check(code == 1, "pull 没有的日期 → 退出码 1")

        code, out, err = run(["rec", "timeline"])
        lines = out.strip().splitlines()
        check(code == 0 and len(lines) == 2 and lines[0].split()[1] == "rec_start" and lines[1].split()[1] == "rec_file_switch" and "glasses" not in out, f"rec timeline：只留 source=rec，按时间排：{lines}")
        check(re.match(r"^\d\d:\d\d:\d\d\.\d{3} rec_start \{", lines[0]) is not None, "格式 HH:MM:SS.mmm kind data")
        code, out, err = run(["rec", "timeline", "--json"])
        check(json.loads(out)["count"] == 2, "rec timeline --json")
        code, out, err = run(["rec", "timeline", "20200101"])
        check(code == 1, "timeline 没有文件 → 退出码 1")

        print("== 9. 手机报错的退出码")
        saved_call = g["call"]
        g["call"] = lambda m, a=None, timeout=45: {"ok": False, "error": "boom"}
        code, out, err = run(["selftest"])
        check(code == 1 and "boom" in err, "selftest 手机返回 ok:false → 退出码 1")
        code, out, err = run(["fix"])
        check(code == 1, "fix 同理")
        g["call"] = saved_call
    finally:
        g.update(saved)
        time.sleep = saved_sleep
    print(f"\n自测完成，失败 {len(fails)}")
    return 1 if fails else 0


def cmd_bridge(a):
    import phone_bridge
    if a.action == "pair":
        ep = phone_bridge.pair(dev(), port=a.port)
        print(jdump({"ok": True, "paired": True, "host": ep["host"], "port": ep["port"], "ping": ep["ping"]}))
        return 0
    res = phone_bridge.resolve()
    print(jdump(res))
    return 0 if res.get("ok") else 1


def build_parser():
    p = argparse.ArgumentParser(prog="app.py", description=__doc__.split("\n")[0],
                                epilog="详细用法见文件顶部说明。设备：环境变量 PHONE_ID（设备清单里的 key，缺省 main）。")
    sub = p.add_subparsers(dest="cmd", metavar="命令")
    sub.required = True

    sub.add_parser("status", help="总状态").set_defaults(fn=cmd_status)
    sub.add_parser("health", help="模块健康与服务醒来情况").set_defaults(fn=cmd_health)
    s = sub.add_parser("get", help="看配置")
    s.add_argument("key", nargs="?")
    s.set_defaults(fn=cmd_get)
    s = sub.add_parser("set", help="改配置：键 值 [键 值…] 或 键=值")
    s.add_argument("tokens", nargs="+")
    s.set_defaults(fn=cmd_set)
    s = sub.add_parser("module", help="模块开关")
    s.add_argument("name", nargs="?")
    s.add_argument("state", nargs="?")
    s.set_defaults(fn=cmd_module)
    sub.add_parser("shoot", help="立即拍一张").set_defaults(fn=cmd_shoot)
    sub.add_parser("sync", help="立即传一次").set_defaults(fn=cmd_sync)
    s = sub.add_parser("glass", help="眼镜原有功能：录像/录音（默认全关）")
    s.add_argument("what", choices=["video_start", "video_stop", "audio_start", "audio_stop"])
    s.set_defaults(fn=cmd_glass)
    s = sub.add_parser("log", help="手机日志尾部")
    s.add_argument("n", nargs="?", type=int, default=200)
    s.add_argument("--json", action="store_true", help="输出 JSON 而不是纯文本")
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("timeline", help="时间轴尾部：[日期] [N]")
    s.add_argument("args", nargs="*")
    s.add_argument("--text", action="store_true", help="每条一行的纯文本")
    s.set_defaults(fn=cmd_timeline)
    sub.add_parser("ping", help="连通性检查").set_defaults(fn=cmd_ping)
    s = sub.add_parser("report", help="状态报告（首页同一份数据）")
    s.add_argument("--text", action="store_true", help="给人看的几行")
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser("selftest", help="自检；退出码 1 = 有红色问题")
    s.add_argument("--text", action="store_true", help="每个问题一行")
    s.add_argument("--all", action="store_true", help="JSON 里附上全部检查项")
    s.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("fix", help="自检 → adb 修 → App 内修 → 再自检")
    s.add_argument("--dry-run", action="store_true", help="只打印计划，不执行")
    s.add_argument("--wait", type=int, default=8, help="App 内修复后等多少秒再自检（默认 8）")
    s.set_defaults(fn=cmd_fix)
    sub.add_parser("version", help="版本与支持的方法").set_defaults(fn=cmd_version)
    s = sub.add_parser("power", help="耗电记录：[天数] [--text]")
    s.add_argument("days", nargs="?", type=int)
    s.add_argument("--text", action="store_true")
    s.set_defaults(fn=cmd_power)
    s = sub.add_parser("files", help="列 files/ 下的文件")
    s.add_argument("sub", nargs="?", help="子目录，比如 timeline")
    s.set_defaults(fn=cmd_files)
    sub.add_parser("restart", help="重启手机上的后台服务").set_defaults(fn=cmd_restart)
    s = sub.add_parser("pause", help="暂停拍照：分钟数|today|0")
    s.add_argument("arg", nargs="?")
    s.set_defaults(fn=cmd_pause)
    s = sub.add_parser("reset", help="配置键恢复默认")
    s.add_argument("keys", nargs="+")
    s.set_defaults(fn=cmd_reset)
    s = sub.add_parser("confirm", help="本地文件校验一致后上传确认行")
    s.add_argument("items", nargs="*", help="手机相对路径[=本地文件]")
    s.add_argument("--dir", help="本地根目录：本地文件 = 根目录/手机相对路径")
    s.add_argument("--lines", help="直接上传这个文本文件里现成的确认行（每行 路径<TAB>大小<TAB>sha256，只校验格式）")
    s.add_argument("--allow-today", action="store_true", help="允许确认今天的文件")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_confirm)
    s = sub.add_parser("rec", help="全天录音：status|start|stop|pause|resume [分钟] / on|off / files|pull|timeline [日期]")
    s.add_argument("action", choices=REC_ACTIONS)
    s.add_argument("args", nargs="*", help="stop/pause 的分钟数，或 files/pull/timeline 的日期（20261015、2026-10-15、yesterday）")
    s.add_argument("--to", help="rec pull 的本地目录（默认 <临时目录>/rec_pull/<日期>/）")
    s.add_argument("--json", action="store_true", help="files/pull/timeline 输出 JSON 而不是文本")
    s.set_defaults(fn=cmd_rec)
    sub.add_parser("synctime", help="让眼镜校时").set_defaults(fn=cmd_synctime)
    sub.add_parser("battery", help="让眼镜读电量").set_defaults(fn=cmd_battery)
    sub.add_parser("find", help="找眼镜（暂不支持）").set_defaults(fn=cmd_find)
    s = sub.add_parser("install", help="装最新 apk")
    s.add_argument("--build", action="store_true", help="先编译")
    s.set_defaults(fn=cmd_install)
    s = sub.add_parser("update", help="手机上的 Daily Pilot 比 apk 旧就更新（退出码 0 装好/本来就新，10 等主人点一下，其他失败）")
    s.add_argument("--apk", required=True, help="新版 apk 路径（版本号从 apk 里读，读不了按文件名 rizhi-recorder-<版本>.apk）")
    s.add_argument("--wait", type=int, default=UPDATE_WAIT, help=f"最多等几秒读回已装版本（缺省 {UPDATE_WAIT}）")
    s.add_argument("--dry-run", action="store_true", help="只比版本、说会怎么做，不动手机")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("bridge", help="免 ADB 无线桥接：pair 配对 / status 检查状态")
    s.add_argument("action", choices=["pair", "status"])
    s.add_argument("--port", type=int, default=18765)
    s.set_defaults(fn=cmd_bridge)
    return p


def main(argv=None):
    if "--selftest" in (sys.argv[1:] if argv is None else argv):
        return local_selftest()
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except AppError as e:
        print(jdump(e.obj if e.obj else {"ok": False, "error": e.msg}))
        print(f"[失败] {e.msg}", file=sys.stderr)
        return e.code
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    if not {"--selftest", "-h", "--help"} & set(sys.argv[1:]):     # 自测（假回包）和帮助不碰手机，没配手机也照常能跑
        PC.need_phone("app")
    sys.exit(main())
