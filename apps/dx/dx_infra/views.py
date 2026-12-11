import json
import logging

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import services

logger = logging.getLogger(__name__)


def _allowed(request):
    return request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser)


@login_required
@require_GET
def index(request):
    if not _allowed(request):
        return HttpResponse('관리자만 사용할 수 있습니다.', status=403)
    return render(request, 'dx_infra/index.html')


def _error(exc):
    if isinstance(exc, services.InfraError):
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    logger.exception('DX test infrastructure request failed')
    return JsonResponse({'success': False, 'message': '가짜 서버 요청을 확인할 수 없습니다.'}, status=500)


@login_required
@never_cache
@require_GET
def status(request):
    if not _allowed(request):
        return JsonResponse({'success': False, 'message': '권한이 없습니다.'}, status=403)
    try:
        return JsonResponse({'success': True, **services.status()})
    except Exception as exc:
        return _error(exc)


@login_required
@never_cache
@require_POST
def action(request):
    if not _allowed(request):
        return JsonResponse({'success': False, 'message': '권한이 없습니다.'}, status=403)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) not in ({'action', 'server_id'}, {'action', 'server_id', 'simulate_failure'}):
            raise services.InfraError('요청 형식이 올바르지 않습니다.')
        result = services.action(data['server_id'], data['action'], request.user.get_username(),
                                 data.get('simulate_failure', False))
        return JsonResponse({'success': True, **result})
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'message': '요청 형식이 올바르지 않습니다.'}, status=400)
    except Exception as exc:
        return _error(exc)


@login_required
@never_cache
@require_POST
def schedule(request):
    if not _allowed(request):
        return JsonResponse({'success': False, 'message': '권한이 없습니다.'}, status=403)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {'server_id', 'start', 'stop'}:
            raise services.InfraError('요청 형식이 올바르지 않습니다.')
        result = services.set_schedule(data['server_id'], data['start'], data['stop'],
                                       request.user.get_username())
        return JsonResponse({'success': True, **result})
    except (ValueError, TypeError):
        return JsonResponse({'success': False, 'message': '요청 형식이 올바르지 않습니다.'}, status=400)
    except Exception as exc:
        return _error(exc)


