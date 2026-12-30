import json
from copy import deepcopy
from pathlib import Path
import tempfile
import requests
import unittest
from unittest.mock import patch
from identity.media_worker import LDAP, LDAP_PLUGIN, VIEWER, MediaWorker

FOLDERS = ['a' * 32, 'b' * 32]


def valid_user_body(path, body):
    """Jellyfin 12.4 validates UserDto.Policy even on a rename."""
    if not isinstance(body, dict):
        return False
    if path == '/Users/New':
        return isinstance(body.get('Name'), str) and bool(body['Name'].strip())
    policy = body if path.endswith('/Policy') else body.get('Policy')
    return isinstance(policy, dict) and all(isinstance(policy.get(key), str) and policy[key].strip()
                                            for key in ('AuthenticationProviderId', 'PasswordResetProviderId'))


class MediaWorkerTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.worker=MediaWorker({'state':str(Path(self.temp.name)/'media.json'),
            'excluded_ids':['excluded'], 'enabled_folders': FOLDERS, 'ldap_expected': dict(JellyfinProvisionTest.ldap)})
        self.calls=[]
        self.worker.call=lambda *args:self.calls.append(args)
        self.snapshot={'generated_at':100,'lease_seconds':90,'users':[{'id':'member','username':'newmember','allowed':True,'epoch':'one','revision':'first','external_id':None}]}
    def tearDown(self):self.temp.cleanup()
    def user(self,identity='created',admin=False,provider=LDAP):
        return {'Id':identity,'Name':'newmember','Policy':{**VIEWER, 'EnabledFolders':list(FOLDERS), 'IsAdministrator':admin,'AuthenticationProviderId':provider,'IsDisabled':False}}
    def test_no_existing_account_is_claimed_by_name(self):
        self.worker.reconcile(self.snapshot,{'old':self.user('old')},100)
        self.assertEqual(self.calls,[]);self.assertEqual(self.worker.state['users'],{})
    def test_unmanaged_username_collision_does_not_stop_later_members_lease_renewal(self):
        self.link_member()
        existing = self.user('unmanaged'); existing['Name'] = 'collision'
        self.snapshot['users'].insert(0, {**self.snapshot['users'][0], 'id':'collision-member', 'username':'collision'})
        self.snapshot['generated_at'] = 180
        self.calls.clear()
        with patch('identity.media_worker.logging.warning') as warning:
            self.worker.reconcile(self.snapshot, {'created':self.user(), 'unmanaged':existing}, 180)
        warning.assert_called_once()
        self.assertNotIn('collision-member', self.worker.state['users'])
        self.assertEqual(self.worker.state['users']['member']['lease_until'], 270)
        self.assertTrue(any(call[0] == 'portal' and call[-1]['user_id'] == 'member' for call in self.calls))
        self.assertTrue(all(call[2] == '/Users/created/Policy' and not call[-1]['IsDisabled']
                            for call in self.calls if call[0] == 'jellyfin'))
    def link_member(self):
        self.worker.state['users']['member'] = {'username': 'newmember', 'external_id': 'created'}
        self.worker.reconcile(self.snapshot, {'created': self.user()}, 101)

    def test_unknown_user_cannot_be_claimed_after_interrupted_creation(self):
        self.worker.state['users']['member'] = {'username': 'newmember', 'pending': True}
        with self.assertLogs(level='WARNING'):
            self.worker.reconcile(self.snapshot, {'created': self.user()}, 101)
        self.assertNotIn('external_id', self.worker.state['users']['member'])
        self.assertEqual(self.calls, [])

    def test_unmanaged_jellyfin_administrator_is_never_changed(self):
        with self.assertLogs(level='WARNING'):
            self.worker.reconcile(self.snapshot, {'excluded': self.user('excluded', True)}, 101)
        self.assertEqual(self.calls, [])

    def linked_pair(self):
        self.snapshot['users'].append(dict(self.snapshot['users'][0], id='second', username='other'))
        users = [self.user('first'), dict(self.user('second'), Name='other')]
        self.worker.state['users'] = {
            'member': {'username': 'newmember', 'external_id': 'first'},
            'second': {'username': 'other', 'external_id': 'second'}}
        self.worker.reconcile(self.snapshot, {u['Id']: u for u in users}, 101)
        self.calls.clear()

        def call(service, method, path, data=None):
            if method == 'GET':
                return deepcopy({'/Users': users, '/desired': self.snapshot,
                                 '/Plugins/'+LDAP_PLUGIN+'/Configuration': dict(
                                     JellyfinProvisionTest.ldap, CreateUsersFromLdap=False,
                                     AllowPassChange=False, LdapAdminFilter='')}[path])
            self.calls.append((service, method, path, data))
            if service == 'jellyfin':
                user, = [u for u in users if path == '/Users/'+u['Id']+'/Policy']
                user['Policy'] = data
        self.worker.call = call
        return users

    def test_missing_binding_does_not_expire_other_viewers(self):
        users = self.linked_pair()
        first = users.pop(0)
        for now in range(115, 206, 15):
            self.snapshot['generated_at'] = now
            with patch('time.time', return_value=now), self.assertLogs(level='WARNING') as logs:
                self.worker.tick()
            self.assertIn('disappeared', logs.output[0])
        self.assertEqual([c[-1]['user_id'] for c in self.calls], ['second'] * 7)
        self.assertFalse(users[0]['Policy']['IsDisabled'])
        self.assertEqual(self.worker.state['users']['second']['lease_until'], 295)
        self.assertEqual(self.worker.state['users']['member']['lease_until'], 191)
        users.append(first)
        with patch('time.time', return_value=206):
            self.worker.tick()
        self.assertEqual(self.worker.state['users']['member']['external_id'], 'first')
        self.assertEqual(self.worker.state['users']['member']['lease_until'], 296)

    def offline(self, now, restart=False):
        with patch('time.time', return_value=now):
            call = self.worker.call
            if restart:
                self.worker = MediaWorker(self.worker.config)
                self.worker.call = call

            def offline(site, *args):
                if site == 'portal':
                    raise requests.ConnectionError()
                return call(site, *args)
            with patch.object(self.worker, 'call', offline), self.assertRaises(requests.ConnectionError):
                self.worker.tick()

    def test_six_hour_outage_and_recovery_preserve_sessions(self):
        users = self.linked_pair()
        for elapsed in (90, 3600, 21600):
            self.offline(101 + elapsed, restart=elapsed == 3600)
        self.snapshot['generated_at'] = 21702
        with patch('time.time', return_value=21702):
            self.worker.tick()
        self.assertEqual([c[0] for c in self.calls], ['portal', 'portal'])
        self.assertFalse(any(u['Policy']['IsDisabled'] for u in users))

    def test_first_fresh_list_revokes_denied_and_removed_viewers(self):
        users = self.linked_pair()
        self.offline(21701)
        self.assertFalse(self.calls)
        self.snapshot['generated_at'] = 21702
        self.snapshot['users'].pop()
        self.snapshot['users'][0]['allowed'] = False
        with patch('time.time', return_value=21702):
            self.worker.tick()
        self.assertTrue(all(u['Policy']['IsDisabled'] for u in users))

    def test_day_is_a_hard_boundary_across_restarts_and_upgrade(self):
        users = self.linked_pair()
        # Existing deployments only persisted the end of a 90-second lease.
        self.worker.state['users']['second'].pop('allowed_at', None)
        self.worker.save()
        self.offline(101 + 86400 - 1, restart=True)
        self.assertFalse(self.calls)
        self.offline(101 + 86400, restart=True)
        self.assertTrue(all(u['Policy']['IsDisabled'] for u in users))

    def test_offline_ambiguous_or_changed_binding_gets_no_grace(self):
        users = self.linked_pair()
        users.append(self.user('replacement'))
        users[1]['Name'] = 'different'
        self.offline(115)
        self.assertEqual([u['Policy']['IsDisabled'] for u in users], [True, True, False])

    def test_failed_save_does_not_prevent_expired_account_disable(self):
        users = self.linked_pair()
        with patch.object(self.worker, 'save', side_effect=OSError()), self.assertLogs(level='WARNING'):
            self.offline(101 + 86400)
        self.assertTrue(all(u['Policy']['IsDisabled'] for u in users))

    def test_clock_rollback_or_jump_cannot_extend_the_day(self):
        users = self.linked_pair()
        for now in (100, 101 + 10 * 86400):
            for u in users:
                u['Policy']['IsDisabled'] = False
            self.offline(now, restart=True)
            self.assertTrue(all(u['Policy']['IsDisabled'] for u in users))

    def test_stalled_clock_still_expires_on_elapsed_time(self):
        with patch('time.monotonic', return_value=1200):
            users = self.linked_pair()
        with patch('time.monotonic', return_value=1200 + 86400):
            self.offline(102)
        self.assertTrue(all(u['Policy']['IsDisabled'] for u in users))

    def test_recovery_with_failed_report_protects_every_allowed_viewer(self):
        users = self.linked_pair()
        call = self.worker.call
        for status in (409, 503, None):
            def report(site, method, path, data=None):
                if path == '/applied':
                    if status is None:
                        raise requests.Timeout()
                    response = requests.Response()
                    response.status_code = status
                    response.raise_for_status()
                return call(site, method, path, data)
            self.worker.call = report
            now = self.snapshot['generated_at'] + 90000
            self.snapshot['generated_at'] = now
            with self.subTest(status=status), patch('time.time', return_value=now):
                if status == 409:
                    with self.assertLogs(level='WARNING'):
                        self.worker.tick()
                else:
                    with self.assertRaises(requests.HTTPError if status else requests.Timeout):
                        self.worker.tick()
                self.offline(now + 3600, restart=True)
                self.assertFalse(self.calls)
                self.assertFalse(any(u['Policy']['IsDisabled'] for u in users))
                self.assertEqual([x['lease_until'] for x in self.worker.state['users'].values()], [191, 191])

    def test_failed_first_report_must_not_hide_a_later_revocation(self):
        users = self.linked_pair()
        self.snapshot['users'][1]['allowed'] = False
        call = self.worker.call
        def offline(site, method, path, data=None):
            if path == '/applied':
                raise requests.Timeout()
            return call(site, method, path, data)
        self.worker.call = offline
        with patch('time.time', return_value=110), self.assertRaises(requests.Timeout):
            self.worker.tick()
        self.assertEqual([u['Policy']['IsDisabled'] for u in users], [False, True])

    def test_two_members_cannot_reserve_the_same_name(self):
        wanted = self.snapshot['users'][0]
        self.snapshot['users'].extend([dict(wanted, id='duplicate', username='NewMember'),
                                       dict(wanted, id='second', username='other')])
        self.worker.state['users']['second'] = {'username': 'other', 'external_id': 'second'}
        with self.assertLogs(level='WARNING') as logs:
            self.worker.reconcile(self.snapshot, {'second': dict(self.user('second'), Name='other')}, 100)
        self.assertEqual(len(logs.output), 2)
        self.assertEqual(list(self.worker.state['users']), ['second'])
        self.assertEqual([c[-1]['user_id'] for c in self.calls], ['second'])

    def test_mapping_conflicts_do_not_renew_or_rebind_the_affected_viewer(self):
        users = self.linked_pair()
        second = users[1]
        stored = deepcopy(self.worker.state['users']['member'])
        for conflict in ('renamed', 'directory', 'admin', 'provider', 'duplicate', 'replacement', 'mismatch'):
            with self.subTest(conflict=conflict):
                self.calls.clear()
                users[:] = [self.user('first'), second]
                wanted = self.snapshot['users'][0]
                wanted.update(username='newmember', external_id='first')
                if conflict == 'renamed':
                    users[0]['Name'] = 'different'
                elif conflict == 'directory':
                    wanted['username'] = 'different'
                elif conflict == 'admin':
                    users[0]['Policy']['IsAdministrator'] = True
                elif conflict == 'provider':
                    users[0]['Policy']['AuthenticationProviderId'] = 'other'
                elif conflict == 'duplicate':
                    users.append(dict(self.user('another'), Name='NewMember'))
                elif conflict == 'replacement':
                    users[0]['Id'] = 'another'
                else:
                    wanted['external_id'] = 'another'
                with patch('time.time', return_value=115), self.assertLogs(level='WARNING'):
                    self.worker.tick()
                self.assertEqual(self.worker.state['users']['member'], dict(stored, allowed_at=None))
                self.assertEqual([c[-1]['user_id'] for c in self.calls if c[0]=='portal'], ['second'])
                self.assertEqual([u['Id'] for u in users if u['Policy']['IsDisabled']],
                                 ['first'] if conflict in ('renamed','directory','duplicate','mismatch') else [])

    def test_conflicting_name_still_expires_only_the_original_ordinary_id(self):
        users = self.linked_pair()
        users[0]['Name'] = 'changed'
        users.append(self.user('replacement'))
        for now in (190, 191):
            self.snapshot['generated_at'] = now
            with patch('time.time', return_value=now), self.assertLogs(level='WARNING'):
                self.worker.tick()
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [True, False, False])

    def test_privilege_drift_does_not_block_removal_or_outage_expiry(self):
        users = self.linked_pair()
        users[0]['Policy']['IsAdministrator'] = True
        self.snapshot['users'].pop(0)
        with patch('time.time', return_value=120), self.assertLogs(level='WARNING'):
            self.worker.tick()
        self.assertEqual(self.worker.state['users']['second']['lease_until'], 210)
        for failure in ('stale', 'preflight'):
            with self.subTest(failure=failure):
                users[1]['Policy']['IsDisabled'] = False
                if failure == 'preflight':
                    self.worker.config['ldap_expected'] = {'expected': True}
                with patch('time.time', return_value=210), self.assertRaisesRegex(RuntimeError, 'stale|LDAP'):
                    self.worker.tick()
                self.assertFalse(users[0]['Policy']['IsDisabled'])
                self.assertTrue(users[1]['Policy']['IsDisabled'])

    def rejected_member(self, service):
        users = self.linked_pair()
        call = self.worker.call
        if service == 'jellyfin':
            users[0]['Policy']['EnableContentDeletion'] = True

        def refuse(site, method, path, data=None):
            if site == service and method == 'POST' and (
                    data.get('user_id') == 'member' or (path == '/Users/first/Policy' and not data['IsDisabled'])):
                response = requests.Response()
                response.status_code = 409 if site == 'portal' else 403
                response.raise_for_status()
            return call(site, method, path, data)

        self.worker.call = refuse
        for now in (115, 190, 191, 205):
            self.snapshot['generated_at'] = now
            with patch('time.time', return_value=now), self.assertLogs(level='WARNING') as logs:
                self.worker.tick()
            status = 409 if service == 'portal' else 403
            self.assertIn(f'{service} refused update ({status})', logs.output[0])
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [service == 'jellyfin' and now >= 191, False])
        saved = MediaWorker(self.worker.config).state['users']
        self.assertEqual([saved[k]['lease_until'] for k in ('member', 'second')], [191, 295])
        self.assertEqual([c[-1]['user_id'] for c in self.calls if c[0] == 'portal'], ['second'] * 4)

    def test_portal_refuses_one_report(self):
        self.rejected_member('portal')

    def test_jellyfin_refuses_one_policy(self):
        self.rejected_member('jellyfin')

    def test_outage_expires_later_viewers_even_if_first_disable_fails(self):
        users = self.linked_pair()
        call = self.worker.call

        def refuse(site, method, path, data=None):
            if path == '/Users/first/Policy':
                raise failure('sensitive-response')
            return call(site, method, path, data)

        self.worker.call = refuse
        for failure in (RuntimeError, requests.Timeout):
            users[1]['Policy']['IsDisabled'] = False
            with patch('time.time', return_value=191), self.assertLogs(level='WARNING') as logs:
                with self.assertRaisesRegex(RuntimeError, 'stale'):
                    self.worker.tick()
            self.assertNotIn('sensitive-response', str(logs.output))
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [False, True])

    def test_network_errors_are_not_individual_refusals(self):
        users = self.linked_pair()
        call = self.worker.call
        for failure in (requests.Timeout, requests.ConnectionError):
            def disconnect(site, method, path, data=None):
                if path == '/applied':
                    raise failure()
                return call(site, method, path, data)
            self.worker.call = disconnect
            self.snapshot['generated_at'] = 191
            with patch('time.time', return_value=191), self.assertRaises(failure):
                self.worker.tick()
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [False, False])
            for user in users:
                user['Policy']['IsDisabled'] = False

    def test_revocation_disables_only_the_mapped_viewer(self):
        self.link_member()
        self.calls.clear()
        self.snapshot['users'][0].update(allowed=False,revision='revoked')
        self.worker.reconcile(self.snapshot,{'created':self.user()},102)
        policies=[x[-1] for x in self.calls if x[0]=='jellyfin']
        self.assertEqual(len(policies),1);self.assertTrue(policies[0]['IsDisabled'])
    def test_small_clock_skew_still_allows_a_fresh_grant(self):
        self.worker.state['users']['member'] = {'username': 'newmember', 'external_id': 'created'}
        self.worker.reconcile(self.snapshot, {'created': self.user()}, 96)
        self.assertEqual(self.worker.state['users']['member']['lease_until'],186)
    def test_large_future_clock_offset_does_not_open_an_account(self):
        with self.assertRaises(RuntimeError):self.worker.reconcile(self.snapshot,{},94)
        self.assertEqual(self.calls,[])
    def test_stale_entitlements_cannot_open_an_account(self):
        with self.assertRaises(RuntimeError):self.worker.reconcile(self.snapshot,{},200)
        self.assertEqual(self.calls,[])



