import json
from contextlib import contextmanager
from datetime import date
from unittest import TestCase
from unittest.mock import Mock, patch

from django.test import RequestFactory

from apps.dx.dx_layer2.data_edit import services as layer2
from apps.dx.dx_layer3.cross_field import seg_services, sem_services
from apps.dx.dx_layer3.data_edit import api as layer3_api, services as layer3
from tests.unit.support import ScriptedCursor


class DxP1StabilizationTests(TestCase):
    def test_layer2_aliases_route_and_save_the_same_correction_type(self):
        for alias, stored in (('null', 'null_check'), ('null_check', 'null_check'),
                              ('format', 'format_check'), ('format_check', 'format_check')):
            with self.subTest(alias=alias), patch.object(layer2, 'get_editable_columns', return_value=['sku']):
                cursor = ScriptedCursor([{'fetchone': ('old', 'Amazon', 'item')}, {}, {}])
                result = layer2.update_cell_value(cursor, Mock(), 'tv_retail_com', 1, 'sku', 'new',
                                                  '2026-12-04', alias, 'tester', '')
                self.assertTrue(result['success'])
                self.assertEqual((1, '2026-12-03', '2026-12-03'), cursor.calls[0][1])
                self.assertEqual((2, stored, 'tv_retail_com'), cursor.calls[-1][1][:3])
        for alias in ('duplicate', 'duplicate_check'):
            with self.subTest(alias=alias), patch('apps.dx.dx_layer2.retail_duplicate_edit.update_sku') as update:
                layer2.update_cell_value(None, None, 'tv_retail_com', 1, 'sku', 'new',
                                         '2026-12-04', alias, 'tester', '')
                update.assert_called_once()
        self.assertEqual(400, layer2.update_cell_value(None, None, 'tv_retail_com', 1, 'sku', 'x',
                                                       '2026-12-04', 'unknown', 'tester', '')['status'])

    def test_homedepot_dryer_edit_is_inside_the_date_and_account_scope(self):
        for table in ('ldy_dryer_retail', 'public.ldy_dryer_retail'):
            with self.subTest(table=table):
                cursor = ScriptedCursor([{'fetchone': ('old', 'HomeDepot', 'item')}, {}, {}])
                result = layer2.update_cell_value(cursor, Mock(), table, 1,
                                                  'final_sku_price', '$12', '2026-12-04', 'format_check', 'tester', '')
                self.assertTrue(result['success'])
                sql, params = cursor.calls[0]
                self.assertIn("IN ('bestbuy', 'costco', 'homedepot', 'lowes')", sql)
                self.assertIn('LOWER(TRIM(anchor.account_name))', sql)
                self.assertEqual((1, '2026-12-03', '2026-12-03'), params)

    def test_layer3_tv_both_table_names_use_the_sea_date_and_legacy_history_key(self):
        for retailer in ('Amazon', 'Bestbuy', 'Walmart'):
            for table in ('tv_retail_com', 'public.tv_retail_com'):
                with self.subTest(retailer=retailer, table=table), patch.object(layer3, 'get_editable_columns', return_value=[]):
                    cursor = ScriptedCursor([{'fetchone': ('old', 'batch', retailer, 'item')}, {}, {}])
                    result = layer3.update_cell_value(cursor, Mock(), table, 1, 'final_sku_price', 'new',
                                                      '2026-12-04', 'cross_field', 'tester', '')
                    self.assertTrue(result['success'])
                    self.assertEqual((1, '2026-12-03', '2026-12-03'), cursor.calls[0][1])
                    self.assertEqual('tv_retail_com', cursor.calls[-1][1][2])

    def test_sem_symbolic_rule_is_resolved_by_both_write_endpoints(self):
        table = 'dx_sem.dx_sem_ref_retail_com'
        for retailer, key in (('Liverpool', 'original_price_zero'),
                              ('HomeDepot', 'original_missing'), ('Coppel', 'coppel_original_missing')):
            for review in (False, True):
                with self.subTest(retailer=retailer, review=review):
                    current = ('$0', retailer, 'item') if review else ('$0', 'batch', retailer, 'item')
                    steps = [{'fetchone': current}, {'fetchall': [(key, 123)]}]
                    if review:
                        steps.append({'fetchone': None})
                    cursor = ScriptedCursor([*steps, {}, {}])

                    @contextmanager
                    def connection():
                        yield Mock(), cursor

                    request = RequestFactory().post('/dx/layer3/api/edit/', {
                        'table_name': table, 'column_name': 'original_sku_price',
                        'row_id': 1, 'record_id': 1, 'new_value': '$1',
                        'crawl_date': '2026-12-04', 'status': 'normal', 'reason': 'confirmed',
                        'rule_id': f'sem_ref:{key}',
                    }, content_type='application/json')
                    request.user = Mock(username='tester', is_authenticated=True)
                    with patch.object(layer3_api, 'dx_connection', connection):
                        response = (layer3_api.review if review else layer3_api.update_cell)(request)
                    self.assertTrue(json.loads(response.content).get('success'), response.content)
                    self.assertIn(123, cursor.calls[-1][1])

    def test_normal_sem_rule_only_suppresses_the_matching_finding(self):
        day = date(2026, 12, 4)
        record = {'id': 42, 'item': 'TV', 'account_name': 'Liverpool', 'country': 'SEM',
                  'original_sku_price': '$0', 'crawl_datetime': str(day),
                  'star_rating': '3', 'count_of_star_ratings': '1', 'count_of_reviews': '2'}
        cursor = ScriptedCursor([{'fetchall': [('original_price_zero', 123)]},
                                 {'fetchall': [(42, 123, 'original_sku_price', '', 'checked', 'tester', None)]}])

        def latest(_cursor, day, source, retailer='Liverpool'):
            return ([record] if retailer == 'Liverpool' else []), sem_services._mapping(day, source)

        with patch.object(sem_services, '_latest_rows', side_effect=latest), \
                patch.object(sem_services, 'exclude_page_absent_records', side_effect=lambda c, d, rows, **kw: (rows, [])):
            summary = sem_services.get_sem_cross_field_summary(cursor, day, 'sem_ref')
        rules = {rule['rule_key']: rule for rule in summary['rule_summary']}
        self.assertEqual((123, 0), (rules['original_price_zero']['rule_id'], rules['original_price_zero']['error_count']))
        self.assertEqual(1, rules['review_rating_count']['error_count'])

    def test_mediamarkt_dash_prices_are_parsed_in_every_seg_product(self):
        row = {'account_name': 'MediaMarkt', 'final_sku_price': '120,– €', 'original_sku_price': '100,– €'}
        for key in ('seg_tv', 'seg_ref', 'seg_ldy', 'seg_ldy_dryer'):
            with self.subTest(key=key):
                self.assertIn('final_original_price', seg_services.evaluate_seg_row(row, key))
