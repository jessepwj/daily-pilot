(() => {
  const sleeve = document.querySelector('.sleeve');
  const vista = sleeve.querySelector('.vista');
  const motion = (function(){var m=document.documentElement.getAttribute('data-motion'),q=matchMedia('(prefers-reduced-motion: reduce)');if(!m)return q;return {matches:m==='off',addEventListener:function(){},removeEventListener:function(){},addListener:function(){},removeListener:function(){}};})();
  const root = document.documentElement;
  const far = vista.querySelector('.far');
  const near = vista.querySelector('.near');
  const width = 840, height = 440;
  const paths = [
    [[-100,216],[22,154],[84,213],[172,225],[231,236],[272,216],[318,180],[372,138],[457,171],[502,174],[615,181],[629,59],[688,72],[772,94],[806,144],[937,109]],
    [[-80,191],[31,144],[83,175],[152,220],[217,262],[268,273],[314,236],[377,187],[379,113],[443,105],[493,100],[474,158],[518,156],[591,154],[589,91],[660,77],[751,58],[813,123],[936,54]]
  ];
  const pigments = [
    [[64,104,171],[107,100,235],[150,106,228],[202,109,217],[252,122,194],[236,127,187],[206,127,211]],
    [[69,192,176],[80,241,174],[152,255,163],[133,253,190],[97,240,208],[186,181,255],[252,199,161]]
  ];
  function point(path, ratio) {
    const segmentCount = (path.length - 1) / 3;
    const position = Math.max(0, Math.min(.999999, ratio)) * segmentCount;
    const segment = Math.floor(position), local = position - segment, rest = 1 - local;
    const start = segment * 3;
    return [0, 1].map(axis => rest ** 3 * path[start][axis] + 3 * rest ** 2 * local * path[start + 1][axis] + 3 * rest * local ** 2 * path[start + 2][axis] + local ** 3 * path[start + 3][axis]);
  }
  function pigment(palette, ratio) {
    const position = Math.min(.99999, Math.max(0, ratio)) * (palette.length - 1);
    const index = Math.floor(position), blend = position - index;
    return palette[index].map((value, axis) => Math.round(value + blend * (palette[index + 1][axis] - value))).join(',');
  }
  function paint(canvas, layer) {
    const ctx = canvas.getContext('2d');
    if (!ctx) return false;
    const ratio = Math.min(1.4, Math.max(.68, vista.clientHeight * Math.min(2, devicePixelRatio || 1) / height, vista.clientWidth / width));
    canvas.width = Math.ceil(width * ratio); canvas.height = Math.ceil(height * ratio);
    ctx.scale(ratio, ratio);
    const path = paths[layer], palette = pigments[layer];
    const count = Math.round((layer ? 720 : 400) * ratio);
    for (let index = 0; index <= count; index++) {
      const fraction = index / count, [baseX, baseY] = point(path, fraction);
      const wave = Math.sin(fraction * 29 + layer), riff = Math.sin(fraction * 16 + .8);
      const silk = .5 + .5 * Math.sin(fraction * 318 + 1.9 * Math.sin(fraction * 68));
      const length = (layer ? 126 : 103) + 41 * riff + 22 * wave + 13 * silk;
      const lean = -45 + 64 * wave + 19 * riff;
      const amber = layer ? Math.exp(-((baseX - 415) ** 2) / 400) * .72 : 0;
      const tone = pigment(palette, (baseX + 15) / 850);
      const color = amber > .01 ? tone.split(',').map((value, axis) => Math.round(Number(value) * (1 - amber) + [255,222,153][axis] * amber)).join(',') : tone;
      const shimmer = (layer ? .61 : .39) * (.54 + .46 * silk) * (.88 + .12 * Math.cos(fraction * 46));
      const fade = ctx.createLinearGradient(0, baseY - length, 0, baseY + 6);
      fade.addColorStop(0, `rgba(${color},0)`);
      fade.addColorStop(.24, `rgba(${color},${shimmer * .045})`);
      fade.addColorStop(.69, `rgba(${color},${shimmer * .28})`);
      fade.addColorStop(.90, `rgba(${color},${shimmer * .7})`);
      fade.addColorStop(.945, `rgba(${color},${shimmer})`);
      fade.addColorStop(1, `rgba(${color},0)`);
      ctx.strokeStyle = fade; ctx.lineWidth = (layer ? 3.8 : 5.2) / ratio;
      ctx.beginPath(); ctx.moveTo(baseX + lean, baseY - length);
      ctx.quadraticCurveTo(baseX + lean * .3, baseY - length * .43, baseX, baseY + 6);
      ctx.stroke();
    }
    return true;
  }
  let lastSize = '';
  function compose() {
    const size = `${vista.clientWidth}:${vista.clientHeight}`;
    if (!vista.clientWidth || size === lastSize) return;
    lastSize = size;
    const rearReady = paint(far, 0), frontReady = paint(near, 1);
    if (!rearReady || !frontReady) return;
    for (const canvas of [far, near]) {
      const zoom = Math.max(vista.clientWidth / width, vista.clientHeight / height);
      canvas.style.width = `${width * zoom}px`; canvas.style.height = `${height * zoom}px`;
      canvas.style.left = `${(vista.clientWidth - width * zoom) / 2}px`; canvas.style.top = `${(vista.clientHeight - height * zoom) / 2}px`;
    }
    vista.classList.add('painted');
  }
  let pending = 0;
  const resize = () => { cancelAnimationFrame(pending); pending = requestAnimationFrame(compose); };
  compose();
  if ('ResizeObserver' in window) new ResizeObserver(resize).observe(vista);
  else addEventListener('resize', resize, {passive:true});
  function visibility() { root.classList.toggle('hidden-page', document.hidden); }
  document.addEventListener('visibilitychange', visibility); visibility();
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(entries => sleeve.classList.toggle('resting', !entries[0].isIntersecting)).observe(sleeve);
    const arrivals = new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) {
        if (!motion.matches) entry.target.classList.add('incoming');
        arrivals.unobserve(entry.target);
      }
    }, {threshold:.08});
    document.querySelectorAll('.track,.notes,.light-note').forEach(item => arrivals.observe(item));
    const stats = document.querySelector('.numbers');
    if (stats) {
      const counters = Array.from(stats.querySelectorAll('strong'), label => ({label, final:label.textContent}));
      let frame = 0, counted = false;
      const finish = () => { cancelAnimationFrame(frame); frame = 0; counters.forEach(({label, final}) => { label.textContent = final; }); };
      const observer = new IntersectionObserver(entries => {
        if (!entries[0].isIntersecting) { if (frame) finish(); return; }
        if (counted || motion.matches || document.hidden) return;
        counted = true;
        const start = performance.now();
        const tick = now => {
          if (motion.matches || document.hidden || now >= start + 650) { finish(); return; }
          const ease = 1 - (1 - (now - start) / 650) ** 3;
          counters.forEach(({label, final}) => { label.textContent = String(Math.round(Number(final) * ease)); });
          frame = requestAnimationFrame(tick);
        };
        frame = requestAnimationFrame(tick);
      });
      observer.observe(stats);
      document.addEventListener('visibilitychange', () => { if (document.hidden && frame) finish(); });
    }
  }
  if ('IntersectionObserver' in window) root.classList.add('live-view');
  if (!motion.matches && scrollY < 16) {
    sleeve.classList.add('opening');
    const end = () => sleeve.classList.remove('opening');
    addEventListener('scroll', end, {once:true,passive:true});
    setTimeout(end, 1450);
  }
})();
