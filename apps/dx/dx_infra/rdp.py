"""Create a short-lived, single-destination Apache Guacamole JSON grant."""
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from cryptography import x509
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .cloud import CloudError, RdpPending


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


def _target(address, provider):
    try:
        host = ipaddress.IPv4Address(address)
        if (not isinstance(address, str) or host.is_loopback or host.is_link_local
                or host.is_multicast or host.is_unspecified or host.is_reserved):
            raise ValueError
    except (TypeError, ValueError):
        raise CloudError('원격 데스크톱에서 사용할 서버 주소가 없습니다.') from None
    if provider not in ('aws', 'gcp'):
        raise CloudError('등록된 서버를 확인해 주세요.')
    user = 'Administrator'
    if provider == 'gcp':
        user = GCP_WINDOWS_USER.read_bytes().decode('ascii').strip()
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,19}', user):
            raise ValueError
    return host, user


def _peer_certificate(host):
    # X.224 connection request with TLS and NLA. No credentials or desktop session.
    with socket.create_connection((str(host), 3389), timeout=4) as sock:
        sock.sendall(bytes.fromhex('030000130ee000000000000100080003000000'))
        with sock.makefile('rb') as stream:
            reply = stream.read(19)
        if (len(reply) != 19 or reply[:6] != bytes.fromhex('030000130ed0')
                or reply[11] != 2 or reply[13:15] != b'\x08\x00'
                or int.from_bytes(reply[15:], 'little') != 2):
            raise CloudError('Windows 원격 접속이 준비되지 않았습니다. 잠시 후 다시 접속해 주세요.')
        # These Windows certificates are self-signed. Trust only the EC2 log match below.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with ctx.wrap_socket(sock) as tls:
            return tls.getpeercert(binary_form=True)


def aws_fingerprint(address, thumbprint):
    host, _ = _target(address, 'aws')
    try:
        der = _peer_certificate(host)
        if not hmac.compare_digest(hashlib.sha1(der).hexdigest(), thumbprint):
            raise CloudError('Windows 원격 인증서가 AWS 기록과 다릅니다. 인증서 갱신 내역을 확인해 주세요.')
        cert = x509.load_der_x509_certificate(der)
        if not cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc:
            raise CloudError('Windows 원격 인증서의 유효기간을 확인해 주세요.')
        return 'sha256:' + hashlib.sha256(der).digest().hex(':')
    except (ConnectionRefusedError, TimeoutError):
        raise RdpPending('Windows 원격 접속 응답을 기다리고 있습니다.') from None
    except (OSError, ValueError):
        raise CloudError('Windows 원격 인증서를 확인하지 못했습니다. 잠시 후 다시 접속해 주세요.') from None


def verify_password(address, provider, password, fingerprint=None):
    if not password or re.search(r'[\x00-\x1f\x7f]', password):
        return False
    try:
        host, user = _target(address, provider)
        if provider == 'aws' and not fingerprint:
            raise CloudError('AWS 원격 인증서를 먼저 확인해 주세요.')
        trust = f'/cert:fingerprint:{fingerprint}' if fingerprint else '/cert:tofu'
        args = (f'/v:{host}', f'/u:{user}', '/sec:nla', trust,
                '+auth-only', '-auto-reconnect', '/timeout:6500', f'/p:{password}')
        check = subprocess.run(
            ['/usr/bin/xfreerdp3', '/args-from:stdin'],
            input=('\n'.join(args) + '\n').encode('utf-8'), capture_output=True, timeout=9,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise CloudError('Windows 인증을 확인할 수 없습니다. 잠시 후 다시 시도해 주세요.') from None
    # FreeRDP 3.33 can exit with code 0 even when authentication fails.
    # The core message reports rdp_client_connect's Boolean result.
    return check.returncode == 0 and bool(re.search(
        rb'\[freerdp_connect_begin\]: Authentication only, exit status 1\r?$',
        check.stdout + check.stderr, re.MULTILINE,
    ))


def launch_url(address, provider, password=None, fingerprint=None):
    try:
        host, user = _target(address, provider)
        params = {
            'hostname': str(host), 'username': user, 'security': 'nla',
            'resize-method': 'display-update',
            'disable-audio': 'true', 'enable-drive': 'false', 'enable-printing': 'false',
        }
        if provider == 'aws':
            if not fingerprint:
                raise CloudError('AWS 원격 인증서를 먼저 확인해 주세요.')
            params['cert-fingerprints'] = fingerprint
        else:
            params['cert-tofu'] = 'true'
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
