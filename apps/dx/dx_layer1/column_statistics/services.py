"""Source-date aggregation with the existing column-count collection scope."""
from contextlib import nullcontext
from datetime import date, timedelta
from hashlib import sha256
import json

from apps.common.db import dx_connection
from apps.common.dryer_onboarding import config as dryer_config
from apps.common.sem_retail import SEM_SOURCE_CONFIG, SEM_TV_OBSERVATION_RETAILERS, sem_tv_observation_retailer
from apps.common.seib_retail import ECI_APPLIANCE_PREVIEW_FROM, SEIB_MONITORING_SOURCES, is_carrefour_tv, is_eci_appliance_preview
from apps.dx.dx_layer1.seuk_retail.sources import SEUK_SOURCE_CONFIG, new_tv_retailer
from apps.common.sem_retail import get_sem_table_columns, sem_batch_order
from apps.dx.dx_layer4.collection_status.email_registry import EMAIL_REPORT_SOURCES
from apps.dx.dx_layer4.collection_status.email_registry import _retailer, _source
from apps.dx.dx_layer1.seg_retail.sources import EXPERT_COLUMNS, DRYER_COLUMNS
from apps.dx.dx_layer1.retail import costco
from apps.dx.dx_layer1.siel_retail import jiomart
from apps.dx.dx_layer4.collection_status.email_services import (
    _configured_retailers, _present, _retailer_condition, _retailer_params,
)

from .dates import active_from, day_range_sql, day_sql

FIRST_COLUMNS = (
    'item', 'sku', 'retailer_sku_name', 'count_of_reviews', 'star_rating',
    'count_of_star_ratings', 'final_sku_price', 'original_sku_price', 'savings',
)
SAMPLE_PAGE_SIZE = 500


class ComparisonSnapshotChanged(Exception):
    pass


EXCLUDED_COLUMNS = frozenset((
    'main_rank', 'bsr_rank', 'main', 'bsr', 'id', 'country', 'account_name',
    'calendar_week', 'crawl_datetime', 'crawl_strdatetime', 'batch_id', 'page_type',
))


def ordered_columns(columns):
    available = set(columns) - EXCLUDED_COLUMNS
    return [c for c in FIRST_COLUMNS if c in available] + sorted(available - set(FIRST_COLUMNS))


def catalog():
    return [{'country': s['country'], 'product': s['product'],
             'retailers': [r['name'] for r in s['retailers']]}
            for s in _sources()]


def _sources():
    yield _source('sem_ldy_dryer', 'SEM', 'LDY_DRYER',
                  'dx_sem.dx_sem_ldy_dryer_retail_com', 'crawl_datetime', 'text',
                  tuple(_retailer(r) for r in SEM_SOURCE_CONFIG['sem_ldy_dryer']['retailers']), has_page_type=False,
                  collection_scope='all')
    for key, config in SEIB_MONITORING_SOURCES.items():
        yield _source(key, 'SEIB', config['category'], config['table_name'], 'crawl_datetime', 'text',
                      tuple(_retailer(r) for r in config['retailers']), has_page_type=False, collection_scope='all')
    for key, config in SEUK_SOURCE_CONFIG.items():
        yield _source(key, 'SEUK', config['category'], config['table_name'], 'crawl_datetime', 'text',
                      tuple(_retailer(r) for r in config['retailers']), has_page_type=False, collection_scope='all')
    # Layer 1 onboarding must not enable unrequested Layer 4 reports.
    for source in EMAIL_REPORT_SOURCES:
        if source['country'] == 'SIEL':
            yield {**source, 'retailers': (*source['retailers'], _retailer(jiomart.RETAILER))}
        elif source['key'] == 'sem_tv':
            yield {**source, 'retailers': (*source['retailers'], *map(_retailer, SEM_TV_OBSERVATION_RETAILERS))}
        elif source['country'] == 'SEA':
            yield {**source, 'retailers': (*source['retailers'], _retailer('Costco'))}
            if source['product'] == 'LDY':
                yield _source('sea_ldy_dryer', 'SEA', 'LDY_DRYER',
                              'public.ldy_dryer_retail', 'crawl_datetime', 'text',
                              (_retailer('Bestbuy'), _retailer('Lowes'), _retailer('Costco'), _retailer('HomeDepot')), has_page_type=False, collection_scope='all')
        elif source['country'] == 'SEG':
            yield {**source, 'retailers': (*source['retailers'], _retailer('Expert'))}
            if source['product'] == 'LDY':
                yield _source(
                    'seg_ldy_dryer', 'SEG', 'LDY_DRYER',
                    'dx_seg.dx_seg_ldy_dryer_retail', 'crawl_datetime', 'text',
                    (_retailer('Mediamarkt'), _retailer('Expert'), _retailer('OTTO')), has_page_type=False, collection_scope='all',
                )
        else:
            yield source


