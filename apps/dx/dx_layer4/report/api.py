"""
Layer 4 보고서 API — 보고서 데이터 조회
"""

import logging

from django.http import JsonResponse
from apps.common.monitoring_cache import monitoring_cached_value
from apps.common.response import safe_error
from apps.common.params import parse_date
from .column_reviews import column_review_report
from .services import get_report_data


logger = logging.getLogger(__name__)


def report_data(request):
    """보고서 데이터 조회 (GET)"""
    target_date = parse_date(request.GET.get('date'))
    if target_date is None:
        return JsonResponse({'error': '날짜 형식이 올바르지 않습니다.'}, status=400)

    try:
        compact = request.GET.get('view') == 'daily'
        authenticated = getattr(getattr(request, 'user', None), 'is_authenticated', False)

        def load():
            if not compact:
                return get_report_data(target_date)
            result = get_report_data(target_date, compact=True)
            if authenticated:
                try:
                    result = {**result, 'column_reviews': column_review_report(target_date)}
                except Exception:
                    logger.exception('Could not load column reviews for %s', target_date)
                    result = {**result, 'column_reviews_unavailable': True}
            return result

        if request.method == 'GET' and authenticated and request.GET.get('refresh') != '1':
            data = monitoring_cached_value(
                'layer4-report-grouped-v8' if compact else 'layer4-daily-report-v2',
                target_date.isoformat(), load, scope=(None, 4),
                cacheable=lambda result: (result.get('success') is True
                                          and not (result.get('sem_tv_observation') or {}).get('error')
                                          and not (result.get('carrefour_tv') or {}).get('error')
                                          and not result.get('column_reviews_unavailable')
                                          and not any(row['state'] == 'unknown'
                                                      for row in result.get('column_reviews', ()))),
            )
        else:
            data = load()
        response = JsonResponse(data)
        response['Cache-Control'] = 'no-store'
        return response
    except Exception as e:
        return safe_error(e)
