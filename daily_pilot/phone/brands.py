"""Brand-specific Android setup steps and beginner-friendly error translation."""

from __future__ import annotations

from typing import Any

PERMISSION_EXPLAINER: list[dict[str, Any]] = [
    {
        "id": "usb_debug_and_inject",
        "title": "USB 调试 & 模拟点击（安全设置）",
        "required_for": "AI 操控手机（必开）",
        "who_sets": "手机开发者选项手动打开（仅一次）",
        "if_granted": "AI 可以看懂屏幕、帮你点击/滑动/输入，且安装时由电脑自动批完大部分权限，不用你在手机点 20 次弹窗。",
        "if_denied": "AI 只能看屏幕截图，点不动任何按钮（小米/OPPO/vivo 最常见卡点）。",
    },
    {
        "id": "keep_alive",
        "title": "自启动 / 电池无限制 / 锁后台",
        "required_for": "全天录音、通知记录与无线恢复稳定运行（推荐开）",
        "who_sets": "电脑先自动加系统白名单，手机只需点 1–2 下设电池「无限制」",
        "if_granted": "锁屏一整天录音、定位和无线恢复不会掉线。",
        "if_denied": "国产手机锁屏 10–30 分钟会把 App 杀掉，导致全天记录断档。",
    },
    {
        "id": "mic_and_overlay",
        "title": "麦克风 + 悬浮窗（后台拉起录音）",
        "required_for": "手机全天录音（若你选「只控手机不录音」可不开）",
        "who_sets": "电脑经 ADB 自动授予",
        "if_granted": "锁屏和切到后台时也能稳定录下日常对话与会议。",
        "if_denied": "Android 14+ 锁屏后系统会拦截后台开麦，录音会中断或空白。",
    },
    {
        "id": "notif_access",
        "title": "通知使用权",
        "required_for": "收集重要通知记录（推荐开）",
        "who_sets": "电脑经 ADB 自动授予（部分机型需在应用详情右上角点「允许受限设置」）",
        "if_granted": "自动记录手机收到的重要通知，方便每日个人记录复盘。",
        "if_denied": "个人记录里没有通知来源，但不影响控制手机和微信读取。",
    },
    {
        "id": "sms_read_opt_in",
        "title": "后台读取短信（默认关闭，按需开启）",
        "required_for": "AI 后台自动读登录短信验证码（可选）",
        "who_sets": "默认不授予！仅当你明确同意开启时才由电脑授予",
        "if_granted": "登录网站或 App 需要短信验证码时，AI 可直接在后台帮你读出，不用切走当前页面。",
        "if_denied": "完全保护短信隐私，AI 不会碰你的短信；需要验证码时你自己看一眼告诉 AI 即可。",
    },
    {
        "id": "location_and_usage",
        "title": "后台定位 + 应用使用情况",
        "required_for": "个人记录时间线（去了哪、用了多久 App）",
        "who_sets": "电脑经 ADB 自动授予",
        "if_granted": "第二大脑日报能自动串起全天行程轨迹与软件使用情况。",
        "if_denied": "日报里没有位置轨迹，但手机控制和微信读取完全不受影响。",
    },
    {
        "id": "write_secure_settings",
        "title": "安全设置写入 + 免 ADB 无障碍无线桥接（拔线/重启不断连）",
        "required_for": "彻底摆脱 USB 线：华为/荣耀老安卓拔线或手机重启后持续无线控屏与数据同步（强烈推荐）",
        "who_sets": "首次插线由电脑自动配对 32 位随机口令并自动开启无障碍服务（无需手点）",
        "if_granted": "拔掉数据线或手机重启后，就算系统关掉 ADB 5555 端口，也能经仅限局域网/Tailscale 的加密口令通道无缝无线同步录音与控屏；公网来源全部拒绝。",
        "if_denied": "每次拔线（部分华为/荣耀机型）或手机重启（Android 8–10）都需要重新插一次 USB 线恢复连接。",
    },
]

