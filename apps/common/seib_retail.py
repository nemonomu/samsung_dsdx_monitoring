"""Spain MediaMarkt source contract for collection, NULL, and format checks."""
from datetime import date, datetime, time

from apps.common.sea_collection import KST
from apps.common.source_dates import source_date_sql, source_date_value
from apps.common.dryer_onboarding import config as dryer_config

SEIB_COUNTRY = 'SEIB'
FIRST_SOURCE_DATE = date(2026, 10, 18)
RETAILER = 'MediaMarkt'
CARREFOUR = 'Carrefour'
# First recorded product timestamp in the saved Carrefour runs.
CARREFOUR_START = date(2026, 11, 23)
CARREFOUR_OBSERVATION_START = date(2026, 12, 4)
CARREFOUR_OBSERVATION_END = date(2026, 12, 8)
CARREFOUR_NULL_COLUMNS = (
    'country', 'account_name', 'item', 'sku', 'retailer_sku_name', 'product_url',
    'final_sku_price', 'screen_size',
)
ECI_APPLIANCE_START = date(2026, 11, 22)
ECI_APPLIANCE_PREVIEW_FROM = date(2026, 11, 20)
ECI_APPLIANCE_PRODUCTS = ('seib_ref', 'seib_ldy')
ECI_OBSERVATION_DAYS = 5
COMMON_REQUIRED = (
    'country', 'account_name', 'item', 'sku', 'retailer_sku_name', 'product_url',
    'final_sku_price', 'count_of_reviews', 'star_rating', 'count_of_star_ratings',
)
COMMON_COLUMNS = (
    'id', 'batch_id', *COMMON_REQUIRED, 'original_sku_price', 'savings',
    'main_rank', 'bsr_rank', 'crawl_datetime', 'calendar_week',
)
SEIB_SOURCE_CONFIG = {
    'seib_' + product: {
        'source_key': 'seib_' + product, 'product_key': product,
        'category': product.upper(), 'section_code': 'seib_' + product + '_retail',
        'display_name': 'SEIB ' + product.upper(),
        'table_name': 'dx_seib.dx_seib_' + product + '_retail_com',
        'date_column': 'crawl_datetime', 'retailers': (RETAILER,),
        'has_page_type': False, 'has_redirect': False,
        'required_columns': (*COMMON_REQUIRED, required),
        'columns': (*COMMON_COLUMNS, *extras),
    }
    for product, required, extras in (
        ('tv', 'screen_size', ('screen_size',)),
        ('ref', 'ref_capacity', ('ref_capacity', 'ref_refrigerator_type')),
        ('ldy', 'capacity', ('capacity', 'loading_type')),
        ('ldy_dryer', 'capacity', ('capacity', 'loading_type')),
    )
}
SEIB_SOURCE_CONFIG['seib_ldy_dryer']['retailers'] = (RETAILER, 'ECI')
for key in ECI_APPLIANCE_PRODUCTS:
    SEIB_SOURCE_CONFIG[key]['retailers'] = (RETAILER, 'ECI')

# Collection, NULL and duplicate checks use their own retailer scope.
SEIB_MONITORING_SOURCES = {
    **SEIB_SOURCE_CONFIG,
    'seib_tv': {**SEIB_SOURCE_CONFIG['seib_tv'], 'retailers': (RETAILER, CARREFOUR)},
}


def is_carrefour_tv(product, retailer):
    return (str(product).strip().lower().removeprefix('seib_') == 'tv'
            and seib_retailer_key(retailer) == CARREFOUR.casefold())


def carrefour_observation_day(day):
    observed = source_date_value(day)
    if str(CARREFOUR_OBSERVATION_START) <= observed <= str(CARREFOUR_OBSERVATION_END):
        return (date.fromisoformat(observed) - CARREFOUR_OBSERVATION_START).days + 1
    return 0


def normalize_retailer(source, retailer):
    key = seib_retailer_key(retailer)
    for name in source['retailers']:
        if seib_retailer_key(name) == key:
            return name
    raise ValueError('Unsupported SEIB retailer')


def retailer_start_date(source, retailer):
    name = normalize_retailer(source, retailer)
    if is_carrefour_tv(source['source_key'], name):
        return CARREFOUR_START
    if is_eci_appliance(source['source_key'], name):
        return ECI_APPLIANCE_START
    onboarding = dryer_config('SEIB', source['source_key'], name)
    return onboarding['preview_from'] if onboarding else FIRST_SOURCE_DATE


def active_retailers(source, day, *, include_preview=False):
    return tuple(name for name in source['retailers']
                 if source_date_value(day) >= str(retailer_start_date(source, name))
                 or (include_preview and is_eci_appliance_preview(source['source_key'], name, day)))


