"""The identity service's sign-in pages: brand.css only restyles what authentik shows, and branding.py stores
the logo and background and puts a way back to the portal in the page footer."""
from pathlib import Path
import re
from runpy import run_path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


AUTHENTIK_DEPLOY = Path(__file__).resolve().parents[1] / 'deploy/authentik'
CSS = (AUTHENTIK_DEPLOY / 'brand.css').read_text()


def rules(css):
    """Innermost CSS rules as (selector, declarations); rules inside @media come out as plain rules."""
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    return [(selector.strip(), body) for selector, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css)]


def declares(body, prop, value):
    return re.search(r'(^|;)\s*' + re.escape(prop) + r'\s*:\s*' + re.escape(value), body) is not None


class BrandCssTests(unittest.TestCase):
    def test_nothing_authentik_shows_is_hidden(self):
        """Fields, required marks, errors, the language menu and the footer stay; the sheet only restyles them."""
        for selector, body in rules(CSS):
            self.assertFalse(declares(body, 'display', 'none'), selector)
            self.assertFalse(declares(body, 'visibility', 'hidden'), selector)
            self.assertFalse(declares(body, 'content', 'none'), selector)

    def test_error_icons_stay_visible(self):
        for selector, body in rules(CSS):
            if 'alert__icon' in selector or 'helper-text-icon' in selector:
                self.assertFalse(declares(body, 'display', 'none'), selector)

    def test_buttons_keep_their_localised_text(self):
        for selector, body in rules(CSS):
            if 'pf-c-button' not in selector:
                continue
            self.assertNotRegex(body, r'content\s*:\s*["\']', selector)
            self.assertFalse(declares(body, 'font-size', '0'), selector)
            self.assertFalse(declares(body, 'color', 'transparent'), selector)

    def test_the_way_back_is_easy_to_tap_and_to_see(self):
        link = [body for selector, body in rules(CSS) if selector == 'ak-brand-links .pf-c-list a']
        self.assertTrue(link and declares(link[0], 'min-height', '2.75rem'))
        self.assertTrue(any('a:focus-visible' in selector for selector, _ in rules(CSS)))

    def test_the_sheet_loads_nothing_from_elsewhere(self):
        self.assertNotIn('url(', CSS)
        self.assertNotIn('@import', CSS)


class Rows(list):
    def update(self, **fields):
        for row in self:
            for key, value in fields.items():
                setattr(row, key, value)

    def values_list(self, field, flat=False):
        return Rows(getattr(row, field) for row in self)

    def first(self):
        return self[0] if self else None


class Table:
    def __init__(self, *rows):
        self.rows = list(rows)

    def all(self):
        return Rows(self.rows)

    def filter(self, **criteria):
        def matches(row):
            for key, value in criteria.items():
                if key.endswith('__startswith'):
                    if not str(getattr(row, key[:-len('__startswith')])).startswith(value):
                        return False
                elif getattr(row, key) != value:
                    return False
            return True
        return Rows(row for row in self.rows if matches(row))


def record(**fields):
    row = SimpleNamespace(saved=0, **fields)
    row.save = lambda: setattr(row, 'saved', row.saved + 1)
    return row


class BrandingScriptTests(unittest.TestCase):
    def run_branding(self, applications, footer_links):
        self.brand = record(default=True, attributes={}, branding_custom_css='', branding_favicon='', branding_title='',
                            branding_logo='', branding_default_flow_background='')
        self.files = {}
        self.tenant = record(footer_links=footer_links)
        self.flows = Table(*(record(slug=slug, title='') for slug in (
            'portal-enrollment', 'default-authentication-flow', 'default-password-change', 'default-provider-invalidation-flow')))
        modules = {
            'authentik.admin.files.manager': SimpleNamespace(
                get_file_manager=lambda usage: SimpleNamespace(save_file=self.files.__setitem__)),
            'authentik.admin.files.usage': SimpleNamespace(FileUsage=SimpleNamespace(MEDIA='media')),
            'authentik.brands.models': SimpleNamespace(Brand=SimpleNamespace(objects=Table(self.brand))),
            'authentik.core.models': SimpleNamespace(Application=SimpleNamespace(objects=Table(*applications))),
            'authentik.flows.models': SimpleNamespace(Flow=SimpleNamespace(objects=self.flows)),
            'authentik.providers.oauth2.models': SimpleNamespace(OAuth2Provider=SimpleNamespace(objects=Table())),
            'authentik.tenants.models': SimpleNamespace(Tenant=SimpleNamespace(objects=Table(self.tenant))),
        }
        read_text = Path.read_text
        read_bytes = Path.read_bytes

        def brand_bytes(path):
            return read_bytes(AUTHENTIK_DEPLOY / 'brand' / path.name if path.parent == Path('/tmp/brand') else path)
        with patch.dict(sys.modules, modules), \
                patch.object(Path, 'read_text', lambda path, *a, **k: '/* demo */' if str(path) == '/tmp/brand.css' else read_text(path, *a, **k)), \
                patch.object(Path, 'read_bytes', brand_bytes), \
                patch('builtins.print'):
            run_path(str(AUTHENTIK_DEPLOY / 'branding.py'))
        return self.tenant.footer_links

    def test_footer_leads_back_to_the_portal_address_it_registered(self):
        portal = record(slug='portal', meta_launch_url='https://portal.example.test')
        amax = record(slug='amax', meta_launch_url='https://amax.example.test')
        links = self.run_branding([amax, portal], [])
        self.assertEqual(links, [{'name': '回主站', 'href': 'https://portal.example.test/'}])
        self.assertEqual(self.brand.attributes['settings']['locale'], 'zh-Hans')

    def test_logo_and_background_come_from_the_files_it_stores(self):
        self.run_branding([], [])
        for theme in ('light', 'dark'):
            self.assertTrue(self.files[self.brand.branding_logo % {'theme': theme}])
        # authentik puts this address into the page as it is, so it has to name one real file.
        self.assertTrue(self.files[self.brand.branding_default_flow_background])
        # One morning for a light and a dark system: no theme brings its own picture.
        self.assertNotIn('--ak-global--background-image:', self.brand.branding_custom_css + CSS)

    def test_titles_that_authentik_ships_in_english_are_chinese(self):
        self.run_branding([], [])
        titles = {flow.slug: flow.title for flow in self.flows.rows}
        self.assertEqual(titles['default-password-change'], '修改密码')
        self.assertEqual(titles['default-provider-invalidation-flow'] % {'app': 'Mission'}, '已退出 Mission')

    def test_the_old_name_of_the_back_link_is_replaced(self):
        portal = record(slug='portal', meta_launch_url='https://portal.example.test/')
        links = self.run_branding([portal], [{'name': '返回入口', 'href': 'https://old.example.test/'}])
        self.assertEqual(links, [{'name': '回主站', 'href': 'https://portal.example.test/'}])

    def test_running_again_keeps_one_back_link_and_other_footer_links(self):
        portal = record(slug='portal', meta_launch_url='https://portal.example.test/')
        other = {'name': '使用说明', 'href': 'https://help.example.test/'}
        first = self.run_branding([portal], [other])
        again = self.run_branding([portal], first)
        self.assertEqual(again, [{'name': '回主站', 'href': 'https://portal.example.test/'}, other])

    def test_without_a_portal_application_no_back_link_is_made_up(self):
        other = {'name': '使用说明', 'href': 'https://help.example.test/'}
        self.assertEqual(self.run_branding([], [other]), [other])


if __name__ == '__main__':
    unittest.main()
