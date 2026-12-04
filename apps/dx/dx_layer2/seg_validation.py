from apps.common.dx_performance import phase2_enabled
from apps.dx.dx_layer2.null_validation.projection import projection_for_request, selection_sql
"""Layer 2 NULL and duplicate validation for SEG Germany retail sources."""

from collections import defaultdict
from datetime import datetime, timedelta
import re
from apps.common import seg_tv_format
from . import seg_expert_format

from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.source_dates import source_date_sql
from apps.common.null_review_evidence import uses_new_policy
from apps.dx.dx_layer2.null_review_state import review_state, add_review_totals
from apps.dx.dx_layer2.seg_sources import (
    SEG_COUNTRY,
    SEG_SOURCE_CONFIG,
    get_seg_all_null_columns,
    get_seg_format_columns,
    get_seg_null_columns,
    get_seg_product_line,
    get_seg_table_columns,
    SEG_FORMAT_SOURCE_CONFIG, SEG_DUPLICATE_SOURCE_CONFIG, EXPERT_START_DATE, active_retailers,
    retailer_start_date,
    is_expert, page_scope, record_scope, country_scope,
)


_REVIEW_COLUMNS = (
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
)

_EURO_PRICE_PATTERN = re.compile(
    r'(?:0|[1-9]\d{0,2}(?:\.\d{3})*)'
    r'(?:,(?:\d{2}|–))?\s?€'
)
_NON_NEGATIVE_INTEGER_PATTERN = re.compile(
    r'(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)'
)
_POSITIVE_INTEGER_PATTERN = re.compile(r'[1-9]\d*')
_STAR_RATING_PATTERN = re.compile(r'(?:[0-4](?:\.\d)?|5(?:\.0)?)')
_SAVINGS_PATTERN = re.compile(r'-?\d+%')
_AMAZON_SAVINGS_PATTERN = re.compile(r'(?:[1-9][0-9]?|100)%')
_CALENDAR_WEEK_PATTERN = re.compile(r'w(?:[1-9]|[1-4]\d|5[0-3])')
_SCREEN_SIZE_PATTERN = re.compile(
    r'\d+(?:[.,]\d+)?(?:\s*(?:inches?|Zoll|Zentimeter|cm))?',
    re.IGNORECASE,
)
_REF_CAPACITY_PATTERN = re.compile(
    r'\d+(?:[.,]\d+)?\s*(?:L|Liter|Kubikfuß)', re.IGNORECASE
)
_LDY_CAPACITY_PATTERN = re.compile(
    r'\d+(?:[.,]\d+)?\s*kg', re.IGNORECASE
)
_LDY_LOADING_VALUES = {
    'mediamarkt': {'front load', 'top load'},
    'otto': {'front loader', 'top-loading'},
}
_REF_TYPE_VALUES = {
    'amazon': {
        'freezer-on-top', 'french door', 'fridge-freezer combination',
        'multi-door', 'no freezer compartment', 'side-by-side',
    },
    'mediamarkt': {
        'french door', 'fridge-freezer combination', 'side-by-side',
    },
    'otto': {
        'french door', 'fridge-freezer combination', 'multi door',
        'side by side',
    },
}
_REF_TYPE_ADDITIONAL_ALLOWED = {
    'freezer-on-top',
    'full-space refrigerator',
    'compact freezer-on-bottom',
    'compact without freezer compartment',
    'cross door',
    'full-size without freezer compartment',
    'internal freezer compartment',
    'kühlschrank mit gefrierfach',
    'refrigerator with chill compartment',
    'without freezer compartment',
    '无冷冻室',
}
_FINAL_PRICE_ALLOWED_TEXT = {
    'Höherer Preis als üblich',
    'Derzeit nicht verfügbar.',
    'Derzeit nicht auf Lager.',
}
_STAR_RATING_ALLOWED_TEXT = {'No customer reviews'}
_AMAZON_DISCOUNT_TYPE_VALUES = frozenset({
    'Limited Time Offer', 'Hot deal',
})
_AMAZON_DISCOUNT_COUNTDOWN_PATTERN = re.compile(
    r'Ends in [0-9]+:[0-5][0-9]:[0-5][0-9]'
)


def product_line_for(value):
    return get_seg_product_line(value)


def _mapping(target_date, source):
    return resolve_monitoring_date(target_date, SEG_COUNTRY, source['source_key'])


def _redirect_scope(source, retailer, alias='source'):
    if source.get('has_redirect') and str(retailer).strip().casefold() == 'amazon':
        return f' AND {alias}.redirect IS NOT TRUE'
    return ''


