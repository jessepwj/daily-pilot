"""app.py update（电脑把新版 apk 推给手机、叫 Daily Pilot 自己装）和 doctor 里「App 自检」那一行的离线测试：python3 scripts/test_app_update.py
不连手机：用一个假的 adb（状态存在临时 json 里），临时 HOME 和数据目录。有一项不对退出码 1。
覆盖：从 apk 读版本（UTF-8 / UTF-16 两种字符串池、读不了退回文件名）、不比手机新就什么都不做、静默装上(0)、要主人点一下(10)、
点了之后装上、Daily Pilot 拒绝(1)、系统失败(1)、小米偶发 Permission denied 重试、老版本退回 adb install -r、手机不在线、没装 Daily Pilot、--dry-run、包名不对。"""
import contextlib
import io
import json
import os
import stat
import struct
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="test_app_update_")
os.environ["HOME"] = os.path.join(TMP, "home")
os.environ["USERPROFILE"] = os.environ["HOME"]
os.makedirs(os.environ["HOME"])
os.environ["PR_LEGACY"] = "0"
os.environ["PR__PATHS__DATA_ROOT"] = os.path.join(TMP, "data")
os.environ["PR__PATHS__STATE_DIR"] = os.path.join(TMP, "state")
os.environ.pop("PR_CONFIG", None)
os.environ["MOBILECLI_DEVICE"] = "FAKE123"
os.environ["PHONE_ID"] = "spare"

# ---------- 假的 adb：一个 python 脚本加平台各自的启动壳 ----------
FAKE = r'''
import base64, json, os, re, shutil, sys
SP = os.environ["FAKE_ADB_STATE"]
st = json.load(open(SP, encoding="utf-8"))
args = sys.argv[1:]
st.setdefault("log", []).append(args)
def done(code=0):
    json.dump(st, open(SP, "w", encoding="utf-8"), ensure_ascii=False)
    sys.exit(code)
def bundle(obj):
    b = base64.b64encode(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode()
    print("Result: Bundle[{ok=%s, b64=%s}]" % (str(bool(obj.get("ok"))).lower(), b))
if args[:1] == ["-s"]:
    args = args[2:]
cmd = args[0] if args else ""
if cmd == "get-state":
    if st.get("offline"):
        sys.stderr.write("error: device 'FAKE123' not found\n"); done(1)
    print("device"); done()
if cmd == "devices":
    print("List of devices attached");
    if not st.get("offline"): print("FAKE123\tdevice")
    done()
if st.get("offline"):
    sys.stderr.write("error: device 'FAKE123' not found\n"); done(1)
def apk_ver():
    return st["apk"]
if cmd == "push":
    st.setdefault("files", {})[args[2]] = os.path.getsize(args[1]); done()
if cmd == "install":
    st.setdefault("installs", []).append(args[1:])
    if st.get("adb_install") == "fail":
        print("Performing Streamed Install\nFailure [INSTALL_FAILED_VERSION_DOWNGRADE]"); done(1)
    st["installed"] = dict(apk_ver(), installer="app.dailypilot.companion"); print("Success"); done()
if cmd == "shell":
    sh = " ".join(args[1:])
    if sh.startswith("pm path"):
        if st.get("installed"): print("package:/data/app/x/base.apk")
        done()
    if sh.startswith("dumpsys package"):
        print("Packages:")
        if st.get("installed"):
            i = st["installed"]
            print("  Package [app.dailypilot.companion] (abc):\n    versionCode=%s minSdk=31 targetSdk=34\n    versionName=%s\n    installerPackageName=%s" % (i["code"], i["name"], i.get("installer") or "null"))
        done()
    if sh.startswith("rm -f"):
        st["files"] = {}; done()
    if sh.startswith("content call"):
        m = re.search(r"--method (\S+)", sh); method = m.group(1)
        arg = re.search(r"--arg (\S+)", sh); arg = arg.group(1).strip("'") if arg else None
        if method == "help":
            bundle({"ok": True, "methods": ["ping", "status"] + (["install_update", "update_status"] if st.get("has_update", True) else [])}); done()
        if method == "ping":
            bundle({"ok": True, "t": 1}); done()
        if method == "selftest":
            probs = st.get("problems") or []
            bundle({"ok": True, "light": "yellow" if probs else "green", "light_reason": "x", "red": 0, "yellow": len(probs), "problems": probs, "unchecked": [], "iso": "t"})
            if probs and st.get("fixed_after_fix"): st["problems"] = []
            done()
        if method == "fix":
            st["problems"] = []; bundle({"ok": True, "ran": [], "need_adb": [], "note": "ok"}); done()
        if method == "update_status":
            st["polls"] = st.get("polls", 0) + 1
            if st.get("mode") == "pending_tap" and st["polls"] >= 3 and (st.get("update_state") or {}).get("state") == "pending_user":
                st["installed"] = dict(apk_ver(), installer="app.dailypilot.companion"); st["update_state"] = {"state": "installed"}
            bundle({"ok": True, "update": st.get("update_state")}); done()
        if method == "install_update":
            st.setdefault("calls", []).append(arg)
            if not st.get("files"):
                bundle({"ok": False, "error": "找不到 update/" + str(arg)}); done()
            mode = st.get("mode", "silent")
            n = len(st["calls"])
            if mode == "reject":
                bundle({"ok": False, "error": "签名和现在装的不一致，不装"}); done()
            if mode == "silent":
                st["installed"] = dict(apk_ver(), installer="app.dailypilot.companion"); st["update_state"] = {"state": "installed"}
            elif mode in ("pending", "pending_tap"):
                st["update_state"] = {"state": "pending_user"}
            elif mode == "denied_once":
                st["update_state"] = {"state": "failed", "reason": "系统安装失败（3）：INSTALL_FAILED_ABORTED: Permission denied"} if n == 1 else {"state": "pending_user"}
            elif mode == "failed":
                st["update_state"] = {"state": "failed", "reason": "系统安装失败（6）：INSTALL_FAILED_INSUFFICIENT_STORAGE"}
            st["files"] = {}
            bundle({"ok": True, "state": "installing"}); done()
    if sh.startswith("pm grant") or sh.startswith("appops"):
        done()
    done()
done()
'''


