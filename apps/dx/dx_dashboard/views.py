"""
DX 대시보드 — 페이지 뷰
"""

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.common.db import dx_connection
from apps.common.monitoring_cache import cached_monitoring_stats
from apps.common.cache_read_scopes import sem_layer1_request
from apps.common.params import parse_date
from apps.common.response import safe_error
from apps.common.seib_retail import CARREFOUR, SEIB_MONITORING_SOURCES, carrefour_observation_day, latest_scope
from apps.common.sem_retail import SEM_TV_OBSERVATION_START
from apps.dx.dx_layer1.sem_retail.sem_retail_services import get_new_tv_receipts
from .dashboard.dashboard_services import get_dashboard_context

def dashboard(request):
    """DX 대시보드 페이지"""
    context = get_dashboard_context()
    return render(request, 'dx_dashboard.html', context)


_RECEIPT_STATUS = {
    'OK': 'received', 'CRITICAL': 'uncollected',
    'COLLECTING': 'collecting', 'PENDING': 'scheduled',
}


@require_GET
@cached_monitoring_stats(scope=sem_layer1_request)
def sem_tv_status(request):
    target_date = parse_date(request.GET.get('date'), default=None)
    if target_date is None:
        return JsonResponse({'error': '날짜 형식이 올바르지 않습니다.'}, status=400)
    if target_date < SEM_TV_OBSERVATION_START:
        return JsonResponse({'countries': []})
    try:
        with dx_connection() as (_, cursor):
            source_date, receipts = get_new_tv_receipts(cursor, target_date)
    except Exception as exc:
        return safe_error(exc)
    retailers = []
    for receipt in receipts:
        row = {'retailer': receipt['retailer'], 'product': 'TV',
               'status': _RECEIPT_STATUS[receipt['status']]}
        main, bsr = receipt['main_count'], receipt['bsr_count']
        if main < bsr:
            row.update(status='rank_mismatch',
                       status_reason=f'MAIN {main}건 / BSR {bsr}건 / MAIN이 BSR보다 적음')
        retailers.append(row)
    return JsonResponse({'countries': [{
        'country': 'SEM', 'source_date': source_date, 'retailers': retailers,
    }]})


@require_GET
def carrefour_tv_status(request):
    target_date = parse_date(request.GET.get('date'), default=None)
    if target_date is None:
        return JsonResponse({'error': '날짜 형식이 올바르지 않습니다.'}, status=400)
    day = carrefour_observation_day(target_date)
    if not day:
        return JsonResponse({'countries': []})

    source = SEIB_MONITORING_SOURCES['seib_tv']
    cte, scope, params = latest_scope(source, target_date, target_date, CARREFOUR)
    try:
        with dx_connection() as (_, cursor):
            cursor.execute(f'{cte} SELECT COUNT(*) {scope}', params)
            total, = cursor.fetchone()
    except Exception as exc:
        return safe_error(exc)
    receipt = f'실제 수집 {total:,}건' if total else '미수집 · 운영 일정 미확정'
    return JsonResponse({'countries': [{
        'country': 'SEIB', 'source_date': str(target_date), 'retailers': [{
            'retailer': CARREFOUR, 'product': 'TV', 'status': 'observed',
            'status_reason': f'관찰 {day}일차 · {receipt}',
        }],
    }]})
