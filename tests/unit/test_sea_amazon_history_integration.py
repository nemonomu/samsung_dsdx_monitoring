import ast
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from apps.common.crossfield_history import build_detail_history
from tests.unit.support import ScriptedCursor, module_stub


def function(path, name, namespace):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), namespace)
    return namespace[name]


class SeaAmazonHistoryIntegrationTests(unittest.TestCase):
    def test_body_rules_share_one_read_and_route_before_selecting_details(self):
        from apps.common import amazon_review_history as history
        rules = [dict(rule_id=i, section_code='tv_retail', table_name='tv_retail_com',
                      date_column='crawl_datetime', validation_type=key, retailer='Amazon')
                 for i, key in enumerate(history.RULE_SPECS, 1)]
        columns = ['id', 'item', 'account_name', 'page_type', 'crawl_datetime',
                   'star_rating', 'count_of_star_ratings', 'detailed_review_content']
        source = dict(description=[(key,) for key in columns], fetchall=[
            (10, 'A', 'Amazon', 'main', '2026-12-17', '4.5', '5', None),
            (11, 'B', 'Amazon', 'BSR', '2026-12-17', 'No customer reviews', '0', 'review1 - good'),
        ])
        ns = dict(load_crossfield_rules=lambda *a, **kw: rules, validate_table_name=lambda name: name,
                  load_page_exclusions=lambda *a, **kw: [], timedelta=timedelta)
        run = function('apps/dx/dx_layer3/dashboard/services.py', '_validate_crossfield', ns)
        parser = module_stub('apps.dx.dx_layer3.cross_field.sea_services',
                             parse_sea_number=lambda v: None if v == 'No customer reviews' else float(v))
        with patch.dict(sys.modules, {'apps.dx.dx_layer3.cross_field.sea_services': parser}):
            for selected in (None, 1, 2, 3):
                cursor = ScriptedCursor([source])
                result = run(cursor, date(2026, 12, 17), 'tv_retail', selected)
                self.assertEqual(1, len(cursor.calls))
                self.assertEqual({None: 2, 1: 0, 2: 1, 3: 1}[selected], result['total_errors'])
                for rule in result['rule_results']:
                    self.assertEqual({1: [], 2: [10], 3: [11]}[rule['rule_id']],
                                     [row['id'] for row in rule['error_details']])
                    self.assertNotIn('count_of_reviews', rule['select_fields'])

    def test_confirmations_are_counted_only_for_current_findings(self):
        helper = function('apps/dx/dx_layer3/dashboard/services.py',
                          'restrict_tv_current_finding_normal_counts', {})
        from apps.common import amazon_review_history
        for kind in amazon_review_history.RULE_SPECS:
            with self.subTest(kind=kind):
                rule = dict(rule_id=55, validation_type=kind,
                            error_details=[{'id': 100}])
                cursor = ScriptedCursor([{'fetchone': (0,)}])
                counts = helper(cursor, date(2026, 10, 1), [rule], {55: 2})
                self.assertEqual(0, counts[55])
                self.assertEqual(('2026-10-01', 55, [100]), cursor.calls[0][1])

    def test_review_count_summary_ignores_outside_target_normal_confirmation(self):
        helper = function('apps/dx/dx_layer3/dashboard/services.py',
                          'restrict_tv_current_finding_normal_counts', {})
        rule = dict(rule_id=16, validation_type='cross_detail_mismatch',
                    error_details=[{'id': 100}, {'id': 101}])
        cursor = ScriptedCursor([{'fetchone': (0,)}])
        counts = helper(cursor, date(2026, 10, 1), [rule], {16: 1})
        self.assertEqual(0, counts[16])
        self.assertEqual(('2026-10-01', 16, [100, 101]), cursor.calls[0][1])

    def test_rule_summary_and_history_detail_use_the_same_finding(self):
        rule = dict(rule_id=55, section_code='tv_retail', table_name='tv_retail_com',
                    date_column='crawl_datetime', validation_type='amazon_review_body_history',
                    retailer='Amazon', detail_code='tv_amazon_review_body_history',
                    select_fields='issue_type|star_rating|count_of_star_ratings|count_of_reviews|detailed_review_content|previous_source_date')
        row = dict(id=100, item='ASIN', account_name='Amazon', page_type='main',
                   crawl_datetime='2026-09-30 08:00:00', country='SEA', redirect=False,
                   star_rating='4.5', count_of_star_ratings='100', count_of_reviews=None,
                   detailed_review_content=None, product_url='example')
        evidence = {**row, 'id': 80, 'crawl_datetime': '2026-09-20 08:00:00',
                    'detailed_review_content': 'review1 - good'}
        cols = list(row)
        cursor = ScriptedCursor([
            {'description': [(c,) for c in cols], 'fetchall': [tuple(row[c] for c in cols)]},
            {'fetchall': [dict(item='ASIN', source_date=date(2026, 9, 20), history_rows=1, body_record_id=80)]},
            {'fetchall': [evidence]},
        ])
        ns = dict(load_crossfield_rules=lambda *a, **k: [rule], validate_table_name=lambda x: x,
                  load_page_exclusions=lambda *a, **k: [], timedelta=timedelta)
        run = function('apps/dx/dx_layer3/dashboard/services.py', '_validate_crossfield', ns)
        parser = module_stub('apps.dx.dx_layer3.cross_field.sea_services',
                             parse_sea_number=lambda v: float(v) if v else None)
        with patch.dict(sys.modules, {'apps.dx.dx_layer3.cross_field.sea_services': parser}):
            result = run(cursor, date(2026, 9, 30), 'tv_retail', None)
        self.assertEqual(1, result['total_errors'])
        finding = result['rule_results'][0]['error_details'][0]
        self.assertEqual('2026-09-20', finding['previous_source_date'])
        self.assertEqual([80], [r['id'] for r in result['rule_results'][0]['comparison_rows']])
        self.assertIn('NOT (id = ANY(%s))', cursor.calls[0][0])
        self.assertEqual(('2026-09-30', '2026-10-01', []), cursor.calls[0][1])

        selected = result['rule_results'][0]
        detail_ns = dict(validate_crossfield=lambda *a, **k: result,
                         get_retailer_columns=lambda *a: [], get_editable_columns=lambda *a: [],
                         get_tv_validation_condition=lambda: 'TRUE', build_detail_history=build_detail_history,
                         timedelta=timedelta, build_display_query=lambda *a, **k: '')
        detail = function('apps/dx/dx_layer3/cross_field/services.py', 'get_cross_field_rule_detail', detail_ns)
        selected['field1'] = 'detailed_review_content'
        # History hydration contains the current row; the evidence is outside the displayed day.
        detail_cols = ['id', 'account_name', 'item', 'page_type', 'crawl_datetime', 'star_rating',
                       'count_of_star_ratings', 'count_of_reviews', 'detailed_review_content', 'product_url']
        detail_cursor = ScriptedCursor([
            {'description': [(c,) for c in detail_cols], 'fetchall': [tuple(row[c] for c in detail_cols)]},
            {'fetchall': []},
        ])
        output = detail(detail_cursor, date(2026, 9, 30), 'tv', 'tv_retail', 55, 1,
                        inspection_date=date(2026, 10, 1))
        self.assertEqual(1, output['total_anomalies'])
        self.assertEqual(['comparison_history', 'target'], [r['row_role'] for r in output['anomalies']])
        self.assertEqual('2026-09-20', output['anomalies'][-1]['previous_source_date'])
        self.assertNotIn('issue_type', detail_cursor.calls[0][0])
        reviewed_cursor = ScriptedCursor([
            {'description': [(c,) for c in detail_cols], 'fetchall': [tuple(row[c] for c in detail_cols)]},
            {'fetchall': [(100, 'detailed_review_content', '', '', 'tester', None)]},
        ])
        reviewed = detail(reviewed_cursor, date(2026, 9, 30), 'tv', 'tv_retail', 55, 1,
                          inspection_date=date(2026, 10, 1))
        self.assertEqual(0, reviewed['total_anomalies'])
        self.assertEqual('2026-10-01', reviewed_cursor.calls[-1][1][0])


if __name__ == '__main__':
    unittest.main()
