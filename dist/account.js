// Account pages: one member at a time, local times, press-and-hold delete, reveal and copy one-time secrets, list search and filters.
document.querySelectorAll('time[data-timestamp]').forEach(node => {
  const date = new Date(Number(node.dataset.timestamp) * 1000), pad = n => String(n).padStart(2, '0');
  if (isNaN(date)) return;
  node.dateTime = date.toISOString();
  node.title = date.toLocaleString('zh-CN');
  node.textContent = `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
});

// Pointer: hold 1.2 s to delete. Keyboard (click with detail 0) falls through to the confirm in shell.js.
document.querySelectorAll('.hold').forEach(button => {
  const labels = button.querySelectorAll('span:not(.fill)'), idle = labels[0].textContent;
  const say = text => labels.forEach(label => { label.textContent = text; });
  let timer;
  const stop = () => { if (button.dataset.held) return; clearTimeout(timer); button.classList.remove('holding'); say(idle); };
  button.addEventListener('pointerdown', event => {
    if (event.button) return;
    button.classList.add('holding');
    say('继续按住…');
    timer = setTimeout(() => { button.dataset.held = '1'; say('正在删除…'); button.form.requestSubmit(button); }, 1200);
  });
  for (const type of ['pointerup', 'pointerleave', 'pointercancel']) button.addEventListener(type, stop);
  button.addEventListener('click', event => { if (event.detail) event.preventDefault(); });
  button.addEventListener('contextmenu', event => event.preventDefault());
});

document.querySelectorAll('[data-reveal]').forEach(button => {
  const field = document.getElementById(button.dataset.reveal);
  const show = on => { field.classList.toggle('is-hidden', !on); button.textContent = on ? '隐藏' : '显示'; button.setAttribute('aria-pressed', on); };
  show(false);
  button.hidden = false;
  button.addEventListener('click', () => show(field.classList.contains('is-hidden')));
});

document.querySelectorAll('[data-copy]').forEach(button => {
  const field = document.getElementById(button.dataset.copy), idle = button.textContent;
  const input = field instanceof HTMLInputElement;
  button.hidden = input && !navigator.clipboard;
  let reset;
  button.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(input ? field.value : field.textContent); button.textContent = '已复制'; }
    catch {
      if (input) field.select();
      button.textContent = input ? '请手动复制' : '请手动选中地址复制';
    }
    clearTimeout(reset);
    reset = setTimeout(() => { button.textContent = idle; }, input ? 1600 : 2400);
  });
});

// Member list and operation log: a search box and status chips narrow the list. Items carry data-text (lower case)
// and data-flags; nothing is removed, only hidden. The tools stay hidden without JavaScript.
document.querySelectorAll('[data-find]').forEach(tools => {
  const list = document.getElementById(tools.dataset.find), none = document.querySelector(`[data-find-none="${tools.dataset.find}"]`);
  if (!list) return;
  const key = `find-${tools.dataset.find}`, view = {flag: '', text: '', ...JSON.parse(sessionStorage.getItem(key) || '{}')};
  const apply = () => glide(list.querySelectorAll('[data-text]'), () => {
    sessionStorage.setItem(key, JSON.stringify(view));
    let shown = 0;
    for (const item of list.querySelectorAll('[data-text]')) {
      const match = (!view.flag || item.dataset.flags.split(' ').includes(view.flag)) && item.dataset.text.includes(view.text);
      item.hidden = !match;
      shown += match;
    }
    if (none) none.hidden = shown > 0;
    list.dispatchEvent(new Event('narrowed'));
  });
  const chips = tools.querySelectorAll('[data-flag]'), field = tools.querySelector('input[type=search]');
  chips.forEach(chip => chip.addEventListener('click', () => {
    chips.forEach(other => other.setAttribute('aria-pressed', other === chip));
    view.flag = chip.dataset.flag;
    apply();
  }));
  field?.addEventListener('input', () => { view.text = field.value.trim().toLowerCase(); apply(); });
  // Coming back from an action or a person keeps the filter (this tab only).
  if (view.flag || view.text) {
    chips.forEach(chip => chip.setAttribute('aria-pressed', chip.dataset.flag === view.flag));
    if (field) field.value = view.text;
    apply();
  }
  tools.hidden = false;
});

// Members: the list, and one person. The address keeps who is open (#m-<number>), so back, reload and the page that
// follows an action all return to the same person. Phones show the list first and put the scroll position back.
const people = document.querySelector('[data-people]');
if (people) {
  const rows = [...people.querySelectorAll('.mrow')], narrow = matchMedia('(max-width:900px)');
  const id = link => link.dataset.person;
  let last = sessionStorage.getItem('people-open'), y = 0;
  // A person's Tail devices come from that person's own page, once, when they are first opened. Failing to read them is
  // said in place and never looks like "no devices"; the link to that page stays.
  const devices = async person => {
    const box = person.querySelector('[data-load]');
    if (!box) return;
    const list = box.querySelector('.devs'), note = text => { const p = Object.assign(document.createElement('p'), {textContent: text}); (list.querySelector('.line>div') || list).replaceChildren(p); };
    const url = box.dataset.load;
    delete box.dataset.load;
    note('正在读取…');
    try {
      const answer = await fetch(url, {credentials: 'same-origin', cache: 'no-store'});
      const read = answer.ok && new DOMParser().parseFromString(await answer.text(), 'text/html').querySelector(`#${box.id} .devs`);
      if (!read) throw 0;
      list.replaceWith(document.importNode(read, true));
    } catch { note('暂时读不到。不代表没有设备，请稍后重试。'); box.dataset.load = url; }
  };
  // The mark beside the open person goes from line to line instead of jumping.
  const now = document.createElement('i'), nav = people.querySelector('.members');
  now.className = 'mnow';
  nav.append(now);
  const mark = () => {
    const row = rows.find(row => row.hasAttribute('aria-current') && !row.hidden);
    now.hidden = !row;
    if (row) { now.style.height = row.offsetHeight + 'px'; now.style.transform = `translateY(${row.offsetTop}px)`; }
  };
  addEventListener('resize', mark);
  const show = (target, focus) => {
    for (const person of people.querySelectorAll('.person')) person.hidden = person.id !== target;
    for (const row of rows) row.toggleAttribute('aria-current', id(row) === target);
    people.toggleAttribute('data-open', !!target);
    mark();
    if (target) {
      sessionStorage.setItem('people-open', last = target);
      if (narrow.matches) scrollTo(0, 0);
      if (focus) document.getElementById(target).querySelector('h2').focus({preventScroll: true});
      devices(document.getElementById(target));
    } else if (focus) {
      scrollTo(0, y);
      rows.find(row => id(row) === last)?.focus({preventScroll: true});
    }
  };
  const named = () => rows.some(row => '#' + id(row) === location.hash) ? location.hash.slice(1) : '';
  // Wide screens have somebody open as long as the list shows anybody; the first visit opens the first person in it.
  const fallback = () => narrow.matches ? '' : id(rows.find(row => id(row) === last && !row.hidden) || rows.find(row => !row.hidden) || {dataset: {person: ''}});
  // The person on the right is always one of those in the list: narrowed past them, it is the first who is left, or nobody.
  nav.addEventListener('narrowed', () => {
    const open = rows.find(row => row.hasAttribute('aria-current'));
    if (narrow.matches || open && !open.hidden) return mark();
    const next = fallback();
    if (next) history.replaceState(history.state, '', '#' + next);
    show(next);
  });
  people.addEventListener('click', event => {
    const row = event.target.closest('.mrow'), back = event.target.closest('.people-back');
    if (!row && !back || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    if (row) {
      if (!named()) y = scrollY;
      history[narrow.matches && !named() ? 'pushState' : 'replaceState']({list: true}, '', '#' + id(row));
      show(id(row), narrow.matches || !event.detail);
    } else if (history.state?.list) history.back();
    else { history.replaceState(null, '', location.pathname); show('', true); }
  });
  addEventListener('popstate', () => show(named() || fallback(), true));
  narrow.addEventListener('change', () => show(named() || fallback()));
  // An action answers with this page again, without the person in the address: put it back.
  people.addEventListener('submit', () => sessionStorage.setItem('people-back', '1'));
  if (!named() && sessionStorage.getItem('people-back') && rows.some(row => id(row) === last)) history.replaceState(null, '', '#' + last);
  sessionStorage.removeItem('people-back');
  people.dataset.live = '';
  show(named() || fallback());
}
