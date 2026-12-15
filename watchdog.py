import argparse
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


CLIENT = build_opener(NoRedirect())
CADDY = ['caddy', 'run', '--config', '/etc/smol-desktop/Caddyfile', '--adapter', 'caddyfile']


def api(path, payload=None):
    headers = {'Authorization': 'Bearer ' + os.environ['SMOL_CLOUD_TOKEN']}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers['Content-Type'] = 'application/json'
    request = Request('https://api.smolmachines.com/v1' + path, data=data, headers=headers)
    try:
        with CLIENT.open(request, timeout=90) as response:
            return json.load(response)
    except HTTPError as error:
        raise SystemExit(f'Smol Cloud API returned HTTP {error.code}') from None


def machine_for(host):
    result = api('/custom-domains')
    rows = result if isinstance(result, list) else result.get('domains', result.get('items', []))
    matched = [row.get('targetId', '') for row in rows if row.get('domain') == host
               and row.get('targetKind') == 'machine' and row.get('status') == 'verified']
    if len(matched) != 1 or not re.fullmatch(r'mach-[a-f0-9]+', matched[0]):
        raise SystemExit('No verified Smol Cloud machine matches the configured domain.')
    return '/machines/' + matched[0]


def healthy(origin):
    request = Request(origin + '/', headers={'Cache-Control': 'no-cache'})
    try:
        with CLIENT.open(request, timeout=12) as response:
            return response.status == 200 and b'<video' in response.read(65536)
    except (URLError, TimeoutError):
        return False


def run(recover):
    site = urlsplit(os.environ['SMOL_SITE_URL'])
    if site.scheme != 'https' or not site.hostname or site.netloc != site.hostname or site.path not in ('', '/') or site.query or site.fragment:
        raise SystemExit('SMOL_SITE_URL must be the bare HTTPS origin of the site.')
    origin = f'https://{site.hostname}'
    machine = machine_for(site.hostname)
    state = api(machine).get('state')
    print(f'Machine: {state}', flush=True)
    if state == 'stopped':
        if not recover:
            print('Would start the machine; check-only mode.')
            return
        result = api(machine + '/exec?output=text', {'command': ['true']})
        if result.get('exitCode') != 0:
            raise SystemExit('Could not start the existing machine.')
    elif state != 'started':
        print('Skipped: machine is in another lifecycle state.')
        return
    if healthy(origin):
        print('Site is healthy; no changes.')
        return
    if not recover:
        raise SystemExit('Site is unavailable; check-only mode made no changes.')
    result = api(machine + '/exec?output=text', {'command': ['/bin/sh', '-c', 'pgrep -x caddy || true']})
    if result.get('exitCode') != 0 or result.get('stdout', '').strip():
        raise SystemExit('Could not confirm a missing web server; no blind restart.')
    api(machine + '/jobs', {'command': CADDY})
    for delay in (1, 3, 6, 10):
        time.sleep(delay)
        if healthy(origin):
            print('Site recovered and verified.')
            return
    raise SystemExit('Web server was started but the public site is still unavailable.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--recover', action='store_true')
    run(parser.parse_args().recover)
