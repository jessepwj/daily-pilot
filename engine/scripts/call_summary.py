#!/usr/bin/env python3
"""call_summary：把一通通话录音整理成「决定与待办在最前」的总结文档，可选发通知（走 notifier；整理顺序：决定和待办最前）。

  PHONE_ID=main python3 scripts/call_summary.py --list [--day 2026-10-14]     列出当天的通话录音（有没有转写）
  PHONE_ID=main python3 scripts/call_summary.py 老陈                         按文件名关键词选一通，出总结（不发）
  PHONE_ID=main python3 scripts/call_summary.py latest --send                  最近一通，出总结并发通知
  PHONE_ID=main python3 scripts/call_summary.py 老陈 --pull                   录音还没在硬盘上：先拉取并转写再出总结
  选项：--hint "对方是老陈，做企业培训" 告诉脚本对方是谁（说话人标签靠不住，给一句话能大幅减少把双方认反）；--day D 指定哪天（默认关键词对应文件名里的日期，latest 取今天）；--no-llm 只出逐字稿（不调模型）；--out DIR 总结存到别处

流程：找录音 → 取转写（transcripts/日期.jsonl 里 file 对得上的行，去掉被标成丢弃的）→ claude -p（skel/llm.py，2026-10-15 起 MiniMax 只做转文字）按固定结构总结 → 存
<手机数据根>/reports/calls/<日期> <HH-MM> <名字>通话总结.md（正文 + 逐字稿附录）→ --send 时发成两条：正文一条、整份文档一条附件。
结构固定：决定与待办（最要紧）→ 一句话 → 对方 → 本人讲了什么 → 观点 → 疑点；逐字稿放附录。
注意：说话人标签（S1/S2、本人/他人）在通话里常混淆，总结按内容判断；转写有错字，拿不准的人名和数字写「转写为…」。
"""
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if "--phone" in sys.argv:                      # 要在 import devices 之前定好
    os.environ["PHONE_ID"] = sys.argv[sys.argv.index("--phone") + 1]
os.environ.setdefault("PHONE_ID", "main")      # 通话录音在主力机；不设也是主力机（devices.py 默认 main）
import devices  # noqa: E402
import daily_publish as pub  # noqa: E402
import notifier  # noqa: E402
import prconfig  # noqa: E402
import portable  # noqa: E402  跨平台小工具（临时目录、文件锁）

DISK = prconfig.path("paths.phones_root")         # <数据目录>/个人记录/手机
sys.path.insert(0, os.path.join(HERE, ".."))

PROMPT = """你在帮{owner_name}（本人{owner_tagline_part}）整理一通通话录音。下面是录音转写。

整理的优先级（必须照做）：最要紧的是「决定」和「以后要做的事」，其次才是具体聊了什么，最后才是细枝末节。

本人是谁（用来分清通话里谁是谁）：{owner_name}，称呼「{owner_call_name}」。{owner_bio}{hint}

读材料的规矩：
- 先判断角色：谁是本人、谁是对方，依据是称呼、各自介绍自己做什么、谁在提问谁在回答。判断结果写在输出最开头那行；材料实在看不出的，写「角色不确定」并在疑点里说明，不要硬判，更不要把双方的话混成一个人。
- 转写有错字，按上下文理解；人名、公司名、数字拿不准的写「转写为…」，不要硬改成看起来对的。
- 说话人标签（S1、S2、S3、「本人」「他人」）在通话里常混淆：同一个人可能被标成不同编号，本人的话也可能标成「他人」。一律按内容判断谁在说话（谁在问、谁在答、谁被称呼为「{owner_call_name}」），拿不准的说明不确定。
- 微信通话的行开头写「对方」「本方」「双方」的，是按原录音左右声道分的，比说话人标签可靠：对方=电话那头，本方=本人这边的麦克风（本人或坐在旁边的人），双方=两边的话被并成了一句，要按内容拆开理解。
- 只根据材料写，不编造；没有的就写没有。不要写验证码、密码、身份证号、银行卡号。手机号、邮箱可以写。
- 本人对着电脑语音输入、给 AI 下的指令不属于这通电话的内容，忽略。

输出 Markdown，按这个结构，不要开场白：

> 角色判断：本人 = 哪个编号或哪些话；对方 = 谁、做什么；依据一句话。（判错了整份都要重看，所以放在最前）

## 决定与待办（最要紧）
- **决定**：这通电话里本人和对方说定的事，每条一句话；只讨论、倾向、没结论的不算决定；没有就写「没有定下任何事」。
- **本人的待办**：本人答应要做的、打算做的，格式「做什么｜何时（没说就写未定）｜依据（哪一段）」；没有就写「通话里没有答应任何事」。
- **对方的待办（等对方）**：对方答应要做、本人要等的事，同上格式。
- **时间地点和提醒**：约好的时间、地点、截止日期；没有就省略这一条。

## 一句话
一两句话说清这通电话是谁打给谁、为了什么、结果如何。

## 对方是谁、想要什么
对方的身份、公司、背景、这次的诉求，原话里有依据的才写。

## 本人讲了什么
本人表达的立场、介绍的内容、回答的问题，分点写。

## 聊到的观点
双方有意思的判断和想法，每条一句话，标明是谁说的。

## 疑点
转写不清的地方、说话人可能混淆的地方、需要本人确认的事（最多 5 条）；没有就省略本节。

本人以前补充过的事实（用来认人认地方）：
{facts}

通话：{title}，{when}，约 {minutes} 分钟。

转写：
{lines}
"""


