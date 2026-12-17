"""One pass menu on every page: the same two logout items with the same wording, one role label, and the small home
helpers (?left notice, ⌘K hint). dist/index.html is static, so its copy of the menu is checked against the template."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

import test_http_permissions as fixtures
from test_network import FakeNetwork

DIST = Path(__file__).resolve().parent.parent / 'dist'
LOCAL = '只退出门户，其他网站已有的登录不受影响'
EVERYWHERE = '所有设备、所有浏览器上的全部网站都会退出'
CONFIRM = '退出全部网站？' + EVERYWHERE + '，需要重新登录。媒体客户端按授权和账号状态继续处理。'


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
        members[2]['attributes']['portal'].update(headscale_user_id='202', grants={'network': {'state': 'allow'}})
        # A site administrator without personal Tail access (W12), and a network administrator.
        members[3]['attributes']['portal'].update(portal_admin=True)
        members[4] = {**members[3], 'pk': 4, 'username': 'member4', 'name': 'Member 4',
                      'attributes': {'portal': {**members[3]['attributes']['portal'], 'id': 'id4', 'portal_admin': False, 'network_admin': True}}}

    def page(self, pk, path):
        self.login(pk)
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return response.text

    def test_every_page_offers_both_logout_items_with_the_same_wording(self):
        expected = {('/auth/logout', '退出本站' + LOCAL, None), ('/account/logout-all', '退出全部网站' + EVERYWHERE, CONFIRM)}
        for pk, path, copies in [(2, '/account', 2), (1, '/manage', 1), (2, '/network', 1), (4, '/manage/network', 1)]:
            buttons = [b for b in parse(self.page(pk, path)).found if b[0] in ('/auth/logout', '/account/logout-all')]
            self.assertEqual(set(buttons), expected, path)
            self.assertEqual(len(buttons), 2 * copies, path)
        home = parse((DIST / 'index.html').read_text())
        # The real-name dialog's own 「不是你？退出」 (W07) is checked in test_gate.
        self.assertEqual({b for b in home.found if b[0] in ('/auth/logout', '/account/logout-all') and b[1] != '退出'}, expected)

    def test_logout_all_says_it_signs_out_every_device_and_browser(self):
        sources = [(DIST / 'index.html').read_text(), self.page(2, '/account'), self.page(2, '/network')]
        for text in sources:
            self.assertIn(CONFIRM, text)
            for old in ('仅这个浏览器', '退出全部网站会话', '>退出登录<', '所有设备重新登录'):
                self.assertNotIn(old, text)

    def test_tail_gets_the_dark_menu_and_the_palette(self):
        text = self.page(2, '/network')
        self.assertIn('menu dark', parse(text).classes)
        self.assertIn('data-palette', text)
        self.assertLess(text.index('/shell.js'), text.index('/tail.js'))

    def test_role_label_comes_from_one_place(self):
        for pk in (1, 2, 3, 4):
            self.login(pk)
            label = self.client.get('/api/me').get_json()['user']['role_label']
            account = self.client.get('/account').text
            self.assertIn(f'<span>身份</span><span>{label}</span>', account)
            self.assertIn(f'· 门户 · {label}</span>', account)
        script = (DIST / 'app.js').read_text()
        self.assertNotIn('role_label ||', script)
        self.assertEqual(script.count('${user.role_label}'), 2)

    def test_site_admin_without_tail_access_is_never_sent_to_the_network_pages(self):
        self.login(3)
        me = self.client.get('/api/me').get_json()
        network = next(app for app in me['apps'] if app['id'] == 'network')
        self.assertFalse(network['access']['allowed'])
        self.assertFalse(me['user']['network_manager'])
        for path in ('/account', '/manage'):
            links = parse(self.client.get(path).text).links
            self.assertFalse([link for link in links if link.startswith(('/network', '/manage/network'))], path)
        # The home cards and ⌘K use this same rule.
        self.assertIn("const canEnter = (app, user) => app.access.allowed || app.access.state === 'legacy' || (app.id === 'network' && !!user?.network_manager);",
                      (DIST / 'shell.js').read_text())

    def test_left_notice_only_names_known_sites_from_our_own_list(self):
        script = (DIST / 'app.js').read_text()
        body = script[script.index('function leftNotice'):script.index('function failed')]
        self.assertIn("const LEFT = ['amax', 'mission'];", script)
        self.assertIn("LEFT.includes(id) && apps.find(item => item.id === id)", body)
        self.assertIn('history.replaceState', body)
        self.assertNotIn('innerHTML', body)
        self.assertEqual(re.findall(r'textContent = (.+);', body), ['`已退出 ${name} · 其他网站仍保持登录`'])
        self.assertIn('<p class="left-notice" id="left-notice" role="status" hidden></p>', (DIST / 'index.html').read_text())

    def test_hotkey_hint_recognises_every_apple_platform_name(self):
        self.assertIn("/mac|iphone|ipad/i.test(", (DIST / 'shell.js').read_text())


if __name__ == '__main__':
    unittest.main()
