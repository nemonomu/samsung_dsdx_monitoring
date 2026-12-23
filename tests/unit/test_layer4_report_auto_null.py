import unittest
from contextlib import contextmanager
from datetime import date
from unittest.mock import Mock, patch

from tests.unit.support import ScriptedCursor, load_module, module_stub


class Layer4ReportAutoNullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = load_module(
            'apps/dx/dx_layer4/report/services.py',
            'layer4_report_auto_null_under_test',
            stubs={
                'apps.common.db': module_stub(
                    'apps.common.db', dx_connection=None,
                ),
            },
        )

    def test_auto_applied_null_is_included_in_daily_report_payload(self):
        type_summary = {}
        reason_summary = []
        table_summary = {}
        details = []
        auto_reviews = [{
            'table_name': 'dx_tse.dx_tse_ldy_retail_com',
            'record_id': 4934,
            'column_name': 'sku',
            'memo': '',
            'created_id': 'y.k.kim',
            'retailer': 'Homepro',
            'item': '888213600004',
            'original_crawl_date': '2026-08-23',
            'original_created_at': '2026-08-23 15:21:18',
        }]

        self.service._merge_tse_auto_null_reviews(
            auto_reviews,
            type_summary,
            reason_summary,
            table_summary,
            details,
        )

        self.assertEqual(1, type_summary['null_check']['normal'])
        self.assertEqual(1, reason_summary[0]['count'])
        self.assertEqual('해당값정상 확인 (자동 적용)', reason_summary[0]['reason'])
        self.assertEqual(
            1,
            table_summary['dx_tse.dx_tse_ldy_retail_com'][
                'null_check'
            ]['normal'],
        )
        self.assertTrue(details[0]['auto_applied'])
        self.assertEqual('해당값정상 확인 (자동 적용)', details[0]['reason'])
        self.assertEqual('2026-08-23', details[0]['original_crawl_date'])

    def test_each_auto_reason_and_its_original_evidence_are_preserved(self):
        reasons = [
            '수집 대상 제품 아님',
            '상품페이지 내 항목 부재',
            '해당값 정상 확인',
        ]
        reviews = [{
            'table_name': 'public.ref_retail_com',
            'record_id': index,
            'column_name': 'ref_capacity',
            'reason': reason,
            'created_id': 'reviewer',
            'evidence_id': 100 + index,
            'correction_id': 200 + index,
            'original_crawl_date': '2026-09-12',
            'original_created_at': '2026-09-12T10:00:00+09:00',
            'revoked_at': '2026-09-15T12:00:00+09:00',
        } for index, reason in enumerate(reasons, 1)]
        type_summary, reason_summary, table_summary, details = {}, [], {}, []

        self.service._merge_auto_null_reviews(
            reviews, type_summary, reason_summary, table_summary, details,
        )

        self.assertEqual(3, type_summary['null_check']['normal'])
        self.assertEqual(
            {f'{reason} (자동 적용)': 1 for reason in reasons},
            {row['reason']: row['count'] for row in reason_summary},
        )
        self.assertEqual(reasons, [row['original_reason'] for row in details])
        self.assertEqual(101, details[0]['evidence_id'])
        self.assertEqual(201, details[0]['correction_id'])
        self.assertEqual('reviewer', details[0]['created_id'])
        self.assertEqual(
            '2026-09-15T12:00:00+09:00', details[0]['revoked_at'],
        )

    def test_legacy_report_preserves_its_existing_count_and_reason(self):
        review = {
            'table_name': 'dx_tse.dx_tse_ref_retail_com',
            'record_id': 1, 'column_name': 'ref_capacity',
            'reason': '해당 값 정상 확인',
        }
        details = [{
            **review, 'correction_type': 'null_check', 'status': 'normal',
        }]
        type_summary = {'null_check': {'normal': 1}}
        reason_summary = []
        table_summary = {}

        self.service._merge_tse_auto_null_reviews(
            [review], type_summary, reason_summary, table_summary, details,
        )

        self.assertEqual(2, type_summary['null_check']['normal'])
        self.assertEqual('해당값정상 확인 (자동 적용)', details[-1]['reason'])

    def test_auto_cells_do_not_duplicate_manual_corrected_or_auto_cells(self):
        table_name = 'public.ref_retail_com'
        details = [{
            'table_name': 'ref_retail_com',
            'record_id': record_id,
            'column_name': 'ref_capacity',
            'correction_type': 'null_check',
            'status': status,
        } for record_id, status in [(1, 'normal'), (2, 'corrected')]]
        # A cross-field review of the same cell is not a NULL review.
        details.append({
            'table_name': table_name, 'record_id': 3,
            'column_name': 'ref_capacity', 'correction_type': 'cross_field',
            'status': 'normal',
        })
        type_summary = {'null_check': {'normal': 1, 'corrected': 1}}
        reason_summary = []
        table_summary = {}
        reviews = [{
            'table_name': table_name, 'record_id': str(record_id),
            'column_name': 'ref_capacity', 'reason': '상품페이지 내 항목 부재',
        } for record_id in [1, 2, 3, 3]]

        for _ in range(2):
            self.service._merge_auto_null_reviews(
                reviews, type_summary, reason_summary, table_summary, details,
            )

        self.assertEqual(2, type_summary['null_check']['normal'])
        self.assertEqual(1, type_summary['null_check']['corrected'])
        self.assertEqual(4, len(details))
        self.assertEqual(1, reason_summary[0]['count'])
        self.assertEqual(1, table_summary[table_name]['null_check']['normal'])

    def test_date_boundary_selects_exactly_one_auto_policy(self):
        legacy_loader = Mock(return_value=['legacy'])
        new_loader = Mock(return_value=['new'])
        module_name = 'apps.dx.dx_layer2.null_validation.services'
        stub = module_stub(
            module_name,
            get_tse_auto_applied_null_reviews=legacy_loader,
            get_auto_applied_null_reviews=new_loader,
        )
        cursor = object()
        with patch.dict('sys.modules', {module_name: stub}):
            before = self.service._load_auto_null_reviews(
                cursor, date(2026, 9, 11),
            )
            after = self.service._load_auto_null_reviews(
                cursor, date(2026, 9, 12),
            )

        self.assertEqual(['legacy'], before)
        self.assertEqual(['new'], after)
        legacy_loader.assert_called_once_with(cursor, date(2026, 9, 11))
        new_loader.assert_called_once_with(cursor, date(2026, 9, 12), review_only=True, strict=True)

    def test_full_report_keeps_existing_sections_with_auto_reviews(self):
        day = '2026-11-27'
        table = 'dx_sem.dx_sem_tv_retail_com'
        cursor = ScriptedCursor([
            {'fetchall': [('sem_retail', 100, 98, 98, 'OK', '수집 마감 메모')]},
            {'fetchall': [(7, 'sem_retail', '수집 지연', day, '지연', '원인', '조치', 'resolved', '완료')]},
            {'fetchall': [('cross_field', 'corrected', 1), ('duplicate_check', 'corrected', 1)]},
            {},
            {'fetchall': [(table, 'cross_field', 'corrected', 1),
                          (table, 'duplicate_check', 'corrected', 1)]},
            {'fetchall': [
                ('cross_field', table, 'savings', 11, '20', '10', 'corrected', '원문 확인',
                 None, 'reviewer', 'Walmart', '11', 592, '할인금액 일치', 'sem_tv_mx_tv_savings_amount_match'),
                ('format_check', table, 'screen_size', 12, '55inch', '55inch', 'normal', '',
                 '당일 확인', 'reviewer', 'Walmart', '12', None, None, None),
                ('duplicate_check', table, 'sku', 13, 'old', 'new', 'corrected', '중복 SKU 확인',
                 None, 'reviewer', 'Walmart', '13', None, None, None),
            ]},
            {'fetchall': [('tv_item_mst', 20, 'Amazon', 'excluded-20')]},
            {'fetchall': [('행사', 'TV', '대상 키워드', day)]},
        ])

        @contextmanager
        def connection():
            yield object(), cursor

        review = {
            'table_name': table, 'record_id': 10, 'column_name': 'sku',
            'retailer': 'Walmart', 'item': '10', 'reason': '상품페이지 내 항목 부재',
            'original_crawl_date': '2026-11-26',
        }
        sem_summary = {'source_date': day, 'rule_count': 8, 'retailers': [
            {'retailer': 'Walmart', 'received': 352}, {'retailer': "Sam's Club", 'received': 0},
        ]}
        carrefour_error = {'error': 'Carrefour TV 검수 현황을 조회하지 못했습니다.'}
        with patch.object(self.service, 'dx_connection', connection), \
                patch.object(self.service, '_current_source', return_value=('saved c', [day], {})), \
                patch.object(self.service, '_load_auto_null_reviews',
                             return_value=[review]) as loader, \
                patch.object(self.service, '_sem_tv_observation_summary', return_value=sem_summary), \
                patch.object(self.service, '_carrefour_tv_summary', return_value=carrefour_error):
            result = self.service.get_report_data(day)

        loader.assert_called_once_with(cursor, day)
        self.assertEqual('수집 마감 메모', result['collection_status'][0]['memo'])
        self.assertEqual('완료', result['collection_issues'][0]['resolution_memo'])
        self.assertEqual('대상 키워드', result['missing_keywords'][0]['product_name'])
        self.assertEqual('excluded-20', result['excluded_items'][0]['item'])
        self.assertEqual(sem_summary, result['sem_tv_observation'])
        self.assertEqual(carrefour_error, result['carrefour_tv'])
        self.assertEqual({
            'cross_field': {'corrected': 1}, 'duplicate_check': {'corrected': 1},
            'format_check': {'normal': 1}, 'null_check': {'normal': 1},
        }, result['type_summary'])
        by_type = result['grouped_details']
        self.assertEqual('할인금액 일치', by_type['cross_field'][table][0]['rule_name'])
        self.assertEqual('당일 확인', by_type['format_check'][table][0]['reason'])
        self.assertEqual('중복 SKU 확인', by_type['duplicate_check'][table][0]['memo'])
        auto, = by_type['null_check'][table]
        self.assertTrue(auto['auto_applied'])
        self.assertEqual(('Walmart', '2026-11-26'), (auto['retailer'], auto['original_crawl_date']))
        self.assertEqual(4, len(result['details']))

    def test_daily_report_counts_fields_after_auto_merge_without_sending_item_history(self):
        day = '2026-12-17'
        table = 'dx_sem.dx_sem_ldy_retail_com'
        value_pairs = [(None, '24inch')] * 2 + [('', '24inch'), ('NULL', '24inch'), ('32inch', None),
                                              (None, None)] + [(None, '27inch')] * 15
        rows = [
            ('null_check', table, 'ldy_capacity', i, old, new, 'corrected',
             'internal-note', None, 'operator', 'Coppel', 'secret-item', None, None, None)
            for i, (old, new) in enumerate(value_pairs)
        ]
        cursor = ScriptedCursor([{}, {}, {'fetchall': rows}, {'fetchall': [
            ('tv_item_mst', 100, 'Amazon', 'secret-item')]}, {}])
        reviews = [
            dict(table_name=table, record_id=i, column_name='ldy_capacity',
                 retailer='Coppel', reason='상품페이지 내 항목 부재' if i < 30 else '수집 대상 제품 아님')
            for i in range(20, 39)  # record 20 already has a manual correction
        ]

        @contextmanager
        def connection():
            yield object(), cursor

        with patch.object(self.service, 'dx_connection', connection), \
                patch.object(self.service, '_load_auto_null_reviews', return_value=reviews), \
                patch.object(self.service, '_sem_tv_observation_summary', return_value=None), \
                patch.object(self.service, '_carrefour_tv_summary', return_value=None), \
                patch.object(self.service, '_current_source', return_value=('saved c', [day], {})):
            result = self.service.get_report_data(day, compact=True)

        groups = result['grouped_details']['null_check'][table]
        self.assertEqual([(21, False), (9, True), (9, True)],
                         [(r['count'], r['auto_applied']) for r in groups])
        self.assertEqual({
            (None, '24inch'): 2, ('', '24inch'): 1, ('NULL', '24inch'): 1, ('32inch', None): 1,
            (None, None): 1, (None, '27inch'): 15,
        }, {(row['old_value'], row['new_value']): row['count'] for row in groups[0]['changes']})
        self.assertEqual(groups[0]['count'], sum(row['count'] for row in groups[0]['changes']))
        self.assertTrue(all('changes' not in group for group in groups[1:]))
        self.assertEqual('2026-12-16', result['source_dates']['SEA'])
        self.assertEqual(day, result['source_dates']['SIEL'])
        self.assertEqual(1, result['excluded_items'][0]['count'])
        self.assertNotIn('details', result)
        for private in ('secret-item', 'operator', 'internal-note', 'record_id'):
            self.assertNotIn(private, str(result))
        self.assertIn("CASE WHEN c.status = 'corrected' THEN c.old_value END AS old_value", cursor.calls[2][0])
        self.assertIn("CASE WHEN c.status = 'corrected' THEN c.new_value END AS new_value", cursor.calls[2][0])

    def test_report_cache_accepts_confirmed_error_counts_and_preserves_forced_refresh(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from django.test import RequestFactory, override_settings
        from apps.dx.dx_layer4.report import api

        factory = RequestFactory()
        request = factory.get('/dx/layer4/api/report/?date=2026-11-23')
        refresh = factory.get('/dx/layer4/api/report/?date=2026-11-23&refresh=1')
        request.user = refresh.user = SimpleNamespace(is_authenticated=True)
        result = {'success': True, 'type_summary': {'format_check': {'error': 3}}}
        with TemporaryDirectory() as directory, \
                override_settings(DEBUG=False, MONITORING_CACHE_DIR=directory, MONITORING_CACHE_ENABLED=True), \
                patch.object(api, 'get_report_data', return_value=result) as load, \
                patch.object(api, 'column_review_report', return_value=[{'state': 'applied'}]) as column_reviews:
            first = api.report_data(request)
            self.assertEqual(200, first.status_code)
            self.assertEqual('no-store', first['Cache-Control'])
            self.assertEqual(first.content, api.report_data(request).content)
            load.assert_called_once_with(date(2026, 11, 23))
            self.assertEqual(200, api.report_data(refresh).status_code)
            self.assertEqual(2, load.call_count)
            request.GET = request.GET.copy()
            request.GET['view'] = 'daily'
            daily = api.report_data(request)
            self.assertEqual(200, daily.status_code)
            self.assertIn(b'"column_reviews": [{"state": "applied"}]', daily.content)
            self.assertEqual(200, api.report_data(request).status_code)
            self.assertEqual(3, load.call_count)
            load.assert_called_with(date(2026, 11, 23), compact=True)
            column_reviews.assert_called_once_with(date(2026, 11, 23))

    def test_legacy_sea_retailer_is_filled_from_source_record(self):
        details = [
            {
                'table_name': 'public.ref_retail_com',
                'record_id': 101,
                'retailer': '',
            },
            {
                'table_name': 'public.ldy_retail_com',
                'record_id': 202,
                'retailer': 'Retail',
            },
            {
                'table_name': 'public.ref_retail_com',
                'record_id': 303,
                'retailer': 'Bestbuy',
            },
        ]
        cursor = ScriptedCursor([
            {'fetchall': [(101, 'Lowes')]},
            {'fetchall': [(202, 'Bestbuy')]},
        ])

        self.service._fill_sea_retailer_names(cursor, details)

        self.assertEqual('Lowes', details[0]['retailer'])
        self.assertEqual('Bestbuy', details[1]['retailer'])
        self.assertEqual('Bestbuy', details[2]['retailer'])
        self.assertEqual(2, len(cursor.calls))
        self.assertIn('FROM public.ref_retail_com', cursor.calls[0][0])
        self.assertIn('FROM public.ldy_retail_com', cursor.calls[1][0])


if __name__ == '__main__':
    unittest.main()
