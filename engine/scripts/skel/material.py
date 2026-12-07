"""material：理解骨架第 0 步「材料」。纯脚本，不调任何模型、不连手机，只读硬盘上已有的数据。
解析尽量复用 tl/ 的函数（定位停留、步数、通话短信、照片、通知规则、覆盖缺口、应用中文名），tl/ 没给的字段（文字稿逐句、
应用前台的 class、亮屏区间）在这里读原始文件补。产物（默认写到 <外接硬盘>/个人记录/时间线/理解/<日期>/）：
  00_segments.json       语音段索引（segments）
  00_骨架.md             全天概览，给 plan 和后面各步读（skeleton_md）
  blocks/<块>.material.md  按 plan 分的块（按时间范围），逐句文字稿穿插手机、位置、通话变化、电脑线本人消息（block_material）
  02_其他线.material.md   定位、步数、通知、短信通话、应用使用、照片（other_material）
  voice_scores.json      每句的「别人」声纹分（配置 voice.others 里的人，缺省没有；skel/voice.py 算，要 asr/.venv 的 Python；本模块只读，格式见 skel/voiceslots.py）
命令行：
  PHONE_ID=main python3 -m skel.material 2026-10-14 [--cutoff 13:00] [--out 目录] [--block B1=10:25-11:30,S1100 ...]
"""
import argparse
import bisect
import csv
import datetime as dt
import functools
import glob
import math
import os
import re
import sys
from collections import Counter, defaultdict

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from tl import apps, collect, core, coverage, notify, sources  # noqa: E402
from tl.core import hhmm  # noqa: E402
from skel import photos as PH  # noqa: E402
from skel import voiceslots as VS  # noqa: E402

UNDERSTAND_ROOT = PH.UNDERSTAND_ROOT          # <时间线>/理解；环境变量 SKEL_UNDERSTAND_ROOT 只给测试用（拷贝一份目录整套重跑，不动正式产物）
SEG_GAP = 180                 # 环境录音相邻句间隔超过 3 分钟就断段
LOOKBACK = 3 * 3600           # 后台播放迹象往前找多久（听书、听音乐可能早就开了）
LINES = ("微信", "电脑", "眼镜")    # 各线（线内摘要在 <个人记录>/<线名>/摘要/日期.md，事件交到时间线 inbox）
BIG_SEG_CHARS = 1.2e4         # 语音段超过这么多字，骨架里给可切点
CUT_PAUSE = 40                # 可切点：段内停顿至少这么多秒
CUT_MAX = 60                  # 一个大段最多列这么多个可切点（太多就留停顿最长的）
PREVIEW_SEC = 600             # 大段每隔多久给一句预览
PC_ROOT = os.path.join(core.DISK, "个人记录", "电脑", "原料")     # 电脑线交来的 <日期>/human.jsonl（本人在电脑上发的消息；没有就跳过）

# ---------------------------------------------------------------- 应用名、播放标签
SYS_NAMES = {"com.miui.home": "桌面", "com.android.settings": "设置", "com.android.systemui": "系统界面",
             "com.miui.securitycenter": "安全中心", "com.android.soundrecorder": "录音机", "com.android.camera": "相机",
             "com.android.calendar": "日历", "com.xiaomi.market": "应用商店", "com.mfashiongallery.emag": "小米画报",
             "com.mendhak.gpslogger": "GPSLogger", "com.tailscale.ipn": "Tailscale", "com.github.kr328.clash": "Clash",
             "com.azure.authenticator": "Authenticator", "com.android.permissioncontroller": "权限管理",
             "com.android.browser": "小米浏览器", "com.miui.audiomonitor": "声音监测"}
# 能黑屏后台播放的音频类应用：音乐、听书、播客、朗读（本机目前没装几个，装了就能认出来）
BG_PKGS = {"com.tencent.qqmusic": "QQ音乐", "com.netease.cloudmusic": "网易云音乐", "com.kugou.android": "酷狗",
           "com.luna.music": "汽水音乐", "com.dragon.read": "番茄小说", "com.ximalaya.ting.android": "喜马拉雅",
           "bubei.tingshu": "懒人听书", "fm.qingting.qtradio": "蜻蜓FM", "app.podcast.cosmos": "小宇宙",
           "com.tencent.weread": "微信读书", "com.kmxs.reader": "七猫小说", "com.luojilab.player": "得到",
           "cn.kuwo.player": "酷我音乐", "com.miui.player": "小米音乐"}
# (包名, class 正则, 标签, 能否黑屏后台播放)：从前台 class 看出在放声音的场景
PLAY_TAGS = [("com.ss.android.ugc.aweme", re.compile(r"listen", re.I), "听抖音", True),
             ("com.ss.android.ugc.aweme", re.compile(r"LivePlay"), "抖音直播", False),
             ("com.tencent.mm", re.compile(r"plugin\.finder\."), "视频号", False),
             ("com.tencent.mm", re.compile(r"plugin\.voip\.ui"), "微信音视频通话", False)]


def name_of(pkg):
    """应用中文名（tl.apps，加本地补的系统应用和音频应用）；认不出的写完整包名，免得「service」「DZZ」这种缩写没法对。"""
    return SYS_NAMES.get(pkg) or BG_PKGS.get(pkg) or (apps.app_name(pkg) if pkg in apps.APP_CAT else pkg)


def is_system(pkg):
    """桌面、系统界面、后台工具：不算「用手机做事」（同 tl.collect.usage）。"""
    return bool(apps.SYSTEM_PKGS.match(pkg)) and pkg not in apps.APP_CAT


def play_tag(pkg, cls):
    """(标签, 能否后台播放)。标签是前台 class 看出来的放声音场景；音频类应用本身整个算能后台播放。"""
    for p, rx, tag, bg in PLAY_TAGS:
        if pkg == p and rx.search(cls or ""):
            return tag, bg
    return "", pkg in BG_PKGS


def app_label(pkg, cls=""):
    tag = play_tag(pkg, cls)[0]
    return name_of(pkg) + (f"（{tag}）" if tag else "")


# ---------------------------------------------------------------- 小工具
def parse_cutoff(c):
    """None / 'HH:MM' / 秒数 → 距当天 0 点的秒数（None 是整天）。"""
    if c in (None, ""):
        return 86400
    if isinstance(c, (int, float)):
        return int(c)
    h, m = str(c).split(":")[:2]
    return int(h) * 3600 + int(m) * 60


def hms(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def dur_txt(sec):
    sec = int(round(sec))
    if sec >= 3600:
        return f"{sec // 3600}小时{sec % 3600 // 60}分" if sec % 3600 >= 60 else f"{sec // 3600}小时"
    return f"{round(sec / 60)}分钟" if sec >= 90 else f"{sec}秒"


def overlap(ivs, a, b):
    """区间列表 [(s, e)] 与 [a, b] 的重叠总秒数。"""
    return sum(max(0, min(e, b) - max(s, a)) for s, e in ivs)


def cell(s):
    return str(s).replace("|", "/").replace("\n", " ")


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(cell(c) for c in r) + " |" for r in rows]
    return out


def mask(s):
    """通知、短信正文进材料前：压空白，验证码类里的 4–8 位数字打码，7 位以上长数字（卡号、身份证号、订单号）遮中间；11 位手机号不遮（本人 2026-10-21）。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    if collect.CODE_RE.search(s):
        s = re.sub(r"(?<!\d)\d{4,8}(?!\d)", "****", s)
    return collect._mask(s)


# 银行、缴费、运营商这类服务号发来的短信（2026-10-20 第 8 步）：保留全文、不截 80 字，国网户号不掩码——「缴电费是不是本人的」「这笔钱扣在哪张卡」要靠户号、卡尾号、金额查。
# 验证码类（collect.CODE_RE）照旧不进正文；卡号全号、身份证号（7 位以上的长数字）照旧遮中间，只放行 13 位、510 开头的国网户号；手机号不遮（本人 2026-10-21）。
FIN_ADDR_RE = re.compile(r"^(?:95\d{3,4}|96\d{3,4}|10[01]\d{2}|100\d{3,4})$")       # 工行 95588、中行 95566、国网 95598、移动 10086、电信 10001/10000、联通 10010，及同类 95xxx、96xxx、100xx 服务号
FIN_LABEL_RE = re.compile(r"银行|信用卡|国网|供电|电力|燃气|水务|自来水|中国移动|中国联通|中国电信")     # 走 106 网关发的，看签名【…】
UTIL_ACCT_RE = re.compile(r"(?<!\d)510\d{10}(?!\d)")                                        # 国网四川电力户号：13 位、510 开头
FIN_MAX = 1200                # 全文的保险上限（正常银行短信不到 300 字），只防异常长的文本撑爆材料


def mask_keep_acct(s):
    """同 mask()，但 13 位、510 开头的国网户号原样留下；别的 7 位以上长数字（卡号、身份证号、订单号）照旧遮中间；手机号不遮。验证码类短信不该走到这里（is_fin_sms 已排除）。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    keep = []

    def hold(m):
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"

    s = collect._mask(UTIL_ACCT_RE.sub(hold, s))
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], s)


