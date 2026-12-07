"""微信通话录音按左右声道分「对方 / 本方」（2026-10-20 加）。

为什么：微信通话录音（audio/app_call/*.aac）是双声道，左声道是电话那头（对方），右声道是本人这边的麦克风（本人，或坐在旁边一起听的人，比如配置 voice.others 里的人）。
送转写前合成了单声道，MiniMax 分的说话人号在通话里常乱（同一个人两个号、两个人并成一个号），声纹在通话信道上也不准，
块笔记要花大量思考去猜谁说的，还会把对方的话安到本人头上。按两边声道的能量判一句话是哪边说的，脚本就能定，不用模型猜。
用几通真实的微信通话核过：声纹明显像本人的句子都在右声道，按内容逐句看也对得上。
大约八到九成的句子一边独大（能量差 3 倍以上）；其余两边都有声音（转写把两个人的话并成了一句，或者同时说话），标「双方」。
对方那路断了时不标：有的通话中途有一大段左声道一点声音都没有，对方的话却全在右声道里（多半是通话转到了别的设备或外放，
手机麦克风把屋里所有人都录进去了），这时右声道不等于本方。微信在对方不说话时左声道也是全零，所以没法按「底噪」分断没断，
改看前后：一句话本身左声道有声音（对方或双方），照常标；没有的，要它前 1 分钟内和后 1 分钟内左声道都出现过对方说话，才标本方，
否则不标，块材料照旧写说话人号（保守：对方长时间不说话的那几段也会不标）。

每句加字段 side：对方 / 本方 / 双方；两边都几乎没声音的不加。只处理 src=app_call；普通电话录音（audio/call/）是单声道，分不了。
原文件不在了（过了保留期）就跳过，不报错。

用法（在 phone-lab/scripts/ 下）：
  python3 call_sides.py --day 2026-10-19            只看统计，不写
  python3 call_sides.py --day 2026-10-19 --write    写回 transcripts/日期.jsonl（别和定时的采集、整理同时跑）
新转出来的句子由 audio_proc.mark() 自动标，这个命令只用来补旧的天。
"""
import argparse
import array
import glob
import json
import math
import os
import subprocess
import sys

import phone_conf as PC
import prconfig

FFMPEG = prconfig.tool("ffmpeg")
FFPROBE = prconfig.tool("ffprobe")
SR = 8000            # 只算能量，8k 够了
QUIET = 150          # 两边 RMS 都低于这个：这句没声音（对不上），不标
RATIO = 3.0          # 一边是另一边的 3 倍以上才算这一边；否则「双方」
LIVE, LIVE_WIN = 300, 60   # 左声道半秒 RMS ≥ LIVE 算对方在说话；一句话前、后各 LIVE_WIN 秒内都要有，才信右声道 = 本方
FRAME = SR // 2
SRCS = ("app_call",)
LEFT, RIGHT = "对方", "本方"     # 左声道 = 电话那头，右声道 = 本人这边的麦克风


def _pcm(path):
    """原录音解成 8k 双声道 16 位，返回 (左, 右) 两个序列；不是双声道或解不出返回 None。"""
    p = subprocess.run([FFMPEG, "-v", "quiet", "-i", path, "-f", "s16le", "-acodec", "pcm_s16le", "-ar", str(SR), "-ac", "2", "-"],
                       capture_output=True)
    raw = p.stdout[: len(p.stdout) // 4 * 4]
    if not raw:
        return None
    try:
        import numpy as np
        a = np.frombuffer(raw, dtype="<i2").astype("float64")
        return a[0::2], a[1::2]
    except ImportError:
        a = array.array("h")
        a.frombytes(raw)
        return a[0::2], a[1::2]


def _rms(x, i, j):
    seg = x[max(0, i):max(0, j)]
    n = len(seg)
    if not n:
        return 0.0
    if hasattr(seg, "dot"):
        return float(math.sqrt(seg.dot(seg) / n))
    return math.sqrt(sum(v * v for v in seg) / n)


def is_stereo(path):
    p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0",
                        "-show_entries", "stream=channels", "-of", "csv=p=0", path], capture_output=True, text=True)
    return p.stdout.strip().startswith("2")


def side_of(l, r):
    if max(l, r) < QUIET:
        return ""
    if l >= RATIO * r:
        return LEFT
    if r >= RATIO * l:
        return RIGHT
    return "双方"


def chunk_starts(base, day):
    """speech/<日期>/*_app_call.json → {块名: (原文件相对路径, 原文件开头的时间戳)}；跨午夜的通话，块在前一天的目录里，所以前一天也读。"""
    import datetime as dt
    prev = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
    out = {}
    for d in (prev, day):
        for jf in glob.glob(os.path.join(base, "speech", d, "*.json")):
            name = os.path.basename(jf)[:-5]
            if not any(name.endswith("_" + s) for s in SRCS):
                continue
            try:
                j = json.load(open(jf, encoding="utf-8"))
                out[name] = (j["source"], float(j["start_epoch"]))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return out


