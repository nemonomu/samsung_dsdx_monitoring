"""
NULL 검증 서비스 — 순수 비즈니스 로직 (DB cursor/conn을 받아 처리, HttpResponse 없음)
"""

import time
from apps.common.sea_collection import homedepot_source_enabled, homedepot_inspection_label
from apps.common.sea_layer2 import (
    is_homedepot, homedepot_null_columns, homedepot_format_columns,
)
from apps.common import costco_layer2
from apps.common.costco_layer2 import source_date_sql, page_scope_sql, annotate_source_date, is_costco
from apps.common.source_dates import source_date_sql as raw_source_date_sql
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from apps.common.db import execute_dx_query, dx_table
from apps.common.db_timeout import raise_if_read_timeout
from apps.common.dx_performance import phase2_enabled, rule_cache_enabled
from apps.dx.dx_layer2.null_validation.fast_rows import null_batch_rows
from apps.common.response import log_error
from apps.common.retail_columns import load_retail_columns, get_editable_columns
from apps.common.retail_validation import get_tv_validation_condition
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.common.null_review_evidence import uses_new_policy, is_non_target_metric
from apps.dx.dx_layer2.null_review_state import review_state, add_review_totals
from apps.dx.dx_layer2.common.context import get_status, append_stats_safely, normalize_stats_error
from apps.dx.dx_layer2 import seuk_null_validation, sem_validation, seda_null_validation, seda_format_validation, seib_null_validation, seib_format_validation

try:
    from apps.dx.dx_layer2 import seg_validation
except (ImportError, AttributeError):
    class _SegValidationFallback:
        SEG_SOURCE_CONFIG = {}

        @staticmethod
        def product_line_for(_value):
            return None

        @staticmethod
        def append_null_stats(_cursor, _target_date, _validation):
            return 0

    seg_validation = _SegValidationFallback()

try:
    from apps.common.inspection_dates import resolve_monitoring_date
    from apps.common.sea_retail import SEA_RETAIL_SOURCES
    from apps.common.sea_layer2 import layer2_sources
    SEA_RETAIL_SOURCES = costco_layer2.sources(layer2_sources(SEA_RETAIL_SOURCES), include_dryer=True, include_homedepot_dryer=True, include_lowes_dryer=True)
except (ImportError, AttributeError):
    resolve_monitoring_date = None
    SEA_RETAIL_SOURCES = {}

try:
    from apps.common.siel_retail import (
        SIEL_BUSINESS_TIMEZONE,
        SIEL_SOURCE_CONFIG,
        SIEL_NULL_COLUMNS,
        get_siel_format_editable_columns,
    )
except (ImportError, AttributeError):
    SIEL_BUSINESS_TIMEZONE = 'Asia/Seoul'
    SIEL_SOURCE_CONFIG = {}
    SIEL_NULL_COLUMNS = {}
    get_siel_format_editable_columns = None

try:
    from apps.common.retail_columns import load_tse_retail_columns
    from apps.common.tse_retail import (
        TSE_SOURCE_CONFIG,
        TSE_TABLE_TO_PRODUCT_LINE,
        TSE_UNASSIGNED_DISPLAY_NAME,
        TSE_UNASSIGNED_RETAILER,
        get_tse_editable_columns,
        get_tse_required_columns,
        get_tse_product_line_for_table,
    )
except (ImportError, AttributeError):
    load_tse_retail_columns = None
    TSE_SOURCE_CONFIG = None
    TSE_TABLE_TO_PRODUCT_LINE = {}
    TSE_UNASSIGNED_DISPLAY_NAME = '리테일러 미지정'
    TSE_UNASSIGNED_RETAILER = '__unassigned__'
    get_tse_editable_columns = None
    get_tse_required_columns = None
    get_tse_product_line_for_table = None

try:
    from apps.common.tse_retail import TSE_COUNTRY
except (ImportError, AttributeError):
    TSE_COUNTRY = 'TSE'

try:
    from apps.common.tse_retail import (
        tse_retailer_include_unassigned,
        tse_retailer_supports_column,
    )
except (ImportError, AttributeError):
    def tse_retailer_include_unassigned(_retailer):
        return False

    def tse_retailer_supports_column(_product_line, _retailer, _column):
        return True


# ==================== NULL 검증 설정 (monitoring_null_check 테이블) ====================

_CACHE_TTL = 60
_null_check_config_cache = None
_null_check_config_cache_time = None
_null_check_config_cache_generation = None
EXCLUDED_RETAIL_TABLES = {'hhp_retail_com'}
EXCLUDED_RETAIL_CATEGORIES = {'hhp_retail'}
YOUTUBE_NULL_TABLES = {
    'youtube_collection_logs',
    'youtube_country_collection_runs',
    'youtube_videos',
    'youtube_comments',
}

SEA_NULL_CATEGORY_BY_PRODUCT = {
    'ref': 'sea_ref_retail',
    'ldy': 'sea_ldy_retail',
    'ldy_dryer': 'sea_ldy_dryer_retail',
}
SEA_NULL_PRODUCT_BY_CATEGORY = {
    category: product
    for product, category in SEA_NULL_CATEGORY_BY_PRODUCT.items()
}
SEA_NULL_COLUMNS = {
    'ref': (
        'item', 'product_url', 'account_name', 'country',
        'count_of_reviews', 'count_of_star_ratings', 'final_sku_price',
        'ref_capacity', 'retailer_sku_name', 'sku', 'star_rating',
    ),
    'ldy': (
        'item', 'product_url', 'account_name', 'country',
        'count_of_reviews', 'count_of_star_ratings', 'final_sku_price',
        'retailer_sku_name', 'sku', 'star_rating',
    ),
}

SIEL_NULL_CATEGORY_BY_SOURCE_KEY = {
    'siel_tv': 'siel_tv_retail',
    'siel_ref': 'siel_ref_retail',
    'siel_ldy': 'siel_ldy_retail',
}


def _get_sea_null_columns(product, retailer):
    if costco_layer2.lowes_dryer.matches(product, retailer):
        return costco_layer2.lowes_dryer.NULL_COLUMNS
    if costco_layer2.bestbuy_dryer.matches(product, retailer):
        return (*costco_layer2.NULL_COLUMNS['ldy_dryer'], 'sku')
    columns = SEA_NULL_COLUMNS[product]
    if product == 'ldy' and str(retailer or '').strip().lower() == 'lowes':
        return (*columns, 'ldy_capacity')
    return columns
SIEL_NULL_SOURCE_KEY_BY_CATEGORY = {
    category: source_key
    for source_key, category in SIEL_NULL_CATEGORY_BY_SOURCE_KEY.items()
}


def _table_basename(table_name):
    return str(table_name or '').strip().lower().split('.')[-1]


def _load_current_null_reviews(cursor, table_name, target_date, columns,
                               retailer=None):
    """Load exact-day manual approvals without legacy carry-forward rules."""
    if not columns:
        return {}
    placeholders = ', '.join(['%s'] * len(columns))
    retailer_clause = ' AND LOWER(retailer) = LOWER(%s)' if retailer else ''
    params = [table_name, str(target_date), *columns]
    if retailer:
        params.append(retailer)
    cursor.execute(f"""
        SELECT record_id, column_name, memo, created_id, created_at, reason
        FROM monitoring_corrections
        WHERE table_name = %s AND crawl_date = %s
          AND correction_type = 'null_check' AND status = 'normal'
          AND column_name IN ({placeholders}) {retailer_clause}
        ORDER BY id
    """, params)
    return {
        f'{row[0]}_{row[1]}': {
            'memo': row[2], 'created_id': row[3],
            'created_at': (row[4].isoformat() if hasattr(row[4], 'isoformat')
                           else str(row[4] or '')),
            'reason': row[5],
        }
        for row in cursor.fetchall()
    }


def _get_sea_null_source_for_table(table_name):
    """Return the fixed SEA REF/LDY source matching one physical table."""
    basename = _table_basename(table_name)
    if table_name == 'public.tv_retail_com':
        return costco_layer2.tv_source(SEA_RETAIL_SOURCES)
    for product in SEA_NULL_CATEGORY_BY_PRODUCT:
        source = SEA_RETAIL_SOURCES.get(product)
        if source and _table_basename(source.get('table_name')) == basename:
            return source
    return None


def _get_sea_null_source_for_category(category):
    if str(category or '').lower() == 'tv_retail':
        return SEA_RETAIL_SOURCES.get('tv')
    product = SEA_NULL_PRODUCT_BY_CATEGORY.get(str(category or '').lower())
    return SEA_RETAIL_SOURCES.get(product) if product else None


def _get_siel_null_source_for_table(table_name):
    """Return the fixed SIEL source matching one physical table."""
    basename = _table_basename(table_name)
    for source in SIEL_SOURCE_CONFIG.values():
        if _table_basename(source.get('table_name')) == basename:
            return source
    return None


def _get_siel_null_source_for_category(category):
    source_key = SIEL_NULL_SOURCE_KEY_BY_CATEGORY.get(
        str(category or '').lower()
    )
    return SIEL_SOURCE_CONFIG.get(source_key) if source_key else None


def _get_siel_null_retailer(source, *values):
    text = ' '.join(str(value or '').lower() for value in values)
    for retailer in source.get('retailers', ()):
        if retailer.lower() in text:
            return retailer
    return None


def _get_siel_allowed_columns(source, retailer=None):
    source_key = source.get('source_key') if source else None
    columns_by_retailer = SIEL_NULL_COLUMNS.get(source_key, {})
    if retailer:
        return set(columns_by_retailer.get(str(retailer).strip().casefold(), ()))
    return {
        column
        for columns in columns_by_retailer.values()
        for column in columns
    }


def _get_siel_format_allowed_columns(source, retailer=None):
    """Return the fixed SIEL format-edit allowlist for one source."""
    if not source or not get_siel_format_editable_columns:
        return set()
    retailers = (retailer,) if retailer else source.get('retailers', ())
    return {
        column
        for retailer_name in retailers
        for column in get_siel_format_editable_columns(
            source['source_key'], retailer_name
        )
    }


def _resolve_siel_null_date(target_date, source):
    if not resolve_monitoring_date:
        return None
    return resolve_monitoring_date(
        target_date, 'SIEL', source['source_key']
    )


def _siel_date_bounds(source, source_date, alias=''):
    prefix = f'{alias}.' if alias else ''
    date_column = source['date_column']
    return (
        f"""
            {prefix}{date_column} >= (
                %s::date::timestamp AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}'
            )
            AND {prefix}{date_column} < (
                (%s::date + 1)::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
            )
        """,
        [source_date, source_date],
    )


def _get_siel_null_anchor_batch(cursor, source, source_date, retailer):
    """Return whether the retailer's latest daily batch exists and its ID."""
    if str(retailer or '').strip().casefold() == 'jiomart':
        from apps.dx.dx_layer1.siel_retail import jiomart
        ctes, params = jiomart.scope_sql(source['table_name'], source_date, source_date)
        cursor.execute(f'WITH {ctes} SELECT batch_id FROM latest', params)
        row = cursor.fetchone()
        return row is not None, row[0] if row else None
    date_where, params = _siel_date_bounds(source, source_date, 'anchor')
    cursor.execute(f"""
        SELECT anchor.batch_id
        FROM {source['table_name']} anchor
        WHERE {date_where}
          AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) =
              LOWER(BTRIM(CAST(%s AS TEXT)))
          AND LOWER(BTRIM(CAST(anchor.page_type AS TEXT))) = 'main'
        ORDER BY anchor.id DESC
        LIMIT 1
    """, [*params, retailer])
    row = cursor.fetchone()
    return (row is not None), (row[0] if row else None)


def _build_siel_null_scope(source, source_date, retailer, batch_id):
    date_where, params = _siel_date_bounds(source, source_date)
    base_scope = f"""
        {date_where}
        AND LOWER(BTRIM(CAST(account_name AS TEXT))) =
            LOWER(BTRIM(CAST(%s AS TEXT)))
        AND batch_id IS NOT DISTINCT FROM %s
    """
    if str(retailer or '').strip().casefold() == 'jiomart':
        return base_scope, [*params, retailer, batch_id]
    return (
        f"""
            {base_scope}
            AND LOWER(BTRIM(CAST(page_type AS TEXT))) IN ('main', 'bsr')
            AND {get_tv_validation_condition()}
        """,
        [*params, retailer, batch_id],
    )


def _format_detail_datetime(value, business_timezone=None):
    if business_timezone and value.tzinfo is not None:
        value = value.astimezone(ZoneInfo(business_timezone))
    return value.strftime('%Y-%m-%d %H:%M:%S')


def _build_siel_null_history_query(
    source, start_source_date, end_source_date, retailer, error_items,
):
    placeholders = ', '.join(['%s'] * len(error_items))
    table_name = source['table_name']
    date_column = source['date_column']
    if str(retailer or '').strip().casefold() == 'jiomart':
        from apps.dx.dx_layer1.siel_retail import jiomart
        ctes, params = jiomart.scope_sql(table_name, start_source_date, end_source_date)
        return (f"""WITH {ctes}
            SELECT source.* {jiomart.LATEST_ROWS}
            WHERE source.item IN ({placeholders})
            ORDER BY source.item, source.{date_column}, source.id
        """, [*params, *error_items])
    local_date = (
        f"({date_column} AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}')::date"
    )
    source_local_date = (
        f"(source.{date_column} AT TIME ZONE "
        f"'{SIEL_BUSINESS_TIMEZONE}')::date"
    )
    query = f"""
        WITH latest_batches AS (
            SELECT DISTINCT ON ({local_date})
                   {local_date} AS source_date,
                   batch_id
            FROM {table_name}
            WHERE {date_column} >= (
                    %s::date::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND {date_column} < (
                    (%s::date + 1)::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND LOWER(BTRIM(CAST(account_name AS TEXT))) =
                  LOWER(BTRIM(CAST(%s AS TEXT)))
              AND LOWER(BTRIM(CAST(page_type AS TEXT))) = 'main'
            ORDER BY {local_date}, id DESC
        )
        SELECT source.*
        FROM {table_name} source
        JOIN latest_batches latest
          ON {source_local_date} = latest.source_date
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
        WHERE LOWER(BTRIM(CAST(source.account_name AS TEXT))) =
              LOWER(BTRIM(CAST(%s AS TEXT)))
          AND LOWER(BTRIM(CAST(source.page_type AS TEXT))) IN ('main', 'bsr')
          AND {get_tv_validation_condition('source')}
          AND source.item IN ({placeholders})
        ORDER BY source.item, source.{date_column}, source.id
    """
    return query, [
        str(start_source_date), str(end_source_date), retailer, retailer,
        *error_items,
    ]


def _build_siel_latest_batch_record_query(source, column_name):
    """Select one SIEL record only when it belongs to the day's latest batch."""
    retailers = tuple(source.get('retailers') or ())
    if not retailers:
        return None, []
    placeholders = ', '.join(['%s'] * len(retailers))
    table_name = source['table_name']
    date_column = source['date_column']
    query = f"""
        WITH latest_main_batches AS (
            SELECT DISTINCT ON (
                       LOWER(BTRIM(CAST(anchor.account_name AS TEXT)))
                   )
                   LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) AS retailer_key,
                   anchor.batch_id
            FROM {table_name} anchor
            WHERE anchor.{date_column} >= (
                    %s::date::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND anchor.{date_column} < (
                    (%s::date + 1)::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT)))
                  IN ({placeholders})
              AND LOWER(BTRIM(CAST(anchor.page_type AS TEXT))) = 'main'
            ORDER BY LOWER(BTRIM(CAST(anchor.account_name AS TEXT))),
                     anchor.id DESC
        )
        SELECT source.{column_name}, source.account_name, source.item
        FROM {table_name} source
        JOIN latest_main_batches latest
          ON LOWER(BTRIM(CAST(source.account_name AS TEXT))) =
             latest.retailer_key
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
        WHERE source.id = %s
          AND source.{date_column} >= (
                %s::date::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND source.{date_column} < (
                (%s::date + 1)::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND LOWER(BTRIM(CAST(source.page_type AS TEXT))) IN ('main', 'bsr')
          AND {get_tv_validation_condition('source')}
    """
    return query, [retailer.lower() for retailer in retailers]


