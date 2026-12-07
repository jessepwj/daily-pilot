"""llm：理解骨架调模型的唯一入口。哪一步用哪个后端、模型、强度、给不给工具，都在 llm_config.json 里按步骤配。

  from skel import llm
  res = llm.run("block", prompt, cwd=工作目录)                       # 按配置
  res = llm.run("verify", prompt, cwd=工作目录, add_dirs=[原料根目录])   # 要回原文的步骤（配置里 tools 不为空）
  res = llm.run("block", prompt, model="haiku", tools=[])            # model、tools 可以临时覆盖配置
  res = llm.run("photos", prompt, cwd=工作目录, images=[("第1张", "/path/a.jpg"), ("第2张", "/path/b.jpg")])   # 带图：每张前面放一段说明文字

返回（所有后端一个样）：{ok, result, error, seconds, cost, input_tokens, output_tokens, cache_read, cache_create,
thinking_tokens, turns, backend, model, effort}。重试、JSON 解析、落盘都不在这里（在 understand.py），这里只管「发一次、收一次」。

后端：
- claude：`claude -p`，已实现。固定开销从约 3 万 token 压到几百：cwd 用工作目录（没有项目 CLAUDE.md）、--setting-sources project（不加载
  ~/.claude/settings.json 里的 hooks、插件、权限）、--strict-mcp-config、--disable-slash-commands、--system-prompt 换掉默认系统提示、
  不给工具时 --tools ""、--no-session-persistence。认证和模型映射在 ~/.claude/settings.json 的 env 块里（不是钥匙串），
  --setting-sources project 会把它丢掉，所以像微信线（scripts/wechat_line/llm.py）一样，只读那个 env 块里的 ANTHROPIC_*、CLAUDE_CODE_SUBAGENT*
  放进子进程环境变量（不上命令行、不打印）；其余环境变量清干净（和 launchd 一致，桌面版带来的 CLAUDE_*、ANTHROPIC_* 会让嵌套的 claude 报 Not logged in）。
  只读 settings.json，不改它。
- codex：`codex exec`（GPT-6），2026-10-17 接好了命令拼装（codex_cmd）和调用（_run_codex），**还没真调用过**，配置里也没切过去。以后拿同一套提示词比两边质量，过关的步骤在配置里切过去。
- file：「方式 B：心跳会话」（2026-10-17 加）。不调任何命令行模型：把这一步要喂给模型的材料和提示词写成「请求文件」，等开着的会话（Claude Code 之类，没有 `-p` 的 AI 工具也行）
  自己读请求、写「回答文件」（或开子智能体写），脚本下次再跑到同一步就读回答接着做。流程、核对、产出跟方式 A（命令行）完全一样，只是「谁来回答模型那一步」换了。详见下面「方式 B」。

方式 B（file 后端）
  - 打开：环境变量 SKEL_LLM_BACKEND=file（也可以是 claude / codex）**覆盖配置里所有步骤的后端**。只在 run() 里覆盖，step_cfg() 的返回不变：understand.py 的块缓存键、
    photos.py 的看图缓存键里有 sc["backend"]，保持用配置里的值（claude），这样方式 B 写出来的块笔记、看图结果，命令行兜底时还能沿用缓存。run() 返回里的 backend 写实际用的。
  - 键：一次请求的指纹 = sha256 前 16 位（跟 understand.py 的 hash_of 同一种做法）(步骤名, 系统提示, 提示词, tail, 每张图的说明文字+路径+文件大小)。材料没变键就不变，
    所以脚本停下又接着跑，会找到同一个请求、读到会话已经写好的回答；提示词变了（比如 JSON 解析失败后 understand.ask() 带着错误再问一次）键就变，另起一个请求。
    系统提示也进键：它是回答的输入之一（改了系统提示，旧回答不该沿用）。模型、强度、工具不进键（谁来答、用什么档不影响「这是不是同一个请求」）。
  - 目录：环境变量 SKEL_AGENT_DIR，没有就 `<cwd>/_agent`（understand.py、photos.py 调 llm.run 时 cwd 就是当天理解目录 理解/<日期>/）。
  - 文件：`<步骤>-<键>.request.md`（请求）、`<步骤>-<键>.response.md`（回答）。回答存在且去掉空白后非空 → 当作模型回复，返回 ok（cost、token 都是 0）。
    不存在 → 写请求（已经有就不重写）、记进本进程的「等回答清单」（pending_requests()），然后抛 AgentPending。
  - AgentPending 故意继承 BaseException，不是 Exception：understand.py、photos.py 里有很多 `except Exception` 是「失败了就降级/退回旧格式/只算这一批没看成」，
    等模型不是失败，不能被它们吞掉。ThreadPoolExecutor 的 worker 会把 BaseException 存进 future，`f.result()` 时在主线程原样重新抛出；`with ThreadPoolExecutor` 退出时会等
    其余任务做完（不取消排队的），所以同一步的多块、多批会都写出请求再停（用 ex.map 的地方要注意：它出错时会取消还没开始的，所以 photos.py 改成了先 submit 再逐个取结果）。
  - 同一份材料在同一个进程里第二次请求（photos.py 一批的回答解析失败，同样的提示词和图再问第二次——方式 A 里这是重新抽一次样）：另起 `<键>-r2`，
    请求文件里写明「上一次的回答没能用，请重答」；否则会反复读到同一份坏回答。第 3 次起 `-r3`……（进程内计数，resume 是新进程，从头数，所以按同样的顺序又走到 -r2。）
  - 兜底：环境变量 SKEL_AGENT_FALLBACK=claude（或 codex）时，没有回答就不抛，改用这个后端调一次（14:47 的自动重跑用：会话答了的直接用，没答的命令行补），
    调成功的结果也写进回答文件（下次从更早的一步重放时不用再花钱）。
"""
import base64
import getpass
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time

