"""Freeze isolated L1 daily GETs; no live UI claim, no concurrent dates."""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.golden.check_l3 import REQUIRED_DATES

BASE = 'http://127.0.0.1:5079/dx/layer1/api/stats/'
HERE = Path(__file__).resolve().parent
REQUIRED_CHECKS = {'retail','seda_retail','siel_retail','seg_retail','sem_retail','tse_retail','seib_retail','seuk_retail','youtube'}


def observe(day):
    query = urllib.parse.urlencode({'dashboard': '1', 'dashboard_scope': 'daily', 'date': day})
    started = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(BASE + '?' + query, timeout=180) as response:
            status = response.status
            data = json.load(response)
        checks = data.get('checks', []) if isinstance(data, dict) else []
        found = {row.get('check_type') for row in checks if isinstance(row, dict)}
        errors = []
        for check in checks:
            if not isinstance(check, dict):
                errors.append('invalid check'); continue
            if check.get('status') == 'ERROR' or check.get('error'):
                errors.append(str(check.get('check_type', 'unknown')))
            for category in check.get('categories', []):
                rows = list(category.get('retailers') or [])
                for slot in category.get('time_slots', []):
                    rows.extend(slot.get('retailers') or [])
                if category.get('status') == 'ERROR' or category.get('error') or any(row.get('status') == 'ERROR' or row.get('refresh_error') for row in rows):
                    errors.append(str(check.get('check_type', 'unknown')) + ':category')
        valid = status == 200 and isinstance(data, dict) and data.get('target_date') == day and REQUIRED_CHECKS <= found
        return {'ready': bool(valid and not errors and not data.get('error')),
                'http': status, 'observed_at': started, 'errors': errors,
                'missing_checks': sorted(REQUIRED_CHECKS - found), 'response': data}
    except Exception as exc:
        return {'ready': False, 'observed_at': started, 'exception': type(exc).__name__}


def save(path, data):
    tmp = path.with_suffix('.writing')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)


def code_revision():
    try:
        root = HERE.parents[1]
        commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True, check=True, timeout=5).stdout.strip()
        dirty = subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--', 'apps/common', 'apps/dx/dx_layer1', 'config/settings.py'], cwd=root, timeout=5).returncode
        return {'head': commit, 'relevant_tracked_files_modified': (dirty == 1 if dirty in (0, 1) else None)}
    except (OSError, subprocess.SubprocessError):
        return {'head': 'unknown', 'relevant_tracked_files_modified': None}


def main():
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H-%M-%S-%fZ')
    target = Path(sys.argv[1]) if len(sys.argv) == 2 else HERE / f'l1_daily_live_{stamp}.json'
    with target.open('x', encoding='utf-8') as f:
        json.dump({'results': {}}, f)
    snapshot = {'provenance': {'kind': 'isolated_local_application_get',
        'path': '/dx/layer1/api/stats/?dashboard=1&dashboard_scope=daily',
        'source': 'production PostgreSQL, verified read-only per connection',
        'code': code_revision(),
        'cache': 'isolated local app cache; database and OS caches uncontrolled',
        'local_storage': 'temporary SQLite and cache; production application history not used',
        'note': 'live mutable data; HTTP responses, not DOM or display timing; dates fetched sequentially'},
        'results': {}}
    save(target, snapshot)
    print('target', target, 'dates', len(REQUIRED_DATES), flush=True)
    for day in sorted(REQUIRED_DATES):
        snapshot['results'][day] = {'attempts': [observe(day)]}
        save(target, snapshot)
        print(day, 'ready', snapshot['results'][day]['attempts'][-1]['ready'], flush=True)
    for day, entry in snapshot['results'].items():
        if not entry['attempts'][-1]['ready']:
            entry['attempts'].append(observe(day))
            save(target, snapshot)
            print(day, 'retry_ready', entry['attempts'][-1]['ready'], flush=True)
    print('completed',sum(e['attempts'][-1]['ready'] for e in snapshot['results'].values()),'of',len(REQUIRED_DATES),flush=True)

if __name__ == '__main__':
    main()