def select_jiomart_review_record(cursor, source, inspection_date, record_id, column, *, for_format=False):
    """Lock a row from Jiomart's latest operating batch for the requested review."""
    from apps.dx.dx_layer1.siel_retail import jiomart

    allowed_columns = (_get_siel_format_allowed_columns(source, jiomart.RETAILER) if for_format
                       else _get_siel_allowed_columns(source, jiomart.RETAILER))
    if column not in allowed_columns:
        return None
    day = _resolve_siel_null_date(inspection_date, source)['source_date']
    if day < str(jiomart.START):
        return None
    table = source['table_name']
    ctes, params = jiomart.scope_sql(table, day, day)
    cursor.execute(f"""WITH {ctes}
        SELECT target.{column}, target.account_name, target.item, target.batch_id
        FROM {table} target
        WHERE target.id = %s
          AND EXISTS (SELECT 1 {jiomart.LATEST_ROWS} WHERE source.id = target.id)
        FOR UPDATE OF target
    """, (*params, record_id))
    return cursor.fetchone()


def _get_sea_null_retailer(source, *values):
    text = ' '.join(str(value or '').lower() for value in values)
    for retailer in source.get('retailers', ()):
        if retailer.lower() in text:
            return retailer
    return None


def _resolve_sea_null_date(target_date, source):
    if not resolve_monitoring_date:
        return None
    return resolve_monitoring_date(
        target_date, 'SEA', source['source_key']
    )


def _resolve_youtube_null_date(target_date):
    """Treat YouTube as a SEA D-1 source without extending the 15 retail keys."""
    inspection_date = (
        target_date.date() if isinstance(target_date, datetime)
        else target_date
    )
    source_date = inspection_date - timedelta(days=1)
    return {
        'inspection_date': inspection_date.isoformat(),
        'source_date': source_date.isoformat(),
        'offset_days': -1,
        'country': 'SEA',
        'source_key': 'sea_youtube',
    }


def _get_sea_null_anchor_batch(cursor, source, source_date, retailer):
    """Use only the newest MAIN row on the exact SEA source date."""
    if costco_layer2.lowes_dryer.matches(source['product_key'], retailer) and not costco_layer2.lowes_dryer.enabled(source_date):
        return None
    if costco_layer2.homedepot_dryer.matches(source['product_key'], retailer) and not costco_layer2.homedepot_dryer.enabled(source_date):
        return None
    if costco_layer2.bestbuy_dryer.matches(source['product_key'], retailer) and not costco_layer2.bestbuy_dryer.enabled(source_date):
        return None
    if is_costco(retailer) and not costco_layer2.costco.enabled(source_date, source['product_key']):
        return None
    if is_homedepot(retailer) and not homedepot_source_enabled(source_date):
        return None
    table_name = source['table_name']
    date_column = source['date_column']
    cursor.execute(f"""
        SELECT anchor.batch_id
        FROM {table_name} anchor
        WHERE {source_date_sql(date_column, 'anchor', retailer, product=source['product_key'])} = %s
          AND LOWER(TRIM(anchor.account_name)) = LOWER(TRIM(%s))
          AND {page_scope_sql('anchor', anchor=True, retailer=retailer, product=source['product_key'])}
        ORDER BY anchor.id DESC
        LIMIT 1
    """, (source_date, retailer))
    row = cursor.fetchone()
    return row[0] if row and row[0] else None


def _build_sea_null_scope(source, source_date, retailer, batch_id):
    return (
        f"""
            {source_date_sql(source['date_column'], retailer=retailer, product=source['product_key'])} = %s
            AND (
                LOWER(TRIM(account_name)) = LOWER(TRIM(%s))
                OR account_name IS NULL
                OR TRIM(CAST(account_name AS TEXT)) = ''
            )
            AND batch_id = %s
            AND {page_scope_sql(retailer=retailer, product=source['product_key'])}
        """,
        [source_date, retailer, batch_id],
    )


def _build_sea_latest_batch_record_query(source, column_name):
    """Return a row query that resolves blank account_name from its batch."""
    retailers = tuple(source.get('retailers') or ())
    if not retailers:
        return None, []
    retailer_placeholders = ', '.join(['%s'] * len(retailers))
    table_name = source['table_name']
    date_column = source['date_column']
    only_costco = None
    query = f"""
        SELECT source.{column_name}, resolved.account_name, source.item
        FROM {table_name} source
        JOIN (
            SELECT DISTINCT ON (LOWER(TRIM(anchor.account_name)))
                   anchor.account_name,
                   anchor.batch_id
            FROM {table_name} anchor
            WHERE {source_date_sql(date_column, 'anchor', only_costco, product=source['product_key'])} = %s
              AND LOWER(TRIM(anchor.account_name)) IN (
                  {retailer_placeholders}
              )
              AND {page_scope_sql('anchor', anchor=True, product=source['product_key'])}
            ORDER BY LOWER(TRIM(anchor.account_name)), anchor.id DESC
        ) resolved
          ON resolved.batch_id IS NOT DISTINCT FROM source.batch_id
        WHERE source.id = %s
          AND {source_date_sql(date_column, 'source', only_costco, product=source['product_key'], account_column="COALESCE(NULLIF(TRIM(source.account_name), ''), resolved.account_name)")} = %s
          AND (LOWER(TRIM(resolved.account_name)) IN ('homedepot', 'costco') OR {page_scope_sql('source', product=source['product_key'])})
          AND (LOWER(TRIM(source.account_name)) = LOWER(TRIM(resolved.account_name))
               OR source.account_name IS NULL OR TRIM(source.account_name) = '')
    """
    return query, [retailer.lower() for retailer in retailers]


def _youtube_column(check_type, display_columns):
    return {
        'check_type': check_type,
        'display_columns': display_columns,
        'query_columns': display_columns,
        'query_days': 0,
    }


_YOUTUBE_RUN_COLUMNS = [
    'id', 'batch_id', 'collection_date', 'collection_country', 'country_label',
    'status', 'keyword_count', 'filtered_video_count', 'raw_video_count',
    'comment_row_count', 'started_at', 'completed_at',
]
_YOUTUBE_VIDEO_COLUMNS = [
    'id', 'collection_country', 'collection_batch_id', 'video_id', 'keyword',
    'title', 'published_at', 'channel_country', 'created_at',
]
_YOUTUBE_COMMENT_COLUMNS = [
    'id', 'collection_country', 'collection_batch_id', 'comment_id', 'video_id',
    'comment_text_display', 'published_at', 'created_at',
]

_YOUTUBE_NULL_CONFIG = {
    'display_name': 'YouTube',
    'display_order': 3,
    'has_retailer': False,
    'checks': {
        'youtube_country_runs': {
            'display_name': 'Country Runs',
            'table_name': 'youtube_country_collection_runs',
            'date_column': 'collection_date',
            'youtube_scope': 'runs',
            'columns': {
                'batch_id': _youtube_column('both', _YOUTUBE_RUN_COLUMNS),
                'collection_date': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
                'collection_country': _youtube_column('both', _YOUTUBE_RUN_COLUMNS),
                'status': _youtube_column('both', _YOUTUBE_RUN_COLUMNS),
                'keyword_count': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
                'filtered_video_count': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
                'raw_video_count': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
                'comment_row_count': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
                'started_at': _youtube_column('null', _YOUTUBE_RUN_COLUMNS),
            },
        },
        'youtube_videos': {
            'display_name': 'Videos',
            'table_name': 'youtube_videos',
            'date_column': 'created_at',
            'scope_condition': "category = 'HHP'",
            'youtube_scope': 'records',
            'columns': {
                'collection_country': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'collection_batch_id': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'video_id': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'keyword': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'title': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'published_at': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
                'channel_country': _youtube_column('both', _YOUTUBE_VIDEO_COLUMNS),
            },
        },
        'youtube_comments': {
            'display_name': 'Comments',
            'table_name': 'youtube_comments',
            'date_column': 'created_at',
            'youtube_scope': 'records',
            'columns': {
                'collection_country': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
                'collection_batch_id': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
                'comment_id': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
                'video_id': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
                'comment_text_display': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
                'published_at': _youtube_column('both', _YOUTUBE_COMMENT_COLUMNS),
            },
        },
    },
}
_YOUTUBE_REVIEW_COLUMNS = {
    check['table_name']: set(check['columns'])
    for check in _YOUTUBE_NULL_CONFIG['checks'].values()
}


def load_null_check_config(*, cursor=None):
    """
    DB에서 NULL 검증 설정 로드 (3계층: 카테고리 → 그룹 → 컬럼)

    Returns: {
        'tv_retail': {
            'display_name': 'TV Retail',
            'display_order': 1,
            'has_retailer': True,
            'checks': {
                'amazon_tv': {
                    'display_name': 'Amazon',
                    'table_name': 'tv_retail_com',
                    'date_column': 'crawl_datetime',
                    'columns': {
                        'item': {'check_type': 'both', 'display_columns': [...], 'query_columns': [...]},
                        'screen_size': {...},
                    }
                },
                ...
            }
        },
        ...
    }
    """
    global _null_check_config_cache, _null_check_config_cache_time, _null_check_config_cache_generation
    generation_cache = rule_cache_enabled()
    generation = None
    if generation_cache:
        from apps.common.monitoring_cache import monitoring_cache_generation
        try:
            generation = monitoring_cache_generation()
        except (OSError, ValueError):
            pass
    now = time.time()
    if ((not generation_cache or (generation is not None and generation == _null_check_config_cache_generation))
            and _null_check_config_cache is not None and _null_check_config_cache_time
            and (now - _null_check_config_cache_time) < _CACHE_TTL):
        return _null_check_config_cache

    result = {}
    db_load_succeeded = False

    try:
        query = f"""
            SELECT c.category_name as category, c.display_name as cat_display_name,
                   c.display_order, c.has_retailer,
                   g.check_name, g.display_name as group_display_name,
                   g.table_name, g.date_column,
                   col.check_column, col.check_type,
                   col.display_columns, col.query_columns, col.query_days
            FROM {dx_table('monitoring_null_column')} col
            JOIN {dx_table('monitoring_null_group')} g ON g.id = col.group_id
            JOIN {dx_table('monitoring_null_category')} c ON c.id = g.category_id
            WHERE col.is_active = TRUE AND col.is_del = false
              AND g.is_active = TRUE AND g.is_del = false
              AND c.is_active = TRUE AND c.is_del = false
            ORDER BY c.display_order, g.display_order, col.id
        """
        rows = execute_dx_query(query, **({'cursor': cursor, 'protect_transaction': True} if cursor is not None else {}))

        for row in rows:
            category = row.get('category', '')
            table_name = row.get('table_name', '')
            sea_source = _get_sea_null_source_for_table(table_name)
            siel_source = _get_siel_null_source_for_table(table_name)
            sea_retailer = None
            siel_retailer = None
            if sea_source:
                product = sea_source['product_key']
                check_column = row['check_column']
                sea_retailer = _get_sea_null_retailer(
                    sea_source,
                    row.get('group_display_name'),
                    row.get('check_name'),
                )
                if (
                    sea_retailer is None
                    or check_column not in (costco_layer2.NULL_COLUMNS[product] if is_costco(sea_retailer) else homedepot_null_columns(product)
                                            if is_homedepot(sea_retailer) else _get_sea_null_columns(product, sea_retailer))
                ):
                    continue
                category = 'tv_retail' if product == 'tv' else SEA_NULL_CATEGORY_BY_PRODUCT[product]
                table_name = sea_source['table_name']
            elif siel_source:
                source_key = siel_source['source_key']
                check_column = row['check_column']
                siel_retailer = _get_siel_null_retailer(
                    siel_source,
                    row.get('group_display_name'),
                    row.get('check_name'),
                )
                if (
                    siel_retailer is None
                    or check_column not in _get_siel_allowed_columns(
                        siel_source, siel_retailer
                    )
                ):
                    continue
                category = SIEL_NULL_CATEGORY_BY_SOURCE_KEY[source_key]
                table_name = siel_source['table_name']

            if (
                category in EXCLUDED_RETAIL_CATEGORIES
                or table_name in EXCLUDED_RETAIL_TABLES
                or str(table_name).lower() in DISABLED_SOURCE_TABLES
                or str(category).lower() == 'youtube'
                or table_name in YOUTUBE_NULL_TABLES
            ):
                continue
            check_name = (
                sea_retailer.lower() if sea_retailer
                else siel_retailer.lower() if siel_retailer
                else row['check_name']
            )
            check_column = row['check_column']
            display_columns = row.get('display_columns', '') or ''
            query_columns = row.get('query_columns', '') or ''

            if siel_source:
                display_column_list = [
                    col.strip() for col in display_columns.split('|')
                    if col.strip() and col.strip() != 'batch_id'
                ]
                if 'product_url' not in display_column_list:
                    display_column_list.append('product_url')
            else:
                display_column_list = [
                    col.strip() for col in display_columns.split('|')
                    if col.strip()
                ]

            if category not in result:
                result[category] = {
                    'display_name': (
                        f"SEA {sea_source['category']}"
                        if sea_source
                        else f"SIEL {siel_source['category']}"
                        if siel_source
                        else row.get('cat_display_name', '')
                    ),
                    'display_order': (
                        1 if sea_source and sea_source['product_key'] == 'ref'
                        else 2 if sea_source else row.get('display_order', 0)
                    ),
                    'has_retailer': (
                        True if sea_source or siel_source
                        else row.get('has_retailer', False)
                    ),
                    'checks': {}
                }

            if check_name not in result[category]['checks']:
                result[category]['checks'][check_name] = {
                    'display_name': (
                        sea_retailer
                        if sea_source
                        else siel_retailer
                        if siel_source
                        else row.get('group_display_name', '')
                    ),
                    'table_name': table_name,
                    'date_column': (
                        sea_source['date_column']
                        if sea_source
                        else siel_source['date_column']
                        if siel_source
                        else row.get('date_column', '')
                    ),
                    'columns': {}
                }

            result[category]['checks'][check_name]['columns'][check_column] = {
                'check_type': row.get('check_type', 'both'),
                'display_columns': display_column_list,
                'query_columns': [col.strip() for col in query_columns.split('|') if col.strip()],
                # SIEL history is comparison-only and never suppresses old NULLs.
                'query_days': (
                    0 if siel_source else int(row.get('query_days', 0) or 0)
                )
            }

        db_load_succeeded = True

    except Exception as e:
        raise_if_read_timeout(e)
        log_error(e, 'db')
        if cursor is not None:
            raise

    # Jiomart uses the fixed Layer 2 columns and needs no DB rule registration.
    for key, source in SIEL_SOURCE_CONFIG.items():
        required = SIEL_NULL_COLUMNS.get(key, {}).get('jiomart', ())
        if not required:
            continue
        category = SIEL_NULL_CATEGORY_BY_SOURCE_KEY[key]
        category_config = result.setdefault(category, {
            'display_name': f"SIEL {source['category']}", 'display_order': 99,
            'has_retailer': True, 'checks': {},
        })
        columns = {}
        for column in required:
            visible = list(dict.fromkeys((
                'id', 'crawl_datetime', 'item', 'sku', 'retailer_sku_name',
                column, 'product_url',
            )))
            columns[column] = {
                'check_type': 'both', 'display_columns': visible,
                'query_columns': visible, 'query_days': 0,
            }
        category_config['checks']['jiomart'] = {
            'display_name': 'Jiomart', 'table_name': source['table_name'],
            'date_column': source['date_column'], 'columns': columns,
        }

    result = dict(sorted(
        result.items(),
        key=lambda item: (
            item[1].get('display_order')
            if isinstance(item[1].get('display_order'), (int, float))
            else 999
        ),
    ))

    # DB 조회 실패 시 설정을 60초간 빈 상태로 고정하지 않는다.
    if db_load_succeeded:
        unchanged = not generation_cache
        if generation_cache and generation is not None:
            try:
                unchanged = generation == monitoring_cache_generation()
            except (OSError, ValueError):
                unchanged = False
        if unchanged:
            _null_check_config_cache = result
            _null_check_config_cache_time = now
            _null_check_config_cache_generation = generation

    return result


def get_all_categories():
    """모든 대시보드 카테고리 목록 반환 (display_order 순)."""
    categories = list(load_null_check_config().keys())
    runtime = _get_tse_runtime()
    if runtime:
        try:
            tse_config = runtime['load_columns']()
        except Exception as exc:
            raise_if_read_timeout(exc)
            log_error(exc, 'db')
            tse_config = {}
        for product_line, source in runtime['sources'].items():
            if (
                tse_config.get(product_line)
                and source['section_code'] not in categories
            ):
                categories.append(source['section_code'])
    for source in seda_null_validation.SEDA_SOURCE_CONFIG.values():
        if source['section_code'] not in categories:
            categories.append(source['section_code'])
    for source in getattr(seg_validation, 'SEG_SOURCE_CONFIG', {}).values():
        if source['section_code'] not in categories:
            categories.append(source['section_code'])
    return categories


