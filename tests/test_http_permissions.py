from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock
import sqlite3
import tempfile
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import unittest
from identity.app import create_app
from identity.directory import Directory, DirectoryError
from identity.policy import decision
from identity.projection import epoch


RECOVERY_TOKEN = 'fixture-recovery-token'


def recovery_forms(response):
    class FormParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.forms = []
            self.fields = None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'form' and attrs.get('action') == '/manage/recovery':
                self.fields = {}
                self.forms.append((attrs.get('method'), self.fields))
            elif self.fields is not None and tag == 'input' and attrs.get('name'):
                self.fields[attrs['name']] = attrs.get('value')

        def handle_endtag(self, tag):
            if tag == 'form':
                self.fields = None

    parser = FormParser()
    parser.feed(response.text)
    return parser.forms


class DirectoryFixture:
    def __init__(self):
        self.members = {}
        self.lock = RLock()
        self.calls = []
        for pk, attrs in [(1, {'owner': True}), (2, {'amax_role': 'admin'}), (3, {'manages': ['media']})]:
            self.members[pk] = {'pk': pk, 'username': 'member'+str(pk), 'name': 'Member '+str(pk),
                'is_active': True, 'password_change_date': '2026-01-01T00:00:00Z',
                'attributes': {'portal': {'id': 'id'+str(pk), 'grants': {}, 'realname': {'cohort': '23', 'advisor': '导师', 'name': '成员'}, **attrs}}}
        self.apps = [{'id': 'amax', 'name': 'Compute', 'url': 'https://compute.example', 'mode': 'default', 'enabled': True, 'integrated': True},
                     {'id': 'mission', 'name': 'Mission', 'url': 'https://mission.example', 'enabled': True, 'integrated': True},
                     {'id': 'network', 'name': 'Network', 'url': 'https://network.example', 'access_type': 'devices', 'integrated': False},
                     {'id': 'media', 'name': 'Media', 'url': 'https://media.example', 'mode': 'approval', 'enabled': True, 'integrated': True, 'requires_provisioning': True}]

    def user(self, pk):
        if int(pk) not in self.members:
            raise DirectoryError('not found', 404)
        return deepcopy(self.members[int(pk)])
    def catalog(self): return {'pk': 'catalog', 'attributes': {'applications': self.applications(), 'invitation': {}}}
    def call(self, method, path, *, data=None, params=None):
        self.calls.append((method, path, deepcopy(data)))
        if path.startswith('core/users/'):
            pk = int(path.split('/')[2])
            self.user(pk)
            if method == 'POST' and path.endswith('/recovery/'):
                return {'link': 'https://directory.example/if/flow/portal-recovery/?flow_token=' + RECOVERY_TOKEN}
            if method == 'DELETE':
                del self.members[pk]
                return None
            if method == 'PATCH':
                self.members[pk].update(deepcopy(data))
                return self.user(pk)
        if path == 'core/groups/catalog/' and method == 'PATCH':
            self.apps = deepcopy(data['attributes']['applications'])
            return self.catalog()
        raise AssertionError((method, path))
    def users(self): return deepcopy(list(self.members.values()))
    def applications(self): return deepcopy(self.apps)
    def by_id(self, identity): return next((u for u in self.users() if u['attributes']['portal']['id'] == identity), None)

    update_portal = Directory.update_portal


class HttpPermissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = DirectoryFixture()
        self.app = create_app({'origin': 'http://localhost', 'identity_url': 'https://identity.example',
            'session_secret': 'synthetic-session-secret', 'directory_token': 'test-only', 'client_id': 'test',
            'client_secret': 'test-only', 'media_agent_token': 'synthetic-agent',
            'cli_bridge_key': 'synthetic-cli', 'cli_ldap': {},
            'projection': str(Path(self.temp.name)/'accounts.sqlite'), 'database': str(Path(self.temp.name)/'workflow.sqlite')}, self.directory)
        self.app.testing = True
        # The HTTP fixture runs without the separate production publisher.
        from identity.worker import collect
        def publish(**options):
            collect(self.app.extensions['portal_config']['projection'], self.directory, 0)
            return True
        self.app.extensions['publish'] = publish
        self.client = self.app.test_client()

    def tearDown(self): self.temp.cleanup()

    def login(self, pk):
        user = self.directory.user(pk)
        sid = self.app.extensions['workflow'].create_session(pk, {'identity_epoch': epoch(user)})
        with self.client.session_transaction() as session:
            session.update(sid=sid, csrf='synthetic-csrf')

    def post(self, path, **data):
        return self.client.post(path, data={'csrf': 'synthetic-csrf', **data}, headers={'Origin': 'http://localhost'})

    def test_owner_has_recovery_forms_for_active_portal_accounts(self):
        self.login(1)
        page = self.client.get('/manage')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(recovery_forms(page), [
            ('post', {'csrf': 'synthetic-csrf', 'user_pk': str(pk)}) for pk in (1, 2, 3)
        ])
        self.assertIn('生成恢复链接', page.text)
        self.assertIn('由对方设置新密码', page.text)

    def test_recovery_is_unavailable_to_non_owner_administrators_and_members(self):
        for actor, expected, target in ((2, 403, '3'), (3, 403, '2')):
            with self.subTest(actor=actor):
                self.login(actor)
                page = self.client.get('/manage')
                self.assertEqual(page.status_code, expected)
                self.assertEqual(recovery_forms(page), [])
                self.assertEqual(self.post('/manage/recovery', user_pk=target).status_code, 403)
        self.assertEqual(self.directory.calls, [])

    def test_recovery_excludes_disabled_accounts_and_accounts_without_portal_id(self):
        self.login(1)
        self.directory.members[2]['is_active'] = False
        self.directory.members[3]['attributes']['portal'].pop('id')
        page = self.client.get('/manage')
        self.assertEqual(page.status_code, 200)
        self.assertEqual([fields['user_pk'] for _, fields in recovery_forms(page)], ['1'])
        for pk in ('2', '3'):
            self.assertEqual(self.post('/manage/recovery', user_pk=pk).status_code, 403)
        self.assertEqual(self.directory.calls, [])

    def test_recovery_form_returns_copyable_link_without_persisting_it(self):
        self.login(1)
        page = self.client.get('/manage')
        fields = next(fields for _, fields in recovery_forms(page) if fields['user_pk'] == '3')
        with self.client.session_transaction() as session:
            before = dict(session)
        self.assertEqual(self.client.post('/manage/recovery', data={'user_pk': '3'}).status_code, 403)
        result = self.client.post('/manage/recovery', data=fields, headers={'Origin': 'http://localhost'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.directory.calls, [('POST', 'core/users/3/recovery/', {'token_duration': 'minutes=30'})])
        self.assertIn('https://identity.example/if/flow/portal-recovery/?flow_token=' + RECOVERY_TOKEN, result.text)
        self.assertIn('data-copy="recovery-link"', result.text)
        self.assertIn('链接 30 分钟内有效', result.text)
        self.assertIn('href="/manage">返回成员管理</a>', result.text)
        self.assertNotIn('Location', result.headers)
        self.assertEqual(result.headers['Cache-Control'], 'private, no-store')
        with self.client.session_transaction() as session:
            self.assertEqual(dict(session), before)
        with self.app.extensions['workflow'].connect() as db:
            audit, = db.execute('SELECT operation,target,detail FROM audit').fetchall()
            self.assertEqual(tuple(audit), ('account.recovery', 'id3', '{}'))
            self.assertNotIn(RECOVERY_TOKEN, ''.join(row['token'] for row in db.execute('SELECT token FROM sessions')))

    def test_portal_admin_can_manage_members_but_not_roles_or_other_admins(self):
        self.directory.members[2]['attributes']['portal'].update(amax_role='member', portal_admin=True)
        self.login(2)
        page = self.client.get('/manage')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('/manage/roles', page.text)
        self.assertEqual(recovery_forms(page), [])
        self.assertEqual(self.client.get('/manage/settings').status_code, 200)
        self.assertEqual(self.post('/manage/grant', user_pk='3', app_id='media', action='allow').status_code, 302)
        self.assertEqual(self.post('/manage/grant', user_pk='3', app_id='network', action='allow').status_code, 403)
        self.assertEqual(self.post('/manage/grant', user_pk='2', app_id='media', action='allow').status_code, 403)
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').status_code, 302)
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='true').status_code, 302)
        for key, value in [('amax_role', 'admin'), ('portal_admin', 'true'), ('network_admin', 'true')]:
            self.assertEqual(self.post('/manage/roles', user_pk='3', **{key: value}).status_code, 403)
        for flag in [{'owner': True}, {'network_admin': True}, {'amax_role': 'admin'}, {'portal_admin': True}]:
            self.directory.members[3]['attributes']['portal'] = {'id': 'id3', **flag}
            for path, data in [('/manage/account', {'enabled': 'false'}), ('/manage/account', {'action': 'delete'}),
                               ('/manage/grant', {'app_id': 'amax', 'action': 'deny'}), ('/manage/recovery', {})]:
                self.assertEqual(self.post(path, user_pk='3', **data).status_code, 403, (path, flag))

    def test_owner_assigns_one_role_at_a_time_without_altering_grants(self):
        self.login(1)
        for key, value in [('amax_role', 'admin'), ('network_admin', 'true'), ('portal_admin', 'true')]:
            self.assertEqual(self.post('/manage/roles', user_pk='3', **{key: value}).status_code, 302)
        self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin='false').status_code, 302)
        attrs = self.directory.user(3)['attributes']['portal']
        self.assertEqual(attrs['amax_role'], 'admin')
        self.assertIs(attrs['network_admin'], True)
        self.assertIs(attrs['portal_admin'], False)
        self.assertEqual(attrs['grants'], {})
        self.assertEqual(attrs['session_version'], 1)
        for data in [{'owner':'true'}, {'network_admin':'yes'}, {'portal_admin':'true','network_admin':'true'}]:
            self.assertEqual(self.post('/manage/roles', user_pk='3', **data).status_code, 400)
        self.assertNotIn('owner', self.directory.user(3)['attributes']['portal'])
        with sqlite3.connect(self.app.extensions['portal_config']['projection']) as db:
            self.assertEqual(db.execute("SELECT role FROM accounts WHERE id='id3'").fetchone(), ('admin',))
        self.login(3)
        self.assertEqual(self.client.get('/manage').status_code, 403)

    def test_last_owner_cannot_be_disabled_deleted_or_demoted(self):
        self.directory.members[2]['attributes']['portal'].update(portal_admin=True, network_admin=True)
        self.login(1)
        for data in [{'amax_role':'member'}, {'portal_admin':'false'}, {'network_admin':'false'}, {'owner':'false'}]:
            self.assertEqual(self.post('/manage/roles', user_pk='1', **data).status_code, 400)
        for data in [{'enabled':'false'}, {'action':'delete'}]:
            self.assertEqual(self.post('/manage/account', user_pk='1', **data).status_code, 400)
        self.login(2)
        self.assertEqual(self.post('/manage/account', user_pk='1', enabled='false').status_code, 403)
        self.login(1)
        self.assertEqual(self.client.get('/manage').status_code, 200)
        self.assertEqual(self.post('/manage/recovery', user_pk='1').status_code, 200)

    def test_existing_session_uses_current_directory_permissions(self):
        self.login(2)
        attrs = self.directory.members[2]['attributes']['portal']
        self.assertEqual(self.client.get('/manage').status_code, 403)
        attrs.update(portal_admin=True, network_admin=True)
        self.assertEqual(self.client.get('/manage').status_code, 200)
        self.assertTrue(self.client.get('/api/me').json['user']['network_manager'])
        attrs.update(portal_admin=False, network_admin=False)
        self.assertFalse(self.client.get('/api/me').json['user']['network_manager'])
        self.assertEqual(self.post('/manage/invitation', action='disable').status_code, 403)
        self.assertEqual(self.post('/manage/application', app_id='amax').status_code, 403)
        self.assertEqual(self.post('/manage/network/key', group='1').status_code, 403)
        self.assertEqual(self.client.get('/manage').status_code, 403)
        self.assertEqual(self.directory.calls, [])

    def test_owner_only_fallback_disables_both_delegations_without_rewriting_them(self):
        attrs = self.directory.members[2]['attributes']['portal']
        attrs.update(portal_admin=True, network_admin=True)
        config = dict(self.app.extensions['portal_config'], owner_only=True)
        self.app = create_app(config, self.directory)
        self.client = self.app.test_client()
        self.login(2)
        for path in ['/manage', '/manage/settings', '/manage/network', '/manage/network/members']:
            self.assertEqual(self.client.get(path).status_code, 403)
        self.assertTrue(attrs['network_admin'] and attrs['portal_admin'])
        self.login(1)
        self.assertIn('当前仅所有者能管理', self.client.get('/manage').text)
        self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin='true').status_code, 403)
        self.assertEqual(self.post('/manage/roles', user_pk='3', network_admin='true').status_code, 403)
        self.assertTrue(self.client.get('/api/me').json['user']['network_manager'])
        self.assertEqual(self.post('/manage/recovery', user_pk='1').status_code, 200)

    def test_old_delegation_no_longer_grants_management(self):
        self.login(3)
        self.assertEqual(self.post('/manage/grant', user_pk='2', app_id='amax', action='deny').status_code, 403)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 403)
        self.assertEqual(self.post('/manage/roles', user_pk='2', amax_role='admin').status_code, 403)

    def test_mutation_requires_csrf_and_same_origin(self):
        self.login(1)
        data={'user_pk': '2', 'app_id': 'media', 'action': 'deny'}
        self.assertEqual(self.client.post('/manage/grant', data=data).status_code, 403)
        self.assertEqual(self.client.post('/manage/grant', data={**data, 'csrf': 'synthetic-csrf'}, headers={'Origin': 'https://other.example'}).status_code, 403)

    def test_media_needs_a_grant_and_is_provisioned_once_granted(self):
        env = patch.dict('os.environ', MEDIA_LEASE_DIR=self.temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.login(1)
        application = next(a for a in self.directory.apps if a['id'] == 'media')
        response = self.client.get('/internal/media/desired', headers={'Authorization': 'Bearer synthetic-agent'})
        self.assertNotIn('id2', [u['id'] for u in response.json['users'] if u['allowed']])
        self.assertEqual(self.post('/manage/grant', user_pk='2', app_id='amax', action='allow').status_code, 400)
        self.assertEqual(self.post('/manage/grant', user_pk='2', app_id='media', action='allow').status_code, 302)
        user = self.directory.user(2)
        response = self.client.get('/internal/media/desired', headers={'Authorization': 'Bearer synthetic-agent'})
        wanted = next(u for u in response.json['users'] if u['id'] == 'id2')
        self.assertTrue(wanted['allowed'])
        self.assertEqual(user['attributes']['portal']['grants']['media']['state'], 'allow')
        data={'user_id': 'id2', 'revision': wanted['revision'], 'state': 'applied', 'external_id': 'newmediaid'}
        self.assertEqual(self.client.post('/internal/media/applied', json=data).status_code, 403)
        self.assertEqual(self.client.post('/internal/media/applied', json={**data, 'revision': 'old'}, headers={'Authorization':'Bearer synthetic-agent'}).status_code, 409)
        self.assertEqual(self.client.post('/internal/media/applied', json=data, headers={'Authorization':'Bearer synthetic-agent'}).status_code, 200)
        self.assertTrue(decision(self.directory.user(2), application)['allowed'])
        self.post('/manage/grant', user_pk='2', app_id='media', action='deny')
        self.assertFalse(decision(self.directory.user(2), application)['allowed'])
        self.assertEqual(self.client.post('/internal/media/applied', json=data, headers={'Authorization':'Bearer synthetic-agent'}).status_code, 409)

    def test_deleted_identity_becomes_logged_out_without_a_stale_session(self):
        self.login(2)
        def missing(pk): raise DirectoryError('not found', 404)
        self.directory.user = missing
        response = self.client.get('/api/me')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json['user'])
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)

    def test_directory_outage_does_not_destroy_a_valid_session(self):
        self.login(2)
        original = self.directory.user
        def unavailable(pk): raise DirectoryError('temporarily unavailable', 503)
        self.directory.user = unavailable
        self.assertEqual(self.client.get('/account').status_code, 503)
        self.directory.user = original
        self.assertEqual(self.client.get('/account').status_code, 200)

    def test_password_change_and_account_disable_reject_existing_session(self):
        self.login(2)
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.directory.members[2]['password_change_date'] = '2026-02-01T00:00:00Z'
        self.assertEqual(self.client.get('/account').status_code, 401)
        self.login(2)
        self.directory.members[2]['is_active'] = False
        self.assertEqual(self.client.get('/account').status_code, 401)

    def test_expired_portal_session_logout_still_ends_authentik_session(self):
        self.login(2)
        with self.app.extensions['workflow'].connect() as db:
            db.execute('UPDATE sessions SET expires=0')
        self.assertEqual(self.client.get('/account').status_code, 401)
        self.assertEqual(self.client.post('/auth/logout').status_code, 403)
        response = self.post('/auth/logout')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.startswith('https://identity.example/application/o/portal/end-session/?'))
        self.assertNotIn('post_logout_redirect_uri', parse_qs(urlsplit(response.location).query))
        with self.client.session_transaction() as cookie:
            self.assertNotIn('sid', cookie)
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)

    def test_logout_supplies_stored_id_token_for_registered_return_uri(self):
        store = self.app.extensions['workflow']
        sid = store.create_session(2, {'identity_epoch': epoch(self.directory.user(2)), 'id_token': 'synthetic-id-token'})
        with self.client.session_transaction() as cookie:
            cookie.update(sid=sid, csrf='synthetic-csrf')
        response = self.post('/auth/logout', id_token_hint='untrusted-request-token')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(parse_qs(urlsplit(response.location).query), {
            'client_id': ['test'], 'id_token_hint': ['synthetic-id-token'],
            'post_logout_redirect_uri': ['http://localhost/']})
        self.assertIsNone(store.session(sid))

    def test_anonymous_pages_and_directory_expose_only_the_gate(self):
        def unavailable(): raise AssertionError('anonymous access must not read the service directory')
        self.directory.applications = unavailable
        for path, status in [('/', 200), ('/index.html', 200), ('/account', 401), ('/network', 401), ('/manage', 401), ('/manage/settings', 401), ('/manage/network', 401), ('/unknown-page', 401)]:
            response = self.client.get(path)
            self.assertEqual(response.status_code, status, path)
            self.assertIn(b'/auth/login', response.data)
            self.assertIn(b'/register', response.data)
            for secret in [b'compute.example', b'media.example', b'amax.example-owner', b'platform-grid']:
                self.assertNotIn(secret, response.data)
            self.assertEqual(response.headers['X-Robots-Tag'], 'noindex')
        self.assertEqual(self.client.get('/api/me').json, {'user': None, 'apps': []})
        response = self.client.get('/robots.txt')
        self.assertEqual(response.text, 'User-agent: *\nDisallow: /\n')
        for path in ['/robots.txt', '/healthz', '/styles.css']:
            with self.client.get(path) as response:
                self.assertEqual(response.headers['X-Robots-Tag'], 'noindex')
        self.assertTrue(self.client.get('/register').location.startswith('https://identity.example/if/flow/portal-enrollment/'))

    def test_gate_static_files_are_the_only_anonymous_extras(self):
        self.assertIn(b'<meta name="robots" content="noindex">', self.client.get('/').data)
        for path in ['/gate.css', '/gate.js', '/fonts/instrument-sans-latin-400-normal.woff2', '/fonts/instrument-sans-latin-500-normal.woff2',
                     '/fonts/instrument-sans-latin-600-normal.woff2', '/fonts/jetbrains-mono-latin-400-normal.woff2']:
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200, path)
        for path in ['/home.css', '/shell.js', '/app.js', '/account.js', '/fonts/jetbrains-mono-latin-500-normal.woff2', '/fonts/OFL-InstrumentSans.txt']:
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 401, path)
                self.assertIn(b'/gate.css', response.data)

    def test_only_denial_or_default_remains_and_owner_can_set_amax_role(self):
        self.login(1)
        self.assertEqual(self.client.get('/manage').status_code, 200)
        self.assertEqual(self.client.get('/manage/settings').status_code, 200)
        for app_id in ['amax', 'mission', 'network', 'media']:
            self.assertEqual(self.post('/manage/grant', user_pk='2', app_id=app_id, action='deny').status_code, 302)
            self.assertEqual(self.directory.user(2)['attributes']['portal']['grants'][app_id]['state'], 'deny')
            self.assertEqual(self.post('/manage/grant', user_pk='2', app_id=app_id, action='inherit').status_code, 302)
            self.assertNotIn(app_id, self.directory.user(2)['attributes']['portal']['grants'])
        self.assertEqual(self.post('/manage/roles', user_pk='2', amax_role='member').status_code, 302)
        self.assertEqual(self.directory.user(2)['attributes']['portal']['amax_role'], 'member')
        for path in ['/account/request/media', '/manage/reviewers', '/manage/application/preview', '/manage/application/confirm']:
            self.assertIn(self.post(path).status_code, (404, 405), path)
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name IN ('requests','operations')").fetchall(), [])

    def test_member_sets_own_real_name_shown_as_cohort_advisor_name(self):
        self.login(2)
        self.assertEqual(self.post('/account/profile', cohort='2023', advisor='甲丙', real_name='戊乙丁', user_pk='1', owner='true').status_code, 302)
        self.assertEqual(self.directory.user(2)['name'], '戊乙丁')
        self.assertEqual(self.directory.user(2)['attributes']['portal']['realname'], {'cohort': '23', 'advisor': '甲丙', 'name': '戊乙丁'})
        self.assertEqual(self.directory.user(1)['name'], 'Member 1')
        self.assertNotIn('owner', self.directory.user(2)['attributes']['portal'])
        for bad in [{'cohort': '3', 'advisor': '甲丙', 'real_name': '陈'}, {'cohort': '23', 'advisor': '甲-丙', 'real_name': '陈'},
                    {'cohort': '23', 'advisor': '', 'real_name': '陈'}, {'cohort': '23', 'advisor': '甲丙', 'real_name': '戊 乙'}]:
            self.assertEqual(self.post('/account/profile', **bad).status_code, 400, bad)

    def test_services_wait_for_real_name(self):
        del self.directory.members[2]['attributes']['portal']['realname']
        self.login(2)
        apps = {a['id']: a['access'] for a in self.client.get('/api/me').json['apps']}
        self.assertEqual(apps['amax']['state'], 'needs_profile')
        self.assertIsNone(self.client.get('/api/me').json['user']['realname'])
        self.post('/account/profile', cohort='24', advisor='甲丙', real_name='李四')
        apps = {a['id']: a['access'] for a in self.client.get('/api/me').json['apps']}
        self.assertTrue(apps['amax']['allowed'])

    def test_management_writes_revoke_between_worker_refreshes(self):
        from contextlib import closing
        from identity.projection import refresh

        self.login(1)
        projection = self.app.extensions['portal_config']['projection']
        refresh(projection, self.directory.users(), self.directory.applications())
        with closing(sqlite3.connect(projection)) as db:
            with db:
                for app in ('amax', 'mission'):
                    db.execute("INSERT INTO login_sessions_v2 VALUES(?, 'id3', 'member3', 'member', 0, 0, 9999999999999)",
                               (app,))
                    db.execute('INSERT INTO identity_session_scopes VALUES(?,?,?)',
                               (app, app, epoch(self.directory.user(3))))
            # The fixture completes a publisher round before each response.
            for action in ('deny', 'inherit'):
                result = self.post('/manage/grant', user_pk='3', app_id='mission', action=action)
                self.assertEqual(result.status_code, 302)
                self.assertEqual(db.execute('SELECT app_id FROM identity_session_scopes').fetchall(), [('amax',)])
                self.assertEqual(db.execute('SELECT token_hash FROM login_sessions_v2').fetchall(), [('amax',)])
            for enabled in ('false', 'true'):
                result = self.post('/manage/account', user_pk='3', enabled=enabled)
                self.assertEqual(result.status_code, 302)
                self.assertIsNone(db.execute('SELECT 1 FROM login_sessions_v2').fetchone())
                self.assertIsNone(db.execute('SELECT 1 FROM identity_session_scopes').fetchone())

    def test_account_delete_removes_identity_local_grants_sessions_and_audits(self):
        from identity.projection import refresh
        self.login(2)
        deleted_client = self.app.test_client()
        with self.client.session_transaction() as cookie:
            sid = cookie['sid']
        with deleted_client.session_transaction() as cookie:
            cookie.update(sid=sid, csrf='synthetic-csrf')
        projection = self.app.extensions['portal_config']['projection']
        refresh(projection, self.directory.users(), self.directory.applications())
        with sqlite3.connect(projection) as db:
            db.execute("INSERT INTO login_sessions_v2 VALUES('fake-token','id2','member2','member',0,0,9999999999999)")
            db.execute("INSERT INTO identity_session_scopes VALUES('fake-token','amax','fake-epoch')")
        self.login(1)
        self.assertEqual(self.post('/manage/account', user_pk='2', action='delete').status_code, 302)
        self.assertIn(('DELETE', 'core/users/2/', None), self.directory.calls)
        self.assertNotIn(2, self.directory.members)
        self.assertEqual(deleted_client.get('/account').status_code, 401)
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM sessions WHERE user_pk=2').fetchone()[0], 0)
            self.assertEqual(tuple(db.execute("SELECT actor,operation,target FROM audit WHERE operation='account.delete'").fetchone()), ('id1', 'account.delete', 'id2'))
        with sqlite3.connect(projection) as db:
            for table, column in [('accounts','id'), ('identity_users','id'), ('identity_access','user_id'), ('login_sessions_v2','user_id')]:
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table} WHERE {column}=?', ('id2',)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM identity_session_scopes').fetchone()[0], 0)
        with patch('identity.client_login.ldap_authenticate') as ldap:
            response = self.client.post('/internal/clients/amax/login', json={'username':'member2','password':'synthetic-password'}, headers={'Authorization': 'Bearer synthetic-cli'})
            self.assertEqual(response.status_code, 401)
            ldap.assert_not_called()

    def test_self_last_owner_and_non_owner_deletion_are_blocked(self):
        self.login(1)
        response = self.post('/manage/account', user_pk='1', action='delete')
        self.assertEqual(response.status_code, 400)
        self.assertIn(1, self.directory.members)
        self.login(3)
        self.assertEqual(self.post('/manage/account', user_pk='1', action='delete').status_code, 403)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 403)
        self.assertEqual(self.post('/manage/roles', user_pk='3', amax_role='admin').status_code, 403)
        self.assertEqual(self.directory.calls, [])

    def test_owner_can_disable_restore_and_delete_another_owner(self):
        self.directory.members[3]['attributes']['portal']['owner'] = True
        self.login(1)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertFalse(self.directory.user(2)['is_active'])
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='true').status_code, 302)
        self.assertTrue(self.directory.user(2)['is_active'])
        self.assertEqual(self.post('/manage/account', user_pk='3', action='delete').status_code, 302)
        self.assertNotIn(3, self.directory.members)
        self.assertTrue(self.directory.user(1)['attributes']['portal']['owner'])

    def test_catalog_saves_once_without_an_approval_mode(self):
        self.login(1)
        self.assertEqual(self.post('/manage/application', app_id='amax', name='Compute', url='https://new-compute.example', enabled='true').status_code, 302)
        application = next(a for a in self.directory.apps if a['id'] == 'amax')
        self.assertEqual(application['url'], 'https://new-compute.example')
        self.assertNotIn('mode', application)


