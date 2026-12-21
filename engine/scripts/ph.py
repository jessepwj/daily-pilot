#!/usr/bin/env python3
"""ph：phone-lab 的稳妥操作入口。把实测踩过的坑做成防呆，输出里直接带提示，不靠记忆。设备：按配置 phone.connect.order（缺省 USB、局域网；可加 tailscale）找在线的那条 adb 通道（见 phonelab.resolve_device）；环境变量 MOBILECLI_DEVICE 可强制指定。没配手机时打印「没配手机」说明就退出。
选命令按速度从快到慢：深链直达 > tab 盲点 > go（Jev 导航）> look/wx 本地读 > 截图。详细用法见 .claude/skills/phone-operator/SKILL.md。

  读    look [--find 文字] [--full] [--ocr] [--budget N]   读当前页（▸ 可点；没变化只回一句；树读不到转 OCR；微信自动走 wx）
        ocr [--find 文字] | shot [路径] | scroll down|up [--n 2]
  去    goto 抖音|小红书 页面 [词] | xhs-search 词 | dy-search 词 | link 深链 包名   深链直达，带回页面
        tab 抖音|小红书 首页|我|消息|…                    底部标签盲点（先确认标签栏可见，不在一级页面先回一级）
        go "英文目标" [--app 小红书|抖音|微信分身] [--text 搜索词] [--allow 词] [--steps 6] [--ocr-handback]   Jev 当裁判的多步导航（停下自动附截图；纯 OCR 读屏没有图标，--ocr-handback 直接交回）
        pick "英文目标" [--do]                           只问 Jev 下一步，默认只预演
        open 包名 | clear | clone | home | back
  调试  go ... --debug [--expect 名字]   每步留标注图和证据，结束归因（读屏/Jev/闸/执行/导航）；audit 体检当前页读屏（名字来源、机械检查、标注图）；verdict / debug-stats 记录和统计；story [运行号] 把一次 --debug 运行读成文字轨迹
  手势  swipe left|right|up|down [--at N] | longpress x y [--ms 900] | doubletap x y | drag x1 y1 x2 y2 [--ms 600] [--hold] | pinch in|out [x y] | key HOME|RECENTS|VOLUME_UP|SCREENSHOT|… | notif [--settings|--close]
        （go 里 Jev 也会自己选这些：回桌面、最近应用、下拉通知、左右滑、长按、双击、截图、音量、开应用；不提供电源键）
  点    tap-text 文字 | tap-ocr 文字 | tap-xy x y [--raw]   （抖音首页视频流：tap-text 按融合读屏里的名字点图标按钮，如 评论、点赞、搜索（右上角））
  输入  type 文字 | type-ascii 文字 | clear-input | kbd | pause   （只输入，不发送）
  微信  wx open|list|unread|chat 名|read|say 文字|send 文字|clear|tab 名|watch   本地 OCR；say/send 默认在文件传输助手，别的会话带 --chat 会话名
        微信里点图标、进子页面：go "英文目标" --app 微信分身（视图树加 OCR 融合读屏）
执行器模式（2026-10-19）：环境变量 PHONE_TASK_ID 非空（phone_task.py 给后台的 claude -p 设的）时，ph.py 变成白名单（被拒绝一律退出码 5），没有这个变量时行为完全不变：
        只放行 look ocr shot tap-xy tap-ocr tap-text type clear-input swipe scroll key back home kbd wait-app 和 wx open|list|unread|chat|read|tab|clear；
        其余（go、pick、link、goto、drag、longpress、doubletap、pinch、open、wx send/say、type-ascii……）一律拒绝；key 只许 HOME、BACK；shot 的路径只许在 scratch/phone_tasks/<id>.shots/ 里；
        tap-ocr / tap-text 的目标（含识别到的那一行字）像「发送」/Send/转发/分享 就拒绝；wx tab 只许四个底部标签；
        点按、输入、滑动、按键只许在前台是微信或桌面时做（环境变量 PHONE_TASK_APPS 可改，逗号分隔包名）；
        前台是微信会话页时：type 拒绝、tap-ocr / tap-text 拒绝、tap-xy 只许点输入栏最左边的「语音/键盘」小图标那一带（切回打字用）——聊天输入框里只可能有 phone_send.py 填的字，
        长按语音栏录音、点剪贴板建议条、点发送这些路都封死；type 只许在微信的搜索页（窗口名带 FTS）里用。
        发给真人只能 python3 scripts/phone_send.py --task ID（闸门）。
        第三轮（2026-10-19）：tap-ocr / tap-text 的目标还不许带删除、转账、红包、支付、通话、视频、语音、按住、发布、分身这类词（FORBID_WORDS）；
        会话页里清输入框（wx clear / clear-input）之前，先把输入框里的草稿原文、输入栏识别和全尺寸截图路径写进 scratch/phone_tasks/<id>.log（读回确认）才放行，
        留底写不进去就拒绝清；执行器模式下所有给 haiku 看的截图都存进 <id>.shots/（它的 Read 只能读那里，见 phone_task.py）。
"""
import argparse, json, os, re, shlex, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import phone_conf as PC  # noqa: E402
import imgtools  # noqa: E402
import prconfig  # noqa: E402

ROOT, SCRATCH = P.ROOT, P.SCRATCH
APPS = json.load(open(os.path.join(ROOT, "scripts", "apps.json"), encoding="utf-8"))
def shot_scale():
    """压缩截图（长边 800，宽约 360）→ 手机真实像素的倍数：按真实屏幕高度算（测试机 3.0，主力机 3.39），不再写死。"""
    return P.shot_scale()
LINE = re.compile(r'^(\s*)(@e\d+) \[([^\]]+)\](?: "(.*?)")?(?: #(\S+))?(.*)$')
STRONG_POPUP = ("暂不开启", "打开通知", "开启通知", "推送通知", "检测到", "立即更新", "隐私", "授权", "跳过", "我知道了", "知道了", "稍后再说", "以后再说", "下次再说")
DISMISS = ["暂不开启", "暂不", "以后再说", "稍后再说", "下次再说", "我知道了", "知道了", "跳过", "取消", "不允许", "拒绝", "关闭"]
INTERACTIVE = ("EditText", "Button", "Switch", "CheckBox", "ImageButton", "Tab")


LAST_FG = [None]  # ensure_awake 刚读到的前台包名，pick/go 直接用，省一次 apps foreground（约 0.3 秒）


def hint(msg):
    print(f"[提示] {msg}")


def fg():
    return P.fg_pkg()


def ensure_awake():
    """手机熄屏时 apps foreground 会报『could not determine foreground app』，其它命令跟着报错，看起来像读树失败。
    这里先判断，熄屏就按电源键唤醒（本机没有锁屏密码，唤醒后直接到桌面）。已亮屏时不会按电源键，免得把屏幕按灭。"""
    try:  # 本机现在有图案锁（2026-10-13）：灭屏或锁屏时先唤醒解锁；已亮屏没锁只花一次往返
        import unlock
        if not unlock.ensure_unlocked(P.DEV):
            print("[警告] 解锁失败（图案不对或没设置 scratch/lockprobe/pattern.json），需要本人看一下手机。")
            return False
    except Exception as e:
        print(f"[提示] 解锁检查出错：{type(e).__name__}: {e}")
    cur = fg()
    LAST_FG[0] = cur if cur != "?" else None
    if cur != "?":
        return True
    # 前台读不到也可能是设备端服务刚卡住（读树失败或 ref 点击超时后约 12 秒）。先问系统屏幕到底灭没灭，亮着就别按电源键（按了会把亮着的屏幕按灭）。
    try:
        r = subprocess.run([P.ADB, "-s", P.DEV, "shell", "dumpsys power | grep mWakefulness="], capture_output=True, text=True, timeout=5)
        if "Awake" in r.stdout:
            time.sleep(3)
            LAST_FG[0] = fg()
            LAST_FG[0] = LAST_FG[0] if LAST_FG[0] != "?" else None
            return True
    except Exception:
        pass
    for _ in range(2):
        P.run(["io", "button", "POWER"])
        time.sleep(2)
        if fg() != "?":
            hint("手机刚才是熄屏的，已按电源键唤醒，当前在桌面。之前的页面状态已丢失，需要重新进入。")
            return True
    print("[警告] 前台一直读不到，可能熄屏后唤醒失败或有锁屏密码，需要本人看一下手机。")
    return False


TASK_ID_ENV = "PHONE_TASK_ID"
TASK_MODE_CMDS = ("look", "ocr", "shot", "tap-xy", "tap-ocr", "tap-text", "type", "clear-input", "swipe", "scroll", "key", "back", "home", "kbd", "wait-app", "wx")
TASK_MODE_WX = ("open", "list", "unread", "chat", "read", "tab", "clear")
TASK_MODE_KEYS = ("HOME", "BACK")
TASK_MODE_TABS = ("微信", "通讯录", "发现", "我")
TASK_MODE_ACTING = ("tap-xy", "tap-ocr", "tap-text", "type", "clear-input", "swipe", "scroll", "key")   # 会碰屏幕或输入的命令：前台必须是白名单里的 App
SEND_WORDS = re.compile(r"发送|送出|转发|分享|send", re.I)
# 执行器模式下按文字点的目标（查询词和屏幕上实际命中的那一行）都不许带这些词：发送、钱、删除、通话、录音、发布这类。会拦到名字里恰好带这些词的联系人，宁可 blocked。
FORBID_WORDS = re.compile(r"删除|清空|清除|退出|注销|拉黑|卸载|解除|绑定|密码|转账|红包|收付款|收款|付款|支付|钱包|支付宝|天府通|通话|视频|语音|按住|说话|发起群聊|拍摄|发布|发表|分身", re.I)
TASK_MODE_MAX_SWIPE_MS = 800