import portable
import prconfig

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_config.json")
SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))        # 仓库里的 scripts 目录（bash_allow 里的 {scripts}）


def vault_dir():
    """知识库根目录：配置里的 paths.vault（没配 = ""）。full 步骤要在它里面起；没配知识库就没有 full 这回事。"""
    try:
        return os.path.realpath(prconfig.path("paths.vault")) if prconfig.path("paths.vault") else ""
    except Exception:  # noqa: BLE001
        return ""


def is_full(sc):
    """这一步要不要按 full 跑：步骤配置里 "full": true、给了工具、配了知识库目录、并且开了 features.full_agent
    （缺省关：full 是 bypassPermissions，材料里有别人发来的聊天和屏幕文字，夹带的指令可能被照做；没开就照普通的只读工具跑）。"""
    v = vault_dir()
    return bool(sc.get("full") and sc.get("tools") and v and os.path.isdir(v) and prconfig.get("features.full_agent", False))


# full 步骤（配置里 "full": true）：工作目录换成知识库、全部工具、不用逐个批准，带着知识库的规矩自己去查；只改「能做什么」，答案照旧只写在回复里。
FULL_NOTE = ("\n\n这一步你有全部工具，工作目录是知识库（规矩见 AGENTS.md）。材料里说不清的人、事、以前的来龙去脉，自己去查：知识库页面（rg -l 找页、按行读）、"
             "data/people/registry.jsonl 人物名册、data/todos/todos.jsonl 待办账本、`python3 {scripts}/skel/query.py --person 人名|--q 关键词`、"
             "`python3 {scripts}/skel/kbindex.py search 关键词`，以及材料里给的原料路径。查到的写清出处，查不到照旧写不确定。"
             "答案只写在最后的回复里，格式照用户消息的要求。知识库、data/ 和整理目录里的文件由整理脚本统一写：这一步不要改它们、不要 git 提交、不要对外发消息；临时文件放 /tmp。")
RESULT_KEYS = ("ok", "result", "error", "seconds", "cost", "input_tokens", "output_tokens", "cache_read", "cache_create", "thinking_tokens", "turns")
AGENT_DIR_ENV, AGENT_FALLBACK_ENV, BACKEND_ENV = "SKEL_AGENT_DIR", "SKEL_AGENT_FALLBACK", "SKEL_LLM_BACKEND"


class AgentPending(BaseException):
    """方式 B（file 后端）：这一步在等心跳会话写回答，请求文件已经写好了。**故意继承 BaseException，不是 Exception**：
    understand.py、photos.py 里很多 `except Exception` 是「失败了就降级 / 退回旧格式 / 这一批算没看成」，等模型不是失败，不能被它们吞掉，要一路传到 understand.py 的 main，
    由它写 pending.json、退出码 4 停下。ThreadPoolExecutor 的 worker 会把它存进 future，`f.result()` 时在主线程重新抛出。
    属性：step（步骤名）、key（请求的指纹，同一份材料第二次请求带 -r2 后缀）、request_path（请求文件的绝对路径）。"""

    def __init__(self, step, key, request_path):
        super().__init__(f"等心跳会话回答：{step} {key} → {request_path}")
        self.step, self.key, self.request_path = step, key, request_path




