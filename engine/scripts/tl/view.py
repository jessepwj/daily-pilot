"""view：把「个人一天的时间线 JSON」渲染成静态网页（单文件自包含，不依赖外部资源，file:// 直接打开）。

  render_day(data, prev_day, next_day) -> str   一天的完整 HTML（渲染逻辑在页面 JS 里，数据以 JSON 嵌入）
  render_index(days) -> str                     多日总览（服务端渲染，卡片网格 + 24 格热度条）
  write(data) -> str                            写 <TL_ROOT>/html/<day>.html，刷新相邻两天和 index.html，返回这天的路径
  write_index() -> str                          只重出 index.html（读 events/*.json 现成数据，不重建任何一天）；总览页上方的「最近 7 天」读 理解/_weekly/rolling.json

页面里可用的 URL 片段（方便分享和截图自测）：
  #sel=<事件id>   选中一个事件（详情面板 + 联系连线）
  #core=<序号>    锁定第几张核心事件卡（从 0 起，按时间排）
  #z=24|12|6|3|1  泳道图缩放（一屏显示几小时）
  #h=<0-23>       放大到某一小时
  #open=9,17      展开「一天的经过」里的这几个小时（可多个，逗号隔开）
  #noise=1        显示小事和噪音

缺口（灰色，data["gaps"]，不是没发生事）三种：没有 kind = 没拿到数据（灰色斜纹）；kind=rule = 按规矩不拍（眼镜夜间、在家、手动暂停；虚线浅灰，和设备没拿到分开说）；
kind=part = 这条线有一部分来源没拿到、别的来源有（电脑线的键鼠闲置采样器还没装、某来源读失败；浅斜纹，不算整条泳道缺）。电脑、画面两条泳道的缺口出页面时按电脑线、眼镜交的覆盖说明刷新
（_with_line_gaps，tl/coverage.py line_gaps），事件文件不用重建。

「一天的经过」（页面里 id=s-hours）= 原来的「分小时」+「事件间的联系」合成一节（本人 2026-10-16：分小时、规则连上的、AI 看出的三块分开摆信息量太大，
「详细的可以留，但要处理合并成一个内容我才能处理」）。做法和理由：
  收起时每小时只一行：时刻、在哪（🏠家 / 🏢公司 / 路上 / 地名，一小时里待过几处按先后都写）、几件事、一句话概括；没数据、没动静的连续几小时并成一灰行。
  点开某个小时：先是各泳道件数（小、灰），再按时间列这小时的事件（时刻、泳道、标题；点一下选中，泳道图上出详情）。
  事件间的联系不再单列，挂在事件上（NOTES / XTRA，prepLinks 整理）：
    - 时间靠后的那件事下面一行「↳ 接着 08:18 前面那件事的标题（AI 给的说明）」，点一下跳到并展开前面那件所在的小时、选中它；
      前面那件事下面一个小标记「→ 后面 17:01 有跟进」，点了跳到后面那件。看时间先后，不看 AI 给的 a→b 方向（AI 的方向并不总和时间一致）。
    - 规则连上的：「X 发生在 某地」和小时那行的地点重复，不显示；「路上走了 N 步」并进那趟路的标题后面；「通知后 N 分钟打开了 X」并进那条通知的标题后面；
      其余（同一通电话、微信和当面是同一件事…）和 AI 的一样挂在靠后那件下面。
  泳道图上选中事件时画的连线（实线规则、虚线 AI）和右边详情里的「有联系的事件」不变，数据（payload）也不变，页面待办条目的序号（tl/pageitems.py）不受影响。
  为什么：看日页是要一口气看懂这一天怎么过的，联系是事件的一部分，单独列一长串「X 发生在 公司」反而淹掉有用的；每一条都写完整的话，不截断。

研判（judge，2026-10-19）：事件文件里 shown.todos[i].judge、folded.todos[i].judge、ledger[j].judge（skel/judge.py 算的）有就显示，没有就一点痕迹都没有（页面数据逐字节和以前一样）：
  - 每条待办下面一小块：阶段徽标（已了结 / 本人已回复 绿灰，还剩 琥珀，等对方 靛蓝，该关 灰）、结论或还剩、建议和理由、verdict 小标签、把握低、「你来定，AI 不会代办」、可展开的「依据」；
    有建议（advice.do）的再加「同意建议」「不同意」两个按钮（和已办 / 不用做了 / 还在等 / 写一句同一行），走 POST /api/tag，账本状态不变（tl/serve.py）。
  - 竖向时间图下面多一块「挂着的事」：事件文件 ledger 里带 judge 的条目（只有这些才嵌进页面，见 _slim_ledger），还剩、等对方的在前，了结、该关的在后，另写去留（keep / remind_on / keep_why / same_as）。
AI 代办（2026-10-20，开关 agent_todo）：事件文件有 agent（数组，可以是空的；skel/agent_todo.py）才有这些，没有这个键的页面一点痕迹都没有：
  - 研判给了 owner 的待办：owner=AI 的不放在各件事下面的待办里，单列一块「AI 替你办」（D.agent 的每一行：做法 + 参数，对外发消息的写清发给谁、发什么，点「同意建议」才发；
    不对外的写 AI 来查 / 起草 / 备什么；办好的结果由状态接口实时补上：徽标「AI 已备好」+ 一句摘要，可展开看全文）；owner=对方 的归「在等别人」。两块都在「挂着的事」上面。
    不对外的 AI 代办没有「同意建议 / 不同意」按钮（不用本人同意）。tl/pageitems.py 照同样的顺序编号。
引用（2026-10-19）：每件事的标题、放出的决定 / 待办 / 问题、折叠的条目、核心事件卡片、挂着的事旁边各有一个小「引」按钮（.rfb），点一下把 〔这件事·待办2：前 16 字…〕 插进右边反馈框的光标处
  （TLFB.addRef，tl/fbkit.py），交反馈时随 body.refs 一起存进 answers.jsonl；file:// 打开（不能交反馈）不画这些按钮。事件委托在 document 的捕获阶段，点「引」不触发它外面那一整行原来的点击（核心事件卡片的锁定）。
"""
import datetime as dt
import html as _html
import json
import os
import re

from .core import TL_ROOT, LANES  # noqa: F401  (LANES 保留给调用方；TL_ROOT 在 write 时现取，方便测试时替换)
from . import core, fbkit, webcfg

import notifier  # noqa: E402（core 已把 scripts/ 放进 sys.path）


def _messages_href():
    """推送通道是 file（缺省）时，网页上放一个「消息」入口（messages.html 由 notifier 重画）；别的通道返回 \"\"。"""
    try:
        return "messages.html" if notifier.kind() == "file" else ""
    except Exception:  # noqa: BLE001
        return ""

_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEK = "一二三四五六日"


# ------------------------------------------------------------------ 小工具
def _day_ok(day):
    return isinstance(day, str) and bool(_DAY_RE.match(day))


def _weekday(day):
    try:
        return "星期" + _WEEK[dt.datetime.strptime(day, "%Y-%m-%d").weekday()]
    except (ValueError, TypeError):
        return ""


