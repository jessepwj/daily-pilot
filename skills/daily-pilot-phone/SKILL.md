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

### 一、日常看屏与操控
| 目的 | 命令 |
|---|---|
| 看当前屏幕（UI树 + 截图 + OCR） | `daily-pilot phone look --json` |
| 快速截屏（优先 14KB `plfd` 快通道） | `daily-pilot phone shot --json` |
| 按文字自动查找并点击 | `daily-pilot phone tap --text "发送" --json` |
| 按坐标点击 | `daily-pilot phone tap --x 540 --y 1200 --json` |
| 滑动 / 翻页 | `daily-pilot phone swipe 540 1800 540 600 --ms 300` |
| 输入文字 | `daily-pilot phone type "hello"` |
| 按系统键 | `daily-pilot phone key home`（支持 `home/back/enter/power/wakeup`） |
| 后台直接读短信验证码（默认关闭，按需开启） | `daily-pilot phone sms-codes --limit 5 --json` |

### 二、全天录音、通话录音与隐私/地点控制
| 目的 | 命令 |
|---|---|
| 查看/开关/临时暂停全天环境录音 | `daily-pilot phone rec status --json`（支持 `on` / `off` / `start` / `stop` / `pause --minutes 30` / `resume`） |
| 检查手机自带电话/微信通话录音并看品牌指引 | `daily-pilot phone call-rec --json` |
| 查看当前静默时段、家位置/Wi-Fi与地点规则 | `daily-pilot phone privacy show --json` |
| 设置夜间停录时段（默认推荐 23:00-07:00） | `daily-pilot phone privacy set --night 23:00-07:00 --json`（关闭传 `--night off`） |
| 一键把当前位置+Wi-Fi设为「家」并开启夜间在家不录 | `daily-pilot phone privacy set --home-here --night 23:00-07:00 --night-home-only true --json` |
| 把当前位置标为常去地点（如公司） | `daily-pilot phone privacy set --add-place 公司:work --json` |
| 屏蔽某 App 不记录通知 | `daily-pilot phone privacy set --skip-notif com.example.app --json` |

### 三、连接维护与数据拉取
| 目的 | 命令 |
|---|---|
| 插线开启双通道无线（免 ADB 伴侣桥接 + ADB 5555） | `daily-pilot phone wireless --json` |
| 查看或重新配对免 ADB 伴侣无线桥接（拔线/重启不断连） | `daily-pilot phone bridge status --json`（重配加 `pair`） |
| 配通出门 5G 跨网远程控制（Tailscale） | `daily-pilot phone remote-setup --json` |
| 重启后自动扫描恢复无线 ADB | `daily-pilot phone restore-wireless --json` |
| 伴侣 App 自检 / 状态 | `daily-pilot phone ctl selftest --json` |
| 安全拉取伴侣录音/通知/定位 + 系统通话录音 | `daily-pilot phone pull --json` |

## 实用经验

- **通话 / 微信语音额外录音**：Android 系统限制第三方 App 在通话/微信语音期间获取对方声音（伴侣 App 会自动暂停并在挂断后续录）。想连通话双方声音一起记录，运行 `daily-pilot phone call-rec --json`，把该手机品牌对应的 2 行系统自带「通话自动录音 / 应用通话录音」步骤发给用户打开即可；之后 `daily-pilot phone pull` 会自动拉取并按双声道区分「对方 / 本方」。
- **读验证码（按需开启）**：短信权限默认关闭保护隐私；若用户同意开启，先执行 `daily-pilot setup apply --json-data '{"phone.allow_sms_read":true}'` 和 `daily-pilot phone grant --with-sms`，之后即可用 `sms-codes` 后台秒读而不切走当前页面。
- **出门 5G 远程控制**：如果用户想带手机出门用 5G 也能远程控制，运行 `daily-pilot phone remote-setup --json` 引导配通 Tailscale（并提醒单 VPN 冲突）。AI 眼镜等外设仅在用户主动问起时再展开。
