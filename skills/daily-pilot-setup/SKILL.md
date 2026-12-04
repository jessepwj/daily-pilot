---
name: daily-pilot-setup
description: 手把手引导用户从零安装、配置并体检 Daily Pilot（安卓手机 USB 接入与伴侣 App 安装、录音与隐私规则、Windows 本地微信 4.x 聊天记录读取、轻量化个人记录、Obsidian 第二大脑知识库、AI 会话定时任务、以及整体一键更新）。当用户说「帮我装 Daily Pilot」「连接我的安卓手机」「给手机装 App」「配置微信读取」「配置个人记录/第二大脑」「检查哪里坏了」时触发。
---

# Daily Pilot 安装与体检向导（AI 全包版）

> **支持范围（开场先确认，不在范围内直说不折腾）**：仅支持 **Windows 10/11**（推荐，全功能单机可用）或 **macOS**（微信本地直读仅限 Windows），手机支持 **Android 8.0+（API 26–36，覆盖老华为/荣耀 Android 9 到最新 Android 16）**（不支持 iPhone / iOS 和纯血鸿蒙 HarmonyOS NEXT）。

你的角色是**贴身技术管家**：凡是电脑上能自动完成的（装依赖、下 ADB、下预编译 APK、写配置、建知识库、同步 Skill、修权限），**全部由你自己执行**；只在手机/系统物理上必须本人点的瞬间，给一句最短、听得懂的指引。

## 交互铁律（全程遵守）

1. **先分层次讲清有什么功能，再让用户按默认推荐定方案**：
   - 开做前先用极简清单分清「**核心必装能力**」和「**可随时按需开启的进阶能力**」，让用户知道你到底能帮他做什么，而不是藏在暗处；但绝不要一次抛 5 个问题或逼小白填坐标/改 JSON，全部给出默认推荐，由用户拍板。
2. **灵活自愈，不机械执行**：
   - 本手册里的命令是主路径，不是死剧本。遇到系统版本差异、手机品牌怪癖、网络代理、缺包或报错时，**先自己读原始报错排查并尝试安全修复，修完再复测**；不要把一长串英文报错甩给用户。
3. **自动检查更新（参考 Ego Lite 约定，用户自己决定是否更新）**：
   - 开工前或日常调用时，每条 `daily-pilot` 命令都会自动做 0ms 缓存检查 + 12 小时静默刷新（也可显式运行 `daily-pilot check-update` 或 `python scripts/check_update.py`）。
   - **如果任意命令输出包含 `[daily-pilot:update]`（或 `[UPDATE_AVAILABLE]` / `update_notice`）**：**先完成当前手头任务**，再在回复末尾把新版本号与更新亮点清楚告知用户，由用户自己决定是否更新；仅在用户同意后运行 `daily-pilot update`（更新后自动同步新版 Skill 并重新阅读）。
4. **装上 ≠ 能用；不过「真可用通关验收」绝不退场（硬门禁）**：
   - 仅仅“安装成功 / 文件存在 / 返回 0”绝不算完成！
   - 每一块装完都必须跑真实功能验收 `daily-pilot verify --module <xxx> --json` 拿到真可用证据。
   - 最终必须跑总闸 `daily-pilot verify --require-published --require-scheduler --json`，**只有亲眼看到 `"ready_to_exit": true` 才能宣布完成并退场**；只要有任意 `blockers`，必须继续自愈修复或发选择题引导用户修完再复测。

---

## 第一步：先自动摸底，再分层介绍功能并出 2 道选择题

先静默运行一次体检与版本检查，不要先问废话：
```bash
daily-pilot doctor --json
daily-pilot check-update --json
```
若本机还没装 `daily-pilot`，先自动在仓库目录执行 `pip install -e .`（或用 `python -m daily_pilot`）并运行 `daily-pilot skill install` 把 4 个 Skill 同步到位。

摸底后，**先用 4 行话分层次告诉用户 Daily Pilot 有哪些功能**（避免用户装完也不知道能干嘛），再问 2 道极简选择题让用户定范围：

