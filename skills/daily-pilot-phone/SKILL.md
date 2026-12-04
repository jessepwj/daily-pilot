---
name: daily-pilot-phone
description: 控制已接入的安卓手机：读屏（无障碍树+截屏+跨平台OCR）、点击文字或坐标、滑动、输入、按键、全天录音开关与暂停、电话/微信通话录音指引、隐私静默时段与在家不录/常去地点配置、后台读取短信验证码、切换同Wi-Fi无线连接、手机重启后免插线恢复ADB、以及拉取伴侣App记录。当用户让你「帮我操作手机」「在手机上点/发/查」「暂停/开启录音」「设置晚上/在家不录」「通话怎么录音」「读一下手机短信验证码」「手机连不上了恢复一下」时触发。
---

# Daily Pilot 安卓手机控制（日常使用）

手机已通过 `daily-pilot-setup` 接好后，用本 Skill 执行所有安卓手机操控、录音控制与隐私配置。

## 交互与自愈原则

1. **先看再点，点完复核**：不要凭记忆盲点坐标；每次关键动作后用 `daily-pilot phone look` 确认页面真的跳过去了。
2. **尊重用户正在用手机**：`look` 会返回 `screen_on`；如果是后台例行任务且用户正在亮屏玩手机，除非用户当场吩咐，否则先问一句再动，不抢屏幕。
3. **不丢灵活自愈能力**：
   - 无障碍树为空（如微信聊天列表、部分游戏/H5 页面）时，自动改用 `look` 返回的跨平台 OCR 坐标或直接看 `screenshot` 图片判断点击位置。
   - 遇到 `ERR_WIRELESS_5555_LOST`（手机重启后无线端口失效），先尝试 `daily-pilot phone restore-wireless`（伴侣 App 会自动重开无线调试端口；若老机型需手点，引导用户在 App 点一下「无线恢复」再重试）。
   - 遇到 `ERR_INJECT_EVENTS` / `ERR_UNAUTHORIZED` 等环境变化，按返回提示协助修复后再继续原任务，不要直接放弃。
4. **自动检查更新（Ego Lite 风格，由用户自己决定是否更新）**：
   - 每条 `daily-pilot` 命令都会自动附带 0ms 缓存更新检测（也可显式运行 `daily-pilot check-update` 或 `python scripts/check_update.py`）。
   - **如果命令输出包含 `[daily-pilot:update]`（或 `[UPDATE_AVAILABLE]` / `update_notice`）**：**先完成当前手机操作任务**，再在回复末尾告诉用户有新版本及亮点，由用户决定是否运行 `daily-pilot update`（未经同意不擅自升级；升级后自动同步新版 Skill）。
5. **收尾检查**：执行完操作后看一眼屏幕确认真正完成（例如发消息确认没有红色感叹号；涉及花钱或不可逆删除先给用户出选择题确认）。

---

## 常用命令速查

### 一、日常看屏、打开应用与操控（ADB 与免 ADB 无线桥接双通道通用）
| 目的 | 命令 |
|---|---|
| 一键打开任意 App 或链接（免翻桌面） | `daily-pilot phone open 微信 --json`（支持 微信/支付宝/飞书/小红书/抖音/美团/设置/任意包名/URL） |
| 查手机已装应用及包名 | `daily-pilot phone list-apps --query 微信 --json` |
| 查当前前台正在运行的 App | `daily-pilot phone current-app --json` |
| 看当前屏幕（UI树 + 截图 + OCR） | `daily-pilot phone look --json` |
| 快速截屏（优先 14KB `plfd` 快通道） | `daily-pilot phone shot --json` |
| 按文字自动查找并点击（支持直接传文字或 `--text`） | `daily-pilot phone tap "发送" --json` 或 `daily-pilot phone tap --text "发送" --json` |
| 按坐标点击 / 长按 | `daily-pilot phone tap --x 540 --y 1200 --json` / `daily-pilot phone long-press 540 1200 --ms 800 --json` |
| 滑动 / 翻页 | `daily-pilot phone swipe 540 1800 540 600 --ms 300` |
| 输入文字（含原生中文输入） | `daily-pilot phone type "hello"` |
| 按系统键（含免 ADB 亮屏唤醒） | `daily-pilot phone key wakeup`（支持 `wakeup/home/back/enter/recents/notifications/power`） |
| 后台直接读短信验证码（默认关闭，按需开启） | `daily-pilot phone sms-codes --limit 5 --json` |
| **锁屏自动解锁与熄屏**（默认关闭，按需校准开启） | `daily-pilot phone unlock status --json` / `daily-pilot phone unlock run --json` / `daily-pilot phone unlock sleep --json` |

