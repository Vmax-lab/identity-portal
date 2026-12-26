"""Render the Tail templates with synthetic data, independently of the directory and device service."""
from pathlib import Path
import unittest

from flask import Flask, g, render_template

from identity.policy import decision
import test_http_permissions as fixtures

MEMBERS = [dict(id='m-a', name='林星舟', username='star'), dict(id='m-b', name='夏小溪', username='brook')]
LAB = dict(label='光学工作台', state='on', ipv4='192.0.2.7', ipv6=None)


def device(number, label, member=None, *, lab=False, state='on'):
    ip = f'192.0.2.{number}'
    return dict(id=str(number), label=label, state=state, ipv4=ip, ipv6=None, ipAddresses=[ip],
                ownerName=member['name'] if member else 'lab' if lab else '还没选归属',
                member_id=member['id'] if member else None, lab=lab, seen='昨天' if state == 'off' else None)


def render(*, manager=False, labels_available=True, nodes=(), lab_nodes=(), keys=(), new=False, members=MEMBERS):
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    path = '/manage/network' if manager else '/network'
    with app.test_request_context(path):
        g.network_manager = manager
        g.network_viewer = True
        return render_template('network-new.html' if new else 'network.html', user=MEMBERS[0],
                               manager=manager, nodes=list(nodes), lab_nodes=list(lab_nodes), keys=keys,
                               network_path=path, network_contacts=['夏小溪'], labels_available=labels_available,
                               label_members=members if manager else [],
                               csrf='test', server_url='https://tail.example', places=lambda site: [],
                               role_label=lambda user: '成员')


class TailViewTests(unittest.TestCase):
    def test_manager_account_can_issue_codes_even_without_legacy_enrolment(self):
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        app.jinja_env.globals['VIEWS'] = {'network': 'satellites'}
        directory = fixtures.DirectoryFixture()
        network = next(item for item in directory.apps if item['id'] == 'network')
        user = directory.user(2)
        with app.test_request_context('/account?from=mission'):
            g.network_viewer = g.network_manager = True
            for integrated in (False, True):
                with self.subTest(integrated=integrated):
                    network['integrated'] = integrated
                    page = render_template('account.html', user=user, apps=[network], decision=decision,
                                           places=lambda site: [], role_label=lambda user: '成员',
                                           back={'name': 'Mission', 'url': 'https://mission.example'})
                    row = page.split('id="network">', 1)[1].split('</article>', 1)[0]
                    self.assertNotIn('data-shut', row)
                    self.assertIn('href="/network?from=mission">我的设备', row)
                    self.assertIn('href="/manage/network/new">签发接入码', row)
                    self.assertNotIn('需管理员开通', row)
                    self.assertNotIn('尚未完成', row)
                    self.assertNotIn('自助领取', row)

    def test_two_lists_with_separate_search_and_only_copy_for_shared(self):
        html = render(nodes=[device(1, '随身电脑', MEMBERS[0])], lab_nodes=[LAB])
        own, lab = html.split('id="lab-title"', 1)
        self.assertIn('随身电脑', own)
        self.assertIn('action="/network/node"', own)
        self.assertIn('实验室共用', lab)
        self.assertIn('光学工作台', lab)
        self.assertIn('data-copy="192.0.2.7"', lab)
        self.assertIn('type="search"', lab)
        for hidden in ('data-node=', 'class="act"', '/node"', 'name="owner"', ' name="lab"'):
            self.assertNotIn(hidden, lab)
        self.assertNotIn('tag:', html)

    def test_no_enrolment_still_sees_lab_and_gets_next_step(self):
        page = render(lab_nodes=[LAB])
        self.assertIn('光学工作台', page)
        self.assertIn('要添加设备，找网络管理员要接入码。', page)
        self.assertIn('夏小溪', page)
        self.assertIn('网络管理员', page)
        for absent in ('/network/new', '还没用掉的接入码', '复制到终端'):
            self.assertNotIn(absent, page)
        self.assertNotIn('接入新设备', render())

    def test_admin_can_edit_every_device_with_one_picker(self):
        page = render(manager=True, nodes=[device(1, '笔记本', MEMBERS[1]), device(2, '平板'),
                                           device(3, '工作站', lab=True)])
        self.assertEqual(page.count('data-edit '), 3)
        self.assertIn('还没选归属', page)
        self.assertIn('data-filter="lab"', page)
        self.assertIn('action="/manage/network/labels"', page)
        self.assertIn('name="owner"', page)
        self.assertIn('夏小溪', page)
        self.assertIn('<option value="lab"', page)
        self.assertIn('data-confirm="删除 工作站？"', page)
        self.assertIn('data-confirm="撤销 工作站 的接入？"', page)
        for absent in ('Headscale', 'tag:', 'ACL', 'style=', 'onclick=', '<script>', '基础设备', '基础设施',
                       '网关', '未分配', 'data-protected', 'data-fixed', 'data-unassigned', ' name="lab"'):
            self.assertNotIn(absent, page)

    def test_unknown_ownership_never_looks_unassigned(self):
        for new in (False, True):
            page = render(manager=True, nodes=[device(7, '纸飞机')], labels_available=False, new=new)
            self.assertIn('暂时读不到设备归属', page)
            for absent in ('data-edit', 'data-filter="unassigned"', '暂时连不上', '/manage/network/new', '/manage/network/key"'):
                self.assertNotIn(absent, page)

    def test_pending_codes_show_one_recipient_and_never_render_raw_permissions(self):
        page = render(manager=True, keys=[dict(id='3', user=MEMBERS[1], lab=False, labels=['tag:p02']),
                                          dict(id='4', user=None, lab=True, labels=[])])
        codes = page.split('id="keys-title"', 1)[1]
        self.assertIn('夏小溪 · 只能用一次', codes)
        self.assertIn('lab · 只能用一次', codes)
        self.assertNotIn('tag:', codes)

    def test_personal_device_with_a_lab_display_name_is_not_shared(self):
        node = device(5, '共享屏', dict(MEMBERS[1], name='lab'))
        page = render(manager=True, nodes=[node])
        self.assertIn('data-owner="member:m-b"', page)
        self.assertNotIn('data-owner="lab"', page)

    def test_shared_ipv6_and_missing_addresses(self):
        page = render(lab_nodes=[dict(LAB, ipv4='', ipv6='2001:db8::3'), dict(LAB, ipv4='')])
        self.assertIn('data-copy="2001:db8::3"', page)
        self.assertIn('还没有地址', page)

    def test_admin_code_has_no_default_recipient(self):
        page = render(manager=True, new=True)
        self.assertIn('给谁用', page)
        self.assertIn('name="owner"', page)
        self.assertNotIn(' name="lab"', page)
        self.assertIn('<option value="lab"', page)
        self.assertIn('<option value="" selected disabled>', page)
        self.assertNotIn('tag:', page)
        self.assertIn('action="/manage/network/key"', page)


class IndependentRoleTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def test_owner_can_grant_and_revoke_network_role_on_both_member_views(self):
        self.login(1)
        target = self.directory.members[2]['attributes']['portal']
        for enabled, action in ((False, '授予'), (True, '撤销')):
            target['network_admin'] = enabled
            for path in ('/manage', '/manage/members/' + target['id']):
                page = self.client.get(path).text.split('id="m-2"', 1)[1].split('</article>', 1)[0]
                self.assertIn('data-ok="' + action + '网络管理员"', page)
                self.assertIn('data-ok="撤销STARGATE 管理员"', page)
