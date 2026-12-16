"""Configure the existing portal recovery flow. Call migrate() from ak shell."""
from django.db import transaction

from authentik.flows.models import Flow, FlowStageBinding
from authentik.flows.planner import cache_key
from authentik.flows.signals import delete_cache_prefix
from authentik.policies.expression.models import ExpressionPolicy
from authentik.policies.models import PolicyBinding
from authentik.stages.deny.models import DenyStage


GUIDANCE = (
    '忘记密码，请联系门户所有者。只有所有者可以在门户「管理」页为你生成 '
    '30 分钟内有效的一次性恢复链接。打开链接即可设置新密码。'
)
GUIDANCE_STAGE = 'example-recovery-guidance'
GUIDANCE_POLICY = 'example-recovery-no-link'
LINK_POLICY = 'example-recovery-restored-link'
LEGACY_POLICY = 'example-recovery-token'
HAS_PENDING_USER = 'request.context.get("pending_user") is not None'
HAS_RECOVERY_LINK = HAS_PENDING_USER + ' and request.context.get("is_restored") is not None'
RECOVERY_STAGES = (
    (10, 'example-recovery-password'),
    (20, 'example-recovery-write'),
    (100, 'example-enrollment-login'),
    (110, 'example-enrollment-return'),
)


def _read_bindings():
    flow = Flow.objects.select_for_update().get(slug='example-recovery')
    rows = list(FlowStageBinding.objects.filter(target=flow).select_related('stage'))
    bindings = {(row.order, row.stage.name): row for row in rows}
    guidance = bindings.pop((0, GUIDANCE_STAGE), None)
    if len(rows) != len(bindings) + (guidance is not None) or bindings.keys() != set(RECOVERY_STAGES):
        raise ValueError('Unexpected example-recovery stages. No changes applied.')
    return flow, tuple(bindings[key] for key in RECOVERY_STAGES), guidance


def _policy(name, expression):
    policy, _ = ExpressionPolicy.objects.update_or_create(name=name, defaults={
        'expression': expression, 'execution_logging': False,
    })
    return policy


def _bind(target, policy):
    PolicyBinding.objects.update_or_create(target=target, policy=policy, order=0, defaults={
        'enabled': True, 'negate': False, 'failure_result': False,
    })


def _evaluate_at_execution(binding):
    fields = {'evaluate_on_plan': False, 're_evaluate_policies': True, 'policy_engine_mode': 'all'}
    changes = [field for field, value in fields.items() if getattr(binding, field) != value]
    if changes:
        for field in changes:
            setattr(binding, field, fields[field])
        binding.save(update_fields=changes)


def _clear_plans_after_commit(flow):
    # authentik only drops the planned-flow cache here, not tokens or browser sessions.
    transaction.on_commit(lambda: delete_cache_prefix(f'{cache_key(flow)}*'))


@transaction.atomic
def migrate():
    """Show the guidance stage to visitors without a restored recovery link."""
    flow, protected, guidance = _read_bindings()
    deny, _ = DenyStage.objects.update_or_create(name=GUIDANCE_STAGE, defaults={'deny_message': GUIDANCE})
    if guidance is None:
        guidance = FlowStageBinding.objects.create(target=flow, stage=deny, order=0)
    require_link = _policy(LINK_POLICY, 'return ' + HAS_RECOVERY_LINK)
    no_link = _policy(GUIDANCE_POLICY, 'return not (' + HAS_RECOVERY_LINK + ')')
    # The recovery API serializes a plan before is_restored exists. Cached plans
    # also reuse the stage list across different contexts. Branch only at execution.
    _evaluate_at_execution(guidance)
    _bind(guidance, no_link)
    for binding in protected:
        _evaluate_at_execution(binding)
        _bind(binding, require_link)
    PolicyBinding.objects.filter(target=flow, policy__name=LEGACY_POLICY).delete()
    _clear_plans_after_commit(flow)
    print('Portal password recovery guidance enabled.')


@transaction.atomic
def rollback():
    """Restore the original flow-level gate while preserving saved link plans."""
    flow, protected, guidance = _read_bindings()
    _bind(flow, _policy(LEGACY_POLICY, 'return ' + HAS_PENDING_USER))
    for binding in protected:
        PolicyBinding.objects.filter(target=binding, policy__name=LINK_POLICY).delete()
    if guidance is not None:
        # A link issued after migration may contain this binding. Keep the row
        # and make it inert so even those saved plans can still be restored.
        _bind(guidance, _policy(GUIDANCE_POLICY, 'return False'))
    _clear_plans_after_commit(flow)
    print('Original portal password recovery gate restored.')
