"""One-off: accounts named 届-导师-姓名 by the first real-name release go back to just 姓名. Safe to repeat.

python -m identity.realname_display_migration
"""
import json
import os
from pathlib import Path

from .directory import Directory
from .projection import request_refresh


def migrate(directory):
    changed = 0
    for user in directory.users():
        realname = user.get('attributes', {}).get('portal', {}).get('realname') or {}
        if realname.get('name') and user.get('name') != realname['name']:
            directory.call('PATCH', f"core/users/{user['pk']}/", data={'name': realname['name']})
            changed += 1
    return changed


if __name__ == '__main__':
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'].rstrip('/'), config['directory_token'])
    print(f'display names reset for {migrate(directory)} members')
    if not request_refresh(config.get('projection')):
        print('Directory saved. Waiting for publisher.')
