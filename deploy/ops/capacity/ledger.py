"""B06 local read-only capacity inventory. No apply mode. Python 3.9+, Linux."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

SHA = r'[a-f0-9]{40}'
PORTAL = re.compile(r'portal-(' + SHA + r'|[a-f0-9]{7})(?:-local-([0-9]{8}))?')
RUN = re.compile('(' + SHA + r')-([1-9][0-9]{18})')
DAY = re.compile(r'[0-9]{8}T[0-9]{12}Z')
PAIR = re.compile(r'portal-([0-9]{8}T[0-9]{6}Z)\.sqlite')
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError)
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
LIMIT = 65536


@contextmanager
def opened(path):
    """No symlink traversal, including intermediate components and metadata reads."""
    fd = os.open('/', FLAGS | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if part in ('..', '70_Private'):
                raise ValueError
            nxt = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def read(path):
    with opened(path.parent) as folder:
        fd = os.open(path.name, FLAGS, dir_fd=folder)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
                raise ValueError
            data = os.read(fd, LIMIT + 1)
            if len(data) != info.st_size:
                raise ValueError
            return data.decode().removesuffix('\n')
        finally:
            os.close(fd)


@dataclass
class Item:
    kind: str = 'skip'
    allocated: int = 0
    apparent: int = 0
    mtime: int = 0
    skipped: int = 1

    def usable(self, kind='dir'):
        return not self.skipped and self.kind == kind and self.apparent > 0


def inventory(path, mounts, items, depth, parent):
    """Only cache the top levels. Do not descend into other mounts or links."""
    try:
        if path in mounts or path.name == '70_Private':
            return Item()
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        directory = stat.S_ISDIR(info.st_mode)
        if not (directory or stat.S_ISREG(info.st_mode)):
            return Item()
        if not directory and info.st_nlink != 1:
            return Item(apparent=info.st_size)  # shared blocks have no single owner
        row = Item('dir' if directory else 'file', info.st_blocks * 512,
                   info.st_size, info.st_mtime_ns, 0)
        if directory:
            fd = os.open(path.name, FLAGS | os.O_DIRECTORY, dir_fd=parent)
            try:
                for name in os.listdir(fd):
                    child = path / name
                    entry = inventory(child, mounts, items, depth - 1, fd)
                    if depth > 0:
                        items[child] = entry
                    row.allocated += entry.allocated
                    row.apparent += entry.apparent
                    row.skipped += entry.skipped
            finally:
                os.close(fd)
        return row
    except OSError:
        return Item()


def collect(root, mounts):
    opt = root / 'opt'
    starts = {'identity': ('opt/j4rv1s-identity', 4), 'compute': ('opt/amax-console', 3),
              'release': ('opt/stargate-release', 3), 'legacy': ('opt/stargate-releases', 1),
              'logs': ('var/log', 1), 'runtime_journal': ('run/log/journal', 1),
              'containerd': ('var/lib/containerd', 1), 'home': ('root', 1)}
    items, paths = {}, {}
    with opened(opt) as fd:
        for name in os.listdir(fd):
            if re.fullmatch(r'stargate-(result[0-9]+|host-policy-fix|maintenance-reset)-[0-9]{8}|headscale-backup-.*', name):
                starts['extra_' + str(len(starts))] = ('opt/' + name, 0)
    for label, (relative, depth) in starts.items():
        path = paths[label] = root / relative
        try:
            with opened(path.parent) as parent:
                items[path] = inventory(path, mounts, items, depth, parent)
        except OSError:
            items[path] = Item()
    return items, paths


def run(*args):
    return subprocess.run(args, check=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}).stdout


def docker(*args):
    return run('docker', '--host', 'unix:///var/run/docker.sock', *args)


def inspect(kind, fields):
    ids = sorted(set(docker(kind, 'ls', '--all', '--quiet', '--no-trunc').split()))
    if not ids:
        raise ValueError

    def render(field):
        if field.startswith('@'):
            return '{{with .Config.Labels}}{{json (index . "' + field[1:] + '")}}{{else}}null{{end}}'
        return '{{json .' + field + '}}'

    fmt = '[' + ','.join(map(render, fields)) + ']'
    lines = docker(kind, 'inspect', '--format', fmt, *ids).splitlines()
    if len(lines) != len(ids):
        raise ValueError
    return [json.loads(line) for line in lines]


def docker_usage():
    result = {}
    for line in docker('system', 'df', '--format', '{{json .}}').splitlines():
        row = json.loads(line)
        if row['Type'] in ('Images', 'Containers', 'Local Volumes', 'Build Cache'):
            fields = {'count': int(row['TotalCount'])}
            for key in ('Size', 'Reclaimable'):
                size = row[key].split()[0]
                if re.fullmatch(r'[0-9.]+(?:[kKMGTPE]i?)?B', size):
                    fields[key] = size
            result[row['Type']] = fields
    status = docker('info', '--format', '{{json .DriverStatus}}')
    result['snapshotter_detected'] = 'io.containerd.snapshotter.v1' in status
    return result


def timestamp(value, fmt=None):
    if fmt:
        stamp = datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
    else:
        value = re.sub(r'\.([0-9]+)', lambda m: '.' + m[1][:6].ljust(6, '0'), value)
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not stamp.tzinfo or stamp > datetime.now(timezone.utc):
        raise ValueError
    return stamp


def portal_revision(name):
    match = PORTAL.fullmatch(name)
    if match and match[2]:
        if len(match[1]) != 7:
            return None
        try:
            timestamp(match[2], '%Y%m%d')
        except ValueError:
            return None
    return match[1] if match else None


class Ledger:
    def __init__(self, root, mounts):
        self.items, self.paths = collect(root, mounts)
        self.identity = self.paths['identity']
        self.releases = self.identity / 'releases'
        self.daily = self.identity / 'daily-backups'
        self.sg = self.paths['release']
        self.runs = self.sg / 'runs'
        self.compute = self.paths['compute'] / 'backups'
        self.totals, self.holds = {}, []
        self.candidates = {}
        self.pins, self.used, self.live, self.tags = set(), set(), {}, {}

    def children(self, path):
        return [p for p in self.items if p.parent == path]

    def group(self, key, paths):
        rows = [self.items[p] for p in paths if p in self.items]
        self.totals[key] = dict(count=len(rows), allocated=sum(x.allocated for x in rows),
                                apparent=sum(x.apparent for x in rows), skipped=sum(x.skipped for x in rows))

    def count(self):
        for key, path in self.paths.items():
            if not key.startswith('extra_'):
                self.group(key, [path])
        extra = [v for k, v in self.paths.items() if k.startswith('extra_')]
        self.group('one_off', [v for v in extra if v.name.startswith('stargate-')])
        self.group('headscale_history', [v for v in extra if v.name.startswith('headscale-')])
        for key, path in [('portal_releases', self.releases), ('daily', self.daily),
                          ('runs', self.runs), ('legacy_entries', self.paths['legacy']),
                          ('compute_backups', self.compute)]:
            self.group(key, self.children(path))
        self.group('daily_dated', [p for p in self.children(self.daily) if DAY.fullmatch(p.name)])
        self.group('team_runs', [p for p in self.children(self.runs) if p.name.startswith('team-')])
        self.group('journal', [self.paths['logs'] / 'journal'])
        self.group('sets', self.children(self.compute / 'sets'))
        self.group('old_sqlite', [p for p in self.children(self.compute) if PAIR.fullmatch(p.name)])
        self.group('review_archive', [p for p in self.children(self.compute)
                                     if p.name != 'sets' and self.items[p].kind == 'dir'])

    def references(self):
        self.images = inspect('image', ['Id', 'RepoTags', 'Size', 'Created'])
        for ident, tags, size, created in self.images:
            for tag in tags or []:
                self.tags[tag] = (ident, created)
        containers = inspect('container', ['Name', 'State.Running', 'Image', 'Config.Image',
                                          'Mounts', '@com.docker.compose.project.working_dir',
                                          '@com.docker.compose.project.config_files',
                                          '@org.opencontainers.image.revision'])
        for name, running, ident, tag, mounts, work, files, rev in containers:
            self.used.update((ident, tag, rev))
            if running:
                self.live[name.lstrip('/')] = (ident, tag)
            refs = [m['Source'] for m in mounts if m['Type'] == 'bind']
            refs.extend(filter(None, [work, *(files or '').split(',')]))
            for ref in refs:
                if not Path(ref).is_absolute() or '..' in Path(ref).parts:
                    raise ValueError
                self.pins.add(Path(ref))
        for ident, tags, _, _ in self.images:
            if ident in self.used or set(tags or []) & self.used:
                self.used.update(tags or [])
                self.used.add(ident)
        base = [size for _, tags, size, _ in self.images if any(
            t.startswith(('node:', 'python:')) for t in tags or [])]
        self.totals['base_images'] = dict(count=len(base), virtual=sum(base))

    def pinned(self, path):
        return any(path == pin or pin in path.parents or path in pin.parents for pin in self.pins)

    def file_candidate(self, path, base):
        return dict(name=str(path.relative_to(base)), allocated=self.items[path].allocated)

    def old_images(self, prefix, keep, now, previous):
        active, rollback = self.tags[now], self.tags[previous]
        if active[0] == rollback[0]:
            raise ValueError
        before = min(timestamp(active[1]), timestamp(rollback[1]))
        output = []
        for ident, tags, size, created in self.images:
            if not tags or len(tags) != 1 or ident in self.used | {active[0], rollback[0]}:
                continue
            tag, = tags
            if (re.fullmatch(prefix + SHA, tag) and tag not in self.used
                    and not any(tag[len(prefix):].startswith(rev) for rev in keep)
                    and timestamp(created) < before):
                output.append(dict(name=tag, virtual=size))
        return output

    def portal(self):
        folders = self.children(self.releases)

        def pointer(path):
            raw = read(path)
            target = Path(raw)
            if target.parent != self.releases or str(target) != raw or not portal_revision(target.name):
                raise ValueError
            self.pins.add(target)
            return target

        active = pointer(self.identity / 'active-release')
        old = pointer(active / 'rollback-release')
        rev, back = read(active / 'revision'), read(active / 'rollback-image')
        if (not re.fullmatch(SHA, rev) or active.name != 'portal-' + rev or old == active
                or not re.fullmatch('portal:' + SHA, back) or not back[7:].startswith(portal_revision(old.name))
                or any(self.items[p].kind != 'dir' for p in (active, old))):
            raise ValueError
        current = 'portal:' + rev
        for service in ('portal', 'publisher'):
            if self.live['portal-identity-' + service + '-1'] != (self.tags[current][0], current):
                raise ValueError
        unit = run('systemctl', 'show', '--no-pager', '--value', '--property=ExecStart',
                   'team-accounts-backup.service')
        if not unit.strip():
            raise ValueError
        for p in self.children(self.daily):
            if p / 'active-release' in self.items:
                pointer(p / 'active-release')
        for p in folders:
            if str(p) in unit:
                self.pins.add(p)
            if p / 'rollback-release' in self.items:
                pointer(p / 'rollback-release')
            if p / 'rollback-image' in self.items:
                tag = read(p / 'rollback-image')
                if not re.fullmatch(r'portal:(?:[a-f0-9]{7}|' + SHA + ')', tag):
                    raise ValueError
                self.used.add(tag)
        keep = {x[7:] for x in self.used if x and re.fullmatch(r'portal:[0-9a-f]{7,40}', x)}
        keep.update(t for t in self.used if t and re.fullmatch(SHA, t))
        keep.update(portal_revision(p.name) for p in self.pins if p.parent == self.releases
                    and portal_revision(p.name))
        keep.update(portal_revision(p.name) for p in folders if self.pinned(p) and portal_revision(p.name))
        for p in folders:
            short = portal_revision(p.name)
            if short and (len(short) == 40 or p / 'revision' in self.items):
                try:
                    actual = read(p / 'revision')
                    if not re.fullmatch(SHA, actual) or not actual.startswith(short):
                        raise ValueError
                except ERRORS:
                    if p in (active, old):
                        raise
                    keep.add(short)
        before = min(self.items[p].mtime for p in (active, old))
        dirs = []
        for p in folders:
            short = portal_revision(p.name)
            if (short and self.items[p].usable() and self.items[p].mtime < before
                    and not self.pinned(p) and not any(k.startswith(short) or short.startswith(k) for k in keep)):
                dirs.append(self.file_candidate(p, self.releases))
        images = self.old_images('portal:', keep, current, back)
        return dict(L0_portal=dirs, L0_portal_images=images)

    def stargate(self):
        deployed = read(self.sg / 'deployed-sha')
        ident, current = self.live['amax-console']
        previous = 'stargate:previous'
        if (not re.fullmatch(SHA, deployed) or not re.fullmatch('stargate:auto-' + SHA, current)
                or self.tags[current][0] != ident):
            raise ValueError
        prev = {t[len('stargate:auto-'):] for t, row in self.tags.items() if row[0] == self.tags[previous][0]
                and re.fullmatch('stargate:auto-' + SHA, t)}
        if not prev:
            raise ValueError
        keep = prev | {deployed, current[len('stargate:auto-'):]}
        keep.update(t for t in self.used if t and re.fullmatch(SHA, t))
        keep.update(t[len('stargate:auto-'):] for t in self.used if t and re.fullmatch('stargate:auto-' + SHA, t))
        history, zones = [], {'portalChanged': [], 'nodesChanged': []}
        for p in self.children(self.runs):
            match = RUN.fullmatch(p.name)
            if not match or not self.items[p].usable():
                continue
            rev, ns = match.groups()
            try:
                result = json.loads(read(p / 'result.json'))
                manifest = json.loads(read(p / 'manifest.json'))
                scope = json.loads(read(p / 'release.json'))
                if (result['status'] != 'DEPLOYED' or not any(result[k] for k in zones)
                        or any(x['revision'] != rev for x in (result, manifest, scope))
                        or manifest['tag'] != 'stargate:auto-' + rev or manifest['rollback'] != previous
                        or any(type(result[k]) is not bool or result[k] is not scope[k] for k in zones)):
                    continue
                history.append((ns, rev, p, result))
            except ERRORS:
                continue
        for _, rev, _, result in sorted(history, reverse=True):
            for key, recent in zones.items():
                if result[key] and rev not in recent and len(recent) < 2:
                    recent.append(rev)
                    keep.add(rev)
        if not history or max(history)[1] != deployed:
            raise ValueError
        payloads = []
        for _, rev, p, flags in history:
            if rev in keep:
                continue
            for name, key, kind in [('image.tar.gz', 'portalChanged', 'file'), ('nodes', 'nodesChanged', 'dir')]:
                path = p / name
                if flags[key] and self.items.get(path, Item()).usable(kind) and not self.pinned(path):
                    payloads.append(self.file_candidate(path, self.runs))
        images = self.old_images('stargate:auto-', keep, current, previous)
        successful = {'stargate:auto-' + rev for _, rev, _, flags in history if flags['portalChanged']}
        return dict(L0_packages=payloads, L0_stargate_images=[i for i in images if i['name'] in successful])


    def backups(self):
        required = ('portal.sqlite', 'authentik.dump', 'active-release', 'private/service.env',
                    'private/portal.json', 'private/amax-identity.json', 'private/mission-identity.json',
                    'identity-data/bootstrap.json', 'identity-data/ldap-amax.env',
                    'identity-data/ldap-media.env', 'identity-data/gunicorn-upstream.py')
        dated = [p for p in self.children(self.daily) if DAY.fullmatch(p.name)]
        if any(p / 'media-worker.tar.gz' in self.items for p in dated):
            required += ('media-worker.tar.gz',)
        allowed = set(required) | {'manifest.json', 'private', 'identity-data'}
        complete = []
        for p in sorted(dated):
            try:
                start = timestamp(p.name, '%Y%m%dT%H%M%S%fZ')
                if not self.items[p].usable() or not all(self.items.get(p / f, Item()).usable('file')
                                                         for f in required):
                    continue
                if any(str(f.relative_to(p)) not in allowed for f in self.items if p in f.parents):
                    continue
                manifest = json.loads(read(p / 'manifest.json'))
                if (manifest['kind'] == 'native-directory-and-portal'
                        and timestamp(manifest['created_at']) >= start):
                    complete.append(p)
            except ERRORS:
                continue
        self.group('daily_structural', complete)
        latest = {p.name[:8]: p for p in complete}
        reserve = list(latest.values())[-7:]
        if len(reserve) < 7:
            reserve = complete
        pairs = []
        for p in self.children(self.compute):
            match = PAIR.fullmatch(p.name)
            if match:
                try:
                    timestamp(match[1], '%Y%m%dT%H%M%SZ')
                except ValueError:
                    continue
                key = p.with_name(p.name + '.invite-key')
                if all(self.items.get(f, Item()).usable('file') and not self.pinned(f) for f in (p, key)):
                    pairs.extend([p, key])
        self.group('old_pairs_files', pairs)
        return dict(L1_after_restore=[self.file_candidate(p, self.daily) for p in complete
                                      if p not in reserve and not self.pinned(p)],
                    L1_after_retirement=[self.file_candidate(f, self.compute) for f in pairs])

    def report(self):
        self.count()
        try:
            self.totals['docker'] = docker_usage()
        except ERRORS:
            self.holds.append('docker_usage')
        try:
            self.references()
        except ERRORS:
            self.holds.append('all_candidates')
        else:
            for check in (self.portal, self.stargate, self.backups):
                try:
                    self.candidates.update(check())
                except ERRORS:
                    self.holds.append(check.__name__)
        for rows in self.candidates.values():
            rows.sort(key=lambda row: row['name'])
        fs = os.statvfs('/')
        self.totals['root_fs'] = dict(total=fs.f_blocks * fs.f_frsize, available=fs.f_bavail * fs.f_frsize,
                                      used=(fs.f_blocks - fs.f_bfree) * fs.f_frsize)
        return dict(totals=self.totals, held=self.holds, conditional=self.candidates)


def main():
    if len(sys.argv) != 1 or os.geteuid():
        return 2
    try:
        with open('/proc/self/mountinfo', encoding='utf-8') as stream:
            mounts = {Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))
                      for line in stream}
        report = Ledger(Path('/'), mounts).report()
        print(json.dumps(report, indent=2, sort_keys=True))
        return int(bool(report['held']))
    except Exception:
        print('{"held":["inventory"],"conditional":{}}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
