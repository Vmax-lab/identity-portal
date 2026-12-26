import hmac
import json
import os
import re
import secrets
import time
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix

from .directory import Directory, DirectoryError, public_message
from .policy import (OPT_IN, can_manage, can_manage_network, decision, desired_decision,
                     is_owner, privileged, real_name, role_label, site_name, utc_now)
from .projection import epoch, request_refresh, status
from . import web_sessions as web
from .store import SessionUnavailable, Store, linked
from .agents import media_api
from .administration import can_generate_recovery, install_administration
from .client_login import client_api
from .network import expire_member_network, install_network, member_network_summary


# The home page's picture (art/dawn): one world for everyone and one transparent layer for every platform that is open to
# this person, s = STARGATE, m = Mission, t = Tail, e = Emby, left to right. s and t are in the sky, m and e on the ground.
LANDS = {'amax': 's', 'mission': 'm', 'network': 't', 'media': 'e'}
# What stands for each of them in the account panel, on the account page and in the palette (dist/places).
VIEWS = {'amax': 'orbit', 'mission': 'house', 'network': 'satellites', 'media': 'screen'}
# Only fixed, non-personalized files may skip the live directory. Adding an
# asset never makes it anonymous or eligible by extension alone.
PUBLIC_ASSETS = frozenset({
    '/styles.css', '/favicon.svg', '/icon-180.png', '/gate.css', '/dawn.css', '/dawn.js', '/inner.css', '/dawn/grain.png',
    '/dawn/strip.avif', '/dawn/strip.webp',
    *(f'/dawn/world{shape}.{kind}' for shape in ('', '-tall') for kind in ('avif', 'webp')),
    '/fonts/instrument-sans-latin-400-normal.woff2', '/fonts/instrument-sans-latin-500-normal.woff2',
    '/fonts/instrument-sans-latin-600-normal.woff2', '/fonts/jetbrains-mono-latin-400-normal.woff2',
})
MEMBER_ASSETS = frozenset({
    *(f'/dawn/{name}.{kind}' for key in LANDS.values() for name in (key, f'{key}-tall') for kind in ('avif', 'webp')),
    *(f'/dawn/{name}.{kind}' for name in ('m-near', 'e-near', 'e-off', 'e-off-tall', 'e-off-near', 't-near', 't-near-tall', 'west', 'sats') for kind in ('avif', 'webp')),
    *(f'/places/{view}.webp' for view in ('home', *VIEWS.values())),
    '/home.css', '/doors.css', '/manage.css', '/app.js', '/shell.js', '/account.js', '/tail.css', '/tail.js',
    '/fonts/jetbrains-mono-latin-500-normal.woff2',
})


# What switching an opt-in entry off does, said once in its confirmation (the segmented control and the undo).
CLOSE_NOTES = {'network': '个人设备和接入码会过期，lab 共用设备保留，成员需重新登录主站。', 'media': '此人的 Emby 账号会被停用。'}

# Where a signed-out visitor asked to go, named on the gate. Longest prefix first.
NEXT_LABELS = (('/manage/network', '网络管理'), ('/manage/settings', '设置'), ('/manage', '管理'), ('/network', 'Tail'),
               ('/account', '账号与安全'))
# One plain line on the gate saying why it is showing. Only the category travels, never details.
GATE_REASONS = {
    'signed_out': '已退出主站。其他网站已有的登录不受影响。',
    'signed_out_all': '已退出全部网站。所有设备、所有浏览器上的登录都已结束。',
    'expired': '登录已失效，请重新登录。',
    'disabled': '这个账号已停用或已删除，暂时登录不了。需要恢复请联系团队管理员。',
}
GATE_NOTE_SECONDS = 600
BACK_SOURCES = frozenset({'amax', 'mission'})
STARGATE_MEMBER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$', re.ASCII)


def stargate_member_link(base_url, member_id):
    """Build /#admin/members/<id> when member_id matches STARGATE's memberForRoute, else /#admin/members."""
    root = str(base_url or '').rstrip('/')
    if isinstance(member_id, str) and member_id.isascii() and STARGATE_MEMBER_ID_RE.fullmatch(member_id):
        return {'url': f'{root}/#admin/members/{member_id}', 'direct': True}
    return {'url': f'{root}/#admin/members', 'direct': False}