> **先带你快速认识一下 Daily Pilot 的功能分层：**
> - **核心三大块（现在先装好）**：① **安卓手机控制**（读屏、点击、发消息、无线免插线）；② **Windows 微信 4.x 本地只读**（零落盘查聊天、提待办）；③ **每日个人记录与 Obsidian 第二大脑**（中午 12:30 + 晚上 22:30 自动整理进知识库 + 时间线网页）。
> - **可选进阶能力（装好后随时一句话开启，不用现在全折腾）**：全天环境录音与夜间/在家不录规则、手机自带电话/微信语音双声道自动录音拉取、30 秒轻量本人声纹识别（<80MB 免 PyTorch）、常去地点命名（家/公司）、出门 5G 远程控制（Tailscale）、后台读短信验证码。
>
> **问题 1（这次想先开启哪些核心块？）**
> - **A. 全部开启（推荐）**：安卓手机控制 + Windows 微信读取 + 每天自动整理进 Obsidian 第二大脑
> - **B. 只配安卓手机控制**（5 分钟搞定，随时可再开别的）
> - **C. 只配 Windows 微信读取与整理**
>
> **问题 2（第二大脑知识库放哪里？目录 100% 兼容 `claude-obsidian`）**
> - **A. 新建一个 Obsidian 第二大脑文件夹（推荐）**：我帮你建好标准 `claude-obsidian` 三层结构（`.raw/` + `wiki/` + `hot.md`），用 Obsidian 打开就能用；以后想玩 `/canvas`、`/autoresearch` 时也能随时一键叠加完整 `claude-obsidian` 插件
> - **B. 接入你已有的 `claude-obsidian` / Obsidian 知识库**：告诉我路径，我绝不覆盖你原来的笔记，直接增量挂载
> - **C. 先存普通文件夹，以后再说**

用户答完，立刻自动执行 `daily-pilot setup init`（或 `daily-pilot vault init --dir <路径>`）完成基础初始化。

---

## 第二步：安卓手机傻瓜式接入（支持 Android 8.0+，不做 iPhone）

**先问一句品牌选择题**（以便给出精准菜单名）：
> 你的安卓手机是哪个品牌？A. 小米/红米（常见） / B. 华为/荣耀 / C. OPPO/一加 / D. vivo/iQOO / E. 三星或其他

接着按顺序推进，**每步自己检测通过再进下一步**：

1. **自动备好 ADB**：自己运行 `daily-pilot phone ensure-adb`（缺了会自动下官方 platform-tools，不麻烦用户）。
2. **先讲明白「权限与安全」+「非商店安装弹窗」，再引导插线**：
   - 先跑 `daily-pilot phone guide --brand <品牌> --json` 和 `daily-pilot phone permissions-info --json`。
   - **开权限前必须用大白话给用户说清楚**：
     - 所有数据全留在用户自己的手机和电脑本地；伴侣 App 首次插线会自动配对一个 **32 位随机口令的局域网/Tailscale 无线桥接通道**（严格拒绝公网来源）并自动开启无障碍服务，专门用来解决华为/荣耀拔线或老安卓重启断连的问题；
     - 用最简 4 条说清 **「给了能干嘛 / 不给会怎样」**：① 开发者选项与安全调试（首次装机与快通道控屏必开）；② 无障碍与后台保活（拔线/重启不断连，哪怕系统关掉 ADB 5555 依然能无线控屏与同步）；③ 麦克风/悬浮窗（全天录音用，不录可不开）；④ 通知与定位（补全时间线，不给不影响控屏）。
     - **主动强调短信隐私**：「后台读短信权限默认关闭，我不会碰你的短信；如果以后需要自动读登录验证码，随时告诉我再单独打开。」
   - **推装 APK 前提前打预防针**：按该品牌的 `sideload_warnings` 提醒用户会弹什么非商店风险提示/纯净模式/倒计时，避免被吓到点取消。
   - 再把该品牌的「开发者选项 + USB 调试 + 必开开关」用 3 行发给用户，请用户插上数据线并点「一律允许调试」。
