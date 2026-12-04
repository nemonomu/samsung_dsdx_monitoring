"""
Layer 1 Dashboard Services: 통계 오케스트레이션 비즈니스 로직
"""

import logging
from apps.common.query_profile import submit_profiled
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from django.conf import settings
from apps.common.db import dx_connection
from apps.common.response import log_error
from apps.common.dx_schedules import load_collection_schedules, is_target_date as check_target_date
from apps.common.monitoring_cache import monitoring_cached_value
from apps.common.monitoring_exclusions import DISABLED_CHECK_TYPES
from apps.dx.dx_layer1.common.retail_batches import add_batch_counts, RETAIL_CHECK_TYPES
from apps.dx.dx_layer1.common.collection_progress import apply_progress
from apps.dx.dx_layer1.common.retail_verification import apply_verification_status
from apps.dx.dx_layer1.dashboard.country_revisions import CountryRevisions

from apps.dx.dx_layer1.retail import retail_services as retail_svc
from apps.dx.dx_layer1.sentiment import sentiment_services as sentiment_svc
from apps.dx.dx_layer1.youtube import youtube_services as youtube_svc
from apps.dx.dx_layer1.event_master import services as event_master_svc
from apps.dx.dx_layer1.siel_retail import siel_retail_services as siel_retail_svc
from apps.dx.dx_layer1.seib_retail import seib_retail_services as seib_retail_svc
from apps.dx.dx_layer1.seuk_retail import seuk_retail_services as seuk_retail_svc
from apps.dx.dx_layer1.sem_retail import sem_retail_services as sem_retail_svc
from apps.dx.dx_layer1.seg_retail import seg_retail_services as seg_retail_svc
from apps.dx.dx_layer1.seda_retail import seda_retail_services as seda_retail_svc
from apps.dx.dx_layer1.tse_retail import tse_retail_services as tse_retail_svc
from apps.dx.dx_layer1.market_trend import market_trend_services as market_trend_svc
from apps.dx.dx_layer1.market_demand import market_demand_services as market_demand_svc
from apps.dx.dx_layer1.market_competitor import market_competitor_services as market_competitor_svc
from apps.dx.dx_layer1.market_competitor_event import market_competitor_event_services as market_competitor_event_svc
from apps.dx.dx_layer1.market_promotion import market_promotion_services as market_promotion_svc
from apps.dx.dx_layer1.macro.macro_services import (
    macro_capital_stock_svc, macro_net_interest_svc, macro_potential_gdp_svc,
    macro_gdp_ppp_nominal_svc, macro_gdp_ppp_real_svc, macro_disposable_income_real_svc,
    macro_cpi_svc, macro_disposable_income_nominal_svc, macro_household_debt_svc, macro_rpi_svc,
)


EXPECTED_PER_RETAILER = 300
OK_THRESHOLD = 200
logger = logging.getLogger(__name__)

_SERVICE_MAP = {
    'retail': retail_svc,
    'sentiment': sentiment_svc,
    'youtube': youtube_svc,
    'siel_retail': siel_retail_svc,
    'sem_retail': sem_retail_svc,
    'seib_retail': seib_retail_svc,
    'seuk_retail': seuk_retail_svc,
    'seg_retail': seg_retail_svc,
    'seda_retail': seda_retail_svc,
    'tse_retail': tse_retail_svc,
    'market_trend': market_trend_svc,
    'market_demand': market_demand_svc,
    'market_competitor': market_competitor_svc,
    'market_competitor_event': market_competitor_event_svc,
    'market_promotion': market_promotion_svc,
    'macro_capital_stock': macro_capital_stock_svc,
    'macro_net_interest': macro_net_interest_svc,
    'macro_potential_gdp': macro_potential_gdp_svc,
    'macro_gdp_ppp_nominal': macro_gdp_ppp_nominal_svc,
    'macro_gdp_ppp_real': macro_gdp_ppp_real_svc,
    'macro_disposable_income_real': macro_disposable_income_real_svc,
    'macro_cpi': macro_cpi_svc,
    'macro_disposable_income_nominal': macro_disposable_income_nominal_svc,
    'macro_household_debt': macro_household_debt_svc,
    'macro_rpi': macro_rpi_svc,
}

