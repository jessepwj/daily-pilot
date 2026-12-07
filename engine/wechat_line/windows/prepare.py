#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""微信线 · Windows 上一步准备好：建运行环境、装依赖、（微信登录着的时候）取密钥、自检、打印要写进配置的内容。

在「开着 PC 微信的那台 Windows」上运行（本机模式就是用户自己的电脑；远程模式是 Mac 要连的那一台）：

    py -3 wechat_line\\windows\\prepare.py [--dir 运行目录] [--db-dir 微信数据目录\\db_storage]

做了什么（每一步幂等，可重复跑）：
  1. 把取密钥要用的三个文件（Daily Pilot 自带的 daily_pilot\\wechat\\_keyscan 里的 config.py、key_scan_common.py、find_all_keys_windows.py）复制到运行目录；
     缺省运行目录 %LOCALAPPDATA%\\DailyPilot\\wechat-decrypt。运行目录在仓库之外：密钥和配置不会混进仓库、不会被提交。
  2. 在运行目录里建 .venv，装 requirements.txt 里的三个包（pycryptodome、zstandard、silk-python）。
  3. 找到微信账号的数据目录（...\\xwechat_files\\<账号>\\db_storage）写进运行目录的 config.json；找到多个账号时请用 --db-dir 指定。
  4. 取密钥（要求 Weixin.exe 正在运行并已登录），结果存成运行目录里的 all_keys.json。
  5. 自检：用 wechat_line\\remote_export.py 的 probe 模式数一遍联系人、密钥和库文件（不读聊天内容）。
  6. 打印要写进 Daily Pilot 配置的 wechat 节。

没装的上游部分及原因：常驻服务（main.py、monitor.py、monitor_web.py：实时监听、网页和端口）、mcp_server.py（对话工具接口，要 mcp 包）、
图片/语音转写/导出的各个脚本、macOS 和 Linux 的取密钥脚本——Daily Pilot 每天只读一次当天的聊天，不需要任何常驻进程或对外端口，装得越少越安全。

管理员权限：只有第 4 步（取密钥）要读 Weixin.exe 的进程内存。上游和原交付包都要求管理员 PowerShell；实际上同一个用户、同等权限的进程在不少机器上不用管理员也读得了。
所以本脚本先用当前权限试，被拦（输出里有 Access denied / 无法打开进程，或一个密钥都没取到）再用「以管理员身份运行」的 PowerShell 重跑一次加 --force-keys。
取密钥只需做一次：微信升级、换账号、重新登录或密钥失效后再做。日常每天的导出只读文件，不需要管理员。

只处理你自己的微信数据。退出码：0 好了；2 前提不满足（不是 Windows、Python 太旧、微信没开、找不到数据目录……）；3 没取到密钥或自检没过。
"""
from __future__ import annotations

import argparse
import base64
import glob
import hashlib
import json
import ntpath
import os
import shutil
import subprocess
import sys
import venv
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent                      # 仓库根（wechat_line 的上一级）
# 取密钥的三个文件：Daily Pilot 自带的那份（daily_pilot/wechat/_keyscan，简单档读微信也用它）；老布局里在 third_party/wechat-decrypt
UPSTREAM = next((p for p in (REPO.parent / "daily_pilot" / "wechat" / "_keyscan", REPO / "third_party" / "wechat-decrypt")
                 if (p / "find_all_keys_windows.py").is_file()), REPO.parent / "daily_pilot" / "wechat" / "_keyscan")
EXPORTER = REPO / "wechat_line" / "remote_export.py"
REQUIREMENTS = HERE / "requirements.txt"
NEEDED_FILES = ("config.py", "key_scan_common.py", "find_all_keys_windows.py")   # 取密钥只用到这三个
MIN_PY = (3, 10)


def say(msg=""):
    print(msg, flush=True)


# ----------------------------------------------------------------- 小工具
def default_dir(env=None) -> str:
    env = env if env is not None else os.environ
    base = env.get("LOCALAPPDATA") or ntpath.join(os.path.expanduser("~"), "AppData", "Local")
    return ntpath.join(base, "DailyPilot", "wechat-decrypt")


def is_windows() -> bool:
    """本机是不是 Windows（单独成函数，测试里好模拟「不是 Windows」）。"""
    return os.name == "nt"


def venv_python(d: str) -> str:
    return ntpath.join(d, ".venv", "Scripts", "python.exe") if os.name == "nt" or "\\" in d else os.path.join(d, ".venv", "bin", "python")


def is_admin():
    """当前是不是管理员（不是 Windows 返回 None）。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return None


def weixin_running():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace", timeout=20).stdout
        return "Weixin.exe" in out
    except Exception:  # noqa: BLE001
        return None


