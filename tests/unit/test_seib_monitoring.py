"""Spain onboarding: D-day deadlines, original dates, batches and NULL scope."""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, patch

from django.test import override_settings
from apps.common import seib_retail as policy
from apps.common.inspection_dates import resolve_monitoring_date
from apps.common.source_dates import source_date_value, source_date_sql
from apps.dx.dx_layer1.seib_retail.seib_retail_services import get_layer1_stats
from apps.dx.dx_layer1.collection_statistics import calculations as calc
from apps.dx.dx_layer1.column_statistics import services as columns
from apps.dx.dx_layer1.column_statistics.comparison import collection_complete, compare_columns
from apps.dx.dx_layer1.common import retail_batches
from apps.dx.dx_layer1.collection_issues import queries
from apps.dx.dx_layer1.rank_monitoring import repository as ranks
from apps.dx.dx_layer1.rank_monitoring.comparison import compare as compare_ranks
from apps.dx.dx_layer1.management.commands.setup_seib import register
from apps.dx.dx_layer2 import seib_null_validation as nulls
from apps.dx.dx_layer2 import seib_duplicate_validation as duplicates
from apps.dx.dx_layer2 import seib_format_validation as formats
from apps.dx.dx_layer2.anomaly_validation.services import get_anomaly_detail


