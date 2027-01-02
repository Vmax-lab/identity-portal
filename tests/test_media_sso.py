"""Only synthetic accounts and private temporary databases."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
import re
import secrets
import time
import unittest
from unittest.mock import patch

from identity.agents import confirm_media
from identity.policy import provisioning_revision
from identity.projection import epoch
import test_http_permissions as fixtures


class PortalSSO(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    callback = 'https://media.example/sso/callback'
    headers = {'Authorization': 'Bearer synthetic-agent'}

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        env = patch.dict(os.environ, MEDIA_LEASE_DIR=self.temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.store = self.app.extensions['workflow']
        self.media = self.directory.apps[-1]
        self.user = self.directory.members[1]
        self.attrs = self.user['attributes']['portal']
        self.binding = {'external_id': 'a' * 32, 'revision': provisioning_revision(self.user, self.media),
                        'state': 'applied', 'updated_at': time.time()}
        self.attrs['provisioning'] = {'media': self.binding}
        confirm_media(self.attrs, self.binding, time.time())
        self.login(1)
        self.verifier = secrets.token_urlsafe(32)
        self.begin = dict(challenge=urlsafe_b64encode(sha256(self.verifier.encode()).digest()).decode().rstrip('='),
                          state=secrets.token_urlsafe(32), purpose='home', callback=self.callback)

    def api(self, action, data):
        return self.app.test_client().post('/internal/media/sso/'+action, json=data, headers=self.headers)

    def start(self):
        response = self.api('begin', self.begin)
        self.assertEqual(response.status_code, 200)
        self.tx = response.json['transaction']
        self.url = '/account/media/authorize?transaction='+self.tx

    def issue(self):
        self.start()
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(self.callback, page.text)
        self.assertNotIn('ticket', page.text)
        csrf = re.search('name="csrf" value="([^"]+)"', page.text)[1]
        self.form = dict(transaction=self.tx, csrf=csrf)
        issued = self.client.post('/account/media/authorize', data=self.form, headers={'Origin': 'http://localhost'})
        self.assertEqual(issued.status_code, 200)
        self.assertIn('action="'+self.callback+'"', issued.text)
        self.assertIn('name="state" value="'+self.begin['state']+'"', issued.text)
        self.assertIn('no-store', issued.headers['Cache-Control'])
        self.assertEqual(issued.headers['Referrer-Policy'], 'origin')
        self.assertIn('form-action https://media.example', issued.headers['Content-Security-Policy'])
        self.redeem = dict(transaction=self.tx, verifier=self.verifier,
                           ticket=re.search('name="ticket" value="([^"]+)"', issued.text)[1])

    def test_authorize_only_loads_local_css_and_preserves_both_post_targets(self):
        self.start()
        first = self.client.get(self.url)
        issued = self.client.post('/account/media/authorize', data=dict(transaction=self.tx, csrf='synthetic-csrf'),
                                  headers={'Origin': 'http://localhost'})
        for page, target in [(first, 'http://localhost'), (issued, 'https://media.example')]:
            self.assertEqual(page.status_code, 200)
            nonce = re.search(r'<script nonce="([^"]+)">document.forms\[0\].requestSubmit\(\)</script>', page.text)[1]
            self.assertEqual(page.headers['Content-Security-Policy'],
                             f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'self'; base-uri 'none'; "
                             f"frame-ancestors 'none'; form-action {target}")
            self.assertNotRegex(page.text, r'<style\b|\sstyle=|<script\b[^>]*\bsrc=')
            self.assertRegex(page.text, r'(?s)<noscript>.*<button type="submit">继续</button>.*</noscript>')
            self.assertIn('role="status">正在登录', page.text)
            self.assertEqual(re.findall(r'<link [^>]*href="([^"]+)"', page.text), ['/media.css'])
            self.assertNotRegex(page.text, r'<img|<source|url\(')
            with self.client.get('/media.css') as css:
                self.assertEqual(css.mimetype, 'text/css')
                self.assertNotIn(b'url(', css.data)    # the policy above would refuse pictures and fonts

    def test_pair_ticket_one_winner_and_end_on_local_logout(self):
        self.begin['purpose'] = 'pair'
        self.issue()
        with self.store.connect() as db:
            self.assertNotIn(self.redeem['ticket'], str(tuple(db.execute('SELECT * FROM media_sso').fetchone())))
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.api('redeem', self.redeem), range(2)))
        self.assertEqual(sorted(r.status_code for r in replies), [200, 403])
        data = next(r.json for r in replies if r.status_code == 200)
        self.assertEqual((data['purpose'], data['team_id'], data['external_id']), ('pair', 'id1', 'a'*32))
        ref = dict(login_ref=data['login_ref'])
        self.assertTrue(self.api('status', ref).json['active'])
        with self.client.session_transaction() as session:
            self.store.remove_session(session['sid'])
        self.assertFalse(self.api('status', ref).json['active'])

    def test_agent_only_fixed_callback_and_login_return(self):
        self.assertEqual(self.client.post('/internal/media/sso/begin', json=self.begin).status_code, 403)
        for invalid in [dict(callback=self.callback+'.invalid'), dict(purpose='other'), dict(challenge=''),
                        dict(state=['x']), dict(next='https://other.invalid')]:
            self.assertEqual(self.api('begin', {**self.begin, **invalid}).status_code, 400)
        self.start()
        page = self.app.test_client().get(self.url+'&next=https://other.invalid')
        self.assertEqual(page.status_code, 302)
        self.assertTrue(page.location.startswith('/auth/login?next='))
        self.assertIn(self.tx, page.location)
        self.assertNotIn('other.invalid', page.location)

    def test_login_callback_returns_to_bound_request_or_password_page(self):
        self.start()
        self.app.extensions['publish']()
        oidc = self.app.extensions['authlib.integrations.flask_client'].identity
        for success in (False, True):
            browser = self.app.test_client()
            with patch.object(oidc, 'authorize_redirect', return_value='login'):
                browser.get(self.url, follow_redirects=True)
            claims = dict(portal_pk=1, team_id='id1', sid='browser', auth_time=int(time.time()))
            result = dict(userinfo=claims, id_token='fixture') if success else {}
            with patch.object(oidc, 'authorize_access_token', return_value=result):
                response = browser.get('/auth/callback')
            self.assertEqual(response.location, self.url if success else
                             'https://media.example/web/?password=1&reason=failed')

    def test_proof_expiry_origin_csrf_and_single_issue(self):
        self.issue()
        for bad in [dict(ticket='a'*43), dict(verifier='b'*43), dict(transaction='c'*43)]:
            self.assertEqual(self.api('redeem', {**self.redeem, **bad}).status_code, 403)
        self.assertEqual(self.client.post('/account/media/authorize', data=self.form,
                                          headers={'Origin': 'http://localhost'}).status_code, 403)
        with patch('time.time', return_value=time.time()+31):
            self.assertEqual(self.api('redeem', self.redeem).status_code, 403)
        self.start()
        form = dict(self.form, transaction=self.tx)
        for headers in ({}, {'Origin': 'https://other.invalid'}):
            self.assertEqual(self.client.post('/account/media/authorize', data=form, headers=headers).status_code, 403)
        self.assertEqual(self.client.post('/account/media/authorize', data=dict(form, csrf='bad'),
                                          headers={'Origin': 'http://localhost'}).status_code, 403)
        with patch('time.time', return_value=time.time()+301):
            self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_credential_and_permission_recheck(self):
        self.issue()
        self.user['password_change_date'] = 'another'
        self.assertEqual(self.api('redeem', self.redeem).status_code, 403)
        self.login(1)
        self.issue()
        ref = dict(login_ref=self.api('redeem', self.redeem).json['login_ref'])
        with patch('time.time', return_value=time.time()+95):
            status = self.api('status', ref).json
            self.assertTrue(status['active'])
            self.assertIsNone(status['lease_until'])
        self.attrs['owner'] = False
        self.assertFalse(self.api('status', ref).json['active'])
        self.start()
        self.assertIn('role="alert">当前账号没有观看资格', self.client.get(self.url).text)

    def test_shared_logout_and_expired_lease(self):
        self.app.extensions['publish']()
        sid = self.store.sign_in(1, epoch(self.user), 'fixture', int(time.time()), None, together=True)
        with self.client.session_transaction() as session:
            session['sid'] = sid
        self.issue()
        data = self.api('redeem', self.redeem).json
        self.assertGreater(data['login_expires'], time.time()+86400)
        self.store.sign_out(sid, together=True)
        self.assertFalse(self.api('status', dict(login_ref=data['login_ref'])).json['active'])
        self.login(1)
        self.start()
        with patch('time.time', return_value=time.time()+91):
            self.assertIn('role="alert">正在同步', self.client.get(self.url).text)

    def test_version_change_blocks_exchange_without_signing_out_active_browser(self):
        self.issue()
        data = self.api('redeem', self.redeem).json
        self.issue()
        self.media['revision'] = 'changed'
        self.assertEqual(self.api('redeem', self.redeem).status_code, 403)
        status = self.api('status', dict(login_ref=data['login_ref'])).json
        self.assertTrue(status['active'])
        self.assertIsNone(status['lease_until'])
        self.binding['external_id'] = 'b'*32
        self.assertFalse(self.api('status', dict(login_ref=data['login_ref'])).json['active'])
