"""
anomaly_validation 서비스 — 중복 검증 비즈니스 로직
cursor + params 를 받아 plain dict 를 반환한다.
"""

from datetime import date, datetime
import re
from zoneinfo import ZoneInfo
from apps.common.dx_performance import phase2_enabled
from apps.common.sea_collection import homedepot_source_enabled, homedepot_inspection_label
from apps.common.sea_layer2 import (
    is_homedepot, layer2_sources,
)
from apps.common import costco_layer2
from apps.common.costco_layer2 import page_scope_sql, source_date_sql, is_costco

from apps.common.retail_columns import (
    get_editable_columns, get_duplicate_key_columns,
    get_retailer_list, get_retail_duplicate_keys,
)
from apps.common.retail_validation import get_tv_validation_condition
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.dx.dx_layer2.common.context import get_status, append_stats_safely, normalize_stats_error
from apps.dx.dx_layer2 import seg_validation, sem_validation
from apps.dx.dx_layer2 import seda_duplicate_validation, seib_duplicate_validation, seuk_duplicate_validation

try:
    from apps.common.retail_columns import get_tse_retailer_columns
    from apps.common.tse_retail import TSE_COUNTRY, TSE_SOURCE_CONFIG
except ImportError:  # Backward-compatible fallback for isolated legacy tests.
    get_tse_retailer_columns = None
    TSE_COUNTRY = 'TSE'
    TSE_SOURCE_CONFIG = {}

try:
    from apps.common.tse_retail import tse_retailer_include_unassigned
except (ImportError, AttributeError):
    def tse_retailer_include_unassigned(_retailer):
        return False

try:
    from apps.common.inspection_dates import resolve_monitoring_date
    from apps.common.sea_retail import SEA_RETAIL_SOURCES
except (ImportError, AttributeError):
    resolve_monitoring_date = None
    SEA_RETAIL_SOURCES = {}

SEA_RETAIL_SOURCES = costco_layer2.sources(layer2_sources(SEA_RETAIL_SOURCES), include_dryer=True, include_homedepot_dryer=True)

try:
    from apps.common.siel_retail import (
        SIEL_BUSINESS_TIMEZONE,
        SIEL_SOURCE_CONFIG,
    )
except (ImportError, AttributeError):
    SIEL_BUSINESS_TIMEZONE = 'Asia/Seoul'
    SIEL_SOURCE_CONFIG = {}


SEA_DUPLICATE_SECTION_BY_PRODUCT = {
    'ref': 'sea_ref_retail',
    'ldy': 'sea_ldy_retail',
    'ldy_dryer': 'sea_ldy_dryer_retail',
}
SEA_DUPLICATE_PRODUCT_BY_SECTION = {
    section_code: product_key
    for product_key, section_code in SEA_DUPLICATE_SECTION_BY_PRODUCT.items()
}
SIEL_DUPLICATE_SECTION_BY_SOURCE = {
    source_key: f'{source_key}_retail'
    for source_key in SIEL_SOURCE_CONFIG
}
SIEL_DUPLICATE_SOURCE_BY_SECTION = {
    section_code: source_key
    for source_key, section_code in SIEL_DUPLICATE_SECTION_BY_SOURCE.items()
}


# table 파라미터 화이트리스트
VALID_TABLES_ANOMALY = {
    'tv_retail',
    'market_trend', 'market_product', 'market_event',
} | {
    section_code
    for product_key, section_code in SEA_DUPLICATE_SECTION_BY_PRODUCT.items()
    if SEA_RETAIL_SOURCES.get(product_key)
} | {
    section_code
    for source_key, section_code in SIEL_DUPLICATE_SECTION_BY_SOURCE.items()
    if SIEL_SOURCE_CONFIG.get(source_key)
} | {
    source['section_code'] for source in TSE_SOURCE_CONFIG.values()
} | {
    source['section_code']
    for source in getattr(seg_validation, 'SEG_SOURCE_CONFIG', {}).values()
} | {
    source['section_code'] for source in seda_duplicate_validation.SEDA_SOURCE_CONFIG.values()
} | {
    source['section_code'] for source in sem_validation.SEM_SOURCE_CONFIG.values()
} | {
    source['section_code'] for source in seuk_duplicate_validation.SEUK_SOURCE_CONFIG.values()
} | {
    source['section_code'] for source in seib_duplicate_validation.SEIB_SOURCE_CONFIG.values()
}
_YOUTUBE_VIDEO_DUP_KEYS = (
    'video_id', 'keyword', 'collection_country', 'collection_batch_id'
)

# 테이블별 중복 키 / 날짜 컬럼 / 오전오후 구분 매핑
_DUP_TABLE_CONFIG = {
    'tv_retail': {
        'actual': 'tv_retail_com',
        'dup_keys': 'item, account_name',
        'date_col': 'crawl_datetime',
        'use_period': True,
        'retailer_col': 'account_name',
    },
    'market_trend': {
        'actual': 'market_trend',
        'dup_keys': 'keyword',
        'date_col': 'crawl_at_local_time',
        'use_period': False,
        'retailer_col': None,
    },
    'market_product': {
        'actual': 'market_comp_product',
        'dup_keys': 'batch_id, samsung_series_name, comp_brand, comp_series_name',
        'date_col': 'created_at',
        'use_period': False,
        'retailer_col': None,
    },
    'market_event': {
        'actual': 'market_comp_event',
        'dup_keys': 'batch_id, comp_brand, comp_sku_name',
        'date_col': 'created_at',
        'use_period': False,
        'retailer_col': None,
    },
}

for _sea_product_key, _sea_section_code in (
        SEA_DUPLICATE_SECTION_BY_PRODUCT.items()):
    _sea_source = SEA_RETAIL_SOURCES.get(_sea_product_key)
    if not _sea_source:
        continue
    _DUP_TABLE_CONFIG[_sea_section_code] = {
        'actual': _sea_source['table_name'],
        'dup_keys': 'item' if _sea_product_key == 'ldy_dryer' else 'page_type, item',
        'date_col': _sea_source['date_column'],
        'use_period': False,
        'retailer_col': 'account_name',
        'sea_product_key': _sea_product_key,
        'backup_table': _sea_source['backup_table'],
    }

if SEA_RETAIL_SOURCES.get('tv'):
    VALID_TABLES_ANOMALY.add('costco_tv_retail')
    _DUP_TABLE_CONFIG['costco_tv_retail'] = {
        'actual': 'public.tv_retail_com', 'dup_keys': 'item',
        'date_col': 'crawl_datetime', 'use_period': False,
        'retailer_col': 'account_name', 'sea_product_key': 'tv', 'costco_only': True,
    }

# 직접 상세조회·중복삭제 API도 중단 원본 테이블에 접근하지 못하게 한다.
for _table_key, _table_config in tuple(_DUP_TABLE_CONFIG.items()):
    if _table_config['actual'] in DISABLED_SOURCE_TABLES:
        VALID_TABLES_ANOMALY.discard(_table_key)
        _DUP_TABLE_CONFIG.pop(_table_key)


def _sea_duplicate_product_key(table):
    value = str(table or '').strip().lower()
    if value == 'costco_tv_retail':
        return 'tv'
    if value in SEA_DUPLICATE_PRODUCT_BY_SECTION:
        return SEA_DUPLICATE_PRODUCT_BY_SECTION[value]
    for product_key, source in SEA_RETAIL_SOURCES.items():
        if product_key not in SEA_DUPLICATE_SECTION_BY_PRODUCT:
            continue
        table_name = str(source.get('table_name') or '').strip().lower()
        if value in {
            product_key,
            str(source.get('key') or '').strip().lower(),
            table_name,
            table_name.split('.')[-1],
        }:
            return product_key
    return None


def _resolve_sea_duplicate_retailer(source, retailer):
    retailer_key = str(retailer or '').strip().casefold()
    for configured in source.get('retailers', ()):
        if retailer_key == str(configured).strip().casefold():
            return configured
    return None


def _fetch_sea_duplicate_rows(cursor, source_date, source, retailer_value, *, keys_only=False):
    """Fetch the latest SEA appliance batch using each retailer's date/page policy."""
    if costco_layer2.homedepot_dryer.matches(source['product_key'], retailer_value) and not costco_layer2.homedepot_dryer.enabled(source_date):
        return []
    if costco_layer2.bestbuy_dryer.matches(source['product_key'], retailer_value) and not costco_layer2.bestbuy_dryer.enabled(source_date):
        return []
    if is_homedepot(retailer_value) and not homedepot_source_enabled(source_date):
        return []
    if is_costco(retailer_value) and not costco_layer2.costco.enabled(source_date, source['product_key']):
        return []
    canonical_table = source['table_name']
    date_column = source['date_column']
    date_sql = source_date_sql(date_column, 'source', retailer_value, product=source['product_key'])
    select_columns = [
        'id', 'batch_id', 'country', 'account_name', 'page_type', 'item',
        'sku', 'retailer_sku_name', 'final_sku_price', date_column,
        'product_url',
    ]
    if keys_only:
        select_columns = ['id', 'batch_id', 'account_name', 'page_type', 'item']
    elif source['product_key'] == 'tv':
        select_columns.remove('sku')
    if source['product_key'] == 'ldy_dryer':
        select_columns.remove('page_type')
    order_columns = 'source.item, source.id' if source['product_key'] == 'ldy_dryer' or is_costco(retailer_value) else 'UPPER(TRIM(source.page_type)), source.item, source.id'
    # Keep the one-row anchor out of the per-product nested loop. Inlining it
    # made PostgreSQL repeat the same latest-batch scan hundreds of times.
    cursor.execute(f"""
        WITH latest_batch AS MATERIALIZED (
            SELECT source.batch_id
            FROM {canonical_table} source
            WHERE {date_sql} = %s
              AND LOWER(TRIM(source.account_name)) = LOWER(TRIM(%s))
              AND {page_scope_sql('source', anchor=True, retailer=retailer_value, product=source['product_key'])}
            ORDER BY source.id DESC
            LIMIT 1
        )
        SELECT {', '.join('source.' + column for column in select_columns)}
        FROM {canonical_table} source
        CROSS JOIN latest_batch
        WHERE {date_sql} = %s
          AND (
              LOWER(TRIM(source.account_name)) = LOWER(TRIM(%s))
              OR source.account_name IS NULL
              OR TRIM(CAST(source.account_name AS TEXT)) = ''
          )
          AND (
              UPPER(TRIM(COALESCE(source.country, ''))) = 'SEA'
              OR source.country IS NULL
              OR TRIM(CAST(source.country AS TEXT)) = ''
          )
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
          AND {page_scope_sql('source', retailer=retailer_value, product=source['product_key'])}
        ORDER BY {order_columns}
    """, (
        str(source_date), retailer_value,
        str(source_date), retailer_value,
    ))
    return [
        dict(zip(select_columns, row))
        for row in cursor.fetchall()
    ]


