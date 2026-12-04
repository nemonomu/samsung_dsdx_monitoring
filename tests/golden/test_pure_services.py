"""Real L1 and L3 functions with synthetic input; no DB connection is possible."""
import ast
import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from apps.dx.dx_layer1.retail import costco, bestbuy_dryer, lowes_dryer, homedepot_dryer
from apps.dx.dx_layer2 import null_review_state
from tests.golden.compare import differences


def results():
    synthetic_auto = {'reason': '확인', 'auto_applied': True, 'original_crawl_date': '2026-09-12'}
    records = [{'id': 41, 'item': 'AbC', 'retailer_sku_name': 'A', 'sku': None},
               {'id': 42, 'item': 'abc', 'retailer_sku_name': 'B', 'sku': None}]
    with patch.object(null_review_state.null_review_evidence, 'load_evidence', return_value=[{}]), \
         patch.object(null_review_state.null_review_evidence, 'match_review',
                      side_effect=lambda row, *_args, **_kwargs: synthetic_auto if row['id'] == 42 else None), \
         patch.object(null_review_state.null_review_evidence, 'linked_null_review', return_value=None):
        reviews, stats, logs = null_review_state.review_state(
            None, '2026-09-13', records, ['sku'], {'41_sku': {'reason': '수동 확인'}},
            table_name='synthetic.table', country='SEA', product_line='TV', retailer='Example',
            is_null=lambda value, _column: value is None)
    # These dependency stubs prevent source DB access and avoid unrelated validation modules.
    names = {'seg_validation': 'SEG_SOURCE_CONFIG', 'sem_validation': 'SEM_SOURCE_CONFIG',
             'seda_duplicate_validation': 'SEDA_SOURCE_CONFIG',
             'seib_duplicate_validation': 'SEIB_SOURCE_CONFIG',
             'seuk_duplicate_validation': 'SEUK_SOURCE_CONFIG'}
    stubs = {}
    for name, config in names.items():
        qualified = 'apps.dx.dx_layer2.' + name
        stubs[qualified] = types.ModuleType(qualified)
        setattr(stubs[qualified], config, {})
    columns = types.ModuleType('apps.common.retail_columns')
    for name in ('get_editable_columns', 'get_duplicate_key_columns', 'get_retailer_list',
                 'get_retail_duplicate_keys'):
        setattr(columns, name, lambda *_args, **_kwargs: None)
    stubs['apps.common.retail_columns'] = columns
    rows = [{'id': 1, 'account_name': None, 'batch_id': 'b', 'page_type': 'main',
             'item': 'AbC', 'sku': 'S1', 'retailer_sku_name': 'Name'},
            {'id': 2, 'account_name': 'Amazon', 'batch_id': 'b', 'page_type': 'main',
             'item': 'abc', 'sku': 'S1', 'retailer_sku_name': 'Name'}]
    with patch.dict(sys.modules, stubs):
        path = Path(__file__).resolve().parents[2] / 'apps/dx/dx_layer2/anomaly_validation/services.py'
        spec = importlib.util.spec_from_file_location('golden_l2_duplicate', path)
        duplicate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(duplicate)
        groups = duplicate.build_sea_duplicate_groups(rows, retailer='Amazon', product='tv')
    # Compile only the unchanged NULL predicate body: importing the full module also imports format services.
    path = Path(__file__).resolve().parents[2] / 'apps/dx/dx_layer2/null_validation/services.py'
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == '_is_field_null')
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), namespace)
    null_predicate = namespace['_is_field_null']
    blank_results = {kind: [null_predicate(value, kind) for value in (None, '', ' ', '　', 'value')]
                     for kind in ('null', 'empty', 'both')}
    evidence = null_review_state.null_review_evidence
    record = {'id': 41, 'item': 'AbC', 'retailer_sku_name': 'A', 'sku': None}
    ctx = {'table_name': 'synthetic.table', 'country': 'SEA', 'product_line': 'TV', 'retailer': 'Example'}
    common = {'policy_version': evidence.POLICY_VERSION, **ctx, 'record_id': 41, 'item': 'AbC',
              'product_name': 'A', 'column_name': 'sku', 'subject_key': evidence._subject_key(record, 'sku', **ctx),
              'value_snapshot': evidence.value_snapshot(None), 'inspection_date': '2026-09-13',
              'auto_apply_from': '2026-09-14', 'reason': '해당값 정상 확인', 'reviewer': 'test'}
    entries = [{**common, 'id': 1, 'correction_id': 11, 'reviewed_at': '2026-09-13T09:00:00+09:00'},
               {**common, 'id': 2, 'correction_id': 12, 'reviewed_at': '2026-09-13T10:00:00+09:00'}]
    latest = evidence.match_review(record, 'sku', '2026-09-13', entries, **ctx)
    fake_db = types.ModuleType('apps.common.db')
    def forbidden(*_args, **_kwargs):
        raise AssertionError('database access is forbidden')
    fake_db.get_dx_connection = forbidden
    fake_db.dx_table = forbidden
    with patch.dict(sys.modules, {'apps.common.db': fake_db}):
        path = Path(__file__).resolve().parents[2] / 'apps/dx/dx_layer3/dashboard/services.py'
        spec = importlib.util.spec_from_file_location('golden_l3_services', path)
        cross = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cross)
        return {
            'null_review_state': {'reviews': reviews, 'stats': stats, 'auto_null_reviews': logs},
            'duplicate_groups_null_account_and_case': groups,
            'null_whitespace': blank_results,
            'latest_of_two_corrections': latest,
            'activation': {
                'costco_tv': [costco.enabled(d, 'tv') for d in ('2026-10-03', '2026-10-04')],
                'costco_dryer': [costco.enabled(d, 'ldy_dryer') for d in ('2026-10-08', '2026-10-09')],
                'bestbuy_dryer': [bestbuy_dryer.enabled(d) for d in ('2026-10-11', '2026-10-12')],
                'lowes_dryer': [lowes_dryer.enabled(d) for d in ('2026-10-16', '2026-10-17')],
                'homedepot_dryer': [homedepot_dryer.enabled(d) for d in ('2026-10-14', '2026-10-15')],
            },
            'crossfield_errors': cross.validate_cross_field({'star_rating': '4.5', 'count_of_star_ratings': '0',
                                                            'page_type': 'main', 'main_rank': None}),
            'crossfield_status': [cross.get_status(n, 100) for n in (0, 1, 11)],
        }


class PureServiceGoldenTests(unittest.TestCase):
    def test_fixed_synthetic_results(self):
        expected = json.loads(Path(__file__).with_name('pure_services.json').read_text(encoding='utf-8'))
        self.assertEqual([], differences(expected, results()))


if __name__ == '__main__':
    unittest.main()
