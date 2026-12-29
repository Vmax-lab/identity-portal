"""Run the real media reconciliation against the Flask API and a synthetic Jellyfin library."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest

from identity.directory import DirectoryError
from identity.media_worker import LDAP_PLUGIN, VIEWER, MediaWorker
from identity.policy import decision
import test_network as fixtures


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
        for pk in (1, 2):
            self.directory.members[pk]['attributes']['portal']['legacy_media'] = {'id': f'legacy{pk}'}
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['grants']['media'] = {'state': 'allow', 'revision': 'old'}
        attrs['provisioning'] = {'media': {'state': 'applied', 'revision': 'initial:old', 'external_id': 'viewer'}}
        self.ldap = {'LdapServer': 'directory.invalid', 'LdapBaseDn': 'dc=invalid',
                     'LdapSearchFilter': '(kind=viewer)', 'LdapUidAttribute': 'uid',
                     'LdapUsernameAttribute': 'uid', 'LdapSearchAttributes': 'uid'}
        self.worker = MediaWorker({'state': str(Path(self.temp.name) / 'state.json'), 'excluded_ids': ['legacy1', 'legacy2'],
                                   'enabled_folders': ['a' * 32], 'ldap_expected': self.ldap})
        self.worker.state['users']['id3'] = {'username': 'member3', 'external_id': 'viewer', 'revision': 'initial:old'}
        self.users = [{'Id': uid, 'Name': f'member{pk}', 'Policy': {**VIEWER, 'EnabledFolders': ['a' * 32], 'IsAdministrator': pk != 3, 'IsDisabled': False,
                       'OtherSetting': True}}
                      for pk, uid in enumerate(('legacy1', 'legacy2', 'viewer'), 1)]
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
                return deepcopy(self.users)
            self.assertEqual(path, '/Plugins/'+LDAP_PLUGIN+'/Configuration')
            return dict(self.ldap, CreateUsersFromLdap=False, AllowPassChange=False, LdapAdminFilter='')
        self.assertEqual((method, path), ('POST', '/Users/viewer/Policy'))
        self.assertEqual(data, {**self.users[2]['Policy'], 'IsDisabled': data['IsDisabled']})
        self.writes.append(data['IsDisabled'])
        self.users[2]['Policy'] = deepcopy(data)

    def desired(self):
        row, = self.call('portal', 'GET', '/desired')['users']
        self.assertEqual((row['id'], row['external_id']), ('id3', 'viewer'))
        return row

    def test_old_grant_disables_once_then_restores_same_account_and_tracks_role_changes(self):
        original = deepcopy(self.users)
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
        self.assertEqual(self.users, original)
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

    def test_directory_outage_uses_last_confirmed_lease(self):
        self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin='true').status_code, 302)
        self.worker.tick()
        end = self.worker.state['users']['id3']['lease_until']
        with patch.object(self.directory, 'users', side_effect=DirectoryError('offline')):
            for now, expected in ((end - 1, []), (end, [True])):
                with patch('time.time', return_value=now), self.assertRaisesRegex(RuntimeError, 'directory unavailable'):
                    self.worker.tick()
                self.assertEqual(self.writes, expected)
        self.worker.tick()
        self.assertEqual(self.writes, [True, False])
        self.assertEqual(self.network.calls, [])

    def test_cleanup_is_preview_first_skips_legacy_and_does_not_change_desired_state(self):
        from identity.clean_media_grants import clean
        self.directory.members[1]['attributes']['portal']['grants']['media'] = {'state': 'allow'}
        self.directory.members[3]['attributes']['portal']['grants']['custom'] = {'state': 'deny'}
        before = deepcopy(self.directory.members)
        desired = self.desired()
        self.assertEqual(clean(self.directory), 1)
        self.assertEqual(self.directory.members, before)
        self.assertEqual(self.directory.calls, [])
        self.assertEqual(clean(self.directory, apply=True), 1)
        self.assertEqual(clean(self.directory, apply=True), 0)
        del before[3]['attributes']['portal']['grants']['media']
        self.assertEqual(self.directory.members, before)
        self.assertEqual(self.desired(), desired)
        self.assertEqual(self.network.calls, [])
