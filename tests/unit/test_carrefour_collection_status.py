import json
import unittest
from contextlib import contextmanager
from datetime import date
from unittest.mock import Mock, patch

from django.test import RequestFactory

from apps.dx.dx_dashboard import views
from apps.dx.dx_layer4.collection_status import services


class CarrefourCollectionStatusTests(unittest.TestCase):
    def setUp(self):
        self.cursor = Mock()

    @contextmanager
    def connection(self):
        yield Mock(), self.cursor

    def test_home_observation_reports_receipt_and_missing_without_deadline(self):
        factory = RequestFactory()
        with patch.object(views, 'dx_connection', side_effect=self.connection) as connect:
            for day in ('2026-12-03', '2026-12-09'):
                response = views.carrefour_tv_status(factory.get('/', {'date': day}))
                self.assertEqual({'countries': []}, json.loads(response.content))
            connect.assert_not_called()

            self.cursor.fetchone.side_effect = [(0,), (17,)]
            response = views.carrefour_tv_status(factory.get('/', {'date': '2026-12-04'}))
            pending = json.loads(response.content)['countries'][0]['retailers'][0]
            self.assertEqual('observed', pending['status'])
            self.assertEqual('관찰 1일차 · 미수집 · 운영 일정 미확정', pending['status_reason'])
            response = views.carrefour_tv_status(factory.get('/', {'date': '2026-12-08'}))
            country, = json.loads(response.content)['countries']
            row, = country['retailers']
            self.assertEqual(('SEIB', '2026-12-08'), (country['country'], country['source_date']))
            self.assertEqual(('Carrefour', 'observed'), (row['retailer'], row['status']))
            self.assertIn('관찰 5일차 · 실제 수집 17건', row['status_reason'])
            sql, parameters = self.cursor.execute.call_args.args
            self.assertIn("NULLIF(BTRIM(anchor.batch_id), '') IS NOT NULL", sql)
            self.assertEqual(['2026-12-08', '2026-12-08', 'carrefour', 'carrefour'], parameters)

    def test_null_counts_and_detail_use_same_latest_retailer_batch(self):
        self.cursor.description = [('id',), ('screen_size',), ('item',)]
        self.cursor.fetchall.return_value = [(1, ' ', 'cf1'), (2, 55, 'cf2')]
        with patch.object(services, 'dx_connection', side_effect=self.connection) as connect:
            before = services.get_collection_status(date(2026, 11, 22), 'seib_tv')
            self.assertEqual([], before['retailers'])
            with self.assertRaises(ValueError):
                services.get_null_detail(date(2026, 11, 23), 'seib_tv', 'Carrefour', 'star_rating')
            connect.assert_not_called()

            target = date(2026, 11, 23)
            stats = services.get_collection_status(target, 'seib_tv')
            retailer, = stats['retailers']
            counts = {row['column']: row['null_count'] for row in retailer['columns']}
            self.assertEqual(('Carrefour', 2), (retailer['retailer'], retailer['total_count']))
            self.assertEqual(1, counts['screen_size'])
            self.assertNotIn('star_rating', counts)
            detail = services.get_null_detail(target, 'seib_tv', 'carrefour', 'screen_size')
            self.assertEqual([1], [row['id'] for row in detail['rows']])
            self.assertEqual(stats['source_date'], detail['source_date'])
            self.assertEqual(*self.cursor.execute.call_args_list)
            self.cursor.fetchall.return_value = []
            self.assertEqual([], services.get_collection_status(target, 'seib_tv')['retailers'])
