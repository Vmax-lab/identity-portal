"""Run with `ak shell` in the pinned authentik image, after default blueprints.

Configuration is an operator-owned, mode 0600 JSON file. Imports are one-time:
running this again never resets a member's password, grants, or account status.
No credentials or personal account lists are printed.
Copy recovery_migration.py to /tmp/portal-recovery-migration.py before first setup.
"""
import base64
import json
import os
from pathlib import Path
from runpy import run_path
import sqlite3

from django.db import transaction
from guardian.shortcuts import assign_perm
from authentik.brands.models import Brand
from authentik.blueprints.models import BlueprintInstance
from authentik.core.apps import Setup
from authentik.core.models import Application, Group, Token, TokenIntents, User
from authentik.crypto.models import CertificateKeyPair
from authentik.flows.models import Flow, FlowStageBinding, FlowAuthenticationRequirement
from authentik.policies.expression.models import ExpressionPolicy
from authentik.policies.models import PolicyBinding
from authentik.providers.oauth2.models import OAuth2Provider, ScopeMapping
from authentik.rbac.models import Role
from authentik.stages.identification.models import IdentificationStage
from authentik.stages.prompt.models import Prompt, PromptStage
from authentik.stages.user_login.models import UserLoginStage
from authentik.stages.user_write.models import UserWriteStage
from authentik.stages.redirect.models import RedirectStage
from authentik.tenants.models import Tenant
from authentik.providers.ldap.models import LDAPProvider
from authentik.outposts.models import Outpost
from authentik.stages.password.models import PasswordStage


# 注册表单：顺序、标签和每项下面的说明。enrollment.py 从这里读取，同步到现役身份服务。
ENROLLMENT_PROMPTS = [
    ('username', '用户名', 'username', '登录用，2–24 个字，可用汉字、字母、数字、_ 和 -，注册后不能改'),
    ('cohort', '届', 'text', '入学年份后两位，例如 23'),
    ('advisor', '导师', 'text', '导师姓名'),
    ('real_name', '姓名', 'text', '你的真实姓名，各平台显示这个名字'),
    ('password', '密码', 'password', '至少 8 位'),
    ('password_repeat', '再次输入密码', 'password', ''),
    ('invite', '团队邀请码', 'text', '向管理员要。新账号可进 AMAX 和 mission；影音、Tail 和 GPU 额度由管理员另开')]

ENROLLMENT_POLICY = '''
import hashlib
import hmac
import uuid
from authentik.core.models import Group
data = request.context.get("prompt_data", {})
catalog = Group.objects.get(name="portal-catalog").attributes
invite = catalog.get("invitation", {})
given = str(data.get("invite", "")).strip()
if not invite.get("enabled") or not hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), invite.get("digest", "")):
    ak_message("邀请码无效或已停用，请联系团队所有者。")
    return False
username = str(data.get("username", "")).strip()
cohort = str(data.get("cohort", "")).strip()
cohort = cohort[2:] if len(cohort) == 4 and cohort.startswith("20") else cohort
advisor = str(data.get("advisor", "")).strip()
real = str(data.get("real_name", "")).strip()
password = data.get("password", "")
if not 2 <= len(username) <= 24 or not all(c.isalnum() or c in "_-" for c in username):
    ak_message("用户名需为 2–24 个汉字、字母、数字、下划线或短横线。")
    return False
if not (len(cohort) == 2 and cohort.isascii() and cohort.isdigit()):
    ak_message("届请填入学年份后两位，例如 23。")
    return False
if not (1 <= len(advisor) <= 16 and 1 <= len(real) <= 16) or "-" in advisor + real or any(c.isspace() for c in advisor + real):
    ak_message("导师和姓名各 1–16 个字，不含空格和短横线。")
    return False
if not 8 <= len(password) <= 128:
    ak_message("密码需为 8–128 字符。")
    return False
if password != data.get("password_repeat"):
    ak_message("两次输入的密码不一致。")
    return False
# Only these server-built values reach UserWriteStage. In particular, discard
# submitted groups, account type, is_active, role and arbitrary attributes.
data.clear()
data.update({"username": username, "name": real, "password": password,
             "attributes": {"portal": {"id": str(uuid.uuid4()), "owner": False,
                "amax_role": "member", "manages": [], "grants": {}, "session_version": 0,
                "realname": {"cohort": cohort, "advisor": advisor, "name": real}}}})
return True
'''

