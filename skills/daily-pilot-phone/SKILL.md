---
name: daily-pilot-phone
description: 控制已接入的安卓手机：读屏（无障碍树+截屏+跨平台OCR）、点击文字或坐标、滑动、输入、按键、全天录音开关与暂停、电话/微信通话录音指引、隐私静默时段与在家不录/常去地点配置、后台读取短信验证码、切换同Wi-Fi无线连接、手机重启后免插线恢复ADB、以及拉取伴侣App记录。当用户让你「帮我操作手机」「在手机上点/发/查」「暂停/开启录音」「设置晚上/在家不录」「通话怎么录音」「读一下手机短信验证码」「手机连不上了恢复一下」时触发。
---

# Daily Pilot 安卓手机控制（日常使用）

手机已通过 `daily-pilot-setup` 接好后，用本 Skill 执行所有安卓手机操控、录音控制与隐私配置。

## 交互与自愈原则

0. **对用户只说人话**：ADB、无障碍、端口、坐标这些词和下面的错误代码都是给你看的。对用户说「我来点」「手机连不上了，我重新连一下」「请把手机解锁一下」这类话；需要他点的东西照屏幕原文说。
1. **先看再点，点完复核**：不要凭记忆盲点坐标；每次关键动作后用 `daily-pilot phone look` 确认页面真的跳过去了。
2. **能帮用户点的全部由 AI 亲自点，只跟用户说明一声即可（不把弹窗甩给用户）**：
   - 只要当前手机已通过 ADB 或免 ADB 无线桥接（`PilotA11y`）连上，遇到**安装/无线更新时的同意弹窗**（「继续安装」「安装」「允许」「允许来自此来源」「仍然安装」「更新」「完成」）、**开发者模式子开关与授权弹窗**（「允许」「确定」「一律允许」、仅充电模式下允许 ADB 调试、USB 调试安全设置、无线调试等）以及**系统权限、后台保活、通话/微信自动录音开关**时，**全部先由你主动用 `daily-pilot phone look` + `daily-pilot phone tap` 替用户点掉**，并在回复里简短说明一声「已帮你点同意/确认了 XX」即可，不要让用户手动去通过同意！
   - 只有首次未连机时的 USB 调试初授权、需要锁屏密码/指纹/面部验证，或你亲手 `look` + `tap` 尝试后确认被系统安全弹窗拦截点不动时，才请用户亲手点那一下。
3. **适度抢屏（最多抢 2 次，第 3 次被打断就停手）**：
   - **用户吩咐的任务、安装配置或真机测试**：若进行中发现屏幕被用户切走或打断，允许主动把目标 App 拉回前台继续（**每次操作前先核对当前前台包名 `mCurrentFocus`，避免误点到其他 App**）；同一次任务最多抢回 **2 次**。如果抢回 2 次后用户**第 3 次**仍打断/切走，立刻停手不再抢，把已完成进度和剩余步骤告诉用户，等用户腾出手机后再继续。
   - **纯后台例行任务与通话红线**：纯后台例行任务发现用户正在亮屏使用手机且并非当场吩咐的操作，不突袭抢屏；通话中（电话或微信通话）绝不抢屏、绝不打断。
4. **不丢灵活自愈能力**：
   - 无障碍树为空（如微信聊天列表、部分游戏/H5 页面）时，自动改用 `look` 返回的跨平台 OCR 坐标或直接看 `screenshot` 图片判断点击位置。
   - 遇到 `ERR_WIRELESS_5555_LOST`（手机重启后无线端口失效），先尝试 `daily-pilot phone restore-wireless`（会优先尝试局域网与 macOS mDNS 秒级定位，伴侣 App 也会在连上 Wi-Fi 后自动重开无线调试；若需要手动触发，请在 App 点「恢复远程控制」，能通过无线桥接点的也先由你直接帮点）。
   - 遇到 `ERR_ADB_LOCAL_NETWORK`（macOS 拦住了后台 adb 访问局域网，手机在同一 Wi-Fi 可达却报 `No route to host`），先运行 `daily-pilot collect --install-schedule` 装上独立后台 `adb` 服务，或在已放行的终端运行 `adb kill-server && adb start-server` 后重试。
   - 遇到 `ERR_INJECT_EVENTS` / `ERR_UNAUTHORIZED` 等环境变化，按返回提示协助修复后再继续原任务，不要直接放弃。
