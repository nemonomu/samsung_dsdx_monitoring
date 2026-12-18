from apps.common.dx_performance import phase2_enabled
"""SEG TV/REF/LDY cross-field validation.

Rule metadata is enabled through ``monitoring_validation_rules``.  Stored SQL
is never executed: the application applies an allow-listed Python rule set to
the exact SEG inspection-day/latest-MAIN-batch scope.
"""

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

from apps.common.crossfield_history import build_detail_history
from apps.common import amazon_review_history
from apps.common.null_review_evidence import exclude_page_absent_records
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.source_dates import source_date_sql as raw_source_date_sql
from apps.common.seg_retail import get_seg_collection_phase
from .seg_sources import (
    SEG_RETAILERS,
    display_seg_retailer,
    get_seg_crossfield_editable_columns,
    get_seg_source,
    normalize_seg_product_line,
    EXPERT_START_DATE, record_scope, country_scope, retailer_start_date, active_retailers,
    MEDIAMARKT_DRYER_RULES,
)


SEG_NO_REVIEW_TEXT = 'No customer reviews'
SEG_EQUAL_REVIEW_RETAILERS = ('Mediamarkt', 'OTTO')
SEG_REVIEW_LOOKBACK_DAYS = 5
_KST = timezone(timedelta(hours=9))

SEG_PRICE_STATUS_TEXTS = {
    'Höherer Preis als üblich',
    'Derzeit nicht verfügbar.',
}

SEG_RULE_SPECS = OrderedDict((
    *amazon_review_history.RULE_SPECS.items(),
    ('rating_count_presence', {
        'guide_description': (
            '별점이 0보다 큰데 별점 수를 숫자로 읽을 수 없거나, 두 값이 숫자일 때 한쪽만 0이면 이상입니다. '
            'Mediamarkt·OTTO·Expert는 별점과 리뷰 수의 0 여부도 비교합니다.'
        ),
        'detail_name': '별점과 별점 수 존재 일치',
        'field1': 'star_rating',
        'field2': 'count_of_star_ratings',
        'retailers': SEG_RETAILERS,
        'display_fields': (
            'star_rating', 'count_of_star_ratings', 'count_of_reviews',
        ),
        'error_message': '별점과 별점 수의 0값 관계 불일치. Mediamarkt·OTTO는 리뷰 수도 비교합니다.',
    }),
    ('no_review_rating_count', {
        'detail_name': '리뷰 없음 문구와 별점 수 일치',
        'field1': 'star_rating',
        'field2': 'count_of_star_ratings',
        'retailers': ('Amazon',),
        'display_fields': ('star_rating', 'count_of_star_ratings'),
        'error_message': (
            'star_rating이 No customer reviews인데 '
            'count_of_star_ratings가 1 이상입니다.'
        ),
    }),
    ('rating_range', {
        'guide_description': '값이 있는 별점은 숫자 0~5여야 합니다. No customer reviews 문구는 허용합니다.',
        'detail_name': '별점 숫자 형식 및 5점 이하',
        'field1': 'star_rating',
        'field2': None,
        'retailers': ('Amazon',),
        'display_fields': ('star_rating', 'count_of_star_ratings'),
        'error_message': (
            'star_rating이 숫자가 아니거나 허용 범위 0~5를 벗어났습니다.'
        ),
    }),
    ('rank_page_type', {
        'guide_description': (
            'MAIN이면 main_rank, BSR이면 bsr_rank가 있어야 합니다. 두 순위가 함께 있어도 정상입니다. 순위의 '
            '연속성은 검사하지 않습니다.'
        ),
        'detail_name': '페이지 유형과 순위 필드 일치',
        'field1': 'page_type',
        'field2': 'main_rank|bsr_rank',
        'retailers': ('Amazon',),
        'display_fields': ('page_type', 'main_rank', 'bsr_rank'),
        'error_message': 'MAIN/BSR page_type에 해당하는 순위 필드가 없습니다.',
    }),
    ('final_original_price', {
        'guide_description': '두 가격이 숫자일 때 final_sku_price >= original_sku_price이면 이상입니다.',
        'detail_name': '최종가와 원가 순서',
        'field1': 'final_sku_price',
        'field2': 'original_sku_price',
        'retailers': SEG_RETAILERS,
        'display_fields': (
            'final_sku_price', 'original_sku_price', 'savings',
        ),
        'error_message': 'final_sku_price가 original_sku_price보다 크거나 같습니다.',
    }),
    ('savings_missing', {
        'guide_description': (
            '두 가격이 숫자이고 원가 > 최종가인데 savings가 없으면 이상입니다. Amazon은 원가가 0보다 크고 계산 할인율이 '
            '0.5% 이상일 때만 누락으로 판정합니다. 표시된 할인율과 계산값의 일치는 검사하지 않습니다. Mediamarkt는 원가가 0보다 크고 할인율이 '
            '10% 이하이면 제외합니다.'
        ),
        'detail_name': '할인 가격 존재 시 savings 확인',
        'field1': 'savings',
        'field2': 'final_sku_price|original_sku_price',
        'retailers': SEG_RETAILERS,
        'display_fields': (
            'final_sku_price', 'original_sku_price', 'savings',
        ),
        'error_message': (
            '할인 가격인데 savings가 없습니다. Amazon은 계산 할인율 0.5% 이상, Mediamarkt는 10% 초과일 때 검사합니다.'
        ),
    }),
    ('original_missing', {
        'guide_description': '숫자 최종가와 savings가 있는데 원가가 없으면 이상입니다.',
        'detail_name': '판매가·savings 존재 시 원가 확인',
        'field1': 'original_sku_price',
        'field2': 'final_sku_price|savings',
        'retailers': SEG_RETAILERS,
        'display_fields': (
            'final_sku_price', 'original_sku_price', 'savings',
        ),
        'error_message': (
            '판매가와 savings가 있는데 original_sku_price가 '
            'NULL 또는 빈값입니다.'
        ),
    }),
    ('final_missing', {
        'detail_name': '원가·savings 존재 시 판매가 확인',
        'field1': 'final_sku_price',
        'field2': 'original_sku_price|savings',
        'retailers': SEG_RETAILERS,
        'display_fields': (
            'final_sku_price', 'original_sku_price', 'savings',
        ),
        'error_message': (
            '원가 또는 savings가 있는데 final_sku_price가 '
            'NULL 또는 빈값입니다.'
        ),
    }),
    ('review_count_match', {
        'detail_name': '리뷰 수와 별점 수 일치',
        'field1': 'count_of_reviews', 'field2': 'count_of_star_ratings',
        'retailers': SEG_EQUAL_REVIEW_RETAILERS,
        'display_fields': ('count_of_reviews', 'count_of_star_ratings', 'star_rating'),
        'error_message': 'count_of_reviews와 count_of_star_ratings가 다릅니다.',
    }),
    ('review_body_count', {
        'guide_description': (
            '리뷰 수와 별점 수가 모두 0인데 본문이 있으면 확인 필요입니다. OTTO는 리뷰 수 있음·본문 없음 / 리뷰 수 0·본문 '
            '있음 / 최대 reviewN 번호가 리뷰 수보다 큼 / 리뷰 수 20 이상·최대 reviewN 번호가 20 미만도 확인 필요로 '
            '표시합니다. 이상치로 집계하지 않습니다.'
        ),
        'detail_name': '리뷰 수와 본문 확인',
        'field1': 'count_of_reviews', 'field2': 'detailed_review_content',
        'retailers': SEG_EQUAL_REVIEW_RETAILERS,
        'display_fields': ('count_of_reviews', 'count_of_star_ratings', 'detailed_review_content', 'review_body_count', 'issue_type'),
        'error_message': '두 카운트가 0인데 본문이 남았는지 확인합니다. OTTO는 기존 본문 네 가지 조건도 확인합니다.',
    }),
    ('review_body_decrease', {
        'guide_description': (
            '수집 완료 후 당일을 제외한 이전 5일 중 같은 상품의 가장 최근 기록과 비교합니다. 본문이 감소했고 현재 본문·리뷰 수가 '
            '모두 0이거나 이전 리뷰 수가 0이면 확인 필요입니다. 그 외 유효한 카운트에서 리뷰 수·별점 수가 다르거나 어느 한쪽이라도 '
            '감소하지 않았으면 이상입니다. 리뷰 수와 별점 수가 같고 두 카운트가 모두 감소했다면 본문 감소는 정상입니다. '
            '별점 점수만 낮아진 경우는 정상 처리 근거가 아닙니다. 비교 기록이 없거나 본문 개수·카운트를 해석할 수 없는 경우에는 판정하지 않습니다. 현재 두 카운트가 0인데 '
            '본문이 남은 경우는 리뷰 수와 본문 확인에서 처리합니다.'
        ),
        'detail_name': '최근 5일 내 직전 수집 대비 리뷰본문 감소',
        'field1': 'detailed_review_content', 'field2': None,
        'retailers': SEG_EQUAL_REVIEW_RETAILERS,
        'display_fields': ('count_of_reviews', 'count_of_star_ratings', 'detailed_review_content', 'review_body_count', 'previous_review_body_count', 'previous_source_date'),
        'error_message': '수집 완료 후 당일을 제외한 이전 5일 중 같은 상품의 가장 최근 수집 기록과 비교합니다. 리뷰 수와 별점 수가 같고 둘 다 감소하면 본문 감소는 정상입니다. 카운트가 함께 감소하지 않거나 서로 다른 상태에서 본문이 감소하면 이상입니다. 별점 점수 하락만으로 정상 처리하지 않습니다.',
    }),
))

