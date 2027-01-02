// Optional interaction tests. Run with PYTHON=.venv/bin/python node tests/tail_ui_browser.cjs
// and a local Playwright + Chromium installation. Every request is fulfilled from a synthetic page or dist/.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {chromium} = require('playwright');

const pages = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-B', '-c', `
import json, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, 'tests')
from test_tail_ui import MEMBERS, LAB, device, render
members = MEMBERS + [dict(id='m-c', name=MEMBERS[0]['name'], username='twin')]
nodes = [device(1, '纸飞机', MEMBERS[0]), device(2, '工作站', lab=True),
         device(3, '写字板', lab=True), device(4, '画板'), device(5, '共享屏')]
admin = render(manager=True, nodes=nodes, members=members)
nodes[2] = device(3, '写字板', MEMBERS[1])
fleet = [device(i, f'gpu-node-5090-{i//8}-{i%8}', MEMBERS[0] if i <= 3 else None,
                lab=4 <= i <= 14, state='off' if i in (2,3,5,8) else 'on') for i in range(1,38)]
for days, node in enumerate([n for n in fleet if n['state'] == 'off'], 1): node['lastSeen'] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
shared = [{k: node[k] for k in LAB} for node in fleet[3:14]]
print(json.dumps(dict(admin=admin, updated=render(manager=True, nodes=nodes, members=members),
                      fleet=render(manager=True,nodes=fleet), mixed=render(nodes=fleet[:3],lab_nodes=shared),
                      member=render(nodes=nodes[:1], lab_nodes=[LAB]), key=render(manager=True, new=True))))
