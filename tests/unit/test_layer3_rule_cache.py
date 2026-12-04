import tempfile
import os
import unittest
from unittest.mock import patch
from django.test import override_settings
from apps.common.monitoring_cache import invalidate_monitoring_cache, _backend
from apps.common.db_timeout import dx_statement_timeout
from apps.dx.dx_layer3.common.context import _load_sidebar_rules
from apps.dx.dx_layer3.dashboard import services

class SidebarRuleCacheTests(unittest.TestCase):
    def test_hit_invalidate_and_failure_not_cached(self):
        calls=[]
        def loader(*, strict=False):
            calls.append(strict)
            if len(calls) == 3: raise ValueError('failure')
            return [{'detail_name': str(len(calls))}]
        with patch.dict(os.environ, {'DX_RULE_CONFIG_CACHE': '1'}), tempfile.TemporaryDirectory() as directory, override_settings(DEBUG=False, MONITORING_CACHE_ENABLED=True, MONITORING_CACHE_DIR=directory), patch.object(services, '_load_timeseries_rules_uncached', side_effect=loader):
            loader = services.load_timeseries_rules
            first=_load_sidebar_rules(loader, [])
            self.assertEqual(services.load_timeseries_rules(strict=True), first)
            self.assertEqual(_load_sidebar_rules(loader, []), first)
            invalidate_monitoring_cache()
            self.assertNotEqual(_load_sidebar_rules(loader, []), first)
            invalidate_monitoring_cache()
            failures=[]
            with dx_statement_timeout(20):
                self.assertEqual(_load_sidebar_rules(loader, failures), [])
            self.assertEqual(failures, [True])
            self.assertEqual(_load_sidebar_rules(loader, [])[0]['detail_name'], '4')
            self.assertEqual(calls, [True] * 4)
            _backend.cache_clear()

    def test_supplied_cursor_bypasses_shared_snapshot(self):
        cursor = object()
        with patch.object(services, '_load_crossfield_rules_uncached', return_value=['transaction']) as read:
            self.assertEqual(services.load_crossfield_rules(cursor, strict=True), ['transaction'])
            read.assert_called_once_with(cursor, strict=True)

    def test_rule_cache_is_opt_in(self):
        with patch.dict(os.environ, {'DX_RULE_CONFIG_CACHE': '0'}), patch.object(services, '_load_timeseries_rules_uncached', side_effect=[[1], [2]]) as read:
            self.assertEqual(services.load_timeseries_rules(strict=True), [1])
            self.assertEqual(services.load_timeseries_rules(strict=True), [2])
            self.assertEqual(read.call_count, 2)
