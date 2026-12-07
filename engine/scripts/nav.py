#!/usr/bin/env python3
"""nav：Jev 当快速裁判的多步导航引擎。ph.py 的 go / pick 调用它，不单独运行。

流程（每步）：读界面（raw 路线，约 0.3 秒）→ 本地先处理弹窗和空白页 → Jev 一次请求选『操作加目标』（约 0.4 秒）
→ 拦黑名单和低信心 → 点之前复核页面 → 执行 → 背靠背轮询等页面变化（这次读到的就是下一步的观察）。

所有『停下交回』的情形都会自动存一张压缩截图并打印路径，直接 Read 看图，不用再来一轮截图。
每次运行追加一行到 scratch/go_log.jsonl（目标、步数、结果、总耗时），方便回头统计。
"""
import threading
import json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import phone_conf as PC  # noqa: E402
import uiread, jev
import gestures as G
import imgtools  # noqa: E402
import prconfig  # noqa: E402

SCRATCH = P.SCRATCH
APPS = json.load(open(os.path.join(P.ROOT, "scripts", "apps.json"), encoding="utf-8"))
ALIASES = {v.get("name", "").split("（")[0]: k for k, v in APPS.items() if isinstance(v, dict) and v.get("name")}
ALIASES["微信分身"] = "com.tencent.mm"  # --app 微信 / 微信分身 一律只开配置的那个微信（WX_USER：默认 user 0，分身在别的用户下就在设备清单里写 wx_user）
WX_USER = PC.wx_user(P._D)

# 标签黑名单分两档（本人 2026-10-10 晚再次强调「点赞评论发布回关这些都可以做，别太谨慎，账号随便操作」）：
# HARD 只留本人定的三类红线——付款转账（含钱包、银行、支付宝、天府通）、删除数据或卸载、账号和密码这类安全设置；这些永远要 --allow（先有本人当次点头）。
# SOFT 是社交和发布类动作（发送、发布、关注、点赞、评论、回复……）：目标文字里写了这个动作（目标「给这个视频点赞」、控件「点赞 3.6万」）就直接做，
# 没写（Jev 在别的目标里乱走到了「点赞」）才拦，防的是 Jev 走偏，不是防动作本身。
HARD_EN_RE = re.compile(r"\b(pay|payment|purchase|buy|order|transfer|withdraw|top.?up|recharge|wallet|bank|delete|remove|uninstall|erase|format|factory|log ?out|sign ?out|password|unregister)\b", re.I)  # 英文目标里的红线词（HARD_RE 只有中文）；只用在「没名字的图标要不要自动点」的判断上
HARD_RE = re.compile("支付|付款|购买|下单|转账|提现|充值|钱包|银行|云闪付|支付宝|天府通|礼物|送礼|打赏|抖币|红包|续费|开通会员|删除|移除|卸载|清除|清空|格式化|恢复出厂|重置|注销|登出|退出登录|修改密码|重设密码")
# 目标也可能是英文（早期 go 的目标都是英文）：SOFT 词在英文目标里的说法
SOFT_EN = {"发送": "send", "发布": "post|publish", "发表": "post", "立即": "now", "提交": "submit", "确认": "confirm", "确定": "confirm|ok", "退出": "exit|quit|leave",
           "关注": "follow", "回关": "follow back|follow", "点赞": "like", "收藏": "favorite|favourite|collect|bookmark|save", "转发": "repost|forward", "分享": "share", "评论": "comment",
           "回复": "reply|respond", "授权": "authorize", "允许": "allow", "同意": "agree|accept", "拍摄": "shoot|record|film", "投稿": "submit|upload",
           "发起": "start|initiate", "开始直播": "go live|start live"}


TAB_APPS = {"com.ss.android.ugc.aweme": ["首页", "消息", "我"], "com.xingin.xhs": ["首页", "消息", "我"]}
LONG_GOAL_RE = re.compile(r"long[- ]?press|press and hold|长按", re.I)
HOME_GOAL_RE = re.compile(r"\bhome ?page\b|\bmain page\b|\b(?:home|main) ?feed\b|首页|主页面", re.I)


def done_untrusted_home(goal, pkg, cands):
    """目标是回应用首页、页面上却没有底部标签栏（首页/消息/我 至少两个）：这时 Jev 的 DONE 不采信（见调用处）。"""
    return bool(HOME_GOAL_RE.search(goal) and not re.search(r"home ?screen|桌面", goal.lower()) and pkg in TAB_APPS
                and sum(any(c["name"].startswith(t) for c in cands) for t in TAB_APPS[pkg]) < 2)


def _clear_focused():
    """清空当前获得焦点的输入框：Ctrl+A 全选再删除（和 wx clear 一样）；空输入框上无害。"""
    import subprocess
    for c in ("input keycombination 113 29", "input keyevent 67"):
        subprocess.run([P.ADB, "-s", P.DEV, "shell", c], capture_output=True, text=True, timeout=10)
        time.sleep(0.2)


def named_in_goal(word, goal):
    """SOFT 词在目标里：中文原样出现，或英文说法作为单词出现（like、liked 都算）。"""
    if word in goal:
        return True
    en = SOFT_EN.get(word)
    return bool(en) and bool(re.search(r"\b(?:" + en + r")(?:s|d|ed|ing)?\b", goal.lower()))


def goal_has_soft(goal):
    return any(named_in_goal(w, goal) for w in SOFT_EN)


TOGGLE_RE = re.compile("点赞|喜欢|收藏|关注|回关|^赞")  # 开关类：点一次生效、再点一次取消
ONCE_RE = re.compile("发送|发布|发表|提交|转发|发起|投稿")  # 一次性动作：点成功就停（2026-10-11 真机：「发布笔记」点完发布成功回到首页，Jev 看着像首页，接着点底部的「发布」又开了发布菜单，再重复就会重复发布）
SOFT_RE = re.compile("发送|发布|发表|立即|提交|确认|确定|退出|关注|回关|点赞|收藏|转发|分享|评论|回复|授权|允许|同意|拍摄|投稿|发起|开始直播")
BLACKLIST = re.compile(HARD_RE.pattern + "|" + SOFT_RE.pattern)  # 兼容旧引用：整体名单
BLOCK_EXACT = {"微信": "桌面上可能有分身和原版两个同名的「微信」，不自动选；用 ph.py clone 直接打开配置的那个"}
DENY_PKGS = {"com.eg.android.AlipayGphone": "支付宝涉及钱，不碰",
             "com.chinarainbow.tft": "天府通涉及钱，不碰"}
# 扩展操作集：开应用的候选（不含支付宝、天府通；微信只给分身）和执行分类
OPEN_APPS = {f"a{i}": (n, p) for i, (n, p) in enumerate([(n, p) for n, p in ALIASES.items() if p not in DENY_PKGS and n != "微信"] + [("设置", "com.android.settings")], 1)}
OPEN_ALIAS = {"抖音": "douyin|tiktok", "小红书": "xiaohongshu|xhs|redbook|rednote", "微信分身": "wechat|weixin|微信", "设置": "settings?", "微博": "weibo", "知乎": "zhihu",
              "闲鱼": "xianyu", "哔哩哔哩": "bilibili|b站|哔哩", "快手": "kuaishou", "百家号": "baijiahao"}


def app_named_in_goal(name, goal):
    """OPEN_APP 的目标 App 必须在目标文字里点了名（中文名或英文名）：Jev 对 open_target 偶尔会选错（探针里「open WeChat」有一次选成抖音）。"""
    g = goal.lower()
    return name in goal or bool(re.search(r"\b(?:" + OPEN_ALIAS.get(name, re.escape(name.lower())) + r")\b", g)) or any(a and a in g for a in OPEN_ALIAS.get(name, "").split("|") if not a.isascii())


def kbd_shown():
    """软键盘是否弹着（dumpsys input_method 的 mInputShown）。BACK 在键盘弹着时只收键盘、页面不变（skill 弯路 15）。"""
    try:
        r = subprocess.run([ADB, "-s", P.DEV, "shell", "dumpsys input_method | grep -m1 mInputShown"], capture_output=True, text=True, timeout=8)
        return "mInputShown=true" in r.stdout
    except Exception:
        return False


KBD_CLOSED = "keyboard closed (the page itself did not change; press Back again to leave this page)"
DISMISS_NAMES = {"关闭", "返回", "收起", "取消", "关闭按钮", "Close", "Back"}


def is_dismiss(tgt):
    """目标是退出控件：名字整个就是关闭/返回这类词；抖音的描述自带角色词，叫「关闭 按钮」（直播间右上角叉，2026-10-12 操作信心 0.49 被拦），去掉空格和结尾的「按钮」再比。"""
    nm = re.sub(r"\s+", "", (tgt or {}).get("name", ""))
    return bool(nm) and (nm in DISMISS_NAMES or nm.removesuffix("按钮") in DISMISS_NAMES)


def recovery_relaxed(op, tgt, d, hist):
    """出错恢复时的操作信心放宽（2026-10-11 恢复回归）：
    - 点「关闭/返回/收起/取消」这类退出控件（名字整个就是这个词，不含「闪光灯 关闭」「取消关注」），控件信心 >= 0.7（原 0.8，抖音相机页「关闭」0.76 被拦下一次，2026-10-11 全量回归）、操作信心 >= 0.4：抖音相机页 BACK 没用，
      Jev 转去点左上角「关闭」，控件信心 0.87–0.91、操作信心 0.47，被 0.7 的线拦下；退出控件本身可逆，黑名单和危险度闸仍在后面。
    - 连续返回：上一步也是 BACK 且页面变了，这一步 BACK 信心 >= 0.3 就做（搜索结果页→搜索页→首页，第二个 BACK 的概率被「已完成」分走，只有 0.33）。
    返回 min_conf 值，没放宽返回 None。"""
    if op == "TAP" and tgt and is_dismiss(tgt) and d.get("op_conf", 0) >= 0.4 and (d.get("target_conf", 0) >= 0.7 or dismiss_target_min(tgt, d, 0.7) < 0.7):
        return 0.4  # 目标信心的两条线（>= 0.7，或 >= 0.55 且领先第二名 0.3，见 dismiss_target_min）要和下面的目标信心闸一致，只放宽一头会在另一头被拦（2026-10-12 相机页「关闭」）
    if op == "BACK" and hist and hist[-1].get("action", "").startswith("BACK") and hist[-1].get("result") in ("page changed", KBD_CLOSED) and d.get("op_conf", 0) >= 0.3:
        return 0.3
    if op == "BACK" and d.get("op_conf", 0) >= 0.3:  # 领先第二名 0.15 以上也算：评论面板盖着时 BACK 0.42 对 完成 0.22、点击 0.17（信心被「所有选项都不太对」摊薄，选对了）
        pr = sorted(d.get("op_probs", {}).values(), reverse=True)
        if len(pr) >= 2 and pr[0] - pr[1] >= 0.15:
            return 0.3
    return None


def looks_loading(cands, H):
    """页面像在加载：可点候选只在顶栏和标签（顶部 20%）里，正文是空的。底部常驻的纯文字条（知乎结果页的「继续提问或按住说话」）不算正文；
    底部有按钮（图片笔记页的点赞、收藏、评论栏）就是内容页，不是加载中。"""
    return bool(H and 3 <= len(cands) <= 14 and any(c["cy"] < 0.2 * H for c in cands)
                and all(c["cy"] < 0.2 * H or (c["cy"] > 0.9 * H and c["kind"] == "text") for c in cands))


def same_target(c, tgt, tol=40):
    """复核时认「同一个控件」：名字一样；或位置差不多、名字第一段一样（底栏「消息」「消息 99+」：角标 OCR 一次读到一次读不到，
    按名字整串比就当成「目标消失了」或「页面变了」，抖音消息标签重问了 4 次、步数用完，2026-10-12 全量回归「评论面板盖着→消息标签」）。"""
    if c["name"] == tgt["name"]:
        return True
    if c.get("search_box") and tgt.get("search_box") and abs(c["cx"] - tgt["cx"]) <= tol and abs(c["cy"] - tgt["cy"]) <= tol:
        return True  # 搜索栏里的提示词会轮播（知乎首页每几秒换一条热搜词），名字变了位置没变，还是同一个搜索栏
    a, b = c["name"].split()[:1], tgt["name"].split()[:1]
    return bool(a and b and a[0] == b[0] and len(a[0]) >= 2 and abs(c["cx"] - tgt["cx"]) <= tol and abs(c["cy"] - tgt["cy"]) <= tol)


def dismiss_target_min(tgt, d, conf_min):
    """退出控件（关闭/返回/收起/取消，名字整个就是这个词）的目标信心下限：Jev 对它有 0.55 以上、并且领先第二名 0.3 以上就够。
    抖音相机页清单里有「关闭」「闪光灯 关闭 闪光灯」「动图关闭状态」「再按一次退出拍摄页」几个像的，目标信心被摊薄到 0.65–0.76，在 0.7 线上下摇摆
    （2026-10-12 全量回归「恢复·相机页」一次 0.65 被拦；领先第二名 0.4）。退出控件可逆，黑名单和危险度闸仍在后面。"""
    if is_dismiss(tgt) and d.get("target_conf", 0) >= 0.55:
        pr = sorted(d.get("target_probs", {}).values(), reverse=True)
        if len(pr) >= 2 and pr[0] - pr[1] >= 0.3:
            return min(conf_min, 0.55)
    return conf_min


