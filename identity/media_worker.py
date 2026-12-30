"""Synchronize only portal-owned Jellyfin accounts. Never claim accounts by name."""
from collections import Counter, defaultdict
import json
import logging
import os
from pathlib import Path
import re
import secrets
import time
import requests


# Disabling a Jellyfin viewer signs out every device. Ride out overnight
# connectivity loss without extending the portal's short lease for new logins.
OFFLINE_GRACE = 24 * 60 * 60
LDAP_PLUGIN = '958aad66-3784-4d2a-b89a-a7b6fab6e25c'
LDAP = 'Jellyfin.Plugin.LDAP_Auth.LdapAuthenticationProviderPlugin'
VIEWER = {
    'AuthenticationProviderId': LDAP, 'PasswordResetProviderId': LDAP,
    'IsAdministrator': False, 'IsHidden': True, 'MaxActiveSessions': 0,
    'EnableAllFolders': False, 'EnableMediaPlayback': True, 'EnableRemoteAccess': True,
    'EnableContentDeletion': False, 'EnableContentDeletionFromFolders': [],
    'EnableContentDownloading': False, 'EnableMediaConversion': False,
    'EnableAudioPlaybackTranscoding': False, 'EnableVideoPlaybackTranscoding': False,
    'EnableSyncTranscoding': False, 'EnablePlaybackRemuxing': False, 'ForceRemoteSourceTranscoding': False,
    'EnableRemoteControlOfOtherUsers': False, 'EnableSharedDeviceControl': False, 'EnablePublicSharing': False,
    'EnableCollectionManagement': False, 'EnableSubtitleManagement': False, 'EnableLyricManagement': False,
    'EnableLiveTvManagement': False, 'EnableLiveTvAccess': False,
}


