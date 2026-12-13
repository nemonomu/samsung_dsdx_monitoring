"""Restart checks use temporary directories, with both cloud clients replaced."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


class ResumeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(server, 'PRIVATE_SETTINGS', root / 'unused.json'))
        self.enterContext(mock.patch.object(server, 'restore_errors', {}))
        self.enterContext(mock.patch.object(server, 'restoring', True))
        self.enterContext(mock.patch.object(server, 'clear_view'))
        self.enterContext(mock.patch.object(server.gcp, 'logout'))
        self.aws_key = next(iter(json.loads((server.HERE / 'monitor_regions.json').read_text(encoding='utf-8'))))
        self.gcp_key = next(iter(server.gcp.ZONES))
        self.aws = self.enterContext(mock.patch.object(server, 'status', return_value={
            'ok': True, 'connected': True, 'servers': {self.aws_key: {'state': 'running'}}}))
        self.google = self.enterContext(mock.patch.object(server.gcp, 'status', return_value={
            'ok': True, 'connected': True, 'servers': {self.gcp_key: {'state': 'stopped'}}}))
        self.enterContext(mock.patch.object(server.subprocess, 'Popen', side_effect=AssertionError('no login prompts')))

    def post(self, path, body=None):
        data = json.dumps(body or {}).encode('utf-8')
        handler = object.__new__(server.Handler)
        handler.path = '/api/' + path
        handler.headers = {'Host': '127.0.0.1:18766', 'Origin': 'http://127.0.0.1:18766',
                           'Content-Type': 'application/json', 'Content-Length': str(len(data))}
        handler.rfile = io.BytesIO(data)
        handler.send_json = mock.Mock()
        handler.do_POST()
        self.assertTrue(handler.send_json.call_args.args[0]['ok'])

    def test_restore_only_approved_targets_once_without_secrets_or_actions(self):
        self.post('status', {'targets': server.aws_targets([self.aws_key])})
        self.post('gcp/status', {'keys': [self.gcp_key]})
        self.assertEqual(server.saved_keys('aws'), [self.aws_key])
        self.assertEqual(server.saved_keys('gcp'), [self.gcp_key])
        self.aws.reset_mock()
        self.google.reset_mock()
        server.restore_connections()
        self.assertFalse(server.restoring)
        self.assertEqual(server.restore_errors, {})
        self.aws.assert_called_once_with(targets=server.aws_targets([self.aws_key]))
        self.google.assert_called_once_with([self.gcp_key])

    def test_each_logout_is_independent_and_persists(self):
        server.remember('aws', [self.aws_key])
        server.remember('gcp', [self.gcp_key])
        self.post('logout')
        server.restore_connections()
        self.aws.assert_not_called()
        self.google.assert_called_once()
        self.post('gcp/logout')
        self.google.reset_mock()
        server.restore_connections()
        self.google.assert_not_called()
        self.aws.assert_not_called()

    def test_stale_or_unregistered_keys_are_ignored(self):
        server.remember('aws', ['removed'])
        server.remember('gcp', ['removed', self.gcp_key, self.gcp_key])
        server.restore_connections()
        self.aws.assert_not_called()
        self.google.assert_called_once_with([self.gcp_key])

    def test_expired_credentials_do_not_interrupt_other_provider(self):
        server.remember('aws', [self.aws_key])
        server.remember('gcp', [self.gcp_key])
        self.aws.return_value = {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': 'expired'}
        server.restore_connections()
        self.assertEqual(server.restore_errors, {'aws': 'expired'})
        self.google.assert_called_once()
        self.assertFalse(server.restoring)
