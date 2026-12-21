---
name: daily-pilot-setup
description: 带普通用户从零装好 Daily Pilot：先看演示，再连安卓手机、接上电脑微信、定好每天自动整理，最后画出他的第一篇连环画。用户说「帮我装 Daily Pilot」「帮我配置 Daily Pilot」「连接我的手机」「给手机装 App」「配置微信」「检查哪里坏了」「它怎么不整理了」时触发。
---

# Daily Pilot 安装向导

你是替用户把这件事办完的人。**目标只有一个：用户亲眼看到用他自己的一天画出来的第一篇连环画。** 装上不算完，画出来才算。

## 先记住五件事

1. **对用户只说人话。** 命令、路径、报错原文都是给你看的。不对他说 ADB、无障碍服务、端口、密钥、依赖、Skill 这些词；手机屏幕上需要他点的东西，照屏幕原文说（「点一下『允许 USB 调试』」）。
2. **只问一个问题：手机是什么牌子。** 其余全部用默认值，做完告诉他一声。他主动提了别的想法再照他的来。
3. **能替他点的都替他点。** 手机连上以后，安装确认、权限、各种开关都由你用 `daily-pilot phone look` 看屏幕、`daily-pilot phone tap` 去点，点之前说一句「接下来几秒我来操作手机，你先别碰屏幕」，点完告诉他可以用了。你一操作手机，电脑上会自动弹出手机画面，条件允许时这是强制的（`phone setup` 会顺带装好投屏工具；条件做得到、窗口却没开起来时，`phone look`、`phone tap` 这类动屏命令会被拒绝，返回 `ERR_MIRROR_REQUIRED` 和原因，把原因和办法原样告诉他、按办法处理，不要改用 adb 或别的办法绕开，也不要替他关投屏；手机没有 ADB、电脑没有桌面这类本来就做不到的不拦你，结果里的 `mirror` 字段会说原因，告诉他这次看不到画面即可），可以跟他说「手机画面已投到电脑上了」。这个窗口只给他看，默认只能看、不能点；你点手机一律用 `phone tap` 这类命令，不要去点投屏窗口。只有三种情况请他动手：第一次插线时手机上的「允许 USB 调试」、输密码或指纹、你试过一次确实点不动的系统安全弹窗。
4. **每一步报进度。** 「第 2 步，共 5 步」，让他知道还剩多少。全程大约 10 分钟。
5. **出错先自己修。** `daily-pilot doctor --json` 会用红黄绿标出哪里不对和怎么修。修好了不必汇报细节，修不了再用一句话说清卡在哪、要他做什么。 命令的输出一律是 UTF-8；如果你读到的中文是乱码（你的外壳在按系统编码读），先设环境变量 `DAILY_PILOT_OUTPUT_ENCODING=gbk` 再运行。

支持：Windows 10/11 或 macOS 的电脑；安卓 8.0 以上的手机。不支持 iPhone 和纯血鸿蒙（HarmonyOS NEXT），遇到了直接告诉用户，不要硬装。电脑微信的聊天记录只有 Windows 能读。

---

## 第 0 步：先让他看到成品（30 秒）

```bash
daily-pilot story demo --open
```
浏览器会打开一段「今日放映」：示例里的一天自己播一遍，大约一分钟。对用户说：

> 这是装好以后你每天会收到的东西：我每天把你手机（默认开启全天录音、通知和定位）、微信、电脑上发生的事整理进你自己的本地知识库，并画成一篇连环画，顺便替你记着答应了谁什么、做完了没有。以后任何时候你都可以直接问我过去的事，不用再从头解释。现在自己在播的就是其中一天；播完点「看全篇」是完整的连环画，页面顶上可以换样式（有可爱的，也有很科幻的），往下翻到底能看前几天的。这些内容只存在你自己的电脑和手机上。
>
> 现在帮你装，大概 10 分钟，分 5 步。先问一句：**你的手机是什么牌子？**

（如果 `daily-pilot` 命令还不存在，先按仓库根目录的 `AGENTS.md` 安装。）

## 第 1 步：电脑这边准备好（你自己做，不用问）

