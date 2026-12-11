"""PC-local, AWS read-only DX infrastructure view.

This program deliberately exposes no instance-control or scheduling API.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

HERE = Path(__file__).resolve().parent
PORT = 18766
VIEWER_PROFILE = 'dx-viewer-readonly'
PRIVATE_SETTINGS = Path.home() / 'AppData' / 'Local' / 'DXInfra' / 'connection.json'
login_lock = Lock()
login_process = None
os.environ['AWS_EC2_METADATA_DISABLED'] = 'true'
if (HERE / 'deps').is_dir():
    sys.path.insert(0, str(HERE / 'deps'))


def valid_connection_settings(settings):
    if not isinstance(settings, dict):
        return False
    account = settings.get('account_id')
    return isinstance(account, str) and re.fullmatch(r'[0-9]{12}', account) is not None


def load_connection_settings():
    try:
        settings = json.loads(PRIVATE_SETTINGS.read_text(encoding='utf-8'))
        return settings if valid_connection_settings(settings) else None
    except (OSError, ValueError):
        return None


def save_connection_settings(settings):
    if not valid_connection_settings(settings):
        return {'ok': False, 'message': '계정 번호를 확인해 주세요.'}
    # Store only the account number in this Windows user's local app-data folder.
    # Never store passwords, access keys, or these values in the repository.
    private = {'account_id': settings['account_id']}
    temporary = None
    try:
        PRIVATE_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=PRIVATE_SETTINGS.parent,
                                         prefix='dx-connection-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            json.dump(private, output)
        os.replace(temporary, PRIVATE_SETTINGS)
        return {'ok': True, 'message': '연결 설정을 이 PC에 저장했습니다. AWS 로그인을 눌러 주세요.'}
    except OSError:
        return {'ok': False, 'message': '이 PC에 연결 설정을 저장하지 못했습니다.'}
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def status(*, single_read=False):
    connection = load_connection_settings()
    if connection is None:
        return {'ok': False, 'code': 'CONNECTION_REQUIRED', 'message': '먼저 기존 서버가 있는 AWS 계정을 설정해 주세요.'}
    account = connection['account_id']

    try:
        config = json.loads((HERE / 'config.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '서버 목록 설정 파일을 읽을 수 없습니다.'}

    grouped = defaultdict(list)
    for target in config.get('targets', []):
        name = target.get('name', '')
        region = target.get('region', '')
        if not isinstance(name, str) or not name or not re.fullmatch(r'[a-z]{2}(?:-gov)?-[a-z]+-\d', region):
            return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '서버 이름 또는 AWS 리전 설정을 확인해 주세요.'}
        grouped[region].append(name)
    if not grouped:
        return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '조회할 AWS 서버가 설정되지 않았습니다.'}
    if single_read:
        # One explicitly approved diagnostic targets only the known Spain region.
        if 'eu-south-2' not in grouped:
            return {'ok': False, 'code': 'DIAGNOSTIC_TARGET_MISSING', 'message': '한 번만 확인할 스페인 서버가 설정되지 않았습니다.'}
        grouped = {'eu-south-2': grouped['eu-south-2']}

    try:
        import boto3
        from botocore.config import Config
        from botocore.session import Session as BotocoreSession
        from botocore.exceptions import (ProfileNotFound, NoCredentialsError, CredentialRetrievalError,
            TokenRetrievalError, LoginError, LoginInsufficientPermissions, MissingDependencyException,
            ClientError, EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError, ProxyConnectionError, SSLError)
    except ImportError:
        # The already-installed local project dependencies are optional.
        local_deps = HERE.parent.parent / 'dx-test-deps'
        if local_deps.is_dir():
            sys.path.insert(0, str(local_deps))
        try:
            import boto3
            from botocore.config import Config
            from botocore.session import Session as BotocoreSession
            from botocore.exceptions import (ProfileNotFound, NoCredentialsError, CredentialRetrievalError,
                TokenRetrievalError, LoginError, LoginInsufficientPermissions, MissingDependencyException,
                ClientError, EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError, ProxyConnectionError, SSLError)
        except ImportError:
            return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '이 PC에 AWS 라이브러리(boto3)가 필요합니다.'}

    try:
        # Use this Windows user's profile files, not sandbox-specific overrides.
        # Only the SDK reads them; the application never displays their contents.
        aws_home = Path.home() / '.aws'
        core = BotocoreSession()
        core.set_config_variable('config_file', str(aws_home / 'config'))
        core.set_config_variable('credentials_file', str(aws_home / 'credentials'))
        # Use a dedicated profile; never switch this PC's default AWS profile.
        session = boto3.Session(botocore_session=core, profile_name=VIEWER_PROFILE)
        if session.get_credentials() is None:
            return {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': '이 PC에 AWS 로그인 정보가 없습니다.'}
        retries = {'total_max_attempts': 1} if single_read else {'max_attempts': 1}
        options = Config(connect_timeout=4, read_timeout=8, retries=retries)
        sts = session.client('sts', region_name='us-east-1', config=options)
        identity = sts.get_caller_identity()
        if identity.get('Account') != account:
            return {'ok': False, 'code': 'ACCOUNT_MISMATCH', 'message': '기존 DX 서버가 있는 AWS 계정으로 다시 로그인해 주세요.'}
        # Do not expose identity details. EC2 calls below are read-only even
        # when the user explicitly chooses an existing broader AWS login.

        results = {}
        for region, names in grouped.items():
            matches = {name: [] for name in names}
            client = session.client('ec2', region_name=region, config=options)
            filters = [{'Name': 'tag:Name', 'Values': names}]
            if single_read:
                pages = [client.describe_instances(Filters=filters, MaxResults=1000)]
            else:
                pages = client.get_paginator('describe_instances').paginate(Filters=filters)
            incomplete = False
            for page in pages:
                incomplete = bool(page.get('NextToken')) if single_read else False
                for reservation in page.get('Reservations', []):
                    for instance in reservation.get('Instances', []):
                        name = next((tag.get('Value') for tag in instance.get('Tags', [])
                                     if tag.get('Key') == 'Name'), None)
                        if name in matches:
                            matches[name].append(instance.get('State', {}).get('Name', 'unknown'))
            for name, states in matches.items():
                # Never choose arbitrarily if multiple EC2 instances share a name.
                results[name] = {'state': ('not_checked' if incomplete and len(states) < 2 else
                                           states[0] if len(states) == 1 else
                                           'not_found' if not states else 'ambiguous'), 'region': region}
        return {'ok': True, 'servers': results, 'complete': not incomplete}
    except LoginInsufficientPermissions:
        return {'ok': False, 'code': 'LOGIN_PERMISSION', 'message': 'AWS 로그인에 필요한 권한이 없습니다. 읽기 전용 로그인 권한을 확인해 주세요.'}
    except MissingDependencyException:
        return {'ok': False, 'code': 'LOCAL_DEPENDENCY', 'message': '이 PC에 AWS 로그인용 구성 요소가 없습니다.'}
    except ProfileNotFound:
        return {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': '이 PC에 전용 AWS 로그인 프로필이 아직 저장되지 않았습니다.'}
    except (NoCredentialsError, CredentialRetrievalError, TokenRetrievalError, LoginError):
        return {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': 'AWS 로그인이 필요하거나 만료되었습니다.'}
    except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError, ProxyConnectionError, SSLError):
        return {'ok': False, 'code': 'NETWORK_ERROR', 'message': '이 PC에서 AWS에 연결하지 못했습니다. 네트워크 연결을 확인해 주세요.'}
    except ClientError as error:
        # Inspect only a fixed error category, never the account, identity, or raw message.
        aws_code = error.response.get('Error', {}).get('Code', '')
        if aws_code in ('AccessDenied', 'AccessDeniedException', 'UnauthorizedOperation', 'AuthFailure'):
            return {'ok': False, 'code': 'READ_PERMISSION', 'message': '서버 상태를 읽을 권한이 없습니다. AWS 읽기 전용 권한을 확인해 주세요.'}
        if aws_code in ('ExpiredToken', 'ExpiredTokenException', 'InvalidClientTokenId', 'UnrecognizedClientException'):
            return {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': 'AWS 로그인이 필요하거나 만료되었습니다.'}
        return {'ok': False, 'code': 'AWS_ERROR', 'message': 'AWS에서 상태 조회를 처리하지 못했습니다. 설정을 확인해 주세요.'}
    except Exception:
        # Do not expose credentials or raw SDK exception details to the browser.
        return {'ok': False, 'code': 'READ_FAILED', 'message': 'AWS 상태를 조회하지 못했습니다. 로그인과 읽기 전용 권한을 확인해 주세요.'}


class Handler(BaseHTTPRequestHandler):
    def send_json(self, result):
        content = json.dumps(result, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        global login_process
        # Only the local page can save settings or initiate interactive login.
        origin = self.headers.get('Origin')
        fetch_site = self.headers.get('Sec-Fetch-Site')
        host = self.headers.get('Host')
        if (self.path not in ('/api/login', '/api/connection-settings') or
                host not in (f'127.0.0.1:{PORT}', f'localhost:{PORT}') or
                origin != f'http://{host}' or
                (fetch_site and fetch_site not in ('same-origin', 'none')) or
                self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json'):
            self.send_error(403)
            return

        if self.path == '/api/connection-settings':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096:
                    raise ValueError
                settings = json.loads(self.rfile.read(length).decode('utf-8'))
            except (ValueError, UnicodeError):
                self.send_json({'ok': False, 'message': '연결 설정을 확인해 주세요.'})
                return
            self.send_json(save_connection_settings(settings))
            return

        cli = Path.home() / 'AppData' / 'Local' / 'Programs' / 'Amazon' / 'AWSCLIV2' / 'aws.exe'
        if not cli.is_file():
            result = {'ok': False, 'message': '이 PC에서 AWS CLI를 찾을 수 없습니다.'}
        else:
            try:
                # AWS opens its own browser authentication flow. Do not capture
                # or inspect the login process, its output, or credentials.
                with login_lock:
                    if login_process is None or login_process.poll() is not None:
                        user_env = os.environ.copy()
                        user_env['LOCALAPPDATA'] = str(Path.home() / 'AppData' / 'Local')
                        for key in ('AWS_CONFIG_FILE', 'AWS_SHARED_CREDENTIALS_FILE', 'AWS_PROFILE',
                                    'AWS_DEFAULT_PROFILE', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY',
                                    'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN'):
                            user_env.pop(key, None)
                        terminal = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32' / 'cmd.exe'
                        login_script = HERE / 'aws_login.cmd'
                        login_process = subprocess.Popen([str(terminal), '/d', '/c', str(login_script)], cwd=str(HERE),
                                                        env=user_env, creationflags=subprocess.CREATE_NEW_CONSOLE)
                result = {'ok': True, 'message': 'AWS 로그인 창과 명령 창의 안내를 직접 완료해 주세요.'}
            except OSError as error:
                code = getattr(error, 'winerror', None) or error.errno
                result = {'ok': False, 'message': 'AWS 로그인 프로그램을 열지 못했습니다. 실행 오류 코드: ' + str(code or '확인 불가')}
        self.send_json(result)

    def do_GET(self):
        if self.headers.get('Host') not in (f'127.0.0.1:{PORT}', f'localhost:{PORT}'):
            self.send_error(403)
            return
        if self.path in ('/api/status', '/api/login-progress', '/api/connection-settings') and self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):
            self.send_error(403)
            return
        if self.path == '/' or self.path.startswith('/?'):
            content = (HERE / 'index.html').read_bytes()
            content_type = 'text/html; charset=utf-8'
        elif self.path == '/api/status':
            content = json.dumps(status(), ensure_ascii=False).encode('utf-8')
            content_type = 'application/json; charset=utf-8'
        elif self.path == '/api/login-progress':
            with login_lock:
                result = None if login_process is None else login_process.poll()
            progress = 'not_started' if login_process is None else 'waiting' if result is None else 'complete' if result == 0 else 'failed'
            content = json.dumps({'progress': progress}).encode('utf-8')
            content_type = 'application/json; charset=utf-8'
        elif self.path == '/api/connection-settings':
            content = json.dumps({'configured': load_connection_settings() is not None}).encode('utf-8')
            content_type = 'application/json; charset=utf-8'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format, *args):
        return


if __name__ == '__main__':
    print(f'내 PC 전용 DX 화면: http://127.0.0.1:{PORT}/', flush=True)
    print('읽기 전용. 종료하려면 Ctrl+C를 누르세요.', flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
