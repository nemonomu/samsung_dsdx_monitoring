from apps.common.dx_performance import phase2_enabled
from apps.dx.dx_layer2.null_validation.projection import projection_for_request, selection_sql
"""Layer 2 validation for SEM Mexico retailers."""

import re
from collections import defaultdict
from datetime import datetime, timedelta
from functools import cache
from urllib.parse import urlsplit

from apps.common.dryer_onboarding import config as dryer_config
from apps.common.sem_retail import active_sem_rule_retailers
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.source_dates import source_date_sql, source_date_value
from apps.common.null_review_evidence import uses_new_policy
from apps.dx.dx_layer2.null_review_state import add_review_totals, review_state
from apps.common.sem_retail import (
    SEM_COUNTRY,
    SEM_COPPEL_RETAILER,
    SEM_COPPEL_EXCLUDED_COLUMNS,
    SEM_HOMEDEPOT_RETAILER,
    SEM_RETAILER,
    SEM_SECTION_TO_PRODUCT_LINE,
    SEM_SOURCE_CONFIG,
    SEM_DRYER_FIRST_SOURCE_DATE,
    SEM_TV_OBSERVATION_RETAILERS,
    SEM_TV_OBSERVATION_START,
    sem_tv_observation_retailer as _new_tv_retailer,
    get_sem_editable_columns,
    get_sem_required_columns,
    get_sem_table_columns,
    normalize_sem_retailer,
    active_sem_retailers, sem_start_date, sem_account_key_sql, sem_batch_order,
)


_NEW_TV_HOSTS = dict(zip(SEM_TV_OBSERVATION_RETAILERS, ('www.walmart.com.mx', 'www.sams.com.mx')))
_NEW_TV_REQUIRED = ('country', 'account_name', 'item', 'sku', 'retailer_sku_name', 'product_url',
                    'crawl_datetime', 'calendar_week', 'final_sku_price', 'screen_size')
_NEW_TV_ID = re.compile(r'[0-9]*[1-9][0-9]*')
_NEW_TV_WEEK = re.compile(r'W(?:0[1-9]|[1-4][0-9]|5[0-3])')
_NEW_TV_AMOUNT = r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3})\.[0-9]{2}'
_SAMS_CLUB_PRICE = re.compile(
    r'(?:(?P<prefix>MXN|USD)\s+)?\$?\s*'
    r'(?P<amount>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?)'
    r'(?:\s*(?P<suffix>MXN|USD|pesos?))?', re.I,
)
_NEW_TV_SIZE = r'[0-9]+(?:\.[0-9]+)?'
_NEW_TV_RATING = re.compile(r'(?:[0-4](?:\.[0-9]+)?|5(?:\.0+)?)')

_MONEY_VALUE = r'\$\d{1,3}(?:,\d{3})*(?:\.\d{2})'
_PRICE = re.compile(rf'^{_MONEY_VALUE}(?:\s*/\s*{_MONEY_VALUE})*$')
_COUNT = re.compile(r'^\d+$')
_POSITIVE_INTEGER = re.compile(r'^[1-9]\d*$')
_RATING = re.compile(r'^(?:[0-4](?:\.\d)?|5(?:\.0)?)$')
_WEEK = re.compile(r'^[Ww](?:[1-9]|[1-4]\d|5[0-3])$')
_URL = re.compile(r'^https://(?:www\.)?liverpool\.com\.mx/tienda/pdp/', re.I)
_HOMEDEPOT_URL = re.compile(r'^https://(?:www\.)?homedepot\.com\.mx/p/[^\s]+$', re.I)
_HOMEDEPOT_WEEK = re.compile(r'^\d{4}-W(?:0[1-9]|[1-4]\d|5[0-3])$')
_HOMEDEPOT_PRICE = re.compile(rf'^{_MONEY_VALUE}$')
HOMEDEPOT_UNSIGNED_SAVINGS_FROM = '2026-11-25'
_HOMEDEPOT_LEGACY_SAVINGS = re.compile(r'^-(0|[1-9]\d?|100)%$')
_HOMEDEPOT_UNSIGNED_SAVINGS = re.compile(r'^(0|[1-9]\d?|100)%$')
_HOMEDEPOT_REF_TYPES = {'Top Mount', 'Bottom Mount', 'French Door', 'Side by Side'}
_COPPEL_MONEY = r'\$\d{1,3}(?:,\d{3})*(?:\.\d{2})?'
_COPPEL_PRICE = re.compile(rf'^{_COPPEL_MONEY}$')
_COPPEL_SAVINGS = re.compile(rf'^({_COPPEL_MONEY}) \((0|[1-9]\d?|100)%\)$')
_COPPEL_URL = re.compile(r'^https://(?:www\.)?coppel\.com/pdp/[^\s]+$', re.I)
_COPPEL_REF_TYPES = {'Top Mount', 'Bottom Mount', 'French Door', 'Side by Side'}
_SIZE_VALUE = r'\d+(?:\.\d+)?\s+inch'
_SIZE = re.compile(rf'^{_SIZE_VALUE}(?:\s*/\s*{_SIZE_VALUE})*$', re.I)
_REF_CAPACITY_VALUE = r'\d+(?:\.\d+)?\s*(?:cu\s*ft|l|liters?)'
_REF_CAPACITY = re.compile(
    rf'^{_REF_CAPACITY_VALUE}(?:\s*/\s*{_REF_CAPACITY_VALUE})*$', re.I
)
_LDY_CAPACITY_VALUE = r'\d+(?:\.\d+)?\s+kg'
_LDY_CAPACITY = re.compile(
    rf'^{_LDY_CAPACITY_VALUE}(?:\s*/\s*{_LDY_CAPACITY_VALUE})*$', re.I
)
_COPPEL_DRYER_CAPACITY_VALUE = r'\d+(?:\.\d+)?\s*kg'
_COPPEL_DRYER_CAPACITY = re.compile(
    rf'^{_COPPEL_DRYER_CAPACITY_VALUE}(?:\s*/\s*{_COPPEL_DRYER_CAPACITY_VALUE})*$', re.I
)
_COPPEL_LDY_CAPACITY = re.compile(
    rf'^{_COPPEL_DRYER_CAPACITY_VALUE}(?:\s*[,/]\s*{_COPPEL_DRYER_CAPACITY_VALUE})*$', re.I
)
_REF_REFRIGERATOR_TYPES = {
    'Freezer',
    'Freezer-on-Bottom (Bottom Mount)',
    'Freezer-on-Top (Top Mount)',
    'French Door',
    'Side-by-Side',
}
_LDY_LOADING_TYPES = {'Front Load', 'Top Load'}
_REVIEW_COLUMNS = (
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
)

