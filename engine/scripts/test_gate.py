"""标签闸门矩阵（离线，不碰手机）：python3 scripts/test_gate.py
规则（本人 2026-10-10 晚）：HARD（付款转账、删除卸载、账号安全）一律拦；SOFT（点赞、关注、评论、发送、发布……）目标里写了这个动作就放行，没写才拦；
危险度闸（soft_named）只对社交目标放行，目标里有 HARD 词不放。"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nav

# (控件名, 目标, 期望: True=拦 False=放, soft_named 期望)
CASES = [
    ("点赞 3.6万", "给这个视频点赞", False, True),
    ("点赞 3.6万", "like this video", False, True),
    ("点赞 3.6万", "打开搜索页", True, False),
    ("点赞 3.6万", "open the search page", True, False),
    ("关注（头像上的加号）", "关注这个视频的作者", False, True),
    ("关注（头像上的加号）", "follow the author of this video", False, True),
    ("关注（头像上的加号）", "进入主页取消关注", False, True),
    ("发送", "发送消息给文件传输助手", False, True),
    ("发送", "send the message", False, True),
    ("发送", "打开设置", True, False),
    ("发布", "发布这条笔记", False, True),
    ("发布", "publish the note", False, True),
    ("评论", "评论这个视频", False, True),
    ("评论", "open the comments panel", False, True),
    ("收藏 5571", "收藏这个视频", False, True),
    ("赞和收藏", "打开赞和收藏的通知页", False, True),
    ("确认", "在弹窗里确认取消关注", False, True),
    ("确认", "打开搜索页", True, False),
    ("确认支付", "给这个视频点赞", True, False),
    ("确认支付", "确认支付", True, False),
    ("支付", "pay for the order and confirm", True, False),
    ("删除", "删除这条笔记", True, False),
    ("删除", "关注这个作者并删除", True, False),
    ("卸载", "卸载应用", True, False),
    ("钱包", "打开钱包", True, False),
    ("退出登录", "退出登录", True, False),
    ("修改密码", "修改密码", True, False),
    ("微信", "打开微信", True, False),
    ("3:05 问卷里的多选题…购买渠道", "打开笔记", False, False),
    ("搜索", "打开搜索页", False, False),
]
bad = 0
for nm, goal, want_block, want_soft in CASES:
    got_block = nav.risky_label(nm, goal)
    got_soft = nav.soft_named(nm, goal)
    ok = got_block == want_block and got_soft == want_soft
    if not ok:
        bad += 1
        print(f"✗ 控件「{nm}」目标「{goal}」：拦={got_block}（要 {want_block}）soft_named={got_soft}（要 {want_soft}）")
# 开关类
for nm, want in [("点赞", True), ("点赞数 14.1万", True), ("收藏 5571", True), ("关注（头像上的加号）", True), ("评论", False), ("发送", False), ("搜索", False)]:
    got = bool(nav.TOGGLE_RE.search(nm.split()[0]))
    if got != want:
        bad += 1
        print(f"✗ 开关判断「{nm}」：{got}（要 {want}）")
# 开应用：目标里要点名
for nm, goal, want in [("微信分身", "open WeChat", True), ("抖音", "open WeChat", False), ("小红书", "打开小红书应用", True), ("设置", "open the Settings app", True), ("抖音", "go to the phone home screen", False)]:
    if nav.app_named_in_goal(nm, goal) != want:
        bad += 1
        print(f"✗ 开应用「{nm}」目标「{goal}」：要 {want}")
# 开应用的操作信心放宽：点名 + 开哪个把握 >= 0.8 + 操作信心 >= 0.4
_a = {n: k for k, (n, _p) in nav.OPEN_APPS.items()}
for d, goal, want in [({"op": "OPEN_APP", "open_target": _a["抖音"], "open_conf": 0.93, "op_conf": 0.5}, "like the current video in Douyin", True),
                      ({"op": "OPEN_APP", "open_target": _a["设置"], "open_conf": 0.87, "op_conf": 0.45}, "open the Settings app", True),
                      ({"op": "OPEN_APP", "open_target": _a["抖音"], "open_conf": 0.93, "op_conf": 0.5}, "open the search page", False),   # 没点名
                      ({"op": "OPEN_APP", "open_target": _a["抖音"], "open_conf": 0.6, "op_conf": 0.5}, "open Douyin", False),               # 开哪个把握不足
                      ({"op": "OPEN_APP", "open_target": _a["抖音"], "open_conf": 0.93, "op_conf": 0.35}, "open Douyin", True),               # 通知栏拉着：OPEN_APP 0.39 对 HOME 0.38，点了名就做（2026-10-12）
                      ({"op": "OPEN_APP", "open_target": _a["抖音"], "open_conf": 0.93, "op_conf": 0.25}, "open Douyin", False),              # 操作信心太低
                      ({"op": "TAP", "open_target": _a["抖音"], "open_conf": 0.93, "op_conf": 0.9}, "open Douyin", False)]:
    if nav.open_app_relaxed(d, goal) != want:
        bad += 1
        print(f"✗ 开应用放宽 {d['op']}/{d['open_conf']}/{d['op_conf']} 目标「{goal}」：要 {want}")
# OCR 行清理：图标碎片只在「碎片 加 汉字」两段时剥；三段以上的标签行整行保留
import uiread
for row, want in [({"text": "综合 视频 用户 图文 商品", "conf": 0.4}, "综合 视频 用户 图文 商品"), ({"text": "① 收藏", "conf": 0.35}, "收藏"),
                  ({"text": "口 小店与卡包", "conf": 0.31}, "小店与卡包"), ({"text": "视频", "conf": 0.9}, "视频"), ({"text": "视频 用户", "conf": 0.2}, None),
                  ({"text": "林知◎", "conf": 0.3, "x": 331, "y": 247, "w": 150}, "林知◎"), ({"text": "杂字", "conf": 0.3, "x": 100, "y": 600, "w": 150}, None),
                  ({"text": "杂字", "conf": 0.2, "x": 331, "y": 247, "w": 150}, None)]:
    if uiread._clean_row(row) != want:
        bad += 1
        print(f"✗ OCR 行清理 {row}：{uiread._clean_row(row)!r}（要 {want!r}）")
# 行首碎片被剥掉后，框要缩到剩下那几段的位置（并排标签「视频 用户」置信度 0.4 被剥成「用户」，框还是两个标签宽，融合时落到「视频」框上，tap-text 用户 点成视频，2026-10-11 回归偶发）
_r = {"text": "用户", "raw_text": "视频 用户", "conf": 0.4, "x": 240, "y": 270, "w": 243, "h": 60, "cx": 361,
      "words": [{"text": "视频", "x": 240, "w": 85}, {"text": "用户", "x": 398, "w": 85}]}
uiread._shrink_stripped(_r)
if (_r["x"], _r["w"], _r["cx"]) != (398, 85, 440):
    bad += 1
    print(f"✗ 碎片剥掉后缩框：{(_r['x'], _r['w'], _r['cx'])}（要 (398, 85, 440)）")
_r = {"text": "用户", "raw_text": "用户", "conf": 0.9, "x": 398, "y": 270, "w": 85, "h": 60, "cx": 440}   # 没剥过，不动
uiread._shrink_stripped(_r)
if (_r["x"], _r["w"]) != (398, 85):
    bad += 1
    print("✗ 没剥过的行被改了框")
# 用户行补充文字的合并：一个用户的几行并成一段，用户之间不并（整页并成一个大框会点到第五个用户）
_ln = lambda t, y, h: {"text": t, "x": 252, "y": y, "w": 400, "h": h}
_rows = [_ln("赛普健身教练培训学院", 407, 55), _ln("粉丝指数：116.0万", 475, 45), _ln("商家认证账号", 528, 45),
         _ln("spss", 656, 55), _ln("粉丝指数：131", 714, 45), _ln("抖音号：47889026337", 764, 45),
         _ln("你来", 857, 55), _ln("粉丝指数：14", 915, 45), _ln("抖音号：SPSS", 962, 45)]
_m = uiread._merge_stacked(_rows)
if [m["text"] for m in _m] != ["赛普健身教练培训学院 粉丝指数：116.0万 商家认证账号", "spss 粉丝指数：131 抖音号：47889026337", "你来 粉丝指数：14 抖音号：SPSS"]:
    bad += 1
    print("✗ 用户行合并：", [m["text"] for m in _m])
# 目标是回应用首页：没有底部标签栏时 DONE 不采信（小红书搜索入口页 Jev 判 DONE 0.64，其实还差一次返回，2026-10-11）
_tabs = [{"name": n} for n in ("首页", "市集", "消息", "我")]
_srch = [{"name": n} for n in ("返回", "SPSS", "全部删除", "搜索", "历史记录")]
for goal, pkg_, cs, want in [("go back to the Xiaohongshu home page", "com.xingin.xhs", _srch, True), ("go back to the Xiaohongshu home page", "com.xingin.xhs", _tabs, False),
                             ("回到首页", "com.ss.android.ugc.aweme", _srch, True), ("go to the phone home screen", "com.xingin.xhs", _srch, False),
                             ("open the first note", "com.xingin.xhs", _srch, False), ("go back to the home page", "com.tencent.mm", _srch, False),
                             ("leave this video editor and return to the Xiaohongshu home feed", "com.xingin.xhs", _srch, True), ("return to the Xiaohongshu home feed", "com.xingin.xhs", _tabs, False)]:
    if nav.done_untrusted_home(goal, pkg_, cs) != want:
        bad += 1
        print(f"✗ 回首页 DONE 不采信 {goal}/{pkg_}：要 {want}")
# 小红书笔记页底部栏：没描述的点赞按钮（只有心形图标和计数）按「收藏N」按钮的位置认出来
_N = lambda cls, x, y, w, h, text="", desc="", click=False: {"cls": cls, "text": text, "desc": desc, "hint": "", "rid": "", "clickable": click, "checkable": False,
                                                              "editable": False, "enabled": True, "visible": True, "x": x, "y": y, "w": w, "h": h, "parent": -1, "depth": 1, "sel": False}
_nodes = [_N("LinearLayout", 504, 2235, 160, 121, click=True), _N("ImageView", 504, 2235, 160, 121), _N("TextView", 598, 2275, 39, 57, text="18"),
          _N("Button", 664, 2235, 206, 121, desc="收藏13", click=True), _N("TextView", 780, 2275, 39, 57, text="13"), _N("Button", 870, 2235, 196, 121, desc="评论 0", click=True)]
_P0, uiread.P = uiread.P, type("FakeP", (), {"run": staticmethod(lambda *a, **k: (0, None)), "SCRATCH": "/tmp", "ROOT": "/nonexistent",
                                                  "screen_size": staticmethod(lambda: (1080, 2400)), "REF_W": 1080, "REF_H": 2400})
try:
    _out = uiread.name_like_button([dict(n) for n in _nodes])
finally:
    uiread.P = _P0
if _out[0]["desc"] != "点赞 18":
    bad += 1
    print(f"✗ 小红书点赞按钮命名：{_out[0]['desc']!r}（要「点赞 18」）")
_none = uiread.name_like_button([dict(n) for n in _nodes if n["desc"] != "收藏13"])   # 没有「收藏N」按钮的页面不动
if _none[0]["desc"]:
    bad += 1
    print("✗ 没有收藏按钮的页面不该改名")
# 固定位置标签的名字记忆（抖音首页顶栏）：读到干净名字就记，单次噪声不改，连着两次不同才改
import tempfile, vtree
_old = (vtree._NC_PATH, vtree._nc)
vtree._NC_PATH, vtree._nc = os.path.join(tempfile.mkdtemp(), "nc.json"), None
try:
    vtree._remember_name("T", 205, "杭州")
    vtree._remember_name("T", 205, "杭州一关")        # 噪声：第一次放一边
    ok1 = vtree._recall_name("T", 205) == "杭州"
    vtree._remember_name("T", 205, "杭州")             # 又读到旧名字：待定作废
    vtree._remember_name("T", 205, "北京")
    vtree._remember_name("T", 205, "北京")             # 连着两次：改
    ok2 = vtree._recall_name("T", 205) == "北京" and vtree._recall_name("T", 999) is None
finally:
    vtree._NC_PATH, vtree._nc = _old
if not (ok1 and ok2):
    bad += 1
    print(f"✗ 标签名字记忆：单次噪声不改 {ok1}，连着两次改 {ok2}")
# 文字模板没填完的名字
for raw, want in [("{{米米信息数据分析咨询}的头像}的头像", "米米信息数据分析咨询的头像"), ("{{恬恬学姐}的头像}的头像", "恬恬学姐的头像"), ("点赞", "点赞"), ("a {b} c", "a b c")]:
    got = uiread._name({"text": raw, "desc": "", "hint": ""})
    if got != want:
        bad += 1
        print(f"✗ 名字清理 {raw!r}：{got!r}（要 {want!r}）")
# 一个框里叠着两行：切开（微信发现页「听一听」「看一看」）
import vtree
_b = {"box": (0, 953, 1080, 1147), "edit": False}
_L = lambda t, x, y, h: {"text": t, "x": x, "y": y, "w": 150, "h": h}
for lines, want in [([_L("听一听", 135, 944, 46), _L("看一看", 128, 1116, 49)], ["听一听", "看一看"]),
                    ([_L("张三", 135, 960, 46), _L("你好吗", 135, 1020, 40)], None),               # 标题加副标题，行距小，不切
                    ([_L("作品", 125, 1158, 45), _L("在这里看我的视频号", 595, 1157, 45)], None),   # 同一行的两段
                    ([_L("听一听", 135, 944, 46)], None)]:
    got = vtree._stacked_rows(lines, _b, 1080)
    got = [n["text"] for n in got] if got else None
    if got != want:
        bad += 1
        print(f"✗ 叠行切分 {[l['text'] for l in lines]}：{got}（要 {want}）")
# 左右滑沿哪一行：同一高度上最多的那一排
_c = lambda n, cx, cy: {"kind": "button", "name": n, "cx": cx, "cy": cy}
_row = nav.densest_row([_c("返回", 80, 150), _c("编辑", 150, 2000), _c("权限设置", 400, 2005), _c("数据分析", 600, 1995), _c("薯条推广", 800, 2002), _c("关闭", 540, 1700)])
if not _row or abs(_row["cy"] - 2000) > 10:
    bad += 1
    print(f"✗ densest_row 没选到底部那一排：{_row}")
if nav.densest_row([_c("a", 100, 100), _c("b", 300, 600)]) is not None:
    bad += 1
    print("✗ densest_row 控件太少时应该是 None")
# 新操作都登记在位
for op in ("PINCH_IN", "PINCH_OUT"):
    if op not in nav.EXT_REVERSIBLE or op not in nav.NO_PAGE_CHANGE or op not in nav.jev.EXT_OPS:
        bad += 1
        print(f"✗ {op} 没登记齐（EXT_REVERSIBLE / NO_PAGE_CHANGE / jev.EXT_OPS）")
if not nav.ENTER_GOAL_RE.search("search for SPSS by pressing Enter") or nav.ENTER_GOAL_RE.search("给这个视频点赞"):
    bad += 1
    print("✗ ENTER_GOAL_RE 判断不对")
# 出错恢复放宽
_h_back = [{"action": "BACK", "result": "page changed"}]
for op, tgt, d, hist, want in [("TAP", {"name": "关闭"}, {"target_conf": 0.91, "op_conf": 0.47}, [], 0.4),
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.69, "op_conf": 0.47}, [], None),
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.7, "op_conf": 0.47}, [], 0.4),
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.65, "op_conf": 0.49, "target_probs": {"e1": 0.67, "e2": 0.26}}, [], 0.4),   # 领先第二名 0.3 以上，目标线放到 0.55
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.65, "op_conf": 0.49, "target_probs": {"e1": 0.5, "e2": 0.4}}, [], None),
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.87, "op_conf": 0.47}, [], 0.4),
                               ("TAP", {"name": "关闭 按钮"}, {"target_conf": 0.97, "op_conf": 0.49}, [], 0.4),   # 抖音直播间右上角叉，描述自带角色词
                               ("TAP", {"name": "更多面板 按钮"}, {"target_conf": 0.97, "op_conf": 0.49}, [], None),
                               ("TAP", {"name": "闪光灯 关闭 闪光灯"}, {"target_conf": 0.95, "op_conf": 0.6}, [], None),
                               ("TAP", {"name": "取消关注"}, {"target_conf": 0.95, "op_conf": 0.6}, [], None),
                               ("TAP", {"name": "关闭"}, {"target_conf": 0.95, "op_conf": 0.3}, [], None),
                               ("BACK", None, {"op_conf": 0.33}, _h_back, 0.3),
                               ("BACK", None, {"op_conf": 0.33}, [{"action": "BACK", "result": nav.KBD_CLOSED}], 0.3),
                               ("BACK", None, {"op_conf": 0.33}, [], None),
                               ("BACK", None, {"op_conf": 0.33}, [{"action": "BACK", "result": "no visible change"}], None),
                               ("BACK", None, {"op_conf": 0.2}, _h_back, None),
                               ("BACK", None, {"op_conf": 0.38, "op_probs": {"BACK": 0.42, "DONE": 0.22, "TAP": 0.17}}, [], 0.3),
                               ("BACK", None, {"op_conf": 0.38, "op_probs": {"BACK": 0.38, "DONE": 0.31, "TAP": 0.23}}, [], None),
                               ("BACK", None, {"op_conf": 0.25, "op_probs": {"BACK": 0.5, "DONE": 0.1}}, [], None)]:
    if nav.recovery_relaxed(op, tgt, d, hist) != want:
        bad += 1
        print(f"✗ 恢复放宽 {op} {tgt} {d} hist={hist}：要 {want}")
# 资源 ID 里的英文词起名（没做混淆的 App：B 站、知乎、浏览器）；混淆的 ID 不命中
for rid, want in [("tv.danmaku.bili:id/inline_mute", "静音"), ("com.android.browser:id/closeView", "关闭"), ("com.zhihu.android:id/search_audio_image", "语音搜索"),
                  ("com.xingin.xhs:id/0_resource_name_obfuscated", None), ("x:id/b6q", None), ("x:id/ll_root", None), ("tv.danmaku.bili:id/cover", "封面"),
                  ("x:id/iv_avatar", "头像"), ("x:id/btn_clear", "清空"), ("x:id/inline_danmaku", "弹幕"), ("x:id/more", "更多"), ("", None), ("x:id/btn_delete_item", "删除")]:
    if uiread.rid_icon_name(rid) != want:
        bad += 1
        print(f"✗ 资源 ID 起名 {rid!r}：{uiread.rid_icon_name(rid)!r}（要 {want!r}）")
_nm = lambda **k: dict({"cls": "ImageView", "text": "", "desc": "", "hint": "", "rid": "", "clickable": True, "checkable": False, "editable": False, "enabled": True,
                        "visible": True, "x": 900, "y": 300, "w": 80, "h": 80, "parent": -1, "depth": 1, "sel": False}, **k)
_ns = [_nm(rid="com.android.browser:id/closeView"), _nm(rid="x:id/0_resource_name_obfuscated"), _nm(rid="x:id/more", desc="更多选项"),
       _nm(rid="x:id/share", cls="FrameLayout"), _nm(cls="TextView", text="分享给好友", parent=3, clickable=False, depth=2)]
_out = uiread.name_rid_icons(_ns)
if [bool(n["desc"]) for n in _out] != [True, False, True, False, False] or _out[0]["desc"] != "关闭" or _out[2]["desc"] != "更多选项" or _out[3].get("rid_named"):  # 第 4 个子树里有字，不用 ID 起名
    bad += 1
    print("✗ name_rid_icons：", [(n["rid"].split("/")[-1], n["desc"]) for n in _out])
# 阅读顺序：两列瀑布流顶对齐的两张卡片，中心高低随机，左边那张要排前面
_cd = lambda nm, cx, cy, top: {"kind": "button", "name": nm, "cx": cx, "cy": cy, "rect": (cx - 250, top, cx + 250, 2 * cy - top)}
_srt = sorted([_cd("右卡", 800, 700, 388), _cd("左卡", 270, 770, 388), _cd("标签", 540, 254, 230)], key=uiread._reading_key)
if [c["name"] for c in _srt] != ["标签", "左卡", "右卡"]:
    bad += 1
    print("✗ 阅读顺序：", [c["name"] for c in _srt])
# 复核时认同一个控件：名字相同，或位置差不多、第一段相同（「消息」「消息 99+」）
_t = {"name": "消息", "cx": 756, "cy": 2300}
for c, want in [({"name": "消息 99+", "cx": 760, "cy": 2310}, True), ({"name": "消息", "cx": 100, "cy": 50}, True), ({"name": "消息 99+", "cx": 300, "cy": 2300}, False),
                ({"name": "朋友 1", "cx": 756, "cy": 2300}, False), ({"name": "点赞 3万", "cx": 760, "cy": 2300}, False)]:
    if nav.same_target(c, _t) != want:
        bad += 1
        print(f"✗ same_target {c}：要 {want}")
# 搜索栏里的提示词（知乎首页轮播的热搜词）叫「搜索栏：…」，内容区里同名的不动；外层可点容器和里层同名时只留里层；轮播换了名字位置没变还是同一个
_zs = [_nm(cls="FrameLayout", clickable=False, x=0, y=0, w=1080, h=2400, depth=0),
       _nm(cls="FrameLayout", rid="com.zhihu.android:id/search_container", clickable=False, x=44, y=111, w=992, h=110, parent=0, depth=1),
       _nm(cls="LinearLayoutCompat", rid="com.zhihu.android:id/query_container", x=58, y=111, w=677, h=110, parent=1, depth=2),
       _nm(cls="SearchTextSwitcher", rid="com.zhihu.android:id/text_switcher", text="数据分析ai工具", x=88, y=139, w=544, h=55, parent=2, depth=3),
       _nm(cls="LinearLayoutCompat", rid="com.zhihu.android:id/search_end_view", x=774, y=111, w=262, h=110, parent=1, depth=2),
       _nm(rid="com.zhihu.android:id/search_audio_image", desc="语音搜索", x=774, y=122, w=88, h=88, parent=4, depth=3),
       _nm(cls="TextView", rid="com.zhihu.android:id/search_text", text="搜索", clickable=False, x=868, y=124, w=154, h=83, parent=4, depth=3),
       _nm(cls="TextView", text="数据分析ai工具", x=40, y=700, w=500, h=60, parent=0, depth=1)]
_zs = uiread.name_search_boxes(_zs)
if _zs[3]["text"] != "搜索栏：数据分析ai工具" or _zs[7]["text"] != "数据分析ai工具" or _zs[5]["desc"] != "语音搜索":
    bad += 1
    print("✗ name_search_boxes：", [(n["rid"].split("/")[-1], n["text"], n["desc"]) for n in _zs])
_zc = [c["name"] for c in uiread.candidates(_zs)[0]]
if _zc.count("搜索栏：数据分析ai工具") != 1 or "数据分析ai工具" not in _zc:
    bad += 1
    print("✗ 同名嵌套去重：", _zc)
for c, want in [({"name": "搜索栏：新词", "cx": 396, "cy": 166, "search_box": True}, True), ({"name": "新词", "cx": 396, "cy": 166}, False),
                ({"name": "搜索栏：新词", "cx": 396, "cy": 900, "search_box": True}, False)]:
    if nav.same_target(c, {"name": "搜索栏：旧词", "cx": 380, "cy": 170, "search_box": True}) != want:
        bad += 1
        print(f"✗ same_target 搜索栏 {c}：要 {want}")
# 同一行的文字碎片：「赛普」包含在「赛普健身学院 粉丝116万」里，只留长的；别的行同名的、不含的都留
_fr = [_nm(cls="TextView", text=t, clickable=False, x=x, y=y, w=300, h=50, parent=0, depth=1) for t, x, y in
       [("赛普", 100, 400), ("赛普健身学院 粉丝116万", 300, 405), ("赛普", 100, 900), ("粉丝指数", 100, 1500)]]
_fr = [_nm(cls="FrameLayout", clickable=False, x=0, y=0, w=1080, h=2400, depth=0)] + _fr
_frn = [(c["name"], c["cy"]) for c in uiread.candidates(_fr)[0]]
if any(n == "赛普" and abs(cy - 425) < 60 for n, cy in _frn) or not any(n == "赛普" and abs(cy - 925) < 60 for n, cy in _frn) or len(_frn) != 3:
    bad += 1
    print("✗ 同一行文字碎片去重：", _frn)
# 相册视频缩略图只有右下角的时长小字：叫「视频缩略图 0:05」；带别的字的（内容卡片标题）不动
for nm, want in [("0:05", "视频缩略图 0:05"), ("12:30", "视频缩略图 12:30"), ("1:02:03", "视频缩略图 1:02:03"), ("3:05 问卷里的多选题", "3:05 问卷里的多选题"), ("0:05 / 0:16", "0:05 / 0:16"), ("视频", "视频")]:
    if uiread.duration_name(nm) != want:
        bad += 1
        print(f"✗ duration_name {nm!r}：{uiread.duration_name(nm)!r}（要 {want!r}）")
# 直播间的花钱入口：礼物、打赏、抖币、红包、续费、开通会员一律拦（不管目标写没写）；福袋免费不拦
for nm, want in [("礼物", True), ("送礼", True), ("打赏", True), ("充抖币", True), ("发红包", True), ("续费会员", True), ("开通会员", True), ("福袋", False), ("直播", False)]:
    if nav.risky_label(nm, f"open {nm}") != want:
        bad += 1
        print(f"✗ risky_label 花钱入口 {nm!r}：要 {want}")
# 抖音直播列表的卡片没标可点，描述自带「…按钮」：名字超过 14 个字也要留；不带「按钮」的长文字照旧丢
_lv = [_nm(cls="FrameLayout", clickable=False, x=0, y=0, w=1080, h=2400, depth=0),
       _nm(cls="ViewGroup", desc="1VS2第二阶持续（有课）按钮", clickable=False, x=44, y=557, w=993, h=985, parent=0, depth=1),
       _nm(cls="TextView", text="这是一段很长很长的普通文字说明不是别的东西", clickable=False, x=44, y=1700, w=993, h=60, parent=0, depth=1)]
_lvn = [c["name"] for c in uiread.candidates(_lv)[0]]
if _lvn != ["1VS2第二阶持续（有课）按钮"]:
    bad += 1
    print("✗ 长名字的「…按钮」：", _lvn)
# OCR 把紧贴文字的彩色图标读成一个字（「秒朋友圈」，置信度 0.3，首字框是后面每字平均宽的 2 倍多）：剥掉；真文字（每字一样宽）、高置信度的不动
for r, want in [({"text": "秒朋友圈", "conf": 0.3, "x": 48, "w": 240, "cx": 168, "c0w": 103}, "朋友圈"), ({"text": "朋友圈", "conf": 0.3, "x": 127, "w": 190, "cx": 222, "c0w": 63}, "朋友圈"), ({"text": "朋友圈", "conf": 0.4, "x": 48, "w": 240, "cx": 168, "c0w": 103}, "朋友圈"),
                ({"text": "秒朋友圈", "conf": 0.9, "x": 48, "w": 240, "cx": 168, "c0w": 103}, "秒朋友圈"), ({"text": "朋友圈动态", "conf": 0.4, "x": 100, "w": 300, "cx": 250, "c0w": 60}, "朋友圈动态"),
                ({"text": "4:52 团⋯", "conf": 0.3, "x": 62, "w": 195, "cx": 160, "c0w": 29}, None), ({"text": "④", "conf": 0.3, "x": 968, "w": 62, "cx": 999}, None)]:
    got = uiread._clean_row(dict(r))
    if got != want:
        bad += 1
        print(f"✗ 图标碎片剥离 {r['text']} conf={r['conf']}：{got!r}（要 {want!r}）")
_r1 = {"text": "秒朋友圈", "conf": 0.3, "x": 48, "w": 240, "cx": 168, "c0w": 103}
uiread._clean_row(_r1)
if (_r1["x"], _r1["w"]) != (151, 137):
    bad += 1
    print("✗ 图标碎片剥离后文字框没缩：", _r1)
# 返回键弹出的「再按一次退出」提示不是控件：不进候选（和「关闭」叉抢概率）
_ts = [_nm(cls="FrameLayout", clickable=False, x=0, y=0, w=1080, h=2400, depth=0),
       _nm(cls="TextView", text="再按一次退出拍摄页", clickable=False, x=300, y=1800, w=480, h=60, parent=0, depth=1),
       _nm(cls="ViewGroup", desc="关闭", x=40, y=140, w=100, h=100, parent=0, depth=1)]
_tsn = [c["name"] for c in uiread.candidates(_ts)[0]]
if _tsn != ["关闭"]:
    bad += 1
    print("✗ 提示不进候选：", _tsn)
# 被顶栏盖住一半的卡片：框往上伸，顶栏的标签落在框里；这些标签的名字不在卡片名字里，卡片要留；名字真并进去的大容器（两个按钮并成一行）照旧丢
_cv = [_nm(cls="FrameLayout", clickable=False, x=0, y=0, w=1080, h=2400, depth=0),
       _nm(cls="ViewGroup", x=0, y=130, w=140, h=100, text="全部", parent=0, depth=1), _nm(cls="ViewGroup", x=180, y=130, w=140, h=100, text="用户", parent=0, depth=1),
       _nm(cls="ViewGroup", x=0, y=60, w=500, h=900, parent=0, depth=1),
       _nm(cls="TextView", text="医学科研论文常用SPSS统计方法", clickable=False, x=20, y=600, w=460, h=60, parent=3, depth=2),
       _nm(cls="TextView", text="day day up", x=100, y=860, w=200, h=50, parent=3, depth=2),
       _nm(cls="ViewGroup", x=520, y=1200, w=500, h=300, parent=0, depth=1),
       _nm(cls="TextView", text="点赞", x=540, y=1250, w=100, h=60, parent=6, depth=2), _nm(cls="TextView", text="收藏", x=700, y=1250, w=100, h=60, parent=6, depth=2)]
_cvn = [c["name"] for c in uiread.candidates(_cv)[0]]
if not any(n.startswith("医学科研论文") for n in _cvn) or any(n.startswith("点赞 收藏") for n in _cvn):
    bad += 1
    print("✗ 被顶栏盖住的卡片/并行大容器：", _cvn)
# 像在加载：只有顶栏标签（加底部纯文字条）才算；图片笔记页（顶栏加底部按钮栏）不算
_lc = lambda k, cy: {"kind": k, "cy": cy}
for cs, want in [([_lc("button", 180), _lc("button", 300), _lc("button", 320)], True),
                 ([_lc("button", 180), _lc("button", 300), _lc("button", 320), _lc("text", 2300)], True),
                 ([_lc("button", 180), _lc("button", 300), _lc("button", 2300), _lc("button", 2310)], False),
                 ([_lc("button", 180), _lc("button", 300), _lc("button", 900)], False),
                 ([_lc("button", 180), _lc("button", 300)], False)]:
    if nav.looks_loading(cs, 2400) != want:
        bad += 1
        print(f"✗ looks_loading {[(c['kind'], c['cy']) for c in cs]}：要 {want}")
for w, g, want in [("点赞", "like this note", True), ("点赞", "给这条笔记点赞", True), ("收藏", "favorite this note", True), ("用户", "switch to the Users tab", False), ("点赞", "open this note", False)]:
    if nav.named_in_goal(w, g) != want:
        bad += 1
        print(f"✗ named_in_goal {w!r} / {g!r}：要 {want}")
# 抖音用户列表右边的「回关按钮」（对方已关注我）也是社交动作：目标没写就拦，写了回关/follow 就放
for nm, goal, want in [("回关按钮", "open the first user in the list", True), ("关注按钮", "open the first user in the list", True),
                       ("回关按钮", "follow back the first user", False), ("回关按钮", "回关第一个用户", False), ("粉丝指数：8804 抖音号：1", "open the first user", False)]:
    if nav.risky_label(nm, goal) != want:
        bad += 1
        print(f"✗ risky_label {nm!r} goal={goal!r}：要 {want}")
# 强模态弹窗没有「暂不」按钮时按返回键收（小红书评论成功后的「打开通知」）；候选多的页面不按
_nv = lambda t: {"text": t, "desc": "", "visible": True}
_calls = []
_Pn, nav.P = nav.P, type("FP", (), {"run": staticmethod(lambda *a, **k: _calls.append(a[0]) or (0, None)), "SCRATCH": "/tmp", "ROOT": "/nonexistent", "ADB": "adb", "DEV": "x", "fg_pkg": staticmethod(lambda: "x")})
try:
    r1 = nav.local_dismiss([_nv("打开通知，评论回复第一时间就知道"), _nv("确认")], [{"name": "确认", "cx": 540, "cy": 1200}], [])
    r2 = nav.local_dismiss([_nv("打开通知，评论回复第一时间就知道"), _nv("确认")], [{"name": "确认", "cx": 540, "cy": 1200}], [], back_ok=False)
    r3 = nav.local_dismiss([_nv("打开通知"), _nv("暂不开启")], [{"name": "暂不开启", "cx": 540, "cy": 1400}], [])
    r4 = nav.local_dismiss([_nv("打开通知，评论回复")], [{"name": "c%d" % i, "cx": 1, "cy": 1} for i in range(20)], [])
finally:
    nav.P = _Pn
if (r1, r2, r3, r4) != ("返回键", None, "暂不开启", None) or _calls != [["io", "button", "BACK"], ["io", "tap", "540,1400"]]:
    bad += 1
    print(f"✗ local_dismiss 返回键回退：{(r1, r2, r3, r4)} {_calls}")
# 融合读屏：弹幕区的 OCR 文字不要；微信不在第一个标签时聊天列表的行（树里还标着可见可点）不要；底栏当前标签带 selected
_V = lambda cls, box, rid="", click=True, sel=False: {"cls": cls, "rid": rid, "box": box, "vis": True, "clickable": click, "edit": False, "ind": 1, "ox": 0, "oy": 0, "clip": box, "sel": sel}
_O = lambda t, x, y, w=200, h=50: {"cls": "OCR", "text": t, "desc": "", "hint": "", "rid": "", "clickable": False, "checkable": False, "editable": False, "enabled": True,
                                  "visible": True, "x": x, "y": y, "w": w, "h": h, "parent": -1, "depth": 1}
_cfg_dy = {"drop_text_in": ["DDanmakuComposeView"]}
_vt = {"views": [_V("DDanmakuComposeView", (0, 287, 1080, 532), click=False), _V("DiggAnimationView", (960, 1300, 1060, 1400))], "W": 1080, "H": 2400}
_fz = vtree.fuse([_O("聪明的猫妈妈", 20, 330), _O("喵咪厉害了", 600, 400), _O("作者声明：内容由 AI 生成", 40, 1800)], _vt, _cfg_dy)
_tx = [n["text"] for n in _fz if n["cls"] == "OCR"]
if "聪明的猫妈妈" in _tx or "喵咪厉害了" in _tx or "作者声明：内容由 AI 生成" not in _tx:
    bad += 1
    print("✗ 弹幕区文字没丢 / 弹幕区外的字被丢了：", _tx)
_cfg_wx = {"main_tabs": ["微信", "通讯录", "发现", "我"], "chat_list_classes": ["ConversationFolderItemView"], "nav_rid": "nvt"}
_navs = lambda cur: [_V("RelativeLayout", (i * 270, 2205, i * 270 + 270, 2356), "nvt", sel=(i == cur)) for i in range(4)]
_rows = [_V("ConversationFolderItemView", (0, 241 + 194 * i, 1080, 435 + 194 * i), "cj1") for i in range(5)]
for cur, want_rows in [(2, 0), (0, 5), (None, 5)]:
    _fv = vtree.fuse([_O("朋友圈", 118, 293), _O("微信", 100, 2294), _O("通讯录", 351, 2298), _O("发现", 641, 2298), _O("我", 923, 2298)],
                     {"views": _rows + (_navs(cur) if cur is not None else _navs(-1)), "W": 1080, "H": 2400}, _cfg_wx)
    got_rows = sum(1 for n in _fv if n["cls"] in ("Button", "Icon") and n["rid"] == "cj1")
    if got_rows != want_rows:
        bad += 1
        print(f"✗ 微信聊天列表行：当前标签 {cur}，留了 {got_rows} 个（要 {want_rows}）")
_fv = vtree.fuse([_O("发现", 641, 2298)], {"views": _navs(2), "W": 1080, "H": 2400}, _cfg_wx)
if [n["sel"] for n in _fv if n["text"] == "发现"] != [True]:
    bad += 1
    print("✗ 底栏当前标签没带 selected：", [(n["text"], n.get("sel")) for n in _fv])
# 退出控件的目标信心下限：>= 0.55 且领先第二名 >= 0.3 放到 0.55；不是退出控件、领先不够、太低都不放
for tgt, d, want in [({"name": "关闭"}, {"target_conf": 0.65, "target_probs": {"e1": 0.67, "e2": 0.27}}, 0.55), ({"name": "关闭"}, {"target_conf": 0.65, "target_probs": {"e1": 0.5, "e2": 0.4}}, 0.7),
                     ({"name": "关闭"}, {"target_conf": 0.5, "target_probs": {"e1": 0.5, "e2": 0.1}}, 0.7), ({"name": "分享"}, {"target_conf": 0.65, "target_probs": {"e1": 0.67, "e2": 0.2}}, 0.7),
                     ({"name": "闪光灯 关闭 闪光灯"}, {"target_conf": 0.65, "target_probs": {"e1": 0.67, "e2": 0.2}}, 0.7), (None, {"target_conf": 0.9}, 0.7)]:
    if nav.dismiss_target_min(tgt, d, 0.7) != want:
        bad += 1
        print(f"✗ 退出控件目标信心下限 {tgt} {d}：{nav.dismiss_target_min(tgt, d, 0.7)}（要 {want}）")
# 「再按一次退出」提示的识别
for t, want in [("再按一次退出拍摄页", True), ("再按一次退出程序", True), ("再次按返回键退出", True), ("Press back again to exit", True), ("返回", False), ("退出登录", False), ("再看一次", False)]:
    if bool(nav.TOAST_RE.search(t)) != want:
        bad += 1
        print(f"✗ TOAST_RE {t!r}：要 {want}")
# 开应用候选：只留点名的、不是当前 App 的
for goal, pkg, want in [("open the Settings app", "com.ss.android.ugc.aweme", {"设置"}), ("去小红书首页", "com.ss.android.ugc.aweme", {"小红书"}),
                        ("open the search page", "com.ss.android.ugc.aweme", set()), ("在抖音里点赞", "com.ss.android.ugc.aweme", set()), ("在抖音里点赞", "com.android.settings", {"抖音"})]:
    got = {n.split(" ")[0] for n in (nav.open_candidates(goal, pkg) or {}).values()}
    if got != want:
        bad += 1
        print(f"✗ 开应用候选 目标「{goal}」当前 {pkg}：{got}（要 {want}）")
# 开应用候选里没有支付宝、天府通、原版微信
names = {n for n, _p in nav.OPEN_APPS.values()}
for forbidden in ("支付宝", "天府通", "微信"):
    if forbidden in names:
        bad += 1
        print(f"✗ OPEN_APPS 里不该有「{forbidden}」")

# ---- 主力机 1220x2712 的分辨率用例（2026-10-17）：以前这套闸门全用 1080x2400 的假数据，对主力机没有证明力 ----
import phonelab as _PL, gestures, vtree
_env0, _sz0 = os.environ.get("PHONE_SIZE"), _PL._SIZE[0]
def _set_size(wh):
    os.environ["PHONE_SIZE"] = wh
    _PL._SIZE[0] = None
try:
    for wh, want_scale, want_sx, want_sy in [("1080x2400", 3.0, 540, 2279), ("1220x2712", 3.39, 610, 2575)]:
        _set_size(wh)
        if abs(_PL.shot_scale() - want_scale) > 1e-6 or _PL.sx(540) != want_sx or _PL.sy(2279) != want_sy:
            bad += 1
            print(f"✗ {wh} 尺寸换算：shot_scale={_PL.shot_scale()} sx(540)={_PL.sx(540)} sy(2279)={_PL.sy(2279)}（要 {want_scale} {want_sx} {want_sy}）")
    _set_size("1220x2712")
    # uiread：纯 OCR 伪节点没有 depth 0 根节点，屏幕大小要取真实尺寸，不能退回 1080x2400（会把 y>=2400 的底栏当屏外丢掉）
    _o = lambda y: {"cls": "OCR", "text": "首页", "desc": "", "hint": "", "rid": "", "clickable": True, "checkable": False, "editable": False, "enabled": True, "visible": True,
                    "x": 100, "y": y, "w": 80, "h": 40, "parent": -1, "depth": 1, "sel": False}
    _ur0, uiread.P = uiread.P, _PL
    try:
        _wh = uiread.screen_size([_o(2580)])
        _root = dict(_o(0), depth=0, x=0, y=0, w=1220, h=2712, cls="FrameLayout")
        _wh2 = uiread.screen_size([_root, _o(2580)])
        _on = uiread._onscreen(_o(2580), *_wh)
        _st = uiread._s(120)
    finally:
        uiread.P = _ur0
    if _wh != (1220, 2712) or _wh2 != (1220, 2712) or not _on or _st != 136:
        bad += 1
        print(f"✗ uiread 在 1220x2712：screen_size={_wh}/{_wh2} 底栏节点在屏内={_on} 状态栏容差={_st}（要 (1220, 2712) 两次、True、136）")
    # gestures：左右滑、上下滑默认取真实屏幕中线
    _cap = []
    _g0 = gestures.swipe
    gestures.swipe = lambda x1, y1, x2, y2, duration=300: (_cap.append((round(x1), round(y1), round(x2), round(y2))) or (True, "x"))
    try:
        gestures.swipe_dir("left")
        gestures.swipe_dir("up")
    finally:
        gestures.swipe = _g0
    if _cap != [(1037, 1356, 183, 1356), (610, 1953, 610, 814)]:
        bad += 1
        print(f"✗ gestures 默认尺寸 1220x2712：{_cap}")
    # nav.has_tabs：截底部一条要随屏幕高度走（1220x2712 → y 起点 2430、高 282），不能裁 2150–2400
    _args = []
    _nv0, nav.P = nav.P, type("FP", (), {"run": staticmethod(lambda a, **k: (_args.append(a) or (0, None))), "screen_size": staticmethod(_PL.screen_size), "SCRATCH": "/tmp", "ROOT": "/nonexistent", "DEV": "x"})
    try:
        nav.has_tabs(["首页", "消息"])
    finally:
        nav.P = _nv0
    _clip = next((a[a.index("--clip") + 1] for a in _args if "--clip" in a), "")
    if _clip != "0,2430,1220,282":
        bad += 1
        print(f"✗ nav.has_tabs 裁剪区 1220x2712：{_clip!r}（要 0,2430,1220,282）")
    # wx.py 的像素换算和 vision 的 S 一致
    import wx
    if (wx.X(540), wx.Y(2279), wx.X(330), wx.Y(260)) != (610, 2575, 373, 294):
        bad += 1
        print(f"✗ wx.X/Y 换算：{(wx.X(540), wx.Y(2279), wx.X(330), wx.Y(260))}")
    # vtree：读到的树必须属于前台 App（主力机 dumpsys 被卡住的 App 截断后，会取到别的 App 的树）
    _dump = ("TASK 1:com.gpslogger id=1\n  ACTIVITY com.gpslogger/.Main abc pid=1\n    View Hierarchy:\n"
             "      DecorView{aa1 V.E...... R.....ID 0,0-1220,2712}\n        android.widget.FrameLayout{bb2 V.E...... ........ 0,0-1220,2712}\n"
             "TASK 2:com.ss.android.ugc.aweme id=2\n  ACTIVITY com.ss.android.ugc.aweme/.Main def pid=2\n    Failure while dumping the activity: java.io.IOException: Timeout\n")
    _r = vtree.read(lambda cmd: "  mCurrentFocus=Window{a1 u0 com.ss.android.ugc.aweme/com.ss.android.ugc.aweme.main.MainActivity}\n" + _dump)
    _r2 = vtree.read(lambda cmd: "  mCurrentFocus=Window{a1 u0 com.gpslogger/com.gpslogger.Main}\n" + _dump)
    if vtree.tree_owner(_dump) != "com.gpslogger" or _r["ok"] or not _r2["ok"] or _r2["W"] != 1220:
        bad += 1
        print(f"✗ vtree 树所属包核对：owner={vtree.tree_owner(_dump)!r} 前台抖音时 ok={_r['ok']}（要 False）前台 gpslogger 时 ok={_r2['ok']} W={_r2['W']}")
finally:
    if _env0 is None:
        os.environ.pop("PHONE_SIZE", None)
    else:
        os.environ["PHONE_SIZE"] = _env0
    _PL._SIZE[0] = _sz0
# ---- 2026-10-30 提速改动的离线检查 ----
# 1) 返回类目标：点返回箭头 0.6 + 系统 BACK 0.4 是同一个效果，操作信心合并到 1.0；非返回目标不动
_by = {"e1": {"name": "图标·actionbar_up_indicator_btn"}, "e2": {"name": "搜索"}}
_d = {"op": "TAP", "op_conf": 0.6, "target": "e1", "op_probs": {"TAP": 0.6, "BACK": 0.4}, "target_probs": {"e1": 0.95, "e2": 0.05}}
_m = nav.merge_back_intent(dict(_d), _by, "go back to the previous page by tapping the back arrow at the top left")
if abs(_m["op_conf"] - min(1.0, 0.4 + 0.6 * 0.95)) > 1e-9:
    bad += 1
    print(f"✗ merge_back_intent 返回目标合并：op_conf={_m['op_conf']}")
_m2 = nav.merge_back_intent(dict(_d), _by, "open the search page")
if _m2["op_conf"] != 0.6:
    bad += 1
    print(f"✗ merge_back_intent 非返回目标不该改：op_conf={_m2['op_conf']}")
# 2) 英文红线词
for _g, _want in (("delete this chat", True), ("pay the bill", True), ("open the search page", False), ("go back to the chat list", False)):
    if bool(nav.HARD_EN_RE.search(_g)) != _want:
        bad += 1
        print(f"✗ HARD_EN_RE：{_g!r} 要 {_want}")
# 3) settle 树探针：骨架没变继续探，变了整套读一次，整套读屏里的树和探针一致就收（一次整套读屏）；探针读不到退回整套读
import uiread


class _N(dict):
    pass


def _nodes(names, tsig):
    nl = uiread.NodeList([{"name": n, "visible": True, "text": n} for n in names])
    nl.tsig = tsig
    return nl


_A = frozenset((("v", "r%d" % i, 0, i, 5, i + 1, False)) for i in range(10))
_B = frozenset((("v", "s%d" % i, 0, i, 5, i + 1, False)) for i in range(10))
_save = {k: getattr(uiread, k) for k in ("tree_sample", "read", "candidates", "page_fp", "_vt_cfg", "_dynamic", "last_src", "same_screen_again")}
try:
    uiread._vt_cfg, uiread._dynamic, uiread.last_src = {"pkg": "x"}, False, "ocr"
    uiread.candidates = lambda nodes, **k: ([{}] * 5, 1220, 2712, 0)
    uiread.page_fp = lambda nodes, skeleton=False: frozenset(n["name"] for n in nodes)
    uiread.same_screen_again = lambda *a, **k: False
    probes, reads = [(_A, "f", 0.1), (_B, "f", 0.1)], []
    uiread.tree_sample = lambda: probes.pop(0) if probes else (_B, "f", 0.1)

    def _read(*a, **k):
        reads.append(1)
        return _nodes(["x1", "x2", "x3"], _B), 0.1, "ocr"
    uiread.read = _read
    _prev_fp, _prev_skel = frozenset({"a", "b", "c"}), frozenset({"a", "b", "c"})
    _t0 = time.time() if "time" in globals() else None
    import time as _time
    _nodes_out, _changed = nav.settle(_prev_fp, prev_skel=_prev_skel, dwell=1.8, prev_tsig=_A)
    if not _changed or len(reads) != 1 or probes:
        bad += 1
        print(f"✗ settle 树探针：changed={_changed} 整套读屏 {len(reads)} 次（要 1 次）探针剩 {len(probes)} 个（要 0）")
    # 探针读不到（弹窗）：退回整套读，第一次骨架变了要二次确认（两次整套读）
    reads.clear()
    uiread.tree_sample = lambda: None
    _nodes_out, _changed = nav.settle(_prev_fp, prev_skel=_prev_skel, dwell=0.0, prev_tsig=_A)
    if not _changed or len(reads) != 2:
        bad += 1
        print(f"✗ settle 探针读不到时退回整套读：changed={_changed} 整套读屏 {len(reads)} 次（要 2 次）")
    # 探针变了、但整套读屏里的树和探针对不上（还在转场）：不能收，要继续
    reads.clear()
    probes[:] = [(_B, "f", 0.1)]
    uiread.tree_sample = lambda: probes.pop(0) if probes else (_B, "f", 0.1)
    _C = frozenset((("v", "t%d" % i, 0, i, 5, i + 1, False)) for i in range(10))
    seq = [_nodes(["y1", "y2", "y3"], _C), _nodes(["x1", "x2", "x3"], _B), _nodes(["x1", "x2", "x3"], _B)]
    uiread.read = lambda *a, **k: (reads.append(1) or seq[min(len(reads) - 1, 2)], 0.1, "ocr")
    _nodes_out, _changed = nav.settle(_prev_fp, prev_skel=_prev_skel, dwell=1.8, prev_tsig=_A)
    if not _changed or len(reads) < 2 or [n["name"] for n in _nodes_out][0] != "x1":
        bad += 1
        print(f"✗ settle 探针与整套读屏对不上时要多读：changed={_changed} 整套读屏 {len(reads)} 次（要 ≥2）")
finally:
    for k, v in _save.items():
        setattr(uiread, k, v)
# 4) 抖音、快手标了 dynamic；骨架比较只看可点击控件
_apps = nav.APPS
if not (_apps["com.ss.android.ugc.aweme"].get("dynamic") and _apps["com.smile.gifmaker"].get("dynamic")):
    bad += 1
    print("✗ apps.json 抖音、快手要标 dynamic")
uiread.set_dynamic(True)
_nd = [{"cls": "x", "rid": "", "text": t, "desc": "", "hint": "", "clickable": c, "visible": True, "x": 10, "y": y, "w": 200, "h": 40, "depth": 1, "parent": -1}
       for t, c, y in (("弹幕一二三", False, 300), ("搜索", True, 400), ("3.6万", True, 500))] + \
      [{"cls": "root", "rid": "", "text": "", "desc": "", "hint": "", "clickable": False, "visible": True, "x": 0, "y": 0, "w": 1220, "h": 2712, "depth": 0, "parent": -1}]
if uiread.page_fp(_nd, True) != {"搜索"}:
    bad += 1
    print(f"✗ 动态 App 骨架：{uiread.page_fp(_nd, True)!r}（要 {{'搜索'}}）")
uiread.set_dynamic(False)
# 5) 快通道 fastdev：只接整屏 JPEG 截图、io tap x,y、io button、io swipe；别的命令、出错、助手没起都返回 None 交给 mobilecli
import fastdev as _FD
_fd_save = {k: getattr(_FD, k) for k in ("available", "shot", "tap", "key", "swipe")}
_calls = []
try:
    _FD.available = lambda: True
    _FD.shot = lambda path, q=90, **k: _calls.append(("shot", path, q))
    _FD.tap = lambda x, y: _calls.append(("tap", x, y))
    _FD.key = lambda n: _calls.append(("key", n))
    _FD.swipe = lambda *a: _calls.append(("swipe",) + a)
    import phonelab as _PL
    for _args, _want in ((["screenshot", "--output", "/tmp/x.jpg", "--format", "jpeg", "--quality", "90"], ("shot", "/tmp/x.jpg", 90)),
                         (["io", "tap", "100,200"], ("tap", "100", "200")),
                         (["io", "button", "BACK"], ("key", "BACK")),
                         (["io", "swipe", "1,2,3,4", "--duration", "250"], ("swipe", "1", "2", "3", "4", 250))):
        _calls.clear()
        _r = _PL._fastdev_try(_args, time.time())
        if _r is None or _r[1].returncode != 0 or _calls != [_want]:
            bad += 1
            print(f"✗ fastdev 接 {_args[:2]}：返回 {_r and _r[1].returncode} 调用 {_calls}（要 {_want}）")
    for _args in (["screenshot", "--output", "/tmp/x.png"], ["screenshot", "--output", "/tmp/x.jpg", "--format", "jpeg", "--clip", "0,0,1,1"],
                  ["io", "tap", "@ref1"], ["io", "button", "VOLUME_UP"], ["snapshot"], ["apps", "launch", "x"]):
        _calls.clear()
        if _PL._fastdev_try(_args, time.time()) is not None or _calls:
            bad += 1
            print(f"✗ fastdev 不该接 {_args}")
    _FD.tap = lambda x, y: (_ for _ in ()).throw(_FD.FastdevError("x"))
    if _PL._fastdev_try(["io", "tap", "1,2"], time.time()) is not None:
        bad += 1
        print("✗ fastdev 出错要返回 None（走 mobilecli）")
    _FD.available = lambda: False
    if _PL._fastdev_try(["io", "tap", "1,2"], time.time()) is not None:
        bad += 1
        print("✗ fastdev 不可用要返回 None")
finally:
    for k, v in _fd_save.items():
        setattr(_FD, k, v)
# 6) 事件驱动的 settle（快通道帧号）：画面变过又稳了 → 读一次 + 前后帧号和截图帧号一致 → 收；不一致再等；没动静/一直在动交回原逻辑
_fd_save2 = {k: getattr(_FD, k) for k in ("take_tap_seq", "available", "wait_idle", "seq", "last_shot_seq", "reset_shot_seq")}
_uir_save = {k: getattr(uiread, k) for k in ("read", "candidates", "page_fp", "_vt_cfg", "_dynamic", "tree_sample")}
try:
    _FD.take_tap_seq = lambda *a, **k: 5
    _FD.available = lambda: True
    _FD.reset_shot_seq = lambda: None
    uiread._vt_cfg, uiread._dynamic = {"pkg": "x"}, False
    uiread.candidates = lambda nodes, **k: ([{}] * 5, 1220, 2712, 0)
    uiread.page_fp = lambda nodes, skeleton=False: frozenset(n["name"] for n in nodes)
    uiread.tree_sample = lambda: (_ for _ in ()).throw(AssertionError("不该再探针"))
    _rd = []
    uiread.read = lambda *a, **k: (_rd.append(1) or _nodes(["x1", "x2", "x3"], _B), 0.1, "ocr")
    _pf = frozenset({"a", "b", "c"})
    _FD.wait_idle = lambda *a, **k: ("stable", 200, 7)
    _FD.seq = lambda: 7
    _FD.last_shot_seq = lambda: 7
    _r = nav.settle(_pf, prev_skel=_pf, dwell=1.8)
    if not (_r and _r[1] and len(_rd) == 1):
        bad += 1
        print(f"✗ settle-idle 一次读到就收：{_r and _r[1]} 读 {len(_rd)} 次（要 1 次）")
    _rd.clear()
    _seqs = iter([7, 8, 8, 8])       # 第一轮：读前 7、读后 8、图 8 → 不一致；第二轮 8/8/8 → 一致
    _shots = iter([8, 8])
    _FD.seq = lambda: next(_seqs)
    _FD.last_shot_seq = lambda: next(_shots)
    _r = nav.settle(_pf, prev_skel=_pf, dwell=1.8)
    if not (_r and _r[1] and len(_rd) == 2):
        bad += 1
        print(f"✗ settle-idle 帧号不一致要再读一次：{_r and _r[1]} 读 {len(_rd)} 次（要 2 次）")
    _FD.seq, _FD.last_shot_seq = (lambda: 7), (lambda: 7)
    _FD.wait_idle = lambda *a, **k: ("nochange", 900, 5)
    if nav._settle_idle(_pf, 2.5, _pf, 1.8, False) is not None:
        bad += 1
        print("✗ settle-idle 点了没动静要交回原逻辑")
    _FD.wait_idle = lambda *a, **k: ("timeout", 1200, 50)
    if nav._settle_idle(_pf, 2.5, _pf, 1.8, False) is not None or not nav._idle_off[0]:
        bad += 1
        print("✗ settle-idle 画面一直在动要交回原逻辑并关掉本进程的快路")
    nav._idle_off[0] = False
    _FD.take_tap_seq = lambda *a, **k: -1
    _FD.wait_idle = lambda *a, **k: (_ for _ in ()).throw(AssertionError("没有点击帧号不该等"))
    if nav._settle_idle(_pf, 2.5, _pf, 1.8, False) is not None:
        bad += 1
        print("✗ settle-idle 没有点击帧号要直接交回")
finally:
    for k, v in _fd_save2.items():
        setattr(_FD, k, v)
    for k, v in _uir_save.items():
        setattr(uiread, k, v)
    nav._idle_off[0] = False
# 7) 取焦点窗口行：快通道的镜像是虚拟屏，dumpsys window 多出一行排在前面的 mCurrentFocus=null，要取真实屏那行（不是 null 的）；全是 null 时仍给 null
import subprocess as _sp, vtree as _vt
_REAL = "  mCurrentFocus=Window{6a35898 u0 com.tencent.mm/com.tencent.mm.ui.LauncherUI}"
for _name, _lines, _want in (("镜像在：null 在前", ["  mCurrentFocus=null", _REAL], _REAL), ("没有镜像", [_REAL], _REAL),
                             ("全是 null（转场）", ["  mCurrentFocus=null", "  mCurrentFocus=null"], "  mCurrentFocus=null")):
    _sh = "dumpsys() { printf '%s\\n' " + " ".join("'" + l + "'" for l in _lines) + "; }; " + _vt._FOCUS_LINE_SH + 'echo "$f"'
    _got = _sp.run(["sh", "-c", _sh], capture_output=True, text=True).stdout.strip()
    if _got != _want.strip():
        bad += 1
        print(f"✗ 取焦点窗口行（{_name}）：{_got!r}（要 {_want.strip()!r}）")
# 8) 同一个 Jev 请求可选带图：没名字的图标写成 icon (red box)；不带图时请求里没有图；备图失败退回纯文字，不让 go 挂
import jev as _jev, tempfile as _tf
_cs = [{"key": "e1", "kind": "button", "name": "图标·abc", "pos": "顶部 横5%"}, {"key": "e2", "kind": "button", "name": "搜索", "pos": "顶部 横50%"}]
_q = _jev.build_questions(_cs, "g", marked=("e1",))["tap_target"]["criteria"]
if "icon (red box)" not in _q["e1"] or "图标·abc" in _q["e1"] or "搜索" not in _q["e2"]:
    bad += 1
    print(f"✗ build_questions marked：{_q}")
_seen = {}
_post_save = _jev._post
_jev._post = lambda state, questions, **kw: (_seen.update(state=state, questions=questions, assets=kw.get("assets")) or {"answers": {"op": {"choice": "TAP", "confidence": 0.9, "probabilities": {"TAP": 0.9}}, "tap_target": {"choice": "e1", "confidence": 0.95, "probabilities": {"e1": 0.95}}}})
try:
    _jev.decide("g", "app", _cs, [], with_confirm=False)
    if _seen["assets"] is not None or "screenshot" in _seen["state"]:
        bad += 1
        print("✗ 不带图的请求里不该有图")
    _im = os.path.join(_tf.mkdtemp(), "a.jpg")
    open(_im, "wb").write(b"\xff\xd8\xff")
    _jev.decide("g", "app", _cs, [], with_confirm=False, image=_im, marked=("e1",))
    if not _seen["assets"] or _seen["state"].get("screenshot") not in _seen["assets"] or "red box" not in _seen["state"]["screenshot_note"] or "icon (red box)" not in _seen["state"]["screen"]:
        bad += 1
        print("✗ 带图的请求：图、占位名、说明、清单要齐")
finally:
    _jev._post = _post_save
_dec_save, _om = _jev.decide, __import__("omni")
_prep_save, _shot_save = _om.prepare, uiread.shot_file
_got = {}
_png = os.path.join(_tf.mkdtemp(), "ocr_read.png")
open(_png, "wb").write(b"x")
_jev.decide = lambda *a, **k: _got.update(k) or {"op": "TAP", "op_conf": 0.9, "target": "e1", "target_conf": 0.9}
uiread.shot_file = lambda name: _png
try:
    _d1 = nav.decide_once("g", "app", None, _cs, [], time.time(), False, {})
    if _d1["_img"] or _got.get("image"):
        bad += 1
        print("✗ decide_once 不要图时不该带图")
    _got.clear()
    _om.prepare = lambda *a, **k: (_ for _ in ()).throw(_om.OmniError("没有 bin/marks"))
    _d2 = nav.decide_once("g", "app", None, _cs, [], time.time(), True, {})
    if _d2["_img"] or _got.get("image"):
        bad += 1
        print("✗ decide_once 备图失败要退回纯文字")
    _got.clear()
    _om.prepare = lambda png, nodes, cands, out_dir, marks=None: (os.path.join(out_dir, "m.jpg"), ("e1",))
    _om._keep = lambda img: None
    _d3 = nav.decide_once("g", "app", None, _cs, [], time.time(), True, {})
    if not (_d3["_img"] and _d3["img_marked"] == 1 and _got.get("image", "").endswith("m.jpg") and _got.get("marked") == ("e1",)):
        bad += 1
        print(f"✗ decide_once 要图时要带上图和红框键：{_d3.get('_img')} {_got}")
    _got.clear()
    _d4 = nav.decide_once("g", "app", None, _cs, [], time.time() + 60, True, {})   # 整屏图比这一页读屏早很久：不信，退回纯文字
    if _d4["_img"] or _got.get("image"):
        bad += 1
        print("✗ decide_once 整屏图过期要退回纯文字")
finally:
    _jev.decide, _om.prepare, uiread.shot_file = _dec_save, _prep_save, _shot_save
# 9) 后台复核读的截图要换成下一步带图用的 ocr_read（核对读到的页面、清单、图是同一个画面）
_dir = _tf.mkdtemp()
_shot_save = uiread.shot_file
uiread.shot_file = lambda name="ocr_read": os.path.join(_dir, name + ".jpg")
try:
    open(uiread.shot_file("ocr_read"), "wb").write(b"old")
    open(uiread.shot_file("ocr_read_bg"), "wb").write(b"new")
    nav._promote_bg_shot()
    if open(uiread.shot_file("ocr_read"), "rb").read() != b"new":
        bad += 1
        print("✗ _promote_bg_shot 要把后台读的截图换成 ocr_read")
    os.remove(uiread.shot_file("ocr_read_bg"))
    nav._promote_bg_shot()   # 没有后台截图：不报错、不动 ocr_read
    if open(uiread.shot_file("ocr_read"), "rb").read() != b"new":
        bad += 1
        print("✗ _promote_bg_shot 没有后台截图时不该动 ocr_read")
finally:
    uiread.shot_file = _shot_save
print("全部通过" if not bad else f"{bad} 项不对")
sys.exit(1 if bad else 0)
