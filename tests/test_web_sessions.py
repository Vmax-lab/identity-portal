"""Browser sign-out, using real SQLite and synthetic, already-verified OIDC claims."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
import secrets
import sqlite3
import time
import unittest
from unittest.mock import patch

from identity import web_sessions as web
import test_http_permissions as fixtures


class WebSessionTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.config = self.app.extensions['portal_config']
        self.config['one_sign_out'] = True
        self.path = self.config['projection']
        self.store = self.app.extensions['workflow']
        self.publish = self.app.extensions['publish']
        self.publish()
        self.oidc = self.app.extensions['authlib.integrations.flask_client'].identity

    def callback(self, sid='first-browser', pk=2, *, client=None, **claims):
        info = dict(portal_pk=pk, team_id=f'id{pk}', sid=sid, auth_time=int(time.time()))
        info.update(claims)
        token = {'userinfo': info, 'id_token': 'unused-id-token', 'access_token': 'unused-access-token'}
        with patch.object(self.oidc, 'authorize_access_token', return_value=token):
            return (client or self.client).get('/auth/callback')

    def cookie(self, name='sid', client=None):
        with (client or self.client).session_transaction() as cookie:
            return cookie.get(name)

    def logout(self, client=None, **data):
        client = client or self.client
        return client.post('/auth/logout', data={'csrf': self.cookie('csrf', client), **data})

    def rows(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql, args).fetchall()

    def test_linked_logout_and_public_result(self):
        self.assertEqual(self.callback().location, '/')
        self.assertTrue(self.client.get('/api/me').json.get('logout_together'))
        account = self.client.get('/account').text
        self.assertIn('>退出登录<span>主站、STARGATE 和 Mission 会一起退出。', account)
        self.assertIn('>退出登录</button>', account)
        self.assertNotIn('退出这一次登录', account)
        self.assertEqual(self.client.post('/auth/logout').status_code, 403)
        self.assertIn(self.client.get('/auth/logout').status_code, (404, 405))
        self.assertEqual(self.client.get('/account').status_code, 200)
        reply = self.logout(sid='another-browser', id_token_hint='untrusted')
        self.assertEqual(reply.location, 'https://identity.example/application/o/portal/end-session/?client_id=test')
        page = self.client.get('/signed-out')
        self.assertEqual(page.status_code, 200)
        self.assertIn('<h1 id="state-title">已退出登录</h1>', page.text)
        self.assertIn('主站、STARGATE 和 Mission 已一起退出。其他设备、命令行和正在跑的任务不受影响。', page.text)
        self.assertNotIn('也退出', page.text)
        self.assertEqual(page.headers['Cache-Control'], 'private, no-store')
        self.assertIsNone(self.client.get('/api/me').json['user'])

    def test_result_shows_remaining_login_without_ending_it(self):
        self.callback()
        page = self.client.get('/signed-out?sid=untrusted&next=//outside.invalid')
        self.assertIn('主站还登录着 <strong><bdi>Member 2</bdi></strong>', page.text)
        self.assertIn('也退出', page.text)
        self.assertNotIn('untrusted', page.text)
        self.assertNotIn('outside.invalid', page.text)
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.assertIn('client_id=test', self.logout().location)
        self.assertNotIn('也退出', self.client.get('/signed-out').text)

    def business(self, app, sid='first-browser', pk=2, *, cli=False):
        """Model the two apps' existing login and scope, plus the proposed web binding."""
        key, now = secrets.token_hex(32), web.now_ms()
        with web.connection(self.path, write=True) as db:
            if not cli and not web.can_issue(db, web.digest(sid), now // 1000, now):
                return None
            db.execute("""INSERT INTO login_sessions_v2
                          SELECT ?,id,username,role,?,?,? FROM accounts WHERE id=?""",
                       (key, now, now, now+60000, f'id{pk}'))
            db.execute('INSERT INTO identity_session_scopes SELECT ?,?,epoch FROM identity_users WHERE id=?',
                       (key, app, f'id{pk}'))
            if not cli:
                db.execute('INSERT INTO web_logins VALUES(?,?,?,NULL)', (app, key, web.digest(sid)))
        return key

    def live(self):
        return {key for key, in self.rows('SELECT token_hash FROM login_sessions_v2')}

    def peer_logout(self, app, key):
        with web.connection(self.path, write=True) as db:
            sid_hash, = db.execute("""SELECT w.sid_hash FROM web_logins w
                                     JOIN identity_session_scopes s ON s.token_hash=w.session_key AND s.app_id=w.app_id
                                     JOIN login_sessions_v2 l USING(token_hash)
                                     WHERE w.app_id=? AND w.session_key=? AND l.expires_at>?""",
                                   (app, key, web.now_ms())).fetchone()
            web.end_login(db, sid_hash, web.now_ms())

    def test_each_site_only_ends_one_login(self):
        for app in ('www', 'amax', 'mission'):
            with self.subTest(app=app):
                other = self.app.test_client()
                sid = 'browser-' + app
                self.callback(sid)
                self.callback('independent-' + app, client=other)
                wanted = {name: self.business(name, sid) for name in ('amax', 'mission')}
                for name in wanted:
                    self.business(name, 'independent-' + app)
                    self.business(name, cli=True)
                    self.business(name, 'another-account-' + app, 3)
                keep = self.live() - set(wanted.values())
                old = self.cookie()
                self.assertTrue(self.store.has_session(old))
                if app == 'www':
                    self.assertIn('client_id=test', self.logout().location)
                else:
                    self.peer_logout(app, wanted[app])
                self.assertEqual(self.live(), keep)
                self.assertEqual({key for key, in self.rows('SELECT token_hash FROM identity_session_scopes')}, keep)
                self.assertIsNone(self.store.session(old))
                self.assertFalse(self.store.has_session(old))
                self.assertEqual(self.client.get('/app.js').status_code, 401)
                self.assertEqual(self.client.get('/account').status_code, 401)
                self.assertEqual(other.get('/account').status_code, 200)
                with other.get('/app.js') as asset:
                    self.assertEqual(asset.status_code, 200)
                self.assertIsNone(self.business('mission', sid))

    def test_rollout_and_legacy_are_local_only(self):
        for flag in (None, False, 'true', 1):
            self.config['one_sign_out'] = flag
            self.callback()
            self.assertFalse(self.client.get('/api/me').json['logout_together'])
            self.assertIn('只退出主站', self.client.get('/account').text)
            peer = self.business('mission')
            self.assertEqual(self.logout().location, '/')
            self.assertIn(peer, self.live())
            self.assertIsNone(self.client.get('/api/me').json['user'])
            self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))
        self.config['one_sign_out'] = True
        self.login(2)
        self.assertFalse(self.client.get('/api/me').json['logout_together'])
        self.assertEqual(self.logout(sid='first-browser').location, '/')
        self.assertIn(peer, self.live())
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))

    def test_relogin_and_account_change(self):
        self.callback()
        previous = self.cookie()
        first = self.business('amax')
        second = self.business('mission', 'second-browser', 3)
        self.callback()
        self.assertIsNotNone(self.store.session(previous))
        self.assertEqual(self.live(), {first, second})
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))
        self.callback('second-browser', 3)
        self.assertIsNone(self.store.session(previous))
        self.assertEqual(self.live(), {second})
        self.assertEqual(self.client.get('/api/me').json['user']['name'], 'Member 3')
        self.assertIsNone(self.business('mission'))
        self.assertIsNotNone(self.business('mission', 'second-browser', 3))

    def test_duplicate_callback_does_not_strand_an_inflight_sign_out(self):
        self.callback()
        self.business('mission')
        key = self.cookie()
        expiry = self.store.session(key)['expires']
        # The user submitted a sign-out with this key. A silent callback for
        # that very same login happens to acquire the shared writer first.
        with patch.object(web, 'now_ms', return_value=web.now_ms()+10000):
            self.assertEqual(self.callback().location, '/')
        self.assertTrue(key == self.cookie())
        self.assertEqual(self.store.session(key)['expires'], expiry)
        self.assertTrue(self.store.sign_out(key, together=True))
        self.assertFalse(self.live())
        self.assertEqual(self.client.get('/account').status_code, 401)

    def test_same_provider_login_cannot_cross_identity_or_epoch(self):
        self.callback()
        old = self.cookie()
        for pk, version in ((3, self.store.session(old)['token']['identity_epoch']), (2, 'different')):
            self.assertIsNone(self.store.sign_in(pk, version, web.digest('first-browser'), int(time.time()),
                                                old, together=True))
        self.assertIsNotNone(self.store.session(old))

    def test_before_switch_changing_account_does_not_sign_out_peers(self):
        self.config.pop('one_sign_out')
        self.callback()
        first = self.business('amax')
        self.callback('new-browser', 3)
        self.assertEqual(self.live(), {first})
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))
        self.assertEqual(self.client.get('/api/me').json['user']['name'], 'Member 3')

    def test_no_raw_claims_or_provider_tokens_persist(self):
        reply = self.callback()
        key = self.cookie()
        with self.store.connect() as db:
            rows = db.execute('SELECT id,token FROM sessions').fetchall()
        private = [tuple(row) for row in rows]
        links = self.rows('SELECT * FROM web_logins')
        self.assertEqual(links[0][:3], ('www', web.digest(key), web.digest('first-browser')))
        self.assertEqual(private[0][0], web.digest(key))
        for value in ('first-browser', 'unused-id-token', 'unused-access-token'):
            self.assertNotIn(value, str((private, links, reply.headers, self.client.get('/api/me').json)))
            with self.client.session_transaction() as cookie:
                self.assertNotIn(value, str(dict(cookie)))
        self.assertNotIn(key, str((links, private)))

    def test_ended_callback_touches_marker_and_retries_once(self):
        self.callback()
        self.logout()
        with self.client.session_transaction() as cookie:
            cookie['after_login'] = '/account?from=mission'
        with web.connection(self.path, write=True) as db:
            db.execute('UPDATE ended_web_logins SET last_seen_at=1')
        with patch.object(self.oidc, 'authorize_redirect', return_value=('', 302)) as ask:
            self.assertEqual(self.callback().status_code, 302)
            ask.assert_called_once_with('http://localhost/auth/callback', prompt='login')
            self.assertIsNone(self.cookie())
            first, = self.rows('SELECT last_seen_at FROM ended_web_logins')[0]
            self.assertGreater(first, 1)
            with patch.object(web, 'now_ms', return_value=first+500):
                failure = self.callback()
            self.assertEqual(failure.status_code, 400)
            self.assertIn('重新登录', failure.text)
            self.assertNotIn('first-browser', failure.text)
            self.assertEqual(ask.call_count, 1)
            self.assertEqual(self.rows('SELECT last_seen_at FROM ended_web_logins'), [(first+500,)])
        self.assertFalse(self.rows('SELECT * FROM web_logins'))
        self.assertIsNone(self.cookie())
        self.assertEqual(self.callback('fresh-session').location, '/account?from=mission')

    def test_marker_collection_cannot_reopen_an_old_authentication(self):
        start = int(time.time())
        with patch.object(web, 'now_ms', return_value=start*1000):
            self.callback(auth_time=start)
            self.logout()
        limit = (start+web.LIFETIME+web.CLOCK_SKEW)*1000
        with web.connection(self.path, write=True) as db:
            web.prune(db, limit-1)
            self.assertEqual(db.execute('SELECT count(*) FROM ended_web_logins').fetchone()[0], 1)
            web.prune(db, limit)
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))
        with patch.object(web, 'now_ms', return_value=limit), \
                patch.object(self.oidc, 'authorize_redirect', return_value=('', 302)) as ask:
            self.callback(auth_time=start+web.CLOCK_SKEW, iat=limit//1000)
            self.assertIsNone(self.cookie())
            ask.assert_called_once_with('http://localhost/auth/callback', prompt='login')
            self.assertEqual(self.callback('fresh-login', auth_time=limit//1000).location, '/')
            self.assertTrue(self.cookie())

    def test_no_unverified_or_unlinked_fallback(self):
        claims = dict(portal_pk=2, team_id='id2', sid='login', auth_time=int(time.time()))
        with patch.object(self.oidc, 'authorize_access_token', return_value={'userinfo': claims}):
            self.assertEqual(self.client.get('/auth/callback').status_code, 403)
        for sid, when in [(None, 1), (' ', 1), (42, 1), ('login', True), ('login', None), ('login', 'now')]:
            self.assertEqual(self.callback(sid, auth_time=when).status_code, 403)
        with patch.object(self.oidc, 'authorize_redirect', return_value=('', 302)) as ask:
            self.callback(auth_time=int(time.time())+web.CLOCK_SKEW+5)
            ask.assert_called_once()
        self.assertFalse(self.rows('SELECT * FROM web_logins'))
        self.assertIsNone(self.cookie())

    def test_writer_contention_and_abort_leave_every_login_intact(self):
        self.callback()
        key = self.cookie()
        peers = {self.business(app) for app in ('mission', 'amax')}
        with web.connection(self.path, write=True) as db:
            locked = self.logout()
            db.execute("""CREATE TRIGGER broken BEFORE DELETE ON web_logins
                          BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        for response in (locked, self.logout()):
            self.assertEqual(response.status_code, 503)
            self.assertIn('暂时无法退出，请稍后再试', response.text)
            self.assertNotIn('已退出', response.text)
            self.assertNotIn('synthetic failure', response.text)
            self.assertIsNone(response.location)
        self.assertEqual(self.cookie(), key)
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.assertEqual(self.live(), peers)
        self.assertEqual(self.rows('SELECT count(*) FROM identity_session_scopes'), [(2,)])
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))

    def test_failed_private_insert_rolls_back_account_switch(self):
        self.callback()
        first = self.business('amax')
        old = self.cookie()
        with self.store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER broken BEFORE INSERT ON sessions
                          BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        self.assertEqual(self.callback('second-browser', 3).status_code, 503)
        self.assertEqual(self.cookie(), old)
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.assertEqual(self.live(), {first})
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))

    def test_missing_shared_database_is_not_a_local_sign_in_or_out(self):
        self.callback()
        old = self.cookie()
        missing = self.path + '.missing'
        with patch.object(self.store, 'projection', missing):
            for url in ('/account', '/api/me', '/app.js', '/signed-out'):
                self.assertEqual(self.client.get(url).status_code, 503, url)
            self.assertEqual(self.logout().status_code, 503)
            self.assertEqual(self.callback().status_code, 503)
            self.assertEqual(self.cookie(), old)
            self.assertFalse(Path(missing).exists())
        self.assertEqual(self.client.get('/account').status_code, 200)

    def test_failed_shared_commit_leaves_only_an_unusable_private_insert(self):
        self.callback()
        old, peer = self.cookie(), self.business('mission')
        connect = web.connection

        @contextmanager
        def no_commit(path, *, write=False):
            with connect(path, write=write) as db:
                if write:
                    db.set_authorizer(lambda op, arg, *_: sqlite3.SQLITE_DENY
                                      if op == sqlite3.SQLITE_TRANSACTION and arg == 'COMMIT' else sqlite3.SQLITE_OK)
                yield db

        with patch.object(web, 'connection', no_commit), \
                patch.object(self.store, 'create_session', wraps=self.store.create_session) as created:
            self.assertEqual(self.callback('second-browser', 3).status_code, 503)
            uncommitted = created.call_args.kwargs['local_id']
        self.assertEqual(self.cookie(), old)
        self.assertIsNone(self.store.session(uncommitted))
        self.assertFalse(self.store.has_session(uncommitted))
        self.assertTrue(self.store.session(old))
        self.assertEqual(self.live(), {peer})
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))

    def test_renewal_and_late_callback_serialized_with_logout(self):
        self.callback()
        key = self.business('mission')
        token = self.cookie()
        connect = sqlite3.connect
        trying = Event()

        def observe_begin(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(lambda stmt: trying.set() if stmt == 'BEGIN IMMEDIATE' else None)
            return db

        # Hold the first writer until the competing transaction has actually
        # started BEGIN IMMEDIATE. No timing sleeps or simulated lock errors.
        with ThreadPoolExecutor(max_workers=1) as pool:
            with web.connection(self.path, write=True) as db, patch.object(sqlite3, 'connect', observe_begin):
                db.execute('UPDATE login_sessions_v2 SET expires_at=? WHERE token_hash=?', (web.now_ms()+120000, key))
                logout = pool.submit(self.store.sign_out, token, together=True)
                self.assertTrue(trying.wait(3))
                self.assertFalse(logout.done())
            self.assertTrue(logout.result())
        self.assertFalse(self.live())
        self.assertIsNone(self.store.session(token))

        # Reverse order. Only after sign-out commits may the callback check
        # the provider login. An UPDATE from an earlier request cannot revive it.
        self.callback('later')
        key = self.business('amax', 'later')
        trying.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with web.connection(self.path, write=True) as db, patch.object(sqlite3, 'connect', observe_begin):
                web.end_login(db, web.digest('later'), web.now_ms())
                callback = pool.submit(self.store.sign_in, 2, 'epoch', web.digest('later'), int(time.time()),
                                       None, together=True)
                self.assertTrue(trying.wait(3))
                self.assertFalse(callback.done())
            self.assertIsNone(callback.result())
        with web.connection(self.path, write=True) as db:
            self.assertEqual(db.execute('UPDATE login_sessions_v2 SET expires_at=? WHERE token_hash=?',
                                        (web.now_ms()+120000, key)).rowcount, 0)
        self.assertFalse(self.live())
        self.assertFalse(self.rows('SELECT * FROM web_logins'))

    def test_publisher_collects_expired_and_orphan_links_but_keeps_renewals(self):
        self.callback()
        gone, expired, renewed = [self.business('mission') for _ in range(3)]
        cli = self.business('mission', cli=True)
        with web.connection(self.path, write=True) as db:
            db.execute('DELETE FROM login_sessions_v2 WHERE token_hash=?', (gone,))
            db.execute('UPDATE login_sessions_v2 SET expires_at=1 WHERE token_hash IN (?,?)', (expired, renewed))
            db.execute('UPDATE login_sessions_v2 SET expires_at=? WHERE token_hash=?', (web.now_ms()+120000, renewed))
            db.execute("UPDATE web_logins SET expires_at=1 WHERE app_id='www'")
            db.execute("INSERT INTO ended_web_logins VALUES('expired', 1)")
        self.publish()
        self.assertEqual(self.rows('SELECT session_key FROM web_logins'), [(renewed,)])
        self.assertEqual(self.live(), {cli, renewed})
        self.assertEqual(self.rows('SELECT count(*) FROM identity_session_scopes'), [(2,)])
        self.assertFalse(self.rows('SELECT * FROM ended_web_logins'))
        self.assertIsNone(self.store.session(self.cookie()))

    def test_password_disable_grant_and_logout_all_still_apply(self):
        member = self.directory.members[2]
        self.callback()
        self.business('amax')
        self.business('mission')
        self.directory.apps[1]['enabled'] = False
        self.publish()
        self.assertEqual(self.rows('SELECT app_id FROM identity_session_scopes'), [('amax',)])
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.directory.apps[1]['enabled'] = True
        member['password_change_date'] = 'future'
        self.publish()
        self.assertFalse(self.live())
        self.assertEqual(self.client.get('/account').status_code, 401)
        self.callback('new-password')
        self.business('amax', 'new-password')
        member['is_active'] = False
        self.publish()
        self.assertFalse(self.live())
        self.assertEqual(self.client.get('/account').status_code, 401)
        member['is_active'] = True
        self.callback('active')
        other = self.app.test_client()
        self.callback('another-login', client=other)
        self.business('mission', cli=True)
        self.business('amax', 'another-login')
        with patch.object(self.directory, 'pages', return_value=[], create=True):
            result = self.client.post('/account/logout-all', data={'csrf': self.cookie('csrf')})
        self.assertEqual(result.location, '/')
        self.assertEqual(other.get('/account').status_code, 401)
        self.assertFalse(self.live())
