#!/usr/bin/env python3
"""wx：微信的读屏和半自动操作（本地文字识别加像素，不读无障碍树——微信的树恒空；主力机原版或测试机分身均可）。ph.py 的 wx 子命令调用它。

读：截图一次（PNG）→ imgtools 的 vision（macOS 上是编译的苹果 Vision 文字识别，同时给每行文字左右两侧的底色，可选红点扫描；Windows 用系统自带 OCR 加 Pillow 取色，见 imgtools.py）。全部在本机，内容不外发。
  没有文字识别时读屏命令会说明原因后退出（退出码 3），不崩。
  wx list      聊天列表：每行 名字 | 预览 | 时间，有未读红点的标 [未读]（红点大小：大=有数字的未读，小=小红点/免打扰）；顶部 ＜N 表示别处还有 N 条未读
  wx unread    只列有红点的会话（盯新消息用，约 1 秒）
  wx chat 名字   从列表里点开某个会话（名字要认得出，歧义不乱点），再读
  wx read [N] [--up K]   读当前会话（--up K 先往上翻 K 屏读更早的消息）：每条消息标 我/对方（按气泡底色判：绿色=我，白色=对方；不能按左右位置判，长消息会占满整行）
  wx say 文字 [--chat 会话名]   在当前会话输入，输入后读回确认，不发送。默认只在『文件传输助手』里；在别的会话要带 --chat 会话名（要和当前会话标题一致，防止走错会话），
               真人会话里输入对方会看到“正在输入”。输入栏停在语音模式（显示「按住 说话」）时不输入、不点输入栏（那里就是录音按钮），提示先点最左边的键盘图标切到打字
               （2026-10-19）
  wx send 文字 [--chat 会话名]   输入、点发送、读回确认「我」发出去了。默认只在『文件传输助手』里发；
               发到别的会话带 --chat 会话名（要和当前会话标题一致，只防走错会话，不需要本人另外点头：本人 2026-10-10 放宽，真人会话里发消息直接做，付款转账除外）
  wx clear     清空输入框（Ctrl+A 加删除）
  wx tab 通讯录|发现|我|微信   点底部标签
  wx open      拉起当前设备配置的微信用户（默认 user 0；微信分身在别的 Android 用户下时，在设备清单里写 wx_user，或设环境变量 WX_USER）并读列表
  wx watch [--interval 45] [--seconds 600] [--front]   没有系统通知时盯新消息：定时读列表，有变化才输出一行 JSON
所有命令失败或认不出页面时会自动附一张压缩截图的路径，直接看图。
执行器模式（环境变量 PHONE_TASK_ID 非空，见 phone_task.py）下 wx send / wx say 一律拒绝：发给真人只能走 phone_send.py（闸门）。
给别的会话（带 --chat）输入或发送要 phone.control.allow_send=true（缺省关，退出码 7）；文件传输助手里的不受限。
"""
import json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import phone_conf as PC  # noqa: E402
import imgtools  # noqa: E402
import vtree  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
SHOT = os.path.join(P.SCRATCH, "wx_screen.png")


def X(v):
    """基准是 1080x2400（测试机）下写的像素位置/大小，按真实屏幕换算：主力机 1220x2712 约 1.13 倍。换机不用再改常量。"""
    return P.sx(v)


def Y(v):
    return P.sy(v)


WX_USER = PC.wx_user(P._D)    # 微信所在的 Android 用户：默认 0（原版）；分身在别的用户下就在设备清单里写 wx_user，或设环境变量 WX_USER
WX_LABEL = "原版微信" if WX_USER == 0 else f"微信分身（user {WX_USER}）"


def task_shot_path(path):
    """执行器模式（环境变量 PHONE_TASK_ID 非空）：给 haiku 看的截图一律放进 scratch/phone_tasks/<id>.shots/（它的 Read 只能读那里）；没有这个变量时原样返回。"""
    tid = os.environ.get("PHONE_TASK_ID")
    if not tid:
        return path
    shots = os.path.join(P.SCRATCH, "phone_tasks", f"{tid}.shots")
    if os.path.realpath(path).startswith(os.path.realpath(shots) + os.sep):
        return path
    os.makedirs(shots, exist_ok=True)
    return os.path.join(shots, os.path.basename(path))


def shot_small(tag):
    path = task_shot_path(os.path.join(P.SCRATCH, f"stop_wx_{tag}.jpg"))
    P.run(["screenshot", "--max-size", "800", "--format", "jpeg", "--quality", "60", "--output", path])
    return path


