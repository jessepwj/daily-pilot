#!/usr/bin/env python3
"""phone_task：手机任务的后台执行器。发消息（send）要 phone.control.allow_send=true（缺省关）。判断交给 AI（后台 claude -p，默认 haiku），固定脚本只当手脚；能防错的关卡写在代码里，不靠模型自觉。

用法（在 phone-lab 目录下）：
  python3 scripts/phone_task.py send --chat 会话名 (--text 文字 | --text-file 路径) [--expect-hint 线索] [--id ID] [--wait-screen-off 分钟] [--model haiku]
      建任务文件 scratch/phone_tasks/<id>.json（state=approved）→ 等熄屏 → 起 claude -p 让 haiku 找到会话、调 phone_send.py --task ID 发出去 →
      执行器自己再独立核一遍（任务文件是 sent_verified，且现场读屏，最后一条「我」就是这段文字）→ 回桌面并熄屏 → 打印一行结果 JSON。
      （--text 以 - 开头时写成 --text=...，或用 --text-file）
      haiku 看不到、也输入不了消息内容：文字只在任务文件里，只有 phone_send.py（闸门）读它（Read 被禁读任务文件）；claude -p 的环境变量 PHONE_TASK_ID 让 ph.py 变成白名单
      （只放行读屏、点按、滑动、wx 读和切标签；会话页里不许输入、不许按文字点、tap-xy 只许点语音/键盘小图标；shot 只许写自己的目录；详见 ph.py 开头）。
      后台 claude 的 CLAUDE.md 加载被关掉（CLAUDE_CODE_DISABLE_CLAUDE_MDS=1），Bash 只放行以完整路径 python3 <phone-lab>/scripts/ph.py 和 phone_send.py 开头的命令，别的命令一律拒绝（dontAsk）。
      haiku 的工作目录是 scratch/phone_tasks/<id>.shots/（只放它自己的截图），Read 只能读那里（dontAsk 下 Read 默认只放行工作目录），读不到任务文件、日志、脚本、解锁图案。
      --expect-hint：同名联系人的区分线索（聊天信息页上看得到的字，如备注），写进任务文件的 expect_hint，闸门发之前进聊天信息页核对（限制见 phone_send.py 开头）。
      同名联系人（搜索结果「联系人」下面名字相同的不止一个）：系统提示要求 haiku 停下报 blocked 不许自己挑；代码层面没有办法分辨同名，所以这是提示词加 expect_hint 两道，不是硬拦。
  python3 scripts/phone_task.py run --goal "目标" [--id ID] [--wait-screen-off 分钟] [--model haiku]
      不发消息的操作（找会话、读几条、进某个页面），同样 haiku 做，结束回桌面熄屏。不给 phone_send.py 的权限。

通用参数：--wait-screen-off 分钟（默认 20；再小也至少给 90 秒，凑够连续 2 次要 60 秒加读数时间）：熄屏才开始——adb dumpsys power 的 mWakefulness 不是 Awake，连续 2 次（间隔 60 秒）才动手，
  亮屏可能是本人在用，绝不在亮屏时开始；分钟数内等不到退出码 3。--avoid-minutes 5-12：每小时这几分钟不动手（别的会话在这几分钟会用手机，如定时心跳），
  并且提前 4 分钟就不开始（一次任务要占几分钟，所以 5-12 实际是每小时 :01 到 :12 不开始）；缺省取配置 phone.control.avoid_minutes（没配 = none，不避开）；给 none 关掉。--max-turns 40、--timeout 900 秒、--budget 1（美元）是 haiku 的上限，超了整组进程杀掉。
  同一时间只跑一个 phone_task（scratch/phone_tasks/.phone.lock），后来的在等熄屏的分钟数里排队。
结果 JSON（stdout 最后一行；同时写 <id>.result.json）：
  {"id","kind","status","sent","state","elapsed_s","cost_usd","turns","model","evidence","log","note","independent"}（sent：true 点过发送 / false 没发 / null 不确定）
  status：ok（发出并双重核对 / run 完成）、blocked（haiku 如实说做不了）、failed、error（执行器自己出错）、screen_wait_timeout（等不到熄屏，没动手）、timeout、budget、max_turns、not_sent（send：结束了没发出去，任务置为 not_sent 不再能发）、
          sent_unverified（点了发送但没核上：消息可能已发出，别重发，人工看聊天）、gate_verified_only（闸门核上了，但执行器收尾时不在会话页没法独立再核）、sent_mismatch（闸门说核上了、执行器读到的不一致）、
          sent_failed（点了发送，但气泡左边有红色感叹号，微信显示发送失败：sent=false，不自动重发，人工看聊天后新建任务）
  退出码：0 ok；1 失败 / 没发；2 参数错；3 等熄屏超时（或排队超时）；4 gate_verified_only；5 sent_unverified 或 sent_mismatch（消息可能已发出）；6 sent_failed（没发出去）。
环境变量 PHONE_TASK_APPS（逗号分隔包名，默认 com.tencent.mm,com.miui.home）可以放宽 ph.py 执行器模式允许点按的 App，会原样传给后台 claude。
日志：scratch/phone_tasks/<id>.log（每步调用和输出）、<id>.stream.jsonl（claude 原始事件流）、<id>.shots/（haiku 的截图）、<id>.final.jpg（结束时的屏幕）。

可复用 / 离线测试：wakefulness / wait_screen_off / in_avoid_window / build_cmd / summarize_event / classify_send / settle_task（scripts/test_phone_send.py）。
"""
import argparse, contextlib, json, os, re, secrets, signal, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phonelab as P  # noqa: E402
import phone_conf as PC  # noqa: E402
import portable  # noqa: E402
import prconfig  # noqa: E402
import phone_send as G  # noqa: E402
from skel import llm  # noqa: E402

