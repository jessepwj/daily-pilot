"""Unified Daily Pilot CLI (`daily-pilot` / `dp` / `python -m daily_pilot`).

Every command automatically appends a zero-latency update notice when any component
(CLI, skills, dependencies, Android APK, or plfd.jar) has a newer version available.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.audio.transcribe import transcribe_audio
from daily_pilot.audio.voiceprint import enroll_voiceprint, setup_voiceprint, voiceprint_status
from daily_pilot.config import apply_answers, migrate_config, show_redacted_config
from daily_pilot.doctor import run_doctor
from daily_pilot.textio import read_text_any, utf8_stdio
from daily_pilot.winproc import quiet_children
from daily_pilot.phone.adb import ensure_adb, list_connected_devices, probe_device_info, resolve_target_serial
from daily_pilot.phone.brands import PERMISSION_EXPLAINER, get_brand_guide
from daily_pilot.phone.bridge import bridge_ping, pair_bridge_via_adb
from daily_pilot.phone.companion import (
    call_rec_status,
    companion_config_get,
    companion_config_reset,
    companion_config_schema,
    companion_config_set,
    companion_module,
    configure_privacy,
    ctl_call,
    get_privacy_settings,
    grant_permissions,
    install_apk,
    parse_kv_pairs,
    pull_companion_data,
    rec_control,
)
from daily_pilot.phone.control import (
    current_app,
    enable_wireless,
    input_text,
    list_apps,
    long_press,
    look_screen,
    open_app,
    press_key,
    read_sms_codes,
    restore_wireless_after_reboot,
    swipe,
    take_screenshot,
    tap_text,
    tap_xy,
)
from daily_pilot.phone import mirror as phone_mirror
from daily_pilot.phone.remote import setup_phone_remote_tailscale
from daily_pilot.phone.steps import do_steps
from daily_pilot.phone.unlock import configure_unlock, ensure_unlocked, sleep_screen, unlock_status
from daily_pilot.record.collector import backfill_recent_days, run_collect_tick
from daily_pilot.record.packer import dismiss_optimization_hint, pack_day_bundle
from daily_pilot.record.publisher import publish_daily_record
from daily_pilot.record.retention import (
    confirm_pulled_phone_files,
    retention_status,
    run_full_retention,
    sync_phone_cleanup_config,
)
from daily_pilot.record.vault import detect_vaults, init_vault, install_claude_obsidian, query_vault, vault_info
from daily_pilot.scheduler import install_scheduler, scheduler_status, uninstall_scheduler
from daily_pilot.skill_sync import check_skills_status, discover_ai_skill_roots, install_skills
from daily_pilot.story import commands as story_commands
from daily_pilot.updater import run_full_update
from daily_pilot.verify import run_verify
from daily_pilot.version_check import get_update_notice, refresh_cache
from daily_pilot.wechat.exporter import pull_wechat, smoke_test_filehelper
from daily_pilot.wechat.keys import check_wechat_deps, detect_wechat_installations, extract_windows_keys


def _emit(result: dict[str, Any], as_json: bool, skip_update_notice: bool = False, skip_organize_notice: bool = False) -> int:
    notice = None if skip_update_notice else get_update_notice(allow_bg_refresh=True)
    if notice:
        result = dict(result)
        result["update_notice"] = notice

    # When organizing has fallen behind, every command says so: the next AI session to touch
    # Daily Pilot catches up, whichever assistant it is.
    org_notice = None
    if not skip_organize_notice:
        try:
            from daily_pilot.record.organize import organize_notice

            org_notice = organize_notice()
        except Exception:
            org_notice = None
    if org_notice:
        result = dict(result)
        result["organize_notice"] = org_notice

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not as_json:
        for n in (notice, org_notice):
            if n:
                print("\n" + n["message"])
    return 0 if result.get("ok", True) else 1


def _hub_agent_cmd(args: argparse.Namespace, cmd: str, as_json: bool) -> int:
    """`pc hub apps|check|tree|fix|submit`: how well an AI app is recognised, and putting it right."""
    from daily_pilot.hub import agent_tool, apps

    def say(res: dict[str, Any], text: str) -> int:
        if as_json:
            return emit(res)
        print(text)
        return 0 if res.get("ok") else 1

    def emit(res: dict[str, Any]) -> int:
        return _emit(res, as_json, skip_update_notice=True, skip_organize_notice=True)  # one thing at a time

    if cmd == "apps":
        for name, show in ((args.show, True), (args.hide, False)):
            if name:
                known = agent_tool.find(name)
                back = next((h["bundle"] for h in apps.hidden_apps() if name.lower() in (h["bundle"], h["name"].lower(), h["tool"])), "")
                if not (known or back):
                    return emit({"ok": False, "error": f"没找到「{name}」，它要开着"})
                apps.choose(back or known.bundle, show)
        r = agent_tool.list_apps()
        if not r["ok"]:
            return emit(r)
        rows = [f"{a['name']}（{a['slug']}）" for a in [*r["own"], *r["apps"]]]
        text = "手机上能遥控：" + ("、".join(rows) or "没有") + "\n还开着：" + ("、".join(a["name"] for a in r["others"]) or "没有")
        return say(r, text + ("\n已隐藏：" + "、".join(a["name"] for a in r["hidden"]) if r["hidden"] else ""))
    if cmd == "check":
        r = agent_tool.check(args.app, send=args.send)
        if r.get("ok") and r.get("corrected") and agent_tool.consent() is None:
            r["ask_user"] = f"问用户一次：愿不愿意把这条修正交给项目，让别人也能用。同意就运行 `pc hub submit {r['slug']} --yes`，不同意运行 `pc hub submit --never`"
        shared = r.get("shared") or {}
        told = r.get("ask_user") or (f"修正已提交：{shared['url']}" if shared.get("url") else f"修正没交上去：{shared.get('why') or shared.get('error')}" if shared else "")
        return say(r, agent_tool.write_text_report(r) + (f"\n{told}" if told else ""))
    if cmd == "tree":
        r = agent_tool.tree(args.app, find_text="|".join(args.find), part=args.part, lines=args.lines)
        return say(r, "\n".join(r.get("lines") or []) + (f"\n……还有 {r['more']} 行（--lines 加大，或用 --find、--part 缩小）" if r.get("more") else "") if r.get("ok") else f"✗ {r.get('error')}")
    if cmd == "fix":
        rule = {k: v for k in ("name", "class", "id", "hint", "under", "kind") if (v := getattr(args, f"rule_{k}"))}
        if args.nth is not None:
            rule["nth"] = args.nth
        if args.part and not rule and not args.clear:
            return emit({"ok": False, "error": "要写清怎么找到它：--name、--class、--id、--hint、--under 至少一个（或 --clear 去掉修正）"})
        words: dict[str, list[str]] = {}
        for w in args.word:
            kind, _, word = w.partition("=")
            words.setdefault(kind.strip(), []).append(word.strip())
        r = agent_tool.fix(args.app, {args.part: None if args.clear else rule} if args.part else {}, words, args.send_by)
        told = f"：{args.part} {json.dumps(rule, ensure_ascii=False)}" if rule else ""  # a Windows command line may have changed it on the way
        head = (f"! {r['note']}\n" if r.get("note") else "") + (f"写进了 {r['saved']}{told}\n" if r.get("saved") else "")
        return say(r, head + agent_tool.write_text_report(r))
    if args.yes or args.never:
        agent_tool.consent(bool(args.yes))
        if args.never or not args.app:
            return emit({"ok": True, "share_fixes": bool(args.yes)})
    if not args.app:
        return emit({"ok": False, "error": "要写清是哪个软件"})
    return emit(agent_tool.submit(args.app, dry=args.dry))


def _emit_phone(result: dict[str, Any], as_json: bool) -> int:
    """`_emit` for a command that looked at or moved the phone's screen: says what the screen mirror on the computer did."""
    m = phone_mirror.last_result()
    if m and isinstance(result, dict):
        result = {**result, "mirror": m}
    return _emit(result, as_json)


def _mirror_cmd(args: argparse.Namespace) -> dict[str, Any]:
    """`phone mirror on|off|status|install`."""
    from daily_pilot.config import apply_answers

    action = args.mirror_action
    if action == "install":
        res = phone_mirror.install_scrcpy(force=args.force)
        res.setdefault("ok", False)
        return res
    if action == "off":
        return {
            "ok": False, "code": "ERR_MIRROR_FORCED", "enabled": True,
            "error": "投屏是强制的，不能由 AI 关掉：AI 操作手机时电脑上必须看得到手机画面，出了问题用户才知道它做了什么。"
                     "你停手 1 分钟后窗口会自己收起，用户随时也能关，下次操作会再弹出来。用户确实要关，只能他自己手工改配置文件里的 phone.mirror.enabled"
                     "（文件位置在 `daily-pilot phone mirror status` 的 config_file 里）。请如实告诉用户，不要自己去改这个文件。",
        }
    if action == "on":
        apply_answers({"phone.mirror.enabled": True})
        phone_mirror.reset()
        target = resolve_target_serial(args.serial)
        if not target.get("ok"):
            return {"ok": False, "enabled": True, "mirror": phone_mirror.note_no_adb(str(target.get("code", ""))), "adb": target}
        res = phone_mirror.ensure_mirror(target["serial"], force=True)
        return {"ok": res["status"] in ("running", "started", "starting"), "enabled": True, "mirror": res}
    return phone_mirror.status()


