# 连环画样式（theme）怎么写

每天整理完，Daily Pilot 会把当天的内容画成一篇连环画。**内容**来自整理结果（JSON），**画面**来自预先画好的画面包（`daily_pilot/story/packs/`），**版式**就是这里说的样式。同一天的内容会用每一套样式各渲染一份，页面顶部可以一键切换。

样式是纯 HTML + CSS，不需要改 Python，也不需要生图。

画册入口里的[跨天回看](recall.md)有单独的共享模板，支持按原句查找、主题复盘和摘录。改某一套单日样式时可以保留它。

## 一套样式有哪些文件

```
daily_pilot/story/themes/<id>/
  theme.json     必需：名字、说明、给谁看、适合什么样的一天
  page.html      必需：整页模板
  style.css      必需：样式，会被整段塞进 {{{css}}}
  script.js      可选：会被整段塞进 {{{js}}}，页面里自己写 <script>{{{js}}}</script>
```

用户自己加的样式放 `~/.daily-pilot/story_themes/<id>/`，同名时优先于内置的，升级不会被覆盖。

`theme.json`：

```json
{
  "id": "comic",
  "name": "漫画分格",
  "description": "一句话说清长什么样（给人看）。",
  "suits": "一句话说清适合什么样的一天（给整理的 AI 选样式用）。",
  "audience": "simple",
  "taste": "cute",
  "pack": "",
  "reveal": "",
  "order": 10
}
```

- `audience`：`simple`（给普通人看，默认）或 `pro`（信息更全、给想看细节的人）。
- `taste`：这套样式属于哪种口味，`cute`（可爱手绘）、`clean`（简洁成熟）、`scifi`（科幻炫酷）、`pixel`（像素小镇）。用户的口味（`story.taste`）定了以后，每天只在这一类里自动挑。
- `pack`：可选。这套样式想用自己的画面包时写画面包的 id（科幻样式写的是 `holo`，画面是全息影像而不是卡通猫）。那个画面包里没有的图，会自动借用用户当前的画面包，不会留空。
- `reveal`：可选。不想自己写脚本、又想让页面活一点时，写一串 CSS 选择器（比如 `"article.scene, section.highlight"`）：这些块滚到的时候会淡入、轻轻上浮，同时进屏的几块一块接一块出来。只在动效全开时生效，安静档和静止档照常直接显示。内置的 `journal` `picturebook` `minimal` `newspaper` `film` 用的就是它。
- `plays_itself`：可选。这套样式自己就会把一天「播」一遍（像素小镇是这样）时写 `true`，页面左下角就不再另加「放映」按钮。
- `order`：切换条里的排序，小的在前。

内置的十三套：可爱 `comic` `picturebook` `journal` `kawaii`；清爽 `minimal` `newspaper` `film` `tech`（专业版）；科幻 `jarvis` `neural` `aurora` `starmap`；像素 `pixel`（像素小镇，见下面一节）。

## 模板语法（Mustache 的一个小子集）

| 写法 | 含义 |
|---|---|
| `{{name}}` | 输出并做 HTML 转义。支持 `a.b` |
| `{{{name}}}` | 原样输出（图片地址、CSS、JS 用这个） |
| `{{#name}}…{{/name}}` | 值是列表就逐项重复；是真值就渲染一次；空、假就跳过 |
| `{{^name}}…{{/name}}` | 值为空、假时才渲染 |
| `{{.}}` | 列表项本身（字符串列表时用） |
| `{{! 注释 }}` | 不输出 |

找不到的名字输出空串。块里找不到会往外层找。

## 可以用的数据

**当天**

| 名字 | 说明 | 例子 |
|---|---|---|
| `date` `date_cn` `year` `month_cn` `month_num` `day_num` `weekday` | 日期的各种写法 | `2026-12-04` `12月4日` `2026` `12月` `12` `04` `星期五` |
| `title` | 这一天的标题（像一集动画的名字） | 差的那 3200 块，找到了 |
| `mood` | 一个词的心情，可能为空 | 踏实 |
| `summary` | 一段话的概览，可能为空 | |
| `highlight` | 今日高光，一句话，可能为空 | |
| `closing` | 结尾的一句话，一定有 | |
| `title_html` | 标题的安全 HTML 版：数字和它的单位包在一起不会被拆成两行（「3200 块」）。用三个花括号输出：`{{{title_html}}}` | |
| `closing_html` `highlight_html` | 结尾和高光的安全 HTML 版：短分句不拆行，居中排版时会在逗号、冒号处换行。同样用三个花括号 | |
| `issue_no` `total_days` | 这是画册里的第几篇、一共几篇 | `3` `3` |
| `first_time` `last_time` | 当天第一格和最后一格的时间，可能为空 | `08:10` `21:50` |
| `time_span` | 第一格和最后一格的时间不一样时为真。写「从几点到几点」之前先用它包一下，只有一件事的日子才不会写成「从 15:00 到 15:00」 | |
| `quiet_day` | 这一天几乎没有记录时为真 | |