_FORMAT_RULE_DETAILS = {
    'country': {
        'description': 'SEM 국가 코드와 일치',
        'pattern': 'SEM',
    },
    'account_name': {
        'description': 'SEM 수집 리테일러명과 일치',
        'pattern': 'Liverpool',
    },
    'item': {
        'description': '0보다 큰 정수',
        'pattern': '1 / 1051810429',
    },
    'crawl_datetime': {
        'description': 'ISO 날짜 또는 날짜·시간 형식',
        'pattern': '2026-09-07 / 2026-09-07T13:32:00',
    },
    'calendar_week': {
        'description': 'W1~W53 범위의 주차',
        'pattern': 'W1 / W36 / w53',
    },
    'product_url': {
        'description': 'Liverpool 멕시코 상품 상세 URL',
        'pattern': 'https://www.liverpool.com.mx/tienda/pdp/...',
    },
    'final_sku_price': {
        'description': '멕시코 페소 금액 형식',
        'pattern': '$10,999.00 / $8,999.00',
    },
    'original_sku_price': {
        'description': '값이 있으면 멕시코 페소 금액 형식',
        'pattern': '$12,999.00 / $10,999.00',
    },
    'star_rating': {
        'description': '0~5 범위, 소수점 한 자리까지',
        'pattern': '0 / 4.5 / 5.0',
    },
    'count_of_reviews': {
        'description': '0 이상의 정수',
        'pattern': '0 / 128',
    },
    'count_of_star_ratings': {
        'description': '0 이상의 정수',
        'pattern': '0 / 128',
    },
    'main_rank': {
        'description': '값이 있으면 0보다 큰 정수',
        'pattern': '1 / 25',
    },
    'bsr_rank': {
        'description': '값이 있으면 0보다 큰 정수',
        'pattern': '1 / 25',
    },
    'screen_size': {
        'description': '숫자와 inch 단위 형식',
        'pattern': '55 inch / 65 inch',
    },
    'ref_capacity': {
        'description': '숫자와 냉장고 용량 단위 형식 (숫자와 단위 사이 공백 선택)',
        'pattern': '76L / 76 L / 76liter / 76 liter / 76 liters / 20 cu ft',
    },
    'ref_refrigerator_type': {
        'description': '허용된 냉장고 유형',
        'pattern': (
            'Freezer / Freezer-on-Bottom (Bottom Mount) / '
            'Freezer-on-Top (Top Mount) / French Door / Side-by-Side'
        ),
    },
    'ldy_capacity': {
        'description': '숫자와 kg 단위 형식',
        'pattern': '10 kg / 20.5 kg',
    },
    'ldy_loading_type': {
        'description': '허용된 세탁기 로딩 유형',
        'pattern': 'Front Load / Top Load',
    },
    'capacity': {'description': '건조기 용량의 kg 형식', 'pattern': '8 kg / 22 kg'},
    'loading_type': {'description': '값이 있을 때 로딩 유형', 'pattern': 'Front Load / Top Load'},
}


def product_line_for(value):
    key = str(value or '').strip().lower()
    if key in SEM_SOURCE_CONFIG:
        return key
    if key in SEM_SECTION_TO_PRODUCT_LINE:
        return SEM_SECTION_TO_PRODUCT_LINE[key]
    for product_line, source in SEM_SOURCE_CONFIG.items():
        names = {source['table_name'].lower(), source['table_name'].split('.')[-1].lower()}
        if key in names:
            return product_line
    return None


def _validation_retailer(product_line, retailer):
    return _new_tv_retailer(product_line, retailer) or normalize_sem_retailer(product_line, retailer)


def _validation_retailers(product_line, source_day, *, format_rules=False):
    active = active_sem_rule_retailers if format_rules else active_sem_retailers
    retailers = active(product_line, source_day)
    if product_line == 'sem_tv' and source_day >= str(SEM_TV_OBSERVATION_START):
        return (*retailers, *SEM_TV_OBSERVATION_RETAILERS)
    return retailers


def _validation_required_columns(product_line, retailer):
    if _new_tv_retailer(product_line, retailer):
        return _NEW_TV_REQUIRED
    return get_sem_required_columns(product_line, retailer)


def _mapping(target_date, source):
    return resolve_monitoring_date(target_date, SEM_COUNTRY, source['source_key'])


def _source_day(column, source):
    if source['source_key'] == 'sem_ldy_dryer':
        return source_date_sql(column)
    return f'LEFT(BTRIM({column}), 10)'


