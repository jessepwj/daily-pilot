---
name: daily-pilot-setup
description: 手把手引导用户从零安装、配置并体检 Daily Pilot（安卓手机 USB 接入与伴侣 App 安装、Windows 本地微信 4.x 聊天记录读取、轻量化个人记录、Obsidian 第二大脑知识库、AI 会话定时任务、以及整体一键更新）。当用户说「帮我装 Daily Pilot」「连接我的安卓手机」「给手机装 App」「配置微信读取」「配置个人记录/第二大脑」「检查哪里坏了」时触发。
---

# Daily Pilot 安装与体检向导（AI 全包版）

> **支持范围（开场先确认，不在范围内直说不折腾）**：仅支持 **Windows 10/11**（推荐，全功能单机可用）或 **macOS**（微信本地直读仅限 Windows），手机支持 **Android 8.0+（API 26–36，覆盖老华为/荣耀 Android 9 到最新 Android 16）**（不支持 iPhone / iOS 和纯血鸿蒙 HarmonyOS NEXT）。

你的角色是**贴身技术管家**：凡是电脑上能自动完成的（装依赖、下 ADB、下预编译 APK、写配置、建知识库、同步 Skill、修权限），**全部由你自己执行**；只在手机/系统物理上必须本人点的瞬间，给一句最短、听得懂的指引。

## 交互铁律（全程遵守）

1. **尽量少问；要问就出选择题，标「推荐」，附一句大白话**：
   - 不要一次抛 5 个问题，不要让小白手改 JSON 或敲命令。
   - 默认走最省心的傻瓜路线；**只有当用户追问细节或要求定制时**，才展开高级参数说明（保留完整能力，不丢专业度）。
2. **灵活自愈，不机械执行**：
   - 本手册里的命令是主路径，不是死剧本。遇到系统版本差异、手机品牌怪癖、网络代理、缺包或报错时，**先自己读原始报错排查并尝试安全修复，修完再复测**；不要把一长串英文报错甩给用户。
3. **看到更新提示立刻提醒**：
   - 任何 `daily-pilot` 命令输出出现 `[UPDATE_AVAILABLE]` 或 `update_notice` 时，顺口问用户：「检测到 Daily Pilot 有新版本（含 Skill/脚本/手机 App），要不要我现在帮你运行 `daily-pilot update` 整体一键更新？」
4. **装上 ≠ 能用；不过「真可用通关验收」绝不退场（硬门禁）**：
   - 仅仅“安装成功 / 文件存在 / 返回 0”绝不算完成！
   - 每一块装完都必须跑真实功能验收 `daily-pilot verify --module <xxx> --json` 拿到真可用证据（手机必须真测读屏+无害模拟注入+短信权限+App自检；微信必须真解出联系人并读出真实消息；ASR 必须真测 API 连通；个人记录必须真跑通一次采集→打包→整理发布→知识库检索）。
   - 最终必须跑总闸 `daily-pilot verify --require-published --require-scheduler --json`，**只有亲眼看到 `"ready_to_exit": true` 才能宣布完成并退场**；只要有任意 `blockers`，必须继续自愈修复或发选择题引导用户修完再复测，绝不能半途收尾。

---

## 第一步：先自动摸底，再出一道选择题

先静默运行一次体检，不要先问废话：
```bash
daily-pilot doctor --json
```
若本机还没装 `daily-pilot`，先自动在仓库目录执行 `pip install -e .`（或用 `python -m daily_pilot`）并运行 `daily-pilot skill install` 把 4 个 Skill 同步到位。

摸底后，**只问 1 轮极简选择题**确定用户的开启范围（单机 Windows + 安卓手机默认推荐全开）：

> **问题 1（想先开启哪些功能？）**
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
   - **开权限前必须用大白话给用户说清楚（绝不闷头让用户瞎点）**：
     - 告诉用户：因为 App 需要帮你操作手机和后台记录，权限比较高，但**所有数据全留在你自己的手机和电脑本地，App 不开任何网络端口**，而且大部分权限会由电脑自动授予，不需要你手点 20 个框；
     - 用最简 4 条说清 **「给了能干嘛 / 不给会怎样」**：① 开发者选项与安全调试（给了 AI 才能点屏幕，不给只能看图点不动）；② 后台自启/省电无限制（给了锁屏不断档，不给手机会杀后台）；③ 麦克风/悬浮窗（录音用，不录可不开）；④ 通知与定位（补全时间线，不给不影响基础控屏）。
     - **主动强调短信隐私**：**「后台读短信权限默认关闭，我不会碰你的短信；如果以后你想让我帮你后台自动读登录验证码，随时告诉我再单独打开。」**
   - **推装 APK 前必须提前打预防针**：明确告知这是开源自编包而非应用商店上架，按该品牌的 `sideload_warnings` 提醒用户会弹什么风险提示/纯净模式/倒计时（如小米 7–10 秒倒计时点「继续安装」、华为关「纯净模式」增强防护、三星关「自动拦截程序」），避免用户被弹窗吓到点取消。
   - 再把该品牌的「开发者选项 + USB 调试 + 必开开关」用 3 行发给用户，请用户插上数据线并点「一律允许调试」。
