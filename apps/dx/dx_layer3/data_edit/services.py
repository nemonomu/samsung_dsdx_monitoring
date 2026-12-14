"""
Layer3 셀 수정 / 정상 처리 서비스 — 순수 비즈니스 로직
"""

from datetime import date, datetime
import re
from apps.common.monitoring_exclusions import DISABLED_SOURCE_TABLES
from apps.common.retail_columns import get_editable_columns
from apps.common.retail_price import PRICE_EDITABLE_COLUMNS
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.retail_validation import get_tv_validation_condition
from apps.common.seib_retail import (
    SEIB_MONITORING_SOURCES, is_carrefour_tv,
    FIRST_SOURCE_DATE as SEIB_FIRST_SOURCE_DATE,
    RETAILER as SEIB_RETAILER, latest_scope as seib_scope,
)
from apps.common.seuk_retail import seuk_retailer_key
from apps.common.sem_retail import sem_tv_observation_retailer
from apps.common.source_dates import source_date_sql
from apps.common.sea_retail import SEA_RETAIL_SOURCES, get_sea_field_missing_editable_columns
from apps.common.seda_retail import (
    SEDA_SOURCE_CONFIG, get_seda_product_line, get_seda_crossfield_editable_columns,
)
from apps.dx.dx_layer1.seuk_retail.sources import new_tv_retailer
from apps.dx.dx_layer1.siel_retail import jiomart
from apps.dx.dx_layer2.seda_null_validation import _scope as seda_scope
from apps.dx.dx_layer2.sem_validation import _validation_retailers, new_tv_account_sql, review_batch_filter
from apps.dx.dx_layer3.cross_field import sem_services, seuk_services
from apps.dx.dx_layer3.field_missing.sea_services import get_validation_columns as field_missing_columns
from apps.dx.dx_layer3.cross_field.sea_services import appliance_source_date_sql, appliance_page_scope_sql
from apps.common import costco_layer2
from apps.common.siel_retail import (
    SIEL_BUSINESS_TIMEZONE,
    SIEL_TABLE_TO_PRODUCT_LINE,
    display_siel_retailer,
    get_siel_crossfield_editable_columns,
    get_siel_product_line_for_table,
    get_siel_source,
)
from apps.dx.dx_layer3.cross_field.seg_sources import (
    SEG_COUNTRY,
    SEG_TABLE_TO_PRODUCT_LINE,
    get_seg_crossfield_editable_columns,
    get_seg_product_line_for_table,
    get_seg_source,
)
from apps.common.tse_retail import (
    TSE_TABLE_TO_PRODUCT_LINE,
    get_tse_product_line_for_table,
    validate_tse_editable_column,
)

try:
    from apps.common.sem_retail import (
        SEM_COUNTRY,
        SEM_RETAILER,
        SEM_TABLE_TO_PRODUCT_LINE,
        get_sem_editable_columns,
        get_sem_product_line_for_table,
        get_sem_source,
        validate_sem_editable_column,
    )
except (ImportError, AttributeError):
    SEM_COUNTRY = 'SEM'
    SEM_RETAILER = 'Liverpool'
    SEM_TABLE_TO_PRODUCT_LINE = {}
    get_sem_editable_columns = None
    get_sem_product_line_for_table = None
    get_sem_source = None
    validate_sem_editable_column = None


VALID_TABLES_UPDATE = {
    'tv_retail_com',
    'public.tv_retail_com',
    'ref_retail_com', 'ldy_retail_com',
    'public.ref_retail_com', 'public.ldy_retail_com',
    'ldy_dryer_retail', 'public.ldy_dryer_retail',
    'youtube_collection_logs', 'youtube_videos', 'youtube_comments',
    'market_trend', 'market_comp_product', 'market_comp_event', 'openai_forecast_results',
} - DISABLED_SOURCE_TABLES
VALID_TABLES_UPDATE.update(TSE_TABLE_TO_PRODUCT_LINE)
VALID_TABLES_UPDATE.update(SIEL_TABLE_TO_PRODUCT_LINE)
VALID_TABLES_UPDATE.update(SEG_TABLE_TO_PRODUCT_LINE)
VALID_TABLES_UPDATE.update(SEM_TABLE_TO_PRODUCT_LINE)
SEIB_TABLES = {source['table_name']: source for source in SEIB_MONITORING_SOURCES.values()}
VALID_TABLES_UPDATE.update(SEIB_TABLES)
SEUK_TABLES = {source['table_name']: source for source in seuk_services.SEUK_SOURCE_CONFIG.values()}
VALID_TABLES_UPDATE.update(SEUK_TABLES)
SEDA_TABLES = {source['table_name'] for source in SEDA_SOURCE_CONFIG.values()}
VALID_TABLES_UPDATE.update(SEDA_TABLES)

