"""Source-specific selection and validation. No credentials or live path defaults."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time

from . import compute_sets

TITLES = {'identity': '身份备份', 'control': '控制面备份', 'compute': '计算备份',
          'team': '团队站备份', 'preview': '预览站备份'}
CORE = {'headscale.config', 'noise.key', 'Caddyfile', 'build.recipe', 'modules.txt'}


def profile(name):
    if not re.fullmatch(r'identity|control|compute|(?:team|preview)-[0-9]{2}', name):
        raise ValueError
    label = name + '-daily'
    return ['--host', label, '--tag', label], TITLES[name.split('-')[0]]


def location(value):
    path = Path(value)
    if not path.is_absolute() or path == Path('/') or path.resolve(strict=True) != path:
        raise ValueError
    return path


def inventory(root):
    """Reject links and special files. Preserve metadata to detect concurrent changes."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError
    result = {}
    for path in root.rglob('*'):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError
        result[path.relative_to(root).as_posix()] = (
            info.st_size, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
    if not result:
        raise ValueError
    return result


def check_db(path, *, full=False):
    if path.stat().st_size == 0 or any(Path(str(path)+suffix).exists()
                                      for suffix in ('-wal', '-shm', '-journal')):
        raise ValueError
    # Only completed, standalone copies can be opened immutable.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
            raise ValueError
        check = 'PRAGMA integrity_check' if full else 'PRAGMA quick_check'
        if db.execute(check).fetchall() != [('ok',)]:
            raise ValueError


def snapshot(database, target, guard, *, full=False):
    end = time.monotonic() + 180

    def progress(*_):
        guard()
        if time.monotonic() > end:
            raise TimeoutError

    with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True, timeout=3)) as source, \
         closing(sqlite3.connect(target)) as copy:
        source.backup(copy, pages=256, progress=progress, sleep=0.1)
        copy.execute('PRAGMA journal_mode=DELETE')
    check_db(target, full=full)


def validate_control(folder):
    files = inventory(folder)
    record = json.loads((folder/'manifest.json').read_text())
    if record['kind'] != 'control' or record['stamp'] != folder.name:
        raise ValueError
    if record['sizes'] != {p: v[0] for p, v in files.items() if p != 'manifest.json'}:
        raise ValueError
    if not all(files[p][0] for p in CORE) or not any(
            p.startswith('caddy-data/') and v[0] for p, v in files.items()):
        raise ValueError
    check_db(folder/'headscale.sqlite')


def control(spec, root, guard):
    """All service inputs must be explicitly mapped by the operator."""
    database = location(spec['database'])
    trees = {'caddy-data': location(spec['caddy_data'])}
    if 'caddy_config' in spec:
        trees['caddy-config'] = location(spec['caddy_config'])
    inputs = {name: location(spec[name]) for name in CORE}
    for key, embedded in [('policy', 'database'), ('derp', 'inline')]:
        if spec[key] != embedded:
            inputs[key] = location(spec[key])
    for name, value in spec['extras'].items():
        if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]*', name):
            raise ValueError
        inputs['extras/'+name] = location(value)
    before = {key: inventory(path) for key, path in trees.items()}
    for prefix, tree in trees.items():
        inputs.update({prefix+'/'+name: tree/name for name in before[prefix]})
    stats = {key: path.stat() for key, path in inputs.items()}
    db_stat = database.stat()
    if not database.is_file() or any(tree in database.parents or tree == root or tree in root.parents
                                     for tree in trees.values()):
        raise ValueError
    for key, info in stats.items():
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                (info.st_ino, info.st_dev) == (db_stat.st_ino, db_stat.st_dev)):
            raise ValueError
        if not info.st_size and not key.startswith(('caddy-data/', 'caddy-config/')):
            raise ValueError
    reserve = int(spec['reserve_mib'])
    need = sum(v.st_size for v in stats.values()) + db_stat.st_size
    wal = Path(str(database)+'-wal')
    if wal.exists():
        need += wal.stat().st_size
    if reserve < 200 or shutil.disk_usage(root).free < need + reserve * 1024**2:
        raise ValueError
    folder = root/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(mode=0o700)
    snapshot(database, folder/'headscale.sqlite', guard)
    for key, path in inputs.items():
        guard()
        dest = folder/key
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(path, dest, follow_symlinks=False)
    for key, path in inputs.items():
        current, old = path.lstat(), stats[key]
        if (current.st_ino, current.st_size, current.st_ctime_ns) != (old.st_ino, old.st_size, old.st_ctime_ns):
            raise ValueError
    if any(inventory(tree) != before[prefix] for prefix, tree in trees.items()):
        raise ValueError
    sizes = {name: v[0] for name, v in inventory(folder).items()}
    (folder/'manifest.json').write_text(json.dumps(dict(kind='control', stamp=folder.name, sizes=sizes)))
    validate_control(folder)
    return folder


def parse_time(name, spec):
    if not re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,95}', name):
        raise ValueError
    offset = spec['offset']
    if type(offset) is int and offset == 0:
        offset = '+0000'
    return datetime.strptime(name+offset, spec['format']+'%z').timestamp()


def compute(folder, spec, historical=False):
    snap = parse_time(folder.name, spec)
    if snap > time.time()+60 or (not historical and time.time()-snap > 26*3600):
        raise ValueError
    files = inventory(folder)
    if 'layout' in spec:
        if spec['layout'] != 'compute-v1' or spec['success'] != {
                'file': 'manifest.json', 'field': 'status', 'equals': 'ok'}:
            raise ValueError
        for key in compute_sets.verify(folder):
            check_db(folder/key, full=historical)
        return files
    required = set(spec['required'])
    allowed = required | set(spec.get('optional', []))
    if not required or not all(files[p][0] for p in required):
        raise ValueError
    proof = spec['success']
    if proof != 'atomic-rename':
        key = proof['file']
        allowed.add(key)
        if files[key][0] > 65536:
            raise ValueError
        if 'field' in proof:
            value = json.loads((folder/key).read_text())[proof['field']]
            if type(value) is not type(proof['equals']) or value != proof['equals']:
                raise ValueError
        elif set(proof) != {'file'}:
            raise ValueError
    if not set(files).issubset(allowed) or any(
            key.endswith(('-wal', '-shm', '-journal')) for key in files):
        raise ValueError
    for key in spec['sqlite']:
        if key not in required:
            raise ValueError
        check_db(folder/key)
    return files


@contextmanager
def prepare(name, cfg, guard):
    spec = json.loads(cfg['SOURCE_JSON'])
    if spec['confirmed'] is not True:
        raise ValueError
    if name == 'control':
        with tempfile.TemporaryDirectory() as tmp:
            folder = control(spec, Path(tmp), guard)
            yield folder, inventory(folder)
        return
    parent = location(spec['directory'])
    if spec['lock'] == 'immutable':
        yield select(parent, spec)
    else:
        with location(spec['lock']).open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            yield select(parent, spec)


def select(parent, spec):
    candidates = []
    for entry in parent.iterdir():
        try:
            candidates.append((parse_time(entry.name, spec), entry))
        except ValueError:
            continue
    _, folder = max(candidates)
    return folder, compute(folder, spec)


def verify_remote(restic, sid, folder, files):
    if inventory(folder) != files:
        raise ValueError
    lines = restic('ls', '--json', '--recursive', sid, seconds=180).splitlines()
    records = (json.loads(line) for line in lines)
    found = {r['path']: r['size'] for r in records if r.get('type') == 'file'}
    if found != {'/'+folder.name+'/'+key: value[0] for key, value in files.items()}:
        raise ValueError