def see(reds=False):
    """截图加识别，返回 vision 的 JSON。约 0.6 秒。"""
    _dt, _sr = P.run(["screenshot", "--format", "png", "--output", SHOT])
    if _sr is not None and _sr.returncode != 0:
        raise RuntimeError(f"微信读屏截图失败：{_sr.stderr.strip() or _sr.stdout.strip() or f'exit {_sr.returncode}'}")
    out = imgtools.run("vision", SHOT, *(["reds"] if reds else []), timeout=20)    # 没有文字识别抛 imgtools.ToolMissing，main 统一说明
    d = json.loads(out)
    d["rows"].sort(key=lambda r: (r["cy"], r["cx"]))
    if not _in_popup:
        d = _handle_popup(d, reds)
    return d


_in_popup = False


def _handle_popup(d, reds):
    global _in_popup
    _in_popup = True
    try:
        return clear_popup(d)
    finally:
        _in_popup = False


def clear_popup(d):
    """微信自己的弹窗：冷启动时会弹『权限申请：在设置-应用-微信-权限中开启通知』（系统通知权限是关着的，本人定不开）。
    点「取消」（不点「去设置」，不改任何设置），然后重新读屏。返回新的识别结果；没有弹窗就原样返回。"""
    txt = " ".join(r["text"] for r in d["rows"])
    if "权限申请" in txt and "开启通知" in txt:
        cancel = [r for r in d["rows"] if r["text"].strip() == "取消"]
        if cancel:
            tap(cancel[0]["cx"], cancel[0]["cy"])
            time.sleep(0.6)
            return see(reds=bool(d.get("reds")))
    return d


def color_kind(h):
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    if g > 200 and r < 190 and b < 150 and g - b > 60:
        return "green"
    if r >= 245 and g >= 245 and b >= 245:
        return "white"
    if min(r, g, b) >= 230 and max(r, g, b) - min(r, g, b) <= 8:
        return "light"   # 浅灰底（EDEDED、F7F7F7）：主力机原版微信 8.0.79 的聊天列表行就是 EDEDED，不是分身上的纯白
    return "other"


def adb(*a):
    return subprocess.run([ADB, "-s", P.DEV, "shell", *a], capture_output=True, text=True, timeout=15).stdout


def in_wechat():
    """前台是当前配置的微信用户（WX_USER）才算。"""
    out = adb("dumpsys window | grep mCurrentFocus")
    return f"u{WX_USER} com.tencent.mm" in out


def ensure_front():
    """读列表、开会话这类命令：当前配置的微信用户不在前台就先拉起来。"""
    if in_wechat():
        return True
    adb("am", "start", "--user", str(WX_USER), "-n", "com.tencent.mm/.ui.LauncherUI")
    for _ in range(40):
        if in_wechat():
            time.sleep(0.8)
            return True
        time.sleep(0.2)
    return False


def chat_view_visible():
    """会话页的权威判断，不靠 OCR：微信把会话页放在 LauncherUI 里的容器 TestTimeForChatting 中，视图树（dumpsys，约 0.2 秒）里
    会话页显示时它是 V（可见），回到聊天列表时是 G（隐藏）；聊天信息、搜索、详细资料这些二级页面是别的 Activity（SingleChatInfoUI、
    FTSChattingConvMultiTabUI……），前台窗口就不是 LauncherUI。返回 True / False；读不到（超时、视图树里没有这个容器，比如微信改了类名）返回 None。
    背景（2026-10-10 实测）：靠 OCR 认左上角返回箭头「<」（单字符，置信度约 0.3）判会话页，10 次进「文件传输助手」有 5 次整屏认不出箭头，
    手机明明在会话页却判成 other；同一帧里标题「文件传输助手」置信度 1，说明是箭头不稳，不是页面没到。"""
    try:
        # 只导前台那一个活动（vtree._FOCUS_CMD）：老写法 `dumpsys activity top` 会把任务栈里每个任务都导一遍，后台冻结的抖音导不出，白等 5 秒（2026-10-30 实测）；
        # PHONELAB_VT_FULL=1 回老办法
        if os.environ.get("PHONELAB_VT_FULL") == "1":
            out = adb(f"dumpsys window | grep mCurrentFocus; dumpsys activity --user {WX_USER} top | grep TestTimeForChatting")
        else:
            out = adb(vtree._FOCUS_CMD + " | grep TestTimeForChatting")
    except Exception:
        return None
    lines = out.splitlines()
    focus = [l for l in lines if "mCurrentFocus" in l]
    if not focus:
        return None
    if f"u{WX_USER} com.tencent.mm/" not in focus[0]:
        return False  # 前台不是当前微信用户
    if "ChattingUI" in focus[0]:
        return True  # 聊天页在原版/分身上通常是独立的 ChattingUI Activity
    if "LauncherUI" not in focus[0]:
        return False  # 其他二级页面（搜索、资料、设置等）
    boxes = []
    for l in lines:
        m = re.search(r"TestTimeForChatting\{\w+ (\S+) \S+ (\d+),(\d+)-(\d+),(\d+)", l)
        if m and "mContainer" not in l:
            boxes.append((m.group(1)[0], int(m.group(4)) - int(m.group(2)), int(m.group(5)) - int(m.group(3))))
    if not boxes:
        return None
    return any(v == "V" and w > 0 and h > 0 for v, w, h in boxes)


