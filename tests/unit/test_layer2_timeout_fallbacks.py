import unittest
from unittest.mock import patch
from django.http import JsonResponse
from django.test import RequestFactory
from apps.common.db_timeout import dx_statement_timeout
from apps.common import retail_columns as columns
from apps.dx.dx_layer2.null_validation import services, api

class QueryTimeout(Exception):
    pgcode = '57014'

class Layer2TimeoutFallbackTests(unittest.TestCase):
    def test_columns_timeout_propagates_only_inside_read_scope(self):
        cases = [('load_retail_columns', (), '_retail_columns_cache'),
                 ('load_tse_retail_columns', (), '_tse_retail_columns_cache'),
                 ('get_editable_columns', ('tv', 'Amazon'), None)]
        for name, args, cache in cases:
            with self.subTest(name=name), patch.object(columns, 'execute_dx_query', side_effect=QueryTimeout()), patch.object(columns, 'log_error'):
                if cache: setattr(columns, cache, None)
                getattr(columns, name)(*args)
                if cache: setattr(columns, cache, None)
                with dx_statement_timeout(20), self.assertRaises(QueryTimeout):
                    getattr(columns, name)(*args)
                if cache: setattr(columns, cache, None)

    def test_null_configuration_timeout_propagates(self):
        with patch.object(services, 'execute_dx_query', side_effect=QueryTimeout()), patch.object(services, 'log_error'), patch.object(services, '_null_check_config_cache', None):
            with dx_statement_timeout(20), self.assertRaises(QueryTimeout):
                services.load_null_check_config()

    def test_null_detail_category_timeout_returns_error(self):
        with patch.object(api, 'get_all_categories', side_effect=QueryTimeout()), patch.object(api, 'safe_error', return_value=JsonResponse({'error': 'timeout'}, status=500)):
            response = api.null_detail(RequestFactory().get('/?date=2026-12-01'))
        self.assertEqual(response.status_code, 500)

if __name__ == '__main__': unittest.main()
