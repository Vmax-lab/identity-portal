"""Exercise the exact native enrollment expression with synthetic invitation data."""
import ast
import hashlib
from pathlib import Path
import sys
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from identity.policy import desired_decision


class EnrollmentTests(unittest.TestCase):
    def enroll(self, code, **fields):
        bootstrap = ast.parse((Path(__file__).resolve().parents[1]/'deploy/authentik-policies.example.py').read_text())
        expression = next(n.value.value for n in bootstrap.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'ENROLLMENT_POLICY' for t in n.targets))
        catalog = SimpleNamespace(attributes={'invitation': {'enabled': True, 'digest': hashlib.sha256(b'synthetic-invite').hexdigest()}})
        group = SimpleNamespace(objects=SimpleNamespace(get=lambda **kw: catalog))
        data = {'username':'new-member', 'cohort':'2025', 'advisor':'导师', 'real_name':'新成员', 'password':'synthetic-password', 'password_repeat':'synthetic-password',
                'invite':code, 'is_active':True, 'attributes':{'portal':{'owner':True, 'portal_admin':True, 'network_admin':True}}, 'groups':['owners'], **fields}
        scope={'request':SimpleNamespace(context={'prompt_data':data}), 'ak_message':lambda message:None}
        exec('def validate():\n'+textwrap.indent(expression, '    '), scope)
        with patch.dict(sys.modules, {'authentik':SimpleNamespace(), 'authentik.core':SimpleNamespace(), 'authentik.core.models':SimpleNamespace(Group=group)}):
            return scope['validate'](), data

    def test_registration_still_requires_invitation(self):
        self.assertFalse(self.enroll('')[0])
        self.assertFalse(self.enroll('wrong-invite')[0])

    def test_valid_invitation_creates_member_with_default_service_access(self):
        valid, data = self.enroll('synthetic-invite')
        self.assertTrue(valid)
        attrs = data['attributes']['portal']
        self.assertFalse(attrs['owner'])
        self.assertFalse(attrs.get('portal_admin'))
        self.assertFalse(attrs.get('network_admin'))
        self.assertEqual(attrs['amax_role'], 'member')
        self.assertEqual(attrs['grants'], {})
        self.assertNotIn('groups', data)
        user={'is_active':True, 'attributes':data['attributes']}
        self.assertEqual(data['name'], '新成员')
        self.assertEqual(attrs['realname'], {'cohort': '25', 'advisor': '导师', 'name': '新成员'})
        for app_id in ('amax','mission'):
            app={'id':app_id, 'integrated':True}
            self.assertTrue(desired_decision(user, app)['allowed'], app_id)
        self.assertTrue(desired_decision(user, {'id': 'network', 'access_type': 'devices'})['allowed'])
        self.assertEqual(desired_decision(user, {'id': 'media', 'integrated': True})['state'], 'not_granted')

    def test_registration_requires_cohort_advisor_and_real_name(self):
        for fields in [{'cohort': ''}, {'cohort': '5'}, {'advisor': ''}, {'real_name': ''}, {'advisor': '甲-丙'}, {'real_name': '戊 乙丁'}]:
            self.assertFalse(self.enroll('synthetic-invite', **fields)[0], fields)