def new_tv_account_sql(account_column):
    accounts = ', '.join("'" + name.lower().replace("'", "''") + "'"
                         for name in SEM_TV_OBSERVATION_RETAILERS)
    account = sem_account_key_sql('sem_tv', account_column)
    return f'{account} IN ({accounts})'


def review_batch_filter(product_line, alias=''):
    if product_line != 'sem_tv':
        return ''
    prefix = f'{alias}.' if alias else ''
    new_tv_account = new_tv_account_sql(f'{prefix}account_name')
    return f"AND (NOT ({new_tv_account}) OR NULLIF(BTRIM({prefix}batch_id), '') IS NOT NULL)"


def _latest_rows(cursor, target_date, source, retailer=None, *, projection=None):
    retailer = _validation_retailer(source['source_key'], retailer)
    mapping = _mapping(target_date, source)
    launch = sem_start_date(source['source_key'], retailer)
    if launch and mapping['source_date'] < str(launch):
        return [], mapping
    day = _source_day('crawl_datetime', source)
    row_day = _source_day('source.crawl_datetime', source)
    batch_filter = "AND NULLIF(BTRIM(batch_id), '') IS NOT NULL" if _new_tv_retailer(source['source_key'], retailer) else ''
    if callable(projection):
        projection = projection()
    cursor.execute(f"""
        WITH latest_batch AS (
            SELECT batch_id, account_name
            FROM {source['table_name']}
            WHERE {day} = %s
              AND {sem_account_key_sql(source['source_key'], 'account_name')} = LOWER(%s)
              {batch_filter}
            ORDER BY {sem_batch_order(source['source_key'], retailer)}
            LIMIT 1
        )
        SELECT {selection_sql(projection)}
        FROM {source['table_name']} source
        CROSS JOIN latest_batch
        WHERE {row_day} = %s
          AND {sem_account_key_sql(source['source_key'], 'source.account_name')} =
              {sem_account_key_sql(source['source_key'], 'latest_batch.account_name')}
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
        ORDER BY source.id
    """, (mapping['source_date'], retailer,
          mapping['source_date']))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()], mapping


def _history_rows(cursor, source, start_date, end_date, items,
                  include_missing_item=False, retailer=None):
    """Load the retailer's latest batch per day for target error items."""
    retailer = _validation_retailer(source['source_key'], retailer)
    launch = sem_start_date(source['source_key'], retailer)
    if launch:
        start_date = max(str(start_date), str(launch))
        if str(end_date) < start_date:
            return []
    conditions = []
    new_tv = _new_tv_retailer(source['source_key'], retailer)
    params = [str(start_date), str(end_date), retailer]
    country_scope = '' if new_tv else 'AND UPPER(BTRIM(country)) = %s'
    country_join = '' if new_tv else 'AND UPPER(BTRIM(source.country)) = UPPER(BTRIM(latest.country))'
    if not new_tv:
        params.append(SEM_COUNTRY)
    if items:
        placeholders = ', '.join(['%s'] * len(items))
        conditions.append(f'source.item IN ({placeholders})')
        params.extend(items)
    if include_missing_item:
        conditions.append(
            "(source.item IS NULL OR BTRIM(CAST(source.item AS TEXT)) = '')"
        )
    if not conditions:
        return []

    date_expression = _source_day('source.crawl_datetime', source)
    day = _source_day('crawl_datetime', source)
    batch_filter = "AND NULLIF(BTRIM(batch_id), '') IS NOT NULL" if _new_tv_retailer(source['source_key'], retailer) else ''
    cursor.execute(f"""
        WITH latest_batches AS (
            SELECT DISTINCT ON ({day})
                   {day} AS source_date,
                   batch_id,
                   account_name, country,
                   id
            FROM {source['table_name']}
            WHERE {day} >= %s
              AND {day} <= %s
              AND {sem_account_key_sql(source['source_key'], 'account_name')} = LOWER(%s)
              {country_scope}
              {batch_filter}
            ORDER BY source_date, {sem_batch_order(source['source_key'], retailer)}
        )
        SELECT source.*
        FROM {source['table_name']} source
        JOIN latest_batches latest
          ON {date_expression} = latest.source_date
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
         AND {sem_account_key_sql(source['source_key'], 'source.account_name')} =
             {sem_account_key_sql(source['source_key'], 'latest.account_name')}
         {country_join}
        WHERE ({' OR '.join(conditions)})
        ORDER BY source.item, {date_expression}, source.id
    """, tuple(params))
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _null_detail_columns(column):
    columns = [
        'id', 'crawl_datetime', 'item', 'sku', 'retailer_sku_name',
    ]
    columns.extend(_REVIEW_COLUMNS if column in _REVIEW_COLUMNS else (column,))
    columns.append('product_url')
    return list(dict.fromkeys(columns))


def _missing(value):
    return value is None or str(value).strip() == ''


def _valid_datetime(value):
    if isinstance(value, datetime):
        return True
    try:
        datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    return True


def _uses_unsigned_homedepot_savings(source_day):
    return source_date_value(source_day) >= HOMEDEPOT_UNSIGNED_SAVINGS_FROM


def homedepot_savings_rate(value, source_day):
    pattern = (_HOMEDEPOT_UNSIGNED_SAVINGS if _uses_unsigned_homedepot_savings(source_day)
               else _HOMEDEPOT_LEGACY_SAVINGS)
    match = pattern.fullmatch(str(value).strip())
    return int(match[1]) if match else None


def sams_club_price_match(value):
    match = _SAMS_CLUB_PRICE.fullmatch(str(value).strip())
    if (match and not (match['prefix'] and match['suffix'])
            and any(digit in '123456789' for digit in match['amount'])):
        return match
    return None