def page_type(d):
    H = d["H"]
    bottom = " ".join(r["text"] for r in d["rows"] if r["cy"] > 0.92 * H)
    tabs = sum(1 for w in ("微信", "通讯录", "发现", "我") if w in bottom)
    if tabs >= 3:
        return "main"
    cv = chat_view_visible()
    if cv is not None:
        return "chat" if cv else "other"
    # 视图树读不到时退回 OCR 办法：
    top = [r for r in d["rows"] if r["cy"] < Y(260)]
    if any(re.match(r"^[<＜〈‹]\s*\d*$", r["text"].strip()) or r["text"].strip().startswith(("<", "＜")) for r in top if r["cx"] < X(200)):
        return "chat"
    # 返回箭头是低置信度（0.3）的单字符，键盘弹着时常整屏认不出（2026-10-10 实测：发送成功，读回循环里 page_type 一直是 other，
    # 报「最后一条：读不到」；换一屏内容又认得出）。键盘弹着且标题栏有标题（标题字大、置信度 1，稳）就当会话页；
    # 键盘收起时不兜底：聊天信息、详细资料这类二级页面也有标题。发送和输入另有标题校验（文件传输助手 / --chat）。
    if any(r["cy"] > Y(100) and X(330) < r["cx"] < X(760) and r["conf"] >= 0.5 and len(r["text"].strip()) >= 2 for r in top) and kbd_shown():
        return "chat"
    return "other"


def chat_title(d):
    # 状态栏中间有常驻的录音计时胶囊（「05:14」，字又大又清楚）：按字高选标题会选到它，把标题读成「13:30」「15:47」（2026-10-10 回归里三次）。
    # 标题栏在 y≈175–200；状态栏带（cy<130）和纯时间格式的都不要。标题有时置信度只有 0.3（「林知。」），所以阈值放到 0.3，靠位置和字高筛
    cand = [r for r in d["rows"] if Y(130) < r["cy"] < Y(260) and X(330) < r["cx"] < X(760) and r["conf"] >= 0.3 and len(r["text"].strip()) >= 2
            and not re.match(r"[<＜〈‹]\s*\d+", r["text"].strip())
            and not re.fullmatch(r"\d{1,2}[:：]\d{2}([:：]\d{2})?", r["text"].strip())]
    return max(cand, key=lambda r: r["h"])["text"].strip() if cand else ""


def unread_elsewhere(d):
    for r in d["rows"]:
        if r["cy"] < Y(260) and r["cx"] < X(200):
            m = re.search(r"[<＜〈‹]\s*(\d+)", r["text"])
            if m:
                return int(m.group(1))
    return 0


_NOT_CHAT = re.compile(r"微信已登录|已在.{0,6}登录|折叠置顶聊天|折叠的聊天|^[\s\^＾vV∧∨]*$")


def parse_list(d):
    """聊天列表：名字行（x≈200，字较大）下面紧跟预览行，右侧是时间。红点按位置归到最近的行。"""
    H = d["H"]
    body = [r for r in d["rows"] if Y(330) < r["cy"] < 0.915 * H and r["conf"] >= 0.3]
    # 行底色：分身（8.0.78）是纯白，主力机原版（8.0.79）整页都是 EDEDED，所以浅灰也算；顶部「Windows 微信已登录」横幅、底部「折叠置顶聊天」条不是会话，按文字剔掉
    left = [r for r in body if X(150) < r["x"] < X(260) and r["cx"] < X(850) and color_kind(r["bl"]) in ("white", "light") and not _NOT_CHAT.search(r["text"])]
    left.sort(key=lambda r: r["cy"])
    items, i = [], 0
    while i < len(left):
        name = left[i]
        prev = None
        if i + 1 < len(left) and Y(40) <= left[i + 1]["cy"] - name["cy"] <= Y(95):
            prev = left[i + 1]
            i += 1
        i += 1
        t = [r for r in body if r["x"] > X(850) and abs(r["cy"] - name["cy"]) < Y(40)]
        items.append({"name": name["text"].strip(), "preview": prev["text"].strip() if prev else "", "time": t[0]["text"].strip() if t else "",
                      "cy": name["cy"], "cx": name["cx"], "badge": None})
    for rd in d.get("reds", []):
        if rd["cx"] < X(240):
            for it in items:
                if it["cy"] - Y(80) < rd["cy"] < it["cy"] + Y(10):
                    it["badge"] = "数字" if rd["w"] >= X(40) else "小点"
    return items


