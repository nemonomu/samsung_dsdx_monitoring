"""DX website cloud clients. All destinations come from the checked-in registry."""
import hashlib
import json
import re
from datetime import datetime, timezone

from django.conf import settings

from local_dx_readonly.cloud_inventory import STATES, ZONES, aws_targets, describe_target, lookup_ec2

AWS = {target['key']: target for target in aws_targets()}
REGISTRY = {'aws': AWS, 'gcp': ZONES}


class CloudError(Exception):
    """Only fixed, user-safe messages may be exposed to the browser."""


class RdpPending(CloudError):
    """The AWS connection can be retried before sending any credentials."""


def _console_thumbprint(client, instance):
    # EC2Launch prints the listener thumbprint on boot. Never accept an older boot
    # or fall back to an earlier line if the latest record is incomplete.
    try:
        result = client.get_console_output(InstanceId=instance['InstanceId'], Latest=True)
    except Exception:
        raise CloudError('AWS에서 원격 인증서를 조회하지 못했습니다. 잠시 후 다시 시도해 주세요.') from None
    marker = 'RDPCERTIFICATE-THUMBPRINT:'
    output = result.get('Output') or ''
    line = next((s for s in reversed(output.splitlines()) if marker in s), '')
    match = re.fullmatch(r'(\d{4}/\d\d/\d\d \d\d:\d\d:\d\dZ): RDPCERTIFICATE-THUMBPRINT: ([0-9a-fA-F]{40})', line.strip())
    if result.get('InstanceId') != instance['InstanceId']:
        raise CloudError('AWS 인증서 기록의 서버가 다릅니다. 서버를 다시 확인해 주세요.')
    if not line:
        raise RdpPending('AWS 인증서 기록을 기다리고 있습니다.')
    if match:
        try:
            stamp = datetime.strptime(match[1], '%Y/%m/%d %H:%M:%SZ').replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        else:
            if stamp < instance['LaunchTime']:
                raise RdpPending('AWS 인증서 기록을 기다리고 있습니다.')
            if stamp <= datetime.now(timezone.utc):
                return match[2].lower()
    raise CloudError('AWS 원격 인증서 기록을 확인할 수 없습니다. 부팅 로그를 확인해 주세요.')


def binding(scope, region, instance_id):
    return hashlib.sha256(f'{scope}/{region}/{instance_id}'.encode()).hexdigest()


class Amazon:
    def __init__(self):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import CredentialRetrievalError, NoCredentialsError, PartialCredentialsError

        expected = getattr(settings, 'DX_INFRA_AWS_ACCOUNT_ID', '')
        if expected and not re.fullmatch(r'[0-9]{12}', expected):
            raise CloudError('홈페이지에 지정된 AWS 계정 설정을 확인해 주세요.')
        self.options = Config(connect_timeout=3, read_timeout=6, retries={'total_max_attempts': 1})
        try:
            self.session = boto3.Session()
            # Without an operator pin, only a workload role may select the account.
            if not expected:
                credentials = self.session.get_credentials()
                if getattr(credentials, 'method', None) not in (
                        'iam-role', 'container-role', 'assume-role-with-web-identity'):
                    raise CloudError('홈페이지 서버에 AWS 실행 역할(IAM)이 필요합니다.')
            sts = self.session.client('sts', region_name='us-east-1', config=self.options)
            self.account = sts.get_caller_identity().get('Account', '')
        except (NoCredentialsError, PartialCredentialsError, CredentialRetrievalError):
            raise CloudError('홈페이지 서버의 AWS 실행 역할을 확인해 주세요.') from None
        if not re.fullmatch(r'[0-9]{12}', self.account) or (expected and self.account != expected):
            raise CloudError('홈페이지의 AWS 연결 계정이 설정과 다릅니다.')

    def read(self, keys):
        rows, links, _, failures = lookup_ec2(self.session, self.options, [AWS[k] for k in keys], self.account)
        if not links and 'permission' in failures.values():
            raise CloudError('홈페이지 서버에 AWS 인스턴스 조회 권한이 필요합니다.')
        self.links = links
        for key, item in links.items():
            rows[key]['binding'] = binding(self.account, item['region'], item['id'])
        return rows

    def execute(self, key, action):
        target = self.links[key]
        client = self.session.client('ec2', region_name=target['region'], config=self.options)
        if action == 'rdp':
            instance = describe_target(client, target)
            if not instance or instance.get('State', {}).get('Name') != 'running':
                raise CloudError('실행 중인 서버를 다시 확인해 주세요.')
            address = instance.get('PublicIpAddress') or instance.get('PrivateIpAddress')
            return address, _console_thumbprint(client, instance)
        if action == 'start':
            client.start_instances(InstanceIds=[target['id']])
        elif action == 'stop':
            client.stop_instances(InstanceIds=[target['id']])
        else:
            raise CloudError('지원하지 않는 요청입니다.')

    def close(self):
        self.links = {}


