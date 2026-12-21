#!/usr/bin/env python3
"""读界面并整理成『候选元素表』，给 Jev 选、给坐标直接点。只读。

走 `mobilecli dump ui --format raw`（比 snapshot 快，约 0.4 秒），每个节点带 clickable、visible、rect、content-desc。
mobilecli 是可选依赖，没装时读不到树，read() 退回 OCR 读屏（OCR 也没有就读不到，返回 None，不崩）。
相比 ph.py look 用的 snapshot 文本，多了这几样：
  1. 只留屏幕内、visible 的节点（桌面这类页面里，屏外页和隐藏的『卸载』对话框也在树里，不滤会被当成可点目标）。
  2. 可点节点自己没字时，用子树里的文字当名字（jev-browser 的教训：名字为空，Jev 置信度会掉到 0.2）。
  3. 直接给点击坐标（元素矩形中心），不依赖 @e 引用（引用只在同一次读取里有效）。
  4. 带 clickable 标记，开关/输入框单独标出，默认不让自动点。

候选元素的 kind：button（可点）、switch（可勾选，点了会改设置，默认不给）、input（输入框，默认不给）、text（没标可点的短文字，兜底）。
"""
import json
import threading, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import imgtools

MAX_CANDS = 40


def dump(timeout=8):
    """返回 (nodes, 用时) 或 (None, 用时)。读不到（视频播放、动画一直在动）时不重试，等 timeout 秒就放弃。"""
    import subprocess
    if os.environ.get("PHONELAB_TREE_FAIL") == "1":  # 测试钩子：假装界面树读不到，回归里用它走纯 OCR 读屏的路径（评论面板盖住时界面树有时能读、有时读不到，没法稳定复现）
        return None, 0.1
    try:
        t, p = P.run(["dump", "ui", "--format", "raw"], timeout=timeout)
    except subprocess.TimeoutExpired:
        P.mark_stuck()
        return None, timeout
    try:
        outer = json.loads(p.stdout)
        if outer.get("status") != "ok":
            P.mark_stuck()
            return None, t
        hier = json.loads(outer["data"]["rawData"])["hierarchy"]
    except Exception:
        return None, t
    return flatten(hier), t


_timeout = 8
_ocr_after_fail = False


def set_timeout(t, ocr_after_fail=False):
    """读树的超时（秒）。抖音、快手这类视频流页面，读树成功也要 3 到 4 秒、失败要等满超时，给 4 秒，读不到就转 OCR。
    ocr_after_fail：这类 App 读树失败后的 20 秒内直接用 OCR（只对它们生效，别的 App 不受影响，否则桌面也被带去读 OCR）。"""
    global _timeout, _ocr_after_fail
    _timeout, _ocr_after_fail = t, ocr_after_fail


def _clean_row(r):
    """OCR 行的文字。置信度 >= 0.5 的原样用；0.3 到 0.5 的只收「行首一两个字符的图标碎片加空格再加汉字」这一种
    （微信「我」页的「收藏」「表情」「小店与卡包」，彩色图标和文字被识别成一行「① 收藏」，置信度只有 0.3，结果这些行整行没有名字），去掉碎片只留汉字。"""
    t = r["text"].strip()
    if not t:
        return None
    if r["conf"] >= 0.5:
        return t
    # 标题栏居中的文字（微信会话标题「林知◎」置信度只有 0.3，被当成低置信碎片整行丢掉）：go 看不到「现在在哪个会话」，目标「打开和文件传输助手的聊天」
    # 在任何别的会话里都被 Jev 判 DONE（2026-10-11 回归查出，之后几个微信场景其实都在真人会话里跑）。标题栏这一带放宽到 0.25
    if r["conf"] >= 0.25 and 120 <= r.get("y", -1) <= 330 and r.get("x", 0) >= 250 and r.get("x", 0) + r.get("w", 0) <= 830:
        return t
    if r["conf"] >= 0.3:
        m = re.match(r"^\S{1,2}\s+(?=[一-鿿]{2,})", t)
        if m and len(t.split()) <= 2:  # 「图标碎片 加 汉字」只有两段；三段以上是并排的标签行（「综合 视频 用户 图文 商品」置信度 0.4 被剥掉了「综合」，后面的标签全部错位一格，2026-10-11）
            return t[m.end():]
        if m:
            return t
        # 图标紧贴着文字、OCR 把图标读成一个字（微信发现页「朋友圈」读成「秒朋友圈」，置信度 0.3，整行被丢，go 看到的是没名字的「图标·LinearLayout」）：
        # 行首那个「字」的框比后面每个字平均宽 1.5 倍以上就是图标碎片（ocr.swift 给的 c0w），剥掉，文字框也跟着缩（2026-10-12）
        # 剥之前要求剩下的至少 3 个字：「朋友圈」这种本来就是 3 个字的名字，OCR 把图标并进首字的框（首字框变宽）时，剥掉会剩「友圈」
        # （第四轮全量回归微信发现页：候选里是「友圈」）
        c0, n = r.get("c0w"), len(t) - 1
        if c0 and n >= 3 and re.fullmatch(r"[一-鿿]{3,}", t[1:]) and c0 >= 1.5 * (r.get("w", 0) - c0) / n:
            r["x"], r["w"] = r["x"] + c0, r["w"] - c0
            r["cx"] = r["x"] + r["w"] // 2
            return t[1:]
        # 低置信度的纯汉字短行（「朋友圈」0.3–0.5，图标紧贴着，OCR 只给了低分）：整行留着，不剥
        if re.fullmatch(r"[一-鿿]{3,8}", t):  # 两个字的低置信行多半是图标碎片（测试里的「杂字」），不收
            return t
    return None


def _shrink_stripped(r):
    """行首的图标碎片被 _clean_row 剥掉后，文字框要跟着缩到剩下那几段的位置：并排两个标签「视频 用户」置信度 0.3 到 0.5 时被当成「碎片加汉字」
    剥成「用户」，框却还是两个标签那么宽，融合时按框中心落到「视频」的视图框上，`tap-text 用户` 点成了「视频」（2026-10-11 回归，偶发，OCR 每次读法略有不同）。
    有每段真实位置（words）就用剩下几段重算 x、w；没有就保持原样。"""
    words, raw, t = r.get("words"), r.get("raw_text", ""), r["text"]
    if not words or t == raw or not raw.endswith(t):
        return
    toks = raw.split()
    if len(words) != len(toks):
        return
    k = len(toks) - len(t.split())
    if k <= 0 or k >= len(words):
        return
    rest = words[k:]
    r["x"], r["w"] = rest[0]["x"], rest[-1]["x"] + rest[-1]["w"] - rest[0]["x"]
    r["cx"] = r["x"] + r["w"] // 2
    r["words"] = rest if len(rest) >= 2 else None
    r["raw_text"] = t  # 剩下的几段位置已重算，words 可以继续给融合用


_tl = threading.local()


def use_shot_path(p):
    """当前线程读屏时截图存到别的路径（后台复核读用，不覆盖主读的 ocr_read.png）；传 None 恢复默认。"""
    _tl.path = p


