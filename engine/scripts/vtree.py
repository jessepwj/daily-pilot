#!/usr/bin/env python3
"""vtree：读前台 App 的「视图树」（adb shell dumpsys activity top），无障碍树读不到时的旁路。

为什么有它（2026-10-10 实测，知识库《手机自动化实测边界与数据》16.10）：
  - 微信分身的无障碍树恒空，只能 OCR（只认文字，认不出图标，也看不出哪块能点）。
  - 但 `dumpsys activity --user 999 top` 能读出微信分身整棵视图树：0.05 到 0.2 秒，每个视图有类名、可见性、「可点击」标志、框、资源 ID。
    视图树里**没有文字**，所以文字仍靠 OCR；这里把「可点击的框」和 OCR 文字融合：框里有文字就用文字当名字，没文字的是图标，用资源 ID 对照表命名。
  - 弹窗（PopupWindow）、对话框（Dialog）是另一个窗口，**不在**这份视图树里：它们在前台时视图树只剩底下那一页，必须退回纯 OCR，否则会把底下的控件当成能点的。
  - 框的坐标是按嵌套关系把父级偏移累加出来的，视图树里没有滚动偏移。抖音首页视频流（RTViewPager 翻页容器）靠 pager_cls 校正：缓存三页取中间页摆回原点、丢邻页
    （16.10 里「抖音坐标偏、没走通」是取错了树：dumpsys 里任务栈有多棵 DecorView，前台是最后一棵可见的，已改）。只对 apps.json 里带 "vtree" 配置的 App 启用。
  - 同一窗口里的浮层（抖音评论面板）关掉后视图还留在树里，视图树判不出，靠 cfg["overlay_ocr"]（OCR 里有面板才有的字）退回纯 OCR。

用法（独立调试）：python3 scripts/vtree.py [用户号]    打印当前前台可点击的框
"""
import json, os, re, subprocess, sys, time

# 视图行：缩进 + 类名{哈希 标志9位 标志8位 左,上-右,下 [#id app:id/名] ...}
_LINE = re.compile(r"^(\s*)(\S+?)\{[0-9a-f]+ (\S{9}) (\S{8}) (-?\d+),(-?\d+)-(-?\d+),(-?\d+)(.*?)\}?\s*$")
_RID = re.compile(r"app:id/(\w+)")
EDIT_WORDS = ("EditText", "WeEditText", "AutoCompleteTextView")


def _start_index(L):
    """选哪一棵 DecorView 子树：任务栈里常有好几个活动（实测抖音：别的 App 的旧活动排在前面，前台这棵排最后、标志首字母 V）：
    取最后一棵可见的，都不可见就取第一棵；一棵都没有返回 None。"""
    decor = [i for i, l in enumerate(L) if "DecorView{" in l]
    if not decor:
        return None
    start = decor[0]
    for i in decor:
        m0 = _LINE.match(L[i])
        if m0 and m0.group(3)[0] == "V":
            start = i
    return start


_ACT = re.compile(r"^\s*ACTIVITY (\S+?)/")
_FOCUS_PKG = re.compile(r"\bu\d+ ([\w.]+)/")


def tree_owner(text):
    """parse 会取的那棵视图树属于哪个包（它前面最近的「ACTIVITY 包名/活动」行）；找不到返回 ""。"""
    L = text.splitlines()
    start = _start_index(L)
    if start is None:
        return ""
    for i in range(start, -1, -1):
        m = _ACT.match(L[i])
        if m:
            return m.group(1)
    return ""


