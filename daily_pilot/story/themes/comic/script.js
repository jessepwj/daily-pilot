/* 漫画分格的动效：每一格滚到才落下，时间牌蹦出来，气泡弹出，数字数上去，便签贴上，「已定」盖章，晚安图上有星星。
   只在 data-motion="full" 时干活；其它档位直接返回，页面保持静止的最终样子。 */
(function () {
  var d = document.documentElement;
  if (d.getAttribute('data-motion') !== 'full') return;
  d.classList.add('mo');

  function countUp(box) {
    var list = box.querySelectorAll('b');
    for (var i = 0; i < list.length; i++) (function (el, k) {
      var to = parseInt(el.textContent, 10);
      if (isNaN(to) || String(to) !== el.textContent.trim()) return;
      var t0 = performance.now() + k * 120, dur = 500 + Math.min(600, to * 40);
      el.textContent = '0';
      (function step(now) {
        var p = Math.max(0, Math.min(1, (now - t0) / dur));
        el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
        if (p < 1) requestAnimationFrame(step);
      })(performance.now());
    })(list[i], i);
  }

  /* 滚到才出现：同一排的东西依次错开一点 */
  var groups = [['.panel', 110, 2], ['.stats', 0, 1], ['.highlight', 0, 1], ['.done-list li', 140, 9], ['.notes .note', 110, 4], ['.stamps li', 220, 9], ['.cast li', 90, 9], ['.ending', 0, 1]];
  var all = [];
  groups.forEach(function (g) {
    var list = document.querySelectorAll(g[0]);
    for (var i = 0; i < list.length; i++) { list[i].setAttribute('data-mo-delay', g[1] * (i % g[2])); all.push(list[i]); }
  });
  function reveal(el) {
    setTimeout(function () { el.classList.add('in'); if (el.classList.contains('stats')) countUp(el); }, +el.getAttribute('data-mo-delay') || 0);
  }
  if (!('IntersectionObserver' in window)) { all.forEach(reveal); return; }
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) { if (e.isIntersecting) { io.unobserve(e.target); reveal(e.target); } });
  }, { threshold: 0.16, rootMargin: '0px 0px -5% 0px' });
  all.forEach(function (el) { io.observe(el); });
  /* 万一有哪一块一直没被看到（比如被别的东西挡住），几秒后也让它出来，不能有东西永远不显示 */
  setTimeout(function () { all.forEach(function (el) { var r = el.getBoundingClientRect(); if (r.top < innerHeight && r.bottom > 0) el.classList.add('in'); }); }, 2500);

  /* 晚安那张图上闪几颗星 */
  var sky = document.querySelector('.ending-art');
  if (sky) [[12, 18, 0], [30, 9, .7], [58, 14, 1.3], [74, 30, .4], [88, 12, 1.9], [44, 26, 1.1]].forEach(function (s) {
    var star = document.createElement('span');
    star.className = 'mo-star'; star.textContent = '✦';
    star.style.left = s[0] + '%'; star.style.top = s[1] + '%'; star.style.animationDelay = s[2] + 's';
    sky.appendChild(star);
  });
})();