def is_fin_sms(e):
    """银行、缴费、运营商服务号发来的、有内容的短信：发件号是 95xxx / 96xxx / 100xx（95588 工行、95566 中行、95598 国网、10086 移动、10001 电信……），
    或发件号不是这类、但签名【…】是银行、国网、供电、燃气、水务、运营商。验证码类、营销类（collect.calls_sms 已标 imp=0）、本人发出的都不算。"""
    if e.get("kind") != "sms" or e.get("imp", 0) < 1 or str(e.get("title", "")).startswith("发短信"):
        return False
    meta, body = e.get("meta") or {}, e.get("detail") or ""
    if meta.get("dir") == "发" or collect.CODE_RE.search(body):
        return False
    addr = str(meta.get("addr") or "")
    return bool(FIN_ADDR_RE.match(addr)) or bool(FIN_LABEL_RE.search(collect._sender(addr, body)))


def fin_sms_line(e):
    """「- 07:44 短信（账务）国网四川电力（95598）：<全文>」。前缀沿用 calls_sms 的标题（类别＋签名），全文不截。"""
    addr = str((e.get("meta") or {}).get("addr") or "")
    head = str(e.get("title", "")).split("：", 1)[0]
    return f"- {hhmm(e['s'])} {head}" + (f"（{addr}）" if addr and addr not in head else "") + f"：{mask_keep_acct(e.get('detail'))[:FIN_MAX]}"


def default_out(day):
    return os.path.join(UNDERSTAND_ROOT, day)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# ---------------------------------------------------------------- 应用使用：前台区间、亮屏区间
def parse_usage(base, day, d0):
    """usage/events/日期.csv → {fg:[(pkg,cls,s,e)], screen:[(s,e)], kg:[(s,e)锁屏界面], unlocks, last}，时间都是距 0 点的秒数。
    文件里 ms 列大多为空，退回 time 列（秒精度）；同一秒内保持文件顺序。SCREEN/KEYGUARD 事件每条还有一份 user=999 的重复，丢掉。"""
    path = os.path.join(base, "usage", "events", f"{day}.csv")
    u = {"fg": [], "screen": [], "kg": [], "unlock_t": [], "last": None}
    if not os.path.exists(path):
        return u
    rows = []
    for r in csv.DictReader(open(path, encoding="utf-8")):
        typ = r["type"]
        if typ.startswith("NOTIFICATION") or typ == "SHORTCUT_INVOCATION":
            continue
        if r["user"] != "0" and typ.startswith(("SCREEN", "KEYGUARD")):
            continue
        t = int(r["ms"]) / 1000 if r["ms"] else dt.datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp()
        rows.append((t - d0, typ, r["package"], r["class"]))
    rows.sort(key=lambda x: int(x[0]))
    first_scr = next((r[1] for r in rows if r[1].startswith("SCREEN_")), None)
    cur, scr, kg = None, (0 if first_scr == "SCREEN_NON_INTERACTIVE" else None), None

    def close(t):
        nonlocal cur
        if cur:
            u["fg"].append((cur[0], cur[1], cur[2], min(t, cur[2] + 2 * 3600)))
            cur = None

    for t, typ, pkg, cls in rows:
        if typ == "ACTIVITY_RESUMED":
            if not (cur and cur[:2] == (pkg, cls)):
                close(t)
                cur = (pkg, cls, t)
        elif typ in ("ACTIVITY_PAUSED", "ACTIVITY_STOPPED") and cur and cur[:2] == (pkg, cls):
            close(t)
        elif typ == "SCREEN_NON_INTERACTIVE":
            close(t)
            if scr is not None:
                u["screen"].append((scr, t))
                scr = None
        elif typ == "SCREEN_INTERACTIVE":
            scr = t if scr is None else scr
        elif typ == "KEYGUARD_SHOWN":
            kg = t if kg is None else kg
        elif typ == "KEYGUARD_HIDDEN":
            u["unlock_t"].append(t)
            if kg is not None:
                u["kg"].append((kg, t))
                kg = None
    if rows:
        end = rows[-1][0]
        u["last"] = end
        close(end)
        if scr is not None:
            u["screen"].append((scr, end))
        if kg is not None:
            u["kg"].append((kg, end))
    for k in ("fg", "screen", "kg"):
        u[k].sort(key=lambda x: x[-2] if k == "fg" else x[0])
    u["fg_s"], u["scr_s"], u["kg_s"] = ([x[-2] if k == "fg" else x[0] for x in u[k]] for k in ("fg", "screen", "kg"))
    return u


def _at(items, starts, t):
    """排好序、互不重叠的区间列表里，包住时刻 t 的那一个（没有返回 None）。"""
    i = bisect.bisect_right(starts, t) - 1
    return items[i] if i >= 0 and items[i][-1] > t else None


def phone_runs(u, lo, hi, min_sec=12):
    """[lo, hi] 内手机状态的连续段 [[s, e, 文字, 有播放标签]]：黑屏 / 亮屏前台某应用 / 亮屏锁屏。
    短于 min_sec 的碎片（来回切应用、点亮即灭）并进前一段，带播放标签的除外；相邻同状态合并。"""
    pts = {lo, hi}
    for x in u["fg"]:
        pts |= {x[2], x[3]}
    for x in u["screen"] + u["kg"]:
        pts |= {x[0], x[1]}
    pts = sorted(p for p in pts if lo <= p <= hi)
    runs = []
    for a, b in zip(pts, pts[1:]):
        m = (a + b) / 2
        if not _at(u["screen"], u["scr_s"], m):
            lab, tag = "手机：黑屏", False
        elif f := _at(u["fg"], u["fg_s"], m):
            lab, tag = f"手机：亮屏，前台 {app_label(f[0], f[1])}", bool(play_tag(f[0], f[1])[0])
        else:
            lab, tag = ("手机：亮屏，锁屏" if _at(u["kg"], u["kg_s"], m) else "手机：亮屏，无前台应用记录"), False
        runs.append([a, b, lab, tag])
    out = []
    for r in runs:
        if out and (r[2] == out[-1][2] or (r[1] - r[0] < min_sec and not r[3])):
            out[-1][1] = r[1]
            out[-1][3] = out[-1][3] or r[3]
        else:
            out.append(r)
    merged = []
    for r in out:     # 吸收碎片后前后可能同状态，再合一次
        if merged and merged[-1][2] == r[2]:
            merged[-1][1] = r[1]
            merged[-1][3] = merged[-1][3] or r[3]
        else:
            merged.append(r)
    return merged


# ---------------------------------------------------------------- 一天的原始材料（一次读齐，各函数共用）
def norm_sentence(r, d0):
    """文字稿一行 → 统一字段。声纹分在文字稿里叫 me（没有就取 score）。who 空的是没判出来，写成「不确定」。vs = {别人姓名: 声纹分}，由 Day.all_sents 按配置 voice.others 填。"""
    score = r.get("me", r.get("score"))
    return {"t": r["t"] - d0, "e": r["end"] - d0, "spk": r.get("spk") or "", "who": r.get("who") or "不确定", "score": score,
            "text": r.get("text") or "", "file": r.get("file") or "", "src": r.get("src") or "", "media": bool(r.get("media")),
            "drop": r.get("drop") or "", "chunk": r.get("chunk") or "", "vs": {}, "i": -1, "side": r.get("side") or ""}


