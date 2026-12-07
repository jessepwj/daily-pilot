#!/usr/bin/env python3
"""speaker_id：给转写文字稿的每一句打「像不像本人」的分（声纹余弦相似度）。要用 asr/.venv 的 Python：

  asr/.venv/bin/python scripts/speaker_id.py enroll 2026-10-10 17:20:37-17:28:00 17:07:40-17:08:10
        从当天指定时间段里挑出句子（跳过播报/太短的），截音频算嵌入，求平均存成本人声纹
        --add 并进已有声纹（换天、补样本）；--name 换名字（默认 本人）；--base 换数据根目录
  asr/.venv/bin/python scripts/speaker_id.py score 2026-10-10
        给当天文字稿每句打分，列出分数、时间、说话人、文本前 30 字；--min 0.4 只列分数不低于它的
  asr/.venv/bin/python scripts/speaker_id.py check
        自检：声纹要用的特征提取（funasr 的 fbank 后端）能不能跑。不要数据、不联网、不用 --base；装完语音环境后跑一次，体检也会跑它。
  asr/.venv/bin/python scripts/speaker_id.py enroll-file 我的声音.m4a [--name 本人] [--base 数据根] [--add]
        新用户第一次用：从一个音频文件（ffmpeg 能读的格式都行，建议 30 秒到几分钟、只有主人一个人说话）直接生成声纹，
        不用连手机、不用转写文字稿。切出人声片段，算嵌入，按时长加权求一个原型（k=1）；--add 在已有声纹后面追加原型。
        人声总长不足 10 秒会拒绝（太少做不准），不足 30 秒给警告。--base 不给就用当前手机的数据根，没配手机又没给 --base 会报错（退出码 2）。

给 audio_proc 以后调用：
  from speaker_id import score_rows
  scores = score_rows(base, "2026-10-10")        # 和 jsonl 逐行对齐的 list，float 或 None
  scores = score_rows(base, day, rows=rows)      # rows 是内存里刚转写出来的句子也行（要带 chunk、spk，顺序同 jsonl）

做法：
- 模型 CAM++（iic/speech_campplus_sv_zh-cn_16k-common，28MB，192 维嵌入），已在 ~/.cache/modelscope；
  不走 funasr.AutoModel，直接加载权重，省掉不必要的初始化。
- jsonl 的 t/end 是真实时刻，截音频要用块内时间：从 speech/<日>/<块>.json 里 asr.segments 的 start/end 取，
  和 jsonl 里同一个块的行按顺序一一对应（数量对不上的块整块给 None）。
- 不足 1.5 秒的句子：和同块、同说话人、紧挨着（间隔 ≤2 秒）的句子拼起来再算；拼完还不够 1.5 秒就是 None。
  说话人 S1/S2 是 MiniMax 在块内排的，同一个人偶尔会被拆成两个号，所以只拼同号的、不跨号。
- 声纹存在 <数据根>/voiceprint/<name>.npy（k×192，每行一个原型、已单位化）+ <name>.json（用了哪些句子、总时长）。
  enroll 的每个时间段求一个原型（同一个人正常说话、轻声语音输入、隔着距离，声音会分成几团，实测一团内相似度 0.93+，
  团与团之间只有 0.5 左右），打分取和各原型的最大余弦。
  enroll-file 存的格式一样，只是 json 里 sentences 为空，prototypes 记 {"day": "", "range": 文件名, "n": 片段数, "sec": 人声秒数}。
"""
import argparse, datetime as dt, glob, json, os, subprocess, sys, time

try:
    import numpy as np
except ImportError:
    if __name__ == "__main__":      # 命令行直接跑：一句话说清楚，不打 Traceback
        sys.exit("speaker_id 要用装了 numpy、torch、speechbrain 的 Python（asr 环境，见 requirements.txt 的声纹一节）来跑；当前这个 Python 没有 numpy。")
    raise

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402
try:      # 当前手机的数据根；没配手机（或没配数据盘）时为 None，命令行要给 --base
    _D = PC.device(required=False)
    BASE = PC.phone_base(_D) if _D["configured"] else None
except Exception:
    BASE = None
