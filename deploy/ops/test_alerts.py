"""Offline fixtures. Even notification requests go only to a local fake server."""
import contextlib
import datetime as dt
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from deploy.ops import alerts


class Probes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_disk_excludes_reserved_blocks(self):
        for used, expected in [(84, alerts.OK), (85, '警告'), (91, '警告'), (92, '严重')]:
            fs = Mock(f_blocks=110, f_bfree=110-used, f_bavail=100-used)
            with patch.object(alerts.os, 'statvfs', return_value=fs):
                self.assertEqual(alerts.disk(), expected)

    def test_backup_needs_completed_manifest_payloads_and_optional_media(self):
        latest = self.root / '20260101T000000000001Z'
        (self.root / '20260102T000000000001Z.incomplete').mkdir()
        started = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        now = started.timestamp()
        self.assertEqual(alerts.backup(self.root, now), '无成功记录')
        for name in alerts.REQUIRED:
            path = latest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}')
        manifest = latest / 'manifest.json'
        manifest.write_text(json.dumps(dict(kind='native-directory-and-portal', created_at=started.isoformat())))
        self.assertEqual(alerts.backup(self.root, now + 26*3600), alerts.OK)
        self.assertEqual(alerts.backup(self.root, now + 26*3600 + 1), '已过期')
        (latest / 'private/portal.json').write_text('{"media_backup":{"enabled":true}}')
        self.assertEqual(alerts.backup(self.root, now), '不完整')
        (latest / 'media-worker.tar.gz').write_bytes(b'archive')
        self.assertEqual(alerts.backup(self.root, now), alerts.OK)
        (latest / 'portal.sqlite').write_bytes(b'')
        self.assertEqual(alerts.backup(self.root, now), '不完整')
        (latest / 'portal.sqlite').write_bytes(b'sample')
        (self.root / '20260102T000000000001Z').mkdir()
        self.assertEqual(alerts.backup(self.root, now), '不完整')

    def test_projection_uses_original_start_clock_and_never_creates_db(self):
        path = self.root / 'view.sqlite'
        self.assertEqual(alerts.projection(path, 100), '缺失')
        self.assertFalse(path.exists())
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE account_metadata(key,value)')
            db.execute("INSERT INTO account_metadata VALUES('published_at','159000')")
            self.assertEqual(alerts.projection(path, 100), '时间异常')
            db.execute("INSERT INTO account_metadata VALUES('updated_at','100000')")
            db.commit()
            self.assertEqual(alerts.projection(path, 94), '时间异常')
            self.assertEqual(alerts.projection(path, 160), alerts.OK)
            self.assertEqual(alerts.projection(path, 161), '已过期')

    def test_containers_missing_stopped_starting_and_without_healthcheck(self):
        names = list(alerts.CONTAINERS.values())
        lines = ['/' + name + ' running healthy' for name in names[4:]]
        lines.extend(['/' + names[1] + ' running none', '/' + names[2] + ' exited none',
                      '/' + names[3] + ' running starting'])
        with patch.object(alerts, 'docker', side_effect=[names[1:], lines]):
            values = alerts.containers()
        self.assertEqual(len(values), 10)
        self.assertEqual(values['门户'], '未运行')
        self.assertEqual(values['投影发布'], alerts.OK)
        self.assertEqual(values['身份服务'], '未运行')
        self.assertEqual(values['身份任务'], '不健康')
        self.assertEqual(values['组网控制'], alerts.OK)

    def test_local_tls_uses_real_server_name_without_following_redirects(self):
        with patch.object(alerts.socket, 'create_connection') as connect, \
                patch.object(alerts.ssl, 'create_default_context') as context, \
                patch.object(http.client, 'HTTPSConnection') as cls:
            for name in alerts.SITES:
                for code, expected in [(302, alerts.OK), (502, '不可用')]:
                    cls.return_value.getresponse.return_value.status = code
                    self.assertEqual(alerts.site(name), expected)
                    self.assertEqual(connect.call_args.args[0], ('127.0.0.1', 443))
                    wrap = context.return_value.wrap_socket
                    self.assertEqual(wrap.call_args.kwargs['server_hostname'], name+'.j4rv1s.xyz')
            self.assertEqual(cls.return_value.request.call_count, 8)
            connect.side_effect = TimeoutError
            self.assertEqual(alerts.site('auth'), '不可用')


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'state.json'
        self.topic = 'test' * 8
        self.ping = '/00000000-0000-0000-0000-000000000000'
        self.env = {'NTFY_TOPIC': self.topic, 'HEALTHCHECKS_URL': 'https://hc-ping.com'+self.ping}
        self.requests = []
        self.reply = 200
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                data = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                fixture.requests.append((self.command, self.path, data.decode()))
                self.send_response(fixture.reply if self.command == 'POST' else 200)
                self.end_headers()

            do_POST = do_GET

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def local(host, **kwargs):
            self.assertIn(host, ('ntfy.sh', 'hc-ping.com'))
            return http.client.HTTPConnection(*server.server_address, timeout=2)
        patcher = patch.object(http.client, 'HTTPSConnection', side_effect=local)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cycle(self, values, when=100, error=False):
        self.requests.clear()
        with patch.object(alerts, 'collect', return_value=values), \
                patch.object(alerts.time, 'time', return_value=when), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(alerts.run(self.env, self.path), int(error))
        self.assertEqual(self.requests[-1], ('GET', self.ping + ('/fail' if error else ''), ''))
        self.assertTrue(all(method == 'POST' and path == '/'+self.topic
                            for method, path, _ in self.requests[:-1]))
        return [body for _, _, body in self.requests[:-1]]

    def test_first_incident_suppression_reminder_and_recovery_for_each_item(self):
        for item, value in [('根盘', '警告'), ('身份备份', '已过期'), ('账号投影', '已过期'),
                            ('门户', '未运行'), ('auth HTTPS', '不可用')]:
            with self.subTest(item=item):
                ok, bad = {item: alerts.OK}, {item: value}
                self.assertEqual(self.cycle(ok), [])
                self.assertEqual(self.cycle(bad), [item+' '+value])
                self.assertEqual(self.cycle(bad, 100+21599), [])
                self.assertEqual(self.cycle(bad, 100+21600), [item+' '+value])
                self.assertEqual(self.cycle(ok, 22000), [item+' 已恢复'])
                self.assertEqual(self.cycle(ok, 22300), [])

    def test_independent_escalation_and_grouping(self):
        self.assertEqual(self.cycle({'根盘': '警告', '身份备份': '不完整'}), ['根盘 警告\n身份备份 不完整'])
        self.assertEqual(self.cycle({'根盘': '严重', '身份备份': '不完整'}, 400), ['根盘 严重'])
        self.assertEqual(self.cycle({'根盘': alerts.OK, '身份备份': '不完整'}, 700), ['根盘 已恢复'])

    def test_failed_delivery_never_marks_notified_or_follows_redirect(self):
        self.reply = 302
        self.assertEqual(self.cycle({'根盘': '严重'}, error=True), ['根盘 严重'])
        self.assertFalse(self.path.exists())
        self.reply = 200
        self.assertEqual(self.cycle({'根盘': '严重'}, 400), ['根盘 严重'])
        self.assertEqual(self.cycle({'根盘': '严重'}, 700), [])

    def test_probe_exception_only_sends_fixed_labels_and_fail_ping(self):
        with patch.object(alerts, 'site', return_value=alerts.OK), \
                patch.object(alerts, 'disk', return_value=alerts.OK), \
                patch.object(alerts, 'backup', return_value=alerts.OK), \
                patch.object(alerts, 'projection', return_value=alerts.OK), \
                patch.object(alerts, 'containers', side_effect=RuntimeError('never disclose')):
            values = alerts.collect()
        self.assertEqual(self.cycle(values, error=True), ['容器自检 检查失败'])
        self.assertEqual(self.cycle(values, 400, error=True), [])
        self.assertNotIn(self.topic, self.path.read_text())
        self.assertNotIn('never disclose', self.path.read_text())

    def test_damaged_state_and_invalid_config_ping_fail_without_details(self):
        self.path.write_text('{')
        self.assertEqual(self.cycle({'根盘': '严重'}, error=True), [])
        self.env['NTFY_TOPIC'] = '<placeholder>'
        self.assertEqual(self.cycle({}, error=True), [])