@cache
def _new_tv_format_profile(retailer):
    """The same verified stored formats drive both validation and the rule popup."""
    walmart = retailer == 'Walmart'
    host = _NEW_TV_HOSTS[retailer]
    place = 'Walmart Mexico' if walmart else "Sam's Club Mexico"
    path = re.compile(r"/ip/(?:[^/\s]+/)*[0-9]+/?")
    def product_url(value):
        try:
            text = str(value).strip()
            if any(c.isspace() for c in text):
                return False
            url = urlsplit(text)
        except ValueError:
            return False
        tail = url.path.rstrip('/').rsplit('/', 1)[-1]
        return (url.scheme == 'https' and url.netloc.lower() == host and bool(path.fullmatch(url.path))
                and bool(_NEW_TV_ID.fullmatch(tail)))

    amount = re.compile(rf'\${_NEW_TV_AMOUNT}')
    unit = 'inch' if walmart else ' inches'
    size = re.compile(rf'({_NEW_TV_SIZE}){unit}', re.I)
    def positive_amount(pattern, value):
        text = str(value).strip()
        return bool(pattern.fullmatch(text)) and any(c in '123456789' for c in text)
    def positive_size(value):
        match = size.fullmatch(str(value).strip())
        return bool(match) and any(c in '123456789' for c in match[1])
    canonical_id = '00750940184163' if walmart else '981052373'
    price_check = (lambda value: positive_amount(amount, value)) if walmart else sams_club_price_match
    price_example = '$9,990.00' if walmart else '14319.95 / $14,319.95 MXN / USD 199.95'
    price_label = ('MXN 단일 금액 ($ 및 소수점 두 자리)' if walmart else
                   '양수 단일 금액 (소수점 최대 두 자리, $, MXN, pesos 또는 USD 표기 허용)')
    url_label = (f'{place}의 HTTPS 상세 주소. 끝 ID는 item과 앞자리 0까지 일치'
                 if walmart else f'{place}의 HTTPS 상세 주소. 끝 경로는 숫자 상품 코드')
    return {
        'account_name': (lambda value: _new_tv_retailer('sem_tv', value) == retailer,
                         'SEM 수집 리테일러명과 일치', retailer),
        'item': (lambda value: bool(_NEW_TV_ID.fullmatch(str(value).strip())),
                 '0보다 큰 숫자 문자열 (앞자리 0 보존)', canonical_id),
        'calendar_week': (lambda value: bool(_NEW_TV_WEEK.fullmatch(str(value).strip())),
                          'W01~W53 주차', 'W48'),
        'product_url': (product_url, url_label, f'https://{host}/ip/{canonical_id}'),
        'screen_size': (positive_size, '양수 TV 화면 크기와 저장 단위', '65inch' if walmart else '85 inches'),
        'final_sku_price': (price_check, price_label, price_example),
        'original_sku_price': (price_check, '값이 있으면 ' + price_label, price_example),
        'savings': (lambda value: positive_amount(amount, value),
                    '값이 있으면 MXN 할인 금액 ($ 및 소수점 두 자리)', '$520.00'),
        'star_rating': (lambda value: bool(_NEW_TV_RATING.fullmatch(str(value).strip())),
                        '0~5 범위의 숫자', '4.8'),
    }


def _format_checks(product_line, retailer=SEM_RETAILER, source_day=None):
    if dryer_config('SEM', product_line, retailer):
        return {}
    retailer = _validation_retailer(product_line, retailer)
    checks = {
        'country': lambda value: str(value).strip().upper() == SEM_COUNTRY,
        'account_name': lambda value: str(value).strip().casefold() == retailer.casefold(),
        'item': lambda value: bool(_POSITIVE_INTEGER.fullmatch(str(value).strip())),
        'crawl_datetime': _valid_datetime,
        'calendar_week': lambda value: bool(_WEEK.fullmatch(str(value).strip())),
        'product_url': lambda value: bool(_URL.match(str(value).strip())),
        'final_sku_price': lambda value: bool(_PRICE.fullmatch(str(value).strip())),
        'original_sku_price': lambda value: bool(_PRICE.fullmatch(str(value).strip())),
        'star_rating': lambda value: bool(_RATING.fullmatch(str(value).strip())),
        'count_of_reviews': lambda value: bool(_COUNT.fullmatch(str(value).strip())),
        'count_of_star_ratings': lambda value: bool(_COUNT.fullmatch(str(value).strip())),
        'main_rank': lambda value: bool(_POSITIVE_INTEGER.fullmatch(str(value).strip())),
        'bsr_rank': lambda value: bool(_POSITIVE_INTEGER.fullmatch(str(value).strip())),
    }
    if product_line == 'sem_tv':
        checks['screen_size'] = lambda value: bool(_SIZE.fullmatch(str(value).strip()))
    elif product_line == 'sem_ref':
        checks['ref_capacity'] = lambda value: bool(_REF_CAPACITY.fullmatch(str(value).strip()))
        checks['ref_refrigerator_type'] = (
            lambda value: str(value).strip() in _REF_REFRIGERATOR_TYPES
        )
    elif product_line == 'sem_ldy':
        checks['ldy_capacity'] = lambda value: bool(_LDY_CAPACITY.fullmatch(str(value).strip()))
        checks['ldy_loading_type'] = (
            lambda value: str(value).strip() in _LDY_LOADING_TYPES
        )
    elif product_line == 'sem_ldy_dryer':
        checks['capacity'] = lambda value: bool(_LDY_CAPACITY.fullmatch(str(value).strip()))
        checks['loading_type'] = lambda value: str(value).strip() in _LDY_LOADING_TYPES
    if retailer == SEM_HOMEDEPOT_RETAILER:
        checks.update({
            'calendar_week': lambda value: bool(_HOMEDEPOT_WEEK.fullmatch(str(value).strip())),
            'product_url': lambda value: bool(_HOMEDEPOT_URL.fullmatch(str(value).strip())),
            'final_sku_price': lambda value: bool(_HOMEDEPOT_PRICE.fullmatch(str(value).strip())),
            'original_sku_price': lambda value: bool(_HOMEDEPOT_PRICE.fullmatch(str(value).strip())),
            'savings': lambda value: homedepot_savings_rate(value, source_day) is not None,
        })
        if product_line == 'sem_ref':
            checks['ref_refrigerator_type'] = lambda value: str(value).strip() in _HOMEDEPOT_REF_TYPES
    if retailer == SEM_COPPEL_RETAILER:
        for field in SEM_COPPEL_EXCLUDED_COLUMNS:
            checks.pop(field)
        checks.update({
            'product_url': lambda value: bool(_COPPEL_URL.fullmatch(str(value).strip())),
            'final_sku_price': lambda value: bool(_COPPEL_PRICE.fullmatch(str(value).strip())),
            'original_sku_price': lambda value: bool(_COPPEL_PRICE.fullmatch(str(value).strip())),
            'savings': lambda value: bool(_COPPEL_SAVINGS.fullmatch(str(value).strip())),
        })
        if product_line == 'sem_ref':
            checks['ref_refrigerator_type'] = lambda value: str(value).strip() in _COPPEL_REF_TYPES
        elif product_line == 'sem_ldy':
            checks['ldy_capacity'] = lambda value: bool(_COPPEL_LDY_CAPACITY.fullmatch(str(value).strip()))
        elif product_line == 'sem_ldy_dryer':
            checks['capacity'] = lambda value: bool(_COPPEL_DRYER_CAPACITY.fullmatch(str(value).strip()))
    if _new_tv_retailer(product_line, retailer):
        checks.update({field: rule[0] for field, rule in _new_tv_format_profile(retailer).items()})
    return checks


