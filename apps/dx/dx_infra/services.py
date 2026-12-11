"""Local, process-only simulation. This module never connects to AWS."""
import logging
import re
from threading import Lock

logger = logging.getLogger(__name__)

# Retailer/product combinations are examples based on the daily inspection UI.
# Server IDs are deliberately fictional; they are not EC2 instance IDs.
_RETAILERS = (
    ('SEA', '미국', 'Amazon', ('TV',)),
    ('SEA', '미국', 'Bestbuy', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEA', '미국', 'Walmart', ('TV',)),
    ('SEA', '미국', 'Costco', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEA', '미국', 'Lowes', ('REF', 'LDY', 'DRYER')),
    ('SEA', '미국', 'HomeDepot', ('REF', 'LDY', 'DRYER')),
    ('SEDA', '브라질', 'Magalu', ('TV', 'REF', 'LDY')),
    ('SEDA', '브라질', 'Casas Bahia', ('TV', 'REF', 'LDY')),
    ('SIEL', '인도', 'Amazon', ('TV', 'REF', 'LDY')),
    ('SIEL', '인도', 'Flipkart', ('TV', 'REF', 'LDY')),
    ('SIEL', '인도', 'Jiomart', ('TV', 'REF', 'LDY')),
    ('SEG', '독일', 'Amazon', ('TV', 'REF')),
    ('SEG', '독일', 'MediaMarkt', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEG', '독일', 'OTTO', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEG', '독일', 'Expert', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEM', '멕시코', 'Liverpool', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEM', '멕시코', 'Walmart', ('TV',)),
    ('SEM', '멕시코', "Sam's Club", ('TV',)),
    ('SEM', '멕시코', 'HomeDepot', ('REF', 'LDY', 'DRYER')),
    ('SEM', '멕시코', 'Coppel', ('REF', 'LDY', 'DRYER')),
    ('TSE', '태국', 'Homepro', ('TV', 'REF', 'LDY')),
    ('SEIB', '스페인', 'MediaMarkt', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEIB', '스페인', 'Carrefour', ('TV',)),
    ('SEIB', '스페인', 'ECI', ('REF', 'LDY', 'DRYER')),
    ('SEUK', '영국', 'Currys', ('TV', 'REF', 'LDY', 'DRYER')),
    ('SEUK', '영국', 'Amazon', ('TV',)),
    ('SEUK', '영국', 'Argos', ('TV',)),
    ('SEUK', '영국', 'AO', ('REF', 'LDY', 'DRYER')),
)


def _make_catalog():
    catalog = []
    for region, country, retailer, products in _RETAILERS:
        # One example shared server lets users test the effect on both retailers.
        if region == 'SEA' and retailer in ('Bestbuy', 'Lowes'):
            server_id = 'mock-sea-shared'
            server_name = '가짜 SEA 공용 서버'
        else:
            server_id = 'mock-' + region.lower() + '-' + ''.join(c for c in retailer.lower() if c.isalnum())
            server_name = '가짜 ' + region + ' ' + retailer + ' 서버'
        for product in products:
            catalog.append({'region': region, 'country': country, 'retailer': retailer,
                            'product': product, 'server_id': server_id, 'server_name': server_name})
    return tuple(catalog)


CATALOG = _make_catalog()
_SERVER_IDS = frozenset(row['server_id'] for row in CATALOG)
_lock = Lock()
_states = {server_id: 'stopped' for server_id in _SERVER_IDS}
_schedules = {server_id: None for server_id in _SERVER_IDS}


class InfraError(Exception):
    pass


def status():
    with _lock:
        return {'simulation': True, 'catalog': list(CATALOG), 'states': dict(_states),
                'schedules': {key: (dict(value) if value else None) for key, value in _schedules.items()}}


def action(server_id, operation, username, simulate_failure=False):
    if not isinstance(server_id, str) or server_id not in _SERVER_IDS:
        raise InfraError('등록되지 않은 가짜 서버입니다.')
    if operation not in ('start', 'stop') or not isinstance(simulate_failure, bool):
        raise InfraError('요청 형식이 올바르지 않습니다.')
    with _lock:
        expected = 'stopped' if operation == 'start' else 'running'
        if _states[server_id] != expected:
            raise InfraError('현재 상태에서는 실행할 수 없습니다. 새로고침 후 확인해 주세요.')
        if simulate_failure:
            raise InfraError('테스트 실패: 가짜 서버가 요청을 거절했습니다.')
        _states[server_id] = 'running' if operation == 'start' else 'stopped'
        state = _states[server_id]
    logger.info('DX mock server action user=%s action=%s target=%s', username, operation, server_id)
    return {'server_id': server_id, 'state': state, 'simulation': True}


def set_schedule(server_id, start, stop, username):
    if not isinstance(server_id, str) or server_id not in _SERVER_IDS:
        raise InfraError('등록되지 않은 가짜 서버입니다.')
    if any(not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value)
           for value in (start, stop)):
        raise InfraError('시작 시간과 중지 시간을 올바르게 입력해 주세요.')
    if start == stop:
        raise InfraError('시작 시간과 중지 시간은 달라야 합니다.')
    schedule = {'start': start, 'stop': stop, 'next_day': stop < start}
    with _lock:
        _schedules[server_id] = schedule
    logger.info('DX mock schedule edit user=%s target=%s', username, server_id)
    return {'server_id': server_id, 'schedule': dict(schedule), 'simulation': True}


def reset():
    """Reset only process-local mock state; intended for isolated tests."""
    with _lock:
        for server_id in _states:
            _states[server_id] = 'stopped'
            _schedules[server_id] = None