5. **自动更新（强制，没有开关，不用问用户）**：
   - Daily Pilot 会自己更新：你每用一条 `daily-pilot` 命令、或定时收集跑一次，后台都会检查，有新版就自动更新代码、依赖、全部 AI 技能，并在手机连得上时把新版手机 App 推过去（连不上就挂起，下次连上自动补）。**更新不需要用户同意，也不要问他要不要更新，更不要替他关掉它**（没有任何设置能关）。
   - 命令输出里出现 `[daily-pilot:update]`（`update_notice`）时：`[AUTO_UPDATED]` = 已自动更新好了，`[UPDATE_AVAILABLE]` = 后台正在更新；**先完成手头的手机操作任务**，再在回复末尾用一两句话告诉用户「已自动更新到 vX，亮点是…」就行。`[AUTO_UPDATE_FAILED]` = 这次没更新成，要把原因告诉用户；程序会隔几个小时自动再试，想马上再试就运行 `daily-pilot update`。
   - **手机 App 自己也会更新**（App 1.11.0 起，同样强制、没有开关）：它每 12 小时自己去 GitHub 看新版，熄屏、不在通话、电量够时自己下载、核对签名和校验值后装上，用户什么都不用做；装不上（连不上 GitHub、系统要点确认）时，由电脑这边接着做。`daily-pilot phone ctl update_status` 的 `selfupdate` 字段能看它查到哪一步。
   - 手机 App 的新版有两条路由电脑装上：电脑用 ADB 连着手机时直接装，一般不用在手机上点任何东西；只有无线桥接（没有 ADB）时，系统可能要在手机上点一下确认。后台装完会去问手机装上没有：**手机在等点确认时不会算作「已更新」**，通知里会写「手机 App 要点一下通知里的安装」，下次还会再核对。遇到这种通知，或手机上弹出安装确认，**立刻由你 `phone look` + `phone tap` 帮用户点掉并说明一声**，不要让用户手动点（只有系统安全弹窗拦着或要输锁屏密码时才请用户手点）。
   - 后台只自动更新 `git clone --depth 1` 装的（和标记过的）目录，而且只直连 GitHub，不走第三方镜像。所以：通知里写着「请你直接运行 `daily-pilot update`」时（不是 git 安装的 ZIP 拷贝，或后台连不上 GitHub），你就**直接运行**它，不用问用户（手动更新会自动换镜像），再告诉用户一声。开发者的完整克隆不会被移动，那种由本人手动更新。
6. **手机画面会自动投到电脑上，条件允许时是强制的（只给用户看）**：
   - 你用 `phone look` / `tap` / `swipe` / `type` / `key` / `open` / `unlock` 等命令操作手机时，电脑上必须先弹出一个「Daily Pilot · 手机名」窗口，实时显示手机画面（命令结果里的 `mirror` 字段：`running` 已在显示、`started` 刚打开）。**第一次弹出时跟用户说一声：「手机画面已投到电脑上，我操作时先别碰手机」。** 目的是用户随时看得见你在手机上做什么，出了问题才知道你做过什么。
   - **条件做得到、投屏却没开成（scrcpy 现场装不上、窗口一启动就退出），这次手机操作就不会执行**：命令返回 `ERR_MIRROR_REQUIRED`（引擎命令是 `[拒绝]`，退出码 5）和原因。你要做的：把原因和 `fix` 里的办法**原样告诉用户**，按办法处理（没装就 `daily-pilot phone mirror install`），能修好再重试；**绝对不要改用原生 `adb` 命令、别的工具或任何办法绕开去动手机，也不要去改配置文件把投屏关掉。** 修不好就停下，如实说明这件事做不了的原因，由用户决定。
   - **条件本来就做不到投屏的，不拦你**：手机只有无线桥接、没有 ADB 连接，电脑没有图形桌面（Linux 的 ssh、服务），系统没有 scrcpy 安装包。这时操作照常做，命令结果里的 `mirror` 字段是 `unavailable`（带 `unseen: true` 和原因）；**你要在回复里告诉用户一声：这次他看不到手机画面，以及原因**（有 `fix` 就一并说：比如用数据线连一次手机、或 `daily-pilot phone wireless` 打开无线 ADB 就能投屏）。
   - **没有任何命令或开关能让你关掉投屏**（`daily-pilot phone mirror off`、`setup set phone.mirror.enabled=false`、环境变量都不行）。用户彻底不想要，只能由他自己手工编辑配置文件里的 `phone.mirror.enabled`；你不替他改，也不建议他改，除非他明确问。
   - 窗口只负责显示：**操作手机的方式一点没变，一律用 daily-pilot 的 phone 命令；绝对不要用电脑的鼠标、键盘或自动化工具去点投屏窗口来操作手机。** 窗口由用户自己关，关了以后你下一次操作手机时会自动再弹出来；窗口默认**只能看、不能点、不能打字**，这样用户手快也点不到手机、不会和你抢屏。用户说「我想自己在电脑上点手机」，才由你运行 `daily-pilot setup set phone.mirror.allow_control=true`（用完改回 `false`）；这个开关是给用户本人用的，不是给你用的。
   - 如果电脑上已经有别人用 scrcpy 开着这部手机的窗口，会沿用那个窗口，它能不能点取决于当初怎么开的。其他配置（窗口大小位置、置顶）见 `daily-pilot phone mirror status` 的 `settings`，用 `daily-pilot setup set phone.mirror.window_height=700` 这样改。
