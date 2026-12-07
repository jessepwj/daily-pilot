"""电脑线·在不在电脑前：把一天的采样（presence.py 每分钟一行）和系统自己记的前台软件（knowledgeC）整理成块。

状态（按 hid＝物理键鼠闲置秒）：
  active   hid < 60       这一分钟里本人动过键鼠
  idle     60 ≤ hid < 600 在电脑前但没动（看屏幕、想事情、看 AI 干活），最近 10 分钟内动过
  away     hid ≥ 600      人不在（或很久没动）；这段时间里的活动多半是 AI 在后台
  locked   屏幕锁定
  ai_ctrl  ses < 60 而 hid ≥ 300：物理键鼠没动，但会话层有输入 = 有软件在替人操作（AI 操控电脑或远程桌面）
「在电脑前」块 = active / idle / ai_ctrl 连起来的一段。

采样器开始记之前的日子，只有 knowledgeC 的前台软件区间（/app/usage），拿它当「有软件在前台被用」的弱证据，覆盖说明里照实标。
Windows：采样器（presence_win.py）的 hid == ses（只有会话层读数），所以没有 ai_ctrl；没有 knowledgeC，前台软件区间只来自采样器，采样器之前的日子没有前台软件记录。
"""
import datetime as dt
import json
import os
import shutil
import sqlite3
import tempfile
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402

CORE_DATA_EPOCH = 978307200  # 2001-01-01 → 1970-01-01
SAMPLE_GAP = 150             # 两个采样相隔超过这么久，中间算「没采到」
ACTIVE_S, IDLE_S, AI_CTRL_S = 60, 600, 300
# 前台软件显示名：macOS 用 bundle id，Windows 用小写 exe 名。只放通用软件；自己的软件在配置 pc.app_names 里补（"软件标识=显示名"）
APP_NAMES = {
    "com.anthropic.claudefordesktop": "Claude", "com.openai.codex": "Codex", "com.apple.finder": "访达", "com.apple.systempreferences": "系统设置",
    "com.apple.Safari": "Safari", "com.apple.loginwindow": "锁屏/登录窗口", "com.apple.ScreenSaver.Engine": "屏保", "com.apple.Terminal": "终端",
    "com.microsoft.VSCode": "VS Code", "com.google.Chrome": "Chrome", "com.microsoft.edgemac": "Edge", "org.mozilla.firefox": "Firefox",
    "com.electron.lark": "飞书", "com.tencent.WeWorkMac": "企业微信", "com.tencent.xinWeChat": "微信",
    "claude.exe": "Claude", "codex.exe": "Codex", "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "brave.exe": "Brave",
    "code.exe": "VS Code", "explorer.exe": "资源管理器", "windowsterminal.exe": "Windows 终端", "cmd.exe": "命令提示符", "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell", "notepad.exe": "记事本", "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint",
    "weixin.exe": "微信", "wechat.exe": "微信", "wxwork.exe": "企业微信", "feishu.exe": "飞书", "lark.exe": "飞书", "taskmgr.exe": "任务管理器",
    "systemsettings.exe": "设置", "applicationframehost.exe": "UWP 应用（窗口宿主）", "logonui.exe": "锁屏/登录窗口", "lockapp.exe": "锁屏",
}
_EXTRA = None


def _extra_names():
    """配置 pc.app_names（"软件标识=显示名"）→ dict；读一次缓存。"""
    global _EXTRA
    if _EXTRA is None:
        _EXTRA = {}
        for item in lib.pc("app_names") or []:
            k, _, v = str(item).partition("=")
            if k.strip() and v.strip():
                _EXTRA[k.strip()] = _EXTRA[k.strip().lower()] = v.strip()
    return _EXTRA


def app_name(bundle):
    b = bundle or ""
    for table in (_extra_names(), APP_NAMES):
        if b in table:
            return table[b]
        if b.lower() in table:
            return table[b.lower()]
    if b.lower().endswith(".exe"):
        return b[:-4] or "?"
    return b.split(".")[-1] or "?"


def load_samples(day):
    path = os.path.join(lib.PRESENCE_DIR, day + ".jsonl")
    out = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return sorted(out, key=lambda r: r["t"])


