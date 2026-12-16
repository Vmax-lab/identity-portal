"""Freeze only legacy identity writes and take a same-host SQLite backup.

Run during the identity migration window. Business data and current login/session
tables are untouched. Never use the resulting snapshot as an active second
password source once the new directory accepts account changes.
"""
from contextlib import closing
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3


TABLES = ('accounts', 'account_invites')


def freeze(source, destination, key=None):
    source, destination = Path(source).resolve(strict=True), Path(destination)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    snapshot = destination/'accounts.sqlite'
    with closing(sqlite3.connect('file:'+str(source)+'?mode=rw', uri=True, timeout=10)) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT value FROM account_metadata WHERE key='authority'").fetchone() == ('authentik',):
            raise ValueError('Refusing to freeze an active identity projection')
        count = db.execute('SELECT count(*) FROM accounts').fetchone()[0]
        if not count:
            raise ValueError('Legacy account store is unexpectedly empty')
        for table in TABLES:
            for action in ('INSERT', 'UPDATE', 'DELETE'):
                db.execute(f'''CREATE TRIGGER IF NOT EXISTS identity_migration_{table}_{action.lower()}
                    BEFORE {action} ON {table} BEGIN
                    SELECT RAISE(ABORT, '统一账号正在升级，请稍后再修改账号或注册。'); END''')
        db.commit()
        with closing(sqlite3.connect(snapshot)) as backup:
            db.backup(backup)
            if backup.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Legacy backup failed integrity check')
    snapshot.chmod(0o600)
    if key:
        shutil.copyfile(Path(key).resolve(strict=True), destination/'accounts.key')
        (destination/'accounts.key').chmod(0o600)
    (destination/'migration.json').write_text(json.dumps({'source':str(source), 'users':count,
        'state':'legacy-writes-frozen', 'snapshot':str(snapshot)}, indent=2))
    (destination/'migration.json').chmod(0o600)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('destination')
    parser.add_argument('--key')
    args = parser.parse_args()
    os.umask(0o077)
    count = freeze(args.source, args.destination, args.key)
    print(json.dumps({'status':'legacy-writes-frozen','users':count}))


if __name__ == '__main__':
    main()
