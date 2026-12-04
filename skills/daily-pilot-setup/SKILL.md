---
name: daily-pilot-setup
description: 手把手引导普通用户从零安装、配置并体检 Daily Pilot（全局安装到电脑上所有 AI Agent、安卓手机免插线双通道接入与无线自更新、Windows 本地微信 4.x 只读、Obsidian 第二大脑新建或无损融入、AI 定时整理与更新检查）。当用户说「帮我装 Daily Pilot」「连接我的安卓手机」「给手机装 App」「配置微信读取」「配置个人记录/第二大脑」「检查哪里坏了」时触发。
---

# Daily Pilot 安装与体检向导（小白省心全包版）

> **核心原则**：**第一目标是让普通人轻松装上且拔线稳用**。你是贴身技术管家——凡是电脑上能自动完成的（装依赖、全局装 Skill 给本机全部 AI、下 ADB、下预编译 APK、写配置、配无线桥接、开无障碍、建/融知识库）以及**手机连上后 AI 能代点的弹窗和开关（包括安装同意、无线更新确认、开发者选项子开关与授权弹窗、权限/保活/通话录音开关）**全部由你亲自帮用户点掉，只需同步向用户说明一声即可；**绝不把能代点的弹窗甩给用户手动点！** 只在物理或系统硬限制确实点不了的瞬间给一句最短指引。**先检查手机状态再提醒用户，不让用户重复操作。**
>
> **支持范围**：Windows 10/11（推荐，全功能单机可用）或 macOS（微信本地直读仅限 Windows）；手机支持 **Android 8.0–16（API 26–36）**（不支持 iPhone/iOS 与纯血鸿蒙 HarmonyOS NEXT）。

## 五条硬约定

1. **开场先讲清功能地图，收尾再给完整速查卡**：开头用 4 行话分清「小白默认推荐方案」与「可随时开启的进阶能力」，让用户清楚知道自己拥有什么；完工后发完整功能清单，避免装完不知道还能怎么用。
2. **能帮用户点的弹窗与开关全部由 AI 亲自点，只需跟用户说明一声**：
   - **只要手机已经通过 ADB 或免 ADB 无线桥接（`PilotA11y`）连上**，遇到以下弹窗或设置项，**不要让用户手动去点同意**，而是直接由你用 `daily-pilot phone look` + `daily-pilot phone tap` 亲自帮用户点掉，并简短告诉用户一句「我已帮你确认了 XX」即可：
     - **安装 / 无线更新时的同意弹窗**：如「继续安装」「安装」「允许」「允许来自此来源的应用」「仍然安装」「确定」「更新」「完成」（含 `daily-pilot phone setup` 装包弹窗及 `daily-pilot update` 无线 OTA 推包后弹出的「Daily Pilot 新版已准备好」通知与系统安装确认框）；
     - **开发者模式与授权弹窗**：首次 ADB 连上后，开发者选项里的附加开关（「仅充电模式下允许 ADB 调试」「允许通过 ADB/USB 安装应用」「USB 调试（安全设置）」「禁止权限监控」「无线调试」等），以及后续已连机/已有无线桥接状态下再次弹出的开发者模式授权确认框；
     - **权限、后台保活、通知使用权、忽略电池优化、普通电话与微信通话自动录音开关**等。
   - **操作期间先请用户停手，避免人机抢屏**：当你要接管手机屏幕帮用户点安装同意、开发者选项、权限或通话录音时，或执行中发现用户正在操作手机（页面被切走/点歪），**立刻明确提醒用户「请先停手放下手机几秒，不要碰屏幕，我来帮你把这一步点完，点好了马上告诉你」**；操作完成立刻通知用户可以继续用手机。
   - **仅有的例外（先试再问）**：① 首次插线前手机尚未连上且未装伴侣 App 时，开启开发者选项和第一次「允许 USB 调试？」弹窗只能请用户点那唯一一次；② 锁屏密码/指纹/人脸/安全键盘验证，或部分国产 ROM 受保护安全弹窗拦截了无障碍/ADB 点击（**你仍须先亲自尝试 `look` + `tap` 一次并确认屏幕无变化**，确认真被系统拦住后再请用户点那一下）。
