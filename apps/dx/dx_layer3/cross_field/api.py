"""
Layer 3 크로스 필드 검증 API
"""
from apps.common.db_timeout import is_read_timeout

from django.http import JsonResponse
from datetime import date, datetime, timedelta
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.db import dx_connection
from apps.common.response import safe_error, log_error
from apps.common.retail_columns import get_copy_sql_columns
from . import services
from . import sea_services
from . import siel_services
from . import seg_services
from . import tse_services
from . import sem_services
from . import seda_services
from . import seib_services, seuk_services


def _retail_rule_detail(handler, cursor, *args, **kwargs):
    result = handler(cursor, *args, **kwargs)
    if result.get('anomalies') and result.get('table_name'):
        result['copy_sql_columns'] = get_copy_sql_columns(cursor, result['table_name'])
    return result


def cross_field_detail(request):
    """크로스 필드 논리 검증 상세 API (DB 기반) - 검증 유형별 요약"""
    date_str = request.GET.get('date')
    product_line = request.GET.get('type', 'tv')
    rule_id = request.GET.get('rule_id')  # 특정 규칙 상세 조회 시
    product_line_key = str(product_line or '').lower()
    default_days = 3
    try:
        days = int(request.GET.get('days', default_days))
    except (TypeError, ValueError):
        days = default_days
    if days < 1:
        days = 1
    if days > 30:
        days = 30

    if date_str:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    else:
        target_date = (datetime.now() - timedelta(days=1)).date()

    is_tse = product_line_key in ('tse_tv', 'tse_ref', 'tse_ldy')
    is_sem = product_line_key in ('sem_tv', 'sem_ref', 'sem_ldy', 'sem_ldy_dryer')
    is_siel = product_line_key in ('siel_tv', 'siel_ref', 'siel_ldy')
    is_seg = product_line_key in ('seg_tv', 'seg_ref', 'seg_ldy', 'seg_ldy_dryer')
    is_sea = product_line_key in ('sea_ref', 'sea_ldy', 'sea_ldy_dryer')
    is_seuk = product_line_key in seuk_services.SEUK_SOURCE_CONFIG
    is_seib = product_line_key in ('seib_tv', 'seib_ref', 'seib_ldy', 'seib_ldy_dryer')

    # product_line을 section으로 변환
    section_map = {'tv': 'tv_retail', 'hhp': 'hhp_retail'}
    section = section_map.get(product_line, f'{product_line}_retail')

    try:
        if is_seuk:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = seuk_services.get_seuk_cross_field_rule_detail(
                        cursor, target_date, product_line_key, rule_id, days,
                    )
                else:
                    result = seuk_services.get_seuk_cross_field_summary(
                        cursor, target_date, product_line_key,
                    )
            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_seib:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(seib_services.get_seib_cross_field_rule_detail,
                        cursor, target_date, product_line_key, rule_id, days,
                    )
                else:
                    result = seib_services.get_seib_cross_field_summary(
                        cursor, target_date, product_line_key,
                    )
            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if product_line_key in ('seda_tv', 'seda_ref', 'seda_ldy'):
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(seda_services.get_seda_cross_field_rule_detail,
                        cursor, target_date, product_line_key, rule_id, days,
                    )
                else:
                    result = seda_services.get_seda_cross_field_summary(
                        cursor, target_date, product_line_key,
                    )
            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_seg:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(seg_services.get_seg_cross_field_rule_detail,
                        cursor, target_date, product_line, rule_id, days,
                    )
                else:
                    result = seg_services.get_seg_cross_field_summary(
                        cursor, target_date, product_line,
                    )
            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_sem:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(sem_services.get_sem_cross_field_rule_detail,
                        cursor, target_date, product_line, rule_id, days,
                    )
                else:
                    result = sem_services.get_sem_cross_field_summary(
                        cursor, target_date, product_line,
                    )
            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_siel:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(siel_services.get_siel_cross_field_rule_detail,
                        cursor, target_date, product_line, rule_id, days,
                    )
                else:
                    result = siel_services.get_siel_cross_field_summary(
                        cursor, target_date, product_line,
                    )

            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_tse:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(tse_services.get_tse_cross_field_rule_detail,
                        cursor, target_date, product_line, rule_id, days,
                    )
                else:
                    result = tse_services.get_tse_cross_field_summary(
                        cursor, target_date, product_line,
                    )

            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        if is_sea:
            with dx_connection() as (conn, cursor):
                if rule_id:
                    result = _retail_rule_detail(sea_services.get_sea_cross_field_rule_detail,
                        cursor, target_date, product_line, rule_id, days,
                    )
                else:
                    result = sea_services.get_sea_cross_field_summary(
                        cursor, target_date, product_line,
                    )

            if rule_id and not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})
            result.pop('found', None)
            return JsonResponse(result)

        source_date = target_date
        inspection_date = None
        if str(product_line).lower() == 'tv':
            date_contract = resolve_monitoring_date(
                target_date, 'SEA', 'sea_tv'
            )
            source_date = date.fromisoformat(date_contract['source_date'])
            inspection_date = target_date

        if rule_id:
            with dx_connection() as (conn, cursor):
                args = (cursor, source_date, product_line, section, rule_id, days)
                if inspection_date is not None:
                    result = _retail_rule_detail(services.get_cross_field_rule_detail, *args,
                                                 inspection_date=inspection_date)
                else:
                    result = services.get_cross_field_rule_detail(*args, inspection_date=inspection_date)

            if not result.get('found'):
                return JsonResponse({'error': '해당 규칙을 찾을 수 없습니다.'})

            result.pop('found')
            if inspection_date is not None:
                result['offset_days'] = -1
            return JsonResponse(result)

        result = services.get_cross_field_summary(
            source_date, product_line, section,
            inspection_date=inspection_date,
        )
        if inspection_date is not None:
            result['offset_days'] = -1
        return JsonResponse(result)

    except Exception as e:
        log_error(e)
        return safe_error(e)


