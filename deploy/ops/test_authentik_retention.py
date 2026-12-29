"""Candidate selection and guard rails only. No Authentik or database service needed."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import unittest

from deploy.ops import authentik_retention as tool

ANCHOR = datetime(2026, 1, 1, tzinfo=timezone.utc)
HANDLER = 'authentik.events.tasks.event_trigger_handler'
DISPATCH = 'authentik.events.tasks.event_trigger_dispatch'


def offset(days):
    return (ANCHOR + timedelta(days=days)).isoformat()


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE authentik_tenants_tenant(tenant_uuid, schema_name, ready);
            INSERT INTO authentik_tenants_tenant VALUES(1,'public',1),(2,'other',1);
            CREATE TABLE authentik_tasks_task(message_id,tenant_id,state,aggregated_status,
                                             mtime,result_expiry,actor_name);
            CREATE TABLE authentik_tasks_taskdependency(task_id,dependency_id);
            CREATE TABLE authentik_events_event(event_uuid,expiring,action,created,expires);
            CREATE TABLE authentik_events_notification(event_id);
        """)

    def selected(self, kind, batch=100):
        sql, (cut, anchor, size) = tool.plan(kind, batch, 1, False, ANCHOR)
        self.assertNotIn('FOR UPDATE', sql)
        params = (cut.isoformat(), anchor.isoformat(), size)
        return [r[0] for r in self.db.execute(sql.replace('%s', '?'), params)]

    def task(self, key, *, tenant=1, state='done', summary='info', days=8, expiry=-1, actor=HANDLER):
        self.db.execute("INSERT INTO authentik_tasks_task VALUES(?,?,?,?,?,?,?)",
                        (key, tenant, state, summary, offset(-days),
                         None if expiry is None else offset(expiry), actor))

    def test_only_old_completed_triggers_with_expired_results(self):
        self.task(1, actor=DISPATCH)
        self.task(2, state='queued')
        self.task(3, state='rejected')
        self.task(4, expiry=None)
        self.task(5, expiry=1)
        self.task(6, days=7)
        self.task(7, actor='different')
        self.task(8, state='running')
        self.task(9, summary='error')
        self.task(10, summary='warning')
        self.task(11, days=20, expiry=0, summary='done')
        self.assertEqual(self.selected('tasks'), [11, 1])
        self.assertEqual(self.selected('tasks', 1), [11])

    def test_dependencies_and_other_tenants_stay_out(self):
        self.task(1)
        self.task(2)
        self.task(3, tenant=2)
        self.task(4)
        self.db.execute("INSERT INTO authentik_tasks_taskdependency VALUES(1,2)")
        self.assertEqual(self.selected('tasks'), [4])
        self.db.execute('UPDATE authentik_tenants_tenant SET ready=0')
        self.assertEqual(self.selected('tasks'), [])

    def test_event_retention_never_shortens_existing_expiry(self):
        for key, age, expiry, enabled, action in (
            (1, 120, -1, 1, 'model_updated'), (2, 120, 50, 1, 'model_updated'),
            (3, 120, -1, 0, 'model_updated'), (4, 120, -1, 1, 'login'),
            (5, 90, -1, 1, 'model_updated'), (6, 150, -1, 1, 'model_updated'),
        ):
            self.db.execute('INSERT INTO authentik_events_event VALUES(?,?,?,?,?)',
                            (key, enabled, action, offset(-age), offset(expiry)))
        self.db.execute('INSERT INTO authentik_events_notification VALUES(6)')
        self.assertEqual(self.selected('events'), [1])


class GuardTests(unittest.TestCase):
    def test_reject_unbounded_or_ambiguous_parameters(self):
        for args in [('unknown', 1, 1, False), ('tasks', 501, 1, True), ('events', 1, 21, True),
                     ('tasks', 0, 1, True), ('tasks', 1, 0, True), ('events', 1, 1, 'false'),
                     ('tasks', True, 1, True), ('tasks', 10, 2, False)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                tool.plan(*args, ANCHOR)

    def test_apply_uses_parent_row_locks_and_fixed_cutoffs(self):
        for kind, alias, days in [('tasks', 't', 7), ('events', 'e', 90)]:
            sql, params = tool.plan(kind, 500, 20, True, ANCHOR)
            self.assertIn('FOR UPDATE OF '+alias+' SKIP LOCKED', sql)
            self.assertEqual(params, (ANCHOR-timedelta(days=days), ANCHOR, 500))

    def test_unexpected_cascade_or_overflow_aborts(self):
        tool.verify_deletions('parent', 'child', 2, 4, (6, {'parent': 2, 'child': 4}))
        tool.verify_deletions('parent', 'child', 1, 0, (1, {'parent': 1}))
        for logs, result in [(1, (2, {'parent': 1, 'other': 1})), (0, (0, {})),
                             (0, (3, {'parent': 1})), (4001, (4002, {'parent': 1, 'child': 4001}))]:
            with self.assertRaises(RuntimeError):
                tool.verify_deletions('parent', 'child', 1, logs, result)

    def test_inventory_only_outputs_aggregates_inside_read_only_transaction(self):
        sql = Path(__file__).with_name('authentik-inventory.sql').read_text()
        self.assertIn('REPEATABLE READ READ ONLY', sql)
        self.assertTrue(sql.strip().endswith('COMMIT;'))
        self.assertNotRegex(sql.lower(), r'\b(insert|delete|update|alter|truncate|drop|copy|context|message)\b')

    def test_runtime_mount_only_has_one_writer(self):
        text = Path(__file__).with_name('media-leases.compose.yaml').read_text()
        self.assertEqual(text.count('/run/portal-media-leases:rw'), 1)
        self.assertEqual(text.count('/run/portal-media-leases:ro'), 3)
        self.assertEqual(text.count('/data/portal_policy.py:ro'), 2)
