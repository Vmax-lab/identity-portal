"""Narrow credential exchange for the compute CLI; LDAP owns password checking."""
import hashlib
import hmac
import time
from flask import Blueprint, abort, current_app, jsonify, request
from ldap3 import Connection, Server
from ldap3.core.exceptions import LDAPException
from ldap3.utils.dn import escape_rdn
from .policy import decision
from .projection import epoch


def ldap_authenticate(settings, username, password):
    if not password:
        return False
    server = Server(settings['host'], port=settings['port'], connect_timeout=3)
    connection = Connection(server, user='cn='+escape_rdn(username)+',ou=users,'+settings['base_dn'],
                            password=password, receive_timeout=8, raise_exceptions=False)
    try:
        return bool(connection.bind())
    except LDAPException:
        abort(503, description='账号服务暂时无法连接，请稍后重试。')
    finally:
        connection.unbind()


def client_api():
    api = Blueprint('client_login', __name__, url_prefix='/internal/clients')

    @api.post('/amax/login')
    def login():
        config = current_app.extensions['portal_config']
        expected = config.get('cli_bridge_key', '')
        supplied = request.headers.get('Authorization', '').removeprefix('Bearer ')
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(403)
        data = request.get_json(silent=True) or {}
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or not isinstance(password, str) or not 1 <= len(username) <= 64 or not 1 <= len(password) <= 128:
            abort(401)
        store = current_app.extensions['workflow']
        now = time.time()
        key = hashlib.sha256(username.casefold().encode()).hexdigest()
        with store.connect(write=True) as db:
            db.execute('DELETE FROM login_attempts WHERE at<?', (now-300,))
            if db.execute('SELECT count(*) FROM login_attempts WHERE identity=?', (key,)).fetchone()[0] >= 10 or db.execute('SELECT count(*) FROM login_attempts WHERE at>?', (now-60,)).fetchone()[0] >= 100:
                abort(429)
            db.execute('INSERT INTO login_attempts VALUES(?,?)', (key, now))
        directory = current_app.extensions['directory']
        user = next((u for u in directory.users() if u['username'] == username), None)
        application = next(a for a in directory.applications() if a['id'] == 'amax')
        if not user or not decision(user, application)['allowed'] or not ldap_authenticate(config['cli_ldap'], username, password):
            abort(401)
        user = directory.user(user['pk'])
        if not decision(user, application)['allowed']:
            abort(401)
        # Include the post-authentication epoch (legacy hash upgrades are transparent).
        if not config.get('projection') or not current_app.extensions['publish']():
            return jsonify(error='账号信息尚未同步，请稍后重试。'), 503
        return jsonify(id=user['attributes']['portal']['id'], epoch=epoch(user))

    return api
