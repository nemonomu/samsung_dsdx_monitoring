"""DX-only Compute Engine connections. Google Cloud CLI owns the login."""
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock, Thread

from cloud_inventory import STATES, ZONES

BASE = Path.home() / 'AppData' / 'Local' / 'DXInfra'
CLI = BASE / 'google-cloud-sdk' / 'bin' / 'gcloud.cmd'
ERRORS = {
    'LOGIN_REQUIRED': 'Google 로그인이 필요합니다.',
    'SETUP': '이 PC의 DX 전용 Google Cloud CLI와 프로젝트 설정을 확인해 주세요.',
    'DENIED': 'GCP 권한이 부족합니다. 해당 프로젝트의 Compute Engine 권한을 확인해 주세요.',
    'MISSING': '등록된 GCP 서버를 찾지 못했습니다. 이름과 영역을 확인해 주세요.',
    'FAILED': 'GCP 요청 결과를 확인할 수 없습니다. 다시 연결해 현재 상태를 확인해 주세요.',
    'INVALID': 'GCP 서버 정보 또는 상태가 바뀌었습니다. 다시 연결해 주세요.',
}
ERROR_STATES = {'LOGIN_REQUIRED': 'login_required', 'DENIED': 'denied', 'MISSING': 'not_found'}


class CloudError(Exception):
    pass


def failure(code):
    return {'ok': False, 'code': code, 'message': ERRORS[code]}


def project():
    try:
        value = (BASE / 'gcp-project.txt').read_text(encoding='utf-8').strip()
    except (OSError, ValueError):
        raise CloudError('SETUP') from None
    if not re.fullmatch(r'[a-z][a-z0-9-]{4,28}[a-z0-9]', value) or not CLI.is_file():
        raise CloudError('SETUP')
    return value


def cli_options():
    # Ignore other profiles, tokens, project overrides and custom API endpoints.
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CLOUDSDK_', 'GOOGLE_'))}
    env.update(CLOUDSDK_CONFIG=str(BASE / 'gcloud'), CLOUDSDK_CORE_DISABLE_USAGE_REPORTING='true',
               CLOUDSDK_CORE_DISABLE_FILE_LOGGING='true', CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK='true')
    return dict(env=env, cwd=str(BASE), stdin=subprocess.DEVNULL, shell=False,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


_login = None
_login_lock = Lock()


def login(settings):
    global _login
    args = [str(CLI), 'auth', 'login']
    if settings != {}:
        account = settings.get('account') if isinstance(settings, dict) else None
        # gcloud.cmd receives only a plain email argument, never command options or credentials.
        if (not isinstance(account, str) or set(settings) != {'account'} or len(account) > 254
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,63}', account)):
            return {'ok': False, 'message': 'Google 계정 이메일을 확인해 주세요.'}
        args.append(account)
    if any(row['watching'] for row in session()['servers'].values()):
        return {'ok': False, 'message': '서버 상태가 바뀌는 중입니다. 잠시 후 다시 시도하세요.'}
    with _login_lock:
        if _login is not None and _login.poll() is None:
            return {'ok': False, 'message': '진행 중인 Google 로그인을 먼저 완료해 주세요.'}
        try:
            _login = subprocess.Popen([*args, '--brief', '--quiet'], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, **cli_options())
        except OSError:
            return failure('SETUP')
    logout()  # A new Google account must re-check the VMs before control is available.
    return {'ok': True, 'message': 'Google에 연결하고 있습니다. 인증 창이 열리면 로그인을 완료하세요.'}


def login_progress():
    with _login_lock:
        result = _login.poll() if _login is not None else -1
    return {'progress': 'waiting' if result is None else 'complete' if result == 0 else 'failed'}


def compute(action, key, selected):
    # The browser only selects a registered key. Never pass browser strings to gcloud.
    if key not in ZONES or action not in ('describe', 'start', 'stop'):
        raise CloudError('INVALID')
    name, zone = json.loads(key)[2], ZONES[key]
    args = [str(CLI), 'compute', 'instances', action, name, '--zone='+zone, '--project='+selected, '--quiet']
    if action == 'describe':
        args.append('--format=json(id, name, zone, status, networkInterfaces)')
    else:
        args.extend(['--async', '--format=none'])
    try:
        result = subprocess.run(args, capture_output=True, timeout=45, **cli_options())
        if result.returncode:
            error = result.stderr.lower()
            if any(s in error for s in (b'gcloud auth login', b'active account', b'invalid_grant', b'reauthentication')):
                raise CloudError('LOGIN_REQUIRED')
            if b'permission' in error or b'forbidden' in error:
                raise CloudError('DENIED')
            if b'was not found' in error or b'not_found' in error:
                raise CloudError('MISSING')
            raise CloudError('FAILED')
        if action != 'describe':
            return
        data = json.loads(result.stdout)
        if (data.get('name') != name or data['zone'].rsplit('/', 1)[-1] != zone
                or not str(data.get('id', '')).isdigit()):
            raise CloudError('INVALID')
        return {'id': str(data['id']), 'state': STATES.get(data['status'], 'unknown'),
                'interfaces': data.get('networkInterfaces') or []}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.TimeoutExpired):
        raise CloudError('FAILED') from None