def _latest_rows(cursor, target_date, source, retailer, *, projection=None):
    mapping = _mapping(target_date, source)
    table_name = source['table_name']
    date_column = source['date_column']
    source_date = mapping['source_date']
    launch = retailer_start_date(source, retailer)
    if launch and source_date < str(launch):
        return [], {**mapping, 'batch_id': None}
    anchor_redirect = _redirect_scope(source, retailer, 'anchor')
    row_redirect = _redirect_scope(source, retailer, 'source')

    cursor.execute(f"""
        SELECT anchor.batch_id
        FROM {table_name} anchor
        WHERE {source_date_sql('anchor.' + date_column)} = %s
          AND {country_scope(source, 'anchor')}
          AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) = LOWER(%s)
          {page_scope(source, retailer, 'anchor', anchor=True)}
          {anchor_redirect}
        ORDER BY anchor.id DESC
        LIMIT 1
    """, (source_date, SEG_COUNTRY, retailer))
    anchor = cursor.fetchone()
    batch_id = anchor[0] if anchor else None
    mapping = {**mapping, 'batch_id': batch_id}
    if not anchor:
        return [], mapping
    if callable(projection):
        projection = projection()

    cursor.execute(f"""
        SELECT {selection_sql(projection)}
        FROM {table_name} source
        WHERE {source_date_sql('source.' + date_column)} = %s
          AND {country_scope(source)}
          AND LOWER(BTRIM(CAST(source.account_name AS TEXT))) = LOWER(%s)
          {page_scope(source, retailer)}
          AND source.batch_id IS NOT DISTINCT FROM %s
          {row_redirect}
        ORDER BY source.id
    """, (source_date, SEG_COUNTRY, retailer, batch_id))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()], mapping


def _history_rows(cursor, source, retailer, start_date, end_date, items,
                  include_missing_item=False):
    launch = retailer_start_date(source, retailer)
    if launch:
        start_date = max(str(start_date), str(launch))
        if str(end_date) < start_date:
            return []
    conditions = []
    item_params = []
    if items:
        placeholders = ', '.join(['%s'] * len(items))
        conditions.append(f'source.item IN ({placeholders})')
        item_params.extend(items)
    if include_missing_item:
        conditions.append(
            "(source.item IS NULL OR BTRIM(CAST(source.item AS TEXT)) = '')"
        )
    if not conditions:
        return []

    table_name = source['table_name']
    date_column = source['date_column']
    anchor_redirect = _redirect_scope(source, retailer, 'anchor')
    row_redirect = _redirect_scope(source, retailer, 'source')
    date_expression = source_date_sql('source.' + date_column)
    anchor_day = source_date_sql('anchor.' + date_column)
    cursor.execute(f"""
        WITH latest_batches AS (
            SELECT DISTINCT ON (
                       {anchor_day}
                   )
                   {anchor_day}
                       AS source_date,
                   anchor.batch_id,
                   anchor.id
            FROM {table_name} anchor
            WHERE {anchor_day} >= %s
              AND {anchor_day} <= %s
              AND {country_scope(source, 'anchor')}
              AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) = LOWER(%s)
              {page_scope(source, retailer, 'anchor', anchor=True)}
              {anchor_redirect}
            ORDER BY source_date, anchor.id DESC
        )
        SELECT source.*
        FROM {table_name} source
        JOIN latest_batches latest
          ON {date_expression} = latest.source_date
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
        WHERE {country_scope(source)}
          AND LOWER(BTRIM(CAST(source.account_name AS TEXT))) = LOWER(%s)
          {page_scope(source, retailer)}
          AND ({' OR '.join(conditions)})
          {row_redirect}
        ORDER BY source.item, {date_expression}, source.id
    """, (
        str(start_date), str(end_date), SEG_COUNTRY, retailer,
        SEG_COUNTRY, retailer, *item_params,
    ))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _missing(value):
    return value is None or str(value).strip() == ''


