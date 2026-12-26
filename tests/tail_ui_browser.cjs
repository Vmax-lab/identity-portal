// Optional interaction tests. Run with PYTHON=.venv/bin/python node tests/tail_ui_browser.cjs
// and a local Playwright + Chromium installation. Every request is fulfilled from a synthetic page or dist/.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {chromium} = require('playwright');

const pages = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-B', '-c', `
import json, sys
sys.path.insert(0, 'tests')
from test_tail_ui import MEMBERS, LAB, device, render
members = MEMBERS + [dict(id='m-c', name=MEMBERS[0]['name'], username='twin')]
missing = dict(device(5, '共享屏', lab=True), ownerName='归属待核对', member_id=None)
nodes = [device(1, '纸飞机', MEMBERS[0]), device(2, '平台网关', infrastructure=True),
         device(3, '写字板'), device(4, '画板'), missing]
admin = render(manager=True, nodes=nodes, members=members)
nodes[2] = device(3, '写字板', MEMBERS[1])
print(json.dumps(dict(admin=admin, updated=render(manager=True, nodes=nodes, members=members),
                      member=render(nodes=nodes[:1], lab_nodes=[LAB]), key=render(manager=True, new=True))))
`], {cwd: path.join(__dirname, '..')}));

async function check(browser, width) {
  const page = await browser.newPage({viewport: {width, height: 844}, hasTouch: width < 760,
    reducedMotion: width === 390 ? 'reduce' : 'no-preference'});
  const errors = [], posts = [];
  page.on('pageerror', error => errors.push(error.message));
  const root = 'https://portal.example', assets = path.join(__dirname, '../dist');
  const html = body => ({body, contentType: 'text/html', headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:"}});
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== root) return route.abort();
    if (url.pathname === '/manage/network/labels') {
      posts.push(new URLSearchParams(request.postData()));
      // A failed POST, an apparently successful but stale response, then the verified result.
      if (posts.length === 1) return route.fulfill({status: 503, body: ''});
      return route.fulfill(html(posts.length === 2 ? pages.admin : pages.updated));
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
  await page.goto(root + '/member');
  await get('.shared input').fill('不存在');
  assert.equal(await get('.trow:visible').count(), 1);
  await get('.shared input').fill('光学');
  assert.equal(await get('.trow:visible').count(), 2);
  await fits();

  await page.goto(root + '/admin');
  await edit(2).click();
  assert.equal(await get('#find-person').isVisible(), false);
  await edit(2).click();
  assert.equal(await get('#editor').isVisible(), false);
  await edit(5).click();
  assert.match(await get('#effect').innerText(), /重新选择或清空/);
  await get('#editor [data-no]').click();
  assert.equal(await save.isDisabled(), true);
  await get('[data-clear]').click();
  assert.equal(await save.isEnabled(), true);
  await key('Escape');
  await edit(1).press('Enter');
  await choose('twin');
  assert.match(await get('#effect').innerText(), /twin.*star/);
  await get('[data-clear]').click();
  assert.equal(await save.isEnabled(), true);
  await key('Escape');
  assert.equal(await get('#editor').isVisible(), false);

  for (let attempt = 1; attempt <= 3; attempt++) {
    if (attempt > 1) await page.reload();
    await get('[data-owner-filter]').selectOption('m-a');
    await get('[data-filter=unassigned]').click();
    assert.equal(await get('.trow:visible').count(), 2);
    await edit(3).click();
    await choose('brook');
    await fits();
    await page.evaluate(() => document.querySelector('#editor').addEventListener('submit', () => { window.beforeSave = scrollY; }));
    await save.click();
    if (attempt < 3) {
      await get('[data-problem]').waitFor();
      assert.match(await get('[data-problem]').innerText(), /没确认/);
      assert.equal(await get('[data-node="3"]').getAttribute('data-owner'), '');
      assert.equal(await save.isDisabled(), true);
    } else {
      await get('#editor').waitFor({state: 'hidden'});
      assert.equal(await get('[data-node="3"]').getAttribute('data-owner'), 'm-b');
      assert.equal(await get('[data-filter=unassigned]').getAttribute('aria-pressed'), 'true');
      assert.equal(await get('[data-filter=unassigned] b').innerText(), '1');
      assert.equal(await get('.trow:visible').count(), 1);
      assert.equal(await page.evaluate(() => scrollY === window.beforeSave), true);
    }
    assert.equal(posts.length, attempt);
    assert.deepEqual([...posts.at(-1)].sort(), [['csrf', 'test'], ['id', '3'], ['lab', 'false'], ['member_id', 'm-b']]);
  }
  await page.goto(root + '/key');
  const issue = get('form[action="/manage/network/key"] [type=submit]');
  assert.equal(await issue.isDisabled(), true);
  await get('[data-yes]').click();
  assert.equal(await issue.isEnabled(), true);
  await get('[data-no]').click();
  assert.equal(await issue.isDisabled(), true);
  await choose('brook');
  assert.equal(await issue.isEnabled(), true);
  await fits();
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [1440, 390, 320]) await check(browser, width);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