class Day:
    """一天的材料。cut 是截止秒数（中午 13:00 = 46800；整天 86400），所有来源都只算到 cut。"""

    def __init__(self, day, cutoff=None, phone=None):
        core.need_disk()
        self.day, self.cut = day, parse_cutoff(cutoff)
        self.phone = phone or os.environ.get("PHONE_ID", "main")
        self.base = core.phone_base(self.phone)
        if not os.path.isdir(self.base):          # 没手机或还没拉过数据：手机那几路材料是空的，其余来源照常
            print(f"没有这台手机的数据：{self.base}（手机线材料为空）", file=sys.stderr)
        self.d0 = core.day0(day)

    @functools.cached_property
    def voice(self):
        """voice_scores.json（skel/voice.py 算的别人的声纹分）的 {姓名: {句子键: 分}}；没算过就是空的，句子行里只显示本人分。老格式（只有老陈）和多人格式都认。"""
        return VS.scores_by_name(core.load_json(os.path.join(default_out(self.day), "voice_scores.json"), {}) or {})

    @functools.cached_property
    def all_sents(self):
        """全天文字稿逐句（含 drop），按时间排；i = 在这个列表里的序号（块归属用），vs = {别人姓名: 声纹分}（配置 voice.others 里的人，没算出来的是 None）。"""
        rows = collect._jsonl(os.path.join(self.base, "transcripts", f"{self.day}.jsonl"))
        who = [s.name for s in VS.slots()]
        out = []
        for r in rows:
            x = norm_sentence(r, self.d0)
            k = f"{r['t']:.3f}"
            x["vs"] = {n: self.voice.get(n, {}).get(k) for n in who}
            out.append(x)
        out.sort(key=lambda x: x["t"])
        for i, x in enumerate(out):
            x["i"] = i
        return out

    @functools.cached_property
    def sents(self):
        """进语音段的句子：没被标 drop、开始时刻在截止之前。media 的保留（外放与否让 AI 判断）。"""
        return [x for x in self.all_sents if not x["drop"] and x["t"] < self.cut]

    @functools.cached_property
    def usage(self):
        return parse_usage(self.base, self.day, self.d0)

    @functools.cached_property
    def notif_rows(self):
        return [r for r in notify.load(self.base, self.day) if r["when"] and 0 <= r["when"] / 1000 - self.d0 < self.cut]

    @functools.cached_property
    def walk_evs(self):
        return self.clip(collect.walks(self.base, self.day)[0])

    @functools.cached_property
    def loc_evs(self):
        """位置事件（停留 stay、路上 move 带出行方式），和 tl.build 同样的参数：步数对位移、特斯拉钥匙连接判开车。"""
        car = sources.tesla_connect_times(notify.load(self.base, self.day))
        walks = collect.walks(self.base, self.day)[0]
        return self.clip(collect.location(self.base, self.day, walks, car)[0])

    @functools.cached_property
    def tel_evs(self):
        return self.clip(collect.calls_sms(self.base, self.day)[0])

    @functools.cached_property
    def raw_tel(self):
        return core.load_json(os.path.join(self.base, "extra", "raw", f"{self.day}.json"), {}) or {}

    @functools.cached_property
    def photo_list(self):
        st = core.load_json(os.path.join(self.base, "extra", f"{self.day}.json"), {}) or {}
        out = []
        for m in st.get("media", []):
            h, mi = map(int, m["time"].split(":"))
            if h * 3600 + mi * 60 < self.cut:
                out.append(m)
        return out

    @functools.cached_property
    def scenes(self):
        """眼镜照片的场景（skel/photos.py 看图一步写的 理解/<日期>/00_画面.json，开始在截止之前的）；没拍、没看图就是空的，这时各处材料和以前一字不差。"""
        return PH.load_scenes(self.day, self.cut, default_out(self.day))

    def clip(self, evs):
        """只留开始在截止之前的事件。"""
        return [e for e in evs if e["s"] < self.cut]

    @property
    def unlocks(self):
        return sum(1 for t in self.usage["unlock_t"] if t < self.cut)

    @property
    def stays(self):
        return [e for e in self.loc_evs if e["kind"] == "stay"]

    @property
    def moves(self):
        return [e for e in self.loc_evs if e["kind"] == "move"]

    @functools.cached_property
    def segs(self):
        return build_segments(self)


_DAYS = {}


def get_day(day, cutoff=None, phone=None):
    key = (day, parse_cutoff(cutoff), phone or os.environ.get("PHONE_ID", "main"))
    if key not in _DAYS:
        _DAYS[key] = Day(day, cutoff, phone)
    return _DAYS[key]


# ---------------------------------------------------------------- A. 语音段
CALL_FILE = re.compile(r"^(?P<kind>\S*录音)\s*(?P<name>.+?)_(?P<ts>\d{8}[_-]?\d{6})")
CALL_KIND = {"微信录音": "微信通话", "通话录音": "电话", "QQ录音": "QQ通话"}


def is_call_src(src):
    return src.startswith(("call", "app_call"))


def call_info(file, src):
    """通话录音文件名「微信录音 熊欣海-义乌客户_20261014145349.aac」→ (联系人, 通话类型, 录音起点 HH:MM:SS)。"""
    default = "电话" if src.startswith("call") else "应用通话"
    m = CALL_FILE.match(os.path.basename(file))
    if not m:
        return "", default, ""
    name = m.group("name").strip()
    if re.fullmatch(r"\+?\d{7,}", name):
        name = collect._tail(name.lstrip("+"))
    ts = re.sub(r"\D", "", m.group("ts"))
    return name, CALL_KIND.get(m.group("kind"), default), f"{ts[8:10]}:{ts[10:12]}:{ts[12:14]}"


def place_of(ctx, a, b):
    """[a, b] 内的地点：按时间列出重叠超过 2 分钟（或占一半以上）的停留，路上的写「路上（A→B 方式）」。"""
    parts = []
    for e in sorted(ctx.stays + ctx.moves, key=lambda e: e["s"]):
        ov = min(e["e"], b) - max(e["s"], a)
        if ov >= 120 or (ov > 0 and ov >= 0.5 * (b - a)):
            name = e["title"] if e["kind"] == "stay" else "路上（" + e["title"].replace("：", " ").split(" 公里")[0].rsplit(" ", 1)[0] + "）"
            if not parts or parts[-1] != name:
                parts.append(name)
    return "→".join(parts) or near_places(ctx, a, b)


def near_places(ctx, a, b):
    """没有归属的时段：写前后最近的停留，让人知道大概在哪附近。"""
    stays = sorted(ctx.stays, key=lambda e: e["s"])
    before = [e for e in stays if e["e"] <= a + 120]
    after = [e for e in stays if e["s"] >= b - 120]
    bits = ([f"前一处 {before[-1]['title']} {hhmm(before[-1]['e'])} 离开"] if before else []) + ([f"后一处 {after[0]['title']} {hhmm(after[0]['s'])} 到"] if after else [])
    return "未知（定位没归属" + ("；" + "，".join(bits) if bits else "") + "）"


def top_apps(ctx, a, b, n=4):
    """[a, b] 内前台时长前几名（不含桌面、系统界面）。"""
    sec = Counter()
    for pkg, cls, s, e in ctx.usage["fg"]:
        ov = min(e, b) - max(s, a)
        if ov > 0 and not is_system(pkg):
            sec[pkg] += ov
    return [{"name": name_of(p), "pkg": p, "cat": apps.app_cat(p), "sec": round(v)} for p, v in sec.most_common(n) if v >= 5]


def playback_traces(ctx, a, b):
    """[a, b] 这段语音的播放迹象 → ([dict], 一句话)。
    能后台播放的（听抖音、音乐听书类应用）：往前 3 小时内进过前台就记，附此后黑屏占比；
    只能前台放的（抖音直播、视频号、微信音视频通话）：段内前台超过 20 秒才记。"""
    u = ctx.usage
    bg, fgp = {}, defaultdict(float)
    for pkg, cls, s, e in u["fg"]:
        tag, can_bg = play_tag(pkg, cls)
        if not (tag or pkg in BG_PKGS) or e <= a - LOOKBACK or s >= b:
            continue
        label = tag or name_of(pkg)
        inside = min(e, b) - max(s, a)
        if can_bg:
            t = bg.setdefault(label, {"label": label, "first": s, "last": e, "n": 0, "in_seg": False})
            t["first"], t["last"], t["n"] = min(t["first"], s), max(t["last"], e), t["n"] + 1
            t["in_seg"] = t["in_seg"] or inside > 0
        elif inside > 0:
            fgp[label] += inside
    out = []
    for t in bg.values():
        lo = max(a, t["first"])
        off = 1 - (overlap(u["screen"], lo, b) / (b - lo)) if b > lo else 0
        if t["in_seg"] or off >= 0.5:
            out.append({"type": "后台可播放", "label": t["label"], "n": t["n"], "first": hhmm(t["first"]), "last": hhmm(t["last"]),
                        "in_seg": t["in_seg"], "off_ratio": round(off, 2),
                        "before_min": 0 if t["in_seg"] else round((a - t["last"]) / 60)})
    out += [{"type": "前台放声音", "label": k, "sec": round(v)} for k, v in fgp.items() if v >= 20]
    txt = []
    for t in out:
        if t["type"] == "后台可播放":
            where = "段内进过前台" if t["in_seg"] else f"最近一次在段前{t['before_min']}分钟"
            span = t["first"] if t["first"] == t["last"] else f"{t['first']}–{t['last']}"
            txt.append(f"{t['label']}×{t['n']}（{span}，{where}）段内黑屏{t['off_ratio']:.0%}")
        else:
            txt.append(f"{t['label']} {dur_txt(t['sec'])}")
    return out, "；".join(txt)