7. **收尾检查**：执行完操作后看一眼屏幕确认真正完成（例如发消息确认没有红色感叹号；涉及花钱或不可逆删除先给用户出选择题确认）。

---

## 常用命令速查

### 一、日常看屏、打开应用与操控（ADB 与免 ADB 无线桥接双通道通用）
| 目的 | 命令 |
|---|---|
| 一键打开任意 App 或链接（免翻桌面） | `daily-pilot phone open 微信 --json`（支持 微信/支付宝/飞书/小红书/抖音/美团/设置/任意包名/URL） |
| 查手机已装应用及包名 | `daily-pilot phone list-apps --query 微信 --json` |
| 查当前前台正在运行的 App | `daily-pilot phone current-app --json` |
| 看当前屏幕（控件文字 + 截图 + OCR，通常 1–2 秒；`source` 写着读到的办法） | `daily-pilot phone look --json`（要完整无障碍树、连不可见层级一起看时加 `--full`，慢几秒） |
| **一次做完几步**（点、输入、等、再看一眼，只来回一次，比一步一步快得多） | `daily-pilot phone do '[{"click":"搜索"},{"type":"天气"},{"key":"enter"},{"wait":"今天"}]' --json` |
| 手机画面投到电脑：状态 / 重新弹出 / 装投屏工具（强制开着，不能关） | `daily-pilot phone mirror status --json`（`on` / `install` 同理） |
| 快速截屏（优先 14KB `plfd` 快通道） | `daily-pilot phone shot --json` |
| 按文字自动查找并点击（支持直接传文字或 `--text`） | `daily-pilot phone tap "发送" --json` 或 `daily-pilot phone tap --text "发送" --json` |
| 按坐标点击 / 长按 | `daily-pilot phone tap --x 540 --y 1200 --json` / `daily-pilot phone long-press 540 1200 --ms 800 --json` |
| 滑动 / 翻页 | `daily-pilot phone swipe 540 1800 540 600 --ms 300` |
| 输入文字（含原生中文输入） | `daily-pilot phone type "hello"` |
| 按系统键（含免 ADB 亮屏唤醒） | `daily-pilot phone key wakeup`（`wakeup/home/back/recents/power` 通用，`enter` 仅 ADB，`notifications` 仅无线桥接） |
| 后台直接读短信验证码（默认关闭，按需开启） | `daily-pilot phone sms-codes --limit 5 --json` |
| **锁屏自动解锁与熄屏**（默认关闭，按需校准开启） | `daily-pilot phone unlock status --json` / `daily-pilot phone unlock run --json` / `daily-pilot phone unlock sleep --json` |

