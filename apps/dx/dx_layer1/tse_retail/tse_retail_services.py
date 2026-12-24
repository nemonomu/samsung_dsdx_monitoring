"""Layer 1 statistics for TSE TV, REF and LDY daily collection."""

from datetime import date, datetime, timedelta, timezone

from apps.dx.dx_layer1.common.retail_deadlines import daily_window, window_phase

from apps.common.retail_columns import get_tse_retailer_columns
from apps.common.tse_retail import (
    TSE_EXPECTED_COUNT,
    TSE_LOTUSS_CRITICAL_DEVIATION,
    TSE_LOTUSS_HISTORY_DAYS,
    TSE_LOTUSS_RETAILER,
    TSE_SOURCE_CONFIG,
    display_tse_retailer,
    get_tse_collection_phase,
    get_tse_count_status,
    is_tse_retailer_monitored,
)

from . import tse_retail_repositories as repo


_STATUS_BY_COUNT = {
    'ok': 'OK',
    'warning': 'WARNING',
    'critical': 'CRITICAL',
}
_STATUS_PRIORITY = {
    'OK': 0,
    'PENDING': 1,
    'COLLECTING': 2,
    'WARNING': 3,
    'CRITICAL': 4,
}
_TSE_KST = timezone(timedelta(hours=9))


def _get_kst_now():
    return datetime.now(_TSE_KST)


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _collection_phase(target_date, now):
    clock = now.replace(tzinfo=_TSE_KST) if now.tzinfo is None else now.astimezone(_TSE_KST)
    return window_phase(_as_date(target_date), clock, daily_window('TSE', 'homepro'))


def _status_for_count(actual_count, phase):
    if phase == 'pending':
        return 'PENDING'
    count_status = _STATUS_BY_COUNT[get_tse_count_status(actual_count)]
    if phase == 'collecting':
        return 'OK' if count_status == 'OK' else 'COLLECTING'
    return count_status


def _status_for_lotuss_main(main_count, phase, history_counts):
    """Classify Lotuss from its prior MAIN history, never from BSR.

    The baseline is the arithmetic mean of up to seven latest valid days
    before the target date.  On the first completed collection day, a
    positive current MAIN count becomes the initial baseline and is normal;
    no prior history and no current collection is critical.  Once any prior
    valid day exists, an absolute difference of exactly 20 rows is critical
    (not only a decrease).
    """
    baseline = (
        sum(history_counts) / len(history_counts)
        if history_counts
        else None
    )
    if phase == 'pending':
        return 'PENDING', baseline
    if baseline is None:
        current = int(main_count or 0)
        if current > 0:
            return 'OK', float(current)
        return ('COLLECTING', None) if phase == 'collecting' else ('CRITICAL', None)

    deviation = abs(int(main_count or 0) - baseline)
    status = 'CRITICAL' if deviation >= TSE_LOTUSS_CRITICAL_DEVIATION else 'OK'
    if phase == 'collecting' and status == 'CRITICAL':
        status = 'COLLECTING'
    return status, baseline


def _worst_status(statuses, default='PENDING'):
    return max(statuses, key=lambda item: _STATUS_PRIORITY[item]) if statuses else default


def _configured_retailers(product_line):
    """Return active configured retailers keyed case-insensitively."""
    retailers = {}
    for display_name, config in get_tse_retailer_columns(product_line).items():
        raw_name = config.get('retailer') or display_name
        key = str(raw_name).strip().lower()
        if key and is_tse_retailer_monitored(key):
            retailers[key] = display_tse_retailer(display_name or raw_name)
    return retailers


