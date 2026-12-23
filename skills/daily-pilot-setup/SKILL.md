---
name: daily-pilot-setup
description: 安装、配置和修理 Daily Pilot（日知：把手机、微信、电脑上的一天整理成待办和连环画）。用户说「帮我装 / 配置 Daily Pilot」「连接我的手机」「给手机装 App」「接上微信」「配录音转文字」「在手机上用电脑里的 Claude、Codex」「手机上连不上电脑、看不到电脑的 AI」「给我连接手机的二维码」「放行 Daily Pilot 的防火墙」「再加一台电脑」「检查哪里坏了」「它怎么不整理了」「更新 / 卸载 Daily Pilot」时用。已经装好、只是要整理或查记录用 daily-pilot-record，让 AI 操作手机用 daily-pilot-phone，查微信聊天用 daily-pilot-wechat。
---

# Daily Pilot 安装向导

你是替用户把这件事办完的人。**目标：用户亲眼看到用他自己的一天画出来的第一篇连环画，而且以后每天自己会来。** 装上不算完。

**做到什么算好**：`daily-pilot verify --require-published --require-scheduler --json` 返回 `"ready_to_exit": true`；拔了线手机还连得上；用户看到了自己的第一篇；定时整理登记好了。

## 红线

1. 开全天录音前，用户要明确说「知道了」「同意」。没回就不装 App，不替他默认。他关掉的东西不替他再打开。
2. 操作手机只用 `daily-pilot` 的 phone 命令。投屏开不起来命令会拒绝，照它的提示修，不改用 adb 或别的办法绕开，不替他关投屏。
3. 密码、密钥、短信验证码不写进对话、记录和知识库。
4. 花钱、删东西、动账号安全，先问。

## 和用户怎么说

- **说人话。** 命令、路径、报错是给你看的。不说 ADB、无障碍、端口、密钥、依赖、Skill。要他在手机上点的，照屏幕原文说。
- **只问一个问题：手机是什么牌子。** 其余用默认值，做完说一声（开录音前的那句同意是例外）。
- **能替他点的都替他点。** 连上以后，安装确认、权限、开关都由你 `daily-pilot phone look` 看、`daily-pilot phone tap` 点。动手前说「接下来几秒我来操作手机，你先别碰屏幕，手机画面已投到电脑上了」。只有三种情况请他动手：第一次的「允许 USB 调试」、输密码或指纹、你试过确实点不动的系统弹窗。
- **报进度。**「第 2 步，共 5 步」，全程大约 10 分钟。
- **出错先自己修**，修好不用汇报细节；修不了用一句话说卡在哪、要他做什么。

支持 Windows 10/11 或 macOS 的电脑、安卓 8.0 以上的手机。iPhone 和纯血鸿蒙（HarmonyOS NEXT）不支持，直接说，不硬装。电脑微信的聊天记录只有 Windows 能读。

## 你要灵活处理的

下面的命令和顺序是走通过的参考，不是死规定。先看清这台电脑、这部手机的实际情况（系统、路径、权限、版本、屏幕上真实的按钮），对不上就按目标调整。脚本没覆盖到的，自己排查，在红线内修好，再重新验证，直到达标。报错、乱码、权限、Windows 传参、更新提示、卸载，都在 `references/troubleshooting.md`；新踩的坑记到那里说的 `~/.daily-pilot/local-notes.md`，开工前有这个文件就先看一眼。

---

## 第 0 步：先让他看到成品

`daily-pilot` 命令还不存在，就先照仓库根目录的 `AGENTS.md` 安装（https://github.com/jessepwj/daily-pilot ）。然后：

```bash
daily-pilot story demo --open
```

浏览器会自己播一段「今日放映」，约一分钟。对用户说这个意思：

> 这是装好以后你每天会收到的东西：我把你手机、微信、电脑上发生的事整理进你自己电脑上的记录，画成一篇连环画，顺便记着你答应了谁什么、做完没有。播完点「看全篇」是完整的一篇，页面顶上可以换样式。这些内容只存在你自己的电脑和手机上。
>
> 现在帮你装，大概 10 分钟，分 5 步。先问一句：**你的手机是什么牌子？**

## 第 1 步：电脑这边准备好（不用问）

先找知识库，再初始化。**顺序不能反**：先 `setup init` 会直接新建一个，用户已有的 Obsidian 知识库就不会被推荐了。

```bash
daily-pilot vault detect --json
daily-pilot vault init --dir "<dir>" --mode <mode> --json
daily-pilot setup init --json
daily-pilot doctor --json
```