def load_config():
    """配置文件：环境变量 SKEL_LLM_CONFIG 给了就用它（对照试验、隔离拷贝里试新分档用，不动正式配置），不给就是 skel/llm_config.json。
    backends.<名>.bin 留空或写 "{名}"（如 "{claude}"）时，读取时就地换成 prconfig.tool(名)（命令行程序的路径统一在 prconfig 里配）；写了具体路径的照用。"""
    with open(os.environ.get("SKEL_LLM_CONFIG") or CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    for name, b in (cfg.get("backends") or {}).items():
        if isinstance(b, dict) and name in prconfig.TOOL_KEYS and b.get("bin") in (None, "", "{" + name + "}"):
            b["bin"] = prconfig.tool(name)
    if isinstance(cfg.get("system"), str):
        cfg["system"] = prconfig.fill_owner(cfg["system"])        # {owner_name}：读出来就填，缓存键和所有用处拿到的都是填好的
    return cfg


def step_cfg(step, cfg=None):
    """某一步的配置：default 打底，步骤里写的覆盖。"""
    cfg = cfg or load_config()
    return {**cfg["default"], **cfg.get("steps", {}).get(step, {})}


def system_prompt(cfg=None):
    return (cfg or load_config())["system"]


# 共用开头搬进系统提示（2026-10-20 加，只影响 claude 后端怎么发，不改提示词一个字）：
# 一次整理里各步的提示词都以同一段开头（common.md：规矩、人物卡、作息、先验；cross 起还接着本人补充的事实、学到的规矩），
# 以前整段放在用户消息里，每次调用都按「写缓存」全价付；claude -p 只给系统提示做跨调用的缓存（10-20 实测第二次调用读缓存 3943 token），
# 所以把登记过的共用开头挪进 --system-prompt，后面的调用（17 个块、综合判断等）就按读缓存的一成价付这一段。
# 模型看到的还是同样的字（系统提示 = 原系统提示 + 空行 + 共用开头，用户消息 = 剩下的），缓存键、心跳会话和 codex 后端都不变。
SHARED_PREFIXES = []
SHARED_MIN = 2000       # 太短的开头不值得（sonnet 系统提示至少要 1024 token 才进缓存）


def set_shared_prefixes(prefixes):
    """登记这次运行里各步提示词共用的开头（understand.py 开跑时登记）；发的时候挑提示词开头能对上的最长那段。"""
    SHARED_PREFIXES[:] = sorted({p for p in prefixes if p and len(p) >= SHARED_MIN}, key=len, reverse=True)


def split_shared(prompt):
    """(共用开头, 剩下的)；没有能对上的就是 ("", prompt)。"""
    for p in SHARED_PREFIXES:
        if prompt.startswith(p):
            return p, prompt[len(p):].lstrip("\n")
    return "", prompt


def child_path_with_node():
    """子进程的 PATH：tools.path_dirs（去掉 npm-global/bin），再接上 node 所在的目录。claude、codex 的命令行有的是 node 脚本，子进程里要找得到 node——
    node 装在哪都行（brew、nvm、官方安装包）：取当前进程 PATH 里找得到的那个（定时任务的 PATH 是 rizhi.py 装任务时按这台机器带上的，里面有 node 所在目录）。"""
    dirs = [d for d in prconfig.child_path(skip=("~/.local/npm-global/bin",)).split(os.pathsep) if d]
    node = shutil.which("node")
    if node and os.path.dirname(node) not in dirs and os.path.dirname(node) != os.path.expanduser("~/.local/npm-global/bin"):
        dirs.append(os.path.dirname(node))
    return os.pathsep.join(dirs)


def clean_env():
    """子进程环境：HOME、USER、PATH、LANG，加 ~/.claude/settings.json 的 env 块里的 ANTHROPIC_*、CLAUDE_CODE_SUBAGENT*（认证在那里）。"""
    home = os.path.expanduser("~")
    user = os.environ.get("USER") or getpass.getuser()
    env = {"HOME": home, "USER": user, "LOGNAME": user, "LANG": prconfig.get("locale.lang"),
           "PATH": child_path_with_node()}
    if portable.IS_WINDOWS:             # Windows 上少了系统变量，claude（node）找不到用户目录和登录信息，python 子进程直接起不来；系统 PATH 也要带上（cmd、System32）
        env.update(portable.win_system_env())
        env["PATH"] = os.pathsep.join(p for p in (os.environ.get("PATH", ""), env["PATH"]) if p)
    try:
        for k, v in (json.load(open(os.path.join(home, ".claude", "settings.json"), encoding="utf-8")).get("env") or {}).items():
            if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_SUBAGENT")):
                env[k] = str(v)
    except (OSError, ValueError):
        pass
    return env


def tool_specs(sc):
    """(--tools 用的工具名列表, --allowedTools 用的授权列表)。
    工具里有 Bash 的步骤（2026-10-20 selfcheck 加）必须同时配 bash_allow（只许跑的命令前缀列表，前缀里的 {scripts} 换成 scripts 目录的绝对路径）：
    授权写成 Bash(前缀:*)，其余命令在 -p 下没人批准就被拒，等于只读。没配 bash_allow 就不给 Bash（宁可少给）。没有 Bash 的步骤两个列表都等于 sc["tools"]，和以前一样。"""
    base, allowed = [], []
    for t in sc.get("tools") or []:
        if t == "Bash":
            pre = [str(p).replace("{scripts}", portable.bash_path(SCRIPTS)) for p in sc.get("bash_allow") or [] if str(p).strip()]
            if pre:
                base.append("Bash")
                allowed += [f"Bash({p}:*)" for p in pre]
        else:
            base.append(t)
            allowed.append(t)
    return base, allowed


def bash_env(sc):
    """给带 Bash 的步骤：把 SKEL_*、QUERY_*、PHONE_ID 环境变量带进子进程，模型跑的 query.py 才和脚本看同一份数据（隔离拷贝里跑时 SKEL_TL_ROOT 指向拷贝）。别的步骤返回空字典。"""
    if "Bash" not in (sc.get("tools") or []) and not is_full(sc):
        return {}
    return {k: v for k, v in os.environ.items() if k.startswith(("SKEL_", "QUERY_")) or k == "PHONE_ID"}


def run(step, prompt, model=None, tools=None, cwd=None, add_dirs=None, images=None, tail="", effort=None):
    """发一次、收一次。model、effort、tools 不给就用配置里这一步的（effort 覆盖给按块大小换档、对照试验用）。tools 是工具名列表，空列表或 None 表示不给工具。
    images = [(说明文字, 图片路径), …]：给了就把提示词、（每张前的说明文字 + 图片）、tail 依次放进同一条用户消息（后端 claude 走 stream-json 输入，
    因为 `--tools ""` 读不了文件；图片是 base64 内嵌）。返回里多一个 images（张数）。
    环境变量 SKEL_LLM_BACKEND（claude|codex|file）覆盖配置里的后端（方式 B，见文件开头）：只在这里覆盖，step_cfg() 的返回不变；返回里的 backend 写实际用的。
    file 后端没有回答时抛 AgentPending（BaseException，不是失败，下面的 except Exception 接不住它，要一路传到 understand.py 的 main）。"""
    cfg = load_config()
    sc = step_cfg(step, cfg)
    if model:
        sc["model"] = model
    if effort:
        sc["effort"] = effort
    if tools is not None:
        sc["tools"] = list(tools)
    backend = os.environ.get("SKEL_LLM_BACKEND") or sc["backend"]
    t0 = time.time()
    fn = {"claude": _run_claude, "codex": _run_codex, "file": lambda *a, **kw: _run_file(*a, step=step, **kw)}.get(backend)
    if fn is None:
        res = {"ok": False, "error": f"没有这个后端：{backend}" + ("（来自环境变量 SKEL_LLM_BACKEND，可用 claude|codex|file）" if os.environ.get("SKEL_LLM_BACKEND") else "")}
    else:
        try:
            res = fn(prompt, sc, cfg, cwd, add_dirs or [], images=images or [], tail=tail)
        except NotImplementedError as e:
            res = {"ok": False, "error": f"后端 {backend} 还没实现：{e}"}
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    out = {"ok": False, "result": "", "error": "", "seconds": round(time.time() - t0, 1), "cost": 0, "input_tokens": 0, "output_tokens": 0,
           "cache_read": 0, "cache_create": 0, "thinking_tokens": 0, "turns": None}
    out.update(res)
    out.update(backend=res.get("backend") or backend, model=sc["model"], effort=sc.get("effort"), images=len(images or []))      # file 后端兜底时 res 里带实际用的后端
    return out


def stream_message(prompt, images, tail=""):
    """带图的用户消息（stream-json 输入的一行）：提示词 → 每张（说明文字、base64 图片）→ tail。"""
    content = [{"type": "text", "text": prompt}]
    for label, path in images:
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
        ext = os.path.splitext(path)[1].lower()
        media = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/jpeg")
        content += [{"type": "text", "text": label}, {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}]
    if tail:
        content.append({"type": "text", "text": tail})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}, ensure_ascii=False)