_RULE_ALIASES = {
    'rating_count_required': 'rating_count_presence',
    'review_zero_pair': 'rating_count_presence',
    'no_review_count': 'no_review_rating_count',
    'star_rating_range': 'rating_range',
    'page_type_rank': 'rank_page_type',
    'price_order': 'final_original_price',
    'savings_required': 'savings_missing',
    'original_required': 'original_missing',
    'final_required': 'final_missing',
}

_DISPLAY_QUERY_COLUMNS = {
    'id', 'country', 'product', 'account_name', 'page_type', 'item',
    'sku', 'retailer_sku_name', 'main_rank', 'bsr_rank',
    'count_of_reviews', 'count_of_star_ratings', 'star_rating',
    'final_sku_price', 'original_sku_price', 'savings',
    'crawl_strdatetime', 'crawl_datetime', 'batch_id', 'product_url',
    'detailed_review_content',
}

EXPERT_PRICE_RULES = frozenset({'final_original_price', 'final_missing'})


def _has_value(value):
    if value is None:
        return False
    return str(value).strip().lower() not in ('', '-', 'none', 'null', 'n/a')


def parse_seg_number(value):
    if not _has_value(value):
        return None
    text = str(value).strip().replace(',', '').replace(' ', '')
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def parse_seg_money(value, *, allow_dash=False):
    """Parse one German euro amount without discarding cents."""
    if not _has_value(value):
        return None
    text = str(value).strip().replace('€', '').replace(' ', '')
    if allow_dash:
        text = text.replace(',–', ',00')
    if not re.fullmatch(
            r'[+-]?(?:0|[1-9]\d{0,2}(?:\.\d{3})*|[1-9]\d*)'
            r'(?:,\d{2})?', text):
        return None
    normalized = text.replace('.', '').replace(',', '.')
    try:
        return Decimal(normalized)
    except InvalidOperation:
        return None


def evaluate_seg_row(row, product_line=None, rule_key=None):
    """Return canonical SEG rule keys failed by one source row."""
    errors = set()
    retailer = display_seg_retailer(row.get('account_name'))
    if retailer not in SEG_RETAILERS:
        return errors

    rating_text = str(row.get('star_rating') or '').strip()
    rating = parse_seg_number(row.get('star_rating'))
    star_count = parse_seg_number(row.get('count_of_star_ratings'))
    if retailer == 'Amazon':
        body_key = amazon_review_history.body_rule(row, rating, star_count)
        if body_key:
            errors.add(body_key)
        if rule_key in amazon_review_history.RULE_SPECS:
            return errors & {rule_key}
        review_count = None
    else:
        review_count = parse_seg_number(row.get('count_of_reviews'))
    allowed_no_review = (
        retailer == 'Amazon'
        and rating_text.casefold() == SEG_NO_REVIEW_TEXT.casefold()
    )
    if rating is not None:
        if star_count is None:
            if rating > 0:
                errors.add('rating_count_presence')
        elif (rating == 0) != (star_count == 0):
            errors.add('rating_count_presence')
        if retailer in (*SEG_EQUAL_REVIEW_RETAILERS, 'Expert') and review_count is not None:
            if (rating == 0) != (review_count == 0):
                errors.add('rating_count_presence')
        if retailer == 'Amazon' and (rating < 0 or rating > 5):
            errors.add('rating_range')
    elif retailer == 'Amazon' and _has_value(row.get('star_rating')) and not allowed_no_review:
        errors.add('rating_range')

    if retailer in (*SEG_EQUAL_REVIEW_RETAILERS, 'Expert'):
        if review_count is not None and star_count is not None and review_count != star_count:
            errors.add('review_count_match')

    if allowed_no_review and star_count is not None and star_count > 0:
        errors.add('no_review_rating_count')

    if retailer == 'Amazon':
        page_type = str(row.get('page_type') or '').strip().lower()
        if page_type == 'main' and not _has_value(row.get('main_rank')):
            errors.add('rank_page_type')
        if page_type == 'bsr' and not _has_value(row.get('bsr_rank')):
            errors.add('rank_page_type')

    if rule_key in ('rating_count_presence', 'rating_range', 'review_count_match', 'no_review_rating_count', 'rank_page_type'):
        return errors & {rule_key}

    final_present = _has_value(row.get('final_sku_price'))
    original_present = _has_value(row.get('original_sku_price'))
    savings_present = _has_value(row.get('savings'))
    final_text = str(row.get('final_sku_price') or '').strip()
    if retailer == 'Amazon' and final_text in SEG_PRICE_STATUS_TEXTS:
        return errors

    mediamarkt = retailer == 'Mediamarkt'
    final_price = parse_seg_money(row.get('final_sku_price'), allow_dash=mediamarkt)
    original_price = parse_seg_money(row.get('original_sku_price'), allow_dash=mediamarkt)

    if retailer == 'Expert':
        if final_price is not None and original_price is not None and final_price >= original_price:
            errors.add('final_original_price')
        if original_present and not final_present:
            errors.add('final_missing')
        return errors

    if final_price is not None and original_price is not None:
        if final_price >= original_price:
            errors.add('final_original_price')
        if original_price > final_price and not savings_present:
            small_mediamarkt_discount = (
                retailer == 'Mediamarkt' and original_price > 0
                and (original_price - final_price) * 100 <= original_price * 10
            )
            # Compare exactly against 0.5%, without rounding the rate.
            amazon_savings_required = (
                original_price > 0 and final_price >= 0
                and (original_price - final_price) * 200 >= original_price
            )
            if not small_mediamarkt_discount and (
                retailer != 'Amazon' or amazon_savings_required
            ):
                errors.add('savings_missing')

    if final_price is not None and savings_present and not original_present:
        errors.add('original_missing')
    if not final_present and (original_present or savings_present):
        errors.add('final_missing')

    return errors


