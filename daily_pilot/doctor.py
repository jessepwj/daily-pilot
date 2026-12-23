"""Structured green/yellow/red diagnostics for humans and AI assistants."""

from __future__ import annotations

import platform
import sys
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.audio.ffmpeg_util import find_ffmpeg
from daily_pilot.config import config_path, load_config, load_devices, load_secrets
from daily_pilot.phone.adb import find_adb, list_connected_devices
from daily_pilot.scheduler import scheduler_status
from daily_pilot.skill_sync import check_skills_status, discover_ai_skill_roots
from daily_pilot.version_check import get_update_notice
from daily_pilot.wechat.dpapi import load_keys
from daily_pilot.wechat.keys import check_wechat_deps, detect_wechat_installations


def _item(name: str, level: str, summary: str, fix: str = "", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"name": name, "level": level, "summary": summary}
    if fix:
        d["fix"] = fix
    if extra:
        d["extra"] = extra
    return d


def _remote_control() -> dict[str, Any]:
    """The phone's "computer" page: is the service up, and which AI apps does it get on with?"""
    from daily_pilot.hub import agent_tool, apps
    from daily_pilot.hub.adapters import AnyAppAdapter
    from daily_pilot.hub.daemon import _local_ping, hub_status, permissions

    st = hub_status()
    if not st["token_configured"] and not st["listening"]:
        return _item("remote_control", "green", "没开「在手机上用电脑里的 AI」（想要时运行 `daily-pilot pc hub start`）")
    if not st["listening"]:
        return _item("remote_control", "red", "手机连不上电脑里的 AI：AI Hub 没在运行", fix="运行 `daily-pilot pc hub start`；起不来看日志 " + st["log_file"])
    may = permissions()
    if may.get("missing"):
        return _item("remote_control", "red" if "辅助功能" in may["missing"] else "yellow", f"电脑没给 AI Hub 权限：{'、'.join(may['missing'])}", fix=may["next"])
    own = [t for t in (_local_ping(st["port"]) or {}).get("tools", []) if t.get("running") and not t.get("generic")]
    good = [apps.LABELS.get(t["tool"], t["tool"]) for t in own if t.get("can_send")]
    bad = [f"{apps.LABELS.get(t['tool'], t['tool'])}：{t.get('error') or '发不了消息'}" for t in own if not t.get("can_send")]
    odd: list[str] = []
    unseen: list[str] = []
    for a in apps.find_apps():
        d = AnyAppAdapter(a).detect()
        if d.get("code") == "ax_not_trusted":  # the terminal may not look; whether the AI Hub may is another matter
            unseen.append(a.name)
            continue
        why = [str(d["error"])] if d.get("error") else [p["why"] for p in d.get("problems") or []]
        if why:
            odd.append(a.slug)
            bad.append(f"{a.name}：{'；'.join(why)}")
        else:
            good.append(a.name)
    told = "手机上能遥控：" + ("、".join(good) or "没有开着的 AI 软件")
    if unseen:
        told += f"（{'、'.join(unseen)}：这个终端没有「辅助功能」权限，在这里看不了，以手机上显示的为准）"
    if not bad:
        return _item("remote_control", "green", told)
    fix = f"让电脑上的 AI 照 {agent_tool.GUIDE} 修，从 `daily-pilot pc hub check {odd[0]}` 开始。" if odd else "软件里没登录或弹着窗口的先处理；提示缺权限的，在系统设置里打开「辅助功能」。"
    return _item("remote_control", "yellow", f"{told}。有问题的：{'；'.join(bad)}", fix=fix)


