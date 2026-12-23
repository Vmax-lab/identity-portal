// Signed-out inner pages (errors, 已退出) show the light of the hour. The gate itself has its own script, dawn.js.
(() => {
  const root = document.documentElement;
  const light = () => {
    const now = new Date(), h = now.getHours() + now.getMinutes() / 60, time = h >= 5 && h < 9 ? 'dawn' : h >= 9 && h < 16 ? 'day' : h >= 16 && h < 19 ? 'dusk' : 'night';
    const p = time === 'night' ? .42 : (h - 5) / 14;
    root.dataset.time = time;
    root.style.setProperty('--sx', (p * 74 - 10).toFixed(2) + 'vw');
    root.style.setProperty('--sk', (p * 72 - 38).toFixed(2) + 'deg');
    const theme = document.querySelector('meta[name=theme-color]');
    if (theme) theme.content = getComputedStyle(root).getPropertyValue('--wall-hi').trim();
  };
  light();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) light(); });
})();
