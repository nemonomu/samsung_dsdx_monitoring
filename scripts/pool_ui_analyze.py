"""Summarize local pool UI measurements without connecting to any database."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import statistics

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('comparison', type=Path)
args = parser.parse_args()
data = json.loads(args.comparison.read_text(encoding='utf8'))
if data.get('status') != 'complete' or len(data.get('runs', [])) != 6:
    raise SystemExit('Six completed runs are required')
if Counter(run['pool_size'] for run in data['runs']) != {0:3, 4:3}:
    raise SystemExit('Three runs per pool setting are required')
if len({run['run'] for run in data['runs']}) != 6:
    raise SystemExit('Run names must be unique')
expected_routes = {'l2_dashboard', 'l2_null_fixture', 'l3_dashboard'}
if any(len(run['records']) != 3 or {row['name'] for row in run['records']} != expected_routes
       for run in data['runs']):
    raise SystemExit('Every run must contain the three distinct UI routes')

def canonical_fetches(record):
    # Duplicate identical requests are compared separately as request counts.
    return sorted({json.dumps({key:fetch.get(key) for key in
        ('path','section','retailer','status','error','payload')}, sort_keys=True, ensure_ascii=False)
        for fetch in record['fetches']})

def final_display_ms(record):
    marks = record['marks']
    times = []
    for name, text in record['display'].items():
        if text is None:
            return None
        matches = [mark['ms'] for mark in marks if mark['name'] == name and mark['text'] == text]
        if not matches:
            return None
        times.append(matches[0])
    return max(times, default=None)

per_route = defaultdict(list)
per_mode = defaultdict(list)
for run in data['runs']:
    total_count = 0
    total_ms = 0.0
    for record in run['records']:
        physical = record['physicalConnections']
        failures = sum(not event['success'] for event in physical)
        count = len(physical)
        millis = round(sum(event['ms'] for event in physical), 3)
        total_count += count
        total_ms += millis
        per_route[record['name']].append({
            'run':run['run'], 'pool_size':run['pool_size'], 'settled':record['settled'],
            'date':record['date'], 'display':record['display'],
            'fetches':canonical_fetches(record), 'fetch_count':len(record['fetches']),
            'physical_count':count, 'physical_failed':failures, 'physical_ms':millis,
            'final_display_ms':final_display_ms(record),
            'field_missing_display_ms':next((mark['ms'] for mark in record['marks']
                if mark['name'] == 'missing' and mark['text'] == record['display'].get('missing')), None),
        })
    per_mode[run['pool_size']].append({'run':run['run'], 'physical_count':total_count,
                                      'physical_ms':round(total_ms, 3)})
output = {'source_sha256':data['source_sha256'], 'fixture_sha256':data['fixture_sha256'],
          'conditions':data['conditions'], 'routes':{}, 'modes':dict(per_mode)}
for name, rows in per_route.items():
    displays = {json.dumps(row['display'], sort_keys=True, ensure_ascii=False) for row in rows}
    fetches = {json.dumps(row['fetches'], ensure_ascii=False) for row in rows}
    output['routes'][name] = {
        'display_equal':len(displays) == 1, 'observed_fetch_results_equal':len(fetches) == 1,
        'all_settled':all(row['settled'] for row in rows),
        'dates_equal':all(row['date'] == '2026-12-02' for row in rows),
        'runs':[{key:value for key,value in row.items() if key not in ('fetches','display')} for row in rows],
        'display':rows[0]['display'],
    }
for mode, rows in output['modes'].items():
    output['modes'][mode] = {'runs':rows,
        'median_physical_count':statistics.median(row['physical_count'] for row in rows),
        'median_physical_ms':statistics.median(row['physical_ms'] for row in rows)}
print(json.dumps(output, ensure_ascii=False, indent=2))
