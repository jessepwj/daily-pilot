(() => {
  'use strict';
  const root = document.documentElement;
  const night = document.querySelector('.night');
  const space = document.querySelector('.star-space');
  const starList = document.querySelector('.star-list');
  const recordList = document.querySelector('.records');
  const motion = (function(){var m=document.documentElement.getAttribute('data-motion'),q=matchMedia('(prefers-reduced-motion: reduce)');if(!m)return q;return {matches:m==='off',addEventListener:function(){},removeEventListener:function(){},addListener:function(){},removeListener:function(){}};})();
  if (!night || !space || !starList?.children.length || !recordList) return;

  const compact = value => value.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
  const ignored = new Set(['今天', '一个', '这个', '一天', '我们', '你们', '下来', '起来', '一下', '已经', '时候', '然后', '没有']);
  const grams = value => {
    const result = new Set();
    for (let index = 0; index < value.length - 1; index += 1) {
      const gram = value.slice(index, index + 2);
      if (!ignored.has(gram)) result.add(gram);
    }
    return result;
  };
  const highlight = document.body.dataset.highlight || '';
  const highlightText = compact(highlight);
  const highlightGrams = grams(highlightText);
  const tail = compact(highlight.split(/[：:。；;]/).filter(Boolean).pop() || '');
  const tailGrams = grams(tail);
  const timeKey = value => {
    const match = /^(\d{1,2}):(\d{2})$/.exec((value || '').trim());
    if (!match || Number(match[1]) > 23 || Number(match[2]) > 59) return '';
    return `${Number(match[1])}:${match[2]}`;
  };
  const pairs = Array.from(starList.children, (star, index) => {
    const time = timeKey(star.dataset.time);
    const [hour, minute] = time.split(':').map(Number);
    return {star, record:recordList.children[index], minute:time ? hour * 60 + minute : null, index};
  });
  const timed = pairs.filter(pair => pair.minute !== null).sort((first, second) => first.minute - second.minute || first.index - second.index);
  let nextTimed = 0;
  const ordered = pairs.map(pair => pair.minute === null ? pair : timed[nextTimed++]);
  const stars = ordered.map(pair => pair.star), records = ordered.map(pair => pair.record);
  if (ordered.some((pair, index) => pair.index !== index)) {
    starList.append(...stars);
    recordList.append(...records);
    records.forEach((record, index) => { record.querySelector('.record-index').textContent = String(index + 1); });
  }
  const captions = stars.map(star => compact(`${star.dataset.caption || ''} ${star.dataset.say || ''}`));
  const captionGrams = captions.map(grams);
  const namesByTime = new Map();
  document.querySelectorAll('.event-names [data-title]').forEach(event => {
    const time = timeKey(event.dataset.time);
    const title = (event.dataset.title || '').trim();
    if (!time || !title) return;
    if (!namesByTime.has(time)) namesByTime.set(time, new Set());
    namesByTime.get(time).add(title);
  });
  const eventTitle = star => {
    const key = timeKey(star.dataset.time);
    const choices = namesByTime.get(key);
    return choices?.size === 1 && stars.filter(item => timeKey(item.dataset.time) === key).length === 1 ? Array.from(choices)[0] : '';
  };
  const exact = highlightText.length >= 2 ? stars.filter((star, index) => captions[index].includes(highlightText) || compact(eventTitle(star)) === highlightText) : [];
  let primaryIndex = exact.length === 1 ? stars.indexOf(exact[0]) : 0;
  let bestScore = 0;
  if (exact.length !== 1 && highlightText.length >= 3) {
    captionGrams.forEach((tokens, index) => {
      let score = 0;
      let matches = 0;
      for (const token of highlightGrams) {
        if (!tokens.has(token)) continue;
        matches += 1;
        const frequency = captionGrams.filter(candidate => candidate.has(token)).length;
        score += (1 + Math.log((stars.length + 1) / (frequency + 1))) * (tailGrams.has(token) ? 1.8 : 1);
      }
      const normalized = score / Math.sqrt(Math.max(1, tokens.size));
      if (matches >= Math.min(3, highlightGrams.size) && matches / Math.max(1, highlightGrams.size) >= .12 && normalized > bestScore) {
        primaryIndex = index;
        bestScore = normalized;
      }
    });
  }
  stars.forEach((star, index) => {
    const primary = index === primaryIndex;
    star.classList.toggle('primary', primary);
    records[index]?.classList.toggle('primary-record', primary);
    const link = star.querySelector('a');
    const fullName = eventTitle(star) || star.querySelector('.star-name').textContent;
    const characters = Array.from(fullName);
    star.querySelector('.star-name').textContent = characters.length > 6 ? `${characters.slice(0, 6).join('')}…` : fullName;
    const heading = records[index]?.querySelector('.record-header h3');
    if (heading) heading.textContent = fullName;
    link.title = fullName;
    link.setAttribute('aria-label', `第 ${index + 1} 颗星，${star.dataset.time || '今日'}，${fullName}，查看观测记录${primary ? '，今日主星' : ''}`);
    link.addEventListener('click', event => {
      const target = records[index];
      if (!target || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      root.classList.add('settled');
      target.focus({ preventScroll: true });
      target.scrollIntoView({ behavior: motion.matches ? 'auto' : 'smooth', block: 'start' });
      history.replaceState(null, '', `#${target.id}`);
    });
    link.addEventListener('keydown', event => {
      let next = index;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = (index + 1) % stars.length;
      else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = (index - 1 + stars.length) % stars.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = stars.length - 1;
      else return;
      event.preventDefault();
      stars[next].querySelector('a').focus();
    });
  });
  document.querySelectorAll('.back-map').forEach(link => link.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const index = records.indexOf(link.closest('.observation'));
    stars[Math.max(0, index)].querySelector('a').focus({ preventScroll: true });
    document.querySelector('#day-map').scrollIntoView({ behavior: motion.matches ? 'auto' : 'smooth' });
    history.replaceState(null, '', '#day-map');
  }));

  const placeStars = () => {
    if ([1, 4, 8, 12].includes(stars.length)) return;
    const columns = stars.length <= 3 ? stars.length : 3;
    const rows = Math.ceil(stars.length / columns);
    space.style.height = `${Math.max(280, rows * 105)}px`;
    stars.forEach((star, index) => {
      const row = Math.floor(index / columns);
      const col = row % 2 ? columns - 1 - index % columns : index % columns;
      const x = columns === 1 ? 50 : 17 + col * 64 / (columns - 1);
      const y = rows === 1 ? 48 + (col % 2 ? -8 : 8) : 17 + row * 65 / (rows - 1) + (col % 2 ? 3 : -3);
      star.style.setProperty('--x', `${x}%`);
      star.style.setProperty('--y', `${y}%`);
    });
  };
  placeStars();
  const drawThreads = () => {
    const bounds = space.getBoundingClientRect();
    const points = stars.map(star => {
      const point = star.getBoundingClientRect();
      return `${(point.left + point.width / 2 - bounds.left).toFixed(2)},${(point.top + point.height / 2 - bounds.top).toFixed(2)}`;
    });
    const path = points.length > 1 ? `M${points.join(' L')}` : '';
    space.querySelectorAll('.threads path').forEach(thread => thread.setAttribute('d', path));
    const line = space.querySelector('.thread-line');
    space.style.setProperty('--path-length', path ? line.getTotalLength() : 0);
  };
  drawThreads();
  root.classList.add('map-ready');
  if ('ResizeObserver' in window) new ResizeObserver(drawThreads).observe(space);
  else window.addEventListener('resize', drawThreads);

  const canvas = document.querySelector('.sky');
  const context = canvas?.getContext('2d');
  let width = 0;
  let height = 0;
  let particles = [];
  let frame = 0;
  let active = true;
  let clock = 0;
  let previousTime = 0;
  let pointerX = 0;
  let pointerY = 0;
  const seeded = value => {
    const number = Math.sin(value * 127.1 + 311.7) * 43758.5453;
    return number - Math.floor(number);
  };
  const resizeSky = () => {
    if (!context) return;
    width = night.clientWidth;
    height = night.clientHeight;
    const scale = Math.min(window.devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    const count = Math.min(width < 700 ? 88 : 155, Math.max(48, Math.round(width * height / 3400)));
    particles = Array.from({ length: count }, (_, index) => ({ x: seeded(index + 1) * width, y: seeded(index + 80) * height, depth: index % 3 + 1, phase: seeded(index + 170) * Math.PI * 2 }));
    paintSky();
  };
  const paintSky = () => {
    if (!context) return;
    context.clearRect(0, 0, width, height);
    for (const particle of particles) {
      const drift = motion.matches ? 0 : clock * .0006 * particle.depth;
      const x = (particle.x + drift + pointerX * particle.depth + width) % width;
      const y = (particle.y - drift * .3 + pointerY * particle.depth + height) % height;
      const shimmer = motion.matches ? .8 : .65 + Math.sin(clock * .00045 + particle.phase) * .2;
      context.fillStyle = `rgba(190,209,243,${(.12 + particle.depth * .12) * shimmer})`;
      context.beginPath();
      context.arc(x, y, .35 + particle.depth * .2, 0, Math.PI * 2);
      context.fill();
    }
    const meteor = clock % 13500;
    if (!motion.matches && meteor > 3000 && meteor < 3850) {
      const progress = (meteor - 3000) / 850;
      const headX = width * (.9 - progress * .55);
      const headY = height * (.12 + progress * .29);
      const length = Math.min(85, width * .2);
      const gradient = context.createLinearGradient(headX, headY, headX + length, headY - length * .52);
      gradient.addColorStop(0, `rgba(244,235,204,${Math.sin(progress * Math.PI) * .6})`);
      gradient.addColorStop(1, 'rgba(206,220,249,0)');
      context.strokeStyle = gradient;
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(headX, headY);
      context.lineTo(headX + length, headY - length * .52);
      context.stroke();
    }
  };
  const tick = time => {
    frame = 0;
    if (!active || document.hidden || motion.matches || !context) return;
    if (!previousTime) previousTime = time;
    if (time - previousTime >= 32) {
      clock += Math.min(time - previousTime, 80);
      previousTime = time;
      paintSky();
    }
    frame = requestAnimationFrame(tick);
  };
  const updateMotion = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    previousTime = 0;
    root.classList.toggle('motion-on', !motion.matches);
    root.classList.toggle('sky-paused', !active || document.hidden);
    if (!motion.matches && active && !document.hidden && context) frame = requestAnimationFrame(tick);
    else paintSky();
  };
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(entries => {
      active = entries[0].isIntersecting;
      updateMotion();
    }).observe(night);
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('is-seen');
        observer.unobserve(entry.target);
      });
    }, { threshold: .08 });
    records.forEach(record => observer.observe(record));
  }
  night.addEventListener('pointermove', event => {
    if (event.pointerType !== 'mouse' || motion.matches) return;
    const bounds = night.getBoundingClientRect();
    pointerX = ((event.clientX - bounds.left) / bounds.width - .5) * 3;
    pointerY = ((event.clientY - bounds.top) / bounds.height - .5) * 3;
  }, { passive: true });
  night.addEventListener('pointerleave', () => { pointerX = 0; pointerY = 0; });
  window.addEventListener('scroll', () => {
    root.classList.add('settled');
    if (!motion.matches) pointerY = Math.min(3, window.scrollY * .01);
  }, { passive: true, once: false });
  document.addEventListener('visibilitychange', updateMotion);
  motion.addEventListener('change', updateMotion);
  if ('ResizeObserver' in window) new ResizeObserver(resizeSky).observe(night);
  else window.addEventListener('resize', resizeSky);
  resizeSky();
  updateMotion();
})();
