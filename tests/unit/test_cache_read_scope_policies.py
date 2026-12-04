"""Offline cache read scope contracts; synthetic views, no external database."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
if not settings.configured:
    settings.configure(DEBUG=False, BASE_DIR=Path('.'), SECRET_KEY='offline',
                       MONITORING_CACHE_ENABLED=True, ALLOWED_HOSTS=['testserver'])

from django.http import JsonResponse
from django.test import RequestFactory, override_settings
from apps.common import cache_read_scopes as scopes
from apps.common import monitoring_cache as cache
from apps.common.subsidiaries import region_of


class ReadScopesTests(unittest.TestCase):
    def request(self, **query):
        request = RequestFactory().get('/local', query)
        request.user = types.SimpleNamespace(is_authenticated=True)
        return request

    def test_only_proven_country_and_null_categories_are_scoped(self):
        self.assertEqual(scopes.layer1_country_request(self.request(country='SEM')), (region_of('SEM'), 1))
        self.assertEqual(scopes.layer1_country_request(self.request(country='unknown')), (None, 1))
        for table in ('sem_tv_retail', 'tv_retail', 'not_registered'):
            self.assertEqual(scopes.l2_null_request(self.request(section='null_validation', table=table)), (None, 2))
        self.assertIsNone(scopes.l2_null_request(self.request(section='anomaly_validation', table='sem_tv_retail')))
        self.assertEqual(scopes.layer3_request(self.request(type='sem_tv')), (None, 3))
        self.assertEqual(scopes.sem_layer1_request(self.request()), (region_of('SEM'), 1))

    def test_l3_real_cache_keeps_other_region_hit_and_invalidates_own(self):
        from apps.common.cache_scopes import write_scopes
        import json
        calls = []
        @cache.cached_monitoring_stats(scope=scopes.layer3_field_missing_request)
        def view(request):
            calls.append(1)
            return JsonResponse({'value': len(calls)})
        request = self.request(type='tv', retailer='Amazon')
        other = RequestFactory().post('/layer3/api/review/',
            data=json.dumps({'table_name': 'dx_seg.dx_seg_tv_retail_com'}), content_type='application/json')
        own = RequestFactory().post('/layer3/api/review/',
            data=json.dumps({'table_name': 'tv_retail_com'}), content_type='application/json')
        self.assertNotEqual(region_of('SEA'), region_of('SEG'))
        self.assertTrue(write_scopes(other))
        self.assertTrue(write_scopes(own))
        with tempfile.TemporaryDirectory() as temp, override_settings(MONITORING_CACHE_DIR=Path(temp)):
            self.assertEqual(view(request).content, b'{"value": 1}')
            cache.invalidate_monitoring_cache(write_scopes(other))
            self.assertEqual(view(request).content, b'{"value": 1}')
            cache.invalidate_monitoring_cache(write_scopes(own))
            self.assertEqual(view(request).content, b'{"value": 2}')
        self.assertEqual(scopes.layer3_field_missing_request(self.request(type='unknown')), (None, 3))
        self.assertEqual(scopes.layer3_cross_field_request(self.request(type='seg_tv')), (region_of('SEG'), 3))
        self.assertEqual(scopes.layer3_cross_field_request(self.request(type='unknown')), (None, 3))
        self.assertEqual(scopes.layer3_field_missing_detection_request(self.request(type='tv', product_line='sem_tv')), (region_of('SEA'), 3))
        self.assertEqual(scopes.layer3_field_missing_by_field_request(self.request(type='sem_tv')), (region_of('SEA'), 3))

    def test_null_scope_never_loads_category_config(self):
        resolver = types.ModuleType('apps.dx.dx_layer2.null_validation.services')
        resolver.resolve_stats_category = lambda value: self.fail('scope must not access category resolver')
        with patch.dict(sys.modules, {'apps.dx.dx_layer2.null_validation.services': resolver}):
            self.assertEqual(scopes.l2_null_request(self.request(section='null_validation', table='sem_tv_retail')), (None, 2))

    def test_real_cache_uses_the_callback_scope(self):
        calls = []
        @cache.cached_monitoring_stats(scope=scopes.l2_null_request)
        def view(request):
            calls.append(1)
            return JsonResponse({'value': len(calls)})
        request = self.request(section='null_validation', table='sem_tv_retail')
        sem_region = region_of('SEM')
        with tempfile.TemporaryDirectory() as temp, override_settings(MONITORING_CACHE_DIR=Path(temp)):
            self.assertEqual(view(request).content, b'{"value": 1}')
            cache.invalidate_monitoring_cache([(sem_region, 1)])
            self.assertEqual(view(request).content, b'{"value": 1}')
            cache.invalidate_monitoring_cache([(sem_region, 2)])
            self.assertEqual(view(request).content, b'{"value": 2}')


if __name__ == '__main__':
    unittest.main()

