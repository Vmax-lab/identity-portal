"""Synthetic local trees, with no access to a Docker daemon or systemd."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.ops import alerts
from deploy.ops.capacity import ledger


def put(path, value='data'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    return path


class Capacity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = self.root / 'opt/j4rv1s-identity'
        self.releases = self.base / 'releases'
        self.sg = self.root / 'opt/stargate-release'
        self.compute = self.root / 'opt/amax-console/backups'
        self.active, self.old, self.free = (self.releases / ('portal-' + c * 40) for c in 'abc')
        self.local = self.releases / 'portal-ddddddd-local-20250101'
        self.unit = self.releases / 'portal-eeeeeee'
        for folder in (self.free, self.old, self.local, self.unit):
            put(folder / 'identity/policy.py')
        for folder in (self.free, self.old):
            put(folder / 'revision', folder.name[7:])
        for folder in (self.free, self.local, self.unit):
            os.utime(folder, (1, 1))
        put(self.base / 'active-release', str(self.active) + '\n')
        put(self.active / 'revision', 'a' * 40)
        put(self.active / 'rollback-image', 'portal:' + 'b' * 40)
        put(self.active / 'rollback-release', str(self.old))
        self.images = [[c, ['portal:' + c * 40], 10, f'2025-01-0{n}T00:00:00Z']
                       for n, c in enumerate('dcba', 1)]
        self.containers = [[f'/portal-identity-{s}-1', True, 'a', 'portal:' + 'a' * 40, [], '', '', '']
                           for s in ('publisher', 'portal')]
        self.containers.append(['/other', False, 'x', 'private',
                                [dict(Type='bind', Source=str(self.local / 'identity/policy.py'))], '', '', ''])
        self.mounts = set()

    def fake(self, *args):
        if args[0] == 'systemctl' and args[1] == 'show':
            return str(self.unit / 'deploy/backup_identity.py')
        self.assertEqual(args[:3], ('docker', '--host', 'unix:///var/run/docker.sock'))
        if args[3] == 'system':
            self.assertEqual(args[4], 'df')
            return '{"Type":"Images","TotalCount":"4","Size":"1.5GB","Reclaimable":"1GB (67%)"}'
        if args[3] == 'info':
            return 'io.containerd.snapshotter.v1'
        data = {'image': self.images, 'container': self.containers}[args[3]]
        if args[4] == 'ls':
            self.assertIn('--all', args)
            return '\n'.join(row[0] for row in data)
        self.assertEqual(args[4], 'inspect')
        self.assertNotIn('.Env', args[6])
        return '\n'.join(map(json.dumps, data))

    def report(self):
        with patch.object(ledger, 'run', side_effect=self.fake):
            return ledger.Ledger(self.root, self.mounts).report()

    def test_mount_stopped_container_unit_and_rollback_filter(self):
        report = self.report()
        items = report['conditional']
        self.assertEqual([x['name'] for x in items['L0_portal']], [self.free.name])
        self.assertEqual(items['L0_portal_images'], [dict(name='portal:' + 'c' * 40, virtual=10)])
        self.assertEqual(report['totals']['docker']['Images']['Reclaimable'], '1GB')
        self.containers[-1][2] = 'c'
        self.assertEqual(self.report()['conditional']['L0_portal_images'], [])
        self.containers[-1][5] = str(self.releases)
        self.assertEqual(self.report()['conditional']['L0_portal'], [])

    def test_historical_name_requires_no_mount_or_ambiguous_metadata(self):
        self.containers[-1][4] = []
        result = self.report()['conditional']
        self.assertIn(self.local.name, [x['name'] for x in result['L0_portal']])
        put(self.local / 'revision', 'unknown')
        os.utime(self.local, (1, 1))
        result = self.report()['conditional']
        self.assertEqual([x['name'] for x in result['L0_portal']], [self.free.name])
        self.assertEqual([x['name'] for x in result['L0_portal_images']], ['portal:' + 'c' * 40])

    def test_other_release_rollback_and_backup_pins(self):
        put(self.old / 'rollback-image', 'portal:' + 'c' * 40)
        put(self.old / 'rollback-release', str(self.free))
        self.assertEqual(self.report()['conditional']['L0_portal_images'], [])
        self.assertEqual(self.report()['conditional']['L0_portal'], [])
        put(self.old / 'rollback-image', 'portal:' + 'd' * 40)
        put(self.old / 'rollback-release', str(self.local))
        put(self.base / 'daily-backups/20250101T120000000000Z/active-release', str(self.free))
        self.assertEqual(self.report()['conditional']['L0_portal_images'], [])

    def test_nonstandard_unknown_other_owners_and_aliases(self):
        for name in ('mission-aaaaaaa', 'portal-abcdefg', 'portal-aaaaaaa-local-20250230', 'portal-ccccc.bak'):
            os.utime(put(self.releases / name / 'test').parent, (1, 1))
        self.images += [[name, [name], 11, '2024-01-01T00:00:00Z'] for name in
                        ('portal:old', 'bounty-platform:' + 'f' * 40, 'node:build', 'headscale:old')]
        self.images[1][1].append('other:protected')
        result = self.report()
        self.assertEqual(result['conditional']['L0_portal_images'], [])
        self.assertEqual(len(result['conditional']['L0_portal']), 1)
        for sensitive in ('mission-', 'other:', 'private', 'data', str(self.root)):
            self.assertNotIn(sensitive, json.dumps(result))

    def test_links_inside_top_level_metadata_and_nested_mount(self):
        target = put(self.root / 'outside/file', 'x' * 200000)
        (self.free / 'link').symlink_to(target)
        (self.releases / 'portal-1111111').symlink_to(target.parent, target_is_directory=True)
        (self.root / 'root').symlink_to(target.parent, target_is_directory=True)
        report = self.report()
        self.assertEqual(report['conditional']['L0_portal'], [])
        self.assertLess(report['totals']['portal_releases']['apparent'], target.stat().st_size)
        self.assertEqual(report['totals']['home']['allocated'], 0)
        with self.assertRaises(OSError):
            ledger.read(self.root / 'root/file')
        (self.old / 'rollback-image').symlink_to(self.active / 'rollback-image')
        self.assertIn('portal', self.report()['held'])
        self.mounts.add(self.base / 'releases')
        self.assertNotIn('L0_portal', self.report()['conditional'])

    def test_missing_evidence_fails_closed_without_diagnostics(self):
        put(self.active / 'rollback-release', 'private')
        self.assertIn('portal', self.report()['held'])
        self.images.append(self.images[0])
        self.assertIn('all_candidates', self.report()['held'])
        with patch.object(ledger, 'run', side_effect=OSError('private')):
            result = ledger.Ledger(self.root, set()).report()
        self.assertEqual(result['conditional'], {})
        self.assertNotIn('private', json.dumps(result))

    def test_runs_keep_component_history_team_incomplete_and_previous(self):
        for n, c in enumerate('1234567'):
            rev = c * 40
            run = self.sg / 'runs' / (rev + '-' + str(1700000000000000000 + n))
            tag = 'stargate:auto-' + rev
            put(run / 'image.tar.gz')
            put(run / 'nodes/pkg')
            put(run / 'portal-before-job-history.sqlite')
            put(run / 'manifest.json', dict(revision=rev, tag=tag, rollback='stargate:previous'))
            scope = dict(revision=rev, portalChanged=c != '6', nodesChanged=c != '5')
            put(run / 'release.json', scope)
            if c != '7':
                put(run / 'result.json', dict(scope, status='FAILED' if c == '2' else 'DEPLOYED'))
            self.images.append([c, [tag] + (['stargate:previous'] if c == '3' else []),
                                17, f'2025-02-0{n+1}T00:00:00Z'])
        put(self.sg / 'runs/team-example-20250101/image.tar.gz')
        put(self.sg / 'deployed-sha', '6' * 40)
        self.containers.append(['/amax-console', True, '5', 'stargate:auto-' + '5' * 40, [], '', '', ''])
        result = self.report()
        self.assertFalse(result['held'])
        self.assertEqual([x['name'] for x in result['conditional']['L0_stargate_images']],
                         ['stargate:auto-' + '1' * 40])
        names = [x['name'].split('/') for x in result['conditional']['L0_packages']]
        self.assertEqual([(p[0], f) for p, f in names], [('1', 'image.tar.gz'), ('1', 'nodes')])
        put(self.sg / 'deployed-sha', '7' * 40)
        self.assertIn('stargate', self.report()['held'])

    def test_seven_structural_sets_and_strict_old_pairs_only(self):
        for day in range(1, 10):
            root = self.base / 'daily-backups' / f'2025010{day}T000000000000Z'
            for name in alerts.REQUIRED:
                put(root / name, str(self.active))
            put(root / 'manifest.json', dict(kind='native-directory-and-portal',
                                             created_at=f'2025-01-0{day}T01:00:00Z'))
        put(root / 'portal.sqlite', '')
        extra = self.base / 'daily-backups/20250108T003000000000Z'
        for name in alerts.REQUIRED:
            put(extra / name, str(self.active))
        put(extra / 'manifest.json', dict(kind='native-directory-and-portal', created_at='2025-01-08T01:00:00Z'))
        for name in ('portal-20250101T000000Z.sqlite', 'portal-invalid.sqlite', 'sets/one', 'before-test/x'):
            put(self.compute / name)
            put(self.compute / (name + '.invite-key'))
        put(self.compute / 'portal-20250102T000000Z.sqlite')
        linked = self.compute / 'portal-20250103T000000Z.sqlite'
        os.link(put(self.root / 'shared'), linked)
        put(self.compute / (linked.name + '.invite-key'))
        result = self.report()
        self.assertEqual(result['totals']['old_sqlite']['skipped'], 1)
        self.assertEqual(result['totals']['review_archive']['count'], 1)
        self.assertEqual([p['name'] for p in result['conditional']['L1_after_restore']],
                         ['20250101T000000000000Z', '20250108T000000000000Z'])
        self.assertEqual(len(result['conditional']['L1_after_retirement']), 2)
