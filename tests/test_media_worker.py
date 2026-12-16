from copy import deepcopy
from pathlib import Path
import tempfile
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
        with self.assertRaises(RuntimeError):self.worker.reconcile(self.snapshot,{'legacy':self.user('legacy',True)},101)
        self.assertEqual(self.calls,[])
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
