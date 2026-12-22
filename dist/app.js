// Home: greeting, pass and doors from /api/me. Static links stay usable if it fails.
(() => {
  const $ = selector => document.querySelector(selector);
  const {me, META, canEnter, link, ident} = window.J4;
  const grid = $('#door-grid'), more = $('#door-more'), pass = $('#pass'), front = $('#pass-front'), back = $('#pass-back');
  const hour = new Date().getHours();
  $('#greeting').textContent = (hour >= 5 && hour < 11 ? '早上好' : hour >= 11 && hour < 13 ? '中午好' : hour >= 13 && hour < 18 ? '下午好' : '晚上好') + '，';

  // The hall is drawn from one eye point, so each opening needs to know how far it stands from the middle.
  const hall = $('#hall'), figure = $('#figure'), still = matchMedia('(prefers-reduced-motion: reduce)');
  let at = null;
  function lay() {
    const middle = hall.getBoundingClientRect().left + hall.clientWidth / 2;
    for (const card of grid.children) card.style.setProperty('--V', (middle - card.getBoundingClientRect().left).toFixed(1) + 'px');
    stand(at);
  }
  // The entry someone is looking at is brighter; the others step back. The figure only stands there, for scale.
  function look(card) {
    at = card && card.isConnected ? card : null;
    hall.classList.toggle('looking', !!at);
    for (const item of grid.children) item.classList.toggle('at', item === at);
  }
  function stand() {
    const cards = [...grid.children], box = figure.offsetParent;
    if (!box || !cards.length) return;
    const rect = node => node.getBoundingClientRect(), i = Math.max(0, Math.ceil(cards.length / 2) - 1), next = cards[i + 1];
    const x = next && rect(next).top === rect(cards[i]).top ? (rect(cards[i]).right + rect(next).left) / 2 : rect(cards[i]).right + 48;
    figure.style.setProperty('--fx', (x - rect(box).left - 13).toFixed(1) + 'px');
  }
  grid.addEventListener('pointerover', event => { if (event.pointerType === 'mouse') look(event.target.closest('.door')); });
  grid.addEventListener('pointerleave', () => look(grid.querySelector('.door:focus-visible')));
  grid.addEventListener('focusin', event => look(event.target.closest('.door')));
  grid.addEventListener('focusout', () => look(null));
  // Going in: the link navigates at once; the hall leans towards that opening for as long as the browser needs.
  grid.addEventListener('click', event => {
    const card = event.target.closest('.door');
    if (!card || card.classList.contains('off') || event.defaultPrevented || still.matches || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const from = hall.getBoundingClientRect(), to = card.querySelector('.cut').getBoundingClientRect();
    hall.style.transformOrigin = `${to.left + to.width / 2 - from.left}px ${to.top + to.height * .62 - from.top}px`;
    card.classList.add('entering');
    hall.classList.add('going');
  });
  addEventListener('pageshow', event => {
    if (!event.persisted) return;
    hall.classList.remove('going');
    grid.querySelectorAll('.entering').forEach(card => card.classList.remove('entering'));
  });
  addEventListener('resize', lay);
  // The lights come on once per visit, not every time someone comes back to the hall.
  try {
    if (!sessionStorage.getItem('hall-lit')) { hall.classList.add('lighting'); sessionStorage.setItem('hall-lit', '1'); }
  } catch {}
  lay();

  function flip(on) {
    pass.classList.toggle('flipped', on);
    front.inert = on;
    back.inert = !on;
  }
  document.querySelectorAll('[data-flip]').forEach(button => button.addEventListener('click', () => {
    const on = !pass.classList.contains('flipped');
    flip(on);
    (on ? back : front).querySelector('[data-flip]').focus({preventScroll: true});
  }));

  function preview() {
    const form = $('#realname form'), value = key => form.querySelector(`[data-rn="${key}"]`).value.trim();
    let cohort = value('cohort');
    if (/^20\d\d$/.test(cohort)) cohort = cohort.slice(2);
    $('[data-rn-preview]').textContent = value('name') || '你填写的姓名';
    $('[data-rn-registry]').textContent = cohort && value('advisor') ? ` · 登记为 ${cohort} 届 · 导师 ${value('advisor')}` : '';
  }
  $('#realname form').addEventListener('input', preview);

  // The real-name forms on this page post with fetch: a mistake comes back next to the field and what was typed stays.
  let errorIds = 0;
  function showErrors(form, errors, general) {
    form.querySelectorAll('[aria-invalid]').forEach(input => { input.removeAttribute('aria-invalid'); input.removeAttribute('aria-describedby'); });
    form.querySelectorAll('[data-err-for]').forEach(slot => { slot.hidden = true; slot.textContent = ''; });
    let first = null;
    for (const [name, text] of Object.entries(errors)) {
      const input = form.querySelector(`[name="${CSS.escape(name)}"]`);
      if (!input) continue;
      const slot = form.querySelector(`[data-err-for="${CSS.escape(name)}"]`) || form.querySelector('[data-err-for="*"]');
      slot.id = slot.id || `rn-err-${++errorIds}`;
      slot.textContent = slot.textContent ? `${slot.textContent} ${text}` : text;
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
  document.querySelectorAll('form[action="/account/profile"]').forEach(form => form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('[type=submit]');
    showErrors(form, {});
    button.disabled = true;
    try {
      const response = await fetch(form.action, {method: 'POST', body: new FormData(form), credentials: 'same-origin',
                                                  headers: {Accept: 'application/json'}});
      const data = await response.json().catch(() => ({}));
      if (response.ok && data.next) return location.assign(data.next);
      if (data.errors) return showErrors(form, data.errors);
      // Refused before anything ran (an old page) versus an answer that never came (the write may have happened).
      showErrors(form, {}, response.status === 403 ? '页面已过期，实名没有保存。请刷新页面后再试。'
        : data.error || '实名是否已保存暂时无法确认。请刷新页面核对，再决定是否提交。');
    } catch {
      showErrors(form, {}, '网络没有连上，实名是否已保存暂时无法确认。请刷新页面核对，再决定是否提交。');
    } finally {
      button.disabled = false;
    }
  }));

  async function tailMeta(meta) {
    try {
      const response = await fetch('/api/network/summary', {credentials: 'same-origin', cache: 'no-store'});
      if (!response.ok) return;
      const {online, total} = await response.json();
      if (!Number.isInteger(online) || !Number.isInteger(total)) return;
      meta.textContent = `${online} / ${total} 台在线`;
    } catch {}
  }

  // Why an entry can't be entered yet: one mark per state (the same marks as the account page), then the words.
  function stateLine(meta, state, text) {
    const mark = document.createElement('span');
    mark.className = 'state-mark';
    mark.dataset.state = state;
    mark.setAttribute('aria-hidden', 'true');
    meta.replaceChildren(mark, text);
  }

  function door(app) {
    const card = $('#door-generic').content.firstElementChild.cloneNode(true);
    card.dataset.appId = app.id;
    card.querySelector('.name').textContent = META[app.id]?.title || app.name;
    card.querySelector('.sub').textContent = META[app.id]?.sub || app.description || '';
    try { card.querySelector('.meta').textContent = new URL(app.url).host; } catch {}
    return card;
  }

  function render(data) {
    const user = data.user;
    if (!user) return failed('登录已失效，请重新登录。', true);
    // 没有权限的入口（被关闭、或影音和网络还没开通）不在首页出现，只在账号页说明。所有者的决定。
    const apps = data.apps.filter(app => canEnter(app, user) || !['denied', 'not_granted'].includes(app.access.state));
    const waiting = apps.filter(app => !canEnter(app, user));
    const name = user.name || user.username;
    document.querySelectorAll('input[name=csrf]').forEach(field => { field.value = data.csrf; });

    $('#who').textContent = name + '。';
    $('#who').classList.toggle('long', [...name].reduce((n, char) => n + (char.charCodeAt(0) > 255 ? 2 : 1), 0) > 14);
    $('#status-text').textContent = '';

    $('#pass-name').textContent = name;
    $('#pass-handle').textContent = `@${user.username} · ${user.role_label}`;
    // Nothing is said while everything is in order.
    $('#doors-sum').textContent = !user.realname ? '请先补全实名信息。' : waiting.length > 2 ? `${waiting.length} 个入口暂时进不去，原因写在各自的门下。` : waiting.map(app => `${META[app.id]?.title || app.name}：${app.access.label}`).join('；');
    ident($('#ident'), user.username);
    const rn = user.realname || {}, dialog = $('#realname');
    document.querySelectorAll('[data-rn]').forEach(input => { input.value = rn[input.dataset.rn] || ''; });
    preview();
    if (!user.realname && !dialog.open) {
      // 没实名不能进门：对话框关不掉，填完提交后整页刷新。
      dialog.addEventListener('cancel', event => event.preventDefault());
      dialog.showModal();
    }
    document.querySelectorAll('[data-flip]').forEach(button => { button.disabled = false; });

    $('#account-link').hidden = true;
    const menu = $('#account-menu'), network = data.apps.find(app => app.id === 'network'), devices = $('#menu-devices');
    ident($('#menu-ident'), user.username);
    menu.querySelector('summary').setAttribute('aria-label', '账号菜单：' + name);
    $('#menu-who').textContent = $('#menu-name').textContent = name;
    $('#menu-role').textContent = `@${user.username} · ${user.role_label}`;
    // 「我的设备」 is always one's own devices; managing everyone's is its own item.
    if (network?.access.allowed) { devices.href = '/network'; devices.querySelector('span').textContent = 'Tail 设备接入'; }
    $('#menu-admin').hidden = !user.manager && !user.network_manager;
    if (!user.manager) $('#menu-manage').href = '/manage/network/members';
    $('#menu-network').hidden = !user.network_manager;
    $('#menu-site').hidden = !user.manager;
    const logout = menu.querySelector('form[action="/auth/logout"] button');
    logout.firstChild.nodeValue = data.logout_together ? '退出这一次登录' : '退出本站';
    logout.querySelector('span').textContent = data.logout_together
      ? '主站、STARGATE 和 Mission 会一起退出。其他设备、命令行和正在跑的任务不受影响。'
      : '只退出主站，其他网站已有的登录不受影响。';
    menu.hidden = false;
    // A one-time confirmation the portal left for this page (real name saved here).
    if (data.notice) {
      $('#left-notice').textContent = data.notice;
      $('#left-notice').hidden = false;
    }
    leftNotice(data.apps);

    // The four sites that have their own opening stand in the hall; anything else is a small door on the floor.
    const ids = new Set(apps.map(app => app.id));
    more.replaceChildren();
    for (const card of [...grid.children]) if (!ids.has(card.dataset.appId)) card.remove();
    for (const app of apps) {
      const known = grid.querySelector(`[data-app-id="${CSS.escape(app.id)}"]`), card = known || door(app);
      const meta = card.querySelector('.meta'), enter = card.querySelector('.enter'), ok = canEnter(app, user);
      (known ? grid : more).append(card);
      card.href = link(app, user);
      card.classList.toggle('off', !ok);
      card.dataset.state = ok ? 'open' : app.access.state;
      if (app.access.state === 'needs_profile') {
        stateLine(meta, 'needs_profile', '实名后开放');
        enter.textContent = '去填写';
        card.onclick = event => { event.preventDefault(); $('#realname').showModal(); };
      } else if (!ok) {
        stateLine(meta, app.access.state, app.access.label || '未开通');
        enter.textContent = '查看原因';
      } else if (app.access.state === 'legacy') {
        meta.textContent = app.access.label;
      } else if (app.id === 'network') {
        enter.textContent = app.access.allowed ? '我的设备' : '管理设备';
        tailMeta(meta);
      }
      if (app.id === 'media' && ok) { card.target = '_blank'; card.rel = 'noopener'; }
    }
    hall.dataset.lead = grid.firstElementChild?.dataset.appId === 'amax' ? 'tall' : 'plain';
    more.hidden = !more.children.length;
    lay();
  }

  // Back from another site's own sign-out page: say once which site was signed out. Only these ids count, and the
  // name comes from our own list, so nothing from the address is ever shown.
  const LEFT = ['amax', 'mission'];
  function leftNotice(apps) {
    const params = new URLSearchParams(location.search), id = params.get('left');
    if (id === null) return;
    params.delete('left');
    const rest = params.toString();
    history.replaceState(history.state, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
    const app = LEFT.includes(id) && apps.find(item => item.id === id), name = app && (META[id]?.title || app.name);
    if (!name) return;
    const note = $('#left-notice');
    note.textContent = `已退出 ${name} · 其他网站仍保持登录`;
    note.hidden = false;
  }

  // Signed out while the page was open: the entry cards go, the header offers 登录. Identity unknown (the directory
  // did not answer) is not a sign-out: the links stay usable and the header says so, with a retry, but no door
  // is drawn lit: nobody can say yet who may go in.
  function failed(text, login) {
    const status = $('#status'), again = document.createElement('a');
    status.classList.add('is-error');
    $('#status-text').textContent = text;
    again.href = login ? '/auth/login' : '/';
    again.textContent = login ? '重新登录' : '重试';
    $('#status-text').append(' ', again);
    $('#who').textContent = '欢迎回来。';
    $('#doors-sum').textContent = '';
    $('#pass-stage').hidden = true;
    if (login) {
      $('#doors').hidden = true;
      more.hidden = true;
      Object.assign($('#account-link'), {href: '/auth/login', textContent: '登录'});
    } else {
      $('#account-link').hidden = true;
      $('#top-unknown').hidden = false;
      for (const card of grid.children) { card.classList.add('off'); card.dataset.state = 'unavailable'; }
    }
  }

  me().then(render, () => failed('身份暂时无法确认，入口仍可直接进入。'));
})();