SIEL_CROSSFIELD_REVIEW_COLUMNS = frozenset({
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
    'detailed_review_content', 'final_sku_price', 'original_sku_price',
    'savings', 'page_type', 'main_rank', 'bsr_rank',
})
SEG_CROSSFIELD_REVIEW_COLUMNS = frozenset({
    'star_rating', 'count_of_star_ratings',
    'count_of_reviews', 'detailed_review_content',
    'final_sku_price', 'original_sku_price', 'savings',
    'page_type', 'main_rank', 'bsr_rank',
})
SEIB_CROSSFIELD_COLUMNS = frozenset({
    'star_rating', 'count_of_star_ratings', 'count_of_reviews',
    'final_sku_price', 'original_sku_price', 'savings',
})


def _is_tse_table(table_name):
    return table_name in TSE_TABLE_TO_PRODUCT_LINE


def _is_siel_table(table_name):
    return table_name in SIEL_TABLE_TO_PRODUCT_LINE


def _is_seg_table(table_name):
    return table_name in SEG_TABLE_TO_PRODUCT_LINE


def _is_sem_table(table_name):
    return table_name in SEM_TABLE_TO_PRODUCT_LINE


def _get_seib_edit_context(table_name):
    return SEIB_TABLES.get(table_name)


def _is_seib_tv_field_missing(table_name, correction_type):
    return (correction_type == 'field_missing'
            and table_name == SEIB_MONITORING_SOURCES['seib_tv']['table_name'])


def _valid_carrefour_field_loss(cursor, crawl_date, retailer, item, column_name, rule_id, record_id):
    from apps.dx.dx_layer3.field_missing.sea_services import is_carrefour_field_loss
    return rule_id is None and is_carrefour_tv('seib_tv', retailer) and is_carrefour_field_loss(
        cursor, date.fromisoformat(str(crawl_date)), retailer, item, column_name, record_id,
    )


def _get_sea_edit_context(table_name):
    if table_name in ('ldy_dryer_retail', 'public.ldy_dryer_retail'):
        return costco_layer2.dryer_source(include_homedepot=True, include_lowes=True)
    if table_name in ('tv_retail_com', 'public.tv_retail_com'):
        return SEA_RETAIL_SOURCES['tv']
    table_basename = str(table_name or '').strip().lower().split('.')[-1]
    for product_key in ('ref', 'ldy'):
        source = SEA_RETAIL_SOURCES[product_key]
        source_basename = source['table_name'].lower().split('.')[-1]
        if table_basename == source_basename:
            return source
    return None


def _get_siel_edit_context(table_name):
    if not _is_siel_table(table_name):
        return None
    product_line = get_siel_product_line_for_table(table_name)
    return get_siel_source(product_line)


def _get_seg_edit_context(table_name):
    if not _is_seg_table(table_name):
        return None
    product_line = get_seg_product_line_for_table(table_name)
    return get_seg_source(product_line)


def _get_sem_edit_context(table_name):
    if not _is_sem_table(table_name) or not all((
        get_sem_editable_columns,
        get_sem_product_line_for_table,
        get_sem_source,
    )):
        return None
    product_line = get_sem_product_line_for_table(table_name)
    source = get_sem_source(product_line)
    return {
        **source,
        'product_line': product_line,
        'editable_columns': set(get_sem_editable_columns(product_line, None)),
    }


def _get_product_line(table_name):
    if table_name in SEUK_TABLES:
        return SEUK_TABLES[table_name]['source_key']
    if table_name in SEIB_TABLES:
        return SEIB_TABLES[table_name]['source_key']
    if table_name in SEDA_TABLES:
        return get_seda_product_line(table_name)
    if _is_tse_table(table_name):
        return get_tse_product_line_for_table(table_name)
    if _is_siel_table(table_name):
        return get_siel_product_line_for_table(table_name)
    if _is_seg_table(table_name):
        return get_seg_product_line_for_table(table_name)
    if _is_sem_table(table_name):
        return get_sem_product_line_for_table(table_name)
    sea_context = _get_sea_edit_context(table_name)
    if sea_context:
        return sea_context['product_line']
    return 'tv' if table_name == 'tv_retail_com' else 'hhp'


def _select_seda_record(cursor, table_name, columns, row_id, inspection_date):
    source = SEDA_SOURCE_CONFIG[get_seda_product_line(table_name)]
    mapping = resolve_monitoring_date(inspection_date, 'SEDA', source['source_key'])
    cte, scope, params = seda_scope(
        source, mapping['source_date'], mapping['source_date'],
        'Casas Bahia' if columns[0] == 'recommendation_intent' else None,
    )
    fields = ', '.join('source.' + column for column in columns)
    cursor.execute(f'{cte} SELECT {fields} {scope} AND source.id = %s FOR UPDATE OF source',
                   [*params, row_id])