def _review_numbers(value):
    return sorted({int(n) for n in re.findall(r'(?i)\breview\s*(\d+)\s*-', str(value or ''))})


def _body_count(row):
    body = row.get('detailed_review_content')
    if not _has_value(body):
        return 0
    numbers = _review_numbers(body)
    # An unrecognized nonempty body is not evidence of zero collected reviews.
    return len(numbers) if numbers else None


def evaluate_otto_review_body(row):
    if display_seg_retailer(row.get('account_name')) != 'OTTO':
        return None
    count = parse_seg_number(row.get('count_of_reviews'))
    if count is None:
        return None
    present = _has_value(row.get('detailed_review_content'))
    maximum = max(_review_numbers(row.get('detailed_review_content')), default=0)
    if count > 0 and not present:
        return '리뷰 수 있음 · 리뷰본문 없음'
    if count == 0 and present:
        return '리뷰 수 0 · 리뷰본문 있음'
    if maximum > count:
        return '리뷰본문 번호가 리뷰 수보다 큼'
    if count >= 20 and maximum < 20:
        return 'review20 없음'
    return None


def _review_counts(row):
    counts = tuple(parse_seg_number(row.get(column)) for column in (
        'count_of_reviews', 'count_of_star_ratings',
    ))
    if any(value is None or value < 0 or value != value.to_integral_value()
           for value in counts):
        return None
    return counts


def evaluate_seg_review_body(row):
    if display_seg_retailer(row.get('account_name')) not in SEG_EQUAL_REVIEW_RETAILERS:
        return None
    if _review_counts(row) == (0, 0) and _has_value(row.get('detailed_review_content')):
        return '리뷰 수·별점 수 0 · 리뷰본문 있음'
    return evaluate_otto_review_body(row)


def _review_body_decrease_level(row, previous):
    if not previous:
        return None
    current_body, previous_body = _body_count(row), _body_count(previous)
    if current_body is None or previous_body is None or current_body >= previous_body:
        return None
    if (current_body == 0 and parse_seg_number(row.get('count_of_reviews')) == 0
            or parse_seg_number(previous.get('count_of_reviews')) == 0):
        return 'review_needed'
    current_counts, previous_counts = _review_counts(row), _review_counts(previous)
    if current_counts is None or previous_counts is None:
        return None
    # Zero counts with remaining body belong to the body-consistency rule.
    if current_counts == (0, 0):
        return None
    if current_counts[0] != current_counts[1]:
        return 'anomaly'
    if any(current >= prior for current, prior in zip(current_counts, previous_counts)):
        return 'anomaly'
    # Equal review/rating counts both fell, so a smaller body is expected.
    return None


def _review_collection_complete(source_day, now):
    local_now = now.astimezone(_KST)
    today = local_now.date().isoformat()
    return source_day < today or (
        source_day == today
        and get_seg_collection_phase(local_now.time()) == 'complete'
    )


def _previous_body_rows(rows, date_column):
    daily = {}
    for row in rows:
        identity = _detail_row_item_key(row)
        if identity is None:
            continue
        key = (identity, _detail_row_source_date(row, date_column))
        priority = (str(row.get('page_type') or '').strip().lower() == 'main', int(row.get('id') or 0))
        if key not in daily or priority > daily[key][0]:
            daily[key] = (priority, row)
    previous = {}
    for row in rows:
        if display_seg_retailer(row.get('account_name')) not in SEG_EQUAL_REVIEW_RETAILERS:
            continue
        day = date.fromisoformat(_detail_row_source_date(row, date_column))
        for offset in range(1, SEG_REVIEW_LOOKBACK_DAYS + 1):
            candidate = daily.get((_detail_row_item_key(row), str(day - timedelta(days=offset))))
            if candidate:
                previous[str(row['id'])] = candidate[1]
                break
    return previous


def _rows_as_dicts(cursor):
    rows = cursor.fetchall()
    if not rows:
        return []
    if isinstance(rows[0], dict):
        return [dict(row) for row in rows]
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in rows]


def _resolve_rule_key(rule):
    for candidate in (rule.get('validation_type'), rule.get('detail_code')):
        key = str(candidate or '').strip().lower()
        for prefix in ('seg_ldy_dryer_', 'seg_tv_', 'seg_ref_', 'seg_ldy_', 'seg_'):
            if key.startswith(prefix):
                key = key[len(prefix):]
                break
        key = _RULE_ALIASES.get(key, key)
        if key in SEG_RULE_SPECS:
            return key
    return None


def _retailer_supported(rule_key, retailer):
    if display_seg_retailer(retailer) == 'Expert':
        return rule_key in {
            'rating_count_presence', 'review_count_match', 'final_original_price',
            'final_missing',
        }
    supported = SEG_RULE_SPECS[rule_key]['retailers']
    retailer_key = str(retailer or '').strip().casefold()
    return retailer_key in {value.casefold() for value in supported}


