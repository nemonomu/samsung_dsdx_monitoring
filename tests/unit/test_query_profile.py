import ast
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
from django.test import override_settings
from apps.common import query_profile as profile
from apps.common import db


class QueryProfileTests(unittest.TestCase):
    @override_settings(DEBUG=True)
    def test_request_counts_failures_top20_and_hides_sql_and_params(self):
        def view(request):
            for i in range(22):
                profile._timed(lambda sql, params: None, 'SELECT secret_literal', (['secret_parameter'],), {})
            with self.assertRaises(ValueError):
                profile._timed(lambda sql: (_ for _ in ()).throw(ValueError('failure')), 'bad secret', (), {})
            return 'ok'
        with self.assertLogs('dx.query_profile', level='WARNING') as captured:
            self.assertEqual('ok', profile.QueryProfileMiddleware(view)(SimpleNamespace(path='/safe')))
        output = captured.output[0]
        self.assertIn('count=23', output)
        self.assertNotIn('secret_literal', output)
        self.assertNotIn('secret_parameter', output)
        self.assertNotIn('bad secret', output)
        self.assertEqual(len(ast.literal_eval(output.split('top20=', 1)[1])), 20)
        self.assertIsNone(profile.cursor_factory())

    @override_settings(DEBUG=False)
    def test_disabled_never_creates_profile(self):
        result = profile.QueryProfileMiddleware(lambda request: profile.cursor_factory())(None)
        self.assertIsNone(result)

    @override_settings(DEBUG=True)
    def test_connection_opt_in_and_worker_context_limit(self):
        def view(request):
            with patch.object(db.psycopg2, 'connect', return_value=object()) as connect:
                db.get_dx_connection()
                self.assertIs(connect.call_args.kwargs['cursor_factory'], profile.ProfiledCursor)
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertIsNone(pool.submit(profile.cursor_factory).result())
        with self.assertLogs('dx.query_profile'):
            profile.QueryProfileMiddleware(view)(SimpleNamespace(path='/safe'))
        with patch.object(db.psycopg2, 'connect', return_value=object()) as connect:
            db.get_dx_connection()
            self.assertNotIn('cursor_factory', connect.call_args.kwargs)

    @override_settings(DEBUG=True)
    def test_parallel_requests_keep_query_counts_separate(self):
        import threading
        barrier = threading.Barrier(2)
        def request(label, count):
            def view(_request):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    def work():
                        barrier.wait()
                        for _ in range(count):
                            profile._timed(lambda query: None, 'SELECT private', (), {})
                    tasks = [profile.submit_profiled(pool, work) for _ in range(2)]
                    for task in tasks:
                        task.result()
                return label
            return profile.QueryProfileMiddleware(view)(SimpleNamespace(resolver_match=SimpleNamespace(view_name=label)))
        with self.assertLogs('dx.query_profile') as captured:
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(list(pool.map(lambda args: request(*args), [('one', 40), ('two', 30)])), ['one', 'two'])
        self.assertTrue(any('view=one count=80 ' in line for line in captured.output))
        self.assertTrue(any('view=two count=60 ' in line for line in captured.output))
        self.assertTrue(all(len(ast.literal_eval(line.split('top20=', 1)[1])) == 20 for line in captured.output))

    @override_settings(DEBUG=True, ROOT_URLCONF=__name__, ALLOWED_HOSTS=['testserver'],
                       MIDDLEWARE=['apps.common.query_profile.QueryProfileMiddleware'])
    def test_http_request_with_real_isolated_sqlite_execution(self):
        from django.test import Client
        with self.assertLogs('dx.query_profile') as captured:
            response = Client().get('/query-profile-fixture/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'fixture: 42')
        self.assertIn('count=1', captured.output[0])


def fixture_view(request):
    import sqlite3
    from django.http import HttpResponse
    connection = sqlite3.connect(':memory:')
    try:
        cursor = connection.cursor()
        profile._timed(cursor.execute, 'SELECT ?', ((42,),), {})
        return HttpResponse(f'fixture: {cursor.fetchone()[0]}')
    finally:
        connection.close()


from django.urls import path
urlpatterns = [path('query-profile-fixture/', fixture_view)]
