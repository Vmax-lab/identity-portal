"""Ways in: the home page draws one landscape for every platform open to this person and nothing for the others; one that
is only out of service for now stays, says so and leads to the reason; the picture is always the one composed for exactly
these platforms. 「修改密码」 goes straight to the identity service and back; the account page tells a member whom to ask about
a blocked entry, while home and ⌘K keep hiding it (owner decision)."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import re
import unittest

from identity.app import LANDS, MEMBER_ASSETS, PUBLIC_ASSETS, SCENES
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

    shell, shared = (DIST / 'shell.js').read_text(), (DIST / 'styles.css').read_text()

    def test_each_state_has_its_own_mark(self):
        marks = rules(self.shared)
        seen = {}
        for state in ('provisioning', 'unavailable', 'planned', 'maintenance', 'needs_profile', 'denied'):
            rule = next(body for selector, body in marks.items() if f'[data-state={state}]' in selector)
            seen.setdefault(rule, state)
        self.assertEqual(len(seen), 6, 'two states share one mark')
        self.assertIn('repeating-linear-gradient', marks['.state-mark[data-state=unavailable]'])  # the shared 「unknown」 hatch
        self.assertIn('var(--warn)', marks['.state-mark[data-state=provisioning]'])

    def lands(self, text):
        """[(landscape, address, blocked state or None, name, line)] as the home page draws them."""
        return [(key, href, state or None, name, line) for href, key, _, state, name, line in re.findall(
            r'<a href="([^"]+)" data-land="(\w)" data-app-id="(\w+)"(?: data-state="(\w+)")?><b>([^<]+)</b><span>([^<]+)</span></a>', text)]

    def test_home_draws_exactly_the_platforms_open_to_this_person(self):
        allow, deny = {'state': 'allow', 'revision': 'g1'}, {'state': 'deny', 'revision': 'g1'}
        self.directory.apps[2]['integrated'] = True
        for denied, scene in (((), 'smt'), (('network',), 'sm'), (('amax',), 'mt'), (('mission',), 'st'), (('mission', 'network'), 's'),
                              (('amax', 'network'), 'm'), (('amax', 'mission'), 't')):
            self.directory.members[3]['attributes']['portal']['grants'] = {app: deny if app in denied else allow for app in LANDS}
            self.login(3)
            text = self.client.get('/').text
            self.assertEqual(''.join(land[0] for land in self.lands(text)), scene)
            self.assertIn(f'data-count="{len(scene)}"', text)
            # The browser takes the first line it understands, so it fetches one picture per layer: AVIF, or WebP where that is unknown.
            for picture, layer in zip(re.findall(r'<picture class="layer.*?</picture>', text), SCENES[scene], strict=True):
                self.assertEqual(re.findall(r'(?:srcset|src)="/dawn/([\w.-]+)"', picture),
                                 [f'{scene}-tall-{layer}.avif', f'{scene}-{layer}.avif', f'{scene}-tall-{layer}.webp', f'{scene}-{layer}.webp'])
                self.assertEqual(picture.count('type="image/avif"'), 2)
                self.assertIn(f'<img src="/dawn/{scene}-{layer}.webp"', picture)
        self.directory.members[3]['attributes']['portal']['grants'] = {app: deny for app in LANDS}
        text = self.client.get('/').text
        self.assertEqual(self.lands(text), [])
        self.assertIn('还没有可以进入的平台', text)

    def test_a_platform_out_of_service_says_so_and_leads_to_the_reason(self):
        self.login(3)
        self.assertIn(('m', 'https://mission.example', None, 'Mission', '团队协作'), self.lands(self.client.get('/').text))
        self.directory.apps[1]['enabled'] = False
        text = self.client.get('/').text
        self.assertIn(('m', '/account#mission', 'maintenance', 'Mission', '暂时停用，查看原因'), self.lands(text))
        self.assertIn('<i class="shut" data-place="2"></i>', text)

    def test_coming_back_lights_the_landscape_that_was_left(self):
        self.directory.apps[2]['integrated'] = True
        self.directory.members[3]['attributes']['portal']['grants'] = {'network': {'state': 'allow', 'revision': 'g1'}}
        self.login(3)
        for query, lit in (('', None), ('?from=amax', 's'), ('?from=mission', 'm'), ('?from=media', None), ('?from=//evil.example', None)):
            found = re.search(r'data-count="\d" data-at="(\w)" data-back', self.client.get('/' + query).text)
            self.assertEqual(found and found.group(1), lit, query)
        for referrer, lit in (('http://localhost/network', 't'), ('https://elsewhere.example/network', None), ('http://localhost/account', None)):
            found = re.search(r'data-at="(\w)" data-back', self.client.get('/', headers={'Referer': referrer}).text)
            self.assertEqual(found and found.group(1), lit, referrer)

    def test_every_scene_is_complete_and_light_enough_for_a_first_view(self):
        self.assertEqual({path for path in PUBLIC_ASSETS if path.startswith('/dawn/')}, {f'/dawn/{file.name}' for file in (DIST / 'dawn').iterdir()})
        for scene, layers in SCENES.items():
            for shape, limit in (('', 260_000), ('-tall', 120_000)):
                for kind in ('avif', 'webp'):
                    size = sum((DIST / f'dawn/{scene}{shape}-{layer}.{kind}').stat().st_size for layer in layers)
                    self.assertLessEqual(size, limit, scene + shape + kind)

    def test_the_picture_moves_by_transform_and_opacity_only(self):
        for name in ('dawn.css', 'home.css', 'gate.css', 'inner.css'):
            css = (DIST / name).read_text()
            for value in re.findall(r'(?<![\w-])transition:([^;}]+)', css):
                for part in re.sub(r'\([^()]*\)', '', value).split(','):
                    self.assertIn(part.split()[0].removesuffix('!important'), ('transform', 'opacity', 'none'), (name, value))
            for frames in re.findall(r'@keyframes \w+\{((?:[^{}]*\{[^{}]*\})*)\}', css):
                self.assertLessEqual(set(re.findall(r'([\w-]+):', frames)), {'transform', 'opacity'}, name)
            self.assertIn('prefers-reduced-motion:reduce', css)

    def test_a_service_that_cannot_be_entered_has_no_way_in(self):
        self.directory.members[3]['attributes']['portal']['grants'] = {'media': {'state': 'allow', 'revision': 'g1'}}
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)">(.*?)</article>', page.text, re.S))
        self.assertIn('正在开通', rows['media'])
        self.assertNotIn('>进入</a>', rows['media'])
        self.assertNotIn('在新标签页打开', rows['media'])
        self.assertIn('>进入</a>', rows['amax'])

    def test_account_page_stands_under_its_own_horizon_and_shows_each_platform_by_its_landscape(self):
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        for pk, scene in ((1, 'smt'), (3, 'm')):
            self.login(pk)
            page = self.client.get('/account').text
            self.assertIn(f'<img src="/strips/{scene}.webp"', page)
            self.assertNotIn('account-card', page)
        views = re.findall(r'<span class="view"( data-shut)? aria-hidden="true">(?:<img src="/places/(\w+)\.webp")?', page)
        self.assertEqual(views, [(' data-shut', 'orbit'), ('', 'ridge'), (' data-shut', 'sea'), (' data-shut', '')])
        self.assertEqual({path for path in MEMBER_ASSETS if path.startswith('/strips/')}, {f'/strips/{file.name}' for file in (DIST / 'strips').iterdir()})
        self.assertLess(max(file.stat().st_size for file in (DIST / 'strips').iterdir()), 60_000)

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
        self.assertIn('const out = apps.filter(app => canEnter(app, user)).map(', self.shell)
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        self.login(3)
        amax = next(app for app in self.client.get('/api/me').get_json()['apps'] if app['id'] == 'amax')
        self.assertEqual((amax['access']['allowed'], amax['access']['state']), (False, 'denied'))
        home = self.client.get('/').text
        self.assertNotIn('STARGATE', home)
        self.assertNotIn('compute.example', home)
        self.assertNotIn('Emby', home)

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
        for name in ('styles.css', 'dawn.css', 'home.css', 'gate.css', 'account.css', 'tail.css'):
            for selector, body in rules((DIST / name).read_text()).items():
                if 'color:var(--faint)' in body.replace(' ', ''):
                    self.fail(f'{name}: {selector} writes text in --faint')


if __name__ == '__main__':
    unittest.main()
