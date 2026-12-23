// Shared shell: /api/me, identicons, the ⌘K palette, the account menu and confirmations.
(() => {
  const mac = /mac|iphone|ipad/i.test(navigator.userAgentData?.platform || navigator.platform || '');
  if (!mac) document.querySelectorAll('[data-hotkey]').forEach(node => { node.textContent = 'Ctrl K'; });

  // The building tells the time: which light is on the wall, and where the patch of sun has got to.
  const root = document.documentElement;
  const light = () => {
    const now = new Date(), h = now.getHours() + now.getMinutes() / 60, time = h >= 5 && h < 9 ? 'dawn' : h >= 9 && h < 16 ? 'day' : h >= 16 && h < 19 ? 'dusk' : 'night';
    const p = time === 'night' ? .42 : (h - 5) / 14;
    root.dataset.time = time;
    root.style.setProperty('--sx', (p * 74 - 10).toFixed(2) + 'vw');
    root.style.setProperty('--sk', (p * 72 - 38).toFixed(2) + 'deg');
    const theme = document.querySelector('meta[name=theme-color]');
    if (theme && !theme.hasAttribute('data-fixed')) theme.content = getComputedStyle(root).getPropertyValue('--wall-hi').trim();
  };
  light();
  setInterval(() => { if (!document.hidden) light(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) light(); });

  let pending;
  const me = () => pending ||= fetch('/api/me', {credentials: 'same-origin', cache: 'no-store'})
    .then(response => { if (!response.ok) throw new Error('unavailable'); return response.json(); });
  const META = {
    amax: {title: 'STARGATE', sub: '算力与任务', also: 'gpu 服务器'},
    mission: {title: 'Mission', sub: '团队协作', also: 'yui 結 任务'},
    network: {title: 'Tail', sub: '设备接入', also: '网络 虚拟局域网'},
    media: {title: 'Emby', sub: '影音', also: '电影 剧集'},
  };
  // 网络管理员管理全部设备，不需要自己开通虚拟局域网也能进。
  const canEnter = (app, user) => app.access.allowed || app.access.state === 'legacy' || (app.id === 'network' && !!user?.network_manager);
  const link = (app, user) => {
    if (!canEnter(app, user)) return '/account#' + encodeURIComponent(app.id);
    // Tail means one's own devices; everyone's devices are a separate item for network managers.
    if (app.id === 'network') return app.access.allowed ? '/network' : '/manage/network';
    return /^https?:\/\//i.test(app.url) ? app.url : '/account#' + encodeURIComponent(app.id);
  };

  const ident = (node, seed) => {
    let h = 2166136261;
    for (let i = 0; i < seed.length; i++) { h ^= seed.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    node.textContent = '';
    for (let r = 0; r < 7; r++) for (let c = 0; c < 7; c++) {
      const cell = document.createElement('span'), m = c < 4 ? c : 6 - c;
      cell.className = (h >>> ((r * 4 + m) % 31)) & 1 ? 'cell on' : 'cell';
      node.append(cell);
    }
  };
  document.querySelectorAll('[data-ident]').forEach(node => ident(node, node.dataset.ident));

  // ⌘K palette. The platforms are shown by their landscape, everything else by a line drawing.
  const VIEW = {amax: 'orbit', mission: 'ridge', network: 'sea'};
  const SVG = {
    media: '<svg width="16" height="16" viewBox="0 0 16 16"><rect x="1.5" y="3" width="13" height="10" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="m6.7 5.9 3.6 2.1-3.6 2.1z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>',
    lock: '<svg width="14" height="14" viewBox="0 0 14 14"><rect x="3" y="6" width="8" height="6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5 6V4.5a2 2 0 0 1 4 0V6" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>',
    people: '<svg width="14" height="14" viewBox="0 0 14 14"><circle cx="7" cy="5" r="2.3" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M2.5 12c.6-2.2 2.4-3.4 4.5-3.4s3.9 1.2 4.5 3.4" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>',
    pass: '<svg width="14" height="14" viewBox="0 0 14 14"><rect x="1.5" y="3" width="11" height="8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M4 6h3M4 8.5h5" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>',
  };
  let dialog, input, list, empty, items, options = [], active = 0, opener;

  async function source() {
    let data = null;
    try { data = await me(); } catch {}
    const user = data?.user, apps = user ? data.apps : [];
    const out = apps.filter(app => canEnter(app, user)).map(app => ({
      group: '入口', label: META[app.id]?.title || app.name, desc: META[app.id]?.sub || app.description || '',
      href: link(app, user), icon: META[app.id] ? app.id : 'letter', letter: Array.from(app.name || '?')[0].toUpperCase(), keys: [app.id, app.name, META[app.id]?.also].join(' ')}));
    out.push({group: '操作', label: '修改密码', hint: '身份服务', href: '/account/password?next=' + encodeURIComponent(location.pathname), icon: 'lock', keys: 'password'});
    if (apps.some(app => app.id === 'network' && canEnter(app, user)))
      out.push({group: '操作', label: '给新设备生成接入码', hint: 'Tail', href: user.network_manager ? '/manage/network/new' : '/network/new', icon: 'network', keys: 'tail network device key'});
    if (user?.manager) out.push({group: '操作', label: '成员管理', hint: '站务管理', href: '/manage', icon: 'people', keys: 'manage members admin'});
    out.push({group: '操作', label: '账号与安全', hint: '资料、密码和我的服务', href: '/account', icon: 'pass', keys: 'account profile 个人中心'});
    return out;
  }

  function match(item, q) {
    const label = item.label.toLowerCase(), at = label.indexOf(q);
    if (at >= 0) return {score: at ? 3 : 4, hits: new Set(Array.from({length: q.length}, (_, i) => at + i))};
    const hits = new Set();
    let i = 0;
    for (let j = 0; j < label.length && i < q.length; j++) if (label[j] === q[i]) { hits.add(j); i++; }
    if (i === q.length) return {score: 2, hits};
    return (item.desc + ' ' + (item.hint || '') + ' ' + item.keys).toLowerCase().includes(q) ? {score: 1, hits: new Set()} : null;
  }

  function icon(item) {
    const node = document.createElement('span');
    node.className = 'ico ico-' + item.icon;
    node.setAttribute('aria-hidden', 'true');
    if (SVG[item.icon]) node.innerHTML = SVG[item.icon];
    else if (VIEW[item.icon]) node.append(Object.assign(document.createElement('img'), {src: `/places/${VIEW[item.icon]}.webp`, alt: '', decoding: 'async'}));
    else node.textContent = item.letter;
    return node;
  }

  function render() {
    const q = input.value.trim().toLowerCase();
    list.textContent = '';
    if (!items) { empty.textContent = '正在读取…'; empty.hidden = false; options = []; return; }
    let n = 0;
    for (const group of ['入口', '操作']) {
      const rows = items.filter(item => item.group === group)
        .map(item => ({item, m: q ? match(item, q) : {score: 0, hits: new Set()}}))
        .filter(row => row.m).sort((a, b) => b.m.score - a.m.score);
      if (!rows.length) continue;
      const box = document.createElement('div'), head = document.createElement('div');
      box.setAttribute('role', 'group');
      box.setAttribute('aria-labelledby', head.id = 'pal-g' + n);
      head.className = 'pal-group';
      head.textContent = group;
      box.append(head);
      for (const {item, m} of rows) {
        const option = document.createElement('a'), text = document.createElement('span');
        Object.assign(option, {className: 'pal-opt', href: item.href, id: 'pal-o' + n, tabIndex: -1});
        option.setAttribute('role', 'option');
        option.dataset.index = n++;
        text.className = 't';
        Array.from(item.label).forEach((char, i) => {
          if (m.hits.has(i)) { const b = document.createElement('b'); b.textContent = char; text.append(b); }
          else text.append(char);
        });
        if (item.desc) { const desc = document.createElement('i'); desc.textContent = ' · ' + item.desc; text.append(desc); }
        option.append(icon(item), text);
        if (item.hint) { const hint = document.createElement('span'); hint.className = 'h'; hint.textContent = item.hint; option.append(hint); }
        const key = document.createElement('kbd');
        key.className = 'k';
        key.textContent = '↵';
        option.append(key);
        box.append(option);
      }
      list.append(box);
    }
    options = [...list.querySelectorAll('[role=option]')];
    empty.textContent = '没有匹配的入口或操作。';
    empty.hidden = options.length > 0;
    select(0);
  }

  function select(index) {
    if (!options.length) { input.removeAttribute('aria-activedescendant'); return; }
    active = (index + options.length) % options.length;
    options.forEach((option, i) => option.setAttribute('aria-selected', i === active));
    input.setAttribute('aria-activedescendant', options[active].id);
    options[active].scrollIntoView({block: 'nearest'});
  }

  function build() {
    dialog = document.createElement('dialog');
    dialog.className = 'palette';
    dialog.setAttribute('aria-label', '快捷面板');
    dialog.innerHTML = '<div class="pal-search"><svg width="18" height="18" viewBox="0 0 14 14" aria-hidden="true"><circle cx="6" cy="6" r="4.2" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="m9.2 9.2 3 3" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>'
      + '<label class="sr-only" for="pal-q">搜索服务或操作</label><input id="pal-q" type="text" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list" autocomplete="off" spellcheck="false" enterkeyhint="go" placeholder="去哪里？"><kbd>esc</kbd></div>'
      + '<div class="pal-list" id="pal-list" role="listbox" aria-label="结果"></div><p class="pal-empty" role="status" hidden></p>'
      + '<div class="pal-foot" aria-hidden="true"><span>↑↓ 选择</span><span>↵ 打开</span><span>esc 关闭</span></div>';
    document.body.append(dialog);
    input = dialog.querySelector('input');
    list = dialog.querySelector('.pal-list');
    empty = dialog.querySelector('.pal-empty');
    input.addEventListener('input', render);
    input.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); select(active + (event.key === 'ArrowDown' ? 1 : -1)); }
      else if (event.key === 'Enter' && !event.isComposing && options[active]) { event.preventDefault(); location.assign(options[active].href); }
    });
    list.addEventListener('mousemove', event => {
      const option = event.target.closest('[role=option]');
      if (option && +option.dataset.index !== active) select(+option.dataset.index);
    });
    dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener('close', () => { if (opener?.isConnected) opener.focus(); });
  }

  function open() {
    if (!dialog) build();
    if (dialog.open) return;
    opener = document.activeElement;
    input.value = '';
    render();
    dialog.showModal();
    input.focus();
    if (!items) source().then(result => { items = result; if (dialog.open) render(); });
  }

  document.querySelectorAll('[data-palette]').forEach(button => button.addEventListener('click', open));
  document.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      dialog?.open ? dialog.close() : open();
    } else if (event.key === 'Escape') {
      document.querySelectorAll('details[data-menu][open]').forEach(menu => { menu.open = false; menu.querySelector('summary').focus(); });
    }
  });

  // The panel behind the avatar. Its pictures load once the page itself is there, so they are ready when it opens.
  const panel = document.querySelector('[data-pass-menu]');
  if (panel) {
    const ready = () => panel.querySelectorAll('img').forEach(image => { image.loading = 'eager'; });
    if (document.readyState === 'complete') ready(); else addEventListener('load', ready);
    const summary = panel.querySelector('summary'), shut = () => { panel.open = false; summary.focus(); };
    panel.querySelectorAll('.place').forEach(link => link.addEventListener('click', event => {
      if (!link.hasAttribute('aria-current')) return walkInto(event, link);
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      shut();
    }));
    // Arrow keys go through everything in the panel; between the windows they follow what is seen.
    panel.addEventListener('keydown', event => {
      if (!/^Arrow|^Home$|^End$/.test(event.key) || event.metaKey || event.ctrlKey || event.altKey) return;
      const stops = [...panel.querySelectorAll('.menu-panel :is(a,button)')], at = stops.indexOf(document.activeElement);
      const sideways = event.key === 'ArrowLeft' || event.key === 'ArrowRight', box = stops[at]?.getBoundingClientRect();
      let to;
      if (at < 0) {      // from the avatar: open, and go in as soon as what is inside can take the focus
        if (event.key !== 'ArrowDown') return;
        event.preventDefault();
        if (panel.open) return stops[0].focus();
        panel.open = true;
        return requestAnimationFrame(() => requestAnimationFrame(() => { if (panel.open) stops[0].focus(); }));
      }
      if (event.key === 'Home' || event.key === 'End') to = stops.at(event.key === 'Home' ? 0 : -1);
      else {
        const ahead = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1, row = stop => stop.getBoundingClientRect().top;
        if (sideways) { to = stops[at + ahead]; if (!to || Math.abs(row(to) - box.top) > 1) return event.preventDefault(); }
        else {
          const rows = stops.filter(stop => (row(stop) - box.top) * ahead > 1), next = rows.length && row(rows.at(ahead > 0 ? 0 : -1));
          to = rows.filter(stop => Math.abs(row(stop) - next) <= 1).sort((a, b) => Math.abs(a.getBoundingClientRect().left - box.left) - Math.abs(b.getBoundingClientRect().left - box.left))[0] || (ahead < 0 && summary);
        }
      }
      event.preventDefault();
      to?.focus();
    });
  }
  // Going to another site walks into its picture, as on the home page. A slow answer says so after a moment; a press or Esc stays here.
  function walkInto(event, link) {
    const picture = link.querySelector('img');
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || link.hasAttribute('data-shut')
        || matchMedia('(prefers-reduced-motion: reduce)').matches || !picture.naturalWidth) return;
    event.preventDefault();
    const from = picture.getBoundingClientRect(), walk = document.createElement('div'), says = document.createElement('p');
    walk.className = 'walk';
    says.setAttribute('role', 'status');
    says.append(`正在打开 ${link.querySelector('b').textContent}…`, Object.assign(document.createElement('small'), {textContent: '点一下就留在这里'}));
    walk.append(picture.cloneNode(), says);
    document.body.append(walk);
    const x = from.left + from.width / 2 - innerWidth / 2, y = from.top + from.height / 2 - innerHeight / 2;
    walk.animate([{opacity: 0, transform: `translate(${x}px,${y}px) scale(${Math.max(from.width / innerWidth, from.height / innerHeight)})`}, {opacity: 1, offset: .1}, {opacity: 1, transform: 'none'}],
      {duration: 560, easing: 'cubic-bezier(.3,.3,.15,1)', fill: 'forwards'});
    const go = setTimeout(() => location.assign(link.href), 380);
    const stay = event => {
      if (event.type === 'keydown' && event.key !== 'Escape') return;
      clearTimeout(go);
      window.stop();
      walk.remove();
      removeEventListener('keydown', stay);
    };
    walk.addEventListener('click', stay);
    addEventListener('keydown', stay);
  }
  addEventListener('pageshow', () => document.querySelectorAll('.walk').forEach(walk => walk.remove()));

  // The two menus in the header: one open at a time; a click or the focus going elsewhere closes them.
  const leave = target => document.querySelectorAll('details[data-menu][open]').forEach(menu => { if (!menu.contains(target)) menu.open = false; });
  document.addEventListener('click', event => leave(event.target));
  document.addEventListener('focusin', event => leave(event.target));

  // Site switcher: the same decision as the home page says where a row leads. Not known yet: the row keeps its link to
  // the entry's own status on the account page.
  document.querySelectorAll('.sites-menu').forEach(menu => menu.addEventListener('toggle', async () => {
    if (!menu.open || menu.dataset.ready) return;
    let data = null;
    try { data = await me(); } catch {}
    if (!data?.user) return;
    menu.dataset.ready = '1';
    for (const row of menu.querySelectorAll('[data-site]')) {
      const app = data.apps.find(item => item.id === row.dataset.site), state = row.querySelector('.s-state');
      if (row.hasAttribute('aria-current')) { row.addEventListener('click', event => { event.preventDefault(); menu.open = false; menu.querySelector('summary').focus(); }); continue; }
      if (!app) continue;
      const ok = canEnter(app, data.user);
      row.classList.toggle('shut', !ok);
      row.href = link(app, data.user);
      state.textContent = ok ? '' : '查看原因';
      if (ok && app.id === 'media') { row.target = '_blank'; row.rel = 'noopener'; state.textContent = '新标签页'; }
    }
  }));

  // Confirmations: one dialog for the portal and Tail, the same single question as before. data-confirm on the
  // button or form is the question; data-body (else the text after the first ？) says what happens; the confirm
  // button names the action (data-ok, else the button's own words); data-tone="primary" for non-destructive ones.
  // A completed press-and-hold counts as the confirmation.
  let ask, asked;
  const passed = new WeakSet();
  const words = button => [...(button?.childNodes || [])].find(node => node.nodeType === 3 && node.textContent.trim())?.textContent.trim();
  const buildAsk = () => {
    ask = document.createElement('dialog');
    ask.className = 'confirm';
    ask.setAttribute('role', 'alertdialog');
    ask.setAttribute('aria-labelledby', 'confirm-title');
    ask.setAttribute('aria-describedby', 'confirm-body');
    ask.innerHTML = '<form method="dialog"><h2 id="confirm-title"></h2><p id="confirm-body"></p>'
      + '<div class="confirm-actions"><button class="confirm-no" value="cancel">取消</button><button class="confirm-ok" value="ok"></button></div></form>';
    document.body.append(ask);
    ask.addEventListener('click', event => { if (event.target === ask) ask.close(); });
    ask.addEventListener('close', () => {
      const {form, button, origin} = asked;
      asked = null;
      if (ask.returnValue !== 'ok') { if (origin?.isConnected) origin.focus(); return; }
      passed.add(form);
      button && button.form === form ? form.requestSubmit(button) : form.requestSubmit();
    });
  };
  document.addEventListener('submit', event => {
    const form = event.target, button = event.submitter;
    const source = button?.dataset.confirm ? button : form.dataset?.confirm ? form : null;
    if (!source || button?.dataset.held) return;
    if (passed.delete(form)) return;
    event.preventDefault();
    if (!ask) buildAsk();
    if (ask.open) return;
    const text = source.dataset.confirm, cut = text.indexOf('？') + 1;
    const split = !source.dataset.body && cut > 0 && cut < text.length;
    const menu = form.closest('details');
    asked = {form, button, origin: menu ? menu.querySelector('summary') : button};
    if (menu) menu.open = false;
    ask.querySelector('h2').textContent = split ? text.slice(0, cut) : text;
    const body = ask.querySelector('p');
    body.textContent = source.dataset.body || (split ? text.slice(cut) : '');
    body.hidden = !body.textContent;
    const ok = ask.querySelector('.confirm-ok');
    ok.textContent = source.dataset.ok || words(button) || '确定';
    ok.dataset.tone = source.dataset.tone || 'danger';
    ask.returnValue = '';
    ask.showModal();
    ask.querySelector('.confirm-no').focus();
  });

  window.J4 = {me, META, canEnter, link, ident};
})();
