"""Encrypted, instance-bound shared RDP passwords for the website host."""
import base64
import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet

from .rdp import GATEWAY_KEY


DIRECTORY = Path.home() / '.dx-infra-credentials'


def _cipher():
    secret = bytes.fromhex(GATEWAY_KEY.read_text(encoding='ascii').strip())
    if len(secret) != 16:
        raise ValueError('Invalid gateway key')
    key = hashlib.sha256(b'dx-rdp-password-v1\0' + secret).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _database():
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == 'posix':
        info = DIRECTORY.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError('Unsafe credential directory permissions')
    connection = sqlite3.connect(DIRECTORY / 'passwords.sqlite3', timeout=10)
    try:
        connection.execute('CREATE TABLE IF NOT EXISTS passwords (binding TEXT PRIMARY KEY, value BLOB NOT NULL)')
    except Exception:
        connection.close()
        raise
    return connection


def save(binding, password):
    value = _cipher().encrypt(password.encode('utf-8'))
    with closing(_database()) as db:
        with db:
            db.execute('INSERT OR REPLACE INTO passwords (binding, value) VALUES (?, ?)', (binding, value))


def get(binding):
    if not (DIRECTORY / 'passwords.sqlite3').exists():
        return None
    with closing(_database()) as db:
        row = db.execute('SELECT value FROM passwords WHERE binding = ?', (binding,)).fetchone()
    return _cipher().decrypt(row[0]).decode('utf-8') if row else None
