"""Member management, historical audit events and confirmation dialogs."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_http_permissions as fixtures
from identity.administration import OPERATIONS, describe_events

ROOT = Path(__file__).resolve().parent.parent


class Buttons(HTMLParser):
    """Every <button> with its attributes, text and enclosing form's action and fields."""
    def __init__(self, text):
        super().__init__()
        self.buttons, self.form, self.button = [], None, None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.form = {'action': attrs.get('action'), 'fields': {}, 'attrs': attrs}
        elif tag == 'input' and self.form is not None and attrs.get('type') == 'hidden':
            self.form['fields'][attrs.get('name')] = attrs.get('value')
        elif tag == 'button':
            self.button = {**attrs, 'text': '', 'form': self.form}
            self.buttons.append(self.button)

    def handle_data(self, data):
        if self.button is not None:
            self.button['text'] += data

    def handle_endtag(self, tag):
        if tag == 'button':
            self.button = None
        elif tag == 'form':
            self.form = None


class AdminPageTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_old_catalogue_name_is_not_shown_in_settings_or_role_confirmations(self):
        self.directory.apps[-1]['name'] = 'Emby'
        self.login(1)
        settings = self.client.get('/manage/settings').text
        self.assertIn('<summary>pilipala</summary>', settings)
        self.assertNotIn('Emby', settings)
        for legacy in (False, True):
            self.directory.members[3]['attributes']['portal']['legacy_media'] = legacy
            page = self.client.get('/manage/members/id3').text
            self.assertNotIn('Emby', page)
            self.assertIn('pilipala 将自动启用', page)
            self.assertNotIn('独立 pilipala 账号', page)
            self.assertNotIn('另行处理', page)

    def test_service_controls_are_absent_from_member_list_and_detail(self):
        self.login(1)
        for path in ('/manage', '/manage/members/id3'):
            page = self.client.get(path).text
            for old in ('能用的服务', '/manage/grant', '/manage/network/members', '组网资格'):
                self.assertNotIn(old, page)
            self.assertIn('/manage/account', page)

    def test_stale_undo_from_an_older_session_is_discarded(self):
        self.login(1)
        with self.client.session_transaction() as session:
            session['_flashes'] = [('undo', {'app': 'media', 'message': 'old notice'})]
        page = self.client.get('/manage')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('old notice', page.text)
        self.assertNotIn('/manage/grant', page.text)

    def test_no_undo_when_the_platforms_have_not_caught_up(self):
        self.login(1)
        self.app.extensions['publish'] = lambda **options: False
        self.post('/manage/account', user_pk='3', enabled='false')
        page = self.client.get('/manage')
        self.assertIn('业务平台尚未同步', page.text)
        self.assertNotIn('class="notice undo"', page.text)

    def test_members_can_be_searched_and_filtered(self):
        portal = self.directory.members[3]['attributes']['portal']
        portal.pop('realname')
        self.directory.members[2]['is_active'] = False
        self.login(1)
        page = self.client.get('/manage').text
        self.assertIn('data-find="members"', page)
        chips = dict(re.findall(r'data-flag="(\w*)" aria-pressed="\w+">(\S+ <b>\d+</b>)', page))
        self.assertEqual(chips, {'': '全部 <b>3</b>', 'unnamed': '未实名 <b>1</b>', 'off': '已停用 <b>1</b>', 'admin': '管理员 <b>2</b>'})
        cards = re.findall(r'<a class="mrow[^"]*" href="/manage/members/[^"]+" data-person="m-\d+" data-text="([^"]*)" data-flags="([^"]*)">', page)
        self.assertEqual([flags.split() for _, flags in cards], [['admin'], ['off', 'admin'], ['unnamed']])
        self.assertIn('member3', cards[2][0])
        # Every row leads to that person's own details, by the account's number and never by name.
        self.assertEqual(re.findall(r'<a class="mrow[^"]*" href="/manage/members/[^"]+" data-person="m-(\d+)"', page), re.findall(r'<article class="person" id="m-(\d+)"', page))
        # The recovery explanation stands next to each button that makes a link, and nowhere else.
        self.assertEqual(page.count('30 分钟'), page.count('>生成恢复链接</button>'))
        script = (ROOT / 'dist/account.js').read_text()
        self.assertIn("document.querySelectorAll('[data-find]')", script)

    def test_network_managers_have_no_separate_members_page(self):
        self.directory.members[2]['attributes']['portal'].update(network_admin=True, amax_role='member')
        self.login(2)
        self.assertEqual(self.client.get('/manage/network/members').status_code, 404)
        page = self.client.get('/manage/members/id3').text
        self.assertIn('href="/manage/network"', page)
        for absent in ('生成恢复链接', '管理角色', '停用账号</button>', '邀请成员', '/manage/settings'):
            self.assertNotIn(absent, page)


class OperationLogTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login
    post = fixtures.HttpPermissionTests.post

    def test_every_recorded_operation_has_words(self):
        source = '\n'.join(path.read_text() for path in (ROOT / 'identity').glob('*.py'))
        recorded = set(re.findall(r"audit\((?:'[\w-]+', )?'([a-z]+(?:\.[a-z]+)+)'[,)]", source))
        for prefix, values in [('invitation.', ('rotate', 'disable')),
                               ('network.node.', ('expire', 'delete', 'rename')), ('media.', ('applied', 'failed'))]:
            self.assertIn("'" + prefix + "'+", source.replace(' + ', '+'))
            recorded |= {prefix + value for value in values}
        self.assertLessEqual(recorded, set(OPERATIONS), recorded - set(OPERATIONS))

    def test_log_lines_name_people_entries_and_devices(self):
        users = self.directory.users()
        apps = self.directory.applications()
        row = lambda actor, operation, target, detail='{}': {'at': 1, 'actor': actor, 'operation': operation, 'target': target, 'detail': detail}
        lines = [e['line'] for e in describe_events([
            row('id1', 'grant.allow', 'id3', '{"app": "media"}'),
            row('id1', 'grant.inherit', 'id3', '{"app": "media"}'),
            row('id1', 'grant.deny', 'id3', '{"app": "amax"}'),
            row('id1', 'grant.inherit', 'id3', '{"app": "amax"}'),
            row('id1', 'grant.allow', 'id3', '{"app": "network"}'),
            row('id1', 'grant.inherit', 'id3', '{"app": "network"}'),
            row('id2', 'network.node.expire', '46', '{"name": "lab-laptop"}'),
            row('id2', 'network.node.delete', '47'),
            row('id2', 'network.key.create', '63', '{"group": "101"}'),
            row('media-agent', 'media.applied', 'id3', '{"revision": "r1"}'),
            row('id1', 'account.delete', 'id9', '{"name": "Former member"}'),
            row('id1', 'invitation.rotate', 'team'),
        ], users, apps)]
        self.assertEqual(lines, [
            'Member 1 · 开通 · Member 3 · pilipala', 'Member 1 · 已关闭 · Member 3 · pilipala',
            'Member 1 · 已关闭 · Member 3 · STARGATE', 'Member 1 · 默认可用 · Member 3 · STARGATE',
            'Member 1 · 开通 · Member 3 · Tail', 'Member 1 · 已关闭 · Member 3 · Tail',
            'Member 2 · 撤销设备接入 · 设备 lab-laptop',
            'Member 2 · 删除设备 · 设备 #47', 'Member 2 · 签发接入码 · 接入码 #63', 'pilipala 同步 · pilipala 账号已同步 · Member 3',
            'Member 1 · 删除账号 · Former member', 'Member 1 · 更换邀请码 · 注册邀请'])

    def test_paused_registration_offers_one_way_back(self):
        # Pausing throws the code away, so the only way back is a new one: the button says so, and nothing is left to pause.
        self.login(1)
        for enabled in (True, False):
            catalog = {'pk': 'catalog', 'attributes': {'applications': self.directory.applications(), 'invitation': {'enabled': enabled}}}
            with patch.object(self.directory, 'catalog', return_value=catalog):
                page = self.client.get('/manage/settings').text
            buttons = re.findall(r'<button[^>]*name="action" value="(\w+)"[^>]*>([^<]+)</button>', page)
            self.assertEqual(buttons, [('rotate', '生成新邀请码'), ('disable', '暂停注册')] if enabled else [('rotate', '生成新邀请码并恢复注册')])
            self.assertIn('data-confirm="生成新邀请码？"', page)

    def test_settings_page_shows_words_and_filters(self):
        self.login(1)
        # An existing historical audit row keeps its raw DB payload while displaying the new site name and verb.
        self.app.extensions['workflow'].audit('id1', 'grant.deny', 'id3', {'app': 'amax'})
        self.app.extensions['workflow'].audit('id1', 'grant.allow', 'id3', {'app': 'media'})
        page = self.client.get('/manage/settings').text
        self.assertIn('Member 1 · 开通 · Member 3 · pilipala', page)
        self.assertIn('Member 1 · 已关闭 · Member 3 · STARGATE', page)
        self.assertNotIn('grant.allow', page)
        self.assertNotIn('拦下', page)
        self.assertIn('data-find="log"', page)
        self.assertEqual(re.findall(r'data-flags="(\w+)"><time', page), ['entry', 'entry'])
        with self.app.extensions['workflow'].connect() as db:
            raw = db.execute("SELECT operation, detail FROM audit WHERE operation='grant.deny'").fetchone()
            self.assertEqual(tuple(raw), ('grant.deny', '{"app": "amax"}'))


