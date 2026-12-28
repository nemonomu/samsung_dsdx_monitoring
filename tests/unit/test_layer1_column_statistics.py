import json
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.urls import resolve

from apps.common.monitoring_cache import invalidate_monitoring_cache
from apps.dx.dx_layer1.column_statistics import api, services
from apps.dx.dx_layer1.column_statistics.comparison import (
    KST, compare_columns, collection_complete,
)


class ColumnStatisticsTests(unittest.TestCase):
    def test_order_and_exclusions_do_not_depend_on_missing_counts(self):
        columns = ['savings', 'star_rating', 'offer', 'id', 'sku', 'item',
                   'main_rank', 'bsr_rank', 'crawl_datetime', 'country',
                   'account_name', 'calendar_week', 'discount_type', 'item']
        self.assertEqual(services.ordered_columns(columns), [
            'item', 'sku', 'star_rating', 'savings', 'discount_type', 'offer'])

    def test_catalog_has_all_countries_and_no_all_selection(self):
        self.assertEqual({s['country'] for s in services.catalog()},
                         {'SEA', 'SEDA', 'SEG', 'SIEL', 'SEM', 'TSE', 'SEIB', 'SEUK'})
        for country, product, retailer in [('ALL', 'TV', 'Amazon'),
                                           ('SEA', 'TV', "Amazon'; SELECT 1"),
                                           ('SEG', 'LDY', 'Amazon')]:
            with self.assertRaises(ValueError):
                services.select_source(country, product, retailer)

    def test_column_catalog_endpoint_requires_login_and_returns_current_scopes(self):
        url = '/dx/layer1/api/column-statistics/catalog/'
        view = resolve(url).func
        factory = RequestFactory()
        request = factory.get(url)
        with patch.object(api, 'catalog', wraps=services.catalog) as catalog:
            self.assertEqual(view(request).status_code, 401)
            self.assertEqual(view(factory.post(url)).status_code, 405)
            catalog.assert_not_called()
            request.user = SimpleNamespace(is_authenticated=True)
            response = view(request)
            catalog.assert_called_once_with()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'scopes': services.catalog()})

    def test_new_sem_tv_columns_use_latest_batch_and_launch_date(self):
        for name in ('Walmart', "Sam's Club"):
            source = services.select_source('SEM', 'TV', name)
            retailer = next(r for r in source['retailers'] if r['name'] == name)
            sql, params = services.query_spec(
                source, retailer, ['item', 'screen_size'], date(2026, 11, 20), date(2026, 11, 27))
            self.assertEqual([name.lower(), '2026-11-27', '2026-11-27', name.lower()], params)
            self.assertIn("NULLIF(BTRIM(source.batch_id), '') IS NOT NULL", sql)
            self.assertIn('latest AS', sql)

    def test_column_samples_use_the_same_completed_history_and_latest_batch(self):
        field, target = 'sku_status', date(2026, 12, 2)
        counts = {'country': 'SEDA', 'product': 'REF', 'retailer': 'Magalu', 'columns': [field],
                  'sku_from_master': False, 'daily': [
                      {'date': '2026-11-24', 'total': 1, 'counts': {field: 1}},
                      {'date': '2026-12-01', 'total': 1, 'counts': {field: 1}},
                      {'date': '2026-12-02', 'total': 1, 'counts': {field: 0}},
                  ]}
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            ('2026-11-24', 11, 'prior', 'item', 'https://shop.test/offer', None, '10', 'blue', 'Direct', 'store', 'sku', '\t', True, 1, 1, 'previous_hash'),
            ('2026-12-02', 22, 'current', 'item', 'https://shop.test/offer', None, '10', 'blue', 'Direct', 'store', 'sku', None, False, 1, 1, 'current_hash'),
        ]
        def complete(country, product, retailer, day, now):
            return day != date(2026, 12, 1)
        with patch.object(services, 'daily_counts', return_value=counts) as history, patch(
                'apps.dx.dx_layer1.column_statistics.comparison.collection_complete', side_effect=complete):
            result = services.comparison_rows('SEDA', 'REF', 'Magalu', field, target, cursor=cursor)
        history.assert_called_once_with('SEDA', 'REF', 'Magalu', target, 29, cursor=cursor)
        sql, params = cursor.execute.call_args.args
        self.assertEqual(sql.count('%s'), len(params))
        self.assertIn('latest AS', sql)
        self.assertIn('latest.chosen_batch', sql)
        self.assertEqual(params[-4:], ['2026-11-24', '2026-12-02', 0, 500])
        self.assertEqual(result['previous_date'], '2026-11-24')
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['previous'][0]['offer'], 'Direct')
        self.assertTrue(result['previous'][0]['present'])
        self.assertFalse(result['current'][0]['present'])

    def test_column_samples_follow_uneven_cohorts_and_reject_a_changed_snapshot(self):
        field, target = 'sku_status', date(2026, 12, 2)
        prior = '2026-12-01'
        counts = {'country': 'SEDA', 'product': 'REF', 'retailer': 'Magalu', 'columns': [field],
                  'sku_from_master': False, 'daily': [
                      {'date': prior, 'total': 1, 'counts': {field: 1}},
                      {'date': str(target), 'total': 501, 'counts': {field: 501}},
                  ]}
        cursor = MagicMock()

        def sample(day, record_id, total, fingerprint):
            return (day, record_id, 'batch', 'item', None, None, None, None, None, None, None, 'ready',
                    True, total, total, fingerprint)

        cursor.fetchall.side_effect = [
            [sample(prior, 900, 1, 'prior'), *(sample(str(target), i, 501, 'current') for i in range(1, 501))],
            [sample(prior, None, 1, 'prior'), sample(str(target), 501, 501, 'current')],
            [sample(prior, None, 1, 'prior'), sample(str(target), 501, 501, 'changed')],
        ]
        selection = ('SEDA', 'REF', 'Magalu', field, target)
        with patch.object(services, 'daily_counts', return_value=counts), patch(
                'apps.dx.dx_layer1.column_statistics.comparison.collection_complete', return_value=True):
            first = services.comparison_rows(*selection, cursor=cursor)
            self.assertEqual((first['status'], first['next_offset']), ('paged', 500))
            self.assertEqual(first['totals'], {'previous': 1, 'current': 501})
            continuation = {'offset': first['next_offset'], 'snapshot': first['snapshot']}
            second = services.comparison_rows(*selection, cursor=cursor, **continuation)
            self.assertEqual((second['status'], second['next_offset']), ('complete', None))
            self.assertEqual(second['snapshot'], first['snapshot'])
            self.assertEqual(second['previous'], [])
            self.assertEqual([row['record_id'] for row in second['current']], [501])
            with self.assertRaises(services.ComparisonSnapshotChanged):
                services.comparison_rows(*selection, cursor=cursor, **continuation)

    def test_column_sample_endpoint_requires_login_and_passes_source_date(self):
        params = {'country': 'SEDA', 'product': 'REF', 'retailer': 'Magalu',
                  'column': 'sku_status', 'source_date': '2026-12-02'}
        request = RequestFactory().get('/dx/layer1/api/column-statistics/samples/', params)
        with patch.object(services, 'comparison_rows', return_value={'status': 'complete'}) as query:
            self.assertEqual(api.samples(request).status_code, 401)
            query.assert_not_called()
            request.user = SimpleNamespace(is_authenticated=True)
            response = api.samples(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'status': 'complete'})
        query.assert_called_once_with('SEDA', 'REF', 'Magalu', 'sku_status', date(2026, 12, 2))

    def test_home_depot_types_are_required_even_when_config_skips_them(self):
        from apps.dx.dx_layer4.collection_status.email_services import _configured_retailers
        for product, field in [('REF', 'ref_refrigerator_type'), ('LDY', 'ldy_loading_type')]:
            source = services.select_source('SEA', product, 'HomeDepot')
            source = {**source, 'retailers': tuple(r for r in source['retailers'] if r['name'] == 'HomeDepot')}
            cursor = MagicMock()
            cursor.fetchall.return_value = [('item', 'HomeDepot', False), (field, 'HomeDepot', True)]
            self.assertIn(field, _configured_retailers(cursor, source)[0]['columns'])

    def test_home_depot_dates_and_batch_are_consistent_with_email(self):
        source = services.select_source('SEA', 'REF', 'HomeDepot')
        retailer = next(r for r in source['retailers'] if r['name'] == 'HomeDepot')
        sql, params = services.query_spec(source, retailer, ['item', 'ref_refrigerator_type'], date(2026, 9, 20), date(2026, 9, 23))
        self.assertNotIn("AT TIME ZONE 'America/New_York'", sql)
        self.assertIn('LEFT(BTRIM(CAST(', sql)
        self.assertNotIn('source.page_type', sql)
        self.assertIn('IS NOT DISTINCT FROM latest.chosen_batch', sql)
        self.assertIn("'2026-09-20'", sql)
        self.assertEqual(params, ['homedepot', '2026-09-20', '2026-09-23', 'homedepot'])

    def test_counts_use_presence_without_discount_or_numeric_value_rules(self):
        source = services.select_source('SEA', 'TV', 'Bestbuy')
        retailer = source['retailers'][1]
        sql, _ = services.query_spec(source, retailer, ['original_sku_price', 'star_rating'], date(2026, 9, 20), date(2026, 9, 23))
        self.assertNotIn('savings', sql)
        self.assertNotIn(' > 0', sql)
        self.assertIn('source.star_rating IS NULL', sql)
        self.assertNotIn('latest AS', sql)

    def test_sea_tv_sku_uses_uncorrelated_membership_without_joining_master_rows(self):
        source = services.select_source('SEA', 'TV', 'Amazon')
        sql, _ = services.query_spec(source, source['retailers'][0], ['sku'], date(2026, 9, 20), date(2026, 9, 23))
        self.assertIn('sku_keys AS MATERIALIZED', sql)
        self.assertIn('FROM public.tv_item_mst WHERE sku IS NOT NULL', sql)
        self.assertIn('CASE WHEN source.item IS NULL', sql)
        self.assertIn('(SELECT account_name FROM sku_keys WHERE item IS NULL)', sql)
        self.assertIn('(SELECT item, account_name FROM sku_keys WHERE item IS NOT NULL)', sql)
        self.assertNotIn('JOIN sku_keys', sql)
        self.assertNotIn('EXISTS (SELECT 1 FROM public.tv_item_mst', sql)
        self.assertIn('source.redirect, FALSE) IS NOT TRUE', sql)

    def test_missing_days_are_zero_totals_and_collected_zero_is_retained(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [('2026-09-23', 10, 10, 0)]
        @contextmanager
        def connection():
            yield None, cursor
        def configured(_cursor, source):
            self.assertEqual([r['name'] for r in source['retailers']], ['Amazon'])
            return [{**source['retailers'][0], 'columns': ('item', 'savings')}]
        with patch.object(services, 'dx_connection', connection), patch.object(services, '_configured_retailers', configured):
            result = services.daily_counts('SEA', 'TV', 'Amazon', date(2026, 9, 23), 2)
        self.assertEqual(result['daily'][0], {'date': '2026-09-22', 'total': 0, 'counts': {'item': 0, 'savings': 0}})
        self.assertEqual(result['daily'][1]['counts']['savings'], 0)
        self.assertEqual(result['daily'][1]['total'], 10)

    def test_discontinued_fields_are_absent_from_statistics_and_alert_comparisons(self):
        policies = (
            ('SEG', ('TV', 'REF', 'LDY'), 'OTTO', 'summarized_review_content'),
            ('SEA', ('REF', 'LDY'), 'Lowes', 'available_quantity_for_purchase_fastdelivery'),
            ('SIEL', ('TV', 'REF', 'LDY'), 'Amazon', 'fastest_delivery'),
        )
        for country, products, retailer, field in policies:
            for product in products:
                with self.subTest(country=country, product=product, retailer=retailer):
                    cursor = MagicMock()
                    # A stale active DB setting must not restore a discontinued field.
                    cursor.fetchall.side_effect = [
                        [('item', retailer, False), (field, retailer, False)], [],
                    ]
                    @contextmanager
                    def connection():
                        yield None, cursor
                    with patch.object(services, 'dx_connection', connection):
                        data = services.daily_counts(country, product, retailer, date(2026, 9, 23), 29)
                    self.assertIn('item', data['columns'])
                    self.assertNotIn(field, data['columns'])
                    self.assertTrue(all(field not in day['counts'] for day in data['daily']))
                    self.assertNotIn('source.' + field, cursor.execute.call_args.args[0])
                    comparisons = compare_columns(data, date(2026, 9, 23), {day['date']: True for day in data['daily']})
                    self.assertNotIn(field, [row['column'] for row in comparisons])


class ColumnStatisticsApiTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MONITORING_CACHE_ENABLED=True, MONITORING_CACHE_DIR=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)
        cache.clear()
        self.factory = RequestFactory()
        raw = patch.object(api, 'raw_counts', return_value={})
        raw.start()
        self.addCleanup(raw.stop)

    def test_inspection_day_maps_once_and_queries_previous_source_day(self):
        fixture = {'columns': [], 'dates': ['2026-10-19'], 'daily': []}
        with patch.object(api, 'daily_counts', return_value=fixture) as query, \
                patch.object(api, 'attach_comparisons', side_effect=lambda data, target: dict(data, comparison_date=str(target))):
            result = json.loads(api.daily(self.factory.get('/', {'date': '2026-10-20', 'country': 'SEA'})).content)
        self.assertEqual(query.call_args.args[3], date(2026, 10, 19))
        self.assertEqual(result['inspection_date'], '2026-10-20')
        self.assertEqual(result['comparison_date'], '2026-10-19')

    def test_d0_country_keeps_inspection_date(self):
        fixture = {'columns': [], 'dates': [], 'daily': []}
        with patch.object(api, 'daily_counts', return_value=fixture) as query, \
                patch.object(api, 'attach_comparisons', side_effect=lambda data, target: dict(data)):
            result = json.loads(api.daily(self.factory.get('/', {'date': '2026-10-20', 'country': 'SIEL'})).content)
        self.assertEqual(query.call_args.args[3], date(2026, 10, 20))
        self.assertEqual(result['offset_days'], 0)

    def test_invalid_selection_and_unbounded_period_do_not_query_database(self):
        with patch.object(api, 'daily_counts') as query:
            for params in [{'country': 'ALL'}, {'days': '500'}, {'date': '2026-02-30'}, {'date': '9999-12-31'}]:
                self.assertEqual(api.daily(self.factory.get('/', params)).status_code, 400)
            query.assert_not_called()

    def test_query_failure_is_not_shown_as_zero_or_cached(self):
        with patch.object(api, 'daily_counts', side_effect=RuntimeError('private database detail')) as query:
            for _ in range(2):
                response = api.daily(self.factory.get('/', {'date': '2026-09-20'}))
                self.assertEqual(response.status_code, 503)
                self.assertNotIn('private', response.content.decode())
            self.assertEqual(query.call_count, 2)

    def test_success_is_cached_per_selection(self):
        fixture = {'columns': ['item'], 'dates': ['2026-09-20'], 'daily': []}
        with patch.object(api, 'daily_counts', return_value=fixture) as query, \
                patch.object(api, 'attach_comparisons', side_effect=lambda data, _: dict(data)):
            response = api.daily(self.factory.get('/', {'date': '2026-09-20'}))
            self.assertEqual(json.loads(response.content)['columns'], ['item'])
            api.daily(self.factory.get('/', {'date': '2026-09-20'}))
            self.assertEqual(query.call_count, 1)
            api.daily(self.factory.get('/', {'date': '2026-09-20', 'retailer': 'Walmart'}))
            self.assertEqual(query.call_count, 2)

    def test_detail_cache_uses_correction_generation_and_bypasses_on_refresh(self):
        from apps.dx.dx_layer1.column_statistics import observations, overview

        params = {'country': 'SIEL', 'date': '2026-09-20'}

        def window(price_count):
            return {'columns': ['sale_price'], 'dates': [params['date']],
                    'daily': [{'date': params['date'], 'total': 1, 'counts': {'sale_price': price_count}}]}

        def price_count(**extra):
            response = api.daily(self.factory.get('/', {**params, **extra}))
            self.assertEqual(response.status_code, 200)
            return json.loads(response.content)['daily'][-1]['counts']['sale_price']

        with patch.object(observations, 'remember_comparison'), \
                patch.object(api, 'attach_comparisons', side_effect=lambda data, _: dict(data)), \
                patch.object(api, 'daily_counts', side_effect=[window(1), window(0), window(1)]) as query:
            self.assertEqual(price_count(), 1)
            self.assertEqual(price_count(), 1)
            invalidate_monitoring_cache()
            self.assertEqual(price_count(), 0)
            with override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'}), \
                    patch.object(overview, 'live_counts') as live, \
                    patch.object(overview, 'detail_counts') as prepared:
                self.assertEqual(price_count(refresh='1', prepared='1', reuse_history='1'), 1)
                live.assert_not_called()
                prepared.assert_not_called()
            self.assertEqual(price_count(), 1)
            self.assertEqual(query.call_count, 3)

            # A result read before a concurrent correction cannot fill the new generation.
            def in_flight(*args):
                invalidate_monitoring_cache()
                query.side_effect = [window(0)]
                return window(1)

            query.side_effect = in_flight
            self.assertEqual(price_count(refresh='1'), 1)
            self.assertEqual(price_count(), 0)

            invalidate_monitoring_cache()

            def older_read(*args):
                query.side_effect = [window(0)]
                self.assertEqual(price_count(refresh='1'), 0)
                return window(1)

            query.side_effect = older_read
            self.assertEqual(price_count(), 1)
            self.assertEqual(price_count(), 0)

    def test_baseline_window_is_independent_of_display_days_and_cache_is_not_trimmed(self):
        dates = [str(date(2026, 9, 20) - timedelta(days=28-i)) for i in range(29)]
        fixture = {'columns': ['item'], 'dates': dates, 'daily': [{'date': d} for d in dates]}
        with patch.object(api, 'daily_counts', return_value=fixture) as query, \
                patch.object(api, 'attach_comparisons', side_effect=lambda data, _: dict(data)):
            first = json.loads(api.daily(self.factory.get('/', {'date': '2026-09-20', 'days': 5})).content)
            second = json.loads(api.daily(self.factory.get('/', {'date': '2026-09-20', 'days': 14})).content)
            self.assertEqual(len(first['daily']), 5)
            self.assertEqual(len(second['daily']), 14)
            self.assertEqual(query.call_count, 1)
            self.assertEqual(query.call_args.args[-1], 29)