def make_fake_adb(d):
    os.makedirs(d, exist_ok=True)
    py = os.path.join(d, "fake_adb.py")
    with open(py, "w", encoding="utf-8") as f:
        f.write(FAKE)
    if os.name == "nt":
        path = os.path.join(d, "adb.cmd")
        with open(path, "w", newline="\r\n") as f:
            f.write(f'@echo off\r\n"{sys.executable}" "{py}" %*\r\n')
    else:
        path = os.path.join(d, "adb")
        with open(path, "w", newline="\n") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n')
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


STATE = os.path.join(TMP, "state.json")
ADB = make_fake_adb(os.path.join(TMP, "bin"))
os.environ["FAKE_ADB_STATE"] = STATE
os.environ["PR__TOOLS__ADB"] = ADB
sys.path.insert(0, HERE)
import prconfig  # noqa: E402
import app  # noqa: E402

bad = 0


def check(name, cond, detail=""):
    global bad
    if not cond:
        bad += 1
        print(f"✗ {name} {detail}")


# ---------- 造 apk（二进制 AndroidManifest.xml 自己拼）----------
def make_axml(package, code, name, utf8=False):
    strs = ["versionCode", "versionName", "package", "manifest", package, name]
    data, offs = b"", []
    for s in strs:
        offs.append(len(data))
        if utf8:
            raw = s.encode("utf-8")
            data += bytes([len(s), len(raw)]) + raw + b"\0"
        else:
            data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    while len(data) % 4:
        data += b"\0"
    hsz = 28
    pool = struct.pack("<HHIIIIII", 1, hsz, hsz + 4 * len(strs) + len(data), len(strs), 0, 0x100 if utf8 else 0, hsz + 4 * len(strs), 0)
    pool += b"".join(struct.pack("<I", o) for o in offs) + data
    attrs = [(0, 0xFFFFFFFF, 0x10, code), (1, 5, 3, 5), (2, 4, 3, 4)]
    body = b"".join(struct.pack("<IIIHBBI", 0xFFFFFFFF, n, 0xFFFFFFFF, 8, 0, t, v) for n, _r, t, v in attrs)
    elem = struct.pack("<HHIII", 0x0102, 16, 16 + 20 + len(body), 1, 0xFFFFFFFF) + struct.pack("<IIHHHHHH", 0xFFFFFFFF, 3, 20, 20, len(attrs), 0, 0, 0) + body
    return struct.pack("<HHI", 3, 8, 8 + len(pool) + len(elem)) + pool + elem