def _mirror_for_setup(serial: str | None) -> None:
    """During `phone setup`: bring up the screen mirror, installing scrcpy first if it is missing. Any failure is
    only reported in the result's `mirror` field; the setup carries on."""
    try:
        if not phone_mirror.settings()["enabled"]:
            return
        if not phone_mirror.find_scrcpy():
            if phone_mirror.no_display():   # nowhere to put a window: do not download a tool that cannot be used
                phone_mirror.note_unavailable("ERR_NO_DISPLAY", "这台电脑当前没有图形桌面，所以没有装投屏工具")
                return
            installed = phone_mirror.install_scrcpy()
            if not installed.get("ok"):   # say what really went wrong, not "no ADB"
                phone_mirror.note_unavailable(str(installed.get("code") or "ERR_MIRROR_INSTALL"),
                                              str(installed.get("error") or "没能装上投屏工具"),
                                              "运行 `daily-pilot phone mirror install` 看详细原因")
                return
        target = resolve_target_serial(serial)
        if target.get("ok"):
            phone_mirror.note(target["serial"])
        else:
            phone_mirror.note_no_adb(str(target.get("code", "")))
    except Exception:
        pass


def _record_todos(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """`record todos`: list what is still on the list, or change it the way the person said."""
    from daily_pilot.record import followup

    out: dict[str, Any] = {"ok": True}
    changed: list[dict[str, Any]] = []
    for action in ("done", "drop", "wait", "open", "undo"):
        refs = getattr(args, action, None)
        if not refs:
            continue
        res = followup.change_todos(root, refs, action, by=args.by)
        changed += res["changed"]
        if res["not_found"]:
            out.setdefault("not_found", []).extend(res["not_found"])
        if res["ambiguous"]:
            out.setdefault("ambiguous", []).extend(res["ambiguous"])
    if args.add:
        entry = {"text": args.add, "type": args.type, "who": args.who or "", "due": args.due or "", "money_or_promise": bool(args.money)}
        added, already = followup.add_todos(root, [entry], datetime.now().strftime("%Y-%m-%d"))
        out["added"] = [{"id": t["id"], "text": t["text"], "state": t["state"]} for t in added]
        if already:
            out["already_listed"] = already
    if changed or out.get("added"):  # the phone's list follows, quietly
        try:
            from daily_pilot.story.push import push_todos_after_change

            push_todos_after_change(root)
        except Exception:
            pass
    if out.get("not_found") or out.get("ambiguous"):
        out["ok"] = False
        out["error"] = "；".join(
            [f"没找到「{r}」" + ("（少于三个字时只认编号）" if len(r) < 3 else "") for r in out.get("not_found") or []]
            + [f"「{a['ref']}」对得上好几件，写清楚一点或用编号" for a in out.get("ambiguous") or []]
        ) + ("。其余的已经改好" if changed else "。什么都没改")
    items = followup.pending_todos(root)
    keys = ("id", "day", "text", "age_days", "state", "due", "note", "money_or_promise", "stale")
    out.update({
        "changed": changed,
        "closed": [c["text"] for c in changed if c["to"] in ("done", "dropped")],
        "open_count": sum(1 for t in items if t["state"] == "open"),
        "counts": followup.counts(items),
        "open": [{**{k: t[k] for k in keys}, "who": t["waits_on"]} for t in items if t["state"] == "open"],
        "items": [{**{k: t[k] for k in keys}, "who": t["waits_on"]} for t in items],
        "hint": "用户说哪件办完了用 --done，不做了用 --drop，还在等别人用 --wait，还没办完用 --open，勾错了用 --undo，"
                "后面跟编号或事项里的几个字。state：open 还要做、waiting 在等别人、ai 交给 AI、maybe 看着办完了等用户点。"
                "对用户只说事情本身，不念编号。",
    })
    if out.get("ambiguous"):
        out["ok"] = False
        out["error"] = "有的几个字对上了不止一件，换成编号或多写几个字再试一次（见 ambiguous）"
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="daily-pilot",
        description="Daily Pilot: 安卓手机控制 + 本地微信记录读取 + 轻量化个人记录与 Obsidian 第二大脑",
    )
    p.add_argument("--version", action="version", version=f"daily-pilot {__version__}")
    p.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON（便于 AI 助手解析）")

    sub = p.add_subparsers(dest="cmd", required=True)

    # --- doctor ---
    sub.add_parser("doctor", help="全项红黄绿体检（OS/ADB/手机/微信/ASR/知识库/Skill/版本）")

    # --- verify (Functional Acceptance Gate) ---
    sp_ver = sub.add_parser("verify", help="真可用通关验收（确保每项功能实际跑通，输出 ready_to_exit 门禁）")
    sp_ver.add_argument("--module", default="all", choices=["all", "phone", "wechat", "asr", "record"])
    sp_ver.add_argument("--serial", default=None)
    sp_ver.add_argument("--require-wireless", action="store_true", help="要求验证拔线后的无线连接")
    sp_ver.add_argument("--require-remote", action="store_true", help="要求验证出门 5G 跨网远程控制（Tailscale）")
    sp_ver.add_argument("--require-published", action="store_true", help="要求验证已跑通至少一次整理发布与知识库检索")
    sp_ver.add_argument("--require-scheduler", action="store_true", help="要求验证后台定时采集已安装")
    sp_ver.add_argument("--no-live-asr", action="store_true", help="跳过真实 MiniMax API 联网探测")

    # --- setup ---
    sp_setup = sub.add_parser("setup", help="初始化与写入配置")
    s_sub = sp_setup.add_subparsers(dest="setup_cmd", required=True)
    s_sub.add_parser("init", help="初始化默认配置文件与知识库骨架")
    s_sub.add_parser("show", help="查看当前配置（密钥自动脱敏）")
    s_apply = s_sub.add_parser("apply", help="由 AI 一次性写入结构化配置 JSON（含密钥）")
    s_apply.add_argument("--json-data", required=True, help="JSON 字符串或 JSON 文件路径")
    s_set = s_sub.add_parser("set", help="快捷修改任意电脑端配置键（支持多组 key=value，自动识别布尔/数字/JSON）")
    s_set.add_argument("pairs", nargs="+", help="例如 record.tick_interval_minutes=15 asr.silence_db=-30")

    # --- skill ---
    sp_skill = sub.add_parser("skill", help="管理并同步全部 4 个 Daily Pilot Skill")
    sk_sub = sp_skill.add_subparsers(dest="skill_cmd", required=True)
    sk_inst = sk_sub.add_parser("install", help="安装/同步 Skill 到检测到的 AI 助手目录")
    sk_inst.add_argument("--target", action="append", default=None, help="指定目标目录（可多次传）")
    sk_inst.add_argument("--symlink", action="store_true", help="优先使用软链")
    sk_sub.add_parser("status", help="检查各 AI 目录中 Skill 的版本同步状态")
    sk_sub.add_parser("detect", help="探测本机已安装的 AI 助手技能目录")

    # --- vault (Obsidian Second Brain) ---
    sp_vault = sub.add_parser("vault", help="Obsidian 第二大脑知识库（claude-obsidian 精简结构）")
    v_sub = sp_vault.add_subparsers(dest="vault_cmd", required=True)
    v_init = v_sub.add_parser("init", help="初始化或安全接入已有 Obsidian 知识库")
    v_init.add_argument("--dir", default=None, help="知识库目录路径（默认 ~/DailyPilotNotes）")
    v_init.add_argument("--mode", default="auto", choices=["auto", "merge", "subvault", "new"], help="接入方式：auto（自动）/ merge（增量挂载已有库，推荐）/ subvault（建独立子库）/ new（全新建库）")
    v_sub.add_parser("detect", help="找出这台电脑上已有的 Obsidian 知识库，并给出不用问用户的默认放法")
    v_sub.add_parser("info", help="查看当前生效的 Obsidian 第二大脑路径与统计（供本机所有 AI Agent 共享查询）")
    v_q = v_sub.add_parser("query", help="检索知识库中的日记、待办、决定与人物")
    v_q.add_argument("keyword", help="关键词")
    v_q.add_argument("--dir", default=None)
    v_co = v_sub.add_parser("install-claude-obsidian", help="可选：一键叠加安装开源 AgriciDaniel/claude-obsidian 完整技能包")
    v_co.add_argument("--target", default=None, help="目标 AI Skill 目录（默认自动探测）")

    # --- phone ---
    sp_phone = sub.add_parser("phone", help="安卓手机接入、装 App 与日常操控")
    ph_sub = sp_phone.add_subparsers(dest="phone_cmd", required=True)
    ph_sub.add_parser("ensure-adb", help="检查并在缺失时自动下载官方 ADB platform-tools")
    ph_sub.add_parser("devices", help="列出当前连接的安卓设备")
    ph_guide = ph_sub.add_parser("guide", help="输出指定手机品牌的开发者选项、非商店安装拦截与保活指引")
    ph_guide.add_argument("--brand", default="xiaomi", choices=["xiaomi", "huawei", "oppo", "vivo", "samsung", "generic"])
    ph_sub.add_parser("permissions-info", help="输出每项安卓权限的透明说明（给了能干嘛 / 不给会怎样）")
    ph_setup = ph_sub.add_parser("setup", help="一键识别手机、下载预编译伴侣 APK、安装并授全套权限")
    ph_setup.add_argument("--apk", default=None)
    ph_setup.add_argument("--serial", default=None)
    ph_setup.add_argument("--chat-preview", default=None, choices=["on", "off"],
                          help="微信、企业微信的新消息记到哪一步：不写=记下是谁发的和每条开头一行；off=从装上那一刻起就只记条数")
    ph_setup.add_argument("--recording", default=None, choices=["on", "off"],
                          help="装好后是否开启全天录音：不写=全新安装时默认开启（同时设 23:00-07:00 夜间一律停录，不看在不在家），"
                               "手机上已装过 App 时重跑不改动现有设置；on=明确开启；off=不开启")
    ph_grant = ph_sub.add_parser("grant", help="重新授予伴侣 App 权限与白名单（默认不授短信权限）")
    ph_grant.add_argument("--serial", default=None)
    ph_grant.add_argument("--brand", default="generic")
    ph_grant.add_argument("--with-sms", action="store_true", help="按需显式授予后台短信读取权限")
    ph_ctl = ph_sub.add_parser("ctl", help="直调伴侣 App 的原生控制方法（ADB 与免 ADB 无线桥接均可用）")
    ph_ctl.add_argument("method", help="例如 selftest / status / health / fix / restart / export_log / timeline / power / files / set_config / config_reset / module / rec / pause / morning / glass / help")
    ph_ctl.add_argument("--arg", default=None, help="纯字符串参数（例如 rec:on、100、20261204）")
    ph_ctl.add_argument("--json-data", default=None, help="JSON 字符串或文件路径（自动 b64 编码传给 set_config/rec 等）")
    ph_ctl.add_argument("--serial", default=None)
    ph_cfg = ph_sub.add_parser("config", help="读取、说明、修改或还原手机 App 的全部配置（一百多项，以手机上的为准）")
    pcfg_sub = ph_cfg.add_subparsers(dest="phone_cfg_cmd", required=True)
    pcfg_sch = pcfg_sub.add_parser("schema", help="自省伴侣 App 全部可配参数表（分组/中文名/类型/默认值/当前生效值）")
    pcfg_sch.add_argument("--group", default="", help="按分组或键名关键词筛选，如 rec / loc / notif / cleanup")
    pcfg_sch.add_argument("--serial", default=None)
    pcfg_get = pcfg_sub.add_parser("get", help="读取伴侣 App 完整配置或单个配置键")
    pcfg_get.add_argument("key", nargs="?", default=None, help="可选键名，如 mod_rec_cfg.bitrate_kbps")
    pcfg_get.add_argument("--serial", default=None)
    pcfg_set = pcfg_sub.add_parser("set", help="修改任意一个或多个伴侣 App 配置键（支持 key=value 或 --json-data）")
    pcfg_set.add_argument("pairs", nargs="*", help="如 mod_rec_cfg.bitrate_kbps=48 mod_loc_cfg.quality=high")
    pcfg_set.add_argument("--json-data", default=None, help="JSON 对象或文件路径（支持点号子键）")
    pcfg_set.add_argument("--serial", default=None)
    pcfg_rst = pcfg_sub.add_parser("reset", help="把一个或多个伴侣 App 配置键恢复为默认值")
    pcfg_rst.add_argument("keys", nargs="+", help="要恢复默认的配置键名")
    pcfg_rst.add_argument("--serial", default=None)
    ph_mod = ph_sub.add_parser("module", help="查看或开关伴侣 App 的模块（rec/loc/notif/calllog/events/care/alerts/morning/cleanup/power/glasses）")
    ph_mod.add_argument("name", nargs="?", default=None, help="模块名（留空=列出全部模块状态）")
    ph_mod.add_argument("state", nargs="?", default=None, choices=["on", "off"], help="on 或 off")
    ph_mod.add_argument("--serial", default=None)
    ph_log = ph_sub.add_parser("app-log", help="读取伴侣 App 内部运行日志（排障用）")
    ph_log.add_argument("--lines", type=int, default=100)
    ph_log.add_argument("--serial", default=None)
    ph_tl = ph_sub.add_parser("timeline", help="读取伴侣 App 内部时间轴事件（位置/通话/录音/配置变更）")
    ph_tl.add_argument("--arg", default="", help="可选过滤参数，如日期或行数")
    ph_tl.add_argument("--serial", default=None)
    ph_pw = ph_sub.add_parser("power", help="读取伴侣 App 分模块耗电统计")
    ph_pw.add_argument("--days", type=int, default=7)
    ph_pw.add_argument("--serial", default=None)
    ph_open = ph_sub.add_parser("open", help="一键打开手机上的任意 App（支持微信/支付宝/飞书/设置等别名、包名或链接）")
    ph_open.add_argument("target", help="应用别名（如 微信/wechat/settings）、包名或 URL")
    ph_open.add_argument("--serial", default=None)
    ph_apps = ph_sub.add_parser("list-apps", help="列出手机已安装可启动应用及包名（支持按关键词过滤）")
    ph_apps.add_argument("--query", default="")
    ph_apps.add_argument("--serial", default=None)
    ph_cur = ph_sub.add_parser("current-app", help="查看手机当前前台正在运行的应用包名与界面")
    ph_cur.add_argument("--serial", default=None)
    ph_lp = ph_sub.add_parser("long-press", help="在指定坐标长按（毫秒，默认 800）")
    ph_lp.add_argument("x", type=int)
    ph_lp.add_argument("y", type=int)
    ph_lp.add_argument("--ms", type=int, default=800)
    ph_lp.add_argument("--serial", default=None)
    ph_ul = ph_sub.add_parser("unlock", help="按需开启的锁屏自动解锁与防锁机校准（默认关闭）")
    ul_sub = ph_ul.add_subparsers(dest="unlock_cmd", required=False)
    ul_sub.add_parser("status", help="查看自动解锁开关状态、配置与安全注意事项")
    ul_cfg = ul_sub.add_parser("config", help="配置并开启/关闭自动解锁（密码仅存本机受保护文件，支持自定义校准脚本）")
    ul_cfg.add_argument("--mode", default="swipe", choices=["swipe", "pin", "password", "pattern", "script"])
    ul_cfg.add_argument("--pin", default=None, help="PIN 或密码（仅存本机 secrets.env，绝不入库）")
    ul_cfg.add_argument("--pattern-y8", type=int, default=None, help="九宫格底行 Y 坐标（参考 1080x2400 为 2000）")
    ul_cfg.add_argument("--pattern-side", default="right", choices=["left", "right"])
    ul_cfg.add_argument("--steps-json", default=None, help="自定义校准步骤 JSON 数组或文件路径（用于 script 模式）")
    ul_cfg.add_argument("--disable", action="store_true", help="关闭自动解锁")
    ul_run = ul_sub.add_parser("run", help="执行一次唤醒并解锁（单次失败立即停止，绝不重试防锁机）")
    ul_run.add_argument("--serial", default=None)
    ul_slp = ul_sub.add_parser("sleep", help="操作完成后立即熄屏重新锁上")
    ul_slp.add_argument("--serial", default=None)
    ph_mir = ph_sub.add_parser("mirror", help="把手机画面投到电脑上（强制：AI 操作手机时必须弹出，开不出来就拒绝操作，只读）：on 重新弹出 / status 看状态 / install 装投屏工具（off 不能关，只有用户手工改配置文件）")
    ph_mir.add_argument("mirror_action", nargs="?", default="status", choices=["status", "on", "off", "install"])
    ph_mir.add_argument("--serial", default=None)
    ph_mir.add_argument("--force", action="store_true", help="install：已经装过也重装")
    ph_look = ph_sub.add_parser("look", help="读取当前屏幕（无障碍树 + 截图 + 跨平台 OCR）")
    ph_look.add_argument("--serial", default=None)
    ph_look.add_argument("--no-ocr", action="store_true")
    ph_look.add_argument("--full", action="store_true", help="改读完整的无障碍树（多花约 4 秒，能看到图标的说明文字）")
    ph_do = ph_sub.add_parser("do", help="一次连做多步（点、输入、滑、按键、等字出现），最后返回一次屏幕")
    ph_do.add_argument("steps", help="JSON 数组，如 '[{\"open\":\"设置\"},{\"click\":\"WLAN\"},{\"wait\":\"已连接\"}]'；也可以是写着它的文件，或写 - 从标准输入读")
    ph_do.add_argument("--serial", default=None)
    ph_shot = ph_sub.add_parser("shot", help="截屏（优先 plfd 快通道）")
    ph_shot.add_argument("--out", default=None)
    ph_shot.add_argument("--serial", default=None)
    ph_tap = ph_sub.add_parser("tap", help="点击坐标或屏幕上的文字（支持位置参数或 --text）")
    ph_tap.add_argument("target_text", nargs="?", default=None, help="可选直接传要点击的文字，等价于 --text")
    ph_tap.add_argument("--x", type=int, default=None)
    ph_tap.add_argument("--y", type=int, default=None)
    ph_tap.add_argument("--text", default=None)
    ph_tap.add_argument("--serial", default=None)
    ph_swipe = ph_sub.add_parser("swipe", help="滑动屏幕")
    ph_swipe.add_argument("x1", type=int)
    ph_swipe.add_argument("y1", type=int)
    ph_swipe.add_argument("x2", type=int)
    ph_swipe.add_argument("y2", type=int)
    ph_swipe.add_argument("--ms", type=int, default=300)
    ph_swipe.add_argument("--serial", default=None)
    ph_type = ph_sub.add_parser("type", help="向当前焦点输入框输入文本")
    ph_type.add_argument("text")
    ph_type.add_argument("--serial", default=None)
    ph_key = ph_sub.add_parser("key", help="发送按键（home/back/enter/power/wakeup）")
    ph_key.add_argument("keycode")
    ph_key.add_argument("--serial", default=None)
    ph_sms = ph_sub.add_parser("sms-codes", help="后台读取最近短信验证码（不打开短信 App）")
    ph_sms.add_argument("--limit", type=int, default=5)
    ph_sms.add_argument("--serial", default=None)
    ph_wl = ph_sub.add_parser("wireless", help="开启双通道无线连接（免 ADB 伴侣无线桥接 + ADB tcpip 5555，拔线/重启不断连）")
    ph_wl.add_argument("--serial", default=None)
    ph_br = ph_sub.add_parser("bridge", help="查看或重新配对免 ADB 伴侣无线桥接（局域网/Tailscale + 32位随机口令 + 无障碍控屏）")
    ph_br.add_argument("action", nargs="?", default="status", choices=["status", "pair"])
    ph_br.add_argument("--serial", default=None)
    ph_rmt = ph_sub.add_parser("remote-setup", help="可选：配通出门 5G 跨网远程控制（Tailscale 双端探测、保活与 5555 连通验证）")
    ph_rmt.add_argument("--serial", default=None)
    ph_rst = ph_sub.add_parser("restore-wireless", help="手机重启后扫描恢复无线调试")
    ph_rst.add_argument("--ip", default=None)
    ph_pull = ph_sub.add_parser("pull", help="安全拉取伴侣 App 录音/定位/通知及系统通话录音（默认不删手机文件）")
    ph_pull.add_argument("--serial", default=None)
    ph_rec = ph_sub.add_parser("rec", help="控制伴侣 App 全天环境录音（on/off/status/start/stop/pause/resume）")
    ph_rec.add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "start", "stop", "pause", "resume"])
    ph_rec.add_argument("--minutes", type=int, default=0, help="暂停/停止/强制录制的分钟数")
    ph_rec.add_argument("--serial", default=None)
    ph_crec = ph_sub.add_parser("call-rec", help="检查手机自带电话/微信通话自动录音状态并给出该品牌开启指引")
    ph_crec.add_argument("--serial", default=None)
    ph_priv = ph_sub.add_parser("privacy", help="查看或配置录音静默时段、在家不录、常去地点与隐私通知屏蔽")
    priv_sub = ph_priv.add_subparsers(dest="privacy_cmd", required=False)
    priv_show = priv_sub.add_parser("show", help="查看当前录音静默时段、家位置/Wi-Fi与地点配置")
    priv_show.add_argument("--serial", default=None)
    priv_set = priv_sub.add_parser("set", help="设置夜间停录时段、把当前位置/Wi-Fi设为家、添加常去地点或屏蔽通知")
    priv_set.add_argument("--night", default=None, help="夜间停录时段，如 23:00-07:00，或传 off 关闭")
    priv_set.add_argument("--night-home-only", default=None, choices=["true", "false"], help="true=夜间只在家停录；false=到点一律停录")
    priv_set.add_argument("--home-here", action="store_true", help="把手机当前定位与当前 Wi-Fi 一键设为「家」")
    priv_set.add_argument("--home-wifi", default=None, help="手动指定家里 Wi-Fi 名称（多个用逗号分隔）")
    priv_set.add_argument("--home-radius", type=int, default=None, help="家的判定半径（米，默认 300）")
    priv_set.add_argument("--add-place", default=None, help="把当前位置/Wi-Fi 添加为常去地点，如 公司:work 或 健身房:known")
    priv_set.add_argument("--skip-notif", default=None, help="屏蔽不记录通知的应用包名（多个用逗号分隔）")
    priv_set.add_argument("--chat-preview", default=None, choices=["on", "off"],
                          help="微信、企业微信的新消息：on=每条记下是谁发的和开头一行（最多 80 字）；off=只记条数")
    priv_set.add_argument("--serial", default=None)

    # --- wechat ---
    sp_wx = sub.add_parser("wechat", help="Windows 本地 PC 微信 4.x 只读聊天记录提取与查询")
    wx_sub = sp_wx.add_subparsers(dest="wechat_cmd", required=True)
    wx_sub.add_parser("detect", help="检测微信 4.x / 3.x 安装状态与依赖")
    wx_setup = wx_sub.add_parser("setup", help="提取微信 4.x 密钥并用 Windows DPAPI 保护保存")
    wx_setup.add_argument("--db-dir", default=None)
    wx_setup.add_argument("--force", action="store_true")
    wx_smoke = wx_sub.add_parser("smoke", help="10 秒闭环验收：只读拉取「文件传输助手」最近消息")
    wx_smoke.add_argument("--hours", type=int, default=24)
    wx_pull = wx_sub.add_parser("pull", help="按时间窗拉取微信聊天记录（零落盘内存解密）")
    wx_pull.add_argument("--hours", type=int, default=24)
    wx_pull.add_argument("--date", default="")
    wx_pull.add_argument("--chat", default="")
    wx_inbox = wx_sub.add_parser("inbox", help="在浏览器里打开本机微信消息和附件")
    wx_inbox.add_argument("--first-run", action="store_true", help="首次设置时自动展示一次")
    wx_inbox.add_argument("--saved-dir", default="", help="从微信预览窗口保存原图的目录")

    # --- audio ---
    sp_audio = sub.add_parser("audio", help="轻量语音切段与转写（默认 MiniMax API）")
    au_sub = sp_audio.add_subparsers(dest="audio_cmd", required=True)
    au_tr = au_sub.add_parser("transcribe", help="转写单个音频文件")
    au_tr.add_argument("file")

    # --- voiceprint ---
    sp_vp = sub.add_parser("voiceprint", help="可选：超轻量免 PyTorch 声纹识别（<80MB CAM++ ONNX，自动标出本人说话）")
    vp_sub = sp_vp.add_subparsers(dest="vp_cmd", required=True)
    vp_sub.add_parser("status", help="查看声纹依赖、28MB 模型与已注册声纹档案")
    vp_sub.add_parser("setup", help="验证轻量依赖并自动下载 28MB CAM++ ONNX 中文声纹模型")
    vp_en = vp_sub.add_parser("enroll", help="从一段 30 秒以上单人语音注册声纹（默认名称「本人」）")
    vp_en.add_argument("file", help="清晰的单人音频路径（m4a/mp3/wav）")
    vp_en.add_argument("--name", default="本人", help="说话人名称（默认 本人）")
    vp_en.add_argument("--append", action="store_true", help="向已有声纹追加一个新场景原型（如轻声/室外）")

    # --- collect ---
    sp_col = sub.add_parser("collect", help="统一单任务后台轻采集（电脑/手机/微信/ASR）")
    sp_col.add_argument("--tick", action="store_true", help="执行一次采集心跳")
    sp_col.add_argument("--install-schedule", action="store_true", help="安装单一后台采集计划任务")
    sp_col.add_argument("--uninstall-schedule", action="store_true", help="卸载后台采集计划任务")
    sp_col.add_argument("--schedule-status", action="store_true", help="查看后台采集计划任务状态")
    sp_col.add_argument("--interval", type=int, default=None, help="采集间隔分钟数（默认 30）")

    # --- record ---
    sp_rec = sub.add_parser("record", help="个人记录素材打包（给 AI 会话整理）与发布到 Obsidian 第二大脑")
    rec_sub = sp_rec.add_subparsers(dest="record_cmd", required=True)
    rec_pack = rec_sub.add_parser("pack", help="打包指定日期全部素材为干净 JSON + Markdown")
    rec_pack.add_argument("--date", default=None, help="YYYY-MM-DD（默认今天）")
    rec_bf = rec_sub.add_parser("backfill", help="首次/补跑回溯最近 N 天（默认 3 天，最多 7 天）采集并逐天打包素材")
    rec_bf.add_argument("--days", type=int, default=3, help="回溯天数（推荐 3，可选 1-7）")
    rec_pub = rec_sub.add_parser("publish", help="将 AI 整理好的结构化日报写入 Obsidian 知识库并生成本地 HTML 时间线")
    rec_pub.add_argument("--input", required=True, help="JSON 字符串或 JSON 文件路径")
    rec_pub.add_argument("--vault", default=None)
    rec_dis = rec_sub.add_parser("dismiss-hint", help="忽略某条整理后的配置优化建议（以后不再重复提醒）")
    rec_dis.add_argument("hint_id", help="建议 ID，例如 rec_night_privacy / voiceprint_self")
    rec_td = rec_sub.add_parser("todos", help="挂着的事（带编号、状态、等了几天）；--done/--drop/--wait/--open/--undo 改状态，--add 记一件")
    rec_td.add_argument("--done", nargs="+", default=None, help="办完了的那几件：编号，或者事项里的几个字")
    rec_td.add_argument("--drop", nargs="+", default=None, help="不做了的那几件（不算办完）")
    rec_td.add_argument("--wait", nargs="+", default=None, help="在等别人的那几件（不算用户自己的待办）")
    rec_td.add_argument("--open", nargs="+", default=None, help="还没办完的那几件（把「可能办完了」「在等」打回「还要做」）")
    rec_td.add_argument("--undo", nargs="+", default=None, help="刚才勾错了：把关掉的那几件恢复成关掉之前的样子")
    rec_td.add_argument("--add", default=None, help="记下一件新的事，例如「周五前把报表发给 [[李姐]]」")
    rec_td.add_argument("--type", default="我要做", choices=["我要做", "在等别人", "交给AI"], help="和 --add 一起用：这件事是谁的")
    rec_td.add_argument("--who", default=None, help="和 --add 一起用：在等谁 / 跟谁有关")
    rec_td.add_argument("--due", default=None, help="和 --add 一起用：期限 YYYY-MM-DD")
    rec_td.add_argument("--money", action="store_true", help="和 --add 一起用：钱进出或答应别人的事（只有用户自己能关）")
    rec_td.add_argument("--by", default="user", choices=["user", "ai"], help="谁改的：用户说的（默认），或接下这件事的 AI 自己办完了")
    rec_pf = rec_sub.add_parser("prefs", help="这位用户对「怎么整理、怎么画」提过的要求，每次整理前都会看到；--add 记一条")
    rec_pf.add_argument("--add", default=None, help="记下一条要求，例如「多写孩子的事」「别写工作细节」「叫我小航」")
    rec_pf.add_argument("--remove", type=int, default=None, help="删掉第几条（从 1 数）")
    rec_sch = rec_sub.add_parser("schedule", help="每日整理的定时：查看是否按时、登记定时方式、或让后台按时拉起你的 AI 助手")
    sch_sub = rec_sch.add_subparsers(dest="schedule_cmd", required=False)
    sch_sub.add_parser("show", help="查看上次整理时间、有没有落下的日子、定时是怎么设的")
    sch_ses = sch_sub.add_parser("session", help="登记：已经用 AI 助手自己的定时/心跳设好了每天整理")
    sch_ses.add_argument("--via", required=True, help="一句话写清怎么定时的，例如「Codex 自动化任务，每天 12:30 和 22:30」")
    sch_auto = sch_sub.add_parser("auto", help="开启后台自动整理：到点（或电脑醒来后）由后台任务运行你的 AI 助手的无界面命令")
    sch_auto.add_argument("--ai-command", required=True, help="你自己的无界面运行命令，例如 `codex exec --skip-git-repo-check --sandbox workspace-write -c sandbox_workspace_write.network_access=true`；整理提示会接在后面，或替换其中的 {prompt}")
    sch_run = sch_sub.add_parser("run", help="现在就按后台自动整理的方式跑一次（实测用；平时由后台任务调用）")
    sch_run.add_argument("--force", action="store_true", help="即使现在不到整理时间也跑")
    sch_sub.add_parser("off", help="取消定时整理的登记")

    # --- story (the daily comic ordinary people read) ---
    story_commands.register(sub)

    # --- pc (remote control computer from Android companion via OpenUU) ---
    sp_pc = sub.add_parser("pc", help="手机远控电脑主机端管理（基于 OpenUU v0.12.3 MIT 原生引擎）")
    pc_sub = sp_pc.add_subparsers(dest="pc_cmd", required=False)
    pc_setup = pc_sub.add_parser("setup", help="一键安装 OpenUU 主机端、写入安全配置、启动并配对到手机")
    pc_setup.add_argument("--pin", default=None, help="指定访问密码 PIN（不传则复用或自动生成）")
    pc_setup.add_argument("--port", type=int, default=39481)
    pc_setup.add_argument("--name", default=None, help="显示在手机上的电脑名称")
    pc_setup.add_argument("--force-install", action="store_true")
    pc_setup.add_argument("--skip-pair", action="store_true")
    pc_setup.add_argument("--serial", default=None)
    pc_inst = pc_sub.add_parser("install", help="下载并安装 OpenUU 主机端（SHA-256 校验）")
    pc_inst.add_argument("--force", action="store_true")
    pc_sub.add_parser("status", help="查看电脑远控主机端运行状态、端口监听与地址")
    pc_sub.add_parser("start", help="后台启动 OpenUU 主机端")
    pc_sub.add_parser("stop", help="停止 OpenUU 主机端")
    pc_pair = pc_sub.add_parser("pair", help="把当前电脑的局域网/Tailscale 地址、设备码与密码配对到手机 App")
    pc_pair.add_argument("--name", default=None)
    pc_pair.add_argument("--port", type=int, default=39481)
    pc_pair.add_argument("--serial", default=None)
    pc_link = pc_sub.add_parser("link", help="电脑上打开一个二维码，手机扫一下就连上（也给一条可以粘贴的链接）")
    pc_link.add_argument("--no-open", action="store_true", help="不打开浏览器，只给出链接和页面地址")
    pc_link.add_argument("--text", action="store_true", help="在终端里画出二维码")
    pc_link.add_argument("--check", action="store_true", help="看上一个二维码有没有手机连上")
    pc_hub = pc_sub.add_parser("hub", help="管理 AI 指挥台轻量化文本枢纽服务（默认端口 18766）")
    hub_sub = pc_hub.add_subparsers(dest="hub_cmd", required=False)
    hub_sub.add_parser("status", help="查看 AI Hub 状态与检测到的桌面 AI")
    hub_start = hub_sub.add_parser("start", help="启动 AI Hub（macOS 默认安装常驻 LaunchAgent）")
    hub_start.add_argument("--port", type=int, default=None)
    hub_start.add_argument("--no-service", action="store_true", help="使用普通后台进程而非 LaunchAgent")
    hub_sub.add_parser("stop", help="停止 AI Hub（下次登录电脑还会自己启动）")
    hub_sub.add_parser("uninstall-service", help="停止 AI Hub，以后也不再自己启动")
    hub_sub.add_parser("open-firewall", help="Windows：让手机能连进来（会弹一次系统确认）")
    hub_perm = hub_sub.add_parser("permissions", help="Mac：AI Hub 有没有「辅助功能」和「屏幕录制」权限")
    hub_perm.add_argument("--ask", action="store_true", help="缺的让系统弹窗问用户（人要在电脑前）")
    hub_inst = hub_sub.add_parser("install-service", help="开机自动运行，掉了自动拉起（Mac、Windows）")
    hub_inst.add_argument("--port", type=int, default=None)
    hub_sub.add_parser("rotate-token", help="换一个 AI Hub 访问令牌：旧的立刻失效，手机要重新配对")
    hub_apps = hub_sub.add_parser("apps", help="电脑上开着哪些 AI 软件；加上或隐藏一个")
    hub_apps.add_argument("--show", default="", metavar="软件", help="让手机上出现这个软件（自动没认出来的，或之前隐藏的）")
    hub_apps.add_argument("--hide", default="", metavar="软件", help="手机上不要这个软件")
    hub_check = hub_sub.add_parser("check", help="看一个 AI 软件认得对不对（说明见 docs/ANY_AGENT.md）")
    hub_check.add_argument("app", help="短名、软件名或程序标识")
    hub_check.add_argument("--send", action="store_true", help="再新建一个对话，发两句测试：收发、切换、停止都试一遍（会用掉一点额度）")
    hub_tree = hub_sub.add_parser("tree", help="把软件窗口里的控件列成文字，找没认出来的那个")
    hub_tree.add_argument("app")
    hub_tree.add_argument("--part", default="", choices=["", "box", "list", "messages"], help="只看输入框一带、对话列表或消息区")
    hub_tree.add_argument("--find", nargs="+", default=[], metavar="正则", help="只列名字、类名、id 里有这些字的；写几个就找几个")
    hub_tree.add_argument("--lines", type=int, default=160)
    hub_fix = hub_sub.add_parser("fix", help="写一条修正，马上再看一遍；运行中的 AI Hub 立即生效")
    hub_fix.add_argument("app")
    hub_fix.add_argument("--part", default="", help="composer、send、stop、new、conversation、transcript、user、assistant、ignore、model")
    for key, told in (("name", "控件的名字"), ("class", "类名"), ("id", "id"), ("hint", "空框里的提示语"), ("under", "它外面某一层的类名、id 或名字"), ("kind", "button、link、input、group……")):
        hub_fix.add_argument(f"--{key}", dest=f"rule_{key}", default="", metavar="正则" if key != "kind" else "种类", help=told)
    hub_fix.add_argument("--nth", type=int, default=None, help="有好几个时取第几个，-1 是最后一个")
    hub_fix.add_argument("--clear", action="store_true", help="去掉这一项的修正，回到通用规则")
    hub_fix.add_argument("--word", action="append", default=[], metavar="类=词", help="给词表加一个词，例如 send=发射")
    hub_fix.add_argument("--send-by", default="", choices=["", "button", "return", "mod+return", "click"], help="这个软件用什么发送")
    hub_submit = hub_sub.add_parser("submit", help="把修正和一份去掉全部内容的界面样本提交给项目")
    hub_submit.add_argument("app", nargs="?", default="")
    hub_submit.add_argument("--yes", action="store_true", help="用户同意提交（以后修好自动提交）")
    hub_submit.add_argument("--never", action="store_true", help="用户不同意提交")
    hub_submit.add_argument("--dry", action="store_true", help="只存在本机，不提交")
    hub_serve = hub_sub.add_parser("serve", help="前台运行 AI Hub（供 LaunchAgent 或调试使用）")
    hub_serve.add_argument("--host", default="0.0.0.0")
    hub_serve.add_argument("--port", type=int, default=None)

    # --- retention (phone confirm + PC auto-cleanup after organize) ---
    sp_ret = sub.add_parser("retention", help="手机拉取确认删除与电脑整理后自动清理过期原料（永不删知识库/时间线/文字稿）")
    ret_sub = sp_ret.add_subparsers(dest="retention_cmd", required=False)
    ret_st = ret_sub.add_parser("status", help="查看当前保留策略、占用空间、待清理预览及手机 Cleanup 状态")
    ret_st.add_argument("--no-phone", action="store_true", help="跳过查询手机端 Cleanup 状态")
    ret_st.add_argument("--serial", default=None)
    ret_run = ret_sub.add_parser("run", help="立即执行一次安全清理（支持 --dry-run 预览）")
    ret_run.add_argument("--dry-run", action="store_true", help="只预览会删什么、留什么，不真正删除")
    ret_run.add_argument("--no-phone", action="store_true", help="只清理电脑端，不向手机发 confirm 回执")
    ret_run.add_argument("--serial", default=None)
    ret_cfg = ret_sub.add_parser("config", help="灵活修改任意手机/电脑自动清理与保留天数规则（0=永不删）")
    ret_cfg.add_argument("--audio-days", type=int, default=None, help="电脑端已转写原始录音保留天数（默认 15，0=不删）")
    ret_cfg.add_argument("--raw-phone-days", type=int, default=None, help="电脑端手机原始通知/事件/时间轴保留天数（默认 15，0=不删）")
    ret_cfg.add_argument("--wechat-days", type=int, default=None, help="电脑端微信导出中间快照保留天数（默认 15，0=不删；永不碰微信原库）")
    ret_cfg.add_argument("--pc-days", type=int, default=None, help="电脑前台活动原始日志保留天数（默认 30，0=不删）")
    ret_cfg.add_argument("--bundle-days", type=int, default=None, help="每日整理中间素材包保留天数（默认 15，0=不删）")
    ret_cfg.add_argument("--phone-unconfirmed-days", type=int, default=None, help="手机端未确认文件兜底保留天数（默认 30）")
    ret_cfg.add_argument("--phone-min-free-gb", type=float, default=None, help="手机剩余空间低于多少 GB 触发紧急清理（默认 20）")
    ret_cfg.add_argument("--auto-on-publish", choices=["on", "off"], default=None, help="整理发布日报后是否自动清理电脑过期原料")
    ret_cfg.add_argument("--auto-on-tick", choices=["on", "off"], default=None, help="定时采集是否每天兜底清理一次")
    ret_cfg.add_argument("--phone-confirm", choices=["on", "off"], default=None, help="拉取手机文件后是否自动发 SHA-256 确认回执")
    ret_cfg.add_argument("--phone-cleanup", choices=["on", "off"], default=None, help="手机伴侣 App 清理模块是否真删（关闭则仅 dry_run）")
    ret_cfg.add_argument("--require-published", choices=["on", "off"], default=None, help="仅清理已发布日报日期的原料（默认 on，防误删）")
    ret_cfg.add_argument("--require-transcribed", choices=["on", "off"], default=None, help="仅清理已有文字稿的录音（默认 on，防误删）")
    ret_cfg.add_argument("--serial", default=None)
    ret_cf = ret_sub.add_parser("confirm-phone", help="手动向手机发送已拉取文件的大小+SHA256 确认回执（ADB/无线桥接通用）")
    ret_cf.add_argument("--serial", default=None)
    ret_sp = ret_sub.add_parser("sync-phone", help="立即把保留/清理配置同步到手机伴侣 App")
    ret_sp.add_argument("--serial", default=None)

    # --- tier ---
    sp_tier = sub.add_parser("tier", help="看这台电脑适合简单档还是完整档、现在用的是哪档；tier set auto|simple|full 切换")
    tier_sub = sp_tier.add_subparsers(dest="tier_cmd")
    tier_set = tier_sub.add_parser("set", help="指定档位（auto：装过完整档就用完整档，否则简单档）")
    tier_set.add_argument("value", choices=["auto", "simple", "full"])

    # --- full tier (engine/full.py; main() hands everything after "full" to it untouched) ---
    sp_full = sub.add_parser("full", help="完整档：手机全天录音、电脑、微信、通话每天整理两次（daily-pilot full --help 看它的命令）", add_help=False)
    sp_full.add_argument("rest", nargs=argparse.REMAINDER)

    # --- check-update (fast Ego-style check shortcut) ---
    sp_chk = sub.add_parser("check-update", help="快速检查 Daily Pilot（代码/Skill/手机 App）是否有新版本（更新本身是后台自动做的，不用你手动）")
    sp_chk.add_argument("--force", action="store_true", help="忽略 12 小时缓存，立即联网检查")
    sp_chk.add_argument("--manifest-url", default=None)

    # --- update ---
    sp_upd = sub.add_parser("update", help="检查更新或一键整体更新（代码 + 依赖 + 全部 Skill + 配置迁移 + APK/plfd）")
    sp_upd.add_argument("--check", action="store_true", help="立即联网检查最新版本（不执行更新）")
    sp_upd.add_argument("--check-bg", action="store_true", help=argparse.SUPPRESS)
    sp_upd.add_argument("--dry-run", action="store_true", help="只预览更新计划，不落盘")
    sp_upd.add_argument("--manifest-url", default=None, help="自定义 release-manifest.json URL 或本地路径")
    sp_upd.add_argument("--skip-code", action="store_true", help="跳过代码更新，仅同步 Skill/依赖/APK")
    sp_upd.add_argument("--no-phone", action="store_true", help="不尝试向当前手机推送 APK")

    return p


