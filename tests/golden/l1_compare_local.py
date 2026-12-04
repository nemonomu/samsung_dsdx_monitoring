"""Fail-closed comparison for 37 isolated L1 daily GET snapshots."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.golden.check_l3 import REQUIRED_DATES
from tests.golden.compare import differences

CHECK_FIELDS = ('check_type', 'name', 'status', 'phase', 'actual', 'expected', 'inspection_date', 'source_date', 'offset_days')
CATEGORY_FIELDS = ('name', 'category', 'product_line', 'status', 'actual', 'count', 'total', 'main_count', 'bsr_count', 'inspection_date', 'source_date', 'offset_days')
REQUIRED_CHECKS = {'retail','seda_retail','siel_retail','seg_retail','sem_retail','tse_retail','seib_retail','seuk_retail','youtube'}
ROW_FIELDS = ('retailer', 'status', 'validation_label', 'actual', 'actual_count', 'count', 'total', 'raw_count', 'main_count', 'bsr_count', 'batch_id', 'batch_count', 'collection_phase', 'verification_state', 'preview_mode', 'observation_start', 'observation_state', 'observation_days')


def selected(row, fields):
    return {key: row[key] for key in fields if key in row}


def project_row(row):
    result = selected(row, ROW_FIELDS)
    if 'items' in row:
        result['items'] = [selected(item, ('name', 'count', 'status')) for item in row['items']]
    return result


def project_category(category):
    result = selected(category, CATEGORY_FIELDS)
    if 'retailers' in category:
        result['retailers'] = [project_row(row) for row in category['retailers']]
    if 'time_slots' in category:
        result['time_slots'] = [dict(selected(slot, ('name', 'status')),
                                     retailers=[project_row(row) for row in slot.get('retailers', [])])
                                for slot in category['time_slots']]
    return result


def project(snapshot):
    errors = []
    data = {}
    if not isinstance(snapshot, dict) or snapshot.get('provenance', {}).get('kind') != 'isolated_local_application_get':
        errors.append('not an isolated local application GET snapshot')
    results = snapshot.get('results', {}) if isinstance(snapshot, dict) else {}
    if set(results) != REQUIRED_DATES:
        errors.append('date coverage incomplete or unexpected')
    for day, item in results.items():
        attempts = item.get('attempts', []) if isinstance(item, dict) else []
        last = attempts[-1] if attempts else {}
        if not last.get('ready') or last.get('http') != 200 or not isinstance(last.get('response'), dict):
            errors.append(day + ': incomplete')
            continue
        response = last['response']
        if response.get('target_date') != day or not isinstance(response.get('checks'), list):
            errors.append(day + ': invalid response')
            continue
        names = [check.get('check_type') for check in response['checks'] if isinstance(check, dict)]
        if len(names) != len(set(names)) or set(names) != REQUIRED_CHECKS:
            errors.append(day + ': daily check coverage incomplete or unexpected')
        checks = []
        for check in response['checks']:
            if not isinstance(check, dict) or not isinstance(check.get('status'), str) or not isinstance(check.get('categories'), list):
                errors.append(day + ': invalid daily check')
                continue
            if check.get('status') == 'ERROR' or check.get('error'):
                errors.append(day + ': check error: ' + str(check.get('check_type', 'unknown')))
            for category in check.get('categories', []):
                rows = list(category.get('retailers') or [])
                for slot in category.get('time_slots', []):
                    rows.extend(slot.get('retailers', []))
                if any(not isinstance(row, dict) or 'retailer' not in row or 'status' not in row for row in rows):
                    errors.append(day + ': incomplete retailer fields: ' + str(check.get('check_type', 'unknown')))
                if category.get('status') == 'ERROR' or category.get('error') or any(row.get('status') == 'ERROR' or row.get('refresh_error') for row in rows):
                    errors.append(day + ': category or retailer error: ' + str(check.get('check_type', 'unknown')))
            projected = selected(check, CHECK_FIELDS)
            projected['categories'] = [project_category(cat) for cat in check.get('categories', [])]
            checks.append(projected)
        data[day] = {'checks': checks, 'summary': response.get('summary')}
    return data, errors


def main():
    if len(sys.argv) != 3:
        print('Usage: python tests/golden/l1_compare_local.py BASELINE.json CANDIDATE.json', file=sys.stderr)
        return 2
    try:
        left, right = [json.loads(Path(name).read_text(encoding='utf-8')) for name in sys.argv[1:]]
        ldata, lerrors = project(left)
        rdata, rerrors = project(right)
        errors = ['baseline: ' + x for x in lerrors] + ['candidate: ' + x for x in rerrors]
        if errors:
            print('\n'.join(errors)); return 1
        changed = differences(ldata, rdata)
        print('\n'.join(changed) if changed else 'Equal selected daily values')
        return 1 if changed else 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print('Cannot compare:', type(exc).__name__, file=sys.stderr)
        return 2

if __name__ == '__main__':
    sys.exit(main())
