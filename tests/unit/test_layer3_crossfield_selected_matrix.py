"""Cross-field selected-rule parity on independent synthetic cases; no DB or format checks."""
import random
import unittest

from apps.dx.dx_layer3.cross_field import (
    sea_services, seuk_services, seib_services, siel_services,
    seg_services, seda_rules, tse_services, sem_tv_rules,
)


class CrossfieldSelectedMatrixTests(unittest.TestCase):
    def test_selected_rule_keeps_full_evaluation_membership(self):
        from unittest.mock import patch
        guard = patch.object(tse_services, 'parse_tse_savings', side_effect=AssertionError('금지된 형식 경로'))
        guard.start()
        self.addCleanup(guard.stop)
        for module, name in ((sea_services, '_recommendation_valid'), (seda_rules, 'recommendation_valid')):
            guard = patch.object(module, name, return_value=True)
            guard.start()
            self.addCleanup(guard.stop)
        original_sea_savings = sea_services.parse_sea_savings
        guard = patch.object(sea_services, 'parse_sea_savings',
                             side_effect=lambda value, retailer: None if retailer == 'HomeDepot'
                             else original_sea_savings(value, retailer))
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(siel_services, 'parse_siel_savings_rate', return_value=None)
        guard.start()
        self.addCleanup(guard.stop)
        evaluators = (
            ('SEA', lambda row, key: sea_services.evaluate_sea_row(row, 'sea_ref') if key is None
             else sea_services._evaluate_sea_selected(row, 'sea_ref', key), sea_services.SEA_RULE_SPECS,
             ('Bestbuy', 'Lowes', 'Costco', 'HomeDepot'), '$'),
            ('SEUK', seuk_services.evaluate_seuk_row, seuk_services.RULES, ('Amazon', 'Currys'), '£'),
            ('SEIB', seib_services.evaluate_seib_row, seib_services.RULES, ('Amazon',), ''),
            ('SEIB ECI', seib_services.evaluate_eci_row, seib_services.rule_definitions('ECI'), ('ECI',), ''),
            ('SIEL', siel_services.evaluate_siel_row, siel_services.SIEL_RULE_SPECS, ('Amazon', 'Flipkart', 'Jiomart'), '₹'),
            ('SEG', lambda row, key: seg_services.evaluate_seg_row(row, 'seg_tv', key), seg_services.SEG_RULE_SPECS,
             ('Amazon', 'OTTO', 'Expert', 'Mediamarkt'), ''),
            ('SEDA', seda_rules.evaluate_seda_row, seda_rules.SEDA_RULE_SPECS, ('Magalu', 'Casas Bahia'), ''),
            ('TSE', tse_services.evaluate_tse_row, tse_services.TSE_RULE_SPECS, ('Power Buy', 'Lotus'), ''),
        )
        rng = random.Random(61203)
        ratings = (None, '0', '1', '3.5', '5')
        counts = (None, '0', '1', '2', '10')
        price_cases = ((None, None, None), ('80', '100', '20'), ('120', '100', '0'),
                       ('100', '100', None), ('80', None, '20'), (None, '100', '20'))
        examined = 0
        positive = {}
        for country, evaluate, rules, retailers, currency in evaluators:
            positive[country] = set()
            for _ in range(120):
                final, original, saving = rng.choice(price_cases)
                money = lambda value: currency + value if value is not None else None
                row = {
                    'account_name': rng.choice(retailers), 'page_type': rng.choice(('MAIN', 'BSR', None)),
                    'star_rating': None if country in ('SIEL', 'SEG') else rng.choice(ratings), 'count_of_reviews': rng.choice(counts),
                    'count_of_star_ratings': rng.choice(counts), 'final_sku_price': money(final),
                    'original_sku_price': money(original), 'savings': None if country in ('TSE', 'SIEL', 'SEIB') else money(saving),
                    'main_rank': rng.choice(counts), 'bsr_rank': rng.choice(counts),
                    'detailed_review_content': rng.choice((None, '', 'review1 - synthetic')),
                }
                full = evaluate(row, None)
                positive[country].update(full)
                for key in rules:
                    if ((country == 'TSE' and key == 'savings_format')
                            or (country in ('SEA', 'SEDA') and key == 'recommendation_intent')
                            or (country in ('SIEL', 'SEG') and key == 'rating_range')
                            or (country == 'SIEL' and key in ('savings_rate_match', 'jiomart_savings_rate_match'))
                            or (country == 'SEIB' and key == 'savings_rate_match')):
                        continue
                    self.assertEqual(key in evaluate(row, key), key in full,
                                     (country, key, row, full))
                    examined += 1
        self.assertGreater(examined, 5000)
        for country, triggered in positive.items():
            self.assertTrue(triggered, country)

    def test_sem_tv_selected_verdict_matches_full(self):
        checks = {field: lambda value: True for field in (
            'final_sku_price', 'original_sku_price', 'savings', 'star_rating',
            'count_of_star_ratings', 'count_of_reviews', 'main_rank', 'bsr_rank',
        )}
        cases = (
            {'final_sku_price': '$80', 'original_sku_price': '$100', 'savings': '$20'},
            {'final_sku_price': '$120', 'original_sku_price': '$100', 'savings': '$0'},
            {'final_sku_price': None, 'original_sku_price': '$100', 'savings': '$20'},
            {'final_sku_price': '$80', 'original_sku_price': '$100', 'savings': '$19'},
        )
        from unittest.mock import patch
        guard = patch.object(sem_tv_rules, 'sams_club_price_match', side_effect=AssertionError('금지된 형식 경로'))
        guard.start()
        self.addCleanup(guard.stop)
        for retailer in ('Walmart',):
            for case in cases:
                row = {**case, 'star_rating': '4.5', 'count_of_star_ratings': '5',
                       'count_of_reviews': '2', 'main_rank': '1'}
                full = sem_tv_rules.evaluate(row, retailer, checks)
                for key in sem_tv_rules.RULE_KEYS:
                    self.assertEqual(sem_tv_rules.evaluate(row, retailer, checks, key),
                                     {key: full[key]} if key in full else {}, (retailer, key, row))

