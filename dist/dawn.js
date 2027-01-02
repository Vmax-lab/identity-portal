// Brings the picture in when all of it is decoded, so it never arrives in pieces. On a slow line the sky alone is enough
// to start after a while; whatever comes later fades in by itself.
(() => {
  document.documentElement.classList.add('js');
  // The styles are read once before the first paint. Otherwise the browser decides whether one page goes over into the next
  // before it has seen the rule that asks for it (@view-transition in styles.css), and simply cuts.
  getComputedStyle(document.documentElement).getPropertyValue('color');

  const sky = document.getElementById('dawn');
  if (!sky) return;
  const images = [...sky.querySelectorAll('img')];
  // From one page of this site to the next, a picture that is already here stands there at once instead of coming in again.
  const here = () => document.referrer.startsWith(location.origin + '/') && images.every(image => {
    const got = performance.getEntriesByName(image.currentSrc)[0];
    return got && got.transferSize < got.encodedBodySize;
  });
  const decoded = images.map(image => image.decode().catch(() => {}));
  const wait = time => new Promise(done => setTimeout(done, time));
  Promise.race([Promise.all(decoded), decoded[0].then(() => wait(4000))]).then(() => {
    if (here()) sky.classList.add('here');
    sky.classList.add('ready');
    sky.dispatchEvent(new Event('ready', {bubbles: true}));
  });
})();