if __name__ == '__main__': unittest.main()


class CallbackRecoveryTests(unittest.TestCase):
    setUp = HttpPermissionTests.setUp
    tearDown = HttpPermissionTests.tearDown

    def test_stale_callback_restarts_login_once_then_explains(self):
        from authlib.integrations.base_client.errors import MismatchingStateError
        client = self.app.extensions['authlib.integrations.flask_client'].identity
        with patch.object(client, 'authorize_access_token', side_effect=MismatchingStateError()):
            first = self.client.get('/auth/callback?code=used&state=old')
            self.assertEqual(first.status_code, 302)
            self.assertTrue(first.location.startswith('/auth/login'))
            second = self.client.get('/auth/callback?code=used&state=old')
            self.assertEqual(second.status_code, 400)
            self.assertIn('/auth/login', second.text)


class RealNameGateTests(unittest.TestCase):
    setUp = HttpPermissionTests.setUp
    tearDown = HttpPermissionTests.tearDown
    login = HttpPermissionTests.login
    post = HttpPermissionTests.post

    def test_pages_send_members_without_real_name_home_first(self):
        del self.directory.members[1]['attributes']['portal']['realname']
        self.login(1)
        for path in ['/account', '/manage', '/manage/settings', '/network', '/manage/network']:
            response = self.client.get(path)
            self.assertEqual((response.status_code, response.location), (302, '/'), path)
        self.assertEqual(self.client.get('/api/me').status_code, 200)
        response = self.post('/account/profile', cohort='23', advisor='甲丙', real_name='戊乙丁', next='/')
        self.assertEqual(response.location, '/')
        self.assertEqual(self.client.get('/account').status_code, 200)