def task_mode_apps(env=None):
    env = os.environ if env is None else env
    return tuple(x.strip() for x in env.get("PHONE_TASK_APPS", "com.tencent.mm,com.miui.home").split(",") if x.strip())


def send_like(q):
    """像「发送」/Send 的文字（含它的片段：发、送、Sen、end）：执行器模式下不许按它点。"""
    q = re.sub(r"\s+", "", q or "")
    return bool(q) and bool(SEND_WORDS.search(q) or q in "发送" or q.lower() in "send")


def forbidden_target(q):
    """按文字点的目标能不能碰：像发送，或带 FORBID_WORDS。返回原因或 None。"""
    q = q or ""
    if send_like(q):
        return "目标像「发送」/Send/转发/分享：发送只能由 phone_send.py 点"
    m = FORBID_WORDS.search(re.sub(r"\s+", "", q))
    if m:
        return f"目标带「{m.group(0)}」（付款、删除、通话、录音、发布这类不在执行器的范围里）"
    return None


def task_args(a):
    """argparse 的结果 → 拦截函数要看的几个参数（真实像素坐标按 cmd_tap_xy 同样的规则算）。"""
    out = {"rest": getattr(a, "rest", None), "text": getattr(a, "text", None), "name": getattr(a, "name", None), "path": getattr(a, "path", None),
           "dir": getattr(a, "dir", None), "at": getattr(a, "at", None), "duration": getattr(a, "duration", None)}
    if a.cmd == "tap-xy":
        out["xy"] = (round(a.x), round(a.y)) if (a.raw or a.x > 361 or a.y > 801) else (round(a.x * shot_scale()), round(a.y * shot_scale()))
    return out


def task_mode_static_block(cmd, args, env=None):
    """执行器模式（环境变量 PHONE_TASK_ID 非空）下不碰手机就能判断的拒绝：返回拒绝理由，放行返回 None。args 见 task_args。"""
    env = os.environ if env is None else env
    tid = env.get(TASK_ID_ENV, "")
    if not tid:
        return None
    if cmd not in TASK_MODE_CMDS:
        return f"{cmd} 不在执行器模式的白名单里（只有 {' '.join(TASK_MODE_CMDS)}）"
    if cmd == "wx":
        rest = args.get("rest") or [""]
        if rest[0] not in TASK_MODE_WX:
            return f"wx {rest[0]} 不在执行器模式的白名单里（只有 wx {'|'.join(TASK_MODE_WX)}；wx send/say 会往输入框输入并发送）"
        if rest[0] == "tab" and (len(rest) < 2 or rest[1] not in TASK_MODE_TABS):
            return f"wx tab 只能点底部四个标签：{'、'.join(TASK_MODE_TABS)}"
    if cmd == "key" and str(args.get("name")).upper() not in TASK_MODE_KEYS:
        return f"key 只许 {' '.join(TASK_MODE_KEYS)}（回车、粘贴、数字键码都会绕开闸门或断远程控制）"
    if cmd in ("tap-text", "tap-ocr"):
        why = forbidden_target(args.get("text"))
        if why:
            return why
    if cmd == "swipe":
        if args.get("at") is not None:
            return "swipe 不许用 --at（起点固定在屏幕正中，不会落在输入栏的按钮上）"
        if (args.get("duration") or 0) > TASK_MODE_MAX_SWIPE_MS:
            return f"swipe 的 --duration 不许超过 {TASK_MODE_MAX_SWIPE_MS} 毫秒（长时间滑动等于长按）"
    if cmd == "shot":
        shots = os.path.realpath(os.path.join(SCRATCH, "phone_tasks", f"{tid}.shots"))
        path = args.get("path")
        if path:
            rp = os.path.realpath(path if os.path.isabs(path) else os.path.join(os.getcwd(), path))
            if not (rp.startswith(shots + os.sep) and rp.lower().endswith((".jpg", ".jpeg", ".png"))):
                return f"shot 的路径只许在 scratch/phone_tasks/{tid}.shots/ 里（.jpg）"
    return None


def task_mode_hit_block(text, env=None):
    """tap-ocr / tap-text 实际要点的那一行识别文字（不是用户给的查询词）像「发送」或带 FORBID_WORDS 就拒绝；查询词拆成片段（「送」「Sen」）绕不过它。"""
    env = os.environ if env is None else env
    if env.get(TASK_ID_ENV):
        why = forbidden_target(text)
        if why:
            return f"要点的那一行文字是「{text}」：{why}"
    return None


def tap_point_block(x, y, rows, pad=25):
    """tap-xy 落点（真实像素）落在某一行识别文字的框里（上下左右外扩 pad）、而那行像发送或带 FORBID_WORDS，就拒绝。"""
    for r in rows or []:
        try:
            x0, y0, w, h = r["x"], r["y"], r["w"], r["h"]
        except (KeyError, TypeError):
            x0, y0, w, h = r.get("cx", -9999), r.get("cy", -9999), 0, 0
        if x0 - pad <= x <= x0 + w + pad and y0 - pad <= y <= y0 + h + pad:
            why = forbidden_target(r.get("text", ""))
            if why:
                return f"落点 ({x},{y}) 在「{r['text']}」那一行上：{why}"
    return None


def classify_wx_page(focus, cv, tabs):
    """微信当前页面分类：chat（会话页，限制最严）/ fts（搜索页）/ main（底部四个标签那一屏）/ other（别的二级页面）。
    拿不准一律 chat：前台窗口读不出（null、PopupWindow、对话框、转场中）、视图树里会话容器读不到（cv 是 None）、读屏出错，都按会话页处理；
    只有「前台窗口是明确的另一个页面」才放宽。focus 是 mCurrentFocus 那一行，cv 是 wx.chat_view_visible() 的结果，tabs 是底部识别到的标签数。"""
    m = re.search(r"u\d+ com\.tencent\.mm/([\w.$]+)\}", focus or "")
    if not m:
        return "chat"
    act = m.group(1)
    if "ChattingUI" in act:
        return "chat"
    if "FTS" in act:
        return "fts"
    if "LauncherUI" in act:
        if cv is not False:
            return "chat"
        return "main" if tabs >= 3 else "other"
    return "chat" if cv is None else "other"


def task_mode_probe():
    """现场看一眼：{pkg 前台包名, page 微信页面类型（只在微信前台时读，见 classify_wx_page）, focus 前台窗口行, kbd 键盘是否弹出, rows 整屏识别的行}。读不出来的按最保守处理（pkg='?'，page='chat'）。"""
    pkg = LAST_FG[0] or fg()
    st = {"pkg": pkg, "page": None, "focus": "", "kbd": False, "rows": [], "W": 0, "H": 0}
    if pkg == "com.tencent.mm":
        try:
            import wx
            d = wx.see()
            st["rows"], st["W"], st["H"] = d["rows"], d["W"], d["H"]
            st["focus"] = focus_line()
            st["kbd"] = wx.kbd_shown()
            bottom = " ".join(r["text"] for r in d["rows"] if r["cy"] > 0.92 * d["H"])
            tabs = sum(1 for w in TASK_MODE_TABS if w in bottom)
            st["page"] = classify_wx_page(st["focus"], wx.chat_view_visible(), tabs)
        except Exception:
            st["page"] = "chat"
    elif pkg == "com.miui.home":
        st["page"] = "home"
    return st


def task_mode_read_draft(st):
    """会话页输入框里现在的文字（草稿）和输入栏一带的整屏识别行：(草稿, 识别行拼起来)。键盘收着时按视图树里输入框的框读（多行也读全），键盘弹着时框是旧位置、退回只读最后一行。"""
    import phone_send as G, wx
    d = {"W": st["W"], "H": st["H"], "rows": st["rows"]}
    kbd = bool(st.get("kbd"))
    box = None if kbd else G.Phone().edit_box()[1]
    text = G.input_box_text(d, box, kbd)
    lo, hi = (wx.Y(1000), wx.Y(1700)) if kbd else (wx.Y(2100), d["H"] + 1)
    return text, " | ".join(r["text"] for r in st["rows"] if lo < r["cy"] < hi)


def task_mode_copy_shot(tid):
    """把 wx.see 刚存的整屏截图（全尺寸）复制一份当草稿的图像备份；返回路径，失败返回空串。"""
    try:
        import shutil, wx, phone_send as G
        dst = G.task_path(tid, f".draft-{time.strftime('%H%M%S')}.png")
        shutil.copyfile(wx.SHOT, dst)
        return dst
    except Exception:
        return ""


def task_mode_clear_block(st, env):
    """清输入框（wx clear / clear-input）之前先留底：会话页里输入框里的字可能是本人没发完的话，清掉就没了。
    把草稿原文（和输入栏一带的整屏识别、全尺寸截图的路径）追加写进 scratch/phone_tasks/<id>.log，写成功读回确认了才放行；写不进去就拒绝清。
    只写本机文件，不打印到 haiku 看得到的输出（它的 Read 也读不到 .log）。不在会话页时（搜索框之类）不是草稿，放行。"""
    if st.get("page") != "chat":
        return None
    tid = env.get(TASK_ID_ENV)
    try:
        text, ocr = task_mode_read_draft(st)
    except Exception as e:  # noqa: BLE001
        return f"清之前读不出输入框里现在是什么（{type(e).__name__}），不清（可能是本人没发完的话）"
    import phone_send as G
    png = task_mode_copy_shot(tid)
    if not G.backup_draft(tid, text, "ph.py 清输入框前", extra=f"输入栏一带识别：{ocr}；截图 {png or '没存成'}"):
        return "草稿留底写不进任务日志，不清（输入框里可能是本人没发完的话，清掉就没了）"
    return None


