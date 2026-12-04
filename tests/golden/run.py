"""Run frozen phase-zero checks locally. No live database or browser is required."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    import config
    if importlib.util.find_spec('config.config') is None:
        config.__path__.append(str(ROOT.parent / 'layer1-local-lab' / 'config'))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    names = ['test_compare', 'test_date_policy', 'test_pure_services',
             'test_null_history_replay', 'test_l2_snapshot', 'l1_test_replay', 'l1_test_local_compare']
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        ['tests.golden.' + name for name in names])
    if not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful():
        return 1
    for script in ('tests/golden/l1_render.js', 'tests/test_capture_detail_ui.mjs'):
        status = subprocess.run(['node', str(ROOT / script)]).returncode
        if status:
            return status
    return 0


if __name__ == '__main__':
    sys.exit(main())