def _serialize_sea_duplicate_row(row):
    return {
        key: (str(value) if value is not None and key != 'id' else value)
        for key, value in row.items()
    }


def build_sea_duplicate_groups(rows, retailer=None, product=None):
    """Combined-rank sources use item; legacy sources use page_type+item."""
    grouped = {}
    for row in rows:
        retailer_key = _duplicate_key(row.get('account_name') or retailer)
        page_type_key = ('all' if product == 'ldy_dryer' or is_homedepot(retailer_key) or is_costco(retailer_key)
                         else _duplicate_key(row.get('page_type')))
        item_key = _duplicate_key(row.get('item'))
        if not page_type_key or not item_key:
            continue
        grouped.setdefault((retailer_key, row.get('batch_id'), page_type_key, item_key), []).append(row)

    groups = []
    for duplicate_rows in grouped.values():
        if len(duplicate_rows) <= 1:
            continue
        first = duplicate_rows[0]
        sku_values = {
            _duplicate_key(row.get('sku')) or ''
            for row in duplicate_rows
        }
        name_values = {
            _duplicate_key(row.get('retailer_sku_name')) or ''
            for row in duplicate_rows
        }
        is_mapping_conflict = len(sku_values) > 1 or len(name_values) > 1
        duplicate_type = (
            '상품 매핑 충돌' if is_mapping_conflict else '완전 중복'
        )
        home_depot = product == 'ldy_dryer' or is_homedepot(first.get('account_name') or retailer) or is_costco(first.get('account_name') or retailer)
        page_type = '' if home_depot else _duplicate_text(first.get('page_type')).upper()
        scope_label = (first.get('account_name') or retailer) if home_depot else page_type
        item = _duplicate_text(first.get('item'))
        groups.append({
            'duplicate_type': duplicate_type,
            'page_type': page_type,
            'item': item,
            'retailer_sku_name': ', '.join(sorted({
                _duplicate_text(row.get('retailer_sku_name'))
                for row in duplicate_rows
                if _duplicate_text(row.get('retailer_sku_name'))
            })),
            'dup_count': len(duplicate_rows),
            'reason': (
                f'{scope_label}의 동일 item에 서로 다른 SKU/상품명이 '
                f'{len(duplicate_rows)}건 연결됨'
                if is_mapping_conflict else
                f'{scope_label}의 동일 item이 최신 배치에 '
                f'{len(duplicate_rows)}건 수집됨'
            ),
            'records': [
                _serialize_sea_duplicate_row(row) for row in duplicate_rows
            ],
        })
    groups.sort(key=lambda group: (
        group['page_type'], group['item'], group['duplicate_type']
    ))
    return groups


def _get_sea_anomaly_detail(
        cursor, target_date, table, retailer, page, page_size):
    product_key = _sea_duplicate_product_key(table)
    if table == 'tv_retail' and is_costco(retailer):
        product_key = 'tv'
    source = SEA_RETAIL_SOURCES.get(product_key)
    retailer_value = (
        _resolve_sea_duplicate_retailer(source, retailer) if source else None
    )
    if not source or not retailer_value or not resolve_monitoring_date:
        return {
            'date': str(target_date), 'table': table, 'retailer': retailer,
            'select_cols': {'group': [], 'record': []},
            'editable_cols': [], 'actual_table': '', 'readonly': True,
            'results': {
                'duplicates': [], 'total_groups': 0, 'page': page,
                'page_size': page_size, 'total_pages': 0,
            },
        }

    date_mapping = resolve_monitoring_date(
        target_date, 'SEA', source['source_key']
    )
    source_date = date.fromisoformat(date_mapping['source_date'])
    rows = _fetch_sea_duplicate_rows(
        cursor, source_date, source, retailer_value
    )
    groups = build_sea_duplicate_groups(rows, retailer_value, product_key)
    total_groups = len(groups)
    total_pages = (
        (total_groups + page_size - 1) // page_size if total_groups else 0
    )
    offset = (page - 1) * page_size
    return {
        'date': date_mapping['inspection_date'],
        'inspection_date': date_mapping['inspection_date'],
        'source_date': date_mapping['source_date'],
        'offset_days': date_mapping['offset_days'],
        'date_column': source['date_column'],
        'table': table,
        'retailer': retailer_value,
        'cleanup_table': 'costco_tv_retail' if product_key == 'tv' and is_costco(retailer_value) else table,
        'select_cols': {
            'group': [
                'duplicate_type', *([] if product_key == 'ldy_dryer' or is_homedepot(retailer_value) or is_costco(retailer_value) else ['page_type']), 'item',
                'retailer_sku_name', 'dup_count', 'reason',
            ],
            'record': [
                'id', *([] if product_key == 'tv' else ['sku']), 'retailer_sku_name', 'final_sku_price',
                source['date_column'], 'product_url',
            ],
        },
        'editable_cols': [],
        'actual_table': source['table_name'],
        'backup_table': source['backup_table'],
        'readonly': product_key == 'ldy_dryer',
        'readonly_message': '건조기 중복 검증은 확인 전용이며 자동 삭제하지 않습니다.' if product_key == 'ldy_dryer' else '',
        'results': {
            'duplicates': groups[offset:offset + page_size],
            'total_groups': total_groups,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        },
    }


def _append_sea_anomaly_stats(cursor, target_date, validation, category=None):
    if not resolve_monitoring_date:
        return 0
    savepoint = 'layer2_sea_duplicate_stats'
    total_issues = 0
    for product_key, section_code in (('tv', 'tv_retail'), *SEA_DUPLICATE_SECTION_BY_PRODUCT.items()):
        if category and category != section_code:
            continue
        retailer_rows = []
        table_records = 0
        table_issues = 0
        cursor.execute(f'SAVEPOINT {savepoint}')
        try:
            source = SEA_RETAIL_SOURCES.get(product_key)
            if not source:
                continue
            date_mapping = resolve_monitoring_date(
                target_date, 'SEA', source['source_key']
            )
            source_date = date.fromisoformat(date_mapping['source_date'])
            if product_key == 'ldy_dryer' and not costco_layer2.costco.enabled(source_date, product_key):
                continue
            for retailer_value in source.get('retailers', ()):
                if product_key == 'tv' and not is_costco(retailer_value):
                    continue
                if is_costco(retailer_value) and not costco_layer2.costco.enabled(source_date, source['product_key']):
                    continue
                if costco_layer2.homedepot_dryer.matches(product_key, retailer_value) and not costco_layer2.homedepot_dryer.enabled(source_date):
                    continue
                if costco_layer2.bestbuy_dryer.matches(product_key, retailer_value) and not costco_layer2.bestbuy_dryer.enabled(source_date):
                    continue
                rows = _fetch_sea_duplicate_rows(
                    cursor, source_date, source, retailer_value,
                    **({'keys_only': True} if phase2_enabled() else {}),
                )
                duplicate_count = len(build_sea_duplicate_groups(rows, retailer_value, product_key))
                retailer_rows.append({
                    'retailer': retailer_value,
                    'total': len(rows),
                    'duplicate_groups': duplicate_count,
                    'duplicate_keys': ['item' if product_key == 'ldy_dryer' or is_homedepot(retailer_value) or is_costco(retailer_value) else 'page_type + item'],
                    'status': 'PENDING' if (product_key == 'ldy_dryer' or is_homedepot(retailer_value) or is_costco(retailer_value)) and not rows else get_status(duplicate_count),
                    'validation_label': ('미수집' if (product_key == 'ldy_dryer' or is_costco(retailer_value)) and not rows else homedepot_inspection_label(target_date) if is_homedepot(retailer_value) and not rows else ''),
                })
                table_records += len(rows)
                table_issues += duplicate_count
            if product_key == 'tv':
                tv_table = next((t for t in validation['tables'] if t['table'] == 'tv_retail'), None)
                if tv_table is not None:
                    tv_table['retailers'].extend(retailer_rows)
                    tv_table['total_records'] += table_records
                    tv_table['total_issues'] += table_issues
                    tv_table['duplicate_groups'] += table_issues
                    if tv_table.get('status') == 'ERROR':
                        tv_table['partial'] = True
                    else:
                        tv_table['status'] = get_status(tv_table['total_issues'])
                total_issues += table_issues
                continue
            validation['tables'].append({
                'table': section_code,
                'table_name': f"SEA {source['category']}",
                'total_records': table_records,
                'total_issues': table_issues,
                'duplicate_groups': table_issues,
                'duplicate_keys': ['item'] if product_key == 'ldy_dryer' else ['page_type + item'],
                'status': get_status(table_issues),
                'retailers': retailer_rows,
                'inspection_date': date_mapping['inspection_date'],
                'source_date': date_mapping['source_date'],
                'offset_days': date_mapping['offset_days'],
            })
            total_issues += table_issues
        except Exception as exc:
            cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
            print(f'[WARN] layer2_sea_duplicate_stats: {exc}')
            validation['load_error'] = True
            validation.setdefault('failed_sources', []).append('SEA')
            validation.setdefault('source_errors', {})['SEA'] = normalize_stats_error(exc)
            failed_code = section_code
            failed_table = next((table for table in validation['tables'] if table['table'] == failed_code), None)
            if failed_table is None:
                failed_table = {'table': failed_code, 'table_name': f'SEA {product_key.upper()}',
                                'total_records': 0, 'total_issues': 0,
                                'duplicate_groups': 0, 'retailers': []}
                validation['tables'].append(failed_table)
            failed_table['status'] = 'ERROR'
            failed_table['error'] = normalize_stats_error(exc)
            if retailer_rows or failed_table.get('total_records'):
                failed_table['partial'] = True
            failed_table.setdefault('retailers', []).extend(retailer_rows)
            failed_table['total_records'] += table_records
            failed_table['total_issues'] += table_issues
            failed_table['duplicate_groups'] = failed_table.get('duplicate_groups', 0) + table_issues
            total_issues += table_issues
        finally:
            cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
    return total_issues


def _siel_duplicate_source_key(table):
    value = str(table or '').strip().lower()
    if value in SIEL_SOURCE_CONFIG:
        return value
    if value in SIEL_DUPLICATE_SOURCE_BY_SECTION:
        return SIEL_DUPLICATE_SOURCE_BY_SECTION[value]
    for source_key, source in SIEL_SOURCE_CONFIG.items():
        table_name = str(source.get('table_name') or '').strip().lower()
        if value in {table_name, table_name.split('.')[-1]}:
            return source_key
    return None


def _resolve_siel_duplicate_retailer(source, retailer):
    retailer_key = str(retailer or '').strip().casefold()
    for configured in source.get('retailers', ()):
        if retailer_key == str(configured).strip().casefold():
            return configured
    return None


