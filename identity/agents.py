"""Narrow machine API: media provisioning has no account-management privilege."""
from functools import wraps
import hmac
import time
from flask import Blueprint, abort, current_app, jsonify, request
from .policy import desired_decision, provisioning_revision
from .projection import epoch


def media_api():
    api = Blueprint('media_agent', __name__, url_prefix='/internal/media')

    @api.before_request
    def authenticate():
        expected = current_app.extensions['portal_config'].get('media_agent_token', '')
        supplied = request.headers.get('Authorization', '').removeprefix('Bearer ')
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(403)

    @api.get('/desired')
    def desired():
        directory = current_app.extensions['directory']
        application = next(a for a in directory.applications() if a['id'] == 'media')
        users = []
        for user in directory.users():
            attrs = user['attributes']['portal']
            # These administrators explicitly remain outside this migration.
            if attrs.get('legacy_media'):
                continue
            access = desired_decision(user, application)
            applied = attrs.get('provisioning', {}).get('media', {})
            if not access['allowed'] and not applied:
                continue
            users.append({'id': attrs['id'], 'username': user['username'],
                          'allowed': access['allowed'], 'expires_at': access.get('expires_at'),
                          'revision': provisioning_revision(user, application), 'epoch': epoch(user),
                          'external_id': applied.get('external_id')})
        return jsonify(users=users, generated_at=time.time(), lease_seconds=90)

    @api.post('/applied')
    def applied():
        directory = current_app.extensions['directory']
        store = current_app.extensions['workflow']
        data = request.get_json()
        if not isinstance(data, dict) or data.get('state') not in ('applied', 'failed'):
            abort(400)
        user = directory.by_id(data.get('user_id'))
        if not user or user['attributes']['portal'].get('legacy_media'):
            abort(403)
        application = next(a for a in directory.applications() if a['id'] == 'media')
        if data.get('revision') != provisioning_revision(user, application):
            return jsonify(retry=True), 409
        external_id = str(data.get('external_id') or '')
        if external_id and (len(external_id) > 64 or not external_id.isalnum()):
            abort(400)
        before = user['attributes']['portal'].get('provisioning', {}).get('media', {})
        def update(attrs):
            check = {**user, 'attributes': {'portal': attrs}}
            if data['revision'] != provisioning_revision(check, application):
                abort(409)
            attrs.setdefault('provisioning', {})['media'] = {
                'revision': data['revision'], 'state': data['state'], 'external_id': external_id or None,
                'updated_at': time.time(), 'valid_until': time.time()+90,
                'error': '媒体服务未完成操作，请检查执行器。' if data['state'] == 'failed' else ''}
        directory.update_portal(user['pk'], update)
        if any(before.get(key) != data.get(key) for key in ('revision', 'state', 'external_id')):
            current_app.extensions['publish'](wait=0)
            store.audit('media-agent', 'media.'+data['state'], data['user_id'], {'revision': data['revision']})
        return jsonify(ok=True)

    return api
