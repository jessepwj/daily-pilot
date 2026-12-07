#!/usr/bin/env python3
"""test_isolation：整套重跑 / 试运行不动正式产物的几处路径与写盘（2026-10-17 验收修的）。全部在临时目录里，不碰外接硬盘上的真数据，不调模型。
  一、环境变量 SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT：tl/core.py 的 TL_ROOT / understand_root()、skel/ledger.py 的账本路径、skel/learn.py 的 LEARN_DIR / PROFILE / PEOPLE / DISPATCH_QUEUE、
     skel/dispatch.py 的 QUEUE、tl/skel_narr.py 的 work_dir、run_understand.py 的 TL_ROOT 都跟着走；两个都不设时和以前一字不差（逐个路径对原来的字符串）。
     每种环境都在单独的 python 子进程里算（这些路径是 import 时定下的）。
  二、tl/collect.py 的 location_stays：地名缓存 places.json 内容没变就不重写（文件字节和 mtime 都不动），有新地名才写。
  cd scripts && python3 skel/test_isolation.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="test_isolation_")
FAILS = []
PY = sys.executable
DISK = os.path.join(TMP, "datadisk")                  # 假的数据目录（正式的那份）；子进程里用 PR__PATHS__DATA_ROOT 指过去
os.makedirs(DISK, exist_ok=True)


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


PROBE = r"""
import json, os, sys
sys.path.insert(0, %r)
os.environ.setdefault("PHONE_ID", "main")
from tl import core, skel_narr
from skel import ledger as L, learn as LN, dispatch as DP
import run_understand as RU
print(json.dumps({"TL_ROOT": core.TL_ROOT, "understand_root": core.understand_root(), "events": core.events_path("2026-10-17"), "ledger": L.path(), "store": L.store_path(), "canon": L.todos.canonical_path(),
                  "LEARN_DIR": LN.LEARN_DIR, "PROFILE": LN.PROFILE, "PEOPLE": LN.PEOPLE, "LQ": LN.DISPATCH_QUEUE, "DAY_FACTS": LN.DAY_FACTS, "QUEUE": DP.QUEUE,
                  "work_dir": skel_narr.work_dir("2026-10-17"), "RU_TL_ROOT": RU.TL_ROOT, "RU_marker": RU.marker("2026-10-17", "noon")}, ensure_ascii=False))