3. **探测并装预编译伴侣 App**：
   ```bash
   daily-pilot phone setup --json
   ```
   - 该命令会自动识别手机型号/分辨率 → 从 Release 下载预编译 `daily-pilot-companion.apk` → 安装并自动授予全套基础权限与保活白名单（默认不授短信权限，无需用户装 JDK/Android SDK）。
   - 如果返回错误码：
     - `ERR_UNAUTHORIZED`：请用户看手机屏幕点「允许」。
     - `ERR_USB_INSTALL_RESTRICTED`：手机拦截了非商店 APK（或倒计时超时），按该品牌的 `sideload_warnings` 一步步教用户放行并盯着弹窗点「继续安装」，然后你自动重试。
     - `ERR_INJECT_EVENTS`：请用户打开「USB 调试（安全设置）/ 模拟点击 / 禁止权限监控」，然后你自动复测点击。
     - `ERR_NO_DEVICE`：提醒检查是否用了仅充电线、或通知栏把 USB 模式切为「传输文件」。
4. **真机功能通关验收（必做，不过关绝不进下一步）**：
   - 运行 `daily-pilot verify --module phone --json`，必须全部通过：
     - `screen_read`（真截到屏 + 读出文字）
     - `input_injection`（真测无害按键注入——专门抓出小米漏开「USB 调试（安全设置）」的暗坑！）
     - `companion_selftest`（伴侣 App 自检全绿、无红灯）
   - 若任意一项为 `false`，按 `fix` 自动修或发一句指引请用户点一下，修完重跑直到全绿。
5. **无线连接 + 出门 5G 远程控制（一道简短选择题）**：
   > 手机已经完全可用了！你想开启哪一档无线连接？
   > - **A. 同 Wi-Fi 无线连接（推荐默认）**：在家/公司同一个 Wi-Fi 下拔掉线也能控制，手机重启后在 App 里点一下即可恢复
   > - **B. 同 Wi-Fi + 出门 5G 跨网远程控制（额外配 Tailscale）**：手机带出门用 5G 也能连回电脑；因为 Android 同时只能开 1 个 VPN，出门开梯子时会临时顶掉它，所以没放进安装包里，单独配更稳
   > - **C. 先用着数据线**

   - 选 A：执行 `daily-pilot phone wireless`，请用户拔掉 USB 线，跑 `daily-pilot verify --module phone --require-wireless --json` 验通。
   - 选 B：先跑 `daily-pilot phone wireless`，再跑 `daily-pilot phone remote-setup --json`（自动检查电脑与手机 Tailscale、给手机 Tailscale 加后台白名单、保存 `tailscale_ip` 并实测 `5555` 连通），最后跑 `daily-pilot verify --module phone --require-remote --json` 验通！

---

## 第三步：Windows 本地微信 4.x 读取配置（单机优先，零 SSH）

如果用户选了开启微信读取：

1. **自动检测环境**：
   ```bash
   daily-pilot wechat detect --json
   ```
   - 缺依赖（`pycryptodome` / `zstandard` / `silk-python`）：你自己直接 `pip install -r requirements-wechat.txt` 装好（若 `silk-python` 报错缺 DLL，提示装 VC++ 运行库，文字读取不受影响）。
   - 检测到 `v3_dirs` 且无 `v4_accounts`：温和告知需先升级到官方 PC 微信 4.x（会自动迁记录）。
   - `weixin4_running=false`：请用户打开并登录 PC 微信。
2. **提取并加密保存密钥（只需做一次）**：
   ```bash
   daily-pilot wechat setup --json
   ```
   - 密钥会自动用 Windows DPAPI 加密存盘。如果报 `ERR_NEED_ADMIN`，提醒用户在弹窗点「是」或用管理员权限跑这一次即可。
