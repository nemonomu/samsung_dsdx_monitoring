"""Run directly: python tests/test_collection_statistics_backend.py

Uses an isolated in-memory database and explicit test settings, never production configuration.
"""
import json
import sys
from contextlib import contextmanager
from datetime import date, timedelta, timezone as tz
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from django.conf import settings
if not settings.configured:
    offline_config = ModuleType('config.config')
    offline_config.DB_CONFIG = offline_config.DB_CONFIG_V2 = {
        'host': '127.0.0.1', 'port': 1, 'user': 'fixture', 'password': '', 'database': 'fixture',
    }
    sys.modules.setdefault('config.config', offline_config)
    settings.configure(
        INSTALLED_APPS=['apps.dx.dx_layer1'],
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
        USE_TZ=True, TIME_ZONE='Asia/Seoul', DEBUG=False, DEFAULT_CHARSET='utf-8',
        SECRET_KEY='isolated-test-only',
    )
import django
django.setup()
from django.core.management import call_command
from django.test import TestCase, SimpleTestCase, RequestFactory
from django.test.runner import DiscoverRunner
from django.utils import timezone
from apps.dx.dx_layer1.collection_statistics import calculations as calc, collector, api
from apps.dx.dx_layer1.collection_statistics import automatic
from apps.dx.dx_layer1.common.retail_verification import apply_verification_status
from apps.dx.dx_layer1.models import CollectionDailySnapshot as Daily, CollectionWeeklySnapshot as Weekly


def sample(total=300, *, retailer='Lowes', product='REF', **extra):
    return {'product': product, 'retailer': retailer, 'slot': 'daily',
            'main': total, 'bsr': 100, 'total': total, 'batch_id': 'b1',
            'complete': True, 'base_status': 'OK', 'baseline_eligible': True, **extra}


def check_for(total=300, **extra):
    return {'phase': 'complete', 'categories': [{'name': 'REF', 'retailers': [
        {'retailer': 'Lowes', 'main_count': total, 'bsr_count': 100,
         'count': total, 'batch_id': 'b1', 'status': 'OK', **extra}]}]}


