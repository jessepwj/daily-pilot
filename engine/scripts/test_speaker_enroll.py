#!/usr/bin/env python3
"""test_speaker_enroll：speaker_id.enroll_audio（从一个音频文件生成声纹，命令 enroll-file）的桩测。
  asr/.venv/bin/python scripts/test_speaker_enroll.py
不连手机、不下载模型、不读真人录音：用标准库 wave 造一段正弦（当「人声」）和静音交替的合成音频，speaker_id.embed 换成桩（固定的单位化 192 维向量）。
人声检测默认走按能量切的退路（把 silero_vad 屏蔽掉）；另用一个假的 silero_vad 模块测 Silero 那条路。
临时文件都在临时目录里，测完删掉。没有 numpy 时打印原因并以 0 退出（跳过）。
"""
import array
import contextlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import types
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PR_LEGACY", "0")       # 按新机器处理，不带作者的个人缺省值
FAILS = []
SR = 16000


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


try:
    import numpy as np
except ImportError as e:
    print(f"[跳过] test_speaker_enroll：这个 Python 没有 numpy（{e}），声纹相关的测试没法跑；用装了 numpy 的解释器（asr/.venv）再跑。")
    sys.exit(0)

TMP = tempfile.mkdtemp(prefix="test_speaker_enroll_")
os.environ.setdefault("PR__PATHS__DATA_ROOT", os.path.join(TMP, "data"))      # 万一哪里取数据根，也落在临时目录里
sys.modules["silero_vad"] = None        # 默认屏蔽：speech_spans 里 import 失败 → 退成按能量切（None 放进 sys.modules，import 会抛 ImportError）
sys.modules["torch"] = None
import speaker_id as S  # noqa: E402


def make_wav(path, plan):
    """plan = [("tone"|"sil", 秒), ...]：220Hz 加 660Hz 的合成音（幅度约 0.3）和全零静音交替，16k 单声道 16 位 wav。"""
    buf = array.array("h")
    for kind, sec in plan:
        n = int(sec * SR)
        if kind == "tone":
            buf.extend(int(32767 * (0.3 * math.sin(2 * math.pi * 220 * i / SR) + 0.1 * math.sin(2 * math.pi * 660 * i / SR))) for i in range(n))
        else:
            buf.extend([0] * n)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(buf.tobytes())


