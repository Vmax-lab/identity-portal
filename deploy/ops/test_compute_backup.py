"""Offline producer tests. All databases, key bytes and notification endpoints are synthetic."""
from contextlib import closing
import fcntl
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.ops.offsite import sources

OPS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('compute_backup', OPS/'compute-backup/backup.py')
job = importlib.util.module_from_spec(spec)
with patch.object(sys, 'path', sys.path.copy()):
    spec.loader.exec_module(job)


def template(name):
    lines = (OPS/'offsite'/(name+'.env.example')).read_text().splitlines()
    line, = [line for line in lines if line.startswith('SOURCE_JSON=')]
    return json.loads(line.partition('=')[2])


def db(path, value):
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('CREATE TABLE records(id INTEGER)')
        conn.execute('INSERT INTO records VALUES(?)', (value,))
        conn.commit()


def contents(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as conn:
        return conn.execute('SELECT id FROM records').fetchall()


class ComputeBackup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.parent = self.root/'backups/sets'
        self.parent.mkdir(parents=True)
        self.data = self.root/'data'
        (self.data/'portal-rollout').mkdir(parents=True)
        (self.data/'portal-rollout/active').write_text('fixture')
        (self.data/'teams.json').write_text('[{"id":"red"}]')
        db(self.data/'portal.sqlite', 1)
        (self.data/'portal.sqlite.invite-key').write_bytes(b'x'*32)
        self.red = self.team('red', 2)
        self.cfg = template('compute')
        self.assertIs(self.cfg['confirmed'], False)
        self.cfg.update(confirmed=True, directory=str(self.parent), lock=str(self.parent/'backup.lock'))
        for change in (patch.object(job, 'guard'), patch.object(job.shutil, 'disk_usage',
                       return_value=SimpleNamespace(free=4*job.GIB))):
            self.addCleanup(change.stop)
            change.start()

    def team(self, name, value):
        team = self.data/'teams'/name
        team.mkdir(parents=True)
        db(team/'portal.sqlite', value)
        db(team/'accounts.sqlite', value+10)
        (team/'bootstrap.json').write_text('{"source":"fixture"}')
        (team/'accounts.sqlite.key').write_bytes(bytes([value])*32)
        (team/'portal.sqlite.invite-key').write_bytes(bytes([value+1])*32)
        return team

    def test_wal_online_copy_dynamic_teams_and_offsite_round_trip(self):
        blue = self.team('blue', 3)
        (blue/'extra.key').write_bytes(b'fixture')
        with closing(sqlite3.connect(self.red/'portal.sqlite')) as live:
            live.execute('PRAGMA journal_mode=WAL')
            live.execute('PRAGMA wal_autocheckpoint=0')
            live.execute('INSERT INTO records VALUES(4)')
            live.commit()
            with patch.object(job.sources, 'snapshot', wraps=job.sources.snapshot) as backup:
                result = job.produce(self.root)
            self.assertEqual(len(backup.call_args_list), 5)
            self.assertTrue(all(args.kwargs['full'] for args in backup.call_args_list))
            live.execute('INSERT INTO records VALUES(5)')
            live.commit()
        self.assertEqual(contents(result/'portal.sqlite'), [(1,)])
        self.assertEqual(contents(result/'teams/red/portal.sqlite'), [(2,), (4,)])
        self.assertEqual(contents(result/'teams/blue/accounts.sqlite'), [(13,)])
        self.assertEqual((result/'teams/blue/extra.key').read_bytes(), b'fixture')
        manifest = json.loads((result/'manifest.json').read_text())
        self.assertEqual(manifest['status'], 'ok')
        self.assertEqual(manifest['teams'], ['blue','red'])
        self.assertEqual(len(manifest['files']), 15)
        for key, entry in manifest['files'].items():
            payload = (result/key).read_bytes()
            self.assertEqual(entry, dict(size=len(payload), sha256=hashlib.sha256(payload).hexdigest()))
        with sources.prepare('compute', {'SOURCE_JSON': json.dumps(self.cfg)}, lambda: None) as (path, files):
            self.assertEqual(path, result)
            self.assertEqual(files, sources.compute(result, self.cfg, historical=True))
            with self.assertRaises(BlockingIOError):
                job.produce(self.root)

    def test_each_copy_gets_full_integrity_check_before_one_atomic_rename(self):
        queries = []
        connect = sqlite3.connect
        rename = Path.rename
        published = []

        def tracked(*args, **kwargs):
            handle = connect(*args, **kwargs)
            handle.set_trace_callback(queries.append)
            return handle

        def inspect_stage(stage, dest):
            self.assertEqual(stage.parent, self.parent)
            self.assertTrue(stage.name.startswith('.incomplete-'))
            self.assertFalse(dest.exists())
            self.assertEqual(queries.count('PRAGMA integrity_check'), 3)
            self.assertEqual(json.loads((stage/'manifest.json').read_text())['status'], 'ok')
            published.append(dest)
            return rename(stage, dest)

        with patch.object(sqlite3, 'connect', side_effect=tracked), patch.object(Path, 'rename', inspect_stage):
            final = job.produce(self.root)
        self.assertEqual(published, [final])

    def test_unapproved_status_and_unexpected_files_rejected(self):
        path = job.produce(self.root)
        manifest = path/'manifest.json'
        record = json.loads(manifest.read_text())
        manifest.write_text(json.dumps(dict(record, status='failed')))
        with self.assertRaises(ValueError):
            sources.compute(path, self.cfg)
        manifest.write_text(json.dumps(record))
        (path/'extra').write_text('unrelated')
        with self.assertRaises(ValueError):
            sources.compute(path, self.cfg)

    def test_declared_team_without_directory_or_key_stops_before_publication(self):
        key = self.red/'accounts.sqlite.key'
        key.unlink()
        with self.assertRaises(OSError):
            job.produce(self.root)
        key.write_bytes(b'fixture')
        (self.data/'teams.json').write_text('[{"id":"missing"}]')
        with self.assertRaises(ValueError):
            job.produce(self.root)
        self.assertFalse(list(self.parent.glob('*Z')))

    def test_duplicate_or_traversal_and_link_rejected(self):
        for data in ('[{"id":"../bad"}]', '[{"id":"red"},{"id":"red"}]'):
            (self.data/'teams.json').write_text(data)
            with self.assertRaises(ValueError):
                job.produce(self.root)
        (self.data/'teams.json').write_text('[]')
        (self.data/'teams/other').symlink_to(self.red)
        with self.assertRaises(ValueError):
            job.produce(self.root)

    def test_recovery_rejects_swapped_keys_and_incomplete_pair(self):
        self.team('blue', 3)
        path = job.produce(self.root)
        key = path/'teams/red/accounts.sqlite.key'
        key.write_bytes((path/'teams/blue/accounts.sqlite.key').read_bytes())
        with self.assertRaises(ValueError):
            sources.compute(path, self.cfg, historical=True)
        key.unlink()
        with self.assertRaises(OSError):
            sources.compute(path, self.cfg, historical=True)

    def test_failure_before_rename_never_rotates_or_exposes_partial_set(self):
        previous = job.produce(self.root)
        (self.red/'accounts.sqlite').write_bytes(b'invalid database')
        with self.assertRaises(sqlite3.DatabaseError):
            job.produce(self.root, keep=1)
        self.assertEqual(list(self.parent.glob('*Z')), [previous])
        self.assertFalse(list(self.parent.glob('.incomplete-*')))

    def test_rotation_preserves_legacy_unrelated_failed_and_damaged(self):
        old = self.parent.parent/'portal-old.sqlite'
        old.write_bytes(b'legacy')
        manual = self.parent.parent/'before-manual'
        manual.mkdir()
        broken = self.parent/'20260101T000000000000Z'
        broken.mkdir()
        (broken/'manifest.json').write_text('{"status":"failed"}')
        damaged = job.produce(self.root)
        (damaged/'teams/red/bootstrap.json').write_text('changed')
        oldest = job.produce(self.root)
        middle = job.produce(self.root)
        newest = job.produce(self.root)
        self.assertFalse(oldest.exists())
        self.assertTrue(all(p.exists() for p in (manual, broken, damaged, middle, newest)))
        self.assertEqual(old.read_bytes(), b'legacy')
        for count in (0, 15):
            with self.assertRaises(ValueError):
                job.produce(self.root, count)
        job.produce(self.root, keep=14)
        self.assertTrue(middle.exists())

    def test_exact_disk_floor_and_fixed_deduplicated_alert(self):
        env = {'NTFY_TOPIC':'x'*40}
        state = self.root/'notify.json'
        limit = job.MIN_SET + job.GIB
        job.shutil.disk_usage.return_value.free = limit-1
        with patch.object(job.alerts, 'send') as send:
            for _ in range(2):
                self.assertEqual(job.run(env, self.root, state, 2), 1)
            self.assertFalse(list(self.parent.glob('*Z')))
            send.assert_called_once_with('ntfy.sh', '/'+'x'*40, '计算备份 空间不足')
            job.shutil.disk_usage.return_value.free = limit
            self.assertEqual(job.run(env, self.root, state, 2), 0)
            self.assertEqual(send.call_args.args[-1], '计算备份 已恢复')

    def test_growing_data_and_producer_lock(self):
        with (self.parent/'backup.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                job.produce(self.root)
        with patch.object(job, 'MIN_SET', 1):
            size = job.inspect_source(self.data)[2]
            self.assertGreater(size, (self.data/'portal.sqlite').stat().st_size)
            job.shutil.disk_usage.return_value.free = job.GIB+size-1
            with self.assertRaises(job.LowSpace):
                job.produce(self.root)

    def test_source_key_change_during_copy_aborts(self):
        original = job.sources.snapshot
        def mutate(*args, **kwargs):
            original(*args, **kwargs)
            (self.red/'accounts.sqlite.key').write_bytes(b'changed')
        with patch.object(job.sources, 'snapshot', side_effect=mutate):
            with self.assertRaises(ValueError):
                job.produce(self.root)
        self.assertFalse(list(self.parent.glob('*Z')))

    def test_control_mapping_includes_autosave_without_nearby_history(self):
        cfg = template('control')
        self.assertFalse(cfg['confirmed'])
        self.assertEqual(cfg['derp'], 'inline')
        cfg.update(database=str(self.data/'portal.sqlite'), reserve_mib=200)
        for key in sources.CORE | {'policy'}:
            path = self.root/key
            path.write_bytes(b'fixture')
            cfg[key] = str(path)
        cfg['extras']['derp_server_private.key'] = str(self.red/'accounts.sqlite.key')
        for key, name in [('caddy_data','certificate'), ('caddy_config','autosave.json')]:
            path = self.root/key
            path.mkdir()
            (path/name).write_bytes(b'fixture')
            cfg[key] = str(path)
        (self.root/'Caddyfile.bak').write_bytes(b'history')
        saved = sources.control(cfg, self.parent, lambda: None)
        self.assertTrue((saved/'caddy-config/autosave.json').is_file())
        self.assertTrue((saved/'extras/derp_server_private.key').is_file())
        self.assertFalse(list(saved.rglob('*.bak')))