def make_segment(ctx, rs, kind):
    s, e = min(r["t"] for r in rs), max(r["e"] for r in rs)
    s, e = int(s), math.ceil(e)
    who = Counter(r["who"] for r in rs)
    pb, pb_txt = playback_traces(ctx, s, e)
    pick = rs[:2] + rs[-1:] if len(rs) > 3 else rs
    seg = {"id": "", "s": s, "e": e, "start": hhmm(s), "end": hhmm(e), "start_hms": hms(s), "end_hms": hms(e), "kind": kind}
    if kind == "call":
        seg["contact"], seg["call_type"], seg["rec_start"] = call_info(rs[0]["file"], rs[0]["src"])
    seg.update({
        "place": place_of(ctx, s, e), "n": len(rs), "chars": sum(len(re.sub(r"\s+", "", r["text"])) for r in rs),
        "talk_sec": round(sum(r["e"] - r["t"] for r in rs)),
        "who": {k: who.get(k, 0) for k in ("本人", "他人", "不确定")} | {k: v for k, v in who.items() if k not in ("本人", "他人", "不确定")},
        "spk": dict(Counter(r["spk"] for r in rs).most_common()), "media": sum(r["media"] for r in rs),
        "screen_on": round(overlap(ctx.usage["screen"], s, e) / max(e - s, 1), 2), "apps": top_apps(ctx, s, e),
        "playback": pb, "playback_text": pb_txt,
        "preview": [{"t": hms(r["t"]), "who": r["who"], "text": r["text"][:60]} for r in pick],
        "files": sorted({r["file"] for r in rs}), "_rows": rs})
    return seg


def build_segments(ctx):
    """切段：通话录音一个文件一段（一通电话一段）；其余（环境录音）按时间排，相邻句间隔超过 3 分钟断开。"""
    calls, amb = defaultdict(list), []
    for r in ctx.sents:
        (calls[r["file"]] if is_call_src(r["src"]) else amb).append(r)
    segs = [make_segment(ctx, rs, "call") for rs in calls.values()]
    cur, end = [], 0
    for r in amb:
        if cur and r["t"] - end > SEG_GAP:
            segs.append(make_segment(ctx, cur, "ambient"))
            cur = []
        cur.append(r)
        end = max(end, r["e"]) if len(cur) > 1 else r["e"]
    if cur:
        segs.append(make_segment(ctx, cur, "ambient"))
    segs.sort(key=lambda x: (x["s"], x["kind"]))
    used = Counter()
    for sg in segs:     # 编号按开始 HHMM，重复的加字母（a、b……）
        base = "S" + sg["start"].replace(":", "")
        sg["id"] = base + ("" if used[base] == 0 else "abcdefghijklmnopqrstuvwxyz"[used[base] - 1])
        used[base] += 1
    link_calls(segs)
    return segs


def link_calls(segs):
    """通话的两个关系：环境录音和通话时间重叠的（手机麦克风同时在录）标 during_call；同一联系人 3 分钟内接着的通话标 continues（多半是同一通被录音分成了两个文件）。"""
    calls = [x for x in segs if x["kind"] == "call"]
    for sg in segs:
        if sg["kind"] == "ambient":
            hit = [c["id"] for c in calls if min(c["e"], sg["e"]) > max(c["s"], sg["s"])]
            if hit:
                sg["during_call"] = hit
        else:
            prev = [c for c in calls if c is not sg and c["contact"] == sg["contact"] and 0 <= sg["s"] - c["e"] <= SEG_GAP]
            if prev:
                sg["continues"] = prev[-1]["id"]


def public(seg):
    return {k: v for k, v in seg.items() if not k.startswith("_")}


def segments(day, cutoff=None, out=None):
    """语音段列表（A）。给 out 就写 <out>/00_segments.json（带截止、句数统计的外壳，列表在 segments 键里）。"""
    ctx = get_day(day, cutoff)
    segs = [public(s) for s in ctx.segs]
    if out:
        drops = Counter(x["drop"] for x in ctx.all_sents if x["drop"] and x["t"] < ctx.cut)
        doc = {"day": day, "cutoff": hhmm(ctx.cut) if ctx.cut < 86400 else None, "phone": ctx.phone,
               "sentences_total": sum(1 for x in ctx.all_sents if x["t"] < ctx.cut), "sentences_in_segments": sum(s["n"] for s in segs),
               "dropped": dict(drops), "segments": segs}
        core.save_json(os.path.join(out, "00_segments.json"), doc, indent=1)
    return segs


# ---------------------------------------------------------------- B. 骨架
def sec_places(ctx):
    lines = ["## 停留和移动"]
    for e in sorted(ctx.stays + ctx.moves, key=lambda e: e["s"]):
        end = min(e["e"], ctx.cut)
        if e["kind"] == "stay":
            lines.append(f"- {hhmm(e['s'])}–{hhmm(end)} 在 {e.get('place') or e['title']}（{dur_txt(end - e['s'])}）")
        else:
            lines.append(f"- {hhmm(e['s'])}–{hhmm(end)} 路上 {e['title']}（{e['meta'].get('why', '')}）")
    return lines if len(lines) > 1 else lines + ["- （没有定位数据）"]


def sec_calls(ctx, segs):
    lines = ["## 通话和短信"]
    for sg in segs:
        if sg["kind"] == "call":
            lines.append(f"- {sg['start']}–{sg['end']} {sg['call_type']} {sg['contact'] or '（文件名里没有联系人）'}（录音转写 {sg['n']} 句 {sg['chars']} 字，段 {sg['id']}）")
    for e in ctx.tel_evs:
        if e["kind"] == "call":
            lines.append(f"- {hhmm(e['s'])} 通话记录：{e['title']}")
    sms = [e for e in ctx.tel_evs if e["kind"] == "sms"]
    for e in sms:
        lines.append(f"- {hhmm(e['s'])} {e['title']}")
    return lines if len(lines) > 1 else lines + ["- （没有）"]


def who_txt(sg):
    n = max(sg["n"], 1)
    return "/".join(f"{k}{sg['who'].get(k, 0) / n:.0%}" for k in ("本人", "他人", "不确定"))


def sec_segments(segs):
    rows = []
    for sg in segs:
        kind = f"通话·{sg['call_type']} {sg['contact']}" + (f"（接 {sg['continues']}）" if sg.get("continues") else "") if sg["kind"] == "call" \
            else "环境录音" + (f"（与通话 {'、'.join(sg['during_call'])} 同时）" if sg.get("during_call") else "")
        rows.append([sg["id"], f"{sg['start_hms']}–{sg['end_hms']}", sg["place"], kind, sg["chars"], sg["chars"] + 10 * sg["n"], who_txt(sg),
                     "、".join(f"{a['name']}{dur_txt(a['sec'])}" for a in sg["apps"][:3]) or "无", f"{sg['screen_on']:.0%}",
                     (f"media{sg['media']}句；" if sg["media"] else "") + (sg["playback_text"] or "无")])
    return ["## 语音段", "字数、本人/他人/不确定=句数占比；块大小=字数+句数×10（切块按它算）；media=转写管线判为视频/外放的句数；播放迹象见 00_segments.json。"] + \
        table(["id", "时间", "地点", "类型", "字数", "块大小", "本人/他人/不确定", "前台应用", "亮屏", "media与播放迹象"], rows)


def cut_points(sg, min_pause=CUT_PAUSE):
    """一个语音段里的可切点：相邻句间隔（含句子本身的时长，取到目前最晚的结束时刻）≥ min_pause 秒的地方。
    每个：{t 说话重新开始的时刻, from 停顿开始, gap 秒, chars 此前累计字数, prev 前一句前 40 字, next 后一句前 40 字}。"""
    rows, out, reach, chars = sg["_rows"], [], None, 0
    for k, r in enumerate(rows):
        if reach is not None and r["t"] - reach >= min_pause:
            out.append({"t": r["t"], "from": reach, "gap": r["t"] - reach, "chars": chars,
                        "prev": rows[k - 1]["text"].strip()[:40], "next": r["text"].strip()[:40]})
        reach = r["e"] if reach is None else max(reach, r["e"])
        chars += len(re.sub(r"\s+", "", r["text"]))
    return out