def get_review_allowed_columns(product_line, correction_type, retailer=SEM_RETAILER):
    """Return SEM columns that may be acknowledged without source edits."""
    if product_line not in SEM_SOURCE_CONFIG:
        return ()
    if retailer is None:
        accounts = SEM_SOURCE_CONFIG[product_line]['retailers']
        if product_line == 'sem_tv':
            accounts = (*accounts, *SEM_TV_OBSERVATION_RETAILERS)
        return tuple(dict.fromkeys(
            column for account in accounts
            for column in get_review_allowed_columns(product_line, correction_type, account)
        ))
    retailer = _validation_retailer(product_line, retailer)
    if correction_type == 'null_check':
        return _validation_required_columns(product_line, retailer)
    if correction_type == 'format_check':
        return tuple(_format_checks(product_line, retailer))
    return ()


def get_format_rule_details(product_line, retailer=SEM_RETAILER,
                            source_day=HOMEDEPOT_UNSIGNED_SAVINGS_FROM):
    """Return popup metadata for the exact rules used by SEM validation."""
    retailer = _validation_retailer(product_line, retailer)
    details = dict(_FORMAT_RULE_DETAILS)
    if _new_tv_retailer(product_line, retailer):
        details.update({
            field: {'description': description, 'pattern': example}
            for field, (_, description, example) in _new_tv_format_profile(retailer).items()
        })
    if retailer == SEM_HOMEDEPOT_RETAILER:
        details.update({
            'account_name': {'description': 'SEM 수집 리테일러명과 일치', 'pattern': 'HomeDepot'},
            'calendar_week': {'description': '연도와 W01~W53 주차', 'pattern': '2026-W37'},
            'product_url': {'description': 'HomeDepot 멕시코 상품 상세 URL', 'pattern': 'https://www.homedepot.com.mx/p/...'},
            'final_sku_price': {'description': '멕시코 페소 단일 금액, 소수점 두 자리', 'pattern': '$11,499.00'},
            'original_sku_price': {'description': '값이 있으면 멕시코 페소 단일 금액, 소수점 두 자리', 'pattern': '$16,599.00'},
            'savings': {'description': '마이너스 부호와 정수 할인율, 크기 0~100', 'pattern': '-30%'},
            'ref_refrigerator_type': {'description': '허용된 HomeDepot 냉장고 유형', 'pattern': 'Top Mount / Bottom Mount / French Door / Side by Side'},
        })
        if _uses_unsigned_homedepot_savings(source_day):
            details['savings'] = {
                'description': '부호 없는 0~100의 정수 할인율에 %를 붙인 값',
                'pattern': '30%',
            }
    if retailer == SEM_COPPEL_RETAILER:
        details.update({
            'account_name': {'description': 'SEM 수집 리테일러명과 일치', 'pattern': 'Coppel'},
            'product_url': {'description': 'Coppel 상품 상세 URL', 'pattern': 'https://www.coppel.com/pdp/...'},
            'final_sku_price': {'description': '멕시코 페소 단일 금액, 소수점 두 자리 선택', 'pattern': '$10,499 / $10,499.00'},
            'original_sku_price': {'description': '값이 있으면 멕시코 페소 단일 금액, 소수점 두 자리 선택', 'pattern': '$18,699 / $18,699.00'},
            'savings': {'description': '할인금액과 괄호 안 정수 할인율 0~100', 'pattern': '$8,200 (43%)'},
            'ref_refrigerator_type': {'description': '허용된 Coppel 냉장고 유형', 'pattern': 'Top Mount / Bottom Mount / French Door / Side by Side'},
        })
        if product_line == 'sem_ldy':
            details['ldy_capacity'] = {
                'description': '숫자와 kg 단위 형식 (단위 앞 공백 선택, 복수 용량은 쉼표 또는 /로 구분)',
                'pattern': '20kg / 20 kg / 20.5 kg / 20kg, 24kg / 16kg, 10kg',
            }
        elif product_line == 'sem_ldy_dryer':
            details['capacity'] = {
                'description': '숫자와 kg 단위 형식 (숫자와 단위 사이 공백 선택)',
                'pattern': '20kg / 20 kg / 20.5 kg',
            }
    return [
        {
            'field': field,
            **details[field],
        }
        for field in _format_checks(product_line, retailer)
    ]