def parse_chat(d, kbd=False):
    """会话页：标题、每条消息（我/对方）、系统行（时间、撤回等）。
    归属判断：绿色气泡=我；白色气泡可能是对方的文字，也可能是『我发的卡片』（文件、链接、小程序都是白底），
    所以白色的再看头像在哪一侧：右侧头像=我，左侧头像=对方（头像探测由 vision 给 lv/rv）。"""
    H = d["H"]
    bottom = Y(1260) if kbd else 0.915 * H  # 键盘弹出时输入框在 y≈1320，下面是键盘和剪贴板建议条（会把刚输入的文字再显示一遍），不是消息
    rows = [r for r in d["rows"] if Y(270) < r["cy"] < bottom and r["conf"] >= 0.3]
    msgs = []
    for r in rows:
        kl, kr = color_kind(r["bl"]), color_kind(r["br"])
        kind = "green" if "green" in (kl, kr) else "white" if ("white" in (kl, kr) and r["bl"] != "EDEDED") else "sys"
        if kind == "sys" and len(r["text"].strip()) <= 2:
            continue  # 文件卡片上的类型图标字母、杂点
        if msgs and msgs[-1]["kind"] == kind and kind != "sys" and r["cy"] - msgs[-1]["cy_last"] <= Y(96):
            m = msgs[-1]
            m["text"] += r["text"]
            m["cy_last"] = r["cy"]
            m["lv"], m["rv"] = max(m["lv"], r.get("lv", 0)), max(m["rv"], r.get("rv", 0))
        else:
            msgs.append({"kind": kind, "text": r["text"], "cy": r["cy"], "cy_last": r["cy"], "lv": r.get("lv", 0), "rv": r.get("rv", 0)})
    for m in msgs:
        if m["kind"] == "green":
            m["side"] = "我"
        elif m["kind"] == "sys":
            m["side"] = "系统"
        else:
            m["side"] = "我" if (m["rv"] > 0.15 and m["rv"] > m["lv"]) else "对方"
    return chat_title(d), msgs


def wait_page(want, budget=3.0):
    """点完等页面到位：转场要 0.6 到 1 秒，固定睡 0.9 秒会读到转场中间（实测）；轮询到页面类型对上为止。"""
    t0 = time.time()
    while time.time() - t0 < budget:
        d = see()
        if page_type(d) == want:
            return d
        time.sleep(0.15)
    return None


def _ensure_list_tab(d):
    """主页面但停在发现、通讯录、我这几个标签（微信记住上次的标签，wx open 拉起后读到的就不是聊天列表，列表读出来是空的）：点底部「微信」标签回到聊天列表再读一次。
    2026-10-10 回归里 wx open 之后 wx unread 报 0 个会话、wx chat 说「本屏有：（空）」，起因都是上一场景把微信留在了「发现」。"""
    if parse_list(d):
        return d
    hit = [r for r in d["rows"] if r["cy"] > 0.92 * d["H"] and r["text"].strip() == "微信"]
    if not hit:
        return d
    tap(hit[0]["cx"], hit[0]["cy"] - 5)
    time.sleep(0.9)
    return see(reds=True) or d


def cmd_list(unread_only=False, ensure=True, d=None):
    """d：调用方（ph.py look）刚读过的整屏识别结果；给了就不再拉前台、不再截图识别一遍（look 在微信里原来读两次，实测 3.7 到 4.4 秒，2026-10-31）。"""
    if d is None:
        ensure_front()
        d = see(reds=True)
    pt = page_type(d)
    if pt != "main" and in_wechat():
        # 在会话页或别的二级页面里：按返回退到列表（键盘开着时第一下只收键盘），最多 3 次
        d2 = to_main_page()
        if d2:
            d, pt = d2, "main"
    if pt == "main":
        d = _ensure_list_tab(d)
    if pt != "main":
        print(f"[wx] 当前不是微信主页面（识别为 {pt}）。回列表：ph.py back，或 wx open。")
        print(f"[截图] {shot_small('notlist')}  （直接 Read 看图，不用再截一次）")
        return 1
    items = parse_list(d)
    badge_tab = [r for r in d.get("reds", []) if r["cy"] > 0.92 * d["H"]]
    if unread_only:
        items = [x for x in items if x["badge"]]
    print(f"[wx 列表 {len(items)} 个会话{'（只列有红点的）' if unread_only else ''} | 底部标签红点 {len(badge_tab)} 个 | 位置 cy 可直接 tap-xy --raw 200,cy]")
    for x in items:
        print(f'{"[未读" + x["badge"] + "] " if x["badge"] else ""}{x["name"]} | {x["preview"][:30]} | {x["time"]}  @{x["cy"]}')
    return 0


