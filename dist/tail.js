// Tail device pages: the lamps, copy buttons, list filters, row menus, countdown and local times (confirmations: shell.js).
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

// The ground: every device gets a place of its own that stays the same from visit to visit. Far ones are small and near the
// skyline. Names stand under them while there is room; with more devices the line under the pointer names its lamp. A lit one
// is joined to the nearest satellite.
const ground = document.querySelector('.lamps'), lamps = ground ? [...ground.children] : [];
const lampOf = id => lamps.find(lamp => lamp.dataset.lamp === id);
let litLamp;
const spotlight = lamp => {
  if (litLamp === lamp) return;
  litLamp?.classList.remove('at');
  litLamp = lamp;
  lamp?.classList.add('at');
};
if (ground) {
  const chance = text => [...text].reduce((sum, letter) => Math.imul(sum ^ letter.charCodeAt(0), 16777619) >>> 0, 2166136261) / 2 ** 32;
  const order = lamps.slice().sort((a, b) => chance(a.dataset.lamp + 'x') - chance(b.dataset.lamp + 'x'));
  const shared = order.filter(lamp => lamp.classList.contains('lab'));
  const main = order.filter(lamp => !lamp.classList.contains('lab'));
  const points = [];
  const join = (line, x, y, to) => {
    line.style.setProperty('--long', Math.hypot(to.x - x, to.y - y) + 'px');
    line.style.setProperty('--turn', Math.atan2(to.x - x, y - to.y) + 'rad');
  };
  const place = () => {
    const width = ground.clientWidth, height = ground.clientHeight, skyline = height * parseFloat(getComputedStyle(ground).getPropertyValue('--hz'));
    const sats = all('.sat').map(sat => ({x: sat.offsetLeft, y: sat.offsetTop + sat.offsetHeight * .14}));
    all('.link').forEach((line, i) => {
      line.style.setProperty('--x', sats[0].x + 'px');
      line.style.setProperty('--y', sats[0].y + 'px');
      join(line, sats[0].x, sats[0].y, sats[i + 1]);
    });
    // Give personal names their own space. Shared lights sit nearer the horizon.
    const named = main.length > 0 && width >= 118 * main.length + 16;
    const edge = named ? Math.min(width * .05, Math.max(8, (width - 124 * main.length) / 2)) : width * .05;
    const available = width - 2 * edge;
    const near = document.querySelector('.head').offsetTop - 36, far = skyline + 14;
    const split = shared.length > 0 && main.length > 0;
    ground.classList.toggle('named', named);
    points.length = 0;
    const arrange = (group, start, end) => group.forEach((lamp, i) => {
      const slot = available / group.length;
      const fraction = group.length === 1 ? .7 : ((i * .618 + .9) % 1) ** 1.1;
      const depth = start + (end - start) * fraction;
      const jitter = (chance(lamp.dataset.lamp) - .5) * Math.min(slot * .4, Math.max(0, slot - 140));
      const x = edge + slot * (i + .5) + jitter, y = far + (near - far) * depth;
      points.push({lamp, x, y});
      const set = (name, value) => lamp.style.setProperty(name, value);
      set('--x', x + 'px');
      set('--y', y + 'px');
      set('--u', Math.min(slot * .3, 3.2 + 3.6 * depth) + 'px');
      set('--slot', Math.min(slot, Math.max(140, slot * .6)) + 'px');
      set('--w', Math.min(i * 90, 900) / 1000 + .25 + 's');
      lamp.style.zIndex = Math.round(depth * 8);
      const ray = lamp.querySelector('.ray');
      if (ray) join(ray, x, y, sats.reduce((best, sat) => Math.abs(sat.x - x) < Math.abs(best.x - x) ? sat : best));
    });
    arrange(shared, 0, split ? .4 : 1);
    arrange(main, split ? .65 : 0, 1);
  };
  place();
  addEventListener('resize', place);
  // The decorative strip is behind the page. Pick the closest light in a 44px area,
  // even when adjacent touch areas overlap. The list provides the keyboard equivalent.
  const hit = event => {
    if (event.target.closest('main,header')) return;
    const box = ground.getBoundingClientRect();
    const x = event.clientX - box.left, y = event.clientY - box.top;
    if (y < 0 || y > box.height) return;
    let nearest, distance = Infinity;
    for (const point of points) {
      const dx = x - point.x, dy = y - point.y;
      if (Math.abs(dx) > 22 || Math.abs(dy) > 22 || point.lamp.classList.contains('aside')) continue;
      const d = dx * dx + dy * dy;
      if (d < distance) { nearest = point.lamp; distance = d; }
    }
    return nearest;
  };
  if (ground.querySelector('.lamp span')) {
    document.addEventListener('pointermove', event => {
      if (event.pointerType !== 'touch' && !event.target.closest('.trow')) spotlight(hit(event));
    });
    document.addEventListener('click', event => {
      if (event.target.closest('.trow')) return;
      const lamp = hit(event);
      spotlight(lamp === litLamp ? null : lamp);
    });
    document.addEventListener('keydown', event => { if (event.key === 'Escape') spotlight(null); });
    document.addEventListener('pointerleave', event => { if (event.pointerType !== 'touch') spotlight(null); });
  }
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

// Each list filters its own lamps and devices. Shared devices have no management id.
all('[data-list]').forEach(list => {
  const rows = list.querySelector('[data-devices]');
  if (!rows) return;
  const lamp = row => lampOf(row.dataset.node || row.dataset.ref);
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
      const match = (view.state === 'all' || row.dataset.state === view.state || row.dataset[view.state] === 'true')
        && (!owner?.value || row.dataset.owner === owner.value) && row.dataset.search.includes(text);
      row.hidden = !match;
      lamp(row)?.classList.toggle('aside', !match);
      shown += match;
    }
    const empty = list.querySelector('[data-none]');
    empty.hidden = shown > 0;
    if (view.state === 'unassigned') empty.textContent = text ? '没有符合条件的设备。' : '没有待设置的设备了。';
    else empty.textContent = list.classList.contains('shared') ? '没有找到这台共用设备。' : '没有符合条件的设备。';
  });
  const look = (event, on) => {
    const row = event.target.closest('.trow');
    if (row && !row.contains(event.relatedTarget)) spotlight(on ? lamp(row) : null);
  };
  rows.addEventListener('pointerover', event => { if (event.pointerType !== 'touch') look(event, true); });
  rows.addEventListener('pointerout', event => { if (event.pointerType !== 'touch') look(event, false); });
  rows.addEventListener('focusin', event => look(event, true));
  rows.addEventListener('focusout', event => look(event, false));
  filters.forEach(button => button.addEventListener('click', () => {
    filter(view.state === button.dataset.filter ? 'all' : button.dataset.filter);
    if (view.state === 'unassigned') owner.value = '';
    apply();
  }));
  owner?.addEventListener('change', () => {
    if (owner.value && view.state === 'unassigned') filter('all');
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
all('details.act').forEach(menu => menu.addEventListener('toggle', () => {
  if (!menu.open) menu.querySelector('details.rename').open = false;
}));
all('details.rename').forEach(item => item.addEventListener('toggle', () => {
  const input = item.querySelector('input[name=name]');
  if (item.open) { input.focus({preventScroll: true}); input.select(); }
}));

// A typed name is only a search, never a member id. Keep the select for native submission.
function memberPicker(form, change) {
  const select = form.elements.member_id, picker = form.querySelector('.picker');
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
  };
  const choose = (id, missing = false) => {
    if (missing) select.selectedIndex = -1;
    else select.value = id;
    input.value = select.value ? select.selectedOptions[0].text : '';
    clear.hidden = !id && !missing;
    show(false);
    change();
  };
  picker.hidden = false;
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
  const select = form.elements.member_id, lab = form.elements.lab, save = form.querySelector('[type=submit]');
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
    const old = row?.dataset, fixed = old?.protected === 'true', shared = lab.value === 'true';
    const name = names.get(select.value);
    const missing = row?.hasAttribute('data-missing-owner');
    const previous = missing ? '原成员' : !fixed && old?.owner && (names.get(old.owner) || row.querySelector('.owner-name').textContent);
    const changed = !old || missing || (!fixed && select.value !== old.owner) || lab.value !== old.lab;
    const unresolved = !fixed && (!select.selectedOptions.length || (!name && picker.input.value));
    save.disabled = busy || !!old?.uncertain || !changed || unresolved || (!edit && !name && !shared);
    if (!select.selectedOptions.length) impact.textContent = '原成员已不在名单里，请重新选择或清空归属。';
    else if (unresolved) impact.textContent = '请从列表中选择成员，或清空归属。';
    else if (fixed) impact.textContent = shared ? '所有成员都能看到这台设备，个人设备和共用设备都能连。' : '这台设备不会出现在共用列表里，原有的基础设施用途不变。';
    else if (!name && !shared) impact.textContent = edit && changed
      ? (previous ? '从' + previous + '名下移出' : '停止共用') + '后，这台设备暂时连不上。' : '请选择成员，或打开 lab 共用。';
    else if (shared) {
      const owner = name ? '归' + name + '，' : '不指定成员，';
      impact.textContent = (previous && (missing || old.owner !== select.value) ? '从' + previous + '名下移出，' : '') + owner + '所有成员都能看到，已接入的个人设备都能连。';
    } else if (old?.lab === 'true') impact.textContent = '停止共用后，只有' + name + '能用自己的设备连接它。';
    else if (previous && old.owner !== select.value) impact.textContent = '改成' + name + '的设备后，' + previous + '就连不上它了。';
    else impact.textContent = name + '可以用自己的其他设备连接它。';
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
        const fixed = row.dataset.protected === 'true';
        form.elements.id.value = row.dataset.node;
        form.querySelector('[data-recipient]').hidden = fixed;
        form.querySelector('[data-fixed]').hidden = !fixed;
        lab.value = row.dataset.lab;
        picker.choose(fixed ? '' : row.dataset.owner, row.hasAttribute('data-missing-owner'));
      });
      button(target).focus({preventScroll: true});
      if (opening) target.scrollIntoView({block: 'nearest'});
    };
    rows.addEventListener('click', event => {
      if (event.target.closest('[data-edit],[data-cancel]')) toggle(event.target.closest('.trow'));
    });
    rows.addEventListener('keydown', event => {
      if (event.key === 'Escape' && row && !event.isComposing && !event.target.closest('.act')) toggle(row);
    });
    tools.addEventListener('input', close);
    list.querySelector('.seg').addEventListener('click', close);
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
      if (!fresh || fresh.hasAttribute('data-missing-owner') || fresh.dataset.lab !== data.get('lab') || !fresh.querySelector('[data-edit]') || (row.dataset.protected !== 'true' && fresh.dataset.owner !== data.get('member_id'))) {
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
      current.removeAttribute('data-missing-owner');
      for (const field of ['owner', 'lab', 'unassigned', 'protected']) current.dataset[field] = fresh.dataset[field];
      for (const selector of ['.c-own', '.nm']) current.querySelector(selector).replaceWith(fresh.querySelector(selector));
      for (const key of ['lab', 'unassigned']) {
        list.querySelector('[data-filter="' + key + '"] b').textContent = all('[data-' + key + '="true"]', rows).length;
      }
      list.dispatchEvent(new Event('updated'));
      const next = items.slice(index).find(item => !item.hidden) || items.findLast(item => !item.hidden);
      (next ? button(next) : list.querySelector('[aria-pressed=true]')).focus({preventScroll: true});
      const name = names.get(current.dataset.owner);
      const result = current.dataset.protected === 'true' ? '基础设施' : name ? '归' + name : '未指定成员';
      live.textContent = current.querySelector('strong').textContent + '已更新，' + result
        + (current.dataset.lab === 'true' ? '，实验室共用' : '，不共用');
      live.classList.replace('sr-only', 'saved');
      clearTimeout(live.timer);
      live.timer = setTimeout(() => live.classList.replace('saved', 'sr-only'), 3500);
    });
  }
}