def resolve_stats_category(value):
    """Resolve sidebar names and canonical codes before selecting SQL scopes."""
    value = str(value or '').strip().casefold()
    if not value:
        return None
    config = load_null_check_config()
    for category in get_all_categories():
        aliases = {
            category.casefold(),
            config.get(category, {}).get('display_name', '').casefold(),
            category.removesuffix('_retail').replace('_', ' ').casefold(),
            category.removesuffix('_retail').replace('_', ' ', 1).casefold(),
        }
        if category == 'tv_retail':
            aliases.update(('sea tv', 'sea retail', 'tv retail'))
        if value in aliases and category != 'youtube':
            return category
    raise ValueError('잘못된 검증 대상입니다.')


def get_check_names_by_category(category):
    """특정 카테고리의 모든 check_name 목록 반환"""
    config = load_null_check_config()
    cat_config = config.get(category)
    if not cat_config:
        return []
    return list(cat_config['checks'].keys())


def get_null_check_config(category, check_name, check_column=None):
    """특정 check_name(또는 컬럼)의 NULL 검증 설정 반환"""
    config = load_null_check_config()
    cat_config = config.get(category)
    if not cat_config:
        return None
    check_config = cat_config['checks'].get(check_name)
    if not check_config:
        return None
    if check_column:
        col_config = check_config['columns'].get(check_column)
        if col_config:
            return {
                'table_name': check_config['table_name'],
                'date_column': check_config['date_column'],
                **col_config
            }
        return None
    return check_config


def reload_null_check_config():
    """캐시 초기화 후 다시 로드"""
    global _null_check_config_cache
    _null_check_config_cache = None
    return load_null_check_config()


# ==================== NULL 판정 공통 로직 ====================

def _build_null_sql_condition(col_name, check_type):
    """NULL 판정 SQL 조건 생성 (공통) — stats COUNT / detail WHERE 양쪽에서 사용"""
    if check_type == 'null':
        return f"{col_name} IS NULL"
    elif check_type == 'empty':
        return f"TRIM(CAST({col_name} AS TEXT)) = ''"
    else:  # both
        return f"({col_name} IS NULL OR TRIM(CAST({col_name} AS TEXT)) = '')"


def _is_field_null(val, check_type):
    """NULL 판정 Python 로직 (공통) — detail에서 레코드별 null_fields 판정에 사용"""
    if check_type == 'null':
        return val is None
    elif check_type == 'empty':
        return val is not None and str(val).strip() == ''
    else:  # both
        return val is None or str(val).strip() == ''


def _get_tse_runtime():
    """Load the TSE registry lazily so legacy Layer 2 imports stay isolated."""
    if not all((
        load_tse_retail_columns,
        TSE_SOURCE_CONFIG,
        get_tse_editable_columns,
        get_tse_required_columns,
        get_tse_product_line_for_table,
    )):
        return None

    return {
        'load_columns': load_tse_retail_columns,
        'sources': TSE_SOURCE_CONFIG,
        'max_editable': get_tse_editable_columns,
        'max_required': get_tse_required_columns,
        'product_line_for_table': get_tse_product_line_for_table,
    }


def _get_tse_product_line_for_category(category, runtime=None):
    runtime = runtime or _get_tse_runtime()
    if not runtime:
        return None
    for product_line, source in runtime['sources'].items():
        if source['section_code'] == category:
            return product_line
    return None


def _get_tse_retailer_config(product_line, retailer, runtime=None, config=None):
    """Resolve an active retailer config case-insensitively."""
    runtime = runtime or _get_tse_runtime()
    if not runtime:
        return None
    if config is None:
        config = runtime['load_columns']()
    retailer_key = str(retailer or '').strip().lower()
    if not retailer_key or retailer_key in {
        TSE_UNASSIGNED_RETAILER,
        TSE_UNASSIGNED_DISPLAY_NAME.casefold(),
    }:
        return TSE_UNASSIGNED_DISPLAY_NAME, {
            'retailer': TSE_UNASSIGNED_RETAILER,
            'required_columns': ['account_name'],
            'editable_columns': ['account_name'],
            'unassigned': True,
        }
    product_configs = config.get(product_line, {})
    for display_name, retailer_config in product_configs.items():
        if (
            str(display_name).strip().lower() == retailer_key
            or str(retailer_config.get('retailer') or '').strip().lower()
            == retailer_key
        ):
            return display_name, retailer_config
    return None


def _safe_tse_required_columns(product_line, retailer_config, runtime):
    """Keep DB-configured identifiers inside the server-owned allowlist."""
    allowed = set(runtime['max_required'](product_line))
    return [
        column for column in retailer_config.get('required_columns', [])
        if column in allowed and tse_retailer_supports_column(
            product_line, retailer_config.get('retailer'), column
        )
    ]


def _safe_tse_editable_columns(product_line, retailer_config, runtime):
    """Require both the server maximum and DB ``is_editable`` flag."""
    allowed = set(runtime['max_editable'](product_line))
    return [
        column for column in retailer_config.get('editable_columns', [])
        if column in allowed and tse_retailer_supports_column(
            product_line, retailer_config.get('retailer'), column
        )
    ]


TSE_REVIEW_NULL_COLUMNS = (
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
)


def _get_tse_null_related_columns(column, required_columns):
    """Return fields that share one TSE NULL-detail review group."""
    if column not in TSE_REVIEW_NULL_COLUMNS:
        return [column]
    required = set(required_columns)
    return [
        related for related in TSE_REVIEW_NULL_COLUMNS
        if related in required
    ]


def _get_tse_null_display_columns(column, select_columns):
    """Return the compact default TSE detail columns in display order."""
    price_columns = (
        'final_sku_price', 'original_sku_price', 'savings',
    )
    candidates = ['id', 'crawl_datetime', 'item', 'retailer_sku_name']
    if column in price_columns:
        candidates.extend(price_columns)
    elif column in TSE_REVIEW_NULL_COLUMNS:
        candidates.extend(TSE_REVIEW_NULL_COLUMNS)
    else:
        candidates.append(column)
    candidates.append('product_url')

    available = set(select_columns)
    result = []
    for candidate in candidates:
        if candidate in available and candidate not in result:
            result.append(candidate)
    return result


def _get_tse_null_query_columns(column, select_columns):
    """Return a compact, correction-friendly column list for display SQL."""
    related_columns = (
        TSE_REVIEW_NULL_COLUMNS
        if column in TSE_REVIEW_NULL_COLUMNS else (column,)
    )
    candidates = [
        'id', 'item', 'sku', 'retailer_sku_name', *related_columns,
        'final_sku_price', 'original_sku_price', 'savings',
        'crawl_datetime', 'product_url',
    ]
    available = set(select_columns)
    result = []
    for candidate in candidates:
        if candidate in available and candidate not in result:
            result.append(candidate)
    return result


def _build_tse_country_scope(alias='source'):
    """Keep TSE rows plus missing-country rows that Layer 2 must report."""
    country_column = f'{alias}.country'
    null_condition = _build_null_sql_condition(country_column, 'both')
    return f'({country_column} = %s OR {null_condition})'


TSE_NORMAL_REVIEW_RECHECK_DAYS = 14
TSE_NORMAL_VALUE_REASON = '해당값정상 확인'
TSE_NORMAL_VALUE_REASON_ALIASES = (
    TSE_NORMAL_VALUE_REASON,
    '해당 값 정상 확인',
)


def _tse_review_date(value):
    """Return a date for source/correction values, or ``None`` if invalid."""
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _tse_review_identity(item, retailer_sku_name):
    """Build the stable identity used to carry a normal review forward."""
    item_text = str(item or '').strip()
    retailer_sku_text = str(retailer_sku_name or '').strip()
    if not item_text and not retailer_sku_text:
        return None
    return item_text.casefold(), retailer_sku_text.casefold()


def _load_tse_recent_normal_reviews(
        cursor, canonical_table, retailer, columns, start_date, end_date):
    """Load normal reviews and their original item/SKU identity."""
    if not columns:
        return []
    placeholders = ', '.join(['%s'] * len(columns))
    cursor.execute(f"""
        SELECT correction.record_id,
               correction.column_name,
               correction.memo,
               correction.created_id,
               correction.created_at,
               correction.reason,
               correction.crawl_date,
               reviewed_source.item,
               reviewed_source.retailer_sku_name
        FROM monitoring_corrections correction
        JOIN {canonical_table} reviewed_source
          ON reviewed_source.id = correction.record_id
        WHERE correction.table_name = %s
          AND correction.crawl_date >= %s
          AND correction.crawl_date <= %s
          AND correction.correction_type = 'null_check'
          AND correction.status = 'normal'
          AND LOWER(correction.retailer) = LOWER(%s)
          AND correction.column_name IN ({placeholders})
        ORDER BY correction.crawl_date DESC, correction.id DESC
    """, (
        canonical_table, str(start_date), str(end_date), retailer, *columns,
    ))
    reviews = []
    for row in cursor.fetchall():
        review_date = _tse_review_date(row[6])
        if review_date is None:
            continue
        reviews.append({
            'record_id': row[0],
            'column_name': row[1],
            'memo': row[2],
            'created_id': row[3],
            'created_at': row[4],
            'reason': row[5],
            'crawl_date': review_date,
            'item': row[7],
            'retailer_sku_name': row[8],
            'identity': _tse_review_identity(row[7], row[8]),
        })
    return reviews


def _find_tse_suppressing_review(record, column, row_date, reviews):
    """Return the review that suppresses this identity, if one is active."""
    effective_date = _tse_review_date(row_date)
    if effective_date is None:
        return None
    identity = _tse_review_identity(
        record.get('item'), record.get('retailer_sku_name')
    )
    record_id = str(record.get('id'))
    for review in reviews:
        if review['column_name'] != column:
            continue
        elapsed_days = (effective_date - review['crawl_date']).days
        if elapsed_days < 0 or elapsed_days >= TSE_NORMAL_REVIEW_RECHECK_DAYS:
            continue
        if elapsed_days == 0 and record_id == str(review['record_id']):
            return review
        if review.get('reason') not in TSE_NORMAL_VALUE_REASON_ALIASES:
            continue
        if identity is not None and identity == review['identity']:
            return review
    return None


def _is_tse_review_suppressed(record, column, row_date, reviews):
    """Hide the same reviewed identity until its fourteen-day recheck."""
    return _find_tse_suppressing_review(
        record, column, row_date, reviews
    ) is not None


def get_tse_auto_applied_null_reviews(cursor, target_date):
    """Return prior normal reviews automatically applied to today's NULLs."""
    if uses_new_policy(target_date, 'TSE'):
        return []
    runtime = _get_tse_runtime()
    if not runtime:
        return []
    tse_config = runtime['load_columns']()
    target_date_text = str(target_date)
    auto_logs = []
    seen = set()

    for product_line, source in runtime['sources'].items():
        canonical_table = source['table_name']
        country_scope = _build_tse_country_scope()
        for display_name, retailer_config in tse_config.get(
                product_line, {}).items():
            required_columns = _safe_tse_required_columns(
                product_line, retailer_config, runtime
            )
            if not required_columns:
                continue

            retailer_value = retailer_config['retailer']
            include_unassigned = tse_retailer_include_unassigned(
                retailer_value
            )
            account_scope = "LOWER(source.account_name) = LOWER(%s)"
            if include_unassigned:
                account_scope = f"""(
                    {account_scope}
                    OR source.account_name IS NULL
                    OR TRIM(CAST(source.account_name AS TEXT)) = ''
                )"""

            select_columns = []
            for column_name in (
                    'id', 'item', 'retailer_sku_name', 'crawl_datetime',
                    *required_columns):
                if column_name not in select_columns:
                    select_columns.append(column_name)
            select_sql = ', '.join(
                f'source.{column_name}' for column_name in select_columns
            )
            cursor.execute(f"""
                WITH latest_batch AS (
                    SELECT source.batch_id
                    FROM {canonical_table} source
                    WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                      AND LOWER(source.account_name) = LOWER(%s)
                      AND {country_scope}
                    ORDER BY source.id DESC
                    LIMIT 1
                )
                SELECT {select_sql}
                FROM {canonical_table} source
                WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                  AND {account_scope}
                  AND {country_scope}
                  AND source.batch_id IS NOT DISTINCT FROM
                      (SELECT batch_id FROM latest_batch)
                  AND EXISTS (SELECT 1 FROM latest_batch)
                ORDER BY source.id
            """, (
                target_date_text, retailer_value, TSE_COUNTRY,
                target_date_text, retailer_value, TSE_COUNTRY,
            ))
            current_rows = [
                dict(zip(select_columns, row)) for row in cursor.fetchall()
            ]
            if not current_rows:
                continue

            reviews = _load_tse_recent_normal_reviews(
                cursor,
                canonical_table,
                retailer_value,
                required_columns,
                target_date - timedelta(
                    days=TSE_NORMAL_REVIEW_RECHECK_DAYS - 1
                ),
                target_date - timedelta(days=1),
            )
            if not reviews:
                continue

            for record in current_rows:
                identity = _tse_review_identity(
                    record.get('item'), record.get('retailer_sku_name')
                )
                if identity is None:
                    continue
                for column_name in required_columns:
                    if not _is_field_null(record.get(column_name), 'both'):
                        continue
                    review = _find_tse_suppressing_review(
                        record, column_name, target_date, reviews
                    )
                    if not review or review['crawl_date'] == target_date:
                        continue
                    dedupe_key = (
                        canonical_table, str(retailer_value).casefold(),
                        identity, column_name,
                    )
                    if dedupe_key in seen:
                        continue
                    seen.add(dedupe_key)
                    created_at = review.get('created_at')
                    auto_logs.append({
                        'id': (
                            f"auto:{canonical_table}:{record.get('id')}:"
                            f"{column_name}:{target_date_text}"
                        ),
                        'application_type': '자동 적용',
                        'product_line': source.get(
                            'display_name', product_line
                        ),
                        'table_name': canonical_table,
                        'record_id': record.get('id'),
                        'retailer': display_name or retailer_value,
                        'item': record.get('item') or '',
                        'retailer_sku_name': (
                            record.get('retailer_sku_name') or ''
                        ),
                        'column_name': column_name,
                        'reason': TSE_NORMAL_VALUE_REASON,
                        'memo': review.get('memo') or '',
                        'crawl_date': target_date_text,
                        'applied_date': target_date_text,
                        'created_id': review.get('created_id') or '',
                        'created_at': '',
                        'original_crawl_date': str(review['crawl_date']),
                        'original_created_at': (
                            created_at.strftime('%Y-%m-%d %H:%M:%S')
                            if isinstance(created_at, datetime)
                            else str(created_at or '')
                        ),
                        'handling': (
                            '이전 해당값 정상 확인 자동 적용 · '
                            f'{TSE_NORMAL_REVIEW_RECHECK_DAYS}일 후 재검수'
                        ),
                        'auto_applied': True,
                    })

    return auto_logs


def get_auto_applied_null_reviews(cursor, target_date, category=None, *, strict=False,
                                  review_only=False):
    """Use the same current-cell decisions as the NULL worklist and counts."""
    if not uses_new_policy(target_date, 'TSE'):
        return get_tse_auto_applied_null_reviews(cursor, target_date)
    history_options = {}
    if review_only:
        from .auto_review_scope import load_scope, collect
        scope = load_scope(cursor, target_date)
        if category is None:
            from django.conf import settings
            if getattr(settings, 'DX_DB_POOL_SIZE', 0):
                return collect(scope, target_date, strict=strict, cursor=cursor)
            return collect(scope, target_date, strict=strict)
        history_options['review_filter'] = scope
    if category == 'tv_retail':
        # The history reads public retail rows. Some local runtimes map the
        # master to an absent test table; use the matching public master only
        # when that configured relation is absent and the real one exists.
        cursor.execute('SELECT to_regclass(%s) IS NOT NULL, '
                       'to_regclass(%s) IS NOT NULL',
                       (dx_table('tv_item_mst'), 'public.tv_item_mst'))
        configured_exists, public_exists = cursor.fetchone()
        if not configured_exists and public_exists:
            history_options['use_public_tv_master'] = True
    validation, _issue_count = get_null_stats(
        cursor, target_date, include_youtube=False,
        **({'category': category} if category else {}),
        **history_options,
    )
    from apps.common.monitoring_cache import _has_error
    if _has_error(validation):
        raise RuntimeError('NULL 자동확인 이력을 완전히 조회하지 못했습니다.')
    return validation.get('auto_null_reviews', [])