def evaluate_format_row(row, product_line, retailer):
    """Return SEG format errors for populated fields only."""
    if is_expert(retailer):
        return seg_expert_format.evaluate(row, get_seg_product_line(product_line))
    fields = set(get_seg_format_columns(product_line, retailer))
    retailer_key = str(retailer or '').strip().casefold()
    errors = seg_tv_format.evaluate(row, get_seg_product_line(product_line), retailer)

    def check_pattern(field, pattern, reason, allowed=()):
        value = row.get(field)
        if _missing(value):
            return
        text = str(value).strip()
        if text not in allowed and not pattern.fullmatch(text):
            errors[field] = reason

    discount_type = row.get('discount_type')
    if (
        'discount_type' in fields
        and retailer_key == 'amazon'
        and not _missing(discount_type)
        and str(discount_type).strip() not in _AMAZON_DISCOUNT_TYPE_VALUES
        and not _AMAZON_DISCOUNT_COUNTDOWN_PATTERN.fullmatch(str(discount_type).strip())
    ):
        errors['discount_type'] = (
            'discount_type은 Limited Time Offer, Hot deal 또는 Ends in 시간:분:초 형식이어야 합니다.'
        )

    if 'final_sku_price' in fields:
        allowed = (
            _FINAL_PRICE_ALLOWED_TEXT if retailer_key == 'amazon' else ()
        )
        check_pattern(
            'final_sku_price', _EURO_PRICE_PATTERN,
            '독일 유로 금액 또는 허용된 Amazon 가격 상태가 아닙니다.',
            allowed,
        )
    if 'original_sku_price' in fields:
        check_pattern(
            'original_sku_price', _EURO_PRICE_PATTERN,
            '독일 유로 금액 형식이 아닙니다.',
        )
    if 'savings' in fields:
        savings = row.get('savings')
        if not _missing(savings):
            savings_text = str(savings).strip()
            if (
                retailer_key == 'amazon'
                and not _AMAZON_SAVINGS_PATTERN.fullmatch(savings_text)
            ):
                errors['savings'] = '1%~100% 정수 할인율 형식이 아닙니다. 0%는 허용하지 않습니다.'
            elif (
                retailer_key != 'amazon'
                and not _SAVINGS_PATTERN.fullmatch(savings_text)
            ):
                errors['savings'] = '정수 퍼센트 형식이 아닙니다.'
    if 'star_rating' in fields:
        allowed = (
            _STAR_RATING_ALLOWED_TEXT if retailer_key == 'amazon' else ()
        )
        check_pattern(
            'star_rating', _STAR_RATING_PATTERN,
            '0~5 숫자 또는 허용된 리뷰 없음 상태가 아닙니다.',
            allowed,
        )
    for field in ('count_of_star_ratings', 'count_of_reviews'):
        if field in fields:
            check_pattern(
                field, _NON_NEGATIVE_INTEGER_PATTERN,
                '0 이상의 정수 형식이 아닙니다.',
            )
    for field in ('main_rank', 'bsr_rank'):
        if field in fields:
            check_pattern(
                field, _POSITIVE_INTEGER_PATTERN,
                '1 이상의 정수 형식이 아닙니다.',
            )
    if 'calendar_week' in fields:
        check_pattern(
            'calendar_week', _CALENDAR_WEEK_PATTERN,
            'w1~w53 형식이 아닙니다.',
        )
    if 'screen_size' in fields:
        check_pattern(
            'screen_size', _SCREEN_SIZE_PATTERN,
            '숫자와 허용된 화면 크기 단위 형식이 아닙니다.',
        )
    if 'ref_capacity' in fields:
        check_pattern(
            'ref_capacity', _REF_CAPACITY_PATTERN,
            '숫자와 L, Liter 또는 Kubikfuß 단위 형식이 아닙니다.',
        )
    capacity_column = 'capacity' if 'capacity' in fields else 'ldy_capacity'
    if capacity_column in fields:
        check_pattern(
            capacity_column, _LDY_CAPACITY_PATTERN,
            '숫자와 kg 단위 형식이 아닙니다.',
        )

    refrigerator_type = row.get('ref_refrigerator_type')
    if (
        'ref_refrigerator_type' in fields
        and not _missing(refrigerator_type)
        and str(refrigerator_type).strip().casefold()
        not in (
            _REF_TYPE_VALUES.get(retailer_key, set())
            | _REF_TYPE_ADDITIONAL_ALLOWED
        )
    ):
        errors['ref_refrigerator_type'] = (
            'CSV에서 확인된 리테일러별 냉장고 타입이 아닙니다.'
        )

    loading_column = 'loading_type' if 'loading_type' in fields else 'ldy_loading_type'
    loading_type = row.get(loading_column)
    if (
        loading_column in fields
        and not _missing(loading_type)
        and str(loading_type).strip().casefold()
        not in _LDY_LOADING_VALUES.get(retailer_key, set())
    ):
        errors[loading_column] = (
            'CSV에서 확인된 리테일러별 세탁기 타입이 아닙니다.'
        )
    return errors


def _serialize_format_row(row, product_line, retailer):
    record = {
        key: (str(value) if value is not None and key != 'id' else value)
        for key, value in row.items()
    }
    error_map = evaluate_format_row(row, product_line, retailer)
    record['error_fields'] = list(error_map)
    record['error_details'] = {
        field: {'rule': 'SEG 형식 검증', 'reason': reason}
        for field, reason in error_map.items()
    }
    return record


