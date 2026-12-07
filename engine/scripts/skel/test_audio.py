#!/usr/bin/env python3
"""test_audio：audio_proc.py 对 MiniMax 422「No clear speaker was detected」的处理（2026-10-17）的离线测试；
2026-11-10 加：429 额度用尽的熔断（立刻停、不重试、状态不动、提醒一次、记号、退出码 75、恢复后接着转）、422 new_sensitive（记 blocked、不再重送）、
处理顺序（今天昨天先做）、文件中途停过重做时转好的块不重送、同一块重做时句子不重复。
不连 MiniMax、不跑 ffmpeg 和 Silero（asr、decode、vad_segments、write_chunk 都换成假的），状态和转写写在临时目录；
audio_proc 要 numpy 和 soundfile，没装（系统 python3.13）就塞假模块，测试逻辑用不到它们。

  cd scripts && python3 skel/test_audio.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import io
import json
import os
import sys
import tempfile
import types
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
for mod in ("numpy", "soundfile"):
    try:
        __import__(mod)
    except ImportError:
        sys.modules[mod] = types.ModuleType(mod)
TMP = tempfile.mkdtemp(prefix="test_audio_")
import audio_proc as A  # noqa: E402
A.asr_limit.path = lambda: os.path.join(TMP, "asr_limited.json")      # 熔断记号写进临时目录，不碰这台机器真实的 state_dir

FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


BODY_422 = '{"type":"error","error":{"type":"unprocessable_entity_error","message":"No clear speaker was detected. Please check the audio and try again. (711)","http_code":"422"}}'

# ---------------------------------------------------------------- 识别 422
check("is_no_speaker：422 + 文案", A.is_no_speaker(422, BODY_422))
check("is_no_speaker：422 + 只有 (711)", A.is_no_speaker(422, "xx (711)"))
check("is_no_speaker：别的 422 不算，401/429/500 不算", not A.is_no_speaker(422, "invalid params") and not A.is_no_speaker(401, BODY_422) and not A.is_no_speaker(500, BODY_422))


def http_err(code, body):
    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(body.encode()))


def fake_urlopen(code, body):
    def f(req, timeout=0):
        raise http_err(code, body)
    return f


mp3 = os.path.join(TMP, "c.mp3")
open(mp3, "wb").write(b"x")
os.environ["MINIMAX_API_KEY"] = "k"
real_urlopen, real_sleep = A.urllib.request.urlopen, A.time.sleep
A.time.sleep = lambda s: None
try:
    A.urllib.request.urlopen = fake_urlopen(422, BODY_422)
    try:
        A.asr(mp3)
        got = None
    except Exception as e:  # noqa: BLE001
        got = e
    check("asr：422 无说话人 → 抛 NoSpeaker（不重试、不当错误）", isinstance(got, A.NoSpeaker), repr(got))
    A.urllib.request.urlopen = fake_urlopen(401, '{"error":"invalid api key"}')
    try:
        A.asr(mp3)
        got = None
    except Exception as e:  # noqa: BLE001
        got = e
    check("asr：401（密钥错）仍是普通错误 RuntimeError，不是 NoSpeaker", isinstance(got, RuntimeError) and not isinstance(got, A.NoSpeaker), repr(got))
    A.urllib.request.urlopen = fake_urlopen(422, '{"error":"other 422"}')
    try:
        A.asr(mp3)
        got = None
    except Exception as e:  # noqa: BLE001
        got = e
    check("asr：别的 422 仍是普通错误", isinstance(got, RuntimeError) and not isinstance(got, A.NoSpeaker), repr(got))
finally:
    A.urllib.request.urlopen, A.time.sleep = real_urlopen, real_sleep

# ---------------------------------------------------------------- process_file：无人声块不再抛错、不再重送
base = os.path.join(TMP, "phone")
os.makedirs(os.path.join(base, "audio", "apprec"), exist_ok=True)
audio = os.path.join(base, "audio", "apprec", "rec_20261016_123348.m4a")
open(audio, "wb").write(b"x" * 100)
calls = {"asr": 0}
SEGS = [(0.2, 9.1)]
ASR_MODE = {"mode": "422"}


def fake_asr(path, retries=3):
    calls["asr"] += 1
    if ASR_MODE["mode"] == "422":
        raise A.NoSpeaker("HTTP 422 " + BODY_422)
    return {"segments": [{"start": 0.0, "end": 2.0, "text": "你好", "speaker": "S1"}]}


saved = (A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr)
A.probe_duration = lambda p: 69.25
A.decode = lambda path, start, end, out: open(out, "wb").write(b"w")
A.vad_segments = lambda wav: list(SEGS)
A.write_chunk = lambda wav, chunk, out_mp3: (open(out_mp3, "wb").write(b"m"), [(0.0, chunk[0][1] - chunk[0][0], chunk[0][0])])[1]
A.asr = fake_asr
try:
    st, rows = {}, []
    speech = A.process_file(base, "apprec", audio, st, rows)
    check("process_file：422 无人声块 → 不抛异常，没有句子，done_sec 前进到文件末尾", rows == [] and st.get("done_sec") == 69.25 and "error" not in st, str(st))
    nv = st.get("no_voice") or []
    check("状态里有 no_voice 记录：块名、时刻、人声检测秒数、原因、mp3 路径", len(nv) == 1 and nv[0]["vad_sec"] == 8.9 and "No clear speaker" in nv[0]["reason"] and nv[0]["mp3"].endswith(".mp3") and nv[0]["t"], str(nv))
    chunk_json = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(base, "speech")) for f in fs if f.endswith(".json")]
    cj = json.load(open(chunk_json[0], encoding="utf-8")) if chunk_json else {}
    check("块的 .json 里 asr.no_speaker=true（结果里看得出是无人声，不是漏了）", len(chunk_json) == 1 and cj.get("asr", {}).get("no_speaker") is True, str(cj)[:200])
    # 主循环：这样的文件处理完就 finished，下次运行不再碰（不再送 MiniMax）
    state = {"apprec/rec_20261016_123348.m4a": {"error": "RuntimeError: HTTP 422 " + BODY_422, "start": 1.0}}
    A.sys.argv = ["audio_proc.py"]
    A.DISK = os.path.join(TMP, "disk")
    pb = os.path.join(A.DISK, "个人记录", "手机", "dev")
    os.makedirs(os.path.join(pb, "audio", "apprec"), exist_ok=True)
    audio2 = os.path.join(pb, "audio", "apprec", "rec_20261016_123348.m4a")
    open(audio2, "wb").write(b"x" * 100)
    json.dump(state, open(os.path.join(pb, "audio", ".proc_state.json"), "w"))
    A.os.path.ismount = lambda p: True
    A.load_env = lambda: None
    calls["asr"] = 0
    A.main()
    s2 = json.load(open(os.path.join(pb, "audio", ".proc_state.json"), encoding="utf-8"))
    e = s2["apprec/rec_20261016_123348.m4a"]
    check("旧状态迁移：422 的 error 改记 no_voice + finished，error 去掉，一次都没送 MiniMax", e.get("finished") is True and "error" not in e and e["no_voice"][0].get("migrated") and calls["asr"] == 0, str(e))
    A.main()
    check("再跑一次主流程：仍然不送 MiniMax、状态不变", calls["asr"] == 0 and json.load(open(os.path.join(pb, "audio", ".proc_state.json"), encoding="utf-8")) == s2)

    # 一个新文件（没有旧状态）：第一次送一次拿到 422 → 记 no_voice 并 finished；第二次运行不再送
    audio3 = os.path.join(pb, "audio", "apprec", "rec_20261016_173514.m4a")
    open(audio3, "wb").write(b"x" * 100)
    calls["asr"] = 0
    A.main()
    s3 = json.load(open(os.path.join(pb, "audio", ".proc_state.json"), encoding="utf-8"))
    e3 = s3["apprec/rec_20261016_173514.m4a"]
    check("新文件第一次遇到 422：送了一次，记 no_voice、finished、没有 error", calls["asr"] == 1 and e3.get("finished") is True and "error" not in e3 and len(e3["no_voice"]) == 1, str(e3))
    A.main()
    check("新文件第二次运行：不再送 MiniMax（以前每次都重送）", calls["asr"] == 1)

    # 同一个文件里有人声块也有无人声块：有人声的照常出句子
    class Chunks:
        n = 0
    orig_make = A.make_chunks
    A.make_chunks = lambda segs, clk=None: [[(0.2, 5.0)], [(8.0, 12.0)]]

    def mixed_asr(path, retries=3):
        Chunks.n += 1
        if Chunks.n == 1:
            return {"segments": [{"start": 0.0, "end": 2.0, "text": "你好呀", "speaker": "S1"}]}
        raise A.NoSpeaker("HTTP 422 " + BODY_422)
    A.asr = mixed_asr
    st4, rows4 = {}, []
    audio4 = os.path.join(base, "audio", "apprec", "rec_20261016_224157.m4a")
    open(audio4, "wb").write(b"x")
    A.process_file(base, "apprec", audio4, st4, rows4)
    A.make_chunks = orig_make
    check("一个文件里一块有人声、一块无人声：有人声的出句子，无人声的记 no_voice，不整体报错", len(rows4) == 1 and rows4[0]["text"] == "你好呀" and len(st4["no_voice"]) == 1 and "error" not in st4, str((rows4, st4)))
    # 别的错误（比如 401）仍然是文件级 error、不 finished
    A.asr = lambda path, retries=3: (_ for _ in ()).throw(RuntimeError("HTTP 401 invalid api key"))
    s5 = {}
    try:
        A.process_file(base, "apprec", audio4, s5, [])
        raised = False
    except RuntimeError:
        raised = True
    check("别的错误（401）仍然抛出，由主循环记 error、不 finished（会重试）", raised and not s5.get("finished"))
finally:
    A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr = saved

# ---------------------------------------------------------------- migrate_no_voice 边界
check("migrate：没有 error / 已 finished / 别的错误都不动", not A.migrate_no_voice("k", {}) and not A.migrate_no_voice("k", {"error": "x", "finished": True})
      and not A.migrate_no_voice("k", {"error": "RuntimeError: HTTP 401 bad"}) and not A.migrate_no_voice("k", {"error": "RuntimeError: HTTP 422 invalid params"}))

import shutil  # noqa: E402

# ================================================================ 2026-11-10：限流熔断、new_sensitive、处理顺序
import datetime as dt  # noqa: E402

BODY_429 = '{"type":"error","error":{"type":"rate_limit_error","message":"已达到 Token Plan 用量上限：请升级 Token Plan 套餐或购买积分补充用量。 (2056)","http_code":"429"}}'
BODY_SENS = '{"type":"error","error":{"type":"unprocessable_entity_error","message":"output new_sensitive (1027)","http_code":"422"}}'

check("is_quota_exhausted：429 + 用量上限字样 → 是", A.is_quota_exhausted(429, BODY_429))
check("is_quota_exhausted：402 欠费 → 是；403 + 额度字样 → 是", A.is_quota_exhausted(402, "") and A.is_quota_exhausted(403, "Token Plan 到期"))
check("is_quota_exhausted：没有额度字样的 429 不算（可能是瞬时限流）；401 即使带字样也不算（密钥错仍是普通错误）；500 不算",
      not A.is_quota_exhausted(429, '{"error":"too many requests"}') and not A.is_quota_exhausted(401, BODY_429) and not A.is_quota_exhausted(500, BODY_429))
check("is_sensitive：422 + new_sensitive / (1027) → 是；无人声的 422、别的 422、非 422 都不是",
      A.is_sensitive(422, BODY_SENS) and A.is_sensitive(422, "xx (1027)") and not A.is_sensitive(422, BODY_422) and not A.is_sensitive(422, "invalid params") and not A.is_sensitive(500, BODY_SENS))

sleeps, urlcalls = [], []
real_urlopen, real_sleep = A.urllib.request.urlopen, A.time.sleep
A.time.sleep = lambda s: sleeps.append(s)
os.environ["MINIMAX_API_KEY"] = "k"


def counting_urlopen(code, body, ok_after=None):
    def f(req, timeout=0):
        urlcalls.append(1)
        if ok_after is not None and len(urlcalls) > ok_after:
            return io.BytesIO(b'{"segments": []}')
        raise http_err(code, body)
    return f


def try_asr():
    del sleeps[:], urlcalls[:]
    try:
        A.asr(mp3)
        return None
    except Exception as e:  # noqa: BLE001
        return e


try:
    A.urllib.request.urlopen = counting_urlopen(429, BODY_429)
    got = try_asr()
    check("asr：429 用量上限 → 抛 RateLimited，只送 1 次、一次都没睡（11-10 上午每个文件重试三次白耗 65 秒）", isinstance(got, A.RateLimited) and len(urlcalls) == 1 and sleeps == [], (repr(got), urlcalls, sleeps))
    A.urllib.request.urlopen = counting_urlopen(429, '{"error":"too many requests"}')
    got = try_asr()
    check("asr：没有额度字样的 429 → 先重试三次（睡 10、20 秒，最后一次后不再睡），三次都不行才抛 RateLimited", isinstance(got, A.RateLimited) and len(urlcalls) == 3 and sleeps == [10, 20], (repr(got), urlcalls, sleeps))
    A.urllib.request.urlopen = counting_urlopen(429, '{"error":"too many requests"}', ok_after=1)
    del sleeps[:], urlcalls[:]
    got = A.asr(mp3)
    check("asr：瞬时 429 后面一次成功 → 正常返回结果，不熔断", got == {"segments": []} and len(urlcalls) == 2)
    A.urllib.request.urlopen = counting_urlopen(422, BODY_SENS)
    got = try_asr()
    check("asr：422 new_sensitive → 抛 SensitiveOutput（不重试、不是 NoSpeaker、不是 RateLimited）", isinstance(got, A.SensitiveOutput) and not isinstance(got, (A.NoSpeaker, A.RateLimited)) and len(urlcalls) == 1 and sleeps == [], (repr(got), urlcalls))
    A.urllib.request.urlopen = counting_urlopen(500, "boom")
    got = try_asr()
    check("asr：500 重试三次后仍是普通 RuntimeError，不是 RateLimited", isinstance(got, RuntimeError) and not isinstance(got, A.RateLimited) and len(urlcalls) == 3, repr(got))
    A.urllib.request.urlopen = counting_urlopen(401, '{"error":"invalid api key"}')
    got = try_asr()
    check("asr：401 密钥错仍是普通错误（立刻抛、不重试）", isinstance(got, RuntimeError) and not isinstance(got, A.RateLimited) and len(urlcalls) == 1, repr(got))
finally:
    A.urllib.request.urlopen, A.time.sleep = real_urlopen, real_sleep

# ---------------------------------------------------------------- 处理顺序
today = dt.date(2026, 11, 10)
names = ["rec_20261027_120000.m4a", "rec_20261110_070000.m4a", "rec_20261105_100000.m4a", "rec_20261109_230000.m4a", "rec_20261110_153000.m4a"]
items = [("apprec", n, n, os.path.join(TMP, n)) for n in names]
order = [it[1] for it in A.work_order(items, today)]
check("处理顺序：今天、昨天的在前且新的在前，更早的积压在后且旧的在前", order == ["rec_20261110_153000.m4a", "rec_20261110_070000.m4a", "rec_20261109_230000.m4a", "rec_20261027_120000.m4a", "rec_20261105_100000.m4a"], str(order))
odd_new, odd_old = os.path.join(TMP, "未命名新.mp3"), os.path.join(TMP, "未命名旧.mp3")
for pth, ts in ((odd_new, dt.datetime(2026, 11, 10, 9, 0).timestamp()), (odd_old, dt.datetime(2026, 10, 1, 9, 0).timestamp())):
    open(pth, "wb").write(b"x")
    os.utime(pth, (ts, ts))
order = [it[1] for it in A.work_order([("call", "未命名旧.mp3", "未命名旧.mp3", odd_old), ("call", "未命名新.mp3", "未命名新.mp3", odd_new), ("apprec", names[0], names[0], "x")], today)]
check("处理顺序：文件名认不出时间的用修改时间", order == ["未命名新.mp3", names[0], "未命名旧.mp3"] or order == ["未命名新.mp3", "未命名旧.mp3", names[0]], str(order))
check("处理顺序：.partial 的文件名也认", A.work_order([("recorder", "2026年11月10日 17点07分.mp3.partial", "x", "x"), ("recorder", "2026年10月01日 17点07分.mp3", "y", "y")], today)[0][1].endswith(".partial"))

# ---------------------------------------------------------------- process_file：new_sensitive → blocked，不再重送；文件中途停过重做不重送转好的块
base2 = os.path.join(TMP, "phone2")
os.makedirs(os.path.join(base2, "audio", "apprec"), exist_ok=True)
audio_s = os.path.join(base2, "audio", "apprec", "rec_20261105_223000.m4a")
open(audio_s, "wb").write(b"x" * 100)
calls2 = {"asr": []}
CHUNKS = [[(0.2, 5.0)], [(8.0, 12.0)], [(20.0, 26.0)]]
saved = (A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks)
A.probe_duration = lambda p: 60.0
A.decode = lambda path, start, end, out: open(out, "wb").write(b"w")
A.vad_segments = lambda wav: [seg for ch in CHUNKS for seg in ch]
A.write_chunk = lambda wav, chunk, out_mp3: (open(out_mp3, "wb").write(b"m"), [(0.0, chunk[0][1] - chunk[0][0], chunk[0][0])])[1]
A.make_chunks = lambda segs, clk=None: [list(c) for c in CHUNKS]


def scripted_asr(plan):
    """plan：按块顺序的结果（dict 或异常）；记录每次送了哪一块。"""
    def f(path, retries=3, word=False):
        calls2["asr"].append(os.path.basename(path))
        r = plan[len(calls2["asr"]) - 1] if len(calls2["asr"]) <= len(plan) else {"segments": [{"start": 0.0, "end": 1.0, "text": "补的", "speaker": "S1"}]}
        if isinstance(r, Exception):
            raise r
        return r
    return f


try:
    ok1 = {"segments": [{"start": 0.0, "end": 2.0, "text": "第一块", "speaker": "S1"}]}
    ok3 = {"segments": [{"start": 0.0, "end": 2.0, "text": "第三块", "speaker": "S1"}]}
    A.asr = scripted_asr([ok1, A.SensitiveOutput("HTTP 422 " + BODY_SENS), ok3])
    st6, rows6 = {}, []
    A.process_file(base2, "apprec", audio_s, st6, rows6)
    bl = st6.get("blocked") or []
    check("new_sensitive：中间一块被拦 → 另两块照常出句子，文件处理完（done_sec 前进），没有 error", [r["text"] for r in rows6] == ["第一块", "第三块"] and st6.get("done_sec") == 60.0 and "error" not in st6, str((rows6, st6)))
    check("new_sensitive：记进 blocked（块名、时刻、人声秒数、mp3、原因里写 new_sensitive 和要听原音），不记进 no_voice",
          len(bl) == 1 and bl[0]["vad_sec"] == 4.0 and bl[0]["mp3"].endswith(".mp3") and "new_sensitive" in bl[0]["reason"] and "原音" in bl[0]["reason"] and "no_voice" not in st6, str(bl))
    cj = [json.load(open(os.path.join(dp, f), encoding="utf-8")) for dp, _, fs in os.walk(os.path.join(base2, "speech")) for f in sorted(fs) if f.endswith(".json")]
    check("new_sensitive：被拦那块的 .json 里 asr.blocked = new_sensitive，块的 mp3 还在", sum(1 for c in cj if c["asr"].get("blocked") == "new_sensitive") == 1
          and len([f for _, _, fs in os.walk(os.path.join(base2, "speech")) for f in fs if f.endswith(".mp3")]) == 3, str(cj)[:200])
    # 重做同一个文件（比如状态被清掉）：三块都有缓存，不再送 MiniMax
    n_before = len(calls2["asr"])
    st7, rows7 = {}, []
    A.process_file(base2, "apprec", audio_s, st7, rows7)
    check("重做同一个文件：三块都用上次的结果，一次都不再送 MiniMax（被拦的那块也不重送），句子和上次一样", len(calls2["asr"]) == n_before and [r["text"] for r in rows7] == ["第一块", "第三块"] and len(st7.get("blocked") or []) == 1, str((calls2["asr"][n_before:], rows7, st7)))

    # 文件中途限流：第一块成功、第二块 RateLimited
    shutil.rmtree(os.path.join(base2, "speech"))
    del calls2["asr"][:]
    A.asr = scripted_asr([ok1, A.RateLimited("HTTP 429 " + BODY_429)])
    st8, rows8 = {}, []
    try:
        A.process_file(base2, "apprec", audio_s, st8, rows8)
        raised = None
    except A.RateLimited as e:
        raised = e
    check("中途限流：RateLimited 一路抛出来（不被吞成普通错误）；文件状态原样（没有 done_sec、没有 finished）", raised is not None and "done_sec" not in st8 and not st8.get("finished"), str((raised, st8)))
    check("中途限流：已转好的第一块留着 .json（asr 有结果），第二块没有", len([1 for dp, _, fs in os.walk(os.path.join(base2, "speech")) for f in fs if f.endswith(".json")]) == 1)
    # 额度恢复后重做：第一块用缓存不重送，只送第二、三块
    del calls2["asr"][:]
    A.asr = scripted_asr([{"segments": [{"start": 0.0, "end": 1.0, "text": "第二块", "speaker": "S1"}]}, ok3])
    st9, rows9 = {}, []
    A.process_file(base2, "apprec", audio_s, st9, rows9)
    check("恢复后重做：第一块不重送（只送了 2 次），三块的句子都在、done_sec 前进", len(calls2["asr"]) == 2 and [r["text"] for r in rows9] == ["第一块", "第二块", "第三块"] and st9.get("done_sec") == 60.0, str((calls2["asr"], rows9)))
    # 切法变了（缓存的映射对不上）→ 不用缓存
    # 要第一块（映射 0.0–4.8、原始位置 0.2）的 .json：os.walk 的顺序随文件系统变（APFS 按名字、Linux 不保证），不能取「第一个」
    cjs = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(base2, "speech")) for f in sorted(fs) if f.endswith(".json")]
    cjp = [p for p in cjs if json.load(open(p, encoding="utf-8")).get("mapping", [[None]])[0] == [0.0, 4.8, 0.2]][0]
    c0 = json.load(open(cjp, encoding="utf-8"))
    c0["mapping"][0][1] += 3.0
    json.dump(c0, open(cjp, "w", encoding="utf-8"))
    check("缓存：映射对不上（切法变了）→ 不用", A.cached_asr(cjp[:-5], [(0.0, 4.8, 0.2)]) is None)
    c0["mapping"][0][1] -= 3.0
    json.dump(c0, open(cjp, "w", encoding="utf-8"))
    check("缓存：映射一致 → 返回上次的转写结果（对照）", (A.cached_asr(cjp[:-5], [(0.0, 4.8, 0.2)]) or {}).get("segments") is not None)
    check("缓存：没有 .json / 读不出 → None", A.cached_asr(os.path.join(TMP, "不存在"), [(0.0, 1.0, 0.0)]) is None)
finally:
    A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks = saved

# ---------------------------------------------------------------- write_transcripts：同一块重做按（文件、块名）替换，不重复
tb = os.path.join(TMP, "phone3")
os.makedirs(tb, exist_ok=True)
t1 = dt.datetime(2026, 11, 10, 12, 31).timestamp()
mk = lambda f, ch, t, txt: {"t": t, "end": t + 1, "src": "apprec", "file": f, "chunk": ch, "spk": "S1", "text": txt}
A.write_transcripts(tb, [mk("a.m4a", "123015_apprec", t1, "旧一"), mk("a.m4a", "123635_apprec", t1 + 300, "旧二"), mk("b.m4a", "123015_apprec", t1 + 900, "别的文件")])
A.write_transcripts(tb, [mk("a.m4a", "123015_apprec", t1, "新一")])
got = [json.loads(x)["text"] for x in open(os.path.join(tb, "transcripts", "2026-11-10.jsonl"), encoding="utf-8")]
check("write_transcripts：同文件同块名重做 → 旧句子被替换，别的块、别的文件同名块不动", got == ["新一", "旧二", "别的文件"], str(got))
A.write_transcripts(tb, [mk("a.m4a", "123015_apprec", t1, "新一")])
got = [json.loads(x)["text"] for x in open(os.path.join(tb, "transcripts", "2026-11-10.jsonl"), encoding="utf-8")]
check("write_transcripts：同样的内容再写一遍不重复（幂等）", got == ["新一", "旧二", "别的文件"], str(got))

# ---------------------------------------------------------------- main：熔断
alerts = []
import notifier  # noqa: E402
real_send = notifier.send
notifier.send = lambda text, key=None, **kw: (alerts.append((text, key)), {"ok": True, "kind": "file", "note": "测试：提醒已记"})[1]
mb = os.path.join(TMP, "disk2", "个人记录", "手机", "dev")
for sub in ("apprec", "call"):
    os.makedirs(os.path.join(mb, "audio", sub), exist_ok=True)
FN = {"old": "rec_20261020_090000.m4a", "yday": "rec_20261109_210000.m4a", "today": "rec_20261110_130000.m4a"}
for n in FN.values():
    open(os.path.join(mb, "audio", "apprec", n), "wb").write(b"x" * 100)
open(os.path.join(mb, "audio", "call", "13800138000_20261110100000.mp3"), "wb").write(b"x" * 100)
json.dump({"apprec/" + FN["old"]: {"done_sec": 60.0, "finished": True}}, open(os.path.join(mb, "audio", ".proc_state.json"), "w"))
real_today = A.dt.date
saved = (A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks, A.DISK, A.sys.argv)
A.DISK = os.path.join(TMP, "disk2")
A.sys.argv = ["audio_proc.py"]
A.os.path.ismount = lambda p: True
A.probe_duration = lambda p: 60.0
A.decode = lambda path, start, end, out: open(out, "wb").write(b"w")
A.vad_segments = lambda wav: [(0.2, 5.0)]
A.write_chunk = lambda wav, chunk, out_mp3: (open(out_mp3, "wb").write(b"m"), [(0.0, chunk[0][1] - chunk[0][0], chunk[0][0])])[1]
A.make_chunks = lambda segs, clk=None: [[(0.2, 5.0)]]
sent_names, mode_asr = [], {"m": "limit"}
class FakeToday(dt.date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 10)
A.dt.date = FakeToday


def main_asr(path, retries=3, word=False):
    sent_names.append(os.path.basename(path))
    if mode_asr["m"] == "limit":
        raise A.RateLimited("HTTP 429 " + BODY_429)
    return {"segments": [{"start": 0.0, "end": 2.0, "text": "整理好的话", "speaker": "S1"}]}


def read_state():
    return json.load(open(os.path.join(mb, "audio", ".proc_state.json"), encoding="utf-8"))


try:
    A.asr = main_asr
    rc = A.main()
    s_ = read_state()
    check("熔断：main 返回 75（限流，下次再来）", rc == A.RATE_LIMIT_RC == 75, rc)
    check("熔断：只送了 1 次 MiniMax（今天 13:00 的最新先做、第一次就停，后面的文件一个都没试）", sent_names == ["130000_apprec.mp3"], sent_names)
    e_today = s_.get("apprec/" + FN["today"], {})
    check("熔断：被拦下的那个文件状态原样（没有 done_sec、没有 finished），error 写明 RateLimited", not e_today.get("finished") and "done_sec" not in e_today and "RateLimited" in e_today.get("error", ""), str(e_today))
    check("熔断：后面的文件（昨天的、通话）一个都没碰（状态里连条目都没有）", "apprec/" + FN["yday"] not in s_ and "call/13800138000_20261110100000.mp3" not in s_, str(list(s_)))
    check("熔断：旧状态向后兼容——原来 finished 的文件还是 finished", s_["apprec/" + FN["old"]] == {"done_sec": 60.0, "finished": True})
    check("熔断：没有转写文字落盘（没做完的文件，句子先不落盘）", not os.path.exists(os.path.join(mb, "transcripts")) or not os.listdir(os.path.join(mb, "transcripts")))
    info = A.asr_limit.read()
    check("熔断：写了熔断记号（since、reason）", info and info.get("since") and "用量上限" in info.get("reason", ""), str(info))
    check("熔断：飞书提醒发了 1 条，说的是「转写额度暂时用尽、恢复后自动接着转」，不是整理失败", len(alerts) == 1 and "转写额度暂时用尽" in alerts[0][0] and "自动接着转" in alerts[0][0] and "整理失败" not in alerts[0][0] and "没发布" not in alerts[0][0], str(alerts))
    print("   （限流提醒文案）" + alerts[0][0])
    rc = A.main()
    check("再跑一次仍限流：还是 75，提醒不重复刷屏（12 小时内同一次限流只提醒一次）", rc == 75 and len(alerts) == 1 and len(sent_names) == 2, (rc, len(alerts), sent_names))
    # 记号里的提醒时刻回拨 13 小时 → 允许再提醒一次
    info = A.asr_limit.read()
    info["alerted"] = (dt.datetime.now() - dt.timedelta(hours=13)).strftime("%Y-%m-%d %H:%M:%S")
    json.dump(info, open(A.asr_limit.path(), "w", encoding="utf-8"))
    A.main()
    check("过了 12 小时还限流：再提醒一次", len(alerts) == 2, len(alerts))
    # 额度恢复
    mode_asr["m"] = "ok"
    del sent_names[:]
    rc = A.main()
    s_ = read_state()
    check("额度恢复后：返回 0，所有文件处理完（finished），旧的不再重做", rc == 0 and all(s_.get("apprec/" + n, {}).get("finished") for n in FN.values()) and s_.get("call/13800138000_20261110100000.mp3", {}).get("finished")
          and not any(n.startswith("rec_20261020") or n == FN["old"] for n in sent_names), (rc, sent_names))
    check("额度恢复后：error 去掉、熔断记号清掉", all("error" not in v for v in s_.values()) and A.asr_limit.read() is None, str(A.asr_limit.read()))
    check("额度恢复后：转写文字落盘", os.path.exists(os.path.join(mb, "transcripts", "2026-11-10.jsonl")) and os.path.exists(os.path.join(mb, "transcripts", "2026-11-09.jsonl")))
    check("额度恢复后的处理顺序：今天的新的在前（13:00、再 10:00 的通话），再昨天的；更早的已完成不重做", sent_names == ["130000_apprec.mp3", "100000_call.mp3", "210000_apprec.mp3"], sent_names)
finally:
    A.probe_duration, A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks, A.DISK, A.sys.argv = saved
    A.dt.date = real_today
    notifier.send = real_send

# ---------------------------------------------------------------- 分声道（微信通话）那条路：new_sensitive 记 blocked、限流照样一路抛出
bsp = os.path.join(TMP, "phone4")
os.makedirs(os.path.join(bsp, "audio", "app_call"), exist_ok=True)
call_f = os.path.join(bsp, "audio", "app_call", "微信录音 某人_20261110110410.aac")
open(call_f, "wb").write(b"x")
saved = (A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks)
A.decode = lambda path, start, end, out, pan=None: open(out, "wb").write(b"w")
A.vad_segments = lambda wav, min_seg=None: [(0.2, 5.0)]
A.write_chunk = lambda wav, chunk, out_mp3: (open(out_mp3, "wb").write(b"m"), [(0.0, chunk[0][1] - chunk[0][0], chunk[0][0])])[1]
A.make_chunks = lambda segs, clk=None: [[(0.2, 5.0)]]
side_calls = []


def side_asr(path, retries=3, word=False):
    side_calls.append(os.path.basename(path))
    if "L_" in os.path.basename(path):
        raise A.SensitiveOutput("HTTP 422 " + BODY_SENS)
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "本方的话", "speaker": "S1"}]}


try:
    A.asr = side_asr
    stc, rowsc = {"start": dt.datetime(2026, 11, 10, 11, 4, 10).timestamp(), "clock": "est"}, []
    A.process_file_split(bsp, "app_call", call_f, stc, rowsc, A.rec_clock.FileClock(stc["start"]), 60.0)
    check("分声道：左声道（对方）被 new_sensitive 拦 → 记 blocked，右声道（本方）照常出句子，done_sec 前进", len(stc.get("blocked") or []) == 1 and [r["text"] for r in rowsc] == ["本方的话"] and rowsc[0]["side"] == "本方" and stc.get("done_sec") == 60.0, str((stc, rowsc)))
    A.asr = lambda path, retries=3, word=False: (_ for _ in ()).throw(A.RateLimited("HTTP 429 " + BODY_429))
    shutil.rmtree(os.path.join(bsp, "speech"))
    stc2 = {"start": dt.datetime(2026, 11, 10, 11, 4, 10).timestamp(), "clock": "est"}
    try:
        A.process_file_split(bsp, "app_call", call_f, stc2, [], A.rec_clock.FileClock(stc2["start"]), 60.0)
        raised = None
    except A.RateLimited as e:
        raised = e
    check("分声道：限流一路抛出，done_sec 不前进", raised is not None and "done_sec" not in stc2, str((raised, stc2)))
finally:
    A.decode, A.vad_segments, A.write_chunk, A.asr, A.make_chunks = saved

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
