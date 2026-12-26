"""Headscale self-service enrollment and delegated network administration."""
from datetime import datetime, timedelta, timezone
from functools import wraps
from math import ceil
import re
import requests
from flask import abort, flash, g, jsonify, redirect, render_template, request
from .policy import desired_decision, is_owner
from .network_tags import (LAB, OWNER, PERSON, UNASSIGNED, UNAVAILABLE, NetworkError,
                           belongs, get_node, identity, list_records, load_slots, native_id,
                           network_writer, numeric, owner_tag, person_tag,
                           protected, proposed, set_tags, tags)


class Headscale:
    def __init__(self, config):
        self.config = config
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers['Authorization'] = 'Bearer '+config['api_key']

    def call(self, method, path, data=None):
        try:
            response = self.http.request(method, self.config['url'].rstrip('/')+'/api/v1/'+path,
                                         json=data, timeout=12, allow_redirects=False)
            if method == 'GET' and re.fullmatch(r'node/[0-9]+', path) and response.status_code == 404:
                return {'node': None}
            if 300 <= response.status_code < 400:
                raise NetworkError(UNAVAILABLE)
            response.raise_for_status()
            return response.json() if response.content else {}
        except (requests.RequestException, ValueError) as exc:
            if method == 'POST' and path == 'user' and isinstance(exc, requests.HTTPError):
                try:
                    reason = str(response.json().get('message', ''))
                except ValueError:
                    reason = ''
                if response.status_code == 400 or 'username' in reason:
                    message = '网络服务不接受这个用户名。'
                    if 'start' in reason:
                        message = '网络用户名必须以字母开头，不能以数字开头。'
                    elif 'at least 2' in reason:
                        message = '网络用户名至少需要两个字符。'
                    elif 'invalid character' in reason:
                        message = '网络用户名包含不支持的字符。'
                    elif 'more than one' in reason:
                        message = '网络用户名不能包含多个 @。'
                    raise ValueError(message+'请联系所有者手动关联已有的网络用户。') from exc
            message = '网络管理暂时无法连接，请稍后查看。' if method == 'GET' else '操作结果尚未确认，请先刷新列表核对，不要重复提交。'
            raise NetworkError(message) from exc


def moment(value):
    # Headscale uses the zero time (year 1) for "never".
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc) if stamp.year > 1 else None


def ago(stamp, now):
    seconds = (now-stamp).total_seconds()
    for size, unit in ((86400, '天'), (3600, '小时'), (60, '分钟')):
        if seconds >= size:
            return f'{int(seconds//size)} {unit}前'
    return '刚刚'


def tag_labels(values):
    labels = {OWNER: '所有者设备', LAB: 'lab 共用', 'tag:server': '服务器',
              'tag:device': '基础设施', 'tag:gateway': '网关', UNASSIGNED: '未分配'}
    return ['个人设备' if PERSON.fullmatch(t) else labels.get(t, '其他权限') for t in sorted(values)]


def eligible_members(directory):
    return [m for m in directory.users() if m.get('is_active') and identity(m)]


def choices(members):
    return [{'id': identity(m), 'name': m['name'], 'username': m['username'], 'owner': is_owner(m)}
            for m in members]


def _format_nodes(raw_nodes, config, *, members=(), slots=None, now=None):
    now = datetime.now(timezone.utc) if now is None else now
    nodes = []
    for raw in sorted(raw_nodes, key=lambda n: int(n['id']), reverse=True):
        # Never copy node keys, enrollment records, or the *former* owner's information.
        node = {k: raw.get(k) for k in ('givenName', 'name', 'ipAddresses', 'online', 'expiry', 'lastSeen')}
        values = tags(raw)
        expiry, seen = moment(node['expiry']), moment(node['lastSeen'])
        ips = node['ipAddresses'] or []
        assigned = [m for m in members if belongs(raw, m, slots)]
        member = assigned[0] if len(assigned) == 1 else None
        fixed = protected(raw, config)
        has_owner = owner_tag(values) is not None
        unassigned = not values or values == {UNASSIGNED}
        node.update(id=str(raw['id']), label=node['givenName'] or node['name'],
                    tags=sorted(values), labels=tag_labels(values), lab=LAB in values,
                    member_id=identity(member) if member and not fixed and values else None,
                    owner_missing=slots is not None and not fixed and has_owner and member is None,
                    ownerName=('基础设施' if fixed else member['name'] if member else
                               '归属待核对' if has_owner else '未分配'),
                    protected=fixed, unassigned=unassigned,
                    state='exp' if expiry and expiry <= now else 'on' if node['online'] else 'off',
                    expires=expiry and expiry.isoformat(), seen=seen and ago(seen, now),
                    ipv4=next((ip for ip in ips if ':' not in ip), None),
                    ipv6=next((ip for ip in ips if ':' in ip), None))
        nodes.append(node)
    return nodes