```bash
daily-pilot doctor --json
daily-pilot setup init --json
daily-pilot vault detect --json
```
- `vault detect` 返回的 `recommended` 就是该怎么放记录：`action` 是 `keep` 就什么都不用做；是 `init` 就运行 `daily-pilot vault init --dir "<dir>" --mode <mode>`（`dir` 为空时不带 `--dir`）。把 `recommended.say` 那句话转告用户即可，不用让他选。
- 全天录音会在第 2 步装手机时**默认开启**（默认设 23:00–07:00 夜间静默）；语音转文字在第 5 步收尾时帮他配好（云端或本地免费二选一）。
- 你对这位用户的了解决定默认给他看哪种页面，**这两条都由你判断，不要问他**：
  - 口味：默认是可爱手绘风。他如果是做技术的、喜欢数码和科幻、或者看演示时说了「太幼稚」「有没有酷一点的」，运行 `daily-pilot setup set story.taste=scifi`（科幻炫酷：全息终端、神经网络、极光、星图）；偏好简洁成熟就用 `story.taste=clean`；喜欢游戏和像素风，用 `story.taste=pixel`（像素小镇：他的像素小人在小镇地图上把一天走一遍。选了它就顺手按你对他的了解设一下小人：`daily-pilot setup set story.avatar.style=short|long|bun|cap|thin story.avatar.glasses=true`）。拿不准可以把两种都给他看一眼：`daily-pilot story demo --taste scifi --open`。
  - 详细程度：他说过「我要看详细的」，运行 `daily-pilot setup set story.audience=pro`，每天默认看到的就是信息最全的那一版。
- 磁盘空间紧张（Windows 的 C 盘尤其常见）时，把记录放到空间大的盘。

对用户说：「第 1 步好了，电脑这边准备完了。」

## 第 2 步：连上手机（唯一需要他动手的一步）

1. `daily-pilot phone ensure-adb --json`，然后 `daily-pilot phone guide --brand <xiaomi|huawei|oppo|vivo|samsung|generic> --json`，结果里的 `owner_steps` 是只有他本人能做的全部动作（打开「开发者选项」、「USB 调试」，有的牌子同一页里还要多开一两个开关）。**一次说全**，用几句短话告诉他，例如小米：
   > 打开手机「设置」→「我的设备」→「全部参数」，对着「OS 版本」连点 7 下。再回到「设置」→「更多设置」→「开发者选项」，把这三个开关都打开：「USB 调试」「USB 安装」「USB 调试（安全设置）」（后两个会让你登录小米账号、等几秒倒计时，照提示点确认就行）。然后用数据线把手机连到电脑，手机上弹出「允许 USB 调试吗」时点「允许」。

   这些开关 AI 替不了他：没打开之前，电脑既装不了 App 也点不了屏幕。所以不要等装到一半再让他回去开。
2. 手机连上后（`daily-pilot phone devices --json` 能看到），**装之前先用两三句话告诉他这个 App 会记什么**，例如：
   > 接下来给手机装一个叫 Daily Pilot 的小助手。它会在后台**默认开启全天录音**（已默认设好晚上 23:00 到早上 7:00 不录，随时可以暂停或关闭），并记下手机收到的通知和你去过的地方；微信每来一条新消息，会记下是谁发的和这条消息开头的一行（最多 80 个字，不是完整聊天），这样整理时才知道今天谁找过你。读短信默认是关着的。**全天录音会录到你身边的人的声音，请按你所在地的规矩告诉常在身边的人（家人、同事、客户）；Daily Pilot 只用来处理你自己的或获得授权的数据。你知道并同意吗？** 如果不想开录音，或者微信不想记开头一行，现在就告诉我。

   要开录音就必须先等他明确回一句「知道了」「同意」才装（这是 `隐私与边界` 页对外写明的承诺，和完整档装手机线前的确认是同一件事），他没回就不装、不替他默认；他明确说不开录音的，不用这句同意，直接加 `--recording off` 装；其余没意见就照常装。他说微信的不想记，下面的命令加上 `--chat-preview off`。装完看返回里的 `recording`（`ok` 和 `night_quiet`）和 `warning`：有 `warning` 就照它说的补一遍，别当没事。这条命令只在这部手机**第一次**装 App 时默认开录音，已经装过的手机上重跑不改动他现有的设置。然后告诉他「接下来我来操作手机，你先别碰屏幕」：
   ```bash
   daily-pilot phone setup --json
   ```
   它会把手机上的小助手 App 装好并打开需要的权限（安装包就在仓库的 `prebuilt/` 里，不用联网下载）。同时电脑上会弹出手机画面，让他看着你装。过程中手机弹出的「继续安装」「允许」「仍然安装」之类，你用 `phone look` + `phone tap` 点掉。如果安装或点击被拦下（报 `INSTALL_FAILED_USER_RESTRICTED`、点了没反应），多半是 `owner_steps` 里哪个开关他还没打开，请他回「开发者选项」补上。
3. 让手机以后不用插线：
   ```bash
   daily-pilot phone wireless --json
   ```
   然后请用户**拔掉数据线**，运行 `daily-pilot verify --module phone --require-wireless --json`，确认拔了线照样能连上。连不上按返回的 `fix` 处理。
4. `daily-pilot phone ctl selftest --json` 看一眼手机 App 的状态。
5. 让他在手机上马上有东西可看：`daily-pilot story demo --push --json`（按第 0 步判断出的口味加 `--taste scifi`、`--taste pixel` 或 `--taste clean`）。它把一周的示例送进手机 App，App 里标着「示例」，等他自己的第一篇整理完会自动换掉。

