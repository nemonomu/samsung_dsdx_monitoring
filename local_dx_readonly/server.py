"""PC-local DX infrastructure view. Cloud control requires a user request."""
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread

import gcp
from cloud_inventory import aws_targets, describe_target, lookup_ec2

HERE = Path(__file__).resolve().parent
PORT = 18766
VIEWER_PROFILE = 'dx-viewer-readonly'
PRIVATE_SETTINGS = Path.home() / 'AppData' / 'Local' / 'DXInfra' / 'connection.json'
login_lock = Lock()
login_process = None
links_lock = Lock()
server_links = {}
last_view = {}
session_lock = Lock()
restoring = False
restore_errors = {}
os.environ['AWS_EC2_METADATA_DISABLED'] = 'true'
if (HERE / 'deps').is_dir():
    sys.path.insert(0, str(HERE / 'deps'))


def valid_connection_settings(settings):
    if not isinstance(settings, dict):
        return False
    account = settings.get('account_id')
    return isinstance(account, str) and re.fullmatch(r'[0-9]{12}', account) is not None


def clear_view():
    """Forget the screen session without touching other AWS applications."""
    with links_lock:
        server_links.clear()
        last_view.clear()


def cached_view():
    """Only the public fields from the last successful lookup, never a new AWS call."""
    with links_lock:
        if last_view.get('expires_at') and time.time() >= last_view['expires_at']:
            server_links.clear()
            last_view.clear()
        if not last_view:
            return {'ok': True, 'connected': False}
        return {'ok': True, 'connected': True, **last_view,
                'servers': {k: dict(v) for k, v in last_view['servers'].items()}}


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
        clear_view()
        return {'ok': True, 'message': '연결 설정을 이 PC에 저장했습니다. AWS 로그인을 눌러 주세요.'}
    except OSError:
        return {'ok': False, 'message': '이 PC에 연결 설정을 저장하지 못했습니다.'}
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def valid_targets(targets):
    if not isinstance(targets, list) or not targets or len(targets) > 150:
        return False
    keys = set()
    for target in targets:
        if not isinstance(target, dict):
            return False
        key, names, region = target.get('key'), target.get('names'), target.get('region', '')
        if (not isinstance(key, str) or not key or len(key) > 260 or key in keys or
                not isinstance(names, list) or not 1 <= len(names) <= 4 or
                not isinstance(region, str) or
                (region and not re.fullmatch(r'[a-z]{2}(?:-[a-z0-9]+)+-\d', region))):
            return False
        if any(not isinstance(name, str) or not name or len(name) > 255 or
               not name.isprintable() or any(c in name for c in '*?\\') for name in names):
            return False
        keys.add(key)
    return True


def registered_targets(targets):
    """Keep a browser edit from granting control over another EC2 instance."""
    if not valid_targets(targets):
        return False
    try:
        return targets == aws_targets(t['key'] for t in targets)
    except (OSError, TypeError, ValueError):
        return False


def remember(cloud, keys):
    """Keep only registered lookup keys on this PC. Never persist credentials or control state."""
    path = PRIVATE_SETTINGS.with_name('resume-' + cloud + '.json')
    # An empty GCP list records an explicit logout, distinct from a first visit.
    if not keys and cloud != 'gcp':
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    try:
        temporary.write_text(json.dumps(keys), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def saved_keys(cloud):
    try:
        path = PRIVATE_SETTINGS.with_name('resume-' + cloud + '.json')
        keys = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(keys, list) and all(isinstance(k, str) for k in keys):
            return list(dict.fromkeys(keys))
    except (OSError, ValueError):
        pass
    return []


def gcp_auto_connect():
    marker = PRIVATE_SETTINGS.with_name('resume-gcp.json')
    return (gcp.CLI.is_file() and (gcp.BASE / 'gcp-project.txt').is_file()
            and (not marker.exists() or bool(saved_keys('gcp'))))


def restore_connections():
    """Run once per program start. Browser reloads only see cached, revalidated results."""
    global restoring

    def restore(cloud):
        keys = saved_keys(cloud)
        if not keys:
            return
        try:
            if cloud == 'aws':
                targets = aws_targets(keys)
                result = status(targets=targets) if targets else None
            else:
                keys = [k for k in keys if k in gcp.ZONES]
                result = gcp.status(keys) if keys else None
            if result and not result.get('connected'):
                restore_errors[cloud] = result.get('message') or '다시 로그인해 주세요.'
        except Exception:
            restore_errors[cloud] = '자동 연결하지 못했습니다. 다시 로그인해 주세요.'

    with session_lock:
        try:
            restore_errors.clear()
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(restore, ('aws', 'gcp')))
        finally:
            restoring = False


