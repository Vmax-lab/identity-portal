// Brings the picture in when all of it is decoded, so it never arrives in pieces. On a slow line the sky alone is enough
// to start after a while; whatever comes later fades in by itself.
(() => {
  document.documentElement.classList.add('js');
  // The styles are read once before the first paint. Otherwise the browser decides whether one page goes over into the next
  // before it has seen the rule that asks for it (@view-transition in styles.css), and simply cuts.
  getComputedStyle(document.documentElement).getPropertyValue('color');
  const still = matchMedia('(prefers-reduced-motion:reduce)');

  // A fold: <details data-fold><summary/><div class="fold"><one child/></div></details>. Opening uncovers the content from
  // under its line while everything else makes room at the same pace; pressing again brings it back the same way, also halfway.
  // Only transforms move: the box slides in and its content slides the other way inside it, so the content itself stands still.
  const fold = details => {
    if (details.run) {
      details.run.open = !details.run.open;
      details.classList.toggle('closing', !details.run.open);
      details.run.moves.forEach(move => move.reverse());
      return;
    }
    const open = !details.open, box = details.querySelector(':scope>.fold');
    if (still.matches || !box?.animate) { details.open = open; return; }
    details.open = true;
    const height = box.offsetHeight, sheet = details.closest('[data-sheet]'), end = sheet || document.body, moves = [], place = scrollY;
    const others = [details.querySelector('summary')];
    for (let node = details; node !== end && node.parentElement !== document.body; node = node.parentElement) others.push(...[...node.parentElement.children].filter(other => other !== node));
    // Where everything stands with the content and without it. Text that is held at the foot of the window moves up, not down.
    const tops = () => others.map(node => node.getBoundingClientRect().top + scrollY), wide = tops(), tall = sheet?.offsetHeight;
    box.style.display = 'none';
    const shut = tops(), low = sheet?.offsetHeight;
    box.style.display = '';
    scrollTo(0, place);
    const move = (node, from, to, more = {}) => {
      const frames = [from, to];
      moves.push(node.animate(open ? frames : frames.reverse(), {duration: 440, easing: 'cubic-bezier(.3,.7,.1,1)', fill: 'both', ...more}));
    };
    const slide = (node, by, more) => move(node, {transform: `translateY(${by}px)`}, {transform: 'none'}, more), up = shut[0] - wide[0] > 1 ? 1 : -1;
    slide(box, up * height);
    move(box.firstElementChild, {transform: `translateY(${-up * height}px)`, opacity: 0}, {transform: 'none', opacity: 1});
    others.forEach((node, i) => { if (Math.abs(shut[i] - wide[i]) > .5) slide(node, shut[i] - wide[i]); });
    if (sheet) move(sheet, {transform: `scaleY(${low / tall})`}, {transform: 'none'}, {pseudoElement: '::before'});
    // At the foot of the page the window has to come up as the page gets shorter: the page comes down by as much meanwhile.
    else if (!open) {
      const spare = scrollY - Math.max(0, document.documentElement.scrollHeight - height - innerHeight);
      if (spare > 0) for (const node of document.body.children) if (node.offsetParent) slide(node, spare);
    }
    details.run = {open, moves};
    details.classList.add('folding');
    details.classList.toggle('closing', !open);
    Promise.all(moves.map(move => move.finished)).then(() => {
      if (!details.run.open) details.open = false;
      moves.forEach(move => move.cancel());
      details.classList.remove('folding', 'closing');
      details.run = null;
    }, () => {});
  };
  document.addEventListener('click', event => {
    const details = event.target.closest('summary')?.parentElement;
    if (!details?.matches('[data-fold]')) return;
    event.preventDefault();
    fold(details);
  });

  // A list that has just been narrowed or widened: lines that stay move to where they belong now, lines that come back fade in.
  window.glide = (lines, change) => {
    const at = line => line.hidden ? null : line.getBoundingClientRect().top, before = new Map([...lines].map(line => [line, at(line)]));
    change();
    if (still.matches) return;
    const moved = [...before].map(([line, was]) => [line, was, at(line)]);
    for (const [line, was, now] of moved) {
      if (now === null || !line.animate) continue;
      if (was === null) line.animate({opacity: [0, 1]}, {duration: 260, easing: 'ease-out'});
      else if (was !== now && Math.min(was, now) < innerHeight) line.animate({transform: [`translateY(${was - now}px)`, 'none']}, {duration: 380, easing: 'cubic-bezier(.16,1,.3,1)'});
    }
  };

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

  // The gate: reaching for 登录 lets a little light in, pressing it lets in the rest while the browser is already on its way.
  const gate = document.getElementById('gate'), enter = document.getElementById('enter');
  if (!gate) return;
  enter.addEventListener('click', event => { if (!(event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) gate.classList.add('open'); });
  addEventListener('pageshow', event => { if (event.persisted) gate.classList.remove('open'); });
})();