def run_doctor() -> dict[str, Any]:
    cfg = load_config()
    sec = load_secrets()
    checks: list[dict[str, Any]] = []

    # 1. Runtime & config
    checks.append(_item(
        "runtime",
        "green",
        f"Daily Pilot v{__version__} | {platform.system()} | Python {sys.version.split()[0]}",
    ))
    if config_path().exists():
        checks.append(_item("config", "green", f"配置文件已就绪：{config_path()}"))
    else:
        checks.append(_item(
            "config",
            "yellow",
            "尚未初始化配置（正在使用默认配置）",
            fix="运行 `daily-pilot setup init` 生成配置。",
        ))

    # 2. Skills sync
    sk = check_skills_status()
    if not sk["installed"]:
        checks.append(_item(
            "skills",
            "yellow",
            "尚未将 4 个 Daily Pilot Skill 安装到 AI 助手目录",
            fix="运行 `daily-pilot skill install` 自动安装到检测到的 AI 助手（Codex / Claude / Antigravity）。",
            extra={"detected_assistants": [a for a in discover_ai_skill_roots() if a["detected"]]},
        ))
    elif sk["outdated"] or sk["missing"]:
        checks.append(_item(
            "skills",
            "yellow",
            f"检测到 {len(sk['outdated'])} 个 Skill 落后、{len(sk['missing'])} 个缺失",
            fix="运行 `daily-pilot skill install` 或 `daily-pilot update` 整体同步。",
        ))
    else:
        checks.append(_item("skills", "green", f"全部 Skill 已同步（v{__version__}，目录：{', '.join(sk['roots'])}）"))

    # 3. Obsidian Second Brain Vault
    vault_dir = Path(cfg["paths"]["output_dir"]).expanduser()
    if (vault_dir / "wiki" / "index.md").is_file():
        checks.append(_item("vault", "green", f"Obsidian 第二大脑知识库已就绪：{vault_dir}"))
    else:
        checks.append(_item(
            "vault",
            "yellow",
            f"知识库目录尚未初始化：{vault_dir}",
            fix="运行 `daily-pilot vault init` 创建 Obsidian 第二大脑基础结构。",
        ))

    # 4. Android ADB & Phone
    adb = find_adb()
    if not adb:
        checks.append(_item(
            "adb",
            "red" if cfg.get("phone", {}).get("enabled", True) else "yellow",
            "未检测到 adb 工具",
            fix="运行 `daily-pilot phone ensure-adb` 自动下载官方 platform-tools。",
        ))
    else:
        devs = list_connected_devices()
        ready = [d for d in devs if d["state"] == "device"]
        unauth = [d for d in devs if d["state"] == "unauthorized"]
        if ready:
            checks.append(_item(
                "phone",
                "green",
                f"已连接 {len(ready)} 台安卓手机：{', '.join(d['serial'] for d in ready)}",
                extra={"devices": ready},
            ))
        elif unauth:
            checks.append(_item(
                "phone",
                "red",
                f"发现未授权手机：{unauth[0]['serial']}",
                fix="请在手机屏幕上点「一律允许使用这台计算机进行调试」→「允许」。",
            ))
        else:
            saved = load_devices().get("devices", {})
            checks.append(_item(
                "phone",
                "yellow",
                f"当前未检测到在线手机（已登记 {len(saved)} 台）",
                fix="插上 USB 数据线并打开 USB 调试，再运行 `daily-pilot phone setup`。",
            ))

    # 4b. Phone screen mirror (scrcpy): a hint only, never a failure
    if cfg.get("phone", {}).get("enabled", True):
        from daily_pilot.phone import mirror

        info = mirror.doctor_info()
        checks.append(_item("mirror", info["level"], info["summary"], fix=info["fix"]))

    # 5. Windows WeChat
    wx_enabled = bool(cfg.get("wechat", {}).get("enabled", False))
    wx_mode = cfg.get("wechat", {}).get("mode", "local")
    if wx_enabled:
        if wx_mode == "local" and platform.system() == "Windows":
            deps = check_wechat_deps()
            scan = detect_wechat_installations()
            keys = load_keys()
            if not deps["ok"]:
                checks.append(_item("wechat", "red", f"缺少微信读取依赖：{', '.join(deps['missing'])}", fix=deps["install_cmd"]))
            elif not scan["v4_accounts"]:
                msg = "检测到旧版微信 3.x，请升级到 PC 微信 4.x" if scan["v3_dirs"] else "未找到 PC 微信 4.x 数据目录"
                checks.append(_item("wechat", "red", msg, fix="安装登录 PC 微信 4.x 后运行 `daily-pilot wechat setup`。"))
            elif not keys:
                checks.append(_item("wechat", "yellow", "已找到微信 4.x 目录，但尚未提取解密密钥", fix="运行 `daily-pilot wechat setup` 提取密钥。"))
            else:
                checks.append(_item("wechat", "green", f"Windows 本地微信 4.x 已就绪（已保护保存 {len(keys)} 个库密钥）"))
        elif wx_mode == "remote":
            host = cfg.get("wechat", {}).get("remote_host", "")
            checks.append(_item(
                "wechat",
                "green" if host else "yellow",
                f"微信远程模式 -> {host}" if host else "微信处于远程模式但尚未配置 Windows 主机地址",
                fix="" if host else "配置 `wechat.remote_host` 或改为在 Windows 本机使用。",
            ))
        else:
            checks.append(_item("wechat", "yellow", "当前系统为非 Windows，本地微信直读不可用（可改 remote 或用安卓通知）"))
    else:
        checks.append(_item("wechat", "green", "微信读取未开启（按需可随时运行 `daily-pilot wechat setup` 开启）"))

    # 6. ASR (MiniMax / OpenAI-compatible / <1GB local faster-whisper / none)
    asr_cfg = cfg.get("asr", {})
    asr_provider = str(asr_cfg.get("provider", "minimax")).lower()
    ffmpeg = find_ffmpeg()
    if asr_provider == "none":
        checks.append(_item("asr", "green", "语音转写已设为关闭（只整理微信与电脑记录）"))
    elif asr_provider == "local":
        try:
            __import__("faster_whisper")
            checks.append(_item("asr", "green", f"轻量本地 ASR 已就绪（faster-whisper {asr_cfg.get('local_model', 'small')} int8，免 PyTorch，总资源 <1GB）"))
        except ImportError:
            checks.append(_item(
                "asr",
                "yellow",
                "已选纯本地 ASR 但尚未安装 faster-whisper（约 120MB，免 PyTorch）",
                fix="运行 `pip install -r requirements-local-asr.txt` 或改用 MiniMax / 其他兼容套餐。",
            ))
    elif asr_provider == "openai_compat":
        has_key = bool(sec.get("ASR_API_KEY") or sec.get("OPENAI_API_KEY"))
        if has_key and ffmpeg:
            checks.append(_item("asr", "green", f"兼容云端 ASR 已就绪（{asr_cfg.get('openai_model')}）"))
        else:
            checks.append(_item(
                "asr",
                "yellow",
                "兼容云端 ASR 缺少 API Key 或 ffmpeg",
                fix="写入 `ASR_API_KEY` 并确认已安装 ffmpeg，再运行 `daily-pilot verify --module asr` 实测调用。",
            ))
    else:
        has_key = bool(sec.get("MINIMAX_API_KEY"))
        if has_key and ffmpeg:
            checks.append(_item("asr", "green", "轻量语音转写已就绪（ffmpeg + MiniMax API）"))
        else:
            missing = []
            if not has_key:
                missing.append("MINIMAX_API_KEY")
            if not ffmpeg:
                missing.append("ffmpeg")
            checks.append(_item(
                "asr",
                "yellow",
                f"录音转写缺少：{', '.join(missing)}（也可切换已有其他云端套餐或 <1GB 纯本地识别）",
                fix="运行 `daily-pilot setup apply --json-data '{\"secrets\":{\"MINIMAX_API_KEY\":\"你的Key\"}}'` 或切换 `asr.provider`。",
            ))

    # 7. Background single-tick collector
    sched = scheduler_status()
    if sched.get("installed"):
        checks.append(_item("scheduler", "green", f"后台轻量采集任务已安装（{sched.get('platform')}）"))
    else:
        checks.append(_item(
            "scheduler",
            "yellow",
            "后台采集任务尚未安装（AI 定时会话整理前可顺手采集，或安装单任务后台采集）",
            fix="运行 `daily-pilot collect --install-schedule` 一键安装后台轻采集。",
        ))

    # 7b. Is the twice-a-day organizing actually happening?
    from daily_pilot.record.organize import organize_status

    org = organize_status()
    how = org["schedule"].get("via") or ""
    if not org["schedule_registered"]:
        checks.append(_item(
            "organize",
            "yellow",
            "还没有登记每天怎么定时整理（装好后不登记，整理就只能靠想起来）",
            fix="按 daily-pilot-setup 技能第四步设好定时后，运行 `daily-pilot record schedule session --via \"<怎么定时的>\"` 或 `daily-pilot record schedule auto --ai-command \"<你的无界面命令>\"`。",
        ))
    elif org["level"] == "ok":
        last = (org["last_published_at"] or "").replace("T", " ")[:16]
        checks.append(_item("organize", "green", f"每日整理正常（方式：{how}；上次整理 {last or '尚无'}）"))
    else:
        pend = f"，{len(org['pending_days'])} 天攒着没整理" if org["pending_days"] else ""
        checks.append(_item(
            "organize",
            "red" if org["level"] == "overdue" else "yellow",
            f"每日整理落后了（上次整理 {(org['last_published_at'] or '从未').replace('T', ' ')[:16]}{pend}）",
            fix="现在按 daily-pilot-record 技能补上：`daily-pilot record backfill --days 3` 后逐天整理发布；并检查定时还在不在。",
        ))

    # 7c. Phone permissions: what a restart took back and could not be granted again, and what the person turned
    # off (left alone on purpose, but the feature it serves does not work without it). Seen on each pull.
    from daily_pilot.config import load_state

    st = load_state()
    names = {"RECORD_AUDIO": "麦克风（全天录音）", "ACCESS_FINE_LOCATION": "精确位置（地点记录）",
             "ACCESS_COARSE_LOCATION": "大致位置（地点记录）", "ACCESS_BACKGROUND_LOCATION": "后台位置（地点记录）",
             "POST_NOTIFICATIONS": "通知（画好了、早上提醒）", "READ_PHONE_STATE": "电话状态（通话录音）",
             "ACTIVITY_RECOGNITION": "运动状态", "READ_MEDIA_AUDIO": "音频文件（通话录音）",
             "READ_EXTERNAL_STORAGE": "存储（通话录音）", "BLUETOOTH_SCAN": "蓝牙扫描（眼镜）",
             "BLUETOOTH_CONNECT": "蓝牙连接（眼镜）", "NEARBY_WIFI_DEVICES": "附近的 Wi-Fi 设备（眼镜）"}

    def _cn(perms: list[str]) -> str:
        return "、".join(names.get(p.rsplit(".", 1)[-1], p.rsplit(".", 1)[-1]) for p in perms)

    missing = list((st.get("phone_permissions_heal") or {}).get("still_missing") or [])
    off = list(st.get("phone_permissions_left_alone") or [])
    if missing:
        checks.append(_item("phone_permissions", "red", f"手机重启后收回的权限没补上：{_cn(missing)}",
                            fix="手机连着电脑时运行 `daily-pilot phone grant`；补不上就在手机「设置 → 应用 → Daily Pilot → 权限」里打开。"))
    if off:
        checks.append(_item("phone_permissions", "yellow", f"这些权限在手机上被关掉了，对应的功能不会工作：{_cn(off)}",
                            fix="要用就在手机「设置 → 应用 → Daily Pilot → 权限」里打开；是有意关的就不用管。"))

    # 8. Tier: which one runs here, and whether the full tier would work on this computer
    try:
        from daily_pilot import tiers

        ta = tiers.assess()
        if ta["current"] == "full":
            checks.append(_item("tier", "green" if ta["full_ready"] else "yellow", "完整档：" + ta["advice"],
                                fix="完整档自己的体检：`daily-pilot full doctor`" + ("" if ta["full_ready"] else "；缺的按 `daily-pilot tier` 列的补上")))
        else:
            checks.append(_item("tier", "green", "简单档：" + ta["advice"], extra={"full_ready": ta["full_ready"]}))
    except Exception as exc:
        checks.append(_item("tier", "yellow", f"档位没查成：{type(exc).__name__}: {exc}"))

    # 9. AI apps of this computer on the phone
    try:
        checks.append(_remote_control())
    except Exception as exc:
        checks.append(_item("remote_control", "yellow", f"电脑遥控没查成：{type(exc).__name__}: {exc}"))

    notice = get_update_notice(allow_bg_refresh=True)
    if notice and notice.get("auto_updated"):
        checks.append(_item("update", "green", notice["message"]))
    elif notice:
        checks.append(_item("update", "yellow", notice["message"], fix="运行 `daily-pilot update` 整体一键更新。"))
    else:
        checks.append(_item("update", "green", f"当前已是已知最新状态（v{__version__}）"))

    reds = sum(1 for c in checks if c["level"] == "red")
    yellows = sum(1 for c in checks if c["level"] == "yellow")
    return {
        "ok": reds == 0,
        "version": __version__,
        "summary": {"red": reds, "yellow": yellows, "green": len(checks) - reds - yellows},
        "checks": checks,
    }
