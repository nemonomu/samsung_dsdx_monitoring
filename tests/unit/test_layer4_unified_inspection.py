import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.template import Context, Engine

from tests.unit.support import REPO_ROOT, load_module, module_stub, package_stub


class FakeJsonResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status


class FakeRequest:
    def __init__(self, target_date=None):
        self.GET = {}
        if target_date is not None:
            self.GET['date'] = target_date


def load_api():
    resolver = load_module(
        'apps/common/inspection_dates.py',
        'apps.common.inspection_dates',
    )
    package = 'apps.dx.dx_layer4.unified_inspection'
    return load_module(
        'apps/dx/dx_layer4/unified_inspection/api.py',
        f'{package}.api_under_test',
        stubs={
            'django': package_stub('django'),
            'django.http': module_stub(
                'django.http', JsonResponse=FakeJsonResponse,
            ),
            'apps': package_stub('apps'),
            'apps.common': package_stub('apps.common'),
            'apps.common.inspection_dates': resolver,
            'apps.dx': package_stub('apps.dx'),
            'apps.dx.dx_layer4': package_stub('apps.dx.dx_layer4'),
            package: package_stub(package),
        },
    )


class UnifiedInspectionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = load_api()

    def test_api_adds_same_day_seuk_and_seib_tv_to_the_existing_date_mapping(self):
        response = self.api.date_mapping(FakeRequest('2026-08-20'))

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.data['success'])
        self.assertTrue(response.data['read_only'])
        self.assertEqual('2026-08-20', response.data['inspection_date'])
        self.assertEqual(8, len(response.data['countries']))
        self.assertEqual(20, response.data['source_count'])
        self.assertEqual(
            20,
            sum(
                len(country['sources'])
                for country in response.data['countries']
            ),
        )

        countries = {
            item['country']: item for item in response.data['countries']
        }
        self.assertEqual('2026-08-19', countries['SEA']['source_date'])
        self.assertEqual('D-1', countries['SEA']['rule'])
        self.assertEqual('2026-08-19', countries['SEDA']['source_date'])
        self.assertEqual('D-1', countries['SEDA']['rule'])
        for country in ('SEG', 'SIEL', 'SEM', 'TSE', 'SEUK', 'SEIB'):
            self.assertEqual(
                '2026-08-20', countries[country]['source_date']
            )
            self.assertEqual('D', countries[country]['rule'])
        self.assertEqual([{'source_key': 'seuk_tv', 'product': 'TV'}], countries['SEUK']['sources'])
        self.assertEqual([{'source_key': 'seib_tv', 'product': 'TV'}], countries['SEIB']['sources'])

    def test_carrefour_snapshot_distinguishes_no_collection_and_checked_zero(self):
        from apps.common.inspection_dates import resolve_monitoring_date
        from apps.dx.dx_layer4.unified_inspection import seib

        cursor = Mock()
        resolve = lambda day: resolve_monitoring_date(day, 'SEIB', 'seib_tv')
        self.assertEqual([], seib.review_snapshot(cursor, resolve('2026-11-22'))['retailers'])
        cursor.execute.assert_not_called()

        def null_stats(_cursor, _day, result, _section, review_filter):
            self.assertTrue(review_filter('seib_tv', 'Carrefour'))
            self.assertFalse(review_filter('seib_tv', 'MediaMarkt'))
            result['tables'].append({'retailers': [null]})

        null = {'retailer': 'Carrefour', 'total': 0, 'total_null_count': 0, 'reviewed_null_count': 3}
        with (
            patch.object(seib, 'append_null_stats', side_effect=null_stats),
            patch.object(seib, 'get_format_stats', return_value=({'tables': [{
                'table': 'seib_tv_retail', 'retailers': [{
                    'retailer': 'Carrefour', 'total': 10, 'issue_count': 3,
                    'format_review_counts': {'error': 1, 'registered_normal': 2, 'legacy_normal': 1},
                }],
            }]}, 3)),
            patch.object(seib, 'duplicate_detail', return_value={'results': {'total_groups': 0}}) as duplicate,
            patch.object(seib, 'get_seib_cross_field_summary', return_value={'retailers': [
                {'retailer': 'Carrefour', 'total_checked': 9, 'total_errors': 2}]}),
            patch.object(seib, 'field_missing_detection', return_value={'summary': {
                'status': 'PENDING', 'total_missing_cases': 0}}),
            patch.object(seib, 'saved_review_counts', return_value={('carrefour', 'cross_field', 'corrected'): 1}),
        ):
            missing = seib.review_snapshot(cursor, resolve('2026-12-04'))
            self.assertEqual(1, missing['observation_day'])
            self.assertEqual([None] * 5, [row['pending'] for row in missing['retailers'][0]['checks']])
            duplicate.assert_not_called()
            null['total'] = 10
            checked = seib.review_snapshot(cursor, resolve('2026-12-08'))
            self.assertEqual(5, checked['observation_day'])
            checks = checked['retailers'][0]['checks']
            self.assertEqual([0, 2, 0, 2, None], [row['pending'] for row in checks])
            self.assertEqual(3, checks[0]['normal'])
            self.assertEqual(3, checks[1]['normal'])
            self.assertEqual(1, checks[3]['corrected'])
            self.assertEqual(0, seib.review_snapshot(cursor, resolve('2026-12-09'))['observation_day'])

    def test_missing_or_invalid_date_returns_400_without_defaulting(self):
        for value in (None, '', '2026-02-30'):
            with self.subTest(value=value):
                response = self.api.date_mapping(FakeRequest(value))
                self.assertEqual(400, response.status_code)
                self.assertFalse(response.data['success'])
                self.assertNotIn('countries', response.data)

    def test_seuk_tv_snapshot_combines_current_checks_with_review_counts(self):
        from apps.common.inspection_dates import resolve_monitoring_date
        from apps.dx.dx_layer4.unified_inspection import seuk

        cursor = Mock()
        before_launch = resolve_monitoring_date('2026-11-21', 'SEUK', 'seuk_tv')
        self.assertEqual([], seuk.review_snapshot(cursor, before_launch)['retailers'])
        cursor.execute.assert_not_called()

        def table(retailers):
            return {'table': 'seuk_tv_retail', 'retailers': retailers}

        def append_nulls(_cursor, _day, stats, _section):
            stats['tables'].append(table([
                {'retailer': 'Amazon', 'total': 338, 'total_null_count': 0, 'reviewed_null_count': 59},
                {'retailer': 'Argos', 'total': 300, 'total_null_count': 2},
            ]))

        def append_duplicates(_cursor, _day, stats, _section):
            stats['tables'].append(table([{'retailer': 'Argos', 'duplicate_groups': 1}]))

        format_stats = {'tables': [table([
            {'retailer': 'Argos', 'issue_count': 3,
             'format_review_counts': {'error': 1, 'legacy_normal': 1, 'registered_normal': 2}},
        ])]}
        cross = {'retailers': [{'retailer': 'Argos', 'total_errors': 4}]}
        cursor.fetchall.return_value = [('argos', 'cross_field', 'corrected', 1)]
        mapping = resolve_monitoring_date('2026-11-23', 'SEUK', 'seuk_tv')
        with patch.object(seuk.seuk_null_validation, 'append_null_stats', side_effect=append_nulls), \
             patch.object(seuk.seuk_duplicate_validation, 'append_duplicate_stats', side_effect=append_duplicates), \
             patch.object(seuk, 'get_format_stats', return_value=(format_stats, 3)) as format_call, \
             patch.object(seuk, 'get_seuk_cross_field_summary', return_value=cross):
            snapshot = seuk.review_snapshot(cursor, mapping)
        self.assertTrue(snapshot['read_only'])
        self.assertEqual(mapping['source_date'], snapshot['source_date'])
        format_call.assert_called_once_with(cursor, date(2026, 11, 23), category='seuk_tv_retail')
        amazon, argos = snapshot['retailers']
        self.assertEqual(('Amazon', 338), (amazon['name'], amazon['collected']))
        self.assertEqual(59, amazon['checks'][0]['normal'])
        self.assertIsNone(amazon['checks'][-1]['pending'])
        self.assertEqual(('Argos', 300), (argos['name'], argos['collected']))
        self.assertEqual(
            [('null_check', 2, 0, 0), ('format_check', 2, 3, 0), ('duplicate_check', 1, 0, 0),
             ('cross_field', 4, 0, 1)],
            [(check['type'], check['pending'], check['normal'], check['corrected']) for check in argos['checks']],
        )


    def test_sem_tv_snapshot_keeps_unassessed_counts_empty(self):
        from apps.common.inspection_dates import resolve_monitoring_date
        from apps.dx.dx_layer4.unified_inspection import sem

        cursor = Mock()
        before = resolve_monitoring_date('2026-11-26', 'SEM', 'sem_tv')
        self.assertEqual([], sem.review_snapshot(cursor, before)['retailers'])

        def table(retailers):
            return {'table': 'sem_tv_retail', 'retailers': retailers}

        def append_nulls(_cursor, _day, stats, *_args, **_kwargs):
            stats['tables'].append(table([
                {'retailer': 'Walmart', 'total': 2, 'total_null_count': 1,
                 'reviewed_null_count': 3},
                {'retailer': "Sam's Club", 'total': 0, 'total_null_count': 0},
            ]))

        def append_duplicates(_cursor, _day, stats, _section):
            stats['tables'].append(table([{'retailer': 'Walmart', 'duplicate_groups': 1}]))

        formats = {'tables': [table([
            {'retailer': 'Walmart', 'issue_count': 2,
             'format_review_counts': {'error': 1, 'registered_normal': 2, 'legacy_normal': 1}},
        ])]}

        mapping = resolve_monitoring_date('2026-11-27', 'SEM', 'sem_tv')
        cross = {'retailer_checks': {
            'Walmart': {'received': 2, 'checked': 1, 'failed': 0, 'review_count': 1},
            "Sam's Club": {'received': 0, 'checked': 0, 'failed': 0, 'review_count': 0},
        }}
        missing = {'summary': {'status': 'PENDING', 'total_missing_cases': 0}}
        cursor.fetchall.return_value = [
            ('walmart', 'cross_field', 'normal', 2),
            ('walmart', 'cross_field', 'corrected', 1),
            ('walmart', 'field_missing', 'corrected', 3),
        ]
        with patch.object(sem.sem_validation, 'append_null_stats', side_effect=append_nulls), \
             patch.object(sem.sem_validation, 'append_duplicate_stats', side_effect=append_duplicates), \
             patch.object(sem, 'get_format_stats', create=True, return_value=(formats, 2)), \
             patch.object(sem, 'get_sem_cross_field_summary', return_value=cross), \
             patch.object(sem, 'field_missing_detection', return_value=missing):
            snapshot = sem.review_snapshot(cursor, mapping)
        walmart, sams = snapshot['retailers']
        self.assertTrue(snapshot['read_only'])
        self.assertEqual('2026-11-27', snapshot['source_date'])
        self.assertEqual(
            [(1, 3, 0), (1, 3, 0), (1, 0, 0), (1, 2, 1), (None, 0, 3)],
            [(check['pending'], check['normal'], check['corrected']) for check in walmart['checks']],
        )
        self.assertEqual({'failed': 0, 'review_count': 1}, walmart['checks'][3]['findings'])
        self.assertTrue(all(check['pending'] is None for check in sams['checks']))
        self.assertNotIn('findings', sams['checks'][3])
        cursor.execute.assert_called_once()
        sql, params = cursor.execute.call_args.args
        self.assertIn('COUNT(DISTINCT (record_id, rule_id))', sql)
        self.assertEqual(('2026-11-27', 'dx_sem.dx_sem_tv_retail_com', ['walmart', "sam's club"]),
                         params)


