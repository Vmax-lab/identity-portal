"""Produce a private, atomically published compute set alongside the legacy backups."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import alerts
from offsite import compute_sets as sets, sources

ROOT = Path('/opt/amax-console')
GIB = 1024**3
MIN_SET = 335_000_000


class LowSpace(RuntimeError):
    pass


def guard():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:') and int(line.split()[1]) >= 200 * 1024:
            return
    raise MemoryError


def inspect_source(data):
    _, required, databases = sets.layout(data)
    signatures, size = {}, 0
    for name in required:
        path = data/name
        info = sets.regular(path)
        size += info.st_size
        signatures[name] = (info.st_dev, info.st_ino)
        if name in databases:
            wal = Path(str(path)+'-wal')
            if wal.exists():
                size += wal.stat().st_size
        else:
            signatures[name] += (info.st_size, info.st_ctime_ns)
    return signatures, databases, max(MIN_SET, size + 4096 * (len(required)+1))


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def rotate(parent, keep, current):
    # Never visit siblings of sets/. Unrecognized and damaged sets are retained.
    count = 1
    for old in sorted(parent.iterdir(), reverse=True):
        if not sets.STAMP.fullmatch(old.name) or old.name >= current:
            continue
        try:
            sets.verify(old)
        except (OSError, ValueError, TypeError):
            continue
        count += 1
        if count > keep:
            retired = old.with_name('.retired-'+old.name)
            if retired.exists() or retired.is_symlink():
                raise ValueError
            old.rename(retired)
            shutil.rmtree(retired)


def produce(root=ROOT, keep=2):
    if type(keep) is not int or not 1 <= keep <= 14:
        raise ValueError
    data = sources.location(root/'data')
    parent = sources.location(root/'backups/sets')
    fd = os.open(parent/'backup.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before, databases, estimate = inspect_source(data)
        if shutil.disk_usage(parent).free < estimate + GIB:
            raise LowSpace
        guard()
        stamp = datetime.now(timezone.utc).strftime(sets.FORMAT)
        target = parent/stamp
        if target.exists() or target.is_symlink():
            raise ValueError
        with tempfile.TemporaryDirectory(prefix='.incomplete-', dir=parent) as temp:
            stage = Path(temp)
            for name in sorted(before):
                guard()
                out = stage/name
                out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if name in databases:
                    sources.snapshot(data/name, out, guard, full=True)
                else:
                    shutil.copyfile(data/name, out, follow_symlinks=False)
                sync(out)
            if inspect_source(data)[0] != before:
                raise ValueError
            record, _ = sets.describe(stage, stamp)
            manifest = stage/'manifest.json'
            manifest.write_text(json.dumps(record, sort_keys=True))
            sync(manifest)
            for directory in sorted((d for d in stage.rglob('*') if d.is_dir()), reverse=True):
                sync(directory)
            sync(stage)
            stage.rename(target)
            sync(parent)
        rotate(parent, keep, stamp)
        return target


def run(env, root, state, keep):
    topic = env.get('NTFY_TOPIC', '')
    if not re.fullmatch('[A-Za-z0-9_-]{32,64}', topic):
        return 1
    try:
        produce(root, keep)
        status = alerts.OK
    except LowSpace:
        status = '空间不足'
    except Exception:
        status = alerts.ERROR
    try:
        alerts.notify({'计算备份': status}, time.time(), state, topic)
    except Exception:
        return 1
    return int(status != alerts.OK)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep', type=int, choices=range(1, 15), default=2)
    args = parser.parse_args()
    sys.exit(run(os.environ, ROOT, Path(os.environ['STATE_DIRECTORY'])/'alerts.json', args.keep))