def _rule_applies_to_retailer(rule, retailer):
    if not _retailer_supported(rule['rule_key'], retailer):
        return False
    if (display_seg_retailer(retailer) == 'OTTO'
            and rule.get('_exclude_otto')):
        return False
    if (display_seg_retailer(retailer) == 'Expert'
            and rule.get('_exclude_expert')):
        return False
    if rule.get('_all_retailers'):
        return True
    retailer_key = str(retailer or '').strip().casefold()
    return retailer_key in {
        str(value or '').strip().casefold()
        for value in rule.get('_retailers', [])
    }


def load_active_seg_rules(cursor, product_line):
    """Load active SEG metadata; stored query text is never executed."""
    key = normalize_seg_product_line(product_line)
    source = get_seg_source(key)
    cursor.execute("""
        SELECT id, detail_code, detail_name, section_code, section_name,
               table_name, date_column, product_line, retailer,
               field1, field2, validation_type,
               error_message, select_fields, query, sort_order
        FROM monitoring_validation_rules
        WHERE rule_type = 'crossfield'
          AND is_active = TRUE
          AND section_code = %s
          AND table_name = %s
        ORDER BY sort_order, id
    """, (source['section_code'], source['table_name']))
    columns = (
        'rule_id', 'detail_code', 'detail_name', 'section_code',
        'section_name', 'table_name', 'date_column', 'product_line',
        'retailer', 'field1', 'field2', 'validation_type', 'error_message',
        'select_fields', 'query', 'sort_order',
    )
    rules_by_key = OrderedDict()
    for raw in cursor.fetchall():
        row = dict(raw) if isinstance(raw, dict) else dict(zip(columns, raw))
        if 'rule_id' not in row and 'id' in row:
            row['rule_id'] = row['id']
        rule_key = _resolve_rule_key(row)
        if not rule_key:
            continue
        if key == 'seg_ldy_dryer' and rule_key not in MEDIAMARKT_DRYER_RULES:
            continue

        spec = SEG_RULE_SPECS[rule_key]
        if rule_key in amazon_review_history.RULE_SPECS:
            if 'Amazon' not in source['retailers']:
                continue
            row.update(amazon_review_history.rule_fields(rule_key))
        configured_retailer = str(row.get('retailer') or 'ALL').strip()
        expert_rule = display_seg_retailer(configured_retailer) == 'Expert'
        if (
            configured_retailer.upper() != 'ALL'
            and not _retailer_supported(rule_key, configured_retailer)
        ):
            continue

        configured_fields = [
            field.strip()
            for field in str(row.get('select_fields') or '').split('|')
            if field.strip()
        ]
        display_fields = []
        for field_group in configured_fields + list(spec['display_fields']):
            for field in str(field_group or '').split('|'):
                field = field.strip()
                if expert_rule and field == 'savings':
                    continue
                if field and field not in display_fields:
                    display_fields.append(field)

        row.update({
            'rule_key': rule_key,
            'detail_name': row.get('detail_name') or spec['detail_name'],
            'field1': row.get('field1') or spec['field1'],
            'field2': row.get('field2') or spec['field2'],
            'validation_type': rule_key,
            'error_message': row.get('error_message') or spec['error_message'],
            'select_fields': '|'.join(display_fields),
            '_source_rule_ids': [row['rule_id']],
            '_all_retailers': configured_retailer.upper() == 'ALL',
            '_retailers': (
                [] if configured_retailer.upper() == 'ALL'
                else [configured_retailer]
            ),
        })
        if expert_rule and rule_key == 'final_missing':
            row.update({
                'detail_name': '원가 존재 시 판매가 확인',
                'field2': 'original_sku_price',
                'error_message': '원가가 있는데 final_sku_price가 NULL 또는 빈값입니다.',
            })
        if rule_key == 'review_body_decrease':
            row['detail_name'] = spec['detail_name']
            row['error_message'] = spec['error_message']
        merge_key = (
            (rule_key, 'expert' if expert_rule else 'shared')
            if rule_key in EXPERT_PRICE_RULES else rule_key
        )
        # Keep new dryer approvals and rule IDs separate from existing retailers.
        if key == 'seg_ldy_dryer' and display_seg_retailer(configured_retailer) == 'OTTO':
            merge_key = (rule_key, 'otto')
        existing = rules_by_key.get(merge_key)
        if existing is None:
            rules_by_key[merge_key] = row
            continue

        if row['rule_id'] not in existing['_source_rule_ids']:
            existing['_source_rule_ids'].append(row['rule_id'])
        existing['_all_retailers'] = (
            existing['_all_retailers'] or row['_all_retailers']
        )
        for retailer in row['_retailers']:
            if retailer.casefold() not in {
                value.casefold() for value in existing['_retailers']
            }:
                existing['_retailers'].append(retailer)
        merged_fields = existing['select_fields'].split('|')
        for field in display_fields:
            if field not in merged_fields:
                merged_fields.append(field)
        existing['select_fields'] = '|'.join(filter(None, merged_fields))

    for rule_key in EXPERT_PRICE_RULES:
        if (rule_key, 'expert') in rules_by_key and (rule_key, 'shared') in rules_by_key:
            rules_by_key[(rule_key, 'shared')]['_exclude_expert'] = True

    if key == 'seg_ldy_dryer':
        for merge_key, rule in rules_by_key.items():
            if merge_key != (rule['rule_key'], 'otto'):
                # Legacy ALL rules predate OTTO dryer onboarding.
                rule['_exclude_otto'] = True

    return list(rules_by_key.values())


def _date_contract(inspection_date, source):
    contract = resolve_monitoring_date(
        inspection_date, 'SEG', source['source_key']
    )
    contract['source_date_value'] = date.fromisoformat(contract['source_date'])
    return contract