class CalculationTests(SimpleTestCase):
    def test_initial_bsr_selects_first_five_and_preserves_thresholds(self):
        for country, retailer in [('SEM', 'Liverpool'), ('SEIB', 'ECI')]:
            for values, baseline, rule in [([100] * 5, 100, 'fixed_100'),
                                           ([24, 25, 26, 25, 27], 25, 'median_first_5d')]:
                history = [sample(product='LDY_DRYER', retailer=retailer, bsr=value,
                                  source_date=f'2026-11-{i+1:02}') for i, value in enumerate(values)]
                target = sample(product='LDY_DRYER', retailer=retailer, bsr=baseline)
                fifth = calc.compare_rows([target], history[:4], country)[0]
                self.assertEqual(('observing', 5), (fifth['observation_state'], fifth['observation_days']))
                self.assertNotIn('bsr', fifth['baselines'])
                for current, low in ([(100, False), (99, True), (101, False)] if baseline == 100
                                     else [(25, False), (18, False), (17, True)]):
                    sixth = calc.compare_rows([{**target, 'bsr': current}], history, country)[0]
                    for result in (sixth, calc.current_volume_decision(sixth, country)):
                        self.assertEqual((baseline, rule), (result['baselines']['bsr']['value'], result['bsr_rule']))
                        self.assertEqual(low, any(a['metric'] == 'bsr' for a in result['alerts']))
                        self.assertEqual(rule, calc.comparison_rules(result, country)['bsr']['rule'])
                    self.assertEqual(values, [s['value'] for s in sixth['bsr_initial_samples']])
                # Later low days must not lower the initial reference.
                later = history + [dict(target, bsr=1, source_date=f'2026-11-{i:02}') for i in range(6, 20)]
                self.assertEqual(baseline, calc.compare_rows([target], later, country)[0]['baselines']['bsr']['value'])

    def test_initial_bsr_mixed_values_remain_pending_and_invalid_days_do_not_count(self):
        target = sample(product='LDY_DRYER', retailer='Liverpool', bsr=25)
        history = [dict(target, bsr=v, source_date=f'2026-11-{i+1:02}')
                   for i, v in enumerate([100, 100, 99, 100, 100])]
        result = calc.compare_rows([target], history, 'SEM')[0]
        self.assertEqual('policy_pending', result['bsr_comparison_state'])
        self.assertNotIn('bsr', calc.comparison_rules(result, 'SEM'))
        later = history + [dict(target, source_date=f'2026-11-{i:02}') for i in range(6, 20)]
        self.assertEqual('policy_pending', calc.compare_rows([target], later, 'SEM')[0]['bsr_comparison_state'])
        samples = {}
        for extra in ({'complete': False}, {'base_status': 'ERROR'}, {'refresh_error': True},
                      {'preview_mode': True}, {'main': 0, 'bsr': 0, 'total': 0}):
            calc.remember_initial_bsr(samples, [{**target, **extra}], '2026-11-01', 'SEM')
        calc.remember_initial_bsr(samples, [target], '2026-10-31', 'SEM')
        self.assertEqual({}, samples)
        calc.remember_initial_bsr(samples, [target, target], '2026-11-01', 'SEM')
        self.assertEqual({'2026-11-01': 25}, samples[calc.row_key(target)])

    def test_initial_bsr_exact_thirty_percent_boundary(self):
        target = sample(product='LDY_DRYER', retailer='ECI', bsr=80)
        history = [dict(target, source_date=f'2026-11-{i:02}') for i in range(1, 6)]
        for count, low in [(57, False), (56, True)]:
            row = calc.compare_rows([{**target, 'bsr': count}], history, 'SEIB')[0]
            self.assertEqual(low, any(a['metric'] == 'bsr' for a in row['alerts']))

    def test_main_below_bsr_without_history_and_after_recovery(self):
        for country in calc.COUNTRIES:
            for product in ('TV', 'REF', 'LDY', 'LDY_DRYER'):
                for main in (0, 99, 100, 101):
                    row = sample(main=main, bsr=100, product=product)
                    fresh = calc.compare_rows([row], [], country=country)[0]
                    for result in (fresh, calc.current_volume_decision(fresh, country),
                                   calc.current_volume_decision({**row, 'state': 'complete'}, country)):
                        alerts = [a for a in result['alerts'] if a.get('rule') == 'main_lt_bsr']
                        self.assertEqual(main < 100, bool(alerts))
                        if alerts:
                            self.assertEqual(('VOLUME_LOW', main, 100),
                                             (alerts[0]['status'], alerts[0]['actual'], alerts[0]['baseline']))
                    recovered = calc.current_volume_decision({**fresh, 'main': 100}, country)
                    self.assertFalse(any(a.get('rule') == 'main_lt_bsr' for a in recovered['alerts']))

    def test_main_bsr_skips_pending_failed_and_inapplicable_counts(self):
        for extra in ({'complete': False}, {'state': 'pending'}, {'base_status': 'ERROR'},
                      {'refresh_error': True}, {'bsr_applicable': False}, {'main': None}):
            row = sample(**{'main': 99, 'bsr': 100, **extra})
            for result in (calc.compare_rows([row], [], country='SEA')[0],
                           calc.current_volume_decision(row, 'SEA')):
                self.assertFalse(any(a.get('rule') == 'main_lt_bsr' for a in result['alerts']))

    def test_history_eligibility_does_not_override_automatic_normal_status(self):
        for country in calc.COUNTRIES:
            check = check_for(250, bsr_count=60)
            check.update(check_type='retail' if country == 'SEA' else country.lower() + '_retail',
                         phase='collecting', status='OK')
            category = check['categories'][0]
            category['status'] = 'OK'
            apply_verification_status(check)
            row = category['retailers'][0]
            self.assertEqual(('OK', 'waiting'), (row['status'], row['verification_state']))
            self.assertEqual('OK', check['status'])
            self.assertEqual('OK', category['status'])
            inspection = calc.SOURCE_START_DATES.get(country, date(2026, 9, 29))
            normalized = calc.normalize_check(check, country, inspection)[0]
            self.assertFalse(normalized['complete'])
            self.assertFalse(normalized['baseline_eligible'])
            compared = calc.compare_rows([normalized], [], country=country)[0]
            self.assertEqual(0, compared['observation_days'])
            self.assertEqual([], compared['alerts'])

    def test_completed_retailer_is_not_blocked_by_another_retailers_window(self):
        check = {'categories': [{'name': 'REF', 'time_slots': [{
            'name': 'daily', 'status': 'COLLECTING', 'retailers': [
                {'retailer': 'Lowes', 'collection_phase': 'complete', 'status': 'OK', 'count': 250},
                {'retailer': 'Walmart', 'collection_phase': 'collecting', 'status': 'OK', 'count': 250},
            ]}]}]}
        rows = calc.normalize_check(check, 'SEA', date(2026, 9, 29))
        self.assertEqual([True, False], [r['complete'] for r in rows])
        self.assertEqual(['ready', 'waiting'], [r['verification_state'] for r in rows])

    def test_verification_keeps_errors_and_overdue_zero_collection(self):
        for status, count, phase, expected in [
            ('REVIEW', 160, 'collecting', 'waiting'), ('OK', 300, 'collecting', 'waiting'),
            ('ERROR', 300, 'collecting', 'error'), ('CRITICAL', 0, 'complete', 'ready'),
            ('COLLECTING', 0, 'collecting', 'collecting'), ('PENDING', 0, 'pending', 'pending'),
        ]:
            check = check_for(count, bsr_count=0, status=status)
            check.update(check_type='sem_retail', phase=phase, status=status)
            apply_verification_status(check)
            row = check['categories'][0]['retailers'][0]
            self.assertEqual(status, row['status'])
            self.assertEqual(expected, row['verification_state'])

    def test_new_retailer_fifth_day_observes_sixth_compares_prior_median(self):
        for retailer, country in [('Coppel', 'SEM'), ('FutureRetailer', 'SEG')]:
            history = [sample(retailer=retailer, bsr=60, source_date=f'2026-09-{n:02}') for n in range(1, 6)]
            for days in range(5):
                row = calc.compare_rows([sample(retailer=retailer, bsr=10, main=10)], history[:days], country=country)[0]
                self.assertEqual(('observing', days + 1, days, []),
                                 (row['observation_state'], row['observation_days'], row['observation_prior_days'], row['alerts']))
                self.assertEqual([], calc.current_volume_decision(row, country)['alerts'])
            row = calc.compare_rows([sample(retailer=retailer, bsr=42)], history, country=country)[0]
            self.assertEqual('ready', row['observation_state'])
            expected = 60 if retailer == 'Coppel' else 100
            self.assertEqual(expected, row['baselines']['bsr']['value'])
            self.assertEqual('VOLUME_LOW', row['alerts'][0]['status'])
            self.assertEqual(row['alerts'], calc.current_volume_decision(row, country)['alerts'])

    def test_observation_deduplicates_dates_across_slots_and_isolates_products(self):
        history = [sample(retailer='Coppel', source_date='2026-09-01', slot=slot) for slot in ('AM', 'PM')]
        history += [sample(retailer='Coppel', product='TV', source_date=f'2026-08-{n:02}') for n in range(1, 8)]
        history += [sample(retailer='Other', source_date=f'2026-08-{n:02}') for n in range(1, 8)]
        rows = calc.compare_rows([sample(retailer='Coppel', slot=s) for s in ('AM', 'PM')], history, country='SEM')
        self.assertEqual([2, 2], [row['observation_days'] for row in rows])
        self.assertTrue(all(not row['alerts'] for row in rows))

    def test_missing_error_pending_days_do_not_advance_observation_bsr_zero_does(self):
        history = [sample(retailer='Coppel', source_date='2026-09-01')]
        for extra, state in [({'main': 0, 'total': 0, 'bsr': 0}, 'missing'),
                             ({'complete': False}, 'pending'), ({'base_status': 'ERROR'}, 'pending'),
                             ({'refresh_error': True}, 'pending')]:
            current = sample(retailer='Coppel', **extra)
            row = calc.compare_rows([current], history + [current] * 8, country='SEM')[0]
            self.assertEqual(1, row['observation_days'])
            self.assertEqual(state, row['bsr_comparison_state'])
            self.assertEqual([], row['alerts'])
        row = calc.compare_rows([sample(retailer='Coppel', bsr=0)], history, country='SEM')[0]
        self.assertEqual(2, row['observation_days'])
        self.assertEqual('observing', row['bsr_comparison_state'])

    def test_raw_collection_without_ranks_is_not_whole_collection_missing(self):
        row = calc.normalize_check(check_for(0, bsr_count=0, raw_count=80, actual=0), 'SEM', date(2026, 9, 20))[0]
        self.assertEqual((0, 80), (row['total'], row['collected_count']))
        compared = calc.compare_rows([row], [], country='SEM')[0]
        self.assertEqual(('observing', 1), (compared['bsr_comparison_state'], compared['observation_days']))
        week = calc.build_week({date(2026, 9, 20): [compared]}, date(2026, 9, 14), date(2026, 9, 20))[0]
        self.assertEqual(0, week['missing_days'])

    def test_coppel_legacy_fixed_alert_is_not_excluded_from_median_history(self):
        history = [sample(retailer='Coppel', bsr=60, alerts=[
            {'metric': 'bsr', 'status': 'VOLUME_LOW', 'rule': 'fixed_100'}])] * 5
        row = calc.compare_rows([sample(retailer='Coppel', bsr=60)], history, country='SEM')[0]
        self.assertEqual([], row['alerts'])
        self.assertEqual(60, row['baselines']['bsr']['value'])
        legacy = sample(retailer='Coppel', bsr=60, baselines={
            'bsr': {'value': 100, 'days': 0, 'rule': 'fixed_100'}}, alerts=history[0]['alerts'])
        self.assertEqual([], calc.current_volume_decision(legacy, 'SEM')['alerts'])
        self.assertEqual('unknown', calc.current_volume_decision(legacy, 'SEM')['observation_state'])

    def test_main_15_and_30_percent_boundaries_all_countries(self):
        history = [sample(total=3000, main=2000, source_date=str(date(2026, 10, 25) + timedelta(days=i))) for i in range(7)]
        for country in calc.COUNTRIES:
            for current, expected in [(1901, None), (1900, None),
                                      (1701, None), (1700, 'VOLUME_REVIEW'), (1699, 'VOLUME_REVIEW'), (1401, 'VOLUME_REVIEW'),
                                      (1400, 'VOLUME_LOW'), (0, 'VOLUME_LOW'),
                                      (2599, None), (2600, 'VOLUME_HIGH')]:
                with self.subTest(country=country, current=current):
                    result = calc.compare_rows([sample(total=3000, main=current)], history, country=country)[0]
                    alerts = [a for a in result['alerts'] if a['metric'] == 'main' and a.get('rule') != 'main_lt_bsr']
                    self.assertEqual([expected] if expected else [], [a['status'] for a in alerts])
                    projected = calc.current_volume_decision(result, country)
                    self.assertEqual(result['alerts'], projected['alerts'])
        for extra in ({'complete': False}, {'base_status': 'ERROR'}, {'refresh_error': True}):
            row = calc.compare_rows([sample(main=1800, **extra)], history, country='SEA')[0]
            self.assertFalse(any(a['metric'] == 'main' for a in row['alerts']))

    def test_tiered_bsr_scope_and_exact_unrounded_boundaries(self):
        targets = [('SEA', 'Lowes', 'REF'), ('SEA', 'Lowes', 'LDY'),
                   ('SEA', 'Amazon', 'TV'), ('SIEL', 'Amazon', 'TV'),
                   ('SIEL', 'Amazon', 'REF'), ('SIEL', 'Amazon', 'LDY'),
                   ('SEG', 'Amazon', 'TV'), ('SEG', 'Amazon', 'REF')]
        for country, retailer, product in targets:
            history = [sample(retailer=retailer, product=product, bsr=2000)] * 7
            for current, expected in [(1701, None), (1700, 'VOLUME_REVIEW'),
                                      (1601, 'VOLUME_REVIEW'), (1600, 'VOLUME_LOW'),
                                      (0, 'VOLUME_LOW'), (2200, None)]:
                with self.subTest(country=country, product=product, retailer=retailer, current=current):
                    row = calc.compare_rows([sample(retailer=retailer, product=product, bsr=current)],
                                            history, country=country)[0]
                    alerts = [a for a in row['alerts'] if a['metric'] == 'bsr']
                    self.assertEqual([expected] if expected else [], [a['status'] for a in alerts])
                    self.assertEqual('median_28d', row['bsr_rule'])
            current = sample(retailer=retailer, product=product, bsr=79)
            history = [sample(retailer=retailer, product=product, bsr=80)] * 7
            self.assertEqual([], calc.compare_rows([current], history, country=country)[0]['alerts'])
            self.assertEqual('observing', calc.compare_rows([current], history[:4], country=country)[0]['bsr_comparison_state'])

    def test_tiered_projection_removes_fixed_alert_and_rechecks_saved_median(self):
        old = sample(bsr=80, alerts=[{'metric': 'bsr', 'status': 'VOLUME_LOW', 'rule': 'fixed_100'}],
                     baselines={'bsr': {'value': 100, 'days': 0, 'rule': 'fixed_100'}})
        result = calc.current_bsr_decision(old, 'SEA')
        self.assertEqual([], result['alerts'])
        self.assertEqual('insufficient', result['bsr_comparison_state'])
        for current, expected in [(99, None), (85, 'VOLUME_REVIEW'), (80, 'VOLUME_LOW')]:
            row = {**old, 'bsr': current, 'baselines': {'bsr': {'value': 100, 'days': 7, 'rule': 'median_28d'}}}
            projected = calc.current_bsr_decision(row, 'SEA')
            self.assertEqual([expected] if expected else [], [a['status'] for a in projected['alerts']])

    def test_collector_passes_legacy_naive_kst_clock_only_to_sea(self):
        seen = []
        cursor = SimpleNamespace(execute=lambda statement: None)

        @contextmanager
        def fake_connection():
            yield None, cursor

        db_stub = ModuleType('apps.common.db')
        db_stub.dx_connection = fake_connection

        def fake_stats(_cursor, _day, now):
            seen.append(now)
            return {'check': {'categories': [{'name': 'REF'}]}}

        service = SimpleNamespace(get_layer1_stats=fake_stats)
        with patch.dict(sys.modules, {'apps.common.db': db_stub}), patch.object(
                collector.importlib, 'import_module', return_value=service):
            collector.load_check('SEA', date(2026, 9, 22))
            collector.load_check('SEG', date(2026, 9, 22))

        self.assertIsNone(seen[0].tzinfo)
        self.assertIsNotNone(seen[1].tzinfo)
        self.assertEqual(timedelta(hours=9), seen[1].utcoffset())

    def test_exact_threshold_both_directions_and_rounding(self):
        history = [sample(2000)] * 7
        for current, expected in [(1400, 'VOLUME_LOW'), (2600, 'VOLUME_HIGH'), (1401, 'VOLUME_REVIEW'), (2599, None)]:
            row = calc.compare_rows([sample(current)], history)[0]
            states = {alert['status'] for alert in row['alerts'] if alert['metric'] == 'main'}
            self.assertEqual({expected} if expected else set(), states)

    def test_median_ignores_one_extreme_day_without_excluding_current_findings(self):
        history = [sample(300)] * 6 + [sample(100000)]
        row = calc.compare_rows([sample(210)], history)[0]
        self.assertEqual(300, row['baselines']['main']['value'])
        self.assertEqual('VOLUME_LOW', row['alerts'][0]['status'])

    def test_history_minimum_zero_baseline_and_collecting(self):
        self.assertEqual('observing', calc.compare_rows([sample(100)], [sample()] * 4)[0]['comparison_state'])
        self.assertEqual([], calc.compare_rows([sample(100)], [sample(0)] * 7)[0]['alerts'])
        self.assertEqual([], calc.compare_rows([sample(100, complete=False)], [sample()] * 7)[0]['alerts'])

    def test_other_products_retailers_slots_and_failed_history_are_not_mixed(self):
        history = [sample(), sample(retailer='Amazon'), sample(product='TV'), sample(slot='AM'), sample(baseline_eligible=False)] * 4
        self.assertEqual([], calc.compare_rows([sample(100)], history)[0]['alerts'])

    def test_main_drop_not_hidden_by_total_increase(self):
        row = calc.compare_rows([sample(400, main=200)], [sample()] * 7)[0]
        self.assertEqual({'VOLUME_LOW'}, {a['status'] for a in row['alerts']})
        self.assertNotIn('total', row['baselines'])

    def test_total_is_informational_and_legacy_total_alerts_are_removed(self):
        for total in (100, 9999):
            row = calc.compare_rows([sample(total, main=300)], [sample()] * 5, country='SIEL')[0]
            self.assertEqual([], row['alerts'])
            row['alerts'] = [{'metric': 'total', 'status': 'VOLUME_LOW'}]
            row['baselines']['total'] = {'value': 500, 'days': 7}
            projected = calc.current_volume_decision(row, 'SIEL')
            self.assertEqual([], projected['alerts'])
            self.assertNotIn('total', projected['baselines'])
            self.assertEqual(total, projected['total'])

    def test_old_minimum_count_rules_do_not_exclude_valid_main_history(self):
        for status in ('CRITICAL', 'WARNING', 'REVIEW'):
            history = [sample(180, main=150, base_status=status, baseline_eligible=False)] * 5
            row = calc.compare_rows([sample(180, main=150)], history, country='SIEL')[0]
            self.assertEqual(150, row['baselines']['main']['value'])
            self.assertEqual([], row['alerts'])

    def test_live_rules_keep_each_bsr_policy_and_reject_insufficient_history(self):
        for country, retailer, product, baseline, low, review in [
            ('SIEL', 'Flipkart', 'TV', 100, 30, None),
            ('SIEL', 'Amazon', 'TV', 80, 20, 15),
            ('SEA', 'Lowes', 'REF', 80, 20, 15),
            ('SEG', 'Amazon', 'REF', 80, 20, 15),
            ('SEM', 'Coppel', 'LDY', 80, 30, None),
        ]:
            args = {'retailer': retailer, 'product': product, 'bsr': 80}
            row = calc.compare_rows([sample(**args)], [sample(**args)] * 5, country=country)[0]
            rules = calc.comparison_rules(row, country)
            self.assertEqual({'main', 'bsr'}, set(rules))
            self.assertEqual((baseline, low, review), (rules['bsr']['baseline'], rules['bsr']['low_percent'], rules['bsr']['review_percent']))
            row['baselines']['main']['days'] = 4
            self.assertNotIn('main', calc.comparison_rules(row, country))
            self.assertEqual('insufficient', calc.current_volume_decision(row, country)['comparison_state'])
            row['observation_state'] = 'observing'
            self.assertEqual({}, calc.comparison_rules(row, country))

    def test_week_zeros_are_included_unknowns_are_not_zero_and_future_not_due(self):
        monday = date(2026, 9, 14)
        week = calc.build_week({monday: [sample(300)], monday + timedelta(days=1): [sample(0, bsr=0)]}, monday, monday + timedelta(days=2))[0]
        self.assertEqual({'sum': 300, 'average': 150}, week['metrics']['total'])
        self.assertEqual((2, 3, 1, 1), (week['completed_days'], week['expected_days'], week['missing_days'], week['unknown_days']))
        self.assertEqual('future', week['daily'][3]['state'])

    def test_all_bsr_counts_retained_and_raw_total_not_main_plus_bsr(self):
        rows = calc.normalize_check(check_for(300, raw_count=320), 'SEG', date(2026, 9, 21))
        self.assertEqual((300, 100, 320), (rows[0]['main'], rows[0]['bsr'], rows[0]['total']))
        rows = calc.normalize_check(check_for(300, bsr_applicable=False, actual=300, raw_count=315), 'TSE', date(2026, 9, 21))
        self.assertEqual(100, rows[0]['bsr'])
        self.assertEqual(300, rows[0]['total'])
        rows = calc.normalize_check(check_for(300, actual=300, raw_count=315), 'SEM', date(2026, 9, 21))
        self.assertEqual(300, rows[0]['total'])

    def test_fixed_bsr_99_is_low_after_observation_100_is_normal(self):
        for current in (0, 99, 100, 101):
            row = calc.compare_rows([sample(bsr=current)], [sample()] * 5, country='SEG')[0]
            bsr = [a for a in row['alerts'] if a['metric'] == 'bsr']
            self.assertEqual(current < 100, bool(bsr))
            self.assertEqual('ready', row['bsr_comparison_state'])
            if bsr:
                self.assertEqual(('VOLUME_LOW', 100, current),
                                 (bsr[0]['status'], bsr[0]['baseline'], bsr[0]['actual']))

    def test_variable_bsr_exact_30_percent_drop_and_five_days(self):
        for country, retailer, product in [('SEA', 'HomeDepot', 'REF'),
                                           ('SEA', 'HomeDepot', 'LDY'),
                                           ('SEA', 'HomeDepot', 'LDY_DRYER'),
                                           ('SEM', 'HomeDepot', 'TV'),
                                           ('SEM', 'HomeDepot', 'REF'),
                                           ('SEM', 'HomeDepot', 'LDY'),
                                           ('SEM', 'Coppel', 'REF'), ('SEM', 'Coppel', 'LDY')]:
            history = [sample(retailer=retailer, product=product, bsr=80)] * 5
            for count, low in ((56, True), (57, False), (79, False), (120, False), (0, True)):
                row = calc.compare_rows([sample(retailer=retailer, product=product, bsr=count)],
                                        history, country=country)[0]
                self.assertEqual(low, any(a['metric'] == 'bsr' for a in row['alerts']))
                self.assertEqual(80, row['baselines']['bsr']['value'])
            row = calc.compare_rows([sample(retailer=retailer, product=product, bsr=40)],
                                    history[:4], country=country)[0]
            self.assertEqual('observing', row['bsr_comparison_state'])
            self.assertFalse(any(a['metric'] == 'bsr' for a in row['alerts']))

    def test_exception_scope_and_pending_or_failed_do_not_make_bsr_alerts(self):
        for country, retailer, product in [('SEG', 'OTTO', 'TV'), ('SEA', 'Amazon', 'REF'),
                                           ('SEA', 'Costco', 'REF'), ('SEM', 'Liverpool', 'TV')]:
            row = calc.compare_rows([sample(retailer=retailer, product=product, bsr=99)],
                                    [sample(retailer=retailer, product=product)] * 5, country=country)[0]
            self.assertEqual('fixed_100', row['bsr_rule'])
            self.assertEqual(1, len(row['alerts']))
        for extra in ({'complete': False}, {'base_status': 'ERROR'}, {'refresh_error': True}):
            row = calc.compare_rows([sample(bsr=0, **extra)], [], country='SEG')[0]
            self.assertEqual([], row['alerts'])
            self.assertEqual('pending', row['bsr_comparison_state'])

    def test_variable_history_counts_distinct_normal_days(self):
        history = [sample(retailer='Amazon', product='TV', bsr=80, source_date=f'2026-09-{n:02}')
                   for n in range(1, 6)]
        current = sample(retailer='Amazon', product='TV', bsr=55)
        for index in range(5):
            history[index]['source_date'] = '2026-09-01'
        self.assertEqual('observing', calc.compare_rows([current], history, country='SEA')[0]['bsr_comparison_state'])
        for index in range(5):
            history[index]['source_date'] = f'2026-09-{index+1:02}'
        history[-1]['alerts'] = [{'metric': 'bsr', 'status': 'VOLUME_LOW'}]
        self.assertEqual('insufficient', calc.compare_rows([current], history, country='SEA')[0]['bsr_comparison_state'])
        history[-1]['alerts'] = [{'metric': 'bsr', 'status': 'VOLUME_REVIEW'}]
        self.assertEqual('insufficient', calc.compare_rows([current], history, country='SEA')[0]['bsr_comparison_state'])

    def test_homedepot_uses_full_history_not_only_last_five_days(self):
        history = [sample(retailer='HomeDepot', main=300, bsr=100,
                          source_date=str(date(2026, 9, 22) + timedelta(days=i))) for i in range(28)]
        for old in history[-6:]:
            old.update(main=742, bsr=742, total=742)
        current = sample(retailer='HomeDepot', main=738, bsr=738, total=738)
        row = calc.compare_rows([current], history, country='SEA')[0]
        self.assertEqual({'value': 100, 'days': 28, 'rule': 'median_28d'}, row['baselines']['bsr'])
        self.assertEqual(300, row['baselines']['main']['value'])
        # A median moves when the middle observations change, not in daily increments.
        for old in history[-15:]:
            old.update(main=742, bsr=742, total=742)
        row = calc.compare_rows([current], history, country='SEA')[0]
        self.assertEqual(742, row['baselines']['bsr']['value'])
        self.assertEqual(742, row['baselines']['main']['value'])
        self.assertEqual('median_28d', calc.comparison_rules(row, 'SEA')['bsr']['rule'])

    def test_seg_amazon_keeps_tiered_medians_and_pending_does_not_alert(self):
        for product in ('TV', 'REF'):
            history = [sample(retailer='Amazon', product=product, bsr=80,
                              source_date=f'2026-10-{i:02}') for i in range(1, 6)]
            for bsr, expected in ((69, None), (68, 'VOLUME_REVIEW'), (64, 'VOLUME_LOW')):
                row = calc.compare_rows([sample(retailer='Amazon', product=product, bsr=bsr)], history, country='SEG')[0]
                self.assertEqual(80, row['baselines']['bsr']['value'])
                self.assertEqual([expected] if expected else [], [a['status'] for a in row['alerts'] if a['metric'] == 'bsr'])
            row = calc.compare_rows([sample(retailer='Amazon', product=product, bsr=0, complete=False)], history, country='SEG')[0]
            projected = calc.current_volume_decision(row, 'SEG')
            self.assertEqual('pending', projected['bsr_comparison_state'])
            self.assertEqual([], projected['alerts'])

    def test_fixed_projection_replaces_stale_bsr_only_and_preserves_exceptions(self):
        main_alert = {'metric': 'main', 'status': 'VOLUME_HIGH'}
        old_bsr = {'metric': 'bsr', 'status': 'VOLUME_LOW', 'baseline': 50}
        for country in calc.COUNTRIES:
            for product in ('TV', 'REF', 'LDY'):
                for retailer in ('Walmart', 'Amazon', 'HomeDepot'):
                    source = sample(retailer=retailer, product=product, bsr=99,
                                    alerts=[main_alert], bsr_comparison_state='insufficient')
                    result = calc.current_bsr_decision(source, country)
                    exception = calc.variable_bsr(source, country)
                    self.assertEqual(not exception, any(a['metric'] == 'bsr' for a in result['alerts']))
                    self.assertIn(main_alert, result['alerts'])
                    self.assertEqual([main_alert], source['alerts'])
        for count in (100, 101):
            result = calc.current_bsr_decision(sample(bsr=count, alerts=[main_alert, old_bsr]), 'SEA')
            self.assertEqual([main_alert], result['alerts'])
        for extra in ({'complete': False}, {'state': 'future'}, {'state': 'error'},
                      {'state': 'unknown'}, {'refresh_error': True}, {'base_status': 'ERROR'},
                      {'main': 0, 'total': 0, 'bsr': 0}):
            result = calc.current_bsr_decision({**sample(bsr=99, alerts=[old_bsr]), **extra}, 'SEA')
            self.assertEqual([], result['alerts'])
        for country, retailer in [('SEA', 'Amazon'), ('SEM', 'HomeDepot')]:
            result = calc.compare_rows([sample(0, main=0, bsr=0, product='TV', retailer=retailer)],
                                      [], country=country)[0]
            self.assertEqual('missing', result['bsr_comparison_state'])
            self.assertEqual([], result['alerts'])

    def test_sea_d1_slot_counts_and_launch(self):
        check = {'categories': [{'name': 'REF', 'time_slots': [{'name': 'daily', 'retailers': [
            {'retailer': 'HomeDepot', 'count': 320, 'status': 'UNASSESSED',
             'items': [{'name': 'Main Rank', 'count': 300}, {'name': 'BSR Rank', 'count': 100}]}]}]}]}
        self.assertEqual([], calc.normalize_check(check, 'SEA', date(2026, 9, 20)))
        row = calc.normalize_check(check, 'SEA', date(2026, 9, 21))[0]
        self.assertEqual((300, 100, 320), (row['main'], row['bsr'], row['total']))
        week = calc.build_week({date(2026, 9, 20): [row]}, date(2026, 9, 14), date(2026, 9, 20))[0]
        self.assertEqual(1, week['expected_days'])
        self.assertEqual(0, week['unknown_days'])


