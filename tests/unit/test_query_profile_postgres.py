"""Optional isolated PostgreSQL HTTP fixture; never connects to the production DB."""
import ast
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from django.http import JsonResponse
from django.test import Client, override_settings
from django.urls import path

from apps.common import db
from apps.common.query_profile import submit_profiled
from apps.dx.dx_layer3.field_missing.api import field_missing_detection
from apps.dx.dx_layer1.common.api import check_status
from apps.dx.dx_layer2.dashboard.api import layer_stats


def fixture_view(request):
    def query_batch(index):
        with db.dx_connection() as (_, cursor):
            for number in range(12):
                cursor.execute('SELECT pg_sleep(0.001), %s::int', (index * 12 + number,))
                cursor.fetchone()
        return 12

    with ThreadPoolExecutor(max_workers=2) as pool:
        count = sum(f.result() for f in [submit_profiled(pool, query_batch, i) for i in range(2)])
    return JsonResponse({'fixture_rows': count})


urlpatterns = [path('fixture/', fixture_view, name='query_profile_fixture'),
               path('dx/layer3/api/field-missing/', field_missing_detection, name='api_field_missing'),
               path('dx/layer1/api/check/status/', check_status, name='api_check_status'),
               path('dx/layer2/api/stats/', layer_stats, name='api_layer2_stats')]