def _fetch_siel_duplicate_rows(
        cursor, source_date, source, retailer_value):
    """Fetch the KST-day batch used for the retailer's collection check."""
    canonical_table = source['table_name']
    date_column = source['date_column']
    select_columns = [
        'id', 'batch_id', 'country', 'account_name', 'page_type', 'item',
        'sku', 'retailer_sku_name', 'final_sku_price', date_column,
        'product_url',
    ]
    if retailer_value == 'Jiomart':
        from apps.dx.dx_layer1.siel_retail import jiomart

        select_columns.remove('page_type')
        ctes, params = jiomart.scope_sql(canonical_table, source_date, source_date)
        columns = ', '.join('source.' + column for column in select_columns)
        cursor.execute(f'WITH {ctes} SELECT {columns} {jiomart.LATEST_ROWS} ORDER BY source.item, source.id', params)
        return [dict(zip(select_columns, row)) for row in cursor.fetchall()]
    cursor.execute(f"""
        WITH latest_batch AS (
            SELECT source.batch_id
            FROM {canonical_table} source
            WHERE source.{date_column} >= (
                    %s::date::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND source.{date_column} < (
                    (%s::date + 1)::timestamp AT TIME ZONE
                    '{SIEL_BUSINESS_TIMEZONE}'
                  )
              AND LOWER(BTRIM(CAST(source.account_name AS TEXT))) =
                  LOWER(BTRIM(CAST(%s AS TEXT)))
              AND LOWER(BTRIM(CAST(source.page_type AS TEXT))) = 'main'
              AND {get_tv_validation_condition('source')}
            ORDER BY source.id DESC
            LIMIT 1
        )
        SELECT {', '.join('source.' + column for column in select_columns)}
        FROM {canonical_table} source
        CROSS JOIN latest_batch
        WHERE source.{date_column} >= (
                %s::date::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND source.{date_column} < (
                (%s::date + 1)::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND LOWER(BTRIM(CAST(source.account_name AS TEXT))) =
              LOWER(BTRIM(CAST(%s AS TEXT)))
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
          AND LOWER(BTRIM(CAST(source.page_type AS TEXT)))
              IN ('main', 'bsr')
          AND {get_tv_validation_condition('source')}
        ORDER BY UPPER(BTRIM(CAST(source.page_type AS TEXT))),
                 source.item, source.id
    """, (
        str(source_date), str(source_date), retailer_value,
        str(source_date), str(source_date), retailer_value,
    ))
    return [
        dict(zip(select_columns, row))
        for row in cursor.fetchall()
    ]


def _serialize_siel_duplicate_row(row):
    result = {}
    for key, value in row.items():
        if key == 'crawl_datetime' and isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(ZoneInfo(SIEL_BUSINESS_TIMEZONE))
            result[key] = value.strftime('%Y-%m-%d %H:%M:%S')
        else:
            result[key] = (
                str(value) if value is not None and key != 'id' else value
            )
    return result


def build_siel_duplicate_groups(rows):
    """Group SIEL page_type+item duplicates and mapping conflicts."""
    grouped = {}
    for row in rows:
        page_type_key = _duplicate_key(row.get('page_type'))
        item_key = _duplicate_key(row.get('item'))
        if not page_type_key or not item_key:
            continue
        grouped.setdefault((page_type_key, item_key), []).append(row)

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
        is_mapping_conflict = len(sku_values) > 1 or len(name_values) > 1
        duplicate_type = (
            '상품 매핑 충돌' if is_mapping_conflict else '완전 중복'
        )
        page_type = _duplicate_text(first.get('page_type')).upper()
        item = _duplicate_text(first.get('item'))
        groups.append({
            'duplicate_type': duplicate_type,
            'page_type': page_type,
            'item': item,
            'retailer_sku_name': ', '.join(sorted({
                _duplicate_text(row.get('retailer_sku_name'))
                for row in duplicate_rows
                if _duplicate_text(row.get('retailer_sku_name'))
            })),
            'dup_count': len(duplicate_rows),
            'reason': (
                f'{page_type}의 동일 item에 서로 다른 SKU/상품명이 '
                f'{len(duplicate_rows)}건 연결됨'
                if is_mapping_conflict else
                f'{page_type}의 동일 item이 최신 배치에 '
                f'{len(duplicate_rows)}건 수집됨'
            ),
            'records': [
                _serialize_siel_duplicate_row(row)
                for row in duplicate_rows
            ],
        })
    groups.sort(key=lambda group: (
        group['page_type'], group['item'], group['duplicate_type']
    ))
    return groups


def _jiomart_duplicate_findings(rows):
    by_item, by_sku = {}, {}
    for row in rows:
        item = _duplicate_key(row.get('item'))
        if not item:
            continue
        by_item.setdefault(item, []).append(row)
        sku = _duplicate_key(row.get('sku'))
        if sku:
            by_sku.setdefault(sku, []).append(row)

    def group(records, label, reason):
        return {
            'duplicate_type': label,
            'item': ', '.join(sorted({_duplicate_text(row['item']) for row in records})),
            'retailer_sku_name': ', '.join(sorted({_duplicate_text(row.get('retailer_sku_name')) for row in records} - {''})),
            'dup_count': len(records), 'reason': reason,
            'records': [_serialize_siel_duplicate_row(row) for row in records],
        }

    duplicates = [
        group(records, 'Item 중복', f'같은 Item이 최신 배치에 {len(records)}행 있습니다.')
        for records in by_item.values() if len(records) > 1
    ]
    mappings = []
    for records in by_sku.values():
        item_count = len({_duplicate_key(row['item']) for row in records})
        if item_count > 1:
            sku = _duplicate_text(records[0]['sku'])
            mappings.append(group(records, '상품 매핑 확인 필요', f'같은 SKU {sku}에 서로 다른 Item {item_count}개가 연결됐습니다.'))
    return duplicates, mappings


def _get_siel_anomaly_detail(
        cursor, target_date, table, retailer, page, page_size):
    source_key = _siel_duplicate_source_key(table)
    source = SIEL_SOURCE_CONFIG.get(source_key)
    is_jiomart = source and str(retailer or '').strip().casefold() == 'jiomart'
    retailer_value = (
        'Jiomart' if is_jiomart else _resolve_siel_duplicate_retailer(source, retailer)
        if source else None
    )
    if not source or not retailer_value or not resolve_monitoring_date:
        return {
            'date': str(target_date), 'table': table, 'retailer': retailer,
            'select_cols': {'group': [], 'record': []},
            'editable_cols': [], 'actual_table': '', 'readonly': True,
            'results': {
                'duplicates': [], 'total_groups': 0, 'page': page,
                'page_size': page_size, 'total_pages': 0,
            },
        }

    date_mapping = resolve_monitoring_date(
        target_date, 'SIEL', source['source_key']
    )
    source_date = date.fromisoformat(date_mapping['source_date'])
    rows = _fetch_siel_duplicate_rows(
        cursor, source_date, source, retailer_value
    )
    groups, mapping_conflicts = (_jiomart_duplicate_findings(rows) if is_jiomart
                                 else (build_siel_duplicate_groups(rows), []))
    total_groups = len(groups)
    total_review_groups = total_groups + len(mapping_conflicts)
    total_pages = (
        (total_review_groups + page_size - 1) // page_size if total_review_groups else 0
    )
    offset = (page - 1) * page_size
    mapping_offset = max(0, offset - total_groups)
    visible_groups = groups[offset:offset + page_size]
    remaining = page_size - len(visible_groups)
    return {
        'date': date_mapping['inspection_date'],
        'inspection_date': date_mapping['inspection_date'],
        'source_date': date_mapping['source_date'],
        'offset_days': date_mapping['offset_days'],
        'date_column': source['date_column'],
        'business_timezone': SIEL_BUSINESS_TIMEZONE,
        'table': table,
        'retailer': retailer_value,
        'select_cols': {
            'group': [
                'duplicate_type', *([] if is_jiomart else ['page_type']), 'item',
                'retailer_sku_name', 'dup_count', 'reason',
            ],
            'record': [
                'id', 'sku', 'retailer_sku_name', 'final_sku_price',
                source['date_column'], 'product_url',
            ],
        },
        'editable_cols': [],
        'actual_table': source['table_name'],
        'readonly': True,
        **({'sku_editable': False, 'allow_cleanup': False} if is_jiomart else {}),
        'readonly_message': (
            'SIEL 중복 검증은 확인 전용이며 자동 삭제하지 않습니다.'
        ),
        'results': {
            'duplicates': visible_groups,
            'total_groups': total_groups,
            **({
                'mapping_conflicts': mapping_conflicts[mapping_offset:mapping_offset + remaining],
                'total_mapping_groups': len(mapping_conflicts),
                'total_review_groups': total_review_groups,
            } if is_jiomart else {}),
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        },
    }


def _append_siel_anomaly_stats(cursor, target_date, validation, category=None):
    if not resolve_monitoring_date or not SIEL_SOURCE_CONFIG:
        return 0
    from apps.dx.dx_layer1.siel_retail import jiomart

    savepoint = 'layer2_siel_duplicate_stats'
    total_issues = 0
    for source_key, source in SIEL_SOURCE_CONFIG.items():
        if category and category != source['section_code']:
            continue
        retailer_rows = []
        table_records = 0
        table_issues = 0
        cursor.execute(f'SAVEPOINT {savepoint}')
        try:
            date_mapping = resolve_monitoring_date(
                target_date, 'SIEL', source['source_key']
            )
            source_date = date.fromisoformat(date_mapping['source_date'])
            retailers = source.get('retailers', ())
            if source_date >= jiomart.START:
                retailers = (*retailers, jiomart.RETAILER)
            for retailer_value in retailers:
                rows = _fetch_siel_duplicate_rows(
                    cursor, source_date, source, retailer_value
                )
                is_jiomart = retailer_value == jiomart.RETAILER
                groups, mapping_conflicts = (_jiomart_duplicate_findings(rows) if is_jiomart
                                             else (build_siel_duplicate_groups(rows), []))
                duplicate_count = len(groups)
                status = get_status(duplicate_count)
                if is_jiomart and not rows:
                    status = 'PENDING'
                elif not duplicate_count and mapping_conflicts:
                    status = 'WARNING'
                retailer_rows.append({
                    'retailer': retailer_value,
                    'total': len(rows),
                    'duplicate_groups': duplicate_count,
                    'duplicate_keys': ['item'] if is_jiomart else ['page_type + item'],
                    'status': status,
                    **({'mapping_groups': len(mapping_conflicts)} if is_jiomart else {}),
                    **({'validation_label': '검증할 데이터 없음'} if status == 'PENDING' else {}),
                })
                table_records += len(rows)
                table_issues += duplicate_count
            validation['tables'].append({
                'table': SIEL_DUPLICATE_SECTION_BY_SOURCE[source_key],
                'table_name': f"SIEL {source['category']}",
                'total_records': table_records,
                'total_issues': table_issues,
                'duplicate_groups': table_issues,
                'duplicate_keys': ['page_type + item'],
                'status': get_status(table_issues),
                'retailers': retailer_rows,
                'inspection_date': date_mapping['inspection_date'],
                'source_date': date_mapping['source_date'],
                'offset_days': date_mapping['offset_days'],
            })
            total_issues += table_issues
        except Exception as exc:
            cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
            print(f'[WARN] layer2_siel_duplicate_stats: {exc}')
            validation['load_error'] = True
            validation.setdefault('failed_sources', []).append('SIEL')
            validation.setdefault('source_errors', {})['SIEL'] = normalize_stats_error(exc)
            failed_code = SIEL_DUPLICATE_SECTION_BY_SOURCE[source_key]
            failed_table = next((table for table in validation['tables'] if table['table'] == failed_code), None)
            if failed_table is None:
                failed_table = {'table': failed_code, 'table_name': f'SIEL {source_key.upper()}',
                                'total_records': 0, 'total_issues': 0,
                                'duplicate_groups': 0, 'retailers': []}
                validation['tables'].append(failed_table)
            failed_table['status'] = 'ERROR'
            failed_table['error'] = normalize_stats_error(exc)
            if retailer_rows or failed_table.get('total_records'):
                failed_table['partial'] = True
            failed_table.setdefault('retailers', []).extend(retailer_rows)
            failed_table['total_records'] += table_records
            failed_table['total_issues'] += table_issues
            failed_table['duplicate_groups'] = failed_table.get('duplicate_groups', 0) + table_issues
            total_issues += table_issues
        finally:
            cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
    return total_issues


