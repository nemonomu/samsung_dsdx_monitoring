import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/pool_ui_analyze.py'


class PoolUIAnalysisTest(unittest.TestCase):
    def test_reports_differences_and_rejects_missing_mode(self):
        routes = ('l2_dashboard', 'l2_null_fixture', 'l3_dashboard')
        runs = []
        for index in range(6):
            records = [{'name': name, 'settled': True, 'date': '2026-12-02',
                        'display': {'body': 'same'}, 'marks': [{'name':'body','ms':10,'text':'same'}],
                        'fetches': [{'path':'/test','status':200}],
                        'physicalConnections': [{'ms':2.0,'success':True}]} for name in routes]
            runs.append({'run': str(index), 'pool_size': 0 if index % 2 == 0 else 4, 'records': records})
        data = {'status':'complete','source_sha256':'source','fixture_sha256':'fixture',
                'conditions':'synthetic','runs':runs}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.json'
            data['runs'][1]['records'][0]['display']['body'] = 'different'
            path.write_text(json.dumps(data), encoding='utf8')
            result = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(json.loads(result.stdout)['routes']['l2_dashboard']['display_equal'])
            data['runs'][1]['pool_size'] = 0
            path.write_text(json.dumps(data), encoding='utf8')
            result = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
