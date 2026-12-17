import hmac
import json
import os
import secrets
import time
from functools import wraps
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix

from .directory import Directory, DirectoryError
from .policy import (OPT_IN, can_manage, can_manage_network, decision, desired_decision,
                     is_owner, privileged, real_name, role_label, utc_now)
from .projection import epoch, request_refresh, status
from .store import Store
from .agents import media_api
from .administration import install_administration
from .client_login import client_api
from .network import expire_member_network, install_network


# Only fixed, non-personalized files may skip the live directory. Adding an
# asset never makes it anonymous or eligible by extension alone.
PUBLIC_ASSETS = frozenset({
    '/styles.css', '/account.css', '/favicon.svg', '/gate.css', '/gate.js',
    '/fonts/instrument-sans-latin-400-normal.woff2', '/fonts/instrument-sans-latin-500-normal.woff2',
    '/fonts/instrument-sans-latin-600-normal.woff2', '/fonts/jetbrains-mono-latin-400-normal.woff2',
})
MEMBER_ASSETS = frozenset({
    '/home.css', '/app.js', '/shell.js', '/account.js', '/tail.css', '/tail.js',
    '/fonts/jetbrains-mono-latin-500-normal.woff2', '/fonts/ibm-plex-mono-latin-400-normal.woff2',
    '/fonts/ibm-plex-mono-latin-500-normal.woff2', '/fonts/ibm-plex-sans-latin-400-normal.woff2',
    '/fonts/ibm-plex-sans-latin-500-normal.woff2', '/fonts/ibm-plex-sans-latin-600-normal.woff2',
})


# Where a signed-out visitor asked to go, named on the gate. Longest prefix first.
NEXT_LABELS = (('/manage/network', '网络管理'), ('/manage/settings', '设置'), ('/manage', '管理'), ('/network', '网络'),
               ('/account', '个人中心'))
# One plain line on the gate saying why it is showing. Only the category travels, never details.
GATE_REASONS = {
    'signed_out': '已退出门户。其他网站已有的登录不受影响。',
    'signed_out_all': '已退出全部网站。所有设备、所有浏览器上的登录都已结束。',
    'expired': '登录已失效，请重新登录。',
    'disabled': '这个账号已停用或已删除，暂时登录不了。需要恢复请联系团队管理员。',
}
GATE_NOTE_SECONDS = 600


def safe_next(value):
    """Only a path on this site: no scheme, no host, no // or backslash, no control or space characters."""
    if not isinstance(value, str) or not value.startswith('/') or value.startswith('//') or len(value) > 512:
        return '/'
    if any(ch == '\\' or not '!' <= ch <= '~' for ch in value):
        return '/'
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.path.startswith('/auth/'):
        return '/'
    return value


def next_label(path):
    return next((label for prefix, label in NEXT_LABELS if path == prefix or path.startswith(prefix + '/')), '刚才打开的页面')


class PortalSessionInterface(SecureCookieSessionInterface):
    def should_set_cookie(self, app, session):
        # Flask otherwise renews permanent cookies even on a static 304.
        return not g.get('asset') and super().should_set_cookie(app, session)


