from copy import deepcopy
from pathlib import Path
import tempfile
import requests
import unittest
from unittest.mock import patch
from identity.media_worker import MediaWorker

class MediaWorkerTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.worker=MediaWorker({'state':str(Path(self.temp.name)/'media.json'),
            'excluded_ids':['legacy'], 'ldap_provider_id':'native-ldap','viewer_policy':{'IsAdministrator':False,'EnableContentDeletion':False}})
        self.calls=[]
        self.worker.call=lambda *args:self.calls.append(args)
        self.snapshot={'generated_at':100,'lease_seconds':90,'users':[{'id':'member','username':'newmember','allowed':True,'epoch':'one','revision':'first','external_id':None}]}
    def tearDown(self):self.temp.cleanup()
    def user(self,identity='created',admin=False,provider='native-ldap'):
        return {'Id':identity,'Name':'newmember','Policy':{'IsAdministrator':admin,'AuthenticationProviderId':provider,'IsDisabled':False}}
    def test_no_existing_account_is_claimed_by_name(self):
        self.worker.reconcile(self.snapshot,{'old':self.user('old')},100)
        self.assertEqual(self.calls,[]);self.assertEqual(self.worker.state['users'],{})
    def test_unmanaged_username_collision_does_not_stop_later_members_lease_renewal(self):
        self.worker.reconcile(self.snapshot, {}, 100)
        self.worker.reconcile(self.snapshot, {'created': self.user()}, 101)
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
                            for call in self.calls if call[0] == 'emby'))
    def test_only_reserved_native_ldap_users_are_bound_without_losing_history(self):
        self.worker.reconcile(self.snapshot,{},100)
        self.assertIsNone(self.calls[-1][-1]['external_id'])
        self.worker.reconcile(self.snapshot,{'created':self.user()},101)
        self.assertEqual(self.worker.state['users']['member']['external_id'],'created')
        self.assertFalse(any(call[1]=='DELETE' for call in self.calls))
    def test_legacy_administrator_is_never_changed(self):
        self.worker.reconcile(self.snapshot,{},100);self.calls.clear()
        with self.assertLogs(level='WARNING'):
            self.worker.reconcile(self.snapshot,{'legacy':self.user('legacy',True)},101)
        self.assertEqual(self.calls,[])
    def linked_pair(self):
        self.worker.config.update(ldap_plugin_id='mock', ldap_expected={})
        self.snapshot['users'].append(dict(self.snapshot['users'][0], id='second', username='other'))
        users = [self.user('first'), dict(self.user('second'), Name='other')]
        self.worker.reconcile(self.snapshot, {}, 100)
        self.worker.reconcile(self.snapshot, {u['Id']: u for u in users}, 101)
        for user in users:
            user['Policy'].update(self.worker.config['viewer_policy'])
        self.calls.clear()

        def call(service, method, path, data=None):
            if method == 'GET':
                return deepcopy({'/Users': users, '/desired': self.snapshot,
                                 '/Plugins/mock/Configuration': {'NewUserPolicy': self.worker.config['viewer_policy']}}[path])
            self.calls.append((service, method, path, data))
            if service == 'emby':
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

    def test_two_members_cannot_reserve_the_same_name(self):
        wanted = self.snapshot['users'][0]
        self.snapshot['users'].extend([dict(wanted, id='duplicate', username='NewMember'),
                                       dict(wanted, id='second', username='other')])
        with self.assertLogs(level='WARNING') as logs:
            self.worker.reconcile(self.snapshot, {}, 100)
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
                self.assertEqual(self.worker.state['users']['member'], stored)
                self.assertEqual([c[-1]['user_id'] for c in self.calls], ['second'])

    def test_conflicting_name_still_expires_only_the_original_ordinary_id(self):
        users = self.linked_pair()
        users[0]['Name'] = 'changed'
        users.append(self.user('replacement'))
        for now in (190, 191):
            self.snapshot['generated_at'] = now
            with patch('time.time', return_value=now), self.assertLogs(level='WARNING'):
                self.worker.tick()
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [now == 191, False, False])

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
        if service == 'emby':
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
            self.assertIn(service, logs.output[0])
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [now >= 191, False])
        saved = MediaWorker(self.worker.config).state['users']
        self.assertEqual([saved[k]['lease_until'] for k in ('member', 'second')], [191, 295])
        self.assertEqual([c[-1]['user_id'] for c in self.calls if c[0] == 'portal'], ['second'] * 4)

    def test_portal_refuses_one_report(self):
        self.rejected_member('portal')

    def test_emby_refuses_one_policy(self):
        self.rejected_member('emby')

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
            self.assertEqual([u['Policy']['IsDisabled'] for u in users], [True, True])
            for user in users:
                user['Policy']['IsDisabled'] = False

    def test_revocation_disables_only_the_mapped_viewer(self):
        self.worker.reconcile(self.snapshot,{},100)
        self.worker.reconcile(self.snapshot,{'created':self.user()},101);self.calls.clear()
        self.snapshot['users'][0].update(allowed=False,revision='revoked')
        self.worker.reconcile(self.snapshot,{'created':self.user()},102)
        policies=[x[-1] for x in self.calls if x[0]=='emby']
        self.assertEqual(len(policies),1);self.assertTrue(policies[0]['IsDisabled'])
    def test_small_clock_skew_still_allows_a_fresh_grant(self):
        self.worker.reconcile(self.snapshot,{},96)
        self.assertEqual(self.worker.state['users']['member']['lease_until'],186)
    def test_large_future_clock_offset_does_not_open_an_account(self):
        with self.assertRaises(RuntimeError):self.worker.reconcile(self.snapshot,{},94)
        self.assertEqual(self.calls,[])
    def test_stale_entitlements_cannot_open_an_account(self):
        with self.assertRaises(RuntimeError):self.worker.reconcile(self.snapshot,{},200)
        self.assertEqual(self.calls,[])

if __name__=='__main__':unittest.main()