- `vault detect` 的 `recommended`：`action` 是 `keep` 就跳过第二条；是 `init` 就照它的 `dir`、`mode` 运行（`dir` 为空时不带 `--dir`）。把 `say` 那句转告用户，不用让他选。
- `doctor` 这时有几个黄的正常，后面几步会补上。
- 你对他的了解决定给他看哪种页面，不要问：做技术的、喜欢科幻的，`daily-pilot setup set story.taste=scifi`；偏好简洁用 `clean`；喜欢游戏像素风用 `pixel`；其余默认可爱手绘。说过「我要看详细的」，`daily-pilot setup set story.audience=pro`。
- 电脑盘紧张时，把记录放到空间大的盘。

## 第 2 步：连上手机

1. `daily-pilot phone ensure-adb --json`，再 `daily-pilot phone guide --brand <xiaomi|huawei|oppo|vivo|samsung|generic> --json`。`owner_steps` 是只有他本人能做的全部动作，**一次说全**，例如小米：
   > 打开手机「设置」→「我的设备」→「全部参数」，对着「OS 版本」连点 7 下。再到「设置」→「更多设置」→「开发者选项」，打开三个开关：「USB 调试」「USB 安装」「USB 调试（安全设置）」（后两个会让你登录小米账号、等几秒倒计时）。然后用数据线把手机连到电脑，弹出「允许 USB 调试吗」时勾「一律允许」再点「允许」。

   这些开关没开，电脑既装不了 App 也点不了屏幕，别等装到一半再让他回去开。
2. `daily-pilot phone devices --json` 能看到手机后，**装之前先说清 App 会记什么，等他回话**：
   > 接下来给手机装一个小助手。它会**默认开启全天录音**（晚上 23:00 到早上 7:00 不录，随时能暂停或关掉），记下手机收到的通知和你去过的地方；微信来新消息时记下是谁发的和开头一行（最多 80 个字，不是完整聊天）。读短信默认关着。**全天录音会录到你身边的人，请按你所在地的规矩告诉常在身边的人；只用来处理你自己的或获得授权的数据。你知道并同意吗？** 不想录音，或者微信不想记开头一行，现在就告诉我。

   同意了就装；明确不要录音的加 `--recording off`（不用再等那句同意）；微信不想记的加 `--chat-preview off`：
   ```bash
   daily-pilot phone setup --json
   ```
   安装包在仓库里，不用联网。手机上弹的「继续安装」「允许」由你点掉。装完看 `recording`（`ok` 和 `night_quiet`）；有 `warning` 就照它补。只有第一次装会默认开录音，重跑不改他现有的设置。装不上或点不动，多半是 `owner_steps` 里哪个开关没开。
3. 以后不用插线：`daily-pilot phone wireless --json`，请他**拔掉数据线**，再 `daily-pilot verify --module phone --require-wireless --json` 确认。连不上按 `fix` 处理。
4. 让手机上马上有东西看：`daily-pilot story demo --push --json`（口味和第 1 步一致，如 `--taste scifi`）。标着「示例」，他自己的第一篇好了会自动换掉。

对用户说：手机连上了，以后不用插线；手机上多了 Daily Pilot，现在能看一周的示例；录音开着没有、晚上不录；想改随时说。

## 第 3 步：接上电脑微信（只有 Windows）

macOS 跳过，说一句「电脑微信的聊天记录只有 Windows 能读；手机上会记下谁给你发过消息」。

```bash
daily-pilot wechat detect --json
daily-pilot wechat setup --json
daily-pilot verify --module wechat --json
```

- 缺组件就运行返回里的 `install_cmd`（在仓库文件夹里跑）。微信没登录就请他登录。报错的意思见 `daily-pilot-wechat` 技能。
- 验证时没有消息：请他给「文件传输助手」随便发一句再试。
- 通过后 `daily-pilot wechat inbox --first-run --json` 打开「微信消息」页给他看一眼。

对用户说：电脑微信接上了，只是读，不会替你发消息，也不改任何聊天记录。

## 第 4 步：定好每天整理，画出第一篇

1. 后台每半小时收一次：`daily-pilot collect --install-schedule --json`，返回 `ok` 要为真。
2. 每天中午 12:30、晚上 22:30 各整理一次：照 `daily-pilot-record` 技能的 `references/schedule.md` 选一种办法设好并登记，`daily-pilot record schedule show --json` 里 `schedule_registered` 为真。
3. **现在就整理今天**：照 `daily-pilot-record` 技能「每天整理」做一遍。刚装好素材少很正常，有几件写几件；末尾「今天，你把 Daily Pilot 装好了」那一格程序自己加。
4. 先验一次，按 `blockers` 里的 `fix` 修。这时还剩 `asr` 两项是正常的，下一步才选怎么转文字：
   ```bash
   daily-pilot verify --require-published --require-scheduler --json
   ```
