import argparse, hashlib, importlib.abc, importlib.util, json, os, re, socket, sys, threading, time, types
from collections import defaultdict
from contextlib import closing
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description='Run the real Django UI against an isolated loopback fixture.')
parser.add_argument('--fixture', type=Path, required=True)
parser.add_argument('--pool', choices=('0', '4'), required=True)
parser.add_argument('--http-port', type=int, required=True)
parser.add_argument('--run', required=True)
parser.add_argument('--baseline', type=Path)
parser.add_argument('--verify-manifest', type=Path)
parser.add_argument('--trace-html', action='store_true')
args = parser.parse_args()
if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', args.run):
    parser.error('Invalid run name')
root = args.fixture.resolve()
info = json.loads((root / 'info.json').read_text(encoding='utf-8'))
if Path(info['root']).resolve() != root:
    parser.error('Fixture path does not match its metadata')
pg_port = int(info['port'])
mode, server_port = args.pool, args.http_port
run = root / ('run-' + args.run)
run.mkdir(exist_ok=False)
baseline = args.baseline.resolve() if args.baseline else None
verification = args.verify_manifest.resolve() if args.verify_manifest else baseline
if baseline and verification != baseline:
    parser.error('Baseline and verification manifest must match')
if verification:
    if verification.parent != Path(__import__('tempfile').gettempdir()).resolve() or not verification.name.startswith('dx-l2-before-'):
        parser.error('Expected a temporary L2 baseline directory')
    manifest = json.loads((verification/'manifest.json').read_text(encoding='utf8'))
    modules = {}
    for name, expected in manifest.items():
        path = (verification/name).resolve()
        if not path.is_relative_to(verification) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError('Baseline source verification failed')
        if name.endswith('.py'):
            modules[name[:-3].replace('/', '.')] = ((baseline or repo)/name).resolve()
if baseline:
    class BaselineFinder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            return importlib.util.spec_from_file_location(fullname, modules[fullname]) if fullname in modules else None
    sys.meta_path.insert(0, BaselineFinder())
os.environ['DX_DB_POOL_SIZE'] = mode
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
sys.path.insert(0, str(repo))

# Do not load local/production configuration, env files, or remote services.
import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False
local = types.ModuleType('config.config')
local.DB_CONFIG = {'host':'127.0.0.1','port':pg_port,'user':'fixture','password':''}
local.DB_CONFIG_V2 = {'host':'127.0.0.1','port':1,'user':'fixture','password':'','database':'fixture'}
local.SERVER_CONFIG = {'hostname':'not-the-local-host','allowed_hosts':['127.0.0.1']}
for name in ('S3_CONFIG','SSM_CONFIG','FILE_SERVER_CONFIG','EMAIL_CONFIG'):
    setattr(local, name, defaultdict(str))
sys.modules['config.config'] = local

original_connect = socket.socket.connect
def local_socket(self, address):
    if not isinstance(address, tuple) or address[0] not in ('127.0.0.1','::1'):
        raise OSError('Local fixture blocks non-loopback network')
    return original_connect(self, address)
socket.socket.connect = local_socket

import psycopg2
original_pg_connect = psycopg2.connect
with closing(original_pg_connect(host='127.0.0.1', port=pg_port, user='fixture', dbname='postgres',
                                options='-c default_transaction_read_only=on')) as preflight:
    with preflight.cursor() as cursor:
        cursor.execute('SHOW data_directory')
        if Path(cursor.fetchone()[0]).resolve() != (root/'pg').resolve():
            raise RuntimeError('PostgreSQL data directory is not the isolated fixture')