class UnifiedInspectionPageWiringTests(unittest.TestCase):
    def test_context_exposes_direct_active_sidebar_link(self):
        context_module = load_module(
            'apps/dx/dx_layer4/common/context.py',
            'tests._layer4_context_for_unified_inspection',
        )
        request = SimpleNamespace(
            GET={'date': '2026-08-20'},
            user=SimpleNamespace(
                is_authenticated=True,
                is_staff=False,
                is_superuser=False,
            ),
        )

        context = context_module.build_context(
            'unified_inspection', request
        )
        group = context['sidebar_groups'][0]

        self.assertEqual('통합 검수', context['section_title'])
        self.assertEqual('unified_inspection', group['key'])
        self.assertEqual('/dx/layer4/unified-inspection/', group['href'])
        self.assertTrue(group['ignore_target_date'])
        self.assertTrue(group['active'])
        self.assertEqual('2026-08-20', context['target_date'])

    def test_route_template_and_asset_keep_the_step_read_only_and_visible(self):
        urls = (
            REPO_ROOT / 'apps/dx/dx_layer4/urls.py'
        ).read_text(encoding='utf-8')
        template = (
            REPO_ROOT
            / 'apps/dx/dx_layer4/templates/layer4/unified_inspection.html'
        ).read_text(encoding='utf-8')
        script = (
            REPO_ROOT
            / 'apps/dx/dx_layer4/static/dx_layer4/js/unified_inspection.js'
        ).read_text(encoding='utf-8')
        base_template = (
            REPO_ROOT
            / 'apps/dx/dx_layer4/templates/layer4/base_layer4.html'
        ).read_text(encoding='utf-8')
        common_script = (
            REPO_ROOT
            / 'apps/dx/dx_layer4/static/dx_layer4/js/common.js'
        ).read_text(encoding='utf-8')
        sidebar = (
            REPO_ROOT / 'templates/includes/_sidebar.html'
        ).read_text(encoding='utf-8')

        self.assertIn("path('unified-inspection/'", urls)
        self.assertIn("path('api/unified-inspection/date-mapping/'", urls)
        self.assertIn('읽기 전용', template)
        self.assertIn('실제 데이터일', template)
        self.assertIn('데이터가 없어도 다른 날짜로 자동 대체하지 않습니다.', template)
        self.assertIn('ui-mapping-body', template)
        self.assertIn('TSE 실제 조회 확인', template)
        self.assertIn('ui-tse-body', template)
        self.assertNotIn('offset_days=', template)
        self.assertIn('기존 Layer1 TSE TV·REF·LDY 결과', template)
        self.assertIn('ui-seuk-body', template)
        self.assertIn("path('api/unified-inspection/seuk-tv/'", urls)
        self.assertIn(
            '/dx/layer4/api/unified-inspection/date-mapping/?date=',
            script,
        )
        self.assertIn('/dx/layer1/api/stats/?date=', script)
        self.assertIn('&check_type=tse_retail', script)
        self.assertIn('mapping.source_date', script)
        self.assertIn('data.target_date', script)
        self.assertIn("? 'unifiedInspectionDate'", base_template)
        self.assertIn("section === 'unified_inspection'", common_script)
        self.assertIn('not group.ignore_target_date', sidebar)

    def test_sidebar_does_not_mix_inspection_date_into_the_new_page(self):
        template_path = REPO_ROOT / 'templates/includes/_sidebar.html'
        template = Engine(debug=True, dirs=[str(REPO_ROOT / 'templates')]).from_string(
            template_path.read_text(encoding='utf-8')
        )
        rendered = template.render(Context({
            'sidebar_title': 'Layer 4',
            'sidebar_base_url': '/dx/layer4/',
            'section': 'collection_status',
            'target_date': '2026-08-20',
            'sidebar_groups': [
                {
                    'key': 'unified_inspection',
                    'icon': 'x',
                    'label': '통합 검수',
                    'href': '/dx/layer4/unified-inspection/',
                    'ignore_target_date': True,
                    'active': False,
                },
                {
                    'key': 'legacy_direct_link',
                    'icon': 'x',
                    'label': '기존 링크',
                    'href': '/legacy/',
                    'active': False,
                },
            ],
        }))

        self.assertIn('href="/dx/layer4/unified-inspection/"', rendered)
        self.assertNotIn(
            '/dx/layer4/unified-inspection/?date=', rendered
        )
        self.assertIn('href="/legacy/?date=2026-08-20"', rendered)


if __name__ == '__main__':
    unittest.main()
