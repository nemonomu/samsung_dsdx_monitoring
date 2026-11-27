"""Read-only queries for Layer 1 SEM retailer monitoring."""

from collections.abc import Mapping

from apps.common.sem_retail import (
    SEM_TV_OBSERVATION_RETAILERS, get_sem_source, sem_account_key_sql, sem_batch_order, sem_start_date,
)
from apps.common.dryer_onboarding import config as dryer_config, OPERATIONAL_FROM
from apps.common.source_dates import source_date_sql


def _rows(cursor):
    columns = [description[0] for description in cursor.description]
    return [
        dict(row) if isinstance(row, Mapping) else dict(zip(columns, row))
        for row in cursor.fetchall()
    ]


def get_latest_batch_counts(cursor, product_line, retailer, target_date):
    source = get_sem_source(product_line)
    launch = sem_start_date(product_line, retailer)
    if launch and str(target_date)[:10] < str(launch):
        return None
    table_name = source['table_name']
    day = source_date_sql('crawl_datetime') if product_line == 'sem_ldy_dryer' else 'LEFT(BTRIM(crawl_datetime), 10)'
    source_day = source_date_sql('source.crawl_datetime') if product_line == 'sem_ldy_dryer' else 'LEFT(BTRIM(source.crawl_datetime), 10)'
    cursor.execute(f"""
        WITH latest_batch AS (
            SELECT batch_id
            FROM {table_name}
            WHERE {day} = %s
              AND LOWER(BTRIM(account_name)) = LOWER(%s)
            ORDER BY {sem_batch_order(product_line, retailer)}
            LIMIT 1
        )
        SELECT source.account_name AS retailer,
               source.batch_id,
               COUNT(*) AS actual_count,
               COUNT(source.main_rank) AS main_count,
               COUNT(source.bsr_rank) AS bsr_count
        FROM {table_name} source
        CROSS JOIN latest_batch
        WHERE {source_day} = %s
          AND LOWER(BTRIM(source.account_name)) = LOWER(%s)
          AND source.batch_id IS NOT DISTINCT FROM latest_batch.batch_id
        GROUP BY source.account_name, source.batch_id
    """, (str(target_date)[:10], retailer,
          str(target_date)[:10], retailer))
    rows = _rows(cursor)
    if not rows:
        return None
    row = rows[0]
    return {
        'retailer': row.get('retailer') or retailer,
        'batch_id': row.get('batch_id'),
        'actual_count': int(row.get('actual_count') or 0),
        'main_count': int(row.get('main_count') or 0),
        'bsr_count': int(row.get('bsr_count') or 0),
    }


def get_tv_observation_counts(cursor, target_date):
    table = get_sem_source('sem_tv')['table_name']
    account = sem_account_key_sql('sem_tv', 'account_name')
    cursor.execute(f'''
        WITH scoped AS (
            SELECT id, {account} AS retailer_key,
                   batch_id, main_rank, bsr_rank
            FROM {table}
            WHERE {source_date_sql('crawl_datetime')} = %s
              AND {account} = ANY(%s)
              AND NULLIF(BTRIM(batch_id), '') IS NOT NULL
        ), latest AS (
            SELECT DISTINCT ON (retailer_key) retailer_key, batch_id
            FROM scoped ORDER BY retailer_key, id DESC
        )
        SELECT retailer_key, batch_id, COUNT(*) AS raw_count,
               COUNT(main_rank) AS main_count, COUNT(bsr_rank) AS bsr_count
        FROM scoped
        JOIN latest USING (retailer_key, batch_id)
        GROUP BY retailer_key, batch_id
    ''', (str(target_date), [retailer.lower() for retailer in SEM_TV_OBSERVATION_RETAILERS]))
    return {row.pop('retailer_key'): row for row in _rows(cursor)}


def get_previous_main_counts(
    cursor, product_line, retailer, target_date, limit=7,
):
    source = get_sem_source(product_line)
    table_name = source['table_name']
    day = source_date_sql('crawl_datetime') if product_line == 'sem_ldy_dryer' else 'LEFT(BTRIM(crawl_datetime), 10)'
    launch = sem_start_date(product_line, retailer)
    if dryer_config('SEM', product_line, retailer):
        launch = OPERATIONAL_FROM
    launch_scope = f"AND {day} >= '{launch}'" if launch else ''
    cursor.execute(f"""
        WITH retailer_rows AS (
            SELECT id, batch_id, crawl_datetime,
                   {day} AS collection_date,
                   main_rank
            FROM {table_name}
            WHERE LOWER(BTRIM(account_name)) = LOWER(%s)
              AND {day} < %s
              {launch_scope}
        ),
        latest_batches AS (
            SELECT DISTINCT ON (collection_date) collection_date, batch_id
            FROM retailer_rows
            WHERE collection_date ~ '^\\d{{4}}-\\d{{2}}-\\d{{2}}$'
            ORDER BY collection_date, {sem_batch_order(product_line, retailer)}
        )
        SELECT latest.collection_date, COUNT(rows.main_rank) AS main_count
        FROM latest_batches latest
        JOIN retailer_rows rows
          ON rows.collection_date = latest.collection_date
         AND rows.batch_id IS NOT DISTINCT FROM latest.batch_id
        GROUP BY latest.collection_date
        HAVING COUNT(rows.main_rank) > 0
        ORDER BY latest.collection_date DESC
        LIMIT %s
    """, (retailer, str(target_date)[:10], int(limit)))
    return [
        {
            'collection_date': str(row['collection_date'])[:10],
            'main_count': int(row['main_count'] or 0),
        }
        for row in _rows(cursor)
    ]