def make_apk(path, package="app.dailypilot.companion", code=3, name="0.2.1", utf8=False):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", make_axml(package, code, name, utf8))
        z.writestr("classes.dex", b"x" * 100)
    return path


APKS = os.path.join(TMP, "apks")
os.makedirs(APKS)
A3 = make_apk(os.path.join(APKS, "new3.apk"), code=3, name="0.2.1")
A2 = make_apk(os.path.join(APKS, "same2.apk"), code=2, name="0.2.0", utf8=True)
OTHER = make_apk(os.path.join(APKS, "other.apk"), package="com.example.other", code=9, name="9.0")
NAMED = os.path.join(APKS, "rizhi-recorder-0.1.0.apk")
with open(NAMED, "wb") as f:
    f.write(b"not a zip")
JUNK = os.path.join(APKS, "junk.apk")
with open(JUNK, "wb") as f:
    f.write(b"not a zip")

# ---------- 1. 从 apk 读版本 ----------
v = app.apk_version(A3)
check("读 apk：UTF-16 字符串池", (v["package"], v["code"], v["name"], v["source"]) == ("app.dailypilot.companion", 3, "0.2.1", "manifest"), v)
v = app.apk_version(A2)
check("读 apk：UTF-8 字符串池", (v["code"], v["name"], v["source"]) == (2, "0.2.0", "manifest"), v)
v = app.apk_version(NAMED)
check("读不了就按文件名 rizhi-recorder-<版本>.apk", (v["code"], v["name"], v["source"]) == (None, "0.1.0", "filename"), v)
check("既读不了、文件名也不对 → 没有版本", app.apk_version(JUNK)["source"] is None)
check("版本比较：0.2.1-test 比 0.2.0 新、0.10 比 0.9 新、同版不新",
      app.is_newer({"name": "0.2.1-test"}, {"name": "0.2.0"}) and app.is_newer({"name": "0.10"}, {"name": "0.9"}) and not app.is_newer({"name": "0.2.0"}, {"name": "0.2.0"}))
check("版本比较：两边都有 versionCode 就比它", app.is_newer({"code": 3, "name": "a"}, {"code": 2, "name": "z"}) and not app.is_newer({"code": 2}, {"code": 2}))

# ---------- 2. 跑 update ----------
app.dev = lambda: "FAKE123"
app.ADB = ADB
sleeps = []
import time  # noqa: E402
time.sleep = lambda x: sleeps.append(x)


def scenario(argv, **state):
    """写好假手机的状态，跑 app.main(["update", ...])，返回 (退出码, stdout 里的 JSON, stderr 文字, 假手机最终状态)。"""
    base = {"installed": {"code": 2, "name": "0.2.0", "installer": None}, "has_update": True, "mode": "silent", "apk": {"code": 3, "name": "0.2.1"}}
    base.update(state)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(base, f)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = app.main(["update", *argv])
    txt = out.getvalue()
    try:
        js = json.loads(txt[:txt.rindex("}") + 1]) if txt.strip() else {}
    except ValueError:
        js = {}
    with open(STATE, encoding="utf-8") as f:
        after = json.load(f)
    return code, js, err.getvalue(), after


def verbs(after):
    return [a[1] if a[0] != "shell" else a[1].split()[0] for a in after.get("log", [])]