_YOUTUBE_SAVEPOINT = 'layer1_youtube_monitoring'
_SIEL_RETAIL_SAVEPOINT = 'layer1_siel_retail_monitoring'
_SEM_RETAIL_SAVEPOINT = 'layer1_sem_retail_monitoring'
_SEDA_RETAIL_SAVEPOINT = 'layer1_seda_retail_monitoring'
_TSE_RETAIL_SAVEPOINT = 'layer1_tse_retail_monitoring'
_TSE_KST = timezone(timedelta(hours=9))
_DISPLAY_CHECK_PRIORITY = {
    'retail': 0,
    'seda_retail': 1,
    'siel_retail': 2,
    'seg_retail': 3,
    'sem_retail': 4,
    'tse_retail': 5,
    'seib_retail': 5.5,
    'seuk_retail': 5.6,
    'youtube': 6,
}


def _sort_checks_for_display(checks):
    """Order primary daily cards without changing service execution order."""
    return [
        check
        for _index, check in sorted(
            enumerate(checks),
            key=lambda item: (
                0,
                _DISPLAY_CHECK_PRIORITY[item[1].get('check_type')],
            ) if item[1].get('check_type') in _DISPLAY_CHECK_PRIORITY else (
                1,
                item[0],
            ),
        )
    ]


def _get_tse_kst_now():
    """Return an explicit KST clock for TSE collection-phase decisions."""
    return datetime.now(_TSE_KST)


def _get_siel_kst_now():
    """Return an explicit KST clock for SIEL collection-phase decisions."""
    return datetime.now(_TSE_KST)


def _get_sem_kst_now():
    return datetime.now(_TSE_KST)


def _get_seda_kst_now():
    return datetime.now(_TSE_KST)


def _rollback_youtube_savepoint(cursor):
    cursor.execute(f'ROLLBACK TO SAVEPOINT {_YOUTUBE_SAVEPOINT}')
    cursor.execute(f'RELEASE SAVEPOINT {_YOUTUBE_SAVEPOINT}')


def _get_youtube_stats_isolated(cursor, svc, target_date, now):
    """YouTube 조회 실패가 다른 Layer1 수집 결과를 무효화하지 않게 한다."""
    cursor.execute(f'SAVEPOINT {_YOUTUBE_SAVEPOINT}')
    try:
        svc_result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(svc_result, dict) or not isinstance(
            svc_result.get('check'), dict
        ):
            _rollback_youtube_savepoint(cursor)
            return None
    except Exception as exc:
        _rollback_youtube_savepoint(cursor)
        log_error(exc)
        return None

    cursor.execute(f'RELEASE SAVEPOINT {_YOUTUBE_SAVEPOINT}')
    return svc_result


def _rollback_tse_retail_savepoint(cursor):
    cursor.execute(f'ROLLBACK TO SAVEPOINT {_TSE_RETAIL_SAVEPOINT}')
    cursor.execute(f'RELEASE SAVEPOINT {_TSE_RETAIL_SAVEPOINT}')


def _get_tse_retail_stats_isolated(cursor, svc, target_date, now):
    """Keep a TSE query failure from invalidating existing Layer 1 results."""
    cursor.execute(f'SAVEPOINT {_TSE_RETAIL_SAVEPOINT}')
    try:
        svc_result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(svc_result, dict) or not isinstance(
            svc_result.get('check'), dict
        ):
            _rollback_tse_retail_savepoint(cursor)
            return None
    except Exception as exc:
        _rollback_tse_retail_savepoint(cursor)
        log_error(exc)
        return None

    cursor.execute(f'RELEASE SAVEPOINT {_TSE_RETAIL_SAVEPOINT}')
    return svc_result


def _rollback_siel_retail_savepoint(cursor):
    cursor.execute(f'ROLLBACK TO SAVEPOINT {_SIEL_RETAIL_SAVEPOINT}')
    cursor.execute(f'RELEASE SAVEPOINT {_SIEL_RETAIL_SAVEPOINT}')


def _get_siel_retail_stats_isolated(cursor, svc, target_date, now):
    """Keep a SIEL query failure from invalidating other Layer 1 results."""
    cursor.execute(f'SAVEPOINT {_SIEL_RETAIL_SAVEPOINT}')
    try:
        svc_result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(svc_result, dict) or not isinstance(
            svc_result.get('check'), dict
        ):
            _rollback_siel_retail_savepoint(cursor)
            return None
    except Exception as exc:
        _rollback_siel_retail_savepoint(cursor)
        log_error(exc)
        return None

    cursor.execute(f'RELEASE SAVEPOINT {_SIEL_RETAIL_SAVEPOINT}')
    return svc_result