PH_REL = os.path.join("scripts", "ph.py")
# 给 haiku 的命令一律写完整路径：它的工作目录是它自己的截图目录（见 shots_dir），Bash 放行规则也按完整路径写
PH = f"python3 {portable.bash_path(os.path.join(P.ROOT, 'scripts', 'ph.py'))}"            # 命令文字和授权前缀里的路径：Windows 上正斜杠（claude 用 git-bash 跑命令）
PS = f"python3 {portable.bash_path(os.path.join(P.ROOT, 'scripts', 'phone_send.py'))}"
LOCK_PATH = os.path.join(G.TASK_DIR, ".phone.lock")
SIGS = tuple(getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, n))   # Windows 没有 SIGHUP
EXIT = {"ok": 0, "failed": 1, "usage": 2, "screen": 3, "gate_verified_only": 4, "unsure": 5, "sent_failed": 6}


def shots_dir(tid):
    """haiku 的工作目录：只放它自己的截图。Read 只许读工作目录里的文件（dontAsk 模式，目录外一律拒绝，2026-10-19 实测），所以它读不到任务文件、日志、脚本、解锁图案。"""
    return os.path.join(G.TASK_DIR, f"{tid}.shots")


# ---------- 熄屏等待 ----------
AWAKE_STATES = ("Awake", "Dreaming")    # Dreaming 是屏保在跑、屏幕亮着，也算有人在用


def wakefulness():
    """手机的 mWakefulness（Awake / Asleep / Dozing …），读不到返回 None（adb 掉线等，当作『不确定』，不动手）。"""
    try:
        r = subprocess.run([P.ADB, "-s", P.DEV, "shell", "dumpsys power | grep mWakefulness="], capture_output=True, text=True, timeout=15)
    except Exception:
        return None
    m = re.search(r"mWakefulness=(\w+)", r.stdout)
    return m.group(1) if m else None


def parse_avoid(spec):
    """'5-12' → (5, 12)；'none' / '' → None。"""
    if not spec or spec.lower() == "none":
        return None
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", spec.strip())
    if not m or not (0 <= int(m.group(1)) <= int(m.group(2)) <= 59):
        raise ValueError(f"--avoid-minutes 要写成 5-12 这样（每小时的分钟），或 none：{spec!r}")
    return int(m.group(1)), int(m.group(2))


def in_avoid_window(minute, avoid, lead=4):
    """现在（每小时第 minute 分）该不该避开：避开窗口前 lead 分钟也不开始（一次任务要占几分钟）；窗口靠近整点时 lead 会跨到上一个小时（如 0-10 避开 :56 到 :10）。"""
    if not avoid:
        return False
    start = avoid[0] - lead
    if start >= 0:
        return start <= minute <= avoid[1]
    return minute >= 60 + start or minute <= avoid[1]


def wait_screen_off(minutes, interval=60, need=2, avoid=None, wake=wakefulness, now=time.time, sleep=time.sleep, log=print):
    """熄屏才开始：连续 need 次（间隔 interval 秒）读到 mWakefulness 不是 Awake 才返回 True；等不到（minutes 分钟内）返回 False。
    在避开窗口里读到的不算（连续次数清零）。读不到（None）也不算。minutes 再小也至少给 (need-1)*interval + 30 秒（读一次 adb 要几百毫秒到几秒，
    不留余量的话「最少 1 分钟」在真机上永远凑不够两次）。"""
    deadline = now() + max(minutes * 60, (need - 1) * interval + 30)
    streak = 0
    while True:
        w = wake()
        minute = time.localtime(now()).tm_min
        busy = in_avoid_window(minute, avoid)
        if w is not None and w not in AWAKE_STATES and not busy:
            streak += 1
        else:
            streak = 0
        log(f"[等熄屏 {time.strftime('%H:%M:%S', time.localtime(now()))}] mWakefulness={w}{'（在避开窗口里）' if busy else ''}，连续不亮 {streak}/{need}")
        if streak >= need:
            return True
        if now() + interval > deadline:
            return False
        sleep(interval)