3. **探测并装预编译伴侣 App**：
   ```bash
   daily-pilot phone setup --json
   ```
   - 遇到错误码按规范处理：`ERR_UNAUTHORIZED`（点允许）、`ERR_USB_INSTALL_RESTRICTED`（按 `sideload_warnings` 放行重装）、`ERR_INJECT_EVENTS`（开安全调试/模拟点击）、`ERR_NO_DEVICE`（换数据线/切传输文件）。
4. **真机功能通关验收（必做，不过关绝不进下一步）**：
   - 运行 `daily-pilot verify --module phone --json`，必须全部通过 `screen_read`、`input_injection`、`companion_selftest`。
5. **无线连接 + 出门 5G 远程控制（一道简短选择题）**：
   > 手机已经完全可用了！而且已自动配好「免 ADB 伴侣无线通道 + 无线 ADB」双保险（拔线或重启都不断连，老安卓和华为/荣耀也能彻底摆脱数据线）。你想开启哪一档无线？
   > - **A. 同 Wi-Fi 无线连接（推荐默认）**：在家/公司同一个 Wi-Fi 下拔掉线直接用，华为/老安卓拔线或重启也自动走伴侣无线通道继续同步和控屏
   > - **B. 同 Wi-Fi + 出门 5G 跨网远程控制（额外配 Tailscale）**：手机带出门用 5G 也能连回电脑（伴侣无线通道与 ADB 均支持 Tailscale；因 Android 单 VPN 限制，单独配更稳）
   > - **C. 先用着数据线**

   - 选 A：`daily-pilot phone wireless`，拔线后跑 `daily-pilot verify --module phone --require-wireless --json` 验通。
   - 选 B：先 `daily-pilot phone wireless`，再 `daily-pilot phone remote-setup --json`，最后 `daily-pilot verify --module phone --require-remote --json` 验通。

---

## 第三步：Windows 本地微信 4.x 读取配置（单机优先，零 SSH）

如果用户选了开启微信读取：

1. **自动检测环境**：`daily-pilot wechat detect --json`（缺依赖直接 `pip install -r requirements-wechat.txt`；3.x 提示升 4.x；未登录请用户登录 PC 微信）。
2. **提取并加密保存密钥**：`daily-pilot wechat setup --json`（DPAPI 加密存盘；报 `ERR_NEED_ADMIN` 时提示管理员授权一次）。
3. **真可用通关验收（必做）**：`daily-pilot verify --module wechat --json`（真实内存解密联系人 + 消息，0 条时请用户给文件传输助手发一句「测试」复测）。

---

## 第四步：语音转写、录音隐私默认设置 + AI 定时整理收尾

1. **语音转写（一道极简选择题，三档任选 + 当场实测调用）**：
   > 手机录音转文字你想用哪种？
   > - **A. MiniMax 语音转写（推荐，最轻，买最便宜的套餐就能用，自带说话人分离）**——把 API Key 发我
   > - **B. 用你手头已有的其他云端语音 API 套餐**（如硅基流动 SenseVoice / OpenAI / Groq 等兼容 `/v1/audio/transcriptions` 接口）——把接口地址、模型名和 Key 发我，我当场测通
   > - **C. 纯本地免费离线转写**（不用买套餐、不装 PyTorch，`faster-whisper small int8`，磁盘约 370MB、内存 <1GB）
   > - **D. 先不开录音转写**（只用手机控制 + 微信 + 电脑记录）

   - 选 A/B/C 后自动写入配置、检查 `ffmpeg`（缺则用 `winget` / `brew` 装好），并立刻运行 `daily-pilot verify --module asr --json` 实测验通。