def sec_cutpoints(segs):
    """大段（超过 BIG_SEG_CHARS 字）的可切点和每 10 分钟的一句预览，给 plan 选在哪里切。"""
    big = [sg for sg in segs if sg["chars"] > BIG_SEG_CHARS]
    out = ["## 大段的可切点",
           f"下面的语音段超过 {int(BIG_SEG_CHARS)} 字，可能要切开。可切点 = 段内停顿 ≥{CUT_PAUSE} 秒的地方（给出停顿的起止时刻、停顿前累计字数、前后各一句）；"
           f"想切在哪里，就把前一块的结束和后一块的开始都写成这个停顿里的某个时刻（比如写停顿结束的时刻）。另每 {PREVIEW_SEC // 60} 分钟给一句预览。"]
    if not big:
        return out + ["- （没有超过的段）"]
    for sg in big:
        cps = cut_points(sg)
        shown = sorted(sorted(cps, key=lambda c: -c["gap"])[:CUT_MAX], key=lambda c: c["t"])
        out += ["", f"### {sg['id']}（{sg['start_hms']}–{sg['end_hms']}，{sg['chars']} 字，{'通话 ' + sg['contact'] if sg['kind'] == 'call' else '环境录音'}）",
                f"停顿 ≥{CUT_PAUSE} 秒共 {len(cps)} 处" + (f"，下面列停顿最长的 {len(shown)} 处" if len(shown) < len(cps) else "") + "："]
        out += [f"- {hms(c['from'])}–{hms(c['t'])}（停 {dur_txt(c['gap'])}，此前累计 {c['chars']} 字）前：「{c['prev']}」后：「{c['next']}」" for c in shown] or ["- （没有）"]
        out.append(f"每 {PREVIEW_SEC // 60} 分钟的预览：")
        seen = set()
        for r in sg["_rows"]:
            w = int(r["t"] // PREVIEW_SEC)
            if w not in seen:
                seen.add(w)
                out.append(f"- {hms(r['t'])} 「{r['text'].strip()[:50]}」")
    return out


def hour_usage(ctx):
    """每小时：亮屏分钟、前台各类别分钟（不含桌面和系统）。"""
    u, rows = ctx.usage, []
    for h in range(math.ceil(ctx.cut / 3600)):
        a, b = h * 3600, min((h + 1) * 3600, ctx.cut)
        cats = Counter()
        for pkg, cls, s, e in u["fg"]:
            if overlap([(s, e)], a, b) and not is_system(pkg):
                cats[apps.app_cat(pkg)] += min(e, b) - max(s, a)
        rows.append((h, overlap(u["screen"], a, b), cats))
    return rows


def sec_phone_hours(ctx):
    rows = [[f"{h:02d}", f"{round(scr / 60)}", "、".join(f"{c}{round(v / 60)}分" for c, v in cats.most_common() if v >= 30) or "—"]
            for h, scr, cats in hour_usage(ctx) if scr >= 60]
    out = ["## 手机使用（按小时）", f"亮屏共 {round(overlap(ctx.usage['screen'], 0, ctx.cut) / 60)} 分钟，解锁 {ctx.unlocks} 次；类别时长只算前台应用（不含桌面、系统界面）。"]
    return out + (table(["时", "亮屏(分)", "前台类别"], rows) if rows else ["- （没有应用使用数据）"])


def sec_steps(ctx):
    w = ctx.walk_evs
    big = [e for e in w if e["meta"].get("steps", 0) >= 100]
    out = ["## 步数和走路", f"到截止共 {sum(e['meta'].get('steps', 0) for e in w)} 步，{len(w)} 段走路（5 分钟内连着的并成一段）。"]
    out += [f"- {hhmm(e['s'])}–{hhmm(e['e'])} {e['title']}（{e['detail'].split('，')[-1]}）" for e in big]
    small = [e for e in w if e not in big]
    if small:
        out.append(f"- 其余 {len(small)} 段每段不到 100 步，合计 {sum(e['meta'].get('steps', 0) for e in small)} 步（见 02_其他线.material.md）")
    return out


def classify_notifications(ctx):
    """通知按规则分：(保留的, {丢弃原因: 条数})。规则只丢确定的噪音：广告、空内容、设备状态、本人机器人汇报、摄像头、已在短信里的。"""
    sms = any(e["kind"] == "sms" for e in ctx.tel_evs)
    keep, drop = [], Counter()
    for r in ctx.notif_rows:
        txt = f"{r['title']} {r['text']}"
        if r["pkg"] == "com.android.mms" and sms:
            drop["短信（已在短信列表）"] += 1
        elif r["pkg"] == notify.SMARTHOME and notify.CAMERA.search(txt):
            drop["米家摄像头"] += 1
        elif notify.is_own_bot(r):
            drop["本人机器人汇报"] += 1
        elif notify.heuristic(r)["i"] == 0:
            drop["规则噪音（广告、空内容、设备状态、推广类应用）"] += 1
        else:
            keep.append(r)
    return keep, drop


def sec_notify(ctx):
    keep, drop = classify_notifications(ctx)
    per = Counter(name_of(r["pkg"]) for r in keep)
    out = ["## 通知", f"共 {len(ctx.notif_rows)} 条，规则丢掉 {sum(drop.values())} 条（" + "、".join(f"{k} {v}" for k, v in drop.most_common()) + f"），剩 {len(keep)} 条"
           + ("：" + "、".join(f"{k}{v}" for k, v in per.most_common(8)) if keep else "") + "。逐条见 02_其他线.material.md。"]
    return out


LINE_KEY = {"微信": "wechat", "电脑": "pc", "眼镜": "glasses"}      # 线的中文名 → 配置开关 lines.<名>


def line_active(name, day, root=None):
    """这条线这天要不要出现在材料和路径清单里：配置里开着；或者没开但这天确实有它的东西（摘要、清单、inbox 事件）。没装的线不列，免得模型把「没装」当成「没交」。"""
    if prconfig.get(f"lines.{LINE_KEY.get(name, name)}", False):
        return True
    base = os.path.join(root or os.path.join(core.DISK, "个人记录"), name)
    return (os.path.exists(os.path.join(base, "摘要", f"{day}.md")) or os.path.exists(os.path.join(base, "清单", f"{day}.json"))
            or bool(collect._jsonl(os.path.join(core.TL_ROOT, "inbox", name, f"{day}.jsonl"))))


NO_SUMMARY_LINES = ("眼镜",)    # 不出线内摘要的线（整理会话 2026-10-17 定：眼镜线不再出 眼镜/摘要/日期.md，骨架的照片一步逐张看图）；这些线只看 inbox 和清单，缺摘要不算问题


def inbox_counts(day):
    """各线交到时间线 inbox 的事件条数、线内摘要在不在。固定看微信、电脑、眼镜，inbox 里多出来的线也列。
    NO_SUMMARY_LINES 里的线（眼镜）不出摘要：no_summary=True（缺摘要不算缺）；清单（眼镜/清单/日期.json）在不在另记 manifest。"""
    inbox = os.path.join(core.TL_ROOT, "inbox")
    extra = sorted(d for d in os.listdir(inbox) if d not in LINES) if os.path.isdir(inbox) else []
    out = []
    for name in list(LINES) + extra:
        if name in LINES and not line_active(name, day):
            continue
        p = os.path.join(inbox, name, f"{day}.jsonl")
        summ = os.path.join(core.DISK, "个人记录", name, "摘要", f"{day}.md")
        row = {"line": name, "inbox": len(collect._jsonl(p)), "summary": os.path.exists(summ), "summary_path": summ,
               "summary_bytes": os.path.getsize(summ) if os.path.exists(summ) else 0, "no_summary": name in NO_SUMMARY_LINES}
        if row["no_summary"]:
            mf = os.path.join(core.DISK, "个人记录", name, "清单", f"{day}.json")
            row["manifest"] = os.path.exists(mf)
            row["manifest_path"] = mf
        out.append(row)
    return out


def lines_row(x):
    """「各线交来的东西」表里的一行：线、inbox 条数、线内摘要、路径。不出摘要的线（眼镜）写「不出摘要」，路径换成清单。"""
    if x.get("no_summary"):
        return [x["line"], x["inbox"], "不出摘要（照片在「画面」一步逐张看图）；清单" + ("在" if x.get("manifest") else "不在（当天没拍或还没拉回）"), x.get("manifest_path", "")]
    return [x["line"], x["inbox"], f"在（{x['summary_bytes']} 字节）" if x["summary"] else "不在", x["summary_path"]]


def sec_lines(ctx):
    rows = [lines_row(x) for x in inbox_counts(ctx.day)]
    wx, wm = collect.wechat(ctx.day)
    out = ["## 各线交来的东西"] + table(["线", "inbox 条数", "线内摘要", "摘要路径（眼镜是清单路径）"], rows)
    return out + [f"另：知识库微信事件账本里这天有 {wm['wechat']} 条（有时刻 {len(wx)} 条），账本最新到 {wm['wechat_latest'] or '无'}。"]


def sec_gaps(ctx):
    """没数据的时段（tl.coverage）。「对话」泳道是旧日报的整理进度，新流程不用，不列。"""
    gaps, _ = coverage.compute(ctx.base, ctx.day, collect.wechat(ctx.day)[1]["wechat_latest"])
    out = ["## 没数据的时段", "缺口不等于没发生事：没拉取、没转写、没开定位的时段什么都不能说。"]
    for lane, gl in gaps.items():
        if lane == "对话":
            continue
        cut = [(g["s"], min(g["e"], ctx.cut), g["why"]) for g in gl if g["s"] < ctx.cut]
        cut = [g for g in cut if g[1] - g[0] >= 60]
        if cut:
            out.append(f"- {lane}：" + "；".join(f"{hhmm(s)}–{hhmm(e)}" for s, e, _ in cut) + f"（{cut[0][2]}）")
    return out if len(out) > 2 else out + ["- （没有明显缺口）"]


def skeleton_md(day, cutoff=None, out=None):
    """全天概览（B）。给 out 就写 <out>/00_骨架.md。"""
    ctx = get_day(day, cutoff)
    segs = ctx.segs
    drops = Counter(x["drop"] for x in ctx.all_sents if x["drop"] and x["t"] < ctx.cut)
    n_all = sum(1 for x in ctx.all_sents if x["t"] < ctx.cut)
    head = [f"# {day} 骨架" + (f"（只到 {hhmm(ctx.cut)}）" if ctx.cut < 86400 else ""),
            f"手机 {ctx.phone}（{os.path.basename(ctx.base)}）。文字稿 {n_all} 句，进语音段 {len(ctx.sents)} 句，丢弃 {n_all - len(ctx.sents)} 句（"
            + "、".join(f"{k}{v}" for k, v in drops.most_common()) + f"）；语音段 {len(segs)} 个（通话 {sum(s['kind'] == 'call' for s in segs)}、环境 {sum(s['kind'] == 'ambient' for s in segs)}）。"]
    from skel import chunk      # 切块规则的脚本这一半（事件链、可切点）；放函数里导入，chunk 又要用到本模块以外的东西，免得循环引用
    parts = [head, sec_places(ctx), sec_calls(ctx, segs), sec_segments(segs), chunk.sec_chains(ctx), chunk.sec_cuts(ctx, segs), sec_phone_hours(ctx), sec_steps(ctx),
             sec_notify(ctx), sec_lines(ctx), sec_gaps(ctx)]
    pend = PH.pending_lines(day, ctx.cut)      # 眼镜拍了没传回的（有才加，没有时材料和以前一字不差）
    if ctx.scenes or pend:      # 眼镜画面（看图）：放在「各线交来的东西」之后、「没数据的时段」之前
        parts.insert(len(parts) - 1, (PH.skeleton_lines(ctx.scenes) or ["## 画面（眼镜照片）"]) + pend)
    try:
        from skel import ledger as L
        from skel import voice_cmd as VC
        if VC.enabled():
            vc_cands = VC.scan_day(ctx, end_sec=ctx.cut, ledger=L.load())
            if vc_cands:
                parts.insert(1, VC.render_section(vc_cands))
                if out:
                    core.save_json(os.path.join(out, "00_voice_cmds.json"), {"day": day, "cutoff": hhmm(ctx.cut), "items": vc_cands}, indent=1)
    except Exception:  # noqa: BLE001
        pass
    text = "\n\n".join("\n".join(p) for p in parts) + "\n"
    if out:
        write(os.path.join(out, "00_骨架.md"), text)
    return text


# ---------------------------------------------------------------- C. 块材料
def score_txt(r, slots=None):
    """句子的声纹分：本人分/别人的分（本0.40/老0.30，别人按配置 voice.others 的顺序，多个就接着写），哪个没有就只写其余的。slots 不给就取配置。"""
    return VS.score_text(r["score"], r.get("vs"), slots)


def sent_tag(r, slots=None):
    side = r.get("side")
    if side == "本方":        # 微信通话按声道分过（call_sides.py）：说话人号在通话里不可信，不写；本方还要分本人和旁边的人，留谁和声纹分
        tag = ["本方", r["who"]] + ([score_txt(r, slots)] if score_txt(r, slots) else [])
    elif side in ("对方", "双方"):   # 对方那头的声纹分没意义；双方是两边的话并成了一句
        tag = [side]
    else:
        tag = [r["spk"] or "S?", r["who"]]
        sc = score_txt(r, slots)
        if sc:
            tag.append(sc)
    if r["e"] - r["t"] >= 20:
        tag.append(f"{round(r['e'] - r['t'])}秒")
    if r["media"]:
        tag.append("media")
    if r["drop"]:
        tag.append("drop:" + r["drop"])
    return "[" + "·".join(tag) + "]"


def location_lines(ctx, lo, hi):
    """位置变化：块开头写当时在哪，之后到、离开、路上。当天第一个、最后一个定位点不当成「到、离开」。"""
    now = next((e for e in ctx.stays + ctx.moves if e["s"] <= lo < e["e"]), None)
    out = [(lo, "位置：" + (f"在 {now['title']}" if now and now["kind"] == "stay" else f"路上 {now['title']}" if now else "无定位归属（点稀疏或在路上）"))]
    for e in sorted(ctx.stays + ctx.moves, key=lambda e: e["s"]):
        if e["kind"] == "move" and lo < e["s"] <= hi:
            out.append((e["s"], f"位置：路上 {e['title']}（{dur_txt(e['e'] - e['s'])}）"))
        elif e["kind"] == "stay":
            if lo < e["s"] <= hi and e["s"] > 900:
                out.append((e["s"], f"位置：到 {e['title']}"))
            if lo < e["e"] <= hi and e["e"] < 86400 - 900:
                out.append((e["e"], f"位置：离开 {e['title']}"))
    return out


def call_lines(ctx, lo, hi):
    out = []
    for c in ctx.raw_tel.get("calls", []):
        s = c["t"] - ctx.d0
        if lo <= s <= hi:
            who = c["name"] or collect._tail(c["number"])
            out.append((s, f"通话记录：{c['type']} {who}（{dur_txt(c['sec']) if c['sec'] else '未接通'}）"))
    return out


def walk_lines(ctx, lo, hi, min_steps=60):
    return [(e["s"], f"活动：走路 {e['meta']['steps']} 步（{dur_txt(max(e['e'] - e['s'], 1))}）") for e in ctx.walk_evs
            if e["meta"].get("steps", 0) >= min_steps and lo <= e["s"] <= hi]


def ts_to_sec(ts, d0):
    """电脑线消息的 ts（秒或毫秒时间戳，或 ISO 字符串，没带时区按本机时区）→ 距当天 0 点的秒数；认不出返回 None。"""
    try:
        if isinstance(ts, (int, float)) or re.fullmatch(r"\d+(\.\d+)?", str(ts).strip()):
            v = float(ts)
            return (v / 1000 if v > 1e11 else v) - d0
        return dt.datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00")).timestamp() - d0
    except (ValueError, TypeError):
        return None


def pc_messages(day, d0):
    """电脑线交来的本人在电脑上发的消息 [(秒, 会话名, 类型, 前 80 字)]（<电脑线>/原料/<日期>/human.jsonl，每行 ts 是秒级时间戳，
    tool=claude|codex，session_id，kind=prompt|queued|command|answer，text，可能有 session_title）；没有文件就是空。
    会话名没有就用「工具 会话号前 8 位」；text 去掉换行、只取前 80 字。"""
    path = os.path.join(PC_ROOT, day, "human.jsonl")
    out = []
    for r in collect._jsonl(path):
        t = ts_to_sec(r.get("ts"), d0)
        text = mask(r.get("text") or "")[:80]
        if t is not None and text:
            title = r.get("session_title") or f"{r.get('tool') or '电脑'} {(r.get('session_id') or '')[:8]}".strip()
            out.append((t, title, r.get("kind") or "prompt", text))
    return sorted(out)


def legend(slots=None):
    """块材料头部的格式说明。别人的名单取配置 voice.others（slots 不给就读配置）；一个别人（老陈）时和以前的 LEGEND 常量逐字节相同。"""
    return ("格式：`时:分:秒 [说话人号·谁·" + VS.fmt(slots) + "·时长·标记] 文字`。说话人号 S1、S2 是转写分出的声音编号（同一段里编号一致，跨段不一定）；"
            "谁=本人/他人/不确定（声纹判的，仅供参考）；声纹分是这句话和已登记声纹的余弦相似度，" + VS.legend_examples(slots) + "，分越高越像，"
            "哪个没算出来（句子太短、对不上音频）就不写；通话信道没有登记样本，通话里的分不要套当面的阈值；"
            "时长只在单句 20 秒以上才写（很长的一句往往是连续播放或朗读）；media=转写管线判为视频、外放声音；drop:xx=被丢弃的原因（正常不会出现）。"
            "`──` 开头是同时段手机、位置、通话、电脑上本人发出的消息的变化，只在变化时写；`══` 是语音段边界。")


def side_legend(slots=None):
    return ("微信通话的句子按原录音的左右声道分好了，标在方括号开头：对方=电话那头说的；本方=本人这边的麦克风（本人，或者坐在旁边一起听的人" + VS.side_example(slots) + "），"
            "后面的谁和声纹分用来分本人和旁边的人；双方=一句里两边都有声音，多半是转写把两个人的话并成了一句，或者两边同时说话，按内容分。"
            "这个分法按声音来，比说话人号和声纹分可靠，所以这些句子不再写说话人号。")


def __getattr__(name):
    """LEGEND、SIDE_LEGEND 保留旧名字（现读配置算，不在 import 时读）。"""
    if name == "LEGEND":
        return legend()
    if name == "SIDE_LEGEND":
        return side_legend()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def parse_clock(x, end=False):
    """'HH:MM:SS' / 'HH:MM' / 秒数 → 秒。只写到分钟的结束时刻算到那一分钟结束（HH:MM → HH:MM:00 + 60）。"""
    if isinstance(x, (int, float)):
        return float(x)
    p = [int(v) for v in str(x).strip().split(":")]
    sec = p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)
    return sec + (60 if end and len(p) < 3 else 0)


