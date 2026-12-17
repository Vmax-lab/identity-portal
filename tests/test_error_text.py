"""A failure page or JSON error never shows what an error carries from inside (an internal address, a status code, an
upstream reply): it says a fixed sentence and the original goes to the log."""
from unittest.mock import patch
import logging
import unittest

import requests

from identity.directory import Directory, DirectoryError
from identity.network import NetworkError
import test_http_permissions as fixtures

LEAKY = 'upstream http://authentik.internal:9000/api/v3/core/users/2/ answered 502: {"detail": "raw-body-7f3"}'
SECRETS = ('authentik.internal', '9000', '502', 'raw-body-7f3', 'api/v3')
UNREACHABLE = '账号服务暂时无法连接，请稍后重试。'


class Logged(logging.Handler):
    """Collects the app's warnings (with tracebacks) without failing early, so the page is checked first."""
    def __init__(self, logger):
        super().__init__(logging.WARNING)
        self.logger, self.lines = logger, []

    def __enter__(self):
        self.logger.addHandler(self)
        return self

    def __exit__(self, *exc):
        self.logger.removeHandler(self)

    def emit(self, record):
        self.lines.append(logging.Formatter().format(record))

    @property
    def text(self):
        return '\n'.join(self.lines)


class Reply:
    def __init__(self, status, body):
        self.status_code, self.content = status, body.encode()

    def json(self):
        return requests.models.complexjson.loads(self.content)


class ErrorTextTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def assert_hidden(self, text):
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def test_directory_error_text_reaches_the_log_not_the_page_or_api(self):
        self.login(2)
        def leaky(pk): raise DirectoryError(LEAKY, 502)
        with patch.object(self.directory, 'user', side_effect=leaky), Logged(self.app.logger) as logs:
            page = self.client.get('/account')
            api = self.client.get('/api/me')
        self.assertEqual(page.status_code, 503)
        self.assert_hidden(page.text)
        self.assertIn(UNREACHABLE, page.text)
        self.assertEqual((api.status_code, api.get_json()), (503, {'error': UNREACHABLE, 'unknown': False}))
        self.assert_hidden(api.text)
        text = logs.text
        for secret in SECRETS:
            self.assertIn(secret, text)

    def test_directory_adapter_keeps_status_and_reply_out_of_its_message(self):
        from identity.directory import MESSAGES
        directory = Directory('http://authentik.internal:9000', 'token')
        for reply, key in ((Reply(502, '{"detail": "raw-body-7f3 http://authentik.internal:9000/x"}'), 'failed'),
                           (Reply(200, '<html>raw-body-7f3</html>'), 'unreadable')):
            with patch.object(requests.Session, 'request', return_value=reply), self.assertRaises(DirectoryError) as caught:
                directory.user(2)
            self.assertEqual(str(caught.exception), MESSAGES[key])
            self.assert_hidden(str(caught.exception))
            self.assertEqual(caught.exception.status_code, reply.status_code)
        boom = requests.ConnectionError("HTTPConnectionPool(host='authentik.internal', port=9000): refused")
        with patch.object(requests.Session, 'request', side_effect=boom), self.assertRaises(DirectoryError) as caught:
            directory.user(2)
        self.assertEqual(str(caught.exception), MESSAGES['unreachable'])
        self.assertIs(caught.exception.__cause__, boom)

    def test_input_errors_from_a_library_show_a_fixed_sentence(self):
        self.login(1)
        library = ValueError("invalid literal for int() with base 10: 'http://authentik.internal:9000/raw-body-7f3'")
        with patch.object(self.directory, 'user', side_effect=library), Logged(self.app.logger) as logs:
            page = self.client.post('/manage/account', data={'csrf': 'synthetic-csrf', 'user_pk': '3', 'action': 'disable'},
                                    headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/manage'})
        self.assertEqual(page.status_code, 400)
        self.assert_hidden(page.text)
        self.assertIn('这一步没有完成，请检查填写的内容后再试。', page.text)
        self.assertIn('raw-body-7f3', logs.text)
        # Our own checks still say their own sentence.
        page = self.client.post('/manage/account', data={'csrf': 'synthetic-csrf', 'user_pk': '1', 'action': 'delete'},
                                headers={'Origin': 'http://localhost', 'Referer': 'http://localhost/manage'})
        self.assertIn('不能停用或删除自己的账号。', page.text)

    def test_network_errors_are_logged_and_answer_json_on_api_paths(self):
        # Every NetworkError is raised with a fixed sentence; the Headscale reply rides along as the cause, for the log.
        def unreachable():
            failure = NetworkError('网络管理暂时无法连接，请稍后查看。')
            failure.__cause__ = requests.HTTPError('502 Server Error: raw-body-7f3 for url: http://authentik.internal:9000/api/v3/x')
            raise failure
        self.app.add_url_rule('/probe/network', 'probe_page', unreachable)
        self.app.add_url_rule('/api/probe/network', 'probe_api', unreachable)
        self.login(2)
        with Logged(self.app.logger) as logs:
            page = self.client.get('/probe/network')
            api = self.client.get('/api/probe/network')
        self.assertEqual(page.status_code, 503)
        self.assertIn('网络管理暂时无法连接，请稍后查看。', page.text)
        self.assert_hidden(page.text)
        self.assertEqual((api.status_code, api.get_json()), (503, {'error': '网络管理暂时无法连接，请稍后查看。', 'unknown': False}))
        self.assert_hidden(api.text)
        self.assertIn('raw-body-7f3', logs.text)


if __name__ == '__main__':
    unittest.main()
