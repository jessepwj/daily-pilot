#!/usr/bin/env python3
"""glasses_ctl：从 Mac 远程管手机上的 GlassCam（走 adb，Tailscale 也行）。

  PHONE_ID=main python3 scripts/glasses_ctl.py status          状态、最近日志
  PHONE_ID=main python3 scripts/glasses_ctl.py log [N]         最近 N 行日志（默认 40，不含眼镜心跳噪声）
  PHONE_ID=main python3 scripts/glasses_ctl.py cfg             看当前配置
  PHONE_ID=main python3 scripts/glasses_ctl.py set k=v [k=v…]  改配置（合并写回；值按 JSON 解析，如 ivl_work_sec=900 at_home_stop=true 'home_ssids=["a","b"]'）
  PHONE_ID=main python3 scripts/glasses_ctl.py kick            立刻跑一轮（广播 Tick，锁屏也行；程序没在跑时也能拉起）
  PHONE_ID=main python3 scripts/glasses_ctl.py shoot-now       立即拍一张
  PHONE_ID=main python3 scripts/glasses_ctl.py transfer-now    立即传一次
  PHONE_ID=main python3 scripts/glasses_ctl.py pause 90        暂停 90 分钟（0 取消暂停）
  PHONE_ID=main python3 scripts/glasses_ctl.py install         装最新 apk（<App 源码目录>/deploy.sh，会授权并拉起）

配置字段见 App 源码里的 Cfg.java（<App 源码目录>/src 下按文件名找；App 源码目录 = 配置 phone.app_source_dir）。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phonelab import DEV  # noqa: E402
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402

ADB = prconfig.tool("adb")
PKG = PC.app_package()
PD = PC.app_files_dir()


def sh(cmd, timeout=60):
    r = subprocess.run([ADB, "-s", DEV, "shell", cmd], capture_output=True, timeout=timeout)
    return r.stdout.decode("utf-8", errors="replace")


def read_cfg():
    out = sh(f"cat {PD}/config.json 2>/dev/null")
    try:
        return json.loads(out)
    except ValueError:
        return {}


def write_cfg(cfg):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        path = f.name
    subprocess.run([ADB, "-s", DEV, "push", path, f"{PD}/config.json"], capture_output=True, timeout=60)
    os.remove(path)


def kick():
    sh(f"am broadcast -n {PKG}/.Tick >/dev/null 2>&1")


def cmd_status():
    print(sh(f"cat {PD}/status.json"))
    print(sh(f"grep -v '<- 73' {PD}/{PC.app_log_name()} | tail -12 | cut -c1-200"))


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 1
    PC.need_phone("glasses_ctl")
    c = a[0]
    if c == "status":
        cmd_status()
    elif c == "log":
        n = int(a[1]) if len(a) > 1 else 40
        print(sh(f"grep -v '<- 73' {PD}/{PC.app_log_name()} | tail -{n} | cut -c1-220"))
    elif c == "cfg":
        print(json.dumps(read_cfg(), ensure_ascii=False, indent=1))
    elif c == "set":
        cfg = read_cfg()
        for kv in a[1:]:
            k, _, v = kv.partition("=")
            try:
                cfg[k] = json.loads(v)
            except ValueError:
                cfg[k] = v
        write_cfg(cfg)
        print(json.dumps(cfg, ensure_ascii=False, indent=1))
    elif c in ("shoot-now", "transfer-now"):
        cfg = read_cfg()
        cfg[c.replace("-", "_")] = True
        write_cfg(cfg)
        kick()
    elif c == "kick":
        kick()
    elif c == "pause":
        mins = int(a[1]) if len(a) > 1 else 60
        cfg = read_cfg()
        cfg["pause_until_ms"] = int(time.time() * 1000) + mins * 60_000 if mins > 0 else 0
        write_cfg(cfg)
        kick()
    elif c == "install":
        bash = shutil.which("bash")
        if not bash:
            print("找不到 bash：deploy.sh 是 bash 脚本。Windows 上先装 Git for Windows（自带 Git Bash）再试，或者自己 adb install 编好的 apk。")
            return 1
        here = PC.app_source_dir()
        subprocess.run([bash, os.path.join(here, "deploy.sh"), DEV], env=dict(os.environ, ADB=ADB))    # 第一个参数 = adb 序列号或 ip:端口
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
