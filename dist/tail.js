// Tail device pages: copy buttons, list filters, row menus, countdown and local times (confirmations: shell.js).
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
  const apply = () => {
    let shown = 0;
    for (const row of rows.children) {
      const match = (view.state === 'all' || row.dataset.state === view.state)
        && (!view.owner || row.dataset.owner === view.owner) && row.dataset.search.includes(view.text);
      row.hidden = !match;
      shown += match;
    }
    document.querySelector('[data-none]').hidden = shown > 0;
  };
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

document.addEventListener('click', event => {
  all('details.act[open]').forEach(menu => { if (!menu.contains(event.target)) menu.open = false; });
});
document.addEventListener('keydown', event => {
  const menu = document.querySelector('details.act[open]');
  if (event.key !== 'Escape' || !menu || document.querySelector('dialog[open]')) return;
  menu.open = false;
  menu.querySelector('summary').focus();
});
all('details.act').forEach(menu => menu.addEventListener('toggle', () => {
  if (!menu.open) menu.querySelector('details.rename').open = false;
}));
all('details.rename').forEach(item => item.addEventListener('toggle', () => {
  const input = item.querySelector('input[name=name]');
  if (item.open) { input.focus(); input.select(); }
}));
