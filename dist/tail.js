// Tail device pages: the drawing of who is online, copy buttons, list filters, row menus, countdown and local times (confirmations: shell.js).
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

// The drawing: the line is the control server. Who is online sits on it; the others hang from it by how long they have been
// gone, on a scale that gives an hour, a day, a week and a month about the same room. Somebody else's device says only that it
// is offline: it waits under the scale, 「多久未知」. Names stand there while they fit; otherwise one is named at a time.
const chart = document.querySelector('[data-fall]'), drops = chart ? all('.drop', chart) : [];
const dropOf = id => drops.find(drop => drop.dataset.drop === id);
let named;
const spotlight = drop => {
  if (named === drop) return;
  for (const [item, on] of [[named, false], [drop, true]]) {
    if (!item) continue;
    item.classList.toggle('at', on);
    document.querySelector(`[data-node="${item.dataset.drop}"],[data-ref="${item.dataset.drop}"]`)?.classList.toggle('at', on);
  }
  named = drop;
};
if (drops.length) {
  const LEFT = 64, NAME = 112, GAP = 36, hour = 3600000;
  for (const drop of drops) {
    drop.gone = drop.classList.contains('on') ? 0 : Math.max(0, (Date.now() - Date.parse(drop.dataset.seen)) / hour);   // NaN: nobody knows
    drop.classList.toggle('lost', isNaN(drop.gone));
  }
  const lost = drops.some(drop => isNaN(drop.gone)), known = drops.map(drop => drop.gone).filter(gone => gone > 0);
  const most = Math.max(30, ...known) * 1.2, deep = gone => Math.log1p(gone) / Math.log1p(most);
  const order = (a, b) => (isNaN(a.gone) ? Infinity : a.gone) - (isNaN(b.gone) ? Infinity : b.gone) || 0;
  const groups = ['own', 'lab'].map(of => ({title: chart.querySelector(`[data-of=${of}]`), drops: drops.filter(drop => drop.classList.contains('lab') === (of === 'lab')).sort(order)}))
    .filter(group => group.drops.length || group.title?.remove());
  const set = (node, name, value) => node.style.setProperty(name, value);
  const ticks = [[0, '在线'], ...known.length ? [[1, '1 小时'], [24, '1 天'], [168, '1 周'], [720, '1 个月'], [8760, '1 年']].filter(([gone]) => gone < most) : [], ...lost ? [[NaN, '多久未知']] : []].map(([gone, text]) => {
    const tick = Object.assign(document.createElement('div'), {className: 'tick' + (gone === 0 ? ' now' : isNaN(gone) ? ' lost' : ''), gone});
    tick.append(Object.assign(document.createElement('span'), {textContent: text}));
    chart.prepend(tick);
    return tick;
  });
  chart.classList.toggle('level', !known.length && !lost);
  let i = 0;
  for (const group of groups) for (const drop of group.drops) set(drop, '--w', .2 + Math.min(i++ * .05, .3) + 's');
  const points = [];
  const place = () => {
    const width = chart.clientWidth, top = chart.querySelector('.server').offsetTop, [own, lab] = groups;
    const room = width - LEFT - 16 - GAP * (groups.length - 1), count = drops.length;
    // Everybody is named, or at least one's own devices are, or nobody is until pointed at.
    const few = !!lab && count * NAME > room && own.drops.length * NAME + lab.drops.length * 16 <= room;
    const wide = few && Math.min(190, Math.max(NAME, (room - lab.drops.length * 28) / own.drops.length));
    const slots = groups.map((group, i) => !few ? Math.min(190, room / count) : i ? Math.min(NAME - 1, (room - own.drops.length * wide) / lab.drops.length) : wide);
    const foot = chart.clientHeight - top - (slots.some(slot => slot >= NAME) ? 34 : 10), reach = foot - (lost ? 42 : 0);
    const fall = gone => isNaN(gone) ? foot : gone ? Math.max(12, reach * deep(gone)) : 0;
    set(chart, '--wide', width + 'px');
    points.length = 0;
    let x = LEFT + 16;
    groups.forEach((group, i) => {
      if (group.title) set(group.title, '--x', Math.min(x, width - group.title.offsetWidth) + 'px');
      for (const drop of group.drops) {
        const at = x + slots[i] / 2, y = fall(drop.gone);
        set(drop, '--x', at + 'px');
        set(drop, '--fall', y + 'px');
        set(drop, '--slot', slots[i] - 6 + 'px');
        set(drop, '--bob', Math.min(10, Math.max(4, slots[i] * .8)) + 'px');
        set(drop, '--air', slots[i] < 16 ? '0px' : '4px');
        drop.classList.toggle('named', slots[i] >= NAME);
        points.push({drop, x: at, y: top + y});
        x += slots[i];
      }
      x += GAP;
    });
    for (const tick of ticks) set(tick, '--y', top + fall(tick.gone) + 'px');
  };
  place();
  addEventListener('resize', place);
  // The nearest point within 22px either way, also where such areas overlap. The list is the way there for the keyboard.
  const hit = event => {
    const box = chart.getBoundingClientRect(), x = event.clientX - box.left, y = event.clientY - box.top;
    let nearest, best = Infinity;
    for (const point of points) {
      const dx = Math.abs(x - point.x), dy = Math.abs(y - point.y), far = dx * dx + dy * dy;
      if (dx <= 22 && dy <= 22 && far < best && !point.drop.classList.contains('aside')) [nearest, best] = [point.drop, far];
    }
    return nearest;
  };
  chart.addEventListener('pointermove', event => { if (event.pointerType !== 'touch') spotlight(hit(event)); });
  chart.addEventListener('pointerleave', event => { if (event.pointerType !== 'touch') spotlight(); });
  document.addEventListener('click', event => {
    if (event.target.closest('.trow')) return;
    const drop = chart.contains(event.target) ? hit(event) : undefined;
    spotlight(drop === named && event.pointerType === 'touch' ? undefined : drop);
  });
  document.addEventListener('keydown', event => { if (event.key === 'Escape') spotlight(); });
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

// Each list narrows itself and what it has in the drawing. Shared devices have no management id.
all('[data-list]').forEach(list => {
  const rows = list.querySelector('[data-devices]');
  if (!rows) return;
  const drop = row => dropOf(row.dataset.node || row.dataset.ref);
  const search = list.querySelector('input[data-search]'), owner = list.querySelector('[data-owner-filter]');
  const filters = all('[data-filter]', list);
  const view = {state: 'all'};
  const filter = state => {
    view.state = state;
    filters.forEach(other => other.setAttribute('aria-pressed', other.dataset.filter === state));
  };
  const apply = () => glide(rows.children, () => {
    let shown = 0;
    const text = search.value.trim().toLowerCase();
    for (const row of rows.children) {
      const match = (view.state === 'all' || row.dataset.state === view.state || (view.state === 'lab' && row.dataset.owner === 'lab'))
        && (!owner?.value || row.dataset.owner === owner.value) && row.dataset.search.includes(text);
      row.hidden = !match;
      drop(row)?.classList.toggle('aside', !match);
      shown += match;
    }
    const empty = list.querySelector('[data-none]');
    empty.hidden = shown > 0;
  });
  const look = (event, on) => {
    const row = event.target.closest('.trow');
    if (row && !row.contains(event.relatedTarget)) spotlight(on ? drop(row) : undefined);
  };
  rows.addEventListener('pointerover', event => { if (event.pointerType !== 'touch') look(event, true); });
  rows.addEventListener('pointerout', event => { if (event.pointerType !== 'touch') look(event, false); });
  rows.addEventListener('focusin', event => look(event, true));
  rows.addEventListener('focusout', event => look(event, false));
  filters.forEach(button => button.addEventListener('click', () => {
    filter(view.state === button.dataset.filter ? 'all' : button.dataset.filter);
    if (view.state === 'lab') owner.value = '';
    apply();
  }));
  owner?.addEventListener('change', () => {
    if (owner.value && view.state === 'lab') filter('all');
    apply();
  });
  list.addEventListener('updated', apply);
  search.addEventListener('input', apply);
});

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
// A menu at the foot of the window brings itself into view, and again when the field for a new name makes it taller.
const reveal = node => node.scrollIntoView({block: 'nearest', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth'});
all('details.act').forEach(menu => menu.addEventListener('toggle', event => {
  if (event.target !== menu) return;
  if (menu.open) reveal(menu.querySelector('.act-menu'));
  else menu.querySelector('details.rename').open = false;
}));
all('details.rename').forEach(item => item.addEventListener('toggle', () => {
  const input = item.querySelector('input[name=name]');
  if (!item.open) return;
  input.focus({preventScroll: true});
  input.select();
  reveal(item.closest('.act-menu'));
}));

// A typed name is only a search, never a member id. Keep the select for native submission.
function memberPicker(form, change) {
  const select = form.elements.owner, picker = form.querySelector('.picker');
  const input = picker.querySelector('input'), clear = picker.querySelector('[data-clear]');
  const panel = picker.querySelector('.choices'), list = panel.querySelector('ul');
  const options = [...select.options].slice(1).map((option, i) => {
    const item = document.createElement('li');
    item.setAttribute('role', 'option');
    item.id = 'person-' + i;
    item.dataset.value = option.value;
    item.textContent = option.text;
    list.append(item);
    return item;
  });
  let active;
  const highlight = item => {
    active?.setAttribute('aria-selected', 'false');
    active = item;
    if (!item) return input.removeAttribute('aria-activedescendant');
    item.setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', item.id);
    item.scrollIntoView({block: 'nearest'});
  };
  const show = open => {
    panel.hidden = !open;
    input.setAttribute('aria-expanded', open);
    highlight(null);
    if (!open) return;
    const term = select.value ? '' : input.value.trim().toLowerCase();
    for (const item of options) item.hidden = !item.textContent.toLowerCase().includes(term);
    panel.querySelector('p').hidden = options.some(item => !item.hidden);
    if (select.value) highlight(options.find(item => item.dataset.value === select.value));
    panel.scrollIntoView({block: 'nearest'});
  };
  const choose = id => {
    select.value = id;
    input.value = select.value ? select.selectedOptions[0].text : '';
    clear.hidden = !id;
    show(false);
    change();
  };
  picker.hidden = false;
  select.required = false;
  select.hidden = true;
  form.querySelector('#recipient-label').htmlFor = input.id;
  input.addEventListener('click', () => { input.select(); show(panel.hidden); });
  input.addEventListener('input', () => {
    select.value = '';
    clear.hidden = !input.value;
    show(true);
    change();
  });
  clear.addEventListener('click', () => { choose(''); input.focus(); });
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Escape' && !panel.hidden) {
      event.preventDefault();
      event.stopPropagation();
      show(false);
    } else if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      if (panel.hidden) show(true);
      const choices = options.filter(item => !item.hidden), n = choices.length;
      if (!n) return;
      const down = event.key === 'ArrowDown', index = active ? choices.indexOf(active) : down ? -1 : 0;
      highlight(choices[(index + (down ? 1 : -1) + n) % n]);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (active) choose(active.dataset.value);
      else show(true);
    }
  });
  list.addEventListener('mousedown', event => event.preventDefault());
  list.addEventListener('click', event => {
    const item = event.target.closest('[role=option]');
    if (item) { choose(item.dataset.value); input.focus(); }
  });
  const leave = event => { if (!panel.hidden && !picker.contains(event.target)) show(false); };
  document.addEventListener('focusin', leave);
  document.addEventListener('click', leave);
  return {choose, input};
}

