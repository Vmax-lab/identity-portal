from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import unittest
import requests
from identity.network import Headscale, NetworkError
import test_http_permissions as fixtures


class FakeNetwork:
    config = {'server_url': 'https://network.example', 'allowed_tags': ['tag:owner', 'tag:member']}
    def __init__(self):
        self.config = dict(type(self).config)
        self.calls = []
        self.users = [{'id':'101','name':'member1'}, {'id':'202','name':'member2'}]
        self.nodes = [self.node('10', 'Other device', self.users[0]), self.node('20', 'My device', self.users[1])]
        self.keys = [{'id':'11','key':'secret-other-join-key','user':self.users[0]},
                     {'id':'22','key':'secret-my-join-key','user':self.users[1]}]

    def node(self, identity, name, user):
        # The native API labels tagged nodes with a pseudo-user, while the
        # enrollment key retains the enrolling user's real ID.
        return {'id':identity,'name':name,'tags':[],
                'user':{'id':'0','name':'tagged-devices'}, 'nodeKey':'secret-device-key',
                'preAuthKey':{'user':user,'key':'secret-enrollment-key'}}

    def call(self, method, path, data=None):
        self.calls.append((method, path, deepcopy(data)))
        if path == 'user':
            if method == 'GET': return {'users':deepcopy(self.users)}
            user = {'id':str((len(self.users)+1)*101),'name':data['name']}
            self.users.append(user)
            return {'user':deepcopy(user)}
        if path == 'node': return {'nodes':deepcopy(self.nodes)}
        if path.startswith('node/'):
            identity = path.split('/')[1]
            node = next((n for n in self.nodes if n['id'] == identity), None)
            if node is None: return {'node':None}
            if method == 'DELETE': self.nodes.remove(node)
            elif path.endswith('/tags'):
                assert method == 'POST' and data['tags']
                node['tags'] = sorted(set(data['tags']))
            elif '/rename/' in path: node['givenName'] = path.rsplit('/', 1)[1]
            elif method == 'POST': node['expiry'] = datetime.now(timezone.utc).isoformat()
            return {'node':deepcopy(node)}
        if path == 'preauthkey':
            if method == 'GET': return {'preAuthKeys':deepcopy(self.keys)}
            key = {'id':str(len(self.keys)+30),'key':'secret-new-join-key',
                   **deepcopy(data)}
            if data.get('user'):
                key['user'] = next(u for u in self.users if u['id'] == data['user'])
            self.keys.append(key)
            return {'preAuthKey':deepcopy(key)}
        if path == 'preauthkey/expire':
            next(k for k in self.keys if k['id'] == data['id'])['expiration'] = datetime.now(timezone.utc).isoformat()
            return {}
        raise AssertionError((method, path, data))


class NetworkTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post
    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.network = FakeNetwork()
        self.app.extensions['headscale'] = self.network
        for pk, identity in [(1, '101'), (2, '202')]:
            self.directory.members[pk]['attributes']['portal']['headscale_user_id'] = identity
        for member in self.directory.members.values():
            member['attributes']['portal'].setdefault('grants', {})['network'] = {'state': 'allow'}

    def test_members_see_only_their_devices_and_codes(self):
        self.login(2)
        response = self.client.get('/network')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'My device', response.data)
        self.assertNotIn(b'Other device', response.data)
        self.assertIn(b'#22', response.data)
        self.assertNotIn(b'#11', response.data)
        self.assertNotIn(b'name="group"', response.data)
        for secret in [b'secret-my-join-key', b'secret-other-join-key', b'secret-enrollment-key', b'secret-device-key']:
            self.assertNotIn(secret, response.data)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))

    def test_members_cannot_mutate_someone_elses_devices_or_keys(self):
        self.login(2)
        for action in ['expire', 'delete']:
            self.assertEqual(self.post('/network/node', id='10', action=action).status_code, 403)
        self.assertEqual(self.post('/network/key/revoke', id='11').status_code, 403)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))
        self.assertEqual(len(self.network.nodes), 2)

    def test_member_can_expire_delete_own_device_and_revoke_own_key(self):
        self.login(2)
        for action in ['expire', 'delete']:
            response = self.post('/network/node', id='20', action=action)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, '/network')
        self.assertEqual(self.post('/network/key/revoke', id='22').status_code, 302)
        self.assertIn(('POST','preauthkey/expire',{'id':'22'}), self.network.calls)
        self.assertEqual([n['id'] for n in self.network.nodes], ['10'])

    def test_first_key_creates_own_native_user_and_cannot_target_another(self):
        self.login(3)
        self.assertEqual(self.client.get('/network').status_code, 200)
        self.assertFalse(any(method == 'POST' for method, _, _ in self.network.calls))
        self.assertNotIn('member3', [u['name'] for u in self.network.users])
        before = datetime.now(timezone.utc)
        response = self.post('/network/key', group='101', tags='tag:server')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'secret-new-join-key', response.data)
        self.assertIn(b'href="/network"', response.data)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertIn(('POST','user',{'name':'member3'}), self.network.calls)
        posted = [data for method, path, data in self.network.calls if (method,path) == ('POST','preauthkey')][-1]
        self.assertEqual(posted['user'], '303')
        self.assertEqual(posted['aclTags'], ['tag:p01'])
        self.assertFalse(posted['reusable'])
        self.assertFalse(posted['ephemeral'])
        seconds = (datetime.fromisoformat(posted['expiration'])-before).total_seconds()
        self.assertGreaterEqual(seconds, 3600)
        self.assertLess(seconds, 3602)
        self.assertEqual(self.network.keys[-1]['user']['name'], 'member3')
        self.assertEqual(self.directory.user(3)['attributes']['portal']['headscale_user_id'], '303')
        self.assertEqual(self.post('/network/key').status_code, 200)
        self.assertEqual(sum((method,path)==('POST','user') for method,path,_ in self.network.calls), 1)
        with self.app.extensions['workflow'].connect() as db:
            self.assertNotIn('secret-new-join-key', str([tuple(r) for r in db.execute('SELECT * FROM audit')]))

    def test_existing_user_is_reused_and_personal_node_uses_current_owner(self):
        self.network.nodes[1]['user'] = self.network.users[1]
        self.network.nodes[1]['tags'] = []
        self.network.nodes[1]['preAuthKey']['user'] = self.network.users[0]
        self.login(2)
        self.assertIn(b'My device', self.client.get('/network').data)
        self.assertEqual(self.post('/network/key').status_code, 200)
        self.assertFalse(any((method,path)==('POST','user') for method,path,_ in self.network.calls))
        self.assertEqual(self.post('/network/node', id='20', action='expire').status_code, 302)

    def test_native_node_without_display_user_uses_its_enrollment_user(self):
        self.network.nodes[1]['user'] = None
        self.login(2)
        self.assertIn(b'My device', self.client.get('/network').data)
        self.assertEqual(self.post('/network/node', id='20', action='expire').status_code, 302)

    def test_same_name_or_recreated_member_cannot_claim_an_existing_native_user(self):
        del self.directory.members[2]['attributes']['portal']['headscale_user_id']
        self.directory.members[2]['attributes']['portal']['id'] = 'new-portal-identity'
        self.login(2)
        response = self.client.get('/network')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'My device', response.data)
        self.assertNotIn(b'#22', response.data)
        response = self.post('/network/key')
        self.assertEqual(response.status_code, 400)
        self.assertIn('请联系所有者手动关联', response.text)
        self.assertEqual(self.post('/network/node', id='20', action='delete').status_code, 403)
        self.assertEqual(self.post('/network/key/revoke', id='22').status_code, 403)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))

    def test_bound_id_survives_name_changes_without_using_a_matching_name(self):
        self.directory.members[2]['username'] = 'member1'
        self.network.users[1]['name'] = 'renamed-native-user'
        self.login(2)
        response = self.client.get('/network')
        self.assertIn(b'My device', response.data)
        self.assertNotIn(b'Other device', response.data)
        self.assertEqual(self.post('/network/key').status_code, 200)
        self.assertEqual(self.network.keys[-1]['user']['id'], '202')

    def test_network_denial_disable_and_delete_expire_only_bound_members_devices_and_keys(self):
        for action in ('deny', 'disable', 'delete'):
            with self.subTest(action=action):
                self.network = FakeNetwork()
                self.app.extensions['headscale'] = self.network
                self.login(1)
                if action == 'deny':
                    response = self.post('/manage/grant', user_pk='2', app_id='network', action='deny')
                elif action == 'disable':
                    response = self.post('/manage/account', user_pk='2', enabled='false')
                else:
                    response = self.post('/manage/account', user_pk='2', action='delete')
                self.assertEqual(response.status_code, 302)
                self.assertIn('expiry', self.network.nodes[1])
                self.assertIn('expiration', self.network.keys[1])
                self.assertNotIn('expiry', self.network.nodes[0])
                self.assertNotIn('expiration', self.network.keys[0])

    def test_unbound_account_does_not_revoke_same_named_native_user(self):
        del self.directory.members[2]['attributes']['portal']['headscale_user_id']
        self.login(1)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertEqual(self.network.calls, [])

    def test_headscale_username_error_is_explained_without_an_upstream_response_leak(self):
        self.directory.members[3]['username'] = '123member'
        self.login(3)
        api = Headscale({'url': 'https://network-api.example', 'api_key': 'synthetic', **FakeNetwork.config})
        self.app.extensions['headscale'] = api
        for status, message, explanation in [(400, 'username must start with a letter', '不能以数字开头'),
                                             (500, 'username cannot start with a number', '不能以数字开头'),
                                             (500, 'failed to create user: username cannot start with a number', '不能以数字开头'),
                                             (400, 'invalid name', '网络服务不接受这个用户名。')]:
            with self.subTest(status=status):
                listing, rejected = requests.Response(), requests.Response()
                listing.status_code, listing._content = 200, b'{"users":[]}'
                rejected.status_code = status
                rejected._content = ('{"message":"'+message+'", "secret":"never-render"}').encode()
                with patch.object(api.http, 'request', side_effect=[listing, rejected]) as call:
                    response = self.post('/network/key')
                self.assertEqual(response.status_code, 400)
                self.assertIn('用户名', response.text)
                self.assertIn(explanation, response.text)
                self.assertIn('联系所有者', response.text)
                self.assertNotIn('never-render', response.text)
                self.assertEqual(call.call_count, 2)

    def test_service_denial_allows_viewing_but_not_enrollment(self):
        self.directory.members[2]['attributes']['portal']['grants']['network'] = {'state':'deny'}
        self.login(2)
        self.assertEqual(self.client.get('/network').status_code, 200)
        self.assertEqual(self.client.get('/network/new').status_code, 403)
        self.assertEqual(self.post('/network/key').status_code, 403)
        self.assertEqual(self.network.calls, [('GET', 'node', None)])

    def test_role_matrix_in_api_ui_and_direct_routes(self):
        for role, portal, network, label in [
            ({}, False, False, '成员'),
            ({'amax_role':'admin'}, False, True, '网络管理员（随 STARGATE 管理员）'),
            ({'portal_admin':True}, True, False, '站务管理员'),
            ({'network_admin':True}, False, True, '网络管理员'),
            ({'portal_admin':True, 'network_admin':True}, True, True, '站务管理员 · 网络管理员'),
            ({'owner':True}, True, True, '所有者'),
        ]:
            with self.subTest(role=role):
                attrs = self.directory.members[2]['attributes']['portal']
                for key in ['owner','amax_role','portal_admin','network_admin']:
                    attrs.pop(key, None)
                attrs.update(role, grants={})
                self.login(2)
                me = self.client.get('/api/me').json['user']
                self.assertEqual((me['manager'],me['network_manager'],me['role_label']), (portal,network,label))
                account = self.client.get('/account').text
                self.assertIn('<dt>身份</dt><dd>'+label+'</dd>', account)
                self.assertEqual('href="/manage/network"' in account, network)
                self.assertEqual('href="/manage"' in account, portal)
                self.assertEqual(self.client.get('/network').status_code, 200)
                self.assertEqual(self.client.get('/network/new').status_code, 403)
                for path in ('/manage','/manage/settings','/manage/network','/manage/network/new','/manage/network/members'):
                    permitted = network if path.startswith('/manage/network') else portal
                    self.assertEqual(self.client.get(path).status_code, 200 if permitted else 403, path)
                self.assertEqual(self.post('/manage/recovery', user_pk='3').status_code, 200 if role.get('owner') else 403)
                if not network:
                    for path in ('key','key/revoke','node'):
                        self.assertEqual(self.post('/manage/network/'+path).status_code, 403)

    def test_network_manager_only_controls_network_grants_for_normal_members(self):
        self.directory.members[3]['attributes']['portal']['network_admin'] = True
        self.directory.members[2]['attributes']['portal'].pop('amax_role')
        self.login(3)
        page = self.client.get('/manage/network/members')
        self.assertIn('/manage/grant', page.text)
        for field in ('/manage/account','/manage/roles','/manage/recovery','导师','value="media"'):
            self.assertNotIn(field, page.text)
        self.assertEqual(self.post('/manage/grant', user_pk='2', app_id='media', action='allow').status_code, 403)
        result = self.post('/manage/grant', user_pk='2', app_id='network', action='inherit')
        self.assertEqual(result.location, '/manage/network/members')
        self.assertIn('expiry', self.network.nodes[1])
        self.assertEqual(self.post('/manage/network/node', id='10', action='expire').status_code, 302)

    def test_revoking_network_role_or_use_interrupts_existing_portal_sessions(self):
        for admin in (True, False):
            attrs = self.directory.members[2]['attributes']['portal']
            attrs.update(network_admin=admin, amax_role='member')
            self.login(2)
            member = self.client
            self.client = self.app.test_client()
            self.login(1)
            if admin:
                result = self.post('/manage/roles', user_pk='2', network_admin='false')
                self.assertEqual(attrs['grants']['network']['state'], 'allow')
                self.assertEqual(self.network.calls, [])
            else:
                result = self.post('/manage/grant', user_pk='2', app_id='network', action='deny')
                self.assertIn('expiration', self.network.keys[1])
                self.assertIn('expiry', self.network.nodes[1])
            self.assertEqual(result.status_code, 302)
            self.assertEqual(member.get('/account').status_code, 401)
            self.assertIsNone(member.get('/api/me').json['user'])
            self.assertEqual(self.client.get('/manage').status_code, 200)
            self.login(2)
            self.assertEqual(self.client.get('/manage/network').status_code, 403)
            self.assertEqual(self.client.get('/network').status_code, 200)
            self.assertEqual(self.client.get('/network/new').status_code, 200 if admin else 403)

    def test_partial_revocation_reports_progress_without_replaying_the_write(self):
        self.login(1)
        original = self.network.call

        def interrupted(method, path, data=None):
            if path == 'node/20/expire':
                raise NetworkError('unknown')
            return original(method, path, data)

        with patch.object(self.network, 'call', side_effect=interrupted) as calls:
            response = self.post('/manage/grant', user_pk='2', app_id='network', action='deny')
        self.assertEqual(response.status_code, 503)
        self.assertIn('已确认撤销 1 个接入码和 0 台设备', response.text)
        self.assertEqual(sum(c.args[1] == 'node/20/expire' for c in calls.call_args_list), 1)
        self.assertEqual(self.directory.user(2)['attributes']['portal']['grants']['network']['state'], 'allow')

    def test_only_administrators_can_use_the_all_devices_management_routes(self):
        self.directory.members[2]['attributes']['portal']['amax_role'] = 'member'
        for pk in (2, 3):
            self.login(pk)
            self.assertEqual(self.client.get('/manage/network').status_code, 403)
            self.assertEqual(self.post('/manage/network/node', id='10', action='delete').status_code, 403)
        self.assertEqual(self.network.calls, [])
        self.login(1)
        response = self.client.get('/manage/network')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'My device', response.data)
        self.assertIn(b'Other device', response.data)
        self.assertIn('Member 2', response.text)
        self.assertNotIn('Headscale #202', response.text)
        self.assertNotIn(b'secret-', response.data)
        self.assertEqual(self.post('/manage/network/node', id='20', action='expire').status_code, 302)
        self.assertEqual(self.post('/manage/network/node', id='20', action='delete').status_code, 302)

    def test_owner_key_controls_and_path_csrf_guards_remain(self):
        self.login(1)
        self.assertEqual(self.post('/manage/network/key', group='101', tags='tag:server').status_code, 403)
        response = self.post('/manage/network/key', member_id='id1', lab='false')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'secret-new-join-key', response.data)
        self.assertEqual(self.post('/manage/network/node', id='../policy', action='delete').status_code, 400)
        self.assertEqual(self.client.post('/manage/network/node', data={'id':'10','action':'delete'}).status_code, 403)

    def test_rename_checks_ownership_and_name_then_calls_headscale(self):
        self.login(2)
        self.assertEqual(self.post('/network/node', id='10', action='rename', name='mine').status_code, 403)
        for name in ['', '-bad', 'bad-', 'my_laptop', 'a'*64, 'büro']:
            with self.subTest(name=name):
                response = self.post('/network/node', id='20', action='rename', name=name)
                self.assertEqual(response.status_code, 400)
                self.assertIn('小写字母、数字和短横线', response.text)
        self.assertFalse(any('/rename/' in path for _, path, _ in self.network.calls))
        response = self.post('/network/node', id='20', action='rename', name=' Work-Laptop2 ')
        self.assertEqual((response.status_code, response.location), (302, '/network'))
        self.assertIn(('POST', 'node/20/rename/work-laptop2', None), self.network.calls)
        self.assertIn('设备已改名。', self.client.get('/network').text)
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute("SELECT target FROM audit WHERE operation='network.node.rename'").fetchone()[0], '20')
        self.login(1)
        self.assertEqual(self.post('/manage/network/node', id='10', action='rename', name='a'*63).status_code, 302)
        self.assertEqual(self.network.nodes[0]['givenName'], 'a'*63)

    def test_summary_counts_own_devices_and_degrades_to_nulls(self):
        self.network.nodes[1]['online'] = True
        self.network.nodes.append(self.network.node('30', 'My phone', self.network.users[1]))
        self.assertEqual(self.client.get('/api/network/summary').status_code, 401)
        self.login(2)
        response = self.client.get('/api/network/summary')
        self.assertEqual((response.status_code, response.json), (200, {'online': 1, 'total': 2}))
        self.assertEqual(self.network.calls, [('GET', 'node', None)])
        self.assertNotIn('secret', response.text)
        empty = {'online': None, 'total': None}
        self.login(3)
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 0, 'total': 0})
        self.login(2)
        def unavailable(method, path, data=None): raise NetworkError('down')
        self.network.call = unavailable
        self.assertEqual(self.client.get('/api/network/summary').json, empty)
        del self.app.extensions['headscale']
        self.assertEqual(self.client.get('/api/network/summary').json, empty)
        self.app.extensions['headscale'] = FakeNetwork()
        self.directory.members[2]['attributes']['portal']['grants']['network'] = {'state':'deny'}
        self.login(2)
        response = self.client.get('/api/network/summary')
        self.assertEqual((response.status_code, response.json), (200, {'online': 0, 'total': 1}))
        self.assertEqual(self.app.extensions['headscale'].calls, [('GET', 'node', None)])

    def test_new_device_page_and_key_page_preselect_the_system(self):
        self.directory.members[2]['attributes']['portal']['amax_role'] = 'member'
        self.login(2)
        response = self.client.get('/network/new')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'action="/network/key"', response.data)
        self.assertNotIn(b'name="group"', response.data)
        self.assertEqual(self.network.calls, [])
        self.assertIn(b'id="os-win" class="os-r" checked', self.post('/network/key', os='win').data)
        self.assertIn(b'id="os-unix" class="os-r" checked', self.post('/network/key', os='other').data)
        self.assertEqual(self.client.get('/manage/network/new').status_code, 403)
        self.login(1)
        response = self.client.get('/manage/network/new')
        self.assertIn(b'action="/manage/network/key"', response.data)
        self.assertNotIn(b'<option value="202">member2</option>', response.data)
        self.assertNotIn(b'value="tag:member"', response.data)

    def test_list_shows_only_pending_codes_and_device_states(self):
        soon = (datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat()
        self.network.keys += [{'id':'23','key':'secret-used','user':self.network.users[1],'used':True,'expiration':soon},
                              {'id':'24','key':'secret-old','user':self.network.users[1],'expiration':'2001-01-01T00:00:00Z'},
                              {'id':'25','key':'secret-new','user':self.network.users[1],'expiration':soon}]
        self.network.nodes[1].update(expiry='2001-01-01T00:00:00Z', ipAddresses=['2001:db8::1', '198.51.100.43'])
        self.network.nodes.append({**self.network.node('30', 'phone', self.network.users[1]), 'expiry':'0001-01-01T00:00:00Z',
                                   'lastSeen':(datetime.now(timezone.utc)-timedelta(hours=11)).isoformat()})
        self.login(2)
        text = self.client.get('/network').text
        self.assertIn('#25', text)
        self.assertIn('30 分钟后失效', text)
        self.assertNotIn('#23', text)
        self.assertNotIn('#24', text)
        self.assertIn('已撤销接入', text)
        self.assertIn('data-copy="198.51.100.43"', text)
        self.assertIn('离线 · 11 小时前', text)
        self.assertIn('不过期', text)
        self.assertNotIn('secret-', text)