def cmd_read(n=12, up=0, d=None):
    """d：调用方刚读过的整屏识别结果（只在 up=0 时用；要往上翻就必须重新读）。"""
    for _ in range(up):  # 往上翻一屏（手指从上往下滑）读更早的消息
        P.run(["io", "swipe", f"{P.screen_size()[0] // 2},{Y(700)},{P.screen_size()[0] // 2},{Y(1700)}", "--duration", "300"])
        time.sleep(0.5)
    if d is None or up:
        d = see()
    pt = page_type(d)
    if pt != "chat":
        print(f"[wx] 当前不是会话页（识别为 {pt}）。")
        print(f"[截图] {shot_small('notchat')}  （直接 Read 看图，不用再截一次）")
        return 1
    title, msgs = parse_chat(d, kbd_shown())
    ue = unread_elsewhere(d)
    shown = msgs[-n:]
    last_other = next((i for i in range(len(msgs) - 1, -1, -1) if msgs[i]["side"] == "对方"), None)
    last_real = next((m for m in reversed(msgs) if m["side"] != "系统"), None)
    print(f"[wx 会话「{title}」 本屏 {len(msgs)} 条（显示后 {len(shown)} 条）| 最后一条来自：{last_real['side'] if last_real else '无'} | 别处未读 {ue} 条]")
    for m in shown:
        print(f'  {m["side"]}：{m["text"][:80]}')
    print("[提示] 归属：绿色气泡=我；白色的看头像在哪一侧（右=我发的卡片，左=对方）。表情、图片、语音识别不到，只会漏行；只读本屏，更早的消息要滑动。")
    return 0


def tap(x, y):
    P.run(["io", "tap", f"{x},{y}"])


def _find_in_list(items, name):
    exact = [x for x in items if x["name"] == name]
    return exact or [x for x in items if name in x["name"]]


def cmd_chat(name):
    ensure_front()
    d = see(reds=True)
    if page_type(d) != "main" and in_wechat():
        d = to_main_page() or d
    if page_type(d) != "main":
        print("[wx] 当前不在列表页，先回列表（ph.py back）。")
        print(f"[截图] {shot_small('notlist')}")
        return 1
    d = _ensure_list_tab(d)
    items = parse_list(d)
    hit = _find_in_list(items, name)
    if not hit:
        print(f"[wx] 本屏列表里没认出「{name}」。本屏有：{'、'.join(x['name'] for x in items)}。可能在更下面：滑动后再试，或用 ph.py ocr --find。")
        print(f"[截图] {shot_small('nochat')}")
        return 1
    if len(hit) > 1:
        print(f"[wx] 有 {len(hit)} 个会话含「{name}」，不乱点：{'、'.join(x['name'] for x in hit)}")
        return 3
    # 点之前再读一屏，目标行位置没动才点：列表会实时重排（公众号推送一条它就跳到最上面，旧坐标会点到旁边那一行，
    # 进错会话还会把对方消息标成已读；2026-10-10 实测 10 次里碰到 1 次）。
    prev = hit[0]
    for _ in range(4):
        again = _find_in_list(parse_list(see()), name)
        if len(again) == 1 and abs(again[0]["cy"] - prev["cy"]) <= Y(12):
            hit = [again[0]]
            break
        if len(again) == 1:
            prev = again[0]
    else:
        print("[wx] 列表位置一直在变，没点（怕点到旁边的会话）。稍后再试。")
        print(f"[截图] {shot_small('listmoving')}")
        return 1
    tap(hit[0]["cx"], hit[0]["cy"])
    d2 = wait_page("chat", 3.5)
    if d2 is None:
        # 点了没反应（列表还在，偶发：刚从别的 App 切过来、列表刚刷新时点击落空，2026-10-10 自测遇到 1 次）：重新定位后补点一次
        dn = see()
        if page_type(dn) == "main":
            again = _find_in_list(parse_list(dn), name)
            if len(again) == 1:
                tap(again[0]["cx"], again[0]["cy"])
                d2 = wait_page("chat", 3.5)
    if d2 is None:
        print(f"[wx] 点了「{hit[0]['name']}」后没进到会话页（列表还在的话已补点过一次）。")
        print(f"[截图] {shot_small('chatfail')}  （直接 Read 看图，不用再截一次）")
        return 1
    t2 = chat_title(d2)
    # 转场中途读到的标题可能还是列表页的「微信」（页面判定靠视图树已经是会话页，截图还是上一帧；2026-10-10 两次）：对不上先隔 0.5 秒重读，最多 3 次，再认定进错
    for _ in range(3):
        if (name in t2 or t2 in name) and t2:
            break
        time.sleep(0.5)
        d3 = see()
        t2 = chat_title(d3) or t2
    if name not in t2 and t2 not in name:
        print(f"[wx] 进到的会话标题是「{t2}」，和要找的「{name}」对不上。")
        print(f"[截图] {shot_small('chatfail')}")
        return 1
    return cmd_read()


