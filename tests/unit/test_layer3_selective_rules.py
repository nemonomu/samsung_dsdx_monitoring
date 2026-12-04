import unittest
import random
from apps.common import bestbuy_dryer_crossfield
from apps.dx.dx_layer3.cross_field import seuk_services, seib_services, tse_services, sea_services, siel_services, seg_services, seda_rules, sem_services, sem_tv_rules

class SelectiveRuleTests(unittest.TestCase):
    def test_selected_rules_match_full_evaluation_with_preconditions(self):
        rows=[
            {'account_name':'Amazon', 'star_rating':'4', 'count_of_reviews':'3', 'count_of_star_ratings':'2', 'final_sku_price':'£80', 'original_sku_price':'£100', 'savings':'£10'},
            {'account_name':'Currys', 'star_rating':'0', 'count_of_reviews':'2', 'count_of_star_ratings':'0', 'final_sku_price':None, 'original_sku_price':'£100', 'savings':'£10'},
            {'account_name':'Argos', 'star_rating':'4', 'count_of_reviews':'2', 'count_of_star_ratings':'2', 'final_sku_price':'£120', 'original_sku_price':'£100', 'savings':'10%'},
            {'account_name':'ECI', 'star_rating':'4', 'count_of_reviews':'2', 'count_of_star_ratings':'0', 'final_sku_price':'80', 'original_sku_price':'100', 'savings':'10%'},
            {'account_name':'Amazon', 'star_rating':'4', 'count_of_reviews':'2', 'count_of_star_ratings':'0', 'final_sku_price':'80', 'original_sku_price':'100', 'savings':'10%'},
        ]
        evaluators=[(seuk_services.evaluate_seuk_row, seuk_services.RULES),
                    (seib_services.evaluate_seib_row, seib_services.RULES),
                    (seib_services.evaluate_eci_row, seib_services.rule_definitions('ECI')),
                    (tse_services.evaluate_tse_row, tse_services.TSE_RULE_SPECS)]
        for evaluator, rules in evaluators:
            for row in rows:
                full=evaluator(row)
                for key in rules:
                    with self.subTest(evaluator=evaluator.__name__, key=key, retailer=row['account_name']):
                        self.assertEqual(key in evaluator(row, key), key in full)

    def test_sea_independent_rule_subset_matches_full(self):
        for retailer in ('Bestbuy', 'Lowes', 'HomeDepot', 'Costco', 'Other'):
            for page in ('MAIN', 'BSR', None):
                for rating, reviews, stars in [('0', '0', '0'), ('4', '3', '2'), (None, '0', '1')]:
                    row={'account_name':retailer,'page_type':page,'star_rating':rating,
                         'count_of_reviews':reviews,'count_of_star_ratings':stars,
                         'final_sku_price':'$80','original_sku_price':'$100','savings':'$20'}
                    full=sea_services.evaluate_sea_row(row, 'sea_ref')
                    for key in sea_services.SEA_RULE_SPECS:
                        with self.subTest(retailer=retailer, page=page, key=key):
                            self.assertEqual(key in sea_services._evaluate_sea_selected(row,'sea_ref',key), key in full)

    def test_siel_selected_rule_matches_full(self):
        for retailer in ('Amazon', 'Flipkart', 'Jiomart'):
            for rating, reviews, stars in [('0', '0', '0'), ('4', '3', '2'), (None, '0', '1')]:
                row={'account_name':retailer,'page_type':'MAIN','star_rating':rating,
                     'count_of_reviews':reviews,'count_of_star_ratings':stars,
                     'final_sku_price':'₹80','original_sku_price':'₹100','savings':'20%'}
                full=siel_services.evaluate_siel_row(row)
                for key in siel_services.SIEL_RULE_SPECS:
                    with self.subTest(retailer=retailer, key=key):
                        self.assertEqual(key in siel_services.evaluate_siel_row(row,key),key in full)

    def test_seg_selected_rule_matches_full(self):
        for retailer in ('Amazon', 'OTTO', 'Expert', 'Mediamarkt'):
            for rating, reviews, stars in [('0', '0', '0'), ('4', '3', '2'), (None, '0', '1')]:
                row={'account_name':retailer,'page_type':'MAIN','star_rating':rating,
                     'count_of_reviews':reviews,'count_of_star_ratings':stars,
                     'final_sku_price':'80','original_sku_price':'100','savings':'20'}
                full=seg_services.evaluate_seg_row(row,'seg_tv')
                for key in seg_services.SEG_RULE_SPECS:
                    with self.subTest(retailer=retailer,key=key):
                        self.assertEqual(key in seg_services.evaluate_seg_row(row,'seg_tv',key),key in full)

    def test_seda_selected_rule_matches_full(self):
        for retailer in ('Magalu', 'Casas Bahia'):
            for rating, reviews, stars in [('0','0','0'),('4','3','2'),(None,'0','1')]:
                row={'account_name':retailer,'page_type':'MAIN','star_rating':rating,
                     'count_of_reviews':reviews,'count_of_star_ratings':stars,
                     'final_sku_price':'80','original_sku_price':'100','savings':'20'}
                full=seda_rules.evaluate_seda_row(row)
                for key in seda_rules.SEDA_RULE_SPECS:
                    with self.subTest(retailer=retailer,key=key):
                        self.assertEqual(key in seda_rules.evaluate_seda_row(row,key),key in full)

    def test_sem_selected_rule_matches_full(self):
        checks={field: lambda value: True for field in ('final_sku_price','original_sku_price','savings','star_rating','count_of_star_ratings','count_of_reviews','main_rank','bsr_rank')}
        for retailer in ('Walmart', "Sam's Club"):
            for final, original, saving in [('80','100','20'), ('120','100','20'), ('','100','20')]:
                row={'account_name':retailer,'final_sku_price':final,'original_sku_price':original,'savings':saving,
                     'star_rating':'4','count_of_star_ratings':'3','count_of_reviews':'2','main_rank':'1'}
                full=sem_tv_rules.evaluate(row,retailer,checks)
                for key in sem_tv_rules.RULE_KEYS:
                    with self.subTest(retailer=retailer,key=key):
                        self.assertEqual(sem_tv_rules.evaluate(row,retailer,checks,key), {key:full[key]} if key in full else {})
        for retailer in ('Walmart', 'Coppel'):
            row={'account_name':retailer,'star_rating':'4','count_of_reviews':'3','count_of_star_ratings':'2',
                 'final_sku_price':'80','original_sku_price':'100','savings':'20'}
            full=sem_services._failed_rules(row,retailer,'sem_ref')
            for key in ('rating_count_consistency','review_rating_count'):
                self.assertEqual(key in sem_services._failed_rules(row,retailer,'sem_ref',key),key in full)

    def test_dryer_selected_rule_matches_full(self):
        rows=[{'account_name':'Bestbuy','star_rating':'0','count_of_reviews':'1','count_of_star_ratings':'2',
               'final_sku_price':'$80','original_sku_price':'$100','savings':'$19'},
              {'account_name':'Bestbuy','star_rating':'4','count_of_reviews':'2','count_of_star_ratings':'2',
               'final_sku_price':None,'original_sku_price':'$100','savings':None}]
        for row in rows:
            full=bestbuy_dryer_crossfield.evaluate(row)
            for key in bestbuy_dryer_crossfield.RULES:
                self.assertEqual(key in bestbuy_dryer_crossfield.evaluate(row,key), key in full)
                self.assertEqual(key in sea_services._evaluate_sea_selected(row,'sea_ldy_dryer',key), key in full)

    def test_seeded_mixed_values_match_targeted_membership(self):
        rng=random.Random(42)
        values=[None, '', '0', '1', '2', '4', '100', '$80', '$100', '20%', 'bad']
        fields=('star_rating','count_of_reviews','count_of_star_ratings','final_sku_price','original_sku_price','savings','detailed_review_content','main_rank','bsr_rank')
        for _ in range(120):
            for retailer in ('Bestbuy','Lowes','HomeDepot','Costco'):
                row={field:rng.choice(values) for field in fields}
                row.update(account_name=retailer,page_type=rng.choice(['MAIN','BSR','']))
                full=sea_services.evaluate_sea_row(row,'sea_ref')
                for key in sea_services.SEA_RULE_SPECS:
                    self.assertEqual(key in sea_services._evaluate_sea_selected(row,'sea_ref',key), key in full, (retailer,key,row))
