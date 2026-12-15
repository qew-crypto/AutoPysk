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


class SmolApiError(SystemExit):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def api(path, payload=None):
    headers = {'Authorization': 'Bearer ' + os.environ['SMOL_CLOUD_TOKEN']}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers['Content-Type'] = 'application/json'
    request = Request('https://api.smolmachines.com/v1' + path, data=data, headers=headers)
    try:
        with CLIENT.open(request, timeout=90) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except HTTPError as error:
        try:
            problem = json.loads(error.read(8192))
        except ValueError:
            problem = {}
        if not isinstance(problem, dict):
            problem = {}
        code = problem.get('code', '')
        safe_code = f' ({code})' if isinstance(code, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', code) else ''
        detail = problem.get('detail') or problem.get('message') or ''
        safe_detail = ''
        if path.endswith('/start') and isinstance(detail, str):
            detail = detail.replace(os.environ['SMOL_CLOUD_TOKEN'], '[secret]')
            detail = re.sub(r'(?i)\b(?:mach|node|job|run|ckpt)-[a-z0-9-]+\b|\b[0-9a-f]{20,}\b', '[id]', detail)
            detail = ' '.join(detail.split())[:240]
            if detail:
                safe_detail = f': {detail}'
        raise SmolApiError(error.code, f'Smol Cloud API {request.get_method()} returned HTTP {error.code}{safe_code}{safe_detail}') from None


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
    if state in ('stopped', 'error'):
        if not recover:
            print(f'Would explicitly start the machine from {state}; check-only mode.')
            return
        print(f'Requesting explicit start from {state}.', flush=True)
        try:
            api(machine + '/start', {})
        except SmolApiError as error:
            if error.status != 409:
                raise
            current = api(machine)
            state = current.get('state')
            if state not in ('started', 'starting', 'provisioning'):
                recovery = 'yes' if current.get('recovery') else 'no'
                raise SystemExit(f'{error}. State after conflict: {state}; recovery point: {recovery}.') from None
            print(f'Start conflicted, but machine state is now {state}; no second start.', flush=True)
        else:
            state = api(machine).get('state')
        if state in ('starting', 'created', 'provisioning'):
            print(f'Start accepted; wait for startup ({state}).')
            return
        if state != 'started':
            raise SystemExit(f'Explicit start did not bring the machine up (state: {state}).')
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