# ----------------------------------------------------------------- 1 复制上游文件
def copy_upstream(dst: str, src: Path = UPSTREAM) -> list:
    """把取密钥要用的三个上游文件复制到运行目录；返回复制了哪些。"""
    os.makedirs(dst, exist_ok=True)
    done = []
    for fn in NEEDED_FILES:
        s = src / fn
        if not s.is_file():
            raise FileNotFoundError(f"找不到 {s}：要把整个 Daily Pilot 仓库拷到这台电脑（目录结构保持不变；取密钥的文件在 daily_pilot\\wechat\\_keyscan，老布局在 third_party\\wechat-decrypt）")
        d = os.path.join(dst, fn)
        if not os.path.isfile(d) or Path(d).read_bytes() != s.read_bytes():
            shutil.copyfile(s, d)
            done.append(fn)
    return done


# ----------------------------------------------------------------- 2 venv 和依赖
def ensure_venv(dst: str, index_url: str | None = None, req: Path = REQUIREMENTS) -> str:
    py = venv_python(dst)
    if not os.path.isfile(py):
        say("  建 venv …")
        venv.create(os.path.join(dst, ".venv"), with_pip=True)
    cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)]
    if index_url:
        cmd += ["--index-url", index_url]
    say("  装依赖（pycryptodome、zstandard、silk-python）…")
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError("装依赖失败：\n" + (r.stdout + r.stderr)[-1500:] + "\n（网络慢可以加 --pip-index <镜像地址>）")
    return py


