import ast
import unittest
from pathlib import Path
from unittest.mock import Mock
from apps.common.db_timeout import dx_statement_timeout, raise_if_read_timeout

class Cancelled(Exception):
    pgcode = '57014'

def load(path, name, extra=None):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    env = {'raise_if_read_timeout': raise_if_read_timeout, **(extra or {})}
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), env)
    return env[name]

class DetailTimeoutTests(unittest.TestCase):
    def test_normal_counts_and_sea_reviews_propagate_only_scoped_timeouts(self):
        for path, name, args in [
            ('apps/dx/dx_layer3/dashboard/services.py', '_read_crossfield_normal_counts', ('2026-12-02', None, None)),
            ('apps/dx/dx_layer3/field_missing/sea_services.py', '_normal_reviews', ('2026-12-02', 'x')),
        ]:
            fn = load(path, name)
            cursor = Mock(); cursor.execute.side_effect = Cancelled()
            self.assertEqual(fn(cursor, *args), {})
            with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor, *args)
            cursor.execute.side_effect = ValueError('ordinary')
            with dx_statement_timeout(20): self.assertEqual(fn(cursor, *args), {})

    def test_crossfield_rule_loader_does_not_hide_timeout(self):
        from contextlib import contextmanager
        cursor = Mock()
        @contextmanager
        def connection(value=None):
            yield cursor
        def cancel(_): raise Cancelled()
        path = 'apps/dx/dx_layer3/dashboard/services.py'
        uncached = load(path, '_load_crossfield_rules_uncached',
                        {'_crossfield_cursor': connection, '_read_crossfield_rules': cancel,
                         'log_error': lambda _: None})
        cached = load(path, '_cached_rules', {'rule_cache_enabled': lambda: False})
        fn = load(path, 'load_crossfield_rules',
                  {'_load_crossfield_rules_uncached': uncached, '_cached_rules': cached})
        self.assertEqual(fn(), [])
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn()
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor)

    def test_category_summary_timeout_does_not_drop_rule(self):
        path = 'apps/dx/dx_layer3/category_spec/services.py'
        fn = load(path, 'get_rules_summary', {'validate_table_name': lambda _: None, 'log_error': lambda _: None})
        rule = {'section_code': 'test', 'table_name': 'example', 'query': 'SELECT 1'}
        cursor = Mock(); cursor.execute.side_effect = Cancelled()
        with dx_statement_timeout(20), self.assertRaises(Cancelled): fn(cursor, '2026-12-02', 'test', [rule])
        cursor.connection.rollback.assert_called_once()
        cursor.execute.side_effect = ValueError('ordinary')
        with dx_statement_timeout(20): self.assertEqual(fn(cursor, '2026-12-02', 'test', [rule]), [])

if __name__ == '__main__': unittest.main()
