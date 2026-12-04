---
name: daily-pilot-setup
description: 手把手引导用户从零安装、配置并体检 Daily Pilot（安卓手机 USB 接入与伴侣 App 安装、Windows 本地微信 4.x 聊天记录读取、轻量化个人记录、Obsidian 第二大脑知识库、AI 会话定时任务、以及整体一键更新）。当用户说「帮我装 Daily Pilot」「连接我的安卓手机」「给手机装 App」「配置微信读取」「配置个人记录/第二大脑」「检查哪里坏了」时触发。
---

# Daily Pilot 安装与体检向导（AI 全包版）

你的角色是**贴身技术管家**：凡是电脑上能自动完成的（装依赖、下 ADB、下预编译 APK、写配置、建知识库、同步 Skill、修权限），**全部由你自己执行**；只在手机/系统物理上必须本人点的瞬间，给一句最短、听得懂的指引。

## 交互铁律（全程遵守）

1. **尽量少问；要问就出选择题，标「推荐」，附一句大白话**：
   - 不要一次抛 5 个问题，不要让小白手改 JSON 或敲命令。
   - 默认走最省心的傻瓜路线；**只有当用户追问细节或要求定制时**，才展开高级参数说明（保留完整能力，不丢专业度）。
2. **灵活自愈，不机械执行**：
   - 本手册里的命令是主路径，不是死剧本。遇到系统版本差异、手机品牌怪癖、网络代理、缺包或报错时，**先自己读原始报错排查并尝试安全修复，修完再复测**；不要把一长串英文报错甩给用户。
3. **看到更新提示立刻提醒**：
   - 任何 `daily-pilot` 命令输出出现 `[UPDATE_AVAILABLE]` 或 `update_notice` 时，顺口问用户：「检测到 Daily Pilot 有新版本（含 Skill/脚本/手机 App），要不要我现在帮你运行 `daily-pilot update` 整体一键更新？」
4. **装完必须真实检查验收**：
   - 不靠“命令返回 0”就宣称装好；每配完一块，必须实测出结果并告知用户。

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
> **问题 2（整理结果存到哪里？）**
> - **A. 新建一个 Obsidian 第二大脑文件夹（推荐）**：我自动帮你建好 `~/DailyPilotNotes`，装上 Obsidian 打开就能看每天记录、待办和人物关系
> - **B. 接入你已有的 Obsidian 知识库**：告诉我路径，我只增量补目录，绝不覆盖你原来的笔记
> - **C. 先存普通文件夹，以后再说**

用户答完，立刻自动执行 `daily-pilot setup init`（或 `daily-pilot vault init --dir <路径>`）完成基础初始化。

---

## 第二步：安卓手机傻瓜式接入（插 USB → 装预编译 App → 验收）

**先问一句品牌选择题**（以便给出精准菜单名）：
> 你的安卓手机是哪个品牌？A. 小米/红米（常见） / B. 华为/荣耀 / C. OPPO/一加 / D. vivo/iQOO / E. 三星或其他

接着按顺序推进，**每步自己检测通过再进下一步**：

1. **自动备好 ADB**：自己运行 `daily-pilot phone ensure-adb`（缺了会自动下官方 platform-tools，不麻烦用户）。
2. **引导插线开 USB 调试**：先跑 `daily-pilot phone guide --brand <品牌>`，只把「开发者选项 + USB 调试 + 品牌必开开关」用 3 行大白话发给用户，请用户插上数据线并勾选「一律允许调试」。
3. **探测并装预编译伴侣 App**：
   ```bash
   daily-pilot phone setup --json
   ```
   - 该命令会自动识别手机型号/分辨率 → 从 Release 下载预编译 `daily-pilot-companion.apk` → 安装并自动授予全套权限与保活白名单（无需用户装 JDK/Android SDK）。
   - 如果返回错误码：
     - `ERR_UNAUTHORIZED`：请用户看手机屏幕点「允许」。
     - `ERR_USB_INSTALL_RESTRICTED`：请用户打开「USB 安装」并盯着手机弹窗点「继续安装」，然后你自动重试。
     - `ERR_INJECT_EVENTS`：请用户打开「USB 调试（安全设置）/ 模拟点击」，然后你自动复测点击。
     - `ERR_NO_DEVICE`：提醒检查是否用了仅充电线、或通知栏把 USB 模式切为「传输文件」。
4. **真机冒烟验收（必做）**：
   - 运行 `daily-pilot phone look --json` 确认能读屏+截屏，并测一次无害的 `daily-pilot phone ctl selftest` 确认伴侣 App 绿灯（AI 眼镜默认关闭不会报红）。
5. **可选拔线无线化**（出一道小选择题）：
   > 手机已经连好了！要不要顺手开「同 Wi-Fi 无线连接」（以后不用插线也能控制）？A. 现在就开（推荐） / B. 先用着数据线

   选 A 就直接执行 `daily-pilot phone wireless`。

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
3. **10 秒闭环验收（必做）**：
   ```bash
   daily-pilot wechat smoke --json
   ```
   只读拉取「文件传输助手」最近消息，跑通立刻给用户看结果确认成功！

---

## 第四步：轻量化语音转写 + AI 会话定时整理收尾

1. **语音转写（一道极简选择题）**：
   > 手机录音转文字你想怎么配？
   > - **A. 用 MiniMax API（推荐，极轻，1 分钟装完，最便宜套餐就够用）**——把 API Key 发我，我自动写进 `secrets.env`
   > - **B. 纯本地离线转写（需下载约 1-2GB 模型）**
   > - **C. 先不录语音，只整理微信和电脑记录**

   收到 Key 后自动运行 `daily-pilot setup apply --json-data '{"secrets":{"MINIMAX_API_KEY":"..."}}'`；同时自己检查有没有 `ffmpeg`，没有就帮用户用 `winget install Gyan.FFmpeg`（Windows）或 `brew install ffmpeg`（macOS）装上。

2. **后台轻采集 + AI 定时整理会话（不锁死任何 AI，默认 Codex）**：
   - 自己运行 `daily-pilot collect --install-schedule` 安装唯一 1 个静默后台采集任务（每 30 分钟采一次，Windows 走 `pythonw` 不弹黑窗）。
   - **顺手帮用户配好 AI 会话定时任务**（用用户当前正在用的 AI 订阅直接跑整理，无需再买外部大模型 API）：
     - 如果你当前是 **Codex**：引导/直接建一个每天 22:30（或中午 12:30 + 晚上 22:30）的定时会话任务，提示词为：`按 daily-pilot-record skill 打包并整理今天的个人记录，写入我的 Obsidian 第二大脑知识库。`
     - 如果你当前是 **Claude Code / Antigravity**：用对应的定时/自动化功能设同样的定时提示词。

3. **最终总验收（必做）**：
   跑一次 `daily-pilot doctor --json` + `daily-pilot collect --tick`，把绿灯结果和「接下来怎么一句大白话用起来」简洁发给用户。