def select_source(country, product, retailer):
    for source in _sources():
        if source['country'] == country and source['product'] == product:
            if any(r['name'] == retailer for r in source['retailers']):
                return source
    raise ValueError('Invalid collection selection')


def query_spec(source, retailer, columns, start, end, *, sample_field=None):
    """Only registry/configuration identifiers enter SQL; filter values are bound."""
    if jiomart.matches(source['country'], source['product'], retailer['name']):
        ctes, params = jiomart.scope_sql(source['table_name'], start, end,
                                        include_preview=jiomart.preview(end))
        if sample_field:
            return _sample_query(source, sample_field, ctes, jiomart.LATEST_ROWS, 'source.source_day'), [*params, str(start), str(end)]
        counts = ', '.join(f'COUNT(*) FILTER (WHERE {_present(column)}) AS "{column}"' for column in columns)
        return (f'WITH {ctes} SELECT source.source_day, COUNT(*) AS total, {counts}, '
                f'{_batch_ids(source)} '
                f'{jiomart.LATEST_ROWS} GROUP BY source.source_day ORDER BY source.source_day'), params
    home_depot = source['key'] in ('sea_ref', 'sea_ldy') and retailer['name'] == 'HomeDepot'
    is_costco = source['country'] == 'SEA' and retailer['name'] == 'Costco'
    is_expert = source['country'] == 'SEG' and retailer['name'] == 'Expert'
    onboarding = dryer_config(source['country'], source['product'], retailer['name'])
    launch = onboarding['preview_from'] if onboarding else active_from(source, retailer['name'])
    if source['country'] == 'SEIB' and is_eci_appliance_preview(source['product'], retailer['name'], end):
        launch = ECI_APPLIANCE_PREVIEW_FROM
    if launch:
        start = max(start, launch)
    day = day_sql(source)
    clauses = [_retailer_condition(source, retailer), day_range_sql(source)]
    params = _retailer_params(retailer) + [str(start), str(end)]
    if (sem_tv_observation_retailer(source['key'], retailer['name'])
            or (source['country'] == 'SEIB' and is_carrefour_tv(source['product'], retailer['name']))):
        clauses.append("NULLIF(BTRIM(source.batch_id), '') IS NOT NULL")
    if retailer.get('exclude_redirect'):
        clauses.append('COALESCE(source.redirect, FALSE) IS NOT TRUE')
    if home_depot:
        clauses.append(f"({day}) >= '2026-09-20'")
    main_scope = source['has_page_type'] and source['collection_scope'] == 'main' and not (home_depot or is_costco or is_expert)
    ctes = [f"scoped AS (SELECT source.*, ({day}) AS stats_day FROM {source['table_name']} source WHERE {' AND '.join(clauses)})"]
    master_sku = source['key'] == 'sea_tv' and 'sku' in columns and not is_costco
    if master_sku:
        # Uncorrelated membership subqueries can be hashed once. A correlated
        # EXISTS in the aggregate rescans the master for every collected row.
        ctes.append("sku_keys AS MATERIALIZED (SELECT item, "
                    "LOWER(BTRIM(CAST(account_name AS TEXT))) AS account_name "
                    "FROM public.tv_item_mst WHERE sku IS NOT NULL "
                    "AND BTRIM(CAST(sku AS TEXT)) <> '')")
    join = ''
    if source['latest_batch'] or is_costco:
        anchor = _retailer_condition(source, retailer, include_unassigned=False)
        params += _retailer_params(retailer)
        if main_scope:
            anchor += " AND LOWER(BTRIM(CAST(source.page_type AS TEXT))) = 'main'"
        order = sem_batch_order(source['key'], retailer['name'], 'source') if source['key'] == 'sem_ldy_dryer' else f"{source['id_column']} DESC"
        ctes.append(f"latest AS (SELECT DISTINCT ON (stats_day) stats_day, {source['batch_column']} AS chosen_batch FROM scoped source WHERE {anchor} ORDER BY stats_day, {order})")
        join = f" JOIN latest ON latest.stats_day = source.stats_day AND source.{source['batch_column']} IS NOT DISTINCT FROM latest.chosen_batch"
    expressions = []
    for column in columns:
        present = _present(column)
        if master_sku and column == 'sku':
            account = 'LOWER(BTRIM(CAST(source.account_name AS TEXT)))'
            # Preserve IS NOT DISTINCT FROM item semantics, including NULL item,
            # and ordinary equality for accounts. IN never multiplies rows.
            present = (f"CASE WHEN source.item IS NULL THEN {account} IN "
                       "(SELECT account_name FROM sku_keys WHERE item IS NULL) "
                       f"ELSE (source.item, {account}) IN "
                       "(SELECT item, account_name FROM sku_keys WHERE item IS NOT NULL) END")
        expressions.append(f'COUNT(*) FILTER (WHERE {present}) AS "{column}"')
    where = " WHERE LOWER(BTRIM(CAST(source.page_type AS TEXT))) IN ('main', 'bsr')" if main_scope else ''
    if sample_field:
        anchor = _retailer_condition(source, retailer, include_unassigned=False)
        return _sample_query(source, sample_field, ', '.join(ctes),
                             f'FROM scoped source{join}{where}' + (' AND ' if where else ' WHERE ') + anchor,
                             'source.stats_day'), [*params, *_retailer_params(retailer), str(start), str(end)]
    sql = (f"WITH {', '.join(ctes)} SELECT source.stats_day, COUNT(*) AS total, "
           f"{', '.join(expressions)}, {_batch_ids(source)} FROM scoped source{join}{where} "
           "GROUP BY source.stats_day ORDER BY source.stats_day")
    return sql, params


