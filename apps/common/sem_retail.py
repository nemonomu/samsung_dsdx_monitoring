"""SEM (Mexico) retail monitoring constants and allowlists."""

from datetime import date, time
from apps.common.dryer_onboarding import config as dryer_config


SEM_CHECK_TYPE = 'sem_retail'
SEM_COUNTRY = 'SEM'
SEM_RETAILER = 'Liverpool'
SEM_HOMEDEPOT_RETAILER = 'HomeDepot'
SEM_COPPEL_RETAILER = 'Coppel'
SEM_TV_OBSERVATION_START = date(2026, 11, 27)
_SAMS_CLUB = "Sam's Club"
_SAMS_CLUB_SOURCE_ALIAS = 'samsclub'
SEM_TV_OBSERVATION_RETAILERS = ('Walmart', _SAMS_CLUB)
SEM_DRYER_FIRST_SOURCE_DATE = date(2026, 10, 18)
SEM_COPPEL_DRYER_FIRST_SOURCE_DATE = date(2026, 10, 25)
SEM_COPPEL_EXCLUDED_COLUMNS = (
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
)
SEM_LAYER1_RETAILERS = {
    'sem_tv': (SEM_RETAILER, *SEM_TV_OBSERVATION_RETAILERS),
    'sem_ref': (SEM_RETAILER, SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER),
    'sem_ldy': (SEM_RETAILER, SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER),
    'sem_ldy_dryer': (SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER, SEM_RETAILER),
}
SEM_COLLECTION_START = time(9, 0)
SEM_COLLECTION_END = time(13, 30)
SEM_HISTORY_DAYS = 7
SEM_REVIEW_DEVIATION = 50

SEM_COMMON_REQUIRED_COLUMNS = (
    'country',
    'account_name',
    'item',
    'sku',
    'product_url',
    'retailer_sku_name',
    'count_of_reviews',
    'star_rating',
    'count_of_star_ratings',
    'final_sku_price',
)

SEM_OPTIONAL_COLUMNS = (
    'original_sku_price',
    'savings',
)

SEM_COMMON_EDITABLE_COLUMNS = (
    *SEM_COMMON_REQUIRED_COLUMNS,
    'original_sku_price',
    'calendar_week',
)

SEM_COMMON_TABLE_COLUMNS = (
    'id',
    'batch_id',
    'country',
    'account_name',
    'item',
    'sku',
    'retailer_sku_name',
    'product_url',
    'count_of_reviews',
    'star_rating',
    'count_of_star_ratings',
    'final_sku_price',
    'original_sku_price',
    'savings',
    'main_rank',
    'bsr_rank',
    'crawl_datetime',
    'calendar_week',
)

SEM_SOURCE_CONFIG = {
    'sem_tv': {
        'source_key': 'sem_tv',
        'category': 'TV',
        'section_code': 'sem_tv_retail',
        'display_name': 'SEM TV',
        'table_name': 'dx_sem.dx_sem_tv_retail_com',
        'backup_table_name': 'dx_sem.dx_sem_tv_retail_com_backup',
        'date_column': 'crawl_datetime',
        'retailers': (SEM_RETAILER,),
        'extra_required_columns': ('screen_size',),
        'extra_format_columns': ('screen_size',),
        'extra_table_columns': ('screen_size',),
    },
    'sem_ref': {
        'source_key': 'sem_ref',
        'category': 'REF',
        'section_code': 'sem_ref_retail',
        'display_name': 'SEM REF',
        'table_name': 'dx_sem.dx_sem_ref_retail_com',
        'backup_table_name': 'dx_sem.dx_sem_ref_retail_com_backup',
        'date_column': 'crawl_datetime',
        'retailers': (SEM_RETAILER, SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER),
        'extra_required_columns': ('ref_capacity',),
        'extra_format_columns': ('ref_capacity', 'ref_refrigerator_type'),
        'extra_table_columns': ('ref_capacity', 'ref_refrigerator_type'),
    },
    'sem_ldy': {
        'source_key': 'sem_ldy',
        'category': 'LDY',
        'section_code': 'sem_ldy_retail',
        'display_name': 'SEM LDY',
        'table_name': 'dx_sem.dx_sem_ldy_retail_com',
        'backup_table_name': 'dx_sem.dx_sem_ldy_retail_com_backup',
        'date_column': 'crawl_datetime',
        'retailers': (SEM_RETAILER, SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER),
        'extra_required_columns': ('ldy_capacity',),
        'extra_format_columns': ('ldy_capacity', 'ldy_loading_type'),
        'extra_table_columns': ('ldy_loading_type', 'ldy_capacity'),
    },
    'sem_ldy_dryer': {
        'source_key': 'sem_ldy_dryer',
        'category': 'LDY_DRYER',
        'section_code': 'sem_ldy_dryer_retail',
        'display_name': 'SEM LDY_DRYER',
        'table_name': 'dx_sem.dx_sem_ldy_dryer_retail_com',
        'backup_table_name': 'dx_sem.dx_sem_ldy_dryer_retail_com_backup',
        'date_column': 'crawl_datetime',
        'retailers': (SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER, SEM_RETAILER),
        'extra_required_columns': ('capacity',),
        'extra_format_columns': ('capacity', 'loading_type'),
        'extra_table_columns': ('loading_type', 'capacity'),
        'null_only': True,  # Legacy flag; format and duplicate validation opt in separately.
    },
}

