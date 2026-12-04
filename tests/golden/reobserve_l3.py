"""Create a latest-observation view while retaining and linking earlier captures."""
import json
import sys
from pathlib import Path

from check_l3 import REQUIRED_DATES
from compare import differences


def main():
    if len(sys.argv) < 4:
        print('Usage: python tests/golden/reobserve_l3.py OUTPUT FIRST FOLLOWUP [...]', file=sys.stderr)
        return 2
    try:
        first = json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))
        results = dict(first['results'])
        if set(results) != REQUIRED_DATES:
            raise ValueError('first observation does not cover the fixed dates')
        changes = {}
        for filename in sys.argv[3:]:
            followup = json.loads(Path(filename).read_text(encoding='utf-8'))
            for day, entry in followup['results'].items():
                if day not in results or day in changes:
                    raise ValueError(f'unknown or duplicate follow-up date: {day}')
                changes[day] = {'file': Path(filename).name,
                                'dom_differences': differences(results[day].get('dom'), entry.get('dom')),
                                'previous_ready': results[day].get('ready'), 'latest_ready': entry.get('ready')}
                results[day] = entry
        output = {'provenance': {'kind': 'latest_live_dom_observations',
                                 'first_observation': Path(sys.argv[2]).name,
                                 'deployed_commit': first.get('provenance', {}).get('deployed_commit', 'unknown'),
                                 'commit_evidence': 'from first observation; follow-up commits require separate verification',
                                 'cache_state': 'unknown', 'inputs': 'live mutable production data'},
                  'reobserved': changes, 'results': results}
        with Path(sys.argv[1]).open('x', encoding='utf-8') as target:
            json.dump(output, target, ensure_ascii=False, indent=2)
            target.write('\n')
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Cannot combine: {error}', file=sys.stderr)
        return 2
    print('Created; original observations were not modified')
    return 0


if __name__ == '__main__':
    sys.exit(main())