def _batch_ids(source):
    batch = f"NULLIF(BTRIM(CAST(source.{source['batch_column']} AS TEXT)), '')"
    return f"ARRAY_AGG(DISTINCT {batch}) FILTER (WHERE {batch} IS NOT NULL) AS review_batch_ids"


def _sample_query(source, field, ctes, scope, data_day):
    # Access optional projections through JSON so a source lacking a URL or
    # price column remains observable without inventing a value.
    return (f"WITH {ctes}, samples AS (SELECT {data_day} AS data_day, source.{source['id_column']} AS record_id, "
            f"CAST(source.{source['batch_column']} AS TEXT) AS batch_id, to_jsonb(source)->>'item' AS item, "
            "to_jsonb(source)->>'product_url' AS product_url, "
            "to_jsonb(source)->>'original_sku_price' AS original_price, "
            "to_jsonb(source)->>'final_sku_price' AS final_price, "
            "COALESCE(to_jsonb(source)->>'item_option', to_jsonb(source)->>'option') AS item_option, "
            "to_jsonb(source)->>'offer' AS offer, to_jsonb(source)->>'seller_id' AS seller_id, "
            "to_jsonb(source)->>'sku' AS sku, "
            f"to_jsonb(source)->'{field}' AS value, {_present(field)} AS present "
            f"{scope}), selected AS MATERIALIZED ("
            "SELECT * FROM samples WHERE CAST(data_day AS TEXT) IN (%s, %s)), "
            "summary AS (SELECT data_day, COUNT(*) AS total, COUNT(DISTINCT record_id) AS unique_ids, "
            "md5(string_agg(md5(to_jsonb(selected)::text), '' ORDER BY record_id)) AS fingerprint "
            "FROM selected GROUP BY data_day), "
            "ranked AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY data_day ORDER BY record_id) AS rn FROM selected) "
            "SELECT summary.data_day, ranked.record_id, ranked.batch_id, ranked.item, ranked.product_url, "
            "ranked.original_price, ranked.final_price, ranked.item_option, ranked.offer, ranked.seller_id, "
            "ranked.sku, ranked.value, ranked.present, summary.total, summary.unique_ids, summary.fingerprint "
            "FROM summary LEFT JOIN ranked ON summary.data_day = ranked.data_day AND ranked.rn > %s AND ranked.rn <= %s "
            "ORDER BY summary.data_day, ranked.record_id")