lock = threading.Lock()
def counted_connect(dsn=None, **kwargs):
    options = dict(psycopg2.extensions.parse_dsn(dsn or ''))
    options.update(kwargs)
    if options.get('host') != '127.0.0.1' or int(options.get('port',0)) != pg_port:
        raise RuntimeError('Only isolated PostgreSQL is allowed')
    kwargs['options'] = '-c default_transaction_read_only=on'
    start = time.perf_counter()
    success = False
    try:
        conn = original_pg_connect(dsn, **kwargs)
        conn.set_client_encoding('UTF8')
        success = True
        return conn
    finally:
        record = {'timestamp':time.time(),'ms':round((time.perf_counter()-start)*1000,3),'success':success}
        with lock, (run/'physical-connect.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(record)+'\n')
psycopg2.connect = counted_connect

support = types.ModuleType('pool_ui_support')
class LocalUserMiddleware:
    def __init__(self, next_handler): self.next_handler = next_handler
    def __call__(self, request):
        if 'format' in request.path.lower() or request.GET.get('section') == 'format_validation':
            raise RuntimeError('Format validation request reached the local fixture guard')
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore
        class User(AnonymousUser):
            @property
            def is_authenticated(self): return True
        request.user = User()
        request.session = SessionStore(session_key=support.session_key)
        response = self.next_handler(request)
        response['Content-Security-Policy'] = "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:"
        response['Server-Timing'] = f'local-fixture;desc="{args.run}"'
        return response
support.LocalUserMiddleware = LocalUserMiddleware
sys.modules['pool_ui_support'] = support

from django.conf import settings
settings.DEBUG = True
settings.ALLOWED_HOSTS = ['127.0.0.1']
settings.DX_DB_POOL_SIZE = int(mode)
settings.MONITORING_CACHE_DIR = run/'cache'
if baseline:
    settings.STATICFILES_DIRS = [baseline/'apps/dx/dx_layer2/static', *settings.STATICFILES_DIRS]
    settings.TEMPLATES[0]['DIRS'] = [baseline/'templates', baseline/'apps/dx/dx_layer2/templates', *settings.TEMPLATES[0]['DIRS']]
settings.DATABASES = {'default':{'ENGINE':'django.db.backends.sqlite3','NAME':run/'history.sqlite3'}}
settings.SESSION_ENGINE = 'django.contrib.sessions.backends.db'
settings.MIDDLEWARE = ['django.middleware.common.CommonMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'pool_ui_support.LocalUserMiddleware']
import django
django.setup()
if verification:
    import importlib
    from django.contrib.staticfiles import finders
    from django.template.loader import get_template
    for name, expected in modules.items():
        # Keep this module cold until the first real page request.
        if name in ('apps.common.dx_schedules', 'apps.ds.ds_layer4.report.report_services',
                    'apps.ds.ds_layer1.fileserver.fileserver_adapters', 'apps.accounts.views',
                    'apps.common.ds.files', 'apps.ds.ds_document.document.document_services',
                    'apps.dx.dx_document.document.document_services',
                    'apps.ds.ds_layer4.screenshot.screenshot_services',
                    'apps.ds.ds_layer1.rerun.rerun_adapters', 'apps.ds.ds_infra.ec2.ec2_adapters'):
            spec = importlib.util.find_spec(name)
            if not spec or not spec.origin or Path(spec.origin).resolve() != expected:
                raise RuntimeError(f'Expected module path not applied: {name}')
            continue
        actual = Path(importlib.import_module(name).__file__).resolve()
        if actual != expected:
            raise RuntimeError(f'Expected module path not applied: {name}')
    for name in ('dashboard.js', 'null_validation.js', 'layer2-common.js'):
        expected = (baseline or repo)/'apps/dx/dx_layer2/static/dx_layer2/js'/name
        found = finders.find('dx_layer2/js/'+name)
        if not found or Path(found).resolve() != expected.resolve():
            raise RuntimeError(f'Expected static path not applied: {name}')
    for name in ('base_layer2.html', 'layer2_dashboard.html', 'layer2_null_validation.html'):
        expected = (baseline or repo)/'apps/dx/dx_layer2/templates'/name
        if Path(get_template(name).origin.name).resolve() != expected.resolve():
            raise RuntimeError(f'Expected template path not applied: {name}')
    if Path(get_template('base.html').origin.name).resolve() != ((baseline or repo)/'templates/base.html').resolve():
        raise RuntimeError('Expected base.html path not applied')
from django.core.management import call_command
call_command('migrate', 'sessions', verbosity=0, interactive=False, skip_checks=True)
from django.contrib.sessions.backends.db import SessionStore
session = SessionStore()
session['fixture'] = True
session.save()
support.session_key = session.session_key
if args.trace_html:
    import cProfile
    import pstats
    from django.core.handlers.wsgi import WSGIHandler
    original_call = WSGIHandler.__call__
    def traced_call(self, environ, start_response):
        if environ.get('PATH_INFO') != '/dx/layer2/null/':
            return original_call(self, environ, start_response)
        profile = cProfile.Profile()
        wall, cpu, thread_cpu = time.perf_counter(), time.process_time(), time.thread_time()
        profile.enable()
        try:
            return original_call(self, environ, start_response)
        finally:
            profile.disable()
            wall_ms = (time.perf_counter()-wall)*1000
            cpu_ms = (time.process_time()-cpu)*1000
            thread_cpu_ms = (time.thread_time()-thread_cpu)*1000
            stats = pstats.Stats(profile)
            entries = []
            for (filename, line, name), (cc, nc, own, cumulative, _) in stats.stats.items():
                if name in ('resolve_request', '_get_response', 'build_context', 'render', 'counted_connect', 'execute') or 'cursor' in name.lower() or 'execute' in name.lower():
                    entries.append({'file':Path(filename).name, 'line':line, 'function':name,
                                    'calls':nc, 'own_ms':round(own*1000,3), 'cumulative_ms':round(cumulative*1000,3)})
            entries.sort(key=lambda item: item['cumulative_ms'], reverse=True)
            data = {'wall_ms':round(wall_ms,3), 'process_cpu_ms':round(cpu_ms,3),
                    'thread_cpu_ms':round(thread_cpu_ms,3), 'profile':entries}
            data['loaded_modules'] = {name: str(Path(module.__file__).resolve())
                                      for name, module in sys.modules.items()
                                      if name in modules and getattr(module, '__file__', None)}
            data['sdk_loaded'] = {name: name in sys.modules for name in ('boto3', 'botocore.session')}
            if any(Path(path) != modules[name] for name, path in data['loaded_modules'].items()):
                raise RuntimeError('HTML loaded an unexpected baseline module path')
            (run/'html-trace.json').write_text(json.dumps(data, indent=2),encoding='utf8')
    WSGIHandler.__call__ = traced_call
from django.core.management import execute_from_command_line
execute_from_command_line(['manage.py','runserver',f'127.0.0.1:{server_port}','--noreload','--skip-checks'])
