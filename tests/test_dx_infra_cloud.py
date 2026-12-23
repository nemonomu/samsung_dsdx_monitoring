"""Offline integration tests of the actual site routes, with both SDK transports stubbed."""
import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from google.auth import external_account
from google.auth.exceptions import DefaultCredentialsError, RefreshError
from google.oauth2 import service_account

from tests.test_dx_infra_simulation import account_urls, FakeUserMiddleware
from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings
from django.urls import include, path

from apps.dx.dx_infra import cloud, rdp

urlpatterns = [
    path('accounts/', include(account_urls, namespace='accounts')),
    path('dx/infra/', include('apps.dx.dx_infra.urls', namespace='dx_infra')),
]
BASE = '/dx/infra/'
ACCOUNT = '1' * 12
AWS_KEY = next(iter(cloud.AWS))
REGION = cloud.AWS[AWS_KEY]['region']
GCP_KEY = next(iter(cloud.ZONES))
ZONE = cloud.ZONES[GCP_KEY]


class RestrictedUserMiddleware(FakeUserMiddleware):
    def __call__(self, request):
        request.user = SimpleNamespace(is_authenticated=request.path.endswith('/session/'),
                                       is_staff=False, is_superuser=False,
                                       profile=SimpleNamespace(can_access_dx=False))
        return self.get_response(request)


class ColleagueMiddleware(FakeUserMiddleware):
    can_access_dx = True

    def __call__(self, request):
        request.user = SimpleNamespace(pk=2, is_authenticated=True, is_staff=False, is_superuser=False,
                                       profile=SimpleNamespace(can_access_dx=self.can_access_dx))
        return self.get_response(request)


MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'tests.test_dx_infra_simulation.FakeUserMiddleware',
    'apps.accounts.middleware.LoginRequiredMiddleware',
    'apps.common.monitoring_cache.MonitoringCacheInvalidationMiddleware',
]


class RdpNegotiationTests(SimpleTestCase):
    @patch('apps.dx.dx_infra.rdp.ssl.SSLContext')
    @patch('apps.dx.dx_infra.rdp.socket.create_connection')
    def test_certificate_probe_requires_nla_and_sends_no_credentials(self, connect, context):
        sock = connect.return_value.__enter__.return_value
        stream = sock.makefile.return_value.__enter__.return_value
        stream.read.return_value = bytes.fromhex('030000130ed000001234000200080002000000')
        tls = context.return_value.wrap_socket.return_value.__enter__.return_value
        tls.getpeercert.return_value = b'der'
        self.assertEqual(rdp._peer_certificate('192.0.2.10'), b'der')
        sock.sendall.assert_called_once_with(bytes.fromhex('030000130ee000000000000100080003000000'))
        for reply in (b'', stream.read.return_value[:-4] + bytes(4)):
            stream.read.return_value = reply
            with self.assertRaises(cloud.CloudError):
                rdp._peer_certificate('192.0.2.10')
        context.return_value.wrap_socket.assert_called_once()


@override_settings(ROOT_URLCONF=__name__, MIDDLEWARE=MIDDLEWARE,
                   SESSION_ENGINE='django.contrib.sessions.backends.cache',
                   DX_INFRA_AWS_ACCOUNT_ID=ACCOUNT, DX_INFRA_GCP_PROJECT='project-offline')
