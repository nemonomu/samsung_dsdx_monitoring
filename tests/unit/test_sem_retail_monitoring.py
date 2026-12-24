import unittest
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import Mock, patch

from apps.common.sem_retail import (
    SEM_LAYER1_RETAILERS,
    SEM_SOURCE_CONFIG,
    get_sem_collection_phase,
    get_sem_count_status,
    get_sem_required_columns,
    get_sem_table_columns,
)
from apps.dx.dx_layer2.sem_validation import (
    _load_normal_reviews,
    append_null_stats,
    duplicate_detail,
    evaluate_format,
    format_detail,
    get_format_rule_details,
    get_review_allowed_columns,
    null_detail,
    product_line_for,
)
from apps.dx.dx_layer2.format_validation.services import (
    VALID_TABLES_FORMAT,
    VALID_TABLES_RULES,
    get_format_detail,
    get_format_rules,
)
from apps.dx.dx_layer3.cross_field.sem_services import (
    _failed_rules,
    get_sem_cross_field_rule_detail,
    get_sem_cross_field_summary,
)
from apps.dx.dx_layer1.sem_retail import sem_retail_services
from apps.dx.dx_layer1.sem_retail import sem_retail_repositories
from tests.unit.support import ScriptedCursor, load_module, module_stub, package_stub
from tests.unit.test_validation_detail_defaults import common_stubs, FakeRequest


