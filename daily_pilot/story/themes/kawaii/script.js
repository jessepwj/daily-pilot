(() => {
  if (!window.matchMedia || !('IntersectionObserver' in window)) return;
  const motion = window.matchMedia('(prefers-reduced-motion: no-preference)');
  if (!motion.matches) return;
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      if (motion.matches) entry.target.classList.add('arrived');
    }
  });
  document.querySelectorAll('[data-entrance], .receiver h1, .reply').forEach(node => observer.observe(node));
})();
