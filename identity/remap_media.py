"""Clear eligible viewers' external IDs during a stopped media sync, or restore a backup."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path

from .directory import Directory, DirectoryError
from .policy import desired_decision


def save(path, rows):
    # Never replace an earlier cutover backup. Make the complete plan durable before the first PATCH.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as output:
        json.dump(rows, output)
        output.flush()
        os.fsync(output.fileno())
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def remap(directory, *, apply=False, backup=None, restore=None):
    # The entrance may be closed for maintenance. Evaluate the same membership rules as the worker.
    app, = [app for app in directory.applications() if app['id'] == 'media']
    app = {**app, 'enabled': True}
    users = {user['pk']: user for user in directory.users()}
    if restore:
        targets = json.loads(restore.read_text())
        if not isinstance(targets, list) or not targets:
            raise ValueError('备份为空或格式错误。')
    else:
        targets = [dict(pk=pk, id=user['attributes']['portal']['id'], external_id=None)
                   for pk, user in users.items() if desired_decision(user, app)['allowed']]

    def validate(value):
        if value is not None and (not isinstance(value, str) or not value.isalnum() or len(value) > 64):
            raise ValueError('外部编号异常。')
        return value

    def mapping(user, attrs):
        if not desired_decision({**user, 'attributes': {'portal': attrs}}, app)['allowed']:
            raise ValueError('成员资格变化，请重新核对。')
        return attrs.get('provisioning', {}).get('media', {}).get('external_id')

    plan = []
    seen = set()
    for target in targets:
        pk, identity, new = target['pk'], target['id'], target['external_id']
        if type(pk) is not int or pk in seen or pk not in users:
            raise ValueError('备份中的成员或外部编号异常。')
        seen.add(pk)
        user = users[pk]
        attrs = user['attributes']['portal']
        if attrs['id'] != identity:
            raise ValueError('成员身份变化。')
        old = mapping(user, attrs)
        if validate(old) != validate(new):
            plan.append((dict(pk=pk, id=identity, external_id=old), new))

    if apply and plan:
        if backup:
            save(backup, [before for before, _ in plan])
        elif not restore or any(before['external_id'] for before, _ in plan):
            raise ValueError('清除或替换已有编号前须指定新的 --backup 文件。')

        for before, new in plan:
            pk = before['pk']

            def update(current):
                if current.get('id') != before['id'] or mapping(users[pk], current) != before['external_id']:
                    raise ValueError('映射变化，请重新核对。')
                media = current['provisioning']['media']
                if new is None:
                    media.pop('external_id')
                else:
                    media['external_id'] = new

            directory.update_portal(pk, update)
    return len(plan)


def main():
    parser = argparse.ArgumentParser(description='暂停两个媒体同步器后清除或还原有观看资格的成员的外部编号。')
    parser.add_argument('--backup', type=Path, help='写入前自动备份到该新文件。清除时默认为门户数据库所在目录。')
    parser.add_argument('--restore', type=Path, help='从指定备份恢复编号。')
    parser.add_argument('--apply', action='store_true', help='执行变更。默认只预览数量。')
    args = parser.parse_args()
    try:
        config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
        directory = Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
        if args.apply and not args.restore and not args.backup:
            name = datetime.now(UTC).strftime('media-remap-%Y%m%dT%H%M%S%fZ.json')
            args.backup = Path(config['database']).with_name(name)
            print(f'如有变更，将先备份至门户数据库目录下的 {name}。', flush=True)
        count = remap(directory, **vars(args))
    except (DirectoryError, OSError, ValueError, KeyError, TypeError):
        parser.exit(1, '已停止。请检查配置、成员资格及映射。清除或替换已有编号需新备份路径。部分写入请用原备份核对。\n')
    print(('已处理' if args.apply else '仅预览，待处理') + f' {count} 条外部编号。')


if __name__ == '__main__':
    main()