def get_tse_null_review_logs(cursor, target_date):
    """Return TSE NULL reviews accepted as normal on the selected date."""
    runtime = _get_tse_runtime()
    new_policy = uses_new_policy(target_date, 'TSE')
    if not runtime:
        return {
            'logs': [], 'total': 0, 'date': str(target_date),
            'recheck_days': None if new_policy else TSE_NORMAL_REVIEW_RECHECK_DAYS,
        }

    table_sources = {
        source['table_name']: source
        for source in runtime['sources'].values()
    }
    if not table_sources:
        return {
            'logs': [], 'total': 0, 'date': str(target_date),
            'recheck_days': None if new_policy else TSE_NORMAL_REVIEW_RECHECK_DAYS,
        }

    table_placeholders = ', '.join(['%s'] * len(table_sources))
    if new_policy:
        cursor.execute(f"""
            SELECT correction.id, correction.table_name, correction.record_id,
                   correction.retailer, correction.item, correction.column_name,
                   correction.reason, correction.memo, correction.crawl_date,
                   correction.created_id, correction.created_at,
                   evidence.id, evidence.product_name, evidence.reviewed_at,
                   evidence.auto_apply_from, evidence.revoked_at
            FROM monitoring_corrections correction
            LEFT JOIN public.monitoring_null_review_evidence evidence
              ON evidence.correction_id = correction.id
            WHERE correction.layer = 2
              AND correction.correction_type = 'null_check'
              AND correction.status = 'normal'
              AND correction.crawl_date = %s
              AND correction.table_name IN ({table_placeholders})
            ORDER BY correction.created_at DESC, correction.id DESC
        """, (str(target_date), *table_sources.keys()))
        logs = []
        for row in cursor.fetchall():
            created_at = row[13] or row[10]
            created_text = (
                created_at.isoformat() if hasattr(created_at, 'isoformat')
                else str(created_at or '')
            )
            logs.append({
                'id': row[0], 'correction_id': row[0],
                'application_type': '수동 확인',
                'table_name': row[1], 'record_id': row[2],
                'product_line': table_sources[row[1]].get('display_name', row[1]),
                'retailer': row[3] or '', 'item': row[4] or '',
                'column_name': row[5], 'reason': row[6], 'memo': row[7] or '',
                'crawl_date': str(row[8]), 'applied_date': str(row[8]),
                'created_id': row[9] or '', 'created_at': created_text,
                'original_crawl_date': str(row[8]),
                'original_created_at': created_text,
                'evidence_id': row[11], 'retailer_sku_name': row[12] or '',
                'auto_apply_from': str(row[14]) if row[14] else None,
                'revoked_at': str(row[15]) if row[15] else None,
                'handling': '수동 확인', 'auto_applied': False,
            })
        logs.extend(
            dict(review, handling='동일 상품·항목·값 자동확인')
            for review in get_auto_applied_null_reviews(cursor, target_date)
            if review['table_name'] in table_sources
        )
        return {
            'logs': logs, 'total': len(logs), 'date': str(target_date),
            'recheck_days': None, 'supports_null_auto_review': True,
        }
    reason_placeholders = ', '.join(
        ['%s'] * len(TSE_NORMAL_VALUE_REASON_ALIASES)
    )
    cursor.execute(f"""
        SELECT correction.id,
               correction.table_name,
               correction.record_id,
               correction.retailer,
               correction.item,
               correction.column_name,
               correction.reason,
               correction.memo,
               correction.crawl_date,
               correction.created_id,
               correction.created_at
        FROM monitoring_corrections correction
        WHERE correction.layer = 2
          AND correction.correction_type = 'null_check'
          AND correction.status = 'normal'
          AND correction.crawl_date = %s
          AND correction.reason IN ({reason_placeholders})
          AND correction.table_name IN ({table_placeholders})
        ORDER BY correction.created_at DESC, correction.id DESC
    """, (
        str(target_date), *TSE_NORMAL_VALUE_REASON_ALIASES,
        *table_sources.keys(),
    ))
    correction_rows = cursor.fetchall()

    identities = {}
    record_ids_by_table = {}
    for row in correction_rows:
        record_ids_by_table.setdefault(row[1], set()).add(row[2])

    for table_name, record_ids in record_ids_by_table.items():
        if not record_ids:
            continue
        id_placeholders = ', '.join(['%s'] * len(record_ids))
        cursor.execute(f"""
            SELECT id, item, retailer_sku_name
            FROM {table_name}
            WHERE id IN ({id_placeholders})
        """, tuple(record_ids))
        for record_id, item, retailer_sku_name in cursor.fetchall():
            identities[(table_name, record_id)] = {
                'item': item,
                'retailer_sku_name': retailer_sku_name,
            }

    logs = []
    for row in correction_rows:
        source = table_sources[row[1]]
        identity = identities.get((row[1], row[2]), {})
        created_at = row[10]
        logs.append({
            'id': row[0],
            'application_type': '수동 확인',
            'product_line': source.get('display_name', row[1]),
            'table_name': row[1],
            'record_id': row[2],
            'retailer': row[3] or '',
            'item': identity.get('item') or row[4] or '',
            'retailer_sku_name': identity.get('retailer_sku_name') or '',
            'column_name': row[5],
            'reason': row[6],
            'memo': row[7] or '',
            'crawl_date': str(row[8]) if row[8] else '',
            'applied_date': str(row[8]) if row[8] else '',
            'created_id': row[9] or '',
            'created_at': (
                created_at.strftime('%Y-%m-%d %H:%M:%S')
                if isinstance(created_at, datetime)
                else str(created_at or '')
            ),
            'original_crawl_date': str(row[8]) if row[8] else '',
            'original_created_at': (
                created_at.strftime('%Y-%m-%d %H:%M:%S')
                if isinstance(created_at, datetime)
                else str(created_at or '')
            ),
            'handling': (
                f'해당값 정상 처리 · {TSE_NORMAL_REVIEW_RECHECK_DAYS}일 후 재검수'
            ),
            'auto_applied': False,
        })

    logs.extend(get_tse_auto_applied_null_reviews(cursor, target_date))

    return {
        'logs': logs,
        'total': len(logs),
        'date': str(target_date),
        'recheck_days': TSE_NORMAL_REVIEW_RECHECK_DAYS,
    }


def _get_tse_null_tables(cursor, target_date, runtime, tse_config, review_filter=None):
    """Return TSE NULL cards using only each retailer's latest daily batch."""
    tables = []
    total_issues = 0
    target_date_text = str(target_date)

    for product_line, source in runtime['sources'].items():
        if review_filter is not None and not review_filter(source['table_name']):
            continue
        retailer_rows = []
        table_auto_logs = []
        table_total = 0
        table_issues = 0
        table_fields = []
        canonical_table = source['table_name']
        product_configs = tse_config.get(product_line, {})
        country_scope = _build_tse_country_scope()

        for display_name, retailer_config in product_configs.items():
            if review_filter is not None and not review_filter(canonical_table, retailer_config['retailer']):
                continue
            required_columns = _safe_tse_required_columns(
                product_line, retailer_config, runtime
            )
            if not required_columns:
                continue

            retailer_value = retailer_config['retailer']
            include_unassigned = tse_retailer_include_unassigned(
                retailer_value
            )
            account_scope = "LOWER(source.account_name) = LOWER(%s)"
            if include_unassigned:
                account_scope = f"""(
                    {account_scope}
                    OR source.account_name IS NULL
                    OR TRIM(CAST(source.account_name AS TEXT)) = ''
                )"""
            count_parts = []
            for column in required_columns:
                condition = _build_null_sql_condition(column, 'both')
                count_parts.append(
                    f"COUNT(CASE WHEN {condition} THEN 1 END) AS null_{column}"
                )

            query = f"""
                WITH latest_batch AS (
                    SELECT source.batch_id
                    FROM {canonical_table} source
                    WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                      AND LOWER(source.account_name) = LOWER(%s)
                      AND {country_scope}
                    ORDER BY source.id DESC
                    LIMIT 1
                )
                SELECT (SELECT batch_id FROM latest_batch) AS latest_batch_id,
                       COUNT(*) AS total,
                       {', '.join(count_parts)}
                FROM {canonical_table} source
                WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                  AND {account_scope}
                  AND {country_scope}
                  AND source.batch_id IS NOT DISTINCT FROM
                      (SELECT batch_id FROM latest_batch)
                  AND EXISTS (SELECT 1 FROM latest_batch)
            """
            cursor.execute(
                query,
                (
                    target_date_text, retailer_value, TSE_COUNTRY,
                    target_date_text, retailer_value, TSE_COUNTRY,
                ),
            )
            row = cursor.fetchone()

            latest_batch_id = row[0] if row else None
            total = (row[1] or 0) if row else 0
            fields_detail = {
                column: ((row[index + 2] or 0) if row else 0)
                for index, column in enumerate(required_columns)
            }

            review_stats = {}
            if uses_new_policy(target_date, 'TSE'):
                current_rows = []
                manual_reviews = {}
                if total and any(fields_detail.values()):
                    review_columns = list(dict.fromkeys((
                        'id', 'item', 'retailer_sku_name', *required_columns,
                    )))
                    review_select_sql = ', '.join(
                        f'source.{name}' for name in review_columns
                    )
                    cursor.execute(f"""
                        SELECT {review_select_sql}
                        FROM {canonical_table} source
                        WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                          AND {account_scope} AND {country_scope}
                          AND source.batch_id IS NOT DISTINCT FROM %s
                    """, (target_date_text, retailer_value, TSE_COUNTRY,
                           latest_batch_id))
                    current_rows = [
                        dict(zip(review_columns, current_row))
                        for current_row in cursor.fetchall()
                    ]
                    manual_reviews = _load_current_null_reviews(
                        cursor, canonical_table, target_date,
                        required_columns, retailer_value,
                    )
                normal_reviews, review_stats, auto_logs = review_state(
                    cursor, target_date, current_rows, required_columns,
                    manual_reviews, table_name=canonical_table,
                    country='TSE', product_line=product_line,
                    retailer=retailer_value,
                    is_null=lambda value, _column: _is_field_null(value, 'both'),
                )
                fields_detail = {
                    field: (review_stats['raw_fields_detail'][field]
                            - review_stats['reviewed_fields_detail'][field])
                    for field in required_columns
                }
                table_auto_logs.extend(auto_logs)
            # Earlier inspection dates keep their original fourteen-day rule.
            elif latest_batch_id is not None and any(fields_detail.values()):
                recent_reviews = _load_tse_recent_normal_reviews(
                    cursor,
                    canonical_table,
                    retailer_value,
                    required_columns,
                    target_date - timedelta(
                        days=TSE_NORMAL_REVIEW_RECHECK_DAYS - 1
                    ),
                    target_date,
                )
                if recent_reviews:
                    review_columns = []
                    for review_column in (
                        'id', 'item', 'retailer_sku_name', *required_columns
                    ):
                        if review_column not in review_columns:
                            review_columns.append(review_column)
                    review_select_sql = ', '.join(
                        f'source.{review_column}'
                        for review_column in review_columns
                    )
                    cursor.execute(f"""
                        SELECT {review_select_sql}
                        FROM {canonical_table} source
                        WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                          AND {account_scope}
                          AND {country_scope}
                          AND source.batch_id IS NOT DISTINCT FROM %s
                    """, (
                        target_date_text, retailer_value, TSE_COUNTRY,
                        latest_batch_id,
                    ))
                    current_rows = [
                        dict(zip(review_columns, current_row))
                        for current_row in cursor.fetchall()
                    ]
                    fields_detail = {
                        review_column: sum(
                            1 for current_row in current_rows
                            if _is_field_null(
                                current_row.get(review_column), 'both'
                            )
                            and not _is_tse_review_suppressed(
                                current_row,
                                review_column,
                                target_date,
                                recent_reviews,
                            )
                        )
                        for review_column in required_columns
                    }

            issue_count = sum(fields_detail.values())
            retailer_rows.append({
                'retailer': display_name,
                'total': total,
                'total_null_count': issue_count,
                'status': get_status(issue_count),
                'fields_detail': fields_detail,
                'source_date': target_date_text,
                'inspection_date': target_date_text,
                'latest_batch_id': latest_batch_id,
                **review_stats,
            })
            table_total += total
            table_issues += issue_count
            for column in required_columns:
                if column not in table_fields:
                    table_fields.append(column)

        # Missing account names cannot be assigned safely to Homepro or any
        # future retailer.  Surface every such row in a
        # dedicated NULL-review bucket instead of silently excluding it or
        # attaching it to the first configured retailer.
        unassigned_scope = _build_null_sql_condition(
            'source.account_name', 'both'
        )
        cursor.execute(f"""
            WITH latest_batch AS (
                SELECT source.batch_id
                FROM {canonical_table} source
                WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
                  AND {unassigned_scope}
                  AND {country_scope}
                ORDER BY source.id DESC
                LIMIT 1
            )
            SELECT COUNT(*) AS total,
                   (SELECT batch_id FROM latest_batch) AS latest_batch_id
            FROM {canonical_table} source
            WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
              AND {unassigned_scope}
              AND {country_scope}
              AND source.batch_id IS NOT DISTINCT FROM
                  (SELECT batch_id FROM latest_batch)
              AND EXISTS (SELECT 1 FROM latest_batch)
        """, (
            target_date_text, TSE_COUNTRY,
            target_date_text, TSE_COUNTRY,
        ))
        unassigned_row = cursor.fetchone()
        unassigned_total = (
            (unassigned_row[0] or 0) if unassigned_row else 0
        )
        if unassigned_total:
            unassigned_review_stats = ({
                'supports_null_auto_review': True,
                'raw_null_count': unassigned_total,
                'manual_reviewed_count': 0,
                'auto_reviewed_count': 0,
                'reviewed_null_count': 0,
                'raw_fields_detail': {'account_name': unassigned_total},
                'reviewed_fields_detail': {'account_name': 0},
                'manual_reviewed_fields_detail': {'account_name': 0},
                'auto_reviewed_fields_detail': {'account_name': 0},
            } if uses_new_policy(target_date, 'TSE') else {})
            retailer_rows.append({
                'retailer': TSE_UNASSIGNED_DISPLAY_NAME,
                'total': unassigned_total,
                'total_null_count': unassigned_total,
                'status': get_status(unassigned_total),
                'fields_detail': {'account_name': unassigned_total},
                'source_date': target_date_text,
                'inspection_date': target_date_text,
                'latest_batch_id': (
                    unassigned_row[1] if unassigned_row else None
                ),
                **unassigned_review_stats,
            })
            table_total += unassigned_total
            table_issues += unassigned_total
            if 'account_name' not in table_fields:
                table_fields.append('account_name')

        if retailer_rows:
            tables.append({
                'table': source['section_code'],
                'table_name': source['display_name'],
                'total_records': table_total,
                'total_issues': table_issues,
                'status': get_status(table_issues),
                'retailers': retailer_rows,
                'fields': table_fields,
                'auto_null_reviews': table_auto_logs,
                'source_date': target_date_text,
                'inspection_date': target_date_text,
            })
            add_review_totals(tables[-1], retailer_rows)
            total_issues += table_issues

    return tables, total_issues


def _append_tse_null_stats(cursor, target_date, validation, category=None, review_filter=None):
    """Append TSE stats behind a savepoint so legacy stats still render."""
    runtime = _get_tse_runtime()
    if not runtime:
        return 0
    if category:
        runtime = dict(runtime, sources={
            key: source for key, source in runtime['sources'].items()
            if source['section_code'] == category
        })
        if not runtime['sources']:
            return 0
    savepoint = 'layer2_tse_null_stats'
    cursor.execute(f'SAVEPOINT {savepoint}')
    try:
        tse_config = runtime['load_columns'](cursor=cursor)
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
        cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
        log_error(exc, 'db')
        validation['load_error'] = True
        validation.setdefault('failed_sources', []).append('TSE')
        validation.setdefault('source_errors', {})['TSE'] = normalize_stats_error(exc)
        return 0
    if not any(tse_config.get(key) for key in runtime['sources']):
        cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
        return 0
    try:
        tables, issue_count = _get_tse_null_tables(
            cursor, target_date, runtime, tse_config,
            **({'review_filter': review_filter} if review_filter is not None else {}),
        )
    except Exception as exc:
        cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
        cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
        log_error(exc, 'db')
        validation['load_error'] = True
        validation.setdefault('failed_sources', []).append('TSE')
        validation.setdefault('source_errors', {})['TSE'] = normalize_stats_error(exc)
        return 0

    cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
    validation['tables'].extend(tables)
    for table in tables:
        validation.setdefault('auto_null_reviews', []).extend(
            table.pop('auto_null_reviews', [])
        )
    return issue_count