def norm_ranges(ctx, ranges):
    """块的时间范围 → [(起, 止)] 左闭右开的秒数。元素可以是 [起, 止]，也可以是语音段 id（取整个段）。"""
    by_id = {s["id"]: s for s in ctx.segs}
    out = []
    for r in ranges:
        if isinstance(r, str) and r in by_id:
            out.append((by_id[r]["s"], by_id[r]["e"]))
        elif isinstance(r, str) and "-" in r and ":" in r:      # 'HH:MM-HH:MM' 的简写（命令行用）
            a, b = r.split("-", 1)
            out.append((parse_clock(a), parse_clock(b, True)))
        elif isinstance(r, str):
            raise KeyError(f"没有这个语音段：{r}；现有 {list(by_id)}")
        else:
            out.append((parse_clock(r[0]), parse_clock(r[1], True)))
    return out


def sentences_in(ctx, ranges, own=None):
    """时间范围内的句子（通话和同时的环境录音都算）。own 给了就只要这些序号（sentence['i']）的句子——块归属排好之后用。"""
    rs = norm_ranges(ctx, ranges)
    return [r for r in ctx.sents if any(a <= r["t"] < b for a, b in rs) and (own is None or r["i"] in own)]


def assign_sentences(ctx, blocks, skips=()):
    """把语音段的每一句分给一个块或一条 skip：通话块先认领（通话和同时的环境录音都进通话块），再按时间顺序认领其他块，最后 skip。
    都不在范围里的句子并给时间上最近的块（先前一个）。返回 ({块 id: {句序号}}, [skip 的 {句序号}], 被并进来的句子数)。"""
    claim, orphan = {}, []
    order = [b for b in blocks if b.get("kind") == "call"] + [b for b in blocks if b.get("kind") != "call"]
    owners = [("b", b["id"], b["ranges"]) for b in order] + [("s", k, s["ranges"]) for k, s in enumerate(skips)]
    for kind, key, ranges in owners:
        for r in sentences_in(ctx, ranges):
            claim.setdefault(r["i"], (kind, key))
    spans = {}
    for i, (kind, key) in claim.items():
        t = ctx.all_sents[i]["t"]
        lo, hi = spans.get((kind, key), (t, t))
        spans[(kind, key)] = (min(lo, t), max(hi, t))
    for r in ctx.sents:
        if r["i"] not in claim:
            near = min(spans, key=lambda k: (0 if spans[k][0] <= r["t"] <= spans[k][1] else min(abs(r["t"] - spans[k][0]), abs(r["t"] - spans[k][1])),
                                             spans[k][0] > r["t"])) if spans else None
            if near:
                claim[r["i"]] = near
                orphan.append(r["i"])
    mine = {b["id"]: set() for b in blocks}
    skip_sets = [set() for _ in skips]
    for i, (kind, key) in claim.items():
        (mine[key] if kind == "b" else skip_sets[key]).add(i)
    return mine, skip_sets, len(orphan)


