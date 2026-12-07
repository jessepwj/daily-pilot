#!/usr/bin/env python3
"""电脑线·理解（调模型）：把采集好的原料理解成「按工作段的线内摘要」。

步骤（规划 3 的「总分总」缩到线内一层）：
  1. 分段   脚本做（waves.py，不调模型）：本人在同一会话里连着说话的一段 = 一波，同会话 30 分钟没说话就断开；
            摘要里一个会话一段（几个说话很少的小会话凑成「零散小事」）。同一天重跑，段和时段永远一样。
  2. 逐段   每段一个模型（并行）：写规范的 9 项（含「AI 在等本人」「AI 答应要做、结果未见」）和每一波「做了什么」；
            对不上知识库、看不出结果、本人纠正或不满的，用 peek.py 回原文读。写完由 verify.repair_day 把引文逐字回正。
  3. 后台查漏  机器触发（心跳/定时/会话间/任务通知）引出的 AI 回复里，挑出有事要本人处理的；加上提了问没人答的 AskUserQuestion/ExitPlanMode
  4. 收口   拼成 摘要/日期.md：开头写覆盖到几点；总览 + 决定汇总 + 待办三块汇总 + 各段 + 后台 + 没拿到

每一步的输入输出都存在 <工作目录>/<日期>/ 下，哪一步坏了只重跑那一步（--stage）。模型调用走 run_llm，后端读配置 llm.pc_backend（旧环境变量 PCLINE_BACKEND 也认；现在只有 claude）。
用法：
  python3 understand.py 2026-10-14                    # 全部步骤（原料要先 collect）
  python3 understand.py 2026-10-14 --stage write --only S02,S05   # 只重跑某一步：pack / segment / write / waiting / assemble
  python3 understand.py 2026-10-15 --until 12:28      # 午间
"""
import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402
import portable  # noqa: E402
import prconfig  # noqa: E402  （lib 已经把 scripts/ 放进 sys.path 末尾）
import waves as waves_mod  # noqa: E402

CLAUDE = prconfig.tool("claude")
PY = prconfig.tool("python")
if not os.path.exists(PY or ""):    # 配置里的 python 不在（别的机器、Windows）：用正在跑这段代码的这个
    PY = sys.executable
PEEK = os.path.join(lib.PCLINE, "peek.py")
PY, PEEK = portable.bash_path(PY), portable.bash_path(PEEK)      # 放进 Bash(…:*) 授权前缀和提示词的命令：Windows 上用正斜杠（claude 用 git-bash 跑命令）
WORK = os.environ.get("PCLINE_WORK") or os.path.join(lib.STATE, "work")
SEG_MODEL, WRITE_MODEL, WRAP_MODEL = "sonnet", "sonnet", "sonnet"
RUN_LOG_PREFIXES = ("wiki/meta/", "wiki/reflections/", "wiki/log.md", "wiki/hot.md", "wiki/index.md")

SPEC = """\
【线内摘要规范】（写给骨架看，不是写给本人看：不润色、不省略细节，宁多勿漏）
每段写：
1. 时间和对象：这一段是哪个会话/哪个 AI；把材料里「实际时段」的每一波（W 编号、起止时间）都列出来，每一波一句话写做了什么。
2. 发生了什么：3 到 8 句，具体到事。
3. 候选决定：只放本人自己拍板的事——本人明确说了同意、定了、就这样、不要、按这个做、选了某个方案。附原话短引和出处（会话名 + 时间 + 消息编号）。
   这些不算：AI 自己的结论或立场、AI 提了方案而本人没回应、本人只是倾向或在讨论。本人反驳了 AI 的，写进「拿不准的地方」。
4. 候选待办和提醒（本人要做）：本人自己要做的事、约定「以后/明天/某事发生后」才做的事、要记得的提醒。写谁做、做什么、什么时候（没说就写「未说」），附原话和出处。
   本人对电脑 AI 下的当场指令不算（已经交出去了）；每天固定的闹钟不算。
   AI 给本人的建议、要求或提醒，而本人没有回应、没有认领的，不算本人的待办（它们放进下面的「AI 在等本人」）；这里只放本人自己说了要做、约定以后做、认领了的事。
5. AI 在等本人（kind=等本人）：AI 在回复里问了本人、请本人批准或拍板、请本人补材料，而本人之后没有回应（下一句话没有处理它，或之后再没说话）的事。
   写：会话名、AI 说这话的时间、在等什么、AI 原话短引（括号里标「AI」）。本人已经回应的不写。这类事最容易被忘，宁多勿漏。
6. AI 答应要做、结果未见：AI 说了它「接下来 / 等…之后 / 稍后」会做某事，而材料里看不出做了的。写：会话名、时间、答应了什么、AI 原话短引。已经看到结果的不写——「这些会话当天的后台回复」里已经报告了结果的，也算看到了；这类直接不列，不要写成一条再注明「已报告，不算未见」。
7. 出现的人：谁、凭什么这么判断、把握多大（确定 / 大概 / 猜的）。拿不准也写出猜测。
8. 拿不准的地方：转写或识别可能错的人名、数字，写「原文为…」，不硬改。
9. 可能和别的线有关的线索：比如「约了明天下午当面谈」「提到给某人转账」「让手机/眼镜做了什么」。
通用规矩：
- 指{owner_name}一律写「本人」，不写「我」（三条线合并时才分得清谁是谁）；摘要作者自己也不用「我」自称（写「摘要作者理解为…」）；引号里的原话保持原样。
- 引用本人的话（「」）必须逐字照抄原文：错字、口误、重复、标点都不改。要纠正或解释，写在引号外，例如「原文为…」。引文要短（40 字内），长的用「…」分成几小段，每小段仍逐字。
  本人的话带消息编号（m012）；引 AI 的话在括号里标「AI」；引用你深读时读到、而不在材料里的原文，括号里标「深读：会话ID前8位 HH:MM:SS」。
- 标点统一用中文全角（，。：；（）），尤其是小标题后的冒号和出处括号；代码、路径、英文名和原话引文里的保持原样。
- 机器发的（心跳、定时任务、会话间消息、值班机器人）不算本人做的事；验证码、身份证号、银行卡号（最多留尾号）、密钥、密码不写进摘要（手机号、邮箱可以写）；
  AI 自己开的浏览器窗口可能带本人信息，不进摘要正文（最多一句「AI 在浏览某类网站」）。
"""




