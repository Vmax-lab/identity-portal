"""The sign-in gate and where people land: the gate says once why it is showing, signing in returns to the page that
was asked for (only a path on this site), the default landing is the entry cards, and an identity the directory could
not confirm is never drawn as a sign-out."""
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
import re
import time
import unittest

from identity.app import PUBLIC_ASSETS, safe_next
from identity.directory import DirectoryError
import test_http_permissions as fixtures

DIST = Path(__file__).resolve().parent.parent / 'dist'
REASON = re.compile(r'<p class="gate-reason" role="status">([^<]*)</p>')
SIGNED_OUT = '已退出主站。其他网站已有的登录不受影响。'
SIGNED_OUT_ALL = '已退出全部网站。所有设备、所有浏览器上的登录都已结束。'
EXPIRED = '登录已失效，请重新登录。'
DISABLED = '这个账号已停用或已删除，暂时登录不了。需要恢复请联系团队管理员。'
FORGOT = '请联系所有者领取重设链接。链接 30 分钟内有效，请勿转发。'


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('src'):
            self.files.append(attrs['src'])
        elif tag == 'link' and attrs.get('rel') == 'stylesheet':
            self.files.append(attrs['href'])


class GateTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def oidc(self):
        return self.app.extensions['authlib.integrations.flask_client'].identity

    def reason(self, path='/'):
        response = self.client.get(path)
        self.assertIn('class="gate"', response.text, path)
        found = REASON.findall(response.text)
        return found[0] if found else None

    def test_next_is_only_ever_a_path_on_this_site(self):
        for value in ('/network', '/manage/network/members', '/account?tab=security', '/'):
            self.assertEqual(safe_next(value), value)
        for value in ('//evil.example', '///evil.example', 'https://evil.example/', 'http:/evil.example', 'evil.example',
                      'javascript:alert(1)', '/\\evil.example', '/\\/evil.example', '\\\\evil.example', '/\t/evil.example',
                      '/\n/evil.example', ' /network', '/net work', '/网络', '/auth/login', '/auth/callback?code=x', '',
                      None, '/' + 'a' * 600):
            self.assertEqual(safe_next(value), '/', repr(value))

    def test_sign_in_returns_to_the_page_asked_for_and_defaults_to_the_entry_cards(self):
        def after_login(query):
            with patch.object(self.oidc(), 'authorize_redirect', return_value=('', 302)):
                self.assertEqual(self.client.get('/auth/login' + query).status_code, 302)
            with self.client.session_transaction() as cookie:
                return cookie['after_login']
        self.assertEqual(after_login(''), '/')
        self.assertEqual(after_login('?' + urlencode({'next': '/network'})), '/network')
        for hostile in ('//evil.example', 'https://evil.example/', '/\\evil.example', '/\t/evil.example'):
            self.assertEqual(after_login('?' + urlencode({'next': hostile})), '/', hostile)
        self.app.extensions['publish']()
        token = {'userinfo': {'portal_pk': 2, 'team_id': 'id2', 'sid': 'test-login',
                              'auth_time': int(time.time())}, 'id_token': 'synthetic'}
        for asked, landing in (('', '/'), ('?' + urlencode({'next': '/manage'}), '/manage')):
            after_login(asked)
            with patch.object(self.oidc(), 'authorize_access_token', return_value=token):
                response = self.client.get('/auth/callback?code=c&state=s')
            self.assertEqual((response.status_code, response.location), (302, landing))

    def test_gate_names_where_signing_in_returns_to(self):
        for path, label in (('/network', 'Tail'), ('/manage/network/members', '网络管理'), ('/manage', '管理'),
                            ('/account', '账号与安全'), ('/somewhere', '刚才打开的页面')):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 401, path)
            self.assertIn('href="/auth/login?' + urlencode({'next': path}).replace('&', '&amp;') + '"', page.text)
            self.assertIn('登录后回到：' + label, page.text)
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertIn('href="/auth/login"', home.text)
        self.assertNotIn('登录后回到', home.text)
        self.assertIn(FORGOT, home.text)

    def test_gate_says_once_why_it_is_showing(self):
        self.assertIsNone(self.reason())
        self.login(2)
        with self.app.extensions['workflow'].connect(write=True) as db:
            db.execute('UPDATE sessions SET expires=0')
        self.assertEqual(self.reason('/account'), EXPIRED)
        self.assertIsNone(self.reason('/account'))
        self.login(2)
        self.directory.members[2]['password_change_date'] = '2026-03-01T00:00:00Z'
        self.assertEqual(self.reason('/network'), EXPIRED)
        self.login(2)
        self.directory.members[2]['is_active'] = False
        self.assertEqual(self.reason(), DISABLED)
        self.assertIsNone(self.reason())
        self.login(3)
        del self.directory.members[3]
        self.assertEqual(self.reason(), DISABLED)

    def test_gate_says_once_that_this_browser_signed_out(self):
        self.login(2)
        self.assertEqual(self.post('/auth/logout').status_code, 302)
        self.assertEqual(self.reason(), SIGNED_OUT)
        self.assertIsNone(self.reason())
        self.login(1)
        with patch.object(self.directory, 'pages', return_value=[], create=True):
            self.assertEqual(self.post('/account/logout-all').location, '/')
        self.assertEqual(self.reason(), SIGNED_OUT_ALL)
        self.assertIsNone(self.reason())
        # The note is short-lived: an old one is dropped instead of being shown days later.
        with self.client.session_transaction() as cookie:
            cookie['gate_note'] = ['signed_out', int(time.time()) - 3600]
        self.assertIsNone(self.reason())

    def test_unconfirmed_identity_is_not_drawn_as_a_sign_out(self):
        self.login(2)
        original = self.directory.user
        def unavailable(pk): raise DirectoryError('目录暂时不可用。', 503)
        self.directory.user = unavailable
        page = self.client.get('/account?tab=security')
        self.assertEqual(page.status_code, 503)
        self.assertIn('身份暂时无法确认', page.text)
        self.assertIn('href="/account?tab=security">重试</a>', page.text)
        self.assertNotIn('href="/auth/login">登录</a>', page.text)
        self.assertNotIn('退出本站', page.text)
        self.directory.user = original
        self.assertEqual(self.client.get('/account').status_code, 200)
        home, script = (DIST / 'index.html').read_text(), (DIST / 'app.js').read_text()
        self.assertIn('<span class="top-unknown" id="top-unknown" hidden>身份暂时无法确认</span>', home)
        self.assertIn("failed('身份暂时无法确认，入口仍可直接进入。')", script)

    def test_expired_session_home_drops_the_entry_cards(self):
        home, script = (DIST / 'index.html').read_text(), (DIST / 'app.js').read_text()
        self.assertIn('id="doors"', home)
        failed = script[script.index('function failed('):]
        failed = failed[:failed.index('\n  }\n') + 4]
        self.assertIn("$('#doors').hidden = true", failed)
        self.assertIn("if (!user) return failed('登录已失效，请重新登录。', true);", script)

    def test_real_name_dialog_offers_a_way_out_and_keeps_the_requirement(self):
        home = (DIST / 'index.html').read_text()
        dialog = home[home.index('<dialog class="rn-dialog"'):home.index('</dialog>')]
        self.assertIn('<form class="rn-out" method="post" action="/auth/logout"><input type="hidden" name="csrf" value="">'
                      '<span>不是你？</span><button type="submit">退出</button></form>', dialog)
        self.assertEqual(len(re.findall(r'<input [^>]*\brequired\b', dialog)), 3)

    def test_error_pages_load_only_files_a_signed_out_visitor_can_fetch(self):
        from authlib.integrations.base_client.errors import MismatchingStateError
        with patch.object(self.oidc(), 'authorize_access_token', side_effect=MismatchingStateError()):
            self.client.get('/auth/callback?code=used&state=old')
            page = self.client.get('/auth/callback?code=used&state=old')
        self.assertEqual(page.status_code, 400)
        parser = Assets()
        parser.feed(page.text)
        self.assertTrue(parser.files)
        for file in parser.files:
            self.assertIn(file, PUBLIC_ASSETS)
            with self.client.get(file) as response:
                self.assertEqual(response.status_code, 200, file)
        self.login(3)
        signed_in = Assets()
        signed_in.feed(self.client.get('/manage').text)
        self.assertIn('/shell.js', signed_in.files)


class TailMenuScopeTests(unittest.TestCase):
    def test_tail_leaves_the_header_and_its_menus_to_the_shared_styles(self):
        css = re.sub(r'/\*.*?\*/', '', (DIST / 'tail.css').read_text(), flags=re.S)
        selectors = [part.strip() for block in re.findall(r'([^{}]+)\{[^{}]*\}', css) for part in block.split(',')]
        self.assertTrue([s for s in selectors if s.startswith('.act-menu')], 'the row menu has its own name')
        self.assertEqual([s for s in selectors if re.search(r'\.(menu|menu-panel|sites-panel|palette|confirm)\b(?!-)', s)], [])


if __name__ == '__main__':
    unittest.main()
