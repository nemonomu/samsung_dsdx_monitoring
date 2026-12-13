"""Offline EC2 lookup and control checks. No actual AWS credentials are used."""
import io
import json
import socket
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import server


class FakeSession:
    def __init__(self):
        self.account = '1' * 12
        self.calls = []
        self.failed_region = None
        self.instances = {
            'eu-south-2': [self.instance('sample-a', 'a', 'stopped')],
            'us-east-2': [self.instance('sample-b', 'b', 'running')],
        }

    @staticmethod
    def instance(name, digit, state):
        return {'InstanceId': 'i-' + digit * 17, 'Tags': [{'Key': 'Name', 'Value': name}],
                'State': {'Name': state}}

    def client(self, service, region_name, config):
        if service == 'sts':
            return self
        if service != 'ec2':
            raise AssertionError('unexpected service')
        return FakeEC2(self, region_name)

    def get_caller_identity(self):
        self.calls.append('identity')
        return {'Account': self.account}


class FakeEC2:
    def __init__(self, session, region):
        self.session, self.region = session, region

    def describe_regions(self):
        return {'Regions': [{'RegionName': region} for region in self.session.instances]}

    def get_paginator(self, operation):
        if operation != 'describe_instances':
            raise AssertionError('unexpected operation')
        return self

    def paginate(self, Filters):
        self.session.calls.append('read')
        if self.region == self.session.failed_region:
            raise RuntimeError('fake region failure')
        names = Filters[0]['Values']
        found = [item for item in self.session.instances[self.region]
                 if item['Tags'][0]['Value'] in names]
        return [{'Reservations': [{'Instances': found}]}]

    def describe_instances(self, InstanceIds):
        self.session.calls.append('recheck')
        found = [item for item in self.session.instances[self.region] if item['InstanceId'] in InstanceIds]
        return {'Reservations': [{'Instances': found}]}

    def start_instances(self, InstanceIds):
        self.session.calls.append('start')

    def stop_instances(self, InstanceIds):
        self.session.calls.append('stop')


