"""Tail pages: revoked devices are counted on their own (not as offline, not on the home card); in the drawing only a device
that is connected sits on the line; the join-key steps are numbered 1-2-3 by real progress with the one-time warning
readable above the copy buttons; and Tail uses the portal's two font families instead of loading a third."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import re
import unittest

import test_http_permissions as fixtures
from identity.app import MEMBER_ASSETS, PUBLIC_ASSETS
from identity.network import NetworkError
from test_entry_cards import rules
from test_network import FakeNetwork

DIST = Path(__file__).resolve().parent.parent / 'dist'


class TailPageTests(unittest.TestCase):
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def setUp(self):
        fixtures.HttpPermissionTests.setUp(self)
        self.network = FakeNetwork()
        self.app.extensions['headscale'] = self.network
        for pk, identity in [(1, '101'), (2, '202')]:
            self.directory.members[pk]['attributes']['portal']['headscale_user_id'] = identity
        for member in self.directory.members.values():
            member['attributes']['portal'].setdefault('grants', {})['network'] = {'state': 'allow'}
        past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self.network.nodes[1]['online'] = True
        self.network.nodes += [self.network.node('30', 'Old phone', self.network.users[1]),
                               {**self.network.node('31', 'Old tablet', self.network.users[1]), 'expiry': past}]
        self.network.assign(self.app, nodes=self.network.nodes[1:])
        self.directory.members[2]['attributes']['portal']['network_admin'] = True

    def test_revoked_devices_are_counted_on_their_own(self):
        self.login(2)
        page = self.client.get('/network').text
        self.assertIn('1 在线 · <span>1 离线 · 1 已撤销</span>', page)
        self.assertIn('data-filter="off" aria-pressed="false">离线 <b>1</b>', page)
        self.assertIn('data-filter="exp" aria-pressed="false">已撤销 <b>1</b>', page)
        script = (DIST / 'tail.js').read_text()
        self.assertIn("row.dataset.state === view.state", script)
        # The home card counts devices that can still connect.
        self.assertEqual(self.client.get('/api/network/summary').json, {'online': 1, 'total': 2})

    def drops(self, path):
        page = self.client.get(path).text
        return re.findall(r'<li class="drop (\w+)( lab)?" data-drop="([\w-]+)"(?: data-seen="([^"]+)")?>', page)

    def test_every_device_still_in_the_network_hangs_by_how_long_it_has_been_gone(self):
        self.login(2)
        seen = '2026-01-02T03:04:05+00:00'
        next(node for node in self.network.nodes if node['id'] == '30')['lastSeen'] = seen
        # Online on the line, offline with the moment it was last seen; the revoked one is not in the drawing.
        self.assertEqual(self.drops('/network'), [('off', '', '30', seen), ('on', '', '20', '')])
        # Each has its line in the list, which says the same in words.
        page = self.client.get('/network').text
        self.assertEqual(re.findall(r'data-node="(\w+)" data-state="(\w+)"', page), [('31', 'exp'), ('30', 'off'), ('20', 'on')])
        self.assertIn('data-fall aria-hidden="true"', page)
        self.assertNotRegex(page, r'/dawn|/places/|/photo/|/styles\.css')
        # A device that is only about to join is not drawn anywhere.
        self.assertEqual(self.drops('/manage/network/new'), [])

    def test_no_revoked_filter_when_nothing_is_revoked(self):
        self.network.nodes.pop()
        self.login(2)
        page = self.client.get('/network').text
        self.assertIn('1 在线 · <span>1 离线</span>', page)
        self.assertNotIn('data-filter="exp"', page)

    def test_join_key_steps_count_one_two_three(self):
        self.login(2)
        new = self.client.get('/manage/network/new').text
        self.assertEqual(re.findall(r'<span class="num( \w+)?">(\d)</span>', new), [(' now', '1'), (' now', '2'), ('', '3')])
        page = self.post('/manage/network/key', member_id='id2', lab='false', os='win').text
        self.assertEqual(re.findall(r'第 (\d) 步，已完成', page), ['1', '2'])
        self.assertRegex(page, r'选好设备</h2><div class="step-b"><p>Windows</p>')
        self.assertIn('<span class="num now">3</span>', page)
        # The warning sits right after the code, before any copy button.
        warning, first_copy = page.index('<p class="once">关掉这一页就再也看不到了</p>'), page.index('data-copy=')
        self.assertLess(page.index('<p class="code">'), warning)
        self.assertLess(warning, first_copy)
        css = (DIST / 'tail.css').read_text()
        self.assertIn('font-size:15px', rules(css)['.step-b>.once'])
        self.assertIn('box-shadow:inset 0 0 0 2px var(--ink)', rules(css)['.num.now'])  # the current step stands out without colour

    def fail_node_reads(self):
        real = self.network.call
        def call(method, path, data=None):
            if method == 'GET' and path.startswith('node/'):
                raise NetworkError('lookup failed')
            return real(method, path, data)
        self.network.call = call

    def test_a_failed_name_lookup_never_stops_an_admin_action(self):
        self.login(1)
        self.fail_node_reads()
        with self.assertLogs(self.app.logger, 'WARNING'):
            response = self.post('/manage/network/node', id='20', action='expire')
        self.assertEqual(response.status_code, 302)
        self.assertIn(('POST', 'node/20/expire', None), self.network.calls)
        with self.app.extensions['workflow'].connect() as db:
            detail = db.execute("SELECT detail FROM audit WHERE operation='network.node.expire'").fetchone()[0]
        self.assertEqual(json.loads(detail), {})  # the log then shows 设备 #20
        # With the read working, the log keeps the device's name.
        self.network.call = FakeNetwork.call.__get__(self.network)
        self.post('/manage/network/node', id='30', action='delete')
        with self.app.extensions['workflow'].connect() as db:
            detail = db.execute("SELECT detail FROM audit WHERE operation='network.node.delete'").fetchone()[0]
        self.assertEqual(json.loads(detail), {'name': 'Old phone'})

    def test_members_still_need_the_read_to_prove_the_device_is_theirs(self):
        self.login(2)
        self.fail_node_reads()
        self.post('/network/node', id='20', action='expire')
        self.assertNotIn(('POST', 'node/20/expire', None), self.network.calls)

    def test_tail_uses_the_portal_fonts(self):
        # Tail loads the portal's shared styles first and declares no fonts of its own.
        frame, page = ((DIST.parent / 'templates' / name).read_text() for name in ('inner.html', 'network.html'))
        self.assertLess(frame.index('href="/site.css"'), frame.index('{% block css %}'))
        self.assertIn('{% block css %}<link rel="stylesheet" href="/tail.css">', page)
        self.assertNotIn('@font-face', (DIST / 'tail.css').read_text())
        css = (DIST / 'site.css').read_text()
        families = set(re.findall(r"font-family:'?([^';]+)", css))
        self.assertEqual(families, {'Gantry', 'JetBrains Mono'})
        for font in re.findall(r'url\(([^)]+\.woff2)\)', css):
            self.assertIn(font, PUBLIC_ASSETS | MEMBER_ASSETS)
            self.assertTrue((DIST / font.lstrip('/')).is_file(), font)
        self.assertEqual(sorted(p.name for p in (DIST / 'fonts').glob('*plex*')), [])


if __name__ == '__main__':
    unittest.main()