""" % SCRIPTS


def probe(**env):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SKEL_")}
    base["PR__PATHS__DATA_ROOT"] = DISK
    base.update(env)
    r = subprocess.run([PY, "-I", "-X", "utf8", "-c", PROBE], capture_output=True, text=True, encoding="utf-8", errors="replace", env=base, cwd=TMP)
    if r.returncode != 0:
        print(r.stderr[-1500:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def S(p):
    """期望值里写的 / 在 Windows 上换成反斜杠（程序里的路径都是 os.path.join 拼的）；别的系统原样。"""
    return p.replace("/", os.sep) if os.sep != "/" else p


def SD(d):
    return {k: S(v) for k, v in d.items()}


# ---------------------------------------------------------------- 一、两个都不设：和以前一字不差
TL = DISK + S("/个人记录/时间线")
UND = TL + S("/理解")
orig = probe()
want = {"TL_ROOT": TL, "understand_root": UND, "events": TL + "/events/2026-10-17.json", "ledger": UND + "/_ledger.json", "LEARN_DIR": UND + "/_learn", "PROFILE": TL + "/profile.json",
        "PEOPLE": TL + "/people.json", "LQ": UND + "/_dispatch/queue.jsonl", "DAY_FACTS": UND + "/_learn/day_facts.jsonl", "QUEUE": UND + "/_dispatch/queue.jsonl",
        "work_dir": UND + "/2026-10-17", "RU_TL_ROOT": TL, "RU_marker": UND + "/2026-10-17/07_published_noon.json"}
want = SD(want)
check("两个环境变量都不设：每个路径和以前的字符串一字不差", {k: orig.get(k) for k in want} == want, str({k: (orig.get(k), v) for k, v in want.items() if orig.get(k) != v}))

# ---------------------------------------------------------------- 只设 SKEL_TL_ROOT：理解目录跟着 TL_ROOT 走
A = os.path.join(TMP, "copy", "时间线")
r1 = probe(SKEL_TL_ROOT=A)
want1 = {"TL_ROOT": A, "understand_root": A + "/理解", "events": A + "/events/2026-10-17.json", "ledger": A + "/理解/_ledger.json", "LEARN_DIR": A + "/理解/_learn", "PROFILE": A + "/profile.json",
         "PEOPLE": A + "/people.json", "LQ": A + "/理解/_dispatch/queue.jsonl", "DAY_FACTS": A + "/理解/_learn/day_facts.jsonl", "QUEUE": A + "/理解/_dispatch/queue.jsonl",
         "work_dir": A + "/理解/2026-10-17", "RU_TL_ROOT": A, "RU_marker": A + "/理解/2026-10-17/07_published_noon.json"}
want1 = SD(want1)
check("只设 SKEL_TL_ROOT：TL_ROOT、events、profile、people、账本、_learn、转告队列、work_dir、run_understand 的 TL_ROOT 全在拷贝里", {k: r1.get(k) for k in want1} == want1, str({k: (r1.get(k), v) for k, v in want1.items() if r1.get(k) != v}))
check("只设 SKEL_TL_ROOT：没有一个路径还指向正式的外接硬盘目录", not any(isinstance(v, str) and v.startswith(DISK) for v in r1.values()), str([v for v in r1.values() if isinstance(v, str) and v.startswith(DISK)]))

# ---------------------------------------------------------------- 两个都设：理解目录认 SKEL_UNDERSTAND_ROOT，其余跟 SKEL_TL_ROOT
B = os.path.join(TMP, "copy", "时间线", "理解")
r2 = probe(SKEL_TL_ROOT=A, SKEL_UNDERSTAND_ROOT=B)
check("两个都设（理解目录在 TL_ROOT 下）：和只设 SKEL_TL_ROOT 的结果一样", r2 == r1)
B2 = os.path.join(TMP, "other-und")
r3 = probe(SKEL_TL_ROOT=A, SKEL_UNDERSTAND_ROOT=B2)
check("理解目录单独指到别处：账本、_learn、_dispatch、work_dir 跟 SKEL_UNDERSTAND_ROOT；events、profile、people、run_understand 的 TL_ROOT 仍跟 SKEL_TL_ROOT",
      r3["ledger"] == B2 + S("/_ledger.json") and r3["LEARN_DIR"] == B2 + S("/_learn") and r3["QUEUE"] == B2 + S("/_dispatch/queue.jsonl") and r3["LQ"] == B2 + S("/_dispatch/queue.jsonl")
      and r3["work_dir"] == B2 + S("/2026-10-17") and r3["understand_root"] == B2 and r3["events"] == A + S("/events/2026-10-17.json") and r3["PROFILE"] == A + S("/profile.json") and r3["RU_TL_ROOT"] == A, str(r3))
r4 = probe(SKEL_UNDERSTAND_ROOT=B2)
check("只设 SKEL_UNDERSTAND_ROOT：理解目录里的路径换了（账本、_learn、work_dir…），TL_ROOT 下的（events、profile、people）还是正式的——所以整套重跑要两个一起设",
      r4["ledger"] == B2 + S("/_ledger.json") and r4["work_dir"] == B2 + S("/2026-10-17") and r4["LEARN_DIR"] == B2 + S("/_learn") and r4["TL_ROOT"] == TL and r4["PROFILE"] == TL + S("/profile.json"), str(r4))
r5 = probe(SKEL_TL_ROOT=A, SKEL_LEDGER=os.path.join(TMP, "x_ledger.json"))
check("SKEL_LEDGER 仍然优先（直接指定账本路径）", r5["ledger"] == os.path.join(TMP, "x_ledger.json") and r5["LEARN_DIR"] == A + S("/理解/_learn"))

# ---------------------------------------------------------------- 一（续）、账本真正读写的文件 store_path（2026-10-20 第 8 步后半：正本搬进仓库 data/todos/todos.jsonl，path() 是旧路径那份镜像）
check("没配知识库（paths.vault）：没有仓库正本（canonical_path 为空），store_path 就是旧路径，path() 一字不差",
      orig["canon"] in (None, "") and orig["store"] == UND + S("/_ledger.json") and orig["ledger"] == UND + S("/_ledger.json"), (orig["store"], orig["canon"]))
VAULT = os.path.join(TMP, "vault")                                      # 假的知识库
orig_v = probe(PR__PATHS__VAULT=VAULT)
canon = orig_v["canon"]
check("配了知识库、正本文件还没生成：store_path 仍是旧路径（还没迁移时一切照旧）；正本位置在 <知识库>/data/todos/todos.jsonl",
      orig_v["store"] == UND + S("/_ledger.json") and orig_v["ledger"] == UND + S("/_ledger.json") and canon == os.path.join(VAULT, "data", "todos", "todos.jsonl"), (orig_v["store"], canon))
os.makedirs(os.path.dirname(canon))
with open(canon, "w", encoding="utf-8") as f:
    f.write(json.dumps({"_meta": {"version": 1, "_count": 0}}) + "\n")
check("……正本生成后 store_path 切到正本；path() 仍是旧路径（镜像）", probe(PR__PATHS__VAULT=VAULT)["store"] == canon and probe(PR__PATHS__VAULT=VAULT)["ledger"] == UND + S("/_ledger.json"))
check("只设 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT（隔离拷贝）：store_path 在拷贝里，不碰仓库正本", r1["store"] == A + S("/理解/_ledger.json") and r2["store"] == r1["store"] and r3["store"] == B2 + S("/_ledger.json") and r4["store"] == B2 + S("/_ledger.json"),
      (r1["store"], r3["store"], r4["store"]))
check("……配了知识库、正本也在，隔离拷贝里照样不碰仓库正本", probe(PR__PATHS__VAULT=VAULT, SKEL_TL_ROOT=A)["store"] == A + S("/理解/_ledger.json") and probe(PR__PATHS__VAULT=VAULT, SKEL_UNDERSTAND_ROOT=B2)["store"] == B2 + S("/_ledger.json"))
check("SKEL_LEDGER 仍然优先于一切；SKEL_TODOS=off 走旧路径", r5["store"] == os.path.join(TMP, "x_ledger.json") and probe(PR__PATHS__VAULT=VAULT, SKEL_TODOS="off")["store"] == UND + S("/_ledger.json"))
check("SKEL_TODOS_FILE 指定正本位置（隔离拷贝里也认，测试用）", probe(SKEL_TL_ROOT=A, SKEL_TODOS_FILE=os.path.join(TMP, "t.jsonl"))["store"] == os.path.join(TMP, "t.jsonl"))

# ---------------------------------------------------------------- 二、地名缓存没变就不重写
from tl import collect, sources  # noqa: E402

base = os.path.join(TMP, "phone")
loc_dir = os.path.join(base, "location")
os.makedirs(loc_dir)
cache_p = os.path.join(loc_dir, "places.json")
KEY = "31.200,121.400"
json.dump({KEY: "某某小区，成都市"}, open(cache_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
os.utime(cache_p, (1_700_000_000, 1_700_000_000))
bytes0, st0 = open(cache_p, "rb").read(), os.stat(cache_p)
old_pts = sources.location_points
sources.location_points = lambda b, d: [(1000, 31.2001, 121.4001), (1700, 31.2001, 121.4001)]
saved = []
orig_save = collect.core.save_json
collect.core.save_json = lambda p, obj, indent=None: (saved.append(p), orig_save(p, obj, indent=indent))[1]
try:
    stays, n = collect.location_stays(base, "2026-10-17")
    st1 = os.stat(cache_p)
    check("地名缓存内容没变：places.json 没被重写（字节、mtime 都不动，没调 save_json）", open(cache_p, "rb").read() == bytes0 and st1.st_mtime_ns == st0.st_mtime_ns and saved == [] and n == 2, str((saved, st0.st_mtime_ns, st1.st_mtime_ns)))
    check("地名缓存没变时停留照常算出来（名字取自缓存）", len(stays) == 1 and stays[0]["name"] == "某某小区，成都市", str(stays))

    class FakeResp:
        def read(self):
            return json.dumps({"name": "新地点", "address": {"city": "成都市", "road": "天府大道"}}).encode()

    sources.location_points = lambda b, d: [(1000, 31.5001, 121.7001), (1700, 31.5001, 121.7001)]
    old_open, old_sleep = collect.urllib.request.urlopen, collect.time.sleep
    collect.urllib.request.urlopen, collect.time.sleep = (lambda req, timeout=None: FakeResp()), (lambda s: None)
    try:
        stays2, _ = collect.location_stays(base, "2026-10-17")
    finally:
        collect.urllib.request.urlopen, collect.time.sleep = old_open, old_sleep
    now = json.load(open(cache_p, encoding="utf-8"))
    check("有新地名：照常写回 places.json（旧的保留、新的加上）", saved == [cache_p] and now.get(KEY) == "某某小区，成都市" and now.get("31.500,121.700") == "新地点，成都市天府大道" and stays2[0]["name"] == "新地点，成都市天府大道", str((saved, now)))
    saved.clear()
    collect.location_stays(base, "2026-10-17")
    check("新地名写进缓存之后再算一次：又不写了", saved == [])
finally:
    sources.location_points = old_pts
    collect.core.save_json = orig_save

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