def lookup_screen_servers(session, options, targets, account, expires_at=None):
    results, links, unique, failed = lookup_ec2(session, options, targets, account)
    with links_lock:
        server_links.clear()
        server_links.update(links)
        last_view.update(servers=results, checked_at=int(time.time()), expires_at=expires_at)
    summary = {'total': len(unique), 'running': sum(state == 'running' for state in unique.values()),
               'stopped': sum(state == 'stopped' for state in unique.values())}
    return {**cached_view(), 'summary': summary, 'partial': bool(failed),
            'failed_regions': [{'region': region, 'reason': reason} for region, reason in sorted(failed.items())]}


def set_state(keys, state, watching=False):
    # Caller holds links_lock. Only publish state, never instance IDs or addresses.
    for key in keys:
        server_links[key]['state'] = state
        last_view['servers'][key].update(state=state, control=state in ('running', 'stopped'),
                                         watching=watching)


def follow_transition(client, target, keys, transition):
    """Only follow this user-requested change. The old state can briefly reappear."""
    final = 'running' if transition == 'pending' else 'stopped'
    for _ in range(60):
        time.sleep(3)
        with links_lock:
            if server_links.get(keys[0]) is not target:
                return
        try:
            instance = describe_target(client, target)
            state = instance.get('State', {}).get('Name') if instance else 'unknown'
        except Exception:
            continue
        if state not in (final, 'unknown', 'terminated', 'shutting-down'):
            continue
        with links_lock:
            if server_links.get(keys[0]) is target:
                set_state(keys, state)
        return
    with links_lock:
        if server_links.get(keys[0]) is target:
            set_state(keys, 'unknown')


def remove_rdp_after_exit(process, path):
    process.wait()
    path.unlink(missing_ok=True)


def open_rdp(instance, *, provider, windows_user=''):
    # Use only the address returned by the cloud for the verified, running target.
    if provider not in ('aws', 'gcp'):
        return {'ok': False, 'message': '지원하지 않는 서버입니다.'}
    if provider == 'gcp' and (not isinstance(windows_user, str) or len(windows_user) > 256
                              or not windows_user.isprintable() or ':' in windows_user
                              or windows_user != windows_user.strip()):
        return {'ok': False, 'message': 'Windows 사용자 이름을 확인해 주세요.'}
    address = instance.get('PublicIpAddress') or instance.get('PrivateIpAddress')
    try:
        host = str(ipaddress.IPv4Address(address))
    except ValueError:
        return {'ok': False, 'message': '원격 데스크톱에 사용할 서버 주소가 없습니다.'}
    desktop = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32' / 'mstsc.exe'
    path = None
    try:
        # Always supply a Windows name. Only the native prompt handles the password.
        name = windows_user if provider == 'gcp' and windows_user else 'Administrator'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-16', newline='\r\n',
                                         prefix='dx-', suffix='.rdp', delete=False) as config:
            path = Path(config.name)
            config.write(f'full address:s:{host}\nusername:s:{name}\n')
        process = subprocess.Popen([str(desktop), str(path), '/prompt'], shell=False)
    except OSError:
        if path is not None:
            path.unlink(missing_ok=True)
        return {'ok': False, 'message': 'Windows 원격 데스크톱을 열지 못했습니다.'}
    Thread(target=remove_rdp_after_exit, args=(process, path), daemon=True).start()
    if provider == 'gcp':
        return {'ok': True, 'message': 'Windows 보안 창에서 암호 칸을 선택하고 Win+V로 암호를 붙여넣은 뒤 Enter를 누르세요.'}
    return {'ok': True, 'message': 'Windows 보안 창의 암호 칸에 Ctrl+V로 붙여넣고 Enter를 누르세요.'}


