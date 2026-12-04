"""Synthetic checks for pure date contracts; no database or validation runs."""
import json
import unittest
from pathlib import Path

from datetime import date, timedelta

from apps.common.inspection_dates import resolve_monitoring_date, SOURCE_COUNTRY_BY_KEY
from apps.common.source_dates import source_date_value
from apps.common.null_review_evidence import uses_new_policy
from apps.common.sea_collection import homedepot_source_enabled
from tests.golden.compare import differences
from tests.golden.check_l3 import TRANSITIONS


class DatePolicyGoldenTests(unittest.TestCase):
    def test_fixed_date_contracts(self):
        fixture = json.loads(Path(__file__).with_name('date_policy.json').read_text(encoding='utf-8'))
        for expected in fixture['mappings']:
            with self.subTest(expected=expected):
                actual = resolve_monitoring_date(expected['inspection_date'], expected['country'], expected['source_key'])
                self.assertEqual([], differences(expected, actual))
        for case in fixture['source_values']:
            with self.subTest(case=case):
                self.assertEqual(case['expected'], source_date_value(case['input']))

    def test_policy_and_home_depot_boundaries(self):
        for country in ('SEA', 'SEDA', 'SEG', 'SIEL', 'SEM', 'TSE', 'SEIB', 'SEUK'):
            with self.subTest(country=country):
                self.assertFalse(uses_new_policy('2026-09-11', country))
                self.assertTrue(uses_new_policy('2026-09-12', country))
        self.assertFalse(homedepot_source_enabled('2026-09-19'))
        self.assertTrue(homedepot_source_enabled('2026-09-20'))

    def test_fixed_source_matrix_at_transition_boundaries(self):
        countries = ('SEA', 'SEDA', 'SEG', 'SIEL', 'SEM', 'TSE', 'SEIB', 'SEUK')
        keys = {f'{c.lower()}_{p}': c for c in countries for p in ('tv', 'ref', 'ldy')}
        keys.update({f'{c.lower()}_ldy_dryer': c for c in ('SEA', 'SEG', 'SEM', 'SEIB', 'SEUK')})
        self.assertEqual(keys, SOURCE_COUNTRY_BY_KEY)
        transitions = ('2026-09-12', '2026-09-20', '2026-10-04', '2026-10-09', '2026-10-11',
                       '2026-10-12', '2026-10-15', '2026-10-17', '2026-10-18',
                       '2026-10-25', '2026-10-26', '2026-10-29', '2026-10-30', '2026-11-01', '2026-11-22', '2026-11-27')
        for start in transitions:
            for delta in (-1, 0, 1):
                day = date.fromisoformat(start) + timedelta(days=delta)
                for key, country in keys.items():
                    with self.subTest(day=day, key=key):
                        offset = -1 if country in ('SEA', 'SEDA') else 0
                        expected = {'inspection_date': str(day), 'source_date': str(day + timedelta(days=offset)),
                                    'offset_days': offset, 'country': country, 'source_key': key}
                        self.assertEqual(expected, resolve_monitoring_date(day, country, key))

    def test_production_activation_dates_are_in_matrix(self):
        path = Path(__file__).with_name('production_source_activation_20261202.json')
        dates = set(json.loads(path.read_text(encoding='utf-8')))
        self.assertEqual(set(), dates - set(TRANSITIONS))


if __name__ == '__main__':
    unittest.main()
