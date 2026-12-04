"""Layer 2 format checks for SEIB retail."""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.seib_retail import (
    CARREFOUR, FIRST_SOURCE_DATE, RETAILER, SEIB_MONITORING_SOURCES, SEIB_SOURCE_CONFIG,
    is_carrefour_tv, product_line_for, retailer_start_date, seib_retailer_key,
)
from apps.common.source_dates import source_date_value
from apps.dx.dx_layer2 import seib_null_validation


_INTEGER = re.compile(r'^(?:0|[1-9]\d*)$')
_POSITIVE = re.compile(r'^[1-9]\d*$')
_RATING = re.compile(r'^(?:[0-4](?:\.\d)?|5(?:\.0)?)$')
_EURO = re.compile(r'^(?:0|[1-9]\d{0,2}(?:\.\d{3})+|[1-9]\d{0,2}),\d{2} €$')
_PERCENT = re.compile(r'^(?:0|[1-9]\d?|100)%$')
_WEEK = re.compile(r'^[Ww](?:[1-9]|[1-4]\d|5[0-3])$')
_URL = re.compile(r'^https://(?:www\.)?mediamarkt\.es/es/product/\S+$', re.I)
_SCREEN = re.compile(r'^\d+(?:[.,]\d+)? inches$', re.I)
_REF_CAPACITY = re.compile(r'^\d+(?:[.,]\d+)?\s*[Ll]$')
_LDY_CAPACITY = re.compile(r'^\d+(?:[.,]\d+)?\s*kg$', re.I)
_WASHER_CAPACITY = re.compile(
    r'^\d+(?:[.,]\d+)?\s*kg(?:,\s*\d+(?:[.,]\d+)?\s*kg)?$', re.I,
)
_REF_TYPES = frozenset({
    'Freezer-on-Bottom(Bottom Mount)', 'Single Door', 'Upright Freezer',
    'Mini Fridge', 'Freezer-on-Top(Top Mount)', 'Side-by-Side',
})
_LOADING_TYPES = frozenset({'Front Load', 'Top Load'})
_TIMESTAMP = re.compile(
    r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$',
)
_CARREFOUR_ITEM = re.compile(r'[A-Za-z0-9_-]+')
_CARREFOUR_URL = re.compile(
    r'https://(?:www\.)?carrefour\.es/(?:[^/?#\s]+/)*[A-Za-z0-9_-]+/p/?(?:[?#]\S*)?', re.I,
)
_CARREFOUR_WEEK = re.compile(r'W(?:0[1-9]|[1-4][0-9]|5[0-3])')
_CARREFOUR_RATING = re.compile(r'(?:[0-4](?:\.[0-9]{1,6})?|5(?:\.0{1,6})?)')
_CARREFOUR_PERCENT = re.compile(r'(?:(?:0|[1-9][0-9]?)(?:\.[0-9]+)?|100(?:\.0+)?)%')


def _valid_datetime(value):
    if not _TIMESTAMP.fullmatch(str(value).strip()):
        return False
    try:
        datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    return True


