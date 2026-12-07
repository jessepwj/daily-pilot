#!/usr/bin/env python3
"""run_tests：一条命令跑完整理的全部测试（skel、tl、sched、smoke 四个包，加手机端 scripts/test_*.py、pcline/test_*.py、wechat_line/tests），改代码、上线前后用。

  cd scripts && python3 run_tests.py [skel|tl|sched|smoke|phone|pcline|wechat] [--real-env]

每个测试文件用 python3 -m 单独跑（它们都在临时目录里跑、不调模型、不发消息），
逐个打印 ✓/✗ 和秒数，失败的打印最后 20 行输出；有失败退出码 1。不给组名就全部跑。
默认按「新机器条件」跑：每个测试进程用一个空的临时 HOME、数据目录指向临时目录、清掉所有 PR__ / PR_CONFIG / SKEL_ / QUERY_ / PHONE_ 开头的环境变量，
所以不读这台机器上的个人配置和数据，跑出来的结果在别人的电脑上也一样。要在这台机器的真实环境里跑（比如核对和作者自己的数据对得上）加 --real-env，
需要真实数据的几组测试在没有数据时自己跳过并说明。
另外 adb、codex 在 PATH 最前面放了桩（--real-env 除外）：测试不会碰真手机、真 Codex；设环境变量 RIZHI_STUB_LOG=<文件> 可以看哪组测试调了它们。"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GROUPS = ("skel", "tl", "sched", "smoke", "phone", "pcline", "wechat")
ROOT = os.path.dirname(HERE)
CLEAN_PREFIXES = ("PR__", "SKEL_", "QUERY_", "PHONE_", "PCLINE_", "WXL_", "KBINDEX_")


def clean_env(home, data):
    """新机器条件的环境变量：保留 PATH 等系统变量，去掉所有会影响配置的，HOME 和数据目录指到临时目录。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(CLEAN_PREFIXES) and k not in ("PR_CONFIG", "PR_LEGACY", "HOME", "USERPROFILE")}
    env.update({"HOME": home, "USERPROFILE": home, "PR_LEGACY": "0", "PR__PATHS__DATA_ROOT": data})
    return env


STUB_TOOLS = ("adb", "codex")      # 测试期间用桩顶替的外部命令：在连着真手机、装了真 Codex 的机器上跑测试，不能碰它们（要测「没有它」的路径，桩一律报失败）


def needs_repo_level(args, cwd) -> bool:
    """这组测试要不要 Daily Pilot 仓库根的东西：sched、smoke 包里的，或源码里用到 full.py / sched 包的。"""
    mod = next((a for a in args if a != "-m" and not a.startswith("-")), "")
    if mod.startswith(("sched.", "smoke.")):
        return True
    path = mod if mod.endswith(".py") else os.path.join(cwd, mod.replace(".", os.sep) + ".py")
    if not os.path.isfile(path):
        path = os.path.join(HERE, mod.replace(".", os.sep) + ".py")
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return False
    return bool(re.search(r"full\.py|from sched|import sched|from sched\.|sched\.testkit", text))