ACCESS_POLICY = '''
from authentik.core.models import Group
from data.portal_policy import decision
user = request.user
if not user.is_active or not user.attributes.get("portal", {}).get("id"):
    return False
app_id = APP_ID_LITERAL
if app_id == "portal":
    return True
applications = Group.objects.get(name="portal-catalog").attributes["applications"]
application = next((app for app in applications if app["id"] == app_id), None)
return decision({"is_active": user.is_active, "attributes": user.attributes}, application)["allowed"]
'''

RECOVERY_PASSWORD_POLICY = '''data = request.context.get("prompt_data", {})
password = data.get("password", "")
if not 8 <= len(password) <= 128 or password != data.get("password_repeat"):
    ak_message("请输入 8–128 字符的新密码，两次输入需一致。")
    return False
data.clear()
data["password"] = password
return True'''


def configure_ldap(config):
    """Native direct LDAP; local outposts expose only loopback ports."""
    if not config.get('ldap'):
        return
    flow, _ = Flow.objects.update_or_create(slug='portal-ldap-login', defaults={
        'name': '应用密码验证', 'title': '团队账号验证', 'designation': 'authentication'})
    identify, _ = IdentificationStage.objects.update_or_create(name='portal-ldap-identify', defaults={
        'user_fields': ['username']})
    password, _ = PasswordStage.objects.update_or_create(name='portal-ldap-password', defaults={
        'backends': ['authentik.core.auth.InbuiltBackend']})
    login, _ = UserLoginStage.objects.get_or_create(name='portal-ldap-login')
    for order, stage in ((10, identify), (20, password), (100, login)):
        FlowStageBinding.objects.update_or_create(target=flow, order=order, defaults={'stage': stage})
    for app_id, settings in config['ldap'].items():
        provider, _ = LDAPProvider.objects.update_or_create(name='portal-ldap-'+app_id, defaults={
            'base_dn': settings['base_dn'], 'authorization_flow': flow,
            'invalidation_flow': Flow.objects.get(slug='default-provider-invalidation-flow'),
            'bind_mode': 'direct', 'search_mode': 'direct', 'mfa_support': False})
        application, _ = Application.objects.update_or_create(slug=app_id+'-ldap', defaults={
            'name': app_id+' password authentication', 'provider': provider, 'policy_engine_mode': 'all'})
        expression = ACCESS_POLICY.replace('APP_ID_LITERAL', repr(app_id))
        if settings.get('search_user'):
            service, created = User.objects.get_or_create(username=settings['search_user'], defaults={
                'name': 'Media directory search', 'type': 'service_account', 'path': 'users/service-accounts'})
            if created:
                service.set_password(settings['search_password'])
                service.save()
            role, _ = Role.objects.get_or_create(name=app_id+'-ldap-search')
            assign_perm('authentik_providers_ldap.search_full_directory', role, provider)
            service.roles.add(role)
            expression = 'if request.user.pk == '+repr(service.pk)+':\n    return request.user.is_active\n'+expression
        policy, _ = ExpressionPolicy.objects.update_or_create(name='portal-ldap-access-'+app_id, defaults={
            'expression': expression, 'execution_logging': False})
        PolicyBinding.objects.update_or_create(target=application, order=0, defaults={'policy': policy, 'failure_result': False})
        outpost, _ = Outpost.objects.update_or_create(name='portal-ldap-'+app_id, defaults={
            'type': 'ldap', '_config': {'authentik_host': settings.get('outpost_host', config['identity_url']), 'refresh_interval': 'seconds=15'}})
        outpost.providers.set([provider])
        outpost.build_user_permissions(outpost.user)
        path = Path(settings['outpost_env'])
        path.write_text('AUTHENTIK_HOST='+settings.get('outpost_host', config['identity_url'])+'\nAUTHENTIK_TOKEN='+outpost.token.key+'\n')
        path.chmod(0o600)