def load_latest_seg_rows(
        cursor, inspection_date, product_line, from_date=None, review_items=None):
    """Load each source day's latest retailer MAIN batch and MAIN+BSR rows."""
    key = normalize_seg_product_line(product_line)
    source = get_seg_source(key)
    end_contract = _date_contract(inspection_date, source)
    start_contract = _date_contract(from_date or inspection_date, source)
    start_date = start_contract['source_date']
    end_date = end_contract['source_date']
    if key == 'seg_ldy_dryer' and end_date < str(EXPERT_START_DATE):
        return []
    if review_items is not None and not source.get('has_page_type', True):
        return []  # Dryer sources do not collect review bodies or page_type.
    table_name = source['table_name']
    date_column = source['date_column']
    source_date_sql = raw_source_date_sql('source.' + date_column)
    source_country = country_scope(source).replace('%s', "'SEG'")
    retailers = active_retailers(source, end_date)
    select_sql = 'source.*'
    order_sql = (f'{source_date_sql}, '
                 'LOWER(BTRIM(CAST(source.account_name AS TEXT))), source.id')
    item_scope = ''
    params = [start_date, end_date, start_date, end_date]
    if review_items is not None:
        identities = sorted({
            (str(retailer).strip().casefold(), str(item).strip())
            for retailer, item in review_items
            if display_seg_retailer(retailer) in SEG_EQUAL_REVIEW_RETAILERS
            and item is not None and str(item).strip()
        })
        if not identities:
            return []
        if not 0 <= (date.fromisoformat(end_date) - date.fromisoformat(start_date)).days < SEG_REVIEW_LOOKBACK_DAYS:
            raise ValueError('SEG review comparison query must be limited to five days')
        retailers = sorted({retailer for retailer, _ in identities})
        select_sql = ', '.join(f'source.{column}' for column in (
            'id', 'account_name', 'item', 'sku', 'retailer_sku_name',
            'page_type', 'batch_id', date_column, 'count_of_reviews',
            'count_of_star_ratings', 'star_rating', 'detailed_review_content', 'product_url',
        ))
        identity_sql = ('LOWER(BTRIM(CAST(source.account_name AS TEXT))), '
                        'BTRIM(CAST(source.item AS TEXT))')
        select_sql = f'DISTINCT ON ({identity_sql}) ' + select_sql
        order_sql = (f'{identity_sql}, {source_date_sql} DESC, '
                     "(LOWER(BTRIM(CAST(source.page_type AS TEXT))) = 'main') DESC, source.id DESC")
        placeholders = ', '.join(['(%s, %s)'] * len(identities))
        item_scope = (
            'AND (LOWER(BTRIM(CAST(source.account_name AS TEXT))), '
            f'BTRIM(CAST(source.item AS TEXT))) IN ({placeholders})'
        )
        params.extend(value for identity in identities for value in identity)
    retailers_sql = ', '.join(
        "'" + retailer.casefold().replace("'", "''") + "'"
        for retailer in retailers
    )
    redirect_scope = (
        "AND (LOWER(BTRIM(CAST(source.account_name AS TEXT))) <> 'amazon' "
        "OR source.redirect IS NOT TRUE)"
        if source.get('has_redirect') and review_items is None else ''
    )
    expert_start_scope = ' '.join(
        "AND (LOWER(BTRIM(CAST(source.account_name AS TEXT))) <> "
        f"'{name.lower()}' OR {source_date_sql} >= '{retailer_start_date(source, name)}')"
        for name in retailers if retailer_start_date(source, name)
    )
    # Materialize the ranking once: an inlined nested-loop join otherwise
    # repeats the same aggregation/window sort for every matching source row.
    cursor.execute(f"""
        WITH main_batches AS (
            SELECT
                {source_date_sql} AS source_date,
                source.account_name,
                source.batch_id,
                MAX(source.id) AS max_id
            FROM {table_name} source
            WHERE {source_date_sql} >= %s
              AND {source_date_sql} <= %s
              AND {source_country}
              AND LOWER(BTRIM(CAST(source.account_name AS TEXT)))
                  IN ({retailers_sql})
              {record_scope(source, end_date, anchor=True)}
              {expert_start_scope}
              {redirect_scope}
            GROUP BY {source_date_sql}, source.account_name, source.batch_id
        ), ranked_batches AS MATERIALIZED (
            SELECT source_date, account_name, batch_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY source_date,
                                    LOWER(BTRIM(CAST(account_name AS TEXT)))
                       ORDER BY max_id DESC
                   ) AS batch_rank
            FROM main_batches
        )
        SELECT {select_sql}
        FROM {table_name} source
        JOIN ranked_batches latest
          ON latest.source_date = {source_date_sql}
         AND LOWER(BTRIM(CAST(latest.account_name AS TEXT))) =
             LOWER(BTRIM(CAST(source.account_name AS TEXT)))
         AND latest.batch_id IS NOT DISTINCT FROM source.batch_id
         AND latest.batch_rank = 1
        WHERE {source_date_sql} >= %s
          AND {source_date_sql} <= %s
          AND {source_country}
          {record_scope(source, end_date)}
          {expert_start_scope}
          {redirect_scope}
          {item_scope}
        ORDER BY {order_sql}
    """, tuple(params))
    return _rows_as_dicts(cursor)


def load_seg_review_history(cursor, target_date, product_line, rows):
    if not get_seg_source(product_line).get('has_page_type', True):
        return []
    identities = {
        identity for row in rows
        if display_seg_retailer(row.get('account_name')) in SEG_EQUAL_REVIEW_RETAILERS
        for identity in [_detail_row_item_key(row)] if identity is not None
    }
    if not identities:
        return []
    return load_latest_seg_rows(
        cursor, target_date - timedelta(days=1), product_line,
        from_date=target_date - timedelta(days=SEG_REVIEW_LOOKBACK_DAYS),
        review_items=identities,
    )


def _load_normal_corrections(
        cursor, inspection_date, table_name, rule_ids=None):
    params = [str(inspection_date), table_name]
    rule_filter = ''
    if rule_ids:
        placeholders = ', '.join(['%s'] * len(rule_ids))
        rule_filter = f' AND rule_id IN ({placeholders})'
        params.extend(rule_ids)
    cursor.execute(f"""
        SELECT record_id, column_name, memo, reason, created_id, created_at,
               rule_id
        FROM monitoring_corrections
        WHERE layer = 3
          AND correction_type = 'cross_field'
          AND crawl_date = %s
          AND status = 'normal'
          AND table_name = %s
          {rule_filter}
    """, params)
    columns = (
        'record_id', 'column_name', 'memo', 'reason', 'created_id',
        'created_at', 'rule_id',
    )
    return [
        dict(raw) if isinstance(raw, dict) else dict(zip(columns, raw))
        for raw in cursor.fetchall()
    ]