_COMMON_RULES = {
    'country': (lambda value: str(value).strip().upper() == 'SEIB', 'SEIB'),
    'account_name': (lambda value: str(value).strip().casefold() == 'mediamarkt', 'MediaMarkt'),
    'item': (lambda value: bool(_POSITIVE.fullmatch(str(value).strip())), '1 이상의 정수'),
    'product_url': (lambda value: bool(_URL.fullmatch(str(value).strip())), 'https://www.mediamarkt.es/es/product/...'),
    'crawl_datetime': (_valid_datetime, '2026-10-18T01:09:37+09:00'),
    'calendar_week': (lambda value: bool(_WEEK.fullmatch(str(value).strip())), 'W1~W53'),
    'count_of_reviews': (lambda value: bool(_INTEGER.fullmatch(str(value).strip())), '0 이상의 정수'),
    'count_of_star_ratings': (lambda value: bool(_INTEGER.fullmatch(str(value).strip())), '0 이상의 정수'),
    'star_rating': (lambda value: bool(_RATING.fullmatch(str(value).strip())), '0~5, 소수 첫째 자리'),
    'final_sku_price': (lambda value: bool(_EURO.fullmatch(str(value).strip())), '2.070,00 €'),
    'original_sku_price': (lambda value: bool(_EURO.fullmatch(str(value).strip())), '2.070,00 €'),
    'savings': (lambda value: bool(_PERCENT.fullmatch(str(value).strip())), '0%~100%'),
    'main_rank': (lambda value: bool(_POSITIVE.fullmatch(str(value).strip())), '1 이상의 정수'),
    'bsr_rank': (lambda value: bool(_POSITIVE.fullmatch(str(value).strip())), '1 이상의 정수'),
}
_EXTRA_RULES = {
    'tv': {'screen_size': (lambda value: bool(_SCREEN.fullmatch(str(value).strip())), '65 inches')},
    'ref': {
        'ref_capacity': (lambda value: bool(_REF_CAPACITY.fullmatch(str(value).strip())), '231 L'),
        'ref_refrigerator_type': (lambda value: str(value).strip() in _REF_TYPES, 'Single Door / Side-by-Side 등 6개 유형'),
    },
    'ldy': {
        'capacity': (lambda value: bool(_WASHER_CAPACITY.fullmatch(str(value).strip())), '8 kg / 10.5kg, 6kg'),
        'loading_type': (lambda value: str(value).strip() in _LOADING_TYPES, 'Front Load / Top Load'),
    },
    'ldy_dryer': {
        'capacity': (lambda value: bool(_LDY_CAPACITY.fullmatch(str(value).strip())), '8 kg'),
        'loading_type': (lambda value: str(value).strip() in _LOADING_TYPES, 'Front Load / Top Load'),
    },
}
_CARREFOUR_RULES = {
    'account_name': (lambda value: seib_retailer_key(value) == 'carrefour', 'Carrefour'),
    'item': (lambda value: bool(_CARREFOUR_ITEM.fullmatch(str(value).strip())), 'VC4A-33666189'),
    'product_url': (lambda value: bool(_CARREFOUR_URL.fullmatch(str(value).strip())), 'https://www.carrefour.es/televisor/VC4A-33666189/p'),
    'calendar_week': (lambda value: bool(_CARREFOUR_WEEK.fullmatch(str(value).strip())), 'W01 / W48'),
    'star_rating': (lambda value: bool(_CARREFOUR_RATING.fullmatch(str(value).strip())), '0~5 (예시 4.375)'),
    'savings': (lambda value: bool(_CARREFOUR_PERCENT.fullmatch(str(value).strip())
                                   or _EURO.fullmatch(str(value).strip())), '12.5% / 20,00 €'),
}


def format_rules(product_line, retailer=RETAILER):
    source = SEIB_SOURCE_CONFIG[product_line]
    rules = {**_COMMON_RULES, **_EXTRA_RULES[source['product_key']]}
    if is_carrefour_tv(product_line, retailer):
        rules.update(_CARREFOUR_RULES)
    return rules


def get_format_columns(product_line, retailer=RETAILER):
    return tuple(format_rules(product_line, retailer))


def get_format_editable_columns(product_line, retailer=RETAILER):
    excluded = {'crawl_datetime', 'main_rank', 'bsr_rank'}
    if is_carrefour_tv(product_line, retailer):
        excluded.update(('account_name', 'item'))
    return tuple(field for field in get_format_columns(product_line, retailer) if field not in excluded)


def _retailer(product_line, value):
    if is_carrefour_tv(product_line, value):
        return CARREFOUR
    return RETAILER if seib_retailer_key(value) == seib_retailer_key(RETAILER) else None


def get_format_rule_details(product_line, retailer=RETAILER):
    key = product_line_for(product_line)
    if key is None or not _retailer(key, retailer):
        return []
    return [{'field': field, 'description': f'{field} 값 형식', 'pattern': pattern}
            for field, (_validator, pattern) in format_rules(key, retailer).items()]


def evaluate_format(row, product_line, retailer=RETAILER):
    return [field for field, (validator, _pattern) in format_rules(product_line, retailer).items()
            if row.get(field) is not None and str(row[field]).strip()
            and not validator(row[field])]


def _serialize(row, product_line, retailer):
    result = dict(row)
    result['_source_date'] = source_date_value(row.get('crawl_datetime'))
    result['error_fields'] = evaluate_format(row, product_line, retailer)
    result['error_field'] = ', '.join(result['error_fields'])
    return result


