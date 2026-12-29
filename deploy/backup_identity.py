"""Same-host daily backup of the independent identity database and private wiring.

The business applications retain their existing backups. Account projections can
be regenerated; the native directory, its encryption key, and portal workflow
records must be restored together. This is not an off-host disaster backup.
"""
from contextlib import closing
from datetime import datetime, timezone
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import sqlite3
import subprocess


def backup(root):
    os.umask(0o077)
    root = Path(root)
    parent = root/'daily-backups'
    parent.mkdir(mode=0o700, exist_ok=True)
    with (parent/'backup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        target = parent/(stamp+'.incomplete')
        target.mkdir(mode=0o700)
        with (target/'authentik.dump').open('wb') as output:
            subprocess.run(['docker', 'exec', 'portal-identity-database-1',
                            'pg_dump', '-U', 'authentik', '-d', 'authentik', '-Fc'],
                           stdout=output, check=True)
        for relative in ('private/service.env', 'private/portal.json',
                         'private/amax-identity.json', 'private/mission-identity.json',
                         'identity-data/bootstrap.json', 'identity-data/ldap-amax.env',
                         'identity-data/ldap-media.env',
                         'identity-data/gunicorn-upstream.py', 'active-release'):
            destination = target/relative
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(root/relative, destination)
        with closing(sqlite3.connect('file:'+str(root/'portal-data/portal.sqlite')+'?mode=ro', uri=True)) as source, \
             closing(sqlite3.connect(target/'portal.sqlite')) as destination:
            source.backup(destination)
        media = json.loads((root/'private/portal.json').read_text()).get('media_backup')
        if media:
            command = 'tar -cz -C '+shlex.quote(media['directory'])+' '+ ' '.join(
                shlex.quote(name) for name in ('worker-private/config.json', 'worker-data/state.json',
                                               'ldap-media.env', 'compose.yaml'))
            with (target/'media-worker.tar.gz').open('wb') as output:
                subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                                '--', media['host'], command], stdout=output, check=True, timeout=90)
        (target/'manifest.json').write_text(json.dumps({
            'created_at': datetime.now(timezone.utc).isoformat(),
            'source': str(root), 'kind': 'native-directory-and-portal'}))
        target.rename(parent/stamp)
        completed = sorted(p for p in parent.iterdir() if p.is_dir() and re.fullmatch(r'\d{8}T\d{12}Z', p.name) and (p/'manifest.json').is_file())
        for old in completed[:-10]:
            shutil.rmtree(old)
        print('Identity backup completed: '+stamp)
        return parent/stamp


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default='/opt/j4rv1s-identity')
    backup(parser.parse_args().root)
