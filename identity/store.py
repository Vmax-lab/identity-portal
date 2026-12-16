"""Browser sessions and operation logs; passwords and grants live in authentik."""
from contextlib import contextmanager
import json
import os
import secrets
import sqlite3
import time


class Store:
    def __init__(self, path):
        self.path = str(path)
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
              PRAGMA journal_mode=WAL;
              DROP TABLE IF EXISTS requests;
              DROP TABLE IF EXISTS operations;
              CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL,
                operation TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, user_pk INTEGER NOT NULL, token TEXT NOT NULL,
                expires REAL NOT NULL, created REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS login_attempts (identity TEXT NOT NULL, at REAL NOT NULL);
              CREATE INDEX IF NOT EXISTS login_attempt_identity ON login_attempts(identity,at);
            ''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def audit(self, actor, operation, target, detail):
        with self.connect(write=True) as db:
            db.execute('INSERT INTO audit(at,actor,operation,target,detail) VALUES(?,?,?,?,?)',
                       (time.time(), actor, operation, target, json.dumps(detail, ensure_ascii=False)))

    def create_session(self, pk, token):
        sid = secrets.token_urlsafe(32)
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',
                       (sid, pk, json.dumps(token), time.time() + 30*86400, time.time()))
        return sid

    def session(self, sid):
        with self.connect() as db:
            row = db.execute('SELECT * FROM sessions WHERE id=? AND expires>?',
                             (sid or '', time.time())).fetchone()
        return {**dict(row), 'token': json.loads(row['token'])} if row else None

    def has_session(self, sid):
        """Check local membership for fixed UI assets without loading token data."""
        if not sid:
            return False
        with self.connect() as db:
            return db.execute('SELECT 1 FROM sessions WHERE id=? AND expires>?',
                              (sid, time.time())).fetchone() is not None

    def remove_session(self, sid):
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE id=?', (sid or '',))

    def revoke_sessions(self, pk):
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE user_pk=?', (pk,))