def kbd_shown():
    return "mInputShown=true" in adb("dumpsys input_method")


def voice_mode(d):
    """输入栏是不是语音模式：输入栏中间显示「按住 说话」（OCR 常识别成「按住说话」或带空格）。语音模式下那里是录音按钮——轻点没反应，长按会录音并发出去，
    所以不能当输入框点，也不能把这行字当成输入框里的草稿（2026-10-19 主力机上 input_text 把「按住 说话」读成旧草稿，wx clear 清不掉就停了）。键盘弹着时输入栏一定是打字模式。"""
    for r in d["rows"]:
        t = re.sub(r"\s+", "", r["text"])
        if r["cy"] > Y(2150) and X(400) < r["cx"] < X(800) and r["conf"] >= 0.3 and len(t) <= 8 and ("按住" in t or "说话" in t):  # 标签在输入栏正中；靠左的短草稿不算
            return True
    return False


def input_text(d):
    """输入框里现在的文字：输入框的位置随键盘变（键盘收起时 y≈2279，弹出时 y≈1320），按位置取输入框那一带的识别行。
    键盘上方的剪贴板建议条（IME 会把刚粘贴的文字再显示一遍）在输入框下面，不算。语音模式（显示「按住 说话」）没有输入框，返回空串。
    只读输入框的最后一行：长消息在框里折成多行往上撑，要读全部行用 phone_send.py 的 input_box_text。"""
    if voice_mode(d):
        return ""
    y0 = Y(1320) if kbd_shown() else Y(2279)
    return "".join(r["text"] for r in d["rows"] if abs(r["cy"] - y0) < Y(70) and X(110) < r["cx"] < X(760))  # 右边 793 处是麦克风图标（会被认成 ©）


def cmd_say(text, allow=False, chat=None):
    """allow=True 只给 cmd_send 用：它已经按 --chat 校验过会话标题，这里不再要求文件传输助手。
    不在文件传输助手时，--chat 必须等于当前会话标题（只防走错会话）。"""
    d = see()
    if page_type(d) != "chat":
        print("[wx] 当前不是会话页，不输入。")
        print(f"[截图] {shot_small('notchat')}")
        return 1
    title = chat_title(d)
    if not allow and "文件传输助手" not in title and not (chat and chat == title):
        print(f"[拒绝] 当前会话是「{title}」，不是文件传输助手。要在这里输入，确认收件人没走错后带 --chat {title}（真人会话里输入对方会看到“正在输入”）。")
        return 2
    if voice_mode(d):  # 语音模式下 (500,2279) 就是「按住 说话」按钮：不点、不输入，等人（或执行器里的 AI）先切到键盘
        print("[wx say] 输入栏现在是语音模式（显示「按住 说话」），没有输入，也没有点输入栏（点那里等于点录音按钮，长按会录音并发出去）。"
              "先点输入栏最左边的键盘图标切到打字，再重试。")
        print(f"[截图] {shot_small('voicemode')}  （直接 Read 看图，不用再截一次）")
        return 1
    t0 = time.time()
    pre = input_text(d)  # 输入框里已有的草稿（上次读回失败没清掉的）：不清空的话新文字会接在后面，两段合并发出去（2026-10-10 子智能体实测遇到）
    if not kbd_shown():
        tap(X(500), Y(2279))
        time.sleep(0.6)
        if not kbd_shown():  # 实测：第一次点输入框常常不弹键盘
            tap(X(500), Y(2279))
            time.sleep(0.8)
    if pre:
        print(f"[wx say] 输入框里有旧草稿（{len(pre)} 字），先清空再输入。")
        cmd_clear()
    P.run(["io", "text", text])
    time.sleep(0.5)
    d2 = see()
    got = input_text(d2)
    ok = text.replace(" ", "") in got.replace(" ", "")
    print(f"[wx say] 用时 {time.time() - t0:.1f}s | 输入框里读回：「{got[:40]}」 | {'与要输入的一致' if ok else '和要输入的不一致'}")
    if not ok:
        print(f"[截图] {shot_small('sayfail')}  （直接 Read 看图，不用再截一次）")
        return 1
    if not allow:  # send 内部调用时马上就会点发送，这句话会误导
        print("[提示] 只输入没有发送；要发出去用 wx send（同一会话），清空用 wx clear。")
    return 0


