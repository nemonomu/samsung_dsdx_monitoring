"""Optional SQL regression tests against the named isolated loopback fixture."""
import os
import json
import random
import unittest
from collections import Counter
from datetime import date
from pathlib import Path
from unittest.mock import patch
import psycopg2
from apps.dx.dx_layer3.dashboard import services as dashboard, api as dashboard_api
from scripts.l3_timeseries_fixture import candidate_sql, open_fixture
from apps.common.retail_validation import apply_tv_validation_scope
from apps.dx.dx_layer3.field_missing import services as field_missing
from apps.dx.dx_layer3.time_series import services as timeseries

@unittest.skipUnless(os.environ.get('DX_ISOLATED_PG_FIXTURE'), 'isolated fixture not requested')
class Layer3SQLTests(unittest.TestCase):
    def setUp(self):
        self.conn = open_fixture(Path(os.environ['DX_ISOLATED_PG_FIXTURE']))
        self.cur = self.conn.cursor()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

    def test_timeseries_sql_candidates_preserve_rows_on_edge_cases(self):
        root = Path(__file__).resolve().parents[2]
        rules = [r for r in json.loads((root / 'docs/db-rule-queries-20261202.json').read_text(encoding='utf-8'))
                 if r.get('table') == 'monitoring_timeseries_rules' and r['id'] in (1, 3)]
        self.assertEqual({r['id'] for r in rules}, {1, 3})
        for table, column in [('tv_retail_com', 'crawl_datetime'), ('hhp_retail_com', 'crawl_strdatetime')]:
            self.cur.execute(f'CREATE TEMP TABLE {table} (item text, account_name text, '
                             f'{column} timestamp, final_sku_price text, redirect boolean)')
        rng = random.Random(20261203)
        target = date(2026, 11, 30)
        for rule in rules:
            table, candidate = candidate_sql(rule)
            saved = (root / f'docs/l3-timeseries-rule-{rule["id"]}-candidate.sql').read_text(encoding='utf-8')
            self.assertEqual([line for line in saved.splitlines() if line.strip()],
                             [line for line in candidate.splitlines() if line.strip()])
            original = rule['query']
            column = 'crawl_datetime' if rule['id'] == 3 else 'crawl_strdatetime'
            if rule['id'] == 3:
                original, candidate = (apply_tv_validation_scope(q, table).replace(
                    'public.tv_retail_com', 'pg_temp.tv_retail_com') for q in (original, candidate))
            for case in range(80):
                self.cur.execute(f'TRUNCATE {table}')
                rows = [(rng.choice([None, '', 'a', 'b', 'c', 'A']),
                         rng.choice([None, '', 'Amazon', 'Bestbuy']),
                         date(2026, 11, rng.randrange(20, 31)),
                         rng.choice([None, '', '$0', '$1', '$25', '$100', '$200', '$1,999', '$25/mo', 'no price']),
                         rng.choice([True, False, None])) for _ in range(rng.randrange(80))]
                self.cur.executemany(f'INSERT INTO {table} (item,account_name,{column},final_sku_price,redirect) '
                                     'VALUES (%s,%s,%s,%s,%s)', rows)
                results = []
                for query in (original, candidate):
                    self.cur.execute(query, (target, target, date(2026, 11, 29)))
                    results.append(Counter(self.cur.fetchall()))
                self.assertEqual(*results, msg=f"rule {rule['id']}, case {case}")

    @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
    def test_tv_candidate_preserves_timeseries_service_details(self):
        root = Path(__file__).resolve().parents[2]
        rules = json.loads((root / 'docs/db-rule-queries-20261202.json').read_text(encoding='utf-8'))
        rule = next(r for r in rules if r.get('table') == 'monitoring_timeseries_rules' and r['id'] == 3)
        _, candidate = candidate_sql(rule)
        self.cur.execute('CREATE TEMP TABLE test_timeseries_rules (table_name text,date_column text,query text,detail_code text,is_active boolean)')
        self.cur.execute('CREATE TEMP TABLE tv_retail_com (id int,item text,account_name text,final_sku_price text,product_url text,crawl_datetime timestamp,redirect boolean)')
        self.cur.execute("INSERT INTO tv_retail_com VALUES "
                         "(1,'a','Amazon','$100','u','2026-11-29',false),"
                         "(2,'a','Amazon','$200','u','2026-11-30',false),"
                         "(3,'a','Bestbuy','$200','u','2026-11-30',false),"
                         "(4,'a','Amazon','$300','u','2026-11-30',true)")
        self.cur.execute('INSERT INTO test_timeseries_rules VALUES (%s,%s,%s,%s,true)',
                         ('tv_retail_com', 'crawl_datetime', rule['query'], 'test'))
        def scoped(query, table, **options):
            return apply_tv_validation_scope(query, table, **options).replace('public.tv_retail_com', 'pg_temp.tv_retail_com')
        with patch.object(timeseries, '_RULES_TABLE', 'test_timeseries_rules'), \
                patch.object(timeseries, 'apply_tv_validation_scope', side_effect=scoped):
            original = timeseries.get_time_series_detail(self.cur, date(2026, 11, 30), 'test')
            self.cur.execute('UPDATE test_timeseries_rules SET query=%s', (candidate,))
            updated = timeseries.get_time_series_detail(self.cur, date(2026, 11, 30), 'test')
        self.assertEqual(original, updated)
        self.assertEqual((original['anomaly_count'], original['total']), (1, 2))

    @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
    def test_nonproduct_grouped_counts_and_type_fallback(self):
        self.cur.execute('CREATE TEMP TABLE tv_item_mst (item text,account_name varchar,is_product boolean,is_checked boolean)')
        self.cur.execute("INSERT INTO tv_item_mst VALUES ('a','Amazon',false,false),('c',NULL,false,false)")
        query="SELECT * FROM (VALUES ('a','Amazon'),('a','Amazon'),('b','Amazon'),('c',NULL)) x(item,account_name)"
        with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
            baseline = dashboard.count_category_anomalies(self.cur,query,(),'tv_retail_com','tv')
        self.assertEqual(dashboard.count_category_anomalies(self.cur,query,(),'tv_retail_com','tv'), baseline)
        self.assertEqual(baseline, 2)
        self.assertEqual(dashboard.count_category_anomalies(self.cur,'SELECT * FROM (VALUES (1),(2),(2)) x(value)',(),'tv_retail_com','tv'),3)
        self.cur.execute('DROP TABLE tv_item_mst')
        self.cur.execute('CREATE TEMP TABLE tv_item_mst (item integer,account_name varchar,is_product boolean,is_checked boolean)')
        self.cur.execute("INSERT INTO tv_item_mst VALUES (1,'Amazon',false,false)")
        self.assertEqual(dashboard.get_non_product_set(self.cur,'tv_retail_com','tv',[('1','Amazon')]),{(1,'Amazon')})

    @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
    def test_field_missing_counts_multiple_columns_in_one_query(self):
        self.cur.execute('CREATE TEMP TABLE tv_retail_com (item text,account_name text,crawl_datetime timestamp,redirect boolean,a text,b text)')
        self.cur.execute("INSERT INTO tv_retail_com VALUES ('x','Amazon','2026-10-31',false,'a','b'),('x','Amazon','2026-11-01',false,NULL,NULL),('x','Amazon','2026-11-01',false,NULL,'b'),('y','Amazon','2026-10-31',false,'a','b'),('y','Amazon','2026-11-01',false,'a',NULL)")
        self.cur.execute('CREATE TEMP TABLE monitoring_corrections (column_name text,item text,layer int,correction_type text,table_name text,crawl_date text,retailer text,status text)')
        with patch.object(field_missing,'get_field_missing_excluded_columns',return_value=[]), patch.object(field_missing,'get_missing_exclude_conditions',return_value=[]) as excludes:
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
                baseline=field_missing.field_missing_detection(self.cur,date(2026,11,1),'tv','Amazon',{'Amazon':['a','b']})
            excludes.reset_mock()
            result=field_missing.field_missing_detection(self.cur,date(2026,11,1),'tv','Amazon',{'Amazon':['a','b']})
        self.assertEqual(result, baseline)
        self.assertEqual([(r['column'],r['today_missing_items'],r['today_null_rows']) for r in result['missing_fields']],[('a',1,2),('b',2,2)])
        self.assertEqual(excludes.call_count,2)

    @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
    def test_timeseries_anomaly_and_detail_counts_are_independent(self):
        self.cur.execute('CREATE TEMP TABLE test_timeseries_rules (table_name text,date_column text,query text,detail_code text,is_active boolean)')
        self.cur.execute('CREATE TEMP TABLE tv_retail_com (id int,item text,account_name text,final_sku_price text,product_url text,crawl_datetime timestamp,redirect boolean)')
        self.cur.execute("INSERT INTO tv_retail_com VALUES (1,'same','Amazon','1','u','2026-11-01',false),(2,'same','Bestbuy','1','u','2026-11-01',false)")
        query="SELECT item, median_val FROM (VALUES ('same',1),('same',2),('orphan',3)) x(item,median_val) WHERE %s::date IS NOT NULL AND %s::date IS NOT NULL AND %s::date IS NOT NULL"
        self.cur.execute('INSERT INTO test_timeseries_rules VALUES (%s,%s,%s,%s,true)',('tv_retail_com','crawl_datetime',query,'test'))
        with patch.object(timeseries,'_RULES_TABLE','test_timeseries_rules'), patch.object(timeseries,'apply_tv_validation_scope',side_effect=lambda q,*args,**kwargs:q):
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
                baseline=timeseries.get_time_series_detail(self.cur,date(2026,11,1),'test')
            result=timeseries.get_time_series_detail(self.cur,date(2026,11,1),'test')
            self.assertEqual(result, baseline)
            self.assertEqual((result['anomaly_count'],result['total']),(3,4))
            self.cur.execute('DELETE FROM tv_retail_com')
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
                baseline=timeseries.get_time_series_detail(self.cur,date(2026,11,1),'test')
            result=timeseries.get_time_series_detail(self.cur,date(2026,11,1),'test')
            self.assertEqual(result, baseline)
            self.assertEqual((result['anomaly_count'],result['total']),(3,0))

    @patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
    def test_real_timeout_is_cached_as_error_and_distinct_rule_succeeds(self):
        self.cur.execute("SET statement_timeout = '25ms'")
        dashboard_api._timeseries_timeouts.clear()
        with patch.object(dashboard_api, 'monitoring_cache_generation', return_value='isolated-fixture'):
            with self.assertRaises(psycopg2.errors.QueryCanceled):
                dashboard_api._count_timeseries_anomalies(self.cur, 'SELECT COUNT(*) FROM pg_sleep(0.2)', ())
            with self.assertRaises(TimeoutError):
                dashboard_api._count_timeseries_anomalies(self.cur, 'SELECT COUNT(*) FROM pg_sleep(0.2)', ())
            self.assertEqual(dashboard_api._count_timeseries_anomalies(self.cur, 'SELECT COUNT(*) FROM (VALUES (1),(2)) x(n)', ()), 2)