def _format_unused_keys(raw_keys, *, members=(), slots=None, now=None):
    now = datetime.now(timezone.utc) if now is None else now
    unused = []
    for key in raw_keys:
        expires = moment(key.get('expiration'))
        if not key.get('used') and (expires is None or expires > now):
            owners = [m for m in members if belongs(key, m, slots)]
            values = tags(key)
            unused.append({'id': str(key['id']), 'reusable': key.get('reusable'),
                           'user': {'name': owners[0]['name']} if len(owners) == 1 else None,
                           'labels': tag_labels(values), 'lab': LAB in values,
                           'minutes': expires and ceil((expires-now).total_seconds()/60)})
    return unused


def personal(node, member, slots, config):
    return LAB not in tags(node) and not protected(node, config) and belongs(node, member, slots)


def personal_key(key, member, slots):
    # Key IDs and node IDs are independent namespaces.
    return LAB not in tags(key) and belongs(key, member, slots)


def has_identity(member, slots):
    return native_id(member) or is_owner(member) or identity(member) in slots


def member_network_summary(app, member):
    """An unavailable directory, mapping or network must not look like a count of zero."""
    summary = {'state': 'unavailable', 'message': '暂时读不到', 'headscale_user_id': native_id(member),
               'nodes': None, 'keys': None, 'online': None, 'offline': None, 'revoked': None, 'total': None,
               'manage_url': '/manage/network'}
    api = app.extensions.get('headscale')
    try:
        slots = load_slots(app.extensions['workflow'])
        if not has_identity(member, slots):
            return {**summary, 'state': 'unlinked', 'message': '未关联', 'nodes': [], 'keys': []}
        if api is None:
            return summary
        mine = [n for n in list_records(api, 'node') if personal(n, member, slots, api.config)]
        codes = [k for k in list_records(api, 'preauthkey') if belongs(k, member, slots)]
    except NetworkError:
        app.logger.warning('Member device summary unavailable')
        return summary
    nodes = _format_nodes(mine, api.config, members=[member], slots=slots)
    keys = _format_unused_keys(codes, members=[member], slots=slots)
    online = sum(n['state'] == 'on' for n in nodes)
    revoked = sum(n['state'] == 'exp' for n in nodes)
    return {**summary, 'state': 'ready' if nodes or keys else 'empty',
            'message': None if nodes or keys else '暂无设备', 'nodes': nodes, 'keys': keys,
            'online': online, 'offline': len(nodes) - online - revoked, 'revoked': revoked, 'total': len(nodes)}


def change_tags(api, node, expected, member_id, audit):
    node_id = str(node['id'])
    detail = {'name': node.get('givenName') or node.get('name'), 'member_id': member_id,
              'before': sorted(tags(node)), 'after': sorted(expected)}
    if tags(node) != expected:
        try:
            set_tags(api, node_id, expected)
        except NetworkError:
            audit('network.node.unconfirmed', node_id, detail)
            raise
    audit('network.node.labels', node_id, detail)


