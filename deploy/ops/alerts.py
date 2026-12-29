"""Five-minute local checks. Only fixed labels and conclusions leave this host."""
import contextlib
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time

BACKUPS = Path('/opt/j4rv1s-identity/daily-backups')
PROJECTION = Path('/opt/team-accounts/data/identity.sqlite')
STATE = Path('/var/lib/portal-alerts/state.json')
REMINDER = 6 * 3600
OK = '正常'
ERROR = '检查失败'
REQUIRED = (
    'manifest.json', 'authentik.dump', 'portal.sqlite', 'active-release',
    'private/service.env', 'private/portal.json', 'private/amax-identity.json',
    'private/mission-identity.json', 'identity-data/bootstrap.json',
    'identity-data/ldap-amax.env', 'identity-data/ldap-media.env',
    'identity-data/gunicorn-upstream.py',
)
CONTAINERS = {
    '门户': 'portal-identity-portal-1', '投影发布': 'portal-identity-publisher-1',
    '身份服务': 'portal-identity-server-1', '身份任务': 'portal-identity-worker-1',
    '身份数据库': 'portal-identity-database-1', '目录桥接': 'portal-identity-ldap-cli-1',
    '计算': 'amax-console', '任务平台': 'bounty-platform', '反向代理': 'caddy',
    '组网控制': 'headscale',
}
SITES = ('www', 'auth', 'amax', 'mission')


def disk():
    fs = os.statvfs('/')
    used = fs.f_blocks - fs.f_bfree
    percent = 100 * used / (used + fs.f_bavail)
    return '严重' if percent >= 92 else '警告' if percent >= 85 else OK


def backup(parent, now):
    if not parent.is_dir():
        return '无成功记录'
    latest = max((p for p in parent.iterdir() if re.fullmatch(r'\d{8}T\d{12}Z', p.name)),
                 key=lambda p: p.name, default=None)
    if latest is None:
        return '无成功记录'
    if latest.is_symlink() or not latest.is_dir():
        return '不完整'
    try:
        for name in REQUIRED:
            file = latest / name
            if file.is_symlink() or not file.is_file() or not file.stat().st_size:
                return '不完整'
        manifest = json.loads((latest / 'manifest.json').read_text())
        if manifest['kind'] != 'native-directory-and-portal':
            return '不完整'
        timestamp = dt.datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
        if timestamp.tzinfo is None or timestamp.timestamp() > now + 60:
            return '时间异常'
        if json.loads((latest / 'private/portal.json').read_text()).get('media_backup'):
            archive = latest / 'media-worker.tar.gz'
            if archive.is_symlink() or not archive.is_file() or not archive.stat().st_size:
                return '不完整'
    except (ValueError, KeyError, TypeError, AttributeError, FileNotFoundError):
        return '不完整'
    return '已过期' if now - timestamp.timestamp() > 26 * 3600 else OK


def projection(path, now):
    if not path.is_file():
        return '缺失'
    uri = path.resolve().as_uri() + '?mode=ro'
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        row = db.execute("SELECT value FROM account_metadata WHERE key='updated_at'").fetchone()
    try:
        age = int(now * 1000) - int(row[0])
    except (ValueError, TypeError):
        return '时间异常'
    return '已过期' if age > 60000 else '时间异常' if age < -5000 else OK


def docker(*args):
    # Neither state logs nor the private service environment are needed by the CLI.
    return subprocess.run(['/usr/bin/docker', *args], check=True, timeout=12, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={'PATH': '/usr/bin:/bin'}).stdout.splitlines()


def containers():
    present = set(docker('container', 'ls', '--all', '--format', '{{.Names}}'))
    names = sorted(present.intersection(CONTAINERS.values()))
    info = {}
    if names:
        fmt = '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}'
        for line in docker('container', 'inspect', '--format', fmt, *names):
            name, state, health = line.split()
            info[name.lstrip('/')] = (state, health)
    result = {}
    for label, name in CONTAINERS.items():
        state, health = info.get(name, ('missing', 'none'))
        result[label] = ('未运行' if state != 'running' else
                         OK if health in ('none', 'healthy') else '不健康')
    return result


def site(subdomain):
    host = subdomain + '.j4rv1s.xyz'
    context = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, timeout=5, context=context)
    try:
        # Local Caddy only, with the real Host header, SNI and certificate validation.
        with socket.create_connection(('127.0.0.1', 443), timeout=5) as sock:
            conn.sock = context.wrap_socket(sock, server_hostname=host)
            conn.request('GET', '/', headers={'Connection': 'close'})
            code = conn.getresponse().status
            return OK if 200 <= code < 300 or code in (301, 302, 303, 307, 308) else '不可用'
    except (OSError, http.client.HTTPException):
        return '不可用'
    finally:
        conn.close()


def collect():
    results = {}
    checks = {'根盘': disk, '身份备份': lambda: backup(BACKUPS, time.time()),
              '账号投影': lambda: projection(PROJECTION, time.time())}
    for host in SITES:
        checks[host + ' HTTPS'] = lambda host=host: site(host)
    for item, check in checks.items():
        try:
            results[item] = check()
        except Exception:
            results[item] = ERROR
    try:
        results.update(containers())
        results['容器自检'] = OK
    except Exception:
        results['容器自检'] = ERROR
    return results


def send(host, path, body=None):
    conn = http.client.HTTPSConnection(host, timeout=8)
    try:
        if body is None:
            conn.request('GET', path)
        else:
            conn.request('POST', path, body.encode('utf-8'),
                         {'Content-Type': 'text/plain; charset=utf-8'})
        if conn.getresponse().status != 200:
            raise RuntimeError('delivery failed')
    finally:
        conn.close()


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        try:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


def notify(results, now, path, topic):
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        state = {}
    lines = []
    for item, value in results.items():
        old, sent = state.get(item, [OK, 0])
        if old != value or (value != OK and (now < sent or now - sent >= REMINDER)):
            conclusion = '已恢复' if value == OK else value
            lines.append(item + ' ' + conclusion)
            state[item] = [value, now]
    if lines:
        send('ntfy.sh', '/' + topic, '\n'.join(lines))
        save(path, state)


def run(env, path=STATE):
    failed = True
    ping = re.fullmatch(r'https://hc-ping\.com/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})/?',
                        env.get('HEALTHCHECKS_URL', ''))
    try:
        topic = env.get('NTFY_TOPIC', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{32,64}', topic) or not ping:
            raise ValueError('configuration')
        results = collect()
        notify(results, time.time(), path, topic)
        failed = ERROR in results.values()
    except Exception:
        # Never print network errors, request URLs, configuration or raw probe output.
        print('Alert check or delivery failed', file=sys.stderr)
    finally:
        if ping:
            try:
                send('hc-ping.com', '/' + ping[1] + ('/fail' if failed else ''))
            except Exception:
                print('Heartbeat failed', file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(run(os.environ))