def state_of(r):
    if r.get("lock"):
        return "locked"
    if r.get("con") == 0:
        return "away"
    hid, ses = r.get("hid", 0), r.get("ses", 0)
    if hid >= AI_CTRL_S and ses < ACTIVE_S:
        return "ai_ctrl"
    if hid < ACTIVE_S:
        return "active"
    if hid < IDLE_S:
        return "idle"
    return "away"


def presence_blocks(samples, start, end):
    """采样 → (在电脑前的块, 没采到的缺口)。块的起点用「采样时刻 − 闲置秒」＝最后一次动键鼠的时刻，更接近真实。"""
    blocks, gaps, cur, prev = [], [], None, None
    for r in samples:
        t = r["t"]
        if not (start <= t < end):
            continue
        if prev is not None and t - prev["t"] > SAMPLE_GAP:
            gaps.append({"s": prev["t"], "e": t})
            if cur:
                blocks.append(cur)
                cur = None
        st = state_of(r)
        at_desk = st in ("active", "idle", "ai_ctrl")
        if at_desk:
            first_input = max(start, t - r.get("hid", 0)) if st == "active" else t
            if cur is None:
                cur = {"s": first_input, "e": t, "apps": {}, "active_min": 0, "ai_ctrl_min": 0}
            cur["e"] = t
            cur["active_min"] += 1 if st == "active" else 0
            cur["ai_ctrl_min"] += 1 if st == "ai_ctrl" else 0
            cur["apps"][r.get("app", "")] = cur["apps"].get(r.get("app", ""), 0) + 1
        elif cur:
            blocks.append(cur)
            cur = None
        prev = r
    if cur:
        blocks.append(cur)
    for b in blocks:
        b["apps"] = {app_name(k): v for k, v in sorted(b["apps"].items(), key=lambda kv: -kv[1])[:4]}
        b["e"] = b["e"] + 60  # 每个采样代表之后的一分钟
    return blocks, gaps


CACHE_DIR = os.path.join(lib.STATE, "appusage-cache")


def _read_kc(start, end):
    tmp = tempfile.mkdtemp(prefix="kc-")
    try:
        for suf in ("", "-wal", "-shm"):
            if os.path.exists(lib.KNOWLEDGE_C + suf):
                shutil.copy2(lib.KNOWLEDGE_C + suf, os.path.join(tmp, "knowledgeC.db" + suf))
        con = sqlite3.connect(os.path.join(tmp, "knowledgeC.db"))
        try:
            rows = con.execute("select ZVALUESTRING,ZSTARTDATE,ZENDDATE from ZOBJECT where ZSTREAMNAME='/app/usage' "
                               "and ZENDDATE>? and ZSTARTDATE<? order by ZSTARTDATE",
                               (start - CORE_DATA_EPOCH, end - CORE_DATA_EPOCH)).fetchall()
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = []
    for b, s, e in rows:
        s, e = max(s + CORE_DATA_EPOCH, start), min(e + CORE_DATA_EPOCH, end)
        if e > s:
            out.append({"s": s, "e": e, "bundle": b, "name": app_name(b)})
    return out


def cache_appusage(day):
    """有读 knowledgeC 权限的进程（比如我在会话里手动跑）把某天的前台软件区间存一份到本机缓存；
    launchd 起的 python 没有完全磁盘访问，读不了 knowledgeC 时就用这份缓存。"""
    start, end = lib.window(day)
    rows = _read_kc(start, end)
    os.makedirs(CACHE_DIR, exist_ok=True)
    lib.write_jsonl(os.path.join(CACHE_DIR, day + ".jsonl"), rows)
    return len(rows)


