"""Website-only DX infrastructure. A browser never supplies a cloud account or VM ID."""
import ipaddress
import json
import logging
import time
from contextlib import closing

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from local_dx_readonly.build_view import web_assets
from . import cloud

logger = logging.getLogger(__name__)
SESSION = 'dx_infra_'
WATCH_SECONDS = 240


# The existing /dx/ middleware enforces site login and DX access, including for APIs.
@login_required
@never_cache
@require_GET
def index(request):
    # Do not reuse one colleague's Windows name for another DX login in this browser.
    scope = salted_hmac('dx-infra-rdp', str(request.user.pk)).hexdigest()
    return render(request, 'dx_infra/monitor.html', {**web_assets(), 'rdp_scope': scope})


def _public(snapshot):
    rows = {}
    connected = False
    for key, item in snapshot.get('servers', {}).items():
        matched = bool(item.get('binding'))
        connected |= matched
        rows[key] = {k: item[k] for k in ('state', 'region', 'aws_name') if k in item}
        rows[key].update(control=matched and item['state'] in ('running', 'stopped'),
                         watching=bool(item.get('until')))
    return {'ok': True, 'connected': connected, 'servers': rows, 'checked_at': snapshot.get('checked_at')}


@login_required
@never_cache
@require_GET
def session(request):
    # Opening the page only restores this DX session. Connect on a button click.
    return JsonResponse({**_public(request.session.get(SESSION + 'aws', {})),
                         'gcp': _public(request.session.get(SESSION + 'gcp', {}))})


def _rdp(address, provider):
    try:
        host = ipaddress.IPv4Address(address)
    except (TypeError, ValueError):
        raise cloud.CloudError('원격 데스크톱에서 사용할 서버 주소가 없습니다.') from None
    # Windows prompts for the password on the colleague's PC. No password in the file.
    user = 'username:s:Administrator\r\n' if provider == 'aws' else ''
    content = f'full address:s:{host}\r\n{user}prompt for credentials:i:1\r\n'
    response = HttpResponse(content.encode('utf-16'), content_type='application/x-rdp')
    response['Content-Disposition'] = f'attachment; filename="DX-{provider}.rdp"'
    return response


def _progress(client, snapshot, registry):
    rows = snapshot.get('servers', {})
    now = int(time.time())
    waiting = []
    for key, row in rows.items():
        if not row.get('until'):
            continue
        if row['until'] <= now or key not in registry:
            rows[key] = {'state': 'unknown'}
        else:
            waiting.append(key)
    if waiting:
        updates = client.read(waiting)
        for key in waiting:
            old, new = rows[key], updates[key]
            if old['binding'] != new.get('binding'):
                rows[key] = {'state': 'unknown'}
                continue
            expected = 'running' if old['state'] == 'pending' else 'stopped'
            if new['state'] == expected:
                rows[key] = new
        snapshot['checked_at'] = now


def _control(client, snapshot, provider, data):
    key, action = data.get('key'), data.get('action')
    if (set(data) != {'action', 'key', 'region', 'confirmed'} or data['confirmed'] is not True
            or action not in ('start', 'stop', 'rdp') or not isinstance(key, str)
            or key not in cloud.REGISTRY[provider]):
        raise cloud.CloudError('등록된 서버와 요청을 확인해 주세요.')
    row = snapshot.get('servers', {}).get(key, {})
    expected = 'stopped' if action == 'start' else 'running'
    if (not row.get('binding') or row.get('region') != data['region'] or row['state'] != expected):
        raise cloud.CloudError('서버 상태가 바뀌었습니다. 다시 연결해 주세요.')
    current = client.read([key])[key]
    if (current.get('binding') != row['binding'] or current.get('region') != row['region']
            or current['state'] != expected):
        snapshot['servers'][key] = {'state': 'unknown'}
        raise cloud.CloudError('연결된 서버나 상태가 달라졌습니다. 다시 연결해 주세요.')
    output = client.execute(key, action)
    if action == 'rdp':
        return _rdp(output, provider)
    state = 'pending' if action == 'start' else 'stopping'
    related = [k for k, item in snapshot['servers'].items() if item.get('binding') == row['binding']]
    for k in related:
        snapshot['servers'][k].update(state=state, until=int(time.time()) + WATCH_SECONDS)
    return JsonResponse({'ok': True, 'state': state, 'keys': related})


@login_required
@never_cache
@require_POST
@csrf_protect
def cloud_request(request, provider, operation):
    if provider not in cloud.REGISTRY or operation not in ('status', 'control', 'progress', 'logout'):
        return JsonResponse({'ok': False, 'message': '지원하지 않는 요청입니다.'}, status=404)
    try:
        if request.content_type != 'application/json' or len(request.body) > 65536:
            raise ValueError
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, RecursionError):
        return JsonResponse({'ok': False, 'message': '요청 형식을 확인해 주세요.'}, status=400)

    slot = SESSION + provider
    registry = cloud.REGISTRY[provider]
    snapshot = request.session.get(slot, {})
    if operation == 'logout':
        request.session.pop(slot, None)
        return JsonResponse(_public({}))
    try:
        if operation == 'status':
            keys = data.get('keys')
            if (set(data) != {'keys'} or not isinstance(keys, list) or not 0 < len(keys) <= len(registry)
                    or not all(isinstance(k, str) and k in registry for k in keys) or len(set(keys)) != len(keys)):
                raise cloud.CloudError('등록된 서버 목록을 확인해 주세요.')
        elif not snapshot:
            raise cloud.CloudError('먼저 서버에 연결해 주세요.')
        factory = cloud.Amazon if provider == 'aws' else cloud.Google
        with closing(factory()) as client:
            if operation == 'status':
                snapshot = {'servers': client.read(keys), 'checked_at': int(time.time())}
                if not any(row.get('binding') for row in snapshot['servers'].values()):
                    states = {row['state'] for row in snapshot['servers'].values()}
                    if 'service_auth' in states:
                        raise cloud.CloudError('홈페이지 서버의 GCP 인증을 확인해 주세요.')
                    if 'denied' in states:
                        raise cloud.CloudError('홈페이지 서버에 GCP 인스턴스 조회 권한이 필요합니다.')
                    raise cloud.CloudError('등록된 서버를 찾지 못했습니다. 홈페이지의 연결 설정과 조회 권한을 확인해 주세요.')
            elif operation == 'progress':
                _progress(client, snapshot, registry)
            else:
                result = _control(client, snapshot, provider, data)
                request.session[slot] = snapshot
                return result
        request.session[slot] = snapshot
        return JsonResponse(_public(snapshot))
    except Exception as error:
        if operation == 'status':
            request.session.pop(slot, None)
        elif snapshot:
            request.session[slot] = snapshot
        if isinstance(error, cloud.CloudError):
            message = str(error)
        else:
            logger.warning('DX %s %s failed (%s)', provider, operation, type(error).__name__)
            message = f'{provider.upper()} 요청을 완료하지 못했습니다. 서버 연결과 권한을 확인해 주세요.'
        return JsonResponse({'ok': False, 'connected': False, 'message': message})