# 读屏用的截图格式（本人 2026-10-30 定：每步压到 1 到 2 秒）。实测微信分身页（2026-10-30，scratch/read_profile2.py）：mobilecli 截图 PNG 0.86 秒（190KB），
# JPEG q90 0.34 秒（158KB）、q85 0.36、q70 0.28；OCR 本身只要 0.27 秒——一次整套读屏的大头是截图传输。JPEG q90 的 OCR 文字和 PNG 完全相同 91%，
# 模糊匹配（相似度 ≥0.85）找得到 95%；缩小尺寸的掉得更多（44% / 77%），不用。PHONELAB_SHOT_FMT=png 回到无损（事后归因掉分用）。
SHOT_FMT = os.environ.get("PHONELAB_SHOT_FMT", "jpeg90").lower()
SHOT_EXT = ".jpg" if SHOT_FMT.startswith("jpeg") else ".png"


def shot_args():
    return ["--format", "jpeg", "--quality", SHOT_FMT[4:] or "90"] if SHOT_FMT.startswith("jpeg") else []


def shot_file(name="ocr_read"):
    return os.path.join(P.SCRATCH, name + SHOT_EXT)


def _shot_path():
    return getattr(_tl, "path", None) or shot_file("ocr_read")


def ocr_nodes():
    """树读不到时的兜底：截全屏、本机 Vision 文字识别（约 0.7 秒），把识别出的每行文字做成和树节点同格式的伪节点。
    伪节点没有可点标记（识别看不出哪个能点），坐标是文字框，点击用中心点。"""
    global last_note
    path = _shot_path()
    _t0 = time.time()
    _dt, _sr = P.run(["screenshot", "--output", path, *shot_args()])
    if _sr is not None and _sr.returncode != 0:
        last_note = f"截图失败：{_sr.stderr.strip() or _sr.stdout.strip() or f'exit {_sr.returncode}'}"
        return None
    _t1 = time.time()
    try:
        out = imgtools.run("ocr", path, "accurate", timeout=10)
        rows = json.loads(out)
        if os.environ.get("PHONELAB_READ_TRACE"):
            print(f"    [读屏分段] 截图 {_t1 - _t0:.2f}s OCR {time.time() - _t1:.2f}s")
    except imgtools.ToolMissing as e:  # 没有 OCR：读屏退回「读不到」，原因记进 last_note 给 nav 打一行
        last_note = f"OCR 不可用：{e}"
        return None
    except Exception:
        return None
    rows = [dict(r, text=t, raw_text=r["text"].strip()) for r in rows for t in [_clean_row(r)] if t]  # raw_text：words（每段的真实位置）只在文字没被清理改动时才用
    for r in rows:
        _shrink_stripped(r)
    rows.sort(key=lambda r: (r["cy"] // 30, r["cx"]))
    return [dict({"cls": "OCR", "text": r["text"], "desc": "", "hint": "", "rid": "", "clickable": False, "checkable": False,
                  "editable": False, "enabled": True, "visible": True, "x": r["x"], "y": r["y"], "w": r["w"], "h": r["h"],
                  "parent": -1, "depth": 1}, **({"words": r["words"]} if r.get("words") and r["text"] == r.get("raw_text") else {})) for r in rows] or None


FAIL_FILE = os.path.join(P.SCRATCH, "tree_fail.json")
FAIL_WINDOW = 20  # 秒


def _recent_fail():
    if not _ocr_after_fail:
        return False
    try:
        return time.time() - json.load(open(FAIL_FILE, encoding="utf-8")).get("t", 0) < FAIL_WINDOW
    except Exception:
        return False


def _mark_fail(ok):
    try:
        if ok:
            if os.path.exists(FAIL_FILE):
                os.remove(FAIL_FILE)
        else:
            json.dump({"t": time.time()}, open(FAIL_FILE, "w", encoding="utf-8"))
    except Exception:
        pass


_force_ocr = False
_vt_cfg = None
last_note = ""  # 最近一次读屏用了什么办法（给 nav 打一行说明）
last_src = None  # 最近一次 read() 的来源："tree" / "ocr"（融合读屏也算 ocr）


_dynamic = False


def set_dynamic(v):
    """apps.json 里该 App 标了 "dynamic"（画面一直在动：抖音、快手）：settle 的骨架比较只看可点击控件（见 page_fp）。"""
    global _dynamic
    _dynamic = bool(v)


def set_force_ocr(v, vt_cfg=None):
    """v=True：微信这类界面树恒空的 App，每次都直接 OCR 读屏，不先试读树。
    vt_cfg（apps.json 里该 App 的 "vtree" 配置，nav 会补上 pkg）不为空时，走 OCR 读屏的那些步骤（微信每步；抖音视频流上树读不到时）
    在 OCR 之外再读视图树（dumpsys activity top），把可点击的框融合进来（见 vtree.py）。"""
    global _force_ocr, _vt_cfg
    _force_ocr = bool(v)
    _vt_cfg = vt_cfg if isinstance(vt_cfg, dict) else None


INK_MIN = 0.003  # 框里「和主色差别明显的像素」占比低于它就算空框：真图标至少有笔画（实测最小的是微信三个点 0.9%，其余 4% 以上）
last_dropped = []


def drop_empty_icons(nodes):
    """视图树里标着可见、屏幕上其实没画的图标框（微信「我」页顶部的搜索、发现页的灰色空白条，抖音广告页黑色留边里的透明视图）：框内像素几乎没变化，丢掉。
    只看没文字的图标框（cls == "Icon"），用 OCR 读屏时存的那张截图；视频画面上的框像素本来就乱，测不出空，抖音靠 vtree 的 ghost_group。"""
    ic = [n for n in nodes if n["cls"] == "Icon"]
    path = _shot_path()
    if not ic or not imgtools.have("ink") or not os.path.exists(path):
        return nodes, []
    try:
        r = json.loads(imgtools.run("ink", path, *[f'{n["x"]},{n["y"]},{n["w"]},{n["h"]}' for n in ic], timeout=6))
    except Exception:
        return nodes, []
    if len(r) != len(ic):
        return nodes, []
    gone = {id(n) for n, v in zip(ic, r) if v < INK_MIN}
    return [n for n in nodes if id(n) not in gone], [n["text"] for n in ic if id(n) in gone]


def drop_missing_color(nodes, names):
    """名字在 names 里的节点必须真有红色像素（占比 ≥ 5%），没有就丢。抖音「关注（头像上的加号）」：已关注的作者，那个红圆加号视图还留在树里标着可见、
    屏幕上没有，点它的位置点中的是头像（真机：go 点「关注加号」进了作者主页）。"""
    cand = [n for n in nodes if n.get("vt_name") in names]
    path = _shot_path()
    if not cand or not imgtools.have("ink") or not os.path.exists(path):
        return nodes, []
    try:
        r = json.loads(imgtools.run("ink", "--red", path, *[f'{n["x"]},{n["y"]},{n["w"]},{n["h"]}' for n in cand], timeout=6))
    except Exception:
        return nodes, []
    if len(r) != len(cand):
        return nodes, []
    gone = {id(n) for n, v in zip(cand, r) if v < 0.05}
    return [n for n in nodes if id(n) not in gone], [n["text"] for n in cand if id(n) in gone]


_ver_cache = {}


def app_version(pkg):
    """前台 App 的 versionName（dumpsys package，设备上 grep 只回一行，约 0.1 到 0.2 秒）；同一进程里只查一次，查不到返回 None。"""
    if pkg in _ver_cache:
        return _ver_cache[pkg]
    import re as _re, subprocess
    try:
        out = subprocess.run([P.ADB, "-s", P.DEV, "shell", f"dumpsys package {pkg} | grep -m1 versionName"], capture_output=True, text=True, timeout=6).stdout
    except Exception:
        return None
    m = _re.search(r"versionName=(\S+)", out)
    if m:
        _ver_cache[pkg] = m.group(1)
    return _ver_cache.get(pkg)


def vt_cfg_for_version(cfg):
    """apps.json 的 vtree 里 "ver" 是登记资源 ID 对照表时 App 的 versionName。实际版本不同时，混淆过的资源 ID 可能已经换了意思（甚至被复用成别的控件），
    按旧表起名会张冠李戴；这时停用按资源 ID 的对照（icons、no_merge_rids），只留按类名、按次序、按 OCR 文字起的名字——名字退化成「图标·xxx」，Jev 会低信心停下，不会点错。
    返回 (配置, 说明)；版本一致、没登记 ver、查不到版本都原样返回。"""
    want, pkg = cfg.get("ver"), cfg.get("pkg")
    if not want or not pkg:
        return cfg, ""
    got = app_version(pkg)
    if got and got != want:
        return dict(cfg, icons={}, no_merge_rids=[]), f"；App 版本 {got} 与登记的 {want} 不符，资源 ID 对照停用，只按类名和次序起名（要重对：scratch/vt_fused_debug.py {pkg}）"
    return cfg, ""


class NodeList(list):
    """融合读屏返回的节点列表，多带一个 tsig：读屏那一刻视图树的几何骨架（见 tree_sig）。settle 用它判断「页面骨架变了没」，不用再整页 OCR 一遍。"""
    tsig = None


def tsig_of(nodes):
    return getattr(nodes, "tsig", None)


def tree_sig(views, W, H, q=24):
    """视图树的几何骨架：屏幕内可见、可点击或有资源 ID 的视图的（类名、资源名、框按 24 像素取整、是否选中）。
    只看形状不看字：弹幕、视频字幕、聊天里的新消息文字都不进来，换页（框的布局整体不同）才会大幅变化。"""
    out = set()
    for v in views:
        if not v["vis"] or not (v["clickable"] or v["rid"]):
            continue
        x0, y0, x1, y1 = v["box"]
        if x1 - x0 < 8 or y1 - y0 < 8 or x1 <= 0 or y1 <= 0 or x0 >= W or y0 >= H:
            continue
        out.add((v["cls"], v["rid"], x0 // q, y0 // q, x1 // q, y1 // q, v["sel"]))
    return frozenset(out)


def _adb_sh(c):
    import subprocess
    return subprocess.run([P.ADB, "-s", P.DEV, "shell", c], capture_output=True, text=True, timeout=10).stdout


probe_transient = False   # 上一次 tree_sample 返回 None 是不是因为转场中没有焦点窗口（暂时状态，可以再探）


def tree_sample():
    """只读视图树（约 0.5 秒，不截屏不 OCR），返回 (几何骨架, 前台窗口, 用时)；读不到、前台是弹窗/别的 App/有浮层盖着（视图树里的框不可信）返回 None，
    调用方改走完整的融合读屏。融合读屏的 App 才用（有 _vt_cfg）。"""
    if not _vt_cfg:
        return None
    import vtree
    global probe_transient
    probe_transient = False
    vt = vtree.read(_adb_sh, _vt_cfg.get("user"), tuple(_vt_cfg.get("pager_cls", ())))
    if not vt["ok"] or (_vt_cfg.get("pkg") and _vt_cfg["pkg"] not in vt["focus"]):
        # 点开新页面（新 Activity）后约 0.45 秒内系统还没有焦点窗口：mCurrentFocus=null（2026-10-31 实测：点微信搜索图标，0.09 到 0.45 秒都是 null，0.5 秒起是 FTSMainUI）。
        # 这种是转场的暂时状态，不是弹窗：标出来，settle 隔一会再探，不要就此放弃探针改整套读屏。
        probe_transient = (not vt["focus"]) or vt["focus"].strip().endswith("=null")
        return None
    if _vt_cfg.get("overlay_rids") and any(v["vis"] and v["rid"] in set(_vt_cfg["overlay_rids"]) for v in vt["views"]):
        return None
    return tree_sig(vt["views"], vt["W"], vt["H"]), vt["focus"], vt["dt"]


SLOW_READ_S = float(os.environ.get("PHONELAB_SLOW_READ_S", "2.5"))   # 一次读屏超过这么久就查一次是谁占了手机的 CPU（只提示，不动任何 App）
slow_note = ""
_slow_checked = 0.0


def note_slow(dt):
    """读屏偏慢时，用 dumpsys cpuinfo 看手机上谁在占 CPU，写成一行放进 slow_note 给 nav 打印。抖音、快手一类视频 App 放在后台也会一直吃 CPU，
    让 dumpsys 慢十倍（实测 0.4 秒变 5.5 秒）；本人定：不去强停它，只提示。60 秒内只查一次。"""
    global slow_note, _slow_checked
    if dt < SLOW_READ_S or time.time() - _slow_checked < 60:
        return
    _slow_checked = time.time()
    try:
        out = _adb_sh("dumpsys cpuinfo | head -14")
    except Exception:
        return
    tops = []
    for l in out.splitlines():
        m = re.match(r"  ([\d.]+)%\s+\d+/([\w.:]+):", l)   # 只取进程行（两格缩进），线程行缩进更深
        if m and float(m.group(1)) >= 20:
            tops.append(f"{m.group(2)} {m.group(1)}%")
    slow_note = f"读屏偏慢（{dt:.1f}s）：手机上占 CPU 最多的是 {'、'.join(tops[:3])}（只提示，没动它）" if tops else f"读屏偏慢（{dt:.1f}s），手机 CPU 占用没有明显大户（多半是页面本身在动或网络/ADB 抖动）"


SAME_FRAC = float(os.environ.get("PHONELAB_SAME_FRAC", "0.012"))   # 变了的块占比不超过它就算屏幕没动（576 块里 6 块；光标闪烁约 1 块，页面转场 15% 以上）


def same_screen_again(max_age=3.0):
    """再截一张图，和上一次读屏存的那张比：逐字节一样、或变了的块不到 1.2%（光标闪烁、时钟）= 这半秒屏幕没动（页面稳定），上一次读屏的结果可以直接用，
    不用再整套读一遍（截图加 OCR 约 1 秒）。有动画、视频、转场的页面差别大，退回原办法再读一遍，不会误判稳定。
    只在上一次读屏是 OCR 路径、且存图不超过 max_age 秒时用。"""
    a = _shot_path()
    try:
        if time.time() - os.path.getmtime(a) > max_age:
            return False
        b = shot_file("settle_b")
        P.run(["screenshot", "--output", b, *shot_args()])
        if open(a, "rb").read() == open(b, "rb").read():
            return True
        f = imgtools.img_diff(a, b)   # 光标闪烁、状态栏时钟这类只动一两块的差别也算静止（2026-10-30 搜索页键盘弹着时光标一直闪，逐字节比永远不等）
        return f is not None and f <= SAME_FRAC
    except Exception:  # noqa: BLE001
        return False


def ocr_fused():
    """OCR 加视图树融合：OCR（截屏加识别约 0.8 秒）和视图树（约 0.1 秒）并行读；视图树不可用（没配置、读失败、弹窗或对话框在前台）就退回纯 OCR。"""
    global last_note
    if not _vt_cfg:
        last_note = "OCR"
        return ocr_nodes()
    import subprocess, threading, vtree
    box = {}

    def _v():
        box["vt"] = vtree.read(lambda c: subprocess.run([P.ADB, "-s", P.DEV, "shell", c], capture_output=True, text=True, timeout=10).stdout, _vt_cfg.get("user"), tuple(_vt_cfg.get("pager_cls", ())))
        box["cfg"] = vt_cfg_for_version(_vt_cfg)  # 版本检查放在这个线程里，和 OCR 并行
    _tf = time.time()
    th = threading.Thread(target=_v)
    th.start()
    ocr = ocr_nodes()
    _to = time.time()
    th.join(8)
    vt = box.get("vt")
    if os.environ.get("PHONELAB_READ_TRACE"):
        print(f"    [读屏分段] OCR 路 {_to - _tf:.2f}s，等视图树线程再 {time.time() - _to:.2f}s")
    if ocr is None:
        if not last_note.startswith("OCR 不可用"):  # 没有 OCR 工具时 ocr_nodes 已经写了原因
            last_note = "OCR 没识别出内容"
        return None
    if vt and vt["ok"] and _vt_cfg.get("pkg") and _vt_cfg["pkg"] not in vt["focus"]:
        vt = {"ok": False, "why": "前台不是这个 App"}
    if vt and vt["ok"] and _vt_cfg.get("overlay_ocr"):
        # 抖音评论面板：同一个窗口里，关掉后视图树里它的视图还留着（标志位和打开时一模一样），资源 ID 判不出来；改看 OCR 里有没有面板才有的字
        import re as _re
        if any(_re.search(rx, n["text"]) for n in ocr for rx in _vt_cfg["overlay_ocr"]):
            vt = {"ok": False, "why": "OCR 看到浮层（评论面板之类）盖在页面上，视图树里的框不可信"}
    if vt and vt["ok"] and _vt_cfg.get("overlay_rids"):
        # 同一个窗口里的浮层（抖音评论面板：视图树里下面的视频页按钮还在、都标着可见可点，实际被面板盖住）：有这些资源 ID 的视图可见时，视图树里的框不可信，退回纯 OCR
        ov = set(_vt_cfg["overlay_rids"])
        if any(v["vis"] and v["rid"] in ov for v in vt["views"]):
            vt = {"ok": False, "why": "有浮层（评论面板之类）盖在页面上，视图树里的框不可信"}
    if not vt or not vt["ok"]:
        last_note = "OCR（视图树不用：" + (vt["why"] if vt else "超时") + "）"
        return ocr
    cfg, vnote = box.get("cfg") or (_vt_cfg, "")
    _tz = time.time()
    nodes = vtree.fuse(ocr, vt, cfg)
    _tz1 = time.time()
    global last_dropped
    nodes, last_dropped = drop_empty_icons(nodes)
    if os.environ.get("PHONELAB_READ_TRACE"):
        print(f"    [读屏分段] 融合 {_tz1 - _tz:.2f}s 丢空框 {time.time() - _tz1:.2f}s")
    _ts = tree_sig(vt["views"], vt["W"], vt["H"])
    if cfg.get("need_red"):
        nodes, gone_red = drop_missing_color(nodes, set(cfg["need_red"]))
        last_dropped = last_dropped + gone_red
    n_icon = sum(1 for n in nodes if n["cls"] == "Icon")
    last_note = f"OCR 加视图树融合（视图树 {vt['dt']:.2f}s，可点击框 {sum(1 for n in nodes if n['clickable'])} 个，其中图标 {n_icon} 个）{vnote}" + (f"；丢掉 {len(last_dropped)} 个空框（树里有、屏幕上没画）：{' '.join(last_dropped[:5])}" if last_dropped else "")
    nodes = NodeList(nodes)
    nodes.tsig = _ts
    return nodes


def _merge_stacked(extra):
    """左对齐、上下紧挨着的几行并成一段。比的是「上一行」的高度和底边，不是并了几行之后整段的（并起来越来越高，阈值跟着变大，
    整页用户行滚雪球并成一个大框，点中心点到第五个用户，Jev 对它的目标信心只有 0.57，2026-10-11 用 go 跑整条搜索用户流程时查出）。
    同一个用户的行间距几乎为 0，用户与用户之间空一行（约半个行高以上），阈值取 0.5 个行高。"""
    extra = sorted(extra, key=lambda o: (o["x"] // 40, o["y"]))
    merged = []
    for o in extra:
        last = merged[-1] if merged else None
        if last and abs(o["x"] - last["x"]) <= 40 and 0 <= o["y"] - last["_bot"] <= 0.5 * max(o["h"], last["_lh"]):
            x0 = min(last["x"], o["x"])
            x1 = max(last["x"] + last["w"], o["x"] + o["w"])
            last.update(text=(last["text"] + " " + o["text"])[:60], x=x0, w=x1 - x0, h=o["y"] + o["h"] - last["y"], _bot=o["y"] + o["h"], _lh=o["h"])
        else:
            merged.append(dict(o, _bot=o["y"] + o["h"], _lh=o["h"]))
    for m in merged:
        m.pop("_bot", None)
        m.pop("_lh", None)
    return merged


def supplement_ocr(nodes):
    """界面树读成功后，补上 OCR 看得到、树里没有的文字（抖音搜索「用户」标签：每行的用户名、粉丝指数、抖音号是画上去的，树里没有字也没有可点标记，
    go 想「打开第一个用户的主页」没有任何名字可选，2026-10-11 体检）。补进来的是不可点击的文字伪节点（候选里叫 text，点文字中心）。
    OCR 行的文字已在树里出现过（包含关系）、或中心落在一个有名字的可点节点框里的，不补。返回 (nodes, 补了几行)。"""
    ocr = ocr_nodes()
    if not ocr:
        return nodes, 0
    names = [_name(n) for n in nodes if n["visible"] and _name(n)]
    ctl = [(n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"]) for n in nodes if n["clickable"] and n["visible"] and _name(n)]
    extra = []
    for o in ocr:
        t = o["text"]
        if len(t) < 2 or o["y"] + o["h"] <= _s(120):
            continue
        if any(len(nm) >= 2 and (t in nm or nm in t) for nm in names):
            continue
        cx, cy = o["x"] + o["w"] // 2, o["y"] + o["h"] // 2
        if any(a <= cx <= c and b <= cy <= d for a, b, c, d in ctl):
            continue
        extra.append(dict(o, vt_src="ocr补充"))
    # 左对齐、上下紧挨着的几行并成一段（用户行「你来 / 粉丝指数：131 / 抖音号：…」是同一个用户，点哪一行都进主页；
    # 分开给 Jev 他不知道粉丝指数那行能不能点，信心 0.47，并成「你来 粉丝指数：131 抖音号：…」就清楚了）
    merged = _merge_stacked(extra)
    return nodes + merged, len(merged)


def read(timeout=None, ocr=True, prefer_ocr=False):
    r = _read_impl(timeout, ocr, prefer_ocr)
    if r[1] is not None and r[1] >= SLOW_READ_S:
        note_slow(r[1])
    return r


def _read_impl(timeout=None, ocr=True, prefer_ocr=False):
    """读当前页：先读树；树读不到（超时、视频在动）就用 OCR 兜底。返回 (nodes, 用时秒, 来源 'tree'|'ocr'|None)。
    读树失败后设备端的服务还要卡约 12 秒，这段时间里的截图和读树都会排队（实测：杀掉客户端也没用）。
    所以失败过一次后的 20 秒内直接用 OCR，不再试读树；prefer_ocr=True（已知是视频流页面）也直接用 OCR。"""
    global last_note, last_src
    last_note = ""
    if ocr and (prefer_ocr or _force_ocr or _recent_fail()):
        t0 = time.time()
        nodes = ocr_fused()
        if nodes:
            last_src = "ocr"
            return nodes, time.time() - t0, "ocr"
    nodes, t = dump(timeout or _timeout)
    if nodes is not None:
        _mark_fail(True)
        last_src = "tree"
        nodes = name_like_button(nodes)
        nodes = name_rid_icons(nodes)
        nodes = name_search_boxes(nodes)
        if ocr and _vt_cfg and _vt_cfg.get("tree_ocr_supplement"):
            nodes, n_add = supplement_ocr(nodes)
            last_note = f"界面树加 OCR 补文字 {n_add} 行" if n_add else ""
        return nodes, t, "tree"
    _mark_fail(False)
    if not ocr:
        return None, t, None
    t0 = time.time()
    nodes = ocr_fused()
    last_src = "ocr" if nodes else None
    return (nodes, t + time.time() - t0, "ocr") if nodes else (None, t, None)


def flatten(hier):
    nodes = []

    def walk(n, parent, depth):
        r = n.get("rect") or {}
        idx = len(nodes)
        nodes.append({
            "cls": (n.get("class") or "").split(".")[-1], "text": (n.get("text") or "").strip(),
            "desc": (n.get("content-desc") or "").strip(), "hint": (n.get("hint") or "").strip(),
            "rid": n.get("resource-id") or "", "clickable": bool(n.get("clickable")),
            "checkable": bool(n.get("checkable")), "editable": bool(n.get("editable")), "sel": bool(n.get("selected")),
            "enabled": n.get("enabled", True), "visible": bool(n.get("visible")),
            "x": r.get("x", 0), "y": r.get("y", 0), "w": r.get("width", 0), "h": r.get("height", 0),
            "parent": parent, "depth": depth,
        })
        for c in n.get("children") or []:
            walk(c, idx, depth + 1)

    for n in hier:
        walk(n, -1, 0)
    return nodes


def _name(n):
    s = n["text"] or n["desc"] or n["hint"]
    if "PLACEHOLDER" in s:  # 抖音个人主页的「已关注」按钮在树里叫「PLACEHOLDER1已关注PLACEHOLDER2」（文字模板没填的占位符），Jev 看了不敢选（2026-10-10 取消关注流程）
        s = re.sub(r"PLACEHOLDER\d*", " ", s)
    if "{" in s:  # 抖音作者头像的描述是没填完的文字模板「{{作者名}的头像}的头像」（2026-10-11 体检）：还原成「作者名的头像」，剩下的花括号去掉
        s = re.sub(r"\{\{([^{}]*)\}([^{}]*)\}\2", r"\1\2", s)
        s = re.sub(r"[{}]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def name_like_button(nodes):
    """小红书笔记页底部栏：「收藏13」「评论 0」的按钮有名字，点赞按钮是一个没有描述的 LinearLayout，里面只有心形图标和计数「18」，
    候选名字就是「18」，Jev 不知道它是点赞（目标「点赞加收藏」操作信心 0.44、目标信心 0.65，交回，2026-10-11 用 go 跑整条流程查出）。
    认法：紧贴在「收藏N」按钮左边、同一高度、没名字、里面有数字文字的可点节点，叫「点赞 N」；心形图标红色像素 ≥ 5% 叫「已点赞 N」
    （小红书的点赞状态树里没有，只能看颜色）。找不到这个模式不动，不多花一次截图。"""
    fav = [n for n in nodes if n["clickable"] and n["visible"] and re.match(r"^已?收藏\s*\d*$", n["desc"] or n["text"] or "")]
    if not fav:
        return nodes
    f = fav[0]
    for n in nodes:
        if not (n["clickable"] and n["visible"] and not _name(n)) or abs(n["x"] + n["w"] - f["x"]) > _s(14) or abs(n["y"] - f["y"]) > _s(20) or n["w"] > _s(400):
            continue
        digits = [m["text"] for m in nodes if m["cls"] == "TextView" and re.fullmatch(r"\d+(\.\d+)?[万wW]?", m["text"] or "")
                  and n["x"] <= m["x"] and m["x"] + m["w"] <= n["x"] + n["w"] + 4 and n["y"] <= m["y"] <= n["y"] + n["h"]]
        if not digits:
            continue
        icon = [m for m in nodes if m["cls"] == "ImageView" and n["x"] - 4 <= m["x"] and m["x"] + m["w"] <= n["x"] + n["w"] + 4 and abs(m["y"] - n["y"]) <= n["h"]] or [n]
        im = max(icon, key=lambda m: m["w"] * m["h"])
        liked = False
        path = os.path.join(P.SCRATCH, "like_probe.png")
        try:
            P.run(["screenshot", "--output", path])
            r = json.loads(imgtools.run("ink", "--red", path, f'{im["x"]},{im["y"]},{im["w"]},{im["h"]}', timeout=6))
            liked = bool(r) and r[0] >= 0.05
        except Exception:
            pass
        n["desc"] = ("已点赞 " if liked else "点赞 ") + digits[0]
        break
    return nodes


_RID_NOISE = {"image", "img", "iv", "btn", "button", "view", "icon", "ic", "layout", "container", "ll", "fl", "rl", "tv", "text", "root", "item", "wrapper", "area", "bg", "id",
              "group", "bar", "panel", "holder", "content", "inline", "top", "bottom", "left", "right", "mini", "small", "big", "new", "old", "v"}
# 资源 ID 里的英文词到名字（没做混淆的 App 才有用：B 站、知乎、浏览器、系统应用；小红书、抖音的 ID 是混淆的，没有命中）。先到先得，顺序就是优先级。
_RID_WORDS = [("close", "关闭"), ("dismiss", "关闭"), ("cancel", "取消"), ("back", "返回"), ("danmaku", "弹幕"), ("mute", "静音"), ("search", "搜索"), ("share", "分享"),
              ("like", "点赞"), ("praise", "点赞"), ("thumb", "点赞"), ("collect", "收藏"), ("favorite", "收藏"), ("fav", "收藏"), ("comment", "评论"), ("send", "发送"),
              ("delete", "删除"), ("remove", "删除"), ("trash", "删除"), ("more", "更多"), ("overflow", "更多"), ("menu", "菜单"), ("edit", "编辑"), ("setting", "设置"),
              ("settings", "设置"), ("refresh", "刷新"), ("reload", "刷新"), ("play", "播放"), ("pause", "暂停"), ("camera", "拍摄"), ("scan", "扫一扫"), ("download", "下载"),
              ("follow", "关注"), ("avatar", "头像"), ("portrait", "头像"), ("cover", "封面"), ("filter", "筛选"), ("clear", "清空"), ("fullscreen", "全屏"), ("expand", "展开"),
              ("collapse", "收起"), ("add", "添加"), ("plus", "添加"), ("volume", "音量"), ("audio", "语音"), ("voice", "语音"), ("mic", "语音"), ("next", "下一个"), ("prev", "上一个"),
              ("previous", "上一个")]
_RID_WORD_MAP = dict(_RID_WORDS)


def rid_icon_name(rid):
    """资源 ID 里的英文词起名：「closeView」→关闭、「inline_mute」→静音、「search_audio_image」→语音搜索；混淆的 ID（「0_resource_name_obfuscated」「b6q」）没有命中返回 None。
    ID 的最后一段按下划线和驼峰拆词，去掉 image/btn/view 这类噪声词，第一个命中的词起名；同时有 search 和 audio/voice/mic 叫「语音搜索」。"""
    tail = (rid or "").split("/")[-1]
    if not tail or "obfuscated" in tail:
        return None
    words = [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", tail.replace("_", " "))]
    words = [w for w in words if w not in _RID_NOISE]
    if not words:
        return None
    if "search" in words and any(w in words for w in ("audio", "voice", "mic")):
        return "语音搜索"
    for w in words:
        if w in _RID_WORD_MAP:
            return _RID_WORD_MAP[w]
    return None


def name_rid_icons(nodes):
    """没名字的可点控件（没有文字、描述，子树里也没有字）在候选表里整个被丢掉，Jev 看不到——广告右上角的关闭叉、视频的静音、弹幕开关、语音搜索都是这样
    （2026-10-12 体检：B 站 4 个、知乎 4 个、浏览器 1 个）。资源 ID 没混淆的 App，按 ID 里的英文词起名（见 rid_icon_name）；起名后走正常的黑名单和闸门
    （「删除」是 HARD、「发送」「点赞」是 SOFT）。ID 混淆的、没命中的照旧不管（小红书的弹窗关闭叉：靠 local_dismiss 按返回收）。返回 nodes，起了名的节点 desc 被填上、rid_named=True。"""
    kids = {}
    for i, n in enumerate(nodes):
        kids.setdefault(n["parent"], []).append(i)

    def sub_has_text(i):
        st = list(kids.get(i, []))
        while st:
            j = st.pop()
            if nodes[j]["visible"] and _name(nodes[j]):
                return True
            st.extend(kids.get(j, []))
        return False

    for i, n in enumerate(nodes):
        if not (n["clickable"] or n["checkable"]) or n["editable"] or not n["visible"] or _name(n) or not n["rid"]:
            continue
        nm = rid_icon_name(n["rid"])
        if nm and not sub_has_text(i):
            n["desc"], n["rid_named"] = nm, True
    return nodes


_SEARCH_RID = re.compile(r"(?i)search[_:\- ]?(bar|box|input|field|edit|container|view)|(^|[_:/])query|text_?switcher")
_SEARCH_SKIP = re.compile(r"(?i)搜索|search|语音|取消|返回|扫|相机|camera|拍|关闭|清除|clear|voice|mic")


TOAST_RE = re.compile(r"再按一次|再按一下|再次按|再点一次.{0,6}退出|再滑一次|双击.{0,4}退出|press (?:back )?again", re.I)  # 「再按一次退出」这类转瞬即逝的提示（nav.settle 用它抓提示）；它不是能点的控件，不进候选


_DURATION = re.compile(r"\d{1,2}:\d{2}(:\d{2})?")


def duration_name(nm):
    """相册里视频缩略图没有名字，只有右下角的时长小字「0:05」；候选就叫「0:05」，Jev 看不出是视频、和顶上的「视频」筛选标签对半分（0.51/0.44，
    小红书发布选相册视频，2026-10-12）。名字整个就是时长的叫「视频缩略图 0:05」。"""
    return f"视频缩略图 {nm}" if _DURATION.fullmatch(nm) else nm


def name_search_boxes(nodes):
    """搜索栏里的「提示词」（知乎首页轮播的热搜词「数据分析ai工具」、结果页里当前的搜索词「男子国庆被排7天班未去遭开除」）在候选表里只叫提示词本身，
    Jev 看着是一条热点内容，不知道它就是搜索框；右边红色的「搜索」按钮名字带「搜索」反而被选中，搜的是提示词不是要搜的字（2026-10-12 知乎，go 搜 SPSS 两次都点了它）。
    认法：可点、可见、不是输入框的节点，自己的 ID 或三层以内的上级 ID 像搜索栏（search_bar/search_box/query_container/text_switcher），上级是一条栏（高度 < 屏高 10%），
    名字里没有搜索/语音/取消/返回这类按钮词；名字前面加「搜索栏：」。ID 混淆的 App（小红书、抖音）不命中，照旧。"""
    W, H = screen_size(nodes)
    for i, n in enumerate(nodes):
        if not (n["clickable"] and n["visible"]) or n["editable"]:
            continue
        nm = _name(n)
        if not nm or _SEARCH_SKIP.search(nm) or nm.startswith("搜索栏"):
            continue
        hit, j, k = False, i, 0
        while j is not None and j >= 0 and k < 4:
            m = nodes[j]
            if m["rid"] and _SEARCH_RID.search(m["rid"]) and m["h"] < 0.1 * H:
                hit = True
                break
            j, k = m["parent"], k + 1
        if hit:
            f = "text" if n["text"] else "desc" if n["desc"] else "hint"
            n[f] = "搜索栏：" + nm
            n["search_box"] = True
    return nodes


def screen_size(nodes):
    """视图树根节点（depth 0）的右下角 = 屏幕大小；纯 OCR 伪节点没有根节点时问真实屏幕尺寸（不再退回写死的 1080x2400，
    主力机 1220x2712 下 y>=2400 或 x>=1080 的控件会被当成屏外丢掉：底栏、右侧点赞评论图标都看不见）。"""
    roots = [n for n in nodes if n["depth"] == 0]
    if roots:
        return max(n["x"] + n["w"] for n in roots), max(n["y"] + n["h"] for n in roots)
    return P.screen_size()


def _s(v):
    """像素容差按屏幕宽度换算（基准 1080 宽）：状态栏高度、图标对齐误差这类。"""
    return round(v * P.screen_size()[0] / P.REF_W)


def _onscreen(n, W, H):
    if not n["visible"] or n["w"] <= 0 or n["h"] <= 0:
        return False
    if n["y"] + n["h"] <= _s(120):  # 状态栏条（通知图标、时间、信号），不是页面内容
        return False
    if not n["cls"] and (n["text"] or n["desc"]).endswith("通知："):  # 状态栏通知图标的占位节点，应用转场时会漏到这里
        return False
    cx, cy = n["x"] + n["w"] // 2, n["y"] + n["h"] // 2
    return 0 <= cx < W and 0 <= cy < H


def _pos(cx, cy, W, H):
    v = "顶部" if cy < 0.15 * H else "上部" if cy < 0.4 * H else "中部" if cy < 0.7 * H else "下部" if cy < 0.88 * H else "底部"
    return f"{v} 横{round(100 * cx / W)}%"


def _reading_key(c):
    """阅读顺序（给 Jev 的清单顺序）：按控件的上沿、再按横向位置排，不按中心。两列瀑布流的卡片高度不一样，中心高低是随机的，
    左右两张顶对齐的卡片按中心排会让右边那张排在前面，目标「打开第一条笔记」在两张之间摇摆（目标信心 0.69/0.71，小红书搜索结果，2026-10-12 全量回归）。"""
    r = c.get("rect")
    return ((r[1] if r and c["kind"] != "text" else c["cy"]) // 60, c["cx"])


def candidates(nodes, include_toggles=False, keep_containers=False):
    """返回 (候选列表, W, H)。候选：{key, kind, name, cx, cy, pos}。keep_containers：保留「合成名字、里面装着两个以上别的候选」的大容器
    （长按评论、长按一条消息要的就是整行；平时点容器中心没有意义，去掉）。"""
    W, H = screen_size(nodes)
    kids = {}
    for i, n in enumerate(nodes):
        kids.setdefault(n["parent"], []).append(i)

    def subtree_text(i, limit=50):
        out, stack = [], list(reversed(kids.get(i, [])))
        while stack and sum(len(x) for x in out) < limit:
            j = stack.pop()
            c = nodes[j]
            if c["visible"]:
                nm = _name(c)
                if nm and nm not in out:
                    out.append(nm)
            stack.extend(reversed(kids.get(j, [])))
        return " ".join(out)[:limit]

    def ctl_ancestor(i, hops=6):
        p = nodes[i]["parent"]
        while p >= 0 and hops:
            a = nodes[p]
            if a["clickable"] or a["checkable"] or a["editable"]:
                return p
            p, hops = a["parent"], hops - 1
        return -1

    def is_sel(i, depth=3):
        """控件自己或它子树里（最多 3 层）有 selected 标志：抖音搜索结果的「综合」标签选中时，Button 自己 selected=true，外面的 ActionBar$Tab 容器也是。
        没这个信息 Jev 分不清「已经在用户标签」和「还没切」，切到用户标签的目标在第一步有时被判成 DONE（信心 0.44，2026-10-10 中文基准）。"""
        if nodes[i].get("sel"):
            return True
        return depth > 0 and any(is_sel(j, depth - 1) for j in kids.get(i, []) if nodes[j]["visible"])

    cands, seen, covered = [], set(), set()
    for i, n in enumerate(nodes):
        if "systemui" in n["rid"] or not _onscreen(n, W, H):
            continue
        is_ctl = n["clickable"] or n["checkable"] or n["editable"]
        if not is_ctl:
            continue
        own = _name(n)
        nm = duration_name(own or subtree_text(i))
        if nm and len(nm) <= 24 and TOAST_RE.search(nm):  # 抖音相机页的「再按一次退出拍摄页」是返回键弹出的提示，视图常驻在树里；列成候选会和真正的「关闭」叉抢目标概率（0.58/0.37，2026-10-12 全量回归）
            continue
        if not nm and n["editable"]:
            nm = "(输入框)"
        if not nm:
            continue
        kind = "input" if n["editable"] else "switch" if (n["checkable"] or n["cls"] in ("Switch", "CheckBox", "ToggleButton")) else "button"
        cx, cy = n["x"] + n["w"] // 2, n["y"] + n["h"] // 2
        k = (nm, cx // 20, cy // 20)
        if k in seen:
            continue
        seen.add(k)
        covered.add(i)
        cands.append({"idx": i, "kind": kind, "name": nm[:50], "cx": cx, "cy": cy, "pos": _pos(cx, cy, W, H), "synth": not own,
                      "rect": (n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"]), "sel": is_sel(i), "search_box": bool(n.get("search_box"))})
    # 同名、一个框整个套在另一个框里（外层可点容器 + 里面的可点文字，知乎首页搜索栏的 query_container 和 text_switcher）：留里层。
    # 留两个 Jev 把概率对半分（0.52/0.48），目标信心过不了 0.7 的闸，选对了也被交回（2026-10-12）
    def nested(c, d):
        (a0, b0, a1, b1), (x0, y0, x1, y1) = c["rect"], d["rect"]
        return d is not c and c["name"] == d["name"] and a0 <= x0 + 2 and b0 <= y0 + 2 and a1 >= x1 - 2 and b1 >= y1 - 2 and (a1 - a0) * (b1 - b0) > (x1 - x0) * (y1 - y0)
    cands = [c for c in cands if not any(nested(c, d) for d in cands)]
    # 合成名字的大容器（里面装着两个以上别的候选）不要，点容器中心没有意义
    def inside(c, d):
        x0, y0, x1, y1 = c["rect"]
        return d is not c and x0 <= d["cx"] <= x1 and y0 <= d["cy"] <= y1
    if not keep_containers:
        # 数「里面装着的候选」只数名字真的并进了容器名字的（≥2 个字）：搜索结果左上角被顶栏盖住一半的卡片，框往上伸到顶栏底下，
        # 顶栏的「全部」「用户」标签落在它的框里，被数成「装着两个以上候选」，整张卡片被当大容器丢掉，「打开标题为X的笔记」只能滚动（小红书，2026-10-12 互动实测 5 次）
        cands = [c for c in cands if not (c["synth"] and sum(1 for d in cands if inside(c, d) and len(d["name"]) >= 2 and d["name"] in c["name"]) >= 2)]
    # 兜底：没标可点、也没有可点祖先的短文字（有些 App 不设 clickable）
    covered_names = {c["name"] for c in cands}
    for i, n in enumerate(nodes):
        if "systemui" in n["rid"] or not _onscreen(n, W, H) or n["clickable"] or n["checkable"] or n["editable"]:
            continue
        nm = duration_name(_name(n))
        if nm and len(nm) <= 24 and TOAST_RE.search(nm):
            continue
        # 抖音的描述自己带角色词「…按钮」：没标可点也是按钮，名字再长也留（直播列表第一间「1VS2第二阶持续（有课）按钮」16 个字被 14 字上限丢了，
        # 「第一间直播」只剩第二间可选，2026-10-12 直播间体检）
        if not nm or len(nm) > (60 if n.get("vt_src") == "ocr补充" or nm.endswith("按钮") else 14) or nm in covered_names or ctl_ancestor(i) >= 0:
            continue
        if not re.search(r"\w", nm):  # 纯符号（OCR 把图标认成「◎」「〉」「>」）不是能叫得出名字的目标
            continue
        if len(nm) == 1 and nm.isascii() and n["x"] > 0.88 * W:  # 通讯录右边缘的字母索引条 A B C…（OCR 一个一个读出来）：不是能点的目标
            continue
        cx, cy = n["x"] + n["w"] // 2, n["y"] + n["h"] // 2
        k = (nm, cx // 20, cy // 20)
        if k in seen:
            continue
        seen.add(k)
        cands.append({"idx": i, "kind": "text", "name": nm[:50] if n.get("vt_src") == "ocr补充" else nm, "cx": cx, "cy": cy, "pos": _pos(cx, cy, W, H)})
    # 文字兜底出来的碎片：它的字整个包含在同一行另一个候选的名字里（OCR 把「赛普」和「赛普健身教练培训学院 粉丝指数…」读成两段），留长的（头像上的字和昵称行差不到 60 像素，行距 200 以上）。
    # 留两个 Jev 把概率分成 0.66/0.28，目标信心过不了 0.7 的闸，选对了也被交回（抖音搜索「用户」标签，打开第一个用户，2026-10-12）
    cands = [c for c in cands if not (c["kind"] == "text" and any(d is not c and len(d["name"]) > len(c["name"]) and c["name"] in d["name"] and abs(d["cy"] - c["cy"]) <= _s(60) for d in cands))]
    if not include_toggles:
        hidden = [c for c in cands if c["kind"] in ("switch", "input")]
        cands = [c for c in cands if c["kind"] not in ("switch", "input")]
    else:
        hidden = []
    # 优先可点的，再按从上到下、从左到右；超过上限截掉文字兜底的
    cands.sort(key=lambda c: (c["kind"] == "text", c["cy"] // 60, c["cx"]))
    cands = cands[:MAX_CANDS]
    cands.sort(key=_reading_key)
    for j, c in enumerate(cands, 1):
        c["key"] = f"e{j}"
    return cands, W, H, hidden


def fingerprint(cands):
    return {c["name"] for c in cands}


def page_fp(nodes, skeleton=False):
    """整页指纹：屏幕内所有带字节点的文字集合（不只是控件）。只看控件名会漏掉列表、信息流内容的变化
    （实测：抖音搜索结果切到『用户』标签，标签栏和筛选条没变，只是下面的列表换了，旧指纹判成没变化）。
    skeleton=True 且是融合读屏（节点带 vt_src）时只取视图树的可点击框的名字：视频流上弹幕、字幕一直在变，整页指纹永远「变了」，
    点头像进主页时转场还没开始就被判成「页面已变化」，下一步拿着旧页面的清单点了旧坐标（2026-10-10 真机：取消关注流程第 2 步）。"""
    W, H = screen_size(nodes)
    out = set()
    if skeleton and any("vt_src" in n for n in nodes):
        nodes = [n for n in nodes if "vt_src" in n]
    elif skeleton and _dynamic:
        # 动态 App（apps.json 标了 "dynamic"，抖音、快手：满屏弹幕、字幕、点赞数在变）：非融合的无障碍树读屏也只比可点击的控件，
        # 不比满屏的文字，也不比纯数字（点赞数、时间码）——否则骨架永远「变了」，settle 在转场还没开始就收了
        nodes = [n for n in nodes if n["clickable"] and not re.fullmatch(r"[\d.,万亿:：/\s]*", _name(n) or "")]
    for n in nodes:
        if "systemui" in n["rid"] or not _onscreen(n, W, H):
            continue
        nm = _name(n)
        if nm:
            out.add(nm[:40])
    return out


def similarity(a, b):
    if not a and not b:
        return 1.0
    return len(a & b) / max(1, len(a | b))


def describe(c):
    return f'{c["kind"]}: {c["name"]} [{c["pos"]}]'


def page_lines(nodes, max_len=60):
    """给『读页面内容』用的逐行视图（ph.py look）：按阅读顺序列出屏幕内、可见、有字的节点。
    可点的行前面加 ▸（节点自己可点，或最近 6 层祖先可点）；父子节点同一段字只留一次；没字的可点按钮用子树文字当名字；
    长文字截到 max_len；状态栏、屏外页、隐藏对话框（visible=false）都不出现。返回 (行列表, 原始节点数)。"""
    W, H = screen_size(nodes)
    kids = {}
    for i, n in enumerate(nodes):
        kids.setdefault(n["parent"], []).append(i)

    def clickable_up(i, hops=6):
        j = i
        while j >= 0 and hops >= 0:
            a = nodes[j]
            if a["clickable"] or a["checkable"] or a["editable"]:
                return True
            j, hops = a["parent"], hops - 1
        return False

    def subtree_text(i, limit=40):
        out, stack = [], list(reversed(kids.get(i, [])))
        while stack and sum(len(x) for x in out) < limit:
            j = stack.pop()
            c = nodes[j]
            if c["visible"]:
                nm = _name(c)
                if nm and nm not in out:
                    out.append(nm)
            stack.extend(reversed(kids.get(j, [])))
        return " ".join(out)[:limit]

    lines, last_txt, seen_sub, recent = [], None, set(), []
    armed = False
    for i, n in enumerate(nodes):
        if "systemui" in n["rid"] or not _onscreen(n, W, H):
            continue
        nm = _name(n)
        ctl = n["clickable"] or n["checkable"] or n["editable"]
        if not nm and ctl:
            nm = subtree_text(i)
            if nm in seen_sub:
                continue
            seen_sub.add(nm)
        if not nm:
            continue
        if nm == last_txt or any(nm in r for r in recent):
            continue  # 父子节点同一段文字，或已经包含在前面几行里（如「1742粉丝」后面又来「1742」「粉丝」）
        if recent and "，" in recent[-1] and re.fullmatch(r"\d{2}-\d{2}", nm):
            continue  # 描述版已经带了日期，单独的「09-07」是重复
        if recent and "，" in recent[-1] and " " in nm:
            # 小红书消息列表：每个会话有两份，先是无障碍描述「名字，，1条未读，预览，日期」，紧接着是文字拼接「名字 日期 预览 1」。
            # 第二份的名字和上一份的第一段完全一样就丢掉（描述版带「N条未读」，信息更全）
            first_a, first_b = recent[-1].split("，")[0].strip(), nm.split(" ")[0].strip()
            if len(first_b) >= 2 and first_a == first_b:
                continue
        mark = "▸" if clickable_up(i) else " "
        if recent and len(recent[-1]) >= 8 and recent[-1] in nm and lines:
            # 上一行是被截短的合成名字，这一行是完整的同一段文字：用完整的替换上一行
            lines.pop()
            recent.pop()
            if lines and False:
                pass
        last_txt = nm
        recent = (recent + [nm])[-4:]
        tag = "输入框" if n["editable"] else "开关" if (n["checkable"] or n["cls"] in ("Switch", "CheckBox", "ToggleButton")) else ""
        txt = nm if len(nm) <= max_len else nm[:max_len] + "…"
        lines.append(f"{mark}{'[' + tag + ']' if tag else ''}{txt}")
        # 抖音私信页：会话页盖在消息列表上面，列表的节点也都标成可见，排在会话页后面（实测：17 行会话后面拖 22 行列表）。
        # 会话页以「输入框 → 语音 → 表情 → 更多面板」收尾，输入框之后第一个「更多面板」之后的行都是被盖住的列表，不要。
        if tag == "输入框":
            armed = True
        elif armed and nm == "更多面板":
            break
    return lines, len(nodes)


if __name__ == "__main__":
    nodes, t = dump()
    if nodes is None:
        print(f"读不到界面树（等了 {t:.1f}s）")
        if not P.PC.mobilecli():
            print(P.PC.MOBILECLI_HINT)
        sys.exit(1)
    cands, W, H, hidden = candidates(nodes)
    print(f"[读树 {t:.2f}s | 原始节点 {len(nodes)} → 候选 {len(cands)}（另有开关/输入框 {len(hidden)} 个默认不给）| 屏幕 {W}x{H}]")
    for c in cands:
        print(f'{c["key"]}\t{describe(c)}\t({c["cx"]},{c["cy"]})')