def _tse_duplicate_product_line(table):
    value = str(table or '').strip().lower()
    for product_line, source in TSE_SOURCE_CONFIG.items():
        if value in (product_line, source['section_code'].lower()):
            return product_line
    return None


def _resolve_tse_duplicate_retailer(product_line, retailer):
    if not get_tse_retailer_columns:
        return None
    configs = get_tse_retailer_columns(product_line)
    retailer_key = str(retailer or '').strip().casefold()
    if not retailer_key:
        unassigned_configs = [
            (display_name, config)
            for display_name, config in configs.items()
            if tse_retailer_include_unassigned(
                config.get('retailer') or display_name
            )
        ]
        if len(unassigned_configs) == 1:
            return unassigned_configs[0]
    for display_name, config in configs.items():
        if retailer_key in {
            str(display_name).strip().casefold(),
            str(config.get('retailer') or '').strip().casefold(),
        }:
            return display_name, config
    return None


def _fetch_tse_duplicate_rows(
        cursor, target_date, source, retailer_value,
        include_unassigned=False):
    canonical_table = source['table_name']
    account_scope = 'LOWER(source.account_name) = LOWER(%s)'
    if include_unassigned:
        account_scope = f"""(
            {account_scope}
            OR source.account_name IS NULL
            OR TRIM(CAST(source.account_name AS TEXT)) = ''
        )"""
    country_scope = """(
        source.country = %s
        OR source.country IS NULL
        OR TRIM(CAST(source.country AS TEXT)) = ''
    )"""
    select_columns = [
        'id', 'batch_id', 'country', 'account_name', 'item', 'sku',
        'retailer_sku_name', 'final_sku_price', 'crawl_datetime',
        'product_url',
    ]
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
        SELECT {', '.join('source.' + column for column in select_columns)}
        FROM {canonical_table} source
        WHERE LEFT(TRIM(source.crawl_datetime), 10) = %s
          AND {account_scope}
          AND {country_scope}
          AND source.batch_id IS NOT DISTINCT FROM
              (SELECT batch_id FROM latest_batch)
          AND EXISTS (SELECT 1 FROM latest_batch)
        ORDER BY source.item, source.retailer_sku_name, source.id
    """, (
        str(target_date), retailer_value, TSE_COUNTRY,
        str(target_date), retailer_value, TSE_COUNTRY,
    ))
    return [
        dict(zip(select_columns, row))
        for row in cursor.fetchall()
    ]


def _duplicate_text(value):
    return str(value or '').strip()


def _duplicate_key(value):
    text = _duplicate_text(value)
    return text.casefold() if text else None


def _serialize_tse_duplicate_row(row):
    return {
        key: (str(value) if value is not None and key != 'id' else value)
        for key, value in row.items()
    }


def build_tse_duplicate_groups(rows):
    """Build exact duplicates and item-to-retailer-SKU mapping conflicts."""
    exact = {}
    by_item = {}
    for row in rows:
        item_key = _duplicate_key(row.get('item'))
        retailer_sku_key = _duplicate_key(row.get('retailer_sku_name'))
        if item_key:
            by_item.setdefault(item_key, []).append(row)
        if item_key and retailer_sku_key:
            exact.setdefault((item_key, retailer_sku_key), []).append(row)

    groups = []
    for duplicate_rows in exact.values():
        if len(duplicate_rows) <= 1:
            continue
        first = duplicate_rows[0]
        groups.append({
            'duplicate_type': '완전 중복',
            'item': _duplicate_text(first.get('item')),
            'retailer_sku_name': _duplicate_text(
                first.get('retailer_sku_name')
            ),
            'dup_count': len(duplicate_rows),
            'reason': '동일 item + retailer_sku_name이 최신 배치에 2건 이상 있습니다.',
            'records': [
                _serialize_tse_duplicate_row(row) for row in duplicate_rows
            ],
        })

    for duplicate_rows in by_item.values():
        retailer_skus = {
            _duplicate_key(row.get('retailer_sku_name'))
            for row in duplicate_rows
            if _duplicate_key(row.get('retailer_sku_name'))
        }
        if len(retailer_skus) <= 1:
            continue
        first = duplicate_rows[0]
        display_values = sorted({
            _duplicate_text(row.get('retailer_sku_name'))
            for row in duplicate_rows
            if _duplicate_text(row.get('retailer_sku_name'))
        })
        groups.append({
            'duplicate_type': 'Item 매핑 충돌',
            'item': _duplicate_text(first.get('item')),
            'retailer_sku_name': ', '.join(display_values),
            'dup_count': len(duplicate_rows),
            'reason': '동일 item에 서로 다른 retailer_sku_name이 연결되어 있습니다.',
            'records': [
                _serialize_tse_duplicate_row(row) for row in duplicate_rows
            ],
        })

    groups.sort(key=lambda group: (
        group['duplicate_type'], group['item'], group['retailer_sku_name']
    ))
    return groups


def _get_tse_anomaly_detail(
        cursor, target_date, table, retailer, page, page_size):
    product_line = _tse_duplicate_product_line(table)
    source = TSE_SOURCE_CONFIG.get(product_line)
    resolved = (
        _resolve_tse_duplicate_retailer(product_line, retailer)
        if source else None
    )
    if not source or not resolved:
        return {
            'date': str(target_date), 'table': table, 'retailer': retailer,
            'select_cols': {'group': [], 'record': []},
            'editable_cols': [], 'actual_table': '', 'readonly': True,
            'results': {
                'duplicates': [], 'total_groups': 0, 'page': page,
                'page_size': page_size, 'total_pages': 0,
            },
        }

    display_name, retailer_config = resolved
    rows = _fetch_tse_duplicate_rows(
        cursor, target_date, source, retailer_config['retailer'],
        tse_retailer_include_unassigned(retailer_config['retailer']),
    )
    groups = build_tse_duplicate_groups(rows)
    total_groups = len(groups)
    total_pages = (
        (total_groups + page_size - 1) // page_size if total_groups else 0
    )
    offset = (page - 1) * page_size
    return {
        'date': str(target_date),
        'table': table,
        'retailer': display_name,
        'select_cols': {
            'group': [
                'duplicate_type', 'item', 'retailer_sku_name',
                'dup_count', 'reason',
            ],
            'record': [
                'id', 'sku', 'retailer_sku_name', 'final_sku_price',
                'crawl_datetime', 'product_url',
            ],
        },
        'editable_cols': [],
        'actual_table': source['table_name'],
        'readonly': True,
        'results': {
            'duplicates': groups[offset:offset + page_size],
            'total_groups': total_groups,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
        },
    }


def _append_tse_anomaly_stats(cursor, target_date, validation, category=None):
    if not TSE_SOURCE_CONFIG or not get_tse_retailer_columns:
        return 0
    savepoint = 'layer2_tse_duplicate_stats'
    total_issues = 0
    for product_line, source in TSE_SOURCE_CONFIG.items():
        if category and category != source['section_code']:
            continue
        retailer_rows = []
        table_records = 0
        table_issues = 0
        cursor.execute(f'SAVEPOINT {savepoint}')
        try:
            configs = get_tse_retailer_columns(product_line)
            for display_name, retailer_config in configs.items():
                rows = _fetch_tse_duplicate_rows(
                    cursor, target_date, source,
                    retailer_config['retailer'],
                    tse_retailer_include_unassigned(
                        retailer_config['retailer']
                    ),
                )
                duplicate_count = len(build_tse_duplicate_groups(rows))
                retailer_rows.append({
                    'retailer': display_name,
                    'total': len(rows),
                    'duplicate_groups': duplicate_count,
                    'duplicate_keys': [
                        'item + retailer_sku_name',
                        'item → retailer_sku_name',
                    ],
                    'status': get_status(duplicate_count),
                })
                table_records += len(rows)
                table_issues += duplicate_count
            if retailer_rows:
                validation['tables'].append({
                    'table': source['section_code'],
                    'table_name': source['display_name'],
                    'total_records': table_records,
                    'total_issues': table_issues,
                    'duplicate_groups': table_issues,
                    'status': get_status(table_issues),
                    'retailers': retailer_rows,
                })
                total_issues += table_issues
        except Exception as exc:
            cursor.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
            print(f'[WARN] layer2_tse_duplicate_stats: {exc}')
            validation['load_error'] = True
            validation.setdefault('failed_sources', []).append('TSE')
            validation.setdefault('source_errors', {})['TSE'] = normalize_stats_error(exc)
            failed_code = source['section_code']
            failed_table = next((table for table in validation['tables'] if table['table'] == failed_code), None)
            if failed_table is None:
                failed_table = {'table': failed_code, 'table_name': source['display_name'],
                                'total_records': 0, 'total_issues': 0,
                                'duplicate_groups': 0, 'retailers': []}
                validation['tables'].append(failed_table)
            failed_table['status'] = 'ERROR'
            failed_table['error'] = normalize_stats_error(exc)
            if retailer_rows or failed_table.get('total_records'):
                failed_table['partial'] = True
            failed_table.setdefault('retailers', []).extend(retailer_rows)
            failed_table['total_records'] += table_records
            failed_table['total_issues'] += table_issues
            failed_table['duplicate_groups'] = failed_table.get('duplicate_groups', 0) + table_issues
            total_issues += table_issues
        finally:
            cursor.execute(f'RELEASE SAVEPOINT {savepoint}')
    return total_issues


def _build_dup_delete_query(table, retailer=''):
    """
    중복 그룹에서 최신 1건만 남기고 삭제할 대상의 id + row_to_json 을 조회하는 쿼리를 생성.
    반환: (sql, params)  — sql에는 %s 플레이스홀더, params는 (target_date,) 기준으로 외부에서 결합
    """
    cfg = _DUP_TABLE_CONFIG.get(table)
    if not cfg:
        return None, None

    actual = cfg['actual']
    date_col = cfg['date_col']
    dup_keys = cfg['dup_keys']
    use_period = cfg['use_period']
    retailer_col = cfg['retailer_col']

    # 오전/오후 구분이 필요한 경우
    period_expr = ''
    partition_extra = ''
    if use_period:
        period_expr = f"CASE WHEN EXTRACT(HOUR FROM {date_col}::timestamp) < 12 THEN 'AM' ELSE 'PM' END"
        partition_extra = f', {period_expr}'

    # 리테일러 필터
    retailer_where = ''
    if retailer_col and retailer:
        retailer_where = f"AND {retailer_col} = %s"
    validation_where = ''
    if actual == 'tv_retail_com':
        validation_where = f"AND {get_tv_validation_condition('t')}"

    sql = f"""
        SELECT sub.id, sub.record_data FROM (
            SELECT t.id, row_to_json(t.*) as record_data,
                   ROW_NUMBER() OVER (
                       PARTITION BY {dup_keys}{partition_extra}
                       ORDER BY {date_col} DESC
                   ) as rn
            FROM {actual} t
            WHERE DATE({date_col}::timestamp) = %s
              {validation_where}
              {retailer_where}
        ) sub
        WHERE sub.rn > 1
    """
    return sql, retailer_where


def get_anomaly_detail(cursor, target_date, table, retailer, days, page, page_size):
    """Attach a copy-only SELECT for the exact records returned on this page."""
    result = _get_anomaly_detail(cursor, target_date, table, retailer, days, page, page_size)
    result.update(_duplicate_lookup_query(result, table))
    select_cols = result.get('select_cols', {})
    if (not result.get('preview_mode') and result.get('sku_editable', True)
            and isinstance(select_cols, dict) and 'sku' in select_cols.get('record', [])
            and result.get('actual_table')):
        result.update({
            'allow_cleanup': result.get('allow_cleanup', not result.get('readonly', False)),
            'editable_cols': ['sku'], 'readonly': False, 'readonly_message': '',
            'editable_date': result.get('source_date', str(target_date)),
            'date_column': result.get('date_column') or (
                'crawl_strdatetime' if 'crawl_strdatetime' in select_cols['record']
                else 'crawl_datetime'),
            'edit_message': 'SKU 셀을 더블클릭해 수정한 뒤 저장하세요. 저장 후 기존 기준으로 중복 여부를 다시 검사합니다.',
        })
    return result


def _duplicate_lookup_query(result, table):
    # Table names come from the source registries, IDs from the scoped detail
    # result. No new date interpretation, latest-batch selection, or DB read.
    actual = result.get('actual_table') or _DUP_TABLE_CONFIG.get(table, {}).get('actual', '')
    empty = {'query': '', 'query_record_count': 0}
    identifier = r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?'
    if not isinstance(actual, str) or not re.fullmatch(identifier, actual):
        return empty
    ids = set()
    results = result.get('results', {})
    for group in [*results.get('duplicates', []), *results.get('mapping_conflicts', [])]:
        for record in group.get('records', []):
            raw_id = record.get('id')
            if isinstance(raw_id, bool) or not re.fullmatch(r'[0-9]+', str(raw_id)):
                return empty
            ids.add(int(raw_id))
    if not ids:
        return empty
    actual = actual if '.' in actual else 'public.' + actual
    id_list = ', '.join(str(value) for value in sorted(ids))
    return {
        'query': f"SELECT *\nFROM {actual}\nWHERE id IN ({id_list})\nORDER BY id;",
        'query_record_count': len(ids),
    }


def _get_anomaly_detail(cursor, target_date, table, retailer, days, page, page_size):
    """중복 검증 상세 조회 — plain dict 반환"""
    if seuk_duplicate_validation.product_line_for(table):
        return seuk_duplicate_validation.duplicate_detail(
            cursor, target_date, table, retailer, page, page_size,
        )
    if seib_duplicate_validation.product_line_for(table):
        return seib_duplicate_validation.duplicate_detail(
            cursor, target_date, table, retailer, page, page_size,
        )
    if seda_duplicate_validation.product_line_for(table):
        return seda_duplicate_validation.duplicate_detail(
            cursor, target_date, table, retailer, page, page_size,
        )
    if seg_validation.product_line_for(table):
        return seg_validation.duplicate_detail(
            cursor, target_date, table, retailer, page, page_size
        )
    if sem_validation.product_line_for(table):
        return sem_validation.duplicate_detail(
            cursor, target_date, table, page, page_size, retailer=retailer
        )
    if _sea_duplicate_product_key(table) or (table == 'tv_retail' and is_costco(retailer)):
        return _get_sea_anomaly_detail(
            cursor, target_date, table, retailer, page, page_size
        )
    if _siel_duplicate_source_key(table):
        return _get_siel_anomaly_detail(
            cursor, target_date, table, retailer, page, page_size
        )
    if _tse_duplicate_product_line(table):
        return _get_tse_anomaly_detail(
            cursor, target_date, table, retailer, page, page_size
        )

    offset = (page - 1) * page_size
    if table == 'hhp_retail':
        return {
            'date': str(target_date),
            'table': table,
            'retailer': retailer,
            'select_cols': {'group': [], 'record': []},
            'editable_cols': [],
            'actual_table': '',
            'results': {
                'duplicates': [],
                'total_groups': 0,
                'page': page,
                'page_size': page_size,
                'total_pages': 0
            }
        }

    duplicates = []
    total_groups = 0
    select_cols = {'group': [], 'record': []}

    if table == 'tv_retail':
        select_cols = {'group': ['item', 'retailer', 'period', 'dup_count', 'reason'], 'record': ['id', 'product_url', 'crawl_datetime', 'page_type', 'main_rank', 'bsr_rank']}
        # 전체 그룹 수
        cursor.execute(f"""
            SELECT COUNT(*) FROM (
                SELECT item, account_name,
                       CASE WHEN EXTRACT(HOUR FROM crawl_datetime::timestamp) < 12 THEN '오전' ELSE '오후' END as period
                FROM tv_retail_com
                WHERE DATE(crawl_datetime::timestamp) = %s
                  AND {get_tv_validation_condition()}
                  AND (%s = '' OR account_name = %s)
                GROUP BY item, account_name, period
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date, retailer, retailer))
        total_groups = cursor.fetchone()[0]

        # 중복 그룹 찾기: item + 시간대 (오전/오후 각각 1건만 있어야 정상)
        # page_type은 무시 - main과 bsr에서 같은 item이 수집되는 건 정상
        cursor.execute(f"""
            WITH duplicate_groups AS (
                SELECT item, account_name,
                       CASE WHEN EXTRACT(HOUR FROM crawl_datetime::timestamp) < 12 THEN '오전' ELSE '오후' END as period,
                       COUNT(*) as dup_count
                FROM tv_retail_com
                WHERE DATE(crawl_datetime::timestamp) = %s
                  AND {get_tv_validation_condition()}
                  AND (%s = '' OR account_name = %s)
                GROUP BY item, account_name, period
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, item, period
                LIMIT %s OFFSET %s
            )
            SELECT d.item, d.account_name, d.period, d.dup_count,
                   t.id, t.product_url, t.crawl_datetime, t.page_type, t.main_rank, t.bsr_rank
            FROM duplicate_groups d
            JOIN tv_retail_com t ON t.item IS NOT DISTINCT FROM d.item
                AND t.account_name = d.account_name
                AND DATE(t.crawl_datetime::timestamp) = %s
                AND {get_tv_validation_condition('t')}
                AND CASE WHEN EXTRACT(HOUR FROM t.crawl_datetime::timestamp) < 12 THEN '오전' ELSE '오후' END = d.period
            ORDER BY d.dup_count DESC, d.item, d.period, t.crawl_datetime
        """, (target_date, retailer, retailer, page_size, offset, target_date))

        rows = cursor.fetchall()

        # 중복 그룹별로 묶기
        dup_groups = {}
        for row in rows:
            key = (row[0], row[1], row[2])  # item, account_name, period
            if key not in dup_groups:
                dup_groups[key] = {
                    'item': row[0],
                    'retailer': row[1],
                    'period': row[2],
                    'dup_count': row[3],
                    'reason': f'동일 item이 {row[2]}에 {row[3]}건 수집됨',
                    'records': []
                }
            dup_groups[key]['records'].append({
                'id': row[4],
                'product_url': row[5],
                'crawl_datetime': str(row[6]) if row[6] else None,
                'page_type': row[7],
                'main_rank': row[8],
                'bsr_rank': row[9]
            })

        duplicates = list(dup_groups.values())

    elif table == 'hhp_retail':
        select_cols = {'group': ['item', 'retailer', 'period', 'dup_count', 'reason'], 'record': ['id', 'product_url', 'crawl_datetime', 'page_type', 'rank']}
        cursor.execute("""
            SELECT COUNT(*) FROM (
                SELECT item, account_name,
                       CASE WHEN EXTRACT(HOUR FROM crawl_strdatetime::timestamp) < 12 THEN '오전' ELSE '오후' END as period
                FROM hhp_retail_com
                WHERE DATE(crawl_strdatetime::timestamp) = %s
                  AND (%s = '' OR account_name = %s)
                GROUP BY item, account_name, period
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date, retailer, retailer))
        total_groups = cursor.fetchone()[0]

        # 중복 그룹 찾기: item + 시간대 (오전/오후 각각 1건만 있어야 정상)
        # trend_rank는 Bestbuy만 있음
        cursor.execute("""
            WITH duplicate_groups AS (
                SELECT item, account_name,
                       CASE WHEN EXTRACT(HOUR FROM crawl_strdatetime::timestamp) < 12 THEN '오전' ELSE '오후' END as period,
                       COUNT(*) as dup_count
                FROM hhp_retail_com
                WHERE DATE(crawl_strdatetime::timestamp) = %s
                  AND (%s = '' OR account_name = %s)
                GROUP BY item, account_name, period
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, item, period
                LIMIT %s OFFSET %s
            )
            SELECT d.item, d.account_name, d.period, d.dup_count,
                   h.id, h.product_url, h.crawl_strdatetime, h.page_type, h.main_rank, h.bsr_rank, h.trend_rank
            FROM duplicate_groups d
            JOIN hhp_retail_com h ON h.item IS NOT DISTINCT FROM d.item
                AND h.account_name = d.account_name
                AND DATE(h.crawl_strdatetime::timestamp) = %s
                AND CASE WHEN EXTRACT(HOUR FROM h.crawl_strdatetime::timestamp) < 12 THEN '오전' ELSE '오후' END = d.period
            ORDER BY d.dup_count DESC, d.item, d.period, h.crawl_strdatetime
        """, (target_date, retailer, retailer, page_size, offset, target_date))

        rows = cursor.fetchall()

        dup_groups = {}
        for row in rows:
            key = (row[0], row[1], row[2])  # item, account_name, period
            if key not in dup_groups:
                dup_groups[key] = {
                    'item': row[0],
                    'retailer': row[1],
                    'period': row[2],
                    'dup_count': row[3],
                    'reason': f'동일 item이 {row[2]}에 {row[3]}건 수집됨',
                    'records': []
                }
            page_type = row[7]
            # page_type에 따라 해당 rank 선택
            if page_type == 'trend':
                rank = row[10]  # trend_rank (Bestbuy만)
            elif page_type == 'main':
                rank = row[8]   # main_rank
            elif page_type == 'bsr':
                rank = row[9]   # bsr_rank
            else:
                rank = row[8] or row[9]  # fallback
            dup_groups[key]['records'].append({
                'id': row[4],
                'product_url': row[5],
                'crawl_datetime': str(row[6]) if row[6] else None,
                'page_type': page_type,
                'rank': rank
            })

        duplicates = list(dup_groups.values())

    elif table == 'youtube_videos':
        select_cols = {
            'group': [
                'video_id', 'keyword', 'dup_count', 'reason'
            ],
            'record': ['id', 'title', 'created_at']
        }
        cursor.execute("""
            SELECT COUNT(*) FROM (
                SELECT
                    v.collection_country,
                    v.collection_batch_id,
                    v.video_id,
                    v.keyword
                FROM youtube_videos v
                WHERE v.category = 'HHP'
                  AND EXISTS (
                      SELECT 1
                      FROM youtube_country_collection_runs r
                      WHERE r.collection_date = %s
                        AND r.collection_country = v.collection_country
                        AND r.batch_id = v.collection_batch_id
                  )
                GROUP BY
                    v.collection_country,
                    v.collection_batch_id,
                    v.video_id,
                    v.keyword
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date,))
        total_groups = cursor.fetchone()[0]

        # 동일 국가·배치 안에서 같은 video_id+keyword가 반복된 경우만 중복이다.
        cursor.execute("""
            WITH duplicate_groups AS (
                SELECT
                    v.collection_country,
                    v.collection_batch_id,
                    v.video_id,
                    v.keyword,
                    COUNT(*) AS dup_count
                FROM youtube_videos v
                WHERE v.category = 'HHP'
                  AND EXISTS (
                      SELECT 1
                      FROM youtube_country_collection_runs r
                      WHERE r.collection_date = %s
                        AND r.collection_country = v.collection_country
                        AND r.batch_id = v.collection_batch_id
                  )
                GROUP BY
                    v.collection_country,
                    v.collection_batch_id,
                    v.video_id,
                    v.keyword
                HAVING COUNT(*) > 1
                ORDER BY
                    COUNT(*) DESC,
                    v.collection_country,
                    v.collection_batch_id,
                    v.video_id,
                    v.keyword
                LIMIT %s OFFSET %s
            )
            SELECT
                d.collection_country,
                d.collection_batch_id,
                d.video_id,
                d.keyword,
                d.dup_count,
                y.id,
                y.title,
                y.created_at
            FROM duplicate_groups d
            JOIN youtube_videos y
              ON y.collection_country = d.collection_country
             AND y.collection_batch_id = d.collection_batch_id
             AND y.video_id = d.video_id
             AND y.keyword = d.keyword
             AND y.category = 'HHP'
            ORDER BY
                d.dup_count DESC,
                d.collection_country,
                d.collection_batch_id,
                d.video_id,
                d.keyword,
                y.created_at
        """, (target_date, page_size, offset))

        rows = cursor.fetchall()

        dup_groups = {}
        for row in rows:
            key = (row[0], row[1], row[2], row[3])
            if key not in dup_groups:
                dup_groups[key] = {
                    'collection_country': row[0],
                    'collection_batch_id': str(row[1]) if row[1] else None,
                    'video_id': row[2],
                    'keyword': row[3],
                    'dup_count': row[4],
                    'reason': (
                        f'동일 국가·배치의 video_id+keyword가 '
                        f'{row[4]}건 수집됨'
                    ),
                    'records': []
                }
            # 제목 50자 제한
            title = row[6][:50] + '...' if row[6] and len(row[6]) > 50 else row[6]
            dup_groups[key]['records'].append({
                'id': row[5],
                'title': title,
                'created_at': str(row[7]) if row[7] else None
            })

        duplicates = list(dup_groups.values())

    elif table == 'market_trend':
        select_cols = {'group': ['keyword', 'dup_count', 'reason'], 'record': ['id', 'total_article_number', 'created_at']}
        cursor.execute("""
            SELECT COUNT(*) FROM (
                SELECT keyword
                FROM market_trend
                WHERE DATE(crawl_at_local_time) = %s
                GROUP BY keyword
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date,))
        total_groups = cursor.fetchone()[0]

        # Market Trend 중복: 같은 날짜에 keyword 중복
        cursor.execute("""
            WITH duplicate_groups AS (
                SELECT keyword, COUNT(*) as dup_count
                FROM market_trend
                WHERE DATE(crawl_at_local_time) = %s
                GROUP BY keyword
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, keyword
                LIMIT %s OFFSET %s
            )
            SELECT d.keyword, d.dup_count,
                   m.id, m.total_article_number, m.crawl_at_local_time
            FROM duplicate_groups d
            JOIN market_trend m ON m.keyword = d.keyword
                AND DATE(m.crawl_at_local_time) = %s
            ORDER BY d.dup_count DESC, d.keyword, m.crawl_at_local_time
        """, (target_date, page_size, offset, target_date))

        rows = cursor.fetchall()

        dup_groups = {}
        for row in rows:
            key = row[0]  # keyword
            if key not in dup_groups:
                dup_groups[key] = {
                    'keyword': row[0],
                    'dup_count': row[1],
                    'reason': f'동일 keyword가 {row[1]}건 수집됨',
                    'records': []
                }
            dup_groups[key]['records'].append({
                'id': row[2],
                'total_article_number': row[3],
                'created_at': str(row[4]) if row[4] else None
            })

        duplicates = list(dup_groups.values())

    elif table == 'market_product':
        select_cols = {'group': ['batch_id', 'samsung_series_name', 'comp_brand', 'comp_series_name', 'dup_count', 'reason'], 'record': ['id', 'created_at']}
        cursor.execute("""
            SELECT COUNT(*) FROM (
                SELECT batch_id, samsung_series_name, comp_brand, comp_series_name
                FROM market_comp_product
                WHERE DATE(created_at) = %s
                GROUP BY batch_id, samsung_series_name, comp_brand, comp_series_name
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date,))
        total_groups = cursor.fetchone()[0]

        # Market Product 중복: batch_id + samsung_series_name + comp_brand + comp_series_name
        cursor.execute("""
            WITH duplicate_groups AS (
                SELECT batch_id, samsung_series_name, comp_brand, comp_series_name, COUNT(*) as dup_count
                FROM market_comp_product
                WHERE DATE(created_at) = %s
                GROUP BY batch_id, samsung_series_name, comp_brand, comp_series_name
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, batch_id, samsung_series_name
                LIMIT %s OFFSET %s
            )
            SELECT d.batch_id, d.samsung_series_name, d.comp_brand, d.comp_series_name, d.dup_count,
                   m.id, m.created_at
            FROM duplicate_groups d
            JOIN market_comp_product m ON m.batch_id = d.batch_id
                AND m.samsung_series_name = d.samsung_series_name
                AND m.comp_brand = d.comp_brand
                AND m.comp_series_name = d.comp_series_name
                AND DATE(m.created_at) = %s
            ORDER BY d.dup_count DESC, d.batch_id, d.samsung_series_name, m.created_at
        """, (target_date, page_size, offset, target_date))

        rows = cursor.fetchall()

        dup_groups = {}
        for row in rows:
            key = (row[0], row[1], row[2], row[3])  # batch_id, samsung_series_name, comp_brand, comp_series_name
            if key not in dup_groups:
                dup_groups[key] = {
                    'batch_id': row[0],
                    'samsung_series_name': row[1],
                    'comp_brand': row[2],
                    'comp_series_name': row[3],
                    'dup_count': row[4],
                    'reason': f'동일 조합이 {row[4]}건 수집됨',
                    'records': []
                }
            dup_groups[key]['records'].append({
                'id': row[5],
                'created_at': str(row[6]) if row[6] else None
            })

        duplicates = list(dup_groups.values())

    elif table == 'market_event':
        select_cols = {'group': ['batch_id', 'comp_brand', 'comp_sku_name', 'dup_count', 'reason'], 'record': ['id', 'created_at']}
        cursor.execute("""
            SELECT COUNT(*) FROM (
                SELECT batch_id, comp_brand, comp_sku_name
                FROM market_comp_event
                WHERE DATE(created_at) = %s
                GROUP BY batch_id, comp_brand, comp_sku_name
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date,))
        total_groups = cursor.fetchone()[0]

        # Market Event 중복: batch_id + comp_brand + comp_sku_name
        cursor.execute("""
            WITH duplicate_groups AS (
                SELECT batch_id, comp_brand, comp_sku_name, COUNT(*) as dup_count
                FROM market_comp_event
                WHERE DATE(created_at) = %s
                GROUP BY batch_id, comp_brand, comp_sku_name
                HAVING COUNT(*) > 1
                ORDER BY COUNT(*) DESC, batch_id, comp_brand
                LIMIT %s OFFSET %s
            )
            SELECT d.batch_id, d.comp_brand, d.comp_sku_name, d.dup_count,
                   m.id, m.created_at
            FROM duplicate_groups d
            JOIN market_comp_event m ON m.batch_id = d.batch_id
                AND m.comp_brand = d.comp_brand
                AND m.comp_sku_name = d.comp_sku_name
                AND DATE(m.created_at) = %s
            ORDER BY d.dup_count DESC, d.batch_id, d.comp_brand, m.created_at
        """, (target_date, page_size, offset, target_date))

        rows = cursor.fetchall()

        dup_groups = {}
        for row in rows:
            key = (row[0], row[1], row[2])  # batch_id, comp_brand, comp_sku_name
            if key not in dup_groups:
                dup_groups[key] = {
                    'batch_id': row[0],
                    'comp_brand': row[1],
                    'comp_sku_name': row[2],
                    'dup_count': row[3],
                    'reason': f'동일 조합이 {row[3]}건 수집됨',
                    'records': []
                }
            dup_groups[key]['records'].append({
                'id': row[4],
                'created_at': str(row[5]) if row[5] else None
            })

        duplicates = list(dup_groups.values())

    # 수정 가능 컬럼
    editable_cols = []
    actual_table = ''
    if table in ('tv_retail', 'hhp_retail') and retailer:
        product_line = 'tv' if table == 'tv_retail' else 'hhp'
        actual_table = 'tv_retail_com' if table == 'tv_retail' else 'hhp_retail_com'
        editable_cols = get_editable_columns(product_line, retailer)

    total_pages = (total_groups + page_size - 1) // page_size if total_groups > 0 else 0

    return {
        'date': str(target_date),
        'table': table,
        'retailer': retailer,
        'select_cols': select_cols,
        'editable_cols': editable_cols,
        'actual_table': actual_table,
        'results': {
            'duplicates': duplicates,
            'total_groups': total_groups,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages
        }
    }


def cleanup_duplicates(cursor, conn, table, ids, target_date, username):
    """
    중복 데이터 정리 — 백업 후 삭제.
    cursor/conn 을 받아 plain dict 를 반환한다.
    conn.commit() 는 이 함수 내에서 호출하지 않는다 (api 에서 처리).
    """
    import json as json_mod
    from datetime import datetime

    if table == 'sea_ldy_dryer_retail':
        return {'success': False, 'error': '건조기 중복 검증은 조회만 지원합니다.', 'status': 403}
    cfg = _DUP_TABLE_CONFIG[table]
    actual_table = cfg['actual']
    dup_keys = cfg['dup_keys'] or 'keyword_id'
    use_period = cfg.get('use_period', False)
    date_col = cfg.get('date_col', '')
    backup_table = 'monitoring_duplicate_deletes'
    sea_product_key = cfg.get('sea_product_key')
    sea_source = SEA_RETAIL_SOURCES.get(sea_product_key)
    if cfg.get('costco_only'):
        sea_source = costco_layer2.tv_source(SEA_RETAIL_SOURCES)

    now = datetime.now()

    # 1. 삭제 대상 전체 행 조회 (백업용)
    id_placeholders = ', '.join(['%s'] * len(ids))
    validation_where = ''
    if actual_table == 'tv_retail_com':
        validation_where = f" AND {get_tv_validation_condition('t')}"
    if sea_source:
        if not resolve_monitoring_date or not target_date:
            return {
                'success': False,
                'error': 'SEA 중복 삭제에는 검수일이 필요합니다.',
                'status': 400,
            }
        try:
            date_mapping = resolve_monitoring_date(
                target_date, 'SEA', sea_source['source_key']
            )
        except (TypeError, ValueError) as exc:
            return {
                'success': False,
                'error': f'검수일이 올바르지 않습니다: {exc}',
                'status': 400,
            }
        source_date = date_mapping['source_date']
        date_column = sea_source['date_column']
        retailers = tuple(sea_source.get('retailers', ()))
        retailer_placeholders = ', '.join(['%s'] * len(retailers))
        cursor.execute(f"""
            WITH latest_batches AS (
                SELECT DISTINCT ON (LOWER(TRIM(anchor.account_name)))
                       LOWER(TRIM(anchor.account_name)) AS retailer_key,
                       anchor.batch_id,
                       anchor.id
                FROM {actual_table} anchor
                WHERE {source_date_sql(date_column, 'anchor', product=sea_source['product_key'])} = %s
                  AND LOWER(TRIM(anchor.account_name)) IN (
                      {retailer_placeholders}
                  )
                  AND {page_scope_sql('anchor', anchor=True, product=sea_source['product_key'])}
                ORDER BY retailer_key, anchor.id DESC
            )
            SELECT DISTINCT ON (t.id)
                   t.id, row_to_json(t.*) AS record_data
            FROM {actual_table} t
            JOIN latest_batches latest
              ON t.batch_id IS NOT DISTINCT FROM latest.batch_id
             AND (
                 LOWER(TRIM(t.account_name)) = latest.retailer_key
                 OR t.account_name IS NULL
                 OR TRIM(CAST(t.account_name AS TEXT)) = ''
             )
            WHERE t.id IN ({id_placeholders})
              AND {source_date_sql(date_column, 't', account_column='latest.retailer_key', product=sea_source['product_key'])} = %s
              AND (latest.retailer_key IN ('homedepot', 'costco') OR {page_scope_sql('t', product=sea_source['product_key'])})
              AND (UPPER(TRIM(COALESCE(t.country, ''))) IN ('SEA', ''))
            ORDER BY t.id
        """, (
            source_date,
            *[retailer.lower() for retailer in retailers],
            *ids,
            source_date,
        ))
    else:
        cursor.execute(
            f"SELECT id, row_to_json(t.*) as record_data "
            f"FROM {actual_table} t "
            f"WHERE id IN ({id_placeholders}){validation_where}",
            ids
        )
    rows = cursor.fetchall()

    if not rows:
        return {'success': True, 'deleted_count': 0, 'message': '해당 레코드가 존재하지 않습니다.'}

    # 2. SEA 원본 백업 + 삭제 감사 백업 + corrections 이력 저장
    if sea_source:
        fetched_ids = [row[0] for row in rows]
        fetched_placeholders = ', '.join(['%s'] * len(fetched_ids))
        cursor.execute(f"""
            INSERT INTO {sea_source['backup_table']}
            SELECT source.*
            FROM {actual_table} source
            WHERE source.id IN ({fetched_placeholders})
            ON CONFLICT DO NOTHING
        """, fetched_ids)

    for row in rows:
        record_id = row[0]
        record_data = row[1]

        if isinstance(record_data, str):
            record_json = record_data
            record_dict = json_mod.loads(record_data)
        else:
            record_json = json_mod.dumps(record_data, default=str)
            record_dict = record_data

        # 백업 (dup_group_key: 중복 판별 기준 컬럼명 + period 실제값)
        if sea_source and (is_homedepot(record_dict.get('account_name')) or is_costco(record_dict.get('account_name'))):
            group_key_meta = 'item'
        elif use_period:
            date_val = str(record_dict.get(date_col, ''))
            try:
                hour = int(date_val[11:13])
                period_label = '오전' if hour < 12 else '오후'
            except (ValueError, IndexError):
                period_label = ''
            group_key_meta = dup_keys + ', period(' + period_label + ')'
        else:
            group_key_meta = dup_keys
        cursor.execute(f"""
            INSERT INTO {backup_table}
                (source_table, record_id, record_data, dup_group_key, crawl_date, deleted_by, deleted_at)
            VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s)
        """, (
            actual_table, record_id, record_json,
            group_key_meta, target_date, username, now
        ))

        # corrections 이력
        item_col_name = (
            'item' if sea_source
            else dup_keys.split(',')[0].strip() if dup_keys else None
        )
        item_value = str(record_dict.get(item_col_name, '')) if item_col_name else ''
        retailer_col = cfg.get('retailer_col')
        retailer_value = str(record_dict.get(retailer_col, '')) if retailer_col else ''
        cursor.execute("""
            INSERT INTO monitoring_corrections
                (layer, correction_type, column_name, table_name, record_id,
                 crawl_date, created_id, created_at, status, memo, retailer, item)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            2, 'duplicate_check', 'item', actual_table, record_id,
            target_date, username, now, 'corrected', '중복 삭제', retailer_value,
            item_value or None
        ))

    # 3. DELETE
    fetched_ids = [row[0] for row in rows]
    del_placeholders = ', '.join(['%s'] * len(fetched_ids))
    cursor.execute(f"DELETE FROM {actual_table} WHERE id IN ({del_placeholders})", fetched_ids)

    deleted_count = cursor.rowcount

    return {
        'success': True,
        'deleted_count': deleted_count,
        'backup_table': (
            sea_source['backup_table'] if sea_source else backup_table
        ),
        'audit_backup_table': backup_table,
    }


