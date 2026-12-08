/* 放映的播放器。一张张卡片按顺序自己播：顶上是分段进度条，点右边下一张、点左边上一张、按住不放暂停。
   要播的内容在页面里的 <script type="application/json" id="play-data">，是电脑端从已经画好的日子里算出来的。 */
(function () {
  var D = JSON.parse(document.getElementById('play-data').textContent);
  var KIND = D.kind, DAY = D.day || {}, WEEK = D.week || {};
  var stage = document.getElementById('stage'), box = document.getElementById('cards'), bars = document.getElementById('bars');
  var motion = document.documentElement.getAttribute('data-motion') || 'full';
  /* 舞台宽 390，高跟着屏幕走（660 到 920 之间），再整体缩放到刚好铺满：手机上不留黑边，电脑上是一块竖屏。
     屏幕比手机宽（电脑、平板、横过来的手机）时两边反正要留空，就按 780 高来排，内容不用挤在最矮的那一档里 */
  var H = 844, SC = 1;
  function fit() {
    var sc = innerWidth / 390, h = innerHeight / sc;
    if (h < 660) {
      /* 放大倍数取整档（1、1.25、1.5…），字才不发虚，像素字尤其明显；一档都放不下的矮窗口再按 780 高缩小 */
      var steps = [3, 2.5, 2, 1.5, 1.25, 1], pick = 0;
      for (var i = 0; i < steps.length && !pick; i++) if (innerHeight / steps[i] >= 740) pick = steps[i];
      sc = pick || innerHeight / 780;
      h = innerHeight / sc;
    }
    H = Math.max(660, Math.min(920, Math.round(h)));
    SC = sc;
    stage.style.setProperty('--s', sc);
    stage.style.setProperty('--h', H);
  }
  fit();
  var small = H < 730;      /* 矮屏：清单类的卡片少放一两条，不让东西挤出去 */
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function img(src, cls, style) { return src ? '<img' + (cls ? ' class="' + cls + '"' : '') + (style ? ' style="' + style + '"' : '') + ' src="' + esc(src) + '" alt="">' : ''; }
  function spans(list, d0, step) { return list.map(function (t, i) { return '<span style="--d:' + (d0 + i * step).toFixed(2) + '">' + esc(t) + '</span>'; }).join(''); }
  /* 一句话按标点切成小句；短的小句不许从中间断开，这样换行总落在标点后面，不会剩一个字掉到下一行 */
  function wide(t) { var n = 0; for (var i = 0; i < t.length; i++) n += t.charCodeAt(i) > 0x2e7f ? 1 : .56; return n; }
  function pieces(t) { t = String(t == null ? '' : t); return t.match(/[^，。！？；：、,!?;:]+[，。！？；：、,!?;:]*/g) || (t ? [t] : []); }
  /* 小句包成不许断开的一块时，块两头的空格会被吃掉（"Tomorrow: sleep in." 会粘成一团），所以空格放到块外面 */
  function nb(c, html, max) {
    var lead = /^\s/.test(c) ? ' ' : '', t = c.trim();
    return lead + (wide(t) <= max ? '<i class="nb">' + html.trim() + '</i>' : html.trim());
  }
  function chunks(t, max) {
    return pieces(t).map(function (c) { return nb(c, esc(c), max); }).join('');
  }
  function numTitle(t, max) {
    var marked = false;
    return pieces(t).map(function (c) {
      var h = esc(c);
      if (!marked && /\d/.test(c)) { h = h.replace(/(\d[\d,.]*\s?[一-鿿]?)/, '<em>$1</em>'); marked = true; }
      return nb(c, h, max);
    }).join('');
  }
  function spansNb(list, d0, step, max) {
    return list.map(function (t, i) { return '<span' + (wide(t) <= max ? ' class="nb"' : '') + ' style="--d:' + (d0 + i * step).toFixed(2) + '">' + esc(t) + '</span>'; }).join('');
  }
  var TICK = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="11"/><path d="M6.5 12.5l3.6 3.6 7.2-7.6"/></svg>';
  var BRAND = '<p class="brand"><svg viewBox="0 0 48 48"><path class="w1" d="M44 5 6 20.5l13.8 7.1z"/><path class="w2" d="M44 5 19.8 27.6 25 42z"/></svg><b>Daily Pilot</b><span>' + esc(D.credit || '每天把你的一天画成连环画') + '</span></p>';
  /* 来源参数解析（白名单 + 兜底 D.back，file:// 与无历史栈直开均可靠） */
  var SAFE_THEMES = { neural: 1, jarvis: 1, aurora: 1, starmap: 1, comic: 1, journal: 1, picturebook: 1, kawaii: 1, newspaper: 1, film: 1, minimal: 1, tech: 1, pixel: 1 };
  var FROM = '';
  try { FROM = new URLSearchParams(location.search).get('from') || ''; } catch (e) {}
  var RESOLVED_BACK = D.back || '';
  var RESOLVED_BACK_LABEL = '';
  if (FROM === 'album') {
    RESOLVED_BACK = '../index.html';
    RESOLVED_BACK_LABEL = '回画册';
  } else if (/^week:\d{4}-W\d{2}$/.test(FROM)) {
    RESOLVED_BACK = '../week/' + FROM.slice(5) + '.html';
    RESOLVED_BACK_LABEL = '回这一周';
  } else if (SAFE_THEMES[FROM] && D.back && /^\.\.\/\d{4}-\d{2}-\d{2}\.html$/.test(D.back)) {
    RESOLVED_BACK = '../' + FROM + '/' + D.back.slice(3);
  }
  var RESOLVED_POSTER = D.poster ? (D.poster + (FROM ? '?from=' + encodeURIComponent(FROM) : '')) : '';

  var cards = [], durs = [];
  function add(cls, ms, html) { cards.push('<section class="card ' + cls + '">' + html + '</section>'); durs.push(ms); }
  function endButtons(backLabel) {
    var bHref = RESOLVED_BACK || D.back || '';
    var bLab = RESOLVED_BACK_LABEL || backLabel;
    return '<div class="end-btns a-up" style="--d:1.8"><button type="button" data-act="replay">再放一遍</button>' +
      (RESOLVED_POSTER ? '<a class="btn pri" href="' + esc(RESOLVED_POSTER) + '">存成海报</a>' : '') +
      (bHref ? '<a class="btn' + (RESOLVED_POSTER ? '' : ' pri') + '" href="' + esc(bHref) + '">' + bLab + '</a>' : '') + '</div>';
  }

  if (KIND === 'day') {
    document.getElementById('hud-t').textContent = '今日放映 · ' + DAY.date_cn;
    var n = DAY.panels.length, picks = [0, Math.floor(n / 2), Math.max(0, n - 2)].map(function (i) { return DAY.panels[Math.min(i, n - 1)]; });
    var fan = n >= 3 ? img(picks[0].thumb, 'f1 a-drop', '--d:1.6') + img(picks[2].thumb, 'f3 a-drop', '--d:1.85') + img(picks[1].thumb, 'f2 a-drop', '--d:2.1')
      : n === 2 ? img(DAY.panels[0].thumb, 'f1 a-drop', '--d:1.6') + img(DAY.panels[1].thumb, 'f2 a-drop', '--d:1.9')
      : img(picks[0].thumb, 'f2 a-drop', '--d:1.6');
    /* 标题用大字还是小一号：整句太长，或者有一个小句大字一行放不下，就用小一号（这样每个小句都能整句不断开） */
    var pixel = stage.getAttribute('data-skin') === 'pixel';     /* 像素字要用整倍数的字号，大小两档和别的皮肤不一样 */
    var titleLong = wide(DAY.title) > (pixel ? 17 : 12) || pieces(DAY.title).some(function (c) { return wide(c) > (pixel ? 9.2 : 8); });
    var total = 4200;
    DAY.panels.forEach(function (p) { total += 2600 + p.cap.length * 700 + (p.say ? 900 : 0); });
    var took = total < 40000 ? '半分钟' : total < 95000 ? '一分钟' : '两分钟';
    var coverArt = DAY.highlight_img || (picks[1] && picks[1].img) || (picks[0] && picks[0].img) || '';
    add('c-cover', 4200,
      (coverArt ? '<div class="cv-bg">' + img(coverArt) + '</div>' : '') +
      '<p class="cv-boot a-in" style="--d:.1">DAILY BRIEFING · 已为你调出这一天</p>' +
      '<div class="cv-date a-drop" style="--d:.15"><b>' + esc(DAY.month) + '.' + esc(DAY.day) + '</b><span><i>' + esc(DAY.weekday) + '</i>' + esc(DAY.year) + '</span></div>' +
      '<h1 class="cv-title a-up' + (titleLong ? ' is-long' : '') + '" style="--d:.4"><span>' + numTitle(DAY.title, pixel ? (titleLong ? 13.5 : 9.2) : (titleLong ? 10 : 8)) + '</span></h1>' +
      (DAY.mood ? '<p class="cv-mood a-pop" style="--d:1.3">今天的心情 <b>' + esc(DAY.mood) + '</b></p>' : '') +
      '<div class="cv-fan' + (titleLong || wide(DAY.title) > (pixel ? 9.2 : 8) ? '' : ' is-roomy') + '"><div class="cv-fan-in' + (n === 2 ? ' is-two' : '') + '"><div class="cv-ring"></div>' + fan + '</div></div>' +
      '<p class="cv-go a-up" style="--d:2.7"><i>▶</i>' + n + ' 个片段 · ' + took + '看完今天</p>');
    DAY.panels.forEach(function (p, i) {
      var strip = n > 1 ? '<div class="strip' + (n > 9 ? ' is-many' : '') + '">' + DAY.panels.map(function (q, j) { return img(q.thumb, j === i ? 'now' : j < i ? 'seen' : ''); }).join('') + '</div>' : '';
      var capStart = p.say ? 1.5 : .8;
      add('c-panel', 2600 + p.cap.length * 700 + (p.say ? 900 : 0),
        '<div class="pn-top"><span class="pn-tag a-pop" style="--d:.05"><i>' + p.n + '</i>' + (p.time ? '<b>' + esc(p.time) + '</b>' : '') + '</span><span class="pn-lab a-in" style="--d:.3">' + esc(p.label) + '</span><span class="pn-rec">REC</span></div>' +
        '<figure class="pn-art a-up" style="--d:.1;--kx:' + (i % 2 ? '1.5%' : '-1.5%') + '">' + img(p.img, '', p.focus ? 'object-position:' + p.focus : '') + '<i class="scan"></i><i class="br b1"></i><i class="br b2"></i><i class="br b3"></i><i class="br b4"></i></figure>' +
        (p.say ? '<div class="pn-say a-pop" style="--d:.8">' + (p.who ? '<span>' + esc(p.who) + '</span>' : '') + esc(p.say) + '</div>' : '') +
        '<p class="pn-cap">' + spans(p.cap, capStart, .7) + '</p>' + strip);
    });
    if (DAY.highlight.length) add('c-hl', 4800,
      '<div class="hl-burst"></div>' + img(DAY.highlight_img, 'hl-art a-pop', '--d:.15') + '<span class="hl-lab a-drop" style="--d:.6">今日高光</span>' +
      '<p class="hl-text' + (DAY.highlight.join('').length > 30 ? ' is-long' : '') + '">' + spansNb(DAY.highlight, 1.0, .75, DAY.highlight.join('').length > 30 ? 14 : 11) + '</p>');
    if (DAY.done.length || DAY.todos.length || DAY.carry.length) {
      var h = '<h2 class="sec a-up"><span>答应的事</span></h2>', at = .2;
      if (DAY.done.length) {
        h += '<p class="sub a-up" style="--d:.2">' + (DAY.done.length > 1 ? '这 ' + DAY.done.length + ' 件' : '这件') + '不用你自己勾：它从今天的记录里认出来，已经办了。</p><ul class="fl-done">' +
          DAY.done.slice(0, small ? 2 : 3).map(function (t, i) { return '<li class="a-up" style="--d:' + (.5 + i * .5) + '">' + TICK + '<p style="--d:' + (.5 + i * .5) + '">' + esc(t) + '</p></li>'; }).join('') + '</ul>';
        at = 1.7;
      }
      if (DAY.todos.length) {
        h += '<h3 class="fl-h a-up" style="--d:' + at + '">今天新记下 ' + DAY.todos.length + ' 件</h3><ul class="fl-notes">' +
          DAY.todos.slice(0, small ? 2 : 4).map(function (t, i) { return '<li class="note n' + (i % 4) + ' a-drop" style="--d:' + (at + .2 + i * .22).toFixed(2) + ';--nr:' + [-1.4, 1.1, -.6, 1.6][i % 4] + 'deg">' + esc(t) + '</li>'; }).join('') + '</ul>';
        at += 1.3;
      }
      if (DAY.carry.length) h += '<p class="fl-carry a-up" style="--d:' + at + '">前几天记下、还等着的 <b>' + DAY.carry.length + ' 件</b>：' + esc(DAY.carry.join('；')) + '。</p>';
      add('c-follow', 6400, h);
    }
    var onlyCount = DAY.stats.length <= 1 && !DAY.people.length && !DAY.decisions.length;   /* 只有「几个片段」一个数：不值得单占一张 */
    if (!onlyCount && (DAY.stats.length || DAY.people.length || DAY.decisions.length)) {
      var st = '', sd = 0;
      if (DAY.stats.length) {
        st += '<h2 class="sec a-up"><span>今天一共</span></h2><ul class="tiles">' +
          DAY.stats.slice(0, 4).map(function (s, i) { return '<li class="tile a-up" style="--d:' + (.2 + i * .15) + '"><b class="cu" data-to="' + esc(s.value) + '" style="--d:' + (.3 + i * .15) + '">' + esc(s.value) + '</b><span>' + esc(s.label) + '</span></li>'; }).join('') + '</ul>';
        sd = 1;
      }
      if (DAY.people.length) {
        st += '<h2 class="sec' + (sd ? ' mt' : '') + ' a-up" style="--d:' + sd + '"><span>今天出场的人</span></h2><ul class="cast">' +
          DAY.people.slice(0, small ? 4 : 8).map(function (p, i) { return '<li class="a-pop" style="--d:' + (sd + .2 + i * .15).toFixed(2) + '"><span class="face" style="background:' + esc(p.color) + '">' + esc(p.initial) + '</span>' + esc(p.name) + '</li>'; }).join('') + '</ul>';
        sd += 1;
      }
      if (DAY.decisions.length) st += '<h2 class="sec mt a-up" style="--d:' + sd + '"><span>今天定下来的事</span></h2><ul class="stamps">' +
        DAY.decisions.slice(0, small ? 1 : 2).map(function (t, i) { return '<li class="a-up" style="--d:' + (sd + .2 + i * .45).toFixed(2) + '"><span class="stamp a-stamp" style="--d:' + (sd + .5 + i * .45).toFixed(2) + '">已定</span>' + esc(t) + '</li>'; }).join('') + '</ul>';
      add('c-stats', 6200, st);
    }
    add('c-end', 9000,
      '<figure class="end-art a-up">' + img(DAY.goodnight_img) + '</figure><p class="end-text a-pop" style="--d:.6">' + chunks(DAY.closing, 13) + '</p>' +
      '<p class="end-mark a-in" style="--d:1.3">今天就画到这里</p>' + endButtons('看全篇') +
      '<p class="end-tip a-in" style="--d:2.2">想发给别人：打开手机自带的录屏，再放一遍，录下来就是一段竖屏小片。</p>' + BRAND);
  } else {
    document.getElementById('hud-t').textContent = '一周放映 · 第 ' + WEEK.week_no + ' 周';
    var recorded = WEEK.slots.filter(function (s) { return s.n; });
    var rows232 = recorded.length === 7 && H >= 820;      /* 七天都在、屏幕够高：排成 2、3、2 三排，图大一号；矮屏是 4、3 两排 */
    /* 数字是 0 的块不出：大字写着「0 件事定下来」只会让人泄气 */
    function tiles(list, d0, extra) {
      list = list.filter(function (t) { return +t[0] > 0; });
      if (!list.length) return '';
      return '<ul class="tiles"' + (extra || '') + '>' + list.map(function (t, i) {
        return '<li class="tile a-up" style="--d:' + (d0 + i * .15).toFixed(2) + '"><b class="cu" data-to="' + t[0] + '" style="--d:' + (d0 + .1 + i * .15).toFixed(2) + '">' + t[0] + '</b><span>' + t[1] + '</span></li>';
      }).join('') + '</ul>';
    }
    add('c-wcover', 5200,
      '<span class="wk-tag a-drop" style="--d:.1">这一周</span><p class="wk-range a-up" style="--d:.3">' + esc(WEEK.range) + '</p><p class="wk-label a-in" style="--d:.6">' + esc(WEEK.label) + '</p>' +
      '<ul class="mosaic m' + recorded.length + (rows232 ? ' is-232' : '') + '">' + recorded.map(function (s, i) {
        return '<li class="a-flip" style="--d:' + (.9 + i * .28).toFixed(2) + '">' + img(s.thumb) + '<i>' + esc(s.wd) + '</i><p>' + esc(s.title) + '</p></li>' +
          (rows232 && (i === 1 || i === 4) ? '<li class="brk"></li>' : '');
      }).join('') + '</ul><p class="cv-go a-up" style="--d:3"><i>▶</i>' + WEEK.n_days + ' 天 · ' + WEEK.n_panels + ' 个片段</p>');
    add('c-num', 5200,
      '<p class="big-s a-in" style="--d:.1">这一周，你过了</p><b class="big cu a-pop" data-to="' + WEEK.n_panels + '" style="--d:.2">' + WEEK.n_panels + '</b><p class="big-l a-up" style="--d:.9">个被记下来的片段</p>' +
      '<ul class="dots">' + WEEK.slots.map(function (s, i) { return '<li class="a-pop' + (s.n ? ' on' : '') + '" style="--d:' + (1.2 + i * .12).toFixed(2) + '"><i></i>' + esc(s.wd.slice(1)) + '</li>'; }).join('') + '</ul>' +
      tiles([[WEEK.n_people, '位来往的人'], [WEEK.n_dec, '件事定下来']], 2.3));
    var withDays = recorded;
    add('c-mood', 7000,
      '<h2 class="sec a-up"><span>这一周的每一天</span></h2><ul class="moods">' + withDays.map(function (s, i) {
        return '<li class="a-up" style="--d:' + (.3 + i * .42).toFixed(2) + '"><em>' + esc(s.wd) + '</em>' + (s.mood ? '<b>' + esc(s.mood) + '</b>' : '') + '<span>' + esc(s.title) + '</span></li>';
      }).join('') + '</ul><div class="verdict a-stamp" style="--d:' + (.6 + withDays.length * .42).toFixed(2) + '"><small>连起来看，这是</small><b>' + esc(WEEK.tag) + '</b></div>');
    var top = WEEK.top_people[0];
    if (top) add('c-people', 5400,
      '<h2 class="sec a-up"><span>这周来往最多的人</span></h2><div class="top-face a-pop" style="--d:.4">' + esc(top.initial) + '</div><p class="top-name a-up" style="--d:.9">' + esc(top.name) + '</p>' +
      '<p class="top-sub a-in" style="--d:1.2">' + (top.days >= 2 ? top.days + ' 天都有来往' : '这周见过一次') + '</p><ul class="others">' +
      WEEK.top_people.slice(1, 8).map(function (p, i) { return '<li class="a-pop" style="--d:' + (1.7 + i * .16).toFixed(2) + '"><span class="face" style="background:' + ['#3F8F8B', '#E9785E', '#5B7DB1', '#8DB580', '#B07CC6', '#D9A441', '#4FA3B8'][i % 7] + '">' + esc(p.initial) + '</span>' + esc(p.name) + '</li>'; }).join('') + '</ul>');
    function pct(t) { var a = t.split(':'); return Math.max(0, Math.min(100, ((+a[0] * 60 + +a[1]) - 360) / (18 * 60) * 100)); }
    if (WEEK.earliest && WEEK.latest) add('c-clock', 6600,
      '<h2 class="sec a-up"><span>这一周的作息</span></h2><p class="sub a-in" style="--d:.2">每一条是那天第一件事到最后一件事。</p><ul class="clock">' +
      withDays.map(function (s, i) {
        var a = s.first ? pct(s.first) : 50, b = s.last ? pct(s.last) : a, w = Math.max(0, b - a);
        return '<li class="a-in" style="--d:' + (.4 + i * .2).toFixed(2) + '"><em>' + esc(s.wd) + '</em><span class="track"><b class="a-grow' + (w < 3 ? ' dot' : '') + '" style="left:' + a.toFixed(1) + '%;width:' + w.toFixed(1) + '%;--d:' + (.5 + i * .2).toFixed(2) + '"></b></span></li>';
      }).join('') + '</ul><p class="axis"><span>6:00</span><span>12:00</span><span>18:00</span><span>24:00</span></p><ul class="facts">' +
      '<li class="a-up" style="--d:2.2">最早开始<b>' + esc(WEEK.earliest.wd + ' ' + WEEK.earliest.t) + '</b></li>' +
      '<li class="a-up" style="--d:2.5">最晚收工<b>' + esc(WEEK.latest.wd + ' ' + WEEK.latest.t) + '</b></li>' +
      '<li class="a-up" style="--d:2.8">最满的一天<b>' + esc(WEEK.busiest.wd + ' · ' + WEEK.busiest.n + ' 个片段') + '</b></li></ul>');
    if (WEEK.hls.length) add('c-quotes', 7200,
      '<h2 class="sec a-up"><span>这周的高光</span></h2><ul class="quotes">' + WEEK.hls.map(function (q, i) { return '<li class="a-drop" style="--d:' + (.4 + i * .95).toFixed(2) + '">' + esc(q.text) + '<small>' + esc(q.wd) + '</small></li>'; }).join('') + '</ul>');
    if (WEEK.n_done || WEEK.n_open) add('c-follow', 7000,
      '<h2 class="sec a-up"><span>答应的事</span></h2>' +
      (WEEK.n_done ? '<p class="sub a-up" style="--d:.2">这周做完 ' + WEEK.n_done + ' 件，都是它从后面几天的记录里认出来、自己勾掉的。</p><ul class="fl-done">' +
        WEEK.done.slice(0, small ? 3 : 4).map(function (t, i) { return '<li class="a-up" style="--d:' + (.5 + i * .45).toFixed(2) + '">' + TICK + '<p style="--d:' + (.5 + i * .45).toFixed(2) + '">' + esc(t) + '</p></li>'; }).join('') + '</ul>' : '') +
      (WEEK.n_open ? '<h3 class="fl-h a-up" style="--d:' + (WEEK.n_done ? 2.6 : .3) + '">还等着的 ' + WEEK.n_open + ' 件，带到下周</h3><ul class="open">' + WEEK.open.slice(0, small ? 3 : 4).map(function (t, i) { return '<li class="a-up" style="--d:' + ((WEEK.n_done ? 2.8 : .5) + i * .2).toFixed(2) + '">' + esc(t) + '</li>'; }).join('') + '</ul>' : ''));
    add('c-end c-num', 9000,
      '<span class="wk-tag a-drop" style="--d:.1">第 ' + WEEK.week_no + ' 周 · 收工</span><p class="big-l a-up" style="--d:.4;margin-top:18px">' + esc(WEEK.tag) + '</p>' +
      tiles([[WEEK.n_days, '天有记录'], [WEEK.n_panels, '个片段'], [WEEK.n_people, '位来往的人'], [WEEK.n_done, '件事做完了']], .7, ' style="margin-top:22px"') + endButtons('看这一周') +
      '<p class="end-tip a-in" style="--d:2.2">每个周日晚上自动做好，不用你做任何事。</p>' + BRAND);
  }

  box.innerHTML = cards.join('');
  bars.innerHTML = cards.map(function () { return '<i><b></b></i>'; }).join('');
  var els = box.querySelectorAll('.card'), fills = bars.querySelectorAll('b');
  var bPause = document.getElementById('b-pause'), bTap = document.getElementById('b-tap');

  /* 一格里的字多了：先缩图、再缩字（t1 到 t3 一档比一档紧），实在放不下才把旁白省略到放得下的行数（t4）。
     不管怎样，字都不会压到顶上的时间牌和底下那排小图上。屏幕大小变了、字体到了都重新量一遍 */
  function tighten() {
    var room = H - 62 - 74;                                   /* .c-panel 上下留白之间的高度 */
    for (var i = 0; i < els.length; i++) {
      var el = els[i], topEl = el.querySelector('.pn-top'), cap = el.querySelector('.pn-cap');
      if (!topEl || !cap) continue;
      var art = el.querySelector('.pn-art');
      el.classList.remove('t1', 't2', 't3', 't4');
      if (art) art.style.height = '';
      var full = art ? art.offsetHeight : 0;                  /* 不收紧时图有多高 */
      var need = function () { return (cap.getBoundingClientRect().bottom - topEl.getBoundingClientRect().top) / SC; };
      for (var lv = 1; lv <= 3 && need() > room + .5; lv++) el.classList.add('t' + lv);
      if (need() > room + .5) {
        var lh = parseFloat(getComputedStyle(cap).lineHeight) || 24;
        var above = (cap.getBoundingClientRect().top - topEl.getBoundingClientRect().top) / SC;
        cap.style.setProperty('--lines', Math.max(2, Math.floor((room - above) / lh)));
        el.classList.add('t4');
      } else if (art && el.classList.contains('t1')) {
        /* 档位是一级一级的，收紧以后常常又多出一截空：这一截还给图，图能大一点是一点 */
        var spare = room - need();
        if (spare > 6) art.style.height = Math.min(full, art.offsetHeight + spare - 2) + 'px';
      }
    }
  }
  tighten();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(tighten);

  var idx = 0, elapsed = 0, last = 0, paused = false, still = false, ended = false, waiting = false, raf = 0;
  function countUp(card) {
    var list = card.querySelectorAll('.cu');
    for (var i = 0; i < list.length; i++) (function (el) {
      var to = parseInt(el.getAttribute('data-to'), 10);
      if (isNaN(to) || String(to) !== el.getAttribute('data-to') || still) return;
      var delay = parseFloat(el.style.getPropertyValue('--d') || '0') * 1000, t0 = performance.now() + delay, dur = Math.min(1100, 350 + to * 28);
      el.textContent = '0';
      (function step(now) {
        if (!card.classList.contains('is-on')) { el.textContent = to; return; }
        var p = Math.max(0, Math.min(1, (now - t0) / dur));
        el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
        if (p < 1) requestAnimationFrame(step);
      })(performance.now());
    })(list[i]);
  }
  function show(i) {
    idx = Math.max(0, Math.min(els.length - 1, i));
    elapsed = 0; ended = false;
    for (var j = 0; j < els.length; j++) {
      els[j].classList.toggle('is-on', j === idx);
      fills[j].style.width = j < idx ? '100%' : '0%';
    }
    stage.classList.toggle('is-run', idx > 0);
    stage.classList.toggle('is-end', idx === els.length - 1);
    countUp(els[idx]);
    kick();
  }
  function setPaused(p) { paused = p; stage.classList.toggle('is-paused', p); bPause.textContent = p ? '继续' : '暂停'; kick(); }
  function go() { waiting = false; bTap.hidden = true; stage.classList.remove('is-wait'); kick(); }
  /* 进度只在真的在播的时候才一帧帧往前走：暂停、播完、等人点、切到后台时这个循环就停下，不白白耗电 */
  function idle() { return paused || still || ended || waiting || document.hidden; }
  function kick() { if (!raf && !idle()) { last = 0; raf = requestAnimationFrame(frame); } }   /* 停过以后重新起步：不把停着的那段时间算进去 */
  function frame(now) {
    raf = 0;
    if (idle()) return;
    var dt = Math.min(200, now - (last || now)); last = now;
    elapsed += dt;
    var d = durs[idx];
    fills[idx].style.width = Math.min(100, elapsed / d * 100) + '%';
    if (elapsed >= d) { if (idx < els.length - 1) show(idx + 1); else ended = true; }
    if (!raf && !idle()) raf = requestAnimationFrame(frame);       /* 接着走下一帧（这里不能用 kick：它会把计时清零） */
  }
  document.addEventListener('visibilitychange', kick);

  var held = false, holdTimer = 0;
  stage.addEventListener('pointerdown', function (e) {
    if (e.target.closest('button,a')) return;
    held = false;
    holdTimer = setTimeout(function () { held = true; setPaused(true); }, 240);
  });
  stage.addEventListener('pointerup', function (e) {
    if (e.target.closest('button,a')) return;
    clearTimeout(holdTimer);
    if (held) { setPaused(false); return; }
    if (waiting) { go(); return; }
    var r = stage.getBoundingClientRect(), x = (e.clientX - r.left) / r.width;
    if (paused) setPaused(false);
    show(x < .3 ? idx - 1 : Math.min(els.length - 1, idx + 1));
  });
  stage.addEventListener('pointercancel', function () { clearTimeout(holdTimer); if (held) setPaused(false); });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowRight') { go(); show(idx + 1); } else if (e.key === 'ArrowLeft') show(idx - 1);
    else if (e.key === ' ') { e.preventDefault(); if (waiting) go(); else setPaused(!paused); }
    else if (e.key === 'Escape' && D.back) location.href = D.back;
  });
  bPause.addEventListener('click', function () { if (waiting) go(); else setPaused(!paused); });
  bTap.addEventListener('click', go);
  /* 右上角关闭：优先精准回到 ?from= 来源页（保留风格/画册）；无来源参数再兜底 D.back */
  var bClose = stage.querySelector('.hud-r a');
  if (bClose && RESOLVED_BACK) bClose.setAttribute('href', RESOLVED_BACK);
  if (bClose) bClose.addEventListener('click', function (e) {
    if (FROM && RESOLVED_BACK) return;
    if (history.length > 1 && document.referrer) { e.preventDefault(); history.back(); }
  });
  box.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]');
    if (b && b.getAttribute('data-act') === 'replay') { setPaused(false); go(); show(0); }
  });

  addEventListener('resize', function () { fit(); tighten(); });

  /* 调试和截图用：#c=3&still 直接停在第 3 张的最终画面 */
  var q = {}; (location.hash || '').replace(/^#/, '').split('&').forEach(function (kv) { var a = kv.split('='); if (a[0]) q[a[0]] = a[1] === undefined ? '1' : a[1]; });
  still = !!q.still || motion === 'off';
  if (still) stage.classList.add('is-still');
  /* 用户主动点进放映页即自动播放，不再二次点击「播放」；仅明确要求 #wait 时待机（且待机时隐藏暂停键） */
  if (q.wait && !still && !q.c) { waiting = true; bTap.hidden = false; stage.classList.add('is-wait'); }
  show(q.c ? parseInt(q.c, 10) || 0 : 0);
  if (still) for (var k = 0; k <= idx; k++) fills[k].style.width = k < idx ? '100%' : '60%';
  kick();
})();
