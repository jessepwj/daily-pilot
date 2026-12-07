#!/usr/bin/env python3
"""understand：个人记录理解骨架的调度（总分总）。设计见 skel/DESIGN.md，提示词在 skel/prompts/。

  python3 understand.py <日期> [--cutoff HH:MM] [--mode noon|night] [--from-step 名] [--only-step 名] [--force]

步骤（stage 内的并行）：
  material  脚本  全天骨架、语音段索引、其他线材料（skel/material.py）
  voice     脚本  给每句算「别人」（配置 voice.others，缺省没有）的声纹分（子进程，asr/.venv 的 Python，skel/voice.py；同时只开一个；没有别人就跳过）
  photos    脚本+AI  眼镜照片：先脚本清理（太黑太糊单调的扔掉、几乎一样的合并，skel/photoclean.py），再 haiku 看图（skel/photos.py）→ 00_画面.json、00_画面.md、00_画面清理.json，
                     并把画面写进骨架、其他线材料（块材料在 block 步骤里按 00_画面.json 穿插）
  plan      AI    导读、看点和分块（顶层，opus）→ 01_plan.json，并按块渲染材料、打印块划分；看点（focus）喂给 block、cross、verify
  block     AI×N  每块一个，最多 4 个同时 → blocks/<块>.note.md（按「块材料+提示词+模型」哈希缓存，没变不重跑）   ┐ 这两步同时跑
  other     AI    其他线 → 02_其他线.note.md（只读材料，不等 plan、block）                                              ┘
  cross     AI    串联和对人（可 Read/Grep/Glob）：直接吃各块笔记、其他线笔记、各线摘要 → 03_跨线.md
                  （10-17 以前中间还有一步 rec_link「录音串联」先把各块笔记串一遍；它和 cross 的对人、合并总表是同一件事做两遍，还多一层转述，并进了 cross）
  verify    AI    回原文核对和查漏（可 Read/Grep/Glob）→ 04_核对.md
  compose   AI    收口成稿 → 05_成稿.json
  selfcheck AI×N  问之前先查（开关 selfcheck 开着才跑；compose 之后、judge 和 edit 之前，sonnet，带只读工具，skel/selfcheck.py，prompts/selfcheck.md）：成稿里「要问本人的问题」和「要本人答复的待办」逐条去原料、
                  知识库、账本、本人以前的回答里查 → 05_自查.json、05_自查.md；查到、推得出的不再作为问题，judge 和 edit 读它（edit 材料末尾多一节「自查结果」，提示词末尾多一段 prompts/edit_selfcheck.md）；出错或超时照旧往下走
  judge     AI×N  研判（开关 judge 开着才跑；compose 和 edit 之间，sonnet）：脚本备相关上下文、按上下文分组装包（skel/judge.py），每包一次 claude -p，包间并行 → 05a_研判.json
  check     脚本  原话在原文里找得到吗 → 06_check.json，并把成稿渲染成 05_成稿.md
这一版不发布：不写 events/日期.json、不出网页、不写知识库、不推飞书、不动 launchd。

失败怎么处理（2026-10-17 本人定：出问题别整个停摆）：
  - 模型调用出错先重试（ask()：最多发 3 次，超时最多 2 次；llm.run 只发一次，不叠重试）。
  - 少数块失败（不到一半）、voice/other/cross/verify 重试后仍失败（edit 失败早就是退回旧格式）：降级——照常往下做，用成功的部分，在 05_degraded.json 里记 missing_blocks、降级的步骤和给本人看的 problems，
    skel/publish.py 读它写进飞书「⚠️」行和 07_published 的 problems、missing_blocks。cross 失败时 03_跨线.md 放没经跨线整理的原料，verify、compose 照读。
  - 超过一半的块失败、前提缺失（没有任何材料；有录音但一句都没转出来）、plan/compose/check/发布失败：停下，不跑后面的步骤、不发布，原因写进 05_degraded.json 的 stop，退出码 1。

调模型的地方都在 skel/llm.py，按步骤配置（skel/llm_config.json）：后端 claude -p 已实现（固定开销怎么压的见 llm.py 的说明），codex exec 的命令拼装已写好但没真调用过。

方式 B：心跳会话回答模型那一步（2026-10-17 加；设计见 skel/DESIGN.md「两种跑法」，后端说明见 skel/llm.py 的「方式 B」）：
  环境变量 SKEL_LLM_BACKEND=file 时，每一步要喂给模型的材料和提示词不走 `claude -p`，写成请求文件（<当天理解目录>/_agent/<步骤>-<键>.request.md），等开着的会话读请求、
  写回答文件（<步骤>-<键>.response.md），回答在了就当模型回复往下做。流程、核对、产出跟方式 A 完全一样。
  跑到有请求没回答的那一步（llm.AgentPending，继承 BaseException，不是失败，各处 `except Exception` 的降级逻辑接不住它）：
    - 同一阶段并行的块、批、步骤都会先把各自的请求写出来（photos.py 先 submit 再取结果，不用 ex.map）；
    - 不进 run.fail、不写 stop；05_degraded.json 照常保存，汇总照常打印；
    - 写 <当天理解目录>/_agent/pending.json：{day, mode, cutoff, run, step（这一阶段的第一个步骤名，resume 时 --from-step 从这里起）, stage（这一阶段要跑的步骤）,
      agent_dir, requests:[{step, key, request（绝对路径）, response（绝对路径）, answered:false, 建议的模型和强度…}], at}。requests 是本进程里「要了但没有回答」的请求（llm.pending_requests()），
      不是扫目录：目录里可能有以前留下的、已经不需要的请求；
    - 日志写「等模型：N 个请求在 …/_agent/，交了回答后跑 agent_step.py resume 接着做」，退出码 4（AGENT_WAIT_RC）。
  接着跑：回答都写好后 `python3 skel/agent_step.py resume --mode noon|night`（它调 run_understand.py --agent-resume，那边再用 `understand.py <日期> --from-step <pending.json 的 step>` 接着做）。
  --from-step 前面的步骤不跑，只读已有文件（材料、画面、01_plan.json、块笔记…）；这一阶段重跑时，回答已经在的请求直接读，块笔记、看图结果都有缓存，不重复花钱。
"""
import argparse
import bisect
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
from skel import llm  # noqa: E402
from skel import material as M  # noqa: E402
from skel import voiceslots as VS  # noqa: E402
from skel import photos as PH  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import chunk  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import recent as R  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import selfcheck as S  # noqa: E402
from skel import ledger_gate as LG  # noqa: E402
from tl import core, narrate  # noqa: E402

VENV_PY = prconfig.tool("asr_python")
PROMPTS = os.path.join(SCRIPTS, "skel", "prompts")
ROOT = os.path.join(core.DISK, prconfig.get("paths.base_dir_name"))
PEOPLE = os.path.join(core.TL_ROOT, "people.json")
RULES = prconfig.path("paths.rules_learned")         # 学反馈攒下的规矩，在数据目录里；文件不在 = 没有规矩
PROFILE = os.path.join(core.TL_ROOT, "profile.json")
LINES = M.LINES                       # 微信、电脑、眼镜
STEPS = ["material", "voice", "photos", "plan", "block", "other", "cross", "verify", "compose", "selfcheck", "judge", "edit", "check"]
STAGES = [["material"], ["voice"], ["photos"], ["plan"], ["block", "other"], ["cross"], ["verify"], ["compose"], ["selfcheck"], ["judge"], ["edit"], ["check"], ["publish"]]
PUBLISH_STEP = "publish"      # 不在 STEPS 里：默认不跑，加 --publish（或 --only-step publish）才跑
PAR_BLOCKS = 4
LOG_LOCK = threading.Lock()
# 模型调用的重试（只有 ask() 这一层重试，llm.run 只发一次；2026-10-17 本人定：先重试一两次，别叠成很多次）：
# 调用出错（含超时）最多发 API_ATTEMPTS 次，即重试 2 次，间隔 RETRY_WAIT 秒；超时的一次就是整个 timeout（块 20 分钟），所以超时最多发 TIMEOUT_ATTEMPTS 次（重试 1 次）；
# JSON 步骤解析不出来带着错误再问一次（JSON_ATTEMPTS）
API_ATTEMPTS, TIMEOUT_ATTEMPTS, JSON_ATTEMPTS = 3, 2, 2
STEP_ATTEMPTS = {"selfcheck": (2, 1)}      # 步骤 -> (调用出错最多发几次, 超时最多发几次)：自查带工具、一次最长 20 分钟，超时不重发（失败了照旧往下走，别再拖 20 分钟），出错重发一次
RETRY_WAIT = (20, 60)
# 模型服务整体不通（域名解析不了、连不上、中转站没有可用账号、503）：claude 命令行自己已经重试了几分钟才报错，再发两次只是每次再干等 3–11 分钟，
# 一轮整理白拖半小时（10-30 夜、11-06 中午各一次）。这种错不重试，直接失败，交给下一个自动重跑时刻（2026-11-12 加）
OUTAGE_RE = re.compile(r"ENOTFOUND|EAI_AGAIN|ECONNREFUSED|Can't reach the API server|No available accounts|Service Unavailable|\b503\b", re.I)
# 失败怎么处理（本人 2026-10-17 定：出问题别整个停摆）：下面这些步骤失败（重试后仍失败）只降级——照常往下做并发布，在 problems 和 05_degraded.json 里如实写缺了什么；
# 其余（material 含前提缺失、plan、block 过半失败、compose、check、publish）失败才停：不跑后面的步骤、不发布，原因写进 05_degraded.json 的 stop，run_understand 发飞书告诉本人
DEGRADABLE = ("voice", "other", "cross", "verify")
DEGRADED_NAME = "05_degraded.json"
AGENT_WAIT_RC = 4              # 方式 B：有模型请求在等心跳会话回答，停下来等（不是失败）；run_understand.py 认这个退出码
AGENT_DIR_NAME, PENDING_NAME = "_agent", "pending.json"


