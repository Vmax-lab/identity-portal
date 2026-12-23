"""Top left is the mark alone, and it leads home; what cannot be entered leads to the reason."""
from pathlib import Path
import unittest

import test_http_permissions as fixtures
from test_network import FakeNetwork

DIST = Path(__file__).resolve().parent.parent / 'dist'


class SiteNavTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.app.extensions['headscale'] = FakeNetwork()
        self.directory.members[2]['attributes']['portal'].update(headscale_user_id='202', grants={'network': {'state': 'allow'}})

    def test_every_page_has_only_the_mark_at_the_top_left(self):
        self.directory.members[2]['attributes']['portal'].update(portal_admin=True, network_admin=True)
        self.login(2)
        for path in ('/', '/account', '/network', '/network/new', '/manage', '/manage/settings', '/no-such-page', '/manage/members/id3', '/manage/network', '/manage/network/members'):
            text = self.client.get(path).text
            self.assertRegex(text, r'<header class="bar"><a class="mark" href="/">')

    def test_rows_that_cannot_be_entered_lead_to_the_reason(self):
        script = (DIST / 'shell.js').read_text()
        self.assertIn("if (!canEnter(app, user)) return '/account#' + encodeURIComponent(app.id);", script)

    def test_signed_out_pages_do_not_list_the_sites(self):
        self.assertNotIn('data-site', self.client.get('/').text)


if __name__ == '__main__':
    unittest.main()
