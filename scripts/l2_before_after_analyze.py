"""Compare locally captured L2 NULL UI runs without database or network access."""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('input', type=Path)
args = parser.parse_args()
source = json.loads(args.input.read_text(encoding='utf8'))
runs = source.get('runs', [])
if source.get('status') != 'complete' or len(runs) not in (6, 12):
    raise SystemExit('Three or six complete pairs are required')
pairs = len(runs) // 2
if Counter(run.get('variant') for run in runs) != {'before':pairs, 'after':pairs}:
    raise SystemExit('Expected the same number of before and after measurements')
if any(run.get('pool_size') != 0 or [r.get('stage') for r in run.get('records', [])]
       != ['summary','field_summary','detail','item_list','last_page'] for run in runs):
    raise SystemExit('Unexpected pool setting or measurement stages')

stage_keys = [
    ('text','cards'),
    ('text',),
    ('headers','rows','logicalRows','invalidSpans','itemLabel'),
    ('label','items','error'),
    ('headers','rows','logicalRows','invalidSpans','info','error'),
]
equal = {}
for index, keys in enumerate(stage_keys):
    values = {json.dumps({key:run['records'][index].get(key) for key in keys},
                         sort_keys=True, ensure_ascii=False) for run in runs}
    equal[runs[0]['records'][index]['stage']] = len(values) == 1

def percentile(series):
    return {'samples':series, 'median':statistics.median(series), 'min':min(series), 'max':max(series)}

metrics = {}
valid = True
has_navigation = all(isinstance(run['records'][0].get('navigation'), dict) for run in runs)
for variant in ('before', 'after'):
    subset = [run['records'] for run in runs if run['variant'] == variant]
    series = {key:[] for key in ('summary_ms','summary_request_start_ms','summary_request_ms','summary_request_count',
                                 'field_summary_ms','item_label_ms','first_100_rows_ms',
                                 'last_row_mutation_ms','expand_item_list_ms','request_ms',
                                 'encoded_bytes','decoded_bytes')}
    if has_navigation:
        series.update({key:[] for key in ('html_response_start_ms','html_ttfb_ms',
                                          'html_response_end_ms','dom_content_loaded_ms')})
    for summary, field, detail, items, last in subset:
        try:
            first_event = next(event['ms'] for event in detail['settledEvents'] if event['count'] == 100)
            response, = detail['resources']
            focused = [item for item in summary['resources'] if item['table'] == 'tv_retail']
            focused_request, = focused
            expected_items = [f'SYNTH-{i:03}' for i in range(1,151)]
            status_index = detail['headers'].index('검수 상태')
            item_index = detail['headers'].index('item')
            first_status = Counter(row[status_index] for row in detail['logicalRows'])
            last_status = Counter(row[status_index] for row in last['logicalRows'])
            first_items = [row[item_index] for row in detail['logicalRows']]
            last_items = [row[item_index] for row in last['logicalRows']]
            current_ok = (
                summary['date'] == '2026-12-02' and summary['ms'] is not None and field['ms'] is not None
                and len(focused) == 1
                and all(text in summary['text'] for text in ('301건', '확인 필요 140건', '수동확인 10건'))
                and all(text in field['text'] for text in ('screen_size', '확인 필요 140건', '수동확인 10건'))
                and detail['settled'] and not detail['invalidSpans'] and not last['invalidSpans']
                and len(detail['rows']) == 100 and len(last['rows']) == 100
                and first_status == {'비교 이력':50, '확인 필요':50}
                and last_status == {'비교 이력':50, '확인 필요':40, '수동확인':10}
                and first_items[0] == 'SYNTH-011' and first_items[-1] == 'SYNTH-060'
                and last_items[0] == 'SYNTH-111' and last_items[-1] == 'SYNTH-010'
                and last['info'] == '201-300 / 300'
                and items['items'] == expected_items and items['ms'] is not None
                and not items.get('error') and not last.get('error')
                and all(fetch.get('end') is not None for fetch in detail['fetches'])
                and all(connection['success'] for stage in (summary,field,detail)
                        for connection in stage['physicalConnections'])
            )
            valid = valid and current_ok
            for key, value in {
                'summary_ms':summary['ms'], 'summary_request_start_ms':focused_request['startMs'],
                'summary_request_ms':focused_request['durationMs'], 'summary_request_count':len(focused),
                'field_summary_ms':field['ms'],
                'item_label_ms':detail['itemLabelMs'], 'first_100_rows_ms':first_event,
                'last_row_mutation_ms':detail['lastRowMutationMs'], 'expand_item_list_ms':items['ms'],
                'request_ms':response['durationMs'], 'encoded_bytes':response['encodedBodyBytes'],
                'decoded_bytes':response['decodedBodyBytes'],
            }.items():
                if value is None: raise ValueError('A display timing is missing')
                series[key].append(value)
            if has_navigation:
                nav = summary['navigation']
                values = {'html_response_start_ms':nav['responseStart'],
                          'html_ttfb_ms':nav['responseStart']-nav['requestStart'],
                          'html_response_end_ms':nav['responseEnd'],
                          'dom_content_loaded_ms':nav['domContentLoaded']}
                for key, value in values.items():
                    if value <= 0: raise ValueError('Navigation timing is not available')
                    series[key].append(value)
        except (KeyError, IndexError, StopIteration, TypeError, ValueError) as error:
            raise SystemExit(f'{variant} measurement incomplete: {error}') from error
    metrics[variant] = {key:percentile(values) for key, values in series.items()}

out = {'status':'complete' if valid and all(equal.values()) else 'different_or_invalid',
       'source_sha256':source['source_sha256'], 'fixture_sha256':source['fixture_sha256'],
       'baseline_manifest_sha256':source['baseline_manifest_sha256'],
       'display_equal':equal, 'expected_fixture_states_match':valid, 'metrics':metrics,
       'limitations':['Local synthetic data only; OS cache uncontrolled.',
                      'Background unscoped NULL sidebar request fails because the fixture lacks other country tables.',
                      'Comparison excludes request timing and encoded bytes from displayed-value equality.']}
pair_results = {}
for run in runs:
    pair = run['run'].replace(run['variant'], '', 1)
    pair_results.setdefault(pair, {})[run['variant']] = run['records']
if len(pair_results) != pairs or any(set(pair) != {'before', 'after'} for pair in pair_results.values()):
    raise SystemExit('Run names do not form distinct before/after pairs')
for metric, position, key in (('summary_ms',0,'ms'), ('field_summary_ms',1,'ms'),
                               ('item_label_ms',2,'itemLabelMs'),
                               ('last_row_mutation_ms',2,'lastRowMutationMs')):
    before_after = [(pair['before'][position][key], pair['after'][position][key])
                    for pair in pair_results.values()]
    out.setdefault('pair_counts', {})[metric] = {
        'after_faster':sum(after < before for before, after in before_after),
        'equal':sum(after == before for before, after in before_after),
        'after_slower':sum(after > before for before, after in before_after),
    }
print(json.dumps(out, ensure_ascii=False, indent=2))
if out['status'] != 'complete':
    raise SystemExit(1)
