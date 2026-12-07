"""phone_conf / imgtools / build_swift / 连接顺序 / 通知 / 没配手机冒烟 的离线测试（不连手机、不发消息、不调接口）：python3 scripts/test_phone_conf.py
全部用桩：假的设备清单模块、假的 adb 调用、临时 HOME 和数据目录。有一项不对退出码 1。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="test_phone_conf_")
# 临时 HOME 和数据目录：不读、不写作者的真实配置和数据
os.environ["HOME"] = os.path.join(TMP, "home")
os.environ["USERPROFILE"] = os.environ["HOME"]
os.makedirs(os.environ["HOME"])
os.environ["PR_LEGACY"] = "0"
os.environ["PR__PATHS__DATA_ROOT"] = os.path.join(TMP, "data")
os.environ["PR__PATHS__STATE_DIR"] = os.path.join(TMP, "state")
os.environ.pop("PR_CONFIG", None)
os.environ["PR__TOOLS__ADB"] = os.path.join(TMP, "no-such-adb")
os.environ.pop("WX_USER", None)
sys.path.insert(0, HERE)
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402
import imgtools  # noqa: E402
import build_swift  # noqa: E402

bad = 0


def check(name, cond, detail=""):
    global bad
    if not cond:
        bad += 1
        print(f"✗ {name} {detail}")


def with_cfg(env, fn):
    """临时改配置（环境变量覆盖层）后跑 fn，再还原；prconfig 读一次缓存，所以前后都要 reload。"""
    old = {k: os.environ.get(k) for k in env}
    try:
        for k, v in env.items():
            os.environ[k] = v
        prconfig.reload()
        return fn()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        prconfig.reload()


def quiet(fn, *a, **k):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            r = fn(*a, **k)
        except SystemExit as e:
            r = ("exit", e.code)
    return r, out.getvalue() + err.getvalue()


# ---------- 1. App 约定：缺省值和覆盖 ----------
prconfig.reload()
check("包名缺省 app.dailypilot.companion", PC.app_package() == "app.dailypilot.companion", PC.app_package())
check("authority 缺省 = 包名 + .ctl", PC.app_authority() == "app.dailypilot.companion.ctl", PC.app_authority())
check("手机上文件目录缺省", PC.app_files_dir() == "/sdcard/Android/data/app.dailypilot.companion/files", PC.app_files_dir())
check("拉起广播 action = 包名 + .RELAUNCH", PC.app_action("RELAUNCH") == "app.dailypilot.companion.RELAUNCH", PC.app_action("RELAUNCH"))
check("日志文件名缺省 glasscam.log（App 沿用旧名）", PC.app_log_name() == "glasscam.log")
check("App 源码目录缺省是 Daily Pilot 的伴侣 App（绝对路径）", os.path.isabs(PC.app_source_dir()) and PC.app_source_dir().replace("\\", "/").endswith("apps/android-companion"), PC.app_source_dir())
o = lambda: (PC.app_package(), PC.app_authority(), PC.app_files_dir(), PC.app_action("Tick"))
check("包名改配置后，authority、目录、action 跟着变", with_cfg({"PR__PHONE__APP_PACKAGE": "com.example.rec"}, o) ==
      ("com.example.rec", "com.example.rec.ctl", "/sdcard/Android/data/com.example.rec/files", "com.example.rec.Tick"), with_cfg({"PR__PHONE__APP_PACKAGE": "com.example.rec"}, o))
check("authority、目录可单独覆盖", with_cfg({"PR__PHONE__APP_AUTHORITY": "x.ctl", "PR__PHONE__APP_FILES_DIR": "/sdcard/x"}, lambda: (PC.app_authority(), PC.app_files_dir())) == ("x.ctl", "/sdcard/x"))

# ---------- 2. 设备清单：用假的 devices 模块，不读 devices.json ----------
_real_devices = sys.modules.get("devices")
fake = types.ModuleType("devices")
FAKE_DEVS = {"main": {"label": "Phone-A", "usb": "SERIAL01", "lan": "192.0.2.10:37123", "ts_ip": "198.51.100.7", "size": [1080, 2400], "suffix": "_main"}}
fake.all_devices = lambda: dict(FAKE_DEVS)
fake.key = lambda: "main"


def _cur():
    c = dict(FAKE_DEVS["main"])
    c["key"] = "main"
    c["remote"] = c["ts_ip"] + ":5555"
    return c


fake.cur = _cur
sys.modules["devices"] = fake
d = PC.device()
check("device()：补齐字段、configured=True", d["configured"] is True and d["label"] == "Phone-A" and d["usb"] == "SERIAL01", d)
check("设备清单里 suffix 写成空串就保持空串（不补成 _key）", PC.device()["suffix"] == "_main" and (FAKE_DEVS["main"].update(suffix="") or PC.device()["suffix"] == ""))
FAKE_DEVS["main"]["suffix"] = "_main"
check("缺省连接顺序 usb → lan（私网 tailscale 默认不用）", [k for k, _ in PC.adb_targets(d)] == ["usb", "lan"], PC.adb_targets(d))
check("lan 地址已带端口就原样用", PC.adb_targets(d)[1][1] == "192.0.2.10:37123")
o3 = lambda: PC.adb_targets(PC.device())
r = with_cfg({"PR__PHONE__CONNECT__ORDER": '["tailscale","usb"]'}, o3)
check("order 改成 tailscale、usb：私网在前并补端口 5555", r == [("tailscale", "198.51.100.7:5555"), ("usb", "SERIAL01")], r)
check("net_host：私网优先，其次局域网（不带端口）", PC.net_host(d) == "198.51.100.7")
d2 = dict(d, ts_ip="")
check("没有私网地址时 net_host 取局域网地址（去掉端口）", PC.net_host(d2) == "192.0.2.10", PC.net_host(d2))

# adb_target：假 adb（拦住 subprocess.run）。USB 在线就用 USB；USB 不在线就 connect 局域网；都不在线返回第一个候选
calls = []


class _R:
    def __init__(self, out=""):
        self.stdout, self.stderr, self.returncode = out, "", 0


def fake_run_factory(online):
    def _run(cmd, *a, **k):
        calls.append(list(cmd))
        if cmd[1:2] == ["devices"]:
            return _R("List of devices attached\n" + "".join(f"{s}\tdevice\n" for s in online))
        return _R("connected")
    return _run


_run0 = PC.subprocess.run
try:
    PC.subprocess.run = fake_run_factory(["SERIAL01"])
    check("adb_target：USB 在线 → 用 USB 序列号，不去 connect", PC.adb_target(d, adb="adb") == "SERIAL01" and not any(c[1:2] == ["connect"] for c in calls), calls)
    calls.clear()
    PC.subprocess.run = fake_run_factory(["192.0.2.10:37123"])
    check("adb_target：USB 不在、局域网已连着 → 用局域网地址", PC.adb_target(d, adb="adb") == "192.0.2.10:37123", calls)
    calls.clear()
    PC.subprocess.run = fake_run_factory([])
    check("adb_target：都不在线 → 返回第一个候选（USB），并试过 connect 局域网", PC.adb_target(d, adb="adb") == "SERIAL01" and any(c[1:3] == ["connect", "192.0.2.10:37123"] for c in calls), calls)
    check("adb_target(connect=False)：不去 connect", (calls.clear() or PC.adb_target(d, adb="adb", connect=False)) == "SERIAL01" and not any(c[1:2] == ["connect"] for c in calls), calls)
finally:
    PC.subprocess.run = _run0

# 微信用户：环境变量 > 设备清单 wx_user > 0
check("wx_user 缺省 0", PC.wx_user(d) == 0)
check("wx_user 读设备清单里的 wx_user", PC.wx_user(dict(d, wx_user=999)) == 999)
os.environ["WX_USER"] = "7"
check("wx_user 环境变量优先", PC.wx_user(dict(d, wx_user=999)) == 7)
os.environ.pop("WX_USER")

# 没配手机：设备清单读不出来 / 全是占位
sys.modules["devices"] = types.ModuleType("devices")    # 没有 cur/all_devices：和 devices.json 不存在时一样读不出来
check("没有设备清单：device(required=False) 给占位、configured=False", PC.device(required=False)["configured"] is False)
try:
    PC.device()
    ok = False
except PC.NoPhone as e:
    ok = "没配手机" in str(e)
check("没有设备清单：device() 抛 NoPhone，说明里写了怎么配", ok)
r, out = quiet(PC.need_phone, "测试脚本")
check("need_phone：打印「[跳过] 测试脚本：没配手机」并以退出码 0 退出", r == ("exit", 0) and "[跳过] 测试脚本：没配手机" in out, (r, out))
check("all_devices() 读不出来返回 {}", PC.all_devices() == {})
check("没配手机：adb_target 返回空串", PC.adb_target(PC.device(required=False), adb="adb") == "")
fake2 = types.ModuleType("devices")
fake2.all_devices = lambda: {"main": {"label": "X", "usb": "REPLACE_ME", "ts_ip": "REPLACE_ME", "lan": None}}
fake2.key = lambda: "main"
fake2.cur = lambda: dict(fake2.all_devices()["main"], key="main", remote="REPLACE_ME:5555")
sys.modules["devices"] = fake2
check("设备清单里还是 REPLACE_ME 占位 → 也算没配手机", PC.device(required=False)["configured"] is False)
if _real_devices is not None:
    sys.modules["devices"] = _real_devices
else:
    sys.modules.pop("devices", None)

# ---------- 3. 作息窗口 ----------
check("parse_hm 正常", PC.parse_hm("07:30") == 450 and PC.parse_hm(" 7:05 ") == 425)
check("parse_hm 空、占位、写错都是 None", PC.parse_hm("") is None and PC.parse_hm("REPLACE_ME") is None and PC.parse_hm("25:00") is None and PC.parse_hm(None) is None)
w = (23 * 60, 7 * 60)
check("跨零点窗口：23:30 在、03:00 在、12:00 不在、07:00 不在（右开）", PC.in_window(w, 23 * 60 + 30) and PC.in_window(w, 3 * 60) and not PC.in_window(w, 12 * 60) and not PC.in_window(w, 7 * 60))
check("不跨零点窗口", PC.in_window((9 * 60, 17 * 60), 12 * 60) and not PC.in_window((9 * 60, 17 * 60), 17 * 60))
check("窗口为 None（不启用）永远不在", PC.in_window(None, 0) is False)
check("window_text", PC.window_text(w) == "23:00–07:00" and PC.window_text(None) == "")
q = lambda: PC.quiet_window("phone_rec")
check("新用户缺省：夜间停录音窗口没配 = 不启用（None）", with_cfg({}, q) is None, with_cfg({}, q))
check("配了 quiet.phone_rec 就读出来", with_cfg({"PR__QUIET__PHONE_REC__START": "23:00", "PR__QUIET__PHONE_REC__END": "07:00"}, q) == (1380, 420))

# ---------- 4. 通知：kind = none / file / lark（桩） ----------
outbox = os.path.join(TMP, "state", "outbox")
r, out = quiet(with_cfg, {"PR__NOTIFY__KIND": "none"}, lambda: PC.notify("你好 none", "k-none"))
check("notify none：只打印、返回 False、不写文件", r is False and "你好 none" in out and not os.path.exists(outbox), (r, out))
r, out = quiet(with_cfg, {"PR__NOTIFY__KIND": "file"}, lambda: PC.notify("你好 file", "k-file"))
files = os.listdir(outbox) if os.path.isdir(outbox) else []
check("notify file：写 <state>/outbox/*.md，内容原样", r is True and len(files) == 1 and files[0].endswith("-k-file.md") and open(os.path.join(outbox, files[0]), encoding="utf-8").read().strip() == "你好 file", (r, files, out))
r, out = quiet(with_cfg, {"PR__NOTIFY__KIND": "lark"}, lambda: PC.notify("你好 lark", "k-lark"))
check("notify lark 没配聊天 ID：退成写文件，并说明原因", r is True and "notify.lark" in out and len(os.listdir(outbox)) == 2, (r, out))
r, out = quiet(with_cfg, {"PR__NOTIFY__KIND": "lark", "PR__NOTIFY__LARK__CHAT_ID": "oc_test", "PR__TOOLS__LARK_CLI": sys.executable},
               lambda: PC.notify("你好 dry", "k-dry", dry_run=True))
check("notify lark + dry_run：打印会执行的命令，不真发", r is True and "[dry-run] 不发飞书" in out and "oc_test" in out and "k-dry" in out, (r, out))
before = len(os.listdir(outbox))
r, out = quiet(with_cfg, {"PR__NOTIFY__KIND": "file"}, lambda: PC.notify("你好 dry2", "k-dry2", dry_run=True))
check("notify file + dry_run：不写文件", r is False and len(os.listdir(outbox)) == before and "[dry-run]" in out, (r, out))

# ---------- 5. 开关缺省 ----------
prconfig.reload()
check("allow_send 缺省关", PC.allow_send() is False)
r, out = quiet(PC.require_send, "测试")
check("require_send 没开：退出码 7，说明里写了怎么开", r == ("exit", 7) and "allow_send" in out, (r, out))
check("require_send 开了：放行", with_cfg({"PR__PHONE__CONTROL__ALLOW_SEND": "true"}, lambda: quiet(PC.require_send, "测试")[0]) is None)
check("jev、小米录音机、GPSLogger 缺省都关", PC.jev_enabled() is False and PC.xiaomi_recorder() is False and PC.gpslogger() is False)
check("mobilecli 路径配了但不存在 → 返回空串（当没装）", with_cfg({"PR__PHONE__CONTROL__MOBILECLI_PATH": os.path.join(TMP, "no-mobilecli")}, PC.mobilecli) == "")
check("mobilecli 说明里写了怎么装", "mobilecli" in PC.MOBILECLI_HINT and "mobilecli_path" in PC.MOBILECLI_HINT)

# ---------- 6. 跨平台小工具 ----------
lk = os.path.join(TMP, "locks", "a.lock")
f1 = PC.try_lock(lk)
f2 = PC.try_lock(lk)
check("try_lock：第一个拿到，第二个拿不到", f1 is not None and f2 is None)
f1.close()
f3 = PC.try_lock(lk)
check("try_lock：关掉第一个后能再拿到", f3 is not None)
f3.close()
check("process_running 查不到的进程名返回空（没有匹配的进程）", not PC.process_running("zzz-no-such-process-zzz-%d" % os.getpid()))
check("process_running 查得到：自己这个 Python 解释器的路径能匹配上别的进程时才非空，这里只要不崩", isinstance(PC.process_running("python"), list))

# ---------- 7. imgtools / build_swift ----------
st = imgtools.status()
check("imgtools.status 给四个工具各一句话", set(st) == {"ocr", "vision", "ink", "annotate"} and all(isinstance(v, str) and v for v in st.values()), st)
_bin = imgtools.BIN_DIR
imgtools.BIN_DIR = os.path.join(TMP, "empty-bin")        # 没编译：指向空目录
try:
    if not imgtools.IS_WIN:
        check("没编译（且不是 Windows）：have('ocr') 为 False", imgtools.have("ocr") is False)
        try:
            imgtools.run("ocr", "x.png", "accurate")
            ok = False
        except imgtools.ToolMissing as e:
            ok = "build_swift" in str(e) or "文字识别" in str(e)
        check("没编译：run('ocr') 抛 ToolMissing，消息里写了怎么装", ok)
        try:
            imgtools.run("vision", "x.png")
            ok = False
        except imgtools.ToolMissing:
            ok = True
        check("没有 ocr 就不冒充 vision：run('vision') 抛 ToolMissing", ok)
    if os.name == "posix":
        os.makedirs(imgtools.BIN_DIR)
        stub = os.path.join(imgtools.BIN_DIR, "ocr")
        with open(stub, "w") as fh:
            fh.write('#!/bin/sh\necho \'[{"text":"桩","conf":0.9}]\'\n')
        os.chmod(stub, 0o755)
        check("有编好的 ocr（这里是桩）：have 为 True、run 返回它的输出", imgtools.have("ocr") and json.loads(imgtools.run("ocr", "x.png", "accurate"))[0]["text"] == "桩")
finally:
    imgtools.BIN_DIR = _bin
try:
    import PIL  # noqa: F401
    have_pil = True
except Exception:
    have_pil = False
if have_pil:
    from PIL import Image
    p = os.path.join(TMP, "red.png")
    Image.new("RGB", (100, 100), (255, 0, 0)).save(p)
    imgtools.BIN_DIR = os.path.join(TMP, "empty-bin2")
    try:
        v = json.loads(imgtools.run("ink", "--red", p, "10,10,80,80"))
        check("Pillow 版 ink --red：整块红色占比接近 1", v and v[0] > 0.9, v)
    finally:
        imgtools.BIN_DIR = _bin
else:
    print("[跳过] Pillow 没装：不测 ink 的 Pillow 版")
rc, out = quiet(build_swift.main, ["--dry-run"])
check("build_swift --dry-run 不编译也不崩（macOS 打印编译命令，别的平台说明跳过）", rc in (0, 1) and out, (rc, out))
if sys.platform != "darwin":
    check("非 macOS：build_swift 说明不编 Swift，退出码 0", rc == 0 and "跳过" in out, (rc, out))
rc, out = quiet(build_swift.main, ["--check"])
check("build_swift --check 逐个工具给一行状态", rc in (0, 1) and all(n in out for n in ("ocr", "vision", "ink", "annotate")), (rc, out))

# ---------- 8. 新机器冒烟：空 HOME、临时数据目录、没配手机 ----------
SMOKE = ["app_pull.py --dry-run", "app_watch.py --dry-run", "phone_health.py --dry-run", "ts_watchdog.py --dry-run", "adb_restore.py --dry-run",
         "battery_log.py --dry-run", "phone_cleanup.py --dry-run", "retention.py --dry-run", "capture_pull.py --dry-run", "glasses_pull.py --dry-run",
         "collect_hourly.py --dry-run", "midday.py --dry-run", "ph.py look", "wx.py list", "app.py status"]
if PC.device(required=False)["configured"]:
    print("[跳过] 这台机器有设备清单（devices.json），不是「没配手机」的新机器：不做冒烟")
else:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PATH=os.environ.get("PATH", ""))
    for line in SMOKE:
        parts = line.split()
        r = subprocess.run([sys.executable, os.path.join(HERE, parts[0])] + parts[1:], capture_output=True, text=True, env=env, timeout=120, cwd=TMP)
        txt = r.stdout + r.stderr
        check(f"冒烟 {line}：退出码 0、说明里有「没配手机」（或线没开）、没有 Traceback", r.returncode == 0 and ("没配手机" in txt or "没开" in txt) and "Traceback" not in txt, (r.returncode, txt[-300:]))

print("全部通过" if not bad else f"{bad} 项不对")
sys.exit(1 if bad else 0)