def task_mode_screen_block(cmd, args, env=None, probe=None):
    """执行器模式下要看前台才能判断的拒绝（见文件开头的说明）。放行返回 None。probe 默认现场读屏。"""
    env = os.environ if env is None else env
    wx_sub = (args.get("rest") or [""])[0] if cmd == "wx" else ""
    wx_acting = cmd == "wx" and wx_sub in ("tab", "read", "clear")   # 这几个会点或滑当前屏幕（wx open / list / chat 自己会先把微信拉到前台）
    if not env.get(TASK_ID_ENV) or not (cmd in TASK_MODE_ACTING or wx_acting):
        return None
    st = (probe or task_mode_probe)()
    apps = task_mode_apps(env)
    if wx_acting:
        if st["pkg"] != "com.tencent.mm":
            return f"wx {wx_sub} 只许在微信前台时用，现在前台是 {st['pkg']}"
        if wx_sub == "tab" and st.get("page") != "main":
            return "wx tab 只许在微信底部有四个标签的那一屏用（先 back 回到聊天列表）"
        if wx_sub == "clear":
            return task_mode_clear_block(st, env)
        return None
    if st["pkg"] not in apps:
        return f"前台是 {st['pkg']}，执行器模式下点按、输入、滑动只许在 {'、'.join(apps)} 里做"
    page = st.get("page")
    if cmd == "swipe" and args.get("dir") in ("left", "right") and page != "home":
        return "左右滑只许在桌面上翻屏用（微信列表左滑会露出删除，会话页左滑可能是引用）"
    if page == "home":
        if cmd == "tap-xy":
            return "桌面上不许按坐标点（可能点到支付宝、天府通）；进微信用 wx open，或 tap-text 微信"
        if cmd in ("tap-ocr", "tap-text") and "微信" not in (args.get("text") or ""):
            return "桌面上只许点「微信」的图标"
    elif page == "chat":
        if cmd == "type":
            return "前台是微信会话页，type 会往聊天输入框里输入文字"
        if cmd in ("tap-ocr", "tap-text"):
            return "前台是微信会话页，不按文字点（发送、剪贴板建议、表情都在这里）；返回用 back，切语音/键盘用 tap-xy 点输入栏最左边的小图标"
        if cmd == "tap-xy":
            import wx
            x, y = args["xy"]
            zone_y = (wx.Y(1250) <= y <= wx.Y(1390)) if st["kbd"] else y >= wx.Y(2200)
            if not (x <= wx.X(170) and zone_y):
                return f"前台是微信会话页，tap-xy 只许点输入栏最左边的语音/键盘小图标那一带（x≤{wx.X(170)}，输入栏那一行），不是 ({x},{y})"
    elif cmd == "tap-xy":
        if page == "other":
            return "当前是微信的二级页面（聊天信息、资料、转账、红包这类），不许按坐标点；用 tap-text 点文字，或 back 返回"
        x, y = args["xy"]
        why = tap_point_block(x, y, st.get("rows"))
        if why:
            return why
    if cmd == "type" and not (st["pkg"] == "com.tencent.mm" and "FTS" in st["focus"]):
        return "type 只许在微信的搜索页里用（窗口名带 FTS）；当前页面不是"
    if cmd == "clear-input":
        return task_mode_clear_block(st, env)
    return None


