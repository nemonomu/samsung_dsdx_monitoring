from datetime import date
from unittest import TestCase
from unittest.mock import patch
from types import ModuleType, SimpleNamespace
import json

from apps.dx.dx_layer1.collection_statistics.instance_verdict import apply_instance_verdict
from apps.dx.dx_layer1.collection_statistics.volume_review_api import inspect
from apps.dx.dx_layer1.collection_statistics.reviews import alert_basis, legacy_review_basis, matching_reviews


class InstanceVerdictTests(TestCase):
    def row(self, main=300, bsr=100, expired=False, rules=None):
        return {'country': 'SEA', 'product': 'TV', 'retailer': 'Amazon', 'slot': 'daily',
                'date': '2026-12-03', 'main': main, 'bsr': bsr, 'total': main,
                'collected_count': main, 'batch_id': 'batch', 'state': 'pending',
                'complete': False, 'base_status': 'COLLECTING', 'instance_deadline_passed': expired,
                'observation_state': 'ready' if rules else 'unknown', 'rules': rules or {}, 'alerts': []}

    def test_fallback_before_and_after_stop_without_receipt(self):
        self.assertEqual('complete', apply_instance_verdict(self.row(), 'SEA')['state'])
        pending = apply_instance_verdict(self.row(main=200), 'SEA')
        self.assertEqual('pending', pending['state'])
        alert = apply_instance_verdict(self.row(main=200, expired=True), 'SEA')
        self.assertEqual(('complete', True), (alert['state'], alert['complete']))
        self.assertEqual([{'metric': 'main', 'actual': 200, 'status': 'VOLUME_LOW',
                           'reason': 'MAIN 기준 300건 / 수집 200건'}], alert['alerts'])

    def test_prior_history_and_fixed_bsr_are_used(self):
        rules = {'main': {'baseline': 200, 'days': 7, 'rule': 'median_28d',
                          'low_percent': 30, 'review_percent': 15, 'high_percent': 30},
                 'bsr': {'baseline': 80, 'days': 7, 'rule': 'median_28d', 'low_percent': 20}}
        self.assertEqual('complete', apply_instance_verdict(self.row(200, 80, rules=rules), 'SEA')['state'])
        failed = apply_instance_verdict(self.row(160, 80, True, rules), 'SEA')
        self.assertEqual([{'metric': 'main', 'baseline': 200, 'actual': 160,
                           'rule': 'median_28d', 'exact': False, 'status': 'VOLUME_LOW',
                           'reason': 'MAIN 과거 중앙값 200개 / 수집 160개 / 15% 이상 감소 / 확인 필요'}], failed['alerts'])

    def test_missing_counts_and_non_target_are_untouched(self):
        row = self.row(main=None, expired=True)
        self.assertEqual(row, apply_instance_verdict(row, 'SEA'))
        row = self.row(expired=True)
        del row['instance_deadline_passed']
        self.assertEqual(row, apply_instance_verdict(row, 'SEA'))
        row = self.row(main=200, expired=True)
        self.assertEqual('complete', apply_instance_verdict(row, 'TSE')['state'])

    def test_metric_review_sees_same_deadline_alert(self):
        row = apply_instance_verdict(self.row(main=200, expired=True), 'SEA')
        live = ModuleType('apps.dx.dx_layer1.collection_statistics.live')
        live.current_snapshot = lambda *_: {'rows': [row]}
        with patch.dict('sys.modules', {'apps.dx.dx_layer1.collection_statistics.live': live}):
            context, reviewed = inspect({'country': 'SEA', 'product': 'TV', 'retailer': 'Amazon',
                                         'slot': 'daily', 'source_date': '2026-12-03', 'metric': 'main'})
        self.assertEqual(date(2026, 12, 4).isoformat(), context['date'])
        self.assertEqual(row['alerts'], reviewed['alerts'])
        self.assertIn('200', context['basis'])

    def test_existing_metric_confirmation_requires_identical_counts_and_alert_basis(self):
        row = apply_instance_verdict(self.row(main=200, expired=True), 'SEA')
        basis = alert_basis(row['alerts'])
        context = {'version': 2, 'metric': 'main', 'date': '2026-12-04',
                   'counts': [200, 100, 200, 0], 'basis': json.dumps({'alerts': basis})}
        record = SimpleNamespace(context=context, active=True, history=[{'action': 'confirm', 'at': '2026-12-04'}], pk=1)
        key = ('SEA', 'TV', 'Amazon', 'daily', '2026-12-03', 'batch')
        self.assertIn('main', matching_reviews(row, 'SEA', 'TV', 'Amazon', 'daily', {key: [record]}))
        changed = apply_instance_verdict(self.row(main=199, expired=True), 'SEA')
        self.assertEqual({}, matching_reviews(changed, 'SEA', 'TV', 'Amazon', 'daily', {key: [record]}))

    def test_v1_confirmation_survives_only_deadline_status_change(self):
        rules = {'main': {'baseline': 300, 'days': 7, 'rule': 'median_28d',
                          'low_percent': 30, 'review_percent': 15, 'high_percent': 30},
                 'bsr': {'baseline': 100, 'days': 0, 'rule': 'fixed_100'}}
        row = apply_instance_verdict(self.row(main=250, expired=True, rules=rules), 'SEA')
        old_alert = {**row['alerts'][0], 'status': 'VOLUME_REVIEW'}
        context = {'version': 1, 'date': '2026-12-04', 'counts': [250, 100, 250, 1],
                   'basis': json.dumps({'alerts': [old_alert]})}
        record = SimpleNamespace(context=context, active=True, history=[{'action': 'confirm', 'at': '1'}], pk=1)
        row['batch_count'] = 1
        key = ('SEA', 'TV', 'Amazon', 'daily', '2026-12-03', 'batch')
        def match(current):
            return matching_reviews(current, 'SEA', 'TV', 'Amazon', 'daily', {key: [record]})
        self.assertIn('main', match(row))
        for field, value in [('main', 249), ('batch_id', 'other'), ('batch_count', 2),
                             ('instance_deadline_passed', False)]:
            self.assertEqual({}, match({**row, field: value}), field)
        changed = {**row, 'alerts': [{**row['alerts'][0], 'baseline': 301}]}
        self.assertEqual({}, match(changed))
        changed = {**row, 'alerts': [{**row['alerts'][0], 'reason': 'changed threshold'}]}
        self.assertEqual({}, match(changed))

    def test_sem_confirmation_matches_same_counts_in_historical_view(self):
        cases = [
            ('REF', [98, 100, 98, 1], ['main', None, None, 'main_lt_bsr', False, 'VOLUME_LOW'],
             dict(metric='main', baseline=100, actual=98, rule='main_lt_bsr', status='VOLUME_LOW')),
            ('LDY_DRYER', [16, 16, 16, 1], ['main', 19, 16, 'median_28d', False, 'VOLUME_LOW'],
             dict(metric='main', baseline=19, actual=16, rule='median_28d', status='VOLUME_REVIEW')),
        ]
        for product, counts, basis, alert in cases:
            with self.subTest(product=product):
                day = dict(self.row(), date='2026-12-23', product=product, state='complete',
                           retailer='Coppel', main=counts[0], bsr=counts[1], total=counts[2],
                           batch_count=1, alerts=[alert])
                context = dict(version=2, metric='main', date=day['date'], counts=counts,
                               basis=json.dumps({'alerts': [basis]}))
                record = SimpleNamespace(context=context, active=True,
                                         history=[dict(action='confirm', at='1')], pk=1)
                index = {('SEM', product, 'Coppel', 'daily', day['date'], 'batch'): [record]}
                def match(row):
                    return matching_reviews(row, 'SEM', product, 'Coppel', 'daily', index)

                self.assertIn('main', match(day))
                self.assertEqual({}, match({**day, 'batch_id': 'other'}))
                self.assertEqual({}, match({**day, 'main': day['main'] + 1}))
                self.assertEqual({}, match({**day, 'alerts': [{**alert, 'baseline': alert['baseline'] + 1}]}))

    def test_costco_bsr_retirement_remains_supported_after_deadline(self):
        context = {'version': 1, 'country': 'SEA', 'retailer': 'Costco', 'product': 'LDY'}
        old = [{'metric': 'main', 'baseline': 72, 'actual': 67, 'rule': 'main_lt_bsr',
                'status': 'VOLUME_LOW', 'reason': 'MAIN mismatch'},
               {'metric': 'bsr', 'baseline': 100, 'actual': 72, 'rule': 'fixed_100',
                'exact': True, 'status': 'VOLUME_LOW', 'reason': 'old BSR policy'}]
        current = [old[0], {'metric': 'bsr', 'baseline': 50, 'actual': 72, 'rule': 'median_28d',
                            'status': 'VOLUME_LOW', 'reason': 'new BSR policy'}]
        def match(new):
            return legacy_review_basis(context, alert_basis(old), alert_basis(new), confirmed=True,
                                       deadline=True, previous_alerts=old, current_alerts=new)
        self.assertCountEqual(alert_basis(current), match(current))
        changed = [{**current[0], 'reason': 'changed MAIN threshold'}, current[1]]
        self.assertEqual([entry for entry in alert_basis(current) if entry[0] == 'bsr'], match(changed))
