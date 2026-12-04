# Daily Pilot

> **支持环境与已知限制**
> - **电脑**：仅支持 **Windows 10/11**（推荐，单机即可跑齐全部功能）和 **macOS**（手机控制 + 个人记录完整可用；PC 微信 4.x 本地直读仅支持 Windows，Mac 需可选远程连一台 Windows 电脑）。暂不支持 Linux 桌面开箱。
> - **手机**：仅支持 **Android 8.0 及以上（API 26+，覆盖老华为/荣耀 Android 9/10/11 至最新 Android 16）**（不支持 iPhone / iOS，不支持纯血鸿蒙 HarmonyOS NEXT）。

让你的 AI 助手（默认 **Codex**，同时兼容 **Claude Code / Antigravity / Cursor**）手把手带你装好并日常使用的个人效率工具箱：

1. **安卓手机控制（仅支持 Android 8.0+，不支持 iPhone）**：插上 USB 线由 AI 一步步引导接入、开权限前先给透明说明（**短信读取默认关闭**，按需开启）、自动下载预编译伴侣 App（无需装 JDK/Android SDK）、支持 14KB 快通道截屏、Windows/macOS 原生 OCR 读屏、点击滑动、同 Wi-Fi 无线连接与重启后免插线恢复，以及可选的**出门 5G 跨网远程控制（Tailscale 一键配置与校验）**。
2. **Windows PC 微信 4.x 只读记录提取**：单机 Windows 开箱直读（零 SSH、零落盘内存解密、严格 WAL 校验、Windows DPAPI 加密保护密钥，同时保留远程 SSH 模式）。
3. **轻量化个人记录 + Obsidian 第二大脑**：ASR 默认推荐 **MiniMax API**（最便宜套餐就行），同时兼容用户手头已有的其他 OpenAI 兼容语音套餐（如硅基流动 SenseVoice / Groq / OpenAI，支持一键实测调用），并自带 **<1GB 纯本地 CPU 备选**（`faster-whisper small int8`，免装 PyTorch）；单任务后台轻采集，由你当前正在用的 AI 助手（及其定时会话）直接整理并沉淀进 Obsidian 知识库（`claude-obsidian` 精简结构）+ 本地 HTML 时间线网页。
4. **运行即反馈更新 + 一键整体更新**：任意命令执行完自动提示是否有新版（含核心代码、4 个 Skill、依赖、手机 App），运行 `daily-pilot update` 一次性整体同步，失败自动回滚。

---

## 30 秒傻瓜起步（让你的 AI 助手全包）

```bash
git clone https://github.com/jessepwj/daily-pilot.git
cd daily-pilot
pip install -e .
daily-pilot skill install
```

装好后，直接打开你常用的 AI 助手（Codex / Claude Code / Antigravity）说一句：

> **「帮我安装并配置 Daily Pilot」**

AI 会自动触发 `daily-pilot-setup` Skill：先自动体检，再出 1-2 道简单选择题，把电脑端所有软件和预编译手机 App 自动配齐，只在手机上必须你点的几下给你最直白的指引。

---

## 内置 4 个 Skill（随仓库统一更新）

| Skill | 用途 |
|---|---|
| `daily-pilot-setup` | 从零安装向导与体检排障（装完退场，不占平时上下文） |
| `daily-pilot-phone` | 安卓手机日常操控（读屏/点击/验证码/无线恢复） |
| `daily-pilot-wechat` | Windows 微信 4.x 聊天记录只读查询与整理 |
| `daily-pilot-record` | 每日记录打包、AI 会话定时整理与 Obsidian 第二大脑沉淀 |

---

## 常用命令

```bash
daily-pilot doctor                  # 全项红黄绿体检
daily-pilot verify                  # 真可用通关验收（确保每项能力实测跑通，输出 ready_to_exit）
daily-pilot setup init              # 初始化配置与 Obsidian 第二大脑
daily-pilot phone setup             # 自动下 ADB + 预编译 APK 并装好授权
daily-pilot phone look              # 读屏（无障碍树 + 截屏 + 跨平台 OCR）
daily-pilot wechat setup            # Windows 本地微信 4.x 提取密钥（DPAPI 加密）
daily-pilot wechat smoke            # 10 秒验收：只读查「文件传输助手」
daily-pilot collect --tick          # 统一单次轻采集（电脑/手机/微信/ASR）
daily-pilot record pack             # 打包当天素材供 AI 会话直接整理
daily-pilot vault query "关键词"     # 检索 Obsidian 第二大脑
daily-pilot update                  # 一键整体更新（代码 + Skill + 依赖 + 手机 App）
```

> 进阶能力（可选，默认关闭不影响正常使用）：AI 智能眼镜拍照（在伴侣 App 设置中开启）、Tailscale 跨网控制、Mac 远程连 Windows 微信、纯本地 `faster-whisper` 离线转写（`pip install -r requirements-local-asr.txt`）。