def build_seg_crossfield_result(
        cursor, inspection_date, product_line, from_date=None, rule_id=None):
    key = normalize_seg_product_line(product_line)
    source = get_seg_source(key)
    contract = _date_contract(inspection_date, source)
    rules = load_active_seg_rules(cursor, key)
    # Detail requests select just one rule, but routing depends on all active rules.
    missing_rule_active = any(r['rule_key'] == amazon_review_history.MISSING_KEY for r in rules)
    if rule_id is not None:
        rules = [rule for rule in rules if str(rule['rule_id']) == str(rule_id)]
    start_day = from_date or inspection_date
    needs_previous = any(rule['rule_key'] == 'review_body_decrease' for rule in rules)
    rows = load_latest_seg_rows(
        cursor, inspection_date, key,
        from_date=from_date,
    )
    rows = [row for row in rows
            if str(start_day) <= _detail_row_source_date(row, source['date_column']) <= str(inspection_date)]
    rows, page_exclusions = exclude_page_absent_records(
        cursor, inspection_date, rows, table_name=source['table_name'],
        country='SEG', product_line=source['category'],
    )
    comparison_data = load_seg_review_history(cursor, start_day, key, rows) if needs_previous else []
    previous_rows = _previous_body_rows(comparison_data + rows, source['date_column']) if needs_previous else {}
    amazon_findings, amazon_evidence = amazon_review_history.load_findings(
        cursor, 'SEG', key, rows, date_of=_detail_row_source_date, parse_number=parse_seg_number,
        missing_rule_active=missing_rule_active,
    ) if any(rule['rule_key'] == amazon_review_history.RULE_KEY for rule in rules) else ({}, [])
    amazon_evidence_by_item = {}
    for evidence in amazon_evidence:
        amazon_evidence_by_item.setdefault(_detail_row_item_key(evidence), []).append(evidence)
    rule_ids = [
        rule_id
        for rule in rules
        for rule_id in rule.get('_source_rule_ids', [rule['rule_id']])
    ]
    corrections = _load_normal_corrections(
        cursor, inspection_date, source['table_name'], rule_ids,
    ) if rules else []
    normal_pairs = {
        (str(correction['record_id']), str(correction['rule_id']))
        for correction in corrections
    }

    selected_key = rules[0]['rule_key'] if phase2_enabled() and rule_id is not None and rules else None
    evaluations = {
        str(row.get('id')): evaluate_seg_row(row, key, selected_key)
        for row in rows
    }
    retailer_rows = {}
    for row in rows:
        retailer = display_seg_retailer(row.get('account_name')) or 'Unknown'
        row['account_name'] = retailer
        retailer_rows.setdefault(retailer, []).append(row)

    rule_results = []
    finding_count = 0
    failed_record_ids = set()
    review_record_ids = set()
    review_finding_count = 0
    now = datetime.now(_KST)
    for rule in rules:
        error_details = []
        review_details = []
        comparison_rows = {}
        missing_comparison_count = 0
        for row in rows:
            retailer = display_seg_retailer(
                row.get('account_name')
            ) or 'Unknown'
            row_id = str(row.get('id'))
            if not _rule_applies_to_retailer(rule, retailer):
                continue
            source_rule_ids = {
                str(rule_id)
                for rule_id in rule.get(
                    '_source_rule_ids', [rule['rule_id']]
                )
            }
            if any((row_id, rule_id) in normal_pairs
                   for rule_id in source_rule_ids):
                continue
            detail = dict(row)
            if rule['rule_key'] == amazon_review_history.RULE_KEY:
                finding = amazon_findings.get(row_id)
                if not finding:
                    continue
                detail.update(finding)
                for evidence in amazon_evidence_by_item.get(_detail_row_item_key(row), []):
                    comparison_rows[str(evidence['id'])] = evidence
            elif rule['rule_key'] == 'review_body_count':
                issue = evaluate_seg_review_body(row)
                if not issue:
                    continue
                detail.update({
                    'issue_type': issue, 'review_body_count': _body_count(row),
                    'validation_tag': f'확인 필요: {issue}',
                    'rule_key': rule['rule_key'], 'finding_level': 'review_needed',
                })
                review_details.append(detail)
                review_record_ids.add(row_id)
                continue
            elif rule['rule_key'] == 'review_body_decrease':
                previous = previous_rows.get(row_id)
                finding_level = _review_body_decrease_level(row, previous)
                if not _review_collection_complete(
                    _detail_row_source_date(row, source['date_column']), now,
                ):
                    continue
                if not previous:
                    missing_comparison_count += 1
                    continue
                if not finding_level:
                    continue
                current_count = _body_count(row)
                previous_count = _body_count(previous) if previous else None
                detail.update({
                    'review_body_count': current_count,
                    'previous_review_body_count': previous_count,
                    'previous_source_date': _detail_row_source_date(previous, source['date_column']),
                })
                comparison_rows[str(previous['id'])] = {
                    **previous, 'review_body_count': previous_count,
                }
                if finding_level == 'review_needed':
                    issue = ('리뷰 수 0 · 리뷰본문 0으로 감소' if current_count == 0
                             and parse_seg_number(row.get('count_of_reviews')) == 0
                             else '비교일 리뷰 수 0 · 본문 감소 확인')
                    detail.update({
                        'issue_type': issue, 'validation_tag': f'확인 필요: {issue}',
                        'rule_key': rule['rule_key'], 'finding_level': finding_level,
                    })
                    review_details.append(detail)
                    review_record_ids.add(row_id)
                    continue
            elif rule['rule_key'] not in evaluations[row_id]:
                continue
            detail.setdefault('validation_tag', rule['error_message'])
            detail['rule_key'] = rule['rule_key']
            detail['finding_level'] = 'anomaly'
            error_details.append(detail)
            failed_record_ids.add(row_id)

        result = dict(rule)
        result['error_details'] = error_details
        result['error_count'] = len(error_details)
        result['review_details'] = review_details
        result['review_count'] = len(review_details)
        result['comparison_rows'] = list(comparison_rows.values())
        result['missing_comparison_count'] = missing_comparison_count
        rule_results.append(result)
        finding_count += len(error_details)
        review_finding_count += len(review_details)

    retailer_summaries = []
    for retailer, source_rows in sorted(retailer_rows.items()):
        rules_summary = []
        retailer_error_count = 0
        retailer_failed_records = set()
        retailer_review_records = set()
        retailer_review_count = 0
        for result in rule_results:
            if not _rule_applies_to_retailer(result, retailer):
                continue
            details = [
                detail for detail in result['error_details']
                if detail.get('account_name') == retailer
            ]
            retailer_error_count += len(details)
            retailer_failed_records.update(
                str(detail.get('id')) for detail in details
            )
            review_details = [detail for detail in result['review_details']
                              if detail.get('account_name') == retailer]
            retailer_review_count += len(review_details)
            retailer_review_records.update(str(detail['id']) for detail in review_details)
            rules_summary.append({
                'rule_id': result['rule_id'],
                'detail_code': result['detail_code'],
                'detail_name': result['detail_name'],
                'error_count': len(details),
                'review_count': len(review_details),
            })
        batch_ids = sorted({
            str(row.get('batch_id') or '') for row in source_rows
        })
        retailer_summaries.append({
            'retailer': retailer,
            'batch_id': batch_ids[-1] if batch_ids else '',
            'total_checked': len(source_rows),
            'failed_records': len(retailer_failed_records),
            'total_errors': retailer_error_count,
            'review_needed_records': len(retailer_review_records - retailer_failed_records),
            'total_review_needed': retailer_review_count,
            'rules': rules_summary,
        })

    return {
        'date': str(inspection_date),
        'inspection_date': contract['inspection_date'],
        'source_date': contract['source_date'],
        'offset_days': contract['offset_days'],
        'configured': bool(rules),
        'product_line': key,
        'label': source['display_name'],
        'table_name': source['table_name'],
        'date_col': source['date_column'],
        'total_checked': len(rows),
        'failed_records': len(failed_record_ids),
        'total_anomalies': finding_count,
        'review_needed_records': len(review_record_ids - failed_record_ids),
        'total_review_needed': review_finding_count,
        'passed_records': max(0, len(rows) - len(failed_record_ids | review_record_ids)),
        'rule_results': rule_results,
        'retailers': retailer_summaries,
        'source_rows': rows,
        'normal_corrections': corrections,
        'page_exclusions': page_exclusions,
    }