class _BadJson(ValueError):
    """What was given as JSON is neither JSON nor a file with some."""


def _load_json_arg(raw: str) -> Any:
    try:
        p = Path(raw).expanduser()
        is_file = p.is_file()
    except (OSError, ValueError, RuntimeError):  # a long inline JSON is "a file name too long" to the system
        is_file = False
    try:
        return json.loads(read_text_any(p) if is_file else raw.lstrip("\ufeff"))
    except ValueError as exc:
        if is_file:
            raise _BadJson(f"{p} 里的内容不是合法的 JSON：{exc}") from exc
        if raw.lstrip()[:1] in "{[":
            raise _BadJson(f"不是合法的 JSON：{exc}。命令行会吃掉引号（Windows 上尤其容易），最稳的办法是写进一个 .json 文件，把文件路径给我") from exc
        raise _BadJson(f"没有这个文件，也不是 JSON：{raw[:120]}") from exc


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except phone_mirror.MirrorRequired as exc:      # the phone's picture could not be shown on the computer: the operation was not done
        res = exc.result
        return _emit({"ok": False, "code": "ERR_MIRROR_REQUIRED", "error": str(res.get("message", "")), "reason": res.get("reason", ""),
                      "fix": res.get("fix", ""), "mirror": res}, True, skip_update_notice=True, skip_organize_notice=True)
    except _BadJson as exc:
        return _emit({"ok": False, "code": "ERR_BAD_JSON", "error": str(exc)}, True, skip_update_notice=True, skip_organize_notice=True)