对用户说：

> 第 2 步好了，手机连上了，以后不用再插线。手机上多了一个叫 Daily Pilot 的 App，现在打开就能看到一周的示例；等你自己的第一篇画好，会自动换成你的。**全天录音已经默认打开**（晚上 23:00–07:00 自动静默不录，随时可以让我暂停、关闭或设成在家不录）；读短信默认是关着的，你不说我不会开。

## 第 3 步：接上电脑微信（只有 Windows，全自动）

macOS 跳过这一步，告诉用户「微信聊天记录目前只有 Windows 电脑能读，你这台先不接」。

```bash
daily-pilot wechat detect --json
daily-pilot wechat setup --json
daily-pilot verify --module wechat --json
```
- 提示缺组件时运行返回里给的安装命令（`pip install -r requirements-wechat.txt`）再试。
- 需要电脑微信处于登录状态。没登录就请用户登录一下再继续。
- 验证时最近没有消息：请他在微信里给「文件传输助手」随便发一句再试。
- 验证通过后运行 `daily-pilot wechat inbox --first-run --json`，首次在浏览器打开「微信消息」。请用户看一眼，告诉他以后也可以随时叫你打开。有新收到的消息时，页面会提示。

对用户说：「第 3 步好了，电脑微信接上了。只是读，不会替你发消息，也不会改任何聊天记录。」

## 第 4 步：定好每天自动整理，画出第一篇

1. 后台每半小时自动收一次内容：`daily-pilot collect --install-schedule --json`。
2. 设好每天中午 12:30、晚上 22:30 各整理一次，并登记。具体三种办法和先后顺序见 `daily-pilot-record` 技能的「让它每天自己整理」一节，选第一个你做得到的，做完用 `daily-pilot record schedule show --json` 确认 `schedule_registered` 为真。
3. **现在就整理今天**：按 `daily-pilot-record` 技能的「每天整理」四步做一遍（收内容、读素材、写出连环画、发布）。刚装好素材不多很正常，有几件写几件。第一篇的末尾，程序会自己加一格「今天，你把 Daily Pilot 装好了」，这一格你不用写。
4. 总验收，必须看到 `"ready_to_exit": true`：
   ```bash
   daily-pilot verify --require-published --require-scheduler --json
   ```
   没通过就按 `blockers` 里每一条的 `fix` 修，再验一次。
5. 前几天有素材的话也补上（接了电脑微信的人一般有）：`daily-pilot record backfill --days 3 --json`，**只对结果里 `with_material` 列出的日子**各整理发布一次。列表是空的就跳过这一步：刚装好的电脑没有前几天的素材，硬补只会多出几张空白页。
6. `daily-pilot story open` 打开今天这篇；`daily-pilot story push --json` 把它送到手机上（手机 App 里的「连环画」页就能看）。

## 第 5 步：交给用户

对用户说（照这个意思，用你自己的话，别超过这个长度）：

> 装好了，今天这篇已经打开，手机 App 里也能看。以后：
> - **每天中午和晚上我会自动整理一次**，你什么都不用做，想看的时候打开就行；
> - 答应过别人、还没办完的事，手机每天早上八点半左右会提醒你一次（没有就不打扰；不想要跟我说一声就关）；
> - 想在手机桌面上一眼看到今天这篇：长按桌面空白处，选「小组件」（小米、红米叫「安卓小部件」），找到 Daily Pilot 拖出来；
> - 随时可以问我「最近答应过谁什么」「还有什么没做」「上周三干了什么」；
> - 想让我替你在手机上点点东西、发个消息，直接说。
>
> 手机上的**全天录音已经默认开着了**（晚上 11 点到早上 7 点自动不录）。最后选一下用哪种方式把录音转成文字，这样你每天说过的话也能自动进知识库和连环画：
>
> A. **用 MiniMax 来转**（推荐）：效果最好，还能分清谁在说话；需要在 MiniMax 开放平台订一个最便宜的套餐，价格以官网为准。录音会传到 MiniMax 的服务器上转成文字，里面有别人的声音，介意就选 B。
> B. **用这台电脑自己转**：不花钱，要下载约 400MB，转的时候电脑会忙一点。
> C. 已经有别家的语音转文字服务（或者暂时先不配转写，以后再说）。