class SeibMonitoringTests(unittest.TestCase):
    day = date(2026, 10, 19)

    def test_carrefour_null_fields_and_receipt_are_retailer_specific(self):
        day = policy.CARREFOUR_START
        source = policy.SEIB_MONITORING_SOURCES['seib_tv']
        self.assertNotIn(policy.CARREFOUR, policy.active_retailers(source, day - timedelta(days=1)))
        fields = policy.get_seib_null_columns('seib_tv', policy.CARREFOUR)
        self.assertIn('sku', fields)
        self.assertIn('screen_size', fields)
        self.assertTrue({'count_of_reviews', 'count_of_star_ratings', 'star_rating', 'savings'}.isdisjoint(fields))
        self.assertIn('star_rating', policy.get_seib_null_columns('seib_tv', 'MediaMarkt'))

        cursor = Mock()
        cursor.fetchone.return_value = (None, policy.CARREFOUR, 'item1', 'new')
        self.assertIsNone(nulls.select_record(cursor, day, 'seib_tv', 42, 'star_rating'))
        self.assertEqual((None, policy.CARREFOUR, 'item1'), nulls.select_record(cursor, day, 'seib_tv', 42, 'sku'))

        now = datetime(2026, 11, 23, 5, tzinfo=policy.KST)
        cursor.fetchone.side_effect = [(30, 30, 10, 'm'), (0, 0, 0, None)] + [(30, 30, 10, 'm')] * 6
        result = get_layer1_stats(cursor, day, now)
        tv = result['check']['categories'][0]
        self.assertEqual(('OK', 30), (tv['status'], tv['actual']))
        self.assertEqual('PENDING', tv['retailers'][1]['status'])

    def test_carrefour_observation_uses_five_calendar_days_even_without_receipt(self):
        start = date(2026, 12, 4)
        prior = {'product': 'TV', 'retailer': 'Carrefour', 'slot': 'daily',
                 'date': '2026-11-29', 'main': 300, 'bsr': 100, 'total': 300,
                 'complete': True, 'baseline_eligible': True}
        data = {'country': 'SEIB', 'product': 'TV', 'retailer': 'Carrefour', 'columns': ['sku'],
                'daily': [{'date': str(start + timedelta(days=offset)), 'total': 0, 'counts': {'sku': 0}}
                          for offset in range(-1, 6)]}
        for offset, expected in [(-1, 0), (0, 1), (2, 3), (4, 5), (5, 0)]:
            day = start + timedelta(days=offset)
            row = {**prior, 'source_date': str(day), 'main': 0, 'total': 0, 'complete': False}
            result = calc.compare_rows([row], [{**prior, 'source_date': prior['date']}], 'SEIB')[0]
            self.assertEqual(expected, policy.carrefour_observation_day(day))
            self.assertEqual(bool(expected), result['observation_state'] == 'observing')
            if expected:
                self.assertEqual(expected, result['observation_days'])
                self.assertEqual([], result['alerts'])
            comparison = compare_columns(data, day, {})[0]
            self.assertEqual(bool(expected), comparison['status'] == 'observing')

    def test_carrefour_format_rules_follow_the_collector_output(self):
        example = {'item': 'VC4A-33666189', 'calendar_week': 'W01', 'star_rating': '4.375',
                   'savings': '12.5%', 'final_sku_price': '2.070,00 €', 'screen_size': '64.5 inches',
                   'product_url': 'https://www.carrefour.es/televisor/VC4A-33666189/p'}
        self.assertEqual([], formats.evaluate_format(example, 'seib_tv', 'Carrefour'))
        self.assertEqual([], formats.evaluate_format({'savings': '20,00 €'}, 'seib_tv', 'Carrefour'))
        self.assertEqual([], formats.evaluate_format({'count_of_reviews': None, 'savings': ''}, 'seib_tv', 'Carrefour'))
        invalid = {**example, 'star_rating': '5.1', 'product_url': 'https://www.carrefour.es.example/p'}
        self.assertEqual({'star_rating', 'product_url'}, set(formats.evaluate_format(invalid, 'seib_tv', 'Carrefour')))
        self.assertIn('item', formats.evaluate_format(example, 'seib_tv', 'MediaMarkt'))
        self.assertEqual([], formats.get_format_rule_details('seib_ref', 'Carrefour'))

    def test_carrefour_format_history_keeps_exact_current_approvals_and_itemless_targets(self):
        day = date(2026, 12, 4)
        mapping = resolve_monitoring_date(day, 'SEIB', 'seib_tv')
        current = [{'id': 11, 'item': 'one', 'savings': '101%', 'final_sku_price': '20 USD'},
                   {'id': 12, 'item': '', 'savings': '102%'}]
        with (patch.object(nulls, 'latest_rows', return_value=(current, mapping)),
              patch.object(nulls, '_history_rows', return_value=[current[0]]),
              patch.object(formats, '_normal_reviews', return_value={'11_final_sku_price': {}})):
            result = formats.format_detail(Mock(), day, 'seib_tv_retail', 'Carrefour', days=3)
        self.assertEqual({'savings': 2}, result['field_counts'])
        self.assertEqual([(11, ['savings']), (12, ['savings'])],
                         [(row['id'], row['error_fields']) for row in result['results']])
        self.assertEqual('Carrefour', result['query_retailer'])

    def test_layer2_eci_test_checks_are_visible_readonly_and_do_not_affect_totals(self):
        day = date(2026, 11, 20)
        category = 'seib_ref_retail'
        cursor = Mock()
        cursor.fetchall.return_value = []
        fields = policy.get_seib_null_columns('seib_ref')
        media = dict.fromkeys(fields, 'ok') | {'id': 1, 'item': 'M1'}
        eci = [media | {'id': i, 'item': 'A12', 'account_name': 'ECI', 'ref_capacity': None,
                        'batch_id': 'e_test'} for i in (2, 3)]

        def latest(_cursor, target, source, retailer, *, include_preview=False):
            return ((eci if include_preview else []) if retailer == 'ECI' else [media],
                    resolve_monitoring_date(target, 'SEIB', source['source_key']))

        with patch.object(nulls, 'latest_rows', side_effect=latest), \
             patch.object(duplicates, 'latest_rows', side_effect=latest), \
             patch.object(nulls, 'review_state', return_value=({}, {}, [])) as review:
            for preview_present in (True, False):
                validations = [{'tables': []}, {'tables': []}]
                self.assertEqual(0, nulls.append_null_stats(cursor, day, validations[0], category))
                self.assertEqual(0, duplicates.append_duplicate_stats(cursor, day, validations[1], category))
                for validation, metric, count in zip(validations, ('total_null_count', 'duplicate_groups'), (2, 1)):
                    table = validation['tables'][0]
                    self.assertEqual(1, table['total_records'])
                    self.assertEqual(0, table['total_issues'])
                    if preview_present:
                        self.assertTrue(table['retailers'][1]['preview_mode'])
                        self.assertEqual(count, table['retailers'][1][metric])
                    else:
                        self.assertEqual(['MediaMarkt'], [r['retailer'] for r in table['retailers']])
                if preview_present:
                    detail = nulls.null_detail(cursor, day, category, 'ECI', 'ref_capacity')
                    duplicate = get_anomaly_detail(cursor, day, category, 'ECI', 1, 1, 50)
                    self.assertEqual(2, len(detail['results']))
                    self.assertEqual(1, duplicate['results']['total_groups'])
                    for payload in (detail, duplicate):
                        self.assertTrue(payload['readonly'])
                        self.assertEqual([], payload['editable_cols'])
                    eci.clear()
            self.assertTrue(all(call.kwargs['retailer'] == 'MediaMarkt' for call in review.call_args_list))

    def test_eci_appliances_omit_test_dates_and_keep_same_latest_batch_contract(self):
        for product in ('REF', 'LDY'):
            source = policy.get_seib_source('seib_' + product.lower())
            start = policy.ECI_APPLIANCE_START
            self.assertNotIn('ECI', policy.active_retailers(source, '2026-11-21'))
            self.assertIn('ECI', policy.active_retailers(source, start))
            self.assertIn('ECI', policy.active_retailers(source, '2026-11-20', include_preview=True))
            _, _, params = policy.latest_scope(source, '2026-11-20', start, 'ECI')
            self.assertEqual(['2026-11-22', '2026-11-22', 'eci', 'eci'], params)
            _, _, params = policy.latest_scope(source, '2026-11-20', '2026-11-20', 'ECI', include_preview=True)
            self.assertEqual(['2026-11-20', '2026-11-20', 'eci', 'eci'], params)
            self.assertEqual({}, queries.raw_counts('SEIB', product, 'ECI', date(2026, 11, 20), date(2026, 11, 21)))
            rank_source = columns.select_source('SEIB', product, 'ECI')
            retailer = rank_source['retailers'][-1]
            rank_columns = dict.fromkeys(source['columns'], 'text')
            sql, params, _ = ranks.query_spec(rank_source, retailer, rank_columns, start, 'bsr')
            self.assertIn('source.bsr_rank AS product_rank', sql)
            self.assertIn('NULLIF(BTRIM(CAST(source.product_rank AS TEXT))', sql)
            self.assertEqual(['2026-11-22', '2026-11-23'], params[-2:])
            sql, params, _ = ranks.query_spec(rank_source, retailer, rank_columns, date(2026, 11, 21), 'bsr')
            self.assertEqual(['2026-11-20', '2026-11-21'], params[-2:])

    def test_eci_ref_and_ldy_stop_collecting_at_0400_kst(self):
        day = date(2026, 11, 23)
        media = (300, 300, 100, 'm1')
        for hour, minute, phase, status in (
                (0, 59, 'pending', 'PENDING'), (1, 0, 'collecting', 'COLLECTING'),
                (3, 59, 'collecting', 'COLLECTING'), (4, 0, 'complete', 'OK')):
            now = datetime(2026, 11, 23, hour, minute, tzinfo=policy.KST)
            cursor = Mock()
            cursor.fetchone.return_value = media
            result = get_layer1_stats(cursor, day, now.astimezone(timezone.utc))
            for category in result['check']['categories'][1:3]:
                row = next(r for r in category['retailers'] if r['retailer'] == 'ECI')
                self.assertEqual(('KST 01:00~04:00', phase, status),
                                 (row['collection_window'], row['collection_phase'], row['status']))
                self.assertEqual(phase == 'complete', collection_complete(
                    'SEIB', category['category'], 'ECI', day, now))
            if hour == 4:
                dryer = next(r for r in result['check']['categories'][-1]['retailers'] if r['retailer'] == 'ECI')
                self.assertEqual(('KST 08:00~09:00', 'pending'), (dryer['collection_window'], dryer['collection_phase']))
                missing = (0, 0, 0, None)
                cursor.fetchone.side_effect = [media, missing, media, missing, media, missing, media, media]
                result = get_layer1_stats(cursor, day, now)
                self.assertEqual(['SEIB REF (ECI)', 'SEIB LDY (ECI)'], [r['source'] for r in result['failed_items']])

    def test_eci_preview_receipt_is_visible_but_deletion_does_not_change_status_or_totals(self):
        day = date(2026, 11, 20)
        now = datetime(2026, 11, 21, tzinfo=policy.KST)
        media = (300, 300, 100, 'm1')
        dryer = (60, 60, 50, 'e_dryer')
        checks = []
        for test_batch in ((303, 300, 100, 'e1'), (0, 0, 0, None)):
            cursor = Mock()
            cursor.fetchone.side_effect = [media, media, test_batch, media, test_batch, media, dryer]
            result = get_layer1_stats(cursor, day, now)
            self.assertEqual([], result['failed_items'])
            checks.append(result['check'])
        before, after = checks
        self.assertEqual((before['actual'], before['status']), (after['actual'], after['status']))
        self.assertEqual(303, before['categories'][1]['retailers'][1]['actual'])
        self.assertEqual(['MediaMarkt'], [r['retailer'] for r in after['categories'][1]['retailers']])
        rows = calc.normalize_check(before, 'SEIB', day)
        row = next(r for r in rows if r['product'] == 'REF' and r['retailer'] == 'ECI')
        self.assertTrue(row['preview_mode'])
        self.assertFalse(calc.observation_eligible(row))

    def test_eci_rank_preview_preserves_original_samsung_rank_without_signals(self):
        day = date(2026, 11, 20)
        rows = [{'date': str(day), 'id': 1, 'item': 'A123', 'sku': 'RF123',
                 'name': 'Samsung REF', 'url': '', 'rank': 25, 'batch_id': 'eci20'}]
        for samsung in (False, True):
            view = compare_ranks(rows, day, samsung=samsung, limit=100,
                                 active_from=policy.ECI_APPLIANCE_START, preview=True)
            self.assertEqual('preview', view['coverage'][1]['state'])
            self.assertEqual(25, view['products'][0]['cells'][1]['rank'])
            self.assertEqual(0, view['counts']['review'])
        deleted = compare_ranks([], day, active_from=policy.ECI_APPLIANCE_START, preview=True)
        self.assertEqual([], deleted['products'])
        self.assertEqual(0, deleted['counts']['missing'])

    def test_eci_column_comparison_starts_after_five_completed_operating_days(self):
        daily = [{'date': f'2026-11-{d}', 'total': 100 if d != 24 else 0,
                  'counts': {'sku': 100 if d < 27 else 20}} for d in range(20, 29)]
        data = {'country': 'SEIB', 'product': 'REF', 'retailer': 'ECI', 'active_from': '2026-11-22',
                'columns': ['sku'], 'daily': daily}
        completed = {day['date']: True for day in daily}
        preview = compare_columns(data, date(2026, 11, 20), completed)[0]
        self.assertEqual(('preview', 100, None), (preview['status'], preview['current'], preview['baseline']))
        self.assertEqual('insufficient', compare_columns(data, date(2026, 11, 27), completed)[0]['status'])
        comparison = compare_columns(data, date(2026, 11, 28), completed)[0]
        self.assertEqual((5, 100, 'abnormal'), (comparison['history_days'], comparison['baseline'], comparison['status']))

    def test_original_dates_and_same_day_mapping(self):
        for raw, expected in [('2026-10-18T23:59:59-04:00', '2026-10-18'),
                              ('2026-10-19T00:00:00+09:00', '2026-10-19')]:
            self.assertEqual(expected, source_date_value(raw))
        for key, source in policy.SEIB_SOURCE_CONFIG.items():
            mapping = resolve_monitoring_date(self.day, 'SEIB', key)
            self.assertEqual('2026-10-19', mapping['source_date'])
            self.assertEqual(0, mapping['offset_days'])
            cte, scope, params = policy.latest_scope(source, '2026-10-01', '2026-10-19')
            self.assertEqual(['2026-10-18', '2026-10-19', 'mediamarkt', 'mediamarkt'], params)
            self.assertIn(source_date_sql('anchor.crawl_datetime'), cte)
            self.assertIn('ORDER BY', cte)
            self.assertIn('anchor.id DESC', cte)
            self.assertIn('latest.source_date', scope)
            self.assertNotIn('AT TIME ZONE', cte + scope)
            self.assertNotIn('page_type', cte + scope)

    def test_deadline_boundaries_and_timezone_are_separate_from_date_key(self):
        for hour, minute, expected in [(0, 59, 'pending'), (1, 0, 'collecting'),
                                       (3, 59, 'collecting'), (4, 0, 'complete')]:
            now = datetime(2026, 10, 19, hour, minute, tzinfo=policy.KST)
            self.assertEqual(expected, policy.collection_phase(self.day, now))
            self.assertEqual(expected, policy.collection_phase(self.day, now.astimezone(timezone.utc)))
            self.assertEqual(expected == 'complete', collection_complete('SEIB', 'TV', 'MediaMarkt', self.day, now))
        cursor = Mock()
        before = get_layer1_stats(cursor, date(2026, 10, 17), datetime(2026, 10, 19, 5, tzinfo=policy.KST))
        self.assertEqual('PENDING', before['check']['status'])
        self.assertTrue(all(not c['retailers'] for c in before['check']['categories']))
        cursor.execute.assert_not_called()

    def test_missing_after_four_is_critical_even_without_history(self):
        cursor = Mock()
        cursor.fetchone.return_value = (0, 0, 0, None)
        result = get_layer1_stats(cursor, self.day, datetime(2026, 10, 19, 4, tzinfo=policy.KST))
        self.assertEqual('CRITICAL', result['check']['status'])
        self.assertEqual(4, len(result['failed_items']))
        rows = calc.normalize_check(result['check'], 'SEIB', self.day)
        self.assertEqual(4, len(rows))
        for row in calc.compare_rows(rows, [], country='SEIB'):
            self.assertEqual('missing', row['bsr_comparison_state'])
            self.assertEqual('CRITICAL', row['base_status'])
            self.assertEqual('db_original', row['source_date_basis'])

    def test_overlap_and_variable_bsr_do_not_create_fixed_100_errors(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(300, 300, 100, 'm1'), (217, 206, 100, 'm1'),
                                      (291, 291, 100, 'm1'), (74, 66, 59, 'm1')]
        result = get_layer1_stats(cursor, self.day, datetime(2026, 10, 19, 4, tzinfo=policy.KST))
        self.assertEqual(882, result['check']['actual'])
        rows = calc.normalize_check(result['check'], 'SEIB', self.day)
        for row in rows:
            self.assertTrue(calc.variable_bsr(row, 'SEIB'))
            self.assertEqual(('median_28d', 'observing', None, None),
                             calc._compare_bsr(dict(row, observation_state='observing'), [], 'SEIB'))
            history = [dict(row, source_date=f'2026-10-{d}', bsr=100) for d in range(18, 23)]
            for count, status in [(86, None), (85, 'VOLUME_REVIEW'), (80, 'VOLUME_LOW')]:
                alert = calc._compare_bsr(dict(row, bsr=count, observation_state='ready'), history, 'SEIB')[3]
                self.assertEqual(status, alert['status'] if alert else None)

    def test_batch_details_keep_both_batches_and_original_date(self):
        cursor = Mock()
        cursor.fetchall.return_value = [('m_old', 't1', 't1', 80, 59, False, 88),
                                       ('m_new', 't2', 't2', 66, 59, True, 74)]
        cursor.mogrify.return_value = b'SELECT *;'
        result = retail_batches.fetch_batch_details(cursor, 'seib_retail', 'seib_ldy_dryer', '2026-10-19', 'MediaMarkt')
        self.assertEqual([False, True], [row['applied'] for row in result['batches']])
        sql, params = cursor.execute.call_args.args
        self.assertEqual(('2026-10-19', 'mediamarkt'), params)
        self.assertIn(source_date_sql('crawl_datetime'), sql)
        self.assertNotIn('page_type', sql)

    def test_type_fields_remain_in_statistics_only(self):
        for key, config in policy.SEIB_SOURCE_CONFIG.items():
            required = policy.get_seib_null_columns(key)
            fields = columns.ordered_columns(config['columns'])
            self.assertEqual(11, len(required))
            self.assertEqual(11 if key == 'seib_tv' else 12, len(fields))
            source = columns.select_source('SEIB', config['category'], 'MediaMarkt')
            sql, params = columns.query_spec(source, source['retailers'][0], fields, date(2026, 10, 1), self.day)
            self.assertIn('2026-10-18', params)
            self.assertIn('latest.chosen_batch', sql)
            self.assertNotIn('page_type', sql)
            for optional in ('original_sku_price', 'savings', 'main_rank', 'bsr_rank', 'loading_type', 'ref_refrigerator_type'):
                self.assertNotIn(optional, required)
            if key in ('seib_ldy', 'seib_ldy_dryer'):
                self.assertIn('loading_type', fields)
                self.assertIn('capacity', required)
            for value in (0, '0', '0.0'):
                self.assertFalse(nulls.missing(value))
            for value in (None, '', '  '):
                self.assertTrue(nulls.missing(value))

    def test_null_review_selects_only_current_batch_and_allowed_field(self):
        cursor = Mock()
        cursor.fetchone.return_value = (None, 'MediaMarkt', 'item1', 'm_new')
        self.assertEqual((None, 'MediaMarkt', 'item1'), nulls.select_record(cursor, self.day, 'seib_ldy', 42, 'capacity'))
        sql, params = cursor.execute.call_args.args
        self.assertIn('source.batch_id IS NOT DISTINCT FROM latest.batch_id', sql)
        self.assertIn('FOR UPDATE OF source', sql)
        self.assertEqual(['2026-10-19', '2026-10-19', 'mediamarkt', 'mediamarkt', 42], params)
        with self.assertRaises(ValueError):
            nulls.select_record(cursor, self.day, 'seib_ldy', 42, 'loading_type')

    @override_settings(DEBUG=True)
    def test_registration_is_test_isolated_and_does_not_enable_other_layers(self):
        cursor = Mock()
        cursor.fetchone.return_value = (11,)
        register(cursor)
        queries = '\n'.join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn('public.test_monitoring_null_column', queries)
        self.assertNotIn('public.monitoring_null_column', queries)
        self.assertNotIn('format_rule', queries)
        self.assertNotIn('UPDATE dx_seib.', queries)
