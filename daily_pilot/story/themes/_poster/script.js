/* 海报页：把 360×640 的海报按屏幕大小等比放大到刚好放下；在手机 App 里多两个按钮（存相册、分享）。 */
(function () {
  var poster = document.getElementById('poster'), stage = document.getElementById('stage');
  if (!poster || !stage) return;
  var W = 360, H = 640;
  function fit() {
    var top = document.querySelector('.bar-top'), bottom = document.getElementById('p-bar');
    var free = window.innerHeight - (top ? top.offsetHeight : 0) - (bottom ? bottom.offsetHeight : 0) - 16;
    var k = Math.min((window.innerWidth - 16) / W, free / H);
    if (!isFinite(k) || k <= 0) k = 1;
    k = Math.min(k, 1.7);
    poster.style.transform = 'scale(' + k + ')';
    stage.style.width = Math.round(W * k) + 'px';
    stage.style.height = Math.round(H * k) + 'px';
  }
  fit();
  window.addEventListener('resize', fit);
  window.addEventListener('load', fit);

  /* 来源参数解析：确保从任意风格/画册点进海报，返回时回到原风格页 */
  try {
    var backEl = document.querySelector('.bar-top a.back');
    var from = new URLSearchParams(location.search).get('from') || '';
    var safeThemes = { neural: 1, jarvis: 1, aurora: 1, starmap: 1, comic: 1, journal: 1, picturebook: 1, kawaii: 1, newspaper: 1, film: 1, minimal: 1, tech: 1, pixel: 1 };
    if (backEl && from) {
      var orig = backEl.getAttribute('href') || '';
      if (from === 'album') {
        backEl.setAttribute('href', '../index.html');
        backEl.textContent = '返回画册';
      } else if (safeThemes[from] && /^\.\.\/\d{4}-\d{2}-\d{2}\.html$/.test(orig)) {
        backEl.setAttribute('href', '../' + from + '/' + orig.slice(3));
      }
    }
  } catch (e) {}

  var app = window.DPApp, save = document.getElementById('p-save'), share = document.getElementById('p-share'), tip = document.getElementById('p-tip');
  if (!app || typeof app.savePoster !== 'function') return;
  if (tip) tip.hidden = true;
  if (save) save.hidden = false;
  if (share) share.hidden = false;
  function send(doShare) {
    var r = poster.getBoundingClientRect(), d = window.devicePixelRatio || 1;
    var name = (document.title || 'daily-pilot').replace(/[^0-9A-Za-z一-鿿]+/g, '-').slice(0, 40);
    try { app.savePoster(Math.round(r.left * d), Math.round(r.top * d), Math.round(r.width * d), Math.round(r.height * d), name, doShare ? 1 : 0); } catch (e) {}
  }
  if (save) save.addEventListener('click', function () { send(false); });
  if (share) share.addEventListener('click', function () { send(true); });
})();
