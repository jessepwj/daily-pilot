#!/usr/bin/env python3
"""daily：已退役的日报脚本，现在只当函数库用（2026-10-15 本人定：MiniMax 只做转文字，日报不再让 MiniMax 提炼）。

skel/publish.py 用这里的 stays、app_usage、transcript_lines、wechat_text、fmt_min 算「当天数据」几行；命令行直接跑会退出并说明（主流程在 run_understand.py）。
原来的完整版（统计 → MiniMax 提炼 → 日报 → 飞书推送）在 scratch/minimax-removal-20261015/backup/scripts/daily.py。
地点只要大概（街道级，OpenStreetMap 免费反查，缓存在 location/places.json）；主人给地点起的名字写在
location/place_names.json（{"35.000,105.000": "办公室"}，坐标保留 3 位小数，约 100 米一格），优先用名字。
设计见知识库《手机远程控制与个人记录路线》。
"""
import csv, datetime as dt, json, math, os, re, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402
VENV_PY = os.path.join(ROOT, "asr", ".venv", "bin", "python")
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
DAY = ARGS[0] if ARGS else (dt.date.today() - dt.timedelta(days=1 if "--yesterday" in sys.argv else 0)).isoformat()

# 应用归类：只按类别算时长（刷视频、娱乐类只当玩，不看细节）
CATEGORIES = {
    "聊天": {"com.tencent.mm": "微信", "com.tencent.mobileqq": "QQ", "com.tencent.wework": "企业微信",
             "com.ss.android.lark": "飞书", "com.alibaba.android.rimet": "钉钉", "com.android.mms": "短信",
             "com.android.contacts": "电话", "com.android.incallui": "通话", "com.android.phone": "通话"},
    "刷视频和娱乐": {"com.ss.android.ugc.aweme": "抖音", "com.ss.android.ugc.aweme.lite": "抖音极速版",
                    "com.xingin.xhs": "小红书", "com.smile.gifmaker": "快手", "com.kuaishou.nebula": "快手极速版",
                    "tv.danmaku.bili": "B站", "com.tencent.qqlive": "腾讯视频", "com.qiyi.video": "爱奇艺",
                    "com.youku.phone": "优酷", "com.tencent.qqmusic": "QQ音乐", "com.netease.cloudmusic": "网易云音乐",
                    "com.kugou.android": "酷狗", "com.sina.weibo": "微博", "com.zhihu.android": "知乎"},
    "购物和支付": {"com.taobao.taobao": "淘宝", "com.taobao.idlefish": "闲鱼", "com.jingdong.app.mall": "京东",
                  "com.xunmeng.pinduoduo": "拼多多", "com.eg.android.AlipayGphone": "支付宝",
                  "com.sankuai.meituan": "美团", "me.ele": "饿了么", "com.sankuai.meituan.takeoutnew": "美团外卖"},
    "出行": {"com.autonavi.minimap": "高德地图", "com.baidu.BaiduMap": "百度地图", "com.sdu.didi.psnger": "滴滴",
             "com.android.deskclock": "时钟"},
    "AI 和工作": {"com.larus.nova": "豆包", "com.openai.chatgpt": "ChatGPT", "com.anthropic.claude": "Claude",
                 "com.deepseek.chat": "DeepSeek", "com.moonshot.kimichat": "Kimi", "com.android.chrome": "Chrome",
                 "com.microsoft.emmx": "Edge", "com.UCMobile": "UC", "com.quark.browser": "夸克"},
    "健康": {"com.mi.health": "小米运动健康"},
}
APP_CAT = {p: (c, n) for c, apps in CATEGORIES.items() for p, n in apps.items()}
# 桌面、系统界面、后台工具：不算「用手机做事」
SYSTEM_PKGS = re.compile(r"^(android|com\.miui\.home|com\.android\.systemui|com\.android\.settings|com\.miui\..*|"
                         r"com\.lbe\.security\.miui|com\.xiaomi\..*|com\.milink\..*|com\.android\.vpndialogs|"
                         r"com\.android\.soundrecorder|com\.mendhak\.gpslogger|com\.tailscale\.ipn|"
                         r"com\.android\.permissioncontroller|com\.google\.android\..*)$")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def base_dir():
    root = PC.phones_root()
    PC.need_disk()
    if PC.device(required=False)["configured"] and "--no-pull" not in sys.argv:     # 没配手机就不去连
        try:
            from capture_pull import device_label  # 连着手机就按机型
            return os.path.join(root, device_label())
        except Exception as e:  # 手机连不上也要用硬盘上已有的数据出日报
            log(f"读不到机型（{type(e).__name__}），用最近的机型目录")
    try:   # 不连手机时按 PHONE_ID 对应的机型目录，不再靠「最近改过的目录」猜（_scratch-archive、测试机目录会抢）
        dev = PC.device(required=False)
        d = PC.phone_base(dev) if dev["configured"] else ""
        if d and os.path.isdir(d):
            return d
    except Exception:
        pass
    dirs = sorted((os.path.getmtime(os.path.join(root, d)), d) for d in (os.listdir(root) if os.path.isdir(root) else []) if not d.startswith("_"))
    if not dirs:
        sys.exit(f"没有手机数据目录：{root}（还没拉过数据？）")
    return os.path.join(root, dirs[-1][1])


