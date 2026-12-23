// Home: which landscape is being looked at, the walk into it, and the real-name form. Every link works without this file.
(() => {
  const home = document.getElementById('home'), lands = document.getElementById('lands'), sky = document.getElementById('dawn');
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const WALK = 380;   // how long the walk is shown before the browser is sent on; it goes on until the next page is there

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
  lands.addEventListener('focusout', event => { if (!home.classList.contains('going') && !lands.contains(event.relatedTarget)) look(null); });
  // The arrival has its own, slower timing; from then on the layers answer quickly.
  document.addEventListener('ready', () => setTimeout(() => home.classList.add('arrived'), 2300));

  // The whole window is a way in, so the press that puts the open account panel away must not also go somewhere.
  let leaving, dismissing = false;
  addEventListener('pointerdown', () => { dismissing = !!document.querySelector('details[data-menu][open]'); }, true);
  lands.addEventListener('click', event => {
    const link = land(event.target);
    if (dismissing && event.detail) { dismissing = false; return event.preventDefault(); }
    if (!link || link.dataset.state || event.defaultPrevented || still.matches || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (leaving) return;
    look(link);
    home.classList.add('going');
    leaving = setTimeout(() => location.assign(link.href), sky.classList.contains('ready') ? WALK : 0);
  });
  // Back through the browser's own memory: the page is as it was left, so put it back as it was before the walk.
  addEventListener('pageshow', event => {
    if (!event.persisted) return;
    clearTimeout(leaving);
    leaving = 0;
    home.classList.remove('going');
    look(focused());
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