_lock = Lock()
_links = {}
_checked = 0


def session():
    with _lock:
        return {'connected': any(item.get('id') for item in _links.values()), 'checked_at': _checked,
                'servers': {key: {'state': item['state'], 'region': ZONES[key],
                                  'control': item['state'] in ('running', 'stopped'),
                                  'watching': item.get('watching', False)}
                            for key, item in _links.items()}}


def logout():
    global _checked
    with _lock:
        _links.clear()
        _checked = 0
    return {'ok': True, **session()}


def status(keys):
    global _checked
    if (not isinstance(keys, list) or not 0 < len(keys) <= len(ZONES)
            or not all(isinstance(k, str) and k in ZONES for k in keys) or len(set(keys)) != len(keys)):
        return failure('INVALID')
    try:
        selected = project()
    except CloudError as exc:
        logout()
        return failure(str(exc))

    def lookup(key):
        try:
            data = compute('describe', key, selected)
            return {'state': data['state'], 'id': data['id'], 'project': selected}
        except CloudError as exc:
            return {'state': ERROR_STATES.get(str(exc), 'lookup_failed'), 'error': str(exc)}

    with ThreadPoolExecutor(max_workers=3) as pool:
        found = dict(zip(keys, pool.map(lookup, keys)))
    with _lock:
        _links.clear()
        _links.update(found)
        _checked = int(time.time())
    view = session()
    errors = [v['error'] for v in found.values() if 'error' in v]
    result = failure('LOGIN_REQUIRED' if 'LOGIN_REQUIRED' in errors else errors[0]) if errors else {}
    return {**result, **view, 'ok': view['connected']}


def follow(key, target, final):
    global _checked
    deadline = time.monotonic() + 240
    state = 'lookup_failed'
    while time.monotonic() < deadline:
        time.sleep(3)
        with _lock:
            if _links.get(key) is not target:
                return
        try:
            vm = compute('describe', key, target['project'])
        except CloudError as exc:
            state = ERROR_STATES.get(str(exc), 'lookup_failed')
            break
        if vm['id'] != target['id']:
            break
        if vm['state'] == final:
            state = final
            break
    with _lock:
        if _links.get(key) is target:
            target.update(state=state, watching=False)
            _checked = int(time.time())


def control(payload, open_rdp):
    # The HTTP handler serializes user actions. Re-check identity and state before every operation.
    if not isinstance(payload, dict) or payload.get('confirmed') is not True:
        return failure('INVALID')
    key, action = payload.get('key'), payload.get('action')
    if (not isinstance(key, str) or key not in ZONES or payload.get('region') != ZONES[key]
            or action not in ('start', 'stop', 'rdp')):
        return failure('INVALID')
    expected = 'stopped' if action == 'start' else 'running'
    with _lock:
        target = _links.get(key)
        if not target or target['state'] != expected:
            return failure('INVALID')
    try:
        selected = project()
        if selected != target['project']:
            raise CloudError('INVALID')
        vm = compute('describe', key, selected)
        if vm['id'] != target['id'] or vm['state'] != expected:
            raise CloudError('INVALID')
        if action == 'rdp':
            nic = (vm['interfaces'] or [{}])[0]
            external = next((v['natIP'] for v in nic.get('accessConfigs') or [] if v.get('natIP')), None)
            return open_rdp({'PublicIpAddress': external, 'PrivateIpAddress': nic.get('networkIP')},
                            provider='gcp', windows_user=payload.get('windows_user', ''))
        compute(action, key, selected)
    except CloudError as exc:
        with _lock:
            target.update(state=ERROR_STATES.get(str(exc), 'lookup_failed'))
        return failure(str(exc))
    state, final = ('pending', 'running') if action == 'start' else ('stopping', 'stopped')
    with _lock:
        target.update(state=state, watching=True)
    Thread(target=follow, args=(key, target, final), daemon=True).start()
    return {'ok': True, 'state': state, 'keys': [key]}
