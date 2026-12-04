import importlib.util
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


class CollectionScheduleCacheTests(unittest.TestCase):
    def setUp(self):
        db = ModuleType('apps.common.db')
        db.dx_table = lambda name: name
        db.execute_dx_query = self.query = Mock()
        cache = ModuleType('apps.common.monitoring_cache')
        cache.monitoring_cached_value = lambda namespace, identity, loader, **options: loader()
        cache.invalidate_monitoring_cache = self.invalidate = Mock()
        source = Path(__file__).resolve().parents[2] / 'apps/common/dx_schedules.py'
        spec = importlib.util.spec_from_file_location('dx_schedules_under_test', source)
        self.schedules = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {db.__name__: db, cache.__name__: cache}):
            spec.loader.exec_module(self.schedules)
        self.now = 100.0
        self.schedules.monotonic = lambda: self.now

    def test_cold_failure_retries_and_caches_a_real_empty_result(self):
        self.query.side_effect = [OSError('temporary failure'), []]

        with self.assertLogs('dx_schedules_under_test', level='WARNING'):
            self.assertEqual(self.schedules.load_collection_schedules(), [])
        with self.assertRaises(self.schedules.CollectionScheduleUnavailable):
            self.schedules.load_collection_schedules(required=True)
        self.assertEqual(self.query.call_count, 1)
        self.now += 5
        self.assertEqual(self.schedules.load_collection_schedules(required=True), [])
        self.assertEqual(self.schedules.load_collection_schedules(), [])
        self.assertEqual(self.query.call_count, 2)

    def test_failed_reload_keeps_last_result_and_retries(self):
        schedule = self.schedules
        row = dict.fromkeys((
            'check_group', 'check_type', 'check_name', 'category', 'schedule_type',
            'schedule_value', 'us_start_hour', 'retailer', 'expected_count',
            'country', 'collection_duration_min', 'view_table_name',
            'sort_order', 'description',
        ))
        row.update(check_type='retail', us_start_hour='10', collection_duration_min='60')
        self.query.side_effect = [[row], OSError('temporary failure'), []]

        before = schedule.load_collection_schedules()
        self.assertEqual(before[0]['us_start_hour'], 10)
        with self.assertLogs('dx_schedules_under_test', level='WARNING'):
            self.assertEqual(schedule.reload_schedules(), before)
        self.assertEqual(schedule.load_collection_schedules(required=True), before)
        self.assertEqual(self.query.call_count, 2)
        self.now += 5
        self.assertEqual(schedule.load_collection_schedules(), [])
        self.assertEqual(schedule.load_collection_schedules(), [])
        self.assertEqual(self.query.call_count, 3)
        self.invalidate.assert_called_once_with()

    def test_admin_reload_can_retry_during_failure_backoff(self):
        self.query.side_effect = [OSError('temporary failure'), []]

        with self.assertLogs('dx_schedules_under_test', level='WARNING'):
            with self.assertRaises(self.schedules.CollectionScheduleUnavailable):
                self.schedules.load_collection_schedules(required=True)
        self.assertEqual(self.schedules.reload_schedules(), [])
        self.assertEqual(self.schedules.load_collection_schedules(required=True), [])
        self.assertEqual(self.query.call_count, 2)

    def test_shared_cold_reuse_and_bounded_refresh(self):
        shared = {'value': None, 'expires': 0}
        def cache(namespace, identity, loader, refresh=False, **options):
            if refresh or shared['value'] is None or self.now >= shared['expires']:
                shared['value'] = loader()
                shared['expires'] = self.now + 60
            return shared['value']

        self.schedules.monitoring_cached_value = cache
        self.query.side_effect = [[], []]
        self.assertEqual(self.schedules.load_collection_schedules(), [])
        self.schedules._schedules_cache = None  # another process starts cold
        self.schedules._schedules_reload_at = 0
        self.now += 59
        self.assertEqual(self.schedules.load_collection_schedules(), [])
        self.assertEqual(self.query.call_count, 1)
        self.now += 5
        self.assertEqual(self.schedules.load_collection_schedules(), [])
        self.assertEqual(self.query.call_count, 2)

    def test_failed_admin_refresh_retries_against_db_not_old_shared_value(self):
        calls = []
        def cache(namespace, identity, loader, refresh=False, **options):
            calls.append(refresh)
            return loader() if refresh else []

        self.schedules.monitoring_cached_value = cache
        self.query.side_effect = [OSError('temporary failure'), []]
        self.schedules.load_collection_schedules()
        with self.assertLogs('dx_schedules_under_test', level='WARNING'):
            self.schedules.reload_schedules()
        self.now += 5
        self.schedules.load_collection_schedules()
        self.assertEqual(calls, [False, True, True])