ECHO_RATIO, ECHO_MIN, ECHO_TOL = 0.8, 8, 3.0   # 右路这句 ≥8 字、和同时段（±3 秒）左路某句相似度 ≥0.8：对方的声音漏进了本人麦克风（外放），标 drop=回声
                                                # 2026-10-20 在几通真实通话上测过：严格回声几乎没有；相似度 ≥0.5 的几乎全是「对对对」「来来来」这类两边各说一遍的应声，所以阈值取这么严


def echo_drop(rs):
    """分声道转写后，外放时对方的声音会同时进右声道：右路句子和左路同时段句子几乎一样，就把右路那句标 drop（只标不删，和别的 drop 一样提炼时跳过）。"""
    import difflib
    import re
    norm = lambda t: re.sub(r"[\s，。？！、,.?!…~；;：:“”\"'‘’（）()\-—]", "", t or "")
    left = [(r["t"], r["end"], norm(r["text"])) for r in rs if r.get("chan") == "L"]
    for r in rs:
        nr = norm(r["text"])
        if r.get("chan") != "R" or len(nr) < ECHO_MIN or r.get("drop"):
            continue
        if any(l[1] >= r["t"] - ECHO_TOL and l[0] <= r["end"] + ECHO_TOL and l[2] and difflib.SequenceMatcher(None, nr, l[2]).ratio() >= ECHO_RATIO for l in left):
            r["drop"] = "回声"


def label(base, day, rows):
    """给 rows（文字稿的行，原地改）里的通话句子加 side。返回 {原文件: {对方: n, 本方: n, 双方: n, 无: n}}。出错只跳过那个文件。"""
    starts = chunk_starts(base, day)
    by_file = {}
    for r in rows:
        if r.get("src") in SRCS and r.get("chunk") in starts and not r.get("drop"):
            by_file.setdefault(starts[r["chunk"]][0], []).append(r)
    stats = {}
    for src, rs in by_file.items():
        path = os.path.join(base, "audio", src)
        if not os.path.exists(path) or not is_stereo(path):
            continue
        ch = _pcm(path)
        if ch is None:
            continue
        L, R = ch
        talk = [k for k in range(0, len(L) // FRAME) if _rms(L, k * FRAME, (k + 1) * FRAME) >= LIVE]   # 对方在说话的半秒帧号
        import bisect
        def heard(a, b):        # 帧号 [a, b) 里对方说过话没有
            k = bisect.bisect_left(talk, a)
            return k < len(talk) and talk[k] < b
        st = stats.setdefault(src, {LEFT: 0, RIGHT: 0, "双方": 0, "无": 0})
        for r in rs:
            t0 = starts[r["chunk"]][1]
            i, j = int((r["t"] - t0) * SR), int((r["end"] - t0) * SR)
            if r.get("chan") in ("L", "R"):     # 2026-10-20 起 audio_proc 分声道转写：这句本来就只来自一个声道，side 由声道定，不用按能量猜（也不会有「双方」）
                s = LEFT if r["chan"] == "L" else RIGHT
            else:
                s = side_of(_rms(L, i, j), _rms(R, i, j))
            if s == RIGHT and not (heard(i // FRAME - 2 * LIVE_WIN, i // FRAME) and heard(j // FRAME + 1, j // FRAME + 1 + 2 * LIVE_WIN)):
                s = ""          # 前后一分钟都没听到对方：可能是对方那路断了、声音进了右声道，不信
            if s:
                r["side"] = s
            else:
                r.pop("side", None)
            st[s or "无"] += 1
        echo_drop(rs)
    return stats


def main():
    ap = argparse.ArgumentParser(description="微信通话录音按左右声道给每句标 对方/本方/双方")
    ap.add_argument("--day", required=True)
    ap.add_argument("--phone", default=prconfig.get("devices.default"), help="设备清单里的 key，缺省取 devices.default（环境变量 PHONE_ID 也算）")
    ap.add_argument("--write", action="store_true", help="写回 transcripts/日期.jsonl；不加只看统计")
    a = ap.parse_args()
    devs = PC.all_devices()
    if not devs:      # 没配手机：这条线没开，不算故障
        print(f"[跳过] call_sides：{PC.NO_PHONE_MSG}", flush=True)
        sys.exit(PC.NO_PHONE_EXIT)
    if a.phone not in devs:
        sys.exit(f"设备清单里没有 {a.phone}（有：{', '.join(devs)}）")
    base = PC.phone_base(dict(devs[a.phone], label=devs[a.phone].get("label") or a.phone))
    jl = os.path.join(base, "transcripts", f"{a.day}.jsonl")
    if not os.path.exists(jl):
        sys.exit(f"没有文字稿：{jl}")
    rows = [json.loads(x) for x in open(jl, encoding="utf-8") if x.strip()]
    stats = label(base, a.day, rows)
    for src, st in stats.items():
        print(f"{os.path.basename(src)}：" + "，".join(f"{k} {v}" for k, v in st.items()))
    if not stats:
        print("这天没有能分声道的通话录音")
    if a.write and stats:
        tmp = jl + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, jl)
        print(f"已写回 {jl}")


if __name__ == "__main__":
    main()
