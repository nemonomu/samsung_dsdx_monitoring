import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch

from apps.dx.dx_infra import passwords


class SharedPasswordTests(unittest.TestCase):
    def test_encrypted_storage_replacement_and_instance_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            key = root / 'key'
            key.write_text('45' * 16, encoding='ascii')
            with patch.object(passwords, 'DIRECTORY', root / 'private'), patch.object(passwords, 'GATEWAY_KEY', key):
                self.assertIsNone(passwords.get('instance-a'))
                passwords.save('instance-a', 'first-fake-password')
                self.assertEqual(passwords.get('instance-a'), 'first-fake-password')
                self.assertIsNone(passwords.get('instance-b'))
                passwords.save('instance-a', 'second-fake-password')
                self.assertEqual(passwords.get('instance-a'), 'second-fake-password')
                content = (root / 'private' / 'passwords.sqlite3').read_bytes()
                self.assertNotIn(b'first-fake-password', content)
                self.assertNotIn(b'second-fake-password', content)

    @unittest.skipUnless(os.name == 'posix', 'POSIX directory permissions')
    def test_rejects_directory_readable_by_other_users(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            private = root / 'private'
            private.mkdir(mode=0o755)
            private.chmod(0o755)
            key = root / 'key'
            key.write_text('45' * 16, encoding='ascii')
            with patch.object(passwords, 'DIRECTORY', private), patch.object(passwords, 'GATEWAY_KEY', key):
                with self.assertRaises(PermissionError):
                    passwords.save('instance-a', 'dummy')
