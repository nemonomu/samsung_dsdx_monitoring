import importlib.util
import sys
import types
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[2]


class SftpLazyImportTests(unittest.TestCase):
    def test_import_and_sftp_calls(self):
        config = types.ModuleType('config.config')
        config.FILE_SERVER_CONFIG = {'host': 'fixture', 'port': 22, 'username': 'u', 'password': 'p', 'upload_path': '/fixture'}
        response = types.ModuleType('apps.common.response')
        response.log_error = MagicMock()
        repo = types.ModuleType('apps.ds.ds_layer4.report.report_repositories')
        repo.get_monitoring_targets = lambda: []
        paramiko = types.ModuleType('paramiko')
        transport = MagicMock()
        sftp = MagicMock()
        sftp.listdir.return_value = []
        paramiko.Transport = MagicMock(return_value=transport)
        paramiko.SFTPClient = types.SimpleNamespace(from_transport=MagicMock(return_value=sftp))

        with patch.dict(sys.modules, {'config.config': config, 'apps.common.response': response,
                                      'apps.ds.ds_layer4.report.report_repositories': repo,
                                      'paramiko': None}):
            report_spec = importlib.util.spec_from_file_location(
                'apps.ds.ds_layer4.report.report_services', ROOT / 'apps/ds/ds_layer4/report/report_services.py')
            report = importlib.util.module_from_spec(report_spec)
            report_spec.loader.exec_module(report)
            adapter_spec = importlib.util.spec_from_file_location(
                'isolated_sftp_adapter', ROOT / 'apps/ds/ds_layer1/fileserver/fileserver_adapters.py')
            adapter = importlib.util.module_from_spec(adapter_spec)
            adapter_spec.loader.exec_module(adapter)
            with patch.dict(sys.modules, {'paramiko': paramiko}):
                self.assertEqual(report.get_file_info_for_date(date(2026, 12, 2)), ({}, []))
                with adapter.FileServerAdapter() as client:
                    self.assertIs(client.sftp, sftp)
                self.assertEqual(paramiko.Transport.call_count, 2)
                self.assertEqual(sftp.close.call_count, 2)
                self.assertEqual(transport.close.call_count, 2)
                response.log_error.assert_not_called()


if __name__ == '__main__':
    unittest.main()
