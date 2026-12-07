#!/usr/bin/env python3
"""phone_send：往真人会话里发消息的唯一出口（闸门）。需要 phone.control.allow_send=true 才会发（缺省关）。

用法（在 phone-lab 目录下）：
  python3 scripts/phone_send.py --task <id> [--dry-run] [--max-age-hours 24]

任务文件 scratch/phone_tasks/<id>.json（phone_task.py send 建的；也可以手写）：
  {"id": "...", "chat": "会话标题", "text": "要发的话", "created": "2026-10-19T15:30:00", "state": "approved", "expect_hint": "（可选）"}
闸门只信这个文件：文字不从命令行取，原样输入；会话标题和 chat 对不上就不发。
expect_hint（可选）：同名联系人的区分线索（备注、群成员昵称之类，要是「聊天信息」页上看得到的字）。有就在发之前点会话页右上角「…」进聊天信息页，读整屏文字，
  里面没有这段线索就拒绝（没点任何发送），核对完按返回回到会话页再继续；没有就不做这一步。限制：聊天信息页只显示昵称/备注和群成员，不显示微信号，
  所以线索只能是这页上有的字；点「…」的位置（0.925 倍宽、0.071 倍高）和聊天信息页的窗口名（含 ChatInfo / ChatroomInfo）是估的，没在真机上验证过，
  进不去就拒绝（不发）而不是放行。没有 expect_hint 的任务完全不走这一步，所以同名联系人的最后一道防线仍然是系统提示里「搜索结果里同名的不止一个就停下」。

状态（state）只往前走，不回头：
  approved         已批准，还没发（只有它能发）
  sending          闸门正在发（进程被杀时会停在这里：不确定发没发，人工看过聊天再改文件）
  sent_verified    已发出，并且读回的最后一条「我」的气泡和任务文字完全一致、输入框已空（证据截图 <id>.sent.jpg）
  sent_unverified  点了发送但没核上（读回对不上 / 读不到 / 气泡左边的「发送中」圈一直转）：不确定，之后一律拒绝再发，人工看聊天
  sent_failed      点了发送，气泡出来了，但气泡左边有红色圆形感叹号（微信的发送失败标志）：没发出去。也不许自动重发（点红圈会重发，闸门不点）：
                   人工确认后新建任务。退出码 3，结果 JSON 里 sent=false。检查在读回核对通过之后等 2.5 秒再做，用 ink（imgtools：编好的 bin/ink 或 Pillow）数气泡左边那块空地里的
                   红色像素占比（delivery_state；红 ≥ RED_MIN 判失败，非底色像素 ≥ SPIN_MIN 连续两次判还在转圈）。限制：微信发送失败要等网络超时（可能十几秒以上）
                   才出红圈，2.5 秒看不到的看不到；被对方拒收（系统行「消息已发出，但被对方拒收了」）不检测；几何位置（气泡左边 0.04 到 0.145 倍屏宽的那一格）
                   按截图估的，没在真机上标定，所以 verify.delivery 里一直写着看到的结果，方便事后核对（常量 DELIVERY_CHECK=False 可整个关掉）。
  （发送前就出错、没点发送的，state 保持 approved，记在 attempts 里，可以重来）

发送前逐条检查，任何一条不过都拒绝（退出码 2，没点任何东西）：
  1. 任务 state 是 approved（已发过、发了没核上、正在发，都不许再发，防重复）；任务文件不超过 --max-age-hours（默认 24 小时）
  2. 前台是微信会话页，会话标题（规范化空白和全半角后）等于任务里的 chat
  3. 输入栏不是语音模式（显示「按住 说话」）：语音模式下输入栏位置就是录音按钮，不去点，提示「先点输入栏最左边的键盘图标切到打字」
  4. 输入框是空的：有残留草稿提示先 python3 scripts/ph.py wx clear（不替人清，免得清掉本人写的字）
  然后：点输入框弹出键盘 → 输入任务文字 → 读回输入框（框里看不全长消息，只要读到的是任务文字的一段）→ 再核对一次页面和标题 → 点「发送」。
发送后核对（最多约 10 秒）：最后一条「我」的气泡（同一个气泡折成的多行拼起来），规范化空白、全半角标点（并去掉 OCR 读不出的表情符号）后和任务文字完全一致，
且输入框空了，才写 sent_verified、退出 0；点了发送但核不上写 sent_unverified、退出 1。唯一的放宽（常量 PUNCT_TOLERANT，默认开）：OCR 会漏读很小的标点（实测漏过「、」），
汉字字母数字完全一致、只差几个小标点（, . ; : 引号，不紧挨数字，不超过 max(3, 3%)）时也算核上，verify.how 写 punct_diff（或带 _punct 后缀）；要一字不差就把它改成 False。
发送前末尾已经有一条一模一样的「我」的气泡时（重复发同一句），发送后末尾必须多出一条，否则判 identical_to_previous（未核上）。

退出码：0 已发出并核上；1 点了发送但没核上（或发送后出错、圈一直转）；2 拒绝 / 发送前出错（没发）；3 发送失败（sent_failed，红圈，没发出）；
7 发送总开关没开（phone.control.allow_send=false，新用户缺省关；没读任务文件、没碰手机）。最后一行 RESULT {...} 是机器可读的结果。
执行器模式（环境变量 PHONE_TASK_ID 非空）下 --task 必须等于它，防止后台 AI 去发别的任务。
--dry-run：只做检查，不输入、不点发送、不改任务文件（键盘弹着时会按一次返回把它收起来，否则读不准输入框）。

别的脚本可以复用：norm_text / norm_title / judge_sent / input_box_text / classify_input / load_task / save_task（离线测试在 scripts/test_phone_send.py）。
"""
import argparse, contextlib, json, os, re, sys, time, unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P  # noqa: E402
import phone_conf as PC  # noqa: E402
import imgtools  # noqa: E402
import wx  # noqa: E402

