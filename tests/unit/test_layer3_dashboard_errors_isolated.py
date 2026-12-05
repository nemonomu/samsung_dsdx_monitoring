"""Isolated L3 dashboard error-path tests; no DB or format validation."""
import ast
import os
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from apps.common.db_timeout import raise_if_read_timeout

source = Path('apps/dx/dx_layer3/dashboard/api.py').read_text(encoding='utf-8')
tree = ast.parse(source)
names = {'_error_check', '_timeseries_rule_fields', '_isolated_check', 'layer_stats'}
functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
for node in functions:
    node.decorator_list = []

class Cursor:
    def __init__(self):
        self.statements = []
    def execute(self, sql, *args):
        self.statements.append(sql)
    def fetchone(self):
        return (0,)

class Tests(unittest.TestCase):
    def setUp(self):
        self.cursor = Cursor()
        cursor = self.cursor
        @contextmanager
        def connection():
            yield SimpleNamespace(rollback=lambda: None), cursor
        self.env = {
            'date': date, 'datetime': datetime, 'timedelta': timedelta,
            'JsonResponse': lambda result: result, 'dx_connection': connection,
            'resolve_monitoring_date': lambda target, *args: {'source_date': str(target)},
            'DISABLED_SOURCE_TABLES': {'market_comp_product'},
            'dashboard_error_reason': lambda error: 'timeout' if isinstance(error, TimeoutError) or getattr(error, 'pgcode', None) == '57014' else 'query_failed',
            'log_error': lambda error: str(error), 'get_status': lambda failed, total, **kwargs: 'WARNING' if failed else 'OK',
            'SEUK_SOURCE_CONFIG': {'seuk_tv': {}, 'seuk_ref': {}},
            'SEIB_SOURCE_CONFIG': {}, 'SIEL_SOURCE_CONFIG': {}, 'SEG_SOURCE_CONFIG': {},
            'SEDA_SOURCE_CONFIG': {}, 'SEM_SOURCE_CONFIG': {}, 'TSE_SOURCE_CONFIG': {},
        }
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<isolated>', 'exec'), self.env)

    def test_time_series_refresh_reaches_each_rule_path(self):
        for product in ('market', 'hhp'):
            rule = {'product_line': product, 'table_name': 'safe', 'date_column': 'created_at',
                    'check_type': 'price', 'detail_name': 'test', 'detail_code': 'test',
                    'error_message': '', 'query': 'SELECT id'}
            calls = []
            self.env['load_timeseries_rules'] = lambda **kwargs: [rule]
            self.env['_validate_table_name'] = lambda table: None
            self.env['apply_tv_validation_scope'] = lambda query, *args, **kwargs: query
            self.env['_count_timeseries_anomalies'] = lambda *args: calls.append(args) or 0
            for refresh in ('0', '1'):
                self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'all',
                                                            'section': 'time_series', 'refresh': refresh}))
            self.assertEqual([args[-1] for args in calls], [False, True], product)

    def test_retired_part_request_returns_404(self):
        self.env['JsonResponse'] = lambda result, status=200: (result, status)
        result, status = self.env['layer_stats'](SimpleNamespace(GET={'section': 'cross_field', 'part': 'tv'}))
        self.assertEqual(status, 404)
        self.assertIn('error', result)

    def test_region_error_is_partial_and_other_result_survives(self):
        def region(cursor, target, code):
            if code == 'seuk_tv':
                raise TimeoutError('query timed out')
            return {'configured': True, 'label': 'SEUK REF', 'total_checked': 10,
                    'passed_records': 9, 'failed_records': 1, 'total_anomalies': 1}
        self.env['seuk_services'] = SimpleNamespace(get_seuk_cross_field_summary=region)
        self.env['sea_services'] = SimpleNamespace(get_sea_cross_field_summary=lambda *args: {'configured': False})
        self.env['validate_crossfield'] = lambda *args, **kwargs: {'total_errors': 0, 'rule_results': []}
        self.env['get_crossfield_normal_counts'] = lambda *args, **kwargs: {}
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'all', 'section': 'cross_field'}))
        self.assertEqual(result['summary']['status'], 'PARTIAL')
        self.assertTrue(any(check.get('detail_code') == 'seuk_tv' and check.get('status') == 'ERROR' for check in result['checks']))
        self.assertTrue(any(check.get('detail_code') == 'seuk_ref' and check.get('checked') == 10 for check in result['checks']))
        self.assertEqual(result['summary']['total_checked'], 10)
        self.assertEqual(next(check['error'] for check in result['checks'] if check.get('detail_code') == 'seuk_tv'), 'timeout')
        self.assertTrue(any('ROLLBACK TO SAVEPOINT' in sql for sql in self.cursor.statements))

    def test_tv_count_timeout_keeps_other_region(self):
        original_execute = self.cursor.execute
        def fail_tv_once(sql, *args):
            if 'SELECT COUNT(*) FROM tv_retail_com' in sql:
                self.cursor.execute = original_execute
                raise TimeoutError('TV count')
            original_execute(sql, *args)
        self.cursor.execute = fail_tv_once
        self.env['sea_services'] = SimpleNamespace(get_sea_cross_field_summary=lambda *args: {'configured': False})
        self.env['seuk_services'] = SimpleNamespace(get_seuk_cross_field_summary=lambda cursor, target, code: {
            'configured': True, 'label': code, 'total_checked': 10, 'passed_records': 9,
            'failed_records': 1, 'total_anomalies': 1})
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'all', 'section': 'cross_field'}))
        tv = next(item for item in result['checks'] if item.get('detail_code') == 'tv')
        self.assertEqual((tv['status'], tv['error']), ('ERROR', 'timeout'))
        self.assertTrue(any(item.get('detail_code') == 'seuk_ref' and item['checked'] == 10 for item in result['checks']))
        self.assertEqual(result['summary']['status'], 'PARTIAL')

    def test_timeseries_rule_load_failure_keeps_other_category(self):
        def fail(**kwargs):
            raise TimeoutError('rule load')
        self.env['load_timeseries_rules'] = fail
        self.env['validate_all_category_specs'] = lambda target: [{
            'section_code': 'market', 'section_name': 'Market', 'description': '',
            'total': 10, 'anomaly': 2, 'rules': [{'rule_id': 1}], 'has_error': False,
        }]
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'market'}))
        self.assertEqual(result['summary']['status'], 'PARTIAL')
        self.assertEqual(result['summary']['total_checked'], 10)
        self.assertTrue(any(item['category'] == '시계열 이상치' and item['error'] == 'timeout' for item in result['checks']))
        self.assertTrue(any(item['category'] == '카테고리별 특성' and item['checked'] == 10 for item in result['checks']))

    def test_bad_timeseries_rule_does_not_hide_next_rule_or_category(self):
        common = {'product_line': 'market', 'date_column': 'created_at', 'check_type': 'price',
                  'detail_name': 'next', 'detail_code': 'next', 'error_message': '', 'query': 'SELECT id'}
        rules = [{**common, 'table_name': 'forbidden', 'detail_name': 'bad', 'detail_code': 'bad'},
                 {**common, 'table_name': 'safe'}]
        self.env['load_timeseries_rules'] = lambda **kwargs: rules
        def validate(table):
            if table != 'safe':
                raise ValueError('invalid table')
        self.env['_validate_table_name'] = validate
        self.env['apply_tv_validation_scope'] = lambda query, *args, **kwargs: query
        self.env['_count_timeseries_anomalies'] = lambda *args: 0
        self.cursor.fetchone = lambda: (10,)
        self.env['validate_all_category_specs'] = lambda target: [{
            'section_code': 'market', 'section_name': 'Market', 'description': '',
            'total': 4, 'anomaly': 0, 'rules': [{'rule_id': 1}], 'has_error': False,
        }]
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'market'}))
        self.assertEqual(result['summary']['status'], 'PARTIAL')
        self.assertEqual(result['summary']['total_checked'], 14)
        self.assertTrue(any(item['name'] == 'bad' and item['status'] == 'ERROR' for item in result['checks']))
        self.assertTrue(any(item['name'] == 'next' and item['checked'] == 10 for item in result['checks']))
        self.assertTrue(any(item['name'] == 'Market' and item['checked'] == 4 for item in result['checks']))

    def test_healthy_zero_is_ok(self):
        self.env['validate_all_category_specs'] = lambda target: [{
            'section_code': 'tv', 'section_name': 'TV', 'description': '',
            'total': 0, 'anomaly': 0, 'rules': [{'rule_id': 1}], 'has_error': False,
        }]
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'tv', 'section': 'category_spec'}))
        self.assertEqual(result['summary']['status'], 'OK')
        self.assertEqual(result['summary']['total_checked'], 0)
        self.assertEqual([item['status'] for item in result['checks']], ['OK'])

    def test_all_failed_has_error_status_and_partial_flag(self):
        self.env['validate_all_category_specs'] = lambda target: [{
            'section_code': 'tv', 'section_name': 'TV', 'description': '',
            'total': 0, 'anomaly': 0, 'rules': [], 'has_error': True, 'errors': ['timeout'],
        }]
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'tv', 'section': 'category_spec'}))
        self.assertEqual(result['summary']['status'], 'ERROR')
        self.assertTrue(result['summary']['partial'])
        self.assertEqual(result['checks'][0]['error'], 'timeout')

    def test_category_partial_preserves_success_counts(self):
        self.env['validate_all_category_specs'] = lambda target: [{
            'section_code': 'tv', 'section_name': 'TV', 'description': '',
            'total': 10, 'anomaly': 2, 'rules': [{'rule_id': 1}], 'has_error': True,
        }]
        result = self.env['layer_stats'](SimpleNamespace(GET={'date': '2026-11-30', 'type': 'tv', 'section': 'category_spec'}))
        self.assertEqual(result['summary']['status'], 'PARTIAL')
        self.assertTrue(result['summary']['partial'])
        self.assertEqual(result['summary']['total_checked'], 10)
        self.assertEqual(result['summary']['failed'], 2)
        self.assertEqual([item['status'] for item in result['checks']], ['ERROR', 'WARNING'])