def _run_claude(prompt, sc, cfg, cwd, add_dirs, images=(), tail=""):
    shared, prompt = split_shared(prompt)
    system = cfg["system"] + ("\n\n" + shared if shared else "")
    full = is_full(sc)
    if full:        # 在知识库里起：加载知识库的 CLAUDE.md/AGENTS.md 和项目设置，保留 Claude Code 自带的系统提示词（追加整理的那句），全部工具、不用批准
        cmd = [cfg["backends"]["claude"]["bin"], "-p", "--output-format", "json", "--model", sc["model"], "--setting-sources", "project",
               "--strict-mcp-config", "--append-system-prompt", system + FULL_NOTE.replace("{scripts}", SCRIPTS), "--no-session-persistence",
               "--max-budget-usd", str(sc.get("budget_usd", 4)), "--permission-mode", "bypassPermissions"]
        vault = vault_dir()
        dirs = list(dict.fromkeys(d for d in [cwd, *(add_dirs or [])] if d and not os.path.realpath(d).startswith(vault + os.sep)))
        if dirs:
            cmd += ["--add-dir", *dirs]
        cwd = vault
    else:
        cmd = [cfg["backends"]["claude"]["bin"], "-p", "--output-format", "json", "--model", sc["model"], "--setting-sources", "project",
               "--strict-mcp-config", "--disable-slash-commands", "--system-prompt", system, "--no-session-persistence",
               "--max-budget-usd", str(sc.get("budget_usd", 4))]
    if images:      # 带图：输入、输出都要 stream-json（输出要 --verbose），最后一行 type=result 和普通 json 输出是同一份
        cmd[cmd.index("--output-format"):cmd.index("--output-format") + 2] = ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    if sc.get("effort"):
        cmd += ["--effort", sc["effort"]]
    base_tools, allowed_tools = tool_specs(sc) if sc["tools"] and not full else ([], [])
    if full:
        pass
    elif base_tools:
        cmd += ["--tools", ",".join(base_tools), "--allowedTools", ",".join(allowed_tools)]
        if add_dirs:
            cmd += ["--add-dir", *add_dirs]
    else:
        cmd += ["--tools", ""]
    env = dict(clean_env(), **bash_env(sc))
    res = {}
    stdin = (stream_message(prompt, images, tail) + "\n") if images else prompt
    try:
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=cwd, env=env, timeout=sc["timeout"])
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"超时 {sc['timeout']} 秒"}
    if images:
        j = {}
        for ln in p.stdout.splitlines():
            if ln.startswith("{"):
                try:
                    x = json.loads(ln)
                except ValueError:
                    continue
                if x.get("type") == "result":
                    j = x
    else:
        j = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
    u = j.get("usage") or {}
    res.update(result=j.get("result") or "", cost=j.get("total_cost_usd") or 0, turns=j.get("num_turns"), input_tokens=u.get("input_tokens", 0),
               output_tokens=u.get("output_tokens", 0), cache_read=u.get("cache_read_input_tokens", 0), cache_create=u.get("cache_creation_input_tokens", 0),
               thinking_tokens=(u.get("output_tokens_details") or {}).get("thinking_tokens", 0))
    if not j:
        res["error"] = f"没有 JSON 输出：rc={p.returncode} stderr={p.stderr[-300:]!r} stdout={p.stdout[-200:]!r}"
    elif j.get("is_error") or not res["result"].strip():
        res["error"] = f"is_error={j.get('is_error')} {j.get('subtype')} {res['result'][:200]!r}"
    else:
        res["ok"] = True
    return res


