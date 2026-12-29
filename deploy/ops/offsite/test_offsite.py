"""Synthetic backup sets, three fake executables, and no external connections."""
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from deploy.ops.offsite import offsite as job


FAKE = r"""
import hmac, json, os, pathlib, subprocess, sys, time
root = pathlib.Path(__file__).parent
mode = (root/'mode').read_text()
tool = pathlib.Path(__file__).name
args = sys.argv[1:]
env = os.environ
inner = hmac.new(bytes(range(32)), b'portal-offsite/v1/restic', 'sha256').hexdigest()
outer = hmac.new(bytes(range(32)), b'portal-offsite/v1/crypt', 'sha256').hexdigest()
assert not {'OFFSITE_KEY','SMB_PASSWORD','NTFY_TOPIC','RESTIC_PASSWORD','OFFSITE_HEALTHCHECKS_URL'} & env.keys()
assert all('synthetic-' not in a and inner not in a and outer not in a for a in args)
with (root/'calls').open('a') as log:
    print(tool, *args, file=log)
if tool == 'ip':
    assert args[:4] == ['-j','-4','route','get']
    print(json.dumps([{'dev':'wrong' if mode == 'route' else 'tailscale0'}]))
elif tool == 'rclone':
    if args == ['obscure','-']:
        value = sys.stdin.read().strip()
        assert value in ('synthetic-smb', outer)
        print('masked' if value == 'synthetic-smb' else 'sealed')
    else:
        assert args[:3] == ['serve','restic','--stdio']
        assert args[-1] == 'sealed:identity-v1'
        assert env['RCLONE_CONFIG_SEALED_TYPE'] == 'crypt'
        assert env['RCLONE_CONFIG_SEALED_REMOTE'] == 'vault:example'
        assert env['RCLONE_CONFIG_SEALED_PASSWORD'] == 'sealed'
        assert env['RCLONE_CONFIG_SEALED_FILENAME_ENCRYPTION'] == 'standard'
        assert env['RCLONE_CONFIG_SEALED_DIRECTORY_NAME_ENCRYPTION'] == 'true'
        assert env['RCLONE_CONFIG_SEALED_NO_DATA_ENCRYPTION'] == 'false'
        assert env['RCLONE_CONFIG_VAULT_TYPE'] == 'smb'
        assert env['RCLONE_CONFIG_VAULT_PASS'] == 'masked'
        assert env['RCLONE_CONFIG_VAULT_USER'] == 'example'
        assert env['RCLONE_CONFIG_VAULT_HOST'] == 'example.invalid'
        if mode in ('quota', 'offline', 'readonly', 'bad-smb'):
            print('private-path', mode, file=sys.stderr)
            sys.exit({'quota': 3, 'offline': 5, 'readonly': 7, 'bad-smb': 1}[mode])
else:
    assert tool == 'restic' and '--no-cache' in args
    assert env['RESTIC_PASSWORD_FILE'] == '/dev/stdin'
    assert sys.stdin.read().strip() == inner
    if mode == 'bad-key':
        print('private-path', file=sys.stderr)
        sys.exit(12)
    serve = next(s.split('=',1)[1] for s in args if s.startswith('rclone.args='))
    subprocess.run(['rclone', *serve.split(), env['RESTIC_REPOSITORY'].split(':',1)[1]], check=True)
    stamp = (root/'stamp').read_text()
    sid = 'a'*64
    if 'backup' in args and mode == 'pressure':
        time.sleep(10)
    if 'backup' in args:
        assert args[-1] == stamp and pathlib.Path.cwd() == root/'daily'
        assert '--json' in args and args[args.index('--group-by')+1] == 'host'
        assert args[args.index('--tag')+1] == 'identity-daily'
        print(json.dumps(dict(message_type='summary', snapshot_id=sid)))
        if mode == 'partial':
            sys.exit(3)
    elif 'dump' in args:
        assert args[-2:] == [sid, '/'+stamp+'/manifest.json']
        print('damaged' if mode == 'mismatch' else (root/'daily'/stamp/'manifest.json').read_text(), end='')
    elif 'restore' in args:
        import shutil
        assert args[args.index('restore')+1] == sid and '--verify' in args
        shutil.copytree(root/'daily'/stamp, pathlib.Path(args[-1])/stamp)
    elif 'forget' in args:
        assert '--dry-run' in args and '--prune' not in args
        assert args[args.index('--group-by')+1] == 'host'
        assert args[-6:] == ['--keep-daily','7','--keep-weekly','4','--keep-monthly','6']
        print(json.dumps([dict(keep=[dict(id=sid)], remove=None)]))
    elif 'snapshots' in args:
        print(json.dumps([dict(paths=['/daily/'+stamp],id=sid)]))
    else:
        assert 'check' in args or 'init' in args
"""