def product_line_for(value):
    key = str(value or '').strip().lower()
    for product_line, source in SEIB_SOURCE_CONFIG.items():
        if key in (product_line, source['section_code'], source['table_name'], source['table_name'].split('.')[-1]):
            return product_line
    return None


def get_seib_source(value):
    key = product_line_for(value)
    if key is None:
        raise ValueError('Unsupported SEIB source')
    return SEIB_SOURCE_CONFIG[key]


def get_seib_null_columns(value, retailer=None):
    source = SEIB_MONITORING_SOURCES[get_seib_source(value)['source_key']]
    if retailer is not None:
        if normalize_retailer(source, retailer) == CARREFOUR:
            return CARREFOUR_NULL_COLUMNS
    return source['required_columns']


def get_seib_null_select_columns(value):
    return get_seib_source(value)['columns']


def seib_retailer_key(value):
    return str(value or '').strip().casefold()


def is_eci_appliance(product, retailer):
    key = str(product).strip().lower().removeprefix('seib_')
    return 'seib_' + key in ECI_APPLIANCE_PRODUCTS and seib_retailer_key(retailer) == 'eci'


def is_eci_appliance_preview(product, retailer, day):
    return (is_eci_appliance(product, retailer)
            and str(ECI_APPLIANCE_PREVIEW_FROM) <= source_date_value(day) < str(ECI_APPLIANCE_START))


def collection_window(source, retailer):
    if dryer_config(SEIB_COUNTRY, source['source_key'], retailer):
        return time(8), time(9)
    return time(1), time(4)


def enabled(day):
    return source_date_value(day) >= str(FIRST_SOURCE_DATE)


def collection_phase(day, now=None, *, source=None, retailer=RETAILER):
    current = now or datetime.now(KST)
    current = current.replace(tzinfo=KST) if current.tzinfo is None else current.astimezone(KST)
    selected = date.fromisoformat(source_date_value(day))
    window = collection_window(source, retailer) if source else (time(1), time(4))
    if (not enabled(day) or selected > current.date()
            or (source and selected < retailer_start_date(source, retailer))):
        return 'pending'
    if selected < current.date():
        return 'complete'
    start, end = window
    if current.time().replace(tzinfo=None) >= end:
        return 'complete'
    return 'pending' if current.time().replace(tzinfo=None) < start else 'collecting'


def latest_scope(source, start, end, retailer=RETAILER, *, include_preview=False):
    """One latest batch per original source day; never infer a day from batch_id."""
    if retailer is None:
        day = source_date_sql('anchor.crawl_datetime')
        source_day = source_date_sql('source.crawl_datetime')
        account = 'LOWER(BTRIM(anchor.account_name))'
        clauses, params = [], [str(start), str(end)]
        for name in source['retailers']:
            valid_batch = " AND NULLIF(BTRIM(anchor.batch_id), '') IS NOT NULL" if name == CARREFOUR else ''
            clauses.append(f'({account} = %s AND {day} >= %s{valid_batch})')
            params.extend((name.lower(), str(retailer_start_date(source, name))))
        cte = f"""WITH latest AS (
            SELECT DISTINCT ON ({day}, {account}) {day} AS source_date,
                   {account} AS retailer_key, anchor.batch_id
            FROM {source['table_name']} anchor
            WHERE {day} BETWEEN %s AND %s AND ({' OR '.join(clauses)})
            ORDER BY {day}, {account}, anchor.id DESC
        )"""
        scope = f"""FROM {source['table_name']} source
            JOIN latest ON {source_day} = latest.source_date
             AND LOWER(BTRIM(source.account_name)) = latest.retailer_key
             AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
            WHERE TRUE"""
        return cte, scope, params
    retailer = normalize_retailer(source, retailer)
    first = retailer_start_date(source, retailer)
    if include_preview and is_eci_appliance(source['source_key'], retailer):
        first = ECI_APPLIANCE_PREVIEW_FROM
    day = source_date_sql('anchor.crawl_datetime')
    source_day = source_date_sql('source.crawl_datetime')
    valid_batch = "AND NULLIF(BTRIM(anchor.batch_id), '') IS NOT NULL" if retailer == CARREFOUR else ''
    cte = f"""WITH latest AS (
        SELECT DISTINCT ON ({day}) {day} AS source_date, anchor.batch_id
        FROM {source['table_name']} anchor
        WHERE {day} BETWEEN %s AND %s
          AND LOWER(BTRIM(anchor.account_name)) = %s
          {valid_batch}
        ORDER BY {day}, anchor.id DESC
    )"""
    scope = f"""FROM {source['table_name']} source
        JOIN latest ON {source_day} = latest.source_date
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
        WHERE LOWER(BTRIM(source.account_name)) = %s"""
    return cte, scope, [max(str(start), str(first)), str(end), retailer.lower(), retailer.lower()]