# ---------- 提示词 ----------
def build_system(kind, tid, chat=None, goal=None, max_turns=40):
    W, H = P.screen_size()
    k = P.shot_scale()
    kx, ky = wx_xy(65, 2279)
    sx_, sy_ = wx_xy(894, 171)
    phone_send_line = (f"- {PS} --task {tid} [--dry-run]：往真人会话发消息的唯一出口（闸门），见下。\n" if kind == "send" else "")
    common = f"""你是 phone-lab 里操作一台小米手机（主力机，原版微信 user 0，屏幕 {W}x{H} 像素）的执行员。你的工作目录只放你自己的截图，只能用 Bash（只放行以 {PH} 开头""" + (
        f" 或以 {PS} 开头" if kind == "send" else "") + f"""的命令，必须写这个完整路径；写成相对路径 python3 scripts/ph.py 会被拒绝，命令输出里提示的 python3 scripts/… 也要换成完整路径）和 Read（Read 只能读当前目录里的截图，别的文件一律读不到，也不需要读）。
你只有 {max_turns} 轮、有费用上限；尽量一条命令做多件事，别发呆。拿不准就停下如实说，不要猜着点。

【能用的命令】每条 Bash 只放 {PH} …（可以用 && sleep 1 && 接着下一条 ph.py，或 | head -30 截输出）；不要用 $?、$(…)、重定向、echo 之类，会被权限拒绝。都是 {PH} <子命令>。别的子命令（go、pick、link、goto、drag、longpress、wx send 等）在执行器模式下一律被代码拒绝（退出码 5）：
- look [--find 文字]：读当前页（微信前台时自动走 wx 读屏）；ocr [--find 文字]：整屏文字识别，输出每行文字和真实像素坐标；shot a1.jpg：存一张压缩截图（长边 800，写文件名就行，存进你的工作目录），然后用 Read 看图。命令输出里的 [截图] 路径直接 Read，别再自己截。
- tap-xy x y --raw：按手机真实像素点（{W}x{H}）。不带 --raw 时 x y 是压缩截图里的坐标，会乘 {k:.2f} 换算；从 Read 到的截图估坐标时：真实像素 = 截图坐标 × {k:.2f}。
- tap-ocr 文字 / tap-text 文字：按文字点（同名多个时报错，加 --index N 或改用 tap-xy）。目标文字（查询词和屏幕上实际命中的那一行）里带 删除、清空、退出、转账、红包、付款、支付、通话、视频、语音、按住、说话、发起群聊、拍摄、发布、分身、发送 这些词的一律被拒；联系人名字里恰好带这些词的，就停下报 blocked。桌面上只许点「微信」。
- tap-xy 的限制：在微信的聊天列表页、搜索页可以点；在聊天信息、资料、转账这类二级页面和桌面上被拒（二级页面用 tap-text 点文字或 back，桌面用 wx open）；落点落在带上面这些词的那一行上也被拒。
- type 文字：输入文字，只许在微信的搜索页里用（别处被拒）；clear-input：退格清空最多 30 个字符。
- swipe up|down、scroll down|up [--n 2]（swipe 不许带 --at，--duration 不许超过 800；left|right 只在桌面上翻屏用）、key HOME 或 key BACK（只有这两个键）、back、home、kbd、wait-app 包名。
- wx open（拉起微信并读列表）、wx list（聊天列表）、wx unread、wx chat 名字（只在聊天列表当前这一屏里找名字并点开；沉到下面就找不到）、wx read（读当前会话，标我/对方）、wx tab 通讯录|发现|我|微信（点底部标签，只在聊天列表那一屏能用）、wx clear（清空输入框）。
{phone_send_line}
【微信小抄】主力机原版微信，{W}x{H}：
- 同名联系人：搜索结果「联系人」下面名字相同、或者名字里都含目标名的不止一个（聊天列表里同名的也一样）→ 立刻停下，不要自己挑，status 写 blocked，note 里说明有几个、各自看得见的区别（备注、头像、地区之类）。
- 右上角放大镜是搜索（约 x={sx_}, y={sy_}，先看图确认；在聊天列表页点它）。搜索页可以直接 type 名字；结果里「联系人」下面那一行才是人（点之前 Read 截图确认名字对），点进去就是会话。聊天列表上找不到的会话就用搜索。点会话用 tap-xy 或 tap-ocr 名字都行。
- 会话页：标题在顶部正中；底部输入栏最左边的小图标是「语音/键盘」切换（约 x={kx}, y={ky}；打字模式下它是个声波圆圈，语音模式下它是键盘图标）。输入栏中间显示「按住 说话」就是语音模式，不要点那一条（长按会录音发出去）；要切回打字，点最左边那个小图标：tap-xy {kx} {ky} --raw。会话页里 tap-xy 只被允许点这个小图标那一带，tap-ocr/tap-text/type 都被拒，这是故意的。
- 返回：back（键盘弹着时第一下只收键盘）。回聊天列表：back 直到底部出现「微信 通讯录 发现 我」四个标签。

【铁规矩】（有的已经被代码拦住了，拦住就是拦住了，别想别的办法绕）
- 不碰付款、转账、红包、删除、卸载、账号和密码、安全设置；支付宝、天府通不碰。
- 不往任何聊天输入框里输入消息内容，不点任何「发送」。搜索页里可以 type 搜索词。
- 不发表情、图片、语音，不点别人的消息、头像、卡片，不进朋友圈、视频号。
- 做完先自己检查：用 look / shot 确认现在确实在预期的页面，再交；交时说清查了什么。
- 最后一条回复的最后一行必须是一行 JSON：{{"status":"done 或 blocked","note":"一两句话：做了什么、看到了什么（会话标题、闸门输出的 state 等）、卡在哪"}}。blocked 表示没做成。"""
    if kind == "send":
        return common + f"""

【你的目标：发出任务 {tid}】
任务要发给微信会话「{chat}」。消息内容你看不到也不需要知道，它只存在任务文件里，由闸门读。你要做的：
1. 让手机停在和「{chat}」的会话页，标题必须正好是「{chat}」（先 look 看现在在哪；不在就按小抄找：聊天列表里有就 wx chat，没有就搜索）。进错会话就退回重来，不要在错的会话里做任何操作。
2. 运行 {PS} --task {tid}（这条命令里只放这一个命令，不要接 ; echo $? 之类：会被权限拒绝，退出码输出里自己会显示）。它会自己检查（页面、标题、输入栏、草稿）、输入、点发送、读回核对；最后一行是 RESULT {{…}}。
3. 闸门拒绝时看它说的原因再处理，然后重跑：
   - 输入栏是语音模式 → shot 看图确认，点最左边的键盘图标切到打字，再重跑；
   - 输入框有残留草稿 → {PH} wx clear，再重跑（草稿可能是本人写了一半的话：清之前代码会自动把草稿原文留底到任务日志，留底写不进去就拒绝清，那种情况停下报 blocked）；
   - 前台不是会话页 / 标题对不上 → 回去重新进对的会话；
   - 任务状态不是 approved（已经 sent_verified / sent_unverified / sent_failed / sending）→ 立刻停，不要再跑，如实报告（sent_verified 的话 status 写 done，否则写 blocked）。
   闸门最多跑 4 次。退出码 0 且 RESULT 里 state 是 sent_verified 才算发出去了；退出码 1（sent_unverified：点了发送但没核上，或发送中的圈一直转）和退出码 3（sent_failed：气泡左边有红色感叹号，微信显示发送失败）都不许重发、不许点红圈，立刻停下如实说。
4. 发出去之后不要再动手机（别返回、别退出会话），执行器要在会话页独立再核一遍，然后它自己回桌面熄屏。
最后一行 JSON：发出并核上就是 {{"status":"done",…}}。"""
    return common + f"""

【你的目标】
{goal}
做完停在目标说的页面（目标没说就停在原地），执行器会自己收尾（回桌面、熄屏）。这是个不发消息的任务：用不到 phone_send.py（被禁用了）。"""