def log(msg):
    core.log(msg)


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def fill(text, **kw):
    """只替换给出的 {占位符}（提示词里有 JSON 示例的花括号，不能用 str.format）。"""
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def hash_of(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- 一次运行的上下文
class Run:
    def __init__(self, day, cutoff, mode, force, dry_run=False, force_publish=False, force_photos=False):
        self.day, self.mode, self.force, self.dry_run, self.force_publish = day, mode, force, dry_run, force_publish
        self.force_photos = force_photos
        self.cutoff = cutoff if cutoff else ("13:00" if mode == "noon" else None)
        self.cutoff_txt = self.cutoff or "24:00"
        self.out = M.default_out(day)
        self.phone = os.environ.get("PHONE_ID", "main")
        self.transcripts = os.path.join(core.phone_base(self.phone), "transcripts", f"{day}.jsonl")
        self.run_id = time.strftime("%Y%m%dT%H%M%S")
        self.fail = []
        self.soft_fail = {}          # 步骤名 -> 原因：不算整次失败、但这一步其实没成功（edit 失败退回旧格式）；运行记录里如实记 ok=False
        self.block_stats = None      # step_block 有块失败时记 {"total": 块数, "failed": 失败块数}
        self.deg = {"missing_blocks": [], "block_failed": None, "steps": {}, "stop": None}      # 05_degraded.json 的内容（降级发布缺了什么、为什么停）；main 开头读已有的、跑到的步骤先清零，结尾写回
        self.degraded = {}           # 步骤名 -> 原因：这一步（部分）失败但照常往下做（块少数失败、other/cross/verify 失败）；运行记录里如实记 ok=False、degraded=True
        os.makedirs(self.out, exist_ok=True)

    def p(self, *a):
        return os.path.join(self.out, *a)

    @property
    def runs_path(self):
        return self.p("runs.jsonl")

    def ctx(self):
        return M.get_day(self.day, self.cutoff)

    def record(self, **kw):
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "run": self.run_id, "day": self.day, "mode": self.mode, "cutoff": self.cutoff, **kw}
        with LOG_LOCK:
            with open(self.runs_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 提示词拼装
def people_text():
    d = core.load_json(PEOPLE, {}) or {}
    out = []
    for p in d.get("people", []):
        bits = [f"{p['name']}（{p.get('role', '')}）"]
        for key, label in (("aliases", "称呼"), ("asr_variants", "转写常错写成"), ("wechat", "微信昵称")):
            if p.get(key):
                bits.append(f"{label}：{'、'.join(p[key])}")
        for key, label in (("scenes", "常见场景"), ("notes", "备注"), ("voiceprint_rules", "声纹规则")):
            if p.get(key):
                bits.append(f"{label}：{p[key]}")
        bits.append("声纹：" + (p.get("voiceprint") or "无"))
        out.append("- " + "；".join(bits))
    for c in d.get("confirmed", []):
        out.append(f"- 本人确认过：{c['day']} {c['when']} 是{c['guess']}（{c.get('basis', '')}；{c.get('status', '')}）")
    return "\n".join(out) or "（没有人物卡）"


def key_people_text():
    """提示词里的 {key_people}：要紧时段要重点关注的人。people.json 里标了 priority:true 的；没人标就取有声纹或 role 是伴侣/合伙人/家人的（不含本人）。
    一个都没有就写「常联系的人」。顺序跟人物卡一致，用「、」连。"""
    d = core.load_json(PEOPLE, {}) or {}
    ppl = [p for p in d.get("people", []) if isinstance(p, dict) and p.get("name") and p.get("role") != "本人" and p.get("voiceprint") != "本人"
           and p["name"] != prconfig.get("owner.name", "")]
    pick = [p for p in ppl if p.get("priority") is True] or [p for p in ppl if p.get("voiceprint") or p.get("role") in ("伴侣", "合伙人", "家人")]
    return "、".join(p["name"] for p in pick) or "常联系的人"


def read_prompt(path):
    """读提示词文件，并把 {owner_name}、{owner_address}、{key_people}、{voice_fmt}（句子行里分数那一段，本人分/老陈分）等变量填好（str.replace，不碰 JSON 示例的花括号）。
    缓存键（hash_of）都在这之后算：这台 Mac 上填出来的字符串和改前的文件原文逐字节相同，键不变。"""
    return prconfig.fill_owner(read(path), key_people=key_people_text, voice_fmt=VS.fmt)


def routine_text():
    r = (core.load_json(PROFILE, {}) or {}).get("routine", {})
    out = [r["source"]] if r.get("source") else []
    out += [f"- {x['t']} {x['what']}" for x in r.get("workday", [])]
    return "\n".join(out) or "（没有）"


def priors_text(force=False):
    """profile.json 的 priors（学反馈得到的常识和规律）→ common.md 里「本人告诉过的常识和规律」一节。
    没有 priors、或 skel/features.json 的 edit 和 learn 都关着（force=False）时返回空串，提示词和旧版一字不差（块缓存也不失效）。"""
    if not force and not features.any_on():
        return ""
    pri = (core.load_json(PROFILE, {}) or {}).get("priors") or []
    lines = [f"- {x['text']}（适用：{x.get('applies') or '不限'}；{x.get('since', '')} 本人说）" for x in pri if isinstance(x, dict) and x.get("text")]
    if not lines:
        return ""
    return "\n本人告诉过的常识和规律（本人亲口说的先验，每一步都要用；和当天证据冲突时以证据为准）：\n" + "\n".join(lines)


def rules_text(force=False):
    """rules_learned.md 全文（从本人反馈学到的整理规矩，在数据目录的时间线下；没有这个文件就是空）。只喂给 compose 和 edit，不喂给 block（规矩一变块缓存就全失效）。edit 和 learn 都关着时不喂。"""
    if not force and not features.any_on():
        return ""
    return read(RULES).strip()


def common_text(force_priors=False):
    return fill(read_prompt(os.path.join(PROMPTS, "common.md")), people=people_text(), routine=routine_text(), priors=priors_text(force_priors))


def facts_text(day):
    """本人补充过的事实（飞书里回答的问题、会话里亲口说的，存在 reports/answers.jsonl）。只给 cross、verify、compose、edit：
    块笔记不吃它，免得本人中午到凌晨之间回答一句，所有块缓存都失效；长期有用的（谁是谁）由主会话整理进 people.json。
    skel/features.json 的 edit 或 learn 开着时，回复推送的回答带上当时问的问题（answers.jsonl 里的 questions），「第一个问题……第二个……」才看得懂。"""
    try:
        import daily_publish as pub
        base = core.phone_base(os.environ.get("PHONE_ID", "main"))
        ans = pub.local_answers(base)
        asked = {}
        if features.any_on():
            for ln in read(os.path.join(base, "reports", "answers.jsonl")).splitlines():
                try:
                    a = json.loads(ln)
                except ValueError:
                    continue
                if a.get("questions"):
                    asked[(a.get("day"), a.get("text"))] = a["questions"]
    except Exception as e:  # 读不到不影响理解
        return f"（读本人补充出错：{type(e).__name__}）"
    lo = (dt.date.fromisoformat(day) - dt.timedelta(days=30)).isoformat()
    lines = []
    for d in sorted(ans):
        if lo <= d <= day:
            for t in ans[d]:
                q = asked.get((d, t))
                lines.append(f"- （{d}）{t}" + ("\n  （这条是回复推送里这几个问题：" + "；".join(f"{k}. {x}" for k, x in enumerate(q, 1)) + "）" if q else ""))
    # 学反馈逐条拆出的当天事实（skel/learn.py → _learn/day_facts.jsonl）：网页反馈是按页面顺序「第一个……第二个……」说的，原话单独看不懂，这里是对上条目后的
    extra = []
    for ln in read(os.path.join(core.TL_ROOT, "理解", "_learn", "day_facts.jsonl")).splitlines():
        try:
            f = json.loads(ln)
        except ValueError:
            continue
        if lo <= str(f.get("day", ""))[:10] <= day and f.get("text"):
            extra.append(f"- （{f['day'][:10]}，学反馈时对上页面条目）{f['text']}")
    return "\n".join(lines[-80:] + extra[-60:]) or "（没有）"


FACT_STEPS = ("cross.md", "verify.md", "compose.md", "edit.md", "judge.md", "selfcheck.md")
RULE_STEPS = ("compose.md", "edit.md", "judge.md", "selfcheck.md")


def prompt_head(step_md, run):
    """提示词的开头：common.md（规矩、人物卡、作息、先验），cross 起接本人补充的事实，compose 起再接学到的规矩。同一次运行里各步共用，
    llm.set_shared_prefixes 登记后 claude 后端把它放进系统提示，跨调用读缓存（见 skel/llm.py「共用开头」）。"""
    facts = ("\n\n本人补充过的事实（本人亲口说的，和材料冲突时以这里为准；这里已经答过的事，不要再放进「要问本人的」。本人是语音输入，同音错字很多，按意思和上下文理解，人名、术语对照人物卡和常识，比如「老沉」多半是人物卡里的老陈、「Max」「敏」多半是 MiniMax、「嗨」多半是 haiku；实在认不出的照原样引，不硬猜成别的事）：\n"
             + facts_text(run.day)) if step_md in FACT_STEPS else ""
    rules = rules_text() if step_md in RULE_STEPS else ""
    rules = ("\n\n从本人反馈学到的整理规矩（本人说过的，以后都照这个做）：\n" + rules) if rules else ""
    return common_text() + facts + rules


def build_prompt(step_md, material, run, extra="", **kw):
    """extra：接在提示词正文后面、材料前面的几段规则（edit 有研判结果时加的；默认空，提示词和以前一字不差）。"""
    body = fill(read_prompt(os.path.join(PROMPTS, step_md)), day=run.day, cutoff=run.cutoff_txt, **kw)
    return prompt_head(step_md, run) + "\n\n" + body + extra + "\n\n===== 材料 =====\n" + material


def register_shared(run):
    """开跑时登记各步共用的开头（只有 common、加事实、再加规矩三种），claude 后端据此把它们放进系统提示；登记失败不影响运行。"""
    try:
        llm.set_shared_prefixes([prompt_head("block.md", run), prompt_head("cross.md", run), prompt_head("compose.md", run)])
    except Exception as e:  # noqa: BLE001
        log(f"  登记共用开头出错（不影响，只是少用缓存）：{type(e).__name__}: {e}"[:200])


# ---------------------------------------------------------------- 调 claude -p
def extract_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    err = "没有花括号"
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
            err = "顶层不是对象"
        except ValueError as e:
            err = str(e)
    raise ValueError(f"{err}；开头 {t[:60]!r}")


def call_once(run, step, label, prompt, model=None, effort=None):
    """发一次（skel/llm.py），记一行 runs.jsonl。model、effort 给了就覆盖这一步配置里的（块按大小选模型用）。"""
    sc = llm.step_cfg(step)
    dirs = ([ROOT] + ([core.VAULT] if step == "judge" and core.VAULT else [])) if sc["tools"] else None      # 研判要能读知识库的人物页、项目页
    if dirs is not None and step == "selfcheck":
        dirs = S.read_dirs(ROOT)         # 自查还要读知识库、本人的回答、账本、当天和前几天的整理目录（隔离拷贝里跑时在拷贝里）
    res = llm.run(step, prompt, cwd=run.out, add_dirs=dirs, model=model, effort=effort)
    run.record(kind="call", step=step, label=label, backend=res["backend"], model=res["model"], effort=res["effort"], ok=res["ok"], seconds=res["seconds"],
               input_tokens=res["input_tokens"], output_tokens=res["output_tokens"], cache_read=res["cache_read"], cache_create=res["cache_create"],
               thinking_tokens=res["thinking_tokens"], cost=res["cost"], turns=res["turns"], prompt_chars=len(prompt), result_chars=len(res["result"]),
               error=res["error"])
    return res


class AskFailed(RuntimeError):
    """ask() 重试用完仍失败。kind：timeout（每次都超时）| api（调用出错，含超时和出错混着）| json（解析不出 JSON）；attempts：这类问题一共发了几次。"""

    def __init__(self, msg, kind="api", attempts=1):
        super().__init__(msg)
        self.kind, self.attempts = kind, attempts


def why_short(e):
    """一个失败异常 → 给本人看的一句话原因（进 problems 和 07_published 的 missing_blocks.why）。"""
    kind, n = getattr(e, "kind", None), getattr(e, "attempts", 0)
    if kind == "timeout":
        return f"模型连续 {n} 次超时"
    if kind == "api":
        return f"模型调用连续 {n} 次失败"
    if kind == "json":
        return f"模型连续 {n} 次没给出合法的结果"
    if kind == "outage":
        return "模型服务连不上（没再重试，等下一次自动重跑）"
    return "脚本出错：" + re.sub(r"\s+", " ", f"{type(e).__name__}: {e}")[:50]


def ask(run, step, label, prompt, as_json=False, model=None, effort=None):
    """调一次模型；出错先重试（最多发 API_ATTEMPTS 次，超时最多发 TIMEOUT_ATTEMPTS 次，间隔 RETRY_WAIT 秒），JSON 步骤解析失败带着错误再问一次（共 JSON_ATTEMPTS 次）。
    重试用完仍失败抛 AskFailed。返回 (结果文本或 dict, 汇总用量)。"""
    tot = {"seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0, "cache_read": 0, "cache_create": 0, "calls": 0}
    api_max, timeout_max = STEP_ATTEMPTS.get(step, (API_ATTEMPTS, TIMEOUT_ATTEMPTS))
    api_fail = json_fail = n_timeout = 0
    suffix = extra = ""
    for _ in range(api_max + JSON_ATTEMPTS):
        res = call_once(run, step, label + suffix, prompt + extra, model=model, effort=effort)
        tot["calls"] += 1
        for k in tot:
            if k != "calls":
                tot[k] += res.get(k, 0)
        if not res["ok"]:
            api_fail += 1
            timed_out = str(res["error"]).startswith("超时")
            n_timeout += timed_out
            log(f"  {label} 出错（第 {api_fail} 次）：{res['error'][:160]}")
            if OUTAGE_RE.search(str(res["error"])) and not timed_out:
                raise AskFailed(f"{step} {label} 调用失败（模型服务连不上，不再重试）：{res['error'][:300]}", "outage", api_fail)
            if api_fail >= api_max or n_timeout >= timeout_max:
                raise AskFailed(f"{step} {label} 调用失败（共发了 {api_fail} 次）：{res['error'][:300]}", "timeout" if n_timeout == api_fail else "api", api_fail)
            suffix = "（重试）"
            time.sleep(RETRY_WAIT[min(api_fail - 1, len(RETRY_WAIT) - 1)])
            continue
        if not as_json:
            return res["result"], tot
        try:
            return extract_json(res["result"]), tot
        except ValueError as e:
            json_fail += 1
            log(f"  {label} 输出不是合法 JSON：{str(e)[:120]}")
            if json_fail >= JSON_ATTEMPTS:
                raise AskFailed(f"{step} {label} {json_fail} 次都没给出合法 JSON：{e}", "json", json_fail)
            suffix, extra = "（JSON重试）", f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
    raise AskFailed(f"{step} {label} 失败", "api", api_fail)


# ---------------------------------------------------------------- 各步
def step_material(run):
    M.run_all(run.day, run.cutoff, run.out)
    why = premise_problem(run)
    if why:
        raise PremiseMissing(why)


def no_speech_reason(run):
    """声纹打分、回原文核对这两步用不着时返回原因，要做返回空串：手机、App、通话、眼镜这几条线都没开（没有手机语音，也没有转写环境可用），或者这天一句手机语音都没有。
    这两步在这种情况下直接跳过：不算问题、不进降级记录，也就不会出现在推送和网页的「这次整理的问题」里。"""
    if not any(prconfig.get(f"lines.{k}", False) for k in ("phone", "app", "calls", "glasses")):
        return "手机、App、通话、眼镜这几条线都没开，没有手机语音"
    if not run.ctx().sents:
        return "这天没有手机语音"
    return ""


def step_voice(run):
    names = VS.names()
    if not names:
        log("  配置里没有要打分的别人（voice.others 为空），声纹打分跳过，句子行里只有本人分")
        return
    why = no_speech_reason(run)
    if why:
        log(f"  {why}，声纹打分跳过")
        return
    env = dict(os.environ, PHONE_ID=run.phone)
    cmd = ([VENV_PY, os.path.join(SCRIPTS, "skel", "voice.py"), run.day, "--out", run.out] + [x for n in names for x in ("--name", n)]
           + (["--force"] if run.force else []))
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    for ln in p.stderr.strip().splitlines()[-3:]:
        log("  " + ln)
    if p.returncode:
        raise RuntimeError(f"voice 失败 rc={p.returncode}：{p.stderr[-400:]}")
    M._DAYS.clear()       # 句子要重新读，带上刚算好的别人的声纹分


def step_photos(run):
    """眼镜照片：脚本清理 + haiku 看图（skel/photos.py），结果 00_画面.json 等；再把画面写进骨架和其他线材料（块材料在 block 步骤里读 00_画面.json）。
    看图出错不算理解失败（和 edit 一样：run_understand.py 看退出码，不能因为照片让整夜算失败）：记日志和 runs.jsonl，没看成的照片这次没有画面材料。"""
    try:
        isolated = bool(os.environ.get("SKEL_UNDERSTAND_ROOT"))      # 测试用的拷贝目录：不碰正式的 inbox 和网页缩略图
        doc, tot = PH.run(run.day, M.parse_cutoff(run.cutoff), run.out, record=run.record, log=log, force=run.force_photos, write_events=not isolated, thumbs=not isolated)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log(f"✗ photos 失败（不影响理解，这次没有画面材料）：{err[:400]}")
        run.record(kind="note", step="photos", note="photos 失败，这次没有画面材料", error=err)
        return None
    if doc.get("n_failed"):
        log(f"  有 {doc['n_failed']} 张没看成：{'、'.join(doc['failed'][:5])}")
        run.record(kind="note", step="photos", note=f"{doc['n_failed']} 张没看成", error="、".join(doc["failed"][:10]))
    M._DAYS.clear()           # 场景要重新读
    M.skeleton_md(run.day, run.cutoff, run.out)
    M.other_material(run.day, run.cutoff, run.out)
    return {k: v for k, v in tot.items() if k != "failed"} | {"photos_raw": doc["n_raw"], "photos_sent": doc["n_sent"], "scenes": len(doc["scenes"])}


def _clip_ranges(rs, lo):
    """时间范围列表只留 lo（秒）以后的部分。"""
    out = []
    for a, b in rs:
        if M.parse_clock(b, True) <= lo:
            continue
        out.append([M.hms(max(M.parse_clock(a), lo)), b])
    return out


def norm_plan(run, plan, frozen=None):
    """plan 的 JSON → 规整的计划：时刻写成 HH:MM:SS、块按时间排、认领每一句（没落进任何块的并给最近的块）、去掉没有句子的块，统计句数字数。
    先过一遍 skel/chunk.py 的 fit：边界落在事件链里的挪到最近的可切点，太小的块并进相邻块，太大的在停顿处切开（出错就用模型原样的切法）。
    frozen（夜里沿用中午的块，见 noon_frozen）给了就把这些块原样放在最前面（范围、标题、导读不动，带 frozen 标记），模型只负责 frozen['until'] 以后的。"""
    ctx = run.ctx()

    def rng(rs):
        out = []
        for a, b in rs or []:
            try:
                out.append([M.hms(M.parse_clock(a)), M.hms(M.parse_clock(b, True))])
            except (ValueError, IndexError, TypeError):
                log(f"  plan 里认不出的时间范围 {[a, b]}，丢掉")
        return out

    blocks, skips, seen = [], [], set()
    until = frozen["until"] if frozen else 0
    if frozen:
        for b in frozen["blocks"]:
            blocks.append({"id": b["id"], "ranges": b["ranges"], "kind": b.get("kind") or "ambient", "title": b.get("title") or b["id"], "guide": b.get("guide") or "",
                           "who_hint": b.get("who_hint") or "", "frozen": True})
            seen.add(b["id"])
        skips += [{"ranges": s["ranges"], "why": s.get("why") or "", "frozen": True} for s in frozen["skip"]]
    for k, b in enumerate(plan.get("blocks") or [], 1):
        rs = rng(b.get("ranges"))
        if frozen:
            rs = _clip_ranges(rs, until)
        if not rs:
            continue
        bid = str(b.get("id") or f"B{k:02d}")
        while bid in seen:
            bid = f"B{int(re.sub(r'[^0-9]', '', bid) or k) + 1:02d}"
        seen.add(bid)
        blocks.append({"id": bid, "ranges": rs, "kind": "call" if b.get("kind") == "call" else "ambient", "title": b.get("title") or bid,
                       "guide": b.get("guide") or "", "who_hint": b.get("who_hint") or ""})
    for s in plan.get("skip") or []:
        rs = rng(s.get("ranges"))
        if frozen:
            rs = _clip_ranges(rs, until)
        if rs:
            skips.append({"ranges": rs, "why": s.get("why") or ""})
    try:
        blocks, acts = chunk.fit(ctx, blocks, skips, M.assign_sentences, [b["id"] for b in blocks if b.get("frozen")], until)
        for a in acts:
            log("  切块修整：" + a)
    except Exception as e:  # noqa: BLE001      修整出错不挡整夜：用模型原样的切法
        log(f"  切块修整出错（{type(e).__name__}: {e}），这次用模型原样的切法")
    blocks.sort(key=lambda b: min(M.parse_clock(r[0]) for r in b["ranges"]))
    own, skip_sets, n_orphan = M.assign_sentences(ctx, blocks, skips)
    for b in blocks:
        ss = sorted((ctx.all_sents[i] for i in own[b["id"]]), key=lambda x: x["t"])
        b["n"], b["chars"] = len(ss), sum(len(re.sub(r"\s+", "", x["text"])) for x in ss)
        b["span"] = [M.hms(ss[0]["t"]), M.hms(max(x["e"] for x in ss))] if ss else []
    for s, ids in zip(skips, skip_sets):
        ss = [ctx.all_sents[i] for i in ids]
        s["n"], s["chars"] = len(ss), sum(len(re.sub(r"\s+", "", x["text"])) for x in ss)
    empty = [b["id"] for b in blocks if not b["n"]]
    if empty:
        log(f"  这些块里没有句子，去掉：{empty}")
    blocks = [b for b in blocks if b["n"]]
    return {"overview": plan.get("overview") or "", "focus": norm_focus(plan.get("focus")), "blocks": blocks, "skip": [s for s in skips if s["n"]],
            "orphans_merged": n_orphan, "sentences_total": len(ctx.sents)}


def print_plan(run, plan):
    for k, f in enumerate(plan.get("focus") or [], 1):
        log(f"  看点{k}：{f['what'][:60]}" + (f"（{f['when']}）" if f.get("when") else ""))
    log(f"块划分：{len(plan['blocks'])} 块，skip {len(plan['skip'])} 段，没落进范围而并进最近块的句子 {plan['orphans_merged']} 句（全部 {plan['sentences_total']} 句）")
    for b in plan["blocks"]:
        log(f"  {b['id']} {b['kind']:7s} {'–'.join(b['span'])}  {b['n']:4d}句 {b['chars']:6d}字  {b['title']}｜{b['guide'][:50]}" + ("  [中午沿用]" if b.get("frozen") else ""))
    for s in plan["skip"]:
        log(f"  skip {s['ranges']} {s['n']}句 {s['chars']}字  {s['why'][:60]}")


# ---- 夜里沿用中午的切法
PLAN_NOON = "01_plan_noon.json"          # 中午那次的切法（夜里沿用，夜里重切一次也不会丢）
NOON_SNAP = "cache/noon_blocks.json"      # 夜里第一次接手时，中午各块的笔记和材料指纹（块号 → {soft, note}）


def noon_plan(run):
    """中午那次的切法：(plan, 截止秒) 或 None。
    优先 01_plan_noon.json；没有就看 01_plan.json 是不是中午那次留下的——新版带 mode 标记，旧版（10-17 以前的中午那次）看 runs.jsonl 里最后一次成功的 plan 是不是 noon 模式、截止是几点；
    认出来就另存一份 01_plan_noon.json（夜里重切 01_plan.json 会被覆盖）。中午那次没跑、plan 失败、或认不出，返回 None（夜里照常整天切）。"""
    def ok(p):
        return isinstance(p, dict) and p.get("blocks")

    def cut_of(p):
        c = p.get("cutoff")
        return M.parse_cutoff(c) if c else None

    saved = core.load_json(run.p(PLAN_NOON))
    if ok(saved) and cut_of(saved):
        return saved, cut_of(saved)
    cur = core.load_json(run.p("01_plan.json"))
    if not ok(cur):
        return None
    if cur.get("mode") == "noon" and cut_of(cur):
        cutoff = cut_of(cur)
    elif cur.get("mode") is None:
        last = None
        for ln in read(run.runs_path).splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("kind") == "step" and r.get("step") == "plan" and r.get("ok"):
                last = r
        if not (last and last.get("mode") == "noon" and last.get("cutoff")):
            return None
        cutoff = M.parse_cutoff(last["cutoff"])
        cur = {**cur, "mode": "noon", "cutoff": last["cutoff"]}
    else:
        return None
    core.save_json(run.p(PLAN_NOON), cur, indent=1)
    log(f"  认出 01_plan.json 是中午那次的切法（截止 {chunk.hm(cutoff)}），另存 {PLAN_NOON}")
    return cur, cutoff


def noon_frozen(run, ctx):
    """夜里沿用中午的块：返回 {blocks, skip, until, cutoff, unfrozen} 或 None。
    中午的块原样沿用，除非最后几块的结尾落在一件还没做完的事中间（chunk.open_tail：夜里看那件事在中午的最后一块结束之后还在继续）——这几块解冻，和之后的语音一起重切。
    until = 沿用的最后一块的范围结束时刻，模型只切它之后的。"""
    got = noon_plan(run)
    if not got:
        return None
    nplan, cutoff = got
    bad = chunk.open_tail(ctx, nplan["blocks"], cutoff)
    keep = [b for b in nplan["blocks"] if b["id"] not in bad]
    if not keep:
        return None
    until = max(M.parse_clock(r[1], True) for b in keep for r in b["ranges"])
    skips = [s for s in nplan.get("skip") or [] if all(M.parse_clock(r[1], True) <= until for r in s["ranges"])]
    return {"blocks": keep, "skip": skips, "until": until, "cutoff": cutoff, "unfrozen": bad}


def snapshot_noon(run, blocks):
    """夜里第一次接手中午的块：把各块当时的笔记正文和材料指纹（句子、电脑线消息、画面，见 chunk.soft_hash）存下来，之后夜里重跑也认得。
    已经存过就不再动（块文件夜里会被重写）。笔记是失败占位的、没有的，不存。"""
    path = run.p(NOON_SNAP)
    snap = core.load_json(path)
    if isinstance(snap, dict) and snap:
        return snap
    snap = {}
    for b in blocks:
        mat, note = read(run.p("blocks", f"{b['id']}.material.md")), read(run.p("blocks", f"{b['id']}.note.md"))
        body = note.split("\n\n", 1)[1].strip() if note.startswith("# 块") and "\n\n" in note else ""
        if mat and body and not body.startswith("（本块"):
            snap[b["id"]] = {"soft": chunk.soft_hash(mat), "note": body, "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    core.save_json(path, snap, indent=1)
    return snap


def carry_text(frozen):
    lines = [f"- {b['id']} {'–'.join(b['span']) if b.get('span') else '、'.join('–'.join(r) for r in b['ranges'])}｜{b.get('title', '')}｜{b.get('guide', '')[:80]}" for b in frozen["blocks"]]
    return (f"\n【夜间续切】这天中午（截止 {chunk.hm(frozen['cutoff'])}）已经切好、理解好了下面几块。它们的范围、标题、导读都定了：不要改，也不要写进你的 blocks（脚本会原样放在最前面），笔记中午已经写好、夜里直接用。\n"
            + "\n".join(lines) + f"\n你只切 {M.hms(frozen['until'])} 以后的语音（包括中午之后才转写出来的），块号从下一个号往后编，skip 也只写这以后的；overview 和看点（focus）要写全天的。\n")


def noon_overview(run):
    got = noon_plan(run)
    return (got[0].get("overview") if got else "") or ""


def noon_focus(run):
    got = noon_plan(run)
    return (got[0].get("focus") if got else None) or []


FOCUS_MAX = 10
HM_PAIR = re.compile(r"(\d{1,2}:\d{2})(?::\d{2})?\s*[–\-~～至到]+\s*(\d{1,2}:\d{2})(?::\d{2})?")


def norm_focus(raw):
    """plan 给的看点 → [{what, why, when, spans:[[起秒, 止秒]]}]。when 里认不出时段就不标（只当全天的线索）。最多 FOCUS_MAX 条。"""
    out = []
    for f in raw if isinstance(raw, list) else []:
        if isinstance(f, str):
            f = {"what": f}
        if not isinstance(f, dict) or not str(f.get("what") or "").strip():
            continue
        when = str(f.get("when") or "").strip()
        spans = []
        for a, b in HM_PAIR.findall(when):
            try:
                spans.append([M.parse_clock(a), M.parse_clock(b, True)])
            except (ValueError, IndexError, TypeError):
                pass
        out.append({"what": str(f["what"]).strip(), "why": str(f.get("why") or "").strip(), "when": when, "spans": spans})
    return out[:FOCUS_MAX]


def focus_text(plan, block=None):
    """plan 定的看点 → 提示词里的一节；没有看点就是空串（提示词和以前一字不差）。block 给了就把时段落在这一块的标出来（block 步骤用）。"""
    fs = plan.get("focus") or []
    if not fs:
        return ""
    rngs = [(M.parse_clock(r[0]), M.parse_clock(r[1], True)) for r in (block or {}).get("ranges") or []]
    lines = []
    for k, f in enumerate(fs, 1):
        mine = any(a < e and s0 < b for a, b in (f.get("spans") or []) for s0, e in rngs)
        lines.append(f"{k}. {'【可能就在这一块】' if mine else ''}{f['what']}" + (f"（依据：{f['why']}）" if f.get("why") else "") + (f"（大约 {f['when']}）" if f.get("when") else ""))
    return ("\n\n全天看点（分块时看了全天骨架、账本里挂着的事和前几天的结论定的，是线索不是结论：材料里有就写清结果和出处，"
            "材料里没有就照实说没有，不要为了对上看点去硬凑）：\n" + "\n".join(lines))


def plan_context(run):
    """plan 材料后面附的两节：账本里挂着的事、前几天的主线和结论（让定方向的模型知道今天可能有哪些进展要找）。读失败只记日志，不挡分块。"""
    out = []
    try:
        items = L.open_items(L.load(), run.day)
        if items:
            out.append(f"## 账本里挂着的事（{run.day} 或之前开始、还没办完的）\n" + L.prompt_text(items, run.day))
    except Exception as e:  # noqa: BLE001
        log(f"  挂着的事没读成（不影响分块）：{type(e).__name__}: {e}")
    rec = recent_section(run.day)
    if rec:
        out.append(rec.strip())
    return ("\n\n" + "\n\n".join(out)) if out else ""


def step_plan(run):
    ctx = run.ctx()
    if not phone_material(ctx, run.day):
        # 手机那边什么都没有（只装了电脑线、微信线的人，或手机这天没数据）：没有语音可分块，也没有「看点」可定，不调模型，给一份空的计划往下走
        plan = {"overview": "（这天没有手机来的材料——没有录音、定位、通知、短信通话、步数、手机使用——只有各条线交来的摘要，所以没有分块。）", "focus": [], "blocks": [], "skip": [],
                "orphans_merged": 0, "sentences_total": 0, "mode": run.mode, "cutoff": run.cutoff, "rules": "chunk-v1"}
        core.save_json(run.p("01_plan.json"), plan, indent=1)
        log("  这天没有手机来的材料（语音、定位、通知等），分块（plan）不调模型，直接用各线摘要")
        return None
    frozen = None if (run.cutoff or run.force) else noon_frozen(run, ctx)
    left = []
    if frozen:
        snapshot_noon(run, frozen["blocks"])
        left = [r for r in ctx.sents if r["t"] >= frozen["until"]]
        log(f"  沿用中午的切法：{len(frozen['blocks'])} 块（{'、'.join(b['id'] for b in frozen['blocks'])}），模型只切 {M.hms(frozen['until'])} 以后的 {len(left)} 句"
            + (f"；{'、'.join(frozen['unfrozen'])} 的结尾落在没做完的事中间，解冻重切" if frozen["unfrozen"] else ""))
    tot = {}
    if frozen and not left:
        raw = {"overview": noon_overview(run), "focus": noon_focus(run), "blocks": [], "skip": []}
    else:
        prompt = build_prompt("plan.md", read(run.p("00_骨架.md")) + plan_context(run), run, carry=carry_text(frozen) if frozen else "")
        raw, tot = ask(run, "plan", "plan", prompt, as_json=True)
    plan = norm_plan(run, raw, frozen)
    plan.update({"mode": run.mode, "cutoff": run.cutoff, "rules": "chunk-v1"})
    if frozen:
        plan["carry"] = {"cutoff": chunk.hm(frozen["cutoff"]), "until": M.hms(frozen["until"]), "frozen": [b["id"] for b in frozen["blocks"]], "unfrozen": frozen["unfrozen"]}
    core.save_json(run.p("01_plan.json"), plan, indent=1)
    if run.cutoff and run.mode == "noon":
        core.save_json(run.p(PLAN_NOON), plan, indent=1)
    print_plan(run, plan)
    return tot


def load_plan(run):
    plan = core.load_json(run.p("01_plan.json"))
    if not plan:
        raise RuntimeError("没有 01_plan.json，先跑 plan")
    return plan


def rng_txt(b):
    return "–".join(b["span"]) if b.get("span") else "、".join("–".join(r) for r in b["ranges"])


def note_header(b):
    return f"# 块 {b['id']}｜{b['title']}｜{rng_txt(b)}｜{'通话' if b['kind'] == 'call' else '环境录音'}\n导读：{b['guide']}｜可能是：{b['who_hint']}\n\n"


def step_block(run):
    plan = load_plan(run)
    ctx = run.ctx()
    own, skip_sets, _ = M.assign_sentences(ctx, plan["blocks"], plan["skip"])
    keep = {b["id"] for b in plan["blocks"]} | {f"skip{k}" for k in range(1, len(plan["skip"]) + 1)}
    for f in os.listdir(run.p("blocks")) if os.path.isdir(run.p("blocks")) else []:
        if f.endswith((".material.md", ".note.md")) and f.split(".")[0] not in keep:
            os.remove(run.p("blocks", f))
    sc = llm.step_cfg("block")
    model, effort = sc["model"], sc.get("effort")
    common = common_text()
    block_md = read_prompt(os.path.join(PROMPTS, "block.md"))
    jobs = []
    for b in plan["blocks"]:
        text = M.block_material(run.day, b["ranges"], b["id"], run.cutoff, run.out, own=own[b["id"]])
        # 缓存键 = 块材料（去掉第一行标题：块号、截止时刻不同不算变）+ 提示词模板 + 人物卡/作息 + 模型；导读、overview、看点不进键，免得中午、凌晨两次的措辞差异让笔记白跑
        key = hash_of(text.split("\n", 1)[1], common, block_md, sc["backend"], model, effort, llm.system_prompt())
        jobs.append((b, text, key))
    for k, (sk, ids) in enumerate(zip(plan["skip"], skip_sets), 1):      # skip 的段不逐句理解，但原文渲染出来，verify 查漏时能打开
        M.block_material(run.day, sk["ranges"], f"skip{k}", run.cutoff, run.out, own=ids)
    os.makedirs(run.p("cache"), exist_ok=True)
    tot = {"calls": 0, "cached": 0, "seconds": 0, "cost": 0}
    snap = core.load_json(run.p(NOON_SNAP)) or {}         # 夜里沿用的中午块：中午的笔记和材料指纹（snapshot_noon）

    def one(job):
        b, text, key = job
        cpath = run.p("cache", f"block_{key}.json")
        hit = None if run.force else core.load_json(cpath)
        if hit and hit.get("note"):
            log(f"  {b['id']} 材料和提示词没变，沿用缓存")
            run.record(kind="call", step="block", label=b["id"], backend=sc["backend"], model=model, effort=effort, ok=True, seconds=0, cached=True, cost=0, key=key)
            note = hit["note"]
            return b["id"], note, True, {}
        # 中午沿用的块：严格的缓存键（含人物卡、先验、模型）没中，但中午的笔记对应的句子、电脑线消息、画面和现在一样，就直接用中午的笔记
        # （手机使用、位置这些背景行会随数据补全小改，人物卡、先验在中午到夜里之间也可能改，这些不让一块白重跑；要全部重做加 --force）
        sn = snap.get(b["id"]) if (b.get("frozen") and not run.force) else None
        if sn and sn.get("note"):
            if sn.get("soft") == chunk.soft_hash(text):
                log(f"  {b['id']} 沿用中午的笔记（句子、电脑线消息、画面没变）")
                core.save_json(cpath, {"key": key, "note": sn["note"], "block": b["id"], "saved": time.strftime("%Y-%m-%dT%H:%M:%S"), "from": "noon"})
                run.record(kind="call", step="block", label=b["id"], backend=sc["backend"], model=model, effort=effort, ok=True, seconds=0, cached=True, noon=True, cost=0, key=key)
                return b["id"], sn["note"], True, {}
            log(f"  {b['id']} 中午的笔记不能用：这一块的句子、电脑线消息或画面比中午多了或改了（中午之后才转写出来的、才传回的），重新理解")
        body = fill(block_md, overview=plan["overview"], focus=focus_text(plan, b), block_title=b["title"], block_range=rng_txt(b),
                    guide=b["guide"] + (f"（可能是：{b['who_hint']}）" if b["who_hint"] else ""))
        prompt = common + "\n\n" + fill(body, day=run.day, cutoff=run.cutoff_txt) + "\n\n===== 这一块的材料 =====\n" + text
        log(f"  {b['id']} 开始（{b['n']} 句 {b['chars']} 字，提示词 {len(prompt)} 字）")
        note, t = ask(run, "block", b["id"], prompt)
        core.save_json(cpath, {"key": key, "note": note, "block": b["id"], "saved": time.strftime("%Y-%m-%dT%H:%M:%S")})
        log(f"  {b['id']} 完成 {t['seconds']:.0f}秒 ${t['cost']:.3f}")
        return b["id"], note, False, t

    results, errors = {}, []
    with cf.ThreadPoolExecutor(PAR_BLOCKS) as ex:
        futs = {ex.submit(one, j): j[0]["id"] for j in jobs}
        for f in cf.as_completed(futs):
            try:
                bid, note, cached, t = f.result()
                results[bid] = note
                tot["cached" if cached else "calls"] += 1
                for k in ("seconds", "cost"):
                    tot[k] += t.get(k, 0)
            except Exception as e:  # noqa: BLE001
                errors.append((futs[f], e))
    failed = dict(errors)
    for b in plan["blocks"]:
        note = results.get(b["id"]) or (f"（本块理解失败（{why_short(failed[b['id']])}），没有笔记。这段时间的事没有被理解到，不是没发生；原文见 blocks/{b['id']}.material.md）"
                                        if b["id"] in failed else f"（本块没有笔记；原文见 blocks/{b['id']}.material.md）")
        M.write(run.p("blocks", f"{b['id']}.note.md"), note_header(b) + note.strip() + "\n")
    if failed:
        run.block_stats = {"total": len(plan["blocks"]), "failed": len(failed)}
        why_by_id = {bid: why_short(e) for bid, e in failed.items()}
        run.deg["block_failed"] = {"total": len(plan["blocks"]), "failed": len(failed), "ids": sorted(failed), "why": why_by_id}
        run.deg["missing_blocks"] = missing_blocks_of(plan, why_by_id)
        detail = "；".join(f"{bid}: {e}" for bid, e in errors)
        if blocks_mostly_failed(run.block_stats):
            raise RuntimeError(f"{len(plan['blocks'])} 块里 {len(failed)} 块没理解成功（超过一半）：{detail}")
        log(f"  有 {len(failed)}/{len(plan['blocks'])} 块没理解到（不到一半，照常往下做，用成功的块；缺的时段写进 problems）：{detail}")
        run.degraded["block"] = f"{len(failed)}/{len(plan['blocks'])} 块没理解到"
        tot["failed"] = len(failed)
    return tot


def blocks_mostly_failed(stats):
    """超过一半的块失败才算「大部分失败」，整次停下（不跑后面贵的步骤、不发布，run_understand 发飞书说原因，自动重跑接着做——成功的块有缓存，重跑只补失败的）。
    少数块失败（不到一半）照常往下做，用成功的块，缺的时段写进 05_degraded.json 的 missing_blocks 和 problems。
    （10-17 早上这里曾被改成「有一块失败就停」，本人纠正：出问题别整个停摆，改回按「过半」。正好一半不算过半，照常发布。）"""
    return bool(stats) and stats.get("total", 0) > 0 and stats["failed"] * 2 > stats["total"]


# ---------------------------------------------------------------- 降级：缺了什么、为什么停（<日期>/05_degraded.json，skel/publish.py 读它进 problems 和 07_published 的 missing_blocks）
STEP_SENTENCE = {
    "voice": "声纹打分这步没成功（{why}），说话人是不是{who}只能靠转写和上下文判断，可能不准",
    "other": "其他线（定位、出行、步数、通知、短信通话、应用）这步没成功（{why}），这些线的事这次没有整理进来",
    "cross": "串联这步没成功（{why}），成稿是直接用各块笔记和各线摘要写的，跨段、跨线的联系和同一个人的判断可能不全",
    "verify": "回原文核对这步没成功（{why}），决定和待办没有让模型回原文核对（脚本的原话核对照常做了）",
}
STEP_OUT = {"voice": None, "other": "02_其他线.note.md", "cross": "03_跨线.md", "verify": "04_核对.md"}
STEP_ZH = {"material": "整理材料（material）", "voice": "声纹打分（voice）", "plan": "分块（plan）", "block": "分块理解（block）", "compose": "收口成稿（compose）",
           "check": "原话核对（check）", "publish": "发布（publish）", "other": "其他线", "cross": "跨线串联", "verify": "回原文核对", "edit": "综合判断"}


class PremiseMissing(RuntimeError):
    """前提缺失：做出来也没有意义（当天没有任何材料、有录音但一句都没转出来），不是重试能好的事，停下并说清楚。"""


UNTRANSCRIBED_MARK = "录音文件没转写成文字"       # premise_problem 里「有录音没转出来」那句话的固定部分；stop_info 靠它认出「在等转写」


def _hm_up(t, up):
    """'08:20:28' → '08:20'；up=True 时有秒数就进一分钟（结束时刻用），最多 23:59。"""
    parts = [int(x) for x in str(t).split(":")] + [0, 0]
    h, m, s = parts[0], parts[1], parts[2]
    if up and s:
        m += 1
    if m >= 60:
        h, m = h + 1, 0
    if h >= 24:
        h, m = 23, 59
    return f"{h:02d}:{m:02d}"


def missing_blocks_of(plan, why_by_id):
    """没理解到的块 → [{"start": "HH:MM", "end": "HH:MM", "why": 一句话原因}]（格式固定，网页按它显示）。一个块有几段时间范围就写几条，按开始时刻排。"""
    out = []
    for b in plan["blocks"]:
        if b["id"] in why_by_id:
            out += [{"start": _hm_up(a, False), "end": _hm_up(z, True), "why": why_by_id[b["id"]]} for a, z in b["ranges"]]
    return sorted(out, key=lambda x: (x["start"], x["end"]))


def missing_sentences(missing):
    """没理解到的时段 → 给本人看的完整句子（进飞书「⚠️」行和 07_published 的 problems）：两段以内逐段写，更多的合成一句。"""
    if not missing:
        return []
    rng = lambda m: f"{m['start']}–{m['end']}"
    if len(missing) <= 2:
        return [f"{rng(m)} 这段没理解到（{m['why']}），这段的事可能漏了" for m in missing]
    whys = list(dict.fromkeys(m["why"] for m in missing))
    shown = "、".join(rng(m) for m in missing[:3]) + (" 等" if len(missing) > 3 else "")
    return [f"有 {len(missing)} 段没理解到（{shown}，共 {len(missing)} 段；原因：{'、'.join(whys[:2])}），这几段的事可能漏了"]


def deg_problems(deg):
    """05_degraded.json 里要给本人看的话：没理解到的时段在前，再是降级的步骤。"""
    out = missing_sentences(deg.get("missing_blocks") or [])
    for s in DEGRADABLE:
        x = (deg.get("steps") or {}).get(s)
        if x:
            out.append(x["sentence"])
    return out


def reset_deg(run, names):
    """读已有的 05_degraded.json（同一个模式的才算），这次要跑的步骤对应的部分清零（跑了才知道新结果），没跑的保留；stop 总是清掉。"""
    old = core.load_json(run.p(DEGRADED_NAME), {}) or {}
    if old.get("mode") == run.mode:
        run.deg.update(missing_blocks=list(old.get("missing_blocks") or []), block_failed=old.get("block_failed"), steps=dict(old.get("steps") or {}))
    if "plan" in names or "block" in names:
        run.deg.update(missing_blocks=[], block_failed=None)
    for s in DEGRADABLE:
        if s in names:
            run.deg["steps"].pop(s, None)
    run.deg["stop"] = None


def save_deg(run):
    doc = {"day": run.day, "mode": run.mode, "cutoff": run.cutoff, "run": run.run_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "missing_blocks": run.deg["missing_blocks"], "block_failed": run.deg["block_failed"], "steps": run.deg["steps"],
           "problems": deg_problems(run.deg), "stop": run.deg["stop"]}
    with LOG_LOCK:
        core.save_json(run.p(DEGRADED_NAME), doc, indent=1)
    return doc


def degrade_step(run, name, e):
    """other、cross、verify 重试后仍失败：不算整次失败，登记缺了什么，照常往下做。
    这一步的旧产物（可能是上一次——比如中午那次——留下的）删掉，免得后面的步骤把旧的当成这次的；cross 失败时给后面的步骤一份没经跨线整理的原料。"""
    why = why_short(e)
    run.deg["steps"][name] = {"why": why, "sentence": STEP_SENTENCE[name].format(why=why, who="、".join(VS.names()) or "别人"), "error": re.sub(r"\s+", " ", str(e))[:300]}
    run.degraded[name] = why
    path = run.p(STEP_OUT[name]) if STEP_OUT.get(name) else None
    if path and os.path.exists(path):
        os.remove(path)
    if name == "cross":
        try:
            M.write(path, cross_fallback(run))
        except Exception as e2:  # noqa: BLE001  降级材料做不出来就让后面读到「未交」
            log(f"  跨线串联的降级材料也没做成（后面按「未交」处理）：{type(e2).__name__}: {e2}")
    run.record(kind="note", step=name, note=f"{name} 失败，降级：照常往下做", error=why)


def stop_info(run, name, e):
    """硬失败（要停下）的原因，一句给本人看的话。"""
    why = why_short(e)
    if isinstance(e, PremiseMissing):
        out = {"step": name, "why": str(e), "premise": True}
        if UNTRANSCRIBED_MARK in str(e):
            out["wait"] = "transcribe"      # 在等录音转写（手机在外面没拉回来、转写没跑完、转写额度暂时用尽）：预期内的等待，不是故障；run_understand 的失败提醒据此先不发
        cmds = lines_cmds(run.day) if "没有可整理的材料" in str(e) else ""
        if cmds:
            out["next"] = cmds          # 给接手的 AI 看的命令：进日志，不进推送（推送正文只说人话）
        return out
    if name == "block" and run.block_stats:
        st = run.block_stats
        return {"step": name, "why": f"{st['total']} 块里 {st['failed']} 块没理解成功（超过一半，{'、'.join(dict.fromkeys(run.deg['block_failed']['why'].values()))[:60]}），"
                                     "剩下的内容不到一半，做出来会漏掉大半天，没有意义"}
    if name == "plan":
        return {"step": name, "why": f"{STEP_ZH[name]}这步失败了（{why}），后面的步骤都靠它，没法往下做"}
    if name == "compose":
        return {"step": name, "why": f"{STEP_ZH[name]}这步失败了（{why}），没有成稿可发，也没有可以降级的办法"}
    return {"step": name, "why": f"{STEP_ZH.get(name, name)}这步失败了（{why}）"}


# 前提：做出来有没有意义
MEDIA_STATE_DIRS = ("recorder", "app_call", "apprec", "call")


def recording_files_of_day(base, day, cut):
    """audio/ 下各目录里属于这一天（开始在截止之前）的录音文件名（从文件名里的时间认；认不出的不算）。"""
    d0 = core.day0(day)
    out = []
    for sub in MEDIA_STATE_DIRS:
        dp = os.path.join(base, "audio", sub)
        if not os.path.isdir(dp):
            continue
        for f in os.listdir(dp):
            if f.startswith(".") or f.endswith((".partial", ".pulling")):      # .pulling 是 capture_pull 拉了一半（或崩溃留下）的半成品，不是录音文件；11-10 它被当成「没转写的录音」拦下了上午整理
                continue
            m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})点(\d{1,2})分", f)
            if m:
                t = dt.datetime(*map(int, m.groups()))
            else:
                m = re.search(r"(\d{8})[_-]?(\d{6})", f)
                if not m:
                    continue
                try:
                    t = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                except ValueError:
                    continue
            if 0 <= t.timestamp() - d0 < cut:
                out.append(f"{sub}/{f}")
    return out


def unprocessed_recordings(base, day, cut):
    """这天有录音文件、但没转写成功的：状态里记着出错（不含 MiniMax 判无人声：那是正常的），或者状态里根本没有这个文件、或一秒都没处理。返回文件名列表。"""
    st = core.load_json(os.path.join(base, "audio", ".proc_state.json"), {}) or {}
    bad = []
    for key in recording_files_of_day(base, day, cut):
        v = st.get(key)
        err = str((v or {}).get("error") or "") if isinstance(v, dict) else ""
        if not isinstance(v, dict):
            bad.append(key)
        elif "HTTP 422" in err and ("No clear speaker" in err or "(711)" in err):
            continue          # MiniMax 判无人声：正常，不是转写失败
        elif err:
            bad.append(key)
        elif not v.get("finished") and not v.get("done_sec"):
            bad.append(key)
    return bad


def other_material(ctx, day):
    """除录音文字外，这天还有哪些材料（名字列表）。没有任何一样 + 没有一句录音文字 = 做出来没有意义。"""
    have = []
    for name, val in (("定位", ctx.loc_evs), ("通知", ctx.notif_rows), ("通话短信", ctx.tel_evs), ("步数", ctx.walk_evs), ("眼镜画面", ctx.scenes), ("照片", ctx.photo_list)):
        if val:
            have.append(name)
    if ctx.unlocks:
        have.append("手机使用")
    for line in LINES:
        if line not in M.NO_SUMMARY_LINES and read(os.path.join(ROOT, line, "摘要", f"{day}.md")).strip():
            have.append(f"{line}线摘要")
    return have


def phone_material(ctx, day):
    """手机来的材料（语音以外的定位、通知、短信通话、步数、手机使用、画面、照片）的名字列表，不含各线摘要；语音在 ctx.sents。空 = 这天手机这边什么都没有。"""
    names = [n for n in other_material(ctx, day) if not n.endswith("线摘要")]
    return (["录音文字"] if ctx.sents else []) + names


def lines_hint(day):
    """材料全空时指一条路：开着的线可能还没交这天的东西。只列配置里开着的线。这句会写进停下的原因、进推送给本人看，所以只说人话，不放命令（命令见 lines_cmds）。"""
    hints = []
    if prconfig.get("lines.pc", False):
        hints.append(f"电脑线 {day} 的摘要还没出（定时任务会自己出，没出会补跑）")
    if prconfig.get("lines.wechat", False):
        hints.append(f"微信线 {day} 的摘要还没出")
    if prconfig.get("lines.phone", False) or prconfig.get("lines.app", False):
        try:
            from sched import jobs as J
            reg = J.phone_registered(prconfig.config())
        except Exception:  # noqa: BLE001
            reg = True
        hints.append("手机线这天没拉到数据（看看手机连上没有）" if reg else "手机还没登记，手机线没有数据（登记后才会有）")
    return ("。" + "；".join(hints)) if hints else ""


def lines_cmds(day):
    """给接手的 AI 看的下一步命令（只进日志和终端，不进推送）。"""
    try:
        from sched import jobs as J
        py = J.cli_python()
    except Exception:  # noqa: BLE001
        py = "python3"
    cmds = []
    if prconfig.get("lines.pc", False):
        cmds.append(f"电脑线先交 {day} 的摘要：{py} pcline/run.py day {day}（会调模型；只想看这台电脑能读到什么，加 --dry-run）")
    if prconfig.get("lines.wechat", False):
        cmds.append(f"微信线先跑完（任务 wxl-night 或 wxl-am-final，daily-pilot full jobs 查）")
    if prconfig.get("lines.phone", False) or prconfig.get("lines.app", False):
        cmds.append(f"手机线：daily-pilot full doctor 看手机连上没有")
    return "；".join(cmds)


def premise_problem(run, ctx=None):
    """前提检查：返回一句话原因（要停下）；空串 = 可以做。
    1) 一句录音文字都没有，而这天明明有录音文件没转出来（转写失败、还没转）：照做会把「没说话」当成事实写进日报，所以停；
    2) 没有可用的录音文字（空，或全被丢弃），其他材料（定位、通知、短信通话、步数、应用使用、画面、各线摘要）也全是空：没有东西可理解，停。
    有录音文字、或没录音文字但有别的材料：照做（缺的部分另有 problems 说明）。"""
    ctx = ctx or run.ctx()
    if ctx.sents:
        return ""
    n_all = sum(1 for x in ctx.all_sents if x["t"] < ctx.cut)
    if n_all == 0:
        bad = unprocessed_recordings(ctx.base, run.day, ctx.cut)
        if bad:
            return (f"这天有 {len(bad)} 个{UNTRANSCRIBED_MARK}（{'、'.join(os.path.basename(x) for x in bad[:3])}{' 等' if len(bad) > 3 else ''}），一句录音文字都没有；"
                    "照做会把「没说话」当成事实，所以不整理，等转写补上再做")
    have = other_material(ctx, run.day)
    if not have:
        return "这天没有可整理的材料：没有录音文字，定位、通知、短信通话、步数、手机使用、画面、各线摘要也都是空的" + lines_hint(run.day)
    return ""


def all_block_notes(run, plan):
    parts = []
    for b in plan["blocks"]:
        parts.append(read(run.p("blocks", f"{b['id']}.note.md")) or f"# 块 {b['id']}（没有笔记）\n")
    return "\n\n".join(parts)


def skip_text(run, plan):
    if not plan["skip"]:
        return ""
    ctx = run.ctx()
    out = ["", "## plan 判为外放、杂音、睡觉而跳过的语音（没有逐句理解；原文在 blocks/skip<序号>.material.md）"]
    for k, s in enumerate(plan["skip"], 1):
        sents = M.sentences_in(ctx, s["ranges"])
        first = f"「{sents[0]['text'].strip()[:40]}」" if sents else ""
        me = [x for x in sents if (x["score"] or 0) >= 0.6]
        out.append(f"- skip{k} {'、'.join('–'.join(r) for r in s['ranges'])}（{s['n']} 句 {s['chars']} 字）原因：{s['why']}；开头 {first}；"
                   f"声纹像本人（本分≥0.60）{len(me)} 句" + VS.hit_counts_text(sents) + ("；像本人的有：" + "｜".join(f"{M.hms(x['t'])}「{x['text'].strip()[:24]}」" for x in me[:5]) if me else ""))
    return "\n".join(out)


def step_other(run):
    if not [n for n in other_material(run.ctx(), run.day) if not n.endswith("线摘要")]:
        # 定位、通知、短信通话、步数、手机使用、画面都是空的：没有东西可写笔记，不调模型（2026-10-21：纯电脑线的一天也白调一次）
        M.write(run.p("02_其他线.note.md"), "（这天没有定位、通知、短信通话、步数、手机使用的材料，这一步没有调模型。）\n")
        log("  这天没有定位、通知等其他线的材料，这一步不调模型")
        return None
    material = read(run.p("02_其他线.material.md"))
    text, tot = ask(run, "other", "other", build_prompt("other.md", material, run))
    M.write(run.p("02_其他线.note.md"), text.strip() + "\n")
    return tot


def line_summary(run, line):
    path = os.path.join(ROOT, line, "摘要", f"{run.day}.md")
    text = read(path)
    return path, (text.rstrip("\n") + excluded_ads(run, line) + "\n" if text.strip() else "未交")


def excluded_ads(run, line):
    """微信线没收进摘要、但可能藏着对本人的要求的会话，接在微信线摘要后面给串联看（读它的覆盖说明 excluded_names）：
    「广告推送」：判为广告、推送的会话（名字、条数、一句话；模型判的还带 history 往来历史：总条数、本人发过几条、来往天数）；
    「群@所有人带要求」：群里 @所有人 的公告按规矩不收，其中带「请回复、务必、截止」这类措辞的（群名、条数、那条的前 100 字）。
    2026-10-23 加：10-22 23:42 TGO 成都马会长发给会员的群发式通知（要交公司 logo 和介绍、次日中午截止）被线里的模型判成广告，
    整理这边一个字都看不到，漏了，本人第二天上午才发现。误判的靠名字和一句话捡回来；同日微信线加了往来历史和 @所有人带要求两列，一并接上。
    两类都没有时返回空串（材料和以前一字不差）。"""
    if line != "微信":
        return ""
    cov = core.load_json(os.path.join(ROOT, line, "覆盖", f"{run.day}.json"), {}) or {}
    ex = cov.get("excluded_names") or {}
    ads = [a for a in (ex.get("广告推送") or []) if isinstance(a, dict) and a.get("name")]
    atall = [a for a in (ex.get("群@所有人带要求") or []) if isinstance(a, dict) and a.get("name")]
    if not ads and not atall:
        return ""
    raw = os.path.join(ROOT, line, "原料", run.day, "chats")
    out = []
    if ads:
        out += ["", "", f"### 微信线判为广告、推送，没收进上面摘要的会话（只有名字和一句话；原文在 {raw}/ 下以会话名开头的文件，可用 Read 打开）",
                "> 线里按「本人没回应、像广告」判的，会误判。哪条其实是认识的人或本人所在的组织（会长、老师、校友会、群主）对本人提的具体要求"
                "（要交东西、要报名、有截止时间），就打开原文核对，当正常消息处理：决定、待办照常列，写明出处是这个会话。真是广告的不用提。"
                "带「往来」的是这个人在微信里的全部历史：本人发过的条数多，说明是熟人，更要打开看；本人几乎没发过的多半真是广告。"]
        out += [f"- {a['name']}（{a.get('n', '?')} 条{history_note(a.get('history'))}）：{a.get('gist') or ''}" for a in ads]
    if atall:
        out += ["", "", f"### 群里 @所有人 的公告，带要求或截止时间的（线里按规矩不收进摘要，只给你看；原文在 {raw}/ 下以群名开头的文件）",
                "> 多数是群发的活动预告。哪条是本人所在的组织要本人做事（报名、回复、交材料、有截止时间），而且和本人这几天的事对得上，"
                "就打开原文核对，照常列待办或提醒，写明出处是这个群；和本人无关的不用提。"]
        out += [f"- {a['name']}（被丢的 @所有人 {a.get('n', '?')} 条）：{a.get('gist') or ''}" for a in atall]
    return "\n".join(out)


def history_note(h):
    """广告推送一项的往来历史 {total, me, days} 写成「；往来 603 条，本人发过 3 条，323 天」；没有就空串。"""
    if not isinstance(h, dict) or h.get("total") is None:
        return ""
    return f"；往来 {h.get('total')} 条，本人发过 {h.get('me', '?')} 条，{h.get('days', '?')} 天"


def cross_material(run):
    """cross 的输入材料（文件路径 + 各块笔记 + 其他线笔记 + 眼镜画面 + 各线摘要）。cross 失败时 cross_fallback 也用它。"""
    plan = load_plan(run)
    blocks = sorted(os.listdir(run.p("blocks"))) if os.path.isdir(run.p("blocks")) else []
    mats = [f for f in blocks if f.endswith(".material.md")]
    paths = [f"## 材料文件路径（可用 Read、Grep 打开核对）"]
    if mats:        # 纯电脑线的一天没有分块（没有手机语音），不列一个空目录
        paths.append(f"- 各块逐句材料：{run.p('blocks')}/（{'、'.join(mats)}）")
    paths += [f"- 全天骨架：{run.p('00_骨架.md')}",
             f"- 其他线材料（定位、通知、短信通话、应用使用）：{run.p('02_其他线.material.md')}"]
    if os.path.exists(run.transcripts):
        paths.append(f"- 手机文字稿原文（jsonl，t 是时间戳）：{run.transcripts}")
    sections = ["\n".join(paths), f"## 各块笔记（按时间；逐句原文在 {run.p('blocks')}/<块>.material.md）\n\n" + all_block_notes(run, plan) + skip_text(run, plan),
                f"## 其他线笔记（{run.p('02_其他线.note.md')}）\n" + read(run.p("02_其他线.note.md"), "未交")]
    pics = read(run.p(PH.MD_NAME))
    if pics.strip():      # 眼镜画面（看图模型的粗略描述）：「画面 ↔ 声音」的材料；没拍、没看图就没有这一节，提示词和以前一字不差
        paths.append(f"- 眼镜画面逐段描述（看图模型的粗略描述）：{run.p(PH.MD_NAME)}；每张的去留见 {run.p(PH.CLEAN_NAME)}；原图在 {os.path.join(ROOT, '眼镜', '原料', run.day)}/（可用 Read 打开）")
        sections[0] = "\n".join(paths)
        sections.append(f"## 眼镜画面（{run.p(PH.MD_NAME)}；粗略描述，可能不准，不认人，只作线索）\n" + pics)
    for line in LINES:
        if not M.line_active(line, run.day, root=ROOT):
            continue
        if line in M.NO_SUMMARY_LINES:      # 眼镜线不出摘要（本人 2026-10-17 定）：画面在上面「眼镜画面」一节，不把缺摘要当问题
            paths.append(f"- {line}线不出摘要（照片在 photos 一步逐张看图）；清单 {os.path.join(ROOT, line, '清单', run.day + '.json')}")
            sections[0] = "\n".join(paths)
            continue
        path, text = line_summary(run, line)
        sections.append(f"## {line}线摘要（{path}）\n{text}")
    return "\n\n".join(sections)


def step_cross(run):
    plan = load_plan(run)
    text, tot = ask(run, "cross", "cross", build_prompt("cross.md", cross_material(run), run, overview=plan["overview"], focus=focus_text(plan)))
    M.write(run.p("03_跨线.md"), text.strip() + "\n")
    return tot


def cross_fallback(run):
    """cross（串联）重试后仍失败时，写进 03_跨线.md 的降级材料：没经串联整理的原料（cross 的输入原样，里面就有各块笔记），让 verify、compose 还有东西可读，
    成稿时知道这不是串联过的。降级的事另在 05_degraded.json 和 problems 里说明。"""
    return ("（串联这一步没成功，下面是没经串联整理的原料：各块笔记、其他线笔记、各线摘要原样。请直接按这些整理，不要当作已经串联过。）\n\n"
            + cross_material(run) + "\n")


def step_verify(run):
    why = no_speech_reason(run)
    if why:         # 回原文核对是拿决定和待办去对手机语音的逐句原文；没有手机语音就没有可对的原文，直接跳过（不算问题）
        M.write(run.p("04_核对.md"), f"（{why}，回原文核对这一步没有做；脚本的原话核对照常做。）\n")
        log(f"  {why}，回原文核对（verify）跳过")
        return None
    blocks_dir = run.p("blocks")
    lines = [f"- 各块逐句原文（带时间和声纹分，按块）：{run.p('blocks')}/ 下的 *.material.md："
             + "、".join(f for f in sorted(os.listdir(blocks_dir) if os.path.isdir(blocks_dir) else []) if f.endswith(".material.md")),
             f"- 全天骨架（语音段表、停留、通话）：{run.p('00_骨架.md')}",
             f"- 其他线材料（通知、短信、应用使用、定位）：{run.p('02_其他线.material.md')}",
             f"- 各块笔记：{run.p('blocks')}/ 下的 *.note.md"]
    if os.path.exists(run.transcripts):
        lines.append(f"- 手机文字稿原文（jsonl）：{run.transcripts}")
    if os.path.exists(run.p(PH.MD_NAME)):
        lines.append(f"- 眼镜画面逐段描述（看图模型的粗略描述）：{run.p(PH.MD_NAME)}；缩小图在 {run.p('photos')}/（文件名是原图 sha 前 16 位，对应关系在 00_画面.json 的 photos[].sha）；每张的去留见 {run.p(PH.CLEAN_NAME)}")
    for line in LINES:
        if not M.line_active(line, run.day, root=ROOT):
            continue
        if line in M.NO_SUMMARY_LINES:
            lines.append(f"- {line}线不出摘要（照片逐张看图的结果见上面的画面描述）；{line}线原料目录：{os.path.join(ROOT, line, '原料', run.day)}/；清单 {os.path.join(ROOT, line, '清单', run.day + '.json')}")
            continue
        path, text = line_summary(run, line)
        lines.append(f"- {line}线摘要：{path}" + ("" if text != "未交" else "（未交）") + f"；{line}线原料目录：{os.path.join(ROOT, line, '原料', run.day)}/")
    text, tot = ask(run, "verify", "verify", build_prompt("verify.md", read(run.p("03_跨线.md"), "未交"), run, paths="\n" + "\n".join(lines), focus=focus_text(load_plan(run))))
    M.write(run.p("04_核对.md"), text.strip() + "\n")
    return tot


def event_stream(run):
    ev = core.load_json(core.events_path(run.day))
    if not ev:
        return "（这天还没有时间线事件）"
    # 眼镜画面（lane「画面」）不进事件流：它们是 photos 步骤写进 inbox 的，时间线要到下次重建才有，进不进流会因跑的先后而不一样；画面内容已经在各步材料里
    # 对话（lane「对话」）也不进：它是上一次成稿派生出来的（collect.conversations），进了流 compose 会引用它而不是底下的人声段，
    # 成稿反过来又靠自己上一版撑着；2026-10-16 凌晨那次 core 全引用了试运行留下的对话事件，发布时 5 个编号全丢
    events = [e for e in ev.get("events", []) if (run.cutoff is None or e["s"] < M.parse_cutoff(run.cutoff)) and e.get("lane") not in ("画面", "对话")]
    return narrate.stream(events, {k: v for k, v in (ev.get("gaps") or {}).items() if k != "对话"})


def degraded_note(run):
    """compose 材料末尾的「这次没做成的部分」：有时段没理解到、有步骤降级时才有（正常时材料和以前一字不差）。让成稿不把没理解到的时段写成「没动静」。"""
    d, lines = run.deg, []
    if d.get("missing_blocks"):
        lines.append("- 这些时段的录音没有逐句理解到（模型调用失败，块笔记是空的）：" + "、".join(f"{m['start']}–{m['end']}" for m in d["missing_blocks"])
                     + "。这不是这几段没发生事：成稿里不要把它们写成没动静、没事；别处材料（通知、定位、各线摘要）提到的可以写，写不出就不写，不要凭空补。")
    for s in DEGRADABLE:
        if s in (d.get("steps") or {}):
            lines.append("- " + d["steps"][s]["sentence"] + "。")
    if not lines:
        return ""
    return "\n\n## 这次没做成的部分（模型调用失败，不是当天没发生事；拿不准的按最佳猜测写、注明把握，别写得太肯定，也不要为这些缺口去问本人）\n" + "\n".join(lines)


def step_compose(run):
    material = "\n\n".join([f"## 跨线串联（03_跨线.md）\n{read(run.p('03_跨线.md'), '未交')}", f"## 核对结果（04_核对.md）\n{read(run.p('04_核对.md'), '未交')}",
                            f"## 其他线笔记（02_其他线.note.md）\n{read(run.p('02_其他线.note.md'), '未交')}"]) + degraded_note(run)
    raw, tot = ask(run, "compose", "compose", build_prompt("compose.md", material, run, stream=event_stream(run)), as_json=True)
    for k, d in (("decisions", []), ("todos", []), ("story", ""), ("core", []), ("hours", {}), ("links", []), ("people", []), ("questions", []), ("misc", [])):
        raw.setdefault(k, d)
    core.save_json(run.p("05_成稿.json"), raw, indent=1)
    save_event_snapshot(run)
    return tot


def save_event_snapshot(run):
    """成稿里的 ids 是 compose 这一刻 events/日期.json 里的事件编号。编号 = 泳道 + 开始时刻（+字母），时间线一重建（录音时间校正、
    微信线或电脑线重出、对话泳道换了日报）就可能指向别的事件，所以把当时每个事件的 编号/泳道/类型/起止/标题 存下来，
    发布时（tl/skel_narr.py）按泳道、标题、时间把旧编号对到新事件。05_meta.json 记这份成稿是哪次运行（模式、截止）出的。"""
    ev = core.load_json(core.events_path(run.day)) or {}
    snap = [{"id": e["id"], "lane": e["lane"], "kind": e.get("kind", ""), "s": e["s"], "e": e["e"], "title": e.get("title", "")} for e in ev.get("events", [])]
    core.save_json(run.p("05_events_snapshot.json"), {"day": run.day, "events_generated": ev.get("generated"), "n": len(snap), "events": snap})
    core.save_json(run.p("05_meta.json"), {"day": run.day, "mode": run.mode, "cutoff": run.cutoff, "run": run.run_id,
                                          "composed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1)


# ---------------------------------------------------------------- selfcheck：问之前先查（skel/prompts/selfcheck.md，脚本部分在 skel/selfcheck.py；2026-10-20 加）
def selfcheck_files(run):
    return [run.p(n) for n in S.NAMES]


def selfcheck_doc(run, comp=None):
    """judge、edit 要用的自查结果：开关开着（selfcheck 和 edit）、05_自查.json 在、是现在这份成稿出的（哈希对得上）、模式一致、至少一条。否则 None（下游完全按没有自查走）。"""
    if not features.selfcheck_on():
        return None
    doc = core.load_json(run.p(S.NAME))
    if not S.usable(doc, comp_hash(run.p("05_成稿.json")), run.mode):
        return None
    return doc


def kbindex_update(why):
    """本机全文索引（skel/kbindex.py，.vault-meta/kbindex.sqlite）增量更新一次，让自查搜到刚写回的 wiki（2026-10-21 接入）。
    没变化 0.1–0.2 秒；失败、超时只记日志，不挡主流程。隔离目录跑（测试、沙盒：设了 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）或 SKEL_KBINDEX=off 时不跑。"""
    if os.environ.get("SKEL_TL_ROOT") or os.environ.get("SKEL_UNDERSTAND_ROOT") or os.environ.get("SKEL_KBINDEX", "").lower() in ("off", "0", "no", "false"):
        return
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "skel", "kbindex.py"), "update"], capture_output=True, text=True, timeout=180)
        tail = (r.stdout or r.stderr or "").strip().splitlines()[-1:] or [""]
        log(f"全文索引更新（{why}）：退出码 {r.returncode}，{time.time() - t0:.1f} 秒　{tail[0][:160]}")
    except Exception as e:  # noqa: BLE001
        log(f"全文索引更新（{why}）没成（不影响整理）：{type(e).__name__}: {str(e)[:200]}")


