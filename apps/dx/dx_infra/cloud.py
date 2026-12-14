"""DX website cloud clients. All destinations come from the checked-in registry."""
import hashlib
import json
import re

from django.conf import settings

from local_dx_readonly.cloud_inventory import STATES, ZONES, aws_targets, describe_target, lookup_ec2

AWS = {target['key']: target for target in aws_targets()}
REGISTRY = {'aws': AWS, 'gcp': ZONES}


class CloudError(Exception):
    """Only fixed, user-safe messages may be exposed to the browser."""


def binding(scope, region, instance_id):
    return hashlib.sha256(f'{scope}/{region}/{instance_id}'.encode()).hexdigest()


class Amazon:
    def __init__(self):
        self.account = getattr(settings, 'DX_INFRA_AWS_ACCOUNT_ID', '')
        if not re.fullmatch(r'[0-9]{12}', self.account):
            raise CloudError('홈페이지에 AWS 계정 설정이 필요합니다.')
        import boto3
        from botocore.config import Config

        self.session = boto3.Session()
        self.options = Config(connect_timeout=3, read_timeout=6, retries={'total_max_attempts': 1})
        sts = self.session.client('sts', region_name='us-east-1', config=self.options)
        if sts.get_caller_identity().get('Account') != self.account:
            raise CloudError('홈페이지의 AWS 연결 계정이 설정과 다릅니다.')

    def read(self, keys):
        rows, links, _, _ = lookup_ec2(self.session, self.options, [AWS[k] for k in keys], self.account)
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
            return instance.get('PublicIpAddress') or instance.get('PrivateIpAddress')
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
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/compute'])
    return AuthorizedSession(credentials)


class Google:
    def __init__(self):
        self.project = getattr(settings, 'DX_INFRA_GCP_PROJECT', '')
        if not re.fullmatch(r'[a-z][a-z0-9-]{4,28}[a-z0-9]', self.project):
            raise CloudError('홈페이지에 GCP 프로젝트 설정이 필요합니다.')
        self.session = google_session()
        self.addresses = {}

    def url(self, key):
        name = json.loads(key)[2]
        return (f'https://compute.googleapis.com/compute/v1/projects/{self.project}'
                f'/zones/{ZONES[key]}/instances/{name}')

    def read(self, keys):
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
            except Exception:
                # Another registered zone may still be reachable. Do not log provider payloads.
                continue
        return rows

    def execute(self, key, action):
        if action == 'rdp':
            return self.addresses[key]
        if action not in ('start', 'stop'):
            raise CloudError('지원하지 않는 요청입니다.')
        result = self.session.post(self.url(key) + '/' + action, timeout=(3, 8), allow_redirects=False)
        result.raise_for_status()
        if not 200 <= result.status_code < 300 or result.json().get('error'):
            raise CloudError('GCP에서 요청을 처리하지 못했습니다. 다시 연결해 주세요.')

    def close(self):
        self.session.close()