def _select_sea_record(
        cursor, source, column_name, row_id, inspection_date, *, include_batch=False):
    date_contract = resolve_monitoring_date(
        inspection_date, 'SEA', source['source_key']
    )
    table_name = source['table_name']
    date_column = source['date_column']
    if source['product_key'] == 'tv':
        costco_layer2.select_tv_edit_record(
            cursor, column_name, row_id, date_contract['source_date'], include_batch=include_batch,
        )
        return
    batch = 'NULL AS batch_id, ' if include_batch else ''
    select_columns = f'{column_name}, {batch}account_name, item'
    if table_name == 'public.ldy_dryer_retail':
        accounts = "('bestbuy', 'costco', 'homedepot', 'lowes')"
        day = costco_layer2.source_date_sql(date_column, 'source', product=source['product_key'])
        anchor_day = costco_layer2.source_date_sql(date_column, 'anchor', product=source['product_key'])
        cursor.execute(f"""SELECT {select_columns} FROM {table_name} source
            WHERE source.id = %s AND LOWER(TRIM(source.account_name)) IN {accounts}
              AND {day} = %s
              AND source.batch_id IS NOT DISTINCT FROM (
                  SELECT anchor.batch_id FROM {table_name} anchor
                  WHERE LOWER(TRIM(anchor.account_name)) = LOWER(TRIM(source.account_name)) AND {anchor_day} = %s
                  ORDER BY anchor.id DESC LIMIT 1)
            FOR UPDATE OF source""", (row_id, date_contract['source_date'], date_contract['source_date']))
        return
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {table_name} source
        WHERE source.id = %s
          AND ({appliance_source_date_sql('source.' + date_column, 'source.account_name')}) = %s
          AND {appliance_page_scope_sql('source')}
          AND source.batch_id = (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE ({appliance_source_date_sql('anchor.' + date_column, 'anchor.account_name')}) = %s
                AND LOWER(TRIM(anchor.account_name)) =
                    LOWER(TRIM(source.account_name))
                AND {appliance_page_scope_sql('anchor', anchor=True)}
              ORDER BY anchor.id DESC
              LIMIT 1
          )
    """, (
        row_id, date_contract['source_date'], date_contract['source_date'],
    ))


def _select_seib_record(cursor, source, select_columns, row_id, inspection_date):
    mapping = resolve_monitoring_date(inspection_date, 'SEIB', source['source_key'])
    day = mapping['source_date']
    if len(source['retailers']) > 1:
        cte, scope, params = seib_scope(source, day, day, None)
        columns = ', '.join('source.' + column.strip() for column in select_columns.split(','))
        cursor.execute(f'{cte} SELECT {columns} {scope} AND source.id = %s FOR UPDATE OF source',
                       [*params, row_id])
        return
    if day < str(SEIB_FIRST_SOURCE_DATE):
        return
    source_day = source_date_sql('source.crawl_datetime')
    anchor_day = source_date_sql('anchor.crawl_datetime')
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {source['table_name']} source
        WHERE source.id = %s AND {source_day} = %s
          AND LOWER(BTRIM(source.account_name)) = %s
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {source['table_name']} anchor
              WHERE {anchor_day} = %s
                AND LOWER(BTRIM(anchor.account_name)) = %s
              ORDER BY anchor.id DESC LIMIT 1
          )
        FOR UPDATE OF source
    """, (row_id, day, SEIB_RETAILER.casefold(), day, SEIB_RETAILER.casefold()))


def _select_seuk_record(cursor, source, select_columns, row_id, inspection_date):
    mapping = resolve_monitoring_date(inspection_date, 'SEUK', source['source_key'])
    cte, scope, params = seuk_services.record_scope(source, mapping['source_date'])
    columns = ', '.join('source.' + column.strip() for column in select_columns.split(','))
    cursor.execute(f'{cte} SELECT {columns} {scope} AND source.id = %s FOR UPDATE OF source',
                   [*params, row_id])


