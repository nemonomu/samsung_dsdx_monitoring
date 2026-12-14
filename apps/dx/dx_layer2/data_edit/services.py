"""
data_edit 서비스 — 셀 수정 / 정상 처리 이유 비즈니스 로직
cursor + params 를 받아 plain dict 를 반환한다.
"""

import re
from datetime import datetime
from apps.common.costco_layer2 import source_date_sql, page_scope_sql, is_costco
from apps.common.source_dates import source_date_sql as raw_source_date_sql
from apps.common import costco_layer2
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.common.retail_columns import get_editable_columns
from apps.common.retail_price import PRICE_EDITABLE_COLUMNS
from apps.dx.dx_layer2 import seda_null_validation, seib_null_validation, seib_format_validation, seuk_null_validation, seuk_format_validation
from apps.dx.dx_layer2 import seda_format_validation

try:
    from apps.common.retail_validation import get_tv_validation_condition
except (ImportError, AttributeError):
    def get_tv_validation_condition(_alias=None):
        return 'TRUE'

try:
    from apps.common.inspection_dates import resolve_monitoring_date
    from apps.common.sea_retail import SEA_RETAIL_SOURCES
except (ImportError, AttributeError):
    resolve_monitoring_date = None
    SEA_RETAIL_SOURCES = {}

try:
    from apps.common.tse_retail import (
        TSE_TABLE_TO_PRODUCT_LINE,
        get_tse_editable_columns,
        get_tse_product_line_for_table,
        resolve_tse_table,
    )
except (ImportError, AttributeError):
    TSE_TABLE_TO_PRODUCT_LINE = {}
    get_tse_editable_columns = None
    get_tse_product_line_for_table = None
    resolve_tse_table = None

try:
    from apps.common.siel_retail import (
        SIEL_BUSINESS_TIMEZONE,
        SIEL_TABLE_TO_PRODUCT_LINE,
        get_siel_format_editable_columns,
        get_siel_null_editable_columns,
        get_siel_product_line_for_table,
        get_siel_source,
    )
except (ImportError, AttributeError):
    SIEL_BUSINESS_TIMEZONE = 'Asia/Seoul'
    SIEL_TABLE_TO_PRODUCT_LINE = {}
    get_siel_format_editable_columns = None
    get_siel_null_editable_columns = None
    get_siel_product_line_for_table = None
    get_siel_source = None

try:
    from apps.common.sem_retail import (
        SEM_COUNTRY,
        SEM_RETAILER,
        SEM_TABLE_TO_PRODUCT_LINE,
        get_sem_editable_columns,
        get_sem_product_line_for_table,
        get_sem_source,
        resolve_sem_table,
    )
except (ImportError, AttributeError):
    SEM_COUNTRY = 'SEM'
    SEM_RETAILER = 'Liverpool'
    SEM_TABLE_TO_PRODUCT_LINE = {}
    get_sem_editable_columns = None
    get_sem_product_line_for_table = None
    get_sem_source = None
    resolve_sem_table = None

try:
    from apps.dx.dx_layer2.seg_sources import (
        SEG_COUNTRY,
        SEG_TABLE_TO_PRODUCT_LINE,
        get_seg_all_null_columns,
        get_seg_format_columns,
        get_seg_null_columns,
        get_seg_product_line,
        get_seg_source,
        resolve_seg_table,
    )
except (ImportError, AttributeError):
    SEG_COUNTRY = 'SEG'
    SEG_TABLE_TO_PRODUCT_LINE = {}
    get_seg_all_null_columns = None
    get_seg_format_columns = None
    get_seg_null_columns = None
    get_seg_product_line = None
    get_seg_source = None
    resolve_seg_table = None


VALID_TABLES_UPDATE = ({
    'tv_retail_com',
    'public.tv_retail_com',
    'ref_retail_com', 'ldy_retail_com',
    'public.ref_retail_com', 'public.ldy_retail_com',
    'ldy_dryer_retail', 'public.ldy_dryer_retail',
    'youtube_collection_logs', 'youtube_videos', 'youtube_comments',
    'market_trend', 'market_comp_product', 'market_comp_event', 'openai_forecast_results',
} | set(TSE_TABLE_TO_PRODUCT_LINE) | set(
    SIEL_TABLE_TO_PRODUCT_LINE
) | set(
    SEM_TABLE_TO_PRODUCT_LINE
) | set(
    SEG_TABLE_TO_PRODUCT_LINE
) | {
    source['table_name'] for source in seda_null_validation.SEDA_SOURCE_CONFIG.values()
} | {
    source['table_name'] for source in seuk_null_validation.SEUK_SOURCE_CONFIG.values()
} | {
    source['table_name'] for source in seib_null_validation.SEIB_SOURCE_CONFIG.values()
}) - DISABLED_SOURCE_TABLES