# ───────────── 读原料 ─────────────

def load_raw(rawdir):
    def jl(name):
        p = os.path.join(rawdir, name)
        return lib.read_jsonl(p) if os.path.exists(p) and os.path.getsize(p) else []

    def js(name):
        p = os.path.join(rawdir, name)
        return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
    return {"human": jl("human.jsonl"), "replies": jl("replies.jsonl"), "machine": jl("machine.jsonl"), "sessions": js("sessions.json"),
            "spans": js("ai-spans.json"), "ego": jl("ego-visits.jsonl"), "presence": js("presence.json"), "appusage": jl("appusage.jsonl"),
            "vault": js("vault.json"), "checks": js("checks.json"), "manifest": js("manifest.json"),
            "bg_replies": jl("bg-replies.jsonl"), "pending_q": js("pending-questions.json") or []}


def hm(ep):
    return dt.datetime.fromtimestamp(ep).strftime("%H:%M")


def one_line(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def session_labels(raw):
    """会话 → 简号（C1.. Claude，X1.. Codex）+ 会话名。只给本人说过话的会话编号。"""
    lab, ci, xi = {}, 0, 0
    order = []
    root = {}   # Codex 长对话会换新 rollout 接着写：同一个根会话的几个线程算一个会话
    for k, s in raw["sessions"].items():
        if s.get("root_session"):
            root[k] = f"codex:{s['root_session']}"
    for h in raw["human"]:
        k = f"{h['tool']}:{h['session_id']}"
        k = root.get(k, k)
        if k not in lab:
            if h["tool"] == "claude":
                ci += 1
                lab[k] = {"short": f"C{ci}", "tool": "claude"}
            else:
                xi += 1
                lab[k] = {"short": f"X{xi}", "tool": "codex"}
            order.append(k)
    for k, v in lab.items():
        s = raw["sessions"].get(k, {})
        v["title"] = s.get("title") or s.get("title_in_transcript") or "(无名)"
        olds = [t for t in (s.get("previous_titles") or []) if t and t != v["title"]]
        if olds:
            v["title"] += "（曾名：" + " / ".join(olds[:3]) + "）"
        v["cwd"] = s.get("cwd")
        v["sid"] = k.split(":", 1)[1]
    return lab


def lab_key(raw, h):
    k = f"{h['tool']}:{h['session_id']}"
    r = raw["sessions"].get(k, {}).get("root_session")
    return f"codex:{r}" if r else k


def page_kind(rel):
    return "run" if rel.startswith(RUN_LOG_PREFIXES) or "/ingest-runs/" in rel else "content"


# ───────────── 打包：给智能体看的概览和各段材料 ─────────────

def build_overview(day, until, raw, lab, mid):
    L = []
    man = raw["manifest"]
    L.append(f"# 电脑线 {day} 概览\n窗口：{man['window']['from']} 到 {man['window']['effective_to']}" + (f"（午间，截到 {until}）" if until else "") + f"；采集于 {man['collected_at']}\n")
    ps = man.get("presence_sampler", {})
    L.append("## 覆盖情况\n- 本人发给 AI 的话：Claude + Codex 全拿（Claude 含排队发的）。\n"
             f"- 在电脑前（键鼠闲置、锁屏）：{'采样器 ' + str(ps['first'])[11:16] + ' 起有记录，共 ' + str(ps['samples']) + ' 分钟' if ps.get('samples') else '没有采样（采样器开始记之前）' + ('，只有系统记的前台软件区间' if man.get('platform', 'mac') == 'mac' else '')}。\n"
             f"- 前台软件：{lib.appusage_text(man)}。\n")
    L.append("## 会话清单（本人说过话的）\n简号 | 工具 | 会话名 | 目录 | 本人的话 | 首次–末次 | AI 干活分钟")
    stat = collections.defaultdict(lambda: [0, 1e18, 0])
    for h in raw["human"]:
        k = lab_key(raw, h)
        s = stat[k]
        s[0] += 1
        s[1] = min(s[1], h["ts"])
        s[2] = max(s[2], h["ts"])
    for k, v in lab.items():
        n, a, b = stat[k]
        mins = sum(e - s for s, e in raw["spans"].get(k, [])) / 60
        L.append(f"{v['short']} | {v['tool']} | {v['title']} | {(v['cwd'] or '').replace(lib.HOME, '~')[-34:]} | {n} | {hm(a)}–{hm(b)} | {mins:.0f}")
    L.append(f"\n## 本人的话（共 {len(raw['human'])} 条；编号供分段引用；每条截到 150 字，段里会给全文）")
    for h in raw["human"]:
        k = lab_key(raw, h)
        L.append(f"{mid[id(h)]} {h['hhmmss']} {lab[k]['short']} [{h['kind']}] {one_line(h['text'], 150)}")
    L.append("\n## 前台软件（每块是一段连续有软件在用的时间）")
    for b in raw["presence"].get("usage_blocks", []):
        L.append(f"{hm(b['s'])}–{hm(b['e'])} " + "、".join(f"{k} {v:.0f}分" for k, v in b["apps"].items()))
    if raw["presence"].get("blocks"):
        L.append("\n## 在电脑前（采样器）")
        for b in raw["presence"]["blocks"]:
            L.append(f"{hm(b['s'])}–{hm(b['e'])} 动过键鼠 {b['active_min']} 分" + (f"，其中 {b['ai_ctrl_min']} 分是软件在替人操作" if b["ai_ctrl_min"] else ""))
    L.append("\n## 浏览。本人窗口列标题；AI 窗口只列域名和次数")
    import ego as egomod
    for b in egomod.blocks(raw["ego"]):
        if b["who"] == "ai":
            L.append(f"{hm(b['s'])}–{hm(b['e'])} AI窗口 " + "、".join(f"{k}×{v}" for k, v in b["domains"].items()))
        else:
            tag = "本人" if b["who"] == "human" else "未分(多为登录跳转)"
            L.append(f"{hm(b['s'])}–{hm(b['e'])} {tag} " + "、".join(f"{k}×{v}" for k, v in b["domains"].items()) + " 标题:" + "；".join(one_line(t, 36) for t in b["titles"][:4]))
    v = raw["vault"]
    L.append("\n## 知识库当天变化")
    if v.get("enabled") is False:
        L.append("（没有接知识库，这一项不读。）")
    else:
        L.append(f"提交 {v['stats']['commits']} 次（其中批量改动 {v['stats']['bulk']} 次：" + "；".join(f"{hm(c['ts'])} {c['subject'][:30]}（{c['files']}个文件）" for c in v["bulk_commits"]) + f"），碰到 {v['stats']['pages_touched']} 页，新增 {v['stats']['new_pages']} 页，未提交 {v['stats']['uncommitted']} 页。")
        L.append("### log.md 当天条目")
        for e in v["log_entries"]:
            L.append("- " + one_line(e["text"], 240))
        content = [p for p in v["pages"] if page_kind(p["path"]) == "content"]
        runs = [p for p in v["pages"] if page_kind(p["path"]) == "run"]
        L.append(f"### 内容页（{len(content)} 页）")
        for p in content[:60]:
            L.append(f"- {'新增' if p['new'] else '改'} +{p['add']}/-{p['del']} {p['path'][5:]}" + (f" 〈{p['title']}〉" if p.get("title") else ""))
        L.append(f"### 自动化流水页 {len(runs)} 页（运行记录，不逐个列）")
        unc = [u for u in v["uncommitted"] if page_kind(u["path"]) == "content"]
        if unc:
            L.append("### 未提交的内容页改动")
            for u in unc[:30]:
                L.append(f"- {hm(u['mtime'])} {u['path'][5:]}" + (f" 〈{u['title']}〉" if u.get("title") else ""))
    L.append("\n## AI 在后台（不是本人做的）")
    cnt = collections.Counter((m["tool"], m["kind"], m.get("label", "")[:24]) for m in raw["machine"])
    for (tool, kind, label), n in cnt.most_common(18):
        L.append(f"- {tool} {kind} {label} ×{n}")
    return "\n".join(L) + "\n"


def seg_title(seg, lab):
    if seg["pooled"]:
        return f"零散小事（{len(seg['keys'])} 个会话）"
    return lab.get(seg["keys"][0], {}).get("title", "(无名)")


BG_PER_SESSION = 8      # 每个会话最多给模型看几条后台回复（取最晚的）


def tail_line(s, head=320, tail=620):
    """AI 回复的头尾：提问、请批准、「接下来我会…」多半在结尾，所以结尾给得比开头多。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= head + tail + 20 else s[:head] + " …… " + s[-tail:]


def merge_windows(ws):
    out = []
    for lo, hi in sorted(ws):
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def build_segment_pack(day, seg, waves, raw, lab, mid, mid_rev):
    """一段的材料：实际时段 + 本人的话全文 + 对应 AI 回复 + 这些时段里的机器触发、前台软件、浏览、知识库提交。"""
    wmap = {w["id"]: w for w in waves}
    mine = [wmap[i] for i in seg["wave_ids"]]
    wave_of = {m: w["id"] for w in mine for m in w["message_ids"]}
    L = [f"# 段 {seg['id']}：{seg_title(seg, lab)}\n"]
    L.append("## 实际时段（脚本按本人发话切的，不要改；写 META 的 waves 时每一波给一句「做了什么」）")
    for w in mine:
        v = lab[w["key"]]
        L.append(f"- {w['id']} {w['s_hm']}–{w['e_hm']}  {len(w['message_ids'])} 句  {v['short']}《{v['title']}》")
    L.append("\n## 本人的话（原文全文，按时间）")
    replies_by_to = collections.defaultdict(list)
    for r in raw["replies"]:
        replies_by_to[(r["tool"], r["session_id"], round(r["to_ts"], 3))].append(r)
    sess_used = collections.OrderedDict()
    for m in seg["message_ids"]:
        h = mid_rev[m]
        k = lab_key(raw, h)
        sess_used[k] = lab[k]
        L.append(f"\n### {m} {h['hhmmss']} {wave_of[m]} {lab[k]['short']}《{lab[k]['title']}》[{h['kind']}]" + (" （内容被截断）" if h.get("truncated") else ""))
        L.append(h["text"])
        for r in replies_by_to.get((h["tool"], h["session_id"], round(h["ts"], 3)), []):
            L.append(f"> AI 这一轮最后的回复（{lib.hhmmss(r['ts'])}，头尾，结尾更长）：{tail_line(r['text'])}")
    L.append("\n## 各会话的收尾状态（判断「AI 在等本人」「AI 答应要做」用）")
    last_h, last_r = {}, {}
    for h in raw["human"]:
        k = lab_key(raw, h)
        last_h[k] = max(last_h.get(k, 0), h["ts"])
    for r in raw["replies"]:
        k = lab_key(raw, r)
        last_r[k] = max(last_r.get(k, 0), r["ts"])
    for k, v in sess_used.items():
        lh, lr = last_h.get(k), last_r.get(k)
        note = "AI 回复之后本人没再说话" if lr and lr > lh else "本人最后一句之后 AI 没有最终回复（可能还在干活或被打断）"
        L.append(f"- {v['short']}《{v['title']}》本人最后一句 {lib.hhmmss(lh)}；AI 最后一次回复 {lib.hhmmss(lr) if lr else '无'}；{note}")
    bg_by = collections.defaultdict(list)
    for r in raw["bg_replies"]:
        bg_by[lab_key(raw, r)].append(r)
    if any(bg_by.get(k) for k in sess_used):
        L.append("\n## 这些会话当天的后台回复（心跳/任务通知/会话间消息引出的 AI 回复，本人不一定看到；AI 答应的事在这里报告了结果的，就不算「结果未见」）")
        for k, v in sess_used.items():
            rs = sorted(bg_by.get(k, []), key=lambda r: r["ts"])
            if not rs:
                continue
            L.append(f"### {v['short']}《{v['title']}》后台回复 {len(rs)} 条" + (f"（只列最后 {BG_PER_SESSION} 条）" if len(rs) > BG_PER_SESSION else ""))
            for r in rs[-BG_PER_SESSION:]:
                L.append(f"- {r.get('hhmmss') or lib.hhmmss(r['ts'])} [{r.get('label') or r.get('trigger') or ''}] {tail_line(r['text'], 120, 360)}")
    L.append("\n## 可回原文的会话（用 peek.py，命令见任务说明）")
    for k, v in sess_used.items():
        L.append(f"- {v['short']}《{v['title']}》工具={v['tool']} 会话ID={v['sid'][:8]}")
    wins = merge_windows([(w["s"] - 600, w["e"] + 1800) for w in mine])

    def inw(t):
        return any(lo <= t <= hi for lo, hi in wins)
    L.append("\n## 这些时段里的机器触发（不是本人）")
    ms = [m for m in raw["machine"] if inw(m["ts"])]
    for (tool, kind, label), n in collections.Counter((m["tool"], m["kind"], m.get("label", "")[:26]) for m in ms).most_common(10):
        L.append(f"- {tool} {kind} {label} ×{n}")
    L.append("\n## 这些时段里的前台软件")
    for lo, hi in wins:
        for u in raw["appusage"]:
            s_, e_ = max(u["s"], lo), min(u["e"], hi)
            if e_ - s_ >= 120:
                L.append(f"- {hm(s_)}–{hm(e_)} {u['name']}")
    L.append("\n## 这些时段里的浏览（本人窗口标题；AI 窗口不展开）")
    import ego as egomod
    for b in egomod.blocks([v for v in raw["ego"] if inw(v["ts"])]):
        L.append(f"- {hm(b['s'])} {'AI窗口 ' + '、'.join(b['domains']) if b['who'] == 'ai' else '本人 ' + '、'.join(b['domains']) + ' ' + '；'.join(one_line(t, 30) for t in b['titles'][:3])}")
    if raw["vault"].get("enabled") is False:
        return "\n".join(L) + "\n"
    L.append("\n## 这些时段里的知识库提交")
    for c in raw["vault"]["commits"]:
        if inw(c["ts"]) or inw(c["ts"] - 1800):
            L.append(f"- {hm(c['ts'])} {c['subject'][:80]}（{c['files']}个文件）")
    L.append(f"\n（全天的知识库变化、log.md 条目在 {os.path.join(WORK, day, 'overview.md')} 的最后几节；要核对时 Read 它。）")
    return "\n".join(L) + "\n"


# ───────────── 调 claude -p ─────────────

def clean_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "__CF", "SENTRY")) and k not in ("AI_AGENT", "BAGGAGE")}
    env["PATH"] = os.pathsep.join(d for d in (prconfig.child_path(only=("~/.local/node/bin", "~/.local/npm-global/bin")), env.get("PATH", os.defpath)) if d)       # 空的不拼进去（空项 = 当前目录）
    env.setdefault("LANG", "zh_CN.UTF-8")
    return env


def run_claude(prompt, model, effort="medium", tools=("Read", "Grep", "Glob"), peek=False, timeout=1200, log=None, name=None):
    allowed = list(tools) + ([f"Bash({PY} -I {PEEK}:*)"] if peek else [])
    os.makedirs(WORK, exist_ok=True)
    cmd = [CLAUDE, "-p", "--model", model, "--effort", effort, "--no-session-persistence", "--output-format", "json",
           "--settings", '{"disableAllHooks":true}', "--allowedTools", *allowed, *(["--add-dir", lib.VAULT] if lib.VAULT_ON else []), "--add-dir", WORK]
    if name:
        cmd += ["--name", name]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_env(), cwd=WORK, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"超时 {timeout}s"}
    out = r.stdout.strip()
    try:
        d = json.loads(out)
    except Exception:
        return {"ok": False, "error": "输出不是 JSON", "stdout": out[:500], "stderr": r.stderr[:500]}
    res = {"ok": not d.get("is_error"), "text": d.get("result", ""), "cost": d.get("total_cost_usd"), "secs": round(time.time() - t0, 1),
           "turns": d.get("num_turns"), "denials": d.get("permission_denials")}
    if log:
        lib.write_json(log, {**res, "model": model, "prompt_chars": len(prompt)})
    return res


BACKEND = str(prconfig.get("llm.pc_backend", "claude") or "claude")       # 配置 llm.pc_backend（旧环境变量 PCLINE_BACKEND 也认，prconfig 里映射）


def run_llm(prompt, model, **kw):
    """调模型的统一入口。后端可切：现在只有 claude（claude -p）；以后换 Codex（codex exec）只改这里，提示词和各步不动。"""
    if BACKEND == "claude":
        return run_claude(prompt, model, **kw)
    raise NotImplementedError(f"电脑线的模型后端 {BACKEND}（llm.pc_backend）还没接，目前只有 claude；把 llm.pc_backend 改回 claude（电脑线暂时不支持 Codex）")


def extract_json(text):
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    s = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(s)


# ───────────── 各步 ─────────────

WRITE_PROMPT = """\
你是「个人记录·电脑线」的线内摘要作者。下面是本人（{owner_name}）这一天在这台电脑（{platform}）上的一个工作段（一个会话当天的几波对话原文，小会话凑成的「零散小事」则是几个会话；另有同时段的软件/浏览/知识库活动）。
工作段和每一波的起止时间是脚本定的，你只写内容。请按规范写这一段的线内摘要。写给骨架看，宁多勿漏，不润色。

{spec}

【按需深读】{kb_first}只有这几种情况才回会话原文：
 ① 本人说了「定了、以后、不要、记住」这类话，而{kb_miss}；
 ② 本人提了要求，但看不出结果；
 ③ 本人纠正 AI 或表达不满；
 ④ 要判断「AI 在等本人」「AI 答应要做」时，AI 回复被截断、看不全的。
回原文用这个命令（只读）：
  {py} -I {peek} claude <会话ID前8位> --at HH:MM:SS --day {day} [--before 4] [--after 10]
  {py} -I {peek} codex <线程ID前8位> --at HH:MM:SS --day {day}
  {py} -I {peek} claude <会话ID前8位> --grep 关键词 --day {day}
{kb_read}读过的原文，在最后一项「深读记录」里写：读了哪个会话的几点、为什么、读到什么。没读就写「无」。

【输出格式】只输出下面这个 Markdown，不要前言后语：

## {{HH:MM}}–{{HH:MM}} {{段标题（15 字内，说清做什么）}}
- **时间和对象**：…（每一波一行：W 编号 起止 做了什么）
- **发生了什么**：…
- **候选决定**：
  1. …「原话短引，逐字」（会话名 HH:MM:SS，消息编号）
  （没有就写：无）
- **候选待办和提醒（本人要做）**：
  1. 谁做 / 做什么 / 什么时候（空就写「未说」）…「原话」（出处，消息编号）
  （没有就写：无）
- **AI 在等本人（kind=等本人）**：
  1. 会话名 HH:MM：AI 在等什么…「AI 原话」（AI，会话名 HH:MM:SS）
  （没有就写：无）
- **AI 答应要做、结果未见**：
  1. 会话名 HH:MM：AI 答应…「AI 原话」（AI，会话名 HH:MM:SS）
  （没有就写：无）
- **出现的人**：…（没有就写：无）
- **拿不准的地方**：…（没有就写：无）
- **线索（可能和别的线有关）**：…（没有就写：无）
- **深读记录**：…

最后一行另起，输出这一行机器可读的元数据（不要放进代码块）：
META: {{"id":"{seg_id}","imp":0到3的整数(3=当天核心 2=要紧 1=普通 0=噪音),"decisions":候选决定条数,"todos":候选待办条数,"waiting":等本人条数,"promised":答应未见条数,"deep_reads":深读次数,"waves":{{"W01":"这一波做了什么（20字内，具体）", …每一波都要写}}}}

下面是本段的材料：

"""

WAIT_PROMPT = """\
你是「个人记录·电脑线」的后台查漏员。下面是今天「机器触发」（心跳、定时任务、会话间消息、后台任务通知）引出的 AI 回复里，带有「请本人…/等本人…/告警/失败」这类字样的一批。
这些都是 AI 在后台自己干活时写的，本人当时不一定看到。请挑出其中**真的有事要本人处理**的：告警、AI 在等本人拍板或批准、AI 请本人补材料、需要本人动手的事。
不要放：例行汇报（一切正常、已完成、无变化）、AI 自己能处理的、已经在回复里说明解决了的。同一件事在几条回复里重复出现，只留最后一次（时间最晚的）。

只输出一个 JSON：{{"items":[{{"i":编号,"time":"HH:MM","session":"会话名","what":"要本人做什么/拍板什么（一句话，具体）","quote":"AI 原话短引（逐字，40 字内）","kind":"告警|等拍板|等批准|请补材料|其他"}}]}}，没有就 {{"items":[]}}。

材料：

"""

WRAP_PROMPT = """\
你是「个人记录·电脑线」的收口员。下面是今天各工作段的线内摘要（已写好），最后附了后台查漏员挑出的「后台里要本人处理的事」。请写这三样，只输出这三样：

一、「总览」：5 到 10 行，写当天在电脑上主要做了什么、哪几件事最重要、本人拍板了什么、什么还挂着。写事，带编号（S01…）指回各段。指{owner_name}一律写「本人」，不写「我」。
二、「候选决定汇总」：把各段的候选决定去重合并成一张清单，只放本人自己拍板的（AI 的结论、倾向、偏建议口吻的话、没有本人回应的 AI 提议都不放；各段里自己标了「倾向」「拿不准」的也不放）。每条保留原话短引（逐字，不改错字）和出处，注明在哪一段（S 编号）。同一件事在几段出现的合成一条。
三、「候选待办和提醒汇总」：分三块（小标题照写），各段的相应条目去重合并，保留原话短引和出处、段号；每块里没有就写「无」：
  ### 本人要做的
  ### AI 在等本人（kind=等本人）   ← 把各段的「AI 在等本人」和后台查漏员挑出的事并在一起（后台来的在条目开头标「后台」），带会话名和时间。
      并之前先对照全天各段：本人后来已经在别的会话或别的时间回应过（同意了、做了、回答了）的，不要列；拿不准有没有回应的才列，并写明「本人 HH:MM 可能已回应」
  ### AI 答应要做、结果未见

清单里只写要列的条目，不写取舍说明或推理过程（决定不列的就不要写出来，也不要在条目里写「不列」「自注」之类）。

输出格式（Markdown，只输出这个）：

## 总览
…

## 候选决定汇总
1. …

## 候选待办和提醒汇总
### 本人要做的
1. …
### AI 在等本人（kind=等本人）
1. …
### AI 答应要做、结果未见
1. …

下面是各段摘要：

"""

def stage_pack(day, until, rawdir, wd):
    raw = load_raw(rawdir)
    lab = session_labels(raw)
    mid, mid_rev = {}, {}
    for i, h in enumerate(raw["human"], 1):
        mid[id(h)] = f"m{i:03d}"
        mid_rev[f"m{i:03d}"] = h
    ov = build_overview(day, until, raw, lab, mid)
    os.makedirs(wd, exist_ok=True)
    open(os.path.join(wd, "overview.md"), "w", encoding="utf-8").write(ov)
    lib.write_json(os.path.join(wd, "messages.json"), {m: {"ts": h["ts"], "tool": h["tool"], "session_id": h["session_id"], "kind": h["kind"],
                                                         "hhmmss": h["hhmmss"], "title": h.get("session_title")} for m, h in mid_rev.items()})
    lib.write_json(os.path.join(wd, "labels.json"), lab)
    return raw, lab, mid, mid_rev, ov


def run_cost(wd):
    """本次运行里 claude -p 调用的花费（total_cost_usd）合计：分段写 + 后台查漏 + 收口。
    整跑开头 clean_work 会清掉上次的调用记录，所以只算这一次；单步补跑（--stage）的会累加进来。
    run.log 的「理解」和覆盖说明的 summary.cost_usd 都用它，是同一个口径。"""
    parts = {"segments": 0.0, "waiting": 0.0, "wrap": 0.0}
    if os.path.isdir(wd):
        for f in os.listdir(wd):
            if not f.endswith(".call.json"):
                continue
            key = "waiting" if f == "wait.call.json" else "wrap" if f == "wrap.call.json" else "segments"
            try:
                parts[key] += json.load(open(os.path.join(wd, f), encoding="utf-8")).get("cost") or 0
            except Exception:
                pass
    return {"total": round(sum(parts.values()), 2), **{k: round(v, 2) for k, v in parts.items()}}


COST_NOTE = "本次运行里 claude -p 调用的 total_cost_usd 合计：分段写 + 后台查漏 + 收口（cost_parts 分开列）；采集、清单、覆盖、引文核对是脚本，不花钱"


def clean_work(wd):
    """整跑一遍之前清掉上次留下的段文件（段数每次可能不同，旧的会混进核对和费用统计）。"""
    if not os.path.isdir(wd):
        return
    for f in os.listdir(wd):
        if re.match(r"^S\d+(\.pack)?\.md$|^S\d+\.call\.json$", f) or f in ("segments.json", "metas.json", "verify.json", "write.results.json",
                                                                          "wrap.call.json", "wait.call.json", "wait.json", "repair.json"):
            os.remove(os.path.join(wd, f))


def stage_segment(wd, raw, lab):
    """工作段由脚本切（waves.py），不调模型：同一天重跑结构永远一样。"""
    waves, segs = waves_mod.build(raw)
    for s in segs:
        s["title"] = seg_title(s, lab)
        s["sessions"] = [lab[k]["short"] for k in s["keys"] if k in lab]
    doc = {"segments": segs, "waves": waves}
    lib.write_json(os.path.join(wd, "segments.json"), doc)
    return doc


def fix_heading(md, seg):
    """第一行标题的时间用脚本定的；零散小事的标题也由脚本定。"""
    lines = md.strip().split("\n")
    title = ""
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            t = re.sub(r"^##\s*", "", ln)
            t = re.sub(r"^S\d{2}\s*", "", t)
            t = re.sub(r"^\d{1,2}:\d{2}\s*[–\-~—]\s*\d{1,2}:\d{2}\s*", "", t).strip()
            title = t
            del lines[i]
            break
    if seg["pooled"] or not title:
        title = seg["title"]
    body = "\n".join(lines).lstrip("\n")
    body = re.sub(r"^(\s*- \*\*[^*\n]+\*\*):", r"\1：", body, flags=re.M)     # 小标题后的冒号统一全角
    return f"## {seg['start']}–{seg['end']} {title}\n" + body + "\n"


NEED_MARKS = ("候选决定", "候选待办", "AI 在等本人", "AI 答应要做")


def write_one(day, wd, seg, doc, raw, lab, mid, mid_rev):
    pack = build_segment_pack(day, seg, doc["waves"], raw, lab, mid, mid_rev)
    open(os.path.join(wd, f"{seg['id']}.pack.md"), "w", encoding="utf-8").write(pack)
    kb = ({"kb_first": "先拿本段的话去对知识库（段材料末尾有同时段提交；全天概览里有 log.md 条目和内容页）。", "kb_miss": "知识库里找不到对应记录",
           "kb_read": f"知识库页面可以直接 Read（路径前面加 {lib.VAULT}/）。"} if lib.VAULT_ON else
          {"kb_first": "", "kb_miss": "材料里看不出有没有落实", "kb_read": ""})
    prompt = WRITE_PROMPT.format(spec=prconfig.fill_owner(SPEC), owner_name=prconfig.owner_name(), platform=plat.label(), py=PY, peek=PEEK, day=day, seg_id=seg["id"], **kb) + pack
    res = {}
    for attempt in (1, 2):
        res = run_llm(prompt, WRITE_MODEL, effort="medium", peek=True, timeout=1500, log=os.path.join(wd, f"{seg['id']}.call.json"), name=f"电脑线-{seg['id']}")
        if res["ok"] and all(k in res["text"] for k in NEED_MARKS):
            open(os.path.join(wd, f"{seg['id']}.md"), "w", encoding="utf-8").write(fix_heading(res["text"], seg))
            return {"id": seg["id"], "ok": True, "cost": res.get("cost"), "secs": res.get("secs")}
    return {"id": seg["id"], "ok": False, "error": json.dumps(res, ensure_ascii=False)[:300]}


def stage_write(day, wd, doc, raw, lab, mid, mid_rev, workers=4, only=None):
    todo = [s for s in doc["segments"] if not only or s["id"] in only]
    results = []
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(write_one, day, wd, s, doc, raw, lab, mid, mid_rev) for s in todo]
        for f in futs:
            results.append(f.result())
    lib.write_json(os.path.join(wd, "write.results.json"), results)
    return results


CUE_RE = re.compile(r"请本人|需要本人|等本人|待本人|本人(?:确认|批准|拍板|决定|补|回复|处理)|请你(?:确认|批准|决定|拍板|补|回复)|需要你|等你|请确认|请批准|请回复|拍板|告警|报警|异常|失败|阻塞|卡住|人工|是否同意|要不要|你来定|你决定|请补")


def stage_waiting(day, wd, raw):
    """后台里有没有要本人处理的事：机器触发（心跳/定时/会话间/任务通知）引出的 AI 回复里挑 + AskUserQuestion/ExitPlanMode 提了没人答的。"""
    cands = {}
    for r in raw["bg_replies"]:
        if not CUE_RE.search(r["text"]):
            continue
        key = (r["tool"], r["session_id"], _norm_text(r["text"])[:80])
        cands[key] = r                      # 同会话同样的话只留最后一次
    cands = sorted(cands.values(), key=lambda r: r["ts"])[-50:]
    items = []
    if cands:
        L = []
        for i, r in enumerate(cands, 1):
            L.append(f"[{i}] {r['hhmmss']} {r['tool']}《{r.get('session_title') or ''}》触发={r['trigger']}/{(r.get('label') or '')[:30]}\n{one_line(r['text'], 1200)}")
        res = run_llm(WAIT_PROMPT + "\n\n".join(L), "sonnet", effort="medium", tools=("Read",), timeout=900, log=os.path.join(wd, "wait.call.json"), name="电脑线-后台查漏")
        if res["ok"]:
            try:
                for it in extract_json(res["text"]).get("items", []):
                    i = int(it.get("i", 0))
                    src = cands[i - 1] if 1 <= i <= len(cands) else None
                    it["tool"], it["session_id"] = (src["tool"], src["session_id"]) if src else (None, None)
                    it["origin"] = "后台"
                    items.append(it)
            except Exception as e:  # noqa: BLE001
                items.append({"kind": "其他", "what": f"后台查漏员的输出解析失败（{e}），候选原文见原料 bg-replies.jsonl", "origin": "后台", "time": "", "session": "", "quote": ""})
        else:
            items.append({"kind": "其他", "what": "后台查漏员调用失败，候选原文见原料 bg-replies.jsonl", "origin": "后台", "time": "", "session": "", "quote": ""})
    for q in raw["pending_q"]:
        items.append({"time": lib.hhmmss(q["ts"])[:5], "session": q.get("session_title") or "", "tool": q["tool"], "session_id": q["session_id"], "origin": "提问未答",
                      "kind": "等拍板" if q["name"] == "AskUserQuestion" else "等批准", "what": f"AI 用 {q['name']} 提了问/计划，到窗口尾本人没有回答", "quote": one_line(q["text"], 120)})
    lib.write_json(os.path.join(wd, "wait.json"), items)
    return items


def _norm_text(s):
    return re.sub(r"\s+", "", s or "")


def read_meta(md):
    m = re.search(r"^META:\s*(\{.*\})\s*$", md, re.M)
    try:
        return json.loads(m.group(1)) if m else {}
    except Exception:
        return {}


def summary_path(day):
    return os.path.join(lib.PC_BASE, "摘要", f"{day}.md")


def fallback_summary(day, until, raw, why):
    """理解阶段整体失败时的兜底：照实说没理解成功，把本人的话按时间列出来，骨架至少能读到原话。"""
    now = dt.datetime.now().timestamp()
    covered_to = until or ("24:00" if lib.window(day)[1] <= now else hm(now))
    L = [f"---\ntype: summary\nline: 电脑\ndate: {day}\ncovered_from: \"00:00\"\ncovered_to: \"{covered_to}\"\ngenerated_at: \"{lib.iso(now)}\"\nstatus: not_understood\n---\n",
         f"# 电脑线线内摘要 {day}（未理解）", f"覆盖：{day} 00:00 到 {covered_to}。**这一天的理解没有成功**：{why}。下面是本人发给 AI 的全部话（原文），骨架可直接读；原料在 电脑/原料/{day}/。", ""]
    for h in raw["human"]:
        L.append(f"- {h['hhmmss']} [{h['tool']}《{(h.get('session_title') or '')[:20]}》{h['kind']}] {one_line(h['text'], 400)}")
    out = summary_path(day)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return out



def drop_unlisted(md):
    """收口员有时把「这条不列」的推理也写进清单；含「不列」的条目（连同缩进的子行）整条去掉。"""
    out, skip = [], False
    for line in md.split("\n"):
        if re.match(r"^\d+\.\s", line):
            skip = "不列" in line
        elif line and not line.startswith((" ", "\t")):
            skip = False
        if skip and (re.match(r"^\d+\.\s", line) or line.startswith((" ", "\t"))):
            continue
        out.append(line)
    return "\n".join(out)


def renumber(md):
    """收口员写汇总清单时偶尔重号（出现过两个「20.」）：「候选…汇总」两节里顶格的编号条目按顺序重排（每个小标题下重新数），嵌套的不动。"""
    out, n, in_list = [], 0, False
    for line in md.split("\n"):
        if line.startswith("#"):
            n = 0
            if line.startswith("## "):
                in_list = line.startswith("## 候选")
        m = re.match(r"^(\d+)\.(\s)", line) if in_list else None
        if m:
            n += 1
            line = f"{n}.{m.group(2)}" + line[m.end():]
        out.append(line)
    return "\n".join(out)


def waiting_md(items):
    L = []
    for i, it in enumerate(items, 1):
        L.append(f"{i}. {it.get('time', '')} 《{it.get('session', '')}》（{it.get('origin', '后台')}·{it.get('kind', '')}）{it.get('what', '')}"
                 + (f"「{it['quote']}」（AI）" if it.get("quote") else ""))
    return "\n".join(L) if L else "（无）"


def stage_assemble(day, until, wd, rawdir, raw, lab, doc):
    segs = doc["segments"]
    parts, metas = [], {}
    for s in segs:
        p = os.path.join(wd, f"{s['id']}.md")
        if os.path.exists(p):
            md = open(p, encoding="utf-8").read()
            metas[s["id"]] = read_meta(md)
            parts.append((s, re.sub(r"^META:.*$", "", md, flags=re.M).strip()))
        else:
            parts.append((s, f"## {s['start']}–{s['end']} {s['title']}\n（这一段的理解没有成功，原话见原料 human.jsonl，编号 {', '.join(s['message_ids'])}）"))
    body = "\n\n".join(f"<!-- {s['id']} -->\n" + re.sub(r"^## ", f"## {s['id']} ", md, count=1) for s, md in parts)
    wp = os.path.join(wd, "wait.json")
    waiting = json.load(open(wp, encoding="utf-8")) if os.path.exists(wp) else []
    wrap_in = prconfig.fill_owner(WRAP_PROMPT) + body + "\n\n【后台查漏员挑出的「后台里要本人处理的事」】\n" + waiting_md(waiting) + "\n"
    wrap = run_llm(wrap_in, WRAP_MODEL, effort="medium", tools=("Read",), timeout=900, log=os.path.join(wd, "wrap.call.json"), name="电脑线-收口")
    wrap_md = renumber(drop_unlisted(wrap["text"].strip())) if wrap["ok"] else "## 总览\n（收口失败，见各段）"
    man = raw["manifest"]
    now = dt.datetime.now().timestamp()
    covered_to = until or ("24:00" if lib.window(day)[1] <= now else hm(now))
    ps = man.get("presence_sampler", {})
    sys_fg = "系统记的前台软件和" if man.get("platform", "mac") == "mac" else ""      # 只有 macOS 有 knowledgeC
    n_waves = len(doc["waves"])
    head = [f"---\ntype: summary\nline: 电脑\ndate: {day}\ncovered_from: \"00:00\"\ncovered_to: \"{covered_to}\"\ngenerated_at: \"{lib.iso(now)}\"\n---\n",
            f"# 电脑线线内摘要 {day}",
            f"覆盖：{day} 00:00 到 {covered_to}{'（午间）' if until else ''}。本人发给 AI 的话 {len(raw['human'])} 条（Claude {sum(1 for h in raw['human'] if h['tool'] == 'claude')}、Codex {sum(1 for h in raw['human'] if h['tool'] == 'codex')}），"
            f"分 {len(segs)} 个工作段（每个会话一段，小会话凑成「零散小事」；工作段和时段由脚本按本人发话切，共 {n_waves} 波）。"
            + (f"在电脑前的键鼠闲置/锁屏从 {str(ps['first'])[:16].replace('T', ' ')} 起有采样，之前只有{sys_fg}本人发话的时刻（弱证据）。" if ps.get("samples") else f"这一天没有键鼠闲置/锁屏采样（采样器开始记之前），在电脑前只能用{sys_fg}本人发话的时刻推断。"),
            "", wrap_md, "", "# 各工作段", "", body]
    head += ["", "# 后台里要本人处理的事（后台查漏员挑出的原始清单，已并入上面的「AI 在等本人」）", waiting_md(waiting)]
    bg = collections.Counter((m["tool"], m["kind"], m.get("label", "")[:24]) for m in raw["machine"])
    head += ["", "# AI 在后台（不是本人做的，只记次数）"] + [f"- {t} {k} {l} ×{n}" for (t, k, l), n in bg.most_common(15)]
    head += ["", "# 没拿到 / 不确定", f"- 查漏：Claude 排队记录对不上的 {len(raw['checks'].get('claude_unmatched_enqueue', []))} 条；低把握的话 {len(raw['checks'].get('claude_low_confidence', []))} 条；"
             f"Codex rollout 对数据库缺 {len(raw['checks'].get('codex_crosscheck', {}).get('missing_in_db', []))} 条。",
             "- 浏览历史：ai_window_detect 里的浏览器，本人/AI 窗口靠窗口号和 FROM_API 标志推断，不是工作区的真实记录；没开浏览历史（pc.sources.browser）就没有这一项。"]
    out = summary_path(day)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(head) + "\n")
    lib.write_json(os.path.join(wd, "metas.json"), metas)
    return out, metas


def run_all(day, until, rawdir, workers=4):
    """全部步骤；分段是脚本做的，写段整体失败时写兜底摘要。返回 {ok, summary, segments, cost, error}。"""
    import verify
    wd = os.path.join(WORK, day)
    clean_work(wd)
    raw, lab, mid, mid_rev, ov = stage_pack(day, until, rawdir, wd)
    if not mid_rev:   # 一句话都没有：不用 AI 写段，照实写（后台查漏仍做）
        out = fallback_summary(day, until, raw, "这段时间本人没有对 AI 说过话")
        return {"ok": True, "summary": out, "segments": 0, "cost": 0, "note": "no_human_messages"}
    try:
        doc = stage_segment(wd, raw, lab)
    except Exception as e:  # noqa: BLE001
        out = fallback_summary(day, until, raw, f"分段失败（{str(e)[:120]}）")
        return {"ok": False, "summary": out, "error": str(e)[:300]}
    res = stage_write(day, wd, doc, raw, lab, mid, mid_rev, workers)
    verify.repair_day(day, wd, raw)          # 引文逐字回正（模型偶尔改错字、漏字）
    try:
        stage_waiting(day, wd, raw)
    except Exception as e:  # noqa: BLE001
        lib.write_json(os.path.join(wd, "wait.json"), [{"kind": "其他", "what": f"后台查漏出错：{str(e)[:120]}", "origin": "后台", "time": "", "session": "", "quote": ""}])
    out, metas = stage_assemble(day, until, wd, rawdir, raw, lab, doc)
    return {"ok": all(r["ok"] for r in res), "summary": out, "segments": len(doc["segments"]), "failed": [r["id"] for r in res if not r["ok"]], "cost": run_cost(wd)["total"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--until")
    ap.add_argument("--raw", help="原料目录（默认 <硬盘>/个人记录/电脑/原料/日期）")
    ap.add_argument("--stage", choices=["all", "pack", "segment", "write", "waiting", "assemble"], default="all")
    ap.add_argument("--only", help="只重写这几段，逗号分隔，例如 S02,S05")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    import verify
    rawdir = a.raw or os.path.join(lib.PC_BASE, "原料", a.day)
    wd = os.path.join(WORK, a.day)
    raw, lab, mid, mid_rev, ov = stage_pack(a.day, a.until, rawdir, wd)
    print(f"概览 {len(ov)} 字符，本人的话 {len(mid_rev)} 条")
    if a.stage == "pack":
        return
    if a.stage in ("all", "segment"):
        doc = stage_segment(wd, raw, lab)
        print(f"分成 {len(doc['segments'])} 段 {len(doc['waves'])} 波")
    else:
        doc = json.load(open(os.path.join(wd, "segments.json"), encoding="utf-8"))
    if a.stage in ("all", "write"):
        res = stage_write(a.day, wd, doc, raw, lab, mid, mid_rev, a.workers, set(a.only.split(",")) if a.only else None)
        print("逐段：", "".join("✓" if r["ok"] else "✗" for r in res), f"本步花费 ${sum(r.get('cost') or 0 for r in res):.2f}")
        print("引文回正：", verify.repair_day(a.day, wd, raw))
    if a.stage in ("all", "waiting"):
        print("后台查漏：", len(stage_waiting(a.day, wd, raw)), "条")
    if a.stage in ("all", "assemble", "write", "waiting"):
        out, metas = stage_assemble(a.day, a.until, wd, rawdir, raw, lab, doc)
        print("摘要：", out, f"（本日累计 claude -p 花费 ${run_cost(wd)['total']:.2f}）")


if __name__ == "__main__":
    main()