@unittest.skipUnless(os.environ.get('DX_PROFILE_TEST_PG_BIN'), 'isolated PostgreSQL binaries not provided')
class PostgreSQLProfileFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dx-profile-postgres-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.data = Path(cls.temp.name) / 'data'
        cls.bin = Path(os.environ['DX_PROFILE_TEST_PG_BIN'])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            cls.port = sock.getsockname()[1]
        subprocess.run([str(cls.bin / ('initdb.exe' if os.name == 'nt' else 'initdb')), '-D', str(cls.data), '-U', 'fixture',
                        '-A', 'trust', '--no-locale'], check=True, capture_output=True)
        subprocess.run([str(cls.bin / ('pg_ctl.exe' if os.name == 'nt' else 'pg_ctl')), '-D', str(cls.data), '-l', str(Path(cls.temp.name) / 'server.log'),
                        '-o', f'-h 127.0.0.1 -p {cls.port}', '-w', 'start'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(subprocess.run,
                            [str(cls.bin / ('pg_ctl.exe' if os.name == 'nt' else 'pg_ctl')), '-D', str(cls.data), '-m', 'fast', '-w', 'stop'],
                            check=True, capture_output=True)

    @override_settings(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
                       MIDDLEWARE=['apps.common.query_profile.QueryProfileMiddleware'])
    def test_actual_postgres_request_and_parallel_queries(self):
        config = {'host': '127.0.0.1', 'port': self.port, 'user': 'fixture', 'password': ''}
        with patch.object(db, 'DB_CONFIG', config), self.assertLogs('dx.query_profile') as captured:
            start = time.perf_counter()
            response = Client().get('/fixture/')
            elapsed = time.perf_counter() - start
        self.assertEqual(response.json(), {'fixture_rows': 24})
        log = captured.output[0]
        self.assertIn('count=24 ', log)
        self.assertNotIn('pg_sleep', log)
        slow = ast.literal_eval(log.split('top20=', 1)[1])
        self.assertEqual(len(slow), 20)
        self.assertTrue(all('test_query_profile_postgres.py:' in row[2] for row in slow))
        if os.environ.get('DX_PROFILE_TEST_RESULT'):
            record = {'kind': 'synthetic local fixture; no live or production data',
                      'route': '/fixture/', 'date': '2026-12-02', 'status': response.status_code,
                      'request_elapsed_ms': round(elapsed * 1000, 3), 'query_count': 24,
                      'query_total_ms': float(log.split('total_ms=', 1)[1].split(' ', 1)[0]),
                      'top20': [{'elapsed_ms': row[0], 'sql_sha256_prefix': row[1], 'callsite': row[2]}
                                for row in slow],
                      'coverage': 'two worker threads via submit_profiled; 24 SELECT calls on temporary loopback PostgreSQL',
                      'limitations': 'synthetic fixture endpoint; not a production business screen or workload; one run'}
            Path(os.environ['DX_PROFILE_TEST_RESULT']).write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    @override_settings(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
                       MIDDLEWARE=['apps.common.query_profile.QueryProfileMiddleware'])
    def test_z_actual_field_missing_endpoint_with_isolated_fixture(self):
        import psycopg2
        from apps.common import retail_columns
        config = {'host': '127.0.0.1', 'port': self.port, 'user': 'fixture', 'password': ''}
        with psycopg2.connect(dbname='postgres', **config) as conn:
            with conn.cursor() as cursor:
                cursor.execute("""CREATE TABLE monitoring_retail_columns
                    (id serial, product_line text, retailer text, column_name text,
                     skip_missing_check boolean, is_active boolean, is_editable boolean, is_del boolean);
                    CREATE TABLE monitoring_missing_exclude_rules
                    (id serial, retailer text, table_name text, field_name text,
                     exclude_condition text, is_active boolean);
                    CREATE TABLE monitoring_corrections
                    (layer integer, correction_type text, table_name text, crawl_date text,
                     retailer text, status text, column_name text, item text);
                    CREATE TABLE tv_retail_com
                    (item text, account_name text, crawl_datetime text, redirect boolean, sku text);
                    INSERT INTO monitoring_retail_columns (product_line, retailer, column_name, skip_missing_check, is_active)
                    VALUES ('tv', 'amazon', 'sku', false, true);
                    INSERT INTO tv_retail_com VALUES
                    ('fixture-product', 'Amazon', '2026-11-30 12:00:00', false, 'fixture-sku'),
                    ('fixture-product', 'Amazon', '2026-12-01 12:00:00', false, NULL);""")
        with patch.object(db, 'DB_CONFIG', config), \
                patch.object(retail_columns, '_missing_exclude_cache', None), \
                patch.object(retail_columns, '_missing_exclude_cache_time', None), \
                self.assertLogs('dx.query_profile') as captured:
            start = time.perf_counter()
            response = Client().get('/dx/layer3/api/field-missing/',
                                    {'date': '2026-12-02', 'type': 'tv', 'retailer': 'Amazon'})
            elapsed = time.perf_counter() - start
        payload = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['source_date'], '2026-12-01')
        self.assertEqual(payload['summary']['total_missing_cases'], 1)
        self.assertEqual(payload['missing_fields'][0]['column'], 'sku')
        log = captured.output[0]
        slow = ast.literal_eval(log.split('top20=', 1)[1])
        self.assertGreaterEqual(len(slow), 4)
        if os.environ.get('DX_PROFILE_TEST_RESULT'):
            path = Path(os.environ['DX_PROFILE_TEST_RESULT'])
            synthetic = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
            actual = {'kind': 'real application endpoint with synthetic isolated local PostgreSQL data',
                      'route': '/dx/layer3/api/field-missing/', 'inspection_date': '2026-12-02',
                      'source_date': payload['source_date'], 'product': 'tv', 'retailer': 'Amazon',
                      'status': response.status_code, 'summary': payload['summary'],
                      'request_elapsed_ms': round(elapsed * 1000, 3),
                      'query_count': int(log.split('count=', 1)[1].split(' ', 1)[0]),
                      'query_total_ms': float(log.split('total_ms=', 1)[1].split(' ', 1)[0]),
                      'top20': [{'elapsed_ms': row[0], 'sql_sha256_prefix': row[1], 'callsite': row[2]}
                                for row in slow],
                      'limitations': 'synthetic minimal data, isolated local PostgreSQL, one run; no production workload'}
            path.write_text(json.dumps({'synthetic_http_fixture': synthetic, 'real_app_fixture': actual},
                                       indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    def _append_result(self, key, route, response, elapsed, log, details):
        if not os.environ.get('DX_PROFILE_TEST_RESULT'):
            return
        output = Path(os.environ['DX_PROFILE_TEST_RESULT'])
        records = json.loads(output.read_text(encoding='utf-8'))
        slow = ast.literal_eval(log.split('top20=', 1)[1])
        records[key] = {'kind': 'real application endpoint with synthetic isolated local PostgreSQL data',
                        'route': route, 'status': response.status_code, 'fixture_result': details,
                        'request_elapsed_ms': round(elapsed * 1000, 3),
                        'query_count': int(log.split('count=', 1)[1].split(' ', 1)[0]),
                        'query_total_ms': float(log.split('total_ms=', 1)[1].split(' ', 1)[0]),
                        'top20': [{'elapsed_ms': x[0], 'sql_sha256_prefix': x[1], 'callsite': x[2]} for x in slow],
                        'limitations': 'synthetic minimal data, isolated local PostgreSQL, Django Client, one run'}
        output.write_text(json.dumps(records, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    @override_settings(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
                       MIDDLEWARE=['apps.common.query_profile.QueryProfileMiddleware'])
    def test_zz_layer1_check_status_endpoint(self):
        import psycopg2
        from apps.common import dx_schedules
        from apps.dx.dx_layer1.common import services
        config = {'host':'127.0.0.1','port':self.port,'user':'fixture','password':''}
        with psycopg2.connect(dbname='postgres', **config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(f"""CREATE TABLE {services._CHECK_LOG}
                    (id serial, section text, expected_count integer, actual_count integer, rate numeric,
                     status text, memo text, created_id text, created_at timestamp, updated_id text,
                     updated_at timestamp, confirm_step integer, crawl_date text, layer integer, is_del integer);
                    INSERT INTO {services._CHECK_LOG}
                    (section, expected_count, actual_count, rate, status, confirm_step, crawl_date, layer, is_del)
                    VALUES ('retail', 2, 1, 50, 'WARNING', 1, '2026-12-02', 1, 0);
                    CREATE TABLE test_monitoring_collection_schedule
                    (id serial, check_group text, check_type text, check_name text, category text,
                     schedule_type text, schedule_value text, us_start_hour integer, retailer text,
                     expected_count integer, country text, collection_duration_min integer,
                     view_table_name text, sort_order integer, description text, is_active boolean, is_del integer);
                    INSERT INTO test_monitoring_collection_schedule
                    (check_type,schedule_type,collection_duration_min,is_active,is_del)
                    VALUES ('retail','daily',1,true,0);""")
        def direct(_namespace, _identity, loader, **kwargs):
            return loader()
        with patch.object(db, 'DB_CONFIG', config), \
             patch.object(dx_schedules, '_schedules_cache', None), \
             patch.object(dx_schedules, '_schedules_reload_at', 0), \
             patch.object(dx_schedules, 'monitoring_cached_value', side_effect=direct), \
             self.assertLogs('dx.query_profile') as captured:
            start=time.perf_counter()
            response=Client().get('/dx/layer1/api/check/status/', {'date':'2026-12-02','layer':1})
            elapsed=time.perf_counter()-start
        payload=response.json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['success'])
        self.assertEqual(payload['sections']['retail']['actual_count'], 1)
        self.assertEqual(payload['total_sections'], 1)
        self._append_result('layer1_app_fixture','/dx/layer1/api/check/status/',response,elapsed,captured.output[0],
                            {'checked_count':payload['checked_count'],'total_sections':payload['total_sections'],
                             'retail_actual_count':payload['sections']['retail']['actual_count']})

    @override_settings(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
                       MIDDLEWARE=['apps.common.query_profile.QueryProfileMiddleware'], MONITORING_CACHE_ENABLED=False)
    def test_zzz_layer2_null_only_endpoint(self):
        import psycopg2
        from apps.dx.dx_layer2.null_validation import services
        config = {'host':'127.0.0.1','port':self.port,'user':'fixture','password':''}
        with psycopg2.connect(dbname='postgres', **config) as conn:
            with conn.cursor() as cursor:
                cursor.execute("""CREATE TABLE test_monitoring_null_category
                    (id integer, category_name text, display_name text, display_order integer,
                     has_retailer boolean, is_active boolean, is_del boolean);
                    CREATE TABLE test_monitoring_null_group
                    (id integer, category_id integer, check_name text, display_name text,
                     table_name text, date_column text, display_order integer, is_active boolean, is_del boolean);
                    CREATE TABLE test_monitoring_null_column
                    (id integer, group_id integer, check_column text, check_type text,
                     display_columns text, query_columns text, query_days integer, is_active boolean, is_del boolean);
                    CREATE TABLE fixture_null_products (crawl_datetime timestamp, sku text);
                    INSERT INTO test_monitoring_null_category VALUES (1,'fixture','Fixture',1,false,true,false);
                    INSERT INTO test_monitoring_null_group VALUES (1,1,'fixture','Fixture','fixture_null_products','crawl_datetime',1,true,false);
                    INSERT INTO test_monitoring_null_column VALUES (1,1,'sku','both','','',1,true,false);
                    INSERT INTO fixture_null_products VALUES ('2026-12-02 12:00:00',NULL),('2026-12-02 13:00:00','example');""")
        with patch.object(db, 'DB_CONFIG', config), \
             patch.object(services, '_null_check_config_cache', None), \
             patch.object(services, '_null_check_config_cache_time', None), \
             self.assertLogs('dx.query_profile') as captured:
            start=time.perf_counter()
            response=Client().get('/dx/layer2/api/stats/', {'date':'2026-12-02','section':'null_validation','table':'fixture'})
            elapsed=time.perf_counter()-start
        payload=response.json()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('error', payload)
        self.assertEqual([v['type'] for v in payload['validation_types']], ['null'])
        self.assertEqual(payload['summary']['null_issues'], 1)
        self.assertEqual(payload['validation_types'][0]['tables'][0]['total_records'], 2)
        self._append_result('layer2_app_fixture','/dx/layer2/api/stats/',response,elapsed,captured.output[0],
                            {'section':'null_validation','category':'fixture','total_records':2,'null_issues':1})