def fetch_review_record(cursor, target_date, product_line, record_id, column):
    """Return one record only when it belongs to the inspection batch."""
    source = SEM_SOURCE_CONFIG[product_line]
    allowed = get_review_allowed_columns(product_line, 'format_check', None)
    allowed += get_review_allowed_columns(product_line, 'null_check', None)
    if column not in allowed:
        raise ValueError('허용되지 않는 컬럼')
    mapping = _mapping(target_date, source)
    retailers = _validation_retailers(product_line, mapping['source_date'])
    placeholders = ', '.join(['%s'] * len(retailers)) or 'NULL'
    account = sem_account_key_sql(product_line, 'account_name')
    cursor.execute(f"""
        WITH latest_batch AS (
            SELECT DISTINCT ON ({account}) batch_id, account_name
            FROM {source['table_name']}
            WHERE {_source_day('crawl_datetime', source)} = %s
              AND {account} IN ({placeholders})
              {review_batch_filter(product_line)}
            ORDER BY {account}, {sem_batch_order(product_line)}
        )
        SELECT source.{column}, source.account_name, source.item
        FROM {source['table_name']} source
        CROSS JOIN latest_batch
        WHERE source.id = %s
          AND {_source_day('source.crawl_datetime', source)} = %s
          AND {sem_account_key_sql(source['source_key'], 'source.account_name')} =
              {sem_account_key_sql(source['source_key'], 'latest_batch.account_name')}
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
    """, (
        mapping['source_date'], *(r.lower() for r in retailers), record_id,
        mapping['source_date'],
    ))
    return cursor.fetchone()


def _load_normal_reviews(cursor, target_date, product_line,
                         correction_type, column=None):
    """Load exact-day SEM acknowledgement metadata for detail rendering."""
    source = SEM_SOURCE_CONFIG[product_line]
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


def evaluate_format(row, product_line, retailer=SEM_RETAILER, *, source_day=None):
    errors = []
    checks = _format_checks(product_line, retailer, row.get('crawl_datetime') or source_day)

    for field, validator in checks.items():
        value = row.get(field)
        # Missing-value validation is a separate Layer 2 check. Format rules
        # only inspect values that are actually present.
        if _missing(value):
            continue
        if not validator(value):
            errors.append(field)
    if (_new_tv_retailer(product_line, retailer) == 'Walmart'
            and not _missing(row.get('item')) and 'item' not in errors
            and not _missing(row.get('product_url')) and 'product_url' not in errors):
        item = str(row['item']).strip()
        tail = urlsplit(str(row['product_url']).strip()).path.rstrip('/').rsplit('/', 1)[-1]
        if tail != item:
            errors.append('product_url')
    return errors


def _serialize(row, product_line, retailer=SEM_RETAILER):
    result = dict(row)
    result['error_fields'] = evaluate_format(row, product_line, retailer)
    result['error_field'] = ', '.join(result['error_fields'])
    return result


def _new_tv_card_state(product_line, retailer, rows):
    if _new_tv_retailer(product_line, retailer) and not rows:
        return {'status': 'PENDING', 'validation_label': '검수 대기'}
    return {}


def append_null_stats(cursor, target_date, validation, category=None, review_filter=None):
    total_issues = 0
    for product_line, source in SEM_SOURCE_CONFIG.items():
        if product_line == 'sem_ldy_dryer' and str(target_date)[:10] < str(SEM_DRYER_FIRST_SOURCE_DATE):
            continue
        if category and category != source['section_code']:
            continue
        if review_filter is not None and not review_filter(source['table_name']):
            continue
        normal_reviews = _load_normal_reviews(
            cursor, target_date, product_line, 'null_check'
        )
        fields = list(get_sem_required_columns(product_line, source['retailers'][0]))
        retailers = []
        mapping = _mapping(target_date, source)
        selected = _validation_retailers(product_line, mapping['source_date'])
        project = projection_for_request(cursor, source['table_name']) if phase2_enabled() else None
        for retailer in selected:
            if review_filter is not None and not review_filter(source['table_name'], retailer):
                continue
            retailer_fields = _validation_required_columns(product_line, retailer)
            if project is None:
                rows, mapping = _latest_rows(cursor, target_date, source, retailer=retailer)
            else:
                rows, mapping = _latest_rows(cursor, target_date, source, retailer=retailer,
                                             projection=lambda fields=retailer_fields: project(fields))
            reviews = normal_reviews
            review_stats = {}
            if uses_new_policy(target_date, SEM_COUNTRY):
                reviews, review_stats, auto_logs = review_state(
                    cursor, target_date, rows, retailer_fields, normal_reviews,
                    table_name=source['table_name'], country=SEM_COUNTRY,
                    product_line=product_line, retailer=retailer,
                    is_null=lambda value, _field: _missing(value),
                )
                validation.setdefault('auto_null_reviews', []).extend(auto_logs)
            field_counts = {
                field: sum(
                    1 for row in rows
                    if _missing(row.get(field))
                    and f"{row.get('id')}_{field}" not in reviews
                )
                for field in retailer_fields
            }
            issue_count = sum(field_counts.values())
            retailers.append({
                'retailer': retailer,
                'total': len(rows),
                'total_null_count': issue_count,
                'fields_detail': field_counts,
                'status': 'OK' if issue_count == 0 else 'CRITICAL',
                **_new_tv_card_state(product_line, retailer, rows),
                **mapping,
                **review_stats,
            })
        issue_count = sum(r['total_null_count'] for r in retailers)
        table_stats = {
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_records': sum(r['total'] for r in retailers),
            'total_issues': issue_count,
            'status': 'OK' if issue_count == 0 else 'CRITICAL',
            'fields': fields,
            'retailers': retailers,
            **mapping,
        }
        add_review_totals(table_stats, retailers)
        validation['tables'].append(table_stats)
        total_issues += issue_count
    return total_issues


