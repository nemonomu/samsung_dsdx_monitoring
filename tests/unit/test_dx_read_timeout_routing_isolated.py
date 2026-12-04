import ast
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace


def make_routes(filename):
    route_ast = ast.parse(Path(filename).read_text(encoding='utf-8'))
    helper_ast = ast.parse(Path('apps/dx/read_timeout_routes.py').read_text(encoding='utf-8'))
    scoped = next(node for node in helper_ast.body if isinstance(node, ast.FunctionDef) and node.name == 'scoped_read')
    from functools import wraps
    from django.conf import settings
    if not settings.configured:
        settings.configure(DX_WEB_STATEMENT_TIMEOUT_SECONDS=20)
    from apps.common.db_timeout import dx_read_timeout, current_timeout
    env = {'wraps': wraps, 'dx_read_timeout': dx_read_timeout}
    exec(compile(ast.Module(body=[scoped], type_ignores=[]), filename, 'exec'), env)
    def view(request, *args, **kwargs):
        request.limited = current_timeout() == 20
        return 'ok'
    class Views:
        def __getattr__(self, name): return view
    env.update({name: Views() for name in ('dashboard_views', 'null_views', 'anomaly_views', 'format_views',
        'dashboard_api', 'null_api', 'anomaly_api', 'format_api', 'review_api', 'data_edit_api',
        'validation_review_views', 'ts_views', 'cf_views', 'cs_views', 'fm_views', 'ts_api', 'cf_api',
        'cs_api', 'fm_api', 'edit_api')})
    env.update(path=lambda route, callback, **kwargs: (route, callback), DISABLED_SOURCE_TABLES=set())
    nodes = [node for node in route_ast.body if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id == 'urlpatterns' for target in node.targets)]
    nodes += [node for node in route_ast.body if isinstance(node, ast.If)]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, 'exec'), env)
    return dict(env['urlpatterns'])


def call(routes, path, method='GET', params=None):
    request = SimpleNamespace(method=method, GET=params or {}, limited=False)
    assert routes[path](request) == 'ok'
    return request.limited


class RoutingTests(unittest.TestCase):
    def test_timeout_follows_worker_without_leaking_to_next_job(self):
        from apps.common.db_timeout import current_timeout, dx_statement_timeout
        from apps.common.query_profile import submit_profiled

        with ThreadPoolExecutor(max_workers=1) as pool:
            with dx_statement_timeout(20), dx_statement_timeout(120):
                self.assertEqual(submit_profiled(pool, current_timeout).result(), 20)
            self.assertIsNone(submit_profiled(pool, current_timeout).result())

    def test_l2_explicit_permitted_reads_and_write_exclusion(self):
        routes = make_routes('apps/dx/dx_layer2/urls.py')
        for section in ('null_validation', 'anomaly_validation'):
            self.assertTrue(call(routes, 'api/stats/', params={'section': section}))
        self.assertFalse(call(routes, 'api/stats/'))
        self.assertFalse(call(routes, 'api/stats/', params={'section': 'other'}))
        for kind in ('null', 'anomaly', 'duplicate'):
            self.assertTrue(call(routes, 'api/detail/', params={'type': kind}))
        self.assertTrue(call(routes, 'api/detail/'))
        for path in ('null/', 'anomaly/', 'review-log/', 'api/null-detail/',
                     'api/null-review-logs/', 'api/anomaly-detail/'):
            self.assertTrue(call(routes, path), path)
            self.assertTrue(call(routes, path, 'HEAD'), path)
            self.assertFalse(call(routes, path, 'POST'), path)
        for path in ('api/null-review/', 'api/duplicate-cleanup/', 'api/update-cell/'):
            self.assertFalse(call(routes, path, 'POST'), path)

    def test_l3_reads_and_alias_includes(self):
        routes = make_routes('apps/dx/dx_layer3/urls.py')
        for path in ('', 'cross-field/', 'api/stats/', 'api/field-missing/',
                     'api/cross-field-detail/', 'api/comp-product-cross-detail/', 'api/review-reasons/'):
            self.assertTrue(call(routes, path), path)
            self.assertTrue(call(routes, path, 'HEAD'), path)
            self.assertFalse(call(routes, path, 'POST'), path)
        for path in ('api/update-cell/', 'api/review/'):
            self.assertFalse(call(routes, path, 'POST'), path)
        root = Path('config/urls.py').read_text(encoding='utf-8')
        for alias in ('dx/layer2/', 'layer2/', 'dx/layer3/', 'layer3/'):
            self.assertIn("path('" + alias + "', include(", root)

if __name__ == '__main__': unittest.main()