@transaction.atomic
def configure(config):
    catalog, created = Group.objects.get_or_create(name='portal-catalog', defaults={
        'attributes': {'applications': config['applications'], 'invitation': config['invitation']}})
    if created and config.get('legacy_database'):
        with sqlite3.connect('file:'+config['legacy_database']+'?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            invite = db.execute("SELECT digest,enabled,max_uses FROM account_invites WHERE role='member'").fetchone()
            if not invite or invite['max_uses'] is not None:
                raise ValueError('Migration requires the existing unlimited member invitation.')
            catalog.attributes['invitation'] = {'digest': invite['digest'], 'enabled': bool(invite['enabled'])}
            catalog.save(update_fields=['attributes'])
            for row in db.execute('SELECT * FROM accounts'):
                if User.objects.filter(username=row['username']).exists():
                    raise ValueError('An imported username already exists; resolve before migration.')
                portal = {'id': row['id'], 'owner': row['id'] == config['owner_id'],
                          'amax_role': row['role'], 'manages': [], 'grants': {}, 'session_version': 0}
                if row['id'] in config.get('legacy_media', {}):
                    portal['legacy_media'] = config['legacy_media'][row['id']]
                user = User(username=row['username'], name=row['name'], is_active=bool(row['enabled']),
                            path='users/portal', attributes={'portal': portal})
                encoded = 'team_pbkdf2_sha256$'+str(row['iterations'])+'$'+base64.b64encode(row['salt']).decode()+'$'+base64.b64encode(row['password_hash']).decode()
                user.set_password_from_hash(encoded)
                user.save()

    flow, _ = Flow.objects.update_or_create(slug='portal-enrollment', defaults={
        'name': '创建团队账号', 'title': '注册账号', 'designation': 'enrollment',
        'authentication': 'require_unauthenticated'})
    prompts = []
    for order, (field, label, kind, hint) in enumerate(ENROLLMENT_PROMPTS):
        prompt, _ = Prompt.objects.update_or_create(name='portal-'+field, defaults={
            'field_key': field, 'label': label, 'type': kind, 'required': True,
            'order': order, 'placeholder': '', 'sub_text': hint})
        prompts.append(prompt)
    stage, _ = PromptStage.objects.get_or_create(name='portal-enrollment-prompt')
    stage.fields.set(prompts)
    policy, _ = ExpressionPolicy.objects.update_or_create(name='portal-enrollment-validation', defaults={
        'expression': ENROLLMENT_POLICY, 'execution_logging': False})
    stage.validation_policies.set([policy])
    write, _ = UserWriteStage.objects.update_or_create(name='portal-enrollment-write', defaults={
        'user_creation_mode': 'always_create', 'user_path_template': 'users/portal', 'user_type': 'internal'})
    login, _ = UserLoginStage.objects.get_or_create(name='portal-enrollment-login')
    redirect, _ = RedirectStage.objects.update_or_create(name='portal-enrollment-return', defaults={
        'mode': 'static', 'target_static': config['clients']['portal']['origin']+'/account', 'keep_context': False})
    for order, item in ((10, stage), (20, write), (100, login), (110, redirect)):
        FlowStageBinding.objects.update_or_create(target=flow, order=order, defaults={'stage': item})
    IdentificationStage.objects.filter(name='default-authentication-identification').update(enrollment_flow=flow)
    Brand.objects.filter(default=True).update(branding_title='J4RV1S')
    Tenant.objects.all().update(default_user_change_username=False)
    Flow.objects.filter(slug='default-authentication-flow').update(title='登录', name='团队账号登录')

    recovery, _ = Flow.objects.update_or_create(slug='portal-recovery', defaults={
        'name': '重设团队密码', 'title': '设置新密码', 'designation': 'recovery'})
    stage, _ = PromptStage.objects.get_or_create(name='portal-recovery-password')
    stage.fields.set([p for p in prompts if p.field_key in ('password', 'password_repeat')])
    validate, _ = ExpressionPolicy.objects.update_or_create(name='portal-recovery-password', defaults={
        'expression': RECOVERY_PASSWORD_POLICY, 'execution_logging': False})
    stage.validation_policies.set([validate])
    write, _ = UserWriteStage.objects.update_or_create(name='portal-recovery-write', defaults={
        'user_creation_mode': 'never_create'})
    for order, item in ((10, stage), (20, write), (100, login), (110, redirect)):
        FlowStageBinding.objects.update_or_create(target=recovery, order=order, defaults={'stage': item})
    run_path('/tmp/portal-recovery-migration.py')['migrate']()
    Brand.objects.filter(default=True).update(flow_recovery=recovery)

    mapping, _ = ScopeMapping.objects.update_or_create(name='portal-identity', defaults={
        'scope_name': 'portal', 'description': '团队身份',
        'expression': 'return {"team_id": request.user.attributes.get("portal", {}).get("id"), "portal_pk": request.user.pk}'})
    standard = list(ScopeMapping.objects.filter(scope_name__in=['openid', 'profile']))
    signing_key = CertificateKeyPair.objects.filter(name='authentik Self-signed Certificate').first()
    if not signing_key:
        raise ValueError('Wait for the default signing certificate blueprint.')
    for app_id, client in config['clients'].items():
        provider, _ = OAuth2Provider.objects.update_or_create(name='portal-'+app_id, defaults={
            'client_type': 'confidential', 'client_id': client['id'], 'client_secret': client['secret'],
            'authorization_flow': Flow.objects.get(slug='default-provider-authorization-implicit-consent'),
            'invalidation_flow': Flow.objects.get(slug='default-provider-invalidation-flow'),
            'authentication_flow': Flow.objects.get(slug='default-authentication-flow'),
            'grant_types': ['authorization_code', 'refresh_token'], 'signing_key': signing_key,
            'access_token_validity': 'minutes=5', 'refresh_token_validity': 'days=1',
            '_redirect_uris': [{'matching_mode': 'strict', 'url': client['origin']+'/auth/callback', 'redirect_uri_type': 'authorization'},
                               {'matching_mode': 'strict', 'url': client['origin']+'/', 'redirect_uri_type': 'logout'}]})
        provider.property_mappings.set([*standard, mapping])
        application, _ = Application.objects.update_or_create(slug=app_id, defaults={
            'name': client['name'], 'provider': provider, 'meta_launch_url': client['origin'], 'policy_engine_mode': 'all'})
        policy, _ = ExpressionPolicy.objects.update_or_create(name='portal-access-'+app_id, defaults={
            'expression': ACCESS_POLICY.replace('APP_ID_LITERAL', repr(app_id)), 'execution_logging': False})
        PolicyBinding.objects.update_or_create(target=application, order=0, defaults={'policy': policy, 'failure_result': False})

    service, _ = User.objects.get_or_create(username='portal-service', defaults={
        'name': 'Portal directory service', 'type': 'service_account', 'path': 'users/service-accounts'})
    role, _ = Role.objects.get_or_create(name='portal-directory')
    # Native recovery POST also checks the model's add_user permission before
    # reset_user_password. This credential stays server-side, never in clients.
    for permission in ('view_user', 'change_user', 'add_user', 'delete_user', 'view_group', 'change_group',
                       'view_authenticatedsession', 'delete_authenticatedsession', 'reset_user_password'):
        assign_perm('authentik_core.'+permission, role)
    service.roles.add(role)
    Token.objects.update_or_create(identifier='portal-directory', defaults={
        'user': service, 'intent': TokenIntents.INTENT_API, 'key': config['directory_token'], 'expiring': False})
    configure_ldap(config)
    # This deployment uses the native bootstrap token and imported owner instead
    # of the interactive first-run wizard. Complete the same native setup state.
    Setup.set(True)
    BlueprintInstance.objects.filter(
        metadata__labels__contains={'blueprints.goauthentik.io/system-oobe': 'true'}
    ).update(enabled=False)
    Flow.objects.filter(slug='initial-setup').update(
        authentication=FlowAuthenticationRequirement.REQUIRE_SUPERUSER)
    print('Portal flows, providers, and scoped directory service configured.')


configure(json.loads(Path(os.environ['PORTAL_BOOTSTRAP_CONFIG']).read_text()))
