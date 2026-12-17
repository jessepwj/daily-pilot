"""phone_send / phone_task / ph.py 执行器模式拦截 / wx 语音模式 的离线测试（不连手机、不调模型）：python3 scripts/test_phone_send.py
用假数据：识别结果（vision 的 rows）、假手机、假的 claude 程序（一个会吐事件流的小脚本）。有一项不对退出码 1。"""
import json, os, stat, sys, tempfile, time

os.environ["MOBILECLI_DEVICE"] = "offline-test"   # phonelab 不去 adb connect
os.environ["PHONE_SIZE"] = "1220x2712"
os.environ.pop("PHONE_TASK_ID", None)
os.environ["PR__PHONE__CONTROL__ALLOW_SEND"] = "true"   # 这些测试测的是闸门本身，要先把发送总开关打开；总开关关着的行为在文件末尾单独测
os.environ.setdefault("PR__OWNER__NAME", "林知")   # 提示词里的主人名（虚构）；新机器没配 owner.name 时 build_system 会报缺项
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import phone_mirror
phone_mirror.require = lambda dev, adb=None: ({"status": "running"}, "")    # 这个测试不连手机，也不该起投屏窗口；投屏闸门有自己的测试 test_phone_mirror.py
import portable
os.chdir(P.ROOT)   # shot 路径白名单的相对路径按当前目录算（执行器的 cwd 就是 phone-lab）
import wx
import phone_send as G
import phone_task as T
import ph as PHM

bad = 0


def check(name, cond, detail=""):
    global bad
    if not cond:
        bad += 1
        print(f"✗ {name} {detail}")


TMP = tempfile.mkdtemp(prefix="test_phone_send_")
G.TASK_DIR = os.path.join(TMP, "phone_tasks")
T.LOCK_PATH = os.path.join(G.TASK_DIR, ".phone.lock")
os.makedirs(G.TASK_DIR, exist_ok=True)

# ---------- 规范化比较 ----------
LONG = "【测试】phone_task 长消息：这是一段用来测试折行的话，包含中文标点、English words、数字 12345，还有“引号”和（括号）……最后一句！"
for a, b, want in [("你好，世界！", "你好,世界!", True), ("你好  世界", "你好世界", True), ("你好\n世界", "你好 世界", True), ("【测试】abc", "[测试]abc", True),
                   ("“引号”", '"引号"', True), ("……", "......", True), ("……", "...", False), ("A B", "AB", True), ("你好😀", "你好", True), ("ＡＢＣ１２３", "ABC123", True),
                   ("你好", "你坏", False), ("abc", "ABC", False), ("你好。", "你好", False), ("12345", "12346", False), ("", "你好", False)]:
    check("norm_text", (G.norm_text(a) == G.norm_text(b)) == want, f"{a!r} vs {b!r}")
check("norm_title", G.norm_title("小周 - 商城智能体 ") == G.norm_title("小周-商城智能体") and G.norm_title("文件传输助手") != G.norm_title("文件传输助手2"))
check("norm_title 全角", G.norm_title("ＡＢ（3）") == G.norm_title("AB(3)"))

# ---------- judge_sent：同一个气泡折成多行拼起来 ----------
me = lambda t: {"side": "我", "text": t}
other = lambda t: {"side": "对方", "text": t}
sysm = lambda t: {"side": "系统", "text": t}
wrapped = "".join(["【测试】phone_task 长消", "息：这是一段用来测试折行的话，包含", "中文标点、English words、数字 12345，", "还有“引号”和（括号）……最后一句！"])
check("judge 折行拼接一致", G.judge_sent([me(wrapped)], LONG)[:2] == (True, "exact"))
check("judge 空白全半角差异", G.judge_sent([me(wrapped.replace("，", ", ").replace("！", "!"))], LONG)[0])
check("judge 系统行在后面不算", G.judge_sent([me(LONG), sysm("以上是打招呼的内容")], LONG)[0])
check("judge 最后一条是对方", G.judge_sent([me(LONG), other("好的")], LONG)[:2] == (False, "last_not_me"))
check("judge 少三个字（一句！）", G.judge_sent([me(LONG[:-3])], LONG)[:2] == (False, "mismatch"))
check("judge 多一个字", G.judge_sent([me(LONG + "好")], LONG)[:2] == (False, "mismatch"))
check("judge 只多一个标点：算核上（punct_diff）", G.judge_sent([me(LONG + "。")], LONG)[:2] == (True, "punct_diff"))
check("judge 漏读一个顿号：算核上（实测 143 字的那条）", G.judge_sent([me("【测试】长消息“引号”（括号）后面的话，还有。")], "【测试】长消息“引号”、（括号）后面的话，还有。")[:2] == (True, "punct_diff"))
check("judge 漏读三个标点还算核上", G.judge_sent([me("你好我是林知的助理想问一下进展")], "你好，我是林知的助理，想问一下进展。")[:2] == (True, "punct_diff"))
check("judge 漏读标点太多（6 个）不行", G.judge_sent([me("你好我是林知的助理想问一下进展")], "你好，我是，林知，的助理，想问，一下进展。")[:2] == (False, "mismatch"))
# PUNCT_TOLERANT 不能把「内容不同」放过去（第二轮评审的反例）
for got_, want_ in [("今天温度5度", "今天温度-5度"), ("105万", "10.5万"), ("1030", "10:30"), ("1000元", "1,000元"), ("你好?", "你好!"), ("好的", "好的 да"), ("caf", "café"),
                    ("你好", "你好?"), ("a+b", "ab"), ("50%", "50"), ("第3条", "第3.条"), ("好的", "好的。。。。"), ("ab", "а b")]:
    check(f"match_text 不放过 {got_!r}≠{want_!r}", G.match_text(G.norm_text(got_), G.norm_text(want_)) is None, G.match_text(G.norm_text(got_), G.norm_text(want_)))
for got_, want_ in [("你好世界", "你好，世界"), ("你好,世界", "你好、世界"), ("他说你好", "他说“你好”"), ("苹果香蕉", "苹果、香蕉；梨")]:
    check(f"match_text 放过小标点 {want_!r}", G.match_text(G.norm_text(got_), G.norm_text(want_)) in ("exact", "punct") or got_ == "苹果香蕉", G.match_text(G.norm_text(got_), G.norm_text(want_)))
check("match_text 内容少一个字不行", G.match_text("你好世界", "你好世") is None)
check("trail_same 数末尾相同的「我」", G.trail_same([other("嗨"), me("好"), me("好")], "好") == 2 and G.trail_same([me("好"), other("嗨")], "好") == 0)
# 发送前末尾就有一条一模一样的「我」：发送后必须多一条
check("judge 重发同一句：没多出新气泡 → identical_to_previous", G.judge_sent([me("收到")], "收到", G.norm_text("收到"), 1)[:2] == (False, "identical_to_previous"))
check("judge 重发同一句：多出一条 → 通过", G.judge_sent([me("收到"), me("收到")], "收到", G.norm_text("收到"), 1)[:2] == (True, "exact"))
check("judge 重发同一句：粘连成一个气泡 → merged", G.judge_sent([me("收到收到")], "收到", G.norm_text("收到"), 1)[:2] == (True, "merged_with_previous"))
check("judge 前面是别人的话，prev_n=0 → 通过", G.judge_sent([other("好"), me("好")], "好", "", 0)[:2] == (True, "exact"))
check("judge 汉字不同即使标点一样也不行", G.judge_sent([me("你好，我是林知的助理，想问一下进度。")], "你好，我是林知的助理，想问一下进展。")[0] is False)
check("judge 大小写不同不行", G.judge_sent([me("Hello World 你好")], "hello world 你好")[0] is False)
G.PUNCT_TOLERANT = False
check("PUNCT_TOLERANT=False 时漏标点不行", G.judge_sent([me(LONG + "。")], LONG)[0] is False and G.judge_sent([me(LONG)], LONG)[:2] == (True, "exact"))
G.PUNCT_TOLERANT = True
check("judge 粘连上一条 + 漏标点", G.judge_sent([me(prev_ + "你好，世界。")], "你好世界。", G.norm_text(prev_))[:2] == (True, "merged_with_previous_punct") if (prev_ := "上一条我发的话") else False)
check("judge 多气泡拼接 + 漏标点", G.judge_sent([me("第一行"), me("第二行好")], "第一行\n第二行，好")[:2] == (True, "exact_multi_punct"))
check("judge 错一个字", G.judge_sent([me(LONG.replace("测试", "测式"))], LONG)[0] is False)
check("judge 没有消息", G.judge_sent([], LONG)[:2] == (False, "no_message"))
check("judge 只有系统行", G.judge_sent([sysm("15:30")], LONG)[:2] == (False, "no_message"))
prev = "上一条我发的话"
check("judge 粘连上一条（前缀必须一致）", G.judge_sent([me(prev + LONG)], LONG, G.norm_text(prev))[:2] == (True, "merged_with_previous"))
check("judge 粘连但前缀不对", G.judge_sent([me("别的话" + LONG)], LONG, G.norm_text(prev))[0] is False)
check("judge 没有上一条时不认粘连", G.judge_sent([me(prev + LONG)], LONG, "")[0] is False)
check("prev_me_text", G.prev_me_text([other("嗨"), me(prev)]) == G.norm_text(prev) and G.prev_me_text([me(prev), other("嗨")]) == "" and G.prev_me_text([]) == "")

# ---------- 发送前读回输入框（容忍少量 OCR 错字） ----------
w = G.norm_text(LONG)
check("typed_ok 完全一致", G.typed_ok(w, w))
check("typed_ok 末尾几行", G.typed_ok(w[-40:], w))
check("typed_ok 末尾带一个错字", G.typed_ok(w[-40:-20] + "错" + w[-19:], w))
check("typed_ok 旧剪贴板内容", not G.typed_ok(G.norm_text("完全不相干的一段以前复制过的内容，不应该被发出去"), w))
check("typed_ok 空", not G.typed_ok("", w))
check("typed_ok 短文字错一半", not G.typed_ok(G.norm_text("你好吗"), G.norm_text("你好呀朋友")))
check("typed_ok 短文字一致", G.typed_ok(G.norm_text("好的"), G.norm_text("好的")))
check("typed_ok 15 字里多读一个字（真机实测『请3忽略』）", G.typed_ok(G.norm_text("【测试】复核第二轮修改，请3忽略"), G.norm_text("【测试】复核第二轮修改，请忽略")))
check("typed_ok 15 字里少读一个字", G.typed_ok(G.norm_text("【测试】复核第二轮修改，忽略"), G.norm_text("【测试】复核第二轮修改，请忽略")))
check("typed_ok 15 字里编辑距离 3 不行", not G.typed_ok(G.norm_text("【测试】复核第三轮改动，请忽略"), G.norm_text("【测试】复核第二轮修改，请忽略")))
check("typed_ok 完全不同的 15 字不行", not G.typed_ok(G.norm_text("明天下午三点开会别迟到哦谢谢啦"), G.norm_text("【测试】复核第二轮修改，请忽略")))
check("typed_ok 3 字以下必须完全一致", not G.typed_ok("好吗", "好的") and not G.typed_ok("好", "好的") and G.typed_ok("好的", "好的"))
check("typed_ok 6 字错两个不行", not G.typed_ok("你好吗朋友", "你好呀伙计"))
check("edit_distance", G.edit_distance("kitten", "sitting") == 3 and G.edit_distance("", "ab") == 2 and G.edit_distance("ab", "ab") == 0)