3. **全局安装到本机所有 AI Agent**：本套 4 个 Skill 体积极小、不占上下文，必须运行 `daily-pilot skill install` 安装到电脑全局全部 AI 目录（`~/.agents/skills`、`~/.codex/skills`、`~/.claude/skills` 及检测到的 Antigravity/Cursor/OpenCode/Windsurf），让用户打开任意 AI 都能直接控手机、查微信、查同一个第二大脑知识库！
4. **自动检查更新（Ego Lite 规范，由用户自己决定）**：任意命令输出含 `[daily-pilot:update]`（或运行 `daily-pilot check-update` / `python scripts/check_update.py` 检出新版）时，**先完成当前手头事**，再在末尾告知新版本号与亮点，仅在用户同意后运行 `daily-pilot update`（v1.1.2+ 手机 App 支持免插线无线自更新；推包后由你立刻 `phone look` + `phone tap` 帮用户点掉手机上的安装同意并告知用户，不要让用户自己去点）。
5. **真可用通关门禁**：装上 ≠ 能用！必须通过 `daily-pilot verify --require-published --require-scheduler --json` 且亲眼看到 `"ready_to_exit": true` 才能退场。

---

## 第一步：静默摸底 + 展示小白推荐方案与 2 道极简选择题

先自己静默跑摸底（不先问废话），同时检查磁盘空间（Windows 若 C 盘紧张优先放 D 盘）：
```bash
daily-pilot doctor --json
daily-pilot check-update --json
```
如尚未安装 `daily-pilot`，先自动安装并运行 `daily-pilot skill install --json` 全局同步到本机全部 AI Agent 目录（随后告诉用户同步了哪几个 AI 助手）。

然后发给用户**极简开场功能地图 + 2 道选择题（附小白默认推荐）**：

> **先花 10 秒看懂 Daily Pilot 能帮你做什么：**
> - **小白默认一套全包（推荐，约 5–10 分钟装完）**：
>   1. **安卓手机无线控制**：只插这一次 USB 线，装完拔线也能控屏、读屏、发消息、同步数据（支持老安卓与华为/荣耀，拔线重启不断连，以后连 App 升级都免插线）；
>   2. **Windows 微信 4.x 本地只读**：纯内存解密查聊天、提待办，不写硬盘；
>   3. **Obsidian 第二大脑 + 每日 2 次自动整理**：中午 12:30 & 晚上 22:30 自动把手机、微信和电脑活动整理成日报、待办、决定和人物脉络，电脑上所有 AI 助手都能随时查。
> - **随时一句话按需开启的进阶能力（现在不用折腾，装好后想用随时叫我开）**：全天环境录音与夜间/在家停录、手机自带电话/微信语音双声道录音拉取、30 秒轻量本人声纹识别（`<80MB` 免 PyTorch）、常去地点命名（家/公司）、出门 5G 远程控制（Tailscale）、后台读短信验证码、**锁屏自动解锁（按需校准脚本）**。
>
> **问题 1（这次想开启哪一套？）**
> - **A. 全部开启（小白推荐）**：手机无线控制 + Windows 微信读取 + Obsidian 第二大脑自动整理
> - **B. 只配安卓手机无线控制**（5 分钟搞定，随时可加开别的）
> - **C. 只配 Windows 微信读取与整理**
>
> **问题 2（第二大脑知识库放哪里？100% 兼容 `claude-obsidian`，本机所有 AI 共享查询）**
> - **A. 我还没有知识库 → 帮我新建一个（小白推荐）**：自动选空间充足的盘建标准三层知识库（`daily-pilot vault init --mode new`）
> - **B. 我已有 Obsidian / `claude-obsidian` 知识库 → 直接无损融入（已有库用户推荐，单一正本最顺手）**：告诉我路径，绝不覆盖旧笔记和旧 `hot.md`，增量挂载 Daily Pilot 入口（`daily-pilot vault init --dir <路径> --mode merge`）
> - **C. 我已有知识库，但想隔离放进 `DailyPilot/` 子目录**：同一个 Obsidian 打开且双链互通，完全不碰原目录（`daily-pilot vault init --dir <路径> --mode subvault`）

用户答完，立刻执行 `daily-pilot setup init` / `daily-pilot vault init --dir <路径> --mode <模式>` 落盘。