def back_source(value):
    """Accept only the fixed source-site enum (mission or amax), never a URL or other value."""
    return value if isinstance(value, str) and value in BACK_SOURCES else None


def with_from(path, source):
    """Preserve a valid source marker on a local portal path without accepting external addresses."""
    source = back_source(source)
    if not source:
        return path
    parts = urlsplit(path)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != 'from']
    query.append(('from', source))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def resolve_back(source, applications):
    """Build template back={name, url} strictly from the configured catalog URL + /resume."""
    source = back_source(source)
    if not source:
        return None
    application = next((a for a in applications if a.get('id') == source), None)
    if not application:
        return None
    parts = urlsplit(str(application.get('url') or '').strip())
    if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password:
        return None
    base = f'{parts.scheme}://{parts.netloc}' + parts.path.rstrip('/')
    return {'name': site_name(source), 'url': base + '/resume'}


def safe_next(value):
    """Only a path on this site: no scheme, no host, no // or backslash, no control or space characters."""
    if not isinstance(value, str) or not value.startswith('/') or value.startswith('//') or len(value) > 512:
        return '/'
    if any(ch == '\\' or not '!' <= ch <= '~' for ch in value):
        return '/'
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.path.startswith('/auth/'):
        return '/'
    # A whole "." or ".." segment, plain or percent-encoded, could be normalised by a later layer into "//host";
    # a dot inside a segment (/files/a.txt, /v1.2/x) is an ordinary path.
    if any(part in ('.', '..') for segment in parts.path.split('/') for part in unquote(segment).split('/')):
        return '/'
    return value


