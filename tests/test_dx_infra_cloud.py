"""Offline integration tests of the actual site routes, with both SDK transports stubbed."""
import json
import base64
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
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


@override_settings(ROOT_URLCONF=__name__, MIDDLEWARE=MIDDLEWARE,
                   SESSION_ENGINE='django.contrib.sessions.backends.cache',
                   DX_INFRA_AWS_ACCOUNT_ID=ACCOUNT, DX_INFRA_GCP_PROJECT='project-offline')
class WebsiteTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.issuer = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def mock(self, name, **kwargs):
        mocker = patch(name, **kwargs)
        self.addCleanup(mocker.stop)
        return mocker.start()

    def setUp(self):
        self.signer = self.mock('apps.dx.dx_infra.rdp.SIGNING_KEY')
        self.signer.read_bytes.return_value = self.issuer.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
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
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def control(self, action, provider='aws', **extra):
        key, zone = (GCP_KEY, ZONE) if provider == 'gcp' else (AWS_KEY, REGION)
        data = {'action': action, 'key': key, 'region': zone, 'confirmed': True, **extra}
        return self.post(provider + '/control', **data)

    def session(self):
        return self.client.get(BASE + 'api/session/').json()

    def assert_launch(self, result, provider, host):
        self.assertNotIn('Content-Disposition', result)
        view = result.json()
        self.assertTrue(view['ok'])
        url = view['launch_url']
        self.assertTrue(url.startswith(f'dx-monitor-rdp://connect/v1/{provider}/{host}/'))
        self.assertNotIn('password', url)
        self.assertNotIn(ACCOUNT, url)
        payload, modulus, signature = url.removeprefix('dx-monitor-rdp://connect/').rsplit('/', 2)
        public = self.issuer.public_key()
        self.assertEqual(public.public_numbers().n, int.from_bytes(base64.urlsafe_b64decode(modulus + '=='), 'big'))
        public.verify(base64.urlsafe_b64decode(signature + '=='), payload.encode('ascii'),
                      padding.PKCS1v15(), hashes.SHA256())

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
    def test_dx_only_setup(self):
        account = self.mock('apps.dx.dx_infra.rdp.GCP_WINDOWS_USER')
        account.read_bytes.return_value = b'offline_team\n'
        url = BASE + 'api/rdp/setup/'
        page = self.client.get(BASE)
        self.assertContains(page, f'href="{url}"', count=1)
        self.assertContains(page, 'Windows 접속 도구 받기')
        for removed in ('remote-next', 'remote-retry', 'dx-monitor-rdp://check/', '연결 창이 안 열리나요'):
            self.assertNotContains(page, removed)
        self.assertNotContains(page, 'raw.githubusercontent.com/')
        self.assertNotContains(page, 'offline_team')
        with patch.object(ColleagueMiddleware, 'can_access_dx', False), \
                patch('apps.accounts.middleware.render', return_value=HttpResponse(status=403)):
            self.assertEqual(403, Client().get(url).status_code)
        self.assertEqual(405, Client().post(url).status_code)
        account.read_bytes.assert_not_called()
        download = Client().get(url)
        self.assertEqual(200, download.status_code)
        self.assertEqual('application/zip', download['Content-Type'])
        self.assertEqual('attachment; filename="DX-RDP-Setup-v2.zip"', download['Content-Disposition'])
        self.assertIn('no-store', download['Cache-Control'])
        self.assertIn('private', download['Cache-Control'])
        self.assertEqual('nosniff', download['X-Content-Type-Options'])
        with ZipFile(BytesIO(download.content)) as package:
            self.assertIsNone(package.testzip())
            self.assertCountEqual(package.namelist(), ['Install.cmd', 'Uninstall.cmd', 'DxRdp.cs', 'GcpWindowsUser.txt'])
            self.assertEqual(b'offline_team\r\n', package.read('GcpWindowsUser.txt'))
            self.assertIn(b'GcpWindowsUser.txt', package.read('Install.cmd'))
            launcher = package.read('DxRdp.cs')
            self.assertNotIn(b'://check/', launcher)
            for option in (b'smartcards', b'webauthn', b'clipboard', b'printers'):
                self.assertIn(b'redirect' + option + b':i:1', launcher)
            self.assertIn(b'redirectdrives:i:0', launcher)
            self.assertIn(b'prompt for credentials:i:1', launcher)
            self.assertIn(b' /prompt"', launcher)
            self.assertNotIn(b'password 51:', launcher.lower())
            for file in ('Install.cmd', 'Uninstall.cmd', 'DxRdp.cs'):
                source = (rdp.SETUP_DIR / file).read_text(encoding='utf-8')
                self.assertEqual(source.replace('\n', '\r\n').encode(), package.read(file))
                self.assertNotIn(b'offline_team', package.read(file))
        self.aws.client.assert_not_called()
        self.adc.assert_not_called()

    def test_team_setup_fails_closed_without_valid_name(self):
        account = self.mock('apps.dx.dx_infra.rdp.GCP_WINDOWS_USER')
        for value in (b'', b'X\r\nredirectdrives:i:1', b'a' * 21, b'bad&extra', FileNotFoundError('private')):
            with self.subTest(value=type(value).__name__):
                account.read_bytes.side_effect = [value]
                response = self.client.get(BASE + 'api/rdp/setup/')
                self.assertEqual(503, response.status_code)
                self.assertNotIn('Content-Disposition', response)
                self.assertNotIn(b'private', response.content)
                self.assertIn('no-store', response['Cache-Control'])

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
        with patch('apps.dx.dx_infra.cloud_views.team_setup') as build:
            self.assertEqual(302, self.client.get(BASE + 'api/rdp/setup/').status_code)
            build.assert_not_called()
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