def wx_xy(bx, by):
    """基准 1080x2400 的坐标 → 真实像素 (x, y)。"""
    return P.sx(bx), P.sy(by)


# ---------- 起 claude -p ----------
# Read 的范围：haiku 的工作目录是它自己的截图目录 <id>.shots/（run_claude 的 cwd），dontAsk 模式下 Read 默认只放行工作目录里的文件、目录外一律拒绝
# （2026-10-19 实测：读工作目录里的 a1.png 成功，读 ../secret.txt、/tmp 里的文件、phone-lab/scripts/ph.py 全被拒）。所以不用 Read(路径/**) 白名单（deny 压过 allow，
# 白名单写不出「只许这个目录」），而是靠 cwd；Bash 的放行规则因此也写完整路径。下面的 DENIED 是双保险：万一以后有人改了 cwd，这几处敏感文件仍然读不到。
# 绝对路径的权限规则写法是 Read(//绝对路径)（两个斜杠 = 文件系统根）。
ALLOWED = {"send": [f"Bash({PH}:*)", f"Bash({PS}:*)"],
           "run": [f"Bash({PH}:*)"]}
_R = "/" + P.ROOT      # → //Users/…/phone-lab
if os.name == "nt":      # Windows：Claude Code 把 C:\x\y 规范成 /c/x/y 再匹配权限规则，所以写 //c/x/y（官方文档「Read and Edit」一节）
    _w = P.ROOT.replace("\\", "/")
    _R = ("//" + _w[0].lower() + _w[2:]) if re.match(r"[A-Za-z]:/", _w) else "/" + _w
DENIED = [f"Read({_R}/scratch/phone_tasks/*.json)", f"Read({_R}/scratch/phone_tasks/*.lock)", f"Read({_R}/scratch/phone_tasks/*.log)", f"Read({_R}/scratch/lockprobe/**)",
          "Read(//**/.env*)", "Read(~/.claude/**)", "Read(~/.codex/**)", "Read(~/.ssh/**)"]


def build_cmd(kind, model, system, budget):
    """命令行照 skel/llm.py 的 _run_claude：claude 程序路径取 skel/llm_config.json 的 backends.claude.bin；不加载 ~/.claude 的 hooks、插件、权限；
    工具只给 Bash 和 Read，--allowedTools 精确放行；没放行的（含 Bash 的别的命令）一律拒绝（dontAsk，没人可问）。提示词走 stdin（--allowedTools 是变长选项，不能把位置参数放它后面）。
    调用方要把 cwd 设成 shots_dir(任务 id)（Read 的范围由它决定）。"""
    return [llm.load_config()["backends"]["claude"]["bin"], "-p", "--output-format", "stream-json", "--verbose", "--model", model,
            "--setting-sources", "project", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--max-budget-usd", str(budget), "--system-prompt", system, "--tools", "Bash,Read", "--permission-mode", "dontAsk",
            "--allowedTools", *ALLOWED[kind], "--disallowedTools", *DENIED]


