import ast
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


def isolated_function(path, name, globals_):
    globals_.setdefault('phase2_enabled', lambda: True)
    globals_.setdefault('normalize_stats_error', lambda exc: 'timeout' if isinstance(exc, TimeoutError) or getattr(exc, 'pgcode', None) == '57014' else 'error')
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), globals_)
    return globals_[name]


class ErrorPropagationTests(unittest.TestCase):
    def test_sea_duplicate_timeout_keeps_successful_counts_and_marks_failure(self):
        path = 'apps/dx/dx_layer2/anomaly_validation/services.py'
        source = lambda product: {'source_key': product, 'product_key': product,
                                  'category': product.upper(), 'retailers': ['Bestbuy']}
        fetch = Mock(side_effect=[[1, 2], [3, 4], TimeoutError('timeout'), [5, 6]])
        g = {'date': date, 'resolve_monitoring_date': lambda *args: {
                'source_date': '2026-12-01', 'inspection_date': '2026-12-02', 'offset_days': -1},
             'SEA_DUPLICATE_SECTION_BY_PRODUCT': {'ref': 'sea_ref_retail', 'ldy': 'sea_ldy_retail', 'other': 'sea_other_retail'},
             'SEA_RETAIL_SOURCES': {'ref': source('ref'), 'ldy': dict(source('ldy'), retailers=['Bestbuy', 'Lowes']), 'other': source('other')},
             'costco_layer2': SimpleNamespace(costco=SimpleNamespace(enabled=lambda *a: True),
                 homedepot_dryer=SimpleNamespace(matches=lambda *a: False),
                 bestbuy_dryer=SimpleNamespace(matches=lambda *a: False)),
             'is_costco': lambda _: False, 'is_homedepot': lambda _: False,
             '_fetch_sea_duplicate_rows': fetch,
             'build_sea_duplicate_groups': lambda *args: [1],
             'get_status': lambda n: 'CRITICAL' if n else 'OK'}
        fn = isolated_function(path, '_append_sea_anomaly_stats', g)
        cursor = Mock()
        validation = {'tables': []}
        self.assertEqual(fn(cursor, date(2026, 12, 2), validation), 3)
        self.assertEqual(validation['tables'][0]['total_issues'], 1)
        self.assertEqual(validation['tables'][1]['status'], 'ERROR')
        self.assertEqual(validation['tables'][1]['error'], 'timeout')
        self.assertEqual(validation['tables'][1]['total_issues'], 1)
        self.assertEqual(len(validation['tables'][1]['retailers']), 1)
        self.assertTrue(validation['tables'][1]['partial'])
        self.assertEqual(validation['tables'][2]['total_issues'], 1)
        self.assertTrue(validation['load_error'])
        self.assertEqual(validation['failed_sources'], ['SEA'])
        self.assertTrue(all(call.kwargs == {'keys_only': True} for call in fetch.call_args_list))
        self.assertTrue(any('ROLLBACK TO SAVEPOINT' in call.args[0] for call in cursor.execute.call_args_list))
        g['phase2_enabled'] = lambda: False
        g['_fetch_sea_duplicate_rows'] = Mock(return_value=[1, 2])
        plain = {'tables': []}
        self.assertEqual(fn(Mock(), date(2026, 12, 2), plain, category='sea_ref_retail'), 1)
        self.assertEqual(g['_fetch_sea_duplicate_rows'].call_args.kwargs, {})

    def test_country_failure_keeps_completed_tables(self):
        path = 'apps/dx/dx_layer2/common/context.py'
        fn = isolated_function(path, 'append_stats_safely', {})
        result = {'tables': [{'table': 'earlier', 'total_issues': 5}]}
        def failed_source(cursor, day, validation):
            validation['tables'].append({'table': 'completed', 'total_issues': 2})
            raise TimeoutError('timeout')
        cursor = Mock()
        self.assertEqual(fn(cursor, date(2026, 12, 2), result, 'SEA', failed_source), 2)
        self.assertEqual(result['tables'][0]['total_issues'], 5)
        self.assertTrue(result['load_error'])
        self.assertEqual(result['failed_sources'], ['SEA'])
        self.assertTrue(any('ROLLBACK TO SAVEPOINT' in call.args[0] for call in cursor.execute.call_args_list))

    def test_tse_duplicate_timeout_does_not_skip_next_product(self):
        path = 'apps/dx/dx_layer2/anomaly_validation/services.py'
        sources = {'tv': {'section_code': 'tse_tv_retail', 'display_name': 'TSE TV'},
                   'ref': {'section_code': 'tse_ref_retail', 'display_name': 'TSE REF'}}
        g = {'TSE_SOURCE_CONFIG': sources,
             'get_tse_retailer_columns': lambda _: {'Retailer': {'retailer': 'Retailer'}},
             'tse_retailer_include_unassigned': lambda _: False,
             '_fetch_tse_duplicate_rows': Mock(side_effect=[TimeoutError('timeout'), [1, 2]]),
             'build_tse_duplicate_groups': lambda rows: [1],
             'get_status': lambda n: 'CRITICAL' if n else 'OK'}
        fn = isolated_function(path, '_append_tse_anomaly_stats', g)
        result = {'tables': []}
        self.assertEqual(fn(Mock(), date(2026, 12, 2), result), 1)
        self.assertEqual(result['tables'][0]['status'], 'ERROR')
        self.assertEqual(result['tables'][1]['total_issues'], 1)
        self.assertEqual(result['failed_sources'], ['TSE'])

    def test_null_timeout_marks_category_and_continues(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        config = {'first': {'display_name': 'First', 'checks': {}},
                  'second': {'display_name': 'Second', 'checks': {}}}
        no_match = SimpleNamespace(product_line_for=lambda _: False, append_null_stats=lambda *a, **k: 0)
        first = Mock(side_effect=[TimeoutError('timeout'), False, False, False])
        sem = SimpleNamespace(product_line_for=first, append_null_stats=lambda *a, **k: 0)
        g = {'load_null_check_config': lambda **kw: config, 'sem_validation': sem,
             'seg_validation': no_match, 'seda_null_validation': no_match,
             'seib_null_validation': no_match, 'seuk_null_validation': no_match,
             '_append_tse_null_stats': lambda *a, **k: 0,
             'append_stats_safely': lambda cursor, day, validation, name, fn, **kw: fn(cursor, day, validation, **kw),
             'log_error': lambda *a: None,
             'get_status': lambda n: 'OK', 'add_review_totals': lambda *a: None}
        fn = isolated_function(path, 'get_null_stats', g)
        validation, count = fn(Mock(), date(2026, 12, 2))
        self.assertEqual(count, 0)
        self.assertEqual(validation['status'], 'ERROR')
        self.assertEqual(validation['tables'][0]['table'], 'first')
        self.assertEqual(validation['tables'][0]['status'], 'ERROR')
        self.assertGreaterEqual(first.call_count, 2)

    def test_tse_null_timeout_preserves_other_results_and_records_failure(self):
        path = 'apps/dx/dx_layer2/null_validation/services.py'
        runtime = {'sources': {'tv': {'section_code': 'tse_tv_retail'}},
                   'load_columns': lambda **kwargs: {'tv': ['item']}}
        g = {'_get_tse_runtime': lambda: runtime, '_get_tse_null_tables': Mock(side_effect=TimeoutError()),
             'log_error': lambda *args: None}
        fn = isolated_function(path, '_append_tse_null_stats', g)
        validation = {'tables': [{'table': 'sea_ref_retail', 'total_issues': 3}]}
        self.assertEqual(fn(Mock(), date(2026, 12, 2), validation), 0)
        self.assertEqual(validation['tables'][0]['total_issues'], 3)
        self.assertTrue(validation['load_error'])
        self.assertEqual(validation['failed_sources'], ['TSE'])

if __name__ == '__main__':
    unittest.main()