def block_material(day, ranges, block_id, cutoff=None, out=None, own=None):
    """块材料（C）：时间范围内的逐句文字稿（通话和同时的环境录音都进来），按时间穿插手机、位置、通话变化和电脑线本人消息。
    ranges 是 [["HH:MM:SS","HH:MM:SS"], …]（左闭右开；写到分钟的结束算到那一分钟末），也可以写语音段 id。
    own 是排好归属后这个块拥有的句子序号集合（不给就取范围内全部句子）。给 out 就写 <out>/blocks/<块>.material.md。"""
    ctx = get_day(day, cutoff)
    sents = sentences_in(ctx, ranges, own)
    if not sents:
        raise ValueError(f"块 {block_id}：{ranges} 范围内没有句子")
    slots = VS.slots()        # 声纹槽（配置 voice.others）：一块材料里读一次，句子行和头部格式说明用同一份
    seg_of = {r["i"]: sg for sg in ctx.segs for r in sg["_rows"]}
    chosen = sorted({seg_of[r["i"]]["id"]: seg_of[r["i"]] for r in sents}.values(), key=lambda s: (s["s"], s["id"]))
    mixed = len(chosen) > 1 and any(a["e"] > b["s"] for a, b in zip(chosen, chosen[1:]))     # 通话和环境录音同时，逐句标出属于哪段
    n_in, c_in = Counter(), Counter()
    for r in sents:
        n_in[seg_of[r["i"]]["id"]] += 1
        c_in[seg_of[r["i"]]["id"]] += len(re.sub(r"\s+", "", r["text"]))
    items = []        # (时刻, 次序, 文本)：边界 0，变化 1，句子 2，结束 3
    for sg in chosen:
        mine = [r for r in sents if seg_of[r["i"]]["id"] == sg["id"]]
        what = f"{sg['call_type']} {sg['contact']}" if sg["kind"] == "call" else "环境录音"
        part = "" if len(mine) == sg["n"] else f"；本块取其中 {hms(mine[0]['t'])}–{hms(max(r['e'] for r in mine))} 的 {len(mine)} 句 {c_in[sg['id']]} 字"
        items.append((mine[0]["t"], 0, f"══ 段 {sg['id']} 开始 {sg['start_hms']}–{sg['end_hms']} {what}，{sg['place']}，全段 {sg['n']} 句 {sg['chars']} 字{part}"))
        items.append((max(r["e"] for r in mine) + 0.5, 3, f"══ 段 {sg['id']} 结束"))
    vc_hits = {}
    try:
        from skel import voice_cmd as VC
        if VC.enabled():
            for c in VC.scan_day(ctx, start_sec=sents[0]["t"], end_sec=max(r["e"] for r in sents) + 1):
                vc_hits[round(float(c["hit_sec"]), 1)] = c
    except Exception:  # noqa: BLE001
        vc_hits = {}
    for r in sents:
        vc_c = vc_hits.get(round(float(r["t"]), 1))
        vc_mark = f" ◀语音关键词[{vc_c['cmd_id']}·{vc_c['state']}]" if vc_c else ""
        items.append((r["t"], 2, f"{hms(r['t'])} " + (f"〔{seg_of[r['i']]['id']}〕" if mixed else "") + f"{sent_tag(r, slots)} {r['text']}{vc_mark}"))
    # 手机、位置、通话变化：每一小段连续的语音（相邻句间隔 ≤ 3 分钟）一个区间；区间之间的间隔写「无语音」
    spans, reach = [], None
    for r in sents:
        if spans and r["t"] - reach <= SEG_GAP:
            spans[-1][1] = max(spans[-1][1], min(r["e"], ctx.cut))
        else:
            if spans:
                items.append((reach, 1, f"── {hhmm(reach)} 无语音：{hhmm(reach)}–{hhmm(r['t'])}（{dur_txt(r['t'] - reach)}）"))
            spans.append([r["t"], min(r["e"], ctx.cut)])
        reach = spans[-1][1]
    lo, hi = spans[0][0], spans[-1][1]
    ctx_lines = set()
    for a, b in spans:
        ctx_lines |= {(r[0], r[2]) for r in phone_runs(ctx.usage, a, b)}
        ctx_lines |= set(location_lines(ctx, a, b) + call_lines(ctx, a, b) + walk_lines(ctx, a, b))
    photo_lines = PH.block_lines(ctx.scenes, spans) if ctx.scenes else set()      # 眼镜画面（看图）：这几段语音里或前 10 分钟内的场景
    ctx_lines |= photo_lines
    items += [(t, 1, f"── {hhmm(t)} {txt}") for t, txt in sorted(ctx_lines)]      # 排序：同一秒的几行顺序要固定，块材料的哈希（缓存键）才稳定
    n_pc = 0
    for t, title, kind, text in pc_messages(day, ctx.d0):
        if any(a <= t <= b for a, b in spans) and t < ctx.cut:
            items.append((t, 1, f"── {hms(t)} 电脑：本人发给「{title}」" + ("" if kind == "prompt" else f"（{kind}）") + f"：{text}"))
            n_pc += 1
    items.sort(key=lambda x: (x[0], x[1]))
    chars = sum(len(re.sub(r"\s+", "", r["text"])) for r in sents)
    head = [f"# 块 {block_id} 材料 · {day} {hms(lo)}–{hms(hi)}" + (f"（只到 {hhmm(ctx.cut)}）" if ctx.cut < 86400 else ""),
            f"- 本块 {len(sents)} 句，逐句文字共 {chars} 字" + (f"；穿插电脑线本人消息 {n_pc} 条" if n_pc else ""),
            f"- 地点：{place_of(ctx, lo, hi)}",
            "- 语音段：" + "；".join(f"{s['id']}（{s['start_hms']}–{s['end_hms']} {'通话 ' + s['contact'] if s['kind'] == 'call' else '环境录音'}，本块 {n_in[s['id']]} 句 {c_in[s['id']]} 字）" for s in chosen),
            f"- {legend(slots)}"] + ([f"- {side_legend(slots)}"] if any(r.get("side") for r in sents) else []) + ([f"- {PH.PHOTO_LEGEND}"] if photo_lines else []) \
        + ([f"- {PH.MANUAL_LEGEND}"] if any("本人手动拍" in t for _, t in photo_lines) else []) + [""]
    text = "\n".join(head + [x[2] for x in items]) + "\n"
    if out:
        write(os.path.join(out, "blocks", f"{block_id}.material.md"), text)
    return text


