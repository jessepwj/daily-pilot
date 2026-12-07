#!/usr/bin/env python3
"""test_agent：「方式 B：心跳会话」的离线测试（2026-10-17 加）。不调任何模型（claude、codex 都换成假函数 / 假子进程），不发飞书，不动 launchd，
全部在临时目录里：时间线、理解目录、日志和锁目录都换成临时的，不碰外接硬盘上的正式目录和 ~/.local/state/daily-pilot-full。

覆盖：
  一、skel/llm.py 的 file 后端：没回答写请求并抛 AgentPending（except Exception 接不住）、有回答返回 ok、键稳定（提示词变了键才变）、带图列路径、读文件的步骤写明可读目录、
      同一份材料第二次请求另起 -r2、SKEL_AGENT_FALLBACK 兜底（换成假后端）、SKEL_LLM_BACKEND 只覆盖 run() 不改 step_cfg()、方式 A（不设环境变量）不变。
  二、AgentPending 从 ThreadPoolExecutor 的多个任务里抛出：所有任务都写了请求，主线程收到的是 AgentPending。
  三、skel/photos.py：看图一批在等回答时其余批照常写请求（先 submit 再取结果，不用 ex.map）、已答的批马上存了缓存；手动拍的 look_manual 同理。
  四、understand.py：收到 AgentPending 写 pending.json、退出码 4、不写 stop、不进 fail；--from-step 前面的步骤不跑；并行步骤都写请求；回答在了接着跑。
  五、run_understand.py：run_config 读取、--runner 覆盖、session 只给 understand 加环境变量、返回 4 写 state.json 不发布不发提醒、--agent-resume 的各种情况；方式 A 命令不变。
  六、skel/retry_unpublished.py：有 state.json 时命令变成 --agent-resume --runner cli 并带两个环境变量。
  七、skel/agent_step.py：status 的退出码、next 等活、resume。
  八、codex_cmd 拼出的命令（以及 `codex exec --help` 里确实有这些参数；只看 help，不调模型）。

  cd scripts && python3 skel/test_agent.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import concurrent.futures as cf
import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="test_agent_")
TLR = os.path.join(TMP, "tl")                         # 假的「时间线」目录
UND = os.path.join(TLR, "理解")
STATE = os.path.join(TMP, "state")                    # 假的 ~/.local/state/daily-pilot-full（日志、锁）
os.environ["SKEL_TL_ROOT"] = TLR                      # 必须在 import 之前
os.environ["SKEL_UNDERSTAND_ROOT"] = UND
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
# 手机清单：每台新机器都没有，测试自带一份假的（有手机，run_understand 才会排拉取、转写这些手机步骤）
os.makedirs(TMP, exist_ok=True)
with open(os.path.join(TMP, "devices.json"), "w", encoding="utf-8") as _f:
    json.dump({"main": {"name": "测试机", "label": "Test-Phone", "usb": "TESTSERIAL0001", "ts_ip": "", "lan": None, "size": [1080, 2400], "suffix": "_main"}}, _f)
os.environ["PR__DEVICES__FILE"] = os.path.join(TMP, "devices.json")
for _k in ("SKEL_LLM_BACKEND", "SKEL_AGENT_DIR", "SKEL_AGENT_FALLBACK", "SKEL_FEATURES"):
    os.environ.pop(_k, None)

import imgtools  # noqa: E402
import run_understand as RU  # noqa: E402
import understand as U  # noqa: E402
from skel import agent_step as AS  # noqa: E402
from skel import features  # noqa: E402
from skel import llm  # noqa: E402
from skel import photos as PH  # noqa: E402
from skel import retry_unpublished as RT  # noqa: E402

FAILS = []
RU.LOG_DIR = STATE
os.makedirs(STATE, exist_ok=True)
RU.DISK = "/"                                         # os.path.ismount("/") 为真：不依赖外接硬盘
DAY = "2026-10-16"


def check(name, ok, detail=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def jread(p):
    return json.load(open(p, encoding="utf-8"))


def setenv(**kw):
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def pending_of(fn, *a, **kw):
    """调 fn，返回抛出的 AgentPending；没抛返回 None。"""
    try:
        fn(*a, **kw)
    except llm.AgentPending as e:
        return e
    return None


@contextlib.contextmanager
def quiet():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        yield buf


# ====================================================================== 一、file 后端
print("== 一、file 后端")
check("AgentPending 继承 BaseException、不是 Exception", issubclass(llm.AgentPending, BaseException) and not issubclass(llm.AgentPending, Exception))

A1 = os.path.join(TMP, "agent1")
setenv(SKEL_LLM_BACKEND="file", SKEL_AGENT_DIR=A1)
llm.reset_agent_state()
swallowed = []


def swallow_like_understand(*a, **kw):
    """像 understand.py / photos.py 里那些 `except Exception`：失败就降级。"""
    try:
        return llm.run(*a, **kw)
    except Exception as e:  # noqa: BLE001
        swallowed.append(e)
        return None


e1 = pending_of(swallow_like_understand, "block", "提示词ABC：请整理这一块", cwd=TMP)
check("file 后端没有回答：抛 AgentPending，`except Exception` 接不住它（没被吞）", isinstance(e1, llm.AgentPending) and not swallowed)
req1 = e1.request_path if e1 else ""
check("请求文件在 SKEL_AGENT_DIR 下，名字是 <步骤>-<键>.request.md，AgentPending 带着 step、key、request_path",
      e1 and e1.step == "block" and req1 == os.path.join(A1, f"block-{e1.key}.request.md") and os.path.isfile(req1) and len(e1.key) == 16, str(req1))
txt = read(req1)
resp1 = os.path.join(A1, f"block-{e1.key}.response.md")
sysmsg = llm.system_prompt()
BC, PC = llm.step_cfg("block"), llm.step_cfg("photos")
check("请求里有：系统提示、用户消息（提示词）、回答文件的绝对路径、交付要求（只写回答、JSON 只写一个对象）",
      sysmsg in txt and "提示词ABC：请整理这一块" in txt and resp1 in txt and "只写回答" in txt and "只写一个 JSON 对象，不要代码块" in txt and "===== 系统提示 =====" in txt and "===== 用户消息 =====" in txt)
check(f"请求里写了原本配置的模型和强度（block：{BC['model']}、{BC['effort']}），不需要读文件，没有图片", BC["model"] in txt and BC["effort"] in txt and "不需要读文件" in txt and "图片：没有" in txt)
check("请求里说明系统提示里的「不要尝试写文件」在方式 B 是例外", "例外" in txt and "不要尝试写文件" in txt)
check("本进程的等回答清单里有它（pending_requests）：步骤、键、请求和回答路径、建议模型", [(r["step"], r["key"], r["request"], r["response"], r["model"], r["effort"]) for r in llm.pending_requests()]
      == [("block", e1.key, req1, resp1, BC["model"], BC["effort"])])
mt = os.path.getmtime(req1)
e1b = pending_of(llm.run, "block", "提示词ABC：请整理这一块", cwd=TMP)       # 同一进程第二次 → -r2，不是同一个文件（下面单独测）；这里先换个新进程再来一次看「已有就不重写」
llm.reset_agent_state()
e1c = pending_of(llm.run, "block", "提示词ABC：请整理这一块", cwd=TMP)
check("新进程里同样的输入：键一样，请求文件已经有就不重写（mtime 不变）", e1c and e1c.key == e1.key and os.path.getmtime(req1) == mt)

# 有回答
open(resp1 + ".tmp", "w", encoding="utf-8").write("半截回答")             # 回答的人先写 .tmp：不算
llm.reset_agent_state()
check("回答写到 .tmp 还没改名：不算答了（仍抛 AgentPending）", pending_of(llm.run, "block", "提示词ABC：请整理这一块", cwd=TMP) is not None)
with open(resp1, "w", encoding="utf-8") as f:
    f.write("  \n   ")
llm.reset_agent_state()
check("回答文件只有空白：不算答了", pending_of(llm.run, "block", "提示词ABC：请整理这一块", cwd=TMP) is not None)
with open(resp1, "w", encoding="utf-8") as f:
    f.write("\n## 这一块的笔记\n他在开会。\n\n")
llm.reset_agent_state()
res = llm.run("block", "提示词ABC：请整理这一块", cwd=TMP)
check("有回答（去掉空白后非空）：返回 ok，result 是回答内容（去掉首尾空白）", res["ok"] and res["result"] == "## 这一块的笔记\n他在开会。" and res["error"] == "")
check("有回答：cost、token 都是 0，seconds 是数，backend 写 file，model/effort 写配置里的", res["cost"] == 0 and res["input_tokens"] == 0 and res["output_tokens"] == 0 and res["cache_read"] == 0
      and res["cache_create"] == 0 and isinstance(res["seconds"], float) and res["backend"] == "file" and res["model"] == BC["model"] and res["effort"] == BC["effort"])

# 键稳定、提示词变了键变
sysm = llm.system_prompt()
k = lambda *a, **kw: llm.agent_key(*a, **kw)
base_key = k("block", "P", [], "", sysm)
check("键：同样的输入多次算都一样（16 位十六进制）", base_key == k("block", "P", [], "", sysm) and len(base_key) == 16 and all(c in "0123456789abcdef" for c in base_key))
check("键：提示词变了键就变；步骤名、tail、系统提示变了键也变", len({base_key, k("block", "P2", [], "", sysm), k("cross", "P", [], "", sysm), k("block", "P", [], "收尾", sysm), k("block", "P", [], "", sysm + "x")}) == 5)
img_a, img_b = os.path.join(TMP, "a.jpg"), os.path.join(TMP, "b.jpg")
open(img_a, "wb").write(b"a" * 100)
open(img_b, "wb").write(b"b" * 200)
imgs = [("【第 1 张｜08:10:00】", img_a), ("【第 2 张｜08:12:00】", img_b)]
kimg = k("photos", "P", imgs, "t", sysm)
open(img_a, "wb").write(b"a" * 101)
check("键：带图时，图的说明文字、路径、文件大小都算（大小变了键就变；说明文字变了、少一张也变）",
      kimg != k("photos", "P", imgs, "t", sysm) and k("photos", "P", imgs, "t", sysm) != k("photos", "P", [("【第 1 张】", img_a), imgs[1]], "t", sysm) and k("photos", "P", imgs[:1], "t", sysm) != k("photos", "P", imgs, "t", sysm))
check("键：和 understand.py 的 hash_of 同一种做法（sha256 前 16 位，段间加 \\x00）", llm.hash_of("a", 1, "三") == U.hash_of("a", 1, "三"))
llm.reset_agent_state()
e2 = pending_of(llm.run, "block", "提示词ABC：改了一个字", cwd=TMP)
check("run()：提示词变了 → 另起一个请求（键不同，新文件），旧回答不会被误用", e2 and e2.key != e1.key and os.path.isfile(e2.request_path) and e2.request_path != req1)

# 带图
llm.reset_agent_state()
e3 = pending_of(llm.run, "photos", "看这两张图", cwd=TMP, images=imgs, tail="现在只回一个 JSON 对象。")
t3 = read(e3.request_path)
check("带图：请求里按顺序列出每张图的说明文字和绝对路径、写明张数和「用读图工具逐张打开」、最后是 tail",
      "2 张" in t3 and imgs[0][0] in t3 and imgs[1][0] in t3 and os.path.abspath(img_a) in t3 and os.path.abspath(img_b) in t3 and "读图工具" in t3 and t3.index(imgs[0][0]) < t3.index(imgs[1][0])
      and t3.rstrip().endswith("现在只回一个 JSON 对象。") and "photos" in t3 and "haiku" in t3)
# 读文件的步骤
llm.reset_agent_state()
e4 = pending_of(llm.run, "cross", "跨线串联", cwd=TMP, add_dirs=["/数据/个人记录"])
t4 = read(e4.request_path)
check("给工具的步骤（cross）：请求里写「可以读文件」、工具名和可读目录（工作目录在前，再是原料根目录）", "可以读文件" in t4 and "Read" in t4 and "Grep" in t4 and f"可以读这些目录：{TMP}、/数据/个人记录" in t4 and "不需要读文件" not in t4)
# 不给 SKEL_AGENT_DIR：<cwd>/_agent
setenv(SKEL_AGENT_DIR=None)
wd5 = os.path.join(TMP, "workday")
os.makedirs(wd5)
llm.reset_agent_state()
e5 = pending_of(llm.run, "plan", "分块", cwd=wd5)
check("没有 SKEL_AGENT_DIR：请求放在 <cwd>/_agent/", e5 and os.path.dirname(e5.request_path) == os.path.join(wd5, "_agent") and llm.agent_dir(wd5) == os.path.join(wd5, "_agent"))
setenv(SKEL_AGENT_DIR=A1)

# 同一份材料同一进程第二次请求 → -r2
llm.reset_agent_state()
e6a = pending_of(llm.run, "photos", "同一批图", cwd=TMP, images=imgs)
e6a_resp = e6a.request_path.replace(".request.md", ".response.md")
open(e6a_resp, "w", encoding="utf-8").write("不是 JSON 的坏回答")
llm.reset_agent_state()
r6a = llm.run("photos", "同一批图", cwd=TMP, images=imgs)                  # 新进程第 1 次：读到坏回答
e6b = pending_of(llm.run, "photos", "同一批图", cwd=TMP, images=imgs)       # 第 2 次（photos.py 解析失败后重问）：另起 -r2
check("同一份材料第 2 次请求：键带 -r2、是另一个文件；第 1 次读到的是原来的回答", r6a["ok"] and r6a["result"] == "不是 JSON 的坏回答" and e6b and e6b.key == e6a.key + "-r2" and e6b.request_path != e6a.request_path)
t6 = read(e6b.request_path)
check("-r2 的请求里写明「第 2 次请求」和上一次的回答文件（没能用，请重答）", "第 2 次请求" in t6 and e6a_resp in t6 and "没能用" in t6)
open(e6b.request_path.replace(".request.md", ".response.md"), "w", encoding="utf-8").write('{"photos": []}')
llm.reset_agent_state()
r6c = llm.run("photos", "同一批图", cwd=TMP, images=imgs)
r6d = llm.run("photos", "同一批图", cwd=TMP, images=imgs)
e6e = pending_of(llm.run, "photos", "同一批图", cwd=TMP, images=imgs)
check("新进程里按同样的顺序：第 1 次读原回答、第 2 次读 -r2 的回答、第 3 次另起 -r3", r6c["result"] == "不是 JSON 的坏回答" and r6d["result"] == '{"photos": []}' and e6e and e6e.key.endswith("-r3"))

# 兜底 SKEL_AGENT_FALLBACK
llm.reset_agent_state()
fb_calls = []


def fake_claude(prompt, sc, cfg, cwd, add_dirs, images=(), tail=""):
    fb_calls.append((prompt, sc["model"], len(images), tail))
    return {"ok": True, "result": "命令行补的回答", "cost": 0.5, "input_tokens": 10, "output_tokens": 5}


old_claude = llm._run_claude
llm._run_claude = fake_claude
setenv(SKEL_AGENT_FALLBACK="claude")
before = set(os.listdir(A1))
res7 = llm.run("block", "没人答的提示词", cwd=TMP)
new7 = set(os.listdir(A1)) - before
check("SKEL_AGENT_FALLBACK=claude：没有回答 → 不抛，改调命令行后端；返回里 backend 写实际用的（claude）", res7["ok"] and res7["result"] == "命令行补的回答" and res7["backend"] == "claude" and res7["cost"] == 0.5 and len(fb_calls) == 1)
check("兜底：不写请求文件；调成功的结果存成回答文件（下次重放不再花钱）", not any(n.endswith(".request.md") for n in new7) and len([n for n in new7 if n.endswith(".response.md")]) == 1
      and read(os.path.join(A1, [n for n in new7 if n.endswith(".response.md")][0])).strip() == "命令行补的回答")
llm.reset_agent_state()
res7b = llm.run("block", "没人答的提示词", cwd=TMP)
check("兜底：重放时读到存下的回答，不再调命令行（backend 写 file）", res7b["result"] == "命令行补的回答" and res7b["backend"] == "file" and len(fb_calls) == 1)
llm.reset_agent_state()
res7c = llm.run("block", "提示词ABC：请整理这一块", cwd=TMP)       # 前面写好了 resp1
check("兜底：会话已经答了的直接用，不调命令行", res7c["result"] == "## 这一块的笔记\n他在开会。" and res7c["backend"] == "file" and len(fb_calls) == 1)
llm._run_claude = lambda *a, **kw: {"ok": False, "error": "模型出错"}
res7d = llm.run("block", "另一个没人答的提示词", cwd=TMP)
check("兜底：命令行后端出错 → 如实返回失败（ok False，backend 写 claude），不抛 AgentPending", not res7d["ok"] and res7d["error"] == "模型出错" and res7d["backend"] == "claude")
setenv(SKEL_AGENT_FALLBACK="nosuch")
res7e = llm.run("block", "又一个没人答的提示词", cwd=TMP)
check("兜底变量写错 → 失败并说明（不悄悄走别的路）", not res7e["ok"] and "SKEL_AGENT_FALLBACK" in res7e["error"])
setenv(SKEL_AGENT_FALLBACK=None)
llm._run_claude = old_claude

# SKEL_LLM_BACKEND 只覆盖 run()，不改 step_cfg()
setenv(SKEL_LLM_BACKEND="file")
check("SKEL_LLM_BACKEND=file：step_cfg() 还是配置里的 claude（块缓存键里的 sc['backend'] 不变）", llm.step_cfg("block")["backend"] == "claude" and llm.step_cfg("photos")["backend"] == "claude"
      and llm.step_cfg("block", llm.load_config()) == {**llm.load_config()["default"], **llm.load_config()["steps"]["block"]})
calls_c = []
llm._run_claude = lambda prompt, sc, cfg, cwd, add_dirs, images=(), tail="": calls_c.append(sc["backend"]) or {"ok": True, "result": "来自 claude"}
setenv(SKEL_LLM_BACKEND="claude")
r8 = llm.run("block", "覆盖成 claude", cwd=TMP)
check("SKEL_LLM_BACKEND=claude：run() 用 claude，返回的 backend 写实际用的", r8["backend"] == "claude" and r8["result"] == "来自 claude")
setenv(SKEL_LLM_BACKEND="bogus")
r9 = llm.run("block", "x", cwd=TMP)
check("SKEL_LLM_BACKEND 写错：失败并说明来自环境变量", not r9["ok"] and "SKEL_LLM_BACKEND" in r9["error"] and "bogus" in r9["error"])
setenv(SKEL_LLM_BACKEND=None)
calls_c.clear()
r10 = llm.run("block", "不设环境变量", cwd=TMP)
check("方式 A：不设环境变量 → 走配置里的 claude，返回字段和以前一样（backend claude，model/effort 照配置）", calls_c == ["claude"] and r10["backend"] == "claude" and r10["model"] == BC["model"] and r10["effort"] == BC["effort"]
      and r10["ok"] and set(llm.RESULT_KEYS) <= set(r10) and r10["images"] == 0)
llm._run_claude = old_claude
setenv(SKEL_LLM_BACKEND="file")

# ====================================================================== 二、AgentPending 从线程池里抛出
print("== 二、线程池")
A2 = os.path.join(TMP, "agent2")
setenv(SKEL_AGENT_DIR=A2, SKEL_LLM_BACKEND="file")
llm.reset_agent_state()
swallowed2 = []


def worker(i):
    try:
        return llm.run("block", f"块 {i} 的提示词", cwd=TMP)
    except Exception as e:  # noqa: BLE001   像 step_block 收集每块异常的 except Exception
        swallowed2.append(e)
        return None


got = None
try:
    with cf.ThreadPoolExecutor(2) as ex:                         # 6 个任务、2 个 worker：排队的也要写出请求
        futs = [ex.submit(worker, i) for i in range(6)]
        for f in cf.as_completed(futs):
            f.result()
except llm.AgentPending as e:
    got = e
reqs = sorted(n for n in os.listdir(A2) if n.endswith(".request.md"))
check("6 个任务各自要一个回答：主线程收到的是 AgentPending（f.result() 在主线程重新抛出）", isinstance(got, llm.AgentPending) and got.step == "block")
check("所有 6 个任务都写出了请求（with 退出时等排队的做完），worker 里的 except Exception 没吞掉", len(reqs) == 6 and not swallowed2 and len(llm.pending_requests()) == 6)
# 部分已答：只有没答的写请求
for r in reqs[:2]:
    open(os.path.join(A2, r.replace(".request.md", ".response.md")), "w", encoding="utf-8").write("答了")
llm.reset_agent_state()
with cf.ThreadPoolExecutor(2) as ex:
    futs = [ex.submit(lambda i=i: pending_of(llm.run, "block", f"块 {i} 的提示词", cwd=TMP) or "ok") for i in range(6)]
    outs = [f.result() for f in futs]
check("2 个已答、4 个没答：4 个抛 AgentPending（每个线程各抛各的），2 个正常返回", sum(1 for o in outs if isinstance(o, llm.AgentPending)) == 4 and outs.count("ok") == 2 and len(llm.pending_requests()) == 4)

# ====================================================================== 三、photos.py
print("== 三、photos.py（先 submit 再取结果；已答的批马上存缓存）")


def make_jpg(path, w, h, seed):
    """合成一张有纹理的 JPEG（先写 PPM 再用 sips 转；和 test_photos 一样）。"""
    rnd = random.Random(seed)
    rows, blocks = [], []
    for y in range(h):
        if y % 16 == 0:
            blocks = [rnd.randrange(30, 226) for _ in range(w // 16 + 1)]
        rows.append([(blocks[x // 16] + (x * 7 + y * 3) % 13 - 6,) * 3 for x in range(w)])
    ppm = path + ".ppm"
    with open(ppm, "wb") as f:
        f.write(f"P6 {w} {h} 255\n".encode())
        for row in rows:
            f.write(bytes(c for px in row for c in px))
    if shutil.which("sips"):
        subprocess.run(["sips", "-s", "format", "jpeg", ppm, "--out", path], capture_output=True, check=True)
    else:          # 没有 sips（Windows、Linux）：用 Pillow 转
        from PIL import Image
        with Image.open(ppm) as im:
            im.convert("RGB").save(path, "JPEG")
    os.remove(ppm)


def photo_reply(n=8):
    return json.dumps({"photos": [{"k": k, "usable": True, "inout": "室内", "place": "办公室", "place_detail": f"测试{k}", "doing": "对着电脑", "self_view": "无", "others": 0,
                                   "others_note": "", "texts": [], "same_as_prev": False, "change": ""} for k in range(1, n + 1)]}, ensure_ascii=False)


if shutil.which("sips") or imgtools._pillow():
    groot = os.path.join(TMP, "glasses")
    gday = "2099-02-03"
    rawd = os.path.join(groot, "原料", gday)
    os.makedirs(rawd)
    for k in range(30):
        t = 8 * 3600 + 10 * 60 + k * 120
        make_jpg(os.path.join(rawd, f"{t // 3600:02d}{t % 3600 // 60:02d}{t % 60:02d}_800.jpg"), 160, 120, 100 + k * 5)
    gout = os.path.join(TMP, "gout")
    setenv(SKEL_AGENT_DIR=None, SKEL_LLM_BACKEND="file")
    llm.reset_agent_state()
    with quiet():
        ep = pending_of(PH.run, gday, 86400, gout, root=groot, par=1, write_events=False, thumbs=False)
    pend = llm.pending_requests()
    check("photos.py：30 张图分 5 批，par=1 时第一批在等回答，其余 4 批也都写出了请求（没被 ex.map 取消）；抛出的是 AgentPending", isinstance(ep, llm.AgentPending) and len(pend) == 5
          and all(os.path.isfile(r["request"]) for r in pend) and os.path.dirname(pend[0]["request"]) == os.path.join(gout, "_agent"), str((ep, len(pend))))
    check(f"photos.py：请求按看图配置写（photos：{PC['model']}、{PC['effort']}、不读文件），带图并列出每张的说明文字", all(r["model"] == PC["model"] and r["effort"] == PC["effort"] and not r["tools"] and r["images"] >= 2 for r in pend)
          and "【第 1 张｜" in read(pend[0]["request"]))
    check("photos.py：什么都没答时没有写任何看图缓存", not [f for f in os.listdir(os.path.join(gout, "cache")) if f.startswith("photo_")])
    # 答前两个请求（答案里 k 超出这批张数的会被丢掉）
    sizes = {r["key"]: read(r["request"]).count("【第 ") for r in pend}
    answered = pend[:2]
    for r in answered:
        open(r["response"], "w", encoding="utf-8").write(photo_reply())
    llm.reset_agent_state()
    with quiet():
        ep2 = pending_of(PH.run, gday, 86400, gout, root=groot, par=1, write_events=False, thumbs=False)
    cached = [f for f in os.listdir(os.path.join(gout, "cache")) if f.startswith("photo_")]
    want_cached = sum(sizes[r["key"]] - 0 for r in answered)
    check("photos.py：部分批次答了：答了的批拿到回复后马上写了缓存（photo_<键>.json），没答的批仍在等（3 个请求）", isinstance(ep2, llm.AgentPending) and len(cached) == want_cached and len(llm.pending_requests()) == 3,
          f"缓存 {len(cached)} 张，应为 {want_cached}；等 {len(llm.pending_requests())} 个")
    for r in llm.pending_requests():
        open(r["response"], "w", encoding="utf-8").write(photo_reply())
    llm.reset_agent_state()
    with quiet():
        doc, tot = PH.run(gday, 86400, gout, root=groot, par=3, write_events=False, thumbs=False)
    check("photos.py：全答完后接着跑完：30 张都看了、没有失败、有场景、产物齐全（00_画面.json）", doc["n_failed"] == 0 and len(doc["photos"]) == 30 and doc["scenes"] and os.path.exists(os.path.join(gout, "00_画面.json"))
          and llm.pending_requests() == [])
    check("photos.py：已答的批第二次不用再读回答（缓存里有 14 张，这次 tot['cached'] 是 14）", tot["cached"] == want_cached, str(tot))
else:
    print("（没有 sips 也没有 Pillow，跳过 photos.run 的端到端测试）")

# look_manual：手动拍的一张一次调用
old_shrink, old_size = PH.shrink, PH.image_size
PH.shrink = lambda src, dst, *a, **k: (os.makedirs(os.path.dirname(dst), exist_ok=True), open(dst, "wb").write(b"x"), (100, 100, 1))[2]
PH.image_size = lambda p: (100, 100)
asked, mout = [], os.path.join(TMP, "mout")
os.makedirs(os.path.join(mout, "cache"), exist_ok=True)


def ask_pending(prompt, images, tail):
    asked.append(images[0][0])
    raise llm.AgentPending("photos_manual", f"k{len(asked)}", f"/x/{len(asked)}.request.md")


manual = [{"sha": f"{i:040x}", "source": "manual", "t": f"08:1{i}:00", "file": f"m{i}.jpg", "path": f"/x/m{i}.jpg", "s": 29000 + i} for i in range(5)]
tot_m = {"calls": 0, "cached": 0, "images": 0, "seconds": 0.0, "cost": 0.0, "in_tokens": 0, "out_tokens": 0, "failed": 0}
epm = pending_of(PH.look_manual, "2099-02-03", manual, mout, os.path.join(mout, "cache"), tot_m, ask=ask_pending, par=1, log=lambda s: None)
check("look_manual：手动拍的 5 张，par=1 时第一张在等回答，其余 4 张也都发出了请求（没被 ex.map 取消），抛 AgentPending", isinstance(epm, llm.AgentPending) and len(asked) == 5, str(len(asked)))
PH.shrink, PH.image_size = old_shrink, old_size

# ====================================================================== 四、understand.py
print("== 四、understand.py")
setenv(SKEL_AGENT_DIR=None, SKEL_LLM_BACKEND="file")
features.set_cli("edit")
STEP_NAMES = list(U.STEPS)


def drive_understand(day, mode, fakes, argv_extra=()):
    """跑 U.main()：U.FUNCS 里的步骤换成 fakes（没给的换成什么都不做、只记名字的）；返回 (跑过的步骤名, 退出码, 输出目录)。"""
    called = []

    def mk(name):
        def f(run):
            called.append(name)
            if name in fakes:
                return fakes[name](run)
            return None
        return f

    old = (U.FUNCS, sys.argv, U.core.need_disk)
    U.FUNCS = {n: mk(n) for n in old[0]}
    U.core.need_disk = lambda: None
    sys.argv = ["understand.py", day, "--mode", mode, *argv_extra]
    code = None
    try:
        with quiet():
            U.main()
    except SystemExit as e:
        code = e.code
    finally:
        U.FUNCS, sys.argv, U.core.need_disk = old
    return called, code, os.path.join(UND, day)


def block_like(prompts, par=2):
    """像 step_block：线程池里每块调 llm.run，worker 里 except Exception 收集失败。"""
    def fn(run):
        def one(p):
            try:
                return llm.run("block", p, cwd=run.out)["result"]
            except Exception as e:  # noqa: BLE001
                return f"失败 {e}"
        with cf.ThreadPoolExecutor(par) as ex:
            futs = [ex.submit(one, p) for p in prompts]
            return [f.result() for f in cf.as_completed(futs)]
    return fn


D1 = "2026-09-20"
llm.reset_agent_state()
called, code, od = drive_understand(D1, "night", {"block": block_like([f"第 {i} 块的提示词" for i in range(3)])}, ("--from-step", "block"))
pj = os.path.join(od, "_agent", "pending.json")
check("--from-step block：前面的步骤（material、voice、photos、plan）一个都不跑，只从 block 起（同一阶段的 other 一起跑）；block 在等回答时后面的阶段不跑", sorted(called) == ["block", "other"], str(called))
check("收到 AgentPending：退出码 4（AGENT_WAIT_RC），不是失败（不是 1）", code == U.AGENT_WAIT_RC == 4, str(code))
pend = jread(pj) if os.path.exists(pj) else {}
check("写了 _agent/pending.json：day、mode、cutoff、run、step=block、stage=[block, other]、at", pend.get("day") == D1 and pend.get("mode") == "night" and pend.get("cutoff") is None and pend.get("run")
      and pend.get("step") == "block" and pend.get("stage") == ["block", "other"] and pend.get("at"), str(pend)[:300])
reqs = pend.get("requests") or []
check("pending.json 的 requests：3 个，每个有 step、key、request、response（绝对路径）、answered=false，请求文件都在输出目录的 _agent/ 里",
      len(reqs) == 3 and all(r["step"] == "block" and r["answered"] is False and os.path.isabs(r["request"]) and os.path.isfile(r["request"]) and r["response"].endswith(".response.md")
                             and os.path.dirname(r["request"]) == os.path.join(od, "_agent") for r in reqs))
deg = jread(os.path.join(od, "05_degraded.json"))
rows = [json.loads(x) for x in read(os.path.join(od, "runs.jsonl")).splitlines()] if os.path.exists(os.path.join(od, "runs.jsonl")) else []
check("不写 stop、不进 fail：05_degraded.json 的 stop 为空，没有 missing_blocks / 降级的步骤，runs.jsonl 里没有 block 步骤的记录（等回答不算跑完；同一阶段的 other 跑完了，记它自己的）", deg["stop"] is None and deg["missing_blocks"] == [] and deg["steps"] == {}
      and not [r for r in rows if r.get("kind") == "step" and r.get("step") == "block"])
check("05_degraded.json 照常保存（模式、run 对得上）", deg["mode"] == "night" and deg["run"] == pend["run"])

# 并行阶段 block + other：两个步骤都写出请求
llm.reset_agent_state()
D2 = "2026-09-21"


def one_req(label):
    return lambda run: llm.run(label, f"{label} 的提示词", cwd=run.out)


called, code, od2 = drive_understand(D2, "night", {"block": one_req("block"), "other": one_req("other")}, ("--from-step", "block"))
pend2 = jread(os.path.join(od2, "_agent", "pending.json"))
check("并行阶段（block、other）：两个步骤的请求都写出来了；step 是这一阶段第一个步骤 block，stage 是 [block, other]；退出码 4",
      code == 4 and pend2["step"] == "block" and pend2["stage"] == ["block", "other"] and sorted(r["step"] for r in pend2["requests"]) == ["block", "other"], str((code, pend2)))
check("并行阶段：之后的阶段（cross…）没跑", set(called) == {"block", "other"}, str(called))

# 回答都在了 → 接着跑完
llm.reset_agent_state()
got_results = []
for r in reqs:
    open(r["response"], "w", encoding="utf-8").write(f"回答 for {os.path.basename(r['request'])}")


def block_collect(run):
    out = block_like([f"第 {i} 块的提示词" for i in range(3)])(run)
    got_results.extend(out)


called, code, od = drive_understand(D1, "night", {"block": block_collect}, ("--from-step", "block"))
check("回答都在了：接着跑完所有后面的阶段（block→…→check），没有 SystemExit（正常结束），块拿到了回答内容", code is None and sorted(called[:2]) == ["block", "other"] and called[2:] == ["cross", "verify", "compose"] + (["selfcheck"] if features.selfcheck_on() else []) + (["judge"] if features.judge_on() else []) + ["edit", "check"]
      and len(got_results) == 3 and all(x.startswith("回答 for block-") for x in got_results), str((code, called, got_results)))
# 硬失败时不被 pending 吞掉：fail 优先
called, code, od3 = drive_understand("2026-09-22", "night", {"plan": lambda run: (_ for _ in ()).throw(RuntimeError("计划失败"))}, ("--from-step", "plan"))
check("真失败（plan 抛 RuntimeError）照旧：退出码 1、stop 写进 05_degraded.json，没有 pending.json", code == 1 and jread(os.path.join(od3, "05_degraded.json"))["stop"] and not os.path.exists(os.path.join(od3, "_agent", "pending.json")))

# ====================================================================== 五、run_understand.py
print("== 五、run_understand.py")
setenv(SKEL_LLM_BACKEND=None, SKEL_AGENT_DIR=None, SKEL_AGENT_FALLBACK=None)       # 前面几节为了测 file 后端设过，这里要干净的环境才看得出方式 A 有没有变
shipped = RU.load_run_config()
check("skel/run_config.json 在，noon、night 都是 cli（10-22 中午试过方式 B 后本人定回命令行）", shipped.get("noon") == "cli" and shipped.get("night") == "cli" and "_说明" in shipped, str(shipped))
cfgp = os.path.join(TMP, "run_config.json")
json.dump({"noon": "session", "night": "cli"}, open(cfgp, "w"))
check("pick_runner：读配置（noon=session、night=cli）", RU.pick_runner("noon", path=cfgp) == ("session", "") and RU.pick_runner("night", path=cfgp) == ("cli", ""))
check("pick_runner：--runner 覆盖配置", RU.pick_runner("noon", "cli", path=cfgp)[0] == "cli" and RU.pick_runner("night", "session", path=cfgp)[0] == "session")
check("pick_runner：--retry 永远 cli（哪怕配置是 session、--runner 是 session）", RU.pick_runner("noon", "session", retry=True, path=cfgp)[0] == "cli" and RU.pick_runner("noon", retry=True, path=cfgp)[0] == "cli")
json.dump({"noon": "xyz"}, open(cfgp, "w"))
r_, note = RU.pick_runner("noon", path=cfgp)
check("pick_runner：值不认识 → 按 cli，并说明", r_ == "cli" and "noon" in note and "cli|session" in note)
open(cfgp, "w").write("不是 json")
r_, note = RU.pick_runner("noon", path=cfgp)
check("pick_runner：配置文件读不出 → 按 cli，并说明", r_ == "cli" and note)
r_, note = RU.pick_runner("noon", path=os.path.join(TMP, "没有这个文件.json"))
check("pick_runner：没有配置文件 → 按 cli（和加这个功能之前一样），不啰嗦", r_ == "cli" and note == "")

PY = sys.executable
RAN = []


def drive_main(argv, understand_rc=0, rcs=None, on_run=None, pre=None, env_extra=None):
    """跑 RU.main：每个子进程步骤换成假的（记下 (名字, 命令, env)），understand 返回 understand_rc；返回 (退出码, 提醒, 步骤记录, stderr 文本)。"""
    sent, steps = [], []
    old = dict(run=RU.run, alert=RU.alert, ismount=os.path.ismount, argv=sys.argv, wait=RU.wait_for_lines, idle=RU.wait_idle, glasses=RU.glasses_prepull, env=dict(os.environ))

    def fake_run(name, cmd, env=None, timeout=None):
        steps.append((name, list(cmd), env))
        RAN.append(name)
        if on_run:
            on_run(name, cmd, env)
        if rcs and name in rcs:
            return rcs[name], f"退出码 {rcs[name]}"
        return (understand_rc, f"退出码 {understand_rc}") if name == "understand" else (0, "退出码 0")

    RU.run, RU.alert = fake_run, (lambda text, key: sent.append((text, key)) or True)
    RU.wait_for_lines, RU.wait_idle, RU.glasses_prepull = (lambda *a, **k: []), (lambda *a, **k: None), (lambda py, problems: None)
    os.path.ismount = lambda p: True
    sys.argv = ["run_understand.py"] + argv
    RU._logf = None
    err = io.StringIO()
    try:
        if env_extra:
            os.environ.update(env_extra)
        if pre:
            pre()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = RU.main()
    finally:
        RU.run, RU.alert, os.path.ismount, sys.argv = old["run"], old["alert"], old["ismount"], old["argv"]
        RU.wait_for_lines, RU.wait_idle, RU.glasses_prepull = old["wait"], old["idle"], old["glasses"]
        os.environ.clear()
        os.environ.update(old["env"])
        if RU._logf:
            RU._logf.close()
            RU._logf = None
    return rc, sent, steps, err.getvalue()


def names(steps):
    return [s[0] for s in steps]


def step(steps, name):
    return next((s for s in steps if s[0] == name), None)


def put_marker(day, mode):
    p = RU.marker(day, mode)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write("{}")


def drop_marker(day, mode):
    if os.path.exists(RU.marker(day, mode)):
        os.remove(RU.marker(day, mode))


def agent_files(day):
    return os.path.join(UND, day, "_agent", "state.json"), os.path.join(UND, day, "_agent", "pending.json")


def put_agent(day, mode, dry=False, problems=("微信线 0 点该交的没交到",), feats=None, step_name="block"):
    sp, pp = agent_files(day)
    os.makedirs(os.path.dirname(sp), exist_ok=True)
    json.dump({"mode": mode, "day": day, "dry": dry, "problems": list(problems), "features": feats or {"edit": True, "learn": True}, "at": "2026-10-17T13:02:11"}, open(sp, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"day": day, "mode": mode, "cutoff": "13:00" if mode == "noon" else None, "run": "x", "step": step_name, "stage": [step_name], "requests": [], "at": "2026-10-17T13:02:12"},
              open(pp, "w", encoding="utf-8"), ensure_ascii=False)


def drop_agent(day):
    shutil.rmtree(os.path.join(UND, day, "_agent"), ignore_errors=True)
    for n in os.listdir(os.path.join(UND, day)) if os.path.isdir(os.path.join(UND, day)) else []:
        if n.startswith("_agent.done-"):
            shutil.rmtree(os.path.join(UND, day, n), ignore_errors=True)


# ---- 方式 A 不变（cli，不设环境变量）：每一步的命令和环境
DA = "2026-10-15"
drop_marker(DA, "night")
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines"])
S = lambda *p: os.path.join(SCRIPTS, *p)
check("方式 A（night，配置 cli，不设环境变量）：步骤顺序和以前一样（pull→extra→app_pull→audio→events→learn→understand→publish→dispatch→weekly），退出 0，没提醒",
      names(steps) == ["pull", "extra", "app_pull", "audio", "events", "learn", "understand", "publish", "dispatch", "weekly"] and rc == 0 and sent == [], str((names(steps), rc, sent)))
check("方式 A：understand、publish、learn、dispatch、weekly 的命令一字不差", step(steps, "understand")[1] == [PY, "-u", S("understand.py"), DA, "--mode", "night"]
      and step(steps, "publish")[1] == [PY, S("skel", "publish.py"), DA, "--mode", "night"] and step(steps, "learn")[1] == [PY, S("skel", "learn.py"), "--collect"]
      and step(steps, "dispatch")[1] == [PY, S("skel", "dispatch.py")] and step(steps, "weekly")[1] == [PY, S("skel", "weekly.py"), "--end", DA])
_saved_asof = os.environ.pop("JUDGE_PROBE_ASOF", None)
check("probe_asof：session 接着跑时把 JUDGE_PROBE_ASOF 设成 state.json 记的时刻；cli 不接着跑时 env 仍是 None；外面设了的不覆盖",
      RU.understand_env("session", "2026-10-22T13:28:08").get("JUDGE_PROBE_ASOF") == "2026-10-22T13:28:08"
      and RU.understand_env("cli", "") is None and RU.understand_env("cli", "2026-10-22T13:28:08").get("SKEL_LLM_BACKEND") is None
      and RU.understand_env("cli", "2026-10-22T13:28:08").get("JUDGE_PROBE_ASOF") == "2026-10-22T13:28:08")
os.environ["JUDGE_PROBE_ASOF"] = "2026-10-22 14:15:00"
check("probe_asof：外面已经设了 JUDGE_PROBE_ASOF 就不改", RU.understand_env("session", "2026-10-22T13:28:08")["JUDGE_PROBE_ASOF"] == "2026-10-22 14:15:00")
os.environ.pop("JUDGE_PROBE_ASOF")
if _saved_asof is not None:
    os.environ["JUDGE_PROBE_ASOF"] = _saved_asof
check("方式 A：understand、publish、learn、dispatch、weekly 的 env 参数都是 None（run() 用原样的 dict(os.environ)，和以前一样）", all(step(steps, n)[2] is None for n in ("understand", "publish", "learn", "dispatch", "weekly")))
drop_marker(DA, "noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DA, "--skip", "glasses,lines", "--runner", "cli"])
check("方式 A（noon）：understand 命令带 --cutoff 13:00，没有 --from-step / --runner 之类新参数，env None", step(steps, "understand")[1] == [PY, "-u", S("understand.py"), DA, "--mode", "noon", "--cutoff", "13:00"]
      and step(steps, "understand")[2] is None and "weekly" not in names(steps))
# 外面传进来的 SKEL_LLM_BACKEND 不删（understand 原样继承），别的子进程里去掉 file 和兜底
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines", "--runner", "cli"], env_extra={"SKEL_LLM_BACKEND": "file", "SKEL_AGENT_FALLBACK": "claude"})
check("--runner cli + 外面设了 SKEL_LLM_BACKEND=file / SKEL_AGENT_FALLBACK=claude：understand 的 env 是 None（原样继承，不加不删）", step(steps, "understand")[2] is None)
check("同时：learn、publish、dispatch、weekly 的子进程环境里去掉了 file 后端和兜底变量（只有 understand 懂得等回答）",
      all(step(steps, n)[2] is not None and "SKEL_LLM_BACKEND" not in step(steps, n)[2] and "SKEL_AGENT_FALLBACK" not in step(steps, n)[2] for n in ("learn", "publish", "dispatch", "weekly")))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines"], env_extra={"SKEL_LLM_BACKEND": "codex"})
check("外面设 SKEL_LLM_BACKEND=codex（有意的）：别的子进程不去掉它", all(step(steps, n)[2] is None for n in ("learn", "publish", "dispatch", "weekly")))
# ---- 发布过的天不能原地试运行（2026-10-17 加：试运行只管住发布，理解照样改写 理解/<日期>/）
_unisolate = lambda: [os.environ.pop(k, None) for k in ("SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT")]      # noqa: E731  模块里的 TL_ROOT 已经指着临时目录，安全
put_marker(DA, "night")
rc, sent, steps, err_ = drive_main(["--mode", "night", "--day", DA, "--dry-run", "--skip", "glasses,lines"], pre=_unisolate)
check("发布过的天、没设隔离目录：试运行退出 2，一步都不跑，stderr 说明去隔离拷贝里跑", rc == 2 and steps == [] and "不能原地试运行" in err_ and "SKEL_TL_ROOT" in err_, str((rc, names(steps), err_[:200])))
drop_marker(DA, "night")
put_marker(DA, "noon")
rc, sent, steps, err_ = drive_main(["--mode", "night", "--day", DA, "--dry-run", "--skip", "glasses,lines"], pre=_unisolate)
check("只有中午发布过、试运行夜里那次：也拦（05b 是一天一份，网页正显示着中午的）", rc == 2 and steps == [], str((rc, names(steps))))
rc, sent, steps, err_ = drive_main(["--mode", "night", "--day", DA, "--dry-run", "--skip", "glasses,lines"])
check("设了隔离目录：发布过的天照样能试运行", rc == 0 and "understand" in names(steps), str((rc, names(steps))))
drop_marker(DA, "noon")
rc, sent, steps, err_ = drive_main(["--mode", "night", "--day", DA, "--dry-run", "--skip", "glasses,lines"], pre=_unisolate)
check("还没发布的天：不设隔离也能试运行（和以前一样）", rc == 0 and "understand" in names(steps), str((rc, names(steps))))
# ---- 写回（2026-10-17 加）：night 发布成功、weekly 之后跑 skel/writeback.py --day 那天；隔离目录跑（设了 SKEL_TL_ROOT）又没给 SKEL_WB_VAULT 时不跑
check("隔离目录（本测试设了 SKEL_TL_ROOT）、没给 SKEL_WB_VAULT：night 不跑写回，免得写进正式知识库", "writeback" not in names(steps) and os.environ.get("SKEL_TL_ROOT") is not None, str(names(steps)))
drop_marker(DA, "night")
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines"], env_extra={"SKEL_WB_VAULT": os.path.join(TMP, "vault")})
check("给了 SKEL_WB_VAULT：night 在 weekly 之后跑写回，命令是 writeback.py --day 那天，env 和 weekly 一样（None），退出 0",
      names(steps)[-2:] == ["weekly", "writeback"] and step(steps, "writeback")[1] == [PY, S("skel", "writeback.py"), "--day", DA] and step(steps, "writeback")[2] is None and rc == 0, str((names(steps), rc)))
drop_marker(DA, "night")
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines,writeback"], env_extra={"SKEL_WB_VAULT": os.path.join(TMP, "vault")})
check("--skip writeback：不跑写回", "writeback" not in names(steps) and "weekly" in names(steps), str(names(steps)))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DA, "--skip", "glasses,lines", "--dry-run"], env_extra={"SKEL_WB_VAULT": os.path.join(TMP, "vault")})
check("试运行不跑写回", "writeback" not in names(steps), str(names(steps)))
drop_marker(DA, "noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DA, "--skip", "glasses,lines"], env_extra={"SKEL_WB_VAULT": os.path.join(TMP, "vault")})
check("中午不跑写回（只是半天的结果）", "writeback" not in names(steps), str(names(steps)))

# ---- session：只给 understand 加环境变量
D3 = "2026-10-14"
drop_marker(D3, "noon")
drop_agent(D3)
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--skip", "glasses,lines", "--runner", "session"], understand_rc=4, rcs={"pull": 1})
sp3, pp3 = agent_files(D3)
st3 = jread(sp3) if os.path.exists(sp3) else {}
check("session：understand 的环境里有 SKEL_LLM_BACKEND=file，其余环境照旧", step(steps, "understand")[2] is not None and step(steps, "understand")[2].get("SKEL_LLM_BACKEND") == "file"
      and {k: v for k, v in step(steps, "understand")[2].items() if k != "SKEL_LLM_BACKEND"} == {k: v for k, v in os.environ.items() if k != "SKEL_LLM_BACKEND"})
check("session：learn、dispatch、publish 的环境里没有 SKEL_LLM_BACKEND（learn 在 understand 前跑）", step(steps, "learn")[2] is None or "SKEL_LLM_BACKEND" not in step(steps, "learn")[2])
check("understand 返回 4：run_understand 返回 4，不跑 publish / dispatch / weekly，不发飞书提醒", rc == 4 and "publish" not in names(steps) and "dispatch" not in names(steps) and "weekly" not in names(steps) and sent == [], str((rc, names(steps), sent)))
check("understand 返回 4：_agent/state.json 写了 {mode, day, dry, problems, features, at}，problems 是到这一步攒下的（pull 失败那条）",
      st3.get("mode") == "noon" and st3.get("day") == D3 and st3.get("dry") is False and st3.get("at") and st3.get("features") == features.load()
      and st3.get("problems") == ["从手机拉数据没完全成功，用的是硬盘上已有的"], str(st3))
log_txt = read(os.path.join(STATE, "understand_noon.log"))
check("日志写了「等心跳会话接」，没有失败（✗✗）字样", "等心跳会话接" in log_txt.split("===== 开始 noon 整理 " + D3)[-1] and "✗✗" not in log_txt.split("===== 开始 noon 整理 " + D3)[-1])
check("没有写 07_published 标记", not os.path.exists(RU.marker(D3, "noon")))

# ---- --runner 覆盖配置、--retry 永远 cli
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", D3, "--skip", "glasses,lines", "--runner", "session", "--retry"], understand_rc=0)
check("--retry 时 --runner session 无效：永远 cli（understand env 是 None）", step(steps, "understand")[2] is None)
drop_marker(D3, "noon")

# ---- --agent-resume
# 1) 状态不在 → 退出 2，说清楚，什么都不跑
drop_agent(D3)
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"])
check("--agent-resume：_agent/state.json、pending.json 不在 → 退出 2、说清楚缺哪两个文件、什么步骤都不跑、不发提醒", rc == 2 and steps == [] and sent == [] and "state.json" in err and "pending.json" in err and "--runner session" in err, err)
sp3, pp3 = agent_files(D3)
os.makedirs(os.path.dirname(sp3), exist_ok=True)
json.dump({"mode": "night", "day": D3, "dry": False, "problems": [], "features": {}}, open(sp3, "w"))
json.dump({"step": "block"}, open(pp3, "w"))
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"])
check("--agent-resume：state.json 记的是另一个 mode → 退出 2", rc == 2 and steps == [] and "night" in err)
drop_agent(D3)

# 2) 正常接：跳过前面的步骤，--from-step，problems 读回，session 加环境变量，又停下
put_agent(D3, "noon", problems=("微信线 12 点该交的没交到，用的是旧版", "眼镜照片没有全部拉到"), step_name="block")
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"], understand_rc=4)
check("--agent-resume：跳过 glasses、pull（含 extra、app_pull）、audio、lines、events、learn，只剩 understand", names(steps) == ["understand"], str(names(steps)))
check("--agent-resume：understand 命令带 --from-step block（pending.json 的 step）和 --cutoff 13:00，环境有 SKEL_LLM_BACKEND=file",
      step(steps, "understand")[1] == [PY, "-u", S("understand.py"), D3, "--mode", "noon", "--cutoff", "13:00", "--from-step", "block"] and step(steps, "understand")[2].get("SKEL_LLM_BACKEND") == "file")
st_again = jread(agent_files(D3)[0])
check("--agent-resume 又返回 4：更新 state.json（problems 沿用上次的 2 条）、返回 4、不发布、不发提醒", rc == 4 and st_again["problems"] == ["微信线 12 点该交的没交到，用的是旧版", "眼镜照片没有全部拉到"] and "publish" not in names(steps) and sent == [])
# 3) 接着跑完：publish 带 problems、dispatch、改名 _agent
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"], understand_rc=0)
pub = step(steps, "publish")
check("--agent-resume 跑完：publish 带上 state.json 里的 problems（--problem ×2）、不带 --dry-run；然后 dispatch；退出 0；noon 不跑 weekly",
      pub and pub[1] == [PY, S("skel", "publish.py"), D3, "--mode", "noon", "--problem", "微信线 12 点该交的没交到，用的是旧版", "--problem", "眼镜照片没有全部拉到"] and "dispatch" in names(steps)
      and names(steps) == ["understand", "publish", "dispatch"] and rc == 0 and sent == [], str((names(steps), rc)))
done = [n for n in os.listdir(os.path.join(UND, D3)) if n.startswith("_agent.done-")]
check("发布成功后 _agent/ 改名成 _agent.done-<时间>（留着备查，不删），原来的 _agent/ 没有了", len(done) == 1 and not os.path.exists(os.path.join(UND, D3, "_agent")) and os.path.exists(os.path.join(UND, D3, done[0], "state.json")), str(done))
drop_agent(D3)
# 3b) night 接着跑完：多一步 weekly（总览页最近 7 天）
put_agent(D3, "night", problems=())
drop_marker(D3, "night")
rc, sent, steps, err = drive_main(["--mode", "night", "--day", D3, "--agent-resume", "--runner", "session"], understand_rc=0)
check("--agent-resume（night）跑完：understand → publish → dispatch → weekly，和正常一次一样；understand 命令不带 --cutoff",
      names(steps) == ["understand", "publish", "dispatch", "weekly"] and rc == 0 and step(steps, "understand")[1] == [PY, "-u", S("understand.py"), D3, "--mode", "night", "--from-step", "block"], str((names(steps), rc)))
check("night 接完也把 _agent/ 改名留档", not os.path.exists(os.path.join(UND, D3, "_agent")))
drop_agent(D3)
# 4) 失败：发提醒（--retry 时不发）；失败不改名
put_agent(D3, "noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "cli"], understand_rc=1)
check("--agent-resume + --runner cli：understand 环境 None（不加 SKEL_LLM_BACKEND）；失败 → 退出 1、发提醒、不发布、_agent/ 不改名", step(steps, "understand")[2] is None and rc == 1 and len(sent) == 1
      and "publish" not in names(steps) and os.path.isdir(os.path.join(UND, D3, "_agent")))
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "cli", "--retry"], understand_rc=1)
check("--agent-resume --retry 失败：不发提醒（由重跑脚本统一发），退出 1", rc == 1 and sent == [])
# 5) 外面给 SKEL_LLM_BACKEND=file + FALLBACK 的重跑：understand 继承，其余去掉
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "cli", "--retry"], understand_rc=0, env_extra={"SKEL_LLM_BACKEND": "file", "SKEL_AGENT_FALLBACK": "claude"})
check("14:47 的重跑形态（--retry --agent-resume --runner cli + 两个环境变量）：understand env None（继承外面的两个变量）；publish、dispatch 里去掉；跑完 0",
      rc == 0 and step(steps, "understand")[2] is None and step(steps, "publish")[2] is not None and "SKEL_LLM_BACKEND" not in step(steps, "publish")[2] and "SKEL_AGENT_FALLBACK" not in step(steps, "dispatch")[2])
drop_agent(D3)
# 6) 已发布 → 直接退出 0；锁被占 → 3
put_agent(D3, "noon")
put_marker(D3, "noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"])
check("--agent-resume：已发布 → 退出 0、不跑步骤", rc == 0 and steps == [])
drop_marker(D3, "noon")
held = RU.acquire_lock("noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"])
check("--agent-resume：锁被占用（14:47 的命令行兜底在跑）→ 退出码 3、不跑步骤、不发提醒", rc == RU.BUSY_RC and steps == [] and sent == [])
held.close()
drop_agent(D3)
# 7) 试运行：dry 从 state.json 读；dry 状态也能接；正式状态不能用 --dry-run 接
put_agent(D3, "noon", dry=True, problems=())
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"], understand_rc=0)
check("--agent-resume：state.json 的 dry=true → 照 dry 走：publish 加 --dry-run、不跑 dispatch、日志写 .dryrun.log，退出 0",
      rc == 0 and "--dry-run" in step(steps, "publish")[1] and "dispatch" not in names(steps) and RU.LOG_PATH.endswith("understand_noon.dryrun.log"), str(steps))
check("试运行接完也把 _agent/ 改名留档", not os.path.exists(os.path.join(UND, D3, "_agent")) and any(n.startswith("_agent.done-") for n in os.listdir(os.path.join(UND, D3))))
drop_agent(D3)
put_agent(D3, "noon", dry=False)
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session", "--dry-run"])
check("--agent-resume --dry-run 去接正式跑的状态 → 退出 2、什么都不跑、状态原样", rc == 2 and steps == [] and "正式跑" in err and os.path.exists(agent_files(D3)[0]))
# 试运行 + session 的第一次：dry 记进 state.json；撞上正式跑的状态则拒绝
rc, sent, steps, err = drive_main(["--mode", "noon", "--day", D3, "--skip", "glasses,lines", "--runner", "session", "--dry-run"], understand_rc=4)
check("试运行用 session 时撞上正式跑留下的 _agent/ 状态 → 退出 2，不覆盖它", rc == 2 and steps == [] and jread(agent_files(D3)[0])["dry"] is False)
drop_agent(D3)
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--skip", "glasses,lines", "--runner", "session", "--dry-run"], understand_rc=4)
check("--dry-run 也能用 session：understand 加 SKEL_LLM_BACKEND=file，返回 4 → state.json 记 dry=true，不发提醒、不跑 learn（试运行）", rc == 4 and jread(agent_files(D3)[0])["dry"] is True
      and step(steps, "understand")[2].get("SKEL_LLM_BACKEND") == "file" and "publish" not in names(steps) and sent == [])
drop_agent(D3)
# 8) 上次用 --features 临时打开的开关，接着跑时也开
os.environ.pop("SKEL_FEATURES", None)
real_feats = features.load()
fake_feats = dict(real_feats, learn=True)
put_agent(D3, "noon", feats={"edit": True, "learn": False})
saved_file = open(features.PATH, encoding="utf-8").read()
off_path = os.path.join(TMP, "features_off.json")
json.dump({"edit": False, "learn": False}, open(off_path, "w"))
real_path = features.PATH
features.PATH = off_path                    # 假装 features.json 里两个都关着，上次是用 --features edit 临时打开的
try:
    rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", D3, "--agent-resume", "--runner", "session"], understand_rc=0)
finally:
    features.PATH = real_path
check("--agent-resume：上次用 --features 临时打开的开关（state.json 的 features 里 edit=true），这次也打开：子进程环境带 SKEL_FEATURES=edit，learn 没开就不开",
      step(steps, "understand")[2].get("SKEL_FEATURES") == "edit", str(step(steps, "understand")[2].get("SKEL_FEATURES")))
check("--agent-resume 不改 skel/features.json", open(features.PATH, encoding="utf-8").read() == saved_file)
drop_agent(D3)
os.environ.pop("SKEL_FEATURES", None)

# ====================================================================== 六、retry_unpublished.py
print("== 六、retry_unpublished.py")
DR = "2026-10-17"
logf = open(os.path.join(STATE, "retry_test.log"), "a", encoding="utf-8")
RU._logf, RU.LOG_PATH = logf, os.path.join(STATE, "retry_test.log")
captured = {}


def fake_sub_run(cmd, **kw):
    captured.update(cmd=list(cmd), env=kw.get("env"), cwd=kw.get("cwd"))
    return types.SimpleNamespace(returncode=0)


real_sub = RT.subprocess
RT.subprocess = types.SimpleNamespace(run=fake_sub_run, TimeoutExpired=subprocess.TimeoutExpired, STDOUT=subprocess.STDOUT)
for _k in ("SKEL_LLM_BACKEND", "SKEL_AGENT_FALLBACK"):
    os.environ.pop(_k, None)
try:
    drop_agent(DR)
    with quiet():
        rc_, how = RT.run_retry("noon", DR, py="python3", tl_root=TLR)
    base_cmd = ["python3", os.path.join(SCRIPTS, "run_understand.py"), "--mode", "noon", "--day", DR, "--retry"]
    check("没有 state.json：重跑命令和以前一字不差（--retry，没有 --agent-resume），环境里没有这两个变量", captured["cmd"] == base_cmd and "SKEL_LLM_BACKEND" not in captured["env"] and "SKEL_AGENT_FALLBACK" not in captured["env"]
          and captured["env"]["PHONE_ID"] == os.environ.get("PHONE_ID", "main") and (rc_, how) == (0, "退出码 0"), str(captured))
    put_agent(DR, "noon")
    with quiet():
        rc_, how = RT.run_retry("noon", DR, py="python3", tl_root=TLR)
    check("有 state.json（和 pending.json）：命令变成 --retry --agent-resume --runner cli", captured["cmd"] == base_cmd + ["--agent-resume", "--runner", "cli"], str(captured["cmd"]))
    check("有 state.json：子进程环境带 SKEL_LLM_BACKEND=file 和 SKEL_AGENT_FALLBACK=claude（其余环境照旧）", captured["env"].get("SKEL_LLM_BACKEND") == "file" and captured["env"].get("SKEL_AGENT_FALLBACK") == "claude"
          and captured["env"].get("PHONE_ID"))
    check("本进程自己的环境没被改（变量只加在子进程）", "SKEL_LLM_BACKEND" not in os.environ and "SKEL_AGENT_FALLBACK" not in os.environ)
    check("agent_waiting：state.json 记的是另一个 mode → 不算", RT.agent_waiting(TLR, DR, "night") is False and RT.agent_waiting(TLR, DR, "noon") is True)
    os.remove(agent_files(DR)[1])
    check("agent_waiting：缺 pending.json → 不算（走原来的整套重跑，比 --agent-resume 退出 2 强）", RT.agent_waiting(TLR, DR, "noon") is False)
    with quiet():
        rc_, how = RT.run_retry("noon", DR, py="python3", tl_root=TLR)
    check("缺 pending.json：命令是原来的整套重跑", captured["cmd"] == base_cmd)
    drop_agent(DR)
    # 走 main：默认 runner 起子进程（假的），state.json 在 → 带上参数
    put_agent(DR, "noon")
    alerts = []
    with quiet():
        rc_ = RT.main(["--mode", "noon", "--day", DR, "--tl-root", TLR, "--log-dir", STATE], commands=[], locked=False, alerter=lambda t, k: alerts.append((t, k)) or True, disk_ok=True)
    check("retry_unpublished.main：这天停在等模型 → 起的重跑命令是 …--retry --agent-resume --runner cli，环境带 SKEL_LLM_BACKEND=file 和 SKEL_AGENT_FALLBACK=claude",
          captured["cmd"][-4:] == ["--retry", "--agent-resume", "--runner", "cli"] and captured["env"].get("SKEL_LLM_BACKEND") == "file" and captured["env"].get("SKEL_AGENT_FALLBACK") == "claude", str(captured))
    check("retry_unpublished.main：重跑后仍没发布 → 照旧发「重跑也没成功」的提醒，退出 1", rc_ == 1 and len(alerts) == 1 and "自动重跑也没成功" in alerts[0][0], str((rc_, alerts)))
    check("retry_unpublished.main：已发布时不动（decide 照旧）", (put_marker(DR, "noon") or True) and RT.decide("noon", DR, TLR, True, [], False)[0] == "skip_published")
    drop_marker(DR, "noon")
    drop_agent(DR)
finally:
    RT.subprocess = real_sub
    logf.close()
    RU._logf = None
    for _k in ("SKEL_LLM_BACKEND", "SKEL_AGENT_FALLBACK"):
        os.environ.pop(_k, None)
check("retry_unpublished.RETRY_TIMEOUT 等其余判断没动（三次机会的时刻仍在 run_understand.RETRY_AT）", RU.RETRY_AT["noon"] == ["14:47", "15:17", "15:47"] and RU.RETRY_AT["night"] == ["04:37", "05:37", "06:37"])

# ====================================================================== 七、agent_step.py
print("== 七、agent_step.py")
LOCKS = os.path.join(TMP, "locks")
DS = "2026-10-17"


def as_run(argv, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = AS.main(argv + ["--lock-dir", LOCKS], **kw)
    return rc, out.getvalue()


def make_pending(day, mode, n=3, answered=0, dry=False):
    """造一个停在等模型的状态：n 个请求，前 answered 个已答。返回请求列表。"""
    ad = os.path.join(UND, day, "_agent")
    shutil.rmtree(ad, ignore_errors=True)
    os.makedirs(ad)
    reqs = []
    for i in range(n):
        rq, rs = os.path.join(ad, f"block-{i:016x}.request.md"), os.path.join(ad, f"block-{i:016x}.response.md")
        open(rq, "w", encoding="utf-8").write(f"请求 {i}")
        reqs.append({"step": "block", "key": f"{i:016x}", "request": rq, "response": rs, "answered": False, "model": "sonnet", "effort": "medium", "tools": [], "images": 0, "prompt_chars": 1000 + i})
        if i < answered:
            open(rs, "w", encoding="utf-8").write("回答")
    json.dump({"mode": mode, "day": day, "dry": dry, "problems": [], "features": {}, "runner": "session", "at": "2026-10-17T13:02:11"}, open(os.path.join(ad, "state.json"), "w"))
    json.dump({"day": day, "mode": mode, "cutoff": None, "run": "r", "step": "block", "stage": ["block"], "requests": reqs, "at": "2026-10-17T13:03:00"}, open(os.path.join(ad, "pending.json"), "w"))
    return reqs


drop_marker(DS, "noon")
drop_agent(DS)
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("status：这天还没开始（没有 state.json）→ 退出码 13，说清楚", rc == 13 and "没有 _agent/state.json" in out and "下一步" in out, out)
reqs = make_pending(DS, "noon", n=3, answered=1)
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("status：有请求没答 → 退出码 0；每个请求一行（步骤、建议模型和强度、不读文件、几张图、提示词字数、答没答）+ 请求和回答路径", rc == 0 and out.count("[没答]") == 2 and out.count("[已答]") == 1 and "建议 sonnet / medium" in out
      and "不读文件" in out and "0 张图" in out and "提示词约 1001 字" in out and reqs[1]["request"] in out and reqs[1]["response"] in out, out)
check("status：最后一句话说下一步该做什么（读请求写回答，答完 resume）", out.strip().splitlines()[-1].startswith("下一步：") and "resume" in out.strip().splitlines()[-1])
check("status：写明已发布否、有没有整理在跑、state.json / pending.json 在不在", "已发布：否" in out and "有整理正在跑：否" in out and "state.json：在" in out and "pending.json：在（停在 block" in out)
rc, jout = as_run(["status", "--mode", "noon", "--day", DS, "--json"])
j = json.loads(jout)
check("status --json：机器可读，exit_code=0、requests 里每个有 answered、unanswered=2、next", rc == 0 and j["exit_code"] == 0 and j["unanswered"] == 2 and [r["answered"] for r in j["requests"]] == [True, False, False] and j["next"] and j["published"] is False)
for r in reqs:
    open(r["response"], "w", encoding="utf-8").write("回答")
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("status：都答完 → 退出码 12，下一步写 resume", rc == 12 and "resume" in out.strip().splitlines()[-1])
held = RU.acquire_lock("noon", LOCKS)
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("status：有整理正在跑（整理锁被占）→ 退出码 11", rc == 11 and "有整理正在跑：是" in out)
held.close()
put_marker(DS, "noon")
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("status：已发布 → 退出码 10（优先于别的）", rc == 10 and "已发布：是" in out)
drop_marker(DS, "noon")
rc, out = as_run(["status", "--mode", "night", "--day", DS])
check("status：state.json 记的是 noon，查 night → 13 并说明不是这个 mode", rc == 13 and "noon" in out)
# 默认日期
import datetime as dt  # noqa: E402
rc, out = as_run(["status", "--mode", "night"])
check("day 不给：noon=今天，night=昨天（和 run_understand.default_day 一样）", RU.default_day("noon") == dt.date.today().isoformat() and RU.default_day("night") == (dt.date.today() - dt.timedelta(days=1)).isoformat()
      and (dt.date.today() - dt.timedelta(days=1)).isoformat() in out, out)

# next：等活
reqs = make_pending(DS, "noon", n=2, answered=0)
rc, out = as_run(["next", "--mode", "noon", "--day", DS, "--wait", "0"])
check("next：已经有活 → 立刻返回 0（不 sleep）", rc == 0 and "[没答]" in out)
shutil.rmtree(os.path.join(UND, DS, "_agent"))
fake_t = [1000.0]
slept = []
appear = {"on": True}


def fake_sleep(s):
    slept.append(s)
    fake_t[0] += s
    if appear["on"] and len(slept) == 3:               # 第 3 次醒来之前，整理停到了等模型
        make_pending(DS, "noon", n=1)


rc, out = as_run(["next", "--mode", "noon", "--day", DS, "--wait", "600"], sleep=fake_sleep, clock=lambda: fake_t[0])
check("next：没活就每 30 秒看一次，有了就返回（这里第 3 次之后出现请求 → 返回 0）", rc == 0 and slept == [30, 30, 30] and "[没答]" in out, str(slept))
shutil.rmtree(os.path.join(UND, DS, "_agent"))
fake_t[0], slept[:], appear["on"] = 1000.0, [], False
rc, out = as_run(["next", "--mode", "noon", "--day", DS, "--wait", "100"], sleep=fake_sleep, clock=lambda: fake_t[0])
check("next：等满了还没有 → 返回 13（最后一次的 status），输出里说等了多久", rc == 13 and "等了 100 秒还没有活" in out, out)
check("next：每次最多睡 30 秒，最后一次睡的是剩下的零头，总共不超过 --wait（30+30+30+10）", slept == [30, 30, 30, 10], str(slept))
put_marker(DS, "noon")
rc, out = as_run(["next", "--mode", "noon", "--day", DS, "--wait", "100"], sleep=fake_sleep, clock=lambda: fake_t[0])
check("next：已发布 → 返回 10", rc == 10)
drop_marker(DS, "noon")

# resume
ran_cmds = []
reqs = make_pending(DS, "noon", n=3, answered=2)
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: ran_cmds.append(c) or 0)
check("resume：有没答的 → 列出来、退出 1、不调 run_understand", rc == 1 and ran_cmds == [] and out.count(reqs[2]["request"]) == 1 and reqs[0]["request"] not in out)
open(reqs[2]["response"], "w", encoding="utf-8").write("回答")
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: ran_cmds.append(c) or 0)
check("resume：都答了 → 调 run_understand.py --mode … --day … --agent-resume（显式 --runner session），输出直接打出来，跑完再打一次 status",
      ran_cmds == [[sys.executable, S("run_understand.py"), "--mode", "noon", "--day", DS, "--agent-resume", "--runner", "session"]] and "▶" in out and "--- 现在的状态 ---" in out and rc == 0, str(ran_cmds))
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: RU.BUSY_RC)
check("resume：run_understand 返回 3 → 说清楚「命令行兜底在跑，不用接了」，退出码 3", rc == 3 and "命令行兜底" in out and "不用接了" in out)
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: RU.AGENT_WAIT_RC)
check("resume：run_understand 返回 4 → 说又停在等模型，退出码 4", rc == 4 and "又停在等模型" in out)
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: 1)
check("resume：run_understand 失败（1）→ 退出码 1、提示看日志（understand_noon.log）", rc == 1 and "understand_noon.log" in out)
put_marker(DS, "noon")
ran_cmds.clear()
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: ran_cmds.append(c) or 0)
check("resume：已发布 → 不调 run_understand，退出码 10", rc == 10 and ran_cmds == [])
drop_marker(DS, "noon")
held = RU.acquire_lock("noon", LOCKS)
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: ran_cmds.append(c) or 0)
check("resume：有整理在跑 → 不调 run_understand，退出码 11", rc == 11 and ran_cmds == [])
held.close()
shutil.rmtree(os.path.join(UND, DS, "_agent"))
rc, out = as_run(["resume", "--mode", "noon", "--day", DS], runner=lambda c: ran_cmds.append(c) or 0)
check("resume：没有可接的状态 → 退出码 13，不调 run_understand", rc == 13 and ran_cmds == [])

# ---- 试运行跑完、隔离时的锁（2026-10-17 方式 B 验收后加）
drop_marker(DS, "noon")
drop_agent(DS)
dd = os.path.join(UND, DS, "_agent.done-20261017-193208")
os.makedirs(dd)
json.dump({"mode": "noon", "day": DS, "dry": True, "problems": [], "features": {}, "runner": "session", "at": "x"}, open(os.path.join(dd, "state.json"), "w"))
os.makedirs(os.path.join(UND, DS, "07_publish_dryrun"), exist_ok=True)
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("试运行跑完（_agent 已改名成 _agent.done-*、有 07_publish_dryrun/、没正式标记）→ 退出码 10，说「试运行已经跑完」，不再提示手动开始", rc == 10 and "试运行已经跑完" in out and "要手动开始" not in out, out)
json.dump({"mode": "noon", "day": DS, "dry": False, "problems": [], "features": {}, "runner": "session", "at": "x"}, open(os.path.join(dd, "state.json"), "w"))
rc, out = as_run(["status", "--mode", "noon", "--day", DS])
check("正式跑留下的 _agent.done-* 但没有发布标记：不当成跑完（仍是 13）", rc == 13, out)
shutil.rmtree(dd)
shutil.rmtree(os.path.join(UND, DS, "07_publish_dryrun"), ignore_errors=True)
check("隔离时（本测试设了 SKEL_TL_ROOT）探锁用拷贝里的 <TL_ROOT>/_locks/，不碰正式的 ~/.local/state/daily-pilot-full", AS.default_lock_dir() == os.path.join(TLR, "_locks") and AS.default_lock_dir("/x") == "/x")
_old = {k: os.environ.pop(k, None) for k in ("SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT")}
check("不隔离时用默认锁目录（None → run_understand 的 LOG_DIR）；也不加 source 提示", AS.default_lock_dir() is None and AS.env_hint() == "")
os.environ.update({k: v for k, v in _old.items() if v})
open(os.path.join(os.path.dirname(TLR), "env.sh"), "w").write("export X=1\n")
check("隔离时「下一步」命令后面提示先 source 拷贝里的 env.sh", "source" in AS.env_hint() and "env.sh" in AS.env_hint())
os.remove(os.path.join(os.path.dirname(TLR), "env.sh"))

# ====================================================================== 八、codex_cmd
print("== 八、codex_cmd")
cfg = llm.load_config()
sc = {"backend": "codex", "model": "gpt-6-luna", "effort": "high", "tools": [], "timeout": 600}
want = [cfg["backends"]["codex"]["bin"], "exec", "-", "-m", "gpt-6-luna", "-c", 'model_reasoning_effort="high"', "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
        "-s", "read-only", "-C", "/w/day", "-o", "/t/out.txt"]
check("codex_cmd：不带图 = exec - -m 模型 -c model_reasoning_effort=\"强度\" --ephemeral --skip-git-repo-check --ignore-user-config -s read-only -C 目录 -o 临时文件",
      llm.codex_cmd(sc, cfg, "/w/day", "/t/out.txt") == want)
check("codex_cmd：带图时每张一个 -i（绝对路径），放在最后、`-` 之后", llm.codex_cmd(sc, cfg, "/w/day", "/t/out.txt", [("【第 1 张】", "/p/a.jpg"), ("【第 2 张】", "/p/b.jpg")]) == want + ["-i", os.path.abspath("/p/a.jpg"), "-i", os.path.abspath("/p/b.jpg")])      # codex_cmd 给的是绝对路径（Windows 上 /p/a.jpg 会补上盘符）
check("codex_cmd：没给 cwd 就不加 -C，没给 effort 就不加 -c；不用 --json / --add-dir / 沙箱之外的权限参数",
      llm.codex_cmd({"model": "gpt-6.1-sol", "tools": []}, cfg, None, "/t/o") == [cfg["backends"]["codex"]["bin"], "exec", "-", "-m", "gpt-6.1-sol", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "-s", "read-only", "-o", "/t/o"]
      and not {"--json", "--add-dir", "--dangerously-bypass-approvals-and-sandbox"} & set(llm.codex_cmd(sc, cfg, "/w", "/t/o", [("a", "/p/a.jpg")])))
codex_bin = cfg["backends"]["codex"]["bin"]
if os.path.exists(codex_bin):
    try:
        hp = subprocess.run([codex_bin, "exec", "--help"], capture_output=True, text=True, timeout=30, env=llm.codex_env())
        helptxt = hp.stdout + hp.stderr
    except (OSError, subprocess.TimeoutExpired):
        helptxt = ""
    if "--output-last-message" in helptxt:
        flags = ["--model", "--config", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--sandbox", "--cd", "--output-last-message", "--image", "-m,", "-c,", "-s,", "-C,", "-o,", "-i,", "read-only"]
        missing = [x for x in flags if x not in helptxt]
        used = [a for a in llm.codex_cmd(sc, cfg, "/w", "/t/o", [("a", "/p/a.jpg")]) if a.startswith("-") and len(a) > 1 and not a.startswith("-c")]
        check("`codex exec --help` 里确实有 codex_cmd 用到的每个参数（只看 help，没有调用模型）", not missing and all(a in helptxt for a in used if a.startswith("--")) and "instructions are read from stdin" in helptxt.replace("\n", " ").replace("  ", " ") or "read from stdin" in helptxt,
              f"缺 {missing}")
    else:
        print("（codex exec --help 读不出来，跳过参数核对）")
else:
    print("（没有 codex 命令行，跳过参数核对）")
# _run_codex：用假的子进程，不真调用
real_llm_sub = llm.subprocess
seen = {}


def fake_codex(cmd, **kw):
    seen.update(cmd=list(cmd), input=kw.get("input"), cwd=kw.get("cwd"), env=kw.get("env"), timeout=kw.get("timeout"))
    outp = cmd[cmd.index("-o") + 1]
    seen["outp"] = outp
    if seen.get("write") is not None:
        open(outp, "w", encoding="utf-8").write(seen["write"])
    return types.SimpleNamespace(returncode=seen.get("rc", 0), stdout="", stderr=seen.get("stderr", ""))


llm.subprocess = types.SimpleNamespace(run=fake_codex, TimeoutExpired=subprocess.TimeoutExpired)
try:
    seen.update(write="  codex 的最后一条消息  \n", rc=0)
    r11 = llm._run_codex("材料正文", dict(sc), cfg, "/tmp", [], images=[("【第 1 张】", "/p/a.jpg")], tail="收尾")
    check("_run_codex：result 取 -o 临时文件里的最后一条消息（去掉首尾空白），ok", r11["ok"] and r11["result"] == "codex 的最后一条消息")
    check("_run_codex：stdin 里有系统要求、材料、图片说明、tail；命令是 codex_cmd 的；超时用配置；环境里没有 ANTHROPIC_*",
          cfg["system"] in seen["input"] and "材料正文" in seen["input"] and "1. 【第 1 张】" in seen["input"] and seen["input"].rstrip().endswith("收尾") and "不要读文件" in seen["input"]
          and seen["cmd"] == llm.codex_cmd(sc, cfg, "/tmp", seen["outp"], [("x", "/p/a.jpg")]) and seen["timeout"] == 600 and not [k for k in seen["env"] if k.startswith("ANTHROPIC_")])
    check("_run_codex：临时文件用完删掉", not os.path.exists(seen["outp"]))
    seen.update(write="", rc=0)
    r12 = llm._run_codex("x", dict(sc), cfg, "/tmp", [])
    check("_run_codex：最后一条消息是空的 → 失败并说明", not r12.get("ok") and "没给出结果" in r12["error"])
    seen.update(write="有内容", rc=2, stderr="boom")
    r13 = llm._run_codex("x", dict(sc), cfg, "/tmp", [])
    check("_run_codex：命令行非 0 退出 → 失败，错误里带 rc 和 stderr", not r13.get("ok") and "rc=2" in r13["error"] and "boom" in r13["error"])
    seen.update(write="ok", rc=0)
    r14 = llm._run_codex("x", dict(sc, tools=["Read", "Grep"]), cfg, "/tmp", ["/数据/个人记录"])
    check("_run_codex：给工具的步骤（cross、verify）：提示词里写明可以只读地查这些目录", "只读" in seen["input"] and "/数据/个人记录" in seen["input"] and "不要读文件" not in seen["input"] and r14["ok"])
    setenv(SKEL_LLM_BACKEND="codex")
    seen.update(write="经 run() 的回答", rc=0)
    r15 = llm.run("block", "x", cwd="/tmp")
    check("run() + SKEL_LLM_BACKEND=codex：走 codex 后端（假子进程），backend 写 codex", r15["ok"] and r15["backend"] == "codex" and r15["result"] == "经 run() 的回答")
    setenv(SKEL_LLM_BACKEND="file")
finally:
    llm.subprocess = real_llm_sub
_node = __import__("shutil").which("node")
check("codex_env：不带 Claude 的认证项，PATH 里有 node 所在目录（当前进程 PATH 里找得到的那个；这台机器没装 node 就只验前半）",
      not [k for k in llm.codex_env() if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_"))] and (not _node or os.path.dirname(_node) in llm.codex_env()["PATH"].split(os.pathsep)))

# ====================================================================== 收尾
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败：{FAILS}" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