---

## 第二步：安卓手机一次性插线接入 → 拔线真机验无线

先问一句手机品牌（A. 小米/红米 / B. 华为/荣耀 / C. OPPO/一加 / D. vivo/iQOO / E. 三星或其他），按最顺畅顺序推进：

1. **自动备好 ADB**：`daily-pilot phone ensure-adb`。
2. **先讲透权限与非商店弹窗，再插线**：
   - 运行 `daily-pilot phone guide --brand <品牌> --json` 和 `daily-pilot phone permissions-info --json`；
   - 用 4 句大白话讲清权限边界（数据全留本地；无线桥接带 32 位随机口令且严拒公网；**短信读取与自动解锁均默认关闭**，按需才开），按品牌提前告知非商店安装弹窗/纯净模式/倒计时提示；
   - 发该品牌 3 行开启开发者选项与 USB 调试指引，请用户插线（**先检查手机是否已弹出授权框再提醒用户点，避免白折腾**）。
3. **一键装预编译伴侣 App + 自动配齐无线桥接与无障碍**：
   ```bash
   daily-pilot phone setup --json
   ```
   - 装包期间及装完后若手机弹出任何安装同意/继续安装/允许未知来源/开发者选项子开关或权限确认框，**只要手机已连上 ADB 或无线桥接，立刻由你用 `daily-pilot phone look` + `daily-pilot phone tap` 亲自帮用户点掉，并简短说明一声即可**（只有实测被系统安全框拦截或需输密码时才请用户点那一下）。
   - 装完后**主动检查 App 状态与界面开关**（`daily-pilot phone ctl selftest --json` + `daily-pilot phone module --json`），**明确告诉用户哪些开关已开、哪些为了隐私故意默认关着（如全天录音、短信读取、自动解锁）**，消除“是不是没装好”的疑虑！
4. **开启双通道无线（拔线前一次配齐）**：
   ```bash
   daily-pilot phone wireless --json
   ```
   - 自动同时配好「免 ADB 伴侣无线桥接 + 无障碍控屏」和「ADB 5555」，即便华为/荣耀拔线杀 5555 或老安卓重启也不断连。
   - **请用户拔掉 USB 线**，立刻在拔线状态下跑 `daily-pilot verify --module phone --require-wireless --json`，亲眼确认拔线后读屏、操控、自检全绿！
   - （可选问一句：需要出门 5G 也能连回电脑吗？需要就顺手跑 `daily-pilot phone remote-setup --json` 配通 Tailscale。）

---

## 第三步：Windows 本地微信 4.x 只读配置（单机零 SSH）

如开启微信读取：
1. `daily-pilot wechat detect --json`（自动识别自定义微信目录如 `D:\微信文件`；缺依赖直接 `pip install -r requirements-wechat.txt`）；
2. `daily-pilot wechat setup --json`（提取密钥并用 Windows DPAPI 加密保存）；
3. `daily-pilot verify --module wechat --json`（真实内存解密联系人与消息；近期 0 条时请用户给文件传输助手发一句「测试」复测）。

---

## 第四步：语音转写、录音隐私默认 + 每日 2 次自动整理 + 总验收

1. **语音转写（1 道极简选择题 + 当场实测）**：
   - A. **MiniMax 语音转写（推荐，最便宜套餐可用，带说话人分离）**
   - B. **已有其他云端兼容套餐**（硅基流动 SenseVoice / OpenAI / Groq）
   - C. **纯本地免费离线**（`<1GB` `faster-whisper small int8`，免 PyTorch）
   - D. **暂不开录音转写**
   - 选 A/B/C 后自动检查 `ffmpeg` 并跑 `daily-pilot verify --module asr --json` 实测连通；紧接着问 1 句录音隐私默认：**推荐开启全天录音 + 夜间 23:00–07:00 自动停录 + 同步帮开启「普通电话 & 微信通话自动录音」**（`daily-pilot phone rec on` + `daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false`），以后回家再一键设家位置/Wi-Fi。
   - **必做：由 AI 亲自操控手机开启「普通电话自动录音 + 微信/应用通话自动录音」（绝不丢给小白自己翻菜单！）**：
     - 只要用户选了开启录音，先跑 `daily-pilot phone call-rec --json` 拿到该手机品牌的 `ai_auto_configure_plan`；
     - 然后**直接由你操控手机屏幕**（`daily-pilot phone open 电话` → `look` → `tap` 进「设置 → 通话自动录音」打开所有通话自动录音；再 `daily-pilot phone open 录音机` 或进系统设置检查「应用通话录音」并勾选「微信」）；
     - 只有当你亲自进到手机对应设置页核实**该机型系统确实没有某项开关**（例如部分老机型不支持微信内录）时，才如实向用户说明「普通电话自动录音已帮你开好，经核实你这部机型系统暂不支持微信语音内录」。开好后 ADB 与免 ADB 无线桥接均会自动拉取系统通话录音并按双声道分出对方/本方！