class SemRetailConfigurationTests(unittest.TestCase):
    def test_collection_uses_kst_0900_to_1330_window(self):
        self.assertEqual('pending', get_sem_collection_phase(time(8, 59, 59)))
        self.assertEqual('collecting', get_sem_collection_phase(time(9, 0)))
        self.assertEqual('collecting', get_sem_collection_phase(time(13, 30)))
        self.assertEqual('complete', get_sem_collection_phase(time(13, 30, 1)))

    def test_product_lines_and_layer1_retailers_are_configured(self):
        self.assertEqual(
            {'sem_tv', 'sem_ref', 'sem_ldy', 'sem_ldy_dryer'},
            set(SEM_SOURCE_CONFIG),
        )
        for key, source in SEM_SOURCE_CONFIG.items():
            self.assertEqual('HomeDepot' if key == 'sem_ldy_dryer' else 'Liverpool', source['retailers'][0])
            self.assertTrue(source['table_name'].startswith('dx_sem.'))
            self.assertEqual(key, product_line_for(source['section_code']))
            self.assertEqual(key, product_line_for(source['table_name']))
        self.assertEqual(('Liverpool', 'Walmart', "Sam's Club"), SEM_LAYER1_RETAILERS['sem_tv'])
        self.assertEqual(
            ('Liverpool', 'HomeDepot', 'Coppel'), SEM_LAYER1_RETAILERS['sem_ref']
        )
        self.assertEqual(
            ('Liverpool', 'HomeDepot', 'Coppel'), SEM_LAYER1_RETAILERS['sem_ldy']
        )

    def test_sem_tv_observation_starts_on_november_27(self):
        start = date(2026, 11, 27)
        utc9 = timezone(timedelta(hours=9))
        cursor = object()
        with patch.object(sem_retail_repositories, 'get_latest_batch_counts', return_value=None), \
             patch.object(sem_retail_repositories, 'get_previous_main_counts', return_value=[]), \
             patch.object(sem_retail_repositories, 'get_tv_observation_counts', return_value={
                 'walmart': dict(batch_id='wmx-test', raw_count=350, main_count=300, bsr_count=100),
             }) as latest:
            def tv_rows(day, now):
                return sem_retail_services.get_layer1_stats(cursor, day, now)['check']['categories'][0]['retailers']

            previous = tv_rows(start - timedelta(days=1), datetime(2026, 11, 27, 8, tzinfo=utc9))
            upcoming = tv_rows(start, datetime(2026, 11, 27, 8, tzinfo=utc9))
            latest.assert_not_called()
            completed = tv_rows(start, datetime(2026, 11, 27, 14, tzinfo=utc9))
            latest.assert_called_once_with(cursor, start.isoformat())
            collecting = tv_rows(start, datetime(2026, 11, 27, 10, tzinfo=utc9))

        self.assertEqual(['Liverpool'], [row['retailer'] for row in previous])
        self.assertEqual(['Liverpool', 'Walmart', "Sam's Club"], [row['retailer'] for row in upcoming])
        self.assertEqual(['PENDING', 'PENDING'], [row['status'] for row in upcoming[1:]])
        self.assertEqual(('COLLECTING', 'collecting', 300),
                         (collecting[1]['status'], collecting[1]['collection_phase'], collecting[1]['main_count']))
        self.assertEqual(start.isoformat(), completed[1]['observation_start'])
        self.assertEqual((350, 300, 100), tuple(completed[1][key] for key in ('raw_count', 'main_count', 'bsr_count')))
        self.assertEqual('CRITICAL', completed[2]['status'])

    def test_new_sem_tv_retailers_observe_five_dates_then_use_two_medians(self):
        from apps.dx.dx_layer1.collection_statistics.calculations import compare_rows, comparison_rules

        walmart = dict(product='TV', retailer='Walmart', slot='daily', main=100, bsr=40,
                       total=100, complete=True, baseline_eligible=True, base_status='OK')
        sams = {**walmart, 'retailer': "Sam's Club", 'main': 160, 'bsr': 70}
        start = date(2026, 11, 27)
        history = [{**row, 'source_date': str(start + timedelta(days=i))}
                   for i in range(5) for row in (walmart, sams)]
        day_five = compare_rows([walmart, sams], history[:-2], 'SEM')
        self.assertTrue(all(r['observation_days'] == 5 and not r['alerts'] and not r['baselines']
                            for r in day_five))
        low = {**walmart, 'main': 65, 'bsr': 25}
        first, second = compare_rows([low, sams], history, 'SEM')
        self.assertEqual({'value': 100, 'days': 5}, first['baselines']['main'])
        self.assertEqual({'value': 40, 'days': 5, 'rule': 'median_28d'}, first['baselines']['bsr'])
        self.assertEqual({'main', 'bsr'}, {alert['metric'] for alert in first['alerts']})
        self.assertEqual(70, comparison_rules(second, 'SEM')['bsr']['baseline'])
        self.assertFalse(second['alerts'])

    def test_samsclub_source_account_matches_dashboard_name(self):
        import sqlite3

        from apps.common.sem_retail import normalize_sem_retailer, sem_account_key_sql

        retailer = "Sam's Club"
        self.assertEqual(retailer, normalize_sem_retailer('sem_tv', ' SAMSCLUB '))
        with sqlite3.connect(':memory:') as database:
            database.create_function('BTRIM', 1, lambda value: value.strip() if value else value)
            accounts = ("Sam's Club", 'samsclub', ' SAMSCLUB ', 'Walmart', 'Liverpool', 'Other', None)
            database.execute('CREATE TABLE receipts (account_name TEXT)')
            database.executemany('INSERT INTO receipts VALUES (?)', [(name,) for name in accounts])
            for product_line, expected in (('sem_tv', accounts[:3]), ('sem_ref', accounts[:1])):
                account = sem_account_key_sql(product_line, 'account_name')
                rows = database.execute(
                    f'SELECT account_name FROM receipts WHERE {account} = LOWER(?)',
                    (retailer,),
                ).fetchall()
                self.assertEqual(list(expected), [row[0] for row in rows])

    def test_new_sem_tv_layer2_history_keeps_invalid_country_in_scope(self):
        from apps.dx.dx_layer2.sem_validation import _history_rows

        cursor = ScriptedCursor([{'description': [('item',), ('country',)], 'fetchall': [('0001', None)]}])
        rows = _history_rows(cursor, SEM_SOURCE_CONFIG['sem_tv'], date(2026, 11, 20),
                             date(2026, 11, 28), ['0001'], retailer="Sam's Club")
        sql, params = cursor.calls[0]
        self.assertEqual(('2026-11-27', '2026-11-28', "Sam's Club", '0001'), params)
        self.assertNotIn('UPPER(BTRIM(country))', sql)
        self.assertEqual([{'item': '0001', 'country': None}], rows)

    def test_layer1_repository_filters_requested_retailer(self):
        cursor = ScriptedCursor([{
            'description': [
                ('retailer',), ('batch_id',), ('actual_count',),
                ('main_count',), ('bsr_count',),
            ],
            'fetchall': [('HomeDepot', 'home-ref-1', 315, 300, 100)],
        }])

        result = sem_retail_repositories.get_latest_batch_counts(
            cursor, 'sem_ref', 'HomeDepot', '2026-09-13'
        )

        self.assertEqual('HomeDepot', result['retailer'])
        self.assertEqual(300, result['main_count'])
        self.assertEqual(
            ('2026-09-13', 'HomeDepot', '2026-09-13', 'HomeDepot'),
            cursor.calls[0][1],
        )

    def test_new_sem_tv_rules_keep_seller_formats_and_ids_separate(self):
        walmart = {
            'account_name': 'Walmart', 'item': '00084046404515', 'calendar_week': 'W01',
            'product_url': 'https://www.walmart.com.mx/ip/tv/00084046404515',
            'screen_size': '65inch', 'final_sku_price': '$9,990.00', 'original_sku_price': None,
            'savings': '$520.00', 'star_rating': '4.25', 'count_of_reviews': '0',
            'count_of_star_ratings': '8', 'bsr_rank': None,
        }
        sams = {
            'account_name': "Sam's Club", 'item': '981052373',
            'product_url': 'https://www.sams.com.mx/ip/981052373',
            'screen_size': '55 inches', 'final_sku_price': '14319.95',
            'savings': '$520.00 ', 'star_rating': '3', 'count_of_reviews': '3',
            'count_of_star_ratings': '0', 'sku': '60PQL7656/F8',
        }
        self.assertEqual([], evaluate_format(walmart, 'sem_tv', 'Walmart'))
        self.assertEqual([], evaluate_format(sams, 'sem_tv', "Sam's Club"))
        self.assertEqual([], evaluate_format(
            {**sams, 'final_sku_price': '9714.4', 'original_sku_price': '10532.8'}, 'sem_tv', "Sam's Club"))
        price_fields = ['final_sku_price', 'original_sku_price']
        for value in ('$14,319.95', '$14,319.95 MXN', '14319.95 pesos', 'USD 199.95', '199.95 USD'):
            with self.subTest(valid_price=value):
                row = dict.fromkeys(price_fields, value)
                self.assertEqual([], evaluate_format(row, 'sem_tv', 'SamsClub'))
        for value in ('9714.444', '$14,31.95 MXN', '0 pesos', '-10 USD', 'USD 199.95 MXN', '$10 / $20'):
            with self.subTest(invalid_price=value):
                row = dict.fromkeys(price_fields, value)
                self.assertEqual(price_fields, evaluate_format(row, 'sem_tv', "Sam's Club"))
        self.assertEqual(price_fields, evaluate_format(
            dict.fromkeys(price_fields, '$14,319.95 MXN'), 'sem_tv', 'Walmart'))
        for field, value in {
            'item': '000', 'product_url': 'https://www.walmart.com.mx/ip/84046404515',
            'final_sku_price': '9990.00', 'screen_size': '0inch',
            'savings': '20%', 'calendar_week': 'W54', 'star_rating': '5.1',
            'count_of_star_ratings': '-1',
        }.items():
            with self.subTest(field=field):
                self.assertIn(field, evaluate_format({**walmart, field: value}, 'sem_tv', 'Walmart'))
        self.assertIn('product_url', evaluate_format(
            {'product_url': 'https://www.sams.com.mx.example.org/ip/981052373'}, 'sem_tv', "Sam's Club"))
        self.assertEqual([], evaluate_format({**sams, 'item': '0981052373'}, 'sem_tv', "Sam's Club"))
        for seller, expected_host in [('Walmart', 'www.walmart.com.mx'), ("Sam's Club", 'www.sams.com.mx')]:
            rules = get_format_rule_details('sem_tv', seller)
            url = next(rule for rule in rules if rule['field'] == 'product_url')
            self.assertIn(expected_host, url['pattern'])
            self.assertEqual([], evaluate_format({'product_url': url['pattern']}, 'sem_tv', seller))

    def test_layer2_tv_retailers_start_on_november_27(self):
        from apps.dx.dx_layer2 import sem_validation
        self.assertEqual(('Liverpool',), sem_validation._validation_retailers('sem_tv', '2026-11-26'))
        self.assertEqual(('Liverpool', 'Walmart', "Sam's Club"),
                         sem_validation._validation_retailers('sem_tv', '2026-11-27'))
        self.assertEqual(('Liverpool',), SEM_SOURCE_CONFIG['sem_tv']['retailers'])
        self.assertEqual({'status': 'PENDING', 'validation_label': '검수 대기'},
                         sem_validation._new_tv_card_state('sem_tv', 'Walmart', []))

    def test_product_specific_required_columns_are_included(self):
        self.assertIn('screen_size', get_sem_required_columns('sem_tv'))
        self.assertIn('ref_capacity', get_sem_required_columns('sem_ref'))
        self.assertIn('ldy_capacity', get_sem_required_columns('sem_ldy'))

    def test_table_columns_include_full_schema_and_product_fields(self):
        for product_line, extra_column in (
            ('sem_tv', 'screen_size'),
            ('sem_ref', 'ref_refrigerator_type'),
            ('sem_ldy', 'ldy_loading_type'),
        ):
            columns = get_sem_table_columns(product_line)
            self.assertIn('batch_id', columns)
            self.assertIn('main_rank', columns)
            self.assertIn('bsr_rank', columns)
            self.assertIn('savings', columns)
            self.assertIn(extra_column, columns)

    def test_null_columns_match_homepro_style_without_savings(self):
        required = get_sem_required_columns('sem_tv')
        self.assertIn('sku', required)
        self.assertIn('count_of_reviews', required)
        self.assertIn('star_rating', required)
        self.assertIn('count_of_star_ratings', required)
        self.assertNotIn('savings', required)

    def test_format_rule_popup_uses_exact_sem_validation_fields(self):
        product_extras = {
            'sem_tv': {'screen_size'},
            'sem_ref': {'ref_capacity', 'ref_refrigerator_type'},
            'sem_ldy': {'ldy_capacity', 'ldy_loading_type'},
        }
        for product_line, extras in product_extras.items():
            with self.subTest(product_line=product_line):
                expected = set(get_review_allowed_columns(
                    product_line, 'format_check'
                ))
                direct_rules = get_format_rule_details(product_line)
                api_rules = get_format_rules(
                    None, product_line, 'Liverpool'
                )['rules']
                self.assertIn(product_line, VALID_TABLES_RULES)
                self.assertEqual(
                    expected, {rule['field'] for rule in direct_rules}
                )
                self.assertEqual(
                    direct_rules,
                    [{key: rule[key] for key in ('field', 'description', 'pattern')}
                     for rule in api_rules],
                )
                self.assertTrue(extras.issubset(expected))

    def test_layer1_description_uses_korean_country_name(self):
        current = {
            'retailer': 'Liverpool',
            'batch_id': 'batch',
            'actual_count': 1,
            'main_count': 1,
            'bsr_count': 0,
        }
        with patch.object(
            sem_retail_services.repo,
            'get_latest_batch_counts',
            return_value=current,
        ), patch.object(
            sem_retail_services.repo,
            'get_previous_main_counts',
            return_value=[{'main_count': 1}],
        ):
            result = sem_retail_services.get_layer1_stats(
                object(),
                date(2026, 9, 7),
                datetime(
                    2026, 9, 7, 13, 0,
                    tzinfo=timezone(timedelta(hours=9)),
                ),
            )

        self.assertEqual(
            'SEM 멕시코 TV/REF/LDY 일일 수집 현황',
            result['check']['description'],
        )
        self.assertEqual('KST 09:00~15:30 (Walmart) · 나머지 12:00 마감', result['check']['collection_window'])

    def test_layer1_adds_homedepot_and_coppel_to_ref_and_ldy_only(self):
        def current_counts(_cursor, product_line, retailer, _target_date):
            return {
                'retailer': retailer,
                'batch_id': product_line + '-' + retailer.lower(),
                'actual_count': 300,
                'main_count': 300,
                'bsr_count': 100,
            }

        with patch.object(
            sem_retail_services.repo,
            'get_latest_batch_counts',
            side_effect=current_counts,
        ), patch.object(
            sem_retail_services.repo,
            'get_previous_main_counts',
            return_value=[{'main_count': 300}],
        ):
            result = sem_retail_services.get_layer1_stats(
                object(), date(2026, 9, 13), datetime(2026, 9, 13, 14, 0)
            )

        retailers = {
            category['name']: [
                row['retailer'] for row in category['retailers']
            ]
            for category in result['check']['categories']
        }
        self.assertEqual(['Liverpool'], retailers['TV'])
        self.assertEqual(['Liverpool', 'HomeDepot', 'Coppel'], retailers['REF'])
        self.assertEqual(['Liverpool', 'HomeDepot', 'Coppel'], retailers['LDY'])
        self.assertEqual(2100, result['check']['actual'])

    def test_layer1_truncates_display_average_but_keeps_precise_rate(self):
        current = {
            'retailer': 'Liverpool', 'batch_id': 'batch',
            'actual_count': 196, 'main_count': 196, 'bsr_count': 0,
        }
        with patch.object(
            sem_retail_services.repo,
            'get_latest_batch_counts',
            return_value=current,
        ), patch.object(
            sem_retail_services.repo,
            'get_previous_main_counts',
            return_value=[{'main_count': 196}, {'main_count': 197}],
        ):
            result = sem_retail_services.get_layer1_stats(
                object(), date(2026, 9, 7), datetime(2026, 9, 7, 12, 0)
            )

        self.assertEqual(
            [196, 588, 588],
            [category['expected'] for category in result['check']['categories']],
        )
        self.assertEqual(
            [196.5, 589.5, 589.5],
            [
                category['expected_precise']
                for category in result['check']['categories']
            ],
        )
        self.assertTrue(all(
            category['rate'] == 99.7
            for category in result['check']['categories']
        ))
        self.assertEqual(1372, result['check']['expected'])
        self.assertEqual(99.7, result['check']['rate'])

    def test_layer1_keeps_received_product_collecting(self):
        def current_counts(_cursor, product_line, _retailer, _target_date):
            count = 200 if product_line == 'sem_tv' else 0
            return {
                'retailer': 'Liverpool', 'batch_id': product_line,
                'actual_count': count, 'main_count': count, 'bsr_count': 0,
            }

        with patch.object(
            sem_retail_services.repo,
            'get_latest_batch_counts',
            side_effect=current_counts,
        ), patch.object(
            sem_retail_services.repo,
            'get_previous_main_counts',
            return_value=[{'main_count': 200}],
        ):
            check = sem_retail_services.get_layer1_stats(
                object(), date(2026, 9, 7), datetime(2026, 9, 7, 10, 0)
            )['check']

        self.assertEqual('COLLECTING', check['categories'][0]['status'])
        self.assertEqual(200, check['categories'][0]['main_count'])
        self.assertEqual('COLLECTING', check['categories'][1]['status'])
        self.assertEqual('COLLECTING', check['categories'][2]['status'])
        self.assertEqual('COLLECTING', check['status'])

    def _count_stats(self, main_count, history, *, raw_count=None, hour=14):
        current = {
            'retailer': 'Liverpool', 'batch_id': 'batch',
            'actual_count': main_count if raw_count is None else raw_count,
            'main_count': main_count, 'bsr_count': 100,
        }
        with patch.object(
            sem_retail_services.repo, 'get_latest_batch_counts',
            return_value=current,
        ), patch.object(
            sem_retail_services.repo, 'get_previous_main_counts',
            return_value=[{'main_count': count} for count in history],
        ):
            return sem_retail_services.get_layer1_stats(
                object(), date(2026, 9, 13), datetime(2026, 9, 13, hour, 0),
            )

    def test_received_retailer_waits_for_collection_window(self):
        from apps.dx.dx_layer1.common.retail_verification import apply_verification_status

        def counts(_cursor, product, retailer, _day):
            if retailer != 'Coppel':
                return None
            return {'batch_id': product, 'actual_count': 275,
                    'main_count': 275, 'bsr_count': 100}

        with patch.object(sem_retail_services.repo, 'get_latest_batch_counts',
                          side_effect=counts), patch.object(
                sem_retail_services.repo, 'get_previous_main_counts',
                return_value=[{'main_count': 275}]):
            check = sem_retail_services.get_layer1_stats(
                None, date(2026, 10, 8), datetime(2026, 10, 8, 10, 0)
            )['check']
        apply_verification_status(check)
        self.assertEqual('COLLECTING', check['status'])
        for category in check['categories']:
            for row in category['retailers']:
                received = row['retailer'] == 'Coppel'
                self.assertEqual('collecting', row['collection_phase'])
                self.assertEqual('waiting' if received else 'collecting',
                                 row['verification_state'])

    def test_received_rows_do_not_override_pending_schedule(self):
        check = self._count_stats(300, [300], hour=8)['check']
        self.assertTrue(all(row['collection_phase'] == 'pending'
                            for cat in check['categories'] for row in cat['retailers']))

    def test_layer1_count_deviation_uses_fifty_count_review_boundary(self):
        for main_count, expected_status in (
            (300, 'OK'), (313, 'OK'), (314, 'REVIEW'),
            (215, 'OK'), (214, 'REVIEW'),
        ):
            with self.subTest(main_count=main_count):
                result = self._count_stats(main_count, [264])
                self.assertEqual(expected_status, result['check']['status'])
                self.assertEqual([], result['failed_items'])
                for category in result['check']['categories']:
                    self.assertEqual(expected_status, category['status'])
                    expected_total = 264 if category['name'] == 'TV' else 792
                    self.assertEqual(expected_total, category['expected'])
                    for retailer in category['retailers']:
                        self.assertEqual(expected_status, retailer['status'])
                        self.assertEqual(264, retailer['expected'])
                        self.assertEqual(50, retailer['allowed_deviation'])

    def test_layer1_review_uses_precise_average_before_display_truncation(self):
        result = self._count_stats(314, [264, 265])
        category = result['check']['categories'][0]
        self.assertEqual('OK', category['status'])
        self.assertEqual(264, category['expected'])
        self.assertEqual(264.5, category['expected_precise'])

    def test_layer1_zero_collection_stays_critical_even_with_small_baseline(self):
        for history in ([264], [10], []):
            with self.subTest(history=history):
                result = self._count_stats(0, history, raw_count=0)
                self.assertEqual('CRITICAL', result['check']['status'])
                self.assertEqual(7, len(result['failed_items']))
                self.assertTrue(all(
                    item['error_type'] == '수집 데이터 없음'
                    for item in result['failed_items']
                ))

    def test_layer1_collected_rows_without_main_rank_need_review(self):
        result = self._count_stats(0, [264], raw_count=100)
        self.assertEqual('REVIEW', result['check']['status'])
        self.assertEqual([], result['failed_items'])

    def test_layer1_review_respects_collection_window(self):
        for hour, status in ((8, 'PENDING'), (10, 'COLLECTING'), (12, 'REVIEW'), (13, 'REVIEW'), (14, 'REVIEW')):
            with self.subTest(hour=hour):
                result = self._count_stats(314, [264], hour=hour)
                self.assertEqual(status, result['check']['status'])
                self.assertEqual([], result['failed_items'])

    def test_layer1_first_collection_without_history_is_ok(self):
        result = self._count_stats(300, [])
        self.assertEqual('OK', result['check']['status'])
        self.assertEqual([], result['failed_items'])

    def test_layer1_missing_category_takes_priority_over_review(self):
        def current_counts(_cursor, product_line, _retailer, _target_date):
            count = {'sem_tv': 314, 'sem_ref': 0, 'sem_ldy': 264}[product_line]
            return {
                'retailer': 'Liverpool', 'batch_id': product_line,
                'actual_count': count, 'main_count': count, 'bsr_count': 0,
            }

        with patch.object(
            sem_retail_services.repo, 'get_latest_batch_counts',
            side_effect=current_counts,
        ), patch.object(
            sem_retail_services.repo, 'get_previous_main_counts',
            return_value=[{'main_count': 264}],
        ):
            result = sem_retail_services.get_layer1_stats(
                object(), date(2026, 9, 13), datetime(2026, 9, 13, 14, 0),
            )
        self.assertEqual('CRITICAL', result['check']['status'])
        self.assertEqual(
            ['REVIEW', 'CRITICAL', 'OK'],
            [category['status'] for category in result['check']['categories']],
        )
        self.assertEqual(3, len(result['failed_items']))
        self.assertEqual(
            ['SEM REF (Liverpool)', 'SEM REF (HomeDepot)', 'SEM REF (Coppel)'],
            [item['source'] for item in result['failed_items']],
        )


