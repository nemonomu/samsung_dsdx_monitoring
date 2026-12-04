"""Isolated regression checks for the scoped correction list."""
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from django.test import RequestFactory


CORRECTIONS = 'apps.dx.dx_layer4.corrections'
ROOT = Path(__file__).resolve().parents[2]
ROUTE = '/dx/layer4/api/corrections/null-crossfield-v1/'


def load_isolated(name, dependency_stubs):
    spec = spec_from_file_location(
        f'{CORRECTIONS}.{name}', ROOT / 'apps/dx/dx_layer4/corrections' / f'{name}.py')
    module = module_from_spec(spec)
    with patch.dict(sys.modules, dependency_stubs):
        spec.loader.exec_module(module)
    return module


class ScopedHistoryTest(unittest.TestCase):
    def setUp(self):
        from django.conf import settings

        if not settings.configured:
            settings.configure(DEFAULT_CHARSET='utf-8')
        self.factory = RequestFactory()
        db = ModuleType('apps.common.db')
        db.dx_connection = Mock(side_effect=AssertionError('external DB is outside this fixture'))
        self.detail = load_isolated('detail', {'apps.common.db': db})
        self.view = load_isolated('scoped_history', {'apps.common.db': db, f'{CORRECTIONS}.detail': self.detail})

    def request(self, method='get', user=None, **updates):
        params = {'date':'2026-12-02', 'type':'cross_field', 'status':'corrected',
                  'days':'1', 'page':'1', 'page_size':'200'}
        params.update(updates)
        request = getattr(self.factory, method)(ROUTE, params)
        request.user = user or SimpleNamespace(is_authenticated=True, is_staff=True, is_superuser=False)
        return self.view.corrections_null_crossfield(request)

    def test_invalid_scope_or_access_never_opens_db(self):
        self.assertEqual(self.request(method='post').status_code, 405)
        unauthenticated = SimpleNamespace(is_authenticated=False)
        self.assertEqual(self.request(user=unauthenticated).status_code, 401)
        ds_only = SimpleNamespace(is_authenticated=True, is_staff=False, is_superuser=False,
                                  profile=SimpleNamespace(can_access_dx=False))
        self.assertEqual(self.request(user=ds_only).status_code, 403)
        for invalid in ({'type':'all'}, {'type':['null_check','cross_field']}, {'type':''}, {'date':''},
                        {'date':'2026-12-2'}, {'date':'2026-02-30'}, {'days':'2'}, {'page_size':'201'},
                        {'page':str(2**63)}, {'status':'cancelled'}, {'search_value':'extra'}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request(**invalid).status_code, 400)
        self.view.dx_connection.assert_not_called()

    def test_allowlisted_queries_rank_before_status_and_page_one_snapshot(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.execute("""CREATE TABLE monitoring_corrections (
            id INTEGER, correction_type TEXT, table_name TEXT, record_id INTEGER, column_name TEXT,
            old_value TEXT, new_value TEXT, crawl_date TEXT, status TEXT, retailer TEXT,
            item TEXT, rule_id INTEGER, created_at TEXT)""")

        def row(rid, kind='cross_field', rule=2, status='corrected', day='2026-12-02', table='product'):
            return (rid, kind, table, 10, 'price', '1', '2', day, status, 'Shop', 'Item',
                    rule, day + f' 12:00:{rid:02}')

        conn.executemany('INSERT INTO monitoring_corrections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [
            row(1), row(2, status='reverted', table='public.product'),
            row(3, rule=3), row(4, rule=4), row(5, kind='null_check'),
            row(6, rule=6, day='2026-12-01'), row(7, rule=7, table='hhp_retail_com'),
        ])
        executed = []

        class FixtureCursor:
            def execute(self, sql, params):
                executed.append((sql, params))
                self.cursor = conn.execute(sql.replace('%s', '?'), params)
                self.description = self.cursor.description

            def fetchall(self):
                return self.cursor.fetchall()

        @contextmanager
        def fixture_connection():
            yield conn, FixtureCursor()

        self.view.dx_connection = fixture_connection
        with patch.object(self.view, 'enrich_list') as enrich:
            payload = json.loads(self.request(page_size='1').content)
            self.assertEqual([item['id'] for item in payload['items']], [4])
            self.assertEqual((payload['total'], payload['total_pages']), (2, 2))
            self.assertEqual(payload['capability'], 'null-crossfield-history-v1')
            self.assertEqual((payload['date'], payload['type'], payload['status'], payload['days'],
                              payload['page'], payload['page_size']),
                             ('2026-12-02', 'cross_field', 'corrected', 1, 1, 1))
            enrich.assert_called_once()
            self.assertEqual(enrich.call_args.kwargs, {'with_source_date':True})
            self.assertEqual([item['id'] for item in enrich.call_args.args[1]], [4])
            next_page = json.loads(self.request(page='2', page_size='1').content)
            self.assertEqual([item['id'] for item in next_page['items']], [3])
            beyond = json.loads(self.request(page='3', page_size='1').content)
            self.assertEqual((beyond['items'], beyond['total']), ([], 2))
            empty = json.loads(self.request(date='2026-12-03').content)
            self.assertEqual((empty['items'], empty['total'], empty['total_pages']), ([], 0, 0))
            null = json.loads(self.request(type='null_check').content)
            self.assertEqual([item['id'] for item in null['items']], [5])
        self.assertEqual(len(executed), 5)
        for sql, params in executed:
            self.assertIn('c.crawl_date = %s AND c.correction_type = %s', sql.split('), selected')[0])
            self.assertIn(params[1], ('null_check', 'cross_field'))

    def test_source_date_select_uses_original_policy_and_requires_row_identity(self):
        sources = {
            'sea_table': {'table_name':'sea_table', 'country':'SEA', 'product':'TV', 'key':'sea_tv'},
            'siel_table': {'table_name':'siel_table', 'country':'SIEL', 'product':'TV',
                           'key':'siel_tv', 'date_column':'crawl_datetime'},
        }
        rows = [
            {'table_name':'sea_table', 'record_id':5, 'retailer':'Shop', 'item':'Item'},
            {'table_name':'siel_table', 'record_id':5, 'retailer':'Shop', 'item':'Item'},
            {'table_name':'siel_table', 'record_id':5, 'retailer':'Different shop', 'item':'Item'},
        ]
        cursor = Mock()
        columns = [('id',), ('account_name',), ('item',), ('crawl_datetime',)]
        cursor.description = columns + [('data_date',)]
        cursor.fetchall.side_effect = [columns, [(5, 'SHOP', 'Item', '2026-12-01T21:30:00-04:00', '2026-12-01')],
                                       columns, [(5, 'SHOP', 'Item', '2026-12-01T21:30:00Z', '2026-12-02')]]
        with patch.object(self.detail, '_sources', return_value=sources):
            self.detail.enrich_list(cursor, rows, with_source_date=True)
        self.assertEqual([row.get('data_date') for row in rows], ['2026-12-01', '2026-12-02', None])
        self.assertFalse(rows[2]['source_available'])
        self.assertIn('LEFT(BTRIM(CAST(source.crawl_datetime AS TEXT)), 10)', cursor.execute.call_args_list[1].args[0])
        self.assertIn("source.crawl_datetime AT TIME ZONE 'Asia/Seoul'", cursor.execute.call_args_list[3].args[0])

        legacy_cursor = Mock()
        legacy_cursor.description = columns
        legacy_cursor.fetchall.side_effect = [columns, [(5, 'SHOP', 'Item', '2026-12-01T21:30:00-04:00')]]
        legacy_item = {'table_name':'sea_table', 'record_id':5, 'retailer':'Shop', 'item':'Item'}
        with patch.object(self.detail, '_sources', return_value=sources):
            self.detail.enrich_list(legacy_cursor, [legacy_item])
        self.assertNotIn('data_date', legacy_item)
        self.assertNotIn('AS data_date', legacy_cursor.execute.call_args.args[0])
