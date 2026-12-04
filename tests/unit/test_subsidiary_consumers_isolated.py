import ast
import unittest
from datetime import date, timedelta
from pathlib import Path
from apps.common.subsidiaries import COUNTRY_CODES, COUNTRY_NAMES, INSPECTION_OFFSETS


def constants(path, names):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    nodes = [node for node in tree.body if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in names for target in node.targets)]
    env = {'COUNTRY_CODES': COUNTRY_CODES, 'COUNTRY_NAMES': COUNTRY_NAMES,
           'INSPECTION_OFFSETS': INSPECTION_OFFSETS}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec'), env)
    return env

class SubsidiaryConsumerTests(unittest.TestCase):
    def test_collection_and_rank_order_and_date_offsets_match_existing_contract(self):
        expected = ('SEA', 'SEDA', 'SIEL', 'SEG', 'SEM', 'TSE', 'SEIB', 'SEUK')
        layer1 = constants('apps/dx/dx_layer1/collection_statistics/calculations.py', {'COUNTRIES', 'OFFSETS'})
        rank = constants('apps/dx/dx_layer1/rank_monitoring/sources.py', {'COUNTRIES'})
        self.assertEqual(layer1['COUNTRIES'], expected)
        self.assertEqual(rank['COUNTRIES'], expected)
        self.assertEqual(layer1['OFFSETS'], dict.fromkeys(expected, 0) | {'SEA': 1, 'SEDA': 1})
        day = date(2026, 12, 2)
        self.assertEqual({country: day - timedelta(days=layer1['OFFSETS'][country]) for country in expected},
                         {country: day + timedelta(days=INSPECTION_OFFSETS[country]) for country in expected})

    def test_history_order_policy_country_set_and_manual_subset(self):
        history = constants('apps/dx/dx_layer2/null_validation/review_history.py', {'COUNTRIES'})
        self.assertEqual(history['COUNTRIES'], ('SEA', 'SEG', 'SIEL', 'SEDA', 'SEM', 'TSE', 'SEIB', 'SEUK'))
        evidence = constants('apps/common/null_review_evidence.py', {'COUNTRIES'})
        self.assertEqual(evidence['COUNTRIES'], frozenset(('SEA', 'SEG', 'SIEL', 'SEDA', 'SEM', 'TSE', 'SEIB', 'SEUK')))
        manual = constants('apps/dx/dx_document/manual_catalog.py', {'COUNTRIES'})
        self.assertEqual(manual['COUNTRIES'], {'SEA':'미국', 'SEG':'독일', 'SEIB':'스페인', 'SEM':'멕시코',
                                               'TSE':'태국', 'SEDA':'브라질', 'SIEL':'인도'})
        self.assertEqual(tuple(manual['COUNTRIES']), ('SEA', 'SEG', 'SEIB', 'SEM', 'TSE', 'SEDA', 'SIEL'))
        self.assertNotIn('SEUK', manual['COUNTRIES'])

    def test_history_source_mapping_retains_country_association(self):
        path = 'apps/dx/dx_layer2/null_validation/review_history.py'
        history = constants(path, {'COUNTRIES'})
        tree = ast.parse(Path(path).read_text(encoding='utf-8'))
        names = {'_table_key', '_sources'}
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        for country in history['COUNTRIES']:
            key = country + '_RETAIL_SOURCES' if country == 'SEA' else country + '_SOURCE_CONFIG'
            history[key] = {'tv': {'table_name': country.lower() + '_tv'}}
        history['dryer_source'] = lambda: {'table_name': 'sea_dryer'}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec'), history)
        records = history['_sources']()
        for country in history['COUNTRIES']:
            self.assertEqual(records[country.lower() + '_tv']['country'], country)
            self.assertEqual(records[country.lower() + '_tv']['product_line'], 'TV')

if __name__ == '__main__': unittest.main()
