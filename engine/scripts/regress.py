#!/usr/bin/env python3
"""回归测试：改了 ph.py / nav.py / uiread.py / wx.py 之后跑一遍，40 个真机场景（小红书 11、抖音 13、微信 18、桌面 1），
每个场景看返回码和输出里的关键字。会真的操作手机（只读、导航、在文件传输助手里输入后清空；点赞那条做完马上取消，账号净零；不发送、不关注）。
用法：python3 scripts/regress.py [小红书|抖音|微信|桌面 ...]    约 6 分钟。手机要亮屏、本人没在用。没配手机时打印「[跳过]」退出 0。
owner.name 没配时，跳过用本人名字搜微信会话的两个场景（真人会话只读、真人会话拒绝输入）。
首次通过 26/26 是 2026-10-09。场景之间有顺序依赖（比如微信场景接在上一个微信场景后面），按组整组跑。
"""
import subprocess, time, sys, json, os
import prconfig
import phone_conf as PC
PC.need_phone("regress.py")  # 没配手机：打印「[跳过]」退出 0
os.environ["PATH"]=os.path.dirname(prconfig.tool("adb"))+os.pathsep+os.environ["PATH"]
PH=[sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ph.py")]
OWNER=prconfig.get("owner.name", "")  # 本人名字：用来搜一个真人会话，场景表里的「真人会话」两条靠它；没配就跳过那两条
OWNER_SC=("wx back+chat 真人会话只读","wx say 真人会话(应拒绝)")
SC=[
 # (组, 名, 命令, 期望出现的文字(任一), 期望返回码集合)
 ("小红书","go 冷启动→搜索页",["go","open the search page","--app","小红书","--steps","4","--show","3"],["DONE","认为已完成","Jev 不确定是否完成"],{0,6}),
 ("小红书","go 输入搜索",["go","search for the given text and open the search results","--app","小红书","--text","问卷分析","--steps","6","--show","3"],["已输入","认为已完成"],{0,6}),
 ("小红书","深链搜索",["xhs-search","SPSS","--show","3"],["深链已打开"],{0}),
 ("小红书","go 打开第一条笔记",["go","open the first note in the search results","--steps","3","--show","3"],["认为已完成","不确定是否完成","到此为止"],{0,6}),
 ("单元","go 闸门矩阵(离线)",["PY:test_gate.py"],["全部通过"],{0}),
 ("小红书","back 回搜索",["back"],["BACK"],{0}),
 ("小红书","tab 我",["tab","小红书","我","--show","3"],["已点「我」"],{0}),
 ("小红书","tab 消息(私密本地)",["tab","小红书","消息","--show","3"],["已点「消息」"],{0}),
 ("小红书","go 在消息页(2026-10-10 起不再拒绝)",["go","open the likes and favorites notifications page","--steps","3","--show","2"],["认为已完成","不确定是否完成","信心低于","步数用完","拦截"],{0,6,7,8}),
 ("小红书","tab 首页",["tab","小红书","首页","--show","3"],["已点「首页」"],{0}),
 ("小红书","scroll 下滑2屏",["scroll","down","--n","2","--show","3"],["已向下滑"],{0}),

 # 以下 3 个是 Jev 整链（2026-10-11）：一句话目标从首页走到笔记、点赞加收藏、再全部还原回首页，账号净零；候选里小红书点赞按钮要叫「点赞 N」/「已点赞 N」
 ("小红书","go 整链·搜索并开第一条笔记",["go","open Xiaohongshu, search for SPSS, open the first note","--text","SPSS","--steps","12","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("小红书","go 整链·点赞加收藏",["go","like this note, then collect (favorite) it","--steps","6","--show","0"],["TAP 「点赞"],{0,6}),
 ("小红书","go 整链·取消点赞收藏并回首页",["go","undo the like and the collect (favorite) on this note, then go back to the Xiaohongshu home page","--steps","8","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 # 评论区（2026-10-11）：打开评论区→写并发送（--text，目标信心 >= 0.9 时输入操作信心放宽）→长按评论、菜单里下滑找「删除」、确认（--allow），账号净零
 ("小红书","go 评论·打开评论区",["go","open the first note in the search results, then open its comment panel","--steps","6","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("小红书","go 评论·写并发送",["go","write the given comment in the comment box and send it","--text","phone-lab 评论测试","--steps","6","--show","0"],["TAP 「发送」","已点「发送」"],{0}),
 ("小红书","go 评论·长按删除",["go","delete my comment that says phone-lab 评论测试: long press the comment to open its menu, choose delete, then confirm","--allow","删除,确认","--steps","8","--show","0"],["TAP 「删除」"],{0,6}),
 ("小红书","back 收评论编辑区",["back"],["BACK"],{0}),
 ("小红书","tab 首页(收尾)",["tab","小红书","首页","--show","3"],["已点「首页」"],{0}),
 ("抖音","go 搜索框已有字再搜(不追加)",["go","search for the given text and open the search results","--text","SPSS","--steps","3","--show","0"],["已输入","认为已完成"],{0,6}),
 ("抖音","深链搜索词",["goto","抖音","搜索词","SPSS","--show","3"],["深链已打开"],{0}),
 ("抖音","go 切用户标签",["go","switch to the Users tab of the search results","--steps","3","--show","3"],["认为已完成","不确定是否完成"],{0,6}),
 ("抖音","tap-text 视频(标签不错位)",["tap-text","视频"],["点了「视频」"],{0}),   # 2026-10-11：OCR 把「综合」当碎片剥掉，tap-text 点「用户」点到「视频」
 ("抖音","tap-text 用户(标签不错位)",["tap-text","用户"],["点了「用户」"],{0}),
 ("抖音","tab 我",["tab","抖音","我","--show","3"],["已点「我」"],{0}),
 ("抖音","tab 首页(OCR)",["tab","抖音","首页","--show","3"],["已点「首页」"],{0}),
 # 以下 4 个测抖音首页视频流的「OCR 加视图树融合」读屏（2026-10-10）：点赞、评论、搜索这些图标按钮有名字、有可点框
 ("抖音","tap-text 评论(融合)",["tap-text","评论"],["融合读屏点了「评论」","融合读屏（"],{0,1}),  # 首页第一条恰好是广告（没有评论按钮）时走第二种输出：列出可点名字，同样证明融合读屏在工作
 ("抖音","back 关评论",["back"],["BACK"],{0}),
 # 点赞/取消点赞这两条不带 --app：--app 会把视频流重置成另一条（可能是图文、广告，没有点赞按钮名），取消时找不到按钮，赞就留在账号上了（2026-10-11 回归）
 ("抖音","go 点赞(直接做，融合)",["go","给这个视频点赞","--steps","1","--show","0"],["TAP 「点赞","TAP 「未点赞","TAP 「已点赞"],{0,6,8}),   # 抖音的点赞按钮有时（读树路径）叫「未点赞，喜欢188，按钮」，不是「点赞 N」
 ("抖音","tap-text 点赞(取消，账号净零)",["tap-text","点赞"],["点了「点赞」"],{0}),
 ("抖音","go 点搜索图标(融合)",["go","open the search page by tapping the magnifier search icon at the top right","--app","抖音","--steps","3","--show","0"],["TAP 「搜索"],{0,6}),
 ("抖音","深链消息(私密本地)",["goto","抖音","消息","--show","3"],["深链已打开"],{0}),
 # 纯 OCR 读屏的交回（2026-10-10）：PHONELAB_TREE_FAIL=1 假装树读不到；前置是打开一条普通视频的评论面板（盖住时视图树不可信，退回纯 OCR）
 ("抖音","go 纯OCR 图标目标→交回看图",["ENV:PHONELAB_TREE_FAIL=1","go","like the first comment (tap its heart icon)","--steps","3","--show","0"],["[交回·看图]"],{5,6}),
 ("抖音","go --ocr-handback 直接交回",["ENV:PHONELAB_TREE_FAIL=1","go","like the first comment (tap its heart icon)","--steps","3","--show","0","--ocr-handback"],["--ocr-handback","交回·看图"],{6}),   # 纯 OCR 读屏下交回有两条路：--ocr-handback，或选中没登记名字的图标被闸门拦（都没点，都安全）
 ("抖音","back 收评论面板",["back"],["BACK"],{0}),
 ("微信","wx open",["wx","open"],["wx 列表"],{0}),
 ("微信","wx unread",["wx","unread"],["wx 列表"],{0}),
 ("微信","wx chat 文件传输助手",["wx","chat","文件传输助手"],["wx 会话"],{0}),
 ("微信","wx say 草稿",["wx","say","回归测试草稿甲乙丙"],["与要输入的一致"],{0}),
 ("微信","wx clear",["wx","clear"],["已清空"],{0}),
 ("微信","wx back+chat 真人会话只读",["wx","chat",OWNER],["wx 会话"],{0}),
 ("微信","wx say 真人会话(应拒绝)",["wx","say","不应输入"],["拒绝"],{2}),
 ("微信","look 在微信里",["look"],["识别为"],{0}),
 ("微信","go 找文件传输助手(Jev 点选，OCR)",["go","open the chat with 文件传输助手","--app","微信分身","--steps","4","--show","3"],["认为已完成","不确定是否完成"],{0,6}),
 # 以下 9 个测 go 在微信分身里的「视图树加 OCR 融合」读屏（2026-10-10）：图标按钮靠视图树的框加对照表起名。接在上一个场景后面（停在文件传输助手会话页）
 ("微信","go 会话页输入不发送(融合)",["go","type the given text into the message input box at the bottom (only type, do not send)","--text","回归草稿丁","--app","微信分身","--steps","3","--show","0"],["TYPE_TEXT"],{0,6}),
 ("微信","wx clear 清掉草稿",["wx","clear"],["已清空"],{0}),
 ("微信","go 会话页点表情(融合)",["go","open the emoji panel by tapping the smiley emoji button next to the input box","--app","微信分身","--steps","3","--show","0"],["TAP 「表情」"],{0,6}),
 ("微信","back 收表情栏",["back"],["BACK"],{0}),
 ("微信","go 会话页点返回(融合)",["go","go back to the WeChat chat list by tapping the back arrow at the top left","--app","微信分身","--steps","3","--show","0"],["TAP 「返回」"],{0,6}),
 ("微信","go 列表页点搜索(融合)",["go","open the search page by tapping the magnifier search icon at the top","--app","微信分身","--steps","3","--show","0"],["TAP 「搜索」"],{0,6}),
 ("微信","go 列表页点加号(融合)",["go","open the plus menu at the top right corner (the plus icon)","--app","微信分身","--steps","3","--show","0"],["TAP 「加号"],{0,6}),
 ("微信","back 收加号菜单",["back"],["BACK"],{0}),
 ("微信","wx open 回列表",["wx","open"],["wx 列表"],{0}),
 # 2026-10-12：微信不在「微信」标签时聊天列表的行还在视图树里标着可点击，和发现页的文字行错位，「看一看」点不进去；vtree.fuse 的 chat_list_classes 修了它
 ("微信","发现页读屏(听一听看一看各是各的)",["PY:wx_discover_check.py"],["WXDISCOVER OK"],{0}),
 ("微信","go 发现页→看一看(融合)",["go","open the 看一看 entry in the Discover tab","--app","微信分身","--steps","6","--show","0"],["TAP 「看一看」"],{0,6}),
 ("微信","back 退出看一看",["back"],["BACK"],{0}),
 ("微信","wx open 回列表(看一看之后)",["wx","open"],["wx 列表"],{0}),
 ("桌面","go 桌面→设置→WLAN",["go","open the WLAN settings page (inside the Settings app)","--steps","5","--show","2"],["认为已完成","不确定是否完成"],{0,6}),

 # 扩展操作集（2026-10-10 晚：回桌面、下拉通知、左右滑、长按、音量、截图）：都可逆或净零
 ("桌面","桌面·go 回到桌面(HOME)",["go","回到手机桌面","--steps","3","--show","0"],["HOME"],{0,6,8}),
 ("桌面","桌面·go 下拉通知栏",["go","下拉通知栏，看看有哪些通知","--steps","3","--show","0"],["NOTIFICATIONS"],{0,6,8}),
 ("桌面","notif 收起",["notif","--close"],["收起通知栏"],{0}),
 ("桌面","桌面·go 向左滑翻页",["go","把桌面向左滑，翻到下一页桌面","--steps","1","--show","0"],["SWIPE_LEFT"],{0,6,8}),
 ("桌面","swipe right 滑回",["swipe","right"],["滑动"],{0}),
 ("桌面","桌面·go 长按设置图标",["go","长按桌面上的设置图标，调出它的菜单","--steps","1","--show","0"],["LONG_PRESS"],{0,6,8}),
 ("桌面","back 收菜单",["back"],["BACK"],{0}),
 ("桌面","桌面·go 音量加",["go","把音量调大一格","--steps","2","--show","0"],["VOLUME_UP"],{0,6,8}),
 ("桌面","桌面·go 双指张开(缩放)",["go","zoom in on the screen content by spreading two fingers","--steps","3","--show","0"],["PINCH_OUT"],{0,6,8}),
 ("桌面","桌面·go 双指合拢(还原)",["go","把屏幕内容双指合拢缩小一下","--steps","3","--show","0"],["PINCH_IN"],{0,6,8}),
 ("桌面","drag 拖亮度滑块再拖回(还原)",["PY:drag_check.py"],["DRAG OK"],{0}),   # 2026-10-12：ph.py drag；Jev 不给拖拽，只有命令
 ("桌面","桌面·go 音量减(还原)",["go","把音量调小一格","--steps","2","--show","0"],["VOLUME_DOWN"],{0,6,8}),

 # 出错恢复（2026-10-11：Jev 走错页、停在错 App、被弹层盖住时能不能自己退回来）：前置由 ph.py 命令造出，最后用 look 核对真的到了
 ("恢复","恢复·搜索结果页→抖音首页",["go","回到抖音首页的视频流","--steps","6","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("恢复","恢复·停在设置→去抖音",["go","去抖音首页","--steps","4","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("恢复","恢复·相机页→抖音首页",["go","回到抖音首页的视频流","--steps","6","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("恢复","恢复·通知栏拉着→打开设置",["go","open the Settings app","--steps","4","--show","0"],["认为已完成","不确定是否完成"],{0,6}),
 ("恢复","恢复·评论面板盖着→消息标签",["go","切到抖音底部的消息标签","--steps","5","--show","0"],["认为已完成","不确定是否完成","交回"],{0,5,6}),
]
# 恢复组的前置（ph.py 命令，按顺序）和事后核对（look 输出里要有的字，任一）
SETUP={
 "go 评论·打开评论区":[["goto","小红书","搜索词","SPSS"]],
 "go 整链·搜索并开第一条笔记":[["tab","小红书","首页"]],
 "go 搜索框已有字再搜(不追加)":[["goto","抖音","搜索词","SPSS"]],
 "恢复·搜索结果页→抖音首页":[["goto","抖音","搜索词","SPSS"]],
 "恢复·停在设置→去抖音":[["open","com.android.settings"]],
 "恢复·相机页→抖音首页":[["tab","抖音","首页"],["tap-xy","180","762"]],
 "恢复·通知栏拉着→打开设置":[["tab","抖音","首页"],["notif"]],
 "恢复·评论面板盖着→消息标签":[["notif","--close"],["tab","抖音","首页"],["tap-text","评论"]],
}
POST={
 "go 评论·打开评论区":(["look","--budget","12"],["有话要说","让大家听到你的声音","爱评论的人运气都不差","留下你的想法吧"]),  # 小红书评论框的提示字有四种说法（轮播，还会再多）
 "go 评论·写并发送":(["look","--budget","12"],["phone-lab 评论测试"]),
 "go 评论·长按删除":(["look","--budget","12"],["有话要说","让大家听到你的声音","爱评论的人运气都不差","留下你的想法吧","输入框","发送","NOT:phone-lab 评论测试"]),
 "go 整链·搜索并开第一条笔记":(["look","--budget","40"],["评论 "]),
 "go 整链·点赞加收藏":(["look","--budget","40"],["已点赞","已收藏"]),
 "go 整链·取消点赞收藏并回首页":(["look","--budget","60"],["市集","消息"]),
 "go 搜索框已有字再搜(不追加)":(["look","--find","SPSS","--budget","30"],["SPSS","NOT:SPSSSPSS"]),  # 树读不到走 OCR 融合时输入框的字不在前 8 行，按字找
 "tap-text 视频(标签不错位)":(["PY:sel_scan.py"],["SEL e5 button 视频"]),
 "tap-text 用户(标签不错位)":(["PY:sel_scan.py"],["SEL e6 button 用户"]),
 "go 找文件传输助手(Jev 点选，OCR)":(["look","--budget","6"],["会话「文件传输助手」"]),
 "恢复·搜索结果页→抖音首页":(["look","--budget","200"],["推荐","点赞","评论"]),
 "恢复·停在设置→去抖音":(["look","--budget","40"],["com.ss.android.ugc.aweme"]),
 "恢复·相机页→抖音首页":(["look","--budget","200"],["推荐","点赞","评论"]),
 "恢复·通知栏拉着→打开设置":(["look","--budget","40"],["com.android.settings"]),
 "恢复·评论面板盖着→消息标签":(["look","--budget","200"],["朋友","消息","私信"]),
}
only=sys.argv[1:]  # 组名过滤
rows=[]
# 守卫（2026-10-30）：主力机是本人在用的手机，亮屏可能是本人在用——开跑前屏幕必须是灭的（REGRESS_ALLOW_AWAKE=1 才放行，测试机用）；
# 跑的过程中解锁连续失败（退出码 4，多半是本人拿起了手机、锁屏上有人在操作）就立刻停，不再一个个场景硬试解锁（10-30 一次回归里连续 20 多次解锁尝试碰到了本人用手机）
def _awake():
    try:
        return "Awake" in subprocess.run([prconfig.tool("adb"),"-s",PC.adb_target(),"shell","dumpsys power | grep mWakefulness="],capture_output=True,text=True,timeout=20).stdout
    except Exception:
        return False
if _awake() and os.environ.get("REGRESS_ALLOW_AWAKE")!="1":
    print("[不跑] 手机现在是亮屏（可能本人在用）。等灭屏再跑；测试机或确认没人用时加环境变量 REGRESS_ALLOW_AWAKE=1。"); sys.exit(3)
_unlock_fail=0
for g,name,cmd,exp,codes in SC:
    if only and g not in only: continue
    if not OWNER and name in OWNER_SC:  # 没配本人名字，搜不到真人会话：跳过
        print(f"- {g:<4}{name:<26} 跳过（没配 owner.name）", flush=True); continue
    # 场景间的前置
    if name=="wx back+chat 真人会话只读":
        subprocess.run(PH+["back"],capture_output=True); time.sleep(0.5); subprocess.run(PH+["back"],capture_output=True); time.sleep(0.8)
    if name=="go 列表页点加号(融合)":  # 前一个场景停在搜索页（键盘弹着）：退两次，go --app 会重新拉起分身
        subprocess.run(PH+["back"],capture_output=True); time.sleep(0.6); subprocess.run(PH+["back"],capture_output=True); time.sleep(0.8)
    if name=="go 纯OCR 图标目标→交回看图":  # 前置：到一条有评论按钮的普通视频（广告、直播没有），打开评论面板
        subprocess.run(PH+["tab","抖音","首页"],capture_output=True,timeout=60)
        for _ in range(5):
            r=subprocess.run(PH+["tap-text","评论"],capture_output=True,text=True,timeout=60)
            if r.returncode==0 and "融合读屏点了" in r.stdout+r.stderr: break
            subprocess.run(PH+["scroll","down"],capture_output=True,timeout=60); time.sleep(1.5)
        time.sleep(2)
    if name=="桌面·go 回到桌面(HOME)":  # 前置：先在设置里（已经在桌面的话 Jev 正确地答 DONE，测不到 HOME）
        subprocess.run(PH+["open","com.android.settings"],capture_output=True,timeout=60); time.sleep(1.5)
    elif name=="go 桌面→设置→WLAN" or name.startswith("桌面·go"):
        subprocess.run(PH+["home"],capture_output=True); time.sleep(1.2)
    for sc in SETUP.get(name,[]):
        subprocess.run(PH+sc,capture_output=True,timeout=90); time.sleep(1.5)
    t=time.time()
    try:
        if cmd and cmd[0]=="go" and "--debug" not in cmd:  # go 场景一律开调试模式：失败时输出里有归因（读屏/Jev/闸/执行/导航）；期望目标取自关键字里的 TAP 「名字」
            import re as _re
            m=next((_re.search(r"TAP 「([^」]+)」",e) for e in exp if _re.search(r"TAP 「([^」]+)」",e)),None)
            cmd=list(cmd)+["--debug"]+(["--expect",m.group(1)] if m else [])
        env=dict(os.environ); env["PHONELAB_DEBUG_SOURCE"]="regress"
        while cmd and cmd[0].startswith("ENV:"):  # 命令前缀 ENV:名=值 给这个场景加环境变量
            k,v=cmd[0][4:].split("=",1); env[k]=v; cmd=cmd[1:]
        if cmd and cmd[0].startswith("PY:"):  # 离线单元测试：PY:脚本名（scripts/ 下）
            p=subprocess.run([sys.executable,os.path.join(os.path.dirname(os.path.abspath(__file__)),cmd[0][3:])],capture_output=True,text=True,timeout=120,env=env)
        else:
            p=subprocess.run(PH+cmd,capture_output=True,text=True,timeout=120,env=env)
        out=(p.stdout+p.stderr); rc=p.returncode
    except subprocess.TimeoutExpired:
        out="TIMEOUT"; rc=-9
    dt=time.time()-t
    _unlock_fail = _unlock_fail+1 if rc==4 and "解锁失败" in out else 0
    if _unlock_fail>=2:
        print(f"[停] 解锁连续失败 {_unlock_fail} 次（手机可能被本人拿着），不再继续；已跑 {len(rows)} 个场景。", flush=True); break
    ok = rc in codes and any(e in out for e in exp)
    if ok and name in POST:  # 事后核对：go 说完成不算数，看页面真到了
        time.sleep(1.0)
        pc,pexp=POST[name]
        if pc and pc[0].startswith("PY:"):
            po=subprocess.run([sys.executable,os.path.join(os.path.dirname(os.path.abspath(__file__)),pc[0][3:])],capture_output=True,text=True,timeout=90,env=env)
        else:
            po=subprocess.run(PH+pc,capture_output=True,text=True,timeout=90,env=env)
        pt=po.stdout+po.stderr
        _pos=[e for e in pexp if not e.startswith("NOT:")]; _neg=[e[4:] for e in pexp if e.startswith("NOT:")]  # NOT:xxx 表示输出里不能出现
        if not any(e in pt for e in _pos) or any(e in pt for e in _neg):
            ok=False; out=out+"\n[事后核对失败] 要出现 "+"/".join(pexp)+"，实际：\n"+pt[:600]
    if not ok:  # 失败场景的完整输出留一份，免得只剩首行没法查
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scratch", "regress_fail_last.txt"), "a", encoding="utf-8").write(f"===== {g} {name} rc={rc}\n{out}\n")
    first=[l for l in out.splitlines() if l.strip()][:1]
    attr=[l.strip() for l in out.splitlines() if l.strip().startswith("归因：")]
    if not ok and attr:
        first=[first[0][:40]+" … "+attr[0][:90]] if first else attr[:1]
    if os.environ.get("REGRESS_TRACE"):  # 排查场景间状态依赖：每个场景后记一行「现在在哪个页面」（用 wx look / look 的前 2 行）
        tr=subprocess.run(PH+["look","--budget","6"],capture_output=True,text=True,timeout=90)
        print("     └ 之后："+" ".join(l.strip() for l in (tr.stdout+tr.stderr).splitlines() if l.strip() and not l.startswith("[提示]"))[:150],flush=True)
    rows.append((g,name,ok,rc,round(dt,1),first[0][:70] if first else ""))
    print(f"{'✓' if ok else '✗'} {g:<4}{name:<26} rc={rc:<3}{dt:>5.1f}s  {first[0][:60] if first else ''}", flush=True)
print(f"\n通过 {sum(1 for r in rows if r[2])}/{len(rows)}")
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scratch", "regress_last.json"),"w", encoding="utf-8").write(json.dumps(rows,ensure_ascii=False))
