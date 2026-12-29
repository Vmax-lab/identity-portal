"""Compute set v1. Shared by the producer, off-site selection and recovery."""
from datetime import datetime
import hashlib
import json
import re
import stat

FORMAT = '%Y%m%dT%H%M%S%fZ'
STAMP = re.compile('[0-9]{8}T[0-9]{12}Z')
TEAM = re.compile('[A-Za-z0-9_-]{1,64}')
MAIN = {'portal.sqlite', 'portal.sqlite.invite-key', 'teams.json', 'portal-rollout/active'}
MEMBER = {'portal.sqlite', 'portal.sqlite.invite-key', 'bootstrap.json',
          'accounts.sqlite', 'accounts.sqlite.key'}


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
        raise ValueError
    return info


def layout(root):
    """Union of declared and on-disk teams. Missing dependencies abort the whole set."""
    if root.is_symlink() or (root/'teams').is_symlink() or (root/'portal-rollout').is_symlink():
        raise ValueError
    regular(root/'teams.json')
    rows = json.loads((root/'teams.json').read_text())
    if not isinstance(rows, list):
        raise ValueError
    ids = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                or not TEAM.fullmatch(row['id']) or row['id'] in ids):
            raise ValueError
        ids.add(row['id'])
    teams = root/'teams'
    if teams.exists():
        for directory in teams.iterdir():
            if directory.is_symlink() or not directory.is_dir() or not TEAM.fullmatch(directory.name):
                raise ValueError
            ids.add(directory.name)
    required = MAIN.copy()
    for name in ids:
        directory = teams/name
        if not directory.is_dir():
            raise ValueError
        names = MEMBER | {p.name for p in directory.iterdir() if p.name.endswith('.key')}
        required.update('teams/'+name+'/'+f for f in names)
    for name in required:
        info = regular(root/name)
        if name.endswith('/bootstrap.json') and not isinstance(json.loads((root/name).read_text()), dict):
            raise ValueError
        if name.endswith('.invite-key') and info.st_size != 32:
            raise ValueError
    return sorted(ids), required, {f for f in required if f.endswith('.sqlite')}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return {'size': path.stat().st_size, 'sha256': h.hexdigest()}


def describe(folder, stamp):
    if not STAMP.fullmatch(stamp):
        raise ValueError
    datetime.strptime(stamp, FORMAT)
    teams, required, databases = layout(folder)
    dirs = {'teams', 'portal-rollout'} | {'teams/'+name for name in teams}
    allowed = required | {'manifest.json'}
    for path in folder.rglob('*'):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink() or name not in (dirs if path.is_dir() else allowed):
            raise ValueError
    files = {f: digest(folder/f) for f in sorted(required)}
    return dict(kind='compute-v1', stamp=stamp, status='ok', teams=teams, files=files), databases


def verify(folder):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError
    regular(folder/'manifest.json')
    actual = json.loads((folder/'manifest.json').read_text())
    if not isinstance(actual, dict) or actual.get('kind') != 'compute-v1' or actual.get('status') != 'ok':
        raise ValueError
    expected, databases = describe(folder, folder.name)
    if actual != expected:
        raise ValueError
    return databases
