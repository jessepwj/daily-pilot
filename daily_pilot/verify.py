"""Functional end-to-end verification gate (`daily-pilot verify`).

Installing files is NOT enough: setup only exits when every enabled capability
passes live functional verification (`ready_to_exit == True`).
"""

from __future__ import annotations

import json
import platform
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.audio.ffmpeg_util import find_ffmpeg
from daily_pilot.audio.transcribe import (
    transcribe_file_local,
    transcribe_file_minimax,
    transcribe_file_openai_compat,
)
from daily_pilot.config import load_config, load_secrets
from daily_pilot.phone.adb import resolve_target_serial, run_adb
from daily_pilot.phone.brands import translate_adb_error
from daily_pilot.phone.companion import ctl_call
from daily_pilot.phone.control import look_screen, read_sms_codes
from daily_pilot.phone.mirror import MirrorRequired
from daily_pilot.record.collector import run_collect_tick
from daily_pilot.record.packer import pack_day_bundle
from daily_pilot.record.vault import get_vault_dir, query_vault
from daily_pilot.scheduler import scheduler_status
from daily_pilot.skill_sync import check_skills_status
from daily_pilot.wechat.dpapi import load_keys
from daily_pilot.wechat.exporter import LocalWeChatReader
from daily_pilot.wechat.keys import check_wechat_deps


def _check(name: str, passed: bool, detail: str, fix: str = "", evidence: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "passed": passed, "detail": detail}
    if fix:
        out["fix"] = fix
    if evidence is not None:
        out["evidence"] = evidence
    return out


