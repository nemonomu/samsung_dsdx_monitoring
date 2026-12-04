import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from apps.common import monitoring_cache

class RuleInvalidationTests(unittest.TestCase):
    def test_rule_save_and_delete_invalidate_before_and_after_even_on_failure(self):
        tree=ast.parse(Path('apps/accounts/views.py').read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in ('category_rules_save_api','category_rules_delete_api'):
                node.decorator_list=[]
                env={'json': SimpleNamespace(loads=lambda body: {'id': 1}),
                     'datetime': SimpleNamespace(now=lambda: None),
                     'get_dx_connection': lambda: (_ for _ in ()).throw(RuntimeError('db failed')),
                     'safe_error': lambda exc: 'error'}
                exec(compile(ast.Module(body=[node],type_ignores=[]),'<test>', 'exec'),env)
                with self.subTest(node=node.name), patch.object(monitoring_cache,'invalidate_monitoring_cache') as invalidate:
                    self.assertEqual(env[node.name](SimpleNamespace(body=b'{}')), 'error')
                    self.assertEqual(invalidate.call_count,2)

    def test_successful_rule_delete_invalidates(self):
        tree=ast.parse(Path('apps/accounts/views.py').read_text(encoding='utf-8'))
        node=next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'category_rules_delete_api')
        node.decorator_list=[]
        cursor=SimpleNamespace(execute=lambda *args: None, close=lambda: None)
        conn=SimpleNamespace(cursor=lambda: cursor, commit=lambda: None, close=lambda: None)
        env={'json': SimpleNamespace(loads=lambda body: {'id': 1}), 'get_dx_connection': lambda: conn,
             'safe_error': lambda exc: 'error', 'JsonResponse': lambda data: data}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<test>','exec'),env)
        with patch.object(monitoring_cache,'invalidate_monitoring_cache') as invalidate:
            self.assertEqual(env[node.name](SimpleNamespace(body=b'{}')), {'success': True})
            self.assertEqual(invalidate.call_count,2)
