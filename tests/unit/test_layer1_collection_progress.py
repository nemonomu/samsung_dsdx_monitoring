import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from django.test import override_settings
from django.core.cache import cache

from apps.dx.dx_layer1.common import collection_progress as progress
from apps.dx.dx_layer1.common import progress_background as background


DAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 12, tzinfo=progress.KST)


class CollectionProgressTests(TestCase):
    def test_dday_running_collection_is_abnormal_at_18_kst(self):
        now = datetime(2026, 12, 4, 18, 0, tzinfo=progress.KST)
        row = {'retailer': 'Costco', 'product': 'TV', 'count': 100, 'main_count': 100,
               'bsr_count': 100, 'batch_id': 'batch', 'status': 'collecting',
               'collection_phase': 'collecting'}
        with patch.object(progress, 'progress_records', return_value={}), \
             patch.object(progress, 'receipt_state', return_value='running'):
            progress.apply_dday_progress('SEA', [row], DAY, now)
        self.assertEqual(('overdue', 'complete'), (row['status'], row['collection_phase']))

    def test_deadlines_match_infrastructure_catalog(self):
        expected = {'SEM': {'coppel': (15, 30), 'liverpool': (15, 30)},
                    'SIEL': {'jiomart': (15, 30)}, 'SEG': {'amazon': (13, 0)},
                    'SEIB': {'mediamarkt': (6, 0), 'eci': (6, 0)},
                    'SEA': {'costco': (17, 0), 'homedepot': (17, 0), 'walmart': (17, 45)},
                    'SEUK': {'ao': (6, 0)}, 'TSE': {'homepro': (11, 30)}}
        for country, retailers in expected.items():
            for retailer, (hour, minute) in retailers.items():
                with self.subTest(country=country, retailer=retailer):
                    self.assertEqual((hour, minute), (progress.INSTANCE_STOP[country][retailer].hour,
                                                      progress.INSTANCE_STOP[country][retailer].minute))

    def test_bsr_alone_does_not_override_collection_progress(self):
        for bsr, now, applicable, status, phase in (
            (99, datetime(2026, 12, 4, 9, tzinfo=progress.KST), True, 'COLLECTING', 'collecting'),
            (100, datetime(2026, 12, 4, 9, tzinfo=progress.KST), True, 'COLLECTING', 'collecting'),
            (101, datetime(2026, 12, 4, 9, tzinfo=progress.KST), True, 'COLLECTING', 'collecting'),
            (100, datetime(2026, 12, 4, 9, tzinfo=progress.KST), False, 'COLLECTING', 'collecting'),
            (20, datetime(2026, 12, 4, 10, tzinfo=progress.KST), True, 'CRITICAL', 'complete'),
        ):
            with self.subTest(bsr=bsr, now=now, applicable=applicable):
                row = {'retailer': 'Amazon', 'status': 'COLLECTING', 'count': 150,
                       'bsr_count': bsr, 'bsr_applicable': applicable}
                source_day = progress.live_day('SEA', now)
                result = {'check': {'status': 'COLLECTING', 'source_date': str(source_day),
                                    'categories': [{'name': 'TV', 'retailers': [row]}]}}
                with patch.object(progress, 'receipt_state', return_value='running'):
                    progress.apply_progress(Mock(), 'SEA', result, DAY, now)
                self.assertEqual((status, phase), (row['status'], row['collection_phase']))
                self.assertEqual(now.hour >= 10, row['instance_deadline_passed'])

    def test_completed_receipt_is_not_an_incomplete_collection(self):
        now = NOW.replace(hour=10)
        row = {'retailer': 'Amazon', 'status': 'COLLECTING', 'count': 150, 'bsr_count': 20}
        result = {'check': {'status': 'COLLECTING', 'source_date': str(progress.live_day('SEA', now)),
                            'categories': [{'name': 'TV', 'retailers': [row]}]}}
        with patch.object(progress, 'receipt_state', return_value='committed'):
            progress.apply_progress(Mock(), 'SEA', result, DAY, now)
        self.assertEqual(('OK', 'complete'), (row['status'], row['collection_phase']))

    def test_instance_stop_marks_missing_at_each_deadline(self):
        for country, retailers in progress.INSTANCE_STOP.items():
            for retailer, stop in retailers.items():
                if progress.daily_window(country, retailer):
                    continue
                with self.subTest(country=country, retailer=retailer):
                    at_stop = datetime.combine(DAY, stop, progress.KST)
                    for now, count, bsr, expired in (
                        (at_stop - timedelta(seconds=1), 150, 99, False),
                        (at_stop, 0, 0, True),
                        (at_stop, 150, 99, True),
                        (at_stop, 150, 100, True),
                    ):
                        source_day = progress.live_day(country, now)
                        row = {'retailer': retailer, 'status': 'COLLECTING', 'count': count, 'bsr_count': bsr}
                        result = {'check': {'status': 'COLLECTING', 'source_date': str(source_day),
                                            'categories': [{'name': 'TV', 'retailers': [row]}]}}
                        with patch.object(progress, 'receipt_state', return_value='running'):
                            progress.apply_progress(Mock(), country, result, DAY, now)
                        deadline_passed = expired or (country == 'SEA' and retailer != 'amazon')
                        self.assertEqual('CRITICAL' if deadline_passed else 'COLLECTING', row['status'])
                        self.assertEqual(deadline_passed, row['instance_deadline_passed'])

    def test_daily_deadlines_use_inspection_date_and_current_raw_count(self):
        cases = (
            ('SEA', 'Bestbuy', 0, 0), ('SEA', 'Lowes', 0, 0), ('SEA', 'Walmart', 0, 0),
            ('SEA', 'Costco', 0, 0), ('SEA', 'HomeDepot', 0, 0),
            ('SEDA', 'Casas Bahia', 0, 0), ('SEDA', 'Magalu', 9, 0),
            ('SIEL', 'Flipkart', 6, 30), ('TSE', 'Homepro', 11, 30),
            ('SEM', 'Liverpool', 12, 0), ('SEM', 'HomeDepot', 12, 0), ('SEM', 'Coppel', 12, 0),
            ('SEM', "Sam’s Club", 12, 0), ('SEM', 'Walmart', 15, 30),
        )
        for country, retailer, hour, minute in cases:
            at = NOW.replace(hour=hour, minute=minute)
            source = progress.live_day(country, at)
            for now, raw, expected in (
                    (at - timedelta(seconds=1), 0, 'VERIFYING'), (at, 0, 'CRITICAL'),
                    (at + timedelta(days=1), 0, 'CRITICAL'), (at, 59, 'OK'), (at, None, 'ERROR')):
                with self.subTest(country=country, retailer=retailer, now=now, raw=raw):
                    row = dict(retailer=retailer, status='ERROR' if raw is None else 'OK', raw_count=raw,
                               main_count=0, batch_id='batch' if raw else None)
                    result = {'check': {'status': row['status'], 'source_date': str(source),
                                       'categories': [{'name': 'TV', 'retailers': [row]}]}}
                    with patch.object(progress, 'receipt_state', return_value=None):
                        progress.apply_progress(Mock(), country, result, DAY, now)
                    if hour == 0 and now < at:
                        self.assertEqual('PENDING', row['status'])
                    else:
                        self.assertEqual(expected, row['status'])
                        self.assertEqual(expected, result['check']['status'])
                    if expected == 'CRITICAL':
                        self.assertEqual(str(source), result['failed_items'][0]['timestamp'])

    def test_sea_previous_day_completed_receipt_and_amazon_today(self):
        now = datetime(2026, 12, 4, 9, tzinfo=progress.KST)
        for retailer, receipt, expected in (('Costco', 'committed', 'OK'),
                                             ('Costco', 'running', 'CRITICAL'),
                                             ('Amazon', 'running', 'COLLECTING')):
            with self.subTest(retailer=retailer, receipt=receipt):
                row = {'retailer': retailer, 'status': 'COLLECTING', 'count': 150}
                result = {'check': {'status': 'COLLECTING', 'source_date': str(DAY - timedelta(days=1)),
                                    'categories': [{'name': 'TV', 'retailers': [row]}]}}
                with patch.object(progress, 'receipt_state', return_value=receipt):
                    progress.apply_progress(Mock(), 'SEA', result, DAY, now)
                self.assertEqual(expected, row['status'])

    def test_pending_to_running_to_completed_or_confirmed_missing(self):
        evidence = {'past': {}, 'count': 0}
        self.assertEqual(('PENDING', False), progress.live_decision(
            DAY, NOW, 0, evidence, None, awaiting_start=True))
        self.assertEqual(('COLLECTING', False), progress.live_decision(
            DAY, NOW, 0, evidence, 'running', awaiting_start=True))
        self.assertEqual((None, True), progress.live_decision(
            DAY, NOW, 280, None, 'committed'))
        self.assertEqual(('CRITICAL', True), progress.live_decision(
            DAY, NOW, 0, evidence, 'committed'))

    def test_background_refresh_cannot_hold_count_response_and_only_runs_once(self):
        started, release, saved = Event(), Event(), Event()
        key = 'blocking-fixture'
        cache_key = f'layer1-progress:{key}'
        values = {}

        def slow_io():
            started.set()
            release.wait(3)
            return {'count': 0}

        def mark_saved(target, value, ttl):
            values[target] = value
            if target == cache_key:
                saved.set()

        work = Mock(side_effect=slow_io)
        test_cache = Mock()
        test_cache.get.side_effect = values.get
        test_cache.set.side_effect = mark_saved
        with (ThreadPoolExecutor(max_workers=1) as request,
              patch.object(background, 'cache', test_cache)):
            try:
                response = request.submit(background.cached_progress, key, work)
                self.assertIsNone(response.result(timeout=1))
                self.assertTrue(started.wait(1))
                self.assertIsNone(background.cached_progress(key, work))
                self.assertEqual(1, work.call_count)
                release.set()
                self.assertTrue(saved.wait(1))
                self.assertEqual({'count': 0}, background.cached_progress(key, work))
            finally:
                release.set()

    def test_earliest_daily_last_plus_grace_floor_and_rollover(self):
        samples = {
            date(2026, 12, 2): datetime.fromisoformat('2026-12-02T10:47:13+09:00'),
            date(2026, 12, 3): datetime.fromisoformat('2026-12-03T12:38:00+09:00'),
        }
        self.assertEqual('2026-12-04T11:10:00+09:00', progress.collection_deadline(DAY, samples).isoformat())
        overnight = {date(2026, 12, 3): datetime.fromisoformat('2026-12-03T23:55:00+09:00')}
        self.assertEqual('2026-12-05T00:20:00+09:00', progress.collection_deadline(DAY, overnight).isoformat())
        self.assertIsNone(progress.collection_deadline(DAY, {}))

    def test_sea_source_date_does_not_change_with_display_timezone(self):
        samples = {date(2026, 12, 3): progress.source_stamp('2026-12-03 21:37:00-05:00', 'SEA')}
        self.assertEqual('2026-12-05T12:00:00+09:00', progress.collection_deadline(DAY, samples).isoformat())

    def test_running_overrides_counts_and_missing_receipt_defers_to_existing_status(self):
        def decision(state):
            return progress.live_decision(DAY, NOW, 127, None, state)

        self.assertEqual(('COLLECTING', False), decision('running'))
        self.assertEqual((None, False), decision(None))
        self.assertEqual((None, True), decision('committed'))

    def test_zero_needs_both_completion_and_zero_raw_rows(self):
        actual = {'count': 0, 'past': {}}
        self.assertEqual(('VERIFYING', False),
                         progress.live_decision(DAY, NOW, 0, actual, None))
        self.assertEqual(('CRITICAL', True),
                         progress.live_decision(DAY, NOW, 0, actual, 'committed'))
        for mismatched in (None, {'count': 3, 'past': {}}):
            self.assertEqual(('VERIFYING', False),
                             progress.live_decision(DAY, NOW, 0, mismatched, 'committed'))

    def test_positive_rows_keep_local_status_and_phase_without_receipt(self):
        now = NOW.replace(hour=5)
        for country, retailer, before in (
            ('SEM', "Sam's Club", 'OK'), ('SIEL', 'Jiomart', 'COLLECTING'),
            ('SEIB', 'MediaMarkt', 'CRITICAL'), ('SEA', 'Amazon', 'REVIEW'),
        ):
            with self.subTest(country=country, status=before):
                source_day = str(progress.live_day(country, now))
                phase = 'collecting' if before == 'COLLECTING' else 'complete'
                row = dict(retailer=retailer, status=before, collection_phase=phase, count=100)
                result = {'check': {'status': before, 'source_date': source_day,
                                    'categories': [{'name': 'TV', 'retailers': [row]}]}}
                with patch.object(progress, 'receipt_state', return_value=None):
                    progress.apply_progress(Mock(), country, result, DAY, now)
                self.assertEqual((before, phase), (row['status'], row['collection_phase']))
                self.assertNotIn('collection_progress', row)

    def test_column_fallback_respects_existing_completion_and_running_signal(self):
        lookup = ('SEM', 'TV', "Sam's Club", DAY, 100, NOW)
        with patch.object(progress, 'progress_records', return_value={}):
            self.assertTrue(progress.live_column_complete(*lookup, previous_complete=True))
            self.assertFalse(progress.live_column_complete(*lookup, previous_complete=False))
        with (patch.object(progress, 'progress_records', return_value={"Sam's Club": {'state': 'running'}}),
              patch.object(progress, 'receipt_state', return_value='running')):
            self.assertFalse(progress.live_column_complete(*lookup, previous_complete=True))

    def test_first_day_uses_only_peers_in_same_category_and_own_receipt_can_finish(self):
        now = NOW.replace(hour=8)
        row = {'retailer': 'Jiomart', 'count': 0, 'status': 'CRITICAL', 'active_from': str(DAY)}
        peer = {'retailer': 'Amazon', 'count': 30, 'status': 'COLLECTING'}
        ref = {'retailer': 'Jiomart', 'count': 0, 'status': 'CRITICAL', 'active_from': str(DAY)}
        result = {'check': {'status': 'CRITICAL', 'source_date': str(DAY), 'categories': [
            {'name': 'TV', 'retailers': [row, peer]},
            {'name': 'REF', 'retailers': [ref]},
        ]}, 'failed_items': [{'source': 'SIEL TV (Jiomart)', 'actual': 0}]}

        def evidence(*_args):
            return {'jiomart': {'count': 0, 'past': {}, 'launch': DAY}}

        def receipt(_country, _product, retailer, *_args, **_kwargs):
            return 'running' if retailer == 'Amazon' else None

        with (patch.object(progress, 'read_evidence', side_effect=evidence),
              patch.object(progress, 'receipt_state', side_effect=receipt)):
            progress.apply_progress(Mock(), 'SIEL', result, DAY, now)
        self.assertEqual(('PENDING', 'COLLECTING', 'VERIFYING'), (row['status'], peer['status'], ref['status']))
        self.assertEqual([], result['failed_items'])

        with (patch.object(progress, 'read_evidence', side_effect=evidence),
              patch.object(progress, 'receipt_state',
                           side_effect=lambda _, __, r, *_args, **_kwargs: 'committed' if r == 'Amazon' else None)):
            progress.apply_progress(Mock(), 'SIEL', result, DAY, now)
        self.assertEqual('VERIFYING', row['status'])
        self.assertEqual([], result['failed_items'])

        with (patch.object(progress, 'read_evidence', side_effect=evidence),
              patch.object(progress, 'receipt_state',
                           side_effect=lambda _, __, r, *_args, **_kwargs: 'running' if r == 'Amazon' else 'committed')):
            progress.apply_progress(Mock(), 'SIEL', result, DAY, now)
        self.assertEqual('CRITICAL', row['status'])
        self.assertEqual('complete', row['collection_phase'])

    def test_fresh_concurrent_attempt_blocks_previous_completion(self):
        with TemporaryDirectory() as root, override_settings(DX_DDAY_RECEIPTS_DIR=root):
            folder = Path(root) / str(DAY) / 'SEA-TV-amazon.attempts'
            folder.mkdir(parents=True)
            scope = dict(country='SEA', product='TV', retailer='Amazon', source_date=str(DAY), batch_id='a1')
            committed = dict(scope, started_at='2026-12-04T09:00:00+09:00',
                             state='committed', outcome='loaded', completed_at='2026-12-04T11:00:00+09:00',
                             count=127, main_count=127, bsr_count=90)
            running = dict(scope, started_at='2026-12-04T11:30:00+09:00', state='running',
                           expires_at='2026-12-04T12:01:00+09:00')
            (folder / 'first.json').write_text(json.dumps(committed), encoding='utf8')
            (folder / 'retry.json').write_text(json.dumps(running), encoding='utf8')
            args = ('SEA', 'TV', 'Amazon', DAY, NOW, (127, None, 'a1', 127, 90))
            self.assertEqual('running', progress.receipt_state(*args))
            self.assertIsNone(progress.receipt_state(*args[:4], NOW.replace(minute=10), args[-1]))
            (folder / 'retry.json').unlink()
            self.assertEqual('committed', progress.receipt_state(*args))
            self.assertIsNone(progress.receipt_state(*args[:-1], (126, None, 'a1', 126, 90)))

    def test_increase_requires_the_same_batch_and_expires(self):
        with patch.object(progress, 'cache', cache):
            key = 'growth-fixture'

            def observe(count, minutes, batch=key):
                return progress.observed_progress('SEA', 'TV', 'Amazon', DAY, NOW + timedelta(minutes=minutes),
                                                  (count, None, batch, count, 0), None)

            self.assertIsNone(observe(15, 0))
            self.assertIsNone(observe(30, 1, batch='different-batch'))
            self.assertEqual('running', observe(30, 1))
            self.assertEqual('running', observe(30, 2))
            self.assertIsNone(observe(30, 6))

    def test_dday_evaluates_rank_mismatch_only_after_readiness(self):
        row = dict(product='TV', retailer='Walmart', batch_id='w1', count=60,
                   main_count=25, bsr_count=40, collection_phase='collecting', status='collecting')
        with patch.object(progress, 'receipt_state', return_value='running'):
            progress.apply_dday_progress('SEA', [row], DAY, NOW)
        self.assertEqual(('collecting', 60), (row['status'], row['count']))
        with patch.object(progress, 'receipt_state', return_value='committed'):
            progress.apply_dday_progress('SEA', [row], DAY, NOW)
        self.assertEqual(('rank_mismatch', 60), (row['status'], row['count']))
