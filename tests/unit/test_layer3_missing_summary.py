"""Offline tests for the L3 batched retailer endpoint."""
import json
import os
import sys
import threading
import types
import unittest
from unittest.mock import patch

from django.conf import settings
if not settings.configured:
    settings.configure(DEBUG=False, BASE_DIR='.', SECRET_KEY='offline', INSTALLED_APPS=[])
config = types.ModuleType('config.config')
config.DB_CONFIG = {}
config.DB_CONFIG_V2 = {}
sys.modules.setdefault('config.config', config)

from django.http import JsonResponse, QueryDict
from apps.dx.dx_layer3.field_missing import api


class BatchSummaryTests(unittest.TestCase):
    def test_non_sea_products_never_reach_field_missing_queries(self):
        from django.test import RequestFactory
        from apps.dx.dx_layer3.urls import field_missing_read, urlpatterns

        routes = [route for route in urlpatterns if str(route.pattern).startswith('api/field-missing')]
        self.assertEqual(len(routes), 5)
        for route in routes:
            for key in ('product_line', 'type'):
                for product in ('sem_tv', 'seib_tv'):
                    request = RequestFactory().get('/', {key: product})
                    self.assertEqual(route.callback(request).status_code, 404)
        view = field_missing_read(lambda request: JsonResponse({'success': True}))
        for product in ('tv', 'sea_ref', 'sea_ldy', 'ref', 'ldy'):
            self.assertEqual(view(RequestFactory().get('/', {'type': product})).status_code, 200)

    def test_new_endpoint_is_disabled_by_default(self):
        request = types.SimpleNamespace(GET=QueryDict('date=2026-12-02&type=tv'))
        with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
            self.assertEqual(api.field_missing_summary(request).status_code, 404)

    def test_concurrent_calls_keep_success_and_errors_separate(self):
        barrier = threading.Barrier(3)
        def one(date, product, retailer):
            barrier.wait(timeout=3)
            if retailer == 'B':
                raise RuntimeError('injected error')
            return {'summary': {'total_missing_cases': {'A': 3, 'C': 0}[retailer]},
                    'missing_fields': [retailer]}
        request = types.SimpleNamespace(GET=QueryDict('date=2026-12-02&type=tv'))
        with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'}), \
             patch.object(api.services, 'get_field_missing_retailers', return_value=['A', 'B', 'C']), \
             patch.object(api, '_field_missing_result', side_effect=one), \
             patch.object(api, 'log_error'):
            response = api.field_missing_summary(request)
        data = json.loads(response.content)
        self.assertTrue(data['partial'])
        self.assertEqual(data['retailers']['A']['summary']['total_missing_cases'], 3)
        self.assertEqual(data['retailers']['B']['error'], '조회 실패')
        self.assertEqual(data['retailers']['C']['missing_fields'], ['C'])

if __name__ == '__main__':
    unittest.main()