BRAND_GUIDES: dict[str, dict[str, Any]] = {
    "xiaomi": {
        "display": "小米 / 红米（HyperOS / MIUI）",
        "dev_options": "设置 → 我的设备 → 全部参数与信息 → 连续点击「OS 版本 / MIUI 版本」7 次",
        "usb_debug": "设置 → 更多设置 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「USB 安装」（装 App 需要，否则会报 INSTALL_FAILED_USER_RESTRICTED）",
            "打开「USB 调试（安全设置）」（AI 模拟点击/滑动必须开！需要登录小米账号并插 SIM 卡，按提示等倒计时点确认）",
        ],
        "sideload_warnings": [
            "非应用商店安装时会弹出 7–10 秒倒计时「USB 安装 / 安全风险提示」，必须盯着屏幕倒计时结束后立刻点「继续安装」，超时会被系统取消。",
            "如果安全守护提示未备案/风险应用，点「仍要安装 / 授权本次安装」即可（开源代码全在本地，不联网上传）。",
            "若系统设置里「通知使用权」开关呈灰色，进「设置 → 应用设置 → 应用管理 → Daily Pilot → 右上角三个点 → 允许受限设置」。",
        ],
        "keep_alive": [
            "设置 → 应用设置 → 应用管理 → Daily Pilot → 开启「自启动」",
            "同一页面 → 省电策略 → 选「无限制」",
            "多任务卡片界面长按 Daily Pilot → 点小锁图标锁定后台",
        ],
        "call_recording": [
            "普通电话自动录音：打开系统「电话」App（com.android.contacts）→ 右上角设置 → 通话录音 → 开启「自动录音」（所有通话）",
            "微信/应用语音自动录音：打开系统「录音机」App（com.android.soundrecorder）→ 右上角设置 → 应用通话录音 → 开启并勾选「微信」等常用 App（小米双声道录音可自动区分对方/本方）",
        ],
        "dialer_pkgs": ["com.android.contacts", "com.android.dialer"],
        "recorder_pkgs": ["com.android.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/MIUI/sound_recorder/call_rec"),
            ("app_call", "/sdcard/MIUI/sound_recorder/app_rec"),
            ("call2", "/sdcard/Android/data/com.android.soundrecorder/files/call_rec"),
            ("app_call2", "/sdcard/Android/data/com.android.soundrecorder/files/app_rec"),
        ],
        "miui_appops": ["10008", "10020", "10021"],
    },
    "huawei": {
        "display": "华为 / 荣耀（HarmonyOS / MagicOS）",
        "dev_options": "设置 → 关于手机 → 连续点击「版本号」7 次（需要输入锁屏密码）",
        "usb_debug": "设置 → 系统和更新 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「“仅充电”模式下允许 ADB 调试」（关键！否则拔线后系统易关掉 ADB 5555）",
            "若有「连接 USB 时总是提示」，建议关闭",
            "打开「允许通过 ADB 安装应用」（若有该选项）",
        ],
        "sideload_warnings": [
            "华为/荣耀默认开启「纯净模式 / 增强防护」，会直接拦截非应用市场 APK！请先到「设置 → 系统和更新 → 纯净模式」关闭增强防护（或弹窗时点「了解风险 → 仍要安装」并输锁屏密码）。",
            "若通知/无障碍开关呈灰色，进「设置 → 应用和服务 → 应用管理 → Daily Pilot → 右上角四个点/三个点 → 允许受限设置」。",
        ],
        "keep_alive": [
            "设置 → 应用和服务 → 应用启动管理 → 找到 Daily Pilot → 关掉「自动管理」，打开允许自启动/后台活动",
        ],
        "call_recording": [
            "普通电话自动录音：打开系统「电话」App（com.android.contacts / com.huawei.contacts）→ 右上角更多/设置 → 通话自动录音 → 开启「所有通话自动录音」",
            "微信/应用语音自动录音：打开系统「录音机」App（com.android.soundrecorder / com.huawei.soundrecorder / com.hihonor.soundrecorder）→ 设置里检查是否有应用通话录音并开启；若该机型系统确实不支持微信内录，亲自核实后如实告知用户",
        ],
        "dialer_pkgs": ["com.android.contacts", "com.huawei.contacts", "com.hihonor.contacts", "com.android.dialer"],
        "recorder_pkgs": ["com.android.soundrecorder", "com.huawei.soundrecorder", "com.hihonor.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/Sounds/CallRecord"),
            ("call2", "/sdcard/Recordings/Call"),
            ("call3", "/sdcard/record"),
        ],
        "miui_appops": [],
    },
    "oppo": {
        "display": "OPPO / 一加 / 真我（ColorOS）",
        "dev_options": "设置 → 关于本机 → 版本信息 → 连续点击「版本号」7 次",
        "usb_debug": "设置 → 系统设置 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「禁止权限监控」（开发者选项最底部，否则可能拦 ADB 模拟点击与授权）",
        ],
        "sideload_warnings": [
            "非官方商店安装会弹出安全检测或密码确认，点「仍要安装 / 无视风险安装」即可。",
            "Android 13+ 若受限开关灰色，进应用信息右上角「⋮」点「允许受限设置」。",
        ],
        "keep_alive": [
            "设置 → 应用 → 应用管理 → Daily Pilot → 耗电管理 → 允许完全后台行为、允许自启动",
        ],
        "call_recording": [
            "普通电话自动录音：打开系统「电话」App（com.android.contacts / com.oplus.dialer）→ 右上角设置 → 通话录音 → 开启「所有通话自动录音」",
            "微信/应用通话录音：打开系统「录音机」或「设置 → 应用 → 通话设置 / 录音机」检查并开启应用通话录音（勾选微信）",
        ],
        "dialer_pkgs": ["com.android.contacts", "com.oplus.dialer", "com.android.dialer"],
        "recorder_pkgs": ["com.coloros.soundrecorder", "com.oneplus.soundrecorder", "com.android.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/Music/Recordings/Call Recordings"),
            ("call2", "/sdcard/Recordings/Call Recordings"),
            ("app_call", "/sdcard/Music/Recordings/App Recordings"),
        ],
        "miui_appops": [],
    },
    "vivo": {
        "display": "vivo / iQOO（OriginOS）",
        "dev_options": "设置 → 系统管理 → 关于手机 → 版本信息 → 连续点击「软件版本号」7 次",
        "usb_debug": "设置 → 系统管理 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「USB 模拟点击」（否则 AI 点击屏幕会被拦截）",
            "打开「允许通过 USB 安装应用」",
        ],
        "sideload_warnings": [
            "安装非商店 APK 时可能弹出风险提示或需要输入 vivo 账号密码，确认并点「继续安装」即可。",
            "Android 13+ 若受限开关灰色，进应用信息右上角「⋮」点「允许受限设置」。",
        ],
        "keep_alive": [
            "设置 → 应用与权限 → 权限管理 → 自启动 → 打开 Daily Pilot；电池 → 后台耗电管理 → 允许后台高耗电",
        ],
        "call_recording": [
            "普通电话自动录音：打开「设置 → 应用与权限 → 系统应用设置 → 电话 → 通话录音」→ 选「所有通话自动录音」",
            "微信/应用通话录音：打开「设置 → 应用与权限 → 系统应用设置 → 录音机 → 应用通话录音」（或打开录音机 App 设置）→ 开启并勾选「微信」",
        ],
        "dialer_pkgs": ["com.android.contacts", "com.android.dialer"],
        "recorder_pkgs": ["com.android.bbksoundrecorder", "com.vivo.soundrecorder", "com.android.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/Record/Call"),
            ("app_call", "/sdcard/Record/AppCall"),
            ("call2", "/sdcard/Recordings/Call"),
        ],
        "miui_appops": [],
    },
    "samsung": {
        "display": "三星（One UI）",
        "dev_options": "设置 → 关于手机 → 软件信息 → 连续点击「编译编号」7 次",
        "usb_debug": "设置 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [],
        "sideload_warnings": [
            "如果开启了「自动拦截程序（Auto Blocker）」，请在「设置 → 安全和隐私 → 自动拦截程序」里临时关闭，否则会禁止 USB 安装与 ADB 指令。",
        ],
        "keep_alive": [
            "设置 → 应用程序 → Daily Pilot → 电池 → 选「不受限制」",
        ],
        "call_recording": [
            "国行三星：打开「电话」App（com.samsung.android.dialer）→ 右上角设置 → 录制通话 → 开启「自动录制通话」（海外版因地区法规可能无此开关，AI 亲自打开核实后告知用户）",
        ],
        "dialer_pkgs": ["com.samsung.android.dialer", "com.android.dialer"],
        "recorder_pkgs": ["com.sec.android.app.voicenote", "com.android.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/Recordings/Call"),
            ("call2", "/sdcard/Call"),
        ],
        "miui_appops": [],
    },
    "generic": {
        "display": "原生安卓 / 其他品牌",
        "dev_options": "设置 → 关于手机 → 连续点击「版本号 / Build number」7 次",
        "usb_debug": "设置 → 系统 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "如点击/安装被拦，检查开发者选项中是否有「USB 安装」「安全调试 / 模拟点击」「禁止权限监控」开关",
        ],
        "sideload_warnings": [
            "非应用商店安装弹风险提示时选择「仍要安装 / 继续安装」；Android 13+ 若权限灰色，在应用详情右上角「⋮」点「允许受限设置」。",
        ],
        "keep_alive": [
            "设置 → 应用 → Daily Pilot → 电池 → 选「不受限制 / 不优化」",
        ],
        "call_recording": [
            "系统通话自动录音：AI 直接打开系统「电话」与「录音机」App 设置，依次开启「通话自动录音」与「应用通话录音（微信）」；若该机型系统确无某项开关，核实后如实告知用户。",
        ],
        "dialer_pkgs": ["com.android.contacts", "com.android.dialer", "com.google.android.dialer"],
        "recorder_pkgs": ["com.android.soundrecorder"],
        "call_rec_dirs": [
            ("call", "/sdcard/Recordings/Call"),
            ("call2", "/sdcard/Sounds/CallRecord"),
            ("call3", "/sdcard/MIUI/sound_recorder/call_rec"),
            ("app_call", "/sdcard/MIUI/sound_recorder/app_rec"),
        ],
        "miui_appops": [],
    },
}