FFMPEG = prconfig.tool("ffmpeg")
MODEL_ID = prconfig.get("asr.speaker_model")
SR = 16000
MIN_SEC = 1.5          # 短于它的句子要拼邻句
MERGE_GAP = 2.0        # 拼邻句时，块内间隔不超过这么多秒
PIECE_SEC = 8         # 长句切成这么长一片分别算嵌入（压内存峰值）
ENROLL_CAP = 30.0      # 注册时每句权重最多按这么多秒算
ENROLL_MIN_SPEECH = 10.0   # enroll-file：人声总长不足它就拒绝（太少做不准）
ENROLL_WARN_SPEECH = 30.0  # 不足它给警告（能做，但声纹会不稳）
ENROLL_GAP = 1.5       # enroll-file：人声段之间间隔不超过这么多秒就并成一段（同 audio_proc 的 MERGE_GAP）

_model = None
_blocks = {}           # 最近解过的块：{路径: 波形}，只留一个


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, file=sys.stderr, flush=True)


def model_dir():
    hits = glob.glob(os.path.expanduser("~/.cache/modelscope/models/iic--speech_campplus_sv_zh-cn_16k-common/snapshots/*"))
    hits += glob.glob(os.path.expanduser("~/.cache/modelscope/hub/models/iic/speech_campplus_sv_zh-cn_16k-common"))
    for d in hits:
        if os.path.exists(os.path.join(d, "campplus_cn_common.bin")):
            return d
    from modelscope import snapshot_download
    return snapshot_download(MODEL_ID)


def import_campplus():
    """只取 funasr 里的 CAM++ 代码。funasr/__init__ 会把全部模型和依赖都导进来（多占约 300MB 内存），
    所以先放一个空壳包顶着，导不通再退回正常导入。"""
    import importlib.util, types
    try:
        if "funasr" not in sys.modules:
            shell = types.ModuleType("funasr")
            shell.__path__ = list(importlib.util.find_spec("funasr").submodule_search_locations)
            sys.modules["funasr"] = shell
        from funasr.models.campplus.model import CAMPPlus
        from funasr.models.campplus.utils import extract_feature
    except Exception:
        for k in [k for k in sys.modules if k == "funasr" or k.startswith("funasr.")]:
            del sys.modules[k]
        from funasr.models.campplus.model import CAMPPlus
        from funasr.models.campplus.utils import extract_feature
    return CAMPPlus, extract_feature


def load_model():
    global _model
    if _model is None:
        import torch, yaml
        torch.set_num_threads(2)
        CAMPPlus = import_campplus()[0]
        d = model_dir()
        cfg = yaml.safe_load(open(os.path.join(d, "config.yaml"), encoding="utf-8"))
        m = CAMPPlus(**cfg["model_conf"])
        sd = torch.load(os.path.join(d, "campplus_cn_common.bin"), map_location="cpu")
        m.load_state_dict({k.replace("module.", "", 1): v for k, v in sd.items()})
        _model = m.eval()
    return _model


def embed(wav):
    """16k 单声道 float32 波形 → 单位化的 192 维嵌入。长音频切 15 秒一片分别算再按长度平均，内存不随长度涨。"""
    import torch
    extract_feature = import_campplus()[1]
    wav = np.ascontiguousarray(wav, dtype="float32")
    step = PIECE_SEC * SR
    cuts = list(range(0, len(wav), step))
    if len(cuts) > 1 and len(wav) - cuts[-1] < 3 * SR:      # 尾巴太短并进上一片
        cuts.pop()
    cuts.append(len(wav))
    acc = 0
    for a, b in zip(cuts[:-1], cuts[1:]):
        feats, _, _ = extract_feature([torch.from_numpy(wav[a:b].copy())])
        with torch.no_grad():
            e = load_model()(feats)[0].numpy().astype("float64")
        acc = acc + (e / (np.linalg.norm(e) + 1e-9)) * (b - a)
    return acc / (np.linalg.norm(acc) + 1e-9)


# ---------- 把 jsonl 的句子对到块里的音频 ----------
def read_rows(base, day):
    p = os.path.join(base, "transcripts", f"{day}.jsonl")
    return [json.loads(x) for x in open(p, encoding="utf-8")] if os.path.exists(p) else []


def block_wav(base, day, chunk):
    path = os.path.join(base, "speech", day, chunk + ".mp3")
    if path not in _blocks:
        _blocks.clear()
        r = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                           capture_output=True, check=True)
        _blocks[path] = np.frombuffer(r.stdout, dtype="float32")
    return _blocks[path]


