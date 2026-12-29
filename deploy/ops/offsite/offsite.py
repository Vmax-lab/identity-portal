"""Encrypted transfer and isolated recovery of one source at a time."""
import argparse
from datetime import datetime
import fcntl
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time

if __package__:
    from .. import alerts
    from . import sources
else:
    # Installed with B02 and the source module in a root-owned tree, even under python -I.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import alerts
    from offsite import sources

CONFIG = Path('/etc/portal-offsite/offsite.env')
STATE = Path('/var/lib/portal-offsite')
BASE = {'PATH': '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
        'GOMAXPROCS': '1', 'GOMEMLIMIT': '112MiB', 'RCLONE_CONFIG': '/dev/null'}
STAMP = sources.DAILY_STAMP
PING = re.compile(r'https://hc-ping\.com/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})/?')
TOPIC = re.compile(r'[A-Za-z0-9_-]{32,64}')


def settings(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (info.st_uid or not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1 or info.st_size > 16384):
            raise ValueError
        values = {}
        for line in stream.read().decode().splitlines():
            if not line or line.startswith('#'):
                continue
            key, sep, value = line.partition('=')
            if not sep or key in values or not re.fullmatch('[A-Z_]+', key):
                raise ValueError
            values[key] = value
        return values


def guard(required=200):
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:') and int(line.split()[1]) >= required * 1024:
            return
    raise MemoryError


def command(argv, env, secret='', seconds=30, cwd=None):
    guard()
    deadline = time.monotonic() + seconds
    with subprocess.Popen(argv, env=env, cwd=cwd, start_new_session=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        data = (secret + '\n').encode()
        try:
            while True:
                try:
                    output, _ = proc.communicate(data, timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    data = None
                    guard()
                    if time.monotonic() >= deadline:
                        raise TimeoutError
        except BaseException:
            # Stop both restic and its stdio rclone before releasing the source lock.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
    if proc.returncode != 0:
        raise RuntimeError
    return output


def route(host):
    addr = ipaddress.IPv4Address(host)
    # Only shared address space via the operator's Tailscale interface.
    if addr.is_global or addr.is_private:
        raise ValueError
    rows = json.loads(command(['ip', '-j', '-4', 'route', 'get', str(addr)], BASE))
    if len(rows) != 1 or rows[0]['dev'] != 'tailscale0':
        raise ValueError


def obscure(value):
    masked = command(['rclone', 'obscure', '-'], BASE, value).decode().strip()
    if not masked:
        raise ValueError
    return masked


def repository(cfg):
    host, user, share = (cfg[k] for k in ('SMB_HOST', 'SMB_USER', 'SMB_SHARE'))
    password, master = cfg['SMB_PASSWORD'], cfg['OFFSITE_KEY']
    if not re.fullmatch('[a-zA-Z0-9_-]{1,64}', share) or share != user:
        raise ValueError
    if not password or password != password.strip() or password.startswith('<'):
        raise ValueError
    if not re.fullmatch('[0-9a-fA-F]{64}', master) or password.lower() == master.lower():
        raise ValueError
    # Independent keys from one random 256-bit secret. The outer layer also
    # hides the cleartext hostname/username in restic key records.
    key = hmac.digest(bytes.fromhex(master), b'portal-offsite/v1/restic', 'sha256').hex()
    outer = hmac.digest(bytes.fromhex(master), b'portal-offsite/v1/crypt', 'sha256').hex()
    route(host)
    env = dict(BASE, RCLONE_CONFIG_VAULT_TYPE='smb', RCLONE_CONFIG_VAULT_HOST=host,
               RCLONE_CONFIG_VAULT_USER=user, RCLONE_CONFIG_VAULT_PASS=obscure(password),
               RCLONE_CONFIG_SEALED_TYPE='crypt', RCLONE_CONFIG_SEALED_REMOTE='vault:' + share,
               RCLONE_CONFIG_SEALED_PASSWORD=obscure(outer),
               RCLONE_CONFIG_SEALED_FILENAME_ENCRYPTION='standard',
               RCLONE_CONFIG_SEALED_DIRECTORY_NAME_ENCRYPTION='true',
               RCLONE_CONFIG_SEALED_NO_DATA_ENCRYPTION='false',
               RESTIC_REPOSITORY='rclone:sealed:identity-v1',
               RESTIC_PASSWORD_FILE='/dev/stdin')

    def restic(*args, cwd=None, seconds=3600):
        route(host)
        return command(['restic', '--no-cache', '-o', 'rclone.connections=2',
                        '-o', 'rclone.args=serve restic --stdio --buffer-size 1M', *args],
                       env, key, seconds, cwd)
    return restic


def snapshot_id(value):
    if not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError
    return value


def latest(parent, historical=False):
    if historical:
        selected, = parent.iterdir()
    else:
        selected = max(p for p in parent.iterdir() if STAMP.fullmatch(p.name))
    if not STAMP.fullmatch(selected.name) or selected.is_symlink() or not selected.is_dir():
        raise ValueError
    # Do not follow links or feed unrelated files into a backup or a drill.
    allowed = set(alerts.REQUIRED) | {'media-worker.tar.gz'}
    for path in selected.rglob('*'):
        info = path.lstat()
        name = path.relative_to(selected).as_posix()
        if stat.S_ISDIR(info.st_mode) and name in ('private', 'identity-data'):
            continue
        if name not in allowed or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError
    now = time.time()
    if historical:
        # A valid recovery point can be older than the live 26-hour window.
        completed = json.loads((selected / 'manifest.json').read_text())['created_at']
        stamp = datetime.fromisoformat(completed.replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp.timestamp() > now + 60:
            raise ValueError
        now = stamp.timestamp()
    if alerts.backup(parent, now) != alerts.OK:
        raise ValueError
    return selected


def upload(cfg, state, name, folder, files=None, recheck=None):
    filters, _ = sources.profile(name)
    restic = repository(cfg)
    raw = restic('backup', '--json', *filters, '--group-by', 'host',
                 '--read-concurrency', '1', '--compression', 'off', folder.name, cwd=folder.parent)
    rows = [json.loads(line) for line in raw.splitlines()]
    summary, = [row for row in rows if row.get('message_type') == 'summary']
    sid = snapshot_id(summary['snapshot_id'])
    if files is None:
        manifest = folder / 'manifest.json'
        if restic('dump', sid, '/' + folder.name + '/manifest.json', seconds=180) != manifest.read_bytes():
            raise ValueError
        field = 'verified_manifest_at'
    else:
        sources.verify_remote(restic, sid, folder, files)
        if recheck:
            recheck()
        field = 'verified_inventory_at'
    alerts.save(state / (folder.name + '.json'),
                {'stamp': folder.name, 'snapshot': sid, field: int(time.time())})


def push(cfg, parent, state, name='identity'):
    sources.profile(name)
    if name != 'identity':
        state = state/name
        state.mkdir(mode=0o700, exist_ok=True)
    with (state / 'push.lock').open('a') as running:
        fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
        guard(520)
        if name == 'identity':
            with (parent / 'backup.lock').open('rb') as source:
                fcntl.flock(source, fcntl.LOCK_SH | fcntl.LOCK_NB)
                upload(cfg, state, name, latest(parent))
        else:
            with sources.prepare(name, cfg, guard) as prepared:
                upload(cfg, state, name, *prepared)


def daily(cfg, parent, state, name='identity'):
    _, title = sources.profile(name)
    ping = PING.fullmatch(cfg.get('OFFSITE_HEALTHCHECKS_URL', ''))
    topic = cfg.get('NTFY_TOPIC', '')
    success = False
    try:
        if ping and TOPIC.fullmatch(topic):
            push(cfg, parent, state, name)
            success = True
    except Exception:
        pass
    try:
        if ping:
            alerts.send('hc-ping.com', '/' + ping[1] + ('' if success else '/fail'))
    except Exception:
        success = False
    if not success:
        if TOPIC.fullmatch(topic):
            try:
                alerts.send('ntfy.sh', '/' + topic, title + ' 异地检查失败')
            except Exception:
                pass
        raise RuntimeError


def retention(cfg):
    args = []
    for unit, default in [('daily', 7), ('weekly', 4), ('monthly', 6)]:
        count = int(cfg.get('KEEP_' + unit.upper(), default))
        if not 1 <= count <= 365:
            raise ValueError
        args.extend(['--keep-' + unit, str(count)])
    return args


def manual(cfg, args, name='identity'):
    filters, _ = sources.profile(name)
    if name != 'identity' and args.mode in ('init', 'check'):
        raise ValueError
    guard(520)
    restic = repository(cfg)
    if args.mode == 'init':
        restic('init', '--repository-version', '2')
    elif args.mode == 'plan':
        output = restic('forget', '--dry-run', '--json', *filters,
                        '--group-by', 'host', *retention(cfg))
        for group in json.loads(output.strip() or b'[]') or []:
            for label in ('keep', 'remove'):
                for item in group[label] or []:
                    print('preview', label, snapshot_id(item['id']))
    elif args.mode in ('list', 'restore'):
        selected = {}
        for snap in json.loads(restic('snapshots', '--json', *filters)) or []:
            path, = snap['paths']
            stamp = Path(path).name
            if name in ('identity', 'control', 'mission'):
                if not STAMP.fullmatch(stamp):
                    raise ValueError
            else:
                sources.parse_time(stamp, json.loads(cfg['SOURCE_JSON']))
            selected[snapshot_id(snap['id'])] = stamp
        if args.mode == 'list':
            for sid, stamp in selected.items():
                print(stamp, sid)
            return
        sid = snapshot_id(args.snapshot)
        expected = selected[sid]
        target = args.target
        if not target.is_absolute() or target.resolve() != target:
            raise ValueError
        target.mkdir(mode=0o700)
        restic('restore', sid, '--verify', '--target', str(target), seconds=7200)
        folder, = target.iterdir()
        if folder.name != expected:
            raise ValueError
        if name == 'identity':
            latest(target, historical=True)
        elif name == 'control':
            sources.validate_control(folder)
        elif name == 'mission':
            sources.mission_files(folder, historical=True)
        else:
            sources.compute(folder, json.loads(cfg['SOURCE_JSON']), historical=True)
    elif args.mode == 'check':
        restic('check', '--read-data', seconds=21600)


def source_settings(name):
    sources.profile(name)
    cfg = settings(CONFIG)
    if name == 'identity':
        return cfg
    options = settings(CONFIG.with_name(name+'.env'))
    keys = ('SOURCE_JSON', 'OFFSITE_HEALTHCHECKS_URL', 'KEEP_DAILY', 'KEEP_WEEKLY', 'KEEP_MONTHLY')
    identity_ping = cfg.get('OFFSITE_HEALTHCHECKS_URL', '').rstrip('/')
    for key in keys:
        cfg.pop(key, None)
        if key in options:
            cfg[key] = options[key]
    if identity_ping and cfg.get('OFFSITE_HEALTHCHECKS_URL', '').rstrip('/') == identity_ping:
        raise ValueError
    return cfg


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument('--source', default='identity')
    modes = cli.add_subparsers(dest='mode', required=True)
    for mode in ('push', 'init', 'list', 'plan', 'check'):
        modes.add_parser(mode)
    restore = modes.add_parser('restore')
    restore.add_argument('snapshot')
    restore.add_argument('target', type=Path)
    args = cli.parse_args()
    try:
        cfg = source_settings(args.source)
        if args.mode == 'push':
            daily(cfg, alerts.BACKUPS, STATE, args.source)
        else:
            manual(cfg, args, args.source)
    except Exception:
        print('Offsite operation failed', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