def base_dir():
    return os.path.join(DISK, devices.cur()["label"])


def find_calls(base, day=None):
    """当天（按文件名里的日期）的通话录音：audio/app_call、audio/call 下的文件。"""
    out = []
    for sub in ("app_call", "call", "call_rec"):
        for p in glob.glob(os.path.join(base, "audio", sub, "*")):
            m = re.search(r"_?(\d{8})(\d{6})\.\w+$", p) or re.search(r"(\d{4})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})", p)
            if not m:
                continue
            if m.lastindex == 2:
                d, t = m.group(1), m.group(2)
            else:
                d, t = "".join(m.groups()[:3]), "".join(m.groups()[3:])
            date = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            if day and date != day:
                continue
            out.append({"path": p, "name": os.path.basename(p), "date": date, "time": f"{t[:2]}:{t[2:4]}"})
    return sorted(out, key=lambda x: (x["date"], x["time"]))


def load_rows(base, date, name):
    path = os.path.join(base, "transcripts", f"{date}.jsonl")
    rows = []
    for ln in open(path, encoding="utf-8") if os.path.exists(path) else []:
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if name and name in (r.get("file") or ""):
            rows.append(r)
    return rows


def render_lines(rows):
    out = []
    for r in rows:
        if r.get("drop") or r.get("media"):
            continue
        who = r.get("who")
        spk = r.get("spk") or "?"
        side = r.get("side")     # 微信通话按左右声道分的（call_sides.py）：比说话人号可靠
        if side == "本方":
            tag = "本方（声纹认作本人）" if who == "本人" else "本方"
        elif side in ("对方", "双方"):
            tag = side + ("" if side == "对方" else "（两边的话并成了一句）")
        else:
            tag = f"{spk}（声纹认作本人）" if who == "本人" else spk
        out.append(f"{dt.datetime.fromtimestamp(r['t']):%H:%M:%S} {tag}：{r['text']}")
    return out


def pull_and_transcribe():
    env = dict(os.environ)
    subprocess.run([sys.executable, os.path.join(HERE, "capture_pull.py"), "--force"], env=env)
    py = os.path.join(HERE, "..", "asr", ".venv", "bin", "python")
    subprocess.run([py, "-W", "ignore", os.path.join(HERE, "audio_proc.py"), "--phone", devices.key()], env=env)


def send(body, doc_path, key):
    """发两条：总结正文（不含逐字稿）、整份文档附件（走 notifier：lark 发飞书，file 写进消息页并把文档拷进 outbox，none 只记日志）。"""
    if len(body) > 4000:
        body = body[:4000] + "\n\n（正文太长已截断，完整内容见附件）"
    r1 = notifier.send(body, key)
    r2 = notifier.send(f"附件：{os.path.basename(doc_path)}", key + "-file", files=[doc_path])
    return bool(r1.get("ok")), bool(r2.get("ok"))


def owner_fields():
    """提示词里的本人变量（owner.name / tagline / address_names / bio）；PROMPT 用 str.format 填，所以走 format 的参数。"""
    tag = prconfig.prompt_var("owner_tagline")
    return {"owner_name": prconfig.prompt_var("owner_name"), "owner_tagline_part": "，" + tag if tag else "",
            "owner_call_name": prconfig.prompt_var("owner_call_name"), "owner_bio": prconfig.prompt_var("owner_bio")}