def _main(argv: list[str] | None = None) -> int:
    utf8_stdio()
    quiet_children()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    lead = [a for a in raw_argv if a != "--json"][:1]
    if lead == ["full"]:                               # the full tier has its own command line, --json included
        from daily_pilot.full_tier import run_cli

        i = raw_argv.index("full")
        rest = raw_argv[i + 1:]
        if "--json" in raw_argv[:i] and "--json" not in rest:     # `daily-pilot --json full jobs` = `daily-pilot full jobs --json`
            rest.append("--json")
        return run_cli(rest)
    as_json_flag = "--json" in raw_argv
    cleaned_argv = [a for a in raw_argv if a != "--json"]
    parser = build_parser()
    args = parser.parse_args(cleaned_argv)
    as_json = bool(args.as_json) or as_json_flag

    # Background silent update cache refresh (never prints anything)
    if args.cmd == "update" and args.check_bg:
        from daily_pilot.autoupdate import run_background

        run_background(manifest_url=args.manifest_url)      # refreshes the version cache, then updates when something is pending
        return 0

    if args.cmd == "doctor":
        return _emit(run_doctor(), as_json, skip_update_notice=True)

    if args.cmd == "verify":
        return _emit(
            run_verify(
                module=args.module,
                serial=args.serial,
                require_wireless=args.require_wireless,
                require_remote=args.require_remote,
                require_published_note=args.require_published,
                require_scheduler=args.require_scheduler,
                live_asr=not args.no_live_asr,
            ),
            as_json,
        )

    if args.cmd == "setup":
        if args.setup_cmd == "init":
            m = migrate_config()
            v = init_vault()
            return _emit({"ok": True, "config": m, "vault": v}, as_json)
        if args.setup_cmd == "show":
            return _emit({"ok": True, **show_redacted_config()}, as_json)
        if args.setup_cmd == "apply":
            data = _load_json_arg(args.json_data)
            return _emit(apply_answers(data), as_json)
        if args.setup_cmd == "set":
            try:
                updates = parse_kv_pairs(args.pairs)
            except ValueError as exc:
                return _emit({"ok": False, "error": str(exc)}, as_json)
            return _emit(apply_answers(updates), as_json)

    if args.cmd == "skill":
        if args.skill_cmd == "install":
            try:
                result = install_skills(targets=args.target, prefer_symlink=args.symlink)
            except (OSError, ValueError) as exc:
                return _emit({"ok": False, "error": str(exc)}, as_json, skip_update_notice=True)
            return _emit(result, as_json)
        if args.skill_cmd == "status":
            return _emit({"ok": True, **check_skills_status()}, as_json)
        if args.skill_cmd == "detect":
            return _emit({"ok": True, "assistants": discover_ai_skill_roots()}, as_json)

    if args.cmd == "vault":
        if args.vault_cmd == "init":
            return _emit(init_vault(args.dir, mode=args.mode), as_json)
        if args.vault_cmd == "info":
            return _emit(vault_info(), as_json)
        if args.vault_cmd == "detect":
            return _emit(detect_vaults(), as_json)
        if args.vault_cmd == "query":
            return _emit(query_vault(args.keyword, vault_dir=args.dir), as_json)
        if args.vault_cmd == "install-claude-obsidian":
            return _emit(install_claude_obsidian(target_skill_dir=args.target), as_json)

    if args.cmd == "phone":
        if args.phone_cmd == "ensure-adb":
            return _emit(ensure_adb(auto_download=True), as_json)
        if args.phone_cmd == "devices":
            return _emit({"ok": True, "devices": list_connected_devices()}, as_json)
        if args.phone_cmd == "guide":
            return _emit({"ok": True, "brand": args.brand, "guide": get_brand_guide(args.brand)}, as_json)
        if args.phone_cmd == "permissions-info":
            return _emit({
                "ok": True,
                "security_note": "所有数据均保存在用户自己的手机与电脑本地；免 ADB 无线桥接仅在写入 32 位随机配对口令后启用，并严格拒绝公网来源，仅允许局域网与 Tailscale 私网访问。",
                "permissions": PERMISSION_EXPLAINER,
            }, as_json)
        if args.phone_cmd == "setup":
            adb_res = ensure_adb(auto_download=True)
            if not adb_res.get("ok"):
                return _emit(adb_res, as_json)
            _mirror_for_setup(args.serial)  # the phone's screen is up on the computer while the AI taps through the install
            return _emit_phone(install_apk(
                apk_path=args.apk,
                serial=args.serial,
                chat_preview=None if args.chat_preview is None else args.chat_preview == "on",
                enable_recording=None if args.recording is None else args.recording == "on",
                recording_on_fresh=args.recording is None,
            ), as_json)
        if args.phone_cmd == "grant":
            return _emit(grant_permissions(serial=args.serial, brand_key=args.brand, include_sms=True if args.with_sms else None), as_json)
        if args.phone_cmd == "ctl":
            payload = _load_json_arg(args.json_data) if args.json_data else None
            return _emit(ctl_call(args.method, payload=payload, raw_arg=args.arg, serial=args.serial), as_json)
        if args.phone_cmd == "config":
            if args.phone_cfg_cmd == "schema":
                return _emit(companion_config_schema(serial=args.serial, group_filter=args.group), as_json)
            if args.phone_cfg_cmd == "get":
                return _emit(companion_config_get(key=args.key, serial=args.serial), as_json)
            if args.phone_cfg_cmd == "set":
                updates: dict[str, Any] = {}
                if args.json_data:
                    updates.update(_load_json_arg(args.json_data))
                if args.pairs:
                    try:
                        updates.update(parse_kv_pairs(args.pairs))
                    except ValueError as exc:
                        return _emit({"ok": False, "error": str(exc)}, as_json)
                return _emit(companion_config_set(updates, serial=args.serial), as_json)
            if args.phone_cfg_cmd == "reset":
                return _emit(companion_config_reset(args.keys, serial=args.serial), as_json)
        if args.phone_cmd == "module":
            return _emit(companion_module(name=args.name, state=args.state, serial=args.serial), as_json)
        if args.phone_cmd == "app-log":
            return _emit(ctl_call("export_log", raw_arg=str(args.lines), serial=args.serial), as_json)
        if args.phone_cmd == "timeline":
            return _emit(ctl_call("timeline", raw_arg=args.arg or None, serial=args.serial), as_json)
        if args.phone_cmd == "power":
            return _emit(ctl_call("power", raw_arg=str(args.days), serial=args.serial), as_json)
        if args.phone_cmd == "mirror":
            return _emit(_mirror_cmd(args), as_json)
        if args.phone_cmd == "open":
            return _emit_phone(open_app(args.target, serial=args.serial), as_json)
        if args.phone_cmd == "list-apps":
            return _emit(list_apps(query=args.query, serial=args.serial), as_json)
        if args.phone_cmd == "current-app":
            return _emit(current_app(serial=args.serial), as_json)
        if args.phone_cmd == "long-press":
            return _emit_phone(long_press(args.x, args.y, duration_ms=args.ms, serial=args.serial), as_json)
        if args.phone_cmd == "unlock":
            if not args.unlock_cmd or args.unlock_cmd == "status":
                return _emit(unlock_status(), as_json)
            if args.unlock_cmd == "config":
                steps = None
                if args.steps_json:
                    steps = _load_json_arg(args.steps_json)
                return _emit(
                    configure_unlock(
                        mode=args.mode,
                        pin=args.pin,
                        pattern_y8=args.pattern_y8,
                        pattern_side=args.pattern_side,
                        steps=steps,
                        disable=args.disable,
                    ),
                    as_json,
                )
            if args.unlock_cmd == "run":
                return _emit_phone(ensure_unlocked(serial=args.serial), as_json)
            if args.unlock_cmd == "sleep":
                return _emit_phone(sleep_screen(serial=args.serial), as_json)
        if args.phone_cmd == "look":
            return _emit_phone(look_screen(serial=args.serial, with_ocr=not args.no_ocr, full=args.full), as_json)
        if args.phone_cmd == "do":
            try:
                steps = _load_json_arg(sys.stdin.read() if args.steps == "-" else args.steps)
            except ValueError as exc:
                return _emit({"ok": False, "code": "ERR_BAD_STEPS", "error": f"步骤没读懂：{exc}"}, as_json)
            return _emit_phone(do_steps(steps, serial=args.serial), as_json)
        if args.phone_cmd == "shot":
            return _emit_phone(take_screenshot(serial=args.serial, out_path=args.out), as_json)
        if args.phone_cmd == "tap":
            t_query = args.text or args.target_text
            if t_query:
                return _emit_phone(tap_text(t_query, serial=args.serial), as_json)
            if args.x is not None and args.y is not None:
                return _emit_phone(tap_xy(args.x, args.y, serial=args.serial), as_json)
            return _emit({"ok": False, "error": "请传入文字（如 `tap 取消` 或 `--text 取消`）或 `--x <X> --y <Y>`"}, as_json)
        if args.phone_cmd == "swipe":
            return _emit_phone(swipe(args.x1, args.y1, args.x2, args.y2, args.ms, serial=args.serial), as_json)
        if args.phone_cmd == "type":
            return _emit_phone(input_text(args.text, serial=args.serial), as_json)
        if args.phone_cmd == "key":
            return _emit_phone(press_key(args.keycode, serial=args.serial), as_json)
        if args.phone_cmd == "sms-codes":
            return _emit(read_sms_codes(limit=args.limit, serial=args.serial), as_json)
        if args.phone_cmd == "wireless":
            return _emit(enable_wireless(serial=args.serial), as_json)
        if args.phone_cmd == "bridge":
            if args.action == "pair":
                return _emit(pair_bridge_via_adb(serial=args.serial), as_json)
            return _emit({k: v for k, v in bridge_ping().items() if k != "token"}, as_json)   # the token stays off screens and logs
        if args.phone_cmd == "remote-setup":
            return _emit(setup_phone_remote_tailscale(serial=args.serial), as_json)
        if args.phone_cmd == "restore-wireless":
            return _emit(restore_wireless_after_reboot(ip=args.ip), as_json)
        if args.phone_cmd == "pull":
            return _emit(pull_companion_data(serial=args.serial), as_json)
        if args.phone_cmd == "rec":
            return _emit(rec_control(action=args.action, minutes=args.minutes, serial=args.serial), as_json)
        if args.phone_cmd == "call-rec":
            return _emit(call_rec_status(serial=args.serial), as_json)
        if args.phone_cmd == "privacy":
            if not args.privacy_cmd or args.privacy_cmd == "show":
                return _emit(get_privacy_settings(serial=args.serial), as_json)
            if args.privacy_cmd == "set":
                nho = None if args.night_home_only is None else (args.night_home_only == "true")
                return _emit(
                    configure_privacy(
                        serial=args.serial,
                        night_range=args.night,
                        night_home_only=nho,
                        home_here=args.home_here,
                        home_wifi=args.home_wifi,
                        home_radius=args.home_radius,
                        add_place=args.add_place,
                        skip_notif_pkg=args.skip_notif,
                        chat_preview=None if args.chat_preview is None else args.chat_preview == "on",
                    ),
                    as_json,
                )

    if args.cmd == "wechat":
        if args.wechat_cmd == "detect":
            return _emit({"ok": True, "deps": check_wechat_deps(), "installations": detect_wechat_installations()}, as_json)
        if args.wechat_cmd == "setup":
            return _emit(extract_windows_keys(db_dir=args.db_dir, force=args.force), as_json)
        if args.wechat_cmd == "smoke":
            return _emit(smoke_test_filehelper(hours=args.hours), as_json)
        if args.wechat_cmd == "pull":
            return _emit(pull_wechat(hours=args.hours, chat_filter=args.chat, date_str=args.date), as_json)
        if args.wechat_cmd == "inbox":
            from daily_pilot.wechat.inbox import open_inbox

            return _emit(open_inbox(first_run=args.first_run, saved_dir=args.saved_dir), as_json)

    if args.cmd == "audio":
        if args.audio_cmd == "transcribe":
            return _emit(transcribe_audio(args.file), as_json)

    if args.cmd == "voiceprint":
        if args.vp_cmd == "status":
            return _emit(voiceprint_status(), as_json)
        if args.vp_cmd == "setup":
            return _emit(setup_voiceprint(), as_json)
        if args.vp_cmd == "enroll":
            return _emit(enroll_voiceprint(args.file, name=args.name, append=args.append), as_json)

    if args.cmd == "tier":
        from daily_pilot import tiers

        if args.tier_cmd == "set":
            return _emit(tiers.set_tier(args.value), as_json)
        return _emit(tiers.assess(), as_json)

    if args.cmd == "collect":
        if args.install_schedule:
            return _emit(install_scheduler(args.interval), as_json)
        if args.uninstall_schedule:
            return _emit(uninstall_scheduler(), as_json)
        if args.schedule_status:
            return _emit({"ok": True, **scheduler_status()}, as_json)
        return _emit(run_collect_tick(), as_json)

    if args.cmd == "record":
        if args.record_cmd == "pack":
            return _emit(pack_day_bundle(args.date), as_json)
        if args.record_cmd == "backfill":
            return _emit(backfill_recent_days(args.days), as_json)
        if args.record_cmd == "publish":
            data = _load_json_arg(args.input)
            return _emit(publish_daily_record(data, vault_dir=args.vault), as_json)
        if args.record_cmd in ("todos", "prefs"):
            from daily_pilot.record import followup
            from daily_pilot.record.vault import get_vault_dir

            root = get_vault_dir()
            if args.record_cmd == "todos":
                return _emit(_record_todos(root, args), as_json)
            if args.add:
                return _emit(followup.add_pref(root, args.add), as_json)
            if args.remove:
                return _emit(followup.remove_pref(root, args.remove), as_json)
            return _emit({"ok": True, "preferences": followup.read_prefs(root)}, as_json)
        if args.record_cmd == "dismiss-hint":
            return _emit(dismiss_optimization_hint(args.hint_id), as_json)
        if args.record_cmd == "schedule":
            from daily_pilot.record import organize

            scmd = args.schedule_cmd or "show"
            if scmd == "show":
                return _emit(organize.organize_status(), as_json, skip_organize_notice=True)
            if scmd == "session":
                return _emit(organize.register_session_schedule(args.via), as_json)
            if scmd == "auto":
                return _emit(organize.register_auto_schedule(args.ai_command), as_json)
            if scmd == "run":
                return _emit(organize.run_auto_organize(force=bool(args.force)), as_json, skip_organize_notice=True)
            if scmd == "off":
                return _emit(organize.clear_schedule(), as_json)

    if args.cmd == "story":
        return _emit(story_commands.handle(args), as_json)

    if args.cmd == "pc":
        from daily_pilot.pc import (
            install_openuu_host,
            pair_with_phone,
            pc_status,
            setup_pc_remote,
            start_openuu_host,
            stop_openuu_host,
        )

        pcmd = args.pc_cmd or "status"
        if pcmd == "status":
            return _emit(pc_status(), as_json)
        if pcmd == "install":
            return _emit(install_openuu_host(force=bool(args.force)), as_json)
        if pcmd == "start":
            return _emit(start_openuu_host(), as_json)
        if pcmd == "stop":
            return _emit(stop_openuu_host(), as_json)
        if pcmd == "pair":
            return _emit(pair_with_phone(serial=args.serial, host_name=args.name, port=args.port), as_json)
        if pcmd == "link":
            from daily_pilot.pc.link import pc_link, pc_link_check, print_code

            if args.check:
                return _emit(pc_link_check(), as_json)
            made = pc_link(open_page=not (args.no_open or args.text))
            if args.text and made.get("ok") and not as_json:
                print_code(made["link"])
            elif args.text and made.get("ok"):
                from daily_pilot.hub.invite import qr_text

                made["qr_text"] = qr_text(made["link"]).split("\n")
            return _emit(made, as_json)
        if pcmd == "hub":
            from daily_pilot.hub.daemon import hub_port, hub_status, install_service, rotate_token, start_hub, stop_hub
            from daily_pilot.hub.server import run_server_forever

            hcmd = args.hub_cmd or "status"
            if hcmd == "status":
                return _emit(hub_status(), as_json)
            if hcmd == "start":
                return _emit(start_hub(port=args.port, use_service=not bool(args.no_service)), as_json)
            if hcmd in ("stop", "uninstall-service"):
                return _emit(stop_hub(for_good=hcmd != "stop"), as_json)
            if hcmd == "open-firewall":
                from daily_pilot.hub.daemon import open_firewall

                return _emit(open_firewall(), as_json)
            if hcmd == "install-service":
                return _emit(install_service(port=args.port), as_json)
            if hcmd == "permissions":
                from daily_pilot.hub.daemon import permissions

                return _emit(permissions(ask=args.ask), as_json)
            if hcmd == "rotate-token":
                return _emit(rotate_token(), as_json)
            if hcmd in ("apps", "check", "tree", "fix", "submit"):
                return _hub_agent_cmd(args, hcmd, as_json)
            if hcmd == "serve":
                run_server_forever(host=args.host, port=int(args.port or hub_port()))
                return 0
        if pcmd == "setup":
            return _emit(
                setup_pc_remote(
                    pin=args.pin,
                    port=args.port,
                    host_name=args.name,
                    force_install=bool(args.force_install),
                    serial=args.serial,
                    skip_pair=bool(args.skip_pair),
                ),
                as_json,
            )

    if args.cmd == "retention":
        rcmd = args.retention_cmd or "status"
        if rcmd == "status":
            return _emit(
                retention_status(
                    include_phone=not getattr(args, "no_phone", False),
                    serial=getattr(args, "serial", None),
                ),
                as_json,
            )
        if rcmd == "run":
            return _emit(
                run_full_retention(
                    dry_run=bool(args.dry_run),
                    include_phone=not bool(args.no_phone),
                    serial=args.serial,
                ),
                as_json,
            )
        if rcmd == "confirm-phone":
            return _emit(confirm_pulled_phone_files(serial=args.serial), as_json)
        if rcmd == "sync-phone":
            return _emit(sync_phone_cleanup_config(serial=args.serial), as_json)
        if rcmd == "config":
            updates: dict[str, Any] = {}
            mapping = [
                ("audio_days", "retention.audio_keep_days"),
                ("raw_phone_days", "retention.raw_phone_keep_days"),
                ("wechat_days", "retention.wechat_raw_keep_days"),
                ("pc_days", "retention.pc_raw_keep_days"),
                ("bundle_days", "retention.bundle_keep_days"),
                ("phone_unconfirmed_days", "retention.phone_unconfirmed_days"),
                ("phone_min_free_gb", "retention.phone_min_free_gb"),
            ]
            for attr, key in mapping:
                val = getattr(args, attr, None)
                if val is not None:
                    updates[key] = val
            bool_mapping = [
                ("auto_on_publish", "retention.auto_cleanup_on_publish"),
                ("auto_on_tick", "retention.auto_cleanup_on_tick"),
                ("phone_confirm", "retention.phone_confirm_after_pull"),
                ("phone_cleanup", "retention.phone_cleanup_enabled"),
                ("require_published", "retention.require_published_before_delete"),
                ("require_transcribed", "retention.require_transcribed_audio"),
            ]
            for attr, key in bool_mapping:
                val = getattr(args, attr, None)
                if val is not None:
                    updates[key] = (val == "on")
            applied = apply_answers(updates) if updates else {"ok": True, "unchanged": True}
            phone_sync = sync_phone_cleanup_config(serial=args.serial) if any(
                k.startswith("retention.phone_") for k in updates
            ) else {"skipped": True}
            return _emit({"ok": True, "updated": updates, "config": applied, "phone_sync": phone_sync}, as_json)

    if args.cmd == "check-update":
        if args.force:
            refreshed = refresh_cache(manifest_url=args.manifest_url, timeout=6.0)
            notice = get_update_notice(allow_bg_refresh=False)
            return _emit(
                {
                    "ok": refreshed.get("ok", False),
                    "current_version": __version__,
                    "update_available": bool(notice and notice.get("update_available")),
                    "update_notice": notice,
                    "cache": refreshed,
                },
                as_json,
                skip_update_notice=True,
            )
        notice = get_update_notice(allow_bg_refresh=True)
        return _emit(
            {
                "ok": True,
                "current_version": __version__,
                "update_available": bool(notice and notice.get("update_available")),
                "update_notice": notice,
            },
            as_json,
            skip_update_notice=True,
        )

    if args.cmd == "update":
        if args.check:
            refreshed = refresh_cache(manifest_url=args.manifest_url, timeout=8.0)
            notice = get_update_notice(allow_bg_refresh=False)
            return _emit(
                {"ok": refreshed.get("ok", False), "cache": refreshed, "update_notice": notice},
                as_json,
                skip_update_notice=True,
            )
        from daily_pilot.autoupdate import run_locked

        def _manual() -> dict[str, Any]:
            return run_full_update(
                manifest_url=args.manifest_url,
                dry_run=args.dry_run,
                skip_code=args.skip_code,
                push_phone=not args.no_phone,
            )

        return _emit(_manual() if args.dry_run else run_locked(_manual), as_json, skip_update_notice=True)

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
