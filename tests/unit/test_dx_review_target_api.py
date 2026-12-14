from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import re
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from tests.unit.support import load_module, module_stub, package_stub


class ReviewTargetTests(TestCase):
    def setUp(self):
        table = 'public.tv_retail_com'
        self.day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        self.conn, self.cursor = Mock(), Mock()
        self.row = (self.day, 'Amazon', 'fixture', 'https://example.test/item', 'Fixture', None, True)
        self.cursor.fetchone.return_value = self.row
        self.layer2 = module_stub('layer2-fixture', VALID_TABLES_UPDATE={table},
                                 update_cell_value=Mock(return_value={'success': True}))
        self.layer3 = module_stub('layer3-fixture', VALID_TABLES_UPDATE={table},
                                 update_cell_value=Mock(return_value={'success': True}))
        self.null = module_stub('null-fixture', save_null_review=Mock(return_value={'success': True}))
        self.layer3.save_review = Mock(return_value={'success': True})
        self.layer3.get_review_reasons = Mock(return_value={'reasons': [{'text': 'checked'}]})
        @contextmanager
        def connection():
            try:
                yield self.conn, self.cursor
            except Exception:
                self.conn.rollback()
                raise
        src = {'table_name': table}
        self.api = load_module(
            'apps/dx/dx_layer4/corrections/review_target.py',
            'apps.dx.dx_layer4.corrections.review_target',
            {
                'django': package_stub('django'),
                'django.http': module_stub('django.http', JsonResponse=lambda data, status=200:(status, data)),
                'django.views': package_stub('django.views'),
                'django.views.decorators': package_stub('django.views.decorators'),
                'django.views.decorators.cache': module_stub('cache', never_cache=lambda func:func),
                'django.views.decorators.csrf': module_stub('csrf', ensure_csrf_cookie=lambda func:func),
                'django.views.decorators.http': module_stub('http', require_http_methods=lambda _:lambda f:f),
                'apps.common.db': module_stub('db', dx_connection=connection),
                'apps.common.response': module_stub('response', safe_error=lambda exc: (_ for _ in ()).throw(exc)),
                'apps.dx.dx_layer1.column_statistics.dates': module_stub('dates', day_sql=lambda _: 'source.day'),
                'apps.dx.dx_layer2.data_edit': module_stub('data_edit', services=self.layer2),
                'apps.dx.dx_layer2.null_validation': module_stub('null_validation', services=self.null),
                'apps.dx.dx_layer3.data_edit': module_stub('data_edit', services=self.layer3),
                'apps.dx.dx_layer4.corrections.detail': module_stub(
                    'detail', IDENTIFIER=re.compile(r'[a-z_][a-z_0-9]*'),
                    _sources=lambda:{'tv_retail_com':src}, _dicts=lambda _:[{'id':9}]),
            },
        )
        self.query = {'kind':'null','table_name':table,'field':'sku','record_id':7,'inspection_date':self.day}
        self.expected = dict(zip(self.api.IDENTITY,self.row[:-1]))

    def send(self, method, data):
        return self.api.review_target(SimpleNamespace(
            method=method, GET=data, body=json.dumps(data).encode(),
            user=SimpleNamespace(is_authenticated=True, username='tester')))

    def test_get_reads_exact_row_and_scoped_history(self):
        status, result = self.send('GET', self.query)
        self.assertEqual(status,200)
        self.assertEqual(result['row'], self.expected)
        self.assertEqual(result['history'],[{'id':9}])
        self.assertEqual(self.cursor.execute.call_args.args[1][1:5],(7,'sku','null_check',self.day))
        self.conn.commit.assert_not_called()

    def test_refuses_stale_approved_value_before_invoking_existing_writer(self):
        data = {**self.query,'kind':'format','action':'correct','new_value':'fixture-2','memo':'evidence',
                'expected':{**self.expected,'value':'some older value'}}
        self.assertEqual(self.send('POST', data)[0],409)
        self.assertIn('FOR UPDATE OF source',self.cursor.execute.call_args.args[0])
        self.layer2.update_cell_value.assert_not_called()
        self.conn.commit.assert_not_called()

    def test_null_exclusion_uses_existing_reason_validation_path(self):
        data = {**self.query,'action':'exclude','memo':'out of scope','expected':self.expected}
        self.assertEqual(self.send('POST',data)[0],200)
        self.assertEqual(self.null.save_null_review.call_args.args[6], 'out of scope')
        self.assertEqual(self.null.save_null_review.call_args.args[7], '수집 대상 제품 아님')
        self.conn.commit.assert_called_once()

    def test_invalid_table_cannot_reach_the_cursor(self):
        self.assertEqual(self.send('GET',{**self.query,'table_name':'auth_user'})[0],400)
        self.cursor.execute.assert_not_called()

    def test_page_missing_uses_existing_writer_and_single_commit(self):
        data = {**self.query, 'field': 'final_sku_price', 'action': 'page_missing',
                'memo': 'page unavailable', 'expected': self.expected}
        self.assertEqual(self.send('POST', data)[0], 200)
        args, kwargs = self.null.save_null_review.call_args
        self.assertEqual(args[4], 'final_sku_price')
        self.assertEqual(args[7], '상품페이지 없음')
        self.assertEqual(kwargs, {'commit': False})
        self.conn.commit.assert_called_once_with()

    def test_all_writers_defer_transaction_and_failure_rolls_back(self):
        for kind, action, writer in [('null', 'page_missing', self.null.save_null_review),
                                     ('crossfield', 'correct', self.layer3.update_cell_value),
                                     ('crossfield', 'match', self.layer3.save_review)]:
            with self.subTest(kind=kind, action=action):
                self.conn.reset_mock()
                writer.reset_mock()
                writer.return_value = {'error': 'failed', 'status_code': 409}
                data = {**self.query, 'kind': kind, 'action': action, 'memo': 'evidence',
                        'expected': self.expected, 'new_value': 'fixed', 'rule_id': 1, 'reason': 'checked'}
                self.assertEqual(self.send('POST', data)[0], 409)
                self.assertEqual(writer.call_args.kwargs, {'commit': False})
                self.conn.commit.assert_not_called()
                self.conn.rollback.assert_called_once_with()
                writer.return_value = {'success': True}

    def test_writer_exception_rolls_back(self):
        self.null.save_null_review.side_effect = RuntimeError('write failed')
        data = {**self.query, 'action': 'page_missing', 'memo': 'evidence', 'expected': self.expected}
        with self.assertRaisesRegex(RuntimeError, 'write failed'):
            self.send('POST', data)
        self.conn.commit.assert_not_called()
        self.conn.rollback.assert_called_once_with()
