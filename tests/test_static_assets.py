from pathlib import Path
import re
import unittest
from unittest.mock import patch
from urllib.parse import urljoin

from identity.app import MEMBER_ASSETS, PUBLIC_ASSETS
from identity.directory import DirectoryError
import test_http_permissions as fixtures


class StaticAssetTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def sign_in(self):
        self.login(3)
        with self.client.session_transaction() as cookie:
            cookie.permanent = True
            return cookie['sid']

    def test_public_files_never_initialize_or_renew_session(self):
        store = self.app.extensions['workflow']
        for signed_in in (False, True):
            if signed_in:
                self.sign_in()
            with patch.object(store, 'session', side_effect=AssertionError), \
                    patch.object(store, 'has_session', side_effect=AssertionError), \
                    patch.object(self.directory, 'user', side_effect=AssertionError):
                for path in PUBLIC_ASSETS:
                    with self.client.get(path) as response:
                        self.assertEqual(response.status_code, 200, path)
                        self.assertNotIn('Set-Cookie', response.headers)
                        self.assertEqual(response.headers['Cache-Control'], 'public, no-cache')
                        self.assertEqual(response.headers['X-Robots-Tag'], 'noindex')
                        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')

    def test_member_files_require_current_local_session(self):
        store = self.app.extensions['workflow']
        for path in MEMBER_ASSETS:
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 401, path)
                self.assertIn('/gate.css', response.text)
                self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        sid = self.sign_in()
        with patch.object(store, 'session', side_effect=AssertionError), \
                patch.object(self.directory, 'user', side_effect=AssertionError):
            for path in MEMBER_ASSETS:
                with self.client.get(path) as response:
                    self.assertEqual(response.status_code, 200, path)
                    self.assertIn('Cookie', response.vary)
                    self.assertNotIn('Set-Cookie', response.headers)
                    self.assertEqual(response.headers['Cache-Control'], 'private, no-cache')
        with store.connect(write=True) as db:
            db.execute('UPDATE sessions SET expires=0 WHERE id=?', (sid,))
        self.assertEqual(self.client.get('/app.js').status_code, 401)
        store.remove_session(self.sign_in())
        self.assertEqual(self.client.head('/shell.js').status_code, 401)

    def test_home_assets_and_fonts_do_not_query_directory(self):
        self.sign_in()
        root = Path(self.app.static_folder)
        with self.client.get('/') as response:
            paths = set(re.findall(r'(?:src|href|srcset)="(/[^"]+\.(?:woff2|css|js|svg|avif|webp|png))"', response.text))
        for path in list(paths):
            if path.endswith('.css'):
                css = (root / path[1:]).read_text()
                paths.update(urljoin(path, font) for font in re.findall(r'url\(([^)]+\.woff2)\)', css))
        self.assertTrue({'/home.css', '/dawn.css', '/dawn.js', '/shell.js', '/app.js', '/styles.css'} <= paths)
        with patch.object(self.directory, 'user', side_effect=AssertionError), \
                patch.object(self.directory, 'applications', side_effect=AssertionError):
            for path in paths:
                with self.client.get(path + '?v=sample') as response:
                    self.assertEqual(response.status_code, 200, path)

    def test_conditional_get_checks_membership_before_304(self):
        sid = self.sign_in()
        with patch.object(self.directory, 'user', side_effect=AssertionError):
            for path in ('/gate.css', '/home.css'):
                with self.client.head(path) as head:
                    self.assertEqual(head.status_code, 200)
                    headers = {'If-None-Match': head.headers['ETag']}
                with self.client.get(path, headers=headers) as result:
                    self.assertEqual(result.status_code, 304)
                    self.assertNotIn('Set-Cookie', result.headers)
                    self.assertEqual(result.data, b'')
            self.app.extensions['workflow'].remove_session(sid)
            self.assertEqual(self.client.get('/home.css', headers=headers).status_code, 401)

    def test_directory_outage_affects_html_and_api_but_not_ui_files(self):
        self.sign_in()
        with patch.object(self.directory, 'user', side_effect=DirectoryError('offline')) as read:
            for path in ('/gate.css', '/app.js', '/tail.js', '/account.js'):
                with self.client.get(path) as response:
                    self.assertEqual(response.status_code, 200, path)
            read.assert_not_called()
            for path in ('/', '/index.html', '/account', '/manage', '/api/me', '/unknown.js'):
                with self.client.get(path) as response:
                    self.assertEqual(response.status_code, 503, path)
                    self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
            self.assertEqual(read.call_count, 6)

    def test_static_cache_policy_does_not_carry_over_to_html_or_json(self):
        self.sign_in()
        with self.app.app_context():
            for asset, dynamic in (('/gate.js', '/'), ('/app.js', '/api/me')):
                with self.client.get(asset) as response:
                    self.assertNotIn('Set-Cookie', response.headers)
                with self.client.get(dynamic) as response:
                    self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
                    self.assertIn('Set-Cookie', response.headers)

    def test_host_dynamic_session_and_live_directory_checks_still_apply(self):
        self.assertEqual(self.client.get('/gate.js', headers={'Host': 'other.example'}).status_code, 400)
        self.sign_in()
        with self.client.get('/api/me') as response:
            self.assertIn('Set-Cookie', response.headers)
            self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.directory.members[3]['is_active'] = False
        with self.client.get('/index.html') as response:
            self.assertIn('/gate.css', response.text)
            self.assertNotIn('class="lands"', response.text)
        self.assertEqual(self.client.get('/app.js').status_code, 401)
        self.assertIsNone(self.client.get('/api/me').json['user'])