def _get_tse_null_detail(
    cursor, target_date, category, retailer, column, runtime, tse_config,
    days=1,
):
    """Return latest-batch TSE NULL rows and edit/history metadata."""
    product_line = _get_tse_product_line_for_category(category, runtime)
    source = runtime['sources'].get(product_line) if product_line else None
    resolved = (
        _get_tse_retailer_config(
            product_line, retailer, runtime, tse_config
        )
        if source else None
    )
    if not source or not resolved:
        return {
            'results': [], 'display_config': {}, 'query_config': {},
            'date': str(target_date),
        }

    display_name, retailer_config = resolved
    required_columns = _safe_tse_required_columns(
        product_line, retailer_config, runtime
    )
    if column not in required_columns:
        return {
            'results': [], 'display_config': {}, 'query_config': {},
            'date': str(target_date),
        }

    if retailer_config.get('unassigned'):
        return _get_tse_unassigned_null_detail(
            cursor, target_date, source, product_line, column,
            retailer_config, runtime, days,
        )

    canonical_table = source['table_name']
    retailer_value = retailer_config['retailer']
    target_date_text = str(target_date)
    history_days = min(max(int(days or 1), 1), 30)
    related_columns = _get_tse_null_related_columns(
        column, required_columns
    )
    where_condition = ' OR '.join(
        _build_null_sql_condition(f'source.{related}', 'both')
        for related in related_columns
    )
    where_condition = f'({where_condition})'
    country_scope = _build_tse_country_scope()
    include_unassigned = tse_retailer_include_unassigned(retailer_value)
    account_scope = "LOWER(source.account_name) = LOWER(%s)"
    if include_unassigned:
        account_scope = f"""(
            {account_scope}
            OR source.account_name IS NULL
            OR TRIM(CAST(source.account_name AS TEXT)) = ''
        )"""
    cursor.execute(f"""
        WITH latest_batch AS (
            SELECT source.id, source.batch_id
            FROM {canonical_table} source
            WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
              AND LOWER(source.account_name) = LOWER(%s)
              AND {country_scope}
            ORDER BY source.id DESC
            LIMIT 1
        )
        SELECT source.*
        FROM {canonical_table} source
        CROSS JOIN latest_batch
        WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
          AND {account_scope}
          AND {country_scope}
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
          AND {where_condition}
        ORDER BY source.id
    """, (
        target_date_text, retailer_value, TSE_COUNTRY,
        target_date_text, retailer_value, TSE_COUNTRY,
    ))
    select_columns = [description[0] for description in cursor.description]
    raw_rows = cursor.fetchall()
    column_index = {
        column_name: index for index, column_name in enumerate(select_columns)
    }
    new_policy = uses_new_policy(target_date, 'TSE')
    recent_reviews = [] if new_policy else _load_tse_recent_normal_reviews(
        cursor, canonical_table, retailer_value, related_columns,
        target_date - timedelta(
            days=history_days + TSE_NORMAL_REVIEW_RECHECK_DAYS - 2
        ), target_date,
    )
    normal_reviews = {}
    for review in recent_reviews:
        normal_reviews[
            f"{review['record_id']}_{review['column_name']}"
        ] = {
            'memo': review['memo'],
            'created_id': review['created_id'],
            'created_at': (
                review['created_at'].strftime('%Y-%m-%d %H:%M:%S')
                if isinstance(review['created_at'], datetime)
                else str(review['created_at'] or '') or None
            ),
            'reason': review['reason'],
        }

    def row_as_mapping(row):
        return {
            column_name: row[index]
            for column_name, index in column_index.items()
        }

    review_stats = {}
    if new_policy:
        current_rows = [row_as_mapping(row) for row in raw_rows]
        manual_reviews = _load_current_null_reviews(
            cursor, canonical_table, target_date, related_columns,
            retailer_value,
        )
        normal_reviews, review_stats, _auto_logs = review_state(
            cursor, target_date, current_rows, related_columns, manual_reviews,
            table_name=canonical_table, country='TSE',
            product_line=product_line, retailer=retailer_value,
            is_null=lambda value, _column: _is_field_null(value, 'both'),
        )

    def active_null_fields(row):
        row_record = row_as_mapping(row)
        crawl_date = row_record.get('crawl_datetime') or target_date
        if new_policy:
            return [
                related for related in related_columns
                if _is_field_null(row_record.get(related), 'both')
            ]
        return [
            related for related in related_columns
            if _is_field_null(row_record.get(related), 'both')
            and not _is_tse_review_suppressed(
                row_record,
                related,
                crawl_date,
                recent_reviews,
            )
        ]

    def row_is_suppressed(row):
        if new_policy:
            return False
        row_record = row_as_mapping(row)
        has_group_null = any(
            _is_field_null(row_record.get(related), 'both')
            for related in related_columns
        )
        return has_group_null and not active_null_fields(row)

    is_expanded = False
    item_index = column_index.get('item')
    if history_days > 1 and item_index is not None:
        unreviewed_rows = [
            row for row in raw_rows if not row_is_suppressed(row)
        ]
        error_items = sorted({
            row[item_index]
            for row in unreviewed_rows
            if not _is_field_null(row[item_index], 'both')
        }, key=lambda value: str(value))
        has_missing_item = any(
            _is_field_null(row[item_index], 'both')
            for row in unreviewed_rows
        )
        history_conditions = []
        history_values = []
        if error_items:
            placeholders = ', '.join(['%s'] * len(error_items))
            history_conditions.append(f'source.item IN ({placeholders})')
            history_values.extend(error_items)
        if has_missing_item:
            item_null_condition = _build_null_sql_condition(
                'source.item', 'both'
            )
            history_conditions.append(
                f'(({item_null_condition}) AND ({where_condition}))'
            )

        if history_conditions:
            start_date_text = str(
                target_date - timedelta(days=history_days - 1)
            )
            history_scope = ' OR '.join(history_conditions)
            cursor.execute(f"""
                WITH latest_batches AS (
                    SELECT DISTINCT ON (
                        LEFT(TRIM(source.crawl_datetime), 10),
                        LOWER(source.account_name)
                    )
                           LEFT(TRIM(source.crawl_datetime), 10) AS crawl_date,
                           LOWER(source.account_name) AS retailer_key,
                           source.batch_id,
                           source.id
                    FROM {canonical_table} source
                    WHERE LEFT(TRIM(source.crawl_datetime), 10) >= %s
                      AND LEFT(TRIM(source.crawl_datetime), 10) <= %s
                      AND LOWER(source.account_name) = LOWER(%s)
                      AND {country_scope}
                    ORDER BY crawl_date, retailer_key, source.id DESC
                )
                SELECT source.*
                FROM {canonical_table} source
                JOIN latest_batches latest
                  ON LEFT(TRIM(source.crawl_datetime), 10)
                     = latest.crawl_date
                 AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
                WHERE {account_scope}
                  AND {country_scope}
                  AND ({history_scope})
                ORDER BY source.item,
                         LEFT(TRIM(source.crawl_datetime), 10),
                         source.id
            """, (
                start_date_text, target_date_text, retailer_value, TSE_COUNTRY,
                retailer_value, TSE_COUNTRY, *history_values,
            ))
            raw_rows = cursor.fetchall()
            is_expanded = True

    results = []
    for row in raw_rows:
        row_record = row_as_mapping(row)
        row_date = _tse_review_date(row_record.get('crawl_datetime'))
        is_comparison_row = (
            is_expanded and row_date is not None and row_date != target_date
        )
        # A normal review removes a current error from the active worklist,
        # but it must not erase that row from an item's comparison history.
        if not is_comparison_row and row_is_suppressed(row):
            continue
        record = {}
        for column_name, index in column_index.items():
            value = row[index]
            record[column_name] = (
                value.strftime('%Y-%m-%d %H:%M:%S')
                if isinstance(value, datetime) else value
            )
        record['null_fields'] = (
            [
                related for related in related_columns
                if _is_field_null(row_record.get(related), 'both')
            ]
            if is_comparison_row else active_null_fields(row)
        )
        results.append(record)

    editable_columns = _safe_tse_editable_columns(
        product_line, retailer_config, runtime
    )
    return {
        'results': results,
        'select_cols': select_columns,
        'editable_cols': editable_columns,
        'actual_table': canonical_table,
        'display_config': {
            column: {
                'select_columns': _get_tse_null_display_columns(
                    column, select_columns
                ),
            },
        },
        'query_config': {
            column: _get_tse_null_query_columns(column, select_columns),
        },
        'query_retailer': retailer_value,
        'query_include_unassigned': include_unassigned,
        'supports_day_history': True,
        'normal_reviews': normal_reviews,
        **review_stats,
        'date_column': 'crawl_datetime',
        'date': target_date_text,
        'inspection_date': target_date_text,
        'source_date': target_date_text,
        'history_days': history_days,
        'latest_batch_only': not is_expanded,
        'retailer': display_name,
    }


def _get_tse_unassigned_null_detail(
    cursor, target_date, source, product_line, column, retailer_config,
    runtime, days=1,
):
    """Return TSE rows whose retailer identity itself is missing."""
    if column != 'account_name':
        return {
            'results': [], 'display_config': {}, 'query_config': {},
            'date': str(target_date),
            'inspection_date': str(target_date),
            'source_date': str(target_date),
        }

    history_days = min(max(int(days or 1), 1), 30)
    start_date = target_date - timedelta(days=history_days - 1)
    canonical_table = source['table_name']
    account_scope = _build_null_sql_condition(
        'source.account_name', 'both'
    )
    country_scope = _build_tse_country_scope()
    cursor.execute(f"""
        WITH latest_batches AS (
            SELECT DISTINCT ON (
                LEFT(TRIM(source.crawl_datetime), 10)
            )
                   LEFT(TRIM(source.crawl_datetime), 10) AS crawl_date,
                   source.batch_id,
                   source.id
            FROM {canonical_table} source
            WHERE LEFT(TRIM(source.crawl_datetime), 10) >= %s
              AND LEFT(TRIM(source.crawl_datetime), 10) <= %s
              AND {account_scope}
              AND {country_scope}
            ORDER BY crawl_date, source.id DESC
        )
        SELECT source.*
        FROM {canonical_table} source
        JOIN latest_batches latest
          ON LEFT(TRIM(source.crawl_datetime), 10) = latest.crawl_date
         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
        WHERE {account_scope}
          AND {country_scope}
        ORDER BY LEFT(TRIM(source.crawl_datetime), 10), source.id
    """, (
        str(start_date), str(target_date), TSE_COUNTRY, TSE_COUNTRY,
    ))
    select_columns = [description[0] for description in cursor.description]
    results = []
    for row in cursor.fetchall():
        record = {}
        for column_name, value in zip(select_columns, row):
            record[column_name] = (
                value.strftime('%Y-%m-%d %H:%M:%S')
                if isinstance(value, datetime) else value
            )
        record['null_fields'] = ['account_name']
        results.append(record)

    editable_columns = _safe_tse_editable_columns(
        product_line, retailer_config, runtime
    )
    return {
        'results': results,
        'select_cols': select_columns,
        'editable_cols': editable_columns,
        'actual_table': canonical_table,
        'display_config': {
            column: {
                'select_columns': _get_tse_null_display_columns(
                    column, select_columns
                ),
            },
        },
        'query_config': {
            column: _get_tse_null_query_columns(column, select_columns),
        },
        'query_retailer': '',
        'query_include_unassigned': True,
        'supports_day_history': True,
        'normal_reviews': {},
        'date_column': 'crawl_datetime',
        'date': str(target_date),
        'inspection_date': str(target_date),
        'source_date': str(target_date),
        'history_days': history_days,
        'latest_batch_only': True,
        'retailer': TSE_UNASSIGNED_DISPLAY_NAME,
    }


def get_null_check_query_parts(category, check_name, *, check_config=None):
    """NULL 체크 쿼리 파트 생성 (stats 건수 체크용)"""
    category_config = check_config if check_config is not None else get_null_check_config(category, check_name)
    if not category_config:
        return None

    count_parts = []
    column_names = []

    for col_name, col_config in category_config['columns'].items():
        column_names.append(col_name)
        check_type = col_config.get('check_type', 'both')
        cond = _build_null_sql_condition(col_name, check_type)
        count_parts.append(f"COUNT(CASE WHEN {cond} THEN 1 END) as null_{col_name}")

    return {
        'table_name': category_config['table_name'],
        'date_column': category_config['date_column'],
        'count_parts': count_parts,
        'column_names': column_names,
        'scope_condition': category_config.get('scope_condition'),
        'youtube_scope': category_config.get('youtube_scope'),
    }


def _build_null_date_where(query_parts, target_date):
    """날짜 기준과 신규 YouTube 국가·배치 범위를 함께 생성한다."""
    table_name = query_parts['table_name']
    date_column = query_parts['date_column']
    youtube_scope = query_parts.get('youtube_scope')

    if youtube_scope == 'runs':
        return (
            f"COALESCE({date_column}, DATE(started_at)) = %s",
            [target_date],
        )

    if youtube_scope == 'records':
        missing_country = f"""
            ({table_name}.collection_country IS NULL
             OR TRIM(CAST({table_name}.collection_country AS TEXT)) = '')
        """
        missing_batch = f"""
            ({table_name}.collection_batch_id IS NULL
             OR TRIM(CAST({table_name}.collection_batch_id AS TEXT)) = '')
        """
        return (
            f"""
                (
                    EXISTS (
                        SELECT 1
                        FROM youtube_country_collection_runs matched_run
                        WHERE matched_run.collection_date = %s
                          AND matched_run.collection_country = {table_name}.collection_country
                          AND matched_run.batch_id = {table_name}.collection_batch_id
                    )
                    OR (
                        {missing_country}
                        AND NOT {missing_batch}
                        AND EXISTS (
                            SELECT 1
                            FROM youtube_country_collection_runs batch_run
                            WHERE batch_run.collection_date = %s
                              AND batch_run.batch_id = {table_name}.collection_batch_id
                        )
                    )
                    OR (
                        {missing_batch}
                        AND NOT {missing_country}
                        AND EXISTS (
                            SELECT 1
                            FROM youtube_country_collection_runs country_run
                            WHERE country_run.collection_date = %s
                              AND country_run.collection_country = {table_name}.collection_country
                        )
                    )
                    OR (
                        ({missing_country} OR {missing_batch})
                        AND DATE({table_name}.{date_column}) = %s
                        AND EXISTS (
                            SELECT 1
                            FROM youtube_country_collection_runs day_run
                            WHERE day_run.collection_date = %s
                        )
                    )
                )
            """,
            [target_date, target_date, target_date, target_date, target_date],
        )

    return f"DATE({date_column}) = %s", [target_date]


def _apply_static_scope(date_where, params, query_parts):
    """코드에 고정된 추가 범위 조건만 적용한다."""
    scope_condition = query_parts.get('scope_condition')
    if scope_condition:
        date_where += f" AND ({scope_condition})"

    return date_where, params


def get_non_product_exclusion_condition(table_name, use_public_master=False):
    """Layer 2 TV NULL validation scope excluding item-master non-products."""
    if table_name != 'tv_retail_com':
        return ''

    item_master_table = ('public.tv_item_mst' if use_public_master
                         else dx_table('tv_item_mst'))
    return f"""
        NOT EXISTS (
            SELECT 1
            FROM {item_master_table} non_product
            WHERE non_product.is_product IS FALSE
              AND non_product.item IS NOT DISTINCT FROM {table_name}.item
              AND non_product.account_name IS NOT DISTINCT FROM {table_name}.account_name
        )
    """