# ---------------------------------------------------------------- D. 其他线材料
def merged_notifications(keep, d0):
    """同一应用、同一标题和正文 30 分钟内反复出现的并成一条，标次数。"""
    out = []
    for r in keep:
        t = r["when"] / 1000 - d0
        key = (r["pkg"], mask(r["title"]), mask(r["text"])[:80])
        prev = next((m for m in reversed(out) if m["key"] == key and t - m["last"] <= 1800), None)
        if prev:
            prev["n"], prev["last"] = prev["n"] + 1, t
        else:
            out.append({"key": key, "t": t, "last": t, "n": 1})
    return out


def other_notify(ctx):
    keep, drop = classify_notifications(ctx)
    out = ["## 通知", f"共 {len(ctx.notif_rows)} 条；规则丢掉 {sum(drop.values())} 条（" + "、".join(f"{k} {v}" for k, v in drop.most_common()) + f"）；下面是剩下的 {len(keep)} 条（相同的并成一条标 ×次数），没有再判断有没有用。"]
    for m in merged_notifications(keep, ctx.d0):
        pkg, title, text = m["key"]
        out.append(f"- {hhmm(m['t'])} {name_of(pkg)} | {title or '（无标题）'} | {text}" + (f" ×{m['n']}（到 {hhmm(m['last'])}）" if m["n"] > 1 else ""))
    return out


def other_tel(ctx, segs):
    out = ["## 短信和通话"]
    for sg in segs:
        if sg["kind"] == "call":
            out.append(f"- {sg['start']}–{sg['end']} {sg['call_type']}录音：{sg['contact'] or '（无联系人）'}，{sg['n']} 句（段 {sg['id']}）")
    for c in ctx.raw_tel.get("calls", []):
        if c["t"] - ctx.d0 < ctx.cut:
            out.append(f"- {hhmm(c['t'] - ctx.d0)} 通话记录：{c['type']} {c['name'] or collect._tail(c['number'])}，{dur_txt(c['sec']) if c['sec'] else '未接通'}")
    for e in ctx.tel_evs:
        if e["kind"] == "sms":
            if is_fin_sms(e):
                out.append(fin_sms_line(e))
                continue
            body = f"：{mask(e.get('detail', ''))[:80]}" if e["imp"] >= 1 and not e["title"].startswith("发短信") else ""
            out.append(f"- {hhmm(e['s'])} {e['title']}{body}")
    return out if len(out) > 1 else out + ["- （没有）"]


def other_apps(ctx):
    u, cat_sec, per = ctx.usage, Counter(), defaultdict(Counter)
    for pkg, cls, s, e in u["fg"]:
        ov = min(e, ctx.cut) - s
        if ov > 0 and not is_system(pkg):
            c = apps.app_cat(pkg)
            cat_sec[c] += ov
            per[c][name_of(pkg)] += ov
    out = ["## 应用使用", f"亮屏 {round(overlap(u['screen'], 0, ctx.cut) / 60)} 分钟，解锁 {ctx.unlocks} 次；按前台时长（不含桌面、系统界面）。"]
    for c, v in cat_sec.most_common():
        out.append(f"- {c} {dur_txt(v)}：" + "、".join(f"{n}{dur_txt(x)}" for n, x in per[c].most_common(6)))
    return out


def other_photos(ctx):
    out = ["## 照片和新增文件", "只有文件名和时间，没看内容。"]
    out += [f"- {m['time']} {m['name']}（{m['dir']}）" for m in ctx.photo_list]
    return out if len(out) > 2 else out + ["- （没有）"]


def other_walks(ctx):
    out = ["## 步数和走路"]
    out += [f"- {hhmm(e['s'])}–{hhmm(e['e'])} {e['title']}（{e['detail']}）" for e in ctx.walk_evs]
    return out if len(out) > 1 else out + ["- （没有计步数据）"]


def other_places(ctx):
    out = ["## 定位停留和移动"]
    for e in sorted(ctx.stays + ctx.moves, key=lambda e: e["s"]):
        what = e["detail"] if e["kind"] == "stay" else f"{e['title']}：{e['detail']}"
        out.append(f"- {hhmm(e['s'])}–{hhmm(min(e['e'], ctx.cut))} {what}")
    return out if len(out) > 1 else out + ["- （没有定位数据）"]


def other_material(day, cutoff=None, out=None):
    """其他线材料（D）：定位、步数、通知、短信通话、应用使用、照片。给 out 就写 <out>/02_其他线.material.md。"""
    ctx = get_day(day, cutoff)
    head = [f"# {day} 其他线材料" + (f"（只到 {hhmm(ctx.cut)}）" if ctx.cut < 86400 else ""),
            "验证码、长数字（卡号、身份证号、订单号）已打码，手机号原样。通知只用规则丢了明确的噪音，剩下的没有判断有没有用。"]
    parts = [head, other_places(ctx), other_walks(ctx), other_notify(ctx), other_tel(ctx, ctx.segs), other_apps(ctx), other_photos(ctx)]
    pend = PH.pending_lines(day, ctx.cut)
    if ctx.scenes or pend:
        parts.append((PH.other_lines(ctx.scenes) or ["## 画面（眼镜照片）"]) + pend)
    text = "\n\n".join("\n".join(p) for p in parts) + "\n"
    if out:
        write(os.path.join(out, "02_其他线.material.md"), text)
    return text


# ---------------------------------------------------------------- 命令行
def run_all(day, cutoff=None, out=None, blocks=()):
    out = out or default_out(day)
    segments(day, cutoff, out)
    skeleton_md(day, cutoff, out)
    other_material(day, cutoff, out)
    for spec in blocks:
        bid, ids = spec.split("=", 1)
        block_material(day, [i for i in ids.split(",") if i], bid, cutoff, out)
    paths = [os.path.join(out, "00_segments.json"), os.path.join(out, "00_骨架.md"), os.path.join(out, "02_其他线.material.md")]
    paths += sorted(glob.glob(os.path.join(out, "blocks", "*.material.md")))
    for p in paths:
        core.log(f"{os.path.relpath(p, out)}  {len(open(p, encoding='utf-8').read())} 字")
    return paths


def main():
    ap = argparse.ArgumentParser(description="理解骨架第 0 步：材料（纯脚本，不调模型）")
    ap.add_argument("day", help="日期 YYYY-MM-DD")
    ap.add_argument("--cutoff", help="只理解到这个时刻 HH:MM（中午模式 13:00）")
    ap.add_argument("--out", help="输出目录，默认 <外接硬盘>/个人记录/时间线/理解/<日期>/")
    ap.add_argument("--block", action="append", default=[], help="按块渲染材料：块名=段id,段id，可重复，例如 B1=S1025,S1100")
    a = ap.parse_args()
    run_all(a.day, a.cutoff, a.out, a.block)


if __name__ == "__main__":
    main()
