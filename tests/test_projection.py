import sqlite3
import tempfile
import unittest
from pathlib import Path
from identity.projection import epoch, refresh


class ProjectionTests(unittest.TestCase):
    def test_projection_is_password_free_and_tracks_revocations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'accounts.sqlite'
            user = {'pk': 11, 'username': 'alice', 'name': 'Alice', 'is_active': True,
                    'password_change_date': '2026-10-15T12:00:00Z',
                    'attributes': {'portal': {'id': 'original-business-id', 'amax_role': 'admin', 'portal_admin': True, 'grants': {'media': {'state': 'allow'}}, 'realname': {'cohort': '23', 'advisor': '导师', 'name': '成员'}}}}
            apps = [{'id': 'amax', 'integrated': True, 'mode': 'default'},
                    {'id': 'media', 'integrated': True, 'mode': 'approval'}]
            refresh(path, [user], apps, 100)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT id,salt,password_hash,iterations FROM accounts').fetchone(),
                                 ('original-business-id', b'', b'', 0))
                self.assertEqual(db.execute('SELECT app_id,allowed FROM identity_access ORDER BY app_id').fetchall(),
                                 [('amax', 1), ('media', 1)])
            user['attributes']['portal']['portal_admin'] = False
            refresh(path, [user], apps, 104)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT allowed,expires FROM identity_access WHERE app_id='media'").fetchone(), (0, None))
            user['attributes']['portal']['grants'].clear()
            refresh(path, [user], apps, 105)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT allowed FROM identity_access WHERE app_id='media'").fetchone()[0], 0)
            user['attributes']['portal']['portal_admin'] = True
            refresh(path, [user], apps, 105.5)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT allowed FROM identity_access WHERE app_id='media'").fetchone()[0], 1)
            refresh(path, [], apps, 106)
            with sqlite3.connect(path) as db:
                self.assertIsNone(db.execute('SELECT enabled FROM accounts').fetchone())


class RefreshLifecycleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'projection.sqlite'
        self.apps = [{'id': app, 'integrated': True} for app in ('amax', 'mission')]
        self.users = [self.member(1), self.member(2)]
        refresh(self.path, self.users, self.apps, 100)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        with self.db:
            for user in self.users:
                for app in self.apps:
                    self.issue(user, app['id'])

    @staticmethod
    def member(pk):
        return {'pk': pk, 'username': f'user{pk}', 'name': 'Test', 'is_active': True,
                'password_change_date': 'initial',
                'attributes': {'portal': {'id': f'id{pk}', 'grants': {},
                               'realname': {'cohort': '25', 'advisor': 'test', 'name': 'test'}}}}

    def issue(self, user, app_id):
        uid = user['attributes']['portal']['id']
        key = uid + '-' + app_id
        self.db.execute('INSERT INTO login_sessions_v2 VALUES(?,?,?,?,?,?,?)',
                        (key, uid, user['username'], 'member', 0, 0, 9999999999999))
        self.db.execute('INSERT INTO identity_session_scopes VALUES(?,?,?)', (key, app_id, epoch(user)))

    def assert_sessions(self, expected):
        for table in ('login_sessions_v2', 'identity_session_scopes'):
            with self.subTest(table=table):
                self.assertEqual({r[0] for r in self.db.execute(f'SELECT token_hash FROM {table}')}, expected)

    def test_reuse_name_in_one_refresh_never_inherits_old_sessions(self):
        replacement = self.member(3)
        replacement['username'] = self.users[0]['username']
        refresh(self.path, [replacement, self.users[1]], self.apps, 101)
        self.assertEqual(self.db.execute("SELECT id FROM accounts WHERE username='user1'").fetchone(), ('id3',))
        for table, key in [('identity_users', 'id'), ('identity_access', 'user_id')]:
            self.assertIsNone(self.db.execute(f"SELECT 1 FROM {table} WHERE {key}='id1'").fetchone())
        self.assert_sessions({'id2-amax', 'id2-mission'})
        self.assertEqual(self.db.execute("SELECT value FROM account_metadata WHERE key='updated_at'").fetchone(),
                         ('101000',))

    def test_live_username_swap_uses_business_ids_for_roles(self):
        first, second = self.users
        first['username'], second['username'] = second['username'], first['username']
        self.apps.append({'id': 'media', 'integrated': True})
        second['attributes']['portal']['portal_admin'] = True
        refresh(self.path, self.users, self.apps, 101)
        self.assertEqual(self.db.execute('SELECT id,username FROM accounts ORDER BY id').fetchall(),
                         [('id1','user2'), ('id2','user1')])
        self.assertEqual(self.db.execute("SELECT user_id,allowed FROM identity_access WHERE app_id='media' ORDER BY user_id").fetchall(),
                         [('id1', 0), ('id2', 1)])

    def test_disable_then_reenable_cannot_restore_any_previous_login(self):
        self.users[0]['is_active'] = False
        refresh(self.path, self.users, self.apps, 101)
        self.assertEqual(self.db.execute("SELECT enabled FROM accounts WHERE id='id1'").fetchone(), (0,))
        self.assert_sessions({'id2-amax', 'id2-mission'})
        self.users[0]['is_active'] = True
        refresh(self.path, self.users, self.apps, 102)
        self.assert_sessions({'id2-amax', 'id2-mission'})

    def test_obsolete_denials_do_not_interrupt_stargate_or_mission(self):
        for app in ('amax', 'mission'):
            self.users[0]['attributes']['portal']['grants'][app] = {'state': 'deny'}
        refresh(self.path, self.users, self.apps, 101)
        self.assert_sessions({'id1-amax', 'id1-mission', 'id2-amax', 'id2-mission'})

    def test_media_revocation_only_ends_affected_session(self):
        self.apps.append({'id': 'media', 'integrated': True})
        for user in self.users:
            user['attributes']['portal']['portal_admin'] = True
        refresh(self.path, self.users, self.apps, 101)
        with self.db:
            for user in self.users:
                self.issue(user, 'media')
        for state in (False, True):
            self.users[0]['attributes']['portal']['portal_admin'] = state
            refresh(self.path, self.users, self.apps, 102)
            self.assert_sessions({'id1-amax', 'id1-mission', 'id2-amax', 'id2-mission', 'id2-media'})

    def test_removing_an_application_only_ends_its_sessions(self):
        refresh(self.path, self.users, self.apps[:1], 101)
        self.assert_sessions({'id1-amax', 'id2-amax'})

    def test_password_change_and_sign_out_all_invalidate_only_their_own_sessions(self):
        self.users[0]['password_change_date'] = 'next'
        refresh(self.path, self.users, self.apps, 101)
        self.assert_sessions({'id2-amax', 'id2-mission'})
        self.users[1]['attributes']['portal']['session_version'] = 1
        refresh(self.path, self.users, self.apps, 102)
        self.assert_sessions(set())

    def test_refresh_during_login_preserves_pending_scope_and_cleans_orphans(self):
        with self.db:
            self.db.execute("DELETE FROM identity_session_scopes WHERE token_hash='id1-amax'")
            self.db.execute("DELETE FROM login_sessions_v2 WHERE token_hash='id2-mission'")
        refresh(self.path, self.users, self.apps, 101)
        with self.db:
            self.db.execute("INSERT INTO identity_session_scopes VALUES('id1-amax','amax','initial:0')")
        self.assert_sessions({'id1-amax', 'id1-mission', 'id2-amax'})
        self.users[0]['is_active'] = False
        with self.db:
            self.db.execute("DELETE FROM identity_session_scopes WHERE token_hash='id1-amax'")
        refresh(self.path, self.users, self.apps, 102)
        self.assert_sessions({'id2-amax'})

    def test_invalid_input_rolls_back_accounts_acl_and_timestamp(self):
        before = list(self.db.iterdump())
        duplicate = self.member(3)
        duplicate['username'] = self.users[1]['username']
        with self.assertRaises(sqlite3.IntegrityError):
            refresh(self.path, [duplicate, self.users[1]], self.apps, 102)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_duplicate_business_ids_cannot_replace_an_existing_snapshot(self):
        before = list(self.db.iterdump())
        self.users[1]['attributes']['portal']['id'] = 'id1'
        with self.assertRaises(sqlite3.IntegrityError):
            refresh(self.path, self.users, self.apps, 101)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_failure_after_cleanup_preserves_both_session_tables_and_previous_snapshot(self):
        with self.db:
            self.db.execute("""CREATE TRIGGER stop_update BEFORE INSERT ON account_metadata
                               BEGIN SELECT RAISE(ABORT, 'fixture rollback'); END""")
        before = list(self.db.iterdump())
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'fixture rollback'):
            refresh(self.path, [], self.apps, 102)
        self.assertEqual(list(self.db.iterdump()), before)


if __name__ == '__main__':
    unittest.main()
