// Home: greeting, pass and doors from /api/me. Static links stay usable if it fails.
(() => {
  const $ = selector => document.querySelector(selector);
  const {me, META, canEnter, link, ident} = window.J4;
  const grid = $('#door-grid'), pass = $('#pass'), front = $('#pass-front'), back = $('#pass-back');
  const hour = new Date().getHours();
  $('#greeting').textContent = (hour >= 5 && hour < 11 ? '早上好' : hour >= 11 && hour < 13 ? '中午好' : hour >= 13 && hour < 18 ? '下午好' : '晚上好') + '，';

  // No hover on touch screens: open each door once as it crosses the middle of the screen.
  const io = matchMedia('(hover: none)').matches && 'IntersectionObserver' in window && new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) {
      io.unobserve(entry.target);
      entry.target.classList.add('hot');
      setTimeout(() => entry.target.classList.remove('hot'), 1800);
    }
  }, {rootMargin: '-50% 0px -50% 0px'});
  const watch = card => io && io.observe(card);
  grid.querySelectorAll('.door').forEach(watch);

  function flip(on) {
    // 翻转期间藏起扫光：它单独合成，不跟随卡面隐藏背面，会透出镜像。
    pass.classList.add('turning');
    clearTimeout(flip.timer);
    flip.timer = setTimeout(() => pass.classList.remove('turning'), 950);
    pass.classList.toggle('flipped', on);
    front.inert = on;
    back.inert = !on;
    $('#flip').textContent = on ? '翻回正面' : '翻面 · 账号设置';
  }
  document.querySelectorAll('[data-flip]').forEach(button => button.addEventListener('click', () => {
    const on = !pass.classList.contains('flipped');
    flip(on);
    const target = pass.contains(button) ? (on ? back : front).querySelector('[data-flip]') : on && back.querySelector('[data-rn]');
    if (target) target.focus({preventScroll: true});
  }));

  function preview() {
    const form = $('#realname form'), value = key => form.querySelector(`[data-rn="${key}"]`).value.trim();
    let cohort = value('cohort');
    if (/^20\d\d$/.test(cohort)) cohort = cohort.slice(2);
    $('[data-rn-preview]').textContent = value('name') || '姓名';
    $('[data-rn-registry]').textContent = ` · 登记为 ${cohort || '届'} 届 · 导师 ${value('advisor') || '导师'}`;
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
      const dot = document.createElement('i');
      if (!online) dot.className = 'idle';
      meta.replaceChildren(dot, `${online} / ${total} 台在线`);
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
    card.querySelector('.mark').textContent = Array.from(app.name || '?')[0].toUpperCase();
    card.querySelector('.name').textContent = app.name;
    card.querySelector('.sub').textContent = app.description || '';
    try { card.querySelector('.meta').textContent = new URL(app.url).host; } catch {}
    watch(card);
    return card;
  }

  function render(data) {
    const user = data.user;
    if (!user) return failed('登录已失效，请重新登录。', true);
    // 没有权限的入口（被拦下、或影音和网络还没开通）不在首页出现。
    const apps = data.apps.filter(app => canEnter(app, user) || !['denied', 'not_granted'].includes(app.access.state));
    const open = apps.filter(app => canEnter(app, user)).length;
    const name = user.name || user.username;
    document.querySelectorAll('input[name=csrf]').forEach(field => { field.value = data.csrf; });

    $('#who').textContent = name + '。';
    $('#status-text').textContent = `通行证有效 · ${open} 个入口已开放`;
    $('#app-num').textContent = (apps.length <= 10 ? '零一二三四五六七八九十'[apps.length] : apps.length) + '个';

    $('#pass-name').textContent = name;
    $('#pass-handle').textContent = `@${user.username} · ${user.role_label}`;
    const count = $('#pass-count'), lines = [`${open} 个入口`, open === apps.length ? '全部开放' : `${apps.length - open} 个未开通`];
    count.replaceChildren(lines[0], document.createElement('br'), lines[1]);
    // Phones hide the pass's count, so the same summary sits above the cards there.
    $('#doors-sum').textContent = open === apps.length ? `${open} 个入口全部可进入` : `${open} 个可进入 · ${apps.length - open} 个暂不能进入`;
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

    $('#manage-link').hidden = !user.manager;
    $('#account-link').hidden = true;
    const menu = $('#account-menu'), network = data.apps.find(app => app.id === 'network');
    ident($('#menu-ident'), user.username);
    menu.querySelector('summary').setAttribute('aria-label', '账号菜单：' + name);
    $('#menu-name').textContent = name;
    $('#menu-role').textContent = `@${user.username} · 门户 · ${user.role_label}`;
    $('#menu-network').hidden = !(network && canEnter(network, user));
    if (network) $('#menu-network').href = link(network, user);
    $('#menu-manage').hidden = !user.manager;
    menu.hidden = false;
    // A one-time confirmation the portal left for this page (real name saved here).
    if (data.notice) {
      $('#left-notice').textContent = data.notice;
      $('#left-notice').hidden = false;
    }
    leftNotice(data.apps);

    const ids = new Set(apps.map(app => app.id));
    for (const card of [...grid.children]) if (!ids.has(card.dataset.appId)) card.remove();
    for (const app of apps) {
      const card = grid.querySelector(`[data-app-id="${CSS.escape(app.id)}"]`) || door(app);
      const meta = card.querySelector('.meta'), enter = card.querySelector('.enter'), ok = canEnter(app, user);
      grid.append(card);
      card.href = link(app, user);
      card.classList.toggle('off', !ok);
      card.dataset.state = ok ? 'open' : app.access.state;
      if (app.access.state === 'needs_profile') {
        stateLine(meta, 'needs_profile', '实名后开放');
        enter.textContent = '去填写';
        card.onclick = event => { event.preventDefault(); $('#realname').showModal(); };
      } else if (!ok) {
        stateLine(meta, app.access.state, app.access.label || '未开通');
        enter.textContent = '查看';
      } else if (app.access.state === 'legacy') {
        meta.textContent = app.access.label;
      } else if (app.id === 'network') {
        enter.textContent = user.network_manager ? '管理设备' : '我的设备';
        tailMeta(meta);
      }
      if (!META[app.id]) card.querySelector('.name').textContent = app.name;
    }
    $('#door-count').textContent = apps.length;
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
  // did not answer) is not a sign-out: the cards stay usable and the header says so, with a retry.
  function failed(text, login) {
    const status = $('#status'), again = document.createElement('a');
    status.classList.add('is-error');
    $('#status-text').textContent = text;
    again.href = login ? '/auth/login' : '/';
    again.textContent = login ? '重新登录' : '重试';
    $('#status-text').append(' ', again);
    $('#who').textContent = '欢迎回来。';
    $('#pass-stage').hidden = true;
    if (login) {
      $('#doors').hidden = true;
      Object.assign($('#account-link'), {href: '/auth/login', textContent: '登录'});
    } else {
      $('#account-link').hidden = true;
      $('#top-unknown').hidden = false;
    }
  }

  me().then(render, () => failed('身份暂时无法确认，入口仍可直接进入。'));
})();
