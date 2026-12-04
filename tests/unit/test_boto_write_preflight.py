import ast
import inspect
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
WRITE_FUNCTIONS = {
    'apps/accounts/views.py': ('document_categories_create', 'document_categories_update',
        'document_categories_delete', 'ds_document_categories_create',
        'ds_document_categories_update', 'ds_document_categories_delete'),
    'apps/common/ds/files.py': ('ds_cleanup_orphan_files',),
    'apps/ds/ds_document/document/document_services.py': ('create_document', 'update_document', 'delete_document', 'delete_file'),
    'apps/dx/dx_document/document/document_services.py': ('cleanup_orphan_files', 'create_document', 'update_document', 'delete_document', 'delete_file'),
    'apps/ds/ds_layer4/screenshot/screenshot_services.py': ('delete_screenshots', 'trigger_screenshot_capture'),
}


class BotoWritePreflightTests(unittest.TestCase):
    def test_missing_boto3_fails_before_any_write_or_success(self):
        # Compile the actual function bodies without their web decorators; no DB is present.
        for filename, names in WRITE_FUNCTIONS.items():
            tree = ast.parse((ROOT / filename).read_text(encoding='utf8'))
            functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
            for name in names:
                node = functions[name]
                node.decorator_list = []
                module = ast.Module(body=[node], type_ignores=[])
                namespace = {}
                exec(compile(module, filename, 'exec'), namespace)
                function = namespace[node.name]
                args = [None for p in inspect.signature(function).parameters.values()
                        if p.default is inspect.Parameter.empty]
                with self.subTest(filename=filename, function=node.name):
                    with patch.dict(sys.modules, {'boto3': None}):
                        with self.assertRaises(ModuleNotFoundError) as error:
                            function(*args)
                        self.assertEqual(error.exception.name, 'boto3')


if __name__ == '__main__':
    unittest.main()
