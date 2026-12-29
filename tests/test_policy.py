import unittest
import time
from identity.policy import (decision, can_manage, can_manage_network, desired_decision,
                             is_owner, provisioning_revision, role_label, site_name)


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.user = {"is_active": True, "attributes": {"portal": {"id": "member-1", "grants": {},
                                                                   "realname": {"cohort": "23", "advisor": "导师", "name": "成员"}}}}
        self.app = {"id": "media", "enabled": True, "integrated": True, "mode": "approval"}

    def test_media_requires_portal_role_even_with_an_old_grant(self):
        for app_id in ['amax', 'mission', 'network']:
            self.app.update(id=app_id)
            self.assertTrue(desired_decision(self.user, self.app, 100)['allowed'])
        self.app.update(id='media')
        self.assertEqual(desired_decision(self.user, self.app, 100)['state'], 'not_granted')
        self.user['attributes']['portal']['grants'] = {'media': {'state': 'allow'}, 'network': {'state': 'allow'}}
        self.assertFalse(desired_decision(self.user, self.app, 100)['allowed'])
        self.user['attributes']['portal']['portal_admin'] = True
        self.assertTrue(desired_decision(self.user, self.app, 100)['allowed'])
        self.app.update(id='network', access_type='devices', integrated=False)
        self.assertTrue(decision(self.user, self.app, 100)['allowed'])

    def test_old_denials_do_not_block_admins(self):
        grants = self.user['attributes']['portal']['grants']
        self.app.update(id='amax')
        grants['amax'] = {'state': 'deny'}
        self.assertTrue(decision(self.user, self.app, 100)['allowed'])
        grants.clear()
        self.assertTrue(decision(self.user, self.app, 100)['allowed'])
        self.app.update(id='media')
        grants['media'] = {'state': 'deny'}
        self.user['attributes']['portal']['owner'] = True
        self.assertTrue(desired_decision(self.user, self.app, 100)['allowed'])

    def test_disabled_account_or_app_is_never_open(self):
        self.app["mode"] = "default"
        self.user["is_active"] = False
        self.assertFalse(decision(self.user, self.app)["allowed"])
        self.user["is_active"] = True
        self.app["enabled"] = False
        self.assertFalse(decision(self.user, self.app)["allowed"])

    def test_network_not_integrated_is_not_access(self):
        self.app.update(id="network", mode="default", integrated=False)
        self.user["attributes"]["portal"]["grants"]["network"] = {"state": "allow"}
        self.assertEqual(decision(self.user, self.app)["state"], "planned")

    def test_management_roles_are_independent_and_boolean(self):
        attrs = self.user['attributes']['portal']
        attrs.update(manages=['media', 'network'], amax_role='member')
        for owner, portal, network in [(False, False, False), (True, False, False), (False, True, False),
                                       (False, False, True), (False, True, True), ('true', 1, 'yes')]:
            attrs.update(owner=owner, portal_admin=portal, network_admin=network)
            self.assertEqual(is_owner(self.user), owner is True)
            self.assertEqual(can_manage(self.user), owner is True or portal is True)
            self.assertEqual(can_manage_network(self.user), owner is True or network is True)
            self.assertEqual(can_manage(self.user, owner_only=True), owner is True)
            self.assertEqual(can_manage_network(self.user, owner_only=True), owner is True)
            self.assertEqual(desired_decision(self.user, self.app)['allowed'], owner is True or portal is True)
        attrs.update(owner=False, portal_admin=False, network_admin=False, amax_role='admin')
        self.assertFalse(can_manage_network(self.user))
        self.assertFalse(can_manage_network(self.user, owner_only=True))
        self.assertFalse(can_manage(self.user))
        attrs.update(owner=True, portal_admin=True, network_admin=True)
        for active, identity in [(False, 'valid'), (True, '')]:
            attrs['id'] = identity
            self.user['is_active'] = active
            for check in (is_owner, can_manage, can_manage_network):
                self.assertFalse(check(self.user))

    def test_inventory_requires_a_private_terminal_before_reading_configuration(self):
        from unittest.mock import patch
        from identity.admin_inventory import main
        with patch('sys.stdout.isatty', return_value=False), patch('identity.admin_inventory.Directory') as directory:
            with self.assertRaises(SystemExit):
                main()
            directory.assert_not_called()

    def test_inventory_uses_only_the_business_id_and_does_not_change_the_directory(self):
        from copy import deepcopy
        from identity.admin_inventory import inventory
        self.user.update(username='not-shown', name='not-shown')
        attrs = self.user['attributes']['portal']
        attrs.update(amax_role='admin', grants={'network': {'state': 'allow'}})
        before = deepcopy(self.user)
        item, = inventory([self.user])
        self.assertEqual(self.user, before)
        self.assertNotIn('not-shown', str(item))
        self.assertIn('全网设备和接入码', item['切换后失去'])
        attrs.update(network_admin=True)
        self.assertEqual(len(next(inventory([self.user]))['切换后失去']), 2)
        attrs.update(owner=True)
        self.assertEqual(next(inventory([self.user]))['切换后失去'], [])
        attrs.update(amax_role='member')
        self.assertEqual(list(inventory([self.user])), [])

    def test_media_is_not_open_until_the_current_operation_is_applied(self):
        self.app['requires_provisioning'] = True
        attrs = self.user['attributes']['portal']
        attrs['portal_admin'] = True
        self.assertTrue(desired_decision(self.user, self.app)['allowed'])
        self.assertFalse(decision(self.user, self.app)['allowed'])
        attrs['provisioning'] = {'media': {'state': 'applied', 'revision': 'initial:operation-1'}}
        self.assertFalse(decision(self.user, self.app)['allowed'])
        attrs['provisioning']['media']['revision'] = provisioning_revision(self.user, self.app)
        attrs['provisioning']['media']['valid_until'] = time.time()+90
        # Legacy directory timestamps cannot authorize a missing lease.
        self.assertFalse(decision(self.user, self.app)['allowed'])
        from identity.agents import confirm_media
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as folder, patch.dict('os.environ', MEDIA_LEASE_DIR=folder):
            confirm_media(attrs, attrs['provisioning']['media'], 100)
            self.assertTrue(decision(self.user, self.app, 101)['allowed'])
            self.assertFalse(decision(self.user, self.app, 190)['allowed'])
        attrs['portal_admin'] = False
        self.assertFalse(desired_decision(self.user, self.app)['allowed'])

    def test_residual_media_flag_neither_grants_nor_denies_access(self):
        attrs = self.user['attributes']['portal']
        attrs['legacy_media'] = {'id': 'old-admin'}
        self.assertEqual(decision(self.user, self.app)['state'], 'not_granted')
        attrs['owner'] = True
        self.assertTrue(desired_decision(self.user, self.app)['allowed'])
        self.app['requires_provisioning'] = True
        self.assertEqual(decision(self.user, self.app)['state'], 'provisioning')
        del attrs['realname']
        self.assertEqual(decision(self.user, self.app)['state'], 'needs_profile')
        self.user['is_active'] = False
        self.assertEqual(decision(self.user, self.app)['state'], 'disabled')

    def test_role_label_and_site_names_use_unified_names(self):
        self.user['attributes']['portal']['amax_role'] = 'admin'
        self.assertEqual(role_label(self.user), 'STARGATE 管理员')
        self.user['attributes']['portal']['network_admin'] = True
        self.assertEqual(role_label(self.user), '网络管理员 · STARGATE 管理员')
        self.assertEqual(role_label(self.user, owner_only=True), 'STARGATE 管理员')
        self.assertEqual(site_name({'id': 'amax', 'name': 'Compute'}), 'STARGATE')
        self.assertEqual(site_name({'id': 'mission', 'name': 'YUI'}), 'Mission')
        self.assertEqual(site_name({'id': 'media', 'name': 'Media'}), 'pilipala')
        self.assertEqual(site_name({'id': 'network', 'name': 'Network'}), 'Tail')
        self.assertEqual(site_name({'id': 'custom', 'name': 'Lab'}), 'Lab')


