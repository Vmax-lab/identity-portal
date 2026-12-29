"""Local Emby entitlement worker. Native LDAP creates ordinary users on first login.

Existing users are never claimed by name. A newly created LDAP user can only be
claimed after this worker reserved its previously unused username. Legacy
administrators are excluded, and watching history is never deleted.
"""
from collections import defaultdict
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

    def write(self, identity, service, path, data):
        try:
            self.call(service, 'POST', path, data)
            return True
        except (requests.HTTPError, RuntimeError) as error:
            # Only isolate a refusal of this member's write. Transport errors,
            # server failures and throttling still fail the whole round.
            if isinstance(error, requests.HTTPError):
                status = error.response.status_code if error.response is not None else 0
                if not 400 <= status < 500 or status in (408, 429):
                    raise
            logging.warning('Media member %s: %s refused update', identity, service)
            return False

    def disable(self, identity, entry, users):
        user = users.get(entry.get('external_id'))
        if not user:
            return True
        # Never modify an account that became an administrator outside this worker.
        if not self.ordinary(user):
            logging.warning('Skipping media member %s: no longer a managed viewer', identity)
            return False
        return user['Policy'].get('IsDisabled') or self.write(
            identity, 'emby', '/Users/'+user['Id']+'/Policy', {**user['Policy'], 'IsDisabled': True})

    def reconcile(self, snapshot, users, now):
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
                # Never renew a suspect mapping. Revocation/expiry can still
                # disable the original ordinary ID, never a name match.
                if bound and user and self.ordinary(user) and (
                        not wanted['allowed'] or entry.get('lease_until', 0) <= now):
                    self.disable(identity, entry, users)
                continue

            if entry is None:
                if not wanted['allowed']:
                    continue
                entry = {'username': wanted['username'], 'reserved_at': now}
                self.state['users'][identity] = entry
                self.save()
            elif user and not bound:
                entry['external_id'] = user['Id']
                self.save()
            ready = True
            if not wanted['allowed']:
                ready = self.disable(identity, entry, users)
            elif user:
                target = {**user['Policy'], **self.config['viewer_policy'], 'IsDisabled': False}
                if target != user['Policy']:
                    ready = self.write(identity, 'emby', '/Users/'+user['Id']+'/Policy', target)
                    if ready:
                        user['Policy'] = target  # Expiry below must see a just-enabled account.
            if ready and self.write(identity, 'portal', '/applied', {
                    'user_id': identity, 'revision': wanted['revision'],
                    'state': 'applied', 'external_id': entry.get('external_id')}):
                entry.update(lease_until=now+snapshot['lease_seconds'], epoch=wanted['epoch'],
                             revision=wanted['revision'], reported_id=entry.get('external_id'))
                self.save()
            elif wanted['allowed'] and entry.get('lease_until', 0) <= now:
                self.disable(identity, entry, users)

    def tick(self):
        users = {u['Id']: u for u in self.call('emby', 'GET', '/Users')}
        try:
            self.preflight()
            self.reconcile(self.call('portal', 'GET', '/desired'), users, time.time())
        except Exception:
            # On directory outage, expire only owned ordinary accounts. Legacy users
            # and manually managed accounts are never included.
            for identity, entry in self.state['users'].items():
                if entry.get('lease_until', 0) <= time.time():
                    try:
                        self.disable(identity, entry, users)
                    except Exception as error:
                        logging.warning('Cannot expire media member %s: %s', identity, type(error).__name__)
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