class ConfirmationTests(unittest.TestCase):
    setUp = fixtures.HttpPermissionTests.setUp
    tearDown = fixtures.HttpPermissionTests.tearDown
    login = fixtures.HttpPermissionTests.login

    def test_one_dialog_everywhere_and_no_native_confirm(self):
        shell = (ROOT / 'dist/shell.js').read_text()
        self.assertNotIn('window.confirm', shell)
        self.assertIn("ask.className = 'confirm'", shell)
        self.assertNotIn("getElementById('confirm')", (ROOT / 'dist/tail.js').read_text())
        self.assertNotIn('<dialog', (ROOT / 'templates/network.html').read_text())
        # Tail loads the shared styles, so there is one look for it too.
        self.assertIn('.confirm-actions .confirm-ok[data-tone=primary]', (ROOT / 'dist/styles.css').read_text())
        self.assertIn('href="/styles.css"', (ROOT / 'templates/inner.html').read_text())

    def test_each_action_keeps_exactly_its_one_confirmation(self):
        self.directory.members[3]['attributes']['portal']['grants'] = {'media': {'state': 'allow'}}
        self.login(1)
        buttons = Buttons(self.client.get('/manage').text).buttons
        asked = [(b['text'].strip(), b.get('data-confirm')) for b in buttons if b.get('data-confirm')]
        # Member 3 (others are admins and owner-only): no confirmation was added or dropped, only reworded.
        self.assertIn(('停用账号', '停用 Member 3（@member3）？'), asked)
        self.assertIn(('授予', 'Member 3 · 授予STARGATE 管理员？'), asked)
        grant_asks = [b for b in buttons if b.get('data-confirm') and b['form']['action'] == '/manage/grant']
        self.assertEqual(grant_asks, [])
        hold = next(b for b in buttons if b.get('value') == 'delete' and b['form']['fields'].get('user_pk') == '3')
        self.assertEqual((hold['data-confirm'], hold['data-ok']), ('永久删除 Member 3 的账号？账号将无法再登录。', '永久删除'))
        # Signing out everywhere is on the account page and asks once, naming what is and is not covered (test_pass_menu).
        buttons = Buttons(self.client.get('/account').text).buttons
        self.assertIn(('撤销所有设备的登录', '撤销所有设备的登录？'), [(b['text'], b.get('data-confirm')) for b in buttons])
        self.assertNotIn('/account/logout-all', self.client.get('/').text)


if __name__ == '__main__':
    unittest.main()
