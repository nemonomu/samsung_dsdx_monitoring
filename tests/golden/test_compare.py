import unittest
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from tests.golden.compare import differences
from tests.golden.check_l3 import check, quality_warnings, REQUIRED_DATES


class CompareTests(unittest.TestCase):
    def test_dashboard_check_rejects_incomplete_or_missing_dates(self):
        a = {'results': {day: {'ready': True, 'dom': {'selected_date': day, 'summary': ['1'] * 4,
                                                      'field_missing': 'x', 'categories': 'y'}} for day in REQUIRED_DATES}}
        self.assertEqual([], check(a, a))
        self.assertTrue(check(a, {'results': {}}))
        b = {'results': dict(a['results'])}
        b['results']['2026-09-11'] = {'ready': False, 'dom': {}}
        self.assertTrue(check(a, b))
        self.assertTrue(check(a, {'results': {'2026-09-12': {'ready': True, 'dom': {}}}}))
        self.assertTrue(quality_warnings(a))
        date = '2026-09-11'
        earlier = {'results': dict(a['results'])}
        later = {'results': dict(a['results'])}
        for snapshot, value in ((earlier, '1'), (later, '2')):
            snapshot['results'][date] = dict(a['results'][date], quality={
                'field_missing_badges': [{'name': 'Bestbuy', 'value': value}]})
        self.assertIn('field_missing_badges', '\n'.join(check(earlier, later)))
        quality = {'field_missing_partial': True, 'section_error_displayed': False,
                   'field_missing_badges': [{'name': n, 'value': '-'} for n in ('Amazon', 'Bestbuy', 'Walmart')]}
        self.assertEqual(['x: partial or error displayed'], quality_warnings(
            {'results': {'x': {'quality': quality}}}))
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / 'snapshot.json'
            snapshot.write_text(json.dumps(a), encoding='utf-8')
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('check_l3.py')),
                                     str(snapshot), str(snapshot)], capture_output=True)
            self.assertEqual(3, result.returncode)

    def test_order_missing_types_and_results_are_significant(self):
        baseline = {'sample_errors': [1, 2], 'details': [{'item': 'a'}],
                    'auto_null_reviews': [], 'status': 'PENDING', 'count': 0}
        self.assertEqual([], differences(baseline, dict(baseline)))
        changed = {'sample_errors': [2, 1], 'details': [{'item': 'A'}],
                   'auto_null_reviews': [], 'status': '미수집', 'count': False}
        paths = '\n'.join(differences(baseline, changed))
        for key in ('sample_errors', 'details', 'status', 'count'):
            self.assertIn(key, paths)
        self.assertIn('missing', differences({'validation_label': None}, {})[0])

    def test_cli_exit_codes_and_invalid_json(self):
        script = Path(__file__).with_name('compare.py')
        with tempfile.TemporaryDirectory() as directory:
            baseline = Path(directory) / 'baseline.json'
            candidate = Path(directory) / 'candidate.json'
            baseline.write_text('{"value": 1}', encoding='utf-8')
            for text, expected in [('{"value":1}', 0), ('{"value":2}', 1),
                                   ('{"value":1,"value":2}', 2), ('{"value":NaN}', 2)]:
                candidate.write_text(text, encoding='utf-8')
                with self.subTest(text=text):
                    result = subprocess.run([sys.executable, str(script), str(baseline), str(candidate)],
                                            capture_output=True, text=True)
                    self.assertEqual(expected, result.returncode)

    def test_merge_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            dates = sorted(REQUIRED_DATES)
            parts = [directory / 'one.json', directory / 'two.json']
            for part, days in zip(parts, (dates[::2], dates[1::2])):
                part.write_text(json.dumps({'results': {d: {'ready': True, 'dom': {}} for d in days}}), encoding='utf-8')
            output = directory / 'merged.json'
            command = [sys.executable, str(Path(__file__).with_name('merge_l3.py')), str(output), *map(str, parts)]
            self.assertEqual(0, subprocess.run(command, capture_output=True).returncode)
            first = output.read_bytes()
            self.assertEqual(2, subprocess.run(command, capture_output=True).returncode)
            self.assertEqual(first, output.read_bytes())
            bad_day = dates[0]
            part_data = json.loads(parts[0].read_text(encoding='utf-8'))
            part_data['results'][bad_day] = {'ready': False}
            parts[0].write_text(json.dumps(part_data), encoding='utf-8')
            repair = directory / 'repair.json'
            repair.write_text(json.dumps({'results': {bad_day: {'ready': True, 'dom': {}}}}), encoding='utf-8')
            corrected = directory / 'corrected.json'
            self.assertEqual(0, subprocess.run([sys.executable, str(Path(__file__).with_name('merge_l3.py')),
                                              str(corrected), *map(str, parts), str(repair)], capture_output=True).returncode)

    def test_reobservation_preserves_original_and_reports_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            first, later, output = (directory / name for name in ('first.json', 'later.json', 'output.json'))
            dates = sorted(REQUIRED_DATES)
            first.write_text(json.dumps({'results': {d: {'ready': True, 'dom': {'v': 1}} for d in dates}}), encoding='utf-8')
            later.write_text(json.dumps({'results': {dates[0]: {'ready': True, 'dom': {'v': 2}}}}), encoding='utf-8')
            original = first.read_bytes()
            command = [sys.executable, str(Path(__file__).with_name('reobserve_l3.py')),
                       str(output), str(first), str(later)]
            self.assertEqual(0, subprocess.run(command, capture_output=True).returncode)
            self.assertEqual(original, first.read_bytes())
            combined = json.loads(output.read_text(encoding='utf-8'))
            self.assertTrue(combined['reobserved'][dates[0]]['dom_differences'])
            self.assertEqual(2, combined['results'][dates[0]]['dom']['v'])


if __name__ == '__main__':
    unittest.main()