def codex_cmd(sc, cfg, cwd, out_path, images=()):
    """`codex exec` 的命令行（列表，不含提示词：提示词走 stdin）。单独成函数是为了不真调用 codex 也能测拼装。2026-10-17 用 `codex exec --help`（codex-cli 0.160.0）逐个确认过参数都在：

      codex exec - -m <模型> -c model_reasoning_effort="<强度>" --ephemeral --skip-git-repo-check --ignore-user-config -s read-only [-C <工作目录>] -o <临时文件> [-i <图片>]…

      -m                         模型，如 gpt-6-luna / gpt-6.1-sol（help：`-m, --model <MODEL>`）
      -c model_reasoning_effort  推理强度（help：`-c, --config <key=value>`，值按 TOML 解析，所以字符串带引号）
      -s read-only               沙箱只读（help：`-s, --sandbox <SANDBOX_MODE>`，可选 read-only | workspace-write | danger-full-access）。只读沙箱里 codex 可以读整个文件系统、不能写，
                                 所以要回原文的步骤（cross、verify）不需要 --add-dirs；`--add-dir` 给的是「可写」目录，**不要用**，只读的目录写进提示词里让它自己去读
      -C                         工作根目录（help：`-C, --cd <DIR>`）；cwd 没给就不加
      -o                         最后一条消息写进这个文件（help：`-o, --output-last-message <FILE>`），拿它当 result，不去解析 stdout
      --skip-git-repo-check      不在 git 仓库里也跑（工作目录是理解目录，不是仓库）
      --ephemeral                不把会话落盘
      --ignore-user-config       不读 $CODEX_HOME/config.toml（认证仍用 CODEX_HOME），免得用户配置里的 MCP、记忆之类带进固定开销
      -i                         图片（help：`-i, --image <FILE>...`，**可变个数**的选项，所以每张前面各写一个 -i，并且放在最后：`-` 在它前面，不会被当成又一个图片文件）
      -                          提示词从 stdin 读（help：PROMPT 不给或给 `-` 就读 stdin）

    没有用的：--json（要从事件流里取 token 用量；拿不到就填 0，等真要比成本再接）、--add-dir（可写）、--output-schema（各步的格式要求都写在提示词里）。"""
    cmd = [cfg["backends"]["codex"]["bin"], "exec", "-", "-m", sc["model"]]
    if sc.get("effort"):
        cmd += ["-c", f'model_reasoning_effort="{sc["effort"]}"']
    cmd += ["--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "-s", "read-only"]
    if cwd:
        cmd += ["-C", cwd]
    cmd += ["-o", out_path]
    for _label, path in images:
        cmd += ["-i", os.path.abspath(path)]
    return cmd


def codex_prompt(prompt, sc, cfg, add_dirs, images=(), tail=""):
    """codex 没有 --system-prompt，也没有按位置穿插图片的输入：系统提示放最前面，图片说明按顺序列在提示词后面（图片本身用 -i 按同样的顺序附上），再放 tail。
    不给工具的步骤明说「不要读文件、不要执行命令」；给工具的步骤（cross、verify）写明可以读哪些目录（只读沙箱里读得到）。"""
    parts = ["【系统要求】" + cfg["system"]]
    if sc.get("tools"):
        parts.append("【工具】你可以用 shell 只读地查文件（cat、grep、find 之类），不要修改任何文件。" + (f"要查的原文在这些目录里：{'、'.join(add_dirs)}" if add_dirs else ""))
    else:
        parts.append("【工具】这是纯文本回答：不要读文件、不要执行任何命令、不要修改任何文件，只按下面的材料回答。")
    parts.append("【输出】你的最后一条消息就是回答本身，不要加前言和解释；要求 JSON 的只回一个 JSON 对象，不要代码块。")
    parts.append(prompt)
    if images:
        parts.append("【附图】下面 %d 张图片已按顺序作为附件给你，每张的说明：\n" % len(images) + "\n".join(f"{k}. {label}" for k, (label, _p) in enumerate(images, 1)))
    if tail:
        parts.append(tail)
    return "\n\n".join(parts)


def codex_env():
    """codex 子进程的环境：clean_env() 去掉 Claude 的认证项（ANTHROPIC_*、CLAUDE_CODE_*），有 CODEX_HOME 就带上（ChatGPT 登录在那里）。"""
    env = {k: v for k, v in clean_env().items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_"))}
    if os.environ.get("CODEX_HOME"):
        env["CODEX_HOME"] = os.environ["CODEX_HOME"]
    return env


def _run_codex(prompt, sc, cfg, cwd, add_dirs, images=(), tail=""):
    """codex exec 后端（GPT-6）：命令拼装见 codex_cmd。提示词走 stdin，用 -o 临时文件取最后一条消息当 result；token 用量、费用拿不到（没用 --json），填 0。
    认证用 CODEX_HOME 里的 ChatGPT 登录；命令行要 0.158.0 以上才认 GPT-6、0.160.0 以上才认 GPT-6.1（见 codex-collab skill）。
    **2026-10-17 只写好、只测了命令拼装，没有真调用过**（花钱，也不是那天的目标）；配置里也没切过来。真要切某一步之前，先拿一个小请求手动试一次。
    codex 的模型名和 claude 不一样：配置里这一步要写成 {"backend": "codex", "model": "gpt-6-luna", "effort": "high"}；SKEL_AGENT_FALLBACK=codex 时用的也是这一步配置里的模型。"""
    fd, out_path = tempfile.mkstemp(prefix="codex_last_", suffix=".txt")
    os.close(fd)
    try:
        cmd = codex_cmd(sc, cfg, cwd, out_path, images)
        stdin = codex_prompt(prompt, sc, cfg, add_dirs, images, tail)
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=cwd, env=codex_env(), timeout=sc["timeout"])
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"超时 {sc['timeout']} 秒"}
        try:
            with open(out_path, encoding="utf-8", errors="replace") as f:
                result = f.read().strip()
        except OSError:
            result = ""
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass
    res = {"result": result}
    if p.returncode != 0 or not result:
        res["error"] = f"codex 没给出结果：rc={p.returncode} stderr={p.stderr[-300:]!r} 最后一条消息={result[:200]!r}"
    else:
        res["ok"] = True
    return res


