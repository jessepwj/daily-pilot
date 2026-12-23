# 让 Daily Pilot 认得一个新的 AI 软件（给 AI 看）

手机上的「电脑」页能遥控电脑上开着的 AI 对话软件：看对话、发消息、停止、新建。大多数软件不用配置就能认出来（Mac、Windows 都是）。这份说明用在认错或漏认的时候：手机上提示「没认出……」，或者发不出、读不全、分不清谁说的。还没开通、手机连不上电脑、权限没给，先看 `skills/daily-pilot-setup/references/computer-remote.md`。

你要做的是**告诉它这个软件里哪个控件是什么**，写成一条修正，运行中的服务立即生效。

## 做到什么算好

`daily-pilot pc hub check <软件> --send` 里没有 ✗ 和 `!`。它会新建一个对话、发一句测试、看得出正在回复、读回答案。`–` 是当时看不到，正常：没在回复就没有停止按钮，框里没字常常没有发送按钮。

## 不能碰的

- 只在**新建的对话**里发测试消息。不往用户已有的对话里发，不删、不归档、不改名。
- 不点「允许、同意、运行、付款、登录」这类按钮。软件没登录、弹着窗口挡住时，告诉用户去处理。
- 真人聊天软件（微信、飞书、钉钉……）不接。
- 控件树里有用户的对话内容，不要贴到网上，也不要写进代码仓库。`submit` 会自己去掉内容。
- 不跑 `screencapture`：Mac 的显示器熄着时会让整台电脑重启。看窗口用下面的 `tree`。
- 不改用户装好的 Daily Pilot 文件夹：改了自动更新就停了。修正由 `fix` 写进 `~/.daily-pilot/hub/agents/`。

## 怎么做

1. **看现状**：`daily-pilot pc hub apps` 列出开着的软件和短名；`daily-pilot pc hub check <短名>` 说每一部分认成了什么。软件要开着，窗口可以在别的窗口后面。没自动出现的软件：`pc hub apps --show "<软件名>"`。
2. **找到真正的控件**：`daily-pilot pc hub tree <短名> --part box`（输入框一带）、`--part list`（对话列表）、`--part messages`（消息区），或 `--find '发送|send'`。每行是：种类、名字、类名、id、位置大小；已经认出来的后面带 `←`。
   - 框里没字时，很多软件的发送按钮不出现或没有名字；正在回复时才有停止按钮。要看清它们，先在新建的对话里打几个字或发一句。
3. **写修正**：`daily-pilot pc hub fix <短名> --part <部分> --class '...'`。写完它会马上再看一遍，把新结果打印出来。末尾说「这条规则在现在的界面上没找到东西」，就是没写中。
4. **核对**：`daily-pilot pc hub check <短名> --send`。不对就换一条规则，或 `--part <部分> --clear` 去掉重来。

### 能写的部分

| 部分 | 是什么 |
|---|---|
| `composer` | 打字的框 |
| `send` / `stop` | 发送、停止 |
| `new` | 新建对话 |
| `conversation` | 列表里的每一条对话（要一次匹配到全部） |
| `transcript` | 装着全部消息的那个框 |
| `user` / `assistant` | 我说的、它说的（匹配消息本身或外面任意一层） |
| `ignore` | 消息区里不算消息的东西 |
| `model` | 选模型的按钮 |

### 规则怎么写

`--name --class --id --hint --under` 都是正则表达式，不分大小写，写了几个就要同时满足；`--under` 对外面任意一层都有效；`--kind` 限定种类（button、link、input、group、text……，可以 `button|link`）；`--nth 0` 取第一个，`-1` 取最后一个。

- 先用名字，再用类名、id，最后才用第几个。类名里像 `css-1x2y3z`、`_a8f3` 这种随机的一段，更新一次就变，不要用。
- 按钮只是叫法没见过时，加一个词更好：`fix <短名> --word send=发射`。类有 `send stop new search nav approve deny copy edit voice attach running unread composer` 等。
- 每次发送都要多试一下才成功时，`--send-by return`（或 `button`、`mod+return`、`click`）指定先用哪种。

## 常见情况

| 看到的 | 多半是 | 怎么办 |
|---|---|---|
| 没认出输入框 | 当成了搜索框，或框没有名字、类名特别 | `--part composer` 用类名或 `--hint` |
| 发得出去，看不出在回复 | 停止按钮没名字 | 发一句，趁它在回复时 `tree --part box`，写 `--part stop` |
| 列表里混进了「设置、搜索」 | 和对话长得一样 | `--part conversation --under '<装对话的那层的类名>'` |
| 分不清谁说的 | 没有标记也没有左右之分 | 看每条消息外层的类名，写 `user` 和 `assistant` |
| 正文里混进按钮、时间、「已思考 5 秒」 | | `--part ignore` |
| `check` 说不开放界面内容 | 软件自己的限制 | 改不了，告诉用户只能用「看桌面」 |
| 说没有「辅助功能」权限，或 `apps` 一个都没有 | 不是认错，是权限或编译工具 | 看 `computer-remote.md` 的「不对劲时」 |
| 说软件还没登录、弹着窗口 | 如字面 | 请用户在电脑上处理，不用写修正 |
| 刚更新过就不对 | 类名变了 | `--clear` 那一项，看通用规则行不行，再重写 |

规则写对了但结果还是错（比如读出来的消息少一半、顺序乱），才是通用规则的问题：代码在 `daily_pilot/hub/uimap.py`。另外克隆一份仓库来改，改之前先跑 `python -m pytest -q tests/test_agent_samples.py tests/test_any_app.py`，改完全部样本仍要通过。

## 交给大家用

修好以后问用户一次：「愿不愿意把这条修正交给 Daily Pilot 项目？只有按钮的名字、类名和位置，对话里的字全部换掉了。」

- 愿意：`daily-pilot pc hub submit <短名> --yes`。它换掉对话里的字，核对没有漏网的、换完还认得出，再用 `gh` 开一个 PR（测试在 PR 上自动跑）。以后修好会自动提交，不用再问。
- 不愿意：`daily-pilot pc hub submit --never`。
- 想先看会交什么：`daily-pilot pc hub submit <短名> --dry`，只存在本机。

返回的 `sent` 是假就看 `why`，多半是没登录 GitHub：东西先存在本机，登录后再跑一次。最后用一两句话告诉用户：修好了什么、手机上现在能不能用。

## 遇到这里没写的

按目标判断：手机上能看、能发、能停、能新建，而且不发错对话。命令报错先读它给的提示；路径、权限、系统版本、软件版本不一样时自己查清再调整，做到 `check --send` 通过为止。这台电脑特有的情况记进 `~/.daily-pilot/local-notes.md`；这份说明不对或缺了什么，问过用户再提到 https://github.com/jessepwj/daily-pilot/issues ，或另外克隆一份改好提 PR，不带用户的内容。
