from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from identity.directory import DirectoryError
from identity.projection import epoch, refresh, request_refresh, status
from identity.worker import collect, serve
import test_http_permissions as fixtures


class PublisherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'accounts.sqlite'
        self.directory = fixtures.DirectoryFixture()
        refresh(self.path, self.directory.users(), self.directory.applications(), now=100)

    def rows(self, sql):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()

    def test_blocked_read_cannot_ack_later_requests_or_be_overtaken(self):
        entered, release, reread, stop = (threading.Event() for _ in range(4))
        read = self.directory.users
        def delayed():
            result = read()
            if not entered.is_set():
                entered.set()
                release.wait(5)
            else:
                reread.set()
            return result
        self.directory.users = Mock(side_effect=delayed)
        worker = threading.Thread(target=serve, args=(self.path, self.directory, stop),
                                  kwargs={'poll': 0.01, 'interval': 600})
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            other = threading.Event()
            other.set()
            with self.assertRaises(BlockingIOError):
                serve(self.path, self.directory, other)
            self.directory.members[3]['is_active'] = False
            for _ in range(3):
                self.assertTrue(request_refresh(self.path, wait=0))
            self.assertFalse(request_refresh(self.path, wait=0.01))
            self.assertEqual(self.rows('SELECT count(*) FROM projection_requests'), [(4,)])
            release.set()
            self.assertTrue(reread.wait(5))
        finally:
            release.set()
            stop.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.directory.users.call_count, 2)
        self.assertEqual(self.rows('SELECT count(*) FROM projection_requests'), [(0,)])
        self.assertEqual(self.rows("SELECT enabled FROM accounts WHERE id='id3'"), [(0,)])

    def test_wait_for_new_round_and_periodic_fallback(self):
        stop, again = threading.Event(), threading.Event()
        read = self.directory.users
        def periodic():
            if self.directory.users.call_count >= 3:
                again.set()
            return read()
        self.directory.users = Mock(side_effect=periodic)
        worker = threading.Thread(target=serve, args=(self.path, self.directory, stop),
                                  kwargs={'poll': 0.01, 'interval': 0.1})
        worker.start()
        try:
            self.assertTrue(request_refresh(self.path, wait=5))
            self.assertTrue(status(self.path)['fresh'])
            self.assertTrue(again.wait(5))
        finally:
            stop.set()
            worker.join(5)

    def test_age_includes_directory_time_and_failure_never_renews(self):
        with patch('identity.worker.time.time', return_value=110) as clock:
            def slow_catalog():
                clock.return_value += 8
                return self.directory.apps
            self.directory.applications = slow_catalog
            collect(self.path, self.directory, 0)
            self.assertEqual(status(self.path), {'collected_at_ms': 110000, 'published_at_ms': 118000,
                                                 'age_ms': 8000, 'fresh': True})
            self.assertTrue(request_refresh(self.path, wait=0))
            with patch.object(self.directory, 'users', side_effect=DirectoryError('timeout')):
                with self.assertRaises(DirectoryError):
                    collect(self.path, self.directory, 1)
            clock.return_value = 171
            self.assertFalse(status(self.path)['fresh'])
            self.assertEqual(status(self.path)['published_at_ms'], 118000)
            self.assertEqual(self.rows('SELECT id FROM projection_requests'), [(1,)])

    def test_expired_write_rolls_back_data_queue_and_clock_together(self):
        self.directory.members[3]['is_active'] = False
        self.assertTrue(request_refresh(self.path, wait=0))
        with patch('identity.projection.time.time', return_value=202), self.assertRaises(TimeoutError):
            refresh(self.path, self.directory.users(), self.directory.applications(), collected_at=140, through=1)
        self.assertEqual(status(self.path)['collected_at_ms'], 100000)
        self.assertEqual(self.rows("SELECT enabled FROM accounts WHERE id='id3'"), [(1,)])
        self.assertEqual(self.rows('SELECT id FROM projection_requests'), [(1,)])
        collect(self.path, self.directory, 1)
        self.assertEqual(self.rows("SELECT enabled FROM accounts WHERE id='id3'"), [(0,)])
        self.assertEqual(self.rows('SELECT id FROM projection_requests'), [])

    def test_regrant_before_collection_does_not_cancel_queued_revocation(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            for pk in (2, 3):
                for app in ('mission', 'amax'):
                    key = str(pk) + app
                    db.execute("INSERT INTO login_sessions_v2 VALUES(?,?,'fixture','member',0,0,99)",
                               (key, 'id'+str(pk)))
                    db.execute("INSERT INTO identity_session_scopes VALUES(?,?,?)",
                               (key, app, epoch(self.directory.user(pk))))
        for number, (scope, expected) in enumerate([
                ({'revoke_user': 'id3', 'revoke_app': 'mission'}, ['2amax', '2mission', '3amax']),
                ({'revoke_app': 'amax'}, ['2mission']),
                ({'revoke_user': 'id2'}, [])], 1):
            self.assertTrue(request_refresh(self.path, **scope, wait=0))
            self.assertTrue(request_refresh(self.path, wait=0))
            collect(self.path, self.directory, number*2)
            for table in ('login_sessions_v2', 'identity_session_scopes'):
                self.assertEqual(self.rows(f'SELECT token_hash FROM {table} ORDER BY 1'), [(k,) for k in expected])

    def test_missing_database_does_not_create_an_empty_view(self):
        missing = self.path.with_name('missing.sqlite')
        self.assertFalse(request_refresh(missing))
        self.assertFalse(status(missing)['fresh'])
        self.assertFalse(missing.exists())


class PublisherHttpTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_pending_revocations_are_not_reported_as_synchronized(self):
        self.login(1)
        publish = self.app.extensions['publish'] = Mock(return_value=False)
        self.post('/manage/grant', user_pk='3', action='deny', app_id='mission')
        publish.assert_called_once_with(revoke_user='id3', revoke_app='mission')
        page = self.client.get('/manage')
        self.assertIn('业务平台尚未同步', page.text)
        self.assertNotIn('服务访问规则已更新', page.text)
        self.post('/manage/account', user_pk='3', enabled='false')
        publish.assert_called_with(revoke_user='id3')
        self.post('/manage/application', app_id='amax', name='Compute', url='https://compute.example')
        publish.assert_called_with(revoke_app='amax')
        self.post('/manage/roles', user_pk='2', amax_role='member')
        self.assertIn('业务平台尚未同步', self.client.get('/manage').text)

    def test_logout_pending_still_clears_local_session(self):
        self.login(3)
        self.app.extensions['publish'] = Mock(return_value=False)
        with patch.object(self.directory, 'pages', return_value=[], create=True):
            self.assertIn('还有站点没退出', self.post('/account/logout-all').text)
        self.assertEqual(self.client.get('/account').status_code, 401)

    def test_cli_requires_completed_publication_after_ldap(self):
        publish = self.app.extensions['publish'] = Mock(side_effect=[False, True])
        def authenticated(*args):
            self.directory.members[2]['password_change_date'] = 'updated'
            return True
        with patch('identity.client_login.ldap_authenticate', side_effect=authenticated):
            for expected in (503, 200):
                response = self.client.post('/internal/clients/amax/login',
                    json={'username': 'member2', 'password': 'synthetic-password'},
                    headers={'Authorization': 'Bearer synthetic-cli'})
                self.assertEqual(response.status_code, expected)
                if expected == 503:
                    self.assertNotIn('id', response.json)
                else:
                    self.assertEqual(response.json, {'id': 'id2', 'epoch': 'updated:0'})
        self.assertEqual(publish.call_count, 2)

    def test_web_change_reaches_real_queue_without_a_foreground_collection(self):
        config = self.app.extensions['portal_config']
        self.app = fixtures.create_app(config, self.directory)
        self.client = self.app.test_client()
        self.login(1)
        path = config['projection']
        collect(path, self.directory, 0)
        with patch('identity.app.request_refresh', side_effect=lambda p, **kw: request_refresh(p, wait=0.01, **kw)), \
                patch.object(self.directory, 'users', side_effect=AssertionError('foreground collection')):
            response = self.post('/manage/grant', user_pk='3', action='deny', app_id='mission')
            self.assertEqual(response.status_code, 302)
        self.assertIn('业务平台尚未同步', self.client.get('/manage').text)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('SELECT * FROM projection_requests').fetchall(), [(1, 'id3', 'mission')])
            collect(path, self.directory, 1)
            self.assertEqual(db.execute("SELECT allowed FROM identity_access WHERE user_id='id3' AND app_id='mission'").fetchone(), (0,))
            self.assertEqual(db.execute('SELECT * FROM projection_requests').fetchall(), [])

    def test_health_is_liveness_plus_non_personal_timing(self):
        self.assertFalse(self.client.get('/healthz').json['projection']['fresh'])
        self.app.extensions['publish']()
        info = self.client.get('/healthz').json['projection']
        self.assertEqual(set(info), {'collected_at_ms', 'published_at_ms', 'age_ms', 'fresh'})
        self.assertTrue(info['fresh'])
