"""Short-lived, password-free account projection for the two local business apps.

The source is authentik. Consumers must reject stale snapshots and check their
own app_id. This file is not a second registration or password authority.
"""
from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import sqlite3
import time
from .policy import decision, desired_decision, provisioning_revision
from . import web_sessions

PUBLISH_INTERVAL = 15
MEDIA_ROUND_SECONDS = 2

SCHEMA = '''
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS accounts (
 id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','member')), enabled INTEGER NOT NULL,
 salt BLOB NOT NULL, password_hash BLOB NOT NULL, iterations INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS account_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS identity_users(id TEXT PRIMARY KEY,provider_pk INTEGER NOT NULL,epoch TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS identity_access (
 user_id TEXT NOT NULL,app_id TEXT NOT NULL,allowed INTEGER NOT NULL,expires REAL,
 PRIMARY KEY(user_id,app_id));
CREATE TABLE IF NOT EXISTS identity_session_scopes (
 token_hash TEXT PRIMARY KEY,app_id TEXT NOT NULL,epoch TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_sessions_v2 (
 token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,username TEXT NOT NULL,
 role TEXT NOT NULL,created_at INTEGER NOT NULL,touched_at INTEGER NOT NULL,expires_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS login_sessions_v2_owner ON login_sessions_v2(user_id);
CREATE INDEX IF NOT EXISTS login_sessions_v2_expiry ON login_sessions_v2(expires_at);
CREATE TABLE IF NOT EXISTS projection_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT, revoke_user TEXT, revoke_app TEXT);
''' + web_sessions.SCHEMA


def epoch(user):
    # authentik exposes this date expressly for credential lifecycle handling.
    # An automatic hash algorithm upgrade does not change the date.
    return user['password_change_date'] + ':' + str(user['attributes']['portal'].get('session_version', 0))


def media_round(users, applications):
    """The agent's narrow view plus the existing lease bindings, never profiles."""
    application = next((app for app in applications if app['id'] == 'media'), None)
    if application is None:
        return None
    rows, bindings = [], {}
    for user in users:
        attrs = user['attributes']['portal']
        if attrs.get('legacy_media'):
            continue
        access = desired_decision(user, application)
        applied = attrs.get('provisioning', {}).get('media', {})
        if not access['allowed'] and not applied:
            continue
        revision = provisioning_revision(user, application)
        rows.append({'id': attrs['id'], 'username': user['username'],
                     'allowed': access['allowed'], 'expires_at': access.get('expires_at'),
                     'revision': revision, 'epoch': epoch(user),
                     'external_id': applied.get('external_id')})
        if applied.get('state') == 'applied' and applied.get('revision') == revision:
            bindings[attrs['id']] = {k: applied.get(k) for k in ('revision', 'external_id', 'updated_at')}
    return rows, bindings


def _signature(token, payload):
    # Business apps also write the session DB. They must not be able to issue
    # media instructions. Bind the collection time as well as the rows.
    return hmac.digest(token.encode(), b'portal-media-v1\0' + payload.encode(), 'sha256').hex()


def _published_media(path, token):
    if not path:
        return None
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=0.1)) as db:
            row = db.execute("""SELECT value FROM account_metadata WHERE key='media_round'
                                AND NOT EXISTS (SELECT 1 FROM projection_requests)""").fetchone()
        if row:
            signature, _, payload = row[0].partition(':')
            if hmac.compare_digest(signature, _signature(token, payload)):
                return json.loads(payload)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        pass
    return None


def published_media(path, token):
    batch = _published_media(path, token)
    if not batch:
        return None
    age = time.time() - batch[0]
    if age <= MEDIA_ROUND_SECONDS:
        return batch
    # When the two timers overlap, allow a scheduled read to finish before
    # asking for another. A management refresh always needs its own cutoff.
    if age >= PUBLISH_INTERVAL:
        for _ in range(10 * MEDIA_ROUND_SECONDS):
            time.sleep(0.1)
            current = _published_media(path, token)
            if not current or current[0] != batch[0]:
                return current
        return None
    # Pull an out-of-phase publisher forward, outside the management lock.
    return _published_media(path, token) if request_refresh(path) else None


def request_refresh(path, *, revoke_user=None, revoke_app=None, wait=2.0):
    """Queue a fresh read. Only the publisher consumes requests, in its snapshot transaction."""
    if not path:
        return False
    deadline = time.monotonic() + wait
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True,
                                     timeout=wait or 0.25, isolation_level=None)) as db:
            pending = db.execute('INSERT INTO projection_requests(revoke_user,revoke_app) VALUES(?,?)',
                                 (revoke_user, revoke_app)).lastrowid
            if not wait:
                return True
            while db.execute('SELECT 1 FROM projection_requests WHERE id=?', (pending,)).fetchone():
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                time.sleep(min(left, 0.05))
            return status(path)['fresh']
    except (OSError, sqlite3.Error):
        return False