SEM_RULE_SOURCE_CONFIG = {
    key: {**source, 'retailers': tuple(r for r in source['retailers']
                                     if not dryer_config('SEM', key, r))}
    for key, source in SEM_SOURCE_CONFIG.items()
}

SEM_TABLE_TO_PRODUCT_LINE = {
    source['table_name']: product_line
    for product_line, source in SEM_SOURCE_CONFIG.items()
}
SEM_SECTION_TO_PRODUCT_LINE = {
    source['section_code']: product_line
    for product_line, source in SEM_SOURCE_CONFIG.items()
}


def normalize_sem_product_line(value):
    key = str(value or '').strip().lower()
    if key not in SEM_SOURCE_CONFIG:
        raise ValueError(f'Unsupported SEM product line: {value}')
    return key


def get_sem_source(value):
    return dict(SEM_SOURCE_CONFIG[normalize_sem_product_line(value)])


def is_coppel_dryer(product_line, retailer):
    return product_line == 'sem_ldy_dryer' and str(retailer or '').strip().casefold() == 'coppel'


def sem_tv_observation_retailer(product_line, retailer):
    if product_line == 'sem_tv':
        name = str(retailer or '').strip().casefold()
        if name == _SAMS_CLUB_SOURCE_ALIAS:
            return _SAMS_CLUB
        return next((r for r in SEM_TV_OBSERVATION_RETAILERS if r.casefold() == name), None)
    return None


def sem_account_key_sql(product_line, column):
    """Match source accounts to monitoring keys without changing stored labels."""
    key = f'LOWER(BTRIM({column}))'
    if product_line != 'sem_tv':
        return key
    sams_key = _SAMS_CLUB.lower().replace("'", "''")
    return f"CASE WHEN {key} = '{_SAMS_CLUB_SOURCE_ALIAS}' THEN '{sams_key}' ELSE {key} END"


def sem_copy_account_name(product_line, retailer):
    """Map the display label to the stored account for copy-only SQL."""
    if sem_tv_observation_retailer(product_line, retailer) == _SAMS_CLUB:
        return _SAMS_CLUB_SOURCE_ALIAS
    return retailer


def sem_start_date(product_line, retailer):
    if sem_tv_observation_retailer(product_line, retailer):
        return SEM_TV_OBSERVATION_START
    onboarding = dryer_config('SEM', product_line, retailer)
    if onboarding:
        return onboarding['preview_from']
    if product_line != 'sem_ldy_dryer':
        return None
    return SEM_COPPEL_DRYER_FIRST_SOURCE_DATE if is_coppel_dryer(product_line, retailer) else SEM_DRYER_FIRST_SOURCE_DATE


def active_sem_retailers(product_line, source_date):
    return tuple(r for r in SEM_SOURCE_CONFIG[product_line]['retailers']
                 if sem_start_date(product_line, r) is None
                 or str(source_date)[:10] >= str(sem_start_date(product_line, r)))


def active_sem_rule_retailers(product_line, source_date):
    """Format/cross-field onboarding is independent of receipt/NULL/duplicates."""
    return tuple(r for r in active_sem_retailers(product_line, source_date)
                 if not dryer_config('SEM', product_line, r))


