import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class Ec2LazyBotoTests(unittest.TestCase):
    def test_optional_dependency_and_client(self):
        config = types.ModuleType('config.config')
        config.SSM_CONFIG = {'access_key': 'fixture', 'secret_key': 'fixture'}
        path = Path(__file__).resolve().parents[2] / 'apps/ds/ds_infra/ec2/ec2_adapters.py'
        spec = importlib.util.spec_from_file_location('isolated_ec2_adapter', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'config.config': config, 'boto3': None}):
            spec.loader.exec_module(module)
            self.assertFalse(module.HAS_BOTO3)
            adapter = module.EC2Adapter('fixture-region')
            adapter.connect()
            self.assertEqual(adapter.describe_instances(['i-fixture']),
                             {'i-fixture': {'state': 'unknown', 'name': ''}})
            boto3 = types.ModuleType('boto3')
            boto3.client = MagicMock()
            with patch.dict(sys.modules, {'boto3': boto3}):
                self.assertTrue(module.HAS_BOTO3)
                adapter.connect()
                self.assertIs(adapter.client, boto3.client.return_value)
                boto3.client.assert_called_once_with(
                    'ec2', region_name='fixture-region',
                    aws_access_key_id='fixture', aws_secret_access_key='fixture')
                adapter.close()
                self.assertIsNone(adapter.client)


if __name__ == '__main__':
    unittest.main()