def sentiment_cross_detail(request):
    """Sentiment ↔ 리뷰 일관성 상세 API"""
    date_str = request.GET.get('date')
    product_line = request.GET.get('type', 'tv')

    if date_str:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    else:
        target_date = (datetime.now() - timedelta(days=1)).date()

    try:
        with dx_connection() as (conn, cursor):
            result = services.get_sentiment_cross_detail(cursor, target_date, product_line)
        return JsonResponse(result)

    except Exception as e:
        log_error(e)
        return safe_error(e, anomalies=[])


def comp_product_cross_detail(request):
    """Comp Product 자사/경쟁사 구분 상세 API"""
    date_str = request.GET.get('date')

    if date_str:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    else:
        target_date = (datetime.now() - timedelta(days=1)).date()

    try:
        with dx_connection() as (conn, cursor):
            result = services.get_comp_product_cross_detail(cursor, target_date)
        return JsonResponse(result)

    except Exception as e:
        log_error(e)
        return safe_error(e, anomalies=[])


def crossfield_rules(request):
    """크로스필드 검증 규칙 목록 API (DB 기반)"""
    section = request.GET.get('section', request.GET.get('category', request.GET.get('type', 'all')))

    # 이전 호환성: tv → tv_retail, hhp → hhp_retail
    section_map = {'tv': 'tv_retail', 'hhp': 'hhp_retail'}
    section = section_map.get(section, section)

    try:
        result = services.get_crossfield_rules(section)
        return JsonResponse(result)

    except Exception as e:
        log_error(e)
        if is_read_timeout(e):
            return JsonResponse({'status': 'error', 'message': '조회 시간이 초과됐습니다.', 'error_kind': 'timeout'})
        return JsonResponse({'status': 'error', 'message': '처리 중 오류가 발생했습니다.'})