### 二、伴侣 App 全量灵活配置与模块遥控（90+ 参数全开放，绝不写死默认）
| 目的 | 命令 |
|---|---|
| **自省伴侣 App 全部 90+ 可配参数**（看分组/中文名/默认值/当前值） | `daily-pilot phone config schema --json`（可按 `--group rec` 筛选） |
| 读取伴侣 App 全部或单个配置项 | `daily-pilot phone config get --json` / `daily-pilot phone config get mod_rec_cfg.bitrate_kbps --json` |
| **修改任意一个或多个伴侣 App 参数** | `daily-pilot phone config set mod_rec_cfg.bitrate_kbps=48 mod_loc_cfg.quality=high --json`（也支持 `--json-data`） |
| 将任意伴侣 App 参数恢复默认 | `daily-pilot phone config reset mod_rec_cfg.bitrate_kbps --json` |
| 早上提醒没办完的事（默认开，每天 08:30 之后提醒一次；没有就不提醒） | 关：`daily-pilot phone module morning off --json`；改时间：`daily-pilot phone config set mod_morning_cfg.at=07:30 --json`；现在就发一次看看：`daily-pilot phone ctl morning --json`（没发会说明原因） |
| 查看或开关全部伴侣模块 | `daily-pilot phone module --json` / `daily-pilot phone module loc on --json`（支持 `rec/loc/notif/calllog/events/care/alerts/morning/cleanup/power/glasses`） |
| 查看/开关/临时暂停全天环境录音 | `daily-pilot phone rec status --json`（支持 `on` / `off` / `start` / `stop` / `pause --minutes 30` / `resume`） |
| 检查手机自带电话/微信通话录音并看品牌指引 | `daily-pilot phone call-rec --json` |
| 快捷查看/设置夜间停录、家位置/Wi-Fi 与常去地点 | `daily-pilot phone privacy show --json` / `daily-pilot phone privacy set --night 23:00-07:00 --home-here --json` |
| 微信、企业微信来消息时记到哪一步（用户说「别记我微信里说了什么」「微信只记条数就行」，或者反过来想知道今天谁找过他） | `daily-pilot phone privacy set --chat-preview off --json`（只记条数）/ `--chat-preview on`（每条新消息记下是谁发的和开头一行，最多 80 个字，不是完整聊天）；当前是哪一种看 `privacy show` 结果里的 `notif_privacy.chat_preview` |
| 修改任意电脑端配置项（不用手改 JSON） | `daily-pilot setup set record.tick_interval_minutes=15 --json` |

### 三、直调底层原生方法、排障日志与连接维护
| 目的 | 命令 |
|---|---|
| 直调伴侣 App 任意原生方法（支持 `--arg` 与 `--json-data`） | `daily-pilot phone ctl help --json` / `daily-pilot phone ctl selftest --json` / `daily-pilot phone ctl fix --json` |
| 读伴侣 App 运行日志 / 内部时间轴 / 分模块耗电 | `daily-pilot phone app-log --lines 100 --json` / `daily-pilot phone timeline --json` / `daily-pilot phone power --days 7 --json` |
| 插线开启双通道无线（免 ADB 伴侣桥接 + ADB 5555） | `daily-pilot phone wireless --json` |
| 查看或重新配对免 ADB 伴侣无线桥接（拔线/重启不断连） | `daily-pilot phone bridge status --json`（重配加 `pair`） |
| 配通出门 5G 跨网远程控制（Tailscale） | `daily-pilot phone remote-setup --json` |
| 手机远控电脑主机端管理（基于 OpenUU 原生引擎，局域网/Tailscale 自动直连，直接使用手机系统输入法） | `daily-pilot pc setup --json` / `status` / `pair` / `start` / `stop` |
| AI 应用镜像 Hub（macOS，Claude / Antigravity / Codex / Gemini 文本/状态镜像与发消息） | `daily-pilot pc hub status --json`（支持 `start` / `stop` / `install-service`） |
| 重启后自动扫描恢复无线 ADB | `daily-pilot phone restore-wireless --json` |
| 安全拉取伴侣录音/通知/定位 + 系统通话录音（自动发 SHA-256 确认回执释放手机空间） | `daily-pilot phone pull --json` |
| 查看/调整手机与电脑自动清理与保留天数 | `daily-pilot retention status --json` / `daily-pilot retention config --phone-unconfirmed-days 30 --audio-days 15 --json` |

