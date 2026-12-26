"""Administrator settings for the application directory, accounts, roles and invitations."""
import hashlib
import json
import re
import secrets
from urllib.parse import urlsplit
from flask import abort, flash, g, redirect, render_template, request

from .policy import OPT_IN, site_name

# Operation log wording. Every operation the code records has a label here (tests/test_admin_pages.py checks);
# kind drives the log's filter chips, tone the dot colour.
OPERATIONS = {
    'grant.allow': ('开通', 'entry', ''), 'grant.deny': ('已关闭', 'entry', 'warn'), 'grant.inherit': ('默认可用', 'entry', ''),
    'account.delete': ('删除账号', 'account', 'stop'), 'account.enabled': ('更改账号状态', 'account', 'stop'),
    'account.roles': ('更改管理员身份', 'account', ''), 'account.recovery': ('生成恢复链接', 'account', ''),
    'profile.realname': ('登记实名', 'account', ''), 'profile.name': ('修改显示名', 'account', ''),
    'sessions.revoke': ('退出全部网站', 'account', ''),
    'invitation.rotate': ('更换邀请码', 'settings', 'info'), 'invitation.disable': ('暂停注册', 'settings', 'info'),
    'application.update': ('更新平台目录', 'settings', 'info'),
    'network.key.create': ('签发接入码', 'device', ''), 'network.key.revoke': ('撤销接入码', 'device', ''),
    'network.node.expire': ('撤销设备接入', 'device', 'warn'), 'network.node.delete': ('删除设备', 'device', 'stop'),
    'network.node.rename': ('设备改名', 'device', ''),
    'network.node.labels': ('更改设备归属或共用', 'device', ''),
    'network.node.unconfirmed': ('设备归属待核对', 'device', 'warn'),
    'network.node.import': ('首次设置设备归属', 'device', ''),
    'network.node.plan': ('准备迁移设备归属', 'device', 'info'),
    'media.applied': ('Emby 账号已同步', 'entry', 'info'), 'media.failed': ('Emby 账号同步失败', 'entry', 'stop'),
}
ACTORS = {'media-agent': 'Emby 同步', 'tail-import': '设备迁移'}


def describe_events(rows, users, applications):
    """Turn audit rows into one readable line each: who · what · whom (· which entry), never codes or bare numbers."""
    names = {u.get('attributes', {}).get('portal', {}).get('id'): u['name'] for u in users}
    apps = {a['id']: site_name(a) for a in applications}
    events = []
    for row in rows:
        try:
            detail = json.loads(row['detail'] or '{}')
        except ValueError:
            detail = {}
        detail = detail if isinstance(detail, dict) else {}
        operation, target = row['operation'], str(row['target'])
        label, kind, tone = OPERATIONS.get(operation, ('其他操作', 'other', 'info'))
        if operation == 'grant.inherit' and detail.get('app') in OPT_IN:
            label = '已关闭'
        if operation.startswith('network.node.'):
            whom = '设备 ' + str(detail['name']) if detail.get('name') else '设备 #' + target
        elif operation.startswith('network.key.'):
            whom = '接入码 #' + target
        elif operation == 'application.update':
            whom = apps.get(target) or site_name(target)
        elif operation.startswith('invitation.'):
            whom = '注册邀请'
        else:
            whom = names.get(target) or detail.get('name') or '已删除的账号'
        parts = [ACTORS.get(row['actor']) or names.get(row['actor'], '已删除的账号'), label, whom]
        if operation.startswith('grant.') and detail.get('app'):
            parts.append(apps.get(detail['app']) or site_name(detail['app']))
        line = ' · '.join(parts)
        events.append({'at': row['at'], 'line': line, 'kind': kind, 'tone': tone, 'text': line.lower()})
    return events


def can_generate_recovery(target):
    portal = target.get('attributes', {}).get('portal', {})
    return bool(g.owner and target.get('is_active') and portal.get('id'))


