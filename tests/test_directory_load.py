"""Count directory HTTP requests with separate web and publisher clients."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sqlite3
from unittest.mock import Mock, patch
import unittest

from identity.agents import confirm_media
from identity.app import create_app
from identity.directory import Directory
from identity.policy import decision, provisioning_revision
from identity.projection import request_refresh
from identity.worker import collect
import test_http_permissions as fixtures


class DirectoryLoad(unittest.TestCase):
    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.enterContext(patch.dict('os.environ', MEDIA_LEASE_DIR=str(root)))
        self.clock = self.enterContext(patch('time.time', return_value=1000))
        self.config = self.app.extensions['portal_config']
        self.web, self.publisher = [Directory('https://directory.example', 'synthetic') for _ in range(2)]
        self.app = create_app(self.config, self.web)
        self.app.testing = True
        self.client = self.app.test_client()
        self.path = self.config['projection']
        self.headers = {'Authorization': 'Bearer synthetic-agent'}
        self.counts = Counter()
        self.enterContext(patch('requests.Session.request', side_effect=self.request))
        for pk in range(1, 11):
            user = self.directory.members[pk] = deepcopy(self.directory.members[1])
            user.update(pk=pk, username=f'member{pk}')
            attrs = user['attributes']['portal']
            attrs['id'] = f'id{pk}'
            revision = provisioning_revision(user, self.directory.apps[-1])
            applied = dict(state='applied', external_id=f'viewer{pk}', revision=revision, updated_at=900)
            attrs['provisioning'] = {'media': applied}
            confirm_media(attrs, applied, 990)

    def request(self, method, url, *, json, params, **kwargs):
        path = url.split('/api/v3/')[1]
        self.counts[method, path if path.endswith('s/') else 'detail'] += 1
        if path in ('core/users/', 'core/groups/'):
            rows = (self.directory.users() if path == 'core/users/'
                    else [self.directory.catalog() | {'name': 'portal-catalog'}])
            result = {'results': rows, 'pagination': {'next': None}}
        elif method == 'GET':
            result = self.directory.user(path.split('/')[2])
        else:
            result = self.directory.call(method, path, data=json)
        return Mock(status_code=200, content=True, json=Mock(return_value=deepcopy(result)))

    def desired(self):
        response = self.client.get('/internal/media/desired', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json['users']

    def report(self, row, **changes):
        return self.client.post('/internal/media/applied', headers=self.headers, json={
            'user_id': row['id'], 'revision': row['revision'], 'external_id': row['external_id'],
            'state': 'applied', **changes}).status_code

    def test_three_minutes_of_polling(self):
        for _ in range(12):
            self.clock.return_value += 15
            collect(self.path, self.publisher, 0)
            rows = self.desired()
            self.assertEqual(len(rows), 10)
            for row in rows:
                self.assertEqual(self.report(row), 200)
        self.assertEqual(self.counts, {('GET', 'core/users/'): 12, ('GET', 'core/groups/'): 12})

    def test_six_polls_and_56_reports_including_one_expired_lease(self):
        # Before coalescing: 12 collections + 6 polls + 56 reports = 74 list
        # and 74 group queries, plus 56 individual reads.
        for tick in range(12):
            self.clock.return_value += 15
            collect(self.path, self.publisher, 0)
            if tick % 2 == 0:
                for row in self.desired()[:9 if tick < 8 else 10]:
                    self.assertEqual(self.report(row), 200)
            if tick == 8:
                collect(self.path, self.publisher, 1)  # Requested by lease recovery.
        self.assertEqual(self.counts, {('GET', 'core/users/'): 14, ('GET', 'core/groups/'): 14,
                                       ('GET', 'detail'): 1})

    def test_overlap_uses_the_scheduled_collection_without_queueing_another(self):
        collect(self.path, self.publisher, 0)
        # The older collection began 1.2 s before the 15 s timer started.
        self.clock.return_value += 17.2
        self.directory.members[1]['is_active'] = False

        def finish_collection(delay):
            # The next pair of 600 ms reads is still in progress.
            self.clock.return_value += delay
            if self.clock.return_value < 1017.4:
                return
            with sqlite3.connect(self.path) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM projection_requests').fetchone()[0], 0)
            collect(self.path, self.publisher, 0)

        with patch('time.sleep', side_effect=finish_collection):
            self.assertFalse(self.desired()[0]['allowed'])
        self.assertEqual(self.counts.total(), 4)

    def test_catalog_always_read_directly_even_if_user_list_contains_an_old_copy(self):
        self.directory.members[11] = {'username': 'portal-service', 'type': 'service_account',
                                      'groups_obj': [self.directory.catalog() | {'name': 'portal-catalog'}]}
        self.directory.apps[-1]['enabled'] = False
        collect(self.path, self.publisher, 0)
        self.assertFalse(self.desired()[0]['allowed'])
        self.assertEqual(self.counts, {('GET', 'core/users/'): 1, ('GET', 'core/groups/'): 1})

    def test_pending_revocation_and_forged_projection_never_supply_grants(self):
        for pending in (False, True):
            self.directory.members[1]['is_active'] = True
            self.clock.return_value += 15
            collect(self.path, self.publisher, 0)
            self.directory.members[1]['is_active'] = False
            if pending:
                self.assertTrue(request_refresh(self.path, revoke_user='id1', wait=0))
            else:
                with sqlite3.connect(self.path) as db:
                    db.execute("UPDATE account_metadata SET value='bad'||value WHERE key='media_round'")
            self.assertFalse(self.desired()[0]['allowed'])
        self.assertEqual(self.counts.total(), 8)

    def test_writes_invalidate_the_round_and_old_reports(self):
        collect(self.path, self.publisher, 0)
        old = self.desired()[0]
        self.web.call('PATCH', 'core/users/1/', data={'is_active': False})
        self.assertEqual(self.report(old), 409)
        self.assertFalse(self.desired()[0]['allowed'])

    def test_slow_fallback_does_not_block_revocation_or_publish_pre_write_data(self):
        users = self.web.users

        def raced_read():
            result = users()
            self.clock.return_value += 0.1
            pool.submit(self.web.call, 'PATCH', 'core/users/1/', data={'is_active': False}).result(1)
            return result

        with ThreadPoolExecutor(1) as pool, patch.object(self.web, 'users', side_effect=raced_read):
            self.assertEqual(self.client.get('/internal/media/desired', headers=self.headers).status_code, 503)
        self.assertFalse(self.desired()[0]['allowed'])

    def test_catalog_write_drops_previous_grant(self):
        collect(self.path, self.publisher, 0)
        old = self.desired()[0]
        self.web.update_application('media', lambda app: app.update(enabled=False))
        self.assertEqual(self.report(old), 409)
        self.assertFalse(self.desired()[0]['allowed'])

    def test_out_of_phase_uses_new_collection_and_renews_once_for_90_seconds(self):
        collect(self.path, self.publisher, 0)
        self.clock.return_value += 7

        def publish(_):
            collect(self.path, self.publisher, 1)

        with patch('time.sleep', side_effect=publish):
            row = self.desired()[0]
        self.assertEqual(self.report(row), 200)
        self.assertEqual(self.counts.total(), 4)
        self.assertTrue(decision(self.directory.user(1), self.directory.apps[-1], 1096)['allowed'])
        self.assertFalse(decision(self.directory.user(1), self.directory.apps[-1], 1097)['allowed'])
        self.directory.members[1]['is_active'] = False
        self.assertEqual(self.report(row), 409)

    def test_interactive_reads_are_live_even_during_a_media_round(self):
        collect(self.path, self.publisher, 0)
        self.desired()
        self.counts.clear()
        self.assertEqual(self.client.get('/healthz').status_code, 200)
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.counts.total(), 0)
        fixtures.HttpPermissionTests.login(self, 1)
        for path in ('/', '/api/me'):
            self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.counts, {('GET', 'detail'): 2, ('GET', 'core/groups/'): 2})
        self.directory.members[1]['is_active'] = False
        self.assertIsNone(self.client.get('/api/me').json['user'])

    def test_delayed_or_changed_reports_recheck_directory(self):
        old = self.desired()[0]
        self.directory.members[1]['is_active'] = False
        self.clock.return_value += 10
        self.assertEqual(self.report(old), 409)
        self.assertEqual(self.report(self.desired()[1], external_id='other'), 200)
        self.assertEqual(self.counts['PATCH', 'detail'], 1)
