"""scheduler：把「任务清单 + 配置」落实成当前系统的定时任务（install / remove / status），以及 --dry-run 的预览。

install 是「对齐」而不是「追加」：启用的任务装上（已装的覆盖），没启用的（比如后来把某条线关了）如果还装着就卸掉。
只碰这个标签前缀下、清单里有的任务；别的任务（包括自用版的 com.* 标签）不看不碰。

自动更新要的「只对齐有变化的」（plan_changes）：每次装完把每个任务渲染内容的指纹记在 <state_dir>/schedule-fp.json，
更新后拿新代码渲染的指纹和它比（macOS 还能直接比已装的 plist），只重装变了的、新增的，卸掉不再启用的和清单里没有了的老任务。
"""
from __future__ import annotations

import hashlib
import json
import os

import portable
from . import cron, launchd, winsched
from . import jobs as J
from . import plan as P

BACKENDS = {"macos": launchd, "windows": winsched, "linux": cron}
REAL_INSTALL = ("macos", "windows")


def backend(platform: str):
    try:
        return BACKENDS[platform]
    except KeyError:
        raise ValueError(f"不支持的系统：{platform}（支持 macos、windows；linux 只能预览）") from None


def select(cfg, platform: str, only=None):
    """(启用的任务状态, 没启用的任务状态)。only：只看这几个任务名。"""
    states = J.job_states(cfg, platform)
    if only:
        names = set(only)
        unknown = names - {s.job.name for s in states}
        if unknown:
            raise ValueError(f"没有这些任务：{', '.join(sorted(unknown))}（用 daily-pilot full jobs 看全部）")
        states = [s for s in states if s.job.name in names]
    return [s for s in states if s.enabled], [s for s in states if not s.enabled]


def preview(cfg, ctx: P.Context, *, only=None, out_dir: str | None = None) -> list:
    """--dry-run：不写任何系统位置、不执行任何命令；返回每个任务的预览记录。out_dir 给了就把渲染出的文件写到那里（供人看、CI 留档）。"""
    be = backend(ctx.platform)
    on, off = select(cfg, ctx.platform, only)
    rows = []
    for s in on:
        j = s.job
        row = {"name": j.name, "action": "install", "target": be.target(j, ctx), "file": be.filename(j, ctx),
               "schedule": J.describe_trigger(j.trigger), "text": be.render_text(j, ctx), "commands": be.commands(j, ctx, "install")}
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            portable.atomic_write(os.path.join(out_dir, row["file"]), be.render_file(j, ctx))
            row["written"] = os.path.join(out_dir, row["file"])
        rows.append(row)
    for s in off:
        rows.append({"name": s.job.name, "action": "off", "reason": s.why_off, "target": be.target(s.job, ctx),
                     "commands": be.commands(s.job, ctx, "remove")})
    return rows


def install(cfg, ctx: P.Context, *, only=None, run=None, self_job=None) -> list:
    """真装。返回 [{name, action, ok, message}]。只支持 macOS 和 Windows。
    self_job：正在跑的就是这个任务（自动更新里的 update）。macOS 上重装 = 先 bootout，会把正在跑的自己停掉，所以它只换 plist 文件、不重新加载。"""
    if ctx.platform not in REAL_INSTALL:
        raise ValueError(f"{ctx.platform} 不是正式支持的系统，不自动安装；用 --dry-run 看 crontab 行，自己加进 crontab -e")
    be = backend(ctx.platform)
    run = run or be.run_cmd
    on, off = select(cfg, ctx.platform, only)
    results = []
    for s in on:
        if self_job and s.job.name == self_job and hasattr(be, "refresh"):
            ok, msg = be.refresh(s.job, ctx, run=run)
        else:
            ok, msg = be.install(s.job, ctx, run=run)
        results.append({"name": s.job.name, "action": "install", "ok": ok, "message": msg})
    if off:
        st = be.status([s.job for s in off], ctx, run=run)
        for s in off:
            if st.get(s.job.name, {}).get("installed"):
                ok, msg = be.remove(s.job, ctx, run=run)
                results.append({"name": s.job.name, "action": "remove", "ok": ok, "message": f"{s.why_off}，已卸载：{msg}"})
            else:
                results.append({"name": s.job.name, "action": "off", "ok": True, "message": s.why_off})
    _record(cfg, ctx, results)
    return results