def _display_sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def build_seg_display_query(
        inspection_date, product_line, rule, days=1, retailer=None,
        retailers=None, retailer_item_pairs=None, comparison_record_ids=None):
    """Build a compact copy-only SEG item-history query."""
    key = normalize_seg_product_line(product_line)
    source = get_seg_source(key)
    day_count = min(30, max(1, int(days)))
    date_column = source['date_column']
    if rule['rule_key'] == amazon_review_history.RULE_KEY:
        day_count += amazon_review_history.LOOKBACK_DAYS

    scoped_retailers = (
        [retailer] if retailer is not None else list(retailers or [])
    )
    scoped_retailers.extend(pair[0] for pair in (retailer_item_pairs or [])
                            if isinstance(pair, (list, tuple)) and len(pair) == 2)
    if not scoped_retailers and not rule.get('_all_retailers'):
        scoped_retailers = list(rule.get('_retailers') or [])
    expert_only = bool(scoped_retailers) and all(
        display_seg_retailer(value) == 'Expert' for value in scoped_retailers
    )

    select_columns = ['id', 'item', 'sku', 'retailer_sku_name']
    spec = SEG_RULE_SPECS[rule['rule_key']]
    for field_group in (
        *spec['display_fields'], date_column, 'product_url'
    ):
        for column in str(field_group or '').split('|'):
            column = column.strip()
            if expert_only and column == 'savings':
                continue
            if column in _DISPLAY_QUERY_COLUMNS and column not in select_columns:
                select_columns.append(column)
    select_sql = ',\n'.join(f'    {column}' for column in select_columns)

    pair_values = sorted({
        (
            'expert' if str(pair[0]).strip().casefold() == 'expert' else str(pair[0]).strip(),
            None if pair[1] is None or str(pair[1]) == '' else str(pair[1]),
        )
        for pair in (retailer_item_pairs or [])
        if isinstance(pair, (list, tuple)) and len(pair) == 2
        and str(pair[0] or '').strip()
    }, key=lambda pair: (pair[0].lower(), pair[1] or ''))
    retailer_values = [retailer] if retailer is not None else list(
        retailers or []
    )
    retailer_values.extend(pair[0] for pair in pair_values)
    retailer_values = sorted({
        'expert' if str(value).strip().casefold() == 'expert' else str(value).strip() for value in retailer_values
        if str(value or '').strip()
    })

    filters = []
    if pair_values:
        pair_groups = OrderedDict()
        for pair_retailer, item in pair_values:
            pair_groups.setdefault(pair_retailer, []).append(item)
        pair_clauses = []
        for pair_retailer, pair_items in pair_groups.items():
            item_values = sorted({
                item for item in pair_items if item is not None
            })
            item_clauses = []
            if item_values:
                literals = ', '.join(
                    _display_sql_literal(item) for item in item_values
                )
                item_clauses.append(f'item IN ({literals})')
            if any(item is None for item in pair_items):
                item_clauses.append(
                    "(item IS NULL OR TRIM(item) = '')"
                )
            item_scope = ' OR '.join(item_clauses)
            retailer_scope = (
                f"account_name = "
                f"{_display_sql_literal(pair_retailer)}"
            )
            if len(pair_groups) == 1:
                filters.extend((retailer_scope, f'({item_scope})' if len(item_clauses) > 1 else item_scope))
            else:
                pair_clauses.append(f'({retailer_scope} AND ({item_scope}))')
        if pair_clauses:
            filters.append('(\n    ' + '\n OR '.join(pair_clauses) + '\n  )')
    elif retailer_values:
        retailer_clauses = [
            f'account_name = {_display_sql_literal(value)}'
            for value in retailer_values
        ]
        filters.append('(' + ' OR '.join(retailer_clauses) + ')')

    target_day = date.fromisoformat(str(inspection_date))
    start_day = target_day - timedelta(days=day_count - 1)
    date_expr = date_column
    date_filter = (f"{date_expr} >= '{start_day.isoformat()}'\n"
                   f"  AND {date_expr} < '{(target_day + timedelta(days=1)).isoformat()}'")
    comparison_ids = sorted({int(value) for value in (comparison_record_ids or [])
                             if re.fullmatch(r'[0-9]+', str(value))})
    if comparison_ids:
        date_filter = ('((' + date_filter + ') OR id IN ('
                       + ', '.join(str(value) for value in comparison_ids) + '))')
    filters.extend((date_filter, "country = 'SEG'"))
    if source.get('has_redirect'):
        filters.append("(account_name <> 'Amazon' OR redirect IS NOT TRUE)")
    where = '\n  AND '.join(filters)
    return f"""SELECT
{select_sql}
FROM {source['table_name']}
WHERE {where}
ORDER BY item, {date_column};"""


def get_seg_cross_field_summary(cursor, inspection_date, product_line):
    result = build_seg_crossfield_result(
        cursor, inspection_date, product_line
    )
    rule_summary = []
    available_retailers = [
        summary['retailer'] for summary in result['retailers']
        if summary.get('retailer')
    ]
    for rule in result['rule_results']:
        error_rows = (rule.get('error_details') or []) + (rule.get('review_details') or [])
        pairs = [
            (
                str(row.get('account_name')).strip(),
                None if row.get('item') is None or str(row.get('item')) == ''
                else str(row.get('item')),
            )
            for row in error_rows
            if str(row.get('account_name') or '').strip()
        ]
        applicable_retailers = [
            retailer for retailer in available_retailers
            if _rule_applies_to_retailer(rule, retailer)
        ]
        spec = SEG_RULE_SPECS[rule['rule_key']]
        scoped_retailers = sorted({pair[0] for pair in pairs})
        if not scoped_retailers:
            scoped_retailers = [
                retailer for retailer in available_retailers
                if _rule_applies_to_retailer(rule, retailer)
            ]
        if not pairs and not scoped_retailers:
            continue
        rule_summary.append({
            'rule_id': rule['rule_id'],
            'detail_code': rule['detail_code'],
            'detail_name': rule['detail_name'],
            'field1': rule['field1'],
            'field2': rule.get('field2'),
            'validation_type': rule['rule_key'],
            'retailers': applicable_retailers,
            'guide_name': spec['detail_name'],
            'guide_description': (
                rule['error_message']
                if rule['rule_key'] == 'final_missing'
                and rule.get('_retailers') == ['Expert']
                else spec.get('guide_description', spec['error_message'])
            ),
            'error_message': rule['error_message'],
            'error_count': rule['error_count'],
            'review_count': rule['review_count'],
            'missing_comparison_count': rule['missing_comparison_count'],
            'query': build_seg_display_query(
                inspection_date, result['product_line'], rule,
                days=3,
                retailers=[] if pairs else scoped_retailers,
                retailer_item_pairs=pairs,
                comparison_record_ids=[row['id'] for row in rule['comparison_rows']],
            ),
            'select_fields': rule.get('select_fields') or '',
        })

    return {
        'date': result['date'],
        'inspection_date': result['inspection_date'],
        'source_date': result['source_date'],
        'offset_days': result['offset_days'],
        'configured': result['configured'],
        'product_line': result['product_line'].upper(),
        'label': result['label'],
        'total_checked': result['total_checked'],
        'failed_records': result['failed_records'],
        'total_anomalies': result['total_anomalies'],
        'review_needed_records': result['review_needed_records'],
        'total_review_needed': result['total_review_needed'],
        'passed_records': result['passed_records'],
        'rule_summary': rule_summary,
        'table_name': result['table_name'],
        'date_col': result['date_col'],
        'no_review_texts': SEG_NO_REVIEW_TEXT,
        'guide_notes': [
            'Amazon 최종가가 Höherer Preis als üblich 또는 Derzeit nicht verfügbar.이면 가격 관련 검사를 제외합니다.',
        ] if 'Amazon' in available_retailers else [],
        'retailers': result['retailers'],
        'page_exclusions': result['page_exclusions'],
    }


