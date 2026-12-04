# Daily Pilot

> **支持环境与已知限制**
> - **电脑**：仅支持 **Windows 10/11**（推荐，单机即可跑齐全部功能）和 **macOS**（手机控制 + 个人记录完整可用；PC 微信 4.x 本地直读仅支持 Windows，Mac 需可选远程连一台 Windows 电脑）。暂不支持 Linux 桌面开箱。
> - **手机**：仅支持 **Android 8.0 及以上（API 26+，覆盖老华为/荣耀 Android 9/10/11 至最新 Android 16）**（不支持 iPhone / iOS，不支持纯血鸿蒙 HarmonyOS NEXT）。

让你的 AI 助手（默认 **Codex**，同时兼容 **Claude Code / Antigravity / Cursor**）手把手带你装好并日常使用的个人效率工具箱：

1. **安卓手机控制与录音隐私管理（仅支持 Android 8.0+，不支持 iPhone）**：首次插线一键装预编译伴侣 App 并自动配好 **双通道无线（ADB 快通道 + 免 ADB 伴侣无障碍无线桥接）**——即便华为/荣耀拔线或 Android 8–10 重启关闭了 ADB 5555，也自动无缝切换免 ADB 无线通道继续控屏与同步录音/通知/定位（带 32 位随机口令，严格拒绝公网来源），同时支持 14KB 快通道截屏、跨平台 OCR 读屏、全天录音遥控、夜间/在家不录、电话/微信通话双声道分边，以及可选的**出门 5G 跨网远程控制（Tailscale）**。
2. **Windows PC 微信 4.x 只读记录提取**：单机 Windows 开箱直读（零 SSH、零落盘内存解密、严格 WAL 校验、Windows DPAPI 加密保护密钥，同时保留远程 SSH 模式）。
3. **轻量化个人记录 + Obsidian 第二大脑（越用越好用）**：ASR 默认推荐 **MiniMax API**（最便宜套餐就行），同时兼容其他 OpenAI 兼容语音套餐（硅基流动 SenseVoice / Groq / OpenAI），并自带 **<1GB 纯本地 CPU 备选**（`faster-whisper small int8`）与可选 **<80MB 轻量 ONNX 声纹识别**（免 PyTorch，自动标出本人说话）；单任务后台轻采集，由你当前的 AI 助手直接整理进 Obsidian 知识库（`claude-obsidian` 精简结构）+ 本地 HTML 时间线网页，并在每次整理后基于真实数据给出 1–2 条可一键执行的配置优化建议。
4. **自动检查更新 + 由用户决定是否一键升级**：每条命令自动附带 0ms 缓存检查（并附独立检查脚本 `scripts/check_update.py` 与 `daily-pilot check-update`），检测到新版时输出 `[daily-pilot:update]` 提示版本号与亮点，由用户自己决定是否运行 `daily-pilot update` 整体更新（代码 + 4 个 Skill + 依赖 + 手机 App，失败自动回滚）。

---

## 30 秒傻瓜起步（让你的 AI 助手全包）

```bash
git clone https://github.com/jessepwj/daily-pilot.git
cd daily-pilot

# macOS 一键安装（自动建 .venv 并同步全局 Skill 到本机所有 AI 助手）：
bash scripts/install.sh

# Windows PowerShell 一键安装：
# powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

装好后，直接打开你常用的任意 AI 助手（Codex / Claude Code / Antigravity / Cursor）说一句：

> **「帮我安装并配置 Daily Pilot」**

AI 会自动触发 `daily-pilot-setup` Skill：先用极简方式告诉你核心与进阶功能，再出 1-2 道默认推荐的选择题（**如果你已有 Obsidian 知识库，默认采用零破坏增量挂载合并，也支持新建或建独立子库**），把电脑端所有软件和预编译手机 App 自动配齐，并在最后交给你一张「开箱即用功能清单」。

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
daily-pilot check-update            # 快速检查是否有新版（不自动升级，由用户决定）
daily-pilot setup init              # 初始化配置与 Obsidian 第二大脑
daily-pilot phone setup             # 自动下 ADB + 预编译 APK 并装好授权
daily-pilot phone look              # 读屏（无障碍树 + 截屏 + 跨平台 OCR）
daily-pilot phone rec status        # 查看/开关/暂停伴侣 App 全天环境录音
daily-pilot phone call-rec          # 查看手机自带电话/微信通话录音状态与品牌开启指引
daily-pilot phone privacy show      # 查看夜间停录时段、家位置/Wi-Fi 与常去地点配置
daily-pilot voiceprint status       # 查看轻量免 PyTorch 声纹识别（<80MB CAM++ ONNX）状态
daily-pilot wechat setup            # Windows 本地微信 4.x 提取密钥（DPAPI 加密）
daily-pilot wechat smoke            # 10 秒验收：只读查「文件传输助手」
daily-pilot collect --tick          # 统一单次轻采集（电脑/手机/微信/ASR）
daily-pilot record pack             # 打包当天素材 + 自动生成可顺手优化建议
daily-pilot vault query "关键词"     # 检索 Obsidian 第二大脑
daily-pilot update                  # 一键整体更新（代码 + Skill + 依赖 + 手机 App）
```

> 进阶能力（可选，默认关闭不影响正常使用）：轻量 ONNX 声纹识别（`pip install -r requirements-voiceprint.txt`）、纯本地 `faster-whisper` 离线转写（`pip install -r requirements-local-asr.txt`）、Tailscale 出门 5G 远程控制、AI 智能眼镜拍照（伴侣 App 设置中开启）、Mac 远程连 Windows 微信。
