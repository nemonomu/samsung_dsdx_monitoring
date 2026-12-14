"""Offline tests. Neither gcloud nor Remote Desktop is started."""
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import gcp
import server


class GcpTests(unittest.TestCase):
    def setUp(self):
        gcp.logout()
        self.addCleanup(gcp.logout)
        self.key = next(iter(gcp.ZONES))
        self.zone = gcp.ZONES[self.key]
        self.state = 'TERMINATED'
        self.vm_id = '110'
        self.rdp = mock.Mock(return_value={'ok': True})
        self.run = self.patch(gcp.subprocess, 'run', side_effect=self.cli)
        self.patch(gcp.subprocess, 'Popen', side_effect=AssertionError('no launches'))
        self.worker = self.patch(gcp, 'Thread')
        self.project = self.patch(gcp, 'project', return_value='dx-sample')

    def patch(self, obj, name, **kwargs):
        patcher = mock.patch.object(obj, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def cli(self, args, **kwargs):
        self.assertFalse(kwargs['shell'])
        self.assertIn('--project=dx-sample', args)
        self.assertEqual(args[1:3], ['compute', 'instances'])
        if args[3] != 'describe':
            self.assertIn('--async', args)
            return subprocess.CompletedProcess(args, 0, b'', b'')
        nic = {'networkIP': '10.0.0.1', 'accessConfigs': [{'natIP': '192.0.2.1'}]}
        vm = {'id': self.vm_id, 'zone': 'zones/'+args[5].split('=')[1], 'name': args[4],
              'status': self.state, 'networkInterfaces': [nic]}
        return subprocess.CompletedProcess(args, 0, json.dumps(vm).encode(), b'')

    def act(self, action, **extra):
        return gcp.control({'key': self.key, 'action': action, 'region': self.zone,
                            'confirmed': True, **extra}, self.rdp)

    def test_only_registered_vms_expose_state_without_addresses(self):
        data = gcp.status(list(gcp.ZONES))
        self.assertTrue(data['connected'])
        self.assertEqual(len(data['servers']), 3)
        for entry in data['servers'].values():
            self.assertEqual(entry['state'], 'stopped')
            self.assertEqual(set(entry), {'state','region','control','watching'})
        self.assertNotIn('dx-sample', json.dumps(data))
        self.assertFalse(gcp.status(['other'])['ok'])
        self.assertEqual(self.run.call_count, 3)
        gcp.logout()
        self.assertFalse(self.act('start')['ok'])

    def test_only_confirmed_expected_state_and_zone_can_act(self):
        gcp.status([self.key])
        self.assertFalse(self.act('rdp')['ok'])
        self.assertFalse(self.act('stop')['ok'])
        self.assertFalse(self.act('start', confirmed=False)['ok'])
        self.assertFalse(self.act('start', region='other')['ok'])
        self.assertFalse(self.act('start', key='not-registered')['ok'])
        self.assertFalse(self.act('collect')['ok'])
        self.assertEqual(self.run.call_count, 1)
        self.rdp.assert_not_called()

    def test_cannot_control_replaced_instance_or_different_project(self):
        gcp.status([self.key])
        self.vm_id = '111'
        self.assertFalse(self.act('start')['ok'])
        gcp.status([self.key])
        self.project.return_value = 'changed-project'
        self.assertFalse(self.act('start')['ok'])
        self.assertTrue(all(c.args[0][3] == 'describe' for c in self.run.call_args_list))

    def test_start_stop_and_refresh_use_one_target(self):
        gcp.status([self.key])
        for action, intermediate, end, final in [('start','pending','RUNNING','running'),
                                                  ('stop','stopping','TERMINATED','stopped')]:
            self.assertEqual(self.act(action)['state'], intermediate)
            self.assertFalse(self.act(action)['ok'])
            self.assertTrue(gcp.session()['servers'][self.key]['watching'])
            self.state = end
            worker = self.worker.call_args.kwargs
            with mock.patch.object(gcp.time, 'sleep'):
                worker['target'](*worker['args'])
            self.assertEqual(gcp.session()['servers'][self.key]['state'], final)
        self.assertEqual([c.args[0][3] for c in self.run.call_args_list],
                         ['describe','describe','start','describe','describe','stop','describe'])
        for call in self.run.call_args_list:
            self.assertEqual(call.args[0][4:6], [json.loads(self.key)[2], '--zone='+self.zone])

    def test_rdp_uses_verified_address_and_never_resets_credentials(self):
        self.state = 'RUNNING'
        gcp.status([self.key])
        self.assertTrue(self.act('rdp', host='invalid')['ok'])
        self.rdp.assert_called_once_with({'PublicIpAddress':'192.0.2.1', 'PrivateIpAddress':'10.0.0.1'},
                                         provider='gcp', windows_user='')
        self.assertEqual([c.args[0][3] for c in self.run.call_args_list], ['describe','describe'])

    def test_gcp_rdp_prefills_the_aws_default_when_no_name_was_saved(self):
        self.state = 'RUNNING'
        gcp.status([self.key])
        self.rdp = server.open_rdp
        launch = self.patch(server.subprocess, 'Popen')
        self.patch(server, 'Thread')
        result = self.act('rdp', provider='aws', host='192.0.2.99')
        self.assertTrue(result['ok'])
        self.assertIn('Win+V', result['message'])
        executable, filename, prompt = launch.call_args.args[0]
        config = Path(filename)
        self.addCleanup(config.unlink, missing_ok=True)
        self.assertEqual(Path(executable).name, 'mstsc.exe')
        self.assertEqual(prompt, '/prompt')
        self.assertEqual(config.read_text(encoding='utf-16').splitlines(),
                         ['full address:s:192.0.2.1', 'username:s:Administrator'])
        self.assertFalse(launch.call_args.kwargs['shell'])
        self.assertEqual([c.args[0][3] for c in self.run.call_args_list], ['describe', 'describe'])

    def test_rdp_prefills_only_the_windows_name_on_this_pc(self):
        self.state = 'RUNNING'
        gcp.status([self.key])
        self.rdp = server.open_rdp
        launch = self.patch(server.subprocess, 'Popen')
        self.patch(server, 'Thread')
        result = self.act('rdp', windows_user='demo-user')
        self.assertTrue(result['ok'])
        config = Path(launch.call_args.args[0][1])
        self.addCleanup(config.unlink, missing_ok=True)
        self.assertEqual(config.read_text(encoding='utf-16').splitlines(),
                         ['full address:s:192.0.2.1', 'username:s:demo-user'])
        self.assertNotIn('demo-user', str((self.run.call_args_list, gcp.session(), result)))
        self.assertEqual(launch.call_args.args[0][-1], '/prompt')

    def test_invalid_windows_names_cannot_add_rdp_settings(self):
        for value in [None, False, ['example'], ' x', 'x' * 257, 'test:name', 'x\r\nsetting',
                      'x\x00y', 'x\u2028y', 'x\ud800y']:
            with self.subTest(value=value):
                result = server.open_rdp({'PrivateIpAddress': '192.0.2.1'}, provider='gcp', windows_user=value)
                self.assertFalse(result['ok'])
        self.run.assert_not_called()

    def test_one_expired_lookup_keeps_other_servers_and_marks_each_failure(self):
        keys = list(gcp.ZONES)
        def lookup(action, key, project):
            if key == keys[0]:
                raise gcp.CloudError('DENIED')
            if key == keys[1]:
                raise gcp.CloudError('LOGIN_REQUIRED')
            return {'id': '110', 'state': 'running'}

        with mock.patch.object(gcp, 'compute', side_effect=lookup):
            view = gcp.status(keys)
        self.assertTrue(view['connected'])
        self.assertEqual(view['code'], 'LOGIN_REQUIRED')
        self.assertEqual([view['servers'][key]['state'] for key in keys],
                         ['denied', 'login_required', 'running'])
        self.assertEqual([view['servers'][key]['control'] for key in keys], [False, False, True])

    def test_refresh_failure_disables_previous_controls_and_hides_cli_details(self):
        gcp.status([self.key])
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 1, b'', b'example detail: gcloud auth login')
        view = gcp.status([self.key])
        self.assertEqual(view['code'], 'LOGIN_REQUIRED')
        self.assertEqual(view['servers'][self.key]['state'], 'login_required')
        self.assertNotIn('example detail', json.dumps(view))
        self.assertFalse(self.act('start')['ok'])

    def test_cross_origin_request_rejected(self):
        handler = object.__new__(server.Handler)
        handler.path = '/api/gcp/control'
        handler.headers = {'Host':'127.0.0.1:18766', 'Origin':'https://example.invalid',
                           'Content-Type':'application/json', 'Content-Length':'2'}
        handler.rfile = io.BytesIO(b'{}')
        handler.send_error = mock.Mock()
        handler.do_POST()
        handler.send_error.assert_called_once_with(403)
        self.run.assert_not_called()