def get_duplicate_count(cursor, table_name, date_col, dup_keys, target_date, use_period=False, group_by_col=None):
    """스케줄 기반 중복 검증 쿼리 실행"""
    dup_keys_sql = ', '.join(dup_keys)
    validation_where = ''
    if table_name == 'tv_retail_com':
        validation_where = f"AND {get_tv_validation_condition()}"

    if use_period:
        period_expr = f"CASE WHEN EXTRACT(HOUR FROM {date_col}::timestamp) < 12 THEN '오전' ELSE '오후' END as period"
        if group_by_col:
            cursor.execute(f"""
                SELECT {group_by_col}, COUNT(*) as dup_groups FROM (
                    SELECT {dup_keys_sql}, {period_expr}
                    FROM {table_name}
                    WHERE DATE({date_col}::timestamp) = %s
                    {validation_where}
                    GROUP BY {dup_keys_sql}, period
                    HAVING COUNT(*) > 1
                ) sub
                GROUP BY {group_by_col}
                ORDER BY {group_by_col}
            """, (target_date,))
            return {row[0]: row[1] for row in cursor.fetchall()}
        else:
            cursor.execute(f"""
                SELECT COUNT(*) FROM (
                    SELECT {dup_keys_sql}, {period_expr}
                    FROM {table_name}
                    WHERE DATE({date_col}::timestamp) = %s
                    {validation_where}
                    GROUP BY {dup_keys_sql}, period
                    HAVING COUNT(*) > 1
                ) sub
            """, (target_date,))
            return cursor.fetchone()[0] or 0
    else:
        cursor.execute(f"""
            SELECT COUNT(*) FROM (
                SELECT {dup_keys_sql}
                FROM {table_name}
                WHERE DATE({date_col}) = %s
                {validation_where}
                GROUP BY {dup_keys_sql}
                HAVING COUNT(*) > 1
            ) sub
        """, (target_date,))
        return cursor.fetchone()[0] or 0


