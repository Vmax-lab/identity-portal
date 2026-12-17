"""Entry cards: an entry that can't be entered says why with its own mark, keeps readable words and drops the arrow;
phones get compact cards and a summary line; the pass's back has labelled fields; 「修改密码」 goes straight to the
identity service and back; the account page tells a member whom to ask about a blocked entry, while home and ⌘K keep
hiding it (owner decision)."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import re
import unittest

import test_http_permissions as fixtures

DIST = Path(__file__).resolve().parent.parent / 'dist'


def rules(css, media=None):
    """{selector: declarations} at the top level, or inside the first @media block whose condition contains `media`."""
    if media:
        start = css.index('{', css.index(media)) + 1
        depth, end = 1, start
        while depth:
            depth += {'{': 1, '}': -1}.get(css[end], 0)
            end += 1
        css = css[start:end - 1]
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    css = re.sub(r'@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}', '', css)
    return {selector.strip(): body.strip() for selector, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css)}


def tokens(css):
    return dict(re.findall(r'--([\w-]+):\s*(#[0-9A-Fa-f]{6})', css[css.index(':root'):css.index('}', css.index(':root'))]))


def luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class EntryCardTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    home, script, shell = (DIST / 'index.html').read_text(), (DIST / 'app.js').read_text(), (DIST / 'shell.js').read_text()
    css, shared = (DIST / 'home.css').read_text(), (DIST / 'styles.css').read_text()

    def test_each_state_has_its_own_mark_and_the_words_stay_unfaded(self):
        marks = rules(self.shared)
        seen = {}
        for state in ('provisioning', 'unavailable', 'planned', 'maintenance', 'needs_profile', 'denied'):
            rule = next(body for selector, body in marks.items() if f'[data-state={state}]' in selector)
            seen.setdefault(rule, state)
        self.assertEqual(len(seen), 6, 'two states share one mark')
        self.assertIn('repeating-linear-gradient', marks['.state-mark[data-state=unavailable]'])  # the shared 「unknown」 hatch
        self.assertIn('var(--warn)', marks['.state-mark[data-state=provisioning]'])
        # The card says the state in words next to the mark, and the mark is not read out twice.
        self.assertIn("card.dataset.state = ok ? 'open' : app.access.state;", self.script)
        self.assertIn("stateLine(meta, app.access.state, app.access.label || '未开通');", self.script)
        self.assertIn("mark.setAttribute('aria-hidden', 'true');", self.script)
        # Only the illustration fades: nothing dims the whole card, its label or its words.
        home = rules(self.css)
        self.assertNotIn('.door.off', home)
        self.assertIn('opacity:.4', home['.door.off .stage'])
        for selector, body in home.items():
            if '.off' in selector and 'opacity' in body:
                self.assertRegex(selector, r'\.stage$', selector)

    def test_cards_that_cannot_be_entered_have_no_arrow(self):
        self.assertIn('display:none', rules(self.css)['.door.off .burst,.door.off .go'])
        self.directory.members[3]['attributes']['portal']['grants'] = {'media': {'state': 'allow', 'revision': 'g1'}}
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)">(.*?)</article>', page.text, re.S))
        self.assertIn('正在开通', rows['media'])
        self.assertNotIn('↗', rows['media'])
        self.assertIn('进入 ↗', rows['amax'])

    def test_phones_get_compact_cards_with_their_skin_and_a_summary_line(self):
        phone = rules(self.css, '(max-width:640px)')
        height = int(re.search(r'height:(\d+)px', phone['.door']).group(1))
        self.assertTrue(112 <= height <= 128, height)
        self.assertEqual(phone['.door .stage'], 'display:none')
        self.assertFalse([s for s in phone if '.skin' in s], 'phones must keep the card skin')
        self.assertEqual(phone['.doors-sum'], 'display:inline')
        self.assertEqual(rules(self.css)['.doors-sum'], 'display:none')
        self.assertIn('<span class="doors-sum" id="doors-sum"></span>', self.home)
        self.assertIn("$('#doors-sum').textContent = ", self.script)

    def test_pass_back_fields_have_visible_labels_and_full_size_targets(self):
        back = self.home[self.home.index('id="pass-back"'):self.home.index('</form>', self.home.index('id="pass-back"'))]
        for label, name in (('届', 'cohort'), ('导师', 'advisor'), ('姓名', 'real_name')):
            self.assertRegex(back, f'<label>{label}<input name="{name}"[^>]*></label>')
        self.assertNotIn('placeholder=', back)
        for media in (None, '(max-width:640px)'):
            for selector in ('.back-rn input', '.back-rn button'):
                body = rules(self.css, media).get(selector)
                if body:
                    self.assertIn('min-height:44px', body, (media, selector))

    def test_change_password_goes_straight_to_the_identity_service_and_back(self):
        self.login(2)
        for path, back in (('/account/password', 'http://localhost/account'), ('/account/password?next=/', 'http://localhost/'),
                           ('/account/password?next=//evil.example', 'http://localhost/'),
                           ('/account/password?next=https://evil.example', 'http://localhost/')):
            response = self.client.get(path)
            target = urlsplit(response.headers['Location'])
            self.assertEqual((response.status_code, target.netloc, target.path),
                             (302, 'identity.example', '/if/flow/default-password-change/'), path)
            self.assertEqual(parse_qs(target.query), {'next': [back]}, path)
        self.assertIn('<a class="back-row" href="/account/password?next=/">修改密码', self.home)
        self.assertIn("label: '修改密码', hint: '身份服务', href: '/account/password?next=' + encodeURIComponent(location.pathname)", self.shell)
        self.assertIn('<a class="row-link" href="/account/password">修改密码', self.client.get('/account').text)

    def test_account_page_names_whom_to_ask_about_a_blocked_entry(self):
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)">(.*?)</article>', page.text, re.S))
        self.assertIn('data-state="denied"', rows['amax'])
        self.assertIn('管理员已拒绝访问', rows['amax'])
        self.assertIn('管理员拦下了这个入口，首页和 ⌘K 不显示它。要使用，请联系团队管理员。', rows['amax'])
        # Network is not on unified accounts yet: its existing ways in still work, so that note stays and gains the contact.
        self.assertIn('现有接入方式继续保留，统一账号接入尚未完成。要使用，请联系团队管理员。', rows['network'])
        self.assertNotIn('单独开通', rows['network'])
        self.assertIn('这个入口需要单独开通，开通前首页和 ⌘K 不显示它。要使用，请联系团队管理员。', rows['media'])

    def test_home_and_command_palette_still_hide_blocked_entries(self):
        # Owner decision: blocked and not-yet-granted entries stay off home and ⌘K; only the account page explains.
        self.assertIn("data.apps.filter(app => canEnter(app, user) || !['denied', 'not_granted'].includes(app.access.state))",
                      self.script)
        self.assertIn('const out = apps.filter(app => canEnter(app, user)).map(', self.shell)
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        self.login(3)
        amax = next(app for app in self.client.get('/api/me').get_json()['apps'] if app['id'] == 'amax')
        self.assertEqual((amax['access']['allowed'], amax['access']['state']), (False, 'denied'))

    def test_greys_used_for_words_meet_aa(self):
        base, gate = tokens(self.shared), tokens((DIST / 'gate.css').read_text())
        tail = tokens((DIST / 'tail.css').read_text())
        self.assertGreaterEqual(contrast(base['muted-2'], base['bg']), 4.5)
        self.assertGreaterEqual(contrast(gate['muted-2'], gate['bg']), 4.5)
        for background in ('bg', 'panel', 'paper'):
            self.assertGreaterEqual(contrast(tail['faint'], tail[background]), 4.5, background)
        # --faint stays for lines and dots only: no rule on the portal pages writes words in it.
        for name in ('styles.css', 'home.css', 'gate.css', 'account.css'):
            for selector, body in rules((DIST / name).read_text()).items():
                if 'color:var(--faint)' in body.replace(' ', ''):
                    self.fail(f'{name}: {selector} writes text in --faint')
        # Card words on every skin, at full strength now that the card no longer fades.
        for meta, skin in (('muted-2', 'surface'), ('amax-meta', 'amax-bg'), ('mi-sub', 'mi-bg'), ('tl-sub', 'tl-bg'),
                           ('md-meta', 'md-bg'), ('muted', 'surface'), ('amax-sub', 'amax-bg'), ('md-sub', 'md-bg')):
            self.assertGreaterEqual(contrast(base[meta], base[skin]), 4.5, (meta, skin))


if __name__ == '__main__':
    unittest.main()