`], {cwd: path.join(__dirname, '..')}));

async function check(browser, width) {
  const page = await browser.newPage({viewport: {width, height: 844}, hasTouch: width < 760,
    reducedMotion: width === 390 ? 'reduce' : 'no-preference'});
  const errors = [], posts = [];
  let identity;
  page.on('pageerror', error => errors.push(error.message));
  const root = 'https://portal.example', assets = path.join(__dirname, '../dist');
  const html = body => ({body, contentType: 'text/html', headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:"}});
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== root) return route.abort();
    if (url.pathname === '/api/me') return route.fulfill({json: identity});
    if (url.pathname === '/manage/network/labels') {
      posts.push(new URLSearchParams(request.postData()));
      // A failed POST, an apparently successful but stale response, then the verified result.
      if (posts.length === 1) return route.fulfill({status: 503, body: ''});
      return route.fulfill(html(posts.length === 3 ? pages.updated : pages.admin));
    }
    const name = url.pathname.slice(1);
    if (Object.hasOwn(pages, name)) return route.fulfill(html(pages[name]));
    const file = path.resolve(assets, name);
    return file.startsWith(assets + path.sep) ? route.fulfill({path: file}) : route.abort();
  });
  const get = selector => page.locator(selector), key = name => page.keyboard.press(name);
  const edit = id => get('[data-node="' + id + '"] [data-edit]');
  const choose = async term => {
    await get('#find-person').fill(term);
    await key('ArrowDown');
    await key('Enter');
  };
  const fits = async () => assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
  const save = get('#editor [type=submit]');
  await page.goto(root + '/fleet');
  assert.equal(await get('.drop').count(), 37);
  await get('input[data-search]').fill('5090-4-5');
  assert.equal(await get('.trow:visible').count(), 1);
  await fits();

  await page.goto(root + '/mixed');
  await page.waitForSelector('.drop', {state: 'attached'});
  await page.evaluate(() => document.fonts.ready);
  assert.equal(await get('.drop').count(), 14);
  assert.equal(await get('.drop.lab').count(), 11);
  assert.match(await get('.sum').innerText(), /1 在线/);
  const shared = get('[data-drop="lab-1"]');
  const opacity = item => item.evaluate(async el => {
    await Promise.all(el.getAnimations().map(animation => animation.finished));
    return Number(getComputedStyle(el).opacity);
  });
  // Online on the line, the others the lower the longer they are gone; of a shared one nobody knows since when.
  const depth = id => get('[data-drop="' + id + '"]').evaluate(el => parseFloat(el.style.getPropertyValue('--fall')));
  const deep = [await depth(1), await depth(2), await depth(3)];
  assert(deep[0] === 0 && deep[1] > 0 && deep[2] > deep[1], JSON.stringify(deep));
  assert.equal(await get('.drop.lost').count(), 2);
  assert.match(await get('.tick.lost').innerText(), /多久未知/);
  assert.equal(await opacity(shared.locator('span')), 0);
  if (width === 1440) {
    const own = get('.drop:not(.lab) span');
    assert.equal(await opacity(own.first()), 1);
    const clipped = await own.evaluateAll(items => items.filter(el => el.scrollWidth > el.clientWidth)
      .map(el => [el.textContent, el.scrollWidth, el.clientWidth]));
    assert.deepEqual(clipped, [], '图上名称溢出，窗口宽度 ' + width);
  }
  if (width === 1440) {
    for (const column of ['.c-dev', '.c-ip', '.c-st']) {
      const first = await get('[data-node] ' + column).first().boundingBox();
      const second = await get('[data-ref] ' + column).first().boundingBox();
      assert.deepEqual([first.x, first.width], [second.x, second.width]);
    }
  }
  const point = await shared.evaluate(el => {
    const box = el.querySelector('.bob').getBoundingClientRect();
    return {x: box.x + box.width / 2, y: box.y + box.height / 2};
  });
  if (width === 1440) await page.mouse.move(point.x, point.y);
  else await page.touchscreen.tap(point.x, point.y);
  assert.equal(await opacity(shared.locator('span')), 1);
  if (width === 1440) await page.mouse.move(0, 0);
  else await page.touchscreen.tap(point.x, point.y);
  assert.equal(await opacity(shared.locator('span')), 0);
  await get('[data-ref="lab-1"] .copy').focus();
  assert.equal(await opacity(shared.locator('span')), 1);
  await get('.shared input').fill('5090-1-1');
  assert.equal(await get('.shared .trow:visible').count(), 1);
  assert.equal(await get('[data-node]:visible').count(), 3);
  await fits();

  await page.goto(root + '/member');
  await get('.shared input').fill('不存在');
  assert.equal(await get('.trow:visible').count(), 1);
  await get('.shared input').fill('光学');
  assert.equal(await get('.trow:visible').count(), 2);
  await fits();

  await page.goto(root + '/admin');
  await edit(2).click();
  assert.equal(await get('#find-person').inputValue(), 'lab');
  assert.equal(await save.isDisabled(), true);
  await get('#find-person').click();
  assert.ok(await get('.choices').evaluate(p => p.getBoundingClientRect().bottom <= innerHeight + 1));
  await choose('brook');
  assert.equal(await save.isEnabled(), true);
  await edit(2).click();
  assert.equal(await get('#editor').isVisible(), false);
  await edit(5).click();
  assert.match(await get('#effect').innerText(), /请选择 lab/);
  assert.equal(await save.isDisabled(), true);
  await choose('lab');
  assert.equal(await save.isEnabled(), true);
  await key('Escape');
  await edit(1).press('Enter');
  await choose('twin');
  assert.match(await get('#effect').innerText(), /star.*twin/);
  await get('[data-clear]').click();
  assert.equal(await save.isDisabled(), true);
  await choose('lab');
  assert.equal(await save.isEnabled(), true);
  await key('Escape');
  assert.equal(await get('#editor').isVisible(), false);

  for (let attempt = 1; attempt <= 3; attempt++) {
    if (attempt > 1) await page.reload();
    await page.evaluate(() => document.fonts.ready);
    await get('[data-owner-filter]').selectOption('member:m-a');
    await get('[data-filter=lab]').click();
    assert.equal(await get('.trow:visible').count(), 2);
    await edit(3).click();
    await choose('brook');
    await fits();
    await page.evaluate(() => document.querySelector('#editor').addEventListener('submit', () => { window.beforeSave = scrollY; }));
    await save.click();
    if (attempt < 3) {
      await get('[data-problem]').waitFor();
      assert.match(await get('[data-problem]').innerText(), /没确认/);
      assert.equal(await get('[data-node="3"]').getAttribute('data-owner'), 'lab');
      assert.equal(await save.isDisabled(), true);
    } else {
      await get('#editor').waitFor({state: 'hidden'});
      assert.equal(await get('[data-node="3"]').getAttribute('data-owner'), 'member:m-b');
      assert.equal(await get('[data-filter=lab]').getAttribute('aria-pressed'), 'true');
      assert.equal(await get('[data-filter=lab] b').innerText(), '1');
      assert.equal(await get('.trow:visible').count(), 1);
      const position = await page.evaluate(() => ({before: window.beforeSave, after: scrollY,
        maximum: document.documentElement.scrollHeight - innerHeight}));
      // A shorter filtered list can put the old position past the end of the page.
      assert.equal(position.after, Math.min(position.before, position.maximum),
        '保存后滚动位置改变，窗口宽度 ' + width + '，' + JSON.stringify(position));
    }
    assert.equal(posts.length, attempt);
    assert.deepEqual([...posts.at(-1)].sort(), [['csrf', 'test'], ['id', '3'], ['owner', 'member:m-b']]);
  }
  await get('[data-filter=lab]').click();
  await edit(3).click();
  await choose('lab');
  await save.click();
  await get('#editor').waitFor({state: 'hidden'});
  assert.equal(posts.length, 4);
  assert.deepEqual([...posts.at(-1)].sort(), [['csrf', 'test'], ['id', '3'], ['owner', 'lab']]);
  assert.equal(await get('[data-node="3"]').getAttribute('data-owner'), 'lab');
  assert.equal(await get('[data-filter=lab] b').innerText(), '2');
  await page.goto(root + '/key');
  const issue = get('form[action="/manage/network/key"] [type=submit]');
  assert.equal(await issue.isDisabled(), true);
  await choose('lab');
  assert.equal(await issue.isEnabled(), true);
  await get('[data-clear]').click();
  assert.equal(await issue.isDisabled(), true);
  await choose('brook');
  assert.equal(await issue.isEnabled(), true);
  await fits();
  // Reopening the palette after role loss must discard the previous set of links.
  for (const [manager, network] of [[true, true], [true, false], [false, true], [false, false]]) {
    const apps = ['amax', 'mission', ...(manager ? ['media'] : []), ...(network ? ['network'] : [])];
    identity = {user: {manager, network_manager: network},
      apps: apps.map(id => ({id, name: id, url: 'https://example.org', access: {allowed: true}}))};
    await key('Control+k');
    await get('#pal-list [role=option]').first().waitFor();
    const text = await get('#pal-list').textContent();
    assert.equal(text.includes('pilipala'), manager);
    assert.equal(text.includes('pilipala 怎么看'), manager);
    if (manager) {
      const web = get('.pal-opt').filter({hasText: 'pilipala · 影音'});
      assert.equal(await web.getAttribute('href'), 'https://example.org');
      assert.equal(await web.getAttribute('target'), '_blank');
      assert.equal(await get('.pal-opt').filter({hasText: 'pilipala 怎么看'}).getAttribute('href'), '/account/media');
    }
    assert.equal(text.includes('Tail'), network);
    assert.equal(text.includes('签发接入码'), network);
    assert.equal(text.includes('全部设备'), network);
    assert.doesNotMatch(text, /组网资格|接入新设备/);
    await key('Escape');
    await get('.palette').waitFor({state: 'hidden'});
  }
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    await Promise.all([1440, 390, 320].map(width => check(browser, width)));
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
