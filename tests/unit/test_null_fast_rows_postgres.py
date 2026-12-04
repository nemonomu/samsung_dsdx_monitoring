"""NULL projection against a disposable, loopback-only PostgreSQL cluster."""
import ast
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import psycopg2
from psycopg2.extras import execute_values

from apps.dx.dx_layer2.null_validation.fast_rows import null_batch_rows
from apps.dx.dx_layer2.null_review_state import review_state


@unittest.skipUnless(os.environ.get('DX_NULL_TEST_PG_BIN'), 'isolated PostgreSQL binaries not provided')
class NullFastRowsPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dx-null-fast-pg-')
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        data = root / 'data'
        bin_path = Path(os.environ['DX_NULL_TEST_PG_BIN'])
        exe = '.exe' if os.name == 'nt' else ''
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        subprocess.run([str(bin_path / ('initdb' + exe)), '-D', str(data), '-U', 'fixture',
                        '-A', 'trust', '--no-locale', '--encoding=UTF8'], check=True, capture_output=True)
        pg_ctl = str(bin_path / ('pg_ctl' + exe))
        subprocess.run([pg_ctl, '-D', str(data), '-l', str(root / 'server.log'),
                        '-o', f'-h 127.0.0.1 -p {port}', '-w', 'start'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(subprocess.run, [pg_ctl, '-D', str(data), '-m', 'fast', '-w', 'stop'],
                            check=True, capture_output=True)
        cls.conn = psycopg2.connect(host='127.0.0.1', port=port, user='fixture', dbname='postgres')
        cls.addClassCleanup(cls.conn.close)
        with cls.conn.cursor() as cursor:
            cursor.execute('SHOW data_directory')
            if Path(cursor.fetchone()[0]).resolve() != data.resolve():
                raise RuntimeError('PostgreSQL is not the disposable fixture')
            cursor.execute('CREATE TABLE null_fixture (id bigint, item text, retailer_sku_name text, value text, day text)')
        cls.conn.commit()

    def test_projection_preserves_rows_and_falls_back_at_limits(self):
        cases = [
            ('empty', [], 'both', False),
            ('valid', [(1, 'a', 'n', ' x ', '1'), (2, 'b', None, '한글', '1')], 'both', False),
            ('unicode blank', [(1, 'a', 'n', '\u3000\u00a0', '1')], 'both', True),
            ('null only', [(1, 'a', 'n', ' ', '1'), (2, 'b', 'n', None, '1')], 'null', True),
            ('empty only', [(1, 'a', 'n', None, '1'), (2, 'b', 'n', '\u2003', '1')], 'empty', True),
            ('outside scope', [(1, 'a', 'n', None, '2')], 'both', False),
            ('row limit', [(i, 'a', 'n', 'x', '1') for i in range(10001)], 'both', True),
            ('byte limit', [(1, '가' * 1400000, 'n', 'x', '1')], 'both', True),
        ]
        with self.conn.cursor() as cursor:
            for name, rows, mode, full in cases:
                with self.subTest(name=name):
                    cursor.execute('TRUNCATE null_fixture')
                    if rows:
                        execute_values(cursor, 'INSERT INTO null_fixture VALUES %s', rows, page_size=500)
                    cursor.execute('SELECT id,item,retailer_sku_name,value FROM null_fixture WHERE day=%s', ['1'])
                    baseline = cursor.fetchall()
                    result, identities, total = null_batch_rows(
                        cursor, 'null_fixture', 'day=%s', ['1'], ['value'], {'value': {'check_type': mode}})
                    self.assertEqual(total, len(baseline))
                    self.assertEqual(identities is None, full)
                    if full:
                        self.assertEqual([tuple(row[k] for k in ('id', 'item', 'retailer_sku_name', 'value'))
                                          for row in result], baseline)
                    else:
                        self.assertEqual([(row['id'], row['item'], row['retailer_sku_name'])
                                          for row in identities], [row[:3] for row in baseline])

    def test_saved_history_and_auto_reviews_match_original_rows(self):
        case = json.loads((Path(__file__).parents[1] / 'golden' / 'null_history_case.json').read_text(encoding='utf8'))
        evidence = case['evidence']
        column = evidence['column_name']
        self.assertEqual(column, 'loading_type')
        with self.conn.cursor() as cursor:
            for record in case['records']:
                day = record['crawl_datetime'][:10]
                with self.subTest(day=day):
                    cursor.execute('TRUNCATE null_fixture')
                    cursor.execute('INSERT INTO null_fixture VALUES (%s,%s,%s,%s,%s)',
                                   [record['id'], record['item'], record['retailer_sku_name'], record[column], day])
                    cursor.execute('SELECT id,item,retailer_sku_name,value FROM null_fixture WHERE day=%s', [day])
                    baseline = [dict(zip(('id', 'item', 'retailer_sku_name', column), row)) for row in cursor.fetchall()]
                    rows, identities, _ = null_batch_rows(
                        cursor, 'null_fixture', 'day=%s', [day], ['value'], {'value': {'check_type': 'both'}})
                    rows = [{(column if k == 'value' else k): v for k, v in row.items()} for row in rows]

                    def run(records, evidence_records=None):
                        saved_history = Mock()
                        saved_history.fetchall.return_value = [evidence]
                        return review_state(saved_history, day, records, [column], {},
                            table_name=evidence['table_name'], country=evidence['country'],
                            product_line=evidence['product_line'], retailer=evidence['retailer'],
                            is_null=lambda value, _: value is None or value == '', evidence_records=evidence_records)

                    expected = case['expected'][day]
                    result = run(baseline)
                    self.assertEqual(result, run(rows, identities))
                    self.assertEqual(result, (expected['reviews'], expected['counts'], expected['auto_null_reviews']))

    def test_legacy_counts_match_with_duplicate_and_out_of_scope_reviews(self):
        source = Path('apps/dx/dx_layer2/null_validation/services.py')
        tree = ast.parse(source.read_text(encoding='utf8'))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == '_legacy_null_counts')
        namespace = {}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), namespace)
        count = namespace['_legacy_null_counts']
        parts = {'table_name': 'null_fixture', 'column_names': ['value'],
                 'count_parts': ['COUNT(CASE WHEN value IS NULL THEN 1 END)']}
        with self.conn.cursor() as cursor:
            cursor.execute('TRUNCATE null_fixture')
            cursor.execute("INSERT INTO null_fixture VALUES (1,'a','n',NULL,'1'), (2,'b','n',NULL,'1'), (3,'c','n',NULL,'2'), (4,'d','n',NULL,'1')")
            cursor.execute('CREATE TEMP TABLE monitoring_corrections (table_name text, crawl_date text, correction_type text, status text, retailer text, record_id bigint, column_name text)')
            cursor.execute("""INSERT INTO monitoring_corrections VALUES
                ('null_fixture','2026-12-02','null_check','normal','Shop',1,'value'),
                ('null_fixture','2026-12-02','null_check','normal','Shop',1,'value'),
                ('null_fixture','2026-12-02','null_check','normal','Shop',3,'value'),
                ('null_fixture','2026-12-02','null_check','normal','Other',2,'value'),
                ('null_fixture','2026-12-02','null_check','normal','Shop',2,NULL)""")
            for scoped in (False, True):
                with self.subTest(scoped=scoped):
                    args = (cursor, parts, 'day=%s', ['1'], '2026-12-02', 'Shop', True, scoped)
                    before = count(*args)
                    after = count(*args, optimized=True)
                    self.assertEqual(after, before)
                    self.assertEqual(after, (3, {'value': 1 if scoped else 0}, 1 if scoped else 0))


if __name__ == '__main__':
    unittest.main()