def _payload(obj, compact=False):
    """嵌进 <script type=application/json> 的 JSON：转义 < > & 和行分隔符，防止 </script>、<!-- 提前结束或进入奇怪的解析状态。
    compact：紧凑写法（逗号冒号后不加空格；2026-10-17 日页瘦身用。总览页的 payload 只有两千多字节，不用，保持和以前一字不差——skel/test_weekly.py 拿它和改之前的 render_index 逐字对比）。"""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(obj, ensure_ascii=False)
    return (s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
             .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _e(s):
    return _html.escape("" if s is None else str(s), quote=True)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _fmt_min(m):
    m = int(round(m))
    if m < 60:
        return f"{m} 分钟"
    h, r = divmod(m, 60)
    return f"{h} 小时" + (f" {r} 分" if r else "")


# ------------------------------------------------------------------ 共用样式（三套全局皮肤：swiss 瑞士精工主默认 / aurora 液态极光 / pop 波普画报）
_BASE_CSS = r"""
:root,[data-skin="swiss"]{
  --bg:#f5f7fb;--bg2:#eff3f8;--card:#ffffff;--sticky-bg:#ffffff;--sticky-bg2:#f3f4f6;--ink:#142038;--ink2:#465770;--ink3:#5b6a82;
  --line:#dde5f0;--line2:#bfccdd;--accent:#214dbf;--accent-ink:#ffffff;--accent-soft:rgba(29,78,216,.08);
  --highlight:#ea580c;--highlight-soft:rgba(234,88,12,.10);
  --ok:#15803d;--ok-soft:rgba(21,128,61,.10);--warn:#c2410c;--warn-soft:rgba(234,88,12,.10);--bad:#dc2626;--bad-soft:rgba(220,38,38,.10);
  --shadow:0 3px 12px rgba(21,43,77,.035);--shadow-lg:0 12px 30px -16px rgba(15,17,21,.16);
  --r:16px;--cbw:1px;--hero-bg:#152b4d;--hero-ink:#fff;--hero-sub:#c5d7ee;
  --page-fx:none;color-scheme:light;
}
[data-skin="aurora"]{
  --bg:#0f0b21;--bg2:rgba(255,255,255,.07);--card:rgba(255,255,255,.09);--sticky-bg:#16112e;--sticky-bg2:#1e173d;--ink:#ffffff;--ink2:rgba(235,241,255,.76);--ink3:#cdd6f1;
  --line:rgba(255,255,255,.15);--line2:rgba(255,255,255,.24);--accent:#ff7eb6;--accent-ink:#1a0816;--accent-soft:rgba(255,126,182,.20);
  --highlight:#64e8ff;--highlight-soft:rgba(100,232,255,.18);
  --ok:#5ef2b6;--ok-soft:rgba(94,242,182,.16);--warn:#ffd166;--warn-soft:rgba(255,209,102,.16);--bad:#ff758f;--bad-soft:rgba(255,117,143,.18);
  --shadow:0 1px 0 rgba(255,255,255,.20) inset,0 16px 38px -18px rgba(8,4,26,.78);--shadow-lg:0 1px 0 rgba(255,255,255,.24) inset,0 24px 52px -18px rgba(8,4,26,.9);
  --r:22px;--cbw:1px;--hero-bg:linear-gradient(135deg,rgba(255,126,182,.24),rgba(100,232,255,.16));--hero-ink:#ffffff;--hero-sub:rgba(235,241,255,.78);
  --page-fx:radial-gradient(110% 42% at 15% -4%,rgba(255,107,157,.42),transparent 58%),radial-gradient(90% 40% at 92% 6%,rgba(86,204,242,.38),transparent 56%),radial-gradient(85% 38% at 50% 44%,rgba(139,92,246,.24),transparent 62%),linear-gradient(180deg,#160f33 0%,#0d0b1e 48%,#090814 100%);
  color-scheme:dark;
}
[data-skin="pop"]{
  --bg:#faf7f0;--bg2:#f0ece1;--card:#ffffff;--sticky-bg:#ffffff;--sticky-bg2:#f0ece1;--ink:#111111;--ink2:#4a4a4a;--ink3:#595959;
  --line:#141414;--line2:#141414;--accent:#2447f9;--accent-ink:#ffffff;--accent-soft:rgba(36,71,249,.11);
  --highlight:#ff4d29;--highlight-soft:rgba(255,77,41,.13);
  --ok:#00a86b;--ok-soft:rgba(0,168,107,.13);--warn:#d95d00;--warn-soft:rgba(255,152,0,.15);--bad:#e11d48;--bad-soft:rgba(225,29,72,.12);
  --shadow:0 4px 0 #141414;--shadow-lg:0 6px 0 #141414;
  --r:20px;--cbw:2px;--hero-bg:#e5ff52;--hero-ink:#111111;--hero-sub:#383838;
  --page-fx:none;color-scheme:light;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;overflow-x:clip}
body{margin:0;background-color:var(--bg);background-image:var(--page-fx);background-attachment:scroll;color:var(--ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"SF Pro Display","PingFang SC","HarmonyOS Sans SC","MiSans","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased;overflow-x:clip;min-height:100vh}
a{color:inherit;text-decoration:none}
button{font:inherit;color:inherit}
.wrap{max-width:1180px;margin:0 auto;padding:18px 22px 84px;min-width:0}
.card{background:var(--card);border-radius:var(--r);box-shadow:var(--shadow);border:var(--cbw) solid var(--line);min-width:0}
[data-skin="aurora"] .card{backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}
.muted{color:var(--ink3)}
.tag{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:999px;background:var(--bg2);border:1px solid var(--line);font-size:12px;color:var(--ink2);white-space:nowrap}
.tag i{width:6px;height:6px;border-radius:50%;background:var(--c,var(--ink3));flex:0 0 auto}
.tag b{color:var(--ink);font-weight:700;font-variant-numeric:tabular-nums}
.tags{display:flex;flex-wrap:wrap;gap:6px}
.navbtn{display:inline-flex;align-items:center;gap:4px;min-height:36px;padding:6px 12px;border-radius:999px;background:var(--card);border:1px solid var(--line);font-size:12.5px;font-weight:600;color:var(--ink2);transition:border-color .15s,color .15s}
a.navbtn:hover{border-color:var(--accent);color:var(--accent)}
.navbtn.off{opacity:.38}
/* 三皮肤切换胶囊 */
.sksw{display:inline-flex;align-items:center;gap:2px;padding:2px;border-radius:999px;background:var(--bg2);border:1px solid var(--line);margin-left:auto}
.sksw button{border:0;background:transparent;color:var(--ink3);font-size:12px;font-weight:700;min-height:32px;padding:4px 10px;border-radius:999px;cursor:pointer;line-height:1.3;white-space:nowrap}
.sksw button.on{background:var(--accent);color:var(--accent-ink)}
[data-skin="pop"] .sksw{background:#141414;border-color:#141414}
[data-skin="pop"] .sksw button{color:rgba(255,255,255,.72)}
[data-skin="pop"] .sksw button.on{background:#e5ff52;color:#111111}
[data-skin="swiss"] .dtb,[data-skin="swiss"] .vp .vtag.tdo .tg{color:#a23f10}
[data-skin="pop"] .dtb,[data-skin="pop"] .vp .vtag.tdo .tg{color:#952910}
body.in-app .top-nav a[href="index.html"]{display:none}
:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
@media(pointer:coarse){.sksw button,.navbtn{min-height:40px}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto!important}*,*::after,*::before{animation:none!important;transition:none!important}}
@media(max-width:640px){.wrap{padding:12px 14px 108px}}
"""

_DAY_CSS = r"""
.top{margin-bottom:10px}
.top-nav{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.date{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:6px 0 16px}
.date #s-fb{margin-left:auto;max-width:100%}
.date #s-fb .fb-off{margin:0}
.date .d{font-size:36px;line-height:1.1;font-weight:900;letter-spacing:-.6px;font-variant-numeric:tabular-nums}
.date .wk{font-size:16px;color:var(--ink2);font-weight:700}
.date .yr{font-size:13px;color:var(--ink3)}
/* 今日脉搏卡：一句主线 + 24h 节律点阵 + 紧凑指标 */
.pulse-card{padding:21px 24px 17px;margin-bottom:14px;background:var(--hero-bg);color:var(--hero-ink);--tone:#7ce7d5;--rim:rgba(235,244,255,.21);--glaze:rgba(255,255,255,.08)}
[data-skin="pop"] .pulse-card{--tone:#111;--rim:rgba(17,17,17,.26);--glaze:rgba(255,255,255,.45)}
.pulse-kicker{font-size:12.5px;font-weight:700;letter-spacing:.04em;color:var(--hero-sub)}
.pulse-hl{margin:5px 0 10px;font-size:25px;font-weight:800;line-height:1.42;letter-spacing:-.02em;overflow-wrap:anywhere;text-wrap:balance}
.pulse-links{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}
.pulse-card button{cursor:pointer}
.pulse-card :focus-visible{outline-color:var(--tone)}
.pulse-links button{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:4px 14px;gap:7px;font-weight:650;white-space:nowrap;background:var(--glaze);border:1px solid var(--rim);border-radius:10px}
.pulse-links button b{color:var(--tone);font-variant-numeric:tabular-nums}
.pulse-links button::after{content:'';width:5px;height:5px;border-right:1.5px solid;border-bottom:1.5px solid;transform:rotate(45deg);margin-top:-3px}
.pulse-links button[aria-expanded=true]::after{transform:rotate(225deg);margin-top:3px}
.pulse-links button[aria-expanded=true],.pulse-links button:hover{border-color:var(--tone)}
.pulse-list{max-height:42vh;overflow:auto;overscroll-behavior:contain}
.pulse-list button{display:flex;align-items:baseline;width:100%;text-align:left;gap:10px;padding:10px 4px;border:none;border-top:1px solid var(--rim);background:none;overflow-wrap:anywhere}
.pulse-list button::after{content:"↓";margin-left:auto;color:var(--tone)}
.pulse-list button:hover{background:var(--glaze)}
.pulse-list button:focus-visible{outline-offset:-3px}
.pulse-list time{font-variant-numeric:tabular-nums;color:var(--tone);font-size:13px;flex:none}
.vp[id]{scroll-margin-top:68px}
.vp:target:focus{outline:none}
.vp:target .vbd,.vp .vtag:focus{outline:3px solid var(--accent);outline-offset:3px}
.rhythm{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));height:40px;margin:4px -1px 0}
.rhythm button{display:flex;align-items:flex-end;justify-content:center;padding:0 1px;background:none;border:none}
.rhythm button:hover{background:var(--glaze)}
.rhythm i{width:100%;border-radius:5px;background:var(--hero-sub)}
.rhythm i.on{background:var(--hero-ink)}
.rhythm i.pk{background:var(--tone)}
[data-skin="pop"] .rhythm i.pk{background:#ed4422}
.rhythm-x{display:flex;justify-content:space-between;margin-top:4px;font-size:11px;color:var(--hero-sub);font-variant-numeric:tabular-nums}
.pulse-meta{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:13px;padding-top:12px;border-top:1px solid var(--rim);font-size:13px;color:var(--hero-sub)}
.pulse-meta b{color:var(--hero-ink);font-weight:700;font-variant-numeric:tabular-nums}
/* 紧凑吸顶锚点与前后日快切栏（总高 <=46px，下滑长页不迷路） */
.qnav{position:sticky;top:0;z-index:45;display:flex;gap:8px;align-items:center;justify-content:space-between;height:44px;background:var(--sticky-bg);border-bottom:1px solid var(--line);margin:4px -14px 14px;padding:0 10px;overflow-x:auto;scrollbar-width:none}
.qnav::-webkit-scrollbar{display:none}
.qnav a{flex:0 0 auto;display:inline-flex;align-items:center;min-height:36px;padding:6px 1px;font-size:12.5px;font-weight:700;color:var(--ink3);border-bottom:2px solid transparent;white-space:nowrap}
.qnav a.qn-day{padding:0 7px;border:1px solid var(--line);border-radius:999px;min-height:28px;font-size:11.5px;color:var(--ink2);border-bottom:1px solid var(--line)}
.qnav a.is-on,.qnav a:hover{color:var(--ink);border-bottom-color:var(--accent)}
.qnav a.qn-day:hover{border-color:var(--accent);color:var(--accent)}
.bot-pager{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:26px 0 8px;padding-top:16px;border-top:1px solid var(--line)}
.bot-pager a{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:0 14px;border-radius:999px;background:var(--card);border:1px solid var(--line);font-size:13px;font-weight:700;color:var(--ink)}
.bot-pager a.mid{background:var(--accent);color:var(--accent-ink);border-color:transparent}
.btt{position:fixed;right:14px;bottom:calc(70px + env(safe-area-inset-bottom,0px));z-index:70;width:40px;height:40px;border-radius:999px;border:1px solid var(--line);background:var(--sticky-bg);color:var(--ink);font-size:16px;font-weight:800;box-shadow:var(--shadow-lg);cursor:pointer;display:none;align-items:center;justify-content:center}
.btt.show{display:inline-flex}
.lg-fold{padding:0 14px 8px}
.lg-fold>summary{display:inline-flex;align-items:center;gap:4px;min-height:32px;font-size:12px;font-weight:700;color:var(--ink2);cursor:pointer;list-style:none}
.lg-fold>summary::-webkit-details-marker{display:none}
.lg-fold .legend{padding:6px 0 2px}
.tgb-more{display:inline-block}
.tgb-more[open]{flex:1 1 100%}
.tgb-more>summary{display:inline-flex;align-items:center;justify-content:center;min-height:38px;padding:0 12px;border-radius:999px;border:1px solid var(--line);background:var(--bg2);color:var(--ink2);font-size:12.5px;font-weight:600;cursor:pointer;list-style:none}
.tgb-more>summary::-webkit-details-marker{display:none}
.tgb-more-in{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
section[id]{scroll-margin-top:52px}
h2.sec{font-size:15px;margin:26px 0 10px;display:flex;align-items:baseline;gap:8px;font-weight:800;letter-spacing:-.1px;color:var(--ink)}
h2.sec small{font-weight:400;color:var(--ink3);font-size:12px}
.badge{display:inline-block;font-size:11px;padding:1px 8px;border-radius:999px;font-weight:600;vertical-align:1px}
.badge.ai{background:var(--accent-soft);color:var(--accent)}.badge.ru{background:var(--bg2);color:var(--ink2)}
.story{padding:16px 18px}
.story p{margin:0;font-size:15px;line-height:1.85;white-space:pre-line;color:var(--ink)}
.story ul{margin:0;padding-left:18px;font-size:14px;line-height:1.75}
.story .bd{margin-bottom:6px}
.usage{margin-top:14px;display:flex;height:10px;border-radius:999px;overflow:hidden;background:var(--bg2);gap:2px}
.usage i{display:block;height:100%}
.ulg{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:8px;font-size:12px;color:var(--ink2)}
.ulg span{display:inline-flex;align-items:center;gap:5px}
.ulg i{width:8px;height:8px;border-radius:2px;background:var(--c)}
.cores{display:grid;grid-template-columns:repeat(auto-fill,minmax(265px,1fr));gap:12px}
/* 决定、待办（旧格式兜底） */
.dt-wrap{display:grid;grid-template-columns:1fr 1.2fr;gap:14px;margin-top:12px}
@media(max-width:860px){.dt-wrap{grid-template-columns:1fr}}
.dt{padding:14px 16px 12px}
.dt h3{margin:0 0 8px;font-size:14px;font-weight:800;display:flex;align-items:center;gap:8px}
.dt h3 .n{font-size:11.5px;background:var(--accent-soft);color:var(--accent);border-radius:999px;padding:0 8px;font-weight:700}
.dt ul{list-style:none;margin:0;padding:0}
.dt li{padding:8px 0;border-top:1px solid var(--line);line-height:1.55;font-size:13.5px}
.dt li:first-child{border-top:0}
.dt li .tx{font-weight:600}
.dt li .mt{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:3px;font-size:12px;color:var(--ink3)}
.dt li .kd{display:inline-block;font-size:11px;padding:0 7px;border-radius:999px;background:var(--warn-soft);color:var(--warn);font-weight:600;margin-right:6px}
.dt li .kd.wt{background:var(--accent-soft);color:var(--accent)}.dt li .kd.rm{background:var(--bg2);color:var(--ink2)}
.dt li .who{color:var(--accent);font-weight:700}
.dt .none{color:var(--ink3);font-size:13px;padding:6px 0}
.dt .gapnote{margin-top:8px;padding:6px 10px;border-radius:8px;background:var(--bg2);color:var(--ink3);font-size:12px}
.core{position:relative;padding:14px 16px;cursor:pointer;transition:transform .15s,border-color .15s;overflow:hidden}
.core::before{content:"";position:absolute;left:0;top:12px;bottom:12px;width:3px;border-radius:0 3px 3px 0;background:var(--ic,var(--ink3))}
.core.i3{--ic:var(--highlight)}.core.i2{--ic:var(--accent)}.core.i1{--ic:var(--ink3)}
.core:hover,.core.on{transform:translateY(-2px);border-color:var(--accent)}
.c-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.c-time{font-size:12px;font-weight:700;color:var(--ink2);font-variant-numeric:tabular-nums;background:var(--bg2);border-radius:6px;padding:1px 8px}
.c-imp{font-size:11.5px;letter-spacing:1px;color:var(--ic)}
.core h3{margin:8px 0 4px;font-size:15.5px;line-height:1.38;font-weight:800}
.core p{margin:0 0 8px;color:var(--ink2);font-size:13px;line-height:1.6}
.c-tags{display:flex;flex-wrap:wrap;gap:5px}
.chip{display:inline-flex;align-items:center;gap:5px;max-width:100%;padding:2px 8px 2px 6px;border-radius:999px;border:1px solid var(--line);background:var(--bg2);font-size:11.5px;cursor:pointer;color:var(--ink);line-height:1.5}
.chip i{width:7px;height:7px;border-radius:50%;background:var(--c,var(--ink3));flex:0 0 auto}
.chip .ct{min-width:0;word-break:break-word}
.chip time{color:var(--ink3);font-size:11px;font-variant-numeric:tabular-nums}
.chip:hover{border-color:var(--accent)}
.chip.me{border-color:var(--c,var(--accent));font-weight:700}
.chip.more{--c:var(--ink3);cursor:default}
/* 泳道图 */
.chart-card{padding-top:12px;scroll-margin-top:10px;overflow:hidden}
.tb{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:0 14px 8px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;overflow:hidden;background:var(--bg2)}
.seg button{border:0;background:transparent;padding:4px 10px;cursor:pointer;color:var(--ink2);border-right:1px solid var(--line);font-size:12px;font-weight:600}
.seg button:last-child{border-right:0}
.seg button.on{background:var(--accent);color:var(--accent-ink)}
.sw{display:inline-flex;align-items:center;gap:7px;cursor:pointer;font-size:12.5px;color:var(--ink2);user-select:none}
.sw input{position:absolute;opacity:0;pointer-events:none}
.sw .kn{width:32px;height:18px;border-radius:999px;background:var(--line2);position:relative;transition:background .15s;flex:0 0 auto}
.sw .kn::after{content:"";position:absolute;left:2px;top:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:left .15s;box-shadow:0 1px 2px rgba(0,0,0,.22)}
.sw input:checked+.kn{background:var(--accent)}.sw input:checked+.kn::after{left:16px}
.sw em{font-style:normal;color:var(--ink3);font-size:11.5px}
.fbar{font-size:12.5px;color:var(--ink3);margin-left:auto;display:flex;align-items:center;gap:8px;min-width:0}
.fbar .fl{flex:0 0 auto;white-space:nowrap}
.fbar b{color:var(--ink);min-width:0;flex:0 1 auto}
.fbar button{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:2px 9px;cursor:pointer;font-size:11.5px;color:var(--ink2);flex:0 0 auto;white-space:nowrap}
.legend{display:flex;flex-wrap:wrap;gap:4px 12px;padding:0 14px 10px;font-size:11.5px;color:var(--ink2)}
.lg{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.lg i{width:12px;height:8px;border-radius:3px;background:var(--c);flex:0 0 auto}
.lg i.mv{background:repeating-linear-gradient(135deg,#2f6fdd 0 4px,#9bb9ee 4px 8px)}
.lg i.me{background:#087a84;position:relative;overflow:hidden}.lg i.me::after{content:"";position:absolute;left:0;right:0;bottom:0;height:3px;background:rgba(0,0,0,.35)}
.lg i.gold{background:var(--card);box-shadow:0 0 0 2px var(--card),0 0 0 3.5px #f5a524;width:9px;border-radius:50%;height:9px;margin:0 2px}
.lg i.ln{height:0;border-top:2px solid var(--ink2);border-radius:0;background:none;width:18px}
.lg i.ln.ai{border-top:2px dashed #7c3aed}
.cwrap{overflow-x:auto;overflow-y:hidden;position:relative;border-top:1px solid var(--line);-webkit-overflow-scrolling:touch;background:var(--card)}
.chart{position:relative;z-index:0}
.axis{display:flex;height:28px;position:relative;border-bottom:1px solid var(--line);background:var(--sticky-bg2)}
.axis-l{position:sticky;left:0;z-index:8;flex:0 0 var(--lw);background:var(--sticky-bg2);border-right:1px solid var(--line);font-size:11px;color:var(--ink3);padding:6px 0 0 10px}
.axis-t{position:relative;flex:0 0 auto;height:28px;overflow:hidden}
.tk{position:absolute;top:0;height:100%;border-left:1px solid var(--line);padding:6px 0 0 4px;font-size:10.5px;color:var(--ink3);font-variant-numeric:tabular-nums;white-space:nowrap}
.axis .tk.hr{position:absolute;display:block;top:0;height:100%;border-bottom:0;padding:6px 0 0 4px;border-left:1px solid var(--line2);color:var(--ink2);font-weight:600}
.lane{display:flex;position:relative;border-bottom:1px solid var(--line)}
.lane-l{position:sticky;left:0;z-index:7;flex:0 0 var(--lw);background:var(--sticky-bg);border-right:1px solid var(--line);padding:6px 6px 6px 11px;display:flex;flex-direction:column;justify-content:center;gap:0;min-width:0}
.lane-l::before{content:"";position:absolute;left:0;top:7px;bottom:7px;width:3px;border-radius:0 3px 3px 0;background:var(--c)}
.lane-l b{font-size:12.5px;line-height:1.3;color:var(--c);white-space:nowrap}
.lane-l small{font-size:10.5px;color:var(--ink3);line-height:1.3;white-space:nowrap}
.lane.gapfull .lane-l small{color:var(--ink2);font-weight:600}
.track{position:relative;flex:0 0 auto;overflow:hidden;background-color:transparent}
.lane:nth-child(odd) .track{background-color:var(--bg2);opacity:.92}
.lane.blank .track{background-image:none!important;background-color:var(--bg2);overflow:visible;display:flex;align-items:center}
.lane.pending .track::before{content:"";position:absolute;left:0;right:0;top:50%;border-top:1.5px dashed var(--line2)}
.lnote{position:sticky;left:calc(var(--lw) + 12px);display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;width:max-content;max-width:min(640px,calc(100vw - var(--lw) - 70px));line-height:1.35;font-size:11.5px;color:var(--ink3);padding:2px 8px;margin-left:10px;z-index:2;overflow:hidden;background:var(--card);border-radius:6px}
.lane.gapfull .lnote{color:var(--ink2)}
.lane.pending .lnote{line-height:22px;padding:0 10px;background:var(--card);border:1px dashed var(--line2);border-radius:6px;color:var(--ink2)}
.ev{position:absolute;height:22px;border-radius:6px;background:var(--c);color:#fff;font-size:11px;line-height:22px;padding:0 6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer;z-index:2;transition:opacity .15s,box-shadow .15s}
.ev:hover{filter:brightness(1.1);z-index:4}
.ev.i0{opacity:.55}.ev.i2{box-shadow:inset 0 0 0 1.5px rgba(0,0,0,.28)}.ev.i3{box-shadow:0 0 0 2px var(--card),0 0 0 3.5px #f5a524;font-weight:700}
.ev.forced{outline:1.5px dashed var(--ink3);outline-offset:1px}
.ev.k-screen{background:color-mix(in srgb,var(--c) 24%,var(--card));color:var(--ink)}
.ev.k-ambient{background:repeating-linear-gradient(90deg,color-mix(in srgb,var(--c) 40%,var(--card)) 0 3px,color-mix(in srgb,var(--c) 15%,var(--card)) 3px 6px);color:var(--ink)}
.ev.k-move{background:repeating-linear-gradient(135deg,var(--c) 0 7px,color-mix(in srgb,var(--c) 76%,#fff) 7px 14px);text-shadow:0 0 3px rgba(0,0,0,.45);padding-right:16px}
.ev.k-move::after{content:"";position:absolute;right:3px;top:5px;border-left:8px solid #fff;border-top:6px solid transparent;border-bottom:6px solid transparent}
.ev.hasme{background-image:linear-gradient(90deg,rgba(0,0,0,.38) var(--me),transparent var(--me));background-size:100% 4px;background-repeat:no-repeat;background-position:0 100%}
.ev.pt{background:none;box-shadow:none;color:var(--ink2);display:flex;align-items:center;gap:4px;padding:0;overflow:visible;font-weight:400}
.ev.pt .dot{flex:0 0 11px;width:11px;height:11px;border-radius:50%;background:var(--c);box-shadow:0 0 0 2px var(--card)}
.ev.pt.i3 .dot{box-shadow:0 0 0 2px var(--card),0 0 0 4px #f5a524}
.ev.pt.sel .dot{box-shadow:0 0 0 2px var(--card),0 0 0 4px var(--c)}
.ev.pt .lb{font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;line-height:20px}
.ev.pt:hover .lb{color:var(--ink)}
.ev.pt.forced{outline:none}.ev.pt.forced .dot{outline:1.5px dashed var(--ink3);outline-offset:2px}
.ev.sel:not(.pt){box-shadow:0 0 0 2px var(--card),0 0 0 4px var(--c);z-index:5}
.chart.focus .ev{opacity:.14}.chart.focus .ev.on{opacity:1;z-index:4}.chart.focus .ev.sel{z-index:5}
.band{position:absolute;z-index:1;background:var(--accent-soft);border-left:2px solid var(--accent);border-right:2px solid var(--accent);pointer-events:none;display:none}
.band span{position:sticky;display:inline-block;margin:4px 0 0 4px;font-size:11px;font-weight:700;color:var(--accent);background:var(--card);padding:0 6px;border-radius:5px;white-space:nowrap}
.hfocus{position:absolute;z-index:1;background:var(--highlight-soft);border-left:1.5px dashed var(--highlight);border-right:1.5px dashed var(--highlight);pointer-events:none}
.afterend{position:absolute;z-index:1;pointer-events:none;background:repeating-linear-gradient(135deg,rgba(150,158,176,.10) 0 6px,rgba(150,158,176,.04) 6px 12px);border-left:1.5px dashed var(--line2)}
.afterend span{position:absolute;left:6px;top:4px;font-size:11px;color:var(--ink3);background:var(--card);padding:0 6px;border-radius:5px;white-space:nowrap}
.lsvg{position:absolute;left:0;top:0;z-index:6;pointer-events:none;overflow:visible}
.lsvg .halo{fill:none;stroke:var(--card);stroke-width:5;stroke-linecap:round;opacity:.9}
.lsvg .lk{fill:none;stroke-width:2;stroke-linecap:round}
.lsvg .lk.ru{stroke:var(--ink2)}.lsvg .lk.ai{stroke:#8b5cf6;stroke-dasharray:6 4}
.lsvg .lb rect{fill:var(--card);stroke-width:1.2}.lsvg .lb.ru rect{stroke:var(--ink2)}.lsvg .lb.ai rect{stroke:#8b5cf6}
.lsvg .lb text{font-size:10.5px;font-weight:700;text-anchor:middle;dominant-baseline:central}
.lsvg .lb.ru text{fill:var(--ink)}.lsvg .lb.ai text{fill:#8b5cf6}
.tip{position:fixed;z-index:60;max-width:320px;background:#111318;color:#fff;border-radius:10px;padding:9px 12px;font-size:12px;line-height:1.55;pointer-events:none;box-shadow:0 12px 30px rgba(0,0,0,.38)}
.tip b{font-size:13px}.tip .uq{color:#cbd5e1}.tip .t2{color:#94a3b8;margin-top:2px}.tip .t3{color:#e2e8f0;margin-top:4px;white-space:pre-wrap;word-break:break-word}
.detail{border-top:1px solid var(--line);padding:14px 16px 16px;display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:18px;min-height:84px}
.detail .hint{grid-column:1/-1;color:var(--ink3);font-size:13px;align-self:center}
.d-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:6px}
.d-top .chip{cursor:default}
.kind{font-size:12px;color:var(--ink3)}
.imp{font-size:11.5px;font-weight:700;padding:1px 8px;border-radius:999px;background:var(--bg2);color:var(--ink2)}
.imp.i3,.imp.i2{background:var(--highlight-soft);color:var(--highlight)}
.detail h3{margin:2px 0 4px;font-size:17px;line-height:1.4;word-break:break-word}
.d-time,.d-place{font-size:13px;color:var(--ink2);font-variant-numeric:tabular-nums}
.d-text{margin-top:8px;padding:10px 12px;background:var(--bg2);border-radius:10px;font-size:13px;line-height:1.7;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto}
.d-thumbs{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.d-thumbs img{height:100px;border-radius:8px;border:1px solid var(--line)}
.d-meta{margin-top:8px;font-size:12px;color:var(--ink3)}.d-meta summary{cursor:pointer}
.d-meta dl{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:6px 0 0}.d-meta dt{color:var(--ink3)}.d-meta dd{margin:0;color:var(--ink2);word-break:break-all}
.d-cores{margin-top:10px;font-size:12px;color:var(--ink2);display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.d-cores button{border:1px solid var(--line);background:var(--highlight-soft);color:var(--highlight);border-radius:999px;padding:2px 10px;cursor:pointer;font-size:12px;font-weight:600}
.d-act{margin-top:10px;display:flex;gap:8px}
.d-act button{border:1px solid var(--line);background:var(--card);border-radius:9px;padding:4px 12px;cursor:pointer;font-size:12px;color:var(--ink2)}
.d-act button:hover{border-color:var(--accent);color:var(--accent)}
.d-r h4{margin:0 0 8px;font-size:13px;color:var(--ink2)}
.lks{display:flex;flex-direction:column;gap:8px}
.lkr{display:flex;align-items:center;flex-wrap:wrap;gap:4px 6px;padding:8px 10px;border-radius:10px;background:var(--bg2);border:1px solid var(--line)}
.lkr .chip{max-width:100%}
.arrow{display:inline-flex;align-items:center;color:var(--ink2);flex:0 0 auto}.lkr.ai .arrow{color:var(--accent)}
.arrow .ln{display:block;width:10px;height:2px;background:currentColor}
.arrow .hd{display:block;border-left:7px solid currentColor;border-top:5px solid transparent;border-bottom:5px solid transparent}
.arrow .rel{font-size:11.5px;font-weight:700;padding:1px 9px;border-radius:999px;border:1px solid currentColor;background:var(--card);white-space:nowrap}
.lkr .why{flex-basis:100%;font-size:12px;color:var(--ink2);padding:2px 2px 0}
.by{display:inline-block;font-size:10.5px;padding:0 6px;border-radius:999px;background:var(--bg2);color:var(--ink3);font-weight:600;margin-left:4px}
.by.ai{background:var(--accent-soft);color:var(--accent)}
/* 一天的经过（分小时） */
.hours{overflow:hidden}
.hr{position:relative;display:grid;grid-template-columns:46px minmax(0,1fr);gap:4px 10px;padding:9px 32px 9px 12px;border-bottom:1px solid var(--line);align-items:start}
.hr:last-child{border-bottom:0}.hr.can:hover{background:var(--bg2)}
.hr .hl{border:0;cursor:pointer;border-radius:8px;padding:2px 0;background:var(--accent-soft);text-align:center;font-variant-numeric:tabular-nums;line-height:1.3;font-size:16px;font-weight:800;color:var(--accent);align-self:start}
.hr .hl:hover{outline:1.5px solid var(--accent)}
.hr .hb{min-width:0}
.hr .l1{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 8px;min-width:0;padding:2px 0}
.hr.can .l1{cursor:pointer}
.hr .pl{font-size:12px;font-weight:600;color:var(--ink2);background:var(--bg2);border-radius:999px;padding:0 8px;white-space:nowrap;line-height:1.7}
.hr .cn{font-size:12px;color:var(--ink3);white-space:nowrap}
.hr .tx{font-size:13.5px;color:var(--ink);line-height:1.55;min-height:20px;overflow-wrap:anywhere}
.hr .l1 .tx{flex:1 1 220px;min-width:0;min-height:0}
.hr .tx.mt{color:var(--ink3)}
.hr .l1 .ms{display:inline-flex;gap:4px;flex-wrap:wrap}
.hr .chev{position:absolute;right:14px;top:16px;width:6px;height:6px;border-right:1.8px solid var(--ink3);border-bottom:1.8px solid var(--ink3);transform:rotate(45deg);transition:transform .15s,top .15s;pointer-events:none}
.hr.open .chev{transform:rotate(-135deg);top:19px}
.hr .hd{margin-top:4px;min-width:0}
.hr .lcs{display:flex;flex-wrap:wrap;gap:2px 10px;font-size:11.5px;color:var(--ink3);margin:0 0 6px;line-height:1.6}
.hr .lcs span{display:inline-flex;align-items:center;gap:4px}
.hr .lcs i{width:6px;height:6px;border-radius:50%;background:var(--c);opacity:.75}
.hr .list{display:flex;flex-direction:column;gap:2px}
.ht{border-radius:8px;min-width:0}
.hit{display:flex;align-items:baseline;gap:7px;padding:3px 6px;border-radius:8px;cursor:pointer;font-size:12.5px;min-width:0}
.hit:hover{background:var(--bg2)}.hit.sel{background:var(--accent-soft);box-shadow:inset 2.5px 0 0 var(--accent)}
.hit.flash{animation:hflash 1.6s ease-out}
@keyframes hflash{0%,35%{background:var(--highlight-soft)}100%{background:transparent}}
.hit.uqi{color:var(--ink3)}
.hit time{flex:0 0 36px;color:var(--ink3);font-variant-numeric:tabular-nums;font-size:11.5px}
.hit .ln{flex:0 0 48px;display:inline-flex;align-items:baseline;gap:4px;font-size:11px;color:var(--ink2);white-space:nowrap}
.hit .ln i{width:6px;height:6px;border-radius:50%;background:var(--c);align-self:center;flex:0 0 auto}
.hit .ti{min-width:0;word-break:break-word}.hit .mg{color:var(--ink3)}.hit .rg{color:var(--ink3);font-size:11px;margin-left:5px;white-space:nowrap}
.rls{margin:0 0 4px 96px;display:flex;flex-direction:column;gap:2px}
.rl{padding:3px 8px;border-radius:7px;border-left:2px solid var(--line2);background:var(--bg2);font-size:12px;line-height:1.55;color:var(--ink2);cursor:pointer;word-break:break-word}
.rl.ai{border-left-color:var(--accent)}.rl:hover{border-left-color:var(--accent)}
.rl .rk{font-weight:700;color:var(--ink);white-space:nowrap}.rl.ai .rk{color:var(--accent)}
.rl time{color:var(--ink3);font-variant-numeric:tabular-nums;margin:0 2px}.rl .rt{color:var(--ink)}.rl .rw{color:var(--ink3)}.rl .by{margin-left:5px}
.rfs{margin:0 0 3px 96px;display:flex;flex-wrap:wrap;gap:3px 6px}
.rf{font-size:11px;color:var(--ink3);padding:1px 8px;border-radius:999px;background:var(--bg2);cursor:pointer;line-height:1.6}
.rf.ai{background:var(--accent-soft);color:var(--accent)}.rf:hover{color:var(--accent)}
.hsec{flex-wrap:wrap;row-gap:4px}.hsec>span{white-space:nowrap}.hsec small{flex:1 1 220px;min-width:0}
.hall{margin-left:auto;border:1px solid var(--line);background:var(--card);border-radius:999px;padding:2px 11px;font-size:11.5px;color:var(--ink2);cursor:pointer;font-weight:600}
.hall:hover{border-color:var(--accent);color:var(--accent)}
.hr.gap{cursor:default;padding:7px 12px;background:var(--bg2);opacity:.75}.hr.gap:hover{background:var(--bg2)}
.hr.gap .hl{font-size:12px;font-weight:600;color:var(--ink3);background:none;cursor:default;padding:0}.hr.gap .tx{font-size:12.5px;color:var(--ink3)}.hr.gap .hl:hover{outline:none}
.empty{padding:24px;color:var(--ink3);font-size:13.5px;text-align:center}
.notes{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
.thought{padding:12px 14px;border-radius:var(--r);background:var(--card);border:1px solid var(--line);font-size:13.5px;line-height:1.7;position:relative}
.thought p{margin:0}
.untimed{display:flex;gap:10px;align-items:baseline;padding:9px 12px;border-radius:var(--r);background:var(--card);border:1px solid var(--line);font-size:13px}
.untimed b{color:var(--ok);flex:0 0 auto}.untimed .k{font-size:11px;background:var(--ok-soft);color:var(--ok);border-radius:999px;padding:0 7px;flex:0 0 auto}
.sub{font-size:12.5px;color:var(--ink2);margin:14px 0 8px;font-weight:700}
.srcs{margin-top:28px;font-size:11.5px;color:var(--ink3)}.srcs summary{cursor:pointer;display:inline-block;padding:2px 0}
.srcs .sl{display:flex;flex-wrap:wrap;gap:6px 12px;margin-top:8px}.srcs .si{display:inline-flex;align-items:center;gap:5px}
.srcs .si i{width:7px;height:7px;border-radius:50%;background:var(--ok)}.srcs .si.bad i{background:var(--bad)}.srcs .si.none i{background:var(--line2)}
.srcs .er{color:var(--bad)}.gen{margin-top:6px}
.gp{position:absolute;top:0;bottom:0;z-index:1;cursor:help;background:repeating-linear-gradient(135deg,rgba(120,130,150,.22) 0 5px,rgba(120,130,150,.08) 5px 10px);border-left:1px solid var(--line2);border-right:1px solid var(--line2)}
.gp.rule{background:rgba(120,130,150,.08);border-left:1px dashed var(--line2);border-right:1px dashed var(--line2)}
.gp.part{background:repeating-linear-gradient(135deg,rgba(120,130,150,.11) 0 4px,rgba(120,130,150,.03) 4px 8px);border:0}
.lane.gapfull .track{background-color:var(--bg2)}
.lg i.gpx{background:repeating-linear-gradient(135deg,rgba(120,130,150,.48) 0 3px,rgba(120,130,150,.18) 3px 6px);border:1px solid var(--line2)}
.lg i.gpr{background:rgba(120,130,150,.14);border:1px dashed var(--line2)}
.lg i.gpp{background:repeating-linear-gradient(135deg,rgba(120,130,150,.28) 0 3px,rgba(120,130,150,.08) 3px 6px)}
.lg i.fut{background:repeating-linear-gradient(135deg,rgba(150,158,176,.35) 0 3px,rgba(150,158,176,.1) 3px 6px)}
.lg i.uqx{background:var(--bg2);outline:1.5px dashed var(--line2);outline-offset:-1.5px}
.uq{display:inline-block;font-size:10px;line-height:14px;padding:0 4px;margin-right:4px;border:1px solid currentColor;border-radius:4px;opacity:.85;font-weight:500;vertical-align:1px;white-space:nowrap}
.ev.unsure{background:var(--bg2)!important;background-image:none!important;color:var(--ink3);outline:1.5px dashed var(--line2);outline-offset:-1.5px;box-shadow:none!important;font-weight:400}
.ev.pt.unsure{background:none!important;outline:none;color:var(--ink3)}.ev.pt.unsure .dot{background:var(--card);border:2px dashed var(--line2);box-shadow:none}
.ev.unsure.sel:not(.pt){box-shadow:0 0 0 2px var(--card),0 0 0 4px var(--ink3)!important}
.chip.unsure{--c:var(--ink3);border-style:dashed;color:var(--ink3)}
.core.unsure{--ic:var(--line2);opacity:.78}.core.unsure h3,.core.unsure .c-time,.core.unsure p{color:var(--ink3)}
.unnamed{margin-top:8px;display:block;font-size:12px;color:var(--ink3);padding:7px 11px;border:1px dashed var(--line2);border-radius:10px;background:var(--card);word-break:break-word}
.note-upd{margin-top:8px;font-size:12px;color:var(--ink3)}
.hr.nodata{background:var(--bg2);opacity:.72}.hr.nodata:hover{background:var(--bg2)}
.hr.nodata .hl{color:var(--ink3);background:none;font-weight:700}.hr.nodata .tx{color:var(--ink3)}.hr.future{opacity:.55}
.hr .txr{display:flex;align-items:flex-start;justify-content:space-between;gap:4px 8px;flex-wrap:wrap}
.hr .txr .tx{flex:1 1 auto;min-width:0}
.hr.gap .ms{margin-left:auto;display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end}
.miss{font-size:11px;line-height:18px;padding:0 7px;border-radius:999px;background:var(--card);color:var(--ink3);border:1px solid var(--line);white-space:nowrap}
.hr.gap .txr{align-items:center}

/* 竖向时间图（彻底去杂乱：无嵌套白卡包整块，仅主要事件有卡片，次要轻量，日常灰字一行） */
.vtc{background:transparent!important;border:0!important;box-shadow:none!important;padding:0!important;backdrop-filter:none!important}
.vt-head{display:none}
.vt{position:relative;padding:4px 0}
.vt::before{content:"";position:absolute;left:59.5px;top:14px;bottom:16px;width:1.5px;background:var(--line)}
.vp{display:flex;align-items:flex-start;padding-bottom:16px;min-width:0}
.vp:last-child{padding-bottom:4px}
.vp .vtm{flex:0 0 46px;text-align:right;font-variant-numeric:tabular-nums;font-size:12.5px;font-weight:700;color:var(--ink2);padding-top:2px;line-height:1.4;font-family:"SF Mono","JetBrains Mono",ui-monospace,Menlo,monospace}
.vp.main .vtm{color:var(--accent);padding-top:14px;font-weight:800}
.vp .vax{flex:0 0 28px;position:relative;align-self:stretch}
.vp .vax i{position:absolute;left:50%;transform:translateX(-50%);border-radius:50%;box-sizing:border-box;background:var(--bg)}
.vp.main .vax i{width:13px;height:13px;top:16px;background:var(--accent);box-shadow:0 0 0 4px var(--accent-soft)}
.vp.minor .vax i{width:9px;height:9px;top:6px;border:2px solid var(--ink3);background:var(--bg)}
.vp.routine .vax i{width:6px;height:6px;top:7px;background:var(--ink3);opacity:.5}
.vp .vbd{flex:1;min-width:0;padding-left:6px}
.vp.main .vbd{background:var(--card);border:var(--cbw) solid var(--line);border-radius:var(--r);box-shadow:var(--shadow);padding:13px 15px}
[data-skin="aurora"] .vp.main .vbd{backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}
.vp .vh{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;min-width:0}
.vp .vh b{font-size:14.5px;line-height:1.4;font-weight:700;color:var(--ink);word-break:break-word;min-width:0;flex:1}
.vp.main .vh b{font-size:17px;font-weight:800}
.vp .vm{font-size:11.5px;color:var(--ink3);margin-top:2px;line-height:1.45;word-break:break-word}
.vp .vr{margin:6px 0 0;font-size:14.5px;color:var(--ink2);line-height:1.6;word-break:break-word}
.vp .vtags{margin-top:10px;display:flex;flex-direction:column;gap:8px;padding-top:10px;border-top:1px solid var(--line)}
.vp.minor .vtags{border-top:0;padding-top:0;margin-top:7px}
.vp .vtag{display:flex;gap:8px;align-items:baseline;font-size:14px;line-height:1.5;padding:7px 10px;border-radius:10px;background:var(--bg2);min-width:0}
.vp .vtag .tg{flex:0 0 auto;font-size:12px;font-weight:700;padding:1px 7px;border-radius:999px;white-space:nowrap}
.vp .vtag .tx{min-width:0;text-wrap:pretty;flex:1;word-break:break-word;font-weight:600;color:var(--ink)}
.vp .vtag .w{color:var(--ink3);margin-left:5px;font-weight:500;font-size:11.5px}
.vp .vtag.dec .tg{background:var(--accent-soft);color:var(--accent)}
.vp .vtag.tdo .tg{background:var(--highlight-soft);color:var(--highlight)}
.vp .vtag.qs{background:var(--bad-soft)}.vp .vtag.qs .tg{background:var(--card);color:var(--bad)}
.vp .vtag .why{display:block;font-size:11.5px;color:var(--ink2);font-weight:400;margin-top:2px}
.vp .vtag .who{color:var(--accent);font-weight:700}
.vp .vmore{margin-top:9px;font-size:12px;color:var(--ink2)}
.vp .vmore>summary{cursor:pointer;display:inline-block;padding:2px 0;color:var(--ink3);list-style:none;font-size:12px;font-weight:600}
.vp .vmore>summary::-webkit-details-marker{display:none}
.vp .vmore[open]>summary{color:var(--accent)}
.vp .vmore .vs{margin:6px 0 0;font-size:13px;color:var(--ink2);line-height:1.65}
.vp .vsteps{list-style:none;margin:6px 0 0;padding:0;font-size:12px;color:var(--ink2)}
.vp .vsteps li{display:flex;gap:8px;padding:2px 0;line-height:1.5}
.vp .vsteps time{flex:0 0 38px;color:var(--ink3);font-variant-numeric:tabular-nums}
.vp .vfold{margin-top:8px;font-size:12px;color:var(--ink2)}
.vp .vfold>summary{cursor:pointer;display:inline-block;padding:2px 10px;border:1px solid var(--line);border-radius:999px;color:var(--ink3);background:var(--bg2);list-style:none}
.vp .vfold>summary::-webkit-details-marker{display:none}
.vp .vfold ul{list-style:none;margin:6px 0 0;padding:0}
.vp .vfold li{padding:6px 0;border-top:1px solid var(--line);line-height:1.5;display:flex;gap:8px;align-items:baseline}
.vp .vfold li .tg{flex:0 0 auto;font-size:10.5px;padding:0 6px;border-radius:999px;background:var(--bg2);color:var(--ink2);white-space:nowrap}
.vp .vfold li em{display:block;font-style:normal;color:var(--ink3);font-size:11.5px}
.vp .vfold li>span:last-child{min-width:0;flex:1 1 auto}
.vp .vc{margin-top:7px;display:flex;flex-wrap:wrap;gap:5px}
.vp.routine{padding-bottom:10px}
.vp.routine .vh{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.vp.routine .vh b{font-size:12.5px;color:var(--ink3);font-weight:500;flex:0 1 auto}
.vp.routine .vh span{font-size:11px;color:var(--ink3);opacity:.75;flex:0 0 auto}
.vp.routine .vtm{font-size:11.5px;color:var(--ink3);font-weight:500}
/* 待办微卡片与操作栏（主行清晰 + 靠右折叠托盘 + 独立输入卡片） */
.tdw{display:block;min-width:0}
.vp .vtags .tdw{border:1px solid var(--line);border-radius:12px;background:var(--card);padding:10px 12px;transition:border-color .15s,opacity .15s}
.vp .vtags .tdw .vtag{background:transparent;padding:0;border-radius:0}
.vp .vtags .tdw.s-done,.vp .vtags .tdw.s-drop,.vp .vtags .tdw.ls-done,.vp .vtags .tdw.ls-drop{opacity:.68}
.tgb{display:flex;flex-direction:column;gap:6px;margin:0}
.tgb:empty{display:none}
.tgb-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding-top:8px;margin-top:8px;border-top:1px solid var(--line)}
.tgb-end{margin-left:auto;display:inline-flex;align-items:center;gap:5px}
.tgb-tray{display:flex;flex-wrap:wrap;align-items:center;gap:5px 6px;padding:6px 8px;border-radius:10px;background:var(--bg2)}
.tgb-sep{width:1px;height:14px;background:var(--line2);margin:0 2px;flex:0 0 auto}
.tgb button{border:1px solid var(--line);background:var(--card);border-radius:999px;padding:3px 11px;font-size:12px;font-weight:600;color:var(--ink2);cursor:pointer;line-height:1.5;white-space:nowrap;transition:all .14s}
.tgb button:hover{border-color:var(--accent);color:var(--accent)}
.tgb button:disabled{opacity:.45;cursor:default}
.tgb button.on{color:#fff;border-color:transparent;font-weight:700}
.tgb button.on.t-done{background:var(--ok)}.tgb button.on.t-drop{background:#6b7280}.tgb button.on.t-wait{background:var(--highlight)}.tgb button.on.t-note{background:var(--accent)}
.tgb button.undo{border-style:dashed;color:var(--ink3);background:transparent}
.tgb button.v-agree{background:var(--accent);border-color:var(--accent);color:var(--accent-ink)}
.tgb button.v-agree:hover{opacity:.9;color:var(--accent-ink)}
.tgb button.v-agree.is-soft{background:var(--accent-soft);border-color:var(--accent);color:var(--accent)}
.tgb button.v-agree.is-soft:hover{background:var(--accent);color:var(--accent-ink)}
.tgb button.v-dis{border-color:var(--line);color:var(--ink2)}
.tgb button.on.v-agree,.tgb button.on.v-agree.is-soft{background:var(--ok);border-color:transparent;color:#fff}
.tgb button.on.v-dis{background:var(--bad);border-color:transparent;color:#fff}
.tgb button.t-quick{background:transparent;border-color:transparent;color:var(--ink3);padding:3px 8px;font-weight:600}
.tgb button.t-quick:hover{background:var(--bg2);color:var(--accent);border-color:var(--line)}
.tgb button.t-quick.on{background:var(--accent-soft);color:var(--accent);border-color:transparent}
.tgb button.t-tog{background:var(--bg2);border-color:transparent;color:var(--ink2);padding:3px 9px}
.tgb button.t-tog:hover{border-color:var(--line);color:var(--ink)}
.tgb button.t-tog.on{background:var(--card);border-color:var(--line);color:var(--accent)}
.tgb-tray button{border-color:transparent;background:transparent;color:var(--ink2);padding:3px 10px;font-size:12px}
.tgb-tray button:hover{background:var(--card);border-color:var(--line);color:var(--accent)}
.tgb .nt{font-size:12px;color:var(--ink3);line-height:1.5;word-break:break-word}
.tgb .tgnote{flex:1 1 100%;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;margin-top:2px;padding:8px 10px;border-radius:10px;background:var(--bg2);border:1px solid var(--line)}
.tgb .tgnote input[type="text"]{flex:1 1 180px;min-width:0;font:inherit;font-size:14px;padding:6px 10px;border:1px solid var(--line2);border-radius:8px;background:var(--card);color:var(--ink)}
.tgb .tgnote button{flex:0 0 auto;background:var(--accent);border-color:var(--accent);color:var(--accent-ink);font-weight:700;padding:5px 16px;border-radius:8px}
[data-tkw].s-done .tx,[data-tkw].s-drop .tx,[data-tkw].ls-done .tx,[data-tkw].ls-drop .tx{text-decoration:line-through;color:var(--ink3)}
[data-tkw].s-done .vtag,[data-tkw].s-drop .vtag,[data-tkw].ls-done .vtag,[data-tkw].ls-drop .vtag{opacity:.65}
[data-tkw].s-wait .vtag,[data-tkw].ls-wait .vtag{background:var(--warn-soft)}
.vp .vtags [data-tkw].s-wait,.vp .vtags [data-tkw].ls-wait{border-color:var(--warn)}
[data-tkw].s-wait .tx::after{content:"（在等）";color:var(--warn);font-size:11px}
[data-tkw].s-snz .vtag,[data-tkw].s-snz .ldh{background:var(--accent-soft);border-radius:10px}
.vp .vtags [data-tkw].s-snz{border-color:var(--accent)}
[data-tkw].s-snz .tx::after{content:"（已延后）";color:var(--accent);font-size:11px}
.tgb .tgnote-opt{flex:1 1 100%;display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink3);cursor:pointer;margin-top:1px;user-select:none}
.tgb .tgnote-opt input[type="checkbox"]{flex:0 0 auto;accent-color:var(--accent);width:15px;height:15px;margin:0;padding:0;border:0;cursor:pointer}
.tgb .t-snz{color:var(--accent)}
.tgb .t-snz.on{background:var(--accent);border-color:transparent;color:#fff}
[data-tkw].ls-sched .vtag{background:var(--accent-soft)}
.dt li[data-tkw].s-done,.dt li[data-tkw].s-drop,.dt li[data-tkw].ls-done,.dt li[data-tkw].ls-drop{opacity:.58}
/* 渐进式研判卡片（左侧语义色条 + 紧凑徽标行，依据/理由/还剩折叠在 details 里） */
.jd{margin:8px 0 0;padding:7px 10px;border-left:3px solid var(--line2);border-radius:0 8px 8px 0;background:var(--bg2);font-size:12px;line-height:1.58;color:var(--ink2);word-break:break-word}
.jd.jd-left{border-left-color:var(--highlight)}
.jd.jd-wait{border-left-color:var(--accent)}
.jd.jd-done{border-left-color:var(--ok)}
.jd-h{display:flex;flex-wrap:wrap;gap:4px 6px;align-items:center;margin-bottom:3px}
.jb,.jv,.jc,.jd-own{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:700;white-space:nowrap;line-height:18px;flex:0 0 auto}
.jb{background:var(--card);color:var(--ink2);border:1px solid var(--line)}
.jb-done{background:var(--ok-soft);color:var(--ok);border-color:transparent}
.jb-left{background:var(--highlight-soft);color:var(--highlight);border-color:transparent}
.jb-wait{background:var(--accent-soft);color:var(--accent);border-color:transparent}
.jb-close{background:var(--card);color:var(--ink3)}
.jv{background:var(--card);color:var(--ink2)}
.jv-acc{background:var(--ok-soft);color:var(--ok)}.jv-rej{background:var(--bad-soft);color:var(--bad)}.jv-wait{background:var(--accent-soft);color:var(--accent)}.jv-skip{background:var(--card);color:var(--ink3)}
.jc{background:var(--warn-soft);color:var(--warn);font-weight:600}
.jd-own{background:var(--card);color:var(--ink3);border:1px solid var(--line);font-size:10.5px;font-weight:600}
.jd-l{margin-top:2px}.jd-l b{color:var(--ink);font-weight:700}.jd-l .jd-w{margin-left:6px;color:var(--ink3)}
.jd-more{margin-top:5px}
.jd-more>summary{cursor:pointer;display:inline-block;font-size:11.5px;font-weight:600;color:var(--ink3);list-style:none}
.jd-more>summary::-webkit-details-marker{display:none}
.jd-more[open]>summary{color:var(--accent);margin-bottom:4px}
.jd-bs{margin-top:4px}
.jd-bs>summary{cursor:pointer;display:inline-block;padding:1px 9px;border:1px solid var(--line);border-radius:999px;color:var(--ink3);background:var(--card);list-style:none;font-size:11px;line-height:19px}
.jd-bs>summary::-webkit-details-marker{display:none}
.jd-bs ul{list-style:none;margin:5px 0 0;padding:0}.jd-bs li{padding:3px 0;border-top:1px dashed var(--line);color:var(--ink2);line-height:1.55}.jd-bs li:first-child{border-top:0}
.jd-bs .src{display:inline-block;margin-right:6px;padding:0 6px;border-radius:999px;background:var(--card);color:var(--ink2);font-size:10.5px}
.jdw-done .vtag,.jdw-close .vtag{opacity:.75}
/* AI 替你办 / 在等别人 / 挂着的事 */
.ledc{padding:4px 16px 8px}
.ldi{padding:11px 0;border-top:1px solid var(--line)}.ldi:first-child{border-top:0}
.ldh{display:flex;gap:7px;align-items:baseline;font-size:13.5px;line-height:1.5;font-weight:700;min-width:0}
.ldh .tx{min-width:0;flex:1 1 auto;word-break:break-word}.ldh .who{color:var(--accent)}.ldh .jb{align-self:center}
.ldi .jd{margin-top:6px}
.led-more{border-top:1px solid var(--line);padding:10px 0 4px}
.led-more>summary{cursor:pointer;font-size:12.5px;font-weight:700;color:var(--accent);list-style:none;text-align:center;padding:4px 0}
.led-more>summary::-webkit-details-marker{display:none}
.jb-ai{background:var(--accent-soft);color:var(--accent);border-color:transparent}.jb-send{background:var(--highlight-soft);color:var(--highlight);border-color:transparent}
.jb-stale{background:var(--warn-soft);color:var(--warn);border-color:transparent}
.jb-today{background:var(--bg2);color:var(--ink3);border-color:var(--line)}
.jb-snz{background:var(--accent-soft);color:var(--accent);border-color:transparent}
.act-bar{display:flex;flex-wrap:wrap;gap:7px;align-items:center;margin:14px 0 6px}
.act-pill{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--ink2);font:inherit;font-size:12.5px;font-weight:700;cursor:pointer;line-height:1.35;transition:border-color .14s,color .14s,background .14s;-webkit-tap-highlight-color:transparent}
.act-pill:hover{border-color:var(--accent);color:var(--accent)}
.act-pill .n{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--bg2);color:var(--ink2);font-size:11px;font-weight:800;font-variant-numeric:tabular-nums}
.act-pill.is-hi{border-color:var(--accent);background:var(--accent-soft);color:var(--accent)}
.act-pill.is-hi .n{background:var(--accent);color:#fff}
.act-pill.is-warn{border-color:var(--warn);color:var(--warn)}
.act-pill.is-warn .n{background:var(--warn-soft);color:var(--warn)}
details.sec-fold{margin:10px 0 0;border:var(--cbw) solid var(--line);border-radius:var(--r);background:var(--card);box-shadow:var(--shadow);overflow:hidden}
details.sec-fold>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:11px 15px;user-select:none;-webkit-tap-highlight-color:transparent}
details.sec-fold>summary::-webkit-details-marker{display:none}
details.sec-fold>summary:hover{background:var(--bg2)}
details.sec-fold>summary .sf-t{font-size:14.5px;font-weight:800;color:var(--ink);line-height:1.35}
details.sec-fold>summary .sf-s{font-size:12px;color:var(--ink3);font-weight:500;flex:1 1 auto;min-width:0}
details.sec-fold>summary .sf-chev{font-size:12px;color:var(--ink3);transition:transform .16s;flex:0 0 auto;margin-left:auto}
details.sec-fold[open]>summary{border-bottom:1px solid var(--line)}
details.sec-fold[open]>summary .sf-chev{transform:rotate(90deg);color:var(--accent)}
details.sec-fold>.ledc{border:0;border-radius:0;box-shadow:none;background:transparent}
.batch-btn{display:inline-flex;align-items:center;justify-content:center;padding:3px 11px;border:1px solid var(--accent);border-radius:999px;background:var(--accent-soft);color:var(--accent);font:inherit;font-size:11.5px;font-weight:700;cursor:pointer;white-space:nowrap;line-height:1.45;transition:background .14s,color .14s}
.batch-btn:hover{background:var(--accent);color:#fff}
.batch-btn:disabled{opacity:.45;cursor:default}
.batch-btn.is-warn{border-color:var(--warn);background:var(--warn-soft);color:var(--warn)}
.batch-btn.is-warn:hover{background:var(--warn);color:#fff}
.ldi[data-stale="1"]{opacity:.88}
.ai-d{margin:4px 0 0;font-size:12.5px;line-height:1.6;color:var(--ink2);word-break:break-word}
.aitx{margin:6px 0 0}
.aitx-btn{display:inline-flex;align-items:center;gap:8px;max-width:100%;padding:5px 12px;border:1px solid var(--line);border-radius:999px;background:var(--bg2);color:var(--ink);font:inherit;font-size:12px;font-weight:700;cursor:pointer;line-height:1.35;transition:background .15s,border-color .15s,transform .08s;-webkit-tap-highlight-color:transparent}
.aitx-btn:hover,.aitx-btn:focus-visible{border-color:var(--accent);background:var(--accent-soft);color:var(--accent);outline:none}
.aitx-btn:active{transform:scale(.98)}
.aitx-btn .aitx-ic{font-size:12px;line-height:1}
.aitx-btn .aitx-meta{font-size:11px;font-weight:600;color:var(--ink3);white-space:nowrap}
.aitx-btn:hover .aitx-meta,.aitx-btn:focus-visible .aitx-meta{color:var(--accent)}
html.air-lock,html.air-lock body{overflow:hidden}
#ai-reader{position:fixed;inset:0;z-index:9990;background:rgba(15,23,42,.52);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);display:flex;align-items:flex-end;justify-content:center;padding:0;animation:airFade .16s ease-out}
#ai-reader[hidden]{display:none}
@keyframes airFade{from{opacity:0}to{opacity:1}}
@keyframes airUp{from{transform:translateY(28px);opacity:.7}to{transform:none;opacity:1}}
.air-sheet{width:100%;max-height:92vh;max-height:92dvh;background:var(--card);color:var(--ink);border-radius:18px 18px 0 0;border:1px solid var(--line);border-bottom:0;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 -10px 40px rgba(0,0,0,.28);animation:airUp .2s cubic-bezier(.22,.8,.28,1)}
.air-bar{flex:0 0 auto;width:36px;height:4px;border-radius:999px;background:var(--line);margin:8px auto 2px}
.air-hd{flex:0 0 auto;display:flex;flex-direction:column;gap:8px;padding:10px 14px 10px 16px;border-bottom:1px solid var(--line);background:var(--card)}
.air-hd-top{display:flex;align-items:flex-start;gap:10px}
.air-hd-t{flex:1 1 auto;min-width:0}
.air-kicker{font-size:11px;font-weight:700;letter-spacing:.03em;color:var(--accent);line-height:1.25;margin-bottom:3px}
.air-title{font-size:15.5px;font-weight:800;line-height:1.38;color:var(--ink);word-break:break-word;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.air-acts{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.air-acts .air-tip{margin-left:auto;font-size:11px;color:var(--ink3)}
.air-act{display:inline-flex;align-items:center;justify-content:center;height:31px;padding:0 13px;border-radius:999px;border:1px solid var(--line);background:var(--bg2);color:var(--ink2);font:inherit;font-size:12.5px;font-weight:700;cursor:pointer;white-space:nowrap;-webkit-tap-highlight-color:transparent}
.air-act[hidden]{display:none!important}
.air-act:hover,.air-act:focus-visible{border-color:var(--accent);color:var(--accent);outline:none}
.air-act.pri{background:var(--accent);border-color:var(--accent);color:#fff}
.air-act.pri:hover{opacity:.9;color:#fff}
.air-x{flex:0 0 auto;width:32px;height:32px;padding:0;font-size:20px;line-height:1;font-weight:400;border-radius:50%;margin-top:-1px}
.air-bd{flex:1 1 auto;overflow:auto;-webkit-overflow-scrolling:touch;overscroll-behavior:contain;padding:14px 18px calc(24px + env(safe-area-inset-bottom))}
.air-md{font-size:15px;line-height:1.75;color:var(--ink);word-break:break-word}
.air-md>:first-child{margin-top:0}
.air-md>:last-child{margin-bottom:0}
.air-md p{margin:0 0 11px}
.air-md h1{font-size:18.5px;line-height:1.35;font-weight:800;margin:18px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.air-md h2{font-size:16.5px;line-height:1.4;font-weight:800;margin:18px 0 8px;color:var(--ink)}
.air-md h3{font-size:15px;line-height:1.45;font-weight:800;margin:14px 0 6px;color:var(--ink)}
.air-md h4{font-size:14px;line-height:1.5;font-weight:700;margin:12px 0 5px;color:var(--ink2)}
.air-md strong{font-weight:800;color:var(--ink)}
.air-md em{font-style:italic}
.air-md ul,.air-md ol{margin:4px 0 12px;padding-left:22px}
.air-md li{margin:4px 0;line-height:1.7}
.air-md li>ul,.air-md li>ol{margin:4px 0 4px;padding-left:18px}
.air-md blockquote.md-q{margin:10px 0 14px;padding:10px 13px;border-left:3.5px solid var(--accent);border-radius:0 10px 10px 0;background:var(--bg2);color:var(--ink2);font-size:13.5px;line-height:1.65}
.air-md blockquote.md-q>:first-child{margin-top:0}
.air-md blockquote.md-q>:last-child{margin-bottom:0}
.air-md blockquote.md-q p{margin:0 0 6px}
.air-md blockquote.md-q ul,.air-md blockquote.md-q ol{margin:4px 0 4px;padding-left:18px}
.air-md blockquote.md-q li{margin:2px 0}
.air-md .md-tblw{margin:10px 0 14px;overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--line);border-radius:10px;background:var(--card)}
.air-md table.md-tbl{width:max-content;min-width:100%;border-collapse:collapse;font-size:12.5px;line-height:1.55}
.air-md table.md-tbl th,.air-md table.md-tbl td{padding:7px 10px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top;white-space:nowrap}
.air-md table.md-tbl td.md-wrap{white-space:normal;min-width:130px;max-width:220px}
.air-md table.md-tbl th{background:var(--bg2);font-weight:700;color:var(--ink)}
.air-md table.md-tbl code.md-ic{white-space:nowrap;font-size:11.5px;word-break:normal}
.air-md table.md-tbl tr:last-child td{border-bottom:0}
.air-md .md-tbl-hint{margin:-10px 0 12px;font-size:11px;color:var(--ink3);text-align:right}
.air-md pre.md-code{margin:10px 0 14px;padding:10px 12px;border-radius:10px;background:var(--bg2);border:1px solid var(--line);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.6;overflow-x:auto;white-space:pre;color:var(--ink)}
.air-md code.md-ic{padding:1px 5px;border-radius:5px;background:var(--bg2);border:1px solid var(--line);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.88em;color:var(--ink);word-break:break-word}
.air-md a{color:var(--accent);text-decoration:underline;text-underline-offset:2px}
.air-md .md-file{display:inline;padding:1px 6px;margin:0 1px;border-radius:6px;background:var(--bg2);border:1px solid var(--line);color:var(--ink2);font-size:12.5px;font-weight:600;box-decoration-break:clone;-webkit-box-decoration-break:clone}
.air-md hr.md-hr{border:0;border-top:1px solid var(--line);margin:16px 0}
.air-md .md-trunc{margin-top:14px;padding:8px 11px;border-radius:8px;background:var(--bg2);color:var(--ink3);font-size:12.5px;text-align:center}
@media(min-width:721px){
 #ai-reader{align-items:center;padding:24px}
 .air-sheet{max-width:760px;max-height:86vh;border-radius:18px;border-bottom:1px solid var(--line);box-shadow:0 20px 60px rgba(0,0,0,.32)}
 .air-bar{display:none}
 .air-hd{padding:14px 18px 12px 22px}
 .air-title{font-size:16.5px}
 .air-bd{padding:18px 24px 26px}
}
/* 引用小钮 */
.rfb{flex:0 0 auto;position:relative;display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;margin:0 0 0 6px;padding:0;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink3);font-size:11px;font-weight:700;line-height:1;cursor:pointer;opacity:.75;-webkit-tap-highlight-color:transparent}
.rfb::before{content:"";position:absolute;inset:-6px}
.rfb:hover,.rfb:focus-visible{opacity:1;color:var(--accent);border-color:var(--accent);outline:none}
.vtag .rfb,.vfold li>.rfb{margin-left:auto;align-self:center}
.c-top .c-rt{display:inline-flex;align-items:center;gap:6px}.c-top .rfb{margin-left:4px}
.dt li .tx .rfb{margin-left:6px}
#s-run:empty{display:none}
.runp{margin:8px 0 12px;padding:10px 14px;border-color:var(--warn);font-size:12.5px;color:var(--ink2)}
.runp>summary{cursor:pointer;font-size:13px;font-weight:700;color:var(--ink);list-style:none;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.runp>summary::-webkit-details-marker{display:none}
.runp .rn{font-size:11px;background:var(--warn-soft);color:var(--warn);border-radius:999px;padding:0 7px;font-weight:700}
.runp small{font-weight:400;color:var(--ink3);font-size:11.5px}
.runp ul{margin:6px 0 2px;padding-left:18px;line-height:1.6}.runp li{margin:1px 0}.runp li.mbi{color:var(--warn)}
.mbk{position:absolute;top:0;bottom:0;z-index:1;cursor:help;overflow:hidden;background:repeating-linear-gradient(135deg,rgba(234,88,12,.22) 0 5px,rgba(234,88,12,.08) 5px 10px);border-left:1.5px dashed var(--warn);border-right:1.5px dashed var(--warn)}
.mbk span{position:absolute;left:4px;top:2px;font-size:10px;line-height:14px;color:var(--warn);font-weight:700;white-space:nowrap;background:var(--card);padding:0 5px;border-radius:4px}
.lg i.mbx{background:repeating-linear-gradient(135deg,rgba(234,88,12,.6) 0 3px,rgba(234,88,12,.2) 3px 6px);border:1px dashed var(--warn)}
.mbn{flex:1 1 100%;margin:2px 0 0}.hb>.mbn{margin:1px 0 3px}
.mbl1{font-size:12px;line-height:1.55;color:var(--warn)}.mbl1 b{font-size:10.5px;background:var(--warn-soft);border-radius:999px;padding:0 7px;margin-right:3px}.mbl1.cont{color:var(--ink3)}
.vp.mbr .vax i{width:10px;height:10px;top:5px;border:2px dashed var(--warn);background:var(--bg)}
.vp.mbr .vtm,.vp.mbr .vh b{color:var(--warn)}.vp.mbr .vh b{font-size:13.5px}.vp.mbr .vh span{margin-left:8px;font-size:11.5px;color:var(--ink3)}.vp.mbr .vr{font-size:12.5px}
.d-meta .xm-b{margin-top:6px}
.qcx{display:block;margin-top:2px;font-size:11px;line-height:1.5;font-weight:600;word-break:break-word}.qcx.qm{color:var(--bad)}.qcx.qp{color:var(--warn)}
@media(max-width:900px){.detail{grid-template-columns:minmax(0,1fr)}}
@media(max-width:640px){
 .date{gap:5px 7px;margin-bottom:11px}
 .date .d{font-size:27px}.date .wk{font-size:14px}.date .yr{font-size:12px}
 .date #s-fb .fb-off{font-size:12px}
 .pulse-card{padding:13px 14px}.pulse-hl{font-size:20px;margin:3px 0 8px}
 .pulse-links{gap:6px;margin:10px 0 6px}.pulse-links button{font-size:13px;flex:1;padding:0 5px;gap:5px}
 .rhythm{height:32px}.pulse-meta{font-size:12px;gap:4px 10px;margin-top:7px;padding-top:7px}
 .pulse-meta>span{white-space:nowrap}
 .pulse-list button{font-size:14px}
 #s-todo h2.sec{margin-top:12px}
 .vt::before{left:53.5px}
 .vp .vtm{flex-basis:42px;font-size:12px}.vp .vax{flex-basis:24px}
 .vp.main .vbd{padding:11px 12px}.vp .vh b,.vp.main .vh b{font-size:14.5px}.vp .vr{font-size:13px}
 .vp.routine .vh span{display:none}
 .story{padding:13px 14px}.story p{font-size:14.5px}
 .hr{grid-template-columns:38px minmax(0,1fr);gap:4px 8px;padding:8px 26px 8px 10px}.hr .hl{font-size:14px}.hr .chev{right:11px}.hr.gap{padding:7px 10px}
 .hr .hd{margin-left:-44px}.hit{gap:5px}.hit time{flex-basis:34px}.hit .ln{flex-basis:42px;font-size:10.5px}.rls,.rfs{margin-left:40px}
 .fbar{margin-left:0;width:100%}
 h2.sec{flex-wrap:wrap;gap:0 8px}h2.sec small{flex:1 1 100%}
 .detail{padding:12px}.cores{grid-template-columns:1fr}.ledc{padding:4px 12px 6px}
 .tgb button{min-height:36px;padding:5px 12px;font-size:12.5px}
 .batch-btn{min-height:34px;padding:4px 12px;font-size:12px}
 .act-pill{min-height:34px}
 .jd-v button,.tgb .v-agree,.tgb .v-dis{min-height:40px;padding:6px 14px;font-size:13px}
 .lg{white-space:normal;max-width:100%}
}
"""

_INDEX_CSS = r"""
.idx-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:2px 0 6px}
.tdr{padding:8px 16px 10px;margin-bottom:20px}
.tdd{display:flex;gap:12px;padding:9px 0;border-top:1px solid var(--line);align-items:flex-start;min-width:0}
.tdd:first-child{border-top:0}
.tdd>a{flex:0 0 78px;white-space:nowrap;font-weight:800;font-size:13px;color:var(--accent);text-decoration:none;font-variant-numeric:tabular-nums}
.tdc{flex:1;min-width:0}
.tdd ul{margin:0;padding-left:16px;line-height:1.65;font-size:14px}
.tdc>ul:empty{display:none}
.tdd li{margin:0 0 3px;word-break:break-word}
.td-role{display:inline-block;margin-right:6px;padding:0 6px;border-radius:6px;background:var(--bg2);color:var(--ink2);font-size:12px;font-weight:650}
.tdd .wh{color:var(--ink3);font-size:11.5px}
.tdd li.ls-done>.tx,.tdd li.ls-drop>.tx{text-decoration:line-through;color:var(--ink3)}
.tdd li.ls-done,.tdd li.ls-drop{opacity:.65}
.tdd li.ls-wait{background:var(--warn-soft);border-radius:8px;padding:1px 6px;margin-left:-6px;list-style-position:inside}
.tdd li.ls-sched{background:var(--accent-soft);border-radius:8px;padding:1px 6px;margin-left:-6px;list-style-position:inside}
details.tdfold{margin-top:4px}
details.tdfold>summary{cursor:pointer;color:var(--ink3);font-size:12px;font-weight:600}
details.tdfold ul{margin-top:4px}
.tdsum{font-weight:500;color:var(--ink2);font-size:12px}
.tdr-h{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.dtb{background:var(--highlight-soft);color:var(--highlight);border-radius:999px;padding:1px 8px;font-size:11.5px;font-weight:700}
h1{margin:0;font-size:28px;font-weight:900;letter-spacing:-.4px}
.lead{margin:0 0 6px;color:var(--ink2);font-size:13.5px}
.meta{margin:0 0 18px;color:var(--ink3);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr));gap:16px}
a.day{display:flex;flex-direction:column;padding:18px;transition:transform .15s,border-color .15s;min-width:0}
a.day:hover{transform:translateY(-2px);border-color:var(--accent)}
.dh{display:flex;align-items:baseline;gap:8px}
.dh .d{font-size:19px;font-weight:900;line-height:1.2;font-variant-numeric:tabular-nums}
.dh .w{color:var(--ink2);font-weight:700;font-size:13px}
.dh .y{color:var(--ink3);font-size:11.5px;margin-left:auto;font-variant-numeric:tabular-nums}
.st{margin:12px 0 18px;font-weight:700;font-size:16px;line-height:1.55;color:var(--ink);overflow-wrap:anywhere;text-wrap:pretty}
.st.auto{color:var(--ink2)}
.cts{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:10px}
.ct{display:inline-flex;align-items:center;gap:5px;padding:2px 9px 2px 7px;border-radius:999px;background:var(--bg2);font-size:11.5px;font-weight:600;max-width:100%}
.ct i{width:6px;height:6px;border-radius:50%;background:var(--ic);flex:0 0 auto}
.ct.i3{--ic:var(--highlight)}.ct.i2{--ic:var(--accent)}.ct.i1{--ic:var(--ink3)}
.ct span{overflow-wrap:anywhere}
.mini{display:flex;flex-wrap:wrap;align-items:center;gap:5px 10px;margin:auto 0 12px;font-size:12px;color:var(--ink2)}
.mini span b{color:var(--ink);font-variant-numeric:tabular-nums}
.heat{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));gap:2px}
.heat i{display:block;height:16px;border-radius:3px;background:var(--bg2)}
.heat i.nd{background:repeating-linear-gradient(135deg,rgba(130,140,160,.32) 0 3px,rgba(130,140,160,.1) 3px 6px)}
.heat i.fut{background:repeating-linear-gradient(135deg,rgba(150,158,176,.18) 0 3px,transparent 3px 6px)}
.heat i.h1{background:var(--accent);opacity:.26}.heat i.h2{background:var(--accent);opacity:.50}.heat i.h3{background:var(--accent);opacity:.78}.heat i.h4{background:var(--highlight);opacity:1}
.legend2{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:14px;font-size:11.5px;color:var(--ink3)}
.legend2 span{display:inline-flex;align-items:center;gap:5px}
.legend2 i{display:inline-block;width:14px;height:9px;border-radius:3px;background:var(--bg2);border:1px solid var(--line)}
.legend2 i.h3{background:var(--accent);border-color:transparent}.legend2 i.nd{background:repeating-linear-gradient(135deg,rgba(130,140,160,.45) 0 3px,rgba(130,140,160,.12) 3px 6px)}.legend2 i.fut{background:repeating-linear-gradient(135deg,rgba(150,158,176,.22) 0 3px,transparent 3px 6px)}
.hx{display:flex;justify-content:space-between;margin-top:3px;font-size:10px;color:var(--ink3);font-variant-numeric:tabular-nums}
.empty{padding:36px;text-align:center;color:var(--ink3)}
.foot{margin-top:26px;font-size:11.5px;color:var(--ink3)}
.recall-link{display:inline-flex;align-items:center;min-height:34px;padding:2px 11px;margin-left:2px;font-size:14px;color:var(--accent);font-weight:700;border-radius:10px;background:var(--accent-soft)}
.idx-latest{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:5px 15px;align-items:center;background:var(--hero-bg);color:var(--hero-ink);padding:20px 22px;margin:0 0 16px;border-radius:var(--r);border:var(--cbw) solid var(--line);box-shadow:var(--shadow)}
.idx-latest span{color:var(--hero-sub);font-size:13px;font-weight:650}
.idx-latest b{font-size:23px;line-height:1.42;overflow-wrap:anywhere;text-wrap:balance}
.idx-latest i{grid-column:2;grid-row:1/3;display:grid;place-items:center;width:42px;height:42px;border-radius:50%;font-size:23px;font-weight:600;background:#7ce7d5;color:#122a4b;font-style:normal}
.idx-latest:hover i{transform:translateX(3px)}
[data-skin="pop"] .idx-latest i{background:#111;color:#fff}
.idx-searchbar{display:flex;align-items:center;gap:12px;justify-content:space-between}
#idx-result{font-variant-numeric:tabular-nums;color:var(--ink2);font-size:13px}
.idx-jumps a[hidden]{display:none}
@media(max-width:600px){.idx-latest{padding:16px 15px;column-gap:8px}.idx-latest b{font-size:20px}.idx-latest i{width:36px;height:36px}}
.idx-tools{display:flex;flex-direction:column;gap:8px;margin:0 0 14px}
.idx-search{min-width:0;flex:1;width:100%;height:45px;padding:0 14px;border:1px solid var(--line2);border-radius:12px;background:var(--card);color:var(--ink);font-size:16px;outline:none}
.idx-search:focus{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-soft)}
.idx-jumps{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;padding-bottom:2px}
.idx-jumps::-webkit-scrollbar{display:none}
.idx-jumps a{flex:0 0 auto;display:inline-flex;align-items:center;min-height:32px;padding:0 11px;border-radius:999px;border:1px solid var(--line);background:var(--card);color:var(--ink2);font-size:12px;font-weight:700;white-space:nowrap}
.idx-jumps a:hover,.idx-jumps a.on{border-color:var(--accent);color:var(--accent);background:var(--accent-soft)}
.idx-month{margin:0 0 14px}
.idx-month>summary{display:flex;align-items:center;justify-content:space-between;min-height:42px;padding:8px 14px;border:1px solid var(--line);border-radius:12px;background:var(--card);cursor:pointer;list-style:none;font-size:14px;font-weight:800;color:var(--ink)}
.idx-month>summary::-webkit-details-marker{display:none}
.idx-month>summary small{font-size:12px;font-weight:600;color:var(--ink3)}
.idx-month[open]>summary{margin-bottom:12px;border-color:var(--accent)}
.idx-month.is-empty{display:none}
.idx-empty-tip{display:none;padding:20px;text-align:center;color:var(--ink3);font-size:13px}
.idx-empty-tip.show{display:block}
@media(max-width:640px){h1{font-size:24px}.grid{grid-template-columns:1fr}.tdd{gap:5px}.tdd>a{flex-basis:68px;font-size:12px}.tdr{padding-inline:12px}.tdd ul{padding-left:10px}}
"""


# ------------------------------------------------------------------ 每日页的 JS
# _DAY_JS 里 2026-10-17 加的两块的说明（写在这里不写在 JS 注释里，JS 注释会随页面发出去）：
#   「更多信息」：「更多信息」：事件的来源字段（路径、包名、录音行数、画面文字逐字稿……）。页面里只嵌画图用得到的几个键，其余带 xm=1，点开时才向服务器取（GET /api/event-meta），取过的记在 XM 里；
#      老页面（meta 是全的、没有 xm）照旧直接列出来
#   这次整理的问题、没理解到的时段：来自状态接口的 run（tl/status.py 读 理解/<日>/07_published_<模式>.json 的 problems 和 missing_blocks）。发布完才写那个文件、页面是发布过程中出的，所以不嵌进页面，每次读状态时现取；
#      老日子没有这两个字段（run 是空或只有空列表）什么都不显示，不报错。没理解到的时段画在泳道图（每条泳道上一块琥珀斜纹）、「一天的经过」的小时行、竖向时间图（今天的事）里，
#      也列在「这次整理的问题」小块里；话写完整，不截断。
_DAY_JS = r"""
(function(){
"use strict";
var P=JSON.parse(document.getElementById("payload").textContent);
var D=P.data||{}, NAV=P.nav||{}, SUM=(D.summary&&typeof D.summary==="object"&&!Array.isArray(D.summary))?D.summary:{}, DAY=D.day||"";

/* ---------- 小工具 ---------- */
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function $(id){return document.getElementById(id);}
function pad(n){return (n<10?"0":"")+n;}
function isNum(x){return typeof x==="number"&&isFinite(x);}
function hm(s){s=Math.max(0,Math.min(86400,Math.round(s)));return pad(Math.floor(s/3600))+":"+pad(Math.floor(s%3600/60));}
function fmtMin(m){m=Math.round(m);if(m<60)return m+" 分钟";var h=Math.floor(m/60),r=m%60;return h+" 小时"+(r?" "+r+" 分":"");}
function dur(sec){sec=Math.max(0,Math.round(sec));if(sec<60)return sec+" 秒";return fmtMin(sec/60);}
function clip(s,n){s=String(s==null?"":s);var a=Array.from(s);return a.length>n?a.slice(0,n).join("")+"…":s;}
function tw(s,fs){var w=0;for(var i=0;i<s.length;i++){var c=s.charCodeAt(i);w+=c>0x2e7f?fs:(c===32?fs*0.3:fs*0.57);}return w;}
function oneLine(s){return String(s==null?"":s).replace(/\s+/g," ").trim();}

/* ---------- 颜色与名称 ---------- */
var LCOL={"位置":"#2f6fdd","手机":"#7c4dcc","录音":"#087a84","对话":"#268237","通话短信":"#b85a08","通知":"#4f6d8f","微信":"#0b5e43","电脑":"#667085","活动":"#d1306a","画面":"#8a5a00"};
var CATC={"聊天":"#278454","刷视频和娱乐":"#9c37c9","购物和支付":"#a86000","出行":"#0b7f9a","AI 和工作":"#3b4cc0","健康":"#cc3a62","智能家居":"#7d5f22","其他":"#697386"};
function laneColor(l){if(LCOL[l])return LCOL[l];var h=0,i;for(i=0;i<l.length;i++)h=(h*31+l.charCodeAt(i))%360;return "hsl("+h+",50%,38%)";}
function catColor(c){return CATC[c]||CATC["其他"];}
var KIND={stay:"停留",move:"路上",app:"应用",screen:"亮屏",speech:"人声",ambient:"外放或杂音",talk:"对话",call:"通话",sms:"短信",notify:"通知",wechat:"微信",walk:"步行",photo:"照片",scene:"画面场景",shoot_span:"拍摄段"};
function kindZh(k){return KIND[k]||k||"事件";}
var REL={"in":"发生在","note2app":"点开通知","call2talk":"同一通电话","route":"途中用到","walk2move":"路上走的步","wx2talk":"微信和当面是同一件事","photo":"拍于","talk2call":"通话内容"};
var FLIP={"in":1,"photo":1};  /* 这两种 a 是包含者，读起来要反过来：被包含者 —发生在→ 包含者 */
function relZh(r){if(REL[r])return REL[r];r=String(r==null?"":r);return r||"相关";}
var DEFLANES=["位置","手机","录音","对话","通话短信","通知","微信","电脑","活动","画面"];

/* ---------- 数据整理 ---------- */
var EV=[],byId=new Map(),byLane={};
(Array.isArray(D.events)?D.events:[]).forEach(function(e,i){
  if(!e||!isNum(e.s))return;
  var o=Object.assign({},e);
  o.id=String(e.id!=null?e.id:"x"+i);
  o.xid=e.id!=null?String(e.id):"";      /* 事件文件里的编号（重名时 o.id 会改，向服务器取「更多信息」要用原编号） */
  o.e=isNum(e.e)?Math.max(e.e,e.s):e.s;
  o.imp=isNum(e.imp)?e.imp:1;
  o.lane=e.lane?String(e.lane):"其他";
  o.kind=e.kind?String(e.kind):"";
  o.title=oneLine(e.title);
  if(byId.has(o.id))o.id=o.id+"_"+i;
  EV.push(o);byId.set(o.id,o);
  (byLane[o.lane]=byLane[o.lane]||[]).push(o);
});
var LANES=(Array.isArray(D.lanes)&&D.lanes.length)?D.lanes.map(String):DEFLANES.slice();
EV.forEach(function(e){if(LANES.indexOf(e.lane)<0)LANES.push(e.lane);});
var NOISE_N=EV.filter(function(e){return e.imp<1;}).length;

/* 缺口：这些时段没有拿到数据（不是没发生事）。字段缺了就当没有 */
var CUTOFF=isNum(D.cutoff)?Math.max(0,Math.min(86400,D.cutoff)):null;
var GAPS={};
if(D.gaps&&typeof D.gaps==="object"&&!Array.isArray(D.gaps)){
  Object.keys(D.gaps).forEach(function(ln){
    var arr=D.gaps[ln];if(!Array.isArray(arr))return;
    var out=[];
    arr.forEach(function(g){
      var s,e,why="",kind="",what="";
      if(Array.isArray(g)){s=g[0];e=g[1];}else if(g&&typeof g==="object"){s=g.s;e=g.e;why=g.why||"";kind=(g.kind==="rule"||g.kind==="part")?g.kind:"";what=g.what||"";}
      if(!isNum(s)||!isNum(e))return;
      s=Math.max(0,s);e=Math.min(86400,e);
      if(e>s)out.push({s:s,e:e,why:String(why),kind:kind,what:String(what)});
    });
    out.sort(function(a,b){return a.s-b.s;});
    if(out.length)GAPS[ln]=out;
  });
}
var HNODATA=new Set((Array.isArray(D.hours_nodata)?D.hours_nodata:[]).map(function(x){return String(x).padStart(2,"0");}));
var KEYL=["位置","手机","录音","对话"];
function gapOv(lane,lo,hi){var a=(GAPS[lane]||[]).filter(function(g){return g.kind!=="part";}),t=0;a.forEach(function(g){t+=Math.max(0,Math.min(g.e,hi)-Math.max(g.s,lo));});return t;}   /* 「部分来源没拿到」(part) 不算整条泳道缺 */
function fullGap(lane){  /* 整条泳道一天都是缺口：返回原因，否则 null */
  var a=(GAPS[lane]||[]).filter(function(g){return g.kind!=="part";});if(!a.length)return null;
  var end=CUTOFF!=null?CUTOFF:86400;if(end<=0)return null;
  if(gapOv(lane,0,end)/end<0.97)return null;
  var ws=[];a.forEach(function(g){if(g.why&&ws.indexOf(g.why)<0)ws.push(g.why);});
  return ws.slice(0,3).join("；")||"没有数据";
}
function fullRule(lane){return (GAPS[lane]||[]).every(function(g){return g.kind==="rule"||g.kind==="part";});}   /* 这条泳道的缺口全是按规矩不拍 */
function dataEnd(){  /* 今天：现在之后还没发生；优先用 cutoff，旧文件退回 generated */
  if(CUTOFF!=null)return CUTOFF<86400-300?CUTOFF:null;
  var gm=/^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/.exec(String(D.generated||""));
  if(gm&&gm[1]===DAY){var es=(+gm[2])*3600+(+gm[3])*60;return es<86400-900?es:null;}
  return null;
}
function isUq(e){return !!(e&&e.meta&&typeof e.meta==="object"&&e.meta.unsure===true);}
function placeKind(e){return e.kind==="stay"?(e.cat||(e.meta&&e.meta.kind)||""):"";}
function icoOf(e){var k=placeKind(e);return k==="home"?"\u{1F3E0}":(k==="work"?"\u{1F3E2}":"");}
function pre(e){var i=icoOf(e);return i?i+" ":"";}
function uqH(e){return isUq(e)?'<span class="uq">不确定</span>':"";}
function lbl(e){return (isUq(e)?"不确定·":"")+pre(e)+e.title;}

var LK=[],adj=new Map();
(Array.isArray(D.links)?D.links:[]).forEach(function(l){
  if(!l||!byId.has(String(l.a))||!byId.has(String(l.b))||String(l.a)===String(l.b))return;
  var a=String(l.a),b=String(l.b),f=FLIP[l.rel];
  var o={a:a,b:b,from:f?b:a,to:f?a:b,rel:l.rel||"",label:relZh(l.rel),why:l.why?String(l.why):"",by:l.by?String(l.by):"规则",ai:l.by==="AI"};
  LK.push(o);
  [a,b].forEach(function(id){if(!adj.has(id))adj.set(id,[]);adj.get(id).push(o);});
});

function parseRange(t){
  var m=/(\d{1,2}):(\d{2})\s*[–—~\-到至]\s*(\d{1,2}):(\d{2})/.exec(String(t||""));
  if(!m)return null;
  var a=(+m[1])*3600+(+m[2])*60,b=(+m[3])*3600+(+m[4])*60;
  return b>=a?[a,b]:[a,a];
}
var CORE=(Array.isArray(D.core)?D.core:[]).filter(function(c){return c&&typeof c==="object";}).map(function(c){
  var ids=(Array.isArray(c.ids)?c.ids:[]).map(String).filter(function(i){return byId.has(i);});
  var rg=parseRange(c.time);
  if(!rg&&ids.length){var lo=1e9,hi=0;ids.forEach(function(i){var e=byId.get(i);lo=Math.min(lo,e.s);hi=Math.max(hi,e.e);});rg=[lo,hi];}
  var imp=isNum(c.imp)?Math.max(1,Math.min(3,Math.round(c.imp))):1;
  return {title:oneLine(c.title)||"（未命名）",time:c.time?String(c.time):(rg?hm(rg[0])+"–"+hm(rg[1]):""),summary:c.summary?String(c.summary):"",ids:ids,range:rg,imp:imp};
});
CORE.sort(function(a,b){return (a.range?a.range[0]:1e9)-(b.range?b.range[0]:1e9);});
var coreOf=new Map();
CORE.forEach(function(c,i){c.ids.forEach(function(id){if(!coreOf.has(id))coreOf.set(id,[]);coreOf.get(id).push(i);});});

/* ---------- 状态 ---------- */
var st={sel:null,core:null,hov:null,zoom:24,noise:false,hour:null,force:new Set()};
var G=new Map(),ELS=new Map();
var W=0,PPS=0,CH=0,LWc=92;
var AXH=28,BH=22,PITCH=25,PADV=7,MINLANE=40,MAXROWS=6;

function visible(e){return e.imp>=1||st.noise||st.force.has(e.id);}
function computeForce(){
  var s=new Set();
  function need(id){var e=byId.get(id);if(e&&!(e.imp>=1||st.noise))s.add(id);}
  if(st.sel){need(st.sel);(adj.get(st.sel)||[]).forEach(function(l){need(l.a);need(l.b);});}
  else if(st.core!=null&&CORE[st.core]){CORE[st.core].ids.forEach(need);}
  return s;
}
function sameSet(a,b){if(a.size!==b.size)return false;var ok=true;a.forEach(function(x){if(!b.has(x))ok=false;});return ok;}

/* ---------- 待办旁边的标签按钮和条目上的状态徽标（反馈框、「我的反馈」小条、状态接口都在 TLFB，tl/fbkit.py；要通过 tl/serve.py 的网址打开才能提交，file:// 直接打开只显示提示，别的照常） ---------- */
var CAN=TLFB.CAN, WEBB=(P.web&&P.web.base)||"", FB=TLFB.state, toast=TLFB.toast, postJ=TLFB.postJ;
var TDS=[], TDBUSY={}, TDEDIT={}, TDMORE={}, MIS=[], SHOWN_LIDS={}, BATCH_CLOSE=[], BATCH_STALE=[];
var TDTAG=[["已办","t-done"],["不用做了","t-drop"],["还在等","t-wait"],["写一句","t-note"]];
function todayStr(){var d=new Date();return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2);}
function addDays(day,n){var m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(day||""));if(!m)return "";var d=new Date(+m[1],+m[2]-1,+m[3]+(+n||0));return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2);}
function lidAge(lid,day){var m=/^LW?(\d{4})(\d{2})(\d{2})/.exec(String(lid||"")),dm=/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(day||""));if(!m||!dm)return -1;var a=Date.UTC(+m[1],+m[2]-1,+m[3]),b=Date.UTC(+dm[1],+dm[2]-1,+dm[3]);return Math.floor((b-a)/86400000);}
function normT(s){return String(s==null?"":s).replace(/[\s!-\/:-@\[-`{-~ -⁯　-〿＀-＠［-｀｛-･]+/g,"").toLowerCase();}
function hkey(s){var t=normT(s),h=5381,i;for(i=0;i<t.length;i++)h=((h<<5)+h+t.charCodeAt(i))|0;return "k"+(h>>>0).toString(36);}
function bgm(s){var t=normT(s),o={},i;for(i=0;i<t.length-1;i++)o[t.substr(i,2)]=1;return o;}
function dice(a,b){var A=bgm(a),B=bgm(b),n=0,na=0,nb=0,k;for(k in A){na++;if(B[k])n++;}for(k in B)nb++;return na&&nb?2*n/(na+nb):0;}
function tdReg(x){TDS.push({text:String(x.text||""),who:String(x.who||""),ledger_id:String(x.ledger_id||""),lid:"",adv:advOf(x)});return TDS.length-1;}
/* 条目上放徽标的位置（账本里已办、不用做了、在等谁、已安排，和本人反馈过的）：页面画完、状态接口回来后 renderMarks 填 */
function stm(kind,text,who,td){MIS.push({kind:kind,text:String(text==null?"":text),who:String(who||""),td:td==null?-1:td});return '<div class="stm" data-mi="'+(MIS.length-1)+'"></div>';}
function tdW(x,inner,extra,noStm){var i=tdReg(x),j=judgeOf(x),sc=j?(STGC[jstr(j.stage)]||""):"";return '<div class="tdw'+(sc?' jdw-'+sc:'')+'" data-tkw="'+i+'">'+inner+(extra||"")+'<div class="tgb"></div>'+(noStm?"":stm("待办",x.text,x.who,i))+'</div>';}
/* ---------- 研判（judge）：待办和挂着的事下面的一小块——现在到哪一步了、还剩什么、建议本人怎么办（数据来自事件文件 shown / folded 的 todos[i].judge 和 ledger[j].judge；旧数据没有就什么都不多画） ---------- */
var STGC={"已了结":"done","本人已回复":"done","还剩":"left","等对方":"wait","该关":"close"};      /* 阶段 → 颜色：了结的绿灰、还剩琥珀、等对方靛蓝、该关灰 */
var STGDONE={"已了结":1,"本人已回复":1,"该关":1};      /* 这几个阶段写「结论」，别的写「还剩」 */
var VRDC={"建议接受":"acc","建议拒绝":"rej","先等":"wait","不用你管":"skip"};
function jstr(x){return x==null?"":oneLine(x);}
function judgeOf(x){var j=x&&x.judge;return (j&&typeof j==="object"&&!Array.isArray(j)&&Object.keys(j).length)?j:null;}
function advOf(x){      /* 有建议（advice.do）的条目才有「同意建议 / 不同意」两个按钮；点的时候把建议的内容一起交给服务器 */
  var j=judgeOf(x),a=j&&j.advice;
  if(!a||typeof a!=="object"||Array.isArray(a)||!jstr(a["do"]))return null;
  var ak=a.ai_action&&typeof a.ai_action==="object"?jstr(a.ai_action.kind):"";
  if(Array.isArray(D.agent)&&jstr(j.owner)==="AI"&&ak&&AIK[ak]!=="发消息")return null;      /* AI 代办里不对外的（查资料、起草、准备、提醒）AI 直接办，不用本人同意 */
  return {"do":jstr(a["do"]),why:jstr(a.why),verdict:jstr(j.verdict),stage:jstr(j.stage),judge_id:jstr(j.id),owner:a.owner_decides===true};
}
function jdDay(s){var d=jstr(s);return /^[0-9]{4}-[0-9]{2}-[0-9]{2}/.test(d)?(+d.slice(5,7))+"月"+(+d.slice(8,10))+"日":d;}
function jdLine(lab,txt){return txt?'<div class="jd-l"><b>'+lab+'：</b>'+esc(txt)+'</div>':"";}
function jdHtml(x,opt){
  var j=judgeOf(x);if(!j)return "";
  opt=opt||{};
  var stage=jstr(j.stage),sc=STGC[stage]||"",verdict=jstr(j.verdict),conf=jstr(j.confidence),a=(j.advice&&typeof j.advice==="object"&&!Array.isArray(j.advice))?j.advice:null;
  var ownBadge=(a&&a.owner_decides===true)?'<span class="jd-own">你来定，AI 不会代办</span>':"";
  var hd=(!opt.noBadge&&stage?'<span class="jb'+(sc?' jb-'+sc:'')+'">'+esc(stage)+'</span>':'')+(verdict?'<span class="jv'+(VRDC[verdict]?' jv-'+VRDC[verdict]:'')+'">'+esc(verdict)+'</span>':'')+ownBadge+(conf==="低"?'<span class="jc">把握：低</span>':'');
  var h=hd?'<div class="jd-h">'+hd+'</div>':"";
  var lead="",more="";
  var rem=STGDONE[stage]?jdLine("结论",jstr(j.conclusion)):jdLine("还剩",jstr(j.remaining));
  if(a&&jstr(a["do"])){
    lead=jdLine("建议",jstr(a["do"]));
    more+=rem+jdLine("理由",jstr(a.why));
  }else{
    lead=rem;
    if(a){more+=jdLine("理由",jstr(a.why));}
  }
  if(a){
    var bs=(Array.isArray(a.basis)?a.basis:[]).map(function(b){
      if(typeof b==="string")return jstr(b)?{src:"",quote:jstr(b)}:null;
      return b&&typeof b==="object"&&(jstr(b.quote)||jstr(b.src))?{src:jstr(b.src),quote:jstr(b.quote)}:null;
    }).filter(Boolean);
    if(bs.length)more+='<details class="jd-bs"><summary>依据 · '+bs.length+' 条</summary><ul>'+bs.map(function(b){return '<li>'+(b.src?'<span class="src">'+esc(b.src)+'</span>':'')+(b.quote?'「'+esc(b.quote)+'」':'')+'</li>';}).join("")+'</ul></details>';
  }
  var keep=jstr(j.keep);
  if(keep){
    var kt=keep==="到某天再提醒"&&jstr(j.remind_on)?"到 "+jdDay(j.remind_on)+" 再提醒":keep;
    more+='<div class="jd-l"><b>去留：</b>'+esc(kt)+(jstr(j.keep_why)?'<span class="jd-w">'+esc(jstr(j.keep_why))+'</span>':'')+'</div>';
  }
  more+=jdLine("同一件事",jstr(j.same_as));
  h+=lead+(more?'<details class="jd-more"><summary>查看研判依据 ▾</summary>'+more+'</details>':"");
  return h?'<div class="jd'+(sc?' jd-'+sc:'')+'">'+h+'</div>':"";
}
/* 「同意建议 / 不同意」两个按钮（在标签按钮那一行里）：点了走 POST /api/tag，带上建议的内容；账本状态不变 */
var VOTES=[["同意建议","v-agree","同意建议"],["不同意建议","v-dis","不同意"]];
function sameAdv(a,b){a=normT(a);b=normT(b);return !a||!b||a.indexOf(b)===0||b.indexOf(a)===0;}      /* 建议换了（研判重算）就不算同一条，旧的态度不亮 */
function voteOf(t,s){return t.adv&&s&&s.vote&&sameAdv(s.vote_do,t.adv["do"])?s.vote:"";}
/* ---------- 引用：条目旁边的「引」按钮，把 〔这件事·待办2：前 16 字…〕 插进右边反馈框的光标处（TLFB.addRef，tl/fbkit.py）；file:// 打开时不能交反馈，不画 ---------- */
var RF=[];
function rfLabel(kind,text,thread,n){
  var t=oneLine(text);
  if(kind==="事件")return "〔"+clip(t,30)+"〕";
  if(kind==="核心事件")return "〔核心事件·"+clip(t,30)+"〕";
  if(kind==="挂着的事")return "〔挂着的事："+clip(t,16)+"〕";
  return "〔"+(thread?clip(thread,24)+"·":"")+kind+(n>0?n:"")+"："+clip(t,16)+"〕";
}
function rfBtn(o){      /* o = {kind, short 标签里用的文字, text 完整的文字, thread, n, lid} */
  if(!CAN)return "";
  RF.push({kind:o.kind,label:rfLabel(o.kind,o.short,o.thread,o.n),text:oneLine(o.text==null?o.short:o.text),thread:o.thread||"",n:o.n||0,ledger_id:o.lid||"",day:DAY});
  return '<button type="button" class="rfb" data-rf="'+(RF.length-1)+'" aria-label="引用到反馈" title="引用到反馈">引</button>';
}
function bindRef(){      /* 事件委托在 document 的捕获阶段：点「引」不触发它外面那一整行原来的点击（核心事件卡片的锁定、展开收起……），电脑上也不抢走文本框的光标 */
  document.addEventListener("mousedown",function(ev){var b=ev.target&&ev.target.closest?ev.target.closest(".rfb"):null;if(b)ev.preventDefault();},true);
  document.addEventListener("click",function(ev){
    var b=ev.target&&ev.target.closest?ev.target.closest(".rfb"):null;if(!b)return;
    ev.preventDefault();ev.stopPropagation();
    var r=RF[+b.getAttribute("data-rf")];if(r&&window.TLFB&&TLFB.addRef)TLFB.addRef(r);
  },true);
}
/* 这条待办现在的标签状态：先按账本编号，再按文字 key，再按文字相似度 */
function stOf(t){
  var tg=FB.tags,id,k=hkey(t.text),best=null,s;
  if(t.ledger_id&&tg[t.ledger_id])best=tg[t.ledger_id];
  if(!best&&t.lid&&tg[t.lid])best=tg[t.lid];
  if(!best)for(id in tg){if((tg[id].keys||[]).indexOf(k)>=0){best=tg[id];break;}}
  if(!best)for(id in tg){s=tg[id];if([s.text].concat(s.texts||[]).some(function(x){return x&&dice(t.text,x)>=0.8;})){best=s;break;}}
  if(best)t.lid=best.ledger_id;
  return best;
}
function renderTd(i){
  var t=TDS[i],w=document.querySelector('[data-tkw="'+i+'"]');if(!w)return;
  var c=w.querySelector(".tgb");if(!c)return;
  if(!CAN){c.innerHTML="";return;}
  var s=stOf(t)||{},tag=s.tag||"",note=s.note||"",snz=s.snooze||"",busy=!!TDBUSY[i],old=c.querySelector('.tgnote input[type="text"]'),keep=old?old.value:"";
  var oldRule=c.querySelector(".tg-rule"),keepRule=!!(oldRule&&oldRule.checked);
  w.classList.toggle("s-done",tag==="已办");w.classList.toggle("s-drop",tag==="不用做了");w.classList.toggle("s-wait",tag==="还在等");w.classList.toggle("s-snz",!!snz&&!tag);
  var vm=voteOf(t,s),pri=[],stGrp=[],snzGrp=[];
  if(t.adv){
    VOTES.forEach(function(b){
      var soft=(b[0]==="同意建议"&&t.adv.owner===true)?" is-soft":"";
      pri.push('<button type="button" class="'+b[1]+soft+(vm===b[0]?" on":"")+'" data-tg="'+b[0]+'"'+(busy?" disabled":"")+'>'+b[2]+'</button>');
    });
  }
  TDTAG.forEach(function(b){
    if(b[0]==="写一句")return;
    var on=b[0]===tag;
    var btn='<button type="button" class="'+b[1]+(on?" on":"")+'" data-tg="'+b[0]+'"'+(busy?" disabled":"")+'>'+b[0]+'</button>';
    if(b[0]==="已办"||(!t.adv&&b[0]==="还在等"))pri.push(btn);
    else stGrp.push({btn:btn,on:on});
  });
  var tmBase=todayStr(),tm1=addDays(tmBase,1),tm7=addDays(tmBase,7);
  if(tm1)snzGrp.push({btn:'<button type="button" class="t-snz'+(snz===tm1?" on":"")+'" data-tg="延后" data-days="1"'+(busy?" disabled":"")+'>延后明天</button>',on:snz===tm1});
  if(tm7)snzGrp.push({btn:'<button type="button" class="t-snz'+(snz===tm7?" on":"")+'" data-tg="延后" data-days="7"'+(busy?" disabled":"")+'>延后7天</button>',on:snz===tm7});
  if(s.can_undo)pri.push('<button type="button" class="undo" data-tg="撤销"'+(busy?" disabled":"")+'>'+esc(s.undo_label||"撤销")+'</button>');
  var trayAll=stGrp.concat(snzGrp);
  var trayOpen=!!TDMORE[i]||trayAll.some(function(x){return x.on;});
  var endHtml='<span class="tgb-end">'
    +'<button type="button" class="t-quick'+(note||TDEDIT[i]?" on":"")+'" data-tg="写一句"'+(busy?" disabled":"")+'>✎ 写一句</button>'
    +(trayAll.length?'<button type="button" class="t-tog'+(trayOpen?" on":"")+'" data-tg="更多" aria-expanded="'+(trayOpen?"true":"false")+'" title="'+(trayOpen?"收起":"更多操作")+'">'+(trayOpen?"收起 ▴":"⋯")+'</button>':"")
    +'</span>';
  var h='<div class="tgb-row">'+pri.join("")+endHtml+'</div>';
  if(trayOpen&&trayAll.length){
    var sep=(stGrp.length&&snzGrp.length)?'<span class="tgb-sep" aria-hidden="true"></span>':"";
    h+='<div class="tgb-tray">'+stGrp.map(function(x){return x.btn;}).join("")+sep+snzGrp.map(function(x){return x.btn;}).join("")+'</div>';
  }
  var meta=[];
  if(vm&&s.vote_at)meta.push("你对这条建议点了「"+(vm==="同意建议"?"同意":"不同意")+"」 "+String(s.vote_at).slice(5));
  if(snz)meta.push("已延后到 "+snz.slice(5)+" 再提醒");
  if(tag&&s.tag_at)meta.push("已标「"+tag+"」 "+String(s.tag_at).slice(5));
  if(note)meta.push("你写的："+note);
  if(meta.length)h+='<div class="nt">'+meta.map(esc).join("<br>")+'</div>';
  if(TDEDIT[i])h+='<div class="tgnote"><input type="text" maxlength="300" placeholder="写一句，比如：已经跟他说了，等回复" autocomplete="off"><button type="button" data-tg="保存"'+(busy?" disabled":"")+'>保存</button><label class="tgnote-opt"><input type="checkbox" class="tg-rule"'+(keepRule?" checked":"")+'>记住成长期规矩（以后这类都这样）</label></div>';
  c.innerHTML=h;
  if(TDEDIT[i]){var inp=c.querySelector('.tgnote input[type="text"]');if(inp){inp.value=keep||note;if(!old)inp.focus();}}
}
function renderAllTd(){for(var i=0;i<TDS.length;i++)renderTd(i);}
/* 账本状态和反馈标记：已办、不用做了的划掉变灰，在等的琥珀色，已安排的（AI 去办、定了提醒日）靛蓝；条目上写明哪天、怎么来的；本人反馈过的写「已反馈 时刻」和处理结果 */
/* AI 备好的全文：零依赖 Markdown 排版 + 全屏阅读抽屉 + 一键复制 */
var AITX=[];
function aiLenLabel(s){var n=String(s||"").trim().length;return n>=1000?"约 "+(n/1000).toFixed(1).replace(/\.0$/,"")+" 千字":n+" 字";}
function aiStripInline(s){
  return String(s||"").replace(/\[([^\]]+)\]\(([^)]+)\)/g,"$1")
    .replace(/\*\*([^*]+)\*\*/g,"$1").replace(/__([^_]+)__/g,"$1")
    .replace(/`([^`]+)`/g,"$1").replace(/(^|[^*])\*([^*\n]+)\*/g,"$1$2").trim();
}
function aiExtractTitle(raw,fallback){
  var lines=String(raw||"").replace(/\r\n?/g,"\n").split("\n"),i;
  for(i=0;i<lines.length;i++){
    var l=lines[i].trim();if(!l)continue;
    var m=/^#{1,2}\s+(.+)$/.exec(l);
    if(m)return {title:aiStripInline(m[1]),body:lines.slice(i+1).join("\n").replace(/^\s+/,"")};
    break;
  }
  return {title:fallback||"AI 备好的全文",body:String(raw||"")};
}
function aiIsDraft(raw,title){return /草稿/.test(String(title||""))||/^\s*(?:>\s*)?\*\*[^*\n]{0,12}(?:状态[：:]?\s*草稿|建议[^*\n]{0,12}正文)/m.test(String(raw||""));}
function aiExtractDraft(raw){
  var src=String(raw||"").replace(/\r\n?/g,"\n"),m=/\*\*建议[^*\n]{0,12}正文[：:]?\*\*\s*\n+([\s\S]+)$/.exec(src);
  var body=m?m[1]:"";
  if(!body&&aiIsDraft(src,"")){var sp=src.split(/\n-{3,}\s*\n/);if(sp.length>=2)body=sp.slice(1).join("\n\n").replace(/^\s*\*\*[^*\n]{0,16}\*\*\s*\n+/,"");}
  body=body.trim();
  if(!body)return "";
  return body.replace(/\n{3,}/g,"\n\n").replace(/^\s*[-*]\s+\*\*/gm,"• **").replace(/\*\*([^*]+)\*\*/g,"$1").replace(/`([^`]+)`/g,"$1").replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g,"$1 ($2)").trim();
}
function mdInline(s){
  var out="",str=String(s||""),toks=[];
  function keep(h){toks.push(h);return "\u0000"+(toks.length-1)+"\u0000";}
  str=esc(str);
  str=str.replace(/`([^`\n]+)`/g,function(_,c){return keep('<code class="md-ic">'+c+'</code>');});
  str=str.replace(/\[([^\]]+)\]\(([^)\n]+)\)/g,function(_,tx,url){
    var cleanUrl=url.trim().replace(/&amp;/g,"&");
    if(/^https?:\/\//i.test(cleanUrl))return keep('<a href="'+esc(cleanUrl)+'" target="_blank" rel="noopener noreferrer">'+tx+'</a>');
    if(/^file:\/\//i.test(cleanUrl)){
      var bn=cleanUrl;try{bn=decodeURIComponent(cleanUrl);}catch(e){}
      bn=bn.replace(/\/+$/,"").split("/").pop()||tx;
      return keep('<span class="md-file" title="'+esc(cleanUrl)+'">📎 '+tx+'</span>');
    }
    return keep('<span class="md-file">'+tx+'</span>');
  });
  str=str.replace(/\*\*([^*\n]+?)\*\*/g,"<strong>$1</strong>");
  str=str.replace(/__([^_\n]+?)__/g,"<strong>$1</strong>");
  str=str.replace(/(^|[^*\w])\*([^*\s][^*\n]*?)\*(?=[^*\w]|$)/g,"$1<em>$2</em>");
  out=str.replace(/\u0000(\d+)\u0000/g,function(_,k){return toks[+k]||"";});
  return out;
}
function mdSplitRow(line){
  var s=String(line||"").trim();
  if(s.charAt(0)==="|")s=s.slice(1);
  if(s.charAt(s.length-1)==="|")s=s.slice(0,-1);
  return s.split("|").map(function(c){return c.trim();});
}
function mdIsTblSep(line){
  var s=String(line||"").trim();
  return /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test(s);
}
function mdListIndent(line){
  var m=/^(\s*)/.exec(String(line||""));
  return m?m[1].replace(/\t/g,"  ").length:0;
}
function mdRenderList(lines,start){
  var first=lines[start],m=/^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(first);
  if(!m)return {html:"",next:start};
  var baseInd=mdListIndent(first),ordered=/^\d/.test(m[2]),tag=ordered?"ol":"ul",html="<"+tag+">",i=start;
  while(i<lines.length){
    var ln=lines[i];
    if(!ln.trim()){i++;if(i<lines.length&&/^\s*([-*+]|\d+[.)])\s+/.test(lines[i])&&mdListIndent(lines[i])===baseInd&&((/^\d/.test(/^\s*([-*+]|\d+[.)])/.exec(lines[i])[1]))===ordered))continue;break;}
    var lm=/^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(ln);
    if(!lm)break;
    var ind=mdListIndent(ln),ord=/^\d/.test(lm[2]);
    if(ind<baseInd)break;
    if(ind>baseInd){var sub=mdRenderList(lines,i);html=html.replace(/<\/li>$/,sub.html+"</li>");i=sub.next;continue;}
    if(ord!==ordered)break;
    var body=lm[3],j=i+1,parts=[mdInline(body)];
    while(j<lines.length&&lines[j].trim()&&!/^\s*([-*+]|\d+[.)])\s+/.test(lines[j])&&!/^\s*(#{1,6}\s|>|```|-{3,}$|\|)/.test(lines[j])&&mdListIndent(lines[j])>baseInd){
      parts.push(mdInline(lines[j].trim()));j++;
    }
    html+="<li>"+parts.join("<br>")+"</li>";
    i=j;
  }
  return {html:html+"</"+tag+">",next:i};
}
function mdToHtml(src){
  var lines=String(src||"").replace(/\r\n?/g,"\n").split("\n"),out=[],i=0,trunc="";
  while(i<lines.length){
    var ln=lines[i],tr=ln.trim();
    if(!tr){i++;continue;}
    if(/^（太长，后面的在结果文件里）$/.test(tr)){trunc=tr;i++;continue;}
    if(/^```/.test(tr)){
      var buf=[];i++;
      while(i<lines.length&&!/^```/.test(lines[i].trim())){buf.push(lines[i]);i++;}
      if(i<lines.length)i++;
      out.push('<pre class="md-code"><code>'+esc(buf.join("\n"))+'</code></pre>');continue;
    }
    if(/^(-{3,}|\*{3,}|_{3,})$/.test(tr)){out.push('<hr class="md-hr">');i++;continue;}
    var hm=/^(#{1,4})\s+(.+)$/.exec(tr);
    if(hm){var lv=hm[1].length;out.push('<h'+lv+'>'+mdInline(hm[2])+'</h'+lv+'>');i++;continue;}
    if(/^>\s?/.test(tr)){
      var qb=[];
      while(i<lines.length&&/^>\s?/.test(lines[i].trim())){qb.push(lines[i].trim().replace(/^>\s?/,""));i++;}
      out.push('<blockquote class="md-q">'+mdToHtml(qb.join("\n"))+'</blockquote>');continue;
    }
    if(tr.indexOf("|")>=0&&i+1<lines.length&&mdIsTblSep(lines[i+1])){
      var th=mdSplitRow(ln),rows=[];i+=2;
      while(i<lines.length&&lines[i].trim()&&lines[i].indexOf("|")>=0){rows.push(mdSplitRow(lines[i]));i++;}
      var colWrap=th.map(function(_,ci){var mx=String(th[ci]||"").length;rows.forEach(function(r){var v=String(r[ci]||"").length;if(v>mx)mx=v;});return mx>=12;});
      var tH='<div class="md-tblw"><table class="md-tbl"><thead><tr>'+th.map(function(c){return '<th>'+mdInline(c)+'</th>';}).join("")+'</tr></thead><tbody>';
      rows.forEach(function(r){tH+='<tr>'+th.map(function(_,ci){return '<td'+(colWrap[ci]?' class="md-wrap"':'')+'>'+mdInline(r[ci]||"")+'</td>';}).join("")+'</tr>';});
      out.push(tH+'</tbody></table></div>'+(th.length>=4?'<div class="md-tbl-hint">表格可左右滑动查看 →</div>':''));continue;
    }
    if(/^(\s*)([-*+]|\d+[.)])\s+/.test(ln)){var lr=mdRenderList(lines,i);out.push(lr.html);i=lr.next;continue;}
    var pb=[];
    while(i<lines.length&&lines[i].trim()&&!/^\s*(#{1,4}\s|>|```|(-{3,}|\*{3,}|_{3,})$|([-*+]|\d+[.)])\s+)/.test(lines[i])){
      if(lines[i].indexOf("|")>=0&&i+1<lines.length&&mdIsTblSep(lines[i+1]))break;
      if(/^（太长，后面的在结果文件里）$/.test(lines[i].trim()))break;
      pb.push(mdInline(lines[i].trim()));i++;
    }
    out.push('<p>'+pb.join("<br>")+'</p>');
  }
  if(trunc)out.push('<div class="md-trunc">'+esc(trunc)+'</div>');
  return out.join("");
}
var airEl=null,airCur=null;
function ensureAiReader(){
  if(airEl)return airEl;
  var d=document.createElement("div");d.id="ai-reader";d.hidden=true;
  d.setAttribute("role","dialog");d.setAttribute("aria-modal","true");d.setAttribute("aria-labelledby","air-title");
  d.innerHTML='<div class="air-sheet"><div class="air-bar"></div><div class="air-hd"><div class="air-hd-top"><div class="air-hd-t"><div class="air-kicker" id="air-kicker">AI 备好的内容</div><div class="air-title" id="air-title"></div></div><button type="button" class="air-act air-x" id="air-close" aria-label="关闭">×</button></div><div class="air-acts"><button type="button" class="air-act pri" id="air-copy-draft" hidden>复制正文</button><button type="button" class="air-act" id="air-copy">复制全文</button><span class="air-tip" id="air-tip"></span></div></div><div class="air-bd"><div class="air-md" id="air-body"></div></div></div>';
  document.body.appendChild(d);
  d.addEventListener("click",function(ev){if(ev.target===d)closeAiReader();});
  $("air-close").addEventListener("click",closeAiReader);
  $("air-copy").addEventListener("click",function(){if(airCur)copyAiText(airCur.raw,"已复制全文");});
  $("air-copy-draft").addEventListener("click",function(){if(airCur&&airCur.draft)copyAiText(airCur.draft,"已复制正文，可直接粘贴发送");});
  document.addEventListener("keydown",function(ev){if(ev.key==="Escape"&&airEl&&!airEl.hidden){ev.preventDefault();closeAiReader();}});
  airEl=d;return d;
}
function copyAiText(txt,okMsg){
  var s=String(txt||"");if(!s)return;
  function fallback(){
    var ta=document.createElement("textarea");ta.value=s;ta.setAttribute("readonly","");ta.style.cssText="position:fixed;top:-9999px;left:-9999px;opacity:0";
    document.body.appendChild(ta);ta.select();
    var ok=false;try{ok=document.execCommand("copy");}catch(e){}
    document.body.removeChild(ta);
    toast(ok?(okMsg||"已复制"):"复制失败，请长按正文选择复制",!ok);
  }
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(s).then(function(){toast(okMsg||"已复制");},fallback);
  }else fallback();
}
function openAiReader(idx){
  var rec=AITX[+idx];if(!rec)return;
  var d=ensureAiReader(),ex=aiExtractTitle(rec.text,rec.title),draft=aiExtractDraft(rec.text),isDr=!!draft||aiIsDraft(rec.text,ex.title);
  airCur={raw:rec.text,draft:draft};
  $("air-kicker").textContent=(isDr?"AI 备好的草稿":"AI 备好的全文")+" · "+aiLenLabel(rec.text);
  $("air-title").textContent=ex.title;
  $("air-body").innerHTML=mdToHtml(ex.body||rec.text);
  var db=$("air-copy-draft");if(db){db.hidden=!draft;}
  var tp=$("air-tip");if(tp){tp.textContent=draft?"已提取可发送正文":"支持排版阅读与复制";}
  d.hidden=false;document.documentElement.classList.add("air-lock");
  var bd=d.querySelector(".air-bd");if(bd)bd.scrollTop=0;
  try{if(window.dpTlHost&&window.dpTlHost.setOverlayOpen)window.dpTlHost.setOverlayOpen(true);}catch(e){}
  try{$("air-close").focus({preventScroll:true});}catch(e){}
}
function closeAiReader(){
  if(!airEl||airEl.hidden)return;
  airEl.hidden=true;airCur=null;document.documentElement.classList.remove("air-lock");
  try{if(window.dpTlHost&&window.dpTlHost.setOverlayOpen)window.dpTlHost.setOverlayOpen(false);}catch(e){}
}
window.dpOverlayOpen=function(){return !!(airEl&&!airEl.hidden);};
window.dpOverlayClose=function(){if(airEl&&!airEl.hidden){closeAiReader();return true;}return false;};
function renderMarks(){
  if(!CAN)return;
  AITX=[];
  var els=document.querySelectorAll(".stm[data-mi]"),i;
  for(i=0;i<els.length;i++){
    var el=els[i],m=MIS[+el.getAttribute("data-mi")];if(!m)continue;
    var it=TLFB.find(m.kind,m.text,m.who),st=it&&it.st,w=el.closest("[data-tkw]");
    var tg=m.td>=0?(stOf(TDS[m.td])||{}).tag:"";
    if(w){["done","drop","wait","sched"].forEach(function(c){w.classList.toggle("ls-"+c,!!st&&st.tone===c);});}
    var aiBtn="";
    if(st&&st.agent_text){
      var raw=String(st.agent_text),idx=AITX.length,isDr=aiIsDraft(raw,m.text);
      AITX.push({title:m.text||"AI 备好的全文",text:raw,ledgerId:st.id||""});
      aiBtn='<div class="aitx"><button type="button" class="aitx-btn" data-aitx="'+idx+'"><span class="aitx-ic">'+(isDr?"✎":"📄")+'</span><span>'+(isDr?"查看 AI 备好的草稿":"查看 AI 备好的全文")+'</span><span class="aitx-meta">'+esc(aiLenLabel(raw))+'</span></button></div>';
    }
    el.innerHTML=TLFB.marksHtml(it,{hideSt:!!(st&&st.by==="web"&&tg)})+aiBtn;    /* 本人刚在网页上标的，标签按钮那里已经写了，不重复；AI 办好的结果（AI 代办）弹窗全屏排版阅读 */
  }
}
function noteTodo(){      /* 这页有反馈还没被整理读过：没法知道指的哪几条，在待办上方提醒一句，免得以为没收到 */
  var host=$("s-todo"),old=$("fbpg"),t=TLFB.pageNote();
  if(old)old.parentNode.removeChild(old);
  if(!t||!host)return;
  var d=document.createElement("div");d.id="fbpg";d.className="fbpg";d.textContent=t;
  host.insertBefore(d,host.children[1]||null);
}
function onStatus(){refreshBatchBtns();renderAllTd();renderMarks();noteTodo();onRun();}
function openFoldTarget(id){var t=$(id);if(!t)return;if(t.tagName==="DETAILS")t.open=true;t.scrollIntoView({block:"start",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});}
function batchRemain(list){
  return (list||[]).filter(function(x){
    var s=(x.ledger_id&&FB.tags[x.ledger_id])||stOf({text:x.text,ledger_id:x.ledger_id});
    return !(s&&(s.tag==="已办"||s.tag==="不用做了"||s.status==="done"||s.status==="dropped"));
  });
}
function refreshBatchBtns(){
  var cb=document.querySelector('button[data-batch="close-all"]');
  if(cb){var cr=batchRemain(BATCH_CLOSE);cb.hidden=!cr.length;cb.textContent="全部确认普通项 ("+cr.length+")";}
  var sb=document.querySelector('button[data-batch="drop-stale"]');
  if(sb){var sr=batchRemain(BATCH_STALE);sb.hidden=!sr.length;sb.textContent="归档停滞旧账 ("+sr.length+")";}
}
function doBatch(kind,btn){
  var list=kind==="close-all"?batchRemain(BATCH_CLOSE):batchRemain(BATCH_STALE);
  if(!list.length){toast("没有需要批量处理的条目");refreshBatchBtns();return;}
  var msg=kind==="close-all"
    ?("确认把这 "+list.length+" 件普通事全部标为「已办」？（钱、承诺、账号类不会包含在内，后续可逐条撤销）")
    :("确认把这 "+list.length+" 件停滞≥7 天的旧账全部归档标为「不用做了」？（后续可逐条撤销）");
  if(!window.confirm(msg))return;
  if(btn)btn.disabled=true;
  var body={day:DAY,tag:kind==="close-all"?"已办":"不用做了",note:kind==="close-all"?"一键批量确认已办":"停滞超7天一键归档",
    items:list.map(function(x){return {ledger_id:x.ledger_id||"",text:x.text||"",who:x.who||""};}),page:TLFB.pageInfo()};
  postJ("/api/tag-batch",body,function(err,j){
    if(btn)btn.disabled=false;
    if(err){toast("批量处理失败："+err,true);return;}
    (j.results||[]).forEach(function(r){if(r&&r.ledger_id&&r.summary)FB.tags[r.ledger_id]=r.summary;});
    renderAllTd();refreshBatchBtns();
    toast("已批量处理 "+(j.count||list.length)+" 条");
    TLFB.load();
  });
}
/* 交反馈时一起记下的页面上下文：地址里的 #片段、展开了哪些块、当时看到哪一块（"th-T6" 是竖向时间图里的某件事，"hr-9" 是展开的小时） */
function pageCtx(){
  var open=[],i,els=document.querySelectorAll(".vp details[open]"),view="";
  for(i=0;i<els.length;i++){var vp=els[i].closest(".vp");if(vp&&vp.id&&open.indexOf(vp.id)<0)open.push(vp.id);}
  hrOpen.forEach(function(h){open.push("hr-"+h);});
  var vps=document.querySelectorAll(".vp[id]");
  for(i=0;i<vps.length;i++){var r=vps[i].getBoundingClientRect();if(r.bottom>80){view=vps[i].id;break;}}
  return {open:open,view:view};
}
function doTag(i,tag,note,extra){
  var t=TDS[i],s=stOf(t)||{};
  extra=extra||{};
  TDBUSY[i]=true;renderTd(i);
  var body={day:DAY,tag:tag,note:note||"",ledger_id:t.ledger_id||s.ledger_id||"",text:t.text,who:t.who,key:hkey(t.text),page:TLFB.pageInfo()};
  if(extra.remind_on)body.remind_on=extra.remind_on;
  if(extra.as_rule)body.as_rule=true;
  var isVote=tag==="同意建议"||tag==="不同意建议";
  if(isVote&&t.adv)body.advice={"do":t.adv["do"],verdict:t.adv.verdict,stage:t.adv.stage,judge_id:t.adv.judge_id};      /* 同意 / 不同意的是哪一条建议 */
  postJ("/api/tag",body,function(err,j){
    delete TDBUSY[i];
    if(err){renderTd(i);toast("没标上："+err,true);return;}
    FB.tags[j.ledger_id]=j.summary;
    if(tag==="写一句")TDEDIT[i]=false;
    renderAllTd();refreshBatchBtns();
    var okMsg=tag==="撤销"?"已撤销":(tag==="延后"?"已延后到 "+String(extra.remind_on||"").slice(5)+" 再提醒":(tag==="写一句"?(extra.as_rule?"已记下并标为长期规矩":"已记下这一句"):(isVote?"已记下：你"+(tag==="同意建议"?"同意":"不同意")+"这条建议":"已标为「"+tag+"」")));
    toast(okMsg);
    TLFB.load();
  });
}
function tdClick(ev){
  var ab=ev.target.closest?ev.target.closest("button[data-aitx]"):null;
  if(ab){ev.preventDefault();openAiReader(+ab.getAttribute("data-aitx"));return;}
  var pl=ev.target.closest?ev.target.closest(".act-pill[data-jump]"):null;
  if(pl){ev.preventDefault();openFoldTarget(pl.getAttribute("data-jump"));return;}
  var bb=ev.target.closest?ev.target.closest("button[data-batch]"):null;
  if(bb){ev.preventDefault();ev.stopPropagation();doBatch(bb.getAttribute("data-batch"),bb);return;}
  var b=ev.target.closest?ev.target.closest(".tgb button[data-tg]"):null;if(!b)return;
  var w=b.closest("[data-tkw]");if(!w)return;
  var i=+w.getAttribute("data-tkw"),a=b.getAttribute("data-tg");
  if(TDBUSY[i])return;
  if((a==="同意建议"||a==="不同意建议")&&voteOf(TDS[i],stOf(TDS[i]))===a){toast("已经记过「"+(a==="同意建议"?"同意":"不同意")+"」了；要改点另一个，要取消点撤销");return;}
  if(a==="更多"){TDMORE[i]=!TDMORE[i];renderTd(i);return;}
  if(a==="延后"){var dd=+b.getAttribute("data-days")||1;doTag(i,"延后","",{remind_on:addDays(todayStr(),dd)});return;}
  if(a==="写一句"){TDEDIT[i]=!TDEDIT[i];renderTd(i);return;}
  if(a==="保存"){var inp=w.querySelector('.tgnote input[type="text"]'),v=inp?inp.value.trim():"",rl=w.querySelector(".tg-rule");if(!v){toast("先写点什么",true);return;}doTag(i,"写一句",v,{as_rule:!!(rl&&rl.checked)});return;}
  doTag(i,a,"");
}
function bindTd(){
  document.addEventListener("click",tdClick);
  document.addEventListener("keydown",function(ev){
    if(ev.key==="Enter"&&!ev.isComposing&&ev.target&&ev.target.matches&&ev.target.matches('.tgnote input[type="text"]')){
      ev.preventDefault();var b=ev.target.parentNode.querySelector("button[data-tg=保存]");if(b)b.click();
    }
  });
}

/* 原话核对：qc = missing（原文里没找到这句）| partial（只找到大半），在条目文字下面写一行；找到的不标 */
function qcH(x){
  var q=x&&x.qc;if(q!=="missing"&&q!=="partial")return "";
  var qt=x.quote?'：「'+esc(x.quote)+'」':'';
  return q==="missing"?'<span class="qcx qm">✗ 原文里没找到这句'+qt+'</span>':'<span class="qcx qp">≈ 原文里只找到这句的大半'+qt+'</span>';
}
/* ---------- 这次整理的问题、没理解到的时段 ---------- */
var RUN=null,MISS=[],RUN_SIG=JSON.stringify([[],[],"",""]);
function mbTxt(m){return hm(m.s)+"–"+hm(m.e)+" 这段没理解到"+(m.why?"："+m.why:"");}
function buildRun(){
  var el=$("s-run");if(!el)return;
  var ps=(RUN&&Array.isArray(RUN.problems))?RUN.problems:[];
  if(!ps.length&&!MISS.length){el.innerHTML="";return;}
  var tag=RUN&&RUN.mode_zh?RUN.mode_zh+(RUN.published_at?" · "+String(RUN.published_at).slice(5,16).replace("T"," ")+" 发布":""):"";
  el.innerHTML='<details class="card runp" open><summary>这次整理的问题<span class="rn">'+(ps.length+MISS.length)+'</span>'+(tag?'<small>'+esc(tag)+'</small>':'')+'</summary><ul>'+
    ps.map(function(t){return '<li>'+esc(t)+'</li>';}).join("")+
    MISS.map(function(m){return '<li class="mbi">'+esc(mbTxt(m))+'</li>';}).join("")+'</ul></details>';
}
function placeMissVT(){      /* 竖向时间图（今天的事）里，在开始时刻的位置插一行；按每件事的 data-k（关键时刻的分钟数）排，零散的那件排在最后 */
  var vt=document.querySelector("#s-todo .vt");if(!vt)return;
  Array.prototype.forEach.call(vt.querySelectorAll(".vp.mbr"),function(n){n.parentNode.removeChild(n);});
  MISS.forEach(function(m,i){
    var k=Math.floor(m.s/60),ref=null,kids=vt.children,j,kk;
    for(j=0;j<kids.length;j++){kk=+kids[j].getAttribute("data-k");if(kids[j].classList.contains("vp")&&isFinite(kk)&&kk>k){ref=kids[j];break;}}
    var d=document.createElement("div");d.className="vp mbr";d.setAttribute("data-k",k);
    d.innerHTML='<div class="vtm">'+hm(m.s)+'</div><div class="vax"><i></i></div><div class="vbd"><div class="vh"><b>这段没理解到</b><span>'+hm(m.s)+'–'+hm(m.e)+'</span></div>'+(m.why?'<p class="vr">'+esc(m.why)+'</p>':'')+'</div>';
    vt.insertBefore(d,ref);
  });
}
function onRun(){
  var R=(TLFB.state&&TLFB.state.run)||null,ms=[];
  if(R&&Array.isArray(R.missing_blocks))R.missing_blocks.forEach(function(m){
    if(m&&typeof m==="object"&&isNum(m.s)&&isNum(m.e)&&m.e>m.s)ms.push({s:Math.max(0,m.s),e:Math.min(86400,m.e),why:String(m.why==null?"":m.why)});
  });
  ms.sort(function(a,b){return a.s-b.s||a.e-b.e;});
  var sig=JSON.stringify([R&&Array.isArray(R.problems)?R.problems:[],ms,R&&R.mode_zh||"",R&&R.published_at||""]);
  if(sig===RUN_SIG)return;      /* 没变就不重画（每 60 秒读一次状态） */
  RUN_SIG=sig;RUN=R;MISS=ms;
  buildRun();placeMissVT();
  if(EV.length&&$("chart")){buildLegend();drawChart();refresh();buildHours();}
}

/* ---------- 三皮肤切换（swiss 瑞士精工主默认 / aurora 液态极光 / pop 波普画报） ---------- */
var SKINS=[["swiss","精工"],["aurora","极光"],["pop","画报"]];
function normSkin(s){return s==="aurora"||s==="holo"?"aurora":s==="pop"?"pop":"swiss";}
function applySkin(s,save){
  s=normSkin(s);
  document.documentElement.setAttribute("data-skin",s);
  if(save){try{localStorage.setItem("dp-skin",s);}catch(e){}}
  Array.prototype.forEach.call(document.querySelectorAll(".sksw button[data-sk]"),function(b){var on=b.getAttribute("data-sk")===s;b.classList.toggle("on",on);b.setAttribute("aria-pressed",String(on));});
}
window.dpSetSkin=function(s){applySkin(s,true);};
(function(){
  if(/GlasscamApp\//.test(navigator.userAgent||""))document.body.classList.add("in-app");
  var q=/[?&]skin=(swiss|aurora|pop|holo|paper)/.exec(location.search||"");
  var saved="";try{saved=localStorage.getItem("dp-skin")||"";}catch(e){}
  applySkin((q&&q[1])||saved||"swiss",false);
})();
function skinBarHtml(){
  var cur=document.documentElement.getAttribute("data-skin")||"swiss";
  return '<span class="sksw" aria-label="切换皮肤">'+SKINS.map(function(x){return '<button type="button" data-sk="'+x[0]+'" aria-pressed="'+(x[0]===cur)+'"'+(x[0]===cur?' class="on"':'')+'>'+x[1]+'</button>';}).join("")+'</span>';
}
document.addEventListener("click",function(ev){
  var b=ev.target&&ev.target.closest?ev.target.closest(".sksw button[data-sk]"):null;
  if(b)applySkin(b.getAttribute("data-sk"),true);
});

/* ---------- 页头（今日脉搏卡 + 24h 节律点阵 + 锚点快切） ---------- */
function rhythmHtml(){
  if(!EV.length)return "";
  var c=new Array(24);for(var i=0;i<24;i++)c[i]=0;
  EV.forEach(function(e){if(e.imp===0||e.kind==="stay")return;var h=Math.max(0,Math.min(23,Math.floor(e.s/3600)));c[h]+=(e.imp>=2?2:1);});
  var mx=0;for(var j=0;j<24;j++)if(c[j]>mx)mx=c[j];
  var bars="";
  for(var k=0;k<24;k++){
    var pct=c[k]===0?16:Math.round(24+(c[k]/(mx||1))*76);
    var cls=c[k]===0?"":(mx>0&&c[k]>=mx*0.8?"pk":"on");
    var op=c[k]===0?0.55:(0.42+0.58*(c[k]/(mx||1))).toFixed(2);
    var label="定位到 "+("0"+k).slice(-2)+":00";
    bars+='<button type="button" data-rh="'+k+'" aria-label="'+label+'" title="'+label+'"><i class="'+cls+'" style="height:'+pct+'%;opacity:'+op+'"></i></button>';
  }
  return '<div class="rhythm" role="group" aria-label="按小时定位到泳道图">'+bars+'</div><div class="rhythm-x"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div>';
}
function buildTop(){
  var nav='<div class="top-nav">';
  if(NAV.prev)nav+='<a class="navbtn" href="'+esc(NAV.prev)+'.html">‹ '+esc(NAV.prev.slice(5))+'</a>';
  nav+='<a class="navbtn" href="index.html">总览</a>';
  if(NAV.messages)nav+='<a class="navbtn" href="'+esc(NAV.messages)+'">消息</a>';
  if(NAV.next)nav+='<a class="navbtn" href="'+esc(NAV.next)+'.html">'+esc(NAV.next.slice(5))+' ›</a>';
  nav+=skinBarHtml()+'</div>';
  var m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(DAY);
  var dtxt=m?(+m[2])+"月"+(+m[3])+"日":esc(DAY||"未知日期");
  var date='<div class="date"><span class="d">'+dtxt+'</span><span class="wk">'+esc(P.weekday||"")+'</span>'+(m?'<span class="yr">'+m[1]+' 年</span>':'')+'</div>';
  var ms=[];
  if(isNum(SUM.steps))ms.push('<span><b>'+esc(SUM.steps.toLocaleString("en-US"))+'</b> 步</span>');
  if(isNum(SUM.screen_min))ms.push('<span>亮屏 <b>'+esc(fmtMin(SUM.screen_min))+'</b></span>');
  if(isNum(SUM.speech_min))ms.push('<span>人声 <b>'+esc(fmtMin(SUM.speech_min))+'</b></span>');
  if(isNum(SUM.places))ms.push('<span>去过 <b>'+esc(SUM.places)+' 处</b></span>');
  if(isNum(SUM.calls)&&SUM.calls>0)ms.push('<span>通话 <b>'+esc(SUM.calls)+'</b></span>');
  if(isNum(SUM.unlocks))ms.push('<span>解锁 <b>'+esc(SUM.unlocks)+' 次</b></span>');
  if(isNum(SUM.notify_kept))ms.push('<span>通知 <b>'+esc(SUM.notify_kept)+' 条</b></span>');
  var hl=D.headline?String(D.headline).trim():"";
  var thN=Array.isArray(D.threads)?D.threads.filter(function(t){return t&&t.title&&t.id!=="T0";}).length:0;
  var pulse='<div class="card pulse-card"><div class="pulse-kicker">这一天'+(thN?' · '+thN+' 件事':'')+'</div>'+
    (hl?'<div class="pulse-hl">'+esc(hl)+'</div>':'')+'<div id="reading-jumps"></div>'+rhythmHtml()+
    (ms.length?'<div class="pulse-meta">'+ms.join("")+'</div>':'')+'</div>';
  if(!EV.length&&!hl&&!thN&&!ms.length)pulse="";
  var qh="";
  if(NAV.prev)qh+='<a class="qn-day" href="'+esc(NAV.prev)+'.html">‹ '+esc(NAV.prev.slice(5))+'</a>';
  qh+='<a href="#s-todo" data-sec="s-todo">今天的事</a><a href="#s-led" data-sec="s-led">挂着的事</a><a href="#s-chart" data-sec="s-chart">泳道图</a><a href="#s-hours" data-sec="s-hours">分小时</a>';
  if(NAV.next)qh+='<a class="qn-day" href="'+esc(NAV.next)+'.html">'+esc(NAV.next.slice(5))+' ›</a>';
  var un=Array.isArray(SUM.unnamed_places)?SUM.unnamed_places.filter(function(u){return u&&typeof u==="object";}):[],uh="";
  if(un.length){
    uh='<div class="unnamed">这些地方还没命名：'+un.slice(0,4).map(function(u){
      var ll=(isNum(u.lat)&&isNum(u.lon))?u.lat+", "+u.lon:"";
      return '<span title="'+esc(ll)+'">'+esc(u.guess||"某处")+(isNum(u.minutes)?'（停了 '+fmtMin(u.minutes)+'）':'')+'</span>';
    }).join("、")+(un.length>4?" 等 "+un.length+" 处":"")+'——告诉我这是哪里，我记进去</div>';
  }
  $("top").innerHTML=nav+date+pulse;
  var qn=$("qnav");if(qn)qn.innerHTML=qh;
  var su=$("s-unnamed");if(su)su.innerHTML=uh;
  var bp=$("bot-pager");
  if(bp){
    bp.innerHTML=(NAV.prev?'<a href="'+esc(NAV.prev)+'.html">‹ '+esc(NAV.prev.slice(5))+'</a>':'<span></span>')+
      '<a class="mid" href="index.html">返回总览</a>'+
      (NAV.next?'<a href="'+esc(NAV.next)+'.html">'+esc(NAV.next.slice(5))+' ›</a>':'<span></span>');
  }
  var fb=$("s-fb");
  if(fb&&!TLFB.CAN)$("top").querySelector(".date").appendChild(fb);
  var hours=$("top").querySelectorAll(".rhythm button");
  Array.prototype.forEach.call(hours,function(b,index){
    b.tabIndex=index===0?0:-1;
    b.addEventListener("keydown",function(ev){
      var keys={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:23};
      if(!Object.prototype.hasOwnProperty.call(keys,ev.key))return;
      ev.preventDefault();
      var target=hours[(keys[ev.key]+24)%24];
      b.tabIndex=-1;target.tabIndex=0;target.focus();
    });
  });
  $("top").addEventListener("click",function(ev){
    var b=ev.target&&ev.target.closest?ev.target.closest(".rhythm [data-rh]"):null;
    if(!b)return;
    var h=+b.getAttribute("data-rh");
    if(!$("chartcard"))return;
    st.sel=null;st.core=null;st.hov=null;st.hour=h;
    setZoom(Math.min(st.zoom,6),h*3600+1800);
    scrollToChart(false);
  });
}
// 只索引时间线上已展示的原文。折叠项、代办和反馈按钮不复制，也不重新编号。
function buildReadingJumps(){
  var host=$("reading-jumps"),root=$("s-todo");
  if(!host||!root)return;
  var nav=document.createElement("div"),list=document.createElement("div");
  nav.className="pulse-links";list.className="pulse-list";list.id="reading-list";list.hidden=true;
  [["dec","决定"],["tdo","待办"],["qs","要确认"]].forEach(function(group){
    var rows=root.querySelectorAll(".vp .vtags .vtag."+group[0]);
    if(!rows.length)return;
    var toggle=document.createElement("button"),count=document.createElement("b");
    toggle.type="button";toggle.textContent=group[1]+" ";count.textContent=rows.length;
    toggle.appendChild(count);toggle.setAttribute("aria-controls",list.id);toggle.setAttribute("aria-expanded","false");
    toggle.addEventListener("click",function(){
      var opening=toggle.getAttribute("aria-expanded")!=="true";
      Array.prototype.forEach.call(nav.children,function(button){
        button.setAttribute("aria-expanded",String(opening&&button===toggle));
      });
      list.textContent="";list.hidden=!opening;
      if(!opening)return;
      Array.prototype.forEach.call(rows,function(row){
        var item=document.createElement("button"),time=document.createElement("time");
        item.type="button";time.textContent=row.closest(".vp").querySelector(".vtm").textContent;
        item.appendChild(time);
        var body=row.querySelector(".tx").cloneNode(true);
        Array.prototype.forEach.call(body.querySelectorAll(".why,.rfb"),function(el){el.remove();});
        item.appendChild(document.createTextNode(body.textContent.trim()));
        item.addEventListener("click",function(){
          row.tabIndex=-1;row.focus({preventScroll:true});
          row.scrollIntoView({block:"center",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});
        });
        list.appendChild(item);
      });
      list.scrollTop=0;
    });
    nav.appendChild(toggle);
  });
  if(nav.children.length){host.appendChild(nav);host.appendChild(list);}
}

function bindNavUX(){
  var qn=$("qnav"),btt=$("btt");
  if(qn){
    Array.prototype.forEach.call(qn.querySelectorAll("a[data-sec]"),function(a){
      var id=a.getAttribute("data-sec"),t=$(id);
      if(!t||!t.innerHTML.trim())a.style.display="none";
      else a.addEventListener("click",function(ev){if(t.tagName==="DETAILS"){ev.preventDefault();openFoldTarget(id);}});
    });
  }
  function onScroll(){
    if(btt)btt.classList.toggle("show",window.scrollY>720);
    if(!qn)return;
    var links=Array.prototype.slice.call(qn.querySelectorAll("a[data-sec]")).filter(function(a){return a.style.display!=="none";});
    var active=links[0]||null;
    for(var i=0;i<links.length;i++){
      var t=$(links[i].getAttribute("data-sec"));
      if(t&&t.getBoundingClientRect().top<=96)active=links[i];
    }
    links.forEach(function(a){a.classList.toggle("is-on",a===active);});
  }
  window.addEventListener("scroll",onScroll,{passive:true});
  onScroll();
  if(btt)btt.addEventListener("click",function(){window.scrollTo({top:0,behavior:"smooth"});});
}

/* ---------- 这一天 ---------- */
function appUsage(){
  var cat={},app={},tot=0;
  EV.forEach(function(e){if(e.kind!=="app")return;var d=e.e-e.s,c=e.cat||"其他";cat[c]=(cat[c]||0)+d;app[e.title]=(app[e.title]||0)+d;tot+=d;});
  return {cat:cat,app:app,tot:tot};
}
function autoLine(){
  var bits=[],u=appUsage();
  if(isNum(SUM.screen_min))bits.push("手机亮屏 "+fmtMin(SUM.screen_min));
  var top=Object.keys(u.app).sort(function(a,b){return u.app[b]-u.app[a];}).slice(0,3);
  if(top.length)bits.push("用得最多的是"+top.join("、"));
  var pl=[];EV.forEach(function(e){if(e.kind==="stay"&&e.title&&pl.indexOf(e.title)<0)pl.push(e.title);});
  if(pl.length)bits.push("待过"+pl.slice(0,3).join("、")+(pl.length>3?"等 "+pl.length+" 处":""));
  var cs=[];if(isNum(SUM.calls)&&SUM.calls>0)cs.push(SUM.calls+" 次通话");if(isNum(SUM.sms)&&SUM.sms>0)cs.push(SUM.sms+" 条短信");
  if(cs.length)bits.push(cs.join("、"));
  return bits.length?bits.join("；")+"。":"";
}
/* ---------- 竖向时间图（综合判断，新格式）：events 文件里有 threads 才画，替换下面的「决定和待办」两张卡。按 anchor（关键时刻）排，不按开始时间排 ---------- */
function vtMin(x){var m=/(\d{1,2}):(\d{2})/.exec(x||"");return m?(+m[1])*60+(+m[2]):null;}
function vtKey(t){var a=vtMin(t.anchor);if(a===null)a=vtMin(t.time);return a===null?1e9:a;}
function vtAnch(t){var a=/(\d{1,2}):(\d{2})/.exec(t.anchor||"")||/(\d{1,2}):(\d{2})/.exec(t.time||"");return a?(("0"+a[1]).slice(-2)+":"+a[2]):"";}
function vtCut(s,n){s=String(s||"");return s.length>n?s.slice(0,n)+"…":s;}
/* ---------- AI 替你办 / 在等别人（AI 代办，开关 agent_todo；事件文件的 agent 是数组才有这两块：研判给了每条待办 owner） ---------- */
var AIK={"查资料":"查资料","起草":"起草","准备":"准备","提醒":"提醒","发消息":"发消息","微信跟进":"发消息"};      /* 做法 → 页面上的叫法；微信跟进是旧数据的叫法 */
function aiGroup(x){var j=Array.isArray(D.agent)?judgeOf(x):null,o=j?jstr(j.owner):"";if(o!=="AI"&&x&&jstr(x.kind)==="等对方")o="对方";return o==="AI"||o==="对方"?o:"";}      /* 这条待办是 AI 办、对方办，还是本人办（空）；标了 [等对方] 的一律归对方（「在等别人」一节），不管 AI 代办开没开（2026-12-06） */
function aiDetail(a){      /* 一行说清 AI 要做什么：对外发消息的写清发给谁、发什么、点同意才发 */
  a=(a&&typeof a==="object"&&!Array.isArray(a))?a:{};var k=jstr(a.kind),h="";
  if(AIK[k]==="发消息")h='要发给 <b>'+esc(jstr(a.to))+'</b>（'+esc(jstr(a.channel)||"微信")+(jstr(a.when)?'，'+esc(jdDay(a.when))+' 发':'')+'）：「'+esc(jstr(a.message))+'」'+(jstr(a.skip_if)?'<br>不用发的情况：'+esc(jstr(a.skip_if)):'')+'<br>点「同意建议」才会发，AI 不会自己发。';
  else if(k==="查资料")h='AI 来查：'+esc(jstr(a.question))+(jstr(a.scope)?'（范围：'+esc(jstr(a.scope))+'）':'');
  else if(k==="起草")h='AI 来起草：'+esc(jstr(a.what))+(jstr(a.for_whom)?'（给 '+esc(jstr(a.for_whom))+'）':'')+'；草稿给你自己用，不会发出去';
  else if(k==="准备")h='AI 来备：'+esc(jstr(a.what))+'；备好后你自己用';
  else if(k==="提醒")h=esc(jdDay(a.when))+' 提醒你：'+esc(jstr(a.text));
  return h?'<div class="ai-d">'+h+'</div>':"";
}
function aiHtml(){
  var arr=(Array.isArray(D.agent)?D.agent:[]).filter(function(x){return x&&typeof x==="object"&&jstr(x.text)&&x.action&&typeof x.action==="object"&&!Array.isArray(x.action);});
  if(!arr.length)return "";
  var outN=0;
  var rows=arr.map(function(x,i){
    var a=x.action,k=jstr(a.kind),out=AIK[k]==="发消息",who=x.who&&x.who!=="本人"?'<span class="who">'+esc(x.who)+'：</span>':"";
    if(out)outN++;
    var x2={text:x.text,who:x.who,ledger_id:x.ledger_id,judge:x.judge||{}};
    var head='<div class="ldh"><span class="jb '+(out?'jb-send':'jb-ai')+'">'+esc(AIK[k]||k)+'</span><span class="tx">'+who+esc(x.text)+'</span>'+rfBtn({kind:"待办",short:x.text,text:x.text,thread:"AI 替你办",n:i+1})+'</div>';
    return '<div class="ldi">'+tdW(x2,head,aiDetail(a)+jdHtml(x2,{noBadge:true}))+'</div>';
  }).join("");
  var sum='AI 替你办 · 共 '+arr.length+' 件'+(outN?'（'+outN+' 件对外待你同意）':'（不对外的 AI 直接办）');
  return '<details class="sec-fold" id="s-ai"'+(outN?' open':'')+'><summary><span class="sf-t">AI 替你办</span><span class="sf-s">'+esc(sum)+'</span>'+(outN?'<span class="jb jb-send">'+outN+' 待同意</span>':'')+'<span class="sf-chev">▸</span></summary><div class="card ledc">'+rows+'</div></details>';
}
/* ---------- 我看已经办完了（待确认关账，开关 close_review；事件文件有 close_review 才画）：等你确认的，和这一轮自动关了的（点「撤销」走原来的撤销，改回来） ---------- */
function closeHtml(){
  BATCH_CLOSE=[];
  var C=D.close_review;if(!C||typeof C!=="object")return "";
  var rows=Array.isArray(C.rows)?C.rows:[],auto=Array.isArray(C.auto)?C.auto:[];
  if(!rows.length&&!auto.length)return "";
  BATCH_CLOSE=rows.filter(function(x){return x&&!x.kind_zh;}).map(function(x){return {ledger_id:String(x.ledger_id||""),text:String(x.text||""),who:String(x.who||"")};});
  var basis=function(t){return '<div class="jd jd-done"><div class="jd-l"><b>依据：</b>'+esc(t)+'</div></div>';};
  var rh=rows.map(function(x){
    var who=x.who&&x.who!=="本人"?'<span class="who">'+esc(x.who)+'：</span>':"";
    var head='<div class="ldh"><span class="jb jb-done">'+esc(String(x.n))+'</span>'+(x.kind_zh?'<span class="jb jb-close">'+esc(x.kind_zh)+'，不自动关</span>':'')+'<span class="tx">'+who+esc(x.text)+'</span>'+rfBtn({kind:"挂着的事",short:x.text,text:x.text,lid:x.ledger_id})+'</div>';
    return '<div class="ldi">'+tdW({text:x.text,who:x.who,ledger_id:x.ledger_id},head,basis(x.basis||"（没有记下依据）"),true)+'</div>';
  }).join("");
  var ah=auto.map(function(x){
    var head='<div class="ldh"><span class="jb jb-done">自动关了</span><span class="tx">'+esc(x.text)+'</span>'+rfBtn({kind:"挂着的事",short:x.text,text:x.text,lid:x.ledger_id})+'</div>';
    return '<div class="ldi">'+tdW({text:x.text,who:"",ledger_id:x.ledger_id},head,basis((x.basis||x.how||"")+(x.how&&x.how!=="直接证据"&&x.basis?"（"+x.how+"）":"")),true)+'</div>';
  }).join("");
  var bbtn=(CAN&&BATCH_CLOSE.length)?'<button type="button" class="batch-btn" data-batch="close-all">全部确认普通项 ('+BATCH_CLOSE.length+')</button>':"";
  var desc='等你确认 '+rows.length+' 件'+(auto.length?'；自动关了 '+auto.length+' 件，点「撤销」能改回来':'');
  return '<details class="sec-fold" id="s-close"'+(rows.length?' open':'')+'><summary><span class="sf-t">我看已经办完了</span><span class="sf-s">'+esc(desc)+'</span>'+bbtn+'<span class="sf-chev">▸</span></summary><div class="card ledc">'+rh+ah+'</div></details>';
}
function waitHtml(list){      /* 在等别人：放出的、研判说球在对方手里的待办 */
  var arr=list.filter(function(x){return aiGroup(x)==="对方";});
  if(!arr.length)return "";
  var rows=arr.map(function(x,i){
    var who=x.who&&x.who!=="本人"?'<span class="who">'+esc(x.who)+'：</span>':"";
    var head='<div class="ldh"><span class="jb jb-wait">等对方</span><span class="tx">'+who+esc(x.text)+'</span>'+rfBtn({kind:"待办",short:(x.who&&x.who!=="本人"?x.who+"：":"")+x.text,text:x.text,thread:"在等别人",n:i+1})+'</div>';
    return '<div class="ldi">'+tdW(x,head,jdHtml(x,{noBadge:true}))+'</div>';
  }).join("");
  return '<details class="sec-fold" id="s-wait"><summary><span class="sf-t">在等别人</span><span class="sf-s">共 '+arr.length+' 件；球在对方手里，你现在不用动</span><span class="sf-chev">▸</span></summary><div class="card ledc">'+rows+'</div></details>';
}
/* ---------- 挂着的事（账本里被研判过的事项；events 文件 ledger 里有 judge 的才嵌进页面，一条都没有就不出这一块）：还剩、等对方的在前，了结、该关的在后 ---------- */
var LD_ORD={"还剩":0,"等对方":1,"该关":2,"本人已回复":3,"已了结":4};
function ledgerHtml(){
  BATCH_STALE=[];
  var arr=(Array.isArray(D.ledger)?D.ledger:[]).filter(function(x){return x&&typeof x==="object"&&jstr(x.text)&&judgeOf(x);});
  if(!arr.length)return "";
  var ord=function(x){var o=LD_ORD[jstr(x.judge.stage)];return o==null?5:o;};
  var lidOf=function(x){return String(x.ledger_id||x.judge.id||"");};
  var isDup=function(x){var l=lidOf(x);return !!(l&&SHOWN_LIDS&&SHOWN_LIDS[l]);};
  arr=arr.map(function(x,i){return {x:x,i:i};}).sort(function(a,b){
    var oa=ord(a.x),ob=ord(b.x);
    if(oa!==ob)return oa-ob;
    var da=isDup(a.x)?1:0,db=isDup(b.x)?1:0;
    if(da!==db)return da-db;
    return a.i-b.i;
  }).map(function(o){return o.x;});
  var open=arr.filter(function(x){return ord(x)<=1;}).length;
  var staleN=0;
  var rows=arr.map(function(x){
    var j=x.judge,stage=jstr(j.stage),sc=STGC[stage]||"";
    var who=x.who&&x.who!=="本人"?'<span class="who">'+esc(x.who)+'：</span>':"";
    var lid=lidOf(x),age=lidAge(lid,DAY),isStale=(age>=7&&ord(x)<=1),dup=isDup(x);
    if(isStale){staleN++;BATCH_STALE.push({ledger_id:lid,text:String(x.text||""),who:String(x.who||"")});}
    var badges=(stage?'<span class="jb'+(sc?' jb-'+sc:'')+'">'+esc(stage)+'</span>':'')
      +(isStale?'<span class="jb jb-stale">停滞 '+age+' 天 · 建议归档</span>':'')
      +(dup?'<span class="jb jb-today">今日已列</span>':'');
    var head='<div class="ldh">'+badges+'<span class="tx">'+who+esc(x.text)+'</span>'+rfBtn({kind:"挂着的事",short:x.text,text:(x.who&&x.who!=="本人"?x.who+"：":"")+x.text,lid:lid})+'</div>';
    return '<div class="ldi"'+(isStale?' data-stale="1"':'')+'>'+tdW({text:x.text,who:x.who,ledger_id:lid,judge:j},head,jdHtml(x,{noBadge:true}),true)+'</div>';
  });
  var body=rows.length>5?(rows.slice(0,5).join("")+'<details class="led-more"><summary>展开其余 '+(rows.length-5)+' 件挂着的事 ▾</summary>'+rows.slice(5).join("")+'</details>'):rows.join("");
  var bbtn=(CAN&&staleN)?'<button type="button" class="batch-btn is-warn" data-batch="drop-stale">归档停滞旧账 ('+staleN+')</button>':"";
  var desc='共 '+arr.length+' 件，还剩或在等 '+open+' 件'+(staleN?' · 停滞≥7天 '+staleN+' 件':'');
  return '<details class="sec-fold" id="s-led"><summary><span class="sf-t">挂着的事</span><span class="sf-s">'+esc(desc)+'</span>'+bbtn+'<span class="sf-chev">▸</span></summary><div class="card ledc">'+body+'</div></details>';
}
function actBarHtml(aiArr,waitList,closeObj,ledArr){
  var pills=[];
  if(aiArr.length){
    var outN=aiArr.filter(function(x){return x&&x.action&&AIK[jstr(x.action.kind)]==="发消息";}).length;
    pills.push('<button type="button" class="act-pill'+(outN?' is-hi':'')+'" data-jump="s-ai">AI 代办<span class="n">'+aiArr.length+'</span></button>');
  }
  if(waitList.length)pills.push('<button type="button" class="act-pill" data-jump="s-wait">等对方<span class="n">'+waitList.length+'</span></button>');
  if(closeObj){
    var cr=(Array.isArray(closeObj.rows)?closeObj.rows:[]).length;
    var ca=(Array.isArray(closeObj.auto)?closeObj.auto:[]).length;
    if(cr||ca)pills.push('<button type="button" class="act-pill'+(cr?' is-hi':'')+'" data-jump="s-close">待关账<span class="n">'+(cr||ca)+'</span></button>');
  }
  if(ledArr.length){
    var stN=ledArr.filter(function(x){var o=LD_ORD[jstr(x.judge.stage)];return (o==null?5:o)<=1&&lidAge(String(x.ledger_id||x.judge.id||""),DAY)>=7;}).length;
    pills.push('<button type="button" class="act-pill'+(stN?' is-warn':'')+'" data-jump="s-led">挂账<span class="n">'+ledArr.length+'</span></button>');
  }
  return pills.length?'<div class="act-bar" aria-label="后台事项快跳">'+pills.join("")+'</div>':"";
}
function buildVT(){
  var TH=Array.isArray(D.threads)?D.threads.filter(function(t){return t&&typeof t==="object"&&t.title;}):[];
  if(!TH.length)return false;
  var el=$("s-todo"),SH=D.shown&&typeof D.shown==="object"?D.shown:{},FD=D.folded&&typeof D.folded==="object"?D.folded:{};
  var arr=function(x){return Array.isArray(x)?x.filter(function(i){return i&&typeof i==="object";}):[];};
  var sd=arr(SH.decisions),st=arr(SH.todos),sq=arr(SH.questions),fd=arr(FD.decisions),ft=arr(FD.todos);
  TH=TH.slice().sort(function(a,b){var ka=a.id==="T0"?1:0,kb=b.id==="T0"?1:0;return ka-kb||vtKey(a)-vtKey(b);});
  var nFold=fd.length+ft.length,nMain=TH.filter(function(t){return t.level==="main"&&t.id!=="T0";}).length;
  var mine=function(list,t){return list.filter(function(x){return x.thread===t.id;});};
  var head='<div class="vt-head"><div class="hl">'+esc(D.headline||"")+'</div><div class="st"><span>'+TH.filter(function(t){return t.id!=="T0";}).length+' 件事（主要 '+nMain+'）</span><span>放出 决定 '+sd.length+' · 待办 '+st.length+(sq.length?' · 要确认 '+sq.length:'')+'</span><span>已折叠 '+nFold+' 条</span>'+
    '<span class="lg2"><i class="m"></i>主要</span><span class="lg2"><i class="n"></i>次要</span><span class="lg2"><i class="r"></i>日常</span></div></div>';
  var pts=TH.map(function(t){
    var lv=t.level==="main"||t.level==="routine"?t.level:"minor",isZ=t.id==="T0";
    var who=String(t.who||"").replace(/^和/,"").trim();
    var meta=[t.time,t.place,who?"和"+who:""].filter(Boolean).join(" · ");
    var tmH='<div class="vtm">'+(isZ?'零散':esc(vtAnch(t)))+'</div><div class="vax"><i></i></div>';
    var thH=rfBtn({kind:"事件",short:t.title,text:t.title+(t.result?"："+t.result:""),thread:""});      // 这件事的标题旁边的「引」
    if(lv==="routine"){      // 日常：只占一行灰字
      return '<div class="vp routine" id="th-'+esc(t.id)+'" data-k="'+vtKey(t)+'">'+tmH+'<div class="vbd"><div class="vh"><b>'+esc(t.title)+'</b><span>'+esc(meta)+' · 每天固定</span>'+thH+'</div></div></div>';
    }
    var TT=isZ?"零散":t.title,cn={"决定":0,"待办":0,"问题":0};      // 「引」的标签里写这件事的标题和同类条目的序号（放出的在前、折叠的接着往下数，和页面上从上到下一致）
    var rf=function(kind,text){cn[kind]++;return rfBtn({kind:kind,short:text,text:text,thread:TT,n:cn[kind]});};
    var steps=arr(t.steps).filter(function(s){return s.text;});
    var stepsH=steps.length?'<ul class="vsteps">'+steps.map(function(s){return '<li><time>'+esc(s.time||"")+'</time><span>'+esc(s.text)+'</span></li>';}).join("")+'</ul>':"";
    var dH=mine(sd,t).map(function(d){return '<div class="vtag dec" title="'+esc(d.text)+'"><span class="tg">决定</span><span class="tx">'+esc(d.text)+qcH(d)+'</span>'+rf("决定",d.text)+'</div>'+stm("决定",d.text);}).join("");
    var tH=mine(st,t).filter(function(x){return !aiGroup(x);}).map(function(x){
      var who2=x.who&&x.who!=="本人"?'<span class="who">'+esc(x.who)+'：</span>':"";
      return tdW(x,'<div class="vtag tdo" title="'+esc(x.text)+'"><span class="tg">'+esc(x.kind||"待办")+'</span><span class="tx">'+who2+esc(x.text)+((x.when&&x.when!=="未定")?'<span class="w">⏰ '+esc(x.when)+'</span>':"")+qcH(x)+'</span>'+rf("待办",(x.who&&x.who!=="本人"?x.who+"：":"")+x.text)+'</div>',jdHtml(x));}).join("");
    var qH=mine(sq,t).map(function(q){return '<div class="vtag qs"><span class="tg">要确认</span><span class="tx">'+esc(q.q)+(q.guess?'<span class="why">我猜：'+esc(q.guess)+'</span>':"")+(q.why?'<span class="why">答案会改变：'+esc(q.why)+'</span>':"")+'</span>'+rf("问题",q.q)+'</div>'+stm("问题",q.q);}).join("");
    var fl=mine(fd,t).map(function(d){return '<li><span class="tg">决定</span><span><span>'+esc(d.text)+'</span>'+qcH(d)+'<em>折叠原因：'+esc(d.fold_reason||"")+'</em>'+stm("决定",d.text)+'</span>'+rf("决定",d.text)+'</li>';}).concat(
           mine(ft,t).map(function(x){var ti=tdReg(x);return '<li data-tkw="'+ti+'"><span class="tg">'+esc(x.kind||"待办")+(x.status==="待确认"?'·待确认':'')+'</span><span><span class="tx">'+(x.who&&x.who!=="本人"?esc(x.who)+'：':"")+esc(x.text)+'</span>'+qcH(x)+'<em>折叠原因：'+esc(x.fold_reason||"")+'</em>'+jdHtml(x)+'<div class="tgb"></div>'+stm("待办",x.text,x.who,ti)+'</span>'+rf("待办",(x.who&&x.who!=="本人"?x.who+"：":"")+x.text)+'</li>';}));
    var foldH=fl.length?'<details class="vfold"><summary>已折叠 '+fl.length+' 条</summary><ul>'+fl.join("")+'</ul></details>':"";
    var ids=Array.isArray(t.ids)?t.ids.filter(function(i){return byId.get(i);}).slice(0,3):[];
    var chH=ids.length?'<div class="vc">'+ids.map(function(i){return chipHtml(i,null,12);}).join("")+'</div>':"";
    var inner=(t.summary?'<p class="vs">'+esc(t.summary)+'</p>':"")+stepsH+foldH+chH;
    var moreH=inner?'<details class="vmore"><summary>经过和细节'+(steps.length?' · '+steps.length+' 步':'')+(fl.length?' · 折叠 '+fl.length:'')+'</summary>'+inner+'</details>':"";
    return '<div class="vp '+lv+'" id="th-'+esc(t.id)+'" data-k="'+vtKey(t)+'">'+tmH+'<div class="vbd">'+
      '<div class="vh"><b>'+esc(t.title)+'</b>'+thH+'</div>'+(meta?'<div class="vm">'+esc(meta)+'</div>':'')+(t.result?'<p class="vr">'+esc(t.result)+'</p>':'')+
      (dH||tH||qH?'<div class="vtags">'+dH+tH+qH+'</div>':'')+moreH+'</div></div>';
  }).join("");
  SHOWN_LIDS={};
  st.forEach(function(x){if(!aiGroup(x)&&x.ledger_id)SHOWN_LIDS[String(x.ledger_id)]=1;});
  var aiArr=(Array.isArray(D.agent)?D.agent:[]).filter(function(x){return x&&typeof x==="object"&&jstr(x.text)&&x.action&&typeof x.action==="object"&&!Array.isArray(x.action);});
  var wtArr=st.filter(function(x){return aiGroup(x)==="对方";});
  var ledArr=(Array.isArray(D.ledger)?D.ledger:[]).filter(function(x){return x&&typeof x==="object"&&jstr(x.text)&&judgeOf(x);});
  var bar=actBarHtml(aiArr,wtArr,D.close_review,ledArr);
  el.innerHTML='<h2 class="sec">今天的事 <small>实心点是重点，空心点是次要的事，灰字是日常</small></h2><div class="card vtc">'+head+'<div class="vt">'+pts+'</div></div>'+bar+aiHtml()+waitHtml(st)+closeHtml()+ledgerHtml();
  return true;
}
/* ---------- 决定和待办（最先看） ---------- */
function buildTodo(){
  if(buildVT())return;
  var el=$("s-todo");
  var dec=Array.isArray(D.decisions)?D.decisions.filter(function(x){return x&&typeof x==="object"&&x.text;}):[];
  var tdo=Array.isArray(D.todos)?D.todos.filter(function(x){return x&&typeof x==="object"&&x.text;}):[];
  var chips=function(x){var ids=Array.isArray(x.ids)?x.ids.filter(function(i){return byId.get(i);}).slice(0,3):[];return ids.length?'<span>'+ids.map(function(i){return chipHtml(i,null,12);}).join("")+'</span>':"";};
  var kcls={"等对方":"wt","提醒":"rm"};
  var dn=0,tn=0;
  var dh=dec.length?'<ul>'+dec.map(function(d){
    dn++;
    return '<li><div class="tx">'+esc(d.text)+qcH(d)+rfBtn({kind:"决定",short:d.text,thread:"",n:dn})+'</div><div class="mt">'+((d.time||d["with"])?'<span>'+esc([d.time,d["with"]].filter(Boolean).join(" · "))+'</span>':"")+chips(d)+'</div>'+stm("决定",d.text)+'</li>';
  }).join("")+'</ul>':'<div class="none">今天没有听出定下的事</div>';
  var th=tdo.length?'<ul>'+tdo.map(function(t){
    var who=t.who&&t.who!=="本人"?'<span class="who">'+esc(t.who)+'：</span>':"";
    var kd=t.kind?'<span class="kd '+(kcls[t.kind]||"")+'">'+esc(t.kind)+'</span>':"";
    var ti=tdReg(t);
    tn++;
    return '<li data-tkw="'+ti+'"><div class="tx">'+kd+who+esc(t.text)+qcH(t)+rfBtn({kind:"待办",short:(t.who&&t.who!=="本人"?t.who+"：":"")+t.text,thread:"",n:tn})+'</div><div class="mt">'+(t.when&&t.when!=="未定"?'<span>⏰ '+esc(t.when)+'</span>':"")+(t.src?'<span>'+esc(t.src)+'</span>':"")+chips(t)+'</div>'+jdHtml(t)+'<div class="tgb"></div>'+stm("待办",t.text,t.who,ti)+'</li>';
  }).join("")+'</ul>':'<div class="none">今天没有听出要做的事</div>';
  /* 录音、对话没拿到的时段：这两块可能漏 */
  var gp=[].concat(GAPS["录音"]||[],GAPS["对话"]||[]).filter(function(g){return g.e-g.s>=1800;});
  var gn="";
  if(gp.length){
    var seen={},sp=[];gp.forEach(function(g){var k=hm(g.s)+"–"+hm(g.e);if(!seen[k]){seen[k]=1;sp.push(k);}});
    gn='<div class="gapnote">'+esc(sp.join("、"))+' 的录音还没处理或没拿到，这些时段里的决定和待办可能还没记上</div>';
  }
  el.innerHTML='<h2 class="sec">决定和待办 <small>先看这两块；下面才是这一天具体发生了什么</small></h2><div class="dt-wrap">'+
    '<div class="card dt dec"><h3>决定 <span class="n">'+dec.length+'</span></h3>'+dh+'</div>'+
    '<div class="card dt tdo"><h3>待办和提醒 <span class="n">'+tdo.length+'</span></h3>'+th+'</div></div>'+gn+ledgerHtml();
}

function buildStory(){
  var el=$("s-story"),story=D.story&&String(D.story).trim(),h="",badge="",upd="";
  var na=D.narrated_at?String(D.narrated_at):"",when="";
  if(na){var nm=/^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/.exec(na);if(nm)when=(nm[1]!==DAY?nm[1].slice(5)+" ":"")+nm[2]+":"+nm[3];}
  var pts=Array.isArray(SUM.points)?SUM.points.filter(function(x){return typeof x==="string"&&x;}):[];
  if(story){
    var nb=String(D.narrated_by||""),sk=nb.indexOf("骨架")===0;
    badge=D.narrated_by==="AI"||sk?'<span class="badge ai">'+(sk?esc(nb):'AI')+' 整理'+(when?'于 '+esc(when):'')+'</span>':'<span class="badge ru">'+esc(D.narrated_by||"规则")+'整理'+(when?'于 '+esc(when):'')+'</span>';
    h='<p>'+esc(story)+'</p>';
    if(na&&D.generated){var ta=Date.parse(na),tg=Date.parse(String(D.generated));if(isFinite(ta)&&isFinite(tg)&&tg-ta>=40*60000)upd='<div class="note-upd">之后又有新数据，概述还没更新</div>';}
  }else if(pts.length){
    badge='<span class="badge ru">日报要点</span>';
    h='<ul>'+pts.map(function(p){return '<li>'+esc(p)+'</li>';}).join("")+'</ul>';
  }else{
    var al=autoLine();
    if(al){badge='<span class="badge ru">数据统计</span>';h='<p>'+esc(al)+'</p>';}
  }
  var u=appUsage(),bar="";
  if(u.tot>=60){
    var cats=Object.keys(u.cat).sort(function(a,b){return u.cat[b]-u.cat[a];});
    bar='<div class="usage" title="手机应用时间分布">'+cats.map(function(c){return '<i style="width:'+(u.cat[c]/u.tot*100).toFixed(2)+'%;background:'+catColor(c)+'" title="'+esc(c+" "+dur(u.cat[c]))+'"></i>';}).join("")+'</div>'+
      '<div class="ulg">'+cats.slice(0,6).map(function(c){return '<span style="--c:'+catColor(c)+'"><i></i>'+esc(c)+" "+esc(dur(u.cat[c]))+'</span>';}).join("")+'</div>';
  }
  if(!h&&!bar){el.innerHTML="";return;}
  el.innerHTML='<h2 class="sec">这一天 '+badge+'</h2><div class="card story">'+(h?'<div class="bd">'+h+'</div>':'')+upd+bar+'</div>';
}

/* ---------- 核心事件 ---------- */
function chipHtml(id,self,short){
  if(short==null)short=15;
  var e=byId.get(id);if(!e)return "";
  return '<button class="chip'+(id===self?' me':'')+(isUq(e)?' unsure':'')+'" data-sel="'+esc(id)+'" style="--c:'+(isUq(e)?'#9aa3b2':laneColor(e.lane))+'" title="'+esc((isUq(e)?"不确定 · ":"")+e.lane+"："+e.title)+'"><i></i><span class="ct">'+uqH(e)+esc(pre(e)+(e.title||kindZh(e.kind)))+'</span>'+(short>=15?'<time>'+hm(e.s)+'</time>':'')+'</button>';
}
function buildCore(){
  var el=$("s-core");
  if(!CORE.length){el.innerHTML="";return;}
  el.innerHTML='<h2 class="sec">核心事件 <small>点卡片锁定并跳到泳道图</small></h2><div class="cores">'+CORE.map(function(c,i){
    var tags=c.ids.slice(0,4).map(function(id){return chipHtml(id,null,12);}).join("")+(c.ids.length>4?'<span class="chip more">+'+(c.ids.length-4)+'</span>':'');
    var uqAll=c.ids.length>0&&c.ids.every(function(id){return isUq(byId.get(id));});
    return '<article class="card core i'+c.imp+(uqAll?' unsure':'')+'" data-core="'+i+'"><div class="c-top"><span class="c-time">'+esc(c.time)+'</span><span class="c-rt"><span class="c-imp" title="重要度 '+c.imp+'/3">'+"●".repeat(c.imp)+"○".repeat(3-c.imp)+'</span>'+rfBtn({kind:"核心事件",short:c.title,text:c.title+(c.summary?"："+c.summary:"")})+'</span></div><h3>'+esc(c.title)+'</h3>'+(c.summary?'<p>'+esc(c.summary)+'</p>':'')+(tags?'<div class="c-tags">'+tags+'</div>':'')+'</article>';
  }).join("")+'</div>';
}

/* ---------- 泳道图 ---------- */
function pickStep(hw){var s=[[700,5],[300,15],[120,30],[50,60],[26,120]];for(var i=0;i<s.length;i++)if(hw>=s[i][0])return s[i][1];return 180;}
function evColor(e){
  if(e.lane==="手机"&&e.kind==="app"&&e.cat)return catColor(e.cat);
  if(placeKind(e)==="home"||placeKind(e)==="work")return "#1b4fa8";  /* 命名过的家、公司：更深的蓝 */
  return laneColor(e.lane);
}
function packLane(list){
  var items=list.slice().sort(function(a,b){return a.s-b.s||(b.e-a.e);});
  var rowEnd=[],out=[];
  items.forEach(function(e){
    var pt=(e.e===e.s),x0,x1;
    if(pt){x0=Math.min(Math.max(0,e.s*PPS-7),W-14);x1=x0+14;}
    else{x0=e.s*PPS;x1=x0+Math.max((e.e-e.s)*PPS,5);if(x1>W){x1=W;x0=Math.min(x0,W-5);}}
    var r=-1,i;
    for(i=0;i<rowEnd.length;i++){if(rowEnd[i]+2<=x0){r=i;break;}}
    if(r<0){if(rowEnd.length<MAXROWS){r=rowEnd.length;rowEnd.push(-1e9);}else{r=0;for(i=1;i<rowEnd.length;i++)if(rowEnd[i]<rowEnd[r])r=i;}}
    rowEnd[r]=Math.max(rowEnd[r],x1);
    out.push({e:e,pt:pt,x0:x0,x1:x1,row:r});
  });
  /* 点事件的标签：看同一行右边还有多少空位 */
  var rows={};out.forEach(function(it){(rows[it.row]=rows[it.row]||[]).push(it);});
  Object.keys(rows).forEach(function(k){
    var r=rows[k].sort(function(a,b){return a.x0-b.x0;});
    r.forEach(function(it,i){
      if(!it.pt)return;
      var nx=(i+1<r.length)?r[i+1].x0:W;
      var space=nx-it.x1-6;
      var want=tw(lbl(it.e),11)+4;
      if(space>=52&&it.e.title){it.lw=Math.min(space,want,230);}
    });
  });
  return {items:out,rows:Math.max(1,rowEnd.length)};
}
function evHtml(it,top){
  var e=it.e,kc=(e.kind.replace(/[^a-zA-Z0-9_-]/g,"")||"x"),col=evColor(e),uq=isUq(e);
  var cls="ev "+(it.pt?"pt ":"bar ")+"k-"+kc+" i"+Math.max(0,Math.min(3,e.imp))+(uq?" unsure":"")+(st.force.has(e.id)&&!(e.imp>=1||st.noise)?" forced":"");
  var st0="left:"+it.x0.toFixed(1)+"px;top:"+top+"px;--c:"+col+";";
  if(it.pt){
    var w=14+(it.lw?4+it.lw:0);
    return '<div class="'+cls+'" data-id="'+esc(e.id)+'" style="'+st0+'width:'+w.toFixed(1)+'px"><span class="dot"></span>'+(it.lw?'<span class="lb" style="width:'+it.lw.toFixed(1)+'px">'+esc(lbl(e))+'</span>':'')+'</div>';
  }
  var bw=it.x1-it.x0,label="";
  if(e.kind==="move"){  /* 路上：放得下写全标题，否则写方式（开车/步行…） */
    var m=e.meta&&typeof e.meta==="object"?e.meta:{},cands=[e.title];
    if(m.mode){if(isNum(m.km))cands.push(m.mode+" "+m.km+" 公里");cands.push(String(m.mode));}
    for(var ci=0;ci<cands.length;ci++){if(cands[ci]&&tw(cands[ci],11.5)+12+16<=bw){label=esc(cands[ci]);break;}}
    if(!label&&e.title&&bw>=96)label=esc(e.title);
  }else if(e.title){
    var txt=pre(e)+e.title,need=tw(txt,11.5)+12+(uq?34:0);
    if(need<=bw||bw>=96)label=uqH(e)+esc(txt);
  }
  if(e.kind==="speech"&&e.meta&&isNum(e.meta.me)&&isNum(e.meta.total)&&e.meta.total>0&&e.meta.me>0){
    cls+=" hasme";st0+="--me:"+Math.min(100,e.meta.me/e.meta.total*100).toFixed(1)+"%;";
  }
  return '<div class="'+cls+'" data-id="'+esc(e.id)+'" style="'+st0+'width:'+bw.toFixed(1)+'px">'+label+'</div>';
}
function drawChart(center){
  var wrap=$("cwrap"),chart=$("chart");
  var oldC=null;
  if(center==null&&PPS>0)oldC=(wrap.scrollLeft+(wrap.clientWidth-LWc)/2)/PPS;
  LWc=window.innerWidth<640?58:92;
  var cw=wrap.clientWidth||960,vw=Math.max(cw-LWc,260);
  var base=Math.max(vw,24*34);
  W=Math.floor(base*24/st.zoom);PPS=W/86400;
  var hw=W/24,step=pickStep(hw);
  var minorW=hw*step/60;
  G.clear();
  var out=[];
  /* 坐标轴 */
  var tk=[],sp=step/60*hw;
  for(var m=0;m<1440;m+=step){
    var hh=Math.floor(m/60),mm=m%60;
    var lab=step>=60?(sp>=50?pad(hh)+":00":pad(hh)):pad(hh)+":"+pad(mm);
    tk.push('<span class="tk'+(mm===0?' hr':'')+'" style="left:'+(m/1440*W).toFixed(1)+'px">'+lab+'</span>');
  }
  out.push('<div class="axis"><div class="axis-l">时间</div><div class="axis-t" style="width:'+W+'px">'+tk.join("")+'</div></div>');
  var y=AXH,visCount=0;
  var grid='background-image:linear-gradient(90deg,rgba(140,150,180,.22) 1px,transparent 1px),linear-gradient(90deg,rgba(140,150,180,.10) 1px,transparent 1px);background-size:'+hw.toFixed(2)+'px 100%,'+minorW.toFixed(2)+'px 100%;';
  LANES.forEach(function(ln,li){
    var all=byLane[ln]||[],vis=all.filter(visible),lc=laneColor(ln);
    var cls="lane",note="",h,body="",cnt="",fg=fullGap(ln),gh="";
    (GAPS[ln]||[]).forEach(function(g,gi){
      gh+='<div class="gp'+(g.kind?' '+g.kind:'')+'" data-lane="'+esc(ln)+'" data-gi="'+gi+'" style="left:'+(g.s*PPS).toFixed(1)+'px;width:'+Math.max(2,(g.e-g.s)*PPS).toFixed(1)+'px"></div>';
    });
    MISS.forEach(function(m,mi){      /* 这次整理没理解到的时段：每条泳道上一块琥珀斜纹（第一条泳道上写字） */
      var w=Math.max(3,(m.e-m.s)*PPS);
      gh+='<div class="mbk" data-mi="'+mi+'" style="left:'+(m.s*PPS).toFixed(1)+'px;width:'+w.toFixed(1)+'px">'+(li===0&&w>=70?'<span>没理解到</span>':'')+'</div>';
    });
    if(!all.length){
      h=40;cls+=" blank";
      if(fg!=null){cls+=" gapfull";note=fg;cnt=fullRule(ln)?"不拍":"缺数据";}  /* 整天都没拿到数据：写原因，不写「没有记录」 */
      else if(ln==="电脑"){cls+=" pending";note="还没接入";}
      else if(ln==="微信")note="账本里没有";
      else note="没有记录";
    }else if(!vis.length){
      h=40;cls+=" blank"+(fg!=null?" gapfull":"");note="只有 "+all.length+" 条小事和噪音（打开上面的开关可看）";cnt=all.length+" 条小事";
    }else{
      var pk=packLane(vis);
      h=Math.max(MINLANE,pk.rows*PITCH+PADV*2-3);
      pk.items.forEach(function(it){
        var top=PADV+it.row*PITCH;
        body+=evHtml(it,top);
        G.set(it.e.id,{x0:LWc+it.x0,x1:LWc+it.x1,y0:y+top+(it.pt?BH/2-6:0),y1:y+top+(it.pt?BH/2+6:BH)});
      });
      visCount+=vis.length;
      cnt=vis.length+" 件事";
    }
    out.push('<div class="'+cls+'" style="height:'+h+'px"><div class="lane-l" style="--c:'+lc+'" title="'+esc(fg!=null?ln+(fullRule(ln)?"：按规矩不拍。":"：没有数据。")+fg:ln)+'"><b>'+esc(ln)+'</b>'+(cnt&&(LWc>70||cnt==="缺数据"||cnt==="不拍")?'<small>'+esc(cnt)+'</small>':'')+'</div><div class="track" style="width:'+W+'px;height:'+h+'px;'+(cls.indexOf("blank")>=0?'':grid)+'">'+gh+body+(note?'<div class="lnote" title="'+esc(note)+'">'+esc(note)+'</div>':'')+'</div></div>');
    y+=h;
  });
  CH=y;
  /* 覆盖层：核心时段、聚焦的小时、数据截止线 */
  out.push('<div class="band" id="band"><span></span></div>');
  if(st.hour!=null)out.push('<div class="hfocus" style="left:'+(LWc+st.hour*hw).toFixed(1)+'px;width:'+hw.toFixed(1)+'px;top:'+AXH+'px;height:'+(CH-AXH)+'px"></div>');
  var es=dataEnd();
  if(es!=null)out.push('<div class="afterend" style="left:'+(LWc+es*PPS).toFixed(1)+'px;width:'+((86400-es)*PPS).toFixed(1)+'px;top:'+AXH+'px;height:'+(CH-AXH)+'px"><span>此后还没发生（现在 '+hm(es)+'）</span></div>');
  out.push('<svg class="lsvg" id="lsvg" width="'+(LWc+W)+'" height="'+CH+'"><defs>'+
    '<marker id="mk-ru" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7.5" markerHeight="7.5" orient="auto"><path d="M0 0L10 5L0 10z" fill="#2b3445"/></marker>'+
    '<marker id="mk-ai" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7.5" markerHeight="7.5" orient="auto"><path d="M0 0L10 5L0 10z" fill="#7c3aed"/></marker>'+
    '</defs><g id="lg"></g></svg>');
  chart.style.width=(LWc+W)+"px";chart.style.height=CH+"px";chart.style.setProperty("--lw",LWc+"px");
  chart.innerHTML=out.join("");
  ELS.clear();
  Array.prototype.forEach.call(chart.querySelectorAll(".ev"),function(el){ELS.set(el.getAttribute("data-id"),el);});
  if(center!=null)wrap.scrollLeft=center*PPS-(wrap.clientWidth-LWc)/2;
  else if(oldC!=null)wrap.scrollLeft=oldC*PPS-(wrap.clientWidth-LWc)/2;
}

/* ---------- 联系连线 ---------- */
function curve(a,b){
  var ax,bx,lo=Math.max(a.x0,b.x0),hi=Math.min(a.x1,b.x1);
  if(lo<=hi){ax=bx=(lo+hi)/2;}
  else if(a.x1<b.x0){ax=a.x1-Math.min(4,(a.x1-a.x0)/2);bx=b.x0+Math.min(4,(b.x1-b.x0)/2);}
  else{ax=a.x0+Math.min(4,(a.x1-a.x0)/2);bx=b.x1-Math.min(4,(b.x1-b.x0)/2);}
  var ac=(a.y0+a.y1)/2,bc=(b.y0+b.y1)/2,ay,by,c1y,c2y;
  if(Math.abs(ac-bc)<3){
    ay=a.y0;by=b.y0;var up=Math.max(26,Math.min(54,Math.abs(bx-ax)*0.18));c1y=ay-up;c2y=by-up;
  }else{
    var down=ac<bc;ay=down?a.y1:a.y0;by=down?b.y0:b.y1;
    var d=Math.max(Math.abs(by-ay)*0.5,22)*(down?1:-1);c1y=ay+d;c2y=by-d;
  }
  var mx=(ax+bx)/2,my=(ay+3*c1y+3*c2y+by)/8;
  return {d:"M"+ax.toFixed(1)+" "+ay.toFixed(1)+" C"+ax.toFixed(1)+" "+c1y.toFixed(1)+" "+bx.toFixed(1)+" "+c2y.toFixed(1)+" "+bx.toFixed(1)+" "+by.toFixed(1),mx:mx,my:my};
}
function drawLinks(f){
  var g=$("lg");if(!g)return;
  if(!f||!f.links.length){g.innerHTML="";return;}
  var labs=f.links.length<=10,parts=[];
  f.links.forEach(function(l){
    var a=G.get(l.from),b=G.get(l.to);if(!a||!b)return;
    var p=curve(a,b),cls=l.ai?"ai":"ru";
    parts.push('<path class="halo" d="'+p.d+'"/><path class="lk '+cls+'" d="'+p.d+'" marker-end="url(#mk-'+cls+')"/>');
    if(labs){var w=tw(l.label,10.5)+14;parts.push('<g class="lb '+cls+'"><rect x="'+(p.mx-w/2).toFixed(1)+'" y="'+(p.my-9).toFixed(1)+'" width="'+w.toFixed(1)+'" height="18" rx="9"/><text x="'+p.mx.toFixed(1)+'" y="'+p.my.toFixed(1)+'">'+esc(l.label)+'</text></g>');}
  });
  g.innerHTML=parts.join("");
}

/* ---------- 聚焦（选中事件 / 悬停或锁定核心卡） ---------- */
function getFocus(){
  var c=st.hov!=null?st.hov:st.core;
  if(c!=null&&CORE[c]){
    var co=CORE[c],ids=new Set(co.ids);
    return {ids:ids,sel:null,links:LK.filter(function(l){return ids.has(l.a)&&ids.has(l.b);}),band:co.range,bandTitle:co.title,core:c};
  }
  if(st.sel&&byId.has(st.sel)){
    var s=new Set([st.sel]),ls=adj.get(st.sel)||[];
    ls.forEach(function(l){s.add(l.a);s.add(l.b);});
    return {ids:s,sel:st.sel,links:ls};
  }
  return null;
}
function refresh(){
  var f=getFocus(),chart=$("chart");
  chart.classList.toggle("focus",!!(f&&f.ids.size>0));
  ELS.forEach(function(el,id){
    el.classList.toggle("on",!!(f&&f.ids.has(id)));
    el.classList.toggle("sel",!!(f&&f.sel===id));
  });
  drawLinks(f);
  var band=$("band");
  if(band){
    if(f&&f.band){
      band.style.display="block";band.style.left=(LWc+f.band[0]*PPS).toFixed(1)+"px";band.style.width=Math.max(4,(f.band[1]-f.band[0])*PPS).toFixed(1)+"px";band.style.top=AXH+"px";band.style.height=(CH-AXH)+"px";
      band.firstChild.textContent=f.bandTitle||"";
    }else band.style.display="none";
  }
  Array.prototype.forEach.call(document.querySelectorAll(".core"),function(el){el.classList.toggle("on",f&&f.core===(+el.getAttribute("data-core")));});
  Array.prototype.forEach.call(document.querySelectorAll("#s-hours .hit"),function(el){el.classList.toggle("sel",!!st.sel&&el.getAttribute("data-sel")===st.sel);});
  var fb=$("fbar"),h="";
  if(st.hov==null){
    if(st.sel&&byId.has(st.sel))h='<span class="fl">选中：</span><b>'+esc(byId.get(st.sel).title)+'</b><button data-act="clear">取消</button>';
    else if(st.core!=null&&CORE[st.core])h='<span class="fl">核心事件：</span><b>'+esc(CORE[st.core].title)+'</b><button data-act="clear">取消</button>';
    else h='点任意事件看详情和联系，或点核心卡片定位';
  }else h='<span class="fl">核心事件：</span><b>'+esc(CORE[st.hov].title)+'</b>';
  fb.innerHTML=h;
}

/* ---------- 详情面板 ---------- */
function linkRow(l,self){
  return '<div class="lkr '+(l.ai?'ai':'ru')+'">'+chipHtml(l.from,self)+'<span class="arrow"><i class="ln"></i><span class="rel">'+esc(l.label)+'</span><i class="ln"></i><i class="hd"></i></span>'+chipHtml(l.to,self)+
    '<div class="why">'+(l.why?esc(l.why):'<span class="muted">（没有写依据）</span>')+'<span class="by'+(l.ai?' ai':'')+'">'+esc(l.by)+'</span></div></div>';
}
function thumbsHtml(m){  /* 画面事件：缩略图（相对路径 photos/<日期>/<原名>.jpg，在 html 目录下；加载不出来就隐藏） */
  if(!m||!Array.isArray(m.thumbs)||!m.thumbs.length)return "";
  return '<div class="d-thumbs">'+m.thumbs.slice(0,3).map(function(u){return '<img src="'+esc(u)+'" alt="眼镜照片" loading="lazy" onerror="this.style.display=\'none\'">';}).join("")+'</div>';
}
/* 「更多信息」按需取 */
var XM={};
function metaDl(m){
  var ks=Object.keys(m).filter(function(k){return k!=="thumbs";}).slice(0,14);if(!ks.length)return "";
  return '<dl>'+ks.map(function(k){var v=m[k];if(v&&typeof v==="object")v=JSON.stringify(v);return '<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>';}).join("")+'</dl>';
}
function metaHtml(e){
  var m=e.meta;
  if(e.xm&&e.xid){
    var got=XM[e.xid];
    return '<details class="d-meta" data-xm="'+esc(e.xid)+'"'+(got?' data-xl="1"':'')+'><summary>更多信息</summary><div class="xm-b">'+(got?metaDl(got):'')+'</div></details>';
  }
  if(!m||typeof m!=="object")return "";
  var dl=metaDl(m);
  return dl?'<details class="d-meta"><summary>更多信息</summary>'+dl+'</details>':"";
}
function xmLoad(det){
  var id=det.getAttribute("data-xm"),box=det.querySelector(".xm-b");
  if(!id||!box||det.getAttribute("data-xl"))return;
  if(!CAN){box.innerHTML='<span class="muted">直接打开的文件看不到这部分；用网页服务的地址打开才能看。</span>';return;}
  det.setAttribute("data-xl","1");
  box.innerHTML='<span class="muted">读取中……</span>';
  fetch("/api/event-meta?day="+encodeURIComponent(DAY)+"&id="+encodeURIComponent(id)+"&gen="+encodeURIComponent(D.generated||""),{cache:"no-store"}).then(function(r){return r.json();}).then(function(j){
    if(j&&j.ok&&j.stale){det.removeAttribute("data-xl");box.innerHTML='<span class="muted">这个页面生成之后事件又重新整理过了，刷新页面再点开看。</span>';return;}
    if(!j||!j.ok||!j.meta||typeof j.meta!=="object")throw new Error((j&&j.error)||"没取到");
    XM[id]=j.meta;box.innerHTML=metaDl(j.meta)||'<span class="muted">没有更多信息。</span>';
  }).catch(function(x){det.removeAttribute("data-xl");box.innerHTML='<span class="muted">没取到（'+esc((x&&x.message)||x)+'），收起再点开可重试。</span>';});
}
function renderDetail(){
  var el=$("detail"),h="";
  if(st.sel&&byId.has(st.sel)){
    var e=byId.get(st.sel),ls=adj.get(e.id)||[];
    var t=e.s===e.e?hm(e.s):hm(e.s)+"–"+hm(e.e)+" · "+dur(e.e-e.s);
    var cos=coreOf.get(e.id)||[];
    h='<div class="d-l"><div class="d-top"><span class="chip" style="--c:'+laneColor(e.lane)+'"><i></i>'+esc(e.lane)+'</span><span class="kind">'+esc(kindZh(e.kind))+'</span><span class="imp i'+e.imp+'">'+(e.imp>=3?'当天核心':e.imp===2?'要紧':e.imp===1?'普通':'小事或噪音')+'</span></div>'+
      '<h3>'+uqH(e)+esc(pre(e)+(e.title||kindZh(e.kind)))+'</h3><div class="d-time">'+t+'</div>'+(e.place?'<div class="d-place">地点：'+esc(e.place)+'</div>':'')+
      (e.detail&&oneLine(e.detail)!==e.title?'<div class="d-text">'+esc(e.detail)+'</div>':'')+thumbsHtml(e.meta)+metaHtml(e)+
      (cos.length?'<div class="d-cores">属于核心事件：'+cos.map(function(i){return '<button data-core-go="'+i+'">'+esc(CORE[i].title)+'</button>';}).join("")+'</div>':'')+
      '<div class="d-act"><button data-act="locate">在泳道里定位</button><button data-act="clear">取消选择</button></div></div>'+
      '<div class="d-r"><h4>有联系的事件（'+ls.length+'）</h4>'+(ls.length?'<div class="lks">'+ls.map(function(l){return linkRow(l,e.id);}).join("")+'</div>':'<div class="muted">它没有和别的事件连起来。</div>')+'</div>';
  }else if(st.core!=null&&CORE[st.core]){
    var c=CORE[st.core],ids=new Set(c.ids),ls2=LK.filter(function(l){return ids.has(l.a)&&ids.has(l.b);});
    h='<div class="d-l"><div class="d-top"><span class="imp i'+c.imp+'">核心事件</span><span class="kind">'+esc(c.time)+'</span></div><h3>'+esc(c.title)+'</h3>'+(c.summary?'<div class="d-text">'+esc(c.summary)+'</div>':'')+
      '<div class="d-cores">'+c.ids.map(function(id){return chipHtml(id,null);}).join("")+'</div><div class="d-act"><button data-act="clear">取消锁定</button></div></div>'+
      '<div class="d-r"><h4>它们之间的联系（'+ls2.length+'）</h4>'+(ls2.length?'<div class="lks">'+ls2.map(function(l){return linkRow(l,null);}).join("")+'</div>':'<div class="muted">这几件事之间没有连线。</div>')+'</div>';
  }else{
    h='<div class="hint">点泳道里的任意一个事件，这里显示它的详情，图上会用曲线连出和它有联系的事件。也可以点上面的核心事件卡，或下面「一天的经过」里的某一项。</div>';
  }
  el.innerHTML=h;
}

/* ---------- 选择与缩放 ---------- */
function syncHash(){
  var p=[];
  if(st.sel)p.push("sel="+encodeURIComponent(st.sel));
  if(st.core!=null)p.push("core="+st.core);
  if(st.zoom!==24)p.push("z="+st.zoom);
  if(st.hour!=null)p.push("h="+st.hour);
  if(st.noise)p.push("noise=1");
  try{history.replaceState(null,"",p.length?"#"+p.join("&"):location.pathname+location.search);}catch(x){}
}
function scrollToChart(instant){var c=$("chartcard");if(c)c.scrollIntoView({behavior:instant||matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"});}
function revealX(id){
  var g=G.get(id),wrap=$("cwrap");if(!g||!wrap)return;
  var l=wrap.scrollLeft+LWc,r=wrap.scrollLeft+wrap.clientWidth;
  if(g.x0<l||g.x1>r){wrap.scrollLeft=(g.x0+g.x1)/2-LWc-(wrap.clientWidth-LWc)/2;}
}
function applyFocusChange(opts){
  opts=opts||{};
  var nf=computeForce();
  if(!sameSet(nf,st.force)){st.force=nf;drawChart();}
  refresh();renderDetail();syncHash();
  if(st.sel)revealX(st.sel);
  else if(st.core!=null&&CORE[st.core]&&CORE[st.core].range){
    var rg=CORE[st.core].range,wrap=$("cwrap"),l=(wrap.scrollLeft)/PPS,r=(wrap.scrollLeft+wrap.clientWidth-LWc)/PPS;
    if(rg[0]<l||rg[1]>r)wrap.scrollLeft=(rg[0]+rg[1])/2*PPS-(wrap.clientWidth-LWc)/2;
  }
  if(opts.scroll)scrollToChart(opts.instant);
  else if(!opts.stay){var d=$("detail").getBoundingClientRect();if(d.top>window.innerHeight-90||d.bottom<0){$("detail").scrollIntoView({behavior:"smooth",block:"nearest"});}}
}
function select(id,opts){
  if(!byId.has(id))return;
  if(st.sel===id&&!(opts&&opts.scroll)&&opts&&opts.toggle){clearFocus();return;}
  st.sel=id;st.core=null;st.hov=null;applyFocusChange(opts);
}
function pinCore(i,opts){
  if(!CORE[i])return;
  if(st.core===i&&!(opts&&opts.keep)){clearFocus();return;}
  st.core=i;st.sel=null;st.hov=null;applyFocusChange(opts);
}
function clearFocus(){
  st.sel=null;st.core=null;st.hov=null;
  applyFocusChange({});
}
function setZoom(z,center){
  st.zoom=z;
  Array.prototype.forEach.call(document.querySelectorAll("#zoomseg button"),function(b){b.classList.toggle("on",+b.getAttribute("data-z")===z);});
  drawChart(center);refresh();syncHash();
}
function focusHour(h){
  st.hour=h;if(st.zoom>3)st.zoom=3;
  Array.prototype.forEach.call(document.querySelectorAll("#zoomseg button"),function(b){b.classList.toggle("on",+b.getAttribute("data-z")===st.zoom);});
  drawChart(h*3600+1800);refresh();syncHash();
  scrollToChart();
}

/* ---------- 工具栏、图例 ---------- */
function buildChartShell(){
  var el=$("s-chart");
  var zs=[[24,"24 小时"],[12,"12 小时"],[6,"6 小时"],[3,"3 小时"],[1,"1 小时"]];
  var lgOpen=window.innerWidth>=900?" open":"";
  el.innerHTML='<h2 class="sec">泳道时间线 <small>横轴 00–24 时；每行一个来源；点事件看详情和联系</small></h2><div class="card chart-card" id="chartcard">'+
    '<div class="tb"><div class="seg" id="zoomseg">'+zs.map(function(z){return '<button data-z="'+z[0]+'"'+(z[0]===st.zoom?' class="on"':'')+'>'+z[1]+'</button>';}).join("")+'</div>'+
    '<label class="sw"><input type="checkbox" id="noise"><span class="kn"></span>显示小事和噪音<em>'+(NOISE_N?NOISE_N+' 条':'')+'</em></label><div class="fbar" id="fbar"></div></div>'+
    '<details class="lg-fold" id="lg-fold"'+lgOpen+'><summary>图例说明 ▾</summary><div class="legend" id="legend"></div></details>'+
    '<div class="cwrap" id="cwrap"><div class="chart" id="chart"></div></div><div class="detail" id="detail"></div></div>';
  buildLegend();
}
function buildLegend(){
  var lg=[],cats={};
  EV.forEach(function(e){if(e.lane==="手机"&&e.kind==="app")cats[e.cat||"其他"]=1;});
  Object.keys(cats).forEach(function(c){lg.push('<span class="lg" style="--c:'+catColor(c)+'"><i></i>'+esc(c)+'</span>');});
  if(EV.some(function(e){return e.kind==="move";}))lg.push('<span class="lg"><i class="mv"></i>位置：条=停留，斜纹箭头=路上</span>');
  if(EV.some(function(e){return e.kind==="speech"&&e.meta&&e.meta.me>0;}))lg.push('<span class="lg"><i class="me"></i>录音条底部深色=本人说话占比</span>');
  lg.push('<span class="lg"><i class="gold"></i>金圈=当天核心</span>');
  var gk={};Object.keys(GAPS).forEach(function(ln){GAPS[ln].forEach(function(g){gk[g.kind||"lost"]=1;});});
  if(gk.lost)lg.push('<span class="lg"><i class="gpx"></i>灰色斜纹=没有数据（不是没发生事）</span>');
  if(gk.rule)lg.push('<span class="lg"><i class="gpr"></i>虚线浅灰=按规矩不拍（夜间、在家、手动暂停），不是设备没拿到</span>');
  if(gk.part)lg.push('<span class="lg"><i class="gpp"></i>浅斜纹=这条线有一部分来源没拿到（别的来源有）</span>');
  if(MISS.length)lg.push('<span class="lg"><i class="mbx"></i>琥珀斜纹=这次整理没理解到的时段（点看原因）</span>');
  if(dataEnd()!=null)lg.push('<span class="lg"><i class="fut"></i>浅斜纹=还没到的时间</span>');
  if(EV.some(isUq))lg.push('<span class="lg"><i class="uqx"></i>灰色虚线=不确定</span>');
  if(LK.length)lg.push('<span class="lg"><i class="ln"></i>连线实线=规则</span><span class="lg"><i class="ln ai"></i>虚线=AI 看出的</span>');
  $("legend").innerHTML=lg.join("");
}

/* ---------- 一天的经过（分小时 + 事件间的联系，合成一节） ---------- */
var hrOpen=new Set(),hrForce=new Set(),HROWS={},HMAX=1;
function missLanes(h){  /* 这一小时里，哪几个关键来源超过一半没有数据 */
  var lo=h*3600,hi=lo+3600,m=[];
  KEYL.forEach(function(l){if(gapOv(l,lo,hi)>=1800)m.push(l);});
  return m;
}
function hrVisible(e){return e.imp>=1||st.noise||hrForce.has(e.id);}
/* 联系并进事件所在的行，不单列：看时间先后（不看 AI 给的 a→b，方向并不总和时间一致），时间靠后的那件下面写「↳ 接着 08:18 前面那件」，前面那件下面写「→ 后面 17:01 有跟进」；
   规则连上的：「发生在 某地」和小时那行的地点重复，不显示；路上走的步、通知后打开的应用并进那一行的标题后面；其余（同一通电话、微信和当面是同一件事…）照 AI 的样子挂 */
var NOTES={},XTRA={};
function relWords(l,lateIsA){  /* late：写在靠后那件上的话；early：写在靠前那件上的话。关系词用大白话 */
  var r=l.rel;
  if(r==="跟进")return {late:"接着",early:"有跟进"};
  if(r==="同一件事"||r==="wx2talk")return {late:"同一件事",early:"还有同一件事"};
  if(r==="导致")return lateIsA?{late:"相关",early:"有相关的事"}:{late:"起因",early:"引出了后面"};
  if(r==="提到")return {late:lateIsA?"提到":"被提到",early:"有提到"};
  var w=relZh(r);return {late:w,early:"有"+w};
}
function prepLinks(){
  var walk={};
  NOTES={};XTRA={};
  function note(id){return NOTES[id]||(NOTES[id]={late:[],early:[]});}
  function dup(arr,o,w){return arr.some(function(x){return x.o===o&&x.word===w;});}
  LK.forEach(function(l){
    if(l.rel==="in")return;
    var A=byId.get(l.a),B=byId.get(l.b);if(!A||!B)return;
    if(l.rel==="walk2move"){
      var mv=A.kind==="move"?A:(B.kind==="move"?B:null);
      if(mv){
        var wk=mv===A?B:A,n=(wk.meta&&isNum(wk.meta.steps))?wk.meta.steps:(/(\d+)\s*步/.exec(l.why)||[])[1];
        if(n!=null)(walk[mv.id]=walk[mv.id]||[]).push({s:wk.s,n:n});
        return;
      }
    }
    if(l.rel==="note2app"){
      var nf=A.kind==="notify"?A:B;
      (XTRA[nf.id]=XTRA[nf.id]||[]).push(String(l.why||"").replace(/(了)(?=[A-Za-z0-9])/,"$1 ")||"点开了通知");
      return;
    }
    var aEarly=A.s<=B.s,E=aEarly?A:B,L=aEarly?B:A,w=relWords(l,!aEarly),ln=note(L.id),en=note(E.id);
    if(!dup(ln.late,E.id,w.late))ln.late.push({o:E.id,word:w.late,why:l.why,ai:l.ai});
    if(!dup(en.early,L.id,w.early))en.early.push({o:L.id,word:w.early,ai:l.ai});
  });
  Object.keys(walk).forEach(function(id){
    var ns=walk[id].sort(function(a,b){return a.s-b.s;}).map(function(x){return x.n+" 步";});
    (XTRA[id]=XTRA[id]||[]).unshift("路上走了 "+ns.join("、"));
  });
  Object.keys(NOTES).forEach(function(id){
    NOTES[id].late.sort(function(a,b){return byId.get(a.o).s-byId.get(b.o).s;});
    NOTES[id].early.sort(function(a,b){return byId.get(a.o).s-byId.get(b.o).s;});
  });
}
function noteHtml(id){
  var n=NOTES[id],h="";
  if(!n)return "";
  if(n.late.length)h+='<div class="rls">'+n.late.map(function(x){
    var o=byId.get(x.o);
    return '<div class="rl'+(x.ai?' ai':'')+'" data-jump="'+esc(x.o)+'" title="跳到前面那件事"><span class="rk">↳ '+esc(x.word)+'</span> <time>'+hm(o.s)+'</time> <span class="rt">'+uqH(o)+esc(pre(o)+(o.title||kindZh(o.kind)))+'</span>'+(x.why?'<span class="rw">（'+esc(x.why)+'）</span>':'')+(x.ai?'<span class="by ai">AI</span>':'')+'</div>';
  }).join("")+'</div>';
  if(n.early.length)h+='<div class="rfs">'+n.early.map(function(x){
    return '<span class="rf'+(x.ai?' ai':'')+'" data-jump="'+esc(x.o)+'" title="跳到后面那件事">→ 后面 '+hm(byId.get(x.o).s)+' '+esc(x.word)+'</span>';
  }).join("")+'</div>';
  return h;
}
function hitHtml(e){
  var xs=XTRA[e.id],mg="";
  if(xs&&xs.length)mg='<span class="mg">'+(/[。！？，；.!?,;]$/.test(e.title)?" ":"，")+esc(xs.join("，"))+'</span>';
  return '<div class="ht" data-ev="'+esc(e.id)+'"><div class="hit'+(isUq(e)?' uqi':'')+(st.sel===e.id?' sel':'')+'" data-sel="'+esc(e.id)+'"><time>'+hm(e.s)+'</time><span class="ln" style="--c:'+laneColor(e.lane)+'"><i></i>'+esc(e.lane)+'</span><span class="ti">'+uqH(e)+esc(pre(e)+(e.title||kindZh(e.kind)))+mg+(e.e>e.s?'<span class="rg">–'+hm(e.e)+'</span>':'')+'</span></div>'+noteHtml(e.id)+'</div>';
}
function placeOf(h){  /* 这一小时在哪：按先后列出待过的地方（路上写「路上」），十分钟以下的小段不写；位置那条线没数据就不写 */
  var lo=h*3600,hi=lo+3600,segs=[];
  EV.forEach(function(e){
    if(e.lane!=="位置"||(e.kind!=="stay"&&e.kind!=="move"))return;
    var ov=Math.min(e.e,hi)-Math.max(e.s,lo);
    if(ov>0)segs.push({e:e,ov:ov});
  });
  if(!segs.length)return "";
  var top=segs.reduce(function(a,b){return b.ov>a.ov?b:a;});
  segs=segs.filter(function(x){return x===top||x.ov>=600;}).sort(function(a,b){return a.e.s-b.e.s;});
  var out=[];
  segs.forEach(function(x){
    var t=x.e.kind==="move"?"路上":pre(x.e)+(x.e.title||"某处");
    if(out.length&&out[out.length-1]===t)return;
    out.push(t);
  });
  return out.join(" → ");
}
function mbOf(h){      /* 这一小时和哪些「没理解到」的时段有重叠；first = 这个时段从这一小时开始（完整的话写在这一行，后面的小时只挂一句「接前面那段」） */
  var lo=h*3600,hi=lo+3600,out=[];
  MISS.forEach(function(m,i){if(m.s<hi&&m.e>lo)out.push({i:i,m:m,first:m.s>=lo});});
  return out;
}
function mbHtml(list){
  if(!list||!list.length)return "";
  return '<div class="mbn">'+list.map(function(x){
    return x.first?'<div class="mbl1"><b>没理解到</b> '+hm(x.m.s)+'–'+hm(x.m.e)+(x.m.why?'：'+esc(x.m.why):'')+'</div>':'<div class="mbl1 cont"><b>没理解到</b>（接 '+hm(x.m.s)+' 开始的那段）</div>';
  }).join("")+'</div>';
}
function missHtml(m){return m.length?'<div class="ms">'+m.map(function(l){return '<span class="miss" title="这一小时「'+esc(l)+'」有一半以上没有数据">缺：'+esc(l)+'</span>';}).join("")+'</div>':"";}
function rowHtml(r){
  var h=r.h,open=hrOpen.has(h)&&r.ev.length>0,byL={};
  r.ev.forEach(function(e){(byL[e.lane]=byL[e.lane]||[]).push(e);});
  var tx=r.nodata?"还没有数据":r.text,pl=placeOf(h);
  var head='<div class="l1"'+(r.ev.length?' data-hr-t="'+h+'" role="button" tabindex="0" aria-expanded="'+open+'" title="'+(open?'收起':'展开')+'这一小时的事"':'')+'>'+
    (pl?'<span class="pl">'+esc(pl)+'</span>':'')+(r.ev.length?'<span class="cn">'+r.ev.length+' 件事</span>':'')+missHtml(r.miss)+
    (tx?'<div class="tx">'+esc(tx)+'</div>':(r.ev.length?'':'<div class="tx mt">—</div>'))+(r.ev.length?'<i class="chev"></i>':'')+'</div>'+mbHtml(r.mb);
  var body="";
  if(open){
    var ls=LANES.concat(Object.keys(byL).filter(function(l){return LANES.indexOf(l)<0;})).filter(function(l){return byL[l];});
    body='<div class="hd"><div class="lcs">'+ls.map(function(l){return '<span style="--c:'+laneColor(l)+'"><i></i>'+esc(l)+' '+byL[l].length+'</span>';}).join("")+'</div>'+
      '<div class="list">'+r.ev.slice().sort(function(a,b){return a.s-b.s||a.e-b.e;}).map(hitHtml).join("")+'</div></div>';
  }
  return '<div class="hr'+(r.nodata?' nodata':'')+(r.ev.length?' can':'')+(open?' open':'')+'" data-hr="'+h+'"><button class="hl" data-zoom-hour="'+h+'" style="--a:'+(0.06+0.2*r.ev.length/HMAX).toFixed(2)+'" title="放大到这一小时">'+pad(h)+'</button><div class="hb">'+head+body+'</div></div>';
}
function renderHour(h){  /* 只重画这一行：一天两百多件事时展开收起也顺 */
  var r=HROWS[h],el=document.querySelector('#s-hours .hr[data-hr="'+h+'"]');
  if(!r||!el){buildHours();return;}
  var tmp=document.createElement("div");tmp.innerHTML=rowHtml(r);
  el.parentNode.replaceChild(tmp.firstChild,el);
}
function toggleHour(h){
  if(hrOpen.has(h))hrOpen.delete(h);else hrOpen.add(h);
  renderHour(h);
}
function toggleAllHours(){
  var hs=Object.keys(HROWS).map(Number).filter(function(h){return HROWS[h].ev.length>0;});
  var allOpen=hs.length>0&&hs.every(function(h){return hrOpen.has(h);});
  hs.forEach(function(h){if(allOpen)hrOpen.delete(h);else hrOpen.add(h);});
  buildHours();
}
function jumpTo(id){  /* 跳到某件事：展开它所在的小时、选中它、滚到它（图上详情随之更新，但页面不被拽去泳道图） */
  var e=byId.get(id);if(!e)return;
  var h=Math.min(23,Math.floor(e.s/3600)),forced=!hrVisible(e);
  hrOpen.add(h);
  if(forced){hrForce.add(id);buildHours();}else renderHour(h);
  select(id,{stay:true});
  var el=document.querySelector('#s-hours .ht[data-ev="'+String(id).replace(/["\\]/g,"\\$&")+'"] .hit');
  if(el){
    el.scrollIntoView({behavior:"smooth",block:"center"});
    el.classList.remove("flash");void el.offsetWidth;el.classList.add("flash");
  }
}
function buildHours(){
  var el=$("s-hours");
  var starts=[],h;
  for(h=0;h<24;h++)starts.push([]);
  EV.forEach(function(e){
    if(!hrVisible(e))return;
    starts[Math.min(23,Math.floor(e.s/3600))].push(e);
  });
  var HT=D.hours&&typeof D.hours==="object"?D.hours:{};
  function txt(h){var t=HT[pad(h)];if(t==null)t=HT[h];t=t==null?"":String(t).trim();return t;}
  function weak(t){return !t||/^有记录但无明显活动$/.test(t);}
  if(!EV.length){el.innerHTML="";return;}
  /* 每个小时归到一类：还没到 / 还没有数据 / 没有动静 / 有事 */
  var rows=[];
  for(h=0;h<24;h++){
    var t=txt(h),future=CUTOFF!=null&&CUTOFF<86400&&h*3600>=CUTOFF;
    var nodata=!future&&HNODATA.has(pad(h));
    var miss=(future||nodata)?[]:missLanes(h),mb=future?[]:mbOf(h);
    var cat=future?"future":(nodata&&starts[h].length===0)?"nodata":(starts[h].length===0&&(weak(t)||/^在[^，。,.；;]{1,10}$/.test(t)))?"empty":"normal";  /* 没有事、说的也只是「在家」这类，算没动静，连着的几小时并成一灰行 */
    rows.push({h:h,cat:cat,nodata:nodata,miss:miss,mb:mb,text:weak(t)?"":t,ev:starts[h],sig:cat+"|"+miss.join(",")+"|"+mb.map(function(x){return x.i+(x.first?"!":"");}).join(",")});
  }
  HMAX=1;HROWS={};
  rows.forEach(function(r){HMAX=Math.max(HMAX,r.ev.length);HROWS[r.h]=r;});
  var out=[];
  for(h=0;h<24;){
    var r=rows[h];
    if(r.cat!=="normal"){
      var h2=h;while(h2+1<24&&rows[h2+1].sig===r.sig)h2++;
      var lab=h===h2?pad(h):pad(h)+"–"+pad(h2),text;
      if(r.cat==="future")text="还没到";
      else if(r.cat==="nodata")text="还没有数据";
      else{
        text=r.miss.length?"没有记录到事":"没有动静";
        var lo2=h*3600,hi2=(h2+1)*3600,best=null,bo=0;
        EV.forEach(function(e){if(e.kind!=="stay"||!(e.imp>=1||st.noise))return;var o=Math.min(e.e,hi2)-Math.max(e.s,lo2);if(o>bo){bo=o;best=e;}});
        if(best&&bo/(hi2-lo2)>=0.5)text+=" · 在"+pre(best)+best.title;
      }
      out.push('<div class="hr gap '+(r.cat==="empty"?"quiet":r.cat)+'"><div class="hl">'+lab+'</div><div class="txr"><div class="tx">'+esc(text)+'</div>'+missHtml(r.miss)+mbHtml(r.mb)+'</div></div>');
      h=h2+1;continue;
    }
    out.push(rowHtml(r));
    h++;
  }
  var nCan=rows.filter(function(r){return r.cat==="normal"&&r.ev.length>0;}).length;
  el.innerHTML='<h2 class="sec hsec"><span>一天的经过</span><small>点一个小时展开；「↳」是这件事和前面某件事的联系，点它跳过去；点小时数字放大泳道图；灰色 = 没有数据</small>'+(nCan?'<button class="hall" data-hr-all>全部展开/收起</button>':'')+'</h2><div class="card hours">'+out.join("")+'</div>';
}

/* ---------- 想法、没有具体时间的微信、数据来源 ---------- */
function buildNotes(){
  var el=$("s-notes"),h="";
  var th=Array.isArray(SUM.thoughts)?SUM.thoughts.filter(function(x){return typeof x==="string"&&x.trim();}):[];
  if(th.length)h+='<h2 class="sec">本人的想法 <small>从录音里提炼</small></h2><div class="notes">'+th.map(function(t){return '<div class="thought"><p>'+esc(t)+'</p></div>';}).join("")+'</div>';
  var ut=Array.isArray(D.untimed)?D.untimed.filter(function(x){return x&&typeof x==="object";}):[];
  if(ut.length)h+='<h2 class="sec">没有具体时间的微信 <small>账本里只记了当天，没有几点</small></h2><div class="notes">'+ut.map(function(u){return '<div class="untimed"><b>'+esc(u.who||"")+'</b><span>'+esc(u.event||"")+'</span>'+(u.kind?'<span class="k">'+esc(u.kind)+'</span>':'')+'</div>';}).join("")+'</div>';
  el.innerHTML=h;
}
function buildSources(){
  var el=$("s-src"),S=D.sources&&typeof D.sources==="object"?D.sources:{},ks=Object.keys(S);
  var gen=D.generated?'<div class="gen">生成于 '+esc(String(D.generated).replace("T"," "))+(D.phone?' · 手机 '+esc(D.phone):'')+'</div>':'';
  if(!ks.length){el.innerHTML='<div class="srcs">'+gen+'</div>';return;}
  el.innerHTML='<details class="srcs"><summary>数据来源状态（'+ks.filter(function(k){return S[k]&&S[k].ok;}).length+'/'+ks.length+' 有数据）</summary><div class="sl">'+ks.map(function(k){
    var s=S[k]||{},cls=s.error?"bad":(s.ok?"":"none");
    return '<span class="si '+cls+'"><i></i>'+esc(k)+' '+(s.error?'<span class="er">出错：'+esc(s.error)+'</span>':(s.ok?(isNum(s.n)?s.n+' 条':'有'):'没有数据'))+'</span>';
  }).join("")+'</div>'+gen+'</details>';
}

/* ---------- 浮窗 ---------- */
var tip=$("tip");
function showTip(el,x,y){
  if(el.classList.contains("mbk")){
    var mm=MISS[+el.getAttribute("data-mi")];if(!mm)return;
    tip.innerHTML='<b>这段没理解到</b><div class="t2">'+hm(mm.s)+'–'+hm(mm.e)+' · '+dur(mm.e-mm.s)+'</div>'+(mm.why?'<div class="t3">'+esc(mm.why)+'</div>':'');
    tip.hidden=false;moveTip(x,y);return;
  }
  if(el.classList.contains("gp")){
    var g=(GAPS[el.getAttribute("data-lane")]||[])[+el.getAttribute("data-gi")];if(!g)return;
    var gh=g.kind==="rule"?"按规矩不拍（不是设备没拿到）":(g.kind==="part"?"这条线有一部分来源没拿到":"没有数据（不是没发生事）");
    tip.innerHTML='<b>'+gh+'</b><div class="t2">'+esc(el.getAttribute("data-lane"))+' · '+hm(g.s)+'–'+hm(g.e)+' · '+dur(g.e-g.s)+'</div>'+((g.what||g.why)?'<div class="t3">'+esc((g.what?g.what+"：":"")+g.why)+'</div>':'');
    tip.hidden=false;moveTip(x,y);return;
  }
  var e=byId.get(el.getAttribute("data-id"));if(!e)return;
  var t=e.s===e.e?hm(e.s):hm(e.s)+"–"+hm(e.e)+" · "+dur(e.e-e.s);
  var dt=e.detail&&oneLine(e.detail)!==e.title?e.detail:"";
  tip.innerHTML='<b>'+uqH(e)+esc(pre(e)+(e.title||kindZh(e.kind)))+'</b><div class="t2">'+esc(e.lane)+' · '+esc(kindZh(e.kind))+' · '+t+'</div>'+(e.place?'<div class="t2">地点：'+esc(e.place)+'</div>':'')+(dt?'<div class="t3">'+esc(dt)+'</div>':'');
  tip.hidden=false;moveTip(x,y);
}
function moveTip(x,y){
  var w=tip.offsetWidth,h=tip.offsetHeight,nx=x+14,ny=y+16;
  if(nx+w>window.innerWidth-8)nx=Math.max(8,x-w-14);
  if(ny+h>window.innerHeight-8)ny=Math.max(8,y-h-14);
  tip.style.left=nx+"px";tip.style.top=ny+"px";
}

/* ---------- 事件绑定 ---------- */
function bind(){
  document.addEventListener("click",function(ev){
    var t=ev.target;if(!t.closest)return;
    var b;
    if((b=t.closest("[data-jump]"))){jumpTo(b.getAttribute("data-jump"));return;}
    if((b=t.closest("[data-sel]"))){select(b.getAttribute("data-sel"),{scroll:true});return;}
    if((b=t.closest("[data-core-go]"))){pinCore(+b.getAttribute("data-core-go"),{scroll:true,keep:true});return;}
    if((b=t.closest("[data-act]"))){var a=b.getAttribute("data-act");if(a==="clear")clearFocus();else if(a==="locate"){if(st.sel)revealX(st.sel);scrollToChart();}return;}
    if((b=t.closest("[data-z]"))){st.hour=null;setZoom(+b.getAttribute("data-z"));return;}
    if((b=t.closest("[data-zoom-hour]"))){focusHour(+b.getAttribute("data-zoom-hour"));return;}
    if((b=t.closest("[data-hr-all]"))){toggleAllHours();return;}
    if((b=t.closest(".core"))){pinCore(+b.getAttribute("data-core"),{scroll:true});return;}
    if((b=t.closest("[data-hr-t]"))){toggleHour(+b.getAttribute("data-hr-t"));return;}
    if((b=t.closest(".ev"))&&t.closest("#chart")){tip.hidden=true;select(b.getAttribute("data-id"),{toggle:true});return;}
    if(t.closest("#chart")&&!t.closest(".lane-l")&&(st.sel||st.core!=null)){clearFocus();}
  });
  $("detail").addEventListener("toggle",function(ev){var d=ev.target;if(d&&d.classList&&d.classList.contains("d-meta")&&d.open)xmLoad(d);},true);      /* toggle 不冒泡，用捕获 */
  var chart=$("chart");
  function tipEl(t){return t.closest?(t.closest(".ev")||t.closest(".gp")||t.closest(".mbk")):null;}
  chart.addEventListener("mouseover",function(ev){var e=tipEl(ev.target);if(e)showTip(e,ev.clientX,ev.clientY);});
  chart.addEventListener("mousemove",function(ev){if(!tip.hidden){var e=tipEl(ev.target);if(e)moveTip(ev.clientX,ev.clientY);else tip.hidden=true;}});
  chart.addEventListener("mouseout",function(ev){var e=tipEl(ev.target);if(e&&!(ev.relatedTarget&&e.contains(ev.relatedTarget)))tip.hidden=true;});
  $("s-core").addEventListener("mouseover",function(ev){var c=ev.target.closest&&ev.target.closest(".core");if(!c)return;var i=+c.getAttribute("data-core");if(st.hov!==i){st.hov=i;refresh();}});
  $("s-core").addEventListener("mouseout",function(ev){var c=ev.target.closest&&ev.target.closest(".core");if(!c)return;if(ev.relatedTarget&&c.contains(ev.relatedTarget))return;if(st.hov!=null){st.hov=null;refresh();}});
  $("noise").addEventListener("change",function(){
    st.noise=this.checked;st.force=computeForce();drawChart();refresh();buildHours();syncHash();
  });
  document.addEventListener("keydown",function(ev){
    if(ev.key==="Escape"&&airEl&&!airEl.hidden){ev.preventDefault();closeAiReader();return;}
    if(ev.key==="Escape"&&(st.sel||st.core!=null))clearFocus();
    var t=ev.target;
    if((ev.key==="Enter"||ev.key===" ")&&t&&t.getAttribute&&t.getAttribute("data-hr-t")!=null){ev.preventDefault();toggleHour(+t.getAttribute("data-hr-t"));}
  });
  var rt=null,lastW=$("cwrap").clientWidth;
  window.addEventListener("resize",function(){clearTimeout(rt);rt=setTimeout(function(){var w=$("cwrap").clientWidth;if(Math.abs(w-lastW)>6){lastW=w;drawChart();refresh();}},150);});
  window.addEventListener("hashchange",function(){readHash();applyAll(false);});
}

/* ---------- 从 URL 片段恢复状态 ---------- */
function readHash(){
  var o={};
  location.hash.replace(/^#/,"").split("&").forEach(function(kv){
    if(!kv)return;var i=kv.indexOf("="),k=i<0?kv:kv.slice(0,i),v="";
    try{v=i<0?"":decodeURIComponent(kv.slice(i+1));}catch(x){v=kv.slice(i+1);}
    o[k]=v;
  });
  var z=+o.z;st.zoom=[24,12,6,3,1].indexOf(z)>=0?z:24;
  st.noise=o.noise==="1";
  st.hour=(o.h!=null&&o.h!==""&&+o.h>=0&&+o.h<24)?Math.floor(+o.h):null;
  st.sel=(o.sel&&byId.has(o.sel))?o.sel:null;
  st.core=(!st.sel&&o.core!=null&&CORE[+o.core])?+o.core:null;
  st.hov=null;
  if(o.open)o.open.split(",").forEach(function(x){var n=parseInt(x,10);if(n>=0&&n<24)hrOpen.add(n);});
  return o;
}
function applyAll(first){
  $("noise").checked=st.noise;
  Array.prototype.forEach.call(document.querySelectorAll("#zoomseg button"),function(b){b.classList.toggle("on",+b.getAttribute("data-z")===st.zoom);});
  st.force=computeForce();
  var center=null,firstStart=null,wrap=$("cwrap");
  if(st.hour!=null)center=st.hour*3600+1800;
  else if(st.sel&&byId.has(st.sel))center=(byId.get(st.sel).s+byId.get(st.sel).e)/2;
  else if(st.core!=null&&CORE[st.core]&&CORE[st.core].range)center=(CORE[st.core].range[0]+CORE[st.core].range[1])/2;
  else if(first){
    var f=EV.filter(function(e){return e.imp>=1&&e.kind!=="stay";}).map(function(e){return e.s;}).sort(function(a,b){return a-b;});
    if(f.length)firstStart=f[Math.floor(f.length/2)];  /* 窄屏一开始就对着当天活动最集中的地方 */
  }
  PPS=0;
  drawChart(center);
  if(center==null&&firstStart!=null&&W>wrap.clientWidth-LWc)wrap.scrollLeft=firstStart*PPS-(wrap.clientWidth-LWc)/2;
  refresh();renderDetail();buildHours();
}

/* ---------- 启动 ---------- */
function init(){
  buildTop();buildTodo();buildReadingJumps();buildStory();buildCore();
  // A link from the cross-day reader targets a rendered thread, even in a file copy.
  if(location.hash.indexOf("#th-")===0){
    var target=null;
    try{target=$(decodeURIComponent(location.hash.slice(1)));}catch(e){}
    if(target&&target.classList.contains("vp")){
      window.addEventListener("load",function(){
        window.requestAnimationFrame(function(){
          target.tabIndex=-1;target.focus({preventScroll:true});
          target.scrollIntoView({block:target.offsetHeight>window.innerHeight-100?"start":"center",behavior:"instant"});
        });
      },{once:true});
    }
  }
  bindTd();bindRef();renderAllTd();
  TLFB.init({type:"day",day:DAY,base:WEBB,ctx:pageCtx,onStatus:onStatus});
  if(!EV.length){
    $("s-chart").innerHTML='<h2 class="sec">泳道时间线</h2><div class="card empty">这一天还没有记录到事件。<br><span class="muted">手机没连上、采集器没跑，或者这天确实什么都没发生。</span></div>';
    buildNotes();buildSources();bindNavUX();return;
  }
  buildChartShell();
  var o=readHash();
  prepLinks();buildNotes();buildSources();
  applyAll(true);
  bind();
  bindNavUX();
  if(o.sel||o.core!=null||o.h!=null){setTimeout(function(){scrollToChart(true);},0);}
}
init();
})();
"""


# ------------------------------------------------------------------ 每日页
_DAY_SHELL = r"""<!doctype html>
<html lang="zh-CN" data-skin="swiss"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>__BASE_CSS____FB_CSS____DAY_CSS__</style></head>
<body><div class="wrap">
<header id="top" class="top"></header>
<nav id="qnav" class="qnav" aria-label="快捷导航"></nav>
<div id="s-fbbar"></div>
<div id="s-fb"></div>
<div id="s-unnamed"></div>
<section id="s-run"></section>
<section id="s-todo"></section>
<section id="s-story"></section>
<section id="s-core"></section>
<section id="s-chart"></section>
<section id="s-hours"></section>
<section id="s-notes"></section>
<section id="s-src"></section>
<nav id="bot-pager" class="bot-pager" aria-label="底部翻页"></nav>
<noscript><p class="muted">这个页面需要 JavaScript 才能显示时间线。</p></noscript>
</div>
<button type="button" id="btt" class="btt" aria-label="回到顶部" title="回到顶部">↑</button>
<div id="tip" class="tip" hidden></div>
<script type="application/json" id="payload">__PAYLOAD__</script>
<script id="tl-fb-kit">__FB_JS__</script>
<script>__JS__</script>
</body></html>
"""


def _with_line_gaps(data):
    """电脑线、眼镜（画面泳道）交的覆盖说明随时会更新（眼镜每半小时一次），事件文件里存的缺口是建那一刻的、也不许为这个重建事件：
    出页面时按现有覆盖说明刷新这两条泳道的缺口（tl/coverage.py line_gaps），不改 data、不改事件文件。
    事件文件没有 gaps 字段的（早期文件、测试数据）不动；读不到、出错一律保留原样，不影响出页面。"""
    day = data.get("day")
    if not _day_ok(day) or not isinstance(data.get("gaps"), dict):
        return data
    try:
        from . import coverage
        lg = coverage.line_gaps(day, data.get("cutoff"))
    except Exception:  # noqa: BLE001
        return data
    gaps = dict(data["gaps"])
    for lane, gl in lg.items():
        if gl:
            gaps[lane] = gl
        else:
            gaps.pop(lane, None)
    return dict(data, gaps=gaps)


# 原话核对（2026-10-17）：skel/publish.py 在飞书、知识库页里给每条决定/待办的原话标「✓ 原文找到 / ≈ 只找到大半 / ✗ 原文没找到」，结果在 理解/<日>/06_check.json。
# 网页上也要有（publish 的「⚠️ N 条原话在原文没找到（网页有✗）」指的就是它）：出页面时把没找到（missing）、只找到大半（partial）的标进对应条目（字段 qc），页面在条目下面写一行红字/琥珀字。
# 找到（exact）的不标，免得每条都挂一个对勾；没有原话的、原话太短不算核实的也不标。
# 对应关系：新格式（有 threads）——06_check.json 的 idx 是成稿候选的序号，skel.edit._meta.map[kind] 把候选序号对到综合判断（edit）里的序号，shown / folded 就是 edit 按 show 分成的两份、顺序不变；
#   文字、原话和 edit 对不上（说明这份核对是老成稿的）就不标。旧格式——按（决定|待办，正文）对。读不到文件、格式不对一律不标，不影响出页面。
def _quote_checks(data):
    day = data.get("day")
    if not _day_ok(day):
        return None
    chk = core.load_json(os.path.join(core.TL_ROOT, "理解", day, "06_check.json"))
    its = chk.get("items") if isinstance(chk, dict) else None
    if not isinstance(its, list):
        return None
    its = [i for i in its if isinstance(i, dict)]
    return {"all": {(i.get("kind"), i.get("idx")): i for i in its},
            "text": {(i.get("kind"), str(i.get("text") or "").strip()): i["status"] for i in its if i.get("status") in ("missing", "partial")}}


def _with_quote_checks(data):
    """给 shown / folded（新格式）或顶层 decisions / todos（旧格式）里原话没找到的条目加 qc = "missing" | "partial"。返回新 dict，不改传进来的 data；没有要标的就原样返回。"""
    try:
        qc = _quote_checks(data)
        if not qc or not any(i.get("status") in ("missing", "partial") for i in qc["all"].values()):
            return data
        out = dict(data)
        if _has_threads(data):
            ed = (data.get("skel") or {}).get("edit")
            mp = ((ed or {}).get("_meta") or {}).get("map") if isinstance(ed, dict) else None
            if not isinstance(mp, dict):
                return data
            for kind in ("decisions", "todos"):
                src = ed.get(kind) if isinstance(ed.get(kind), list) else []
                inv = {j: int(i) for i, j in (mp.get(kind) or {}).items() if str(i).isdigit()}
                for key, flag in (("shown", True), ("folded", False)):
                    lst = (data.get(key) or {}).get(kind)
                    part = [(j, x) for j, x in enumerate(src) if isinstance(x, dict) and bool(x.get("show")) == flag]
                    if not isinstance(lst, list) or len(lst) != len(part):
                        continue
                    new = []
                    for it, (j, x) in zip(lst, part):
                        c = qc["all"].get((kind, inv.get(j))) or {}
                        if c.get("status") in ("missing", "partial") and isinstance(it, dict) and it.get("text") == x.get("text") and str(it.get("quote") or "") == str(c.get("quote") or ""):
                            it = dict(it, qc=c["status"])
                        new.append(it)
                    out[key] = dict(out.get(key) or {}, **{kind: new})
        else:
            for kind in ("decisions", "todos"):
                lst = data.get(kind)
                if isinstance(lst, list):
                    out[kind] = [dict(it, qc=qc["text"][(kind, str(it.get("text") or "").strip())]) if isinstance(it, dict) and (kind, str(it.get("text") or "").strip()) in qc["text"] else it for it in lst]
        return out
    except Exception:  # noqa: BLE001
        return data


# 页面瘦身（2026-10-17）：手机 App「时间线」标签每分钟取一次整页，10-16 的日页曾有 38 万字节，其中 25 万是嵌进去的数据。
# 事件文件（events/<日>.json）原样保留；只在出页面时给嵌进页面的那份去掉页面用不到的部分：
#   - skel（理解骨架的原始成稿、综合判断原文、编号映射，一天 4.8 万字节）、people、misc：页面脚本不读，tl/pageitems.py、skel/learn.py 读页面时也不用；
#   - ledger（挂着的事）：只保留带 judge（研判）的条目、只留页面用的字段（_LEDGER_KEEP），页面画成「挂着的事」那一块；没有任何一条带 judge 就整个去掉（和以前一字不差）；
#   - 新格式（有 threads）的页面只读 threads / shown / folded，顶层的 decisions、todos、questions 是它们的重复，去掉；旧格式（没有 threads）照旧保留；
#   - 事件的 meta：页面脚本只用下面这几个键（画图、配色、缩略图），其余只在详情面板「更多信息」里列出来（路径、包名、录音行数、画面文字逐字稿……，
#     其中 texts_full 和 detail 里「画面文字（逐字）」是同一份），改成点开「更多信息」时按需取（GET /api/event-meta）；事件上留一个 xm=1 表示「还有更多信息可取」。
_META_KEEP = ("unsure", "kind", "me", "total", "mode", "km", "steps", "thumbs")
_DROP_TOP = ("skel", "people", "misc")
_LEDGER_KEEP = ("ledger_id", "text", "who", "status", "change", "note", "show", "judge")
_DROP_TOP_THREADS = ("decisions", "todos", "questions")


def _has_threads(data):
    th = data.get("threads")
    return isinstance(th, list) and any(isinstance(t, dict) and t.get("title") for t in th)


def _slim_ledger(led):
    """events 文件的 ledger（edit 的账本变化清单）→ 嵌进页面的那份：只留带 judge（研判）的条目，每条只留 _LEDGER_KEEP 里的字段；没有就返回 None（整个 ledger 不嵌）。"""
    if not isinstance(led, list):
        return None
    out = [{k: x[k] for k in _LEDGER_KEEP if k in x} for x in led if isinstance(x, dict) and isinstance(x.get("judge"), dict) and x["judge"]]
    return out or None


def _slim_event(e):
    m = e.get("meta") if isinstance(e, dict) else None
    if not isinstance(m, dict) or not m:
        return e
    out = dict(e)
    keep = {k: v for k, v in m.items() if k in _META_KEEP}
    if keep:
        out["meta"] = keep
    else:
        out.pop("meta")
    if any(k != "thumbs" for k in m):      # 「更多信息」列出 thumbs 以外的所有键
        out["xm"] = 1
    return out


def _slim_data(data):
    """嵌进页面的那份数据（不改传进来的 data、不改事件文件）。"""
    out = {k: v for k, v in data.items() if k not in _DROP_TOP and k != "ledger"}
    led = _slim_ledger(data.get("ledger"))
    if led:
        out["ledger"] = led
    if _has_threads(data):
        for k in _DROP_TOP_THREADS:
            out.pop(k, None)
    if isinstance(out.get("events"), list):
        out["events"] = [_slim_event(e) for e in out["events"]]
    return out


def render_day(data, prev_day=None, next_day=None):
    """一天的完整 HTML（单文件，数据嵌在页面里，渲染在页面 JS 里）。"""
    if not isinstance(data, dict):
        raise TypeError("render_day 需要 dict")
    data = _slim_data(_with_quote_checks(_with_line_gaps(data)))
    day = data.get("day")
    nav = {"prev": prev_day if _day_ok(prev_day) else None, "next": next_day if _day_ok(next_day) else None}
    if _messages_href():
        nav["messages"] = _messages_href()
    payload = {"data": data, "nav": nav, "weekday": _weekday(day) if _day_ok(day) else "", "web": {"base": webcfg.base_url()}}
    title = f"{day or '时间线'} · 个人时间线"
    return (_DAY_SHELL.replace("__TITLE__", _e(title)).replace("__BASE_CSS__", _BASE_CSS).replace("__FB_CSS__", fbkit.CSS).replace("__DAY_CSS__", _DAY_CSS)
            .replace("__FB_JS__", fbkit.JS).replace("__JS__", _DAY_JS).replace("__PAYLOAD__", _payload(payload, compact=True)))


# ------------------------------------------------------------------ 总览页
def _heat(events):
    """24 小时每小时 imp>=1 的事件数；跨小时的事件每个小时都算（超过 2 小时的长事件只算起点那个小时）。"""
    cnt = [0] * 24
    for ev in events if isinstance(events, list) else []:
        if not isinstance(ev, dict) or not _num(ev.get("s")):
            continue
        imp = ev.get("imp", 1)
        if not _num(imp) or imp < 1:
            continue
        s = ev["s"]
        e = ev["e"] if _num(ev.get("e")) else s
        h0 = max(0, min(23, int(s // 3600)))
        h1 = max(h0, min(23, int(max(s, e - 1) // 3600)))
        if h1 - h0 > 1:
            h1 = h0
        for h in range(h0, h1 + 1):
            cnt[h] += 1
    return cnt


def _nodata_hours(d):
    """没有关键来源数据的小时（灰斜纹）。优先用数据里的 hours_nodata；没有就用 gaps 推（位置/手机/录音/对话里至少 3 个超过半小时缺数据）。旧文件没有这两个字段 = 没缺口。"""
    hn = d.get("hours_nodata")
    if isinstance(hn, list):
        return {int(x) for x in hn if str(x).isdigit() and 0 <= int(x) < 24}
    gaps = d.get("gaps")
    if not isinstance(gaps, dict):
        return set()
    out = set()
    for h in range(24):
        lo, hi, miss = h * 3600, h * 3600 + 3600, 0
        for lane in ("位置", "手机", "录音", "对话"):
            tot = 0
            for g in gaps.get(lane) or []:
                if isinstance(g, dict) and _num(g.get("s")) and _num(g.get("e")):
                    tot += max(0, min(g["e"], hi) - max(g["s"], lo))
            miss += tot >= 1800
        if miss >= 3:
            out.add(h)
    return out


def _heat_level(n):
    return 0 if n <= 0 else 1 if n == 1 else 2 if n <= 3 else 3 if n <= 6 else 4


def _first_sentence(text):
    """总览卡片上的一句：取第一句，整句写全，不在半句截断加「…」（本人 10-16：缩短可以，但要是完整的一句话）。"""
    text = " ".join(str(text).split())
    m = re.search(r"[。！？!?]", text)
    return text[:m.end()] if m else text


def _auto_line(d):
    """没有叙述的天：用数字拼一句话。"""
    sm = d.get("summary") if isinstance(d.get("summary"), dict) else {}
    bits = []
    if _num(sm.get("screen_min")):
        bits.append(f"手机亮屏 {_fmt_min(sm['screen_min'])}")
    use = {}
    for ev in d.get("events") or []:
        if isinstance(ev, dict) and ev.get("kind") == "app" and _num(ev.get("s")) and _num(ev.get("e")):
            use[ev.get("title", "")] = use.get(ev.get("title", ""), 0) + ev["e"] - ev["s"]
    top = [k for k, _ in sorted(use.items(), key=lambda kv: -kv[1]) if k][:2]
    if top:
        bits.append("用得最多的是" + "、".join(top))
    if _num(sm.get("calls")) and sm["calls"] > 0:
        bits.append(f"{sm['calls']} 次通话")
    if _num(sm.get("places")) and sm["places"] > 0:
        bits.append(f"去过 {sm['places']} 处")
    return ("，".join(bits) + "。") if bits else "这天记录很少。"


def _phone_label(days):
    keys = {d.get("phone") for d in days if isinstance(d, dict) and d.get("phone")}
    names = []
    for k in sorted(keys):
        label = None
        try:
            import devices  # core 已把 scripts/ 放进 sys.path
            label = devices.all_devices().get(k, {}).get("label")
        except Exception:
            pass
        names.append(str(label or k))
    return "、".join(names) if names else "手机"


def _phone_source_note(ds):
    """总览页顶部那句里「数据来自 X 手机」：只在手机线或手机端 App 线开着时才写（只装电脑线的人不该看到一个不存在的手机）；开着但手机还没登记，写「手机还没登记」。"""
    import prconfig
    if prconfig.get("lines.phone") or prconfig.get("lines.app"):
        try:
            import devices  # core 已把 scripts/ 放进 sys.path
            registered = bool(devices.all_devices())
        except Exception:
            registered = True
        if not registered:
            return " · 手机还没登记，先只有电脑上的记录"      # 选了手机线但清单里没有手机：不写一个不存在的「main 手机」
        return f" · 数据来自 {_e(_phone_label(ds))} 手机"
    return ""


def _index_card(d):
    day = d.get("day")
    sm = d.get("summary") if isinstance(d.get("summary"), dict) else {}
    story = (d.get("story") or "").strip() if isinstance(d.get("story"), str) else ""
    if story:
        line, auto = _first_sentence(story), ""
    else:
        pts = sm.get("points")
        if isinstance(pts, list) and pts and isinstance(pts[0], str):
            line, auto = _first_sentence(pts[0]), ""
        else:
            line, auto = _auto_line(d), " auto"

    def comparable(value):
        return "".join(str(value).split()).rstrip("。！？!?.")

    cores = [c for c in (d.get("core") or []) if isinstance(c, dict) and c.get("title")
             and comparable(c["title"]) != comparable(line)][:3]
    ctags = "".join(
        f'<span class="ct i{c.get("imp") if c.get("imp") in (1, 2, 3) else 1}"><i></i><span>{_e(c["title"])}</span></span>' for c in cores)
    mini = []
    if _num(sm.get("steps")):
        mini.append(f'<span>步数 <b>{int(sm["steps"]):,}</b></span>')
    if _num(sm.get("screen_min")):
        mini.append(f'<span>亮屏 <b>{_e(_fmt_min(sm["screen_min"]))}</b></span>')
    if _num(sm.get("speech_min")):
        mini.append(f'<span>人声 <b>{_e(_fmt_min(sm["speech_min"]))}</b></span>')
    if _num(sm.get("places")):
        mini.append(f'<span>去过 <b>{int(sm["places"])}</b> 处</span>')
    tel = [x for x in (("通话", sm.get("calls")), ("短信", sm.get("sms"))) if _num(x[1]) and x[1] > 0]
    if tel:
        mini.append("<span>" + " · ".join(f"{k} <b>{int(v)}</b>" for k, v in tel) + "</span>")
    if _num(sm.get("notify_kept")):
        mini.append(f'<span>通知 <b>{int(sm["notify_kept"])}</b></span>')
    nds = len([x for x in (d.get("decisions") or []) if isinstance(x, dict)])
    ntd = len([x for x in (d.get("todos") or []) if isinstance(x, dict)])
    if nds or ntd:
        mini.insert(0, f'<span class="dtb">决定 <b>{nds}</b> · 待办 <b>{ntd}</b></span>')
    cnt = _heat(d.get("events"))
    nd, cut = _nodata_hours(d), d.get("cutoff")
    cells = []
    for h, n in enumerate(cnt):
        if _num(cut) and cut < 86400 and h * 3600 >= cut:
            cells.append(f'<i class="fut" title="{h:02d} 时 · 还没到"></i>')
        elif h in nd and n == 0:
            cells.append(f'<i class="nd" title="{h:02d} 时 · 还没有数据"></i>')
        else:
            cells.append(f'<i class="h{_heat_level(n)}" title="{h:02d} 时 · {n} 件事"></i>')
    cells = "".join(cells)
    headline = d.get("headline")
    extra = f' data-headline="{_e(headline)}"' if isinstance(headline, str) and comparable(headline) != comparable(line) else ""
    return (f'<a class="card day" data-day="{_e(day)}"{extra} href="{_e(day)}.html"><div class="dh"><span class="d">{int(day[5:7])}月{int(day[8:10])}日</span>'
            f'<span class="w">{_e(_weekday(day))}</span><span class="y">{_e(day[:4])}</span></div>'
            f'<div class="st{auto}">{_e(line)}</div>'
            + (f'<div class="cts">{ctags}</div>' if ctags else "")
            + (f'<div class="mini">{"".join(mini)}</div>' if mini else "")
            + f'<div class="heat">{cells}</div><div class="hx"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></a>')


def rollup_items(ds, n_days=7):
    """总览页「近几天的待办和提醒」实际显示的待办，按页面从上到下：[(日期, [待办 dict])]。
    render_index 画页面和写 payload（页面条目快照，tl/pageitems.py 读）都走这个，序号对得上。"""
    out = []
    for d in ds[:n_days]:
        items = [t for t in (d.get("todos") or []) if isinstance(t, dict) and t.get("text") and t.get("kind") != "提醒"] or \
                [t for t in (d.get("todos") or []) if isinstance(t, dict) and t.get("text")][:3]
        if items:
            out.append((d["day"], items[:8]))
    return out


def _index_payload_items(ds):
    out = []
    for day, items in rollup_items(ds):
        for t in items:
            out.append({"n": len(out) + 1, "day": day, "kind": "待办", "who": str(t.get("who") or ""), "text": str(t["text"]), "when": str(t.get("when") or ""),
                        "ledger_id": str(t.get("ledger_id") or "")})
    return out


def _todo_rollup(ds, n_days=7):
    """近几天的待办和提醒汇总（最要紧的放在总览最前）。每条待办带序号（data-n，和 payload 的 items 对得上），
    已办、不用做了的由页面脚本按 /api/status 实时收进每天下面的「已处理」，在等的、已安排的标出来。"""
    blocks, n = [], 0
    # 与日页 aiGroup 一致。只标注分工，不改变反馈快照的条目顺序和编号。
    agent_days = {d["day"] for d in ds[:n_days] if isinstance(d.get("agent"), list)}
    for day, items in rollup_items(ds, n_days):
        lis = []
        for t in items:
            n += 1
            who = t.get("who") if t.get("who") and t["who"] != "本人" else ""
            judge = t.get("judge")
            owner = str(judge.get("owner") or "").strip() if day in agent_days and isinstance(judge, dict) else ""
            if owner != "AI" and str(t.get("kind") or "").strip() == "等对方":
                owner = "对方"
            role = {"对方": "等对方", "AI": "AI 代办"}.get(owner, "")
            badge = f'<small class="td-role">{role}</small>' if role else ""
            lis.append(
                f'<li data-n="{n}" data-t="{_e(t["text"])}" data-w="{_e(t.get("who") or "")}">{badge}<span class="tx">{("<b>" + _e(who) + "：</b>") if who else ""}{_e(t["text"])}'
                f'{(" <span class=wh>⏰ " + _e(t["when"]) + "</span>") if t.get("when") and t["when"] != "未定" else ""}</span><div class="stm"></div></li>')
        blocks.append(f'<div class="tdd" data-day="{_e(day)}"><a href="{_e(day)}.html">{int(day[5:7])}月{int(day[8:10])}日</a><div class="tdc"><ul class="tdm">{"".join(lis)}</ul></div></div>')
    if not blocks:
        return ""
    return ('<h2 class="sec tdr-h">近几天的待办和提醒 <small class="tdsum" id="tdsum"></small></h2><div class="card tdr" id="tdr">' + "".join(blocks) + "</div>")


_INDEX_JS = r"""
(function(){
"use strict";
var P=JSON.parse(document.getElementById("payload").textContent), WEBB=(P.web&&P.web.base)||"";
function $(id){return document.getElementById(id);}
function ctx(){      /* 交反馈时看到哪一条（日期#序号）、展开了哪几天的「已处理」 */
  var view="",open=[],lis=document.querySelectorAll("#tdr li[data-n]"),i;
  for(i=0;i<lis.length;i++){var r=lis[i].getBoundingClientRect();if(r.height&&r.bottom>80){view=lis[i].closest(".tdd").getAttribute("data-day")+"#"+lis[i].getAttribute("data-n");break;}}
  Array.prototype.forEach.call(document.querySelectorAll("#tdr details.tdfold[open]"),function(d){var b=d.closest(".tdd");if(b)open.push("done-"+b.getAttribute("data-day"));});
  return {open:open,view:view};
}
/* 近几天的待办：账本里已办、不用做了的收进每天下面的「已处理」，在等的、已安排的标出来，本人反馈过的写「已反馈 时刻」和处理结果。实时读 /api/status，不是发布时写死的 */
function render(S){
  var root=$("tdr");if(!root||!TLFB.CAN)return;
  var sm=$("tdsum");
  if(S.err||!S.loaded){
    if(sm)sm.textContent=S.loaded?"暂时无法更新，保留上次的状态":"暂时读不到处理状态";
    return;
  }
  var blocks=root.querySelectorAll(".tdd"),nAct=0,nDone=0,nOth=0;
  Array.prototype.forEach.call(blocks,function(b){
    var main=b.querySelector("ul.tdm"),fold=b.querySelector("details.tdfold"),wasOpen=!!(fold&&fold.open);
    var all=Array.prototype.slice.call(b.querySelectorAll("li[data-n]")).sort(function(x,y){return +x.getAttribute("data-n")-+y.getAttribute("data-n");});
    if(fold)fold.parentNode.removeChild(fold);
    all.forEach(function(li){main.appendChild(li);});
    var closed=[];
    all.forEach(function(li){
      var it=TLFB.find("待办",li.getAttribute("data-t"),li.getAttribute("data-w"),+li.getAttribute("data-n")),st=it&&it.st;
      ["done","drop","wait","sched"].forEach(function(c){li.classList.toggle("ls-"+c,!!st&&st.tone===c);});
      li.querySelector(".stm").innerHTML=TLFB.marksHtml(it);
      if(st&&(st.tone==="done"||st.tone==="drop")){closed.push(li);nDone++;}else if(st||li.querySelector(".td-role")){nOth++;}else{nAct++;}
    });
    if(closed.length){
      var d=document.createElement("details");d.className="tdfold";d.open=wasOpen;
      d.innerHTML='<summary>已处理 '+closed.length+' 件（已办 / 不用做了）</summary><ul></ul>';
      closed.forEach(function(li){d.querySelector("ul").appendChild(li);});
      b.querySelector(".tdc").appendChild(d);
    }
  });
  if(sm)sm.textContent="还要你处理 "+nAct+" 件 · 已处理 "+nDone+" 件"+(nOth?" · 等待、代办或已安排 "+nOth+" 件":"");
  var old=$("fbpg"),t=TLFB.pageNote();
  if(old)old.parentNode.removeChild(old);
  if(t){var d2=document.createElement("div");d2.id="fbpg";d2.className="fbpg";d2.textContent=t;root.parentNode.insertBefore(d2,root);}
}
function normSkin(s){return s==="aurora"||s==="holo"?"aurora":s==="pop"?"pop":"swiss";}
function applySkin(s,save){
  s=normSkin(s);document.documentElement.setAttribute("data-skin",s);
  if(save){try{localStorage.setItem("dp-skin",s);}catch(e){}}
  Array.prototype.forEach.call(document.querySelectorAll(".sksw button[data-sk]"),function(b){var on=b.getAttribute("data-sk")===s;b.classList.toggle("on",on);b.setAttribute("aria-pressed",String(on));});
}
window.dpSetSkin=function(s){applySkin(s,true);};
(function(){
  if(/GlasscamApp\//.test(navigator.userAgent||""))document.body.classList.add("in-app");
  var q=/[?&]skin=(swiss|aurora|pop|holo|paper)/.exec(location.search||"");
  var saved="";try{saved=localStorage.getItem("dp-skin")||"";}catch(e){}
  applySkin((q&&q[1])||saved||"swiss",false);
})();
document.addEventListener("click",function(ev){
  var b=ev.target&&ev.target.closest?ev.target.closest(".sksw button[data-sk]"):null;
  if(b){applySkin(b.getAttribute("data-sk"),true);return;}
  var j=ev.target&&ev.target.closest?ev.target.closest(".idx-jumps a[data-ym]"):null;
  if(j){
    ev.preventDefault();
    var m=$("m-"+j.getAttribute("data-ym"));
    if(m){m.open=true;m.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"});}
  }
});
(function(){
  var q=$("idx-q"),tip=$("idx-empty"),result=$("idx-result");
  if(!q)return;
  var months=Array.from(document.querySelectorAll("details.idx-month"),function(m){
    var cards=Array.from(m.querySelectorAll("a.day"),function(card){
      var day=card.dataset.day,month=+day.slice(5,7),date=+day.slice(8);
      var haystack=[day,day.slice(5).replace("-","/"),month+"/"+date,day.slice(0,4)+"年"+month+"月"+date+"日",
        card.querySelector(".dh .w").textContent,card.querySelector(".st").textContent,card.dataset.headline||""];
      Array.prototype.forEach.call(card.querySelectorAll(".ct"),function(c){haystack.push(c.textContent);});
      return {el:card,iso:day,text:haystack.join(" ").toLowerCase()};
    });
    return {el:m,link:document.querySelector('.idx-jumps a[data-ym="'+m.id.slice(2)+'"]'),cards:cards};
  });
  var searching=false;
  function termMatches(term,day){
    // A numeric month/day is an exact date, so 1/2 never matches 11/20.
    var m=/^(?:(\d{4})[年\/-])?(\d{1,2})[月\/-](\d{1,2})日?$/.exec(term);
    if(!m)return day.text.indexOf(term)!==-1;
    return (!m[1]||m[1]===day.iso.slice(0,4))&&+m[2]===+day.iso.slice(5,7)&&+m[3]===+day.iso.slice(8);
  }
  function filter(){
    var s=q.value.trim().toLowerCase(),terms=s.split(/\s+/),total=0;
    months.forEach(function(m){
      if(s&&!searching)m.before=m.el.open;
      var shown=0;
      m.cards.forEach(function(c){
        var ok=terms.every(function(t){return termMatches(t,c);});
        c.el.style.display=ok?"":"none";
        if(ok)shown++;
      });
      m.el.classList.toggle("is-empty",!shown);
      if(m.link)m.link.hidden=!shown;
      if(s)m.el.open=!!shown;
      else if(searching)m.el.open=m.before;
      m.el.querySelector("summary small").textContent=shown+" 天";
      total+=shown;
    });
    searching=!!s;
    result.textContent=(s?"找到 ":"共 ")+total+" 天";
    tip.classList.toggle("show",!!s&&!total);
  }
  q.addEventListener("input",filter);
  window.addEventListener("pageshow",filter);
  filter();
})();
TLFB.init({type:"index",base:WEBB,ctx:ctx,onStatus:render});
})();
"""


# ------------------------------------------------------------------ 总览页上方的「最近 7 天」和「往期周报」
# skel/weekly.py 每晚写 <TL_ROOT>/理解/_weekly/rolling.json（最近 7 天），周日那天另存 <ISO 年>-W<周>.json（周报）。
# 没有 rolling.json（或坏了）时这一块不显示，总览页和没有这个功能时一字不差（CSS 也只在显示时才加）。
# 注意：这一块里不放 li[data-n]、#tdr：待办汇总的序号（payload 的 items、反馈标记、tl/pageitems.py 的快照）靠它们对应。
_WEEKLY_CSS = r"""
.wkb{margin:0 0 18px}
.wkb-h{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;font-size:15px;margin:0 0 8px;font-weight:800}
.wkb-h small{font-weight:400;color:var(--ink3);font-size:12px}
.wkb-card{padding:14px 16px 8px}
.wkb-sum{margin:0 0 10px;font-size:15px;line-height:1.7;font-weight:700;color:var(--ink)}
.wkb-sec{padding:7px 0 5px;border-top:1px solid var(--line)}
.wkb-sec>summary{margin:0 0 4px;font-size:13px;font-weight:700;color:var(--accent);letter-spacing:.1px;cursor:pointer}
[data-skin="pop"] .wkb-sec>summary{color:#111}
.wkb-sec>summary .wkb-m{font-weight:400}
.wkb-sec ul{margin:0;padding-left:0;list-style:none;font-size:13.5px;line-height:1.7}
.wkb-sec li{margin:0 0 5px;padding-left:2px;word-break:break-word}
.wkb-d{display:inline-block;margin-right:6px;padding:0 7px;border-radius:999px;background:var(--accent-soft);color:var(--accent);font-size:11.5px;font-weight:700;font-variant-numeric:tabular-nums}
.wkb-m{color:var(--ink3);font-size:12px}
[data-skin="pop"] .wkb-card .wkb-m{color:#444}
.wkb-st{display:inline-block;margin-left:6px;padding:0 8px;border-radius:999px;background:var(--bg2);color:var(--ink2);font-size:11.5px}
.wkb-st.s1{background:var(--ok-soft);color:var(--ok)}.wkb-st.s2{background:var(--warn-soft);color:var(--warn)}.wkb-st.s3{background:var(--bad-soft);color:var(--bad)}
.wkb-p{display:block;margin-top:1px;color:var(--ink2)}
.wkb-vp li{color:var(--ink2)}
.wkb-past{margin-top:8px;font-size:13px}
.wkb-past>summary{cursor:pointer;color:var(--ink2);font-weight:600}
.wkb-one{margin:8px 0 0;padding:8px 14px;border:1px solid var(--line);border-radius:var(--r);background:var(--card)}
.wkb-one>summary{cursor:pointer;line-height:1.6}
.wkb-one>summary b{color:var(--ink)}
.wkb-none{color:var(--ink3);font-size:12.5px;margin:8px 0 0}
.wkb-gone{margin:2px 0 4px 2px}
@media(max-width:640px){.wkb-card{padding:12px 14px 6px}.wkb-sum{font-size:14.5px}.wkb-sec ul{font-size:13.5px}}
"""
_WK_STATE_CLS = {"推进中": "s2", "已落定": "s1", "卡住": "s3", "搁置": ""}


def _wk_read(path):
    """周报文件读成 dict；读不到、不是对象、没有起止日期就当没有。"""
    try:
        with open(path, encoding="utf-8") as f:
            w = json.load(f)
    except (OSError, ValueError):
        return None
    return w if isinstance(w, dict) and _day_ok(w.get("start")) and _day_ok(w.get("end")) else None


def _weekly_load():
    """(最近 7 天, [往期周报，新的在前])。rolling.json 不在或坏了返回 (None, [])。"""
    d = os.path.join(TL_ROOT, "理解", "_weekly")
    roll = _wk_read(os.path.join(d, "rolling.json"))
    if roll is None:
        return None, []
    past = []
    try:
        names = sorted(os.listdir(d), reverse=True)
    except OSError:
        names = []
    for fn in names:
        if re.fullmatch(r"\d{4}-W\d{2}\.json", fn):
            w = _wk_read(os.path.join(d, fn))
            if w:
                past.append(dict(w, iso=w.get("iso") or fn[:-5]))
    return roll, past


def _wk_rows(w, key):
    v = w.get(key)
    return [x for x in (v if isinstance(v, list) else []) if isinstance(x, dict)]


def _wk_s(x, k):
    return " ".join(str(x.get(k) or "").split())


def _ledger_closed():
    """{账本编号: 状态}：账本里现在是 done（已办）、dropped（不用做了）的条目。读不到账本就是空（调用方照旧全显示）。
    「最近 7 天」是夜里的快照，白天本人在飞书、网页上关掉的待办要按现在的账本去掉（checks-report 2026-10-17 §二.1）。"""
    try:
        from skel import ledger as L
        items = L.load().get("items") or []
    except Exception:  # noqa: BLE001  账本读不到不能挡住总览页
        return {}
    return {x["id"]: x["status"] for x in items if isinstance(x, dict) and x.get("id") and x.get("status") in ("done", "dropped")}


def _wk_body(w, closed=None):
    """一份周报 / 最近 7 天的正文：总括 + 各板块。文字一律写全，不截断。
    各板块默认折起，只显示「节名 · 条数」，点了再展开（本人 10-16：信息量大，手机上默认全展开约 3.5 屏太长；头部和加粗的总括那一句照常显示）。
    closed（{账本编号: 状态}）只在渲染「最近 7 天」时给：「还挂着，要你处理」「在等别人」里编号已办、已放弃的不列，节末加一句浅色小字说去掉了几条；
    没有编号的行照常显示。往期周报是当时的快照，不给 closed，不改。"""
    out = []
    if _wk_s(w, "summary"):
        out.append(f'<p class="wkb-sum">{_e(_wk_s(w, "summary"))}</p>')

    def sec(title, lis, cls="", gone=0):
        if lis or gone:
            note = f'<p class="wkb-m wkb-gone">另有 {gone} 条这几天已办或不用做了</p>' if gone else ""
            out.append(f'<details class="wkb-sec {cls}"><summary>{_e(title)} <span class="wkb-m">· {len(lis)}</span></summary>' + (f'<ul>{"".join(lis)}</ul>' if lis else "") + f"{note}</details>")

    def live(rows):
        """(还挂着的行, 去掉了几条)：closed 里有这行的账本编号就去掉。"""
        keep = [x for x in rows if not (closed and _wk_s(x, "ledger_id") in closed)]
        return keep, len(rows) - len(keep)

    def tag(x, k):
        return f'<b class="wkb-d">{_e(_wk_s(x, k))}</b>' if _wk_s(x, k) else ""

    def since(x):
        return f' <span class="wkb-m">{_e(_wk_s(x, "since"))} 起</span>' if _wk_s(x, "since") else ""

    sec("这周定了什么", [f'<li>{tag(x, "day")}{_e(_wk_s(x, "text"))}' + (f' <span class="wkb-m">（和{_e(_wk_s(x, "with"))}）</span>' if _wk_s(x, "with") else "") + "</li>"
                         for x in _wk_rows(w, "decided") if _wk_s(x, "text")])
    sec("各件事的进展", [f'<li><b>{_e(_wk_s(x, "title"))}</b>' + (f'<span class="wkb-st {_WK_STATE_CLS.get(_wk_s(x, "state"), "")}">{_e(_wk_s(x, "state"))}</span>' if _wk_s(x, "state") else "")
                         + f'<span class="wkb-p">{_e(_wk_s(x, "text"))}</span></li>' for x in _wk_rows(w, "progress") if _wk_s(x, "text")])
    rows, gone = live([x for x in _wk_rows(w, "pending") if _wk_s(x, "text")])
    sec("还挂着，要你处理", [f'<li>{_e(_wk_s(x, "text"))}{since(x)}</li>' for x in rows], gone=gone)
    rows, gone = live([x for x in _wk_rows(w, "waiting") if _wk_s(x, "text")])
    sec("在等别人", [f'<li>' + (f'<b>{_e(_wk_s(x, "who"))}</b>：' if _wk_s(x, "who") else "") + f'{_e(_wk_s(x, "text"))}{since(x)}</li>' for x in rows], gone=gone)
    sec("下周要留意", [f'<li>{tag(x, "when")}{_e(_wk_s(x, "text"))}</li>' for x in _wk_rows(w, "ahead") if _wk_s(x, "text")])
    sec("往来多的人", [f'<li><b>{_e(_wk_s(x, "who"))}</b>' + (f' <span class="wkb-m">{int(x["days"])} 天</span>' if isinstance(x.get("days"), int) and x["days"] > 0 else "")
                      + f'：{_e(_wk_s(x, "why"))}</li>' for x in _wk_rows(w, "people") if _wk_s(x, "who") and _wk_s(x, "why")])
    sec("建议建声纹", [f'<li>{_e(_wk_s(x, "text"))}</li>' for x in _wk_rows(w, "voiceprint_suggest") if _wk_s(x, "text")], "wkb-vp")
    return "".join(out)


def _wk_md(day):
    return f"{day[5:7]}-{day[8:10]}"


def _weekly_block():
    """(HTML, CSS)：总览页上方的「最近 7 天」和下面可展开的「往期周报」。没有 rolling.json 返回 ("", "")。"""
    roll, past = _weekly_load()
    if roll is None:
        return "", ""
    gen = str(roll.get("generated") or "")
    n = len([d for d in (roll.get("days_with_data") or []) if isinstance(d, str)])
    meta = f"{_wk_md(roll['start'])} 至 {_wk_md(roll['end'])}" + (f" · 有记录 {n} 天" if n else "") + (f" · {gen[5:16].replace('T', ' ')} 整理" if gen else "")
    ones = "".join(f'<details class="wkb-one"><summary><b>{_e(w["iso"])}</b> <span class="wkb-m">{_wk_md(w["start"])} 至 {_wk_md(w["end"])}</span>'
                   f'{"　" + _e(_wk_s(w, "summary")) if _wk_s(w, "summary") else ""}</summary>{_wk_body(w)}</details>' for w in past)
    html = (f'<section class="wkb" id="wk-recent"><h2 class="wkb-h">最近 7 天 <small>{_e(meta)}</small></h2><div class="card wkb-card">{_wk_body(roll, _ledger_closed())}</div>'
            f'<details class="wkb-past" id="wk-past"><summary>往期周报{f"（{len(past)} 份）" if past else ""}</summary>'
            + (ones or '<p class="wkb-none">还没有往期周报。每周一凌晨整理完周日那天之后，会生成上一周（周一到周日）的周报放在这里。</p>') + "</details></section>")
    return html, _WEEKLY_CSS


def _index_month_groups(ds):
    """按 YYYY-MM 倒序分组：最新月默认展开，更早月份默认折叠，避免移动端首屏超长；顶部配搜索和月份快跳。"""
    groups = []
    seen = {}
    for d in ds:
        ym = d["day"][:7]
        if ym not in seen:
            seen[ym] = []
            groups.append((ym, seen[ym]))
        seen[ym].append(d)
    jumps = "".join(
        f'<a href="#m-{_e(ym)}" data-ym="{_e(ym)}">{int(ym[:4])}年{int(ym[5:7])}月（{len(items)}）</a>'
        for ym, items in groups
    )
    tools = (
        '<div class="idx-tools">'
        '<div class="idx-searchbar"><input id="idx-q" class="idx-search" type="search" autocomplete="off" '
        'placeholder="搜日期或当天摘要" aria-label="搜索日期或当天摘要">'
        '<span id="idx-result" role="status" aria-live="polite"></span></div>'
        + (f'<div class="idx-jumps" aria-label="按月跳转">{jumps}</div>' if len(groups) > 1 else "")
        + "</div>"
    )
    parts = []
    for idx, (ym, items) in enumerate(groups):
        open_attr = " open" if idx == 0 else ""
        label = f"{int(ym[:4])} 年 {int(ym[5:7])} 月"
        cards = "".join(_index_card(d) for d in items)
        parts.append(
            f'<details class="idx-month" id="m-{_e(ym)}"{open_attr}>'
            f'<summary><span>{_e(label)}</span><small>{len(items)} 天</small></summary>'
            f'<div class="grid">{cards}</div></details>'
        )
    return tools + "".join(parts) + '<div id="idx-empty" class="idx-empty-tip">没有找到相符的记录，换个日期或关键词试试。</div>'


def render_index(days, *, has_recall=False):
    """多日总览：卡片网格，按日期倒序。days 是各天 JSON（至少含 day/summary/story/core/events）。
    也带反馈框、「我的反馈」小条和待办汇总上的实时状态标记（脚本读 /api/status）；payload 里嵌的是待办汇总那一块的条目（交反馈时存页面快照用，tl/pageitems.py 读）。
    有 理解/_weekly/rolling.json 时，待办汇总上面多一块「最近 7 天」（和下面可展开的「往期周报」）；没有时和以前一字不差。"""
    ds = sorted((d for d in (days or []) if isinstance(d, dict) and _day_ok(d.get("day"))), key=lambda d: d["day"], reverse=True)
    wk_html = wk_css = ""
    if ds:
        wk_html, wk_css = _weekly_block()
        meta = f"共 {len(ds)} 天（{ds[-1]['day']} 至 {ds[0]['day']}）" + _phone_source_note(ds)
        body = wk_html + _todo_rollup(ds) + _index_month_groups(ds)
    else:
        meta = "还没有任何一天的数据"
        body = '<div class="card empty">还没有画好时间线。整理好第一天后，就能在这里看当天的记录。</div>'
    foot = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    if has_recall and ds:
        meta += ' · <a class="recall-link" href="recall.html">跨天回看 ↗</a>'
    if _messages_href():
        meta += ' · <a href="' + _messages_href() + '">消息</a>'
    payload = {"data": {"page": "index", "items": _index_payload_items(ds)}, "web": {"base": webcfg.base_url()}}
    latest = ""
    if ds:
        day = ds[0]["day"]
        title, story = ds[0].get("headline"), ds[0].get("story")
        headline = title.strip() if isinstance(title, str) else ""
        if not headline and isinstance(story, str):
            headline = _first_sentence(story)
        latest = (f'<a class="idx-latest" href="{_e(day)}.html"><span>最近一天 · {int(day[5:7])}月{int(day[8:])}日</span>'
                  f'<b>{_e(headline or "查看当天记录")}</b>'
                  '<i aria-hidden="true">→</i></a>')
    return ('<!doctype html>\n<html lang="zh-CN" data-skin="swiss"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>个人时间线</title>'
            f"<style>{_BASE_CSS}{fbkit.CSS}{_INDEX_CSS}{wk_css}</style></head><body><div class=\"wrap\">"
            '<div class="idx-head"><h1>个人时间线</h1><span class="sksw" aria-label="切换皮肤"><button type="button" data-sk="swiss" class="on">精工</button><button type="button" data-sk="aurora">极光</button><button type="button" data-sk="pop">画报</button></span></div>'
            f'<p class="meta">{meta}</p>{latest}'
            '<div id="s-fbbar"></div><div id="s-fb"></div>'
            f'{body}<div class="legend2"><span><i></i>浅色：有数据但没事</span><span><i class="h3"></i>越深：事越多</span>'
            f'<span><i class="nd"></i>灰斜纹：没有数据（不是没发生事）</span><span><i class="fut"></i>浅斜纹：还没到</span></div>'
            f'<div class="foot">生成于 {foot}</div></div>'
            f'<script type="application/json" id="payload">{_payload(payload)}</script><script id="tl-fb-kit">{fbkit.JS}</script><script>{_INDEX_JS}</script></body></html>\n')


# ------------------------------------------------------------------ 写盘
def _atomic_write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) and _day_ok(obj.get("day")) else None
    except (OSError, ValueError):
        return None


def _refresh_recall(days, out_dir, enable=False):
    """Opt in once. Keep the extra page independent of the ledger and the raw lanes."""
    import importlib.util
    from pathlib import Path

    folder = Path(out_dir)
    target = folder / "recall.html"
    if not enable and not target.is_file():
        return False
    # The engine also runs directly, without the Daily Pilot package on sys.path.
    module = Path(__file__).resolve().parents[3] / "daily_pilot/story/recall.py"
    try:
        spec = importlib.util.spec_from_file_location("_dp_recall", module)
        reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader)

        def published(day):
            page = folder / f"{day}.html"
            return page.is_file() and not page.is_symlink()

        # Day pages also flag quotations missing from the source. Retain those
        # warnings in every projection without embedding the original transcript.
        archive = reader.timeline_days([_with_quote_checks(d) for d in days], published)
        reader.write_page(target, reader.render(archive, folder, timeline=True, skin="swiss"))
        return bool(archive)
    except Exception as exc:  # Never block a daily write because an optional view cannot render.
        if enable:
            raise
        core.log("回看页未刷新，总览不显示入口：" + type(exc).__name__)
        return False


def write(data):
    """把这天写到 <TL_ROOT>/html/<day>.html，刷新相邻两天的页面（让上一天/下一天互相有链接）和 index.html，返回这天的路径。"""
    day = data.get("day") if isinstance(data, dict) else None
    if not _day_ok(day):
        raise ValueError(f"data['day'] 不是 YYYY-MM-DD：{day!r}")
    ev_dir, out_dir = os.path.join(TL_ROOT, "events"), os.path.join(TL_ROOT, "html")
    avail = {}
    if os.path.isdir(ev_dir):
        for fn in os.listdir(ev_dir):
            m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.json", fn)
            if m:
                avail[m.group(1)] = os.path.join(ev_dir, fn)
    avail[day] = None  # 这天用内存里的 data（可能比磁盘上的新）
    order = sorted(avail)

    def neighbours(d):
        i = order.index(d)
        return (order[i - 1] if i > 0 else None), (order[i + 1] if i + 1 < len(order) else None)

    path = os.path.join(out_dir, f"{day}.html")
    _atomic_write(path, render_day(data, *neighbours(day)))
    for nb in neighbours(day):  # 相邻两天重出，带上指向这天的链接
        if nb:
            d = _load(avail[nb])
            if d:
                _atomic_write(os.path.join(out_dir, f"{nb}.html"), render_day(d, *neighbours(nb)))
    days = []
    for d in order:
        obj = data if d == day else _load(avail[d])
        if obj:
            days.append(obj)
    has_recall = _refresh_recall(days, out_dir)
    _atomic_write(os.path.join(out_dir, "index.html"), render_index(days, has_recall=has_recall))
    return path


def write_index(*, enable_recall=False):
    """只刷新总览页和已启用的回看页。读 events/*.json 现成的数据，不重建任何一天的事件、不碰日页。
    skel/weekly.py 写完 理解/_weekly/rolling.json 后用它，让「最近 7 天」马上出现在总览页。返回 index.html 的路径。"""
    ev_dir = os.path.join(TL_ROOT, "events")
    days = []
    for fn in sorted(os.listdir(ev_dir)) if os.path.isdir(ev_dir) else []:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", fn):
            d = _load(os.path.join(ev_dir, fn))
            if d:
                days.append(d)
    path = os.path.join(TL_ROOT, "html", "index.html")
    has_recall = _refresh_recall(days, os.path.dirname(path), enable=enable_recall)
    _atomic_write(path, render_index(days, has_recall=has_recall))
    return path
