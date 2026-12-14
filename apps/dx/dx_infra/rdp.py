"""Sign a short-lived handoff to the Windows DX remote desktop launcher."""
import base64
import ipaddress
import re
import time
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .cloud import CloudError


SIGNING_KEY = Path('/etc/dx-infra-web/launch-signing.pem')
GCP_WINDOWS_USER = Path('/etc/dx-infra-web/gcp-rdp-user')
SETUP_DIR = Path(__file__).resolve().parents[3] / 'tools' / 'dx_rdp'


def team_setup():
    # Use the deployed sources so the download never lags behind the launcher.
    name = GCP_WINDOWS_USER.read_bytes().strip()
    if not re.fullmatch(rb'[A-Za-z0-9_][A-Za-z0-9_.-]{0,19}', name):
        raise ValueError('Invalid Windows login name')
    data = BytesIO()
    with ZipFile(data, 'w', compression=ZIP_DEFLATED) as package:
        for filename in ('DxRdp.cs', 'Install.cmd', 'Uninstall.cmd'):
            source = (SETUP_DIR / filename).read_text(encoding='utf-8')
            package.writestr(filename, source.replace('\n', '\r\n'))
        package.writestr('GcpWindowsUser.txt', name + b'\r\n')
    return data.getvalue()


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def launch_url(address, provider):
    try:
        host = ipaddress.IPv4Address(address)
        if (not isinstance(address, str) or host.is_loopback or host.is_link_local
                or host.is_multicast or host.is_unspecified or host.is_reserved):
            raise ValueError
    except (TypeError, ValueError):
        raise CloudError('원격 데스크톱에서 사용할 서버 주소가 없습니다.') from None
    if provider not in ('aws', 'gcp'):
        raise CloudError('등록된 서버를 확인해 주세요.')
    # No credentials in the URI. The launcher pins this site's public key.
    payload = f'v1/{provider}/{host}/{int(time.time())}'
    try:
        key = serialization.load_pem_private_key(SIGNING_KEY.read_bytes(), password=None)
        public = key.public_key().public_numbers()
        if public.e != 65537 or key.key_size != 2048:
            raise ValueError
        signature = key.sign(payload.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
        modulus = _encode(public.n.to_bytes(256, 'big'))
    except (OSError, ValueError, TypeError):
        raise CloudError('홈페이지에서 원격 접속 링크를 발급할 수 없습니다.') from None
    return f'dx-monitor-rdp://connect/{payload}/{modulus}/{_encode(signature)}'
