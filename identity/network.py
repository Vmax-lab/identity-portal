"""Headscale self-service enrollment and delegated network administration."""
from datetime import datetime, timedelta, timezone
from functools import wraps
from math import ceil
import re
import requests
from flask import abort, flash, g, jsonify, redirect, render_template, request
from .policy import desired_decision


class NetworkError(Exception):
    pass


class Headscale:
    def __init__(self, config):
        self.config = config
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers['Authorization'] = 'Bearer '+config['api_key']

    def call(self, method, path, data=None):
        try:
            response = self.http.request(method, self.config['url'].rstrip('/')+'/api/v1/'+path,
                                         json=data, timeout=12)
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


def linked_user(member):
    identity = member.get('attributes', {}).get('portal', {}).get('headscale_user_id')
    return {'id': str(identity)} if identity else None


def native_user(record):
    owner = record.get('user') or {}
    # Tagged nodes use a pseudo-user; the enrollment key retains the real user.
    if not owner or owner.get('name') == 'tagged-devices':
        owner = (record.get('preAuthKey') or {}).get('user') or {}
    return owner


def belongs(record, user):
    return user is not None and str(native_user(record).get('id', '')) == str(user['id'])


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


def tag_labels(tags):
    return ['团队设备互访' if t == 'tag:owner' else t for t in tags or []]


def _format_nodes(raw_nodes, *, owners=None, now=None):
    owners = owners or {}
    now = datetime.now(timezone.utc) if now is None else now
    # Never copy device cryptographic keys (nodeKey) or join keys.
    nodes = [{**{k: n.get(k) for k in ('id', 'givenName', 'name', 'ipAddresses', 'online', 'tags', 'expiry', 'lastSeen')},
              'ownerId': native_user(n).get('id'),
              'ownerName': owners.get(str(native_user(n).get('id'))) or native_user(n).get('name') or '未关联'}
             for n in sorted(raw_nodes, key=lambda n: str(n.get('id', '')).zfill(20), reverse=True)]
    for node in nodes:
        expiry, seen = moment(node['expiry']), moment(node['lastSeen'])
        ips = node['ipAddresses'] or []
        node.update(label=node['givenName'] or node['name'], labels=tag_labels(node['tags']),
                    state='exp' if expiry and expiry <= now else 'on' if node['online'] else 'off',
                    expires=expiry and expiry.isoformat(), seen=seen and ago(seen, now),
                    ipv4=next((ip for ip in ips if ':' not in ip), None), ipv6=next((ip for ip in ips if ':' in ip), None))
    return nodes


def _format_unused_keys(raw_keys, *, now=None):
    now = datetime.now(timezone.utc) if now is None else now
    unused = []
    for key in raw_keys:
        expires = moment(key.get('expiration'))
        if not key.get('used') and (expires is None or expires > now):
            unused.append({**{k: key.get(k) for k in ('id', 'user', 'reusable')}, 'labels': tag_labels(key.get('aclTags')),
                           'minutes': expires and ceil((expires-now).total_seconds()/60)})
    return unused


def member_network_summary(app, member):
    """Per-member Tail device and unused join-key summary for network administrators.

    Matches only by the explicit headscale_user_id mapping (never by name or shared group).
    When Headscale is unreachable, reports state='unavailable' ('暂时读不到') with None counts,
    never zero devices.
    """
    user = linked_user(member)
    if user is None:
        return {'state': 'unlinked', 'message': '未关联', 'headscale_user_id': None,
                'nodes': [], 'keys': [], 'online': None, 'offline': None, 'revoked': None, 'total': None,
                'manage_url': '/manage/network'}
    api = app.extensions.get('headscale')
    if api is None:
        return {'state': 'unavailable', 'message': '暂时读不到', 'headscale_user_id': user['id'],
                'nodes': None, 'keys': None, 'online': None, 'offline': None, 'revoked': None, 'total': None,
                'manage_url': '/manage/network'}
    try:
        raw_nodes = api.call('GET', 'node').get('nodes', [])
        raw_keys = api.call('GET', 'preauthkey').get('preAuthKeys', [])
    except NetworkError as exc:
        app.logger.warning('member device summary failed for %s', member.get('pk'), exc_info=exc)
        return {'state': 'unavailable', 'message': '暂时读不到', 'headscale_user_id': user['id'],
                'nodes': None, 'keys': None, 'online': None, 'offline': None, 'revoked': None, 'total': None,
                'manage_url': '/manage/network'}
    now = datetime.now(timezone.utc)
    owners = {user['id']: member['name']}
    nodes = _format_nodes([n for n in raw_nodes if belongs(n, user)], owners=owners, now=now)
    keys = _format_unused_keys([k for k in raw_keys if belongs(k, user)], now=now)
    online = sum(1 for n in nodes if n['state'] == 'on')
    revoked = sum(1 for n in nodes if n['state'] == 'exp')
    offline = len(nodes) - online - revoked
    return {'state': 'ready' if (nodes or keys) else 'empty',
            'message': None if (nodes or keys) else '暂无设备',
            'headscale_user_id': user['id'],
            'nodes': nodes, 'keys': keys,
            'online': online, 'offline': offline, 'revoked': revoked, 'total': len(nodes),
            'manage_url': '/manage/network'}