class CrossfieldDetailParityTests(unittest.TestCase):
    def test_history_detail_matches_before_and_after_optimization(self):
        from datetime import date
        from unittest.mock import patch
        import os
        from tests.unit.support import ScriptedCursor
        from tests.unit import test_layer3_sea_crossfield as sea
        from tests.unit import test_layer3_siel_crossfield as siel
        from tests.unit import test_layer3_tse_crossfield as tse
        from tests.unit import test_layer3_seg_crossfield as seg
        guard = patch.object(tse.tse_services, 'parse_tse_savings', side_effect=AssertionError('금지된 형식 경로'))
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(siel.siel_services, 'parse_siel_savings_rate', return_value=None)
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(sea.sea_services, '_recommendation_valid', return_value=True)
        guard.start()
        self.addCleanup(guard.stop)

        def sea_detail():
            rows = [sea._bestbuy_row(
                id=i, product='LDY', item='SYNTHETIC',
                crawl_strdatetime=f'2026-09-{i:02d} 18:00:00',
                count_of_reviews='4', count_of_star_ratings='4',
                detailed_review_content=' ||| '.join(f'review{n} - text' for n in range(1, count + 1)))
                for i, count in enumerate((4, 3, 3, 3), 9)]
            cursor = ScriptedCursor([{'fetchall': [sea._rule(7, 'review_body_count', retailer='Bestbuy', product_line='sea_ldy')]},
                                     {'fetchall': rows}, {'fetchall': []}, {'fetchall': []}])
            return sea.sea_services.get_sea_cross_field_rule_detail(cursor, date(2026, 9, 13), 'sea_ldy', 7, 4)

        def regional_detail(module, product, factory):
            rows = [factory(id=i, crawl_datetime=f'2026-09-{i:02d} 08:00:00',
                            final_sku_price='900', original_sku_price='1000',
                            savings=None, star_rating=None) for i in range(10, 14)]
            rows[-1]['final_sku_price'] = '1000'
            rule = (module._rule(7, 'final_original_price', 'Flipkart') if module is siel
                    else module._rule(7, 'final_original_price'))
            cursor = ScriptedCursor([{'fetchall': [rule]}, {'fetchall': rows}, {'fetchall': []}, {'fetchall': []}])
            svc = getattr(module, product.split('_')[0] + '_services')
            return getattr(svc, 'get_' + product.split('_')[0] + '_cross_field_rule_detail')(
                cursor, date(2026, 9, 13), product, 7, 4)

        def seg_detail():
            fixture = seg.SegReviewHistoryTests()
            rows = [fixture.row(i, f'2026-09-{i:02d}', 20, star_rating=None) for i in range(6, 10)]
            rows[-1]['original_sku_price'] = '0'
            return fixture.result('final_original_price', rows, detail=True, days=4)[0]

        scenarios = (
            ('SEA', sea_detail),
            ('SIEL', lambda: regional_detail(siel, 'siel_tv', siel._flipkart_row)),
            ('TSE', lambda: regional_detail(tse, 'tse_tv', tse._valid_row)),
            ('SEG', seg_detail),
        )
        for country, run in scenarios:
            with self.subTest(country=country):
                with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
                    baseline = run()
                with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'}):
                    optimized = run()
                self.assertEqual(baseline, optimized)
                self.assertEqual(baseline['total_anomalies'], 1)
                self.assertGreater(len(baseline['anomalies']), 1)

    def test_seib_detail_matches_with_normal_and_anomalous_rows(self):
        import os
        from datetime import date
        from unittest.mock import patch
        from tests.unit.test_layer3_seib_lowes_crossfield import seib_row
        class Cursor:
            def execute(self, query, params=None):
                self.query = query
            def fetchall(self):
                if 'FROM public.monitoring_validation_rules' in self.query:
                    return [(i, 'seib_tv_' + key, key, 'MediaMarkt')
                            for i, key in enumerate(seib_services.RULES, 1) if key != 'savings_rate_match']
                if 'SELECT source.*' in self.query:
                    return [dict(seib_row(savings=None), id=1, item='SYNTHETIC', account_name='MediaMarkt',
                                 crawl_datetime='2026-10-18T21:37:34-04:00'),
                            dict(seib_row(savings=None, final_sku_price='2.800,00 €'), id=2, item='SYNTHETIC', account_name='MediaMarkt',
                                 crawl_datetime='2026-10-19T21:37:34-04:00')]
                return []
        with patch.object(seib_services, 'exclude_page_absent_records',
                          side_effect=lambda _, __, rows, **kwargs: (rows, [])):
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '0'}):
                before = seib_services.get_seib_cross_field_rule_detail(Cursor(), date(2026, 10, 19), 'seib_tv', 3, 2)
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': '1'}):
                after = seib_services.get_seib_cross_field_rule_detail(Cursor(), date(2026, 10, 19), 'seib_tv', 3, 2)
        self.assertEqual(before, after)
        self.assertEqual(before['total_findings'], 1)
        self.assertEqual([row['row_role'] for row in before['anomalies']], ['comparison_history', 'target'])


    def test_seuk_detail_matches_with_normal_and_anomalous_rows(self):
        import copy
        import os
        from datetime import date, timedelta
        from unittest.mock import Mock, patch
        inspection = date(2026, 11, 30)
        source = seuk_services.SEUK_SOURCE_CONFIG['seuk_ref']
        source_day = date.fromisoformat(seuk_services.resolve_monitoring_date(
            inspection, 'SEUK', source['source_key'])['source_date'])
        definitions = seuk_services.rule_definitions('Currys')
        def rule(number, key):
            name, field1, field2, desc, fields = definitions[key]
            return dict(rule_id=number, rule_key=key, detail_code='seuk_ref_' + key,
                        validation_type=key, detail_name=name, guide_name=name,
                        guide_description=desc, error_message=desc, field1=field1,
                        field2=field2, select_fields=fields, retailers=['Currys'])
        rules = [rule(1, 'final_original_price'), rule(2, 'savings_missing')]
        rows = [dict(id=i, item='SYNTHETIC', account_name='Currys',
                     crawl_datetime=str(source_day - timedelta(days=1-i)),
                     final_sku_price=final, original_sku_price='£100', savings='£0',
                     star_rating='4', count_of_reviews='2', count_of_star_ratings='2')
                for i, final in ((0, '£80'), (1, '£120'))]
        def run(flag):
            cursor = Mock()
            cursor.fetchall.return_value = []
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': flag}), \
                    patch.object(seuk_services, 'load_active_rules', side_effect=lambda *args: copy.deepcopy(rules)), \
                    patch.object(seuk_services, '_load_rows', side_effect=lambda *args: copy.deepcopy(rows)), \
                    patch.object(seuk_services, 'exclude_page_absent_records', side_effect=lambda _, __, rs, **kwargs: (rs, [])):
                return seuk_services.get_seuk_cross_field_rule_detail(cursor, inspection, 'seuk_ref', 1, 2)
        before, after = run('0'), run('1')
        self.assertEqual(before, after)
        self.assertEqual(before['total_findings'], 1)
        self.assertEqual([row['row_role'] for row in before['anomalies']], ['comparison_history', 'target'])


    def test_sem_detail_matches_with_normal_and_anomalous_rows(self):
        import os
        from datetime import date
        from unittest.mock import patch
        from apps.dx.dx_layer3.cross_field import sem_services
        current = dict(id=10, country='SEM', account_name='Walmart', item='SYNTHETIC',
                       crawl_datetime='2026-11-28T18:00:00-06:00', batch_id='SYNTHETIC-BATCH',
                       original_sku_price='$3,490.00', final_sku_price='$3,090.00', savings='$399.99',
                       star_rating='4.6', count_of_reviews='28', count_of_star_ratings='91', main_rank='8')
        old = {**current, 'id': 9, 'crawl_datetime': '2026-11-27 09:30:00', 'savings': '$400.00'}
        checks = {field: lambda value: True for field in ('final_sku_price', 'original_sku_price', 'savings',
                  'star_rating', 'count_of_star_ratings', 'count_of_reviews', 'main_rank', 'bsr_rank')}
        def latest(_cursor, day, source, retailer='Liverpool'):
            return ([dict(current)] if retailer == 'Walmart' else []), sem_services._mapping(day, source)
        def run(flag):
            with patch.dict(os.environ, {'DX_PHASE2_OPTIMIZATIONS': flag}), \
                    patch.object(sem_tv_rules, 'sams_club_price_match', side_effect=AssertionError('금지된 형식 경로')), \
                    patch.object(sem_services, '_coppel_price_rules', side_effect=AssertionError('금지된 형식 경로')), \
                    patch.object(sem_services, '_homedepot_price_rules', side_effect=AssertionError('금지된 형식 경로')), \
                    patch.object(sem_services, '_format_checks', return_value=checks), \
                    patch.object(sem_services, '_latest_rows', side_effect=latest), \
                    patch.object(sem_services, 'exclude_page_absent_records', side_effect=lambda *args, **kw: (args[2], [])), \
                    patch.object(sem_services, '_history_rows', return_value=[dict(old)]), \
                    patch.object(sem_services, '_registered_tv_rules', return_value={'mx_tv_savings_amount_match': 123}), \
                    patch.object(sem_services, '_normal_corrections', return_value={}):
                return sem_services.get_sem_cross_field_rule_detail(None, date(2026, 11, 28), 'sem_tv',
                                                                     'sem_tv:mx_tv_savings_amount_match', 3)
        before, after = run('0'), run('1')
        self.assertEqual(before, after)
        self.assertEqual(before['total_anomalies'], 1)
        self.assertEqual([row['row_role'] for row in before['anomalies']], ['comparison_history', 'target'])


if __name__ == '__main__':
    unittest.main()