def control_instance(payload):
    """Act only on an exact, previously looked-up instance after a user request."""
    if not isinstance(payload, dict) or payload.get('confirmed') is not True:
        return {'ok': False, 'message': '서버 제어 확인이 필요합니다.'}
    key, action = payload.get('key'), payload.get('action')
    if not isinstance(key, str) or action not in ('start', 'stop', 'rdp'):
        return {'ok': False, 'message': '서버 제어 요청을 확인해 주세요.'}
    with links_lock:
        target = server_links.get(key)
        if not target or (last_view.get('expires_at') and time.time() >= last_view['expires_at']):
            return {'ok': False, 'message': '서버 상태를 다시 확인해 주세요.'}
        if payload.get('region') != target['region']:
            return {'ok': False, 'message': 'AWS 리전이 변경되었습니다. 서버를 다시 확인해 주세요.'}
        expected = 'stopped' if action == 'start' else 'running'
        if target['state'] != expected:
            return {'ok': False, 'message': '이미 처리 중이거나 서버 상태가 바뀌었습니다.'}
        connection = load_connection_settings()
        if not connection or hashlib.sha256(connection['account_id'].encode('ascii')).digest() != target['account_hash']:
            return {'ok': False, 'message': 'AWS 계정 연결을 다시 확인해 주세요.'}
        try:
            import boto3
            from botocore.config import Config
            from botocore.session import Session as BotocoreSession
            core = BotocoreSession()
            aws_home = Path.home() / '.aws'
            core.set_config_variable('config_file', str(aws_home / 'config'))
            core.set_config_variable('credentials_file', str(aws_home / 'credentials'))
            session = boto3.Session(botocore_session=core, profile_name=VIEWER_PROFILE)
            options = Config(connect_timeout=4, read_timeout=8, retries={'total_max_attempts': 1})
            if session.client('sts', region_name='us-east-1', config=options).get_caller_identity().get('Account') != connection['account_id']:
                return {'ok': False, 'message': '로그인한 AWS 계정을 다시 확인해 주세요.'}
            client = session.client('ec2', region_name=target['region'], config=options)
            related = [name for name, item in server_links.items()
                       if item['region'] == target['region'] and item['id'] == target['id']]
            instance = describe_target(client, target)
            if not instance or instance.get('State', {}).get('Name') != expected:
                set_state(related, 'unknown')
                return {'ok': False, 'message': '서버 이름이나 상태가 변경되었습니다. AWS에 다시 연결해 주세요.'}
            if action == 'rdp':
                return open_rdp(instance, provider='aws')
            if action == 'start':
                client.start_instances(InstanceIds=[target['id']])
                state = 'pending'
            else:
                client.stop_instances(InstanceIds=[target['id']])
                state = 'stopping'
            set_state(related, state, watching=True)
            Thread(target=follow_transition, args=(client, server_links[related[0]], related, state),
                   daemon=True).start()
            return {'ok': True, 'state': state, 'keys': related}
        except Exception as error:
            response = getattr(error, 'response', {})
            aws_code = response.get('Error', {}).get('Code', '') if isinstance(response, dict) else ''
            if aws_code in ('UnauthorizedOperation', 'AccessDenied', 'AccessDeniedException'):
                return {'ok': False, 'message': '이 서버를 제어할 AWS 권한이 없습니다.'}
            return {'ok': False, 'message': '요청 결과를 확인하지 못했습니다. AWS 상태를 확인한 뒤 다시 시도해 주세요.'}