def expire_member_network(app, member):
    user = linked_user(member)
    if not user:
        return
    api = app.extensions.get('headscale')
    if api is None:
        raise NetworkError('网络接入尚未配置，无法撤销设备，请联系所有者。')
    keys = api.call('GET', 'preauthkey').get('preAuthKeys', [])
    nodes = api.call('GET', 'node').get('nodes', [])
    expired_keys = expired_nodes = 0
    try:
        for key in keys:
            if belongs(key, user):
                api.call('POST', 'preauthkey/expire', {'id': str(key['id'])})
                expired_keys += 1
        for node in nodes:
            if belongs(node, user):
                api.call('POST', 'node/'+str(node['id'])+'/expire')
                expired_nodes += 1
    except NetworkError as exc:
        raise NetworkError(f'已确认撤销 {expired_keys} 个接入码和 {expired_nodes} 台设备。'
                           '其余结果未知，账号设置未更改。请联系网络管理员核对，勿重复提交。') from exc


def install_network(app, authenticated, audit):
    config = app.extensions['portal_config'].get('headscale')
    if config:
        app.extensions['headscale'] = Headscale(config)

    def access(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            g.network_admin = request.path.startswith('/manage/')
            if g.network_admin:
                if not g.network_manager:
                    abort(403)
            else:
                application = next((a for a in app.extensions['directory'].applications() if a['id'] == 'network'), None)
                if not desired_decision(g.user, application)['allowed']:
                    abort(403)
            if 'headscale' not in app.extensions:
                raise NetworkError('网络接入尚未启用，请联系管理员。')
            return function(*args, **kwargs)
        return wrapped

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

    def numeric(value):
        if not value or not value.isascii() or not value.isdigit():
            raise ValueError('请选择列表中的对象。')
        return value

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
        user = linked_user(g.user)
        nodes, keys = [], []
        if g.network_admin or user:
            nodes = api().call('GET', 'node').get('nodes', [])
            keys = api().call('GET', 'preauthkey').get('preAuthKeys', [])
        if not g.network_admin:
            nodes = [n for n in nodes if belongs(n, user)]
            keys = [k for k in keys if belongs(k, user)]
        # Never render existing join keys or device cryptographic keys.
        owners = {linked_user(u)['id']: u['name'] for u in app.extensions['directory'].users() if linked_user(u)} if g.network_admin else {}
        now = datetime.now(timezone.utc)
        nodes = _format_nodes(nodes, owners=owners, now=now)
        unused = _format_unused_keys(keys, now=now)
        return render_template('network.html', nodes=nodes, keys=unused, manager=g.network_admin,
                               network_path=base_path(), server_url=api().config['server_url'],
                               **page_back_context())

    @app.get('/network/new')
    @app.get('/manage/network/new')
    @authenticated
    @access
    def network_new():
        groups = api().call('GET', 'user').get('users', []) if g.network_admin else []
        return render_template('network-new.html', groups=groups, manager=g.network_admin, network_path=base_path(),
                               tags=api().config.get('allowed_tags', []) if g.network_admin else [],
                               **page_back_context(allow_referer=True))

    @app.post('/network/key')
    @app.post('/manage/network/key')
    @authenticated
    @access
    def network_key():
        with app.extensions['directory'].lock:
            if g.network_admin:
                groups = api().call('GET', 'user').get('users', [])
                group = numeric(request.form.get('group'))
                if group not in {str(u['id']) for u in groups}:
                    raise ValueError('设备组不存在，请刷新列表。')
                tags = request.form.getlist('tags')
                if any(t not in api().config.get('allowed_tags', []) for t in tags):
                    abort(403)
            else:
                user = linked_user(g.user)
                if user is None:
                    groups = api().call('GET', 'user').get('users', [])
                    if any(u['name'] == g.user['username'] for u in groups):
                        raise ValueError('已有同名网络用户，请联系所有者手动关联；不会自动认领其设备。')
                    user = api().call('POST', 'user', {'name': g.user['username']})['user']
                    app.extensions['directory'].update_portal(g.user['pk'], lambda attrs: attrs.update(headscale_user_id=str(user['id'])))
                group, tags = str(user['id']), ['tag:owner']
        system = request.form.get('os') if request.form.get('os') in ('unix', 'win', 'mobile') else 'unix'
        expiry = (datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
        result = api().call('POST', 'preauthkey', {'user': group, 'reusable': False, 'ephemeral': False,
                                                  'expiration': expiry, 'aclTags': tags})['preAuthKey']
        audit('network.key.create', str(result['id']), {'group': group, 'tags': tags, 'expires_at': expiry})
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
            user = linked_user(g.user)
            key = next((k for k in api().call('GET', 'preauthkey').get('preAuthKeys', []) if str(k['id']) == key_id), {})
            if not belongs(key, user):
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
            user = linked_user(g.user)
            node = api().call('GET', 'node/'+node_id)['node']
            if not belongs(node, user):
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
        application = next((a for a in app.extensions['directory'].applications() if a['id'] == 'network'), None)
        user = linked_user(g.user)
        if not desired_decision(g.user, application)['allowed'] or not user or 'headscale' not in app.extensions:
            return jsonify(online=None, total=None)
        try:
            nodes = [n for n in api().call('GET', 'node').get('nodes', []) if belongs(n, user)]
        except NetworkError:
            return jsonify(online=None, total=None)
        # Revoked devices stay listed on the device page, but the home card counts only devices that can still connect.
        now = datetime.now(timezone.utc)
        nodes = [n for n in nodes if (moment(n.get('expiry')) is None) or moment(n.get('expiry')) > now]
        return jsonify(online=sum(bool(n.get('online')) for n in nodes), total=len(nodes))