def child_env(tid):
    env = llm.clean_env()
    env["PHONE_TASK_ID"] = tid
    env["PYTHONUNBUFFERED"] = "1"
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"   # 不加载 CLAUDE.md（实测省约 7K token，也免得 phone-lab/CLAUDE.md 里「真人会话里发消息直接做」和铁规矩打架）
    for k in ("PHONE_TASK_APPS",):
        if os.environ.get(k):
            env[k] = os.environ[k]
    for k in ("PHONE_ID", "MOBILECLI_DEVICE", "WX_USER", "PHONE_SIZE"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def _short(v, n=500):
    v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    v = v.replace("\n", "⏎")
    return v if len(v) <= n else v[:n] + f"…(+{len(v) - n})"


def summarize_event(ev):
    """claude stream-json 的一个事件 → (可读日志行列表, 这条助手回复的 message.id 或 None)。
    注意：同一轮回复的每个内容块（思考、文字、工具调用）是单独一条 assistant 事件、共用一个 message.id，数轮数要按 id 去重，不能按事件数。"""
    lines, mid = [], None
    t = ev.get("type")
    msg = ev.get("message")
    msg = msg if isinstance(msg, dict) else {}
    content = msg.get("content")
    if t == "assistant" and isinstance(content, list):
        mid = msg.get("id") or f"noid-{id(ev)}"
        for b in content:
            if b.get("type") == "text" and b.get("text", "").strip():
                lines.append("AI: " + _short(b["text"], 600))
            elif b.get("type") == "tool_use":
                inp = b.get("input") or {}
                lines.append(f"调用 {b.get('name')}: " + _short(inp.get("command") or inp.get("file_path") or inp, 400))
    elif t == "user" and isinstance(content, list):
        for b in content:
            if b.get("type") == "tool_result":
                c = b.get("content")
                if isinstance(c, list):
                    c = " ".join(x.get("text", "") if x.get("type") == "text" else f"<{x.get('type')}>" for x in c)
                lines.append(("结果(错误): " if b.get("is_error") else "结果: ") + _short(c or "", 700))
    elif t == "result":
        lines.append(f"结束: subtype={ev.get('subtype')} is_error={ev.get('is_error')} turns={ev.get('num_turns')} cost={ev.get('total_cost_usd')}")
    return lines, mid


def run_claude(cmd, prompt, env, tid, timeout, max_turns, log, stream_path, cwd=None):
    """跑 claude -p，边读事件流边写日志；超时或超过轮数就整组杀掉；本进程被打断（Ctrl-C、SIGTERM）时也杀掉，不留孤儿。返回 {result, cost, turns, killed, rc, is_error, subtype}。"""
    out = {"result": "", "cost": 0.0, "turns": 0, "killed": "", "rc": None, "is_error": None, "subtype": "", "seen_result": False}
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd or P.ROOT, env=env, start_new_session=True)
    stderr_buf, seen_ids = [], set()

    def kill(reason):
        if not out["killed"]:
            out["killed"] = reason
            log(f"[杀进程] {reason}")
            for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
                try:
                    if hasattr(os, "killpg"):
                        os.killpg(proc.pid, sig)
                    else:       # Windows 没有进程组信号：直接杀主进程
                        proc.kill()
                except Exception:
                    pass
                time.sleep(1.0)

    def read_out():
        with open(stream_path, "w", encoding="utf-8") as raw:
            for line in proc.stdout:
                raw.write(line)
                raw.flush()
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                try:
                    lines, mid = summarize_event(ev)
                except Exception as e:  # noqa: BLE001  日志整理出错不能拖垮读流
                    lines, mid = [f"(事件解析出错 {type(e).__name__}: {e}) " + _short(line, 300)], None
                if mid:
                    seen_ids.add(mid)
                    out["turns"] = len(seen_ids)
                for l in lines:
                    log(l)
                if ev.get("type") == "result":
                    out.update(result=ev.get("result") or "", cost=ev.get("total_cost_usd") or 0.0, is_error=ev.get("is_error"), subtype=ev.get("subtype") or "",
                               seen_result=True, turns=ev.get("num_turns") or out["turns"])
                if len(seen_ids) > max_turns and not out["killed"]:
                    threading.Thread(target=kill, args=(f"超过 {max_turns} 轮",), daemon=True).start()

    th = threading.Thread(target=read_out, daemon=True)
    th.start()
    te = threading.Thread(target=lambda: stderr_buf.append(proc.stderr.read()), daemon=True)
    te.start()
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(f"超时 {timeout} 秒")
    except BaseException:          # Ctrl-C / SIGTERM（main 里转成 SystemExit）：先杀 claude 再往上抛
        kill("执行器被打断")
        raise
    th.join(timeout=10)
    te.join(timeout=3)
    out["rc"] = proc.poll()
    if stderr_buf and stderr_buf[0].strip():
        log("stderr: " + _short(stderr_buf[0], 800))
    return out


def parse_final_json(text):
    """haiku 最后一行的 {"status","note"}；解析不出返回 None。"""
    for ln in reversed([l.strip() for l in (text or "").splitlines() if l.strip()]):
        m = re.search(r"\{.*\}", ln)
        if m:
            try:
                d = json.loads(m.group(0))
                if isinstance(d, dict) and "status" in d:
                    return d
            except ValueError:
                pass
    return None


# ---------- 收尾和核对 ----------
def go_home_and_sleep(log):
    env = {k: v for k, v in os.environ.items() if k != "PHONE_TASK_ID"}
    for argv in ([sys.executable, PH_REL, "key", "HOME"], [sys.executable, os.path.join("scripts", "unlock.py"), "--sleep"]):
        try:
            r = subprocess.run(argv, cwd=P.ROOT, env=env, capture_output=True, text=True, timeout=60)
            log(f"收尾 {' '.join(argv[1:])}: rc={r.returncode} {_short((r.stdout or r.stderr).strip(), 160)}")
        except Exception as e:  # noqa: BLE001
            log(f"收尾 {' '.join(argv[1:])} 出错：{type(e).__name__}: {e}")


