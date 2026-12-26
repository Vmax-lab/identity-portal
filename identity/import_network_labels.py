"""Two-phase Tail enrollment migration. Dry-run unless --apply is explicit."""
import argparse
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import sqlite3

from .directory import Directory, DirectoryError
from .network import Headscale, eligible_members
from .network_tags import (INFRA, LAB, OWNER, UNASSIGNED, NetworkError, allocate, get_node,
                           identity, list_records, network_writer, numeric, protected, set_tags, tags)
from .policy import is_owner
from .store import Store


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def validate(rows, owners, members, nodes):
    if not isinstance(rows, list) or not rows or not isinstance(owners, dict):
        raise ValueError('需要非空的设备数组和可选的用户名对照表。')
    result = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) - {'id', 'username', 'owner', 'lab', 'name'}
                or len(row.keys() & {'username', 'owner'}) != 1 or type(row.get('lab')) is not bool):
            raise ValueError('清单只接受设备编号、用户名、共用状态和可选的设备名。')
        key = numeric(str(row.get('id')))
        if key in result or key not in nodes:
            raise ValueError(f'设备 #{key} 不存在或编号重复。')
        node = nodes[key]
        if 'name' in row and (not row['name'] or row['name'] != (node.get('givenName') or node.get('name'))):
            raise ValueError(f'设备 #{key} 的名称已变化。')
        login = row.get('username', row.get('owner'))
        member = None
        if login not in (None, ''):
            if not isinstance(login, str):
                raise ValueError(f'设备 #{key} 需要登录名。')
            if 'owner' in row and owners:
                login = owners.get(login)
            matches = [m for m in members if m.get('username') == login and login]
            if len(matches) != 1:
                raise ValueError(f'设备 #{key} 未匹配到唯一启用的登录名，请核对 --owners。')
            member = matches[0]
        elif not row['lab']:
            raise ValueError(f'设备 #{key} 既无归属也不共用，不能导入。')
        result[key] = (member, row['lab'])
    return result


def history(db, key):
    """A manual action permanently supersedes the seed list, including manual clears."""
    plan, last = None, None
    for row in db.execute("SELECT actor, operation, detail FROM audit WHERE target=? "
                          "AND operation LIKE 'network.node.%' ORDER BY id", (key,)):
        if row['operation'] == 'network.node.rename' and not plan:
            continue
        if row['actor'] != 'tail-import' or row['operation'] not in ('network.node.plan', 'network.node.import'):
            return None, 'manual'
        if row['operation'] == 'network.node.plan':
            plan = json.loads(row['detail'])
        else:
            last = json.loads(row['detail'])['phase']
    return plan, last


def prepare(db, api, nodes, rows, args, baseline):
    todo = {}
    for key, (member, lab) in rows.items():
        if args.node and key != args.node:
            continue
        node = nodes[key]
        current = tags(node)
        plan, last = history(db, key)
        reason = ''
        if last == 'manual':
            reason = '有人工操作或未确认记录'
        elif member and protected(node, api.config):
            reason = '基础设施不能改归属'
        elif not plan and args.phase != 'add':
            reason = '没有首次添加记录'
        elif not plan and baseline is not None and baseline.get(key) != current:
            reason = '与指定快照的标签不同'
        elif not plan and (current - (INFRA | {OWNER})):
            reason = '已有其他标签'
        elif not (plan['before'] if plan else current) and not args.allow_untagged:
            reason = '原来没有标签，需单台确认不可精确退回'
        elif plan and (plan['name'] != (node.get('givenName') or node.get('name'))
                       or plan['created_at'] != node.get('createdAt')
                       or plan['member_id'] != (identity(member) if member else None) or plan['lab'] != lab):
            reason = '设备或清单已变'
        elif plan and last and current != set(plan[last]):
            reason = '现状与上次核对结果不同'
        elif plan and not last and current not in (set(plan['before']), set(plan['add'])):
            reason = '中断后的现状不符'
        elif args.phase == 'add' and last in ('cutover', 'rollback'):
            reason = '已经切换或回退'
        elif args.phase == 'cutover' and last not in ('add', 'cutover'):
            reason = '尚未确认第一步'
        if reason:
            print(f'#{key} 跳过，{reason}')
            continue
        todo[key] = (member, lab, current, plan, last)

    people = [member for member, *_ in todo.values() if member]
    records = list(nodes.values()) + list_records(api, 'preauthkey') if people else []
    slots = allocate(db, people, records, apply=args.apply)
    changes = {}
    for key, (member, lab, current, plan, last) in todo.items():
        node = nodes[key]
        before = set(plan['before']) if plan else current
        added = before.copy()
        if member:
            added.add(OWNER if is_owner(member) else slots[identity(member)])
        if lab:
            added.add(LAB)
        final = added - {OWNER} if member and not is_owner(member) else added
        proposed = {'name': node.get('givenName') or node.get('name'), 'created_at': node.get('createdAt'),
                    'member_id': identity(member) if member else None, 'lab': lab, 'before': sorted(before),
                    'add': sorted(added), 'cutover': sorted(final), 'rollback': sorted(before or {UNASSIGNED})}
        if plan and plan != proposed:
            raise ValueError(f'设备 #{key} 原始编号映射已变，请人工核对。')
        destination = set(proposed[args.phase])
        if last == args.phase and current == destination:
            print(f'#{key} 已核对，无需再写')
            continue
        print(f'#{key} {sorted(current)} -> {sorted(destination)}')
        if not before:
            print('原来无标签。退回只能去掉新增权限，恢复原生用户需按官方流程重新认证。')
        changes[key] = (proposed, current, destination, plan is None)
    return changes


