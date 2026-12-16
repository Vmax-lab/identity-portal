"""Pre-cutover inventory for the operator's private interactive terminal. GET only."""
import json
import os
from pathlib import Path
import sys

from .directory import Directory
from .policy import can_manage, can_manage_network, is_owner


def inventory(users, *, owner_only=False):
    for user in users:
        attrs = user.get('attributes', {}).get('portal', {})
        if attrs.get('amax_role') != 'admin':
            continue
        inherited = bool(user.get('is_active') and attrs.get('id'))
        owner = is_owner(user)
        rights = [
            ('成员/账号、媒体等入口、邀请及目录', inherited, can_manage(user, owner_only=owner_only)),
            ('任免计算管理员', inherited, owner),
            ('组网资格、全网设备和接入码', inherited, can_manage_network(user, owner_only=owner_only)),
            ('生成恢复链接', owner, owner),
        ]
        current = [name for name, before, _ in rights if before]
        lost = [name for name, before, after in rights if before and not after]
        yield {'业务ID': attrs.get('id'), 'owner': owner, '当前': current, '切换后失去': lost}


def main():
    if not sys.stdout.isatty():
        raise SystemExit('仅限私有交互终端，请勿将名单输出到文件或日志。')
    config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    directory = Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
    users = directory.pages('core/users/')
    print('启用且有业务 ID 的所有者人数', sum(map(is_owner, users)))
    print('仅列管理权限。非所有者切换后即使获得授权，也只能修改普通成员的资格，不能操作管理员账号。')
    for row in inventory(users, owner_only=config.get('owner_only', False) is not False):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == '__main__':
    main()
