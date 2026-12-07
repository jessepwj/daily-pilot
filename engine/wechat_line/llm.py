# -*- coding: utf-8 -*-
"""微信线 · 起 Claude 命令行做一步理解（claude -p）。

- 环境清干净（只给 HOME/USER/PATH/LANG）：本会话里从桌面版继承的 CLAUDE_CODE_*、ANTHROPIC_BASE_URL 会让嵌套的 claude 报 Not logged in；
  launchd 环境本来就干净，这里让手动跑和 launchd 跑走同一条路径。
- 不给工具、不留会话、不加载用户和项目的 CLAUDE.md（--setting-sources project + 空目录 cwd），系统提示词自己给。
"""
import getpass
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

# prconfig（集中配置）在 <仓库>/scripts（作者的知识库里在 <知识库>/phone-lab/scripts），放在 sys.path 末尾（同名模块以本线自己的为先）
_ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(next((p for p in (_ROOT / "scripts", _ROOT.parent / "phone-lab" / "scripts") if (p / "prconfig.py").is_file()), _ROOT / "scripts")))
import prconfig  # noqa: E402

CLAUDE = prconfig.tool("claude")
CWD = os.path.join(tempfile.gettempdir(), "wxl-run")
# Windows 上起 claude（node 脚本）需要的系统变量；干净环境里不带它们会找不到系统目录
_WIN_KEEP = ("SystemRoot", "SYSTEMDRIVE", "USERPROFILE", "USERNAME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "COMSPEC", "PATHEXT",
             "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "HOMEDRIVE", "HOMEPATH")


def clean_env():
    """认证和模型映射在 ~/.claude/settings.json 的 env 块里（不是钥匙串），--setting-sources project 会把它丢掉，
    所以把那个 env 块原样放进子进程环境（不进命令行、不打印）。"""
    home = os.path.expanduser("~")
    user = os.environ.get("USER") or os.environ.get("USERNAME") or getpass.getuser()
    env = {"HOME": home, "USER": user, "LOGNAME": user,
           "PATH": prconfig.child_path(skip=("~/.local/npm-global/bin", "/opt/homebrew/bin", "/usr/local/bin")), "LANG": "en_US.UTF-8"}
    if os.name == "nt":
        env.update({k: os.environ[k] for k in _WIN_KEEP if k in os.environ})
        env["PATH"] = os.environ.get("PATH", "") + os.pathsep + env["PATH"]
    try:
        user_env = json.load(open(os.path.join(home, ".claude", "settings.json"), encoding="utf-8")).get("env", {})
        for k, v in user_env.items():
            if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_SUBAGENT")):
                env[k] = str(v)
    except (OSError, ValueError):
        pass
    return env


BACKEND = prconfig.get("llm.wechat_backend", "claude")   # 理解这一层的后端：claude（claude -p）；以后可加 codex（codex exec）。旧环境变量 WXL_LLM_BACKEND 由 prconfig 认


def ask(prompt: str, system: str, model="sonnet", timeout=420, retries=2, effort=None, deadline=None):
    """统一入口，调用方不用改。按 WXL_LLM_BACKEND 选后端；每个后端返回 {ok, text, usage, cost, secs, error, model}。
    model 用档位名（haiku=便宜档、sonnet=标准档），各后端自己映射到具体模型。
    deadline（epoch 秒，可空）：总时长上限。每次尝试的超时取 min(timeout, 剩余)，剩余不足 20 秒就不再起新的尝试，
    返回 {ok: False, deadline: True}——没有它，单次调用最坏 3×420 秒加重试间隔，叠上逐人两次尝试可达 40 多分钟。"""
    backend = _BACKENDS.get(BACKEND)
    if backend is None:
        return {"ok": False, "error": f"未知后端 {BACKEND}", "model": model}
    return backend(prompt, system, model, timeout, retries, effort, deadline)


MIN_LEFT = 20   # 离 deadline 不足这么多秒就不再起新的 claude 调用


def _ask_codex(prompt, system, model, timeout, retries, effort, deadline=None):
    # 预留：codex exec 后端。接入时在这里把档位名映射到 GPT-6 模型、把 system 拼进 prompt、解析输出，
    # 其余（逐人提示词、JSON 解析、缓存、降级）都不用动。先用 claude 跑稳当基准，再用同一套提示词对比质量。
    return {"ok": False, "error": "codex 后端还没接", "model": model}


def _ask_claude(prompt: str, system: str, model="sonnet", timeout=420, retries=2, effort=None, deadline=None):
    """claude -p 后端。prompt 走 stdin，不受命令行长度限制。"""
    os.makedirs(CWD, exist_ok=True)
    sysflag = ["--system-prompt", system]
    if os.name == "nt":   # Windows 上长提示词走命令行容易被 cmd/引号弄坏：按内容存成文件（同内容只写一次），用 --system-prompt-file
        sysfile = os.path.join(CWD, "system-" + hashlib.sha1(system.encode("utf-8")).hexdigest()[:12] + ".txt")
        if not os.path.exists(sysfile):
            tmpf = f"{sysfile}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmpf, "w", encoding="utf-8", newline="\n") as f:
                f.write(system)
            os.replace(tmpf, sysfile)
        sysflag = ["--system-prompt-file", sysfile]
    cmd = [CLAUDE, "-p", "--model", model, "--tools", "", "--no-session-persistence", "--disable-slash-commands",
           "--setting-sources", "project", "--strict-mcp-config", *sysflag, "--output-format", "json"]
    if effort:
        cmd += ["--effort", effort]
    err = ""
    for i in range(retries + 1):
        t = time.time()
        tmo = timeout
        if deadline:
            left = deadline - t
            if left < MIN_LEFT:
                return {"ok": False, "error": "deadline" + (f"（上次：{err}）" if err else ""), "deadline": True, "model": model}
            tmo = min(timeout, left)
        try:
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=tmo, cwd=CWD, env=clean_env())
            if p.returncode == 0:
                d = json.loads(p.stdout)
                if not d.get("is_error"):
                    return {"ok": True, "text": d.get("result", ""), "usage": d.get("usage", {}), "cost": d.get("total_cost_usd"),
                            "secs": round(time.time() - t, 1), "model": model}
                err = str(d.get("result"))[:300]
            else:
                err = (p.stderr or p.stdout)[-300:]
        except subprocess.TimeoutExpired:
            err = f"timeout {round(tmo)}s"
        except Exception as e:  # noqa: BLE001
            err = str(e)[:300]
        if i < retries:   # 最后一次失败后不用再睡
            nap = 8 * (i + 1)
            if deadline:
                nap = max(0, min(nap, deadline - time.time() - MIN_LEFT))
            time.sleep(nap)
    return {"ok": False, "error": err, "model": model}


_BACKENDS = {"claude": _ask_claude, "codex": _ask_codex}


if __name__ == "__main__":
    import sys
    r = ask("回复：好", "你是文本整理器。只输出被要求的内容。", model=sys.argv[1] if len(sys.argv) > 1 else "haiku")
    print(json.dumps({k: v for k, v in r.items() if k != "usage"}, ensure_ascii=False), r.get("usage", {}).get("input_tokens"), r.get("usage", {}).get("cache_creation_input_tokens"), r.get("usage", {}).get("cache_read_input_tokens"))