class Transfers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stamp = '20260301T010000123456Z'
        self.source = self.root/'daily'
        self.latest = self.source/self.stamp
        self.state = self.root/'state'
        self.state.mkdir()
        for name in job.alerts.REQUIRED:
            path = self.latest/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('{}')
        self.manifest = self.latest/'manifest.json'
        self.finish(dt.datetime.now(dt.timezone.utc))
        (self.source/'backup.lock').touch()
        (self.source/'20260201T010000123456Z').mkdir()
        (self.source/'20260401T010000123456Z.incomplete').mkdir()
        (self.root/'stamp').write_text(self.stamp)
        self.mode = self.root/'mode'
        self.mode.write_text('ok')
        self.trace = self.root/'calls'
        for tool in ('ip', 'restic', 'rclone'):
            path = self.root/tool
            path.write_text('#!' + sys.executable + ' -IB\n' + FAKE)
            path.chmod(0o700)
        self.hook = '/' + '00000000-0000-0000-0000-000000000000'
        self.cfg = dict(SMB_USER='example', SMB_SHARE='example', SMB_HOST='example.invalid',
                        SMB_PASSWORD='synthetic-smb', OFFSITE_KEY=bytes(range(32)).hex(),
                        OFFSITE_HEALTHCHECKS_URL='https://hc-ping.com'+self.hook, NTFY_TOPIC='x'*40)
        self.start(patch.dict(job.BASE, PATH=str(self.root)))
        addr = self.start(patch.object(job.ipaddress, 'IPv4Address'))
        addr.return_value.is_global = addr.return_value.is_private = False
        self.mem = self.start(patch.object(job, 'guard'))
        self.send = self.start(patch.object(job.alerts, 'send'))

    def start(self, change):
        self.addCleanup(change.stop)
        return change.start()

    def finish(self, when):
        self.manifest.write_text(json.dumps(dict(kind='native-directory-and-portal', created_at=when.isoformat())))

    def attempt(self):
        job.daily(self.cfg, self.source, self.state)

    def rejected(self):
        self.send.reset_mock()
        with self.assertRaises(RuntimeError):
            self.attempt()
        self.assertEqual(self.send.call_args_list, [
            call('hc-ping.com', self.hook+'/fail'), call('ntfy.sh', '/'+'x'*40, '身份备份 异地检查失败')])
        self.assertFalse(list(self.state.glob('*.json')))

    def test_push_latest_and_read_back_manifest(self):
        original = {p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        self.attempt()
        self.send.assert_called_once_with('hc-ping.com', self.hook)
        saved = json.loads((self.state/(self.stamp+'.json')).read_text())
        self.assertEqual(saved['snapshot'], 'a'*64)
        self.assertEqual(saved['stamp'], self.stamp)
        self.mem.assert_any_call(520)
        trace = self.trace.read_text()
        self.assertIn('rclone serve restic --stdio', trace)
        self.assertNotRegex(trace, r'init|forget|prune|incomplete|20260201|synthetic-')
        self.assertEqual(original, {p: p.read_bytes() for p in self.source.rglob('*') if p.is_file()})

    def test_bad_repository_password(self):
        self.mode.write_text('bad-key')
        self.rejected()

    def test_placeholder_or_reused_key_never_connects(self):
        self.cfg['OFFSITE_KEY'] = '<replace>'
        self.rejected()
        self.cfg['OFFSITE_KEY'] = self.cfg['SMB_PASSWORD'] = bytes(range(32)).hex()
        self.rejected()
        self.assertFalse(self.trace.exists())

    def test_bad_smb_password(self):
        self.mode.write_text('bad-smb')
        self.rejected()

    def test_quota_exhausted(self):
        self.mode.write_text('quota')
        self.rejected()

    def test_network_down(self):
        self.mode.write_text('offline')
        self.rejected()

    def test_read_only_share(self):
        self.mode.write_text('readonly')
        self.rejected()

    def test_incomplete_upload_and_mismatched_manifest(self):
        for mode in ('partial', 'mismatch'):
            self.mode.write_text(mode)
            self.rejected()

    def test_second_process_and_source_rotation_excluded(self):
        hold = ("import sys,fcntl; f=open(sys.argv[1],'a'); fcntl.flock(f,fcntl.LOCK_EX); "
                "print('locked',flush=True); sys.stdin.read()")
        for lock in (self.state/'push.lock', self.source/'backup.lock'):
            with subprocess.Popen([sys.executable, '-IB', '-c', hold, lock],
                                  stdout=subprocess.PIPE, stdin=subprocess.PIPE) as proc:
                try:
                    self.assertEqual(proc.stdout.readline(), b'locked\n')
                    self.rejected()
                finally:
                    proc.communicate(timeout=10)
        self.assertFalse(self.trace.exists())

    def test_source_guards_and_media_requirement(self):
        self.finish(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=27))
        self.rejected()
        self.finish(dt.datetime.now(dt.timezone.utc))
        (self.latest/'private/portal.json').write_text('{"media_backup":true}')
        self.rejected()
        (self.latest/'media-worker.tar.gz').write_bytes(b'archive')
        (self.latest/'link').symlink_to(self.root)
        self.rejected()
        self.assertFalse(self.trace.exists())
        (self.latest/'link').unlink()
        self.attempt()

    def test_no_non_tailnet_fallback_or_low_memory_start(self):
        self.mem.side_effect = MemoryError
        self.rejected()
        self.assertFalse(self.trace.exists())
        self.mem.side_effect = None
        self.mode.write_text('route')
        self.rejected()
        self.assertNotIn('rclone', self.trace.read_text())

    def test_memory_pressure_during_transfer_kills_job_before_readback(self):
        self.mode.write_text('pressure')
        def check(required=200):
            if self.trace.exists() and ' backup ' in self.trace.read_text():
                raise MemoryError
        self.mem.side_effect = check
        self.rejected()
        self.assertIn(' backup ', self.trace.read_text())
        self.assertNotIn(' dump ', self.trace.read_text())

    def test_notifications_redact_failure_and_failed_ping_is_failure(self):
        self.send.side_effect = [OSError('private-path'), None]
        with self.assertRaises(RuntimeError):
            self.attempt()
        self.assertEqual(self.send.call_args_list[-1], call('ntfy.sh', '/'+'x'*40, '身份备份 异地检查失败'))
        self.assertNotIn('private-path', str(self.send.call_args_list))

    def test_historical_restore_to_new_target_only(self):
        self.finish(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=60))
        args = SimpleNamespace(mode='restore', snapshot='a'*64, target=self.root/'restored')
        job.manual(self.cfg, args)
        self.assertEqual((args.target/self.stamp/'manifest.json').read_bytes(), self.manifest.read_bytes())
        with self.assertRaises(FileExistsError):
            job.manual(self.cfg, args)

    def test_list_and_plan_are_scoped_and_do_not_delete(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            for mode in ('list','plan'):
                job.manual(self.cfg, SimpleNamespace(mode=mode))
        self.assertIn(self.stamp, output.getvalue())
        self.assertIn('preview keep', output.getvalue())
        self.assertIn('9', job.retention({'KEEP_DAILY': '9'}))
        with self.assertRaises(ValueError):
            job.retention({'KEEP_MONTHLY': '0'})

    def test_config_file_permissions_and_literal_values(self):
        path = self.root/'example.env'
        path.write_text('FOO=a b=$x#1\n')
        path.chmod(0o600)
        real = os.fstat
        def info(fd):
            return SimpleNamespace(**{k:getattr(real(fd), k) for k in ('st_nlink','st_mode','st_size')}, st_uid=0)
        with patch.object(os, 'fstat', side_effect=info):
            self.assertEqual(job.settings(path), {'FOO':'a b=$x#1'})
            path.chmod(0o640)
            with self.assertRaises(ValueError):
                job.settings(path)
        with patch.object(os, 'fstat', return_value=SimpleNamespace(st_uid=1)):
            with self.assertRaises(ValueError):
                job.settings(path)

    def test_unknown_source_files_are_not_copied(self):
        (self.latest/'extra').write_text('unexpected')
        self.rejected()
        self.assertFalse(self.trace.exists())


class Thresholds(unittest.TestCase):
    def test_memory_floor_in_kib(self):
        for mib in (199, 200, 519, 520):
            with patch.object(Path, 'read_text', return_value=f'MemAvailable: {mib*1024} kB'):
                for minimum in (200, 520):
                    if mib < minimum:
                        with self.assertRaises(MemoryError):
                            job.guard(minimum)
                    else:
                        job.guard(minimum)
