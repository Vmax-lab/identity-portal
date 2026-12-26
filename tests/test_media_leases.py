"""Synthetic reports and separate policy loads, with no live services."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import sqlite3
import unittest
from unittest.mock import Mock, patch

from identity import policy
from identity.app import create_app
from identity.worker import collect
import test_http_permissions as fixtures


class MediaLeaseTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.root = Path(self.temp.name) / 'runtime'
        self.root.mkdir(mode=0o700)
        env = patch.dict(os.environ, MEDIA_LEASE_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.config = self.app.extensions['portal_config']
        self.media = self.directory.apps[-1]
        self.assertEqual(self.media['id'], 'media')
        self.directory.members[3]['attributes']['portal']['portal_admin'] = True
        self.directory.members[1]['attributes']['portal']['legacy_media'] = True
        self.revision = policy.provisioning_revision(self.directory.user(3), self.media)
        self.headers = {'Authorization': 'Bearer synthetic-agent'}
        self.data = {'user_id': 'id3', 'revision': self.revision, 'state': 'applied', 'external_id': None}
        self.publish = self.app.extensions['publish'] = Mock(return_value=True)

    def post(self, **changes):
        return self.client.post('/internal/media/applied', json={**self.data, **changes}, headers=self.headers)

    def record(self):
        return self.directory.user(3)['attributes']['portal']['provisioning']['media']

    def access(self, now, decision=policy.decision):
        return decision(self.directory.user(3), self.media, now)

    def patches(self):
        return [x for x in self.directory.calls if x[0] == 'PATCH']

    def test_24_reconciliations_write_once_and_keep_renewing(self):
        for i in range(24):
            now = 1000 + 15*i
            with patch('time.time', return_value=now):
                result = self.client.get('/internal/media/desired', headers=self.headers)
                self.assertEqual(result.json['users'][0]['revision'], self.revision)
                self.assertEqual(self.post().status_code, 200)
                self.assertTrue(self.access(now+14)['allowed'])
        self.assertEqual(len(self.patches()), 1)
        self.assertEqual(self.record()['updated_at'], 1000)
        self.assertNotIn('valid_until', self.record())
        self.publish.assert_called_once_with(wait=0)
        self.assertEqual(self.access(now+89)['expires_at'], now+90)
        self.assertFalse(self.access(now+90)['allowed'])
        with self.app.extensions['workflow'].connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit").fetchone()[0], 1)

    def test_restart_with_no_file_denies_until_next_report_and_needs_no_patch(self):
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['provisioning'] = {'media': {**self.data, 'updated_at': 100, 'valid_until': 99999}}
        for now in (110, 140):
            # Recreate the HTTP app and load the policy as a stand-alone file,
            # as a separate directory process would after an empty runtime mount.
            self.app = create_app(self.config, self.directory)
            self.app.extensions['publish'] = self.publish
            self.client = self.app.test_client()
            check = runpy.run_path(policy.__file__)['decision']
            for reader in (policy.decision, check):
                self.assertFalse(self.access(now, reader)['allowed'])
            with patch('time.time', return_value=now):
                self.assertEqual(self.post().status_code, 200)
                collect(self.config['projection'], self.directory, 0)
            with sqlite3.connect(self.config['projection']) as db:
                self.assertEqual(db.execute("SELECT allowed,expires FROM identity_access "
                                            "WHERE user_id='id3' AND app_id='media'").fetchone(), (1, now+90))
            for reader in (policy.decision, check):
                self.assertTrue(self.access(now+1, reader)['allowed'])
            path, = self.root.iterdir()
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            path.unlink()
            self.assertFalse(self.access(now+2, check)['allowed'])
        self.assertEqual(self.patches(), [])
        self.assertEqual(self.publish.call_count, 2)

    def test_malformed_unreadable_future_and_mismatched_are_denied(self):
        with patch('time.time', return_value=110):
            self.assertEqual(self.post().status_code, 200)
        path, = self.root.iterdir()
        original = json.loads(path.read_bytes())
        with patch.object(Path, 'open', side_effect=PermissionError):
            self.assertFalse(self.access(112)['allowed'])
        for raw in (b'', b'{', b'[]', b'\xff', b' '*600, b'{"confirmed_at": 110}'):
            path.write_bytes(raw)
            self.assertFalse(self.access(112)['allowed'])
        for stamp in (None, True, -1, '110', 113, float('nan'), float('inf')):
            path.write_text(json.dumps({**original, 'confirmed_at': stamp}))
            self.assertFalse(self.access(112)['allowed'])
        path.write_text(json.dumps({**original, 'binding': 'mismatch'}))
        self.assertFalse(self.access(112)['allowed'])

    def test_state_mapping_and_revision_changes_each_use_one_write(self):
        with patch('time.time', return_value=1000):
            for fields in ({}, {'external_id': 'sample1'}, {'state': 'failed'}, {}):
                previous = len(self.patches())
                for _ in range(4):
                    self.assertEqual(self.post(**fields).status_code, 200)
                self.assertEqual(len(self.patches()), previous+1)
                self.assertEqual(self.access(1001)['allowed'], fields.get('state') != 'failed')
            attrs = self.directory.members[3]['attributes']['portal']
            attrs['media_role_revision'] = 'two'
            self.assertFalse(self.access(1001)['allowed'])
            self.assertEqual(self.post().status_code, 409)
            self.assertEqual(self.post(revision=policy.provisioning_revision(self.directory.user(3), self.media)).status_code, 200)
            self.assertEqual(len(self.patches()), 5)
            self.directory.members[3]['attributes']['portal']['portal_admin'] = False
            self.assertFalse(self.access(1001)['allowed'])

    def test_interrupted_atomic_replace_never_extends_prior_lease(self):
        with patch('time.time', return_value=1000):
            self.assertEqual(self.post().status_code, 200)
        path, = self.root.iterdir()
        initial = path.read_bytes()
        with patch('time.time', return_value=1080), patch('identity.agents.os.replace', side_effect=OSError):
            self.assertEqual(self.post().status_code, 503)
        self.assertEqual(list(self.root.iterdir()), [path])
        self.assertEqual(path.read_bytes(), initial)
        self.assertFalse(self.access(1090)['allowed'])
        self.assertEqual(len(self.patches()), 1)

    def test_repeated_user_reads_and_publisher_collections_never_patch(self):
        fixtures.HttpPermissionTests.login(self, 3)
        for _ in range(8):
            self.assertEqual(self.client.get('/api/me').status_code, 200)
            collect(self.config['projection'], self.directory, 0)
        self.assertEqual(self.patches(), [])

    def test_parallel_reports_share_a_single_transition(self):
        def report(_):
            with self.app.test_client() as client:
                return client.post('/internal/media/applied', json=self.data, headers=self.headers).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(report, range(12))), [200]*12)
        self.assertEqual(len(self.patches()), 1)
        self.assertEqual(self.publish.call_count, 1)

    def test_unchanged_profile_is_skipped_but_role_types_and_display_name_are_not(self):
        attrs = self.directory.members[3]['attributes']['portal']
        attrs['portal_admin'] = 1
        self.directory.update_portal(3, lambda x: x.update(portal_admin=True))
        self.assertIs(self.directory.user(3)['attributes']['portal']['portal_admin'], True)
        for _ in range(3):
            self.directory.update_portal(3, lambda x: None, sync_display_name=True)
        self.assertEqual(len(self.patches()), 2)
        self.assertEqual(self.directory.user(3)['name'], attrs['realname']['name'])