def _detail_row_source_date(row, date_column):
    value = row.get(date_column)
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value or '').strip()[:10]


def _detail_row_item_key(row):
    retailer = str(row.get('account_name') or '').strip().casefold()
    item = str(row.get('item') or '').strip()
    if not retailer or not item:
        return None
    return retailer, item


def get_seg_cross_field_rule_detail(
        cursor, inspection_date, product_line, rule_id, days=1):
    day_count = min(30, max(1, int(days)))
    from_date = inspection_date - timedelta(days=day_count - 1)
    result = build_seg_crossfield_result(
        cursor, inspection_date, product_line, from_date=from_date, rule_id=rule_id,
    )
    selected = next((
        rule for rule in result['rule_results']
        if str(rule['rule_id']) == str(rule_id)
    ), None)
    if not selected:
        return {'found': False}

    anomalies = build_detail_history(
        result['source_rows'], selected['error_details'] + selected.get('review_details', []),
        result['source_date'], result['date_col'], days,
        date_of=_detail_row_source_date,
        comparison_rows=selected['comparison_rows'],
    )
    if selected['rule_key'] in amazon_review_history.RULE_SPECS:
        for row in anomalies:
            row.pop('count_of_reviews', None)
    comparison_rows = [row for row in anomalies if row['row_role'] == 'comparison_history']
    if selected['rule_key'] in ('review_body_count', 'review_body_decrease'):
        for row in anomalies:
            row['review_body_count'] = _body_count(row)
    retailers = sorted({
        display_seg_retailer(row.get('account_name')) or 'Unknown'
        for row in anomalies
    })
    editable_columns = set()
    retailer_columns = {}
    for retailer in retailers:
        columns = set(get_seg_crossfield_editable_columns(
            result['product_line'], retailer,
        ))
        if selected['rule_key'] in amazon_review_history.RULE_SPECS:
            columns.discard('count_of_reviews')
        editable_columns.update(columns)
        retailer_columns[retailer] = sorted(columns)

    selected_rule_ids = {
        str(source_rule_id)
        for source_rule_id in selected.get(
            '_source_rule_ids', [selected['rule_id']]
        )
    }
    corrections = [
        correction for correction in result['normal_corrections']
        if str(correction['rule_id']) in selected_rule_ids
    ]
    normal_reviews = {}
    normal_record_ids = set()
    for correction in corrections:
        record_id = str(correction['record_id'])
        normal_record_ids.add(record_id)
        payload = {
            'memo': correction.get('memo') or '',
            'reason': correction.get('reason') or '',
            'created_id': correction.get('created_id') or '',
            'created_at': str(correction.get('created_at') or ''),
        }
        normal_reviews[
            f"{record_id}_{correction['column_name']}"
        ] = payload
        for column in editable_columns:
            normal_reviews.setdefault(f'{record_id}_{column}', payload)

    retailer_summary = {}
    for row in anomalies:
        retailer = display_seg_retailer(
            row.get('account_name')
        ) or 'Unknown'
        summary = retailer_summary.setdefault(
            retailer, {'count': 0, 'review_count': 0, 'items': []}
        )
        item = str(row.get('item') or '')
        if item and item not in summary['items']:
            summary['items'].append(item)
        if (
            row.get('row_role') == 'target'
            and str(row.get('id')) not in normal_record_ids
        ):
            count_key = 'review_count' if row.get('finding_level') == 'review_needed' else 'count'
            summary[count_key] += 1

    retailer_pairs = {retailer: [] for retailer in retailer_summary}
    for row in anomalies:
        retailer = display_seg_retailer(
            row.get('account_name')
        ) or 'Unknown'
        retailer_pairs.setdefault(retailer, []).append((
            retailer,
            None if row.get('item') is None or str(row.get('item')) == ''
            else str(row.get('item')),
        ))
    display_queries = {
        retailer: build_seg_display_query(
            inspection_date, result['product_line'], selected,
            days=day_count, retailer=retailer,
            retailer_item_pairs=retailer_pairs.get(retailer, []),
            comparison_record_ids=[row['id'] for row in comparison_rows
                                   if display_seg_retailer(row.get('account_name')) == retailer],
        )
        for retailer in retailer_summary
    }

    return {
        'found': True,
        'date': result['date'],
        'inspection_date': result['inspection_date'],
        'source_date': result['source_date'],
        'offset_days': result['offset_days'],
        'days': day_count,
        'product_line': result['product_line'].upper(),
        'rule_id': selected['rule_id'],
        'detail_code': selected['detail_code'],
        'field1': selected['field1'],
        'field2': selected.get('field2'),
        'validation_type': selected['rule_key'],
        'error_message': selected['error_message'],
        'total_anomalies': sum(
            item['count'] for item in retailer_summary.values()
        ),
        'total_review_needed': sum(item['review_count'] for item in retailer_summary.values()),
        'missing_comparison_count': selected['missing_comparison_count'],
        'total_findings': sum(item['count'] + item['review_count'] for item in retailer_summary.values()),
        'retailer_summary': retailer_summary,
        'anomalies': anomalies,
        'select_fields': selected.get('select_fields') or '',
        'table_name': result['table_name'],
        'date_col': result['date_col'],
        'editable_columns': sorted(editable_columns),
        'normal_reviews': normal_reviews,
        'retailer_columns': retailer_columns,
        'query': build_seg_display_query(
            inspection_date, result['product_line'], selected,
            days=day_count,
            comparison_record_ids=[row['id'] for row in comparison_rows],
        ),
        'queries': display_queries,
    }