def _normal_reviews(cursor, inspection_date, source):
    cursor.execute("""
        SELECT record_id, column_name, memo, created_id, created_at, reason
        FROM monitoring_corrections
        WHERE table_name = %s AND crawl_date = %s
          AND correction_type = 'format_check' AND status = 'normal'
    """, (source['table_name'], str(inspection_date)))
    return {f'{r[0]}_{r[1]}': {
        'memo': r[2], 'created_id': r[3],
        'created_at': r[4].isoformat() if hasattr(r[4], 'isoformat') else str(r[4] or ''),
        'reason': r[5],
    } for r in cursor.fetchall()}


def append_format_stats(cursor, target_date, validation, category=None):
    if date.fromisoformat(str(target_date)[:10]) < FIRST_SOURCE_DATE:
        return 0
    total = 0
    for key, source in SEIB_MONITORING_SOURCES.items():
        if category and category != source['section_code']:
            continue
        mapping = resolve_monitoring_date(target_date, 'SEIB', key)
        normal = None
        retailers = []
        for name in filter(None, (_retailer(key, candidate) for candidate in source['retailers'])):
            if mapping['source_date'] < str(retailer_start_date(source, name)):
                continue
            rows, _ = seib_null_validation.latest_rows(cursor, target_date, source, name)
            if normal is None:
                normal = _normal_reviews(cursor, mapping['inspection_date'], source)
            count = sum(f'{row["id"]}_{field}' not in normal
                        for row in rows for field in evaluate_format(row, key, name))
            retailers.append({'retailer': name, 'total': len(rows), 'issue_count': count,
                              'status': 'PENDING' if not rows else 'CRITICAL' if count else 'OK',
                              **({'validation_label': '미수집'} if name == CARREFOUR and not rows else {})})
        checked = sum(row['total'] for row in retailers)
        issues = sum(row['issue_count'] for row in retailers)
        validation['tables'].append({
            'table': source['section_code'], 'table_name': source['display_name'],
            'total_checked': checked, 'total_issues': issues,
            'status': 'PENDING' if not checked else 'CRITICAL' if issues else 'OK',
            'retailers': retailers,
            **mapping,
        })
        total += issues
    return total


def format_detail(cursor, target_date, table, retailer=RETAILER, days=1, include_normal=False):
    key = product_line_for(table)
    retailer = _retailer(key, retailer) if key else None
    if not retailer:
        return {'results': [], 'column_names': [], 'actual_table': ''}
    source = SEIB_MONITORING_SOURCES[key]
    rows, mapping = seib_null_validation.latest_rows(cursor, target_date, source, retailer)
    normal = _normal_reviews(cursor, mapping['inspection_date'], source)
    current = [_serialize(row, key, retailer) for row in rows]
    counts = defaultdict(int)
    for row in current:
        row['error_fields'] = [field for field in row['error_fields']
                               if f'{row["id"]}_{field}' not in normal]
        row['error_field'] = ', '.join(row['error_fields'])
        for field in row['error_fields']:
            counts[field] += 1
    targets = [row for row in current if include_normal or row['error_fields']]
    history_days = min(max(int(days or 1), 1), 30)
    results = targets
    if history_days > 1 and targets:
        items = sorted({str(row['item']) for row in targets if row.get('item')})
        if items:
            source_day = date.fromisoformat(mapping['source_date'])
            history = seib_null_validation._history_rows(
                cursor, source, retailer, source_day - timedelta(days=history_days - 1),
                source_day, items,
            )
            if history:
                current_by_id = {row['id']: row for row in current}
                results = [current_by_id.get(row['id']) or _serialize(row, key, retailer) for row in history]
                shown_ids = {row['id'] for row in results}
                results.extend(row for row in targets if row['id'] not in shown_ids)
    columns = list(dict.fromkeys((
        'id', 'crawl_datetime', 'item', 'sku', 'retailer_sku_name',
        *get_format_columns(key, retailer), 'product_url',
    )))
    return {
        'date': mapping['inspection_date'], 'table': source['section_code'],
        'retailer': retailer, 'actual_table': source['table_name'],
        'query_retailer': retailer,
        'column_names': columns, 'select_cols': list(source['columns']),
        'editable_cols': list(get_format_editable_columns(key, retailer)),
        'validation_fields': list(get_format_columns(key, retailer)),
        'target_ids': [row['id'] for row in targets],
        'batch_id': rows[0].get('batch_id') if rows else None,
        'normal_reviews': normal, 'results': results,
        'field_counts': dict(counts), 'total_format_count': sum(counts.values()),
        'supports_day_history': True, 'history_days': history_days,
        'date_column': source['date_column'], 'readonly': False,
        **mapping,
    }