def main():
    if {"-h", "--help"} & set(sys.argv[1:]):        # 2026-10-17：以前不认 --help，当成没给关键词，直接给最近一通出了总结（调了模型）
        print(__doc__)
        return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opt = lambda n: sys.argv[sys.argv.index(n) + 1] if n in sys.argv else None
    skip = {opt("--day"), opt("--out"), opt("--phone"), opt("--hint")}
    args = [a for a in args if a not in skip]
    base = base_dir()
    day = opt("--day")
    if "--list" in sys.argv:
        for c in find_calls(base, day or dt.date.today().isoformat()):
            n = len([r for r in load_rows(base, c["date"], c["name"]) if not r.get("drop")])
            print(f"{c['date']} {c['time']}  {c['name']}  转写 {n} 行" if n else f"{c['date']} {c['time']}  {c['name']}  还没转写")
        return
    key = args[0] if args else "latest"
    day = day or (dt.date.today().isoformat() if key == "latest" else None)
    calls = find_calls(base, day)
    if key != "latest":
        calls = [c for c in calls if key in c["name"]]
    if not calls and "--pull" in sys.argv:
        pull_and_transcribe()
        calls = find_calls(base, day)
        if key != "latest":
            calls = [c for c in calls if key in c["name"]]
    if not calls:
        sys.exit(f"硬盘上没找到通话录音（关键词 {key}，日期 {day or '不限'}）；录音还在手机上的话加 --pull")
    c = calls[-1]
    rows = load_rows(base, c["date"], c["name"])
    if not [r for r in rows if not r.get("drop")] and "--pull" in sys.argv:
        pull_and_transcribe()
        rows = load_rows(base, c["date"], c["name"])
    lines = render_lines(rows)
    if not lines:
        sys.exit("这通录音还没有转写（或转写里全是被丢弃的行）；加 --pull 先转写，或检查 audio_proc 日志")
    t0 = dt.datetime.fromtimestamp(min(r["t"] for r in rows))
    t1 = dt.datetime.fromtimestamp(max(r["end"] for r in rows))
    minutes = max(1, round((t1 - t0).total_seconds() / 60))
    title = re.sub(r"^(微信录音|通话录音)\s*|_\d{8}\d{6}.*$", "", c["name"]).strip() or c["name"]
    when = f"{c['date']} {t0:%H:%M}–{t1:%H:%M}"
    body = ""
    note = ""
    if "--no-llm" not in sys.argv:
        from skel import llm            # 理解骨架调模型的唯一入口（claude -p）；MiniMax 只做转文字，不再用来总结
        facts = pub.known_facts(pub.local_answers(base))
        hint = f"本次通话的补充说明（本人给的，以此为准）：{opt('--hint')}。" if opt("--hint") else ""
        wd = os.path.join(prconfig.path("paths.state_dir"), "call_summary_cwd")      # 没有项目 CLAUDE.md 的空目录
        os.makedirs(wd, exist_ok=True)
        res = llm.run("compose", PROMPT.format(facts=facts, title=title, when=when, minutes=minutes, lines="\n".join(lines), hint=hint, **owner_fields()), cwd=wd)
        if res.get("ok"):
            body = res["result"].strip()
        else:
            note = f"- **总结没出来**：claude -p 失败（{str(res.get('error'))[:160]}），下面只有逐字稿\n"
            print("总结失败：", res.get("error"), file=sys.stderr)
    head = (f"# 通话总结：{title}\n\n- **时间**：{when}，约 {minutes} 分钟\n- **录音文件**：`{c['path']}`\n"
            f"- **整理依据**：录音转写（MiniMax 只转文字）{'+ Claude 总结' if body else ''}。转写有错字，说话人标签偶尔混淆，已按内容判断；拿不准处已标出\n{note}\n")
    doc = head + (body + "\n\n" if body else "") + "## 附：逐字稿\n\n```\n" + "\n".join(lines) + "\n```\n"
    out_dir = opt("--out") or os.path.join(base, "reports", "calls")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{c['date']} {t0:%H-%M} {title}通话总结.md")
    open(path, "w", encoding="utf-8").write(doc)
    print(path)
    if "--send" in sys.argv:
        ok1, ok2 = send(head + body, path, f"call-summary-{c['date']}-{t0:%H%M}-{__import__('hashlib').md5(title.encode()).hexdigest()[:6]}")
        print("通知（" + notifier.kind() + "）：正文", "已发" if ok1 else "失败", "，附件", "已发" if ok2 else "失败")


if __name__ == "__main__":
    main()
