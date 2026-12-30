"""Run the real media reconciliation against the Flask API and a synthetic Jellyfin library."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest
import requests

from identity.directory import DirectoryError
from identity.media_worker import LDAP_PLUGIN, VIEWER, MediaWorker
from identity.policy import decision
import test_network as fixtures
from test_media_worker import valid_user_body


class MediaRoleTests(unittest.TestCase):
    tearDown = fixtures.NetworkTests.tearDown
    login = fixtures.NetworkTests.login
    post = fixtures.NetworkTests.post

    def setUp(self):
        fixtures.NetworkTests.setUp(self)
        env = patch.dict('os.environ', MEDIA_LEASE_DIR=self.temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.login(1)
        self.headers = {'Authorization': 'Bearer synthetic-agent'}
        self.app_media = next(a for a in self.directory.apps if a['id'] == 'media')
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['grants']['media'] = {'state': 'allow', 'revision': 'old'}
        attrs['provisioning'] = {'media': {'state': 'applied', 'revision': 'initial:old', 'external_id': 'viewer'}}
        self.ldap = {'LdapServer': 'directory.invalid', 'LdapBaseDn': 'dc=invalid',
                     'LdapSearchFilter': '(kind=viewer)', 'LdapUidAttribute': 'uid',
                     'LdapUsernameAttribute': 'uid', 'LdapSearchAttributes': 'uid'}
        self.worker = MediaWorker({'state': str(Path(self.temp.name) / 'state.json'), 'excluded_ids': [],
                                   'enabled_folders': ['a' * 32], 'ldap_expected': self.ldap})
        self.worker.state['users']['id3'] = {'username': 'member3', 'external_id': 'viewer', 'revision': 'initial:old'}
        self.users = {'viewer': {'Id': 'viewer', 'Name': 'member3', 'Policy': {
            **VIEWER, 'EnabledFolders': ['a' * 32], 'IsDisabled': False, 'OtherSetting': True}}}
        self.writes = []
        self.worker.call = self.call

    def call(self, service, method, path, data=None):
        self.assertNotEqual(method, 'DELETE')
        if service == 'portal':
            response = self.client.open('/internal/media' + path, method=method, headers=self.headers, json=data)
            if response.status_code == 503:
                raise RuntimeError('directory unavailable')
            self.assertEqual(response.status_code, 200)
            return response.json
        if method == 'GET':
            if path == '/Users':
                return deepcopy(list(self.users.values()))
            if path.startswith('/Users/'):
                return deepcopy(self.users[path.split('/')[-1]])
            self.assertEqual(path, '/Plugins/'+LDAP_PLUGIN+'/Configuration')
            return dict(self.ldap, CreateUsersFromLdap=False, AllowPassChange=False, LdapAdminFilter='')
        self.assertEqual(method, 'POST')
        if not valid_user_body(path, data):
            response = requests.Response()
            response.status_code = 400
            response.raise_for_status()
        if path == '/Users/New':
            uid = f'{len(self.users):032x}'
            self.users[uid] = {'Id': uid, 'Name': data['Name'], 'Configuration': {}, 'Policy': {'IsAdministrator': False}}
            return deepcopy(self.users[uid])
        if path.startswith('/Users?userId='):
            user = self.users[path.split('=')[1]]
            user.update(Name=data['Name'], Configuration=data['Configuration'])
            return
        uid = path.split('/')[2]
        self.assertEqual(path, f'/Users/{uid}/Policy')
        if uid == 'viewer':
            self.assertEqual(data, {**self.users[uid]['Policy'], 'IsDisabled': data['IsDisabled']})
            self.writes.append(data['IsDisabled'])
        self.users[uid]['Policy'] = deepcopy(data)

    def desired(self):
        row = next(u for u in self.call('portal', 'GET', '/desired')['users'] if u['id'] == 'id3')
        self.assertEqual((row['id'], row['external_id']), ('id3', 'viewer'))
        return row

    def test_old_grant_disables_once_then_restores_same_account_and_tracks_role_changes(self):
        original = deepcopy(self.users['viewer'])
        old = self.desired()
        self.assertFalse(old['allowed'])
        self.worker.tick()
        self.worker.tick()
        self.assertEqual(self.writes, [True])
        revisions = {old['revision']}
        for enabled in (True, False, True):
            self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin=str(enabled).lower()).status_code, 302)
            row = self.desired()
            self.assertEqual(row['allowed'], enabled)
            self.assertNotIn(row['revision'], revisions)
            revisions.add(row['revision'])
            self.assertFalse(decision(self.directory.user(3), self.app_media)['allowed'])
            self.worker.tick()
            self.assertEqual(self.worker.state['users']['id3']['revision'], row['revision'])
            self.assertEqual(decision(self.directory.user(3), self.app_media)['allowed'], enabled)
        self.assertEqual(self.writes, [True, False, True, False])
        self.assertEqual(self.worker.state['users']['id3']['external_id'], 'viewer')
        self.assertEqual(self.users['viewer'], original)
        self.assertEqual(self.network.calls, [])
        self.assertEqual(self.directory.user(3)['attributes']['portal']['grants']['media']['revision'], 'old')

    def test_revocation_removes_entry_and_rejects_a_previous_appointment_report(self):
        previous = None
        for value in ('true', 'false', 'true'):
            self.login(1)
            self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin=value).status_code, 302)
            self.login(3)
            self.assertEqual('data-app-id="media"' in self.client.get('/').text, value == 'true')
            if previous is None:
                previous = self.desired()['revision']
                continue
            response = self.client.post('/internal/media/applied', headers=self.headers,
                                        json={'user_id': 'id3', 'state': 'applied', 'revision': previous,
                                              'external_id': 'viewer'})
            self.assertEqual(response.status_code, 409)
            self.assertFalse(decision(self.directory.user(3), self.app_media)['allowed'])

    def test_directory_outage_preserves_playback_but_ldap_lease_still_expires(self):
        self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin='true').status_code, 302)
        self.worker.tick()
        end = self.worker.state['users']['id3']['lease_until']
        with patch.object(self.directory, 'users', side_effect=DirectoryError('offline')):
            for now, expected in ((end - 1, []), (end + 1, []), (end - 90 + 86400, [True])):
                with patch('time.time', return_value=now), self.assertRaisesRegex(RuntimeError, 'directory unavailable'):
                    self.worker.tick()
                self.assertEqual(self.writes, expected)
                if now >= end:
                    self.assertFalse(decision(self.directory.user(3), self.app_media, now)['allowed'])
        self.worker.tick()
        self.assertEqual(self.writes, [True, False])
        self.assertEqual(self.network.calls, [])

    def test_owner_and_admin_with_residual_fields_get_ordinary_viewers(self):
        self.directory.members[2]['attributes']['portal']['portal_admin'] = True
        expected = self.call('portal', 'GET', '/desired')['users']
        for pk in (1, 2):
            self.directory.members[pk]['attributes']['portal']['legacy_media'] = {'id': f'old{pk}'}
        self.assertEqual(self.call('portal', 'GET', '/desired')['users'], expected)
        self.worker.tick()
        self.worker.tick()
        self.assertEqual(len(self.users), 3)
        for pk in (1, 2):
            member = self.directory.user(pk)
            self.assertTrue(decision(member, self.app_media)['allowed'])
            uid = member['attributes']['portal']['provisioning']['media']['external_id']
            self.assertEqual(self.users[uid]['Name'], member['username'])
            self.assertTrue(self.worker.ordinary(self.users[uid]))
            self.assertFalse(self.users[uid]['Policy']['IsDisabled'])

    def test_cleanup_previews_both_fields_and_preserves_roles_and_provisioning(self):
        from identity.clean_media_grants import clean
        self.directory.members[1]['attributes']['portal']['legacy_media'] = {'id': 'old'}
        self.directory.members[2]['attributes']['portal']['legacy_media'] = False
        self.directory.members[1]['attributes']['portal']['grants']['media'] = {'state': 'allow'}
        self.directory.members[3]['attributes']['portal']['grants']['custom'] = {'state': 'deny'}
        before = deepcopy(self.directory.members)
        desired = self.call('portal', 'GET', '/desired')['users']
        self.assertEqual(clean(self.directory), (2, 2))
        self.assertEqual(self.directory.members, before)
        self.assertEqual(self.directory.calls, [])
        self.assertEqual(clean(self.directory, apply=True), (2, 2))
        self.assertEqual(clean(self.directory, apply=True), (0, 0))
        for pk in (1, 2):
            del before[pk]['attributes']['portal']['legacy_media']
        for pk in (1, 3):
            del before[pk]['attributes']['portal']['grants']['media']
        self.assertEqual(self.directory.members, before)
        self.assertEqual(self.call('portal', 'GET', '/desired')['users'], desired)
        self.assertEqual(self.network.calls, [])

    def test_cleanup_cli_counts_people_separately_without_writing(self):
        from identity.clean_media_grants import main
        for pk in (1, 2):
            self.directory.members[pk]['attributes']['portal']['legacy_media'] = True
        config = Path(self.temp.name) / 'synthetic.json'
        config.write_text('{"identity_url":"https://directory.invalid","directory_token":"test"}')
        with patch.dict('os.environ', PORTAL_CONFIG=str(config)), patch('sys.argv', ['clean_media_grants']), \
                patch('identity.clean_media_grants.Directory', return_value=self.directory), patch('builtins.print') as output:
            main()
        text = '\n'.join(call.args[0] for call in output.call_args_list)
        self.assertIn('仅预览', text)
        self.assertIn('1 条', text)
        self.assertIn('2 人', text)
        self.assertEqual(self.directory.calls, [])

    def test_cleanup_does_not_overwrite_a_concurrent_change(self):
        from identity.clean_media_grants import clean
        self.directory.members[3]['attributes']['portal']['legacy_media'] = True
        stale = self.directory.users()
        del self.directory.members[3]['attributes']['portal']['legacy_media']
        with patch.object(self.directory, 'users', return_value=stale), self.assertRaises(RuntimeError):
            clean(self.directory, apply=True)
        self.assertEqual(self.directory.calls, [])