class Ec2ControlTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSession()
        self.targets = [
            {'key': 'one', 'names': ['sample-a'], 'region': 'eu-south-2'},
            {'key': 'shared', 'names': ['sample-a'], 'region': 'eu-south-2'},
            {'key': 'two', 'names': ['sample-b'], 'region': 'us-east-2'},
            {'key': 'missing', 'names': ['missing'], 'region': 'us-east-2'},
        ]
        boto3 = types.ModuleType('boto3')
        boto3.Session = lambda **kwargs: self.fake
        botocore = types.ModuleType('botocore')
        botocore.__path__ = []
        config = types.ModuleType('botocore.config')
        config.Config = lambda **kwargs: object()
        session = types.ModuleType('botocore.session')
        session.Session = type('FakeCore', (), {'set_config_variable': lambda *args: None})
        modules = {'boto3': boto3, 'botocore': botocore, 'botocore.config': config,
                   'botocore.session': session}
        self.worker = mock.Mock()
        for patcher in (mock.patch.object(server, 'server_links', {}),
                        mock.patch.object(server, 'last_view', {}),
                        mock.patch.object(server, 'Thread', self.worker),
                        mock.patch.object(server, 'load_connection_settings', return_value={'account_id': self.fake.account}),
                        mock.patch.dict(sys.modules, modules),
                        mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('network blocked'))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def lookup(self):
        return server.lookup_screen_servers(self.fake, object(), self.targets, self.fake.account)

    def test_all_names_are_matched_and_shared_server_counted_once(self):
        result = self.lookup()
        self.assertTrue(result['ok'])
        self.assertEqual(result['summary'], {'total': 2, 'running': 1, 'stopped': 1})
        self.assertEqual(result['servers']['one']['state'], 'stopped')
        self.assertEqual(result['servers']['shared']['state'], 'stopped')
        self.assertEqual(result['servers']['two']['state'], 'running')
        self.assertEqual(result['servers']['missing']['state'], 'not_found')
        self.assertNotIn('start', self.fake.calls)
        self.assertNotIn('stop', self.fake.calls)

    def test_duplicate_names_are_never_controllable(self):
        self.fake.instances['eu-south-2'].append(self.fake.instance('sample-a', 'c', 'running'))
        result = self.lookup()
        self.assertEqual(result['servers']['one']['state'], 'ambiguous')
        self.assertNotIn('one', server.server_links)

    def test_only_registered_regions_are_read(self):
        self.fake.instances['us-east-2'].append(self.fake.instance('sample-a', 'c', 'running'))
        self.targets.append({'key': 'ignored', 'names': ['sample-x'], 'region': 'me-south-1'})
        self.targets.append({'key': 'empty', 'names': ['sample-x']})
        result = self.lookup()
        self.assertEqual(self.fake.calls.count('read'), 2)
        self.assertFalse(result['partial'])
        self.assertEqual(result['servers']['one']['region'], 'eu-south-2')
        self.assertNotIn('ignored', server.server_links)

    def test_return_to_view_uses_only_cached_public_fields_and_logout_clears_access(self):
        self.lookup()
        before = list(self.fake.calls)
        view = server.cached_view()
        self.assertTrue(view['connected'])
        self.assertEqual(view['servers']['one']['state'], 'stopped')
        self.assertNotIn(self.fake.account, json.dumps(view))
        self.assertNotIn('i-' + 'a' * 17, json.dumps(view))
        server.clear_view()
        self.assertFalse(server.cached_view()['connected'])
        self.assertFalse(server.server_links)
        self.assertEqual(before, self.fake.calls)

    def test_expiry_invalidates_previous_targets(self):
        self.lookup()
        server.last_view['expires_at'] = 1
        self.assertFalse(server.cached_view()['connected'])
        self.assertFalse(server.server_links)

    def test_transition_waits_out_old_state_and_updates_related_rows(self):
        self.lookup()
        server.control_instance({'key':'two', 'action':'stop', 'region':'us-east-2', 'confirmed':True})
        self.assertTrue(server.cached_view()['servers']['two']['watching'])
        worker = self.worker.call_args.kwargs
        def tick(_):
            if 'poll' in self.fake.calls:
                self.fake.instances['us-east-2'][0]['State']['Name']='stopped'
            self.fake.calls.append('poll')
        with mock.patch.object(server.time, 'sleep', side_effect=tick):
            worker['target'](*worker['args'])
        entry = server.cached_view()['servers']['two']
        self.assertEqual(entry['state'], 'stopped')
        self.assertTrue(entry['control'])
        self.assertFalse(entry['watching'])
        self.assertEqual(self.fake.calls.count('stop'), 1)
        self.assertEqual(self.fake.calls.count('poll'), 2)

    def test_logged_out_transition_does_not_resume(self):
        self.lookup()
        server.control_instance({'key':'one', 'action':'start', 'region':'eu-south-2', 'confirmed':True})
        self.assertEqual(server.cached_view()['servers']['shared']['state'], 'pending')
        worker = self.worker.call_args.kwargs
        server.clear_view()
        with mock.patch.object(server.time, 'sleep'):
            worker['target'](*worker['args'])
        self.assertEqual(self.fake.calls.count('recheck'), 1)
        self.assertFalse(server.cached_view()['connected'])

    @mock.patch.object(server.subprocess, 'Popen')
    def test_rdp_uses_only_verified_running_instance_address(self, launch):
        self.lookup()
        request = {'key':'two', 'action':'rdp', 'region':'us-east-2', 'confirmed':True,
                   'host':'invalid'}
        self.assertFalse(server.control_instance(request)['ok'])
        launch.assert_not_called()
        self.fake.instances['us-east-2'][0]['PublicIpAddress']='192.0.2.9'
        self.assertTrue(server.control_instance(request)['ok'])
        executable, filename, prompt = launch.call_args.args[0]
        config = Path(filename)
        self.addCleanup(config.unlink, missing_ok=True)
        self.assertEqual(Path(executable).name, 'mstsc.exe')
        self.assertEqual(prompt, '/prompt')
        self.assertEqual(config.suffix, '.rdp')
        self.assertEqual(config.read_text(encoding='utf-16').splitlines(), [
            'full address:s:192.0.2.9', 'username:s:Administrator'])
        cleanup = self.worker.call_args.kwargs
        cleanup['target'](*cleanup['args'])
        launch.return_value.wait.assert_called_once()
        self.assertFalse(config.exists())
        self.assertFalse(server.control_instance({**request,'key':'one','region':'eu-south-2'})['ok'])
        self.assertEqual(launch.call_count, 1)
        self.assertNotIn('start', self.fake.calls)
        self.assertNotIn('stop', self.fake.calls)

    @mock.patch.object(server.subprocess, 'Popen', side_effect=OSError)
    def test_rdp_launch_failure_removes_temporary_file(self, launch):
        self.assertFalse(server.open_rdp({'PrivateIpAddress': '192.0.2.10'}, provider='aws')['ok'])
        self.assertFalse(Path(launch.call_args.args[0][1]).exists())

    def test_partial_region_read_reports_unavailable_names(self):
        self.fake.failed_region = 'us-east-2'
        result = self.lookup()
        self.assertTrue(result['partial'])
        self.assertEqual(result['servers']['one']['state'], 'stopped')
        self.assertTrue(result['servers']['one']['control'])
        self.assertEqual(result['servers']['two']['state'], 'unknown')
        self.assertNotIn('two', server.server_links)

    def test_control_requires_explicit_confirmation(self):
        self.lookup()
        result = server.control_instance({'key': 'one', 'action': 'start', 'region': 'eu-south-2'})
        self.assertFalse(result['ok'])
        self.assertNotIn('start', self.fake.calls)

    def test_start_rechecks_exact_target_and_cannot_repeat(self):
        self.lookup()
        result = server.control_instance({'key': 'one', 'action': 'start', 'region': 'eu-south-2', 'confirmed': True})
        self.assertTrue(result['ok'])
        self.assertEqual(result['state'], 'pending')
        self.assertEqual(set(result['keys']), {'one', 'shared'})
        self.assertEqual(self.fake.calls.count('start'), 1)
        self.assertFalse(server.control_instance({'key': 'one', 'action': 'start', 'region': 'eu-south-2', 'confirmed': True})['ok'])
        self.assertEqual(self.fake.calls.count('start'), 1)

    def test_stop_rechecks_a_running_server(self):
        self.lookup()
        result = server.control_instance({'key': 'two', 'action': 'stop', 'region': 'us-east-2', 'confirmed': True})
        self.assertTrue(result['ok'])
        self.assertEqual(result['state'], 'stopping')
        self.assertEqual(self.fake.calls.count('stop'), 1)
        self.assertNotIn('start', self.fake.calls)

    def test_changed_server_name_never_sends_control(self):
        self.lookup()
        self.fake.instances['eu-south-2'][0]['Tags'][0]['Value'] = 'changed-name'
        self.assertFalse(server.control_instance({'key': 'one', 'action': 'start', 'region': 'eu-south-2', 'confirmed': True})['ok'])
        self.assertNotIn('start', self.fake.calls)

    def test_changed_state_or_account_never_starts_server(self):
        self.lookup()
        self.fake.instances['eu-south-2'][0]['State']['Name'] = 'running'
        self.assertFalse(server.control_instance({'key': 'one', 'action': 'start', 'region': 'eu-south-2', 'confirmed': True})['ok'])
        self.assertNotIn('start', self.fake.calls)
        self.fake.account = '2' * 12
        self.assertFalse(server.control_instance({'key': 'one', 'action': 'stop', 'region': 'eu-south-2', 'confirmed': True})['ok'])
        self.assertNotIn('stop', self.fake.calls)

    def test_invalid_wildcard_name_is_rejected(self):
        self.assertFalse(server.valid_targets([{'key': 'bad', 'names': ['sample*']}]))

    def test_browser_cannot_add_a_different_target_to_a_registered_key(self):
        regions = json.loads((server.HERE / 'monitor_regions.json').read_text(encoding='utf-8'))
        key = next(iter(regions))
        name = json.loads(key)[1]
        target = {'key': key, 'names': [name], 'region': regions[key]}
        self.assertTrue(server.registered_targets([target]))
        self.assertFalse(server.registered_targets([{**target, 'names': [name, 'other']}]))
        self.assertFalse(server.registered_targets([{**target, 'region': 'me-south-1'}]))

    def test_wrong_region_never_sends_control(self):
        self.lookup()
        result = server.control_instance({'key': 'one', 'action': 'start', 'region': 'us-east-2', 'confirmed': True})
        self.assertFalse(result['ok'])
        self.assertNotIn('start', self.fake.calls)

    def test_cross_origin_control_request_is_rejected(self):
        handler = object.__new__(server.Handler)
        handler.path = '/api/control'
        handler.headers = {'Host': '127.0.0.1:18766', 'Origin': 'https://example.invalid',
                           'Content-Type': 'application/json'}
        handler.send_error = mock.Mock()
        with mock.patch.object(server, 'control_instance') as control:
            handler.do_POST()
        handler.send_error.assert_called_once_with(403)
        control.assert_not_called()

    def test_local_control_is_forwarded_only_after_json_check(self):
        handler = object.__new__(server.Handler)
        data = json.dumps({'key': 'one', 'action': 'start', 'confirmed': True}).encode('utf-8')
        handler.path = '/api/control'
        handler.headers = {'Host': '127.0.0.1:18766', 'Origin': 'http://127.0.0.1:18766',
                           'Content-Type': 'application/json', 'Content-Length': str(len(data))}
        handler.rfile = io.BytesIO(data)
        handler.send_json = mock.Mock()
        with mock.patch.object(server, 'control_instance', return_value={'ok': True}) as control:
            handler.do_POST()
        control.assert_called_once()
        handler.send_json.assert_called_once_with({'ok': True})


if __name__ == '__main__':
    unittest.main()