class WebsiteTests(SimpleTestCase):
    def mock(self, name, **kwargs):
        mocker = patch(name, **kwargs)
        self.addCleanup(mocker.stop)
        return mocker.start()

    def setUp(self):
        self.saved_password = self.mock('apps.dx.dx_infra.passwords.get', return_value='already-verified')
        self.verify_password = self.mock('apps.dx.dx_infra.cloud_views.verify_password', return_value=True)
        self.save_password = self.mock('apps.dx.dx_infra.passwords.save')
        self.signer = self.mock('apps.dx.dx_infra.rdp.GATEWAY_KEY')
        self.signer.read_bytes.return_value = b'45' * 16
        self.gcp_user = self.mock('apps.dx.dx_infra.rdp.GCP_WINDOWS_USER')
        self.gcp_user.read_bytes.return_value = b'test_windows'
        self.network = self.mock('socket.socket.connect', side_effect=AssertionError('No network in tests'))
        self.invalidate = self.mock('apps.common.monitoring_cache.invalidate_monitoring_cache')
        self.aws = self.mock('boto3.Session').return_value
        self.aws.get_credentials.return_value.method = 'iam-role'
        self.ec2 = self.aws.client.return_value
        self.ec2.get_caller_identity.return_value = {'Account': ACCOUNT}
        self.vm = {'InstanceId': 'i-' + 'a' * 17, 'State': {'Name': 'stopped'},
                   'PublicIpAddress': '192.0.2.10',
                   'Tags': [{'Key': 'Name', 'Value': cloud.AWS[AWS_KEY]['names'][0]}]}
        self.group = {'Reservations': [{'Instances': [self.vm]}]}
        self.ec2.get_paginator.return_value.paginate.return_value = [self.group]
        self.ec2.describe_instances.return_value = self.group
        self.vm['LaunchTime'] = datetime(2024, 12, 23, 0, 44, 29, tzinfo=timezone.utc)
        self.cert = self.mock('apps.dx.dx_infra.rdp._peer_certificate', return_value=b'current-cert')
        now = datetime.now(timezone.utc)
        self.validity = SimpleNamespace(not_valid_before_utc=now - timedelta(days=1),
                                        not_valid_after_utc=now + timedelta(days=1))
        self.mock('apps.dx.dx_infra.rdp.x509.load_der_x509_certificate', return_value=self.validity)
        self.console = {'InstanceId': self.vm['InstanceId'], 'Output': self.log_line(b'current-cert')}
        self.ec2.get_console_output.return_value = self.console
        self.adc = self.mock('google.auth.default')
        self.adc.return_value = (Mock(spec=service_account.Credentials), 'project-detected')
        self.google = self.mock('google.auth.transport.requests.AuthorizedSession').return_value
        self.gvm = {'name': json.loads(GCP_KEY)[2], 'zone': 'zones/' + ZONE,
                    'id': '42', 'status': 'TERMINATED', 'networkInterfaces': [{'networkIP': '192.0.2.20'}]}
        self.google.get.return_value.json.return_value = self.gvm
        self.google.get.return_value.status_code = 200
        self.google.post.return_value.status_code = 200
        self.google.post.return_value.json.return_value = {}
        self.client = Client(enforce_csrf_checks=True)
        self.page = self.client.get(BASE)
        self.token = self.client.cookies['csrftoken'].value

    def tearDown(self):
        self.network.assert_not_called()
        self.invalidate.assert_not_called()

    def post(self, path, **payload):
        return self.client.post(BASE + 'api/' + path + '/', data=json.dumps(payload),
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token,
                                secure=True, HTTP_ORIGIN='https://testserver')

    def control(self, action, provider='aws', **extra):
        key, zone = (GCP_KEY, ZONE) if provider == 'gcp' else (AWS_KEY, REGION)
        data = {'action': action, 'key': key, 'region': zone, 'confirmed': True, **extra}
        return self.post(provider + '/control', **data)

    def session(self):
        return self.client.get(BASE + 'api/session/').json()

    @staticmethod
    def log_line(der):
        return '2024/12/23 00:44:51Z: RDPCERTIFICATE-THUMBPRINT: ' + hashlib.sha1(der).hexdigest().upper()

    def fingerprint(self):
        return 'sha256:' + hashlib.sha256(self.cert.return_value).digest().hex(':')

    def assert_launch(self, result, provider, host):
        self.assertNotIn('Content-Disposition', result)
        view = result.json()
        self.assertTrue(view['ok'])
        url = urlsplit(view['launch_url'])
        self.assertEqual(('', '', '/guacamole/', ''), url[:4])
        self.assertIn('no-store', result['Cache-Control'])
        self.assertNotIn('test_windows', view['launch_url'])
        grant = parse_qs(url.fragment.removeprefix('/?'))['data'][0]
        key = b'E' * 16
        cipher = Cipher(algorithms.AES(key), modes.CBC(bytes(16))).decryptor()
        padded = cipher.update(base64.b64decode(grant, validate=True)) + cipher.finalize()
        unpad = padding.PKCS7(128).unpadder()
        signed = unpad.update(padded) + unpad.finalize()
        self.assertEqual(signed[:32], hmac.digest(key, signed[32:], 'sha256'))
        data = json.loads(signed[32:])
        self.assertEqual(data['username'], '')
        self.assertAlmostEqual(data['expires'] / 1000, time.time() + 60, delta=3)
        self.assertEqual(len(data['connections']), 1)
        connection = data['connections']['DX ' + provider.upper()]
        self.assertEqual(connection['protocol'], 'rdp')
        params = connection['parameters']
        self.assertEqual(params['hostname'], host)
        self.assertEqual(params['username'], 'test_windows' if provider == 'gcp' else 'Administrator')
        self.assertEqual(params['security'], 'nla')
        if provider == 'aws':
            self.assertEqual(params['cert-fingerprints'], self.fingerprint())
            self.assertNotIn('cert-tofu', params)
        else:
            self.assertEqual(params['cert-tofu'], 'true')
            self.assertNotIn('cert-fingerprints', params)
        self.assertEqual(params['password'], 'already-verified')
        self.assertNotIn('ignore-cert', params)

    def test_rotation_uses_latest_aws_record_and_never_sends_password_on_mismatch(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        self.ec2.get_console_output.assert_not_called()
        self.assert_launch(self.control('rdp'), 'aws', '192.0.2.10')
        self.ec2.get_console_output.assert_called_once_with(InstanceId=self.vm['InstanceId'], Latest=True)
        self.cert.return_value = b'renewed-cert'
        mismatch = self.control('rdp').json()
        self.assertFalse(mismatch['ok'])
        self.assertNotIn('rdp_pending', mismatch)
        self.assertFalse(self.control('password', password='new-input').json()['ok'])
        self.verify_password.assert_not_called()
        self.save_password.assert_not_called()
        self.console['Output'] += '\r\n' + self.log_line(self.cert.return_value).replace('51Z', '55Z')
        self.assert_launch(self.control('rdp'), 'aws', '192.0.2.10')
        self.assertNotIn('THUMBPRINT', str(self.session()))

    def test_aws_boot_waits_before_grant_and_rechecks_the_instance(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        line = self.console['Output']
        for output in ('', line.replace('00:44:51', '00:40:51')):
            self.console['Output'] = output
            view = self.control('rdp').json()
            self.assertFalse(view['ok'])
            self.assertTrue(view['rdp_pending'])
            self.assertNotIn('launch_url', view)
        self.cert.assert_not_called()
        self.console['Output'] = line
        self.cert.side_effect = ConnectionRefusedError()
        self.assertTrue(self.control('rdp').json()['rdp_pending'])
        self.signer.read_bytes.assert_not_called()
        self.cert.side_effect = None
        self.assert_launch(self.control('rdp'), 'aws', '192.0.2.10')
        self.vm['InstanceId'] = 'i-' + 'c' * 17
        changed = self.control('rdp').json()
        self.assertFalse(changed['ok'])
        self.assertNotIn('rdp_pending', changed)

    def test_no_grant_if_console_malformed_or_unavailable(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        line = self.console['Output']
        for output in (line + 'A', line + '\nRDPCERTIFICATE-THUMBPRINT: bad'):
            self.console['Output'] = output
            view = self.control('rdp').json()
            self.assertFalse(view['ok'])
            self.assertNotIn('rdp_pending', view)
        self.console.update(InstanceId='i-wrong', Output=line)
        self.assertFalse(self.control('rdp').json()['ok'])
        self.ec2.get_console_output.side_effect = RuntimeError('private details')
        view = self.control('rdp').json()
        self.assertNotIn('rdp_pending', view)
        self.assertFalse(view['ok'])
        self.assertNotIn('private details', str(view))
        self.cert.assert_not_called()
        self.signer.read_bytes.assert_not_called()

    def test_expired_or_unreachable_server_cannot_receive_password(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        self.validity.not_valid_after_utc = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertFalse(self.control('rdp').json()['ok'])
        self.cert.side_effect = TimeoutError()
        self.assertFalse(self.control('password', password='new-input').json()['ok'])
        self.verify_password.assert_not_called()
        self.signer.read_bytes.assert_not_called()

    def test_shared_password_is_bound_to_checked_instance(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        result = self.control('password', password='fake-secret-for-test')
        self.assertTrue(result.json()['ok'])
        binding, value = self.save_password.call_args.args
        self.assertEqual(value, 'fake-secret-for-test')
        self.assertNotIn(value, result.content.decode())
        self.assertTrue(binding)
        self.assertNotIn(value, str(self.session()))
        self.assertEqual(self.control('password', password='').json()['ok'], False)

    def test_first_connection_prompts_then_saves_only_a_verified_password(self):
        self.vm['State']['Name'] = 'running'
        self.saved_password.return_value = None
        self.post('aws/status', keys=[AWS_KEY])
        self.assertEqual(self.control('rdp').json(), {'ok': False, 'password_required': True})
        self.verify_password.assert_not_called()
        self.verify_password.return_value = False
        failed = self.control('rdp', password='incorrect-input').json()
        self.assertFalse(failed['ok'])
        self.assertNotIn('incorrect-input', str(failed))
        self.save_password.assert_not_called()
        self.verify_password.return_value = True
        connected = self.control('rdp', password='verified-input').json()
        self.assertTrue(connected['ok'])
        self.assertNotIn('verified-input', str(connected))
        self.assertEqual(self.save_password.call_args.args[1], 'verified-input')
        self.verify_password.assert_called_with('192.0.2.10', 'aws', 'verified-input', self.fingerprint())

    def test_failed_password_update_keeps_existing_password(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        self.verify_password.return_value = False
        self.assertFalse(self.control('password', password='failed-change').json()['ok'])
        self.save_password.assert_not_called()
        self.assert_launch(self.control('rdp'), 'aws', '192.0.2.10')

    def test_freerdp_requires_explicit_authentication_success(self):
        run = self.mock('apps.dx.dx_infra.rdp.subprocess.run')
        result = run.return_value
        result.returncode, result.stdout = 0, b''
        result.stderr = b'[freerdp_connect_begin]: Authentication only, exit status 0\n'
        self.assertFalse(rdp.verify_password('192.0.2.10', 'aws', 'candidate', self.fingerprint()))
        result.stderr = b'[freerdp_connect_begin]: Authentication only, exit status 1\n'
        self.assertTrue(rdp.verify_password('192.0.2.10', 'aws', 'candidate', self.fingerprint()))
        self.assertIn(('/cert:fingerprint:' + self.fingerprint() + '\n').encode(), run.call_args.kwargs['input'])
        self.assertNotIn('candidate', ' '.join(run.call_args.args[0]))
        self.assertIn(b'/p:candidate\n', run.call_args.kwargs['input'])
        run.reset_mock()
        self.assertFalse(rdp.verify_password('192.0.2.10', 'aws', 'invalid\n/option'))
        run.assert_not_called()

    def test_shared_password_is_used_in_encrypted_launch_only(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        self.saved_password.return_value = 'fake-secret-for-test'
        result = self.control('rdp')
        self.assertTrue(result.json()['ok'])
        self.assertNotIn('fake-secret-for-test', result.content.decode())
        self.saved_password.assert_called_once()
        grant = parse_qs(urlsplit(result.json()['launch_url']).fragment.removeprefix('/?'))['data'][0]
        cipher = Cipher(algorithms.AES(b'E' * 16), modes.CBC(bytes(16))).decryptor()
        padded = cipher.update(base64.b64decode(grant)) + cipher.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        signed = unpadder.update(padded) + unpadder.finalize()
        self.assertEqual(json.loads(signed[32:])['connections']['DX AWS']['parameters']['password'],
                         'fake-secret-for-test')

    def test_changed_instance_cannot_save_shared_password(self):
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        self.vm['InstanceId'] = 'i-' + 'b' * 17
        self.assertFalse(self.control('password', password='fake').json()['ok'])
        self.save_password.assert_not_called()

    def test_shared_password_requires_https(self):
        data = {'action':'password', 'key':AWS_KEY, 'region':REGION,
                'confirmed':True, 'password':'fake'}
        result = self.client.post(BASE + 'api/aws/control/', data=json.dumps(data),
                                  content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
        self.assertEqual(result.status_code, 403)
        self.save_password.assert_not_called()

    def test_dx_member_sees_monitor_without_cloud_access_on_get(self):
        self.assertEqual(200, self.page.status_code)
        self.assertIn('no-store', self.page['Cache-Control'])
        html = self.page.content.decode()
        self.assertEqual(html.count('id="gcp-login"'), 1)
        for element in ('gcp-connected', 'gcp-menu', 'gcp-logout', 'gcp-reload'):
            self.assertEqual(html.count(f'id="{element}"'), 1)
        for element in ('gcp-settings', 'gcp-dialog', 'gcp-account', 'gcp-connection-settings',
                        'gcp-project', 'gcp-rdp-settings', 'rdp-dialog'):
            self.assertNotIn(f'id="{element}"', html)
        for text in ('href="/dx/infra/"', 'data-api="/dx/infra/api/"', 'AWS 연결', 'GCP 연결',
                     'DX_SIEL_AMZN_TV', 'DX_SIEL_AMZN_REF', 'DX_SIEL_AMZN_LDY', 'DX_SEIB_ECI'):
            self.assertIn(text, html)
        for text in ('가짜 서버 전용 화면', 'aws-account', 'connection-dialog', 'waitForLogin(', '127.0.0.1'):
            self.assertNotIn(text, html)
        self.assertFalse(self.session()['connected'])
        self.aws.client.assert_not_called()
        self.google.get.assert_not_called()
        self.assertEqual(404, self.client.get(BASE + 'api/status/').status_code)

    @override_settings(MIDDLEWARE=[*MIDDLEWARE[:2], __name__ + '.ColleagueMiddleware', *MIDDLEWARE[3:]])
    def test_colleague_uses_browser_without_installer(self):
        self.client = Client()
        html = self.client.get(BASE).content.decode()
        for removed in ('Windows 접속 도구 받기', 'remote-setup', 'dx-monitor-rdp:', 'Install.cmd'):
            self.assertNotIn(removed, html)
        self.assertIn('window.open(', html)
        self.assertIn(self.client.get(BASE + 'api/rdp/setup/').status_code, (404, 405))
        self.assertEqual(self.client.get(BASE + 'gateway-access/', secure=True).status_code, 204)
        with patch.object(ColleagueMiddleware, 'can_access_dx', False), \
                patch('apps.accounts.middleware.render', return_value=HttpResponse(status=403)):
            self.assertEqual(self.client.get(BASE + 'gateway-access/', secure=True).status_code, 403)

    def test_remote_requires_https_and_server_side_settings(self):
        self.assertEqual(self.client.get(BASE + 'gateway-access/').status_code, 403)
        result = self.client.post(BASE + 'api/aws/control/', data={'action': 'rdp'},
                                  content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
        self.assertEqual(result.status_code, 403)
        self.aws.client.assert_not_called()
        self.gcp_user.read_bytes.return_value = b'bad name'
        with self.assertRaises(cloud.CloudError):
            rdp.launch_url('192.0.2.20', 'gcp')
        self.signer.read_bytes.return_value = b'00'
        with self.assertRaises(cloud.CloudError):
            rdp.launch_url('192.0.2.10', 'aws')

    def test_only_the_connect_button_authenticates_and_logout_is_respected(self):
        self.assertFalse(self.session().get('gcp_auto_connect'))
        self.adc.assert_not_called()
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.assertIn('/projects/project-offline/', self.google.get.call_args.args[0])
        self.client.get(BASE)
        self.assertTrue(self.session()['gcp']['connected'])
        self.adc.assert_called_once()
        self.post('gcp/logout')
        self.client.get(BASE)
        state = self.session()
        self.assertFalse(state.get('gcp_auto_connect') or state['gcp']['connected'])
        self.adc.assert_called_once()
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.aws.client.assert_not_called()
        self.google.post.assert_not_called()

    @override_settings(MIDDLEWARE=[*MIDDLEWARE[:2], __name__ + '.RestrictedUserMiddleware', *MIDDLEWARE[3:]])
    def test_site_login_and_existing_dx_permissions_are_required(self):
        self.client = Client()
        self.assertEqual(302, self.client.get(BASE).status_code)
        self.assertEqual(302, self.client.get(BASE + 'gateway-access/', secure=True).status_code)
        with patch('apps.accounts.middleware.render', return_value=HttpResponse(status=403)):
            self.assertEqual(403, self.client.get(BASE + 'api/session/').status_code)
        self.assertEqual(302, self.post('aws/status', keys=[AWS_KEY]).status_code)
        self.aws.client.assert_not_called()

    def test_csrf_method_allowlist_and_registered_targets(self):
        self.assertEqual(403, self.client.post(BASE + 'api/aws/status/', data={}).status_code)
        self.assertEqual(405, self.client.get(BASE + 'api/aws/control/').status_code)
        self.assertEqual(404, self.post('aws/terminate').status_code)
        for key in ('', 'unregistered', GCP_KEY):
            self.assertFalse(self.post('aws/status', keys=[key]).json()['ok'])
        self.assertFalse(self.control('start').json()['ok'])
        self.aws.client.assert_not_called()
        self.post('aws/status', keys=[AWS_KEY])
        for change in ({'region': 'elsewhere'}, {'confirmed': False}, {'key': GCP_KEY}, {'id': 'other'}):
            self.assertFalse(self.control('start', **change).json()['ok'])
        self.assertFalse(self.control('terminate').json()['ok'])
        self.ec2.start_instances.assert_not_called()

    @override_settings(DX_INFRA_AWS_ACCOUNT_ID='', DX_INFRA_GCP_PROJECT='')
    def test_one_click_uses_host_role_and_workload_project_without_user_input(self):
        workload = Mock(spec=external_account.Credentials, is_workforce_pool=False)
        self.adc.return_value = (workload, 'project-detected')
        self.assertTrue(self.post('aws/status', keys=[AWS_KEY]).json()['connected'])
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.assertIn('/projects/project-detected/', self.google.get.call_args.args[0])
        self.assertNotIn(ACCOUNT, json.dumps(self.client.session.items(), default=list))
        self.assertNotIn('project-detected', json.dumps(self.session()))
        self.ec2.start_instances.assert_not_called()
        self.ec2.stop_instances.assert_not_called()
        self.google.post.assert_not_called()
        # A changed account or project must not inherit an existing control binding.
        self.ec2.get_caller_identity.return_value = {'Account': '2' * 12}
        self.adc.return_value = (workload, 'project-other')
        for provider in ('aws', 'gcp'):
            self.assertFalse(self.control('start', provider).json()['ok'])
        self.ec2.start_instances.assert_not_called()
        self.google.post.assert_not_called()

    @override_settings(DX_INFRA_AWS_ACCOUNT_ID='', DX_INFRA_GCP_PROJECT='')
    def test_no_host_identity_or_personal_login_cannot_select_targets(self):
        for creds in (None, Mock(method='shared-credentials-file'), Mock(method='env'), Mock(method='sso')):
            self.aws.get_credentials.return_value = creds
            self.assertIn('IAM', self.post('aws/status', keys=[AWS_KEY]).json()['message'])
        self.adc.side_effect = DefaultCredentialsError('private details')
        error = self.post('gcp/status', keys=[GCP_KEY]).json()
        self.assertIn('서비스 계정', error['message'])
        self.assertNotIn('private details', str(error))
        self.adc.side_effect = None
        for creds, project in ((object(), 'project-offline'),
                               (Mock(spec=external_account.Credentials, is_workforce_pool=True), 'project-offline'),
                               (Mock(spec=service_account.Credentials), None)):
            self.adc.return_value = (creds, project)
            self.assertFalse(self.post('gcp/status', keys=[GCP_KEY]).json()['ok'])
        self.assertFalse(self.post('gcp/status', keys=[GCP_KEY], project='other-project').json()['ok'])
        self.assertFalse(self.post('aws/status', keys=[AWS_KEY], account=ACCOUNT).json()['ok'])
        self.aws.client.assert_not_called()
        self.google.get.assert_not_called()

    def test_permission_and_refresh_failures_are_distinct_from_missing_vms(self):
        error = RuntimeError('private details')
        error.response = {'Error': {'Code': 'UnauthorizedOperation'}}
        self.ec2.get_paginator.return_value.paginate.side_effect = error
        self.assertIn('조회 권한', self.post('aws/status', keys=[AWS_KEY]).json()['message'])
        self.google.get.return_value.status_code = 403
        self.assertIn('조회 권한', self.post('gcp/status', keys=[GCP_KEY]).json()['message'])
        self.google.get.side_effect = RefreshError('private details')
        result = self.post('gcp/status', keys=[GCP_KEY]).json()
        self.assertIn('갱신', result['message'])
        self.assertNotIn('private details', str(result))
        self.assertFalse(self.session()['gcp']['connected'])

    def test_account_mismatch_and_duplicate_names_are_blocked(self):
        self.ec2.get_caller_identity.return_value = {'Account': '2' * 12}
        self.assertFalse(self.post('aws/status', keys=[AWS_KEY]).json()['ok'])
        self.ec2.get_paginator.assert_not_called()
        self.ec2.get_caller_identity.return_value = {'Account': ACCOUNT}
        self.group['Reservations'][0]['Instances'].append({**self.vm, 'InstanceId': 'i-' + 'b' * 17})
        self.assertFalse(self.post('aws/status', keys=[AWS_KEY]).json()['ok'])
        self.assertFalse(self.control('start').json()['ok'])
        self.ec2.start_instances.assert_not_called()

    def test_connections_belong_to_current_website_session_only(self):
        self.assertTrue(self.post('aws/status', keys=[AWS_KEY]).json()['connected'])
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.client.get(BASE)
        info = self.session()
        self.assertTrue(info['connected'] and info['gcp']['connected'])
        for private in ('binding', ACCOUNT, 'project-offline', '192.0.2.', self.vm['InstanceId']):
            self.assertNotIn(private, json.dumps(info))
        other = Client().get(BASE + 'api/session/').json()
        self.assertFalse(other['connected'] or other['gcp']['connected'])
        self.post('aws/logout')
        self.assertFalse(self.session()['connected'])
        self.assertTrue(self.session()['gcp']['connected'])
        self.assertFalse(self.control('start').json()['ok'])
        self.google.get.assert_called_once()

    @override_settings(DX_INFRA_AWS_ACCOUNT_ID='', DX_INFRA_GCP_PROJECT='')
    def test_another_dx_member_connects_and_controls_independently(self):
        self.assertTrue(self.post('aws/status', keys=[AWS_KEY]).json()['connected'])
        first, first_token = self.client, self.token
        with override_settings(MIDDLEWARE=[*MIDDLEWARE[:2], __name__ + '.ColleagueMiddleware', *MIDDLEWARE[3:]]):
            self.client = Client(enforce_csrf_checks=True)
            self.assertEqual(200, self.client.get(BASE).status_code)
            self.token = self.client.cookies['csrftoken'].value
            self.assertFalse(self.session()['connected'])
            self.assertFalse(self.control('start').json()['ok'])
            self.assertTrue(self.post('aws/status', keys=[AWS_KEY]).json()['connected'])
            self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
            self.assertEqual('pending', self.control('start').json()['state'])
            self.ec2.start_instances.assert_called_once()
            self.post('aws/logout')
            self.assertFalse(self.session()['connected'])
        self.client, self.token = first, first_token
        self.assertTrue(self.session()['connected'])
        self.assertFalse(self.session()['gcp']['connected'])
        # A colleague's change is rechecked before another start can be sent.
        self.vm['State']['Name'] = 'running'
        self.assertFalse(self.control('start').json()['ok'])
        self.ec2.start_instances.assert_called_once()

    def test_aws_actions_and_progress(self):
        self.post('aws/status', keys=[AWS_KEY])
        self.assertEqual('pending', self.control('start').json()['state'])
        self.assertFalse(self.control('start').json()['ok'])
        self.ec2.start_instances.assert_called_once_with(InstanceIds=[self.vm['InstanceId']])
        self.assertTrue(self.post('aws/progress').json()['servers'][AWS_KEY]['watching'])
        self.vm['State']['Name'] = 'running'
        self.assertEqual('running', self.post('aws/progress').json()['servers'][AWS_KEY]['state'])
        before = self.session()
        self.assert_launch(self.control('rdp'), 'aws', '192.0.2.10')
        self.assertEqual(before, self.session())
        self.assertEqual('stopping', self.control('stop').json()['state'])
        self.ec2.stop_instances.assert_called_once_with(InstanceIds=[self.vm['InstanceId']])
        self.vm['State']['Name'] = 'stopped'
        self.assertEqual('stopped', self.post('aws/progress').json()['servers'][AWS_KEY]['state'])

    def test_gcp_lookup_errors_explain_why_controls_are_disabled(self):
        for code, reason in [(401, 'service_auth'), (403, 'denied'), (404, 'not_found')]:
            self.google.get.return_value.status_code = code
            connection = cloud.Google()
            try:
                row = connection.read([GCP_KEY])[GCP_KEY]
            finally:
                connection.close()
            self.assertEqual(row, {'region': ZONE, 'state': reason})

    def test_gcp_actions_and_addresses(self):
        self.post('gcp/status', keys=[GCP_KEY])
        self.assertEqual('pending', self.control('start', 'gcp').json()['state'])
        self.assertTrue(self.google.post.call_args.args[0].endswith('/' + self.gvm['name'] + '/start'))
        self.gvm['status'] = 'RUNNING'
        self.assertEqual('running', self.post('gcp/progress').json()['servers'][GCP_KEY]['state'])
        before = self.session()
        self.assert_launch(self.control('rdp', 'gcp'), 'gcp', '192.0.2.20')
        self.ec2.get_console_output.assert_not_called()
        self.cert.assert_not_called()
        self.assertEqual(before, self.session())
        self.assertFalse(self.control('rdp', 'gcp', windows_user='demo').json()['ok'])
        self.gvm['networkInterfaces'][0]['networkIP'] += '\r\nextra'
        self.assertFalse(self.control('rdp', 'gcp').json()['ok'])
        self.assertEqual('stopping', self.control('stop', 'gcp').json()['state'])
        self.assertTrue(self.google.post.call_args.args[0].endswith('/stop'))

    def test_no_link_for_unverified_destinations_or_missing_signer(self):
        for address in (None, 123, '127.0.0.1', '169.254.169.254', '10.0.0.1\nother', 'x.example'):
            with self.assertRaises(cloud.CloudError):
                rdp.launch_url(address, 'aws')
        self.signer.read_bytes.assert_not_called()
        self.signer.read_bytes.side_effect = OSError('private details')
        self.vm['State']['Name'] = 'running'
        self.post('aws/status', keys=[AWS_KEY])
        view = self.control('rdp').json()
        self.assertFalse(view['ok'])
        self.assertNotIn('private details', str(view))
        self.assertTrue(self.session()['connected'])

    def test_replaced_server_is_not_controlled(self):
        self.post('aws/status', keys=[AWS_KEY])
        self.post('gcp/status', keys=[GCP_KEY])
        self.vm['InstanceId'] = 'i-' + 'b' * 17
        self.gvm['id'] = '43'
        for provider in ('aws', 'gcp'):
            self.assertFalse(self.control('start', provider).json()['ok'])
        self.ec2.start_instances.assert_not_called()
        self.google.post.assert_not_called()

    def test_no_raw_provider_error_or_stale_connection(self):
        self.post('aws/status', keys=[AWS_KEY])
        self.ec2.get_caller_identity.side_effect = RuntimeError('fake-secret')
        with self.assertLogs('apps.dx.dx_infra.cloud_views', level='WARNING') as logs:
            response = self.post('aws/status', keys=[AWS_KEY])
        self.assertFalse(response.json()['ok'])
        self.assertNotIn('fake-secret', str(response.content) + str(logs.output))
        self.assertFalse(self.session()['connected'])
