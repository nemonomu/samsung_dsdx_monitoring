import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from apps.common.db_timeout import dx_statement_timeout, is_read_timeout

class Cancelled(Exception):
    pgcode = '57014'

def functions(path, names, env):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=selected, type_ignores=[]), path, 'exec'), env)
    return env

class SidebarTimeoutTests(unittest.TestCase):
    def test_l3_one_loader_fails_others_and_page_context_survive(self):
        path = 'apps/dx/dx_layer3/common/context.py'
        ts = Mock(side_effect=Cancelled())
        cross = Mock(return_value=[])
        category = Mock(return_value=[{'section_name': '설정된 메뉴'}])
        ts.__name__, cross.__name__, category.__name__ = 'ts', 'cross', 'category'
        env = {'monitoring_cached_value': lambda namespace, identity, loader: loader(),
               'is_read_timeout': is_read_timeout, 'load_timeseries_rules': ts,
               'load_crossfield_rules': cross, 'load_category_rules': category,
               'LAYER_CONTEXT': {}, 'SECTION_TITLES': {}}
        for name in ('TSE', 'SIEL', 'SEG', 'SEM', 'SEDA', 'SEUK', 'SEIB'):
            env[name + '_SOURCE_CONFIG'] = {}
        functions(path, {'_load_sidebar_rules', '_get_sidebar_items', '_build_sidebar_groups', 'build_context'}, env)
        with dx_statement_timeout(20):
            result = env['build_context']('dashboard', SimpleNamespace(GET={'date':'2026-12-02'}))
        self.assertTrue(result['sidebar_unavailable'])
        self.assertIn('설정된 메뉴', result['sidebar_items']['category_spec'])
        self.assertTrue(result['sidebar_groups'])
        self.assertEqual(result['target_date'], '2026-12-02')
        self.assertEqual((ts.call_count, cross.call_count, category.call_count), (1, 1, 1))
        ts.side_effect = ValueError('ordinary')
        with dx_statement_timeout(20):
            self.assertTrue(env['build_context']('dashboard', SimpleNamespace(GET={}))['sidebar_unavailable'])

    def test_l2_timeout_keeps_page_context_other_errors_propagate(self):
        path = 'apps/dx/dx_layer2/common/context.py'
        loader = Mock(side_effect=Cancelled())
        groups = Mock(return_value=[])
        env = {'is_read_timeout': is_read_timeout, 'get_sidebar_items': loader,
               'build_sidebar_groups': groups, 'LAYER_CONTEXT': {}, 'SECTION_TITLES': {}}
        functions(path, {'build_context'}, env)
        with dx_statement_timeout(20):
            result = env['build_context']('null_validation', SimpleNamespace(GET={'date':'2026-12-02'}))
        self.assertTrue(result['sidebar_unavailable'])
        self.assertEqual(result['target_date'], '2026-12-02')
        groups.assert_not_called()
        loader.side_effect = ValueError('ordinary')
        with dx_statement_timeout(20), self.assertRaises(ValueError):
            env['build_context']('null_validation', SimpleNamespace(GET={}))

    def test_both_base_templates_include_visible_notice(self):
        for layer in ('layer2', 'layer3'):
            text = Path(f'apps/dx/dx_{layer}/templates/base_{layer}.html').read_text(encoding='utf-8')
            self.assertIn('{% if sidebar_unavailable %}', text)
            self.assertIn('role="alert"', text)
            self.assertIn('사이드바 메뉴를 불러오지 못했습니다', text)

if __name__ == '__main__': unittest.main()