def make_stubs(bin_dir):
    """在 bin_dir 里放 adb、codex 的桩（sh 和 cmd 各一份），放在 PATH 最前面；每次被调用报一句失败，设了 RIZHI_STUB_LOG 就记一行（谁在什么测试里调了它）。"""
    os.makedirs(bin_dir, exist_ok=True)
    for name in STUB_TOOLS:
        sh = os.path.join(bin_dir, name)
        with open(sh, "w", encoding="utf-8", newline="\n") as f:
            f.write(f'#!/bin/sh\n[ -n "$RIZHI_STUB_LOG" ] && echo "$RIZHI_TEST_NAME {name} $*" >> "$RIZHI_STUB_LOG"\necho "{name}: 测试用的桩，不连真设备、不调真工具" >&2\nexit 127\n')
        os.chmod(sh, 0o755)
        with open(os.path.join(bin_dir, name + ".cmd"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f'@echo off\r\necho {name}: stub for tests 1>&2\r\nexit /b 127\r\n')


def main(argv):
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    for st in (sys.stdout, sys.stderr):                # 结果里有中文和 ✓ ✗：控制台/管道的默认编码装不下时（Windows 的 cp1252、GBK）不能崩
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    # 各测试组都当 UTF-8 模式跑（和 daily-pilot full run 起脚本时一样：runner 会设 PYTHONUTF8=1）；测试里有中文输出、中文文件。
    # full.py 自己在默认编码下能不能跑，由 python scripts/sched/smoke.py 单独测（它不设这个变量）
    os.environ["PYTHONUTF8"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    real = "--real-env" in argv
    groups = [g for g in argv if g in GROUPS] or list(GROUPS)
    # 每项：(显示名, 命令, 工作目录)。skel/tl/sched/smoke 是包，用 -m 跑；手机端、电脑线、微信线的测试是脚本
    mods = []
    for g in groups:
        if g in ("skel", "tl", "sched", "smoke"):
            mods += [(f"{g}.{os.path.basename(p)[:-3]}", ["-m", f"{g}.{os.path.basename(p)[:-3]}"], HERE)
                     for p in sorted(glob.glob(os.path.join(HERE, g, "test_*.py")))]
        elif g == "phone":
            mods += [(f"phone.{os.path.basename(p)[:-3]}", [p], HERE) for p in sorted(glob.glob(os.path.join(HERE, "test_*.py")))]
        elif g == "pcline":
            mods += [(f"pcline.{os.path.basename(p)[:-3]}", ["-m", "unittest", "-q", os.path.basename(p)[:-3]], os.path.join(ROOT, "pcline"))
                     for p in sorted(glob.glob(os.path.join(ROOT, "pcline", "test_*.py")))]
        elif g == "wechat":
            # Daily Pilot 仓库里微信线在 <根>/wechat_line；作者的知识库里在 <知识库>/scripts/wechat_line（phone-lab 的上一级的 scripts 下）
            line = next((d for d in (os.path.join(ROOT, "wechat_line"), os.path.join(os.path.dirname(ROOT), "scripts", "wechat_line"))
                         if os.path.isfile(os.path.join(d, "tests", "run_tests.py"))), None)
            if line:
                mods.append(("wechat.tests", [os.path.join(line, "tests", "run_tests.py")], os.path.dirname(line)))
    bad = []
    stubs = tempfile.mkdtemp(prefix="dpfull-stubs-")
    make_stubs(stubs)
    repo_level = os.path.isfile(os.path.join(ROOT, "full.py"))       # Daily Pilot 仓库根有 full.py；作者知识库里的 phone-lab 没有
    skipped = 0
    for m, args, cwd in mods:
        if not repo_level and needs_repo_level(args, cwd):
            skipped += 1
            print(f"- {m}（跳过：要 Daily Pilot 仓库根的 full.py，这个目录里没有，只在 Daily Pilot 仓库里跑）", flush=True)
            continue
        t0 = time.time()
        tmp = tempfile.mkdtemp(prefix="dpfull-test-")
        try:
            if real:
                env = None
            else:
                os.makedirs(os.path.join(tmp, "home"))
                os.makedirs(os.path.join(tmp, "data"))
                env = clean_env(os.path.join(tmp, "home"), os.path.join(tmp, "data"))
                env["PATH"] = stubs + os.pathsep + env.get("PATH", "")
                env["RIZHI_TEST_NAME"] = m
            r = subprocess.run([sys.executable, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env=env)
            ok, out = r.returncode == 0, (r.stdout or "") + (r.stderr or "")
        except subprocess.TimeoutExpired:
            ok, out = False, "超过 600 秒没跑完"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print(f"{'✓' if ok else '✗'} {m}（{time.time() - t0:.1f} 秒）", flush=True)
        if not ok:
            bad.append(m)
            lines = out.strip().splitlines()
            tail = lines[-20:]
            marks = [l for l in lines[:-20] if l.lstrip().startswith(("失败", "✗", "FAIL", "ERROR", "AssertionError")) or "Error:" in l][:30]   # 失败的那几行常在 20 行之前，一并带上（CI 日志里只有这些）
            print("   " + "\n   ".join(marks + (["   ……"] if marks else []) + tail), flush=True)
    shutil.rmtree(stubs, ignore_errors=True)
    print(f"\n{len(mods) - skipped - len(bad)}/{len(mods) - skipped} 组通过" + (f"（另有 {skipped} 组跳过）" if skipped else "") + (f"；失败：{'、'.join(bad)}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