def step_selfcheck(run):
    """compose 之后、judge 和 edit 之前：成稿里「要问本人的问题」和「要本人答复的待办」，先去原料、知识库、账本、本人以前的回答里逐条查（sonnet，只读工具）。
    失败（出错、超时、全批没结果）不算理解失败（和 judge、edit 一样）：写 05_自查.fail.json，judge 和 edit 按没有自查走。"""
    if not features.selfcheck_on():
        raise RuntimeError("selfcheck 开关关着或 edit 没开（skel/features.json）；临时打开用 --features edit,selfcheck")
    comp = core.load_json(run.p("05_成稿.json"))
    if not comp:
        raise RuntimeError("没有 05_成稿.json，先跑 compose")
    for f in selfcheck_files(run):
        if os.path.exists(f):
            os.remove(f)
    kbindex_update("自查前")
    try:
        return _selfcheck(run, comp)
    except Exception as e:  # noqa: BLE001  AgentPending 是 BaseException，不会被这里吞
        err = f"{type(e).__name__}: {e}"
        log(f"✗ selfcheck 失败（不影响理解，judge 和 edit 按没有自查走）：{err[:400]}")
        core.save_json(run.p("05_自查.fail.json"), {"error": err, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "run": run.run_id,
                                                 "src_hash": comp_hash(run.p("05_成稿.json"))}, indent=1)
        run.record(kind="note", step="selfcheck", note="selfcheck 失败，judge 和 edit 按没有自查走", error=err)
        run.soft_fail["selfcheck"] = err
        return None