def _get_sea_edit_context(table_name):
    """Return fixed SEA REF/LDY edit metadata for a canonical table."""

    if not resolve_monitoring_date:
        return None
    if table_name in ('ldy_dryer_retail', 'public.ldy_dryer_retail'):
        return costco_layer2.dryer_source(include_homedepot=True, include_lowes=True)
    if table_name in ('tv_retail_com', 'public.tv_retail_com'):
        return costco_layer2.tv_source(SEA_RETAIL_SOURCES)
    table_basename = str(table_name or '').strip().lower().split('.')[-1]
    for product_key in ('ref', 'ldy'):
        source = SEA_RETAIL_SOURCES.get(product_key)
        source_basename = str(
            source.get('table_name') if source else ''
        ).strip().lower().split('.')[-1]
        if source and source_basename == table_basename:
            return source
    return None


def _get_tse_edit_context(table_name):
    """Return registry-backed TSE edit metadata for a canonical table."""
    if not all((
        get_tse_editable_columns,
        get_tse_product_line_for_table,
        resolve_tse_table,
    )):
        return None
    try:
        canonical_table = resolve_tse_table(table_name)
        product_line = get_tse_product_line_for_table(canonical_table)
        return {
            'table_name': canonical_table,
            'product_line': product_line,
            'max_editable': set(get_tse_editable_columns(product_line)),
        }
    except (ImportError, AttributeError, ValueError):
        return None


def _get_siel_edit_context(table_name):
    """Return registry-backed SIEL edit metadata for a canonical table."""
    if not all((
        get_siel_format_editable_columns,
        get_siel_product_line_for_table,
        get_siel_source,
    )) or table_name not in SIEL_TABLE_TO_PRODUCT_LINE:
        return None
    try:
        product_line = get_siel_product_line_for_table(table_name)
        source = get_siel_source(product_line)
        return {
            'table_name': source['table_name'],
            'product_line': product_line,
            'source': source,
        }
    except (ImportError, AttributeError, ValueError):
        return None


def _get_sem_edit_context(table_name):
    if not all((
        get_sem_editable_columns,
        get_sem_product_line_for_table,
        get_sem_source,
        resolve_sem_table,
    )):
        return None
    try:
        canonical_table = resolve_sem_table(table_name)
        product_line = get_sem_product_line_for_table(canonical_table)
        return {
            'table_name': canonical_table,
            'product_line': product_line,
            'source': get_sem_source(product_line),
            'max_editable': set(get_sem_editable_columns(product_line, None)),
        }
    except (ImportError, AttributeError, ValueError):
        return None


def _get_seg_edit_context(table_name):
    if not all((
        get_seg_all_null_columns,
        get_seg_format_columns,
        get_seg_product_line,
        get_seg_source,
        resolve_seg_table,
    )):
        return None
    try:
        canonical_table = resolve_seg_table(table_name)
        product_line = get_seg_product_line(canonical_table)
        return {
            'table_name': canonical_table,
            'product_line': product_line,
            'source': get_seg_source(product_line),
            'max_editable': (
                set(get_seg_all_null_columns(product_line))
                | set(get_seg_format_columns(product_line))
            ),
        }
    except (ImportError, AttributeError, ValueError):
        return None


