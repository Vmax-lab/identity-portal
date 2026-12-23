// Brings the picture in when all of it is decoded, so it never arrives in pieces. On a slow line the sky alone is enough
// to start after a while; whatever comes later fades in by itself.
(() => {
  document.documentElement.classList.add('js');
  const sky = document.getElementById('dawn');
  if (!sky) return;
  const images = [...sky.querySelectorAll('img')], decoded = images.map(image => image.decode().catch(() => {}));
  const wait = time => new Promise(done => setTimeout(done, time));
  Promise.race([Promise.all(decoded), decoded[0].then(() => wait(4000))]).then(() => {
    sky.classList.add('ready');
    sky.dispatchEvent(new Event('ready', {bubbles: true}));
  });

  // The gate: reaching for 登录 lets a little light in, pressing it lets in the rest while the browser is already on its way.
  const gate = document.getElementById('gate'), enter = document.getElementById('enter');
  if (!gate) return;
  enter.addEventListener('click', event => { if (!(event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) gate.classList.add('open'); });
  addEventListener('pageshow', event => { if (event.persisted) gate.classList.remove('open'); });
})();