**每一格 `panels`**（4 到 8 格最常见，最多 12 格）

| 名字 | 说明 |
|---|---|
| `n` | 第几格，从 1 开始 |
| `time` `has_time` | 时间 `08:10`，可能为空 |
| `day_pct` | 这个时间在一天 24 小时里的百分比位置（画时间轴用），没有时间时为空 |
| `caption` | 旁白：一两句完整的话，第二人称 |
| `caption_html` `say_html` | 旁白和对白的安全 HTML 版：段尾最后几个字包在一起，不会剩一两个字单独成行。用三个花括号输出 |
| `img_pack` | 这一格的图实际来自哪个画面包。样式自带画面包、个别图是借来的时候，可以按它给借来的图加一层统一的处理 |
| `say` `speaker` | 一句对白和说话的人，可能为空 |
| `img` `thumb` | 大图、小图地址，用 `{{{img}}}` |
| `focus` | 裁成方图时的 `object-position`，如 `50% 45%`，保证主角在画面里 |
| `scene_label` | 画面的中文名，适合做 `alt` |
| `size` | `wide` 或 `half`：开场一格宽，之后两格并排、再一格宽，不会出现落单的半格。不想用可以无视 |
| `is_wide` `is_first` `is_last` | 布尔 |
| `dense` | 这一格的字多（旁白超过约 45 字，或有对白且旁白超过约 30 字） |
| `dense_pair` | 这一格和旁边那格是并排的一对，而且其中至少一格字多。手机上建议让这一对各占一整行，别挤在半格里 |
| `side` | `left` / `right` 交替 |
| `tilt` | `tilt-a` 到 `tilt-d` 循环，想做「贴歪一点」的效果时自己在 CSS 里定义 |

**其它块**

| 名字 | 说明 |
|---|---|
| `todos`（`has_todos` `todo_count`） | 今天新记下的事，加上之前记下、到今天还没做的（最多带 3 件，文字后面带「（12月1日记的，还没做）」）。每项 `text` `n` `note_color`（`note-yellow/pink/teal/green`）`tilt` `carried`（是之前留下来的为真） |
| `done`（`has_done` `done_count`） | 今天做完、被勾掉的事，每项 `text`。没有时整块不要出现 |
| `decisions`（`has_decisions` `decision_count`） | 每项 `text` `n` |
| `people`（`has_people` `people_count`） | 每项 `name` `note` `initial`（一个字）`color`（头像底色） |
| `stats`（`has_stats`） | 每项 `value` `label`，如 `8` `个片段` |
| `timeline`（`has_timeline`） | 当天的详细时间线，每项 `time` `title` `detail` `n`。给信息更全的样式用 |
| `panel_count` | 格数 |

**画面包**

| 名字 | 说明 |
|---|---|
| `protagonist` `pack_name` | 主角名（小航）和画面包名 |
| `avatar_img` | 主角头像小图 |
| `cover_img` | 封面大图（主角开着小飞机） |
| `highlight_img` `todo_img` | 高光、待办用的小图 |
| `goodnight_img` `goodnight_focus` | 结尾的晚安图 |

**导航**

| 名字 | 说明 |
|---|---|
| `themes`（`has_theme_switch`） | 样式切换条，每项 `id` `name` `active` `href` |
| `prev_href` `prev_label` `next_href` `next_label` | 前一篇、后一篇，没有时为空 |
| `album_href` | 画册首页 |
| `detail_href` | 同一天的「详细记录」，也就是信息最全的专业版样式（`tech`）那一页；专业版自己这里为空，所以要用 `{{#detail_href}}…{{/detail_href}}` 包起来 |
| `standalone` | 为真表示这是导出给别人看的单文件：不要出现翻页、画册、切换样式这些链接 |
| `css` `js` | 本样式的 `style.css`、`script.js` 全文 |
| `theme_id` `version` `generated_at` | |

## 必须遵守

