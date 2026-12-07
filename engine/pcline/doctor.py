#!/usr/bin/env python3
"""电脑线·体检：这台电脑上电脑线的各个来源拿不拿得到、采样器在不在跑。只读，不写文件、不调模型、不联网。
  python3 doctor.py            按 [绿]/[黄]/[红] 列出；有红退出码 1（加 --json 输出 JSON，rizhi.py doctor 就是这样并进来的）
  from doctor import check     给 rizhi.py doctor 用：返回 [{"item", "status", "detail", "fix"}]，status 是 ok / warn / red / skip
红 = 这条线现在跑不起来或交不了，要先修；黄 = 能跑但有缺口，或需要确认；跳过 = 配置里没开。
"""
import datetime as dt
import glob
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import plat  # noqa: E402
import prconfig  # noqa: E402


def _r(item, status, detail, fix=""):
    return {"item": item, "status": status, "detail": detail, "fix": fix}


def _last_sample():
    """最近一天里最后一条采样 → (行, 距今秒数)；一条都没有返回 (None, None)。"""
    files = sorted(glob.glob(os.path.join(lib.PRESENCE_DIR, "*.jsonl")))
    for p in reversed(files):
        try:
            with open(p, encoding="utf-8") as f:
                lines = [x for x in f.read().splitlines() if x.strip()]
            if lines:
                r = json.loads(lines[-1])
                return r, dt.datetime.now().timestamp() - r["t"]
        except (OSError, ValueError, KeyError):
            continue
    return None, None