def null_detail(cursor, target_date, table, column, days=1, retailer=None):
    product_line = product_line_for(table)
    source = SEM_SOURCE_CONFIG.get(product_line)
    if source and retailer is None:
        retailer = source['retailers'][0]
    if not source or column not in _validation_required_columns(product_line, retailer):
        return {'results': [], 'display_config': {}, 'query_config': {}}
    retailer = _validation_retailer(product_line, retailer)
    rows, mapping = _latest_rows(cursor, target_date, source, retailer=retailer)
    normal_reviews = _load_normal_reviews(
        cursor, target_date, product_line, 'null_check', column
    )
    review_stats = {}
    if uses_new_policy(target_date, SEM_COUNTRY):
        normal_reviews, review_stats, _auto_logs = review_state(
            cursor, target_date, rows, [column], normal_reviews,
            table_name=source['table_name'], country=SEM_COUNTRY,
            product_line=product_line, retailer=retailer,
            is_null=lambda value, _field: _missing(value),
        )
    target_results = []
    for row in rows:
        null_fields = [
            field for field in _validation_required_columns(product_line, retailer)
            if _missing(row.get(field))
        ]
        if column in null_fields:
            target_results.append({**row, 'null_fields': null_fields})

    history_days = min(max(int(days or 1), 1), 30)
    results = target_results
    if history_days > 1 and target_results:
        items = sorted({
            str(row.get('item')) for row in target_results
            if not _missing(row.get('item'))
        })
        include_missing_item = any(
            _missing(row.get('item')) for row in target_results
        )
        source_date = datetime.strptime(
            mapping['source_date'], '%Y-%m-%d'
        ).date()
        history_rows = _history_rows(
            cursor,
            source,
            source_date - timedelta(days=history_days - 1),
            source_date,
            items,
            include_missing_item=include_missing_item,
            retailer=retailer,
        )
        if history_rows:
            results = []
            for row in history_rows:
                null_fields = [
                    field for field in _validation_required_columns(product_line, retailer)
                    if _missing(row.get(field))
                ]
                results.append({**row, 'null_fields': null_fields})

    display = _null_detail_columns(column)
    all_columns = list(get_sem_table_columns(product_line))
    editable = list(get_sem_editable_columns(product_line, retailer))
    return {
        'date': mapping['inspection_date'],
        'results': results,
        'select_cols': all_columns,
        'editable_cols': editable,
        'actual_table': source['table_name'],
        'display_config': {column: {'select_columns': display}},
        'query_config': {column: display},
        'query_retailer': retailer,
        'active_from': str(SEM_TV_OBSERVATION_START) if _new_tv_retailer(product_line, retailer) else None,
        'normal_reviews': normal_reviews,
        **review_stats,
        'supports_day_history': True,
        'history_days': history_days,
        'date_column': source['date_column'],
        'readonly': False,
        **mapping,
    }


def append_format_stats(cursor, target_date, validation, category=None):
    total_issues = 0
    for product_line, source in SEM_SOURCE_CONFIG.items():
        if source.get('null_only') and product_line != 'sem_ldy_dryer':
            continue
        if category and category != source['section_code']:
            continue
        normal_reviews = _load_normal_reviews(
            cursor, target_date, product_line, 'format_check'
        )
        retailers = []
        mapping = _mapping(target_date, source)
        for retailer in _validation_retailers(product_line, mapping['source_date'], format_rules=True):
            rows, mapping = _latest_rows(cursor, target_date, source, retailer=retailer)
            issue_count = sum(
                1 for row in rows
                for field in evaluate_format(row, product_line, retailer)
                if f"{row.get('id')}_{field}" not in normal_reviews
            )
            retailers.append({
                'retailer': retailer,
                'total': len(rows),
                'issue_count': issue_count,
                'status': 'OK' if issue_count == 0 else 'CRITICAL',
                **_new_tv_card_state(product_line, retailer, rows),
                **mapping,
            })
        issue_count = sum(r['issue_count'] for r in retailers)
        validation['tables'].append({
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_checked': sum(r['total'] for r in retailers),
            'total_issues': issue_count,
            'status': 'OK' if issue_count == 0 else 'CRITICAL',
            'retailers': retailers,
            **mapping,
        })
        total_issues += issue_count
    return total_issues


