import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'docs/l2-null-ui-final-20261202.json'
SCRIPT = ROOT/'scripts/l2_before_after_analyze.py'


class L2BeforeAfterAnalysisTest(unittest.TestCase):
    def test_detects_changed_ui_row_and_missing_pair(self):
        data = json.loads(SOURCE.read_text(encoding='utf8'))
        env = {**os.environ, 'PYTHONIOENCODING':'utf-8'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'capture.json'
            path.write_text(json.dumps(data), encoding='utf8')
            ok = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, env=env)
            self.assertEqual(ok.returncode, 0, ok.stderr.decode('utf8', errors='replace'))
            data['runs'][0]['records'][2]['logicalRows'][0][0] = 'changed'
            path.write_text(json.dumps(data), encoding='utf8')
            changed = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, env=env)
            self.assertNotEqual(changed.returncode, 0)
            self.assertFalse(json.loads(changed.stdout.decode('utf8'))['display_equal']['detail'])
            data['runs'].pop()
            path.write_text(json.dumps(data), encoding='utf8')
            missing = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, env=env)
            self.assertNotEqual(missing.returncode, 0)


if __name__ == '__main__':
    unittest.main()