def wake_phone(log=print):
    """收尾读屏前先确认屏幕亮着、没锁（haiku 想得久时屏幕会自己灭）。"""
    try:
        import unlock
        return unlock.ensure_unlocked(P.DEV)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        log(f"唤醒检查出错：{type(e).__name__}: {e}")
        return False


def final_shot(tid):
    path = G.task_path(tid, ".final.jpg")
    try:
        P.run(["screenshot", "--max-size", "800", "--format", "jpeg", "--quality", "60", "--output", path])
        return path
    except Exception:
        return ""


def independent_check(task, see=None, page=None, parse=None, title=None, prev_me="", prev_n=0):
    """执行器自己现场读屏：必须在会话页、标题等于任务的 chat、最后一条非系统消息是「我」且规范化后和任务文字完全一致。
    返回 (结论, 说明)：结论 True / False / None（None = 不在会话页，没法核）。"""
    import wx
    see = see or wx.see
    page = page or wx.page_type
    title = title or wx.chat_title
    parse = parse or (lambda d: wx.parse_chat(d, wx.kbd_shown())[1])
    d = see()
    if page(d) != "chat":
        return None, "收尾时不在会话页，没法独立再核"
    t = title(d)
    if G.norm_title(t) != G.norm_title(task["chat"]):
        return False, f"收尾时会话标题是「{t}」，不是「{task['chat']}」"
    ok, how, got = G.judge_sent(parse(d), task["text"], prev_me, prev_n)
    if ok:
        return True, f"独立读屏：会话「{t}」最后一条「我」与任务文字一致（{how}）"
    return False, f"独立读屏：{how}，读到 {len(got)} 字，要的是 {len(G.norm_text(task['text']))} 字"


def classify_send(task_state, final, claude, indep):
    """send 的最终 status。task_state 是闸门写的 state；final 是 haiku 的 {"status","note"}；indep 是 independent_check 的结论（True/False/None）。"""
    if task_state == "sent_verified":
        if indep is True:
            return "ok"
        if indep is None:
            return "gate_verified_only"
        return "sent_mismatch"
    if task_state == "sent_unverified":
        return "sent_unverified"
    if task_state == "sent_failed":
        return "sent_failed"
    if task_state == "sending":
        return "sent_unverified"
    if claude.get("killed", "").startswith("超时"):
        return "timeout"
    if claude.get("killed"):
        return "max_turns"
    if claude.get("subtype") == "error_max_budget_usd":
        return "budget"
    if final and final.get("status") == "blocked":
        return "blocked"
    return "not_sent"