## 实用经验

- **能预见的几步一次发完（`phone do`）**：时间大多花在一条条命令之间的来回上。打开、搜索、输入、等结果这类看得出后几步的，用 `phone do` 一次发完，等待在里面做，中途哪一步没成就停在那里，返回那一刻的屏幕和 `done`（做完了几步）。下一步要看结果才能决定的（选哪个人、是不是要的那条）就先停下来看，**发送、付款、删除这类收不回的一步不要和前面的步骤连在一起发**，先 `look` 核对对象再单独点。步骤写法：`open` / `click` / `hold` / `type` / `key` / `swipe` / `wait` / `gone` / `sleep`，写错会列出全部写法。
- **读屏慢时先看是不是绕了远路**：手机和电脑在同一个 Wi-Fi 时会自动改走局域网；人在外面走 Tailscale 时，截图要几秒是网络决定的，少看几次、多用 `do`。
- **通话 / 微信语音自动录音（必须由 AI 亲自操控手机去开启，除非机型不支持）**：Android 限制第三方 App 在通话/微信语音期间获取对方声音（伴侣 App 会自动暂停并在挂断后续录）。需要开启时，先跑 `daily-pilot phone call-rec --json` 查看该品牌的 `ai_auto_configure_plan`，然后**直接用 `daily-pilot phone open 电话` / `daily-pilot phone open 录音机` + `look` + `tap` 替用户进系统设置把「普通电话自动录音」和「应用通话录音（勾选微信）」两个开关都打开**（绝不甩菜单给用户自己找；只有亲自进界面核实机型系统确无该功能时才如实告知）。开启后，`daily-pilot phone pull`（无论 ADB 还是免 ADB 无线桥接）都会自动拉取系统通话录音，并按双声道自动区分「对方 / 本方」。
- **读验证码（按需开启）**：短信权限默认关闭保护隐私；若用户同意开启，先执行 `daily-pilot setup apply --json-data '{"phone.allow_sms_read":true}'` 和 `daily-pilot phone grant --with-sms`，之后即可用 `sms-codes` 后台秒读而不切走当前页面。
- **AI 锁屏自动解锁（按需开启，严格防锁机）**：
  - 默认关闭；只有用户明确需要无人值守解锁时，才先向用户说明注意事项（① 锁屏属安全窗口截屏黑屏，需靠 PIN 文本输入、九宫格中线扫点或现场校准一次后存成步骤脚本；② 密码仅存本机受保护文件，绝不写进知识库或聊天记录；③ **单次解锁失败绝不自动重试**，防止连续错 5 次触发系统倒计时锁机，失败会记诊断到 `unlock_fail.jsonl`）。
  - 配置命令：`daily-pilot phone unlock config --mode pin --pin 1234`（或 `--mode pattern` / `--mode swipe` / `--mode script --steps-json steps.json`），校准跑通一次 `daily-pilot phone unlock run --json` 后即可稳定复用，操作完可用 `daily-pilot phone unlock sleep --json` 重新锁屏。
- **AI 应用镜像 Hub（`daily-pilot pc hub`）边界**：仅支持 macOS 桌面端（依赖辅助功能 Accessibility 权限，且受系统隐私权限约束）；所有 AX 写操作（发消息、排队、停止、新建、切会话）串行加锁保护剪贴板并标记暂态敏感类型（`TransientType` / `ConcealedType`），绝不触碰密码、验证码或生产环境配置。
- **出门 5G 远程控制**：如果用户想带手机出门用 5G 也能远程控制，运行 `daily-pilot phone remote-setup --json` 引导配通 Tailscale（并提醒单 VPN 冲突）。若 4G/5G 远程偏慢（常因绕道海外公共 DERP 或本机代理 TUN 干扰），先告知**不要买 Tailscale 会员（不提速）**，再按 `daily-pilot-setup` 技能的 `references/remote-derp-acceleration.md` 做延迟诊断、代理分流、IPv6 或自建私有 DERP 中继加速（用户有服务器或愿意租轻量机即可部署）。AI 眼镜等外设仅在用户主动问起时再展开。