def status(*, single_read=False, targets=None):
    if targets is not None:
        clear_view()
    connection = load_connection_settings()
    if connection is None:
        return {'ok': False, 'code': 'CONNECTION_REQUIRED', 'message': '먼저 기존 서버가 있는 AWS 계정을 설정해 주세요.'}
    account = connection['account_id']

    grouped = defaultdict(list)
    if targets is None:
        try:
            config = json.loads((HERE / 'config.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '서버 목록 설정 파일을 읽을 수 없습니다.'}
        for target in config.get('targets', []):
            name, region = target.get('name', ''), target.get('region', '')
            if not isinstance(name, str) or not name or not re.fullmatch(r'[a-z]{2}(?:-gov)?-[a-z]+-\d', region):
                return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '서버 이름 또는 AWS 리전 설정을 확인해 주세요.'}
            grouped[region].append(name)
        if not grouped:
            return {'ok': False, 'code': 'SETUP_REQUIRED', 'message': '조회할 AWS 서버가 설정되지 않았습니다.'}
        if single_read:
            if 'eu-south-2' not in grouped:
                return {'ok': False, 'code': 'DIAGNOSTIC_TARGET_MISSING', 'message': '한 번만 확인할 스페인 서버가 설정되지 않았습니다.'}
            grouped = {'eu-south-2': grouped['eu-south-2']}
    elif not registered_targets(targets):
        return {'ok': False, 'code': 'TARGET_INVALID', 'message': '서버 이름 목록을 확인해 주세요.'}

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
        credentials = session.get_credentials()
        if credentials is None:
            return {'ok': False, 'code': 'LOGIN_REQUIRED', 'message': '이 PC에 AWS 로그인 정보가 없습니다.'}
        retries = {'total_max_attempts': 1} if single_read else {'max_attempts': 1}
        options = Config(connect_timeout=4, read_timeout=8, retries=retries)
        sts = session.client('sts', region_name='us-east-1', config=options)
        identity = sts.get_caller_identity()
        if identity.get('Account') != account:
            return {'ok': False, 'code': 'ACCOUNT_MISMATCH', 'message': '기존 DX 서버가 있는 AWS 계정으로 다시 로그인해 주세요.'}
        # Do not expose identity details. EC2 calls below are read-only even
        # when the user explicitly chooses an existing broader AWS login.

        if targets is not None:
            expiry = getattr(credentials, '_expiry_time', None)
            return lookup_screen_servers(session, options, targets, account,
                                         int(expiry.timestamp()) if expiry else None)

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
        if (self.path not in ('/api/login', '/api/connection-settings', '/api/status', '/api/control', '/api/logout',
                              '/api/gcp/login', '/api/gcp/status', '/api/gcp/control', '/api/gcp/logout') or
                host not in (f'127.0.0.1:{PORT}', f'localhost:{PORT}') or
                origin != f'http://{host}' or
                (fetch_site and fetch_site not in ('same-origin', 'none')) or
                self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json'):
            self.send_error(403)
            return

        if self.path in ('/api/logout', '/api/gcp/logout'):
            cloud = 'gcp' if self.path == '/api/gcp/logout' else 'aws'
            with session_lock:
                try:
                    remember(cloud, [])
                except OSError:
                    self.send_error(500)
                    return
                restore_errors.pop(cloud, None)
                if cloud == 'gcp':
                    gcp.logout()
                else:
                    clear_view()
            self.send_json({'ok': True, 'connected': False})
            return

        if self.path in ('/api/connection-settings', '/api/status', '/api/control',
                         '/api/gcp/status', '/api/gcp/control', '/api/gcp/login'):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 65536:
                    raise ValueError
                settings = json.loads(self.rfile.read(length).decode('utf-8'))
            except (ValueError, UnicodeError):
                self.send_json({'ok': False, 'message': '연결 설정을 확인해 주세요.'})
                return
            with session_lock:
                if self.path == '/api/connection-settings':
                    result = save_connection_settings(settings)
                elif self.path == '/api/gcp/login':
                    result = gcp.login(settings)
                elif self.path == '/api/status':
                    result = status(targets=settings.get('targets', []) if isinstance(settings, dict) else [])
                elif self.path == '/api/gcp/status':
                    result = gcp.status(settings.get('keys') if isinstance(settings, dict) else None)
                elif self.path == '/api/gcp/control':
                    result = gcp.control(settings, open_rdp)
                else:
                    result = control_instance(settings)
                if self.path in ('/api/status', '/api/gcp/status', '/api/connection-settings') and result.get('ok'):
                    cloud = 'gcp' if self.path == '/api/gcp/status' else 'aws'
                    restore_errors.pop(cloud, None)
                    try:
                        remember(cloud, list(result.get('servers', {})))
                    except OSError:
                        result['resume_warning'] = '이 PC에 로그인 유지 설정을 저장하지 못했습니다.'
            self.send_json(result)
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
        if self.path.startswith('/api/') and self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):
            self.send_error(403)
            return
        if self.path == '/' or self.path.startswith('/?'):
            content = (HERE / 'index.html').read_bytes()
            content_type = 'text/html; charset=utf-8'
        elif self.path == '/api/session':
            self.send_json({**cached_view(), 'gcp': gcp.session(), 'restoring': restoring,
                            'gcp_auto_connect': gcp_auto_connect(),
                            'restore_errors': restore_errors.copy()})
            return
        elif self.path == '/api/gcp/login-progress':
            self.send_json(gcp.login_progress())
            return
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
    print('서버 제어는 화면에서 확인한 경우에만 실행됩니다. 종료하려면 Ctrl+C를 누르세요.', flush=True)
    httpd = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    restoring = True
    Thread(target=restore_connections, daemon=True).start()
    httpd.serve_forever()