# ---------- 输入栏：语音模式识别、多行读取 ----------
R = lambda text, cx, cy, h=50, conf=1.0: {"text": text, "cx": cx, "cy": cy, "x": cx - 100, "y": cy - h // 2, "w": 200, "h": h, "conf": conf, "bl": "FFFFFF", "br": "FFFFFF", "lv": 0, "rv": 0}
voice_d = {"W": 1220, "H": 2712, "rows": [R("按住 说话", 610, 2575), R("14:20", 610, 120)]}
text_d = {"W": 1220, "H": 2712, "rows": [R("你好", 300, 2575)]}
check("wx.voice_mode 带空格", wx.voice_mode(voice_d))
check("wx.voice_mode 无空格", wx.voice_mode({"rows": [R("按住说话", 610, 2575)]}))
check("wx.voice_mode 打字模式", not wx.voice_mode(text_d))
check("wx.voice_mode 聊天内容里的『按住说话』不算（不在输入栏高度）", not wx.voice_mode({"rows": [R("按住说话", 610, 1200)]}))
check("wx.input_text 语音模式不当草稿", wx.input_text(voice_d) == "")
check("classify_input voice", G.classify_input(voice_d, True, None) == "voice" and G.classify_input(voice_d, False, None) == "voice")
check("classify_input no_edit", G.classify_input(text_d, True, None) == "no_edit")
check("classify_input 树读不到当打字", G.classify_input(text_d, False, None) == "text")
check("classify_input text", G.classify_input(text_d, True, (130, 2500, 1000, 2650)) == "text")
box3 = (130, 2380, 1000, 2650)   # 三行高的输入框
multi = {"W": 1220, "H": 2712, "rows": [R("这是第一行的字", 500, 2420, conf=0.9), R("第二行", 400, 2480), R("第三行结尾", 450, 2575), R("上面是聊天气泡", 600, 1500),
                                       R("©", 1100, 2575)]}
check("input_box_text 多行拼起来、不含框外", G.input_box_text(multi, box3, False) == "这是第一行的字第二行第三行结尾", G.input_box_text(multi, box3, False))
check("input_box_text 空框", G.input_box_text({"rows": [R("上面是聊天气泡", 600, 1500)]}, (130, 2500, 1000, 2650), False) == "")
check("input_box_text 语音模式空", G.input_box_text(voice_d, (130, 2500, 1000, 2650), False) == "")
check("group_lines 同一行的碎片按 x 排", G.group_lines([R("世界", 600, 2575), R("你好", 300, 2578)], 26) == ["你好世界"])

check("norm_text 表情变体选择符和数字键帽", G.norm_text("我爱你❤️") == G.norm_text("我爱你") and G.norm_text("1️⃣好") == G.norm_text("1好") and G.norm_text("✔️完成") == G.norm_text("完成"))
check("judge exact_multi（含空行的消息被拆成连续几条「我」）", G.judge_sent([other("嗨"), me("第一行"), me("第二行"), me("第四行（空行之后）。")], "第一行\n第二行\n\n第四行（空行之后）。")[:2] == (True, "exact_multi"))
check("judge exact_multi 只拼末尾连续的「我」", G.judge_sent([me("第一行"), other("嗯"), me("第二行")], "第一行\n第二行")[0] is False)
check("judge exact_multi 前面多一条不相干的「我」不影响", G.judge_sent([me("无关的话"), me("第一行"), me("第二行")], "第一行\n第二行")[:2] == (True, "exact_multi"))
check("judge exact_multi 缺一段不行", G.judge_sent([me("第一行"), me("第四行")], "第一行\n第二行\n第四行")[0] is False)
# 发送按钮：整行认对 / 和图标碎片连成一行 / 聊天里右对齐的气泡文字也是「发送」
SB1 = lambda rows, box=(146, 2400, 885, 2640): G.send_button({"W": 1220, "H": 2712, "rows": rows}, box)
check("send_button 整行", SB1([R("发送", 1111, 2583)]) == (1111, 2583))
check("send_button 图标碎片连成一行（点固定位置 0.91 宽处）", SB1([R("◎ ［发送", 1032, 2583, conf=0.3)]) == (1110, 2583), SB1([R("◎ ［发送", 1032, 2583, conf=0.3)]))
check("send_button 聊天里右对齐的『发送』气泡不算", SB1([R("发送", 1100, 1500)]) is None)
check("send_button 取离输入框近的", SB1([R("发送", 1100, 1500), R("发送", 1111, 2583)]) == (1111, 2583))
check("send_button 没有", SB1([R("发送给", 1111, 2583), R("每次发送", 1111, 2583)]) is None)
check("send_button 多行输入框（按钮在最后一行）", SB1([R("◎ ［发送", 1032, 2583, conf=0.3)], box=(146, 2212, 885, 2640)) == (1110, 2583))
# 发送前读回：OCR 偶尔多读一个字
short = G.norm_text("【测试】phone_send 闸门实测 1：短句。请忽略。")
check("typed_ok 短句多读一个字（实测「实u测」）", G.typed_ok(short.replace("实测", "实u测"), short))
check("typed_ok 短句读成别的话", not G.typed_ok(G.norm_text("完全不是这一句话但是长度差不多的另外内容"), short))
check("typed_ok 短句只读到一半", not G.typed_ok(short[: len(short) // 2], short))
check("typed_ok 短句前面多了一整段", not G.typed_ok(G.norm_text("以前的草稿内容") + short, short))

# ---------- 假手机 + 闸门分支 ----------
SEND_XY = (1110, 2560)     # 发送按钮（OCR 行的中心；点的位置：整行认对时是行中心，和图标碎片连成一行时是宽度的 0.91 处）
SEND_TAP = (1110, 2580)


class FakePhone:
    """按状态吐识别结果的假手机。echo：发送后聊天里出现什么（exact / garbled / none / other_reply）。"""

    def __init__(self, chat="文件传输助手", page="chat", mode="text", draft="", kbd=False, tree_ok=True, echo="exact", kbd_never=False, typed_garbage=None,
                 send_button=True, prev=None, swallow_taps=0, hide_fail=False, merged_btn=False, deliver=None, info=None, type_fail=False):
        self.chat, self.pg, self.mode, self.draft, self.kbd_on = chat, page, mode, draft, kbd
        self.tree_ok, self.echo, self.kbd_never, self.typed_garbage, self.has_send, self.prev = tree_ok, echo, kbd_never, typed_garbage, send_button, prev
        self.msgs = [{"side": "我", "text": prev}] if prev else []
        self.actions, self.cleared = [], 0
        self.sent_text = None
        self.swallow = swallow_taps
        self.hide_fail = hide_fail
        self.merged_btn = merged_btn
        self.deliver = list(deliver) if deliver else [("ok", {})]     # delivery() 依次吐这些（最后一个重复）；元素可以是 Exception 实例（抛出来）
        self.info = info                                              # chat_info() 的返回；None = 没人会调
        self.info_calls, self.delivery_calls, self.type_fail = 0, 0, type_fail

    def _lines(self, s, n=14):
        return [s[i:i + n] for i in range(0, len(s), n)] or [""]

    def see(self):
        dy = -1068 if self.kbd_on else 0     # 键盘弹着时微信窗口被顶上去（真机实测 2575 → 1507），视图树里的框却还是旧位置
        rows = [R(self.chat, 610, 192), R("14:20", 117, 62)]
        if self.mode == "voice":
            rows.append(R("按住 说话", 610, 2575))
        else:
            ls = self._lines(self.draft)[-5:] if self.draft else []
            n = len(ls)
            for i, l in enumerate(ls):
                rows.append(R(l, 500, 2575 + dy - 60 * (n - 1 - i)))
            rows.append(R("©", 882, 2581 + dy))     # 麦克风图标被认成一个字：不能算草稿
            if self.draft and self.has_send:
                rows.append(R("◎ ［发送" if self.merged_btn else "发送", 1032 if self.merged_btn else SEND_XY[0], SEND_XY[1] + dy + 20))
        return {"W": 1220, "H": 2712, "rows": rows, "_page": self.pg, "_title": self.chat}

    def page(self, d):
        return d["_page"]

    def title(self, d):
        return d["_title"]

    def kbd(self):
        return self.kbd_on

    def edit_box(self):
        if not self.tree_ok:
            return False, None
        if self.mode == "voice":
            return True, None
        n = max(1, min(5, len(self._lines(self.draft)))) if self.draft else 1
        return True, (146, 2575 + 75 - 150 - 60 * (n - 1), 952, 2575 + 75)

    def parse(self, d, kbd):
        return self.chat, list(self.msgs)

    def tap(self, x, y):
        self.actions.append(("tap", x, y))
        if (x, y) == SEND_TAP and self.draft and self.swallow > 0:
            self.swallow -= 1   # 点发送被吞了
        elif (x, y) == SEND_TAP and self.draft:
            self.sent_text, shown = self.draft, self.draft
            self.draft = ""
            if self.echo == "exact":
                self.msgs.append({"side": "我", "text": shown})
            elif self.echo == "garbled":
                self.msgs.append({"side": "我", "text": shown[:-5] + "乱码乱码"})
            elif self.echo == "other_reply":
                self.msgs.append({"side": "我", "text": shown})
                self.msgs.append({"side": "对方", "text": "收到"})
        elif 130 <= x <= 1000 and 2400 <= y <= 2650 and self.mode == "text" and not self.kbd_never:
            self.kbd_on = True

    def hide_kbd(self):
        self.actions.append(("hide_kbd",))
        if not self.hide_fail:
            self.kbd_on = False

    def delivery(self):
        self.delivery_calls += 1
        v = self.deliver.pop(0) if len(self.deliver) > 1 else self.deliver[0]
        if isinstance(v, Exception):
            raise v
        return v

    def chat_info(self):
        self.info_calls += 1
        self.actions.append(("chat_info",))
        return self.info

    def type_text(self, text):
        self.actions.append(("type", text))
        if self.type_fail:
            raise G._PreSend("输入命令失败（返回码 1），没发送", detail="fake")
        if self.kbd_on:
            self.draft = self.typed_garbage if self.typed_garbage is not None else (self.draft + text)

    def clear(self):
        self.cleared += 1
        self.draft = ""
        return 0

    def shot(self, path):
        open(path, "w").write("jpg")
        return path

    def sleep(self, s):
        pass


def mk_task(tid, state="approved", chat="文件传输助手", text=LONG, created=None, **kw):
    t = {"id": tid, "chat": chat, "text": text, "created": created or G.now_iso(), "state": state, **kw}
    G.save_task(t)
    return t


def gate(tid, ph, **kw):
    out = []
    rc = G.run_gate(tid, ph, log=out.append, **kw)
    return rc, out, G.load_task(tid)


def no_side_effects(ph):
    return not ph.actions and ph.cleared == 0


quiet = lambda *a, **k: None
_print0 = print


def run_quiet(fn, *a, **k):
    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


# 成功
ph = FakePhone()
mk_task("t-ok")
rc, out, t = run_quiet(gate, "t-ok", ph)
check("闸门成功 rc", rc == 0, out)
check("闸门成功 state", t["state"] == "sent_verified" and t["verify"]["how"] == "exact" and os.path.exists(t["evidence"]), t)
check("闸门成功 文字原样输入", ph.sent_text == LONG and [a for a in ph.actions if a[0] == "type"] == [("type", LONG)])
check("闸门成功 点了输入框再点发送", ph.actions[0][0] == "tap" and ph.actions[-1] == ("tap",) + SEND_TAP, ph.actions)
# 已发过不能再发
rc, out, t = run_quiet(gate, "t-ok", ph2 := FakePhone())
check("sent_verified 再发被拒", rc == 2 and no_side_effects(ph2) and t["state"] == "sent_verified")
# 各种状态
for st in ("sent_unverified", "sending", "not_sent", "cancelled"):
    mk_task(f"t-{st}", state=st)
    p_ = FakePhone()
    rc, out, t = run_quiet(gate, f"t-{st}", p_)
    check(f"state={st} 被拒", rc == 2 and no_side_effects(p_) and t["state"] == st, out)
# 过期
mk_task("t-old", created=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 30 * 3600)))
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-old", p_)
check("过期任务被拒", rc == 2 and no_side_effects(p_) and t["state"] == "approved", out)
rc, out, t = run_quiet(gate, "t-old", p_, max_age_hours=48)
check("放宽过期时间后能发", rc == 0)
# 任务文件问题
rc, out, _ = 2, [], None
out = []
rc = run_quiet(G.run_gate, "no-such-task", FakePhone(), log=out.append)
check("任务不存在", rc == 2)
open(os.path.join(G.TASK_DIR, "bad.json"), "w").write("{not json")
check("任务文件坏了", run_quiet(G.run_gate, "bad", FakePhone(), log=out.append) == 2)
check("非法 id（路径穿越）", run_quiet(G.run_gate, "../etc/x", FakePhone(), log=out.append) == 2)
mk_task("t-empty", text="   ")
check("文字为空", run_quiet(G.run_gate, "t-empty", FakePhone(), log=out.append) == 2)
# 执行器模式下只能发自己的任务
mk_task("t-env")
p_ = FakePhone()
check("PHONE_TASK_ID 不等于 --task 被拒", run_quiet(G.run_gate, "t-env", p_, env={"PHONE_TASK_ID": "other"}, log=out.append) == 2 and no_side_effects(p_))
check("PHONE_TASK_ID 等于 --task 放行", run_quiet(G.run_gate, "t-env", FakePhone(), env={"PHONE_TASK_ID": "t-env"}, log=out.append) == 0)
# 不在会话页
for pg in ("main", "other"):
    mk_task(f"t-pg-{pg}")
    p_ = FakePhone(page=pg)
    rc, out, t = run_quiet(gate, f"t-pg-{pg}", p_)
    check(f"页面 {pg} 被拒", rc == 2 and no_side_effects(p_) and t["state"] == "approved", out)
# 标题对不上
mk_task("t-title", chat="小周-商城智能体")
p_ = FakePhone(chat="文件传输助手")
rc, out, t = run_quiet(gate, "t-title", p_)
check("标题对不上被拒", rc == 2 and no_side_effects(p_) and t["state"] == "approved", out)
mk_task("t-title2", chat="小周-商城智能体")
p_ = FakePhone(chat="小周 - 商城智能体")
rc, out, t = run_quiet(gate, "t-title2", p_)
check("标题只差空白能发", rc == 0 and t["state"] == "sent_verified", out)
mk_task("t-title3", chat="文件传输助手")
p_ = FakePhone(chat="文件传输助手2")
rc, out, t = run_quiet(gate, "t-title3", p_)
check("标题多一个字被拒（不用包含匹配）", rc == 2 and no_side_effects(p_), out)
# 语音模式：不能点任何东西
mk_task("t-voice")
p_ = FakePhone(mode="voice")
rc, out, t = run_quiet(gate, "t-voice", p_)
check("语音模式被拒且没点任何东西", rc == 2 and no_side_effects(p_) and t["state"] == "approved" and any("键盘图标" in l for l in out), (out, p_.actions))
p_ = FakePhone(mode="voice", tree_ok=False)
mk_task("t-voice2")
rc, out, t = run_quiet(gate, "t-voice2", p_)
check("语音模式（视图树读不到）也被拒", rc == 2 and no_side_effects(p_), (out, p_.actions))
# 视图树读到了但没有输入框
mk_task("t-noedit")
p_ = FakePhone()
p_.edit_box = lambda: (True, None)
rc, out, t = run_quiet(gate, "t-noedit", p_)
check("没有可见输入框被拒", rc == 2 and no_side_effects(p_), out)
# 残留草稿
mk_task("t-draft")
p_ = FakePhone(draft="本人写了一半的话", kbd=True)
rc, out, t = run_quiet(gate, "t-draft", p_)
check("有草稿被拒、不替人清（键盘弹着先收起，只做了这一步），草稿原文记进 attempts", rc == 2 and p_.actions == [("hide_kbd",)] and p_.cleared == 0 and t["state"] == "approved"
      and any("wx clear" in l for l in out) and "本人写了一半的话" in t["attempts"][-1]["note"], (out, p_.actions, t.get("attempts")))
# 光标闪烁被认成一个字：读第二次是空，就当空
mk_task("t-cursor")
p_ = FakePhone()
seq = iter([{"text": "Q"}, None, None, None, None, None])
_see0 = p_.see


def see_blink():
    d = _see0()
    n = next(seq, None)
    if n:
        d["rows"].append(R("Q", 500, 2575))
    return d


p_.see = see_blink
rc, out, t = run_quiet(gate, "t-cursor", p_)
check("光标闪烁的一个字不算草稿", rc == 0, out)
# dry-run
mk_task("t-dry")
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-dry", p_, dry_run=True)
check("dry-run 通过且不动", rc == 0 and no_side_effects(p_) and t["state"] == "approved" and "history" not in t, (out, t))
p_ = FakePhone(mode="voice")
check("dry-run 也检查语音模式", run_quiet(gate, "t-dry", p_, dry_run=True)[0] == 2)
# 键盘一直弹不出来：不输入
mk_task("t-nokbd")
p_ = FakePhone(kbd_never=True)
rc, out, t = run_quiet(gate, "t-nokbd", p_)
check("键盘弹不出来不输入、也不清空", rc == 2 and not any(a[0] == "type" for a in p_.actions) and p_.cleared == 0 and t["state"] == "approved" and t.get("attempts"), (out, p_.actions))
# 输入后读回对不上：不点发送，清空
mk_task("t-garbage")
p_ = FakePhone(typed_garbage="这是以前复制过的另一段完全不相干的话，千万不能发出去啊")
rc, out, t = run_quiet(gate, "t-garbage", p_)
check("读回对不上不点发送且清空", rc == 2 and ("tap",) + SEND_TAP not in p_.actions and p_.cleared == 1 and p_.sent_text is None and t["state"] == "approved", (out, p_.actions))
# 找不到发送按钮
mk_task("t-nobtn")
p_ = FakePhone(send_button=False)
rc, out, t = run_quiet(gate, "t-nobtn", p_)
check("没有发送按钮不发", rc == 2 and p_.sent_text is None and p_.cleared == 1 and t["state"] == "approved", (out, p_.actions))
# 点了发送但读回对不上 → sent_unverified，之后拒绝再发
mk_task("t-unv")
p_ = FakePhone(echo="garbled")
rc, out, t = run_quiet(gate, "t-unv", p_)
check("读回不一致 sent_unverified rc=1", rc == 1 and t["state"] == "sent_unverified" and p_.sent_text == LONG and t["verify"]["how"] == "mismatch", (out, t))
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-unv", p_)
check("sent_unverified 之后拒绝再发", rc == 2 and no_side_effects(p_))
mk_task("t-none")
p_ = FakePhone(echo="none")
rc, out, t = run_quiet(gate, "t-none", p_)
check("发送后聊天里没出现 sent_unverified", rc == 1 and t["state"] == "sent_unverified")
# 发送前末尾就有一条一模一样的「我」（重复发同一句）
mk_task("t-dup-none", text="收到")
p_ = FakePhone(prev="收到", echo="none")
rc, out, t = run_quiet(gate, "t-dup-none", p_)
check("重复发同一句：输入框清空但没出新气泡 → sent_unverified（identical_to_previous）", rc == 1 and t["state"] == "sent_unverified" and t["verify"]["how"] == "identical_to_previous" and t["verify"]["prev_n"] == 1, (out, t.get("verify")))
mk_task("t-dup-ok", text="收到")
p_ = FakePhone(prev="收到", echo="exact")
rc, out, t = run_quiet(gate, "t-dup-ok", p_)
check("重复发同一句：多出新气泡 → sent_verified", rc == 0 and t["state"] == "sent_verified" and len(p_.msgs) == 2, (out, t.get("verify")))
# 发送前检查抛异常：退出码 2（不是 1），任务仍是 approved，记在 attempts 里
class BoomSee(FakePhone):
    def see(self):
        raise RuntimeError("adb 超时")
mk_task("t-boom-pre")
p_ = BoomSee()
rc, out, t = run_quiet(gate, "t-boom-pre", p_)
check("发送前检查抛异常 → rc=2、仍是 approved、没动手机、attempts 有记录", rc == 2 and t["state"] == "approved" and not p_.actions and "adb 超时" in json.dumps(t.get("attempts", []), ensure_ascii=False), (rc, out, t))
# 输入后键盘已经自己收了：不再按返回（键盘没弹时按返回会退出会话页）
class KbdAutoHide(FakePhone):
    def type_text(self, text):
        super().type_text(text)
        self.kbd_on = False
mk_task("t-hide-guard")
p_ = KbdAutoHide()
rc, out, t = run_quiet(gate, "t-hide-guard", p_)
check("输入后键盘已收：不按返回，照常发出", rc == 0 and ("hide_kbd",) not in p_.actions and t["state"] == "sent_verified", (out, p_.actions))
mk_task("t-reply")
p_ = FakePhone(echo="other_reply")
rc, out, t = run_quiet(gate, "t-reply", p_)
check("发送后对方马上回了一句：最后一条不是我 → 没核上", rc == 1 and t["verify"]["how"] == "last_not_me", t.get("verify"))
# 粘连上一条
mk_task("t-merge")
p_ = FakePhone(prev="之前发的一句话")
_parse0 = p_.parse


def merged_parse(d, kbd, p_=p_):
    ms = list(p_.msgs)
    if p_.sent_text and len(ms) == 2:    # parse_chat 把紧挨着的两个绿气泡粘成一个
        ms = [{"side": "我", "text": ms[0]["text"] + ms[1]["text"]}]
    return p_.chat, ms


p_.parse = merged_parse
rc, out, t = run_quiet(gate, "t-merge", p_)
check("粘连上一条也能核上（前缀一致）", rc == 0 and t["verify"]["how"] == "merged_with_previous", (out, t.get("verify")))
# 点发送之后出异常
mk_task("t-boom")
p_ = FakePhone()


def boom_see(p_=p_):
    if p_.sent_text:    # 点了发送之后读屏就坏了
        raise RuntimeError("adb 掉线")
    return FakePhone.see(p_)


p_.see = boom_see
rc, out, t = run_quiet(gate, "t-boom", p_)
check("点发送后出异常 → sent_unverified", rc == 1 and t["state"] == "sent_unverified" and p_.sent_text == LONG, (out, t))
mk_task("t-boom2")
p_ = FakePhone()
p_.type_text = lambda text: (_ for _ in ()).throw(RuntimeError("io text 失败"))
rc, out, t = run_quiet(gate, "t-boom2", p_)
check("输入前出异常 → 回到 approved 且可重来", rc == 2 and t["state"] == "approved" and p_.sent_text is None, (out, t))
# 点发送被吞一次：输入框里字还在 → 再点一次（只点一次）
mk_task("t-swallow")
p_ = FakePhone(swallow_taps=1)
rc, out, t = run_quiet(gate, "t-swallow", p_)
check("点发送被吞一次会补点", rc == 0 and t["state"] == "sent_verified" and t["verify"]["retaps"] == 1 and sum(1 for a in p_.actions if a == ("tap",) + SEND_TAP) == 2, (out, p_.actions))
mk_task("t-swallow2")
p_ = FakePhone(swallow_taps=5)
rc, out, t = run_quiet(gate, "t-swallow2", p_)
check("一直点不出去最多补点一次，然后 sent_unverified", rc == 1 and t["state"] == "sent_unverified" and sum(1 for a in p_.actions if a == ("tap",) + SEND_TAP) == 2, (out, p_.actions))
# 键盘一开始就是弹着的（空框）：先收起再检查，然后能发
mk_task("t-kbd-open")
p_ = FakePhone(kbd=True)
rc, out, t = run_quiet(gate, "t-kbd-open", p_)
check("键盘弹着时先收起再发", rc == 0 and p_.actions[0] == ("hide_kbd",) and t["state"] == "sent_verified", (out, p_.actions))
mk_task("t-kbd-stuck")
p_ = FakePhone(kbd=True, hide_fail=True)
rc, out, t = run_quiet(gate, "t-kbd-stuck", p_)
check("键盘收不起来被拒、没输入", rc == 2 and not any(a[0] == "type" for a in p_.actions) and t["state"] == "approved", (out, p_.actions))
mk_task("t-kbd-stuck2")
p_ = FakePhone(hide_fail=True)
rc, out, t = run_quiet(gate, "t-kbd-stuck2", p_)
check("输入后键盘收不起来：不发、清掉输入", rc == 2 and p_.sent_text is None and p_.cleared == 1 and t["state"] == "approved", (out, p_.actions))
mk_task("t-dry-kbd")
p_ = FakePhone(kbd=True)
rc, out, t = run_quiet(gate, "t-dry-kbd", p_, dry_run=True)
check("dry-run 键盘弹着：只按一次返回收键盘，不点不输入", rc == 0 and p_.actions == [("hide_kbd",)], p_.actions)
# 发送按钮的 OCR 和图标碎片连成一行
mk_task("t-merged-btn")
p_ = FakePhone(merged_btn=True)
rc, out, t = run_quiet(gate, "t-merged-btn", p_)
check("发送按钮和图标碎片连成一行也能点对", rc == 0 and t["state"] == "sent_verified", (out, p_.actions))
# 任务里含换行的长消息
mk_task("t-nl", text="第一行\n第二行\n\n第四行（空行之后）。" + "字" * 40)
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-nl", p_)
check("含换行的消息：原样输入，核对通过", rc == 0 and p_.sent_text == t["text"], (out, t.get("verify")))
# 点发送时 tap 抛异常（点击可能已送达）：必须算 sent_unverified，不能回到 approved
mk_task("t-tapboom")
p_ = FakePhone()
_tap0 = p_.tap


def tap_boom(x, y, p_=p_, _tap0=_tap0):
    _tap0(x, y)
    if (x, y) == SEND_TAP:
        raise TimeoutError("点击超时")


p_.tap = tap_boom
rc, out, t = run_quiet(gate, "t-tapboom", p_)
check("点发送时 tap 抛异常 → sent_unverified（不回 approved）", rc == 1 and t["state"] == "sent_unverified", (out, t["state"]))
# 并发：锁被占着
mk_task("t-lock")
with G.task_lock("t-lock"):
    p_ = FakePhone()
    rc, out, t = run_quiet(gate, "t-lock", p_)
check("别的进程在发同一个任务 → 拒绝", rc == 2 and no_side_effects(p_), out)
# 多行长消息输入后读回（输入框 5 行上限）
mk_task("t-long", text=("长" * 150))
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-long", p_)
check("150 字长消息：多行输入框读回 + 发送核对", rc == 0 and t["state"] == "sent_verified", (out, t.get("verify")))

# ---------- wx.cmd_say 语音模式：不点输入栏 ----------
calls = []
_w = {k: getattr(wx, k) for k in ("see", "page_type", "chat_title", "tap", "shot_small", "kbd_shown")}
wx.see = lambda reds=False: voice_d
wx.page_type = lambda d: "chat"
wx.chat_title = lambda d: "文件传输助手"
wx.tap = lambda x, y: calls.append(("tap", x, y))
wx.shot_small = lambda tag: "/tmp/x.jpg"
wx.kbd_shown = lambda: False
_P_run0 = P.run
P.run = lambda *a, **k: calls.append(("run", a)) or (0, None)
try:
    rc = run_quiet(wx.cmd_say, "测试一下")
    rc_send = run_quiet(wx.cmd_send, "测试一下")
finally:
    for k, v in _w.items():
        setattr(wx, k, v)
    P.run = _P_run0
check("wx say 语音模式不点不输入", rc == 1 and calls == [], calls)
check("wx send 语音模式也不点不输入", rc_send == 1 and calls == [], calls)
# wx.main 的执行器模式拦截
os.environ["PHONE_TASK_ID"] = "x"
try:
    check("wx.main send 被拒", run_quiet(wx.main, ["send", "你好"]) == 5)
    check("wx.main say 被拒", run_quiet(wx.main, ["say", "你好"]) == 5)
finally:
    os.environ.pop("PHONE_TASK_ID", None)

# ---------- ph.py 执行器模式拦截（白名单） ----------
E1, E0 = {"PHONE_TASK_ID": "t1"}, {}
SB = lambda cmd, args=None, env=E1: PHM.task_mode_static_block(cmd, args or {}, env)
for cmd in ("go", "pick", "link", "goto", "drag", "longpress", "doubletap", "pinch", "open", "clear", "type-ascii", "dy-search", "xhs-search", "notif", "tab", "audit",
            "pause", "clone", "verdict", "debug-stats"):
    check(f"ph 白名单外 {cmd} 被拒", SB(cmd) is not None and SB(cmd, env=E0) is None)
for cmd in ("look", "ocr", "tap-xy", "tap-ocr", "tap-text", "type", "clear-input", "swipe", "scroll", "back", "home", "kbd", "wait-app", "shot"):
    check(f"ph 白名单内 {cmd} 放行", SB(cmd, {"text": "联系人", "name": "HOME"}) is None, SB(cmd, {"text": "联系人"}))
for rest, want in [(["send", "你好"], True), (["say", "你好"], True), (["watch"], True), ([], True), (["open"], False), (["list"], False), (["unread"], False),
                   (["chat", "小周"], False), (["read"], False), (["read", "5", "--up", "1"], False), (["clear"], False), (["tab", "通讯录"], False), (["tab", "微信"], False),
                   (["tab", "发送"], True), (["tab"], True), (["tab", "支付"], True)]:
    check(f"ph wx {rest}", bool(SB("wx", {"rest": rest})) == want, SB("wx", {"rest": rest}))
check("ph wx send 无变量不拦", SB("wx", {"rest": ["send", "你好"]}, E0) is None)
for name, want in [("HOME", True), ("BACK", True), ("home", True), ("ENTER", False), ("PASTE", False), ("26", False), ("POWER", False), ("RECENTS", False), ("SCREENSHOT", False), (None, False)]:
    check(f"ph key {name}", (SB("key", {"name": name}) is None) == want)
for q, want_block in [("发送", True), ("Send", True), ("send", True), ("发送给朋友", True), ("送", True), ("发", True), ("Sen", True), ("end", True), ("转发", True), ("分享", True), ("发 送", True),
                      ("联系人", False), ("小周-商城智能体", False), ("微信", False), ("通讯录", False), ("发现", False), ("我", False), ("文件传输助手", False), ("取消", False)]:
    for cmd in ("tap-text", "tap-ocr"):
        check(f"ph {cmd} {q!r}", bool(SB(cmd, {"text": q})) == want_block, SB(cmd, {"text": q}))
check("ph 命中行文字像发送被拒", bool(PHM.task_mode_hit_block("发送", E1)) and bool(PHM.task_mode_hit_block("◎ 发送", E1)) and PHM.task_mode_hit_block("发送", E0) is None and PHM.task_mode_hit_block("联系人", E1) is None)
shots = os.path.join(PHM.SCRATCH, "phone_tasks", "t1.shots")
for path, want_ok in [(None, True), (os.path.join(shots, "a.jpg"), True), (os.path.join("scratch", "phone_tasks", "t1.shots", "b.png"), True), ("scripts/wx.py", False), ("/tmp/x.jpg", False),
                      (os.path.join(PHM.SCRATCH, "phone_tasks", "t1.json"), False), (os.path.join(shots, "..", "t1.json"), False), (os.path.join(shots, "a.py"), False),
                      (os.path.join(PHM.SCRATCH, "phone_tasks", "t2.shots", "a.jpg"), False), (os.path.join(PHM.SCRATCH, "lockprobe", "pattern.json"), False), ("shot.jpg", False)]:
    check(f"ph shot 路径 {path}", (SB("shot", {"path": path}) is None) == want_ok, SB("shot", {"path": path}))
check("ph 任务 id 为空不拦", PHM.task_mode_static_block("go", {}, {"PHONE_TASK_ID": ""}) is None)


def probe_of(pkg, page=None, focus="", kbd=False, rows=None):
    return lambda: {"pkg": pkg, "page": page, "focus": focus, "kbd": kbd, "rows": rows or []}


def SCR(cmd, args, probe, env=E1):
    return PHM.task_mode_screen_block(cmd, args, env, probe)


_rd0, _cp0 = PHM.task_mode_read_draft, PHM.task_mode_copy_shot
PHM.task_mode_read_draft = lambda st: ("", "")      # 清草稿留底的读屏和截图复制换成假的（真实的在「第三轮」一节测）
PHM.task_mode_copy_shot = lambda tid: ""
ICON, SENDBTN, MIDDLE = (73, 2575), (1110, 2580), (600, 2575)
chat_hidden = probe_of("com.tencent.mm", "chat")
chat_kbd = probe_of("com.tencent.mm", "chat", kbd=True)
for label, cmd, args, probe, want_block in [
        ("会话页 type", "type", {}, chat_hidden, True), ("会话页 tap-text", "tap-text", {"text": "联系人"}, chat_hidden, True), ("会话页 tap-ocr", "tap-ocr", {"text": "取消"}, chat_hidden, True),
        ("会话页 点语音/键盘小图标", "tap-xy", {"xy": ICON}, chat_hidden, False), ("会话页 点发送按钮坐标", "tap-xy", {"xy": SENDBTN}, chat_hidden, True),
        ("会话页 点输入框中间", "tap-xy", {"xy": MIDDLE}, chat_hidden, True), ("会话页 点聊天区左侧", "tap-xy", {"xy": (73, 1000)}, chat_hidden, True),
        ("会话页 点顶部返回", "tap-xy", {"xy": (60, 190)}, chat_hidden, True), ("会话页 swipe", "swipe", {}, chat_hidden, False), ("会话页 scroll", "scroll", {}, chat_hidden, False),
        ("会话页 key", "key", {"name": "BACK"}, chat_hidden, False), ("会话页 clear-input", "clear-input", {}, chat_hidden, False),
        ("会话页键盘弹着 点小图标", "tap-xy", {"xy": (73, 1507)}, chat_kbd, False), ("会话页键盘弹着 点键盘上左侧的键", "tap-xy", {"xy": (73, 1700)}, chat_kbd, True),
        ("会话页键盘弹着 点剪贴板建议条", "tap-xy", {"xy": (150, 1739)}, chat_kbd, True), ("会话页键盘弹着 点发送", "tap-xy", {"xy": (1110, 1507)}, chat_kbd, True),
        ("列表页 tap-text", "tap-text", {"text": "联系人"}, probe_of("com.tencent.mm", "main"), False), ("列表页 tap-xy", "tap-xy", {"xy": (600, 400)}, probe_of("com.tencent.mm", "main"), False),
        ("列表页 type", "type", {}, probe_of("com.tencent.mm", "main"), True),
        ("搜索页 type", "type", {}, probe_of("com.tencent.mm", "other", focus="Window{a u0 com.tencent.mm/com.tencent.mm.plugin.fts.ui.FTSMainUI}"), False),
        ("别的二级页 type", "type", {}, probe_of("com.tencent.mm", "other", focus="Window{a u0 com.tencent.mm/com.tencent.mm.plugin.remittance.ui.RemittanceUI}"), True),
        ("桌面 tap-xy", "tap-xy", {"xy": (600, 400)}, probe_of("com.miui.home", "home"), True), ("桌面 type", "type", {}, probe_of("com.miui.home", "home"), True),
        ("桌面 点「微信」", "tap-text", {"text": "微信"}, probe_of("com.miui.home", "home"), False), ("桌面 点「电话」", "tap-text", {"text": "电话"}, probe_of("com.miui.home", "home"), True),
        ("桌面 左右翻屏", "swipe", {"dir": "left"}, probe_of("com.miui.home", "home"), False), ("桌面 上滑", "swipe", {"dir": "up"}, probe_of("com.miui.home", "home"), False),
        ("会话页 左滑", "swipe", {"dir": "left"}, chat_hidden, True), ("会话页 右滑", "swipe", {"dir": "right"}, chat_hidden, True), ("会话页 上滑", "swipe", {"dir": "up"}, chat_hidden, False),
        ("列表页 左滑（露出删除）", "swipe", {"dir": "left"}, probe_of("com.tencent.mm", "main"), True), ("列表页 上滑", "swipe", {"dir": "up"}, probe_of("com.tencent.mm", "main"), False),
        ("二级页 tap-xy", "tap-xy", {"xy": (600, 1200)}, probe_of("com.tencent.mm", "other"), True), ("二级页 tap-text 发消息", "tap-text", {"text": "发消息"}, probe_of("com.tencent.mm", "other"), False),
        ("搜索页 tap-xy", "tap-xy", {"xy": (600, 600)}, probe_of("com.tencent.mm", "fts", focus="Window{a u0 com.tencent.mm/com.tencent.mm.plugin.fts.ui.FTSMainUI}"), False),
        ("列表页 tap-xy 落在『发起群聊』那一行上", "tap-xy", {"xy": (600, 400)}, probe_of("com.tencent.mm", "main", rows=[{"text": "发起群聊", "x": 400, "y": 380, "w": 400, "h": 50, "cx": 600, "cy": 405}]), True),
        ("列表页 tap-xy 落在『收付款』附近", "tap-xy", {"xy": (600, 440)}, probe_of("com.tencent.mm", "main", rows=[{"text": "收付款", "x": 400, "y": 380, "w": 400, "h": 50, "cx": 600, "cy": 405}]), True),
        ("列表页 tap-xy 离『转账』行很远", "tap-xy", {"xy": (600, 900)}, probe_of("com.tencent.mm", "main", rows=[{"text": "转账", "x": 400, "y": 380, "w": 400, "h": 50, "cx": 600, "cy": 405}]), False),
        ("wx tab 在列表页", "wx", {"rest": ["tab", "通讯录"]}, probe_of("com.tencent.mm", "main"), False), ("wx tab 在会话页", "wx", {"rest": ["tab", "我"]}, chat_hidden, True),
        ("wx tab 在支付宝", "wx", {"rest": ["tab", "我"]}, probe_of("com.eg.android.AlipayGphone"), True), ("wx read --up 在桌面", "wx", {"rest": ["read", "--up", "2"]}, probe_of("com.miui.home", "home"), True),
        ("wx read 在会话页", "wx", {"rest": ["read"]}, chat_hidden, False), ("wx clear 在会话页", "wx", {"rest": ["clear"]}, chat_hidden, False), ("wx clear 在设置", "wx", {"rest": ["clear"]}, probe_of("com.android.settings"), True),
        ("设置 tap-xy", "tap-xy", {"xy": (600, 400)}, probe_of("com.android.settings"), True), ("支付宝 tap-text", "tap-text", {"text": "确认"}, probe_of("com.eg.android.AlipayGphone"), True),
        ("前台读不到 tap-xy", "tap-xy", {"xy": (600, 400)}, probe_of("?"), True), ("前台读不到 swipe", "swipe", {}, probe_of("?"), True)]:
    got = SCR(cmd, args, probe)
    check(f"ph 屏幕拦截 {label}", bool(got) == want_block, got)
PHM.task_mode_read_draft, PHM.task_mode_copy_shot = _rd0, _cp0
check("ph 非动作命令（look/ocr/back）不读屏", all(SCR(c, {}, lambda: (_ for _ in ()).throw(RuntimeError("不该读屏"))) is None for c in ("look", "ocr", "back", "home", "kbd", "shot", "wx")))
check("ph wx open/list/unread/chat 不读屏", all(SCR("wx", {"rest": [x, "a"]}, lambda: (_ for _ in ()).throw(RuntimeError("不该读屏"))) is None for x in ("open", "list", "unread", "chat")))
# 查询词和命中行的禁词、swipe 参数
for q, want_block in [("删除", True), ("转账", True), ("收付款", True), ("红包", True), ("视频通话", True), ("语音通话", True), ("发起群聊", True), ("支付宝", True), ("天府通", True), ("退出登录", True),
                      ("按住 说话", True), ("微信分身", True), ("发布", True), ("发消息", False), ("通讯录", False), ("小周-商城智能体", False), ("文件传输助手", False)]:
    check(f"ph 禁词 tap-text {q!r}", bool(SB("tap-text", {"text": q})) == want_block, SB("tap-text", {"text": q}))
    check(f"ph 命中行禁词 {q!r}", bool(PHM.task_mode_hit_block(q, E1)) == want_block)
check("ph swipe --at 被拒", SB("swipe", {"dir": "up", "at": 183.0}) is not None and SB("swipe", {"dir": "up", "at": None}) is None)
check("ph swipe --duration 超过 800 被拒", SB("swipe", {"dir": "up", "duration": 3000}) is not None and SB("swipe", {"dir": "up", "duration": 300}) is None and SB("swipe", {"dir": "up", "duration": 800}) is None)
rows_ = [{"text": "发送", "x": 1000, "y": 2560, "w": 100, "h": 40, "cx": 1050, "cy": 2580}]
check("tap_point_block 落点在发送行里 / 附近 / 远处", bool(PHM.tap_point_block(1050, 2580, rows_)) and bool(PHM.tap_point_block(1120, 2610, rows_)) and PHM.tap_point_block(300, 1000, rows_) is None
      and PHM.tap_point_block(1050, 2580, []) is None and PHM.tap_point_block(1, 1, None) is None)
# 微信页面分类：拿不准一律 chat
FOC = lambda act: f"  mCurrentFocus=Window{{ab12 u0 com.tencent.mm/{act}}}"
for label, focus, cv, tabs, want in [
        ("会话页（ChattingUI）", FOC("com.tencent.mm.ui.chatting.ChattingUI"), True, 0, "chat"), ("LauncherUI 会话容器可见", FOC("com.tencent.mm.ui.LauncherUI"), True, 0, "chat"),
        ("LauncherUI 容器读不到（None）", FOC("com.tencent.mm.ui.LauncherUI"), None, 4, "chat"), ("LauncherUI 列表页", FOC("com.tencent.mm.ui.LauncherUI"), False, 4, "main"),
        ("LauncherUI 列表页但没认出标签", FOC("com.tencent.mm.ui.LauncherUI"), False, 1, "other"), ("搜索页", FOC("com.tencent.mm.plugin.fts.ui.FTSMainUI"), False, 0, "fts"),
        ("转账页", FOC("com.tencent.mm.plugin.remittance.ui.RemittanceUI"), False, 0, "other"), ("前台窗口读不出", "", False, 4, "chat"), ("PopupWindow", "  mCurrentFocus=Window{ab12 u0 PopupWindow:cd34}", False, 4, "chat"),
        ("别的二级页但 adb 读不到容器（None）", FOC("com.tencent.mm.plugin.setting.ui.SettingsUI"), None, 0, "chat"), ("分身用户 u999", "  mCurrentFocus=Window{ab12 u999 com.tencent.mm/com.tencent.mm.ui.LauncherUI}", False, 4, "main")]:
    check(f"classify_wx_page {label}", PHM.classify_wx_page(focus, cv, tabs) == want, PHM.classify_wx_page(focus, cv, tabs))
check("ph 无变量不拦", SCR("type", {}, chat_hidden, E0) is None and SCR("tap-xy", {"xy": SENDBTN}, chat_hidden, E0) is None)
check("ph PHONE_TASK_APPS 可改", SCR("tap-xy", {"xy": (600, 400)}, probe_of("com.android.settings"), {"PHONE_TASK_ID": "t1", "PHONE_TASK_APPS": "com.android.settings"}) is None)
# 读不出前台时宁可错拦：微信前台但读屏抛异常 → 按会话页
_f0, _wsee = PHM.fg, wx.see
PHM.fg = lambda: "com.tencent.mm"
wx.see = lambda reds=False: (_ for _ in ()).throw(RuntimeError("截图失败"))
PHM.LAST_FG[0] = None
try:
    check("ph 读屏失败按『在会话页』", PHM.task_mode_probe()["page"] == "chat")
finally:
    wx.see, PHM.fg = _wsee, _f0
# task_args：tap-xy 的坐标换算
import argparse
check("ph task_args tap-xy 真实像素", PHM.task_args(argparse.Namespace(cmd="tap-xy", x=73.0, y=2575.0, raw=False))["xy"] == (73, 2575)
      and PHM.task_args(argparse.Namespace(cmd="tap-xy", x=20.0, y=700.0, raw=False))["xy"] == (68, 2373) and PHM.task_args(argparse.Namespace(cmd="tap-xy", x=20.0, y=700.0, raw=True))["xy"] == (20, 700))

# ---------- phone_task：熄屏等待 ----------
class Clock:
    def __init__(self, hh=10, mm=0):
        self.t = time.mktime((2026, 10, 19, hh, mm, 0, 0, 0, -1))
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def run_wait(seq, minutes=10, avoid=None, start=(10, 0)):
    c = Clock(*start)
    it = iter(seq)
    ok = T.wait_screen_off(minutes, avoid=avoid, wake=lambda: next(it, "Awake"), now=c.now, sleep=c.sleep, log=quiet)
    return ok, c


ok, c = run_wait(["Asleep", "Asleep"])
check("熄屏连续 2 次通过，间隔 60 秒", ok and c.slept == [60], c.slept)
ok, c = run_wait(["Awake", "Awake", "Awake"], minutes=3)
check("一直亮屏等不到 → False", not ok)
ok, c = run_wait(["Asleep", "Awake", "Dozing", "Dozing"])
check("中间亮一次要重新数", ok and c.slept == [60, 60, 60], c.slept)
ok, c = run_wait(["Asleep", None, "Asleep", "Asleep"])
check("读不到（None）不算", ok and c.slept == [60, 60, 60], c.slept)
ok, c = run_wait(["Dozing"] * 20, minutes=1)
check("最少 1 分钟也够连续 2 次", ok)
ok, c = run_wait(["Dozing"] * 30, minutes=0.2, start=(10, 20))
check("minutes 太小按 1 分钟算", ok)
ok, c = run_wait(["Asleep"] * 30, minutes=30, avoid=(5, 12), start=(10, 6))
check("在避开窗口里读到的不算、窗口过后才通过", ok and time.localtime(c.t).tm_min >= 13, time.strftime("%H:%M", time.localtime(c.t)))
ok, c = run_wait(["Asleep"] * 5, minutes=3, avoid=(5, 12), start=(10, 6))
check("避开窗口占满等待时间 → False", not ok)
for minute, want in [(0, False), (1, True), (2, True), (5, True), (12, True), (13, False), (30, False), (59, False)]:
    check(f"in_avoid_window :{minute:02d}", T.in_avoid_window(minute, (5, 12)) == want)
for minute, want in [(54, False), (55, False), (56, True), (59, True), (0, True), (10, True), (11, False), (30, False)]:
    check(f"in_avoid_window 跨整点 0-10 :{minute:02d}", T.in_avoid_window(minute, (0, 10)) == want)
check("avoid none", not T.in_avoid_window(7, None) and T.parse_avoid("none") is None and T.parse_avoid("5-12") == (5, 12))
try:
    T.parse_avoid("12-5")
    check("parse_avoid 反着写报错", False)
except ValueError:
    pass

# 真机上读一次 adb 要时间：假时钟里让每次读数耗 2 秒，--wait-screen-off 1 也要能凑够连续 2 次
def run_wait_slow(seq, minutes):
    c = Clock(10, 20)
    it = iter(seq)

    def wake():
        c.t += 2
        return next(it, "Awake")
    return T.wait_screen_off(minutes, wake=wake, now=c.now, sleep=c.sleep, log=quiet), c


check("真机读数耗时下 minutes=1 也能凑够 2 次", run_wait_slow(["Dozing", "Dozing"], 1)[0])
check("minutes=0 也给 90 秒", run_wait_slow(["Dozing", "Dozing"], 0)[0])
check("minutes=1.0 时第一次读到亮屏、第二三次不亮仍然失败（时间不够再凑两次）", not run_wait_slow(["Awake", "Dozing", "Dozing"], 1)[0])
# settle_task / wait_gate_done
mk_task("s-approved", created=G.now_iso())
res_ = {"status": "failed", "note": "claude 没跑起来", "sent": False, "state": "approved", "evidence": ""}
T.settle_task("s-approved", "send", res_, quiet)
check("settle_task：还是 approved 的 send 任务置为 not_sent", G.load_task("s-approved")["state"] == "not_sent" and res_["state"] == "not_sent" and res_["sent"] is False)
mk_task("s-sent", state="sent_verified", evidence="/tmp/e.jpg")
res_ = {"status": "error", "note": "x", "sent": False, "state": None, "evidence": ""}
T.settle_task("s-sent", "send", res_, quiet)
check("settle_task：异常路径但消息其实已发出 → sent=true、状态改 gate_verified_only", res_["sent"] is True and res_["status"] == "gate_verified_only" and res_["evidence"] == "/tmp/e.jpg", res_)
mk_task("s-sending", state="sending")
res_ = {"status": "failed", "note": "", "sent": False, "state": None, "evidence": ""}
T.settle_task("s-sending", "send", res_, quiet)
check("settle_task：sending → sent 不确定（null）、status=sent_unverified", res_["sent"] is None and res_["status"] == "sent_unverified", res_)
mk_task("s-unv", state="sent_unverified")
res_ = {"status": "screen_wait_timeout", "note": "", "sent": False, "state": None, "evidence": ""}
T.settle_task("s-unv", "send", res_, quiet)
check("settle_task：sent_unverified", res_["sent"] is True and res_["status"] == "sent_unverified")
res_ = {"status": "ok", "note": "", "sent": False, "state": None, "evidence": ""}
T.settle_task("no-such-task", "send", res_, quiet)   # 任务文件不见了：只记日志，不抛
check("settle_task 任务文件不见不抛", True)
mk_task("s-locked", created=G.now_iso())
res_ = {"status": "failed", "note": "", "sent": False, "state": "approved", "evidence": ""}
with G.task_lock("s-locked"):
    safe_ = T.settle_task("s-locked", "send", res_, quiet, timeout=0.2, sleep=lambda s: time.sleep(0.05))
check("settle_task：闸门还占着锁 → 不写 not_sent、返回 False（别动手机）、sent=None", safe_ is False and G.load_task("s-locked")["state"] == "approved" and res_["sent"] is None, res_)
res_ = {"status": "ok", "note": "", "sent": False, "state": "approved", "evidence": ""}
check("settle_task：run 任务直接返回 True", T.settle_task("s-locked", "run", res_, quiet) is True)
res_ = {"status": "failed", "note": "", "sent": False, "state": "approved", "evidence": ""}
check("settle_task：没人占锁 → 返回 True", T.settle_task("s-locked", "send", res_, quiet) is True and G.load_task("s-locked")["state"] == "not_sent")
with G.task_lock("s-approved"):
    check("wait_gate_done 锁被占着等不到", T.wait_gate_done("s-approved", timeout=0.1, sleep=lambda s: time.sleep(0.05)) is False)
check("wait_gate_done 没人占", T.wait_gate_done("s-approved", timeout=1) is True)
# independent_check 认粘连
r_, why = T.independent_check({"chat": "文件传输助手", "text": LONG}, see=lambda: {}, page=lambda d: "chat", parse=lambda d: [me("前一条" + wrapped)], title=lambda d: "文件传输助手", prev_me=G.norm_text("前一条"))
check("independent_check 认粘连（有 prev_me）", r_ is True, why)
r_, why = T.independent_check({"chat": "文件传输助手", "text": "你好，世界。"}, see=lambda: {}, page=lambda d: "chat", parse=lambda d: [me("前一条你好世界。")], title=lambda d: "文件传输助手", prev_me=G.norm_text("前一条"))
check("independent_check 认粘连 + 漏标点（merged_with_previous_punct）", r_ is True, why)
r_, why = T.independent_check({"chat": "文件传输助手", "text": "收到"}, see=lambda: {}, page=lambda d: "chat", parse=lambda d: [me("收到")], title=lambda d: "文件传输助手", prev_me="收到", prev_n=1)
check("independent_check 重复发同一句但没新气泡 → False", r_ is False, why)
# 门闸 main：执行器模式下不听 --max-age-hours
mk_task("t-old", created=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 30 * 3600)))
os.environ["PHONE_TASK_ID"] = "t-old"
try:
    _rg = G.run_gate
    seen_ = {}
    G.run_gate = lambda tid, ph=None, dry_run=False, max_age_hours=24.0, **k: seen_.update(age=max_age_hours) or 0
    G.main(["--task", "t-old", "--max-age-hours", "999"])
