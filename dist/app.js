// Home: which platform is being looked at, the walk into STARGATE and Mission, pilipala's screen going dark, and the real-name form. Every link works without this file.
// The page asks for it before it is first painted, because coming back starts on another picture than the page itself.
(() => {
  const home = document.getElementById('home'), lands = document.getElementById('lands'), sky = document.getElementById('dawn');
  const still = matchMedia('(prefers-reduced-motion: reduce)');

  // The address said once where someone came from; a reload or a bookmark should not say it again.
  const params = new URLSearchParams(location.search);
  if (params.has('from') || params.has('left')) {
    params.delete('from');
    params.delete('left');
    history.replaceState(history.state, '', location.pathname + (params.size ? '?' + params : '') + location.hash);
  }

  const land = target => target.closest?.('a[data-land]');
  const look = link => { if (link) home.dataset.at = link.dataset.land; else delete home.dataset.at; };
  const focused = () => land(document.activeElement)?.matches(':focus-visible') ? land(document.activeElement) : null;
  lands.addEventListener('pointerover', event => { if (event.pointerType === 'mouse' && land(event.target)) look(land(event.target)); });
  lands.addEventListener('pointerleave', event => { if (event.pointerType === 'mouse') look(focused()); });
  lands.addEventListener('pointerdown', event => { if (event.pointerType !== 'mouse') look(land(event.target)); });
  lands.addEventListener('pointercancel', () => look(focused()));
  lands.addEventListener('focusin', event => { if (event.target.matches(':focus-visible')) look(land(event.target)); });
  lands.addEventListener('focusout', event => { if (!walk && !lands.contains(event.relatedTarget)) look(null); });

  // The walk: one camera move from this picture to the first frame of the site it leads to. Every layer is told its whole way at
  // once, as transforms and opacities, so it runs on while the browser is already fetching the next page.
  const WALK = 520, LEAVE = 300, BACK = 560, STEPS = 26;
  const part = name => sky.querySelector(name), subject = key => part(`.subject[data-land=${key}]`);
  const ease = t => {   // cubic-bezier(.45,0,.1,1)
    let low = 0, high = 1, s = t;
    for (let i = 0; i < 22; i++) { s = (low + high) / 2; if (1.35 * (1 - s) ** 2 * s + .3 * (1 - s) * s * s + s ** 3 < t) low = s; else high = s; }
    return 3 * (1 - s) * s * s + s ** 3;
  };
  const between = (a, b, p) => a + (b - a) * p;
  const ramp = (from, to) => p => { const x = Math.min(Math.max((p - from) / (to - from), 0), 1); return x * x * (3 - 2 * x); };
  let walk = null;
  // The same way backwards is not the same film: it, too, leaves gently and comes to rest at its end.
  const play = (node, at) => { if (node) walk.moves.push(node.animate(Array.from({length: STEPS + 1}, (_, i) => at(walk.home ? 1 - ease(i / STEPS) : ease(i / STEPS))), {duration: walk.home ? BACK : WALK, fill: 'both'})); };
  const fade = (node, at) => play(node, p => ({opacity: at(p)}));
  /** Moves a node by `map`, p -> [a, b, c, d, e, f] over the window's own coordinates. A node that was raised by being looked at comes down on the way. */
  const travel = (node, map, seen) => {
    if (!node) return;
    const box = node.getBoundingClientRect(), up = new DOMMatrix(getComputedStyle(node).transform).f, x = box.left, y = box.top - up;
    play(node, p => {
      const [a, b, c, d, e, f] = map(p);
      return {transform: `matrix(${[a, b, c, d, a * x + c * y + e - x, b * x + d * y + f - y + up * (1 - p)].map(v => v.toFixed(5))})`, ...(seen && {opacity: seen(p)})};
    });
  };

  const steps = {
    // The planet's edge is a circle in the picture (its top .34 across, its radius 1.02 of the world's width) and in STARGATE's
    // opening. The camera rolls along it to where the trail leaves it, so that one circle comes to lie on the other all the way.
    // A tall window shows no edge: there the camera rises and the edge comes up under the trail.
    s() {
      const world = part('.stage').getBoundingClientRect(), trail = subject('s').getBoundingClientRect(), orbit = part('.orbit'), limb = part('.limb');
      const wide = innerWidth, end = [wide / 2, orbit.clientHeight / 2 + 144], radius = parseFloat(getComputedStyle(orbit).getPropertyValue('--r')) / 100 * wide;
      const tall = world.width < world.height, skyline = world.top + world.height * getComputedStyle(home).getPropertyValue('--from');
      const foot = tall ? [trail.left + .2375 * trail.width, trail.top + .987 * trail.height] : [trail.left + .2396 * trail.width, trail.top + .9484 * trail.height];
      const lean = (tall ? 21.8 : 32.1) * Math.PI / 180;
      let start = [wide / 2, skyline], turn = 0, grow = 1.5;
      if (!tall) {
        const middle = [world.left + .34 * world.width, skyline + 1.02 * world.width], was = 1.02 * world.width;
        turn = Math.asin((middle[0] - foot[0]) / was);
        start = [middle[0] - was * Math.sin(turn), middle[1] - was * Math.cos(turn)];
        grow = radius / was;
      }
      const at = (p, depth, angle, size, from) => {
        const c = Math.cos(angle) * size, s = Math.sin(angle) * size;
        return [c, s, -s, c, start[0] + depth * (end[0] - start[0]) * p - c * from[0] + s * from[1], start[1] + depth * (end[1] - start[1]) * p - s * from[0] - c * from[1]];
      };
      const camera = depth => p => at(p, depth, turn * p, grow ** (depth * p), start);
      travel(part('.stage'), camera(1));
      travel(subject('t'), camera(1.5));
      for (const node of [subject('m'), part('.end'), subject('e')]) travel(node, camera(1.8));
      travel(limb, p => at(p, 1, turn * (p - 1), grow ** (p - 1), end), tall ? ramp(.28, .66) : ramp(.06, .46));
      fade(orbit.firstElementChild, ramp(.40, .88));
      // The trail stands up and draws together into one thin line of light, which stands there when STARGATE opens.
      // It gets to its place a little ahead of everything else: on a quick line STARGATE takes over before the last frames here.
      const line = ramp(.50, .76), ahead = p => p + p * p * (1 - p), foothold = p => [between(foot[0], end[0], ahead(p)), between(tall ? skyline : foot[1], end[1], p)];
      play(part('.beam'), p => {
        const [x, y] = foothold(p), wide = 1 + 5 * (1 - line(p)), high = 1 + 2.4 * (1 - ramp(.56, .88)(p));
        return {opacity: .9 * line(p), transform: `translate(${(x - end[0]).toFixed(3)}px,${(y - end[1]).toFixed(3)}px) scale(${wide.toFixed(4)},${high.toFixed(4)})`};
      });
      // Squeezed after it is turned, so the two are kept apart: a browser blends them badly inside one matrix.
      const raised = new DOMMatrix(getComputedStyle(subject('s')).transform).f, left = trail.left, top = trail.top - raised;
      play(subject('s'), p => {
        const x = .2 ** p * (1 - .94 * ramp(.26, .62)(p)), y = between(foot[1], end[1], p) - top + raised * (1 - p);
        return {
          opacity: 1 - ramp(.54, .72)(p),
          transform: `translate(${(between(foot[0], end[0], ahead(p)) - left).toFixed(3)}px,${y.toFixed(3)}px) scale(${x.toFixed(5)},${(1.6 ** p).toFixed(5)}) rotate(${(-lean * Math.min(p / .72, 1)).toFixed(5)}rad) translate(${left - foot[0]}px,${top - foot[1]}px)`,
        };
      });
      return (link => new URL('/auth/login?next=%23from-home', link.href));
    },
    // Straight up to the two middle doors until they fill the window. The house comes with them; what is further away grows less.
    m() {
      const end = part('.end'), knot = part('.knot'), door = end.getBoundingClientRect(), up = new DOMMatrix(getComputedStyle(end).transform).f, tied = knot.getBoundingClientRect();
      const house = subject('m');
      home.classList.add('inside');
      const [left, right] = end.querySelectorAll('.leaf'), a = left.getBoundingClientRect(), b = right.getBoundingClientRect(), full = knot.getBoundingClientRect();
      const small = [door.width / (b.right - a.left), door.height / a.height];
      const hold = [(door.left - a.left * small[0]) / (1 - small[0]), (door.top - up - (a.top - up) * small[1]) / (1 - small[1])];
      const zoom = (x, y) => [x, 0, 0, y, hold[0] * (1 - x), hold[1] * (1 - y)];
      const near = depth => p => zoom(small[0] ** (-p * depth), small[1] ** (-p * depth));
      travel(part('.stage'), near(.34));
      travel(subject('s'), near(.34));
      travel(subject('t'), near(.5), p => 1 - ramp(.2, .5)(p));
      travel(subject('e'), near(.85), p => 1 - ramp(.2, .5)(p));
      travel(house, near(1));
      const doors = p => { const [x, , , y, e, f] = zoom(small[0] ** (1 - p), small[1] ** (1 - p)); return [x, y, e, f + up * (1 - p)]; }, matrix = (x, y, e, f) => `matrix(${[x, 0, 0, y, e, f].map(v => v.toFixed(5))})`;
      play(end, p => ({transform: matrix(...doors(p))}));
      play(knot, p => ({transform: `scale(${(tied.width / full.width / small[0]) ** (1 - p)},${(tied.height / full.height / small[1]) ** (1 - p)})`}));
      for (const leaf of [left, right]) fade(leaf, ramp(.10, .52));
      fade(part('.eaves'), p => .92 * ramp(.34, .72)(p));
      // The dark round the edges belongs to the window, not to the doors: it stays where it is while they grow.
      play(part('.edge'), p => { const [x, y, e, f] = doors(p); return {opacity: ramp(.3, .92)(p), transform: matrix(1 / x, 1 / y, -e / x, -f / y)}; });
      return link => { const to = new URL(link.href); to.searchParams.set('from', 'home'); return to; };
    },
  };

  const go = () => { if (walk && !walk.sent) { walk.sent = true; clearTimeout(walk.timer); history.replaceState({...history.state, walked: walk.key}, ''); location.assign(walk.to); } };
  const back = () => {
    clearTimeout(walk?.timer);
    walk?.moves.forEach(move => move.cancel());
    walk = null;
    home.classList.remove('going', 'inside', 'from');
    if (history.state?.walked) history.replaceState({...history.state, walked: null}, '');   // told once, however it ended
  };
  const words = () => document.querySelectorAll('.bar,.hello,.lands,.also');

  // Coming back from STARGATE or Mission the camera takes the same way backwards: the page opens on the frame the walk ended on
  // (home.css, .from), and draws back from it when the pictures are at hand. They are if they have been seen before; otherwise the
  // frame just fades, so the names never come much later than on any other opening. A press or a key puts everything in its
  // place at once and does what it was meant to.
  const settle = () => { if (walk?.home) back(); };
  const retreat = key => {
    home.classList.remove('from', 'inside');
    look(lands.querySelector(`[data-land=${key}]`));
    walk = {moves: [], home: true};
    home.classList.add('going');
    steps[key]();
    fade(part('.fine'), p => 1 - ramp(.4, .9)(p));
    // On a tall window the names stand where Mission's lit doors still are at first: there they come later, and quicker.
    const over = key === 'm' && innerWidth < innerHeight;
    for (const node of words()) walk.moves.push(node.animate({opacity: [0, 1]}, {...(over && node === lands ? {duration: 70, delay: 155} : {duration: 130, delay: 90}), easing: 'ease-out', fill: 'both'}));
    const mine = walk;
    Promise.all(mine.moves.map(move => move.finished)).then(() => { if (walk === mine) back(); }, () => {});
  };
  const comeBack = key => {
    if (!steps[key] || !subject(key) || still.matches || !home.animate || document.getElementById('realname')) return;
    walk = {moves: [], home: true};
    home.classList.add('from', ...(key === 'm' ? ['inside'] : []));
    const waiting = walk, image = subject(key).querySelector('img');
    const start = () => {
      if (walk !== waiting || waiting.moves.length || !sky.classList.contains('ready') || !image.complete) return;
      clearTimeout(waiting.timer);
      sky.classList.add('here');
      retreat(key);
    };
    waiting.timer = setTimeout(() => {
      if (walk !== waiting) return;
      const cover = part(key === 's' ? '.orbit' : '.end');
      waiting.moves = [cover.animate({opacity: [1, 0]}, {duration: 240, easing: 'ease-out', fill: 'both'}), ...[...words()].map(node => node.animate({opacity: [0, 1]}, {duration: 90, easing: 'ease-out', fill: 'both'}))];
      waiting.moves[0].finished.then(() => { if (walk === waiting) back(); }, () => {});
    }, 110);
    addEventListener('ready', start);
    image.addEventListener('load', start);
    start();
  };
  for (const type of ['pointerdown', 'keydown']) addEventListener(type, settle, {capture: true, passive: true});
  // The browser's Back, when it had to load the page again: the entry remembers which way someone left.
  const walked = performance.getEntriesByType('navigation')[0]?.type === 'back_forward' && history.state?.walked;
  if (history.state?.walked) history.replaceState({...history.state, walked: null}, '');
  comeBack('back' in home.dataset ? home.dataset.at : walked);
  const known = new Set();
  const greet = link => {   // the line to the other site is opened as soon as someone reaches for it
    if (!link || link.dataset.state) return;
    if (link.dataset.land === 'e') load();
    if (link.dataset.land === 't' && !known.has('t')) {   // Tail is on this site: what its page shows first
      known.add('t');
      for (const name of ['strip', 'sats']) document.head.append(Object.assign(document.createElement('link'), {rel: 'prefetch', as: 'image', type: 'image/avif', href: `/dawn/${name}.avif`}));
    }
    if (!steps[link.dataset.land] || known.has(link.origin) || link.origin === location.origin) return;
    known.add(link.origin);
    document.head.append(Object.assign(document.createElement('link'), {rel: 'preconnect', href: link.origin}));
  };
  for (const type of ['pointerover', 'pointerdown', 'focusin']) lands.addEventListener(type, event => greet(land(event.target)), {passive: true});

  // pilipala opens in a tab of its own, so this page stays where it is: the projector goes off while someone is over there and comes
  // on again when they are back. The dark screen is a second drawing of the same place, fetched when someone reaches for pilipala.
  const lit = subject('e')?.querySelector('picture');
  let off = null, dark = null;
  const load = () => {
    if (off || !lit || still.matches || !home.animate) return;
    off = lit.cloneNode(true);
    for (const node of off.children) for (const name of ['srcset', 'src']) if (node.hasAttribute(name)) node.setAttribute(name, node.getAttribute(name).replace('/dawn/e', '/dawn/e-off'));
    off.classList.add('off');
    lit.before(off);
  };
  const dim = touched => {
    load();
    if (!off || dark || !sky.classList.contains('ready')) return;
    const mine = dark = {moves: [], touched};
    // Should no other tab come to the front, the light is not kept waiting.
    mine.timer = setTimeout(() => { if (!document.hidden) light(); }, 1500);
    off.lastElementChild.decode().then(() => {
      if (dark !== mine) return;
      const how = {duration: 320, easing: 'ease-in', fill: 'both'};
      mine.moves = [off.animate({opacity: [0, 1, 1], offset: [0, .3, 1]}, how), lit.animate({opacity: [1, 1, 0], offset: [0, .3, 1]}, how)];
    }, () => {});
  };
  const light = () => {
    const was = dark;
    if (!was) return;
    clearTimeout(was.timer);
    if (was.touched) look(null);      // a finger leaves nothing to look at behind
    if (!was.moves.length) { dark = null; return; }
    was.moves.push(lit.animate({opacity: [0, .7, .38, 1], offset: [0, .28, .42, 1]}, {duration: 760, easing: 'ease-out', fill: 'both'}));
    was.moves.at(-1).finished.then(() => { was.moves.forEach(move => move.cancel()); dark = null; }, () => {});
  };
  document.addEventListener('visibilitychange', () => { if (dark && !document.hidden) { clearTimeout(dark.timer); dark.timer = setTimeout(light, 220); } });
  document.addEventListener('click', event => {
    if (!event.defaultPrevented && event.target.closest('a[target="_blank"]:is([data-app-id=media],[data-site=media])')) dim(event.pointerType === 'touch');
  });

  // The whole window is a way in, so the press that puts the open account panel away must not also go somewhere.
  let dismissing = false;
  addEventListener('pointerdown', () => { dismissing = !!document.querySelector('details[data-menu][open]'); }, true);
  addEventListener('click', event => { if (walk?.home) settle(); else if (walk) { event.preventDefault(); event.stopPropagation(); go(); } }, true);
  addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !walk) return;
    // While the camera moves Esc goes there at once; after that it is the browser's own 「stop」, and the page comes back.
    if (walk.moves.some(move => move.playState === 'running')) { event.preventDefault(); event.stopPropagation(); go(); } else { back(); look(focused()); }
  }, true);
  lands.addEventListener('click', event => {
    const link = land(event.target);
    if (dismissing && event.detail) { dismissing = false; return event.preventDefault(); }
    if (!link || !steps[link.dataset.land] || link.dataset.state || event.defaultPrevented || still.matches || !sky.classList.contains('ready')
      || !home.animate || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    look(link);
    walk = {moves: [], key: link.dataset.land};
    home.classList.add('going');
    walk.to = steps[link.dataset.land]()(link).href;
    fade(part('.fine'), p => 1 - ramp(.4, .9)(p));
    for (const node of words()) walk.moves.push(node.animate({opacity: [1, 0]}, {duration: 120, easing: 'ease-out', fill: 'both'}));
    walk.timer = setTimeout(go, LEAVE);
  });
  // Back through the browser's own memory: the page still stands where the walk ended, so it only has to go the same way back.
  addEventListener('pageshow', event => {
    if (!event.persisted || !walk) return;
    const key = walk.key;
    back();
    if (key && !still.matches) retreat(key); else look(focused());
  });

  const dialog = document.getElementById('realname');
  if (!dialog) return;
  // 没实名不能进门：对话框关不掉，填完提交后整页刷新。
  dialog.close();
  dialog.addEventListener('cancel', event => event.preventDefault());
  dialog.showModal();
  const form = dialog.querySelector('form[action="/account/profile"]');
  form.addEventListener('input', () => {
    const value = key => form.querySelector(`[data-rn="${key}"]`).value.trim();
    let cohort = value('cohort');
    if (/^20\d\d$/.test(cohort)) cohort = cohort.slice(2);
    form.querySelector('[data-rn-preview]').textContent = value('name') || '你填写的姓名';
    form.querySelector('[data-rn-registry]').textContent = cohort && value('advisor') ? ` · 登记为 ${cohort} 届 · 导师 ${value('advisor')}` : '';
  });

  // Posted with fetch: a mistake comes back next to its field and what was typed stays.
  function showErrors(errors, general) {
    form.querySelectorAll('[aria-invalid]').forEach(input => { input.removeAttribute('aria-invalid'); input.removeAttribute('aria-describedby'); });
    form.querySelectorAll('[data-err-for]').forEach(slot => { slot.hidden = true; slot.textContent = ''; });
    let first = null;
    for (const [name, text] of Object.entries(errors)) {
      const input = form.querySelector(`[name="${CSS.escape(name)}"]`), slot = form.querySelector(`[data-err-for="${CSS.escape(name)}"]`);
      if (!input || !slot) continue;
      slot.id = slot.id || `rn-err-${name}`;
      slot.textContent = text;
      slot.hidden = false;
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-describedby', slot.id);
      first = first || input;
    }
    if (general) {
      const slot = form.querySelector('[data-err-for="*"]');
      slot.textContent = general;
      slot.hidden = false;
    }
    if (first) first.focus();
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('[type=submit]');
    showErrors({});
    button.disabled = true;
    try {
      const response = await fetch(form.action, {method: 'POST', body: new FormData(form), credentials: 'same-origin',
                                                  headers: {Accept: 'application/json'}});
      const data = await response.json().catch(() => ({}));
      if (response.ok && data.next) return location.assign(data.next);
      if (data.errors) return showErrors(data.errors);
      // Refused before anything ran (an old page) versus an answer that never came (the write may have happened).
      showErrors({}, response.status === 403 ? '页面已过期，实名没有保存。请刷新页面后再试。'
        : data.error || '实名是否已保存暂时无法确认。请刷新页面核对，再决定是否提交。');
    } catch {
      showErrors({}, '网络没有连上，实名是否已保存暂时无法确认。请刷新页面核对，再决定是否提交。');
    } finally {
      button.disabled = false;
    }
  });
})();