# ---------- 应用使用 ----------
def app_usage(base):
    path = os.path.join(base, "usage", "events", f"{DAY}.csv")
    if not os.path.exists(path):
        return None
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    tsec = lambda r: int(r["ms"]) / 1000 if r["ms"] else dt.datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp()
    per_pkg, cur, screen_on, scr_start, unlocks = {}, None, 0.0, None, 0

    def close(t):
        nonlocal cur
        if cur:
            per_pkg[cur[0]] = per_pkg.get(cur[0], 0) + min(t - cur[1], 2 * 3600)  # 漏了结束事件最多算 2 小时
            cur = None

    rows.sort(key=tsec)
    day_start = dt.datetime.strptime(DAY, "%Y-%m-%d").timestamp()
    first_scr = next((r["type"] for r in rows if r["type"].startswith("SCREEN_")), None)
    if first_scr == "SCREEN_NON_INTERACTIVE":  # 零点时屏幕是亮的
        scr_start = day_start
    for r in rows:
        t, typ, pkg = tsec(r), r["type"], r["package"]
        if typ == "ACTIVITY_RESUMED":
            if not cur or cur[0] != pkg:
                close(t)
                cur = (pkg, t)
        elif typ in ("ACTIVITY_PAUSED", "ACTIVITY_STOPPED") and cur and cur[0] == pkg:
            close(t)
        elif typ == "SCREEN_NON_INTERACTIVE":
            close(t)
            if scr_start:
                screen_on += t - scr_start
                scr_start = None
        elif typ == "SCREEN_INTERACTIVE":
            scr_start = scr_start or t
        elif typ == "KEYGUARD_HIDDEN":
            unlocks += 1
    if rows:
        end = tsec(rows[-1])
        close(end)
        if scr_start or first_scr is None:  # 到最后一条记录时屏幕还亮着，或一整天都没亮灭过
            screen_on += end - (scr_start or tsec(rows[0]))
    cats = {}
    for pkg, sec in per_pkg.items():
        if SYSTEM_PKGS.match(pkg) and pkg not in APP_CAT:
            continue
        cat, name = APP_CAT.get(pkg, ("其他", pkg))
        c = cats.setdefault(cat, {"sec": 0, "apps": {}})
        c["sec"] += sec
        c["apps"][name] = c["apps"].get(name, 0) + sec
    return {"cats": cats, "screen_on": screen_on, "unlocks": unlocks}


# ---------- 地点 ----------
def dist_m(a, b):
    k = math.pi / 180
    x = (b[1] - a[1]) * k * math.cos((a[0] + b[0]) / 2 * k)
    return math.hypot(x, (b[0] - a[0]) * k) * 6371000