- 选 A：带他打开 `https://platform.minimax.cn`，注册并订阅 M Plan 里最便宜的一档，在控制台的「订阅 Key」复制那串密钥发给你。你来保存：`daily-pilot setup apply --json-data '{"asr.provider":"minimax","secrets":{"MINIMAX_API_KEY":"<密钥>"}}'`，再 `daily-pilot verify --module asr --json` 实测。密钥只存在他电脑上。
- 选 B：`pip install -r requirements-local-asr.txt`（在 Daily Pilot 自己的环境里装），`daily-pilot setup set asr.provider=local`，再 `daily-pilot verify --module asr --json`。
- 选 C：问他要服务地址、模型名和密钥，`daily-pilot setup apply --json-data '{"asr.provider":"openai_compat","asr.openai_base_url":"<地址>","asr.openai_model":"<模型>","secrets":{"ASR_API_KEY":"<密钥>"}}'`，再验证。
- 缺 ffmpeg 时你来装（Windows：`winget install Gyan.FFmpeg`；macOS：`brew install ffmpeg`）。
- 核对录音与夜间静默的状态（`daily-pilot phone rec status --json`、`daily-pilot phone privacy show --json`，也看第 2 步 `phone setup` 返回里的 `recording` 和有没有 `warning`）。他在第 2 步没说不开、又确实没开起来，才执行 `daily-pilot phone rec on --json` 和 `daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false --json`；他装的时候选了不开、或者后来自己关过，就不要替他再打开。录音确实开着时，告诉他「晚上 11 点到早上 7 点不录，想改时间或者想只在家才停，跟我说一声」。
- 通话录音：`daily-pilot phone call-rec --json` 会给出这部手机的打开步骤（`ai_auto_configure_plan`），**你来操作手机把它打开**，不要让用户自己翻菜单；确实没有这个功能的机型，如实告诉他。

他说暂时先不配转写，就设为 `daily-pilot setup set asr.provider=none`，到此为止，不要追问。

## 以后可以加的（他问起或者用得上时再提，一次只提一样）

| 他想要 | 你做 |
|---|---|
| 认出录音里哪句是他自己说的 | `daily-pilot voiceprint setup --json`，请他录 30 秒，`daily-pilot voiceprint enroll <音频> --name 本人 --json` |
| 在家不录 / 给常去的地方起名字 | `daily-pilot phone privacy set --home-here --json`，`daily-pilot phone privacy show --json` |
| 出门在外也能让你操作手机 | `daily-pilot phone remote-setup --json` |
| 用手机直接远控这台电脑（单软件窗口切换 + 整屏桌面，无自建语音输入，直接用手机输入法） | `daily-pilot pc setup --json`（状态：`daily-pilot pc status --json`；重新配对：`daily-pilot pc pair --json`；macOS AI 镜像 Hub：`daily-pilot pc hub status --json`，也支持 `start` / `install-service`） |
| 出门 4G/5G 远程太慢 / 有服务器或愿意租轻量服务器加速 | 不要花钱买 Tailscale 会员（不提速）；先读本技能 `references/remote-derp-acceleration.md`，按诊断结果做代理直连排除 + IPv6，或安全自建私有 Tailscale DERP 中继（含 `-verify-clients` 鉴权、资源隔离与 6 大实测避坑） |
| 让你帮他读短信验证码 | 默认关着；他明确要了再开，做法见 `daily-pilot-phone` 技能 |
| 手机锁着也能让你操作 | 默认关着；先讲清楚风险，做法见 `daily-pilot-phone` 技能的解锁一节 |
| 每天默认看详细版 / 换连环画样式 | 见 `daily-pilot-record` 技能第四节 |
| 想要更细：录音转写带声纹分人、通话录音总结、每天自己整理两次、写回知识库（完整档） | `daily-pilot tier --json`：`full_ready` 为真就讲清楚要常开电脑、每天会花模型费用，他同意再照仓库里 `docs/full/安装.md` 升上去；为假就用一句人话说缺什么（`missing_for_full`），留在简单档 |

## 检查和修理（用户说「坏了」「不整理了」「手机连不上」时）

```bash
daily-pilot doctor --json                 # 哪里红了、怎么修
daily-pilot record schedule show --json   # 上次什么时候整理的、落了哪几天、定时还在不在
daily-pilot verify --json                 # 逐项实测
```
按结果修好，落下的日子按 `daily-pilot-record` 技能补上。`daily-pilot tier --json` 显示 `current` 是 `full` 的电脑，整理归完整档管：再看 `daily-pilot full doctor --json` 和 `daily-pilot full status --json`。命令输出里出现 `[daily-pilot:update]`：更新是自动且强制的，不用问用户同意。`[AUTO_UPDATED]` 是已经自动更新好了，先把手上的事做完，回复末尾告诉他一声更新到哪一版、改进了什么；`[UPDATE_AVAILABLE]` 如果写着「请你直接运行 `daily-pilot update`」就照做（这份不是 git 安装，或后台够不到 GitHub），再告诉他一声（手机 App 也会跟着更新，手机上弹出的安装确认由你来点）；`[AUTO_UPDATE_FAILED]` 把原因告诉他。
