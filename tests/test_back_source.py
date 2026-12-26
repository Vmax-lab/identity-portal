"""Return-to-source-site navigation (?from=mission / ?from=amax -> template `back`).

`back` ({name, url}) comes strictly from the configured catalog URL + /resume,
never from any URL query/form value, survives profile saves, validation/network
errors and password-change re-login, and is omitted whenever no valid source is present.
"""
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import time
import unittest

from flask import template_rendered

from identity.directory import DirectoryError
from identity.network import NetworkError
import test_http_permissions as fixtures
from test_network import FakeNetwork


@contextmanager
def captured_templates(app):
    recorded = []

    def record(sender, template, context, **extra):
        recorded.append((template.name, context))

    template_rendered.connect(record, app)
    try:
        yield recorded
    finally:
        template_rendered.disconnect(record, app)


class BackSourceTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.network = FakeNetwork()
        self.app.extensions['headscale'] = self.network
        self.directory.members[2]['attributes']['portal'].update(
            headscale_user_id='202', grants={'network': {'state': 'allow'}})

    def fetch(self, path, **kwargs):
        with captured_templates(self.app) as templates:
            response = self.client.get(path, **kwargs)
        return response, templates[-1] if templates else (None, {})

    def post_captured(self, path, headers=None, **data):
        merged_headers = {'Origin': 'http://localhost', **(headers or {})}
        with captured_templates(self.app) as templates:
            response = self.client.post(path, data={'csrf': 'synthetic-csrf', **data}, headers=merged_headers)
        return response, templates[-1] if templates else (None, {})

    def test_account_passes_back_for_known_sources_and_omits_when_absent(self):
        self.login(2)
        for source, expected in (
            ('mission', {'name': 'Mission', 'url': 'https://mission.example/resume'}),
            ('amax', {'name': 'STARGATE', 'url': 'https://compute.example/resume'}),
        ):
            response, (tpl, ctx) = self.fetch(f'/account?from={source}')
            self.assertEqual((response.status_code, tpl), (200, 'account.html'))
            self.assertEqual(ctx['back'], expected)
            self.assertIn(f'<a class="back-to" href="{expected["url"]}">返回 {expected["name"]}</a>', response.text)

        plain, (_, ctx_plain) = self.fetch('/account')
        self.assertEqual(plain.status_code, 200)
        self.assertNotIn('back', ctx_plain)
        self.assertNotIn('class="back-to"', plain.text)

    def test_forged_external_source_and_extra_url_params_are_never_accepted(self):
        self.login(2)
        for bogus in (
            'https://evil.example', '//evil.example', 'http://evil.example/resume',
            'javascript:alert(1)', 'mission/evil', 'media', 'network', 'portal', '',
        ):
            response, (_, ctx) = self.fetch('/account?from=' + bogus)
            self.assertEqual(response.status_code, 200, bogus)
            self.assertNotIn('back', ctx, bogus)
            self.assertNotIn('evil.example', response.text, bogus)

        # Extra URL/return/next parameters never override the configured catalog URL.
        response, (_, ctx) = self.fetch(
            '/account?from=mission&url=https://evil.example&return=https://evil.example&next=https://evil.example')
        self.assertEqual(ctx['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertNotIn('evil.example', response.text)

        # External Referer carrying ?from=mission is ignored.
        ext_resp, (_, ext_ctx) = self.fetch('/account', headers={'Referer': 'https://evil.example/account?from=mission'})
        self.assertEqual(ext_resp.status_code, 200)
        self.assertNotIn('back', ext_ctx)

        # Missing catalog entry safely omits back instead of fabricating a URL.
        self.directory.apps = [a for a in self.directory.apps if a['id'] != 'mission']
        missing_resp, (_, missing_ctx) = self.fetch('/account?from=mission')
        self.assertEqual(missing_resp.status_code, 200)
        self.assertNotIn('back', missing_ctx)

    def test_back_survives_profile_save_validation_error_pending_sync_and_directory_error(self):
        self.login(2)
        # 1. Validation error via same-origin Referer keeps back on the 400 re-render.
        bad, (_, ctx_bad) = self.post_captured(
            '/account/profile', cohort='bad', advisor='示例导师', real_name='示例成员',
            headers={'Referer': 'http://localhost/account?from=mission'})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(ctx_bad['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertIn('返回 Mission', bad.text)

        # 2. Validation error via explicit hidden form field also keeps back.
        bad2, (_, ctx_bad2) = self.post_captured(
            '/account/profile', cohort='bad', advisor='示例导师', real_name='示例成员', **{'from': 'amax'})
        self.assertEqual(bad2.status_code, 400)
        self.assertEqual(ctx_bad2['back'], {'name': 'STARGATE', 'url': 'https://compute.example/resume'})

        # 3. Successful save redirects back to /account?from=mission and preserves back.
        saved = self.client.post(
            '/account/profile',
            data={'csrf': 'synthetic-csrf', 'cohort': '25', 'advisor': '示例导师', 'real_name': '示例成员'},
            headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/account?from=mission'})
        self.assertEqual((saved.status_code, saved.location), (302, '/account?from=mission'))
        landed, (_, ctx_landed) = self.fetch(saved.location)
        self.assertEqual(ctx_landed['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertIn('返回 Mission', landed.text)

        # 4. Pending projection sync still redirects to /account?from=amax.
        self.app.extensions['publish'] = lambda **opts: False
        pending = self.post('/account/profile', cohort='25', advisor='示例导师', real_name='示例成员', **{'from': 'amax'})
        self.assertEqual((pending.status_code, pending.location), (302, '/account?from=amax'))

        # 5. Directory outage on save points 回去核对 to /account?from=mission without extra directory reads.
        with patch.object(self.directory, 'update_portal', side_effect=DirectoryError('down')), \
                patch.object(self.directory, 'applications', side_effect=AssertionError):
            outage = self.client.post(
                '/account/profile',
                data={'csrf': 'synthetic-csrf', 'cohort': '25', 'advisor': '示例导师', 'real_name': '示例成员'},
                headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/account?from=mission'})
        self.assertEqual(outage.status_code, 503)
        self.assertIn('href="/account?from=mission"', outage.text)

        # 6. Without from, save keeps plain /account with no back.
        self.app.extensions['publish'] = lambda **opts: True
        plain_save = self.post('/account/profile', cohort='25', advisor='示例导师', real_name='示例成员')
        self.assertEqual((plain_save.status_code, plain_save.location), (302, '/account'))

    def test_password_change_preserves_from_across_authentik_and_relogin(self):
        self.login(2)
        # Explicit ?from=mission.
        resp = self.client.get('/account/password?from=mission')
        self.assertEqual(resp.status_code, 302)
        target = urlsplit(resp.location)
        self.assertEqual((target.netloc, target.path), ('identity.example', '/if/flow/default-password-change/'))
        self.assertEqual(parse_qs(target.query), {'next': ['http://localhost/account?from=mission']})

        # Same-origin Referer from /account?from=amax (works before templates add ?from= to the link).
        resp_ref = self.client.get('/account/password', headers={'Referer': 'http://localhost/account?from=amax'})
        self.assertEqual(parse_qs(urlsplit(resp_ref.location).query), {'next': ['http://localhost/account?from=amax']})

        # Custom safe local next keeps from.
        resp_net = self.client.get('/account/password?from=amax&next=/network')
        self.assertEqual(parse_qs(urlsplit(resp_net.location).query), {'next': ['http://localhost/network?from=amax']})

        # Forged from or forged next never leaves this site.
        for bad_path, expected_next in (
            ('/account/password?from=https://evil.example', 'http://localhost/account'),
            ('/account/password?from=mission&next=https://evil.example', 'http://localhost/account?from=mission'),
            ('/account/password?from=mission&next=//evil.example', 'http://localhost/account?from=mission'),
        ):
            r = self.client.get(bad_path)
            self.assertEqual(parse_qs(urlsplit(r.location).query), {'next': [expected_next]}, bad_path)
            self.assertNotIn('evil.example', r.location)

        # Full round-trip: password change invalidates old session -> gate -> OIDC login -> /account?from=mission with back!
        self.directory.members[2]['password_change_date'] = '2026-06-01T00:00:00Z'
        gate = self.client.get('/account?from=mission')
        self.assertEqual(gate.status_code, 401)
        self.assertIn('/auth/login?next=%2Faccount%3Ffrom%3Dmission', gate.text)
        oidc = self.app.extensions['authlib.integrations.flask_client'].identity
        with patch.object(oidc, 'authorize_redirect', return_value=('', 302)):
            self.assertEqual(self.client.get('/auth/login?next=%2Faccount%3Ffrom%3Dmission').status_code, 302)
        self.app.extensions['publish']()
        token = {'userinfo': {'portal_pk': 2, 'team_id': 'id2', 'sid': 'test-login',
                              'auth_time': int(time.time())}, 'id_token': 'synthetic'}
        with patch.object(oidc, 'authorize_access_token', return_value=token):
            cb = self.client.get('/auth/callback?code=c&state=s')
        self.assertEqual((cb.status_code, cb.location), (302, '/account?from=mission'))
        returned, (_, ctx_ret) = self.fetch(cb.location)
        self.assertEqual(returned.status_code, 200)
        self.assertEqual(ctx_ret['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertIn('返回 Mission', returned.text)

    def test_network_pages_pass_and_preserve_back_without_weakening_permissions(self):
        # Member 3 may view devices. A return target never grants enrollment.
        self.login(3)
        response, (template, context) = self.fetch('/network?from=mission')
        self.assertEqual((response.status_code, template), (200, 'network.html'))
        self.assertEqual(context['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertFalse(context['can_enroll'])
        self.assertEqual(self.client.get('/network/new?from=mission').status_code, 403)
        self.assertEqual(self.post('/network/key', **{'from': 'mission'}).status_code, 403)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.network.calls))

        self.login(2)
        # GET /network with valid from, without from, and with hostile from.
        resp, (tpl, ctx) = self.fetch('/network?from=amax')
        self.assertEqual((resp.status_code, tpl), (200, 'network.html'))
        self.assertEqual(ctx['back'], {'name': 'STARGATE', 'url': 'https://compute.example/resume'})
        plain, (_, ctx_plain) = self.fetch('/network')
        self.assertEqual(plain.status_code, 200)
        self.assertNotIn('back', ctx_plain)
        hostile, (_, ctx_hostile) = self.fetch('/network?from=https://evil.example')
        self.assertEqual(hostile.status_code, 200)
        self.assertNotIn('back', ctx_hostile)

        # /network/new and POST /network/key inherit from via query or same-origin Referer.
        new_resp, (new_tpl, new_ctx) = self.fetch('/network/new', headers={'Referer': 'http://localhost/network?from=mission'})
        self.assertEqual((new_resp.status_code, new_tpl), (200, 'network-new.html'))
        self.assertEqual(new_ctx['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})

        key_resp, (key_tpl, key_ctx) = self.post_captured(
            '/network/key', os='unix', headers={'Referer': 'http://localhost/network/new?from=mission'})
        self.assertEqual((key_resp.status_code, key_tpl), (200, 'network-key.html'))
        self.assertEqual(key_ctx['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})

        # Device rename/expire/key-revoke redirects keep ?from=amax.
        renamed = self.client.post(
            '/network/node', data={'csrf': 'synthetic-csrf', 'id': '20', 'action': 'rename', 'name': 'my-laptop'},
            headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/network?from=amax'})
        self.assertEqual((renamed.status_code, renamed.location), (302, '/network?from=amax'))
        revoked = self.client.post(
            '/network/key/revoke', data={'csrf': 'synthetic-csrf', 'id': '22'},
            headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/network?from=amax'})
        self.assertEqual((revoked.status_code, revoked.location), (302, '/network?from=amax'))

        # Validation error on /network/node keeps back and returns to /network?from=mission.
        bad_name, (_, bad_ctx) = self.post_captured(
            '/network/node', id='20', action='rename', name='BAD NAME!',
            headers={'Referer': 'http://localhost/network?from=mission'})
        self.assertEqual(bad_name.status_code, 400)
        self.assertEqual(bad_ctx['back'], {'name': 'Mission', 'url': 'https://mission.example/resume'})
        self.assertIn('href="/network?from=mission"', bad_name.text)

        # Network outage on POST /network/node points 回到设备列表核对 to /network?from=mission.
        def down(method, path, data=None):
            raise NetworkError('操作结果尚未确认，请先刷新列表核对，不要重复提交。')

        self.network.call = down
        outage = self.client.post(
            '/network/node', data={'csrf': 'synthetic-csrf', 'id': '20', 'action': 'expire'},
            headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/network?from=mission'})
        self.assertEqual(outage.status_code, 503)
        self.assertIn('href="/network?from=mission"', outage.text)

    def test_register_preserves_valid_from_only(self):
        r1 = self.client.get('/register?from=mission')
        self.assertEqual(parse_qs(urlsplit(r1.location).query), {'next': ['http://localhost/account?from=mission']})
        r2 = self.client.get('/register?from=https://evil.example')
        self.assertEqual(parse_qs(urlsplit(r2.location).query), {'next': ['http://localhost/account']})


if __name__ == '__main__':
    unittest.main()