def install_administration(app, authenticated, portal_required, publish, audit):
    directory = app.extensions['directory']
    store = app.extensions['workflow']

    @app.context_processor
    def recovery_helpers():
        return {'can_generate_recovery': can_generate_recovery}

    @app.get('/manage/settings')
    @authenticated
    def settings():
        portal_required()
        catalog = directory.catalog()
        with store.connect() as db:
            events = [dict(r) for r in db.execute(
                "SELECT * FROM audit WHERE ? OR operation NOT LIKE 'network.%' ORDER BY id DESC LIMIT 80",
                (g.network_manager,))]
        users = directory.users()
        return render_template('settings.html', apps=catalog['attributes']['applications'], users=users,
                               invitation=catalog['attributes'].get('invitation', {}),
                               events=describe_events(events, users, catalog['attributes']['applications']))

    @app.post('/manage/invitation')
    @authenticated
    def invitation():
        portal_required()
        action = request.form.get('action')
        if action not in ('rotate', 'disable'):
            abort(400)
        with directory.lock:
            group = directory.catalog()
            attrs = group['attributes']
            code = 'TEAM-'+secrets.token_urlsafe(24) if action == 'rotate' else None
            attrs['invitation'] = {'digest': hashlib.sha256(code.encode()).hexdigest(), 'enabled': True} if code else {'digest': '', 'enabled': False}
            directory.call('PATCH', f"core/groups/{group['pk']}/", data={'attributes': attrs})
        audit('invitation.'+action, 'team', {})
        if code:
            # Show once in the response; never place the code in the cookie,
            # workflow/audit database, URL, or request logs.
            return render_template('invitation.html', code=code)
        flash('团队注册已暂停；已有成员不受影响。')
        return redirect('/manage/settings')

    @app.post('/manage/roles')
    @authenticated
    def roles():
        if not g.owner:
            abort(403)
        values = {'amax_role': {'admin': 'admin', 'member': 'member'},
                  'portal_admin': {'true': True, 'false': False},
                  'network_admin': {'true': True, 'false': False}}
        keys = request.form.keys() & values.keys()
        if len(keys) != 1 or 'owner' in request.form:
            abort(400)
        key = keys.pop()
        if key != 'amax_role' and g.owner_only:
            abort(403)
        if len(request.form.getlist(key)) != 1 or request.form[key] not in values[key]:
            abort(400)
        value = values[key][request.form[key]]
        with directory.lock:
            target = directory.user(request.form.get('user_pk'))
            attrs = target.get('attributes', {}).get('portal', {})
            if not attrs.get('id') or not target['is_active']:
                abort(403)
            if target['pk'] == g.user['pk'] or attrs.get('owner') is True:
                raise ValueError('不能更改自己或所有者的管理员身份。')
            if key == 'network_admin' and attrs.get('amax_role') == 'admin':
                raise ValueError('网络管理权限随 STARGATE 管理员生效，不能单独修改。')
            if key == 'amax_role':
                revoked = attrs.get(key) == 'admin' and value == 'member'
            else:
                revoked = attrs.get(key) is True and value is False

            def assign(portal):
                if key == 'portal_admin' and (portal.get(key) is True) != value and not portal.get('legacy_media'):
                    portal['media_role_revision'] = secrets.token_hex(12)
                portal[key] = value
                if revoked:
                    portal['session_version'] = int(portal.get('session_version', 0)) + 1

            directory.update_portal(target['pk'], assign)
            if revoked:
                store.revoke_sessions(target['pk'])
            audit('account.roles', attrs['id'], {key: value})
        if publish():
            flash('STARGATE 管理权限已更新，网络管理权限随之重新计算。' if key == 'amax_role'
                  else '已更新这项管理权限。')
        return redirect(app.extensions['manage_return']('/manage'))

    @app.post('/manage/recovery')
    @authenticated
    def recovery():
        if not g.owner:
            abort(403)
        target = directory.user(request.form.get('user_pk'))
        if not can_generate_recovery(target):
            abort(403)
        result = directory.call('POST', f"core/users/{target['pk']}/recovery/", data={'token_duration': 'minutes=30'})
        audit('account.recovery', target['attributes']['portal']['id'], {})
        # Link is shown once, never stored in our session, audit, or workflow DB.
        link = urlsplit(result['link'])
        public = app.extensions['portal_config']['identity_url'].rstrip('/')
        return render_template('recovery.html', target=target, link=public+link.path+'?'+link.query)

    @app.post('/manage/application')
    @authenticated
    def application_update():
        portal_required()
        app_id = request.form.get('app_id', '').strip()
        name, url = request.form.get('name', '').strip(), request.form.get('url', '').strip()
        parsed = urlsplit(url)
        if not re.fullmatch('[a-z][a-z0-9-]{1,31}', app_id):
            raise ValueError('平台编号不正确。')
        if not name or len(name) > 60 or parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError('请填写平台名称与有效的 HTTPS 入口。')
        existing = next((a for a in directory.applications() if a['id'] == app_id), None)
        if existing and existing.get('access_type') == 'devices':
            raise ValueError('虚拟局域网按设备授权，请使用网络接入管理。')
        proposed = {**(existing or {'id': app_id, 'integrated': False}), 'name': name, 'url': url,
                    'enabled': request.form.get('enabled') == 'true', 'revision': secrets.token_hex(12)}
        proposed.pop('mode', None)
        with directory.lock:
            group = directory.catalog()
            attrs = group['attributes']
            attrs['applications'] = [proposed if a['id'] == app_id else a for a in attrs['applications']]
            if existing is None:
                attrs['applications'].append(proposed)
            directory.call('PATCH', f"core/groups/{group['pk']}/", data={'attributes': attrs})
        audit('application.update', app_id, {'enabled': proposed['enabled']})
        if publish(revoke_app=None if proposed['enabled'] else app_id):
            flash('平台目录已更新。新平台需完成认证接入后才会开放。')
        return redirect('/manage/settings')
