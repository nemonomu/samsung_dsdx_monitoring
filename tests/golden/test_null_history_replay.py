"""Replay a frozen production correction and consecutive source rows without a DB."""
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from apps.dx.dx_layer2.null_review_state import review_state


def replay(case):
    evidence = case['evidence']
    column = evidence['column_name']
    result = {}
    for record in case['records']:
        day = record['crawl_datetime'][:10]
        cursor = Mock()
        cursor.fetchall.return_value = [evidence]
        reviews, counts, history = review_state(
            cursor, day, [record], [column], {}, table_name=evidence['table_name'],
            country=evidence['country'], product_line=evidence['product_line'],
            retailer=evidence['retailer'], is_null=lambda value, _: value is None or value == '',
        )
        cursor.execute.assert_called_once()
        result[day] = {'reviews': reviews, 'counts': counts, 'auto_null_reviews': history}
    return result


class NullHistoryReplayTests(unittest.TestCase):
    def test_source_rows_against_deployed_service_output(self):
        case = json.loads(Path(__file__).with_name('null_history_case.json').read_text(encoding='utf-8'))
        self.assertEqual(case['correction']['id'], case['evidence']['correction_id'])
        self.assertEqual(case['expected'], replay(case))
        self.assertEqual(case['expected']['2026-11-30']['counts']['manual_reviewed_count'], 1)
        self.assertEqual(case['expected']['2026-12-01']['counts']['auto_reviewed_count'], 1)
