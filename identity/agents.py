"""Narrow machine API: media provisioning has no account-management privilege."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import hmac
import json
import os
import re
import tempfile
import time
from urllib.parse import urlsplit

from flask import Blueprint, abort, current_app, jsonify, request
from .directory import DirectoryError
from .policy import (MEDIA_LEASE_SECONDS, desired_decision, media_deadline,
                     media_lease, provisioning_revision)
from .projection import epoch


def media_server(application):
    # Only the configured HTTPS origin can receive the login form.
    try:
        url = urlsplit(application.get('url') or '')
        if url.scheme == 'https' and url.port != 0 and re.fullmatch(r'[a-zA-Z0-9.-]+(?::\d+)?', url.netloc):
            return 'https://' + url.netloc
    except ValueError:
        pass


def media_application():
    return next((a for a in current_app.extensions['directory'].applications() if a['id'] == 'media'), {})


def media_binding(user, application):
    if not desired_decision(user, application)['allowed']:
        return None, None
    attrs = user['attributes']['portal']
    applied = attrs.get('provisioning', {}).get('media', {})
    revision = provisioning_revision(user, application)
    binding = dict(team_id=attrs['id'], external_id=applied.get('external_id'), epoch=epoch(user), revision=revision)
    deadline = None
    if (applied.get('state') == 'applied' and applied.get('revision') == revision
            and re.fullmatch('[0-9a-f]{32}', applied.get('external_id') or '')):
        deadline = media_deadline(attrs, applied, time.time())
    return binding, deadline


def confirm_media(attrs, applied, now):
    path, marker = media_lease(attrs, applied)
    # The parent is a provisioned, private runtime directory with an inherited
    # reader group. Publish only a complete file, never truncate the live one.
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as temp:
        try:
            json.dump({'binding': marker, 'confirmed_at': now}, temp, allow_nan=False)
            temp.flush()
            os.fchmod(temp.fileno(), 0o640)
            os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)


def media_api():
    api = Blueprint('media_agent', __name__, url_prefix='/internal/media')
    bindings = {}
    collected = 0

    @api.before_request
    def authenticate():
        expected = current_app.extensions['portal_config'].get('media_agent_token', '')
        supplied = request.headers.get('Authorization', '').removeprefix('Bearer ')
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(403)

    @api.get('/desired')
    def desired():
        nonlocal bindings, collected
        directory = current_app.extensions['directory']
        with directory.lock:
            bindings.clear()
            started, last_write = time.time(), directory.last_write
        # Read live without holding up revocations. Only keep existing bindings.
        unchanged = {}
        application = next(a for a in directory.applications() if a['id'] == 'media')
        users = []
        for user in directory.users():
            attrs = user['attributes']['portal']
            access = desired_decision(user, application)
            applied = attrs.get('provisioning', {}).get('media', {})
            if not access['allowed'] and not applied:
                continue
            revision = provisioning_revision(user, application)
            if applied.get('state') == 'applied' and applied.get('revision') == revision:
                unchanged[attrs['id']] = {k: applied.get(k) for k in ('revision', 'external_id', 'updated_at')}
            users.append({'id': attrs['id'], 'username': user['username'],
                          'allowed': access['allowed'], 'expires_at': access.get('expires_at'),
                          'revision': revision, 'epoch': epoch(user),
                          'external_id': applied.get('external_id')})
        with directory.lock:
            if last_write != directory.last_write or collected > started:
                abort(503)
            bindings, collected = unchanged, time.time()
            return jsonify(users=users, generated_at=collected, lease_seconds=MEDIA_LEASE_SECONDS)

    @api.post('/applied')
    def applied():
        directory = current_app.extensions['directory']
        store = current_app.extensions['workflow']
        data = request.get_json()
        if not isinstance(data, dict) or data.get('state') not in ('applied', 'failed'):
            abort(400)
        external_id = str(data.get('external_id') or '')
        if external_id and (len(external_id) > 64 or not external_id.isalnum()):
            abort(400)
        report = {'revision': data.get('revision'), 'state': data['state'],
                  'external_id': external_id or None}
        with directory.lock:
            # Only the first matching report can renew an already live lease locally.
            uid = data.get('user_id')
            previous = bindings.pop(uid, None) if isinstance(uid, str) else None
            now = time.time()
            if (previous and directory.last_write < collected and 0 <= now - collected <= 5
                    and report['state'] == 'applied' and report['revision'] == previous['revision']
                    and report['external_id'] == previous['external_id']
                    and media_deadline({'id': uid}, previous, now) is not None):
                try:
                    confirm_media({'id': uid}, previous, now)
                except (OSError, ValueError):
                    return jsonify(retry=True), 503
                return jsonify(ok=True)
            user = directory.by_id(data.get('user_id'))
            if not user:
                abort(403)
            application = next(a for a in directory.applications() if a['id'] == 'media')
            if report['revision'] != provisioning_revision(user, application):
                return jsonify(retry=True), 409
            changed = False
            member = None

            def update(attrs):
                nonlocal changed, member
                if attrs.get('id') != data['user_id']:
                    abort(403)
                if report['revision'] != provisioning_revision({**user, 'attributes': {'portal': attrs}}, application):
                    abort(409)
                member = attrs
                current = attrs.get('provisioning', {}).get('media', {})
                if all(current.get(k) == v for k, v in report.items()):
                    return
                changed = True
                attrs.setdefault('provisioning', {})['media'] = {
                    **report, 'updated_at': time.time(),
                    'error': '媒体服务未完成操作，请检查执行器。' if report['state'] == 'failed' else ''}

            directory.update_portal(user['pk'], update)
            if changed:
                store.audit('media-agent', 'media.'+data['state'], data['user_id'], {'revision': data['revision']})
            recovered = False
            if report['state'] == 'applied':
                applied_record = member['provisioning']['media']
                now = time.time()
                recovered = media_deadline(member, applied_record, now) is None
                try:
                    confirm_media(member, applied_record, now)
                except (OSError, ValueError):
                    return jsonify(retry=True), 503
            if changed or recovered:
                current_app.extensions['publish'](wait=0)
        return jsonify(ok=True)

    def fields(*keys):
        data = request.get_json()
        if (not isinstance(data, dict) or set(data) != set(keys) or
                any(not isinstance(v, str) or (k not in ('purpose', 'callback')
                    and not re.fullmatch('[A-Za-z0-9_-]{43}', v)) for k, v in data.items())):
            abort(400)
        return data

    @api.post('/sso/begin')
    def begin():
        data = fields('state', 'challenge', 'purpose', 'callback')
        server = media_server(media_application())
        if not server or data['callback'] != server+'/sso/callback' or data['purpose'] not in ('home', 'pair'):
            abort(400)
        return jsonify(transaction=current_app.extensions['workflow'].media_begin(**data))

    def live(ref, *, issuing=False):
        record = current_app.extensions['workflow'].media_session(ref)
        if not record:
            return None
        try:
            user = current_app.extensions['directory'].user(record['user_pk'])
        except DirectoryError as error:
            if error.status_code != 404:
                raise
            return None
        application = media_application()
        server = media_server(application)
        binding, deadline = media_binding(user, application)
        # A catalogue update can pause new logins while the same viewer remains entitled.
        previous = json.loads(record['binding'])
        if (not server or record['callback'] != server+'/sso/callback' or not binding
                or any(binding[k] != previous[k] for k in ('team_id', 'external_id', 'epoch'))
                or (issuing and binding['revision'] != previous['revision'])
                or binding['epoch'] != json.loads(record['token']).get('identity_epoch')):
            return None
        return dict(**binding, purpose=record['purpose'], login_expires=record['expires'], lease_until=deadline)

    @api.post('/sso/redeem')
    def redeem():
        data = fields('transaction', 'ticket', 'verifier')
        challenge = urlsafe_b64encode(sha256(data['verifier'].encode()).digest()).decode().rstrip('=')
        ref = current_app.extensions['workflow'].media_redeem(data['transaction'], data['ticket'], challenge)
        result = live(ref, issuing=True) if ref else None
        if not result or not result['lease_until']:
            abort(403)
        return jsonify(**result, login_ref=ref)

    @api.post('/sso/status')
    def status():
        result = live(fields('login_ref')['login_ref'])
        return jsonify(active=bool(result), **(result or {}))

    return api