def snap(timeout=8):
    """读界面树。带超时：mobilecli 失败时会自己重试10次空等约12秒，这里最多等 timeout 秒。"""
    try:
        t, p = P.run(["snapshot"], timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, timeout
    if p.returncode != 0 or '"status": "error"' in p.stdout:
        return None, t
    return p.stdout, t


def parse(text):
    for l in text.splitlines():
        m = LINE.match(l.rstrip())
        if m:
            ind, ref, typ, txt, ident, rest = m.groups()
            yield ref, typ.split(".")[-1], txt, ident or "", rest.strip()


def compact(text, budget):
    kept, raw, last_txt = [], 0, None
    for ref, short, txt, ident, rest in parse(text):
        raw += 1
        if "systemui" in ident or (short == "text" and txt and txt.endswith("通知：")):
            continue
        if not txt and short not in INTERACTIVE:
            continue
        txt = txt or ""
        if len(txt) > 60:
            txt = txt[:60] + "…"
        if txt and txt == last_txt and not rest:
            continue  # 父子节点同一段文字，只留第一个
        last_txt = txt
        kept.append(f'{ref} {short} "{txt}" {rest}'.rstrip())
    return kept, raw


def screenshot_small(path):
    import wx
    path = wx.task_shot_path(path)   # 执行器模式：截图放进 <id>.shots/（haiku 的 Read 只能读那里）；没有环境变量时原样
    P.run(["screenshot", "--max-size", "800", "--format", "jpeg", "--quality", "60", "--output", path])
    return path


def set_tree_timeout(pkg):
    """视频流 App（抖音、快手）读树成功也要 3 到 4 秒、失败等满超时：给 4 秒，不行就转 OCR（失败后 20 秒内直接 OCR）；其余 App 8 秒。"""
    import uiread
    _u = APPS.get(pkg, {}).get("mode") == "tree-unstable"
    uiread.set_timeout(4 if _u else 8, ocr_after_fail=_u)
    _vt = APPS.get(pkg, {}).get("vtree")  # 配了视图树的 App（抖音）：走 OCR 读屏时再融合视图树里可点击的框（点赞、评论、关注这些图标按钮）
    uiread.set_force_ocr(False, dict(_vt, pkg=pkg) if isinstance(_vt, dict) else None)


def ocr_hint(look=False):
    import uiread
    if uiread.last_note.startswith("OCR 加视图树融合"):
        hint("界面树读不到，已改用 OCR 加视图树融合读屏：▸ 是视图树里的可点击框，图标已按对照表起名（点赞、评论、关注…），带坐标位置；点击用 ph.py go --app 或 tap-xy --raw。")
    elif look:
        hint("界面树读不到（视频在动或这个 App 不暴露树），已改用本机文字识别读屏：只有文字，没有可点标记；点击用 ph.py tap-ocr 文字 或 tap-xy --raw。")
    else:
        hint("界面树读不到，已改用本机文字识别读屏（只有文字，没有可点标记）。")


def cmd_look(a):
    """读当前页面。走 uiread 的 raw 路线：只列屏幕内可见节点，可点的前面标 ▸，比 snapshot 压缩后再省约三成 token、快一倍。
    界面和上次一样（5 分钟内）只回一句话，不重复打印；--full 强制全打；--find 文字 只打印命中的行。"""
    import hashlib, uiread
    pkg = fg()
    info = APPS.get(pkg, {})
    if a.app and pkg != a.app:
        print(f"[警告] 前台是 {pkg}，不是你要的 {a.app}。先 ph open {a.app}，不要在错的 App 里操作。")
    if pkg == "com.tencent.mm":
        # 微信界面树恒空：直接走 wx 的本地识别（列表、会话页分别读，会话页标好我/对方）
        import wx
        d = wx.see(reds=True)
        pt = wx.page_type(d)
        print(f"[前台 {pkg} 微信 | 识别为 {pt} 页]")  # 主力机是原版 u0；不再写「分身」（10-19 haiku 被这个字样误导）
        if pt == "main":
            return wx.cmd_list(d=d)      # 把刚读的结果传下去，不再截图识别第二遍
        if pt == "chat":
            return wx.cmd_read(d=d)
        lines = [f'{r["text"]}  ({r["cx"]},{r["cy"]})' for r in d["rows"] if r["conf"] >= 0.5]
        print("\n".join(lines[: a.budget]))
        hint("既不是列表也不是会话页，上面是整屏识别（文字加坐标，可 tap-xy --raw）。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_wx_other.jpg'))}")
        return 0
    set_tree_timeout(pkg)
    nodes, t, src = uiread.read(prefer_ocr=getattr(a, "ocr", False))
    if nodes is None:
        path = screenshot_small(os.path.join(SCRATCH, "look.jpg"))
        print(f"[前台 {pkg} {info.get('name','')} | 读树失败，文字识别也没识别出内容，等了 {t:.1f}s]")
        hint(f"已存压缩截图 {path}，请直接看图，不用再截一次。")
        if info.get("note"):
            hint(info["note"])
        return 1
    if src == "ocr":
        ocr_hint(look=True)
    lines, raw = uiread.page_lines(nodes)
    if not lines:
        path = screenshot_small(os.path.join(SCRATCH, "look.jpg"))
        print(f"[前台 {pkg} {info.get('name','')} | 读树 {t:.1f}s | 节点 {raw} → 屏幕内没有带字的节点]")
        hint(f"界面树里没有这个 App 的内容（只有系统栏），树恒空的 App 请用 ph ocr。已存压缩截图 {path}。")
        if info.get("note"):
            hint(info["note"])
        return 0
    if a.find:
        hit = [l for l in lines if a.find in l]
        print(f"[前台 {pkg} {info.get('name','')} | 读树 {t:.1f}s | 共 {len(lines)} 行，含「{a.find}」的 {len(hit)} 行]")
        print("\n".join(hit) if hit else "（没有命中，页面里没有这段字）")
        return 0 if hit else 1
    stable = [l for l in lines if not re.fullmatch(r"\W?\d{1,2}:\d{2}", l.strip())]  # 时钟每分钟变，不算页面变化
    digest = hashlib.md5(("\n".join(stable) + pkg).encode()).hexdigest()
    cache = os.path.join(SCRATCH, "last_look.json")
    try:
        last = json.load(open(cache, encoding="utf-8"))
    except Exception:
        last = {}
    now = time.time()
    json.dump({"hash": digest, "t": now}, open(cache, "w", encoding="utf-8"))
    if not a.full and last.get("hash") == digest and now - last.get("t", 0) < 300:
        print(f"[前台 {pkg} {info.get('name','')} | 读树 {t:.1f}s | 页面和 {now - last['t']:.0f} 秒前读的一样，没有变化（要重新看全文加 --full）]")
        return 0
    est = P.est_tokens("\n".join(lines))
    print(f"[前台 {pkg} {info.get('name','')} | 读树 {t:.1f}s | 节点 {raw} → 保留 {len(lines)} | ≈{est} token | ▸ 表示可点]")
    print("\n".join(lines[: a.budget]))
    if len(lines) < 8 and pkg != "com.miui.home":
        hint("页面内容很少（骨架屏、没加载完，或内容画在图里读不到）；已附截图，直接看图，不用再截一次。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_thin.jpg'))}")
    if len(lines) > a.budget:
        hint(f"还有 {len(lines)-a.budget} 行没显示。要更多加 --budget，或用 --find 文字 只看命中的行，或先滑动/进入子页面再读，不要一次读全。")
    if any(w in " ".join(lines) for w in STRONG_POPUP):
        hint("页面里有弹窗或开屏的信号词，可能盖住了真正的内容：先 ph clear 再读。")
    if info.get("note"):
        hint(info["note"])
    return 0


def do_clear(rounds=3):
    done = []
    for _ in range(rounds):
        text, _t = snap(6)
        if text is None:
            break
        rows = [r for r in parse(text) if "systemui" not in r[3] and r[2]]
        alltext = " ".join(r[2] for r in rows)
        if not any(w in alltext for w in STRONG_POPUP):
            break
        target = None
        for lab in DISMISS:
            hit = [r for r in rows if r[2] == lab]
            if hit:
                target = hit[0]
                break
        if not target:
            break
        P.run(["io", "tap", target[0]])
        done.append(target[2])
        time.sleep(1.2)
    return done


def cmd_clear(a):
    done = do_clear()
    print("已点掉：" + "、".join(done) if done else "没发现弹窗信号，什么也没点。")


def cmd_open(a):
    P.run(["io", "button", "HOME"]); time.sleep(0.8)
    P.run(["apps", "launch", a.pkg])
    t0, ok = time.time(), False
    while time.time() - t0 < a.wait:
        time.sleep(1.2)
        if fg() == a.pkg:
            ok = True
            break
    if not ok:
        print(f"[警告] {a.wait} 秒内前台没变成 {a.pkg}（当前 {fg()}）。可能没启动、被拦、或分身要从桌面点图标。")
    if a.pkg == "com.tencent.mm":
        hint("用包名打开的不一定是分身。要用分身必须在桌面点第二个带橙色角标的微信图标，打开后截图确认。")
    time.sleep(2.5)
    done = do_clear()
    if done:
        print("开屏/弹窗已点掉：" + "、".join(done))
    return cmd_look(argparse.Namespace(app=a.pkg, budget=a.budget, find=None, full=True))


TOGGLE_TEXT = re.compile("点赞|喜欢|收藏|关注|^赞")


def swallow_retry(a, before_text, tap_msg):
    """点完页面没变化就原位再点一次。小红书的第一下点击常被吞（深链进搜索结果后点笔记、冷启动后点标签，2026-10-12 回归里 tap-text 点笔记没反应、再点才进）；
    go 里有 first_tap_retry 兜这个，tap-text 之前没有。只对 apps.json 里登记了 first_tap_retry 的 App；开关类（点赞、收藏、关注）不重点，免得点两次抵消；
    只在「前后两次读到的页面文字几乎一样」时才重点（视频页计时一直在变，不会误触发）。"""
    pkg = LAST_FG[0] or fg()
    m = re.search(r"at \((\d+),(\d+)\)", tap_msg or "")
    if not m or not APPS.get(pkg, {}).get("first_tap_retry") or TOGGLE_TEXT.search(a.text) or before_text is None:
        return
    time.sleep(1.2)
    after, _ = snap(8)
    if after is None:
        return
    b = {t for _r, _s, t, i, _x in parse(before_text) if t and "systemui" not in i}  # 状态栏的时钟、录音计时一直在变，不算
    c = {t for _r, _s, t, i, _x in parse(after) if t and "systemui" not in i}
    if b and len(b ^ c) <= max(2, 0.05 * len(b | c)):
        P.run(["io", "tap", f"{m.group(1)},{m.group(2)}"])
        hint("点了页面没变化，可能第一下被吞，已在原位再点一次。")


def tap_ref(ref):
    for attempt in range(2):
        _, p = P.run(["io", "tap", ref])
        if "device refused" in (p.stdout + p.stderr):
            time.sleep(0.4)
            continue
        m = re.search(r'Tapped on device \S+ at \((\d+),(\d+)\)', p.stdout)
        return m.group(0) if m else (p.stdout.strip() or p.stderr.strip())[:160]
    return "点击被系统拒绝两次"


def bad_index(a, n):
    """--index 是从 0 开始数的（列表里显示 [0] [1]…）。越界时给人话，别抛 IndexError（2026-10-11 体检脚本传了 --index 1 而页面上只有一个）。"""
    i = a.index or 0
    if 0 <= i < n:
        return False
    print(f"--index {i} 越界：只有 {n} 个匹配，序号从 0 开始（0 到 {n - 1}）。")
    return True


def fused_tap_text(a):
    """视频流 App（抖音）的首页读树要 3 到 4 秒、常失败：先用「OCR 加视图树融合」找（约 1.6 秒，点赞、评论、关注这类图标按钮有名字、有可点框），
    按名字精确优先、其次包含，只有一个才点。没找到或读不到返回 None，交回原来的读树流程。"""
    import uiread
    if a.below is not None or a.above is not None or a.no_ocr:  # 带位置过滤或明说不用 OCR 的，走原来的读树流程
        return None
    pkg = LAST_FG[0] or fg()
    info = APPS.get(pkg, {})
    if not (isinstance(info.get("vtree"), dict) and info.get("mode") == "tree-unstable"):
        return None
    set_tree_timeout(pkg)
    for attempt in (0, 1):
        nodes, t, src = uiread.read(prefer_ocr=True)
        if not nodes or not uiread.last_note.startswith("OCR 加视图树融合"):
            return None
        cl = [n for n in nodes if n["clickable"] and n["visible"] and n["text"]]
        exact = [n for n in cl if n["text"] == a.text] or [n for n in cl if n.get("vt_name") == a.text]  # 名字精确 > 对照表里的名字精确（「评论」，框里带了计数文字时显示成「评论 2783」）> 包含
        hits = exact or [n for n in cl if a.text in n["text"] and (a.contains or len(n["text"]) <= len(a.text) + 6)]  # 包含匹配只收短名字（「评论 2783」）；长文字（视频描述「视频描述 #农村生活…」）要 --contains 才点，否则选中的标签没有名字时会点到视频卡片（2026-10-11）
        if hits or attempt:
            break
        time.sleep(1.0)  # 刚点完上一个标签、页面还在换内容时 OCR 会漏读一半的名字（回归里连着点「视频」「用户」，第二次读到没有「用户」）：再读一次再下结论
    if not hits:
        # 融合读屏读到了、但没有这个名字：不再掉回老流程（读树 8 秒加整屏 OCR，白等 17 秒），直接列出能点的名字
        print(f'融合读屏（{t:.1f}s）里没有叫「{a.text}」的可点框。能点的有：' + "、".join(n["text"][:14] for n in cl[:30]))
        hint("名字要和上面一致（点赞、评论、收藏、分享、关注（头像上的加号）、搜索（右上角）…）；视频布局不同（直播、广告）可能没有这个按钮。")
        return 1
    if len(hits) > 1 and a.index is None:
        print(f'融合读屏里有 {len(hits)} 个叫「{a.text}」的框，不乱点，请用 --index：')
        for i, n in enumerate(hits):
            print(f'  [{i}] {n["text"][:30]} ({n["x"] + n["w"] // 2},{n["y"] + n["h"] // 2})')
        return 3
    if bad_index(a, len(hits)):
        return 3
    n = hits[a.index or 0]
    why = task_mode_hit_block(n["text"])
    if why:
        print(f"[拒绝] 执行器模式：{why}")
        return 5
    cx, cy = n["x"] + n["w"] // 2, n["y"] + n["h"] // 2
    _, p = P.run(["io", "tap", f"{cx},{cy}"])
    print(f'融合读屏点了「{n["text"][:30]}」({cx},{cy})，读屏 {t:.1f}s', "ok" if '"status": "ok"' in p.stdout else p.stdout.strip()[:100])
    after_tap(a)
    return 0


def cmd_tap_text(a):
    r = fused_tap_text(a)
    if r is not None:
        return r
    text, t = snap(8)
    if text is None:
        print("读不到界面树。改用 ph tap-ocr <文字> 或 ph tap-xy。")
        return 1
    cands = [(ref, short, ident, txt) for ref, short, txt, ident, rest in parse(text)
             if "systemui" not in ident and txt and ((a.contains and a.text in txt) or (not a.contains and txt == a.text))]
    if (a.below is not None or a.above is not None) and cands:
        _, p = P.run(["dump", "ui"])
        rects = {}
        def walk(n):
            if isinstance(n, dict):
                if n.get("ref") and n.get("rect"):
                    rects[n["ref"]] = n["rect"]
                for v in n.values():
                    walk(v)
            elif isinstance(n, list):
                for x in n:
                    walk(x)
        walk(json.loads(p.stdout))
        cands = [c for c in cands if c[0] in rects
                 and (a.below is None or rects[c[0]]["y"] >= a.below) and (a.above is None or rects[c[0]]["y"] <= a.above)]
    cands.sort(key=lambda c: (not c[2].endswith("/title"), c[1] not in ("Button", "TextView")))
    how = ""
    if not cands and not a.contains:
        # 精确匹配没有：再按包含找一次（复合名字如「私密笔记 1」「Lele,抖音不常看…」「笔记,标题,来自…」精确匹配永远对不上）
        cands = [(ref, short, ident, txt) for ref, short, txt, ident, rest in parse(text)
                 if "systemui" not in ident and txt and a.text in txt]
        if not cands:  # 再忽略空白比一次（「私密笔记 1」在树里可能是「私密笔记1」或带换行）
            nq = re.sub(r"\s+", "", a.text)
            cands = [(ref, short, ident, txt) for ref, short, txt, ident, rest in parse(text)
                     if "systemui" not in ident and txt and nq and nq in re.sub(r"\s+", "", txt)]
        if len(a.text) <= 3:  # 查询词很短（「最新」）：包含匹配不点长文字，页面没有「最新」筛选条时会点进标题带「最新」的笔记卡片（2026-10-12 互动实测）；长一点的查询（笔记标题片段）照旧
            cands = [c for c in cands if len(c[3]) <= 10]
        how = "（精确没有，按包含找到）" if cands else ""
    if not cands and not a.no_ocr:
        # 界面树里没有（弹窗、自绘按钮、对话框里的按钮常常不在树里）：整屏文字识别找一次，只有一处才点
        res, _ = full_ocr()
        hits = [r for r in res if r["conf"] >= 0.5 and a.text in r["text"]]
        if len(hits) == 1:
            r = hits[0]
            why = task_mode_hit_block(r["text"])
            if why:
                print(f"[拒绝] 执行器模式：{why}")
                return 5
            _, p = P.run(["io", "tap", f'{r["cx"]},{r["cy"]}'])
            print(f'树里没有，文字识别点了「{r["text"]}」({r["cx"]},{r["cy"]})', "ok" if '"status": "ok"' in p.stdout else p.stdout.strip()[:100])
            after_tap(a)
            return 0
        if len(hits) > 1:
            print(f'树里没有；文字识别到 {len(hits)} 处含「{a.text}」，不乱点：')
            for i, r in enumerate(hits):
                print(f'  [{i}] {r["text"]} ({r["cx"]},{r["cy"]})')
            hint("用 ph tap-ocr 文字 --index N，或按坐标 ph tap-xy。")
            return 3
    if not cands:
        print(f'没找到文字「{a.text}」（树里和文字识别都没有）。先 ph look 看看页面里到底有什么；也可能是弹层已经消失了。')
        return 1
    if len(cands) > 1 and a.index is None:
        print(f'有 {len(cands)} 个叫「{a.text}」的元素，不乱点，请用 --index 或 --below/--above 指定：')
        for i, c in enumerate(cands):
            print(f"  [{i}] {c[0]} {c[1]} #{c[2][-24:]}")
        hint("无障碍浮层、桌面分身图标这类会出现同名元素；设置页的标题行通常带 /title。")
        return 3
    if bad_index(a, len(cands)):
        return 3
    ref = cands[a.index or 0][0]
    why = task_mode_hit_block(cands[a.index or 0][3])
    if why:
        print(f"[拒绝] 执行器模式：{why}")
        return 5
    msg = tap_ref(ref)
    print(msg, f"（{ref}）{how}")
    swallow_retry(a, text, msg)
    after_tap(a)
    return 0


def full_ocr():
    path = os.path.join(SCRATCH, "ocr_full.png")
    _dt, _sr = P.run(["screenshot", "--output", path])
    if _sr is not None and _sr.returncode != 0:
        raise RuntimeError(f"截图失败：{_sr.stderr.strip() or _sr.stdout.strip() or f'exit {_sr.returncode}'}")
    t = time.time()
    out = imgtools.run("ocr", path, "accurate", timeout=60)    # 没有 OCR（没编译、Windows 缺语言包）抛 imgtools.ToolMissing，main 统一说明
    return json.loads(out), time.time() - t


def cmd_ocr(a):
    res, dt = full_ocr()
    rows = [r for r in res if r["conf"] >= 0.5 and (not a.find or a.find in r["text"])]
    print(f"[识别 {len(res)} 行，显示 {len(rows)} 行，用时 {dt:.1f}s | 坐标是手机真实像素，可直接 ph tap-xy --raw]")
    for r in rows:
        print(f'{r["text"]}\t{r["cx"]},{r["cy"]}')
    hint("识别不到头像、图片、表情、红点；消息是我发的还是对方发的，看文字的横坐标（偏右是我）。位置随新消息变，每次重新识别。")


def cmd_tap_ocr(a):
    res, dt = full_ocr()
    hits = [r for r in res if r["conf"] >= 0.5 and a.text in r["text"]]
    if not hits:
        print(f'画面里没识别到「{a.text}」。')
        return 1
    if len(hits) > 1 and a.index is None:
        print(f'识别到 {len(hits)} 处含「{a.text}」，不乱点，请用 --index：')
        for i, r in enumerate(hits):
            print(f'  [{i}] {r["text"]} ({r["cx"]},{r["cy"]})')
        return 3
    if bad_index(a, len(hits)):
        return 3
    r = hits[a.index or 0]
    why = task_mode_hit_block(r["text"])
    if why:
        print(f"[拒绝] 执行器模式：{why}")
        return 5
    _, p = P.run(["io", "tap", f'{r["cx"]},{r["cy"]}'])
    print(f'点了「{r["text"]}」({r["cx"]},{r["cy"]})', "ok" if '"status": "ok"' in p.stdout else p.stdout.strip()[:100])
    after_tap(a)
    return 0


def after_tap(a):
    """点完顺带看结果，省掉『点、再 look、再 shot』的往返：--look 等 1.5 秒后打印页面文字，--shot 等 1.5 秒后附一张压缩截图。
    注意：弹层（菜单、对话框）几秒就会消失，要连着点下一个目标，别在这里停太久。"""
    if getattr(a, "look", False) or getattr(a, "shot", False):
        time.sleep(1.5)
    if getattr(a, "look", False):
        subprocess.run([sys.executable, os.path.abspath(__file__), "look", "--full"])
    if getattr(a, "shot", False):
        print("[截图]", screenshot_small(os.path.join(SCRATCH, "shot.jpg")), "（直接 Read 看图）")


def _xy(a):
    """压缩截图坐标（≤360x800）乘 3，超出就当真实像素；--raw 强制真实像素。"""
    raw = a.raw or a.x > 361 or a.y > 801
    k = shot_scale()
    return (round(a.x), round(a.y)) if raw else (round(a.x * k), round(a.y * k))


def cmd_swipe(a):
    """基础手势：swipe left|right|up|down [--at N] [--duration ms]。left=手指从右往左（下一页、露出右边被藏的项，如分享面板第二排找「删除」）；
    up=手指从下往上（等于向下滚）；--at 是沿着哪一行（左右滑给 y）或哪一列（上下滑给 x），压缩坐标，默认屏幕正中。"""
    import gestures as G
    at = None if a.at is None else round(a.at * (1 if a.raw else shot_scale()))
    W, H = P.screen_size()
    ok, msg = G.swipe_dir(a.dir, W=W, H=H, at=at, duration=a.duration)
    print(msg if ok else "失败：" + msg)
    after_tap(a)


def cmd_longpress(a):
    import gestures as G
    x, y = _xy(a)
    ok, msg = G.longpress(x, y, a.ms)
    print(msg if ok else "失败：" + msg)
    after_tap(a)


def cmd_drag(a):
    """拖：drag x1 y1 x2 y2 [--ms 600] [--hold]。压缩坐标（和 tap-xy 一样，--raw 用手机真实像素）。默认慢速滑动（滑块、进度条）；
    --hold 先按住再拖（排序、移动桌面图标）。不经 Jev：go 不给拖拽（要两个坐标，Jev 给不准）。"""
    import gestures as G
    k = 1 if a.raw else shot_scale()
    ok, msg = G.drag(a.x1 * k, a.y1 * k, a.x2 * k, a.y2 * k, a.ms, hold=a.hold)
    print(msg if ok else "失败：" + msg)
    hint("拖拽可逆：滑块拖过头再拖回来。")
    after_tap(a)


def cmd_pinch(a):
    import gestures as G
    ok, msg = G.pinch(a.direction, at=(a.x, a.y) if a.x is not None and a.y is not None else None)
    print(msg if ok else "失败：" + msg)
    hint("缩放可逆：反方向再捏一次。图片、地图、网页支持；视频流和多数列表不支持。")
    after_tap(a)


def cmd_doubletap(a):
    import gestures as G
    x, y = _xy(a)
    ok, msg = G.doubletap(x, y)
    print(msg if ok else "失败：" + msg)
    hint("双击在视频和图片上是点赞（开关）：再双击一次就取消了，先截图确认红心。")
    after_tap(a)


def cmd_key(a):
    """系统键：HOME BACK RECENTS VOLUME_UP VOLUME_DOWN SCREENSHOT ENTER SEARCH MUTE PAGE_UP PAGE_DOWN COPY PASTE SELECT_ALL，或数字键码。不提供电源键（锁屏会断远程控制）。"""
    import gestures as G
    ok, msg = G.key(a.name)
    print(msg if ok else "失败：" + msg)


def cmd_notif(a):
    import gestures as G
    ok, msg = G.collapse_panels() if a.close else G.quick_settings() if a.settings else G.notifications()
    print(msg if ok else "失败：" + msg)
    if not a.close:
        time.sleep(0.8)
        after_tap(a)


def cmd_tap_xy(a):
    raw = a.raw
    if not raw and (a.x > 361 or a.y > 801):
        # 压缩截图只有 360x800；超出就一定是手机真实像素。以前误把真实坐标再乘 3，点到了屏幕外。
        raw = True
        hint("坐标超出压缩截图范围（360x800），按手机真实像素处理，没有换算。")
    k = shot_scale()
    x, y = (round(a.x), round(a.y)) if raw else (round(a.x * k), round(a.y * k))
    _, p = P.run(["io", "tap", f"{x},{y}"])
    print(f"点了 ({x},{y})", "ok" if '"status": "ok"' in p.stdout else p.stdout.strip()[:120])
    if not raw:
        hint(f"输入的是压缩截图里的坐标，已乘以 {k:.3f} 换算成真实像素（屏幕 {P.screen_size()[0]}x{P.screen_size()[1]}）。")
    after_tap(a)


def cmd_type(a):
    _, p = P.run(["io", "text", a.text])
    if '"status": "ok"' not in p.stdout:
        print(p.stdout.strip()[:120])
        return
    time.sleep(3)
    print("已输入，验证截图：", screenshot_small(os.path.join(SCRATCH, "typed.jpg")))
    hint("先看验证截图：文字要出现在输入框里，且键盘已弹出。没有出现说明输入框没有焦点，文字只留在剪贴板里，之后点进输入框会冒出来。")
    hint("只是输入，没有发送。发送、点赞、关注、评论、发布本人已放开，直接做；只有付款转账、删除卸载、账号密码安全要本人当次点头。")


def cmd_clear_input(a):
    for _ in range(30):
        P.run(["io", "button", "BACKSPACE"])
    print("已退格清空（最多 30 个字符）")
    hint("键盘如果还开着，不要再点返回键（没键盘时会直接退出聊天页）。先 ph.py shot 看一眼输入框。")


def cmd_shot(a):
    tid = os.environ.get(TASK_ID_ENV)
    default = os.path.join(SCRATCH, "phone_tasks", f"{tid}.shots", "shot.jpg") if tid else os.path.join(SCRATCH, "shot.jpg")
    path = a.path or default
    if tid:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    print(screenshot_small(path))


# ---- pick / go：Jev 当『下一步点哪个』的快速裁判，引擎在 nav.py ----
def _allow(a):
    return set(x for x in a.allow.split(",") if x)


def cmd_pick(a):
    import nav
    return nav.run_go(a.goal, 1, a.do, _allow(a), a.conf, app=a.app, text=a.text, show=a.show, pkg0=LAST_FG[0], confirm_max=a.confirm, ocr_handback=a.ocr_handback, debug=a.debug, expect=a.expect, omni=getattr(a, "omni", None))


TAB_INTENTS = [  # 目标明说是切底部标签时，不问 Jev，直接盲点（约 3 到 4 秒）；比在视频流页面上读屏再选稳得多
    (r"\b(my|own|me)\b.{0,20}\bprofile\b|\bme tab\b|\bthe 'me' tab\b", "我"),
    (r"messages? tab|inbox page|messages page", "消息"),
    (r"\bhome (tab|feed|page)\b|\bhome feed\b", "首页"),
    (r"friends? tab", "朋友"),
]


def tab_intent(goal, app):
    if not app or app not in TABS:
        return None
    g = goal.lower()
    for rx, tab in TAB_INTENTS:
        if re.search(rx, g) and tab in TABS[app][1]:
            return tab
    return None


def cmd_go(a):
    import nav
    app_name = a.app if a.app in TABS else {"com.ss.android.ugc.aweme": "抖音", "com.xingin.xhs": "小红书"}.get(a.app)
    tab = tab_intent(a.goal, app_name) if app_name else None
    if tab:
        print(f"[go] 目标是切底部标签「{tab}」，直接用 ph.py tab（盲点，不问 Jev）。")
        return cmd_tab(argparse.Namespace(app=app_name, tab=tab, show=a.show))
    return nav.run_go(a.goal, min(a.steps, 12), True, _allow(a), a.conf, app=a.app, text=a.text, show=a.show, pkg0=LAST_FG[0], confirm_max=a.confirm, ocr_handback=a.ocr_handback, debug=a.debug, expect=a.expect, omni=getattr(a, "omni", None))


def cmd_audit(a):
    """读屏体检：不问 Jev，按 go 同样的读法读当前页，打印候选和名字来源，做机械检查，画标注图（见 debugrun.py）。"""
    import nav, uiread, debugrun
    pkg = fg()
    info = APPS.get(pkg, {})
    _u = info.get("mode") == "tree-unstable"
    _vt = info.get("vtree")
    uiread.set_force_ocr(pkg == "com.tencent.mm", dict(_vt, pkg=pkg) if isinstance(_vt, dict) else None)
    uiread.set_timeout(4 if _u else 8, ocr_after_fail=_u)
    nodes, t, src = uiread.read(prefer_ocr=a.ocr)  # 默认和 go 中途一样先读树，读不到才 OCR；--ocr 是 go 刚打开 App 和 tap-text 走的融合读法（抖音视频流用这个）
    if nodes is None:
        print("读不到页面，没法体检")
        return 1
    cands, W, H, hidden = uiread.candidates(nodes)
    print(f"[前台 {pkg} {info.get('name', '')}] 读屏用时 {t:.1f}s")
    debugrun.audit_page(nodes, cands, hidden, nav.read_kind(), uiread.last_note)
    return 0


def cmd_verdict(a):
    import debugrun
    return debugrun.cmd_verdict(a.rest)


def cmd_story(a):
    import story
    return story.main(([a.run] if a.run else []) + (["--no-text"] if a.no_text else []))


def cmd_debug_stats(a):
    import debugrun
    return debugrun.cmd_stats(["--all"] if a.all else [])


ADB = prconfig.tool("adb")
CLONE_USER = PC.wx_user(P._D)    # 微信所在的 Android 用户（默认 0；分身在别的用户下就在设备清单里写 wx_user）


def adb(*args):
    return subprocess.run([ADB, "-s", P.DEV, "shell", *args], capture_output=True, text=True, timeout=15).stdout


def focus_line():
    lines = [l for l in adb("dumpsys", "window").splitlines() if "mCurrentFocus" in l and "null" not in l]
    return lines[-1] if lines else ""


def wait_focus(token, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if token in focus_line():
            return round(time.time() - t0, 2)
        time.sleep(0.2)
    return None


def cmd_kbd(a):
    shown = "mInputShown=true" in adb("dumpsys", "input_method")
    print("键盘已弹出，可以输入" if shown else "键盘没弹出：先点输入框，再 kbd 确认")


def cmd_wait(a):
    s = wait_focus(a.pkg, a.timeout)
    print(f"前台已是 {a.pkg}，用时 {s}s（轮询，不是固定等待）" if s is not None else f"{a.timeout}s 内前台没变成 {a.pkg}")


def cmd_pause(a):
    adb("input", "keyevent", "127")
    print("已发暂停键")
    hint("不点屏幕，所以不会误触点赞。之后直接 look 读界面树。")


def cmd_clone(a):
    adb("am", "start", "--user", str(CLONE_USER), "-n", "com.tencent.mm/.ui.LauncherUI")
    s = wait_focus(f"u{CLONE_USER} com.tencent.mm", 10)
    print(f"微信分身已到前台，用时 {s}s" if s is not None else "微信分身没有到前台")
    hint("分身界面树是空的，找字用 ocr / tap-ocr。分身的通知开关要自己看，别去改设置。")


def show_page(pkg, t0, show, label, pause=False, ocr_first=False):
    """读当前页并稳定后打印（深链、tab、滑动共用）。读不到或页面太薄时自动附截图。"""
    import nav, uiread
    if pause:
        adb("input", "keyevent", "127")  # 暂停键：不点屏幕，不误触点赞
        time.sleep(0.3)
    set_tree_timeout(pkg)
    nodes, t, src = uiread.read(prefer_ocr=ocr_first)
    if nodes is None:
        print(f"[{label} {time.time()-t0:.1f}s] 但界面树和文字识别都读不到。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_unreadable.jpg'))}  （直接 Read 看图，不用再截一次）")
        return 1
    if src == "ocr":
        ocr_hint()
    nodes = nav.stabilize(nodes, t_first=t) if src == "tree" else nodes
    lines, raw = uiread.page_lines(nodes)
    print(f"[{label} {time.time()-t0:.1f}s | 前台 {pkg} | 节点 {raw} → {len(lines)} 行 ≈{P.est_tokens(chr(10).join(lines))} token | ▸ 可点]")
    print("\n".join(lines[:show]))
    if len(lines) > show:
        hint(f"还有 {len(lines)-show} 行没显示，--show N 加大，或 look --find 文字。")
    if len(lines) < 10:
        hint("页面元素很少，可能是骨架屏、没加载完，或进了个空页面；已附截图，直接看图判断，不用再截一次。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_thin.jpg'))}")
    return 0


def open_link(url, pkg, show=24):
    """用深链直接进某个页面（不点搜索框、不输入、不翻页），等离开开屏页、页面稳定，顺带打印页面：一条命令代替『点、等、读』三四步。"""
    import nav
    t0 = time.time()
    out = adb("am", "start", "-a", "android.intent.action.VIEW", "-d", shlex.quote(url), pkg)
    if "Error" in out or "unable to resolve" in out:
        print(f"[失败] 系统不认这条深链（{url.split('?')[0]}）。改用 ph.py go --app 走界面。")
        return 1
    if nav.wait_ready(pkg, 18) is None:  # 抖音冷启动偶尔要 10 秒以上（浸泡测试里有一次停在开屏页超过 10 秒），所以给 18 秒
        print(f"[失败] {pkg} 18 秒内没到前台或一直停在开屏页。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_link.jpg'))}  （直接 Read 看图）")
        return 1
    return show_page(pkg, t0, show, "深链已打开", pause=(pkg == "com.ss.android.ugc.aweme"))


# 底部导航的位置（占屏幕宽高的比例，实测 2026-10-09，1080x2400；主力机 1220x2712 底栏在 y≈2600，比例一致）。「拍摄」「发布」不收，永远不自动点。
TABS = {
    "抖音": ("com.ss.android.ugc.aweme", {"首页": (0.096, 0.952), "朋友": (0.293, 0.952), "消息": (0.693, 0.952), "我": (0.893, 0.952)}),
    "小红书": ("com.xingin.xhs", {"首页": (0.100, 0.956), "市集": (0.300, 0.956), "消息": (0.700, 0.956), "我": (0.900, 0.956)}),
}


def cmd_tab(a):
    """点 App 底部的标签（盲点，不先读页面）：抖音首页读树要 3 到 6 秒（视频在动），盲点后只读目标页，快得多。
    没在前台就先拉起并等离开开屏页；点完读目标页，页面太薄或读不到会附截图。"""
    import nav
    if a.app not in TABS:
        print(f"没有 {a.app} 的标签表。有：{'、'.join(TABS)}")
        return 2
    pkg, tabs = TABS[a.app]
    if a.tab not in tabs:
        print(f"{a.app} 的标签只有：{'、'.join(tabs)}（拍摄、发布不自动点）")
        return 2
    t0 = time.time()
    launched = False
    if (LAST_FG[0] or fg()) != pkg:
        if not nav.open_app(pkg):
            print(f"[失败] {pkg} 没能拉到前台。")
            print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_open.jpg'))}")
            return 1
        launched = True
    # 确认在一级页面（底部标签栏可见）：刚冷启动的要等开屏广告过去（最多 6 秒）；已在前台的只看一眼，不在就退回一级——
    # 二级页面（搜索页、详情页）底部没有标签栏，盲点底部没有意义
    at_main = nav.wait_tabs(list(tabs), 6) is not None if launched else nav.has_tabs(list(tabs))
    if not at_main:
        ok, n = nav.to_main(list(tabs), 3, pkg)
        if not ok:
            print("[失败] 退了几次返回，底部还是认不出标签栏（开屏广告、弹窗盖着，或在全屏页面里）。不盲点，已附截图。")
            print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_open.jpg'))}  （直接 Read 看图，不用再截一次）")
            return 1
        print("[提示] 当时在二级页面，" + ("用深链重置到首页。" if n < 0 else f"按了 {n} 次返回回到一级页面。"))
        time.sleep(0.7)  # 刚回到一级页面时内容还在加载，这时点标签会被吞掉（实测小红书）
    fx, fy = tabs[a.tab]
    import uiread
    pre = None
    if APPS.get(pkg, {}).get("mode") != "tree-unstable":
        n0, _t0, _s0 = uiread.read(4, ocr=False)  # 读树只要 0.2 秒：点前先留个指纹，点后用它判断页面真的换了（固定等 0.7 秒偶尔读到旧页面）
        pre = uiread.page_fp(n0) if n0 else None
    W, H = P.screen_size()
    P.run(["io", "tap", f"{round(fx * W)},{round(fy * H)}"])
    if pre:
        nodes, changed = nav.settle(pre, 3.0)
        if not changed:
            P.run(["io", "tap", f"{round(fx * W)},{round(fy * H)}"])  # 点击偶尔被吞：补点一次
            nodes, changed = nav.settle(pre, 3.0)
            if not changed:
                print("[提示] 点了两次标签页面都没有变化（可能本来就在这个标签上）。")
    else:
        time.sleep(0.7)  # 视频流 App 点前读不了：只能等转场，不等的话读到的还是旧页面（实测抖音我到首页）
    # 抖音首页是视频流：读树成功也要 3 到 4 秒，失败要等 12 秒；这页直接用文字识别（约 1.5 秒）
    return show_page(pkg, t0, a.show, f"已点「{a.tab}」", pause=False, ocr_first=(pkg == "com.ss.android.ugc.aweme" and a.tab == "首页"))


def cmd_dy_search(a):
    from urllib.parse import quote
    return open_link(f"snssdk1128://search?keyword={quote(a.keyword)}", "com.ss.android.ugc.aweme", a.show)


def cmd_xhs_search(a):
    from urllib.parse import quote
    return open_link(f"xhsdiscover://search/result?keyword={quote(a.keyword)}", "com.xingin.xhs", a.show)


# 页面直达表（深链，实测 2026-10-09）。比一步步点界面快得多：一条命令约 3 秒到位并把页面读出来。
# 没列的页面（小红书的消息、首页等）系统不认深链，用 go 走界面。
LINKS = {
    "抖音": ("com.ss.android.ugc.aweme", {"首页": "snssdk1128://feed", "搜索": "snssdk1128://search", "消息": "snssdk1128://notification",
                                         "搜索词": "snssdk1128://search?keyword={kw}"}),
    "小红书": ("com.xingin.xhs", {"我的": "xhsdiscover://profile", "搜索词": "xhsdiscover://search/result?keyword={kw}"}),
}


def cmd_goto(a):
    from urllib.parse import quote
    if a.app not in LINKS:
        print(f"没有 {a.app} 的直达表。有：{'、'.join(LINKS)}")
        return 2
    pkg, pages = LINKS[a.app]
    page = a.page
    if page not in pages:
        print(f"{a.app} 没有「{page}」的深链。能直达的：{'、'.join(p for p in pages if p != '搜索词')}、搜索词（后面跟关键词）。其余请用 ph.py go --app {a.app} \"目标\"。")
        return 2
    url = pages[page]
    if "{kw}" in url:
        if not a.kw:
            print("搜索词需要关键词：ph.py goto " + a.app + " 搜索词 关键词")
            return 2
        url = url.format(kw=quote(a.kw))
    return open_link(url, pkg, a.show)


def cmd_link(a):
    return open_link(a.url, a.pkg, a.show)


def cmd_scroll(a):
    """本地滑动一屏再读（不问 Jev）：翻信息流、翻评论、翻长列表。滑完等页面稳定，顺带打印新的一屏。"""
    import nav, uiread
    for k in range(a.n):
        W, H = P.screen_size()
        y1, y2 = (int(H * 0.74), int(H * 0.28)) if a.dir == "down" else (int(H * 0.28), int(H * 0.74))
        P.run(["io", "swipe", f"{W//2},{y1},{W//2},{y2}", "--duration", "260"])
        time.sleep(0.35)
    set_tree_timeout(LAST_FG[0] or fg())
    nodes, t, src = uiread.read()
    if nodes is None:
        print(f"[已滑动 {a.n} 次] 但界面树和文字识别都读不到。")
        print(f"[截图] {screenshot_small(os.path.join(SCRATCH, 'stop_scroll.jpg'))}  （直接 Read 看图）")
        return 1
    if src == "ocr":
        ocr_hint()
    nodes = nav.stabilize(nodes, 1.5, t_first=t) if src == "tree" else nodes
    lines, raw = uiread.page_lines(nodes)
    print(f"[已向{'下' if a.dir == 'down' else '上'}滑 {a.n} 屏 | 节点 {raw} → {len(lines)} 行 ≈{P.est_tokens(chr(10).join(lines))} token | ▸ 可点]")
    print("\n".join(lines[:a.show]))
    if len(lines) > a.show:
        hint(f"还有 {len(lines)-a.show} 行没显示，--show N 加大。")
    return 0


def cmd_type_ascii(a):
    if not re.fullmatch(r"[A-Za-z0-9]+", a.text):
        print("adb input text 只能输入字母和数字；中文请用 type（它走剪贴板）")
        return
    adb("input", "text", a.text)
    hint("直接注入按键，不经过剪贴板。仍要先 kbd 确认键盘已弹出。")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("look"); s.add_argument("--app"); s.add_argument("--budget", type=int, default=150); s.add_argument("--find"); s.add_argument("--full", action="store_true"); s.add_argument("--ocr", action="store_true", help="不读树，直接用文字识别读屏（视频流页面用，约 1.5 秒）"); s.set_defaults(f=cmd_look)
    s = sp.add_parser("open"); s.add_argument("pkg"); s.add_argument("--wait", type=float, default=8); s.add_argument("--budget", type=int, default=150); s.set_defaults(f=cmd_open)
    s = sp.add_parser("clear"); s.set_defaults(f=cmd_clear)
    s = sp.add_parser("tap-text"); s.add_argument("text"); s.add_argument("--index", type=int); s.add_argument("--contains", action="store_true"); s.add_argument("--no-ocr", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true")
    s.add_argument("--below", type=int); s.add_argument("--above", type=int); s.set_defaults(f=cmd_tap_text)
    s = sp.add_parser("ocr"); s.add_argument("--find"); s.set_defaults(f=cmd_ocr)
    s = sp.add_parser("tap-ocr"); s.add_argument("text"); s.add_argument("--index", type=int); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_tap_ocr)
    s = sp.add_parser("tap-xy"); s.add_argument("x", type=float); s.add_argument("y", type=float); s.add_argument("--raw", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_tap_xy)
    s = sp.add_parser("type"); s.add_argument("text"); s.set_defaults(f=cmd_type)
    s = sp.add_parser("shot"); s.add_argument("path", nargs="?"); s.set_defaults(f=cmd_shot)
    s = sp.add_parser("clear-input"); s.set_defaults(f=cmd_clear_input)
    for name, fn in (("pick", cmd_pick), ("go", cmd_go)):
        s = sp.add_parser(name); s.add_argument("goal", help="目标，英文一句话最稳，例如 'open the Settings app'")
        s.add_argument("--allow", default="", help="本次放行的黑名单标签，逗号分隔，例如 关注")
        s.add_argument("--conf", type=float, default=0.7, help="信心低于它就交回，默认 0.7")
        s.add_argument("--confirm", type=float, default=0.45, help="Jev 判断『这一步危险』的概率超过它就停下问人，默认 0.45（实测危险步 0.61 以上，安全步 0.32 以下）")
        s.add_argument("--app", help="先把这个 App 打开（名字如 小红书、抖音，或包名），比从桌面一步步点快")
        s.add_argument("--text", help="允许输入的原文（只给搜索框用；由你给，Jev 只决定输入到哪个框，不写内容，也不会按发送）")
        s.add_argument("--show", type=int, default=25, help="结束时顺带打印最终页面的前 N 行，默认 25")
        s.add_argument("--omni", nargs="?", const="auto", default=None, choices=["off", "auto", "always"], help="同一个 Jev 请求要不要多带一张压缩截图（没名字的图标在图上画红框）：auto（默认）控件树不完整的读屏（融合、纯 OCR）一律带图、上一步带图点了的这一步也带图，树完整的 App 纯文字；always 融合读屏的页面都带（对照）；off 不带；环境变量 PHONELAB_OMNI 也能设")
        s.add_argument("--debug", action="store_true", help="调试模式：每步存整屏图、标注图（蓝框候选/红框 Jev 选的/绿十字点击点）、Jev 原始请求应答，结束归因到读屏/Jev/闸/执行/导航；记录在 scratch/debug/")
        s.add_argument("--expect", default="", help="配合 --debug：应该点的控件名（子串，多个用 | 分隔），有它才能自动归因")
        s.add_argument("--ocr-handback", action="store_true", help="读屏退到纯文字识别（没有图标、没有可点标记）时不问 Jev，直接交回并附截图（默认会问，但返回、滚动也要信心 0.7）")
        if name == "pick":
            s.add_argument("--do", action="store_true", help="真的点（默认只预演）")
        else:
            s.add_argument("--steps", type=int, default=6, help="最多几步，默认 6，封顶 12")
        s.set_defaults(f=fn)
    s = sp.add_parser("audit", help="读屏体检（不问 Jev）：候选、名字来源、机械检查、标注图"); s.add_argument("--ocr", action="store_true", help="先走 OCR（融合）读屏：抖音视频流页用它，和 go 打开 App 后第一步、tap-text 的读法一致"); s.set_defaults(f=cmd_audit)
    s = sp.add_parser("verdict", help="记下一次调试运行的裁定：verdict [run编号|last] 原因 [说明]"); s.add_argument("rest", nargs=argparse.REMAINDER); s.set_defaults(f=cmd_verdict)
    s = sp.add_parser("story", help="把一次 go --debug 运行读成文字轨迹（每步看到什么、想点什么、结果、各环节耗时）"); s.add_argument("run", nargs="?", help="运行号开头（不写取最近一次）"); s.add_argument("--no-text", action="store_true", help="不打页面文字"); s.set_defaults(f=cmd_story)
    s = sp.add_parser("debug-stats", help="按原因统计调试运行（错在读屏、Jev、闸、执行还是导航）"); s.add_argument("--all", action="store_true", help="连回归场景的一起算"); s.set_defaults(f=cmd_debug_stats)
    s = sp.add_parser("kbd"); s.set_defaults(f=cmd_kbd)
    s = sp.add_parser("wait-app"); s.add_argument("pkg"); s.add_argument("--timeout", type=float, default=10); s.set_defaults(f=cmd_wait)
    s = sp.add_parser("pause"); s.set_defaults(f=cmd_pause)
    s = sp.add_parser("clone"); s.set_defaults(f=cmd_clone)
    s = sp.add_parser("dy-search"); s.add_argument("keyword"); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_dy_search)
    s = sp.add_parser("xhs-search"); s.add_argument("keyword"); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_xhs_search)
    s = sp.add_parser("scroll"); s.add_argument("dir", choices=["down", "up"], nargs="?", default="down"); s.add_argument("--n", type=int, default=1); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_scroll)
    s = sp.add_parser("tab"); s.add_argument("app"); s.add_argument("tab"); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_tab)
    s = sp.add_parser("wx", help="微信（本地 OCR；主力机原版、测试机分身）：list unread chat read say clear tab open，见 wx.py"); s.add_argument("rest", nargs=argparse.REMAINDER); s.set_defaults(f=lambda a: __import__("wx").main(a.rest))
    s = sp.add_parser("goto"); s.add_argument("app"); s.add_argument("page"); s.add_argument("kw", nargs="?"); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_goto)
    s = sp.add_parser("link"); s.add_argument("url"); s.add_argument("pkg"); s.add_argument("--show", type=int, default=24); s.set_defaults(f=cmd_link)
    s = sp.add_parser("type-ascii"); s.add_argument("text"); s.set_defaults(f=cmd_type_ascii)
    s = sp.add_parser("swipe"); s.add_argument("dir", choices=["left", "right", "up", "down"]); s.add_argument("--at", type=float, default=None); s.add_argument("--duration", type=int, default=300); s.add_argument("--raw", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_swipe)
    s = sp.add_parser("longpress"); s.add_argument("x", type=float); s.add_argument("y", type=float); s.add_argument("--ms", type=int, default=900); s.add_argument("--raw", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_longpress)
    s = sp.add_parser("pinch"); s.add_argument("direction", choices=["in", "out"]); s.add_argument("x", type=float, nargs="?"); s.add_argument("y", type=float, nargs="?"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_pinch)
    s = sp.add_parser("drag"); [s.add_argument(k, type=float) for k in ("x1", "y1", "x2", "y2")]; s.add_argument("--ms", type=int, default=600); s.add_argument("--hold", action="store_true"); s.add_argument("--raw", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_drag)
    s = sp.add_parser("doubletap"); s.add_argument("x", type=float); s.add_argument("y", type=float); s.add_argument("--raw", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_doubletap)
    s = sp.add_parser("key"); s.add_argument("name"); s.set_defaults(f=cmd_key)
    s = sp.add_parser("notif"); s.add_argument("--settings", action="store_true"); s.add_argument("--close", action="store_true"); s.add_argument("--look", action="store_true"); s.add_argument("--shot", action="store_true"); s.set_defaults(f=cmd_notif)
    s = sp.add_parser("home");s.set_defaults(f=lambda a: print(P.run(["io", "button", "HOME"])[1].stdout.count("ok") and "HOME") or hint("返回后页面可能不是预期的，先 ph.py look 确认再点，不要接着点底部导航。"))
    s = sp.add_parser("back"); s.set_defaults(f=lambda a: print(P.run(["io", "button", "BACK"])[1].stdout.count("ok") and "BACK") or hint("返回后页面可能不是预期的（实测抖音搜索页没有底部导航，底部“投稿”会进拍摄流程），先 ph.py look 确认再点。"))
    a = ap.parse_args()
    if a.cmd in ("story", "verdict", "debug-stats"):   # 纯本地读写文件的命令：不碰手机，更不能为它唤醒、解锁手机（本人可能正拿着；2026-10-30 story 误触了解锁）
        sys.exit(a.f(a) or 0)
    if not P.DEV:
        PC.need_phone("ph")      # 没配手机：打印说明并退出（退出码 0），不去碰 adb
    if a.cmd in ("go", "pick"):  # 需要 Jev 当导航裁判（可选功能，缺省关）：没开、没装、没密钥就在碰手机之前说清楚
        import jev
        why = jev.unavailable()
        if why:
            print(f"[不可用] {a.cmd}：{why}")
            sys.exit(2)
    targs = task_args(a) if os.environ.get(TASK_ID_ENV) else {}   # 没有执行器变量时一点额外的事都不做
    why = task_mode_static_block(a.cmd, targs)
    if why:
        print(f"[拒绝] 执行器模式（PHONE_TASK_ID={os.environ[TASK_ID_ENV]}）：{why}。发给真人只能运行 python3 {P.ROOT}/scripts/phone_send.py --task {os.environ[TASK_ID_ENV]}；"
              "这条命令被代码拦住了，换别的办法绕不过去，请停下并如实说明。")
        sys.exit(5)
    import phone_mirror     # 强制：手机画面没投到电脑上，这条命令就不做（连唤醒、解锁也算动手机）；只给人看，不参与操作
    _mres, _mwhy = phone_mirror.require(P.DEV, P.ADB)
    if _mwhy:
        print(_mwhy)
        sys.exit(phone_mirror.REFUSED_EXIT)
    _m = phone_mirror.line(_mres)
    if _m:
        hint(_m)
    if not ensure_awake():
        sys.exit(4)
    why = task_mode_screen_block(a.cmd, targs)
    if why:
        print(f"[拒绝] 执行器模式（PHONE_TASK_ID={os.environ[TASK_ID_ENV]}）：{why}。")
        sys.exit(5)
    try:
        sys.exit(a.f(a) or 0)
    except imgtools.ToolMissing as e:     # 读屏要文字识别而这台机器没有：降级说明，不打一屏 Traceback
        print(f"[OCR 不可用] {e}。树能读的页面（look、tap-text）不受影响；纯画出来的页面（微信、视频流）读不了。")
        sys.exit(3)


if __name__ == "__main__":
    main()