def parse(text, pager_cls=()):
    """把 dumpsys activity top 的输出解析成视图列表（只取第一个 DecorView 子树，即活动自己的窗口）。
    返回 (views, W, H)；找不到视图树返回 ([], 0, 0)。每个 view：
      cls 类名、rid 资源名（没有为空）、box 绝对坐标 (x0,y0,x1,y1) 且已按祖先框裁剪、vis 自己和所有祖先都可见、
      clickable 可点击标志、edit 是不是输入框类、depth 缩进。"""
    L = text.splitlines()
    start = _start_index(L)
    if start is None:
        return [], 0, 0
    views, stack, W, H = [], [], 0, 0
    skip_ind = None  # 非当前页的整棵子树：跳过（见下面翻页容器的说明）
    cur_page = None
    if pager_cls:
        # 先找翻页容器里缓存的几页，定哪一页是当前页。ViewPager 一般缓存「上一页、当前页、下一页」三页，当前页是中间那页；
        # 开头只有两页（当前页在最前），第二组标志最后一位 D（正在重绘）只在两页时用来判断（视频暂停时当前页也没有 D，邻页预加载时邻页可能有 D，所以三页时不信它）
        pages = []
        for i in range(start, len(L)):
            mm = _LINE.match(L[i])
            if mm and mm.group(2).split(".")[-1] in pager_cls:
                pages.append((i, mm.group(4)[-1] == "D", int(mm.group(6))))
        if len(pages) >= 3:
            cur_page = pages[len(pages) // 2][0]
        elif pages:
            dd = [pg for pg in pages if pg[1]]
            top = [pg for pg in pages if pg[2] == 0]
            cur_page = (dd[0] if len(dd) == 1 else top[0] if top else pages[-1])[0]
    for idx_line in range(start, len(L)):
        l = L[idx_line]
        m = _LINE.match(l)
        if not m:
            continue
        ind = len(m.group(1))
        if skip_ind is not None:
            if ind > skip_ind:
                continue
            skip_ind = None
        f1 = m.group(3)
        x0, y0, x1, y1 = (int(m.group(k)) for k in (5, 6, 7, 8))
        while stack and stack[-1]["ind"] >= ind:
            stack.pop()
        if not stack and views:
            break  # 第二棵树（别的窗口）：不要
        if stack:
            p = stack[-1]
            ax0, ay0 = p["ox"] + x0, p["oy"] + y0
            # 翻页容器（抖音视频流 RTViewPager）：视图树里没有滚动偏移，当前页的根视图会落在 N×页高 的位置（实测刷过几条后在 6663），
            # 整页的框全算偏。当前页的根视图带「已绘制」标志（第二组标志最后一位 D，没画的邻页没有）：把它摆回容器的原点
            if pager_cls and m.group(2).split(".")[-1] in pager_cls:
                if idx_line == cur_page:
                    ax0, ay0 = p["ox"], p["oy"]
                else:  # 邻页（上一条、下一条视频，缓存着）：整棵丢掉，不然摆回原点后会和当前页叠在同一块屏幕上
                    skip_ind = ind
                    continue
            vis = p["vis"] and f1[0] == "V"
            clip = p["clip"]
        else:
            ax0, ay0 = x0, y0
            vis = f1[0] == "V"
            clip = None
            W, H = x1 - x0, y1 - y0
        ax1, ay1 = ax0 + (x1 - x0), ay0 + (y1 - y0)
        box = (ax0, ay0, ax1, ay1)
        if clip is not None:
            box = (max(box[0], clip[0]), max(box[1], clip[1]), min(box[2], clip[2]), min(box[3], clip[3]))
        rid = _RID.search(m.group(9))
        v = {"cls": m.group(2).split(".")[-1], "rid": rid.group(1) if rid else "", "box": box, "vis": vis,
             "clickable": f1[6] == "C", "edit": any(w in m.group(2) for w in EDIT_WORDS), "ind": ind,
             "ox": ax0, "oy": ay0, "clip": box,
             "sel": m.group(4)[2] == "S" or m.group(4)[5] == "A"}  # 第二组标志：R F S P H A I D，第 3 位 S = selected，第 6 位 A = activated（选中的标签、单选按钮）
        stack.append(v)
        views.append(v)
    return views, W, H


def focus_is_main_window(focus_line, user=None):
    """前台窗口必须是活动自己的主窗口：PopupWindow、Dialog、输入法窗口在前台时，视图树里没有它们，不能用。"""
    if not focus_line:
        return False
    if "PopupWindow" in focus_line or "Dialog" in focus_line or "InputMethod" in focus_line:
        return False
    if user is not None and f"u{user} " not in focus_line:
        return False
    return "/" in focus_line  # 活动窗口形如 u999 com.tencent.mm/com.tencent.mm.ui.LauncherUI


# 只导前台那一个活动（dumpsys activity <组件>），不导整个任务栈（dumpsys activity top）。2026-10-30 实测主力机：`top` 会把任务栈里每个任务的最上层活动都导一遍，
# 后台的抖音（SplashActivity，进程冻结着）导不出来，dumpsys 干等 5 秒报「Failure while dumping the activity: java.io.IOException: Timeout」，
# 每次读视图树都白等 5.5 秒（读屏 1.2 秒 → 5.8 秒；之前归因成「抖音占 CPU」不准，真因是这个超时）；只导前台活动 0.1 到 0.3 秒，不受后台 App 影响，也不用动抖音。
# 前台窗口行里有用户号和组件名（Window{xxx u0 com.tencent.mm/com.tencent.mm.ui.LauncherUI}）；是弹窗/对话框（没有斜杠的名字）时不导，后面本来就判不可用。
# PHONELAB_VT_FULL=1 回到老办法（事后归因用）；快办法没导出视图时也自动退回老办法。
# 取焦点窗口那一行：优先取不是 null 的。快通道 plfd 的截图镜像是一块虚拟屏，dumpsys window 里会多出一行排在前面的 mCurrentFocus=null（2026-10-31 实测：
# 开着镜像时旧写法 head -1 取到它，读树一律判「前台是弹窗」退回纯 OCR，图标全丢）；真实屏焦点确实是 null（转场）时仍取到 null 那行，行为和以前一样。
_FOCUS_LINE_SH = "w=$(dumpsys window | grep mCurrentFocus); f=$(echo \"$w\" | grep -v '=null' | head -1); [ -z \"$f\" ] && f=$(echo \"$w\" | head -1); "
_FOCUS_CMD = (_FOCUS_LINE_SH + "echo \"$f\"; "
              "u=$(echo \"$f\" | sed -n 's/.* u\\([0-9]*\\) .*/\\1/p'); c=$(echo \"$f\" | sed -n 's/.* u[0-9]* \\([^ ]*\\/[^ ]*\\)}.*/\\1/p'); "
              "[ -n \"$c\" ] && dumpsys activity --user ${u:-0} \"$c\"")


def read(adb, user=None, pager_cls=()):
    """adb：函数，参数是一条 shell 命令字符串，返回 stdout。返回 dict：ok、why、views、W、H、dt、focus。"""
    t = time.time()
    full = _FOCUS_LINE_SH + "echo \"$f\"; dumpsys activity " + (f"--user {user} " if user is not None else "") + "top"
    cmd = full if os.environ.get("PHONELAB_VT_FULL") == "1" else _FOCUS_CMD
    try:
        out = adb(cmd)
        if cmd is not full and "DecorView{" not in out and "mCurrentFocus" in out and focus_is_main_window(out.splitlines()[0] if out.strip() else "", user):
            out = adb(full)   # 快办法没导出视图树（这台手机的 dumpsys 不认组件名之类）：退回导整个任务栈
    except Exception as e:  # 超时等
        return {"ok": False, "why": f"读视图树失败：{type(e).__name__}", "views": [], "W": 0, "H": 0, "dt": time.time() - t, "focus": ""}
    first = out.splitlines()[0] if out.strip() else ""
    focus = first if "mCurrentFocus" in first else ""
    dt = time.time() - t
    if not focus_is_main_window(focus, user):
        return {"ok": False, "why": "前台是弹窗/对话框/别的窗口，视图树里没有它", "views": [], "W": 0, "H": 0, "dt": dt, "focus": focus}
    views, W, H = parse(out, pager_cls)
    if not views:
        return {"ok": False, "why": "没读到视图树", "views": [], "W": 0, "H": 0, "dt": dt, "focus": focus}
    # 树必须属于前台 App：主力机上 dumpsys activity top 会因为最近任务里某个 App 卡住（Failure while dumping the activity: Timeout）输出被截断，
    # 前台 App 的树没出来，这时 parse 会取到别的 App（实测 GPSLogger）的树，read() 还报 ok。核对不上就当读树失败，调用方走文字识别。
    fm, owner = _FOCUS_PKG.search(focus), tree_owner(out)
    if fm and owner and fm.group(1) != owner:
        return {"ok": False, "why": f"读到的视图树属于 {owner}，前台是 {fm.group(1)}（dumpsys 被截断，不用）", "views": [], "W": 0, "H": 0, "dt": dt, "focus": focus}
    return {"ok": True, "why": "", "views": views, "W": W, "H": H, "dt": dt, "focus": focus}


def _inside(a, b, tol=2):
    """框 a 在框 b 里面（b 不是 a 自己）。"""
    return b is not a and a["box"][0] >= b["box"][0] - tol and a["box"][1] >= b["box"][1] - tol and a["box"][2] <= b["box"][2] + tol and a["box"][3] <= b["box"][3] + tol


def clickable_boxes(views, W, H, cfg=None, max_area=0.55):
    """屏幕内可见、可点击（或输入框）的叶子框，已清掉这些噪声：
    - 太大的容器（面积超过屏幕 55%）；里面装着两个以上别的可点框的容器；
    - cfg["skip_classes"]：这个 App 里「标了可点击但我们不想让决策模型看到」的类（微信会话页每个气泡、头像都是可点击的，约 20 个）；
    - cfg["skip_rids"]：按资源 ID 跳过（例如微信主页上看不见的 actionbar_up_indicator）；
    - 完全相同的框只留一个（微信输入框有两层同框的 EditText）；
    - 被后面画的可点击框盖住的部分：后画的在上层，若它盖满本框的整个宽度，本框的纵向范围要扣掉被盖的部分，扣完不足 8 像素就丢掉
      （微信列表最后一行被底部标签栏盖住一半，点中心会点到标签栏）；
    - 外框里恰好只有一个无文字的内框（微信顶栏的搜索、加号：外面一个 130 宽的点击区，里面一个图标）：合成一个框，资源 ID 带上内框的。
    返回的每项多一个 rids（外框、内框的资源 ID 列表，按这个顺序查对照表）。"""
    cfg = cfg or {}
    skip_c, skip_r = set(cfg.get("skip_classes", [])), set(cfg.get("skip_rids", []))
    out = []
    for v in views:
        if not v["vis"] or not (v["clickable"] or v["edit"]) or v["cls"] in skip_c or v["rid"] in skip_r:
            continue
        x0, y0, x1, y1 = v["box"]
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
        if x1 - x0 < 8 or y1 - y0 < 8 or (x1 - x0) * (y1 - y0) > max_area * W * H:
            continue
        out.append(dict(v, box=(x0, y0, x1, y1), rids=[v["rid"]] if v["rid"] else [], obox=(x0, y0, x1, y1)))
    # 完全相同的框只留一个（输入框优先）
    seen, uniq = {}, []
    for o in out:
        k = o["box"]
        if k in seen:
            if o["edit"] and not seen[k]["edit"]:
                uniq[uniq.index(seen[k])] = o
                seen[k] = o
            else:
                seen[k]["rids"] += [r for r in o["rids"] if r not in seen[k]["rids"]]
            continue
        seen[k] = o
        uniq.append(o)
    out = uniq
    # 容器：里面有两个以上别的可点框
    out = [o for o in out if sum(1 for p in out if _inside(p, o)) < 2]
    # 后画的可点框在上层：本框中心那一列被它们盖住的纵向范围扣掉，剩下最长的一段当作能点的部分，不足 8 像素就丢掉
    # （微信列表最后两行被底部标签栏盖住：点它们的中心会点到标签栏）。不算和本框互相嵌套的框。
    res = []
    for oi, o in enumerate(out):
        x0, y0, x1, y1 = o["box"]
        cx = (x0 + x1) // 2
        cov = sorted((max(p["box"][1], y0), min(p["box"][3], y1)) for p in out[oi + 1:]
                     if not (_inside(p, o) or _inside(o, p)) and p["box"][0] <= cx <= p["box"][2] and p["box"][1] < y1 and p["box"][3] > y0)
        free, cur = [], y0
        for ca, cb_ in cov:
            if ca > cur:
                free.append((cur, ca))
            cur = max(cur, cb_)
        if cur < y1:
            free.append((cur, y1))
        if not free:
            continue
        fa, fb = max(free, key=lambda t: t[1] - t[0])
        if fb - fa >= 8:
            res.append(dict(o, box=(x0, fa, x1, fb)))
    # 外框里恰好只有一个无文字内框：合成一个（以外框为准，资源 ID 列表带上内框的）。
    # cfg["no_merge_rids"] 里的内框不合并、也不丢（抖音头像框里的「关注」小加号：头像和关注是两个动作）
    nm = set(cfg.get("no_merge_rids", []))
    final = []
    for o in res:
        inner = [p for p in res if _inside(p, o)]
        if len(inner) == 1 and not o["edit"] and not inner[0]["edit"] and not (nm & set(inner[0]["rids"])):
            o = dict(o, rids=o["rids"] + [r for r in inner[0]["rids"] if r not in o["rids"]], merged=True)
        final.append(o)
    drop = {id(p) for o in res for p in res if _inside(p, o) and sum(1 for q in res if _inside(q, o)) == 1 and not o["edit"] and not p["edit"]
            and not (nm & set(p["rids"]))}
    out = [o for o in final if id(o) not in drop]
    # 框里（含自己）所有可见视图的类名：资源 ID 是混淆的、App 一升级就变，类名（DiggAnimationView 之类）更稳，fuse 里给图标起名时备查
    for o in out:
        ob = o["obox"]
        inside = [w for w in views if w["vis"] and w["box"][0] >= ob[0] - 2 and w["box"][1] >= ob[1] - 2
                  and w["box"][2] <= ob[2] + 2 and w["box"][3] <= ob[3] + 2 and w["box"][2] > w["box"][0] and w["box"][3] > w["box"][1]]
        o["classes"] = sorted({w["cls"] for w in inside})
        o["sel"] = any(w.get("sel") for w in inside)  # 框里有视图带 selected/activated 标志（微信底部标签：当前所在的那个）：候选标「(currently selected)」，Jev 就知道已经在这个标签上
    return out


def _tok_w(t):
    """估一段文字的相对宽度：汉字 1，其他字符 0.55，空格 0.35（只用来在一行里按比例切开，不求精确）。"""
    return sum(1.0 if ord(c) > 0x2E80 else 0.35 if c == " " else 0.55 for c in t)


def _stacked_rows(lines, box, W):
    """一个整行宽的框里有两行以上左对齐、行距很大（>= 1.6 倍行高）的短文字（<= 12 字）：返回这些行（从上到下），否则 None。
    列表项里「标题加副标题」的行距很小（< 1 倍行高），不会被切。"""
    x0, y0, x1, y1 = box["box"]
    if box["edit"] or len(lines) < 2 or (x1 - x0) < 0.8 * W:
        return None
    ls = sorted(lines, key=lambda n: n["y"])
    if any(len(n["text"]) > 12 or " " in n["text"].strip() for n in ls):
        return None
    for a, b in zip(ls, ls[1:]):
        if abs(a["x"] - b["x"]) > 50 or b["y"] - (a["y"] + a["h"]) < 1.6 * max(a["h"], b["h"]):
            return None
    return ls


def _split_merged(ocr_nodes, boxes):
    """OCR 常把并排的两三个标签读成一行（抖音顶栏「杭州 关注」、微信「听一听 看一看」），行中心只落进其中一个框，
    结果一个框叫「杭州 关注」、另一个框没字——Jev 会把「杭州 关注」当成「关注」标签（调试战役里中文目标「关注这个视频的作者」就这样被误导）。
    这里把这种行按空格切成几段，每段按字数比例估出位置；各段中心落进不同的框才切，落进同一个框的（「点赞数 3.6万」）保持原样。"""
    out = []
    for n in ocr_nodes:
        toks = n["text"].split()
        if len(toks) < 2 or n["w"] <= 0:
            out.append(n)
            continue
        tot = _tok_w(" ".join(toks))
        pieces, cum = [], 0.0
        wd = n.get("words") if n.get("words") and len(n["words"]) == len(toks) else None  # Vision 给的每段真实位置（ocr.swift）：标签间距大时按字数估会错位一个标签
        for k, t in enumerate(toks):
            tw = _tok_w(t)
            cx = (wd[k]["x"] + wd[k]["w"] / 2) if wd else n["x"] + n["w"] * (cum + tw / 2) / tot
            cum += tw + 0.35
            pieces.append((t, cx, tw))
        cy = n["y"] + n["h"] / 2
        where = []
        for t, cx, tw in pieces:
            cand = [b for b in boxes if b["box"][0] <= cx <= b["box"][2] and b["box"][1] <= cy <= b["box"][3]]
            where.append(min(cand, key=lambda b: (b["box"][2] - b["box"][0]) * (b["box"][3] - b["box"][1])) if cand else None)
        ids = [id(w) for w in where if w is not None]
        if len(set(ids)) < 2:
            out.append(n)
            continue
        # 相邻且落进同一个框（或都不在框里）的段并回去，再按组切
        groups = [[0]]
        for k in range(1, len(pieces)):
            same = (where[k] is None and where[k - 1] is None) or (where[k] is not None and where[k - 1] is not None and where[k] is where[k - 1])
            if same:
                groups[-1].append(k)
            else:
                groups.append([k])
        c2 = 0.0
        for g in groups:
            seg = " ".join(pieces[k][0] for k in g)
            sw = _tok_w(seg)
            m = dict(n)
            m["text"] = seg
            if wd:
                m["x"] = int(wd[g[0]]["x"])
                m["w"] = max(1, int(wd[g[-1]]["x"] + wd[g[-1]]["w"] - wd[g[0]]["x"]))
                m.pop("words", None)
            else:
                m["x"] = int(n["x"] + n["w"] * c2 / tot)
                m["w"] = max(1, int(n["w"] * sw / tot))
            c2 += sw + 0.35
            out.append(m)
    return out


_NC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scratch", "name_cache.json")
_nc = None


def _name_cache():
    global _nc
    if _nc is None:
        try:
            _nc = json.load(open(_NC_PATH, encoding="utf-8"))
        except Exception:
            _nc = {}
    return _nc


def _remember_name(cls, x, name):
    """记住固定位置标签的名字（抖音首页顶栏 直播 团购 杭州 关注 商城 推荐，视频背景下 OCR 常有一两个读不出来，变成「顶部标签N」，
    或者两个标签的字连在一起「关注商城，推荐」，2026-10-11 抽样 8 次里 6 次有错）。键是类名加横向位置（20 像素一格）。"""
    c = _name_cache()
    key = f"{cls}@{x // 20}"
    pk = "?" + key  # 待确认的新名字也存在文件里（每条命令是单独的进程）
    if c.get(key) != name:
        if key in c and c.get(pk) != name:  # 已有记录又读到不同的字：先放一边，连着读到两次才改（单次的多半是 OCR 噪声「杭州一关」）
            c[pk] = name
            _save_cache(c)
            return
        c.pop(pk, None)
        c[key] = name
        _save_cache(c)
    elif pk in c:
        c.pop(pk, None)
        _save_cache(c)


def _save_cache(c):
    try:
        json.dump(c, open(_NC_PATH, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass


def _recall_name(cls, x):
    return _name_cache().get(f"{cls}@{x // 20}")


def fuse(ocr_nodes, vt, cfg=None, W=None, H=None):
    """把 OCR 伪节点（只有文字）和视图树的可点击框融合成和 uiread.flatten 同格式的伪节点列表：
    - 框里有 OCR 文字 → 一个可点击节点，名字是框里的文字（从上到下、从左到右拼起来），点击用框中心；
    - 框里没文字 → 图标：名字用 cfg["icons"]（资源 ID 到中文名的对照表），查不到就叫「图标·ID」；输入框没文字就留空（uiread 会叫它「(输入框)」）；
    - 不在任何可点击框里的 OCR 文字 → 原样保留（不可点击的文字，uiread 里还会按短文字兜底成候选）。
    cfg["skip_if_text"]：{资源 ID: [出现这些文字就说明在主页]}，用来丢掉主页上看不见的返回框。"""
    cfg = cfg or {}
    if not (W and H):    # 视图树里有真实宽高（vt["W"]、vt["H"]）优先；都没有才问真实屏幕尺寸，不再退回写死的 1080x2400
        try:
            import phonelab as _P
            W, H = _P.screen_size()
        except Exception:
            W, H = 1080, 2400
    icons = cfg.get("icons", {})
    icls = cfg.get("icon_classes", {})  # 类名到名字的对照表（备用，资源 ID 对不上时按框里的视图类名起名）
    no_table = __import__("os").environ.get("PHONELAB_NO_ICON_TABLE") == "1"  # 试验用：假装 App 升级后对照表全部失效，图标都没名字（测 Jev-Omni 认图标的能力），生产不设
    if no_table:
        icons, icls = {}, {}
    pref = bool(cfg.get("prefix_mapped"))  # 有对照名又有 OCR 文字时，名字 = 对照名 + 空格 + 文字
    ocr_nodes = ocr_nodes or []
    # cfg["drop_text_in"]：这些类的可见视图所在区域里的 OCR 文字不要。抖音的弹幕是画在 DDanmakuComposeView 里的（顶部一条，视频画面上飘过的网友留言），
    # OCR 把每条弹幕读成一行文字，被当成「文字候选」混进清单，还会让整页指纹一直在变（2026-10-12）
    dm = [v["box"] for v in vt["views"] if v["vis"] and v["cls"] in cfg.get("drop_text_in", ()) and v["box"][2] > v["box"][0] and v["box"][3] > v["box"][1]]
    if dm:
        ocr_nodes = [n for n in ocr_nodes if not any(b[0] <= n["x"] + n["w"] / 2 <= b[2] and b[1] <= n["y"] + n["h"] / 2 <= b[3] for b in dm)]
    alltext = " ".join(n["text"] for n in ocr_nodes if n["y"] > 0.92 * (vt["H"] or H))  # 底部一行的字：用来认主页
    on_main = sum(1 for w in cfg.get("main_tabs", []) if w in alltext) >= 3
    skip_rids = list(cfg.get("skip_rids", [])) + (cfg.get("skip_rids_on_main", []) if on_main else [])
    boxes = clickable_boxes(vt["views"], vt["W"] or W, vt["H"] or H, dict(cfg, skip_rids=skip_rids))
    # cfg["chat_list_classes"]：微信主页是个翻页容器，四个标签页的视图都留在树里、都标着可见（位置按布局算，没有翻页位移）。不在「微信」标签时，聊天列表的行（每行 194 像素高，
    # 从 241 开始整齐排下去）还在树里标着可点击，和通讯录、发现、我这几页上的文字行错位：「听一听」「看一看」被一个框盖住、点到别的行（2026-10-12 查出，之前用叠行切分在补）。
    # 当前在哪个标签看底栏四个框里哪个带 selected 标志；不在第一个标签就把聊天列表的行丢掉，那几页的文字行由 OCR 当可点文字补上
    mt, cl = cfg.get("main_tabs"), cfg.get("chat_list_classes")
    if mt and cl:
        navs = sorted((b for b in boxes if b["rids"] and b["rids"][0] == cfg.get("nav_rid") and b["box"][1] > 0.85 * (vt["H"] or H)), key=lambda b: b["box"][0])
        cur = next((i for i, b in enumerate(navs) if b.get("sel")), None) if len(navs) == len(mt) else None
        if cur is not None and cur != 0:
            boxes = [b for b in boxes if b["cls"] not in cl]
    # cfg["feed_layer"]：{"classes": [...], "tabs": [...]}。底部一行的 OCR 字里认不出至少 2 个底栏字，说明视频流这一层被别的页面（个人主页、直播间、评论面板）盖住了，
    # 树里这一层的控件虽然标着可见，屏幕上没有，整类丢掉
    fl = cfg.get("feed_layer")
    if fl and sum(1 for w in fl["tabs"] if w in alltext) < 2:
        boxes = [b for b in boxes if b["cls"] not in fl["classes"]]
    # cfg["skip_narrow"]：{类名: 最小宽度}。比这窄的框不要（抖音首页顶部标签行最右边有个窄框是选中标签的下划线指示条，不是标签，按次序会被叫成「顶部标签7」）
    sn = cfg.get("skip_narrow", {})
    if sn:
        boxes = [b for b in boxes if not (b["cls"] in sn and (b["box"][2] - b["box"][0]) < sn[b["cls"]])]
    # cfg["ordered_names"]：同一个类的几个框按从左到右的次序起名（没有资源 ID 也没有文字时用）。值是名字列表（个数要和框数一致，抖音底栏 BottomTab 4 个：首页 朋友 消息 我），
    # 或带 {n} 的模板（抖音顶部标签「顶部标签{n}」）
    ordered, order_idx = ({} if no_table else cfg.get("ordered_names", {})), {}
    for cname in ordered:
        grp = sorted((b for b in boxes if b["cls"] == cname), key=lambda b: b["box"][0])
        for i, b in enumerate(grp):
            order_idx[id(b)] = (cname, i, len(grp))
    ocr_nodes = _split_merged(ocr_nodes, [b for b in boxes if not b["edit"] and (b["box"][2] - b["box"][0]) * (b["box"][3] - b["box"][1]) <= 0.2 * (vt["W"] or W) * (vt["H"] or H)])
    used, nodes = set(), []
    for b in boxes:
        x0, y0, x1, y1 = b["box"]
        inner = [i for i, n in enumerate(ocr_nodes) if x0 <= n["x"] + n["w"] / 2 <= x1 and y0 <= n["y"] + n["h"] / 2 <= y1]
        inner.sort(key=lambda i: (ocr_nodes[i]["y"] // 24, ocr_nodes[i]["x"]))
        # 大容器（面积超过屏幕 20%）里装着 6 行以上文字：是键盘、整块列表、卡片组，不是一个按钮；名字会是一长串按键字母，点中心没有意义（体检时微信搜索页的输入法键盘就是这样），不要，里面的文字照常当不可点文字留着
        if (x1 - x0) * (y1 - y0) > 0.2 * (vt["W"] or W) * (vt["H"] or H) and len(inner) >= 6 and not b["edit"]:
            continue
        rows = _stacked_rows([ocr_nodes[i] for i in inner], b, vt["W"] or W)
        if rows:  # 整行宽的框里叠着行距很大的几行短文字：视图树少了一行的框，两行落进同一个框（微信发现页「听一听 看一看」），按行间中线切成几个框，各叫各的
            used.update(inner)
            edges = [y0] + [(rows[k]["y"] + rows[k]["h"] + rows[k + 1]["y"]) // 2 for k in range(len(rows) - 1)] + [y1]
            for k, rw in enumerate(rows):
                nodes.append({"vt_src": "行切分", "vt_name": "", "cls": "Button", "text": rw["text"], "desc": "", "hint": "", "rid": b["rid"],
                              "clickable": True, "checkable": False, "editable": False, "enabled": True, "visible": True,
                              "x": x0, "y": edges[k], "w": x1 - x0, "h": edges[k + 1] - edges[k], "parent": -1, "depth": 1})
            continue
        txt = " ".join(ocr_nodes[i]["text"] for i in inner).strip()
        used.update(inner)
        if b["cls"] in cfg.get("remember_names", ()) and not b["edit"]:
            _cx = (x0 + x1) // 2
            _mem = _recall_name(b["cls"], _cx)
            if re.fullmatch(r"[一-鿿]{2,4}", txt):
                _remember_name(b["cls"], _cx, txt)  # 读到干净的 2 到 4 个汉字：记下
            elif _mem and (not txt or (_mem in txt and len(txt) > len(_mem))):
                txt = _mem  # 读不出来、或和邻居的字连在一起：用记住的名字
        icon = False
        m_rid = next((r for r in b["rids"] if r in icons), "")
        m_cls = "" if m_rid else next((c for c in b.get("classes", []) if c in icls), "")
        mapped = icons[m_rid] if m_rid else icls[m_cls] if m_cls else ""
        src = f"id:{m_rid}" if m_rid else f"类:{m_cls}" if m_cls else ""  # 名字从哪条对照来的：调试模式里用来追查「对照表错了」
        # 次序名单是明确名字的（底栏 首页 朋友 消息 我、左上角菜单/右上角搜索）：名字以次序为准，框里的字只当附注。底栏「朋友」常显示头像加红点数字，OCR 只读到「8」，
        # 不这样会被叫成「8」，tap-text 朋友 就找不到（调试战役里 haiku 看图发现的）；只有纯数字角标才附上，别的字多半是 OCR 噪声
        if id(b) in order_idx and not mapped and txt and not b["edit"]:
            cname_, i_, tot_ = order_idx[id(b)]
            spec_ = ordered[cname_]
            if isinstance(spec_, list) and len(spec_) == tot_:
                nm_ = spec_[i_]
                if nm_ not in txt:
                    txt = f"{nm_} {txt}" if re.fullmatch(r"[\d+]+", txt) else nm_  # 只有纯数字角标附上；别的字多半是 OCR 噪声（图标认成「Q」、悬浮层的「60」「-50」）
        if mapped and not b["edit"]:
            if pref and txt:
                txt = f"{mapped} {txt}"  # 框里有字（点赞数、评论数）：「点赞数 3.6万」，让决策模型知道这是哪个按钮
            elif len(txt) <= 2:
                txt = ""  # OCR 把图标当成了一两个字（搜索放大镜被认成「Q」）：以对照表为准
        if not txt and not b["edit"]:
            og = ""
            if id(b) in order_idx and not mapped:
                cname, i, tot = order_idx[id(b)]
                spec = ordered[cname]
                og = spec.format(n=i + 1) if isinstance(spec, str) else (spec[i] if len(spec) == tot else "")
            rn = ""
            if not mapped and not og and not no_table:  # 资源 ID 没混淆的（btn_clear、closeView）按 ID 里的英文词起名，见 uiread.rid_icon_name
                from uiread import rid_icon_name
                rn = next((x for x in (rid_icon_name(r) for r in b["rids"]) if x), "")
            txt = mapped or og or rn or (f"图标·{b['rids'][0]}" if b["rids"] else f"图标·{b['cls']}")
            if not mapped:
                src = f"次序:{b['cls']}" if og else f"id词:{b['rids'][0]}" if rn else "未登记"
            icon = True
        nodes.append({"vt_src": src, "vt_name": mapped, "cls": "EditText" if b["edit"] else "Icon" if icon else "Button", "text": txt, "desc": "", "hint": "", "rid": b["rid"],
                      "clickable": True, "checkable": False, "editable": b["edit"], "enabled": True, "visible": True, "sel": bool(b.get("sel")),
                      "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "parent": -1, "depth": 1})
    for i, n in enumerate(ocr_nodes):
        if i not in used:
            nodes.append(n)
    # cfg["ghost_group"]：{"names": [...], "text_names": [...]}。视图树里有这组视图、标着可见，但屏幕上其实没画出来（抖音直播广告页：侧栏的点赞、评论、收藏、分享、头像、关注都在树里，
    # 画面上一个都没有，点「评论」点进了直播间）。真页面上点赞数、评论数、收藏、分享数的框里一定有字（数字，没有数字时是「赞」「评论」这些字）；
    # text_names 里的对照名一个带字的都没有，就判定 names 这组全是鬼影，整组丢掉。
    gg = cfg.get("ghost_group")
    if gg:
        present = [n for n in nodes if n.get("vt_name") in gg["names"]]
        # 「带字」要是数字或标签字才算（点赞数 435.5万、收藏 20.2万、评论 赞）；直播页舞台上的字（「收藏 母蟹爱好者：紅鑫」）落进框里不算，否则整组鬼影因此没被判出来（haiku 看图在直播页发现 9 个鬼影框）
        cnt = re.compile(r"^(?:[\d.,]+[万亿wWkK]?\+?|赞|喜欢|评论|收藏|分享|抢首评)$")
        texted = [n for n in nodes if n.get("vt_name") in gg["text_names"] and n["text"] != n["vt_name"] and cnt.match(n["text"][len(n["vt_name"]):].strip())]
        # 真视频页四个计数框都有字（点赞数、评论数、收藏、分享数）；「带字」至少 3 个才算真页面。个人主页压在视频流上时，视图树里底下的视频流控件还标着可见，
        # 主页作品格子右下角的点赞数（「62」「48」）会落进侧栏的框，只看「有没有一个带字」会被骗（真机：主页上 go 读到视频流的关注加号、点了作品格子）
        if present and len({n["vt_name"] for n in texted}) < min(3, len(gg["text_names"])):
            gone = {id(n) for n in present}
            nodes = [n for n in nodes if id(n) not in gone]
    nodes.sort(key=lambda n: (n["y"] // 30, n["x"]))
    return nodes


if __name__ == "__main__":
    sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
    import prconfig
    ADB = prconfig.tool("adb")
    import phonelab as P
    import phone_mirror
    phone_mirror.guard(P.DEV, P.ADB)     # 强制投屏：命令行入口也要先过闸门
    user = int(sys.argv[1]) if len(sys.argv) > 1 else None
    r = read(lambda c: subprocess.run([ADB, "-s", P.DEV, "shell", c], capture_output=True, text=True, timeout=15).stdout, user)
    print("ok" if r["ok"] else "不可用：" + r["why"], f"{r['dt']:.2f}s 视图 {len(r['views'])} 屏幕 {r['W']}x{r['H']} 前台 {r['focus'][:90]}")
    for b in clickable_boxes(r["views"], r["W"], r["H"]):
        print(b["cls"], b["box"], b["rid"])
