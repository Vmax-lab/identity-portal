"""Entry cards: an entry that can't be entered says why with its own mark, keeps readable words and drops the arrow;
phones see all four openings at once and every width has the summary line; the pass's back has labelled fields; 「修改密码」 goes straight to the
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


TIMES = ('day', 'dawn', 'dusk', 'night')


def tokens(css, time='day'):
    """The colours of one time of day: the defaults (day), with that theme's own values on top."""
    def block(start):
        return dict(re.findall(r'--([\w-]+):\s*(#[0-9A-Fa-f]{6})', css[css.index(start):css.index('}', css.index(start))]))
    return {**block(':root'), **(block(f'[data-time={time}]{{') if time != 'day' else {})}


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
        # A closed door has no light in it or on the floor. Nothing dims the label or its words.
        home = rules(self.css)
        self.assertNotIn('.door.off', home)
        self.assertIn('display:none', home['.door.off .world,.door.off .pool,.door.off .go'])
        self.assertEqual(home['.door.off .slab'], 'display:block')
        self.assertIn('repeating-linear-gradient', home['.door[data-state=unavailable] .slab'])
        for selector, body in home.items():
            self.assertFalse('.off' in selector and 'opacity' in body, selector)

    def test_cards_that_cannot_be_entered_have_no_arrow(self):
        self.assertIn('display:none', rules(self.css)['.door.off .world,.door.off .pool,.door.off .go'])
        self.directory.members[3]['attributes']['portal']['grants'] = {'media': {'state': 'allow', 'revision': 'g1'}}
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)">(.*?)</article>', page.text, re.S))
        self.assertIn('正在开通', rows['media'])
        self.assertNotIn('>进入</a>', rows['media'])
        self.assertNotIn('在新标签页打开', rows['media'])
        self.assertIn('>进入</a>', rows['amax'])

    def test_phones_show_all_four_openings_and_the_summary_line_at_every_width(self):
        phone, phone_css = rules(self.css, '(max-width:640px)'), self.css[self.css.index('@media (max-width:640px)'):]
        self.assertIn('grid-template-columns:repeat(2,minmax(0,1fr))', phone['.doors'])
        below = int(re.search(r'margin-bottom:(\d+)px', phone['.doors .door']).group(1))
        rows = [max(int(v) for v in re.findall(r'--h:(\d+)px', phone_css[phone_css.index(a + '{'):phone_css.index('}', phone_css.index(b + '{'))])) for a, b in (('.amax', '.mission'), ('.tail', '.media'))]
        ups = [int(re.search(re.escape(name) + r'\{[^}]*--up:(\d+)px', phone_css).group(1)) for name in ('.amax', '.tail')]
        # Header and greeting (142), both rows of openings and the words under them (72) fit a 667 px screen.
        self.assertLessEqual(142 + sum(rows) + sum(ups) + below + 72, 667)
        self.assertNotIn('.doors-sum', rules(self.css) | phone, 'the summary line is not hidden anywhere')
        self.assertIn('<span class="doors-sum" id="doors-sum"></span>', self.home)
        self.assertIn("$('#doors-sum').textContent = ", self.script)

    def test_pass_back_fields_have_visible_labels_and_full_size_targets(self):
        back = self.home[self.home.index('id="pass-back"'):self.home.index('</form>', self.home.index('id="pass-back"'))]
        for label, name in (('届', 'cohort'), ('导师', 'advisor'), ('姓名', 'real_name')):
            self.assertRegex(back, f'<label>{label}<input name="{name}"[^>]*></label>')
        self.assertNotIn('placeholder=', back)
        for selector in ('.back-rn input', '.back-rn button'):
            self.assertIn('min-height:44px', rules(self.css)[selector], selector)
            self.assertNotIn('height', rules(self.css, '(max-width:640px)').get(selector, ''), selector)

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
        self.assertIn('<a class="button" href="/account/password">修改密码', self.client.get('/account').text)

    def test_account_page_names_whom_to_ask_about_a_blocked_entry(self):
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)">(.*?)</article>', page.text, re.S))
        self.assertIn('data-state="denied"', rows['amax'])
        self.assertIn('管理员已拒绝访问', rows['amax'])
        self.assertIn('此账号暂不能使用 STARGATE。要使用，请联系站务管理员。', rows['amax'])
        # Network is not on unified accounts yet: its existing ways in still work, so that note stays and gains the contact.
        self.assertIn('现有接入方式继续保留，统一账号接入尚未完成。要使用，请联系网络管理员。', rows['network'])
        self.assertNotIn('单独开通', rows['network'])
        self.assertIn('尚未开通 Emby，需要单独开通。要使用，请联系站务管理员。', rows['media'])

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
        hall = tokens((DIST / 'tail.css').read_text())
        # Every time of day: quiet words on a page or a card, and the words that stand on the wall and on the floor.
        for time in TIMES:
            base = tokens(self.shared, time)
            for words, ground in (('ink', 'bg'), ('muted', 'bg'), ('muted-2', 'bg'), ('muted', 'surface'), ('muted-2', 'surface'), ('on-ink', 'ink'),
                                  ('danger', 'surface'), ('danger-ink', 'danger-bg'), ('ok-ink', 'ok-bg'), ('ok', 'surface'), ('on-ink', 'danger'),
                                  ('ink-2', 'wall'), ('ink-2', 'wall-lo'), ('ink-2', 'floor'), ('ink-2', 'floor-lo')):
                self.assertGreaterEqual(contrast(base[words], base[ground]), 4.5, (time, words, ground))
        # Tail's corridor keeps its own green at every time of day.
        for words in ('hall-ink', 'hall-mute'):
            for ground in ('hall', 'hall-hi', 'hall-lo'):
                self.assertGreaterEqual(contrast(hall[words], hall[ground]), 4.5, (words, ground))
        # --faint stays for lines and dots only: no rule on the portal pages writes words in it.
        for name in ('styles.css', 'home.css', 'gate.css', 'account.css', 'tail.css'):
            for selector, body in rules((DIST / name).read_text()).items():
                if 'color:var(--faint)' in body.replace(' ', ''):
                    self.fail(f'{name}: {selector} writes text in --faint')


if __name__ == '__main__':
    unittest.main()
