import importlib.util
import sys
import types
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytz


class ScheduleTimezoneTests(unittest.TestCase):
    def test_lazy_initialization_and_dst_conversion(self):
        db = types.ModuleType('apps.common.db')
        db.execute_dx_query = db.dx_table = lambda *args, **kwargs: None
        cache = types.ModuleType('apps.common.monitoring_cache')
        cache.invalidate_monitoring_cache = cache.monitoring_cached_value = lambda *args, **kwargs: None
        path = Path(__file__).resolve().parents[2] / 'apps/common/dx_schedules.py'
        spec = importlib.util.spec_from_file_location('isolated_dx_schedules', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'apps.common.db': db, 'apps.common.monitoring_cache': cache}):
            with patch.object(pytz, 'timezone', wraps=pytz.timezone) as timezone:
                spec.loader.exec_module(module)
                timezone.assert_not_called()
                self.assertEqual(module.us_to_kst(4, date(2026, 1, 15)), (18, False, False))
                self.assertEqual(module.us_to_kst(4, date(2026, 7, 15)), (17, False, True))
                self.assertEqual(module.us_to_kst(24, date(2026, 7, 15)), (13, False, True))
                self.assertEqual(module.us_to_kst(20, date(2026, 7, 15)), (9, True, True))
                self.assertEqual(timezone.call_count, 8)


if __name__ == '__main__':
    unittest.main()
