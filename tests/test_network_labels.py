"""Tail visibility, enrollment, ownership changes and offline label import."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from identity.network import NetworkError
from test_member_page import captured_templates
import test_network as fixtures


class LabelTests(unittest.TestCase):
    tearDown = fixtures.NetworkTests.tearDown
    login = fixtures.NetworkTests.login
    post = fixtures.NetworkTests.post

    def setUp(self):
        fixtures.NetworkTests.setUp(self, numbered=False)
        self.store = self.app.extensions['workflow']
        self.directory.members[2]['attributes']['portal']['amax_role'] = 'member'
        self.directory.members[3]['attributes']['portal']['grants'] = {}
        self.network.nodes[0].update(online=True, tags=['tag:owner'], ipAddresses=['192.0.2.10', '2001:db8::10'])
        self.network.nodes[1].update(online=True, ipAddresses=['192.0.2.20'])
        self.login(1)

    def label(self, node='10', member='id3'):
        return self.post('/manage/network/labels', id=node, owner='lab' if member == 'lab' else 'member:' + member)

    def page(self, path='/network'):
        with captured_templates(self.app) as pages:
            response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return pages[-1][1]

    def allocations(self):
        with self.store.connect() as db:
            return [tuple(row) for row in db.execute('SELECT member_id,number FROM network_members ORDER BY number')]

    def test_admin_changes_headscale_tags_not_a_local_device_table(self):
        self.assertEqual(self.label().location, '/manage/network')
        self.assertEqual(self.allocations(), [('id3', 1)])
        ctx = self.page('/manage/network')
        self.assertEqual([m['id'] for m in ctx['label_members']], ['id1', 'id2', 'id3'])
        node = next(n for n in ctx['nodes'] if n['id'] == '10')
        self.assertEqual((node['member_id'], node['ownerName'], node['lab']), ('id3', 'Member 3', False))
        self.assertEqual(node['tags'], ['tag:owner', 'tag:p01'])
        self.assertEqual(self.directory.calls, [])
        writes = [call for call in self.network.calls if call[0] != 'GET']
        self.assertEqual(writes, [('POST', 'node/10/tags', {'tags': ['tag:owner', 'tag:p01']})])
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM audit WHERE operation='network.node.labels'").fetchone()
        self.assertEqual((row['actor'], row['target']), ('id1', '10'))
        self.assertEqual(json.loads(row['detail'])['member_id'], 'id3')
        self.assertNotIn('secret-', row['detail'])
        self.assertEqual(self.label(member='lab').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:lab', 'tag:owner'])
        self.assertEqual(self.page()['nodes'], [])
        self.assertEqual(len(self.page()['lab_nodes']), 1)

    def test_only_admin_sees_unlabelled_and_owner_only_devices(self):
        self.network.config['protected_node_ids'] = ['10', '20']
        admin = self.page('/manage/network')
        self.assertEqual([n['ownerName'] for n in admin['nodes']], ['还没选归属'] * 2)
        for pk in (1, 2, 3):
            self.login(pk)
            ctx = self.page()
            self.assertEqual((ctx['nodes'], ctx['lab_nodes']), ([], []))
            self.assertEqual(self.client.get('/api/network/summary').json, {'online': 0, 'total': 0})
            for node_id in ('10', '20'):
                self.assertEqual(self.post('/network/node', id=node_id, action='delete').status_code, 403)
        self.assertNotIn('/manage/network', self.client.get('/network').text)
        self.assertEqual(self.client.get('/manage/network').status_code, 403)

    def test_personal_number_precedes_defaults_and_unknown_numbers_stay_private(self):
        self.assertEqual(self.label().status_code, 302)
        node = self.network.nodes[0]
        node.update(tags=['tag:p01', 'tag:lab', 'tag:server'], approvedRoutes=['192.0.2.0/24'])
        self.login(3)
        self.assertEqual([n['id'] for n in self.page()['nodes']], ['10'])
        self.assertEqual(self.page()['lab_nodes'], [])
        self.login(1)
        self.assertEqual(self.page()['lab_nodes'], [])
        self.directory.members[3]['is_active'] = False
        for values in (['tag:p01', 'tag:server'], ['tag:p99'], ['tag:p01', 'tag:p02', 'tag:lab']):
            node['tags'] = values
            admin = next(n for n in self.page('/manage/network')['nodes'] if n['id'] == '10')
            self.assertEqual((admin['member_id'], admin['lab'], admin['ownerName']), (None, False, '还没选归属'))
            self.assertEqual(self.page()['lab_nodes'], [])

    def test_unused_keys_do_not_expose_raw_permissions(self):
        self.network.keys[0]['tags'] = ['tag:lab']
        self.network.keys.extend([{'id': '33', 'aclTags': ['tag:p01', 'tag:lab']},
                                  {'id': '44', 'aclTags': ['tag:p01']},
                                  {'id': '55', 'aclTags': ['tag:lab'], 'used': True}])
        keys = {k['id']: k for k in self.page('/manage/network')['keys']}
        self.assertEqual({k for k, v in keys.items() if v['lab']}, {'11', '33'})
        self.assertNotIn('55', keys)
        self.assertNotIn('secret-', str(keys))
        self.assertNotIn('tag:', str(keys))

    def test_credentials_csrf_and_strict_label_fields(self):
        path = '/manage/network/labels'
        self.assertEqual(self.client.post(path).status_code, 403)
        self.directory.members[3]['is_active'] = False
        for args in [dict(node='999'), dict(node='010'), dict(node='-1'), dict(member='id3'),
                     dict(member='member2'), dict(member='Member 2'), dict(member='')]:
            with self.subTest(args):
                self.assertEqual(self.label(**args).status_code, 400)
        for invalid in (dict(owner=['member:id2', 'lab']), dict(owner=''), dict(owner='id2'),
                        dict(owner='lab', member_id='id2'), dict(member_id='', lab='false')):
            self.assertEqual(self.post(path, id='10', **invalid).status_code, 400)
        self.assertEqual(self.post(path, id='10', lab='true').status_code, 400)
        self.assertEqual(self.post(path, id='10', member_id='id2', lab='true').status_code, 400)
        self.assertEqual(self.post(path, id='10', member_id='id2', lab=['false', 'true']).status_code, 400)
        self.assertNotIn('id3', [m['id'] for m in self.page('/manage/network')['label_members']])
        self.login(2)
        self.assertEqual(self.label(member='id2').status_code, 403)
        self.assertEqual(self.allocations(), [])
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))

    def test_ungranted_member_manages_reassigned_device_without_a_native_user(self):
        self.assertEqual(self.label().status_code, 302)
        self.assertEqual(self.page()['nodes'], [])  # old registration no longer owns it
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 0, 'total': 0})
        self.assertEqual(self.post('/network/node', id='10', action='expire').status_code, 403)
        self.directory.members[3].update(username='renamed', name='Member 2')
        detail = self.page('/manage/members/id3')['member_devices']
        self.assertEqual((detail['state'], detail['online'], detail['total']), ('ready', 1, 1))
        self.assertEqual(detail['keys'], [])
        self.login(3)
        ctx = self.page()
        self.assertNotIn('can_enroll', ctx)
        self.assertEqual([n['id'] for n in ctx['nodes']], ['10'])
        self.assertEqual(ctx['keys'], [])
        self.assertFalse(ctx['manager'])
        self.assertNotIn('label_members', ctx)
        self.assertNotIn('member1', self.client.get('/network').text)
        self.assertNotIn('href="/network"', self.client.get('/').text)
        self.assertIn('href="/network"', self.client.get('/account').text)
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 1, 'total': 1})
        self.assertEqual(self.client.get('/network/new').status_code, 403)
        self.assertEqual(self.post('/network/key', tags='tag:owner').status_code, 403)
        self.assertEqual(self.post('/network/key/revoke', id='11').status_code, 403)
        self.assertEqual(self.post('/network/node', id='10', action='rename', name='new').status_code, 302)
        self.assertEqual(self.post('/network/node', id='10', action='expire').status_code, 302)
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 0, 'total': 0})
        self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 302)
        self.assertEqual(self.allocations(), [('id3', 1)])

    def test_lab_minimal_projection_and_no_personal_operations(self):
        self.assertEqual(self.label(member='lab').status_code, 302)
        self.assertEqual(self.label(node='20', member='id3').status_code, 302)
        self.network.calls.clear()
        self.login(2)
        ctx = self.page()
        self.assertEqual(ctx['lab_nodes'], [{'label': 'Other device', 'ipv4': '192.0.2.10',
                                            'ipv6': '2001:db8::10', 'state': 'on'}])
        self.assertEqual(ctx['nodes'], [])
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 0, 'total': 0})
        page = self.client.get('/network').text
        for text in ('My device', '192.0.2.20', 'secret-', 'data-node="10"', 'data-node="20"'):
            self.assertNotIn(text, page)
        for node in ('10', '20', '010'):
            for action in ('rename', 'expire', 'delete'):
                result = self.post('/network/node', id=node, action=action, name='cannot')
                self.assertIn(result.status_code, (400, 403))
        for path in ('/manage/network', '/manage/members/id3', '/manage/settings'):
            self.assertEqual(self.client.get(path).status_code, 403)
        self.login(3)
        self.assertEqual(self.page()['lab_nodes'], ctx['lab_nodes'])
        self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 403)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))
        self.login(1)
        self.assertEqual(self.post('/manage/network/node', id='10', action='delete').status_code, 302)
        self.assertEqual(self.allocations(), [('id3', 1)])

    def test_personal_assignment_survives_renaming_not_reuse_of_username(self):
        self.assertEqual(self.label().status_code, 302)
        self.directory.members[3]['attributes']['portal']['id'] = 'new-id'
        self.login(3)
        self.assertEqual(self.page()['nodes'], [])
        self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 403)
        self.login(1)
        self.assertEqual(self.page()['nodes'], [])
        self.network.nodes.pop(0)
        self.assertNotIn('10', [n['id'] for n in self.page('/manage/network')['nodes']])

    def test_revocation_counts_new_owner_without_native_link_and_preserves_shared_devices(self):
        self.network.nodes[0]['tags'] = []
        self.assertEqual(self.label().status_code, 302)
        self.assertEqual(self.label('20', 'id3').status_code, 302)
        self.network.nodes[1]['tags'].append('tag:lab')
        self.network.calls.clear()
        result = self.post('/manage/account', user_pk='3', enabled='false')
        self.assertEqual(result.status_code, 302)
        self.assertCountEqual([p for m, p, _ in self.network.calls if m != 'GET'], ['node/10/tags', 'node/10/expire', 'node/20/tags'])
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:unassigned'])
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:lab'])
        self.assertIn('expiry', self.network.nodes[0])
        notice = self.client.get(result.location).text
        self.assertIn('My device', notice)
        self.assertIn('lab', notice)
        self.assertNotIn('expiry', self.network.nodes[1])
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertIn('expiration', self.network.keys[1])
        self.assertNotIn('expiry', self.network.nodes[1])

    def test_reassigned_private_device_is_not_revoked_with_former_owner(self):
        self.assertEqual(self.label('20', 'id3').status_code, 302)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertIn('expiration', self.network.keys[1])
        self.assertNotIn('expiry', self.network.nodes[1])
        self.assertEqual(self.post('/manage/account', user_pk='3', action='delete').status_code, 302)
        self.assertIn('expiry', self.network.nodes[1])

    def test_unavailable_is_not_empty_even_for_member_without_tail(self):
        self.assertEqual(self.label().status_code, 302)
        with patch.object(self.network, 'call', side_effect=NetworkError('暂时无法连接')):
            self.assertEqual(self.page('/manage/members/id3')['member_devices']['state'], 'unavailable')
            self.assertEqual(self.label().status_code, 503)
            self.login(3)
            self.assertEqual(self.client.get('/network').status_code, 503)
            self.assertEqual(self.client.get('/api/network/summary').json, {'online': None, 'total': None})
        with patch.object(self.network, 'call', return_value={'nodes': None}):
            self.assertEqual(self.client.get('/network').status_code, 503)

    def test_bad_label_table_never_discloses_devices_by_native_account(self):
        self.assertEqual(self.label().status_code, 302)
        with self.store.connect(write=True) as db:
            db.execute('ALTER TABLE network_members RENAME COLUMN number TO broken')
        ctx = self.page('/manage/network')
        self.assertIs(ctx['labels_available'], False)
        self.assertIsNone(next(n for n in ctx['nodes'] if n['id'] == '10')['member_id'])
        self.assertEqual(self.client.get('/account').status_code, 200)
        self.assertEqual(self.page()['nodes'], [])
        self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 403)
        self.assertEqual(self.label(member='id2').status_code, 503)
        self.login(2)
        self.assertEqual(self.page()['nodes'], [])
        self.assertEqual(self.post('/network/node', id='20', action='rename', name='closed').status_code, 403)

    def test_real_name_and_active_account_required_even_for_direct_posts(self):
        self.assertEqual(self.label().status_code, 302)
        self.directory.members[3]['attributes']['portal'].pop('realname')
        self.login(3)
        self.assertEqual(self.client.get('/network').location, '/')
        self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 403)
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': None, 'total': None})
        self.directory.members[3]['is_active'] = False
        self.assertEqual(self.client.get('/network').status_code, 401)

    def test_network_role_is_editable_for_stargate_admins(self):
        attrs = self.directory.members[2]['attributes']['portal']
        attrs['amax_role'] = 'admin'
        for value in ('true', 'false'):
            self.assertEqual(self.post('/manage/roles', user_pk='2', network_admin=value).status_code, 302)
            self.assertEqual(attrs['amax_role'], 'admin')
            roles = self.page('/manage/members/id2')['member']['roles']
            self.assertTrue(roles['editable'])
            item = next(r for r in roles['items'] if r['key'] == 'network_admin')
            self.assertEqual(item, {'key': 'network_admin', 'label': '网络管理员',
                                    'active': value == 'true', 'paused': False})
        self.login(2)
        self.assertFalse(self.client.get('/api/me').json['user']['network_manager'])
        self.assertEqual(self.label().status_code, 403)

    def test_site_admin_gets_no_names_from_device_audit_or_management_pages(self):
        self.assertEqual(self.label().status_code, 302)
        self.post('/manage/network/node', id='20', action='rename', name='private-tablet')
        self.directory.members[3]['attributes']['portal']['portal_admin'] = True
        self.login(3)
        self.assertEqual(self.client.get('/manage/network').status_code, 403)
        settings = self.client.get('/manage/settings').text
        self.assertNotIn('private-tablet', settings)
        self.assertNotIn('Other device', settings)

    def test_lab_named_identity_is_distinct_from_shared_choice_and_open_forms_still_work(self):
        path = '/manage/network/labels'
        self.directory.members[3]['attributes']['portal']['id'] = 'lab'
        self.assertEqual(self.post(path, id='10', owner='member:lab').status_code, 302)
        self.assertEqual(self.allocations(), [('lab', 1)])
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner', 'tag:p01'])
        self.assertEqual(self.post(path, id='10', member_id='', lab='true').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:lab', 'tag:owner'])

    def test_admin_must_select_a_permission_tag_before_issuing_a_key(self):
        res = self.post('/manage/network/key', owner='')
        self.assertEqual(res.status_code, 400)
        self.assertIn('请选择 lab 或一位成员', res.text)
        self.assertFalse(any(m == 'POST' for m, _, _ in self.network.calls))

    def test_new_stargate_admin_needs_separate_network_appointment(self):
        owner = self.client
        self.assertEqual(self.post('/manage/roles', user_pk='2', amax_role='admin').status_code, 302)
        self.client = self.app.test_client()
        self.login(2)
        self.assertEqual(self.client.get('/manage/network').status_code, 403)
        self.assertEqual(self.post('/manage/network/key', owner='lab').status_code, 403)
        self.assertNotIn('data-app-id="network"', self.client.get('/').text)
        self.client = owner
        self.assertEqual(self.post('/manage/roles', user_pk='2', network_admin='true').status_code, 302)
        self.login(2)
        self.assertEqual(self.client.get('/manage/network').status_code, 200)
        self.assertEqual(self.post('/manage/network/key', owner='lab').status_code, 200)

    def run_import(self, rows, *options):
        from identity import import_network_labels
        source = Path(self.temp.name) / 'labels.json'
        source.write_text(json.dumps(rows), encoding='utf-8')
        output = StringIO()
        with redirect_stdout(output):
            import_network_labels.main([str(source), *options], config=self.app.extensions['portal_config'],
                                       directory=self.directory, api=self.network)
        return output.getvalue()

    def test_network_admin_can_reassign_every_device_preserving_technical_tags(self):
        self.network.config['protected_node_ids'] = ['10', '20']
        self.directory.members[2]['attributes']['portal']['network_admin'] = True
        self.login(2)
        for tech in ([], ['tag:owner'], ['tag:server'], ['tag:device'], ['tag:gateway'],
                     ['tag:server', 'tag:gateway', 'tag:owner', 'tag:device', 'tag:other']):
            with self.subTest(tags=tech):
                node = self.network.nodes[0]
                node['tags'] = tech + ['tag:lab']
                for whom, tag in [('id3', 'tag:p01'), ('lab', 'tag:lab'), ('id1', 'tag:p02'), ('lab', 'tag:lab')]:
                    self.assertEqual(self.label(member=whom).status_code, 302)
                    self.assertCountEqual(node['tags'], tech + [tag])
                    current = next(n for n in self.page('/manage/network')['nodes'] if n['id'] == '10')
                    self.assertEqual(current['member_id'] or 'lab', whom)
                    self.assertEqual(current['lab'], whom == 'lab')
        self.assertEqual(self.allocations(), [('id3', 1), ('id1', 2)])
        self.assertEqual(self.post('/manage/network/labels', id='20', owner='lab', tags=['tag:owner']).status_code, 403)

    def test_lab_defaults_are_read_only_until_a_manager_assigns_them(self):
        node = self.network.nodes[0]
        self.login(3)
        for tech in ('tag:server', 'tag:device', 'tag:gateway', None):
            node.update(tags=[tech] if tech else ['tag:owner'], approvedRoutes=[] if tech else ['192.0.2.0/24'])
            lab = self.page()['lab_nodes']
            self.assertEqual([n['label'] for n in lab], ['Other device'])
            self.assertEqual(set(lab[0]), {'label', 'ipv4', 'ipv6', 'state'})
            self.assertEqual(self.post('/network/node', id='10', action='expire').status_code, 403)
        self.assertTrue(all(m == 'GET' for m, _, _ in self.network.calls))
        self.login(1)
        self.assertEqual(self.label(member='id3').status_code, 302)
        self.login(3)
        self.assertEqual([n['id'] for n in self.page()['nodes']], ['10'])
        self.assertEqual(self.page()['lab_nodes'], [])

    def test_network_write_needs_reread_and_never_replays(self):
        original = self.network.call
        for behavior in ('timeout', 'stale', 'lost-response'):
            self.network.calls.clear()
            self.network.nodes[0]['tags'] = ['tag:owner']
            def write(method, path, data=None):
                if not path.endswith('/tags'):
                    return original(method, path, data)
                if behavior == 'lost-response':
                    original(method, path, data)
                if behavior == 'stale':
                    return {'node': {'id': '10', 'tags': ['tag:p01']}}
                raise NetworkError('not confirmed')
            with patch.object(self.network, 'call', side_effect=write) as calls:
                result = self.label()
            self.assertEqual(sum(c.args[1].endswith('/tags') for c in calls.call_args_list), 1)
            self.assertEqual(calls.call_args_list[-1].args[:2], ('GET', 'node/10'))
            self.assertEqual(result.status_code, 503)
            self.assertIn('结果没确认，请刷新', result.text)

    def test_no_native_or_owner_fallback_for_conflicts_or_unknown_tags(self):
        self.assertEqual(self.label().status_code, 302)
        for tags in (['tag:p01', 'tag:p02'], ['tag:p99'], ['tag:owner', 'tag:p01'], ['tag:server']):
            self.network.nodes[0]['tags'] = tags
            self.assertEqual(self.page()['nodes'], [])
            self.assertEqual(self.post('/network/node', id='10', action='delete').status_code, 403)
        self.network.nodes[0]['tags'] = ['tag:owner', 'tag:p01']
        self.login(3)
        self.assertEqual([n['id'] for n in self.page()['nodes']], ['10'])

    def test_issue_only_selected_person_or_lab_and_revoke_tagged_keys(self):
        path = '/manage/network/key'
        self.assertEqual(self.post(path, member_id='id3', lab='false', tags='tag:owner').status_code, 403)
        self.assertEqual(self.post(path, member_id='id2', lab='true').status_code, 400)
        for owner, tag in [('member:id1', 'tag:p01'), ('lab', 'tag:lab'), ('member:id2', 'tag:p02')]:
            self.assertEqual(self.post(path, owner=owner).status_code, 200)
            self.assertEqual(self.network.keys[-1]['aclTags'], [tag])
        self.assertEqual(self.allocations(), [('id1', 1), ('id2', 2)])
        self.login(2)
        self.assertEqual(self.post('/network/key', member_id='id1').status_code, 403)
        self.assertEqual(self.network.keys[-1]['aclTags'], ['tag:p02'])
        self.assertEqual(self.post('/network/key/revoke', id=self.network.keys[-2]['id']).status_code, 403)
        self.login(1)
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertEqual({d['id'] for m,p,d in self.network.calls if p == 'preauthkey/expire'},
                         {'22', self.network.keys[-1]['id']})

    def test_allocator_skips_live_unmapped_tags_and_refuses_exhaustion(self):
        self.network.nodes[1]['tags'] = ['tag:p01']
        self.network.keys[1]['aclTags'] = ['tag:p02']
        self.assertEqual(self.label().status_code, 302)
        self.assertEqual(self.allocations(), [('id3', 3)])
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner', 'tag:p03'])
        with self.store.connect(write=True) as db:
            db.executemany('INSERT INTO network_members(member_id, number) VALUES(?,?)',
                           [(f'retired-{i}', i) for i in range(4, 100)])
        self.assertEqual(self.label(member='id2').status_code, 400)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner', 'tag:p03'])
        self.assertEqual(self.label(member='id1').status_code, 400)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner', 'tag:p03'])

    def test_existing_import_plan_can_cut_over_and_roll_back_after_an_owner_gets_a_number(self):
        self.network.assign(self.app, 'id3', nodes=[self.network.nodes[0]])
        self.network.nodes[0]['tags'].append('tag:owner')
        rows = [{'id': 10, 'username': 'member3', 'lab': False}]
        plan = {'name': 'Other device', 'created_at': None, 'member_id': 'id3', 'lab': False,
                'before': ['tag:owner'], 'add': ['tag:owner', 'tag:p01'],
                'cutover': ['tag:p01'], 'rollback': ['tag:owner']}
        self.store.audit('tail-import', 'network.node.plan', '10', plan)
        self.store.audit('tail-import', 'network.node.import', '10', {'phase': 'add'})
        self.assertEqual(self.label('20', 'id1').status_code, 302)
        self.assertEqual(self.allocations(), [('id3', 1), ('id1', 2)])
        for phase in ('cutover', 'rollback'):
            self.run_import(rows, '--phase', phase, '--apply')
            self.assertEqual(self.network.nodes[0]['tags'], plan[phase])
            self.assertEqual(self.network.nodes[1]['tags'], ['tag:p02'])

    def test_import_preview_add_cutover_and_rollback_preserve_manual_change(self):
        rows = [{'id': 10, 'username': 'member3', 'lab': False},
                {'id': '20', 'username': None, 'lab': True}]
        self.network.nodes[1]['tags'] = ['tag:server']
        self.assertIn('预览', self.run_import(rows))
        self.assertEqual(self.allocations(), [])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audit').fetchone()[0], 0)
        self.assertTrue(all(m == 'GET' for m, _, _ in self.network.calls))
        self.run_import(rows, '--apply')
        self.assertCountEqual(self.network.nodes[0]['tags'], ['tag:p01', 'tag:owner'])
        self.assertCountEqual(self.network.nodes[1]['tags'], ['tag:server', 'tag:lab'])
        self.network.calls.clear()
        self.run_import(rows, '--apply')
        self.assertTrue(all(m == 'GET' for m, _, _ in self.network.calls))
        self.run_import(rows, '--phase', 'cutover', '--node', '10', '--apply')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:p01'])
        self.run_import(rows, '--apply')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:p01'])
        self.assertEqual(self.label('20', 'id3').status_code, 302)
        self.run_import(rows, '--phase', 'rollback', '--apply')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner'])
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:p01', 'tag:server'])
        self.run_import(rows, '--apply')
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:p01', 'tag:server'])
        self.assertEqual(self.directory.calls, [])

    def test_import_untagged_requires_explicit_exception_and_never_sends_empty_tags(self):
        rows = [{'id': '20', 'owner': 'member3', 'lab': False}]
        self.run_import(rows, '--apply')
        self.assertEqual(self.network.nodes[1]['tags'], [])
        self.run_import(rows, '--apply', '--node', '20', '--allow-untagged')
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:p01'])
        self.run_import(rows, '--phase', 'rollback', '--apply', '--node', '20', '--allow-untagged')
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:unassigned'])

    def test_import_validates_whole_batch_before_writing(self):
        first = {'id': 10, 'username': 'member3', 'lab': False}
        self.directory.members[2]['is_active'] = False
        for bad in [dict(id=10), dict(id=99), dict(lab='false'), dict(username='not-a-user'),
                    dict(username='member2'), dict(id=True), dict(unknown='ignored')]:
            rows = [first, {**first, 'id': '20', **bad}]
            with self.subTest(bad), self.assertRaises(SystemExit):
                self.run_import(rows, '--apply')
            self.assertEqual(self.allocations(), [])

    def test_import_matches_login_only_with_explicit_display_name_crosswalk(self):
        rows = [{'id': 10, 'name': 'Other device', 'owner': 'Member 3', 'lab': False}]
        with self.assertRaises(SystemExit):
            self.run_import(rows, '--apply')
        path = Path(self.temp.name)/'owners.json'
        path.write_text(json.dumps({'Member 3': 'member3'}), encoding='utf-8')
        self.run_import(rows, '--owners', str(path), '--apply')
        self.assertEqual(self.allocations(), [('id3', 1)])
        self.network.nodes[0]['tags'] = ['tag:server']
        self.run_import(rows, '--owners', str(path), '--apply', '--phase', 'rollback')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:server'])

    def test_demo_uses_synthetic_profiles_only(self):
        from preview_tail import demo
        app = demo(Path(self.temp.name)/'demo')
        visitor = app.test_client()
        for role in ('admin', 'member', 'viewer'):
            response = visitor.get('/demo/' + role, base_url='http://127.0.0.1:5108', follow_redirects=True)
            self.assertEqual(response.status_code, 200, role)
            self.assertEqual('sample-notebook' in response.text, role != 'viewer')
            self.assertEqual('sample-workstation' in response.text, role == 'admin')
        self.assertEqual(visitor.get('/demo/admin', base_url='http://untrusted.example').status_code, 400)

    def test_revoke_refuses_conflicting_numbers_and_handles_staged_owner(self):
        self.assertEqual(self.label().status_code, 302)
        self.network.nodes[0]['tags'].append('tag:p02')
        result = self.post('/manage/account', user_pk='3', enabled='false')
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('expiry', self.network.nodes[0])
        self.network.nodes[0]['tags'] = ['tag:p01', 'tag:owner']
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:lab', 'tag:owner'])
        self.assertNotIn('expiry', self.network.nodes[0])

    def test_disable_moves_technical_and_routed_nodes_to_lab_and_expires_only_plain_devices(self):
        self.assertEqual(self.label().status_code, 302)
        for index, technical in enumerate(('tag:server', 'tag:gateway', 'tag:device', None), 3):
            self.network.nodes.append({'id': str(index), 'name': 'service-' + str(index),
                                       'tags': ['tag:p01', technical] if technical else ['tag:p01'],
                                       'approvedRoutes': [] if technical else ['192.0.2.0/24']})
        self.network.nodes[1]['tags'] = ['tag:p01']
        self.network.calls.clear()
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').status_code, 302)
        self.assertEqual([p for _, p, _ in self.network.calls if p.endswith('/expire')], ['node/20/expire'])
        self.assertIn('expiry', self.network.nodes[1])
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:unassigned'])
        for n, expected in zip(self.network.nodes, ['tag:owner', None, 'tag:server', 'tag:gateway', 'tag:device', '']):
            if expected is not None:
                self.assertNotIn('expiry', n)
                self.assertCountEqual(n['tags'], ['tag:lab', expected] if expected else ['tag:lab'])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE operation='network.node.labels'").fetchone()[0], 7)

    def test_delete_moves_server_to_lab_even_without_a_native_account(self):
        self.network.nodes[0]['tags'] = ['tag:server', 'tag:lab']
        self.assertEqual(self.label().status_code, 302)
        self.assertEqual(self.post('/manage/account', user_pk='3', action='delete').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:lab', 'tag:server'])
        self.assertNotIn('expiry', self.network.nodes[0])

    def test_explicit_network_role_survives_stargate_changes(self):
        attrs = self.directory.members[2]['attributes']['portal']
        attrs['network_admin'] = True
        self.assertEqual(self.post('/manage/roles', user_pk='2', amax_role='admin').status_code, 302)
        self.assertIs(attrs['network_admin'], True)
        self.assertEqual(self.post('/manage/roles', user_pk='2', amax_role='member').status_code, 302)
        self.login(2)
        self.assertTrue(self.client.get('/api/me').json['user']['network_manager'])
        self.assertEqual(self.client.get('/manage/network').status_code, 200)

    def test_tagged_member_key_is_expired_even_without_legacy_link(self):
        self.assertEqual(self.post('/manage/network/key', owner='member:id3').status_code, 200)
        key_id = self.network.keys[-1]['id']
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').status_code, 302)
        self.assertIn(('POST', 'preauthkey/expire', {'id': key_id}), self.network.calls)

    def test_shared_legacy_key_is_not_personally_revocable_but_retires_with_its_member(self):
        self.assertEqual(self.label().status_code, 302)
        self.network.keys.append({'id': '50', 'aclTags': ['tag:lab', 'tag:p01']})
        self.login(3)
        self.assertEqual(self.page()['keys'], [])
        self.assertEqual(self.post('/network/key/revoke', id='50').status_code, 403)
        self.login(1)
        self.assertEqual(self.post('/manage/account', user_pk='3', enabled='false').status_code, 302)
        self.assertIn(('POST', 'preauthkey/expire', {'id': '50'}), self.network.calls)

    def test_allocation_and_browser_write_fail_safely_on_concurrent_changes(self):
        from identity.network_tags import network_writer
        with network_writer(self.store):
            self.assertEqual(self.label().status_code, 503)
        self.assertFalse(self.allocations())
        original = self.network.call
        def change(method, path, data=None):
            if path == 'preauthkey':
                self.network.nodes[0]['tags'] = ['tag:device']
            return original(method, path, data)
        with patch.object(self.network, 'call', side_effect=change):
            self.assertEqual(self.label().status_code, 400)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:device'])
        self.assertFalse(any(m == 'POST' for m, _, _ in self.network.calls))
        self.assertEqual(self.allocations(), [('id3', 1)])

    def test_new_account_cannot_inherit_a_retired_or_removed_number(self):
        self.assertEqual(self.label().status_code, 302)
        self.directory.members[3]['attributes']['portal']['id'] = 'new-id'
        self.assertEqual(self.label('20', 'new-id').status_code, 302)
        self.assertEqual(self.allocations(), [('id3', 1), ('new-id', 2)])
        self.login(3)
        self.assertEqual([n['id'] for n in self.page()['nodes']], ['20'])
        self.assertEqual(self.post('/network/node', id='10', action='rename', name='no').status_code, 403)

    def test_bad_tag_response_never_authorizes_native_fallback(self):
        self.network.nodes[1]['tags'] = {}
        self.login(2)
        self.assertEqual(self.client.get('/network').status_code, 503)
        self.assertEqual(self.post('/network/node', id='20', action='delete').status_code, 503)
        self.assertEqual(len(self.network.nodes), 2)

    def test_reassignment_keeps_unrelated_tags_and_replaces_old_numbers(self):
        self.network.nodes[0]['tags'] = ['tag:p01', 'tag:p02', 'tag:lab', 'tag:other']
        self.assertEqual(self.label(member='id2').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:other', 'tag:p03'])
        self.assertEqual(self.label(member='lab').status_code, 302)
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:lab', 'tag:other'])

    def test_first_import_rejects_cutover_without_stage_and_manual_ownership(self):
        rows = [{'id':10, 'username':'member3', 'lab':False}]
        self.run_import(rows, '--phase', 'cutover', '--apply')
        self.assertEqual(self.allocations(), [])
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner'])
        self.assertEqual(self.label(member='id2').status_code, 302)
        self.run_import(rows, '--apply')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner', 'tag:p01'])
        self.assertEqual(self.allocations(), [('id2',1)])

    def test_import_checks_baseline_and_single_node_rollback_ignores_other_retired_users(self):
        rows = [{'id':10, 'username':'member3', 'lab':False},
                {'id':20, 'username':'member2', 'lab':False}]
        snapshot = Path(self.temp.name)/'snapshot.json'
        snapshot.write_text(json.dumps([{'id':10,'tags':['tag:owner']}, {'id':20,'tags':['tag:server']}]))
        self.network.nodes[1]['tags'] = ['tag:owner']
        self.run_import(rows, '--apply', '--baseline', str(snapshot))
        self.assertCountEqual(self.network.nodes[0]['tags'], ['tag:p01', 'tag:owner'])
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:owner'])
        self.directory.members[2]['is_active'] = False
        self.network.nodes.pop(1)
        self.run_import(rows, '--phase', 'rollback', '--node', '10', '--apply')
        self.assertEqual(self.network.nodes[0]['tags'], ['tag:owner'])

    def test_revoke_does_not_transfer_stale_owner_keys_or_change_unassigned_devices(self):
        self.network.keys[1]['aclTags'] = ['tag:owner']
        self.network.nodes[1]['tags'] = ['tag:owner']
        self.assertEqual(self.post('/manage/account', user_pk='2', enabled='false').status_code, 302)
        self.assertIn('expiration', self.network.keys[1])
        self.assertNotIn('expiry', self.network.nodes[1])
        self.assertEqual(self.network.nodes[1]['tags'], ['tag:owner'])