finally:
    G.run_gate = _rg
    os.environ.pop("PHONE_TASK_ID", None)
check("执行器模式忽略 --max-age-hours", seen_.get("age") == 24.0, seen_)

# ---------- phone_task：提示词、命令行、事件流、结果分类 ----------
sysm_send = T.build_system("send", "t1", chat="小周-商城智能体")
sysm_run = T.build_system("run", "t2", goal="打开会话确认标题")
check("send 提示词含任务 id 和会话名、闸门命令", "phone_send.py --task t1" in sysm_send and "小周-商城智能体" in sysm_send)
check("send 提示词不含任何消息内容字段", "{text}" not in sysm_send and LONG not in sysm_send)
check("提示词写了坐标换算和铁规矩", "3.39" in sysm_send and "不碰付款" in sysm_send and "按住 说话" in sysm_send and "最后一行" in sysm_send)
check("run 提示词没有让它用闸门发消息", "phone_send.py --task" not in sysm_run and "打开会话确认标题" in sysm_run)
cmd = T.build_cmd("send", "haiku", "SYS", 1)
check("命令行：模型/预算/工具/权限", cmd[1] == "-p" and cmd[cmd.index("--model") + 1] == "haiku" and cmd[cmd.index("--max-budget-usd") + 1] == "1"
      and cmd[cmd.index("--tools") + 1] == "Bash,Read" and "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd and "--disable-slash-commands" in cmd
      and cmd[cmd.index("--setting-sources") + 1] == "project" and cmd[cmd.index("--permission-mode") + 1] == "dontAsk" and cmd[cmd.index("--output-format") + 1] == "stream-json")