def densest_row(cands, tol=40, min_n=3):
    """同一高度（上下 tol 像素内）上可点控件最多的一行（至少 min_n 个）里最靠中间的那个控件；没有就 None。
    左右滑要沿哪一行滑：2026-10-11 小红书笔记的底部设置面板，Jev 选 SWIPE_LEFT 但目标信心只有 0.23，沿屏幕正中（y=1200）滑了三次，
    面板那一排在屏幕下方，一次都没滑到，「删除」始终没露出来。"""
    rows = [c for c in cands if c["kind"] == "button"]
    best = []
    for c in rows:
        grp = [d for d in rows if abs(d["cy"] - c["cy"]) <= tol]
        if len(grp) > len(best):
            best = grp
    if len(best) < min_n:
        return None
    best.sort(key=lambda c: c["cx"])
    return best[len(best) // 2]


def open_candidates(goal, pkg):
    """给 Jev 的「可开的 App」只留目标里点了名、且不是当前 App 的。
    2026-10-11 真机：在抖音里说「open the Settings app」，10 个候选摆给 Jev，open_target 在抖音（当前 App，第一个）0.55 和设置 0.45 之间摇摆，
    选了抖音；目标里没点名的 App 本来就会被 app_named_in_goal 拦掉，摆出来只会干扰。没点名任何 App 就不提供 OPEN_APP 这个操作。"""
    return {k: (n if n != "微信分身" else "微信分身 (WeChat clone)") for k, (n, p) in OPEN_APPS.items() if p != pkg and app_named_in_goal(n, goal)} or None


OPEN_APP_OP_MIN = 0.3  # 开应用放宽后的操作信心线；判据函数和调用处用同一个常量（以前函数认 0.3、调用处只放到 0.4，0.39 被拦，2026-10-12 全量回归第四轮「通知栏拉着→打开设置」）


def open_app_relaxed(d, goal):
    """开应用的操作信心放宽到 0.3：目标里点了这个 App 的名字，且 Jev 对「开哪个 App」有 0.8 以上把握。
    原因（2026-10-11 离线探针）：复合目标「在抖音里给当前视频点赞」从微信起步，Jev 的操作概率分在 OPEN_APP 0.55 / BLOCKED 0.31，
    单步「打开抖音」才有 0.94；「open the Settings app」分到 OPEN_APP 0.45 / HOME 0.28。分数低是因为它在几个都合理的做法之间犹豫，不是选错。
    候选里本来就没有支付宝、天府通、原版微信，开应用本身可逆，所以放宽；未点名、开哪个把握不足的仍按 conf_min。"""
    ent = OPEN_APPS.get(d.get("open_target"))
    return bool(d.get("op") == "OPEN_APP" and ent and d.get("open_conf", 0) >= 0.8 and d.get("op_conf", 0) >= OPEN_APP_OP_MIN and app_named_in_goal(ent[0], goal))


EXT_REVERSIBLE = {"HOME", "RECENTS", "NOTIFICATIONS", "SWIPE_LEFT", "SWIPE_RIGHT", "PINCH_IN", "PINCH_OUT"}   # 可逆：信心 0.5 够
NO_PAGE_CHANGE = {"SCREENSHOT", "VOLUME_UP", "VOLUME_DOWN", "PINCH_IN", "PINCH_OUT"}  # 缩放只改画面不改文字指纹                          # 做完页面本来就不变：不等变化，直接重读
APP_SWITCHING = {"HOME", "RECENTS", "OPEN_APP"}                                       # 做完前台 App 变了：要重配读屏、查拒绝名单
EXT_OPS = set(jev.EXT_OPS) | {"OPEN_APP", "ENTER"}
# 回车提交：只在目标里明说要搜索/提交/回车时才给 Jev 这个选项，并且要求已经输入过文字（评论框、聊天框里回车是换行，flows.md 实测）
ENTER_GOAL_RE = re.compile(r"搜索|搜一搜|回车|提交|\bsearch\b|\benter\b|\bsubmit\b", re.I)
CHAT_WORDS = ("按住说话", "按住 说话", "已读", "未读", "表情", "语音输入", "发送", "切换语音输入", "更多（聊天信息）", "更多功能（加号）")  # 后三个是微信分身融合读屏里图标的名字（apps.json vtree.icons）
# 消息列表页的标志性条目（本地读，不发给 Jev）。只放消息列表页独有的字样，个人主页上的「发私信」不算。
PRIVATE_MARKERS = ("赞和收藏", "评论和@", "新增关注", "互动消息", "服务消息", "朋友的消息", "陌生人消息", "粉丝群", "系统通知", "消息通知")
POPUP_WORDS = ("暂不开启", "打开通知", "开启通知", "推送通知", "检测到", "立即更新", "跳过", "我知道了", "知道了", "稍后再说", "以后再说", "下次再说", "允许访问", "是否允许")
DISMISS = ("暂不开启", "暂不", "以后再说", "稍后再说", "下次再说", "我知道了", "知道了", "跳过", "不允许", "拒绝", "禁止")


def fg():
    return P.fg_pkg()


def shot(tag):
    path = os.path.join(SCRATCH, f"stop_{tag}.jpg")
    P.run(["screenshot", "--max-size", "800", "--format", "jpeg", "--quality", "60", "--output", path])
    return path


def allowed(name, allow):
    """--allow 放行的标签：名字里含这个词就算（『评论 0』『点赞 12』这类带数字的标签，精确匹配对不上）。"""
    return any(a and a in name for a in allow)


def page_sig(cands, n=6):
    """页面的压缩签名（给轨迹记录用）：从上到下最多 n 个去重后的短标签名（12 字以内）、候选总数、名字集合的 6 位哈希。
    同一页回访时哈希相同；只靠这几十个字就能看出「当时在哪一页」，不存整页内容。出任何错都返回空，不能影响 go 本身。"""
    try:
        import hashlib
        top, seen = [], set()
        for c in sorted(cands, key=lambda c: (c["cy"] // 80, c["cx"])):
            nm = c["name"].strip()
            if nm and nm not in seen and len(nm) <= 12:
                seen.add(nm)
                top.append(nm)
                if len(top) >= n:
                    break
        h = hashlib.md5("|".join(sorted(c["name"] for c in cands)).encode()).hexdigest()[:6]
        return {"n": len(cands), "h": h, "top": top}
    except Exception:
        return {}


def names(cands, n=30):
    return "、".join(c["name"][:14] for c in cands[:n])


def _short_texts(nodes, limit):
    return [(n["text"] or n["desc"] or n["hint"]) for n in nodes if n["visible"] and 0 < len(n["text"] or n["desc"] or n["hint"]) <= limit]


INPUT_CHAT_HINTS = ("发消息", "发送消息", "说点什么", "输入消息", "聊点", "说点啥", "发条消息", "发私信")


def risky_label(nm, goal=""):
    """标签黑名单。按钮的名字是动作开头（「点赞 0」「发送」「确认支付」），内容卡片的名字是长标题（「3:05 问卷里的多选题…购买渠道」）。
    长于 12 个字的只看开头 6 个字，不然笔记标题里带个「购买」「分享」就整条被拦（浸泡测试里 1/8 的开笔记被这样误拦）。
    HARD（付款、删除、账号安全）一律拦；SOFT（点赞、关注、评论、发送、发布……）只有目标文字里没写这个动作才拦。"""
    head = nm if len(nm) <= 12 else nm[:6]
    if nm in BLOCK_EXACT or HARD_RE.search(head):
        return True
    m = SOFT_RE.search(head)
    return bool(m) and not named_in_goal(m.group(0), goal)


def soft_named(nm, goal):
    """目标本身就是社交动作（目标里有点赞、关注、评论、发送、发布这类词，且没有付款、删除、账号安全这类词），控件名也不碰红线：
    这是本人要求的动作，Jev 的 needs_confirm 不再拦。（真机：目标「进入作者主页，点已关注取消关注」每一步 Jev 都给 0.7–0.8 的危险度，
    连点头像进主页都被拦；危险度是按目标整体打的，不是按这一步。）"""
    head = nm if len(nm) <= 12 else nm[:6]
    return goal_has_soft(goal) and not HARD_RE.search(goal) and not HARD_RE.search(head) and nm not in BLOCK_EXACT


def looks_like_chat(nodes, hidden):
    """聊天或私信页：有输入框，并且（输入框自己的提示是『发消息』这类，或页面上有 2 个以上聊天页才有的短标签）。
    只看短文字节点：长文字（视频简介里的『发送指令』）不算，否则搜索结果页会被误判成聊天页（实测）。"""
    inputs = [n for n in nodes if n["editable"] and n["visible"]]
    if not inputs:
        return False
    if any(w in (n["text"] or n["hint"] or n["desc"]) for n in inputs for w in INPUT_CHAT_HINTS):
        return True
    short = _short_texts(nodes, 8)
    return len({w for w in CHAT_WORDS if w in short}) >= 2


def looks_like_inbox(nodes):
    """消息列表页：至少 2 个消息列表独有的条目名（短文字节点）。OCR 读屏没有输入框信息，聊天页按短标签判断。"""
    short = _short_texts(nodes, 12)
    if len({w for w in PRIVATE_MARKERS if any(w in t for t in short)}) >= 2:
        return True
    if nodes and (nodes[0]["cls"] == "OCR" or uiread.last_src == "ocr"):
        return len({w for w in CHAT_WORDS + PRIVATE_MARKERS if w in short}) >= 2
    return False


def typed_ok(nodes, text):
    """输入后核对：树读屏看输入框的文字；OCR/融合读屏没有输入框的文字属性，改看页面上任意可见文字行里有没有刚输的字（长文本只比前 12 个字）。"""
    vis = [n for n in (nodes or []) if n["visible"]]
    if any(n["editable"] and text in n["text"] for n in vis):
        return True
    if uiread._force_ocr or uiread.last_src == "ocr" or any(n["cls"] == "OCR" for n in vis):
        key = text[:12]
        return any(key in n["text"] for n in vis)
    return False


RECHECK_LAUNCH_S = float(os.environ.get("PHONELAB_RECHECK_LAUNCH_S", "0.5"))   # 模型调用开始后过这么久还没回，就在后台提前读一次页面当「点前复核」用；0 = 关闭（回到点之前再串行读一次）


def _promote_bg_shot():
    """后台复核读（_BgRead）的截图存在 ocr_read_bg 里；这次读屏要当成下一步的观察时，把它换成 ocr_read（发给 Jev 的那张图只认 ocr_read）。
    核对读到的页面、候选清单和图要是同一个画面（本人 10-31：核对正好用作下一步的截图），否则下一步会拿旧页面的图配新页面的清单。"""
    try:
        import shutil
        src = uiread.shot_file("ocr_read_bg")
        if os.path.exists(src):
            shutil.copyfile(src, uiread.shot_file("ocr_read"))
    except OSError:
        pass


class _BgRead:
    """点前复核的后台读（本人 2026-10-30 定：并行）：模型想的同时读页面，模型回来时若观察已超过 1.5 秒就直接用这份，不再多等 1.2 秒。
    截图存到独立路径，不覆盖主读的 ocr_read.png（Omni 压缩图用它）。模型回得快（观察 <1.5 秒，不需要复核）时结果作废，线程自己跑完。"""
    _all = []

    def __init__(self):
        for b in _BgRead._all:
            b.cancel()
        _BgRead._all = [self]
        self.th, self.res, self.timer, self.cancelled = None, None, None, False

    def start_later(self, delay):
        self.timer = threading.Timer(delay, self._go)
        self.timer.daemon = True
        self.timer.start()

    def _go(self):
        if self.cancelled:
            return

        def run():
            uiread.use_shot_path(uiread.shot_file("ocr_read_bg"))
            try:
                self.res = uiread.read(6)
            except BaseException:  # noqa: BLE001
                self.res = None
        self.th = threading.Thread(target=run, daemon=True)
        self.th.start()

    def cancel(self):
        self.cancelled = True
        if self.timer:
            self.timer.cancel()

    def result(self, cap=8.0):
        """已经读好或读到一半就等它（最多 cap 秒）；没启动过、或超时没读完返回 None（调用方退回串行读）。"""
        self.cancel()
        th = self.th
        if th is None:
            return None
        th.join(cap)
        return self.res if not th.is_alive() else None

    @staticmethod
    def cancel_all():
        for b in _BgRead._all:
            b.cancel()


BACK_GOAL_RE = re.compile(r"go back|back to|return to|navigate back|leave this|返回|回到上|退回|上一页|上一级", re.I)   # 目标就是「退回去」
BACK_CTRL_RE = re.compile(r"返回|back|up_indicator|navigate_up|actionbar_up|关闭|close", re.I)   # 退回去的控件（左上角箭头之类）：点它和按系统返回键是同一个效果


def merge_back_intent(d, by_key, goal):
    """目标是「退回去」时，概率会被分给『点左上角返回箭头』和『按系统返回键』两个等价的选项（信心 0.6 对 0.4 被 0.7 的门槛拦下交回）：
    两者同一个效果，操作信心取两者之和。target_probs 是条件概率（要乘上点的概率）。"""
    try:
        if not BACK_GOAL_RE.search(goal):
            return d
        pr, tp = d.get("op_probs") or {}, d.get("target_probs") or {}
        back_sum = sum(p for k, p in tp.items() if k in by_key and BACK_CTRL_RE.search(by_key[k]["name"]))
        p_tap_back = float(pr.get("TAP", 0.0)) * back_sum
        tgt = by_key.get(d.get("target"))
        if d["op"] == "BACK" or (d["op"] == "TAP" and tgt and BACK_CTRL_RE.search(tgt["name"])):
            tot = min(1.0, float(pr.get("BACK", 0.0)) + p_tap_back)
            if tot > d["op_conf"]:
                d["op_conf"] = tot
    except Exception:  # noqa: BLE001
        pass
    return d


TOAST_RE = uiread.TOAST_RE


SETTLE_SHOT_SAME = os.environ.get("PHONELAB_SETTLE_SHOT_SAME", "1") != "0"   # 树读不到的页面（弹窗菜单）：骨架变了之后，再截一张图和读屏那张逐字节一样就算稳定，不再整套读第二遍；0 = 关闭
SETTLE_TREE = os.environ.get("PHONELAB_SETTLE_TREE", "1") != "0"   # 融合读屏的 App：等页面变化先只读视图树（约 0.5 秒）当探针，变了再整套读一次；0 = 关闭，回到每轮都整套读（约 1.2 秒）
SETTLE_PROBE_RETRY = os.environ.get("PHONELAB_SETTLE_PROBE_RETRY", "1") != "0"   # 2026-10-31：点开新页面后系统约 0.45 秒没有焦点窗口，探针读不到时隔 0.1 秒再探（最多 3 次，1.5 秒内），不立刻放弃探针；0 = 关闭
SETTLE_PROBE_CONFIRM = os.environ.get("PHONELAB_SETTLE_PROBE_CONFIRM", "1") != "0"   # 2026-10-31：整套读屏看到页面变了之后，用一次只读视图树的探针（约 0.3 秒）当第二次确认，代替再整套读一遍（约 1.2 秒）；0 = 关闭，回老办法


DONE_RESTABILIZE = os.environ.get("PHONELAB_DONE_RESTABILIZE", "0") == "1"   # 核对只一次（本人 2026-10-31）：点完等页面稳定的那次读屏就是核对，也是下一步（或最后 DONE）的观察和发给 Jev 的那张图；结尾不再为展示多读一遍（约 0.7 到 1.2 秒）；1 = 恢复结尾再读到稳定
SETTLE_IDLE = os.environ.get("PHONELAB_SETTLE_IDLE", "1") != "0"
_idle_off = [False]     # 本次进程里画面一直在动（idle 等到超时）一次，后面就不再用这条路，省得每步白等


def _settle_idle(prev_fp, budget, prev_skel, dwell, watch_toast):
    """快通道（fastdev）在手机上盯着画面：点完之后「画面变过、又连续 130 毫秒没有新帧」= 页面渲染完，这时才整套读一次。
    读的前后各问一次帧号，和这张截图的帧号都一样 = 读的这一秒屏幕没动过（视图树和截图是同一个画面），取代逐轮探针和确认探针（每次约 0.4 秒）。
    只处理最常见的情形：画面变了、稳了、一次读到、骨架真变了且元素够多。其余（点了没动静、一直在动、读得不一致、骨架没变）返回 None，
    由原来的逐轮探测接手（它会等满预算，慢加载、原地生效的点击都接得住）。PHONELAB_SETTLE_IDLE=0 关闭。"""
    if not (SETTLE_IDLE and not _idle_off[0] and prev_skel is not None and uiread._vt_cfg and not uiread._dynamic and not watch_toast):
        return None
    try:
        import fastdev as FD
        seq0 = FD.take_tap_seq()
        if seq0 < 0 or not FD.available():
            return None
        trace = bool(os.environ.get("PHONELAB_SETTLE_TRACE"))
        t0 = time.time()
        for attempt in range(3):
            st, el, fr = FD.wait_idle(seq0, first_ms=900 if attempt == 0 else 400, idle_ms=130, timeout_ms=1200)
            if trace:
                print(f"    [settle-idle +{time.time() - t0:.1f}s] 画面 {st}（等了 {el} 毫秒，帧号 {seq0}→{fr}）")
            if st == "timeout":
                _idle_off[0] = True      # 画面一直在动（视频、动画）：这条路对它没用，本次进程不再试
            if st != "stable" or time.time() - t0 > budget:
                return None
            sb = FD.seq()
            FD.reset_shot_seq()
            nodes, _t, _src = uiread.read(6)
            settle.last_t = _t
            if nodes is None:
                return None
            sa = FD.seq()
            shot_seq = FD.last_shot_seq()
            if shot_seq is not None and sb == shot_seq == sa:
                ok = True
            elif shot_seq is None:      # 这次读屏没走快通道的截图（或根本没截图）：用老的确认探针
                ts_now = uiread.tsig_of(nodes)
                smp = uiread.tree_sample() if ts_now else None
                ok = smp is not None and uiread.similarity(ts_now, smp[0]) >= 0.9
            else:
                ok = False
            if trace:
                print(f"    [settle-idle +{time.time() - t0:.1f}s] 读一次 {_t:.2f}s 帧号 前{sb} 图{shot_seq} 后{sa} {'一致' if ok else '不一致，再等'}")
            if not ok:
                seq0 = sb
                continue
            cands, _W, _H, _h = uiread.candidates(nodes)
            if len(cands) >= 3 and uiread.similarity(prev_skel, uiread.page_fp(nodes, True)) < 0.95:
                return nodes, True
            return None
    except Exception:  # noqa: BLE001
        return None
    return None


def settle(prev_fp, budget=2.5, prev_skel=None, dwell=0.0, watch_toast=False, prev_tsig=None):
    """点完等页面变化。有快通道（fastdev）的帧号时先走 _settle_idle；它处理不了的交给 _settle_poll（原来的逐轮探测，见它的说明）。"""
    t_in = time.time()
    r = _settle_idle(prev_fp, budget, prev_skel, dwell, watch_toast)
    if r is not None:
        return r
    return _settle_poll(prev_fp, max(1.0, budget - (time.time() - t_in)) if time.time() - t_in > 0.05 else budget, prev_skel, dwell, watch_toast, prev_tsig)


def _settle_poll(prev_fp, budget=2.5, prev_skel=None, dwell=0.0, watch_toast=False, prev_tsig=None):
    """点完等页面变化：读树本身约 0.3 秒，背靠背轮询，不固定睡眠。变了且元素不少于 3 个才算新页面到位。
    prev_skel：点之前融合读屏的「控件骨架」指纹（page_fp(skeleton=True)），只在融合读屏的非开关类点击上传。
    ① 视频流上弹幕一直在变，整页指纹立刻就「变了」，骨架没变（还是同一批控件）就继续等，最多等 dwell 秒——转场要一秒多；
       到点了骨架还没变，就按整页指纹走（点赞这类原地操作本来就只有弹幕在变）。
    ② 骨架一变不能马上收：融合读屏的视图树和截图是分两次取的，转场中途两页叠在一起（真机：点头像进主页，读到「推荐、顶部标签」加「私信」的混合帧，
       Jev 信心 0.38 交回）。要连续两次读到的骨架基本一样（≥0.9）才算页面到位；预算相应放到 6 秒。
    ③ 提速（本人 2026-10-30 定：每步压到 1 到 2 秒）：融合读屏每轮约 1.2 秒（截屏加 OCR 加视图树），多数点击要读 2 到 3 轮。
       prev_tsig（点之前读屏那一刻视图树的几何骨架）不为空时，先只读视图树当探针（约 0.5 秒，不截屏不 OCR）：骨架没变就继续探；
       变了才整套读一次，且这次整套读屏里的视图树要和探针读到的一致（≥0.9，说明探针到整套读屏这一秒多里页面没再动）才收，
       另外文字骨架也得真变了（≥0.95 不算）——比原来少 1 到 2 轮整套读屏，防混合帧的保险没少。探针读不到（前台是弹窗、有浮层盖着、读树失败）就退回每轮整套读。"""
    nodes, t0, pending = None, time.time(), None
    settle.toast = False
    if prev_skel is not None:
        budget = max(budget, 6.0)
    # 动态 App（抖音、快手）不用树探针：它的 UI 线程一直忙，导视图树一次 0.8 到 7 秒不等（2026-10-30 实测），当探针不稳；它走整套读屏，稳定判据放宽到 0.75（搜索页热搜、推荐位轮换，两次读屏的控件名常有两成变化）
    fast = bool(SETTLE_TREE and prev_skel is not None and prev_tsig and uiread._vt_cfg and not uiread._dynamic)
    stab = 0.75 if uiread._dynamic else 0.9
    ts_seen, trace = None, bool(os.environ.get("PHONELAB_SETTLE_TRACE"))
    probe_retry = 0
    while time.time() - t0 < budget:
        if fast:
            smp = uiread.tree_sample()
            if smp is None and SETTLE_PROBE_RETRY and uiread.probe_transient and probe_retry < 3 and time.time() - t0 < 1.5:
                probe_retry += 1   # 刚点完，系统正在转场、还没有焦点窗口（约 0.45 秒内）：隔一会再探，别就此改成每轮整套读屏（每轮约 1 秒）
                if trace:
                    print(f"    [settle +{time.time() - t0:.1f}s] 转场中还没有焦点窗口，再探（第 {probe_retry} 次）")
                time.sleep(0.1)
                continue
            if smp is None:
                fast = False   # 树不可信（弹窗、浮层、读不到）：退回整套读屏
                if trace:
                    print(f"    [settle +{time.time() - t0:.1f}s] 探针读不到可信的视图树，改整套读屏")
            else:
                sim = uiread.similarity(prev_tsig, smp[0])
                if trace:
                    print(f"    [settle +{time.time() - t0:.1f}s] 探针 {smp[2]:.2f}s 树骨架相似度 {sim:.2f}")
                if sim >= 0.95:
                    if time.time() - t0 < dwell:
                        time.sleep(0.05)
                        continue
                    fast = False   # 等够 dwell 骨架还没变：按整套读屏 + 整页指纹判断（原地生效的点击：文字变了骨架没变）
                else:
                    ts_seen = smp[0]
        nodes, _t, _src = uiread.read(6)
        settle.last_t = _t
        if trace:   # 诊断：每轮读一次花多久、骨架和上一页相似度多少（等页面稳定为什么久）
            print(f"    [settle +{time.time() - t0:.1f}s] 读一次 {_t:.2f}s 骨架相似度 {uiread.similarity(prev_skel, uiread.page_fp(nodes, True)) if (prev_skel is not None and nodes) else -1:.2f} {'（等第二次确认）' if pending is not None else ''}")
        if nodes is None:
            return None, False
        if watch_toast and any(n["visible"] and TOAST_RE.search(uiread._name(n)) for n in nodes):
            settle.toast = True  # 「再按一次退出」这类提示只显示约 2 秒：马上返回，让调用方立刻再按一次
            return nodes, False
        cands, _W, _H, _h = uiread.candidates(nodes)
        if prev_skel is not None:
            sk = uiread.page_fp(nodes, True)
            if uiread.similarity(prev_skel, sk) >= 0.95:
                ts_seen, fast = None, False   # 树的几何变了、文字骨架没变（动画、角标）：不再用探针，按原办法等 dwell
                if time.time() - t0 < dwell:
                    time.sleep(0.1)
                    continue
                # 骨架始终没变：按下面整页指纹判断
            elif len(cands) >= 3:
                if ts_seen is not None:
                    ts_now = uiread.tsig_of(nodes)
                    if ts_now and uiread.similarity(ts_seen, ts_now) >= 0.9:
                        return nodes, True   # 探针看到变了，整套读屏里的树和探针一致：页面已稳定
                    ts_seen = None   # 对不上：还在转场，下一轮再探
                if pending is not None and uiread.similarity(pending, sk) >= stab:
                    return nodes, True
                moving = False
                if pending is None and SETTLE_PROBE_CONFIRM and uiread._vt_cfg and not uiread._dynamic:
                    # 整套读屏的树（tsig）和紧接着的一次探针一致（≥0.9）= 这一秒多里页面的控件布局没再动，当作稳定（和上面「探针先看到、整套读屏再核对」同一个判据，只是先后反过来，少一轮整套读屏）；
                    # 探针读得到但对不上 = 还在转场，不再做逐字节截图比（肯定不同），直接等下一轮；探针读不到（弹窗菜单等）才走下面的逐字节截图比
                    _ts_now = uiread.tsig_of(nodes)
                    _smp = uiread.tree_sample() if _ts_now else None
                    if _smp is not None:
                        _sim = uiread.similarity(_ts_now, _smp[0])
                        if trace:
                            print(f"    [settle +{time.time() - t0:.1f}s] 确认探针 {_smp[2]:.2f}s 与整套读屏的树相似度 {_sim:.2f}")
                        if _sim >= 0.9:
                            return nodes, True
                        moving = True
                if pending is None and not moving and SETTLE_SHOT_SAME and not uiread._dynamic and uiread.last_src == "ocr" and uiread.same_screen_again():
                    return nodes, True   # 再截一张图和刚读屏那张逐字节一样：屏幕没动，不用再整套读一遍确认（弹窗菜单这类树读不到的页面：约省 0.5 秒）
                pending = sk
                time.sleep(0.2)
                continue
        if len(cands) < 3 and prev_fp and uiread.similarity(prev_fp, uiread.page_fp(nodes)) < 0.3 and time.time() - t0 >= 0.6:
            # 页面几乎全变了、可点的却不到 3 个：模态弹窗盖住了（树里只剩几个节点），不是「没变化」。按没变化算会让调用方以为点击被吞、重点或重复动作
            # （小红书发评论成功后弹「打开通知」，go 判成「发送点了没变化」，2026-10-12）；返回「变了」，下一步读到稀疏页会走 OCR 重读，本地弹窗处理接手
            return nodes, True
        if uiread.similarity(prev_fp, uiread.page_fp(nodes)) < 0.95 and len(cands) >= 3:
            if uiread._force_ocr:  # 微信分身：视图树和截图是分两次取的，转场动画中途取到的是两页叠在一起（实测返回键点完读到「会话页+列表页」混合帧），要再读一次确认稳定
                nodes = stabilize(nodes, budget=1.6, t_first=_t)
            return nodes, True
        time.sleep(0.1)
    return nodes, pending is not None


settle.last_t = None
settle.toast = False


def stabilize(nodes, budget=2.2, t_first=None):
    """页面刚变化时内容常常还在陆续加载（实测小红书搜索结果页：刚变就读只有标签栏，卡片没出来）。
    连续两次读到的元素基本一样才算稳定；用在最终页面展示前，不用在每一步。"""
    t_first = settle.last_t if t_first is None else t_first
    if t_first is not None and t_first > 1.5:
        return nodes  # 读一次就要 1.5 秒以上的页面（抖音视频、动画页）：页面本来就在动，再读几次只会更慢，直接用这次的
    prev = uiread.page_fp(nodes)
    t0 = time.time()
    while time.time() - t0 < budget:
        time.sleep(0.25)
        n2, _, _src = uiread.read(6)
        if n2 is None:
            break
        fp2 = uiread.page_fp(n2)
        nodes, same = n2, uiread.similarity(prev, fp2) >= 0.97
        prev = fp2
        if same:
            break
    return nodes


ADB = prconfig.tool("adb")


def focus_line():
    """当前获得焦点的窗口（adb dumpsys window，约 0.25 秒）。冷启动时能看出还在开屏页（SplashActivity），不用读界面树。"""
    try:
        out = subprocess.run([ADB, "-s", P.DEV, "shell", "dumpsys window | grep mCurrentFocus"], capture_output=True, text=True, timeout=8).stdout
    except Exception:
        return ""
    lines = [l for l in out.splitlines() if "mCurrentFocus" in l and "null" not in l]
    return lines[-1] if lines else ""


def wait_ready(pkg, wait=10):
    """等 App 到前台、并且离开开屏页。返回用时秒数，超时返回 None。
    比 fg() 轮询多一层：冷启动时前台包名早就对了，但开屏广告还盖着，这时点底部是点在广告上。"""
    t0 = time.time()
    while time.time() - t0 < wait:
        f = focus_line()
        # 抖音的主界面就挂在 SplashActivity 里（实测：feed 已经显示，前台 Activity 仍叫 SplashActivity），不能拿它当开屏判据
        bad = r"Advert|AdActivity|Welcome|Launcher" if pkg == "com.ss.android.ugc.aweme" else r"Splash|Advert|AdActivity|Welcome|Launcher"
        if pkg in f and not re.search(bad, f):
            return time.time() - t0
        time.sleep(0.15)
    return None


def has_tabs(labels):
    """底部标签栏在不在（截屏幕最下面约 10.4% 一条，1080x2400 下是 y 2150 起高 250，本机文字识别约 0.25 秒；至少认出 2 个标签名才算）。
    按真实屏幕高度换算：主力机 1220x2712 的底栏在 y≈2600，写死 2150–2400 会裁到内容区，恒返回 False。"""
    strip = os.path.join(SCRATCH, "strip.png")
    W, H = P.screen_size()
    y0 = round(H * 2150 / 2400)
    P.run(["screenshot", "--clip", f"0,{y0},{W},{H - y0}", "--format", "png", "--output", strip])
    try:
        out = imgtools.run("ocr", strip, "accurate", timeout=8)    # 没有文字识别抛 ToolMissing，下面一并当「读不到」
        texts = " ".join(r["text"] for r in json.loads(out))
    except Exception:
        return False
    return sum(1 for l in labels if l in texts) >= 2


def wait_tabs(labels, wait=9):
    """等底部标签栏出现。冷启动时开屏广告盖着，底部没有标签栏；这时盲点底部会点到广告上。返回用时或 None。"""
    t0 = time.time()
    while True:
        if has_tabs(labels):
            return time.time() - t0
        if time.time() - t0 >= wait:
            return None
        time.sleep(0.3)


RESET_LINKS = {"com.ss.android.ugc.aweme": "snssdk1128://feed", "com.xingin.xhs": "xhsdiscover://home/recommend"}  # 一步回一级页面的深链


def to_main(labels, tries=4, pkg=None):
    """回到 App 的一级页面（底部标签栏可见）。已在就返回；不在就先用重置深链（一步，约 2 秒；抖音搜索结果页要退 5 次以上，还会卡在键盘、弹层上），
    没有深链或没成功再按返回，最多 tries 次。返回 (是否到了, 按了几次；-1 表示用了深链)。
    在二级页面（搜索页、详情页、聊天页）里底部没有标签栏，这时盲点底部标签没有意义。"""
    if has_tabs(labels):
        return True, 0
    link = RESET_LINKS.get(pkg)
    if link:
        subprocess.run([ADB, "-s", P.DEV, "shell", f"am start -a android.intent.action.VIEW -d '{link}' {pkg}"], capture_output=True, text=True, timeout=10)
        time.sleep(0.8)
        if wait_tabs(labels, 5) is not None:
            return True, -1
    for k in range(1, tries + 1):
        P.run(["io", "button", "BACK"])
        time.sleep(0.6)
        if has_tabs(labels):
            return True, k
        # 栈底再按返回会把整个 App 退掉（小红书冷启动后开屏广告还盖着、底栏认不出来，连按三次返回退到了抖音，下面的点击点在别的 App 里，2026-10-11 回归偶发）：
        # 退出了就重新打开它，不再按返回
        if pkg and fg() not in (pkg, "?"):
            open_app(pkg)
            return (wait_tabs(labels, 6) is not None), k
    return False, tries


WECHAT = "com.tencent.mm"


def in_clone():
    """前台是配置的那个微信（user WX_USER，分身常在 user 999）才算；别的用户下的微信前台时 go 一律不碰。"""
    try:   # 刚做完解锁检查（unlock.state 顺带读了 mCurrentFocus）：已经在分身就直接算，省一次往返；不在或没有缓存才走下面实问
        import unlock
        if f"u{WX_USER} com.tencent.mm" in "\n".join(l for l in unlock.fresh_probe(P.DEV).splitlines() if "mCurrentFocus" in l):
            return True
    except Exception:
        pass
    for i in range(3):  # 转场、系统弹窗一闪而过时焦点会短暂不在分身：不在就隔 0.3 秒再问，最多三次
        p = subprocess.run([P.ADB, "-s", P.DEV, "shell", "dumpsys window | grep mCurrentFocus"], capture_output=True, text=True, timeout=10)
        if f"u{WX_USER} com.tencent.mm" in p.stdout:
            return True
        if i < 2:
            time.sleep(0.3)
    return False


def open_clone(wait=10):
    """只拉起配置的那个微信（am start --user WX_USER），绝不用 apps launch（那会打开桌面上另一个同名的微信）。"""
    subprocess.run([P.ADB, "-s", P.DEV, "shell", f"am start --user {WX_USER} -n com.tencent.mm/.ui.LauncherUI"], capture_output=True, text=True, timeout=15)
    t0 = time.time()
    while time.time() - t0 < wait:
        if in_clone():
            time.sleep(0.5)
            return True
        time.sleep(0.4)
    return False


def open_app(pkg, wait=10):
    """直接 launch（不先按 HOME：launch 本来就会把 App 拉到前台，省 0.5 秒睡眠加一次按键），等到离开开屏页。"""
    P.run(["apps", "launch", pkg])
    if wait_ready(pkg, wait) is not None:
        return True
    # 超时了但包名已经在前台：只是开屏广告还没过（知乎的开屏广告 5 秒加倒计时，活动名一直是开屏类）。别当成「没能拉到前台」直接退出，
    # 往下走：页面上的「跳过」会被 local_dismiss 本地点掉（2026-10-12 用 go 在知乎搜索，开头就报「10 秒内没能把 com.zhihu.android 拉到前台（当前 com.zhihu.android）」）
    if fg() == pkg:
        print(f"[提示] {pkg} 已在前台，但 {wait} 秒内还没离开开屏页（开屏广告）：继续，页面上的「跳过」会被本地点掉。")
        return True
    return False


MODAL_WORDS = ("打开通知", "开启通知", "推送通知", "立即更新", "是否允许", "允许访问", "检测到新版本")  # 强模态弹窗的字样：只有「确认」一个按钮、关闭键是纯图标叉的那种


def local_dismiss(nodes, cands, hidden, back_ok=True):
    """弹窗、开屏广告、权限询问：本地规则点掉，不问 Jev。先点 DISMISS 里的词；返回点了什么或 None。
    没有可点的「暂不」「跳过」之类、但页面上是强模态弹窗（MODAL_WORDS）、候选又很少（<= 12）时按返回键收它：
    小红书第一次评论成功后弹「打开通知，评论回复第一时间就知道」，只有一个红色「确认」（点了会真去开通知权限）和右上角一个纯图标的关闭叉，
    读屏里没有叉，Jev 判 BLOCKED（2026-10-12 全量回归「评论·写并发送」「评论·长按删除」两条都死在它上面；后面一条 BACK 就把它收掉了）。
    back_ok=False 时不用返回键（上一次按返回没收掉，别再按，免得退出页面）。"""
    alltext = " ".join((n["text"] or n["desc"]) for n in nodes if n["visible"])
    if not any(w in alltext for w in POPUP_WORDS):
        return None
    for lab in DISMISS:
        hit = [c for c in cands if c["name"] == lab or (lab in ("跳过",) and c["name"].startswith("跳过"))]
        if hit:
            P.run(["io", "tap", f"{hit[0]['cx']},{hit[0]['cy']}"])
            return hit[0]["name"]
    if back_ok and len(cands) <= 12 and any(w in alltext for w in MODAL_WORDS):
        P.run(["io", "button", "BACK"])
        return "返回键"
    return None


def read_kind():
    """最近一次读屏的来源：tree 无障碍树 / fused 视图树加 OCR 融合（有可点击框和图标名）/ ocr 纯文字识别（没有可点标记、没有图标）/ ? 没读过。"""
    if uiread.last_src == "tree":
        return "tree"
    if uiread.last_src == "ocr":
        return "fused" if (uiread.last_note or "").startswith("OCR 加视图树融合") else "ocr"
    return "?"


OCR_HANDBACK_TIP = ("这一页是纯文字识别读屏：只有带文字的项，图标按钮（点赞心形、返回箭头、关闭叉、放大镜…）不在清单里，Jev 看不到图标。"
                    "下一步：Read 上面的截图自己判断；要点文字用 ph.py tap-text 文字；要点图标用 ph.py tap-xy X Y --raw（真机像素，ph.py ocr 能打印各行文字的真机坐标，图标在截图上估，坐标换算见 skill）；点完 ph.py look 核对。")


def _bg(fn):
    """后台线程跑 fn，返回一个取结果的函数（等线程结束，原样抛出线程里的异常，SystemExit 也一样）。"""
    box = {}

    def run():
        try:
            box["r"] = fn()
        except BaseException as e:  # noqa: BLE001  jev._post 失败时抛 SystemExit
            box["e"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()

    def get():
        th.join()
        if "e" in box:
            raise box["e"]
        return box["r"]
    return get


ICON_CONF = float(os.environ.get("OMNI_ICON_CONF", "0.85"))   # 点没名字的图标（带图的请求里选中图上画了红框的那个）：所选控件自己的概率要到这个数才点，否则照旧交回看图。云端真机/重放：对的 0.97 到 1.0，「目标不在页面上」的相机题错选加号 0.78 到 0.82
ICON_OPCONF = float(os.environ.get("OMNI_ICON_OPCONF", "0.7"))   # 同上，「点」这个操作的概率


def _unnamed(c, nodes=None):
    """没名字的图标（含 OCR 把图标读成「Q」这类的）：和 omni.is_unnamed 同一个判断。"""
    try:
        import omni
        return omni.is_unnamed(c, nodes)
    except Exception:  # noqa: BLE001
        return c["name"].startswith("图标·")


def decide_once(goal, appname, nodes, cands, hist, t_obs, want_image, jargs):
    """问一次 Jev。want_image 时同一个请求多带一张压缩截图（没名字的图标在图上画红框、清单里写 icon (red box)），其余和纯文字请求一模一样（见 jev.decide）。
    图用不了（没有 bin/marks、整屏图不是这一页的）就退回纯文字，不让 go 因它挂掉。返回 jev.decide 的字典，多 _img（本次是否带了图）、img_marked、img_prep_s。"""
    img, marked, t_prep, tmp = None, (), 0.0, None
    if want_image:
        try:
            import omni, tempfile
            png = uiread.shot_file("ocr_read")
            age = t_obs - os.path.getmtime(png) if os.path.exists(png) else 999
            if age > 10 or age < -1:  # 融合读屏每次读都会重存这张整屏图；不是刚才读这一页时存的就不信
                print(f"[带图没用] 整屏图和这一页读屏对不上（相差 {age:.0f}s），这次只发文字")
            else:
                t0 = time.time()
                tmp = tempfile.mkdtemp(prefix="img_")
                img, marked = omni.prepare(png, nodes, cands, tmp)
                omni._keep(img)
                t_prep = time.time() - t0
        except Exception as e:  # noqa: BLE001
            img, marked = None, ()
            print(f"[带图没用，这次只发文字] {type(e).__name__}: {str(e)[:140]}")
    try:
        d = jev.decide(goal, appname, cands, hist, image=img, marked=marked, **jargs)
    finally:
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    d.update(_img=bool(img), img_marked=len(marked), img_prep_s=round(t_prep, 2))
    return d


def log_run(rec):
    try:
        with open(os.path.join(SCRATCH, "go_log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def run_go(goal, steps, do, allow, conf_min, app=None, text=None, show=25, pkg0=None, reset_off=False, confirm_max=0.45, ocr_handback=False, debug=False, expect="", omni=None):
    t_all = time.time()
    prev_img_tap = False   # 上一步是带图的请求、点了且页面变了：这一步也带图，让它看着图判断是不是已经做到了（点开面板这类没有字的结果，纯文字常判不出 DONE；真机：点「添加」弹出菜单后纯文字 DONE 只有 0.42，被交回）
    omni_mode = (omni or os.environ.get("PHONELAB_OMNI") or "auto").lower()  # 同一个 Jev、同一套请求，要不要多带一张图：auto（默认）控件树不完整的读屏（融合、纯 OCR）一律带图、上一步带图点了的这一步也带图，树完整的 App 纯文字；always：融合读屏的页面都带（对照用）；off：不带
    why = jev.unavailable()        # Jev 是可选功能（缺省关）：没开、没装、没密钥就在碰手机之前说清楚
    if why:
        print(f"[Jev 不可用] {why}")
        return 9
    import debugrun
    dbg = debugrun.DebugRun(goal, expect, app, None) if (debug or os.environ.get("PHONELAB_DEBUG") == "1") else None  # 调试模式：每步留整屏图、标注图、Jev 原始请求应答，结束时归因（见 debugrun.py）
    jev.warm()
    if steps >= 2:
        try:
            import fastdev
            fastdev.session_begin()    # 多步操作：后台把按需快通道（截图+点击）起起来，没起好前照走 mobilecli，空闲 90 秒自退
        except Exception:
            pass
    rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "goal": goal, "app": app, "steps": 0}

    def finish(code, msg=None, shot_tag=None, final_nodes=None, view=False):
        _BgRead.cancel_all()
        if dbg and shot_tag in ("lowconf", "blocked_label", "needs_confirm", "unnamed_icon", "ocr_handback"):
            dbg.gate({"lowconf": "信心不足", "blocked_label": "标签黑名单", "needs_confirm": "危险度", "unnamed_icon": "没登记图标", "ocr_handback": "--ocr-handback"}[shot_tag])
        if msg:
            print(msg)
        if code in (5, 6, 8) and rec.get("read") == "ocr":
            print(f"[交回·看图] {OCR_HANDBACK_TIP}（读屏说明：{uiread.last_note}）")
        if shot_tag:
            print(f"[截图] {shot(shot_tag)}  （直接 Read 看图，不用再截一次）")
        if view and final_nodes:
            lines, _ = uiread.page_lines(final_nodes)
            print(f"[最终页面 前{min(show, len(lines))}/{len(lines)} 行，▸ 可点]")
            print("\n".join(lines[:show]))
        rec.update({"code": code, "total_s": round(time.time() - t_all, 1)})
        try:
            if msg:
                rec["final"] = msg.strip().splitlines()[0][:100]
            if final_nodes:
                rec["final_page"] = page_sig(uiread.candidates(final_nodes)[0])
            tr = rec.get("trace") or []
            if tr:
                mark = {"page changed": "✓", "no visible change": "∅"}
                parts, prev_h = [], None
                for t in tr:
                    pg = t.get("page") or {}
                    where = "同上" if pg.get("h") and pg.get("h") == prev_h else "/".join(pg.get("top", [])[:3]) or "?"
                    prev_h = pg.get("h")
                    r = t.get("result")
                    parts.append(f"「{where}」→{(t.get('label') or t['op']).split(' | ')[0][:26]}{mark.get(r, '↷' if r and r.startswith('skipped') else '')}")
                fp = rec.get("final_page") or {}
                if fp.get("top") and fp.get("h") != prev_h:
                    parts.append("「" + "/".join(fp["top"][:3]) + "」")
                print("[轨迹] " + " ".join(parts)[:420] + "  （✓页面变了 ∅没变 ↷跳过重问；完整记录在 scratch/go_log.jsonl）")
        except Exception:
            pass
        if dbg:
            rec["debug"] = dbg.id
        log_run(rec)
        print(f"[共 {rec['steps']} 步 {time.time() - t_all:.1f}s]")
        if dbg:
            dbg.done(code, msg)
        return code

    appname = ""

    def _apply_pkg(newpkg=None):
        """前台 App 定了（开头）或变了（HOME、开应用之后）：按它的配置重设读屏方式、读树超时和名字。"""
        nonlocal pkg, appname
        if newpkg:
            pkg = newpkg
        _vt = APPS.get(pkg, {}).get("vtree")
        uiread.set_force_ocr(pkg == WECHAT, dict(_vt, pkg=pkg, **({"user": WX_USER} if pkg == WECHAT else {})) if isinstance(_vt, dict) else None)  # 微信界面树恒空，直接 OCR 读屏（不先试读树）；有视图树配置就融合进可点击的框和图标
        appname = APPS.get(pkg, {}).get("name", pkg)
        rec["pkg"] = pkg
        if dbg:
            dbg.pkg = pkg
        _u = APPS.get(pkg, {}).get("mode") == "tree-unstable"
        uiread.set_timeout(4 if _u else 8, ocr_after_fail=_u)
        uiread.set_dynamic(APPS.get(pkg, {}).get("dynamic"))   # 抖音、快手这类画面一直在动的 App：settle 的骨架比较只看可点击控件

    # 先打开 App（比从桌面一步步点快）
    if app:
        pkg_t = app if "." in app else ALIASES.get(app)
        if not pkg_t:
            return finish(2, f"[拒绝] 不认识 App「{app}」。可用：{'、'.join(ALIASES)}，或直接给包名。")
        if pkg_t in DENY_PKGS:
            return finish(2, f"[拒绝] {pkg_t}：{DENY_PKGS[pkg_t]}")
        t_o = time.time()
        if pkg_t == WECHAT:
            if not open_clone():
                return finish(1, f"[步0] 10 秒内没能把微信分身拉到前台（当前 {fg()}）。", "openfail")
        elif not open_app(pkg_t):
            return finish(1, f"[步0] 10 秒内没能把 {pkg_t} 拉到前台（当前 {fg()}）。", "openfail")
        print(f"[步0] 已打开 {APPS.get(pkg_t, {}).get('name', pkg_t)}，用时 {time.time() - t_o:.1f}s")
        pkg = pkg_t
        tabs = {"com.ss.android.ugc.aweme": ["首页", "消息", "我"], "com.xingin.xhs": ["首页", "消息", "我"]}.get(pkg_t)
        if tabs and not reset_off:
            ok, n = to_main(tabs, 3, pkg_t)
            print(f"[步0] 回到一级页面（底部标签栏）：{'已在' if ok and n == 0 else '用深链重置到首页' if ok and n < 0 else f'按了 {n} 次返回' if ok else '没认出标签栏，从当前页面开始'}")
            if ok and APPS.get(pkg_t, {}).get("mode") == "tree-unstable":
                ocr_first = True  # 抖音一级页面多半是视频流：读树成功要 3 到 4 秒、失败卡 12 秒，第一次读直接用 OCR
    else:
        pkg = pkg0 or fg()
    if pkg in DENY_PKGS:
        return finish(2, f"[拒绝] 前台 {pkg}：{DENY_PKGS[pkg]}")
    if pkg == WECHAT and not in_clone():
        return finish(2, f"[拒绝] 前台的微信不是配置的那个（user {WX_USER}），或它没在前台。微信只操作配置的那个：用 --app 微信分身 打开，或先 ph.py clone。")
    _apply_pkg()

    def _res(x):
        tr = rec.get("trace")
        if tr:
            tr[-1]["result"] = x[:40]

    hist, cur, last_fail, t_obs, empty_retry, dismissed, scrolls, waits = [], None, None, 0.0, 0, 0, 0, 0
    typed = False
    ocr_first = False
    load_waits = 0
    back_used = False
    for step in range(1, steps + 1):
        rec["steps"] = step
        t_dump = 0.0
        if cur is None:
            cur, t_dump, src = uiread.read(prefer_ocr=ocr_first)
            ocr_first = False
            if cur is None:
                return finish(1, f"[步{step}] 界面树读不到，文字识别也没识别出内容（等了 {t_dump:.1f}s）。", "unreadable")
            if src == "ocr":
                print(f"[步{step}] 界面树读不到，改用{uiread.last_note or '本机文字识别（OCR）'}读屏，{t_dump:.1f}s")
            t_obs = time.time()
        cands, W, H, hidden = uiread.candidates(cur, keep_containers=bool(LONG_GOAL_RE.search(goal)))  # 长按类目标保留整行容器（评论、消息的一整行）
        # 只有顶栏和标签、正文是空白（搜索结果刚提交、页面还在转圈）：不问 Jev，等一会儿再读。Jev 看到这样的页面会选 SCROLL_DOWN 去「找」，
        # 把刚出来的第一张卡片滚走一半，目标「打开第一条笔记」随后落到第二张上（小红书搜索，2026-10-11 用 go 跑整条流程查出）。
        # 等待和重读在这里内联做完，不占 --steps（2026-10-12 互动实测：图片笔记页被误判，3 次等待用掉 4 步里的 3 步）
        while load_waits < 3 and looks_loading(cands, H) and step > 0:
            load_waits += 1
            print(f"[步{step}] 页面只有顶栏和标签、正文是空的，像在加载，等 1.5 秒重读（第 {load_waits} 次）")
            time.sleep(1.5)
            cur, t_dump, src = uiread.read(prefer_ocr=False)
            if cur is None:
                return finish(1, f"[步{step}] 等页面加载后界面树读不到，文字识别也没识别出内容。", "unreadable")
            t_obs = time.time()
            cands, W, H, hidden = uiread.candidates(cur, keep_containers=bool(LONG_GOAL_RE.search(goal)))
        by_key = {c["key"]: c for c in cands}
        inputs = [dict(h, key=f"i{j}") for j, h in enumerate([h for h in hidden if h["kind"] == "input"], 1)]
        if text and not typed and not inputs and do and kbd_shown():
            # 页面上没有输入框控件、但软键盘弹着：文字编辑区是自绘的（小红书写想法、抖音写文字，树里只有「写想法」这样的提示字），光标已经在里面。
            # 给 Jev 一个「已聚焦的文字编辑区」当输入目标，输入时不再点它（点中心可能把焦点点丢）
            inputs = [{"key": "i1", "kind": "input", "name": "(已聚焦的文字编辑区，键盘已弹出)", "pos": "中部 横50%", "cx": W // 2, "cy": H // 2, "focused": True}]
        in_by_key = {c["key"]: c for c in inputs}
        if inputs and not text and not typed and kbd_shown():
            # 没给 --text（目标只是「点评论输入框」）：输入框不在 Jev 看到的控件里，点开后页面只剩「发送」和一排表情，Jev 不知道输入框已经开了，
            # 选 BACK 把它又关掉（小红书评论区，2026-10-11 用 go 做评论流程查出）。告诉它输入框已打开并获得焦点
            _i0 = inputs[0]
            _pc = dict(_i0, key=f"e{len(cands) + 1}", kind="text", name="(a text input box is open and focused, the keyboard is showing)")
            cands = cands + [_pc]
            by_key[_pc["key"]] = _pc
        moved = any(h["result"].startswith("page changed") for h in hist)
        # 聊天页、私信页、消息列表页：本人 2026-10-10 说所有内容都可以发给 Jev，不再拒绝。
        in_chat = looks_like_chat(cur, hidden)
        if in_chat:
            # 会话页：标题栏居中的名字就是「现在在哪个会话」，标出来让 Jev 对照目标（「打开和文件传输助手的聊天」落在真人会话里它偶发判 DONE：
            # 概率 DONE 0.61、BACK 0.33，全量回归两次失败，2026-10-11）
            _tt = [c for c in cands if c["cy"] < 0.14 * H and 0.3 * W < c["cx"] < 0.7 * W and c["kind"] in ("button", "text")]
            if _tt:
                min(_tt, key=lambda c: c["cy"])["title"] = True  # 标题栏在最上面（下面可能紧跟一条居中的时间戳「周四 晚上9:56」）
        dis = local_dismiss(cur, cands, hidden, back_ok=not back_used) if dismissed < 3 else None
        if dis:
            dismissed += 1
            back_used = back_used or dis == "返回键"  # 返回键收弹窗一次一个 go 只用一次：没收掉就交给 Jev，不连按返回（会退出页面）
            print(f"[步{step}] 本地点掉弹窗「{dis}」（没问 Jev）")
            cur, _ = settle(uiread.page_fp(cur), 1.5)
            t_obs = time.time()
            hist.append({"action": f"dismiss popup {dis}", "result": "ok"})
            continue
        # 给了 --text 且页面上只有一个输入框：本地直接输入加提交，不问 Jev（实测 Jev 在输入框已有预填词时信心只有 0.59）
        # 这条捷径是搜索专用（输完点「搜索」或回车，结束语是「当前是搜索结果页」）：评论框、私信框里回车是换行不是发送（2026-10-10 真机：评论框被塞进一个换行，
        # 还报「已提交搜索」）。目标里没提搜索、输入框名字里也没有「搜」，就走 Jev 的 TYPE_TEXT，后面由 Jev 去点「发送」。
        _is_search = bool(re.search(r"搜索|搜一搜|search", goal.lower())) or any("搜" in (i.get("name") or "") for i in inputs)
        if text and not typed and len(inputs) == 1 and do and not in_chat and _is_search:
            box = inputs[0]
            t = time.time()
            P.run(["io", "tap", f"{box['cx']},{box['cy']}"])
            time.sleep(0.4)
            _clear_focused()  # 搜索框里已有字（从搜索结果页再搜、预填词）时输入是追加：抖音里「SPSS」变成「SPSSSPSS」（2026-10-11 用 go 跑整条流程查出）
            P.run(["io", "text", text])
            time.sleep(0.3)
            chk, _, _src = uiread.read(6, ocr=uiread._force_ocr)
            if not chk or not typed_ok(chk, text):
                return finish(8, f"[步{step}] 输入「{text}」后输入框里没读到它：输入框可能没拿到焦点，文字只留在剪贴板里。", "typefail", chk or cur, True)
            c3, _, _, _ = uiread.candidates(chk)
            btn = [c for c in c3 if c["name"] in ("搜索", "搜一搜") and c["cy"] < 0.2 * H]
            if btn:
                b = max(btn, key=lambda c: c["cx"])
                P.run(["io", "tap", f"{b['cx']},{b['cy']}"])
                how = f"点「{b['name']}」"
            else:
                P.run(["io", "button", "ENTER"])
                how = "回车"
            typed = True
            print(f"[步{step}] 本地输入「{text}」并{how}（没问 Jev）用时 {time.time() - t:.1f}s")
            hist.append({"action": f"typed '{text}' into the search box and submitted", "result": "done"})
            cur, changed = settle(uiread.page_fp(chk), 3.0)
            t_obs = time.time()
            if cur is None:
                return finish(1, "提交搜索后读不到界面树。", "unreadable")
            more = re.search(r"(open|tap|click|select|enter|go to|then|switch).*\b(note|result|first|second|third|user|video|item|post|tab|filter)\b",
                             goal.lower().replace("open the search results", "").replace("the search results", ""))
            if not more:
                fin = stabilize(cur) if DONE_RESTABILIZE else cur
                return finish(0, f"已输入「{text}」并提交搜索，当前是搜索结果页（目标里没有后续步骤，没再问 Jev）。", None, fin, True)
            continue
        if len(cands) < 3:
            if empty_retry >= 3:
                return finish(1, f"[步{step}] 页面读到的元素不足 3 个（{len(cands)}），可能在加载或树被挡住，不让 Jev 猜。", "sparse")
            empty_retry += 1
            time.sleep(0.7)
            # 第一次重读还走树（可能只是在加载）；之后改走 OCR：全屏弹窗（抖音商品页的「恭喜获得优惠券」）盖住时，无障碍树读到的候选是 0，
            # 但 OCR 能读到弹窗上的字，Jev 才有东西可选（2026-10-11 体检：弹窗后一路 6 页候选 0）
            cur, t_dump, _src = uiread.read(prefer_ocr=(empty_retry >= 2))
            if cur is None:
                return finish(1, f"[步{step}] 读不到界面树。", "unreadable")
            t_obs = time.time()
            continue
        kind = read_kind()
        rec["read"] = kind
        if uiread.slow_note:   # 读屏偏慢时 uiread 查了一次 CPU 大户：打一行（只提示，不动任何 App）
            print(f"[步{step}] {uiread.slow_note}")
            uiread.slow_note = ""
        if kind == "ocr" and ocr_handback:
            return finish(6, "指定了 --ocr-handback：当前是纯文字识别读屏，不问 Jev，直接交回。", "ocr_handback", cur, True)
        bg = _BgRead()   # 点前复核的后台读：模型 RECHECK_LAUNCH_S 秒还没回就开始读（见 _BgRead）
        if do and RECHECK_LAUNCH_S > 0 and not uiread._dynamic and kind != "ocr":   # 抖音、快手读树常失败（失败后设备端卡 12 秒，会拖住接下来的点击）：不在后台提前读；纯 OCR 读屏没有树，复核也不必提前
            bg.start_later(RECHECK_LAUNCH_S)
        try:
            t = time.time()
            d = None
            _jargs = dict(inputs=inputs, text=text, ocr_only=(kind == "ocr"), open_apps=open_candidates(goal, pkg), enter=bool(typed and ENTER_GOAL_RE.search(goal)), text_pending=bool(text and not typed))
            _want_img = omni_mode in ("auto", "always") and (omni_mode == "always" or prev_img_tap or kind in ("fused", "ocr"))   # 控件树不完整的读屏（融合、纯 OCR）一律带图（本人 10-31 定）；树完整（tree）的 App 纯文字；上一步带图点了的这一步也带图，看着图判做没做到
            d = decide_once(goal, appname, cur, cands, hist, t_obs, _want_img, _jargs)
            t_jev = time.time() - t
        except SystemExit as e:
            return finish(9, f"[步{step}] Jev 调用失败：{e}")
        d = merge_back_intent(d, by_key, goal)
        op, tgt = d["op"], by_key.get(d["target"])
        label = op + (f" 「{tgt['name']}」{tgt['pos']}" if op in ("TAP", "LONG_PRESS") and tgt else "")
        if op in ("SWIPE_LEFT", "SWIPE_RIGHT"):
            tgt = tgt if (tgt and d["target_conf"] >= 0.4) else densest_row(cands)  # 左右滑：目标只用来定沿哪一行滑；信心不够就沿「同一高度上控件最多的那一行」滑（底部设置面板里一排「编辑 权限设置 数据分析…」，删除藏在右边），没有这样的行才滑屏幕正中
            label = op + (f" 「{tgt['name']}」{tgt['pos']}" if tgt else "")
        if op == "OPEN_APP":
            _oa = OPEN_APPS.get(d.get("open_target"))
            label = f"OPEN_APP 「{_oa[0] if _oa else '?'}」"
        if op == "TYPE_TEXT":
            label = f"TYPE_TEXT 「{text}」→{in_by_key.get(d['type_target'], {}).get('name', '?')}"
        cf = d.get("confirm")
        print(f"[步{step}] {label} | 信心 {d['op_conf']:.2f}/{d['type_conf'] if op == 'TYPE_TEXT' else d['open_conf'] if op == 'OPEN_APP' else d['target_conf']:.2f}"
              + (f" 危险 {cf:.2f}" if cf is not None else "") + f" | 读树 {t_dump:.1f}s {'Jev带图' if d.get('_img') else 'Jev'} {t_jev:.1f}s（{len(cands)} 个候选{'，图上标了 %d 个没名字的图标，备图 %.2fs' % (d['img_marked'], d['img_prep_s']) if d.get('_img') else ''}）")
        _alts = []
        if op in ("TAP", "LONG_PRESS"):
            _alts = [[by_key[k]["name"][:12], round(p, 2)] for k, p in sorted(d["target_probs"].items(), key=lambda kv: -kv[1])[:3] if k in by_key]
        rec.setdefault("trace", []).append({"op": op, "conf": round(d["op_conf"], 2), "confirm": None if cf is None else round(cf, 2), "jev_s": round(t_jev, 2),
                                            "label": label[:60], "page": page_sig(cands), "alts": _alts, "read": kind, **({"img": True} if d.get("_img") else {})})
        if dbg:
            dbg.decision(step, cur, cands, inputs, kind, uiread.last_note, d, label, tgt if op in ("TAP", "LONG_PRESS", "SWIPE_LEFT", "SWIPE_RIGHT") else in_by_key.get(d["type_target"]) if op == "TYPE_TEXT" else None, op, time.time() - t_obs)
        if op == "DONE" and done_untrusted_home(goal, pkg, cands):
            # 目标是回应用首页，页面上没有底部标签栏（搜索页、笔记详情、设置页……）就不是首页：Jev 在小红书搜索入口页判 DONE（0.64），其实还差一次返回
            # （2026-10-11 用 go 跑「取消点赞收藏后回小红书首页」查出）。不采信，当成 BACK 继续
            d["op"], d["op_conf"] = "BACK", max(d["op_conf"], 0.6)
            op, label = "BACK", "BACK（本地：目标是回首页，页面上没有底部标签栏，不采信 DONE）"
            print(f"[步{step}] Jev 判 DONE，但目标是回首页、页面上没有底部标签栏（{'/'.join(TAB_APPS[pkg])}）：不采信，改按返回")
        if op == "DONE":
            fin = stabilize(cur) if DONE_RESTABILIZE and time.time() - t_obs < 2.0 and hist else cur
            if fin and (fin[0]["cls"] == "OCR" or uiread.last_src == "ocr") and pkg != WECHAT and read_kind() != "fused":  # 融合读屏（视图树的可点击框加 OCR）有稳定的控件骨架，DONE 可以信；纯 OCR 才拦
                return finish(6, "当前页面是文字识别读屏（界面树读不到，常见于视频流），页面总在变，没法确认 DONE。请看截图自己判断。", "ocr_done", fin, True)
            if d["op_conf"] < conf_min:
                return finish(6, f"Jev 不确定是否完成（信心 {d['op_conf']:.2f}）。下面是当前页面，请自己核对。", None, fin, True)
            return finish(0, "Jev 认为已完成。DONE 只是它的判断，不是证据：下面是当前页面，请自己核对。", None, fin, True)
        if op == "BLOCKED":
            return finish(5, f"Jev 认为从这里走不通（要冒险操作或没有相关控件）。当前页面：\n  {names(cands)}", "blocked")
        if op == "TYPE_TEXT" and typed:  # 同一段文字只输一次：输入框名字是已输入的文字时 Jev 会反复要求输入，连输三遍把文字叠成三份（2026-10-10 回归里见过）
            return finish(6, f"文字「{text}」已经输入并核对过一次，Jev 又要求输入，不重复输入（会叠成两份）。请看当前页面决定下一步（要提交就点提交，只输入就算完成）。", "retype", cur, True)
        conf_t = d["type_conf"] if op == "TYPE_TEXT" else d["target_conf"]
        # 返回、滚动、等待是可逆的：信心只要 0.4（实测 BACK 常在 0.43 到 0.72 之间，用 0.7 会白白停下）；点击和输入仍要 conf_min
        if op in ("BACK", "SCROLL_DOWN", "SCROLL_UP", "WAIT") and kind != "ocr":
            op_min = min(conf_min, 0.4)
        elif op in EXT_REVERSIBLE and kind != "ocr":
            op_min = min(conf_min, 0.5)  # 扩展操作里可逆的（回桌面、最近应用、下拉通知、左右滑）信心 0.5 够；长按、双击、截图、音量、开应用仍要 conf_min
        else:
            op_min = conf_min  # 纯 OCR 读屏看不到图标：返回、滚动也要 conf_min，不盲退盲滚
        # 名字原样出现在目标里（目标「切到搜索结果的用户标签」、控件「用户」）且 Jev 对控件很有把握（≥0.9）：操作信心放宽到 0.4。
        # 中文目标下 Jev 的操作信心常掉到 0.46–0.48，而控件信心 0.98、点的也对（2026-10-10 中文基准 3 次里 2 次被「信心不足」拦下）；
        # 控件信心低的步（0.39–0.69）都是真该拦的，仍按 conf_min。黑名单、危险度、没登记图标这几道闸在后面，不受影响
        core = tgt["name"].split()[0] if (op == "TAP" and tgt and tgt["name"].split()) else ""
        if op == "TAP" and d["target_conf"] >= 0.9 and d["op_conf"] >= 0.4 and len(core) >= 2 and named_in_goal(core, goal) and not core.startswith("图标·"):  # named_in_goal 连英文说法一起认（「like this note」对「点赞 N」，互动实测英文目标 0/1 被拦）
            op_min = min(op_min, 0.4)
        if open_app_relaxed(d, goal):
            op_min = min(op_min, OPEN_APP_OP_MIN)
        # 输入文字：文字是人给的、只往框里输不提交（提交是另一步「发送」，过它自己的闸），输入目标信心 >= 0.9 时操作信心 0.5 就够：
        # 评论区折叠着的输入框「有话要说，快来评论」，Jev 在 TYPE_TEXT 0.61 和先 TAP 0.39 之间摇摆，0.59 被拦下（2026-10-11 小红书评论）
        if op == "TYPE_TEXT" and d["type_conf"] >= 0.9 and d["op_conf"] >= 0.5:
            op_min = min(op_min, 0.5)
        # 上一步点了同一个控件但没变化，这一步 Jev 还是选它且控件信心 >= 0.9：重点一次不问信心（操作信心被「刚才没效果」压到 0.63）；再没变化会被「同一动作连续两次没效果」拦下
        if op == "TAP" and hist and hist[-1].get("result") == "no visible change" and hist[-1].get("action") == label and d["target_conf"] >= 0.9 and d["op_conf"] >= 0.4:
            op_min = min(op_min, 0.4)
        _rr = recovery_relaxed(op, tgt, d, hist) if kind != "ocr" else None  # 纯 OCR 读屏看不到图标，返回、关闭按钮都是盲的，不放宽
        if _rr is not None:
            op_min = min(op_min, _rr)
        t_min = dismiss_target_min(tgt, d, conf_min) if (op == "TAP" and kind != "ocr") else conf_min
        low = d["op_conf"] < op_min or (op in ("TAP", "TYPE_TEXT", "LONG_PRESS") and conf_t < t_min) or (op == "OPEN_APP" and d["open_conf"] < conf_min)
        if low or (op in ("TAP", "LONG_PRESS") and not tgt) or (op == "TYPE_TEXT" and d["type_target"] not in in_by_key) or (op == "OPEN_APP" and d.get("open_target") not in OPEN_APPS):
            probs = d["target_probs"] if op in ("TAP", "LONG_PRESS") else d["op_probs"]
            alts = sorted(probs.items(), key=lambda kv: -kv[1])[:3]
            alt_s = "、".join(f"{by_key[k]['name'] if k in by_key else k}({p:.2f})" for k, p in alts)
            return finish(6, f"信心低于 {conf_min}，不自己点，交回你判断。Jev 的前几名：{alt_s}\n  当前页面：{names(cands)}", "lowconf")
        if op in ("TAP", "LONG_PRESS"):
            nm = tgt["name"]
            if not allowed(nm, allow) and risky_label(nm, goal) and not (pkg == WECHAT and nm in BLOCK_EXACT):
                hard = nm in BLOCK_EXACT or bool(HARD_RE.search(nm if len(nm) <= 12 else nm[:6]))
                tip = BLOCK_EXACT.get(nm) or ("付款、删除、账号安全这三类要本人当次点头，同意后加 --allow " + nm if hard
                                               else "这是社交动作（点赞、关注、评论、发送、发布），目标里没写它，多半是 Jev 走偏了；确实要做就直接加 --allow " + nm + " 重跑，不用问本人")
                return finish(7, f"[拦截] 「{nm}」命中黑名单。{tip}", "blocked_label")
        # 开关类按钮（点赞、收藏、关注）点一次生效，再点一次就取消；Jev 只看文字清单，看不到红心有没有变红，第二步会接着点（2026-10-10 真机：想取消点赞，
        # 步1 点了取消，步2 又点回去）。同一个开关一次 go 里只点一次，之后交回看图确认状态。
        if op == "TAP":
            core_ = tgt["name"].split()[0] if tgt["name"].split() else ""
            if TOGGLE_RE.search(core_) and any(h["action"].startswith("TAP") and f"「{core_}" in h["action"] for h in hist):
                return finish(6, f"[交回·看图] 「{core_}」是开关，这次已经点过一次，再点一次就取消了；Jev 看不到红心颜色，不知道现在是点上了还是取消了。"
                                 f"Read 上面的截图确认状态；要再点一次用 ph.py tap-text {core_}。", "toggle", cur, True)
        # 没登记名字的图标（「图标·xxx」）：Jev 并不知道它是什么（试验里「关闭评论面板」选过「图标·Constra」0.69/0.90），不盲点，交回看图；看过截图确认了再 --allow 图标·xxx
        if op in ("TAP", "LONG_PRESS") and tgt["name"].startswith("图标·") and not allowed(tgt["name"], allow) and not (d.get("_img") and d["target_conf"] >= ICON_CONF and d["op_conf"] >= ICON_OPCONF and not (HARD_RE.search(goal) or HARD_EN_RE.search(goal))):  # 不再另问 needs_confirm（本人 2026-10-30 定，省一次带图往返）；目标本身带付款、删除、账号安全词时，没名字的图标仍交回看图
            return finish(6, f"[交回·看图] Jev 选了没登记名字的图标「{tgt['name']}」{tgt['pos']}：它不知道这个图标是什么，不盲点。"
                             f"Read 上面的截图确认；确认要点就加 --allow {tgt['name']} 重跑，或用 ph.py tap-xy 坐标；常用的图标把名字登记进 apps.json 的 vtree.icons 或 icon_classes。", "unnamed_icon", cur, True)
        # Jev 的 needs_confirm（对外可见或不可撤销）：知识库实测危险步 0.61 到 0.70、安全步最高 0.32，阈值取 0.45；和上面的标签黑名单互补（图标按钮、陌生标签黑名单拦不到）
        # 输入文字本身可撤销（clear 就清掉），发送要另点「发送」按钮，那一步有标签闸；目标里写了的社交动作（点赞、关注、评论、发布）本人已经说了随便做，不再按危险度拦
        if op in ("TAP", "LONG_PRESS") and cf is not None and cf > confirm_max and not (allowed(tgt["name"], allow) or soft_named(tgt["name"], goal)):
            return finish(7, f"[拦截] Jev 判断这一步可能对外可见或不可撤销（危险 {cf:.2f} > {confirm_max}）：{label}。确认安全后加 --allow {tgt['name'] if tgt else ''}，或调高 --confirm。", "needs_confirm")
        if op == "OPEN_APP" and not app_named_in_goal(OPEN_APPS[d["open_target"]][0], goal):
            return finish(6, f"Jev 想打开「{OPEN_APPS[d['open_target']][0]}」，但目标里没点这个 App 的名字，不自己做，交回你判断。", "lowconf")
        # 双击在视频和图片上就是点赞（开关）：目标里要写了双击或点赞才做，而且一次 go 里只做一次；Jev 看不到红心，第二次交回看图
        if op == "DOUBLE_TAP":
            if not re.search(r"双击|double|点赞|\blike\b|\bliked\b|喜欢|赞", goal.lower()):
                return finish(6, "[交回·看图] Jev 想双击屏幕中央（在视频和图片上等于点赞），但目标里没写双击或点赞，不自己做。", "dtap", cur, True)
            if any(h["action"].startswith("DOUBLE_TAP") or ("点赞" in h["action"] and h["action"].startswith("TAP")) for h in hist):
                return finish(6, "[交回·看图] 点赞是开关，这次已经点过一次，再双击就取消了；Jev 看不到红心颜色。Read 上面的截图确认状态。", "toggle", cur, True)
        if op == "SCROLL_DOWN" or op == "SCROLL_UP":
            scrolls += 1
            if scrolls > 4:
                return finish(8, "连续滚动超过 4 次还没找到目标，停下交回你。", "scrolls")
        else:
            scrolls = 0
        if op == "WAIT":
            waits += 1
            if waits > 2:
                return finish(8, "等了两次页面还没变化，停下交回你。", "waits")
        if not do:
            return finish(0, "（只预演，没有点。加 --do 才执行）")
        # 点之前再读一次；观察到点击不到 1.5 秒时跳过（省约 0.3 秒/步）
        if time.time() - t_obs < 1.5:
            bg.cancel()
            fresh, t_f, c2 = cur, 0.0, cands
        else:
            _w0 = time.time()
            _r = bg.result()
            if _r is not None and _r[0] is not None:
                fresh, _tt, _src = _r   # 后台已经读好（或快读完）：t_f 只算我们等了多久
                _promote_bg_shot()      # 它的截图换成 ocr_read：不管点不点，这份就是最新的观察，下一步带图用的就是它
                t_f = time.time() - _w0
            else:
                fresh, t_f, _src = uiread.read(6)
            if fresh is None:
                return finish(1, "点之前复核页面时读不到界面树，不点。", "unreadable")
            c2, _, _, _ = uiread.candidates(fresh, keep_containers=bool(LONG_GOAL_RE.search(goal)))  # 和主读一样保留整行容器，否则长按评论的目标行在复核里「消失」（观察超过 1.5 秒才复核，所以看 Jev 快慢偶发，2026-10-12 全量回归「长按删除」）
        # 融合读屏（视图树框加 OCR）：整页 OCR 的字里有视频画面、图片轮播里的文字，每次读都不一样（抖音搜索图文结果页两次读相似度 0.16–0.31，整页指纹永远「变了」，
        # 返回键被「页面在变化」连续跳过 3 到 5 次，2026-10-12 全量回归）。两次都是融合读屏就只比控件骨架（视图树框的名字）
        _both_fused = any("vt_src" in n for n in cur) and any("vt_src" in n for n in fresh)
        _fa, _fb = (uiread.page_fp(cur, True), uiread.page_fp(fresh, True)) if _both_fused else (uiread.page_fp(cur), uiread.page_fp(fresh))
        changed = uiread.similarity(_fa, _fb) < 0.6
        if changed and op in ("TAP", "LONG_PRESS") and tgt:
            # 信息流页面（小红书首页之类）内容一直在刷新，整页指纹会变，但要点的控件还在老位置、也没有弹窗字样：照点，不重新问（实测 Jev 慢的那一轮刚好赶上刷新，白停一次）
            alltext = " ".join((n["text"] or n["desc"]) for n in fresh if n["visible"])
            near = [c for c in c2 if same_target(c, tgt) and abs(c["cx"] - tgt["cx"]) <= 40 and abs(c["cy"] - tgt["cy"]) <= 40]
            if near and not any(w in alltext for w in POPUP_WORDS):
                changed = False
        if changed and op not in ("HOME", "RECENTS", "NOTIFICATIONS", "SCREENSHOT", "VOLUME_UP", "VOLUME_DOWN", "OPEN_APP", "DOUBLE_TAP", "PINCH_IN", "PINCH_OUT", "ENTER"):  # 这些不依赖页面上的位置，视频流上弹幕一直在变也照做
            print(f"  页面在变化（弹窗或加载），不点旧位置，重新决定（{'控件骨架' if _both_fused else '整页'}相似度 {uiread.similarity(_fa, _fb):.2f}，变的有：{'、'.join(sorted((_fa ^ _fb), key=len)[:5])[:90]}）")
            cur, t_obs = fresh, time.time()
            hist.append({"action": label, "result": "skipped, page changed before tap"}); _res("skipped, page changed before tap")
            if dbg and dbg.steps:
                dbg.steps[-1]["outcome"] = "跳过：点之前页面在变"
            continue
        t = time.time()
        tap_xy = None
        if op in ("TAP", "LONG_PRESS"):
            same = [c for c in c2 if same_target(c, tgt)]
            if not same:
                print("  目标在复核时消失了，重新决定")
                cur, t_obs = fresh, time.time()
                hist.append({"action": label, "result": "skipped, target disappeared"}); _res("skipped, target disappeared")
                if dbg and dbg.steps:
                    dbg.steps[-1]["outcome"] = "跳过：复核时目标消失"
                continue
            tgt2 = min(same, key=lambda c: abs(c["cx"] - tgt["cx"]) + abs(c["cy"] - tgt["cy"]))
            tap_xy = (tgt2["cx"], tgt2["cy"])
            if op == "LONG_PRESS":
                G.longpress(tgt2["cx"], tgt2["cy"])
            else:
                for _ in range(2):
                    _, p = P.run(["io", "tap", f"{tgt2['cx']},{tgt2['cy']}"])
                    if "device refused" not in (p.stdout + p.stderr):
                        break
                    time.sleep(0.4)
        elif op == "TYPE_TEXT":
            box = in_by_key[d["type_target"]]
            if not box.get("focused"):
                P.run(["io", "tap", f"{box['cx']},{box['cy']}"])
                time.sleep(0.5)
            P.run(["io", "text", text])
            time.sleep(0.3)
        elif op in jev.EXT_OPS and op not in ("LONG_PRESS",):
            if op in ("HOME", "RECENTS", "VOLUME_UP", "VOLUME_DOWN"):
                if op in ("HOME", "RECENTS"):
                    G.collapse_panels(); time.sleep(0.3)  # 通知栏拉着时先收起，不然按键和开应用都被它盖住（2026-10-11 恢复回归）
                ok_x, msg_x = G.key(op)
            elif op == "SCREENSHOT":
                ok_x, msg_x = G.screenshot_key()
            elif op == "NOTIFICATIONS":
                ok_x, msg_x = G.notifications(W, H)
            elif op in ("SWIPE_LEFT", "SWIPE_RIGHT"):
                ok_x, msg_x = G.swipe_dir(op[6:].lower(), W, H, at=tgt["cy"] if tgt else None)
            elif op in ("PINCH_IN", "PINCH_OUT"):
                ok_x, msg_x = G.pinch(op[6:].lower(), W, H)
            else:  # DOUBLE_TAP：屏幕内容区正中
                ok_x, msg_x = G.doubletap(W // 2, int(H * 0.45))
            print(f"  {msg_x}")
        elif op == "ENTER":
            ok_x, msg_x = G.key("ENTER")
            print(f"  {msg_x}")
        elif op == "OPEN_APP":
            _on, _op = OPEN_APPS[d["open_target"]]
            G.collapse_panels(); time.sleep(0.3)  # 通知栏拉着时 am start 的应用被它盖住，页面看起来没变（2026-10-11 恢复回归）
            ok_x = open_clone() if _op == WECHAT else open_app(_op)
            print(f"  打开 {_on}：{'好' if ok_x else '没成功'}")
        elif op in ("SCROLL_DOWN", "SCROLL_UP"):
            a, b = (int(H * 0.72), int(H * 0.30)) if op == "SCROLL_DOWN" else (int(H * 0.30), int(H * 0.72))
            P.run(["io", "swipe", f"{W//2},{a},{W//2},{b}", "--duration", "300"])
        elif op == "BACK":
            kbd_before = kbd_shown()
            P.run(["io", "button", "BACK"])
            t_back = time.time()
        elif op == "WAIT":
            time.sleep(1.2)
        t_act = time.time() - t
        if op in APP_SWITCHING:
            time.sleep(0.9)
            _np = fg()
            if _np in DENY_PKGS:
                G.key("HOME")
                return finish(2, f"[拒绝] 切到了 {_np}：{DENY_PKGS[_np]}，已回桌面。")
            if _np == WECHAT and not in_clone():
                G.key("HOME")
                return finish(2, f"[拒绝] 切到了另一个用户下的微信（不是 user {WX_USER}），已回桌面。微信只操作配置的那个。")
            _apply_pkg(_np)
        if op == "BACK":
            # 返回键在栈底会把整个 App 退掉（2026-10-12：微信分身里从视频号页连按两次返回，退到了抖音，go 接着在抖音里读屏、问 Jev）。
            # 点之前没有任何地方检查前台 App 变没变（只有开应用、回桌面、最近应用会查）；BACK 之后查一次，离开了目标 App 就停，不在别的 App 里继续操作
            _np = fg()
            if _np not in ("?", pkg):
                if _np in DENY_PKGS:
                    G.key("HOME")
                    return finish(2, f"[拒绝] 返回键退到了 {_np}：{DENY_PKGS[_np]}，已回桌面。")
                if not re.search(r"桌面|home ?screen|launcher", goal.lower()):
                    return finish(8, f"[离开了 App] 返回键把前台从 {pkg} 退到了 {_np}：已经不在目标 App 里，不在别的 App 里继续操作。"
                                     f"要继续，用 --app 重新打开原来的 App；这一步多半是目标要的页面已经退过头了（Jev 在 App 的第一个页面上还选了 BACK）。", "left_app", None, False)
            elif pkg == WECHAT and not in_clone():
                G.key("HOME")
                return finish(2, f"[拒绝] 返回键退到了另一个用户下的微信（不是 user {WX_USER}），已回桌面。微信只操作配置的那个。")
        if op in NO_PAGE_CHANGE:  # 截图、音量：页面本来就不变，不等变化，下一步重读让 Jev 判断 DONE
            hist.append({"action": label, "result": "executed; no visible page change is expected, so if this was the goal the task is DONE"}); _res("executed")
            if dbg:
                dbg.outcome(step, None, True)
            cur = None
            continue
        t_s = time.time()
        # 非开关类的点击（进主页、开评论面板、点分享）：融合读屏下骨架没变就多等一会儿，最多 1.8 秒（见 settle）；开关类（点赞、收藏、关注）原地生效，不等
        wait_nav = op == "TAP" and not (tgt and TOGGLE_RE.search(tgt["name"].split()[0] if tgt["name"].split() else ""))
        # 只在「点之前页面上没有这行字」时才当提示：有的页面树里一直挂着这个视图（抖音相机页的「再按一次退出拍摄页」第二步读屏里还在），那就不是返回键弹出来的
        _pre_toast = any(n["visible"] and TOAST_RE.search(uiread._name(n)) for n in (fresh or []))
        cur, changed = settle(uiread.page_fp(fresh), prev_skel=uiread.page_fp(fresh, True) if wait_nav else None, dwell=1.8, watch_toast=(op == "BACK" and not _pre_toast), prev_tsig=uiread.tsig_of(fresh) if wait_nav else None)
        if op == "BACK" and settle.toast:
            # 返回键只弹出「再按一次退出拍摄页」这类提示（抖音相机页；提示约 2 秒就消失）：Jev 从读屏到再问一遍要 3 到 8 秒，每次都撞在提示消失之后，
            # 两次返回都只是再弹一次提示，「同一动作连续两次没效果」后停下（2026-10-12 全量回归「恢复·相机页」）。看到提示立刻再按一次
            # 读屏慢（融合读屏 1–2 秒、树读超时）时，看到提示已经离第一次返回过去 1.3 秒以上：提示多半已经消失（树里的提示视图还在），
            # 单按一次只是重新弹出提示，第二次返回错过窗口（相机页恢复场景第三轮 8 秒白等）。这种晚到的情形连按两次，间隔 0.4 秒：
            # 提示真消失了第一下重新弹出、第二下退出；没消失第一下就退出，第二下落在上一页（抖音首页再按只会弹提示）
            _late = time.time() - t_back > 1.3
            print(f"  返回键只弹出了「再按一次退出」的提示：立刻再按{'两次（提示可能已消失）' if _late else '一次'}（提示只显示约 2 秒）")
            P.run(["io", "button", "BACK"])
            if _late:
                time.sleep(0.4)
                P.run(["io", "button", "BACK"])
            cur, changed = settle(uiread.page_fp(fresh), 3.0)
            if dbg and dbg.steps:
                dbg.steps[-1]["flags"].append("返回键只弹出「再按一次退出」，已立刻再按一次")
        t_settle, t_obs = time.time() - t_s, time.time()
        # 底栏标签（微信 微信/通讯录/发现/我，抖音 首页/朋友/消息/我）重点一次是幂等的，点了没变化多半是被吞（基准里微信「发现」第一下被吞一次，之后 Jev 因历史写着没效果把信心压到 0.22），不限第几步
        _vt = APPS.get(pkg, {}).get("vtree", {})
        _tabs = set(_vt.get("main_tabs", [])) | set(_vt.get("ordered_names", {}).get("BottomTab", []))
        tab_tap = bool(op == "TAP" and tgt and tap_xy and tgt["name"].split() and tgt["name"].split()[0] in _tabs and tap_xy[1] > 0.9 * H)
        _is_toggle = bool(tgt and tgt["name"].split() and TOGGLE_RE.search(tgt["name"].split()[0]))
        # 没带 --app（App 已经在前台，比如刚用深链开了搜索结果）时第一下点击也会被吞（2026-10-11 小红书深链进搜索结果后第一下点笔记没反应，Jev 再问时操作信心 0.63 被拦）；开关类不重点，免得点两次抵消
        if op == "TAP" and not changed and tap_xy and (tab_tap or (step == 1 and APPS.get(pkg, {}).get("first_tap_retry") and (app or not _is_toggle))):
            # 冷启动后的第一下点击常被吞（小红书，Mac 有负载时更常见；调试模式查出：第一下没变化后 Jev 的信心掉到 0.4，之后全停）：原位再点一次，不问 Jev。只对登记了 first_tap_retry 的 App、只在第 1 步用——
            # 其他地方「没变化」可能是弹窗菜单不在读屏里（微信加号），再点一次会把它关掉
            time.sleep(0.6)
            P.run(["io", "tap", f"{tap_xy[0]},{tap_xy[1]}"])
            cur2, changed2 = settle(uiread.page_fp(fresh))
            print(f"  点了没变化，可能被吞（{'底栏标签' if tab_tap else '冷启动首点'}），原位再点一次：{'页面变了' if changed2 else '还是没变'}")
            if cur2 is not None:
                cur, changed = cur2, changed2
            if dbg and dbg.steps:
                dbg.steps[-1]["flags"].append("点了没变化（底栏标签或冷启动首点），已原位重点一次")
        if op == "TYPE_TEXT" and cur:
            typed = typed_ok(cur, text)
            if not typed:
                return finish(8, f"  输入后在输入框里没读到「{text}」：输入框可能没拿到焦点，文字只留在剪贴板里。", "typefail", cur, True)
            changed = True
            hist.append({"action": label, "result": "typed ok; the text is now in the input box, do NOT type it again. If the goal also needs submitting or searching, tap the search/confirm control; if the goal was only to type, it is done"}); _res("typed ok; the text is now in the input box, do NOT type it again. If the goal also needs submitting or searching, tap the search/confirm control; if the goal was only to type, it is done")
        else:
            _r = "page changed" if changed else "no visible change"
            if op == "BACK" and not changed and kbd_before:  # 键盘弹着时 BACK 只收了键盘：算有效果（不触发「同一动作连续两次没效果」），并告诉 Jev 再退一次才离开这一页
                changed, _r = True, KBD_CLOSED
                print("  BACK 只收起了软键盘（页面本身没变），算有效果")
            hist.append({"action": label, "result": _r}); _res(_r)
        prev_img_tap = bool(d.get("_img") and op == "TAP" and changed)
        print(f"  已执行，复核 {t_f:.1f}s 动作 {t_act:.1f}s 等变化 {t_settle:.1f}s，{'页面已变化' if changed else '页面没有变化'}")
        if dbg:
            dbg.outcome(step, tap_xy, changed)
            if dbg.steps:   # 这一步各环节耗时（秒），ph.py story 和耗时账单用：读屏（本步观察那次，接着上一步 settle 的最后一读时为 0）、模型、点前复核、点击、等页面变化（含最后一次整套读屏）
                dbg.steps[-1]["timing"] = {"read_s": round(t_dump, 2), "model_s": round(t_jev, 2), "recheck_s": round(t_f, 2), "act_s": round(t_act, 2), "settle_s": round(t_settle, 2),
                                           "settle_last_read_s": round(settle.last_t or 0.0, 2), "img": bool(d.get("_img")),
                                           **({"img_prep_s": d.get("img_prep_s")} if d.get("_img") else {})}
        if cur is None:
            return finish(1, "执行后读不到界面树。", "unreadable")
        if op == "TAP" and tgt and do:  # 目标里点名要的一次性动作（发送、发布……）点了：停，不再问 Jev，防止重复发布、重复发送
            _m = ONCE_RE.search(tgt["name"] if len(tgt["name"]) <= 12 else tgt["name"][:6])
            if _m and named_in_goal(_m.group(0), goal):
                if changed:
                    return finish(0, f"已点「{tgt['name']}」，页面变了。这是目标里要求的一次性动作（{_m.group(0)}），做完就停、不再问 Jev，免得重复{_m.group(0)}。"
                                     f"下面是当前页面，请自己读回确认动作真的成功了（发布成功提示、对方会话里出现消息……）。", None, cur, True)
                # 页面没变：可能被吞，也可能已经生效只是看不出来（评论发出后面板还在、只多一条评论；弹窗盖住时读不到）。不让 Jev 接着再点：已生效时再点就重复发送了
                return finish(8, f"已点「{tgt['name']}」，页面看起来没变。{_m.group(0)}是一次性动作，不自己重点：可能没点上，也可能已经生效只是页面看不出来，重点会重复{_m.group(0)}。"
                                 f"先读回确认（评论列表里有没有这条、输入框是不是空了、对方会话里有没有这条消息），确认没发出去再 ph.py tap-text {tgt['name'].split()[0]}。", "once_unchanged", cur, True)
        if not changed:
            if last_fail == label:
                return finish(8, "同一个动作连续两次没有效果，停下交回你。", "noeffect", cur, True)
            last_fail = label
    rest = ""
    if cur:
        cc, _, _, _ = uiread.candidates(cur)
        rest = f"当前页面：{names(cc)}"
    return finish(8, f"步数用完（{steps} 步）还没完成，交回你判断。{rest}", "steps", cur, True)