def status(path):
    """Read only timing metadata, never directory contents or session data."""
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=0.1)) as db:
            fields = dict(db.execute("SELECT key,value FROM account_metadata WHERE key IN ('updated_at','published_at')"))
        started = int(fields['updated_at'])
        age = int(time.time()*1000) - started
        return {'collected_at_ms': started, 'published_at_ms': int(fields['published_at']),
                'age_ms': age, 'fresh': -5000 <= age <= 60000}
    except (KeyError, ValueError, OSError, sqlite3.Error):
        return {'collected_at_ms': None, 'published_at_ms': None, 'age_ms': None, 'fresh': False}


def _apply_requests(db, through):
    # Revocation and regrant may both have happened before this read. End the
    # old logins even when the current grant is already active again.
    for user, app in db.execute("""SELECT DISTINCT revoke_user,revoke_app FROM projection_requests
                                   WHERE id<=? AND (revoke_user IS NOT NULL
                                                    OR revoke_app IS NOT NULL)""", (through,)):
        if app is None:
            db.execute('DELETE FROM login_sessions_v2 WHERE user_id=?', (user,))
        else:
            db.execute("""DELETE FROM login_sessions_v2 WHERE (? IS NULL OR user_id=?) AND EXISTS (
                          SELECT 1 FROM identity_session_scopes s
                          WHERE s.token_hash=login_sessions_v2.token_hash AND s.app_id=?)""", (user, user, app))
    db.execute('DELETE FROM projection_requests WHERE id<=?', (through,))


def _clear_revoked_sessions(db, now):
    # A client can insert a login and its scope in separate statements. Do not
    # treat an absent scope on an active account as an application revocation.
    db.execute("""DELETE FROM login_sessions_v2 AS login
                  WHERE NOT EXISTS (
                      SELECT 1 FROM accounts
                      WHERE id=login.user_id AND enabled=1
                  ) OR EXISTS (
                      SELECT 1 FROM identity_session_scopes AS scope
                      LEFT JOIN identity_access AS access
                        ON access.user_id=login.user_id AND access.app_id=scope.app_id
                      LEFT JOIN identity_users AS member ON member.id=login.user_id
                      WHERE scope.token_hash=login.token_hash
                        AND (access.allowed IS NOT 1 OR access.expires <= ?
                             OR scope.epoch IS NOT member.epoch)
                  )""", (now,))
    web_sessions.prune(db, int(now * 1000))
    db.execute("""DELETE FROM identity_session_scopes WHERE NOT EXISTS (
                      SELECT 1 FROM login_sessions_v2
                      WHERE token_hash=identity_session_scopes.token_hash
                  )""")


def refresh(path, users, applications, now=None, *, collected_at=None, through=0, media_key=None):
    now = time.time() if now is None else now
    start = now if collected_at is None else collected_at
    batch = media_round(users, applications) if media_key else None
    if batch is not None:
        payload = json.dumps([start, *batch], separators=(',', ':'))
        signed = _signature(media_key, payload) + ':' + payload
    identities = []
    for user in users:
        attrs = user.get('attributes', {}).get('portal', {})
        if not attrs.get('id'):
            continue
        identities.append((user, attrs))
    db = sqlite3.connect(path, timeout=10)
    try:
        # SQLite creates databases as 0644 before umask; both business users
        # need group write access, including their native session tables.
        os.chmod(path, 0o660)
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        # Install the incoming ID set before claiming names. A removed user
        # may be replaced under the same name, and two live users may swap names.
        db.execute('DELETE FROM identity_users')
        db.executemany('INSERT INTO identity_users VALUES(?,?,?)',
                       ((attrs['id'], user['pk'], epoch(user)) for user, attrs in identities))
        db.execute('DELETE FROM accounts WHERE id NOT IN (SELECT id FROM identity_users)')
        db.executemany('DELETE FROM accounts WHERE id=? AND username<>?',
                       ((attrs['id'], user['username']) for user, attrs in identities))
        db.execute('DELETE FROM identity_access')
        for user, attrs in identities:
            role = 'admin' if attrs.get('amax_role') == 'admin' else 'member'
            db.execute('''INSERT INTO accounts VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                username=excluded.username,name=excluded.name,role=excluded.role,enabled=excluded.enabled,
                salt=excluded.salt,password_hash=excluded.password_hash,iterations=excluded.iterations''',
                       (attrs['id'], user['username'], user['name'], role, bool(user['is_active']), b'', b'', 0))
            for app in applications:
                access = decision(user, app, now)
                db.execute('INSERT INTO identity_access VALUES(?,?,?,?)',
                           (attrs['id'], app['id'], access['allowed'], access.get('expires_at')))
        if through:
            _apply_requests(db, through)
        _clear_revoked_sessions(db, now)
        if batch is None:
            db.execute("DELETE FROM account_metadata WHERE key='media_round'")
        else:
            db.execute("INSERT OR REPLACE INTO account_metadata VALUES('media_round',?)", (signed,))
        end = now if collected_at is None else time.time()
        if not -5 <= end-start <= 60:
            raise TimeoutError('Directory snapshot expired before publication')
        for key, value in {'initialized': '1', 'authority': 'authentik', 'updated_at': str(int(start*1000)),
                           'published_at': str(int(end*1000))}.items():
            db.execute('INSERT OR REPLACE INTO account_metadata VALUES(?,?)', (key, value))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
