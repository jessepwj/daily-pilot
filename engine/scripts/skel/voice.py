#!/usr/bin/env python3
"""voice：给当天文字稿每一句算「别人」的声纹分，缓存到 <理解目录>/<日期>/voice_scores.json。

「别人」= 配置 voice.others 里列的人（prconfig.voice_slots()；缺省没有别人），每人一个声纹 <数据>/voiceprint/<name>.npy。
必须用 asr/.venv 的 Python（要 torch、numpy、CAM++）：
  PHONE_ID=main <asr venv>/bin/python scripts/skel/voice.py 2026-10-14 [--name 老陈 [--name 赵工 …]] [--out 目录] [--force]
  不给 --name 就算配置里的全部人；给了就只算这几个（文件里也只留这几个）。understand.py 的 voice 步骤把配置里的名字逐个用 --name 传进来。

缓存按句子存（键 = 文字稿一行的 t，保留 3 位小数；值 = 余弦分，太短或对不上块的是 null）。
- 已有的句子不重算；缺句子的块（chunk）整块重算（speaker_id 要整块行数对得上才能切音频）。
- 声纹文件（voiceprint/<name>.npy）改过（大小或修改时间变了）就整天重算。
- 同时只允许一个进程在算（文件锁 /tmp/skel_voice.lock），CAM++ 占内存。
- 某个人还没建声纹（没有 .npy）：只有一个人时报错（和以前一样）；有几个人时跳过这一个、其余照算，结果里 missing 写出来，doctor 也会提醒。
material.py 读这个缓存，句子行里写成 [S2·他人·本0.31/老0.72]。material.py 不 import 本模块（它不带 torch），两边共用 skel/voiceslots.py（只用标准库）里的格式。
"""
import argparse
import tempfile
import json
import os
import sys
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from skel import voiceslots as VS  # noqa: E402
DISK = prconfig.path("paths.data_root")
# 跟 tl/core.understand_root() 同一个口径：SKEL_UNDERSTAND_ROOT / SKEL_TL_ROOT 给整套重跑、测试用，不设就是正式的那份（10-17 验收：以前写死正式目录，单独跑不带 --out 会写正式目录）
UNDERSTAND_ROOT = os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(prconfig.path("paths.tl_root"), "理解")
CACHE_NAME = "voice_scores.json"
LOCK = os.path.join(tempfile.gettempdir(), "skel_voice.lock")     # 不写死 /tmp（Windows 没有）


def key_of(t):
    return f"{t:.3f}"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, file=sys.stderr, flush=True)


def vp_sig(base, name):
    p = os.path.join(base, "voiceprint", f"{name}.npy")
    st = os.stat(p)
    return f"{st.st_size}-{int(st.st_mtime)}"


def run(day, name=None, out=None, force=False):
    """name：一个姓名、姓名列表，或 None（= 配置 voice.others 里的全部人）。返回结果字典。"""
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import speaker_id  # noqa: E402  需要 PHONE_ID（devices.cur()），不设就是 main
    from portable import fcntl  # noqa: E402  跨平台：Windows 上用 msvcrt 实现同样的 flock
    names = VS.names() if name is None else ([name] if isinstance(name, str) else list(name))
    if not names:
        log(f"{day} 配置里没有要打分的别人（voice.others 为空），不算")
        return {"day": day, "n_rows": 0, "computed": 0, "names": []}
    base = speaker_id.BASE
    out = out or os.path.join(UNDERSTAND_ROOT, day)
    path = os.path.join(out, CACHE_NAME)
    rows = speaker_id.read_rows(base, day)
    if not rows:
        log(f"{day} 没有文字稿（{base}）")
        return {"day": day, "n_rows": 0, "computed": 0}
    old = {}
    if os.path.exists(path) and not force:
        try:
            old = VS.entries(json.load(open(path, encoding="utf-8")))
        except Exception:
            old = {}
    t0 = time.time()
    per, missing, computed = [], [], 0
    for nm in names:
        try:
            sig = vp_sig(base, nm)
        except FileNotFoundError:
            if len(names) == 1:
                raise                          # 只有一个人：和以前一样，没有声纹就是这一步失败
            log(f"{day}：还没有 {nm} 的声纹（{os.path.join(base, 'voiceprint', nm + '.npy')}），这个人跳过")
            missing.append(nm)
            continue
        prev = old.get(nm) or {}
        cache = dict(prev.get("scores") or {}) if prev.get("voiceprint_sig") == sig else {}
        missing_chunks = {r.get("chunk") for r in rows if key_of(r["t"]) not in cache}
        if not missing_chunks:
            log(f"{day} {nm}分已缓存（{len(rows)} 句），不重算")
        else:
            todo = [r for r in rows if r.get("chunk") in missing_chunks]
            log(f"{day}：{len(rows)} 句，缓存里缺 {len(missing_chunks)} 个块共 {len(todo)} 句，开始算（声纹 {nm}）")
            with open(LOCK, "w", encoding="utf-8") as lk:
                fcntl.flock(lk, fcntl.LOCK_EX)
                scores = speaker_id.score_rows(base, day, todo, name=nm)
            for r, s_ in zip(todo, scores):
                cache[key_of(r["t"])] = None if s_ is None else round(float(s_), 3)
            computed += len(todo)
        per.append((nm, sig, cache))
    if not per:
        raise FileNotFoundError(f"配置里的人都还没有声纹：{'、'.join(missing)}")
    if computed:
        doc = VS.build_doc(day, per, speaker_id.MODEL_ID, len(rows), time.strftime("%Y-%m-%dT%H:%M:%S"))
        os.makedirs(out, exist_ok=True)
        tmp = path + ".tmp"
        json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, path)
        res = {"day": day, "n_rows": len(rows), "computed": computed, "n_scored": doc["n_scored"], "seconds": round(time.time() - t0, 1)}
        if len(per) > 1:
            res["n_scored_by_name"] = {nm: sum(v is not None for v in sc.values()) for nm, _, sc in per}
        if missing:
            res["missing"] = missing
        log(f"完成：{res}")
        return res
    res = {"day": day, "n_rows": len(rows), "computed": 0}
    if missing:
        res["missing"] = missing
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--name", action="append", help="要算的人（声纹文件名），可以重复给；不给就是配置 voice.others 里的全部人")
    ap.add_argument("--out", help="理解目录（默认 <外接硬盘>/个人记录/时间线/理解/<日期>）")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    problem = prconfig.disk_problem(DISK)
    if problem:
        sys.exit(problem)
    res = run(a.day, a.name, a.out, a.force)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