# ---------------------------------------------------------------- 方式 B：file 后端（心跳会话回答）
_STATE_LOCK = threading.Lock()
_WANTED = {}       # (步骤, 键) -> 请求信息：本进程里「要了但还没有回答」的请求；understand.py 停下时据此写 pending.json（比扫目录准：目录里可能有以前留下的、已经不需要的请求）
_CALLS = {}        # (步骤, 基础键) -> 本进程请求过几次；第 2 次起键带 -r2、-r3（见文件开头）


def hash_of(*parts):
    """和 understand.py 的 hash_of 同一种做法：每段转字符串，后面加一个 \\x00，sha256 取前 16 位。"""
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def agent_key(step, prompt, images=(), tail="", system=""):
    """一次请求的指纹：步骤名、系统提示、提示词、tail、每张图的（说明文字、路径、文件大小）。图片文件不在就记大小 -1（不报错，请求照样写，由回答的人去看）。"""
    parts = [step, system, prompt, tail, len(images)]
    for label, path in images:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        parts += [label, path, size]
    return hash_of(*parts)


def agent_dir(cwd=None):
    """请求、回答文件放哪：环境变量 SKEL_AGENT_DIR，没有就 <cwd>/_agent（cwd 没给用当前目录）。"""
    return os.path.abspath(os.environ.get(AGENT_DIR_ENV) or os.path.join(cwd or os.getcwd(), "_agent"))