def verify_phone(serial: str | None = None, require_wireless: bool = False, require_remote: bool = False) -> dict[str, Any]:
    """Prove Android phone is actually controllable: ADB or Companion Bridge + look + control + companion selftest."""
    checks: list[dict[str, Any]] = []
    target = resolve_target_serial(serial)
    via_bridge = False
    bridge_info: dict[str, Any] = {}

    if target.get("ok"):
        dev_serial = target["serial"]
        transport = target.get("transport", "usb")
        checks.append(_check("connection", True, f"已连接手机 {dev_serial}（通道：{transport}）"))
    else:
        from daily_pilot.phone.bridge import bridge_ping

        br = bridge_ping()
        if br.get("ok"):
            via_bridge = True
            bridge_info = br
            dev_serial = br["address"]
            transport = "companion_bridge"
            checks.append(_check("connection", True, f"已通过免 ADB 伴侣无线桥接连接手机 {dev_serial}（无需插线，不依赖 5555 端口）"))
        else:
            checks.append(_check(
                "connection",
                False,
                target.get("title") or target.get("error") or "手机未连接",
                fix=target.get("user_action", "请插上 USB 线并打开 USB 调试后重试，或确认手机与电脑同 Wi-Fi 且 Daily Pilot 在后台运行。"),
            ))
            return {"module": "phone", "ok": False, "checks": checks}

    if require_wireless and transport == "usb":
        from daily_pilot.phone.bridge import bridge_ping

        br = bridge_ping()
        if br.get("ok"):
            checks.append(_check(
                "wireless_channel",
                True,
                f"免 ADB 伴侣无线桥接已实测连通（{br['address']}，拔掉 USB 线后仍可继续控屏与同步）",
            ))
        else:
            checks.append(_check(
                "wireless_channel",
                False,
                "当前仍走 USB 线，尚未验证拔线后的无线连接",
                fix="先运行 `daily-pilot phone wireless`，再拔掉 USB 线重跑 `daily-pilot verify --module phone --require-wireless`。",
            ))

    if require_remote:
        from daily_pilot.phone.remote import check_pc_tailscale
        from daily_pilot.config import load_devices

        pc_ts = check_pc_tailscale()
        reg = load_devices()
        default_dev = reg.get("devices", {}).get(reg.get("default", ""), {})
        phone_ts_ip = default_dev.get("tailscale_ip", "")
        ts_ok = bool(pc_ts.get("ok") and phone_ts_ip)
        checks.append(_check(
            "remote_5g_tailscale",
            ts_ok,
            f"出门 5G 跨网控制已打通（电脑 {pc_ts.get('ip')} <-> 手机 {phone_ts_ip}）" if ts_ok else "尚未打通 Tailscale 跨网控制",
            fix="" if ts_ok else "运行 `daily-pilot phone remote-setup --json` 完成 Tailscale 配对与验证。",
        ))

    # 1. Real screen read (UI tree + screenshot/OCR over ADB, or PilotA11y UI tree + Android 11+ shot over Bridge)
    try:
        view = look_screen(serial=None if via_bridge else dev_serial, with_ocr=True)
    except MirrorRequired as exc:
        view = {"ok": False, "error": str(exc.result.get("message", "")), "mirror": exc.result}
    shot_path = Path(view.get("screenshot", "")) if view.get("screenshot") else None
    shot_ok = bool(shot_path and shot_path.is_file() and shot_path.stat().st_size > 2000)
    readable_ok = (view.get("tree_count", 0) > 0) or (len(view.get("ocr_rows", [])) > 0)
    screen_ok = bool(view.get("ok") and readable_ok and (True if via_bridge else shot_ok))
    checks.append(_check(
        "screen_read",
        screen_ok,
        (
            f"读屏成功（通道：{transport}，UI节点 {view.get('tree_count', 0)} 个，OCR {len(view.get('ocr_rows', []))} 行，引擎 {view.get('ocr_engine')}）"
            if screen_ok
            else "读屏未拿到有效文字或截图过小（可能黑屏锁屏或无障碍服务未开启）"
        ),
        fix="" if screen_ok else "请点亮并解锁手机屏幕后复测；若走免 ADB 通道请确认 Daily Pilot 无障碍服务已开启。",
        evidence={"screenshot": str(shot_path) if shot_path else "", "tree_count": view.get("tree_count", 0)},
    ))

    # 2. Control capability check (ADB input injection OR Companion PilotA11y bound)
    if via_bridge:
        a11y_ok = bool((bridge_info.get("ping") or {}).get("a11y_ready", False))
        checks.append(_check(
            "input_injection",
            a11y_ok,
            "免 ADB 无障碍操控服务（PilotA11y）已在线，拔线/重启可稳定点击滑动与输入中文" if a11y_ok else "免 ADB 无障碍操控服务未开启",
            fix="" if a11y_ok else "请在手机「设置 → 无障碍 → 已安装服务」开启「Daily Pilot 无线操控」，或插一次 USB 线运行 `daily-pilot phone wireless` 自动开启。",
        ))
    else:
        inj = run_adb(["shell", "input", "keyevent", "KEYCODE_UNKNOWN"], serial=dev_serial, timeout=10)
        inj_raw = (inj.stdout + "\n" + inj.stderr).strip()
        inj_ok = inj.returncode == 0 and "securityexception" not in inj_raw.lower() and "inject_events" not in inj_raw.lower()
        if inj_ok:
            checks.append(_check("input_injection", True, "无害输入注入实测通过（具备点击/滑动/按键权限）"))
        else:
            tr = translate_adb_error(inj_raw)
            checks.append(_check("input_injection", False, tr["title"], fix=tr["user_action"], evidence=tr["code"]))

    # 3. Background SMS code read permission check (opt-in only; skipped when disabled by default)
    if load_config().get("phone", {}).get("allow_sms_read", False) and not via_bridge:
        sms = read_sms_codes(limit=1, serial=dev_serial)
        checks.append(_check(
            "sms_background_read",
            bool(sms.get("ok")),
            "后台短信验证码读取权限实测通过" if sms.get("ok") else f"后台短信读取失败：{sms.get('error', '')}",
            fix="" if sms.get("ok") else "请运行 `daily-pilot phone grant --with-sms` 授予短信读取权限。",
        ))
    else:
        checks.append(_check(
            "sms_background_read",
            True,
            "短信读取权限默认保持关闭（保护隐私；需要时可随时按需开启）",
        ))

    # 4. Companion App live self-test (works over BOTH ADB ContentProvider and Companion Bridge!)
    st = ctl_call("selftest", serial=None if via_bridge else dev_serial)
    data = st.get("data") if isinstance(st.get("data"), dict) else {}
    red_items: list[str] = []
    fix_hints: list[str] = []
    for prob in data.get("problems", []):
        if isinstance(prob, dict) and prob.get("level") == "red":
            red_items.append(str(prob.get("text") or prob.get("id") or prob))
            if prob.get("fix_adb"):
                fix_hints.append(str(prob["fix_adb"]))
    light = str(data.get("light", ""))
    red_count = int(data.get("red", len(red_items)) or 0)
    ctl_ok = bool(data) and red_count == 0 and light != "red"
    if ctl_ok:
        checks.append(_check(
            "companion_selftest",
            True,
            f"伴侣 App ContentProvider 通信及自检通过（灯态：{light or 'green'}，黄灯 {data.get('yellow', 0)} 项）",
        ))
    else:
        reason = data.get("light_reason") or "; ".join(red_items) or st.get("error") or "未返回有效自检结果"
        fix_text = (
            "可尝试运行 `daily-pilot phone grant` 与 `daily-pilot phone ctl fix`；"
            + (f"App 建议命令：{'; '.join(fix_hints)}" if fix_hints else "若尚未打开过 App，请先在手机点开一次 Daily Pilot。")
        )
        checks.append(_check("companion_selftest", False, f"伴侣 App 自检未过：{reason}", fix=fix_text))

    return {"module": "phone", "ok": all(c["passed"] for c in checks), "checks": checks}