def cmd_send(text, chat=None):
    """输入加点发送再读回。护栏：当前会话是文件传输助手才直接发；否则 --chat 必须等于当前会话标题（确认收件人，防止走错会话），不能靠猜。"""
    d = see()
    if page_type(d) != "chat":
        print("[wx] 当前不是会话页，不发送。")
        print(f"[截图] {shot_small('notchat')}")
        return 1
    title = chat_title(d)
    if "文件传输助手" not in title and not (chat and chat == title):
        print(f"[拒绝] 当前会话是「{title}」，不是文件传输助手。发到别的会话时确认收件人没走错，带 --chat {title}。")
        return 2
    t0 = time.time()
    rc = cmd_say(text, allow=True)
    if rc != 0:
        return rc
    d2 = see()
    btn = [r for r in d2["rows"] if r["text"].strip() == "发送" and r["cx"] > X(800) and r["cy"] > Y(1000)]
    if not btn:
        print("[wx send] 输入框右边没找到「发送」按钮，没发送。")
        print(f"[截图] {shot_small('nosendbtn')}  （直接 Read 看图）")
        return 1
    tap(btn[0]["cx"], btn[0]["cy"])
    ok, last, seen_chat = False, None, False
    for _ in range(12):
        time.sleep(0.25)
        d3 = see()
        if page_type(d3) != "chat":
            continue
        seen_chat = True
        _, msgs = parse_chat(d3, kbd_shown())
        real = [m for m in msgs if m["side"] != "系统"]
        last = real[-1] if real else None
        if last and last["side"] == "我" and text.replace(" ", "") in last["text"].replace(" ", "") and not input_text(d3):
            ok = True
            break
    print(f"[wx send] 用时 {time.time() - t0:.1f}s | 会话「{title}」 | 最后一条：{last['side'] + '：' + last['text'][:40] if last else '读不到'} | {'已发出并读回确认' if ok else '没读回到发出的消息，请看截图' + ('' if seen_chat else '（读回期间一直没认出会话页）')}")
    if not ok:
        print(f"[截图] {shot_small('sendfail')}  （直接 Read 看图，不用再截一次）")
        return 1
    return 0


def cmd_clear():
    if not in_wechat():  # 按键是盲发的：前台不是当前微信用户时 Ctrl+A 加删除会落到别的 App 的输入框里
        print(f"[wx clear] 前台不是{WX_LABEL}，没发按键。")
        print(f"[截图] {shot_small('clearnotwx')}")
        return 1
    adb("input keycombination 113 29")  # Ctrl+A
    time.sleep(0.2)
    adb("input keyevent 67")  # DEL
    time.sleep(0.4)
    left = input_text(see())
    for _ in range(2):  # 输入框里闪烁的光标会被识别成一个字（实测认成「Q」「白」）：剩一两个字时隔 0.4 秒再读，读到空就算清空
        if len(left) > 2 or not left:
            break
        time.sleep(0.4)
        left = input_text(see())
    print(f"[wx clear] 已发 Ctrl+A 加删除。输入框里剩余：{'「' + left[:40] + '」' if left else '无（已清空）'}")
    if left:
        print(f"[截图] {shot_small('clearfail')}  （直接 Read 看图）")
        return 1
    return 0


def cmd_tab(name):
    d = see()
    hit = [r for r in d["rows"] if r["cy"] > 0.92 * d["H"] and name in r["text"]]
    if not hit:
        print(f"[wx] 底部没认出「{name}」。")
        print(f"[截图] {shot_small('notab')}")
        return 1
    tap(hit[0]["cx"], hit[0]["cy"] - 5)
    time.sleep(0.8)
    return 0


def cmd_open():
    t0 = time.time()
    adb("am", "start", "--user", str(WX_USER), "-n", "com.tencent.mm/.ui.LauncherUI")
    for _ in range(40):
        if in_wechat():
            break
        time.sleep(0.2)
    time.sleep(0.8)
    print(f"[wx open] {WX_LABEL}已拉起 {time.time() - t0:.1f}s")
    return cmd_list()


def to_main_page(tries=3):
    """回到微信主页面（聊天列表）：在会话页里按返回，键盘开着时第一下只会收键盘。返回识别结果或 None。"""
    for _ in range(tries + 1):
        d = see(reds=True)
        if page_type(d) == "main":
            return d
        P.run(["io", "button", "BACK"])
        time.sleep(0.7)
    return None