_FORMAT_RULE_DETAILS = {
    'discount_type': {
        'field': 'discount_type',
        'description': 'Amazon 할인 유형 허용값 (대소문자 구분)',
        'pattern': 'Limited Time Offer, Hot deal, Ends in 시간:분:초',
    },
    'final_sku_price': {
        'field': 'final_sku_price',
        'description': '독일 유로 금액 또는 허용된 Amazon 가격 상태',
        'pattern': (
            '1.099,00 € / 1.099,– € / Höherer Preis als üblich / '
            'Derzeit nicht verfügbar. / Derzeit nicht auf Lager.'
        ),
    },
    'original_sku_price': {
        'field': 'original_sku_price',
        'description': '값이 있으면 독일 유로 금액 형식',
        'pattern': '1.099,00 € / 1.099,– € / 1.099,00€',
    },
    'savings': {
        'field': 'savings', 'description': '값이 있으면 정수 할인율',
        'pattern': '-10% / 0%',
    },
    'star_rating': {
        'field': 'star_rating',
        'description': '0~5 숫자 또는 Amazon 리뷰 없음 상태',
        'pattern': '0 / 4.5 / 5.0 / No customer reviews',
    },
    'count_of_star_ratings': {
        'field': 'count_of_star_ratings',
        'description': '값이 있으면 0 이상의 정수',
        'pattern': '0 / 128 / 1,018',
    },
    'count_of_reviews': {
        'field': 'count_of_reviews',
        'description': '값이 있으면 0 이상의 정수',
        'pattern': '0 / 128 / 1,018',
    },
    'main_rank': {
        'field': 'main_rank', 'description': '값이 있으면 1 이상의 정수',
        'pattern': '1 / 100 / 300',
    },
    'bsr_rank': {
        'field': 'bsr_rank', 'description': '값이 있으면 1 이상의 정수',
        'pattern': '1 / 50 / 100',
    },
    'calendar_week': {
        'field': 'calendar_week', 'description': '연중 주차 표기',
        'pattern': 'w1~w53',
    },
    'screen_size': {
        'field': 'screen_size', 'description': '화면 크기와 선택 단위',
        'pattern': '55 inches / 345 cm / 65',
    },
    'ref_capacity': {
        'field': 'ref_capacity', 'description': '냉장고 용량',
        'pattern': '160.2L / 4,5 Liter / 1000 l / 3,1 Kubikfuß',
    },
    'ref_refrigerator_type': {
        'field': 'ref_refrigerator_type',
        'description': '리테일러별 냉장고 타입',
        'pattern': 'French Door / Multi-Door / Side-by-Side 등',
    },
    'ldy_capacity': {
        'field': 'ldy_capacity', 'description': '세탁 용량',
        'pattern': '10.0kg / 10,5 kg',
    },
    'ldy_loading_type': {
        'field': 'ldy_loading_type',
        'description': '리테일러별 세탁기 타입',
        'pattern': 'Front load / Front loader / Top load / Top-loading',
    },
}
_FORMAT_RULE_DETAILS['capacity'] = {**_FORMAT_RULE_DETAILS['ldy_capacity'], 'field': 'capacity', 'description': '건조기 용량'}
_FORMAT_RULE_DETAILS['loading_type'] = {**_FORMAT_RULE_DETAILS['ldy_loading_type'], 'field': 'loading_type', 'description': 'Mediamarkt 로딩 타입', 'pattern': 'Front load / Top load'}


def get_format_rule_details(product_line, retailer):
    if is_expert(retailer):
        return seg_expert_format.rule_details(get_seg_product_line(product_line))
    text_rules = seg_tv_format.rule_details(get_seg_product_line(product_line), retailer)
    text_fields = {rule['field'] for rule in text_rules}
    rules = [
        dict(_FORMAT_RULE_DETAILS[field])
        for field in get_seg_format_columns(product_line, retailer)
        if field in _FORMAT_RULE_DETAILS and field not in text_fields
    ]
    rules.extend(text_rules)
    retailer_key = str(retailer or '').strip().casefold()
    if retailer_key == 'amazon':
        for rule in rules:
            if rule['field'] == 'savings':
                rule['description'] = 'Amazon 1%~100% 정수 할인율 (0% 제외)'
                rule['pattern'] = '1% / 10% / 100%'
    else:
        for rule in rules:
            if rule['field'] == 'final_sku_price':
                rule['description'] = '독일 유로 금액 형식'
                rule['pattern'] = '1.099,00 € / 1.099,– €'
            elif rule['field'] == 'star_rating':
                rule['description'] = '0~5 범위 숫자'
                rule['pattern'] = '0 / 4.5 / 5.0'
    return rules


