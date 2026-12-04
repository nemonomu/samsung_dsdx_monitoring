"""Replay saved time-series SELECTs on an explicitly named loopback fixture."""
import argparse
import json
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apps.common.retail_validation import apply_tv_validation_scope


def open_fixture(path):
    fixture = path.resolve(strict=True)
    info = json.loads((fixture / 'info.json').read_text(encoding='utf-8'))
    if Path(info['root']).resolve() != fixture or not fixture.name.startswith('dx-pool-ui-'):
        raise ValueError('fixture root does not match its info.json')
    connection = psycopg2.connect(host='127.0.0.1', port=int(info['port']),
                                  user='fixture', dbname='postgres', connect_timeout=3)
    try:
        with connection.cursor() as cursor:
            cursor.execute('SHOW data_directory')
            if Path(cursor.fetchone()[0]).resolve() != (fixture / 'pg').resolve():
                raise ValueError('connected data_directory does not match fixture')
    except Exception:
        connection.close()
        raise
    return connection


def seed(cursor):
    for table, day in [('tv_retail_com', 'crawl_datetime'),
                       ('hhp_retail_com', 'crawl_strdatetime')]:
        cursor.execute(f'CREATE TEMP TABLE {table} (item text, account_name text, '
                       f'{day} timestamp, final_sku_price text, redirect boolean)')
        cursor.execute(f"""INSERT INTO {table}
            SELECT 'item-' || item, CASE WHEN item % 2 = 0 THEN 'Amazon' ELSE 'Bestbuy' END,
                   timestamp '2026-11-23' + d * interval '1 day',
                   CASE WHEN item % 13 = 0 THEN CASE WHEN d = 7 THEN '$25/mo' ELSE '$25' END
                        WHEN d = 7 AND item % 17 = 0 THEN '$200' ELSE '$100' END, item % 101 = 0
            FROM generate_series(1,5000) item CROSS JOIN generate_series(0,7) d""")
        cursor.execute(f"""INSERT INTO {table} VALUES
            (NULL,'Amazon','2026-11-30','$300',false), ('edge',NULL,'2026-11-30','$300',false),
            ('edge','Amazon','2026-11-30','$300',false), ('edge','Amazon','2026-11-30','$300',false),
            ('edge','Amazon','2026-11-29','$100',false), ('zero','Amazon','2026-11-29','$0',false)
        """)
        cursor.execute(f'ANALYZE {table}')


def candidate_sql(rule):
    original = rule['query']
    table = 'tv_retail_com' if rule['id'] == 3 else 'hhp_retail_com'
    today = 'today' if rule['id'] == 2 else 'today_prices'
    marker = f'    FROM {table}\r\n    WHERE DATE('
    start = original.index('hist AS (' if rule['id'] == 2 else 'hist_prices AS (')
    before, tail = original[:start], original[start:]
    condition = (f'    FROM {table}\r\n    WHERE EXISTS (SELECT 1 FROM {today} t '
                 f'WHERE t.item = {table}.item AND t.account_name = {table}.account_name)\r\n    AND DATE(')
    candidate = before + tail.replace(marker, condition, 1)
    if candidate == original:
        raise ValueError('candidate transformation failed')
    return table, candidate


def measure(cursor, sql, params):
    samples, rows = [], None
    for _ in range(3):
        started = time.perf_counter()
        cursor.execute(sql, params)
        actual = Counter(cursor.fetchall())
        samples.append(round((time.perf_counter() - started) * 1000, 3))
        if rows is not None and actual != rows:
            raise AssertionError('query output changed between runs')
        rows = actual
    return rows, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', required=True, type=Path)
    fixture = parser.parse_args().fixture
    rules = [rule for rule in json.loads((ROOT / 'docs/db-rule-queries-20261202.json').read_text(encoding='utf-8'))
             if rule.get('table') == 'monitoring_timeseries_rules']
    target = date(2026, 11, 30)
    params = (target, target, target - timedelta(days=1))
    connection = open_fixture(fixture)
    try:
        with connection.cursor() as cursor:
            seed(cursor)
            results = []
            for rule in sorted(rules, key=lambda item: item['id']):
                table, candidate = candidate_sql(rule)
                original = rule['query']
                run_candidate = candidate
                if rule['id'] == 3:
                    original = apply_tv_validation_scope(original, table).replace('public.tv_retail_com', 'pg_temp.tv_retail_com')
                    run_candidate = apply_tv_validation_scope(candidate, table).replace('public.tv_retail_com', 'pg_temp.tv_retail_com')
                original_rows, original_ms = measure(cursor, original, params)
                candidate_rows, candidate_ms = measure(cursor, run_candidate, params)
                if original_rows != candidate_rows:
                    raise AssertionError(f"rule {rule['id']} differs")
                results.append({'id': rule['id'], 'rows_per_source': 40006,
                                'result_count': sum(original_rows.values()), 'same_multiset': True,
                                'original_ms': original_ms, 'candidate_ms': candidate_ms})
                if min(candidate_ms) < min(original_ms) * 0.9:
                    (ROOT / f'docs/l3-timeseries-rule-{rule["id"]}-candidate.sql').write_text(candidate + '\n', encoding='utf-8')
            report = {'mode': 'isolated PostgreSQL; synthetic TEMP tables; TV wrapper replayed with pg_temp source',
                      'fixture_data_directory': str(fixture.resolve() / 'pg'), 'date': str(target),
                      'items_per_table': 5000, 'days': 8, 'runs_each': 3, 'results': results}
            (ROOT / 'docs/l3-timeseries-synthetic-profile-20261202.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        connection.rollback()
        connection.close()


if __name__ == '__main__':
    main()
