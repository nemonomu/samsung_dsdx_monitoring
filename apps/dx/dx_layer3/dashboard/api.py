"""
Layer 3 대시보드 API — 전체 통계 오케스트레이터
"""

from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic
from django.http import JsonResponse
from apps.common.monitoring_cache import cached_monitoring_stats, monitoring_cache_generation
from apps.common.dx_performance import phase2_enabled
from apps.common.cache_read_scopes import layer3_request
from apps.common.db import dx_connection
from apps.common.db_timeout import cap_statement_timeout
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.common.response import log_error
from apps.common.retail_validation import apply_tv_validation_scope, get_tv_validation_condition
from apps.common.siel_retail import SIEL_SOURCE_CONFIG
from apps.dx.dx_layer3.cross_field.seg_sources import SEG_SOURCE_CONFIG
from apps.common.sem_retail import SEM_SOURCE_CONFIG
from apps.common.tse_retail import TSE_SOURCE_CONFIG
from apps.common.seda_retail import SEDA_SOURCE_CONFIG
from apps.common.seib_retail import SEIB_SOURCE_CONFIG
from apps.common.seuk_retail import SEUK_SOURCE_CONFIG
from apps.dx.dx_layer3.cross_field import (
    sea_services,
    sem_services,
    siel_services,
    tse_services,
)
from apps.dx.dx_layer3.cross_field import seg_services
from apps.dx.dx_layer3.cross_field import seda_services
from apps.dx.dx_layer3.cross_field import seib_services, seuk_services
from .services import (
    validate_table_name as _validate_table_name,
    load_timeseries_rules,
    dashboard_error_reason,
    validate_all_category_specs,
    validate_crossfield,
    get_crossfield_normal_counts,
    restrict_tv_current_finding_normal_counts,
    get_status,
)


_TIMESERIES_QUERY_TIMEOUT_SECONDS = 12
_TIMESERIES_SAVEPOINT = 'layer3_timeseries_rule'
_TIMESERIES_TIMEOUT_TTL = 300
_timeseries_timeouts = {}
_timeseries_timeouts_lock = Lock()


def _count_timeseries_anomalies(cursor, count_sql, params, refresh=False):
    """느린 저장 쿼리가 전체 Layer 3 응답을 막지 않도록 규칙별 제한."""
    try:
        generation = monitoring_cache_generation() if phase2_enabled() else None
    except OSError:
        generation = None
    key = (generation, count_sql, tuple(params))
    now = monotonic()
    cached_timeout = None
    if generation is not None:
        with _timeseries_timeouts_lock:
            cached_timeout = _timeseries_timeouts.get(key)
            if not refresh and cached_timeout is not None and cached_timeout > now:
                raise TimeoutError('시계열 규칙 조회 시간 초과')
    cursor.execute(f'SAVEPOINT {_TIMESERIES_SAVEPOINT}')
    try:
        cap_statement_timeout(cursor, _TIMESERIES_QUERY_TIMEOUT_SECONDS, local=True)
        cursor.execute(count_sql, params)
        anomaly_count = cursor.fetchone()[0] or 0
    except Exception as exc:
        # statement_timeout은 현재 트랜잭션을 aborted 상태로 만들므로
        # 저장점까지 되돌려야 다음 규칙과 다른 검사들이 계속 실행된다.
        cursor.execute(f'ROLLBACK TO SAVEPOINT {_TIMESERIES_SAVEPOINT}')
        cursor.execute(f'RELEASE SAVEPOINT {_TIMESERIES_SAVEPOINT}')
        if generation is not None and (isinstance(exc, TimeoutError) or getattr(exc, 'pgcode', None) == '57014'):
            with _timeseries_timeouts_lock:
                if len(_timeseries_timeouts) >= 512:
                    _timeseries_timeouts.clear()
                _timeseries_timeouts[key] = monotonic() + _TIMESERIES_TIMEOUT_TTL
        raise

    # 조회 쿼리는 읽기 전용이다. 저장점으로 되돌려 이 규칙에만 적용한
    # statement_timeout 설정도 함께 원래 상태로 복원한다.
    cursor.execute(f'ROLLBACK TO SAVEPOINT {_TIMESERIES_SAVEPOINT}')
    cursor.execute(f'RELEASE SAVEPOINT {_TIMESERIES_SAVEPOINT}')
    if cached_timeout is not None:
        with _timeseries_timeouts_lock:
            if _timeseries_timeouts.get(key) == cached_timeout:
                _timeseries_timeouts.pop(key, None)
    return anomaly_count



