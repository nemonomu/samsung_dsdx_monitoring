"""Offline checks of the DX read-only flow; no real AWS settings are read."""
import importlib.util
import json
import socket
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


spec = importlib.util.spec_from_file_location('dx_local_server', Path(__file__).with_name('server.py'))
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class FakeClientError(Exception):
    def __init__(self, code):
        self.response = {'Error': {'Code': code}}


class FakeSession:
    def __init__(self, viewer):
        self.viewer = viewer
        self.identity = {'Account': viewer, 'Arn': 'arn:aws:iam::' + viewer + ':user/example'}
        self.calls = []
        self.denied = False
        self.next_page = False
        self.instances = [
            {'Tags': [{'Key': 'Name', 'Value': 'test-running'}], 'State': {'Name': 'running'}},
            {'Tags': [{'Key': 'Name', 'Value': 'test-stopped'}], 'State': {'Name': 'stopped'}},
            {'Tags': [{'Key': 'Name', 'Value': 'test-duplicate'}], 'State': {'Name': 'running'}},
            {'Tags': [{'Key': 'Name', 'Value': 'test-duplicate'}], 'State': {'Name': 'stopped'}},
        ]

    def get_credentials(self):
        return object()

    def client(self, service, **kwargs):
        if service not in ('sts', 'ec2'):
            raise AssertionError('unexpected service')
        return self

    def get_caller_identity(self):
        self.calls.append('identity')
        return self.identity

    def describe_instances(self, **kwargs):
        self.calls.append('describe')
        if self.denied:
            raise FakeClientError('AccessDenied')
        page = {'Reservations': [{'Instances': self.instances}]}
        if self.next_page:
            page['NextToken'] = 'fake-next-page'
        return page

    def get_paginator(self, operation):
        if operation != 'describe_instances':
            raise AssertionError('unexpected operation')
        return self

    def paginate(self, **kwargs):
        return [self.describe_instances()]


class ReadOnlyConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.viewer = '1' * 12
        (self.folder / 'config.json').write_text(json.dumps({
            'targets': [{'name': name, 'region': 'eu-south-2'} for name in
                        ('test-running', 'test-stopped', 'test-duplicate', 'test-missing')] +
                       [{'name': 'other-region', 'region': 'us-east-2'}],
        }), encoding='utf-8')
        (self.folder / 'connection.json').write_text(json.dumps({
            'account_id': self.viewer,
        }), encoding='utf-8')
        self.fake = FakeSession(self.viewer)

        boto3 = types.ModuleType('boto3')
        boto3.Session = lambda **kwargs: self.fake
        botocore = types.ModuleType('botocore')
        botocore.__path__ = []
        config = types.ModuleType('botocore.config')
        config.Config = lambda **kwargs: object()
        session = types.ModuleType('botocore.session')
        session.Session = type('FakeCore', (), {'set_config_variable': lambda *args: None})
        exceptions = types.ModuleType('botocore.exceptions')
        for name in ('ProfileNotFound', 'NoCredentialsError', 'CredentialRetrievalError',
                     'TokenRetrievalError', 'LoginError', 'LoginInsufficientPermissions',
                     'MissingDependencyException', 'EndpointConnectionError', 'ConnectTimeoutError',
                     'ReadTimeoutError', 'ProxyConnectionError', 'SSLError'):
            setattr(exceptions, name, type(name, (Exception,), {}))
        exceptions.ClientError = FakeClientError
        modules = {'boto3': boto3, 'botocore': botocore, 'botocore.config': config,
                   'botocore.session': session, 'botocore.exceptions': exceptions}
        for patcher in (mock.patch.object(server, 'HERE', self.folder),
                        mock.patch.object(server, 'PRIVATE_SETTINGS', self.folder / 'connection.json'),
                        mock.patch.dict(sys.modules, modules),
                        mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network blocked'))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_single_read_is_limited_and_reports_states(self):
        result = server.status(single_read=True)
        self.assertTrue(result['ok'])
        self.assertTrue(result['complete'])
        states = result['servers']
        self.assertEqual(states['test-running']['state'], 'running')
        self.assertEqual(states['test-stopped']['state'], 'stopped')
        self.assertEqual(states['test-duplicate']['state'], 'ambiguous')
        self.assertEqual(states['test-missing']['state'], 'not_found')
        self.assertNotIn('other-region', states)
        self.assertEqual(self.fake.calls, ['identity', 'describe'])

    def test_incomplete_single_page_does_not_claim_unique_results(self):
        self.fake.next_page = True
        result = server.status(single_read=True)
        self.assertFalse(result['complete'])
        self.assertEqual(result['servers']['test-running']['state'], 'not_checked')
        self.assertEqual(result['servers']['test-missing']['state'], 'not_checked')
        self.assertEqual(result['servers']['test-duplicate']['state'], 'ambiguous')
        self.assertEqual(self.fake.calls.count('describe'), 1)

    def test_existing_root_login_still_only_reads_ec2(self):
        self.fake.identity['Arn'] = 'arn:aws:iam::' + self.viewer + ':root'
        self.assertTrue(server.status(single_read=True)['ok'])
        self.assertEqual(self.fake.calls, ['identity', 'describe'])

    def test_wrong_account_does_not_query_ec2(self):
        self.fake.identity['Account'] = '3' * 12
        self.assertEqual(server.status(single_read=True)['code'], 'ACCOUNT_MISMATCH')
        self.assertEqual(self.fake.calls, ['identity'])

    def test_invalid_account_stops_before_aws(self):
        (self.folder / 'connection.json').write_text(json.dumps({
            'account_id': 'not-an-account',
        }), encoding='utf-8')
        self.assertEqual(server.status(single_read=True)['code'], 'CONNECTION_REQUIRED')
        self.assertEqual(self.fake.calls, [])

    def test_read_denied_reports_permission(self):
        self.fake.denied = True
        self.assertEqual(server.status(single_read=True)['code'], 'READ_PERMISSION')
        self.assertEqual(self.fake.calls, ['identity', 'describe'])


if __name__ == '__main__':
    unittest.main()
