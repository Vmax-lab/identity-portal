"""Tail authorization. Only the permanent person -> number mapping lives here.

Headscale is authoritative for device and enrollment-key tags. Audit records
are evidence for an operator and first-import rollback, never a read model.
"""
from contextlib import contextmanager
import fcntl
import os
import re
import sqlite3

from .policy import is_owner

OWNER = 'tag:owner'
LAB = 'tag:lab'
UNASSIGNED = 'tag:unassigned'  # Headscale 0.29 cannot accept an empty tag set.
INFRA = {'tag:gateway', 'tag:device', 'tag:server'}
PERSON = re.compile(r'tag:p(?:0[1-9]|[1-9][0-9])')
UNAVAILABLE = '暂时读不到设备归属，请稍后再试。'
UNCERTAIN = '结果没确认，请刷新。'


class NetworkError(Exception):
    pass


def numeric(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', value) or int(value) >= 2**64:
        raise ValueError('请选择列表中的对象。')
    return value


def identity(member):
    return member.get('attributes', {}).get('portal', {}).get('id')


def native_user(record):
    owner = record.get('user') or {}
    if not owner or owner.get('name') == 'tagged-devices':
        owner = (record.get('preAuthKey') or {}).get('user') or {}
    return owner


def native_id(member):
    value = member.get('attributes', {}).get('portal', {}).get('headscale_user_id')
    return str(value) if value else None


def tags(record):
    values = record.get('tags', record.get('aclTags'))
    if values is None:
        return set()
    if not isinstance(values, list) or not all(isinstance(t, str) and t.startswith('tag:') for t in values):
        raise NetworkError(UNAVAILABLE)
    return set(values)


def protected(record, config):
    return (bool(tags(record) & INFRA) or bool(record.get('approvedRoutes')) or
            str(record['id']) in {str(i) for i in config.get('protected_node_ids', [])})


def owner_tag(values):
    # During the add-only migration the personal tag is already authoritative
    # in the portal, even though owner access still exists on the wire.
    personal = [t for t in values if PERSON.fullmatch(t)]
    if personal:
        return personal[0] if len(personal) == 1 else None
    return OWNER if OWNER in values else None


def belongs(record, member, slots):
    values = tags(record)
    if not values:  # Legacy enrollment only. Never claim a device by a name.
        return bool(native_id(member) and native_id(member) == str(native_user(record).get('id')))
    tag = owner_tag(values)
    if tag == OWNER:
        return is_owner(member)
    return bool(tag and slots and slots.get(identity(member)) == tag)


def list_records(api, path):
    field = {'node': 'nodes', 'preauthkey': 'preAuthKeys'}[path]
    result = api.call('GET', path)
    records = result.get(field) if isinstance(result, dict) else None
    if not isinstance(records, list):
        raise NetworkError('网络服务暂时不可用，请稍后再试。')
    ids = set()
    for item in records:
        if not isinstance(item, dict):
            raise NetworkError(UNAVAILABLE)
        try:
            number = numeric(str(item.get('id')))
        except ValueError as error:
            raise NetworkError(UNAVAILABLE) from error
        if number in ids:
            raise NetworkError(UNAVAILABLE)
        ids.add(number)
        tags(item)
    return records


def get_node(api, node_id):
    result = api.call('GET', 'node/' + numeric(node_id))
    if not isinstance(result, dict) or 'node' not in result:
        raise NetworkError(UNAVAILABLE)
    node = result['node']
    if node is None:
        return None
    if not isinstance(node, dict) or str(node.get('id')) != node_id:
        raise NetworkError(UNAVAILABLE)
    tags(node)
    return node


@contextmanager
def network_writer(store):
    """The first-import CLI runs outside the web worker's Directory RLock."""
    try:
        fd = os.open(os.path.realpath(store.path) + '.tail.lock', os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise NetworkError(UNAVAILABLE) from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise NetworkError('设备归属正在更新，请稍后再试。') from exc
        yield
    finally:
        os.close(fd)


def read_slots(db):
    return {member: f'tag:p{number:02d}' for member, number in
            db.execute('SELECT member_id,number FROM network_members ORDER BY number')}


def load_slots(store):
    try:
        with store.connect() as db:
            return read_slots(db)
    except sqlite3.Error as exc:
        raise NetworkError(UNAVAILABLE) from exc


def allocate(db, members, records, *, apply):
    """Must run inside BEGIN IMMEDIATE on writes. Retired rows never move."""
    slots = read_slots(db)
    high = db.execute("SELECT seq FROM sqlite_sequence WHERE name='network_members'").fetchone()
    # An old backup or a manually assigned tag must not hand someone else's
    # live devices or unused join codes to the next user.
    last = max([high[0] if high else 0] +
               [int(t[-2:]) for r in records for t in tags(r) if PERSON.fullmatch(t)])
    for member in members:
        member_id = identity(member)
        if is_owner(member) or member_id in slots:
            continue
        last += 1
        if last > 99:
            raise ValueError('个人设备编号已用完，请联系所有者。')
        if apply:
            db.execute('INSERT INTO network_members(number,member_id) VALUES(?,?)', (last, member_id))
        slots[member_id] = f'tag:p{last:02d}'
    return slots


def person_tag(store, api, member):
    slots = load_slots(store)
    if member is None:
        return None
    if is_owner(member):
        return OWNER
    if identity(member) not in slots:
        records = list_records(api, 'node') + list_records(api, 'preauthkey')
        try:
            with store.connect(write=True) as db:
                slots = allocate(db, [member], records, apply=True)
        except sqlite3.Error as exc:
            raise NetworkError(UNAVAILABLE) from exc
    return slots[identity(member)]


def proposed(node, person, lab, config):
    values = tags(node)
    if protected(node, config):
        if person:
            raise ValueError('基础设施只能更改 lab 共用设置。')
        result = values - {LAB, UNASSIGNED}
    else:
        result = {t for t in values if not PERSON.fullmatch(t)} - {OWNER, LAB, UNASSIGNED}
        if person:
            result.add(person)
    if lab:
        result.add(LAB)
    if not values and not result:
        return set()  # Do not convert an untagged native device on a no-op save.
    return result or {UNASSIGNED}


def set_tags(api, node_id, expected):
    """Never retry a mutation. A successful POST and an exact readback are both required."""
    path = 'node/' + numeric(node_id) + '/tags'
    if not expected:
        raise ValueError('必须保留至少一个设备标签。')
    error = None
    try:
        api.call('POST', path, {'tags': sorted(expected)})
    except NetworkError as exc:
        error = exc
    try:
        current = get_node(api, node_id)
    except NetworkError as exc:
        raise NetworkError(UNCERTAIN) from exc
    if error or not current or tags(current) != set(expected):
        raise NetworkError(UNCERTAIN) from error
