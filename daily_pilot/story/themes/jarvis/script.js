/* 全息终端的动效。内容本来就全在页面里，这里只是加戏：
   粒子背景、数字滚动、卡片滚进视野时「显影」、仪表上亮出今天有记录的那一段。
   动效档位看 <html data-motion>：full 全部；calm 只留缓慢的环境动效；off 什么都不做。 */
(function () {
  var doc = document, root = doc.documentElement;
  var still = false;
  try { still = window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) {}
  var mode = root.getAttribute('data-motion') || (still ? 'off' : 'full');
  var full = mode === 'full';

  /* 仪表上的琥珀色弧：从第一件事到最后一件事（静止状态下也画，它是信息不是动效） */
  try {
    var nodes = doc.querySelectorAll('.node[data-pct]'), min = 101, max = -1;
    for (var i = 0; i < nodes.length; i++) {
      var p = parseFloat(nodes[i].getAttribute('data-pct'));
      if (!isNaN(p)) { if (p < min) min = p; if (p > max) max = p; }
    }
    var span = doc.getElementById('jv-span');
    if (span && max >= 0) {
      if (max - min < 1.2) { min = Math.max(0, min - 0.6); max = Math.min(100, min + 1.2); }
      span.style.setProperty('--from', (min * 3.6) + 'deg');
      span.style.setProperty('--span', ((max - min) * 3.6) + 'deg');
    }
  } catch (e) {}

  if (mode === 'off') return;

  /* 卡片显影（只在全部动效时） */
  var items = doc.querySelectorAll('.reveal');
  function showAll() { for (var i = 0; i < items.length; i++) items[i].classList.add('in'); }
  if (!full) {
    /* 克制档：内容一直可见，不做滑入 */
  } else if ('IntersectionObserver' in window) {
    root.classList.add('js');
    var io = new IntersectionObserver(function (es) {
      for (var i = 0; i < es.length; i++) {
        if (es[i].isIntersecting) { es[i].target.classList.add('in'); io.unobserve(es[i].target); }
      }
    }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
    for (var k = 0; k < items.length; k++) io.observe(items[k]);
    setTimeout(function () {          // 保险：个别内核不回调时，四秒后全部显示
      var seen = doc.querySelectorAll('.reveal.in').length;
      if (!seen) showAll();
    }, 4000);
  }

  /* 数字滚动：仅在非 iframe 全动效下短促过渡，绝不在 gallery 预览或导出中停在 0 */
  var inFrame = false;
  try { inFrame = window.self !== window.top; } catch (e) {}
  function countUp(el, delay) {
    var raw = el.getAttribute('data-count') || '', target = parseInt(raw, 10);
    if (isNaN(target) || String(target) !== raw.trim() || target <= 0 || target > 9999) return;
    var t0 = null, dur = 360 + Math.min(200, target * 15);
    function step(ts) {
      if (t0 === null) t0 = ts + delay;
      var k = Math.min(1, Math.max(0, (ts - t0) / dur));
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - k, 3))));
      if (k < 1) requestAnimationFrame(step); else el.textContent = raw;
    }
    requestAnimationFrame(step);
  }
  if (full && !inFrame) {
    var counts = doc.querySelectorAll('[data-count]');
    for (var c = 0; c < counts.length; c++) countUp(counts[c], c * 40);
  }

  /* 粒子背景：慢慢上浮的光点，偶尔一道横向的数据流光。数量按屏幕面积封顶，页面不可见时停。 */
  var cv = doc.getElementById('fx');
  if (!cv || !cv.getContext) return;
  var ctx = cv.getContext('2d'), W = 0, H = 0, dpr = 1, dots = [], streaks = [], raf = 0, last = 0;
  function resize() {
    dpr = Math.min(2, window.devicePixelRatio || 1);
    W = window.innerWidth; H = window.innerHeight;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var n = Math.max(24, Math.min(110, Math.round(W * H / 9000)));
    if (!full) n = Math.round(n * 0.5);
    dots = [];
    for (var i = 0; i < n; i++) dots.push(mk(true));
  }
  function mk(any) {
    return { x: Math.random() * W, y: any ? Math.random() * H : H + 10, r: 0.5 + Math.random() * 1.5,
             v: 6 + Math.random() * 20, sway: Math.random() * 6.28, a: 0.12 + Math.random() * 0.5, warm: Math.random() < 0.1 };
  }
  function frame(ts) {
    raf = requestAnimationFrame(frame);
    var dt = Math.min(0.05, (ts - last) / 1000 || 0.016); last = ts;
    ctx.clearRect(0, 0, W, H);
    for (var i = 0; i < dots.length; i++) {
      var d = dots[i];
      d.y -= d.v * dt; d.sway += dt * 0.8; d.x += Math.sin(d.sway) * 6 * dt;
      if (d.y < -10) dots[i] = d = mk(false);
      var tw = d.a * (0.65 + 0.35 * Math.sin(ts / 700 + d.sway * 3));
      ctx.beginPath();
      ctx.fillStyle = d.warm ? 'rgba(255,190,110,' + tw + ')' : 'rgba(120,235,255,' + tw + ')';
      ctx.arc(d.x, d.y, d.r, 0, 6.2832);
      ctx.fill();
    }
    if (full && streaks.length < 2 && Math.random() < dt * 0.5) {
      streaks.push({ x: -160, y: Math.random() * H, v: 500 + Math.random() * 500, w: 90 + Math.random() * 120 });
    }
    for (var s = streaks.length - 1; s >= 0; s--) {
      var k = streaks[s];
      k.x += k.v * dt;
      var g = ctx.createLinearGradient(k.x - k.w, 0, k.x, 0);
      g.addColorStop(0, 'rgba(98,230,255,0)'); g.addColorStop(1, 'rgba(190,246,255,.55)');
      ctx.fillStyle = g; ctx.fillRect(k.x - k.w, k.y, k.w, 1);
      if (k.x - k.w > W) streaks.splice(s, 1);
    }
  }
  function start() { if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } }
  function stop() { if (raf) { cancelAnimationFrame(raf); raf = 0; } }
  resize(); start();
  var rt = 0;
  window.addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(resize, 150); });
  doc.addEventListener('visibilitychange', function () { if (doc.hidden) stop(); else start(); });
})();