if __name__ == "__main__":
    unittest.main()


class OptInMigrationTests(unittest.TestCase):
    def test_existing_members_keep_media_and_devices_without_reprovisioning(self):
        from identity.opt_in_migration import migrate
        from identity.policy import provisioning_revision
        class Directory:
            def __init__(self):
                self.members = {1: {'pk': 1, 'attributes': {'portal': {'id': 'a', 'grants': {}}}},
                                2: {'pk': 2, 'attributes': {'portal': {'id': 'b', 'grants': {'media': {'state': 'deny'}}}}},
                                3: {'pk': 3, 'attributes': {}}}
            def users(self):
                return list(self.members.values())
            def update_portal(self, pk, change):
                change(self.members[pk]['attributes']['portal'])
        directory = Directory()
        before = provisioning_revision(directory.members[1], {'id': 'media'})
        self.assertEqual(migrate(directory), 2)
        self.assertEqual(directory.members[1]['attributes']['portal']['grants']['media']['state'], 'allow')
        self.assertEqual(directory.members[1]['attributes']['portal']['grants']['network']['state'], 'allow')
        self.assertEqual(directory.members[2]['attributes']['portal']['grants']['media']['state'], 'deny')
        self.assertEqual(provisioning_revision(directory.members[1], {'id': 'media'}), before)
        self.assertEqual(migrate(directory), 0)

    def test_composed_names_go_back_to_the_real_name(self):
        from identity.realname_display_migration import migrate
        class Directory:
            def __init__(self):
                self.members = [{'pk': 1, 'name': '23-甲丙-戊乙丁', 'attributes': {'portal': {'realname': {'cohort': '23', 'advisor': '甲丙', 'name': '戊乙丁'}}}},
                                {'pk': 2, 'name': 'Old Name', 'attributes': {'portal': {}}}]
                self.calls = []
            def users(self):
                return self.members
            def call(self, method, path, data=None):
                self.calls.append((method, path, data))
                next(m for m in self.members if path == f"core/users/{m['pk']}/")['name'] = data['name']
        directory = Directory()
        self.assertEqual(migrate(directory), 1)
        self.assertEqual(directory.members[0]['name'], '戊乙丁')
        self.assertEqual(directory.members[1]['name'], 'Old Name')
        self.assertEqual(migrate(directory), 0)