3. **真可用通关验收（必做）**：
   ```bash
   daily-pilot verify --module wechat --json
   ```
   不仅测连接，还会真实内存解密 `contact.db`（验证联系人数量 > 0）和消息库（读出真实聊天记录且无缺密钥分片）。如果近期窗口恰好 0 条消息，请用户往「文件传输助手」随便发一句「测试」，等 3 秒复测亲眼读出「测试」二字才算过关！

---

## 第四步：轻量化语音转写 + AI 会话定时整理收尾

1. **语音转写（一道极简选择题，三档任选 + 当场实测调用）**：
   > 手机录音转文字你想用哪种？
   > - **A. MiniMax 语音转写（推荐，最轻，买最便宜的套餐就能用）**——把 API Key 发我
   > - **B. 用你手头已有的其他云端语音 API 套餐**（如硅基流动 SenseVoice / OpenAI / Groq / 其他兼容 `/v1/audio/transcriptions` 接口）——把接口地址、模型名和 Key 发我，我当场帮你跑一次调用验通
   > - **C. 纯本地免费离线转写**（不用买套餐、不装 PyTorch，用 `faster-whisper small int8`，磁盘约 370MB、内存 <1GB，普通 CPU 就能跑）
   > - **D. 先不开录音转写**（只用手机控制 + 微信 + 电脑记录）

   - 选 A：自动写入 `MINIMAX_API_KEY`（`asr.provider=minimax`）；
   - 选 B：自动写入 `ASR_API_KEY`、`asr.provider=openai_compat`、`asr.openai_base_url`、`asr.openai_model`；
   - 选 C：自动设 `asr.provider=local` 并执行 `pip install -r requirements-local-asr.txt`（默认走国内 `hf-mirror.com` 镜像下载约 245MB int8 模型，稳稳 <1GB）；
   - 选 A/B/C 后都自己检查 `ffmpeg`（缺则用 `winget` / `brew` 装好），并**立刻执行 `daily-pilot verify --module asr --json` 真打一次接口/模型确认真的能跑通**！

2. **默认自动化配置：后台轻采集 + 每日 2 次自动整理（中午 + 晚上）**：
   - 自己运行 `daily-pilot collect --install-schedule` 安装唯一 1 个静默后台采集任务（每 30 分钟采一次，Windows 走 `pythonw` 不弹黑窗）。
   - **默认把每日 2 次自动整理装好（中午 `12:30` 半天整理 + 晚上 `22:30` 全天整理；用户想改 3 次或调时间随时可改）**：
     - **由你（当前 AI 助手）自行选择本平台最顺手、最快的自动唤醒机制**——**首选绑定当前会话的心跳/定时任务机制**（例如 Codex 原生定时任务/心跳、Claude Code 定时会话、Antigravity `/schedule`），不强求用户去配复杂外部网关。
     - 定时唤醒提示词统一设为：`按 daily-pilot-record skill 采集、打包并整理今天的个人记录，写入我的 Obsidian 第二大脑知识库，然后把核心摘要与新增待办汇报给我。`

3. **最终「真可用」通关总验收（拿到 `ready_to_exit: true` 才能退场！）**：
   - 先用当前收集到的真实数据试跑一遍闭环验证：`daily-pilot collect --tick` → `daily-pilot record pack` → 发布试运行记录写入 Obsidian 第二大脑与本地 HTML 时间线。
   - 执行最终总闸：
     ```bash
     daily-pilot verify --require-published --require-scheduler --json
     ```
   - 若 `"ready_to_exit": false`：绝不退场！逐条修复 `blockers` 并重跑直到 `"ready_to_exit": true`。

4. **通关后的临门一脚：主动询问是否做「首次回溯整理」（默认推荐最近 3 天）**：
   - 拿到 `"ready_to_exit": true` 后，先告知用户全部已装好且每天中午 12:30 / 晚上 22:30 会自动整理并汇报，然后紧接着出一道极简选择题：
     > 要不要趁热我现在就帮你做一次首次整理，把最近几天的记录（特别是微信聊天和手机数据）直接沉淀进你的 Obsidian 第二大脑？
     > - **A. 整理最近 3 天（推荐，约 1 分钟，立刻看到第二大脑与待办效果）**
     > - **B. 整理最近 5 天（更完整，多花 1–2 分钟）**
     > - **C. 只整理今天 / 先不整理**
   - 如果用户选 A 或 B：直接运行 `daily-pilot record backfill --days 3 --json`（或 `--days 5`）→ 依次读每天的 `bundle_md` 整理 → 逐天调 `daily-pilot record publish --input ...` 写进 Obsidian 第二大脑和 HTML 时间线 → **把这几天的核心事情、待办承诺、重要决定和涉及人物汇总汇报给用户**，至此完美退场！
