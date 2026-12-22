"""One browser login across the portal and two projected web apps.

Only the publisher creates tables. The shared SQLite commit is the revocation
point, including for the portal's otherwise private, absolute-lifetime sessions.
All shared timestamps use milliseconds, like login_sessions_v2.
"""
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import sqlite3
import time

LIFETIME = 30 * 86400
CLOCK_SKEW = 60
SCHEMA = '''
CREATE TABLE IF NOT EXISTS web_logins (
 app_id TEXT NOT NULL CHECK(app_id IN ('www','amax','mission')),
 session_key TEXT NOT NULL, sid_hash TEXT NOT NULL,
 expires_at INTEGER, PRIMARY KEY(app_id,session_key),
 CHECK((app_id='www')=(expires_at IS NOT NULL)));
CREATE INDEX IF NOT EXISTS web_logins_sid ON web_logins(sid_hash);
CREATE TABLE IF NOT EXISTS ended_web_logins (
 sid_hash TEXT PRIMARY KEY NOT NULL, last_seen_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ended_web_logins_age ON ended_web_logins(last_seen_at);
'''


def digest(value):
    return sha256(value.encode('utf-8')).hexdigest()


@contextmanager
def connection(path, *, write=False):
    if not path:
        raise sqlite3.OperationalError('Missing shared session database')
    uri = Path(path).absolute().as_uri() + ('?mode=rw' if write else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db, db:
        if write:
            db.execute('BEGIN IMMEDIATE')
        yield db


def now_ms():
    return int(time.time() * 1000)


def portal_login(db, key, now):
    row = db.execute("""SELECT sid_hash FROM web_logins AS w
                        WHERE app_id='www' AND session_key=? AND expires_at>?
                          AND NOT EXISTS (SELECT 1 FROM ended_web_logins AS e
                                          WHERE e.sid_hash=w.sid_hash)""", (key, now)).fetchone()
    return row[0] if row else None


def can_issue(db, sid_hash, auth_time, now):
    # Check inside the very transaction that installs the new login. A hit
    # must commit (even on the last retry), so returning False is intentional.
    if db.execute("""UPDATE ended_web_logins SET last_seen_at=max(last_seen_at,?)
                     WHERE sid_hash=?""", (now, sid_hash)).rowcount:
        return False
    # The IdP lifetime slides. Never trust an arbitrarily old authentication
    # after its end marker might have been collected. iat is NOT auth_time.
    return -CLOCK_SKEW * 1000 <= now - auth_time * 1000 < LIFETIME * 1000


def end_login(db, sid_hash, now):
    """Caller holds BEGIN IMMEDIATE and resolved sid_hash from its own active login."""
    db.execute("""INSERT INTO ended_web_logins VALUES(?,?)
                  ON CONFLICT(sid_hash) DO UPDATE SET last_seen_at=max(last_seen_at,excluded.last_seen_at)""",
               (sid_hash, now))
    # Token hashes are unique across the two apps. Only a web login with the
    # matching scope can name a token here, never an account or CLI wildcard.
    db.execute("""DELETE FROM login_sessions_v2 WHERE token_hash IN (
                  SELECT w.session_key FROM web_logins w JOIN identity_session_scopes s
                    ON s.token_hash=w.session_key AND s.app_id=w.app_id
                  WHERE w.sid_hash=? AND w.app_id IN ('amax','mission'))""", (sid_hash,))
    db.execute("""DELETE FROM identity_session_scopes WHERE (app_id,token_hash) IN (
                  SELECT app_id,session_key FROM web_logins
                  WHERE sid_hash=? AND app_id IN ('amax','mission'))""", (sid_hash,))
    db.execute('DELETE FROM web_logins WHERE sid_hash=?', (sid_hash,))


def prune(db, now):
    # Use the live business expiry, not the initial one. Remove an expired
    # linked token before its link, so a concurrent UPDATE cannot revive it.
    db.execute("""DELETE FROM login_sessions_v2 WHERE expires_at<=? AND token_hash IN (
                  SELECT w.session_key FROM web_logins w JOIN identity_session_scopes s
                    ON s.token_hash=w.session_key AND s.app_id=w.app_id
                  WHERE w.app_id IN ('amax','mission'))""", (now,))
    db.execute("""DELETE FROM web_logins WHERE expires_at<=? OR (
                  app_id!='www' AND NOT EXISTS (
                  SELECT 1 FROM login_sessions_v2 l JOIN identity_session_scopes s USING(token_hash)
                  WHERE l.token_hash=web_logins.session_key AND s.app_id=web_logins.app_id))""", (now,))
    db.execute('DELETE FROM ended_web_logins WHERE last_seen_at<=?', (now - (LIFETIME + CLOCK_SKEW) * 1000,))
