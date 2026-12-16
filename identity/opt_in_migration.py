"""One-off step before media and devices become opt-in: keep every existing member's current access.

Run once inside the new portal image *before* switching traffic to it:
    python -m identity.opt_in_migration
Older releases only look for "deny", so the added "allow" grants change nothing until the switch.
Grants carry no revision, so media provisioning does not restart. Safe to repeat.
"""
import json
import os
from pathlib import Path

from .directory import Directory
from .policy import OPT_IN, utc_now
from .projection import request_refresh


def migrate(directory):
    changed = 0
    for user in directory.users():
        portal = user.get('attributes', {}).get('portal', {})
        missing = sorted(app for app in OPT_IN if app not in portal.get('grants', {}))
        if not portal.get('id') or not missing:
            continue
        def grant(attrs, missing=missing):
            grants = attrs.setdefault('grants', {})
            for app in missing:
                grants.setdefault(app, {'state': 'allow', 'actor': 'migration', 'updated_at': utc_now()})
        directory.update_portal(user['pk'], grant)
        changed += 1
    return changed


if __name__ == '__main__':
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'].rstrip('/'), config['directory_token'])
    print(f'opt-in grants added for {migrate(directory)} members')
    if not request_refresh(config.get('projection')):
        print('Directory saved. Waiting for publisher.')
