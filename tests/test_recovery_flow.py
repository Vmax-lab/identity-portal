"""Test the installed recovery bindings and expressions with an in-memory ORM."""
import ast
from pathlib import Path
from runpy import run_path
import sys
from textwrap import indent
from types import SimpleNamespace
import unittest
from unittest.mock import patch


AUTHENTIK_DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'


class Query:
    def __init__(self, table, rows):
        self.table = table
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)

    def select_related(self, *fields):
        return self

    def delete(self):
        for row in self.rows:
            self.table.rows.remove(row)


class Table:
    def __init__(self, **defaults):
        self.rows = []
        self.defaults = defaults

    def select_for_update(self):
        return self

    def filter(self, **criteria):
        def matches(row):
            for field, expected in criteria.items():
                value = row
                for part in field.split('__'):
                    value = getattr(value, part, None)
                if value != expected:
                    return False
            return True

        return Query(self, [row for row in self.rows if matches(row)])

    def get(self, **criteria):
        row, = self.filter(**criteria)
        return row

    def create(self, **fields):
        row = SimpleNamespace(**{**self.defaults, **fields})
        self.rows.append(row)
        return row

    def update_or_create(self, defaults, **criteria):
        rows = list(self.filter(**criteria))
        if rows:
            row, = rows
            vars(row).update(defaults)
            return row, False
        return self.create(**criteria, **defaults), True


def evaluate(expression, context):
    messages = []
    scope = {'request': SimpleNamespace(context=context), 'ak_message': messages.append}
    exec('def policy():\n' + indent(expression, '    '), scope)
    return scope['policy']()


class RecoveryFlowTests(unittest.TestCase):
    def setUp(self):
        self.flow_table = Table()
        self.stages = Table()
        self.stage_bindings = Table(evaluate_on_plan=False, re_evaluate_policies=True, policy_engine_mode='all')
        self.policies = Table()
        self.bindings = Table(enabled=True, failure_result=False, negate=False)
        self.flow = self.flow_table.create(slug='example-recovery')
        self.help_stage = Table()
        self.original_stages = ['example-recovery-password', 'example-recovery-write',
                                'example-enrollment-login', 'example-enrollment-return']
        self.original_bindings = [
            self.stage_bindings.create(target=self.flow, order=order, stage=self.stages.create(name=name))
            for order, name in zip((10, 20, 100, 110), self.original_stages, strict=True)
        ]
        policy = self.policies.create(name='example-recovery-token',
                                      expression='return request.context.get("pending_user") is not None')
        self.bindings.create(target=self.flow, policy=policy, order=0)
        modules = {
            'django.db': SimpleNamespace(transaction=SimpleNamespace(
                atomic=lambda function: function, on_commit=lambda callback: callback())),
            'authentik.flows.models': SimpleNamespace(
                Flow=SimpleNamespace(objects=self.flow_table), FlowStageBinding=SimpleNamespace(objects=self.stage_bindings)),
            'authentik.flows.planner': SimpleNamespace(cache_key=lambda flow: 'cache/' + flow.slug),
            'authentik.flows.signals': SimpleNamespace(delete_cache_prefix=lambda prefix: None),
            'authentik.policies.expression.models': SimpleNamespace(ExpressionPolicy=SimpleNamespace(objects=self.policies)),
            'authentik.policies.models': SimpleNamespace(PolicyBinding=SimpleNamespace(objects=self.bindings)),
            'authentik.stages.deny.models': SimpleNamespace(DenyStage=SimpleNamespace(objects=self.help_stage)),
        }
        with patch.dict(sys.modules, modules):
            self.migration = run_path(str(AUTHENTIK_DEPLOY / 'authentik-recovery.example.py'))

    def passes(self, target, context):
        return all(evaluate(row.policy.expression, context) for row in self.bindings.filter(target=target, enabled=True))

    def plan(self, context):
        if not self.passes(self.flow, context):
            return []
        return [row for row in sorted(self.stage_bindings.rows, key=lambda row: row.order)
                if not row.evaluate_on_plan or self.passes(row, context)]

    def execute(self, plan, context):
        return [row.stage for row in plan
                if not row.re_evaluate_policies or self.passes(row, context)]

    def test_direct_visit_only_gets_guidance(self):
        self.migration['migrate']()
        # authentik can reuse a cached stage list with a new context.
        plan = self.plan({'pending_user': object()})
        for context in ({}, {'pending_user': object()}):
            stages = self.execute(plan, context)
            self.assertEqual([stage.name for stage in stages], ['example-recovery-guidance'])
            self.assertIn('联系门户所有者', stages[0].deny_message)
            self.assertIn('30 分钟内有效的一次性恢复链接', stages[0].deny_message)

    def test_restored_link_reaches_password_write_login_and_return(self):
        # The old link has a serialized list of the original bindings.
        user = SimpleNamespace(password='old')
        old_plan = self.plan({'pending_user': user})
        self.migration['migrate']()
        new_plan = self.plan({'pending_user': user})
        tree = ast.parse((AUTHENTIK_DEPLOY / 'authentik-policies.example.py').read_text())
        password_policy = next(ast.literal_eval(node.value) for node in tree.body
                               if isinstance(node, ast.Assign) and any(
                                   isinstance(target, ast.Name) and target.id == 'RECOVERY_PASSWORD_POLICY'
                                   for target in node.targets))
        for plan in (old_plan, new_plan):
            with self.subTest(plan=plan):
                context = {'pending_user': user, 'is_restored': object(), 'prompt_data': {
                    'password': 'synthetic-new-password', 'password_repeat': 'synthetic-new-password',
                    'username': 'ignored',
                }}
                stages = self.execute(plan, context)
                self.assertEqual([stage.name for stage in stages], self.original_stages)
                self.assertTrue(evaluate(password_policy, context))
                self.assertEqual(context['prompt_data'], {'password': 'synthetic-new-password'})

    def test_repeat_and_rollback_preserve_bindings_and_saved_links(self):
        self.migration['migrate']()
        tables = (self.stage_bindings, self.policies, self.help_stage, self.bindings)

        def snapshot():
            return [[(id(row), vars(row).copy()) for row in table.rows] for table in tables]

        first = snapshot()
        self.migration['migrate']()
        self.assertEqual(snapshot(), first)
        minted = self.plan({'pending_user': object()})
        self.migration['rollback']()
        rollback = snapshot()
        self.migration['rollback']()
        self.assertEqual(snapshot(), rollback)
        self.assertFalse(self.plan({}))
        self.assertEqual([stage.name for stage in self.execute(minted, {'pending_user': object(), 'is_restored': object()})],
                         self.original_stages)
        for stored, original in zip(self.stage_bindings.rows[:4], self.original_bindings, strict=True):
            self.assertIs(stored, original)
        self.migration['migrate']()
        self.assertEqual([stage.name for stage in self.execute(self.plan({}), {})], ['example-recovery-guidance'])

    def test_unexpected_stage_leaves_the_old_flow_gate_in_place(self):
        self.stage_bindings.create(target=self.flow, order=5, stage=self.stages.create(name='unmanaged-stage'))
        with self.assertRaisesRegex(ValueError, 'Unexpected example-recovery stages'):
            self.migration['migrate']()
        self.assertFalse(self.plan({}))
        self.assertEqual(self.help_stage.rows, [])
