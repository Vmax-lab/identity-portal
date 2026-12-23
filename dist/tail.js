// Tail device pages: the boats, copy buttons, list filters, row menus, countdown and local times (confirmations: shell.js).
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const pad = number => String(number).padStart(2, '0');

all('time[data-date]').forEach(node => {
  const date = new Date(node.dateTime);
  if (isNaN(date)) return;
  const day = pad(date.getMonth()+1)+'-'+pad(date.getDate());
  node.textContent = date.getFullYear() === new Date().getFullYear() ? day : date.getFullYear()+'-'+day;
});
all('time[data-time]').forEach(node => {
  const date = new Date(node.dateTime);
  if (!isNaN(date)) node.textContent = pad(date.getHours())+':'+pad(date.getMinutes());
});
all('[data-deadline]').forEach(node => {
  const end = Date.parse(node.dataset.deadline);
  const tick = () => {
    const left = Math.max(0, Math.ceil((end-Date.now())/1000));
    node.textContent = left ? pad(Math.floor(left/60))+':'+pad(left%60) : '已过期';
    if (left) setTimeout(tick, 1000-Date.now()%1000);
  };
  if (!isNaN(end)) tick();
});

// The water: every device gets a place of its own that stays the same from visit to visit. Far ones are small and near the
// skyline. Names stand under them while there is room; with more devices the line under the pointer names its boat.
const fleet = document.querySelector('.fleet'), boats = fleet ? [...fleet.children] : [];
const boatOf = id => boats.find(boat => boat.dataset.boat === id);
if (boats.length) {
  const chance = text => [...text].reduce((sum, letter) => Math.imul(sum ^ letter.charCodeAt(0), 16777619) >>> 0, 2166136261) / 2 ** 32;
  const order = boats.map(boat => [chance(boat.dataset.boat + 'x'), boat]).sort((a, b) => a[0] - b[0]);
  const place = () => {
    const width = fleet.clientWidth, height = fleet.clientHeight, skyline = Math.max(width / 2.56, height) * .33;
    const edge = width * .05, slot = (width - 2 * edge) / boats.length, named = slot >= 84;
    const near = document.querySelector('.head').offsetTop - (named ? 44 : 22), far = skyline + Math.max(12, 48 - boats.length * 3), most = Math.min(slot * .62, width < 640 ? 34 : 58);
    fleet.classList.toggle('named', named);
    order.forEach(([, boat], i) => {
      const own = chance(boat.dataset.boat), depth = boats.length === 1 ? .86 : ((i * .618 + .9) % 1) ** 1.25, y = far + (near - far) * depth;
      const set = (name, value) => boat.style.setProperty(name, value);
      set('--x', edge + slot * (i + (boats.length === 1 ? .36 : .5 + (own - .5) * .4)) + 'px');
      set('--y', y + 'px');
      set('--u', Math.max(7, Math.min(most, (y - skyline) * .4)) + 'px');
      set('--f', own < .4 ? -1 : 1);
      set('--slot', Math.max(120, slot - 10) + 'px');
      set('--w', Math.min(i * 110, 1100) / 1000 + .25 + 's');
      boat.style.zIndex = Math.round(depth * 8);
    });
  };
  place();
  addEventListener('resize', place);
  // Once they are all lit, a lamp answers the pointer at once.
  document.getElementById('dawn').addEventListener('ready', event => setTimeout(() => event.target.classList.add('lit'), 2000));
}

const live = document.getElementById('live');
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = Object.assign(document.createElement('textarea'), {value: text, readOnly: true, className: 'sr-only'});
    document.body.append(area);
    area.select();
    document.execCommand('copy');
    area.remove();
  }
}
document.addEventListener('click', async event => {
  const button = event.target.closest('[data-copy]');
  if (!button) return;
  await copy(button.dataset.copy);
  button.classList.add('copied');
  live.textContent = '';
  setTimeout(() => { live.textContent = '已复制'; }, 50);
  clearTimeout(button.copyTimer);
  button.copyTimer = setTimeout(() => button.classList.remove('copied'), 1600);
});

const rows = document.querySelector('[data-devices]');
if (rows) {
  const view = {state: 'all', owner: '', text: ''};
  const apply = () => glide(rows.children, () => {
    let shown = 0;
    for (const row of rows.children) {
      const match = (view.state === 'all' || row.dataset.state === view.state)
        && (!view.owner || row.dataset.owner === view.owner) && row.dataset.search.includes(view.text);
      row.hidden = !match;
      boatOf(row.dataset.node)?.classList.toggle('aside', !match);
      shown += match;
    }
    document.querySelector('[data-none]').hidden = shown > 0;
  });
  const look = (event, on) => { const row = event.target.closest('.trow'); if (row) boatOf(row.dataset.node)?.classList.toggle('at', on); };
  rows.addEventListener('pointerover', event => { if (event.pointerType !== 'touch') look(event, true); });
  rows.addEventListener('pointerout', event => look(event, false));
  rows.addEventListener('focusin', event => look(event, true));
  rows.addEventListener('focusout', event => look(event, false));
  const group = (selector, key, value) => all(selector).forEach(button => button.addEventListener('click', () => {
    all(selector).forEach(other => other.setAttribute('aria-pressed', other === button));
    view[key] = value(button);
    apply();
  }));
  group('.seg button', 'state', button => button.dataset.filter);
  group('.chips button', 'owner', button => button.dataset.owner);
  document.querySelector('[data-search]').addEventListener('input', event => {
    view.text = event.target.value.trim().toLowerCase();
    apply();
  });
}

const shut = menu => {
  const sheet = menu.querySelector('.act-menu');
  if (menu.classList.contains('closing')) return;
  menu.classList.add('closing');
  Promise.all(sheet.getAnimations?.().map(move => move.finished.catch(() => {})) ?? []).then(() => { menu.open = false; menu.classList.remove('closing'); });
};
document.addEventListener('click', event => {
  all('details.act[open]').forEach(menu => {
    if (!menu.contains(event.target)) shut(menu);
    else if (event.target.closest('summary') === menu.firstElementChild) { event.preventDefault(); shut(menu); }
  });
});
document.addEventListener('keydown', event => {
  const menu = document.querySelector('details.act[open]');
  if (event.key !== 'Escape' || !menu || document.querySelector('dialog[open]')) return;
  shut(menu);
  menu.querySelector('summary').focus();
});
all('details.act').forEach(menu => menu.addEventListener('toggle', () => {
  if (!menu.open) menu.querySelector('details.rename').open = false;
}));
all('details.rename').forEach(item => item.addEventListener('toggle', () => {
  const input = item.querySelector('input[name=name]');
  if (item.open) { input.focus({preventScroll: true}); input.select(); }
}));