def verify_wechat(hours: int = 168) -> dict[str, Any]:
    """Prove Windows local WeChat 4.x decryption actually decrypts real contacts & messages."""
    cfg = load_config().get("wechat", {})
    if not cfg.get("enabled", False):
        return {"module": "wechat", "ok": True, "skipped": True, "checks": [_check("wechat_enabled", True, "用户未启用微信模块（跳过）")]}

    if cfg.get("mode") == "remote":
        from daily_pilot.wechat.exporter import pull_wechat

        res = pull_wechat(hours=24)
        ok = bool(res.get("ok"))
        return {
            "module": "wechat",
            "ok": ok,
            "checks": [_check(
                "remote_pull",
                ok,
                f"远程微信实测成功（会话 {res.get('chat_count', 0)} 个）" if ok else f"远程微信拉取失败：{res.get('error') or res.get('title')}",
                fix="" if ok else "检查远端 Windows 电脑是否开机、微信已登录且 SSH 连通。",
            )],
        }

    checks: list[dict[str, Any]] = []
    deps = check_wechat_deps()
    checks.append(_check(
        "wechat_deps",
        deps["ok"],
        "微信解密依赖已齐备" if deps["ok"] else f"缺少依赖：{', '.join(deps['missing'])}",
        fix="" if deps["ok"] else deps["install_cmd"],
    ))
    keys = load_keys()
    checks.append(_check(
        "wechat_keys",
        bool(keys),
        f"已加载加密保护的微信密钥（{len(keys)} 项）" if keys else "尚未提取微信密钥",
        fix="" if keys else "请先运行 `daily-pilot wechat setup` 提取密钥。",
    ))
    if not (deps["ok"] and keys):
        return {"module": "wechat", "ok": False, "checks": checks}

    reader = LocalWeChatReader()
    try:
        contacts = reader.load_contacts()
        checks.append(_check(
            "contact_db_decrypt",
            len(contacts) > 0,
            f"成功内存解密 contact.db（读出 {len(contacts)} 个联系人）" if contacts else "contact.db 解密成功但联系人为空",
            fix="" if contacts else "请确认 PC 微信已正常登录并同步过联系人。",
        ))
    except Exception as exc:
        checks.append(_check(
            "contact_db_decrypt",
            False,
            f"contact.db 解密失败（密钥可能过期）：{exc}",
            fix="请运行 `daily-pilot wechat setup --force` 重新提取密钥。",
        ))
        return {"module": "wechat", "ok": False, "checks": checks}

    now = int(time.time())
    pull = reader.pull_messages(start_ts=now - hours * 3600, end_ts=now, limit_per_chat=20)
    if not pull.get("ok"):
        checks.append(_check(
            "message_db_decrypt",
            False,
            pull.get("title") or pull.get("error") or "消息库读取失败",
            fix=pull.get("user_action", "请运行 `daily-pilot wechat setup --force` 后重试。"),
        ))
    else:
        msg_cnt = int(pull.get("message_count", 0))
        missing_shards = pull.get("missing_key_shards", [])
        ok_msg = msg_cnt > 0 and not missing_shards
        checks.append(_check(
            "message_db_decrypt",
            ok_msg,
            (
                f"成功解密消息库（最近 {hours} 小时读出 {pull.get('chat_count', 0)} 个会话、{msg_cnt} 条消息）"
                if ok_msg
                else (
                    f"存在缺密钥的新分片：{missing_shards}"
                    if missing_shards
                    else "解密成功但最近窗口读出 0 条消息，尚无法确认最新聊天入库"
                )
            ),
            fix=(
                "请运行 `daily-pilot wechat setup --force` 补齐新分片密钥。"
                if missing_shards
                else ("" if ok_msg else "请用手机或电脑往「文件传输助手」发一句「测试」，等 3 秒后再复测。")
            ),
            evidence={"chat_count": pull.get("chat_count", 0), "message_count": msg_cnt},
        ))

    return {"module": "wechat", "ok": all(c["passed"] for c in checks), "checks": checks}