def _null_detail_columns(column, date_column='crawl_strdatetime'):
    columns = [
        'id', date_column, 'item', 'sku', 'retailer_sku_name',
    ]
    columns.extend(_REVIEW_COLUMNS if column in _REVIEW_COLUMNS else (column,))
    columns.append('product_url')
    return list(dict.fromkeys(columns))


def _load_normal_reviews(cursor, target_date, product_line,
                         correction_type='null_check', column=None):
    source = SEG_SOURCE_CONFIG[product_line]
    mapping = _mapping(target_date, source)
    params = [
        source['table_name'], mapping['inspection_date'], correction_type,
    ]
    column_clause = ''
    if column:
        column_clause = ' AND column_name = %s'
        params.append(column)
    cursor.execute(f"""
        SELECT record_id, column_name, memo, created_id, created_at, reason
        FROM monitoring_corrections
        WHERE table_name = %s
          AND crawl_date = %s
          AND correction_type = %s
          AND status = 'normal'
          {column_clause}
    """, params)
    reviews = {}
    for row in cursor.fetchall():
        created_at = row[4]
        reviews[f'{row[0]}_{row[1]}'] = {
            'memo': row[2],
            'created_id': row[3],
            'created_at': (
                created_at.strftime('%Y-%m-%d %H:%M:%S')
                if created_at else None
            ),
            'reason': row[5],
        }
    return reviews


def append_null_stats(cursor, target_date, validation, category=None, review_filter=None):
    total_issues = 0
    for product_line, source in SEG_SOURCE_CONFIG.items():
        if category and category != source['section_code']:
            continue
        if review_filter is not None and not review_filter(source['table_name']):
            continue
        retailers = active_retailers(source, target_date)
        if not retailers:
            continue
        table_retailers = []
        table_fields = []
        table_records = 0
        table_issues = 0
        table_mapping = _mapping(target_date, source)

        optimized = phase2_enabled()
        project = projection_for_request(cursor, source['table_name']) if optimized else None
        base_reviews = None
        for retailer in retailers:
            if review_filter is not None and not review_filter(source['table_name'], retailer):
                continue
            if optimized:
                fields = list(get_seg_null_columns(product_line, retailer))
                rows, mapping = _latest_rows(cursor, target_date, source, retailer,
                                             projection=lambda fields=fields: project(fields))
                if base_reviews is None:
                    base_reviews = _load_normal_reviews(cursor, target_date, product_line, 'null_check')
                normal_reviews = dict(base_reviews)
            else:
                rows, mapping = _latest_rows(cursor, target_date, source, retailer)
                normal_reviews = _load_normal_reviews(cursor, target_date, product_line, 'null_check')
                fields = list(get_seg_null_columns(product_line, retailer))
            review_stats = {}
            if uses_new_policy(target_date, SEG_COUNTRY):
                normal_reviews, review_stats, auto_logs = review_state(
                    cursor, target_date, rows, fields, normal_reviews,
                    table_name=source['table_name'], country=SEG_COUNTRY,
                    product_line=product_line, retailer=retailer,
                    is_null=lambda value, _field: _missing(value),
                )
                validation.setdefault('auto_null_reviews', []).extend(auto_logs)
            for field in fields:
                if field not in table_fields:
                    table_fields.append(field)
            field_counts = {
                field: sum(
                    1 for row in rows
                    if _missing(row.get(field))
                    and f"{row.get('id')}_{field}" not in normal_reviews
                )
                for field in fields
            }
            issue_count = sum(field_counts.values())
            table_retailers.append({
                'retailer': retailer,
                'total': len(rows),
                'total_null_count': issue_count,
                'fields_detail': field_counts,
                'status': 'OK' if issue_count == 0 else 'CRITICAL',
                **mapping,
                **review_stats,
            })
            table_records += len(rows)
            table_issues += issue_count

        validation['tables'].append({
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_records': table_records,
            'total_issues': table_issues,
            'status': 'OK' if table_issues == 0 else 'CRITICAL',
            'fields': table_fields,
            'retailers': table_retailers,
            **table_mapping,
        })
        add_review_totals(validation['tables'][-1], table_retailers)
        total_issues += table_issues
    return total_issues