class JellyfinProvisionTest(unittest.TestCase):
    """Exercise the HTTP adapter too. No live sessions, identities or passwords."""

    user_id = 'f' * 32
    ldap = {'LdapServer': 'directory.invalid', 'LdapBaseDn': 'dc=invalid', 'LdapPort': 389,
            'LdapSearchFilter': '(kind=viewer)', 'LdapUidAttribute': 'uid',
            'LdapUsernameAttribute': 'uid', 'LdapSearchAttributes': 'uid'}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = {'state': str(Path(temp.name) / 'synthetic.json'), 'excluded_ids': [], 'enabled_folders': FOLDERS,
                       'portal_url': 'https://portal.invalid', 'agent_token': 'agent',
                       'ldap_expected': dict(self.ldap), 'jellyfin_key': 'test-key'}
        self.settings = dict(self.ldap, CreateUsersFromLdap=False, AllowPassChange=False,
                             LdapAdminFilter='_disabled_')
        self.people, self.events, self.reports = {}, [], []
        self.fault = None
        self.wanted = {'id': 'viewer', 'username': 'synthetic', 'revision': 'r1',
                       'epoch': 'e1', 'allowed': True, 'external_id': None}
        now = patch('identity.media_worker.time.time', return_value=123)
        now.start()
        self.addCleanup(now.stop)

    def run_once(self):
        worker = MediaWorker(self.config)
        worker.http.request = self.request
        worker.tick()
        return worker

    def request(self, method, url, headers, json, **opts):
        from urllib.parse import urlsplit
        uri = urlsplit(url)
        self.assertFalse(opts['allow_redirects'])
        self.assertIn(method, ('GET', 'POST'))
        if uri.hostname == 'portal.invalid':
            self.assertEqual(headers, {'Authorization': 'Bearer agent'})
            if uri.path.endswith('/desired'):
                return self.response({'users': [self.wanted], 'lease_seconds': 90, 'generated_at': 123})
            self.assertEqual(uri.path, '/internal/media/applied')
            self.events.append('report')
            if self.fault == 'disconnect':
                raise requests.ConnectionError()
            if self.fault == 'report':
                return self.response({}, 409)
            self.reports.append(json)
            return self.response({'ok': True})
        self.assertEqual(uri.netloc, '127.0.0.1:8097')
        self.assertEqual(headers, {'Authorization': 'MediaBrowser Token="test-key"'})
        self.assertNotIn('test-key', url)
        if uri.path == '/Plugins/958aad66-3784-4d2a-b89a-a7b6fab6e25c/Configuration':
            return self.response(self.settings)
        if method == 'GET' and uri.path == '/Users':
            return self.response(list(self.people.values()))
        if method == 'POST' and not valid_user_body(uri.path, json):
            return self.response({'error': 'sensitive-response'}, 400)
        uid = self.user_id
        if uri.path == '/Users/New':
            self.assertNotIn(uid, self.people)
            self.create_body = json
            self.temp_name, self.password = json['Name'], json.get('Password')
            self.events.append('create')
            self.people[uid] = {'Id': uid, 'Name': json['Name'], 'Configuration': {'Remember': True},
                                'Policy': {'IsAdministrator': False, 'IsDisabled': False,
                                           'AuthenticationProviderId': 'local', 'EnableContentDownloading': True}}
            if self.fault == 'create':
                raise requests.Timeout()
            return self.response(self.people[uid])
        user = self.people[uid]
        if uri.path == '/Users/' + uid + '/Policy':
            event = 'disable' if json['IsDisabled'] else 'enable'
            self.events.append(event)
            if self.fault == 'deny' and event == 'disable':
                return self.response({}, 403)
            user['Policy'] = deepcopy(json)
            if event == self.fault:
                raise requests.Timeout()
            return self.response(None, 204)
        if uri.path == '/Users':
            self.assertEqual(uri.query, 'userId=' + uid)
            self.assertTrue(user['Policy']['IsDisabled'])
            self.assertEqual(json, {**user, 'Name': self.wanted['username']})
            self.events.append('rename')
            user['Name'] = json['Name']
            if self.fault == 'rename':
                raise requests.Timeout()
            return self.response(None, 204)
        self.assertEqual((method, uri.path), ('GET', '/Users/' + uid))
        self.events.append('read')
        if self.fault == 'promoted' and not user['Policy']['IsDisabled']:
            user['Policy']['IsAdministrator'] = True
        if self.fault == 'check':
            user['Policy']['EnableAllFolders'] = True
        if self.fault == 'folders':
            user['Policy']['EnabledFolders'] = FOLDERS + ['e'*32]
        return self.response(user)

    def response(self, body, status=200):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(body).encode() if body is not None else b''
        return result

    def test_required_fields_and_redacted_bad_request(self):
        worker = MediaWorker(self.config)
        worker.http.request = self.request
        rename = '/Users?userId=' + self.user_id
        cases = [('/Users/New', {}), ('/Users/New', {'Name': ' '}),
                 (rename, {'Name': 'viewer', 'Configuration': {}})]
        for field in ('AuthenticationProviderId', 'PasswordResetProviderId'):
            incomplete = dict(VIEWER)
            del incomplete[field]
            for policy in (incomplete, {**VIEWER, field: ' '}):
                cases.append((rename, {'Name': 'viewer', 'Policy': policy}))
                cases.append(('/Users/' + self.user_id + '/Policy', policy))
        for path, body in cases:
            with self.subTest(path=path), self.assertLogs(level='WARNING') as logs:
                self.assertFalse(worker.write('viewer', 'jellyfin', path, body))
            self.assertEqual([r.getMessage() for r in logs.records], ['Media member viewer: jellyfin refused update (400)'])
        self.assertFalse(self.events)
        self.assertEqual(worker.call('jellyfin', 'POST', '/Users/New', {'Name': 'viewer'})['Name'], 'viewer')

    def test_disabled_first_rename_then_enable_and_report_same_id(self):
        worker = self.run_once()
        self.assertEqual(self.events, ['create', 'disable', 'read', 'rename', 'read', 'enable', 'read', 'report'])
        self.assertEqual(set(self.create_body), {'Name', 'Password'})
        self.assertNotEqual(self.temp_name, self.wanted['username'])
        self.assertGreaterEqual(len(self.temp_name), 24)
        self.assertGreaterEqual(len(self.password), 32)
        record = worker.path.read_text()
        self.assertNotIn(self.temp_name, record)
        self.assertNotIn(self.password, record)
        self.assertEqual(self.reports[0]['external_id'], self.user_id)
        user = self.people[self.user_id]
        self.assertEqual(user['Name'], self.wanted['username'])
        policy = user['Policy']
        self.assertFalse(policy['EnableAllFolders'])
        self.assertEqual(policy['EnabledFolders'], FOLDERS)
        self.assertTrue(policy['EnableMediaPlayback'])
        self.assertEqual(policy['MaxActiveSessions'], 0)
        self.assertEqual(policy['AuthenticationProviderId'], 'Jellyfin.Plugin.LDAP_Auth.LdapAuthenticationProviderPlugin')
        self.assertEqual(policy['PasswordResetProviderId'], policy['AuthenticationProviderId'])
        for field in ('IsDisabled', 'IsAdministrator', 'EnableContentDeletion', 'EnablePublicSharing',
                      'EnableRemoteControlOfOtherUsers', 'EnableMediaConversion', 'EnableAudioPlaybackTranscoding',
                      'EnableVideoPlaybackTranscoding', 'EnablePlaybackRemuxing', 'EnableContentDownloading',
                      'EnableSubtitleManagement', 'EnableCollectionManagement'):
            self.assertIs(policy[field], False)
        self.assertEqual(policy['EnableContentDeletionFromFolders'], [])
        self.wanted.update(external_id=self.user_id)
        self.events.clear()
        self.run_once()
        self.assertEqual(self.events, ['report'])
        self.wanted.update(allowed=False)
        self.run_once()
        self.assertTrue(user['Policy']['IsDisabled'])

    def test_no_creation_without_eligibility_or_with_a_previous_mapping(self):
        self.wanted.update(allowed=False)
        self.run_once()
        self.wanted.update(allowed=True, external_id='previous')
        with self.assertLogs(level='WARNING'):
            self.run_once()
        self.assertFalse(self.events)

    def test_missing_or_invalid_folder_scope_stops_before_network(self):
        config = {k: v for k, v in self.config.items() if k != 'enabled_folders'}
        with self.assertRaises(ValueError):
            MediaWorker(config)
        for folders in (None, [], 'a'*32, [None], [1], [''], ['0'*32], ['not-an-id'], FOLDERS * 2):
            with self.subTest(folders=folders), self.assertRaises(ValueError):
                MediaWorker(dict(config, enabled_folders=folders))

    def test_existing_viewer_loses_all_folders_and_unlisted_library(self):
        self.run_once()
        self.wanted.update(external_id=self.user_id)
        policy = self.people[self.user_id]['Policy']
        policy.update(EnableAllFolders=True, EnabledFolders=FOLDERS + ['e'*32])
        self.events.clear()
        self.run_once()
        policy = self.people[self.user_id]['Policy']
        self.assertIs(policy['EnableAllFolders'], False)
        self.assertEqual(policy['EnabledFolders'], FOLDERS)
        policy['EnabledFolders'].reverse()
        self.events.clear()
        self.run_once()
        self.assertEqual(self.events, ['report'])
        self.config['enabled_folders'] = FOLDERS[:1]
        self.run_once()
        self.assertEqual(self.people[self.user_id]['Policy']['EnabledFolders'], FOLDERS[:1])

    def test_preflight_fails_closed_against_plugin_drift(self):
        for change in [{'CreateUsersFromLdap': True}, {'LdapAdminFilter': '(auto=1)'}, {'AllowPassChange': True},
                       {'LdapSearchFilter': '(other=1)'}, {'LdapUsernameAttribute': 'wrong'}]:
            with self.subTest(change=change), patch.dict(self.settings, change):
                with self.assertRaisesRegex(RuntimeError, 'LDAP'):
                    self.run_once()
                self.assertFalse(self.events)

    def test_lost_response_does_not_recreate_claim_or_renew(self):
        for failure in ('create', 'disable', 'rename', 'enable', 'check', 'folders', 'deny'):
            with self.subTest(failure=failure):
                self.people.clear()
                self.events.clear()
                self.config['state'] = str(Path(self.config['state']).with_name(failure + '.json'))
                self.fault = failure
                if failure in ('create', 'disable', 'rename', 'enable'):
                    with self.assertRaises(requests.Timeout):
                        self.run_once()
                else:
                    with self.assertLogs(level='WARNING'):
                        self.run_once()
                self.fault = None
                with self.assertLogs(level='WARNING') as logs:
                    worker = self.run_once()
                self.assertNotIn(self.password, str(logs.output) + worker.path.read_text())
                self.assertNotIn(self.temp_name, str(logs.output) + worker.path.read_text())
                self.assertEqual(self.events.count('create'), 1)
                self.assertFalse(self.reports)
                self.assertNotIn('lease_until', worker.state['users']['viewer'])
                if failure not in ('create', 'deny'):
                    self.assertTrue(self.people[self.user_id]['Policy']['IsDisabled'])

    def retry_report(self):
        self.assertTrue(self.people[self.user_id]['Policy']['IsDisabled'])
        saved = MediaWorker(self.config).state['users']['viewer']
        self.assertNotIn('pending', saved)
        self.assertNotIn('lease_until', saved)
        self.assertEqual(saved['external_id'], self.user_id)
        self.fault = None
        worker = self.run_once()
        self.assertEqual(self.events.count('create'), 1)
        self.assertEqual(self.events[-4:], ['report', 'disable', 'enable', 'report'])
        self.assertFalse(self.people[self.user_id]['Policy']['IsDisabled'])
        self.assertEqual(self.reports[0]['external_id'], self.user_id)
        self.assertEqual(worker.state['users']['viewer']['lease_until'], 213)

    def test_report_conflict_retries_verified_id_after_restart(self):
        self.fault = 'report'
        with self.assertLogs(level='WARNING'):
            self.run_once()
        self.retry_report()

    def test_report_disconnect_retries_verified_id_after_restart(self):
        self.fault = 'disconnect'
        with self.assertRaises(requests.ConnectionError):
            self.run_once()
        # The portal may already have persisted this binding.
        self.wanted.update(external_id=self.user_id)
        self.retry_report()

    def test_changed_privileges_on_readback_are_not_overwritten_by_cleanup(self):
        self.fault = 'promoted'
        with self.assertLogs(level='WARNING'):
            self.run_once()
        self.assertTrue(self.people[self.user_id]['Policy']['IsAdministrator'])
        self.assertEqual(self.events.count('disable'), 1)
        self.assertFalse(self.reports)

    def test_old_state_cannot_target_an_unrelated_installation(self):
        Path(self.config['state']).write_text(json.dumps({'users': {'old': {'external_id': self.user_id}}}))
        with self.assertRaises(ValueError):
            self.run_once()
        self.assertFalse(self.events)


if __name__ == '__main__':
    unittest.main()