def _legacy_null_counts(cursor, query_parts, date_where, params, target_date, retailer_name,
                        has_retailer, monitoring_date, *, optimized=False):
    if not optimized:
        cursor.execute(f"""
            SELECT COUNT(*) as total, {', '.join(query_parts['count_parts'])}
            FROM {query_parts['table_name']} WHERE {date_where}
        """, params)
        counts = cursor.fetchone()
        correction_where = "table_name = %s AND crawl_date = %s AND correction_type = 'null_check' AND status = 'normal'"
        correction_params = [query_parts['table_name'], str(target_date)]
        if has_retailer:
            correction_where += ' AND retailer = %s'
            correction_params.append(retailer_name)
        if monitoring_date:
            correction_where += f" AND record_id IN (SELECT id FROM {query_parts['table_name']} WHERE {date_where})"
            correction_params.extend(params)
        cursor.execute(f"SELECT column_name, COUNT(*) FROM monitoring_corrections WHERE {correction_where} GROUP BY column_name", correction_params)
        corrections = dict(cursor.fetchall())
        row = (*counts, corrections)
    else:
        columns = list(dict.fromkeys((['id'] if monitoring_date else []) + query_parts['column_names']))
        correction_where = "table_name = %s AND crawl_date = %s AND correction_type = 'null_check' AND status = 'normal' AND column_name IS NOT NULL"
        correction_params = [query_parts['table_name'], str(target_date)]
        if has_retailer:
            correction_where += ' AND retailer = %s'
            correction_params.append(retailer_name)
        if monitoring_date:
            correction_where += ' AND record_id IN (SELECT id FROM scoped)'
        cursor.execute(f"""
            WITH scoped AS MATERIALIZED (
                SELECT {', '.join(columns)} FROM {query_parts['table_name']} WHERE {date_where}
            ), corrections AS (
                SELECT column_name, COUNT(*) AS amount FROM monitoring_corrections
                WHERE {correction_where} GROUP BY column_name
            )
            SELECT counts.*, COALESCE((SELECT jsonb_object_agg(column_name, amount) FROM corrections), '{{}}'::jsonb)
            FROM (SELECT COUNT(*) AS total, {', '.join(query_parts['count_parts'])} FROM scoped) counts
        """, [*params, *correction_params])
        row = cursor.fetchone()
    total = row[0] or 0
    fields = {name: row[i + 1] or 0 for i, name in enumerate(query_parts['column_names'])}
    total_null_count = sum(fields.values())
    for column, count in (row[-1] or {}).items():
        if column in fields:
            fields[column] = max(0, fields[column] - count)
            total_null_count = max(0, total_null_count - count)
    return total, fields, total_null_count


def get_null_stats(cursor, target_date, include_youtube=False, category=None,
                   use_public_tv_master=False, review_filter=None):
    """NULL 검증 통계 — 대시보드용"""
    total_null_issues = 0

    null_validation = {
        'type': 'null',
        'type_name': 'NULL 검증',
        'type_name_en': 'Null Validation',
        'description': '필수 필드의 NULL 또는 빈값 검증',
        'icon': '🔍',
        'tables': []
    }

    requested_category = category
    config = {
        key: info for key, info in load_null_check_config(cursor=cursor).items()
        if key != 'youtube' and (category is None or key == category)
    }

    for category, cat_info in config.items():
        cat_retailers = []
        cat_total_records = 0
        cat_total_issues = 0
        savepoint = 'layer2_null_category'
        cursor.execute(f'SAVEPOINT {savepoint}')
        try:
            if (
                sem_validation.product_line_for(category)
                or seg_validation.product_line_for(category)
                or seda_null_validation.product_line_for(category)
                or seib_null_validation.product_line_for(category)
                or seuk_null_validation.product_line_for(category)
            ):
                continue
            if not include_youtube and str(category).lower() == 'youtube':
                continue
            if not cat_info['checks']:
                continue

            display_name = cat_info['display_name']
            has_retailer = cat_info['has_retailer']

            all_cat_fields = []
            sea_source = _get_sea_null_source_for_category(category)
            siel_source = _get_siel_null_source_for_category(category)
            sea_date = (
                _resolve_sea_null_date(target_date, sea_source)
                if sea_source else None
            )
            siel_date = (
                _resolve_siel_null_date(target_date, siel_source)
                if siel_source else None
            )
            monitoring_date = (
                _resolve_youtube_null_date(target_date)
                if str(category).lower() == 'youtube'
                else sea_date or siel_date
            )

            for check_name, check_info in cat_info['checks'].items():
                query_parts = get_null_check_query_parts(category, check_name, check_config=check_info)
                if not query_parts:
                    continue

                retailer_name = check_info['display_name']
                if review_filter is not None and not review_filter(query_parts['table_name'], retailer_name):
                    continue
                is_jiomart = siel_source and retailer_name == 'Jiomart'
                if is_jiomart:
                    from apps.dx.dx_layer1.siel_retail import jiomart
                    if siel_date['source_date'] < str(jiomart.START):
                        continue
                if sea_source and sea_date and costco_layer2.lowes_dryer.matches(sea_source['product_key'], retailer_name) and not costco_layer2.lowes_dryer.enabled(sea_date['source_date']):
                    continue
                if sea_source and sea_date and costco_layer2.homedepot_dryer.matches(sea_source['product_key'], retailer_name) and not costco_layer2.homedepot_dryer.enabled(sea_date['source_date']):
                    continue
                if sea_source and sea_date and costco_layer2.bestbuy_dryer.matches(sea_source['product_key'], retailer_name) and not costco_layer2.bestbuy_dryer.enabled(sea_date['source_date']):
                    continue
                if category == 'tv_retail':
                    sea_source = (costco_layer2.tv_source(SEA_RETAIL_SOURCES)
                                  if is_costco(retailer_name) else SEA_RETAIL_SOURCES.get('tv'))
                if is_costco(retailer_name) and sea_date and not costco_layer2.costco.enabled(sea_date['source_date'], sea_source['product_key']):
                    continue
                anchor_batch_id = None

                if siel_source and siel_date:
                    has_anchor, anchor_batch_id = _get_siel_null_anchor_batch(
                        cursor, siel_source, siel_date['source_date'], retailer_name
                    )
                    if has_anchor:
                        date_where, params = _build_siel_null_scope(
                            siel_source, siel_date['source_date'], retailer_name,
                            anchor_batch_id,
                        )
                    else:
                        date_where, params = 'FALSE', []
                elif (
                    sea_source and sea_date
                    and sea_source.get('latest_main_batch')
                ):
                    anchor_batch_id = _get_sea_null_anchor_batch(
                        cursor, sea_source, sea_date['source_date'], retailer_name
                    )
                    date_where, params = _build_sea_null_scope(
                        sea_source, sea_date['source_date'], retailer_name,
                        anchor_batch_id,
                    )
                else:
                    date_where, params = _build_null_date_where(
                        query_parts,
                        (
                            monitoring_date['source_date']
                            if monitoring_date else target_date
                        ),
                    )
                    date_where, params = _apply_static_scope(
                        date_where, params, query_parts
                    )

                    if has_retailer:
                        date_where += " AND account_name = %s"
                        params.append(retailer_name)

                if query_parts['table_name'] == 'tv_retail_com':
                    date_where += f" AND {get_tv_validation_condition()}"
                    master_options = ({'use_public_master': True}
                                      if use_public_tv_master else {})
                    date_where += ' AND ' + get_non_product_exclusion_condition(
                        query_parts['table_name'], **master_options)

                review_source = siel_source or sea_source
                review_country = 'SIEL' if siel_source else 'SEA'
                new_review_policy = review_source and uses_new_policy(target_date, review_country)
                for column in query_parts['column_names']:
                    if column not in all_cat_fields:
                        all_cat_fields.append(column)
                if not new_review_policy:
                    total, fields_detail, total_null_count = _legacy_null_counts(
                        cursor, query_parts, date_where, params, target_date, retailer_name,
                        has_retailer, monitoring_date, optimized=phase2_enabled(),
                    )

                review_stats = {}
                if new_review_policy:
                    columns = query_parts['column_names']
                    record_columns = list(dict.fromkeys((
                        'id', 'item', 'retailer_sku_name', *columns,
                    )))
                    column_config = check_info['columns']
                    optimized_rows = (null_batch_rows(cursor, query_parts['table_name'], date_where,
                                                     params, columns, column_config)
                                      if phase2_enabled() else None)
                    if optimized_rows is None:
                        cursor.execute(f"""
                            SELECT {', '.join(record_columns)}
                            FROM {query_parts['table_name']}
                            WHERE {date_where}
                        """, params)
                        current_rows = [
                            dict(zip(record_columns, source_row))
                            for source_row in cursor.fetchall()
                        ]
                        evidence_records = None
                        total = len(current_rows)
                    else:
                        current_rows, evidence_records, total = optimized_rows
                    manual_reviews = _load_current_null_reviews(
                        cursor, query_parts['table_name'], target_date,
                        columns, retailer_name,
                    )
                    normal_reviews, review_stats, auto_logs = review_state(
                        cursor, target_date, current_rows, columns,
                        manual_reviews, table_name=query_parts['table_name'],
                        country=review_country,
                        product_line=review_source['source_key'],
                        retailer=retailer_name,
                        **({'evidence_records': evidence_records} if evidence_records is not None else {}),
                        is_null=lambda value, field: _is_field_null(
                            value, column_config[field].get('check_type', 'both'),
                        ),
                    )
                    fields_detail = {
                        field: (review_stats['raw_fields_detail'][field]
                                - review_stats['reviewed_fields_detail'][field])
                        for field in columns
                    }
                    total_null_count = sum(fields_detail.values())
                    null_validation.setdefault('auto_null_reviews', []).extend(
                        auto_logs,
                    )

                retailer_stats = {
                    'retailer': retailer_name,
                    'total': total,
                    'total_null_count': total_null_count,
                    'status': get_status(total_null_count),
                    'fields_detail': fields_detail,
                    **review_stats,
                }
                if sea_source and is_homedepot(retailer_name) and total == 0:
                    retailer_stats.update(status='PENDING',
                        validation_label=homedepot_inspection_label(target_date))
                if sea_source and (is_costco(retailer_name) or sea_source['product_key'] == 'ldy_dryer') and total == 0:
                    retailer_stats.update(status='PENDING', validation_label='미수집')
                if is_jiomart and total == 0:
                    retailer_stats.update(status='PENDING', validation_label='검증할 데이터 없음')
                if monitoring_date:
                    retailer_stats.update({
                        'inspection_date': monitoring_date['inspection_date'],
                        'source_date': monitoring_date['source_date'],
                        'offset_days': monitoring_date['offset_days'],
                        'source_key': monitoring_date['source_key'],
                        'batch_id': anchor_batch_id,
                    })
                cat_retailers.append(retailer_stats)
                cat_total_records += total
                cat_total_issues += total_null_count

            table_stats = {
                'table': category,
                'table_name': display_name,
                'total_records': cat_total_records,
                'total_issues': cat_total_issues,
                'status': get_status(cat_total_issues),
                'retailers': cat_retailers,
                'fields': all_cat_fields
            }
            if monitoring_date:
                table_stats.update({
                    'inspection_date': monitoring_date['inspection_date'],
                    'source_date': monitoring_date['source_date'],
                    'offset_days': monitoring_date['offset_days'],
                    'source_key': monitoring_date['source_key'],
                })
            null_validation['tables'].append(table_stats)
            add_review_totals(table_stats, cat_retailers)
            total_null_issues += cat_total_issues

        except Exception as exc:
            cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
            log_error(exc, 'db')
            null_validation['load_error'] = True
            null_validation.setdefault('failed_sources', []).append(category)
            null_validation.setdefault('source_errors', {})[category] = normalize_stats_error(exc)
            null_validation['tables'].append({
                'table': category, 'table_name': cat_info.get('display_name', category),
                'total_records': cat_total_records, 'total_issues': cat_total_issues, 'status': 'ERROR',
                'error': normalize_stats_error(exc), 'retailers': cat_retailers,
                'partial': bool(cat_retailers),
            })
            total_null_issues += cat_total_issues
        finally:
            cursor.execute(f'RELEASE SAVEPOINT {savepoint}')

    review_options = {'review_filter': review_filter} if review_filter is not None else {}
    total_null_issues += _append_tse_null_stats(
        cursor, target_date, null_validation,
        **review_options,
        **({'category': requested_category} if requested_category else {}),
    )
    total_null_issues += append_stats_safely(
        cursor, target_date, null_validation, 'SEG', seg_validation.append_null_stats,
        **review_options,
        **({'category': requested_category} if requested_category else {})
    )
    total_null_issues += append_stats_safely(
        cursor, target_date, null_validation, 'SEUK', seuk_null_validation.append_null_stats, category=requested_category, **review_options)
    total_null_issues += append_stats_safely(
        cursor, target_date, null_validation, 'SEIB', seib_null_validation.append_null_stats, category=requested_category, **review_options)
    total_null_issues += append_stats_safely(
        cursor, target_date, null_validation, 'SEDA', seda_null_validation.append_null_stats,
        **review_options,
        **({'category': requested_category} if requested_category else {})
    )
    if any(sem_validation.product_line_for(category) for category in config):
        total_null_issues += append_stats_safely(
            cursor, target_date, null_validation, 'SEM', sem_validation.append_null_stats,
            **review_options,
            **({'category': requested_category} if requested_category else {})
        )
    null_validation['total_issues'] = total_null_issues
    null_validation['status'] = ('ERROR' if null_validation.get('load_error') or any(
        table.get('status') == 'ERROR' or any(
            row.get('status') == 'ERROR' for row in table.get('retailers', [])
        ) for table in null_validation['tables']
    ) else get_status(total_null_issues))
    add_review_totals(null_validation, null_validation['tables'])
    return null_validation, total_null_issues


