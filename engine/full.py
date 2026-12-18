#!/usr/bin/env python3
"""Daily Pilot 完整档的命令行入口（平时写 `daily-pilot full <命令>`，它转到这里）。

  daily-pilot full doctor [--live] [--json]   体检：按线列 绿/黄/红，红的写清怎么修
  daily-pilot full setup --answers <json>     按答案写配置和密钥（AI 先问人，再一次性调用；也可 --interactive）
  daily-pilot full schedule install|remove|status|restart [--dry-run]
                                              按配置生成定时任务：macOS 用 launchd，Windows 用任务计划；restart 重启在跑的本地网页
  daily-pilot full run <job> [脚本参数]        定时任务实际调用的入口；也可手动跑
  daily-pilot full jobs                       列出所有任务、时刻、属于哪条线、是否启用
  daily-pilot full status                     最近几次各任务跑得怎样、产物在哪
  daily-pilot full page                       打开本地网页
  daily-pilot full update [--check]           完整档跟着 Daily Pilot 一起更新：等于 daily-pilot update（--check 等于 daily-pilot check-update）

完整档是 Daily Pilot 里「什么都整理」的那一档：手机全天录音和定位、电脑、微信、通话，每天中午和凌晨各整理一次，
写回知识库。简单档（daily-pilot record 等）不用它也能用；哪一档合适由 daily-pilot doctor 按这台机器有什么来建议。
装好的顺序：setup → schedule install → doctor（没有红）。定时任务里只写 `<python> full.py run <job>`，平台差异都收在这里和 scripts/sched/。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import unicodedata

ROOT = os.path.dirname(os.path.abspath(__file__))          # <Daily Pilot 仓库>/engine
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import portable  # noqa: E402
import prconfig  # noqa: E402
from sched import answers as A  # noqa: E402
from sched import doctor as D  # noqa: E402
from sched import jobs as J  # noqa: E402
from sched import plan as P  # noqa: E402
from sched import product  # noqa: E402
from sched import runner as R  # noqa: E402
from sched import scheduler as S  # noqa: E402
from sched import web as W  # noqa: E402
from sched import winsched as WS  # noqa: E402

PLATFORMS = ("macos", "windows", "linux")
CLI = product.CLI


# ============================================================================ 公共
def _utf8_streams() -> None:
    """输出被重定向（管道、文件）时，Windows 的默认编码装不下中文，统一成 UTF-8。"""
    for st in (sys.stdout, sys.stderr):
        try:
            if st is not None and hasattr(st, "reconfigure") and not st.isatty():
                st.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def load_cfg(strict: bool = True):
    """读合并后的配置。strict=True 时配置文件读不出来就退出并说清楚（定时任务和 run 不能带着坏配置往下跑）。"""
    cfg = prconfig.Config(strict=False)
    if cfg.errors and strict:
        for w, m in cfg.errors:
            print(f"配置有问题：{w}：{m}", file=sys.stderr)
        print(f"先修好配置（{CLI} doctor 能看全部问题），再重试。", file=sys.stderr)
        raise SystemExit(2)
    return cfg


def _w(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, n: int) -> str:
    return s + " " * max(0, n - _w(s))


def _table(rows, header) -> str:
    cols = list(zip(*([header] + rows))) if rows else [(h,) for h in header]
    widths = [max(_w(str(c)) for c in col) for col in cols]
    out = ["  ".join(_pad(str(h), w) for h, w in zip(header, widths)).rstrip()]
    out += ["  ".join(_pad(str(c), w) for c, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(out)


def _platform_arg(a, *, dry: bool) -> str:
    plat = getattr(a, "platform", None) or portable.platform_name()
    if plat != portable.platform_name() and not dry:
        raise SystemExit(f"--platform {plat} 只能配合 --dry-run 用来预览；真装只能在对应系统上做（这里是 {portable.platform_name()}）")
    return plat


def _split(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


# ============================================================================ 「定时任务是完整档装的」标记
def _read_marker(cfg) -> dict:
    try:
        with open(prconfig.full_schedule_marker(cfg), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_marker(cfg, ctx: P.Context) -> None:
    """装过定时任务就记一笔：Daily Pilot 更新后只对齐有这个标记的机器（手工装 launchd 的不碰）。记不下来不影响安装本身。"""
    p = prconfig.full_schedule_marker(cfg)
    names = [s.job.name for s in J.job_states(cfg, ctx.platform) if s.enabled]
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"installed_at": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": ctx.platform, "prefix": ctx.prefix,
                       "repo": ctx.repo, "python": ctx.python, "jobs": names}, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"注意：没能记下「定时任务由完整档装」的标记（{p}：{e}）；Daily Pilot 更新后不会自动对齐日程，到时手动 {CLI} schedule install。", file=sys.stderr)


def _drop_marker(cfg) -> None:
    try:
        os.remove(prconfig.full_schedule_marker(cfg))
    except OSError:
        pass


def _refuse_foreign(a, cfg, ctx: P.Context) -> bool:
    """装/卸之前：同名任务是手工装的（不是完整档装的），没加 --take-over 就停下说清楚。返回 True = 停下。"""
    bad = S.foreign(cfg, ctx)
    if not bad:
        return False
    if getattr(a, "take_over", False):
        print(f"注意（--take-over）：下面 {len(bad)} 个不是完整档装的任务，同名的会被换掉；名字不同的不会被停，得自己卸掉，不然两套一起跑：", file=sys.stderr)
        for p in bad[:12]:
            print(f"  {p}", file=sys.stderr)
        return False
    print(f"停下了：这台机器上已经有 {len(bad)} 个定时任务不是完整档装的（标签前缀 {ctx.prefix}）：同名的装卸会把它们换掉或停掉，"
          f"做同一件事的会和完整档两套一起跑：", file=sys.stderr)
    for p in bad[:8]:
        print(f"  {p}", file=sys.stderr)
    print(f"多半是自己手工装的一套。要么先卸掉它们，要么在配置里把 launchd.label_prefix 换成别的（例如 app.dailypilot.full），"
          f"要么确认由完整档接管后加 --take-over 重跑。", file=sys.stderr)
    return True


# ============================================================================ doctor
def cmd_doctor(a) -> int:
    cfg = load_cfg(strict=False)
    rep = D.run_doctor(cfg, live=a.live, skip=_split(a.skip))
    plat = portable.platform_name()
    if a.json:
        print(json.dumps(rep.to_json(plat), ensure_ascii=False, indent=2))
    else:
        print(rep.render(color=sys.stdout is not None and sys.stdout.isatty()))
    return 1 if rep.counts()["bad"] else 0


# ============================================================================ setup
SETUP_EPILOG = A.help_text() + f"""

