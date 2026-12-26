"""Render the Tail templates with synthetic data, independently of the directory and device service."""
from pathlib import Path
import unittest

from flask import Flask, g, render_template

from identity.policy import decision
import test_http_permissions as fixtures

MEMBERS = [dict(id='m-a', name='林星舟', username='star'), dict(id='m-b', name='夏小溪', username='brook')]
LAB = dict(label='光学工作台', state='on', ipv4='192.0.2.7', ipv6=None)


def device(number, label, member=None, *, lab=False, infrastructure=False, state='on'):
    ip = f'192.0.2.{number}'
    return dict(id=str(number), label=label, state=state, ipv4=ip, ipv6=None, ipAddresses=[ip],
                ownerName=member['name'] if member else '', member_id=member['id'] if member else '', owner_missing=False,
                lab=lab, protected=infrastructure, unassigned=not (member or lab or infrastructure),
                labels=['tag:p02'], seen='昨天' if state == 'off' else None)


def render(*, manager=False, can_enroll=True, labels_available=True, nodes=(), lab_nodes=(), keys=(), new=False, members=MEMBERS):
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
    path = '/manage/network' if manager else '/network'
    with app.test_request_context(path):
        g.network_manager = manager
        g.network_viewer = True
        return render_template('network-new.html' if new else 'network.html', user=MEMBERS[0],
                               manager=manager, nodes=list(nodes), lab_nodes=list(lab_nodes), keys=keys,
                               network_path=path, can_enroll=can_enroll, labels_available=labels_available,
                               label_members=members if manager else [],
                               csrf='test', server_url='https://tail.example', places=lambda site: [],
                               can_use=lambda app: can_enroll, role_label=lambda user: '成员')


class TailViewTests(unittest.TestCase):
    def test_account_viewer_can_open_tail_without_enrolment(self):
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        app.jinja_env.globals['VIEWS'] = {'network': 'satellites'}
        directory = fixtures.DirectoryFixture()
        network = next(item for item in directory.apps if item['id'] == 'network')
        user = directory.user(3)
        with app.test_request_context('/account?from=mission'):
            g.network_viewer = True
            for integrated in (False, True):
                with self.subTest(integrated=integrated):
                    network['integrated'] = integrated
                    page = render_template('account.html', user=user, apps=[network], decision=decision,
                                           places=lambda site: [], can_use=lambda app: False, role_label=lambda user: '成员',
                                           back={'name': 'Mission', 'url': 'https://mission.example'})
                    row = page.split('id="network">', 1)[1].split('</article>', 1)[0]
                    self.assertNotIn('data-shut', row)
                    self.assertIn('href="/network?from=mission">查看设备', row)
                    self.assertIn('可以查看实验室共用设备。要接入新设备，请联系网络管理员开通 Tail。', row)
                    self.assertIn('需管理员开通', row)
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
        for hidden in ('data-node=', 'class="act"', '/node"', 'name="member_id"', 'name="lab"'):
            self.assertNotIn(hidden, lab)
        self.assertNotIn('tag:', html)

    def test_no_enrolment_still_sees_lab_and_gets_next_step(self):
        page = render(can_enroll=False, lab_nodes=[LAB])
        self.assertIn('光学工作台', page)
        self.assertIn('href="/network">我的设备', page)
        self.assertIn('网络管理员', page)
        for absent in ('/network/new', '还没用掉的接入码', '复制到终端'):
            self.assertNotIn(absent, page)
        self.assertIn('点「接入新设备」', render())

    def test_admin_can_filter_and_edit_but_infrastructure_is_marked(self):
        page = render(manager=True, nodes=[device(1, '笔记本', MEMBERS[1], lab=True), device(2, '平板'),
                                           device(3, '测试网关', infrastructure=True)])
        self.assertIn('data-filter="unassigned"', page)
        self.assertIn('还没设是谁的，暂时连不上', page)
        self.assertIn('data-protected="true"', page)
        self.assertIn('action="/manage/network/labels"', page)
        self.assertIn('name="member_id"', page)
        self.assertIn('name="lab"', page)
        self.assertIn('夏小溪', page)
        self.assertIn('lab 共用', page)
        for absent in ('Headscale', 'tag:', 'ACL', 'style=', 'onclick=', '<script>'):
            self.assertNotIn(absent, page)

    def test_unknown_ownership_never_looks_unassigned(self):
        for new in (False, True):
            page = render(manager=True, nodes=[device(7, '纸飞机')], labels_available=False, new=new)
            self.assertIn('暂时读不到设备归属', page)
            for absent in ('data-edit', 'data-filter="unassigned"', '暂时连不上', '/manage/network/new', '/manage/network/key"'):
                self.assertNotIn(absent, page)

    def test_pending_codes_keep_the_actual_recipient_and_never_render_raw_permissions(self):
        page = render(manager=True, keys=[dict(id='3', user=MEMBERS[1], lab=True, labels=['tag:p02']),
                                          dict(id='4', user=None, lab=True, labels=[]),
                                          dict(id='5', user=MEMBERS[0], lab=False, labels=['lab 共用'])])
        codes = page.split('id="keys-title"', 1)[1]
        self.assertIn('夏小溪 · lab 共用', codes)
        self.assertIn('实验室共用', codes)
        self.assertNotIn('林星舟 · lab 共用', codes)
        self.assertNotIn('tag:', codes)

    def test_missing_member_uses_flag_even_if_the_name_changes(self):
        node = dict(device(5, '共享屏', lab=True), ownerName='已停用', owner_missing=True)
        self.assertIn('data-missing-owner', render(manager=True, nodes=[node]))
        node.update(owner_missing=False, ownerName='归属待核对')
        self.assertNotIn('data-missing-owner', render(manager=True, nodes=[node]))

    def test_personal_legacy_row_warns_about_missing_access(self):
        page = render(nodes=[device(2, '旧平板')])
        self.assertIn('还没设是谁的，暂时连不上', page)
        self.assertNotIn('data-edit', page)

    def test_shared_ipv6_and_missing_addresses(self):
        page = render(lab_nodes=[dict(LAB, ipv4='', ipv6='2001:db8::3'), dict(LAB, ipv4='')])
        self.assertIn('data-copy="2001:db8::3"', page)
        self.assertIn('还没有地址', page)

    def test_admin_code_has_no_default_recipient(self):
        page = render(manager=True, new=True)
        self.assertIn('给谁用', page)
        self.assertIn('name="member_id"', page)
        self.assertIn('name="lab"', page)
        self.assertNotRegex(page, r'name="lab" value="true"[^>]*checked|<option value="m-a"[^>]*selected')
        self.assertNotIn('tag:', page)
        self.assertNotIn('name="member_id"', render(new=True))


class InheritedRoleTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def test_stargate_admin_role_is_read_only(self):
        self.login(1)
        target = self.directory.members[2]['attributes']['portal']
        path = '/manage/members/' + target['id']
        page = self.client.get(path).text
        self.assertIn('随 STARGATE 管理员', page)
        self.assertNotIn('name="network_admin"', page)
        self.assertIn('name="amax_role"', page)
        target['amax_role'] = 'member'
        self.assertIn('name="network_admin"', self.client.get(path).text)