const assignment = document.querySelector('.assignment');
if (assignment) {
  const form = assignment.closest('form'), edit = form.matches('#editor');
  const select = form.elements.owner, save = form.querySelector('[type=submit]');
  const impact = form.querySelector('[data-impact]'), problem = form.querySelector('[data-problem]');
  const members = [...select.options].slice(1);
  const counts = new Map();
  for (const {dataset: {name}} of members) counts.set(name, (counts.get(name) || 0) + 1);
  const names = new Map(members.map(option => {
    const name = option.dataset.name;
    return [option.value, counts.get(name) > 1 ? option.text : name];
  }));
  let row, busy = false;
  const update = () => {
    const old = row?.dataset, name = names.get(select.value);
    const previous = names.get(old?.owner);
    const changed = select.value !== old?.owner;
    save.disabled = busy || !!old?.uncertain || !changed || !name;
    if (!name) impact.textContent = '请选择 lab 或一位成员。';
    else if (previous && changed) impact.textContent = '从 ' + previous + ' 改为 ' + name + '，可能影响设备之间的连接。';
    else if (select.value === 'lab') impact.textContent = '所有成员都能在实验室共用列表里看到这台设备。';
    else impact.textContent = name + ' 可以在「我的设备」里看到这台设备。';
  };
  const picker = memberPicker(form, update);
  assignment.addEventListener('change', update);
  if (!edit) {
    update();
    form.addEventListener('submit', event => { if (save.disabled) event.preventDefault(); });
  } else {
    const list = form.closest('[data-list]'), rows = list.querySelector('[data-devices]');
    const tools = list.querySelector('.tools');
    const button = target => target.querySelector('[data-edit]');
    const close = () => {
      if (!row || busy) return;
      button(row).setAttribute('aria-expanded', 'false');
      form.hidden = true;
      list.append(form);
      row = null;
    };
    const toggle = target => {
      if (busy) return;
      const opening = target !== row;
      glide(rows.children, () => {
        close();
        if (!opening) return;
        row = target;
        button(row).setAttribute('aria-expanded', 'true');
        row.append(form);
        form.hidden = false;
        problem.hidden = !row.dataset.uncertain;
        problem.querySelector('span').textContent = row.dataset.uncertain || '';
        assignment.inert = !problem.hidden;
        form.elements.id.value = row.dataset.node;
        picker.choose(row.dataset.owner);
      });
      // With a mouse or a keyboard one goes on typing at once; on a touch screen that would only bring up the keyboard.
      (opening && !assignment.inert && matchMedia('(pointer:fine)').matches ? picker.input : button(target)).focus({preventScroll: true});
      if (opening) reveal(target);
    };
    rows.addEventListener('click', event => {
      if (event.target.closest('[data-edit],[data-cancel]')) toggle(event.target.closest('.trow'));
    });
    rows.addEventListener('keydown', event => {
      if (event.key === 'Escape' && row && !event.isComposing && !event.target.closest('.act')) toggle(row);
    });
    tools.addEventListener('input', close);
    list.querySelector('.tools .picks').addEventListener('click', close);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (busy || save.disabled || !row) return;
      const data = new URLSearchParams(new FormData(form));
      busy = true;
      save.textContent = '正在保存…';
      save.disabled = true;
      problem.hidden = true;
      assignment.inert = tools.inert = true;
      let answer, fresh;
      try {
        answer = await fetch(form.action, {method: 'POST', body: data, credentials: 'same-origin', cache: 'no-store',
          signal: AbortSignal.timeout?.(30000)});
        if (answer.ok) {
          const page = new DOMParser().parseFromString(await answer.text(), 'text/html');
          fresh = all('.admin [data-node]', page).find(item => item.dataset.node === data.get('id'));
        }
      } catch { /* An interrupted POST may have succeeded. Never repeat it automatically. */ }
      busy = false;
      assignment.inert = tools.inert = false;
      save.textContent = '保存';
      if (!fresh?.querySelector('[data-edit]') || fresh.dataset.owner !== data.get('owner')) {
        problem.querySelector('span').textContent = answer?.status === 403 ? '没有权限或页面已过期。'
          : answer?.status === 400 ? '没能保存，请核对设备和成员。' : '结果没确认，请刷新列表核对。';
        if (answer?.status !== 400) {
          row.dataset.uncertain = problem.querySelector('span').textContent;
          button(row).append(Object.assign(document.createElement('small'), {textContent: '待核对'}));
          assignment.inert = true;
        }
        problem.hidden = false;
        problem.querySelector('a').focus({preventScroll: true});
        return;
      }
      const current = row, items = [...rows.children], index = items.indexOf(row);
      close();
      current.dataset.owner = fresh.dataset.owner;
      current.querySelector('.c-own').replaceWith(fresh.querySelector('.c-own'));
      list.querySelector('[data-filter=lab] b').textContent = all('[data-owner="lab"]', rows).length;
      list.dispatchEvent(new Event('updated'));
      const next = items.slice(index).find(item => !item.hidden) || items.findLast(item => !item.hidden);
      (next ? button(next) : list.querySelector('[aria-pressed=true]')).focus({preventScroll: true});
      const name = names.get(current.dataset.owner);
      live.textContent = current.querySelector('strong').textContent + ' 的归属已改为 ' + name;
      live.classList.replace('sr-only', 'saved');
      clearTimeout(live.timer);
      live.timer = setTimeout(() => live.classList.replace('saved', 'sr-only'), 3500);
    });
  }
}
