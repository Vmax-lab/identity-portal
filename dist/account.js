// Account pages: local times, press-and-hold delete, reveal and copy one-time secrets, list search and filters.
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
  button.hidden = !navigator.clipboard;
  button.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(field.value); button.textContent = '已复制'; }
    catch { field.select(); button.textContent = '请手动复制'; }
    setTimeout(() => { button.textContent = idle; }, 1600);
  });
});

// Member list and operation log: a search box and status chips narrow the list. Items carry data-text (lower case)
// and data-flags; nothing is removed, only hidden. The tools stay hidden without JavaScript.
document.querySelectorAll('[data-find]').forEach(tools => {
  const list = document.getElementById(tools.dataset.find), none = document.querySelector(`[data-find-none="${tools.dataset.find}"]`);
  if (!list) return;
  const view = {flag: '', text: ''};
  const apply = () => {
    let shown = 0;
    for (const item of list.querySelectorAll('[data-text]')) {
      const match = (!view.flag || item.dataset.flags.split(' ').includes(view.flag)) && item.dataset.text.includes(view.text);
      item.hidden = !match;
      shown += match;
    }
    if (none) none.hidden = shown > 0;
  };
  const chips = tools.querySelectorAll('[data-flag]');
  chips.forEach(chip => chip.addEventListener('click', () => {
    chips.forEach(other => other.setAttribute('aria-pressed', other === chip));
    view.flag = chip.dataset.flag;
    apply();
  }));
  tools.querySelector('input[type=search]')?.addEventListener('input', event => {
    view.text = event.target.value.trim().toLowerCase();
    apply();
  });
  tools.hidden = false;
});
