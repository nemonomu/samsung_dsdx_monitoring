import json
import logging

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import services

logger = logging.getLogger(__name__)


# LoginRequiredMiddleware applies the site's normal DX access policy to /dx/infra/.
@login_required
@never_cache
@require_GET
def index(request):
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
    try:
        return JsonResponse({'success': True, **services.status()})
    except Exception as exc:
        return _error(exc)


@login_required
@never_cache
@require_POST
def action(request):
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


