"""Single collector for password-free business account views."""
from contextlib import closing
import fcntl
import json
import logging
import os
from pathlib import Path
import signal
import sqlite3
import threading
import time
from .directory import Directory
from .projection import PUBLISH_INTERVAL, SCHEMA, refresh


def collect(path, directory, through):
    # Requests arriving after the cutoff need a new directory read, even if
    # they arrived while an earlier read or SQLite write was blocked.
    started = time.time()
    refresh(path, directory.users(), directory.applications(), collected_at=started,
            through=through, media_key=directory.token)


def serve(path, directory, stopping, *, interval=PUBLISH_INTERVAL, poll=0.2):
    with open(str(path)+'.publisher.lock', 'a') as lock, closing(sqlite3.connect(path, timeout=1)) as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.chmod(path, 0o660)
        db.executescript(SCHEMA)
        due = 0
        while not stopping.is_set():
            try:
                through = db.execute('SELECT coalesce(max(id),0) FROM projection_requests').fetchone()[0]
                if through or time.monotonic() >= due:
                    collect(path, directory, through)
                    due = time.monotonic() + interval
                    continue
            except Exception:
                logging.error('Directory refresh failed. Previous snapshot will expire.')
                stopping.wait(2)
                continue
            stopping.wait(poll)


def main():
    os.umask(0o007)
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
    stopping = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stopping.set())
    serve(config['projection'], directory, stopping)


if __name__ == '__main__':
    main()
