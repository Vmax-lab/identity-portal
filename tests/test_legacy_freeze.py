from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('freeze',Path(__file__).resolve().parents[1]/'deploy/legacy-freeze.example.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class MigrationFreezeTests(unittest.TestCase):
    def test_account_writes_stop_while_existing_sessions_and_exact_ids_survive(self):
        with tempfile.TemporaryDirectory() as temp:
            source=Path(temp)/'legacy.sqlite'
            with closing(sqlite3.connect(source)) as db:
                db.executescript("CREATE TABLE accounts(id TEXT,password BLOB);CREATE TABLE account_invites(code TEXT);CREATE TABLE account_metadata(key TEXT,value TEXT);CREATE TABLE sessions(id TEXT);INSERT INTO accounts VALUES('original-id',X'010203');")
            self.assertEqual(module.freeze(source,Path(temp)/'backup'),1)
            with closing(sqlite3.connect(source)) as db:
                with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE accounts SET password=X'04'")
                db.execute("INSERT INTO sessions VALUES('existing-session')")
            with closing(sqlite3.connect(Path(temp)/'backup/accounts.sqlite')) as backup:
                self.assertEqual(backup.execute('SELECT * FROM accounts').fetchone(),('original-id',b'\x01\x02\x03'))
            with self.assertRaises(FileExistsError):module.freeze(source,Path(temp)/'backup')

if __name__=='__main__':unittest.main()