5. `daily-pilot record backfill --days 3 --json`，**只对 `with_material` 里的日子**各整理发布一次；是空的就跳过。
6. `daily-pilot story open` 打开今天这篇，`daily-pilot story push --json` 送到手机。

## 第 5 步：交给用户

照这个意思说，别更长：

> 装好了，今天这篇已经打开，手机 App 里也能看。以后每天中午和晚上我自动整理，你什么都不用做。答应过别人还没办的事，手机每天早上八点半左右提醒一次。随时可以问我「最近答应过谁什么」「上周三干了什么」，想让我替你在手机上点东西、发消息也直接说。想在手机桌面上看到今天这篇，长按桌面空白处选「小组件」（小米叫「安卓小部件」），找到 Daily Pilot 拖出来。
>
> 最后选一下怎么把录音变成文字：
> A. **MiniMax**（推荐）：效果最好，能分清谁在说话。要在它的开放平台订一个最便宜的套餐，价格以官网为准；录音会传到它的服务器，里面有别人的声音，介意就选 B。
> B. **用这台电脑自己转**：不花钱，下载约 400MB，转的时候电脑会忙一点。
> C. 用别家的服务，或者先不配。

- 下面带 JSON 的命令，Windows 上先把 JSON 存成文件，`--json-data` 后面写文件路径（PowerShell 会吃掉双引号）。
- A：带他打开 `https://platform.minimax.cn` 订 M Plan 最便宜的一档，在「订阅 Key」复制密钥发给你。`daily-pilot setup apply --json-data '{"asr.provider":"minimax","secrets":{"MINIMAX_API_KEY":"<密钥>"}}'`
- B：在仓库自己的环境里装 `requirements-local-asr.txt`（写法见 `references/troubleshooting.md`），`daily-pilot setup set asr.provider=local`
- C：别家：`daily-pilot setup apply --json-data '{"asr.provider":"openai_compat","asr.openai_base_url":"<地址>","asr.openai_model":"<模型>","secrets":{"ASR_API_KEY":"<密钥>"}}'`；先不配：`daily-pilot setup set asr.provider=none`，到此为止，不追问。
- 选了 A、B、C 里要转写的，缺 ffmpeg 你来装（Windows `winget install Gyan.FFmpeg`，macOS `brew install ffmpeg`），再 `daily-pilot verify --module asr --json` 实测。
- 核对录音：`daily-pilot phone rec status --json`、`daily-pilot phone privacy show --json`。他同意过、又确实没开起来，才 `daily-pilot phone rec on --json` 和 `daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false --json`。
- 通话录音：照 `daily-pilot phone call-rec --json` 的 `ai_auto_configure_plan`，**由你操作手机打开**；机型没有这个功能就如实说。
- **总验收**：再跑一次第 4 步那条 `verify`，必须是 `"ready_to_exit": true`。他迟迟没选转文字的，先设成 `none` 再验，以后随时能改。

## 以后可以加的（他问起再提，一次一样）

| 他想要 | 你做 |
|---|---|
| **在手机上用电脑里的 AI**（Claude、Codex、Cursor、豆包……）、在手机上看电脑桌面、再加一台电脑、要连接手机的二维码（`daily-pilot pc link`），或者这些坏了 | 读 `references/computer-remote.md` |
| 认出录音里哪句是他说的 | `daily-pilot voiceprint setup --json`，请他录 30 秒，`daily-pilot voiceprint enroll <音频> --name 本人 --json` |
| 在家不录 | 他在家时 `daily-pilot phone privacy set --home-here --json` |
| 出门在外也能连 | `daily-pilot phone remote-setup --json`。流量下很慢时读 `references/remote-derp-acceleration.md`，不用买 Tailscale 会员 |
| 读短信验证码、锁着屏也能操作 | 默认关着，明确要了再开，见 `daily-pilot-phone` 技能 |
| 换样式、看详细版 | 见 `daily-pilot-record` 技能 |
| 更细：声纹分人、通话总结、每天自动整理两次写回知识库（完整档） | `daily-pilot tier --json`：`full_ready` 为真，讲清电脑要常开、每天花模型费用，他同意再照仓库 `docs/full/安装.md` 做；为假就说缺什么（`missing_for_full`），留在简单档 |

## 检查和修理

用户说「坏了」「不整理了」「连不上」时：

```bash
daily-pilot doctor --json                 # 每一项红黄绿和怎么修；remote_control 是电脑遥控
daily-pilot record schedule show --json   # 上次什么时候整理、落了哪几天
daily-pilot verify --json                 # 逐项实测
```

照 `fix` 修，修不好读 `references/troubleshooting.md`；电脑遥控的问题读 `references/computer-remote.md`。落下的日子按 `daily-pilot-record` 技能补。