def row_spans(base, day, rows):
    """每行 → (块名, 块内起, 块内止)；对不上返回 None。"""
    spans = [None] * len(rows)
    by_chunk = {}
    for i, r in enumerate(rows):
        by_chunk.setdefault(r.get("chunk"), []).append(i)
    for chunk, idx in by_chunk.items():
        jp = os.path.join(base, "speech", day, f"{chunk}.json")
        if not chunk or not os.path.exists(jp) or not os.path.exists(jp[:-5] + ".mp3"):
            continue
        segs = (json.load(open(jp, encoding="utf-8")).get("asr") or {}).get("segments") or []
        if len(segs) != len(idx) or any(s.get("speaker", "") != rows[i].get("spk", "") for s, i in zip(segs, idx)):
            log(f"  块 {chunk}：jsonl {len(idx)} 句和 asr {len(segs)} 句对不上，跳过")
            continue
        for s, i in zip(segs, idx):
            spans[i] = (chunk, float(s["start"]), float(s["end"]))
    return spans


def plan_units(rows, spans):
    """每行要嵌入的音频 = [(块名, 起, 止)...]（多段拼接）；不够长返回 None。短句拼同块同说话人的紧邻句。"""
    units = [None] * len(rows)
    for i, sp in enumerate(spans):
        if sp is None:
            continue
        if sp[2] - sp[1] >= MIN_SEC:
            units[i] = [sp]
            continue
        # 向两边扩，只吃同块、同说话人、间隔不大的紧邻句
        lo = hi = i
        total = sp[2] - sp[1]
        while total < MIN_SEC:
            moved = False
            for j, side in ((hi + 1, 1), (lo - 1, -1)):
                if 0 <= j < len(rows) and spans[j] and spans[j][0] == sp[0] and rows[j].get("spk") == rows[i].get("spk"):
                    near = spans[j][1] - spans[hi][2] if side == 1 else spans[lo][1] - spans[j][2]
                    if near <= MERGE_GAP:
                        total += spans[j][2] - spans[j][1]
                        hi, lo = (j, lo) if side == 1 else (hi, j)
                        moved = True
                        break
            if not moved:
                break
        if total >= MIN_SEC:
            units[i] = [spans[j] for j in range(lo, hi + 1)]
    return units


def unit_wav(base, day, unit):
    parts = []
    for chunk, a, b in unit:
        w = block_wav(base, day, chunk)
        parts.append(w[int(a * SR): int(b * SR)])
    return np.concatenate(parts)


def embed_rows(base, day, rows):
    """每行的嵌入（对不上或太短是 None）。相同的拼接单元只算一次。"""
    spans = row_spans(base, day, rows)
    units = plan_units(rows, spans)
    embs, cache = [None] * len(rows), {}
    for i, u in enumerate(units):
        if u is None:
            continue
        key = tuple(u)
        if key not in cache:
            cache[key] = embed(unit_wav(base, day, u))
        embs[i] = cache[key]
    return embs, spans, units


# ---------- 声纹 ----------
def vp_paths(base, name):
    d = os.path.join(base, "voiceprint")
    return os.path.join(d, f"{name}.npy"), os.path.join(d, f"{name}.json")


def load_voiceprint(base, name="本人"):
    """返回 (k,192) 的原型矩阵。"""
    npy, _ = vp_paths(base, name)
    if not os.path.exists(npy):
        raise SystemExit(f"还没有声纹 {npy}，先跑 enroll")
    return np.atleast_2d(np.load(npy).astype("float64"))


def parse_range(day, s):
    a, b = s.split("-")
    f = lambda x: dt.datetime.strptime(f"{day} {x}", "%Y-%m-%d %H:%M:%S").timestamp()
    return f(a), f(b)


def unit_vec(vs, ws):
    v = sum(e * w for e, w in zip(vs, ws))
    return v / np.linalg.norm(v)