def _selfcheck(run, comp):
    items, over = S.collect(comp)
    src_hash = comp_hash(run.p("05_成稿.json"))
    sc = llm.step_cfg("selfcheck")
    tot = {"calls": 0, "seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0}
    if over:
        log(f"  要查的超过 {S.MAX_ITEMS} 条，这些没查（按没有自查走）：{'、'.join(over)}")
    if not items:
        log("  成稿里没有要问本人的问题，也没有要本人答复的待办")
        doc = S.merge(run.day, run.mode, run.cutoff, src_hash, run.run_id, [], {}, [], over, [], {}, sc["model"])
        core.save_json(run.p(S.NAME), doc, indent=1)
        M.write(run.p("05_自查.md"), S.render_md(doc))
        return tot
    bs = S.batches(items)
    where = S.where_text(run.day, run.out, ROOT, core.VAULT)
    roots = S._roots(ROOT)
    if core.VAULT:
        os.environ.setdefault("QUERY_VAULT", core.VAULT)          # 模型跑的 query.py 找知识库用（和 judge.query_rows 一样；llm.bash_env 把它带进子进程）
    log(f"  自查：{len(items)} 条（问题 {sum(1 for i in items if i['kind_of'] == 'question')}、待办 {sum(1 for i in items if i['kind_of'] == 'todo')}），分 {len(bs)} 批")

    def one(n, batch):
        mat = S.material(batch, n, len(bs), run.day, run.mode, run.cutoff, run.p("05_成稿.json"))
        prompt = build_prompt("selfcheck.md", mat, run, where=where)
        log(f"  自查批 {n} 开始（{len(batch)} 条，提示词 {len(prompt)} 字）")
        raw, t = ask(run, "selfcheck", f"S{n}", prompt, as_json=True)
        log(f"  自查批 {n} 完成 {t['seconds']:.0f}秒 ${t['cost']:.3f}")
        return n, batch, raw, t

    rows, missing, failed = {}, [], []
    with cf.ThreadPoolExecutor(min(S.PAR, len(bs))) as ex:
        futs = {ex.submit(one, n, b): (n, b) for n, b in enumerate(bs, 1)}
        for f in cf.as_completed(futs):
            n, b = futs[f]
            try:
                n, b, raw, t = f.result()
            except Exception as e:  # noqa: BLE001
                failed.append({"batch": n, "why": why_short(e), "items": [i["id"] for i in b]})
                missing += [i["id"] for i in b]
                log(f"  自查批 {n} 失败（这批的条目按没有自查走）：{why_short(e)}")
                continue
            r, miss = S.norm_batch(raw, b, roots)
            rows.update(r)
            missing += miss
            tot["calls"] += t.get("calls", 1)
            for k in ("seconds", "cost", "input_tokens", "output_tokens"):
                tot[k] += t.get(k, 0)
    if not rows:
        raise RuntimeError(f"{len(bs)} 批自查全部失败：{failed}" if failed else "模型回答了，但没有一条能用的结论（缺 verdict 或 answer）")
    doc = S.merge(run.day, run.mode, run.cutoff, src_hash, run.run_id, items, rows, sorted(set(missing)), over, failed,
                  {k: round(v, 3) if isinstance(v, float) else v for k, v in tot.items()}, sc["model"])
    core.save_json(run.p(S.NAME), doc, indent=1)
    M.write(run.p("05_自查.md"), S.render_md(doc))
    c = doc["counts"]
    log(f"自查：{len(items)} 条 → 查到 {c['found']}、推断 {c['inferred']}、仍要问 {c['ask']}、不问 {c['drop']}；没给结论 {len(doc['unchecked'])}；失败的批 {len(failed)} 个")
    for r in doc["items"]:
        if r["note"]:
            log(f"  {r['id']} {r['note']}")
    if failed:
        run.degraded["selfcheck"] = f"{len(failed)}/{len(bs)} 批自查失败"
    return tot


# ---------------------------------------------------------------- judge：研判（skel/prompts/judge.md，备材料、分组装包、规整、挂到 05b 在 skel/judge.py；2026-10-19 加）
JUDGE_DIR = "judge"
JUDGE_NAMES = ("05a_研判.json", "05a_研判.md", "05a_研判.fail.json")


def judge_files(run):
    return [run.p(n) for n in JUDGE_NAMES]


def matter_doc(run):
    if not features.matter_link_on():
        return None
    from skel import matter_link as ML
    doc = core.load_json(run.p(ML.NAME))
    meta = {"day": run.day, "mode": run.mode, "cutoff": run.cutoff, "src_hash": comp_hash(run.p("05_成稿.json"))}
    return doc if isinstance(doc, dict) and doc.get("input") == meta and doc.get("status") == "ok" else None


def link_matters(run, comp, ledger):
    """只在研判前调用。材料缺失或模型失败时走现有研判和发布。"""
    from skel import matter_link as ML, matter_sources as MS, reconcile as RC
    meta = {"day": run.day, "mode": run.mode, "cutoff": run.cutoff, "src_hash": comp_hash(run.p("05_成稿.json"))}
    path = run.p(ML.NAME)
    usage = {}
    try:
        core.save_json(path, {"input": meta, "status": "pending"}, indent=1)
        feed = MS.collect(run.day, run.cutoff, line_root=ROOT, transcripts=run.transcripts,
                          feedback_path=RC.answers_path(), events=core.load_json(core.events_path(run.day)))
        packet = ML.prepare(comp, ledger, feed, ML.history_rows(run.day, PH.UNDERSTAND_ROOT), run.day)
        raw = {}
        if packet["candidates"] or packet["events"]:
            prompt = read(os.path.join(PROMPTS, "matter_link.md")) + "\n\n" + json.dumps(packet, ensure_ascii=False)
            call = call_once(run, "matter_link", "跨来源事项归并", prompt)
            usage = {"calls": 1, **{k: call[k] for k in ("seconds", "cost", "input_tokens", "output_tokens", "cache_read", "cache_create")}}
            if not call["ok"]:
                raise AskFailed("跨来源归并模型调用未成功")
            raw = extract_json(call["result"])
            if not isinstance(raw, dict) or not isinstance(raw.get("todos"), dict) or not isinstance(raw.get("events"), list):
                raise ValueError("归并结果缺少 todos 或 events")
        doc = dict(ML.resolve(packet, raw), input=meta, status="ok")
        core.save_json(path, doc, indent=1)
        log(f"  跨来源归并：{len(doc['todos'])} 条待办关系、{len(doc['events'])} 组事件，覆盖见 {ML.NAME}")
        return usage
    except Exception as exc:  # noqa: BLE001  AgentPending 由原有研判续跑。
        log(f"  跨来源归并未使用（{type(exc).__name__}），沿用现有研判")
        core.save_json(path, {"input": meta, "status": "failed", "error_type": type(exc).__name__}, indent=1)
        return usage


def step_judge(run):
    """compose 之后、edit 之前：给每条待办和挂着的事先说清现在到哪了（已了结的写结论，还剩的给建议和判断）。要读很多上下文（人物页、项目页、近 7 天微信原文），
    所以不让 edit（opus）读，多加一轮 sonnet；edit 只拿精简结果。失败不算理解失败（和 edit 一样：写 05a_研判.fail.json，edit 完全按旧流程走）。"""
    if not features.judge_on():
        raise RuntimeError("judge 开关关着或 edit 没开（skel/features.json）；临时打开用 --features edit,judge")
    comp = core.load_json(run.p("05_成稿.json"))
    if not comp:
        raise RuntimeError("没有 05_成稿.json，先跑 compose")
    for f in judge_files(run):
        if os.path.exists(f):
            os.remove(f)
    try:
        return _judge(run, comp)
    except Exception as e:  # noqa: BLE001  AgentPending 是 BaseException，不会被这里吞
        err = f"{type(e).__name__}: {e}"
        log(f"✗ judge 失败（不影响理解，edit 按没有研判走）：{err[:400]}")
        core.save_json(run.p("05a_研判.fail.json"), {"error": err, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "run": run.run_id,
                                                 "src_hash": comp_hash(run.p("05_成稿.json"))}, indent=1)
        run.record(kind="note", step="judge", note="judge 失败，edit 按没有研判走", error=err)
        run.soft_fail["judge"] = err
        return None


def _judge(run, comp):
    sd = selfcheck_doc(run, comp)          # 自查结果（开关开着、05_自查.json 在、对得上这份成稿）：待办多挂一个 selfcheck 字段，研判材料里写上；没有就和以前一字不差
    ledger = L.load()
    link_usage = link_matters(run, comp, ledger) if features.matter_link_on() else {}
    prep = J.prepare(run.day, run.mode, run.cutoff, S.view_for_judge(comp, sd) if sd else comp, ledger, out_dir=run.p(JUDGE_DIR), say=log)
    packs = prep["packs"]
    src_hash = comp_hash(run.p("05_成稿.json"))
    sc = llm.step_cfg("judge")
    os.makedirs(run.p("cache"), exist_ok=True)
    tot = {"calls": 0, "cached": 0, "seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0}
    _add(tot, link_usage)
    if not packs:
        log("  没有要研判的事项（都在「不研判」里）")
        doc = J.merge(run.day, run.mode, run.cutoff, src_hash, prep, {}, [], {}, sc["model"])
        core.save_json(run.p("05a_研判.json"), doc, indent=1)
        M.write(run.p("05a_研判.md"), J.render_md(doc))
        return tot

    def one(pk):
        prompt = build_prompt("judge.md", pk["text"], run, extra=fill(J.rules_for_judge(), day=run.day, cutoff=run.cutoff_txt), vault=core.VAULT, root=ROOT)      # AI 代办开着才有 extra（谁来办），关着是空串，提示词一字不差
        key = hash_of(prompt, sc["backend"], sc["model"], sc.get("effort"), llm.system_prompt())
        cpath = run.p("cache", f"judge_{key}.json")
        hit = None if run.force else core.load_json(cpath)
        if hit and isinstance(hit.get("raw"), dict):
            log(f"  研判包 {pk['n']} 材料和提示词没变，沿用缓存")
            run.record(kind="call", step="judge", label=f"P{pk['n']}", backend=sc["backend"], model=sc["model"], effort=sc.get("effort"), ok=True, seconds=0, cached=True, cost=0, key=key)
            return pk, hit["raw"], {}, True
        log(f"  研判包 {pk['n']} 开始（{len(pk['items'])} 条，材料 {pk['chars']} 字，提示词 {len(prompt)} 字）")
        raw, t = ask(run, "judge", f"P{pk['n']}", prompt, as_json=True)
        core.save_json(cpath, {"key": key, "raw": raw, "pack": pk["n"], "saved": time.strftime("%Y-%m-%dT%H:%M:%S")})
        log(f"  研判包 {pk['n']} 完成 {t['seconds']:.0f}秒 ${t['cost']:.3f}")
        return pk, raw, t, False

    results, failed, missing = {}, [], []
    with cf.ThreadPoolExecutor(min(J.PAR_PACKS, len(packs))) as ex:
        futs = {ex.submit(one, pk): pk for pk in packs}
        for f in cf.as_completed(futs):
            pk = futs[f]
            try:
                pk, raw, t, cached = f.result()
            except Exception as e:  # noqa: BLE001
                failed.append({"pack": pk["n"], "why": why_short(e), "items": pk["items"]})
                log(f"  研判包 {pk['n']} 失败（这包的事项没有研判）：{why_short(e)}")
                continue
            res, miss = J.norm_pack(raw, pk, prep["items"], run.day)
            results.update(res)
            missing += miss
            tot["cached" if cached else "calls"] += 1
            for k in ("seconds", "cost", "input_tokens", "output_tokens"):
                tot[k] += t.get(k, 0)
    if not results:
        raise RuntimeError(f"{len(packs)} 包研判全部失败或没有结果：{failed}")
    doc = J.merge(run.day, run.mode, run.cutoff, src_hash, prep, results, failed, {k: round(v, 3) if isinstance(v, float) else v for k, v in tot.items()}, sc["model"])
    if missing:
        doc["missing"] = missing
        log(f"  研判漏了 {len(missing)} 条：{'、'.join(missing)}（这些按没有研判走）")
    core.save_json(run.p("05a_研判.json"), doc, indent=1)
    M.write(run.p("05a_研判.md"), J.render_md(doc))
    st = {}
    for r in doc["items"]:
        st[r["stage"]] = st.get(r["stage"], 0) + 1
    log(f"研判：{len(doc['items'])} 条（{'、'.join(f'{k} {v}' for k, v in st.items())}）；不研判 {len(doc['skipped'])} 条；失败的包 {len(failed)} 个")
    if failed:
        run.degraded["judge"] = f"{len(failed)}/{len(packs)} 包研判失败"
    return tot


def judge_doc(run, comp=None):
    """edit 要用的研判结果：开关开着（judge 和 edit）、05a_研判.json 在、是现在这份成稿出的（哈希对得上）、模式一致、至少一条。否则 None（edit 完全按旧流程走）。"""
    if not features.judge_on():
        return None
    doc = core.load_json(run.p("05a_研判.json"))
    if not isinstance(doc, dict) or not doc.get("items"):
        return None
    if doc.get("src_hash") != comp_hash(run.p("05_成稿.json")) or (doc.get("mode") and doc["mode"] != run.mode):
        return None
    return doc


# ---------------------------------------------------------------- edit：综合判断（skel/prompts/edit.md，脚本部分在 skel/edit.py）
def comp_hash(path):
    return hashlib.sha1(open(path, "rb").read()).hexdigest()[:12]      # 和 tl/skel_narr.load_files 同一个算法


def valid_event_ids(run):
    """05b 里 ids 只能是存在的事件编号：优先 compose 当时的快照，没有就用现在的 events 文件。"""
    snap = core.load_json(run.p("05_events_snapshot.json"))
    if snap and snap.get("events"):
        return {e["id"] for e in snap["events"]}
    ev = core.load_json(core.events_path(run.day)) or {}
    return {e["id"] for e in ev.get("events", [])} or None


def edit_files(run):
    return [run.p(n) for n in ("05b_综合.json", "05b_综合.md", "05b_综合.fail.json")]


def step_edit(run):
    """成稿之后、核对之前：把成稿候选 + 挂着的事串成主线，决定放出什么、折叠什么。失败不算理解失败（run_understand.py 看退出码，
    不能因为这一步让整夜算失败）：写 05b_综合.fail.json，发布时自动退回旧格式，并在日志和 06_check.json 里写明。"""
    if not features.on("edit"):
        raise RuntimeError("edit 开关关着（skel/features.json）；临时打开用 --features edit")
    comp = core.load_json(run.p("05_成稿.json"))
    if not comp:
        raise RuntimeError("没有 05_成稿.json，先跑 compose")
    for f in edit_files(run):
        if os.path.exists(f):
            os.remove(f)
    try:
        return _edit(run, comp)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log(f"✗ edit 失败（不影响理解，发布时退回旧格式）：{err[:400]}")
        core.save_json(run.p("05b_综合.fail.json"), {"error": err, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "run": run.run_id,
                                                  "src_hash": comp_hash(run.p("05_成稿.json"))}, indent=1)
        run.record(kind="note", step="edit", note="edit 失败，发布将退回旧格式", error=err)
        run.soft_fail["edit"] = err         # run_step 据此把运行记录里这一步记成 ok=False、fallback=True（不再记成功）
        return None


def _add(tot, t):
    for k, v in t.items():
        tot[k] = tot.get(k, 0) + v


def ledger_gate(run, ed):
    """edit 之后、保存 05b 之前，对将要新建的「交给 AI」「AI 等本人」「AI 答应要做」类账本条目把关（skel/ledger_gate.py）。原话核对用和 check 步同一份语料（第一次用才建），
    核对证据用研判那套 Prober（第一次用才读会话名单）。开关关着返回 {}；出错只记日志、05b 照旧（等于没开）。"""
    if not LG.gate_on():
        return {}
    cache = {}

    def quote_status(q):
        if "corpus" not in cache:
            cache["corpus"] = build_corpus(run)
        return check_quote(cache["corpus"], q)
    try:
        prober = (lambda: J.PB.Prober(run.day, say=log)) if J.PB.probe_on() else None
        rep = LG.vet(ed, L.load(), run.day, run.mode, check_quote=quote_status, prober=prober, say=log)
        for d in rep["decisions"]:
            log(f"  建条把关 {d['action']}：[{d['kind']}] {d['text']}" + (f"（{d['why']}）" if d.get("why") else ""))
        return rep
    except Exception as e:  # noqa: BLE001
        log(f"  建条把关出错，05b 照旧（等于没开）：{type(e).__name__}: {e}"[:300])
        return {"on": True, "error": f"{type(e).__name__}: {e}"[:200]}


RECENT_TITLE = ("## 前几天的主线和结论（只作背景：把今天的事和前几天连起来判断，比如同一件事今天有什么进展、之前定的事今天有没有变；"
                "不要把前几天的事当成今天发生的写进来）")


def recent_section(day):
    """edit 材料里的「前几天的主线和结论」一节（skel/recent.py：前 7 天每天的一句话、main 级的事、放出的决定，只有结论没有细节，约 3000 字内）。
    前几天没有可用的 05b_综合.json、或读失败，就不加这一节（提示词和以前一字不差）；读失败只记日志，不影响综合判断。"""
    try:
        txt = R.recent_text(day)
    except Exception as e:  # noqa: BLE001
        log(f"  前几天的结论没读成（不影响综合）：{type(e).__name__}: {e}")
        return ""
    return f"\n\n{RECENT_TITLE}\n{txt}" if txt else ""


def _edit(run, comp):
    ledger = L.load()
    items = L.open_items(ledger, run.day)
    ledger_ids = [x["id"] for x in items]
    sd = selfcheck_doc(run, comp)      # 自查结果（开关开着、05_自查.json 在、对得上这份成稿）：已查到、已推断的问题不再给 edit，有结论的待办挂上 selfcheck；没有就和以前一字不差
    material = "\n\n".join([
        "## 成稿候选（05_成稿.json 的全部内容；decisions、todos 里的每一条都要处理到）\n" + json.dumps(S.view_for_edit(comp, sd) if sd else comp, ensure_ascii=False, indent=1),
        f"## 挂着的事（账本里 {run.day} 或之前开始、还没办完的；ledger_id 用这里的编号）\n" + L.prompt_text(items, run.day),
        "## 最近本人说办了、不用办了的（材料里又出现同一件事，不要再列成新待办：status 写已办、show=false，fold_reason 写「本人已办」或「本人说不用做了」）\n"
        + L.closed_text(L.recent_closed(L.load(), run.day)),
        "## 已经安排好、现在不用放到本人面前的（AI 代办到日子由 AI 去办；定了提醒日的到那天才放出来。材料里又出现同一件事，不要再列成新待办或「等对方」，也不要给它们写 ledger 条目；有新进展写进今天那件事的说明里）\n"
        + L.scheduled_text(L.scheduled_items(L.load(), run.day))])
    material += recent_section(run.day)
    jd = judge_doc(run, comp)          # 研判结果（开关开着、05a 在、对得上这份成稿）：只给 edit 精简的一节，不给研判读的那些上下文（贵）；没有就和以前一字不差
    if jd:
        material += J.section_for_edit(jd)
    if sd:
        material += S.section_for_edit(sd)
    ml = matter_doc(run)
    if ml:
        from skel import matter_link as ML
        material += ML.guidance(ml, comp)
    prompt = build_prompt("edit.md", material, run, extra=(J.rules_for_edit() if jd else "") + (S.rules_for_edit() if sd else ""))
    valid = valid_event_ids(run)
    tot = {}
    raw, t = ask(run, "edit", "edit", prompt, as_json=True)
    _add(tot, t)
    ed = E.norm_edit(raw)
    issues, mapping = E.analyze(comp, ed, ledger_ids, valid)
    attempts = 1
    sev = E.severe(issues)
    if sev:
        log(f"  综合有严重问题 {len(sev)} 个，带着问题清单重做一次：" + "；".join(i["msg"][:50] for i in sev))
        retry = (prompt + "\n\n===== 上一次的输出有严重问题，请改正后重新回答 =====\n问题清单：\n" + E.issues_text(issues)
                 + "\n\n上一次的输出（在它的基础上改；决定、待办一条都不能丢；只回一个完整的 JSON 对象，不要别的文字）：\n" + json.dumps(raw, ensure_ascii=False))
        raw2, t2 = ask(run, "edit", "edit（重做）", retry, as_json=True)
        _add(tot, t2)
        ed2 = E.norm_edit(raw2)
        issues2, mapping2 = E.analyze(comp, ed2, ledger_ids, valid)
        attempts = 2
        log(f"  重做后严重问题 {len(E.severe(issues2))} 个")
        if len(E.severe(issues2)) <= len(sev):
            ed, issues, mapping, raw = ed2, issues2, mapping2, raw2
    repairs = E.repair(comp, ed, issues) if E.severe(issues) else []
    for r in repairs:
        log(f"  脚本修补：{r}")
    if repairs:
        _, mapping = E.analyze(comp, ed, ledger_ids, valid)
    jmeta = {}
    if jd:         # 研判的字段（结论、建议、判断、账本去留）由脚本按候选序号和 ledger_id 挂上去，不让 opus 重写；脚本改了 edit 的什么、对不上的都记进 _meta
        notes = J.attach(ed, jd, mapping, run.day, overrides=J.parse_overrides(raw))
        issues += J.attach_issues(ed, notes)
        if notes["forced"] or notes["overridden"] or notes["conflicts"]:
            more, mapping = E.analyze(comp, ed, ledger_ids, valid)         # 研判改了放不放：问题可能挂在已了结的条目上，再核一遍
            issues += [i for i in more if i["sev"] in ("severe", "fixed")]
            fix = E.repair(comp, ed, more) if E.severe(more) else []
            repairs += fix
            for r in fix:
                log(f"  脚本修补：{r}")
        jmeta = {"used": True, "src": "05a_研判.json", "judged": len(jd["items"]), **notes}
        log(f"研判挂到综合上：{notes['attached']} 条；对不上 {len(notes['unmatched'])}、没有账本条目 {len(notes['no_ledger_entry'])}、脚本改了 edit {len(notes['forced'])} 处、edit 写了推翻理由 {len(notes['overridden'])} 处"
            + (f"、研判写了「不自动关」而被脚本拦下的 {len(notes['blocked'])} 处" if notes.get("blocked") else ""))
    smeta = {}
    if sd:         # 自查的保险：edit 要是还问了已查到、已推断的问题就去掉，仍要问的换成改窄后的问法，查到已了结的待办不放出，仍要问的待办补上 AI 的猜测；改了什么都记进 _meta
        notes = S.apply(ed, sd, mapping, comp)
        issues += S.issues_of(notes)
        smeta = {"used": True, "src": S.NAME, **notes}
        log(f"自查挂到综合上：查到 {notes['counts'].get('found', 0)}、推断 {notes['counts'].get('inferred', 0)}、仍要问 {notes['counts'].get('ask', 0)}、不问 {notes['counts'].get('drop', 0)}；"
            f"脚本去掉 edit 仍问的 {len(notes['removed_questions'])} 个、换成改窄问法的 {len(notes['enriched_questions'])} 个、改成不放出的待办 {len(notes['forced'])} 条、补上猜测的待办 {len(notes['guess_added'])} 条")
    mmeta = {}
    if ml:
        from skel import matter_apply as MA
        mmeta = MA.apply(ed, mapping, ml, ledger, run.day)
        mmeta.update(ML.apply_confirmed(ed, ml, ledger))
    for r in E.ensure_shown_todos(ed):         # 账本要放出（提醒日到了、拖了 N 天）、却没有待办接着的：补，不然飞书和网页都看不到（2026-11-16）
        repairs.append(r)
        log(f"  脚本修补：{r}")
    gmeta = ledger_gate(run, ed)         # 建账本条目的把关（skel/ledger_gate.py）：「交给 AI」「AI 等本人」「AI 答应要做」类条目要有出处、先查重、只建本人交代的；决定写在条目的 gate 上，publish 的 plan_update 照着建
    meta = E.meta_now(day=run.day, mode=run.mode, cutoff=run.cutoff, run=run.run_id, src_hash=comp_hash(run.p("05_成稿.json")), attempts=attempts,
                      issues=issues, repairs=repairs, map=mapping, ledger_in=ledger_ids, ledger_path=L.store_path(), **({"judge": jmeta} if jmeta else {}), **({"selfcheck": smeta} if smeta else {}),
                      **({"ledger_gate": gmeta} if gmeta else {}), **({"matter_link": mmeta} if mmeta else {}))
    out = dict(ed, _meta=meta)
    core.save_json(run.p("05b_综合.json"), out, indent=1)
    M.write(run.p("05b_综合.md"), E.render_md(run.day, run.mode, run.cutoff, ed, meta))
    sd, st, fd, ft = E.counts(ed)
    log(f"综合：{len(ed['threads'])} 件事，放出 决定 {len(sd)}、待办 {len(st)}、问题 {len(ed['questions'])}；折叠 决定 {len(fd)}、待办 {len(ft)}；"
        f"挂着的事 {len(ledger_ids)} 条；问题清单 严重 {len(E.severe(issues))}、修了 {sum(1 for i in issues if i['sev'] == 'fixed')}、警告 {sum(1 for i in issues if i['sev'] == 'warn')}；重做 {attempts - 1} 次")
    return tot


# ---------------------------------------------------------------- check：原话找得到吗；成稿渲染成给人看的 Markdown
def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def strings_of(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            strings_of(v, out)
    elif isinstance(obj, list):
        for v in obj:
            strings_of(v, out)


def raw_texts(path):
    """原料文件 → 里面所有字符串（json 取字符串值，其余按文本读）。"""
    if path.endswith(".json"):
        out = []
        try:
            strings_of(json.load(open(path, encoding="utf-8")), out)
        except (OSError, ValueError):
            pass
        return out
    if path.endswith(".jsonl"):
        out = []
        for ln in read(path).splitlines():
            try:
                strings_of(json.loads(ln), out)
            except ValueError:
                out.append(ln)
        return out
    if path.endswith((".md", ".txt", ".csv")):
        return [read(path)]
    return []


def owner_texts(day, base, tl_root=None, days=30):
    """本人当天（往前 days 天，和 facts_text 同一个范围）亲口补充、反馈的话：compose 会把它们当「本人补充过的事实」引进成稿，
    src 写「本人 10-16 补充」，原话出在这里而不是录音里——核对的语料里没有它们，就会误报「原文没找到」（10-16 凌晨那条「我直接问他吧」）。
    来源：reports/answers.jsonl（飞书回复、网页反馈；去掉「收到」之类的确认语，同 daily_publish.local_answers）、
    理解/_learn/day_facts.jsonl（学反馈逐条拆出的当天事实）、理解/_feedback/tags.jsonl 里本人给待办写的 note。读不到的来源跳过。返回字符串列表。"""
    out = []
    lo = (dt.date.fromisoformat(day) - dt.timedelta(days=days)).isoformat()
    try:
        import daily_publish as pub
        ans = pub.local_answers(base)
        for d in sorted(ans):
            if lo <= d <= day:
                out += [t for t in ans[d] if isinstance(t, str)]
    except Exception as e:  # noqa: BLE001  读不到本人的话只是核对少一份语料，不影响理解
        log(f"  本人补充没读成（原话核对少一份语料）：{type(e).__name__}: {e}")
    root = tl_root or core.TL_ROOT
    for ln in read(os.path.join(root, "理解", "_learn", "day_facts.jsonl")).splitlines():
        try:
            f = json.loads(ln)
        except ValueError:
            continue
        if isinstance(f, dict) and lo <= str(f.get("day", ""))[:10] <= day and f.get("text"):
            out.append(str(f["text"]))
    for ln in read(os.path.join(root, "理解", "_feedback", "tags.jsonl")).splitlines():
        try:
            f = json.loads(ln)
        except ValueError:
            continue
        if isinstance(f, dict) and lo <= str(f.get("day", ""))[:10] <= day and f.get("note"):
            out.append(str(f["note"]))
    return out


def build_corpus(run):
    """[(来源名, 规整后的全文, [(偏移, 时刻)] 或 None)]。文字稿含被丢弃的句子（原话可能出在丢弃句里）；各线原料目录下的文件逐个读；
    还有本人当天的补充和反馈（owner_texts）：成稿里「本人补充」的原话出在那里。"""
    ctx = run.ctx()
    pieces, offs, pos = [], [], 0
    for r in ctx.all_sents:
        n = norm(r["text"])
        offs.append((pos, r["t"]))
        pieces.append(n)
        pos += len(n)
    corpus = [("手机文字稿", "".join(pieces), offs)]
    for line in LINES:
        d = os.path.join(ROOT, line, "原料", run.day)
        for dp, _, fs in os.walk(d):
            for f in sorted(fs):
                text = "".join(norm(t) for t in raw_texts(os.path.join(dp, f)))
                if text:
                    corpus.append((f"{line}原料/{os.path.relpath(os.path.join(dp, f), d)}", text, None))
    corpus.append(("其他线材料", norm(read(run.p("02_其他线.material.md"))), None))
    # 材料里通知、短信正文截到 80 字，原话常出在截掉的后半句：再放一份不截断的（同样打码）
    full = [M.mask(r["title"]) + M.mask(r["text"]) for r in ctx.notif_rows]
    full += [M.mask(e.get("title", "")) + M.mask(e.get("detail", "")) for e in ctx.tel_evs if e.get("kind") == "sms"]
    corpus.append(("通知短信全文", "".join(norm(t) for t in full), None))
    corpus.append(("本人补充与反馈", "".join(norm(t) for t in owner_texts(run.day, core.phone_base(run.phone))), None))
    return corpus


def locate(corpus, q):
    for name, text, offs in corpus:
        i = text.find(q)
        if i >= 0:
            if offs:
                k = bisect.bisect_right([o[0] for o in offs], i) - 1
                return name, M.hms(offs[max(k, 0)][1])
            return name, ""
    return None, ""


def longest_in(corpus, q, floor=4):
    """q 里最长的、在语料里出现过的连续片段长度（二分，长度越短越容易出现）。"""
    def has(L):
        return any(q[i:i + L] in text for i in range(0, len(q) - L + 1) for _, text, _ in corpus)

    lo, hi = 0, len(q)
    if not has(floor):
        return 0
    lo = floor
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if has(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def times_of(corpus, q, limit=5):
    """手机文字稿里 q 出现的位置（最多 limit 处）的时刻。"""
    name, text, offs = corpus[0]
    keys = [o[0] for o in offs]
    out, i = [], text.find(q)
    while i >= 0 and len(out) < limit:
        out.append(M.hms(offs[max(bisect.bisect_right(keys, i) - 1, 0)][1]))
        i = text.find(q, i + 1)
    return out


def check_quote(corpus, quote):
    """原话在原文里找得到吗。规整（去标点空格）后是子串 = exact（各段用 … ｜ ； 隔开的要每段都找到）；
    规整后不到 6 个字的 exact 标 weak（太短，到处都有，不能算核实）；只找到大半（最长公共片段 ≥ 60%）= partial；其余 missing；没写原话 = no_quote。"""
    parts = [norm(x) for x in re.split(r"[…⋯]+|\.{2,}|[｜|；;]|\s{2,}", str(quote or ""))]
    parts = [x for x in parts if len(x) >= 3]
    if not parts:
        return {"status": "no_quote", "lcs": 0, "ratio": 0}
    locs = [locate(corpus, x) for x in parts]
    if all(l[0] for l in locs):
        res = {"status": "exact", "where": locs[0][0], "at": locs[0][1], "lcs": sum(map(len, parts)), "ratio": 1.0, "weak": sum(map(len, parts)) < 6}
        if locs[0][0] == "手机文字稿":
            res["at_all"] = times_of(corpus, parts[0])
        return res
    best = max(longest_in(corpus, x) for x in parts)
    ratio = best / max(max(map(len, parts)), 1)
    return {"status": "partial" if ratio >= 0.6 else "missing", "lcs": best, "ratio": round(ratio, 2)}


def check_edit_files(run, comp):
    """核对 05b_综合.json（edit 步的产物），结果放进 06_check.json["edit"]：
    questions ≤3、每个的 thread 存在；没有问题挂在已办（或折叠成已办、已回复）的条目上；05_成稿 的每条决定和待办在 05b 里有着落；
    quote 和候选一字不差；ids 都存在。edit 没出结果（失败、过期）= ok False，发布会退回旧格式。"""
    p = run.p("05b_综合.json")
    cur = comp_hash(run.p("05_成稿.json"))
    fail = core.load_json(run.p("05b_综合.fail.json"))
    if not os.path.exists(p):
        why = f"edit 失败：{fail['error'][:200]}" if fail else "没有 05b_综合.json（edit 没跑）"
        return {"ok": False, "reason": why + "；发布退回旧格式", "fallback": "旧格式"}
    raw = core.load_json(p) or {}
    meta = raw.get("_meta") or {}
    if meta.get("src_hash") != cur:
        return {"ok": False, "reason": f"05b_综合.json 是旧成稿（{meta.get('src_hash')}）出的，现在的成稿是 {cur}；发布退回旧格式", "fallback": "旧格式", "stale": True}
    ed = E.norm_edit(raw)
    E.ensure_t0_if_used(ed)
    issues, _ = E.analyze(comp, ed, meta.get("ledger_in") or [], valid_event_ids(run))
    n = lambda s: sum(1 for i in issues if i["sev"] == s)
    ok = not E.severe(issues) and not n("fixed")
    return {"ok": ok, "reason": "" if ok else "05b 里还有没处理的严重问题或未修好的字段", "src_hash": cur, "attempts": meta.get("attempts"),
            "severe": n("severe"), "fixed": n("fixed"), "warn": n("warn"), "issues": issues,
            "at_edit_time": {"severe": sum(1 for i in meta.get("issues", []) if i["sev"] == "severe"), "fixed": sum(1 for i in meta.get("issues", []) if i["sev"] == "fixed")},
            "repairs": meta.get("repairs") or [],
            "counts": {"threads": len(ed["threads"]), "questions": len(ed["questions"]), "decisions": len(ed["decisions"]), "todos": len(ed["todos"]),
                       "shown_decisions": sum(1 for d in ed["decisions"] if d["show"]), "shown_todos": sum(1 for t in ed["todos"] if t["show"])}}


def check_judge(run):
    """研判的核对（没有研判结果返回 None）：依据的原话能在这一包的材料里找到（check_quote）；账本去留真的落进了 05b 的 ledger（关掉 → done；到某天再提醒 → 有提醒日）。"""
    jd = judge_doc(run)
    if jd is None:
        return None
    texts, d = {}, run.p(JUDGE_DIR)
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if f.endswith(".material.md"):
            texts[f.split(".")[0]] = read(os.path.join(d, f))
    res = J.check(jd, texts, check_quote)
    raw = core.load_json(run.p("05b_综合.json"))
    if isinstance(raw, dict) and (raw.get("_meta") or {}).get("judge"):
        res["keep_missing"] = J.keep_landed(E.norm_edit(raw), jd)
    return res


def step_check(run):
    comp = core.load_json(run.p("05_成稿.json"))
    if not comp:
        raise RuntimeError("没有 05_成稿.json，先跑 compose")
    corpus = build_corpus(run)
    ev = core.load_json(core.events_path(run.day)) or {}
    ids = {e["id"] for e in ev.get("events", [])}
    items = []
    for kind in ("decisions", "todos"):
        for k, x in enumerate(comp.get(kind, [])):
            items.append({"kind": kind, "idx": k, "text": x.get("text", ""), "quote": x.get("quote", ""), "src": x.get("src", ""), **check_quote(corpus, x.get("quote"))})
    bad = sorted({i for kind in ("decisions", "todos") for x in comp.get(kind, []) for i in x.get("ids", []) if ids and i not in ids}
                 | {i for x in comp.get("core", []) for i in x.get("ids", []) if ids and i not in ids}
                 | {i for x in comp.get("links", []) for i in (x.get("a"), x.get("b")) if i and ids and i not in ids})
    count = {s: sum(1 for i in items if i["status"] == s) for s in ("exact", "partial", "missing", "no_quote")}
    count["exact_weak"] = sum(1 for i in items if i["status"] == "exact" and i.get("weak"))
    doc = {"day": run.day, "checked": len(items), **count, "corpus": [(n, len(t)) for n, t, _ in corpus], "bad_event_ids": bad, "items": items}
    if features.on("edit"):
        doc["edit"] = check_edit_files(run, comp)
    jc = check_judge(run)         # 研判开着且有结果才有这一项；关着时 06_check.json 和以前一字不差
    if jc is not None:
        doc["judge"] = jc
    core.save_json(run.p("06_check.json"), doc, indent=1)
    M.write(run.p("05_成稿.md"), render_md(run, comp, items))
    if doc.get("edit"):
        ec = doc["edit"]
        if not ec["ok"] and "edit" not in run.soft_fail:       # 综合没出结果或核对不合格：发布会退回旧格式；运行记录里如实写一笔（edit 步骤自己失败的已经在 run_step 记了 ok=False）
            run.record(kind="note", step="edit", note="综合核对不合格或没有结果，发布将退回旧格式", error=str(ec.get("reason"))[:300], fallback=True)
        log(f"综合核对：{'通过' if ec['ok'] else '不合格'}"
            + (f"；{ec['reason']}" if ec.get("reason") else "")
            + (f"；严重 {ec['severe']}、脚本修过 {ec['fixed']}、警告 {ec['warn']}；脚本修补 {len(ec['repairs'])} 处" if "severe" in ec else ""))
        for i in ec.get("issues", []):
            if i["sev"] != "fixed" or True:
                log(f"  [{i['sev']}] {i['msg'][:140]}")
    if jc is not None:
        log(f"研判核对：{jc['items']} 条，依据原话 {jc['checked']} 条、在包材料里找不到 {len(jc['bad'])} 条；账本去留没落到 05b 的 {len(jc.get('keep_missing') or [])} 条；账本事项没给去留 {len(jc['ledger_without_keep'])} 条")
        for b in jc["bad"]:
            log(f"  [研判依据] {b['id']} {b['status']}：「{str(b['quote'])[:60]}」")
        for m in jc.get("keep_missing") or []:
            log(f"  [研判去留没落地] {m['id']}：{m['why']}")
    log(f"原话核对：{len(items)} 条，原文找得到 {count['exact']}（其中太短不能算核实 {count['exact_weak']}），找到大半 {count['partial']}，找不到 {count['missing']}，没写原话 {count['no_quote']}；不存在的事件编号 {len(bad)} 个")
    return doc


MARK = {"exact": "✓ 原文找到", "partial": "≈ 只找到大半", "missing": "✗ 原文没找到", "no_quote": "（没写原话）"}


def render_md(run, c, items):
    chk = {(i["kind"], i["idx"]): i for i in items}

    def mark(kind, k):
        i = chk.get((kind, k))
        if not i:
            return ""
        extra = "（原话太短，到处都有，不能算核实）" if i.get("weak") else (f"（{i['at']}）" if i.get("at") else "")
        if i.get("weak") and len(i.get("at_all", [])) > 1:
            extra = f"（原话太短，不能算核实；手机文字稿里出现 {'、'.join(i['at_all'])}…）"
        return f"　{MARK[i['status']]}{extra}"

    out = [f"# {run.day} 整理" + (f"（只到 {run.cutoff}）" if run.cutoff else ""),
           f"> 生成 {time.strftime('%Y-%m-%d %H:%M')}；模式 {run.mode}；原话核对见 06_check.json。", "", "## 决定"]
    out += [f"{k}. **{x.get('text', '')}**" + (f"（{x['time']}" if x.get("time") else "（") + (f"，和{x['with']}" if x.get("with") else "") + f"）　出处：{x.get('src', '')}\n   原话：「{x.get('quote', '')}」{mark('decisions', k - 1)}"
            for k, x in enumerate(c.get("decisions", []), 1)] or ["（没有）"]
    out += ["", "## 待办和提醒"]
    out += [f"{k}. [{x.get('kind', '')}] **{x.get('who', '')}**：{x.get('text', '')}" + (f"　时间：{x['when']}" if x.get("when") else "") + f"　出处：{x.get('src', '')}\n   原话：「{x.get('quote', '')}」{mark('todos', k - 1)}"
            for k, x in enumerate(c.get("todos", []), 1)] or ["（没有）"]
    out += ["", "## 一天", c.get("story", ""), "", "## 核心事件"]
    out += [f"- {x.get('time', '')} **{x.get('title', '')}**：{x.get('summary', '')}" for x in c.get("core", [])] or ["（没有）"]
    out += ["", "## 分小时"]
    out += [f"- {h} 点：{t}" for h, t in sorted((c.get("hours") or {}).items())] or ["（没有）"]
    out += ["", "## 人"]
    out += [f"- {x.get('when', '')} {x.get('who', '')}（{x.get('confidence', '')}）：{x.get('basis', '')}" for x in c.get("people", [])] or ["（没有）"]
    out += ["", "## 要问本人的"]
    out += [f"{k}. {q}" for k, q in enumerate(c.get("questions", []), 1)] or ["（没有）"]
    out += ["", "## 杂项"]
    out += [f"- {m}" for m in c.get("misc", [])] or ["（没有）"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 调度
def step_publish(run):
    from skel import publish as P
    P.publish(run.day, run.mode, dry_run=run.dry_run, force=run.force_publish)


FUNCS = {"publish": step_publish, "material": step_material, "voice": step_voice, "photos": step_photos, "plan": step_plan, "block": step_block, "other": step_other,
         "cross": step_cross, "verify": step_verify, "compose": step_compose, "selfcheck": step_selfcheck, "judge": step_judge, "edit": step_edit, "check": step_check}


def write_pending(run, todo, exc):
    """方式 B：把「在等哪些回答」写进 <当天理解目录>/_agent/pending.json（格式见文件开头说明）。requests 取本进程里要了没回答的（llm.pending_requests()），
    再补上这次抛出的那一个（万一不是 file 后端自己登记的，比如测试里的假步骤）。返回 (pending.json 路径, 请求列表)。"""
    reqs = llm.pending_requests()
    if exc is not None and not any(r["request"] == exc.request_path for r in reqs):
        reqs.append({"step": exc.step, "key": exc.key, "request": exc.request_path, "response": exc.request_path.replace(".request.md", ".response.md")})
    for r in reqs:
        r["answered"] = False
    doc = {"day": run.day, "mode": run.mode, "cutoff": run.cutoff, "run": run.run_id, "step": todo[0], "stage": list(todo), "agent_dir": llm.agent_dir(run.out),
           "requests": reqs, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    path = run.p(AGENT_DIR_NAME, PENDING_NAME)
    core.save_json(path, doc, indent=1)
    return path, reqs


def run_step(run, name):
    t0 = time.time()
    log(f"── {name}")
    ok, err, tot = True, "", None
    try:
        tot = FUNCS[name](run)
    except Exception as e:  # noqa: BLE001
        ok, err = False, f"{type(e).__name__}: {e}"
        log(f"✗ {name} 失败：{err[:400]}")
        if name in DEGRADABLE:       # 重试后仍失败：降级——登记缺了什么，照常往下做并发布（本人 10-17：出问题别整个停摆）
            log(f"  {name} 降级：{why_short(e)}；照常往下做，发布时在 problems 里写明")
            degrade_step(run, name, e)
        else:
            run.fail.append(name)
            if not run.deg.get("stop"):
                run.deg["stop"] = stop_info(run, name, e)
    sc = llm.step_cfg(name) if name in llm.load_config()["steps"] else {"backend": "script", "model": "脚本", "effort": ""}
    backend = (os.environ.get(llm.BACKEND_ENV) or sc["backend"]) if sc["backend"] != "script" else "script"    # 方式 B 整个进程换了后端：记实际用的（和 call 那行一致），step_cfg 本身不变（缓存键靠它）
    row = {"kind": "step", "step": name, "backend": backend, "model": sc["model"], "effort": sc.get("effort"), "ok": ok, "seconds": round(time.time() - t0, 1), "error": err}
    row.update({k: v for k, v in (tot or {}).items() if isinstance(v, (int, float)) and k != "seconds"} if isinstance(tot, dict) and name != "check" else {})
    soft = run.soft_fail.get(name) if ok else None
    deg = run.degraded.get(name)
    if soft:         # 步骤自己吞掉了失败（edit：发布时退回旧格式）：不算整次失败，但运行记录如实写没成功
        row.update(ok=False, fallback=True, error=soft)
    if deg:          # 降级：这一步（部分）失败，照常往下做（块少数失败、other/cross/verify 失败）：运行记录如实写没成功
        row.update(ok=False, degraded=True, error=row.get("error") or deg)
    run.record(**row)
    log(f"── {name} {({'judge': '失败（不影响整次，edit 按没有研判走）', 'selfcheck': '失败（不影响整次，judge 和 edit 按没有自查走）'}.get(name) or '失败（不影响整次，退回旧格式）') if soft else '部分失败（照常往下做）' if deg else '完成' if ok else '失败'}，{row['seconds']:.0f} 秒")
    return ok


def summary(run):
    rows = [json.loads(x) for x in read(run.runs_path).splitlines() if x.strip()]
    rows = [r for r in rows if r.get("run") == run.run_id]
    steps = {}
    for r in rows:
        if r["kind"] == "call":
            s = steps.setdefault(r["step"], {"calls": 0, "cached": 0, "cpu_s": 0, "in": 0, "out": 0, "cr": 0, "cc": 0, "cost": 0, "wall": 0})
            if r.get("cached"):
                s["cached"] += 1
                continue
            s["calls"] += 1
            s["cpu_s"] += r["seconds"]
            s["in"] += r["input_tokens"]
            s["out"] += r["output_tokens"]
            s["cr"] += r["cache_read"]
            s["cc"] += r["cache_create"]
            s["cost"] += r["cost"]
    walls = {r["step"]: r["seconds"] for r in rows if r["kind"] == "step"}
    log("== 汇总（本次运行）")
    log(f"{'步骤':9s}{'调用':>4s}{'沿用':>4s}{'墙钟秒':>7s}{'调用秒合计':>9s}{'输入':>9s}{'输出':>8s}{'缓存读':>9s}{'缓存写':>8s}{'费用$':>8s}")
    tot = {"in": 0, "out": 0, "cr": 0, "cc": 0, "cost": 0}
    for name in STEPS:
        if name in walls:
            s = steps.get(name, {"calls": 0, "cached": 0, "cpu_s": 0, "in": 0, "out": 0, "cr": 0, "cc": 0, "cost": 0})
            log(f"{name:9s}{s['calls']:4d}{s['cached']:4d}{walls[name]:7.0f}{s['cpu_s']:9.0f}{s['in']:9d}{s['out']:8d}{s['cr']:9d}{s['cc']:8d}{s['cost']:8.3f}")
            for k in tot:
                tot[k] += s[k]
    log(f"{'合计':9s}{'':8s}{sum(walls.values()):7.0f}{'':9s}{tot['in']:9d}{tot['out']:8d}{tot['cr']:9d}{tot['cc']:8d}{tot['cost']:8.3f}")
    for k, why in run.soft_fail.items():
        log(f"⚠️ {k} 没成功但不算整次失败（发布时退回旧格式）：{why[:200]}")


def main():
    ap = argparse.ArgumentParser(description="个人记录理解骨架：调度全流程（这一版不发布）")
    ap.add_argument("day", help="日期 YYYY-MM-DD")
    ap.add_argument("--cutoff", help="只理解到这个时刻 HH:MM（noon 模式默认 13:00）")
    ap.add_argument("--mode", choices=["noon", "night"], default="night", help="noon=中午只到 cutoff；night=凌晨整天")
    ap.add_argument("--from-step", choices=STEPS + [PUBLISH_STEP], help="从这一步起往后跑（前面的用已有文件）")
    ap.add_argument("--only-step", choices=STEPS + [PUBLISH_STEP], help="只跑这一步")
    ap.add_argument("--force", action="store_true", help="块笔记缓存不用、声纹分重算（看图的缓存不受它影响，要重看用 --force-photos）")
    ap.add_argument("--force-photos", action="store_true", help="看图（photos）的缓存不用，重新花钱看一遍")
    ap.add_argument("--force-publish", action="store_true", help="配 --publish：已经发布过（有 07_published_<mode>.json）也重发")
    ap.add_argument("--publish", action="store_true", help="最后加一步 publish：重建时间线和网页、night 写知识库日页、推飞书（skel/publish.py）")
    ap.add_argument("--dry-run", action="store_true", help="配 --publish：不发飞书、不写正式知识库页，产物写到 07_publish_dryrun/")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔：edit,learn），不改文件")
    a = ap.parse_args()
    features.set_cli(a.features)
    core.need_disk()
    run = Run(a.day, a.cutoff, a.mode, a.force, a.dry_run, a.force_publish, a.force_photos)
    register_shared(run)
    ALL = STEPS + [PUBLISH_STEP]
    names = [a.only_step] if a.only_step else ALL[ALL.index(a.from_step):] if a.from_step else STEPS
    if "edit" in names and not features.on("edit"):
        if a.only_step == "edit" or a.from_step == "edit":
            raise SystemExit("edit 开关关着（skel/features.json 的 edit 是 false）；临时打开：--features edit")
        names = [n for n in names if n != "edit"]
        log("edit 开关关着，跳过综合判断（按旧格式）")
    if "judge" in names and not features.judge_on():
        if a.only_step == "judge" or a.from_step == "judge":
            raise SystemExit("judge 开关关着（skel/features.json 的 judge 是 false，或 edit 没开）；临时打开：--features edit,judge")
        names = [n for n in names if n != "judge"]            # 关着时悄悄不跑，什么也不多打（和没有这个功能时一样）
    if "selfcheck" in names and not features.selfcheck_on():
        if a.only_step == "selfcheck" or a.from_step == "selfcheck":
            raise SystemExit("selfcheck 开关关着（skel/features.json 的 selfcheck 是 false，或 edit 没开）；临时打开：--features edit,selfcheck")
        names = [n for n in names if n != "selfcheck"]        # 关着时悄悄不跑，什么也不多打（和没有这个功能时一样）
    if a.publish and PUBLISH_STEP not in names and not a.only_step:
        names = names + [PUBLISH_STEP]
    if PUBLISH_STEP in names and a.from_step and a.from_step != PUBLISH_STEP and not a.publish and not a.only_step:
        names = [n for n in names if n != PUBLISH_STEP]      # --from-step 不带 --publish 就不发布
    log(f"理解 {a.day}（{a.mode}，截止 {run.cutoff or '全天'}），步骤 {names}，工作目录 {run.out}")
    track = any(n in names for n in STEPS)          # 只发布（--only-step publish）不动 05_degraded.json
    if track:
        reset_deg(run, names)
        save_deg(run)                               # 开头先写一次：上一次留下的 stop 清掉，这次中途被杀也不会让 run_understand 读到旧的停下原因
    pending = None                                  # 方式 B：(这一阶段要跑的步骤, 抛出的 AgentPending)；有值就是在等心跳会话回答
    try:
        for stage in STAGES:
            todo = [s for s in stage if s in names]
            if todo == [PUBLISH_STEP] and run.fail:
                log(f"前面有步骤失败 {run.fail}，不发布（成稿可能是旧的）")
                break
            if PUBLISH_STEP in todo and track:
                save_deg(run)                           # 发布要读它（skel/publish.py）：缺了哪些时段、哪些步骤降级了
            if len(todo) == 1:
                run_step(run, todo[0])
            elif todo:
                with cf.ThreadPoolExecutor(len(todo)) as ex:
                    futs = [ex.submit(run_step, run, s) for s in todo]       # 不用 ex.map：它出错时会取消还没开始的步骤，方式 B 里要让并行的几个步骤都把请求写出来
                for f in futs:                      # with 退出时所有步骤都跑完了；这里逐个取结果，AgentPending 在这里重新抛出（方式 A 里 run_step 不抛 Exception，没有区别）
                    f.result()
            if run.fail:
                # 硬失败（material 含前提缺失、plan、block 过半、compose、check、发布）：不跑后面的步骤（都是贵的，或者没有输入了），整次按失败处理，
                # 原因写进 05_degraded.json 的 stop，run_understand 发飞书说为什么停，skel/retry_unpublished.py 到点自动重跑（成功的块有缓存，只补失败的）
                why = (run.deg.get("stop") or {}).get("why") or "、".join(run.fail) + " 失败"
                log(f"{'、'.join(run.fail)} 失败，停止：不跑后面的步骤、不发布。原因：{why}")
                run.record(kind="note", step=run.fail[0], note="停止后面的步骤", error=why)
                break
    except llm.AgentPending as e:
        pending = (todo, e)                             # 不是失败：下面照常存降级记录、打汇总，然后写 pending.json、退出码 4（todo = 抛出时正在跑的这一阶段）
    if track:
        save_deg(run)
    summary(run)
    if pending and not run.fail:
        todo, exc = pending
        path, reqs = write_pending(run, todo, exc)
        log(f"等模型：{len(reqs)} 个请求在 {llm.agent_dir(run.out)}/，交了回答后跑 agent_step.py resume 接着做（停在 {todo[0]}，pending.json：{path}）")
        for r in reqs:
            log(f"  等回答：{r['step']}  请求 {r['request']}")
        sys.exit(AGENT_WAIT_RC)
    if not run.fail and (run.deg["steps"] or run.deg["missing_blocks"]):
        for pr in deg_problems(run.deg):
            log(f"⚠️ 降级：{pr}")
    if run.fail:
        log(f"失败的步骤：{run.fail}")
        sys.exit(1)


if __name__ == "__main__":
    main()