class StoreTests(TestCase):
    def test_eci_pending_dashboard_gets_initial_basis_before_offline_rebuild(self):
        day = date(2026,11,13)
        for i, count in enumerate([80,85,90,85,85], 1):
            source = date(2026,11,i)
            Daily.objects.create(country='SEIB', inspection_date=source, source_date=source,
                rows=[sample(retailer='ECI', product='LDY_DRYER', main=count, bsr=count)],
                digest='first-five', updated_at=timezone.now())
        saved = sample(retailer='ECI', product='LDY_DRYER', main=99, bsr=99,
            observation_state='ready', observation_days=5, observation_prior_days=5,
            bsr_comparison_state='policy_pending', bsr_rule='policy_pending',
            baselines={'main':{'value':87.5,'days':12}}, alerts=[])
        today = Daily.objects.create(country='SEIB', inspection_date=day, source_date=day,
            rows=[saved], digest='legacy', updated_at=timezone.now())
        # A read repairs the projected verdict without rewriting saved counts or evidence.
        result = json.loads(api.alerts(self.factory.get('/', {'date':str(day)})).content)
        row = result['snapshots'][0]['rows'][0]
        self.assertEqual('ready', row['bsr_comparison_state'])
        self.assertEqual(85, row['rules']['bsr']['baseline'])
        self.assertEqual('median_first_5d', row['rules']['bsr']['rule'])
        self.assertEqual([], row['alerts'])
        today.refresh_from_db()
        self.assertEqual(saved, today.rows[0])

    def test_initial_bsr_rebuild_upgrade_and_live_reference_survive_28_day_window(self):
        from apps.dx.dx_layer1.collection_statistics import live
        start, end = date(2026, 11, 1), date(2026, 12, 10)
        for offset in range(40):
            day = start + timedelta(days=offset)
            value = [24, 25, 26, 25, 27][offset] if offset < 5 else 10
            row = sample(product='LDY_DRYER', retailer='Liverpool', bsr=value,
                         bsr_policy_version=7, bsr_rule='policy_pending')
            Daily.objects.create(country='SEM', inspection_date=day, source_date=day,
                                 rows=[row], digest='initial', updated_at=timezone.now())
        collector.rebuild('SEM', end, end, end)
        saved = Daily.objects.get(country='SEM', source_date=end).rows[0]
        self.assertEqual(25, saved['baselines']['bsr']['value'])
        self.assertEqual('2026-11-01', saved['bsr_initial_samples'][0]['date'])
        self.assertEqual(calc.BSR_POLICY_VERSION, saved['bsr_policy_version'])
        fifth = Daily.objects.get(country='SEM', source_date=start + timedelta(days=4)).rows[0]
        self.assertEqual('observing', fifth['bsr_comparison_state'])
        self.assertEqual(5, len(fifth['bsr_initial_samples']))
        self.assertNotIn('bsr', calc.current_volume_decision(fifth, 'SEM')['baselines'])
        check = check_for(300, retailer='Liverpool', bsr_count=17)
        check['categories'][0]['name'] = 'LDY_DRYER'
        with patch.object(live, 'load_current_check', return_value=check):
            current = live.current_snapshot('SEM', end)['rows'][0]
        self.assertEqual(saved['bsr_initial_samples'], current['bsr_initial_samples'])
        self.assertEqual(25, current['rules']['bsr']['baseline'])
        self.assertTrue(any(a['metric'] == 'bsr' for a in current['alerts']))
        dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(end)})).content)
        self.assertEqual('median_first_5d', dashboard['snapshots'][0]['rows'][0]['rules']['bsr']['rule'])
        weekly = json.loads(api.weekly(self.factory.get('/', {'date': str(end), 'country': 'SEM'})).content)
        displayed = next(d for w in weekly['weeks'] for r in w['rows'] for d in r['daily'] if d['date'] == str(end))
        self.assertEqual(saved['baselines']['bsr'], displayed['baselines']['bsr'])
        # Idempotent rebuilds use original counts, including the first days now outside 28 days.
        collector.rebuild('SEM', end, end, end)
        self.assertEqual(saved['bsr_initial_samples'], Daily.objects.get(country='SEM', source_date=end).rows[0]['bsr_initial_samples'])
        # The lifetime accumulator also retains the original basis after a long outage.
        resumed = date(2027, 4, 10)
        Daily.objects.create(country='SEM', inspection_date=resumed, source_date=resumed,
                             rows=[sample(product='LDY_DRYER', retailer='Liverpool', bsr=17)],
                             digest='resumed', updated_at=timezone.now())
        collector.rebuild('SEM', resumed, resumed, resumed)
        restored = Daily.objects.get(country='SEM', source_date=resumed).rows[0]
        self.assertEqual(saved['bsr_initial_samples'], restored['bsr_initial_samples'])
        self.assertEqual(25, restored['baselines']['bsr']['value'])
        with patch.object(live, 'load_current_check', return_value=check):
            self.assertEqual(25, live.current_snapshot('SEM', resumed)['rows'][0]['rules']['bsr']['baseline'])

    def test_window_end_rechecks_same_batch_and_counts_without_early_normal(self):
        self.refresh(self.end - timedelta(days=5), self.end - timedelta(days=1), country='SEM',
                     loader=lambda *_: check_for(300, retailer='Coppel', bsr_count=80))
        def loader(phase):
            def load(*_):
                check = check_for(200, retailer='Coppel', bsr_count=56)
                check['phase'] = phase
                return check
            return load
        self.refresh(country='SEM', loader=loader('collecting'))
        waiting = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual(('waiting', False, []),
                         (waiting['verification_state'], waiting['complete'], waiting['alerts']))
        dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(self.end)})).content)
        self.assertEqual('waiting', dashboard['snapshots'][0]['rows'][0]['verification_state'])
        weekly = json.loads(api.weekly(self.factory.get('/', {'date': str(self.end), 'country': 'SEM'})).content)
        day = next(d for w in weekly['weeks'] for r in w['rows'] for d in r['daily'] if d['date'] == str(self.end))
        self.assertEqual(('pending', 'waiting', 200), (day['state'], day['verification_state'], day['main']))
        self.refresh(country='SEM', loader=loader('complete'))
        ready = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual(waiting['batch_id'], ready['batch_id'])
        self.assertEqual('ready', ready['verification_state'])
        self.assertTrue(ready['complete'])
        self.assertEqual({'main', 'bsr'}, {a['metric'] for a in ready['alerts']})
        dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(self.end)})).content)
        self.assertEqual(ready['alerts'], dashboard['snapshots'][0]['rows'][0]['alerts'])

    def test_coppel_observation_survives_rebuild_and_both_apis(self):
        def loader(_country, day):
            return check_for(bsr_count=42 if day == self.end else 60, retailer='Coppel')
        self.refresh(self.end - timedelta(days=5), country='SEM', loader=loader)
        fifth = Daily.objects.get(country='SEM', source_date=self.end - timedelta(days=1)).rows[0]
        sixth = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual(('observing', 5, []), (fifth['observation_state'], fifth['observation_days'], fifth['alerts']))
        self.assertEqual(('ready', 60), (sixth['observation_state'], sixth['baselines']['bsr']['value']))
        for day, expected in [(self.end - timedelta(days=1), fifth), (self.end, sixth)]:
            with self.assertNumQueries(1):
                dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(day)})).content)
            with self.assertNumQueries(2):
                weekly = json.loads(api.weekly(self.factory.get('/', {'date': str(day), 'country': 'SEM'})).content)
            displayed = next(d for w in weekly['weeks'] for r in w['rows'] for d in r['daily'] if d['date'] == str(day))
            for actual in [dashboard['snapshots'][0]['rows'][0], displayed]:
                self.assertEqual(expected['observation_state'], actual['observation_state'])
                self.assertEqual(expected['observation_days'], actual['observation_days'])
                self.assertEqual(expected['alerts'], actual['alerts'])
        self.refresh(country='SEM', loader=loader)
        self.assertEqual(sixth, Daily.objects.get(country='SEM', source_date=self.end).rows[0])

    def test_long_outage_does_not_restart_observation_or_mix_countries(self):
        for offset in range(5):
            day = self.end - timedelta(days=200 + offset)
            Daily.objects.create(country='SEM', source_date=day, inspection_date=day,
                                 rows=[sample(retailer='Coppel')], digest='old', updated_at=timezone.now())
        self.refresh(country='SEM', loader=lambda *_: check_for(retailer='Coppel', bsr_count=60))
        row = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual('ready', row['observation_state'])
        self.assertEqual('insufficient', row['bsr_comparison_state'])
        self.assertEqual([], row['alerts'])
        self.refresh(country='SEG', loader=lambda *_: check_for(retailer='Coppel', bsr_count=60))
        other = Daily.objects.get(country='SEG', source_date=self.end).rows[0]
        self.assertEqual(('observing', 1), (other['observation_state'], other['observation_days']))

    def test_backfill_recalculates_observation_in_date_order(self):
        self.refresh(country='SEM', loader=lambda *_: check_for(retailer='Coppel', bsr_count=60))
        self.assertEqual('observing', Daily.objects.get().rows[0]['observation_state'])
        self.refresh(self.end - timedelta(days=5), self.end - timedelta(days=1), country='SEM',
                     loader=lambda *_: check_for(retailer='Coppel', bsr_count=60))
        row = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual('ready', row['observation_state'])
        self.assertEqual(60, row['baselines']['bsr']['value'])

    def test_saved_main_baseline_uses_new_thresholds_in_both_apis_without_writes(self):
        for current, expected in [(1900, None), (1701, None), (1700, 'VOLUME_REVIEW'), (1401, 'VOLUME_REVIEW'), (1400, 'VOLUME_LOW'), (2600, 'VOLUME_HIGH')]:
            source = sample(retailer='Walmart', product='TV', main=current, total=3000,
                            alerts=[], baselines={'main': {'value': 2000, 'days': 7}},
                            comparison_state='ready')
            Daily.objects.update_or_create(country='SEA', source_date=self.end,
                inspection_date=self.end + timedelta(days=1), defaults={
                    'rows': [source], 'digest': 'legacy', 'updated_at': timezone.now()})
            Weekly.objects.update_or_create(country='SEA', week_start=calc.week_start(self.end), defaults={
                'rows': calc.build_week({self.end: [source]}, calc.week_start(self.end), self.end),
                'updated_at': timezone.now()})
            with self.assertNumQueries(1):
                dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(self.end + timedelta(days=1))})).content)
            with self.assertNumQueries(2):
                weekly = json.loads(api.weekly(self.factory.get('/', {'date': str(self.end), 'country': 'SEA', 'weeks': '1'})).content)
            alerts = dashboard['snapshots'][0]['rows'][0]['alerts']
            self.assertEqual([expected] if expected else [], [alert['status'] for alert in alerts])
            rules = dashboard['snapshots'][0]['rows'][0]['rules']
            self.assertEqual((2000, 30, 15, 30), (rules['main']['baseline'], rules['main']['low_percent'], rules['main']['review_percent'], rules['main']['high_percent']))
            self.assertEqual('fixed_100', rules['bsr']['rule'])
            self.assertEqual(alerts, weekly['weeks'][0]['rows'][0]['daily'][6]['alerts'])
            self.assertEqual([], Daily.objects.get().rows[0]['alerts'])

    def test_existing_fixed_policy_upgrades_target_history_without_source_reread(self):
        old = date(2026, 8, 1)
        for offset in range(8):
            day = old + timedelta(days=offset)
            row = sample(bsr=68 if offset == 7 else 80, bsr_rule='fixed_100',
                         alerts=[{'metric': 'bsr', 'status': 'VOLUME_LOW', 'rule': 'fixed_100'}])
            Daily.objects.create(country='SEA', source_date=day, inspection_date=day + timedelta(days=1),
                                 rows=[row], digest='old', updated_at=timezone.now())
        self.refresh()
        upgraded = Daily.objects.get(country='SEA', source_date=old + timedelta(days=7)).rows[0]
        self.assertEqual(80, upgraded['baselines']['bsr']['value'])
        self.assertEqual('VOLUME_REVIEW', upgraded['alerts'][0]['status'])
        dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(old + timedelta(days=8))})).content)
        weekly = json.loads(api.weekly(self.factory.get('/', {'country': 'SEA', 'date': str(old + timedelta(days=7))})).content)
        day = next(day for week in weekly['weeks'] for row in week['rows'] for day in row['daily']
                   if day['date'] == str(old + timedelta(days=7)))
        self.assertEqual(upgraded['alerts'], dashboard['snapshots'][0]['rows'][0]['alerts'])
        self.assertEqual(upgraded['alerts'], day['alerts'])

    def test_homedepot_version_four_snapshots_rebuild_to_median(self):
        start = date(2026, 10, 1)
        for offset in range(8):
            day = start + timedelta(days=offset)
            row = sample(retailer='HomeDepot', main=742, bsr=742, total=742,
                         bsr_policy_version=4, main_policy_version=calc.MAIN_POLICY_VERSION,
                         observation_policy_version=calc.OBSERVATION_POLICY_VERSION,
                         baselines={'bsr': {'value': 100, 'days': 0, 'rule': 'fixed_100'}})
            Daily.objects.create(country='SEA', source_date=day, inspection_date=day + timedelta(days=1),
                                 rows=[row], digest='unchanged-counts', updated_at=timezone.now())
        latest = date(2026, 10, 20)
        with patch.object(collector, 'load_check', side_effect=AssertionError('No source reread')):
            collector.rebuild('SEA', latest, latest, latest)
        target = Daily.objects.get(country='SEA', source_date=start + timedelta(days=7))
        upgraded = target.rows[0]
        self.assertEqual(calc.BSR_POLICY_VERSION, upgraded['bsr_policy_version'])
        self.assertEqual({'value': 742, 'days': 7, 'rule': 'median_28d'}, upgraded['baselines']['bsr'])
        self.assertEqual((742, 742, 742), tuple(upgraded[k] for k in ('main', 'bsr', 'total')))
        self.assertEqual('unchanged-counts', target.digest)
        dashboard = json.loads(api.alerts(self.factory.get('/', {'date': str(target.inspection_date)})).content)
        self.assertEqual('median_28d', dashboard['snapshots'][0]['rows'][0]['rules']['bsr']['rule'])
        weekly = json.loads(api.weekly(self.factory.get('/', {'country': 'SEA', 'date': str(target.source_date)})).content)
        day = next(d for w in weekly['weeks'] for r in w['rows'] for d in r['daily'] if d['date'] == str(target.source_date))
        self.assertEqual(upgraded['baselines']['bsr'], day['baselines']['bsr'])

    def setUp(self):
        self.factory = RequestFactory()
        self.end = date(2026, 9, 20)

    def refresh(self, start=None, end=None, country='SEA', loader=None):
        return collector.refresh_country(country, start or self.end, end or self.end,
            loader=loader or (lambda *_: check_for()), today=date(2026, 9, 22))

    def test_initial_backfill_uses_d1_and_idempotent_updates(self):
        observed = []
        def load(country, day):
            observed.append((country, day))
            return check_for()
        first = self.refresh(self.end - timedelta(days=7), loader=load)
        self.assertEqual(8, first['updated'])
        self.assertEqual(('SEA', date(2026, 9, 21)), observed[-1])
        self.assertEqual(0, self.refresh()['updated'])
        self.assertEqual('ready', Daily.objects.get(country='SEA', source_date=self.end).rows[0]['comparison_state'])

    def test_recollection_replaces_not_adds_and_changes_alert(self):
        self.refresh(self.end - timedelta(days=7))
        result = self.refresh(loader=lambda *_: check_for(210, batch_id='retry'))
        self.assertEqual(1, result['updated'])
        target = Daily.objects.get(source_date=self.end)
        self.assertEqual(210, target.rows[0]['total'])
        self.assertEqual('VOLUME_LOW', target.rows[0]['alerts'][0]['status'])
        self.assertEqual(2010, Weekly.objects.get(week_start=date(2026, 9, 14)).rows[0]['metrics']['total']['sum'])

    def test_old_saved_bsr_decisions_upgrade_on_normal_refresh_without_source_reread(self):
        old = self.end - timedelta(days=40)
        for offset in range(1, 6):
            day = old - timedelta(days=offset)
            Daily.objects.create(country='SEG', source_date=day, inspection_date=day,
                                 rows=[sample()], digest='history', updated_at=timezone.now())
        Daily.objects.create(country='SEG', source_date=old, inspection_date=old,
                             rows=[sample(bsr=99)], digest='old-policy', updated_at=timezone.now())
        from unittest.mock import Mock
        load = Mock(return_value=check_for())
        self.refresh(country='SEG', loader=load)
        self.assertEqual(1, load.call_count)
        upgraded = Daily.objects.get(country='SEG', source_date=old).rows[0]
        self.assertEqual('fixed_100', upgraded['bsr_rule'])
        self.assertEqual(99, upgraded['alerts'][0]['actual'])
        weekly = Weekly.objects.get(country='SEG', week_start=calc.week_start(old))
        matching = [day for row in weekly.rows for day in row['daily'] if day['date'] == str(old)]
        self.assertEqual(upgraded['alerts'], matching[0]['alerts'])

    def test_exception_bsr_decision_shared_by_stats_and_dashboard(self):
        def loader(country, inspection):
            count = 56 if inspection == self.end else 80
            return {'phase': 'complete', 'categories': [{'name': 'REF', 'retailers': [
                {'retailer': 'HomeDepot', 'main_count': 300, 'bsr_count': count,
                 'count': 300, 'batch_id': 'b1', 'status': 'OK'}]}]}
        self.refresh(self.end - timedelta(days=7), country='SEM', loader=loader)
        saved = Daily.objects.get(country='SEM', source_date=self.end).rows[0]
        self.assertEqual('median_28d', saved['bsr_rule'])
        self.assertEqual(('bsr', 'VOLUME_LOW', -30.0),
                         tuple(saved['alerts'][0][key] for key in ('metric', 'status', 'percent')))
        alerts = json.loads(api.alerts(self.factory.get('/', {'date': str(self.end)})).content)
        weekly = json.loads(api.weekly(self.factory.get('/', {'date': str(self.end), 'country': 'SEM'})).content)
        self.assertEqual(saved['alerts'], alerts['snapshots'][0]['rows'][0]['alerts'])
        day = next(day for week in weekly['weeks'] for row in week['rows'] for day in row['daily']
                   if day['date'] == str(self.end))
        self.assertEqual(saved['alerts'], day['alerts'])

    def test_legacy_walmart_99_is_red_in_both_apis_without_refresh_or_writes(self):
        # Reproduce the screenshot: saved counts exist but old alerts are empty.
        source = sample(retailer='Walmart', product='TV', main=299, total=321, bsr=99,
                        alerts=[], comparison_state='insufficient',
                        baselines={'main': {'value': 299, 'days': 5}})
        Daily.objects.create(country='SEA', source_date=self.end, inspection_date=self.end + timedelta(days=1),
                             rows=[source], digest='legacy', updated_at=timezone.now())
        rows = calc.build_week({self.end: [source]}, calc.week_start(self.end), self.end)
        Weekly.objects.create(country='SEA', week_start=calc.week_start(self.end), rows=rows,
                              updated_at=timezone.now())
        with patch.object(collector, 'load_check', side_effect=AssertionError('no source read')):
            with self.assertNumQueries(2):
                weekly = json.loads(api.weekly(self.factory.get('/', {
                    'date': str(self.end), 'country': 'SEA', 'weeks': '1'})).content)
            with self.assertNumQueries(1):
                dashboard = json.loads(api.alerts(self.factory.get('/', {
                    'date': str(self.end + timedelta(days=1))})).content)
        day = weekly['weeks'][0]['rows'][0]['daily'][6]
        self.assertEqual('ready', day['bsr_comparison_state'])
        self.assertEqual(('bsr', 'VOLUME_LOW', 100, 99),
                         tuple(day['alerts'][0][key] for key in ('metric', 'status', 'baseline', 'actual')))
        self.assertEqual(day['alerts'], dashboard['snapshots'][0]['rows'][0]['alerts'])
        self.assertEqual([], Daily.objects.get().rows[0]['alerts'])
        self.assertEqual([], Weekly.objects.get().rows[0]['daily'][6]['alerts'])
        self.assertTrue(all(not d['alerts'] for d in weekly['weeks'][0]['rows'][0]['daily'][:6]))

    def test_failed_refresh_preserves_previous_good_snapshot_and_never_creates_zero(self):
        self.refresh()
        def fail(*_):
            raise RuntimeError('fixture failure')
        self.assertEqual(1, self.refresh(loader=fail)['errors'])
        saved = Daily.objects.get(source_date=self.end)
        self.assertEqual(300, saved.rows[0]['total'])
        self.assertTrue(saved.refresh_error)
        week = Weekly.objects.get(week_start=date(2026, 9, 14)).rows[0]
        self.assertEqual(0, week['missing_days'])
        self.assertEqual('error', week['daily'][6]['state'])
        self.assertEqual(1, self.refresh(loader=lambda *_: check_for())['updated'])

    def test_lease_prevents_overlapping_source_queries(self):
        collector.acquire_lease('SEA')
        with patch.object(collector, 'load_check') as load:
            result = self.refresh(loader=load)
        self.assertTrue(result['busy'])
        load.assert_not_called()

    def test_weekly_api_bounded_snapshot_and_review_queries_no_collector_call(self):
        self.refresh(self.end - timedelta(days=7))
        with patch.object(collector, 'load_check', side_effect=AssertionError('web must not read source')):
            with self.assertNumQueries(2):
                response = api.weekly(self.factory.get('/', {'date': '2026-09-20', 'country': 'SEA', 'weeks': 12}))
        self.assertEqual(200, response.status_code)
        payload = json.loads(response.content)
        self.assertEqual(12, len(payload['weeks']))
        self.assertEqual(['Lowes'], payload['retailers'])

    def test_weekly_api_all_countries_uses_bounded_snapshot_and_review_queries(self):
        self.refresh(country='SEA')
        self.refresh(country='SEG')
        with self.assertNumQueries(2):
            response = api.weekly(self.factory.get('/', {
                'date': '2026-09-20', 'country': 'ALL', 'product': 'REF', 'weeks': '1',
            }))
        self.assertEqual(200, response.status_code)
        payload = json.loads(response.content)
        self.assertEqual({'SEA', 'SEG'}, {row['country'] for row in payload['weeks'][0]['rows']})
        self.assertEqual(['Lowes'], payload['retailers'])

    def test_baseline_dates_follow_inspection_offsets_across_boundaries(self):
        for selected, previous in [('2026-10-20', '2026-10-19'),
                                   ('2026-09-21', '2026-09-20'),
                                   ('2026-10-01', '2026-09-30'),
                                   ('2026-01-01', '2025-12-31')]:
            with self.subTest(selected=selected), self.assertNumQueries(2):
                response = api.weekly(self.factory.get('/', {'date': selected, 'country': 'ALL'}))
            self.assertEqual(200, response.status_code)
            payload = json.loads(response.content)
            self.assertEqual({code: previous if code in ('SEA', 'SEDA') else selected
                              for code in calc.COUNTRIES}, payload['baseline_dates'])
            self.assertEqual('source_date', payload['basis'])
            self.assertEqual(selected, payload['baseline_dates']['SIEL'])

    def test_alert_api_one_query_saved_decision_only(self):
        self.refresh(self.end - timedelta(days=7))
        self.refresh(loader=lambda *_: check_for(400))
        with self.assertNumQueries(1):
            response = api.alerts(self.factory.get('/', {'date': '2026-09-21'}))
        payload = json.loads(response.content)
        self.assertEqual('2026-09-20', payload['snapshots'][0]['source_date'])
        self.assertEqual('VOLUME_HIGH', payload['snapshots'][0]['rows'][0]['alerts'][0]['status'])

    def test_stale_same_day_and_failed_snapshots_are_unavailable(self):
        now = timezone.now()
        day = timezone.localdate(timezone=tz(timedelta(hours=9)))
        Daily.objects.create(country='SIEL', inspection_date=day, source_date=day,
            rows=[sample()], digest='a', updated_at=now - timedelta(hours=2))
        payload = json.loads(api.alerts(self.factory.get('/', {'date': str(day)})).content)
        self.assertFalse(payload['snapshots'][0]['available'])

    def test_filters_and_invalid_input(self):
        self.refresh()
        for params in [{'country': 'INVALID'}, {'weeks': 13}, {'weeks': 0}, {'date': 'bad'}, {'product': 'DROP'}]:
            with self.subTest(params=params), self.assertNumQueries(0):
                self.assertEqual(400, api.weekly(self.factory.get('/', params)).status_code)
        response = api.weekly(self.factory.get('/', {'country': 'SEA', 'product': 'TV', 'date': '2026-09-20'}))
        self.assertTrue(all(not week['rows'] for week in json.loads(response.content)['weeks']))

    def test_unknown_snapshot_is_not_returned_as_normal(self):
        with self.assertNumQueries(1):
            payload = json.loads(api.alerts(self.factory.get('/', {'date': '2026-09-21'})).content)
        self.assertEqual([], payload['snapshots'])

    def test_model_and_migration_agree(self):
        call_command('makemigrations', 'dx_layer1', check=True, dry_run=True, verbosity=0)

    def test_automatic_refresh_current_countries_first_then_bounded_history(self):
        calls = []
        def refresh(country, start, end, **kwargs):
            calls.append((country, start, end))
            return {'updated': 0, 'errors': 0, 'busy': False}
        errors = automatic.refresh_automatic(date(2026, 9, 22), countries=['SEA', 'SEG'], refresh=refresh)
        self.assertEqual(0, errors)
        self.assertEqual(['SEA', 'SEG', 'SEA', 'SEG'], [c[0] for c in calls])
        self.assertEqual(date(2026, 9, 21), calls[0][2])
        self.assertEqual(date(2026, 9, 22), calls[1][2])
        self.assertEqual(13, (calls[2][2] - calls[2][1]).days)
        self.assertEqual(date(2026, 9, 18), calls[2][2])

    def test_automatic_skips_history_after_source_failure_or_busy_lease(self):
        for result in [{'updated': 0, 'errors': 1, 'busy': False}, {'updated': 0, 'errors': 0, 'busy': True}]:
            with patch.object(automatic, 'refresh_country', return_value=result) as refresh:
                automatic.refresh_automatic(date(2026, 9, 22), countries=['SEA'])
                self.assertEqual(1, refresh.call_count)

    def test_automatic_does_not_repeat_completed_history(self):
        last_due = date(2026, 9, 21)
        Daily.objects.bulk_create([Daily(country='SEA', source_date=last_due - timedelta(days=i),
            inspection_date=last_due - timedelta(days=i - 1), rows=[], digest='fixture', updated_at=timezone.now())
            for i in range(3, 112)])
        self.assertIsNone(automatic.history_range('SEA', last_due))
        Daily.objects.filter(source_date=date(2026, 9, 10)).update(refresh_error=True)
        self.assertEqual((date(2026, 9, 10), date(2026, 9, 10)), automatic.history_range('SEA', last_due))