def append_format_stats(cursor, target_date, validation, category=None):
    total_issues = 0
    for product_line, source in SEG_FORMAT_SOURCE_CONFIG.items():
        retailers = active_retailers(source, target_date)
        if not retailers:
            continue
        if category and category != source['section_code']:
            continue
        retailer_rows = []
        table_checked = 0
        table_issues = 0
        table_mapping = _mapping(target_date, source)
        normal_reviews = _load_normal_reviews(
            cursor, target_date, product_line, 'format_check'
        )

        for retailer in retailers:
            rows, mapping = _latest_rows(cursor, target_date, source, retailer)
            issue_count = sum(
                1
                for row in rows
                for field in evaluate_format_row(row, product_line, retailer)
                if f"{row.get('id')}_{field}" not in normal_reviews
            )
            retailer_rows.append({
                'retailer': retailer,
                'total': len(rows),
                'issue_count': issue_count,
                'status': 'OK' if issue_count == 0 else 'CRITICAL',
                **mapping,
            })
            table_checked += len(rows)
            table_issues += issue_count

        validation['tables'].append({
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_checked': table_checked,
            'total_issues': table_issues,
            'status': 'OK' if table_issues == 0 else 'CRITICAL',
            'retailers': retailer_rows,
            **table_mapping,
        })
        total_issues += table_issues
    return total_issues


def null_detail(cursor, target_date, table, retailer, column, days=3):
    product_line = product_line_for(table)
    source = SEG_SOURCE_CONFIG.get(product_line)
    allowed = get_seg_null_columns(product_line, retailer)
    if not source or retailer not in active_retailers(source, target_date) or column not in allowed:
        return {'results': [], 'display_config': {}, 'query_config': {}}

    rows, mapping = _latest_rows(cursor, target_date, source, retailer)
    normal_reviews = _load_normal_reviews(
        cursor, target_date, product_line, 'null_check', column
    )
    review_stats = {}
    if uses_new_policy(target_date, SEG_COUNTRY):
        normal_reviews, review_stats, _auto_logs = review_state(
            cursor, target_date, rows, [column], normal_reviews,
            table_name=source['table_name'], country=SEG_COUNTRY,
            product_line=product_line, retailer=retailer,
            is_null=lambda value, _field: _missing(value),
        )
    target_results = []
    for row in rows:
        null_fields = [field for field in allowed if _missing(row.get(field))]
        if column in null_fields:
            target_results.append({**row, 'null_fields': null_fields})

    history_days = min(max(int(days or 3), 1), 30)
    results = target_results
    if history_days > 1 and target_results:
        items = sorted({
            str(row.get('item')) for row in target_results
            if not _missing(row.get('item'))
        })
        include_missing_item = any(
            _missing(row.get('item')) for row in target_results
        )
        source_date = datetime.strptime(mapping['source_date'], '%Y-%m-%d').date()
        history_rows = _history_rows(
            cursor, source, retailer,
            source_date - timedelta(days=history_days - 1),
            source_date, items,
            include_missing_item=include_missing_item,
        )
        if history_rows:
            results = [
                {
                    **row,
                    'null_fields': [
                        field for field in allowed if _missing(row.get(field))
                    ],
                }
                for row in history_rows
            ]

    display = _null_detail_columns(column, source['date_column'])
    return {
        'date': mapping['inspection_date'],
        'results': results,
        'select_cols': list(get_seg_table_columns(product_line)),
        'editable_cols': list(allowed),
        'actual_table': source['table_name'],
        'display_config': {column: {'select_columns': display}},
        'query_config': {column: display},
        'query_retailer': retailer,
        'normal_reviews': normal_reviews,
        **review_stats,
        'supports_day_history': True,
        'history_days': history_days,
        'date_column': source['date_column'],
        'readonly': False,
        **mapping,
    }


