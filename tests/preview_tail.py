"""Local-only Tail page demo. No real directory, Headscale, tokens or deployments."""
import argparse
from pathlib import Path
import secrets
import sys
import tempfile

from flask import abort, redirect, request, session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from identity.app import create_app
from identity.projection import epoch
from test_http_permissions import DirectoryFixture
from test_network import FakeNetwork


def demo(folder, port=5108, ui=None):
    origin = f'http://127.0.0.1:{port}'
    directory = DirectoryFixture()
    for pk, name in enumerate(('示例管理员', '示例成员', '尚未开通的成员'), 1):
        member = directory.members[pk]
        member['name'] = member['attributes']['portal']['realname']['name'] = name
        attrs = member['attributes']['portal']
        attrs['amax_role'] = 'member'
        if pk < 3:
            attrs['grants']['network'] = {'state': 'allow'}
            attrs['headscale_user_id'] = str(101*pk)
    app = create_app({
        'origin': origin, 'identity_url': 'https://identity.example', 'session_secret': secrets.token_hex(32),
        'client_id': 'example', 'client_secret': 'demo-only', 'directory_token': 'demo-only',
        'media_agent_token': 'demo-only', 'cli_bridge_key': 'demo-only', 'cli_ldap': {},
        'projection': str(Path(folder)/'accounts.sqlite'), 'database': str(Path(folder)/'workflow.sqlite'),
    }, directory)
    if ui:
        app.template_folder = str(ui.resolve()/'templates')
        app.static_folder = str(ui.resolve()/'dist')
    app.config.update(TEMPLATES_AUTO_RELOAD=True, SESSION_COOKIE_NAME='tail_demo')
    app.extensions['publish'] = lambda **kwargs: True
    network = FakeNetwork()
    network.nodes.clear()
    app.extensions['headscale'] = network
    store = app.extensions['workflow']
    with store.connect(write=True) as db:
        db.execute("INSERT INTO network_members(number, member_id) VALUES (1,'id2')")
    for index, (label, values, online) in enumerate([
        ('sample-workstation', ['tag:owner'], True), ('sample-notebook', ['tag:p01'], True),
        ('sample-tablet', ['tag:p01'], False), ('sample-display', ['tag:lab'], True),
        ('sample-server', ['tag:server', 'tag:lab'], True), ('sample-laptop', [], False),
        ('sample-lab-pc', ['tag:p01', 'tag:lab'], False), ('sample-gateway', ['tag:gateway'], True),
    ], 1):
        network.nodes.append({'id': str(700+index), 'name': label, 'tags': values, 'online': online,
                              'ipAddresses': [f'192.0.2.{index}', f'2001:db8::{index}']})
    paths = {'/demo/admin': (1, '/manage/network'), '/demo/member': (2, '/network'),
             '/demo/viewer': (3, '/network')}

    def select_demo():
        if request.host_url.rstrip('/') != origin or request.remote_addr != '127.0.0.1':
            abort(400)
        if request.method == 'GET' and request.path in paths:
            pk, target = paths[request.path]
            session.clear()
            session['sid'] = store.create_session(pk, {'identity_epoch': epoch(directory.user(pk))})
            return redirect(target)
        if request.path.startswith(('/auth/', '/internal/', '/register')):
            abort(404)

    app.before_request_funcs[None].insert(0, select_demo)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=5108, type=int)
    parser.add_argument('--ui', type=Path, help='optional local checkout containing templates and dist')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='tail-demo-') as folder:
        app = demo(folder, args.port, args.ui)
        for role in ('admin', 'member', 'viewer'):
            print(f'http://127.0.0.1:{args.port}/demo/{role}', flush=True)
        app.run(host='127.0.0.1', port=args.port, debug=False, use_reloader=False)