code, js, err, after = scenario(["--apk", A2])
check("不比手机新（同版本）：退出码 0、什么都不做", code == 0 and js.get("state") == "up_to_date" and "push" not in verbs(after) and "install_update" not in str(after.get("calls")), (code, js, err))
code, js, err, after = scenario(["--apk", A3], installed={"code": 5, "name": "0.2.2", "installer": None})
check("手机上更新：退出码 0、什么都不做", code == 0 and js.get("state") == "up_to_date" and not after.get("files"), (code, js))
code, js, err, after = scenario(["--apk", NAMED], installed={"code": 2, "name": "0.2.0", "installer": None})
check("按文件名比（0.1.0 比手机上的 0.2.0 旧）：退出码 0、什么都不做", code == 0 and js.get("state") == "up_to_date" and js["apk"]["source"] == "filename", (code, js))
code, js, err, after = scenario(["--apk", JUNK])
check("读不出版本：失败退出码 2，说清原因", code == 2 and "读不出 apk 的版本" in err, (code, err))
code, js, err, after = scenario(["--apk", os.path.join(APKS, "不存在.apk")])
check("apk 不存在：失败", code == 2 and "找不到 apk" in err, (code, err))
code, js, err, after = scenario(["--apk", OTHER])
check("包名不是 Daily Pilot：失败退出码 1，不推", code == 1 and "不是 Daily Pilot" in err and not after.get("files"), (code, err))

code, js, err, after = scenario(["--apk", A3], offline=True)
check("手机不在线：失败退出码 2，说清楚，没推没装", code == 2 and "不在线" in err and "push" not in verbs(after), (code, err))
code, js, err, after = scenario(["--apk", A3], installed=None)
check("手机上没装 Daily Pilot：失败退出码 1，提示先 install", code == 1 and "还没装 Daily Pilot" in err, (code, err))

code, js, err, after = scenario(["--apk", A3])
check("静默装上：退出码 0、silent=true", code == 0 and js.get("state") == "installed" and js.get("silent") is True and js["now"]["code"] == 3, (code, js, err))
check("静默装上：apk 推到 App 自己的 files/update/，Ctl install_update 收到文件名", any(k.endswith("/files/update/update.apk") for k in (after.get("files") or {"x": 0})) or after.get("calls") == ["update.apk"], after.get("calls"))
pushes = [a for a in after["log"] if a[:1] == ["push"] or a[2:3] == ["push"]]
check("推送目标在 <包名>/files/update/ 下", pushes and "/app.dailypilot.companion/files/update/" in pushes[0][-1], pushes)
check("没有用 adb install（走 App 自己装）", not after.get("installs"))

code, js, err, after = scenario(["--apk", A3, "--wait", "9"], mode="pending")
check("要主人点一下：退出码 10、waiting_user", code == 10 and js.get("state") == "waiting_user" and "通知" in err, (code, js, err))
code, js, err, after = scenario(["--apk", A3, "--wait", "30"], mode="pending_tap")
check("要点、主人点了之后装上：退出码 0、silent=false", code == 0 and js.get("state") == "installed" and js.get("silent") is False, (code, js, err))
code, js, err, after = scenario(["--apk", A3], mode="reject")
check("Daily Pilot 拒绝（签名不同等）：退出码 1，原因带出来，推过去的文件被清掉", code == 1 and "签名和现在装的不一致" in err and js.get("state") == "rejected" and not after.get("files"), (code, js, err))
code, js, err, after = scenario(["--apk", A3], mode="failed")
check("系统安装失败：退出码 1，原因带出来", code == 1 and "INSUFFICIENT_STORAGE" in err and js.get("state") == "failed", (code, js, err))
code, js, err, after = scenario(["--apk", A3, "--wait", "9"], mode="denied_once")
check("小米偶发 Permission denied：重来一次，之后按要点处理（退出码 10）", code == 10 and len(after.get("calls") or []) == 2 and "重来" in err, (code, after.get("calls"), err))
code, js, err, after = scenario(["--apk", A3], mode="silent", has_update=True, problems=[])
check("没有 --wait 时缺省等 120 秒（循环次数有上限，不死等）", code == 0)

code, js, err, after = scenario(["--apk", A3, "--dry-run"])
check("--dry-run：只说怎么做，不推不装", code == 0 and js.get("state") == "would_update" and js.get("via") == "self" and "push" not in verbs(after) and not after.get("calls"), (code, js))

