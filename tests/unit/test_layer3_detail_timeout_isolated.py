import ast
import unittest
from pathlib import Path
from unittest.mock import Mock
from apps.common.db_timeout import dx_statement_timeout, raise_if_read_timeout

class Cancelled(Exception):
    pgcode = '57014'

def load(path, name, extra=None):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    env = {'raise_if_read_timeout': raise_if_read_timeout, **(extra or {})}
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), env)
    return env[name]

class DetailTimeoutTests(unittest.TestCase):
    def test_normal_counts_and_sea_reviews_propagate_only_scoped_timeouts(self):
        for path, name, args in [
            ('apps/dx/dx_layer3/dashboard/services.py', '_read_crossfield_normal_counts', ('2026-12-02', None, None)),
            ('apps/dx/dx_layer3/field_missing/sea_services.py', '_normal_reviews', ('2026-12-02', 'x')),
        ]:
            fn = load(path, name)
            cursor = Mock(); cursor.execute.side_effect = Cancelled()
            self.assertEqual(fn(cursor, *args), {})
            with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor, *args)
            cursor.execute.side_effect = ValueError('ordinary')
            with dx_statement_timeout(20): self.assertEqual(fn(cursor, *args), {})

    def test_crossfield_rule_loader_does_not_hide_timeout(self):
        from contextlib import contextmanager
        cursor = Mock()
        @contextmanager
        def connection(value=None):
            yield cursor
        def cancel(_): raise Cancelled()
        path = 'apps/dx/dx_layer3/dashboard/services.py'
        uncached = load(path, '_load_crossfield_rules_uncached',
                        {'_crossfield_cursor': connection, '_read_crossfield_rules': cancel,
                         'log_error': lambda _: None})
        cached = load(path, '_cached_rules', {'rule_cache_enabled': lambda: False})
        fn = load(path, 'load_crossfield_rules',
                  {'_load_crossfield_rules_uncached': uncached, '_cached_rules': cached})
        self.assertEqual(fn(), [])
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn()
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor)

    def test_category_summary_timeout_does_not_drop_rule(self):
        path = 'apps/dx/dx_layer3/category_spec/services.py'
        fn = load(path, 'get_rules_summary', {'validate_table_name': lambda _: None, 'log_error': lambda _: None})
        rule = {'section_code': 'test', 'table_name': 'example', 'query': 'SELECT 1'}
        cursor = Mock(); cursor.execute.side_effect = Cancelled()
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor, '2026-12-02', 'test', [rule])
        cursor.connection.rollback.assert_called_once()
        cursor.execute.side_effect = ValueError('ordinary')
        with dx_statement_timeout(20):
            result = fn(cursor, '2026-12-02', 'test', [dict(rule, rule_id=4, detail_name='Rule')])
        self.assertEqual(result, [{'rule_id': 4, 'detail_code': None, 'detail_name': 'Rule', 'error': 'query_failed'}])

        for missing in (None, '', '  '):
            result = fn(cursor, '2026-12-02', 'test', [dict(rule, query=missing)])
            self.assertEqual(result[0]['error'], 'query_missing')

    def test_timeseries_missing_query_is_distinct_from_disabled_hhp(self):
        from datetime import date, timedelta
        path = 'apps/dx/dx_layer3/time_series/services.py'
        fn = load(path, 'get_time_series_detail', {
            '_RULES_TABLE': 'rules',
            'timedelta': timedelta,
            '_validate_table_name': lambda _: None,
            'apply_tv_validation_scope': lambda query, table, **kwargs: query,
        })
        cursor = Mock()
        for query in (None, '', '   '):
            cursor.fetchone.return_value = ('tv_retail_com', 'crawl_datetime', query)
            result = fn(cursor, date(2026, 12, 2), 'active')
            self.assertEqual(500, result['status_code'])
            self.assertIn('error', result)
        cursor.fetchone.return_value = ('hhp_retail_com', 'crawl_datetime', None)
        self.assertEqual(fn(cursor, date(2026, 12, 2), 'hhp'), {'items': [], 'total': 0, 'anomaly_count': 0})

    def test_category_summary_retains_successful_rules_and_reports_failed_rules(self):
        from contextlib import nullcontext
        from datetime import datetime
        from types import SimpleNamespace
        success = {'rule_id': 1, 'total': 20, 'anomaly': 0}
        failure = {'rule_id': 2, 'detail_name': 'Rule', 'error': 'query_failed'}
        summary = Mock(return_value=[success, failure])
        fn = load('apps/dx/dx_layer3/category_spec/api.py', 'category_spec_detail', {
            'datetime': datetime,
            'services': SimpleNamespace(resolve_target_category=lambda *args: ('test', []), get_rules_summary=summary),
            'dx_connection': lambda: nullcontext((None, None)),
            'JsonResponse': lambda data, status=200: (status, data),
            'rule_date_mapping': lambda *args: {},
            'log_error': lambda _: None,
            'safe_error': lambda error, **extra: (500, {'error': str(error)}),
        })
        request = SimpleNamespace(GET={'date': '2026-12-02', 'mode': 'summary'})
        status, data = fn(request)
        self.assertEqual(200, status)
        self.assertTrue(data['partial'])
        self.assertEqual([success], data['rule_summary'])
        self.assertEqual([failure], data['failed_rules'])
        self.assertEqual(0, data['total_anomalies'])
        summary.return_value = [failure]
        status, data = fn(request)
        self.assertEqual(500, status)
        self.assertIn('error', data)
        self.assertEqual([failure], data['failed_rules'])
        self.assertNotIn('total_anomalies', data)
        summary.return_value = []
        status, data = fn(request)
        self.assertEqual(200, status)
        self.assertEqual(0, data['total_anomalies'])
        self.assertNotIn('partial', data)

if __name__ == '__main__': unittest.main()