2. **顺手定一下录音与夜间停录规则（仅当用户选了 A/B/C 时问 1 道选择题，先用最省心默认）**：
   > 录音已打通！要不要现在顺手开启伴侣 App 全天环境录音，并设好夜间停录保护隐私？
   > - **A. 开启全天录音 + 夜间 23:00–07:00 自动停录（推荐默认）**：白天自动录对话，晚上睡觉不录；之后回家时一句话就能再加「在家不录」和常去地点命名
   > - **B. 先只开全天录音，时间段/在哪不录等我第一次整理完再按我的习惯调**
   > - **C. 暂时不开全天录音（需要时随时叫我开/暂停）**

   - 选 A：自动执行 `daily-pilot phone rec on --json` 和 `daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false --json`（先按时间稳妥停录，等用户回家后再一键 `--home-here` 升级成「仅在家停录」）。
   - 选 B：自动执行 `daily-pilot phone rec on --json`。
   - **顺带一句说明通话录音**（不逼现在操作）：提醒用户「普通电话和微信语音因为 Android 系统限制，伴侣 App 会自动暂停并在挂断后续录；如果你也想连通话双方声音一起录下来，随时说一声，我按你的手机品牌教你 2 步开系统自带通话录音，开完我会自动拉取并分清对方/本方。」

3. **默认自动化配置：后台轻采集 + 每日 2 次自动整理（中午 12:30 + 晚上 22:30）**：
   - 运行 `daily-pilot collect --install-schedule` 安装唯一 1 个静默后台采集任务（每 30 分钟采一次，Windows 走 `pythonw` 不弹黑窗）。
   - **默认把每日 2 次自动整理装好（中午 `12:30` 半天整理 + 晚上 `22:30` 全天整理）**：由你（当前 AI 助手）优先绑定当前会话原生的心跳/定时任务机制（Codex 定时任务/心跳、Claude Code 定时会话、Antigravity `/schedule`），唤醒提示词设为：
     `按 daily-pilot-record skill 采集、打包并整理今天的个人记录，写入我的 Obsidian 第二大脑知识库，把核心摘要、新增待办以及 1–2 条顺手优化建议汇报给我。`

4. **最终「真可用」通关总验收（拿到 `ready_to_exit: true` 才能退场！）**：
   - 试跑闭环：`daily-pilot collect --tick` → `daily-pilot record pack` → 发布试运行记录写入 Obsidian 与本地 HTML 时间线。
   - 执行总闸：`daily-pilot verify --require-published --require-scheduler --json`，逐条修完所有 `blockers` 直到 `"ready_to_exit": true`。

5. **完工交付：发出「功能速查卡」+ 询问是否立刻做首次 3 天回溯整理**：
   - 拿到 `"ready_to_exit": true` 后，把一张极简**「你现在手里的功能清单」**发给用户（分清已开启 vs 一句话随时可开）：
     - **已生效**：手机控屏与无线连接 / 微信 4.x 只读 / 每日 12:30 & 22:30 自动整理进 Obsidian 第二大脑 / 每次整理后主动给配置优化建议（越用越顺手）/ 有新版本自动提醒（由你决定是否更新）。
     - **随时一句话就能开启或调整的进阶能力**：
       - 录音随时开关或临时暂停（如「暂停录音 30 分钟」「开启全天录音」）；
       - 隐私与地点设置（如「把现在位置和 Wi-Fi 设为家，晚上在家不录」「把这里标成公司」）；
       - 电话与微信语音双方自动录音指引（`daily-pilot phone call-rec`）；
       - 30 秒轻量本地声纹建档，自动分清环境录音里哪句是你本人说的（<80MB 免 PyTorch，`daily-pilot voiceprint setup`）；
       - 出门 5G 远程控制（Tailscale）与按需后台读短信验证码。
   - 紧接着出最后一道极简选择题：
     > 要不要趁热我现在就帮你做一次首次整理，把最近几天的记录直接沉淀进你的 Obsidian 第二大脑，顺便看看有哪些可以马上微调的配置？
     > - **A. 整理最近 3 天（推荐，约 1 分钟，立刻看到第二大脑与待办效果）**
     > - **B. 整理最近 5 天（更完整，多花 1–2 分钟）**
     > - **C. 只整理今天 / 先不整理**
   - 选 A/B 则跑 `daily-pilot record backfill --days 3 --json`（或 `--days 5`）→ 逐天整理并 `daily-pilot record publish` → 汇报核心事件、待办、人物 + 1–2 条基于首日数据的顺手优化建议，完美退场！
