"""电脑线·浏览历史（文件名沿用 ego.py，现在读 pc.browser 里列的所有 Chromium 系浏览器：Chrome、Edge、Brave、Ego Lite……）：
只取标题、域名、时间、停留；不读网页内容，不存完整网址。缺省不读（pc.sources.browser 关着）。

数据在 Chromium 的 History（SQLite）。浏览器开着，所以复制一份再读（History 带 -journal / WAL 时一起复制）。
Windows 上浏览器开着时 History 可能被锁，复制报「文件正被另一个进程使用」：collect 会隔几秒重试，仍读不了才记成这个来源出错（不拖垮别的来源）。

本人浏览还是 AI 浏览（只对 pc.browser.ai_window_detect 里列的浏览器做，给由 AI 驱动的浏览器用；其余浏览器的访问一律算本人的）：
  工作区（task space）只在浏览器运行时存在，没有落盘。能看到的痕迹是每次访问的窗口号 window_id 和跳转方式 transition：
  AI 通过接口打开页面的访问带 FROM_API 标志（transition & 0x08000000），本人从地址栏、书签、点链接打开的没有。
  同一个窗口只要出现过 FROM_API，整个窗口按 AI 的算；本人主窗口是一个长期存在的窗口，访问量大，没有 FROM_API。
  没有窗口号的访问（context_annotations 缺失，多半是登录跳转）标 unknown。
  判断依据写进覆盖说明；觉得特别重要的窗口（如大量 FROM_API 却出现在主窗口）由理解阶段回会话里的浏览器调用核对。
"""
import collections
import os
import shutil
import sqlite3
import tempfile
import urllib.parse

import lib

WEBKIT_EPOCH = 11644473600  # 1601-01-01 → 1970-01-01 的秒数
FROM_API = 0x08000000
FROM_ADDRESS_BAR = 0x02000000
CORE_NAMES = {0: "link", 1: "typed", 2: "auto_bookmark", 3: "auto_subframe", 4: "manual_subframe", 5: "generated",
              6: "auto_toplevel", 7: "form_submit", 8: "reload", 9: "keyword", 10: "keyword_generated"}


def _copy_db(path):
    tmp = tempfile.mkdtemp(prefix="browserhist-")
    try:
        for suf in ("", "-journal", "-wal", "-shm"):
            src = path + suf
            if os.path.exists(src) and os.path.getsize(src) > 0 or suf == "":
                try:
                    shutil.copy2(src, os.path.join(tmp, "History" + suf))
                except FileNotFoundError:
                    pass
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp


def _epoch(us):
    return us / 1e6 - WEBKIT_EPOCH


def _us(epoch):
    return int((epoch + WEBKIT_EPOCH) * 1e6)


def window_classes(con, since_epoch):
    """每个 window_id 的特征：访问数、FROM_API 数、地址栏数；据此分 human / ai。"""
    rows = con.execute(
        "select ca.window_id, v.transition from visits v left join context_annotations ca on ca.visit_id=v.id where v.visit_time>=?",
        (_us(since_epoch),)).fetchall()
    w = collections.defaultdict(lambda: {"n": 0, "api": 0, "addr": 0})
    for win, tr in rows:
        d = w[win]
        d["n"] += 1
        d["api"] += 1 if tr & FROM_API else 0
        d["addr"] += 1 if tr & FROM_ADDRESS_BAR else 0
    cls = {}
    for win, d in w.items():
        if win is None or win < 0:
            cls[win] = "unknown"
        elif d["api"] > 0:
            cls[win] = "ai"
        else:
            cls[win] = "human"
    return cls, w


def _collect_one(b, start, end):
    """一个浏览器的访问 → (visits, windows, wstat)。"""
    tmp = _copy_db(b["path"])
    try:
        con = sqlite3.connect(os.path.join(tmp, "History"))
        try:
            ctx_cols = {r[1] for r in con.execute("pragma table_info(context_annotations)")}
            has_ctx = {"visit_id", "window_id"} <= ctx_cols
            ai = b["ai_detect"] and has_ctx
            cls, wstat = window_classes(con, start - 14 * 86400) if ai else ({}, {})
            fg = "ca.total_foreground_duration" if "total_foreground_duration" in ctx_cols else "NULL"
            ctx = f"left join context_annotations ca on ca.visit_id=v.id" if has_ctx else ""
            rows = con.execute(
                f"select v.id, v.visit_time, u.url, u.title, v.transition, v.visit_duration, {'ca.window_id, ca.tab_id' if has_ctx else 'NULL, NULL'}, {fg if has_ctx else 'NULL'} "
                f"from visits v join urls u on u.id=v.url {ctx} "
                "where v.visit_time>=? and v.visit_time<? order by v.visit_time", (_us(start), _us(end))).fetchall()
        finally:
            con.close()     # 先关再删临时目录：Windows 下文件被占着删不掉
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    visits, wins = [], collections.defaultdict(lambda: {"who": None, "visits": 0, "domains": collections.Counter()})
    for vid, vt, url, title, tr, dur, win, tab, fgd in rows:
        p = urllib.parse.urlparse(url or "")
        dom = p.netloc or p.scheme
        who = cls.get(win, "unknown") if ai else "human"
        v = {"ts": _epoch(vt), "domain": dom, "title": (title or "").strip()[:120], "who": who, "window": win if ai else None, "browser": b["name"],
             "nav": CORE_NAMES.get(tr & 0xFF, str(tr & 0xFF)) + ("+api" if tr & FROM_API else "") + ("+addr" if tr & FROM_ADDRESS_BAR else ""),
             "dur_s": round(max(dur or 0, 0) / 1e6, 1)}
        if fgd and fgd > 0:
            v["fg_s"] = round(fgd / 1e6, 1)
        visits.append(v)
        if ai:
            w = wins[win]
            w["who"] = who
            w["visits"] += 1
            w["domains"][dom] += 1
    windows = {str(k): {"who": v["who"], "visits": v["visits"], "top_domains": dict(v["domains"].most_common(3)),
                        "history_14d": wstat.get(k)} for k, v in wins.items()}
    return visits, windows