def _build_category(cursor, product_line, source, target_date, phase, other_phase):
    rows = repo.get_latest_batch_counts(cursor, product_line, target_date)
    configured = _configured_retailers(product_line)
    actual_by_retailer = {}

    for row in rows:
        raw_retailer = str(row.get('retailer') or '').strip()
        if not raw_retailer or not is_tse_retailer_monitored(raw_retailer):
            continue
        key = raw_retailer.lower()
        actual_by_retailer[key] = {
            'retailer': display_tse_retailer(raw_retailer),
            'batch_id': row.get('batch_id'),
            'actual_count': int(row.get('actual_count') or 0),
            'main_count': int(row.get('main_count') or 0),
            'bsr_count': int(row.get('bsr_count') or 0),
        }

    # Lotuss is an explicitly managed retailer. Its source rows may remain
    # after monitoring is disabled, so expose them only while active column
    # settings exist. Other unregistered retailers remain dynamic as before.
    if TSE_LOTUSS_RETAILER not in configured:
        actual_by_retailer.pop(TSE_LOTUSS_RETAILER, None)

    retailer_keys = sorted(
        set(configured) | set(actual_by_retailer),
        key=lambda value: (configured.get(value) or actual_by_retailer[value]['retailer']).lower(),
    )
    retailers = []
    for retailer_key in retailer_keys:
        data = actual_by_retailer.get(retailer_key, {})
        raw_count = int(data.get('actual_count') or 0)
        main_count = int(data.get('main_count') or 0)
        is_lotuss = retailer_key == TSE_LOTUSS_RETAILER
        retailer_phase = phase if retailer_key == 'homepro' else other_phase
        row_phase = 'complete' if retailer_phase == 'collecting' and raw_count > 0 else retailer_phase

        if is_lotuss:
            history_rows = repo.get_previous_main_counts(
                cursor,
                product_line,
                configured.get(retailer_key) or data.get('retailer') or 'Lotuss',
                target_date,
                limit=TSE_LOTUSS_HISTORY_DAYS,
            )
            history_counts = [
                int(item.get('main_count') or 0)
                for item in history_rows
                if int(item.get('main_count') or 0) > 0
            ][:TSE_LOTUSS_HISTORY_DAYS]
            status, baseline = _status_for_lotuss_main(
                main_count,
                row_phase,
                history_counts,
            )
            expected = round(baseline, 1) if baseline is not None else None
            actual = main_count
            rate = (
                round(actual / baseline * 100, 1)
                if baseline is not None and baseline > 0
                else None
            )
            deviation = (
                round(abs(actual - baseline), 1)
                if baseline is not None
                else None
            )
            status_basis = 'previous_main_average'
        else:
            history_counts = []
            expected = TSE_EXPECTED_COUNT
            actual = raw_count
            rate = round(actual / TSE_EXPECTED_COUNT * 100, 1)
            status = _status_for_count(actual, row_phase)
            deviation = None
            status_basis = 'fixed_count'

        retailers.append({
            'retailer': configured.get(retailer_key) or data['retailer'],
            'batch_id': data.get('batch_id'),
            'expected': expected,
            'actual': actual,
            'count': actual,
            'total': actual,
            'raw_count': raw_count,
            'main_count': main_count,
            'bsr_count': int(data.get('bsr_count') or 0),
            'bsr_applicable': not is_lotuss,
            'rate': rate,
            'status': status,
            'collection_phase': row_phase,
            'status_basis': status_basis,
            'history_day_count': len(history_counts),
            'allowed_deviation': (
                TSE_LOTUSS_CRITICAL_DEVIATION if is_lotuss else None
            ),
            'deviation': deviation,
        })

    actual_total = sum(item['actual'] for item in retailers)
    if retailers:
        expected_total = sum(
            item['expected'] for item in retailers
            if item['expected'] is not None
        )
    else:
        expected_total = TSE_EXPECTED_COUNT
    if retailers:
        category_status = _worst_status([item['status'] for item in retailers])
    else:
        category_status = _status_for_count(0, phase)

    return {
        'name': source['category'],
        'category': source['category'],
        'product_line': product_line,
        'table_name': source['table_name'],
        'expected': expected_total,
        'actual': actual_total,
        'total': actual_total,
        'rate': (
            round(actual_total / expected_total * 100, 1)
            if expected_total else 0
        ),
        'status': category_status,
        'retailers': retailers,
    }


def get_layer1_stats(cursor, target_date, now=None):
    """Return the independent TSE collection card for the Layer 1 dashboard."""
    current = now or _get_kst_now()
    current = current.replace(tzinfo=_TSE_KST) if current.tzinfo is None else current.astimezone(_TSE_KST)
    window = daily_window('TSE', 'homepro')
    phase = _collection_phase(target_date, current)
    other_phase = get_tse_collection_phase(current.time().replace(tzinfo=None)) if _as_date(target_date) == current.date() else phase
    categories = [
        _build_category(cursor, product_line, source, target_date, phase, other_phase)
        for product_line, source in TSE_SOURCE_CONFIG.items()
    ]

    failed_items = []
    if phase != 'pending':
        for category in categories:
            if category['retailers']:
                candidates = category['retailers']
            else:
                candidates = [{
                    'retailer': '',
                    'expected': category['expected'],
                    'actual': 0,
                    'status': category['status'],
                }]
            for retailer in candidates:
                if retailer['status'] not in ('WARNING', 'CRITICAL'):
                    continue
                source_name = f"TSE {category['category']}"
                if retailer.get('retailer'):
                    source_name += f" ({retailer['retailer']})"
                failed_items.append({
                    'source': source_name,
                    'error_type': (
                        '수집 건수 없음'
                        if (
                            retailer.get('status_basis') == 'previous_main_average'
                            and int(retailer.get('actual') or 0) == 0
                        )
                        else (
                            '최근 MAIN 평균 대비 수집 건수 차이'
                            if retailer.get('status_basis') == 'previous_main_average'
                            else '수집 건수 부족'
                        )
                    ),
                    'expected': retailer['expected'],
                    'actual': retailer['actual'],
                    'timestamp': str(target_date),
                })

    expected_total = sum(category['expected'] for category in categories)
    actual_total = sum(category['actual'] for category in categories)
    check = {
        'name': 'TSE Retail',
        'description': 'TSE 태국 TV/REF/LDY 일일 수집 현황',
        'check_type': 'tse_retail',
        'status': _worst_status([category['status'] for category in categories]),
        'phase': phase,
        'collection_window': f'KST {window[0]:%H:%M}~{window[1]:%H:%M}',
        'expected': expected_total,
        'actual': actual_total,
        'total': actual_total,
        'rate': round(actual_total / expected_total * 100, 1) if expected_total else 0,
        'categories': categories,
    }
    return {'check': check, 'failed_items': failed_items}