def sem_batch_order(product_line, retailer=None, alias=''):
    """Latest Coppel dryer crawl timestamp; IDs only break timestamp ties.

    The cast orders instants only. Collection membership always uses the
    original timestamp's written date, separately via source_date_sql.
    None is used in mixed-retailer, correlated review/edit queries.
    """
    prefix = alias + '.' if alias else ''
    order = f'{prefix}id DESC'
    if product_line != 'sem_ldy_dryer' or (retailer is not None and not is_coppel_dryer(product_line, retailer)):
        return order
    stamp = f"NULLIF(BTRIM({prefix}crawl_datetime), '')::timestamptz"
    if retailer is None:
        stamp = f"CASE WHEN LOWER(BTRIM({prefix}account_name)) = 'coppel' THEN {stamp} END"
    return f'{stamp} DESC NULLS LAST, {order}'


def resolve_sem_table(value):
    raw = str(value or '').strip()
    key = raw.lower()
    if key in SEM_SOURCE_CONFIG:
        return SEM_SOURCE_CONFIG[key]['table_name']
    if raw in SEM_TABLE_TO_PRODUCT_LINE:
        return raw
    raise ValueError(f'Unsupported SEM table: {value}')


def get_sem_required_columns(product_line, retailer=None):
    source = get_sem_source(product_line)
    columns = SEM_COMMON_REQUIRED_COLUMNS + source['extra_required_columns']
    if normalize_sem_retailer(product_line, retailer) == SEM_COPPEL_RETAILER:
        return tuple(column for column in columns
                     if column not in SEM_COPPEL_EXCLUDED_COLUMNS)
    return columns


def get_sem_product_line_for_table(table_name):
    canonical = resolve_sem_table(table_name)
    return SEM_TABLE_TO_PRODUCT_LINE[canonical]


def normalize_sem_retailer(product_line, retailer=None):
    product_line = normalize_sem_product_line(product_line)
    candidates = SEM_LAYER1_RETAILERS[product_line]
    retailer = sem_tv_observation_retailer(product_line, retailer) or retailer
    key = str(retailer or candidates[0]).strip().casefold()
    for candidate in candidates:
        if candidate.casefold() == key:
            return candidate
    raise ValueError(f'Unsupported SEM retailer: {retailer}')


def get_sem_editable_columns(product_line, retailer=SEM_RETAILER):
    product_line = normalize_sem_product_line(product_line)
    source = SEM_SOURCE_CONFIG[product_line]
    # None is the union used to validate column names before loading a row.
    retailers = SEM_LAYER1_RETAILERS[product_line] if retailer is None else (
        normalize_sem_retailer(product_line, retailer),
    )
    return tuple(dict.fromkeys(
        SEM_COMMON_EDITABLE_COLUMNS + source['extra_format_columns']
        + (('savings',) if any(account in retailers for account in (
            SEM_HOMEDEPOT_RETAILER, SEM_COPPEL_RETAILER, *SEM_TV_OBSERVATION_RETAILERS,
        )) else ())
    ))


def get_sem_table_columns(product_line):
    """Return every physical source column available to detail selectors."""
    source = get_sem_source(product_line)
    return tuple(dict.fromkeys(
        SEM_COMMON_TABLE_COLUMNS + source['extra_table_columns']
    ))


def validate_sem_editable_column(product_line, column_name, retailer=SEM_RETAILER):
    key = normalize_sem_product_line(product_line)
    column = str(column_name or '').strip()
    if column not in get_sem_editable_columns(key, retailer):
        raise ValueError(f'{column_name} 컬럼은 수정할 수 없습니다')
    return column


def get_sem_collection_phase(current_time):
    if current_time < SEM_COLLECTION_START:
        return 'pending'
    if current_time <= SEM_COLLECTION_END:
        return 'collecting'
    return 'complete'


def get_sem_count_status(main_count, history_counts):
    """Classify MAIN volume against up to seven previous valid days."""
    current = int(main_count or 0)
    history = [int(value) for value in history_counts if int(value or 0) > 0]
    if not history:
        return ('ok', float(current)) if current > 0 else ('critical', None)
    baseline = sum(history) / len(history)
    if current <= 0:
        return 'critical', baseline
    status = (
        'review'
        if abs(current - baseline) >= SEM_REVIEW_DEVIATION
        else 'ok'
    )
    return status, baseline
