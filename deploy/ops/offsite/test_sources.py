"""Offline source routing and recovery tests, with real local SQLite/WAL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from deploy.ops.offsite import offsite as job, sources


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.parent = self.home/'sets'
        self.state = self.home/'state'
        self.state.mkdir()
        self.now = datetime.now(timezone.utc)
        self.format = '%Y-%m-%d_%H%M%S'
        self.folder = self.parent/self.now.strftime(self.format)
        self.folder.mkdir(parents=True)
        self.done = self.folder/'done.json'
        self.done.write_text('{"ok":true}')
        (self.folder/'team.key').write_text('fixture')
        with closing(sqlite3.connect(self.folder/'data.db')) as conn:
            conn.execute('CREATE TABLE example(id)')
        self.spec = dict(confirmed=True, directory=str(self.parent), lock='immutable',
                         format=self.format, offset='+0000', required=['data.db','team.key'],
                         sqlite=['data.db'], success={'file':'done.json','field':'ok','equals':True})
        self.cfg = dict(NTFY_TOPIC='x'*40, OFFSITE_HEALTHCHECKS_URL=self.ping('1'),
                        SOURCE_JSON=json.dumps(self.spec))
        self.send = self.start(patch.object(job.alerts, 'send'))
        self.start(patch.object(job, 'guard'))
        self.repo = self.start(patch.object(job, 'repository', return_value=self.restic))
        self.calls = []
        self.snapshots = {}

    def start(self, change):
        self.addCleanup(change.stop)
        return change.start()

    def ping(self, digit):
        return 'https://hc-ping.com/'+digit*8+'-0000-0000-0000-000000000000'

    def restic(self, action, *args, **options):
        self.calls.append((action, args))
        if action in ('backup', 'snapshots', 'forget'):
            label = args[args.index('--host')+1]
            self.assertEqual(label, args[args.index('--tag')+1])
        if action == 'backup':
            folder = options['cwd']/args[-1]
            sid = format(len(self.snapshots)+1, '064x')
            self.snapshots[sid] = (label, shutil.copytree(folder, self.home/sid/folder.name))
            return json.dumps(dict(message_type='summary', snapshot_id=sid)).encode()
        if action == 'ls':
            folder = self.snapshots[args[-1]][1]
            return b'\n'.join(json.dumps(dict(path='/'+folder.name+'/'+key, type='file', size=v[0])).encode()
                              for key, v in sources.inventory(folder).items())
        if action == 'snapshots':
            return json.dumps([dict(id=sid, paths=[str(folder)]) for sid,(host,folder) in
                               self.snapshots.items() if label == host]).encode()
        if action == 'restore':
            folder = self.snapshots[args[0]][1]
            shutil.copytree(folder, Path(args[-1])/folder.name)
            return b''
        if action == 'forget' and '--dry-run' in args:
            return b'[]'
        raise AssertionError(action)

    def run_source(self, name='compute', **changes):
        job.daily(dict(self.cfg, **changes), None, self.state, name)

    def test_stale_sets_and_unconfirmed_settings_never_upload(self):
        self.folder.rename(self.parent/(self.now-timedelta(hours=27)).strftime(self.format))
        with self.assertRaises(RuntimeError):
            self.run_source()
        for name in ('compute', 'control'):
            lines = Path(__file__).with_name(name+'.env.example').read_text().splitlines()
            value, = [line.partition('=')[2] for line in lines if line.startswith('SOURCE_JSON=')]
            with self.assertRaises(RuntimeError):
                self.run_source(name, SOURCE_JSON=value)
        self.repo.assert_not_called()

    def test_readback_must_match_before_success_is_recorded(self):
        def incomplete(action, *args, **opts):
            if action == 'ls':
                return b'{}'
            return self.restic(action, *args, **opts)
        self.repo.return_value = incomplete
        with self.assertRaises(RuntimeError):
            self.run_source()
        self.assertFalse(list(self.state.rglob('*.json')))

    def test_latest_only_no_fallback_and_no_incomplete(self):
        older = self.parent/(self.now-timedelta(hours=1)).strftime(self.format)
        shutil.copytree(self.folder, older)
        (self.parent/'new.incomplete').mkdir()
        self.run_source()
        self.assertEqual(self.calls[0][1][-1], self.folder.name)
        self.done.write_text('{"ok":1}')
        with self.assertRaises(RuntimeError):
            self.run_source()
        self.assertEqual(len(self.snapshots), 1)

    def test_invalid_inputs_stop_before_transfer(self):
        for spec in [dict(self.spec, confirmed=False), dict(self.spec, required=[]),
                     dict(self.spec, lock='unconfirmed'), dict(self.spec, required=['missing'])]:
            with self.assertRaises(RuntimeError):
                self.run_source(SOURCE_JSON=json.dumps(spec))
        (self.folder/'data.db').write_bytes(b'bad')
        with self.assertRaises(RuntimeError):
            self.run_source()
        self.repo.assert_not_called()

    def test_other_source_can_finish_while_first_holds_lock(self):
        entered, release = Event(), Event()
        original = job.upload

        def blocked(cfg, state, name, *payload):
            if name == 'compute':
                entered.set()
                if not release.wait(10):
                    raise TimeoutError
            original(cfg, state, name, *payload)

        with patch.object(job, 'upload', side_effect=blocked), ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.run_source)
            try:
                self.assertTrue(entered.wait(5))
                self.run_source('team-01', OFFSITE_HEALTHCHECKS_URL=self.ping('2'))
                self.assertTrue((self.state/'team-01'/(self.folder.name+'.json')).exists())
            finally:
                release.set()
            first.result()
        self.assertEqual([host for host,_ in self.snapshots.values()], ['team-01-daily','compute-daily'])
        self.assertTrue((self.state/'compute'/(self.folder.name+'.json')).exists())

    def test_failure_and_heartbeats_are_independent(self):
        with self.assertRaises(RuntimeError):
            self.run_source('control', SOURCE_JSON='{}')
        self.run_source(OFFSITE_HEALTHCHECKS_URL=self.ping('2'))
        self.assertEqual(self.send.call_args_list, [
            call('hc-ping.com', '/'+self.ping('1').split('/')[-1]+'/fail'),
            call('ntfy.sh', '/'+'x'*40, '控制面备份 异地检查失败'),
            call('hc-ping.com', '/'+self.ping('2').split('/')[-1])])

    def test_plan_and_restore_are_source_scoped(self):
        self.run_source()
        job.manual(dict(self.cfg, KEEP_WEEKLY='9'), SimpleNamespace(mode='plan'), 'compute')
        self.assertIn('9', self.calls[-1][1])
        args = SimpleNamespace(mode='restore', snapshot=next(iter(self.snapshots)), target=self.home/'restore')
        with self.assertRaises(KeyError):
            job.manual(self.cfg, args, 'team-01')
        self.assertFalse(args.target.exists())
        job.manual(self.cfg, args, 'compute')
        self.assertTrue((args.target/self.folder.name/'team.key').exists())

    def test_b03_defaults_and_per_source_settings(self):
        base = dict(self.cfg, KEEP_DAILY='10', OFFSITE_KEY='fixture')
        opts = dict(KEEP_WEEKLY='8', OFFSITE_KEY='ignored', OFFSITE_HEALTHCHECKS_URL=self.ping('2'))
        with patch.object(job, 'settings', side_effect=[base.copy(),base.copy(),opts]):
            self.assertEqual(job.source_settings('identity'), base)
            cfg = job.source_settings('control')
        self.assertEqual(cfg['OFFSITE_KEY'], 'fixture')
        self.assertEqual(job.retention(cfg)[1::2], ['7','8','6'])
        self.assertEqual(sources.profile('identity')[0], ['--host','identity-daily','--tag','identity-daily'])
        with patch.object(job, 'settings', side_effect=[base.copy(),base.copy()]), self.assertRaises(ValueError):
            job.source_settings('compute')
        with self.assertRaises(ValueError):
            job.source_settings('unsupported')

    def test_live_wal_snapshot_and_control_restore(self):
        data = self.home/'data'
        data.mkdir()
        (data/'cert').write_text('fixture')
        db = self.home/'live.db'
        spec = dict(confirmed=True, database=str(db), caddy_data=str(data), policy='database',
                    derp='inline', extras={}, reserve_mib=200)
        for key in sources.CORE:
            (self.home/key).write_text('fixture')
            spec[key] = str(self.home/key)
        with closing(sqlite3.connect(db)) as live:
            live.execute('PRAGMA journal_mode=WAL')
            live.execute('PRAGMA wal_autocheckpoint=0')
            live.execute('CREATE TABLE example(id)')
            live.execute('INSERT INTO example VALUES(7)')
            live.commit()
            self.assertGreater(Path(str(db)+'-wal').stat().st_size, 0)
            self.run_source('control', SOURCE_JSON=json.dumps(spec))
            live.execute('INSERT INTO example VALUES(9)')
            live.commit()
        target = self.home/'drill'
        job.manual(self.cfg, SimpleNamespace(mode='restore', snapshot=next(iter(self.snapshots)),
                                             target=target), 'control')
        folder, = target.iterdir()
        self.assertEqual((folder/'caddy-data/cert').read_text(), 'fixture')
        with closing(sqlite3.connect(folder/'headscale.sqlite')) as restored:
            self.assertEqual(restored.execute('SELECT * FROM example').fetchall(), [(7,)])
        (folder/'noise.key').write_bytes(b'')
        with self.assertRaises(ValueError):
            sources.validate_control(folder)
