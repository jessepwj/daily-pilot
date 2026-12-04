---
name: daily-pilot-phone
description: 控制已接入的安卓手机：读屏（无障碍树+截屏+跨平台OCR）、点击文字或坐标、滑动、输入、按键、后台直接读取短信验证码、切换同Wi-Fi无线连接、手机重启后免插线恢复ADB、以及拉取伴侣App记录。当用户让你「帮我操作手机」「在手机上点/发/查」「读一下手机短信验证码」「手机连不上了恢复一下」时触发。
---

# Daily Pilot 安卓手机控制（日常使用）

手机已通过 `daily-pilot-setup` 接好后，用本 Skill 执行所有安卓手机操作。

## 交互与自愈原则

1. **先看再点，点完复核**：不要凭记忆盲点坐标；每次关键动作后用 `daily-pilot phone look` 确认页面真的跳过去了。
2. **尊重用户正在用手机**：`look` 会返回 `screen_on`；如果是后台例行任务且用户正在亮屏玩手机，除非用户当场吩咐，否则先问一句再动，不抢屏幕。
3. **不丢灵活自愈能力**：
   - 无障碍树为空（如微信聊天列表、部分游戏/H5 页面）时，自动改用 `look` 返回的跨平台 OCR 坐标或直接看 `screenshot` 图片判断点击位置。
   - 遇到 `ERR_WIRELESS_5555_LOST`（手机重启后无线端口失效），先引导用户在手机点一下 Daily Pilot App 的「无线恢复」按钮，再跑 `daily-pilot phone restore-wireless` 自动找回连接。
   - 遇到 `ERR_INJECT_EVENTS` / `ERR_UNAUTHORIZED` 等环境变化，按返回提示协助修复后再继续原任务，不要直接放弃。
4. **收尾检查与更新提醒**：
   - 执行完用户交代的操作，必须最后看一眼屏幕确认真正完成（例如发消息确认没有红色感叹号、下单前若涉及花钱或不可逆删除先给用户出选择题确认）。
   - 如果命令输出带 `[UPDATE_AVAILABLE]`，顺口提醒用户可运行 `daily-pilot update` 整体更新。

---

## 常用命令速查

| 目的 | 命令 |
|---|---|
| 看当前屏幕（UI树 + 截图 + OCR） | `daily-pilot phone look --json` |
| 快速截屏（优先 14KB `plfd` 快通道） | `daily-pilot phone shot --json` |
| 按文字自动查找并点击 | `daily-pilot phone tap --text "发送" --json` |
| 按坐标点击 | `daily-pilot phone tap --x 540 --y 1200 --json` |
| 滑动 / 翻页 | `daily-pilot phone swipe 540 1800 540 600 --ms 300` |
| 输入文字 | `daily-pilot phone type "hello"` |
| 按系统键 | `daily-pilot phone key home`（支持 `home/back/enter/power/wakeup`） |
| **后台直接读短信验证码**（默认关闭，需先按需开启） | `daily-pilot phone sms-codes --limit 5 --json` |
| 插线切同 Wi-Fi 无线调试 | `daily-pilot phone wireless --json` |
| 配通出门 5G 跨网远程控制（Tailscale） | `daily-pilot phone remote-setup --json` |
| 重启后自动扫描恢复无线 ADB | `daily-pilot phone restore-wireless --json` |
| 伴侣 App 自检 / 状态 | `daily-pilot phone ctl selftest --json` |
| 安全拉取伴侣录音/通知/定位 | `daily-pilot phone pull --json` |

## 实用经验

- **读验证码（按需开启）**：短信权限默认关闭保护隐私；若用户说想让 AI 自动读短信验证码，先征得确认，再执行 `daily-pilot setup apply --json-data '{"phone.allow_sms_read":true}'` 和 `daily-pilot phone grant --with-sms`，之后即可用 `sms-codes` 后台秒读而不切走当前页面。
- **中文输入**：若目标 App 没响应广播输入，可先通过 `look` 确认输入框焦点，必要时协助用户装好 ADBKeyBoard 或走剪贴板粘贴。
- **出门 5G 远程控制**：如果用户想带手机出门用 5G 也能远程控制，直接跑 `daily-pilot phone remote-setup --json` 引导配通 Tailscale（并提醒单 VPN 冲突）。AI 眼镜等外设仅在用户主动问起时再展开。
