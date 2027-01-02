"""Home scenes, service status and role-filtered entry points."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import re
import unittest

from identity.app import LANDS, MEMBER_ASSETS, PUBLIC_ASSETS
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
    """The site's colours: one set, for every page and every hour."""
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

    shell, shared = (DIST / 'shell.js').read_text(), (DIST / 'site.css').read_text()

    def test_each_state_has_its_own_mark(self):
        marks = rules(self.shared)
        seen = {}
        for state in ('provisioning', 'unavailable', 'planned', 'maintenance', 'needs_profile', 'denied'):
            rule = next(body for selector, body in marks.items() if f'[data-state={state}]' in selector)
            seen.setdefault(rule, state)
        self.assertEqual(len(seen), 6, 'two states share one mark')
        self.assertIn('dashed', marks['.state-mark[data-state=unavailable]'])  # what is not known is dashed, as on STARGATE
        self.assertIn('var(--warn)', marks['.state-mark[data-state=provisioning]'])

    def lands(self, text):
        """[(landscape, address, blocked state or None, name, line)] as the home page draws them."""
        return [(key, href, state or None, name, line) for href, key, _, state, name, line in re.findall(
            r'<a href="([^"]+)" data-land="(\w)" data-side="\d" data-row="\d" data-app-id="(\w+)"(?: target="_blank" rel="noopener")?(?: data-state="(\w+)")?><b>([^<]+)</b><span>([^<]+)</span></a>', text)]

    def pictures(self, text):
        """The files every <picture> of a page can use, in the order the browser tries them."""
        return [re.findall(r'(?:srcset|src)="/dawn/([\w.-]+)"', picture) for picture in re.findall(r'<picture.*?</picture>', text)]

    def test_home_draws_exactly_the_platforms_open_to_this_person(self):
        self.directory.apps[2]['integrated'] = True
        self.directory.apps[-1]['requires_provisioning'] = False
        portal = self.directory.members[3]['attributes']['portal']
        # The browser takes the first line it understands, so it fetches one picture per layer: AVIF, or WebP where that is unknown.
        both = lambda name, one=False: ([] if one else [f'{name}-tall.avif']) + [f'{name}.avif'] + ([] if one else [f'{name}-tall.webp']) + [f'{name}.webp']
        catalogue = self.directory.apps
        for mix in ('smte', 'smt', 'sme', 'sm', 'mt', 'st', 'te', 's', 'm', 't', 'e'):
            # Include partial catalogues for the less common layouts.
            self.directory.apps = [a for a in catalogue if LANDS[a['id']] in mix]
            portal.update(network_admin='t' in mix, portal_admin='e' in mix)
            self.login(3)
            text = self.client.get('/').text
            self.assertEqual(''.join(land[0] for land in self.lands(text)), mix)
            self.assertIn(f'data-count="{len(mix)}" data-mix="{mix}"', text)
            self.assertEqual(re.findall(r'<div class="subject" data-land="(\w)"', text), list(mix))
            # One platform alone is seen from close by, in a drawing of its own; STARGATE alone needs the wide world, where the planet's edge is.
            alone = {'s': ('s', True), 'm': ('m-near', True), 't': ('t-near', False), 'e': ('e-near', True)}
            layers = [alone[mix]] if len(mix) == 1 else [(key, False) for key in mix]
            self.assertEqual(self.pictures(text), [both('world', mix == 's'), *(both(*layer) for layer in layers)])
            self.assertEqual(text.count('class="doors"'), 'm' in mix)
            self.assertEqual(text.count('class="orbit"'), 's' in mix)
            self.assertEqual('pilipala' in text, 'e' in mix)
            self.assertEqual('target="_blank"' in text, 'e' in mix)
        self.directory.apps = []
        text = self.client.get('/').text
        self.assertEqual((self.lands(text), self.pictures(text)), ([], [both('world')]))
        self.assertIn('还没有可以进入的平台', text)

    def test_the_walk_ends_on_the_first_frame_of_the_next_site(self):
        script, css = (DIST / 'app.js').read_text(), (DIST / 'home.css').read_text()
        # STARGATE opens on this horizon after /#from-home and Mission on its paper doors after ?from=home. The two drawings are copies
        # of STARGATE's splash.css and of Mission's doors: change them only together with those.
        self.assertIn("'/auth/login?next=%23from-home'", script)
        self.assertIn("to.searchParams.set('from', 'home')", script)
        for part in ('left:-25vw;right:-25vw;top:calc(50% + 24px);height:calc(50% - 24px)',
                     'radial-gradient(circle at 50% calc(120px + var(--r)),transparent calc(var(--r) - 34px),#0A1A34 calc(var(--r) - 9px),#4A7FC4 calc(var(--r) - 2px),#F3F8FF calc(var(--r) - .8px),#F3F8FF calc(var(--r) + .6px),#A9CBF5 calc(var(--r) + 2px),rgba(74,127,196,0) calc(var(--r) + 5px))',
                     'radial-gradient(ellipse 52vw 300px at 50% 120px,#000,rgb(0 0 0/.5) 40%,rgb(0 0 0/.12))',
                     'radial-gradient(circle at 50% calc(120px + var(--r)),transparent var(--r),#4A7FC4 calc(var(--r) + 1px),#1C3F74 calc(var(--r) + 17px),#0A1A34 calc(var(--r) + 42px),transparent calc(var(--r) + 118px))',
                     '.orbit{--r:150vw', '@media (max-width:759px){.orbit{--r:112vw}}'):
            self.assertIn(part, css)
        self.assertIn('--k:max(100vw / 294,100vh / 181)', (DIST / 'doors.css').read_text())
        # The addresses in the page itself stay the plain ones: they work without the script and with reduced motion.
        self.login(3)
        self.assertNotIn('from=home', self.client.get('/').text)
        self.assertNotIn('from-home', self.client.get('/').text)

    def test_going_into_tail_is_a_page_of_this_site_and_the_satellites_go_along(self):
        # The same name on both pages makes the browser carry them over, there and back; with reduced motion nothing moves.
        home, tail, shared = ((DIST / name).read_text() for name in ('home.css', 'tail.css', 'styles.css'))
        for css in (home, tail):
            self.assertEqual(css.count('view-transition-name:satellites'), 1)
        self.assertRegex(shared, r'@media \(prefers-reduced-motion:no-preference\)\{\s*@view-transition\{navigation:auto\}')
        self.login(2)
        self.assertNotIn('data-land="t"', self.client.get('/').text)
        self.directory.members[2]['attributes']['portal']['network_admin'] = True
        self.assertRegex(self.client.get('/').text, r'<a [^>]*href="/network"[^>]*data-land="t"|<a [^>]*data-land="t"[^>]*href="/network"')

    def test_the_gate_shows_the_earth_and_names_no_platform(self):
        text = self.client.get('/').text
        self.assertEqual(re.findall(r'(?:srcset|src)="/photo/([\w.-]+)"', text), ['earth-s.avif', 'earth.avif', 'earth-s.webp', 'earth.webp'])
        self.assertNotIn('/dawn', text)
        for name in ('STARGATE', 'Mission', 'Tail', 'pilipala', 'subject', 'doors'):
            self.assertNotIn(name, text)

    def test_a_platform_out_of_service_says_so_and_leads_to_the_reason(self):
        self.login(3)
        self.assertIn(('m', 'https://mission.example', None, 'Mission', '团队协作'), self.lands(self.client.get('/').text))
        self.directory.apps[1]['enabled'] = False
        text = self.client.get('/').text
        self.assertIn(('m', '/account#mission', 'maintenance', 'Mission', '暂时停用，查看原因'), self.lands(text))
        self.assertRegex(text, r'<div class="subject" data-land="m"[^>]* data-shut>')

    def test_coming_back_lights_the_landscape_that_was_left(self):
        self.directory.apps[2]['integrated'] = True
        self.directory.members[3]['attributes']['portal']['network_admin'] = True
        self.login(3)
        for query, lit in (('', None), ('?from=amax', 's'), ('?from=mission', 'm'), ('?from=media', None), ('?from=//evil.example', None)):
            found = re.search(r'data-mix="\w+" data-at="(\w)" data-back', self.client.get('/' + query).text)
            self.assertEqual(found and found.group(1), lit, query)
        for referrer, lit in (('http://localhost/network', 't'), ('https://elsewhere.example/network', None), ('http://localhost/account', None)):
            found = re.search(r'data-at="(\w)" data-back', self.client.get('/', headers={'Referer': referrer}).text)
            self.assertEqual(found and found.group(1), lit, referrer)

    def test_every_layer_is_there_and_light_enough_for_a_first_view(self):
        files = {f'/dawn/{file.name}' for file in (DIST / 'dawn').iterdir()}
        self.assertEqual({path for path in MEMBER_ASSETS if path.startswith('/dawn/')}, files)
        self.assertEqual({path for path in PUBLIC_ASSETS if path.startswith('/photo/')}, {f'/photo/{file.name}' for file in (DIST / 'photo').iterdir()})
        # Everything a signed-out page can load: styles, script, one size of the photograph and both weights of the font.
        size = lambda *names: sum((DIST / name).stat().st_size for name in names)
        self.assertLess(size('site.css', 'gate.css', 'page.js', 'photo/earth.avif', 'fonts/gantry-regular.woff2', 'fonts/gantry-bold.woff2'), 110_000)
        weigh = lambda *names: sum((DIST / 'dawn' / name).stat().st_size for name in names)
        for kind in ('avif', 'webp'):
            for shape, limit in (('', 260_000), ('-tall', 200_000)):
                self.assertLessEqual(weigh(*(f'{name}{shape}.{kind}' for name in ('world', *LANDS.values()))), limit, shape + kind)
            for near in ('m-near', 'e-near'):
                self.assertLessEqual(weigh(f'world.{kind}', f'{near}.{kind}'), 200_000, near + kind)

    def test_coming_back_starts_on_the_frame_the_walk_ended_on(self):
        # app.js puts that frame there, so it has to run before the page is first painted; without it the page simply stands.
        self.login(1)
        page = self.client.get('/?from=mission').text
        self.assertRegex(page, r'data-at="m" data-back')
        self.assertIn('<script src="/app.js" defer blocking="render"></script>', page)
        self.assertNotRegex(page, r'class="home [^"]*from')
        css = (DIST / 'home.css').read_text()
        for name in ('.from:not(.inside) .orbit', '.home.from.inside .end'):
            self.assertIn(name, css)
        # However the walk or the way back ends (played, stopped, restored from the browser's memory), it is over: the entry in
        # the history forgets it, or a later Back would play it a second time.
        script = (DIST / 'app.js').read_text()
        ending = script[script.index('const back = () => {'):script.index('const words = ')]
        self.assertIn('history.replaceState({...history.state, walked: null}', ending)
        # The names are not kept waiting for pictures that are not at hand.
        waiting = re.search(r'waiting\.timer = setTimeout\(.*?\n    \}, (\d+)\);', script, re.S)
        self.assertLessEqual(int(waiting[1]), 150)

    def test_every_page_reads_its_styles_before_the_first_paint(self):
        # Without it Chrome drops the transition between two pages nearly every time.
        for sheet, script, pages in (('styles.css', 'dawn.js', ('home.html',)), ('site.css', 'page.js', ('inner.html', 'gate.html'))):
            self.assertIn('@view-transition{navigation:auto}', (DIST / sheet).read_text())
            self.assertIn('getComputedStyle(document.documentElement)', (DIST / script).read_text())
            for page in pages:
                self.assertIn(f'<script src="/{script}" defer blocking="render">', (DIST.parent / 'templates' / page).read_text())

    def test_the_line_of_light_stands_exactly_where_stargate_has_its_beam(self):
        # STARGATE's splash.css: 1px wide in the middle, 200px high, its foot 140px under the middle, .9 light when it opens.
        css = (DIST / 'home.css').read_text()
        self.assertIn('.beam{position:absolute;left:50%;top:calc(50% - 60px);width:1px;height:200px;background:linear-gradient(to top,#F3F8FF,rgb(243 248 255/0));transform-origin:50% 100%}', css)
        self.assertIn('.from .orbit>.beam{opacity:.9}', css)
        self.assertIn('opacity: .9 * line(p)', (DIST / 'app.js').read_text())
        self.login(1)
        self.assertIn('</span><i class="beam"></i></div>', self.client.get('/').text)

    def test_the_dark_screen_is_fetched_only_when_reached_for(self):
        # app.js names it after whichever drawing of the screen the page shows; the page itself never asks for it.
        for shown in ('', '-tall', '-near'):
            for kind in ('avif', 'webp'):
                self.assertIn(f'/dawn/e-off{shown}.{kind}', MEMBER_ASSETS)
        self.assertIn(".replace('/dawn/e', '/dawn/e-off')", (DIST / 'app.js').read_text())
        for page in ('home.html', 'dawn.html'):
            self.assertNotIn('e-off', (DIST.parent / 'templates' / page).read_text())

    def test_the_picture_moves_by_transform_and_opacity_only(self):
        for name in ('dawn.css', 'home.css', 'site.css', 'gate.css', 'inner.css', 'tail.css', 'manage.css'):
            css = (DIST / name).read_text()
            for value in re.findall(r'(?<![\w-])transition:([^;}]+)', css):
                for part in re.sub(r'\([^()]*\)', '', value).split(','):
                    self.assertIn(part.split()[0].removesuffix('!important'), ('transform', 'opacity', 'none'), (name, value))
            for frames in re.findall(r'@keyframes \w+\{((?:[^{}]*\{[^{}]*\})*)\}', css):
                self.assertLessEqual(set(re.findall(r'([\w-]+):', frames)), {'transform', 'opacity'}, name)
        for name in ('dawn.css', 'home.css', 'site.css'):      # site.css stops everything at once, for every sheet loaded with it
            self.assertIn('prefers-reduced-motion:reduce', (DIST / name).read_text())
        self.assertIn('*,*::before,*::after,::backdrop{animation:none!important;transition:none!important}', (DIST / 'site.css').read_text())

    def test_a_service_that_cannot_be_entered_has_no_way_in(self):
        self.directory.members[3]['attributes']['portal'].update(portal_admin=True, grants={'media': {'state': 'allow', 'revision': 'g1'}})
        self.login(3)
        page = self.client.get('/account')
        rows = dict(re.findall(r'<article class="svc-row" id="(\w+)"(?: data-shut)?>(.*?)</article>', page.text, re.S))
        self.assertIn('正在开通', rows['media'])
        self.assertNotIn('>进入</a>', rows['media'])
        self.assertNotIn('在新标签页打开', rows['media'])
        self.assertIn('>进入</a>', rows['amax'])

    def test_media_guide_uses_the_catalogue_and_keeps_the_web_entry(self):
        media = self.directory.apps[-1]
        media.update(name='Emby', url='https://watch.example:8443/web/', requires_provisioning=False)
        self.login(1)
        home = self.client.get('/').text
        self.assertIn(('e', 'https://watch.example:8443/sso/login', None, 'pilipala', '影音'), self.lands(home))
        self.assertIn('data-app-id="media" target="_blank" rel="noopener"', home)
        self.assertNotIn('/account/media', home)
        account = self.client.get('/account').text
        for page in (home, account):
            self.assertIn('href="https://watch.example:8443/sso/login" data-site="media" target="_blank" rel="noopener"', page)
        self.assertRegex(account.split('id="media">')[1], r'href="/account/media"[^>]*>怎么看</a>')
        guide = self.client.get('/account/media')
        self.assertEqual(guide.status_code, 200)
        for word in ('怎么看', '浏览和找片', 'Mac', 'Jellyfin Desktop', 'mpv', 'iPhone', 'iPad', 'Apple TV',
                     'Swiftfin', '服务器地址', '>https://watch.example:8443<', '用主站账号登录', '连接设备',
                     'href="https://watch.example:8443/sso/login"', 'href="https://watch.example:8443/sso/pair"'):
            self.assertIn(word, guide.text)
        self.assertEqual(guide.text.count('免费'), 2)
        self.assertNotIn('Emby', guide.text)
        self.assertIn('no-store', guide.headers['Cache-Control'])
        original = next(a for a in self.client.get('/api/me').json['apps'] if a['id'] == 'media')
        self.assertEqual(original['url'], media['url'])

    def test_media_guide_links_to_official_clients_and_copies_only_the_server(self):
        self.directory.apps[-1].update(url='https://watch.example:8443/web/#/home', requires_provisioning=False)
        self.login(1)
        guide = self.client.get('/account/media').text.split('<main', 1)[1]
        self.assertIn('Mac（Apple 芯片）', guide)
        self.assertIn('选以 macos-arm64.zip 结尾的文件，解压即用。'
                      '第一次打开若被拦，到系统设置的隐私与安全性里点仍要打开。', guide)
        self.assertIn('需要 iOS 或 iPadOS 18 以上，Apple TV 需要 tvOS 26 以上', guide)
        self.assertIn('播放器选 MPV，关闭强制转码和烧录字幕。', guide)
        for url in ('https://watch.example:8443/sso/login', 'https://watch.example:8443/sso/pair',
                    'https://github.com/jellyfin/jellyfin-desktop/releases/tag/v2.1.0-pre2',
                    'https://apps.apple.com/app/swiftfin/id1604098728'):
            self.assertIn(f'href="{url}" target="_blank" rel="noopener noreferrer"', guide)
        self.assertIn('id="media-server">https://watch.example:8443<', guide)
        self.assertRegex(guide, r'<button [^>]*data-copy="media-server"[^>]*>复制地址</button>')

    def test_media_guide_rechecks_role_and_service_state_on_each_visit(self):
        path = '/account/media'
        self.assertEqual(self.client.get(path).status_code, 401)
        self.login(3)
        attrs = self.directory.members[3]['attributes']['portal']
        attrs.update(network_admin=True, legacy_media=True)
        blocked = self.client.get(path)
        self.assertEqual(blocked.status_code, 403)
        self.assertNotIn('media.example', blocked.text)
        for source in ('/', '/account'):
            page = self.client.get(source).text
            self.assertNotIn(path, page)
            self.assertNotIn('pilipala', page)
        attrs.update(portal_admin=True)
        self.assertEqual(self.client.get(path).location, '/account#media')
        self.directory.apps[-1]['requires_provisioning'] = False
        page = self.client.get(path).text
        self.assertIn('<p>用主站账号登录。</p>', page)
        self.assertNotIn('独立管理员账号', page)
        self.assertIn('href="https://media.example/sso/login"', page)
        self.directory.apps[-1]['requires_provisioning'] = True
        for enabled in (True, False):
            self.directory.apps[-1]['enabled'] = enabled
            response = self.client.get(path)
            self.assertEqual(response.location, '/account#media')
            for source in ('/', '/account'):
                page = self.client.get(source).text
                self.assertNotIn('media.example', page)
                self.assertNotIn(path, page)

    def test_invalid_media_address_is_not_a_watch_link(self):
        self.directory.apps[-1].update(url='javascript:void(0)', requires_provisioning=False)
        self.login(1)
        response = self.client.get('/account/media')
        self.assertEqual(response.status_code, 503)
        self.assertIn('pilipala', response.text)
        self.assertNotIn('javascript:', response.text)
        self.assertNotIn('javascript:', self.client.get('/').text)

    def test_no_page_inside_loads_a_painted_picture(self):
        self.directory.members[3]['attributes']['portal'].update(grants={'amax': {'state': 'deny', 'revision': 'g1'}}, portal_admin=True)
        self.login(3)
        for path in ('/account', '/manage', '/manage/settings', '/manage/members/id2', '/no-such-page'):
            page = self.client.get(path).text
            self.assertNotRegex(page, r'/dawn|/places/|/styles\.css', path)
            # The photograph is for the pages with one thing to say.
            self.assertEqual('/photo/earth.avif' in page, path == '/no-such-page', path)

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

    def test_account_lists_only_visible_services_and_explains_media_status_to_admins(self):
        self.login(3)
        page = self.client.get('/account').text
        self.assertNotIn('id="network"', page)
        self.assertNotIn('id="media"', page)
        self.directory.members[3]['attributes']['portal']['portal_admin'] = True
        page = self.client.get('/account').text
        self.assertIn('id="media"', page)
        self.assertIn('pilipala 正在开通', page)
        self.assertNotIn('id="network"', page)

    def test_home_and_command_palette_still_hide_blocked_entries(self):
        # Old deny records must no longer hide a shared entry.
        self.assertIn('const out = apps.filter(app => canEnter(app, user)).map(', self.shell)
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny', 'revision': 'g1'}}
        self.login(3)
        amax = next(app for app in self.client.get('/api/me').get_json()['apps'] if app['id'] == 'amax')
        self.assertTrue(amax['access']['allowed'])
        home = self.client.get('/').text
        self.assertIn('STARGATE', home)
        self.assertIn('compute.example', home)
        self.assertNotIn('pilipala', home)
        self.assertNotIn('data-app-id="network"', home)

    def test_greys_used_for_words_meet_aa(self):
        base = tokens((DIST / 'site.css').read_text())
        for words, ground in (('ink', 'bg'), ('ink-2', 'bg'), ('muted', 'bg'), ('muted', 'surface'), ('muted', 'chip'), ('on-ink', 'ink'),
                              ('danger', 'surface'), ('danger-ink', 'bg'), ('ok-ink', 'bg'), ('ok', 'surface'), ('warn', 'bg'), ('on-ink', 'danger')):
            self.assertGreaterEqual(contrast(base[words], base[ground]), 4.5, (words, ground))
        self.assertGreaterEqual(contrast(base['edge'], base['bg']), 3, 'the edge of a field or a button can be seen')
        # --faint stays for lines and dots only: no rule on the portal pages writes words in it.
        for name in ('styles.css', 'dawn.css', 'home.css', 'site.css', 'gate.css', 'inner.css', 'manage.css', 'tail.css'):
            for selector, body in rules((DIST / name).read_text()).items():
                if 'color:var(--faint)' in body.replace(' ', ''):
                    self.fail(f'{name}: {selector} writes text in --faint')


if __name__ == '__main__':
    unittest.main()
