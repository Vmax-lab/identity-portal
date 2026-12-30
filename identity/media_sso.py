"""Loopback-only browser sign-in. Playback and account synchronization never wait for it."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import logging
import os
import re
import secrets
import threading
import time

from flask import Flask, abort, jsonify, redirect, request
import requests
from werkzeug.serving import WSGIRequestHandler, make_server

from .media_worker import OFFLINE_GRACE, MediaWorker


COOKIE = '__Host-media-sso'
BINDING = ('team_id', 'external_id', 'epoch', 'revision', 'purpose')


def random_id():
    return secrets.token_urlsafe(32)


class MediaSSO:
    def __init__(self, worker):
        # Do not share the synchronizer's HTTP session across request threads.
        self.worker = MediaWorker(worker.config)
        self.origin = worker.config['media_origin'].rstrip('/')
        self.portal_url = worker.config['portal_url'].rstrip('/')
        if not all(re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::\d+)?', origin)
                   for origin in (self.origin, self.portal_url)):
            raise ValueError('Configure HTTPS origins for media sign-in')
        self.path = worker.path.with_suffix('.web.json')
        self.devices = json.loads(self.path.read_text()) if self.path.exists() else {}
        offset = time.monotonic() - time.time()
        self.deadlines = {dev: row['confirmed'] + offset + OFFLINE_GRACE for dev, row in self.devices.items()}
        self.pending = {}
        self.lock = threading.Lock()
        self.app = self.routes()

    def save(self):
        tmp = self.path.with_suffix('.new')
        with open(tmp, 'w', opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            json.dump(self.devices, stream)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(self.path)

    def portal(self, action, data):
        return self.worker.call('portal', 'POST', '/sso/'+action, data)

    def jelly(self, method, path, body=None, device=None):
        if device:
            auth = f'Client="Pilipala", Device="Web", DeviceId="{device}", Version="1"'
        else:
            auth = 'Token="'+self.worker.config['jellyfin_key']+'"'
        with requests.Session() as http:
            http.trust_env = False
            r = http.request(method, 'http://127.0.0.1:8097'+path, json=body, allow_redirects=False,
                             headers={'Authorization': 'MediaBrowser '+auth}, timeout=(2, 5))
        if r.status_code == 404 and path.startswith('/Devices/Info?'):
            return None
        if r.status_code != (204 if method == 'DELETE' else 200):
            raise RuntimeError('Media sign-in unavailable')
        return r.json() if method != 'DELETE' else None

    def verify(self, grant):
        current = self.portal('status', {'login_ref': grant['login_ref']})
        if current.get('active') is not True or any(current[k] != grant[k] for k in BINDING):
            abort(403)
        uid = current['external_id']
        if not re.fullmatch('[a-f0-9]{32}', uid):
            abort(403)
        viewer = self.jelly('GET', '/Users/'+uid)
        # Synchronization publishes an atomic snapshot. Do not hold its write path over network calls.
        entry = json.loads(self.worker.path.read_text())['users'].get(current['team_id'], {})
        now = time.time()
        if (not current.get('lease_until') or current['lease_until'] <= now or current['login_expires'] <= now
                or not 0 < entry.get('lease_until', 0)-now <= 90 or entry.get('pending')
                or entry.get('allowed_at') is None or entry['allowed_at'] > now or entry.get('reported_id') != uid
                or any(entry.get(k) != current[k] for k in ('external_id', 'epoch', 'revision'))
                or viewer['Id'] != uid or viewer['Name'] != entry['username']
                or not self.worker.ordinary(viewer) or viewer['Policy'].get('IsDisabled') is not False
                or not self.worker.matches_viewer(viewer['Policy'])):
            abort(403)
        return current

    def connect(self, grant, server):
        dev = 'web-' + secrets.token_hex(24)
        uid = grant['external_id']
        code = self.jelly('POST', '/QuickConnect/Initiate', device=dev)
        if not re.fullmatch('[0-9]{6}', code['Code']):
            abort(503)
        # Persist the revocation target before authorization can create a session.
        with self.lock:
            self.devices[dev] = dict(uid=uid, ref=grant['login_ref'], confirmed=time.time(),
                                     expires=grant['login_expires'], delivered=False)
            self.deadlines[dev] = time.monotonic() + OFFLINE_GRACE
            self.save()
            receipt = self.put('ack', dev, 60)
        try:
            if self.jelly('POST', '/QuickConnect/Authorize?code='+code['Code']+'&userId='+uid) is not True:
                abort(403)
            result = self.jelly('POST', '/Users/AuthenticateWithQuickConnect', {'Secret': code['Secret']}, device=dev)
            info = result['SessionInfo']
            if (result['ServerId'] != server or result['User']['Id'] != uid or info['UserId'] != uid
                    or info['DeviceId'] != dev or not result.get('AccessToken')):
                abort(403)
            self.verify(grant)
            return result, receipt
        except Exception:
            with self.lock:
                self.pending.pop(receipt, None)
            raise

    def revoke(self, dev, uid):
        if not re.fullmatch('web-[a-f0-9]{48}', dev):
            raise ValueError('Unexpected device')
        info = self.jelly('GET', '/Devices/Info?id='+dev)
        if info is not None:
            if info['Id'] != dev or info['LastUserId'] != uid:
                raise ValueError('Device ownership changed')
            self.jelly('DELETE', '/Devices?id='+dev)
        with self.lock:
            del self.devices[dev]
            del self.deadlines[dev]
            self.save()

    def sweep(self):
        with self.lock:
            self.prune()
            waiting = {value for phase, value, _ in self.pending.values() if phase == 'ack'}
            devices = [(k, v.copy()) for k, v in self.devices.items() if k not in waiting]
        for dev, record in devices:
            try:
                now = time.time()
                if record['delivered'] and now < record['expires']:
                    try:
                        status = self.portal('status', {'login_ref': record['ref']})
                        if status['active'] is True and status['external_id'] == record['uid']:
                            with self.lock:
                                self.devices[dev]['confirmed'] = now
                                self.deadlines[dev] = time.monotonic() + OFFLINE_GRACE
                                self.save()
                            continue
                    except (requests.RequestException, KeyError, ValueError):
                        if 0 <= now-record['confirmed'] < OFFLINE_GRACE and time.monotonic() < self.deadlines[dev]:
                            continue
                # A failed deletion must remain pending even if the portal goes offline next.
                with self.lock:
                    self.devices[dev]['delivered'] = False
                    self.save()
                self.revoke(dev, record['uid'])
            except Exception:
                logging.warning('Browser sign-out pending')

    def prune(self):
        now = time.monotonic()
        self.pending = {k:v for k,v in self.pending.items() if v[2] > now}

    def put(self, phase, value, lifetime):
        key = phase[0]+'.'+random_id()
        self.pending[key] = phase, value, time.monotonic()+lifetime
        return key

    def take(self, phase):
        key = request.cookies.get(COOKIE)
        with self.lock:
            self.prune()
            if key not in self.pending or self.pending[key][0] != phase:
                abort(403)
            if phase == 'callback' and request.form.get('state') != self.pending[key][1]['state']:
                abort(403)
            return self.pending.pop(key)[1]

    def routes(self):
        app = Flask(__name__)
        app.config['MAX_CONTENT_LENGTH'] = 2048

        def cookie(response, key=None):
            response.set_cookie(COOKIE, key or '', secure=True, httponly=True, samesite='Lax',
                                max_age=300 if key else 0)
            return response

        def fallback(reason='failed'):
            return cookie(redirect('/web/?password=1&reason='+reason, 303))

        @app.before_request
        def protect():
            if 'https://'+request.host != self.origin:
                abort(403)
            if request.method == 'POST':
                callback = request.path == '/sso/callback'
                if request.headers.get('Origin') != (self.portal_url if callback else self.origin):
                    abort(403)
                if not callback and request.headers.get('X-Media-SSO') != '1':
                    abort(403)

        @app.after_request
        def private(response):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
            response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'"
            return response

        @app.errorhandler(Exception)
        def failure(error):
            from werkzeug.exceptions import HTTPException
            if isinstance(error, HTTPException):
                return error
            if request.path in ('/sso/login', '/sso/pair', '/sso/callback'):
                return fallback()
            return jsonify(error='unavailable'), 503

        @app.get('/sso/login')
        @app.get('/sso/pair')
        def begin():
            if request.method != 'GET' or request.headers.get('Sec-Fetch-Dest', 'document') != 'document':
                abort(403)
            verifier, state = random_id(), random_id()
            purpose = 'pair' if request.path == '/sso/pair' else 'home'
            challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
            tx = self.portal('begin', dict(challenge=challenge, state=state, purpose=purpose,
                                           callback=self.origin+'/sso/callback'))['transaction']
            if not re.fullmatch('[A-Za-z0-9_-]{43}', tx):
                return fallback()
            with self.lock:
                self.prune()
                key = self.put('callback', dict(transaction=tx, state=state, verifier=verifier, purpose=purpose), 300)
            return cookie(redirect(self.portal_url+'/account/media/authorize?transaction='+tx, 303), key)

        @app.post('/sso/callback')
        def callback():
            pending = self.take('callback')
            if request.form.get('error') in ('denied', 'pending'):
                return fallback(request.form['error'])
            grant = self.portal('redeem', dict(transaction=pending['transaction'], ticket=request.form.get('ticket'),
                                               verifier=pending['verifier']))
            if grant['purpose'] != pending['purpose']:
                return fallback()
            with self.lock:
                key = self.put('finish', grant, 60)
            return cookie(redirect('/web/', 303), key)

        @app.post('/sso/finish')
        def finish():
            data = request.get_json()
            if not isinstance(data, dict) or set(data) != {'existing'} or type(data['existing']) is not bool:
                abort(400)
            grant = self.take('finish')
            server = self.jelly('GET', '/System/Info/Public')['Id']
            self.verify(grant)
            result = dict(server=server, user=grant['external_id'], purpose=grant['purpose'])
            key = None
            if not data['existing']:
                result['auth'], key = self.connect(grant, server)
            return cookie(jsonify(result), key)

        @app.post('/sso/ack')
        def ack():
            dev = self.take('ack')
            with self.lock:
                self.devices[dev]['delivered'] = True
                self.save()
            return cookie(app.response_class(status=204))

        return app


def start(worker):
    class Quiet(WSGIRequestHandler):
        def log(self, *args, **kwargs):
            pass

    sso = MediaSSO(worker)
    def watch():
        while True:
            sso.sweep()
            time.sleep(15)

    threading.Thread(target=watch, daemon=True).start()
    server = make_server('127.0.0.1', 8098, sso.app, threaded=True, request_handler=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