def agent_paths(step, key, cwd=None):
    """(请求文件, 回答文件) 的绝对路径。"""
    base = os.path.join(agent_dir(cwd), f"{step}-{key}")
    return base + ".request.md", base + ".response.md"


def read_response(path):
    """回答文件的内容（去掉首尾空白）；不在、读不了、去掉空白后是空的，返回空串（都算没回答）。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write_atomic(path, text):
    """先写临时文件再改名：回答的人（或脚本）不会读到写了一半的文件。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def pending_requests():
    """本进程里要了但没有回答的请求（AgentPending 抛出过的），按（步骤, 键）排序。每项 {step, key, request, response, model, effort, tools, add_dirs, images, prompt_chars, attempt}。"""
    with _STATE_LOCK:
        return [dict(v) for _k, v in sorted(_WANTED.items())]


def reset_agent_state():
    """清空本进程的等回答清单和请求计数（测试用；正式跑每个进程只走一遍，不用清）。"""
    with _STATE_LOCK:
        _WANTED.clear()
        _CALLS.clear()


def request_text(step, key, prompt, sc, cfg, cwd, add_dirs, images, tail, response_path, attempt=1, previous=None):
    """请求文件的全文：开头一段说明（这是哪一步、建议的模型和强度、要不要读文件、有几张图、交付要求），然后系统提示、用户消息、图片（按顺序）、tail。"""
    tools = list(sc.get("tools") or [])
    model_txt = f"{sc.get('model')}" + (f"，推理强度 {sc['effort']}" if sc.get("effort") else "")
    lines = [f"# 请求：{step}（{key}）", "",
             "这是个人记录整理（理解骨架）里要交给模型的一步。方式 A 是脚本用 `claude -p` 回答；现在是方式 B：请你（或你派出去的子智能体）来回答，写进下面指定的回答文件，脚本接着往下跑。", "",
             f"- 步骤：{step}",
             f"- 原本配置的模型和强度：{model_txt}。派子智能体时模型和推理强度都按这一档设（例如 haiku / sonnet / opus；用别的工具就选相当的一档），不要用明显弱的。",
             (f"- 工具：可以读文件（原本给的工具：{'、'.join(tools)}），材料里写的路径都是绝对路径，需要回原文核对时去打开。"
              + (f"可以读这些目录：{'、'.join(dict.fromkeys(([cwd] if cwd else []) + list(add_dirs)))}。" if (add_dirs or cwd) else "")) if tools else "- 工具：不需要读文件，只按下面的材料回答。",   # 工作目录也列上：隔离目录跑时材料指向的 00_画面.md 等在这里，不在原料根目录下
             (f"- 图片：{len(images)} 张，在下面「图片」一节，每张有说明文字和绝对路径，**用读图工具逐张打开看**，不要凭文件名猜。" if images else "- 图片：没有。"),
             f"- 提示词约 {len(prompt) + len(tail)} 字" + (f"；脚本的工作目录是 {cwd}（相对路径从这里起）" if cwd else "")]
    if attempt > 1:
        lines += ["", f"**这是同一份材料的第 {attempt} 次请求**：上一次的回答（{previous}）脚本没能用（格式不对，或者缺了要求的内容），请重新认真回答，严格按材料里要求的格式。"]
    lines += ["", "## 交付要求", "",
              f"把回答本身写进这个文件：`{response_path}`",
              "- 只写回答，不要解释、不要前言后记、不要说明你做了什么。",
              "- 材料里要求 JSON 的，只写一个 JSON 对象，不要代码块。",
              "- 下面「系统提示」里写着「不要尝试写文件」，那是方式 A（脚本落盘）；方式 B 里这是例外：回答要写进上面这个文件。",
              "- 先写到 `.tmp` 再改名成上面的文件名更稳，免得脚本读到一半；文件非空才算答了。",
              "- 交之前自查：回答里加了引号的原话，用脚本（grep 之类）回材料逐条搜，搜不到的改成材料里的真原话或去掉引号（子智能体常把自己的概括加上引号当成原话）；不写「…」；验证码、密钥、密码、身份证号、银行卡号不写（手机号、邮箱可以写）。",
              "- 要临时文件（拼 JSON 的脚本之类）放 /tmp，别放整理目录。派给子智能体的，让它交时说清查了什么、哪里拿不准；它说拿不准的，你看一眼原材料再交。",
              "", "===== 系统提示 =====", cfg["system"], "", "===== 用户消息 =====", prompt]
    if images:
        lines += ["", "===== 图片（按顺序；每张前面的说明文字就是下面这一行，图片是后面的文件）====="]
        for k, (label, path) in enumerate(images, 1):
            lines += [f"{k}. {label}", f"   文件：{os.path.abspath(path)}"]
    if tail:
        lines += ["", "===== 末尾补充 =====", tail]
    return "\n".join(lines) + "\n"


