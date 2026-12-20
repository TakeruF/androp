# SPDX-License-Identifier: GPL-3.0-only
"""Recheck selected system APKs from two pinned local OTA files or their byte ranges.

Pass the trusted MobileOSLab payload-extract-partition.py as --reader.
No network access, device access or execution of OEM binaries.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import zlib

EVIDENCE = json.loads(Path(__file__).with_name('rom-share-evidence.json').read_text())
RANGES = {record['part']: record for brand in ('vivo', 'honor')
          for record in EVIDENCE[brand]['extraction']['rangesForAPKVerification']}


# (outer ZIP byte position, MiB, raw deflate block, offset correction, inclusive operations)
# The offsets are unique to the pinned Magic8 Pro rollback. Only whole operations
# verified against the manifest are ever supplied to the filesystem reader.
BKQ = (
    (2355000000, 10, 12166, -273417718, 0, 3),
    (2599000000, 12, 9952, -517353466, 170, 177),
    (3066000000, 11, 2412, -984278804, 455, 460),
    (3073000000, 9, 6466, -991281447, 460, 463),
    (3257000000, 8, 5719, -1175242867, 572, 575),
    (3261000000, 9, 7616, -1179243672, 575, 579),
    (3967000000, 9, 5242, -1885067717, 1054, 1056),
    (4286000000, 9, 8237, -2204005444, 1273, 1278),
)
X300 = (0, 16, 111, 112, 233, 234, 240, 241, 254, 274, 275)
HEADERS = {
    'vivo': '7e6f492b06024185595d0f477169edd4232285e7420a0ca482235dbe30fd9069',
    'honor': '217fe383cb527d0c8f860c089cd06cd992fd27166fef0e0a5abbbfa581dc526c',
}


def take(source, start, length, filename=None):
    filename = filename or f'part-{start}.bin'
    receipt = RANGES[filename]
    if (start, length) != (receipt['start'], receipt['bytes']):
        raise ValueError('Unexpected range coordinates for ' + filename)
    part = source.is_dir()
    path = source / filename if part else source
    print(path.name, start, length, flush=True)
    with path.open('rb') as f:
        if not part:
            f.seek(start)
        chunk = f.read(length)
        if len(chunk) != length or (part and f.read(1)):
            raise ValueError('Unexpected range size')
        if hashlib.sha256(chunk).hexdigest() != receipt['sha256']:
            raise ValueError('Range digest mismatch for ' + filename)
        return chunk


def window(source, start, mib, skip):
    data = take(source, start, mib << 20)
    return zlib.decompressobj(-15).decompress(data[skip:], len(data) * 2)


def blocks(source, brand, ops):
    if brand == 'vivo':
        for i in X300:
            op = ops[i]
            yield i, take(source, 38840 + op['data_offset'], op['data_length'], f'op{i}.zst')
    else:
        for start, mib, skip, bias, lo, hi in BKQ:
            data = window(source, start, mib, skip)
            for i in range(lo, hi + 1):
                offset = ops[i]['data_offset'] + bias
                yield i, data[offset:offset + ops[i]['data_length']]


def verify(brand, source, reader):
    if brand == 'vivo':
        header = take(source, 61, 38779, 'payload-head-61.bin')
    else:
        header = window(source, 2068000000, 18, 10296)[13253107:13253107 + 369059]
    if hashlib.sha256(header).hexdigest() != HEADERS[brand]:
        raise ValueError('Wrong OTA header, manifest or metadata signature')
    manifest = header[24:24 + int.from_bytes(header[12:20], 'big')]
    inv = reader['inventory']
    system, = (p for p in inv.values(manifest, 13, 2) if inv.first(p, 1, b'', 2) == b'system')
    size = inv.first(inv.first(system, 7, b'', 2), 1, 0, 0)
    ops = [reader['operation_details'](op) for op in inv.values(system, 8, 2)]
    seen = set()
    with tempfile.TemporaryDirectory() as directory:
        image = Path(directory) / 'system.sparse'
        with image.open('xb') as f:
            f.truncate(size)
            for i, blob in blocks(source, brand, ops):
                op = ops[i]
                if len(blob) != op['data_length'] or hashlib.sha256(blob).digest() != op['data_sha256']:
                    raise ValueError(f'Invalid operation {i}')
                if i in seen:
                    continue
                seen.add(i)
                (start, count), = op['extents']
                content = reader['decode_blob'](op, blob, shutil.which('zstd'))
                if len(content) != count * 4096 or (start + count) * 4096 > size:
                    raise ValueError(f'Invalid extent {i}')
                f.seek(start * 4096)
                f.write(content)
        for filename, info in EVIDENCE[brand]['apks'].items():
            name = Path(filename).stem
            folder = 'priv-app' if name in ('ConnBase', 'VivoShare', 'PcSuite', 'HnCrossDeviceServiceShare') else 'app'
            path = f'/system/{folder}/{name}/{filename}'
            data = subprocess.check_output(['dump.erofs', '--cat', '--path=' + path, image], stderr=subprocess.PIPE)
            if len(data) != info['bytes'] or hashlib.sha256(data).hexdigest() != info['sha256']:
                raise ValueError('Unexpected APK ' + filename)
            print('Verified', path, info['version'])
        print(brand, len(seen), 'unique system operations verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('brand', choices=HEADERS)
    parser.add_argument('source', type=Path, help='Original local ZIP or directory of downloaded ranges')
    parser.add_argument('--reader', required=True, type=Path, help='Trusted local MobileOSLab script to import')
    args = parser.parse_args()
    verify(args.brand, args.source, runpy.run_path(str(args.reader)))
