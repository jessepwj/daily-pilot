#!/usr/bin/env python3
"""rec_clock：全天录音文件里「第几秒」换算成真实时刻（不依赖 numpy，audio_proc、tl/coverage、一次性校正脚本共用）。

为什么要换算（2026-10-15 查清）：小米录音机只要麦克风被别的程序占用（微信语音通话、来电、语音输入、小爱……）就暂停，
暂停期间文件不写，释放后在同一个 mp3 里接着录。所以文件时长 < 墙钟时长，「文件开始时刻 + 文件内偏移」算出来的时刻会比真实时刻早，
每暂停一次就多早一截（实测一天暂停上百次，累计一个多小时，下午起整体早了 38–48 分钟）。
MP3 是 80kbps 定码率，文件偏移 = 字节数 / 10000 = 实际录进去的秒数，暂停的那段不在文件里。

依据（精确到毫秒）：录音机自己的调试日志，手机上
  /sdcard/Android/data/com.android.soundrecorder/files/debug_log/com.android.soundrecorder.log(.1)
每次开始录音、暂停、恢复都记一行。capture_pull 每次拉录音后把这三类行抽出来，存到 <数据根>/audio/.rec_events.json：
  {"v": 1, "pulled": <抽取时刻 epoch>, "events": [[epoch, "s"|"p"|"r"|"x"], ...]}
  s=开始录一个新文件  p=暂停（麦克风被占用）  r=恢复  x=停止
实测校验（10-13 夜到 10-15 晨三个完整文件）：按这些事件算出的文件时长和 ffprobe 量到的相差不到 2 秒（暂停前后各补 0.1 秒的收尾/重启滞后）。
"""
import datetime as dt
import json
import os
import re

LAG = 0.1          # 日志里的「暂停」比实际停写晚约 0.1 秒、「恢复」比实际开写早约 0.1 秒（对 3 个整文件实测拟合）
INF = float("inf")
STORE_NAME = ".rec_events.json"
# 手机上要抽的几类日志行（capture_pull 用 grep -E，这里的解析用同一套）
PHONE_GREP = (r"HardwareRecorder startRecording|NotificationUtil: show(Pause|Resume)RecordingNotification|"
              r"AIRecorder: stopRecord|MP3Encoder stop")
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\s+\d+\s+\d+\s+[A-Z]\s+(.*)$")


def parse_log_lines(text):
    """把录音机日志（全文或 grep 过的）解析成 [(epoch, kind)]，kind 为 s/p/r/x。时间按本机时区（手机和电脑同一时区）。"""
    out = []
    for line in text.splitlines():
        m = _LINE.match(line)
        if not m:
            continue
        msg = m.group(2)
        if "HardwareRecorder startRecording" in msg:
            kind = "s"
        elif "showPauseRecordingNotification" in msg:
            kind = "p"
        elif "showResumeRecordingNotification" in msg:
            kind = "r"
        elif "AIRecorder: stopRecord" in msg or "MP3Encoder stop" in msg:
            kind = "x"
        else:
            continue
        t = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f").timestamp()
        out.append((round(t, 3), kind))
    return out


def store_path(base):
    return os.path.join(base, "audio", STORE_NAME)


def load_store(base):
    """返回 {"pulled": epoch, "events": [(epoch, kind)...]}；没有就是空。"""
    try:
        d = json.load(open(store_path(base), encoding="utf-8"))
        return {"pulled": float(d.get("pulled", 0)), "events": [(float(t), k) for t, k in d.get("events", [])]}
    except (OSError, ValueError, TypeError):
        return {"pulled": 0.0, "events": []}


def merge_store(base, events, pulled):
    """把新抽到的事件并进存档（按时刻+种类去重），记下这次抽取的时刻。返回合并后的条数。"""
    cur = load_store(base)
    merged = sorted(set(cur["events"]) | set((round(t, 3), k) for t, k in events))
    p = store_path(base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"v": 1, "pulled": pulled, "events": [[t, k] for t, k in merged]}, open(p + ".tmp", "w", encoding="utf-8"))
    os.replace(p + ".tmp", p)
    return len(merged)