def realname_errors(cohort, advisor, real):
    """The real-name rules, one plain message per field that breaks them."""
    errors = {}
    if not (len(cohort) == 2 and cohort.isascii() and cohort.isdigit()):
        errors['cohort'] = '届请填两位年份，例如 23。'
    for field, label, value in (('advisor', '导师', advisor), ('real_name', '姓名', real)):
        if not 1 <= len(value) <= 16 or '-' in value or any(c.isspace() for c in value):
            errors[field] = label + '请填 1–16 个字，不含空格和短横线。'
    return errors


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
                      SESSION_COOKIE_SAMESITE='Lax', PERMANENT_SESSION_LIFETIME=web.LIFETIME)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    directory = directory or Directory(config.get('directory_url') or identity_url, config['directory_token'])
    store = Store(config['database'], config.get('projection'))

    def joint_logout_enabled():
        # Temporary until all three clients and providers have switched.
        return config.get('one_sign_out') is True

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
                abort(403, 'stale')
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
        g.network_viewer = bool(g.user and real_name(g.user))
        g.network_manager = can_manage_network(g.user, owner_only=owner_only)
        g.logout_together = bool(g.user and joint_logout_enabled() and linked(session.get('sid')))
        if request.endpoint == 'signed_out':
            return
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
        elif request.endpoint == 'static' or request.path in ('/', '/index.html') or request.path.startswith((
                '/account', '/manage', '/network', '/api/', '/auth/', '/internal/', '/register', '/signed-out')):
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

    def catalogue():
        """The platforms as the page being drawn needs them: asked for once per request."""
        if 'catalogue' not in g:
            g.catalogue = directory.applications()
        return g.catalogue

    app.jinja_env.globals['VIEWS'] = VIEWS

    @app.context_processor
    def helpers():
        def can_use(app_id):
            if app_id == 'network':
                return g.get('network_viewer', False)
            application = next((a for a in catalogue() if a['id'] == app_id), None)
            return bool(g.user) and desired_decision(g.user, application)['allowed']
        return {'csrf': session.get('csrf'), 'user': g.user, 'decision': decision, 'can_use': can_use,
                'can_change': can_change, 'can_grant': can_grant, 'opt_in': OPT_IN, 'owner_only': owner_only,
                'role_label': lambda member: role_label(member, owner_only=owner_only),
                'identity_url': identity_url, 'epoch': epoch, 'close_notes': CLOSE_NOTES,
                'privileged': privileged, 'stargate_member_link': stargate_member_link, 'places': places}

    def api_path():
        return request.path.startswith(('/api/', '/internal/'))

    def back_path():
        """The page on this site the visitor came from, for 「返回修改」 and 「回去核对」."""
        ref = urlsplit(request.referrer or '')
        if not ref.path or (ref.netloc and ref.netloc != urlsplit(origin).netloc):
            return '/'
        return safe_next(ref.path + ('?' + ref.query if ref.query else ''))

    def problem(status, title, message, action, href, extra=None, **context):
        """One failure card: what happened in plain words, one next step, optionally a way back to the entry cards."""
        if 'can_use' in context:      # the directory is not answering: only this site itself is sure
            context['places'] = lambda here: places(here, {})
        return render_template('error.html', title=title, message=message, action=action, href=href, extra=extra,
                               tail=bool(g.get('user')) and request.path.startswith(('/network', '/manage/network')), **context), status

    def manage_return(default):
        target = safe_next(request.form.get('next', ''))
        return target if re.fullmatch(r'/manage/members/[^/?#]+', target) else default

    def referer_back_source(prefixes=('/account', '/network')):
        ref = urlsplit(request.referrer or '')
        if not ref.path or (ref.netloc and ref.netloc != urlsplit(origin).netloc):
            return None
        if not any(ref.path == prefix or ref.path.startswith(prefix + '/') for prefix in prefixes):
            return None
        values = parse_qs(ref.query).get('from') or []
        return back_source(values[0]) if values else None

    def request_back_source(*, allow_referer=False, prefixes=('/account', '/network')):
        source = back_source(request.args.get('from'))
        if source:
            return source
        if request.method != 'GET':
            source = back_source(request.form.get('from'))
            if source:
                return source
        return referer_back_source(prefixes) if allow_referer else None

    def back_context(source, applications=None):
        back = resolve_back(source, directory.applications() if applications is None else applications)
        return {'back': back} if back else {}

    app.extensions.update(problem=problem, back_path=back_path, manage_return=manage_return,
                          back_source=request_back_source, back_context=back_context, with_from=with_from,
                          retry_path=lambda: safe_next(request.full_path.rstrip('?')))

    def unknown_result(status, message):
        # A write that failed part-way: say plainly that the outcome is unknown and send the visitor to check first.
        # The menu must not ask the directory again while drawing this page.
        return problem(status, '这一步结果未知', message, '回去核对', back_path(), ('回主站', '/'), can_use=lambda _: False)

    @app.errorhandler(SessionUnavailable)
    def session_unavailable(error):
        app.logger.warning('Session storage unavailable on %s (%s)', request.endpoint, type(error.__cause__).__name__)
        if api_path():
            return jsonify(error='暂时无法确认登录状态，请稍后重试。'), 503
        g.identity_unknown, g.retry = True, '/'
        if request.endpoint == 'logout':
            return problem(503, '暂时无法退出，请稍后再试', '回到主站后，可以从账号菜单再次退出。', '回主站', '/')
        return problem(503, '暂时无法确认登录状态', '请稍后重试。', '回主站', '/')

    @app.errorhandler(DirectoryError)
    def directory_error(error):
        # The page says only a fixed sentence; the status code, address and upstream reply go to the log.
        app.logger.warning('directory failure on %s %s (status %s)', request.method, request.path, error.status_code,
                           exc_info=error)
        unknown = '账号服务没有回应，这一步是否生效暂时无法确认。请先回去核对，再决定是否重做。'
        if api_path():
            if request.method == 'GET':
                return jsonify(error=public_message(error), unknown=False), 503
            return jsonify(error=unknown, unknown=True), 503
        # Without a confirmed user the header must not offer 「登录」 as if this were a sign-out.
        g.identity_unknown = not g.get('user')
        g.retry = safe_next(request.full_path.rstrip('?')) if request.method == 'GET' else '/'
        if request.method != 'GET':
            return unknown_result(503, unknown)
        return problem(503, '暂时无法确认账号状态', public_message(error), '重试', g.retry, ('回主站', '/'), can_use=lambda _: False)

    @app.errorhandler(ValueError)
    def input_error(error):
        # Our own checks raise plain ValueError with a Chinese sentence. Anything else (a parser, int(), a library) can
        # carry internal text: the page gets a fixed sentence and the log gets the original.
        text = str(error)
        if type(error) is not ValueError or not re.search('[\u3400-\u9fff]', text):
            app.logger.warning('unexpected input error on %s %s', request.method, request.path, exc_info=error)
            text = '这一步没有完成，请检查填写的内容后再试。'
        if api_path():
            return jsonify(error=text), 400
        extra_ctx = {}
        if g.get('user'):
            source = request_back_source(allow_referer=True)
            if source:
                try:
                    extra_ctx = back_context(source)
                except DirectoryError:
                    extra_ctx = {}
        return problem(400, '这一步没有完成', text, '返回修改', back_path(), **extra_ctx)

    @app.errorhandler(403)
    def forbidden(error):
        if error.description == 'stale':
            # Refused before anything ran: the form outlived its session or came from another page.
            return problem(403, '页面已过期', '这个页面放得太久，刚才的提交没有生效。请刷新页面后再试一次。', '刷新页面', back_path())
        if g.get('user'):
            return problem(403, '当前账号没有这项权限', '需要的话，请联系团队管理员开通。', '查看服务状态', '/account', ('回主站', '/'))
        return problem(403, '当前账号没有这项权限', '请登录有权限的账号后再试。', '回主站', '/')

    @app.errorhandler(404)
    @app.errorhandler(405)
    def not_found(error):
        if api_path():
            return jsonify(error='没有这个接口。'), error.code
        return problem(error.code, '没有这个页面', '地址可能写错了，或者这个页面已经不在了。', '回主站', '/',
                       ('账号与安全', '/account') if g.get('user') else None)

    @app.errorhandler(500)
    def unexpected(error):
        # Never show the exception: it can carry internal details. The log keeps it.
        if api_path():
            return jsonify(error='服务器处理时出错了，结果未知。请稍后核对再重试。'), 500
        if request.method != 'GET':
            return unknown_result(500, '服务器处理时出错了，这一步是否生效暂时无法确认。请先回去核对，再决定是否重做。')
        return problem(500, '页面出了意外', '服务器处理这个页面时出错了。可以重试；一直这样请联系团队管理员。', '重试',
                       safe_next(request.full_path.rstrip('?')), ('回主站', '/'), can_use=lambda _: False)

    def entry(application):
        """One way in on the home page, or None: what someone may not open is explained on the account page only."""
        app_id, access = application['id'], decision(g.user, application)
        # Everyone with a verified profile may view personal and shared devices.
        opens = access['allowed'] or access['state'] == 'legacy' or (app_id == 'network' and g.network_viewer)
        if not opens and access['state'] in ('denied', 'not_granted'):
            return None
        href = f'/account#{app_id}'
        if opens and app_id == 'network':
            href = '/network'
        elif opens and re.match(r'https?://', application.get('url') or '', re.I):
            href = application['url']
        return {**application, 'access': access, 'shut': not opens, 'href': href, 'outside': opens and app_id == 'media'}

    def ways_in():
        """Everything this person can see on the home page, by id; worked out once per request."""
        if 'ways_in' not in g:
            g.ways_in = {item['id']: item for item in map(entry, catalogue()) if item}
        return g.ways_in

    def places(here, entries=None):
        """The windows in the account panel: this site and the platforms this person can see on the home page."""
        entries = ways_in() if entries is None else entries
        windows = [{'id': 'portal', 'href': '/', 'view': 'home'}]
        windows += [{'id': app_id, 'app': entries[app_id], 'href': entries[app_id]['href'], 'view': view} for app_id, view in VIEWS.items() if app_id in entries]
        return [{**window, 'here': window['id'] == here} for window in windows]

    @app.get('/')
    @app.get('/index.html')
    def home():
        entries = ways_in()
        lands = [{**entries[app_id], 'key': key, 'app': entries[app_id]}
                 for app_id, key in LANDS.items() if app_id in entries]
        # Coming back from a platform, its own landscape is the one that is lit.
        came = urlsplit(request.referrer or '')
        source = back_source(request.args.get('from')) or (
            'network' if came.netloc == request.host and came.path.startswith(('/network', '/manage/network')) else None)
        # A phone stacks them, what is in the sky above what stands on the ground: with whom each one shares its row.
        for land in lands:
            row = [other['key'] for other in lands if (other['key'] in 'st') == (land['key'] in 'st')]
            land['side'], land['row'] = row.index(land['key']), len(row)
        # Said once: a real name just saved here, and which site's own sign-out led here.
        note, left = session.pop('home_note', None), back_source(request.args.get('left'))
        notes = [note[0]] if isinstance(note, list) and len(note) == 2 and time.time() - note[1] < GATE_NOTE_SECONDS else []
        if left in entries:
            notes.append(f'已退出 {site_name(left)} · 其他网站仍保持登录')
        hour = (time.gmtime().tm_hour + 8) % 24
        return render_template(
            'home.html', lands=lands, mix=''.join(land['key'] for land in lands), notes=notes, needs_name=not real_name(g.user),
            others=[item for app_id, item in entries.items() if app_id not in LANDS],
            lit=LANDS[source] if source in entries else None,
            greeting='早上好' if 5 <= hour < 11 else '中午好' if 11 <= hour < 13 else '下午好' if 13 <= hour < 18 else '晚上好')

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
        source = request_back_source()
        return redirect(identity_url+'/if/flow/portal-enrollment/?'+urlencode({'next': origin+with_from('/account', source)}))

    @app.get('/account/password')
    def change_password():
        # Straight to the identity service's own change-password page, which sends the visitor back here when done.
        raw_next = request.args.get('next')
        source = request_back_source(allow_referer=True, prefixes=('/account', '/network'))
        back_next = safe_next(raw_next or '/account')
        if source and raw_next and raw_next != '/' and back_next == '/':
            back_next = '/account'
        return redirect(identity_url+'/if/flow/default-password-change/?'+urlencode({'next': origin+with_from(back_next, source)}))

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
                return problem(400, '需要重新登录', '登录页面放得太久或被刷新过，这次没有登录成功。', '重新登录',
                               url_for('login', next=session.get('after_login', '/')))
            session['login_retry'] = True
            return redirect(url_for('login', next=session.get('after_login', '/')))
        claims = token.get('userinfo')
        if not claims or not claims.get('portal_pk') or not claims.get('team_id'):
            abort(403)
        user = directory.user(claims['portal_pk'])
        if not user['is_active'] or ident(user) != claims['team_id']:
            abort(403)
        # Authlib verified the ID token and nonce. Persist neither the token
        # nor a raw provider session id. An unlinked new login is never issued.
        sid, auth_time = claims.get('sid'), claims.get('auth_time')
        if (not token.get('id_token') or not isinstance(sid, str) or not sid.strip() or not sid.isprintable()
                or type(auth_time) is not int or auth_time <= 0):
            abort(403)
        local_id = store.sign_in(user['pk'], epoch(user), web.digest(sid), auth_time,
                                 session.get('sid'), together=joint_logout_enabled())
        if not local_id:
            if session.pop('login_retry', False):
                return problem(400, '需要重新登录', '这一次登录已失效，请重新验证身份。', '重新登录',
                               url_for('login', next=session.get('after_login', '/')))
            session['login_retry'] = True
            return oidc.authorize_redirect(origin+'/auth/callback', prompt='login')
        next_path = session.get('after_login', '/')
        session.clear()
        session['sid'] = local_id
        session['csrf'] = secrets.token_urlsafe(24)
        session.permanent = True
        if not app.extensions['publish']():
            flash('已登录主站，业务平台尚未同步。请稍后查看。')
            if next_path in ('/', '/index.html') and real_name(user):
                return redirect('/account')
        return redirect(next_path)

    @app.post('/auth/logout')
    def logout():
        ended_together = store.sign_out(session.get('sid'), together=joint_logout_enabled())
        session.clear()
        if ended_together:
            return redirect(identity_url+'/application/o/portal/end-session/?'+urlencode({'client_id': config['client_id']}))
        session['gate_note'] = ['signed_out', int(time.time())]
        return redirect('/')

    @app.get('/signed-out')
    def signed_out():
        return render_template('signed_out.html')

    @app.get('/account')
    @authenticated
    def account():
        apps = directory.applications()
        source = request_back_source()
        return render_template('account.html', apps=apps, **back_context(source, apps))

    @app.get('/api/me')
    def me():
        return jsonify(logout_together=g.logout_together,
                       user={'name': g.user['name'], 'username': g.user['username'], 'manager': g.manager,
                             'network_viewer': g.network_viewer,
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

    def build_member_detail(target, apps, *, network_only, devices):
        portal = target.get('attributes', {}).get('portal', {})
        mine = target['pk'] == g.user['pk']
        editable = not mine and can_change(target)
        profile = {
            'id': ident(target), 'pk': target['pk'], 'name': target['name'],
            'username': target['username'], 'is_active': bool(target.get('is_active')),
            'mine': mine, 'editable': editable, 'can_change': can_change(target),
            'privileged': privileged(target),
        }
        detail = {'profile': profile}
        if not network_only:
            profile['realname'] = real_name(target)
            profile['role_label'] = role_label(target, owner_only=owner_only)
            role_editable = bool(g.owner and target.get('is_active') and not is_owner(target) and editable)
            inherited = portal.get('amax_role') == 'admin'
            detail['roles'] = {
                'label': profile['role_label'],
                'editable': role_editable,
                'owner_only': owner_only,
                'items': [
                    {'key': 'portal_admin', 'label': '站务管理员', 'active': portal.get('portal_admin') is True,
                     'paused': owner_only},
                    {'key': 'network_admin', 'label': '网络管理员',
                     'active': inherited or portal.get('network_admin') is True, 'paused': owner_only,
                     'source': '随 STARGATE 管理员' if inherited else '',
                     'editable': role_editable and not (owner_only or inherited)},
                    {'key': 'amax_role', 'label': 'STARGATE 管理员', 'active': portal.get('amax_role') == 'admin',
                     'paused': False},
                ],
            }
        services = []
        for application in apps:
            access = decision(target, application)
            grant_state = (portal.get('grants') or {}).get(application['id'], {}).get('state')
            services.append({
                'id': application['id'], 'name': site_name(application), 'access': access,
                'grant': grant_state, 'opt_in': application['id'] in OPT_IN,
                'can_grant': (can_grant(target, application['id'])
                              and bool(application.get('integrated') or application.get('access_type') == 'devices')
                              and access['state'] != 'legacy'),
            })
        detail['services'] = services
        if devices is not None:
            detail['devices'] = devices
        if not network_only and g.user.get('attributes', {}).get('portal', {}).get('amax_role') == 'admin':
            amax = next((a for a in apps if a['id'] == 'amax'), None)
            if amax and amax.get('url'):
                detail['compute'] = stargate_member_link(amax['url'], ident(target))
        if not network_only and (editable or can_generate_recovery(target)):
            detail['account'] = {
                'can_recovery': can_generate_recovery(target),
                'can_disable': editable and bool(target.get('is_active')),
                'can_enable': editable and not target.get('is_active'),
                'can_delete': editable,
            }
        return detail

    @app.get('/manage/members/<member_id>')
    @authenticated
    def member_detail(member_id):
        if not (g.manager or g.network_manager):
            abort(403)
        target = directory.by_id(member_id)
        if target is None:
            abort(404)
        network_only = not g.manager
        apps = directory.applications()
        if network_only:
            apps = [a for a in apps if a['id'] == 'network']
        devices = member_network_summary(app, target) if g.network_manager else None
        detail = build_member_detail(target, apps, network_only=network_only, devices=devices)
        list_path = '/manage/network/members' if network_only else '/manage'
        extra = {'member_devices': devices} if devices is not None else {}
        return render_template('manage.html', apps=apps, users=[target], network_only=network_only,
                               single_member=True, list_path=list_path, member=detail, **extra)

    def grant_notice(target, application, action, previous):
        """Say what changed, with one 撤销 that submits the previous state (the same request, so the same checks)."""
        name, app_id, optional = target['name'], application['id'], application['id'] in OPT_IN
        app_name = site_name(application)
        if action == 'allow':
            text = f'已为 {name} 开通 {app_name}。'
        elif optional or action == 'deny':
            text = f'已关闭 {name} 的 {app_name}。'
        else:
            text = f'已将 {name} 的 {app_name} 恢复为默认可用。'
        if app_id == 'network' and action != 'allow':
            text = text[:-1] + '，个人设备和接入码已过期。'
        notice = {'text': text, 'user_pk': str(target['pk']), 'app_id': app_id, 'undo': previous if previous != action else None}
        # Undoing an opening closes the entry again, so it asks the same question the close button asks.
        if notice['undo'] in ('inherit', 'deny') and optional and app_id in CLOSE_NOTES:
            notice.update(confirm=f'关闭 {name} 的 {app_name}？{CLOSE_NOTES[app_id]}', ok=f'关闭 {app_name}')
        return notice

    def revoke_devices(target):
        shared = expire_member_network(app, target, audit)
        if shared:
            flash('已保留 lab 共用设备 ' + '、'.join(shared) + '。')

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
            raise ValueError('请选择开通、关闭或默认可用。')
        if action == 'allow' and app_id not in OPT_IN:
            raise ValueError('这个入口注册即可用，不需要单独开通。')
        previous = (target['attributes']['portal'].get('grants') or {}).get(app_id, {}).get('state') or 'inherit'
        revoke_network = app_id == 'network' and action in ('deny', 'inherit')
        if revoke_network:
            revoke_devices(target)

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
            flash(grant_notice(target, application, action, previous), 'undo')
        return redirect(manage_return('/manage' if g.manager else '/manage/network/members'))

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
                revoke_devices(target)
                directory.call('DELETE', f"core/users/{target['pk']}/")
                store.revoke_sessions(target['pk'])
                audit('account.delete', ident(target), {'name': target['name']})  # the log can still say whom
                message = '账号已删除，不能再登录。'
            else:
                if not enabled:
                    revoke_devices(target)
                directory.call('PATCH', f"core/users/{target['pk']}/", data={'is_active': enabled})
                if not enabled:
                    store.revoke_sessions(target['pk'])
                audit('account.enabled', ident(target), {'enabled': enabled})
                message = '账号状态已更新。'
        if notify(revoke_user=ident(target) if deleting or not enabled else None):
            flash(message)
        return redirect('/manage' if deleting else manage_return('/manage'))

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
        # The home page's forms post with fetch and read JSON back, so a mistake stays in the form that was typed into.
        wants_json, home = request.accept_mimetypes.best == 'application/json', request.form.get('next') == '/'
        source = None if home else request_back_source(allow_referer=True, prefixes=('/account',))
        cohort = request.form.get('cohort', '').strip()
        cohort = cohort[2:] if len(cohort) == 4 and cohort.startswith('20') else cohort
        advisor, real = request.form.get('advisor', '').strip(), request.form.get('real_name', '').strip()
        errors = realname_errors(cohort, advisor, real)
        if errors:
            if wants_json:
                return jsonify(errors=errors), 400
            if home:
                return problem(400, '实名没有保存', next(iter(errors.values())), '回主站重新填写', '/')
            typed = {key: request.form.get(field, '') for key, field in (('cohort', 'cohort'), ('advisor', 'advisor'), ('name', 'real_name'))}
            apps = directory.applications()
            return render_template('account.html', apps=apps, rn_typed=typed, rn_errors=errors, **back_context(source, apps)), 400
        record = {'cohort': cohort, 'advisor': advisor, 'name': real}
        try:
            directory.update_portal(g.user['pk'], lambda attrs: attrs.update(realname=record),
                                    sync_display_name=True)
        except DirectoryError:
            # A lost reply does not tell us whether the write committed.
            # Avoid another directory request when rendering the error page.
            message = '无法确认实名是否已保存。请稍后重新打开账号与安全核对，再决定是否提交。'
            if wants_json:
                return jsonify(error=message, unknown=True), 503
            return problem(503, '实名保存结果未知', message, '回去核对', '/' if home else with_from('/account', source), can_use=lambda _: False)
        audit('profile.realname', ident(g.user), {})
        account_return = with_from('/account', source)
        if not notify():
            return jsonify(next=account_return) if wants_json else redirect(account_return)
        if home:
            # The home page shows this once, instead of the account page showing it days later.
            session['home_note'] = [f'实名已保存，各平台显示为 {real}。历史任务和文件归属不变。', int(time.time())]
            return jsonify(next='/') if wants_json else redirect('/')
        flash(f'实名已保存（{cohort} 届 · 导师 {advisor}），各平台显示为 {real}。历史任务和文件归属不变。')
        return redirect(account_return)

    install_administration(app, authenticated, portal_required, notify, audit)
    install_network(app, authenticated, audit)
    return app
