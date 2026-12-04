import ast
import unittest
from bisect import bisect_right
from pathlib import Path
from types import SimpleNamespace


def load_tv_scan(namespace):
    path = Path(__file__).resolve().parents[2] / 'apps/dx/dx_layer2/format_validation/services.py'
    tree = ast.parse(path.read_bytes())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == '_get_format_stats_raw')
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), namespace)
    return namespace[function.name]


class TvScanCursor:
    def __init__(self, ids):
        self.ids = ids
        self.after_ids = []

    def execute(self, sql, params=()):
        if sql == 'SELECT DISTINCT item FROM tv_item_mst':
            self.rows = [('registered',)]
            return
        if 'OFFSET' in sql:
            raise AssertionError('TV summary must not reread preceding pages with OFFSET')
        limit = params[-1]
        after_id = params[1] if len(params) == 3 else None
        if (after_id is not None) != ('AND id > %s' in sql):
            raise AssertionError('The ID bound must match the continuation parameter')
        self.after_ids.append(after_id)
        first = bisect_right(self.ids, after_id) if after_id is not None else 0
        self.rows = [('Amazon', row_id, 'unregistered', 'list')
                     for row_id in self.ids[first:first + limit]]

    def fetchall(self):
        return self.rows


class TvFormatScanTests(unittest.TestCase):
    def test_tv_summary_preserves_counts_and_sample_order_across_id_pages(self):
        no_stats = lambda *args, **kwargs: 0
        stub = SimpleNamespace(append_format_stats=no_stats)
        scan = load_tv_scan(dict(
            get_status=lambda issues: 'ERROR' if issues else 'OK',
            get_tv_validation_condition=lambda: 'TRUE',
            validate_tv_field=lambda field, value, retailer: None,
            _append_sea_format_stats=no_stats, _append_siel_format_stats=no_stats,
            _append_tse_format_stats=no_stats, seda_format_validation=stub,
            seg_validation=stub, sem_validation=stub, seib_format_validation=stub,
            seuk_format_validation=stub,
        ))
        for size, after_ids in ((0, [None]), (4999, [None]),
                                (5000, [None, 14997]), (10001, [None, 14997, 29997])):
            with self.subTest(size=size):
                ids = list(range(0, size * 3, 3))
                cursor = TvScanCursor(ids)
                result, issue_count = scan(cursor, '2026-12-02', category='tv_retail')
                tv_table = result['tables'][0]
                self.assertEqual(cursor.after_ids, after_ids)
                self.assertEqual(tv_table['total_checked'], size)
                self.assertEqual(tv_table['retailers'][0]['total'], size)
                self.assertEqual(tv_table['retailers'][0]['issue_count'], size)
                self.assertEqual(issue_count, size)
                self.assertEqual([row['id'] for row in tv_table['sample_errors']], ids[:30])