class SemRetailValidationTests(unittest.TestCase):
    def test_format_api_accepts_all_sem_sections_and_returns_error_rows(self):
        stubs = common_stubs()
        stubs.update({
            'apps.dx.dx_layer2': package_stub('apps.dx.dx_layer2'),
            'apps.dx.dx_layer2.format_validation': package_stub(
                'apps.dx.dx_layer2.format_validation'
            ),
            'apps.dx.dx_layer2.format_validation.services': module_stub(
                'apps.dx.dx_layer2.format_validation.services',
                VALID_TABLES_FORMAT=VALID_TABLES_FORMAT,
                VALID_TABLES_RULES=VALID_TABLES_RULES,
                get_format_detail=get_format_detail,
                get_format_rules=get_format_rules,
            ),
        })
        api = load_module(
            'apps/dx/dx_layer2/format_validation/api.py',
            'apps.dx.dx_layer2.format_validation.api_sem_routing_test', stubs,
        )
        for product_line, source in SEM_SOURCE_CONFIG.items():
            if source.get('null_only'):
                continue
            with self.subTest(product_line=product_line), patch(
                'apps.dx.dx_layer2.sem_validation._latest_rows',
                return_value=([{
                    **self.row, 'id': 1, 'final_sku_price': 'invalid-price',
                }], {
                    'inspection_date': '2026-09-13',
                    'source_date': '2026-09-13', 'offset_days': 0,
                }),
            ), patch(
                'apps.dx.dx_layer2.sem_validation._load_normal_reviews',
                return_value={},
            ):
                response = api.format_detail(FakeRequest({
                    'date': '2026-09-13', 'table': source['section_code'],
                    'retailer': 'Liverpool', 'days': '1',
                }))
                self.assertEqual(200, response.status_code)
                self.assertEqual(source['table_name'], response.data['actual_table'])
                self.assertEqual(1, response.data['field_counts']['final_sku_price'])
                self.assertEqual(1, response.data['results'][0]['id'])
        self.assertEqual(400, api.format_detail(FakeRequest({
            'date': '2026-09-13', 'table': 'unregistered_table',
        })).status_code)

    def setUp(self):
        self.row = {
            'country': 'SEM',
            'account_name': 'Liverpool',
            'item': '1097076932',
            'crawl_datetime': '2026-09-07 13:32:00',
            'calendar_week': 'W37',
            'product_url': 'https://www.liverpool.com.mx/tienda/pdp/example/123',
            'final_sku_price': '$13,759.20',
            'original_sku_price': '$15,000.00',
            'star_rating': '4.8',
            'count_of_star_ratings': '20',
            'count_of_reviews': '20',
            'screen_size': '55 inch',
            'ref_capacity': '31 cu ft',
            'ref_refrigerator_type': 'French Door',
            'ldy_capacity': '22 kg',
            'ldy_loading_type': 'Front Load',
            'main_rank': 1,
            'bsr_rank': 2,
        }

    def test_exported_mexico_formats_are_accepted(self):
        for product_line in SEM_SOURCE_CONFIG:
            if SEM_SOURCE_CONFIG[product_line].get('null_only'):
                continue
            self.assertEqual([], evaluate_format(self.row, product_line))

    def test_liverpool_bundle_values_and_liter_capacity_are_accepted(self):
        tv_row = {
            **self.row,
            'screen_size': '65 inch / 55 inch / 43 inch',
            'final_sku_price': '$12,999.00 / $7,499.00 / $9,999.00',
        }
        self.assertEqual([], evaluate_format(tv_row, 'sem_tv'))
        for capacity in (
            '76L', '76 L', '76  L', '76liter', '76 liter',
            '76liters', '76 liters', '76LITER', '76l',
            '76L / 500 liters', '20cu ft', '20 cu ft', '4.5 L',
        ):
            with self.subTest(capacity=capacity):
                ref_row = {**self.row, 'ref_capacity': capacity}
                self.assertEqual([], evaluate_format(ref_row, 'sem_ref'))
        for capacity in ('76', 'L', 'liter', '76kg', '7 6L', '76L extra'):
            with self.subTest(invalid_capacity=capacity):
                ref_row = {**self.row, 'ref_capacity': capacity}
                self.assertIn('ref_capacity', evaluate_format(ref_row, 'sem_ref'))

    def test_bad_price_url_and_product_dimension_are_reported(self):
        row = {
            **self.row,
            'final_sku_price': '13759.20',
            'product_url': 'https://example.com/item',
            'screen_size': '55',
        }
        self.assertEqual(
            {'final_sku_price', 'product_url', 'screen_size'},
            set(evaluate_format(row, 'sem_tv')),
        )

    def test_identity_date_rank_and_product_type_formats_are_reported(self):
        row = {
            **self.row,
            'item': 'item-1',
            'crawl_datetime': 'not-a-date',
            'main_rank': 0,
            'bsr_rank': '-1',
            'ref_refrigerator_type': 'Bottom Freezer',
        }
        self.assertEqual(
            {
                'item', 'crawl_datetime', 'main_rank', 'bsr_rank',
                'ref_refrigerator_type',
            },
            set(evaluate_format(row, 'sem_ref')),
        )

        ldy_row = {**self.row, 'ldy_loading_type': 'Stacked'}
        self.assertEqual(
            ['ldy_loading_type'], evaluate_format(ldy_row, 'sem_ldy')
        )

    def test_normal_review_metadata_is_loaded_for_reload_badge(self):
        cursor = ScriptedCursor([{'fetchall': [(
            404, 'sku', '확인 메모', 'tester',
            datetime(2026, 9, 7, 14, 30), '항목 부재',
        )]}])

        reviews = _load_normal_reviews(
            cursor, date(2026, 9, 7), 'sem_ref', 'null_check', 'sku'
        )

        self.assertEqual('항목 부재', reviews['404_sku']['reason'])
        self.assertEqual('확인 메모', reviews['404_sku']['memo'])
        self.assertEqual(
            '2026-09-07 14:30:00', reviews['404_sku']['created_at']
        )
        self.assertEqual(
            [
                'dx_sem.dx_sem_ref_retail_com', '2026-09-07',
                'null_check', 'sku',
            ],
            cursor.calls[0][1],
        )

    def test_optional_rating_fields_may_all_be_blank(self):
        row = {
            **self.row,
            'star_rating': '',
            'count_of_star_ratings': '',
            'count_of_reviews': '',
            'original_sku_price': '',
        }
        self.assertEqual([], evaluate_format(row, 'sem_tv'))
        self.assertEqual([], _failed_rules(row))

    @patch('apps.dx.dx_layer2.sem_validation._load_normal_reviews', return_value={})
    @patch('apps.dx.dx_layer2.sem_validation._latest_rows')
    def test_null_stats_use_existing_retailer_ui_contract(
            self, latest_rows, _normal_reviews):
        latest_rows.return_value = ([{
            'country': 'SEM',
            'account_name': 'Liverpool',
            'item': 'item-1',
            'sku': None,
            'product_url': 'https://example.com',
            'retailer_sku_name': 'TV',
            'count_of_reviews': None,
            'star_rating': '4.8',
            'count_of_star_ratings': '20',
            'final_sku_price': '$10.00',
            'screen_size': '55 inch',
            'ref_capacity': '20 cu ft',
            'ldy_capacity': '20 kg',
        }], {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })
        validation = {'tables': []}

        fixture_rows, fixture_mapping = latest_rows.return_value
        latest_rows.side_effect = lambda *_args, **kwargs: (
            [] if kwargs.get('retailer') in ('HomeDepot', 'Coppel') else fixture_rows,
            fixture_mapping,
        )
        total = append_null_stats(None, date(2026, 9, 7), validation)

        self.assertEqual(6, total)
        self.assertEqual(['Liverpool', 'HomeDepot', 'Coppel'], [
            row['retailer'] for row in validation['tables'][1]['retailers']
        ])
        retailer = validation['tables'][0]['retailers'][0]
        self.assertEqual(2, retailer['total_null_count'])
        self.assertEqual(1, retailer['fields_detail']['sku'])
        self.assertEqual(1, retailer['fields_detail']['count_of_reviews'])
        self.assertNotIn('issue_count', retailer)
        self.assertNotIn('field_counts', retailer)
        self.assertNotIn('savings', retailer['fields_detail'])

    @patch('apps.dx.dx_layer2.sem_validation._load_normal_reviews')
    @patch('apps.dx.dx_layer2.sem_validation._latest_rows')
    def test_all_layer2_details_are_editable(
            self, latest_rows, normal_reviews):
        normal_reviews.return_value = {
            '1_sku': {
                'reason': '항목 부재', 'memo': '', 'created_id': 'tester',
                'created_at': '2026-09-07 14:00:00',
            },
        }
        rows = [{
            **self.row,
            'id': 1,
            'item': 'item-1',
            'sku': None,
            'retailer_sku_name': 'TV',
            'crawl_datetime': '2026-09-07 10:00:00',
        }, {
            **self.row,
            'id': 2,
            'item': 'item-1',
            'sku': 'sku-2',
            'retailer_sku_name': 'TV',
            'crawl_datetime': '2026-09-07 10:00:00',
        }]
        latest_rows.return_value = (rows, {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })

        null_result = null_detail(
            None, date(2026, 9, 7), 'sem_tv', 'sku'
        )
        format_result = format_detail(
            None, date(2026, 9, 7), 'sem_tv'
        )
        duplicate_result = duplicate_detail(
            None, date(2026, 9, 7), 'sem_tv'
        )

        for result in (null_result, format_result, duplicate_result):
            self.assertFalse(result['readonly'])
            self.assertIn('sku', result['editable_cols'])
            self.assertNotIn('savings', result['editable_cols'])
            self.assertEqual(
                'dx_sem.dx_sem_tv_retail_com', result['actual_table']
            )

        self.assertIn('batch_id', null_result['select_cols'])
        self.assertIn('main_rank', null_result['select_cols'])
        self.assertIn('bsr_rank', null_result['select_cols'])
        self.assertEqual(
            '항목 부재', null_result['normal_reviews']['1_sku']['reason']
        )
        self.assertEqual(
            '항목 부재', format_result['normal_reviews']['1_sku']['reason']
        )

        rating_result = null_detail(
            None, date(2026, 9, 7), 'sem_tv', 'star_rating'
        )
        rating_columns = rating_result['display_config']['star_rating'][
            'select_columns'
        ]
        self.assertIn('star_rating', rating_columns)
        self.assertIn('count_of_star_ratings', rating_columns)
        self.assertIn('count_of_reviews', rating_columns)

    @patch('apps.dx.dx_layer2.sem_validation._load_normal_reviews', return_value={})
    @patch('apps.dx.dx_layer2.sem_validation._latest_rows')
    def test_new_sem_tv_null_stats_and_detail_include_sku_and_screen_size(
            self, latest_rows, _normal_reviews):
        day = date(2026, 11, 27)
        mapping = {'inspection_date': str(day), 'source_date': str(day), 'offset_days': 0}
        retailers = ('Walmart', "Sam's Club")
        row = {**self.row, 'id': 3, 'retailer_sku_name': 'TV', 'sku': ' ', 'screen_size': None,
               'crawl_datetime': f'{day} 10:00:00', 'calendar_week': 'W48'}
        latest_rows.side_effect = lambda cursor, day, source, retailer: (
            [{**row, 'account_name': retailer}], mapping
        )
        cursor = Mock()
        cursor.fetchall.return_value = []
        validation = {'tables': []}
        append_null_stats(
            cursor, day, validation, category='sem_tv_retail',
            review_filter=lambda table, retailer=None: retailer is None or retailer in retailers,
        )
        cards = validation['tables'][0]['retailers']
        self.assertEqual(list(retailers), [card['retailer'] for card in cards])
        for card in cards:
            retailer = card['retailer']
            self.assertEqual(2, card['total_null_count'])
            for field in ('sku', 'screen_size'):
                with self.subTest(retailer=retailer, field=field):
                    self.assertEqual(1, card['fields_detail'][field])
                    detail = null_detail(cursor, day, 'sem_tv', field, retailer=retailer)
                    self.assertEqual([3], [record['id'] for record in detail['results']])
                    self.assertIn(field, detail['query_config'][field])
                    self.assertEqual(retailer, detail['query_retailer'])
                    self.assertIn(field, detail['editable_cols'])
                    self.assertTrue(detail['supports_null_auto_review'])
                    self.assertFalse(detail.get('readonly'))

        latest_rows.side_effect = None
        latest_rows.return_value = ([], mapping)
        validation = {'tables': []}
        append_null_stats(
            cursor, day, validation, category='sem_tv_retail',
            review_filter=lambda table, retailer=None: retailer in (None, "Sam's Club"),
        )
        pending = validation['tables'][0]['retailers'][0]
        self.assertEqual('PENDING', pending['status'])
        self.assertEqual((str(day), str(day)), (pending['inspection_date'], pending['source_date']))
        self.assertEqual(0, pending['reviewed_null_count'])
        self.assertEqual(0, pending['fields_detail']['sku'])

    def test_new_sem_tv_layer2_writes_follow_latest_production_scope(self):
        from apps.dx.dx_layer2.data_edit import services as edits
        from apps.dx.dx_layer2.null_validation import services as nulls
        from apps.dx.dx_layer2.retail_duplicate_edit import update_sku, source_for_table

        day = '2026-11-27'
        table = SEM_SOURCE_CONFIG['sem_tv']['table_name']
        context = source_for_table(table)
        for retailer in ('Walmart', "Sam's Club"):
            with self.subTest(retailer=retailer):
                for field, value, kind in (('screen_size', '55inch', 'null'), ('savings', '$100.00', 'format')):
                    cursor = ScriptedCursor([{'fetchone': (None, retailer, '001', 'latest')}, {}, {}])
                    result = edits.update_cell_value(cursor, Mock(), table, 42, field, value,
                                                     day, kind, 'tester', '')
                    self.assertTrue(result['success'], result)
                    sql, params = cursor.calls[0]
                    self.assertIn(retailer.lower(), params)
                    self.assertIn("NULLIF(BTRIM(source.batch_id), '') IS NOT NULL", sql)
                    self.assertIn("NULLIF(BTRIM(anchor.batch_id), '') IS NOT NULL", sql)
                    self.assertIn('FOR UPDATE OF source', sql)
                    self.assertIn(f'UPDATE {table} SET {field} = %s', cursor.calls[1][0])
                    self.assertIn(retailer, cursor.calls[2][1])

                cursor = ScriptedCursor([{'fetchone': (retailer, retailer, '001', 'latest')}])
                result = edits.update_cell_value(cursor, Mock(), table, 42, 'account_name', 'Liverpool',
                                                 day, 'format', 'tester', '')
                self.assertEqual(400, result['status'])
                self.assertEqual(1, len(cursor.calls))

                cursor = ScriptedCursor([
                    {'fetchone': (None, retailer, '001')},
                    {'fetchone': (42, '001', 'TV', None, retailer)},
                    {'fetchone': None}, {'fetchone': (51,)}, {'fetchone': (101,)},
                ])
                conn = Mock()
                with patch.object(nulls, 'datetime', wraps=datetime) as clock:
                    clock.now.return_value = datetime(2026, 11, 27, 16, tzinfo=timezone.utc)
                    result = nulls.save_null_review(cursor, conn, table, 42, 'sku', 'normal', '',
                                                    '해당값 정상 확인', day, 'null', 'tester')
                self.assertTrue(result['success'], result)
                self.assertIn(retailer.lower(), cursor.calls[0][1])
                self.assertIn("NULLIF(BTRIM(batch_id), '') IS NOT NULL", cursor.calls[0][0])
                conn.commit.assert_called_once()

                cursor = ScriptedCursor([{'fetchone': (None, retailer, '001')}, {}, {}])
                with patch('apps.dx.dx_layer2.retail_duplicate_edit.scoped_rows',
                           return_value=[{'id': 42}]) as scoped_rows:
                    result = update_sku(cursor, Mock(), context, 42, 'sku', 'MODEL', day, 'tester', '')
                self.assertTrue(result['success'], result)
                self.assertEqual(retailer, scoped_rows.call_args.args[-1])

    def test_new_sem_tv_format_review_post_delegates_to_normal_review_service(self):
        from apps.dx.dx_layer2.format_validation import review_api
        from types import SimpleNamespace
        import json

        day = date(2026, 11, 27)
        for retailer in ('Walmart', "Sam's Club"):
            with self.subTest(retailer=retailer):
                request = SimpleNamespace(
                    method='POST', user=SimpleNamespace(is_authenticated=True, get_username=lambda: 'tester'),
                    body=json.dumps({'date': str(day), 'table': 'sem_tv_retail', 'retailer': retailer,
                                     'action': 'review', 'keys': ['key'], 'decision': 'normal',
                                     'reason': 'reference verified'}),
                )
                cursor = Mock()
                with patch.object(review_api, 'dx_connection', return_value=nullcontext((Mock(), cursor))), \
                     patch.object(review_api.timezone, 'localdate', return_value=day), \
                     patch.object(review_api.service, 'inventory', return_value={'retailer': retailer}) as inventory, \
                     patch.object(review_api.service, 'apply_direct', return_value=51) as approve:
                    response = review_api.reviews(request)
                self.assertEqual(200, response.status_code)
                self.assertEqual({'success': True, 'event_id': 51}, json.loads(response.content))
                inventory.assert_called_once_with(cursor, day, 'sem_tv_retail', retailer)
                approve.assert_called_once()

    @patch('apps.dx.dx_layer2.sem_validation._load_normal_reviews', return_value={})
    @patch('apps.dx.dx_layer2.sem_validation._history_rows')
    @patch('apps.dx.dx_layer2.sem_validation._latest_rows')
    def test_null_detail_expands_target_items_to_daily_history(
            self, latest_rows, history_rows, _normal_reviews):
        latest_rows.return_value = ([{
            **self.row,
            'id': 3,
            'item': 'item-1',
            'sku': None,
            'crawl_datetime': '2026-09-07 10:00:00',
        }], {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })
        history_rows.return_value = [
            {**self.row, 'id': day, 'item': 'item-1', 'sku': value,
             'crawl_datetime': f'2026-09-0{day} 10:00:00'}
            for day, value in ((5, 'old-1'), (6, 'old-2'), (7, None))
        ]

        result = null_detail(
            None, date(2026, 9, 7), 'sem_tv', 'sku', days=3
        )

        self.assertEqual([5, 6, 7], [row['id'] for row in result['results']])
        self.assertTrue(result['supports_day_history'])
        self.assertEqual(3, result['history_days'])
        history_rows.assert_called_once()
        args = history_rows.call_args.args
        self.assertEqual(date(2026, 9, 5), args[2])
        self.assertEqual(date(2026, 9, 7), args[3])
        self.assertEqual(['item-1'], args[4])

    @patch('apps.dx.dx_layer2.sem_validation._load_normal_reviews', return_value={})
    @patch('apps.dx.dx_layer2.sem_validation._history_rows')
    @patch('apps.dx.dx_layer2.sem_validation._latest_rows')
    def test_format_detail_expands_history_and_exposes_all_table_columns(
            self, latest_rows, history_rows, _normal_reviews):
        latest_rows.return_value = ([{
            **self.row,
            'id': 3,
            'item': '1097076932',
            'screen_size': '55',
        }], {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })
        history_rows.return_value = [
            {
                **self.row,
                'id': day,
                'item': '1097076932',
                'screen_size': value,
                'crawl_datetime': f'2026-09-0{day} 10:00:00',
            }
            for day, value in ((5, '55 inch'), (6, '55 inch'), (7, '55'))
        ]

        result = format_detail(
            None, date(2026, 9, 7), 'sem_tv', days=3
        )

        self.assertEqual([5, 6, 7], [row['id'] for row in result['results']])
        self.assertEqual({'screen_size': 1}, result['field_counts'])
        self.assertTrue(result['supports_day_history'])
        self.assertEqual(3, result['history_days'])
        self.assertIn('batch_id', result['select_cols'])
        self.assertIn('savings', result['select_cols'])
        self.assertIn('main_rank', result['select_cols'])
        self.assertIn('bsr_rank', result['select_cols'])
        history_rows.assert_called_once()

    def test_cross_field_failures_are_classified(self):
        row = {
            **self.row,
            'star_rating': '0',
            'count_of_star_ratings': '5',
            'count_of_reviews': '4',
            'final_sku_price': '$16,000.00',
        }
        self.assertEqual(
            {
                'rating_count_consistency',
                'review_rating_count',
                'final_original_price',
            },
            set(_failed_rules(row)),
        )

    def test_rating_and_review_presence_mismatch_uses_rating_rule(self):
        rating_only = _failed_rules({
            **self.row,
            'count_of_reviews': None,
        })
        review_only = _failed_rules({
            **self.row,
            'star_rating': None,
        })

        self.assertIn('rating_count_consistency', rating_only)
        self.assertIn('rating_count_consistency', review_only)

    def test_original_price_zero_is_reported_without_price_reversal(self):
        errors = set(_failed_rules({
            **self.row,
            'final_sku_price': '$100.00',
            'original_sku_price': '$0.00',
        }))

        self.assertIn('original_price_zero', errors)
        self.assertNotIn('final_original_price', errors)

    @patch('apps.dx.dx_layer3.cross_field.sem_services._latest_rows')
    def test_cross_field_summary_exposes_only_agreed_rules(self, latest_rows):
        latest_rows.return_value = ([], {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })

        result = get_sem_cross_field_summary(
            None, date(2026, 9, 7), 'sem_tv'
        )

        self.assertEqual(
            [
                'rating_count_consistency',
                'review_rating_count',
                'final_original_price',
                'original_price_zero',
            ],
            [rule['rule_key'] for rule in result['rule_summary']],
        )
        self.assertNotIn(
            'savings',
            '|'.join(rule['select_fields'] for rule in result['rule_summary']),
        )
        rating_rules = result['rule_summary'][:2]
        self.assertTrue(all(
            rule['select_fields'] == (
                'star_rating|count_of_star_ratings|count_of_reviews'
            )
            for rule in rating_rules
        ))

    @patch('apps.dx.dx_layer3.cross_field.sem_services._latest_rows')
    def test_cross_field_detail_is_editable(self, latest_rows):
        latest_rows.return_value = ([{
            **self.row,
            'id': 1,
            'item': 'item-1',
            'final_sku_price': '$100.00',
            'original_sku_price': '$0.00',
        }], {
            'inspection_date': '2026-09-07',
            'source_date': '2026-09-07',
            'offset_days': 0,
        })

        result = get_sem_cross_field_rule_detail(
            None,
            date(2026, 9, 7),
            'sem_tv',
            'sem_tv:original_price_zero',
        )

        self.assertTrue(result['found'])
        self.assertIn('original_sku_price', result['editable_columns'])
        self.assertNotIn('savings', result['editable_columns'])
        selector_columns = result['retailer_columns']['Liverpool']
        self.assertIn('batch_id', selector_columns)
        self.assertIn('main_rank', selector_columns)
        self.assertIn('bsr_rank', selector_columns)
        self.assertIn('savings', selector_columns)
        self.assertNotIn('savings', result['editable_columns'])

    def test_main_count_uses_previous_valid_average(self):
        self.assertEqual(('ok', 100.0), get_sem_count_status(85, [90, 110]))
        self.assertEqual(('ok', 100.0), get_sem_count_status(80, [90, 110]))
        self.assertEqual(
            ('review', 100.0),
            get_sem_count_status(50, [90, 110]),
        )


if __name__ == '__main__':
    unittest.main()
