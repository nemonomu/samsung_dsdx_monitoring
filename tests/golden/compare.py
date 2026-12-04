"""Compare two previously captured JSON results without calling any service.

Usage: python tests/golden/compare.py BASELINE.json CANDIDATE.json
Array order and missing fields are significant. Neither input is modified.
"""

import json
import sys
from pathlib import Path


def differences(expected, actual, path='$'):
    if type(expected) is not type(actual):
        return [f'{path}: type differs']
    if isinstance(expected, dict):
        result = []
        for key in sorted(expected.keys() | actual.keys()):
            child = f'{path}[{json.dumps(key, ensure_ascii=False)}]'
            if key not in expected:
                result.append(f'{child}: unexpected')
            elif key not in actual:
                result.append(f'{child}: missing')
            else:
                result.extend(differences(expected[key], actual[key], child))
        return result
    if isinstance(expected, list):
        result = []
        if len(expected) != len(actual):
            result.append(f'{path}: length {len(expected)} != {len(actual)}')
        for index, (left, right) in enumerate(zip(expected, actual)):
            result.extend(differences(left, right, f'{path}[{index}]'))
        return result
    return [] if expected == actual else [f'{path}: value differs']


def main():
    if len(sys.argv) != 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        def load(path):
            def unique(pairs):
                obj = {}
                for key, value in pairs:
                    if key in obj:
                        raise ValueError(f'duplicate key: {key}')
                    obj[key] = value
                return obj
            return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique,
                              parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        result = differences(load(sys.argv[1]), load(sys.argv[2]))
    except (OSError, ValueError) as exc:
        print(f'Cannot compare: {exc}', file=sys.stderr)
        return 2
    print('\n'.join(result) if result else 'Equal')
    return 1 if result else 0


if __name__ == '__main__':
    sys.exit(main())