def _select_siel_edit_record(
        cursor, context, select_columns, row_id, inspection_date):
    """Select only the SIEL inspection-day latest MAIN-anchored row."""
    source = context['source']
    date_contract = resolve_monitoring_date(
        inspection_date, 'SIEL', source['source_key']
    )
    table_name = source['table_name']
    date_column = source['date_column']
    source_date = date_contract['source_date']
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {table_name} source
        WHERE source.id = %s
          AND source.{date_column} >= (
                %s::date::timestamp AT TIME ZONE '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND source.{date_column} < (
                (%s::date + 1)::timestamp AT TIME ZONE
                '{SIEL_BUSINESS_TIMEZONE}'
              )
          AND LOWER(BTRIM(CAST(source.page_type AS TEXT)))
              IN ('main', 'bsr')
          AND {get_tv_validation_condition('source')}
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE anchor.{date_column} >= (
                        %s::date::timestamp AT TIME ZONE
                        '{SIEL_BUSINESS_TIMEZONE}'
                    )
                AND anchor.{date_column} < (
                        (%s::date + 1)::timestamp AT TIME ZONE
                        '{SIEL_BUSINESS_TIMEZONE}'
                    )
                AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) =
                    LOWER(BTRIM(CAST(source.account_name AS TEXT)))
                AND LOWER(BTRIM(CAST(anchor.page_type AS TEXT))) = 'main'
                AND {get_tv_validation_condition('anchor')}
              ORDER BY anchor.id DESC
              LIMIT 1
          )
    """, (
        row_id, source_date, source_date, source_date, source_date,
    ))


def _select_sem_edit_record(
        cursor, context, select_columns, row_id, inspection_date):
    from apps.common.sem_retail import sem_account_key_sql, sem_batch_order
    from apps.dx.dx_layer2.sem_validation import (
        _validation_retailers, new_tv_account_sql, review_batch_filter,
    )
    source = context['source']
    mapping = resolve_monitoring_date(
        inspection_date, SEM_COUNTRY, source['source_key']
    )
    table_name = context['table_name']
    source_date = mapping['source_date']
    source_day = (raw_source_date_sql('source.crawl_datetime') if source['source_key'] == 'sem_ldy_dryer'
                  else 'LEFT(BTRIM(source.crawl_datetime), 10)')
    anchor_day = (raw_source_date_sql('anchor.crawl_datetime') if source['source_key'] == 'sem_ldy_dryer'
                  else 'LEFT(BTRIM(anchor.crawl_datetime), 10)')
    product_line = source['source_key']
    retailers = _validation_retailers(product_line, source_date)
    placeholders = ', '.join(['%s'] * len(retailers)) or 'NULL'
    country_scope = 'UPPER(BTRIM(source.country)) = %s'
    if product_line == 'sem_tv':
        country_scope += ' OR ' + new_tv_account_sql('source.account_name')
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {table_name} source
        WHERE source.id = %s
          AND {source_day} = %s
          AND ({country_scope})
          AND {sem_account_key_sql(product_line, 'source.account_name')} IN ({placeholders})
          {review_batch_filter(product_line, 'source')}
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE {anchor_day} = %s
                AND {sem_account_key_sql(product_line, 'anchor.account_name')} =
                    {sem_account_key_sql(product_line, 'source.account_name')}
                {review_batch_filter(product_line, 'anchor')}
              ORDER BY {sem_batch_order(source['source_key'], alias='anchor')}
              LIMIT 1
          )
        FOR UPDATE OF source
    """, (
        row_id, source_date, SEM_COUNTRY,
        *(r.lower() for r in retailers), source_date,
    ))