TASK_DIR = os.path.join(P.SCRATCH, "phone_tasks")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
STATES = ("approved", "sending", "sent_verified", "sent_unverified", "sent_failed")
EXIT_OK, EXIT_UNVERIFIED, EXIT_REFUSED, EXIT_FAILED = 0, 1, 2, 3


class TaskError(Exception):
    pass


# ---------- 任务文件 ----------
def task_path(tid, suffix=".json"):
    if not ID_RE.match(tid or ""):
        raise TaskError(f"任务 id 不合法：{tid!r}（只能字母数字和 . _ -，最长 80 位）")
    return os.path.join(TASK_DIR, tid + suffix)


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


SEND_FIELDS = ("id", "chat", "text", "created", "state")


def load_task(tid, need=SEND_FIELDS):
    """need：必须有的字段（发送任务默认要 chat 和 text；phone_task 的 run 任务没有，它自己传 ("id","created","state")，所以 run 任务到闸门这里会因缺 chat 被拒）。"""
    path = task_path(tid)
    try:
        with open(path, encoding="utf-8") as f:
            task = json.load(f)
    except FileNotFoundError:
        raise TaskError(f"任务文件不存在：{path}")
    except ValueError as e:
        raise TaskError(f"任务文件读不了（JSON 坏了）：{e}")
    for k in need:
        if not isinstance(task.get(k), str) or not task[k].strip():
            raise TaskError(f"任务文件缺字段或为空：{k}")
    if task["id"] != tid:
        raise TaskError(f"任务文件里的 id（{task['id']}）和文件名（{tid}）对不上")
    return task


def save_task(task):
    os.makedirs(TASK_DIR, exist_ok=True)
    path = task_path(task["id"])
    tmp = path + f".tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def set_state(task, state, note="", **extra):
    task["state"] = state
    task.update(extra)
    task.setdefault("history", []).append({"t": now_iso(), "state": state, "note": note})
    save_task(task)


def note_attempt(task, note):
    """发送前就出错、没点发送：state 不变，记一笔。"""
    task.setdefault("attempts", []).append({"t": now_iso(), "note": note})
    save_task(task)


@contextlib.contextmanager
def task_lock(tid):
    os.makedirs(TASK_DIR, exist_ok=True)
    f = PC.try_lock(task_path(tid, ".lock"))   # 跨平台的非阻塞独占锁（macOS/Linux flock，Windows msvcrt）
    if f is None:
        raise TaskError("另一个 phone_send 正在处理这个任务")
    try:
        yield
    finally:
        f.close()