class RuleLoaderTests(unittest.TestCase):
    def test_loaders_release_connection_after_query_error(self):
        source = Path('apps/dx/dx_layer3/dashboard/services.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {'_crossfield_cursor', '_load_timeseries_rules_uncached', '_load_category_rules_uncached'}]
        class Cursor:
            closed = False
            def execute(self, *args):
                raise RuntimeError('query failed')
            def close(self):
                self.closed = True
        class Connection:
            closed = False
            def __init__(self):
                self.value = Cursor()
            def cursor(self):
                return self.value
            def close(self):
                self.closed = True
        for name in ('_load_timeseries_rules_uncached', '_load_category_rules_uncached'):
            connection = Connection()
            env = {'contextmanager': contextmanager, 'get_dx_connection': lambda: connection,
                   'dx_table': lambda table: table, 'log_error': lambda error: None,
                   'raise_if_read_timeout': raise_if_read_timeout}
            exec(compile(ast.Module(body=functions, type_ignores=[]), '<isolated-loaders>', 'exec'), env)
            with self.assertRaises(RuntimeError):
                env[name](strict=True)
            self.assertTrue(connection.closed, name)
            self.assertTrue(connection.value.closed, name)


class CrossfieldRuleTests(unittest.TestCase):
    def test_invalid_query_is_only_strict_for_dashboard(self):
        source = Path('apps/dx/dx_layer3/dashboard/services.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name == 'execute_crossfield_query']
        env = {}
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<isolated-crossfield>', 'exec'), env)
        for query in ('', 'DELETE FROM example'):
            rule = {'rule_id': 'a', 'query': query}
            self.assertEqual(env['execute_crossfield_query'](rule, 'tv', 'day', date(2026, 11, 30)), (0, []))
            with self.assertRaises(ValueError):
                env['execute_crossfield_query'](rule, 'tv', 'day', date(2026, 11, 30), strict=True)


class CategoryServiceTests(unittest.TestCase):
    def test_timeout_rule_preserves_success_and_reason(self):
        source = Path('apps/dx/dx_layer3/dashboard/services.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {'dashboard_error_reason', 'validate_all_category_specs'}]
        class QueryCanceled(Exception):
            pgcode = '57014'
        class CategoryCursor:
            description = [('id',)]
            def execute(self, query, params=None):
                if 'broken' in query:
                    raise QueryCanceled()
            def fetchone(self):
                return (10,)
            def fetchall(self):
                return [(1,), (2,)]
            def close(self):
                pass
        cursor = CategoryCursor()
        connection = SimpleNamespace(cursor=lambda: cursor, rollback=lambda: None, close=lambda: None)
        rules = [dict(rule_id=i, section_code='tv', table_name='tv_retail_com',
                      date_column='crawl_datetime', query=query)
                 for i, query in enumerate(('SELECT id FROM {table}', 'SELECT broken FROM {table}'))]
        env = {'load_category_rules': lambda **kwargs: rules, 'get_dx_connection': lambda: connection,
               'get_category_display_name': lambda *args: 'TV', 'get_category_description': lambda *args: '',
               'validate_table_name': lambda *args: None, 'get_tv_validation_condition': lambda: 'TRUE',
               'rule_source_date': lambda target, table: target, 'apply_tv_retail_am_filter': lambda query, *args: query,
               'validate_select_query': lambda query: True, 'log_error': lambda error: None,
               'count_category_anomalies': lambda cursor, query, params, table, product: (cursor.execute(query, params), len(cursor.fetchall()))[1]}
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<isolated-services>', 'exec'), env)
        result = env['validate_all_category_specs'](date(2026, 11, 30))[0]
        self.assertEqual((result['total'], result['anomaly']), (10, 2))
        self.assertEqual(result['errors'], ['timeout'])
        self.assertEqual(len(result['rules']), 1)


if __name__ == '__main__':
    unittest.main()
