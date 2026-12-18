"""Amazon review-body checks shared by SEA, SEG and SIEL."""
from collections import defaultdict
from datetime import date, timedelta

from apps.common.seg_retail import get_seg_source
from apps.common.siel_retail import SIEL_BUSINESS_TIMEZONE, get_siel_source
from apps.common.sea_retail import get_sea_retail_source

RULE_KEY = 'amazon_review_body_history'
MISSING_KEY = 'amazon_review_body_missing'
UNEXPECTED_KEY = 'amazon_review_body_unexpected'
LOOKBACK_DAYS = 10
EMPTY_VALUES = ('', '-', 'none', 'null', 'n/a')
EMPTY_BODY_VALUES = (*EMPTY_VALUES, 'no customer reviews', 'no reviews', 'no ratings yet', 'not yet reviewed')
MAX_EMPTY_LENGTH = max(map(len, EMPTY_BODY_VALUES))
BODY_FIELDS = ('star_rating', 'count_of_star_ratings', 'detailed_review_content')
BODY_SPEC = {
    'field1': 'detailed_review_content',
    'field2': 'star_rating|count_of_star_ratings',
    'retailers': ('Amazon',),
    'display_fields': BODY_FIELDS,
}
RULE_SPEC = {
    **BODY_SPEC,
    'detail_name': 'Amazon 최근 10일 이력 기준 리뷰본문 누락',
    'guide_description': (
        '현재 본문이 없고 이전 10일 중 본문이 있었거나, 수집 이력 없이 별점이 양수이고 별점 수가 1건 이상이면 이상입니다. '
        '별점 수 5건 이상 누락 규칙에서 검출하는 건은 제외합니다.'
    ),
    'display_fields': ('issue_type', *BODY_FIELDS, 'previous_source_date'),
    'error_message': '최근 10일 내 본문이 있었거나 수집 이력 없이 별점과 별점 수가 있는데 리뷰본문이 없습니다.',
}
RULE_SPECS = {
    RULE_KEY: RULE_SPEC,
    MISSING_KEY: {
        **BODY_SPEC,
        'detail_name': 'Amazon 별점 수 5건 이상 리뷰본문 누락',
        'error_message': '별점이 0보다 크고 별점 수가 5건 이상인데 리뷰본문이 없습니다.',
    },
    UNEXPECTED_KEY: {
        **BODY_SPEC,
        'detail_name': 'Amazon 리뷰 없음 상태에서 리뷰본문 존재',
        'error_message': '별점이 No customer reviews 또는 0이거나 별점 수가 0인데 리뷰본문이 있습니다.',
    },
}


def rule_fields(key):
    """Override older DB metadata that included the review count."""
    spec = RULE_SPECS[key]
    return {
        'field1': spec['field1'], 'field2': spec['field2'],
        'error_message': spec['error_message'],
        'select_fields': '|'.join(spec['display_fields']),
    }


def has_body(value):
    if value is None:
        return False
    text = str(value).strip()
    return len(text) > MAX_EMPTY_LENGTH or text.lower() not in EMPTY_BODY_VALUES


def eligible(row):
    return (str(row.get('account_name') or '').strip().casefold() == 'amazon'
            and row.get('redirect') is not True
            and str(row.get('page_type') or '').strip().casefold() in ('main', 'bsr'))


def requires_body(rating, stars):
    return rating is not None and rating > 0 and stars is not None and stars >= 5


def body_rule(row, rating, stars):
    if not eligible(row):
        return None
    if has_body(row.get('detailed_review_content')):
        if (rating == 0 or stars == 0
                or str(row.get('star_rating')).strip().casefold() == 'no customer reviews'):
            return UNEXPECTED_KEY
    elif requires_body(rating, stars):
        return MISSING_KEY
    return None


def _item(row):
    value = str(row.get('item') or '').strip()
    return value if value.lower() not in EMPTY_VALUES else ''


def _dict_rows(cursor):
    columns = [column[0] for column in (cursor.description or ())]
    return [dict(row) if isinstance(row, dict) else dict(zip(columns, row)) for row in cursor.fetchall()]