def enroll(base, day, ranges, name="本人", add=False, pool=False, save=True, rows=None):
    """用 day 当天 ranges（["17:20:37-17:28:00", ...]）里的句子注册。

    每个时间段求一个平均嵌入当一个「原型」（同一个人在不同状态下声音会分成几团：
    正常说话、对着电脑轻声语音输入、隔着距离……一个时间段≈一种状态），打分取和各原型的最大相似度。
    pool=True 把所有时间段平均成一个原型；add=True 在已有声纹后面追加原型。
    只用能自成一句的（≥1.5 秒、没被标播报）；返回 (原型矩阵, 元数据)。
    """
    rows = rows if rows is not None else read_rows(base, day)
    spans = row_spans(base, day, rows)
    protos, used, pinfo = [], [], []
    groups = [ranges] if pool else [[r] for r in ranges]
    for g in groups:
        wins = [parse_range(day, r) for r in g]
        vecs, ws, mine = [], [], []
        for i, r in enumerate(rows):
            sp = spans[i]
            # 注册「播报」声纹时反过来，只要被规则标成播报的句子（电脑智能体的合成音，音色固定）
            if (r.get("drop") != "播报" if name == "播报" else r.get("drop")) or sp is None or sp[2] - sp[1] < MIN_SEC or not any(a <= r["t"] < b for a, b in wins):
                continue
            vecs.append(embed(unit_wav(base, day, [sp])))
            ws.append(min(sp[2] - sp[1], ENROLL_CAP))
            mine.append({"day": day, "t": r["t"], "chunk": sp[0], "start": round(sp[1], 2), "end": round(sp[2], 2),
                         "sec": round(sp[2] - sp[1], 1), "spk": r["spk"], "text": r["text"][:40]})
        if not vecs:
            log(f"  {'+'.join(g)}：没挑出能用的句子，跳过")
            continue
        protos.append(unit_vec(vecs, ws))
        used += [dict(m, proto=len(pinfo)) for m in mine]
        pinfo.append({"day": day, "range": "+".join(g), "n": len(mine), "sec": round(sum(m["sec"] for m in mine), 1)})
    if not protos:
        raise SystemExit("这些时间段里没挑出能用的句子")
    npy, js = vp_paths(base, name)
    meta = {"model": MODEL_ID, "prototypes": pinfo, "sentences": used}
    P = np.array(protos)
    if add and os.path.exists(npy):
        om = json.load(open(js, encoding="utf-8"))
        P = np.vstack([np.atleast_2d(np.load(npy)), P])
        k0 = len(om["prototypes"])
        meta = {"model": MODEL_ID, "prototypes": om["prototypes"] + pinfo,
                "sentences": om["sentences"] + [dict(u, proto=u["proto"] + k0) for u in used]}
    meta["total_sec"] = round(sum(p["sec"] for p in meta["prototypes"]), 1)
    meta["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    if save:
        os.makedirs(os.path.dirname(npy), exist_ok=True)
        np.save(npy, P.astype("float32"))
        json.dump(meta, open(js, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return P, meta


def decode_file(path):
    """任意 ffmpeg 能读的音频文件 → 16k 单声道 float32 波形。"""
    r = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise SystemExit(f"读不了这个音频文件：{path}（{r.stderr.decode(errors='replace')[:200].strip() or 'ffmpeg 没解出声音'}）")
    return np.frombuffer(r.stdout, dtype="float32")


def _merge_spans(spans, gap=ENROLL_GAP):
    """按起点排好的 [(起, 止)] 秒，间隔不超过 gap 的并成一段。"""
    merged = []
    for a, b in spans:
        if merged and a - merged[-1][1] <= gap:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def speech_spans(wav):
    """16k 单声道波形里的人声段 [(起, 止)] 秒（间隔 ENROLL_GAP 内的已并起来）。优先用 Silero VAD；没装 silero_vad / torch 就退成按能量切。"""
    try:
        import torch
        from silero_vad import get_speech_timestamps, load_silero_vad
    except ImportError:
        log("没装 silero_vad，退成按能量切人声（比 Silero 粗，背景声大时会多切进噪音；装了 silero_vad 更准）")
        return _merge_spans(_energy_spans(wav))
    torch.set_num_threads(2)
    ts = get_speech_timestamps(torch.from_numpy(np.ascontiguousarray(wav)), load_silero_vad(), sampling_rate=SR, threshold=0.5,
                               min_speech_duration_ms=300, min_silence_duration_ms=600, speech_pad_ms=0)
    return _merge_spans([(t["start"] / SR, t["end"] / SR) for t in ts])


def _energy_spans(wav, frame=0.03):
    """按帧能量切人声：帧 RMS 超过「底噪的 3 倍、峰值的 1/10、绝对 0.005」三者的最大值算有声；有声帧之间空 0.3 秒内的连起来，短于 0.3 秒的丢掉。"""
    n = int(frame * SR)
    k = len(wav) // n
    if k == 0:
        return []
    x = np.ascontiguousarray(wav[: k * n], dtype="float32").reshape(k, n)
    rms = np.sqrt((x * x).mean(axis=1))
    thr = max(float(np.percentile(rms, 10)) * 3, float(np.percentile(rms, 95)) * 0.1, 0.005)
    on = rms >= thr
    spans, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            spans.append((start * frame, i * frame))
            start = None
    if start is not None:
        spans.append((start * frame, k * frame))
    return [(a, b) for a, b in _merge_spans(spans, 0.3) if b - a >= 0.3]


def enroll_audio(base, path, name="本人", add=False, save=True):
    """从一个音频文件生成声纹（不用手机、不用文字稿）：切出人声片段，丢掉短于 MIN_SEC 的，每段算嵌入，按时长（上限 ENROLL_CAP）加权求一个单位化的原型。
    只存一个原型（k=1）；add=True 在已有声纹后面追加。格式和 enroll() 存的完全一样（npy 是 (k,192) float32 单位化，json 有 model/prototypes/sentences/total_sec/updated，
    sentences 为空）。人声总长不足 ENROLL_MIN_SPEECH 秒拒绝（SystemExit），不足 ENROLL_WARN_SPEECH 秒给警告。返回 (原型矩阵, 元数据)。"""
    wav = decode_file(path)
    spans = [(a, b) for a, b in speech_spans(wav) if b - a >= MIN_SEC]
    total = sum(b - a for a, b in spans)
    log(f"{os.path.basename(path)}：共 {len(wav) / SR:.0f} 秒，挑出 {len(spans)} 段人声，合计 {total:.1f} 秒")
    if total < ENROLL_MIN_SPEECH:
        raise SystemExit(f"人声总共只有 {total:.1f} 秒，不到 {ENROLL_MIN_SPEECH:.0f} 秒，太少做不准。请录 30 秒以上、只有主人一个人说话、尽量安静的一段。")
    if total < ENROLL_WARN_SPEECH:
        log(f"警告：人声只有 {total:.1f} 秒，不到 {ENROLL_WARN_SPEECH:.0f} 秒，声纹会不太稳；方便的话多录一段，用 --add 追加。")
    vecs = [embed(wav[int(a * SR): int(b * SR)]) for a, b in spans]
    ws = [min(b - a, ENROLL_CAP) for a, b in spans]
    pinfo = [{"day": "", "range": os.path.basename(path), "n": len(spans), "sec": round(total, 1)}]
    npy, js = vp_paths(base, name)
    P = np.array([unit_vec(vecs, ws)])
    meta = {"model": MODEL_ID, "prototypes": pinfo, "sentences": []}
    if add and os.path.exists(npy):
        old = np.atleast_2d(np.load(npy))
        try:
            om = json.load(open(js, encoding="utf-8"))
        except (OSError, ValueError):
            om = {"prototypes": [{"day": "", "range": "（原有）", "n": 0, "sec": 0.0}] * len(old), "sentences": []}
        P = np.vstack([old, P])
        meta = {"model": MODEL_ID, "prototypes": om["prototypes"] + pinfo, "sentences": om.get("sentences", [])}
    meta["total_sec"] = round(sum(p["sec"] for p in meta["prototypes"]), 1)
    meta["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    if save:
        os.makedirs(os.path.dirname(npy), exist_ok=True)
        np.save(npy, P.astype("float32"))
        json.dump(meta, open(js, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return P, meta


def score_rows(base, day, rows=None, name="本人", detail=False):
    """和 rows（默认读 jsonl）逐行对齐的相似度：float 或 None（太短、对不上块、块文件不在）。

    相似度 = 句子嵌入和各原型的最大余弦。detail=True 时每行返回 dict：
      score   同上
      proto   最像的是第几个原型
      sec     实际用于嵌入的音频秒数（拼了邻句的是拼后总长）
      merged  是否拼了邻句
    """
    rows = rows if rows is not None else read_rows(base, day)
    P = load_voiceprint(base, name)
    embs, _, units = embed_rows(base, day, rows)
    sims = [None if e is None else P @ e for e in embs]
    if not detail:
        return [None if s is None else float(s.max()) for s in sims]
    return [{"score": None, "proto": None, "sec": None, "merged": False} if s is None else
            {"score": float(s.max()), "proto": int(s.argmax()), "sec": round(sum(b - a for _, a, b in u), 1), "merged": len(u) > 1}
            for s, u in zip(sims, units)]


def check_features():
    """自检：对 1 秒的小噪声取一次声纹特征（enroll、score 走的就是这条路）。过了打印 ok；跑不起来（多半是缺 fbank 后端）退出码 1，最后一行写原因和补装办法。"""
    try:
        import torch
        extract_feature = import_campplus()[1]
        feats, _, _ = extract_feature([torch.randn(SR) * 0.01])
    except Exception as e:      # noqa: BLE001  任何原因都算没过，原因原样带出去
        print(f"声纹用的特征提取跑不起来：{type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
        print("多半是缺 fbank 后端：asr/.venv/bin/python -m pip install kaldi-native-fbank（或 torchaudio，要和 torch 版本配套）", file=sys.stderr)
        sys.exit(1)
    print(f"ok 特征 {tuple(feats.shape)}")


# ---------- 命令行 ----------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=BASE, help="数据根目录；不给就用当前手机的（没配手机时必须给）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enroll")
    e.add_argument("day")
    e.add_argument("ranges", nargs="+", help="HH:MM:SS-HH:MM:SS，可多段，每段一个原型")
    e.add_argument("--name", default="本人")
    e.add_argument("--add", action="store_true", help="在已有声纹后面追加原型")
    e.add_argument("--pool", action="store_true", help="所有时间段平均成一个原型")
    f = sub.add_parser("enroll-file", help="从一个音频文件生成声纹（不用连手机、不用文字稿）")
    f.add_argument("file", help="主人单独说话的音频文件，建议 30 秒到几分钟")
    f.add_argument("--name", default="本人")
    f.add_argument("--add", action="store_true", help="在已有声纹后面追加原型")
    f.add_argument("--base", dest="file_base", metavar="BASE", default=None, help="数据根目录（同上，写在子命令后面也行）")
    sub.add_parser("check", help="自检：声纹用的特征提取（fbank 后端）能不能跑，不要数据、不联网")
    s = sub.add_parser("score")
    s.add_argument("day")
    s.add_argument("--name", default="本人")
    s.add_argument("--min", type=float, default=None, help="只列句分不低于它的句子")
    a = ap.parse_args()
    if a.cmd == "check":
        check_features()
        return
    if a.cmd == "enroll-file":
        a.base = a.file_base or a.base
    if not a.base:
        print("没有数据根目录：没配手机，也没给 --base。请用 --base <数据根> 指定（声纹存在 <数据根>/voiceprint/ 下，"
              "一般是 <数据盘>/个人记录/手机/<机型>），或先按 docs/安装.md 配好手机。", file=sys.stderr)
        sys.exit(2)
    if a.cmd == "enroll-file":
        if not os.path.isfile(a.file):
            print(f"找不到音频文件：{a.file}", file=sys.stderr)
            sys.exit(2)
        if not os.path.isdir(a.base):
            log(f"数据根目录还不存在，会新建：{a.base}")
        _, meta = enroll_audio(a.base, a.file, a.name, a.add)
        p = meta["prototypes"][-1]
        print(f"原型 {p['range']}：{p['n']} 段人声 {p['sec']}s（共 {len(meta['prototypes'])} 个原型，累计 {meta['total_sec']}s）")
        print("存到", vp_paths(a.base, a.name)[0])
        return
    if not os.path.isdir(a.base):
        sys.exit(f"数据根目录不在（硬盘没插？）：{a.base}")
    if a.cmd == "enroll":
        _, meta = enroll(a.base, a.day, a.ranges, a.name, a.add, a.pool)
        for p in meta["prototypes"]:
            print(f"原型 {p['day']} {p['range']}：{p['n']} 句 {p['sec']}s")
        for u in meta["sentences"]:
            print(f"  [{u['proto']}] {dt.datetime.fromtimestamp(u['t']):%H:%M:%S} {u['sec']:>5}s {u['spk']} {u['text'][:30]}")
        print("存到", vp_paths(a.base, a.name)[0])
    else:
        rows = read_rows(a.base, a.day)
        t0 = time.time()
        res = score_rows(a.base, a.day, rows, a.name, detail=True)
        print("分数   时刻     块.说话人  标记 文本（丢=播报/杂音 媒=刷视频时段 拼=拼了邻句）")
        for r, d in zip(rows, res):
            if a.min is not None and (d["score"] is None or d["score"] < a.min):
                continue
            tag = ("丢" if r.get("drop") else "") + ("媒" if r.get("media") else "") + ("拼" if d["merged"] else "")
            sc = " --  " if d["score"] is None else f"{d['score']:+.2f}"
            print(f"{sc} {dt.datetime.fromtimestamp(r['t']):%H:%M:%S} {r['chunk'][:6]}.{r['spk']:<3} {tag:<3} {r['text'][:30]}")
        log(f"{len(rows)} 句，{sum(d['score'] is not None for d in res)} 句有分，用时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
