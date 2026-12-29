from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from identity.remap_media import remap


def member(pk, **changes):
    attrs = dict(id=f'm{pk}', realname=dict(cohort='1', advisor='test', name='test'),
                 provisioning={'media': dict(state='applied', revision='old', external_id=f'old{pk}'),
                               'other': {'external_id': 'keep'}}, **changes)
    return dict(pk=pk, is_active=True, attributes={'portal': attrs})


class Directory:
    def __init__(self):
        self.records = {1: member(1, owner=True), 2: member(2, portal_admin=True),
                        3: member(3, grants={'media': {'state': 'allow'}}),
                        4: member(4, legacy_media=True, owner=True),
                        5: member(5, portal_admin=True), 6: member(6, network_admin=True),
                        7: member(7, portal_admin=True)}
        self.records[5]['is_active'] = False
        self.attrs(7).pop('realname')
        self.writes = []

    def users(self):
        return deepcopy(list(self.records.values()))

    def applications(self):
        return [{'id': 'media', 'enabled': False, 'integrated': True}]

    def attrs(self, pk):
        return self.records[pk]['attributes']['portal']

    def update_portal(self, pk, change):
        current = deepcopy(self.attrs(pk))
        change(current)
        self.records[pk]['attributes']['portal'] = current
        self.writes.append(pk)


class RemapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.backup = Path(folder.name) / 'previous.json'
        self.directory = Directory()

    def test_maintenance_preview_clear_restore_and_repeat_only_eligible_ids(self):
        old = deepcopy(self.directory.records)
        self.assertEqual(remap(self.directory, backup=self.backup), 2)
        self.assertEqual(self.directory.writes, [])
        self.assertFalse(self.backup.exists())
        self.assertEqual(remap(self.directory, apply=True, backup=self.backup), 2)
        self.assertEqual(self.backup.stat().st_mode & 0o777, 0o600)
        rows = json.loads(self.backup.read_text())
        self.assertEqual(rows, [dict(pk=i, id=f'm{i}', external_id=f'old{i}') for i in (1, 2)])
        expected = deepcopy(old)
        for i in (1, 2):
            del expected[i]['attributes']['portal']['provisioning']['media']['external_id']
        self.assertEqual(self.directory.records, expected)
        self.assertEqual(remap(self.directory), 0)
        self.assertEqual(remap(self.directory, restore=self.backup), 2)
        self.assertEqual(self.directory.records, expected)
        self.assertEqual(remap(self.directory, restore=self.backup, apply=True), 2)
        self.assertEqual(self.directory.records, old)
        self.assertEqual(remap(self.directory, restore=self.backup, apply=True), 0)

    def test_backup_failure_prevents_every_write(self):
        self.backup.write_text('existing')
        with self.assertRaises(FileExistsError):
            remap(self.directory, apply=True, backup=self.backup)
        self.assertEqual(self.backup.read_text(), 'existing')
        with self.assertRaises(ValueError):
            remap(self.directory, apply=True)
        self.assertEqual(self.directory.writes, [])

    def test_full_backup_precedes_first_write_and_survives_interruption(self):
        old = deepcopy(self.directory.records)
        update = self.directory.update_portal

        def interrupt(pk, change):
            self.assertEqual(len(json.loads(self.backup.read_text())), 2)
            if pk == 2:
                raise RuntimeError
            update(pk, change)

        self.directory.update_portal = interrupt
        with self.assertRaises(RuntimeError):
            remap(self.directory, apply=True, backup=self.backup)
        self.directory.update_portal = update
        self.assertEqual(remap(self.directory, restore=self.backup, apply=True), 1)
        self.assertEqual(self.directory.records, old)

    def test_restore_never_overwrites_a_reassigned_member_or_new_mapping_silently(self):
        remap(self.directory, apply=True, backup=self.backup)
        attrs = self.directory.attrs(2)
        attrs['id'] = 'different'
        with self.assertRaises(ValueError):
            remap(self.directory, restore=self.backup, apply=True)
        attrs['id'] = 'm2'
        attrs['provisioning']['media'].update(external_id='new2', revision='new')
        with self.assertRaises(ValueError):
            remap(self.directory, restore=self.backup, apply=True)
        self.assertEqual(self.directory.writes, [1, 2])
        saved = self.backup.with_name('replacement.json')
        remap(self.directory, restore=self.backup, apply=True, backup=saved)
        self.assertIn('new2', saved.read_text())
        self.assertEqual(self.directory.attrs(2)['provisioning']['media'],
                         dict(external_id='old2', state='applied', revision='new'))

    def test_changed_id_or_role_stops_write(self):
        for field, value in (('owner', False), ('external_id', 'changed')):
            directory = Directory()
            update = directory.update_portal

            def changed(pk, change):
                current = directory.attrs(pk)
                if field == 'external_id':
                    current = current['provisioning']['media']
                current[field] = value
                update(pk, change)

            directory.update_portal = changed
            with self.subTest(field=field), self.assertRaises(ValueError):
                remap(directory, apply=True, backup=self.backup.with_name(field))
            self.assertFalse(directory.writes)

    def test_cli_apply_automatically_backs_up_beside_database_and_restores(self):
        from unittest.mock import patch
        from identity.remap_media import main
        config = self.backup.with_name('synthetic.json')
        config.write_text(json.dumps({'identity_url': 'https://directory.invalid', 'directory_token': 'fixture',
                                      'database': str(self.backup.with_name('unused.sqlite'))}))
        original = deepcopy(self.directory.records)
        with patch.dict('os.environ', {'PORTAL_CONFIG': str(config)}), \
                patch('identity.remap_media.Directory', return_value=self.directory):
            with patch('sys.argv', ['remap_media']):
                main()
            self.assertFalse(list(config.parent.glob('media-remap-*.json')))
            with patch('sys.argv', ['remap_media', '--apply']):
                main()
            saved, = config.parent.glob('media-remap-*.json')
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            with patch('sys.argv', ['remap_media', '--restore', str(saved), '--apply']):
                main()
        self.assertEqual(self.directory.records, original)
