"""Offline integration tests of the actual site routes, with both SDK transports stubbed."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_dx_infra_simulation import account_urls, FakeUserMiddleware
from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings
from django.urls import include, path

from apps.dx.dx_infra import cloud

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
    def mock(self, name, **kwargs):
        mocker = patch(name, **kwargs)
        self.addCleanup(mocker.stop)
        return mocker.start()

    def setUp(self):
        self.network = self.mock('socket.socket.connect', side_effect=AssertionError('No network in tests'))
        self.invalidate = self.mock('apps.common.monitoring_cache.invalidate_monitoring_cache')
        self.aws = self.mock('boto3.Session').return_value
        self.ec2 = self.aws.client.return_value
        self.ec2.get_caller_identity.return_value = {'Account': ACCOUNT}
        self.vm = {'InstanceId': 'i-' + 'a' * 17, 'State': {'Name': 'stopped'},
                   'PublicIpAddress': '192.0.2.10',
                   'Tags': [{'Key': 'Name', 'Value': cloud.AWS[AWS_KEY]['names'][0]}]}
        self.group = {'Reservations': [{'Instances': [self.vm]}]}
        self.ec2.get_paginator.return_value.paginate.return_value = [self.group]
        self.ec2.describe_instances.return_value = self.group
        self.google = self.mock('apps.dx.dx_infra.cloud.google_session').return_value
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

    def test_automatic_gcp_connection_is_scoped_to_one_dx_session_and_honors_logout(self):
        self.assertTrue(self.session()['gcp_auto_connect'])
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.assertFalse(self.session()['gcp_auto_connect'])
        self.post('gcp/logout')
        self.client.get(BASE)
        state = self.session()
        self.assertFalse(state['gcp_auto_connect'] or state['gcp']['connected'])
        self.assertTrue(Client().get(BASE + 'api/session/').json()['gcp_auto_connect'])
        self.assertTrue(self.post('gcp/status', keys=[GCP_KEY]).json()['connected'])
        self.aws.client.assert_not_called()
        self.google.post.assert_not_called()

    @override_settings(MIDDLEWARE=[*MIDDLEWARE[:2], __name__ + '.RestrictedUserMiddleware', *MIDDLEWARE[3:]])
    def test_site_login_and_existing_dx_permissions_are_required(self):
        self.client = Client()
        self.assertEqual(302, self.client.get(BASE).status_code)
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
    def test_no_configuration_no_fallback(self):
        self.assertFalse(self.session()['gcp_auto_connect'])
        self.assertFalse(self.post('aws/status', keys=[AWS_KEY]).json()['ok'])
        self.assertFalse(self.post('gcp/status', keys=[GCP_KEY]).json()['ok'])
        self.aws.client.assert_not_called()
        self.google.get.assert_not_called()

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

    def test_aws_actions_and_progress(self):
        self.post('aws/status', keys=[AWS_KEY])
        self.assertEqual('pending', self.control('start').json()['state'])
        self.assertFalse(self.control('start').json()['ok'])
        self.ec2.start_instances.assert_called_once_with(InstanceIds=[self.vm['InstanceId']])
        self.assertTrue(self.post('aws/progress').json()['servers'][AWS_KEY]['watching'])
        self.vm['State']['Name'] = 'running'
        self.assertEqual('running', self.post('aws/progress').json()['servers'][AWS_KEY]['state'])
        file = self.control('rdp')
        self.assertIn('full address:s:192.0.2.10', file.content.decode('utf-16'))
        self.assertNotIn('password', file.content.decode('utf-16'))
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
        file = self.control('rdp', 'gcp')
        self.assertEqual('application/x-rdp', file['Content-Type'])
        self.assertIn('full address:s:192.0.2.20', file.content.decode('utf-16'))
        self.assertNotIn('username:', file.content.decode('utf-16'))
        self.assertFalse(self.control('rdp', 'gcp', windows_user='demo').json()['ok'])
        self.gvm['networkInterfaces'][0]['networkIP'] += '\r\nextra'
        self.assertFalse(self.control('rdp', 'gcp').json()['ok'])
        self.assertEqual('stopping', self.control('stop', 'gcp').json()['state'])
        self.assertTrue(self.google.post.call_args.args[0].endswith('/stop'))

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