def expire_member_network(app, member, audit):
    store = app.extensions['workflow']
    api = app.extensions.get('headscale')
    with network_writer(store):
        slots = load_slots(store)
        # A shared owner tag cannot identify one departing account. It also
        # covers infrastructure. Revoke only individual or native assignments.
        if not native_id(member) and identity(member) not in slots:
            return []
        if api is None:
            raise NetworkError('网络接入尚未配置，无法撤销设备，请联系所有者。')
        keys = list_records(api, 'preauthkey')
        nodes = list_records(api, 'node')
        slot = slots.get(identity(member))
        if (any(slot in tags(r) and owner_tag(tags(r)) != slot for r in keys + nodes)
                or any(slot in tags(n) and protected(n, api.config) for n in nodes)):
            raise NetworkError('个人设备归属冲突，账号设置未更改。请联系网络管理员核对。')
        expired_keys = expired_nodes = 0
        shared = []
        try:
            for key in keys:
                # A legacy pre-v2 personal key could carry owner access even
                # when issued to an ordinary linked user. Retire it as well.
                legacy = (tags(key) == {OWNER} and native_id(member) and
                          str((key.get('user') or {}).get('id')) == native_id(member))
                if legacy or (owner_tag(tags(key)) != OWNER and belongs(key, member, slots)):
                    api.call('POST', 'preauthkey/expire', {'id': str(key['id'])})
                    expired_keys += 1
            for old in nodes:
                if owner_tag(tags(old)) == OWNER or not belongs(old, member, slots):
                    continue
                node_id = str(old['id'])
                node = get_node(api, node_id)
                if not node:
                    continue
                values = tags(node)
                if values != tags(old) or not belongs(node, member, slots):
                    raise NetworkError('设备归属已变化，请刷新列表。')
                if protected(node, api.config):
                    continue
                if slot in values:
                    # Expiry alone does not revoke tag-based permissions after a
                    # re-registration. Also drop temporary access during migration.
                    remaining = values - {slot, OWNER}
                    change_tags(api, node, remaining or {UNASSIGNED}, None, audit)
                if LAB in values:
                    shared.append(node.get('givenName') or node.get('name') or '#' + node_id)
                    continue
                api.call('POST', 'node/' + node_id + '/expire')
                expired_nodes += 1
        except NetworkError as exc:
            raise NetworkError(f'已确认撤销 {expired_keys} 个接入码和 {expired_nodes} 台设备。'
                               '其余结果未知，账号设置未更改。请联系网络管理员核对，勿重复提交。') from exc
        return shared