def _select_siel_record(
        cursor, source, select_columns, row_id, inspection_date):
    date_contract = resolve_monitoring_date(
        inspection_date, 'SIEL', source['source_key']
    )
    table_name = source['table_name']
    date_column = source['date_column']
    source_date = date_contract['source_date']
    params = [row_id, source_date, source_date, source_date, source_date]
    jiomart_filter = ''
    if source_date >= str(jiomart.START):
        ctes, jiomart_params = jiomart.scope_sql(table_name, source_date, source_date)
        jiomart_filter = f"""OR source.id IN (
                WITH {ctes}
                SELECT source.id {jiomart.LATEST_ROWS}
            )"""
        params.extend(jiomart_params)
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
          AND ((LOWER(BTRIM(source.account_name)) <> 'jiomart'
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
          )) {jiomart_filter})
    """, tuple(params))


def _valid_jiomart_crossfield_rule(cursor, product_line, rule_id, correction_type):
    from apps.dx.dx_layer3.cross_field.siel_services import load_active_siel_rules

    return correction_type == 'cross_field' and any(
        str(rule['rule_id']) == str(rule_id) and rule['rule_key'].startswith('jiomart_')
        for rule in load_active_siel_rules(cursor, product_line)
    )


def _select_sem_record(
        cursor, source, select_columns, row_id, inspection_date):
    from apps.common.sem_retail import sem_account_key_sql, sem_batch_order
    mapping = resolve_monitoring_date(
        inspection_date, SEM_COUNTRY, source['source_key']
    )
    table_name = source['table_name']
    source_date = mapping['source_date']
    source_day = (source_date_sql('source.crawl_datetime') if source['source_key'] == 'sem_ldy_dryer'
                  else 'LEFT(BTRIM(source.crawl_datetime), 10)')
    anchor_day = (source_date_sql('anchor.crawl_datetime') if source['source_key'] == 'sem_ldy_dryer'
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


def _select_seg_record(
        cursor, source, select_columns, row_id, inspection_date):
    from apps.dx.dx_layer3.cross_field.seg_sources import record_scope, country_scope
    mapping = resolve_monitoring_date(
        inspection_date, SEG_COUNTRY, source['source_key']
    )
    table_name = source['table_name']
    date_column = source['date_column']
    source_date = mapping['source_date']
    redirect_scope = (
        "AND (LOWER(BTRIM(CAST(source.account_name AS TEXT))) <> 'amazon' "
        "OR source.redirect IS NOT TRUE)"
        if source.get('has_redirect') else ''
    )
    anchor_redirect_scope = redirect_scope.replace('source.', 'anchor.')
    cursor.execute(f"""
        SELECT {select_columns}
        FROM {table_name} source
        WHERE source.id = %s
          AND LEFT(BTRIM(CAST(source.{date_column} AS TEXT)), 10) = %s
          AND {country_scope(source)}
          {record_scope(source, source_date)}
          {redirect_scope}
          AND source.batch_id IS NOT DISTINCT FROM (
              SELECT anchor.batch_id
              FROM {table_name} anchor
              WHERE LEFT(BTRIM(CAST(anchor.{date_column} AS TEXT)), 10) = %s
                AND LOWER(BTRIM(CAST(anchor.account_name AS TEXT))) =
                    LOWER(BTRIM(CAST(source.account_name AS TEXT)))
                {record_scope(source, source_date, 'anchor', anchor=True)}
                {anchor_redirect_scope}
              ORDER BY anchor.id DESC
              LIMIT 1
          )
    """, (row_id, source_date, SEG_COUNTRY, source_date))


def _validate_edit_target(table_name, column_name, *, allow_related_price=False, correction_type=None):
    """Validate dynamic SQL identifiers at the service boundary as well."""
    if table_name not in VALID_TABLES_UPDATE:
        return {'error': '허용되지 않는 테이블', 'status': 400}
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', str(column_name or '')):
        return {'error': '잘못된 컬럼명', 'status': 400}
    if _is_seib_tv_field_missing(table_name, correction_type):
        from apps.dx.dx_layer3.field_missing.sea_services import CARREFOUR_FIELD_MISSING_COLUMNS
        if column_name not in CARREFOUR_FIELD_MISSING_COLUMNS:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    elif table_name in SEIB_TABLES and column_name not in SEIB_CROSSFIELD_COLUMNS:
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    if table_name in SEUK_TABLES and column_name not in seuk_services.EDITABLE_COLUMNS:
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    if (table_name in SEDA_TABLES
            and column_name not in get_seda_crossfield_editable_columns(table_name)
            and not (allow_related_price and column_name in PRICE_EDITABLE_COLUMNS)):
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}
    return None


def _validate_tse_column(table_name, column_name, *, allow_related_price=False):
    if _is_tse_table(table_name):
        if allow_related_price and column_name in PRICE_EDITABLE_COLUMNS:
            return
        product_line = get_tse_product_line_for_table(table_name)
        validate_tse_editable_column(product_line, column_name)


def _validate_sem_column(table_name, column_name, *, allow_related_price=False):
    if _is_sem_table(table_name):
        if allow_related_price and column_name in PRICE_EDITABLE_COLUMNS:
            return
        if not validate_sem_editable_column:
            raise ValueError(f'{column_name} 컬럼은 수정할 수 없습니다')
        product_line = get_sem_product_line_for_table(table_name)
        validate_sem_editable_column(product_line, column_name, None)


def _check_retail_unique_key(
        cursor, table_name, row_id, column_name, new_value,
        batch_id, retailer, item_value):
    """Protect the source ``(account_name, batch_id, item)`` unique key."""
    if (
        not (_is_tse_table(table_name) or _is_sem_table(table_name))
        or column_name not in ('account_name', 'item')
    ):
        return None

    target_retailer = new_value if column_name == 'account_name' else retailer
    target_item = new_value if column_name == 'item' else item_value
    cursor.execute(f"""
        SELECT id
        FROM {table_name}
        WHERE account_name IS NOT DISTINCT FROM %s
          AND batch_id IS NOT DISTINCT FROM %s
          AND item IS NOT DISTINCT FROM %s
          AND id <> %s
        LIMIT 1
    """, (target_retailer, batch_id, target_item, row_id))
    if cursor.fetchone():
        return {
            'error': '동일 리테일러·배치·item 레코드가 이미 존재합니다',
            'status': 409,
        }
    return None


def update_cell_value(cursor, conn, table_name, row_id, column_name, new_value,
                      crawl_date, correction_type, username, memo, rule_id=None, *, commit: bool = True):
    """셀 값 수정"""
    if correction_type not in ('cross_field', 'field_missing'):
        return {'error': 'Invalid correction_type', 'status': 400}
    allow_related_price = correction_type == 'cross_field'
    invalid_target = _validate_edit_target(
        table_name, column_name, allow_related_price=allow_related_price, correction_type=correction_type,
    )
    if invalid_target:
        return invalid_target
    if table_name in SEUK_TABLES and correction_type != 'cross_field':
        return {'error': 'SEUK는 크로스필드 검수만 지원합니다', 'status': 403}
    product_line = _get_product_line(table_name)
    sea_context = _get_sea_edit_context(table_name)
    seib_context = _get_seib_edit_context(table_name)
    seuk_context = SEUK_TABLES.get(table_name)
    siel_context = _get_siel_edit_context(table_name)
    seg_context = _get_seg_edit_context(table_name)
    sem_context = _get_sem_edit_context(table_name)
    table_basename = str(table_name or '').strip().lower().split('.')[-1]
    retail_context = bool(
        table_name in SEDA_TABLES or _is_tse_table(table_name)
        or sea_context or seib_context or seuk_context or siel_context or seg_context or sem_context
        or table_basename in {'tv_retail_com', 'ref_retail_com', 'ldy_retail_com'}
    )
    if sea_context:
        table_name = sea_context['table_name']
    elif seuk_context:
        table_name = seuk_context['table_name']
    elif seib_context:
        table_name = seib_context['table_name']
    elif siel_context:
        table_name = siel_context['table_name']
    elif seg_context:
        table_name = seg_context['table_name']
    elif sem_context:
        table_name = sem_context['table_name']

    try:
        _validate_tse_column(
            table_name, column_name, allow_related_price=allow_related_price
        )
        _validate_sem_column(
            table_name, column_name, allow_related_price=allow_related_price
        )
    except ValueError as exc:
        return {'error': str(exc), 'status': 403}

    select_columns = (
        f"{column_name}, batch_id, account_name, item"
        if (_is_tse_table(table_name) or _is_sem_table(table_name)
            or seib_context or seuk_context
            or _is_seg_table(table_name))
        else f"{column_name}, NULL AS batch_id, account_name, item"
    )
    if table_name in SEDA_TABLES:
        _select_seda_record(cursor, table_name,
                            (column_name, 'batch_id', 'account_name', 'item'), row_id, crawl_date)
    elif _is_tse_table(table_name):
        cursor.execute(f"""
            SELECT {select_columns}
            FROM {table_name}
            WHERE id = %s
              AND country = 'TSE'
              AND LEFT(TRIM(crawl_datetime), 10) = %s
        """, (row_id, str(crawl_date)))
    elif sem_context:
        _select_sem_record(
            cursor, sem_context, select_columns, row_id, crawl_date
        )
    elif seuk_context:
        _select_seuk_record(cursor, seuk_context, select_columns, row_id, crawl_date)
    elif seib_context:
        _select_seib_record(cursor, seib_context, select_columns, row_id, crawl_date)
    elif sea_context:
        _select_sea_record(
            cursor, sea_context, column_name, row_id, crawl_date, include_batch=True,
        )
    elif siel_context:
        _select_siel_record(
            cursor, siel_context, select_columns, row_id, crawl_date
        )
    elif seg_context:
        _select_seg_record(
            cursor, seg_context, select_columns, row_id, crawl_date
        )
    else:
        cursor.execute(
            f"SELECT {select_columns} FROM {table_name} WHERE id = %s",
            (row_id,),
        )
    row = cursor.fetchone()
    if not row:
        return {'error': '해당 레코드가 없습니다', 'status': 404}

    old_value = row[0]
    batch_id = row[1]
    retailer = row[2]
    if sea_context and sea_context['product_key'] == 'tv' and not costco_layer2.is_costco(retailer):
        table_name = 'tv_retail_com'
    item_value = str(row[3]) if row[3] else ''
    seib_tv_missing = _is_seib_tv_field_missing(table_name, correction_type)
    carrefour_tv = seib_context and is_carrefour_tv(product_line, retailer)
    if seib_tv_missing and not _valid_carrefour_field_loss(
        cursor, crawl_date, retailer, item_value, column_name, rule_id, row_id,
    ):
        return {'error': '해당 리테일러의 누락필드 검증 대상이 아닙니다', 'status': 400}
    if seib_context and product_line == 'seib_tv' and correction_type == 'cross_field':
        from apps.dx.dx_layer3.cross_field.seib_services import load_active_rules
        if carrefour_tv or rule_id is not None:
            rules = load_active_rules(cursor, seib_context)
            matching = next((rule for rule in rules if str(rule['rule_id']) == str(rule_id)
                             and retailer.strip().casefold() == rule['retailers'][0].casefold()), None)
            if not matching:
                return {'error': '해당 리테일러의 검증 규칙이 아닙니다', 'status': 400}
            if carrefour_tv and column_name not in matching['select_fields'].split('|'):
                return {'error': '해당 규칙의 크로스필드 대상 컬럼이 아닙니다', 'status': 403}
    sem_tv_retailer = sem_tv_observation_retailer(product_line, retailer) if sem_context else None
    if (sem_tv_retailer and correction_type == 'field_missing'
            and (rule_id is not None or column_name not in field_missing_columns(product_line, retailer))):
        return {'error': '해당 리테일러의 누락필드 검증 대상이 아닙니다', 'status': 400}
    if (table_name == 'public.ldy_dryer_retail' or costco_layer2.is_costco(retailer)) and correction_type == 'cross_field' and column_name not in (*costco_layer2.METRICS, *costco_layer2.PRICES):
        return {'error': '이 크로스필드는 평가·가격 컬럼만 수정할 수 있습니다', 'status': 403}

    if table_name == 'public.ldy_dryer_retail' and correction_type == 'cross_field':
        editable_cols = (*costco_layer2.METRICS, *costco_layer2.PRICES)
    elif seuk_context:
        editable_cols = seuk_services.editable_columns(retailer)
    elif seib_context:
        from apps.dx.dx_layer3.cross_field.seib_services import editable_columns
        editable_cols = (column_name,) if seib_tv_missing else (
            editable_columns(retailer) if correction_type == 'cross_field' else ()
        )
    elif table_name in SEDA_TABLES:
        editable_cols = get_seda_crossfield_editable_columns(product_line, retailer)
    elif sem_context:
        editable_cols = get_sem_editable_columns(product_line, retailer)
    elif siel_context:
        editable_cols = get_siel_crossfield_editable_columns(
            product_line, retailer
        )
    elif seg_context:
        editable_cols = get_seg_crossfield_editable_columns(
            product_line, retailer
        )
    else:
        editable_cols = get_editable_columns(product_line, retailer)
    if sea_context and correction_type == 'field_missing':
        editable_cols = list(dict.fromkeys(
            editable_cols + get_sea_field_missing_editable_columns(product_line, retailer)
        ))
    if retail_context and correction_type == 'cross_field':
        editable_cols = set(editable_cols) | PRICE_EDITABLE_COLUMNS
        if sem_context:
            editable_cols &= set(get_sem_editable_columns(product_line, retailer))
    if column_name not in editable_cols:
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}

    if (siel_context and display_siel_retailer(retailer) == jiomart.RETAILER
            and not _valid_jiomart_crossfield_rule(cursor, product_line, rule_id, correction_type)):
        return {'error': 'Jiomart의 활성 크로스필드 검증 규칙이 아닙니다', 'status': 400}

    if seuk_context and new_tv_retailer('SEUK', seuk_context['category'], retailer):
        rules = seuk_services.load_active_rules(cursor, seuk_context)
        if not any(str(rule['rule_id']) == str(rule_id)
                   and seuk_retailer_key(retailer) == seuk_retailer_key(rule['retailers'][0])
                   for rule in rules):
            return {'error': '해당 리테일러의 검증 규칙이 아닙니다', 'status': 400}
    if sem_context and correction_type == 'cross_field' and (sem_tv_retailer or rule_id is not None):
        rule_id = sem_services.resolve_edit_rule(cursor, sem_context, sem_tv_retailer or retailer, rule_id, column_name)
        if rule_id is None:
            return {'error': '해당 리테일러의 검증 규칙이 아닙니다', 'status': 400}

    old_str = str(old_value) if old_value is not None else ''
    new_str = str(new_value) if new_value is not None else ''
    if old_str == new_str:
        return {'success': True, 'message': '변경 없음'}

    conflict = _check_retail_unique_key(
        cursor, table_name, row_id, column_name, new_value,
        batch_id, retailer, item_value,
    )
    if conflict:
        return conflict

    update_value = new_value if new_value != '' else None
    try:
        cursor.execute(
            f"UPDATE {table_name} SET {column_name} = %s WHERE id = %s",
            (update_value, row_id)
        )

        now = datetime.now()
        cursor.execute("""
            INSERT INTO monitoring_corrections
                (layer, correction_type, table_name, record_id, column_name,
                 old_value, new_value, crawl_date, created_id, created_at, status, memo, retailer, item, rule_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            3, correction_type, table_name, row_id, column_name,
            str(old_value) if old_value is not None else None,
            str(new_value) if new_value is not None else None,
            crawl_date, username, now, 'corrected', memo, sem_tv_retailer or retailer, item_value or None, rule_id
        ))

        if commit: conn.commit()
    except Exception:
        if commit: conn.rollback()
        raise
    return {'success': True, 'old_value': old_str, 'new_value': new_str}


