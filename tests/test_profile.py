from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from unittest.mock import Mock, patch

from identity.directory import DirectoryError
import test_http_permissions as fixtures


class ProfileTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.login(3)
        self.publish = self.app.extensions['publish'] = Mock(return_value=True)

    def save(self, **fields):
        data = {'cohort': '2026', 'advisor': '样例导师', 'real_name': '样例成员', **fields}
        return self.post('/account/profile', **data)

    def test_one_update_contains_both_names_and_only_own_profile_changes(self):
        self.directory.members[3]['attributes']['other'] = {'retain': True}
        expected = self.directory.user(3)['attributes']
        expected['portal']['realname'] = {'cohort': '26', 'advisor': '样例导师', 'name': '样例成员'}
        response = self.save(user_pk='1', owner='true', portal_admin='true', name='ignored', next='/')
        self.assertEqual(response.location, '/')
        self.assertEqual(self.directory.calls, [
            ('PATCH', 'core/users/3/', {'attributes': expected, 'name': '样例成员'})])
        self.publish.assert_called_once_with()
        user = self.client.get('/api/me').json['user']
        self.assertEqual(user['name'], user['realname']['name'])
        self.assertIn('value="样例成员"', self.client.get('/account').text)
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT operation,detail FROM audit')],
                             [('profile.realname', '{}')])

    def test_patch_rejected_never_leaves_display_only_change(self):
        before = self.directory.user(3)
        with patch.object(self.directory, 'call', side_effect=DirectoryError('unavailable')) as call, \
                patch.object(self.directory, 'applications', side_effect=DirectoryError('unavailable')):
            response = self.save()
        self.assertEqual(response.status_code, 503)
        self.assertIn('无法确认实名是否已保存', response.text)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(set(call.call_args.kwargs['data']), {'name', 'attributes'})
        self.assertEqual(self.directory.user(3), before)
        self.publish.assert_not_called()
        with self.app.extensions['workflow'].connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM audit').fetchone())

    def test_lost_reply_after_commit_does_not_retry_or_revert(self):
        call = self.directory.call
        def lose_reply(*args, **kwargs):
            call(*args, **kwargs)
            raise DirectoryError('lost reply')
        with patch.object(self.directory, 'call', side_effect=lose_reply):
            response = self.save()
        self.assertEqual(response.status_code, 503)
        self.assertIn('重新打开账号与安全核对', response.text)
        self.assertEqual(len(self.directory.calls), 1)
        self.publish.assert_not_called()
        user = self.client.get('/api/me').json['user']
        self.assertEqual((user['name'], user['realname']['name']), ('样例成员', '样例成员'))

    def test_profile_refreshes_attributes_after_concurrent_role_edit(self):
        # The request has read its user for authentication, but has not
        # acquired the directory write lock. Finish a management edit first.
        read = self.directory.user
        authenticated = Event()
        def signal_read(pk):
            result = read(pk)
            authenticated.set()
            return result
        def edit(attrs):
            attrs.update(network_admin=True, amax_role='admin', grants={'media': {'state': 'allow'}})
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.directory, 'user', side_effect=signal_read):
            with self.directory.lock:
                result = pool.submit(self.save)
                self.assertTrue(authenticated.wait(5))
                self.directory.update_portal(3, edit)
            self.assertEqual(result.result(timeout=5).status_code, 302)
        role, profile = self.directory.calls
        self.assertEqual(set(role[2]), {'attributes'})
        attrs = profile[2]['attributes']['portal']
        self.assertIs(attrs['network_admin'], True)
        self.assertEqual(attrs['amax_role'], 'admin')
        self.assertEqual(attrs['grants'], {'media': {'state': 'allow'}})
        self.assertEqual(attrs['realname']['name'], '样例成员')

    def test_saved_but_pending_goes_to_account_even_from_home(self):
        self.publish.return_value = False
        del self.directory.members[3]['attributes']['portal']['realname']
        response = self.save(next='/')
        self.assertEqual(response.location, '/account')
        page = self.client.get(response.location)
        self.assertIn('目录已更新，业务平台尚未同步', page.text)
        self.assertNotIn('各平台显示为', page.text)
        self.assertIn('value="样例成员"', page.text)
        self.assertEqual(len(self.directory.calls), 1)

    def test_name_boundaries_and_invalid_input(self):
        for field in ('real_name', 'advisor'):
            for invalid in ('', '甲 乙', '甲-乙', '例'*17):
                self.assertEqual(self.save(**{field: invalid}).status_code, 400)
        for cohort in ('２０２６', '19A9', '1999', '0'):
            self.assertEqual(self.save(cohort=cohort).status_code, 400)
        self.assertEqual(self.directory.calls, [])
        self.publish.assert_not_called()
        for length in (1, 16):
            value = '例'*length
            self.assertEqual(self.save(advisor=value, real_name=' '+value+' ').status_code, 302)
            self.assertEqual(self.directory.calls[-1][2]['name'], value)