def verify_asr(live_api: bool = True) -> dict[str, Any]:
    """Prove ASR (MiniMax / any OpenAI-compatible plan / <1GB local CPU faster-whisper) actually works."""
    import subprocess

    cfg = load_config().get("asr", {})
    provider = str(cfg.get("provider") or "minimax").strip().lower()
    if provider == "none":
        return {"module": "asr", "ok": True, "skipped": True, "checks": [_check("asr_disabled", True, "用户选择暂不启用语音转写（跳过）")]}

    checks: list[dict[str, Any]] = []
    ffmpeg = find_ffmpeg()
    checks.append(_check(
        "ffmpeg",
        bool(ffmpeg),
        f"ffmpeg 可用：{ffmpeg}" if ffmpeg else "未找到 ffmpeg（长录音静音切段与探测需要）",
        fix="" if ffmpeg else "Windows 运行 `winget install Gyan.FFmpeg`；macOS 运行 `brew install ffmpeg`。",
    ))

    if provider == "local":
        try:
            __import__("faster_whisper")
            checks.append(_check("local_whisper_pkg", True, "轻量本地引擎 faster-whisper 已安装（免 PyTorch，总资源 <1GB）"))
            if live_api and ffmpeg:
                with tempfile.TemporaryDirectory(prefix="dp-asr-local-") as td:
                    sample = Path(td) / "probe.mp3"
                    p = subprocess.run(
                        [ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "0.6", "-b:a", "32k", str(sample)],
                        capture_output=True,
                        timeout=15,
                    )
                    if p.returncode == 0 and sample.is_file():
                        r = transcribe_file_local(sample)
                        checks.append(_check(
                            "local_asr_probe",
                            bool(r.get("ok")),
                            f"纯本地 ASR 实测推理通过（模型：{cfg.get('local_model', 'small')} int8）" if r.get("ok") else f"本地 ASR 试跑失败：{r.get('error') or r.get('title')}",
                        ))
        except ImportError:
            checks.append(_check(
                "local_whisper_pkg",
                False,
                "未安装轻量本地语音识别依赖（faster-whisper）",
                fix="运行 `pip install -r requirements-local-asr.txt`（约 120MB，免 PyTorch）或改用 MiniMax / 其他云端套餐。",
            ))
        return {"module": "asr", "ok": all(c["passed"] for c in checks), "checks": checks}

    sec = load_secrets()
    if provider == "openai_compat":
        api_key = (sec.get("ASR_API_KEY") or sec.get("OPENAI_API_KEY") or "").strip()
        checks.append(_check(
            "asr_key_present",
            bool(api_key),
            f"已配置兼容语音 API（{cfg.get('openai_base_url')} | {cfg.get('openai_model')}）" if api_key else "未配置 ASR_API_KEY / OPENAI_API_KEY",
            fix="" if api_key else "请填入你已有套餐的 API Key、base_url 和 model。",
        ))
        probe_fn = transcribe_file_openai_compat
        probe_name = "openai_compat_live_probe"
        probe_label = f"兼容云端 ASR（{cfg.get('openai_model')}）"
    else:
        api_key = sec.get("MINIMAX_API_KEY", "").strip()
        checks.append(_check(
            "minimax_key_present",
            bool(api_key),
            "已配置 MINIMAX_API_KEY" if api_key else "未配置 MINIMAX_API_KEY",
            fix="" if api_key else "填入 MiniMax API Key，或改用其他兼容套餐（`asr.provider=openai_compat`）或纯本地（`asr.provider=local`）。",
        ))
        probe_fn = transcribe_file_minimax
        probe_name = "minimax_live_probe"
        probe_label = "MiniMax ASR"

    if live_api and api_key and ffmpeg:
        with tempfile.TemporaryDirectory(prefix="dp-asr-verify-") as td:
            sample = Path(td) / "probe.mp3"
            proc = subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "0.6", "-b:a", "32k", str(sample)],
                capture_output=True,
                timeout=15,
            )
            if proc.returncode == 0 and sample.is_file():
                res = probe_fn(sample)
                checks.append(_check(
                    probe_name,
                    bool(res.get("ok")),
                    f"{probe_label} 接口实测调用通过（Key 与额度有效）" if res.get("ok") else f"{probe_label} 实测调用失败：{res.get('title') or res.get('error')}",
                    fix="" if res.get("ok") else res.get("user_action", "请核对 API Key、接口地址和套餐余额。"),
                ))

    return {"module": "asr", "ok": all(c["passed"] for c in checks), "checks": checks}


