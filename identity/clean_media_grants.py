"""Preview obsolete pilipala grants and flags. Write only with --apply."""
import argparse
import json
import os
from pathlib import Path

from .directory import Directory


def clean(directory, *, apply=False):
    grants = people = 0
    missing = object()

    def obsolete(attrs):
        return (attrs.get('grants') or {}).get('media', missing), attrs.get('legacy_media', missing)

    for user in directory.users():
        attrs = user.get('attributes', {}).get('portal', {})
        grant, flag = obsolete(attrs)
        if not attrs.get('id') or (grant is missing and flag is missing):
            continue
        if apply:
            def remove(current):
                if current.get('id') != attrs['id']:
                    raise RuntimeError('成员身份已变化，请重新预览。')
                if obsolete(current) != (grant, flag):
                    raise RuntimeError('旧记录已变化，请重新预览。')
                if grant is not missing:
                    del current['grants']['media']
                current.pop('legacy_media', None)

            directory.update_portal(user['pk'], remove)
        grants += grant is not missing
        people += flag is not missing
    return grants, people


def main():
    parser = argparse.ArgumentParser(description='预览旧 pilipala 授权和账号标记。')
    parser.add_argument('--apply', action='store_true', help='清理旧授权和标记，保留账号、同步状态和其他字段。')
    args = parser.parse_args()
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
    grants, people = clean(directory, apply=args.apply)
    print(('已清理' if args.apply else '仅预览，可清理') + f' {grants} 条旧 pilipala 授权记录。')
    print(f'旧账号标记涉及 {people} 人。')


if __name__ == '__main__':
    main()