def wave_decode(path):
    """没有 ffmpeg 时代替 speaker_id.decode_file：用 wave 直接读 16k 单声道 16 位 wav。"""
    with wave.open(path, "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0


def run_main(argv):
    """跑 speaker_id.main()，返回 (退出码或 None, stderr 文本)。"""
    old = sys.argv
    sys.argv = ["speaker_id.py"] + argv
    err, code = io.StringIO(), None
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            S.main()
    except SystemExit as e:
        code = e.code
    finally:
        sys.argv = old
    return code, err.getvalue()


def stderr_of(fn, *a, **kw):
    """调 fn，返回 (返回值或 SystemExit 对象, stderr 文本)。"""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            r = fn(*a, **kw)
    except SystemExit as e:
        r = e
    return r, err.getvalue()


try:
    # —— 造音频：三段「人声」4 + 5 + 6 秒（共 15 秒），段间静音 2 秒（大于 ENROLL_GAP 1.5 秒，不会并起来）
    good = os.path.join(TMP, "owner.wav")
    make_wav(good, [("tone", 4.0), ("sil", 2.0), ("tone", 5.0), ("sil", 2.0), ("tone", 6.0), ("sil", 1.0)])
    long_ = os.path.join(TMP, "owner_long.wav")        # 36 秒人声：够 30 秒，不该有警告
    make_wav(long_, [("tone", 12.0), ("sil", 2.0), ("tone", 12.0), ("sil", 2.0), ("tone", 12.0), ("sil", 1.0)])
    short = os.path.join(TMP, "owner_short.wav")       # 只有 6 秒人声：不足 10 秒，该拒绝
    make_wav(short, [("tone", 6.0), ("sil", 3.0)])

    # —— 解码：有 ffmpeg 就测真的 decode_file，没有就换成 wave 读（enroll_audio 里照用 decode_file 这个名字）
    have_ffmpeg = os.path.exists(S.FFMPEG)
    if have_ffmpeg:
        w = S.decode_file(good)
        check("decode_file：ffmpeg 解出 16k 单声道 float32，时长对得上", w.dtype == np.float32 and w.ndim == 1 and abs(len(w) / SR - 20.0) < 0.1, f"{w.dtype} {w.shape}")
        none_file, _ = stderr_of(S.decode_file, os.path.join(TMP, "不存在.wav"))
        check("decode_file：文件读不了时给清楚的退出信息", isinstance(none_file, SystemExit) and "读不了" in str(none_file))
    else:
        print("提示 没找到 ffmpeg，decode_file 用 wave 读取的桩代替（其余检查照常）")
        S.decode_file = wave_decode

    # —— 人声检测（按能量）
    sp = S.speech_spans(S.decode_file(good))
    want = [(0, 4), (6, 11), (13, 19)]
    check("speech_spans（能量退路）：切出 3 段，起止和造的音频差不到 0.1 秒",
          len(sp) == 3 and all(abs(a - wa) < 0.1 and abs(b - wb) < 0.1 for (a, b), (wa, wb) in zip(sp, want)), str(sp))

    # —— 桩：embed 返回固定的单位化 192 维向量；记下每次喂进去的音频长度
    rng = np.random.RandomState(7)
    VEC = rng.randn(192)
    VEC /= np.linalg.norm(VEC)
    calls = []

    def stub_embed(wav):
        calls.append(len(wav) / SR)
        return VEC

    S.embed = stub_embed

    base = os.path.join(TMP, "phone_base")           # 故意不先建：新用户还没有数据目录，enroll_audio 要自己建 voiceprint/
    P, meta = S.enroll_audio(base, good)
    npy, js = S.vp_paths(base, "本人")
    check("enroll_audio：写出了 <base>/voiceprint/本人.npy 和 本人.json", os.path.isfile(npy) and os.path.isfile(js))
    arr = np.load(npy)
    check("npy 形状 (1,192)、float32", arr.shape == (1, 192) and arr.dtype == np.float32, f"{arr.shape} {arr.dtype}")
    check("npy 里的原型已单位化（范数≈1）", abs(float(np.linalg.norm(arr[0])) - 1.0) < 1e-4, str(np.linalg.norm(arr[0])))
    check("三个人声段各算一次嵌入（切片长度和造的音频一致）", len(calls) == 3 and all(abs(c - w) < 0.2 for c, w in zip(calls, (4, 5, 6))), str(calls))
    check("返回值就是存下的内容", P.shape == (1, 192) and np.allclose(P.astype("float32"), arr))
    check("固定向量的桩：原型就是这个向量（余弦≈1）", abs(float(arr[0].astype("float64") @ VEC) - 1.0) < 1e-4)
    j = json.load(open(js, encoding="utf-8"))
    check("json 字段齐全：model / prototypes / sentences / total_sec / updated",
          all(k in j for k in ("model", "prototypes", "sentences", "total_sec", "updated")), str(list(j)))
    check("json：model 是配置里的声纹模型，sentences 为空列表", j["model"] == S.MODEL_ID and j["sentences"] == [])
    p0 = j["prototypes"][0] if j.get("prototypes") else {}
    check("json：prototypes 只有一个，记 day 空、range 文件名、n 片段数、sec 人声秒数",
          len(j["prototypes"]) == 1 and p0.get("day") == "" and p0.get("range") == "owner.wav" and p0.get("n") == 3 and abs(p0.get("sec", 0) - 15.0) < 0.3, str(p0))
    check("json：total_sec 等于各原型秒数之和", abs(j["total_sec"] - sum(p["sec"] for p in j["prototypes"])) < 1e-6)
    lv = S.load_voiceprint(base)
    check("load_voiceprint 读得回来（(1,192)）", lv.shape == (1, 192))

    # —— 加权：三段嵌入各不相同时，原型 = 按时长（上限 ENROLL_CAP）加权后单位化
    E = rng.randn(3, 192)
    E /= np.linalg.norm(E, axis=1, keepdims=True)
    seq = []

    def stub_by_order(wav):
        seq.append(len(wav) / SR)
        return E[len(seq) - 1]

    S.embed = stub_by_order
    Pw, _ = S.enroll_audio(base, good, name="加权", save=False)
    exp = sum(E[i] * min(d, S.ENROLL_CAP) for i, d in enumerate(seq))
    exp /= np.linalg.norm(exp)
    check("原型按时长加权求平均再单位化", np.allclose(Pw[0], exp, atol=1e-4) and abs(np.linalg.norm(Pw[0]) - 1) < 1e-6, f"最大偏差 {np.abs(Pw[0] - exp).max():.2e}")      # 权重用的是段的起止秒，喂给 embed 的是取整到采样点的切片，差 1e-5 量级
    check("save=False 不写文件", not os.path.exists(S.vp_paths(base, "加权")[0]))
    S.embed = stub_embed

    # —— --add：在已有声纹后面追加一个原型
    P2, meta2 = S.enroll_audio(base, long_, add=True)
    arr2 = np.load(npy)
    j2 = json.load(open(js, encoding="utf-8"))
    check("add=True：npy 变成 (2,192)，前一个原型原样保留", arr2.shape == (2, 192) and np.allclose(arr2[0], arr[0]), str(arr2.shape))
    check("add=True：json 的 prototypes 有 2 个，第二个记新文件；total_sec 累加",
          len(j2["prototypes"]) == 2 and j2["prototypes"][1]["range"] == "owner_long.wav" and j2["sentences"] == []
          and abs(j2["total_sec"] - (j2["prototypes"][0]["sec"] + j2["prototypes"][1]["sec"])) < 1e-6, str(j2["prototypes"]))
    check("load_voiceprint 读追加后的声纹 (2,192)", S.load_voiceprint(base).shape == (2, 192))
    S.enroll_audio(base, good)
    check("不加 add：重新生成，只剩 1 个原型", np.load(npy).shape == (1, 192))

    # —— 警告与拒绝
    _, err15 = stderr_of(S.enroll_audio, base, good, "警告测试", False, False)
    check("人声 15 秒（不足 30 秒）：给警告", "警告" in err15, err15[-200:])
    _, err36 = stderr_of(S.enroll_audio, base, long_, "无警告测试", False, False)
    check("人声 36 秒：没有警告", "警告" not in err36, err36[-200:])
    n_before = len(calls)
    r, _ = stderr_of(S.enroll_audio, base, short, "拒绝测试")
    check("人声不足 10 秒：拒绝（退出信息说明太少）", isinstance(r, SystemExit) and "太少" in str(r), str(r))
    check("被拒绝时不算嵌入、不写任何文件", len(calls) == n_before and not os.path.exists(S.vp_paths(base, "拒绝测试")[0]) and not os.path.exists(S.vp_paths(base, "拒绝测试")[1]))
    silent = os.path.join(TMP, "silent.wav")
    make_wav(silent, [("sil", 5.0)])
    r, _ = stderr_of(S.enroll_audio, base, silent, "静音测试")
    check("整段静音：拒绝", isinstance(r, SystemExit) and "太少" in str(r), str(r))

    # —— Silero 那条路：换一个假的 torch / silero_vad 模块，时间戳 [(0,5s),(7,13s),(15,15.5s)]，最后一段太短会被丢掉
    fake_torch = types.ModuleType("torch")
    fake_torch.set_num_threads = lambda n: None
    fake_torch.from_numpy = lambda a: a
    fake_silero = types.ModuleType("silero_vad")
    fake_silero.load_silero_vad = lambda: object()
    fake_silero.get_speech_timestamps = lambda audio, model, **kw: [{"start": 0, "end": 5 * SR}, {"start": 7 * SR, "end": 13 * SR},
                                                                      {"start": 15 * SR, "end": int(15.5 * SR)}]
    saved = (sys.modules.get("torch"), sys.modules.get("silero_vad"))
    sys.modules["torch"], sys.modules["silero_vad"] = fake_torch, fake_silero
    try:
        sp2 = S.speech_spans(S.decode_file(good))
        check("speech_spans（Silero 那条路）：用 get_speech_timestamps 的结果（秒），间隔小于 1.5 秒的并段",
              [(round(a, 2), round(b, 2)) for a, b in sp2] == [(0.0, 5.0), (7.0, 13.0), (15.0, 15.5)], str(sp2))
        calls.clear()
        S.enroll_audio(base, good, "silero测试", False, False)
        check("Silero 路径下 enroll_audio 丢掉短于 MIN_SEC 的片段（只算 2 段）", len(calls) == 2, str(calls))
    finally:
        sys.modules["torch"], sys.modules["silero_vad"] = saved

    # —— 命令行 enroll-file
    base2 = os.path.join(TMP, "cli_base")
    code, err = run_main(["enroll-file", good, "--base", base2])
    check("命令行 enroll-file：--base 写在子命令后面，正常结束并写出声纹", code is None and np.load(S.vp_paths(base2, "本人")[0]).shape == (1, 192), f"{code} {err[-200:]}")
    code, err = run_main(["enroll-file", good, "--base", base2, "--add", "--name", "本人"])
    check("命令行 enroll-file --add：追加成 (2,192)", code is None and np.load(S.vp_paths(base2, "本人")[0]).shape == (2, 192), f"{code} {err[-200:]}")
    code, err = run_main(["--base", base2, "enroll-file", good, "--name", "另一个"])
    check("命令行：--base 写在子命令前面也行；--name 换名字", code is None and os.path.exists(S.vp_paths(base2, "另一个")[0]), f"{code} {err[-200:]}")
    code, err = run_main(["enroll-file", short, "--base", os.path.join(TMP, "cli_base3")])
    check("命令行：人声太少时退出码非 0", code not in (None, 0), str(code))
    code, err = run_main(["enroll-file", os.path.join(TMP, "没有这个文件.wav"), "--base", base2])
    check("命令行：音频文件不存在 → 退出码 2", code == 2, f"{code} {err[-120:]}")
    saved_base, S.BASE = S.BASE, None          # 模拟没配手机（BASE 为 None）
    try:
        code, err = run_main(["enroll-file", good])
        check("没配手机又没给 --base：退出码 2，并说清怎么办", code == 2 and "--base" in err, f"{code} {err[-120:]}")
        code, err = run_main(["score", "2026-01-01"])
        check("没配手机又没给 --base：score 也是退出码 2", code == 2, f"{code} {err[-120:]}")
    finally:
        S.BASE = saved_base
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