def place_name(base, lat, lon, cache):
    key = f"{lat:.3f},{lon:.3f}"
    names_path = os.path.join(base, "location", "place_names.json")
    names = json.load(open(names_path, encoding="utf-8")) if os.path.exists(names_path) else {}
    if key in names:
        return names[key]
    if key not in cache:
        url = "https://nominatim.openstreetmap.org/reverse?" + urllib.parse.urlencode(
            {"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 17, "accept-language": "zh-CN"})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "phone-lab/1.0"})
            d = json.loads(urllib.request.urlopen(req, timeout=20).read())
            a = d.get("address", {})
            parts = [a.get(k) for k in ("city", "district", "suburb", "road") if a.get(k)]
            cache[key] = (d.get("name") + "，" if d.get("name") else "") + "".join(dict.fromkeys(parts))
            time.sleep(1.1)  # Nominatim 要求每秒最多 1 次
        except Exception as e:
            return f"{key}（反查失败：{type(e).__name__}）"
    return cache[key]


def stays(base):
    """停留：相邻点离当前停留中心 200 米内、持续 10 分钟以上；中间的算在路上。"""
    from tl import sources            # 老来源 GPSLogger CSV 和手机 App 的定位点合并去重（缺哪个都行）
    pts = sources.location_points(base, DAY)
    if not pts:
        return None
    groups = []
    for t, la, lo in sorted(pts):
        g = groups[-1] if groups else None
        if g and dist_m((g["lat"], g["lon"]), (la, lo)) <= 200:
            g["end"], g["n"] = t, g["n"] + 1
            g["lat"] += (la - g["lat"]) / g["n"]
            g["lon"] += (lo - g["lon"]) / g["n"]
        else:
            groups.append({"start": t, "end": t, "lat": la, "lon": lo, "n": 1})
    cache_path = os.path.join(base, "location", "places.json")
    cache = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}
    out = []
    for g in groups:
        if g["end"] - g["start"] < 600 and len(groups) > 1:
            continue
        g["name"] = place_name(base, g["lat"], g["lon"], cache)
        out.append(g)
    json.dump(cache, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"stays": out, "points": len(pts), "last": pts[-1][0] if pts else None}


# ---------- 录音文字稿 ----------
def transcript_lines(base):
    path = os.path.join(base, "transcripts", f"{DAY}.jsonl")
    if not os.path.exists(path):
        return [], 0, 0
    rows = []
    for x in open(path, encoding="utf-8"):
        try:
            rows.append(json.loads(x))
        except json.JSONDecodeError:  # 写到一半被打断留下的坏行跳过
            pass
    keep = [r for r in rows if not r.get("drop") and not r.get("media")]
    lines, last_chunk = [], None
    for r in keep:
        t = dt.datetime.fromtimestamp(r["t"]).strftime("%H:%M:%S")
        if r["chunk"] != last_chunk:
            kind = {"recorder": "身边录音", "call": "电话录音", "call2": "电话录音",
                    "app_call": "微信等应用通话录音", "app_call2": "微信等应用通话录音"}.get(r["src"], r["src"])
            lines.append(f"--- 块 {r['chunk']}（{kind}；说话人编号只在本块内有效）")
            last_chunk = r["chunk"]
        who = r.get("who") or ""
        spk = "本人" if who == "本人" else (f"{r['spk']}（他人）" if who == "他人" else f"{r['spk']}（不确定）" if "who" in r else r["spk"])
        lines.append(f"{t} {spk}：{r['text']}")
    speech = sum(r["end"] - r["t"] for r in keep)
    return lines, speech, len(rows) - len(keep)


VAULT = prconfig.path("paths.vault")     # 知识库目录；空 = 没有知识库（wechat_text、people_roster 退成「无」）


def wechat_text():
    """微信用 Windows 每天整理进知识库的现成结果（不另外导出）：wiki/people/*微信事件账本.md
    表格里以「| YYYY-MM-DD HH:MM」开头的行，一行一件事。知识库由别处同步，这里只读；没配知识库（paths.vault 为空）就没有。"""
    import glob
    if not VAULT:
        return "", "没有配置知识库（paths.vault 为空），没有微信账本。"
    rows, latest = [], ""
    for f in glob.glob(os.path.join(VAULT, "wiki", "people", "*微信事件账本.md")):
        who = os.path.basename(f).replace("微信事件账本.md", "").strip()
        for line in open(f, encoding="utf-8"):
            m = re.match(r"\|\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d{1,2}:\d{2}))?\s*\|(.*)", line)
            if not m:
                continue
            latest = max(latest, m.group(1))
            if m.group(1) == DAY:
                cells = [c.strip() for c in m.group(3).split("|")]
                event = cells[1] if len(cells) > 1 else cells[0]
                kind = cells[2] if len(cells) > 2 else ""
                rows.append(f"{m.group(2) or '--:--'} 和「{who}」（{cells[0]}）：{event}" + (f"〔{kind}〕" if kind else ""))
    runs = sorted(glob.glob(os.path.join(VAULT, "wiki", "meta", "ingest-runs", "*-wechat-auto-run.md")))
    last_run = os.path.basename(runs[-1])[:10] if runs else "无"
    if rows:
        return "\n".join(sorted(rows)), f"知识库微信账本里这天有 {len(rows)} 件事（Windows 每日整理，最近一次 {last_run}）。"
    note = f"知识库微信账本里没有这天的记录。账本最新到 {latest or '无'}，Windows 微信整理最近一次 {last_run}"
    return "", note + ("，整理可能停了。" if last_run < DAY else "。")


def people_roster():
    """知识库人物索引（wiki/people/_index.md 里每人一行简介），给提炼时推测「对方是谁」用。
    别人不建声纹，靠内容加知识库推测，推不出就写不确定。"""
    p = os.path.join(VAULT, "wiki", "people", "_index.md") if VAULT else ""
    if not p or not os.path.exists(p):
        return "（无）"
    rows = [re.sub(r"\[\[([^|\]]+)(?:\|[^\]]+)?\]\]", r"\1", l.strip())
            for l in open(p, encoding="utf-8") if l.startswith("- [[")]
    return "\n".join(rows) or "（无）"


def steps_line(base):
    """读 steps/steps.csv（steps_read.py 每晚读运动健康首页写的），取 DAY 当天最后一条有读数的。"""
    path = os.path.join(base, "steps", "steps.csv")
    last = None
    if os.path.exists(path):
        for r in csv.DictReader(open(path, encoding="utf-8")):
            if r.get("day") == DAY and (r.get("steps") or "").isdigit():
                last = r
    if not last:
        return "- 这天没有步数读数（晚上读取时本人在用手机，或还没开始读）。"
    extra = f"，{last['kcal']} 千卡" if (last.get("kcal") or "").isdigit() else ""
    return f"- {last['steps']} 步{extra}（{last['time'][11:16]} 读到的当天累计）"


def extra_lines(base):
    """phone_extra.py 查的当天通话、短信条数、新增照片视频；只有统计，没有号码和短信内容。"""
    try:
        subprocess.run([sys.executable, os.path.join(HERE, "phone_extra.py"), DAY], timeout=180, capture_output=True,
                       env=dict(os.environ))
        d = json.load(open(os.path.join(base, "extra", f"{DAY}.json"), encoding="utf-8"))
    except Exception:
        return "- 这天没查到（手机没连上或没跑）。"
    calls, sms, media = d["calls"], d["sms"], d["media"]
    parts = []
    if calls:
        talk = [c for c in calls if c["sec"] > 0]
        parts.append(f"- 通话 {len(calls)} 次，接通 {len(talk)} 次共 {sum(c['sec'] for c in talk) // 60} 分钟"
                     f"（接入 {sum(c['type'] == '接入' for c in calls)}、拨出 {sum(c['type'] == '拨出' for c in calls)}、"
                     f"未接 {sum(c['type'] == '未接' for c in calls)}）")
    else:
        parts.append("- 没有通话记录")
    parts.append(f"- 短信收 {sms['收']} 条、发 {sms['发']} 条（只数条数）")
    if media:
        parts.append(f"- 新增照片视频 {len(media)} 个（{media[0]['time']}–{media[-1]['time']}）")
    else:
        parts.append("- 没有新增照片视频")
    return "\n".join(parts)


def fmt_min(sec):
    return f"{sec / 3600:.1f} 小时" if sec >= 3600 else f"{sec / 60:.0f} 分钟"


def main():
    """已退役（2026-10-15 本人定）：日报不再单独出。理解全部由骨架（understand.py，claude -p）做，MiniMax 只做转文字。
    这个文件现在只是函数库：skel/publish.py 用它的 stays、app_usage、transcript_lines、wechat_text、fmt_min 算「当天数据」。
    原来的完整版（含 MiniMax 提炼、飞书日报推送）在 scratch/minimax-removal-20261015/backup/scripts/daily.py。"""
    sys.exit("daily.py 已退役：日报由 run_understand.py（noon 13:00 / night 02:07）负责，MiniMax 只做转文字。这个文件只当函数库给 skel/publish.py 用。")


if __name__ == "__main__":
    main()
