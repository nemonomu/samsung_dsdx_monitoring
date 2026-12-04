"""Country overview reads existing comparisons without recording incidents."""
import json
import unittest
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from django.test import RequestFactory, override_settings

from apps.dx.dx_layer1.column_statistics import api, overview, reviews
from apps.dx.dx_layer1.column_statistics.comparison import KST
from apps.dx.dx_layer1.column_statistics.dates import day_range_sql


DAY = date(2026, 11, 24)
NOW = datetime(2026, 11, 25, 15, tzinfo=KST)
SCOPE = ('SIEL', 'TV', 'Amazon')


def raw_window(scope=SCOPE, end=DAY, days=29, last_value=20):
    country, product, retailer = scope
    dates = [str(end - timedelta(days=days - 1 - offset)) for offset in range(days)]
    daily = [{'date': day, 'total': 100, 'counts': {'sku': 100}} for day in dates]
    daily[-1]['counts']['sku'] = last_value
    return {'country': country, 'product': product, 'retailer': retailer, 'columns': ['sku'],
            'dates': dates, 'daily': daily, 'updated_at': NOW.isoformat()}


class ColumnOverviewTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MONITORING_CACHE_DIR=directory))
        self.cursor = Mock()
        self.connections = self.enterContext(patch.object(
            overview, 'dx_connection', side_effect=lambda: nullcontext((None, self.cursor)),
        ))

    def test_country_filter_resolves_all_scopes_and_preserves_source_date(self):
        siel = overview.selected_scopes('SIEL', 'all', 'all', DAY)
        self.assertEqual(len(siel), 9)
        self.assertEqual({source_day for _, source_day in siel}, {DAY})
        jiomart = overview.selected_scopes('SIEL', 'all', 'Jiomart', DAY)
        self.assertEqual([scope[1] for scope, _ in jiomart], ['TV', 'REF', 'LDY'])
        usa = overview.selected_scopes('SEA', 'TV', 'all', DAY)
        self.assertEqual({source_day for _, source_day in usa}, {DAY - timedelta(days=1)})
        with self.assertRaises(ValueError):
            overview.selected_scopes('SIEL', 'all', 'Currys', DAY)

    def test_preparation_reuses_the_existing_history_and_reads_only_one_extra_day(self):
        history = raw_window(days=31)
        next_day = DAY + timedelta(days=1)
        file_cache = Mock()
        with patch.object(overview, '_prepared_cache', return_value=file_cache), \
                patch.object(overview, 'daily_counts', return_value=raw_window(end=next_day, days=1)) as counts, \
                patch.object(overview, 'raw_counts', return_value={str(next_day): 142}):
            overview.prepare_recent(history, {str(DAY): 117}, [DAY], DAY, NOW, 'test')
        counts.assert_called_once_with(*SCOPE, next_day, 1)
        snapshots = [call.args[1] for call in file_cache.set.call_args_list]
        self.assertEqual([snap['daily'][-1]['raw_total'] for snap in snapshots], [117, 142])
        self.assertEqual(snapshots[1]['dates'], [*history['dates'][-28:], str(next_day)])
        self.assertNotIn('raw_total', history['daily'][-1])

    def test_open_collection_is_not_prepared_as_a_finished_snapshot(self):
        early = NOW.replace(hour=1)
        file_cache = Mock()
        with patch.object(overview, '_prepared_cache', return_value=file_cache), \
                patch.object(overview, 'daily_counts') as counts:
            overview.prepare_recent(raw_window(), {str(DAY): 101}, [DAY], DAY, early, 'test')
        counts.assert_not_called()
        file_cache.set.assert_called_once()

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'})
    def test_live_read_reuses_prepared_history_and_does_not_finalize_partial_counts(self):
        target = DAY + timedelta(days=1)
        before = NOW.replace(hour=1)
        history = overview._window(raw_window(), DAY, {str(DAY): 117}, before - timedelta(minutes=1))
        for index, row in enumerate(history['daily']):
            row.update(total=100 + index, counts={'sku': 80 + index})
        with patch.object(overview, 'monitoring_cached_value', side_effect=lambda _ns, _key, read, *, scope: read()), \
                patch.object(overview, 'prepared_generation', return_value='g1'), \
                patch.object(overview, '_prepared_counts', return_value={(SCOPE, DAY): history}), \
                patch.object(overview.timezone, 'now', return_value=before), \
                patch.object(overview, 'daily_counts', return_value=raw_window(end=target, days=1)) as counts, \
                patch.object(overview, 'raw_counts', return_value={str(target): 100}):
            result = overview.live_counts(SCOPE, target)
        counts.assert_called_once_with(*SCOPE, target, 1, cursor=self.cursor)
        self.assertEqual([*history['dates'][-28:], str(target)], result['dates'])
        history_rows = [{key: val for key, val in row.items() if key != 'raw_total'} for row in history['daily'][-28:]]
        self.assertEqual(history_rows, result['daily'][:-1])
        self.assertEqual(history['daily'][-1]['raw_total'], 117)
        self.assertEqual({'date': str(target), 'total': 100, 'counts': {'sku': 20}, 'raw_total': 100},
                         result['daily'][-1])
        self.assertEqual('pending', overview._compare(result, target, NOW)['comparisons'][0]['status'])
        refreshed = {**result, 'updated_at': NOW.isoformat()}
        self.assertEqual('abnormal', overview._compare(refreshed, target, NOW)['comparisons'][0]['status'])

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'})
    def test_prepared_history_created_after_full_read_is_used_on_next_request(self):
        target = DAY + timedelta(days=1)
        available = {}
        responses = {}

        def cached(namespace, identity, load, *, scope):
            key = (namespace, tuple(identity))
            if key not in responses:
                responses[key] = load()
            return responses[key]

        with patch.object(overview, 'monitoring_cached_value', side_effect=cached), \
                patch.object(overview, 'prepared_generation', return_value='g1'), \
                patch.object(overview.timezone, 'now', return_value=NOW), \
                patch.object(overview, '_prepared_counts', side_effect=lambda *args, **kwargs: available), \
                patch.object(overview, 'daily_counts',
                             side_effect=lambda *args, **kwargs: raw_window(end=target, days=args[-1])) as reads, \
                patch.object(overview, 'raw_counts', return_value={str(target): 100}):
            full = overview.live_counts(SCOPE, target)
            previous = raw_window(last_value=100)
            available[(SCOPE, DAY)] = overview._window(previous, DAY, {str(DAY): 100}, NOW)
            incremental = overview.live_counts(SCOPE, target)
            self.assertEqual(overview.live_counts(SCOPE, target), incremental)

        self.assertEqual([call.args[-1] for call in reads.call_args_list], [29, 1])
        self.assertEqual((full['read_days'], incremental['read_days']), (29, 1))
        self.assertEqual(full['daily'], incremental['daily'])

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'})
    def test_full_fallback_seeds_the_next_day_only_read_without_a_background_run(self):
        target = DAY + timedelta(days=1)
        saved = {}
        prior = Mock()
        prior.get.side_effect = saved.get
        prior.set.side_effect = saved.__setitem__
        with patch.object(overview, '_prepared_cache', return_value=prior), \
                patch.object(overview, '_prepared_counts', return_value={}), \
                patch.object(overview, 'monitoring_cached_value', side_effect=lambda _ns, _identity, read, *, scope: read()), \
                patch.object(overview, 'prepared_generation', return_value='generation'), \
                patch.object(overview.timezone, 'now', return_value=NOW), \
                patch.object(overview, 'daily_counts',
                             side_effect=lambda *args, **kwargs: raw_window(end=target, days=args[-1])) as counts, \
                patch.object(overview, 'raw_counts', return_value={str(target): 100}):
            full = overview.live_counts(SCOPE, target)
            incremental = overview.live_counts(SCOPE, target)
            forced = overview.live_counts(SCOPE, target, refresh=True)
        self.assertEqual([call.args[-1] for call in counts.call_args_list], [29, 1, 29])
        self.assertEqual((full['read_days'], incremental['read_days'], forced['read_days']), (29, 1, 29))
        self.assertEqual(full['daily'], incremental['daily'])

    def test_history_reuse_requires_enabled_scope_and_stable_generation(self):
        target = DAY + timedelta(days=1)
        for enabled, generation, expected in [
            (False, ['g1'], [29]),
            (True, ['g1', 'g2'], [1, 29]),
        ]:
            with self.subTest(enabled=enabled), \
                    override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'} if enabled else set()), \
                    patch.object(overview, 'monitoring_cached_value', side_effect=lambda _ns, _key, read, *, scope: read()), \
                    patch.object(overview, '_prepared_counts', return_value={(SCOPE, DAY): raw_window()}) as prepared, \
                    patch.object(overview, 'prepared_generation', side_effect=generation), \
                    patch.object(overview.timezone, 'now', return_value=NOW), \
                    patch.object(overview, 'daily_counts',
                                 side_effect=lambda *args, **kwargs: raw_window(end=target, days=args[-1])) as counts, \
                    patch.object(overview, 'raw_counts', return_value={str(target): 100}):
                result = overview.live_counts(SCOPE, target)
            self.assertEqual([call.args[-1] for call in counts.call_args_list], expected)
            self.assertEqual(len(result['dates']), 29)
            self.assertEqual(prepared.call_count, int(enabled))

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'})
    def test_prior_counts_expire_from_original_read_even_if_written_to_cache_late(self):
        target = DAY + timedelta(days=1)
        generation = overview.prepared_generation()
        old = NOW - timedelta(minutes=21)
        recent_key = overview._key(SCOPE, DAY, generation)
        prior_key = overview._prior_key(SCOPE, target, generation)
        recent = overview._window(raw_window(), DAY, {str(DAY): 100}, old)
        prior = {**recent, 'dates': recent['dates'][1:], 'daily': recent['daily'][1:]}
        overview._prepared_cache().set(recent_key, recent)
        overview._prepared_cache().set(prior_key, prior)

        with patch.object(overview.timezone, 'now', return_value=NOW):
            self.assertEqual(overview._prior_window(SCOPE, target), (generation, None))

    def test_overview_shows_confirmed_state_and_identifies_failed_scopes(self):
        prepared = overview._window(raw_window(), DAY, {str(DAY): 100}, NOW)
        comparison = overview._compare(prepared, DAY, NOW)
        fingerprint = reviews.fingerprint(reviews.context_for(comparison, comparison['comparisons'][0]))
        failed = (('SIEL', 'REF', 'Flipkart'), DAY)
        with patch.object(overview, '_prepared_counts', return_value={(SCOPE, DAY): prepared}), \
                patch.object(overview, 'live_counts', side_effect=RuntimeError('DB unavailable')) as live, \
                patch.object(overview, '_active_reviews', return_value={fingerprint}) as review_query, \
                self.assertLogs(overview.logger, level='WARNING'):
            result = overview.country_overview('SIEL', [(SCOPE, DAY), failed], include_reviews=True, now=NOW)
        live.assert_called_once_with(*failed)
        review_query.assert_called_once()
        row, error = result['rows']
        self.assertEqual(row['column_count'], 1)
        self.assertEqual(row['total'], 100)
        self.assertEqual(row['comparisons'], [{'column': 'sku', 'status': 'abnormal', 'review': {'active': True}}])
        self.assertEqual(error, {'product': 'REF', 'retailer': 'Flipkart', 'comparison_date': str(DAY), 'error': True})

    def test_dashboard_records_observations_and_still_uses_review_fingerprints(self):
        prepared = overview._window(raw_window(), DAY, {str(DAY): 130}, NOW)
        prepared['read_days'] = 29
        compared = overview._compare(prepared, DAY, NOW)
        fingerprint = reviews.fingerprint(reviews.context_for(compared, compared['comparisons'][0]))
        with patch.object(overview, '_prepared_counts') as snapshot, \
                patch.object(overview, 'live_counts', return_value=prepared) as live, \
                patch.object(overview, '_active_reviews', return_value={fingerprint}), \
                patch('apps.dx.dx_layer1.column_statistics.observations.remember_comparison') as observe:
            result = overview.country_overview('SIEL', [(SCOPE, DAY)], include_reviews=True,
                                               now=NOW, record_issues=True, refresh=True)
        snapshot.assert_not_called()
        live.assert_called_once_with(SCOPE, DAY, refresh=True)
        self.assertEqual(observe.call_args.args[1], DAY)
        self.assertEqual(result['rows'][0]['read_days'], 29)
        self.assertEqual(result['rows'][0]['comparisons'], [
            {'column': 'sku', 'status': 'abnormal', 'review': {'active': True}},
        ])

    def test_dashboard_manual_live_read_skips_all_caches(self):
        with patch.object(overview, '_prior_window') as history, \
                patch.object(overview, 'monitoring_cached_value') as cache, \
                patch.object(overview, 'daily_counts', return_value=raw_window()) as counts, \
                patch.object(overview, 'raw_counts', return_value={str(DAY): 100}) as totals:
            result = overview.live_counts(SCOPE, DAY, refresh=True)
        history.assert_not_called()
        cache.assert_not_called()
        self.connections.assert_called_once_with()
        counts.assert_called_once_with(*SCOPE, DAY, 29, cursor=self.cursor)
        totals.assert_called_once_with(*SCOPE, DAY, DAY, cursor=self.cursor)
        self.assertEqual(result['read_days'], 29)

    def test_dashboard_records_ready_results_while_a_source_is_still_loading(self):
        slow, fast = SCOPE, ('SIEL', 'TV', 'Flipkart')
        observed = Event()

        def read(scope, day, **options):
            if scope == slow and not observed.wait(timeout=2):
                raise RuntimeError('The earlier source blocked ready observations')
            return overview._window(raw_window(scope), day, {str(day): 100}, NOW)

        def record(data, day, now):
            if data['retailer'] == fast[2]:
                observed.set()
            return overview.attach_comparisons(data, day, now)

        with patch.object(overview, 'live_counts', side_effect=read), \
                patch.object(overview, '_observe', side_effect=record) as observations:
            result = overview.country_overview('SIEL', [(slow, DAY), (fast, DAY)],
                                               include_reviews=False, now=NOW,
                                               record_issues=True, refresh=True)

        self.assertEqual([call.args[0]['retailer'] for call in observations.call_args_list],
                         [fast[2], slow[2]])
        self.assertEqual([row['retailer'] for row in result['rows']], [slow[2], fast[2]])
        self.assertTrue(all(not row.get('error') for row in result['rows']))

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES={'SIEL:TV:Amazon'},
                       DX_COLUMN_PREPARED_SCOPES={'SIEL:TV:Amazon'})
    def test_dashboard_uses_recent_finished_snapshot_and_preserves_issue_recording(self):
        selection = (SCOPE, DAY)
        key = overview._key(SCOPE, DAY, overview.prepared_generation())
        prepared = overview._window(raw_window(), DAY, {str(DAY): 130}, NOW)
        for data, collected, at, read_days in (
            (prepared, True, NOW, 0),
            (prepared, False, NOW, 29),
            (prepared, True, NOW + timedelta(minutes=6), 29),
            ({**prepared, 'updated_at': 'invalid'}, True, NOW, 29),
            ({**prepared, 'dates': []}, True, NOW, 29),
        ):
            with self.subTest(read_days=read_days, at=at, collected=collected, dates=data['dates']), \
                    patch.object(overview, 'collection_complete', return_value=collected), \
                    patch.object(overview, 'live_counts', return_value={**prepared, 'read_days': 29}) as live, \
                    patch('apps.dx.dx_layer1.column_statistics.observations.remember_comparison') as observe:
                overview._prepared_cache().set(key, data)
                result = overview.country_overview('SIEL', [selection], include_reviews=False,
                                                   now=at, record_issues=True)
                self.assertEqual(result['rows'][0]['read_days'], read_days)
                self.assertEqual(live.call_count, int(read_days != 0))
                self.assertEqual(observe.call_args.args[1], DAY)
                self.assertEqual(observe.call_args.args[0]['daily'][-1]['raw_total'], 130)

    @override_settings(DX_COLUMN_HISTORY_REUSE_SCOPES=set(),
                       DX_COLUMN_PREPARED_SCOPES={'SIEL:TV:Amazon'})
    def test_dashboard_does_not_use_prepared_counts_without_history_scope(self):
        prepared = overview._window(raw_window(), DAY, {str(DAY): 130}, NOW)
        with patch.object(overview, '_prepared_counts') as snapshots, \
                patch.object(overview, 'live_counts', return_value=prepared) as live, \
                patch('apps.dx.dx_layer1.column_statistics.observations.remember_comparison'):
            overview.country_overview('SIEL', [(SCOPE, DAY)], include_reviews=False,
                                      now=NOW, record_issues=True)
        snapshots.assert_not_called()
        live.assert_called_once_with(SCOPE, DAY)

    def test_prepared_read_ignores_invalidated_generation(self):
        prepared = overview._window(raw_window(), DAY, {str(DAY): 130}, NOW)
        overview._prepared_cache().set(overview._key(SCOPE, DAY, 'old'), prepared)
        with patch.object(overview, 'prepared_generation', side_effect=['old', 'new']):
            self.assertEqual(overview._prepared_counts([(SCOPE, DAY)]), {})

    def test_country_request_uses_the_new_summary_without_requesting_details(self):
        factory = RequestFactory()
        with patch.object(overview, 'country_overview', return_value={'rows': []}) as summary:
            response = api.overview(factory.get('/dx/layer1/api/column-statistics/overview/',
                                                {'country': 'SIEL', 'date': str(DAY)}))
            invalid = api.overview(factory.get('/dx/layer1/api/column-statistics/overview/',
                                               {'country': 'SIEL', 'product': 'INVALID', 'date': str(DAY)}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(json.loads(response.content)['product'], 'all')
        self.assertEqual(len(summary.call_args.args[1]), 9)

    def test_force_reload_reads_all_days_even_when_prepared_history_is_requested(self):
        factory = RequestFactory()
        request = factory.get('/dx/layer1/api/column-statistics/',
                              dict(country='SIEL', product='TV', retailer='Amazon', date=str(DAY),
                                   days='5', refresh='1', prepared='1', reuse_history='1'))
        with patch.object(api.cache, 'get') as cached, \
                patch.object(overview, 'detail_counts') as prepared, \
                patch.object(overview, 'live_counts') as incremental, \
                patch.object(api, 'daily_counts', return_value=raw_window()) as original, \
                patch.object(api, 'raw_counts', return_value={str(DAY): 117}), \
                patch('apps.dx.dx_layer1.column_statistics.observations.remember_comparison'):
            result = api.daily(request)
        self.assertEqual(result.status_code, 200)
        original.assert_called_once_with(*SCOPE, DAY, 29)
        for call in (cached, prepared, incremental):
            call.assert_not_called()

    def test_native_siel_query_uses_kst_bounds_and_text_sources_keep_original_day(self):
        siel = {'country': 'SIEL', 'key': 'siel_tv', 'date_column': 'crawl_datetime'}
        seuk = {'country': 'SEUK', 'key': 'seuk_tv', 'date_column': 'crawl_datetime'}
        self.assertEqual(day_range_sql(siel).count("AT TIME ZONE 'Asia/Seoul'"), 2)
        self.assertIn("source.crawl_datetime < ((%s::date + 1)", day_range_sql(siel))
        self.assertIn('LEFT(BTRIM(CAST(source.crawl_datetime AS TEXT)), 10)', day_range_sql(seuk))
