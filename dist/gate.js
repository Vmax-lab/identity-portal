// Both gate actions are plain links; with motion allowed the doors open first.
(() => {
  const gate = document.getElementById('gate'), still = matchMedia('(prefers-reduced-motion: reduce)');
  document.querySelectorAll('[data-door]').forEach(link => link.addEventListener('click', event => {
    if (still.matches || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || gate.classList.contains('open')) return;
    event.preventDefault();
    document.getElementById('inside-title').textContent = link.dataset.door;
    document.getElementById('inside-tag').textContent = link.dataset.tag;
    gate.classList.add('open');
    setTimeout(() => location.assign(link.href), 1100);
  }));
  addEventListener('pageshow', event => { if (event.persisted) gate.classList.remove('open'); });
})();
