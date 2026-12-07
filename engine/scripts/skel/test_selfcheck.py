"""test_selfcheck：「问之前先查」一步（skel/selfcheck.py、prompts/selfcheck.md、prompts/edit_selfcheck.md、understand.py 的 step_selfcheck 和 _edit、judge.py 里读它的两行、llm.py 的 Bash 授权）的纯逻辑。
不调模型（llm.run 换成假的）、不碰正式账本、答案和理解目录（全在临时目录）、不发飞书。
最重要的两组：
  - 「开关关着」：features.json 里 selfcheck 是 false 时，别的开关怎么开，自查都不跑、不进 edit 和 judge 的提示词、不改 05b；就算理解目录里留着 05_自查.json 也不读；
  - 「出错降级」：自查调用出错、超时、输出不是 JSON、全批没结果，都只写 05_自查.fail.json 往下走，edit 的提示词和没开时一字不差。
  cd scripts && python3 -m skel.test_selfcheck
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import copy
import json
import os
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="selfcheck-test-")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import 之前
os.environ["SKEL_TL_ROOT"] = os.path.join(TMP, "tl")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")
os.environ["SKEL_DISPATCH_QUEUE"] = os.path.join(TMP, "queue.jsonl")
os.environ["SKEL_AGENT_DIR"] = os.path.join(TMP, "agent")
os.environ["PR__PATHS__VAULT"] = os.path.join(TMP, "vault")             # 知识库用临时目录（新用户缺省没有知识库；自查要读它）
os.makedirs(os.environ["PR__PATHS__VAULT"], exist_ok=True)
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_LLM_BACKEND", None)
os.environ.pop("SKEL_FEATURES", None)
os.makedirs(os.environ["SKEL_UNDERSTAND_ROOT"], exist_ok=True)

import portable  # noqa: E402
import understand as U  # noqa: E402
from skel import edit as E  # noqa: E402
from skel import features  # noqa: E402
from skel import judge as J  # noqa: E402
from skel import llm  # noqa: E402
from skel import selfcheck as S  # noqa: E402
from tl import core  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILS.append(name)


DAY = "2026-10-20"
FEATURES_FILE = os.path.join(TMP, "features.json")
FEATURES_ENV = features.ENV


def set_features(**kw):
    """features.json 换成临时文件（一直关着 judge 和 agent_todo，只看 edit、selfcheck），并清掉环境变量里临时打开的。"""
    features.PATH = FEATURES_FILE
    os.environ.pop(FEATURES_ENV, None)
    json.dump({"edit": True, "learn": False, "judge": False, "agent_todo": False, "selfcheck": False, **kw}, open(FEATURES_FILE, "w"))


set_features()

# ---------------------------------------------------------------- 夹具
COMP = {
    "decisions": [{"text": "定了先把整理系统梳理成开源项目", "time": "10:27", "with": "", "src": "电脑线 10:27", "quote": "先只梳理不动手", "ids": []}],
    "todos": [
        {"text": "决定要不要更换数据库密码：它被 AI 打印进了会话输出", "who": "本人", "kind": "等本人", "when": "", "src": "电脑线 08:47", "quote": "", "ids": []},        # C0 会是 ask
        {"text": "缴电费：国网短信说余额只剩 23.05 元，户号是家里还是公司没说", "who": "本人", "kind": "提醒", "when": "", "src": "短信 07:44", "quote": "余额只剩23.05元", "ids": []},   # C1 found + settled
        {"text": "按阿梅给的登录方式去试用，试用的具体是什么材料里没写", "who": "本人", "kind": "待办", "when": "", "src": "微信 12:22", "quote": "好的", "ids": []},        # C2 inferred
        {"text": "给李四回一句收到", "who": "本人", "kind": "待办", "when": "", "src": "微信 09:00", "quote": "收到", "ids": []},                                       # 不查：既不是等本人、也没有疑问
        {"text": "等宇回报配置是不是已经好了", "who": "宇", "kind": "等对方", "when": "", "src": "电脑线", "quote": "", "ids": []},                                  # 不查：等对方
    ],
    "story": "s", "core": [], "hours": {}, "links": [], "people": [],
    "questions": [
        "11:58 你说的「要完全能二开的这个项目」是哪个项目？",                          # Q0 found
        "阿梅群里 11:45 你要卡密、12:22 同意试用的是什么东西？",                         # Q1 inferred
        "对王五口头说的「一个两三千」，算已经对她报价了，还是只是试探？",                 # Q2 ask（钱）
        "今早 07:50 经过医院时，是你送赵六上班吗？",                                     # Q3 ask 但不影响任何事、没猜测 → drop
        "10:32 那句「你不要等，你直接做」是对个人记录整理会话说的吗？",                   # Q4 found
    ],
    "misc": [],
}
QUOTE_FILE = os.path.join(os.environ["SKEL_TL_ROOT"], "理解", DAY, "blocks", "B02.material.md")      # 在 read_dirs 之内（SKEL_TL_ROOT 下）
os.makedirs(os.path.dirname(QUOTE_FILE), exist_ok=True)
with open(QUOTE_FILE, "w", encoding="utf-8") as f:
    f.write("10:32:43 这个就是说某游戏的脚本，不是开源那个\n12:22:05 好的，我先试试他们给的登录方式\n07:44 国网四川电力 户号5101162684927 截至今日余额23.05元\n")
ANSWERS_FILE = os.path.join(os.environ["SKEL_TL_ROOT"], "理解", "_learn", "day_facts.jsonl")
os.makedirs(os.path.dirname(ANSWERS_FILE), exist_ok=True)
with open(ANSWERS_FILE, "w", encoding="utf-8") as f:
    f.write(json.dumps({"day": "2026-10-19", "text": "指的是「某游戏跑刀那个」", "source": "x"}, ensure_ascii=False) + "\n")
    f.write(json.dumps({"day": "2026-10-19", "text": "个人记录整理会话", "source": "y"}) + "\n")      # ensure_ascii 的转义写法

MODEL_ROWS = {
    "Q0": {"id": "Q0", "verdict": "found", "answer": "指某游戏脚本（本人 10-19 就答过）", "basis": [{"file": ANSWERS_FILE, "quote": "指的是「某游戏跑刀那个」", "note": "10-19 的回答"}], "confidence": "高", "affects": "无", "settled": False, "ask": {}},
    "Q1": {"id": "Q1", "verdict": "inferred", "answer": "试用的是阿梅给的某游戏脚本，12:22 回「好的」是同意试用", "basis": [{"file": QUOTE_FILE, "quote": "好的，我先试试他们给的登录方式", "note": ""}], "confidence": "中", "affects": "要做的事", "settled": False, "ask": {}},
    "Q2": {"id": "Q2", "verdict": "ask", "answer": "", "basis": [], "confidence": "低", "affects": "钱",
           "ask": {"time": "09:25", "quote": "一个两三千", "doing": "在王五的微信群里聊做 skill 的事", "guess": "只是给她的大致价格，不算正式报价", "q": "09:25 你对王五说「一个两三千」，算正式报价吗？我猜只是大致价格，对吗？"}},
    "Q3": {"id": "Q3", "verdict": "ask", "answer": "", "basis": [], "confidence": "低", "affects": "无", "ask": {}},
    "Q4": {"id": "Q4", "verdict": "found", "answer": "是对个人记录整理会话说的", "basis": [{"file": QUOTE_FILE, "quote": "这个就是说某游戏的脚本，不是开源那个", "note": ""}], "confidence": "高", "affects": "无", "settled": False, "ask": {}},
    "C0": {"id": "C0", "verdict": "ask", "answer": "", "basis": [], "confidence": "低", "affects": "凭证",
           "ask": {"time": "08:47", "quote": "密码被打印进了输出", "doing": "在电脑上和 AI 排查登录问题", "guess": "不换，让 AI 清掉输出里的明文", "q": "08:47 AI 说数据库密码被打印进了会话输出，要换吗？我猜不换、让它清掉明文，对吗？"}},
    "C1": {"id": "C1", "verdict": "found", "answer": "这个户号尾号 4927，是搬走的旧居房东的表，不归本人缴", "basis": [{"file": QUOTE_FILE, "quote": "户号5101162684927 截至今日余额23.05元", "note": "短信"}], "confidence": "高", "affects": "钱", "settled": True, "ask": {}},
    "C2": {"id": "C2", "verdict": "inferred", "answer": "试用的是阿梅给的某游戏脚本", "basis": [{"file": QUOTE_FILE, "quote": "好的，我先试试他们给的登录方式", "note": ""}], "confidence": "中", "affects": "要做的事", "settled": False, "ask": {}},
}
MODEL_OUT = {"items": list(MODEL_ROWS.values())}


def fake_res(text, ok=True, error=""):
    return {"ok": ok, "result": text, "error": error, "seconds": 1.0, "cost": 0.05, "input_tokens": 10, "output_tokens": 10, "cache_read": 0, "cache_create": 0,
            "thinking_tokens": 0, "turns": 3, "backend": "claude", "model": "sonnet", "effort": "high", "images": 0}


class FakeLLM:
    """llm.run 换成按步骤回答的假的：selfcheck 返回 selfcheck_text()，edit 返回 edit_text()；记下每次的（步骤, 提示词, 工具, 目录）。"""

    def __init__(self, selfcheck=None, edit=None):
        self.selfcheck, self.edit, self.calls = selfcheck, edit, []

    def __call__(self, step, prompt, model=None, tools=None, cwd=None, add_dirs=None, images=None, tail="", effort=None):
        self.calls.append({"step": step, "prompt": prompt, "tools": tools, "cwd": cwd, "add_dirs": add_dirs})
        f = {"selfcheck": self.selfcheck, "edit": self.edit}.get(step)
        if f is None:
            return fake_res("", ok=False, error=f"测试里没有准备 {step} 的回答")
        r = f(len([c for c in self.calls if c["step"] == step]), prompt)
        if isinstance(r, Exception):
            raise r
        return r

    def prompts(self, step):
        return [c["prompt"] for c in self.calls if c["step"] == step]


def edit_out(naive=True):
    """假 edit 的输出。naive=True：不听自查的，三个问题都问（含已查到、已推断的）；False：只问自查说仍要问的那个。"""
    qs = [{"q": "11:58 说「要完全能二开这个项目」，指的是阿梅给卡密的某游戏脚本吗？", "thread": "T1", "about": "按阿梅给的登录方式去试用", "why": "决定交给哪个会话"},
          {"q": "09:25 对王五说「一个两三千」，算正式报价了吗？", "thread": "T1", "about": "", "why": "后面谈价按哪个口径"},
          {"q": "阿梅 11:45 要的卡密是什么东西？", "thread": "T1", "about": "", "why": "算不算接活"}]
    if not naive:
        qs = qs[1:2]
    return {"headline": "h", "threads": [{"id": "T1", "title": "事一", "time": "08:00–13:00", "anchor": "09:00", "place": "", "who": "", "result": "r", "summary": "s", "steps": [], "level": "main", "ids": []}],
            "decisions": [{"text": COMP["decisions"][0]["text"], "thread": "T1", "time": "10:27", "with": "", "src": "电脑线 10:27", "quote": "先只梳理不动手", "ids": [], "status": "定了", "show": True, "fold_reason": ""}],
            "todos": [{"text": t["text"][:30], "thread": "T1", "who": t["who"], "when": "", "kind": t["kind"], "src": t["src"], "quote": t["quote"], "ids": [], "status": "未办", "show": True, "fold_reason": "", "ledger_id": ""}
                      for t in COMP["todos"][:3]],
            "questions": qs, "ledger": [], "people": [], "misc": []}


def new_run(mode="noon", cutoff="13:00"):
    run = U.Run(DAY, cutoff, mode, False)
    for f in os.listdir(run.out):
        p = os.path.join(run.out, f)
        if os.path.isfile(p):
            os.remove(p)
    core.save_json(run.p("05_成稿.json"), COMP, indent=1)
    return run


def with_llm(fake, fn):
    old_run, old_sleep = llm.run, U.time.sleep
    llm.run, U.time.sleep = fake, lambda s: None
    try:
        return fn()
    finally:
        llm.run, U.time.sleep = old_run, old_sleep


def fresh_files(run):
    for f in S.NAMES + ("05b_综合.json", "05b_综合.md", "05b_综合.fail.json"):
        p = run.p(f)
        if os.path.exists(p):
            os.remove(p)


# ---------------------------------------------------------------- 1. 开关
def t_switch():
    fp = FEATURES_FILE
    set_features(selfcheck=False)
    check("开关：selfcheck=false 时 selfcheck_on 为假（edit 开着也一样），load() 仍只有 edit、learn 两个键", not features.selfcheck_on() and features.load() == {"edit": True, "learn": False})
    check("开关：on('selfcheck') 为假", not features.on("selfcheck"))
    set_features(selfcheck=True, edit=False)
    check("开关：selfcheck=true 但 edit 关着，自查不跑（它的结果是给 edit 用的）", not features.selfcheck_on())
    set_features(selfcheck=True)
    check("开关：edit、selfcheck 都开才跑；judge 关着也跑", features.selfcheck_on() and not features.judge_on())
    json.dump({"edit": True, "learn": False}, open(fp, "w"))
    check("开关：文件里没有 selfcheck 键（旧文件）= 关", not features.selfcheck_on())
    set_features()
    features.set_cli("edit,selfcheck")
    check("--features edit,selfcheck 临时打开", features.selfcheck_on())
    os.environ.pop(FEATURES_ENV, None)
    try:
        features.set_cli("edit,selfchec")
        ok = False
    except SystemExit:
        ok = True
    check("--features 拼错了报错，不悄悄忽略", ok)
    set_features()
    check("开关：selfcheck 不算进 any_on()（常识和规矩只看 edit、learn）", features.any_on() is True and features.load()["learn"] is False)
    real = json.load(open(os.path.join(os.path.dirname(os.path.abspath(S.__file__)), "features.json"), encoding="utf-8"))
    check("正式 skel/features.json 里 selfcheck 是布尔值（10-20 回放验过后打开）", isinstance(real.get("selfcheck"), bool), str(real))


# ---------------------------------------------------------------- 2. 步骤顺序和配置
def t_config():
    check("步骤顺序：selfcheck 在 compose 之后、judge 和 edit 之前", U.STEPS.index("compose") + 1 == U.STEPS.index("selfcheck") and U.STEPS.index("selfcheck") < U.STEPS.index("judge") < U.STEPS.index("edit"))
    check("阶段：selfcheck 自成一个阶段，在 compose 和 judge 之间", U.STAGES[U.STAGES.index(["compose"]) + 1] == ["selfcheck"] and U.STAGES[U.STAGES.index(["selfcheck"]) + 1] == ["judge"])
    check("FUNCS 里有 selfcheck", "selfcheck" in U.FUNCS)
    sc, vf = llm.step_cfg("selfcheck"), llm.step_cfg("verify")
    check("模型配置：selfcheck 用 sonnet，推理强度和 verify 一样（high）", sc["model"] == "sonnet" and sc["effort"] == vf["effort"] == "high", str(sc))
    check("工具配置：Read、Grep、Glob 加只许跑 query.py 和 kbindex.py search 的 Bash（索引的 build/update 不给）", sc["tools"] == ["Read", "Grep", "Glob", "Bash"] and sc.get("bash_allow") == ["python3 {scripts}/skel/query.py", "python3 {scripts}/skel/kbindex.py search"], str(sc))
    check("提示词文件在：selfcheck.md、edit_selfcheck.md", all(os.path.exists(os.path.join(os.path.dirname(os.path.abspath(S.__file__)), "prompts", f)) for f in ("selfcheck.md", "edit_selfcheck.md")))
    check("提示词补充规矩只加在 selfcheck.md：FACT_STEPS、RULE_STEPS 里有它（本人补充的事实和学到的规矩要喂给它）", "selfcheck.md" in U.FACT_STEPS and "selfcheck.md" in U.RULE_STEPS)
    check("重试：selfcheck 超时只发 1 次、出错最多 2 次", U.STEP_ATTEMPTS["selfcheck"] == (2, 1) and "block" not in U.STEP_ATTEMPTS)


# ---------------------------------------------------------------- 3. llm.py：只读 Bash
def t_llm_tools():
    sc = dict(llm.step_cfg("selfcheck"), full=False)          # 限定工具的老办法（full=false）；full 的另测在下面
    base, allowed = llm.tool_specs(sc)
    pre = f"Bash(python3 {portable.bash_path(os.path.join(llm.SCRIPTS, 'skel', 'query.py'))}:*)"
    pre_kb = f"Bash(python3 {portable.bash_path(os.path.join(llm.SCRIPTS, 'skel', 'kbindex.py'))} search:*)"
    check("tool_specs：--tools 里是工具名，--allowedTools 里 Bash 换成只许 query.py、kbindex.py search 的前缀", base == ["Read", "Grep", "Glob", "Bash"] and allowed == ["Read", "Grep", "Glob", pre, pre_kb], str((base, allowed)))
    base2, allowed2 = llm.tool_specs({"tools": ["Read", "Bash"]})
    check("tool_specs：配了 Bash 却没配 bash_allow → 不给 Bash（宁可少给）", base2 == ["Read"] and allowed2 == ["Read"], str((base2, allowed2)))
    v = dict(llm.step_cfg("verify"), full=False)
    check("tool_specs：没有 Bash 的步骤（verify、judge）两个列表就是配置里的工具，和以前一样", llm.tool_specs(v) == (v["tools"], v["tools"]) and llm.bash_env(v) == {})
    os.environ["SKEL_TL_ROOT_PROBE"] = "x"
    env = llm.bash_env(sc)
    check("bash_env：带 Bash 的步骤把 SKEL_*、QUERY_*、PHONE_ID 带进子进程（query.py 才和脚本看同一份数据），别的环境变量不带",
          env.get("SKEL_TL_ROOT") == os.environ["SKEL_TL_ROOT"] and env.get("PHONE_ID") and "HOME" not in env and "PATH" not in env, str(sorted(env)))
    del os.environ["SKEL_TL_ROOT_PROBE"]
    seen = {}

    def fake_sub(cmd, **kw):
        seen["cmd"], seen["env"], seen["cwd"] = cmd, kw.get("env") or {}, kw.get("cwd")

        class P:
            returncode, stderr = 0, ""
            stdout = json.dumps({"result": "ok", "total_cost_usd": 0, "num_turns": 1, "usage": {}})
        return P()
    old = subprocess.run
    subprocess.run = fake_sub
    try:
        cfg = llm.load_config()
        res = llm._run_claude("p", sc, cfg, TMP, [TMP])
        cmd = seen["cmd"]
        tools_arg = cmd[cmd.index("--tools") + 1]
        allow_arg = cmd[cmd.index("--allowedTools") + 1]
        check("命令行：--tools Read,Grep,Glob,Bash；--allowedTools 里 Bash 只授权 query.py；--add-dir 带上目录", res["ok"] and tools_arg == "Read,Grep,Glob,Bash" and allow_arg == "Read,Grep,Glob," + pre + "," + pre_kb and "--add-dir" in cmd, str(cmd[-8:]))
        check("命令行：子进程环境带上 SKEL_TL_ROOT、SKEL_LEDGER，但没有无关的环境变量", seen["env"].get("SKEL_TL_ROOT") == os.environ["SKEL_TL_ROOT"] and seen["env"].get("SKEL_LEDGER") == os.environ["SKEL_LEDGER"])
        llm._run_claude("p", v, cfg, TMP, [TMP])
        cmd = seen["cmd"]
        check("命令行：verify 这类没有 Bash 的步骤和以前一样（--tools Read,Grep,Glob，环境里没有 SKEL_*）", cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob" and cmd[cmd.index("--allowedTools") + 1] == "Read,Grep,Glob"
              and not any(k.startswith("SKEL_") for k in seen["env"]))
        llm._run_claude("p", llm.step_cfg("compose"), cfg, TMP, None)
        cmd = seen["cmd"]
        check("命令行：没有工具的步骤（compose）还是 --tools \"\"", cmd[cmd.index("--tools") + 1] == "" and "--allowedTools" not in cmd)
        for name in ("cross", "verify", "judge", "selfcheck"):
            check(f"配置：{name} 是 full（全部权限、在知识库里起；没配知识库时不生效）", llm.step_cfg(name).get("full") is True)
        raw_dir = os.path.join(TMP, "raw-data")
        old_vd = llm.vault_dir
        llm.vault_dir = lambda: ""            # 这个测试的头部给了临时知识库；这里模拟「没配知识库」
        try:
            llm._run_claude("p", llm.step_cfg("verify"), cfg, TMP, [raw_dir])
        finally:
            llm.vault_dir = old_vd
        check("命令行 full：没配知识库（paths.vault 空）时 full 不生效，照普通的只许读工具跑（不开 bypassPermissions）",
              "--permission-mode" not in seen["cmd"] and "--tools" in seen["cmd"], str(seen["cmd"]))
        vault = os.path.join(TMP, "vault-full")
        os.makedirs(vault, exist_ok=True)
        old_vd, old_get = llm.vault_dir, llm.prconfig.get
        llm.vault_dir = lambda: os.path.realpath(vault)
        llm.prconfig.get = lambda key, *a: False if key == "features.full_agent" else old_get(key, *a)
        try:
            llm._run_claude("p", llm.step_cfg("verify"), cfg, TMP, [raw_dir])
        finally:
            llm.vault_dir, llm.prconfig.get = old_vd, old_get
        check("命令行 full：配了知识库但 features.full_agent 没开（缺省）时 full 不生效，照普通的只许读工具跑（材料里别人的话不能借 bypassPermissions 执行）",
              "--permission-mode" not in seen["cmd"] and "--tools" in seen["cmd"], str(seen["cmd"]))
        llm.vault_dir = lambda: os.path.realpath(vault)
        llm.prconfig.get = lambda key, *a: True if key == "features.full_agent" else old_get(key, *a)
        try:
            llm._run_claude("p", llm.step_cfg("verify"), cfg, TMP, [raw_dir])
        finally:
            llm.vault_dir, llm.prconfig.get = old_vd, old_get
        cmd = seen["cmd"]
        check("命令行 full：工作目录是知识库，全部工具不用批准（bypassPermissions、没有 --tools），原料和理解目录用 --add-dir 加，追加系统提示词而不是替换",
              seen["cwd"] == os.path.realpath(vault) and cmd[cmd.index("--permission-mode") + 1] == "bypassPermissions" and "--tools" not in cmd and "--allowedTools" not in cmd
              and "--system-prompt" not in cmd and "--append-system-prompt" in cmd and "--disable-slash-commands" not in cmd
              and cmd[cmd.index("--add-dir") + 1:cmd.index("--add-dir") + 3] == [TMP, raw_dir]
              and "不要改它们" in cmd[cmd.index("--append-system-prompt") + 1], str(cmd))
        check("命令行 full：子进程环境带上 SKEL_*（query.py 和脚本看同一份数据）", seen["env"].get("SKEL_TL_ROOT") == os.environ["SKEL_TL_ROOT"])
    finally:
        subprocess.run = old


# ---------------------------------------------------------------- 4. 收集要查的条目
def t_collect():
    items, over = S.collect(COMP)
    ids = [i["id"] for i in items]
    check("收集：5 个问题全查，待办里查「等本人」和文字带疑问的（C0 等本人、C1 还是…没说、C2 没写），不查 C3（只是回一句）、C4（等对方）", ids == ["Q0", "Q1", "Q2", "Q3", "Q4", "C0", "C1", "C2"] and not over, str(ids))
    big = {"questions": [f"问题{k}？" for k in range(40)], "todos": []}
    items2, over2 = S.collect(big)
    check(f"收集：超过 {S.MAX_ITEMS} 条只查前 {S.MAX_ITEMS} 条，其余编号记下来", len(items2) == S.MAX_ITEMS and len(over2) == 10 and over2[0] == f"Q{S.MAX_ITEMS}")
    check("收集：成稿里没有问题也没有要答复的待办 → 空", S.collect({"questions": [], "todos": [{"text": "回复收到", "who": "本人", "kind": "待办"}]}) == ([], []))
    other = {"questions": [], "todos": [{"text": "要不要买？", "who": "蒋凤兰", "kind": "待办"}, {"text": "是否发货", "who": "本人", "kind": "等对方"}]}
    check("收集：别人的待办、等对方的不查", S.collect(other) == ([], []))
    bs = S.batches([{"id": f"Q{k}"} for k in range(S.BATCH + 3)])
    check(f"分批：超过 {S.BATCH} 条才分批；一般一批", len(bs) == 2 and len(bs[0]) == S.BATCH and len(S.batches(items)) == 1 and S.batches([]) == [])
    md = S.material(items, 1, 1, DAY, "noon", "13:00", "/x/05_成稿.json")
    check("材料：每个编号一段，带原话、出处", all(f"[{i}]" in md for i in ids) and "原话：「余额只剩23.05元」" in md and "出处：电脑线 08:47" in md and "/x/05_成稿.json" in md)


def t_where():
    run = new_run()
    core.save_json(os.environ["SKEL_LEDGER"], {"version": 1, "items": [], "updated": ""})
    prev = os.path.join(os.environ["SKEL_UNDERSTAND_ROOT"], "2026-10-19")
    os.makedirs(prev, exist_ok=True)
    txt = S.where_text(DAY, run.out, U.ROOT, core.VAULT)
    check("去哪查：路径跟着环境变量走——当天整理目录、前一天的整理目录、账本、day_facts 都在临时目录里", run.out in txt and prev in txt and os.environ["SKEL_LEDGER"] in txt and "None" not in txt, txt[:300])
    check("去哪查：query.py 命令用绝对路径，和 bash_allow 的前缀对得上", f"python3 {portable.bash_path(os.path.join(S.HERE, 'query.py'))} --person" in txt)
    check("去哪查：kbindex.py search 用绝对路径，和 bash_allow 的前缀对得上，写明查到要回原文核对", f"python3 {portable.bash_path(os.path.join(S.HERE, 'kbindex.py'))} search" in txt and "核不到就当没查到" in txt)
    dirs = S.read_dirs(U.ROOT)
    check("读目录：含知识库、临时时间线、账本所在目录；都存在、没有重复", core.VAULT in dirs and os.environ["SKEL_TL_ROOT"] in dirs and os.path.dirname(os.environ["SKEL_LEDGER"]) in dirs and len(dirs) == len(set(dirs)) and all(os.path.isdir(d) for d in dirs), str(dirs))


def t_data_tables():
    """钱表、账户表、人物名册（知识库 data/ 下的正本）：去哪查里列出来、在模型读得到的目录之内；不存在的不列；模型引用它们的原话能核到（第 8 步）。全在临时目录，不依赖真表内容。"""
    with tempfile.TemporaryDirectory() as vt:
        for rel, text in (("data/money/money.jsonl", '{"id": "M20261014-04", "for": "转给赵工代买 Mac mini", "amount": 7900.0}\n'),
                          ("data/accounts/accounts.jsonl", '{"id": "A002", "kind": "电费户", "name": "国网电费户·旧居（房东的表）", "owner": "p-0058 某房东", "identifier": "5101098765432", "status": "不归本人缴"}\n'),
                          ("data/people/registry.jsonl", '{"id": "p-0058", "name": "谭俊芬"}\n')):
            fp = os.path.join(vt, *rel.split("/"))
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            open(fp, "w", encoding="utf-8").write(text)
        old_vault = core.VAULT
        core.VAULT = vt                                    # read_dirs 里的「知识库」换成临时库；where_text 的 vault 参数同一个
        try:
            run = new_run()
            txt = S.where_text(DAY, run.out, U.ROOT, vt)
            roots = S._roots(U.ROOT)
            check("读目录：临时知识库在里面", vt in S.read_dirs(U.ROOT))
            for label, rel in (("钱表", "data/money/money.jsonl"), ("账户表", "data/accounts/accounts.jsonl"), ("人物名册", "data/people/registry.jsonl")):
                fp = os.path.join(vt, *rel.split("/"))
                check(f"去哪查：{label}的绝对路径列出来了", f"- {label}：`{fp}`" in txt, txt[:200])
                check(f"{label}在模型读得到的目录之内（resolve_file 认）", S.resolve_file(fp, roots) == os.path.realpath(fp))
            check("说明里写清用途：谁欠谁、户号是谁的、归不归本人缴、卡尾号、订阅续期；先 Grep、别整份读",
                  all(w in txt for w in ("谁欠谁", "户号是谁的", "要不要本人缴", "卡尾号", "续期", "Grep")) and "money.jsonl" in txt)
            acct = os.path.join(vt, "data", "accounts", "accounts.jsonl")
            check("模型引用账户表里的原话（旧居户号归房东、不归本人缴）能核到，found 保持 found",
                  S.quote_in_file("户号是5101098765432", acct) is False and S.quote_in_file('"identifier": "5101098765432", "status": "不归本人缴"', acct) is True)
            raw = {"id": "C1", "verdict": "found", "answer": "这个户号是旧居房东的表，不归本人缴", "basis": [{"file": acct, "quote": '"status": "不归本人缴"', "note": "账户表 A002"}], "confidence": "高", "affects": "钱", "settled": True, "ask": {}}
            item = {"id": "C1", "kind_of": "todo", "text": "缴电费：国网短信说余额只剩 23.05 元，户号 5101098765432", "who": "本人", "kind": "提醒", "when": "", "src": "", "quote": ""}
            r = S.norm_row(raw, item, roots)
            check("规整：引用账户表的 found 出处核得到（verified），settled 保留——这类问题不再问本人", r["verdict"] == "found" and r["basis"][0]["verified"] and r["settled"], str(r["basis"]))
            # 表不在：不列、不报错
            os.remove(os.path.join(vt, "data", "money", "money.jsonl"))
            txt2 = S.where_text(DAY, run.out, U.ROOT, vt)
            check("钱表不在：不列它（别的两张照列），也不出现 None", "- 钱表：" not in txt2 and "- 账户表：" in txt2 and "- 人物名册：" in txt2 and "None" not in txt2)
            # 知识库不在模型读得到的目录里（vault 参数和 read_dirs 的知识库不是一个）：不列，免得告诉模型一个读不到的路径
            core.VAULT = old_vault
            txt3 = S.where_text(DAY, run.out, U.ROOT, vt)
            check("vault 参数不在 read_dirs 之内：data 下三个文件都不列", "- 账户表：" not in txt3 and "- 人物名册：" not in txt3)
        finally:
            core.VAULT = old_vault
    with tempfile.TemporaryDirectory() as empty:
        old_vault = core.VAULT
        core.VAULT = empty
        try:
            txt4 = S.where_text(DAY, new_run().out, U.ROOT, empty)
            check("知识库里没有 data/：三个都不列，其余照旧（query.py 命令还在）", "- 钱表：" not in txt4 and "- 账户表：" not in txt4 and "- 人物名册：" not in txt4 and "query.py --person" in txt4)
        finally:
            core.VAULT = old_vault
    p = open(os.path.join(S.HERE, "prompts", "selfcheck.md"), encoding="utf-8").read()
    check("提示词：「钱、户号、账户是谁的」先 Grep 钱表、账户表、人物名册", "钱表、账户表、人物名册" in p and "户号是谁的、归不归本人缴" in p and "{where}" in p)


# ---------------------------------------------------------------- 5. 规整模型输出
def t_credential_precedent():
    """2026-10-21 第 7 条：凭证、密码类的问题，自查先找本人当天对同类事的说法（先例），猜测和先例一致并附原话。
    起因：10-20 14:28 本人对数据库密码说「不换了，你把它之前的全部清掉就行了」，晚上另一条明文管理员密码的问题自查猜「要换」，没找先例。
    不把模型指去存凭证的页（页里有明文，模型读了可能抄进结论），只改提示词。"""
    p = open(os.path.join(S.HERE, "prompts", "selfcheck.md"), encoding="utf-8").read()
    check("提示词：凭证、密码类按「找先例」查，不去读存凭证的页、不写凭证值", "凭证、密码、密钥" in p and "不要去读存凭证的页面" in p and "不要出现任何凭证值" in p)
    check("提示词：有「找先例」一节——同一天、同一类事本人已经表过态的话，去 answers、human.jsonl、day_facts、tags 里找", "找先例" in p and "同一天、同一类事" in p and "human.jsonl" in p and "day_facts" in p)
    check("提示词：猜测要和先例一致、先例原话逐字放进 basis；ask 的 guess 先说按本人几点说的哪句话", "必须和先例一致" in p and "逐字放进 basis" in p and "按本人 HH:MM 说的" in p)
    check("提示词：没找到先例也要在 guess 里说明", "当天没找到同类先例" in p)
    check("提示词：ask 的字段说明里 guess、q 带先例原话", "按先例写，并附先例的原话" in p)
    check("提示词：占位符还在，示例里的花括号没被动", "{where}" in p and "{owner_name}" in p and '"verdict":"found|inferred|ask"' in p)
    with tempfile.TemporaryDirectory() as vt:
        page = os.path.join(vt, "wiki", "meta", "私有凭证与密钥.md")
        os.makedirs(os.path.dirname(page))
        open(page, "w", encoding="utf-8").write("# 私有凭证与密钥\n")
        old_vault = core.VAULT
        core.VAULT = vt
        try:
            run = new_run()
            txt = S.where_text(DAY, run.out, U.ROOT, vt)
            check("去哪查：不列存凭证的页（就算它在、模型读得到）", "私有凭证与密钥" not in txt)
        finally:
            core.VAULT = old_vault


def t_norm():
    roots = S._roots(U.ROOT)
    items, _ = S.collect(COMP)
    by = {i["id"]: i for i in items}
    rows, miss = S.norm_batch(MODEL_OUT, items, roots)
    check("规整：8 条都有结论，没有漏的", sorted(rows) == sorted(by) and miss == [], str(miss))
    check("规整：出处原话核得到的 found 保持 found（含 ensure_ascii 转义写法的文件）", rows["Q0"]["verdict"] == "found" and rows["Q0"]["basis"][0]["verified"] and rows["C1"]["verdict"] == "found")
    raw = copy.deepcopy(MODEL_ROWS["Q0"])
    raw["basis"][0]["quote"] = "这句话文件里根本没有"
    r = S.norm_row(raw, by["Q0"], roots)
    check("规整：found 的出处原话核不到 → 降成 inferred，并写明", r["verdict"] == "inferred" and "没核到" in r["note"] and not r["basis"][0]["verified"])
    raw["basis"] = []
    check("规整：found 没有出处 → 降成 inferred", S.norm_row(raw, by["Q0"], roots)["verdict"] == "inferred")
    raw = copy.deepcopy(MODEL_ROWS["Q0"])
    raw["basis"][0]["file"] = "/etc/hosts"
    check("规整：出处文件不在能读的目录里 → 核不到（不读目录外的文件），降成 inferred", S.norm_row(raw, by["Q0"], roots)["verdict"] == "inferred")
    raw = copy.deepcopy(MODEL_ROWS["Q1"])
    raw.update(confidence="低", affects="钱")
    r = S.norm_row(raw, by["Q1"], roots)
    check("规整：inferred 把握低又涉及钱 → 改回 ask，推断当成 AI 的猜测", r["verdict"] == "ask" and r["ask"]["guess"] == raw["answer"] and r["affects"] == "钱", str(r))
    raw = copy.deepcopy(MODEL_ROWS["Q1"])
    raw.update(confidence="低", affects="要做的事")
    check("规整：inferred 把握低但不涉及钱、承诺、账号、凭证 → 仍是 inferred（照常放出）", S.norm_row(raw, by["Q1"], roots)["verdict"] == "inferred")
    raw = copy.deepcopy(MODEL_ROWS["Q1"])
    raw.update(confidence="低", affects="要做的事", answer="多半是同一个账号和登录的事")
    check("规整：把握低但模型判的 affects 不是钱、承诺、账号、凭证 → 不因为文字里有「账号、登录」就拦成问题", S.norm_row(raw, by["Q1"], roots)["verdict"] == "inferred")
    raw = {"id": "Q2", "verdict": "ask", "affects": "无", "ask": {"guess": "多半是路过"}}
    r = S.norm_row(raw, by["Q2"], roots)
    check("规整：ask 但答案不改变任何事，有猜测 → 改成 inferred（把握低），不问", r["verdict"] == "inferred" and "多半是路过" in r["answer"] and r["confidence"] == "低")
    r = S.norm_row(MODEL_ROWS["Q3"], by["Q3"], roots)
    check("规整：ask 但答案不改变任何事、也没有猜测 → drop（不问，没有结论可写）", r["verdict"] == "drop")
    raw = {"id": "Q2", "verdict": "ask", "affects": "钱", "ask": {"guess": "g"}}
    r = S.norm_row(raw, by["Q2"], roots)
    check("规整：ask 没给改窄问法 → 用原问题加「我猜：…，对吗？」顶上", r["verdict"] == "ask" and r["ask"]["q"].startswith("对王五口头说的") and r["ask"]["q"].endswith("我猜：g，对吗？"), r["ask"]["q"])
    check("规整：缺 verdict、found 缺 answer、不是 dict → 没法用（按没查过走）", S.norm_row({"id": "Q0"}, by["Q0"], roots) is None and S.norm_row({"id": "Q0", "verdict": "found"}, by["Q0"], roots) is None and S.norm_row("x", by["Q0"], roots) is None)
    rows2, miss2 = S.norm_batch({"items": [MODEL_ROWS["Q0"]]}, items, roots)
    check("规整：模型漏了的编号记进 missing", sorted(rows2) == ["Q0"] and "Q1" in miss2 and "C2" in miss2)
    raw = copy.deepcopy(MODEL_ROWS["Q4"])
    raw["answer"] = "号码 13\x3812345678 的 key sk-\x61bcdefghijklmnopqrstuvwxyz1234，卡 " + "6222" + "0212" + "3456" + "7890" + "123"
    r = S.norm_row(raw, by["Q4"], roots)
    check("规整：结论里的手机号原样，密钥隐去、卡号遮中间", "13\x3812345678" in r["answer"] and "sk-\x61bcdefghijklmnopqrstuvwxyz1234" not in r["answer"] and "6222" + "0212" + "3456" + "7890" + "123" not in r["answer"] and "62…23" in r["answer"], r["answer"])
    check("取整句 tidy：够短原样；太长退到句末标点，再退到逗号；都没有就返回空串（不用「…」截半句）",
          S.tidy("不换，让 AI 清掉输出里的明文", 50) == "不换，让 AI 清掉输出里的明文" and S.tidy("第一句话在这里。第二句话也在这里，还有后半截内容没写完", 25) == "第一句话在这里。第二句话也在这里"
          and S.tidy("很长" * 30, 20) == "" and "…" not in S.tidy("甲乙丙丁戊己庚辛壬癸，子丑寅卯辰巳午未申酉戌亥，天地玄黄宇宙洪荒", 25))
    raw = copy.deepcopy(MODEL_ROWS["C0"])
    raw["ask"]["guess"] = "这是一段特别特别长的猜测" * 20
    r = S.norm_row(raw, by["C0"], roots)
    check("规整：猜测太长不加「…」（存前 200 字，给本人看时才取整句）", "…" not in r["ask"]["guess"] and len(r["ask"]["guess"]) <= 200)
    check("核原话：太短（不足 4 个字）不算核到", not S.quote_in_file("好的", QUOTE_FILE) and S.quote_in_file("先试试他们给的登录方式", QUOTE_FILE))
    doc = S.merge(DAY, "noon", "13:00", "h", "r1", items, rows, [], [], [], {"cost": 1}, "sonnet")
    check("合并：计数、顺序（问题在前）、没给结论的、失败的批", doc["counts"] == {"found": 3, "inferred": 2, "ask": 2, "drop": 1} and [r["id"] for r in doc["items"]][:3] == ["Q0", "Q1", "Q2"]
          and doc["asked"] == 8 and doc["unchecked"] == [], str(doc["counts"]))
    md = S.render_md(doc)
    check("渲染：05_自查.md 分「仍要问 / 已查到 / 已推断 / 不问」几节，找不到原话的标出来", "## 仍要问" in md and "## 已查到" in md and "## 已推断" in md and "## 不问" in md)


# ---------------------------------------------------------------- 6. 下游：问题数的变化
def build_doc(run):
    items, over = S.collect(COMP)
    rows, miss = S.norm_batch(MODEL_OUT, items, S._roots(U.ROOT))
    doc = S.merge(DAY, run.mode, run.cutoff, U.comp_hash(run.p("05_成稿.json")), run.run_id, items, rows, miss, over, [], {}, "sonnet")
    core.save_json(run.p(S.NAME), doc, indent=1)
    return doc


def t_views():
    run = new_run()
    doc = build_doc(run)
    v = S.view_for_edit(COMP, doc)
    check("给 edit 的候选：5 个问题只剩 1 个（Q2，仍要问）；已查到、已推断、不问的拿掉", v["questions"] == [COMP["questions"][2]], str(v["questions"]))
    check("给 edit 的候选：有结论的待办（C0、C1、C2）多了 selfcheck 字段；没查的（C3、C4）没有；text、quote 原样", all("selfcheck" in v["todos"][k] for k in (0, 1, 2)) and all("selfcheck" not in v["todos"][k] for k in (3, 4))
          and all(v["todos"][k]["text"] == COMP["todos"][k]["text"] and v["todos"][k]["quote"] == COMP["todos"][k]["quote"] for k in range(5)))
    check("给 edit 的候选：成稿原文件对象一个字没动（questions 仍是 5 个，待办没有 selfcheck）", len(COMP["questions"]) == 5 and all("selfcheck" not in t for t in COMP["todos"]))
    sc1 = v["todos"][1]["selfcheck"]
    check("selfcheck 字段：C1 是 found + settled，带出处；C0 是 ask，带猜测和影响", sc1["verdict"] == "found" and sc1.get("settled") is True and "出处" not in sc1.get("basis", "") and v["todos"][0]["selfcheck"]["guess"] == "不换，让 AI 清掉输出里的明文"
          and v["todos"][0]["selfcheck"]["affects"] == "凭证")
    j = S.view_for_judge(COMP, doc)
    check("给 judge 的候选：只给待办挂 selfcheck，问题不动", len(j["questions"]) == 5 and "selfcheck" in j["todos"][2])
    sec = S.section_for_edit(doc)
    check("edit 材料末尾的一节：每条一行，写明已查到 / 已推断 / 仍要问 / 不问；仍要问带时刻、原话、当时在做什么、猜测、建议问法",
          "已查到" in sec and "AI 推断：" in sec and "仍要问" in sec and "不问" in sec and "时刻 09:25" in sec and "AI 的最佳猜测：只是给她的大致价格" in sec and "建议问法：09:25 你对王五说" in sec
          and "settled" in sec, sec[:200])
    rules = S.rules_for_edit()
    check("edit 补充规则：说清已查到不再问、settled 不放出、仍要问带猜测", "不要再作为问题" in rules and "settled" in rules and "AI 猜" in rules)
    check("judge 的一行：已查到 / AI 推断 / 仍拿不准", "已查到" in S.judge_line(sc1) and "AI 推断" in S.judge_line(v["todos"][2]["selfcheck"]) and "仍拿不准" in S.judge_line(v["todos"][0]["selfcheck"]) and S.judge_line({}) == "")
    items, _ = J.collect_items(DAY, j, {"items": []})
    c1 = [i for i in items if i["id"] == "C1"][0]
    check("judge 收集：待办带上 selfcheck；没有自查的成稿里就没有这个键", c1.get("selfcheck", {}).get("verdict") == "found" and "selfcheck" not in [i for i in J.collect_items(DAY, COMP, {"items": []})[0] if i["id"] == "C1"][0])


def run_edit(run, naive=True, selfcheck_on=True, doc=True, extra_features=None):
    """跑一遍 _edit（edit 是假的），返回 (05b 的 dict, 提示词)。"""
    set_features(selfcheck=selfcheck_on, **(extra_features or {}))
    fresh_files(run)
    if doc:
        build_doc(run)
    fake = FakeLLM(edit=lambda n, p: fake_res(json.dumps(edit_out(naive), ensure_ascii=False)))
    with_llm(fake, lambda: U.step_edit(run))
    return core.load_json(run.p("05b_综合.json")), fake.prompts("edit")[0]


def t_downstream():
    run = new_run()
    off, p_off = run_edit(run, naive=True, selfcheck_on=False, doc=False)
    n_q_off, shown_off = len(off["questions"]), sum(1 for t in off["todos"] if t["show"])
    shown_set_off = {t["text"][:4] for t in off["todos"] if t["show"]}
    check("基线（开关关）：假 edit 问了 3 个问题；3 条待办里被问题挡住的 1 条（按阿梅…）不放出，放出 2 条", n_q_off == 3 and shown_off == 2 and shown_set_off == {"决定要不", "缴电费："}, f"{n_q_off} {shown_off} {shown_set_off}")
    check("开关关：edit 提示词里没有「自查结果」，05b 的 _meta 没有 selfcheck", "自查结果" not in p_off and "selfcheck" not in off["_meta"])
    # 开关关，但理解目录里留着 05_自查.json
    off2, p_off2 = run_edit(run, naive=True, selfcheck_on=False, doc=True)
    check("开关关着、目录里有 05_自查.json：不读它——提示词和没有这个文件时一字不差，问题数不变", p_off2 == p_off and len(off2["questions"]) == 3 and "selfcheck" not in off2["_meta"])
    # 开
    on, p_on = run_edit(run, naive=True, selfcheck_on=True, doc=True)
    qs_on = [q["q"] for q in on["questions"]]
    check("开关开、edit 不听话（三个问题都问了）：脚本去掉已查到、已推断的两个，只剩 1 个——问题 3 → 1", len(on["questions"]) == 1 and "一个两三千" in qs_on[0], str(qs_on))
    check("仍要问的那个换成自查改窄后的问法（带时刻、原话、猜测），why 保留", qs_on == ["09:25 你对王五说「一个两三千」，算正式报价吗？我猜只是大致价格，对吗？"] and on["questions"][0]["why"], str(qs_on))
    check("仍要问的问题带 selfcheck 补充（时刻、原话、当时在做什么、猜测）", on["questions"][0]["selfcheck"]["time"] == "09:25" and on["questions"][0]["selfcheck"]["doing"] and on["questions"][0]["selfcheck"]["guess"])
    check("edit 提示词：有「自查结果」一节和「自查结果怎么用」规矩；成稿候选里只剩 1 个问题", "## 自查结果" in p_on and "自查结果怎么用" in p_on and "[Q2] 仍要问" in p_on and p_on.count("一个两三千") >= 2 and "要完全能二开的这个项目" not in p_on.split("## 自查结果")[0], p_on[-600:])
    check("edit 提示词：成稿候选的 JSON 里待办带 selfcheck", '"selfcheck"' in p_on and '"settled": true' in p_on)
    todos_on = {t["text"][:6]: t for t in on["todos"]}
    c1 = [t for t in on["todos"] if t["text"].startswith("缴电费")][0]
    check("待办：查到「不归本人」的缴电费（found + settled + 出处核到）→ 不放出、已办，折叠原因写「自查：…」", not c1["show"] and c1["status"] == "已办" and c1["fold_reason"].startswith("自查："), str(c1))
    c0 = [t for t in on["todos"] if t["text"].startswith("决定要不要")][0]
    check("待办：仍要问的等本人待办放出，text 末尾补「（AI 猜：…）」", c0["show"] and c0["text"].endswith("（AI 猜：不换，让 AI 清掉输出里的明文）"), c0["text"])
    c2 = [t for t in on["todos"] if t["text"].startswith("按阿梅")][0]
    check("待办：推断出的待办照常放出，text 不加猜测", c2["show"] and "AI 猜" not in c2["text"])
    shown_set_on = {t["text"][:4] for t in on["todos"] if t["show"]}
    check("放出的待办：不再放不属于本人的缴电费，被已查到的问题挡住的「按阿梅…」放回来——{决定要不要, 缴电费} → {决定要不要, 按阿梅给}", shown_set_on == {"决定要不", "按阿梅给"}, str(shown_set_on))
    m = on["_meta"]["selfcheck"]
    check("_meta.selfcheck 记下改了什么：去掉 2 个问题、换问法 1 个、不放出 1 条、补猜测 1 条", m["used"] and len(m["removed_questions"]) == 2 and m["enriched_questions"] == ["Q2"] and len(m["forced"]) == 1 and m["guess_added"] == ["C0"]
          and m["counts"]["found"] == 3, str(m))
    codes = {i["code"] for i in on["_meta"]["issues"]}
    check("issues 里有对应的警告（脚本去掉了 edit 仍问的问题、改了待办）", {"selfcheck_question_removed", "selfcheck_forced"} <= codes, str(codes))
    # edit 听话：只问仍要问的
    good, p_good = run_edit(run, naive=False, selfcheck_on=True, doc=True)
    check("开关开、edit 听话（只问 1 个）：还是 1 个，脚本不用去掉任何问题", len(good["questions"]) == 1 and good["_meta"]["selfcheck"]["removed_questions"] == [] and good["_meta"]["selfcheck"]["enriched_questions"] == ["Q2"])
    # 被问题挡成「待确认」的待办要放回来
    ed = E.norm_edit(edit_out(naive=True))
    ed["todos"][2].update(status="待确认", show=False, fold_reason="待确认：由问题1带出，不进「要你做的」")
    notes = S.apply(ed, core.load_json(run.p(S.NAME)), {"todos": {"0": 0, "1": 1, "2": 2}}, COMP)
    check("被已查到的问题挡成「待确认」的待办放回「要你做的」", ed["todos"][2]["show"] and ed["todos"][2]["status"] == "未办" and len(notes["restored_todos"]) == 1, str(notes))
    check("match_question：同一时刻 + 同一句引文的认得出；不相干的认不出", S.match_question({"q": "11:58 说「要完全能二开这个项目」，指的是某游戏脚本吗？", "about": ""}, COMP["questions"]) == 0
          and S.match_question({"q": "今天中午吃什么", "about": ""}, COMP["questions"]) is None)
    check("selfcheck_doc：哈希对不上（成稿重出过）→ 不用", U.selfcheck_doc(run, COMP) is not None and (core.save_json(run.p("05_成稿.json"), dict(COMP, story="changed")) or U.selfcheck_doc(run, COMP) is None))
    core.save_json(run.p("05_成稿.json"), COMP, indent=1)
    set_features(selfcheck=True)
    d = core.load_json(run.p(S.NAME))
    d["mode"] = "night"
    core.save_json(run.p(S.NAME), d)
    check("selfcheck_doc：模式对不上（中午的自查结果给夜里用）→ 不用", U.selfcheck_doc(run, COMP) is None)
    set_features(selfcheck=False)
    build_doc(run)
    check("selfcheck_doc：开关关着 → 不用，文件在也不读", U.selfcheck_doc(run, COMP) is None)


# ---------------------------------------------------------------- 7. 步骤本身：跑通、降级
def t_step():
    set_features(selfcheck=False)
    run = new_run()
    try:
        U.step_selfcheck(run)
        ok = False
    except RuntimeError:
        ok = True
    check("开关关着：直接调 step_selfcheck 报错（main 里本来就不会排它），不调模型，不写文件", ok and not os.path.exists(run.p(S.NAME)))
    set_features(selfcheck=True)
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: fake_res(json.dumps(MODEL_OUT, ensure_ascii=False)))
    tot = with_llm(fake, lambda: U.step_selfcheck(run))
    doc = core.load_json(run.p(S.NAME))
    check("跑通：一批一次调用，写 05_自查.json、05_自查.md；用量记进返回值", len(fake.prompts("selfcheck")) == 1 and doc["counts"] == {"found": 3, "inferred": 2, "ask": 2, "drop": 1} and os.path.exists(run.p("05_自查.md")) and tot["calls"] >= 1, str(doc.get("counts")))
    c = fake.calls[0]
    check("调用：工具来自配置（Read、Grep、Glob、Bash），目录含知识库和临时理解目录；cwd 是当天理解目录", c["cwd"] == run.out and core.VAULT in (c["add_dirs"] or []) and os.environ["SKEL_UNDERSTAND_ROOT"] in (c["add_dirs"] or []) and c["tools"] is None, str(c["add_dirs"]))
    p = c["prompt"]
    check("提示词：有本人的原话、三种结论、settled、材料（8 条）、去哪查（绝对路径）、本人补充的事实（共用开头）",
          "逐条先自己去查" in p and "found" in p and "inferred" in p and "ask" in p and "settled" in p and "[Q0]" in p and "[C2]" in p and run.out in p and "query.py" in p and "本人补充过的事实" in p and "{where}" not in p and "{day}" not in p, p[:200])
    check("提示词：占位符都填了（没有留下 {owner_name} 之类）", "{owner_name}" not in p)
    recs = [json.loads(x) for x in open(run.p("runs.jsonl"), encoding="utf-8")]
    check("运行记录：selfcheck 的调用记了一行（kind=call，step=selfcheck）", any(r.get("kind") == "call" and r.get("step") == "selfcheck" and r.get("ok") for r in recs))
    # 空：没有要查的
    run = new_run()
    core.save_json(run.p("05_成稿.json"), {"questions": [], "todos": [], "decisions": []})
    fake = FakeLLM(selfcheck=lambda n, p: fake_res("{}"))
    with_llm(fake, lambda: U.step_selfcheck(run))
    d2 = core.load_json(run.p(S.NAME))
    check("没有要查的 → 不调模型，写一份空结果（edit 当没有自查）", fake.calls == [] and d2["items"] == [] and U.selfcheck_doc(run, {}) is None)
    # 分批
    run = new_run()
    big = dict(COMP, questions=[f"问题{k}？" for k in range(S.BATCH + 4)], todos=[])
    core.save_json(run.p("05_成稿.json"), big)
    seen_ids = []

    def ans(n, prompt):
        ids = []
        for line in prompt.split("===== 材料 =====")[1].splitlines():
            if line.startswith("#### ["):
                ids.append(line[6:line.index("]")])
        seen_ids.append(ids)
        return fake_res(json.dumps({"items": [{"id": i, "verdict": "inferred", "answer": "猜", "basis": [], "confidence": "中", "affects": "无", "ask": {}} for i in ids]}, ensure_ascii=False))
    fake = FakeLLM(selfcheck=ans)
    with_llm(fake, lambda: U.step_selfcheck(run))
    d3 = core.load_json(run.p(S.NAME))
    check(f"分批：{S.BATCH + 4} 条分 2 批并行，结果合在一起", len(fake.calls) == 2 and len(d3["items"]) == S.BATCH + 4 and d3["counts"]["inferred"] == S.BATCH + 4 and sorted(len(x) for x in seen_ids) == [4, S.BATCH], str([len(x) for x in seen_ids]))
    # 一批失败、一批成功：成功的照用，失败的按没查走
    run = new_run()
    core.save_json(run.p("05_成稿.json"), big)

    def half(n, prompt):
        if "批 2/2" in prompt:         # 第 2 批一直出错（含重发），第 1 批正常
            return fake_res("", ok=False, error="is_error=True api_error 'overloaded'")
        return ans(n, prompt)
    fake = FakeLLM(selfcheck=half)
    seen_ids.clear()
    with_llm(fake, lambda: U.step_selfcheck(run))
    d4 = core.load_json(run.p(S.NAME))
    check("一批失败（出错重发一次仍失败）、一批成功：成功的批照用，失败的批里的条目记进 unchecked、failed_batches", len(d4["failed_batches"]) == 1 and len(d4["unchecked"]) in (4, S.BATCH) and len(d4["items"]) + len(d4["unchecked"]) == S.BATCH + 4
          and "selfcheck" in run.degraded and "selfcheck" not in run.soft_fail, str(d4["failed_batches"]))


def t_degrade():
    set_features(selfcheck=True)
    # 出错
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: fake_res("", ok=False, error="is_error=True api_error 'overloaded'"))
    r = with_llm(fake, lambda: U.step_selfcheck(run))
    check("出错（重发一次仍出错）：不抛异常，返回 None，共调用 2 次", r is None and len(fake.calls) == 2, str(len(fake.calls)))
    check("出错：写 05_自查.fail.json（含错误、成稿哈希），没有 05_自查.json；记 soft_fail 和运行记录里的 note", os.path.exists(run.p("05_自查.fail.json")) and not os.path.exists(run.p(S.NAME)) and "selfcheck" in run.soft_fail
          and any(json.loads(x).get("note", "").startswith("selfcheck 失败") for x in open(run.p("runs.jsonl"), encoding="utf-8")))
    check("出错：下游拿不到自查结果（selfcheck_doc 为 None）", U.selfcheck_doc(run, COMP) is None)
    # 超时：只发 1 次
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: fake_res("", ok=False, error="超时 1200 秒"))
    r = with_llm(fake, lambda: U.step_selfcheck(run))
    check("超时：只发 1 次，不再重发（别再多拖 20 分钟），降级往下走", r is None and len(fake.calls) == 1 and os.path.exists(run.p("05_自查.fail.json")), str(len(fake.calls)))
    # 抛异常
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: RuntimeError("命令行起不来"))
    r = with_llm(fake, lambda: U.step_selfcheck(run))
    check("llm.run 里抛异常（被 llm.run 接成失败）：同样降级", r is None and os.path.exists(run.p("05_自查.fail.json")))
    # 输出不是 JSON
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: fake_res("我查了一下，大概没问题"))
    r = with_llm(fake, lambda: U.step_selfcheck(run))
    check("输出不是 JSON：带着错误再问一次，仍不行 → 降级往下走", r is None and len(fake.calls) == 2 and os.path.exists(run.p("05_自查.fail.json")))
    # 全批没有可用结论
    run = new_run()
    fake = FakeLLM(selfcheck=lambda n, p: fake_res(json.dumps({"items": [{"id": "Q0", "verdict": "不知道"}]})))
    r = with_llm(fake, lambda: U.step_selfcheck(run))
    d = core.load_json(run.p(S.NAME))
    check("模型给的结论都没法用（verdict 不对）：等于没有结果，按失败处理——不抛异常，写 fail.json，下游按没有自查走", r is None and d is None and os.path.exists(run.p("05_自查.fail.json")) and U.selfcheck_doc(run, COMP) is None)
    # 降级后 edit 和没开时一字不差
    run = new_run()
    off, p_off = run_edit(run, naive=True, selfcheck_on=False, doc=False)
    set_features(selfcheck=True)
    fresh_files(run)
    fake = FakeLLM(selfcheck=lambda n, p: fake_res("", ok=False, error="超时 1200 秒"), edit=lambda n, p: fake_res(json.dumps(edit_out(True), ensure_ascii=False)))
    with_llm(fake, lambda: (U.step_selfcheck(run), U.step_edit(run)))
    got = core.load_json(run.p("05b_综合.json"))
    check("自查失败后跑 edit：提示词和没开时一字不差，问题数、放出的待办数不变，_meta 没有 selfcheck", fake.prompts("edit")[0] == p_off and len(got["questions"]) == len(off["questions"]) == 3
          and sum(t["show"] for t in got["todos"]) == sum(t["show"] for t in off["todos"]) and "selfcheck" not in got["_meta"])
    # 方式 B：file 后端等回答不是失败
    set_features(selfcheck=True)
    run = new_run()
    llm.reset_agent_state()
    os.environ["SKEL_LLM_BACKEND"] = "file"
    try:
        pending = False
        try:
            U.step_selfcheck(run)
        except llm.AgentPending:
            pending = True
        reqs = llm.pending_requests()
        check("方式 B：file 后端没有回答时抛 AgentPending（不是失败）：不写 fail.json、不记 soft_fail，请求文件写好了", pending and not os.path.exists(run.p("05_自查.fail.json")) and "selfcheck" not in run.soft_fail
              and len(reqs) == 1 and reqs[0]["step"] == "selfcheck" and os.path.exists(reqs[0]["request"]), str(reqs))
        req = open(reqs[0]["request"], encoding="utf-8").read()
        check("方式 B：请求文件写明可以读文件（Read、Grep、Glob、Bash）、读哪些目录、建议 sonnet / high", "Bash" in req and "sonnet" in req and "high" in req and core.VAULT in req, req[:600])
        with open(reqs[0]["response"], "w", encoding="utf-8") as f:
            f.write(json.dumps(MODEL_OUT, ensure_ascii=False))
        llm.reset_agent_state()
        U.step_selfcheck(run)
        d = core.load_json(run.p(S.NAME))
        check("方式 B：回答写好后再跑同一步，读回答往下做，结果和方式 A 一样", d and d["counts"] == {"found": 3, "inferred": 2, "ask": 2, "drop": 1} and not os.path.exists(run.p("05_自查.fail.json")), str(d and d["counts"]))
    finally:
        os.environ.pop("SKEL_LLM_BACKEND", None)
        llm.reset_agent_state()


# ---------------------------------------------------------------- 8. main：开关关着时步骤列表和以前一样
def t_main():
    import io
    import contextlib
    calls = []
    old = (U.FUNCS, sys.argv, U.core.need_disk)
    U.FUNCS = {n: (lambda name: (lambda run: calls.append(name)))(n) for n in old[0]}
    U.core.need_disk = lambda: None
    out = {}
    for tag, on in (("off", False), ("on", True)):
        calls.clear()
        set_features(selfcheck=on, judge=True)
        sys.argv = ["understand.py", DAY, "--mode", "noon", "--from-step", "compose"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                U.main()
            except SystemExit:
                pass
        out[tag] = list(calls)
    check("main（--from-step compose）：开关关着，后面的步骤就是 compose、judge、edit、check，没有 selfcheck（和以前一样）", out["off"] == ["compose", "judge", "edit", "check"], str(out["off"]))
    check("main（--from-step compose）：开关开着，compose 之后是 selfcheck，再 judge、edit、check", out["on"] == ["compose", "selfcheck", "judge", "edit", "check"], str(out["on"]))
    set_features(selfcheck=False)
    sys.argv = ["understand.py", DAY, "--mode", "noon", "--only-step", "selfcheck"]
    try:
        U.main()
        ok = False
    except SystemExit as e:
        ok = bool(e.code) and "selfcheck 开关关着" in str(e.code)
    check("main：开关关着时 --only-step selfcheck 报错退出，说明怎么临时打开", ok)
    U.FUNCS, sys.argv, U.core.need_disk = old
    set_features()


def t_judge_flow():
    """judge 打开 + 自查打开：研判材料里有自查的一行；自查关着：研判材料和以前一字不差。"""
    set_features(selfcheck=True, judge=True)
    run = new_run()
    doc = build_doc(run)
    captured = {}
    old_prep = J.prepare

    def spy(day, mode, cutoff, comp, ledger, out_dir=None, say=None):
        captured["comp"] = comp
        return {"packs": [], "skipped": [], "stats": {}, "items": {}}
    J.prepare = spy
    try:
        with_llm(FakeLLM(), lambda: U.step_judge(run))
        with_sc = captured["comp"]
        set_features(selfcheck=False, judge=True)
        with_llm(FakeLLM(), lambda: U.step_judge(run))
        without = captured["comp"]
    finally:
        J.prepare = old_prep
        set_features()
    check("judge：自查开着时拿到带 selfcheck 的待办；关着时拿到的就是成稿原件（一个字没动）", "selfcheck" in with_sc["todos"][1] and without == COMP and all("selfcheck" not in t for t in without["todos"]))


if __name__ == "__main__":
    for fn in (t_switch, t_config, t_llm_tools, t_collect, t_where, t_data_tables, t_credential_precedent, t_norm, t_views, t_downstream, t_step, t_degrade, t_main, t_judge_flow):
        print(f"--- {fn.__name__}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 没有抛异常", False, f"{type(e).__name__}: {e}")
    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败")
        sys.exit(1)
    print("全部通过")