def _get_youtube_video_duplicate_stats(cursor, target_date):
    """신규 국가·배치에 연결된 HHP 영상만 대상으로 중복 통계를 구한다."""
    scope_sql = """
        FROM youtube_videos v
        WHERE v.category = 'HHP'
          AND EXISTS (
              SELECT 1
              FROM youtube_country_collection_runs r
              WHERE r.collection_date = %s
                AND r.collection_country = v.collection_country
                AND r.batch_id = v.collection_batch_id
          )
    """
    params = (target_date,)

    cursor.execute(f"SELECT COUNT(*) {scope_sql}", params)
    total_records = cursor.fetchone()[0] or 0

    cursor.execute(f"""
        SELECT COUNT(*) FROM (
            SELECT {', '.join('v.' + key for key in _YOUTUBE_VIDEO_DUP_KEYS)}
            {scope_sql}
            GROUP BY {', '.join('v.' + key for key in _YOUTUBE_VIDEO_DUP_KEYS)}
            HAVING COUNT(*) > 1
        ) duplicate_groups
    """, params)
    duplicate_groups = cursor.fetchone()[0] or 0

    return {
        'total_records': total_records,
        'duplicate_groups': duplicate_groups,
        'duplicate_keys': list(_YOUTUBE_VIDEO_DUP_KEYS),
    }


