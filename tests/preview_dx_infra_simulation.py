"""Local-only browser preview: python tests/preview_dx_infra_simulation.py.

This deliberately mocks authentication and binds only to loopback. Never deploy it.
"""
import socket
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from django.conf import settings

settings.configure(
    SECRET_KEY='local-simulation-only', DEBUG=False, ALLOWED_HOSTS=['127.0.0.1', 'localhost'],
    ROOT_URLCONF='dx_simulation_preview_urls', STATIC_URL='/static/',
    INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.staticfiles'],
    MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware',
                'dx_simulation_preview_urls.FakeUserMiddleware'],
    TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
                'DIRS': [str(ROOT / 'templates')], 'APP_DIRS': True,
                'OPTIONS': {'context_processors': ['django.template.context_processors.request',
                                                    'django.contrib.auth.context_processors.auth']}}],
)
import django
django.setup()
from django.http import HttpResponse
from django.urls import include, path
from django.views.static import serve

urls = types.ModuleType('dx_simulation_preview_urls')


class FakeUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.user = SimpleNamespace(is_authenticated=True, is_staff=True, is_superuser=False,
                                       username='local-test', get_username=lambda: 'local-test')
        return self.get_response(request)


urls.FakeUserMiddleware = FakeUserMiddleware


def dummy(request):
    return HttpResponse('Local simulation only')


account_urls = ([path('admin/', dummy, name='admin_dashboard'), path('logout/', dummy, name='logout'),
                 path('session-status/', dummy, name='session_status'),
                 path('login/', dummy, name='login')], 'accounts')
urls.urlpatterns = [
    path('static/<path:path>', serve, {'document_root': str(ROOT / 'static')}),
    path('accounts/', include(account_urls, namespace='accounts')),
    path('dx/infra/', include(('apps.dx.dx_infra.simulation_urls', 'dx_infra'), namespace='dx_infra')),
]
sys.modules[urls.__name__] = urls

from django.core.wsgi import get_wsgi_application
from wsgiref.simple_server import make_server


def no_outbound_network(*args, **kwargs):
    raise RuntimeError('Outbound connections are disabled in this local preview')


if __name__ == '__main__':
    socket.socket.connect = no_outbound_network
    print('가짜 서버 전용: http://127.0.0.1:18765/dx/infra/', flush=True)
    make_server('127.0.0.1', 18765, get_wsgi_application()).serve_forever()