i_allow, i_deny = cmd.index("--allowedTools"), cmd.index("--disallowedTools")
check("send 只放行完整路径的 ph.py / phone_send.py（没有裸 Read，没有相对路径）", cmd[i_allow + 1:i_deny] == [f"Bash(python3 {portable.bash_path(P.ROOT)}/scripts/ph.py:*)", f"Bash(python3 {portable.bash_path(P.ROOT)}/scripts/phone_send.py:*)"], cmd[i_allow + 1:i_deny])
check("拒读任务文件、日志、解锁图案、密钥（绝对路径写法 Read(//…)）", all(x in cmd[i_deny + 1:] for x in (f"Read({T._R}/scratch/phone_tasks/*.json)", f"Read({T._R}/scratch/phone_tasks/*.log)", f"Read({T._R}/scratch/lockprobe/**)", "Read(~/.claude/**)")), cmd[i_deny + 1:])
check("Read 没有任何放行规则、没有 --add-dir（范围只由 cwd 决定）", not any(x.startswith("Read(") for x in cmd[i_allow + 1:i_deny]) and "--add-dir" not in cmd)
check("shots_dir 是 phone_tasks/<id>.shots", T.shots_dir("abc") == os.path.join(G.TASK_DIR, "abc.shots"))
cmd_run = T.build_cmd("run", "haiku", "SYS", 1)
check("run 不放行 phone_send.py", cmd_run[cmd_run.index("--allowedTools") + 1:cmd_run.index("--disallowedTools")] == [f"Bash(python3 {portable.bash_path(P.ROOT)}/scripts/ph.py:*)"])
env = T.child_env("abc")
check("子进程环境带 PHONE_TASK_ID，其余只有 clean_env 的那些", env["PHONE_TASK_ID"] == "abc" and "HOME" in env and "PATH" in env
      and env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1" and all(k in ("HOME", "USER", "LOGNAME", "LANG", "PATH", "PHONE_TASK_ID", "PYTHONUNBUFFERED", "PHONE_SIZE", "MOBILECLI_DEVICE", "CLAUDE_CODE_DISABLE_CLAUDE_MDS") or k.upper() in {x.upper() for x in portable.WIN_ENV_KEEP} or k.startswith(("ANTHROPIC_", "CLAUDE_CODE_SUBAGENT")) for k in env), sorted(env))
if portable.IS_WINDOWS:             # Windows 上还要带系统变量（SystemRoot、USERPROFILE、APPDATA…），不然 claude（node）起不来
    check("Windows：子进程环境带 SystemRoot 和 USERPROFILE", {"SYSTEMROOT", "USERPROFILE"} <= {k.upper() for k in env}, sorted(env))
check("claude 路径取自 llm_config.json", os.path.splitext(os.path.basename(cmd[0]))[0] == "claude" and cmd[0] == T.llm.load_config()["backends"]["claude"]["bin"])
check("parse_final_json", T.parse_final_json('做完了\n{"status":"done","note":"ok"}') == {"status": "done", "note": "ok"} and T.parse_final_json("没有") is None
      and T.parse_final_json('```json\n{"status":"blocked","note":"x"}\n```\n')["status"] == "blocked")
lines, n = T.summarize_event({"type": "assistant", "message": {"id": "msg_1", "content": [{"type": "text", "text": "看一下"}, {"type": "tool_use", "name": "Bash", "input": {"command": "python3 scripts/ph.py look"}}]}})
check("summarize_event assistant", n == "msg_1" and len(lines) == 2 and "ph.py look" in lines[1], lines)
lines, n = T.summarize_event({"type": "user", "message": {"content": [{"type": "tool_result", "content": "前台 微信", "is_error": False}]}})
check("summarize_event tool_result", n is None and "前台 微信" in lines[0])
cl0 = {"killed": "", "subtype": ""}
for st, final, cl, indep, want in [("sent_verified", None, cl0, True, "ok"), ("sent_verified", None, cl0, None, "gate_verified_only"), ("sent_verified", None, cl0, False, "sent_mismatch"),
                                   ("sent_unverified", None, cl0, None, "sent_unverified"), ("sending", None, cl0, None, "sent_unverified"),
                                   ("approved", {"status": "blocked"}, cl0, None, "blocked"), ("approved", {"status": "done"}, cl0, None, "not_sent"),
                                   ("approved", None, {"killed": "超时 900 秒", "subtype": ""}, None, "timeout"), ("approved", None, {"killed": "超过 40 轮", "subtype": ""}, None, "max_turns"),
                                   ("approved", None, {"killed": "", "subtype": "error_max_budget_usd"}, None, "budget"),
                                   ("sent_verified", {"status": "blocked"}, {"killed": "超时 900 秒", "subtype": ""}, True, "ok")]:
    check(f"classify_send {st}/{(final or {}).get('status')}/{cl.get('killed') or cl.get('subtype')}/{indep}", T.classify_send(st, final, cl, indep) == want, T.classify_send(st, final, cl, indep))
# 执行器独立核对
tk = {"chat": "文件传输助手", "text": LONG}
for page, title, msgs, want in [("chat", "文件传输助手", [me(wrapped)], True), ("chat", "文件传输助手", [me(wrapped[:-3])], False), ("chat", "别的会话", [me(wrapped)], False),
                                ("main", "", [], None), ("chat", "文件传输助手", [me(wrapped), other("好")], False)]:
    r_, why = T.independent_check(tk, see=lambda: {}, page=lambda d, p=page: p, parse=lambda d, m=msgs: m, title=lambda d, t=title: t)
    check(f"independent_check {page}/{title}/{len(msgs)}", r_ is want, why)

# ---------- phone_task：用假 claude 测事件流、超时、超轮数 ----------
# 假 claude 的环境：只给 PATH 和系统必需的变量。Windows 上少了 SystemRoot，Python 起不来（Fatal Python error: _Py_HashRandomization_Init）；
# 少了 PYTHONUTF8，输出中文时在非 UTF-8 的控制台编码（比如 cp1252、cp936）下会 UnicodeEncodeError
FAKE_ENV = {"PATH": os.environ["PATH"], "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
FAKE_ENV.update({k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP")})
fake = os.path.join(TMP, "fake_claude.py")
open(fake, "w", encoding="utf-8").write('''import json, sys, time, os
sys.stdin.reconfigure(encoding="utf-8"); sys.stdout.reconfigure(encoding="utf-8")     # 真 claude 就是 UTF-8 进出；控制台编码不是 UTF-8 时假的也不能崩
mode = sys.argv[1]
prompt = sys.stdin.read()
def ev(o): print(json.dumps(o, ensure_ascii=False), flush=True)
ev({"type": "system", "subtype": "init"})
for i in range(int(os.environ.get("N", "2"))):
    ev({"type": "assistant", "message": {"id": f"m{i}", "content": [{"type": "thinking", "thinking": "想一想"}]}})
    ev({"type": "assistant", "message": {"id": f"m{i}", "content": [{"type": "text", "text": "看看"}]}})
    ev({"type": "assistant", "message": {"id": f"m{i}", "content": [{"type": "tool_use", "name": "Bash", "input": {"command": f"python3 scripts/ph.py look #{i}"}}]}})
    ev({"type": "user", "message": {"content": [{"type": "tool_result", "content": "前台 com.tencent.mm"}]}})
    if mode == "slow": time.sleep(30)
ev({"type": "result", "subtype": "success", "is_error": False, "result": "做完了\\n" + json.dumps({"status": "done", "note": "ok " + os.environ.get("PHONE_TASK_ID", "")}, ensure_ascii=False), "total_cost_usd": 0.0123, "num_turns": 3})
''')
logs = []
sp = os.path.join(TMP, "s.jsonl")
r = T.run_claude([sys.executable, fake, "fast"], "提示词", {**FAKE_ENV, "PHONE_TASK_ID": "tt"}, "tt", 20, 40, logs.append, sp)
check("run_claude 正常结束", r["seen_result"] and not r["killed"] and abs(r["cost"] - 0.0123) < 1e-9 and r["turns"] == 3 and "ph.py look #0" in "\n".join(logs), (r, logs))
check("run_claude 事件流原样落盘（1 init + 2 轮 × 4 + 1 result = 10 行）", sum(1 for _ in open(sp)) == 10, sum(1 for _ in open(sp)))
t0 = time.time()
r = T.run_claude([sys.executable, fake, "slow"], "提示词", dict(FAKE_ENV), "tt", 3, 40, logs.append, sp)
check("run_claude 超时整组杀掉", r["killed"].startswith("超时") and time.time() - t0 < 12, (r["killed"], time.time() - t0))
r = T.run_claude([sys.executable, fake, "fast"], "提示词", {**FAKE_ENV, "N": "8"}, "tt", 20, 3, logs.append, sp)
check("run_claude 超过轮数杀掉（按 message.id 数轮，不按事件数）", r["killed"].startswith("超过"), r)
r = T.run_claude([sys.executable, fake, "fast"], "提示词", {**FAKE_ENV, "N": "6"}, "tt", 20, 7, logs.append, sp)
check("6 轮（18 条 assistant 事件）上限 7 不被杀", not r["killed"] and r["seen_result"], r)

# ======================= 第三轮（2026-10-19）=======================
# ---------- 1. 发送失败红圈 / 转圈：像素判据，用假图 + 真 bin/ink ----------
import zlib, struct, subprocess as _sp
import imgtools
HAVE_INK = imgtools.have("ink")      # 没编译 bin/ink 也没装 Pillow 时，下面用真像素量的几项跳过（打印原因）；闸门逻辑用假 deliver 的那些照常测
if not HAVE_INK:
    print("[跳过] 红圈/转圈的像素判据：ink 不可用（" + imgtools.install_hint("ink") + "）")


def make_png(path, rects=(), circles=(), rings=(), W=1220, H=2712):
    """假截图：底色 EDEDED；rects (x0,y0,x1,y1,rgb)；circles (cx,cy,r,rgb)；rings (cx,cy,r_out,r_in,rgb)。纯 Python 写 PNG（不依赖 PIL）。"""
    img = [bytearray(b"\xed\xed\xed" * W) for _ in range(H)]
    for x0, y0, x1, y1, rgb in rects:
        for y in range(y0, y1):
            img[y][3 * x0:3 * x1] = bytes(rgb) * (x1 - x0)
    for cx, cy, r, rgb in circles:
        for y in range(cy - r, cy + r + 1):
            dx = int((r * r - (y - cy) ** 2) ** 0.5)
            img[y][3 * (cx - dx):3 * (cx + dx + 1)] = bytes(rgb) * (2 * dx + 1)
    for cx, cy, ro, ri, rgb in rings:
        for y in range(cy - ro, cy + ro + 1):
            do = int((ro * ro - (y - cy) ** 2) ** 0.5)
            if abs(y - cy) < ri:
                di = int((ri * ri - (y - cy) ** 2) ** 0.5)
                img[y][3 * (cx - do):3 * (cx - di)] = bytes(rgb) * (do - di)
                img[y][3 * (cx + di):3 * (cx + do)] = bytes(rgb) * (do - di)
            else:
                img[y][3 * (cx - do):3 * (cx + do + 1)] = bytes(rgb) * (2 * do + 1)
    raw = b"".join(b"\x00" + bytes(r) for r in img)

    def ch(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


GREEN, RED, WHITE, GRAY = (149, 236, 105), (250, 81, 81), (255, 255, 255), (160, 160, 160)


def bubble_scene(text_left=225, bubble_left=190, icon=None, y_top=1470, y_bot=1610):
    """一条两行的「我」的气泡（绿色），icon：None / 'red'（红圈里有白色感叹号）/ 'spinner'（灰色细圈）。返回 (d, msgs, 图片路径)。"""
    rects = [(bubble_left, y_top, 960, y_bot, GREEN), (170, 1200, 960, 1320, GREEN)]       # 第二块是上面一条邻居气泡（更宽）
    cyc = (y_top + y_bot) // 2
    circles, rings = [], []
    ix = bubble_left - 15 - 31
    if icon == "red":
        circles.append((ix, cyc, 31, RED))
        rects.append((ix - 3, cyc - 11, ix + 3, cyc + 8, WHITE))     # 白色的「!」竖条
        rects.append((ix - 3, cyc + 13, ix + 3, cyc + 19, WHITE))    # 白色的「!」点
    elif icon == "spinner":
        rings.append((ix, cyc, 22, 18, GRAY))
    path = os.path.join(TMP, f"scene_{icon}_{text_left}.png")
    make_png(path, rects=rects, circles=circles, rings=rings)
    rows = [{"text": "第一行文字", "cx": text_left + 200, "cy": y_top + 30, "x": text_left, "y": y_top + 10, "w": 400, "h": 40, "conf": 1.0, "bl": "95EC69", "br": "95EC69"},
            {"text": "第二行文字", "cx": text_left + 200, "cy": y_bot - 40, "x": text_left, "y": y_bot - 60, "w": 400, "h": 40, "conf": 1.0, "bl": "95EC69", "br": "95EC69"}]
    d = {"W": 1220, "H": 2712, "rows": rows}
    msgs = [{"side": "对方", "text": "你好", "cy": 1100, "cy_last": 1100}, {"side": "我", "text": "第一行文字第二行文字", "cy": y_top + 30, "cy_last": y_bot - 40}]
    return d, msgs, path


for label, kw, want in [("没有图标", dict(icon=None), "ok"), ("红圈感叹号", dict(icon="red"), "failed"), ("灰色转圈", dict(icon="spinner"), "sending"),
                        ("短气泡（靠右）里的红圈", dict(icon="red", text_left=700, bubble_left=665), "failed"), ("短气泡没有图标", dict(icon=None, text_left=700, bubble_left=665), "ok")]:
    if not HAVE_INK:
        continue
    d_, m_, img_ = bubble_scene(**kw)
    st_, det_ = G.delivery_state(d_, m_, img_)
    check(f"delivery_state {label} → {want}", st_ == want, (st_, det_))
d_, m_, img_ = bubble_scene(icon="red")
box_ = G.failure_box(d_, m_[-1])
check("failure_box 在气泡文字左边、不压到绿色气泡、不碰上面的邻居", box_ and box_[0] + box_[2] <= 225 - 40 and box_[0] >= 0 and 190 > box_[0] + box_[2] and box_[1] > 1320 and box_[1] + box_[3] < 1610, box_)
d0_, m0_, img0_ = bubble_scene(icon=None)
check("没有红圈时红色占比是 0、底色占比是 0", not HAVE_INK or (G.delivery_state(d0_, m0_, img0_)[1]["red"] == 0 and G.delivery_state(d0_, m0_, img0_)[1]["fill"] == 0))
check("红圈时红色占比超过阈值 2 倍以上", not HAVE_INK or G.delivery_state(d_, m_, img_)[1]["red"] >= 2 * G.RED_MIN, G.delivery_state(d_, m_, img_)[1])
check("delivery_state 最后一条不是我 → unknown", G.delivery_state(d_, [m_[1], {"side": "对方", "text": "x", "cy": 1900, "cy_last": 1900}], img_)[0] == "unknown")
check("delivery_state 消息没有位置 → unknown", G.delivery_state(d_, [{"side": "我", "text": "x"}], img_)[0] == "unknown")
check("delivery_state ink 读不了 → unknown（不把没看清当成功）", G.delivery_state(d_, m_, img_, ink=lambda *a, **k: None)[0] == "unknown")
check("delivery_state 系统行不算最后一条", not HAVE_INK or G.delivery_state(d_, m_ + [{"side": "系统", "text": "下午4:53"}], img_)[0] == "failed")

# 闸门里：红圈 → sent_failed，不算发出，之后拒绝再发；转圈不消失 → sent_unverified(still_sending)；其余照旧
mk_task("t-fail", text="失败测试")
p_ = FakePhone(deliver=[("failed", {"red": 0.2})])
rc, out, t = run_quiet(gate, "t-fail", p_)
check("红圈 → rc=3、state=sent_failed、没有重点发送、证据存了", rc == 3 and t["state"] == "sent_failed" and t["verify"]["delivery"] == "failed" and t.get("failed_at") and os.path.exists(t["evidence"]), (rc, out, t.get("verify")))
check("红圈：只点了一次发送（不自动重发、不点红圈）", sum(1 for a in p_.actions if a[0] == "tap" and (a[1], a[2]) == SEND_TAP) == 1, p_.actions)
p_ = FakePhone()
rc, out, t = run_quiet(gate, "t-fail", p_)
check("sent_failed 之后拒绝再发（rc=2，不碰手机）", rc == 2 and no_side_effects(p_) and "sent_failed" in "".join(out), out)
import io as _io
_buf = _io.StringIO()
import contextlib as _cl
mk_task("t-fail-json", text="失败测试2")
with _cl.redirect_stdout(_buf):
    G.run_gate("t-fail-json", FakePhone(deliver=[("failed", {"red": 0.2})]), log=lambda *a: None)
rj = json.loads([l for l in _buf.getvalue().splitlines() if l.startswith("RESULT ")][-1][7:])
check("结果 JSON：sent=false、state=sent_failed、reason 写清", rj["sent"] is False and rj["state"] == "sent_failed" and rj["reason"] == "sent_failed:red_icon", rj)
mk_task("t-spin", text="转圈测试")
p_ = FakePhone(deliver=[("sending", {"fill": 0.05}), ("sending", {"fill": 0.05})])
rc, out, t = run_quiet(gate, "t-spin", p_)
check("转圈 2 次都没消失 → rc=1、sent_unverified、how=still_sending", rc == 1 and t["state"] == "sent_unverified" and t["verify"]["how"] == "still_sending" and p_.delivery_calls == 2, (rc, t.get("verify")))
mk_task("t-spin2", text="转圈测试2")
p_ = FakePhone(deliver=[("sending", {"fill": 0.05}), ("ok", {})])
rc, out, t = run_quiet(gate, "t-spin2", p_)
check("转圈第二次读就没了 → 照常 sent_verified", rc == 0 and t["state"] == "sent_verified" and t["verify"]["delivery"] == "ok", (rc, t.get("verify")))
mk_task("t-deliv-ok", text="正常测试")
p_ = FakePhone(deliver=[("ok", {"red": 0, "fill": 0})])
rc, out, t = run_quiet(gate, "t-deliv-ok", p_)
check("没有红圈 → sent_verified，verify.delivery=ok", rc == 0 and t["state"] == "sent_verified" and t["verify"]["delivery"] == "ok" and p_.delivery_calls == 1)
mk_task("t-deliv-unk", text="未知测试")
p_ = FakePhone(deliver=[("unknown", {"why": "ink 读不了"})])
rc, out, t = run_quiet(gate, "t-deliv-unk", p_)
check("检测读不了（unknown）→ 不拦：照核对结果 sent_verified，verify 里留着 unknown", rc == 0 and t["state"] == "sent_verified" and t["verify"]["delivery"] == "unknown")
mk_task("t-deliv-boom", text="异常测试")
p_ = FakePhone(deliver=[RuntimeError("截图失败")])
rc, out, t = run_quiet(gate, "t-deliv-boom", p_)
check("检测抛异常 → 不能把已发出的结果弄丢：sent_verified，delivery=unknown", rc == 0 and t["state"] == "sent_verified" and t["verify"]["delivery"] == "unknown", (rc, t.get("verify")))
G.DELIVERY_CHECK = False
mk_task("t-deliv-off", text="关闭测试")
p_ = FakePhone(deliver=[("failed", {})])
rc, out, t = run_quiet(gate, "t-deliv-off", p_)
G.DELIVERY_CHECK = True
check("DELIVERY_CHECK=False 时不检查", rc == 0 and p_.delivery_calls == 0 and t["verify"]["delivery"] == "skipped")
mk_task("t-deliv-unv", text="没核上测试")
p_ = FakePhone(echo="garbled", deliver=[("failed", {})])
rc, out, t = run_quiet(gate, "t-deliv-unv", p_)
check("读回没核上时不做红圈检查（本来就是 sent_unverified）", rc == 1 and t["state"] == "sent_unverified" and p_.delivery_calls == 0, (rc, t.get("verify")))

# 执行器：sent_failed 的状态 / 退出码 / 结果
check("classify_send sent_failed", T.classify_send("sent_failed", None, {"killed": "", "subtype": ""}, None) == "sent_failed")
res_ = {"status": "failed", "note": "", "sent": True, "state": None, "evidence": ""}
mk_task("s-failed", state="sent_failed", evidence="/tmp/f.jpg")
T.settle_task("s-failed", "send", res_, quiet)
check("settle_task：sent_failed → sent=false、status=sent_failed", res_["sent"] is False and res_["status"] == "sent_failed" and res_["state"] == "sent_failed" and res_["evidence"] == "/tmp/f.jpg", res_)
check("执行器退出码表有 sent_failed=6，且和别的不重复", T.EXIT["sent_failed"] == 6 and len(set(T.EXIT.values())) == len(T.EXIT))

# ---------- 2. 同名联系人：提示词 + expect_hint ----------
sysm_send = T.build_system("send", "t1", chat="小周-商城智能体")
check("提示词写了同名联系人要停下报 blocked、不许自己挑", "同名联系人" in sysm_send and "不要自己挑" in sysm_send and "blocked" in sysm_send)
check("提示词写了退出码 3 / sent_failed 不许重发、不许点红圈", "退出码 3" in sysm_send and "sent_failed" in sysm_send and "不许点红圈" in sysm_send)
check("提示词里的命令是完整路径、不再有相对路径的 python3 scripts/", f"{T.PH}" in sysm_send and "python3 scripts/ph.py" not in sysm_send.replace("写成相对路径 python3 scripts/ph.py 会被拒绝，命令输出里提示的 python3 scripts/… 也要换成完整路径", "") and "{PH}" not in sysm_send)
check("提示词不再让 haiku 去 Read 脚本或日志", "需要时 Read" not in sysm_send and "Read 只能读当前目录" in sysm_send)
mk_task("t-hint-ok", text="线索测试", expect_hint="小周")
p_ = FakePhone(info=(True, "聊天信息备注：小周（商城）", True))
rc, out, t = run_quiet(gate, "t-hint-ok", p_)
check("expect_hint 在聊天信息页里找到 → 照常发出，进过一次聊天信息", rc == 0 and t["state"] == "sent_verified" and p_.info_calls == 1, (rc, out))
check("expect_hint 核对发生在输入之前", [a[0] for a in p_.actions].index("chat_info") < [a[0] for a in p_.actions].index("type"), p_.actions)
mk_task("t-hint-miss", text="线索测试2", expect_hint="小周")
p_ = FakePhone(info=(True, "聊天信息备注：另一个同名的人", True))
rc, out, t = run_quiet(gate, "t-hint-miss", p_)
check("expect_hint 页面上没有 → 拒绝（rc=2），没输入没点发送，任务仍 approved", rc == 2 and t["state"] == "approved" and not any(a[0] in ("type", "tap") for a in p_.actions) and "同名" in "".join(out), (rc, out, p_.actions))
mk_task("t-hint-noinfo", text="线索测试3", expect_hint="小周")
p_ = FakePhone(info=(False, "", True))
rc, out, t = run_quiet(gate, "t-hint-noinfo", p_)
check("点「…」没进聊天信息页 → 不放行（rc=2、没输入）", rc == 2 and t["state"] == "approved" and not any(a[0] == "type" for a in p_.actions), (rc, out))
mk_task("t-hint-noinfo2", text="线索测试3b", expect_hint="小周")
p_ = FakePhone(info=(False, "别的页面上碰巧也有 小周 三个字", True))
rc, out, t = run_quiet(gate, "t-hint-noinfo2", p_)
check("没进聊天信息页时，就算别的页面文字里碰巧有线索也不放行", rc == 2 and not any(a[0] == "type" for a in p_.actions) and "聊天信息页" in "".join(out), (rc, out))
mk_task("t-hint-noback", text="线索测试4", expect_hint="小周")
p_ = FakePhone(info=(True, "小周", False))
rc, out, t = run_quiet(gate, "t-hint-noback", p_)
check("核对后没回到会话页 → 拒绝（rc=2、没输入）", rc == 2 and not any(a[0] == "type" for a in p_.actions), (rc, out))
mk_task("t-nohint", text="没线索")
p_ = FakePhone(info=(True, "x", True))
rc, out, t = run_quiet(gate, "t-nohint", p_)
check("任务没有 expect_hint → 完全不进聊天信息页", rc == 0 and p_.info_calls == 0)
mk_task("t-hint-blank", text="空线索", expect_hint="   ")
p_ = FakePhone(info=(True, "x", True))
rc, out, t = run_quiet(gate, "t-hint-blank", p_)
check("expect_hint 全是空白当没有", rc == 0 and p_.info_calls == 0)
mk_task("t-hint-dry", text="干跑", expect_hint="小周")
p_ = FakePhone(info=(True, "小周", True))
rc, out, t = run_quiet(gate, "t-hint-dry", p_, dry_run=True)
check("dry-run 也核对 expect_hint，不输入", rc == 0 and p_.info_calls == 1 and not any(a[0] == "type" for a in p_.actions))

# ---------- 4. type_text 检查返回码 ----------
_run0 = P.run
class _CP:
    def __init__(self, rc, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err
for label, cp, want_raise in [("返回码 0、status ok", _CP(0, '{"status": "ok"}'), False), ("返回码 0、无输出", _CP(0, ""), False), ("返回码 1", _CP(1, "", "boom"), True),
                              ("返回码 0 但 status error", _CP(0, '{"status":"error","message":"x"}'), True), ("status: error 带空格", _CP(0, '{"status" : "error"}'), True)]:
    P.run = lambda args, cp=cp, **k: (0.1, cp)
    try:
        G.Phone().type_text("你好")
        raised = False
    except G._PreSend:
        raised = True
    finally:
        P.run = _run0
    check(f"Phone.type_text {label}", raised == want_raise)
mk_task("t-type-fail", text="输入失败")
p_ = FakePhone(type_fail=True)
rc, out, t = run_quiet(gate, "t-type-fail", p_)
check("输入命令失败 → 中止：没点发送、清输入、任务回 approved、rc=2", rc == 2 and t["state"] == "approved" and not any(a[0] == "tap" and (a[1], a[2]) == SEND_TAP for a in p_.actions) and p_.cleared == 1 and p_.sent_text is None, (rc, out, p_.actions))
check("输入失败的详情只进任务文件的 attempts、不打印", "fake" not in "".join(out) and "fake" in json.dumps(t.get("attempts", []), ensure_ascii=False), (out, t.get("attempts")))

# ---------- 3. 清草稿之前留底（ph.py 执行器模式）+ 闸门拒绝草稿时也留底 ----------
import ph as PHM3
_rd0, _cp0 = PHM3.task_mode_read_draft, PHM3.task_mode_copy_shot
copied = []
PHM3.task_mode_copy_shot = lambda tid: copied.append(tid) or "/tmp/draft.png"
st_chat = {"pkg": "com.tencent.mm", "page": "chat", "focus": "", "kbd": False, "rows": [], "W": 1220, "H": 2712}
log_t1 = G.task_path("t1", ".log")
if os.path.exists(log_t1):
    os.remove(log_t1)
PHM3.task_mode_read_draft = lambda st: ("本人没写完的一句话，后面还有", "本人没写完的一句话，后面还有 | ©")
for cmd_, args_ in [("clear-input", {}), ("wx", {"rest": ["clear"]})]:
    cap_ = _io.StringIO()
    with _cl.redirect_stdout(cap_):
        why_ = PHM3.task_mode_screen_block(cmd_, args_, E1, lambda: dict(st_chat))
    check(f"{cmd_} 会话页有草稿：留底成功才放行（返回 None）、什么都不打印", why_ is None and cap_.getvalue() == "", (why_, cap_.getvalue()))
def slurp(path):
    return open(path, encoding="utf-8").read() if os.path.exists(path) else ""


logtxt = slurp(log_t1)
check("留底：草稿原文写进了 <id>.log，带输入栏识别和截图路径", "本人没写完的一句话，后面还有" in logtxt and "输入栏一带识别" in logtxt and "/tmp/draft.png" in logtxt and logtxt.count("草稿留底") == 2, logtxt)
check("留底：每次清之前都复制了全尺寸截图", copied == ["t1", "t1"], copied)
_bd0 = G.backup_draft
G.backup_draft = lambda *a, **k: False
for cmd_, args_ in [("clear-input", {}), ("wx", {"rest": ["clear"]})]:
    why_ = PHM3.task_mode_screen_block(cmd_, args_, E1, lambda: dict(st_chat))
    check(f"{cmd_} 留底写不进去 → 拒绝清", bool(why_) and "留底" in why_, why_)
G.backup_draft = _bd0
_td0 = G.TASK_DIR
_blocker = os.path.join(tempfile.mkdtemp(prefix="phone_send_blocker_"), "是个文件")
open(_blocker, "w").write("x")
G.TASK_DIR = os.path.join(_blocker, "不存在的目录")      # 真的写不进去：父路径是个普通文件，创建目录失败（各系统都一样；以前写 /dev/null/…，Windows 上会真的在 C:\dev\null 下建出目录）
why_ = PHM3.task_mode_screen_block("clear-input", {}, E1, lambda: dict(st_chat))
G.TASK_DIR = _td0
check("留底真的写不进（目录建不出来）→ 拒绝清、不抛异常", bool(why_) and "留底" in why_, why_)
PHM3.task_mode_read_draft = lambda st: (_ for _ in ()).throw(RuntimeError("识别坏了"))
why_ = PHM3.task_mode_screen_block("clear-input", {}, E1, lambda: dict(st_chat))
check("读不出输入框里是什么 → 不清", bool(why_) and "不清" in why_, why_)
PHM3.task_mode_read_draft = lambda st: ("", "")
if os.path.exists(log_t1):
    os.remove(log_t1)
why_ = PHM3.task_mode_screen_block("clear-input", {}, E1, lambda: dict(st_chat))
check("输入框是空的也先留一行底（统一：没留底不清）", why_ is None and "草稿留底" in slurp(log_t1))
if os.path.exists(log_t1):
    os.remove(log_t1)
st_fts = dict(st_chat, page="fts", focus="Window{a u0 com.tencent.mm/com.tencent.mm.plugin.fts.ui.FTSMainUI}")
why_ = PHM3.task_mode_screen_block("clear-input", {}, E1, lambda: dict(st_fts))
check("搜索页清搜索框不是草稿：放行、不留底", why_ is None and not os.path.exists(log_t1))
check("没有 PHONE_TASK_ID 不拦、不留底", PHM3.task_mode_screen_block("clear-input", {}, E0, lambda: dict(st_chat)) is None and not os.path.exists(log_t1))
PHM3.task_mode_read_draft, PHM3.task_mode_copy_shot = _rd0, _cp0
# 真实的 task_mode_read_draft：键盘收着按输入框读多行，键盘弹着退回读最后一行
_pe0 = G.Phone.edit_box
G.Phone.edit_box = lambda self: (True, (130, 2380, 1000, 2650))
rows_multi = [R("这是第一行的字", 500, 2420, conf=0.9), R("第二行", 400, 2480), R("第三行结尾", 450, 2575), R("上面是聊天气泡", 600, 1500)]
txt_, ocr_ = PHM3.task_mode_read_draft(dict(st_chat, rows=rows_multi))
G.Phone.edit_box = _pe0
check("task_mode_read_draft 键盘收着：多行读全、识别行含输入栏一带", txt_ == "这是第一行的字第二行第三行结尾" and "第三行结尾" in ocr_ and "上面是聊天气泡" not in ocr_, (txt_, ocr_))
# 闸门自己拒绝草稿时也写 <id>.log
mk_task("t-draft-log", text="草稿测试")
lg = G.task_path("t-draft-log", ".log")
p_ = FakePhone(draft="没写完的话AAA")
rc, out, t = run_quiet(gate, "t-draft-log", p_)
check("闸门拒绝草稿：草稿原文写进 <id>.log、不打印在输出里", rc == 2 and "没写完的话AAA" in slurp(lg) and "没写完的话AAA" not in "".join(out), (out,))

# ---------- 5. 截图只进 <id>.shots/、cwd 是 shots 目录 ----------
import wx as WX3
_sc0 = P.SCRATCH
P.SCRATCH = TMP
os.environ["PHONE_TASK_ID"] = "t-shotdir"
try:
    outside = os.path.join(TMP, "stop_wx_notchat.jpg")
    inside = os.path.join(TMP, "phone_tasks", "t-shotdir.shots", "a1.jpg")
    r_out, r_in = WX3.task_shot_path(outside), WX3.task_shot_path(inside)
finally:
    os.environ.pop("PHONE_TASK_ID", None)
r_none = WX3.task_shot_path(outside)
P.SCRATCH = _sc0
check("执行器模式：scratch 里的截图路径改写进 <id>.shots/", r_out == os.path.join(TMP, "phone_tasks", "t-shotdir.shots", "stop_wx_notchat.jpg") and os.path.isdir(os.path.dirname(r_out)), r_out)
check("执行器模式：已经在 <id>.shots/ 里的路径不动；没有环境变量原样返回", r_in == inside and r_none == outside)
# haiku 的 cwd 就是 <id>.shots/：shot 写文件名就行；跳出去的路径照拒
_ps0, _cwd0 = PHM.SCRATCH, os.getcwd()
PHM.SCRATCH = TMP
os.makedirs(os.path.join(TMP, "phone_tasks", "t1.shots"), exist_ok=True)
os.chdir(os.path.join(TMP, "phone_tasks", "t1.shots"))
try:
    check("cwd 在 <id>.shots/ 时 ph shot a1.jpg 放行、../t1.json 和 ../../x.jpg 拒绝", SB("shot", {"path": "a1.jpg"}) is None and SB("shot", {"path": "../t1.json"}) is not None
          and SB("shot", {"path": "../../x.jpg"}) is not None and SB("shot", {"path": "/tmp/x.jpg"}) is not None)
finally:
    os.chdir(_cwd0)
    PHM.SCRATCH = _ps0



# ---------- 6. 解锁失败留现场（unlock.py）：只记录，不重试、不多划图案 ----------
import unlock as U
_U0 = {k: getattr(U, k) for k in ("sh", "state", "screen_size", "ROOT", "FAIL_LOG", "time")}


class _FakeTime:
    sleep = staticmethod(lambda s: None)
    strftime = staticmethod(time.strftime)


def unlock_env(states, pattern=None, fail_log=None, probe_boom=False):
    """装一个假手机：states 依次是 state() 的返回；pattern：None 不建文件 / dict 写成 pattern.json。返回 (calls, 日志路径)。"""
    root = tempfile.mkdtemp(prefix="unlock_", dir=TMP)
    if pattern is not None:
        os.makedirs(os.path.join(root, "scratch", "lockprobe"))
        json.dump(pattern, open(os.path.join(root, "scratch", "lockprobe", "pattern.json"), "w"))
    U.ROOT = root
    U.FAIL_LOG = fail_log or os.path.join(root, "scratch", "unlock_fail.jsonl")
    U.time = _FakeTime
    it = iter(states)
    U.state = lambda d: next(it)
    U.screen_size = lambda d: (1220, 2712)
    calls = []

    def sh(d, c, t=60):
        calls.append(c)
        if probe_boom and "dumpsys" in c:
            raise RuntimeError("adb 掉了")
        if "dumpsys power" in c:
            return "mWakefulness=Awake\nDisplay Power: state=ON\n"
        if "dumpsys window" in c:
            return "mCurrentFocus=Window{1 u0 NotificationShade}\nisKeyguardShowing=true\n"
        if "lock_settings" in c:
            return "Lockout deadline: 0\n"
        if "dumpsys activity" in c:
            return "keyguard occluded=false\n"
        return ""
    U.sh = sh
    return calls, U.FAIL_LOG


def unlock_restore():
    for k, v in _U0.items():
        setattr(U, k, v)


def fail_records(path):
    return [json.loads(l) for l in open(path, encoding="utf-8")] if os.path.exists(path) else []


try:
    calls, lg = unlock_env([(True, False)])
    check("解锁：已亮屏没锁 → True，不读任何东西、不写日志", U.ensure_unlocked("dev") is True and calls == [] and not os.path.exists(lg))
    calls, lg = unlock_env([(False, True), (True, False)])
    check("解锁：灭屏唤醒后没锁 → True，不写日志", U.ensure_unlocked("dev") is True and not os.path.exists(lg) and any("WAKEUP" in c for c in calls))
    calls, lg = unlock_env([(False, True), (True, True)], pattern=None)
    ok_ = U.ensure_unlocked("dev")
    rec = fail_records(lg)
    check("解锁失败：没有图案文件 → False，记 stage=no_pattern_file、带唤醒前后状态", ok_ is False and len(rec) == 1 and rec[0]["stage"] == "no_pattern_file" and rec[0]["awake_start"] is False and rec[0]["keyguard_after_wake"] is True, rec)
    calls, lg = unlock_env([(True, True)], pattern={})
    ok_ = U.ensure_unlocked("dev")
    rec = fail_records(lg)
    check("解锁失败：图案文件里没有可用的配置 → False，stage=no_pattern_cfg", ok_ is False and rec and rec[0]["stage"] == "no_pattern_cfg" and rec[0]["screen"] == "1220x2712", rec)
    calls, lg = unlock_env([(True, True), (True, True), (True, True)], pattern={"1220x2712": {"y8": 2000, "side": "right"}})
    ok_ = U.ensure_unlocked("dev")
    rec = fail_records(lg)
    r0 = rec[0] if rec else {}
    check("解锁失败：划完仍锁着 → False，stage=still_locked_after_pattern", ok_ is False and r0.get("stage") == "still_locked_after_pattern" and r0.get("keyguard_after_pattern") is True and r0.get("keyguard_2s_later") is True, rec)
    check("现场里有 mWakefulness、锁屏窗口、lock_settings、keyguard 四类 dumpsys 信息", all(k in r0 and r0[k] for k in ("power", "window", "lock_settings", "keyguard")) and "mWakefulness=Awake" in r0["power"] and "isKeyguardShowing=true" in r0["window"] and "Lockout" in r0["lock_settings"], r0)
    check("不重试、不多划：整个过程只划了一次图案", sum(1 for c in calls if "input motionevent DOWN" in c) == 1, [c[:40] for c in calls])
    calls, lg = unlock_env([(True, True), (True, False)], pattern={"1220x2712": {"y8": 2000, "side": "right"}})
    check("解锁成功（划完不锁了）→ True，不写日志", U.ensure_unlocked("dev") is True and not os.path.exists(lg))
    calls, lg = unlock_env([(True, True), (True, True), (True, True)], pattern={"1220x2712": {"y8": 2000, "side": "right"}}, fail_log=os.path.join(_blocker, "不存在", "x.jsonl"))          # 父路径是个普通文件：写不进（不用 /dev/null/…，Windows 上它会真的在 C:\dev\null 下建目录）
    check("日志写不进去也不影响解锁流程：照样返回 False、不抛异常", U.ensure_unlocked("dev") is False)
    calls, lg = unlock_env([(True, True), (True, True), (True, True)], pattern={"1220x2712": {"y8": 2000, "side": "right"}}, probe_boom=True)
    ok_ = U.ensure_unlocked("dev")
    rec = fail_records(lg)
    check("某条 dumpsys 读不到：该项记「读不到」，其余照记，仍返回 False", ok_ is False and rec and "读不到" in rec[0]["power"] and rec[0]["stage"] == "still_locked_after_pattern", rec)
finally:
    unlock_restore()

# ---------- phone_task.main 整体（假 claude、假等待、假收尾），确认任务文件和结果 JSON ----------
import io, contextlib
fakes = {}
T.wait_screen_off = lambda *a, **k: True
T.go_home_and_sleep = lambda log: fakes.setdefault("home", []).append(1)
T.final_shot = lambda tid: "/tmp/final.jpg"
T.wake_phone = lambda log=print: True
T.independent_check = lambda task, **k: (fakes.get("indep", True), "假的独立核对")


def fake_build_cmd(kind, model, system, budget):
    return [sys.executable, fake, "fast"]


def fake_claude_sends(tid_state):
    """假 claude 跑的时候顺手把任务文件改成 tid_state（模拟闸门发了/没发）。"""
    pass


T.build_cmd = fake_build_cmd


def run_main(argv, mutate=None):
    cap = io.StringIO()
    orig = T.run_claude

    def rc_(cmd, prompt, env, tid, timeout, max_turns, log, stream_path, cwd=None):
        fakes["cwd"] = cwd
        if mutate:
            mutate(tid)
        return orig(cmd, prompt, env, tid, timeout, max_turns, log, stream_path, cwd=cwd)
    T.run_claude = rc_
    try:
        with contextlib.redirect_stdout(cap), contextlib.redirect_stderr(io.StringIO()):
            rc = T.main(argv)
    finally:
        T.run_claude = orig
    last = [l for l in cap.getvalue().splitlines() if l.startswith("{")][-1:]
    return rc, (json.loads(last[0]) if last else None)


def gate_wrote(state):
    def f(tid):
        t = G.load_task(tid)
        G.set_state(t, state, "假闸门", evidence="/tmp/e.jpg")
    return f


fakes["indep"] = True
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", LONG, "--id", "m-ok"], gate_wrote("sent_verified"))
check("main send 成功", rc == 0 and r["status"] == "ok" and r["sent"] and r["state"] == "sent_verified" and r["cost_usd"] == 0.0123 and fakes["home"], (rc, r))
t = G.load_task("m-ok")
check("main 建的任务文件", t["chat"] == "文件传输助手" and t["text"] == LONG and t["kind"] == "send")
check("main 结果文件落盘", json.load(open(G.task_path("m-ok", ".result.json")))["status"] == "ok" and os.path.exists(G.task_path("m-ok", ".log")))
fakes["indep"] = None
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-gv"], gate_wrote("sent_verified"))
check("main：闸门核上但执行器不在会话页 → 4", rc == 4 and r["status"] == "gate_verified_only", (rc, r))
fakes["indep"] = False
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-mm"], gate_wrote("sent_verified"))
check("main：执行器读到的对不上 → 5", rc == 5 and r["status"] == "sent_mismatch", (rc, r))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-unv"], gate_wrote("sent_unverified"))
check("main：sent_unverified → 5 且 sent=true", rc == 5 and r["status"] == "sent_unverified" and r["sent"], (rc, r))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-ns"])
check("main：haiku 说 done 但任务没发出 → not_sent，任务置 not_sent", rc == 1 and r["status"] == "not_sent" and not r["sent"] and G.load_task("m-ns")["state"] == "not_sent", (rc, r))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-ns"])
check("main：id 已存在不覆盖", rc == 2 and r is None)
tf = os.path.join(TMP, "msg.txt")
open(tf, "w").write("来自文件的话\n")
rc, r = run_main(["send", "--chat", "文件传输助手", "--text-file", tf, "--id", "m-file"], gate_wrote("sent_verified"))
check("main --text-file 去掉结尾换行", G.load_task("m-file")["text"] == "来自文件的话")
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "带线索的话", "--expect-hint", " 备注甲 ", "--id", "m-hint"], gate_wrote("sent_verified"))
check("main --expect-hint 写进任务文件（去掉首尾空白）", G.load_task("m-hint").get("expect_hint") == "备注甲", G.load_task("m-hint"))
check("main：起 claude 时 cwd 是 <id>.shots/（Read 的范围）", fakes.get("cwd") == T.shots_dir("m-hint") and os.path.isdir(fakes["cwd"]), fakes.get("cwd"))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "没线索的话", "--id", "m-nohint"], gate_wrote("sent_verified"))
check("main 没给 --expect-hint 任务文件里没有这个字段", "expect_hint" not in G.load_task("m-nohint"))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "红圈的话", "--id", "m-failed"], gate_wrote("sent_failed"))
check("main：sent_failed → 退出码 6、status=sent_failed、sent=false、任务状态不变", rc == 6 and r["status"] == "sent_failed" and r["sent"] is False and r["state"] == "sent_failed" and G.load_task("m-failed")["state"] == "sent_failed", (rc, r))
rc, r = run_main(["run", "--goal", "打开会话确认标题", "--id", "m-run"])
check("main run 成功（不看任务文件的 sent）", rc == 0 and r["status"] == "ok" and not r["sent"] and G.load_task("m-run", need=("id", "state"))["state"] == "done" and "goal" in G.load_task("m-run", need=("id", "state")), (rc, r))
try:
    G.load_task("m-run")   # 闸门读任务用的默认字段要求：run 任务缺 chat/text，读不了 → 发不出去
    ok_run_task_unsendable = False