def run(args, config, directory, api):
    rows = load_json(args.source)
    owners = load_json(args.owners) if args.owners else {}
    if args.node and isinstance(rows, list):
        rows = [r for r in rows if isinstance(r, dict) and str(r.get('id')) == args.node]
        if not rows:
            raise ValueError('指定的设备不在清单。')
    baseline = None
    if args.baseline:
        snapshot = load_json(args.baseline)
        baseline = {numeric(str(n['id'])): tags(n) for n in snapshot if 'tags' in n}
        if len(baseline) != len(snapshot):
            raise ValueError('设备快照有重复或缺失标签。')
    path = Path(config['database']).resolve(strict=True)
    store = Store(path, initialize=False)
    print(('执行' if args.apply else '预览') + ' ' + args.phase)
    with network_writer(store) if args.apply else nullcontext():
        nodes = {str(n['id']): n for n in list_records(api, 'node')}
        selected = validate(rows, owners, eligible_members(directory), nodes)
        mode = 'rw' if args.apply else 'ro'
        with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE' if args.apply else 'BEGIN')
            changes = prepare(db, api, nodes, selected, args, baseline)
        if not args.apply:
            print('没有写入。核对后加 --apply 执行。')
            return
        for key, (plan, current, destination, fresh) in changes.items():
            live = get_node(api, key)
            if (not live or tags(live) != current or live.get('createdAt') != plan['created_at']
                    or (live.get('givenName') or live.get('name')) != plan['name']
                    or (protected(live, api.config) and plan['member_id'])):
                raise ValueError(f'设备 #{key} 已变化，未写入，请重新预览。')
            if fresh:
                store.audit('tail-import', 'network.node.plan', key, plan)
            detail = {'name': plan['name'], 'phase': args.phase, 'before': sorted(current),
                      'after': sorted(destination)}
            if current != destination:
                try:
                    set_tags(api, key, destination)
                except NetworkError as exc:
                    store.audit('tail-import', 'network.node.unconfirmed', key, detail)
                    raise NetworkError(f'设备 #{key} 结果没确认，请刷新。后续未执行。') from exc
            store.audit('tail-import', 'network.node.import', key, detail)
            print(f'#{key} 已核对')


def main(argv=None, *, config=None, directory=None, api=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='private enrollment list (JSON)')
    parser.add_argument('--baseline', help='only seed devices whose tags match this private node snapshot')
    parser.add_argument('--owners', help='private explicit owner value to login name mapping (JSON)')
    parser.add_argument('--phase', choices=['add', 'cutover', 'rollback'], default='add')
    parser.add_argument('--node', type=numeric, help='restrict writes to one listed device')
    parser.add_argument('--allow-untagged', action='store_true', help='acknowledge non-exact native rollback')
    parser.add_argument('--apply', action='store_true', help='write after verifying the full list')
    args = parser.parse_args(argv)
    if args.allow_untagged and not args.node:
        parser.error('--allow-untagged 仅限指定 --node 的单台操作。')
    try:
        if config is None:
            config = load_json(os.environ['PORTAL_CONFIG'])
        directory = directory or Directory(config.get('directory_url') or config['identity_url'], config['directory_token'])
        api = api or Headscale(config['headscale'])
        run(args, config, directory, api)
    except (DirectoryError, NetworkError, ValueError) as exc:
        parser.error(str(exc))
    except (KeyError, OSError, sqlite3.Error, TypeError):
        parser.error('请核对私有清单、配置和已初始化的主站数据库。')


if __name__ == '__main__':
    main()
