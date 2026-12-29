"""Preview obsolete pilipala grants. Pass --apply to remove just those records."""
import argparse
import json
import os
from pathlib import Path

from .directory import Directory


def clean(directory, *, apply=False):
    count = 0
    for user in directory.users():
        attrs = user.get('attributes', {}).get('portal', {})
        grants = attrs.get('grants') or {}
        if not attrs.get('id') or attrs.get('legacy_media') or 'media' not in grants:
            continue
        if apply:
            def remove(current):
                # Keep current provisioning, roles, other services and unrelated attributes.
                if current.get('id') != attrs['id'] or current.get('legacy_media'):
                    raise RuntimeError('成员身份已变化，请重新预览。')
                if (current.get('grants') or {}).get('media') != grants['media']:
                    raise RuntimeError('旧记录已变化，请重新预览。')
                del current['grants']['media']

            directory.update_portal(user['pk'], remove)
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description='预览旧 pilipala 授权记录。跳过独立管理员。')
    parser.add_argument('--apply', action='store_true', help='移除旧授权记录。保留账号、同步状态和其他字段。')
    args = parser.parse_args()
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
    count = clean(directory, apply=args.apply)
    print(('已清理' if args.apply else '仅预览，可清理') + f' {count} 条旧 pilipala 授权记录。')


if __name__ == '__main__':
    main()
