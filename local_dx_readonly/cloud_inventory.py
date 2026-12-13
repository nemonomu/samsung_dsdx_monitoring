"""Registry and cloud lookups shared by the desktop and the Django monitor.

No credentials, login state, or control actions are kept here.
"""
import hashlib
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ZONES = json.loads(Path(__file__).with_name('gcp_zones.json').read_text(encoding='utf-8'))
STATES = {'RUNNING': 'running', 'TERMINATED': 'stopped', 'PROVISIONING': 'pending',
          'STAGING': 'pending', 'PENDING': 'pending', 'PENDING_STOP': 'stopping',
          'STOPPING': 'stopping', 'SUSPENDING': 'suspending', 'SUSPENDED': 'suspended',
          'REPAIRING': 'repairing'}


def aws_targets(keys=None):
    regions = json.loads((HERE / 'monitor_regions.json').read_text(encoding='utf-8'))
    targets = []
    for key in (regions if keys is None else keys):
        if key not in regions or regions[key] == 'me-south-1':
            continue
        area, name = json.loads(key)
        names = [name, name + ' '] if (area, name) == ('SEM', 'Liverpool,HomeDepot') else [name]
        targets.append({'key': key, 'region': regions[key], 'names': names})
    return targets


def lookup_ec2(session, options, targets, account):
    """Read exact server names only in the regions configured for the screen."""
    region_names = defaultdict(set)
    for target in targets:
        region = target.get('region', '')
        if region and region != 'me-south-1':
            region_names[region].update(target['names'])
    clients, failed = {}, {}

    def failure_type(error):
        response = getattr(error, 'response', {})
        code = response.get('Error', {}).get('Code', '') if isinstance(response, dict) else ''
        if code in ('UnauthorizedOperation', 'AccessDenied', 'AccessDeniedException', 'AuthFailure'):
            return 'permission'
        if code in ('RequestLimitExceeded', 'Throttling', 'ThrottlingException'):
            return 'throttled'
        if type(error).__name__ in ('EndpointConnectionError', 'ConnectTimeoutError', 'ReadTimeoutError', 'ProxyConnectionError', 'SSLError'):
            return 'network'
        return 'other'

    for region in region_names:
        try:
            clients[region] = session.client('ec2', region_name=region, config=options)
        except Exception as error:
            failed[region] = failure_type(error)

    def read_region(region, client):
        found = []
        names = sorted(region_names[region])
        for offset in range(0, len(names), 50):
            filters = [{'Name': 'tag:Name', 'Values': names[offset:offset + 50]},
                       {'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            for page in client.get_paginator('describe_instances').paginate(Filters=filters):
                for reservation in page.get('Reservations', []):
                    for instance in reservation.get('Instances', []):
                        actual = next((tag.get('Value') for tag in instance.get('Tags', [])
                                       if tag.get('Key') == 'Name'), None)
                        instance_id = instance.get('InstanceId', '')
                        state = instance.get('State', {}).get('Name', 'unknown')
                        if (actual in names and isinstance(instance_id, str) and
                                re.fullmatch(r'i-(?:[0-9a-f]{8}|[0-9a-f]{17})', instance_id) and
                                state in ('pending', 'running', 'stopping', 'stopped')):
                            found.append({'name': actual, 'region': region, 'id': instance_id, 'state': state})
        return found

    found = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(read_region, region, client): region for region, client in clients.items()}
        for future in as_completed(futures):
            try:
                found.extend(future.result())
            except Exception as error:
                failed[futures[future]] = failure_type(error)

    results, links, unique = {}, {}, {}
    account_hash = hashlib.sha256(account.encode('ascii')).digest()
    for target in targets:
        region = target.get('region', '')
        if not region or region == 'me-south-1':
            results[target['key']] = {'state': 'region_required'}
            continue
        matches = {(item['region'], item['id']): item for item in found
                   if item['region'] == region and item['name'] in target['names']}
        if len(matches) > 1:
            results[target['key']] = {'state': 'ambiguous'}
        elif not matches:
            results[target['key']] = {'state': 'unknown' if region in failed else 'not_found'}
        else:
            item = next(iter(matches.values()))
            results[target['key']] = {'state': item['state'], 'region': item['region'],
                                      'aws_name': item['name'], 'control': True}
            unique[(item['region'], item['id'])] = item['state']
            links[target['key']] = {**item, 'account_hash': account_hash}
    return results, links, unique, failed


def describe_target(client, target):
    result = client.describe_instances(InstanceIds=[target['id']])
    instances = [instance for reservation in result.get('Reservations', [])
                 for instance in reservation.get('Instances', []) if instance.get('InstanceId') == target['id']]
    if len(instances) != 1:
        return None
    instance = instances[0]
    name = next((tag.get('Value') for tag in instance.get('Tags', []) if tag.get('Key') == 'Name'), None)
    return instance if name == target['name'] else None