class StatisticsReviewTests(TestCase):
    def setUp(self):
        from apps.dx.dx_layer1.models import RetailNormalReview
        from apps.dx.dx_layer1.common.retail_review_api import validate_context
        self.day = calc.current_volume_decision({**sample(retailer='Costco', product='REF', bsr=99),
            'date': '2026-10-14', 'state': 'complete', 'observation_state': 'observing'}, 'SEA')
        alerts = [{**alert, 'status': 'VOLUME_REVIEW'} for alert in self.day['alerts']]
        alerts.append({'metric': 'observation', 'status': 'VOLUME_REVIEW'})
        context = dict(version=1, date='2026-10-15', source_date='2026-10-14', country='SEA',
            product='REF', retailer='Costco', slot='daily', batch_id='b1',
            status='VOLUME_REVIEW', counts=[300,99,300,1], reasons=['BSR 99'],
            basis=json.dumps({'alerts': alerts}))
        self.record = RetailNormalReview.objects.create(fingerprint=validate_context(context),
            inspection_date='2026-10-15', context=context, active=True, revision=1,
            history=[{'action':'confirm', 'memo':'source page has 99', 'username':'reviewer',
                      'at':'2026-10-15T01:00:00Z'}])
        Weekly.objects.create(country='SEA', week_start=date(2026,10,12), updated_at=timezone.now(),
            rows=[{'product':'REF','retailer':'Costco','slot':'daily','daily':[self.day]}])

    def test_laundry_median_preserves_same_confirmed_count_and_audit_history(self):
        from apps.dx.dx_layer1.collection_statistics.reviews import attach_review, review_index
        original_history = list(self.record.history)
        for product in ('LDY', 'LDY_DRYER'):
            self.record.context = {**self.record.context, 'product': product}
            self.record.save(update_fields=['context'])
            row = {**self.day, 'product': product, 'observation_state': 'ready',
                   'baselines': {'bsr': {'value': 150, 'days': 28, 'rule': 'median_28d'}}}
            updated = calc.current_volume_decision(row, 'SEA')
            self.assertEqual('median_28d', updated['alerts'][0]['rule'])
            index = review_index(date(2026,10,12), date(2026,10,18))
            result = attach_review(updated, 'SEA', product, 'Costco', 'daily', index)
            self.assertEqual('confirm', result['metric_reviews']['bsr']['action'])
            self.assertEqual(['bsr'], result['review']['metrics'])
            changed = calc.current_volume_decision({**row, 'bsr': 98}, 'SEA')
            self.assertNotIn('review', attach_review(changed, 'SEA', product, 'Costco', 'daily', index))
            self.record.refresh_from_db()
            self.assertTrue(self.record.active)
            self.assertEqual(1, self.record.revision)
            self.assertEqual(original_history, self.record.history)

    def test_api_reads_current_confirmation_and_cancellation_without_refreshing_snapshots(self):
        def get_day():
            with self.assertNumQueries(2):
                response = api.weekly(RequestFactory().get('/', {'date':'2026-10-15', 'weeks':'1'}))
            self.assertEqual('private, no-store', response['Cache-Control'])
            return json.loads(response.content)['weeks'][0]['rows'][0]['daily'][0]
        result = get_day()
        self.assertEqual('confirm', result['review']['action'])
        self.assertEqual('source page has 99', result['review']['memo'])
        self.assertEqual('2026-10-15', result['review']['inspection_date'])
        self.assertEqual(99, result['bsr'])
        self.assertEqual('VOLUME_LOW', result['alerts'][0]['status'])
        self.record.active = False
        self.record.history.append({'action':'cancel', 'memo':'recheck', 'at':'2026-10-15T02:00:00Z'})
        self.record.save()
        self.assertNotIn('review', get_day())
        self.record.history.append({'action':'reject', 'memo':'missing', 'at':'2026-10-15T03:00:00Z'})
        self.record.save()
        self.assertEqual('reject', get_day()['review']['action'])

    def test_changed_scope_counts_or_rules_do_not_reuse_confirmation(self):
        from apps.dx.dx_layer1.collection_statistics.reviews import attach_review, review_index
        index = review_index(date(2026,10,12), date(2026,10,18))
        def attach(day=None, **scope):
            return attach_review(day or self.day, scope.get('country','SEA'), scope.get('product','REF'),
                                 scope.get('retailer','Costco'), scope.get('slot','daily'), index)
        for field, value in [('country','SEG'), ('product','LDY'), ('retailer','Other'), ('slot','evening')]:
            self.assertNotIn('review', attach(**{field:value}), field)
        for field, value in [('date','2026-10-15'), ('batch_id','new'), ('main',301), ('bsr',98),
                             ('total',301), ('state','pending'), ('base_status','ERROR'), ('batch_count',2)]:
            self.assertNotIn('review', attach({**self.day,field:value}), field)
        self.assertNotIn('review', attach({**self.day, 'alerts':[{**self.day['alerts'][0],'baseline':101}]}))
        self.assertNotIn('review', attach({**self.day, 'alerts':self.day['alerts'] + [
            {'metric':'main','status':'VOLUME_LOW','baseline':500,'actual':300}]}))

    def test_live_counts_preserve_matching_review_but_not_changed_batches(self):
        from apps.dx.dx_layer1.collection_statistics import live
        check = check_for(300, bsr_count=99, retailer='Costco', batch_count=1)
        check['categories'][0]['name'] = 'REF'
        with patch.object(live, 'load_current_check', return_value=check):
            row = live.current_snapshot('SEA', date(2026,10,15))['rows'][0]
            self.assertEqual('confirm', row['review']['action'])
            check['categories'][0]['retailers'][0]['batch_count'] = 2
            row = live.current_snapshot('SEA', date(2026,10,15))['rows'][0]
            self.assertNotIn('review', row)
        self.record.refresh_from_db()
        self.assertEqual(1, self.record.revision)


