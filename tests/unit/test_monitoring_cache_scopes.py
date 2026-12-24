"""Scoped cache invalidation integration tests using temporary cache files only."""
import json
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from django.http import JsonResponse
from django.test import RequestFactory, override_settings
from apps.common import monitoring_cache as cache

class ScopedCacheContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = override_settings(MONITORING_CACHE_DIR=self.tmp.name, MONITORING_CACHE_ENABLED=True,
                                          DEBUG=False, DX_MONITORING_CACHE_TTL_BY_LAYER={2: 10, 4: 30})
        self.settings.enable()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.settings.disable)
        self.addCleanup(cache._backend.cache_clear)
        self.factory = RequestFactory()

    def value(self, scope, loader=None):
        return cache.monitoring_cached_value('scoped-contract', [str(scope)], loader, scope=scope)

    def seed(self):
        for scope in (('americas', 2), ('americas', 4), ('global', 2), (None, 2), ('global', 4)):
            self.value(scope, lambda: 'before')

    def test_region_invalidation_includes_layer4_and_all_region(self):
        self.seed()
        cache.invalidate_monitoring_cache(scopes=(('americas', 2), ('americas', 4)))
        for scope in (('americas', 2), ('americas', 4), (None, 2)):
            self.assertIsNone(self.value(scope), scope)
        for scope in (('global', 2), ('global', 4)):
            self.assertEqual(self.value(scope), 'before', scope)

    def test_global_invalidation_clears_every_scope(self):
        self.seed()
        cache.invalidate_monitoring_cache()
        for scope in (('americas', 2), ('americas', 4), ('global', 2), (None, 2), ('global', 4)):
            self.assertIsNone(self.value(scope), scope)

    def test_inflight_result_is_not_stored_after_scoped_write(self):
        scope = ('americas', 2)
        def load():
            cache.invalidate_monitoring_cache(scopes=(scope,))
            return 'inflight'
        self.assertEqual(self.value(scope, load), 'inflight')
        self.assertIsNone(self.value(scope))
        self.assertEqual(self.value(scope, lambda: 'fresh'), 'fresh')

    def test_ttl_is_per_layer(self):
        now = time.time()
        with patch('time.time', return_value=now):
            self.value(('americas', 2), lambda: 'l2')
            self.value(('americas', 4), lambda: 'l4')
        with patch('time.time', return_value=now + 11):
            self.assertIsNone(self.value(('americas', 2)))
            self.assertEqual(self.value(('americas', 4)), 'l4')
        with patch('time.time', return_value=now + 31):
            self.assertIsNone(self.value(('americas', 4)))

    def test_excluded_path_keeps_caches(self):
        self.seed()
        middleware = cache.MonitoringCacheInvalidationMiddleware(lambda request: JsonResponse({'ok': True}))
        middleware(self.factory.post('/dx/layer2/api/admin-review/check/'))
        for scope in (('americas', 2), ('americas', 4), ('global', 2), (None, 2), ('global', 4)):
            self.assertEqual(self.value(scope), 'before', scope)

    def test_column_memo_writes_invalidate_report_cache(self):
        middleware = cache.MonitoringCacheInvalidationMiddleware(lambda request: JsonResponse({'ok': True}))
        path = '/dx/layer1/api/column-statistics/notes/'
        for request in (self.factory.post(path, {'country': 'SEA'}),
                        self.factory.post(path, {'country': 'SEA'}, content_type='application/json')):
            self.seed()
            self.value((None, 4), lambda: 'before')
            middleware(request)
            self.assertIsNone(self.value((None, 4)))
            self.assertIsNone(self.value(('americas', 4)))
            self.assertEqual('before', self.value(('global', 4)))
            self.assertEqual('before', self.value(('americas', 2)))

    def test_failed_unclassified_write_invalidates_before_and_after(self):
        self.seed()
        def fail(request):
            self.assertIsNone(self.value(('americas', 2)))
            self.value(('americas', 2), lambda: 'during')
            raise RuntimeError('write failed')
        middleware = cache.MonitoringCacheInvalidationMiddleware(fail)
        with self.assertRaises(RuntimeError):
            middleware(self.factory.post('/dx/unknown/write/'))
        self.assertIsNone(self.value(('americas', 2)))
        self.assertIsNone(self.value(('global', 4)))

    def test_zero_ttl_never_caches(self):
        scope = ('americas', 2)
        self.value(scope, lambda: 'previous TTL')
        with override_settings(DX_MONITORING_CACHE_TTL_BY_LAYER={2: 0}):
            self.assertEqual(self.value(scope, lambda: 'loaded'), 'loaded')
            self.assertIsNone(self.value(scope))

    def test_overlapping_scoped_invalidations_both_survive(self):
        self.seed()
        barrier = threading.Barrier(2)
        errors = []
        def write(scope):
            try:
                barrier.wait(timeout=5)
                cache.invalidate_monitoring_cache(scopes=(scope,))
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=write, args=(scope,)) for scope in (('americas', 2), ('global', 4))]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=10)
        self.assertFalse(errors)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertIsNone(self.value(('americas', 2)))
        self.assertIsNone(self.value(('global', 4)))
        self.assertEqual(self.value(('global', 2)), 'before')

    def test_decorated_response_is_invalidated_by_scoped_write(self):
        calls = []
        @cache.cached_monitoring_stats(scope=('americas', 2))
        def view(request):
            calls.append(1)
            return JsonResponse({'count': len(calls)})
        request = self.factory.get('/dx/layer2/api/stats/?section=null_validation')
        request.user = SimpleNamespace(is_authenticated=True)
        self.assertEqual(json.loads(view(request).content)['count'], 1)
        self.assertEqual(json.loads(view(request).content)['count'], 1)
        cache.invalidate_monitoring_cache(scopes=(('americas', 2),))
        self.assertEqual(json.loads(view(request).content)['count'], 2)
        self.assertEqual(json.loads(view(request).content)['count'], 2)

    def test_scoped_null_review_write_invalidates_expected_regions(self):
        self.seed()
        seen = []
        def write(request):
            seen.append(self.value(('americas', 2)))
            self.value(('americas', 2), lambda: 'during')
            return JsonResponse({'ok': True})
        middleware = cache.MonitoringCacheInvalidationMiddleware(write)
        request = self.factory.post('/dx/layer2/api/null-review/',
            data=json.dumps({'table_name': 'public.ref_retail_com', 'correction_type': 'null'}),
            content_type='application/json')
        middleware(request)
        self.assertEqual(seen, [None])
        for scope in (('americas', 2), ('americas', 4), (None, 2)):
            self.assertIsNone(self.value(scope), scope)
        for scope in (('global', 2), ('global', 4)):
            self.assertEqual(self.value(scope), 'before', scope)

    def test_overlapping_middleware_writes_discard_intermediate_cache(self):
        self.seed()
        inside = threading.Barrier(3)
        release = threading.Event()
        errors = []
        def write(request):
            inside.wait(timeout=5)
            if not release.wait(timeout=5):
                raise RuntimeError('writer timeout')
            return JsonResponse({'ok': True})
        middleware = cache.MonitoringCacheInvalidationMiddleware(write)
        def run():
            try:
                request = self.factory.post('/dx/layer2/api/null-review/',
                    data=json.dumps({'table_name': 'public.ref_retail_com', 'correction_type': 'null'}),
                    content_type='application/json')
                middleware(request)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads: thread.start()
        try:
            inside.wait(timeout=5)
            self.assertIsNone(self.value(('americas', 2)))
            self.value(('americas', 2), lambda: 'during')
        finally:
            release.set()
            for thread in threads: thread.join(timeout=10)
        self.assertFalse(errors)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertIsNone(self.value(('americas', 2)))
        self.assertEqual(self.value(('global', 2)), 'before')
