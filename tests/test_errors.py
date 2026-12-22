"""Failure pages say what happened and give one next step, by category; a write whose outcome is unknown says so and sends
the visitor to check first; API paths answer JSON; nothing internal leaks. The real-name forms keep what was typed and
put the error next to the field, and a real name saved from the home page is confirmed there once."""
from pathlib import Path
from unittest.mock import patch
import re
import unittest

from identity import app as portal
from identity.directory import DirectoryError
from identity.network import NetworkError
import test_gate
import test_http_permissions as fixtures
import test_network

DIST = Path(__file__).resolve().parent.parent / 'dist'
TITLE = re.compile(r'<h1 id="error-title">([^<]*)</h1>')


def card(page):
    """(title, primary action label, primary href) of the failure card."""
    title = TITLE.findall(page.text)
    action = re.findall(r'<a class="(?:button button-dark|btn dark)" href="([^"]*)">([^<]*)</a>', page.text)
    return (title[0] if title else None,) + ((action[0][1], action[0][0]) if action else (None, None))


class ErrorPageTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_next_refuses_dot_segments_plain_or_encoded(self):
        for value in ('/.//evil.example', '/./network', '/../network', '/a/../b', '/a/./b', '/a/.', '/a/..', '/.', '/..',
                      '/%2e/', '/%2E/network', '/%2e%2e/network', '/%2E%2e/x', '/a/%2e%2e/b', '/a/.%2e/b', '/a/%2e./b',
                      '/x%2f..%2fy', '/network/%2E'):
            self.assertEqual(portal.safe_next(value), '/', value)
        for value in ('/files/a.txt', '/v1.2/x', '/.well-known/x', '/a..b', '/...', '/network?back=../x', '/account?tab=security'):
            self.assertEqual(portal.safe_next(value), value, value)

    def test_each_category_has_its_own_title_and_next_step(self):
        self.login(2)
        page = self.client.get('/manage')
        self.assertEqual((page.status_code,) + card(page), (403, '当前账号没有这项权限', '查看我的平台', '/account'))
        self.assertIn('href="/">回到入口</a>', page.text)
        page = self.client.get('/no-such-page')
        self.assertEqual((page.status_code,) + card(page), (404, '没有这个页面', '回到入口', '/'))
        # A form address opened in the browser (POST-only) lands on the same card.
        page = self.client.get('/account/profile')
        self.assertEqual((page.status_code,) + card(page), (404, '没有这个页面', '回到入口', '/'))
        self.assertIn('href="/account">账号与安全</a>', page.text)
        # Refused before anything ran: the page says the submission did not take effect.
        page = self.client.post('/account/profile', data={'csrf': 'old', 'cohort': '23'}, headers={'Referer': 'http://localhost/account'})
        self.assertEqual((page.status_code,) + card(page), (403, '页面已过期', '刷新页面', '/account'))
        self.assertIn('刚才的提交没有生效', page.text)
        self.login(1)
        page = self.client.post('/manage/account', data={'csrf': 'synthetic-csrf', 'user_pk': '1', 'action': 'delete'},
                                headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/manage'})
        self.assertEqual((page.status_code,) + card(page), (400, '这一步没有完成', '返回修改', '/manage'))
        self.assertIn('不能停用或删除自己的账号。', page.text)

    def test_directory_failure_on_a_read_offers_retry_and_on_a_write_says_unknown(self):
        self.login(2)
        original = self.directory.user
        def unavailable(pk): raise DirectoryError('账号服务暂时无法连接，请稍后重试。', 503)
        self.directory.user = unavailable
        page = self.client.get('/account')
        self.assertEqual((page.status_code,) + card(page), (503, '账号服务暂时连不上', '重试', '/account'))
        self.directory.user = original
        def lost(*args, **kwargs): raise DirectoryError('账号服务暂时无法连接，请稍后重试。')
        # The directory is fully down by now: the card must still draw without asking it again.
        with patch.object(self.directory, 'update_portal', side_effect=lost), patch.object(self.directory, 'applications', side_effect=lost):
            page = self.client.post('/account/logout-all', data={'csrf': 'synthetic-csrf'},
                                    headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/account?tab=security'})
        self.assertEqual((page.status_code,) + card(page), (503, '这一步结果未知', '回去核对', '/account?tab=security'))
        self.assertIn('是否生效暂时无法确认', page.text)
        self.assertNotIn('重试</a>', page.text.split('</header>')[1])

    def test_unexpected_errors_render_the_card_without_internals_and_api_paths_answer_json(self):
        self.app.config['PROPAGATE_EXCEPTIONS'] = False
        def boom(): raise RuntimeError('internal-detail-42 /srv/secret')
        for rule in ('/boom', '/api/boom'):
            self.app.add_url_rule(rule, rule, boom, methods=['GET', 'POST'])
        self.login(2)
        with self.assertLogs(self.app.logger, 'ERROR') as log:
            page = self.client.get('/boom')
        self.assertIn('internal-detail-42', '\n'.join(log.output))
        self.assertEqual((page.status_code,) + card(page), (500, '页面出了意外', '重试', '/boom'))
        self.assertNotIn('internal-detail-42', page.text)
        self.assertNotIn('Traceback', page.text)
        with self.assertLogs(self.app.logger, 'ERROR'):
            page = self.post('/boom')
        self.assertEqual((page.status_code,) + card(page)[:2], (500, '这一步结果未知', '回去核对'))
        for method in (self.client.get, self.post):
            with self.assertLogs(self.app.logger, 'ERROR'):
                response = method('/api/boom')
            self.assertEqual(response.status_code, 500)
            self.assertNotIn('internal-detail-42', response.text)
            self.assertIn('结果未知', response.json['error'])
        for path in ('/api/no-such', '/internal/no-such'):
            response = self.client.get(path)
            self.assertEqual((response.status_code, response.json), (404, {'error': '没有这个接口。'}), path)
        self.assertEqual(self.client.get('/no-such').content_type, 'text/html; charset=utf-8')

    def test_signed_out_failures_load_only_public_files(self):
        self.app.config['PROPAGATE_EXCEPTIONS'] = False
        oidc = self.app.extensions['authlib.integrations.flask_client'].identity
        claims = {'userinfo': {'portal_pk': 2, 'team_id': 'id2'}}
        with patch.object(oidc, 'authorize_access_token', return_value=claims), \
             patch.object(self.directory, 'user', side_effect=KeyError('internal-detail-42')), \
             self.assertLogs(self.app.logger, 'ERROR'):
            page = self.client.get('/auth/callback?code=x&state=y')
        self.assertEqual((page.status_code,) + card(page)[:2], (500, '页面出了意外', '重试'))
        self.assertNotIn('internal-detail-42', page.text)
        parser = test_gate.Assets()
        parser.feed(page.text)
        self.assertTrue(parser.files)
        for file in parser.files:
            self.assertIn(file, portal.PUBLIC_ASSETS)
        # Signed out, any address other than the public files shows only the sign-in gate (unchanged; see
        # test_http_permissions): after signing in an unknown address gets the 404 card above.
        for path in ('/no-such-page', '/account', '/network'):
            self.assertIn('class="gate"', self.client.get(path).text, path)


class TailErrorTests(unittest.TestCase):
    setUp = test_network.NetworkTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_network_failures_keep_tail_and_point_back_to_the_device_list(self):
        self.login(2)
        def down(method, path, data=None):
            raise NetworkError('操作结果尚未确认，请先刷新列表核对，不要重复提交。' if method != 'GET' else '网络管理暂时无法连接，请稍后查看。')
        self.network.call = down
        page = self.client.get('/network')
        self.assertEqual((page.status_code,) + card(page), (503, '网络服务暂时不可用', '重试', '/network'))
        self.assertIn('<link rel="stylesheet" href="/tail.css">', page.text)
        page = self.post('/network/node', id='1', action='expire')
        self.assertEqual((page.status_code,) + card(page), (503, '设备操作结果未确认', '回到设备列表核对', '/network'))
        self.assertIn('<section class="state"', page.text)
        # Revoking a member's devices from the management pages: the portal frame, back to where it was done.
        self.login(1)
        del self.network.call  # back to the fake's own method
        original = self.network.call
        def interrupted(method, path, data=None):
            if path == 'node/20/expire': raise NetworkError('已确认撤销 1 个接入码和 0 台设备，其余结果未知。')
            return original(method, path, data)
        self.network.call = interrupted
        page = self.client.post('/manage/grant', data={'csrf': 'synthetic-csrf', 'user_pk': '2', 'app_id': 'network', 'action': 'deny'},
                                headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/manage?user=2'})
        self.assertEqual((page.status_code,) + card(page), (503, '设备撤销结果未确认', '回去核对', '/manage?user=2'))
        self.assertIn('<section class="state"', page.text)
        self.assertNotIn('/tail.css', page.text)


class RealNameFormTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_account_form_keeps_input_and_marks_the_wrong_fields(self):
        self.login(2)
        saved = dict(self.directory.user(2)['attributes']['portal']['realname'])
        page = self.post('/account/profile', cohort='2023', advisor='甲-丙', real_name='戊 乙')
        self.assertEqual(page.status_code, 400)
        for value in ('value="2023"', 'value="甲-丙"', 'value="戊 乙"'):
            self.assertIn(value, page.text)
        self.assertRegex(page.text, r'name="advisor"[^>]*aria-invalid="true" aria-describedby="rn-err-advisor" autofocus>'
                                    r'<span class="rn-err" id="rn-err-advisor">导师请填 1–16 个字，不含空格和短横线。</span>')
        self.assertIn('<span class="rn-err" id="rn-err-real_name">姓名请填 1–16 个字，不含空格和短横线。</span>', page.text)
        self.assertNotRegex(page.text, r'name="cohort"[^>]*aria-invalid')
        self.assertEqual(self.directory.user(2)['attributes']['portal']['realname'], saved)

    def test_home_forms_get_field_errors_as_json_and_an_unknown_outcome_says_so(self):
        self.login(2)
        json = {'Accept': 'application/json', 'Origin': 'http://localhost'}
        response = self.client.post('/account/profile', headers=json,
                                    data={'csrf': 'synthetic-csrf', 'next': '/', 'cohort': '3', 'advisor': '甲丙', 'real_name': ''})
        self.assertEqual((response.status_code, sorted(response.json['errors'])), (400, ['cohort', 'real_name']))
        def lost(*args, **kwargs): raise DirectoryError('lost')
        with patch.object(self.directory, 'update_portal', side_effect=lost):
            response = self.client.post('/account/profile', headers=json,
                                        data={'csrf': 'synthetic-csrf', 'next': '/', 'cohort': '23', 'advisor': '甲丙', 'real_name': '李四'})
        self.assertEqual((response.status_code, response.json['unknown']), (503, True))
        self.assertIn('无法确认实名是否已保存', response.json['error'])
        # Without the script the home form still lands on a plain card with a way back.
        page = self.post('/account/profile', next='/', cohort='3', advisor='甲丙', real_name='李四')
        self.assertEqual((page.status_code,) + card(page), (400, '实名没有保存', '回到入口重新填写', '/'))

    def test_real_name_saved_from_home_is_confirmed_there_once(self):
        del self.directory.members[2]['attributes']['portal']['realname']
        self.login(2)
        response = self.client.post('/account/profile', headers={'Accept': 'application/json', 'Origin': 'http://localhost'},
                                    data={'csrf': 'synthetic-csrf', 'next': '/', 'cohort': '2024', 'advisor': '甲丙', 'real_name': '李四'})
        self.assertEqual((response.status_code, response.json), (200, {'next': '/'}))
        self.assertEqual(self.client.get('/api/me').json['notice'], '实名已保存，各平台显示为 李四。历史任务和文件归属不变。')
        self.assertIsNone(self.client.get('/api/me').json['notice'])
        # The account page keeps its own confirmation on the page it returns to.
        response = self.post('/account/profile', cohort='24', advisor='甲丙', real_name='李五')
        self.assertEqual(response.headers['Location'], '/account')
        self.assertIsNone(self.client.get('/api/me').json['notice'])

    def test_home_markup_matches_the_server_rules(self):
        home, script = (DIST / 'index.html').read_text(), (DIST / 'app.js').read_text()
        dialog = home[home.index('<dialog class="rn-dialog"'):home.index('</dialog>')]
        for slot in ('cohort', 'advisor', 'real_name', '*'):
            self.assertIn(f'data-err-for="{slot}"', dialog)
        self.assertIn('data-err-for="*"', home[home.index('class="back-row back-form"'):])
        patterns = set(re.findall(r'name="(?:advisor|real_name)"[^>]*pattern="([^"]+)"', home))
        self.assertEqual(len(patterns), 1)
        pattern = re.compile(patterns.pop())
        for value in ('甲丙', '李四', 'Ana', '一二三四五六七八九十一二三四五六', ' 李四 '):
            self.assertTrue(pattern.fullmatch(value), value)
            self.assertNotIn('advisor', portal.realname_errors('23', value.strip(), '李四'), value)
        for value in ('甲-丙', '戊 乙', '', '一二三四五六七八九十一二三四五六七'):
            self.assertFalse(pattern.fullmatch(value), value)
            self.assertIn('advisor', portal.realname_errors('23', value.strip(), '李四'), value)
        self.assertIn("headers: {Accept: 'application/json'}", script)
        self.assertIn("$('#left-notice').textContent = data.notice;", script)


if __name__ == '__main__':
    unittest.main()