def verify_record(require_published_note: bool = False, require_scheduler: bool = False) -> dict[str, Any]:
    """Prove daily collection, AI bundle packing, Obsidian Second Brain, and skills are actually working."""
    checks: list[dict[str, Any]] = []

    # 1. Skills installed and in sync
    sk = check_skills_status()
    sk_ok = bool(sk["installed"] and not sk["outdated"] and not sk["missing"])
    checks.append(_check(
        "skills_synced",
        sk_ok,
        "4 个 Daily Pilot Skill 均已安装且与当前版本一致" if sk_ok else "Skill 未安装或存在落后/缺失",
        fix="" if sk_ok else "运行 `daily-pilot skill install` 同步全部 Skill。",
    ))

    # 2. Obsidian Second Brain vault structure
    vault = get_vault_dir()
    required_files = [vault / "wiki" / "index.md", vault / "wiki" / "todos.md", vault / "wiki" / "decisions.md", vault / ".obsidian" / "app.json"]
    vault_ok = all(f.is_file() for f in required_files)
    checks.append(_check(
        "obsidian_vault",
        vault_ok,
        f"Obsidian 第二大脑结构完整：{vault}" if vault_ok else f"Obsidian 知识库结构不完整：{vault}",
        fix="" if vault_ok else "运行 `daily-pilot vault init` 初始化第二大脑目录。",
    ))

    # 3. Live collect tick + bundle pack
    tick = run_collect_tick()
    if tick.get("skipped"):      # a full-tier computer: the full tier collects (its own doctor checks that)
        checks.append(_check("collect_tick", True, "这台电脑用完整档收集，简单档的后台收集让路（完整档的情况看 `daily-pilot full doctor`）"))
    else:
        pc_ok = bool(tick.get("sources", {}).get("pc", {}).get("ok", False))
        checks.append(_check(
            "collect_tick",
            pc_ok,
            "后台采集心跳实测成功（已写入今日电脑活动样本）" if pc_ok else "采集心跳实测失败",
            fix="" if pc_ok else "请检查数据目录写权限后重跑 `daily-pilot collect --tick`。",
        ))

    today = datetime.now().strftime("%Y-%m-%d")
    pack = pack_day_bundle(today)
    pack_ok = bool(pack.get("ok") and Path(pack["bundle_md"]).is_file())
    checks.append(_check(
        "record_pack",
        pack_ok,
        f"当日素材打包实测成功：{pack.get('bundle_md', '')}" if pack_ok else "素材打包失败",
    ))

    # 4. Optional check that at least one daily note + HTML timeline has been published & queried
    daily_files = list((vault / "wiki" / "daily").glob("*.md")) if (vault / "wiki" / "daily").is_dir() else []
    tl_index = vault / "timeline" / "index.html"
    if require_published_note:
        pub_ok = len(daily_files) > 0 and tl_index.is_file()
        q_ok = bool(query_vault("202").get("ok")) if pub_ok else False
        checks.append(_check(
            "publish_and_query",
            pub_ok and q_ok,
            f"已完成试运行发布与检索验证（已有 {len(daily_files)} 篇日报 + 本地 HTML 时间线）" if (pub_ok and q_ok) else "尚未跑通一次完整的整理发布与知识库检索",
            fix="" if (pub_ok and q_ok) else "请让 AI 读一次 `bundle_md` 并执行 `daily-pilot record publish` 生成首篇日报和 HTML 网页，再复测。",
        ))

    if require_scheduler:
        sched = scheduler_status()
        checks.append(_check(
            "background_scheduler",
            bool(sched.get("installed")),
            f"后台单任务采集计划已就绪（{sched.get('platform')}）" if sched.get("installed") else "后台采集计划任务未安装",
            fix="" if sched.get("installed") else "运行 `daily-pilot collect --install-schedule` 安装。",
        ))
        from daily_pilot.record.organize import organize_status

        org = organize_status()
        checks.append(_check(
            "organize_schedule",
            bool(org["schedule_registered"]),
            f"每日整理的定时已登记（{org['schedule'].get('via', '')}）" if org["schedule_registered"] else "还没有登记每天怎么定时整理",
            fix="" if org["schedule_registered"] else (
                "先把每天 12:30、22:30 的整理定时设好，再运行 `daily-pilot record schedule session --via \"<怎么定时的>\"`；"
                "或者让后台按时拉起你自己：`daily-pilot record schedule auto --ai-command \"<你的无界面命令>\"`。"
            ),
        ))

    return {"module": "record", "ok": all(c["passed"] for c in checks), "checks": checks}