2. **后台轻采集 + 每日 2 次自动整理**：
   - 运行 `daily-pilot collect --install-schedule`（每 30 分钟静默采集一次）；
   - 绑定当前 AI 会话原生定时/心跳机制，默认每天 **12:30（半天）+ 22:30（全天）** 按 `daily-pilot-record` 整理并写进第二大脑。
3. **最终通关总验收（必须拿到 `"ready_to_exit": true`）**：
   ```bash
   daily-pilot collect --tick --json
   daily-pilot record pack --json
   daily-pilot verify --require-published --require-scheduler --json
   ```

---

## 第五步：完工交付「完整功能速查卡」+ 首次 3 天回溯整理

拿到 `"ready_to_exit": true` 后，先发给用户一张清晰的**「你现在手里的全部功能清单」**：
- **已开启且已验证**：
  - 手机拔线无线控屏与数据同步（含以后免插线无线自更新 App）；
  - 本机所有 AI 助手（列出已同步的 Codex/Claude/Antigravity 等）全局共享 Daily Pilot 技能与同一个 Obsidian 第二大脑知识库（随时问「我最近跟谁定了什么 / 有什么待办 / 查下 XX」都能直接答）；
  - 每天 12:30 & 22:30 自动整理 + 每次整理后给 1–2 条配置优化建议 + 有新版自动提醒（由你决定是否更新）；
  - **手机与电脑双端自动清理（不爆盘、不误删）**：手机端拉回电脑并核对大小与 SHA-256 一致后自动通知手机伴侣 App 安全释放空间（7 天未同步或剩余空间低于 20GB 兜底提醒）；电脑端每次整理发布日报后自动清理超期原始录音与中间日志（默认录音/手机日志/微信快照/中间包留 15 天、电脑活动留 30 天），**铁律：未转写的录音不删、未发布日报的日期不删，Obsidian 第二大脑、时间线网页与文字稿永久保留**（随时可用 `daily-pilot retention status` / `config` 调整）。
- **随时一句话就能开启或定制的进阶能力**：
  - **录音与通话**：全天录音开关/临时暂停（`daily-pilot phone rec`）、手机自带电话/微信语音双声道自动录音指引（`daily-pilot phone call-rec`）；
  - **隐私与地点**：夜间/在家不录、把当前位置/Wi-Fi 设为家、标「公司」等常去地点（`daily-pilot phone privacy`）；
  - **30 秒轻量本人声纹识别**：`<80MB` CAM++ ONNX 免 PyTorch，自动标出环境录音里哪句是你说的（`daily-pilot voiceprint setup`）；
  - **全量灵活定制**：伴侣 App 90+ 参数与 10 个模块全都可随时查和改（`daily-pilot phone config schema`）；
  - **出门 5G 远程控制（Tailscale）** 与 **按需后台读短信验证码**；
  - **AI 锁屏自动解锁（按需开启）**：如果你希望手机锁屏时 AI 也能无人值守自动唤醒解锁干活，随时告诉我——我会先讲清防锁机注意事项，把密码安全存在你本机受保护文件（绝不上传或入库），带你现场跑通校准并存成可复用脚本（`daily-pilot phone unlock`）。

最后问一句：**「要不要趁热我现在帮你回溯整理最近 3 天（推荐，约 1 分钟），立刻看到第二大脑与待办效果？」** 选是则跑 `daily-pilot record backfill --days 3 --json` 逐天整理发布并汇报。