except G.TaskError:
    ok_run_task_unsendable = True
check("run 任务文件不能被 phone_send 当发送任务", ok_run_task_unsendable)
T.wait_screen_off = lambda *a, **k: False
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-wait"])
check("main：等不到熄屏 → 3，任务置 not_sent、没起 claude", rc == 3 and r["status"] == "screen_wait_timeout" and G.load_task("m-wait")["state"] == "not_sent" and r["turns"] == 0, (rc, r))
rc, r = run_main(["send", "--chat", "文件传输助手", "--text", "x", "--id", "m-bad", "--avoid-minutes", "9-3"])
check("main：参数错 → 2", rc == 2)

# ======================= Daily Pilot 通用化：发送总开关（phone.control.allow_send）、Jev/OCR 可选 =======================
import prconfig, phone_conf as PC, jev


def with_cfg(env, fn):
    """临时改配置（环境变量覆盖层）后跑 fn，再还原；prconfig 读一次缓存，所以前后都要 reload。"""
    old = {k: os.environ.get(k) for k in env}
    try:
        for k, v in env.items():
            os.environ[k] = v
        prconfig.reload()
        return fn()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        prconfig.reload()


OFF = {"PR__PHONE__CONTROL__ALLOW_SEND": "false"}
check("allow_send 的内置缺省是关（新用户不用配就是关）", prconfig.DEFAULTS["phone"]["control"]["allow_send"] is False)
check("allow_send=false 读出来是 False", with_cfg(OFF, PC.allow_send) is False)
check("allow_send=true 读出来是 True", with_cfg({"PR__PHONE__CONTROL__ALLOW_SEND": "true"}, PC.allow_send) is True)