1. **不引用任何外部资源**：不用网络字体、CDN、外链图片。页面在断网、微信内置浏览器、安卓 WebView 里都要正常。
2. **手机优先**：先保证 360 到 430 像素宽好看，再顾桌面。不能出现横向滚动。
3. **内容不靠 JS**：关掉 JS 也能读完全部内容。动效、翻页这些增强可以用 JS，但要有不执行时的退路。
4. **字要完整**：不用省略号截断正文，不限制行数。
5. **图片**：一律 `<img src="{{{img}}}" alt="{{scene_label}}" style="object-position:{{focus}}">`，裁切用 `object-fit:cover`。画面包里的图是 3:2 横图，主角在中间。
6. **可为空的块都要包起来**：`mood`、`say`、`highlight`、`todos`、`decisions`、`people`、`summary` 都可能没有。
7. **`standalone` 为真时**隐藏翻页、画册、样式切换、详细记录链接。
8. 中文字体用系统字体栈，例如 `"PingFang SC","HarmonyOS Sans SC","MiSans","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif`。
9. **按屏幕高度定的尺寸**（`64vh`、`height:100vh` 的整屏封面）可以用。出图时会把它们固定下来：长图按 900 像素高的屏幕算，海报按画幅高度算；`min-height:100vh` 在长图里不起作用，内容多高图就多高。只处理样式表和 `style` 属性里的写法，脚本里用 `innerHeight` 算出来的高度不会被处理，别让页面的总高度依赖它。
9. **动效分三档，看 `<html data-motion>`**：渲染时会在页面最前面写好这个属性，样式照它办，不要自己再去判断系统设置。
   - `full`：全部动效（入场、滚动显影、粒子、数字滚动）。
   - `calm`：只留缓慢的环境动效，内容一开始就全部可见，不做滑入、闪烁。用户系统里开了「减少动态效果」时自动是这一档。
   - `off`：完全静止（导出长图用）。页面里已经带了一段把所有动画停掉的规则，样式自己的 JS 也要在这一档直接返回。
   用户可以用 `story.motion` 固定某一档。没有这个属性（很旧的页面）时，退回按 `prefers-reduced-motion` 处理。

## 像素小镇（`pixel` 样式和 `town` 画面包）

像素小镇不是把图片排成格子，而是把一天放到一张小镇地图上重演：用户的像素小人从家出发，一站一站走到当天去过的地方，到了就弹出当时的对话；钟从早走到晚，傍晚以后换成夜景。页面下半部分是同样内容的文字记录，每一站上面有一张那一刻的实景小图（地点、在场的人、几点钟都按当天的内容现画）。

每天的内容怎么落到地图上，全部由程序按规则算（`daily_pilot/story/town.py`），整理时不用为它多写任何东西：

- 每一格的 `scene` 决定去哪儿：有的场景就是某个地方（`park` 在公园）；有的是「专门去一趟」（`shopping` 去超市，文字里写了别的地方就去那儿）；有的是「人在哪儿就在哪儿做」（`phone_call`、`think`）。
- 文字里点了地名的优先（「在咖啡馆聊了一下午」去咖啡馆），讲以后的事的半句不算（「周末去车站接她」不会把人送到车站）。
- 晚上九点以后不会还站在公园里，会回家；「睡前」一定在家。
- 一起出现的人（`who`、文字里提到的家人和同事）会站在旁边；电话、视频、微信里的人不会被画成在场。每个人的长相按名字固定，今天和明天是同一个样子。

用户自己的小人可以改：`daily-pilot setup set story.avatar.style=long story.avatar.glasses=true story.avatar.top=#e9785e`。能改的有 `style`（`short` `long` `bun` `cap` `thin`）、`glasses`、`hair` `skin` `top` `pants` `scarf` `cap`（颜色，`#rrggbb`）。

`town` 画面包比普通画面包多一个 `town/` 目录：

```text
packs/town/
  manifest.json          和普通画面包一样；每个场景的图是用小镇引擎摆拍出来的，给画册、周回顾、海报用
  town/day.png           白天的地图（768×512，一个像素就是一个像素）
  town/night.png         夜里的同一张地图，和白天的逐像素对齐
  town/town.json         地点（站在哪、门在哪）、能走的格子、场景落到哪个地点的规则、文字提示词
  town/pixel.woff2       页面用的像素字体（Fusion Pixel，SIL OFL 1.1，见同目录 OFL.txt）
```

样式模板除了平常那些字段，还拿得到 `has_town`、`town_json`（引擎要的全部数据，放进 `<script type="application/json">`）、`town_font`，以及每一格的 `place_name`。想画一座自己的小镇：换掉两张地图，照着改 `town.json` 里的地点坐标和能走的格子就行，引擎和规则不用动。

## 画册、每周回顾、月回顾、人物页、海报和放映

画册首页（`themes/_album/`）、每周回顾（`themes/_week/`）、月回顾（`themes/_month/`）、人物页（`themes/_people/`）、一屏海报（`themes/_poster/`，360×640，导出时 3 倍成 1080×1920）和放映页（`themes/_play/`）不是样式，各只有一份模板，用 `<html data-skin>` 换四套皮肤：`paper`（可爱）、`clean`（清爽）、`holo`（全息）、`pixel`（像素），跟着用户的口味走。它们跟的是「明确选过的口味或固定的样式」，不跟某一天自动挑中的样式，所以不会今天一个样、明天一个样。