def _error_check(category, name, detail_code='', error='query_failed'):
    return {'category': category, 'name': name, 'detail_code': detail_code,
            'description': '검사 결과를 불러오지 못했습니다.', 'checked': 0,
            'passed': 0, 'failed': 0, 'status': 'ERROR', 'error': error}


def _timeseries_rule_fields(rule):
    table_name = rule['table_name']
    _validate_table_name(table_name)
    for key in ('date_column', 'check_type', 'product_line', 'detail_name', 'detail_code', 'error_message'):
        rule[key]
    if rule.get('threshold_pct') is not None:
        int(rule['threshold_pct'])
    return table_name, rule['date_column'], rule['check_type'], rule['product_line']


def _isolated_check(cursor, function, *args):
    cursor.execute('SAVEPOINT layer3_dashboard_check')
    try:
        result = function(cursor, *args)
    except Exception:
        cursor.execute('ROLLBACK TO SAVEPOINT layer3_dashboard_check')
        cursor.execute('RELEASE SAVEPOINT layer3_dashboard_check')
        raise
    cursor.execute('RELEASE SAVEPOINT layer3_dashboard_check')
    return result

@cached_monitoring_stats(reject_partial=True, scope=layer3_request)
def layer_stats(request):
    """Layer 3 통계 API - 이상치 탐지 및 크로스 필드 검증"""
    date_str = request.GET.get('date')
    product_line = request.GET.get('type', 'all')
    section = request.GET.get('section', '')
    if request.GET.get('part'):
        return JsonResponse({'error': '지원하지 않는 조회 범위입니다.'}, status=404)


    if date_str:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    else:
        target_date = (datetime.now() - timedelta(days=1)).date()

    prev_date = target_date - timedelta(days=1)
    prev_week = target_date - timedelta(days=7)

    results = {
        'timestamp': datetime.now().isoformat(),
        'date': str(target_date),
        'layer': 3,
        'name': '이상치/특수 케이스 검수',
        'product_line': product_line.upper(),
        'checks': [],
        'summary': {
            'total_checked': 0,
            'passed': 0,
            'failed': 0,
            'pass_rate': 0,
            'status': 'OK'
        }
    }

    total_checked = 0
    total_anomalies = 0

    tv_total = 0

    try:
        with dx_connection() as (conn, cursor):

            run_timeseries = section in ('', 'time_series')
            run_crossfield = section in ('', 'cross_field')
            run_catspec = section in ('', 'category_spec')
            run_market = section in ('', 'category_spec', 'cross_field')

            timeseries_rules = []
            if run_timeseries:
                try:
                    timeseries_rules = load_timeseries_rules(strict=True)
                except Exception as e:
                    log_error(e)
                    results['checks'].append(_error_check('시계열 이상치', '데이터 로딩 실패', error=dashboard_error_reason(e)))

            if product_line != 'all':
                timeseries_rules = [r for r in timeseries_rules if r.get('product_line') in (product_line, None)]

            table_totals = {}
            table_errors = {}

            hhp_needed = any(r.get('product_line') == 'hhp' for r in timeseries_rules)

            if hhp_needed:
                with dx_connection() as (hhp_conn, hhp_cursor):
                    for rule in timeseries_rules:
                        try:
                            table_name, date_column, check_type, pl = _timeseries_rule_fields(rule)
                        except Exception as e:
                            log_error(e)
                            results['checks'].append(_error_check('시계열 이상치', rule.get('detail_name') or '규칙 오류', rule.get('detail_code') or '', dashboard_error_reason(e)))
                            continue

                        if pl == 'hhp':
                            curr_cursor = hhp_cursor
                        else:
                            curr_cursor = cursor

                        if table_name not in table_totals:
                            try:
                                time_filter = ""
                                curr_cursor.execute(f"""
                                    SELECT COUNT(*) FROM {table_name}
                                    WHERE DATE({date_column}::timestamp) = %s
                                    {f'AND {get_tv_validation_condition()}' if table_name == 'tv_retail_com' else ''}
                                    {time_filter}
                                """, (target_date,))
                                table_totals[table_name] = curr_cursor.fetchone()[0] or 0
                            except Exception as e:
                                log_error(e)
                                hhp_conn.rollback() if pl == 'hhp' else conn.rollback()
                                table_errors[table_name] = dashboard_error_reason(e)
                                table_totals[table_name] = None

                        table_total = table_totals[table_name]

                        anomaly_count = 0
                        rule_error = table_errors.get(table_name)
                        table_total = table_total or 0
                        try:
                            stored_query = rule.get('query', '')
                            if not stored_query:
                                raise ValueError('시계열 검사 쿼리가 없습니다')
                            if stored_query:
                                stored_query = apply_tv_validation_scope(stored_query, table_name, inline=True)
                                count_sql = f"SELECT COUNT(*) FROM ({stored_query}) _sub"
                                anomaly_count = _count_timeseries_anomalies(
                                    curr_cursor,
                                    count_sql,
                                    (target_date, target_date, prev_date),
                                    request.GET.get('refresh') == '1',
                                )
                        except Exception as e:
                            log_error(e)
                            rule_error = rule_error or dashboard_error_reason(e)

                        total_checked += table_total
                        total_anomalies += anomaly_count

                        pct = rule.get('threshold_pct')
                        if pct is not None:
                            if check_type == 'price':
                                threshold_str = f">{int(pct)}%"
                            else:
                                threshold_str = f"+{int(pct)}%"
                        else:
                            threshold_str = '-'

                        results['checks'].append({
                            'category': '시계열 이상치',
                            'name': rule['detail_name'],
                            'detail_code': rule['detail_code'],
                            'description': rule['error_message'],
                            'checked': 0 if rule_error else table_total,
                            'passed': 0 if rule_error else table_total - anomaly_count,
                            'failed': anomaly_count,
                            'threshold': threshold_str,
                            **({'error': rule_error} if rule_error else {}),
                            'status': 'ERROR' if rule_error else get_status(anomaly_count, table_total, needs_review=(check_type == 'review' and anomaly_count > 0))
                        })


            else:
                for rule in timeseries_rules:
                    try:
                        table_name, date_column, check_type, _ = _timeseries_rule_fields(rule)
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('시계열 이상치', rule.get('detail_name') or '규칙 오류', rule.get('detail_code') or '', dashboard_error_reason(e)))
                        continue

                    if table_name not in table_totals:
                        try:
                            time_filter = ""
                            cursor.execute(f"""
                                SELECT COUNT(*) FROM {table_name}
                                WHERE DATE({date_column}::timestamp) = %s
                                {f'AND {get_tv_validation_condition()}' if table_name == 'tv_retail_com' else ''}
                                {time_filter}
                            """, (target_date,))
                            table_totals[table_name] = cursor.fetchone()[0] or 0
                        except Exception as e:
                            log_error(e)
                            conn.rollback()
                            table_errors[table_name] = dashboard_error_reason(e)
                            table_totals[table_name] = None

                    table_total = table_totals[table_name]

                    anomaly_count = 0
                    rule_error = table_errors.get(table_name)
                    table_total = table_total or 0
                    try:
                        stored_query = rule.get('query', '')
                        if not stored_query:
                            raise ValueError('시계열 검사 쿼리가 없습니다')
                        if stored_query:
                            stored_query = apply_tv_validation_scope(stored_query, table_name, inline=True)
                            count_sql = f"SELECT COUNT(*) FROM ({stored_query}) _sub"
                            anomaly_count = _count_timeseries_anomalies(
                                cursor,
                                count_sql,
                                (target_date, target_date, prev_date),
                                request.GET.get('refresh') == '1',
                            )
                    except Exception as e:
                        log_error(e)
                        rule_error = rule_error or dashboard_error_reason(e)

                    total_checked += table_total
                    total_anomalies += anomaly_count

                    pct = rule.get('threshold_pct')
                    if pct is not None:
                        if check_type == 'price':
                            threshold_str = f">{int(pct)}%"
                        else:
                            threshold_str = f"+{int(pct)}%"
                    else:
                        threshold_str = '-'

                    results['checks'].append({
                        'category': '시계열 이상치',
                        'name': rule['detail_name'],
                        'detail_code': rule['detail_code'],
                        'description': rule['error_message'],
                        'checked': 0 if rule_error else table_total,
                        'passed': 0 if rule_error else table_total - anomaly_count,
                        'failed': anomaly_count,
                        'threshold': threshold_str,
                        **({'error': rule_error} if rule_error else {}),
                        'status': 'ERROR' if rule_error else get_status(anomaly_count, table_total, needs_review=(check_type == 'review' and anomaly_count > 0))
                    })

            tv_total = table_totals.get('tv_retail_com', 0)

            sea_tv_contract = resolve_monitoring_date(
                target_date, 'SEA', 'sea_tv'
            )
            sea_tv_source_date = date.fromisoformat(
                sea_tv_contract['source_date']
            )

            if run_crossfield and product_line in ['tv', 'all']:
                tv_cross_total = tv_total
                tv_cross_error = None
                try:
                    cursor.execute("""
                        SELECT COUNT(*) FROM tv_retail_com
                        WHERE DATE(crawl_datetime::timestamp) = %s
                          AND NOT (account_name = 'Amazon' AND redirect IS TRUE)
                    """, (sea_tv_source_date,))
                    tv_total = cursor.fetchone()[0] or 0
                    table_totals['tv_retail_com'] = tv_total
                    tv_crossfield_result = validate_crossfield(
                        sea_tv_source_date, 'tv_retail', strict=True
                    )
                    costco_checked = tv_crossfield_result.get('costco_total_checked', 0)
                    cursor.execute("""SELECT COUNT(*) FROM tv_retail_com
                        WHERE DATE(crawl_datetime::timestamp) = %s
                          AND LOWER(TRIM(account_name)) = 'costco'""", (sea_tv_source_date,))
                    legacy_costco_total = cursor.fetchone()[0] or 0
                    tv_cross_total = max(0, tv_total - legacy_costco_total) + costco_checked
                    excluded_ids = [entry['record_id'] for entry in tv_crossfield_result.get('page_exclusions', [])]
                    if excluded_ids:
                        cursor.execute("""
                            SELECT COUNT(*) FROM tv_retail_com
                            WHERE DATE(crawl_datetime::timestamp) = %s
                              AND NOT (account_name = 'Amazon' AND redirect IS TRUE)
                              AND id = ANY(%s)
                        """, (sea_tv_source_date, excluded_ids))
                        tv_cross_total = max(0, tv_cross_total - cursor.fetchone()[0])
                    tv_cross_errors = tv_crossfield_result['total_errors']
                    tv_normal = get_crossfield_normal_counts(
                        target_date, 'tv_retail_com', excluded_ids, strict=True,
                    )
                    restrict_tv_current_finding_normal_counts(
                        cursor, target_date, tv_crossfield_result['rule_results'], tv_normal)
                    tv_cross_errors = sum(max(0, rule['error_count'] - (
                        0 if rule.get('retailer') == 'Costco' else tv_normal.get(rule['rule_id'], 0)
                    )) for rule in tv_crossfield_result['rule_results'])
                except Exception as e:
                    log_error(e)
                    conn.rollback()
                    tv_cross_errors = 0
                    tv_cross_error = dashboard_error_reason(e)

                total_checked += tv_cross_total
                total_anomalies += tv_cross_errors

                results['checks'].append({
                    'category': '크로스 필드 검증',
                    'name': 'TV 논리적 일관성',
                    'detail_code': 'tv',
                    'description': 'star_rating↔count, page_type↔rank, 가격, count_of_reviews↔detail_review_content 검증',
                    'checked': tv_cross_total,
                    'passed': tv_cross_total - tv_cross_errors,
                    'failed': tv_cross_errors,
                    **({'error': tv_cross_error} if tv_cross_error else {}),
                    'status': 'ERROR' if tv_cross_error else get_status(tv_cross_errors, tv_cross_total)
                })

            # SEA REF/LDY는 검수일 D의 전날(D-1), retailer별 최신 MAIN
            # anchor batch와 같은 batch의 MAIN+BSR만 검증한다.
            if run_crossfield:
                sea_product_lines = (
                    ['sea_ref', 'sea_ldy', 'sea_ldy_dryer']
                    if product_line == 'all'
                    else [product_line]
                    if product_line in ('sea_ref', 'sea_ldy', 'sea_ldy_dryer')
                    else []
                )
                for sea_product_line in sea_product_lines:
                    try:
                        sea_result = _isolated_check(cursor, sea_services.get_sea_cross_field_summary,
                            target_date, sea_product_line,
                        )
                        if not sea_result.get('configured'):
                            continue
                        sea_total = sea_result['total_checked']
                        sea_failed = sea_result['failed_records']
                        sea_findings = sea_result['total_anomalies']
                        sea_review_needed = sea_result.get(
                            'review_needed_records', 0
                        )
                        sea_passed = sea_result.get(
                            'passed_records',
                            max(0, sea_total - sea_failed - sea_review_needed),
                        )
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', sea_product_line, sea_product_line, dashboard_error_reason(e)))
                        continue

                    total_checked += sea_total
                    total_anomalies += sea_findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{sea_result['label']} 논리적 일관성",
                        'detail_code': sea_product_line,
                        'description': (
                            '리뷰·별점 수, 가격·할인, 리뷰본문, '
                            '추천 의향 형식 검증'
                        ),
                        'checked': sea_total,
                        'passed': sea_passed,
                        'failed': sea_failed,
                        'review_needed': sea_review_needed,
                        'finding_count': sea_findings,
                        'status': (
                            get_status(sea_failed, sea_total)
                            if sea_failed
                            else 'REVIEW_NEEDED'
                            if sea_review_needed
                            else 'OK'
                        ),
                    })

            if run_crossfield:
                seuk_product_lines = (
                    list(SEUK_SOURCE_CONFIG) if product_line == 'all'
                    else [product_line] if product_line in SEUK_SOURCE_CONFIG else []
                )
                for seuk_product_line in seuk_product_lines:
                    try:
                        seuk_result = _isolated_check(cursor, seuk_services.get_seuk_cross_field_summary,
                            target_date, seuk_product_line,
                        )
                        if not seuk_result['configured']:
                            continue
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', seuk_product_line, seuk_product_line, dashboard_error_reason(e)))
                        continue
                    checked = seuk_result['total_checked']
                    failed = seuk_result['failed_records']
                    findings = seuk_result['total_anomalies']
                    total_checked += checked
                    total_anomalies += findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{seuk_result['label']} 논리적 일관성",
                        'detail_code': seuk_product_line,
                        'description': '리뷰·별점 수와 가격·할인 금액 관계 검증',
                        'checked': checked, 'passed': seuk_result['passed_records'],
                        'failed': failed, 'finding_count': findings,
                        'status': get_status(failed, checked),
                    })

            if run_crossfield:
                seib_product_lines = (
                    list(SEIB_SOURCE_CONFIG) if product_line == 'all'
                    else [product_line] if product_line in SEIB_SOURCE_CONFIG else []
                )
                for seib_product_line in seib_product_lines:
                    try:
                        seib_result = _isolated_check(cursor, seib_services.get_seib_cross_field_summary,
                            target_date, seib_product_line,
                        )
                        if not seib_result['configured']:
                            continue
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', seib_product_line, seib_product_line, dashboard_error_reason(e)))
                        continue
                    checked = seib_result['total_checked']
                    failed = seib_result['failed_records']
                    findings = seib_result['total_anomalies']
                    total_checked += checked
                    total_anomalies += findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{seib_result['label']} 논리적 일관성",
                        'detail_code': seib_product_line,
                        'description': '리뷰·별점 수와 가격·할인율 관계 검증',
                        'checked': checked, 'passed': seib_result['passed_records'],
                        'failed': failed, 'finding_count': findings,
                        'status': get_status(failed, checked),
                    })

            # SIEL TV/REF/LDY는 검수일 당일(D), KST 날짜 기준으로
            # 리테일러별 최신 MAIN anchor와 같은 MAIN+BSR 배치를 검증한다.
            if run_crossfield:
                siel_product_lines = (
                    list(SIEL_SOURCE_CONFIG)
                    if product_line == 'all'
                    else [product_line]
                    if product_line in SIEL_SOURCE_CONFIG
                    else []
                )
                for siel_product_line in siel_product_lines:
                    try:
                        siel_result = (
                            _isolated_check(cursor, siel_services.get_siel_cross_field_summary,
                                target_date, siel_product_line,
                            )
                        )
                        if not siel_result.get('configured'):
                            continue
                        siel_total = siel_result['total_checked']
                        siel_failed = siel_result['failed_records']
                        siel_findings = siel_result['total_anomalies']
                        siel_passed = siel_result.get(
                            'passed_records',
                            max(0, siel_total - siel_failed),
                        )
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', siel_product_line, siel_product_line, dashboard_error_reason(e)))
                        continue

                    total_checked += siel_total
                    total_anomalies += siel_findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{siel_result['label']} 논리적 일관성",
                        'detail_code': siel_product_line,
                        'description': (
                            '별점·별점 수, 리뷰·리뷰본문, 가격·할인율 '
                            '논리 검증'
                        ),
                        'checked': siel_total,
                        'passed': siel_passed,
                        'failed': siel_failed,
                        'finding_count': siel_findings,
                        'status': get_status(siel_failed, siel_total),
                    })

            # SEG TV/REF/LDY는 문자열 수집일의 리테일러별 최신 MAIN
            # 배치와 같은 MAIN+BSR을 검증하며 Amazon redirect는 제외한다.
            if run_crossfield:
                seg_product_lines = (
                    list(SEG_SOURCE_CONFIG)
                    if product_line == 'all'
                    else [product_line]
                    if product_line in SEG_SOURCE_CONFIG
                    else []
                )
                for seg_product_line in seg_product_lines:
                    try:
                        seg_result = _isolated_check(cursor, seg_services.get_seg_cross_field_summary,
                            target_date, seg_product_line,
                        )
                        if not seg_result.get('configured'):
                            continue
                        seg_total = seg_result['total_checked']
                        seg_failed = seg_result['failed_records']
                        seg_findings = seg_result['total_anomalies']
                        seg_review_needed = seg_result.get('review_needed_records', 0)
                        seg_passed = seg_result.get(
                            'passed_records', max(0, seg_total - seg_failed),
                        )
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', seg_product_line, seg_product_line, dashboard_error_reason(e)))
                        continue

                    total_checked += seg_total
                    total_anomalies += seg_findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{seg_result['label']} 논리적 일관성",
                        'detail_code': seg_product_line,
                        'description': (
                            '별점·별점 수, 순위, 원가·판매가·savings '
                            '논리 검증'
                        ),
                        'checked': seg_total,
                        'passed': seg_passed,
                        'failed': seg_failed,
                        'finding_count': seg_findings,
                        'review_needed': seg_review_needed,
                        'status': (
                            get_status(seg_failed, seg_total) if seg_failed
                            else 'REVIEW_NEEDED' if seg_review_needed else 'OK'
                        ),
                    })


            if run_crossfield:
                seda_product_lines = (
                    list(SEDA_SOURCE_CONFIG) if product_line == 'all'
                    else [product_line] if product_line in SEDA_SOURCE_CONFIG else []
                )
                for seda_product_line in seda_product_lines:
                    try:
                        seda_result = _isolated_check(cursor, seda_services.get_seda_cross_field_summary,
                                                      target_date, seda_product_line)
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', seda_product_line, seda_product_line, dashboard_error_reason(e)))
                        continue
                    if not seda_result['configured']:
                        continue
                    total_checked += seda_result['total_checked']
                    total_anomalies += seda_result['total_anomalies']
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{seda_result['label']} 논리적 일관성",
                        'detail_code': seda_product_line,
                        'description': '리뷰·별점 수, 가격·순위, 리뷰본문·요약리뷰, 추천율 검증',
                        'checked': seda_result['total_checked'],
                        'passed': seda_result['passed_records'],
                        'failed': seda_result['failed_records'],
                        'finding_count': seda_result['total_anomalies'],
                        'review_needed': seda_result['review_needed_records'],
                        'status': (
                            get_status(seda_result['failed_records'], seda_result['total_checked'])
                            if seda_result['failed_records'] else 'REVIEW_NEEDED'
                            if seda_result['review_needed_records'] else 'OK'
                        ),
                    })

            # SEM은 검수일 D의 판매처별 최신 배치를 검증한다.
            if run_crossfield:
                sem_product_lines = (
                    list(SEM_SOURCE_CONFIG)
                    if product_line == 'all'
                    else [product_line] if product_line in SEM_SOURCE_CONFIG
                    else []
                )
                for sem_product_line in sem_product_lines:
                    try:
                        sem_result = _isolated_check(cursor, sem_services.get_sem_cross_field_summary,
                            target_date, sem_product_line,
                        )
                        sem_total = sem_result['total_checked']
                        sem_failed = sem_result['failed_records']
                        sem_findings = sem_result['total_anomalies']
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', sem_product_line, sem_product_line, dashboard_error_reason(e)))
                        continue
                    sem_reviews = sem_result.get('review_needed_records', 0)
                    total_checked += sem_total
                    total_anomalies += sem_findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{sem_result['label']} 논리적 일관성",
                        'detail_code': sem_product_line,
                        'description': (
                            '판매처별 평점·리뷰, 가격과 절감액 검증'
                            if any(rule.get('retailer_checks') for rule in sem_result.get('rule_summary', []))
                            else '평점·리뷰 수와 최종가·원가 논리 검증'
                        ),
                        'checked': sem_total,
                        'passed': sem_result.get('passed_records', max(0, sem_total - sem_failed)),
                        'failed': sem_failed,
                        'finding_count': sem_findings,
                        'review_needed': sem_reviews,
                        'status': (
                            'REVIEW_NEEDED' if sem_reviews and not sem_failed
                            else get_status(sem_failed, sem_total)
                        ),
                    })

            # TSE TV/REF/LDY는 스키마가 분리되어 있으며, 날짜·리테일러별
            # greatest-id 최신 배치만 Python 고정 규칙으로 검증한다.
            if run_crossfield:
                tse_product_lines = (
                    list(TSE_SOURCE_CONFIG)
                    if product_line == 'all'
                    else [product_line] if product_line in TSE_SOURCE_CONFIG
                    else []
                )
                for tse_product_line in tse_product_lines:
                    try:
                        tse_result = _isolated_check(cursor, tse_services.get_tse_cross_field_summary,
                            target_date, tse_product_line,
                        )
                        if not tse_result.get('configured'):
                            continue
                        tse_total = tse_result['total_checked']
                        tse_failed = tse_result['failed_records']
                        tse_findings = tse_result['total_anomalies']
                    except Exception as e:
                        log_error(e)
                        results['checks'].append(_error_check('크로스 필드 검증', tse_product_line, tse_product_line, dashboard_error_reason(e)))
                        continue

                    total_checked += tse_total
                    total_anomalies += tse_findings
                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': f"{tse_result['label']} 논리적 일관성",
                        'detail_code': tse_product_line,
                        'description': '리뷰·별점 수, 최종가·원가, 할인 금액·할인율 검증',
                        'checked': tse_total,
                        'passed': max(0, tse_total - tse_failed),
                        'failed': tse_failed,
                        'finding_count': tse_findings,
                        'status': get_status(tse_failed, tse_total),
                    })

            if run_crossfield and product_line in ['tv', 'all']:
                tv_sentiment_cross_total = 0
                tv_sentiment_cross_anomaly = 0
                tv_sentiment_error = None
                try:
                    with dx_connection() as (sent_conn, sent_cursor):
                        sent_cursor.execute("""
                            SELECT COUNT(*)
                            FROM tv_retail_sentiment s
                            JOIN tv_retail_com r ON s.retail_com_id = r.id
                            WHERE DATE(r.crawl_datetime::timestamp) = %s
                            AND NOT (r.account_name = 'Amazon' AND r.redirect IS TRUE)
                            AND s.sentiment_score IS NOT NULL
                            AND LOWER(s.sentiment_score::text) NOT IN ('none', 'null', '')
                        """, (target_date,))
                        tv_sentiment_cross_total = sent_cursor.fetchone()[0] or 0

                        sent_cursor.execute("""
                            SELECT COUNT(*)
                            FROM tv_retail_sentiment s
                            JOIN tv_retail_com r ON s.retail_com_id = r.id
                            WHERE DATE(r.crawl_datetime::timestamp) = %s
                            AND NOT (r.account_name = 'Amazon' AND r.redirect IS TRUE)
                            AND s.sentiment_score IS NOT NULL
                            AND LOWER(s.sentiment_score::text) NOT IN ('none', 'null', '')
                            AND (
                                r.count_of_star_ratings IS NULL
                                OR r.count_of_star_ratings = ''
                                OR r.count_of_star_ratings = '0'
                                OR r.count_of_star_ratings = 'No reviews'
                                OR r.count_of_star_ratings = 'No ratings'
                            )
                        """, (target_date,))
                        tv_sentiment_cross_anomaly = sent_cursor.fetchone()[0] or 0
                except Exception as e:
                    log_error(e)
                    tv_sentiment_error = dashboard_error_reason(e)

                total_checked += tv_sentiment_cross_total
                total_anomalies += tv_sentiment_cross_anomaly

                results['checks'].append({
                    'category': '크로스 필드 검증',
                    'name': 'TV Sentiment↔리뷰 일관성',
                    'description': 'sentiment 점수가 있는데 원본 리뷰 수가 NULL/빈값/0/리뷰없음',
                    'checked': tv_sentiment_cross_total,
                    'passed': tv_sentiment_cross_total - tv_sentiment_cross_anomaly,
                    'failed': tv_sentiment_cross_anomaly,
                    **({'error': tv_sentiment_error} if tv_sentiment_error else {}),
                    'status': 'ERROR' if tv_sentiment_error else get_status(tv_sentiment_cross_anomaly, tv_sentiment_cross_total)
                })


            if run_catspec:
                try:
                    category_spec_results = validate_all_category_specs(target_date)
                    for cat_result in category_spec_results:
                        sec_code = cat_result.get('section_code', '').lower()
                        if product_line == 'tv' and 'hhp' in sec_code:
                            continue
                        if product_line == 'hhp' and 'tv' in sec_code and 'hhp' not in sec_code:
                            continue
                        if product_line not in ['market', 'all'] and 'market' in sec_code:
                            continue

                        cat_total = cat_result.get('total', 0)
                        cat_anomaly = cat_result.get('anomaly', 0)

                        total_checked += cat_total
                        total_anomalies += cat_anomaly

                        if cat_result.get('has_error'):
                            for reason in cat_result.get('errors') or ['query_failed']:
                                results['checks'].append(_error_check('카테고리별 특성', cat_result.get('section_name', sec_code), error=reason))
                        if cat_result.get('has_error') and not cat_result.get('rules'):
                            continue
                        results['checks'].append({
                            'category': '카테고리별 특성',
                            'name': cat_result.get('section_name', sec_code),
                            'description': cat_result.get('description', ''),
                            'checked': cat_total,
                            'passed': cat_total - cat_anomaly,
                            'failed': cat_anomaly,
                            'status': get_status(cat_anomaly, cat_total)
                        })
                except Exception as e:
                    log_error(e)
                    results['checks'].append(_error_check('카테고리별 특성', '데이터 로딩 실패', error=dashboard_error_reason(e)))

            if (
                run_market
                and product_line in ['market', 'all']
                and 'market_comp_product' not in DISABLED_SOURCE_TABLES
            ):
                with dx_connection() as (market_conn, market_cursor):
                    first_day_of_month = target_date.replace(day=1)
                    month_start = first_day_of_month.strftime('%Y-%m-%d')
                    if target_date.month == 12:
                        month_end_date = target_date.replace(year=target_date.year + 1, month=1, day=1) - timedelta(days=1)
                    else:
                        month_end_date = target_date.replace(month=target_date.month + 1, day=1) - timedelta(days=1)
                    month_end = month_end_date.strftime('%Y-%m-%d')

                    comp_product_total = 0
                    comp_product_cross_anomaly = 0
                    comp_product_batch_id = None
                    comp_product_error = None
                    try:
                        market_cursor.execute("""
                            SELECT batch_id, MAX(created_at) as last_run
                            FROM market_comp_product
                            WHERE batch_id IS NOT NULL
                              AND created_at >= %s AND created_at < %s::date + INTERVAL '1 day'
                            GROUP BY batch_id
                            ORDER BY last_run DESC
                            LIMIT 1
                        """, (month_start, month_end))
                        batch_row = market_cursor.fetchone()
                        comp_product_batch_id = batch_row[0] if batch_row else None

                        if comp_product_batch_id:
                            market_cursor.execute("""
                                SELECT COUNT(*) FROM market_comp_product
                                WHERE batch_id = %s
                            """, (comp_product_batch_id,))
                            comp_product_total = market_cursor.fetchone()[0] or 0
                            market_cursor.execute("""
                                SELECT COUNT(*) FROM market_comp_product
                                WHERE batch_id = %s
                                AND LOWER(samsung_series_name) LIKE '%%' || LOWER(comp_brand) || '%%'
                            """, (comp_product_batch_id,))
                            comp_product_cross_anomaly = market_cursor.fetchone()[0] or 0
                    except Exception as e:
                        log_error(e)
                        comp_product_error = dashboard_error_reason(e)

                    total_anomalies += comp_product_cross_anomaly

                    results['checks'].append({
                        'category': '크로스 필드 검증',
                        'name': 'Comp Product 자사/경쟁사 구분',
                        'description': 'samsung_series_name에 comp_brand가 포함된 논리 오류',
                        'checked': comp_product_total,
                        'passed': comp_product_total - comp_product_cross_anomaly,
                        'failed': comp_product_cross_anomaly,
                        **({'error': comp_product_error} if comp_product_error else {}),
                        'status': 'ERROR' if comp_product_error else get_status(comp_product_cross_anomaly, comp_product_total)
                    })

    except Exception as e:
        results['error'] = log_error(e) or '데이터 로딩 실패'
        categories = {'time_series': '시계열 이상치', 'cross_field': '크로스 필드 검증', 'category_spec': '카테고리별 특성'}
        for key, category in categories.items():
            if not section or section == key:
                results['checks'].append(_error_check(category, '데이터 로딩 실패', error=dashboard_error_reason(e)))

    successful_checks = [check for check in results['checks'] if check.get('status') != 'ERROR']
    summary_checked = sum(check.get('checked', 0) for check in successful_checks)
    summary_failed = sum(check.get('failed', 0) for check in successful_checks)
    summary_review_needed = sum(check.get('review_needed', 0) for check in successful_checks)
    summary_passed = sum(
        check.get('passed', check.get('checked', 0) - check.get('failed', 0))
        for check in successful_checks
    )

    results['summary'] = {
        'total_checked': summary_checked,
        'passed': summary_passed,
        'failed': summary_failed,
        'review_needed': summary_review_needed,
        'pass_rate': round((summary_passed / summary_checked * 100), 2) if summary_checked > 0 else 0,
        **({'partial': True} if len(successful_checks) != len(results['checks']) else {}),
        'status': ('PARTIAL' if successful_checks else 'ERROR') if len(successful_checks) != len(results['checks']) else (
            ('WARNING' if summary_failed < summary_checked * 0.05 else 'CRITICAL')
            if summary_failed else 'REVIEW_NEEDED' if summary_review_needed else 'OK'
        )
    }

    return JsonResponse(results)