class LiveCollectionTests(TestCase):
    def test_initial_bsr_can_use_old_raw_summaries_before_policy_rebuild(self):
        for offset in range(5):
            day = date(2026, 11, 1) + timedelta(days=offset)
            Daily.objects.create(country='SEM', inspection_date=day, source_date=day,
                rows=[sample(product='LDY_DRYER', retailer='Liverpool', bsr=100)],
                digest='raw', updated_at=timezone.now())
        check = check_for(300, retailer='Liverpool', bsr_count=99)
        check['categories'][0]['name'] = 'LDY_DRYER'
        with patch.object(self.live, 'load_current_check', return_value=check):
            row = self.live.current_snapshot('SEM', date(2027, 1, 10))['rows'][0]
        self.assertEqual('ready', row['observation_state'])
        self.assertEqual(100, row['rules']['bsr']['baseline'])
        self.assertTrue(any(a['metric'] == 'bsr' for a in row['alerts']))

    def setUp(self):
        from apps.dx.dx_layer1.collection_statistics import live
        self.live = live
        self.day = date(2026, 10, 23)
        self.source = date(2026, 10, 22)
        self.factory = RequestFactory()
        for offset in range(1, 29):
            source = self.source - timedelta(days=offset)
            Daily.objects.create(country='SEA', inspection_date=source + timedelta(days=1),
                source_date=source, rows=[sample(196, product='LDY', source_date=str(source))],
                digest='history', updated_at=timezone.now())

    def check(self, main, bsr, total=None, **extra):
        check = check_for(main, bsr_count=bsr, count=main if total is None else total, **extra)
        check['categories'][0]['name'] = 'LDY'
        return check

    def read(self, check):
        with patch.object(self.live, 'load_current_check', return_value=check) as loader:
            with self.assertNumQueries(3):
                snapshot = self.live.current_snapshot('SEA', self.day)
            loader.assert_called_once_with('SEA', self.day)
        return snapshot['rows'][0]

    def test_zero_recollection_and_deletion_use_same_prior_reference_without_writes(self):
        stale = Daily.objects.create(country='SEA', inspection_date=self.day, source_date=self.source,
            rows=[sample(0, product='LDY', bsr=0)], digest='stale', updated_at=timezone.now())
        for main, bsr, total, expected in [(0, 0, 0, 'missing'), (199, 100, 204, 'ready'),
                                         (100, 50, 105, 'ready'), (0, 0, 0, 'missing')]:
            row = self.read(self.check(main, bsr, total))
            self.assertEqual((main, bsr, total), tuple(row[k] for k in ('main','bsr','total')))
            self.assertEqual((196, 100), tuple(row['rules'][k]['baseline'] for k in ('main','bsr')))
            self.assertEqual((28, 28), tuple(row['rules'][k]['days'] for k in ('main','bsr')))
            self.assertEqual(expected, row['bsr_comparison_state'])
            if main == 199:
                self.assertEqual([], row['alerts'])
            if main == 100:
                self.assertEqual({'main','bsr'}, {a['metric'] for a in row['alerts'] if a['status'] == 'VOLUME_LOW'})
        stale.refresh_from_db()
        self.assertEqual(0, stale.rows[0]['main'])
        self.assertEqual(29, Daily.objects.count())

    def test_target_future_other_product_and_country_never_enter_history(self):
        for country, source, rows in [
            ('SEA', self.source, [sample(9999, product='LDY', bsr=9999)]),
            ('SEA', self.source + timedelta(days=1), [sample(9999, product='LDY', bsr=9999)]),
            ('SEG', self.source - timedelta(days=1), [sample(9999, product='LDY', bsr=9999)]),
        ]:
            Daily.objects.create(country=country, inspection_date=source + timedelta(days=1),
                source_date=source, rows=rows, digest='other', updated_at=timezone.now())
        row = self.read(self.check(199, 100, 204))
        self.assertEqual(196, row['rules']['main']['baseline'])
        self.assertEqual(100, row['rules']['bsr']['baseline'])

    def test_pending_keeps_reference_but_never_releases_verification(self):
        row = self.read(self.check(199, 100, status='COLLECTING', collection_phase='collecting'))
        self.assertEqual('pending', row['state'])
        self.assertEqual('waiting', row['verification_state'])
        self.assertEqual(100, row['rules']['bsr']['baseline'])
        self.assertEqual([], row['alerts'])

    def test_missing_history_is_unknown_not_automatic_normal(self):
        Daily.objects.all().delete()
        row = self.read(self.check(199, 100))
        self.assertEqual('unknown', row['observation_state'])
        self.assertEqual({}, row['rules'])
        row = self.read(self.check(99, 100))
        self.assertEqual('unknown', row['observation_state'])
        self.assertEqual('main_lt_bsr', row['alerts'][0]['rule'])
        self.assertEqual('VOLUME_LOW', row['alerts'][0]['status'])

    def test_api_validates_scope_and_source_failures_do_not_become_zero(self):
        with patch.object(self.live, 'load_current_check', side_effect=RuntimeError('offline')) as loader, \
                patch.object(self.live.logger, 'warning'):
            for country in ('ALL', 'invalid', ''):
                self.assertEqual(400, self.live.current(self.factory.get('/', {'country':country})).status_code)
            loader.assert_not_called()
            response = self.live.current(self.factory.get('/', {'country':'SEA', 'date':str(self.day)}))
            self.assertEqual(503, response.status_code)
            self.assertNotIn('snapshots', json.loads(response.content))
            self.assertEqual('private, no-store', response['Cache-Control'])

    def test_live_source_loader_uses_existing_country_date_policy_and_readonly_transaction(self):
        statements, calls = [], []
        cursor = SimpleNamespace(execute=lambda sql: statements.append(sql))
        @contextmanager
        def connection():
            yield None, cursor
        def stats(_cursor, inspection, now):
            calls.append((inspection, now))
            return {'check':self.check(199, 100)}
        with patch.object(self.live, 'dx_connection', connection), \
                patch.object(self.live.importlib, 'import_module', return_value=SimpleNamespace(get_layer1_stats=stats)), \
                patch.object(self.live, 'add_batch_counts'):
            for country in ('SEA','SIEL','SEG'):
                self.live.load_current_check(country, self.day)
        self.assertTrue(all(call[0] == self.day for call in calls))
        self.assertIsNone(calls[0][1].tzinfo)
        self.assertTrue(all(call[1].utcoffset() == timedelta(hours=9) for call in calls[1:]))
        self.assertEqual(3, sum('READ ONLY' in sql for sql in statements))


if __name__ == '__main__':
    raise SystemExit(bool(DiscoverRunner(verbosity=1).run_tests(['__main__'])))
