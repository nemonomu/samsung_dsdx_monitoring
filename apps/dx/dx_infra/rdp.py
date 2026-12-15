"""Create a short-lived, single-destination Apache Guacamole JSON grant."""
import base64
import hmac
import ipaddress
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .cloud import CloudError


GATEWAY_KEY = Path('/etc/dx-infra-web/guacamole-json.key')
GCP_WINDOWS_USER = Path('/etc/dx-infra-web/gcp-rdp-user')


def _encrypt(grant):
    # Apache guacamole-auth-json specifies HMAC over UTF-8, then AES-128-CBC.
    key = bytes.fromhex(GATEWAY_KEY.read_bytes().decode('ascii').strip())
    if len(key) != 16:
        raise ValueError
    data = json.dumps(grant, separators=(',', ':')).encode('utf-8')
    signed = hmac.digest(key, data, 'sha256') + data
    padder = padding.PKCS7(128).padder()
    cipher = Cipher(algorithms.AES(key), modes.CBC(bytes(16))).encryptor()
    encrypted = cipher.update(padder.update(signed) + padder.finalize()) + cipher.finalize()
    return quote(base64.b64encode(encrypted), safe='')


def launch_url(address, provider, password=None):
    try:
        host = ipaddress.IPv4Address(address)
        if (not isinstance(address, str) or host.is_loopback or host.is_link_local
                or host.is_multicast or host.is_unspecified or host.is_reserved):
            raise ValueError
    except (TypeError, ValueError):
        raise CloudError('원격 데스크톱에서 사용할 서버 주소가 없습니다.') from None
    if provider not in ('aws', 'gcp'):
        raise CloudError('등록된 서버를 확인해 주세요.')
    try:
        user = 'Administrator'
        if provider == 'gcp':
            user = GCP_WINDOWS_USER.read_bytes().decode('ascii').strip()
            if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,19}', user):
                raise ValueError
        params = {
            'hostname': str(host), 'username': user, 'security': 'nla',
            'cert-tofu': 'true', 'resize-method': 'display-update',
            'disable-audio': 'true', 'enable-drive': 'false', 'enable-printing': 'false',
        }
        if password is not None:
            params['password'] = password
        ticket = _encrypt({
            'username': '',  # Isolate each tab. The website authenticates the DX member.
            'expires': int(time.time() * 1000) + 60000,
            'connections': {'DX ' + provider.upper(): {'protocol': 'rdp', 'parameters': params}},
        })
    except (OSError, ValueError):
        raise CloudError('원격 접속을 준비할 수 없습니다. DX 담당자에게 문의해 주세요.') from None
    # Keep the grant out of HTTP request URLs, proxy access logs and referrers.
    return '/guacamole/#/?data=' + ticket
