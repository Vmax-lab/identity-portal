// Signed-out pages show the light of the hour too. On the gate, 登录 also opens the door; the link itself navigates and
// nothing waits for it.
(() => {
  const root = document.documentElement, gate = document.getElementById('gate'), enter = document.getElementById('enter');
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
  if (!gate) return;
  enter.addEventListener('click', event => { if (!(event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) gate.classList.add('open'); });
  addEventListener('pageshow', event => { if (event.persisted) gate.classList.remove('open'); });
})();
