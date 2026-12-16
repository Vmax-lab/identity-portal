"""Local Emby entitlement worker. Native LDAP creates ordinary users on first login.

Existing users are never claimed by name. A newly created LDAP user can only be
claimed after this worker reserved its previously unused username. Legacy
administrators are excluded, and watching history is never deleted.
"""
import json
import logging
import os
from pathlib import Path
import time
import requests


class MediaWorker:
    def __init__(self, config):
        self.config = config
        self.path = Path(config['state'])
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {'users': {}}
        self.http = requests.Session()
        self.http.trust_env = False

    def save(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.new')
        with open(temporary, 'w', opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            json.dump(self.state, stream)
        temporary.replace(self.path)

    def call(self, service, method, path, data=None):
        if service == 'emby':
            base = self.config['emby_url'].rstrip('/')
            headers = {'X-Emby-Token': self.config['emby_key']}
        else:
            base = self.config['portal_url'].rstrip('/')+'/internal/media'
            headers = {'Authorization': 'Bearer '+self.config['agent_token']}
        response = self.http.request(method, base+path, headers=headers, json=data,
                                     timeout=(3, 12), allow_redirects=False)
        response.raise_for_status()
        return response.json() if response.content else None

    def preflight(self):
        settings = self.call('emby', 'GET', '/Plugins/'+self.config['ldap_plugin_id']+'/Configuration')
        for key, value in self.config['ldap_expected'].items():
            if settings.get(key) != value:
                raise RuntimeError('LDAP settings need operator attention')
        policy = settings.get('NewUserPolicy', {})
        for key, value in self.config['viewer_policy'].items():
            if policy.get(key) != value:
                raise RuntimeError('New media user policy needs operator attention')
        if policy.get('IsAdministrator') or policy.get('IsDisabled'):
            raise RuntimeError('New LDAP users must be enabled ordinary viewers')

    def ordinary(self, user):
        return (user['Id'] not in self.config['excluded_ids'] and
                not user['Policy'].get('IsAdministrator') and
                user['Policy'].get('AuthenticationProviderId') == self.config['ldap_provider_id'])

    def disable(self, entry, users):
        user = users.get(entry.get('external_id'))
        if not user:
            return
        # Never modify an account that became an administrator outside this worker.
        if not self.ordinary(user):
            raise RuntimeError('Managed media account changed authentication or privileges')
        if not user['Policy'].get('IsDisabled'):
            self.call('emby', 'POST', '/Users/'+user['Id']+'/Policy', {**user['Policy'], 'IsDisabled': True})

    def reconcile(self, snapshot, users, now):
        # Separate hosts can differ slightly even with NTP. Bound skew without
        # accepting old snapshots or extending the local revocation lease.
        if not -5 <= now-snapshot['generated_at'] <= 30 or not 0 < snapshot['lease_seconds'] <= 90:
            raise RuntimeError('Media entitlement snapshot is stale')
        desired = {u['id']: u for u in snapshot['users']}
        by_name = {u['Name'].casefold(): u for u in users.values()}
        for identity, entry in self.state['users'].items():
            if identity not in desired:
                self.disable(entry, users)
        for identity, wanted in desired.items():
            entry = self.state['users'].get(identity)
            if entry is None:
                if wanted.get('external_id') or wanted['username'].casefold() in by_name:
                    # Requires explicit recovery of the worker's private state; no name merge.
                    logging.warning('Skipping media member %s: account collision or missing mapping backup', identity)
                    continue
                if not wanted['allowed']:
                    continue
                entry = {'username': wanted['username'], 'reserved_at': now}
                self.state['users'][identity] = entry
                self.save()
            if wanted['username'] != entry['username']:
                raise RuntimeError('Managed username changed; resolve mapping explicitly')
            user = users.get(entry.get('external_id'))
            if not user and not entry.get('external_id'):
                candidate = by_name.get(entry['username'].casefold())
                if candidate:
                    if not self.ordinary(candidate):
                        raise RuntimeError('Reserved username belongs to a different account')
                    entry['external_id'] = candidate['Id']
                    self.save()
                    user = candidate
            if entry.get('external_id') and not user:
                raise RuntimeError('Managed media account disappeared')
            if user and not self.ordinary(user):
                raise RuntimeError('Managed media account changed privileges')
            if not wanted['allowed']:
                self.disable(entry, users)
            elif user:
                target = {**user['Policy'], **self.config['viewer_policy'], 'IsDisabled': False}
                if target != user['Policy']:
                    self.call('emby', 'POST', '/Users/'+user['Id']+'/Policy', target)
            entry.update(lease_until=now+snapshot['lease_seconds'], epoch=wanted['epoch'])
            self.save()
            self.call('portal', 'POST', '/applied', {'user_id': identity, 'revision': wanted['revision'],
                'state': 'applied', 'external_id': entry.get('external_id')})
            entry.update(revision=wanted['revision'], reported_id=entry.get('external_id'))
            self.save()

    def tick(self):
        users = {u['Id']: u for u in self.call('emby', 'GET', '/Users')}
        try:
            self.preflight()
            self.reconcile(self.call('portal', 'GET', '/desired'), users, time.time())
        except Exception:
            # On directory outage, expire only owned ordinary accounts. Legacy users
            # and manually managed accounts are never included.
            for entry in self.state['users'].values():
                if entry.get('lease_until', 0) <= time.time():
                    self.disable(entry, users)
            raise


def main():
    worker = MediaWorker(json.loads(Path(os.environ['MEDIA_CONFIG']).read_text()))
    while True:
        try:
            worker.tick()
        except Exception as error:
            # API exceptions can include query strings. Do not log response contents.
            print('Media synchronization needs attention: '+type(error).__name__, flush=True)
        time.sleep(15)


if __name__ == '__main__':
    main()
