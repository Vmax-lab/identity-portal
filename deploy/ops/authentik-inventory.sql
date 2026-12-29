\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '60s';
SET LOCAL lock_timeout = '1s';
SET LOCAL idle_in_transaction_session_timeout = '30s';
SET LOCAL search_path = public, pg_catalog;
SET LOCAL TIME ZONE 'UTC';

SELECT current_timestamp AS snapshot_utc, event_retention, ready
FROM authentik_tenants_tenant WHERE schema_name='public';

SELECT relname, pg_total_relation_size(relid) AS total_bytes,
       pg_table_size(relid) AS table_and_toast_bytes,
       pg_indexes_size(relid) AS index_bytes,
       n_live_tup, n_dead_tup, last_autovacuum, last_autoanalyze
FROM pg_stat_user_tables
WHERE schemaname='public'
  AND relname IN ('authentik_tasks_task','authentik_tasks_tasklog','authentik_events_event')
ORDER BY relname;

SELECT t.state, count(*) AS rows, min(t.mtime) AS oldest,
       count(*) FILTER (WHERE t.mtime < now()-interval '30 days') AS older_30d,
       count(*) FILTER (WHERE t.state IN ('done','rejected') AND n.ready
                         AND t.result_expiry <= now()
                         AND t.mtime <= now()-interval '7 days'
                         AND t.mtime > now()-interval '30 days') AS extra_auto_purge_if_7d,
       count(*) FILTER (WHERE t.result_expiry IS NULL) AS no_expiry,
       count(*) FILTER (WHERE t.result_expiry > now()) AS still_needed,
       count(*) FILTER (WHERE t.result_expiry <= now()) AS expired_result,
       count(*) FILTER (WHERE t.result_expiry <= now() AND t.mtime < now()-interval '7 days'
                         AND t.actor_name IN ('authentik.events.tasks.event_trigger_handler',
                                              'authentik.events.tasks.event_trigger_dispatch')) AS triggers_over_7d,
       max(t.mtime) FILTER (WHERE t.actor_name='authentik.core.tasks.clean_expired_models') AS last_expiry_run
FROM authentik_tasks_task t JOIN authentik_tenants_tenant n ON t.tenant_id=n.tenant_uuid
WHERE n.schema_name='public' GROUP BY t.state;

SELECT count(*) AS events, min(created) AS oldest,
       count(*) FILTER (WHERE expiring AND expires <= now()) AS expired,
       count(*) FILTER (WHERE NOT expiring) AS permanent,
       count(*) FILTER (WHERE action='model_updated' AND created >= now()-interval '1 hour') AS updates_hour,
       count(*) FILTER (WHERE action='model_updated' AND created >= now()-interval '1 day') AS updates_day,
       count(*) FILTER (WHERE action='model_updated' AND created < now()-interval '90 days'
                         AND expiring AND expires <= now()) AS old_expired_updates
FROM authentik_events_event;
COMMIT;
