from datetime import date
import unittest
from unittest.mock import patch

from apps.dx.dx_layer3.cross_field import seib_services as seib


class CarrefourCrossfieldTests(unittest.TestCase):
    def test_only_supported_price_dependencies_apply(self):
        cases = [
            ({}, set()),
            ({'savings': '100 EUR'}, {'final_missing'}),
            ({'original_sku_price': '999,00 €'}, {'final_missing'}),
            ({'final_sku_price': '999,00 €', 'savings': '100 EUR'}, set()),
            ({'final_sku_price': '1.029,00 €', 'original_sku_price': '1.029,00 €'}, set()),
            ({'final_sku_price': '1.029,00 €', 'original_sku_price': '999,00 €'}, {'final_original_price'}),
            ({'final_sku_price': '899,00 €', 'original_sku_price': '999,00 €', 'savings': '21%'}, set()),
            ({'count_of_reviews': '3', 'count_of_star_ratings': '12', 'star_rating': '0'}, set()),
        ]
        for row, expected in cases:
            with self.subTest(row=row):
                self.assertEqual(seib.evaluate_carrefour_row(row), expected)

    def test_carrefour_scope_counts_eligible_rows_and_copies_record_ids(self):
        class Cursor:
            def execute(self, query, params=None):
                self.query, self.params = query, params

            def fetchall(self):
                if 'FROM public.monitoring_validation_rules' in self.query:
                    return [(12, 'seib_tv_carrefour_final_original_price', 'final_original_price', 'Carrefour'),
                            (13, 'seib_tv_carrefour_final_missing', 'final_missing', 'Carrefour'),
                            (14, 'seib_tv_carrefour_savings_missing', 'savings_missing', 'Carrefour')]
                if 'SELECT source.*' in self.query and self.params[0] <= self.params[1]:
                    return [
                        dict(id=3, item='A', account_name=' carrefour ', original_sku_price='999,00 €',
                             crawl_datetime='2026-11-24T23:55:00-04:00'),
                        dict(id=4, item='B', account_name='Carrefour', final_sku_price='999,00 €',
                             original_sku_price='999,00 €', crawl_datetime='2026-11-24T23:55:00-04:00'),
                        dict(id=5, item='C', account_name='Carrefour', final_sku_price='999,00 €',
                             crawl_datetime='2026-11-24T23:55:00-04:00'),
                    ]
                return []

        cursor = Cursor()
        with patch.object(seib, 'exclude_page_absent_records', side_effect=lambda _, __, rows, **kw: (rows, [])):
            before = seib.get_seib_cross_field_summary(cursor, date(2026, 11, 22), 'seib_tv')
            summary = seib.get_seib_cross_field_summary(cursor, date(2026, 11, 24), 'seib_tv')
            detail = seib.get_seib_cross_field_rule_detail(cursor, date(2026, 11, 24), 'seib_tv', 13)
        self.assertFalse(before['configured'])
        self.assertEqual((2, 1, 1), (summary['total_checked'], summary['passed_records'], summary['failed_records']))
        self.assertEqual([1, 2], [rule['total_checked'] for rule in summary['rule_summary']])
        self.assertIsNotNone(detail['record_id_query'])
        self.assertEqual([3], [row['id'] for row in detail['anomalies']])
        self.assertIn('source.id IN (3)', detail['query'])
        self.assertIn("NULLIF(BTRIM(anchor.batch_id), '') IS NOT NULL", detail['query'])