def check():
    out = []
    label = plat.label()
    out.append(_r("平台", "ok" if plat.current() in ("mac", "win") else "warn", f"{label}（Python {sys.version.split()[0]}）" + ("" if plat.current() in ("mac", "win") else "；Linux 没有在不在电脑前的采样，只能读 Claude Code / Codex 会话"),
                  "" if sys.version_info >= (3, 10) else "需要 Python 3.10 以上"))
    if sys.version_info < (3, 10):
        out[-1]["status"] = "red"
    why = lib.disk_problem()
    out.append(_r("数据目录", "red" if why else "ok", why or f"{lib.tilde(lib.DATA_ROOT)}（交付的四样写到 {lib.tilde(lib.PC_BASE)} 和 {lib.tilde(lib.INBOX)}）",
                  "数据放外接硬盘就插上；放普通目录就设 paths.require_mount=false" if why else ""))
    try:
        prconfig.owner_name()
        out.append(_r("本人姓名", "ok", "owner.name 已配"))
    except prconfig.ConfigError as e:
        out.append(_r("本人姓名", "red", "owner.name 没配，理解阶段（写摘要）会失败，交付的摘要退成「未理解」",
                      '在 ~/.config/personal-record/config.json 里加 {"owner": {"name": "你的名字"}}，或设环境变量 PR__OWNER__NAME'))
    claude = prconfig.tool("claude")
    out.append(_r("claude 命令行", "ok" if claude and os.path.exists(claude) else "red", claude if claude and os.path.exists(claude) else "找不到 claude（理解阶段要用 claude -p 写摘要）",
                  "" if claude and os.path.exists(claude) else "安装 Claude Code，或在配置 tools.claude 里写它的完整路径"))
    be = str(prconfig.get("llm.pc_backend", "claude") or "claude")
    if be != "claude":
        out.append(_r("理解用的模型后端", "red", f"llm.pc_backend={be}：电脑线的理解阶段目前只接了 claude（claude -p），写摘要会失败，交付的摘要退成「未理解」",
                      "把 llm.pc_backend 改回 claude（电脑线暂时不支持 Codex，见 docs/常见问题.md）"))
    # 来源
    if not lib.source_on("claude"):
        out.append(_r("Claude Code 会话", "skip", "pc.sources.claude 关着"))
    else:
        n = len(glob.glob(os.path.join(lib.CLAUDE_PROJECTS, "*", "*.jsonl")))
        out.append(_r("Claude Code 会话", "ok" if n else "warn", f"{lib.tilde(lib.CLAUDE_PROJECTS)}：{n} 个会话文件" if os.path.isdir(lib.CLAUDE_PROJECTS) else f"{lib.tilde(lib.CLAUDE_PROJECTS)} 不存在（没装或没用过 Claude Code，这一项会画灰）",
                      "" if n else "用过 Claude Code 才有；目录在别处就设 pc.claude.projects_dir 或环境变量 CLAUDE_CONFIG_DIR"))
    if not lib.source_on("codex"):
        out.append(_r("Codex 会话", "skip", "pc.sources.codex 关着"))
    elif not os.path.isdir(lib.CODEX_HOME):
        out.append(_r("Codex 会话", "warn", f"{lib.tilde(lib.CODEX_HOME)} 不存在（没装或没用过 Codex，这一项会画灰）", "目录在别处就设 pc.codex.home 或环境变量 CODEX_HOME"))
    else:
        import chat
        db = chat.codex_db("thread_history")
        n = len(glob.glob(os.path.join(lib.CODEX_HOME, "sessions", "*", "*", "*", "*.jsonl")))
        out.append(_r("Codex 会话", "ok" if db else "warn", f"数据库 {os.path.basename(db)}；rollout {n} 个" if db else f"没有 thread_history_*.sqlite，退回直接解析 rollout（{n} 个，7 天前的被压缩读不了）"))
    if not lib.source_on("browser"):
        out.append(_r("浏览历史", "skip", "pc.sources.browser 关着（涉及隐私，缺省不读）"))
    else:
        bs = lib.browser_histories()
        found = [b["name"] for b in bs if os.path.exists(b["path"])]
        out.append(_r("浏览历史", "ok" if found else "warn", f"找到 {'、'.join(found)}" if found else "配了读浏览历史，但一个历史库都没找到",
                      "" if found else "在 pc.browser.history_files 里写 Chrome/Edge 的 History 文件全路径；Windows 上浏览器开着时库可能被锁，下次再试"))
    # 采样器
    r, age = _last_sample()
    if plat.current() == "linux":
        out.append(_r("在不在电脑前的采样", "skip", "Linux 没有实现"))
    elif r is None:
        out.append(_r("在不在电脑前的采样", "warn", "还没有任何采样（采样器没装或没跑）；键鼠闲置、锁屏、前台软件会画灰",
                      "装好 pc-presence 任务：" + ("py -3" if plat.is_win() else "python3") + " rizhi.py schedule install（每分钟采一次 presence.py" + ("，只在你登录时跑" if plat.is_win() else "") + "）"))
    elif age > 600:
        out.append(_r("在不在电脑前的采样", "warn", f"最后一条采样是 {int(age // 60)} 分钟前（电脑睡眠/关机，或采样器停了）", "确认 pc-presence 任务在跑"))
    else:
        out.append(_r("在不在电脑前的采样", "ok", f"{int(age)} 秒前还在采"))
        if r.get("warn") == "desktop_unknown":
            out.append(_r("采样器的会话", "red", "采样器读不到交互桌面，锁屏判断不可信：计划任务多半设成了「不管用户是否登录都运行」", "改成「只在用户登录时运行」"))
    if plat.is_mac():
        kc = lib.KNOWLEDGE_C
        try:
            with open(kc, "rb") as f:
                f.read(16)
            out.append(_r("前台软件（knowledgeC）", "ok", "读得到"))
        except FileNotFoundError:
            out.append(_r("前台软件（knowledgeC）", "warn", "这台机器上没有这个数据库文件：前台软件会退回采样器，精度变粗",
                          "多半是这个系统版本不再生成它，或者当前的 HOME 不是你的用户目录；装好 pc-presence 采样器后前台软件由采样器记"))
        except OSError as e:
            out.append(_r("前台软件（knowledgeC）", "warn", f"读不了（{type(e).__name__}）：前台软件会退回采样器，精度变粗",
                          "给运行定时任务的 python 完全磁盘访问权限（系统设置 → 隐私与安全性）；换了 python 路径要重新给"))
    elif plat.is_win():
        out.append(_r("前台软件", "ok", "Windows 没有 knowledgeC，前台软件只来自采样器（设计如此，不算降级）"))
    # 可选功能
    if prconfig.get("features.vault_digest") and not lib.VAULT_ON:
        out.append(_r("知识库变化", "warn", "features.vault_digest 开着，但 paths.vault 没配或目录不存在，这一项不会读"))
    else:
        out.append(_r("知识库变化", "ok" if lib.VAULT_ON else "skip", "已接" if lib.VAULT_ON else "没开（可选功能）"))
    if prconfig.get("notify.kind") == "lark" and not shutil.which("lark-cli") and not os.path.exists(prconfig.tool("lark_cli") or ""):
        out.append(_r("通知", "warn", "notify.kind=lark 但找不到 lark-cli，看门狗补不上时叫不到你", "装 lark-cli，或把 notify.kind 改成 file"))
    return out


def main():
    mark = {"ok": "[绿]", "warn": "[黄]", "red": "[红]", "skip": "[略]"}
    res = check()
    if "--json" in sys.argv[1:]:
        print(json.dumps(res, ensure_ascii=False))
        return 1 if any(x["status"] == "red" for x in res) else 0
    for x in res:
        print(f"{mark[x['status']]} {x['item']}：{x['detail']}" + (f"\n      怎么修：{x['fix']}" if x["fix"] else ""))
    return 1 if any(x["status"] == "red" for x in res) else 0


if __name__ == "__main__":
    sys.exit(main())
