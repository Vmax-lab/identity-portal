"""Portal entry visibility is independent of existing media accounts and Tail ownership."""
from copy import deepcopy
import re
import time
import unittest
from unittest.mock import patch

from identity.worker import collect
import test_network as fixtures


class RoleEntryTests(unittest.TestCase):
    setUp = fixtures.NetworkTests.setUp
    tearDown = fixtures.NetworkTests.tearDown
    login = fixtures.NetworkTests.login
    post = fixtures.NetworkTests.post

    def media(self):
        result = self.client.get('/internal/media/desired', headers={'Authorization': 'Bearer synthetic-agent'})
        self.assertEqual(result.status_code, 200)
        return {item['id']: item for item in result.json['users']}

    def test_roles_control_all_entry_surfaces_and_both_issuance_routes(self):
        for role, value, sites in [('owner', True, 'smte'), ('network_admin', True, 'smt'),
                                   ('amax_role', 'admin', 'sm'), ('portal_admin', True, 'sme'),
                                   ('amax_role', 'member', 'sm')]:
            with self.subTest(role=role, value=value):
                attrs = self.directory.members[2]['attributes']['portal']
                for field in ('owner', 'network_admin', 'amax_role', 'portal_admin'):
                    attrs.pop(field, None)
                attrs[role] = value
                attrs['grants'] = {'amax': {'state': 'deny'}, 'mission': {'state': 'deny'},
                                   'network': {'state': 'allow'}, 'media': {'state': 'allow', 'revision': 'keep'}}
                self.login(2)
                expected = {app for key, app in zip('smte', ['amax', 'mission', 'network', 'media']) if key in sites}
                home = self.client.get('/').text
                self.assertIn(f'data-mix="{sites}"', home)
                self.assertEqual(set(re.findall('data-app-id="(.*?)"', home)), expected)
                self.assertEqual(set(re.findall('data-site="(.*?)"', home)), expected | {'portal'})
                self.assertEqual({a['id'] for a in self.client.get('/api/me').json['apps']}, expected)
                media = self.media().get('id2')
                self.assertEqual(bool(media and media['allowed']), 'e' in sites)
                account = self.client.get('/account').text
                self.assertEqual(set(re.findall('<article class="svc-row" id="(.*?)"', account)), expected)
                self.assertIn('href="/network"', account)
                self.assertNotIn('自助领取', account)
                personal = self.client.get('/network')
                self.assertEqual(personal.status_code, 200)
                self.assertIn('My device', personal.text)
                manager = 't' in sites
                self.assertEqual('href="/manage/network/new"' in personal.text, manager)
                self.assertNotIn('href="/network/new"', personal.text)
                self.assertNotIn('组网资格', personal.text)
                self.network.calls.clear()
                former = self.post('/network/key', os='unix', member_id='id3', lab='false')
                self.assertEqual(former.status_code, 403)
                self.assertIn('添加设备请找网络管理员', former.text)
                old = self.client.get('/network/new')
                page = self.client.get('/manage/network/new')
                code = self.post('/manage/network/key', member_id='id3', lab='false', os='unix')
                if manager:
                    self.assertEqual((old.status_code, old.location), (302, '/manage/network/new'))
                    self.assertEqual((page.status_code, code.status_code), (200, 200))
                    self.assertEqual(self.network.keys[-1]['aclTags'], ['tag:p02'])
                else:
                    for response in (old, page, code):
                        self.assertEqual(response.status_code, 403)
                        self.assertIn('添加设备请找网络管理员', response.text)
                    self.assertEqual(self.network.calls, [])

    def test_role_loss_is_immediate_and_disabled_member_is_locked_out(self):
        attrs = self.directory.members[2]['attributes']['portal']
        attrs['network_admin'] = True
        self.login(2)
        self.assertEqual(self.client.get('/manage/network/new').status_code, 200)
        old = self.client
        self.client = self.app.test_client()
        self.login(1)
        self.assertEqual(self.post('/manage/roles', user_pk='2', network_admin='false').status_code, 302)
        self.assertEqual(attrs['amax_role'], 'admin')
        self.assertEqual(old.get('/manage/network/new').status_code, 401)
        self.login(2)
        self.assertNotIn('data-app-id="network"', self.client.get('/').text)
        self.assertEqual(self.post('/manage/network/key', member_id='id2', lab='false').status_code, 403)
        self.directory.members[2]['is_active'] = False
        self.assertIsNone(self.client.get('/api/me').json['user'])
        self.assertEqual(self.client.get('/network').status_code, 401)
        self.assertFalse(any(m != 'GET' for m, _, _ in self.network.calls))

    def test_contact_names_are_current_and_limited_to_enabled_network_managers(self):
        self.login(3)
        self.assertNotIn('Member 2', self.client.get('/network').text)
        attrs = self.directory.members[2]['attributes']['portal']
        attrs['network_admin'] = True
        self.assertIn('Member 1、Member 2', self.client.get('/network').text)
        self.directory.members[2]['is_active'] = False
        self.assertNotIn('Member 2', self.client.get('/network').text)

    def test_shared_devices_and_unused_codes_alone_do_not_add_an_account_link(self):
        self.directory.members[2]['attributes']['portal']['amax_role'] = 'member'
        self.network.nodes[1]['tags'] = ['tag:lab']
        self.login(2)
        self.assertIn('#22', self.client.get('/network').text)
        self.assertNotIn('href="/network"', self.client.get('/account').text)
        self.network.nodes[1]['tags'] = []
        self.assertNotIn('href="/network"', self.client.get('/account').text)
        self.network.nodes[1]['tags'] = ['tag:p01']
        self.assertIn('href="/network"', self.client.get('/account').text)
        self.assertNotIn('href="/network"', self.client.get('/').text)

    def test_role_changes_rotate_media_revision_despite_residual_flag(self):
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['legacy_media'] = True
        self.login(1)
        revisions = set()
        for value in ('true', 'false', 'true'):
            self.assertEqual(self.post('/manage/roles', user_pk='3', portal_admin=value).status_code, 302)
            self.assertEqual('id3' in self.media(), value == 'true')
            current = self.directory.user(3)['attributes']['portal']
            revisions.add(current['media_role_revision'])
            self.assertNotIn('media', current['grants'])
        self.assertEqual(len(revisions), 3)

    def test_no_grant_required_for_ownership_and_no_expiry_on_sync(self):
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['grants'] = {}
        self.login(1)
        self.assertEqual(self.post('/manage/network/key', member_id='id3', lab='false').status_code, 200)
        code = self.network.keys[-1]
        self.network.nodes[1]['tags'] = list(code['aclTags'])
        self.network.nodes[0]['tags'] = ['tag:lab']
        self.assertEqual(self.post('/manage/grant', user_pk='3', app_id='network', action='deny').status_code, 405)
        self.assertEqual(self.client.get('/manage/network/members').status_code, 404)
        self.assertNotIn('能用的服务', self.client.get('/manage').text)
        self.assertIn('Tail 设备', self.client.get('/manage/members/id3').text)
        before = deepcopy((self.network.nodes, self.network.keys))
        self.network.calls.clear()
        # The publisher creates the shared web login tables before the first callback.
        collect(self.app.extensions['portal_config']['projection'], self.directory, 0)
        oidc = self.app.extensions['authlib.integrations.flask_client'].identity
        token = {'userinfo': {'portal_pk': 3, 'team_id': 'id3', 'sid': 'sample-login',
                              'auth_time': int(time.time())}, 'id_token': 'synthetic'}
        self.client = self.app.test_client()
        with patch.object(oidc, 'authorize_access_token', return_value=token):
            self.assertEqual(self.client.get('/auth/callback').status_code, 302)
        collect(self.app.extensions['portal_config']['projection'], self.directory, 0)
        for path in ('/', '/account', '/api/me', '/api/network/summary', '/network'):
            self.assertEqual(self.client.get(path).status_code, 200)
        page = self.client.get('/network').text
        self.assertIn('要添加设备，找网络管理员要接入码', page)
        self.assertIn('Member 1', page)
        self.assertNotIn('Member 2', page)
        self.assertIn('My device', page)
        self.assertIn('Other device', page)
        self.assertIn('#'+code['id'], page)
        self.assertEqual((self.network.nodes, self.network.keys), before)
        self.assertFalse(any(m != 'GET' for m, _, _ in self.network.calls))
        self.assertEqual(self.directory.user(3)['attributes']['portal']['grants'], {})
        csrf = self.client.get('/api/me').json['csrf']
        self.assertEqual(self.post('/network/key/revoke', csrf=csrf, id=code['id']).status_code, 302)
        self.assertEqual(self.post('/network/node', csrf=csrf, id='20', action='rename', name='new-name').status_code, 302)
