"""NULL summary evidence scope; all inputs and cursor results are synthetic."""
import unittest
from unittest.mock import patch

from apps.common import null_review_evidence as evidence
from apps.dx.dx_layer2.null_review_state import review_state


class Cursor:
    def __init__(self):
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))

    def fetchall(self):
        return []


class NullEvidenceScopeTests(unittest.TestCase):
    def run_review(self, records, *, cursor=None, manual=None):
        return review_state(
            cursor or Cursor(), '2026-12-02', records, ['sku'], manual or {},
            table_name='public.tv_retail_com', country='SEA', product_line='TV', retailer='Amazon',
            is_null=lambda value, _field: value is None or (isinstance(value, str) and not value.strip()),
        )

    def test_mixed_batch_queries_only_null_rows_and_removes_stale_manual_review(self):
        rows = [{'id': 1, 'item': 'a', 'retailer_sku_name': 'A', 'sku': None},
                {'id': 2, 'item': 'b', 'retailer_sku_name': 'B', 'sku': 'present'},
                {'id': 3, 'item': 'c', 'retailer_sku_name': 'C', 'sku': '\u00a0'}]
        cursor = Cursor()
        with patch.object(evidence, 'load_evidence', wraps=evidence.load_evidence) as load:
            reviews, stats, logs = self.run_review(rows, cursor=cursor, manual={'2_sku': {'reason': 'old'}})
        self.assertEqual([1, 3], [row['id'] for row in load.call_args.kwargs['records']])
        self.assertEqual(1, len(cursor.calls))
        self.assertEqual({}, reviews)
        self.assertEqual(2, stats['raw_null_count'])
        self.assertEqual([], logs)

    def test_all_nonnull_batch_still_propagates_evidence_read_error(self):
        rows = [{'id': 1, 'item': 'a', 'retailer_sku_name': 'A', 'sku': 'present'}]
        with patch.object(evidence, 'load_evidence', side_effect=RuntimeError('fixture query failure')) as load:
            with self.assertRaisesRegex(RuntimeError, 'fixture query failure'):
                self.run_review(rows)
        self.assertEqual(rows, load.call_args.kwargs['records'])

    def test_empty_evidence_skips_matching_but_preserves_manual_review(self):
        rows = [{'id': 1, 'item': 'a', 'retailer_sku_name': 'A', 'sku': None},
                {'id': 2, 'item': 'b', 'retailer_sku_name': 'B', 'sku': None}]
        manual = {'1_sku': {'reason': '해당값 정상 확인'}}
        with patch.object(evidence, 'load_evidence', return_value=[]), \
             patch.object(evidence, 'match_review', side_effect=AssertionError('empty evidence matching')), \
             patch.object(evidence, 'linked_null_review', side_effect=AssertionError('empty linked matching')):
            reviews, stats, logs = self.run_review(rows, manual=manual)
        self.assertEqual(manual, reviews)
        self.assertEqual(2, stats['raw_null_count'])
        self.assertEqual(1, stats['manual_reviewed_count'])
        self.assertEqual([], logs)


if __name__ == '__main__':
    unittest.main()