def check_imports(py: str) -> list:
    """运行目录的 venv 里三个包能不能 import；返回缺的。"""
    miss = []
    for mod in ("Crypto.Cipher.AES", "zstandard", "pysilk"):
        r = subprocess.run([py, "-c", f"import {mod}"], capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            miss.append(mod)
    return miss


# ----------------------------------------------------------------- 3 微信数据目录和 config.json
def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _read_ini_path(p: str):
    for enc in ("utf-8", "gbk"):
        try:
            with open(p, "r", encoding=enc) as f:
                t = f.read(1024).strip()
            return t if t and not any(c in t for c in "\n\r\x00") else None
        except (UnicodeDecodeError, OSError):
            continue
    return None


def find_db_candidates(appdata: str | None = None, home: str | None = None, extra_roots=()) -> list:
    """找微信账号的 db_storage 目录，最近有消息写入的排在前面。返回 [{path, account, last_write}]。"""
    appdata = appdata if appdata is not None else os.environ.get("APPDATA", "")
    home = home if home is not None else os.path.expanduser("~")
    roots = []
    for ini in glob.glob(os.path.join(appdata, "Tencent", "xwechat", "config", "*.ini")) if appdata else []:
        r = _read_ini_path(ini)
        if r and os.path.isdir(r):
            roots.append(r)
    roots += [os.path.join(home, "Documents"), *extra_roots]
    seen, out = set(), []
    for root in roots:
        for m in glob.glob(os.path.join(root, "xwechat_files", "*", "db_storage")):
            key = os.path.normcase(os.path.normpath(m))
            if key in seen or not os.path.isdir(m):
                continue
            seen.add(key)
            msgdir = os.path.join(m, "message")
            try:
                lw = max([os.path.getmtime(f) for f in glob.glob(os.path.join(msgdir, "message_*.db"))] + [0])
            except OSError:
                lw = 0
            out.append({"path": m, "account": os.path.basename(os.path.dirname(m)), "last_write": lw})
    out.sort(key=lambda c: -c["last_write"])
    return out


def write_config(dst: str, db_dir: str, force=False):
    """写运行目录的 config.json（上游取密钥脚本和 remote_export.py 都读它）。已有的不覆盖（--force-config 才覆盖）；返回（是否写了, 现在生效的 db_dir）。"""
    p = os.path.join(dst, "config.json")
    if os.path.isfile(p) and not force:
        try:
            cur = _load_json(p)
            return False, cur.get("db_dir")
        except (OSError, ValueError):
            pass
    cfg = {"db_dir": db_dir, "keys_file": "all_keys.json", "decrypted_dir": "decrypted", "wechat_process": "Weixin.exe", "transcription_backend": "local"}
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return True, db_dir


# ----------------------------------------------------------------- 4 密钥
def keys_report(dst: str) -> dict:
    """all_keys.json 里有什么（只数数，不读也不打印密钥）：联系人库、会话库、消息分片各有没有密钥，db_dir 里实际有几个消息分片。"""
    p = os.path.join(dst, "all_keys.json")
    rep = {"exists": os.path.isfile(p), "keys": 0, "contact": False, "session": False, "message_keyed": [], "message_files": [], "message_missing": []}
    if not rep["exists"]:
        return rep
    try:
        keys = {k: v for k, v in _load_json(p).items() if not k.startswith("_")}
    except (OSError, ValueError):
        rep["exists"] = False
        return rep
    norm = {k.replace("\\", "/") for k in keys}
    rep["keys"] = len(keys)
    rep["contact"] = "contact/contact.db" in norm
    rep["session"] = "session/session.db" in norm
    rep["message_keyed"] = sorted(os.path.basename(k) for k in norm if k.startswith("message/message_") and k.endswith(".db"))
    try:
        cfg = _load_json(os.path.join(dst, "config.json"))
        rep["message_files"] = sorted(os.path.basename(f) for f in glob.glob(os.path.join(cfg["db_dir"], "message", "message_*.db")))
    except (OSError, ValueError, KeyError):
        pass
    rep["message_missing"] = [f for f in rep["message_files"] if f not in rep["message_keyed"]]
    return rep


def keys_complete(rep: dict) -> bool:
    return bool(rep["exists"] and rep["contact"] and rep["session"] and rep["message_keyed"] and not rep["message_missing"])


def run_key_scan(dst: str, py: str) -> int:
    """跑上游的取密钥脚本（输出里密钥是打码的）。返回它的退出码。"""
    r = subprocess.run([py, os.path.join(dst, "find_all_keys_windows.py")], cwd=dst)
    return r.returncode


# ----------------------------------------------------------------- 5 自检（probe）
def parse_wxl1(data: bytes):
    out = []
    for line in data.decode("ascii", "replace").splitlines():
        if line.startswith("WXL1 "):
            try:
                _, kind, b64 = line.split(" ", 2)
                out.append((kind, json.loads(zlib.decompress(base64.b64decode(b64)).decode("utf-8"))))
            except Exception:  # noqa: BLE001
                pass
    return out


def probe(dst: str, py: str, exporter: Path = EXPORTER):
    """用 remote_export.py 的 probe 模式探一遍；返回 probe 字典，失败返回 {"error": ...}。"""
    env = dict(os.environ, WXL_SRC=dst, WXL_ARGS=json.dumps({"mode": "probe"}), PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([py, str(exporter)], cwd=dst, env=env, capture_output=True, timeout=300)
    recs = parse_wxl1(r.stdout)
    for kind, o in recs:
        if kind == "error":
            return {"error": o.get("error", "")}
    for kind, o in recs:
        if kind == "end" and "probe" in o:
            return o["probe"]
    return {"error": f"没拿到探测结果（rc={r.returncode}）：" + r.stderr.decode("utf-8", "replace")[-300:]}


# ----------------------------------------------------------------- 6 配置片段
def config_snippet(dst: str, remote: bool) -> str:
    wx = {"mode": "remote" if remote else "local"}
    if remote:
        wx["remote"] = {"host": "<这台 Windows 的地址或 ssh 别名>", "user": "<登录用户>"}
    if remote or os.path.normcase(dst) != os.path.normcase(default_dir()):
        wx["decrypt_dir"] = dst
    return json.dumps({"wechat": wx}, ensure_ascii=False, indent=2)


# ----------------------------------------------------------------- 主流程
def main(argv=None) -> int:
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="微信线 · Windows 上一步准备好（详见文件头）")
    ap.add_argument("--dir", help="运行目录（缺省 %%LOCALAPPDATA%%\\DailyPilot\\wechat-decrypt）")
    ap.add_argument("--db-dir", help="微信账号的 db_storage 目录（找到多个账号时必须指定）")
    ap.add_argument("--remote", action="store_true", help="这台 Windows 是给 Mac 用 SSH 连的（只影响最后打印的配置片段）")
    ap.add_argument("--force-keys", action="store_true", help="已有 all_keys.json 也重新取密钥（微信升级、换号、重新登录后用）")
    ap.add_argument("--force-config", action="store_true", help="覆盖已有的 config.json")
    ap.add_argument("--skip-keys", action="store_true", help="只准备环境和 config.json，不取密钥")
    ap.add_argument("--check", action="store_true", help="只检查现状，不改任何东西")
    ap.add_argument("--pip-index", help="pip 的镜像地址（网络慢时用）")
    ap.add_argument("--allow-non-windows", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    say("微信线 · Windows 准备（只处理你自己的微信数据）")
    if not is_windows() and not a.allow_non_windows:
        say("这台不是 Windows：这个脚本只在开着 PC 微信的 Windows 上跑。")
        return 2
    if sys.version_info < MIN_PY:
        say(f"Python 太旧（{sys.version.split()[0]}）：需要 {MIN_PY[0]}.{MIN_PY[1]} 以上。可以用 winget install Python.Python.3.12 装一个。")
        return 2
    dst = a.dir or default_dir()
    say(f"运行目录：{dst}")

    if a.check:
        py = venv_python(dst)
        ok = os.path.isfile(py)
        say(("[绿] " if ok else "[红] ") + f"venv：{py}")
        if ok:
            miss = check_imports(py)
            say(("[绿] 三个依赖都能 import" if not miss else f"[红] 缺依赖：{', '.join(miss)}（重跑本脚本会补装）"))
        for fn in ("config.json", *NEEDED_FILES):
            say(("[绿] " if os.path.isfile(os.path.join(dst, fn)) else "[红] ") + fn)
        rep = keys_report(dst)
        say(("[绿] " if keys_complete(rep) else "[红] ") + f"all_keys.json：{rep['keys']} 个密钥，消息库 {len(rep['message_keyed'])}/{len(rep['message_files'])} 有密钥" + ("" if rep["exists"] else "（文件不存在）"))
        if ok:
            p = probe(dst, py)
            say("[红] 自检没过：" + p["error"] if "error" in p else f"[绿] 自检通过：联系人 {p.get('contacts')} 个，消息库 {p.get('message_dbs')} 个，微信{'在' if p.get('weixin_running') else '没'}运行")
            return 3 if "error" in p else 0
        return 3

    # 1 数据目录
    db_dir = a.db_dir
    if not db_dir:
        cands = find_db_candidates()
        if not cands:
            say("找不到微信的数据目录。请在微信里「设置 → 文件管理」查看存放位置，然后用 --db-dir <...\\xwechat_files\\你的账号\\db_storage> 重跑。")
            return 2
        if len(cands) > 1:
            say("找到多个微信账号目录（最近有消息写入的在前），请用 --db-dir 指定要用的那个：")
            for c in cands:
                say(f"  {c['path']}")
            return 2
        db_dir = cands[0]["path"]
    if not os.path.isdir(db_dir):
        say(f"--db-dir 指向的目录不存在：{db_dir}")
        return 2
    say(f"微信数据目录：{db_dir}")

    # 2 文件、venv、config
    try:
        copied = copy_upstream(dst)
        say(f"  上游文件：复制 {len(copied)} 个（{', '.join(copied) or '已是最新'}）")
        py = ensure_venv(dst, a.pip_index)
    except (FileNotFoundError, RuntimeError, OSError) as e:
        say(str(e))
        return 2
    miss = check_imports(py)
    if miss:
        say(f"依赖装完了但这些还是 import 不了：{', '.join(miss)}。silk-python 在 Windows 上缺 VC++ 运行库时会这样，装 Microsoft Visual C++ Redistributable 后重跑。")
        return 2
    wrote, cur = write_config(dst, db_dir, force=a.force_config)
    say(f"  config.json：{'已写入' if wrote else '已有，没动'}（db_dir={cur}）")
    if cur and os.path.normcase(os.path.normpath(cur)) != os.path.normcase(os.path.normpath(db_dir)):
        say("  注意：已有的 config.json 指向另一个目录，和这次选的不同。要换就加 --force-config。")

    # 3 密钥
    rep = keys_report(dst)
    if a.skip_keys:
        say("跳过取密钥（--skip-keys）。")
    elif keys_complete(rep) and not a.force_keys:
        say(f"  密钥：已有 {rep['keys']} 个，消息库都有，不重取（要重取加 --force-keys）。")
    else:
        run = weixin_running()
        if run is False:
            say("PC 微信没在运行：先登录并保持开着，再重跑。")
            return 2
        adm = is_admin()
        say(f"取密钥：要读 Weixin.exe 的进程内存；当前{'是' if adm else '不是'}管理员窗口。" + ("" if adm else "先用当前权限试，被拦就用管理员窗口重跑并加 --force-keys。"))
        rc = run_key_scan(dst, py)
        rep = keys_report(dst)
        if rc != 0 or not keys_complete(rep):
            say("没取全密钥：" + ("" if rep["exists"] else "all_keys.json 没生成。") + (f"缺密钥的消息库：{', '.join(rep['message_missing'])}。" if rep["message_missing"] else ""))
            if not adm:
                say("当前不是管理员：请右键 PowerShell →「以管理员身份运行」，再跑一次本脚本并加 --force-keys。")
            return 3
        say(f"  密钥：{rep['keys']} 个，消息库 {len(rep['message_keyed'])} 个都有。")

    # 4 自检
    if not a.skip_keys:
        p = probe(dst, py)
        if "error" in p:
            say("自检没过：" + p["error"])
            return 3
        say(f"自检通过：联系人 {p.get('contacts')} 个，会话 {p.get('sessions')} 个，消息库 {p.get('message_dbs')} 个，微信{'在' if p.get('weixin_running') else '没'}运行。")

    say("\n准备好了。把下面这段合并进 Daily Pilot 的配置（~/.config/personal-record/config.json；Windows 上在 %USERPROFILE%\\.config\\personal-record\\config.json）：")
    say(config_snippet(dst, a.remote))
    say("\n然后在 Daily Pilot 那边跑：python wechat_line/run_line.py --check --live")
    return 0


if __name__ == "__main__":
    sys.exit(main())
