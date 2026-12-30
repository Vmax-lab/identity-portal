import json
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import requests
from identity.media_worker import MediaWorker, main
from identity.media_sso import MediaSSO


class BrowserTests(unittest.TestCase):
    media = 'https://media.example'
    portal = 'https://portal.example'
    uid = 'a' * 32

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.worker = MediaWorker(dict(portal_url=self.portal, media_origin=self.media,
            state=str(Path(temp.name)/'jellyfin.json'), excluded_ids=[], enabled_folders=['b'*32]))
        self.binding = dict(team_id='member', external_id=self.uid, epoch='epoch', revision='r1')
        self.entry = dict(self.binding, username='viewer', reported_id=self.uid,
                          allowed_at=time.time(), lease_until=time.time()+90)
        self.worker.state['users']['member'] = self.entry
        self.worker.save()
        self.viewer = dict(Id=self.uid, Name='viewer', Policy=dict(self.worker.viewer, IsDisabled=False))
        self.grant = dict(self.binding, login_ref='L'*43, purpose='home',
                          lease_until=time.time()+90, login_expires=time.time()+86400*4)
        self.active = True
        self.devices = {'tv': self.uid}
        self.key = 'synthetic-only'
        self.restart()

    def restart(self):
        self.sso = MediaSSO(self.worker)
        self.sso.portal = self.agent
        self.sso.jelly = self.jelly
        self.client = self.sso.app.test_client()

    def agent(self, action, data):
        if action == 'begin':
            self.begin = data
            return dict(transaction='t'*43)
        if action == 'redeem':
            return self.grant.copy()
        if self.active is None:
            raise requests.Timeout()
        return dict(self.grant, active=self.active)

    def jelly(self, method, path, body=None, device=None):
        if path == '/System/Info/Public':
            return dict(Id='fixture')
        if path == '/Users/'+self.uid:
            return self.viewer
        if path == '/QuickConnect/Initiate':
            self.dev = device
            return dict(Code='123456', Secret='fixture-secret')
        if path == '/QuickConnect/Authorize?code=123456&userId='+self.uid:
            self.devices[self.dev] = self.uid
            return True
        if path == '/Users/AuthenticateWithQuickConnect' and body == {'Secret':'fixture-secret'}:
            return dict(User=self.viewer, ServerId='fixture', AccessToken=self.key,
                        SessionInfo=dict(UserId=self.uid, DeviceId=self.dev))
        if path.startswith('/Devices/Info?id='):
            dev = path.split('=')[1]
            return dict(Id=dev, LastUserId=self.devices[dev])
        if method == 'DELETE' and path.startswith('/Devices?id='):
            del self.devices[path.split('=')[1]]
            return
        raise AssertionError(path.split('?')[0])

    def start(self, purpose='login'):
        response = self.client.get('/sso/'+purpose, base_url=self.media)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, self.portal+'/account/media/authorize?transaction='+'t'*43)
        self.assertEqual(self.begin['callback'], self.media+'/sso/callback')
        for expected in ['__Host-', 'Secure', 'HttpOnly', 'SameSite=Lax', 'Path=/']:
            self.assertIn(expected, response.headers['Set-Cookie'])
        return dict(state=self.begin['state'], ticket='k'*43)

    def callback(self, data, client=None, origin=None):
        return (client or self.client).post('/sso/callback', data=data, base_url=self.media,
                                             headers={'Origin': origin or self.portal})

    def post(self, path='finish', **data):
        return self.client.post('/sso/'+path, json=data, base_url=self.media,
                                headers={'Origin': self.media, 'X-Media-SSO': '1'})

    def authorize(self):
        response = self.callback(self.start())
        self.assertEqual(response.location, '/web/')
        self.assertNotIn(self.key, response.text)

    def test_no_browser_swap_or_extra_fields_and_one_delivery(self):
        data = self.start()
        self.assertEqual(self.callback(data, self.sso.app.test_client()).status_code, 403)
        self.assertEqual(self.callback(data, origin='https://other.invalid').status_code, 403)
        self.assertEqual(self.callback(dict(data,state='bad')).status_code, 403)
        self.assertEqual(self.callback(data).location, '/web/')
        self.assertEqual(self.callback(data).status_code, 403)
        self.assertEqual(self.client.post('/sso/finish', json={}, base_url=self.media).status_code, 403)
        self.assertEqual(self.post(user_id='someone').status_code, 400)
        result = self.post(existing=False)
        self.assertEqual(result.json['auth']['AccessToken'], self.key)
        self.assertIn('no-store', result.headers['Cache-Control'])
        self.assertEqual(self.post(existing=False).status_code, 403)
        self.assertEqual(self.post('ack').status_code, 204)
        self.assertNotIn(self.key, self.sso.path.read_text())
        self.active = False
        self.sso.sweep()
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_local_and_portal_state_checked_before_login(self):
        for target, key, bad in ((self.viewer, 'Name', 'renamed'), (self.viewer['Policy'], 'IsDisabled', True),
                                 (self.viewer['Policy'], 'IsAdministrator', True), (self.entry, 'lease_until', 1),
                                 (self.entry, 'epoch', 'changed'), (self.grant, 'lease_until', 1)):
            self.authorize()
            with patch.dict(target, {key:bad}):
                self.worker.save()
                self.assertNotEqual(self.post(existing=False).status_code, 200)
            self.worker.save()
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_pair_with_existing_login_creates_nothing(self):
        self.grant['purpose'] = 'pair'
        self.assertEqual(self.callback(self.start('pair')).location, '/web/')
        result = self.post(existing=True)
        self.assertEqual(result.json['purpose'], 'pair')
        self.assertNotIn('auth', result.json)
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_role_lost_during_exchange_blocks_delivery_and_retries_revoke(self):
        self.authorize()
        def revoke_before_delivery(*args, **kwargs):
            result = self.jelly(*args, **kwargs)
            if args[1] == '/Users/AuthenticateWithQuickConnect':
                self.active = False
            return result
        self.sso.jelly = revoke_before_delivery
        self.assertEqual(self.post(existing=False).status_code, 403)
        self.sso.sweep()
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_retry_after_disconnect_never_reuses_a_grant(self):
        self.authorize()
        self.active = None
        self.assertEqual(self.post(existing=False).status_code, 503)
        self.active = True
        self.assertEqual(self.post(existing=False).status_code, 403)
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_portal_unavailable_and_permission_denied_offer_password_login(self):
        with patch.object(self.sso, 'portal', side_effect=requests.Timeout()):
            response = self.client.get('/sso/login', base_url=self.media)
            self.assertEqual(response.location, '/web/?password=1&reason=failed')
        data = self.start()
        self.assertEqual(self.callback(dict(state=data['state'], error='denied')).location,
                         '/web/?password=1&reason=denied')

    def test_restart_revokes_unconfirmed_device_only_and_checks_ownership(self):
        self.authorize()
        self.assertEqual(self.post(existing=False).status_code, 200)
        self.restart()
        self.devices[self.dev] = 'another'
        self.sso.sweep()
        self.assertIn(self.dev, self.devices)
        self.devices[self.dev] = self.uid
        self.sso.sweep()
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_no_twelve_hour_cutoff_but_outage_bounded_across_restart(self):
        self.authorize()
        self.assertEqual(self.post(existing=False).status_code, 200)
        self.assertEqual(self.post('ack').status_code, 204)
        now = time.time()
        with patch('time.time', return_value=now+13*3600):
            self.sso.sweep()
            self.assertIn(self.dev, self.devices)
        self.active = None
        with patch('time.time', return_value=now+36*3600):
            self.restart()
            self.sso.sweep()
            self.assertIn(self.dev, self.devices)
        with patch('time.time', return_value=now+37*3600):
            self.sso.sweep()
            self.assertEqual(self.devices, {'tv': self.uid})

    def test_stalled_clock_during_status_outage(self):
        self.authorize()
        self.assertEqual(self.post(existing=False).status_code, 200)
        self.assertEqual(self.post('ack').status_code, 204)
        self.active = None
        with patch('time.monotonic', return_value=time.monotonic()+86401):
            self.sso.sweep()
        self.assertEqual(self.devices, {'tv': self.uid})

    def test_sso_bind_failure_does_not_interrupt_account_sync(self):
        path = self.worker.path.with_name('fixture.json')
        path.write_text(json.dumps(self.worker.config))
        with patch.dict('os.environ', MEDIA_CONFIG=str(path)), patch.object(MediaWorker, 'tick') as tick, \
                patch('threading.Thread.start'), self.assertLogs(level='ERROR'), \
                patch('identity.media_sso.make_server', side_effect=SystemExit(1)), \
                patch('time.sleep', side_effect=StopIteration), self.assertRaises(StopIteration):
            main()
        tick.assert_called_once()