def collect_ego(start, end):
    """→ {visits:[...], windows:{...}, stats:{...}}（名字沿用旧的）。读 pc.browser 列的所有浏览器；
    窗口分类（ai_window_detect 里的浏览器）用最近 14 天的全部访问来判断，避免只看一天误分。
    没配浏览器、配了但库不存在：不算出错（stats.browsers 里写明 found=false）；所有找到的库都读不了才抛出，让 collect 记成来源出错并重试。"""
    srcs = lib.browser_histories()
    visits, windows, infos, errs, first_exc = [], {}, [], [], None
    n_ai = sum(1 for b in srcs if b["ai_detect"])
    for b in srcs:
        info = {"name": b["name"], "path": lib.tilde(b["path"]), "found": os.path.exists(b["path"])}
        infos.append(info)
        if not info["found"]:
            continue
        try:
            v, w = _collect_one(b, start, end)
        except Exception as e:  # noqa: BLE001
            info["error"] = f"{type(e).__name__}: {e}"[:200]
            errs.append(info["error"])
            first_exc = first_exc or e
            continue
        info["visits"] = len(v)
        visits += v
        windows.update({(k if n_ai <= 1 else f"{b['name']}:{k}"): x for k, x in w.items()})
    found = [i for i in infos if i["found"]]
    if found and len(errs) == len(found):
        raise first_exc
    visits.sort(key=lambda v: v["ts"])
    n = collections.Counter(v["who"] for v in visits)
    return {"visits": visits, "windows": windows,
            "stats": {"visits": len(visits), "human": n["human"], "ai": n["ai"], "unknown": n["unknown"], "browsers": infos,
                      **({"errors": errs} if errs else {}),
                      "note": "who：ai_window_detect 里的浏览器由窗口号+FROM_API 标志推断（见 ego.py 开头），其余浏览器一律是 human"}}


def attention(v):
    """这次访问大概看了多久（秒）。visit_duration 是页面开着的总时间，后台挂着也算，不能直接当「看了多久」，所以封顶；
    有前台时长（total_foreground_duration）就用前台时长。"""
    fg = v.get("fg_s")
    if fg and fg > 0:
        return min(fg, 600)
    return min(v["dur_s"], 20)


def blocks(visits, gap=300):
    """把访问合并成块：同一个人（who）在同一个窗口里连续访问、间隔不超过 gap 秒算一块；块里记域名和代表标题。
    AI 同时开几个窗口就是几块（每个窗口通常是一件事）。"""
    out = []
    groups = collections.defaultdict(list)
    for v in visits:
        groups[(v["who"], v["window"] if v["who"] != "unknown" else None)].append(v)
    for (who, win), vs in groups.items():
        cur = None
        for v in sorted(vs, key=lambda x: x["ts"]):
            end = v["ts"] + attention(v)
            if cur and v["ts"] - cur["e"] <= gap:
                cur["e"] = max(cur["e"], end)
                cur["n"] += 1
                cur["domains"][v["domain"]] += 1
                if v["title"]:
                    cur["titles"].append(v["title"])
            else:
                if cur:
                    out.append(cur)
                cur = {"who": who, "window": win, "s": v["ts"], "e": end, "n": 1, "domains": collections.Counter({v["domain"]: 1}),
                       "titles": [v["title"]] if v["title"] else []}
        if cur:
            out.append(cur)
    for b in out:
        b["domains"] = dict(b["domains"].most_common(4))
        seen, t2 = set(), []
        for t in b["titles"]:
            if t not in seen:
                seen.add(t)
                t2.append(t)
        b["titles"] = t2[:6]
    return sorted(out, key=lambda b: b["s"])