例子：
  {CLI} setup --print-example > answers.json   # 取样例，改成自己的
  {CLI} setup --answers answers.json           # 写配置、密钥、手机清单，建好数据目录和时间线/people.json 里本人那张卡
  {CLI} setup --answers answers.json --dry-run # 只看会写什么（密钥不显示）
  {CLI} setup --interactive                    # 在终端里一问一答

写到：$PR_CONFIG 或 ~/.config/personal-record/config.json；密钥写进 secrets.env（权限 600），不进 config.json。
已有配置按合并处理，改之前备份成 .bak；同一份答案重复跑结果不变。测试时把 HOME 和 PR_CONFIG 指到临时目录。
"""


def cmd_setup(a) -> int:
    if a.print_example:
        print(json.dumps(A.EXAMPLE, ensure_ascii=False, indent=2))
        return 0
    if bool(a.answers) == bool(a.interactive):
        print(f"要么 --answers <json> 要么 --interactive（取样例用 --print-example）。详见 {CLI} setup --help", file=sys.stderr)
        return 2
    try:
        if a.interactive:
            answers = A.interactive()
        else:
            src = a.answers
            if src == "-":
                text = sys.stdin.read()
            elif src.lstrip().startswith("{"):
                text = src
            else:
                with open(os.path.expanduser(src), encoding="utf-8") as f:
                    text = f.read()
            answers = json.loads(text)
            if not isinstance(answers, dict):
                raise ValueError("最外层必须是 JSON 对象")
        res = A.apply(answers, config_path=a.config_path, secrets_path=a.secrets_path, dry_run=a.dry_run)
    except A.AnswersError as e:
        print("答案不合格，没有写任何东西：", file=sys.stderr)
        for p in e.problems:
            print(f"  - {p}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:
        print(f"读不了答案：{e}", file=sys.stderr)
        return 2
    except EOFError:
        print(f"一问一答中途没有输入了（标准输入已经关了，比如在不能打字的环境里跑）。改用 --answers：{CLI} setup --print-example 取样例，改好后 {CLI} setup --answers <文件>。", file=sys.stderr)
        return 2
    if a.json:
        out = {k: v for k, v in res.items() if k != "config"}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif res["dry_run"]:
        print(f"[dry-run] 会写 {res['config_path']}：")
        print(json.dumps(res["config"], ensure_ascii=False, indent=2))
        if res["secrets"]:
            print(f"[dry-run] 会写密钥 {', '.join(res['secrets'])} 到 {res['secrets_path']}（值不显示）")
        if res["devices_path"]:
            print(f"[dry-run] 会写手机清单 {res['devices_path']}")
        if res.get("people_path"):
            print(f"[dry-run] 会在 {res['people_path']} 建本人这张人物卡（已有的人物卡不动）")
    else:
        w = res["written"]
        if res["config_path"] in w:
            print(f"配置已写入：{res['config_path']}")
        if res["secrets"] and res["secrets_path"] in w:
            print(f"密钥 {', '.join(res['secrets'])} 已写入 {res['secrets_path']}（{'在用户目录下，默认只有你自己和管理员读得到' if portable.IS_WINDOWS else '权限 600'}，值不显示）")
        if res["devices_path"] and res["devices_path"] in w:
            print(f"手机清单已写入：{res['devices_path']}")
        if res.get("people_path") and res["people_path"] in w:
            print(f"本人人物卡已写入：{res['people_path']}")
        if not w:
            print("没有变化（答案和现有配置一致）。")
    for n in res["notes"]:
        print(f"注意：{n}")
    for e in res.get("read_back_errors", []):
        print(f"警告：写出的配置读回来有问题：{e}", file=sys.stderr)
    for k in res.get("unknown_keys", []):
        print(f"警告：配置里的 {k} 不是已知的键", file=sys.stderr)
    if not res["dry_run"]:
        print(f"下一步：{CLI} schedule install；然后 {CLI} doctor")
    return 1 if res.get("read_back_errors") else 0


# ============================================================================ schedule
def cmd_schedule(a) -> int:
    dry = bool(a.dry_run)
    plat = _platform_arg(a, dry=dry or a.action == "status")
    cfg = load_cfg(strict=True)
    ctx = P.make_context(cfg, platform=plat)
    only = _split(a.only)
    try:
        if a.action == "install":
            return _schedule_changed(a, cfg, ctx, only) if a.changed else _schedule_install(a, cfg, ctx, only)
        if a.action == "restart":
            return _schedule_restart(a, cfg, ctx)
        if a.action == "remove":
            if dry:
                names = [s.job.name for s in J.job_states(cfg, plat) if not only or s.job.name in only]
                print(f"[dry-run] 会卸载（已装的）：{', '.join(names)}")
                return 0
            if _refuse_foreign(a, cfg, ctx):
                return 2
            res = S.remove(cfg, ctx, only=only)
            if not only and ctx.platform == "macos":
                from sched import launchd as _mac_launchd
                adb_ok, adb_msg = _mac_launchd.remove_adb_agent(ctx)
                res.append({"action": "cleanup", "name": f"{ctx.prefix}.adb", "ok": adb_ok, "message": adb_msg})
            for r in res:
                print(f"{'ok ' if r['ok'] else '失败'} " + (r["message"] if r["action"] == "cleanup" else f"卸载 {r['name']}：{r['message']}"))
            n_rm = sum(1 for r in res if r["action"] == "remove")
            print(f"共卸载 {n_rm} 个任务。" if n_rm else "没有已装的任务。")
            if not only and all(r["ok"] for r in res):
                _drop_marker(cfg)
            return 0 if all(r["ok"] for r in res) else 1
        return _schedule_status(a, cfg, ctx)
    except ValueError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2


def _schedule_install(a, cfg, ctx: P.Context, only) -> int:
    problem = WS.session_problem(ctx) if ctx.platform == "windows" else ""      # 任务的用户没在桌面上登录：装得上、不会跑。放在输出最后，免得被一长串任务淹掉

    def warn():
        if problem:
            print("警告：" + problem, file=sys.stderr)
    if a.dry_run:
        rows = S.preview(cfg, ctx, only=only, out_dir=a.out)
        if a.json:
            warn()
            print(json.dumps({"platform": ctx.platform, "prefix": ctx.prefix, "python": ctx.python, "repo": ctx.repo, "log_dir": ctx.log_dir, "tasks": rows},
                             ensure_ascii=False, indent=2))
            return 0
        print(f"[dry-run] 平台 {ctx.platform}；标签前缀 {ctx.prefix}；python {ctx.python}；仓库 {ctx.repo}；日志 {ctx.log_dir}")
        n = 0
        for r in rows:
            if r["action"] == "install":
                n += 1
                print(f"\n[装] {r['name']}  {r['schedule']}  →  {r['target']}")
                if a.verbose or ctx.platform == "linux":      # Linux 没有「文件」可言，crontab 行就是预览的全部
                    print(r["text"].rstrip())
                for c in r["commands"]:
                    print(f"      $ {c}")
                if r.get("written"):
                    print(f"      （渲染结果写到了 {r['written']}）")
            else:
                print(f"[不装] {r['name']}：{r['reason']}（如果已经装着，真装时会被卸掉）")
        print(f"\n[dry-run] 共 {n} 个任务会被安装；没有写任何系统位置、没有执行任何命令。加 --verbose 看每个文件的内容，--out <目录> 把渲染结果存成文件。")
        warn()
        return 0
    if ctx.platform == "macos":
        bad = next((d for d in D.PROTECTED_MAC_DIRS if ctx.repo.startswith(os.path.join(portable.home_dir(cfg.env), d) + os.sep)), "")
        if bad:
            print(f"警告：仓库在「{bad}」目录里。macOS 的隐私保护会静默拦下定时任务读这里的脚本，任务装得上但跑不起来。建议先把 Daily Pilot 仓库挪到 ~/daily-pilot 之类的位置再装。", file=sys.stderr)
    if _refuse_foreign(a, cfg, ctx):
        return 2
    res = S.install(cfg, ctx, only=only)
    if ctx.platform == "macos":
        from sched import launchd as _mac_launchd
        adb_ok, adb_msg = _mac_launchd.ensure_adb_agent(ctx)
        res.append({"action": "install", "name": f"{ctx.prefix}.adb", "ok": adb_ok, "message": adb_msg})
    bad_n = 0
    for r in res:
        tag = {"install": "装", "remove": "卸", "off": "略"}.get(r["action"], r["action"])
        if not r["ok"]:
            bad_n += 1
        print(f"{'ok ' if r['ok'] else '失败'} [{tag}] {r['name']}：{r['message']}")
    n_ok = sum(1 for r in res if r["action"] == "install" and r["ok"])
    if n_ok:
        _write_marker(cfg, ctx)
    print(f"\n已安装 {n_ok} 个任务" + (f"，{bad_n} 个失败（上面标了「失败」）" if bad_n else "") + f"。查看：{CLI} schedule status；体检：{CLI} doctor")
    warn()
    return 1 if bad_n else 0


def _align(cfg, ctx: P.Context, only=(), dry: bool = False) -> tuple:
    """对齐日程有变化的：变了的重装、新增的装上、不再启用的卸掉，没变的不碰。返回 (plan, results)。"""
    plan = S.plan_changes(cfg, ctx, only=only)
    results = []
    if not dry:
        names = [n for n, _ in plan["install"] + plan["remove"]]
        if names:
            results = S.install(cfg, ctx, only=names, self_job=os.environ.get("RIZHI_JOB") or None)
        results += S.remove_orphans(cfg, ctx, plan["orphans"])
        if ctx.platform == "macos":
            from sched import launchd as _mac_launchd
            if not os.path.exists(_mac_launchd.adb_plist_path(ctx)):
                adb_ok, adb_msg = _mac_launchd.ensure_adb_agent(ctx)
                results.append({"action": "install", "name": f"{ctx.prefix}.adb", "ok": adb_ok, "message": adb_msg})
    return plan, results


def _schedule_changed(a, cfg, ctx: P.Context, only) -> int:
    """install --changed：只对齐日程有变化的（Daily Pilot 更新后用）。
    正在跑的就是某个定时任务（环境变量 RIZHI_JOB）时，那个任务在 macOS 上只换 plist 文件、不重新加载。"""
    if not a.dry_run and _refuse_foreign(a, cfg, ctx):
        return 2
    plan, results = _align(cfg, ctx, only, dry=bool(a.dry_run))
    if results and not a.dry_run and _read_marker(cfg):
        _write_marker(cfg, ctx)
    bad = [r for r in results if not r["ok"]]
    if a.json:
        print(json.dumps({"platform": ctx.platform, "dry_run": bool(a.dry_run), "plan": plan, "results": results}, ensure_ascii=False, indent=2))
        return 1 if bad else 0
    if ctx.platform not in S.REAL_INSTALL:
        print(f"{ctx.platform} 不自动安装定时任务，没有要对齐的。")
        return 0
    todo = plan["install"] + plan["remove"] + [(n, "新版清单里已经没有这个任务") for n in plan["orphans"]]
    if not todo:
        print(f"定时任务都是最新的，不用动（检查了 {len(plan['same'])} 个）。")
        return 0
    verb = {n: "装" for n, _ in plan["install"]}
    verb.update({n: "卸" for n, _ in plan["remove"] + [(o, "") for o in plan["orphans"]]})
    if a.dry_run:
        for n, why in todo:
            print(f"[dry-run] 会{verb[n]} {n}：{why}")
        return 0
    why = dict(todo)
    for r in results:
        print(f"{'ok ' if r['ok'] else '失败'} [{verb.get(r['name'], '？')}] {r['name']}（{why.get(r['name'], '')}）：{r['message']}")
    return 1 if bad else 0


def _schedule_restart(a, cfg, ctx: P.Context) -> int:
    """restart：重启在跑的常驻服务（本地网页），让它换成更新后的代码。"""
    if a.dry_run:
        print("[dry-run] 会重启已装并在跑的常驻服务（本地网页 tl-serve）；这里没有执行任何命令。")
        return 0
    if _refuse_foreign(a, cfg, ctx):            # 同名的手工常驻服务也不替别人重启
        return 1
    res = S.restart_services(cfg, ctx)
    if a.json:
        print(json.dumps({"platform": ctx.platform, "results": res}, ensure_ascii=False, indent=2))
    else:
        for r in res:
            print(f"{'ok ' if r['ok'] else '失败'} 重启 {r['name']}：{r['message']}")
        if not res:
            print("没有在跑的常驻服务要重启。")
    return 0 if all(r["ok"] for r in res) else 1


def _schedule_status(a, cfg, ctx: P.Context) -> int:
    rows = S.status(cfg, ctx)
    if a.json:
        print(json.dumps({"platform": ctx.platform, "prefix": ctx.prefix, "tasks": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"{ctx.platform} 不自动安装定时任务。")
        return 0
    body = []
    for r in rows:
        extra = ""
        if ctx.platform == "macos" and r.get("loaded"):
            extra = f"上次退出码 {r['last_exit']}" + (f"，运行中 pid {r['pid']}" if r.get("pid") not in ("", "-") else "")
        elif ctx.platform == "windows" and r.get("installed"):
            extra = ("运行中；" if r.get("running") else "") + f"下次 {r.get('next_run', '')}；上次结果 {WS.describe_result(r.get('last_exit', ''))}"
        body.append([r["name"], r["state"], extra])
    print(_table(body, ["任务", "状态", "说明"]))
    on = [r for r in rows if r["enabled"]]
    ok = [r for r in on if r["state"] == "已装"]
    print(f"\n启用 {len(on)} 个，已装且是最新的 {len(ok)} 个。" + ("" if len(ok) == len(on) else f"不一致的用 {CLI} schedule install 对齐。"))
    if ctx.platform == "windows" and any(r.get("installed") for r in on):
        problem = WS.session_problem(ctx)
        if problem:
            print("警告：" + problem, file=sys.stderr)
    return 0


# ============================================================================ run / jobs / status
def cmd_run(a) -> int:
    cfg = load_cfg(strict=True)
    job = J.find_job(cfg, a.job)
    if job is None:
        names = ", ".join(j.name for j in J.build_jobs(cfg))
        print(f"没有这个任务：{a.job}。可用：{names}（{CLI} jobs 看详情）", file=sys.stderr)
        return 2
    extra = list(a.args)
    if extra and extra[0] == "--":
        extra = extra[1:]
    return R.run_job(cfg, job, extra=tuple(extra), dry_run=a.dry_run, force=a.force, lock=not a.no_lock, timeout=a.timeout)


def cmd_jobs(a) -> int:
    cfg = load_cfg(strict=False)
    plat = portable.platform_name()
    states = J.job_states(cfg, plat)
    recs = [J.job_record(s) for s in states]
    if a.json:
        print(json.dumps({"platform": plat, "jobs": recs}, ensure_ascii=False, indent=2))
        return 0
    body = []
    for r in recs:
        if a.enabled and not r["enabled"]:
            continue
        body.append([r["name"], J.LINE_TITLE.get(r["line"], r["line"]), r["schedule"], "启用" if r["enabled"] else "关：" + r["why_off"], r["command"]])
    print(_table(body, ["任务", "属于", "时刻", "状态", "定时任务调用的命令"]))
    print(f"\n共 {len(recs)} 个任务，{sum(1 for r in recs if r['enabled'])} 个启用（系统 {plat}）。")
    for lv, text in J.check_order(cfg, plat):
        print(f"[{D.LEVELS[lv]}] {text}")
    print(f"每个任务实际执行的脚本命令加 --json 看（script_command）；手动跑一个：{CLI} run <任务> [-- 脚本参数]")
    return 0


def _latest_published(root: str, limit: int = 2) -> list:
    out = []
    try:
        for day in os.listdir(root):
            d = os.path.join(root, day)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if fn.startswith("07_published_") and fn.endswith(".json"):
                    out.append((os.path.getmtime(os.path.join(d, fn)), os.path.join(d, fn)))
    except OSError:
        return []
    return [p for _, p in sorted(out, reverse=True)[:limit]]


def cmd_status(a) -> int:
    cfg = load_cfg(strict=False)
    plat = portable.platform_name()
    ctx = P.make_context(cfg, platform=plat)
    states = [s for s in J.job_states(cfg, plat) if s.enabled]
    data = []
    for s in states:
        runs = [r for r in R.read_runs(ctx.log_dir, s.job.name, 50)]
        real = [r for r in runs if not r.get("skipped")]
        last = real[-1] if real else None
        fails = sum(1 for r in real[-10:] if r.get("rc") != 0 and not r.get("waiting") and not r.get("stopped"))
        skipped = [r for r in runs if r.get("skipped")]
        data.append({"job": s.job.name, "line": s.job.line, "last": last, "recent": len(real[-10:]), "recent_fail": fails,
                     "skipped": skipped[-1]["skipped"] if skipped and last is None else "",
                     "log": os.path.join(ctx.log_dir, s.job.name + ".log")})
    ur = cfg.path("paths.understand_root")
    host, port = cfg.get("web.loopback", "127.0.0.1"), int(cfg.get("web.port", 8765))
    web_state, web_why = W.probe(host, port, cfg.path("paths.data_root"))
    up = web_state == "mine"
    products = {"data_root": cfg.path("paths.data_root"), "logs": ctx.log_dir, "understand_root": ur, "latest_published": _latest_published(ur) if ur else [],
                "web": f"http://{host}:{port}/", "web_up": up, "web_state": web_state, "web_problem": web_why,
                "version": product.version(ROOT), "schedule_by_full": bool(_read_marker(cfg))}
    if a.json:
        print(json.dumps({"platform": plat, "jobs": data, "products": products}, ensure_ascii=False, indent=2))
        return 0
    body = []
    for d in data:
        last = d["last"]
        if last is None:
            body.append([d["job"], f"跳过：{d['skipped']}" if d["skipped"] else "还没跑过", "", ""])
            continue
        res = "成功" if last.get("rc") == 0 else "等会话回答（不是失败）" if last.get("waiting") else f"被停掉了（rc={last.get('rc')}，不是出错）" if last.get("stopped") else f"失败 rc={last.get('rc')}"
        body.append([d["job"], res, f"{last.get('end', '')}（{last.get('secs', 0)} 秒）", f"近 {d['recent']} 次失败 {d['recent_fail']}" if d["recent"] else ""])
    print(_table(body, ["任务", "上次结果", "结束时间", "近期"]))
    print(f"\n{product.version_text(ROOT)}")
    print("\n产物在哪：")
    print(f"  数据目录   {products['data_root'] or '（没配）'}")
    print(f"  日志       {products['logs']}（每个任务一个 <任务名>.log）")
    if ur:
        pub = products["latest_published"]
        print(f"  整理结果   {ur}" + (f"；最近发布：{pub[0]}" if pub else "；还没有发布过"))
    if web_state == "other":
        print(f"  本地网页   {products['web']}（{web_why}。不是你这份 Daily Pilot 的：在配置里改 web.port）")
    else:
        print(f"  本地网页   {products['web']}（{'服务在跑' if up else f'服务没起——{CLI} page 会拉起来'}）")
    return 0


# ============================================================================ update / after-update
def _daily_pilot(args: list) -> int:
    """调 Daily Pilot 自己的命令（同一个仓库的 daily_pilot 包），用当前这个 python。"""
    repo = product.root(ROOT)
    env = dict(os.environ, PYTHONPATH=repo + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""))
    try:
        return subprocess.call([sys.executable, "-m", "daily_pilot", *args], cwd=repo, env=env)
    except OSError as e:
        print(f"调不起 Daily Pilot（{e}）。直接运行：daily-pilot {' '.join(args)}", file=sys.stderr)
        return 2


def cmd_update(a) -> int:
    """完整档不自己更新：交给 Daily Pilot（代码、依赖、技能、手机 App 一起更新，更新完它会调 after-update 对齐定时任务）。"""
    if a.check:
        return _daily_pilot(["check-update", "--force"] + (["--json"] if a.json else []))
    return _daily_pilot(["update"] + (["--json"] if a.json else []))


def cmd_after_update(a) -> int:
    """Daily Pilot 更新完代码后调这里：定时任务是完整档装的（有标记），才把日程有变化的对齐、重启本地网页；
    没有标记（没装、或是手工装的 launchd）就什么都不碰。输出一行 JSON 给 Daily Pilot 的更新报告。"""
    out = {"ok": True, "skipped": "", "aligned": [], "failed": [], "restarted": []}
    cfg = load_cfg(strict=False)
    mk = _read_marker(cfg)
    if not mk:
        out["skipped"] = "这台机器的定时任务不是完整档装的（没有标记），不动"
    elif cfg.errors:
        out["ok"] = False
        out["skipped"] = f"完整档的配置读不出来，没有对齐定时任务（修好后 {CLI} schedule install --changed）：" + "；".join(m for _, m in cfg.errors)
    else:
        ctx = P.make_context(cfg)
        differs = [k for k in ("platform", "prefix", "repo") if mk.get(k) and mk.get(k) != getattr(ctx, k)]
        bad = S.foreign(cfg, ctx)
        if ctx.platform not in S.REAL_INSTALL:
            out["skipped"] = f"{ctx.platform} 不自动安装定时任务"
        elif differs:          # 例如另一份 Daily Pilot（别的目录）在更新：任务是从别处装的，不从这里改
            out["skipped"] = (f"定时任务是从别处装的（{'、'.join(f'{k} {mk.get(k)}' for k in differs)}），这次更新不动它们；"
                              f"要换成这一份，在这里跑 {CLI} schedule install --changed")
        elif bad:
            out["ok"] = False
            out["skipped"] = (f"有 {len(bad)} 个不是完整档装的任务会撞上（{os.path.basename(bad[0])} 等），没有对齐；"
                              f"处理好后 {CLI} schedule install --changed")
        else:
            _, results = _align(cfg, ctx)
            out["aligned"] = [r["name"] for r in results if r["ok"]]
            out["failed"] = [f"{r['name']}：{r['message']}" for r in results if not r["ok"]]
            if results:
                _write_marker(cfg, ctx)
            rs = S.restart_services(cfg, ctx)
            out["restarted"] = [r["name"] for r in rs if r["ok"]]
            out["failed"] += [f"重启 {r['name']}：{r['message']}" for r in rs if not r["ok"]]
            out["ok"] = not out["failed"]
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


# ============================================================================ page
def cmd_page(a) -> int:
    cfg = load_cfg(strict=False)
    host, port = cfg.get("web.loopback", "127.0.0.1"), int(cfg.get("web.port", 8765))
    url = f"http://{host}:{port}/index.html"
    root = cfg.path("paths.data_root")

    def taken(why) -> int:
        print(f"{why}。先在配置里把 web.port 改成别的空闲端口（例：~/.config/personal-record/config.json 里写 \"web\": {{\"port\": 18765}}，"
              f"已装定时任务的话改完重跑 {CLI} schedule install），再 {CLI} page。", file=sys.stderr)
        return 1

    state, why = W.probe(host, port, root)
    if state == "other":
        return taken(why)
    if state == "down":
        if a.no_start:
            print(f"本地网页服务没起（{host}:{port}）。启动：{CLI} run tl-serve；装了定时任务的话它会自己常驻。", file=sys.stderr)
            return 1
        env = dict(os.environ, RIZHI_SCHEDULED="1")
        ctx = P.make_context(cfg)
        portable.spawn_detached([portable.console_python(), os.path.join(ROOT, "full.py"), "run", "tl-serve"],
                                log_path=os.path.join(ctx.log_dir, "tl-serve.spawn.log"), cwd=ROOT, env=env)
        for _ in range(40):
            state, why = W.probe(host, port, root)
            if state != "down":
                break
            time.sleep(0.25)
        if state == "other":
            return taken(why)
        if state != "mine":
            print(f"拉起本地网页服务后 10 秒内没连上 {host}:{port}。看日志：{os.path.join(ctx.log_dir, 'tl-serve.log')}", file=sys.stderr)
            return 1
    print(url)
    if not a.no_open and not portable.open_target(url):
        print("没能自动打开浏览器，请手动打开上面的地址。", file=sys.stderr)
    return 0


# ============================================================================ 参数解析
class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest, **kw):
        super().__init__(option_strings, dest, nargs=0, **kw)

    def __call__(self, parser, namespace, values, option_string=None):
        print(product.version_text(ROOT))
        parser.exit()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=CLI, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action=_VersionAction, help="显示版本")
    ap.add_argument("--config", metavar="路径", help="用这份配置文件（等于先设环境变量 PR_CONFIG）。Windows 的任务计划没地方放环境变量，"
                    "安装时指定了另一份配置（PR_CONFIG），任务就靠这个把它带上；平时手敲不用")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="命令")

    d = sub.add_parser("doctor", help="体检：绿/黄/红，红的写清怎么修；退出码 0 没有红，1 有红")
    d.add_argument("--live", action="store_true", help="真调一次 claude -p 回一句话（会用一点额度）")
    d.add_argument("--skip", default="", help="跳过的检查，逗号分隔（目前认 adb）")
    d.add_argument("--json", action="store_true", help="输出 JSON（给 AI 读）")
    d.set_defaults(f=cmd_doctor)

    s = sub.add_parser("setup", help="按答案写配置和密钥", description="按答案写配置（config.json）、密钥（secrets.env）、手机清单（devices.json）。\n\n" + SETUP_EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("--answers", metavar="文件", help="答案 JSON 文件（- 读标准输入；也可直接给 JSON 文本）")
    s.add_argument("--interactive", action="store_true", help="在终端里一问一答，不用写 JSON")
    s.add_argument("--print-example", action="store_true", help="打印答案样例（同 config/answers.example.json）")
    s.add_argument("--dry-run", action="store_true", help="只看会写什么，不写")
    s.add_argument("--config-path", metavar="路径", help="写到这个配置文件（缺省 $PR_CONFIG 或 ~/.config/personal-record/config.json）")
    s.add_argument("--secrets-path", metavar="路径", help="写到这个密钥文件（缺省配置里的 paths.secrets_file）")
    s.add_argument("--json", action="store_true", help="结果以 JSON 输出（密钥只列名字）")
    s.set_defaults(f=cmd_setup)

    sc = sub.add_parser("schedule", help="安装/卸载/查看定时任务（macOS launchd、Windows 任务计划）")
    sc.add_argument("action", choices=["install", "remove", "status", "restart"])
    sc.add_argument("--dry-run", action="store_true", help="只预览：不写系统位置、不执行命令")
    sc.add_argument("--changed", action="store_true", help="（install）只对齐日程有变化的：变了的重装、新增的装上、不再启用的卸掉，没变的不碰")
    sc.add_argument("--only", metavar="任务,任务", help="只处理这几个任务")
    sc.add_argument("--take-over", action="store_true", help="同名任务是手工装的也接管（不加就停下，免得换掉或停掉别人的任务）")
    sc.add_argument("--platform", choices=PLATFORMS, help="（只配合 --dry-run）按另一个系统的格式预览")
    sc.add_argument("--out", metavar="目录", help="（dry-run）把渲染出的 plist/XML 存到这个目录")
    sc.add_argument("--verbose", action="store_true", help="（dry-run）打印每个文件的内容")
    sc.add_argument("--json", action="store_true", help="以 JSON 输出")
    sc.set_defaults(f=cmd_schedule)

    r = sub.add_parser("run", help="跑一个任务（定时任务调用的入口）",
                       description=f"跑一个任务。{CLI} 自己的选项（--dry-run、--force、--timeout）写在任务名前面；脚本参数放在任务名后面，用 -- 隔开，例：run understand-noon -- --force。\n"
                                   "想只看会执行什么、不花钱：run --dry-run understand-noon。注意 run understand-noon -- --dry-run 是把 --dry-run 交给整理脚本："
                                   "整理脚本的试运行只是不发布、不推送，前面的理解照样会调模型（花钱）。",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("--dry-run", action="store_true", help="只显示会执行什么（不执行脚本，不花钱）")
    r.add_argument("--force", action="store_true", help="任务没启用（线没开、系统不支持）也照跑")
    r.add_argument("--no-lock", action="store_true", help="不拿「同一任务只跑一份」的锁")
    r.add_argument("--timeout", type=float, help="最多跑几秒，超时结束脚本")
    r.add_argument("job", help=f"任务名（{CLI} jobs 列出）")
    r.add_argument("args", nargs=argparse.REMAINDER, help="传给脚本的参数")
    r.set_defaults(f=cmd_run)

    j = sub.add_parser("jobs", help="列出全部任务、时刻、属于哪条线、是否启用")
    j.add_argument("--json", action="store_true")
    j.add_argument("--enabled", action="store_true", help="只列启用的")
    j.set_defaults(f=cmd_jobs)

    st = sub.add_parser("status", help="各任务最近一次跑得怎样、产物在哪")
    st.add_argument("--json", action="store_true")
    st.set_defaults(f=cmd_status)

    up = sub.add_parser("update", help="更新：完整档跟着 Daily Pilot 一起更新（等于 daily-pilot update）")
    up.add_argument("--check", action="store_true", help="只看有没有新版（等于 daily-pilot check-update --force）")
    up.add_argument("--json", action="store_true")
    up.set_defaults(f=cmd_update)

    au = sub.add_parser("after-update", help=argparse.SUPPRESS)          # Daily Pilot 更新完代码后调：对齐完整档装的定时任务
    au.set_defaults(f=cmd_after_update)

    pg = sub.add_parser("page", help="打开本地网页（服务没起会先拉起来）")
    pg.add_argument("--no-open", action="store_true", help="只打印地址，不开浏览器")
    pg.add_argument("--no-start", action="store_true", help="服务没起也不去拉起")
    pg.set_defaults(f=cmd_page)
    return ap


def _utf8_env() -> None:
    """完整档起的所有 Python 子进程一律 UTF-8 模式。Windows 中文版的默认编码是 GBK：脚本里写 ✓ ✗ ⚠️ 这类符号、读写带中文的文件时，
    不在 UTF-8 模式下会 UnicodeEncodeError 或读出乱码。定时任务走 runner 也是这样设的；这里管直接用 full.py 的几个命令（setup、doctor 的探测、page）。"""
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"


def main(argv=None) -> int:
    _utf8_streams()
    _utf8_env()
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.config:
        os.environ["PR_CONFIG"] = os.path.abspath(os.path.expanduser(a.config))
        prconfig.reload()          # 前面的 import 可能已经读过一次配置，丢掉重读
    try:
        return int(a.f(a) or 0)
    except KeyboardInterrupt:
        return 130
    except SystemExit:
        raise
    except prconfig.ConfigError as e:
        print(f"配置错误：{e}", file=sys.stderr)
        return 2
    except Exception as e:          # 退出码 2 = 完整档自己出错；1 留给「体检有红」「有任务失败」
        print(f"{CLI} 出错了：{type(e).__name__}: {e}", file=sys.stderr)
        if os.environ.get("RIZHI_DEBUG"):
            raise
        return 2


if __name__ == "__main__":
    sys.exit(main())