def format_detail(cursor, target_date, table, retailer, days=3, include_normal=False):
    product_line = product_line_for(table)
    source = SEG_FORMAT_SOURCE_CONFIG.get(product_line)
    if not source or retailer not in active_retailers(source, target_date):
        return {
            'results': [], 'column_names': [], 'editable_cols': [],
            'actual_table': '', 'field_counts': {},
            'total_format_count': 0,
        }

    rows, mapping = _latest_rows(cursor, target_date, source, retailer)
    normal_reviews = _load_normal_reviews(
        cursor, target_date, product_line, 'format_check'
    )
    target_records = []
    for row in rows:
        record = _serialize_format_row(row, product_line, retailer)
        record['error_fields'] = [
            field for field in record['error_fields']
            if f"{record.get('id')}_{field}" not in normal_reviews
        ]
        if include_normal or record['error_fields']:
            target_records.append(record)

    history_days = min(max(int(days or 3), 1), 30)
    results = target_records
    if history_days > 1 and target_records:
        items = sorted({
            str(record.get('item')).strip()
            for record in target_records if not _missing(record.get('item'))
        })
        source_date = datetime.strptime(
            mapping['source_date'], '%Y-%m-%d'
        ).date()
        history_rows = _history_rows(
            cursor, source, retailer,
            source_date - timedelta(days=history_days - 1),
            source_date, items,
        )
        if history_rows:
            results = [
                _serialize_format_row(row, product_line, retailer)
                for row in history_rows
            ]

    field_counts = defaultdict(int)
    for record in target_records:
        for field in record['error_fields']:
            field_counts[field] += 1

    format_fields = list(get_seg_format_columns(product_line, retailer))
    date_column = source['date_column']
    column_names = list(dict.fromkeys((
        'id', date_column, 'item', 'sku', 'retailer_sku_name',
        *format_fields, 'product_url',
    )))
    return {
        'date': mapping['inspection_date'],
        'table': source['section_code'],
        'retailer': retailer,
        'column_names': column_names,
        'select_cols': list(get_seg_table_columns(product_line)),
        'editable_cols': format_fields,
        'actual_table': source['table_name'],
        'validation_fields': format_fields,
        'target_ids': [r['id'] for r in target_records],
        'normal_reviews': normal_reviews,
        'results': results,
        'field_counts': dict(field_counts),
        'total_format_count': sum(field_counts.values()),
        'supports_day_history': True,
        'history_days': history_days,
        'date_column': date_column,
        'editable_date': mapping['source_date'],
        'readonly': False,
        **mapping,
    }


def _duplicate_text(value):
    return str(value or '').strip()


def _duplicate_key(value):
    return _duplicate_text(value).casefold()


def _serialize_duplicate_row(row):
    return {
        key: (str(value) if value is not None and key != 'id' else value)
        for key, value in row.items()
    }


def build_duplicate_groups(rows, retailer=None, product_line=None):
    """Group by page_type/item, keeping OTTO option SKUs separate."""
    is_otto = _duplicate_key(retailer) == 'otto'
    expert = is_expert(retailer)
    dryer = get_seg_product_line(product_line) == 'seg_ldy_dryer'
    item_only = expert or dryer
    grouped = defaultdict(list)
    for row in rows:
        page_type_key = _duplicate_key(row.get('page_type'))
        item_key = _duplicate_key(row.get('item'))
        if item_key and (item_only or page_type_key):
            key = (item_key,) if item_only else (page_type_key, item_key)
            if is_otto:
                key += (_duplicate_key(row.get('sku')),)
            grouped[key].append(row)

    groups = []
    for duplicate_rows in grouped.values():
        if len(duplicate_rows) <= 1:
            continue
        first = duplicate_rows[0]
        sku_values = {
            _duplicate_key(row.get('sku')) or '' for row in duplicate_rows
        }
        name_values = {
            _duplicate_key(row.get('retailer_sku_name')) or ''
            for row in duplicate_rows
        }
        mapping_conflict = len(sku_values) > 1 or len(name_values) > 1
        page_type = '' if item_only else _duplicate_text(first.get('page_type')).upper()
        scope_label = '최신 배치' if item_only else page_type
        item = _duplicate_text(first.get('item'))
        identity = 'item + SKU' if is_otto else 'item'
        conflict_fields = '상품명' if is_otto else 'SKU/상품명'
        groups.append({
            'duplicate_type': (
                '상품 매핑 충돌' if mapping_conflict else '동일 상품 중복' if dryer and not expert else '완전 중복'
            ),
            'page_type': page_type,
            'item': item,
            'retailer_sku_name': ', '.join(sorted({
                _duplicate_text(row.get('retailer_sku_name'))
                for row in duplicate_rows
                if _duplicate_text(row.get('retailer_sku_name'))
            })),
            'dup_count': len(duplicate_rows),
            'reason': (
                f'{scope_label}의 동일 {identity}에 서로 다른 {conflict_fields}이 '
                f'{len(duplicate_rows)}건 연결됨'
                if mapping_conflict else
                f'{scope_label}의 동일 {identity} 조합이 최신 배치에 '
                f'{len(duplicate_rows)}건 수집됨'
            ),
            'records': [
                _serialize_duplicate_row(row) for row in duplicate_rows
            ],
        })
    groups.sort(key=lambda group: (
        group['page_type'], group['item'], group['duplicate_type']
    ))
    return groups


