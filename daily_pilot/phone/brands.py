"""Brand-specific Android setup steps and beginner-friendly error translation."""

from __future__ import annotations

from typing import Any

BRAND_GUIDES: dict[str, dict[str, Any]] = {
    "xiaomi": {
        "display": "小米 / 红米（HyperOS / MIUI）",
        "dev_options": "设置 → 我的设备 → 全部参数与信息 → 连续点击「OS 版本 / MIUI 版本」7 次",
        "usb_debug": "设置 → 更多设置 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「USB 安装」（装 App 需要，否则会报 INSTALL_FAILED_USER_RESTRICTED）",
            "打开「USB 调试（安全设置）」（AI 模拟点击/滑动必须开！需要登录小米账号并插 SIM 卡，按提示等倒计时点确认）",
        ],
        "keep_alive": [
            "设置 → 应用设置 → 应用管理 → Daily Pilot → 开启「自启动」",
            "同一页面 → 省电策略 → 选「无限制」",
            "多任务卡片界面长按 Daily Pilot → 点小锁图标锁定后台",
        ],
        "miui_appops": ["10008", "10020", "10021"],
    },
    "huawei": {
        "display": "华为 / 荣耀（HarmonyOS / MagicOS）",
        "dev_options": "设置 → 关于手机 → 连续点击「版本号」7 次（需要输入锁屏密码）",
        "usb_debug": "设置 → 系统和更新 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [
            "打开「仅充电模式下允许 ADB 调试」",
            "打开「允许通过 ADB 安装应用」（若有该选项）",
        ],
        "keep_alive": [
            "设置 → 应用和服务 → 应用启动管理 → 找到 Daily Pilot → 关掉「自动管理」，打开允许自启动/后台活动",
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
        "keep_alive": [
            "设置 → 应用 → 应用管理 → Daily Pilot → 耗电管理 → 允许完全后台行为、允许自启动",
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
        "keep_alive": [
            "设置 → 应用与权限 → 权限管理 → 自启动 → 打开 Daily Pilot；电池 → 后台耗电管理 → 允许后台高耗电",
        ],
        "miui_appops": [],
    },
    "samsung": {
        "display": "三星（One UI）",
        "dev_options": "设置 → 关于手机 → 软件信息 → 连续点击「编译编号」7 次",
        "usb_debug": "设置 → 开发者选项 → 打开「USB 调试」",
        "extra_switches": [],
        "keep_alive": [
            "设置 → 应用程序 → Daily Pilot → 电池 → 选「不受限制」",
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
        "keep_alive": [
            "设置 → 应用 → Daily Pilot → 电池 → 选「不受限制 / 不优化」",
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
    return BRAND_GUIDES.get(brand_key, BRAND_GUIDES["generic"])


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
    if "install_failed_user_restricted" in low or "install_canceled_by_user" in low:
        extra = "；".join(guide["extra_switches"]) or "允许 USB 安装"
        return {
            "code": "ERR_USB_INSTALL_RESTRICTED",
            "title": "手机拦截了 USB 安装（或未在倒计时内点确认）",
            "user_action": f"请在手机开发者选项中确认开启「{extra}」。然后让 AI 重试安装，同时盯着手机屏幕，弹窗出现时立刻点「继续安装」。",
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