def save_review(cursor, conn, table_name, record_id, column_name,
                status, memo, reason, crawl_date, correction_type, username, rule_id=None, *, commit: bool = True):
    """크로스필드/누락필드 정상 처리"""
    if correction_type not in ('cross_field', 'field_missing'):
        return {'error': 'Invalid correction_type', 'status': 400}
    invalid_target = _validate_edit_target(table_name, column_name, correction_type=correction_type)
    if invalid_target:
        return invalid_target
    if table_name in SEUK_TABLES:
        if correction_type != 'cross_field':
            return {'error': 'SEUK는 크로스필드 검수만 지원합니다', 'status': 403}
        rules = seuk_services.load_active_rules(cursor, SEUK_TABLES[table_name])
        if not any(str(rule['rule_id']) == str(rule_id) for rule in rules):
            return {'error': '해당 제품군의 활성 검증 규칙이 아닙니다', 'status': 400}
    seib_tv_missing = _is_seib_tv_field_missing(table_name, correction_type)
    if table_name in SEIB_TABLES and len(SEIB_TABLES[table_name]['retailers']) > 1 and not seib_tv_missing:
        from apps.dx.dx_layer3.cross_field.seib_services import load_active_rules
        rules = load_active_rules(cursor, SEIB_TABLES[table_name])
        if not any(str(rule['rule_id']) == str(rule_id) for rule in rules):
            return {'error': '해당 제품군의 활성 검증 규칙이 아닙니다', 'status': 400}
    product_line = _get_product_line(table_name)
    sea_context = _get_sea_edit_context(table_name)
    seib_context = _get_seib_edit_context(table_name)
    seuk_context = SEUK_TABLES.get(table_name)
    siel_context = _get_siel_edit_context(table_name)
    seg_context = _get_seg_edit_context(table_name)
    sem_context = _get_sem_edit_context(table_name)
    if sea_context:
        table_name = sea_context['table_name']
    elif seuk_context:
        table_name = seuk_context['table_name']
    elif seib_context:
        table_name = seib_context['table_name']
    elif siel_context:
        table_name = siel_context['table_name']
    elif seg_context:
        table_name = seg_context['table_name']
    elif sem_context:
        table_name = sem_context['table_name']
    try:
        _validate_tse_column(table_name, column_name)
        rank_review = (product_line == 'sem_tv' and correction_type == 'cross_field'
                       and column_name in ('main_rank', 'bsr_rank'))
        if not rank_review:
            _validate_sem_column(table_name, column_name)
    except ValueError as exc:
        return {'error': str(exc), 'status': 403}

    if table_name in SEDA_TABLES:
        _select_seda_record(cursor, table_name,
                            (column_name, 'account_name', 'item'), record_id, crawl_date)
    elif _is_tse_table(table_name):
        cursor.execute(f"""
            SELECT {column_name}, account_name, item
            FROM {table_name}
            WHERE id = %s
              AND country = 'TSE'
              AND LEFT(TRIM(crawl_datetime), 10) = %s
        """, (record_id, str(crawl_date)))
    elif sem_context:
        _select_sem_record(
            cursor, sem_context,
            f'{column_name}, account_name, item', record_id, crawl_date,
        )
    elif seuk_context:
        _select_seuk_record(cursor, seuk_context,
                            f'{column_name}, account_name, item', record_id, crawl_date)
    elif seib_context:
        _select_seib_record(cursor, seib_context,
                            f'{column_name}, account_name, item', record_id, crawl_date)
    elif sea_context:
        _select_sea_record(cursor, sea_context, column_name, record_id, crawl_date)
    elif siel_context:
        _select_siel_record(
            cursor, siel_context,
            f'{column_name}, account_name, item', record_id, crawl_date,
        )
    elif seg_context:
        _select_seg_record(
            cursor, seg_context,
            f'{column_name}, account_name, item', record_id, crawl_date,
        )
    else:
        cursor.execute(
            f"SELECT {column_name}, account_name, item FROM {table_name} WHERE id = %s",
            (record_id,)
        )
    row = cursor.fetchone()
    if not row:
        return {'error': '해당 레코드가 없습니다', 'status': 404}

    old_value = row[0]
    retailer = row[1]
    if sea_context and sea_context['product_key'] == 'tv' and not costco_layer2.is_costco(retailer):
        table_name = 'tv_retail_com'
    item_value = str(row[2]) if row[2] else None
    carrefour_tv = seib_context and is_carrefour_tv(product_line, retailer)
    if seib_tv_missing and not _valid_carrefour_field_loss(
        cursor, crawl_date, retailer, item_value, column_name, rule_id, record_id,
    ):
        return {'error': '해당 리테일러의 누락필드 검증 대상이 아닙니다', 'status': 400}
    sem_tv_retailer = sem_tv_observation_retailer(product_line, retailer) if sem_context else None
    if (sem_tv_retailer and correction_type == 'field_missing'
            and (rule_id is not None or column_name not in field_missing_columns(product_line, retailer))):
        return {'error': '해당 리테일러의 누락필드 검증 대상이 아닙니다', 'status': 400}
    if seuk_context or (seib_context and len(seib_context['retailers']) > 1 and not seib_tv_missing):
        matching = next((r for r in rules if str(r['rule_id']) == str(rule_id)), None)
        if not matching or str(retailer).strip().casefold() not in {r.casefold() for r in matching['retailers']}:
            return {'error': '해당 리테일러의 검증 규칙이 아닙니다', 'status': 400}
        if seuk_context and column_name not in seuk_services.editable_columns(retailer):
            return {'error': '해당 리테일러의 크로스필드 대상 컬럼이 아닙니다', 'status': 403}
        if seib_context:
            from apps.dx.dx_layer3.cross_field.seib_services import editable_columns
            allowed_columns = matching['select_fields'].split('|') if carrefour_tv else editable_columns(retailer)
            if column_name not in allowed_columns:
                return {'error': '해당 리테일러의 크로스필드 대상 컬럼이 아닙니다', 'status': 403}
    if (table_name == 'public.ldy_dryer_retail' or costco_layer2.is_costco(retailer)) and correction_type == 'cross_field' and column_name not in (*costco_layer2.METRICS, *costco_layer2.PRICES):
        return {'error': '이 크로스필드는 평가·가격 컬럼만 검수할 수 있습니다', 'status': 403}

    if table_name in SEDA_TABLES and column_name not in get_seda_crossfield_editable_columns(product_line, retailer):
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}

    if seib_context and not seib_tv_missing and (correction_type != 'cross_field' or column_name not in SEIB_CROSSFIELD_COLUMNS):
        return {'error': f'{column_name} 컬럼은 정상 확인할 수 없습니다', 'status': 403}

    if _is_tse_table(table_name):
        editable_cols = get_editable_columns(product_line, retailer)
        if column_name not in editable_cols:
            return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}

    if sem_context and correction_type == 'cross_field' and (sem_tv_retailer or rule_id is not None):
        rule_id = sem_services.resolve_edit_rule(cursor, sem_context, sem_tv_retailer or retailer, rule_id, column_name)
        if rule_id is None:
            return {'error': '해당 리테일러의 검증 규칙이 아닙니다', 'status': 400}
    if (sem_context and not (sem_tv_retailer and rank_review)
            and column_name not in get_sem_editable_columns(product_line, retailer)):
        return {'error': f'{column_name} 컬럼은 수정할 수 없습니다', 'status': 403}

    if siel_context:
        is_crossfield_confirmation = (
            status == 'normal' and correction_type == 'cross_field'
        )
        if display_siel_retailer(retailer) == jiomart.RETAILER:
            if column_name not in get_siel_crossfield_editable_columns(product_line, retailer):
                return {'error': f'{column_name} 컬럼은 정상 확인할 수 없습니다', 'status': 403}
            if not _valid_jiomart_crossfield_rule(cursor, product_line, rule_id, correction_type):
                return {'error': 'Jiomart의 활성 크로스필드 검증 규칙이 아닙니다', 'status': 400}
        elif is_crossfield_confirmation:
            if column_name not in SIEL_CROSSFIELD_REVIEW_COLUMNS:
                return {
                    'error': f'{column_name} 컬럼은 정상 확인할 수 없습니다',
                    'status': 403,
                }
        else:
            editable_cols = get_editable_columns(product_line, retailer)
            if column_name not in editable_cols:
                return {
                    'error': f'{column_name} 컬럼은 수정할 수 없습니다',
                    'status': 403,
                }

    if seg_context:
        is_crossfield_confirmation = (
            status == 'normal' and correction_type == 'cross_field'
        )
        if is_crossfield_confirmation:
            if column_name not in SEG_CROSSFIELD_REVIEW_COLUMNS:
                return {
                    'error': f'{column_name} 컬럼은 정상 확인할 수 없습니다',
                    'status': 403,
                }
        else:
            editable_cols = get_seg_crossfield_editable_columns(
                product_line, retailer
            )
            if column_name not in editable_cols:
                return {
                    'error': f'{column_name} 컬럼은 수정할 수 없습니다',
                    'status': 403,
                }

    # The same cell can be reviewed separately for different rules.
    review_scope = ''
    review_params = [table_name, record_id, column_name, correction_type, str(crawl_date)]
    if ((carrefour_tv and correction_type == 'cross_field')
            or (seuk_context and new_tv_retailer('SEUK', seuk_context['category'], retailer))
            or (siel_context and display_siel_retailer(retailer) == jiomart.RETAILER)
            or (sem_context and correction_type == 'cross_field' and rule_id is not None)):
        review_scope = 'AND layer = 3 AND rule_id = %s'
        review_params.append(rule_id)
    elif seib_tv_missing:
        review_scope = 'AND layer = 3 AND rule_id IS NULL'
    cursor.execute(f"""
        SELECT id FROM monitoring_corrections
        WHERE table_name = %s AND record_id = %s AND column_name = %s
          AND correction_type = %s AND status = 'normal' AND crawl_date = %s
          {review_scope}
    """, tuple(review_params))
    if cursor.fetchone():
        return {'error': '이미 정상처리된 항목입니다', 'status': 400}

    try:
        now = datetime.now()
        cursor.execute("""
            INSERT INTO monitoring_corrections
                (layer, correction_type, table_name, record_id, column_name,
                 old_value, new_value, crawl_date, created_id, created_at, status, memo, reason, retailer, item, rule_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            3, correction_type, table_name, record_id, column_name,
            str(old_value) if old_value is not None else None,
            None,
            crawl_date, username, now, status, memo or None,
            reason or None, sem_tv_retailer or retailer or None, item_value, rule_id
        ))

        if commit: conn.commit()
    except Exception:
        if commit: conn.rollback()
        raise
    return {'success': True, 'status': status}


def get_review_reasons(check_type):
    """정상 처리 이유 목록"""
    from apps.common.constants import get_reasons
    reasons = [{'text': r} for r in get_reasons(check_type)]
    return {'success': True, 'reasons': reasons}