def _run_file(prompt, sc, cfg, cwd, add_dirs, images=(), tail="", step=""):
    """方式 B 的「后端」：有回答就当模型回复返回；没有就写请求、抛 AgentPending（或按 SKEL_AGENT_FALLBACK 改用命令行后端调一次）。"""
    base = agent_key(step, prompt, images, tail, cfg.get("system", ""))
    with _STATE_LOCK:
        n = _CALLS[(step, base)] = _CALLS.get((step, base), 0) + 1
    key = base if n == 1 else f"{base}-r{n}"
    req, resp = agent_paths(step, key, cwd)
    text = read_response(resp)
    if text:
        return {"ok": True, "result": text}
    fb = os.environ.get(AGENT_FALLBACK_ENV)
    if fb:         # 14:47 的兜底：会话没答的，用命令行补
        fn = {"claude": _run_claude, "codex": _run_codex}.get(fb)
        if fn is None:
            raise ValueError(f"环境变量 {AGENT_FALLBACK_ENV}={fb!r} 不认识，可用 claude|codex")
        res = dict(fn(prompt, sc, cfg, cwd, add_dirs, images=images, tail=tail), backend=fb)
        if res.get("ok") and (res.get("result") or "").strip():
            try:
                _write_atomic(resp, res["result"])      # 存起来：这次又停下、下次从更早的一步重放时，不用再花一遍钱
            except OSError:
                pass
        return res
    if not os.path.exists(req):
        previous = agent_paths(step, base if n == 2 else f"{base}-r{n - 1}", cwd)[1] if n > 1 else None
        _write_atomic(req, request_text(step, key, prompt, sc, cfg, cwd, add_dirs, images, tail, resp, attempt=n, previous=previous))
    info = {"step": step, "key": key, "request": req, "response": resp, "model": sc.get("model"), "effort": sc.get("effort"), "tools": list(sc.get("tools") or []),
            "add_dirs": list(add_dirs or []), "images": len(images), "prompt_chars": len(prompt) + len(tail), "attempt": n}
    with _STATE_LOCK:
        _WANTED[(step, key)] = info
    raise AgentPending(step, key, req)