### 二、伴侣 App 全量灵活配置与模块遥控（90+ 参数全开放，绝不写死默认）
| 目的 | 命令 |
|---|---|
| **自省伴侣 App 全部 90+ 可配参数**（看分组/中文名/默认值/当前值） | `daily-pilot phone config schema --json`（可按 `--group rec` 筛选） |
| 读取伴侣 App 全部或单个配置项 | `daily-pilot phone config get --json` / `daily-pilot phone config get mod_rec_cfg.bitrate_kbps --json` |
| **修改任意一个或多个伴侣 App 参数** | `daily-pilot phone config set mod_rec_cfg.bitrate_kbps=48 mod_loc_cfg.quality=high --json`（也支持 `--json-data`） |
| 将任意伴侣 App 参数恢复默认 | `daily-pilot phone config reset mod_rec_cfg.bitrate_kbps --json` |
| 查看或开关全部 10 个伴侣模块 | `daily-pilot phone module --json` / `daily-pilot phone module loc on --json`（支持 `rec/loc/notif/calllog/events/care/alerts/cleanup/power/glasses`） |
| 查看/开关/临时暂停全天环境录音 | `daily-pilot phone rec status --json`（支持 `on` / `off` / `start` / `stop` / `pause --minutes 30` / `resume`） |
| 检查手机自带电话/微信通话录音并看品牌指引 | `daily-pilot phone call-rec --json` |
| 快捷查看/设置夜间停录、家位置/Wi-Fi 与常去地点 | `daily-pilot phone privacy show --json` / `daily-pilot phone privacy set --night 23:00-07:00 --home-here --json` |
| 修改任意电脑端配置项（不用手改 JSON） | `daily-pilot setup set record.tick_interval_minutes=15 --json` |

### 三、直调底层 32 个方法、排障日志与连接维护
| 目的 | 命令 |
|---|---|
| 直调伴侣 App 任意原生方法（支持 `--arg` 与 `--json-data`） | `daily-pilot phone ctl help --json` / `daily-pilot phone ctl selftest --json` / `daily-pilot phone ctl fix --json` |
| 读伴侣 App 运行日志 / 内部时间轴 / 分模块耗电 | `daily-pilot phone app-log --lines 100 --json` / `daily-pilot phone timeline --json` / `daily-pilot phone power --days 7 --json` |
| 插线开启双通道无线（免 ADB 伴侣桥接 + ADB 5555） | `daily-pilot phone wireless --json` |
| 查看或重新配对免 ADB 伴侣无线桥接（拔线/重启不断连） | `daily-pilot phone bridge status --json`（重配加 `pair`） |
| 配通出门 5G 跨网远程控制（Tailscale） | `daily-pilot phone remote-setup --json` |
| 重启后自动扫描恢复无线 ADB | `daily-pilot phone restore-wireless --json` |
| 安全拉取伴侣录音/通知/定位 + 系统通话录音 | `daily-pilot phone pull --json` |

## 实用经验

- **通话 / 微信语音自动录音（必须由 AI 亲自操控手机去开启，除非机型不支持）**：Android 限制第三方 App 在通话/微信语音期间获取对方声音（伴侣 App 会自动暂停并在挂断后续录）。需要开启时，先跑 `daily-pilot phone call-rec --json` 查看该品牌的 `ai_auto_configure_plan`，然后**直接用 `daily-pilot phone open 电话` / `daily-pilot phone open 录音机` + `look` + `tap` 替用户进系统设置把「普通电话自动录音」和「应用通话录音（勾选微信）」两个开关都打开**（绝不甩菜单给用户自己找；只有亲自进界面核实机型系统确无该功能时才如实告知）。开启后，`daily-pilot phone pull`（无论 ADB 还是免 ADB 无线桥接）都会自动拉取系统通话录音，并按双声道自动区分「对方 / 本方」。
- **读验证码（按需开启）**：短信权限默认关闭保护隐私；若用户同意开启，先执行 `daily-pilot setup apply --json-data '{"phone.allow_sms_read":true}'` 和 `daily-pilot phone grant --with-sms`，之后即可用 `sms-codes` 后台秒读而不切走当前页面。
- **AI 锁屏自动解锁（按需开启，严格防锁机）**：
  - 默认关闭；只有用户明确需要无人值守解锁时，才先向用户说明注意事项（① 锁屏属安全窗口截屏黑屏，需靠 PIN 文本输入、九宫格中线扫点或现场校准一次后存成步骤脚本；② 密码仅存本机受保护文件，绝不写进知识库或聊天记录；③ **单次解锁失败绝不自动重试**，防止连续错 5 次触发系统倒计时锁机，失败会记诊断到 `unlock_fail.jsonl`）。
  - 配置命令：`daily-pilot phone unlock config --mode pin --pin 1234`（或 `--mode pattern` / `--mode swipe` / `--mode script --steps-json steps.json`），校准跑通一次 `daily-pilot phone unlock run --json` 后即可稳定复用，操作完可用 `daily-pilot phone unlock sleep --json` 重新锁屏。
- **出门 5G 远程控制**：如果用户想带手机出门用 5G 也能远程控制，运行 `daily-pilot phone remote-setup --json` 引导配通 Tailscale（并提醒单 VPN 冲突）。AI 眼镜等外设仅在用户主动问起时再展开。