def appusage(start, end, info=None):
    """knowledgeC 的 /app/usage：每段是某个软件在前台的起止。数据库在用，复制出来再读。
    读不了（PermissionError：python 没有完全磁盘访问，比如 uv 升级换了路径）时退回本机缓存，缓存没有就抛出，由 collect 记成「来源读不了」。
    info 传个 dict 进来，里面写 via=live/cache/missing，让调用的人知道走的哪条路。"""
    info = info if info is not None else {}
    if not plat.is_mac():       # 只有 macOS 有 knowledgeC
        info["via"] = "n/a"
        return []
    if not os.path.exists(lib.KNOWLEDGE_C):
        info["via"] = "missing"
        return []
    try:
        out = _read_kc(start, end)
        info["via"] = "live"
        return out
    except PermissionError:
        info["via"] = "cache"
        out = []
        d = dt.datetime.fromtimestamp(start).date()
        last = dt.datetime.fromtimestamp(end - 1).date()
        found = False
        while d <= last:
            p = os.path.join(CACHE_DIR, d.isoformat() + ".jsonl")
            if os.path.exists(p):
                found = True
                out += [r for r in lib.read_jsonl(p) if r["e"] > start and r["s"] < end]
            d += dt.timedelta(days=1)
        if not found:
            raise
        return out


def usage_blocks(usage, gap=300):
    """前台软件区间 → 「有软件在被用」的块（间隔不超过 gap 秒连成一块），每块记各软件时长。"""
    out, cur = [], None
    for u in usage:
        if cur and u["s"] - cur["e"] <= gap:
            cur["e"] = max(cur["e"], u["e"])
        else:
            if cur:
                out.append(cur)
            cur = {"s": u["s"], "e": u["e"], "apps": {}}
        cur["apps"][u["name"]] = cur["apps"].get(u["name"], 0) + (u["e"] - u["s"])
    if cur:
        out.append(cur)
    for b in out:
        b["apps"] = {k: round(v / 60, 1) for k, v in sorted(b["apps"].items(), key=lambda kv: -kv[1])[:4]}
    return out


def sampler_coverage(day, start, end):
    """采样器在这一天里实际采到了多少分钟：给覆盖说明用。"""
    s = [r for r in load_samples(day) if start <= r["t"] < end]
    if not s:
        return {"samples": 0, "first": None, "last": None}
    return {"samples": len(s), "first": lib.iso(s[0]["t"]), "last": lib.iso(s[-1]["t"])}


def usage_from_samples(samples, start, end):
    """knowledgeC 读不了时的兜底，也用来补 knowledgeC 还没落盘的尾巴：用采样器每分钟记的前台软件拼出前台区间：
    连续相同软件的采样合成一段，每个采样代表之后的 60 秒。锁屏的、键鼠闲置 ≥10 分钟的（人不在）不算在用——
    不扣的话，人睡着屏幕没锁时，前台软件会被算成整夜在用（10-17 实测：采样器说 Ego 前台 00:00–08:05，knowledgeC 那段一条记录都没有）。"""
    out, cur = [], None
    for r in samples:
        t = r["t"]
        if not (start <= t < end) or r.get("lock") or not r.get("app") or state_of(r) in ("locked", "away"):
            cur = None
            continue
        if cur and cur["bundle"] == r["app"] and t - cur["e"] <= SAMPLE_GAP:
            cur["e"] = t + 60
        else:
            cur = {"s": t, "e": t + 60, "bundle": r["app"], "name": app_name(r["app"])}
            out.append(cur)
        if r.get("title"):      # Windows 采样器记的窗口标题：一段里最多留 3 个不同的（只在原料里，不进给模型的材料）
            ts_ = cur.setdefault("titles", [])
            if r["title"] not in ts_ and len(ts_) < 3:
                ts_.append(r["title"])
    return out


def lock_spans(samples, start, end):
    """锁屏的时段 [{s, e}]（epoch 秒）：连续 lock=1 的采样合成一段，起点是第一个锁屏采样，终点是最后一个锁屏采样 + 60 秒（解锁大致就在那之后）；
    两个采样相隔超过 SAMPLE_GAP 就断开。Windows 没有「锁屏/解锁」事件日志可读（要管理员权限），只能从采样推。"""
    out, cur = [], None
    for r in samples:
        t = r["t"]
        if not (start <= t < end) or not r.get("lock"):
            cur = None
            continue
        if cur and t - cur["last"] <= SAMPLE_GAP:
            cur["e"] = t + 60
            cur["last"] = t
        else:
            cur = {"s": t, "e": t + 60, "last": t}
            out.append(cur)
    return [{"s": c["s"], "e": c["e"]} for c in out]


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "cache":
        for d in sys.argv[2:]:
            print(d, cache_appusage(d))