def detect_brand_key(manufacturer: str = "", brand: str = "") -> str:
    raw = f"{manufacturer} {brand}".lower()
    if any(k in raw for k in ("xiaomi", "redmi", "poco")):
        return "xiaomi"
    if any(k in raw for k in ("huawei", "honor")):
        return "huawei"
    if any(k in raw for k in ("oppo", "oneplus", "realme")):
        return "oppo"
    if any(k in raw for k in ("vivo", "iqoo")):
        return "vivo"
    if "samsung" in raw:
        return "samsung"
    return "generic"


def get_brand_guide(brand_key: str) -> dict[str, Any]:
    """The guide for one brand, plus `owner_steps`: everything only the owner can do, in order, to be said in one
    go. The extra switches sit on the same developer-options page as USB debugging and some need the owner's
    account or a countdown; an AI cannot flip them (it cannot tap or install until they are on)."""
    guide = dict(BRAND_GUIDES.get(brand_key, BRAND_GUIDES["generic"]))
    guide["owner_steps"] = [
        guide["dev_options"],
        guide["usb_debug"],
        *[f"同一页里：{x}" for x in guide.get("extra_switches", [])],
        "用数据线把手机连到电脑；手机弹出「允许 USB 调试吗」时，勾上「一律允许」再点「允许」",
    ]
    guide["owner_note"] = "这几步只有手机的主人能做，请一次说全：等装到一半再让他回去开开关，最容易卡住。之后的事都由 AI 来。"
    return guide


