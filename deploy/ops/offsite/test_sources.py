"""Offline source routing and recovery tests, with real local SQLite/WAL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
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

    def mission(self):
        folder = self.home/'backups'/self.now.strftime('%Y%m%dT%H%M%S%fZ')
        folder.mkdir(parents=True)
        (folder/'secret.key').write_text('synthetic')
        with closing(sqlite3.connect(folder/'bounty.sqlite3')) as db:
            db.executescript('CREATE TABLE users(id PRIMARY KEY); CREATE TABLE tasks(id,user REFERENCES users(id));'
                             'INSERT INTO users VALUES(1); INSERT INTO tasks VALUES(42,1);')
        spec = dict(confirmed=True, directory=str(folder.parent), reserve_mib=200)
        self.cfg.update(SOURCE_JSON=json.dumps(spec))
        return folder

    def test_mission_daily_restore_keeps_the_pair_and_ignores_release_materials(self):
        folder = self.mission()
        for name in ('mission-release-later', '.bounty-backup.tmp', 'data'):
            extra = folder.parent/name
            extra.mkdir()
            (extra/'other').write_text('must not upload')
        self.run_source('mission')
        ((sid, (host, saved)),) = self.snapshots.items()
        self.assertEqual(host, 'mission-daily')
        self.assertEqual(set(sources.inventory(saved)), {'secret.key', 'bounty.sqlite3'})
        self.assertEqual(saved.name, folder.name)
        receipt = self.state/'mission'/(folder.name+'.json')
        self.assertEqual(json.loads(receipt.read_text())['snapshot'], sid)
        args = SimpleNamespace(mode='restore', snapshot=sid, target=self.home/'restored')
        with self.assertRaises(KeyError):
            job.manual(self.cfg, args, 'identity')
        self.assertFalse(args.target.exists())
        job.manual(self.cfg, args, 'mission')
        found = args.target/folder.name
        self.assertEqual((found/'secret.key').read_text(), 'synthetic')
        with closing(sqlite3.connect(found/'bounty.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT * FROM tasks').fetchall(), [(42, 1)])
        self.assertEqual(len(list(folder.iterdir())), 2)

    def test_mission_bad_newest_never_falls_back(self):
        folder = self.mission()
        older = folder.parent/(self.now-timedelta(hours=1)).strftime('%Y%m%dT%H%M%S%fZ')
        shutil.copytree(folder, older)
        key = folder/'secret.key'
        for change in ('missing','empty','link','hardlink','sqlite','wrong db','wal','extra','directory','foreign key'):
            with self.subTest(change=change):
                shutil.rmtree(folder)
                shutil.copytree(older, folder)
                if change == 'missing':
                    key.unlink()
                elif change == 'empty':
                    key.write_bytes(b'')
                elif change == 'link':
                    key.unlink()
                    key.symlink_to(older/'secret.key')
                elif change == 'hardlink':
                    key.unlink()
                    os.link(older/'secret.key', key)
                elif change == 'sqlite':
                    (folder/'bounty.sqlite3').write_bytes(b'broken')
                elif change == 'wrong db':
                    shutil.copyfile(self.folder/'data.db', folder/'bounty.sqlite3')
                elif change == 'wal':
                    (folder/'bounty.sqlite3-wal').touch()
                elif change == 'extra':
                    (folder/'other').write_text('outside')
                elif change == 'directory':
                    (folder/'other').mkdir()
                else:
                    with closing(sqlite3.connect(folder/'bounty.sqlite3')) as db:
                        db.execute('INSERT INTO tasks VALUES(7,999)')
                        db.commit()
                with self.assertRaises(RuntimeError):
                    self.run_source('mission')
        self.repo.assert_not_called()
        self.assertIn(call('ntfy.sh', '/'+self.cfg['NTFY_TOPIC'], '任务平台备份 异地检查失败'), self.send.mock_calls)

    def test_mission_requires_approval_space_and_a_fresh_snapshot(self):
        folder = self.mission()
        line = next(s for s in Path(__file__).with_name('mission.env.example').read_text().splitlines()
                    if s.startswith('SOURCE_JSON='))
        spec = json.loads(line.partition('=')[2])
        self.assertIs(spec['confirmed'], False)
        spec['directory'] = str(folder.parent)
        with self.assertRaises(RuntimeError):
            self.run_source('mission', SOURCE_JSON=json.dumps(spec))
        with patch.object(sources.shutil, 'disk_usage', return_value=SimpleNamespace(free=200*1024**2)), self.assertRaises(RuntimeError):
            self.run_source('mission')
        for when in (self.now-timedelta(hours=27), self.now+timedelta(hours=1)):
            renamed = folder.rename(folder.parent/when.strftime('%Y%m%dT%H%M%S%fZ'))
            with self.assertRaises(RuntimeError):
                self.run_source('mission')
            renamed.rename(folder)
        with self.assertRaises(RuntimeError):
            self.run_source('mission', SOURCE_JSON=json.dumps(self.spec))
        self.repo.assert_not_called()

    def test_mission_never_competes_for_the_producer_lock(self):
        folder = self.mission()
        lock = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, lock)
        # Yesterday's success cannot satisfy today's heartbeat while the producer is busy.
        older = folder.rename(folder.parent/(self.now-timedelta(days=1)).strftime('%Y%m%dT%H%M%S%fZ'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaises(RuntimeError):
            self.run_source('mission')
        self.repo.assert_not_called()
        older.rename(folder)
        fcntl.flock(lock, fcntl.LOCK_UN)
        staged = []
        def before_file(*args):
            if not args:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lock, fcntl.LOCK_UN)
        def send(action, *args, **kwargs):
            if action == 'backup':
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                staged.append(kwargs['cwd']/args[-1])
                self.assertNotEqual(staged[-1], folder)
                self.assertEqual(staged[-1].stat().st_mode & 0o777, 0o700)
                self.assertEqual((staged[-1]/'secret.key').stat().st_mode & 0o777, 0o600)
            return self.restic(action, *args, **kwargs)
        self.repo.return_value = send
        with patch.object(job, 'guard', side_effect=before_file):
            self.run_source('mission')
        self.assertFalse(staged[0].exists())

    def test_mission_new_day_needs_new_backup_but_old_snapshots_still_restore(self):
        class Clock(datetime):
            point = datetime(2026, 2, 1, 4, 14, 59, tzinfo=timezone.utc)
            @classmethod
            def now(cls, tz=None):
                return cls.point

        self.now = Clock.point - timedelta(hours=23, minutes=58)
        folder = self.mission()
        with patch.object(sources, 'datetime', Clock):
            self.run_source('mission')
            Clock.point += timedelta(seconds=1)
            with self.assertRaises(RuntimeError):
                self.run_source('mission')
            self.assertEqual(len(self.snapshots), 1)
            Clock.point += timedelta(days=35)
            args = SimpleNamespace(mode='restore', snapshot=next(iter(self.snapshots)), target=self.home/'old')
            job.manual(self.cfg,args,'mission')
            self.assertTrue((args.target/folder.name/'bounty.sqlite3').exists())

    def test_mission_changed_file_during_readback_never_marks_success(self):
        folder = self.mission()
        def changed(action,*args,**options):
            result = self.restic(action,*args,**options)
            if action == 'ls':
                revised = folder/'replace'
                revised.write_text('new value')   # 同样长度
                revised.replace(folder/'secret.key')
            return result
        self.repo.return_value = changed
        with self.assertRaises(RuntimeError):
            self.run_source('mission')
        self.assertFalse(list(self.state.rglob('*.json')))
        self.assertEqual(len(self.snapshots), 1)

    def test_mission_publication_during_copy_or_readback_stops_only_the_sender(self):
        first = self.mission()
        for index, step in enumerate(('copy', 'readback'), 1):
            with self.subTest(step=step):
                latest = first.parent/(self.now+timedelta(seconds=index)).strftime('%Y%m%dT%H%M%S%fZ')
                def publish():
                    lock = os.open(first.parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        shutil.copytree(first, latest)
                    finally:
                        os.close(lock)
                def check(*args):
                    if step == 'copy' and not args and not latest.exists():
                        publish()
                def send(action, *args, **kwargs):
                    if step == 'readback' and action == 'ls':
                        publish()
                    return self.restic(action, *args, **kwargs)
                self.repo.return_value = send
                with patch.object(job, 'guard', side_effect=check), self.assertRaises(RuntimeError):
                    self.run_source('mission')
                self.assertTrue(latest.is_dir())
                self.assertFalse(list(self.state.rglob('*.json')))
                if step == 'copy':
                    self.repo.assert_not_called()

    def test_mission_rejects_mutation_and_incomplete_remote_copy(self):
        folder = self.mission()
        original = shutil.copyfileobj
        def changed(*args, **kwargs):
            dest = original(*args, **kwargs)
            (folder/'secret.key').write_text('modified during copy')
            return dest
        with patch.object(sources.shutil,'copyfileobj',side_effect=changed), self.assertRaises(RuntimeError):
            self.run_source('mission')
        self.repo.assert_not_called()
        def incomplete(action,*args,**kwargs):
            return b'{}' if action=='ls' else self.restic(action,*args,**kwargs)
        self.repo.return_value = incomplete
        with self.assertRaises(RuntimeError):
            self.run_source('mission')
        self.assertFalse(list(self.state.rglob('*.json')))

    def test_mission_restore_rechecks_database_and_key(self):
        self.mission()
        self.run_source('mission')
        ((sid, (_, saved)),) = self.snapshots.items()
        (saved/'secret.key').unlink()
        args = SimpleNamespace(mode='restore', snapshot=sid, target=self.home/'restore')
        with self.assertRaises(ValueError):
            job.manual(self.cfg, args, 'mission')
        (saved/'secret.key').write_text('synthetic')
        (saved/'bounty.sqlite3').write_bytes(b'corrupt')
        args.target = self.home/'retry'
        with self.assertRaises((ValueError,sqlite3.DatabaseError)):
            job.manual(self.cfg, args, 'mission')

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
