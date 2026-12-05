/* 通用的进场动效：样式在 theme.json 里写一行 "reveal": "选择器"，这些块就会在滚到的时候淡入、轻轻上浮。
   只在动效全开（data-motion="full"）时生效；安静档和静止档什么都不做，内容照常显示。 */
(function () {
  var d = document.documentElement, me = document.currentScript;
  if (d.getAttribute('data-motion') !== 'full' || !('IntersectionObserver' in window) || !me) return;
  var els;
  try { els = [].slice.call(document.querySelectorAll(me.getAttribute('data-sel') || '')); } catch (e) { return; }
  if (!els.length) return;
  els.forEach(function (el) { el.setAttribute('data-rv', ''); });
  d.classList.add('rv');
  var io = new IntersectionObserver(function (list) {
    var k = 0;
    list.forEach(function (en) {
      if (!en.isIntersecting) return;
      io.unobserve(en.target);
      en.target.style.transitionDelay = (k++ * 80) + 'ms';      /* 同时进屏的几块错开一点，一块接一块出来 */
      en.target.classList.add('in');
    });
  }, { rootMargin: '0px 0px -6% 0px', threshold: 0.05 });
  els.forEach(function (el) { io.observe(el); });
  /* 保险：个别旧内核里观察器不触发。三秒后还没出来、又已经在屏幕里或屏幕上方的，直接显示 */
  setTimeout(function () {
    els.forEach(function (el) { if (!el.classList.contains('in') && el.getBoundingClientRect().top < innerHeight) el.classList.add('in'); });
  }, 3000);
})();