def translate_adb_error(stderr: str, brand_key: str = "generic") -> dict[str, Any]:
    """Translate raw ADB error output into a structured code + plain Chinese next step."""
    low = (stderr or "").lower()
    guide = get_brand_guide(brand_key)

    if "unauthorized" in low:
        return {
            "code": "ERR_UNAUTHORIZED",
            "title": "手机还没点「允许 USB 调试」",
            "user_action": "请解锁手机屏幕，在弹出的「允许 USB 调试吗？」窗口勾选「一律允许使用这台计算机进行调试」，然后点「允许」。如没弹窗，拔下数据线重插一次。",
            "raw": stderr.strip(),
        }
    if "install_failed_older_sdk" in low or "parse" in low:
        return {
            "code": "ERR_ANDROID_VERSION_TOO_OLD",
            "title": "安装包与手机系统版本不兼容（解析软件包失败）",
            "user_action": "请先运行 `daily-pilot update` 获取最新版全兼容 APK（已支持 Android 8.0 / API 26 及以上），再重试安装。",
            "raw": stderr.strip(),
        }
    if any(k in low for k in (
        "install_failed_user_restricted",
        "install_canceled_by_user",
        "install_failed_verification_failure",
        "install_failed_aborted",
    )):
        extra = "；".join(guide["extra_switches"]) or "允许 USB 安装"
        sideload = " ".join(guide.get("sideload_warnings", []))
        return {
            "code": "ERR_USB_INSTALL_RESTRICTED",
            "title": "手机拦截了非商店 APK 安装（或倒计时内未点确认）",
            "user_action": f"因为这是开源自编安装包而非应用商店上架，系统会做安全拦截。请按步骤处理：① {extra}；② {sideload} 然后让 AI 重新推装。",
            "raw": stderr.strip(),
        }
    if "inject_events" in low or "securityexception" in low:
        extra = "；".join(guide["extra_switches"]) or "打开 USB 调试安全设置/模拟点击"
        return {
            "code": "ERR_INJECT_EVENTS",
            "title": "手机拒绝了 AI 模拟点击（缺少安全调试开关）",
            "user_action": f"这是国产安卓的安全保护。请打开开发者选项：{extra}。",
            "raw": stderr.strip(),
        }
    if "no devices/emulators found" in low or "device not found" in low:
        return {
            "code": "ERR_NO_DEVICE",
            "title": "电脑没有检测到安卓手机",
            "user_action": "请检查：① 数据线已插紧且不是「仅充电线」（换一根能传数据的线）；② 手机已开「USB 调试」；③ 手机下拉通知栏把 USB 用途切到「传输文件 / MTP」；④ Windows 可在设备管理器检查有无黄色感叹号驱动。",
            "raw": stderr.strip(),
        }
    if "offline" in low:
        return {
            "code": "ERR_DEVICE_OFFLINE",
            "title": "设备处于 offline 离线状态",
            "user_action": "如果走无线连接，手机重启后无线端口会失效；请插一次 USB 线（或在手机 Daily Pilot App 点「开启无线恢复」），然后重试。",
            "raw": stderr.strip(),
        }
    if "adb local network blocked" in low:
        return {
            "code": "ERR_ADB_LOCAL_NETWORK",
            "title": "macOS 拦住了后台 adb 的局域网访问",
            "user_action": "macOS 拦截了后台进程启动的 adb 访问局域网（No route to host）：如果是定时后台触发，请运行 `daily-pilot collect --install-schedule` 启用独立 adb 服务；也可在已授权的终端手动执行 `adb kill-server && adb start-server` 后重试。",
            "raw": stderr.strip(),
        }
    if "connection refused" in low or "failed to connect" in low:
        return {
            "code": "ERR_WIRELESS_5555_LOST",
            "title": "无线调试端口连不上（常见于手机重启或换了 Wi-Fi）",
            "user_action": "① 确认手机和电脑在同一个 Wi-Fi 下；② 如果手机刚重启过，在手机打开 Daily Pilot App 点「无线恢复」按钮，或临时插一次 USB 线运行 `daily-pilot phone wireless`。",
            "raw": stderr.strip(),
        }
    return {
        "code": "ERR_ADB_UNKNOWN",
        "title": "ADB 命令执行失败",
        "user_action": "请把下面的原始报错交给 AI 助手排查。",
        "raw": stderr.strip(),
    }