# ---------- 主流程 ----------
@contextlib.contextmanager
def phone_lock(minutes, log, sleep=time.sleep):
    os.makedirs(G.TASK_DIR, exist_ok=True)
    deadline = time.time() + max(minutes, 1.0) * 60
    f = None
    try:
        while True:
            f = PC.try_lock(LOCK_PATH)    # 跨平台的非阻塞独占锁（macOS/Linux flock，Windows msvcrt）
            if f is not None:
                break
            if time.time() > deadline:
                break
            log("[排队] 另一个 phone_task 在用手机，等它")
            sleep(15)
        yield f is not None
    finally:
        if f is not None:
            f.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="kind", required=True)
    for kind in ("send", "run"):
        s = sp.add_parser(kind)
        if kind == "send":
            s.add_argument("--chat", required=True, help="会话名（要和会话页顶部标题一致）")
            g = s.add_mutually_exclusive_group(required=True)
            g.add_argument("--text")
            g.add_argument("--text-file")
            s.add_argument("--expect-hint", help="同名联系人的区分线索（聊天信息页上看得到的字，如备注）；有就在发之前进聊天信息页核对")
        else:
            s.add_argument("--goal", required=True)
        s.add_argument("--id")
        s.add_argument("--wait-screen-off", type=float, default=20.0, help="分钟，默认 20（再小也至少给 90 秒）")
        s.add_argument("--avoid-minutes", default=prconfig.get("phone.control.avoid_minutes", "") or "none", help="每小时避开的分钟，如 5-12（提前 4 分钟就不开始）；缺省取配置 phone.control.avoid_minutes，没配 = none（不避开）")
        s.add_argument("--model", default="haiku")
        s.add_argument("--max-turns", type=int, default=40)
        s.add_argument("--timeout", type=int, default=900)
        s.add_argument("--budget", type=float, default=1.0)
    a = ap.parse_args(argv)
    if a.kind == "send":
        PC.require_send("phone_task send")      # 替主人给真人发消息的总开关（phone.control.allow_send，缺省关）；没开退出码 7，不建任务文件
    if not P.DEV:
        PC.need_phone("phone_task")
    try:
        avoid = parse_avoid(a.avoid_minutes)
    except ValueError as e:
        print(e, file=sys.stderr)
        return EXIT["usage"]
    tid = a.id or f"{a.kind}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    try:
        G.task_path(tid)
    except G.TaskError as e:
        print(e, file=sys.stderr)
        return EXIT["usage"]
    if os.path.exists(G.task_path(tid)):
        print(f"任务 {tid} 已存在，不覆盖（新建一个 id）", file=sys.stderr)
        return EXIT["usage"]
    task = {"id": tid, "kind": a.kind, "created": G.now_iso(), "state": "approved"}
    if a.kind == "send":
        text = a.text if a.text is not None else open(a.text_file, encoding="utf-8").read().rstrip("\r\n")
        if not text.strip() or not a.chat.strip():
            print("--chat 和文字都不能为空", file=sys.stderr)
            return EXIT["usage"]
        task.update(chat=a.chat.strip(), text=text)
        if a.expect_hint and a.expect_hint.strip():
            task["expect_hint"] = a.expect_hint.strip()
    else:
        task.update(goal=a.goal)
    os.makedirs(G.TASK_DIR, exist_ok=True)
    log_path = G.task_path(tid, ".log")
    logf = open(log_path, "a", encoding="utf-8")

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        logf.write(line + "\n")
        logf.flush()
        print(line, file=sys.stderr, flush=True)

    t0 = time.time()
    res = {"id": tid, "kind": a.kind, "status": "failed", "sent": False, "state": None, "elapsed_s": 0, "cost_usd": 0.0, "turns": 0, "model": a.model,
           "evidence": "", "log": log_path, "note": "", "independent": ""}
    G.save_task(task)
    res["state"] = task["state"]
    os.makedirs(G.task_path(tid, ".shots"), exist_ok=True)
    log(f"任务 {tid}（{a.kind}）已建，等熄屏（最多 {a.wait_screen_off:g} 分钟，避开 {a.avoid_minutes}）")
    rc = EXIT["failed"]
    woke = False

    def on_term(signum, frame):      # kill / Ctrl-C：转成异常，让 finally 收尾，run_claude 会杀掉 claude
        raise SystemExit(128 + signum)
    for sg in SIGS:
        signal.signal(sg, on_term)
    try:
        with phone_lock(a.wait_screen_off, log) as got:
            if not got:
                res.update(status="screen_wait_timeout", note="排队超时：另一个 phone_task 一直占着手机")
                rc = EXIT["screen"]
            elif not wait_screen_off(a.wait_screen_off, avoid=avoid, log=log):
                res.update(status="screen_wait_timeout", note=f"{a.wait_screen_off:g} 分钟内没等到连续 2 次熄屏（亮屏可能是本人在用），没动手")
                rc = EXIT["screen"]
            else:
                woke = True
                try:
                    rc = run_task(a, tid, task, res, log)
                except Exception as e:  # noqa: BLE001
                    import traceback
                    log("执行出错：" + traceback.format_exc()[-1200:])
                    res.update(status="error", note=f"{type(e).__name__}: {e}")
                    rc = EXIT["failed"]
    finally:
        for sg in SIGS:    # 收尾期间不再被信号打断（再来一次 kill 会让下面的收尾和结果文件都落不下来）
            signal.signal(sg, signal.SIG_IGN)
        safe = settle_task(tid, a.kind, res, log)       # 先只动文件：核对状态、没发出去的置 not_sent；等闸门孤儿退出后才碰手机
        if woke and safe:
            wake_phone(log)
            fin = final_shot(tid)
            res["evidence"] = res["evidence"] or fin
            go_home_and_sleep(log)
        res["elapsed_s"] = round(time.time() - t0, 1)
        line = json.dumps(res, ensure_ascii=False)
        log("RESULT " + line)
        with open(G.task_path(tid, ".result.json"), "w", encoding="utf-8") as f:
            f.write(line)
        logf.close()
    print(line)
    return rc


def wait_gate_done(tid, timeout=90, sleep=time.sleep):
    """等闸门（phone_send.py，可能是被杀掉的 claude 留下的孤儿进程）放掉任务锁：拿到锁再放掉才算它跑完了。返回 True / False（超时）。"""
    t0 = time.time()
    while True:
        try:
            with G.task_lock(tid):
                return True
        except G.TaskError:
            if time.time() - t0 > timeout:
                return False
            sleep(2)


