"""Local-only tests: no AWS credentials, network, or production data."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings

if not settings.configured:
    settings.configure(
        SECRET_KEY='mock-tests', ALLOWED_HOSTS=['testserver'], STATIC_URL='/static/',
        ROOT_URLCONF=__name__, INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes'],
        TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
                    'DIRS': ['templates'], 'APP_DIRS': True,
                    'OPTIONS': {'context_processors': ['django.template.context_processors.request',
                                                        'django.contrib.auth.context_processors.auth']}}],
        MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware',
                    'tests.test_dx_infra_simulation.FakeUserMiddleware'],
    )
import django
django.setup()
from django.http import HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.urls import include, path
from apps.accounts.middleware import LoginRequiredMiddleware
from apps.dx.dx_infra import services, views


def dummy(request):
    return HttpResponse('local test')


account_urls = ([path('login/', dummy, name='login'), path('logout/', dummy, name='logout'),
                 path('admin/', dummy, name='admin_dashboard'),
                 path('session/', dummy, name='session_status')], 'accounts')
urlpatterns = [path('accounts/', include(account_urls, namespace='accounts')),
               path('dx/infra/', include(('apps.dx.dx_infra.simulation_urls', 'dx_infra'), namespace='dx_infra'))]


class FakeUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user = SimpleNamespace(pk=1, is_authenticated=True, is_staff=False, is_superuser=False,
                                       profile=SimpleNamespace(can_access_dx=True),
                                       username='tester', get_username=lambda: 'tester')
        return self.get_response(request)


class SimulationTests(unittest.TestCase):
    def setUp(self):
        services.reset()

    def test_inventory_and_fictional_identifiers(self):
        result = services.status()
        self.assertTrue(result['simulation'])
        self.assertEqual(8, len({x['region'] for x in result['catalog']}))
        self.assertEqual(22, len({x['retailer'].lower() for x in result['catalog']}))
        self.assertTrue(all(x['server_id'].startswith('mock-') for x in result['catalog']))

    def test_start_stop_never_connects_to_network_and_updates_shared_server(self):
        with patch('socket.socket.connect', side_effect=AssertionError('network is forbidden')):
            catalog = services.status()['catalog']
            bby = next(x for x in catalog if x['region'] == 'SEA' and x['retailer'] == 'Bestbuy')
            lowes = next(x for x in catalog if x['region'] == 'SEA' and x['retailer'] == 'Lowes')
            self.assertEqual(bby['server_id'], lowes['server_id'])
            self.assertEqual('running', services.action(bby['server_id'], 'start', 'tester')['state'])
            self.assertEqual('running', services.status()['states'][lowes['server_id']])
            self.assertEqual('stopped', services.action(lowes['server_id'], 'stop', 'tester')['state'])

    def test_failure_and_duplicate_action_leave_state_unchanged(self):
        target = services.CATALOG[0]['server_id']
        with self.assertRaises(services.InfraError):
            services.action(target, 'start', 'tester', simulate_failure=True)
        self.assertEqual('stopped', services.status()['states'][target])
        services.action(target, 'start', 'tester')
        with self.assertRaises(services.InfraError):
            services.action(target, 'start', 'tester')
        self.assertEqual('running', services.status()['states'][target])

    def test_real_ec2_id_and_unexpected_operations_are_rejected(self):
        for target, action in [('i-0123456789abcdef0', 'start'), (services.CATALOG[0]['server_id'], 'terminate')]:
            with self.assertRaises(services.InfraError):
                services.action(target, action, 'tester')

    def test_schedule_shared_and_overnight_are_simulated_without_network(self):
        bestbuy = next(x for x in services.CATALOG if x['region'] == 'SEA' and x['retailer'] == 'Bestbuy')
        lowes = next(x for x in services.CATALOG if x['region'] == 'SEA' and x['retailer'] == 'Lowes')
        with patch('socket.socket.connect', side_effect=AssertionError('network is forbidden')):
            result = services.set_schedule(bestbuy['server_id'], '23:00', '06:30', 'tester')
            self.assertTrue(result['schedule']['next_day'])
            self.assertEqual('06:30', services.status()['schedules'][lowes['server_id']]['stop'])

    def test_schedule_rejects_real_ids_bad_times_and_equal_times(self):
        target = services.CATALOG[0]['server_id']
        for server, start, stop in [('i-0123456789abcdef0', '10:00', '11:00'),
                                     (target, '25:00', '11:00'), (target, '10:00', '10:00'),
                                     (target, '9:00', '10:00')]:
            with self.assertRaises(services.InfraError):
                services.set_schedule(server, start, stop, 'tester')
        self.assertIsNone(services.status()['schedules'][target])

    def test_no_dx_access_blocks_page_and_all_infra_endpoints(self):
        for suffix in ('', 'api/status/', 'api/action/', 'api/schedule/'):
            with self.subTest(suffix=suffix):
                request = RequestFactory().get('/dx/infra/' + suffix)
                request.user = SimpleNamespace(is_authenticated=True, is_staff=False, is_superuser=False,
                                               profile=SimpleNamespace(can_access_dx=False))
                handler = unittest.mock.Mock()
                with patch('apps.accounts.middleware.render', return_value=HttpResponse(status=403)) as denied:
                    self.assertEqual(403, LoginRequiredMiddleware(handler)(request).status_code)
                    self.assertEqual(403, denied.call_args.kwargs['status'])
                handler.assert_not_called()

    @override_settings(ROOT_URLCONF=__name__)
    def test_anonymous_user_must_log_in(self):
        request = RequestFactory().get('/dx/infra/')
        request.user = SimpleNamespace(is_authenticated=False)
        response = LoginRequiredMiddleware(views.index)(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)

    @override_settings(ROOT_URLCONF=__name__, MIDDLEWARE=[
        'django.middleware.csrf.CsrfViewMiddleware',
        'tests.test_dx_infra_simulation.FakeUserMiddleware',
        'apps.accounts.middleware.LoginRequiredMiddleware'])
    def test_dx_member_can_access_menu_and_endpoints_with_csrf(self):
        client = Client(enforce_csrf_checks=True)
        target = services.CATALOG[0]['server_id']
        payload = json.dumps({'server_id': target, 'action': 'start'})
        response = client.post('/dx/infra/api/action/', data=payload, content_type='application/json')
        self.assertEqual(403, response.status_code)
        self.assertEqual('stopped', services.status()['states'][target])
        page = client.get('/dx/infra/')
        self.assertEqual(200, page.status_code)
        self.assertIn(b'href="/dx/infra/"', page.content)
        self.assertIn('가짜 서버 전용 화면'.encode(), page.content)
        token = client.cookies['csrftoken'].value
        response = client.post('/dx/infra/api/action/', data=payload, content_type='application/json',
                               HTTP_X_CSRFTOKEN=token)
        self.assertEqual(200, response.status_code)
        self.assertEqual('running', response.json()['state'])
        schedule = json.dumps({'server_id': target, 'start': '08:30', 'stop': '11:30'})
        response = client.post('/dx/infra/api/schedule/', data=schedule, content_type='application/json',
                               HTTP_X_CSRFTOKEN=token)
        self.assertEqual(200, response.status_code)
        self.assertEqual('08:30', response.json()['schedule']['start'])
        self.assertTrue(client.get('/dx/infra/api/status/').json()['simulation'])


if __name__ == '__main__':
    unittest.main()
