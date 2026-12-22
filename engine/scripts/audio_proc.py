#!/usr/bin/env python3
"""audio_proc：把 capture_pull 拉到数据盘的录音变成按真实时间排好的文字稿。要用 asr/.venv 的 Python（里面有 Silero VAD）：

  asr/.venv/bin/python scripts/audio_proc.py             处理所有没处理过的录音
  asr/.venv/bin/python scripts/audio_proc.py --dry-run   只做语音检测，报告有多少人声，不转写不写文件
  asr/.venv/bin/python scripts/audio_proc.py --remark    改了筛选规则后，给已有文字稿重打标记
  asr/.venv/bin/python scripts/audio_proc.py --purge-raw 处理成功的原始录音顺手删掉（试运行期先不开）

流程（每个录音文件，增量处理）：
1. ffmpeg 解成 16k 单声道，Silero 找人声段，间隔 1.5 秒内的并起来；全天录音大部分是静音，这一步砍掉九成以上。
2. 人声段按真实时间拼成不超过 480 秒的块（MiniMax 单次上限 500 秒），段之间垫 0.4 秒静音；
   相隔 5 分钟以上的不拼进同一块，免得两场对话的说话人编号混在一起。块存成 32kbps mp3（筛选后的人声音频，留 15 天，由 retention.py 清理）。
3. 每块送 MiniMax asr-1.0（verbose_json，带说话人 S1/S2 和句级时间），时间映射回真实时刻。
4. 标记：刷视频时段（usage 事件里抖音、小红书等在前台）的句子标 media；空的、乱码、智能体完成播报（TTS）标 drop。
   只标不删，提炼时跳过。
5. 写 transcripts/YYYY-MM-DD.jsonl（长期留）和同名 .md（给人和提炼看）。

全天录音的文件一直在长（录音机不停），capture_pull 把它增量拉成 .partial。这里对 .partial 也处理，
记住处理到第几秒（state 里的 done_sec），下次从那里接着；末尾还没说完的人声段留到下次，不切断句子。

时间换算（2026-10-15 改）：录音机只要麦克风被占用（微信通话、来电、语音输入……）就暂停，文件那段不写，释放后在同一个 mp3 里接着录。
所以「文件开始时刻 + 偏移」会随暂停越算越早（10-14 一天早了 38–48 分钟）。现在按录音机日志里的开始/暂停/恢复事件换算
（rec_clock.py，事件存档 audio/.rec_events.json 由 capture_pull 拉录音时顺带更新）；state 里每个全天录音文件多记
pauses（暂停段）和 clock（log=按日志，est=没有日志只能估算，句子带 tl:"est"）。通话录音（app_call）挂断才写完，没有暂停，沿用旧办法。

无人声（2026-10-17 加）：Silero 找到「像人声」的段、MiniMax 却回 HTTP 422「No clear speaker was detected (711)」的块，不是错误：
记进该文件 state 的 no_voice 列表（块名、时刻、秒数、原因；块的 mp3 还在 speech/ 里，15 天内能听）、块的 .json 里 asr.no_speaker=true，
文件照常处理完（done_sec 前进、录完的文件 finished），以后每次运行不再重送。以前这种文件每次运行都会：解码 → Silero → 重新送 MiniMax → 又 422 → 记 error 不 finished，白花时间刷日志。
旧状态里已有的「422 No clear speaker」error（录完的文件）开跑时一次性迁移成 no_voice，不再重送。别的 4xx（密钥错、套餐到期）仍然是错误。

限流熔断（2026-11-10 加）：MiniMax 回 HTTP 429「已达到 Token Plan 用量上限 (2056)」（以及 402 欠费这类额度错误）是服务端当前不收活，不是哪个文件的错。
11-10 上午额度用尽，几十个文件每个重试三次、各白耗约 65 秒，两个多小时一句没转出来，还照常退出码 0，整理外壳看不出来。现在遇到就立刻停，不再逐个文件试：
  - 没做完的那个文件状态不动（done_sec 不前进、不 finished，下次整个文件重做；它已转好的块留着 .json，切法没变就直接用、不重送，句子也先不落盘，免得重做时重复）；
  - 写熔断记号 <state_dir>/asr_limited.json（asr_limit.py）：midday.py 看到记号，没有新录音也会再试一次；额度恢复后第一次转写成功就清掉；
  - 飞书只提醒一次「转写额度暂时用尽，恢复后会自动接着转」（12 小时内同一次限流不重复），这不是整理失败，不走整理的失败提醒；
  - 退出码 75（EX_TEMPFAIL，「限流，下次再来」），run_understand 据此写「转写额度暂时用尽」而不是「录音转写没跑完」。
没有额度字样的瞬时 429 仍先重试三次，三次都是 429 也同样熔断。

输出内容审核没过（2026-11-10 加）：MiniMax 回 HTTP 422「output new_sensitive (1027)」，这一块的转写结果被拦，重送多少次都一样。和无人声一样不是错误：
记进该文件 state 的 blocked 列表（块名、时刻、秒数、mp3、原因）、块的 .json 里 asr.blocked="new_sensitive"，块的 mp3 留在 speech/ 里（15 天内能听），文件照常处理完、以后不再重送。
原因和 no_voice 分开写：无人声是「没人说话」，这个是「有人说话、只是转不出文字」，要听原音。以前这种文件每次运行都重送、又 422，rec_20261027_120000、rec_20261105_223000 每次白耗二三十秒。

处理顺序（2026-11-10 改）：先做今天、昨天的文件（新的在前），再做更早的积压（旧的在前，和以前一样）。以前 audio 目录按名字从旧到新，积压几十个文件时本人当天的录音排在最后。
每个文件处理完才把句子落盘，同一块重做时按（文件、块名）替换旧句子，不会重复。

存在：<数据根>/个人记录/手机/<机型>/ 下的 speech/、transcripts/、audio/.proc_state.json。
转文字要密钥（环境变量 MINIMAX_API_KEY，或 ~/.config/personal-record/secrets.env 里写 MINIMAX_API_KEY=…，样例见 config/secrets.example.env）；
--dry-run（只做语音检测）和 --remark（只重打标记）不调转写接口，不需要密钥。没配手机（设备清单为空）时打印「[跳过]」退出码 0。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.request

try:
    import numpy as np
    import soundfile as sf
except ImportError as _e:      # 没装转写用的依赖时 import 不崩：没配手机的机器上 main() 先打印「[跳过]」，真要处理录音才报缺依赖
    np = sf = None
    _MISSING = _e.name

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rec_clock  # noqa: E402
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402
import asr_limit  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISK = ""      # 空 = 用配置的数据根（paths.data_root）；测试等特殊场合可改成别的根目录（其下是 个人记录/手机/…）
FFMPEG = prconfig.tool("ffmpeg")
FFPROBE = prconfig.tool("ffprobe")
SR = 16000
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".aac", ".amr", ".opus", ".ogg")
MERGE_GAP, PAD, MIN_SEG = 1.5, 0.2, 0.6      # 秒
CHUNK_MAX, CHUNK_BREAK, JOIN_SIL = 480, 300, 0.4
TAIL_GUARD = 10                               # .partial 末尾留 10 秒不处理（可能还没写完整）
# 刷视频、听歌时段：这些应用在前台时录到的声音多半是外放
MEDIA_PKGS = {"com.ss.android.ugc.aweme", "com.ss.android.ugc.aweme.lite", "com.xingin.xhs", "com.smile.gifmaker",
              "com.kuaishou.nebula", "tv.danmaku.bili", "com.tencent.qqlive", "com.qiyi.video", "com.youku.phone",
              "com.tencent.qqmusic", "com.netease.cloudmusic", "com.kugou.android", "com.ss.android.article.video"}
# 电脑上智能体干完活的语音播报，不是人说话
# 说法会变（「Cloud 桌面版这次的活儿处理好啦，可以过来瞧一瞧啦」「Claude CLI 这边任务已经跑完啦，记得回来看一眼结果哟」），
# 还常和人说的话粘在一句里，所以按半句剔除，剩下的才是人话
TTS_PATTERNS = [r"^[^，。！？]{0,14}(活儿|任务)(已经)?(处理好|处理完|跑完|完成)了?$", r"内容都给你准备好", r"(过来|回来)[^，。！？]{0,4}(瞧一瞧|看看结果|看一眼结果)", r"^务?已经(处理完|跑完|处理好)了?$",
                r"(活|活儿|任务)都?(搞定|弄好|做好)了?$", r"随时(都)?(可以)?(来|过来)?验收",
                r"(可以|记得)[^，。！？]{0,6}(瞧一瞧|看看结果|看一眼结果)",
                r"^(Cloud|cloud|Claude|claude|C ?L ?I|SOL|Sol|Codex|codex)[^，。！？]{0,10}(这边|那边|桌面版)?$"]
DRY = "--dry-run" in sys.argv
# 立体声通话录音（微信 app_call）按左右声道分开转写（2026-10-20 实验）：左声道 = 电话那头 = 对方，右声道 = 本人这边的麦克风 = 本方
SPLIT_SRCS = ("app_call",)
SPLIT_CH = (("L", "c0", "对方"), ("R", "c1", "本方"))
SPLIT_MIN_SEG = 0.3        # 分声道后某一路里孤立的短应声（「行行行」「嗯」约 1 秒）以前混在对方的话里，单独成段会被 MIN_SEG=0.6 筛掉；放宽到 0.3（只多约 1.7% 音频）
RATE_LIMIT_RC = 75         # 退出码：转写被限流、额度暂时用尽（EX_TEMPFAIL，「限流，下次再来」）；不是崩了，也不是哪个文件的错
QUOTA_MARKS = ("用量上限", "(2056)", "Token Plan", "insufficient balance", "余额不足", "(1008)")      # 服务端回话里表示额度用尽的字样：重试没有用，立刻熔断
RECENT_DAYS = 1            # 处理顺序：文件日期在今天往前这么多天以内的算「最近」（今天、昨天），先做


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def api_key():
    """转文字的密钥：先看环境变量，再看 secrets.env（prconfig.secret）。没有就退出并说清怎么配（变量名读 asr.env_key）。"""
    name = prconfig.get("asr.env_key")
    key = os.environ.get(name, "").strip() or prconfig.secret(name)     # 环境变量每次现读（prconfig 的缓存是第一次用到时的快照）
    if not key:
        sys.exit(f"没有转文字的密钥 {name}：设环境变量 {name}，或在 {prconfig.get('paths.secrets_file')} 里写一行 {name}=…"
                 "（样例见 config/secrets.example.env）。只想做语音检测可加 --dry-run，那个不需要密钥。")
    return key


def probe_duration(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def decode(path, start, end, out_wav, pan=None):
    # 小米「应用通话录音」的 .aac（16k 立体声 ADTS）ffmpeg 自带解码器解不开（Input buffer exhausted before END element），
    # 用苹果系统的 aac_at 能解（10-10 实测）；aac_at 只有 macOS 的 ffmpeg 才有，别的平台用 ffmpeg 默认解码器
    dec = ["-c:a", "aac_at"] if sys.platform == "darwin" and re.search(r"\.aac(\.partial)?$", path, re.I) else []
    mix = ["-af", f"pan=mono|c0={pan}"] if pan else ["-ac", "1"]    # pan="c0" 取左声道，"c1" 取右声道；不给就混成单声道（旧做法）
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", *dec, "-i", path,
                    *mix, "-ar", str(SR), "-c:a", "pcm_s16le", out_wav], check=True)


def name_time(name):
    """录音机文件名「2026年10月10日 17点07分.mp3」→ datetime；别的格式返回 None。"""
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})点(\d{1,2})分(?:(\d{1,2})秒)?", name)
    if m:
        y, mo, d, h, mi, s = (int(x) if x else 0 for x in m.groups())
        return dt.datetime(y, mo, d, h, mi, s)
    m = re.search(r"(?<!\d)(20\d{6})[_-]?(\d{6})(?!\d)", name)  # 通话录音常见的 20261010_171234（前后不能连着数字，免得吃进手机号）
    if m:
        try:
            return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        except ValueError:
            return None
    return None


def start_time(path, dur):
    """录音开始时刻：mtime 减时长（pull -a 保留了手机上的修改时间）；和文件名差太多就信文件名。"""
    by_mtime = dt.datetime.fromtimestamp(os.path.getmtime(path) - dur)
    by_name = name_time(os.path.basename(path))
    if by_name and abs((by_mtime - by_name).total_seconds()) > 120:
        return by_name
    return by_mtime


# ---------- 语音检测 ----------
_vad = None


def vad_segments(wav_path, min_seg=None):
    """返回 [(起, 止)] 秒，相对 wav 开头。按 20 分钟一块跑，省内存。min_seg 不给就用 MIN_SEG。"""
    min_seg = MIN_SEG if min_seg is None else min_seg
    global _vad
    import torch
    from silero_vad import get_speech_timestamps, load_silero_vad
    torch.set_num_threads(2)
    if _vad is None:
        _vad = load_silero_vad()
    segs = []
    info = sf.info(wav_path)
    block = 20 * 60 * SR
    for off in range(0, info.frames, block):
        data, _ = sf.read(wav_path, start=off, frames=block, dtype="float32")
        if len(data) < SR // 2:
            continue
        ts = get_speech_timestamps(torch.from_numpy(data), _vad, sampling_rate=SR, threshold=0.5,
                                   min_speech_duration_ms=300, min_silence_duration_ms=600, speech_pad_ms=0)
        segs += [(off / SR + t["start"] / SR, off / SR + t["end"] / SR) for t in ts]
    merged = []
    for a, b in segs:
        if merged and a - merged[-1][1] <= MERGE_GAP:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    total = info.frames / SR
    return [(max(0, a - PAD), min(total, b + PAD)) for a, b in merged if b - a >= min_seg]


def make_chunks(segs, clk=None):
    """人声段 → 块：每块 [(起, 止)]，拼起来不超过 CHUNK_MAX 秒，相隔 CHUNK_BREAK 以上另起。
    隔着一次长暂停（通话）的两段，文件里挨着、真实时间差得远，也要另起（按真实时刻算间隔）。"""
    chunks, cur, cur_len = [], [], 0.0
    for a, b in segs:
        while b - a > CHUNK_MAX:  # 一口气说超过 8 分钟：硬切
            if cur:
                chunks.append(cur)
                cur, cur_len = [], 0.0
            chunks.append([(a, a + CHUNK_MAX)])
            a += CHUNK_MAX
        seg_len = b - a + JOIN_SIL
        if cur and (cur_len + seg_len > CHUNK_MAX or a - cur[-1][1] > CHUNK_BREAK or
                    (clk is not None and clk.wall(a) - clk.wall(cur[-1][1]) > CHUNK_BREAK)):
            chunks.append(cur)
            cur, cur_len = [], 0.0
        cur.append((a, b))
        cur_len += seg_len
    if cur:
        chunks.append(cur)
    return chunks


def write_chunk(wav_path, chunk, out_mp3):
    """把块里的人声段拼起来存 mp3，返回映射 [(块内起, 块内止, 原起)]。"""
    pieces, mapping, pos = [], [], 0.0
    sil = np.zeros(int(JOIN_SIL * SR), dtype="float32")
    for a, b in chunk:
        data, _ = sf.read(wav_path, start=int(a * SR), stop=int(b * SR), dtype="float32")
        mapping.append((pos, pos + len(data) / SR, a))
        pieces += [data, sil]
        pos += len(data) / SR + JOIN_SIL
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as t:
        tmp = t.name
    sf.write(tmp, np.concatenate(pieces), SR)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", tmp, "-ac", "1", "-b:a", "32k", out_mp3], check=True)
    os.remove(tmp)
    return mapping


def to_orig(t, mapping):
    for s, e, orig in mapping:
        if t <= e + JOIN_SIL / 2:
            return orig + max(0.0, min(t, e) - s)
    s, e, orig = mapping[-1]
    return orig + (e - s)


# ---------- 转写 ----------
class NoSpeaker(RuntimeError):
    """MiniMax 回 422「No clear speaker was detected」：这块音频里没有它认得出的说话人（噪音、很短的响动、很远的杂音）。不是错误，不用重试。"""


def is_no_speaker(code, body):
    return code == 422 and ("No clear speaker" in body or "(711)" in body)


class SensitiveOutput(RuntimeError):
    """MiniMax 回 422「output new_sensitive (1027)」：输出内容审核没过，这一块的转写结果被拦。重送多少次都一样，不是错误，不用重试，记 blocked。"""


def is_sensitive(code, body):
    return code == 422 and ("new_sensitive" in body or "(1027)" in body)


class RateLimited(RuntimeError):
    """MiniMax 回 429（或 402 欠费）：Token Plan 用量上限、限流。服务端当前不收活，不是这个文件的错：本次运行立刻停（熔断），不再逐个文件试。"""


def is_quota_exhausted(code, body):
    """额度用尽（重试没有用，要等额度恢复）：402，或 429/403 且回话里有额度字样。没有额度字样的 429 可能只是瞬时限流，先照常重试。"""
    return code == 402 or (code in (429, 403) and any(m in body for m in QUOTA_MARKS))


_asr_ok_seen = False


def asr_ok():
    """一次转写成功了：这次运行里第一次成功时，清掉熔断记号（额度恢复了）。"""
    global _asr_ok_seen
    if not _asr_ok_seen:
        _asr_ok_seen = True
        if asr_limit.clear():
            log("转写额度恢复了（这次转写成功），熔断记号已清掉")


def asr(path, retries=3, word=False):
    """word=True：timestamp_level=word，segments 变成一个字一条（带起止时间、说话人），拿去 resentence() 重新断句。"""
    key, base = api_key(), prconfig.get("asr.base_url")
    b = "----mmasr-7f3a9c2e"
    fields = {"model": prconfig.get("asr.model"), "response_format": "verbose_json", "timestamp_level": "word" if word else "sentence",
              "language": prconfig.get("asr.language")}
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{os.path.basename(path)}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n".encode())
    parts += [open(path, "rb").read(), f"\r\n--{b}--\r\n".encode()]
    body = b"".join(parts)
    limited = False
    for i in range(retries):
        req = urllib.request.Request(f"{base}/speech_to_text", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}",
                                              "Content-Type": f"multipart/form-data; boundary={b}"})
        limited = False
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode(errors="replace")
            err = f"HTTP {e.code} {body_txt[:300]}"
            if is_no_speaker(e.code, body_txt):
                raise NoSpeaker(err)
            if is_sensitive(e.code, body_txt):
                raise SensitiveOutput(err)
            if is_quota_exhausted(e.code, body_txt):      # 额度用尽：重试没有用，立刻熔断（11-10 上午每个文件重试三次白耗 65 秒，几十个文件耗了 35 分钟）
                raise RateLimited(err)
            limited = e.code == 429                        # 没有额度字样的 429：可能只是瞬时限流，照常重试，三次都不行再熔断
            if e.code < 500 and e.code != 429:
                raise RuntimeError(err)
        except (urllib.error.URLError, TimeoutError) as e:
            err = str(e)
        if i < retries - 1:
            time.sleep(10 * (i + 1))
    if limited:
        raise RateLimited(err)
    raise RuntimeError(err)


def cached_asr(stem, mapping):
    """这一块上次已经转好、留下了 .json，而且切法没变（块内各段的长度和原始位置一致）：返回它的转写结果，不再送 MiniMax；否则返回 None。
    用在「文件中途停了」的重做上（限流熔断、别的错误）：文件的 done_sec 没前进，重做会把前面已经转好的块再切一遍，不看缓存就要把这些块再送一次、再花一次额度。"""
    try:
        with open(stem + ".json", encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        return None
    old, res = c.get("mapping") or [], c.get("asr")
    if not isinstance(res, dict) or "segments" not in res or len(old) != len(mapping):
        return None
    if any(abs(a - b) > 0.05 for o, m in zip(old, mapping) for a, b in zip(o, m)):
        return None
    return res


# ---------- 分声道转写（微信通话）----------
# 为什么要 word 级：单声道里一个人连着说，MiniMax 的 sentence 级会把整段并成一个「句子」（实测最长 315 秒、355 字，只有首尾两个时间），
# 左右两路按时间交错起来就乱了。word 级每个字有起止时间，按 标点 / 停顿 / 说话人变化 / 人声段接缝 重新断句，句长回到 1–3 秒（中位）。
ARTIFACT = re.compile(r"',?\s*\n\s*//\s*'")   # word 级偶发的怪串 ',\n//'（实测 18 块里有 1 块出现 10 次，sentence 级没有）：去掉
END_P, SOFT_P = tuple("。？！?!"), tuple("，、,;；")


def _seg_idx(t, mapping):
    for i, (_, e, _) in enumerate(mapping):
        if t <= e + JOIN_SIL / 2:
            return i
    return len(mapping) - 1


def resentence(words, mapping):
    """word 级 segments（块内时间）→ 句子 [{id, start, end, speaker, text}]，格式和 sentence 级的 segments 一样（speaker_id 按顺序和说话人号对 jsonl 行，所以格式不能变）。
    断句：说话人变了；跨了人声段接缝（该路里隔了 ≥1.5 秒没声音）；前一个字以 。？！ 结尾；字间停顿 ≥1.0 秒；前一个字以 ，、 结尾且这句已 ≥12 秒或 ≥60 字。"""
    words = [dict(w, text=ARTIFACT.sub("", w.get("text", ""))) for w in words]
    groups, cur, prev = [], [], None
    for w in words:
        if cur:
            dur, nch = cur[-1]["end"] - cur[0]["start"], sum(len(x["text"]) for x in cur)
            if (w.get("speaker") != prev.get("speaker") or _seg_idx(w["start"] + 1e-3, mapping) != _seg_idx(prev["end"] - 1e-3, mapping)
                    or prev["text"].rstrip().endswith(END_P) or w["start"] - prev["end"] >= 1.0
                    or (prev["text"].rstrip().endswith(SOFT_P) and (dur >= 12 or nch >= 60))):
                groups.append(cur)
                cur = []
        cur.append(w)
        prev = w
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        txt = "".join(x["text"] for x in g).strip()
        if txt:
            out.append({"id": len(out), "start": g[0]["start"], "end": g[-1]["end"], "speaker": g[0].get("speaker", ""), "text": txt})
    return out


def process_file_split(base, src, path, st, out_rows, clk, dur):
    """立体声通话录音：左右声道各自解码、各自 Silero、各自切块、各自送 MiniMax（word 级再断句）。每句天然知道是哪边说的：
    行里加 chan（L/R）和 side（对方/本方），不再靠 call_sides 按能量猜；两个人同时说或接得很快也不会并成一句。
    块名 <HHMMSS>L_app_call / <HHMMSS>R_app_call（仍以 _app_call 结尾，call_sides.chunk_starts 等按后缀找块的代码照常认）。
    通话录音挂断才写完，没有 .partial，从头到尾一次处理。返回人声秒数（左右两路相加）。"""
    start = st["start"]
    est = st.get("clock") == "est"
    speech = 0.0
    for ch, pan, side in SPLIT_CH:
        wav = os.path.join(tempfile.gettempdir(), f"audio_proc_window_{os.getpid()}_{ch}.wav")    # 不和 audio_proc_window.wav（全天录音在用）撞
        decode(path, 0.0, dur, wav, pan)
        segs = vad_segments(wav, SPLIT_MIN_SEG)
        speech += sum(b - a for a, b in segs)
        log(f"  {src}/{os.path.basename(path)} {ch}（{side}）：{dur / 60:.0f} 分钟里人声 {sum(b - a for a, b in segs) / 60:.1f} 分钟，{len(segs)} 段")
        for chunk in make_chunks(segs, clk):
            t0 = dt.datetime.fromtimestamp(clk.wall(chunk[0][0]))
            day_dir = os.path.join(base, "speech", t0.strftime("%Y-%m-%d"))
            os.makedirs(day_dir, exist_ok=True)
            stem = os.path.join(day_dir, f"{t0:%H%M%S}{ch}_{src}")
            cached = None
            if os.path.exists(stem + ".json") and os.path.exists(stem + ".mp3"):   # 上次中途断了：这块已经转好的不重送
                try:
                    cached = json.load(open(stem + ".json", encoding="utf-8"))
                    if not cached.get("asr") or cached.get("channel") != ch:
                        cached = None
                except (OSError, ValueError):
                    cached = None
            if cached:
                mapping, res = cached["mapping"], cached["asr"]
            else:
                mapping = write_chunk(wav, chunk, stem + ".mp3")
                try:
                    raw = asr(stem + ".mp3", word=True)
                    asr_ok()
                    res = dict(raw, words=raw.get("segments") or [], segments=resentence(raw.get("segments") or [], mapping))
                except NoSpeaker as e:
                    res = {"no_speaker": True, "error": str(e)[:300], "segments": []}
                    note_no_voice(st, stem, t0, chunk, str(e))
                    log(f"    {t0:%H:%M:%S}{ch} 块 {sum(b - a for a, b in chunk):.0f}s → 无人声（MiniMax 判无清晰说话人），记入 no_voice，以后不再重送")
                except SensitiveOutput as e:
                    res = {"blocked": "new_sensitive", "error": str(e)[:300], "segments": []}
                    note_blocked(st, stem, t0, chunk, str(e))
                    log(f"    {t0:%H:%M:%S}{ch} 块 {sum(b - a for a, b in chunk):.0f}s → 输出内容审核没过（422 new_sensitive），记入 blocked，音频留着，以后不再重送")
                json.dump({"source": f"{src}/{os.path.basename(path)}", "start_epoch": start, "clock": st.get("clock", ""), "channel": ch,
                           "mapping": mapping, "asr": res}, open(stem + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            if res.get("no_speaker") or res.get("blocked"):
                continue
            for sgm in res.get("segments") or []:
                a, b = to_orig(sgm["start"], mapping), to_orig(sgm["end"], mapping)
                row = {"t": clk.wall(a), "end": clk.wall(a) + (b - a), "src": src, "file": os.path.basename(path),
                       "chunk": os.path.basename(stem), "spk": sgm.get("speaker", ""), "text": sgm.get("text", "").strip(),
                       "chan": ch, "side": side}
                if est:
                    row["tl"] = "est"
                out_rows.append(row)
            log(f"    {t0:%H:%M:%S}{ch} 块 {sum(b - a for a, b in chunk):.0f}s → {len(res.get('segments') or [])} 句")
        os.remove(wav)
    st["done_sec"] = dur
    st.pop("error", None)
    return speech


# ---------- 标记 ----------
def media_intervals(base, day):
    """当天刷视频、听歌的时段 [(起 epoch, 止 epoch)]：媒体应用 RESUMED 到下一次别的应用 RESUMED、PAUSED 或灭屏。"""
    import csv
    path = os.path.join(base, "usage", "events", f"{day}.csv")
    if not os.path.exists(path):
        return []
    out, cur = [], None
    for r in csv.DictReader(open(path, encoding="utf-8")):
        t = int(r["ms"]) / 1000 if r["ms"] else dt.datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp()
        if r["type"] == "ACTIVITY_RESUMED":
            if cur and r["package"] not in MEDIA_PKGS:
                out.append((cur, t))
                cur = None
            elif not cur and r["package"] in MEDIA_PKGS:
                cur = t
        elif cur and (r["type"] == "SCREEN_NON_INTERACTIVE" or
                      (r["type"] in ("ACTIVITY_PAUSED", "ACTIVITY_STOPPED") and r["package"] in MEDIA_PKGS)):
            out.append((cur, t))
            cur = None
    if cur:
        out.append((cur, cur + 3600))
    return out


def strip_tts(text):
    """按「，。！？」切半句，去掉播报那几半句；返回剩下的人话。"""
    parts = re.split(r"(?<=[，。！？,.!?])", text)
    keep = [p for p in parts if p.strip() and not any(re.search(pt, p.strip("，。！？,.!? 哦哟啦呀")) for pt in TTS_PATTERNS)]
    return "".join(keep).strip()


def drop_reason(text):
    t = re.sub(r"[\s，。？！、,.?!…~]", "", text)
    if len(t) < 2:
        return "太短"
    if len(set(t)) <= 2 and len(t) >= 6:
        return "重复"
    if len(re.findall(r"[一-鿿]", t)) / len(t) < 0.3 and not re.search(r"[A-Za-z]{3,}", t):
        return "乱码"
    return ""


# ---------- 主流程 ----------
def load_state(base):
    p = os.path.join(base, "audio", ".proc_state.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def save_state(base, state):
    if DRY:
        return
    p = os.path.join(base, "audio", ".proc_state.json")
    json.dump(state, open(p + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def file_clock(base, src, path, st, dur, partial):
    """这个文件的时钟（文件内第几秒 → 真实时刻）。暂时不能处理时返回 None（本轮跳过，下一轮再来）。
    全天录音（recorder）按录音机日志的开始/暂停/恢复算（rec_clock.py）；通话录音挂断才写完，没有暂停，沿用「修改时间 − 时长」。"""
    if src != "recorder":
        if "start" not in st:
            st["start"] = start_time(path, dur).timestamp()
        return rec_clock.FileClock(st["start"])
    name = os.path.basename(path)[:-8] if partial else os.path.basename(path)
    store = rec_clock.load_store(base)
    clk = rec_clock.clock_for_name(store["events"], name)
    # 事件存档比文件旧：文件末尾那段的暂停可能还没记进来。从来没拉过日志（pulled=0）的设备不等，直接走下面的估算
    stale = 0 < store["pulled"] and store["pulled"] + 60 < os.path.getmtime(path)
    if clk is not None and not stale:
        if st.get("done_sec") and st.get("clock") != "log":
            # 这个文件已经按旧算法（开始时刻 + 偏移）处理过一部分：接着用旧算法做完，免得同一个文件前后两套时间。
            # 要校正已有的句子，跑 fix_rec_times.py（它会把这个文件的时钟换成按日志算的）；新文件不受影响
            st["clock"] = "est"
            return rec_clock.FileClock(st["start"])
        st["start"], st["pauses"], st["clock"] = clk.start, clk.pauses, "log"
        return clk
    if stale:
        log(f"  {src}/{name}：录音机日志存档（{time.strftime('%m-%d %H:%M', time.localtime(store['pulled']))}）"
            "比录音旧，暂不处理，等下次拉录音时更新")
        return None
    # 日志已经拉过、里面却没有这个文件的开始事件（日志滚掉了）：只能估算，没有暂停段
    if st.get("clock") == "log":
        return rec_clock.clock_from_state(st)
    if "start" not in st:
        st["start"] = start_time(path, dur).timestamp()
        log(f"  {src}/{name}：录音机日志里找不到这个文件的开始事件，时间只能按「修改时间 − 时长」估算，暂停（通话等）没扣，会偏早")
    st["clock"] = "est"
    return rec_clock.FileClock(st["start"])


def _is_stereo(path):
    try:
        import call_sides
        return call_sides.is_stereo(path)
    except Exception as e:  # noqa: BLE001
        log(f"  判断声道数出错，按单声道办：{type(e).__name__}: {e}"[:200])
        return False


def note_no_voice(st, stem, t0, chunk, err):
    """这一块 MiniMax 判无人声：记进文件 state 的 no_voice（块名、时刻、人声检测秒数、原因）。同一块不重复记。"""
    name = os.path.basename(stem)
    lst = st.setdefault("no_voice", [])
    if not any(x.get("chunk") == name for x in lst):
        lst.append({"chunk": name, "t": t0.strftime("%Y-%m-%d %H:%M:%S"), "vad_sec": round(sum(b - a for a, b in chunk), 1),
                    "mp3": stem + ".mp3", "reason": "MiniMax 422 No clear speaker was detected", "detail": err[:160],
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def note_blocked(st, stem, t0, chunk, err):
    """这一块 MiniMax 因输出内容审核（422 output new_sensitive）拦了：记进文件 state 的 blocked（字段同 no_voice，原因分开写）。同一块不重复记。
    和无人声不同：这块有人说话，只是转不出文字，要听原音（mp3 留在 speech/ 里）。"""
    name = os.path.basename(stem)
    lst = st.setdefault("blocked", [])
    if not any(x.get("chunk") == name for x in lst):
        lst.append({"chunk": name, "t": t0.strftime("%Y-%m-%d %H:%M:%S"), "vad_sec": round(sum(b - a for a, b in chunk), 1),
                    "mp3": stem + ".mp3", "reason": "MiniMax 422 output new_sensitive（输出内容审核没过，这块有人说话但转不出文字，要听原音）", "detail": err[:160],
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def migrate_no_voice(key, st):
    """旧状态：录完的文件因 422「No clear speaker」记了 error、没 finished，每次运行都会重送。一次性改成 no_voice + finished。返回是否改了。
    还在长的 .partial 不在这里处理（key 是去掉 .partial 的名字，分不出，由 process_file 的块级处理接管）。"""
    err = st.get("error") or ""
    if st.get("finished") or "HTTP 422" not in err or not ("No clear speaker" in err or "(711)" in err):
        return False
    st.setdefault("no_voice", []).append({"chunk": "", "t": "", "vad_sec": None, "mp3": "", "reason": "MiniMax 422 No clear speaker was detected（旧状态迁移：整个文件当时的错误）",
                                          "detail": err[:160], "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "migrated": True})
    st.pop("error", None)
    st["finished"] = True
    return True


def process_file(base, src, path, st, out_rows):
    """处理一个文件从 st['done_sec'] 到末尾（.partial 留尾巴）。返回本次人声秒数。"""
    partial = path.endswith(".partial")
    dur = probe_duration(path)
    if not dur:
        st["error"] = "读不出时长（文件坏了？）"
        log(f"  {src}/{os.path.basename(path)}：{st['error']}")
        if not partial:
            st["finished"] = True  # 录完的文件坏了就是坏了，以后不再重试
        return 0
    clk = file_clock(base, src, path, st, dur, partial)
    if clk is None:
        return 0
    if src in SPLIT_SRCS and not partial and not DRY and st.get("done_sec", 0.0) == 0.0 and _is_stereo(path):
        return process_file_split(base, src, path, st, out_rows, clk, dur)     # 立体声通话录音分声道转写；单声道的、已经按旧办法处理过一部分的，照旧
    start = st["start"]
    est = st.get("clock") == "est"
    lo = st.get("done_sec", 0.0)
    hi = dur - TAIL_GUARD if partial else dur
    if hi - lo < 5:
        return 0
    wav = os.path.join(tempfile.gettempdir(), "audio_proc_window.wav")
    decode(path, lo, hi, wav)
    segs = [(a + lo, b + lo) for a, b in vad_segments(wav)]
    new_done = hi
    if partial and segs and hi - segs[-1][1] < MERGE_GAP + PAD:  # 末尾那段可能还没说完，留到下次
        new_done = segs[-1][0]
        segs = segs[:-1]
    speech = sum(b - a for a, b in segs)
    span = dt.datetime.fromtimestamp(clk.wall(lo)).strftime("%m-%d %H:%M") + "–" + \
        dt.datetime.fromtimestamp(clk.wall(hi)).strftime("%H:%M")
    log(f"  {src}/{os.path.basename(path)} {span}：{(hi - lo) / 60:.0f} 分钟里人声 {speech / 60:.1f} 分钟，{len(segs)} 段")
    if DRY:
        os.remove(wav)
        return speech
    for chunk in make_chunks(segs, clk):
        t0 = dt.datetime.fromtimestamp(clk.wall(chunk[0][0]))
        day_dir = os.path.join(base, "speech", t0.strftime("%Y-%m-%d"))
        os.makedirs(day_dir, exist_ok=True)
        stem = os.path.join(day_dir, f"{t0:%H%M%S}_{src}")
        # 块存 mp3 时 ffmpeg 读的是窗口 wav，段的时间要减掉窗口起点
        mapping = write_chunk(wav, [(a - lo, b - lo) for a, b in chunk], stem + ".mp3")
        mapping = [(s, e, o + lo) for s, e, o in mapping]
        res = cached_asr(stem, mapping)      # 文件中途停过（限流熔断、出错）重做：前面已经转好、切法没变的块不重送
        if res is not None:
            if res.get("no_speaker"):
                note_no_voice(st, stem, t0, chunk, str(res.get("error") or ""))
            elif res.get("blocked"):
                note_blocked(st, stem, t0, chunk, str(res.get("error") or ""))
        else:
            try:
                res = asr(stem + ".mp3")
                asr_ok()
            except NoSpeaker as e:       # 无人声：记下来、不送第二遍；这一块没有句子
                res = {"no_speaker": True, "error": str(e)[:300], "segments": []}
                note_no_voice(st, stem, t0, chunk, str(e))
                log(f"    {t0:%H:%M:%S} 块 {sum(b - a for a, b in chunk):.0f}s → 无人声（MiniMax 判无清晰说话人），记入 no_voice，以后不再重送")
            except SensitiveOutput as e:     # 输出内容审核没过：永久失败，记下来、不送第二遍；这一块没有句子，原音在 mp3 里
                res = {"blocked": "new_sensitive", "error": str(e)[:300], "segments": []}
                note_blocked(st, stem, t0, chunk, str(e))
                log(f"    {t0:%H:%M:%S} 块 {sum(b - a for a, b in chunk):.0f}s → 输出内容审核没过（422 new_sensitive），记入 blocked，音频留着，以后不再重送")
            json.dump({"source": f"{src}/{os.path.basename(path)}", "start_epoch": start, "clock": st.get("clock", ""),
                       "mapping": mapping, "asr": res}, open(stem + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if res.get("no_speaker") or res.get("blocked"):
            continue
        for sgm in res.get("segments") or []:
            a, b = to_orig(sgm["start"], mapping), to_orig(sgm["end"], mapping)
            row = {"t": clk.wall(a), "end": clk.wall(a) + (b - a), "src": src, "file": os.path.basename(path),
                   "chunk": os.path.basename(stem), "spk": sgm.get("speaker", ""),
                   "text": sgm.get("text", "").strip()}
            if est:
                row["tl"] = "est"   # 时间是估算的（没有录音机日志），暂停段没扣，会偏早
            out_rows.append(row)
        log(f"    {t0:%H:%M:%S} 块 {sum(b - a for a, b in chunk):.0f}s → {len(res.get('segments') or [])} 句")
    os.remove(wav)
    st["done_sec"] = new_done
    st.pop("error", None)
    return speech


def write_transcripts(base, rows):
    by_day = {}
    for r in rows:
        by_day.setdefault(dt.datetime.fromtimestamp(r["t"]).strftime("%Y-%m-%d"), []).append(r)
    tdir = os.path.join(base, "transcripts")
    os.makedirs(tdir, exist_ok=True)
    for day, new in by_day.items():
        jl = os.path.join(tdir, f"{day}.jsonl")
        old = [json.loads(x) for x in open(jl, encoding="utf-8")] if os.path.exists(jl) else []
        fresh = {(r["file"], r["chunk"]) for r in new}      # 同一块重做（上次中途停了、已经落过盘的）：按（文件、块名）替换旧句子，不重复
        old = [r for r in old if (r.get("file"), r.get("chunk")) not in fresh]
        mark(base, day, new)
        allrows = sorted(old + new, key=lambda r: r["t"])
        with open(jl, "w", encoding="utf-8") as f:
            for r in allrows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        render_md(os.path.join(tdir, f"{day}.md"), day, allrows)


def mark(base, day, rows):
    """给句子打 drop / media 标记；原文留在 raw_text，规则改了可以 --remark 重打。"""
    media = media_intervals(base, day)
    for r in rows:
        r["text"] = r.pop("raw_text", r["text"])
        clean = strip_tts(r["text"])
        r["drop"] = drop_reason(clean) if clean else "播报"
        if clean and clean != r["text"]:
            r["raw_text"], r["text"] = r["text"], clean
        mid = (r["t"] + r["end"]) / 2
        r["media"] = any(a <= mid <= b for a, b in media)
    mark_speaker(base, day, rows)
    try:   # 微信通话按左右声道分对方/本方（call_sides.py，10-20 加）；出错不挡转写
        import call_sides
        call_sides.label(base, day, rows)
    except Exception as e:  # noqa: BLE001
        log(f"  通话分声道出错，跳过：{type(e).__name__}: {e}"[:200])


TTS_YES = 0.70  # 和「播报」声纹的分：10-10 实测播报 0.91–0.97（含规则漏掉的新说法），真人全在 0.26 以下
ME_YES, ME_NO = 0.60, 0.45  # 声纹分：≥0.60 记本人，<0.45 记别人，中间不确定（10-10 实测，播报 ≤0.27、别人 ≤0.50、本人留出句 0.61–0.95）


def mark_speaker(base, day, rows):
    """用本人声纹给每句标 who：本人 / 他人 / 空（不确定或没分）；像「播报」声纹的直接标丢。没注册声纹就跳过。
    太短没分的句子，跟着同块同说话人紧挨着的上一句走。说话人号不做整体归属：MiniMax 偶尔把两个人并成一个号。"""
    if not os.path.exists(os.path.join(base, "voiceprint", "本人.npy")):
        return
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from speaker_id import score_rows
        scores = score_rows(base, day, rows=rows)
        tts = score_rows(base, day, rows=rows, name="播报") if os.path.exists(
            os.path.join(base, "voiceprint", "播报.npy")) else [None] * len(rows)
    except Exception as e:
        log(f"  声纹打分出错，跳过：{type(e).__name__}: {e}"[:200])
        return
    prev = None
    for r, sc, ts in zip(rows, scores, tts):
        if ts is not None and ts >= TTS_YES:  # 智能体播报的合成音：换什么说法都认得出，比文字规则稳
            r["drop"], r["who"], r["me"] = "播报", "播报", None
            prev = r
            continue
        r["me"] = round(sc, 3) if sc is not None else None
        if sc is None:
            same = prev and prev["chunk"] == r["chunk"] and prev["spk"] == r["spk"] and r["t"] - prev["end"] <= 2
            r["who"] = prev.get("who", "") if same else ""
        else:
            r["who"] = "本人" if sc >= ME_YES else ("他人" if sc < ME_NO else "")
        prev = r


def remark(base):
    tdir = os.path.join(base, "transcripts")
    for name in sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []:
        if not name.endswith(".jsonl"):
            continue
        day, jl = name[:10], os.path.join(tdir, name)
        rows = [json.loads(x) for x in open(jl, encoding="utf-8")]
        mark(base, day, rows)
        with open(jl, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        render_md(os.path.join(tdir, f"{day}.md"), day, rows)
        log(f"重打标记 {day}：{len(rows)} 句，丢 {sum(1 for r in rows if r['drop'])}，刷视频 {sum(1 for r in rows if r['media'])}")


def render_md(path, day, rows):
    """按场次（相隔 5 分钟以上算新的一场）排版；说话人编号是每块内的，跨块不一定是同一个人。"""
    lines = [f"# {day} 录音文字稿", "", "「本人」「他人」按声纹判断，S1/S2? 是声纹拿不准的（编号只在同一块内有效）。标 〔刷视频〕 的是媒体应用在前台时录到的，"
             "〔丢〕 是空的、乱码或智能体播报。", ""]
    last_t, last_key = None, None
    for r in rows:
        t = dt.datetime.fromtimestamp(r["t"])
        if last_t is None or r["t"] - last_t > CHUNK_BREAK:
            lines += ["", f"## {t:%H:%M}（{r['src']}）"]
            last_key = None
        label = r.get("who") or (r["spk"] + "?" if r.get("me") is not None or "who" in r else r["spk"])
        if r.get("side"):      # 微信通话按声道分的 对方/本方（call_sides）：比说话人号和声纹可靠，文字稿直接写这个
            label = r["side"]
        key = (r["chunk"], r["spk"], label)
        tag = "〔丢·" + r["drop"] + "〕" if r.get("drop") else ("〔刷视频〕" if r.get("media") else "")
        who = f"**{label}**：" if key != last_key else ""
        lines.append(f"- {t:%H:%M:%S} {who}{tag}{r['text']}")
        last_t, last_key = r["end"], key
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def file_time(name, path):
    """录音文件开始的时刻（epoch 秒）：文件名里认得出的用文件名，认不出的用修改时间，都读不到按 0 算（排在最旧）。"""
    t = name_time(name)
    if t:
        return t.timestamp()
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def work_order(items, today=None):
    """处理顺序。items = [(src, name, real, path)]。先做今天、昨天（RECENT_DAYS）的文件，新的在前；再做更早的积压，旧的在前（和以前一样）。
    以前是 audio 目录按名字从旧到新：11-10 积压几十个文件时，本人当天下午最要紧的录音排在最后。"""
    edge = dt.datetime.combine((today or dt.date.today()) - dt.timedelta(days=RECENT_DAYS), dt.time.min).timestamp()
    keyed = [(file_time(it[1], it[3]), it) for it in items]
    recent = sorted((k for k in keyed if k[0] >= edge), key=lambda k: -k[0])
    older = sorted((k for k in keyed if k[0] < edge), key=lambda k: k[0])
    return [it for _, it in recent + older]


def alert_rate_limited(err, n_wait):
    """限流熔断时提醒一次（asr_limit 记着上次提醒的时刻，12 小时内同一次限流不重复）。这不是整理失败，话要说清：录音都在，恢复后自动接着转。"""
    info = asr_limit.trip(err)
    if not asr_limit.need_alert(info):
        log("转写限流的提醒 12 小时内发过了，这次不重复提醒")
        return
    try:
        import notifier
        text = (f"【转写额度】{asr_limit.describe(info)}，录音转文字先停了（还有 {n_wait} 个录音文件等着转）。录音都在手机/硬盘上，不会丢；"
                "额度恢复（周期重置或补充用量）后会自动接着转（白天每 2 小时、整理开跑前各试一次），不用手动处理。"
                f"服务端原话：{err[:120]}")
        res = notifier.send(text, "asr-limit-" + info["since"].replace(" ", "-").replace(":", ""))
        log(res.get("note") or ("提醒已发" if res.get("ok") else "提醒没发出去"))
        if res.get("ok"):
            asr_limit.mark_alerted(info)
    except Exception as e:  # noqa: BLE001  提醒发不出去不能影响转写状态的收尾
        log(f"限流提醒没发出去：{type(e).__name__}: {e}"[:200])


def main():
    devs = PC.all_devices()
    if "--phone" in sys.argv and not devs:      # 要按设备选手机却一台都没配：这条线没开，不算故障
        print(f"[跳过] audio_proc：{PC.NO_PHONE_MSG}", flush=True)
        sys.exit(PC.NO_PHONE_EXIT)
    if not DISK:
        PC.need_disk()
    root = os.path.join(DISK, "个人记录", "手机") if DISK else PC.phones_root()
    bases = [p for p in (os.path.join(root, d) for d in (os.listdir(root) if os.path.isdir(root) else []))
             if os.path.isdir(os.path.join(p, "audio"))]
    if not bases:      # 没配手机、或还没拉过录音：没有可处理的，不算故障
        print(f"[跳过] audio_proc：{root} 下还没有手机的录音目录（没配手机，或还没拉过录音），没有可处理的", flush=True)
        sys.exit(0)
    if np is None:
        sys.exit(f"缺少依赖 {_MISSING}：audio_proc 要用装了 numpy、soundfile、torch、silero-vad 的 Python（asr 环境，见 requirements.txt）来跑。")
    if not DRY and "--remark" not in sys.argv:    # 只做语音检测（--dry-run）和重打标记（--remark）不调转写接口，不需要密钥
        api_key()
    if "--phone" in sys.argv:   # 只处理指定那台（设备清单的 key，如 main）；测试机的录音只拉不处理，不然一次要转写一两天
        want = devs[sys.argv[sys.argv.index("--phone") + 1]]["label"]
        bases = [b for b in bases if os.path.basename(b) == want]
    limited = None      # 被限流熔断时是服务端的话；熔断后别的手机也不用试了（同一个转写服务）
    for base in bases:
        if "--remark" in sys.argv:
            remark(base)
            continue
        state = load_state(base)
        rows, speech_total, n_no_voice = [], 0.0, 0
        log(f"{base}")
        items = []
        for src in sorted(os.listdir(os.path.join(base, "audio"))):
            d = os.path.join(base, "audio", src)
            if not os.path.isdir(d):
                continue
            for name in sorted(os.listdir(d)):
                real = name[:-8] if name.endswith(".partial") else name
                if real.lower().endswith(AUDIO_EXT):
                    items.append((src, name, real, os.path.join(d, name)))
        for src, name, real, path in work_order(items):
            key = f"{src}/{real}"
            st = state.setdefault(key, {})
            if not name.endswith(".partial") and migrate_no_voice(key, st):
                log(f"  {key}：旧状态里是 422「无人声」错误，改记为 no_voice（以后不再重送）")
                n_no_voice += 1
                save_state(base, state)
            if st.get("finished"):
                continue
            n_rows = len(rows)
            try:
                speech_total += process_file(base, src, path, st, rows)
            except RateLimited as e:      # 转写额度用尽：不是这个文件的错，整个运行停下；这个文件的状态不动，下次整个重做
                del rows[n_rows:]
                limited = str(e)
                st["error"] = f"RateLimited: {limited}"[:300]
                log(f"  {key} 遇到限流，本次运行到此为止：{limited[:200]}")
                break
            except Exception as e:  # 一个文件出错不影响别的
                del rows[n_rows:]       # 这个文件没做完，句子先不落盘：它的 done_sec 没前进，下次整个重做，落了盘就重复了
                st["error"] = f"{type(e).__name__}: {e}"[:300]
                log(f"  {key} 出错：{st['error']}")
                continue
            if not name.endswith(".partial") and "error" not in st:
                st["finished"] = True
            save_state(base, state)
            if rows and not DRY:  # 每个文件处理完就落盘，中途断了也不丢
                write_transcripts(base, rows)
                rows = []
            if "--purge-raw" in sys.argv and not DRY and st.get("finished"):
                from audio_retention import release_original
                if release_original(base, key, st, {}, dry=False):
                    save_state(base, state)
        if limited:
            if rows and not DRY:
                write_transcripts(base, rows)
            save_state(base, state)
            n_wait = sum(1 for it in items if not (state.get(f"{it[0]}/{it[2]}") or {}).get("finished"))
            log(f"限流，下次再来：MiniMax 转写额度暂时用尽（{limited[:120]}）。已转好的都已落盘，没转的 {n_wait} 个文件状态原样留着；"
                "额度恢复后下一次运行（白天每 2 小时、整理开跑前）自动接着转。退出码 75")
            if not DRY:
                alert_rate_limited(limited, n_wait)
            break
        nv = sum(len(v.get("no_voice") or []) for v in state.values() if isinstance(v, dict))
        nb = sum(len(v.get("blocked") or []) for v in state.values() if isinstance(v, dict))
        log(f"完成：本次人声 {speech_total / 60:.1f} 分钟" + (f"；本次新迁移的无人声文件 {n_no_voice} 个" if n_no_voice else "")
            + (f"；状态里无人声块共 {nv} 个（MiniMax 判无清晰说话人，已记入 no_voice，不会重送）" if nv else "")
            + (f"；输出内容审核没过的块共 {nb} 个（已记入 blocked，音频留着，不会重送）" if nb else "") + ("（试运行）" if DRY else ""))
    if limited:
        return RATE_LIMIT_RC
    if not DRY and "--remark" not in sys.argv and asr_limit.clear():      # 这一轮没被限流地跑完了：以前的熔断记号作废
        log("这一轮没有被限流，熔断记号已清掉")
    return 0


if __name__ == "__main__":
    sys.exit(main())