def google_session():
    import google.auth
    from google.auth import compute_engine, external_account
    from google.auth.exceptions import DefaultCredentialsError
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    try:
        credentials, project = google.auth.default(scopes=['https://www.googleapis.com/auth/compute'])
    except DefaultCredentialsError:
        raise CloudError('홈페이지 서버에 GCP 서비스 계정 또는 워크로드 인증이 필요합니다.') from None
    # Do not share a developer's personal Google login with other DX users.
    workload = isinstance(credentials, external_account.Credentials) and not credentials.is_workforce_pool
    if not workload and not isinstance(credentials, (service_account.Credentials, compute_engine.Credentials)):
        raise CloudError('GCP 연결에는 홈페이지 서버 전용 인증이 필요합니다.')
    project = getattr(settings, 'DX_INFRA_GCP_PROJECT', '') or project
    if not project or not re.fullmatch(r'[a-z][a-z0-9-]{4,28}[a-z0-9]', project):
        raise CloudError('홈페이지 서버에서 GCP 프로젝트를 확인할 수 없습니다.')
    return AuthorizedSession(credentials), project


class Google:
    def __init__(self):
        self.session, self.project = google_session()
        self.addresses = {}

    def url(self, key):
        name = json.loads(key)[2]
        return (f'https://compute.googleapis.com/compute/v1/projects/{self.project}'
                f'/zones/{ZONES[key]}/instances/{name}')

    def read(self, keys):
        from google.auth.exceptions import RefreshError

        rows = {}
        for key in keys:
            zone = ZONES[key]
            rows[key] = {'state': 'lookup_failed', 'region': zone}
            try:
                result = self.session.get(self.url(key), timeout=(3, 5), allow_redirects=False,
                                          params={'fields': 'id,name,zone,status,networkInterfaces'})
                if result.status_code in (401, 403, 404):
                    rows[key]['state'] = {401: 'service_auth', 403: 'denied', 404: 'not_found'}[result.status_code]
                    continue
                result.raise_for_status()
                vm = result.json()
                if (vm['name'] != json.loads(key)[2] or vm['zone'].rsplit('/', 1)[-1] != zone
                        or not str(vm['id']).isdigit()):
                    continue
                nic = (vm.get('networkInterfaces') or [{}])[0]
                self.addresses[key] = next((v['natIP'] for v in nic.get('accessConfigs') or []
                                            if v.get('natIP')), nic.get('networkIP'))
                rows[key].update(state=STATES.get(vm['status'], 'unknown'),
                                 binding=binding(self.project, zone, vm['id']))
            except RefreshError:
                raise CloudError('홈페이지 서버의 GCP 인증을 갱신하지 못했습니다.') from None
            except Exception:
                # Another registered zone may still be reachable. Do not log provider payloads.
                continue
        return rows

    def execute(self, key, action):
        if action == 'rdp':
            return self.addresses[key], None
        if action not in ('start', 'stop'):
            raise CloudError('지원하지 않는 요청입니다.')
        result = self.session.post(self.url(key) + '/' + action, timeout=(3, 8), allow_redirects=False)
        result.raise_for_status()
        if not 200 <= result.status_code < 300 or result.json().get('error'):
            raise CloudError('GCP에서 요청을 처리하지 못했습니다. 다시 연결해 주세요.')

    def close(self):
        self.session.close()
