"""Offline L1 regression: named 2026-12-02 results replayed at policy boundaries."""
import copy
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from apps.common.inspection_dates import SOURCE_COUNTRY_BY_KEY
from tests.golden.compare import differences
from tests.golden.l1_replay import replay

HERE = Path(__file__).resolve().parent


class L1ReplayGoldenTests(unittest.TestCase):
    def test_saved_source_coverage_and_fixed_outputs(self):
        fixture = json.loads((HERE / 'l1_saved_inputs.json').read_text(encoding='utf-8'))
        expected = json.loads((HERE / 'l1_replay_expected.json').read_text(encoding='utf-8'))
        self.assertEqual(set(fixture['sources']), set(SOURCE_COUNTRY_BY_KEY))
        self.assertEqual(len(fixture['sources']), 29)
        self.assertTrue(all(fixture['sources'].values()))
        self.assertEqual(len(expected), 650)
        with patch('psycopg2.connect', side_effect=AssertionError('DB access forbidden')):
            actual = replay()
        self.assertEqual([], differences(expected, actual))
        self.assertEqual(actual['synthetic_receipt_states'],
                         {'pending_zero':'pending', 'pending_received':'waiting', 'complete_missing':'ready'})
        self.assertEqual(actual['synthetic_dday_cases']['before']['status'], 'scheduled')
        self.assertEqual(actual['synthetic_dday_cases']['after']['status'], 'uncollected')

    def test_named_source_fields_are_preserved_without_raw_count_inference(self):
        fixture = json.loads((HERE / 'l1_saved_inputs.json').read_text(encoding='utf-8'))
        source_file = HERE / 'l1_daily_source_20261202.json'
        self.assertEqual(hashlib.sha256(source_file.read_bytes()).hexdigest(), fixture['provenance']['source_sha256'])
        source = json.loads(source_file.read_text(encoding='utf-8'))
        by_type = {check['check_type']: check for check in source['checks']}
        for key, rows in fixture['sources'].items():
            country = SOURCE_COUNTRY_BY_KEY[key]
            product = key[len(country) + 1:].upper()
            check = by_type[fixture['check_types'][country]]
            category = next(cat for cat in check['categories']
                            if str(cat.get('name') or cat.get('category') or '').upper() == product)
            original = list(category.get('retailers') or [])
            for slot in category.get('time_slots', []):
                original.extend(slot.get('retailers', []))
            self.assertEqual(len(rows), len(original), key)
            for saved, live in zip(rows, original):
                self.assertEqual(saved['retailer'], live['retailer'])
                for field in saved:
                    self.assertIn(field, live, (key, field))
                    self.assertEqual(saved[field], live[field], (key, field))
                self.assertEqual('raw_count' in saved, 'raw_count' in live, key)
        self.assertEqual(sum(map(len, fixture['raw_count_absent'].values())), 22)
        self.assertEqual({row['retailer'] for row in fixture['sources']['sem_tv']},
                         {'Liverpool', 'Walmart', "Sam's Club"})

    def test_comparator_rejects_changed_count_and_status(self):
        expected = json.loads((HERE / 'l1_replay_expected.json').read_text(encoding='utf-8'))
        changed = copy.deepcopy(expected)
        case = next(k for k,v in changed.items() if k.endswith('|saved_counts_replay') and v)
        changed[case][0]['total'] += 1
        changed[case][0]['base_status'] = 'ERROR'
        result = '\n'.join(differences(expected, changed))
        self.assertIn('total', result)
        self.assertIn('base_status', result)


if __name__ == '__main__':
    unittest.main()