def install_network(app, authenticated, audit):
    config = app.extensions['portal_config'].get('headscale')
    if config:
        app.extensions['headscale'] = Headscale(config)

    store = app.extensions['workflow']
    directory = app.extensions['directory']

    def can_enroll():
        application = next((a for a in directory.applications() if a['id'] == 'network'), None)
        return desired_decision(g.user, application)['allowed']

    def access(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            g.network_admin = request.path.startswith('/manage/')
            if not g.network_viewer or (g.network_admin and not g.network_manager):
                abort(403)
            if not g.network_admin and request.path.startswith(('/network/new', '/network/key')) and not can_enroll():
                abort(403)
            if 'headscale' not in app.extensions:
                raise NetworkError('网络接入尚未启用，请联系管理员。')
            if request.method == 'POST':
                with network_writer(store):
                    return function(*args, **kwargs)
            return function(*args, **kwargs)
        return wrapped

    def selection():
        if 'tags' in request.form or 'group' in request.form:
            abort(403)
        if any(len(request.form.getlist(field)) != 1 for field in ('member_id', 'lab')):
            raise ValueError('请选择设备归属和共用设置。')
        member_id = request.form['member_id']
        if request.form['lab'] not in ('true', 'false'):
            raise ValueError('请选择是否设为 lab 共用。')
        lab = request.form['lab'] == 'true'
        if not member_id:
            return None, lab
        candidates = [m for m in eligible_members(directory) if identity(m) == member_id]
        if len(candidates) != 1:
            raise ValueError('请选择已启用的成员。')
        return candidates[0], lab

    def readable_slots():
        try:
            return load_slots(store)
        except NetworkError:
            app.logger.warning('Tail membership mapping unavailable')
            return None

    def api():
        return app.extensions['headscale']

    def base_path():
        return '/manage/network' if g.network_admin else '/network'

    def page_back_source(*, allow_referer=False):
        if g.get('network_admin'):
            return None
        return app.extensions['back_source'](allow_referer=allow_referer, prefixes=('/network',))

    def page_back_context(*, allow_referer=False):
        source = page_back_source(allow_referer=allow_referer)
        return app.extensions['back_context'](source) if source else {}

    def return_path(*, allow_referer=True):
        if g.get('network_admin'):
            return app.extensions['manage_return'](base_path())
        return app.extensions['with_from'](base_path(), page_back_source(allow_referer=allow_referer))

    @app.errorhandler(NetworkError)
    def error(exc):
        # Every NetworkError carries a fixed sentence written here; the Headscale reply stays in the chained cause (log).
        app.logger.warning('network failure on %s %s', request.method, request.path, exc_info=exc)
        if request.path.startswith(('/api/', '/internal/')):
            return jsonify(error=str(exc), unknown=request.method != 'GET'), 503
        problem = app.extensions['problem']
        if request.method == 'GET':
            return problem(503, '网络服务暂时不可用', str(exc), '重试', app.extensions['retry_path'](), ('回主站', '/'))
        if request.path.startswith(('/network', '/manage/network')):
            return problem(503, '设备操作结果未确认', str(exc), '回到设备列表核对', return_path())
        # Revoking a member's devices from the account pages: check where the change was made.
        return problem(503, '设备撤销结果未确认', str(exc), '回去核对', app.extensions['back_path'](), ('回主站', '/'))

    @app.get('/network')
    @app.get('/manage/network')
    @authenticated
    @access
    def network():
        slots = readable_slots()
        admin = g.network_admin
        can_issue = admin or can_enroll()
        source = list_records(api(), 'node')
        keys = list_records(api(), 'preauthkey') if can_issue else []
        members = eligible_members(directory) if admin else [g.user]
        extra = {'label_members': choices(members)} if admin else {}
        lab_nodes = []
        if not admin:
            lab = [n for n in source if LAB in tags(n)]
            lab_nodes = [{field: n[field] for field in ('label', 'ipv4', 'ipv6', 'state')}
                         for n in _format_nodes(lab, api().config)]
            source = [n for n in source if personal(n, g.user, slots, api().config)]
            keys = [k for k in keys if personal_key(k, g.user, slots)]
        nodes = _format_nodes(source, api().config, members=members, slots=slots)
        unused = _format_unused_keys(keys, members=members, slots=slots)
        return render_template('network.html', nodes=nodes, lab_nodes=lab_nodes, keys=unused,
                               manager=admin, can_enroll=can_issue, labels_available=slots is not None,
                               network_path=base_path(), server_url=api().config['server_url'],
                               **extra, **page_back_context())

    @app.post('/manage/network/labels')
    @authenticated
    @access
    def network_labels():
        node_id = numeric(request.form.get('id'))
        member, lab = selection()
        node = get_node(api(), node_id)
        if not node:
            raise ValueError('设备不存在，请刷新列表。')
        if member and protected(node, api().config):
            raise ValueError('基础设施只能更改 lab 共用设置。')
        tag = person_tag(store, api(), member)
        # A first allocation can require two more network reads. Re-read before
        # applying; never overwrite a concurrent edit observed during allocation.
        current = get_node(api(), node_id)
        if not current or tags(current) != tags(node):
            raise ValueError('设备归属已变化，请刷新列表。')
        expected = proposed(current, tag, lab, api().config)
        change_tags(api(), current, expected, identity(member) if member else None, audit)
        flash('设备归属和共用设置已更新。')
        return redirect(return_path())

    @app.get('/network/new')
    @app.get('/manage/network/new')
    @authenticated
    @access
    def network_new():
        load_slots(store)
        extra = {'label_members': choices(eligible_members(directory))} if g.network_admin else {}
        return render_template('network-new.html', groups=[], tags=[], manager=g.network_admin,
                               labels_available=True, network_path=base_path(), **extra,
                               **page_back_context(allow_referer=True))

    @app.post('/network/key')
    @app.post('/manage/network/key')
    @authenticated
    @access
    def network_key():
        if g.network_admin:
            member, lab = selection()
            if not (member or lab):
                raise ValueError('请选择归属成员或设为 lab 共用。')
            group = native_id(member) if member else None
        else:
            member, lab = g.user, False
            group = native_id(g.user)
            if not group:
                load_slots(store)
                users = api().call('GET', 'user').get('users', [])
                if any(u['name'] == g.user['username'] for u in users):
                    raise ValueError('已有同名网络用户，请联系所有者手动关联；不会自动认领其设备。')
                native = api().call('POST', 'user', {'name': g.user['username']})['user']
                group = str(native['id'])
                directory.update_portal(g.user['pk'], lambda attrs: attrs.update(headscale_user_id=group))
        tag = person_tag(store, api(), member)
        granted = ([tag] if tag else []) + ([LAB] if lab else [])
        system = request.form.get('os') if request.form.get('os') in ('unix', 'win', 'mobile') else 'unix'
        expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        body = {'reusable': False, 'ephemeral': False, 'expiration': expiry, 'aclTags': granted}
        if group:
            body['user'] = group
        result = api().call('POST', 'preauthkey', body)['preAuthKey']
        audit('network.key.create', str(result['id']), {'group': group, 'tags': granted, 'expires_at': expiry})
        # Response only: not in session, audit, URL or a second key database.
        return render_template('network-key.html', key=result['key'], expiry=expiry, os=system, manager=g.network_admin,
                               server=api().config['server_url'], network_path=base_path(),
                               **page_back_context(allow_referer=True))

    @app.post('/network/key/revoke')
    @app.post('/manage/network/key/revoke')
    @authenticated
    @access
    def network_key_revoke():
        key_id = numeric(request.form.get('id'))
        if not g.network_admin:
            key = next((k for k in list_records(api(), 'preauthkey') if str(k['id']) == key_id), None)
            if not key or not personal_key(key, g.user, readable_slots()):
                abort(403)
        api().call('POST', 'preauthkey/expire', {'id': key_id})
        audit('network.key.revoke', key_id, {})
        flash('接入码已撤销；已经接入的设备需在设备列表中单独处理。')
        return redirect(return_path())

    @app.post('/network/node')
    @app.post('/manage/network/node')
    @authenticated
    @access
    def network_node():
        node_id = numeric(request.form.get('id'))
        action = request.form.get('action')
        if action not in ('expire', 'delete', 'rename'):
            abort(400)
        name = request.form.get('name', '').strip().lower()
        if action == 'rename' and not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', name):
            raise ValueError('设备名只能用小写字母、数字和短横线，1–63 个字符。')
        if not g.network_admin:
            node = get_node(api(), node_id)
            if not node or not personal(node, g.user, readable_slots(), api().config):
                abort(403)
        else:
            # Network managers need no ownership check: this read only names the device in the operation log,
            # so a failed read never stops the action.
            try:
                node = api().call('GET', 'node/'+node_id)['node']
            except Exception as exc:
                app.logger.warning('device name lookup for node %s failed; logging without a name', node_id, exc_info=exc)
                node = {}
        if action == 'rename':
            api().call('POST', 'node/'+node_id+'/rename/'+name)
        else:
            api().call('DELETE' if action == 'delete' else 'POST', 'node/'+node_id+('' if action == 'delete' else '/expire'))
        # The operation log names the device (its new name for a rename); without a name it shows 设备 #id.
        label = name if action == 'rename' else isinstance(node, dict) and (node.get('givenName') or node.get('name'))
        audit('network.node.'+action, node_id, {'name': label} if label else {})
        flash({'delete': '设备已删除。', 'rename': '设备已改名。'}.get(action, '设备接入已撤销，重新加入需要再次授权。'))
        return redirect(return_path())

    @app.get('/api/network/summary')
    @authenticated
    def network_summary():
        if not g.network_viewer or 'headscale' not in app.extensions:
            return jsonify(online=None, total=None)
        try:
            slots = load_slots(store)
            nodes = [n for n in list_records(api(), 'node') if personal(n, g.user, slots, api().config)]
        except NetworkError:
            return jsonify(online=None, total=None)
        # Revoked devices stay listed on the device page, but the home card counts only devices that can still connect.
        now = datetime.now(timezone.utc)
        nodes = [n for n in nodes if (moment(n.get('expiry')) is None) or moment(n.get('expiry')) > now]
        return jsonify(online=sum(bool(n.get('online')) for n in nodes), total=len(nodes))
