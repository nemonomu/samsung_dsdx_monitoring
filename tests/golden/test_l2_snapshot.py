"""Check coverage before comparing the frozen L2 dashboard observations."""
import json
from datetime import date, timedelta
from pathlib import Path
import re
import unittest

HERE = Path(__file__).resolve().parent


class L2DashboardCoverage(unittest.TestCase):
    def test_all_days_have_both_rendered_sections_and_ordered_table_fingerprints(self):
        baseline = json.loads((HERE/'observed_l2_by_date_20261202.json').read_text(encoding='utf-8'))
        manifest = json.loads((HERE/'coverage.json').read_text(encoding='utf-8'))
        days = {'2026-12-02'} | {
            str(date.fromisoformat(start) + timedelta(days=offset))
            for start in manifest['date_matrix']['transitions'] for offset in (-1, 0, 1)
        }
        self.assertEqual(set(baseline), days)
        for day, sections in baseline.items():
            with self.subTest(day=day):
                self.assertIsInstance(sections, list)
                self.assertEqual([s['type'] for s in sections], ['null', 'duplicate'])
                for section in sections:
                    self.assertTrue(section['tables'])
                    self.assertIsInstance(section['total'], int)
                    for table in section['tables']:
                        self.assertTrue(table['name'])
                        self.assertTrue(re.fullmatch('[a-f0-9]{64}', table['sha256']))
