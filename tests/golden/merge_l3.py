"""Merge disjoint L3 capture parts without modifying any input or existing output."""
import json
import sys
from pathlib import Path

from check_l3 import REQUIRED_DATES


def main():
    if len(sys.argv) < 4:
        print('Usage: python tests/golden/merge_l3.py OUTPUT.json PART1.json PART2.json [...]', file=sys.stderr)
        return 2
    try:
        results = {}
        commits = set()
        for filename in sys.argv[2:]:
            capture = json.loads(Path(filename).read_text(encoding='utf-8'))
            commits.add(capture.get('provenance', {}).get('deployed_commit', 'unknown'))
            for day, value in capture['results'].items():
                if day in results:
                    if results[day].get('ready') is not False or value.get('ready') is not True:
                        raise ValueError(f'duplicate date is not an incomplete-to-ready replacement: {day}')
                results[day] = value
        if set(results) != REQUIRED_DATES or any(item.get('ready') is not True for item in results.values()):
            raise ValueError('date coverage incomplete or a date is not ready')
        output = {'provenance': {'kind': 'merged_live_dom_observations',
                                 'parts': [Path(name).name for name in sys.argv[2:]],
                                 'deployed_commit': next(iter(commits)) if len(commits) == 1 else 'mixed_or_unknown',
                                 'commit_evidence': 'copied from input captures; not independently verified',
                                 'cache_state': 'unknown',
                                 'inputs': 'live mutable production data'}, 'results': results}
        with Path(sys.argv[1]).open('x', encoding='utf-8') as target:
            json.dump(output, target, ensure_ascii=False, indent=2)
            target.write('\n')
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Cannot merge: {error}', file=sys.stderr)
        return 2
    print('Merged')
    return 0


if __name__ == '__main__':
    sys.exit(main())
