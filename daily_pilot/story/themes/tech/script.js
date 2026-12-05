// Progressive enhancement only: fade cards in and count the numbers up. Everything is readable without it.
(function () {
  try {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window)) return;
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
