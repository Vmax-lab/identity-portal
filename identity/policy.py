"""Service access and role checks. Menu visibility is handled separately."""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import time

MEDIA_LEASE_SECONDS = 90


def media_lease(attrs, applied):
    """The policy can be imported on its own by a separate directory process."""
    folder = Path(os.environ.get('MEDIA_LEASE_DIR', '/run/portal-media-leases'))
    if not folder.is_absolute():
        raise ValueError('Media lease directory must be absolute')
    key = hashlib.blake2s(attrs['id'].encode()).hexdigest()
    # One file per stable ID. A previous provisioning result must never renew
    # a different grant, external mapping, or later state transition.
    binding = [key, applied['revision'], applied.get('external_id'), applied.get('updated_at')]
    marker = hashlib.blake2s(json.dumps(binding, separators=(',', ':')).encode()).hexdigest()
    return folder / key, marker


def media_deadline(attrs, applied, now):
    try:
        path, marker = media_lease(attrs, applied)
        with path.open('rb') as f:
            raw = f.read(513)
        if len(raw) > 512:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('binding') != marker:
            return None
        stamp = data.get('confirmed_at')
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
            return None
        # All readers and the writer share a host clock.
        if 0 <= now - stamp < MEDIA_LEASE_SECONDS:
            return stamp + MEDIA_LEASE_SECONDS
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass
    return None

# Used only for historical events and the original one-off migration.
OPT_IN = {'media', 'network'}
SITE_NAMES = {'amax': 'STARGATE', 'mission': 'Mission', 'media': 'Emby', 'network': 'Tail'}


def site_name(application, fallback=None):
    """Canonical display name for fixed first-party sites; custom catalog entries keep their own name."""
    if isinstance(application, dict):
        app_id = application.get('id')
        fallback = application.get('name', app_id) if fallback is None else fallback
    else:
        app_id = application
    return SITE_NAMES.get(app_id, fallback if fallback is not None else app_id)


def real_name(user):
    """届、导师、姓名 all filled in; services show only 姓名, administrators also see 届 and 导师."""
    value = user.get("attributes", {}).get("portal", {}).get("realname") or {}
    return value if all(value.get(k) for k in ("cohort", "advisor", "name")) else None


def desired_decision(user, application, now=None):
    attrs = user.get("attributes", {}).get("portal", {})
    if not user.get("is_active") or not attrs.get("id"):
        return {"allowed": False, "state": "disabled", "label": "账号已停用"}
    if not application or not application.get("enabled", True):
        return {"allowed": False, "state": "maintenance", "label": "暂时停用"}
    if application['id'] == 'media' and attrs.get('legacy_media'):
        return {"allowed": False, "state": "legacy", "label": "独立管理员账号"}
    if application['id'] == 'media' and not can_manage(user):
        return {"allowed": False, "state": "not_granted", "label": "仅所有者和站务管理员可用"}
    if application['id'] not in SITE_NAMES and attrs.get('grants', {}).get(application['id'], {}).get('state') == 'deny':
        return {"allowed": False, "state": "denied", "label": "管理员已拒绝访问"}
    if not real_name(user):
        return {"allowed": False, "state": "needs_profile", "label": "需先实名"}
    if application.get('access_type') == 'devices':
        return {"allowed": True, "state": "devices", "label": "设备管理"}
    if not application.get("integrated", False):
        return {"allowed": False, "state": "planned", "label": "尚未接入"}
    return {"allowed": True, "state": "default", "label": "默认可用", "expires_at": None}


def provisioning_revision(user, application):
    attrs = user['attributes']['portal']
    revision = str(application.get('revision', 'initial'))
    if application['id'] == 'media':
        # A late report for an earlier appointment must never renew the current lease.
        state = 'on' if desired_decision(user, application)['allowed'] else 'off'
        return f"{revision}:role:{state}:{attrs.get('media_role_revision', 'initial')}"
    grant = {} if application['id'] in SITE_NAMES else attrs.get('grants', {}).get(application['id']) or {}
    return revision + ':' + str(grant.get('revision', 'default'))


def decision(user, application, now=None):
    now = time.time() if now is None else now
    access = desired_decision(user, application, now)
    if access['allowed'] and application.get('requires_provisioning'):
        applied = user['attributes']['portal'].get('provisioning', {}).get(application['id'], {})
        if applied.get('revision') != provisioning_revision(user, application) or applied.get('state') != 'applied':
            return {'allowed': False, 'state': 'provisioning', 'label': '正在开通'}
        if application['id'] == 'media':
            until = media_deadline(user['attributes']['portal'], applied, now)
            if until is None:
                return {'allowed': False, 'state': 'unavailable', 'label': '媒体权限暂时无法确认'}
            access['expires_at'] = until
        elif applied.get('valid_until', 0) <= now:
            return {'allowed': False, 'state': 'unavailable', 'label': '媒体权限暂时无法确认'}
    return access


def _active_role(user, key):
    attrs = (user or {}).get('attributes', {}).get('portal', {})
    active = attrs.get(key) == 'admin' if key == 'amax_role' else attrs.get(key) is True
    return bool(user and user.get('is_active') and attrs.get('id') and active)


def is_owner(user):
    return _active_role(user, 'owner')


def can_manage(user, *, owner_only=False):
    return is_owner(user) or (not owner_only and _active_role(user, 'portal_admin'))


def can_manage_network(user, *, owner_only=False):
    return is_owner(user) or (not owner_only and (
        _active_role(user, 'network_admin') or _active_role(user, 'amax_role')))


def privileged(user):
    # Protect disabled administrators too, including when delegations are suspended.
    attrs = user.get('attributes', {}).get('portal', {})
    return (attrs.get('amax_role') == 'admin'
            or any(attrs.get(key) is True for key in ('owner', 'portal_admin', 'network_admin')))


def role_label(user, *, owner_only=False):
    labels = []
    compute = user['attributes']['portal'].get('amax_role') == 'admin'
    if is_owner(user):
        labels.append('所有者')
    else:
        if can_manage(user, owner_only=owner_only):
            labels.append('站务管理员')
        if can_manage_network(user, owner_only=owner_only):
            labels.append('网络管理员（随 STARGATE 管理员）' if compute else '网络管理员')
            compute = False
    if compute:
        labels.append('STARGATE 管理员')
    return ' · '.join(labels) or '成员'


def utc_now():
    return datetime.now(timezone.utc).isoformat()