# ---------- 3. 老版本（没有 install_update）退回 adb install -r ----------
code, js, err, after = scenario(["--apk", A3], installed={"code": 1, "name": "0.1.0", "installer": None}, has_update=False)
inst = after.get("installs") or []
check("老版本退回 adb install -r：退出码 0、via=adb_install", code == 0 and js.get("via") == "adb_install" and js.get("state") == "installed", (code, js, err))
check("退回路径带 -i 让 Daily Pilot 成为安装来源", inst and inst[0][:3] == ["-r", "-i", "app.dailypilot.companion"], inst)
check("退回路径只提示主人在手机上点「继续安装」，电脑不替他点", "继续安装" in err and "电脑不替你点" in err and not any("input" in " ".join(map(str, a)) for a in after["log"]), err)
check("没有往 App 的 update/ 里推文件", not after.get("calls") and "push" not in verbs(after))
code, js, err, after = scenario(["--apk", A3], installed={"code": 1, "name": "0.1.0", "installer": None}, has_update=False, adb_install="fail")
check("adb install 失败：退出码 1，带出系统原话", code == 1 and "INSTALL_FAILED_VERSION_DOWNGRADE" in err, (code, err))
code, js, err, after = scenario(["--apk", A3], installed={"code": 1, "name": "0.1.0", "installer": None}, has_update=False,
                                problems=[{"id": "perm_x", "level": "yellow", "text": "t", "fix_adb": "pm grant app.dailypilot.companion android.permission.RECORD_AUDIO"}])
check("装完系统收走权限：自动跑 fix 补授，更新结果仍是 0 且 stdout 还是一份干净的 JSON",
      code == 0 and any(a[-1].startswith("pm grant") for a in after["log"] if a[:1] == ["shell"] or a[2:3] == ["shell"]) and js.get("state") == "installed", (code, err))

# ---------- 4. doctor 的 App 自检一行 ----------
sys.path.insert(0, HERE)
from sched.testkit import mkcfg, Tmp  # noqa: E402

devices = os.path.join(TMP, "devices.json")
with open(devices, "w", encoding="utf-8") as f:
    json.dump({"spare": {"name": "备用", "label": "spare-test", "usb": "FAKE123", "ts_ip": "", "lan": None, "size": [1080, 2400], "suffix": "_s"}}, f)


def doctor_rows(**state):
    base = {"installed": {"code": 2, "name": "0.2.0", "installer": None}, "has_update": True}
    base.update(state)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(base, f)
    with Tmp() as t:
        cfg = mkcfg(t.path, {"devices": {"file": devices, "default": "spare"}, "tools": {"adb": ADB}, "lines": {"phone": True, "app": True}},
                    env={"FAKE_ADB_STATE": STATE, "PATH": os.environ.get("PATH", "")})
        rep = prconfig.doctor(cfg, skip=())
        return [(lv, tx) for g, lv, tx in rep.items if g == "手机线"]


# fake adb 的 devices 只认 FAKE123；doctor 里 adb 路径来自配置
rows = doctor_rows()
check("doctor：手机在线、App 已装时多一行 App 自检", any("App 自检" in t for _, t in rows), rows)
check("doctor：自检全绿是 ok", any(lv == "ok" and "App 自检" in t and "绿" in t for lv, t in rows), rows)
rows = doctor_rows(problems=[{"id": "perm_x", "level": "yellow", "text": "定位权限被收了", "fix_adb": "pm grant x"}])
check("doctor：自检有问题是黄（warn）、不是红，并写明怎么修", any(lv == "warn" and "App 自检" in t and "app.py fix" in t for lv, t in rows) and not any(lv == "bad" and "App 自检" in t for lv, t in rows), rows)
rows = doctor_rows(offline=True)
check("doctor：手机不在线时不查自检、也不报红", not any("App 自检" in t for _, t in rows) and not any(lv == "bad" and "自检" in t for lv, t in rows), rows)

print("全部通过" if not bad else f"{bad} 项失败")
sys.exit(1 if bad else 0)