def _select_seg_edit_record(
        cursor, context, select_columns, row_id, inspection_date):
    from apps.dx.dx_layer2.seg_sources import record_scope, country_scope
    source = context['source']
    mapping = resolve_monitoring_date(
        inspection_date, SEG_COUNTRY, source['source_key']
    )
    table_name = context['table_name']
    date_column = source['date_column']
    source_date = mapping['source_date']
    redirect_scope = (
        ' AND NOT (LOWER(BTRIM(CAST(source.account_name AS TEXT))) = '
        "'amazon' AND source.redirect IS TRUE)"
        if source.get('has_redirect') else ''
    )
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {table_name} source
        WHERE source.id = %s
          AND {raw_source_date_sql('source.' + date_column)} = %s
          AND {country_scope(source)}
          {record_scope(source, source_date)}
          {redirect_scope}
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE {raw_source_date_sql('anchor.' + date_column)} = %s
                AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) =
                    LOWER(BTRIM(CAST(source.account_name AS TEXT)))
                {record_scope(source, source_date, 'anchor', anchor=True)}
                {redirect_scope.replace('source.', 'anchor.')}
              ORDER BY anchor.id DESC
              LIMIT 1
          )
        FOR UPDATE OF source
    """, (row_id, source_date, SEG_COUNTRY, source_date))


def update_cell_value(cursor, conn, table_name, row_id, column_name, new_value,
                      crawl_date, correction_type, username, memo, *, rollback_on_error=True):
    """
    셀 값 수정 — 기존 값 조회 + UPDATE + corrections 이력 저장.
    conn.commit() 는 이 함수 내에서 호출하지 않는다 (api 에서 처리).
    """
    if table_name not in VALID_TABLES_UPDATE:
        return {'error': '허용되지 않는 테이블', 'status': 400}
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', str(column_name or '')):
        return {'error': '잘못된 컬럼명', 'status': 400}

    # correction_type 화이트리스트 검증
    correction_type_value = {
        'null': 'null_check', 'null_check': 'null_check',
        'format': 'format_check', 'format_check': 'format_check',
        'duplicate': 'duplicate_check', 'duplicate_check': 'duplicate_check',
    }.get(correction_type) if isinstance(correction_type, str) else None
    if correction_type_value is None:
        return {'error': 'Invalid correction_type', 'status': 400}

    if correction_type_value == 'duplicate_check' and table_name not in SEG_TABLE_TO_PRODUCT_LINE:
        from apps.dx.dx_layer2.retail_duplicate_edit import source_for_table, update_sku
        duplicate_context = source_for_table(table_name)
        if duplicate_context:
            return update_sku(
                cursor, conn, duplicate_context, row_id, column_name, new_value,
                crawl_date, username, memo,
            )

    # product_line 결정
    tse_context = _get_tse_edit_context(table_name)
    sem_context = _get_sem_edit_context(table_name)
    seg_context = _get_seg_edit_context(table_name)
    siel_context = _get_siel_edit_context(table_name)
    sea_context = _get_sea_edit_context(table_name)
    seda_product_line = seda_null_validation.product_line_for(table_name)
    seuk_product_line = seuk_null_validation.product_line_for(table_name)
    seib_product_line = seib_null_validation.product_line_for(table_name)
    table_basename = str(table_name or '').strip().lower().split('.')[-1]
    retail_context = bool(
        seuk_product_line or seib_product_line or seda_product_line or tse_context or sem_context or seg_context
        or siel_context or sea_context
        or table_basename in {'tv_retail_com', 'ref_retail_com', 'ldy_retail_com'}
    )
    price_edit_context = bool(
        retail_context
        and correction_type_value == 'null_check'
        and column_name in PRICE_EDITABLE_COLUMNS
    )
    jiomart_row = None
    if seuk_product_line:
        product_line = seuk_product_line
        if correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'SEUK 검수 유형이 올바르지 않습니다', 'status': 403}
        format_retailers = None
        if correction_type_value == 'format_check':
            format_retailers = tuple(name for name in seuk_format_validation.format_retailers(product_line)
                                     if column_name in seuk_format_validation.get_format_columns(product_line, name))
            allowed = bool(format_retailers)
        else:
            allowed = column_name in seuk_null_validation.get_seuk_null_columns(product_line) or price_edit_context
        if correction_type_value not in {'null_check', 'format_check'} or not allowed:
            return {'error': 'SEUK 검수 대상 컬럼이 아닙니다', 'status': 403}
    elif seib_product_line:
        product_line = seib_product_line
        seib_columns = (seib_format_validation.get_format_columns(product_line)
                        if correction_type_value == 'format_check'
                        else seib_null_validation.get_seib_null_columns(product_line))
        if correction_type_value not in {'null_check', 'format_check'} or (column_name not in seib_columns and not price_edit_context):
            return {'error': 'SEIB 검수 대상 컬럼이 아닙니다', 'status': 403}
    elif seda_product_line:
        product_line = seda_product_line
        if correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'SEDA는 NULL/형식 검증 값만 수정할 수 있습니다', 'status': 403}
        seda_handler = seda_format_validation if correction_type_value == 'format_check' else seda_null_validation
        seda_columns = seda_format_validation.get_format_columns if correction_type_value == 'format_check' else seda_null_validation.get_seda_null_columns
        if column_name not in seda_columns(product_line) and not price_edit_context:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    elif tse_context:
        table_name = tse_context['table_name']
        product_line = tse_context['product_line']
        if column_name not in tse_context['max_editable'] and not price_edit_context:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    elif sem_context:
        table_name = sem_context['table_name']
        product_line = sem_context['product_line']
        if column_name not in sem_context['max_editable'] and not price_edit_context:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    elif seg_context:
        table_name = seg_context['table_name']
        product_line = seg_context['product_line']
        if correction_type_value == 'duplicate_check':
            if column_name != 'sku':
                return {'error': 'SEG 중복 검증에서는 SKU만 수정할 수 있습니다', 'status': 403}
            if not isinstance(new_value, str) or not new_value.strip():
                return {'error': '수정할 SKU를 입력해주세요', 'status': 400}
        elif correction_type_value not in {'null_check', 'format_check'}:
            return {
                'error': 'SEG는 NULL/형식 검증 값만 수정할 수 있습니다',
                'status': 403,
            }
        if column_name not in seg_context['max_editable'] and not price_edit_context:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    elif sea_context:
        table_name = sea_context['table_name']
        product_line = sea_context['product_line']
        try:
            sea_day = resolve_monitoring_date(crawl_date, 'SEA', sea_context['source_key'])['source_date']
        except ValueError as exc:
            return {'error': str(exc), 'status': 400}
    elif siel_context:
        table_name = siel_context['table_name']
        product_line = siel_context['product_line']
    else:
        product_line = 'tv' if table_name == 'tv_retail_com' else 'hhp'

    # 기존 값 + retailer + item 조회
    select_columns = f"{column_name}, account_name, item"
    if tse_context or sem_context or seg_context:
        select_columns += ", batch_id"
    if seuk_product_line:
        try:
            seuk_row = seuk_null_validation.select_record(
                cursor, crawl_date, product_line, row_id, column_name, for_edit=True,
                format_columns=(column_name,) if format_retailers is not None else None,
                format_retailers=format_retailers if product_line == 'seuk_tv' else None,
            )
        except (TypeError, ValueError):
            return {'error': '검수일 또는 수정 대상이 올바르지 않습니다', 'status': 400}
    elif seib_product_line:
        try:
            seib_row = seib_null_validation.select_record(
                cursor, crawl_date, product_line, row_id, column_name, for_edit=True,
                format_columns=(seib_format_validation.get_format_columns(product_line)
                                if correction_type_value == 'format_check' else None),
            )
        except (TypeError, ValueError):
            return {'error': '검수일 또는 수정 대상이 올바르지 않습니다', 'status': 400}
    elif seda_product_line:
        try:
            seda_row = seda_handler.select_record(
                cursor, crawl_date, product_line, row_id, column_name, for_edit=True
            )
        except (TypeError, ValueError):
            return {'error': '검수일 또는 수정 대상이 올바르지 않습니다', 'status': 400}
    elif tse_context:
        cursor.execute(f"""
            SELECT {select_columns}
            FROM {table_name}
            WHERE id = %s
              AND (
                  country = 'TSE'
                  OR country IS NULL
                  OR TRIM(CAST(country AS TEXT)) = ''
              )
              AND LEFT(TRIM(crawl_datetime), 10) = %s
        """, (row_id, str(crawl_date)))
    elif sem_context:
        _select_sem_edit_record(
            cursor, sem_context, select_columns, row_id, crawl_date
        )
    elif seg_context:
        _select_seg_edit_record(
            cursor, seg_context, select_columns, row_id, crawl_date
        )
    elif sea_context and sea_context['product_key'] == 'tv':
        costco_layer2.select_tv_edit_record(cursor, column_name, row_id, sea_day)
    elif sea_context:
        date_column = sea_context['date_column']
        peer_accounts = "('bestbuy', 'costco', 'homedepot', 'lowes')" if sea_context['product_key'] == 'ldy_dryer' else "('costco')"
        account = f"""COALESCE(NULLIF(TRIM(source.account_name), ''),
            (SELECT peer.account_name FROM {table_name} peer
             WHERE peer.batch_id = source.batch_id AND LOWER(TRIM(peer.account_name)) IN {peer_accounts}
             LIMIT 1))"""
        select_columns = f'source.{column_name}, {account}, source.item'
        costco_only = ''
        if sea_context['product_key'] == 'ldy_dryer':
            costco_only = f"AND LOWER(TRIM({account})) IN ('bestbuy', 'costco', 'homedepot', 'lowes')"
        cursor.execute(f"""
            SELECT {select_columns}
            FROM {table_name} source
            WHERE source.id = %s
              AND {source_date_sql(date_column, 'source', account_column=account, product=sea_context['product_key'])} = %s
              AND (LOWER(TRIM({account})) = 'costco' OR {page_scope_sql('source', product=sea_context['product_key'])})
              {costco_only}
              AND source.batch_id = (
                  SELECT anchor.batch_id
                  FROM {table_name} anchor
                  WHERE {source_date_sql(date_column, 'anchor', product=sea_context['product_key'])} = %s
                    AND LOWER(TRIM(anchor.account_name)) =
                        LOWER(TRIM({account}))
                    AND {page_scope_sql('anchor', anchor=True, product=sea_context['product_key'])}
                  ORDER BY anchor.id DESC
                  LIMIT 1
              )
        """, (
            row_id, sea_day,
            sea_day,
        ))
    elif siel_context:
        _select_siel_edit_record(
            cursor, siel_context, select_columns, row_id, crawl_date
        )
        siel_row = cursor.fetchone()
        is_jiomart = siel_row and str(siel_row[1] or '').strip().casefold() == 'jiomart'
        if not siel_row or is_jiomart:
            if correction_type_value in {'null_check', 'format_check'}:
                from apps.dx.dx_layer2.null_validation.services import select_jiomart_review_record
                jiomart_row = select_jiomart_review_record(
                    cursor, siel_context['source'], crawl_date, row_id, column_name,
                    for_format=correction_type_value == 'format_check',
                )
            siel_row = jiomart_row
    else:
        cursor.execute(
            f"SELECT {select_columns} FROM {table_name} WHERE id = %s",
            (row_id,)
        )
    row = (seuk_row if seuk_product_line else seib_row if seib_product_line
           else seda_row if seda_product_line else siel_row if siel_context else cursor.fetchone())
    if not row:
        return {'error': '해당 레코드가 없습니다', 'status': 404}

    old_value = row[0]
    retailer = row[1]
    if sea_context and sea_context['product_key'] == 'tv' and not is_costco(retailer):
        table_name = 'tv_retail_com'  # legacy TV correction-history key
    item_value = str(row[2]) if row[2] else ''
    batch_id = (row[3] if tse_context or sem_context or seg_context or seda_product_line
                or seib_product_line or seuk_product_line or jiomart_row else None)

    # editable 컬럼 확인
    editable_retailer = retailer
    if is_costco(retailer) and correction_type_value not in {'null_check', 'format_check'}:
        return {'error': 'Costco는 NULL·형식 검증 값만 수정할 수 있습니다', 'status': 403}
    if tse_context and not editable_retailer and column_name == 'account_name':
        editable_retailer = new_value
    if jiomart_row and column_name == 'account_name' and str(new_value or '').strip().casefold() != 'jiomart':
        return {'error': 'Jiomart 계정명은 다른 리테일러로 변경할 수 없습니다', 'status': 403}
    if siel_context and column_name == 'account_name':
        editable_retailer = new_value
    if sea_context and costco_layer2.homedepot_dryer.matches(sea_context['product_key'], retailer):
        if correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'HomeDepot 건조기는 NULL·형식 검수 값만 수정할 수 있습니다', 'status': 403}
        editable_cols = (costco_layer2.sea_layer2.homedepot_format_columns('ldy_dryer')
                         if correction_type_value == 'format_check'
                         else costco_layer2.sea_layer2.homedepot_null_columns('ldy_dryer'))
    elif sea_context and costco_layer2.lowes_dryer.matches(sea_context['product_key'], retailer):
        if correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'Lowes 건조기는 NULL·형식 검수만 지원합니다', 'status': 403}
        editable_cols = (
            costco_layer2.LOWES_DRYER_FORMAT_EDITABLE
            if correction_type_value == 'format_check' else costco_layer2.lowes_dryer.NULL_COLUMNS
        )
    elif sea_context and costco_layer2.bestbuy_dryer.matches(sea_context['product_key'], retailer):
        if correction_type_value not in {'null_check', 'format_check'}:
            return {'error': 'Bestbuy 건조기는 NULL·형식 검수만 지원합니다', 'status': 403}
        editable_cols = (costco_layer2.DRYER_FORMAT_EDITABLE
                         if correction_type_value == 'format_check'
                         else (*costco_layer2.NULL_COLUMNS['ldy_dryer'], 'sku'))
    elif is_costco(retailer) and sea_context:
        editable_cols = (costco_layer2.DRYER_FORMAT_EDITABLE
                         if correction_type_value == 'format_check' and sea_context['product_key'] == 'ldy_dryer'
                         else (costco_layer2.FORMAT_COLUMNS if correction_type_value == 'format_check'
                               else costco_layer2.NULL_COLUMNS).get(sea_context['product_key'], ()))
    elif seuk_product_line:
        editable_cols = (seuk_format_validation.get_format_editable_columns(product_line, retailer)
                         if correction_type_value == 'format_check'
                         else seuk_null_validation.get_seuk_null_columns(product_line, retailer))
    elif seib_product_line:
        editable_cols = (seib_format_validation.get_format_editable_columns(product_line, retailer)
                         if correction_type_value == 'format_check'
                         else seib_null_validation.get_seib_null_columns(product_line, retailer))
        if seib_null_validation.seib_retailer_key(retailer) == seib_null_validation.CARREFOUR.casefold():
            editable_cols = tuple(col for col in editable_cols if col not in {'account_name', 'item'})
    elif seda_product_line:
        editable_cols = seda_columns(product_line, retailer)
    elif sem_context:
        from apps.common.sem_retail import sem_tv_observation_retailer

        editable_cols = get_sem_editable_columns(product_line, retailer)
        seller = sem_tv_observation_retailer(product_line, retailer)
        editable_retailer = seller or retailer
        if seller and column_name == 'account_name' and new_value != seller:
            return {'error': f'판매처명은 {seller}(으)로만 정정할 수 있습니다', 'status': 400}
    elif seg_context:
        editable_cols = {'sku'} if correction_type_value == 'duplicate_check' else set(
            get_seg_format_columns(product_line, editable_retailer)
            if correction_type_value == 'format_check'
            else get_seg_null_columns(product_line, editable_retailer)
        )
    elif siel_context:
        siel_editable = (get_siel_null_editable_columns
                         if correction_type_value == 'null_check'
                         else get_siel_format_editable_columns)
        editable_cols = siel_editable(
            product_line, editable_retailer
        )
    else:
        editable_cols = get_editable_columns(product_line, editable_retailer)
    if retail_context and correction_type_value == 'null_check':
        editable_cols = set(editable_cols) | PRICE_EDITABLE_COLUMNS
    if column_name not in editable_cols:
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}

    # 값이 같으면 스킵
    old_str = str(old_value) if old_value is not None else ''
    new_str = str(new_value) if new_value is not None else ''
    if old_str == new_str:
        return {'success': True, 'message': '변경 없음'}

    update_value = new_value if new_value != '' else None

    # TSE source tables enforce UNIQUE(account_name, batch_id, item). Check
    # the candidate identity before UPDATE so the API returns a clear error
    # and no correction history is written on collision.
    if (tse_context or sem_context or seib_product_line or seuk_product_line or jiomart_row) and column_name in {'account_name', 'item'}:
        candidate_retailer = (
            update_value if column_name == 'account_name' else retailer
        )
        candidate_item = (
            update_value if column_name == 'item' else row[2]
        )
        cursor.execute(f"""
            SELECT id
            FROM {table_name}
            WHERE account_name IS NOT DISTINCT FROM %s
              AND batch_id IS NOT DISTINCT FROM %s
              AND item IS NOT DISTINCT FROM %s
              AND id <> %s
            LIMIT 1
        """, (candidate_retailer, batch_id, candidate_item, row_id))
        if cursor.fetchone():
            return {
                'error': '동일 배치에 같은 리테일러와 item이 이미 존재합니다',
                'status': 409,
            }

    # UPDATE 실행
    try:
        cursor.execute(
            f"UPDATE {table_name} SET {column_name} = %s WHERE id = %s",
            (update_value, row_id)
        )

        # monitoring_corrections에 이력 저장
        now = datetime.now()
        cursor.execute("""
            INSERT INTO monitoring_corrections
                (layer, correction_type, table_name, record_id, column_name,
                 old_value, new_value, crawl_date, created_id, created_at, status, memo, retailer, item)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            2, correction_type_value, table_name, row_id, column_name,
            str(old_value) if old_value is not None else None,
            str(new_value) if new_value is not None else None,
            crawl_date, username, now, 'corrected', memo,
            editable_retailer, item_value or None
        ))
    except Exception:
        if rollback_on_error:
            conn.rollback()
        raise

    return {'success': True, 'old_value': old_str, 'new_value': new_str}


def get_review_reasons(check_type):
    """정상 처리 이유 목록 조회 — 코드 상수에서 반환"""
    from apps.common.constants import get_reasons
    reasons = [{'text': r} for r in get_reasons(check_type)]
    return {'success': True, 'reasons': reasons}