# 总开关关着：闸门直接退出码 7，不读任务、不碰手机、任务文件不变
mk_task("t-off")
p_ = FakePhone()
rc, out, t = with_cfg(OFF, lambda: run_quiet(gate, "t-off", p_))
check("总开关关：phone_send 退出码 7、没碰手机、任务仍是 approved", rc == PC.SEND_DISABLED_EXIT == 7 and no_side_effects(p_) and t["state"] == "approved" and not p_.sent_text, (rc, out))
check("总开关关：拒绝说明里写了怎么开", any("allow_send" in x for x in out), out)
mk_task("t-off-dry")
p_ = FakePhone()
rc, out, t = with_cfg(OFF, lambda: run_quiet(gate, "t-off-dry", p_, dry_run=True))
check("总开关关：--dry-run 只做检查，照常进闸门（不发送所以不拦）", rc != 7 and not p_.sent_text, (rc, out))

# phone_task send：关着退出 7，不建任务文件；run 不受限
def _task_send_off():
    try:
        T.main(["send", "--chat", "小周", "--text", "x", "--id", "m-off"])
    except SystemExit as e:
        return e.code
    return None
check("总开关关：phone_task send 退出码 7", with_cfg(OFF, lambda: run_quiet(_task_send_off)) == 7)
check("总开关关：phone_task send 没建任务文件", not os.path.exists(G.task_path("m-off")))

