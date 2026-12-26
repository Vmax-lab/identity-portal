"""Per-member detail route (/manage/members/<member_id>): permission-trimmed sections,
stable business-ID lookup (including duplicate display names), degraded device block
('暂时读不到', never zero), and unchanged existing list/mutation behavior."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import unittest

from flask import template_rendered

from identity.app import create_app
from identity.network import NetworkError
import test_http_permissions as fixtures
from test_network import FakeNetwork


@contextmanager
def captured_templates(app):
    recorded = []

    def record(sender, template, context, **extra):
        recorded.append((template.name, context))

    template_rendered.connect(record, app)
    try:
        yield recorded
    finally:
        template_rendered.disconnect(record, app)


class MemberPageTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.network = FakeNetwork()
        self.app.extensions['headscale'] = self.network
        self.directory.members[1]['attributes']['portal']['headscale_user_id'] = '101'
        self.directory.members[2]['attributes']['portal']['headscale_user_id'] = '202'
        self.directory.members[3]['attributes']['portal']['grants'] = {'network': {'state': 'allow'}}

    def fetch(self, path):
        with captured_templates(self.app) as templates:
            response = self.client.get(path)
        return response, templates[-1] if templates else (None, {})

    def add_member(self, pk, *, member_id, username, name, active=True, realname=True, **portal_extra):
        portal = {'id': member_id, 'grants': {}, **portal_extra}
        if realname:
            portal['realname'] = {'cohort': '24', 'advisor': '示例导师', 'name': name}
        self.directory.members[pk] = {
            'pk': pk, 'username': username, 'name': name, 'is_active': active,
            'password_change_date': '2026-01-01T00:00:00Z', 'attributes': {'portal': portal},
        }

    def test_owner_sees_profile_roles_services_devices_and_account_without_secrets(self):
        past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self.network.nodes[1]['online'] = True
        self.network.nodes.append({**self.network.node('21', 'Revoked laptop', self.network.users[1]), 'expiry': past})
        self.directory.members[1]['attributes']['portal']['amax_role'] = 'admin'
        self.login(1)
        response, (tpl, ctx) = self.fetch('/manage/members/id2')
        self.assertEqual((response.status_code, tpl), (200, 'manage.html'))
        self.assertTrue(ctx['single_member'])
        self.assertFalse(ctx['network_only'])
        self.assertEqual(ctx['list_path'], '/manage')
        self.assertEqual([u['pk'] for u in ctx['users']], [2])
        detail = ctx['member']
        self.assertEqual(set(detail), {'profile', 'roles', 'services', 'devices', 'compute', 'account'})
        self.assertEqual(detail['profile']['id'], 'id2')
        self.assertEqual(detail['profile']['realname'], {'cohort': '23', 'advisor': '导师', 'name': '成员'})
        self.assertTrue(detail['roles']['editable'])
        self.assertEqual([s['id'] for s in detail['services']], ['amax', 'mission', 'network', 'media'])
        self.assertEqual([s['name'] for s in detail['services']], ['STARGATE', 'Mission', 'Tail', 'Emby'])
        devices = ctx['member_devices']
        self.assertEqual(devices, detail['devices'])
        self.assertEqual((devices['state'], devices['online'], devices['offline'], devices['revoked'], devices['total']),
                         ('ready', 1, 0, 1, 2))
        self.assertEqual([n['label'] for n in devices['nodes']], ['Revoked laptop', 'My device'])
        self.assertEqual([k['id'] for k in devices['keys']], ['22'])
        for secret in ('secret-my-join-key', 'secret-other-join-key', 'secret-enrollment-key', 'secret-device-key'):
            self.assertNotIn(secret, str(devices))
            self.assertNotIn(secret, response.text)
        self.assertNotIn('Other device', str(devices))
        self.assertIn('管理角色', response.text)
        self.assertIn('能用的服务', response.text)
        self.assertIn('Tail 设备', response.text)
        self.assertIn('STARGATE 额度与服务器', response.text)
        self.assertIn('密码与账号', response.text)

    def test_portal_admin_sees_no_devices_block_and_makes_no_network_calls(self):
        self.add_member(4, member_id='id4', username='siteadmin', name='Site Admin', portal_admin=True)
        self.login(4)
        response, (_, ctx) = self.fetch('/manage/members/id3')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ctx['network_only'])
        self.assertNotIn('member_devices', ctx)
        self.assertNotIn('devices', ctx['member'])
        self.assertNotIn('compute', ctx['member'])
        self.assertFalse(ctx['member']['roles']['editable'])
        self.assertFalse(ctx['member']['account']['can_recovery'])
        self.assertTrue(ctx['member']['account']['can_disable'])
        self.assertEqual(self.network.calls, [])
        self.assertNotIn('<h3>Tail 设备</h3>', response.text)
        self.assertNotIn('/manage/network', response.text)
        self.assertNotIn('/manage/roles', response.text)
        self.assertNotIn('生成恢复链接', response.text)

    def test_network_only_admin_sees_trimmed_profile_network_service_and_devices_only(self):
        self.add_member(4, member_id='id4', username='netadmin', name='Net Admin', network_admin=True)
        self.login(4)
        response, (_, ctx) = self.fetch('/manage/members/id2')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ctx['network_only'])
        self.assertEqual(ctx['list_path'], '/manage/network/members')
        detail = ctx['member']
        self.assertEqual(set(detail), {'profile', 'services', 'devices'})
        self.assertNotIn('realname', detail['profile'])
        self.assertNotIn('role_label', detail['profile'])
        self.assertEqual([s['id'] for s in detail['services']], ['network'])
        self.assertEqual(detail['devices']['state'], 'ready')
        self.assertEqual([n['label'] for n in detail['devices']['nodes']], ['My device'])
        for forbidden in ('管理角色', 'STARGATE 额度与服务器', '密码与账号', '生成恢复链接', '停用账号</button>',
                          '永久删除', '导师', '邀请成员', '/manage/settings'):
            self.assertNotIn(forbidden, response.text)

    def test_compute_admin_is_network_only_and_unauthorized_visitors_are_refused(self):
        self.login(3)
        for path in ('/manage/members/id1', '/manage/members/id2', '/manage/members/id3', '/manage/members/no-such'):
            self.assertEqual(self.client.get(path).status_code, 403, path)
        self.assertEqual(self.network.calls, [])
        self.login(2)
        response, (_, ctx) = self.fetch('/manage/members/id1')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ctx['network_only'])
        self.assertEqual(set(ctx['member']), {'profile', 'services', 'devices'})
        # Signed-out visitor receives the sign-in gate with return target preserved.
        gate = self.app.test_client().get('/manage/members/id3')
        self.assertEqual(gate.status_code, 401)
        self.assertIn('next=%2Fmanage%2Fmembers%2Fid3', gate.text)
        self.assertIn('登录后回到：管理', gate.text)

    def test_self_page_keeps_self_protection_rules(self):
        self.login(1)
        response, (_, ctx) = self.fetch('/manage/members/id1')
        self.assertEqual(response.status_code, 200)
        detail = ctx['member']
        self.assertTrue(detail['profile']['mine'])
        self.assertFalse(detail['roles']['editable'])
        self.assertTrue(detail['account']['can_recovery'])
        self.assertFalse(detail['account']['can_disable'])
        self.assertFalse(detail['account']['can_delete'])
        self.assertIn('这是你自己', response.text)
        self.assertNotIn('/manage/roles', response.text)
        self.assertNotIn('停用账号</button>', response.text)

        self.add_member(4, member_id='id4', username='siteadmin', name='Site Admin', portal_admin=True)
        self.login(4)
        response, (_, ctx) = self.fetch('/manage/members/id4')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('account', ctx['member'])
        self.assertTrue(all(not s['can_grant'] for s in ctx['member']['services']))

        self.add_member(5, member_id='id5', username='netadmin', name='Net Admin', network_admin=True)
        self.login(5)
        response, (_, ctx) = self.fetch('/manage/members/id5')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ctx['network_only'])
        self.assertFalse(ctx['member']['services'][0]['can_grant'])

    def test_duplicate_display_names_resolve_strictly_by_stable_member_id(self):
        u_a = {'id': '301', 'name': 'dup-a'}
        u_b = {'id': '401', 'name': 'dup-b'}
        self.network.users.extend([u_a, u_b])
        self.network.nodes.extend([self.network.node('30', 'Device A', u_a), self.network.node('40', 'Device B', u_b)])
        self.add_member(4, member_id='member-dup-a', username='dup-a', name='重名成员', headscale_user_id='301')
        self.add_member(5, member_id='member-dup-b', username='dup-b', name='重名成员', headscale_user_id='401')
        self.login(1)

        resp_a, (_, ctx_a) = self.fetch('/manage/members/member-dup-a')
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(ctx_a['member']['profile']['username'], 'dup-a')
        self.assertEqual([n['label'] for n in ctx_a['member_devices']['nodes']], ['Device A'])
        self.assertIn('@dup-a', resp_a.text)
        self.assertNotIn('@dup-b', resp_a.text)

        resp_b, (_, ctx_b) = self.fetch('/manage/members/member-dup-b')
        self.assertEqual(resp_b.status_code, 200)
        self.assertEqual(ctx_b['member']['profile']['username'], 'dup-b')
        self.assertEqual([n['label'] for n in ctx_b['member_devices']['nodes']], ['Device B'])
        self.assertIn('@dup-b', resp_b.text)
        self.assertNotIn('@dup-a', resp_b.text)

        # Display name and bare numeric pk never resolve a member page.
        self.assertEqual(self.client.get('/manage/members/重名成员').status_code, 404)
        self.assertEqual(self.client.get('/manage/members/4').status_code, 404)

    def test_disabled_member_page_shows_disabled_state_and_safe_actions(self):
        self.directory.members[3]['is_active'] = False
        self.directory.members[3]['attributes']['portal']['headscale_user_id'] = '202'
        self.login(1)
        response, (_, ctx) = self.fetch('/manage/members/id3')
        self.assertEqual(response.status_code, 200)
        detail = ctx['member']
        self.assertFalse(detail['profile']['is_active'])
        self.assertFalse(detail['roles']['editable'])
        self.assertFalse(detail['account']['can_recovery'])
        self.assertTrue(detail['account']['can_enable'])
        self.assertTrue(detail['account']['can_delete'])
        self.assertTrue(all(s['access']['state'] == 'disabled' for s in detail['services']))
        self.assertIn('已停用', response.text)
        self.assertIn('重新启用', response.text)
        self.assertNotIn('生成恢复链接', response.text)
        self.assertNotIn('/manage/roles', response.text)

    def test_network_outage_degrades_only_devices_block_to_unavailable_never_zero(self):
        def down(method, path, data=None):
            raise NetworkError('网络管理暂时无法连接，请稍后查看。')

        self.network.call = down
        self.login(1)
        with self.assertLogs(self.app.logger, 'WARNING'):
            response, (_, ctx) = self.fetch('/manage/members/id2')
        self.assertEqual(response.status_code, 200)
        # Profile, roles, services and account blocks stay intact.
        self.assertEqual(ctx['member']['profile']['username'], 'member2')
        self.assertIn('roles', ctx['member'])
        self.assertIn('services', ctx['member'])
        self.assertIn('account', ctx['member'])
        devices = ctx['member_devices']
        self.assertEqual(devices['state'], 'unavailable')
        self.assertEqual(devices['message'], '暂时读不到')
        self.assertIsNone(devices['nodes'])
        self.assertIsNone(devices['keys'])
        self.assertIsNone(devices['total'])
        self.assertIsNone(devices['online'])
        self.assertIsNone(devices['offline'])
        self.assertIsNone(devices['revoked'])

        # Unlinked member explicitly reports '未关联' without calling Headscale.
        self.network.calls = []
        resp_unlinked, (_, ctx_unlinked) = self.fetch('/manage/members/id3')
        self.assertEqual(resp_unlinked.status_code, 200)
        self.assertEqual(ctx_unlinked['member_devices']['state'], 'unlinked')
        self.assertEqual(ctx_unlinked['member_devices']['message'], '未关联')
        self.assertIsNone(ctx_unlinked['member_devices']['total'])

        # Linked member with zero devices on a healthy Headscale explicitly reports '暂无设备' and total=0.
        self.network.call = FakeNetwork.call.__get__(self.network)
        self.network.users.append({'id': '303', 'name': 'member3'})
        self.directory.members[3]['attributes']['portal']['headscale_user_id'] = '303'
        resp_empty, (_, ctx_empty) = self.fetch('/manage/members/id3')
        self.assertEqual(resp_empty.status_code, 200)
        self.assertEqual(ctx_empty['member_devices']['state'], 'empty')
        self.assertEqual(ctx_empty['member_devices']['message'], '暂无设备')
        self.assertEqual(ctx_empty['member_devices']['total'], 0)

    def test_owner_only_blocks_delegated_admins_on_member_page(self):
        self.add_member(4, member_id='id4', username='both', name='Both', portal_admin=True, network_admin=True)
        config = dict(self.app.extensions['portal_config'], owner_only=True)
        self.app = create_app(config, self.directory)
        self.client = self.app.test_client()
        self.login(4)
        self.assertEqual(self.client.get('/manage/members/id3').status_code, 403)
        self.login(1)
        response, (_, ctx) = self.fetch('/manage/members/id3')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ctx['member']['roles']['owner_only'])
        self.assertTrue(all(item['paused'] == (item['key'] != 'amax_role') for item in ctx['member']['roles']['items']))

    def test_existing_list_and_post_actions_still_work_and_optional_member_return_is_safe(self):
        self.login(1)
        self.assertEqual(self.client.get('/manage').status_code, 200)
        self.assertEqual(self.client.get('/manage/network/members').status_code, 200)
        # Default POST redirects stay unchanged.
        self.assertEqual(self.post('/manage/grant', user_pk='3', app_id='amax', action='deny').location, '/manage')
        self.assertEqual(self.post('/manage/roles', user_pk='3', amax_role='admin').location, '/manage')
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').location, '/manage')
        # Optional next=/manage/members/<id> returns to the member page, never to external hosts or deleted members.
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='true', next='/manage/members/id3').location,
                         '/manage/members/id3')
        self.assertEqual(self.post('/manage/grant', user_pk='3', app_id='amax', action='inherit',
                                   next='/manage/members/id3').location, '/manage/members/id3')
        self.assertEqual(self.post('/manage/roles', user_pk='3', amax_role='member',
                                   next='https://evil.example/x').location, '/manage')
        self.assertEqual(self.post('/manage/account', user_pk='3', action='delete',
                                   next='/manage/members/id3').location, '/manage')


if __name__ == '__main__':
    unittest.main()