class ColumnComparisonTests(unittest.TestCase):
    target = date(2026, 9, 23)

    def compare(self, current, history=None, *, target_complete=True, total=300):
        history = [100] * 7 if history is None else history
        daily = [{'date': str(self.target - timedelta(days=i+1)), 'total': 300, 'counts': {'item': count}}
                 for i, count in enumerate(history)]
        daily.append({'date': str(self.target), 'total': total, 'counts': {'item': current}})
        complete = {day['date']: True for day in daily}
        complete[str(self.target)] = target_complete
        return compare_columns({'columns': ['item'], 'daily': daily}, self.target, complete)[0]

    def test_exact_thresholds_and_increase(self):
        for count, status in [(0, 'abnormal'), (30, 'abnormal'), (31, 'review'), (60, 'review'), (61, 'normal'), (150, 'normal')]:
            with self.subTest(count=count):
                row = self.compare(count)
                self.assertEqual(row['status'], status)
                self.assertEqual(row['ratio'], count)
                self.assertEqual(row['delta'], count - 100)

    def test_current_date_and_outliers_do_not_distort_median(self):
        row = self.compare(30, [100, 100, 100, 100, 100, 100, 10000])
        self.assertEqual(row['baseline'], 100)
        self.assertEqual(row['history_days'], 7)
        self.assertEqual(row['status'], 'abnormal')
        self.assertEqual(row['count_range'], {'min': 100, 'max': 10000})

    def test_28_day_window_excludes_older_values(self):
        row = self.compare(30, [100] * 28 + [9000] * 20)
        self.assertEqual(row['baseline'], 100)
        self.assertEqual(row['history_days'], 28)
        self.assertEqual(row['count_range'], {'min': 100, 'max': 100})

    def test_unavailable_states_never_generate_alert(self):
        insufficient = self.compare(0, [100] * 6)
        self.assertEqual(insufficient['status'], 'insufficient')
        self.assertIsNone(insufficient['volatility'])
        all_zero = self.compare(0, [0] * 7)
        self.assertEqual(all_zero['status'], 'no_baseline')
        self.assertIsNone(all_zero['volatility'])
        pending = self.compare(15, target_complete=False)
        self.assertEqual(pending['status'], 'pending')
        self.assertIsNone(pending['volatility'])
        self.assertEqual(self.compare(0, total=0)['status'], 'uncollected')

    def test_volatility_uses_completed_daily_rates_for_lowes_ref_discount_type(self):
        samples = [(10, 100), (20, 100), (30, 100), (40, 100), (100, 200),
                   (120, 200), (140, 200), (160, 200), (180, 200), (200, 200)]
        daily = [{'date': str(self.target - timedelta(days=i)), 'total': total,
                  'counts': {'discount_type': populated}}
                 for i, (populated, total) in enumerate([(0, 200), *samples, (0, 200), (0, 0), (0, 200)])]
        daily[-1]['counts'] = {}
        complete = {day['date']: True for day in daily}
        complete[daily[-3]['date']] = False
        data = {'country': 'SEA', 'product': 'REF', 'retailer': 'Lowes',
                'columns': ['discount_type'], 'daily': daily}
        row = compare_columns(data, self.target, complete)[0]
        self.assertEqual(row['history_days'], 10)
        self.assertEqual(row['baseline'], 110)
        self.assertEqual(row['status'], 'abnormal')
        self.assertEqual(row['volatility'],
                         {'count_low': 19, 'count_high': 182, 'p10': 19, 'p90': 91, 'current_pct': 0})

    def test_pending_and_wholly_missing_history_are_excluded(self):
        daily = [{'date': str(self.target-timedelta(days=i)), 'total': 300, 'counts': {'item': 100}}
                 for i in range(9)]
        complete = {d['date']: True for d in daily}
        complete[daily[1]['date']] = False
        daily[1]['counts']['item'] = 300
        daily[2]['total'] = 0
        daily[2]['counts']['item'] = 0
        row = compare_columns({'columns': ['item'], 'daily': daily}, self.target, complete)[0]
        self.assertEqual(row['history_days'], 6)
        self.assertEqual(row['status'], 'insufficient')
        self.assertEqual(row['count_range'], {'min': 100, 'max': 100})

    def test_zero_field_history_is_retained_when_products_were_collected(self):
        row = self.compare(20, [0, 0, 0, 100, 100, 100, 100])
        self.assertEqual(row['history_days'], 7)
        self.assertEqual(row['baseline'], 100)
        self.assertEqual(row['count_range'], {'min': 0, 'max': 100})

    def test_seda_completion_respects_source_date_offset(self):
        now = datetime(2026, 9, 23, 20, tzinfo=KST)
        self.assertFalse(collection_complete('SEDA', 'TV', 'Magalu', self.target, now))
        self.assertTrue(collection_complete('SEDA', 'TV', 'Magalu', self.target-timedelta(days=1), now))

    def test_sea_uses_retailer_specific_schedule_and_missing_schedule_is_not_complete(self):
        now = datetime(2026, 9, 23, 13, tzinfo=KST)
        slots = [{'retailers': [{'name': 'Amazon'}], 'time_status': None},
                 {'retailers': [{'name': 'Walmart'}], 'time_status': 'COLLECTING'}]
        with patch('apps.common.dx_schedules.get_retail_time_slots', return_value=slots):
            self.assertTrue(collection_complete('SEA', 'TV', 'Amazon', self.target, now))
            self.assertFalse(collection_complete('SEA', 'TV', 'Walmart', self.target, now))
            self.assertFalse(collection_complete('SEA', 'TV', 'Bestbuy', self.target, now))
            self.assertTrue(collection_complete('SEA', 'REF', 'Bestbuy', self.target-timedelta(days=1), now))

    def test_homedepot_launch_and_collection_end(self):
        now = datetime(2026, 9, 23, 13, 59, tzinfo=KST)
        self.assertFalse(collection_complete('SEA', 'REF', 'HomeDepot', self.target, now))
        self.assertTrue(collection_complete('SEA', 'REF', 'HomeDepot', self.target, now+timedelta(minutes=1)))
        self.assertFalse(collection_complete('SEA', 'REF', 'HomeDepot', date(2026, 9, 19), now))