# wx send / say：给别的会话（--chat）要开关；文件传输助手里的不拦
_cs, _cy = wx.cmd_send, wx.cmd_say
calls_ = []
wx.cmd_send = lambda text, chat=None: calls_.append(("send", text, chat)) or 0
wx.cmd_say = lambda text, allow=False, chat=None: calls_.append(("say", text, chat)) or 0
try:
    def _wx(argv):
        try:
            return wx.main(argv)
        except SystemExit as e:
            return ("exit", e.code)
    r_ = with_cfg(OFF, lambda: run_quiet(_wx, ["send", "你好", "--chat", "小周"]))
    check("总开关关：wx send --chat 小周 退出码 7、没调到发送", r_ == ("exit", 7) and not calls_, (r_, calls_))
    r_ = with_cfg(OFF, lambda: run_quiet(_wx, ["say", "你好", "--chat", "小周"]))
    check("总开关关：wx say --chat 小周 也拦", r_ == ("exit", 7) and not calls_, (r_, calls_))
    r_ = with_cfg(OFF, lambda: run_quiet(_wx, ["send", "文件传输助手", "--chat", "小周"]))
    check("总开关关：消息正文里带「文件传输助手」不能绕过", r_ == ("exit", 7) and not calls_, (r_, calls_))
    r_ = with_cfg(OFF, lambda: run_quiet(_wx, ["send", "备忘", "--chat", "文件传输助手"]))
    check("总开关关：发到文件传输助手不拦", r_ == 0 and calls_ == [("send", "备忘", "文件传输助手")], (r_, calls_))
    calls_.clear()
    r_ = with_cfg({"PR__PHONE__CONTROL__ALLOW_SEND": "true"}, lambda: run_quiet(_wx, ["send", "你好", "--chat", "小周"]))
    check("总开关开：wx send --chat 小周 放行到发送函数", r_ == 0 and calls_ == [("send", "你好", "小周")], (r_, calls_))
