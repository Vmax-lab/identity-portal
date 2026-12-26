"""Browser sessions and operation logs; passwords and grants live in authentik."""
from contextlib import contextmanager
from functools import wraps
import json
import os
import secrets
import sqlite3
import time

from . import web_sessions as web


class SessionUnavailable(Exception):
    """Distinguish an unavailable session store from an absent login."""


def session_io(operation):
    @wraps(operation)
    def checked(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except sqlite3.Error as error:
            raise SessionUnavailable from error
    return checked


def linked(local_id):
    # Legacy ids are token_urlsafe strings and never contain a dot.
    return bool(local_id and local_id.startswith('web.'))


def session_key(local_id):
    # The shared DB receives no browser credential. Old portal builds cannot
    # mistake a new cookie for an unchecked local-only session on rollback.
    return web.digest(local_id) if linked(local_id) else local_id or ''


class Store:
    def __init__(self, path, projection=None, *, initialize=True):
        self.projection = projection
        self.path = str(path)
        if not initialize:
            return
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
              PRAGMA journal_mode=WAL;
              DROP TABLE IF EXISTS requests;
              DROP TABLE IF EXISTS operations;
              CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL,
                operation TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL);
              -- Permanent assignments. Keeping retired identities prevents a new
              -- account from inheriting old devices, including offline ones.
              CREATE TABLE IF NOT EXISTS network_members (
                number INTEGER PRIMARY KEY AUTOINCREMENT CHECK (number BETWEEN 1 AND 99),
                member_id TEXT NOT NULL UNIQUE CHECK (member_id <> ''));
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

    def create_session(self, pk, token, *, local_id=None, now=None):
        local_id = local_id or secrets.token_urlsafe(32)
        now = time.time() if now is None else now
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE expires<=?', (now,))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',
                       (session_key(local_id), pk, json.dumps(token), now + web.LIFETIME, now))
        return local_id

    @session_io
    def sign_in(self, pk, epoch, sid_hash, auth_time, previous, *, together):
        """No cookie is issued until BOTH commits have succeeded."""
        with web.connection(self.projection, write=True) as db:
            now = web.now_ms()
            if not web.can_issue(db, sid_hash, auth_time, now):
                return None
            current, old = self._binding(db, previous, now)
            if current == sid_hash:
                # A duplicate callback must not invalidate the key of an
                # in-flight sign-out, nor extend this login's absolute expiry.
                if old['user_pk'] != pk or json.loads(old['token']).get('identity_epoch') != epoch:
                    return None
                return previous
            if current:
                self._retire(db, previous, current, now, together=together)
            local_id = 'web.' + secrets.token_urlsafe(32)
            db.execute("INSERT INTO web_logins VALUES('www',?,?,?)",
                       (session_key(local_id), sid_hash, now + web.LIFETIME * 1000))
            # Private insert first. If the shared commit fails this row has no
            # binding, cannot authorize any request and ages out normally.
            self.create_session(pk, {'identity_epoch': epoch}, local_id=local_id, now=now / 1000)
        if previous and not linked(previous):
            self.remove_session(previous)
        return local_id

    def _binding(self, db, local_id, now):
        if not linked(local_id):
            return None, None
        key = session_key(local_id)
        current = web.portal_login(db, key, now)
        row = self._local(key, now / 1000, details=True) if current else None
        return (current, row) if row else (None, None)

    @staticmethod
    def _retire(db, local_id, current, now, *, together):
        if together:
            web.end_login(db, current, now)
        else:
            db.execute("DELETE FROM web_logins WHERE app_id='www' AND session_key=?", (session_key(local_id),))

    @session_io
    def sign_out(self, local_id, *, together):
        if not linked(local_id):
            self.remove_session(local_id)
            return False
        with web.connection(self.projection, write=True) as db:
            now = web.now_ms()
            current, _ = self._binding(db, local_id, now)
            if not current:
                return False
            self._retire(db, local_id, current, now, together=together)
            return together

    def _local(self, key, now, *, details):
        with self.connect() as db:
            fields = '*' if details else '1'
            return db.execute(f'SELECT {fields} FROM sessions WHERE id=? AND expires>?', (key, now)).fetchone()

    @session_io
    def _read(self, local_id, *, details):
        if not local_id:
            return None
        key = session_key(local_id)
        row = self._local(key, time.time(), details=details)
        if row and linked(local_id):
            with web.connection(self.projection) as db:
                if not web.portal_login(db, key, web.now_ms()):
                    return None
        return row

    def session(self, sid):
        row = self._read(sid, details=True)
        return {**dict(row), 'token': json.loads(row['token'])} if row else None

    def has_session(self, sid):
        """Check both stores for fixed UI assets without loading token data."""
        return self._read(sid, details=False) is not None

    def remove_session(self, sid):
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE id=?', (session_key(sid),))

    def revoke_sessions(self, pk):
        with self.connect(write=True) as db:
            db.execute('DELETE FROM sessions WHERE user_pk=?', (pk,))
