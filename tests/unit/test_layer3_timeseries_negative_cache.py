import unittest
import os
from unittest.mock import patch
from apps.dx.dx_layer3.dashboard import api

class Cancelled(Exception):
    pgcode = '57014'

class Cursor:
    def __init__(self): self.fail=True; self.queries=[]
    def execute(self, sql, params=None):
        self.queries.append(sql)
        if sql == 'SELECT count':
            if self.fail: raise Cancelled()
    def fetchone(self): return (7,)

class TimeSeriesNegativeCacheTests(unittest.TestCase):
    def setUp(self):
        api._timeseries_timeouts.clear()
        self.env = patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)
    def test_timeout_only_cached_for_300_seconds_and_generation(self):
        cursor=Cursor()
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'), patch.object(api, 'monotonic', return_value=1):
            with self.assertRaises(Cancelled): api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
            cursor.fail=False
            with self.assertRaises(TimeoutError): api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
            self.assertEqual(cursor.queries.count('SELECT count'),1)
        with patch.object(api, 'monitoring_cache_generation', return_value='v2'), patch.object(api, 'monotonic', return_value=2):
            self.assertEqual(api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',)),7)
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'), patch.object(api, 'monotonic', return_value=302):
            self.assertEqual(api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',)),7)
        self.assertEqual(cursor.queries.count('SELECT count'),3)

    def test_non_timeout_is_never_cached(self):
        cursor=Cursor()
        original=cursor.execute
        def execute(sql, params=None):
            if sql == 'SELECT bad': raise ValueError('bad rule')
            return original(sql, params)
        cursor.execute=execute
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'):
            for _ in range(2):
                with self.assertRaises(ValueError): api._count_timeseries_anomalies(cursor,'SELECT bad',())
        self.assertEqual(api._timeseries_timeouts,{})

    def test_forced_refresh_retries_and_clears_cached_timeout(self):
        cursor = Cursor()
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'), patch.object(api, 'monotonic', return_value=1):
            with self.assertRaises(Cancelled):
                api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
            cursor.fail = False
            self.assertEqual(api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',), True), 7)
            self.assertEqual(api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',)), 7)
        self.assertEqual(cursor.queries.count('SELECT count'), 3)

    def test_failed_forced_refresh_keeps_timeout(self):
        cursor = Cursor()
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'), patch.object(api, 'monotonic', return_value=1):
            for refresh in (False, True):
                with self.assertRaises(Cancelled):
                    api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',), refresh)
            with self.assertRaises(TimeoutError):
                api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
        self.assertEqual(cursor.queries.count('SELECT count'), 2)

    def test_success_does_not_clear_newer_concurrent_timeout(self):
        cursor = Cursor()
        with patch.object(api, 'monitoring_cache_generation', return_value='v1'), patch.object(api, 'monotonic', return_value=1):
            with self.assertRaises(Cancelled):
                api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
            cursor.fail = False
            original = cursor.execute
            def execute(sql, params=None):
                original(sql, params)
                if sql == 'SELECT count':
                    api._timeseries_timeouts[('v1', sql, ('date',))] = 999
            cursor.execute = execute
            self.assertEqual(api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',), True), 7)
            with self.assertRaises(TimeoutError):
                api._count_timeseries_anomalies(cursor, 'SELECT count', ('date',))