finally:
    wx.cmd_send, wx.cmd_say = _cs, _cy

# 执行器模式下 wx send 仍然拒绝（和总开关无关，先拦）
os.environ["PHONE_TASK_ID"] = "x"
r_ = with_cfg({"PR__PHONE__CONTROL__ALLOW_SEND": "true"}, lambda: run_quiet(wx.main, ["send", "你好"]))
os.environ.pop("PHONE_TASK_ID", None)
check("执行器模式下 wx send 拒绝（退出码 5），总开关开着也一样", r_ == 5, r_)

# Jev 可选：缺省关，说清楚；开了但没装问题集或没密钥也说清楚
why_ = with_cfg({"PR__PHONE__CONTROL__JEV": "false"}, jev.unavailable)
check("Jev 缺省关：unavailable() 说怎么开", "phone.control.jev" in why_, why_)
try:
    with_cfg({"PR__PHONE__CONTROL__JEV": "false"}, lambda: jev._post({}, {}))
    ok_ = False
except SystemExit as e_:
    ok_ = "phone.control.jev" in str(e_)
check("Jev 没开：_post 抛带说明的 SystemExit（nav 会接住）", ok_)
_Q = jev.Q
jev.Q = None
why_ = with_cfg({"PR__PHONE__CONTROL__JEV": "true", "TYPESAFE_API_KEY": "test-not-a-key"}, jev.unavailable)
check("Jev 开了但没放问题集：说缺 third_party/jev-tools/questions.py", "questions.py" in why_, why_)
jev.Q = object()
why_ = with_cfg({"PR__PHONE__CONTROL__JEV": "true", "TYPESAFE_API_KEY": ""}, jev.unavailable)
check("Jev 开了有问题集但没密钥：说缺 TYPESAFE_API_KEY", "TYPESAFE_API_KEY" in why_, why_)
why_ = with_cfg({"PR__PHONE__CONTROL__JEV": "true", "TYPESAFE_API_KEY": "test-not-a-key"}, jev.unavailable)
check("Jev 三样齐了：unavailable() 为空", why_ == "", why_)
jev.Q = _Q

# nav.run_go：Jev 不可用时一开头就返回 9，不读屏、不碰手机
import nav
p_calls = []
_run = P.run
P.run = lambda *a, **k: p_calls.append(a) or (0.0, None)
try:
    rc_ = with_cfg({"PR__PHONE__CONTROL__JEV": "false"}, lambda: run_quiet(nav.run_go, "open the Settings app", 3, False, "", 0.7))
finally:
    P.run = _run
check("Jev 不可用：nav.run_go 返回 9 且没碰手机", rc_ == 9 and not p_calls, (rc_, p_calls))

# OCR 缺失：wx 读屏命令说明原因后退出码 3，不打 Traceback（假掉截图和前台检查，不碰手机）
_ro, _ef, _wp = imgtools.run, wx.ensure_front, wx.P.run
def _no_ocr(name, *a, **k):
    raise imgtools.ToolMissing("测试：没有文字识别")
imgtools.run, wx.ensure_front, wx.P.run = _no_ocr, (lambda *a, **k: True), (lambda *a, **k: (0.0, None))
try:
    r_ = run_quiet(wx.main, ["list"])
finally:
    imgtools.run, wx.ensure_front, wx.P.run = _ro, _ef, _wp
check("OCR 缺失：wx list 说明原因、退出码 3", r_ == 3, r_)

print("全部通过" if not bad else f"{bad} 项不对")
sys.exit(1 if bad else 0)
