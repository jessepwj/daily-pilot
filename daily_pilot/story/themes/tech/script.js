// Progressive enhancement: 24H route staggered labels + peek card, plus gentle entrance animation.
(function () {
  try {
    var track = document.getElementById('route-track'), peek = document.getElementById('route-peek');
    if (track) {
      var dots = Array.prototype.slice.call(track.querySelectorAll('.dot'));
      function layoutDots() {
        var narrow = track.clientWidth < 460;
        var n = dots.length;
        var orig = dots.map(function (d) {
          if (!d.hasAttribute('data-orig-left')) d.setAttribute('data-orig-left', d.style.left || '50%');
          return parseFloat(d.getAttribute('data-orig-left')) || 0;
        });
        var crowded = false;
        for (var i = 1; i < n; i++) if (Math.abs(orig[i] - orig[i - 1]) < (narrow ? 14 : 7)) { crowded = true; break; }
        dots.forEach(function (d, i) {
          d.classList.toggle('is-dn', i % 2 === 1);
          if (narrow && crowded && n > 1) {
            var pad = 8;
            var pos = pad + (100 - pad * 2) * (i / (n - 1));
            d.style.left = pos.toFixed(2) + '%';
          } else {
            d.style.left = d.getAttribute('data-orig-left');
          }
        });
      }
      layoutDots();
      window.addEventListener('resize', layoutDots);
      function pick(dot) {
        dots.forEach(function (x) { x.classList.toggle('is-on', x === dot); });
        if (!peek || !dot) return;
        var n = dot.getAttribute('data-n') || '', tm = dot.getAttribute('data-time') || '', cap = dot.getAttribute('data-cap') || '';
        peek.hidden = false;
        peek.innerHTML = '<div class="route-peek-body"><span class="route-peek-time">' + tm + ' · 航段 #' + n + '</span><p class="route-peek-cap"></p></div>' +
          (n ? '<a class="route-peek-go" href="#seg-' + n + '">定位 ↓</a>' : '');
        peek.querySelector('.route-peek-cap').textContent = cap;
      }
      dots.forEach(function (d) { d.addEventListener('click', function () { pick(d); }); });
    }
  } catch (e) {}
  try {
    var motion = document.documentElement.getAttribute('data-motion');
    if (motion === 'off' || motion === 'calm' || (!motion && matchMedia('(prefers-reduced-motion: reduce)').matches) || !('IntersectionObserver' in window)) return;
    var root = document.documentElement;
    root.classList.add('js-anim');
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add('is-in');
        io.unobserve(e.target);
        e.target.querySelectorAll('[data-count]').forEach(function (el) {
          var to = parseInt(el.getAttribute('data-count'), 10) || 0, t0 = performance.now();
          if (to < 2) return;
          (function tick(now) {
            var p = Math.min(1, (now - t0) / 600);
            el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
            if (p < 1) requestAnimationFrame(tick);
          })(t0);
        });
      });
    }, { threshold: 0.08 });
    document.querySelectorAll('.card,.hero').forEach(function (el) { io.observe(el); });
    setTimeout(function () { document.querySelectorAll('.card,.hero').forEach(function (el) { el.classList.add('is-in'); }); }, 1800);
  } catch (e) { document.documentElement.classList.remove('js-anim'); }
})();