class MediaWorker:
    def __init__(self, config):
        folders = config.get('enabled_folders')
        if (not isinstance(folders, list) or not folders or
                any(not isinstance(f, str) or not re.fullmatch('[0-9a-f]{32}', f) or f == '0' * 32 for f in folders)
                or len(set(folders)) != len(folders)):
            raise ValueError('Configure enabled_folders with explicit Jellyfin library IDs')
        self.viewer = {**VIEWER, 'EnabledFolders': list(folders)}
        self.config = config
        self.path = Path(config['state'])
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {'service': 'jellyfin', 'users': {}}
        if self.state.get('service') != 'jellyfin':
            raise ValueError('Use a separate Jellyfin state file')
        self.http = requests.Session()
        self.http.trust_env = False
        self.clock = time.time(), time.monotonic()

    def save(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.new')
        with open(temporary, 'w', opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            json.dump(self.state, stream)
        temporary.replace(self.path)

    def call(self, service, method, path, data=None):
        if service == 'jellyfin':
            base = 'http://127.0.0.1:8097'
            headers = {'Authorization': 'MediaBrowser Token="'+self.config['jellyfin_key']+'"'}
        else:
            base = self.config['portal_url'].rstrip('/')+'/internal/media'
            headers = {'Authorization': 'Bearer '+self.config['agent_token']}
        response = self.http.request(method, base+path, headers=headers, json=data,
                                     timeout=(3, 12), allow_redirects=False)
        response.raise_for_status()
        update = service == 'jellyfin' and method == 'POST' and path != '/Users/New'
        if response.status_code != (204 if update else 200):
            raise requests.RequestException('Unexpected synchronization response')
        return None if update else response.json()

    def preflight(self):
        settings = self.call('jellyfin', 'GET', '/Plugins/'+LDAP_PLUGIN+'/Configuration')
        expected = self.config['ldap_expected']
        fields = ('LdapServer', 'LdapBaseDn', 'LdapSearchFilter', 'LdapUidAttribute',
                  'LdapUsernameAttribute', 'LdapSearchAttributes')
        if (not all(expected.get(key) for key in fields) or
                any(settings.get(key) != value for key, value in expected.items()) or
                settings.get('CreateUsersFromLdap') is not False or settings.get('AllowPassChange') is not False or
                settings.get('LdapAdminFilter') not in ('', '_disabled_')):
            raise RuntimeError('LDAP settings need operator attention')

    def matches_viewer(self, policy):
        folders = policy.get('EnabledFolders')
        return (all(policy.get(k) == v for k, v in VIEWER.items())
                and isinstance(folders, list)
                and sorted(folders, key=str) == sorted(self.viewer['EnabledFolders']))

    def ordinary(self, user):
        return (user['Id'] not in self.config['excluded_ids'] and
                user['Policy'].get('IsAdministrator') is False and
                user['Policy'].get('AuthenticationProviderId') == LDAP)

    def member_call(self, identity, service, method, path, data=None):
        try:
            return True, self.call(service, method, path, data)
        except (requests.HTTPError, RuntimeError) as error:
            # Only isolate explicit refusals of this member's requests. Transport errors,
            # server failures and throttling still fail the whole round.
            suffix = ''
            if isinstance(error, requests.HTTPError):
                status = error.response.status_code if error.response is not None else 0
                if not 400 <= status < 500 or status in (408, 429):
                    raise
                suffix = f' ({status})'
            logging.warning('Media member %s: %s refused update%s', identity, service, suffix)
            return False, None

    def write(self, identity, service, path, data):
        return self.member_call(identity, service, 'POST', path, data)[0]

    def provision(self, identity, entry, users):
        # /Users/New cannot create disabled users. Give the temporary local
        # account neither a predictable name nor a reusable password.
        alias = 'setup-' + secrets.token_hex(16)
        _, user = self.member_call(identity, 'jellyfin', 'POST', '/Users/New',
                                   {'Name': alias, 'Password': secrets.token_urlsafe(32)})
        uid = (user or {}).get('Id', '')
        if (not isinstance(uid, str) or not re.fullmatch('[0-9a-f]{32}', uid)
                or uid in users or uid in self.config['excluded_ids']
                or any(uid == other.get('external_id') for other in self.state['users'].values())
                or user.get('Name') != alias or user['Policy'].get('IsAdministrator') is not False):
            return None
        entry['external_id'] = uid
        self.save()
        path = '/Users/' + uid

        def verified(name, disabled):
            _, saved = self.member_call(identity, 'jellyfin', 'GET', path)
            if not saved or saved.get('Id') != uid:
                return None
            users[uid] = saved  # Expiry must respect any intervening privilege change.
            if (saved['Name'] == name and
                    saved['Policy'].get('IsDisabled') is disabled and
                    self.matches_viewer(saved['Policy'])):
                return saved
            return None

        policy = {**user['Policy'], **self.viewer, 'IsDisabled': True}
        if not self.write(identity, 'jellyfin', path+'/Policy', policy):
            return None
        user = verified(alias, True)
        # Jellyfin also validates the nested provider IDs on a rename.
        if not user or not self.write(identity, 'jellyfin', '/Users?userId='+uid, {**user, 'Name': entry['username']}):
            return None
        user = verified(entry['username'], True)
        if not user:
            return None
        # A timeout can occur after activation. Expiry must see that possibility.
        user['Policy']['IsDisabled'] = False
        if self.write(identity, 'jellyfin', path+'/Policy', user['Policy']):
            return verified(entry['username'], False)
        return None

    def disable(self, identity, entry, users):
        if entry.get('allowed_at', True) is not None:
            entry['allowed_at'] = None
            try:
                self.save()
            except OSError:
                logging.warning('Could not persist revocation for media member %s', identity)
        user = users.get(entry.get('external_id'))
        if not user:
            return True
        # Never modify an account that became an administrator outside this worker.
        if not self.ordinary(user):
            logging.warning('Skipping media member %s: no longer a managed viewer', identity)
            return False
        return user['Policy'].get('IsDisabled') or self.write(
            identity, 'jellyfin', '/Users/'+user['Id']+'/Policy', {**user['Policy'], 'IsDisabled': True})

    def sync_viewers(self, snapshot, users, now):
        # Separate hosts can differ slightly even with NTP. Bound skew without
        # accepting old snapshots or extending the local revocation lease.
        if not -5 <= now-snapshot['generated_at'] <= 30 or not 0 < snapshot['lease_seconds'] <= 90:
            raise RuntimeError('Media entitlement snapshot is stale')
        desired = {u['id']: u for u in snapshot['users']}
        by_name = defaultdict(list)
        for user in users.values():
            by_name[user['Name'].casefold()].append(user)
        reservations = defaultdict(set)
        for records in (self.state['users'], desired):
            for identity, member in records.items():
                reservations[member['username'].casefold()].add(identity)

        reports = []
        for identity, entry in self.state['users'].items():
            if identity not in desired:
                self.disable(identity, entry, users)
        for identity, wanted in desired.items():
            entry = self.state['users'].get(identity)
            name = wanted['username'].casefold()
            matches = by_name[name]
            bound = entry and entry.get('external_id')
            user = users.get(bound) if bound else next(iter(matches), None)
            problem = None
            if len(reservations[name]) > 1 or len(matches) > 1:
                problem = 'ambiguous username'
            elif wanted.get('external_id') and wanted['external_id'] != bound:
                problem = 'mapping missing or inconsistent'
            elif entry and (entry.get('pending') or not bound):
                problem = 'incomplete creation needs manual review'
            elif not entry and user:
                problem = 'username already in use'
            elif entry and wanted['username'] != entry['username']:
                problem = 'directory username changed'
            elif bound and not user:
                problem = 'managed account disappeared'
            elif user and user['Name'].casefold() != name:
                problem = 'media username changed'
            elif user and not self.ordinary(user):
                problem = 'authentication or privileges changed'
            if problem:
                logging.warning('Skipping media member %s: %s', identity, problem)
                # Only disable the original ordinary ID, never a name match.
                if bound:
                    self.disable(identity, entry, users)
                continue

            if entry is None:
                if not wanted['allowed']:
                    continue
                # Persist before POST so a lost reply cannot create a second account.
                entry = {'username': wanted['username'], 'pending': True}
                self.state['users'][identity] = entry
                self.save()
                user = self.provision(identity, entry, users)
                if not user:
                    logging.warning('Media member %s: incomplete creation needs manual review', identity)
                    self.disable(identity, entry, users)
                    continue
                # The binding is verified even if the separate lease report fails.
                del entry['pending']
                self.save()
            ready = True
            if not wanted['allowed']:
                ready = self.disable(identity, entry, users)
            elif user and (user['Policy'].get('IsDisabled') is not False or not self.matches_viewer(user['Policy'])):
                target = {**user['Policy'], **self.viewer, 'IsDisabled': False}
                ready = self.write(identity, 'jellyfin', '/Users/'+user['Id']+'/Policy', target)
                if ready:
                    user['Policy'] = target  # Expiry below must see a just-enabled account.
            if ready:
                if wanted['allowed']:
                    entry['allowed_at'] = now
                reports.append((identity, wanted, entry))
            elif wanted['allowed'] and entry.get('lease_until', 0) <= now:
                self.disable(identity, entry, users)
        return reports

    def reconcile(self, snapshot, users, now):
        # Apply the whole list before a failed report can interrupt revocations.
        try:
            reports = self.sync_viewers(snapshot, users, now)
        except Exception:
            self.expire(users, now)
            raise
        self.clock = now, time.monotonic()
        self.save()
        for identity, wanted, entry in reports:
            if self.write(identity, 'portal', '/applied', {
                    'user_id': identity, 'revision': wanted['revision'],
                    'state': 'applied', 'external_id': entry.get('external_id')}):
                entry.update(lease_until=now+snapshot['lease_seconds'], epoch=wanted['epoch'],
                             revision=wanted['revision'], reported_id=entry.get('external_id'))
                self.save()
            elif wanted['allowed'] and not entry.get('reported_id'):
                self.disable(identity, entry, users)

    def expire(self, users, now, offline=False):
        # A backward clock must not turn an old observation into a new grant.
        wall, start = self.clock
        elapsed = time.monotonic() - start
        names = Counter(user['Name'].casefold() for user in users.values())
        for identity, entry in self.state['users'].items():
            user = users.get(entry.get('external_id'))
            try:
                if offline:
                    # Previous versions persisted the end of the 90-second lease.
                    stamp = entry.get('allowed_at', entry.get('lease_until', 0) - 90)
                    if (stamp is not None and 0 <= now - stamp < OFFLINE_GRACE
                            and wall - stamp + elapsed < OFFLINE_GRACE
                            and user and not entry.get('pending') and entry.get('reported_id') == user['Id']
                            and names[user['Name'].casefold()] == 1
                            and user['Name'].casefold() == entry['username'].casefold()
                            and self.matches_viewer(user['Policy'])):
                        continue
                elif entry.get('lease_until', 0) > now:
                    continue
                self.disable(identity, entry, users)
            except Exception as error:
                logging.warning('Cannot expire media member %s: %s', identity, type(error).__name__)

    def tick(self):
        users = {u['Id']: u for u in self.call('jellyfin', 'GET', '/Users')}
        try:
            self.preflight()
        except Exception:
            self.expire(users, time.time())
            raise
        try:
            snapshot = self.call('portal', 'GET', '/desired')
        except Exception:
            self.expire(users, time.time(), offline=True)
            raise
        try:
            self.reconcile(snapshot, users, time.time())
        except requests.RequestException:
            self.expire(users, time.time(), offline=True)
            raise


def main():
    worker = MediaWorker(json.loads(Path(os.environ['MEDIA_CONFIG']).read_text()))
    if worker.config.get('media_origin'):
        try:
            from . import media_sso
            media_sso.start(worker)
        except (Exception, SystemExit) as error:
            # The loopback server can exit on bind failure. Keep renewing and revoking accounts.
            logging.error('Browser sign-in unavailable: %s', type(error).__name__)
    while True:
        try:
            worker.tick()
        except Exception as error:
            # API exceptions can include query strings. Do not log response contents.
            print('Media synchronization needs attention: '+type(error).__name__, flush=True)
        time.sleep(15)


if __name__ == '__main__':
    main()