def create_app(config=None, directory=None):
    root = Path(__file__).resolve().parent.parent
    if config is None:
        config = json.loads(Path(os.environ['PORTAL_CONFIG']).read_text())
    owner_only = config.get('owner_only', False) is not False
    origin = config['origin'].rstrip('/')
    identity_url = config['identity_url'].rstrip('/')
    app = Flask(__name__, template_folder=str(root/'templates'), static_folder=str(root/'dist'), static_url_path='')
    app.session_interface = PortalSessionInterface()
    app.config.update(SECRET_KEY=config['session_secret'], MAX_CONTENT_LENGTH=16384,
                      SESSION_COOKIE_NAME='__Host-portal_session' if origin.startswith('https:') else 'portal_session',
                      SESSION_COOKIE_SECURE=origin.startswith('https:'), SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE='Lax', PERMANENT_SESSION_LIFETIME=86400*30)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    directory = directory or Directory(config.get('directory_url') or identity_url, config['directory_token'])
    store = Store(config['database'])
    app.extensions.update(directory=directory, workflow=store, portal_config=config)
    app.register_blueprint(media_api())
    app.register_blueprint(client_api())
    oauth = OAuth(app)
    oidc = oauth.register('identity', client_id=config['client_id'], client_secret=config['client_secret'],
                          server_metadata_url=identity_url+'/application/o/portal/.well-known/openid-configuration',
                          client_kwargs={'scope': 'openid profile portal', 'code_challenge_method': 'S256'})

    def publish(**options):
        return request_refresh(config.get('projection'), **options)

    app.extensions['publish'] = publish

    def notify(**options):
        ready = app.extensions['publish'](**options)
        if not ready:
            flash('目录已更新，业务平台尚未同步。请稍后查看，不要重复提交。')
        return ready

    def ended(reason):
        store.remove_session(session.pop('sid', None))
        g.gate = reason
        return None

    def current_user():
        record = store.session(session.get('sid'))
        if not record:
            # The cookie still names a session the store no longer has: it expired or was signed out elsewhere.
            return ended('expired') if session.get('sid') else None
        try:
            user = directory.user(record['user_pk'])
        except DirectoryError as error:
            if error.status_code != 404:
                raise
            return ended('disabled')
        if not user.get('is_active') or not user.get('attributes', {}).get('portal', {}).get('id'):
            return ended('disabled')
        if record['token'].get('identity_epoch') != epoch(user):
            return ended('expired')
        return user

    def gate():
        """The sign-in gate, saying once why it shows and where signing in returns to."""
        note = session.pop('gate_note', None)
        reason = g.get('gate')
        if isinstance(note, list) and len(note) == 2 and note[0] in GATE_REASONS and time.time() - note[1] < GATE_NOTE_SECONDS:
            reason = note[0]
        target = safe_next(request.full_path.rstrip('?')) if request.method == 'GET' else '/'
        target = '/' if target in ('/', '/index.html') else target
        login = '/auth/login' + ('?' + urlencode({'next': target}) if target != '/' else '')
        return render_template('gate.html', reason=GATE_REASONS.get(reason), login_href=login,
                               next_label=None if target == '/' else next_label(urlsplit(target).path))

    @app.before_request
    def protect():
        g.user = None
        g.asset = None
        if request.host != urlsplit(origin).netloc:
            abort(400)
        if request.endpoint == 'static' and request.method in ('GET', 'HEAD'):
            if request.path in PUBLIC_ASSETS:
                g.asset = 'public'
                return
            if request.path in MEMBER_ASSETS:
                g.asset = 'member'
                if not store.has_session(session.get('sid')):
                    return render_template('gate.html'), 401
                return
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and request.blueprint not in ('media_agent', 'client_login'):
            supplied = request.form.get('csrf') or request.headers.get('X-CSRF-Token', '')
            if request.headers.get('Origin') not in (None, origin):
                abort(403)
            if not hmac.compare_digest(str(session.get('csrf', '')).encode(), str(supplied).encode()) or not supplied:
                abort(403)
        session.setdefault('csrf', secrets.token_urlsafe(24))
        if request.blueprint in ('media_agent', 'client_login') or request.endpoint in ('login', 'logout', 'register', 'callback', 'health', 'robots'):
            return
        # Serialize permission reads with role changes, network revocation and key
        # issuance in the portal's single worker with multiple threads (Directory uses RLock).
        if request.method == 'POST' and request.path.startswith(('/manage/', '/network/')):
            directory.lock.acquire()
            g.management_locked = True
        g.user = current_user()
        g.owner = is_owner(g.user)
        g.owner_only = owner_only
        g.manager = can_manage(g.user, owner_only=owner_only)
        g.network_manager = can_manage_network(g.user, owner_only=owner_only)
        if g.user and not real_name(g.user) and request.method == 'GET' and request.path.startswith(('/account', '/manage', '/network')):
            return redirect('/')
        if not g.user:
            if request.path == '/api/me':
                return jsonify(user=None, apps=[])
            if request.path.startswith('/api/'):
                return jsonify(error='请先登录。', login='/auth/login'), 401
            return gate(), 200 if request.path in ('/', '/index.html') else 401

    @app.teardown_request
    def release_management_lock(error):
        if g.pop('management_locked', False):
            directory.lock.release()

    @app.after_request
    def headers(response):
        response.headers['X-Robots-Tag'] = 'noindex'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        # Logout posts here and then redirects to the identity provider's end-session page.
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self' "+identity_url
        if g.get('asset') == 'member':
            response.vary.add('Cookie')
            response.headers['Cache-Control'] = 'private, no-cache' if response.status_code < 400 else 'private, no-store'
        elif g.get('asset') == 'public':
            response.headers['Cache-Control'] = 'public, no-cache'
        elif request.endpoint == 'static' or request.path == '/' or request.path.startswith((
                '/account', '/manage', '/network', '/api/', '/auth/', '/internal/', '/register')):
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    def authenticated(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if not g.user:
                if request.path.startswith('/api/'):
                    return jsonify(error='请先登录。', login='/auth/login'), 401
                return redirect(url_for('login', next=request.path))
            return function(*args, **kwargs)
        return wrapped

    def portal_required():
        if not g.manager:
            abort(403)

    def can_change(target):
        return g.owner or (target['pk'] != g.user['pk'] and not privileged(target))

    def manages_app(app_id):
        return g.network_manager if app_id == 'network' else g.manager

    def can_grant(target, app_id):
        return manages_app(app_id) and can_change(target)

    def ident(user):
        return user['attributes']['portal']['id']

    def audit(operation, target, detail):
        store.audit(ident(g.user), operation, target, detail)

    @app.context_processor
    def helpers():
        def can_use(app_id):
            application = next((a for a in directory.applications() if a['id'] == app_id), None)
            return bool(g.user) and desired_decision(g.user, application)['allowed']
        return {'csrf': session.get('csrf'), 'user': g.user, 'decision': decision, 'can_use': can_use,
                'can_change': can_change, 'can_grant': can_grant, 'opt_in': OPT_IN, 'owner_only': owner_only,
                'role_label': lambda member: role_label(member, owner_only=owner_only),
                'identity_url': identity_url, 'epoch': epoch}

    @app.errorhandler(DirectoryError)
    def directory_error(error):
        # Without a confirmed user the header must not offer 「登录」 as if this were a sign-out.
        g.identity_unknown = not g.get('user')
        g.retry = safe_next(request.full_path.rstrip('?')) if request.method == 'GET' else '/'
        return render_template('error.html', message=str(error)), 503

    @app.errorhandler(ValueError)
    def input_error(error):
        return render_template('error.html', message=str(error)), 400

    @app.errorhandler(403)
    def forbidden(error):
        return render_template('error.html', message='当前账号没有这项操作权限，请返回个人中心。'), 403

    @app.get('/')
    def home():
        return app.send_static_file('index.html')

    @app.get('/robots.txt')
    def robots():
        return 'User-agent: *\nDisallow: /\n', 200, {'Content-Type': 'text/plain; charset=utf-8'}

    @app.get('/healthz')
    def health():
        timing = status(config['projection']) if config.get('projection') else None
        return jsonify(ok=True, service='identity-portal', revision=config.get('revision', 'development'),
                       projection=timing)

    @app.get('/register')
    def register():
        return redirect(identity_url+'/if/flow/portal-enrollment/?'+urlencode({'next': origin+'/account'}))

    @app.get('/auth/login')
    def login():
        session['after_login'] = safe_next(request.args.get('next', '/'))
        return oidc.authorize_redirect(origin+'/auth/callback')

    @app.get('/auth/callback')
    def callback():
        try:
            token = oidc.authorize_access_token()
        except OAuthError:
            # A stale, replayed or expired callback (refresh, back button, a release switch) should not
            # end in a 500. Start one fresh login; the identity session usually returns straight away.
            if session.pop('login_retry', False):
                return render_template('error.html', message='登录没有完成，请重新点一次登录。', retry=True), 400
            session['login_retry'] = True
            return redirect(url_for('login', next=session.get('after_login', '/')))
        claims = token.get('userinfo')
        if not claims or not claims.get('portal_pk') or not claims.get('team_id'):
            abort(403)
        user = directory.user(claims['portal_pk'])
        if not user['is_active'] or ident(user) != claims['team_id']:
            abort(403)
        next_path = session.pop('after_login', '/')
        store.remove_session(session.get('sid'))
        session.clear()
        token['identity_epoch'] = epoch(user)
        session['sid'] = store.create_session(user['pk'], token)
        session['csrf'] = secrets.token_urlsafe(24)
        session.permanent = True
        if not app.extensions['publish']():
            flash('已登录门户，业务平台尚未同步。请稍后查看。')
            if next_path in ('/', '/index.html') and real_name(user):
                return redirect('/account')
        return redirect(next_path)

    @app.post('/auth/logout')
    def logout():
        record = store.session(session.get('sid'))
        store.remove_session(session.get('sid'))
        session.clear()
        session['gate_note'] = ['signed_out', int(time.time())]
        parameters = {'client_id': config['client_id']}
        if record and record['token'].get('id_token'):
            parameters.update(id_token_hint=record['token']['id_token'], post_logout_redirect_uri=origin+'/')
        return redirect(identity_url+'/application/o/portal/end-session/?'+urlencode(parameters))

    @app.get('/account')
    @authenticated
    def account():
        return render_template('account.html', apps=directory.applications())

    @app.get('/api/me')
    def me():
        return jsonify(user={'name': g.user['name'], 'username': g.user['username'], 'manager': g.manager,
                             'network_manager': g.network_manager, 'role_label': role_label(g.user, owner_only=owner_only),
                             'realname': real_name(g.user)},
                       csrf=session['csrf'], apps=[{'id': a['id'], 'name': a['name'], 'description': a.get('description', ''),
                       'url': a['url'], 'category': a.get('category', 'work'),
                       'access': decision(g.user, a)} for a in directory.applications()])

    @app.get('/manage')
    @authenticated
    def manage():
        portal_required()
        return render_template('manage.html', apps=directory.applications(), users=directory.users())

    @app.get('/manage/network/members')
    @authenticated
    def network_members():
        if not g.network_manager:
            abort(403)
        apps = [a for a in directory.applications() if a['id'] == 'network']
        return render_template('manage.html', apps=apps, users=directory.users(), network_only=True)

    @app.post('/manage/grant')
    @authenticated
    def grant():
        app_id = request.form.get('app_id')
        if not manages_app(app_id):
            abort(403)
        application = next((a for a in directory.applications() if a['id'] == app_id), None)
        if not application or not (application.get('integrated') or application.get('access_type') == 'devices'):
            raise ValueError('平台尚未完成接入，不能标记为已开通。')
        target = directory.user(request.form.get('user_pk', ''))
        if not target.get('attributes', {}).get('portal', {}).get('id'):
            abort(403)
        if not can_change(target):
            abort(403)
        if app_id == 'media' and target['attributes']['portal'].get('legacy_media'):
            raise ValueError('这个旧 Emby 管理员账号暂缓迁移，请继续在 Emby 管理其权限。')
        action = request.form.get('action')
        if action not in ('deny', 'inherit', 'allow'):
            raise ValueError('请选择开通、拦下或恢复默认。')
        if action == 'allow' and app_id not in OPT_IN:
            raise ValueError('这个入口注册即可用，不需要单独开通。')
        revoke_network = app_id == 'network' and action in ('deny', 'inherit')
        if revoke_network:
            expire_member_network(app, target)

        def update(attrs):
            grants = attrs.setdefault('grants', {})
            if action == 'inherit':
                grants.pop(app_id, None)
            else:
                grants[app_id] = {'state': action, 'actor': ident(g.user),
                                  'updated_at': utc_now(), 'revision': secrets.token_hex(12)}
        directory.update_portal(target['pk'], update)
        if revoke_network:
            store.revoke_sessions(target['pk'])
        audit('grant.'+action, ident(target), {'app': app_id})
        revoked = action == 'deny' or (action == 'inherit' and app_id in OPT_IN)
        if notify(revoke_user=ident(target) if revoked else None, revoke_app=app_id if revoked else None):
            flash('服务访问规则已更新。')
        return redirect('/manage' if g.manager else '/manage/network/members')

    @app.post('/manage/account')
    @authenticated
    def update_account():
        portal_required()
        with directory.lock:
            target = directory.user(request.form.get('user_pk', ''))
            if not target.get('attributes', {}).get('portal', {}).get('id'):
                abort(403)
            if target['pk'] == g.user['pk']:
                raise ValueError('不能停用或删除自己的账号。')
            if not can_change(target):
                abort(403)
            deleting = request.form.get('action') == 'delete'
            enabled = request.form.get('enabled') == 'true'
            if is_owner(target) and (deleting or not enabled) and not any(
                u['pk'] != target['pk'] and is_owner(u) for u in directory.users()
            ):
                raise ValueError('不能停用或删除最后一个所有者。')
            if deleting:
                expire_member_network(app, target)
                directory.call('DELETE', f"core/users/{target['pk']}/")
                store.revoke_sessions(target['pk'])
                audit('account.delete', ident(target), {})
                message = '账号已删除，不能再登录。'
            else:
                if not enabled:
                    expire_member_network(app, target)
                directory.call('PATCH', f"core/users/{target['pk']}/", data={'is_active': enabled})
                if not enabled:
                    store.revoke_sessions(target['pk'])
                audit('account.enabled', ident(target), {'enabled': enabled})
                message = '账号状态已更新。'
        if notify(revoke_user=ident(target) if deleting or not enabled else None):
            flash(message)
        return redirect('/manage')

    @app.post('/account/logout-all')
    @authenticated
    def logout_all():
        directory.update_portal(g.user['pk'], lambda a: a.update(session_version=int(a.get('session_version', 0))+1))
        synced = app.extensions['publish']()
        for record in directory.pages('core/authenticated_sessions/', user=g.user['pk']):
            if record['user'] == g.user['pk']:
                directory.call('DELETE', 'core/authenticated_sessions/'+str(record['uuid'])+'/')
        audit('sessions.revoke', ident(g.user), {})
        store.remove_session(session.get('sid'))
        session.clear()
        if not synced:
            g.user = None
            return render_template('pending.html')
        session['gate_note'] = ['signed_out_all', int(time.time())]
        return redirect('/')

    @app.post('/account/profile')
    @authenticated
    def profile():
        cohort = request.form.get('cohort', '').strip()
        cohort = cohort[2:] if len(cohort) == 4 and cohort.startswith('20') else cohort
        advisor, real = request.form.get('advisor', '').strip(), request.form.get('real_name', '').strip()
        if not (len(cohort) == 2 and cohort.isascii() and cohort.isdigit()):
            raise ValueError('届请填两位年份，例如 23。')
        if not (1 <= len(advisor) <= 16 and 1 <= len(real) <= 16) or '-' in advisor+real or any(c.isspace() for c in advisor+real):
            raise ValueError('导师和姓名各 1–16 个字，不含空格和短横线。')
        record = {'cohort': cohort, 'advisor': advisor, 'name': real}
        try:
            directory.update_portal(g.user['pk'], lambda attrs: attrs.update(realname=record),
                                    sync_display_name=True)
        except DirectoryError:
            # A lost reply does not tell us whether the write committed.
            # Avoid another directory request when rendering the error page.
            return render_template('error.html', can_use=lambda _: False,
                                   message='无法确认实名是否已保存。请稍后重新打开个人中心核对，再决定是否提交。'), 503
        audit('profile.realname', ident(g.user), {})
        if not notify():
            return redirect('/account')
        flash(f'实名已保存（{cohort} 届 · 导师 {advisor}），各平台显示为 {real}。历史任务和文件归属不变。')
        return redirect(request.form.get('next') if request.form.get('next') == '/' else '/account')

    install_administration(app, authenticated, portal_required, notify, audit)
    install_network(app, authenticated, audit)
    return app
