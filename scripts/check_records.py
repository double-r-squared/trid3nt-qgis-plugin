"""Emit and verify publisher descriptions for ArcGIS source records."""
import argparse
import gzip
import json
from pathlib import Path
from urllib.request import urlopen

import yaml


def structural_block(description):
    return {key: description[key] for key in ('id', 'name', 'geometryType', 'extent')}


def diff_structure(expected, description):
    actual = structural_block(description)
    return [f'{key}: expected {expected.get(key)!r}, got {actual.get(key)!r}'
            for key in actual if expected.get(key) != actual.get(key)]


def describe(url):
    with urlopen(url.rstrip('/') + ('&' if '?' in url else '?') + 'f=json', timeout=30) as response:
        data = response.read()
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    result = json.loads(data)
    if 'error' in result:
        raise ValueError(result['error'])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--emit')
    parser.add_argument('records', nargs='*', type=Path)
    args = parser.parse_args()
    if args.emit:
        print(yaml.safe_dump({'service_description': structural_block(describe(args.emit))}, sort_keys=False), end='')
    failures = 0
    for path in args.records:
        row = yaml.safe_load(path.read_text())
        stated = row['service_description']
        endpoint = next(iter(row['access']['endpoints'].values()))['url']
        try:
            differences = diff_structure(stated, describe(endpoint))
        except Exception as exc:
            differences = [str(exc)]
        print(f'{path}: ' + ('; '.join(differences) if differences else 'OK'))
        failures += bool(differences)
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