def comparison_rows(country, product, retailer_name, field, target, *, cursor=None, offset=0, snapshot=None):
    from .comparison import BASELINE_DAYS, attach_comparisons

    if not isinstance(field, str) or not field or not field.isascii() or not field.replace('_', '').isalnum():
        raise ValueError('Invalid collection field')
    if offset < 0 or offset > (2**63 - 1) - SAMPLE_PAGE_SIZE or offset % SAMPLE_PAGE_SIZE:
        raise ValueError('Invalid comparison offset')
    if bool(offset) != bool(snapshot):
        raise ValueError('Comparison offset and snapshot must be supplied together')
    source = select_source(country, product, retailer_name)
    retailer = next(row for row in source['retailers'] if row['name'] == retailer_name)
    with (dx_connection() if cursor is None else nullcontext((None, cursor))) as (connection, cursor):
        if connection is not None:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        counts = attach_comparisons(daily_counts(country, product, retailer_name, target, BASELINE_DAYS + 1,
                                                cursor=cursor), target)
        if field not in counts['columns'] or (field == 'sku' and counts['sku_from_master']):
            raise ValueError('Field has no directly comparable collection rows')
        completed = counts['completion']
        prior = next((row['date'] for row in reversed(counts['daily'][:-1])
                      if row['total'] > 0 and completed.get(row['date'])), None)
        scope = {'country': country, 'product': product, 'retailer': retailer_name, 'field': field,
                 'data_date': target.isoformat(), 'previous_date': prior}
        rows = {'previous': [], 'current': []}
        totals = dict.fromkeys(rows, 0)
        fingerprints = dict.fromkeys(rows)
        if completed.get(scope['data_date']) and counts['daily'][-1]['total'] > 0:
            sql, params = query_spec(source, retailer, [field], date.fromisoformat(prior) if prior else target,
                                     target, sample_field=field)
            cursor.execute(sql, [*params, offset, offset + SAMPLE_PAGE_SIZE])
            columns = ('record_id', 'batch_id', 'item', 'product_url', 'original_price', 'final_price',
                       'item_option', 'offer', 'seller_id', 'sku', 'value', 'present')
            for record in cursor.fetchall():
                row = list(record.values()) if isinstance(record, dict) else record
                day, record_id, *_, total, unique_ids, fingerprint = row
                if total != unique_ids or str(day) not in (prior, scope['data_date']):
                    raise ComparisonSnapshotChanged
                key = 'previous' if str(day) == prior else 'current'
                totals[key], fingerprints[key] = total, fingerprint
                if record_id is not None:
                    rows[key].append(dict(zip(columns, row[1:-3])))

        identity = json.dumps([scope, totals, fingerprints], sort_keys=True).encode('utf-8')
        version = sha256(identity).hexdigest()
        if snapshot is not None and snapshot != version:
            raise ComparisonSnapshotChanged
        for key, total in totals.items():
            if len(rows[key]) != min(SAMPLE_PAGE_SIZE, max(0, total - offset)):
                raise ComparisonSnapshotChanged
        largest = max(totals.values())
        if offset and offset >= largest:
            raise ValueError('Comparison offset has no rows')
        end = offset + SAMPLE_PAGE_SIZE
        next_offset = None
        if not totals['current'] or (prior and not totals['previous']):
            status = 'missing_batch'
        elif end < largest:
            status, next_offset = 'paged', end
        else:
            status = 'complete' if prior else 'current_only'
        return {**scope, **rows, 'status': status, 'offset': offset, 'next_offset': next_offset,
                'page_size': SAMPLE_PAGE_SIZE, 'snapshot': version, 'totals': totals}