def parse_name(name):
    """录音机文件名「2026年10月14日 04点03分.mp3」「…分(2).mp3」→ (datetime, 同一分钟里第几个)；不是这种名字返回 (None, 1)。"""
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})点(\d{1,2})分", name)
    if not m:
        return None, 1
    k = re.search(r"\((\d+)\)\.\w+(?:\.partial)?$", name)
    return dt.datetime(*(int(x) for x in m.groups())), (int(k.group(1)) if k else 1)


def find_start(events, name_dt, nth=1):
    """录音机文件名只到分钟，开始事件就在这一分钟里（前后各留几秒余量）：取这个窗口里第 nth 个 s（同一分钟重开过，文件名带 (2)）。"""
    lo, hi = name_dt.timestamp() - 3, name_dt.timestamp() + 63
    cands = sorted(t for t, k in events if k == "s" and lo <= t < hi)
    return cands[nth - 1] if len(cands) >= nth else None


def pauses_for(events, start):
    """start 开始的那个文件里的暂停：[[暂停时刻, 恢复时刻或 None]]，到下一个 s 为止（强停录音机不会留 x）。"""
    events = sorted(events)
    nxt = min([t for t, k in events if k == "s" and t > start + 1] or [INF])
    out, cur = [], None
    for t, k in events:
        if t <= start or t >= nxt:
            continue
        if k == "p" and cur is None:
            cur = t
        elif k == "r" and cur is not None:
            out.append([cur, t])
            cur = None
        elif k == "x":
            break
    if cur is not None:
        out.append([cur, None])
    return out


class FileClock:
    """一个录音文件的时钟：wall(偏移秒) → 真实时刻 epoch。pauses 为空就是「开始时刻 + 偏移」。"""

    def __init__(self, start, pauses=None, lag=LAG):
        self.start = float(start)
        self.pauses = [[float(p), (None if r is None else float(r))] for p, r in (pauses or [])]
        self.segs = []          # (真实起, 真实止, 这一段之前累计录了多少秒)
        cur, cum = self.start, 0.0
        for p, r in self.pauses:
            end = max(cur, p - lag)
            self.segs.append((cur, end, cum))
            cum += end - cur
            if r is None:
                cur = None
                break
            cur = r + lag
        if cur is not None:
            self.segs.append((cur, INF, cum))

    def wall(self, off):
        """文件第 off 秒录的是几点（epoch）。超出已知部分（停在暂停里）按最后一段的末尾算。"""
        for a, b, c in reversed(self.segs):
            if off >= c:
                return a + min(off - c, b - a)
        return self.segs[0][0]

    def offset(self, t):
        """真实时刻 t 对应文件第几秒；t 落在暂停里返回暂停开始那一刻的偏移。"""
        for a, b, c in self.segs:
            if t < a:
                return c
            if t <= b:
                return c + (t - a)
        return self.segs[-1][2] + (self.segs[-1][1] - self.segs[-1][0])

    def recorded(self, lo, hi):
        """文件偏移 [lo, hi] 对应的真实时刻区间：[[起, 止]]，暂停的空档不在里面。"""
        out = []
        for a, b, c in self.segs:
            s, e = max(lo, c), min(hi, c + (b - a))
            if e > s:
                out.append([a + (s - c), a + (e - c)])
        return out


def clock_from_state(st):
    """从 .proc_state.json 里某个文件的记录造时钟（没有 pauses 就是「开始 + 偏移」）。"""
    return FileClock(st["start"], st.get("pauses"))


def clock_for_name(events, name):
    """按录音机文件名在事件里找到这个文件的开始，造时钟。找不到（日志滚掉了/文件名不是录音机格式）返回 None。"""
    name_dt, nth = parse_name(name)
    if name_dt is None:
        return None
    s = find_start(events, name_dt, nth)
    return None if s is None else FileClock(s, pauses_for(events, s))