def load_findings(cursor, country, product_line, rows, *, date_of, parse_number,
                  missing_rule_active=False):
    source = {'SEG': get_seg_source, 'SIEL': get_siel_source, 'SEA': get_sea_retail_source}[country](product_line)
    if 'Amazon' not in source['retailers']:
        return {}, []
    column = source['date_column']
    candidates = []
    for row in rows:
        if not eligible(row) or has_body(row.get('detailed_review_content')) or not _item(row):
            continue
        # Route before corrections so a confirmed finding never resurfaces under history.
        if missing_rule_active and requires_body(
                parse_number(row.get('star_rating')), parse_number(row.get('count_of_star_ratings'))):
            continue
        candidates.append(row)
    if not candidates:
        return {}, []
    days = [date.fromisoformat(date_of(row, column)) for row in candidates]
    start, end = min(days) - timedelta(days=LOOKBACK_DAYS), max(days)
    items = sorted({_item(row) for row in candidates})
    table = source['table_name']
    if country in ('SEG', 'SEA'):
        day_sql = f'LEFT(BTRIM(CAST(source.{column} AS TEXT)), 10)'
        range_sql = f'{day_sql} >= %s AND {day_sql} < %s'
    elif country == 'SIEL':
        day_sql = f"(source.{column} AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}')::date"
        range_sql = (f"source.{column} >= (%s::date::timestamp AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}') "
                     f"AND source.{column} < (%s::date::timestamp AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}')")
    country_sql = ("(UPPER(BTRIM(CAST(source.country AS TEXT))) = %s OR source.country IS NULL "
                   "OR BTRIM(CAST(source.country AS TEXT)) = '')" if country == 'SEA'
                   else 'UPPER(BTRIM(CAST(source.country AS TEXT))) = %s')
    item_sql = 'BTRIM(CAST(source.item AS TEXT))'
    body_sql = ("LOWER(BTRIM(COALESCE(CAST(source.detailed_review_content AS TEXT), ''), "
                "' ' || CHR(9) || CHR(10) || CHR(13))) <> ALL(%s)")
    # All valid MAIN/BSR collections count as history. Do not reduce history to
    # the most recent row: an older nonempty body inside the window is evidence.
    cursor.execute(f"""
        SELECT {item_sql} AS item, {day_sql} AS source_date,
               COUNT(*) AS history_rows,
               MAX(source.id) FILTER (WHERE {body_sql}) AS body_record_id
        FROM {table} source
        WHERE {range_sql}
          AND {country_sql}
          AND LOWER(BTRIM(CAST(source.account_name AS TEXT))) = 'amazon'
          AND LOWER(BTRIM(CAST(source.page_type AS TEXT))) IN ('main', 'bsr')
          AND source.redirect IS NOT TRUE
          AND {item_sql} = ANY(%s)
        GROUP BY {item_sql}, {day_sql}
    """, (list(EMPTY_BODY_VALUES), str(start), str(end), country, items))
    history = defaultdict(list)
    for old in _dict_rows(cursor):
        history[_item(old)].append(old)
    findings, evidence_ids = {}, set()
    for row, day in zip(candidates, days):
        lower = day - timedelta(days=LOOKBACK_DAYS)
        previous = [old for old in history[_item(row)]
                    if str(lower) <= str(old['source_date'])[:10] < str(day)]
        with_body = [old for old in previous if old['body_record_id'] is not None]
        evidence = max(with_body, key=lambda old: str(old['source_date'])) if with_body else None
        rating = parse_number(row.get('star_rating'))
        stars = parse_number(row.get('count_of_star_ratings'))
        if not evidence and (previous or rating is None or rating <= 0
                             or stars is None or stars < 1):
            continue
        issue = ('최근 10일 내 본문 존재 · 현재 본문 누락' if evidence
                 else '최근 10일 수집 이력 없음 · 별점/평가 수 존재 · 본문 누락')
        findings[str(row['id'])] = {
            'issue_type': issue, 'validation_tag': issue,
            'review_history_days': len(previous), 'review_history_start': str(lower),
            'review_history_end': str(day - timedelta(days=1)),
            'previous_source_date': str(evidence['source_date'])[:10] if evidence else None,
        }
        if evidence:
            evidence_ids.add(evidence['body_record_id'])
    if not evidence_ids:
        return findings, []
    cursor.execute(f"SELECT source.* FROM {table} source WHERE source.id = ANY(%s)", (sorted(evidence_ids),))
    return findings, _dict_rows(cursor)