def remove(cfg, ctx: P.Context, *, only=None, run=None) -> list:
    """卸载清单里全部任务（不管现在启用没有）。"""
    if ctx.platform not in REAL_INSTALL:
        raise ValueError(f"{ctx.platform} 不是正式支持的系统，没有自动安装过，也就没有可卸载的")
    be = backend(ctx.platform)
    run = run or be.run_cmd
    states = J.job_states(cfg, ctx.platform)
    if only:
        states = [s for s in states if s.job.name in set(only)]
    st = be.status([s.job for s in states], ctx, run=run)
    results = []
    for s in states:
        if st.get(s.job.name, {}).get("installed"):
            ok, msg = be.remove(s.job, ctx, run=run)
            results.append({"name": s.job.name, "action": "remove", "ok": ok, "message": msg})
    _record(cfg, ctx, results)
    after = getattr(be, "after_remove", None)       # Windows：任务文件夹留空了就删掉
    if after and results and all(r["ok"] for r in results):
        msg = after(ctx, run=run)
        if msg:
            results.append({"name": "", "action": "cleanup", "ok": True, "message": msg})
    return results


def _plist_is_ours(p) -> bool:
    import plistlib
    try:
        with open(p, "rb") as f:
            args = [str(x) for x in (plistlib.load(f).get("ProgramArguments") or [])]
    except Exception:      # noqa: BLE001  读不懂的 plist 也当别人的，不碰
        return False
    return any(os.path.basename(a) in ("full.py", "rizhi.py") and args[i + 1:i + 2] == ["run"] for i, a in enumerate(args))


def foreign(cfg, ctx: P.Context) -> list:
    """不是完整档装的、会撞上的任务（macOS）。两种：
    - 同名：plist 在，ProgramArguments 里不是 <python> full.py run …（也不是老的 rizhi.py run …）。装、卸会把它换掉或停掉。
    - 孪生：自用版同一件事的手工任务（<前缀>.<selfuse>，名字和完整档的不同）。装上完整档以后两套一起跑：一天整理两遍、两边抢着拉手机。
    full.py 装卸前看这里，遇到就停（除非 --take-over）；不凭「装过」的标记放行，标记只说明以前装过，说明不了现在的 plist 是谁的。
    Windows 的任务都在自己的任务文件夹里，不查。"""
    if ctx.platform != "macos":
        return []
    out, seen = [], set()
    for job in J.build_jobs(cfg):
        p = launchd.plist_path(job, ctx)
        twin = os.path.join(os.path.dirname(p), f"{ctx.prefix}.{job.selfuse}.plist") if job.selfuse else ""
        for q in (p, twin):
            if q and q not in seen and os.path.exists(q) and not _plist_is_ours(q):
                seen.add(q)
                out.append(q)
    return out


def status(cfg, ctx: P.Context, *, run=None) -> list:
    """每个任务的安装状态。macOS：current 表示已装的 plist 和按现在配置渲染出的逐字节一致（不一致 = 配置改过了，重新 install）。"""
    if ctx.platform not in REAL_INSTALL:
        return []
    be = backend(ctx.platform)
    run = run or be.run_cmd
    states = J.job_states(cfg, ctx.platform)
    st = be.status([s.job for s in states], ctx, run=run)
    rows = []
    for s in states:
        info = dict(st.get(s.job.name, {}))
        info.update(name=s.job.name, enabled=s.enabled, why_off=s.why_off, line=s.job.line)
        if s.enabled:
            info["state"] = ("未装" if not info.get("installed") else "已装但配置变了，需重装" if info.get("current") is False
                             else "已装" if info.get("loaded") else "plist 在但没加载")
        else:
            info["state"] = "没启用" + ("，但还装着（install 会卸掉）" if info.get("installed") else "")
        rows.append(info)
    return rows


# ============================================================================ 只对齐有变化的（自动更新用）
FP_FILE = "schedule-fp.json"


def fp_path(cfg) -> str:
    return os.path.join(cfg.path("paths.state_dir"), FP_FILE)


def fingerprints(cfg, ctx: P.Context) -> dict:
    """{任务名: 渲染内容的 sha256}，只含启用的任务。内容 = 装进系统的那份文件（plist / 任务 XML），所以仓库挪位置、换 python、改时刻都会变。"""
    be = backend(ctx.platform)
    on, _off = select(cfg, ctx.platform)
    return {s.job.name: hashlib.sha256(be.render_file(s.job, ctx)).hexdigest() for s in on}


