import os
import unittest
from datetime import date
from unittest.mock import patch
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
from apps.dx.dx_layer3.field_missing import services, sea_services

class FailingCursor:
    def execute(self, sql, params=None):
        if 'monitoring_corrections' in sql:
            raise RuntimeError('review lookup failed')
    def fetchall(self):
        return []

class FieldMissingFailureTests(unittest.TestCase):
    def test_tv_review_failure_propagates(self):
        with patch.object(services, 'get_field_missing_excluded_columns', return_value=[]), \
             patch.object(services, 'get_missing_exclude_conditions', return_value=[]):
            with self.assertRaisesRegex(RuntimeError, 'review lookup failed'):
                services.field_missing_detection(FailingCursor(), date(2026, 11, 1), 'tv', 'Amazon', {'Amazon': ['price']})

    def test_sea_review_failure_propagates(self):
        with patch.object(sea_services, '_load_latest_rows', return_value=[]):
            with self.assertRaisesRegex(RuntimeError, 'review lookup failed'):
                sea_services.field_missing_detection(FailingCursor(), date(2026, 11, 1), 'sea_ref', 'Bestbuy')

    def test_sem_review_failure_propagates_when_findings_exist(self):
        stats = {'prev_count': 1, 'findings': [{'target_rows': [{'id': 1}]}]}
        with patch.object(sea_services, '_load_latest_rows', return_value=[]), \
             patch.object(sea_services, '_classify_missing', return_value={'price': stats}):
            with self.assertRaisesRegex(RuntimeError, 'review lookup failed'):
                sea_services.field_missing_detection(FailingCursor(), date(2026, 11, 1), 'sem_tv', 'Walmart')

if __name__ == '__main__': unittest.main()
