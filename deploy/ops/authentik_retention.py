"""Bounded maintenance helper for the 2026.8.4 ak shell. Loading it does nothing.

Read-only selection by default. Use Django's deletion collector, never raw
DELETE, so TaskLog relations follow the versioned application model.
"""
from datetime import timedelta
import time

TASKS = """
SELECT t.message_id
FROM authentik_tasks_task t
JOIN authentik_tenants_tenant tenant ON tenant.tenant_uuid = t.tenant_id
WHERE tenant.schema_name = 'public' AND tenant.ready
  AND t.state = 'done' AND t.aggregated_status IN ('done', 'info')
  AND t.mtime < %s AND t.result_expiry <= %s
  AND t.actor_name IN ('authentik.events.tasks.event_trigger_handler',
                       'authentik.events.tasks.event_trigger_dispatch')
  AND NOT EXISTS (SELECT 1 FROM authentik_tasks_taskdependency d WHERE d.task_id=t.message_id)
  AND NOT EXISTS (SELECT 1 FROM authentik_tasks_taskdependency d WHERE d.dependency_id=t.message_id)
ORDER BY t.mtime, t.message_id LIMIT %s
"""
EVENTS = """
SELECT e.event_uuid FROM authentik_events_event e
WHERE e.expiring AND e.action = 'model_updated'
  AND e.created < %s AND e.expires <= %s
  AND NOT EXISTS (SELECT 1 FROM authentik_events_notification n WHERE n.event_id=e.event_uuid)
ORDER BY e.created, e.event_uuid LIMIT %s
"""
RULES = {'tasks': (TASKS, 7), 'events': (EVENTS, 90)}
MAX_LOGS = 4000


def plan(kind, batch, batches, apply, anchor):
    if kind not in RULES or type(apply) is not bool:
        raise ValueError('Expected tasks or events and a boolean apply flag')
    if type(batch) is not int or type(batches) is not int or not (1 <= batch <= 500 and 1 <= batches <= 20):
        raise ValueError('Limits: 1-500 parents per transaction, 1-20 transactions')
    if not apply and batches != 1:
        raise ValueError('Preview is a single read-only batch')
    sql, days = RULES[kind]
    if apply:
        sql += ' FOR UPDATE OF ' + ('t' if kind == 'tasks' else 'e') + ' SKIP LOCKED'
    return sql, (anchor - timedelta(days=days), anchor, batch)


def verify_deletions(parent, child, expected, log_count, result):
    total, counts = result
    allowed = {parent: expected}
    if log_count:
        allowed[child] = log_count
    actual = {key: count for key, count in counts.items() if count}
    if actual != allowed or total != expected + log_count or log_count > MAX_LOGS:
        raise RuntimeError('Unexpected deletion scope, rolling back this batch')


def run(kind='tasks', *, batch=100, batches=1, apply=False):
    from authentik import authentik_version
    from authentik.events.models import Event
    from authentik.tasks.models import Task, TaskLog
    from django.db import connection, transaction
    from django.utils.timezone import now

    if authentik_version() != '2026.8.4' or connection.vendor != 'postgresql':
        raise RuntimeError('Revalidate models before using a different backend or version')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('An independent transaction per batch is required')

    sql, params = plan(kind, batch, batches, apply, now())
    started = time.monotonic()
    parent = Task if kind == 'tasks' else Event
    for index in range(batches):
        if time.monotonic() - started >= 90:
            break
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            if not apply:
                cursor.execute('SET TRANSACTION READ ONLY')
            cursor.execute("SET LOCAL lock_timeout = '1s'")
            cursor.execute("SET LOCAL statement_timeout = '15s'")
            cursor.execute("SET LOCAL idle_in_transaction_session_timeout = '30s'")
            cursor.execute('SELECT current_schema()')
            if cursor.fetchone() != ('public',):
                raise RuntimeError('Expected the public tenant')
            if apply:
                cursor.execute('SELECT pg_try_advisory_xact_lock(119, 1)')
                if not cursor.fetchone()[0]:
                    raise RuntimeError('Another maintenance batch is running')
            cursor.execute(sql, params)
            ids = [row[0] for row in cursor.fetchall()]
            if not ids:
                print('No matching unlocked candidates in this round.')
                return
            logs = 0
            if kind == 'tasks':
                logs = TaskLog.objects.filter(task_id__in=ids).order_by()[:MAX_LOGS+1].count()
                if logs > MAX_LOGS:
                    raise RuntimeError('Too many logs, reduce batch size')
            if apply:
                # The normal Event manager hides expired rows. Keep the exact
                # selected IDs and their row locks through deletion and validation.
                source = Task.objects if kind == 'tasks' else Event.objects.including_expired()
                result = source.filter(pk__in=ids).delete()
                verify_deletions(parent._meta.label, TaskLog._meta.label, len(ids), logs, result)
        print('Committed' if apply else 'Preview', kind, index+1, 'parents', len(ids), 'logs', logs, flush=True)
        if len(ids) < batch or index+1 >= batches:
            return
        time.sleep(1)