def daily_counts(country, product, retailer_name, end, days, *, cursor=None):
    source = select_source(country, product, retailer_name)
    start = end - timedelta(days=days - 1)
    is_jiomart = jiomart.matches(country, product, retailer_name)
    with (dx_connection() if cursor is None else nullcontext((None, cursor))) as (_, cursor):
        cursor.execute("SET LOCAL statement_timeout = '20s'")
        # A selection must not fail because an unrelated retailer lacks settings.
        selected = {**source, 'retailers': tuple(r for r in source['retailers'] if r['name'] == retailer_name)}
        retailers = ([{**selected['retailers'][0], 'columns': (*jiomart.METADATA_COLUMNS, *jiomart.PRODUCT_COLUMNS[product])}]
                     if is_jiomart else
                     [{**selected['retailers'][0], 'columns': SEIB_MONITORING_SOURCES[source['key']]['columns']}]
                     if country == 'SEIB' else
                     [{**selected['retailers'][0], 'columns': SEUK_SOURCE_CONFIG[source['key']]['columns']}]
                     if country == 'SEUK' else
                     [{**selected['retailers'][0], 'columns': get_sem_table_columns(source['key'])}]
                     if (sem_tv_observation_retailer(source['key'], retailer_name) or
                         (country == 'SEM' and product == 'LDY_DRYER' and retailer_name in ('Coppel', 'Liverpool'))) else
                     [{**selected['retailers'][0], 'columns': DRYER_COLUMNS}]
                     if country == 'SEG' and product == 'LDY_DRYER' else
                     [{**selected['retailers'][0], 'columns': EXPERT_COLUMNS[product]}]
                     if country == 'SEG' and retailer_name == 'Expert' else
                     [{**selected['retailers'][0],
                       'columns': costco.COLUMNS[product.lower()]}]
                     if country == 'SEA' and (retailer_name == 'Costco' or product == 'LDY_DRYER')
                     else _configured_retailers(cursor, selected))
        if not retailers:
            raise ValueError('No configured collection fields')
        retailer = retailers[0]
        columns = ordered_columns(retailer['columns'])
        if new_tv_retailer(country, product, retailer_name):
            columns.append('is_redirect')
        if country == 'SEG' and retailer_name == 'Expert':
            # Expert intentionally loads savings as NULL; do not compare its collection count.
            columns = [column for column in columns if column != 'savings']
        sql, params = query_spec(source, retailer, columns, start, end)
        cursor.execute(sql, params)
        records = cursor.fetchall()
    by_day = {}
    for record in records:
        values = list(record.values()) if isinstance(record, dict) else record
        by_day[str(values[0])] = {'total': int(values[1]),
                                'counts': {c: int(v) for c, v in zip(columns, values[2:])}}
        if len(values) > len(columns) + 2:
            by_day[str(values[0])]['batch_ids'] = sorted(values[-1] or [])
    dates = [str(start + timedelta(days=i)) for i in range(days)]
    return {'country': country, 'product': product, 'retailer': retailer_name,
            'active_from': str(active_from(source, retailer_name)) if active_from(source, retailer_name) else None,
            'columns': columns, 'dates': dates,
            'daily': [{'date': day, **by_day.get(day, {'total': 0, 'counts': {c: 0 for c in columns}})} for day in dates],
            'sku_from_master': source['key'] == 'sea_tv' and retailer_name != 'Costco'}
