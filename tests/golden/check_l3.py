"""Compare two L3 DOM captures. Incomplete captures fail closed."""
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.golden.compare import differences

TRANSITIONS = ('2026-09-12', '2026-09-20', '2026-10-04', '2026-10-09', '2026-10-12',
               '2026-10-11', '2026-10-15', '2026-10-17', '2026-10-18', '2026-10-25', '2026-10-26',
               '2026-10-29', '2026-10-30', '2026-11-01', '2026-11-22', '2026-11-27')
REQUIRED_DATES = {str(date.fromisoformat(day) + timedelta(days=offset))
                  for day in TRANSITIONS for offset in (-1, 0, 1)}


def check(expected, actual):
    results = []
    for name, value in (('baseline', expected), ('candidate', actual)):
        if not isinstance(value, dict) or not isinstance(value.get('results'), dict) or not value['results']:
            results.append(f'{name}: results missing')
            continue
        if set(value['results']) != REQUIRED_DATES:
            results.append(f'{name}: date coverage incomplete or unexpected')
        for day, entry in value['results'].items():
            if not isinstance(entry, dict) or entry.get('ready') is not True or not isinstance(entry.get('dom'), dict):
                results.append(f'{name}: {day} incomplete')
                continue
            dom = entry['dom']
            if (dom.get('selected_date') != day or not isinstance(dom.get('summary'), list)
                    or len(dom['summary']) != 4 or any(not isinstance(v, str) or not v for v in dom['summary'])
                    or not isinstance(dom.get('field_missing'), str) or not dom['field_missing']
                    or not isinstance(dom.get('categories'), str) or not dom['categories']):
                results.append(f'{name}: {day} DOM incomplete')
    if results:
        return results
    def displayed(snapshot):
        return {day: {'dom': entry['dom'], 'quality': entry.get('quality')}
                for day, entry in snapshot['results'].items()}
    return differences(displayed(expected), displayed(actual))


def quality_warnings(snapshot):
    warnings = []
    for day, entry in snapshot.get('results', {}).items():
        quality = entry.get('quality') if isinstance(entry, dict) else None
        badges = quality.get('field_missing_badges') if isinstance(quality, dict) else None
        quality_recorded = (isinstance(badges, list) and len(badges) == 3
                            and {item.get('name') for item in badges if isinstance(item, dict)}
                            == {'Amazon', 'Bestbuy', 'Walmart'}
                            and isinstance(quality.get('field_missing_partial'), bool)
                            and isinstance(quality.get('section_error_displayed'), bool))
        if not quality_recorded:
            warnings.append(f'{day}: field-missing completeness unverified')
        categories = entry.get('dom', {}).get('categories', '') if isinstance(entry, dict) else ''
        suspect = re.search(r'크로스 필드 검증\s*▶\s*0\s*검사\s*0\s*이상치\s*CRITICAL', categories or '')
        if quality_recorded and (quality.get('field_missing_partial')
                                 or any(not item.get('value') or item.get('value') == '-' for item in badges)
                                 or quality.get('section_error_displayed')
                                 or quality.get('suspicious_crossfield_zero_critical') or suspect):
            warnings.append(f'{day}: partial or error displayed')
        elif suspect:
            warnings.append(f'{day}: suspicious cross-field zero/critical display')
    return warnings


def main():
    if len(sys.argv) != 3:
        print('Usage: python tests/golden/check_l3.py BASELINE.json CANDIDATE.json', file=sys.stderr)
        return 2
    try:
        snapshots = [json.loads(Path(name).read_text(encoding='utf-8')) for name in sys.argv[1:]]
        result = check(*snapshots)
    except (OSError, ValueError) as error:
        print(f'Cannot compare: {error}', file=sys.stderr)
        return 2
    print('\n'.join(result) if result else 'Equal DOM values')
    uncertain = False
    for label, snapshot in zip(('baseline', 'candidate'), snapshots):
        for warning in quality_warnings(snapshot):
            uncertain = True
            print(f'Warning: {label}: {warning}')
    return 1 if result else 3 if uncertain else 0


if __name__ == '__main__':
    sys.exit(main())