def _load_record(cfg, ctx: P.Context) -> dict:
    """上次装完记下的东西：{"jobs": {任务名: 指纹}, "known": [当时清单里的全部任务名]}。没有、读不出来、是另一个系统或另一个标签前缀留下的，都当没有。"""
    try:
        with open(fp_path(cfg), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("platform") != ctx.platform or data.get("prefix") != ctx.prefix or not isinstance(data.get("jobs"), dict):
        return {}
    return data


def load_recorded(cfg, ctx: P.Context) -> dict:
    """上次装完记下的 {任务名: 指纹}。"""
    return dict(_load_record(cfg, ctx).get("jobs") or {})


def _record(cfg, ctx: P.Context, results: list) -> None:
    """把这次装上的任务的指纹记下来、卸掉的删掉。记不下来不影响安装本身。"""
    try:
        rec = load_recorded(cfg, ctx)
        now = None
        for r in results:
            if not r.get("ok"):
                continue
            if r["action"] == "install":
                now = now if now is not None else fingerprints(cfg, ctx)
                if r["name"] in now:
                    rec[r["name"]] = now[r["name"]]
            elif r["action"] in ("remove", "off"):
                rec.pop(r["name"], None)
        known = sorted(s.job.name for s in J.job_states(cfg, ctx.platform))          # 当时的清单里有哪些任务（不管启用没有）：之后新版本多出来的才算「新增」
        portable.atomic_write(fp_path(cfg), json.dumps({"platform": ctx.platform, "prefix": ctx.prefix, "jobs": rec, "known": known},
                                                       ensure_ascii=False, indent=1, sort_keys=True))
    except Exception:       # noqa: BLE001
        pass


def plan_changes(cfg, ctx: P.Context, *, only=None, run=None) -> dict:
    """对照「现在按新代码渲染出的」和「已经装着的 / 上次装完记下的」，算出要动哪些。不改任何东西。
    返回 {install: [(任务名, 原因)], remove: [(任务名, 原因)], orphans: [清单里已经没有了的老任务名], same: [不用动的]}。
      装/重装：启用、已装、但内容变了（macOS 直接比 plist，Windows 比记下的指纹；上次没记下的 Windows 任务当作不确定，装一次）或装了没加载；
              启用、没装、而且是新增的任务。
      卸载：现在不启用（关了某条线、update.auto 关了）却还装着的。
    「新增」= 上次装完时清单里根本没有这个任务名（新版本才多出来的）；清单里早就有、只是没装的（线没开、用户卸掉的、只装了一部分的）不碰。
    Linux 不自动安装，什么都不算。"""
    plan = {"install": [], "remove": [], "orphans": [], "same": []}
    if ctx.platform not in REAL_INSTALL:
        return plan
    be = backend(ctx.platform)
    run = run or be.run_cmd
    states = J.job_states(cfg, ctx.platform)
    all_names = {s.job.name for s in states}
    if only:
        states = [s for s in states if s.job.name in set(only)]
    record = _load_record(cfg, ctx)
    rec = dict(record.get("jobs") or {})
    known = set(record["known"]) if isinstance(record.get("known"), list) else None
    info = be.status([s.job for s in states], ctx, run=run)
    now = fingerprints(cfg, ctx)
    for s in states:
        name, i = s.job.name, info.get(s.job.name, {})
        if not s.enabled:
            if i.get("installed"):
                plan["remove"].append((name, s.why_off))
            continue
        if i.get("installed"):
            if i.get("current") is False:
                plan["install"].append((name, "日程内容变了"))
            elif not i.get("loaded"):
                plan["install"].append((name, "装了但没加载"))
            elif name in rec and rec[name] != now[name]:
                plan["install"].append((name, "日程内容变了"))
            elif name not in rec and i.get("current") is None:
                plan["install"].append((name, "不确定装的是不是最新（上次安装没留记录）"))
            else:
                plan["same"].append(name)
        elif known is not None and name not in known:
            plan["install"].append((name, "新增的任务"))
        else:
            plan["same"].append(name)
    if not only:
        plan["orphans"] = sorted(n for n in rec if n not in all_names)
    return plan


def remove_orphans(cfg, ctx: P.Context, names, *, run=None) -> list:
    """卸掉清单里已经没有了的老任务（新版本删掉或改了名的任务）。只需要名字就能算出标签 / 任务名。"""
    if ctx.platform not in REAL_INSTALL or not names:
        return []
    be = backend(ctx.platform)
    run = run or be.run_cmd
    results = []
    for n in names:
        ok, msg = be.remove(J.Job(n, "core", "", ""), ctx, run=run)
        results.append({"name": n, "action": "remove", "ok": ok, "message": "新版清单里已经没有这个任务，" + msg})
    _record(cfg, ctx, results)
    return results


def restart_services(cfg, ctx: P.Context, *, run=None) -> list:
    """重启已经在跑的常驻服务（本地网页 tl-serve），让它换成更新后的代码。没装 / 没在跑的不管。返回 [{name, action, ok, message}]。"""
    if ctx.platform not in REAL_INSTALL:
        return []
    be = backend(ctx.platform)
    run = run or be.run_cmd
    on, _off = select(cfg, ctx.platform)
    svc = [s.job for s in on if s.job.service]
    st = be.status(svc, ctx, run=run)
    results = []
    for j in svc:
        if st.get(j.name, {}).get("installed") and st[j.name].get("loaded"):
            ok, msg = be.restart(j, ctx, run=run)
            results.append({"name": j.name, "action": "restart", "ok": ok, "message": msg})
    return results