def get_null_detail(cursor, target_date, category, retailer, days, column):
    """NULL 필드 상세 조회 — 특정 컬럼의 NULL 행만 조회. dict 반환."""

    if seuk_null_validation.product_line_for(category):
        return seuk_null_validation.null_detail(cursor, target_date, category, retailer, column, days=days)
    if seib_null_validation.product_line_for(category):
        return seib_null_validation.null_detail(cursor, target_date, category, retailer, column, days=days)
    if seda_null_validation.product_line_for(category):
        return seda_null_validation.null_detail(
            cursor, target_date, category, retailer, column, days=days
        )

    if sem_validation.product_line_for(category):
        return sem_validation.null_detail(
            cursor, target_date, category, column, days=days, retailer=retailer
        )

    if seg_validation.product_line_for(category):
        return seg_validation.null_detail(
            cursor, target_date, category, retailer, column, days=days
        )

    runtime = _get_tse_runtime()
    product_line = _get_tse_product_line_for_category(category, runtime)
    if runtime and product_line:
        tse_config = runtime['load_columns'](cursor=cursor)
        return _get_tse_null_detail(
            cursor, target_date, category, retailer, column,
            runtime, tse_config, days=days,
        )

    if category in EXCLUDED_RETAIL_CATEGORIES:
        return {'results': [], 'display_config': {}, 'query_config': {}, 'date': str(target_date)}

    next_date = target_date + timedelta(days=1)

    # 카테고리 정보 가져오기
    config = load_null_check_config(cursor=cursor)
    cat_info = config.get(category)
    if not cat_info or not cat_info['checks']:
        return {'results': [], 'display_config': {}, 'query_config': {}, 'date': str(target_date)}

    has_retailer = cat_info['has_retailer']

    # retailer 이름으로 check_name 매칭 (display_name 비교)
    check_name = None
    if retailer:
        for cn, check_info in cat_info['checks'].items():
            if check_info['display_name'].lower() == retailer.lower():
                check_name = cn
                break
    if not check_name:
        check_name = list(cat_info['checks'].keys())[0]

    # 설정 가져오기
    category_config = cat_info['checks'].get(check_name)
    if not category_config or column not in category_config['columns']:
        return {'results': [], 'display_config': {}, 'query_config': {}, 'date': str(target_date)}

    col_config = category_config['columns'][column]
    actual_table = category_config['table_name']
    date_col = category_config.get('date_column', 'created_at')
    sea_source = _get_sea_null_source_for_table(actual_table)
    siel_source = _get_siel_null_source_for_table(actual_table)
    if category == 'tv_retail' and not is_costco(retailer):
        sea_source = SEA_RETAIL_SOURCES.get('tv')
    if sea_source and sea_source.get('latest_main_batch'):
        actual_table = sea_source['table_name']
    if siel_source:
        actual_table = siel_source['table_name']
    sea_date = (
        _resolve_sea_null_date(target_date, sea_source)
        if sea_source else None
    )
    siel_date = (
        _resolve_siel_null_date(target_date, siel_source)
        if siel_source else None
    )
    monitoring_date = (
        _resolve_youtube_null_date(target_date)
        if category == 'youtube' else sea_date or siel_date
    )
    detail_target_date = target_date
    if monitoring_date and not (
        sea_source and sea_source.get('latest_main_batch')
    ):
        detail_target_date = datetime.strptime(
            monitoring_date['source_date'], '%Y-%m-%d'
        ).date()
    next_date = detail_target_date + timedelta(days=1)
    anchor_batch_id = None
    query_parts = {
        'table_name': actual_table,
        'date_column': date_col,
        'scope_condition': category_config.get('scope_condition'),
        'youtube_scope': category_config.get('youtube_scope'),
    }

    # WHERE 조건: 해당 컬럼만
    check_type = col_config.get('check_type', 'both')
    where_cond = _build_null_sql_condition(column, check_type)
    related_columns = (list(costco_layer2.METRICS)
                       if is_costco(retailer) and column in costco_layer2.METRICS else [column])
    if len(related_columns) > 1:
        where_cond = '(' + ' OR '.join(_build_null_sql_condition(c, 'both') for c in related_columns) + ')'

    # 쿼리 생성 — 전체 컬럼 조회 (프론트 컬럼 선택 지원)
    if siel_source and siel_date and retailer:
        has_anchor, anchor_batch_id = _get_siel_null_anchor_batch(
            cursor, siel_source, siel_date['source_date'], retailer
        )
        if has_anchor:
            detail_where, params = _build_siel_null_scope(
                siel_source, siel_date['source_date'], retailer,
                anchor_batch_id,
            )
        else:
            detail_where, params = 'FALSE', []
        query = f"""
            SELECT *
            FROM {actual_table}
            WHERE {detail_where}
              AND {where_cond}
            ORDER BY id
        """
    elif (
        sea_source and sea_date and retailer
        and sea_source.get('latest_main_batch')
    ):
        anchor_batch_id = _get_sea_null_anchor_batch(
            cursor, sea_source, sea_date['source_date'], retailer
        )
        detail_where, params = _build_sea_null_scope(
            sea_source, sea_date['source_date'], retailer, anchor_batch_id
        )
        query = f"""
            SELECT *
            FROM {actual_table}
            WHERE {detail_where}
              AND {where_cond}
            ORDER BY id
        """
    elif has_retailer:
        query = f"""
            SELECT *
            FROM {actual_table}
            WHERE {date_col}::timestamp >= %s AND {date_col}::timestamp < %s
              AND {where_cond}
        """
        params = [str(detail_target_date), str(next_date)]
        if retailer:
            query += " AND account_name = %s"
            params.append(retailer)
        if actual_table == 'tv_retail_com':
            query += f" AND {get_tv_validation_condition()}"
            query += f" AND {get_non_product_exclusion_condition(actual_table)}"
        query += f" ORDER BY {date_col}"
    else:
        detail_where, params = _build_null_date_where(
            query_parts, detail_target_date
        )
        detail_where, params = _apply_static_scope(
            detail_where, params, query_parts
        )
        query = f"""
            SELECT *
            FROM {actual_table}
            WHERE {detail_where}
              AND {where_cond}
            ORDER BY {date_col} DESC
        """

    cursor.execute(query, params)
    select_cols = [desc[0] for desc in cursor.description]
    rows = cursor.fetchall()

    # 컬럼 인덱스 매핑
    col_index = {col: idx for idx, col in enumerate(select_cols)}

    # 정상 처리(normal) 건 조회 — 확장 조회 전에 실행하여 정상처리 item 제외
    normal_set = set()
    normal_reviews = {}
    cursor.execute("""
        SELECT record_id, column_name, memo, created_id, created_at, reason
        FROM monitoring_corrections
        WHERE table_name = %s AND crawl_date = %s AND column_name = %s
          AND correction_type = 'null_check' AND status = 'normal'
    """, (actual_table, str(target_date), column))
    for nr_row in cursor.fetchall():
        normal_set.add(nr_row[0])  # record_id만
        normal_reviews[f"{nr_row[0]}_{nr_row[1]}"] = {
            'memo': nr_row[2],
            'created_id': nr_row[3],
            'created_at': nr_row[4].strftime('%Y-%m-%d %H:%M:%S') if nr_row[4] else None,
            'reason': nr_row[5]
        }

    review_stats = {}
    review_source = siel_source or sea_source
    review_country = 'SIEL' if siel_source else 'SEA'
    new_review_policy = bool(
        review_source and uses_new_policy(target_date, review_country)
    )
    if new_review_policy:
        if len(related_columns) > 1:
            normal_reviews = _load_current_null_reviews(cursor, actual_table, target_date, related_columns, retailer)
        normal_reviews, review_stats, _auto_logs = review_state(
            cursor, target_date,
            [dict(zip(select_cols, row)) for row in rows], related_columns,
            normal_reviews, table_name=actual_table, country=review_country,
            product_line=review_source['source_key'],
            retailer=retailer or category_config.get('display_name'),
            is_null=lambda value, _field: _is_field_null(value, check_type),
        )
    current_null_rows = list(rows) if new_review_policy else []

    # retail + days > 1: 오류 item 추출 후 N일치 확장 조회
    is_expanded = False
    id_idx = col_index['id']
    latest_anchor_scope = bool(
        siel_source or (sea_source and sea_source.get('latest_main_batch'))
    )
    if has_retailer and days > 1 and rows:
        item_idx = select_cols.index('item') if 'item' in select_cols else None
        if item_idx is not None:
            # 정상처리 건 제외 후 에러 item 추출
            error_items = list(set(
                r[item_idx] for r in rows if r[item_idx]
                and (new_review_policy or r[id_idx] not in normal_set)
            ))
            if error_items:
                placeholders = ', '.join(['%s'] * len(error_items))
                if siel_source and siel_date:
                    end_source_date = datetime.strptime(
                        siel_date['source_date'], '%Y-%m-%d'
                    ).date()
                    start_source_date = end_source_date - timedelta(
                        days=days - 1
                    )
                    expand_query, expand_params = (
                        _build_siel_null_history_query(
                            siel_source, start_source_date, end_source_date,
                            retailer, error_items,
                        )
                    )
                elif latest_anchor_scope and sea_date:
                    end_source_date = datetime.strptime(
                        sea_date['source_date'], '%Y-%m-%d'
                    ).date()
                    start_source_date = end_source_date - timedelta(
                        days=days - 1
                    )
                    date_text = source_date_sql(date_col, retailer=retailer, product=sea_source['product_key'])
                    expand_query = f"""
                        WITH latest_batches AS (
                            SELECT DISTINCT ON ({date_text})
                                   {date_text} AS source_date,
                                   batch_id
                            FROM {actual_table}
                            WHERE {date_text} >= %s
                              AND {date_text} <= %s
                              AND LOWER(TRIM(account_name)) = LOWER(TRIM(%s))
                              AND {page_scope_sql(anchor=True, retailer=retailer, product=sea_source['product_key'])}
                            ORDER BY {date_text}, id DESC
                        )
                        SELECT source.*
                        FROM {actual_table} source
                        JOIN latest_batches latest
                          ON {source_date_sql(date_col, 'source', retailer, product=sea_source['product_key'])} = latest.source_date
                         AND source.batch_id IS NOT DISTINCT FROM latest.batch_id
                        WHERE (
                                LOWER(TRIM(source.account_name)) =
                                    LOWER(TRIM(%s))
                                OR source.account_name IS NULL
                                OR TRIM(CAST(source.account_name AS TEXT)) = ''
                              )
                          AND {page_scope_sql('source', retailer=retailer, product=sea_source['product_key'])}
                          AND source.item IN ({placeholders})
                        ORDER BY source.item, source.{date_col}, source.id
                    """
                    expand_params = [
                        str(start_source_date), str(end_source_date),
                        retailer, retailer, *error_items,
                    ]
                else:
                    start_date = detail_target_date - timedelta(days=days - 1)
                    non_product_scope = get_non_product_exclusion_condition(actual_table)
                    expand_query = f"""
                        SELECT *
                        FROM {actual_table}
                        WHERE {date_col}::timestamp >= %s AND {date_col}::timestamp < %s
                          AND account_name = %s
                          AND item IN ({placeholders})
                          {f'AND {get_tv_validation_condition()}' if actual_table == 'tv_retail_com' else ''}
                          {f'AND {non_product_scope}' if non_product_scope else ''}
                        ORDER BY item, {date_col}
                    """
                    expand_params = [str(start_date), str(next_date), retailer] + error_items
                cursor.execute(expand_query, expand_params)
                rows = cursor.fetchall()
                if new_review_policy:
                    expanded_ids = {row[id_idx] for row in rows}
                    rows.extend(
                        row for row in current_null_rows
                        if row[id_idx] not in expanded_ids
                    )
                is_expanded = True

    results = []
    field_indexes = [(field, col_index[field]) for field in related_columns if field in col_index]
    costco_dates = is_costco(retailer)
    for row in rows:
        if not new_review_policy and row[id_idx] in normal_set:
            continue
        null_fields = [field for field, idx in field_indexes if _is_field_null(row[idx], check_type)]
        if not is_expanded and not null_fields:
            continue
        record_data = dict(zip(select_cols, row))
        for name, value in record_data.items():
            if isinstance(value, datetime):
                record_data[name] = (value.isoformat() if costco_dates else
                                     _format_detail_datetime(value, SIEL_BUSINESS_TIMEZONE if siel_source else None))
        record_data['null_fields'] = null_fields
        if sea_source and sea_source.get('latest_main_batch'):
            annotate_source_date(record_data, retailer, display_kst=costco_dates)
        results.append(record_data)

    # display_config, query_config 생성
    display_config = {}
    query_config = {}
    display_cols = col_config.get('display_columns', [])
    query_cols = col_config.get('query_columns', [])
    if sea_source and (is_costco(retailer) or sea_source['product_key'] == 'ldy_dryer'):
        display_cols = costco_layer2.display_columns(sea_source['product_key'], column)
        if sea_source['product_key'] == 'ldy_dryer':
            display_cols = list(dict.fromkeys((*display_cols[:3], 'sku', *display_cols[3:])))
        query_cols = display_cols
    if display_cols:
        display_config[column] = {'select_columns': display_cols}
    if query_cols:
        query_config[column] = query_cols

    # 리테일러 전체 수집항목 컬럼 + 수정 가능 컬럼
    all_retail_cols = []
    editable_cols = []
    if has_retailer and retailer:
        if siel_source:
            all_retail_cols = list(select_cols)
            editable_cols = sorted(_get_siel_allowed_columns(siel_source, retailer))
        elif latest_anchor_scope:
            all_retail_cols = list(select_cols)
            editable_cols = get_editable_columns(
                sea_source.get('product_line', sea_source['source_key']),
                retailer, cursor=cursor,
            )
            if is_costco(retailer):
                editable_cols = list(dict.fromkeys((*costco_layer2.NULL_COLUMNS[sea_source['product_key']], *costco_layer2.PRICES)))
        else:
            product_line = 'tv' if category == 'tv_retail' else 'hhp'
            retail_cols_data = load_retail_columns(cursor=cursor)
            all_retail_cols = retail_cols_data.get(product_line, {}).get(retailer, [])
            editable_cols = get_editable_columns(product_line, retailer, cursor=cursor)

    response = {
        'results': results,
        'select_cols': all_retail_cols,
        'editable_cols': editable_cols,
        'actual_table': actual_table,
        'display_config': display_config,
        'query_config': query_config,
        'normal_reviews': normal_reviews,
        'date_column': date_col,
        'date': str(target_date),
        **review_stats,
    }
    # SELECT * already supplied the physical column order for this source.
    if results and (sea_source or siel_source):
        response['copy_sql_columns'] = select_cols
    if monitoring_date:
        supports_day_history = bool(has_retailer)
        response.update({
            'inspection_date': monitoring_date['inspection_date'],
            'source_date': monitoring_date['source_date'],
            'offset_days': monitoring_date['offset_days'],
            'source_key': monitoring_date['source_key'],
            'batch_id': anchor_batch_id,
            'supports_day_history': supports_day_history,
            'history_days': days if supports_day_history else 1,
        })
        if siel_source:
            response['business_timezone'] = SIEL_BUSINESS_TIMEZONE
            if str(retailer or '').strip().casefold() == 'jiomart':
                from apps.dx.dx_layer1.siel_retail import jiomart
                response['active_from'] = str(jiomart.START)
    return response


# null_review 테이블 화이트리스트
VALID_TABLES_UPDATE = ({
    'tv_retail_com',
    'public.tv_retail_com',
    'public.ref_retail_com', 'public.ldy_retail_com',
    'public.ldy_dryer_retail',
    'youtube_country_collection_runs', 'youtube_videos', 'youtube_comments',
    'market_trend', 'market_comp_product', 'market_comp_event', 'openai_forecast_results',
} | set(TSE_TABLE_TO_PRODUCT_LINE) | {
    source['table_name'] for source in SIEL_SOURCE_CONFIG.values()
} | {
    source['table_name']
    for source in getattr(sem_validation, 'SEM_SOURCE_CONFIG', {}).values()
} | {
    source['table_name']
    for source in getattr(seg_validation, 'SEG_SOURCE_CONFIG', {}).values()
} | {
    source['table_name'] for source in seda_null_validation.SEDA_SOURCE_CONFIG.values()
} | {
    source['table_name'] for source in seuk_null_validation.SEUK_SOURCE_CONFIG.values()
} | {
    source['table_name'] for source in seib_null_validation.SEIB_SOURCE_CONFIG.values()
}) - DISABLED_SOURCE_TABLES


def _null_evidence_save_source(table_name):
    """Resolve evidence scope only from the fixed retail source allowlists."""
    basename = _table_basename(table_name)
    groups = (
        ('SEA', SEA_RETAIL_SOURCES),
        ('SEDA', seda_null_validation.SEDA_SOURCE_CONFIG),
        ('SEIB', seib_null_validation.SEIB_SOURCE_CONFIG),
        ('SEUK', seuk_null_validation.SEUK_SOURCE_CONFIG),
        ('SIEL', SIEL_SOURCE_CONFIG),
        ('SEM', getattr(sem_validation, 'SEM_SOURCE_CONFIG', {})),
        ('SEG', getattr(seg_validation, 'SEG_SOURCE_CONFIG', {})),
        ('TSE', TSE_SOURCE_CONFIG or {}),
    )
    for country, sources in groups:
        for key, source in sources.items():
            if _table_basename(source.get('table_name')) != basename:
                continue
            product = source.get('category') or source.get('product_key') or key.split('_')[-1]
            return country, str(product).upper(), source
    return None


def _capture_null_review_record(cursor, table_name, record_id, column_name,
                                inspection_date, evidence_source, retailer=None):
    """Lock and capture the value plus identity from the validated source row."""
    country, _product, source = evidence_source
    day = datetime.strptime(str(inspection_date), '%Y-%m-%d').date()
    source_day = day - timedelta(days=1) if country in {'SEA', 'SEDA'} else day
    if country == 'SIEL':
        date_where, date_params = _siel_date_bounds(source, str(source_day))
    else:
        date_column = source.get('date_column', 'crawl_datetime')
        date_where = (f"{source_date_sql(date_column, retailer=retailer, product=source.get('product_key', ''))} = %s" if country == 'SEA' and (source.get('latest_main_batch') or is_costco(retailer))
                      else f"{raw_source_date_sql(date_column)} = %s" if country == 'SEUK' or (country == 'SEM' and source.get('source_key') == 'sem_ldy_dryer')
                      else f"LEFT(TRIM(CAST({date_column} AS TEXT)), 10) = %s")
        date_params = [str(source_day)]
    # table_name and column_name have already passed the normal-review
    # allowlists; the source/date identifiers above are server-owned constants.
    cursor.execute(f"""
        SELECT id, item, retailer_sku_name, {column_name}, account_name
        FROM {table_name}
        WHERE id = %s AND {date_where}
        FOR UPDATE
    """, (record_id, *date_params))
    row = cursor.fetchone()
    if not row:
        return None
    record = {'id': row[0], 'item': row[1], 'retailer_sku_name': row[2],
              'account_name': row[4]}
    record[column_name] = row[3]
    return record


