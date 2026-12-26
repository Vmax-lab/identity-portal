"""One account menu on every page with a single way to sign out; signing out everywhere is on the account page only. The
same wording wherever they appear, one role label, and the small home
helpers (?left notice, ⌘K hint)."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

import test_http_permissions as fixtures
from identity.app import MEMBER_ASSETS
from test_network import FakeNetwork

DIST = Path(__file__).resolve().parent.parent / 'dist'
LOCAL = '只退出主站，其他网站已有的登录不受影响。'
CONFIRM, SCOPE = '撤销所有设备的登录？', '包括本机。主站、STARGATE、Mission 和两个命令行都要重新登录。Emby、Tail 已接入设备和独立团队账号需分别处理。'


class Buttons(HTMLParser):
    """Collects (form action, button text, data-confirm) for every submit button inside a form."""
    def __init__(self):
        super().__init__()
        self.action = self.button = None
        self.found, self.links, self.classes = [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.action = attrs.get('action')
        elif tag == 'button' and self.action:
            self.button = [self.action, '', attrs.get('data-confirm')]
        elif tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        elif tag == 'details':
            self.classes.append(attrs.get('class', ''))

    def handle_data(self, data):
        if self.button is not None:
            self.button[1] += data

    def handle_endtag(self, tag):
        if tag == 'button' and self.button is not None:
            self.found.append(tuple(self.button))
            self.button = None
        elif tag == 'form':
            self.action = None


def parse(text):
    parser = Buttons()
    parser.feed(text)
    return parser


class PassMenuTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.app.extensions['headscale'] = FakeNetwork()
        members = self.directory.members
        members[2]['attributes']['portal'].update(amax_role='member', headscale_user_id='202', grants={'network': {'state': 'allow'}})
        # A site administrator without personal Tail access (W12), and a network administrator.
        members[3]['attributes']['portal'].update(portal_admin=True)
        members[4] = {**members[3], 'pk': 4, 'username': 'member4', 'name': 'Member 4',
                      'attributes': {'portal': {**members[3]['attributes']['portal'], 'id': 'id4', 'portal_admin': False, 'network_admin': True}}}

    def page(self, pk, path):
        self.login(pk)
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return response.text

    def test_every_menu_has_one_sign_out_and_the_account_page_has_both(self):
        here, plain, everywhere = ('/auth/logout', '退出本站' + LOCAL, None), ('/auth/logout', '退出本站', None), ('/account/logout-all', '撤销所有设备的登录', CONFIRM)
        for pk, path, expected in [(2, '/', [here]), (2, '/account', [here, plain, everywhere]), (1, '/manage', [here]), (2, '/network', [here]), (4, '/manage/network', [here])]:
            buttons = [b for b in parse(self.page(pk, path)).found if b[0] in ('/auth/logout', '/account/logout-all')]
            self.assertEqual(sorted(buttons, key=str), sorted(expected, key=str), path)

    def test_logout_all_says_it_signs_out_every_device_and_browser(self):
        account = self.page(2, '/account')
        self.assertIn(f'data-confirm="{CONFIRM}" data-body="{SCOPE}"', account)
        self.assertEqual(account.count(SCOPE), 2)  # next to the button, and again when it asks
        for text in (self.page(2, '/'), account, self.page(2, '/network')):
            for old in ('仅这个浏览器', '退出全部网站会话', '>退出登录<', '所有设备重新登录'):
                self.assertNotIn(old, text)

    def test_my_devices_is_never_everyones_devices(self):
        for pk, path, own in ((2, '/', '/network'), (2, '/account', '/network'), (3, '/', '/network'), (4, '/account', '/network'), (3, '/manage', '/network')):
            text = self.page(pk, path)
            menu = text[text.index('data-pass-menu'):text.index('</details>', text.index('data-pass-menu'))]
            self.assertIn(f'<a href="{own}">我的设备', menu, pk)
            self.assertEqual('>设备管理</a>' in menu, pk == 4, pk)
            self.assertEqual('>成员管理</a>' in menu, pk in (3, 4), pk)

    def windows(self, text):
        panel = text[text.index('data-pass-menu'):text.index('</nav>', text.index('data-pass-menu'))]
        return [(re.search(r'data-site="(\w+)"', tag).group(1), re.search(r'href="([^"]*)"', tag).group(1), re.search(r'/places/([\w-]+)\.webp', tag).group(1), 'aria-current="page"' in tag)
                for tag in re.findall(r'<a class="place".*?</a>', panel)]

    def test_the_panel_has_a_window_for_each_site_this_person_can_enter(self):
        amax, mission = ('amax', 'https://compute.example', 'orbit', False), ('mission', 'https://mission.example', 'house', False)
        # Tail viewing is available to verified members, including those without enrollment permission.
        self.assertEqual(self.windows(self.page(3, '/')), [('portal', '/', 'home', True), amax, mission, ('network', '/network', 'satellites', False)])
        for path in ('/', '/account'):
            self.assertEqual(self.windows(self.page(2, path)), [('portal', '/', 'home', True), amax, mission, ('network', '/network', 'satellites', False)])
        # Tail is a place of its own on this site, so there it is the one that says 当前.
        self.assertEqual([(site, here) for site, _, _, here in self.windows(self.page(2, '/network'))],
                         [('portal', False), ('amax', False), ('mission', False), ('network', True)])
        self.assertIn('data-count="4"', self.page(2, '/'))
        # A network manager looks after everyone's devices without Tail of their own.
        self.assertIn(('network', '/network', 'satellites', False), self.windows(self.page(4, '/')))
        self.directory.members[3]['attributes']['portal']['grants'] = {'amax': {'state': 'deny'}, 'mission': {'state': 'deny'}}
        text = self.page(3, '/')
        self.assertEqual(self.windows(text), [('portal', '/', 'home', True), ('network', '/network', 'satellites', False)])
        self.assertIn('data-count="2"', text)
        # Emby has its window as soon as it is granted, and only then.
        self.directory.members[2]['attributes']['portal'].update(legacy_media=True)
        self.directory.members[2]['attributes']['portal'].setdefault('grants', {})['media'] = {'state': 'allow', 'revision': 'g1'}
        text = self.page(2, '/account')
        self.assertEqual([(site, view) for site, _, view, _ in self.windows(text)],
                         [('portal', 'home'), ('amax', 'orbit'), ('mission', 'house'), ('network', 'satellites'), ('media', 'screen')])
        self.assertIn('data-count="5"', text)

    def test_a_platform_out_of_service_keeps_its_window_and_leads_to_the_reason(self):
        self.directory.apps[0]['enabled'] = False
        text = self.page(2, '/')
        self.assertIn('<a class="place" href="/account#amax" data-site="amax" data-shut>', text)
        self.assertIn('<b>STARGATE</b><small>暂时停用，查看原因</small>', text)

    def test_every_window_picture_is_there_and_belongs_to_members(self):
        self.assertEqual({path for path in MEMBER_ASSETS if path.startswith('/places/')}, {f'/places/{file.name}' for file in (DIST / 'places').iterdir()})
        self.assertLess(max(file.stat().st_size for file in (DIST / 'places').iterdir()), 30_000)

    def test_tail_gets_the_same_menu_and_the_palette(self):
        text = self.page(2, '/network')
        self.assertIn('<b>Member 2</b> · Tail</span>', text)
        self.assertIn('data-palette', text)
        self.assertLess(text.index('/shell.js'), text.index('/tail.js'))

    def test_role_label_comes_from_one_place(self):
        for pk in (1, 2, 3, 4):
            self.login(pk)
            label = self.client.get('/api/me').get_json()['user']['role_label']
            account = self.client.get('/account').text
            self.assertIn(f'<dt>身份</dt><dd>{label}</dd>', account)
            self.assertIn(f' · {label}</span></p>', account)
            self.assertIn(f' · {label}</span></p>', self.client.get('/').text)

    def test_site_admin_without_enrollment_can_view_but_not_manage_network(self):
        self.login(3)
        me = self.client.get('/api/me').get_json()
        network = next(app for app in me['apps'] if app['id'] == 'network')
        self.assertFalse(network['access']['allowed'])
        self.assertFalse(me['user']['network_manager'])
        for path in ('/', '/account', '/manage'):
            links = parse(self.client.get(path).text).links
            self.assertIn('/network', links)
            self.assertFalse([link for link in links if link.startswith(('/network/new', '/manage/network'))], path)
        self.assertTrue(me['user']['network_viewer'])
        self.assertEqual(self.client.get('/network').status_code, 200)
        for path in ('/network/new', '/manage/network'):
            self.assertEqual(self.client.get(path).status_code, 403, path)

    def test_left_notice_only_names_known_sites_from_our_own_list(self):
        for query, said in (('?left=mission', '已退出 Mission · 其他网站仍保持登录'), ('?left=amax', '已退出 STARGATE · 其他网站仍保持登录'),
                            ('?left=network', None), ('?left=<b>x</b>', None), ('', None)):
            text = self.page(2, '/' + query)
            self.assertEqual(re.findall(r'<p class="note" role="status">([^<]*)</p>', text), [said] if said else [], query)
            self.assertNotIn('<b>x</b>', text)
        self.assertIn("params.delete('left')", (DIST / 'app.js').read_text())

    def test_hotkey_hint_recognises_every_apple_platform_name(self):
        self.assertIn("/mac|iphone|ipad/i.test(", (DIST / 'shell.js').read_text())


if __name__ == '__main__':
    unittest.main()
