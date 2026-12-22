"""What a member's own page and the return links show: device states in words, never an unread list as "none",
one person's address from the list, and the source marker kept on every step of a trip from another site."""
import unittest

import test_back_source as back_fixtures
import test_member_page as fixtures
from identity.app import stargate_member_link
from identity.network import NetworkError


class MemberViewTests(unittest.TestCase):
    setUp = fixtures.MemberPageTests.setUp
    tearDown = fixtures.MemberPageTests.tearDown
    login = fixtures.MemberPageTests.login

    def block(self, page):
        return page.split('<h3>Tail 设备</h3>')[1].split('</section>')[0]

    def test_devices_of_one_person_with_what_can_be_done(self):
        self.login(1)
        page = self.client.get('/manage/members/id2').text
        block = self.block(page)
        self.assertIn('My device', block)
        self.assertIn('撤销接入', block)
        self.assertIn('还有 1 个没用掉的接入码', block)
        self.assertIn('href="/manage/network"', block)
        self.assertIn('name="next" value="/manage/members/id2"', block)
        self.assertNotIn('data-load', page)
        self.assertIn('class="people-back" href="/manage"', page)
        self.assertNotIn('class="people-side"', page)
        self.assertIn('name="next" value="/manage/members/id2"', page)

    def test_revoking_device_from_member_page_stays_on_member_page_and_rejects_unsafe_next(self):
        post = fixtures.MemberPageTests.post
        self.login(1)
        # Valid next=/manage/members/<id> stays on that member's detail page.
        res = post(self, '/manage/network/node', id='20', action='expire', next='/manage/members/id2')
        self.assertEqual((res.status_code, res.location), (302, '/manage/members/id2'))
        # Omitting next or passing unsafe/non-member paths falls back to /manage/network.
        for bad in ('', 'https://evil.example/manage/members/id2', '//evil.example/manage/members/id2',
                    '/manage/settings', '/account', '/manage/members/', '/manage/members/../settings',
                    '/manage/members/id2/extra', '/manage/members/id2?x=1'):
            res = post(self, '/manage/network/node', id='20', action='expire', next=bad)
            self.assertEqual((res.status_code, res.location), (302, '/manage/network'), repr(bad))
        # Network failure during revoke from member page links back to that member page to verify.
        def fail(*_, **__):
            raise NetworkError('操作结果尚未确认，请先刷新列表核对，不要重复提交。')
        self.network.call = fail
        err = post(self, '/manage/network/node', id='20', action='expire', next='/manage/members/id2')
        self.assertEqual(err.status_code, 503)
        self.assertIn('href="/manage/members/id2"', err.text)

    def test_personal_device_route_ignores_member_next(self):
        post = fixtures.MemberPageTests.post
        self.directory.members[2]['attributes']['portal']['grants'] = {'network': {'state': 'allow'}}
        self.login(2)
        res = post(self, '/network/node', id='20', action='expire', next='/manage/members/id2')
        self.assertEqual((res.status_code, res.location), (302, '/network'))

    def test_stargate_member_link_matches_stargate_route_rules_and_falls_back(self):
        for good in ('id2', '7c4ada62-ebcc-4bc3-87c6-e6495e632870', 'user_01', 'a' * 64):
            self.assertEqual(stargate_member_link('https://amax.example/', good),
                             {'url': f'https://amax.example/#admin/members/{good}', 'direct': True}, good)
        for bad in (None, '', '-bad', '_bad', 'a' * 65, 'has/slash', 'has.dot', 'has space', '中文id', '<b>'):
            self.assertEqual(stargate_member_link('https://amax.example/', bad),
                             {'url': 'https://amax.example/#admin/members', 'direct': False}, repr(bad))

        # Owner with amax_role=admin gets the direct STARGATE member link for valid IDs.
        self.directory.members[1]['attributes']['portal']['amax_role'] = 'admin'
        self.login(1)
        page = self.client.get('/manage/members/id2').text
        self.assertIn('href="https://compute.example/#admin/members/id2">在 STARGATE 管理</a>', page)
        self.assertNotIn('请按用户名核对，避免选到同名成员。', page)

        # Missing or non-conforming business ID falls back to the list URL and original wording.
        for bad_id in ('-legacy-id', 'id.with.dot', ''):
            self.directory.members[3]['attributes']['portal']['id'] = bad_id
            manage_page = self.client.get('/manage').text
            article = manage_page.split('id="m-3"')[1].split('</article>')[0]
            self.assertIn('href="https://compute.example/#admin/members">打开成员列表</a>', article, repr(bad_id))
            self.assertIn('请按用户名核对，避免选到同名成员。', article, repr(bad_id))

        # Admins without amax_role=admin (and network-only admins) still never see the STARGATE entry.
        self.directory.members[1]['attributes']['portal']['amax_role'] = 'member'
        page_without_amax = self.client.get('/manage/members/id2').text
        self.assertNotIn('STARGATE 额度与服务器', page_without_amax)
        self.assertNotIn('在 STARGATE 管理', page_without_amax)
        self.assertNotIn('打开成员列表', page_without_amax)

    def test_an_unread_list_never_looks_like_no_devices(self):
        self.login(1)
        self.network.nodes, self.network.keys = [], []
        self.assertIn('暂无设备', self.block(self.client.get('/manage/members/id2').text))

        def fail(*_, **__):
            raise NetworkError('offline')
        self.network.call = fail
        block = self.block(self.client.get('/manage/members/id2').text)
        self.assertIn('暂时读不到', block)
        self.assertIn('不代表没有设备', block)
        self.assertNotIn('暂无设备', block)
        self.assertNotIn('0 ', block)

    def test_unlinked_person_is_said_so(self):
        self.login(1)
        self.assertIn('未关联', self.block(self.client.get('/manage/members/id3').text))

    def test_list_rows_lead_to_the_person_and_say_where_to_read_devices(self):
        self.login(1)
        page = self.client.get('/manage').text
        self.assertIn('href="/manage/members/id2" data-person="m-2"', page)
        self.assertIn('data-load="/manage/members/id2"', page)
        self.assertNotIn('name="next" value="/manage/members/', page)


class ReturnLinkTests(unittest.TestCase):
    """Every page of the trip shows the way back and passes the marker on."""
    setUp = back_fixtures.BackSourceTests.setUp
    tearDown = back_fixtures.BackSourceTests.tearDown
    login = back_fixtures.BackSourceTests.login

    def test_account_and_device_pages_keep_the_marker(self):
        self.login(2)
        page = self.client.get('/account?from=mission').text
        self.assertIn('>返回 Mission</a>', page)
        self.assertIn('href="/account/password?from=mission"', page)
        self.assertIn('<input type="hidden" name="from" value="mission">', page)
        for path, onward in (('/network', '/network/new?from=mission'), ('/network/new', '/network?from=mission')):
            page = self.client.get(path + '?from=mission').text
            self.assertIn('>返回 Mission</a>', page, path)
            self.assertIn(f'href="{onward}"', page, path)
        net_page = self.client.get('/network?from=mission').text
        self.assertEqual(net_page.count('<input type="hidden" name="from" value="mission">'), 4)

    def test_without_a_source_nothing_is_added(self):
        self.login(2)
        for path in ('/account', '/account?from=elsewhere', '/network', '/network/new'):
            page = self.client.get(path).text
            self.assertNotIn('?from=', page, path)
            self.assertNotIn('name="from"', page, path)
            self.assertNotIn('>返回 Mission</a>', page, path)


if __name__ == '__main__':
    unittest.main()