def save_null_review(cursor, conn, table_name, record_id, column_name, status, memo, reason, crawl_date, correction_type, username, *, commit: bool = True):
    """NULL 검증 정상 처리 저장. dict 반환."""

    valid_correction_types = {'null': 'null_check', 'format': 'format_check', 'duplicate': 'duplicate_check'}
    correction_type_value = valid_correction_types.get(correction_type, 'null_check')

    if not all([table_name, record_id, column_name, status]):
        return {'error': '필수 파라미터 누락', 'status_code': 400}

    # 정상 처리만 허용 (reverted 불가)
    if status != 'normal':
        return {'error': '잘못된 status 값', 'status_code': 400}

    if table_name not in VALID_TABLES_UPDATE:
        return {'error': '허용되지 않는 테이블', 'status_code': 400}

    if correction_type_value == 'null_check' and is_non_target_metric(column_name, reason):
        return {
            'error': '금액·별점·별점 수·리뷰 수의 NULL은 수집 대상 제품 아님으로 확인할 수 없습니다. 값을 보정하거나 다른 확인 사유를 선택해 주세요.',
            'status_code': 400,
        }

    sea_source = _get_sea_null_source_for_table(table_name)
    siel_source = _get_siel_null_source_for_table(table_name)
    sem_product_line = sem_validation.product_line_for(table_name)
    seg_product_line = seg_validation.product_line_for(table_name)
    seda_product_line = seda_null_validation.product_line_for(table_name)
    seuk_product_line = seuk_null_validation.product_line_for(table_name)
    seib_product_line = seib_null_validation.product_line_for(table_name)
    is_siel_format_review = bool(
        siel_source and correction_type_value == 'format_check'
    )
    if not reason and not is_siel_format_review:
        return {'error': '이유 선택은 필수입니다', 'status_code': 400}
    if seuk_product_line:
        if correction_type not in {'null', 'null_check'} or column_name not in seuk_null_validation.get_seuk_null_columns(seuk_product_line):
            return {'error': 'SEUK NULL 검수 대상 컬럼이 아닙니다', 'status_code': 400}
    if seib_product_line:
        allowed = (seib_format_validation.get_format_columns(seib_product_line)
                   if correction_type_value == 'format_check'
                   else seib_null_validation.get_seib_null_columns(seib_product_line))
        if correction_type_value not in {'null_check', 'format_check'} or column_name not in allowed:
            return {'error': 'SEIB 검수 대상 컬럼이 아닙니다', 'status_code': 400}
    if seda_product_line:
        if correction_type not in {'null', 'null_check', 'format'}:
            return {'error': 'SEDA는 NULL/형식 검수만 지원합니다', 'status_code': 400}
        seda_handler = seda_format_validation if correction_type == 'format' else seda_null_validation
        seda_columns = seda_format_validation.get_format_columns if correction_type == 'format' else seda_null_validation.get_seda_null_columns
        if column_name not in seda_columns(seda_product_line):
            return {'error': '허용되지 않는 컬럼', 'status_code': 400}
    if (
        sea_source
        and column_name not in set(SEA_NULL_COLUMNS.get(sea_source['product_key'], ())).union(
            costco_layer2.NULL_COLUMNS[sea_source['product_key']],
            _get_sea_null_columns('ldy_dryer', 'Bestbuy') if sea_source['product_key'] == 'ldy_dryer' else (),
            costco_layer2.FORMAT_COLUMNS.get(sea_source['product_key'], ()),
            costco_layer2.DRYER_FORMAT_COLUMNS if sea_source['product_key'] == 'ldy_dryer' else (),
            costco_layer2.LOWES_DRYER_FORMAT_COLUMNS if sea_source['product_key'] == 'ldy_dryer' else (),
            homedepot_null_columns(sea_source['product_key']), homedepot_format_columns(sea_source['product_key']))
    ):
        return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    if siel_source:
        if correction_type_value not in {'null_check', 'format_check'}:
            return {
                'error': 'SIEL은 NULL/형식 검수만 지원합니다',
                'status_code': 400,
            }
        siel_allowed_columns = (
            _get_siel_format_allowed_columns(siel_source)
            if correction_type_value == 'format_check'
            else _get_siel_allowed_columns(siel_source)
        )
        if column_name not in siel_allowed_columns:
            return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    if sem_product_line:
        if correction_type_value not in {'null_check', 'format_check'}:
            return {
                'error': 'SEM은 NULL/형식 검수만 지원합니다',
                'status_code': 400,
            }
        sem_allowed_columns = sem_validation.get_review_allowed_columns(
            sem_product_line, correction_type_value, retailer=None
        )
        if column_name not in sem_allowed_columns:
            return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    if (
        seg_product_line
        and correction_type_value not in {'null_check', 'format_check'}
    ):
        return {
            'error': 'SEG는 NULL/형식 검수만 지원합니다',
            'status_code': 400,
        }

    runtime = _get_tse_runtime()
    tse_product_line = None
    if runtime:
        try:
            tse_product_line = runtime['product_line_for_table'](table_name)
        except ValueError:
            tse_product_line = None
    if tse_product_line:
        tse_allowed_columns = (
            runtime['max_editable'](tse_product_line)
            if correction_type_value == 'format_check'
            else runtime['max_required'](tse_product_line)
        )
        if column_name not in set(tse_allowed_columns):
            return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    youtube_columns = _YOUTUBE_REVIEW_COLUMNS.get(table_name)
    if youtube_columns is not None and column_name not in youtube_columns:
        return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    # 신규 YouTube 테이블에는 account_name/item 컬럼이 없다.
    if youtube_columns is not None:
        select_columns = column_name
    else:
        select_columns = f"{column_name}, account_name, item"

    if seuk_product_line:
        try:
            row = seuk_null_validation.select_record(
                cursor, crawl_date, seuk_product_line, record_id, column_name)
        except (TypeError, ValueError):
            return {'error': '검수일 또는 검수 대상이 올바르지 않습니다', 'status_code': 400}
    elif seib_product_line:
        try:
            row = seib_null_validation.select_record(
                cursor, crawl_date, seib_product_line, record_id, column_name,
                format_columns=(seib_format_validation.get_format_columns(seib_product_line)
                                if correction_type_value == 'format_check' else None),
            )
        except (TypeError, ValueError):
            return {'error': '검수일 또는 검수 대상이 올바르지 않습니다', 'status_code': 400}
    elif seda_product_line:
        try:
            row = seda_handler.select_record(
                cursor, crawl_date, seda_product_line, record_id, column_name
            )
        except (TypeError, ValueError):
            return {'error': '검수일 또는 검수 대상이 올바르지 않습니다', 'status_code': 400}
    elif sem_product_line:
        try:
            row = sem_validation.fetch_review_record(
                cursor, crawl_date, sem_product_line, record_id, column_name
            )
        except Exception as exc:
            log_error(exc, 'db')
            return {'error': 'SEM 검수 대상 조회 실패', 'status_code': 500}
    elif seg_product_line:
        try:
            row = seg_validation.fetch_review_record(
                cursor, crawl_date, seg_product_line, record_id, column_name,
                correction_type_value,
            )
        except Exception as exc:
            log_error(exc, 'db')
            return {'error': 'SEG 검증 대상 조회 실패', 'status_code': 500}
    else:
        if tse_product_line:
            country_scope = _build_tse_country_scope()
            cursor.execute(f"""
                SELECT {select_columns}
                FROM {table_name} source
                WHERE source.id = %s
                  AND {country_scope}
                  AND LEFT(TRIM(source.crawl_datetime), 10) = %s
            """, (record_id, TSE_COUNTRY, str(crawl_date)))
        elif siel_source:
            siel_date = _resolve_siel_null_date(crawl_date, siel_source)
            if not siel_date:
                return {'error': 'SIEL 날짜 설정 조회 실패', 'status_code': 500}
            scope_query, retailer_params = _build_siel_latest_batch_record_query(
                siel_source, column_name
            )
            if not scope_query:
                return {'error': 'SIEL 리테일러 설정 조회 실패', 'status_code': 500}
            cursor.execute(scope_query, (
                siel_date['source_date'], siel_date['source_date'],
                *retailer_params, record_id,
                siel_date['source_date'], siel_date['source_date'],
            ))
        elif sea_source:
            sea_date = _resolve_sea_null_date(crawl_date, sea_source)
            if not sea_date:
                return {'error': 'SEA 날짜 설정 조회 실패', 'status_code': 500}
            scope_query, retailer_params = _build_sea_latest_batch_record_query(
                sea_source, column_name
            )
            if not scope_query:
                return {'error': 'SEA 리테일러 설정 조회 실패', 'status_code': 500}
            cursor.execute(scope_query, (
                sea_date['source_date'], *retailer_params,
                record_id, sea_date['source_date'],
            ))
        else:
            cursor.execute(
                f"SELECT {select_columns} FROM {table_name} WHERE id = %s",
                (record_id,)
            )
        row = cursor.fetchone()
        if not row and siel_source and correction_type in {'null', 'null_check', 'format'}:
            row = select_jiomart_review_record(
                cursor, siel_source, crawl_date, record_id, column_name,
                for_format=correction_type_value == 'format_check',
            )
    if not row:
        return {'error': '해당 레코드가 없습니다', 'status_code': 404}

    old_value = row[0]
    if (siel_source and correction_type_value == 'null_check'
            and str(row[1] or '').strip().casefold() == 'jiomart'
            and not _is_field_null(old_value, 'both')):
        return {'error': '현재 NULL 검수 대상이 아닙니다', 'status_code': 409}
    if seuk_product_line and not seuk_null_validation.missing(old_value):
        return {'error': '현재 NULL 검수 대상이 아닙니다', 'status_code': 409}
    if seib_product_line and correction_type_value == 'null_check' and not seib_null_validation.missing(old_value):
        return {'error': '현재 NULL 검수 대상이 아닙니다', 'status_code': 409}
    if seda_product_line and correction_type_value == 'null_check' and not seda_null_validation.missing(old_value):
        return {'error': '현재 NULL 검수 대상이 아닙니다', 'status_code': 409}
    retailer = None if youtube_columns is not None else row[1]
    if sea_source:
        if costco_layer2.homedepot_dryer.matches(sea_source['product_key'], retailer) and correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'HomeDepot 건조기는 NULL·형식 검수를 지원합니다', 'status_code': 400}
        if costco_layer2.lowes_dryer.matches(sea_source['product_key'], retailer) and correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'Lowes 건조기는 NULL·형식 검수만 지원합니다', 'status_code': 403}
        if costco_layer2.bestbuy_dryer.matches(sea_source['product_key'], retailer) and correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'Bestbuy 건조기는 NULL·형식 검수만 지원합니다', 'status_code': 400}
        if is_costco(retailer) and correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'Costco는 NULL·형식 검수만 지원합니다', 'status_code': 400}
        allowed = (costco_layer2.DRYER_FORMAT_COLUMNS if correction_type_value == 'format_check' and sea_source['product_key'] == 'ldy_dryer' and (is_costco(retailer) or costco_layer2.bestbuy_dryer.matches(sea_source['product_key'], retailer))
                   else (costco_layer2.FORMAT_COLUMNS if correction_type_value == 'format_check' else costco_layer2.NULL_COLUMNS).get(sea_source['product_key'], ()) if is_costco(retailer) else homedepot_format_columns(sea_source['product_key'])
                   if is_homedepot(retailer) and correction_type_value == 'format_check'
                   else homedepot_null_columns(sea_source['product_key']) if is_homedepot(retailer)
                   else costco_layer2.LOWES_DRYER_FORMAT_COLUMNS if costco_layer2.lowes_dryer.matches(sea_source['product_key'], retailer) and correction_type_value == 'format_check'
                   else _get_sea_null_columns(sea_source['product_key'], retailer))
        if column_name not in allowed:
            return {'error': '허용되지 않은 리테일러별 컬럼', 'status_code': 400}
    if seda_product_line:
        retailer = seda_null_validation.display_seda_retailer(retailer)
    item_value = (
        None if youtube_columns is not None
        else str(row[2]) if row[2] else None
    )
    if sem_product_line:
        try:
            allowed_columns = sem_validation.get_review_allowed_columns(
                sem_product_line, correction_type_value, retailer
            )
        except ValueError:
            return {'error': '허용되지 않는 리테일러', 'status_code': 400}
        if column_name not in allowed_columns:
            return {'error': '허용되지 않은 리테일러별 컬럼', 'status_code': 400}

    if (
        seg_product_line
        and column_name not in seg_validation.get_review_allowed_columns(
            seg_product_line, retailer, correction_type_value
        )
    ):
        return {'error': '허용되지 않은 리테일러별 컬럼', 'status_code': 400}

    if tse_product_line:
        try:
            tse_config = runtime['load_columns']()
            retailer_config = _get_tse_retailer_config(
                tse_product_line, retailer, runtime, tse_config
            )
        except Exception as exc:
            log_error(exc, 'db')
            return {'error': 'TSE 설정 조회 실패', 'status_code': 500}
        if not retailer_config:
            return {'error': '허용되지 않는 리테일러', 'status_code': 400}
        if not retailer:
            retailer = retailer_config[1].get('retailer') or retailer_config[0]
        configured_columns = (
            _safe_tse_editable_columns(
                tse_product_line, retailer_config[1], runtime
            )
            if correction_type_value == 'format_check'
            else _safe_tse_required_columns(
                tse_product_line, retailer_config[1], runtime
            )
        )
        if column_name not in configured_columns:
            return {'error': '허용되지 않는 컬럼', 'status_code': 400}

    if (
        siel_source
        and column_name not in (
            _get_siel_format_allowed_columns(siel_source, retailer)
            if correction_type_value == 'format_check'
            else _get_siel_allowed_columns(siel_source, retailer)
        )
    ):
        return {'error': '허용되지 않는 리테일러별 컬럼', 'status_code': 400}

    evidence_source = (
        _null_evidence_save_source(table_name)
        if correction_type_value == 'null_check' else None
    )
    capture_evidence = bool(evidence_source and str(crawl_date) >= '2026-09-12')
    evidence_record = None
    if capture_evidence:
        try:
            inspection_day = datetime.strptime(str(crawl_date), '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return {'error': '검수일 형식이 올바르지 않습니다', 'status_code': 400}
        if inspection_day > datetime.now(ZoneInfo('Asia/Seoul')).date():
            return {'error': '미래 검수일의 확인은 저장할 수 없습니다', 'status_code': 400}
        evidence_record = _capture_null_review_record(
            cursor, table_name, record_id, column_name, crawl_date, evidence_source, retailer=retailer,
        )
        if not evidence_record or not _is_field_null(evidence_record[column_name], 'both'):
            if commit: conn.rollback()
            return {
                'error': '현재 NULL 검수 대상이 아닙니다. 다시 조회해 주세요.',
                'status_code': 409,
            }
        if evidence_record[column_name] != old_value:
            if commit: conn.rollback()
            return {'error': '확인 대상 값이 변경됐습니다. 다시 조회해 주세요.', 'status_code': 409}
        previous_item = '' if row[2] is None else str(row[2])
        captured_item = '' if evidence_record.get('item') is None else str(evidence_record['item'])
        if previous_item != captured_item:
            if commit: conn.rollback()
            return {'error': '확인 대상 상품이 변경됐습니다. 다시 조회해 주세요.', 'status_code': 409}
        current_account = str(evidence_record.get('account_name') or '').strip()
        same_retailer = (
            seda_null_validation.seda_retailer_key(current_account)
            == seda_null_validation.seda_retailer_key(retailer)
            if seda_product_line else
            current_account.casefold() == str(retailer or '').strip().casefold()
        )
        if current_account and not same_retailer:
            if commit: conn.rollback()
            return {'error': '리테일러가 변경됐습니다. 다시 조회해 주세요.', 'status_code': 409}

    # 중복 정상처리 체크
    cursor.execute("""
        SELECT id FROM monitoring_corrections
        WHERE table_name = %s AND record_id = %s AND column_name = %s
          AND correction_type = %s AND status = 'normal' AND crawl_date = %s
    """, (table_name, record_id, column_name, correction_type_value, str(crawl_date)))
    if cursor.fetchone():
        if capture_evidence and commit:
            conn.rollback()
        return {'error': '이미 정상처리된 항목입니다', 'status_code': 400}

    if sem_product_line:
        retailer = sem_validation._validation_retailer(sem_product_line, retailer)
    now = datetime.now()

    # monitoring_corrections에 이력 저장 (실제 데이터는 수정하지 않음)
    insert_sql = """
        INSERT INTO monitoring_corrections
            (layer, correction_type, table_name, record_id, column_name,
             old_value, new_value, crawl_date, created_id, created_at, status, memo, reason, retailer, item)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    insert_params = (
        2, correction_type_value, table_name, record_id, column_name,
        str(old_value) if old_value is not None else None,
        None,
        crawl_date, username, now, status, memo or None,
        reason or None, retailer or None, item_value
    )
    if not capture_evidence:
        cursor.execute(insert_sql, insert_params)
        if commit: conn.commit()
        return {'success': True, 'status': status}

    from apps.common.null_review_evidence import save_manual_evidence
    country, product_line, _source = evidence_source
    try:
        cursor.execute(insert_sql + ' RETURNING id', insert_params)
        correction_row = cursor.fetchone()
        if not correction_row:
            raise ValueError('NULL 확인 이력을 저장하지 못했습니다.')
        normal_review = save_manual_evidence(
            cursor, correction_id=correction_row[0], inspection_date=crawl_date,
            record=evidence_record, column_name=column_name, reason=reason,
            reviewer=username, memo=memo, table_name=table_name,
            country=country, product_line=product_line, retailer=retailer,
        )
        if normal_review is None:
            raise ValueError('NULL 확인 근거를 저장하지 못했습니다.')
        if commit: conn.commit()
    except Exception:
        if commit: conn.rollback()
        raise
    return {'success': True, 'status': status, 'normal_review': normal_review,
            'supports_null_auto_review': True}