每周回顾每发布一天就重画一次，内容全部由那一周已经画好的日子算出来（七天缩略、高光、来往的人、定下的事、做完和没做完的事），不调用 AI。一周里至少两天有记录才会出。页面开头有一句按规则给的话（「先苦后甜的一周」「事情一件件落地的一周」这类，规则在 `daily_pilot/story/play.py` 的 `week_tag`）。

月回顾（`story/month/<年>-<月>.html`）和人物页（`story/people.html`）也是每发布一天就重画，同样只用已经画好的日子，不调用 AI。两页都先套每周回顾的样式表（`themes/_week/style.css`，颜色、字体、卡片都从它的 CSS 变量来），自己的 `style.css` 只加各自多出来的东西，所以四套皮肤自动跟上。

- 月回顾：一个月里至少三天有记录才出。有一面日历墙（记过的日子是那天第一格的小图，右下角的点是心情，没记的日子留空格）、这个月的高光、几个数字、这个月的几周、来往的人、定下的事、办完的事、还开着的事。开头那句话的规则在 `daily_pilot/story/month.py` 的 `month_tag`。
- 人物页：记录里出现过的每个人一张卡片，分成「这几天」（七天内）、「前些日子」和「好久不见」（超过三十天没在记录里出现、以前来往过不止一次）三组，每组里来往天数多的排前面。卡片上是来往了几天、最近一次是哪天、最近几次那天记下的事、提到这个人的还没办完的事。只出现过一次、又不在最近七天里的人，在页面最后只列名字。规则在 `daily_pilot/story/people.py`。
- 同一个人在每周回顾、月回顾和人物页上是同一个颜色（`people.color_of`，按名字算的）。单日页不一样：那一页按当天几个人的先后顺序上色，保证同一天的人颜色不重。
- 待办里提到谁，用 `people.mentions` 判断：名字后面接着成了更长的称呼、或者是记录里另一个人的名字，就不算（「王总」不算进「王总监」，「小周」不算进「小周末」；「王总经常加班」仍然算）。

放映页（`story/play/<日期>.html` 和 `story/play/<年>-W<周>.html`）把一天或一周做成一叠会自己往下播的卡片，像手机上的「故事」：顶上是分段进度条，点右边下一张、点左边上一张、按住暂停。一天的顺序是封面、每一格（旁白按标点一小句一小句出来）、今日高光、答应的事、数字和人、晚安；一周的是七天拼图、片段总数、每天的心情和那句话、来往最多的人、作息、高光、答应的事、收尾。卡片全部由已经画好的日子算出来，同样不调用 AI。要点：

- 数据放在页面里的 `<script type="application/json" id="play-data">`，由 `play.build_day_deck` / `build_week_deck` 生成；模板只有一个空舞台，卡片由 `script.js` 拼。
- 舞台宽 390，高跟着屏幕在 660 到 920 之间变，再整体缩放铺满：手机上不留黑边，电脑上是居中的一块竖屏。CSS 里用 `--h`（舞台高度，不带单位）做自适应。
- 至少两格的日子才有放映页（安静的一天没什么可放）。每套样式的单日页左下角都有同一个「放映」按钮（导出的单页没有），每周回顾里是「放映这一周」。
- `data-motion="calm"` 时不自己往下播，停在封面等人点「播放」；`off` 时每张直接是最终画面。调试和出图用 `#c=3&still`：直接停在第 4 张的最终画面。

## 怎么预览

```bash
daily-pilot story demo --theme <id> --open        # 一周示例，打开你指定的那套样式
daily-pilot story demo --taste scifi --open       # 整周都用某一种口味：cute / clean / scifi / pixel（打开的是会自己播的「今日放映」，加 --page 直接看长页）
```

它用内置的示例（`daily_pilot/story/demo.json`、`demo_week.json`）渲染全部样式，不会动知识库。画册和每周回顾也在里面，可以一起看。

## 自检清单

- 360、390、430、768、1280 宽度都看过，没有横向滚动、没有文字被盖住或挤出框。
- 只有 1 格、4 格、8 格、12 格的一天都能排好。
- 没有 `mood`、`say`、`highlight`、`todos`、`decisions`、`people` 时不留空壳。
- 很长的标题（20 多个字）、很长的旁白（80 多个字）不会破版。
- 切换条能点到其它样式，`standalone` 导出时不出现导航。
- `data-motion` 三档都看过：`calm` 和 `off` 下内容一开始就全部可见，没有靠动画才显示出来的东西。
- 有 `done`、有 `carried` 的待办、只有一格的日子，都排得好。
- 用 `daily-pilot story export --format png` 导出一次长图，开头和结尾都完整，只有一格的日子底下没有大片空白。