def cmd_watch(interval=45, seconds=600, front=False):
    """没有系统通知时盯新消息：每隔 interval 秒读一次聊天列表，只在有变化（新的红点、预览或时间变了）时输出一行 JSON，不耗模型 token。
    默认只在当前微信用户已经在前台时读；--front 会每次把它拉到前台（会打断本人正在用的 App，只在手机闲着时用）。
    输出里有预览文字（聊天内容）：只给本机的我看，不转述给别人。"""
    state_f = os.path.join(P.SCRATCH, "wx_state.json")
    try:
        old = json.load(open(state_f, encoding="utf-8"))
    except Exception:
        old = {}
    t_end, first = time.time() + seconds, True
    while True:
        if front:
            adb("am", "start", "--user", str(WX_USER), "-n", "com.tencent.mm/.ui.LauncherUI")
            time.sleep(1.2)
        if in_wechat():
            d = to_main_page()
            if d:
                cur = {x["name"]: {"preview": x["preview"], "time": x["time"], "badge": x["badge"]} for x in parse_list(d)}
                for name, v in cur.items():
                    o = old.get(name)
                    if o is None and first:
                        continue
                    if o is None or o["preview"] != v["preview"] or o["time"] != v["time"] or (v["badge"] and not o.get("badge")):
                        print(json.dumps({"t": time.strftime("%H:%M:%S"), "会话": name, **v, "新": o is None}, ensure_ascii=False), flush=True)
                old = cur
                json.dump(old, open(state_f, "w", encoding="utf-8"), ensure_ascii=False)
                if first:
                    print(f"[wx watch] 基线已记（{len(cur)} 个会话），之后只在有变化时输出。", flush=True)
                first = False
        else:
            print(f"[wx watch {time.strftime('%H:%M:%S')}] {WX_LABEL}不在前台，这轮跳过（要自动拉起加 --front）。", flush=True)
        if time.time() >= t_end:
            return 0
        time.sleep(interval)


def main(argv):
    try:
        return _main(argv)
    except imgtools.ToolMissing as e:     # 读屏要文字识别而这台机器没有：说明后退出，不打 Traceback
        print(f"[OCR 不可用] {e}。微信的界面树读不到，没有文字识别就没法读屏。")
        return 3


def _main(argv):
    if not argv:
        print(__doc__)
        return 2
    sub, rest = argv[0], argv[1:]
    if os.environ.get("PHONE_TASK_ID") and sub in ("send", "say"):  # 执行器模式：发给真人只能走 phone_send.py（见 phone_task.py）
        print(f"[拒绝] 执行器模式（PHONE_TASK_ID={os.environ['PHONE_TASK_ID']}）下不能用 wx {sub}。要发消息只能运行 python3 {P.ROOT}/scripts/phone_send.py --task {os.environ['PHONE_TASK_ID']}。")
        return 5
    if sub in ("say", "send") and "--chat" in rest[:-1] and "文件传输助手" not in rest[rest.index("--chat") + 1]:   # 给别的会话（真人）输入或发送：总开关（phone.control.allow_send，缺省关）
        PC.require_send(f"wx {sub}")
    if not P.DEV:
        PC.need_phone("wx")
    if sub == "list":
        return cmd_list()
    if sub == "unread":
        return cmd_list(unread_only=True)
    if sub == "read":
        up = int(rest[rest.index("--up") + 1]) if "--up" in rest else 0
        nums = [r for r in rest if r.isdigit() and (not rest or rest.index(r) == 0)]
        return cmd_read(int(nums[0]) if nums else 12, up)
    if sub == "chat" and rest:
        return cmd_chat(" ".join(rest))
    if sub == "say" and rest:
        chat = rest[rest.index("--chat") + 1] if "--chat" in rest else None
        words = [w for i, w in enumerate(rest) if w != "--chat" and (i == 0 or rest[i - 1] != "--chat")]
        return cmd_say(" ".join(words), chat=chat)
    if sub == "send" and rest:
        chat = rest[rest.index("--chat") + 1] if "--chat" in rest else None
        words = [w for i, w in enumerate(rest) if w != "--chat" and (i == 0 or rest[i - 1] != "--chat")]
        return cmd_send(" ".join(words), chat)
    if sub == "clear":
        return cmd_clear()
    if sub == "tab" and rest:
        return cmd_tab(rest[0])
    if sub == "open":
        return cmd_open()
    if sub == "watch":
        iv = int(rest[rest.index("--interval") + 1]) if "--interval" in rest else 45
        sec = int(rest[rest.index("--seconds") + 1]) if "--seconds" in rest else 600
        return cmd_watch(iv, sec, "--front" in rest)
    print(__doc__)
    return 2


if __name__ == "__main__":
    import phone_mirror
    phone_mirror.guard(P.DEV, P.ADB)     # 强制投屏：画面没投到电脑上就不动手机（退出码 5）；只拦命令行入口，被别的脚本当库用时由它们的入口管
    sys.exit(main(sys.argv[1:]))
