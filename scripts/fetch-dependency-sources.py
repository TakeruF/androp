#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Keep our own copies of the exact third-party sources behind a release.

dependency-sources.json pins each URL, size and SHA-256. Verified files are
reused, so an upstream removal does not affect a later release.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import hashlib
import json
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def fetch(item, cache):
    path = cache/item['file']
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
        request = urllib.request.Request(item['url'], headers={'User-Agent': 'source-archive'})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise SystemExit(f"Checksum mismatch: {item['file']}")
        temporary = path.with_suffix(path.suffix + '.part')
        temporary.write_bytes(data)
        temporary.replace(path)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=ROOT/'build/dependency-sources')
    parser.add_argument('--output', type=Path, help='also write one archive with all sources')
    args = parser.parse_args()
    lock = json.loads((ROOT/'scripts/dependency-sources.json').read_text())
    args.cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(lambda item: fetch(item, args.cache), lock['sources']))
    print(f'Verified {len(paths)} source files, {sum(p.stat().st_size for p in paths)/1e6:.1f} MB')
    if args.output:
        lines = ['Third-party source code for anDrop', '', lock['note'], '']
        for item in lock['sources']:
            lines += [f"{item['name']} {item['version']} ({item['used_by']})", f"  {item['file']}",
                      f"  {item['url']}", f"  SHA-256 {item['sha256']}"]
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # The inputs are already compressed.
        with zipfile.ZipFile(args.output, 'w', zipfile.ZIP_STORED) as archive:
            rows = [('README.txt', ('\n'.join(lines) + '\n').encode())] + [(p.name, p.read_bytes()) for p in paths]
            for name, data in rows:
                entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, data)
        digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
        print(args.output, digest)
        if digest != json.loads((ROOT/'release.json').read_text())['third_party_source']['sha256']:
            print('This archive is new. Publish it under a new name and update third_party_source in release.json.')


if __name__ == '__main__':
    main()