def _get_market_duplicate_stats(
    cursor, target_date, table_name, fallback_date_col, fallback_dup_keys
):
    """Return duplicate stats without touching a stopped Market source."""
    if table_name in DISABLED_SOURCE_TABLES:
        return None

    dup_info = get_duplicate_key_columns(table_name)
    date_col = dup_info['date_column'] if dup_info else fallback_date_col
    dup_keys = dup_info['duplicate_keys'] if dup_info else fallback_dup_keys

    cursor.execute(
        f"SELECT COUNT(*) FROM {table_name} WHERE DATE({date_col}) = %s",
        (target_date,),
    )
    total_records = cursor.fetchone()[0] or 0
    duplicate_groups = get_duplicate_count(
        cursor, table_name, date_col, dup_keys, target_date
    )
    return {
        'total_records': total_records,
        'duplicate_groups': duplicate_groups,
        'duplicate_keys': dup_keys,
    }


def get_anomaly_stats(cursor, target_date, include_youtube=False, category=None):
    """중복 검증 통계 — 대시보드용"""
    total_anomaly_issues = 0
    anomaly_validation = {
        'type': 'duplicate',
        'type_name': '중복 검증',
        'type_name_en': 'Duplicate Validation',
        'description': '동일 시간대 동일 상품 중복 수집 탐지',
        'icon': '🔄',
        'tables': []
    }

    cursor.execute('SAVEPOINT layer2_duplicate_tv')
    try:
        if category in (None, 'tv_retail'):
            # TV Retail 중복 검증
            tv_dup_keys = get_retail_duplicate_keys('tv', cursor=cursor)
            if not tv_dup_keys:
                tv_dup_keys = ['item', 'account_name']
            tv_date_col = 'crawl_datetime'

            cursor.execute(
                f"SELECT COUNT(*) FROM tv_retail_com "
                f"WHERE DATE({tv_date_col}::timestamp) = %s "
                f"AND LOWER(TRIM(COALESCE(account_name, ''))) <> 'costco' "
                f"AND {get_tv_validation_condition()}",
                (target_date,),
            )
            tv_total_records = cursor.fetchone()[0] or 0

            retailer_list = get_retailer_list()
            tv_dup_dict = get_duplicate_count(cursor, 'tv_retail_com', tv_date_col, tv_dup_keys, target_date, use_period=True, group_by_col='account_name')

            # 정상처리 차감
            tv_dup_normal = {}
            try:
                cursor.execute("""
                    SELECT retailer, COUNT(*) FROM monitoring_corrections
                    WHERE table_name = 'tv_retail_com' AND crawl_date = %s
                      AND correction_type = 'duplicate_check' AND status = 'normal'
                    GROUP BY retailer
                """, (str(target_date),))
                for nr in cursor.fetchall():
                    tv_dup_normal[nr[0]] = nr[1]
            except Exception:
                raise

            tv_dup_retailers = []
            tv_dup_total = 0
            for retailer_name in retailer_list:
                if is_costco(retailer_name):
                    continue
                dup_count = max(0, tv_dup_dict.get(retailer_name, 0) - tv_dup_normal.get(retailer_name, 0))
                tv_dup_retailers.append({
                    'retailer': retailer_name,
                    'duplicate_groups': dup_count,
                    'status': get_status(dup_count)
                })
                tv_dup_total += dup_count

            anomaly_validation['tables'].append({
                'table': 'tv_retail',
                'table_name': 'TV Retail',
                'total_records': tv_total_records,
                'total_issues': tv_dup_total,
                'duplicate_groups': tv_dup_total,
                'duplicate_keys': tv_dup_keys,
                'status': get_status(tv_dup_total),
                'retailers': tv_dup_retailers
            })
            total_anomaly_issues += tv_dup_total

            # HHP Retail 중복 검증
            hhp_dup_keys = get_retail_duplicate_keys('hhp')
            if not hhp_dup_keys:
                hhp_dup_keys = ['item', 'account_name']
            hhp_date_col = 'crawl_strdatetime'

            hhp_total_records = 0

            hhp_dup_dict = {}

            hhp_dup_normal = {}
            try:
                if False:
                    cursor.execute("""
                    SELECT retailer, COUNT(*) FROM monitoring_corrections
                    WHERE table_name = 'hhp_retail_com' AND crawl_date = %s
                      AND correction_type = 'duplicate_check' AND status = 'normal'
                    GROUP BY retailer
                    """, (str(target_date),))
                    for nr in cursor.fetchall():
                        hhp_dup_normal[nr[0]] = nr[1]
            except Exception:
                pass

            hhp_dup_retailers = []
            hhp_dup_total = 0
            for retailer_name in retailer_list:
                dup_count = max(0, hhp_dup_dict.get(retailer_name, 0) - hhp_dup_normal.get(retailer_name, 0))
                hhp_dup_retailers.append({
                    'retailer': retailer_name,
                    'duplicate_groups': dup_count,
                    'status': get_status(dup_count)
                })
                hhp_dup_total += dup_count

            anomaly_validation['tables'].append({
                'table': 'hhp_retail',
                'table_name': 'HHP Retail',
                'total_records': hhp_total_records,
                'total_issues': hhp_dup_total,
                'duplicate_groups': hhp_dup_total,
                'duplicate_keys': hhp_dup_keys,
                'status': get_status(hhp_dup_total),
                'retailers': hhp_dup_retailers
            })
            total_anomaly_issues += hhp_dup_total
            anomaly_validation['tables'] = [t for t in anomaly_validation['tables'] if t.get('table') != 'hhp_retail']
            total_anomaly_issues -= hhp_dup_total

    except Exception as exc:
        cursor.execute('ROLLBACK TO SAVEPOINT layer2_duplicate_tv')
        print(f'[WARN] layer2_duplicate_tv: {exc}')
        anomaly_validation['load_error'] = True
        anomaly_validation.setdefault('failed_sources', []).append('TV')
        anomaly_validation.setdefault('source_errors', {})['TV'] = normalize_stats_error(exc)
        table = next((t for t in anomaly_validation['tables'] if t['table'] == 'tv_retail'), None)
        if table is None:
            anomaly_validation['tables'].append({'table': 'tv_retail', 'table_name': 'TV Retail',
                'total_records': 0, 'total_issues': 0, 'status': 'ERROR', 'error': normalize_stats_error(exc), 'retailers': []})
        else:
            table['status'] = 'ERROR'
            table['error'] = normalize_stats_error(exc)
            table['partial'] = True
    finally:
        cursor.execute('RELEASE SAVEPOINT layer2_duplicate_tv')

    cursor.execute('SAVEPOINT layer2_duplicate_market')
    try:
        if category in (None, 'market'):
            # Market 중복
            # 중단된 Market 원본은 통계에서도 조회하지 않는다.
            market_sources = (
                ('market_trend', 'Trend', 'crawl_at_local_time', ['keyword']),
                (
                    'market_comp_product', 'Product', 'created_at',
                    ['batch_id', 'samsung_series_name', 'comp_brand', 'comp_series_name'],
                ),
                (
                    'market_comp_event', 'Event', 'created_at',
                    ['batch_id', 'comp_brand', 'comp_sku_name'],
                ),
            )
            market_retailers = []
            market_total_records = 0
            market_total_dup = 0
            for table_name, display_name, date_col, duplicate_keys in market_sources:
                source_stats = _get_market_duplicate_stats(
                    cursor, target_date, table_name, date_col, duplicate_keys
                )
                if source_stats is None:
                    continue
                market_total_records += source_stats['total_records']
                market_total_dup += source_stats['duplicate_groups']
                market_retailers.append({
                    'retailer': display_name,
                    'total': source_stats['total_records'],
                    'duplicate_groups': source_stats['duplicate_groups'],
                    'duplicate_keys': source_stats['duplicate_keys'],
                    'status': get_status(source_stats['duplicate_groups'])
                })

            if market_retailers:
                anomaly_validation['tables'].append({
                    'table': 'market',
                    'table_name': 'Market',
                    'total_records': market_total_records,
                    'total_issues': market_total_dup,
                    'duplicate_groups': market_total_dup,
                    'status': get_status(market_total_dup),
                    'retailers': market_retailers
                })
                total_anomaly_issues += market_total_dup

    except Exception as exc:
        cursor.execute('ROLLBACK TO SAVEPOINT layer2_duplicate_market')
        print(f'[WARN] layer2_duplicate_market: {exc}')
        anomaly_validation['load_error'] = True
        anomaly_validation.setdefault('failed_sources', []).append('Market')
        anomaly_validation.setdefault('source_errors', {})['Market'] = normalize_stats_error(exc)
        anomaly_validation['tables'].append({'table': 'market', 'table_name': 'Market',
            'total_records': 0, 'total_issues': 0, 'status': 'ERROR', 'error': normalize_stats_error(exc), 'retailers': []})
    finally:
        cursor.execute('RELEASE SAVEPOINT layer2_duplicate_market')

    total_anomaly_issues += _append_sea_anomaly_stats(
        cursor, target_date, anomaly_validation,
        **({"category": category} if category else {})
    )

    total_anomaly_issues += _append_siel_anomaly_stats(
        cursor, target_date, anomaly_validation,
        **({"category": category} if category else {})
    )

    total_anomaly_issues += _append_tse_anomaly_stats(
        cursor, target_date, anomaly_validation,
        **({"category": category} if category else {})
    )
    total_anomaly_issues += append_stats_safely(
        cursor, target_date, anomaly_validation, 'SEG', seg_validation.append_duplicate_stats,
        **({"category": category} if category else {})
    )
    total_anomaly_issues += append_stats_safely(
        cursor, target_date, anomaly_validation, 'SEM', sem_validation.append_duplicate_stats,
        **({"category": category} if category else {})
    )

    total_anomaly_issues += append_stats_safely(
        cursor, target_date, anomaly_validation, 'SEDA', seda_duplicate_validation.append_duplicate_stats,
        **({"category": category} if category else {})
    )

    total_anomaly_issues += append_stats_safely(
        cursor, target_date, anomaly_validation, 'SEUK', seuk_duplicate_validation.append_duplicate_stats, category=category,
    )
    total_anomaly_issues += append_stats_safely(
        cursor, target_date, anomaly_validation, 'SEIB', seib_duplicate_validation.append_duplicate_stats, category=category,
    )
    anomaly_validation['total_issues'] = total_anomaly_issues
    anomaly_validation['status'] = ('ERROR' if anomaly_validation.get('load_error')
                                    else get_status(total_anomaly_issues))

    return anomaly_validation, total_anomaly_issues