def append_duplicate_stats(cursor, target_date, validation, category=None):
    total_issues = 0
    for _product_line, source in SEG_DUPLICATE_SOURCE_CONFIG.items():
        if category and category != source['section_code']:
            continue
        retailers = active_retailers(source, target_date)
        if not retailers:
            continue
        retailer_rows = []
        table_records = 0
        table_issues = 0
        table_mapping = _mapping(target_date, source)

        for retailer in retailers:
            rows, mapping = _latest_rows(
                cursor, target_date, source, retailer
            )
            groups = build_duplicate_groups(rows, retailer, _product_line)
            issue_count = len(groups)
            retailer_rows.append({
                'retailer': retailer,
                'total': len(rows),
                'duplicate_groups': issue_count,
                'duplicate_keys': [
                    'item + sku' if _product_line == 'seg_ldy_dryer' and _duplicate_key(retailer) == 'otto'
                    else 'item' if is_expert(retailer) or not source.get('has_page_type', True)
                    else 'page_type + item + sku' if _duplicate_key(retailer) == 'otto'
                    else 'page_type + item'
                ],
                'status': 'OK' if issue_count == 0 else 'CRITICAL',
                **mapping,
            })
            table_records += len(rows)
            table_issues += issue_count

        validation['tables'].append({
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_records': table_records,
            'total_issues': table_issues,
            'duplicate_groups': table_issues,
            'duplicate_keys': list(dict.fromkeys(
                key for row in retailer_rows for key in row['duplicate_keys']
            )),
            'status': 'OK' if table_issues == 0 else 'CRITICAL',
            'retailers': retailer_rows,
            **table_mapping,
        })
        total_issues += table_issues
    return total_issues


def duplicate_detail(cursor, target_date, table, retailer, page=1,
                     page_size=50):
    product_line = product_line_for(table)
    source = SEG_DUPLICATE_SOURCE_CONFIG.get(product_line)
    if not source or retailer not in active_retailers(source, target_date):
        return {
            'results': {
                'duplicates': [], 'total_groups': 0, 'total_pages': 0,
                'page': page, 'page_size': page_size,
            },
            'readonly': True,
        }

    rows, mapping = _latest_rows(cursor, target_date, source, retailer)
    groups = build_duplicate_groups(rows, retailer, product_line)
    start = (page - 1) * page_size
    total_pages = (
        (len(groups) + page_size - 1) // page_size if groups else 0
    )
    return {
        'date': mapping['inspection_date'],
        'table': source['section_code'],
        'retailer': retailer,
        'select_cols': {
            'group': [
                'duplicate_type', *([] if is_expert(retailer) or not source.get('has_page_type', True) else ['page_type']), 'item',
                'retailer_sku_name', 'dup_count', 'reason',
            ],
            'record': [
                'id', 'sku', 'retailer_sku_name', 'final_sku_price',
                source['date_column'], 'product_url',
            ],
        },
        'editable_cols': ['sku'],
        'actual_table': source['table_name'],
        'readonly': False,
        'allow_cleanup': False,
        'date_column': source['date_column'],
        'editable_date': mapping['source_date'],
        'edit_message': (
            'SKU 셀을 더블클릭해 수정한 뒤 저장하세요. 저장 후 중복 여부를 다시 검사합니다.'
        ),
        'results': {
            'duplicates': groups[start:start + page_size],
            'total_groups': len(groups),
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        },
        **mapping,
    }


def get_review_allowed_columns(product_line, retailer,
                               correction_type='null_check'):
    if correction_type == 'format_check':
        return get_seg_format_columns(product_line, retailer)
    return get_seg_null_columns(product_line, retailer)


def fetch_review_record(cursor, target_date, product_line, record_id, column,
                        correction_type='null_check'):
    source = SEG_SOURCE_CONFIG[product_line]
    mapping = _mapping(target_date, source)
    table_name = source['table_name']
    date_column = source['date_column']
    redirect_scope = (
        ' AND NOT (LOWER(BTRIM(CAST(source.account_name AS TEXT))) = '
        "'amazon' AND source.redirect IS TRUE)"
        if source.get('has_redirect') else ''
    )
    cursor.execute(f"""
        SELECT source.{column}, source.account_name, source.item
        FROM {table_name} source
        WHERE source.id = %s
          AND {source_date_sql('source.' + date_column)} = %s
          AND {country_scope(source)}
          {record_scope(source, mapping['source_date'])}
          {redirect_scope}
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE {source_date_sql('anchor.' + date_column)} = %s
                AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) =
                    LOWER(BTRIM(CAST(source.account_name AS TEXT)))
                {record_scope(source, mapping['source_date'], 'anchor', anchor=True)}
                {redirect_scope.replace('source.', 'anchor.')}
              ORDER BY anchor.id DESC
              LIMIT 1
          )
    """, (
        record_id, mapping['source_date'], SEG_COUNTRY,
        mapping['source_date'],
    ))
    row = cursor.fetchone()
    if row and column not in get_review_allowed_columns(
            product_line, row[1], correction_type):
        return None
    return row
