# SPDX-License-Identifier: GPL-3.0-only
"""Inspect only EFS linkage metadata. No class loading, code execution or file extraction."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zipfile
import zlib
from dataclasses import dataclass

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1] / 'build'
PACKAGE = b'Lcom/hihonor/android/efs/'
CHANNEL = PACKAGE + b'EfsContentChannel;'
EXCEPTION = PACKAGE + b'EfsException;'
TARGETS = frozenset((CHANNEL, EXCEPTION))
METHOD = b'contentDecrypt'
SIGNATURE = b'(Ljava/lang/Object;[B)Ljava/lang/String;'
DEX_NAME = re.compile(r'classes(?:[1-9][0-9]*)?\.dex')


@dataclass(frozen=True)
class Evidence:
    references: frozenset
    definitions: frozenset
    signatures: frozenset
    public_static: bool


def uleb(data, offset):
    value = 0
    for shift in range(0, 35, 7):
        if offset >= len(data) or (shift == 28 and data[offset] > 15):
            raise ValueError('Invalid DEX ULEB128')
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('Unterminated DEX ULEB128')


def direct_method(data, start, ids):
    """A method_id alone can describe a call to another package."""
    if not start or not ids:
        return False
    counts = []
    for _ in range(4):
        count, start = uleb(data, start)
        counts.append(count)
    for _ in range(2 * (counts[0] + counts[1])):
        _, start = uleb(data, start)
    index = 0
    for _ in range(counts[2]):
        diff, start = uleb(data, start)
        flags, start = uleb(data, start)
        code, start = uleb(data, start)
        index += diff
        if index in ids and (flags & 0x9) == 0x9 and not (flags & 0x400):
            # Native declarations still require separate JNI and runtime checks.
            if flags & 0x100:
                return code == 0
            return code > 0 and code % 4 == 0 and code + 16 <= len(data)
    return False


def dex_evidence(data):
    """Check ordinary single-header DEX tables. Do not read code, literals or field values."""
    if len(data) < 112 or data[:8] not in (b'dex\n035\0', b'dex\n037\0', b'dex\n038\0',
                                         b'dex\n039\0', b'dex\n040\0'):
        raise ValueError('Unsupported DEX format')
    if struct.unpack_from('<3I', data, 32) != (len(data), 112, 0x12345678):
        raise ValueError('Invalid DEX header')

    def table(header, width):
        count, offset = struct.unpack_from('<II', data, header)
        if count and (offset < 112 or offset % 4 or offset + width * count > len(data)):
            raise ValueError('Invalid DEX table bounds')
        return offset, count

    strings, ns = table(56, 4)
    types, nt = table(64, 4)
    protos, np = table(72, 12)
    methods, nm = table(88, 8)
    classes, nc = table(96, 32)
    if zlib.adler32(memoryview(data)[12:]) != struct.unpack_from('<I', data, 8)[0]:
        raise ValueError('DEX checksum mismatch')

    def string(index):
        if index >= ns:
            raise ValueError('Invalid DEX string index')
        offset, = struct.unpack_from('<I', data, strings + index * 4)
        _, start = uleb(data, offset)
        return data[start:data.index(b'\0', start)]

    def descriptor(index):
        if index >= nt:
            raise ValueError('Invalid DEX type index')
        return string(struct.unpack_from('<I', data, types + index * 4)[0])

    def signature(index):
        if index >= np:
            raise ValueError('Invalid DEX prototype')
        _, result, params = struct.unpack_from('<III', data, protos + index * 12)
        args = []
        if params:
            size, = struct.unpack_from('<I', data, params)
            if size > (len(data) - params - 4) // 2:
                raise ValueError('Invalid DEX parameter list')
            args = [descriptor(struct.unpack_from('<H', data, params + 4 + 2 * j)[0])
                    for j in range(size)]
        return b'(' + b''.join(args) + b')' + descriptor(result)

    # Skip decoding unrelated names. Absence of the literal rules out the exact descriptor.
    if PACKAGE not in data:
        return Evidence(frozenset(), frozenset(), frozenset(), False)
    refs = {i: name for i in range(nt) if (name := descriptor(i)) in TARGETS}
    requested, matching, defined = set(), set(), set()
    for i in range(nm):
        owner, proto, name = struct.unpack_from('<HHI', data, methods + i * 8)
        if refs.get(owner) == CHANNEL and string(name) == METHOD:
            sig = signature(proto)
            requested.add(sig)
            if sig == SIGNATURE:
                matching.add(i)
    declaration = False
    for i in range(nc):
        owner, flags, _, _, _, _, start, _ = struct.unpack_from('<8I', data, classes + i * 32)
        if owner >= nt:
            raise ValueError('Invalid DEX class index')
        if owner in refs:
            defined.add(refs[owner])
            if refs[owner] == CHANNEL and flags & 1:
                declaration = direct_method(data, start, matching)
    return Evidence(frozenset(refs.values()), frozenset(defined), frozenset(requested), declaration)


def inspect_archive(path, digest=None):
    with path.open('rb') as file:
        checksum = hashlib.file_digest(file, 'sha256').hexdigest()
        if digest is not None and checksum != digest:
            raise ValueError(f'{path.name} does not match inventory')
        with zipfile.ZipFile(file) as archive:
            members = [i for i in archive.infolist() if DEX_NAME.fullmatch(i.filename)]
            if not members or sum(i.file_size for i in members) > 200 << 20:
                raise ValueError(f'{path.name} missing DEX or outside inspection size limit')
            if len({i.filename for i in members}) != len(members):
                raise ValueError('Duplicate DEX member')
            return checksum, {i.filename: dex_evidence(archive.read(i)) for i in members}


def pinned_samples():
    union = json.loads((HERE / 'union-apk-evidence.json').read_text())
    rom = json.loads((HERE / 'rom-share-evidence.json').read_text())
    for apk in ('HnNearby', 'HonorShare', 'HnCrossDeviceServiceShare'):
        name = f'BKQ-{apk}.apk'
        folder = 'lightweight-13907' if apk == 'HnNearby' else 'beta-checks/honor-visibility-1219'
        yield BUILD / folder / name, union[name]
    for key in ('honor', 'hnfap'):
        for name, record in rom[key]['apks'].items():
            yield BUILD / 'rom-compare-14020' / key / name, record


def check_baseline(sdk):
    apks = dexes = 0
    for path, record in pinned_samples():
        _, evidence = inspect_archive(path, record['sha256'])
        if 'dexCount' in record and len(evidence) != record['dexCount']:
            raise ValueError('DEX count changed')
        apks += 1
        dexes += len(evidence)
        found = {name for name, e in evidence.items() if e.references}
        version = record['version']
        expected = set()
        if path.name.endswith('HnNearby.apk'):
            expected = {'classes2.dex', 'classes.dex' if version == '15.0.0.001' else 'classes3.dex'}
            print(f'HnNearby {version}: {", ".join(sorted(found))} / {len(evidence)} DEX')
        if found != expected or any(e.definitions for e in evidence.values()):
            raise ValueError(f'Unexpected EFS linkage in {path.name} {version}')
        if any(evidence[n].references != TARGETS or evidence[n].signatures != {SIGNATURE}
               for n in found):
            raise ValueError('EFS types or method prototype changed')
    print(f'{apks} pinned APKs, {dexes} DEX, no EFS definitions. Reference: {METHOD.decode()}{SIGNATURE.decode()}')
    for api in ('36', '37.0'):
        root = sdk / 'platforms' / f'android-{api}'
        jars = [root / 'android.jar', *sorted((root / 'optional').glob('*.jar'))]
        for jar in jars:
            with zipfile.ZipFile(jar) as archive:
                if any(name[1:-1].decode() + '.class' in archive.namelist() for name in TARGETS):
                    raise ValueError(f'EFS present in {jar}')
        print(f'android-{api}: {len(jars)} SDK jars, neither EFS class exposed')


def report_candidate(path):
    checksum, evidence = inspect_archive(path)
    print(f'{path.name} SHA-256 {checksum}')
    for name, facts in evidence.items():
        if facts.references:
            print(name, 'definitions', sorted(d.decode() for d in facts.definitions),
                  'public static method with expected descriptor', facts.public_static)
    if not any(f.references for f in evidence.values()):
        print('No matching EFS types')
    # Report declarations only. This does not establish provenance or usability.


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', type=Path, default=Path.home() / 'Library/Android/sdk')
    parser.add_argument('--framework', type=Path, nargs='+', help='inspect local DEX JARs instead of baseline')
    args = parser.parse_args()
    errors = (OSError, ValueError, struct.error, zipfile.BadZipFile, NotImplementedError)
    if args.framework:
        incomplete = False
        for candidate in args.framework:
            try:
                report_candidate(candidate)
            except errors as exc:
                incomplete = True
                print(f'{candidate.name}: inconclusive ({exc})', file=sys.stderr)
        if incomplete:
            sys.exit(2)
    else:
        try:
            check_baseline(args.sdk)
        except errors as exc:
            parser.error(str(exc))