def format_detail(cursor, target_date, table, days=1, retailer=SEM_RETAILER, include_normal=False):
    product_line = product_line_for(table)
    source = SEM_SOURCE_CONFIG.get(product_line)
    if not source or dryer_config('SEM', product_line, retailer) or (source.get('null_only') and product_line != 'sem_ldy_dryer'):
        return {'results': [], 'column_names': [], 'actual_table': ''}
    retailer = _validation_retailer(product_line, retailer)
    rows, mapping = _latest_rows(cursor, target_date, source, retailer=retailer)
    normal_reviews = _load_normal_reviews(
        cursor, target_date, product_line, 'format_check'
    )
    target_records = [_serialize(row, product_line, retailer) for row in rows]
    target_records = [row for row in target_records if include_normal or row['error_fields']]
    field_counts = defaultdict(int)
    for row in target_records:
        for field in row['error_fields']:
            if f"{row.get('id')}_{field}" not in normal_reviews:
                field_counts[field] += 1

    history_days = min(max(int(days or 1), 1), 30)
    records = target_records
    if history_days > 1 and target_records:
        items = sorted({
            str(row.get('item')) for row in target_records
            if not _missing(row.get('item'))
        })
        source_date = datetime.strptime(
            mapping['source_date'], '%Y-%m-%d'
        ).date()
        history_rows = _history_rows(
            cursor,
            source,
            source_date - timedelta(days=history_days - 1),
            source_date,
            items,
            retailer=retailer,
        )
        if history_rows:
            records = [_serialize(row, product_line, retailer) for row in history_rows]
    columns = list(dict.fromkeys((
        'id', 'crawl_datetime', 'item', 'sku', 'retailer_sku_name',
        *source['extra_format_columns'], 'final_sku_price',
        'original_sku_price', 'star_rating', 'count_of_star_ratings',
        'count_of_reviews', 'calendar_week', 'product_url',
    )))
    if retailer in (SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER, *SEM_TV_OBSERVATION_RETAILERS):
        columns.insert(columns.index('original_sku_price') + 1, 'savings')
    editable = list(get_sem_editable_columns(product_line, retailer))
    return {
        'date': mapping['inspection_date'],
        'table': source['section_code'],
        'retailer': retailer,
        'column_names': columns,
        'select_cols': list(get_sem_table_columns(product_line)),
        'editable_cols': editable,
        'actual_table': source['table_name'],
        'validation_fields': [r['field'] for r in get_format_rule_details(product_line, retailer, mapping['source_date'])],
        'target_ids': [r['id'] for r in target_records],
        'batch_id': rows[0].get('batch_id') if rows else None,
        'normal_reviews': normal_reviews,
        'results': records,
        'field_counts': dict(field_counts),
        'active_from': str(SEM_TV_OBSERVATION_START) if _new_tv_retailer(product_line, retailer) else None,
        'total_format_count': sum(field_counts.values()),
        'supports_day_history': True,
        'history_days': history_days,
        'date_column': source['date_column'],
        'readonly': False,
        **mapping,
    }


def _duplicate_groups(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[str(row.get('item') or '').strip()].append(row)
    return [
        {
            'duplicate_type': 'item 중복',
            'item': item,
            'retailer_sku_name': ', '.join(sorted({
                str(row.get('retailer_sku_name') or '') for row in records
            })),
            'dup_count': len(records),
            'reason': f'최신 배치에 동일 item이 {len(records)}건 수집됨',
            'records': records,
        }
        for item, records in grouped.items()
        if item and len(records) > 1
    ]


def append_duplicate_stats(cursor, target_date, validation, category=None):
    total_issues = 0
    for _product_line, source in SEM_SOURCE_CONFIG.items():
        if category and category != source['section_code']:
            continue
        retailers = []
        mapping = _mapping(target_date, source)
        for retailer in _validation_retailers(_product_line, mapping['source_date']):
            rows, mapping = _latest_rows(cursor, target_date, source, retailer)
            groups = _duplicate_groups(rows)
            retailers.append({
                'retailer': retailer, 'total': len(rows),
                'duplicate_groups': len(groups), 'duplicate_keys': ['item'],
                'status': 'OK' if not groups else 'CRITICAL', **mapping,
                **_new_tv_card_state(_product_line, retailer, rows),
            })
        issues = sum(row['duplicate_groups'] for row in retailers)
        validation['tables'].append({
            'table': source['section_code'],
            'table_name': source['display_name'],
            'total_records': sum(row['total'] for row in retailers),
            'total_issues': issues,
            'duplicate_groups': issues,
            'duplicate_keys': ['item'],
            'status': 'OK' if not issues else 'CRITICAL',
            'retailers': retailers,
            **mapping,
        })
        total_issues += issues
    return total_issues


def duplicate_detail(cursor, target_date, table, page=1, page_size=50, retailer=None):
    product_line = product_line_for(table)
    source = SEM_SOURCE_CONFIG.get(product_line)
    if not source:
        return {'results': {'duplicates': [], 'total_groups': 0}}
    retailer = _validation_retailer(product_line, retailer)
    page, page_size = max(1, int(page)), min(200, max(1, int(page_size)))
    rows, mapping = _latest_rows(cursor, target_date, source, retailer)
    groups = _duplicate_groups(rows)
    start = (page - 1) * page_size
    total_pages = (len(groups) + page_size - 1) // page_size if groups else 0
    return {
        'date': mapping['inspection_date'],
        'table': source['section_code'],
        'retailer': retailer,
        'select_cols': {
            'group': ['duplicate_type', 'item', 'retailer_sku_name', 'dup_count', 'reason'],
            'record': ['id', 'sku', 'retailer_sku_name', 'final_sku_price', 'crawl_datetime', 'product_url'],
        },
        'editable_cols': ['sku'],
        'actual_table': source['table_name'],
        'readonly': False,
        'sku_editable': True,
        'allow_cleanup': False,
        'results': {
            'duplicates': groups[start:start + page_size],
            'total_groups': len(groups),
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        },
        **mapping,
    }