def task_age_hours(task, now=None):
    try:
        t = time.mktime(time.strptime(task["created"][:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, KeyError):
        raise TaskError(f"任务 created 格式不对（要 2026-10-19T15:30:00）：{task.get('created')!r}")
    return ((now or time.time()) - t) / 3600.0


# ---------- 规范化比较 ----------
_PUNCT = str.maketrans({"。": ".", "、": ",", "【": "[", "】": "]", "「": '"', "」": '"', "『": '"', "』": '"', "“": '"', "”": '"', "‘": "'", "’": "'",
                        "《": "<", "》": ">", "〈": "<", "〉": ">", "—": "-", "–": "-", "―": "-", "‐": "-", "‑": "-", "·": ".", "・": ".", "～": "~", "〜": "~",
                        "﹣": "-", "﹑": ",", "﹐": ",", "︰": ":"})
_WS = re.compile(r"[\s\u200b-\u200f\u00a0\u202a-\u202e\u2060\ufeff]+")


def norm_text(s):
    """消息文字的规范化，只用来比较：NFKC（全角字母数字标点变半角，… 变 ...）→ 中文标点映射成英文标点 → 去掉所有空白（OCR 把折行的气泡拼起来，
    空格、换行位置没法对）→ 去掉 OCR 读不出来的符号（表情、装饰符号：类别 So / Sk / Cf / Cs）。字母大小写、汉字、数字、标点都要一致。"""
    s = unicodedata.normalize("NFKC", s or "").translate(_PUNCT)
    s = "".join(c for c in s if unicodedata.category(c) not in ("So", "Sk", "Cf", "Cs") and c not in "\ufe0e\ufe0f\u20e3")  # 表情变体选择符、数字键帽也去掉
    return _WS.sub("", s)


def norm_title(s):
    """会话标题的规范化：NFKC + 去掉所有空白。"""
    return _WS.sub("", unicodedata.normalize("NFKC", s or ""))


def ngram_overlap(got, want, n=3):
    """got 里的 n 元片段有多大比例也在 want 里（0 到 1）：发送前读回输入框用，容忍少量 OCR 错字，抓得住整段不对（比如粘进来的是旧剪贴板）。"""
    if not got:
        return 0.0
    if len(got) < n:
        return 1.0 if got in want else 0.0
    grams = [got[i:i + n] for i in range(len(got) - n + 1)]
    return sum(1 for g in grams if g in want) / len(grams)


def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def typed_ok(got, want):
    """发送前：输入框里读到的（规范化后）是不是我们要发的文字。这一步只是拦「输入进去的根本不是这段话」（旧剪贴板、粘到别处、输入失败），
    OCR 读输入框偶尔多读或错读一个字（2026-10-19 实测「实测」读成「实u测」、「请忽略」读成「请3忽略」），所以不要求完全一致：
    40 字以内：编辑距离不超过容差（4 字以下要完全一致，4 到 9 字 1 个，更长 max(2, 12%)），或者 3 字片段重合比例 ≥ 0.8 且长度接近；
    更长的消息在框里折成多行、框高有上限，只看得到后面几行，只要求读到的是任务文字的一段（3 字片段重合 ≥ 0.6）。
    严格的完全一致留给发送后的核对。"""
    if not got:
        return False
    if got == want:
        return True
    if len(want) <= 40:
        tol = 0 if len(want) < 4 else 1 if len(want) < 10 else max(2, int(len(want) * 0.12))
        if edit_distance(got, want) <= tol:
            return True
        return ngram_overlap(got, want) >= 0.8 and 0.7 * len(want) <= len(got) <= 1.3 * len(want) + 3
    return ngram_overlap(got, want) >= 0.6 and len(got) >= 20


PUNCT_TOLERANT = True       # 发送后核对：OCR 偶尔漏读很小的标点（2026-10-19 实测把「、」漏了，143 字的消息因此判成 sent_unverified），汉字、字母、数字完全一致、只差几个小标点时也算核上（how 里带 punct）。改成 False 就要求一字不差。
SMALL_PUNCT = set(",.;:'\"`")   # 规范化后（中文的，、。；：引号已映射成英文的）允许 OCR 漏掉或多出来的标点；! ? - + / % ( ) 这类会改变意思的不在里面


def content_chars(s):
    """数字、字母（含带重音的拉丁字母、西里尔、日文假名、汉字、谚文等一切 isalnum 的字符）；其余都算标点或符号。"""
    return "".join(c for c in s if c.isalnum())


def match_text(got, want):
    """读回的文字（已规范化）和任务文字（已规范化）：返回 "exact"（完全一致）/ "punct"（PUNCT_TOLERANT 打开时：数字字母汉字完全一致，
    差异只是 SMALL_PUNCT 里的小标点被漏掉或多出来、不紧挨数字（10.5 / 10:30 / 1,000 的标点改了意思）、总共不超过 max(3, 3%)）/ None。"""
    if got == want:
        return "exact"
    if not PUNCT_TOLERANT or not want:
        return None
    if content_chars(got) != content_chars(want) or not content_chars(want):
        return None
    import difflib
    diff = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, got, want, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for seg, text, a, b in ((got[i1:i2], got, i1, i2), (want[j1:j2], want, j1, j2)):
            if any(c not in SMALL_PUNCT for c in seg):
                return None
            if seg and ((a > 0 and text[a - 1].isdigit()) or (b < len(text) and text[b].isdigit())):
                return None
        diff += max(i2 - i1, j2 - j1)
    return "punct" if diff <= max(3, int(len(want) * 0.03)) else None


def trail_same(real, want):
    """末尾连续的「我」的气泡里，文字和 want 一致（含 PUNCT_TOLERANT 放宽）的有几条（从后往前数，最多 6 条）。"""
    n = 0
    for m in reversed(real):
        if m["side"] != "我" or n >= 6 or not match_text(norm_text(m["text"]), want):
            break
        n += 1
    return n


def judge_sent(msgs, text, prev_me="", prev_n=0):
    """发送后：最后一条非系统消息必须是「我」，其文字和任务文字规范化后完全一致。返回 (ok, how, got_norm)。
    how：exact；exact_multi（任务文字里有空行，parse_chat 的行距阈值把一个气泡拆成了连续几条「我」：把末尾连续的「我」拼起来才一致）；
    merged_with_previous（parse_chat 把紧挨着的上一条「我」的气泡粘在一起了：读到的 == 上一条的文字 + 任务文字，前缀必须和发送前读到的一模一样）；
    以上三种在只差标点时（见 match_text）how 末尾带 _punct；no_message / last_not_me / mismatch。
    prev_n：发送前末尾已经有几条和任务文字一样的「我」的气泡（trail_same）。大于 0 时，发送后末尾必须比它多一条，否则读到的只是发送前就有的那一条，
    不算核上（identical_to_previous：输入框清空了但新气泡没出来，或点发送被吞）。"""
    want = norm_text(text)
    real = [m for m in msgs if m["side"] != "系统"]
    if not real:
        return False, "no_message", ""
    last = real[-1]
    got = norm_text(last["text"])
    if last["side"] != "我":
        return False, "last_not_me", got
    suffix = lambda m: "" if m == "exact" else "_punct"
    m = match_text(got, want)
    if m:
        if prev_n and trail_same(real, want) <= prev_n:
            return False, "identical_to_previous", got
        return True, "exact" if m == "exact" else "punct_diff", got
    if prev_me and got.startswith(prev_me):
        m = match_text(got[len(prev_me):], want)
        if m:
            return True, "merged_with_previous" + suffix(m), got
    tail = []
    for msg in reversed(real):      # 末尾连续的「我」，从后往前拼，最多 6 条
        if msg["side"] != "我" or len(tail) >= 6:
            break
        tail.insert(0, norm_text(msg["text"]))
        if len(tail) > 1:
            m = match_text("".join(tail), want)
            if m:
                return True, "exact_multi" + suffix(m), "".join(tail)
    return False, "mismatch", got


def prev_me_text(msgs):
    """发送前最后一条非系统消息如果是「我」，规范化后的文字（给 judge_sent 认粘连用）；否则空串。"""
    real = [m for m in msgs if m["side"] != "系统"]
    return norm_text(real[-1]["text"]) if real and real[-1]["side"] == "我" else ""


# ---------- 读输入栏 ----------
def group_lines(rows, tol):
    """把识别行按视觉上的行分组（cy 相差在 tol 以内算同一行），组内按 cx 排；返回每行拼起来的文字，从上到下。"""
    out, cur, cy0 = [], [], None
    for r in sorted(rows, key=lambda r: (r["cy"], r["cx"])):
        if cur and abs(r["cy"] - cy0) > tol:
            out.append("".join(x["text"] for x in sorted(cur, key=lambda x: x["cx"])))
            cur = []
        if not cur:
            cy0 = r["cy"]
        cur.append(r)
    if cur:
        out.append("".join(x["text"] for x in sorted(cur, key=lambda x: x["cx"])))
    return out


def input_box_text(d, box, kbd, line_tol=None):
    """输入框里现在的全部文字（多行拼起来）。box 是视图树里输入框的框 (x0,y0,x1,y1)；读不到框时退回 wx.input_text（只读最后一行）。语音模式返回空串。
    注意（2026-10-19 真机实测）：键盘弹着时微信窗口被顶上去，输入栏在屏幕上的位置是 y≈1507，但视图树里输入框的框还是键盘收起时的位置（2518–2640），
    两者对不上；所以闸门只在键盘收起时用 box 读输入框（输入后先收键盘再读）。"""
    if wx.voice_mode(d):
        return ""
    if not box:
        return wx.input_text(d)
    x0, y0, x1, y1 = box
    pad = wx.Y(8)
    xmax = x0 + 0.85 * (x1 - x0)   # 框右边是麦克风 / 表情图标（会被认成「©」「④」），文字行的中心靠左：一整行的中心也不会超过框宽的一半多一点
    rows = [r for r in d["rows"] if y0 - pad <= r["cy"] <= y1 + pad and x0 - 4 <= r["cx"] <= xmax and r.get("conf", 1) >= 0.3]
    return "".join(group_lines(rows, line_tol or wx.Y(26)))


def classify_input(d, tree_ok, box):
    """输入栏现在是什么状态：voice（OCR 看到「按住 说话」）/ no_edit（视图树读到了但没有可见输入框：不是打字状态）/ text。"""
    if wx.voice_mode(d):
        return "voice"
    if tree_ok and box is None:
        return "no_edit"
    return "text"


# ---------- 手机适配层（离线测试时换成假的） ----------
class Phone:
    def see(self):
        return wx.see()

    def page(self, d):
        return wx.page_type(d)

    def title(self, d):
        return wx.chat_title(d)

    def kbd(self):
        return wx.kbd_shown()

    def edit_box(self):
        """(视图树读到了, 可见输入框的框或 None)。"""
        import vtree
        try:
            r = vtree.read(lambda cmd: wx.adb(cmd), user=wx.WX_USER)
        except Exception:
            return False, None
        if not r["ok"]:
            return False, None
        cand = [v for v in r["views"] if v["edit"] and v["vis"] and v["box"][2] - v["box"][0] >= 100 and v["box"][3] - v["box"][1] >= 20]
        if not cand:
            return True, None
        v = max(cand, key=lambda v: (v["box"][2] - v["box"][0]) * (v["box"][3] - v["box"][1]))
        return True, tuple(v["box"])

    def parse(self, d, kbd):
        return wx.parse_chat(d, kbd)

    def tap(self, x, y):
        wx.tap(x, y)

    def type_text(self, text):
        """输入文字；命令失败（返回码非 0、或输出里 status 是 error）就中止：文字没输进去（或只输了一半），不能往下点发送。"""
        _, p = P.run(["io", "text", text])
        if p.returncode != 0 or re.search(r'"status"\s*:\s*"error"', p.stdout or ""):
            raise _PreSend(f"输入命令失败（返回码 {p.returncode}），没发送", detail=((p.stderr or "") + (p.stdout or ""))[:120])

    def delivery(self):
        """点发送之后现场读一屏，看最后一条「我」的气泡左边有没有红圈 / 转圈（见 delivery_state）。"""
        d = wx.see()
        return delivery_state(d, wx.parse_chat(d, wx.kbd_shown())[1], wx.SHOT)

    def chat_info(self):
        """点会话页右上角「…」进聊天信息页，读整屏文字，再按返回回会话页。返回 (进到聊天信息页了, 整屏文字, 回到会话页了)。"""
        W, H = P.screen_size()
        wx.tap(round(0.925 * W), round(0.071 * H))
        on_info, text = False, ""
        for _ in range(8):
            time.sleep(0.4)
            if re.search(r"ChatInfo|ChatroomInfo", wx.adb("dumpsys window | grep mCurrentFocus")):
                on_info = True
                time.sleep(0.6)
                text = "".join(r["text"] for r in wx.see()["rows"] if r.get("conf", 1) >= 0.3)
                break
        back = False
        P.run(["io", "button", "BACK"])
        for _ in range(8):
            time.sleep(0.4)
            if wx.chat_view_visible():
                back = True
                break
        return on_info, text, back

    def hide_kbd(self):
        """收键盘：键盘弹着时按一次返回只会收键盘（调用前必须确认键盘确实弹着，没弹时返回会退出会话页）。"""
        P.run(["io", "button", "BACK"])
        time.sleep(0.7)

    def clear(self):
        return wx.cmd_clear()

    def shot(self, path):
        P.run(["screenshot", "--max-size", "800", "--format", "jpeg", "--quality", "60", "--output", path])
        return path

    def sleep(self, s):
        time.sleep(s)


_SEND_TEXT = re.compile(r"^[^0-9A-Za-z一-鿿]{0,4}发送$")


def send_button(d, box=None):
    """输入框右边绿色的「发送」按钮（输入了文字才出现）；和 wx.cmd_send 同一个找法，再加两条：
    ① OCR 常把旁边的图标碎片和按钮字连成一行（2026-10-19 实测「◎ ［发送」，置信度 0.3，中心在按钮左边）：行尾是「发送」、前面只有符号碎片也认，
       这种行点按钮的固定位置（宽度的 0.91 处，实测按钮中心 1111/1220）而不是行的中心；
    ② 必须在输入栏那一带（聊天里右对齐的气泡文字恰好是「发送」时不能点到它），有几个取离输入框最近的。"""
    hit = [r for r in d["rows"] if _SEND_TEXT.match(r["text"].strip()) and r["cx"] > wx.X(800) and r["cy"] > wx.Y(1000)]
    if box:
        mid = (box[1] + box[3]) / 2
        hit = [r for r in hit if abs(r["cy"] - mid) <= (box[3] - box[1]) / 2 + wx.Y(90)]
        hit.sort(key=lambda r: abs(r["cy"] - mid))
    if not hit:
        return None
    r = hit[0]
    if r["text"].strip() == "发送":
        return r["cx"], r["cy"]
    return round(0.91 * d.get("W", P.screen_size()[0])), r["cy"]


# ---------- 发送失败（红圈）/ 还在发送（转圈）检测 ----------
# ink 图片 x,y,w,h：框里非底色像素占比；ink --red：红色像素占比（imgtools：macOS 编译的 bin/ink，没有就用 Pillow，都没有返回 None → unknown）
DELIVERY_CHECK = True
RED_MIN = 0.06      # 红圈（直径约 0.05 倍屏宽，圆里有个白色感叹号）在 0.105W × 0.03H 的框里约占 0.2；没有红圈时框里是纯底色，红色占比是 0
SPIN_MIN = 0.015    # 转圈（灰色细弧）占比估计 0.02 到 0.05；框里正常是纯底色（EDEDED），占比 0
DELIVERY_SETTLE = 2.5


def failure_box(d, msg):
    """最后一条「我」的气泡左边那块空地（微信把发送失败的红圈 / 发送中的转圈画在这里）：(x, y, w, h) 真实像素；算不出来返回 None。
    msg 要带 wx.parse_chat 给的 cy / cy_last；文字左边界取这条消息所有识别行里最靠左的，往左留 0.036 倍宽（气泡内边距约 0.028 倍宽，别框到绿色气泡本身），
    再往左取 0.105 倍宽；高度取 0.03 倍屏高（比一行气泡矮，不会框到上下邻居），以气泡文字块的垂直中心为中心。"""
    if "cy" not in msg:
        return None
    rows = [r for r in d.get("rows", []) if msg["cy"] - 3 <= r["cy"] <= msg.get("cy_last", msg["cy"]) + 3 and r.get("conf", 1) >= 0.3]
    if not rows:
        return None
    W, H = d["W"], d["H"]
    left = min(r["x"] for r in rows)
    top, bottom = min(r["y"] for r in rows), max(r["y"] + r["h"] for r in rows)
    x1 = left - round(0.036 * W)
    x0 = max(0, x1 - round(0.105 * W))
    if x1 - x0 < 0.04 * W:
        return None
    bh = round(0.03 * H)
    return (x0, (top + bottom) // 2 - bh // 2, x1 - x0, bh)


def _ink(img, box, red=False):
    """ink 量一个框：返回 0 到 1 的占比；ink 不可用（没编译也没 Pillow）或出错返回 None。"""
    if not imgtools.have("ink"):
        return None
    try:
        out = imgtools.run("ink", *(["--red"] if red else []), img, ",".join(str(int(v)) for v in box), timeout=15)
        v = json.loads(out)
        return float(v[0])
    except Exception:
        return None


def delivery_state(d, msgs, img, ink=None):
    """点发送之后看最后一条「我」的气泡左边：ok / failed（红色圆形感叹号）/ sending（有东西，像转圈）/ unknown（最后一条不是我、没几何、ink 读不了）。
    返回 (状态, 详情 dict)。img 是 d 对应的那张全尺寸截图的路径（wx.SHOT）。"""
    ink = ink or _ink
    real = [m for m in msgs if m["side"] != "系统"]
    if not real or real[-1]["side"] != "我":
        return "unknown", {"why": "最后一条不是我"}
    box = failure_box(d, real[-1])
    if not box:
        return "unknown", {"why": "没有气泡位置"}
    red = ink(img, box, True)
    fill = ink(img, box, False)
    det = {"box": list(box), "red": red, "fill": fill}
    if red is None or fill is None:
        return "unknown", {**det, "why": "ink 读不了"}
    if red >= RED_MIN:
        return "failed", det
    if fill >= SPIN_MIN:
        return "sending", det
    return "ok", det


# ---------- 草稿留底（phone_send 自己拒绝草稿时，和 ph.py 执行器模式清草稿前，都用它） ----------
def backup_draft(tid, text, source, extra=""):
    """草稿原文追加写进 <id>.log（本机 scratch，不打印），写完读回确认；成功返回 True。草稿可能是本人没发完的话，清掉就没了，所以先留底。"""
    try:
        path = task_path(tid, ".log")
        os.makedirs(TASK_DIR, exist_ok=True)
        line = f"{time.strftime('%H:%M:%S')} 草稿留底（{source}，{len(text)} 字）：{json.dumps(text, ensure_ascii=False)}" + (f" 〔{extra}〕" if extra else "") + "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        with open(path, encoding="utf-8") as f:
            return f.read().endswith(line)
    except Exception:
        return False


# ---------- 闸门 ----------
def _out(res, rc):
    print("RESULT " + json.dumps(res, ensure_ascii=False))
    return rc


def run_gate(tid, ph=None, dry_run=False, max_age_hours=24.0, env=None, log=print):
    """返回退出码。ph 是 Phone（或测试里的假手机）。"""
    ph = ph or Phone()
    env = os.environ if env is None else env
    t0 = time.time()
    res = {"task": tid, "sent": False, "state": None, "reason": "", "seconds": 0.0}

    def finish(rc, reason="", **kw):
        res.update(reason=reason, seconds=round(time.time() - t0, 1), **kw)
        return _out(res, rc)

    if not dry_run and not PC.allow_send():   # 替主人给真人发消息的总开关（phone.control.allow_send，缺省关）：没开连任务文件都不读，更不碰手机
        log(f"[拒绝] {PC.SEND_OFF_MSG}")
        return finish(PC.SEND_DISABLED_EXIT, PC.SEND_OFF_MSG)

    def refuse(reason, hint=""):
        log(f"[拒绝] {reason}" + (f"。{hint}" if hint else ""))
        return finish(EXIT_REFUSED, reason + (f"。{hint}" if hint else ""))

    env_tid = env.get("PHONE_TASK_ID", "")
    if env_tid and env_tid != tid:
        return refuse(f"执行器模式（PHONE_TASK_ID={env_tid}）下只能发自己的任务，不是 {tid}")
    try:
        with task_lock(tid):
            return _gate_locked(tid, ph, dry_run, max_age_hours, res, finish, refuse, log)
    except TaskError as e:
        return refuse(str(e))
    except Exception as e:  # noqa: BLE001  发送前的检查出错（adb 超时、识别结果坏了…）：没输入、没点发送，退出码 2（不是 1：1 的意思是「点了发送但没核上」）
        msg = f"检查时出错：{type(e).__name__}: {e}"
        try:
            note_attempt(load_task(tid), msg)
        except Exception:
            pass
        return refuse(msg + "，没输入、没发送")


def _gate_locked(tid, ph, dry_run, max_age_hours, res, finish, refuse, log):
    # 1. 任务
    try:
        task = load_task(tid)
        age = task_age_hours(task)
    except TaskError as e:
        return refuse(str(e))
    res["state"] = task["state"]
    if task["state"] != "approved":
        why = {"sending": "上一次发送没有结束（进程可能被杀了），不确定发没发出去",
               "sent_verified": "已经发过并核对过了", "sent_unverified": "上一次点了发送但没核上，不确定发没发出去",
               "sent_failed": "上一次点了发送但微信显示发送失败（红圈），不自动重发"}.get(task["state"], "状态不对")
        return refuse(f"任务状态是 {task['state']}，不是 approved：{why}，不再发", "先看聊天里实际有没有这条；要重发请新建任务")
    if age > max_age_hours:
        return refuse(f"任务已建了 {age:.1f} 小时（超过 {max_age_hours:g} 小时），可能过期了", "确认还要发就新建一个任务")
    text, chat = task["text"], task["chat"]
    want = norm_text(text)
    if not want:
        return refuse("任务文字规范化后是空的")

    # 2. 页面和标题
    d = ph.see()
    pt = ph.page(d)
    if pt != "chat":
        return refuse(f"前台不是微信会话页（识别为 {pt}）", "先打开和「" + chat + "」的会话")
    title = ph.title(d)
    if norm_title(title) != norm_title(chat):
        return refuse(f"会话标题是「{title}」，任务要发给「{chat}」，对不上")

    # 3. 输入栏状态（键盘弹着时视图树里输入框的框是旧位置，所以先收键盘再读）
    kbd = ph.kbd()
    if kbd:   # dry-run 也一样收（只按一次返回），否则读到的输入框位置是旧的，草稿检查不准
        ph.hide_kbd()
        d = ph.see()
        kbd = ph.kbd()
        if kbd:
            return refuse("键盘收不起来（按了一次返回还弹着）")
        if ph.page(d) != "chat" or norm_title(ph.title(d)) != norm_title(chat):
            return refuse(f"收键盘后页面不对了（识别为 {ph.page(d)}，标题「{ph.title(d)}」）")
    tree_ok, box = ph.edit_box()
    mode = classify_input(d, tree_ok, box)
    if mode == "voice":
        return refuse("输入栏是语音模式（显示「按住 说话」）", "先点输入栏最左边的键盘图标切到打字（闸门不会去点「按住 说话」）")
    if mode == "no_edit":
        return refuse("视图树里没有可见的输入框，输入栏不是打字状态", "看截图确认；语音模式先点最左边的键盘图标")

    # 4. 草稿
    draft = ""
    for _ in range(3):  # 光标闪烁会被认成一个字：连读三次，只要有一次是空就算空；三次都有字才算草稿
        draft = norm_text(input_box_text(d, box, kbd))
        if not draft:
            break
        ph.sleep(0.4)
        d = ph.see()
        kbd = ph.kbd()
        _, box = ph.edit_box() if tree_ok else (tree_ok, box)
    if draft:
        raw = input_box_text(d, box, kbd)
        try:  # 草稿原文记进任务文件和 <id>.log（清掉它之前留个底，万一是本人写了一半的话）
            note_attempt(task, "拒绝：输入框里有草稿：" + raw[:500])
        except Exception:
            pass
        backup_draft(tid, raw, "闸门拒绝时")
        return refuse(f"输入框里有残留草稿（{len(draft)} 字）", "先 ph.py wx clear（闸门不替你清；草稿原文已记在任务日志里，ph.py 清草稿前还会再留一次底）")
    hint = task.get("expect_hint")
    if isinstance(hint, str) and hint.strip():   # 可选：同名联系人的线索，进聊天信息页核对
        on_info, info_text, back_ok = ph.chat_info()
        if not on_info:
            return refuse("点会话页右上角「…」没进到聊天信息页，没法核对 expect_hint", "不放行：看截图确认页面，再重来")
        if not back_ok:
            return refuse("核对聊天信息后没回到会话页", "先 ph.py look 看现在在哪")
        if norm_text(hint) not in norm_text(info_text):
            return refuse(f"聊天信息页里没找到线索「{hint}」（会话标题对，但可能是同名的另一个人）", "停下，如实报告，不许自己挑")
        d = ph.see()
        kbd = ph.kbd()
        if ph.page(d) != "chat" or norm_title(ph.title(d)) != norm_title(chat):
            return refuse(f"核对聊天信息后页面不对了（识别为 {ph.page(d)}，标题「{ph.title(d)}」）")
        tree_ok, box = ph.edit_box()
    pre_msgs = ph.parse(d, kbd)[1]
    prev_me = prev_me_text(pre_msgs)
    prev_n = trail_same([m for m in pre_msgs if m["side"] != "系统"], want)

    if dry_run:
        log(f"[dry-run] 检查全部通过：会话「{title}」，输入栏打字模式、输入框为空，会发 {len(text)} 字。没有输入、没有点发送（键盘弹着时按过一次返回收键盘；任务带 expect_hint 时进过一次聊天信息页）。")
        return finish(EXIT_OK, "dry_run_ok", title=title)

    # 5. 开始发：先落 sending（之后任何一步出事，都不会被当成"还没发"重发）
    set_state(task, "sending", "开始输入")
    res["state"] = "sending"
    tapped = typed = False
    try:
        cx, cy = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2) if box else (wx.X(500), wx.Y(2279))
        # 弹键盘：点一下，最多等 2 秒（输入法有时慢）；还没弹出才点第二下（第二下落点是旧位置，键盘已经弹出时会落在键盘上，所以必须先等够）
        if not kbd:
            for attempt in (0, 1):
                ph.tap(cx, cy)
                for _ in range(8):
                    ph.sleep(0.25)
                    if ph.kbd():
                        break
                if ph.kbd():
                    break
            if not ph.kbd():
                raise _PreSend("点了输入框两次键盘都没弹出，没输入")
        typed = True
        ph.type_text(text)
        ph.sleep(0.6)
        if ph.kbd():           # 收键盘再读：键盘弹着时视图树里输入框的框对不上屏幕（见 input_box_text）。键盘没弹就不按返回（会退出会话页）
            ph.hide_kbd()
        if ph.kbd():
            raise _PreSend("输入后键盘收不起来，没发送")
        d2 = ph.see()
        kbd2 = False
        _, box2 = ph.edit_box() if tree_ok else (tree_ok, box)
        got = norm_text(input_box_text(d2, box2, kbd2))
        res["typed_readback_len"] = len(got)
        if not typed_ok(got, want):
            raise _PreSend(f"输入后读回输入框和任务文字对不上（读到 {len(got)} 字），没发送", detail=f"读到的开头：{got[:30]}")
        if ph.page(d2) != "chat" or norm_title(ph.title(d2)) != norm_title(chat):
            raise _PreSend(f"点发送前页面变了（现在是「{ph.title(d2)}」），没发送")
        btn = send_button(d2, box2)
        if not btn:
            raise _PreSend("输入框右边没找到「发送」按钮，没发送")
        # 6. 点发送（先记 tapped 再点：点击已送达但调用抛异常时，也必须按「可能已发出」处理）
        tapped = True
        ph.tap(*btn)
        ok, how, got_msg, retaps = False, "no_message", "", 0
        for i in range(12):
            ph.sleep(0.25)
            d3 = ph.see()
            if ph.page(d3) != "chat":
                how = "not_chat_page"
                continue
            k3 = ph.kbd()
            msgs = ph.parse(d3, k3)[1]
            _, b3 = ph.edit_box() if tree_ok else (tree_ok, None)
            ok_msg, how, got_msg = judge_sent(msgs, text, prev_me, prev_n)
            left = norm_text(input_box_text(d3, b3, k3))
            if ok_msg and not left:
                ok = True
                break
            if ok_msg and left:
                how = "input_not_empty"
            elif i >= 3 and not retaps and left and typed_ok(norm_text(left), want):
                # 点发送偶尔被吞：输入框里还是我们的字、发送按钮还在，说明没发出去（发出去输入框会立刻清空），原位再点一次
                btn2 = send_button(d3, b3)
                if btn2:
                    ph.tap(*btn2)
                    retaps += 1
        dstate, ddet = "skipped", {}
        if ok and DELIVERY_CHECK:       # 核对通过之后再等一会儿，看气泡左边有没有红圈（发送失败）/ 还在转圈
            try:
                ph.sleep(DELIVERY_SETTLE)
                dstate, ddet = ph.delivery()
                if dstate == "sending":
                    ph.sleep(2.0)
                    dstate, ddet = ph.delivery()
            except Exception as e:  # noqa: BLE001  检测本身出错不能把已发出的结果弄丢：记 unknown，照核对结果走
                dstate, ddet = "unknown", {"why": f"{type(e).__name__}: {e}"}
            if dstate == "sending":
                ok, how = False, "still_sending"
        try:
            evid = ph.shot(task_path(tid, ".sent.jpg"))
        except Exception:  # 证据截图失败不能把已发出的结果弄丢
            evid = ""
        verify = {"how": how, "delivery": dstate, "delivery_detail": ddet, "want_len": len(want), "got_len": len(got_msg), "retaps": retaps, "prev_me": prev_me if how.startswith("merged_with_previous") else "", "prev_n": prev_n, "t": now_iso()}
        if ok and dstate == "failed":
            verify["sent_failed"] = True
            set_state(task, "sent_failed", "读回一致，但气泡左边有红色感叹号：微信显示发送失败，没发出去", sent_at=now_iso(), failed_at=now_iso(), evidence=evid, verify=verify)
            log(f"[失败] 点了发送，气泡出来了，但气泡左边有红色感叹号（微信的发送失败标志）：消息没发出去。不要重发、不要点红圈：先看聊天，确认后新建任务。证据 {evid}")
            return finish(EXIT_FAILED, "sent_failed:red_icon", sent=False, state="sent_failed", evidence=evid, verify=verify)
        if ok:
            set_state(task, "sent_verified", f"读回一致（{how}）", sent_at=now_iso(), evidence=evid, verify=verify)
            log(f"[发送] 已发出并核对一致（{how}），会话「{title}」，{len(text)} 字，证据 {evid}" + ("；注意：读回的标点和任务文字有 OCR 层面的差异，汉字字母数字完全一致" if "punct" in how else ""))
            return finish(EXIT_OK, "", sent=True, state="sent_verified", evidence=evid, verify=verify)
        verify["got_head"] = got_msg[:120]
        set_state(task, "sent_unverified", f"点了发送但没核上（{how}）", sent_at=now_iso(), evidence=evid, verify=verify)
        log(f"[警告] 点了发送，但读回没核上（{how}）。读到 {len(got_msg)} 字，要的是 {len(want)} 字。不要重发：先看聊天里实际有没有这条。证据 {evid}")
        return finish(EXIT_UNVERIFIED, f"sent_unverified:{how}", sent=True, state="sent_unverified", evidence=evid, verify=verify)
    except _PreSend as e:
        log(f"[中止] {e}")
        if typed:
            try:
                ph.clear()
            except Exception:
                pass
        set_state(task, "approved", f"发送前中止：{e}")
        note_attempt(task, str(e) + (f"（{e.detail}）" if getattr(e, "detail", "") else ""))
        res["state"] = "approved"
        return finish(EXIT_REFUSED, str(e))
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        if tapped:
            set_state(task, "sent_unverified", f"点了发送后出错：{msg}", sent_at=now_iso())
            log(f"[警告] 点了发送之后出错：{msg}。不要重发：先看聊天里实际有没有这条。")
            return finish(EXIT_UNVERIFIED, f"sent_unverified:{msg}", sent=True, state="sent_unverified")
        if typed:
            try:
                ph.clear()
            except Exception:
                pass
        set_state(task, "approved", f"发送前出错：{msg}")
        note_attempt(task, msg)
        res["state"] = "approved"
        log(f"[中止] 发送前出错：{msg}（没点发送，已尝试清空输入框）")
        return finish(EXIT_REFUSED, msg)


class _PreSend(Exception):
    """点发送之前的中止：没发出去，任务回到 approved。detail 只写进任务文件，不打印（里面可能有消息内容）。"""
    def __init__(self, msg, detail=""):
        super().__init__(msg)
        self.detail = detail


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", required=True, help="任务 id（scratch/phone_tasks/<id>.json）")
    ap.add_argument("--dry-run", action="store_true", help="只做检查，不输入、不点、不改任务文件")
    ap.add_argument("--max-age-hours", type=float, default=24.0)
    a = ap.parse_args(argv)
    age = 24.0 if os.environ.get("PHONE_TASK_ID") else a.max_age_hours   # 执行器模式下不听 --max-age-hours（haiku 不能把过期的任务放宽放行）
    return run_gate(a.task, dry_run=a.dry_run, max_age_hours=age)


if __name__ == "__main__":
    sys.exit(main())