def run_verify(
    module: str = "all",
    serial: str | None = None,
    require_wireless: bool = False,
    require_remote: bool = False,
    require_published_note: bool = False,
    require_scheduler: bool = False,
    live_asr: bool = True,
) -> dict[str, Any]:
    """Run functional verification gate and emit `ready_to_exit`."""
    cfg = load_config()
    modules: list[dict[str, Any]] = []

    if module in ("all", "phone") and (module == "phone" or cfg.get("phone", {}).get("enabled", True)):
        modules.append(verify_phone(serial=serial, require_wireless=require_wireless, require_remote=require_remote))
    if module in ("all", "wechat") and (module == "wechat" or cfg.get("wechat", {}).get("enabled", False)):
        modules.append(verify_wechat())
    if module in ("all", "asr"):
        modules.append(verify_asr(live_api=live_asr))
    if module in ("all", "record"):
        modules.append(verify_record(require_published_note=require_published_note, require_scheduler=require_scheduler))

    blockers: list[dict[str, Any]] = []
    for mod in modules:
        for c in mod.get("checks", []):
            if not c["passed"]:
                blockers.append({
                    "module": mod["module"],
                    "check": c["name"],
                    "detail": c["detail"],
                    "fix": c.get("fix", ""),
                })

    ready = len(blockers) == 0
    return {
        "ok": ready,
        "ready_to_exit": ready,
        "version": __version__,
        "module": module,
        "blockers": blockers,
        "modules": modules,
        "verdict": (
            "全部已启用功能均已通过真可用实测，安装向导可以正式退场！"
            if ready
            else f"尚有 {len(blockers)} 项未通过真可用验收，安装向导不可退场，请逐项修复并复测。"
        ),
    }
