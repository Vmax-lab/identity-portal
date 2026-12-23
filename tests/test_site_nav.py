"""The way home and the way across: the same unit on every page, home one click away, the current site marked, and rows
that never claim a site can be entered before the portal knows it."""
from pathlib import Path
import re
import unittest

import test_http_permissions as fixtures
from test_network import FakeNetwork

DIST = Path(__file__).resolve().parent.parent / 'dist'
ORDER = ['portal', 'amax', 'mission', 'media', 'network']


def nav(text):
    return text[text.index('<nav class="sites"'):text.index('</nav>', text.index('<nav class="sites"')) + 6]


class SiteNavTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.app.extensions['headscale'] = FakeNetwork()
        self.directory.members[2]['attributes']['portal'].update(headscale_user_id='202', grants={'network': {'state': 'allow'}})

    def test_home_is_one_click_away_and_the_current_site_is_marked(self):
        self.directory.members[2]['attributes']['portal'].update(portal_admin=True)
        self.login(2)
        for path, here, name in (('/manage/settings', 'portal', 'J4RV1S 主站'),):
            block = nav(self.client.get(path).text)
            self.assertIn('<a class="sites-home" href="/">回主站</a>', block, path)
            self.assertIn(f'aria-label="站点切换，当前为 {name}"', block, path)
            self.assertEqual(re.findall(r'data-site="(\w+)"', block), ORDER, path)
            self.assertEqual(re.findall(r'data-site="(\w+)" aria-current="page"', block), [here], path)
            self.assertNotRegex(block, r'https?://', 'rows are pointed at the sites by the script, from the portal\'s own list')

    def test_pages_of_the_new_morning_have_only_the_mark_at_the_top_left(self):
        self.directory.members[2]['attributes']['portal'].update(portal_admin=True, network_admin=True)
        self.login(2)
        for path in ('/', '/account', '/network', '/network/new', '/manage', '/manage/members/id3', '/manage/network', '/manage/network/members'):
            text = self.client.get(path).text
            self.assertNotIn('class="sites"', text)
            self.assertRegex(text, r'<header class="bar"><a class="mark" href="/">')

    def test_rows_that_cannot_be_entered_lead_to_the_reason(self):
        script = (DIST / 'shell.js').read_text()
        self.assertIn("state.textContent = ok ? '' : '查看原因';", script)
        self.assertIn("if (!canEnter(app, user)) return '/account#' + encodeURIComponent(app.id);", script)

    def test_signed_out_pages_do_not_list_the_sites(self):
        self.assertNotIn('data-site', self.client.get('/').text)


if __name__ == '__main__':
    unittest.main()