def _get_sem_retail_stats_isolated(cursor, svc, target_date, now):
    """Keep a SEM query failure from invalidating other Layer 1 results."""
    cursor.execute(f'SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
    try:
        svc_result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(svc_result, dict) or not isinstance(
            svc_result.get('check'), dict
        ):
            cursor.execute(f'ROLLBACK TO SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
            cursor.execute(f'RELEASE SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
            return None
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
        cursor.execute(f'RELEASE SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
        log_error(exc)
        return None
    cursor.execute(f'RELEASE SAVEPOINT {_SEM_RETAIL_SAVEPOINT}')
    return svc_result


def _get_retail_stats_isolated(cursor, svc, target_date, now, country):
    savepoint = f'layer1_{country.lower()}_retail_monitoring'
    cursor.execute(f'SAVEPOINT {savepoint}')
    try:
        result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(result, dict) or not isinstance(result.get('check'), dict):
            raise ValueError(f'Invalid {country} Layer1 response')
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
        cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
        log_error(exc)
        return None
    cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
    return result


def _get_seda_retail_stats_isolated(cursor, svc, target_date, now):
    cursor.execute(f'SAVEPOINT {_SEDA_RETAIL_SAVEPOINT}')
    try:
        result = svc.get_layer1_stats(cursor, target_date, now)
        if not isinstance(result, dict) or not isinstance(
            result.get('check'), dict
        ):
            raise ValueError('Invalid SEDA Layer1 response')
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {_SEDA_RETAIL_SAVEPOINT}')
        cursor.execute(f'RELEASE SAVEPOINT {_SEDA_RETAIL_SAVEPOINT}')
        log_error(exc)
        return None
    cursor.execute(f'RELEASE SAVEPOINT {_SEDA_RETAIL_SAVEPOINT}')
    return result


def _get_active_services(target_date=None):
    """스케줄 DB에서 활성 서비스 목록, daily 여부, target_date 여부를 동적으로 구성"""
    schedules = load_collection_schedules(required=True)
    seen = set()
    service_order = []
    daily_types = set()
    target_date_types = set()

    for s in schedules:
        ct = s['check_type']
        # 수집이 재개되면 공통 비활성화 목록에서 해당 check_type을 제거한다.
        if ct in DISABLED_CHECK_TYPES:
            continue
        if ct not in _SERVICE_MAP:
            continue
        if ct not in seen:
            seen.add(ct)
            service_order.append((ct, _SERVICE_MAP[ct]))
        if s['schedule_type'] == 'daily':
            daily_types.add(ct)
        if target_date and check_target_date(s, target_date):
            target_date_types.add(ct)

    # Monthly Event Master is versioned with its supplied country master;
    # it does not require a production schedule-table write to become visible.
    service_order.append(('event_master', event_master_svc))
    if target_date and target_date >= event_master_svc.first_monday(target_date):
        target_date_types.add('event_master')
    return service_order, daily_types, target_date_types


_DASHBOARD_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix='layer1-daily')
_DASHBOARD_GROUPS = (
    frozenset(('retail', 'tse_retail', 'market_competitor', 'market_competitor_event')),
    frozenset(('seda_retail', 'seg_retail', 'seuk_retail')),
)


def _read_periodic_dashboard_stats(target_date, services, refresh):
    order, _, targets = services
    identity = [str(target_date), [check_type for check_type, _ in order], sorted(targets)]
    return monitoring_cached_value(
        'layer1-periodic-dashboard', identity,
        lambda: _read_dashboard_stats(target_date, services=services), refresh=refresh, scope=(None, 1),
    )


def get_dashboard_stats(target_date, check_type_filter=None, *, parallel=False,
                        reuse_normal=False, refresh=False, dashboard_scope=None):
    if dashboard_scope is None and (not parallel or check_type_filter):
        return _read_dashboard_stats(target_date, check_type_filter)
    order, daily, targets = _get_active_services(target_date)
    if dashboard_scope:
        order = [check for check in order if (check[0] in daily) == (dashboard_scope == 'daily')]
        if check_type_filter:
            order = [check for check in order if check[0] == check_type_filter]
    if not parallel or check_type_filter:
        return _read_dashboard_stats(target_date, services=(order, daily, targets))
    groups = [[], [], []]
    periodic = []
    first, second = _DASHBOARD_GROUPS
    for check in order:
        check_type = check[0]
        if reuse_normal and check_type not in daily and check_type not in RETAIL_CHECK_TYPES and check_type not in first:
            periodic.append(check)
        else:
            groups[0 if check_type in first else 1 if check_type in second else 2].append(check)
    pending = [submit_profiled(_DASHBOARD_POOL, _read_dashboard_stats, target_date, services=(group, daily, targets),
                                      reuse_normal=reuse_normal, refresh=refresh)
               for group in groups if group]
    if periodic:
        pending.append(submit_profiled(_DASHBOARD_POOL,
            _read_periodic_dashboard_stats, target_date, (periodic, daily, targets), refresh,
        ))
    if not pending:
        return _read_dashboard_stats(target_date, services=(order, daily, targets))
    parts = [task.result() for task in pending]
    result = parts[0]
    order_index = {check_type: index for index, (check_type, _) in enumerate(order)}
    checks = [check for part in parts for check in part['checks']]
    checks.sort(key=lambda check: order_index.get(check['check_type'], len(order)))
    result['checks'] = _sort_checks_for_display(checks)
    result['failed_items'] = [item for part in parts for item in part['failed_items']]
    error = next((part['error'] for part in parts if 'error' in part), None)
    result['summary'] = _dashboard_summary(result['checks'])
    if error:
        result['error'] = error
        result['summary']['status'] = 'ERROR'
    return result


def _dashboard_summary(checks):
    targets = [check['status'] for check in checks if check.get('is_target_date', False)]
    completed = [status for status in targets if status not in ('PENDING', 'COLLECTING', 'ANALYZING', 'VERIFYING')]
    passed = completed.count('OK')
    failed = completed.count('CRITICAL') + completed.count('ERROR')
    return {'total_checked': len(targets), 'total_completed': len(completed),
            'passed': passed, 'failed': failed,
            'pass_rate': round(passed / len(targets) * 100, 1) if targets else 0,
            'status': 'ERROR' if 'ERROR' in completed else 'CRITICAL' if failed else 'REVIEW' if 'REVIEW' in completed else 'OK'}


def _failed_check(check_type, name, expected, target_date):
    return {
        'check': {'name': name, 'check_type': check_type, 'status': 'ERROR', 'categories': []},
        'failed_items': [{'source': name, 'error_type': '조회 오류', 'expected': expected,
                          'actual': 0, 'timestamp': str(target_date)}],
    }


def _read_dashboard_stats(target_date, check_type_filter=None, *, services=None,
                          reuse_normal=False, refresh=False):
    """Layer 1 statistics orchestration for active configured services."""
    now = datetime.now()
    siel_now = _get_siel_kst_now()
    sem_now = _get_sem_kst_now()
    seda_now = _get_seda_kst_now()
    tse_now = _get_tse_kst_now()
    today = now.date()

    results = {
        'timestamp': now.isoformat(),
        'target_date': str(target_date),
        'today': str(today),
        'layer': 1,
        'name': '기본 통계 검수',
        'checks': [],
        'failed_items': [],
        'thresholds': {
            'expected': EXPECTED_PER_RETAILER,
            'ok': OK_THRESHOLD,
            'description': f'정상: {OK_THRESHOLD}건 이상 | 위험: {OK_THRESHOLD}건 미만'
        },
        'summary': {
            'total_checked': 0,
            'passed': 0,
            'failed': 0,
            'pass_rate': 0,
            'status': 'OK'
        }
    }

    if services is not None and not services[0]:
        results['summary'] = _dashboard_summary([])
        return results

    try:
        with dx_connection() as (conn, cursor):
            service_order, daily_types, target_date_types = services or _get_active_services(target_date)
            revisions = None
            if (target_date and reuse_normal and getattr(settings, 'MONITORING_CACHE_ENABLED', True)
                    and any(check_type in RETAIL_CHECK_TYPES for check_type, _ in service_order)):
                try:
                    revisions = CountryRevisions(cursor, target_date, tse_now, refresh)
                except OSError:
                    logger.warning('Layer 1 country cache unavailable', exc_info=True)
                if revisions:
                    cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            comp_batch_id = None

            for check_type, svc in service_order:
                if check_type_filter and check_type_filter != check_type:
                    continue
                check_revisions = revisions if check_type in RETAIL_CHECK_TYPES else None
                retail_country = None
                if check_type in RETAIL_CHECK_TYPES:
                    retail_country = 'SEA' if check_type == 'retail' else check_type.split('_', 1)[0].upper()
                if check_revisions:
                    saved = check_revisions.get(check_type)
                    if saved is not None:
                        cached = {'check': saved}
                        apply_progress(cursor, retail_country, cached, target_date, tse_now, defer=True)
                        apply_verification_status(saved)
                        saved['display_group'] = 'daily' if check_type in daily_types else 'periodic'
                        saved['is_target_date'] = check_type in target_date_types
                        results['checks'].append(saved)
                        continue

                if check_type == 'retail':
                    svc_result = _get_retail_stats_isolated(cursor, svc, target_date, now, 'SEA')
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'SEA Retail', 'SEA 국가 수집 데이터', target_date)
                elif check_type == 'youtube':
                    svc_result = _get_youtube_stats_isolated(
                        cursor, svc, target_date, now
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'Consumer (YouTube)', '국가 수집 데이터', target_date)
                elif check_type == 'siel_retail':
                    svc_result = _get_siel_retail_stats_isolated(
                        cursor, svc, target_date, siel_now
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'SIEL Retail', 'SIEL 국가 수집 데이터', target_date)
                elif check_type == 'tse_retail':
                    svc_result = _get_tse_retail_stats_isolated(
                        cursor, svc, target_date, tse_now
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'TSE Retail', 'TSE 국가 수집 데이터', target_date)
                elif check_type == 'sem_retail':
                    svc_result = _get_sem_retail_stats_isolated(
                        cursor, svc, target_date, sem_now
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'SEM Retail', 'SEM 멕시코 Liverpool 수집 데이터', target_date)
                elif check_type == 'seg_retail':
                    svc_result = _get_retail_stats_isolated(
                        cursor, svc, target_date, datetime.now(_TSE_KST), 'SEG',
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'SEG Retail', 'SEG 국가 수집 데이터', target_date)
                elif check_type == 'seda_retail':
                    svc_result = _get_seda_retail_stats_isolated(
                        cursor, svc, target_date, seda_now,
                    )
                    if svc_result is None:
                        svc_result = _failed_check(check_type, 'SEDA Retail', 'SEDA 브라질 수집 데이터', target_date)
                elif check_type == 'seib_retail':
                    cursor.execute('SAVEPOINT layer1_seib')
                    try:
                        svc_result = svc.get_layer1_stats(cursor, target_date, datetime.now(_TSE_KST))
                    except Exception as exc:
                        cursor.execute('ROLLBACK TO SAVEPOINT layer1_seib')
                        log_error(exc)
                        svc_result = {'check': {'name': 'SEIB Retail', 'check_type': 'seib_retail',
                                               'status': 'ERROR', 'categories': []}, 'failed_items': []}
                    finally:
                        cursor.execute('RELEASE SAVEPOINT layer1_seib')
                elif check_type == 'seuk_retail':
                    cursor.execute('SAVEPOINT layer1_seuk')
                    try:
                        svc_result = svc.get_layer1_stats(cursor, target_date, datetime.now(_TSE_KST))
                    except Exception as exc:
                        cursor.execute('ROLLBACK TO SAVEPOINT layer1_seuk')
                        log_error(exc)
                        svc_result = {'check': {'name': 'SEUK Retail', 'check_type': 'seuk_retail',
                                               'status': 'ERROR', 'categories': []}, 'failed_items': []}
                    finally:
                        cursor.execute('RELEASE SAVEPOINT layer1_seuk')
                elif check_type == 'event_master':
                    svc_result = svc.get_layer1_stats(cursor, target_date, datetime.now(_TSE_KST))
                elif check_type == 'market_competitor_event':
                    svc_result = svc.get_layer1_stats(cursor, target_date, now, comp_batch_id=comp_batch_id)
                else:
                    svc_result = svc.get_layer1_stats(cursor, target_date, now)

                if check_type == 'market_competitor' and 'comp_batch_id' in svc_result:
                    comp_batch_id = svc_result['comp_batch_id']

                check_data = svc_result['check']
                if retail_country:
                    apply_progress(cursor, retail_country, svc_result, target_date, tse_now, defer=True)
                apply_verification_status(check_data)
                try:
                    add_batch_counts(cursor, check_data, target_date)
                except Exception as exc:
                    log_error(exc)
                    check_data['batch_count_error'] = True
                check_data['display_group'] = 'daily' if check_type in daily_types else 'periodic'
                check_data['is_target_date'] = check_type in target_date_types
                results['checks'].append(check_data)
                failed_items = svc_result.get('failed_items', [])
                results['failed_items'].extend(failed_items)
                if check_revisions:
                    check_revisions.store(check_data, failed_items)

        results['checks'] = _sort_checks_for_display(results['checks'])

        if not check_type_filter or any(check['status'] == 'ERROR' for check in results['checks']):
            results['summary'] = _dashboard_summary(results['checks'])

    except Exception as e:
        results['error'] = log_error(e)
        results['summary']['status'] = 'ERROR'

    return results