def settle_task(tid, kind, res, log, timeout=60, sleep=time.sleep):
    """收尾时核对任务文件：send 任务如果还是 approved（从没发出去，不管是等熄屏超时、claude 出错、本进程被杀），一律置为 not_sent，
    免得一个过期的 approved 任务躺着被别处误发；顺便以文件里的真实状态为准补全结果里的 state / sent。出错只记日志，不能挡住结果输出。
    读改写在任务锁里做：先等闸门（可能是被杀掉的 claude 留下的孤儿 phone_send.py）放掉锁，闸门还在跑就不写 not_sent（它可能马上就发出去）。
    返回 True：闸门不在跑，可以安全收尾手机（回桌面、熄屏）；False：闸门还占着任务锁，收尾手机会和它抢，别动手机。"""
    if kind != "send":
        return True
    got = False
    try:
        t0 = time.time()
        while True:
            try:
                with G.task_lock(tid):
                    got = True
                    t = G.load_task(tid, need=("id", "created", "state"))
                    if t["state"] == "approved":
                        G.set_state(t, "not_sent", f"执行器结束时仍未发出（{res.get('status')}）：{res.get('note', '')[:200]}")
                break
            except G.TaskError:
                if got or time.time() - t0 > timeout:
                    raise
                sleep(2)
    except Exception as e:  # noqa: BLE001
        log(f"收尾核对任务文件出错或闸门一直占着任务锁：{type(e).__name__}: {e}")
    try:
        t = G.load_task(tid, need=("id", "created", "state"))
        res["state"] = t["state"]
        if t["state"] in ("sent_verified", "sent_unverified"):
            res["sent"] = True
            res["evidence"] = res.get("evidence") or t.get("evidence", "")
            if res["status"] in ("failed", "error", "screen_wait_timeout"):     # 异常路径：消息其实已经发出，状态不能写成没发
                res["status"] = "gate_verified_only" if t["state"] == "sent_verified" else "sent_unverified"
        elif t["state"] == "sent_failed":
            res["sent"] = False
            res["evidence"] = res.get("evidence") or t.get("evidence", "")
            if res["status"] in ("failed", "error", "screen_wait_timeout"):
                res["status"] = "sent_failed"
        elif t["state"] == "sending" or not got:
            res["sent"] = None          # 不确定：闸门进程停在发送中，或还没退出
            if res["status"] in ("failed", "error", "screen_wait_timeout"):
                res["status"] = "sent_unverified"
            if not got:
                res["note"] = (res.get("note", "") + "；闸门进程还没退出，没动手机收尾，先看聊天里有没有这条").lstrip("；")
    except Exception as e:  # noqa: BLE001
        log(f"收尾读任务文件出错：{type(e).__name__}: {e}")
    return got


def run_task(a, tid, task, res, log):
    system = build_system(a.kind, tid, chat=task.get("chat"), goal=task.get("goal"), max_turns=a.max_turns)
    prompt = (f"开始。任务 id：{tid}。" + (f"把它发给「{task['chat']}」。" if a.kind == "send" else f"目标：{task['goal']}")
              + " 先自己检查再交，交时附上查了什么；最后一行输出 JSON。")
    cmd = build_cmd(a.kind, a.model, system, a.budget)
    log(f"起 claude -p（模型 {a.model}，上限 {a.max_turns} 轮 / {a.timeout} 秒 / ${a.budget}）")
    os.makedirs(shots_dir(tid), exist_ok=True)
    cl = run_claude(cmd, prompt, child_env(tid), tid, a.timeout, a.max_turns, log, G.task_path(tid, ".stream.jsonl"), cwd=shots_dir(tid))
    final = parse_final_json(cl["result"])
    res.update(cost_usd=round(cl["cost"], 4), turns=cl["turns"])
    note = (final or {}).get("note", "") or cl["result"][-200:]
    if a.kind == "run":
        status = ("timeout" if cl["killed"].startswith("超时") else "max_turns" if cl["killed"] else "budget" if cl["subtype"] == "error_max_budget_usd"
                  else "ok" if final and final.get("status") == "done" and cl["seen_result"] and not cl["is_error"]
                  else "blocked" if final and final.get("status") == "blocked" else "failed")
        t = G.load_task(tid, need=("id", "created", "state"))
        G.set_state(t, "done" if status == "ok" else "failed", f"{status}: {note}")
        res.update(status=status, state=t["state"], note=note)
        return EXIT["ok"] if status == "ok" else EXIT["failed"]
    # send：以任务文件里闸门写的状态为准，不信 haiku 自己说的。先等闸门（claude 被杀时可能留下孤儿 phone_send.py）跑完
    if not wait_gate_done(tid):
        log("警告：闸门进程 90 秒还没放掉任务锁，按现在文件里的状态算")
    t = G.load_task(tid)
    res["state"] = t["state"]
    indep, why = None, ""
    if t["state"] == "sent_verified":
        res["sent"] = True
        res["evidence"] = t.get("evidence", "")
        try:
            wake_phone(log)
            indep, why = independent_check(t, prev_me=(t.get("verify") or {}).get("prev_me", ""), prev_n=(t.get("verify") or {}).get("prev_n", 0))
        except Exception as e:  # noqa: BLE001
            indep, why = None, f"独立核对出错：{type(e).__name__}: {e}"
        res["independent"] = why
        log("独立核对：" + why)
    elif t["state"] == "sent_unverified":
        res["sent"] = True
        res["evidence"] = t.get("evidence", "")
    elif t["state"] == "sent_failed":       # 微信显示发送失败（红圈）：没发出去，也不许自动重发
        res["sent"] = False
        res["evidence"] = t.get("evidence", "")
        res["independent"] = "闸门看到气泡左边有红色感叹号（发送失败）：" + json.dumps((t.get("verify") or {}).get("delivery_detail", {}), ensure_ascii=False)
    elif t["state"] == "sending":
        res["sent"] = None
    status = classify_send(t["state"], final, cl, indep)
    if status in ("blocked", "timeout", "max_turns", "budget", "not_sent") and t["state"] == "approved":
        G.set_state(t, "not_sent", f"{status}: {note}")  # 没发出去：置为 not_sent，这个任务不能再发了
        res["state"] = "not_sent"
    res.update(status=status, note=note)
    return {"ok": EXIT["ok"], "gate_verified_only": EXIT["gate_verified_only"], "sent_unverified": EXIT["unsure"], "sent_mismatch": EXIT["unsure"], "sent_failed": EXIT["sent_failed"]}.get(status, EXIT["failed"])


if __name__ == "__main__":
    sys.exit(main())
