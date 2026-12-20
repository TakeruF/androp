# SPDX-License-Identifier: GPL-3.0-only
"""Offline evidence for comparing the advertised HONOR ID with WLAN field 3.

Run with the three locally archived APKs and Android build-tools 36.0.0.
Only inspect public discovery and initial sender metadata in pinned builds.
No APK execution or device ID collection. Agreement cannot authenticate a peer.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1] / 'build'
NEARBY = 'Lcom/hihonor/nearby/'
ADV = NEARBY + 'ble/advstack/DiscoverAdvertiser;'
BASE = NEARBY + 'ble/advstack/BleAdvertiser;'
UTIL = NEARBY + 'util/Util;'


def samples():
    rom = json.loads((HERE / 'rom-share-evidence.json').read_text())
    union = json.loads((HERE / 'union-apk-evidence.json').read_text())
    for directory in ('honor', 'hnfap'):
        yield BUILD / 'rom-compare-14020' / directory / 'HnNearby.apk', rom[directory]['apks']['HnNearby.apk']
    yield BUILD / 'lightweight-13907/BKQ-HnNearby.apk', union['BKQ-HnNearby.apk']


def markers(version):
    """Expected instruction fragments by DEX class, method and code-unit offset."""
    old = version == '15.0.0.001'
    if old:
        client, api, request = 'Laj;', NEARBY + 'ble/api/a;', NEARBY + 'channel/manager/g;'
        util, guard, tlv = UTIL, 'E0', NEARBY + 'channel/manager/c;'
    elif version == '16.0.0.21':
        client, api, request = 'Lyo;', 'Lod;', 'Llk;'
        util, guard, tlv = 'Lz83;', 'D0', 'Lyj;'
    elif version == '16.0.0.27':
        client, api, request = 'Lwo;', 'Lpd;', 'Ljk;'
        util, guard, tlv = UTIL, 'K0', 'Lvj;'
    else:
        raise ValueError('Unsupported HnNearby sample')
    scan, adv, flags, mask = ('G', 'f0', 'i0', 'g0') if old else ('P', 'e0', 'h0', 'f0')
    singleton, raw, summary, hexutil = ('r', 'u', 'v', 'Lfc;') if old else ('z', 'C', 'D', 'Ltf;')
    field = BASE[:-1] + ('$DataType;' if old else '$f;')
    tag = 'v5' if old else 'v4'
    return {
        (client, scan): {0x12 if old else 0x13: f'{ADV}.{adv}:()[B',
                         0x39 if old else 0x3a: '"share_discover"'},
        # The 0x0e container has two flag and six mask bytes before typed fields.
        (BASE, '<init>'): {0x13 if old else 0x14: '#int 14', 0x18: f'{BASE}.g:[B'},
        (ADV, flags): {0: '#int 2'},
        (ADV, mask): {1: '#int 6'},
        (field, '<clinit>'): {2: '"DeviceId"', 4: '#int 0', 8: '.DeviceId:'},
        (BASE, 'c'): {7: '.ordinal:()I', 0x12: '#int 31', 0x19: '#int 5', 0x1b: '#int 224'},
        (ADV, adv): {0x0a if old else 8: f'{field}.DeviceId:',
                     0x0c if old else 0x0a: f'{api}.{singleton}:(){api}',
                     0x10 if old else 0x0e: f'{api}.{raw}:()[B',
                     0x14 if old else 0x12: f'{BASE}.c:({field}[B)[B'},
        # Same six-byte cache feeds the text summary, in byte order.
        (api, raw): {0x0e: '#int 6', 0x27: '[B.clone:()Ljava/lang/Object;'},
        (api, summary): {4: f'{api}.{raw}:()[B', 8: f'{hexutil}.c:([B)Ljava/lang/String;'},
        (hexutil, '<clinit>'): {0x1f: '"0123456789ABCDEF"'},
        (hexutil, 'c'): {5: '#int 0', 6: 'array-length', 7: f'{hexutil}.d:([BII)'},
        (hexutil, 'd'): {0x16: 'ushr-int/lit8', 0x18: 'aget-char', 0x1e: '#int 15', 0x20: 'aget-char'},
        # On all three images the empty-summary alternative is inactive.
        (util, guard): {0: 'const/4 v0, #int 0', 1: 'return v0'},
        (request, '<init>'): {0x41: f'{util}.{guard}:()Z', 0x45: 'if-eqz v4, 0050',
                              0x50: f'{api}.{singleton}:(){api}', 0x54: f'{api}.{summary}:()Ljava/lang/String;',
                              0x58: '.UTF_8:', 0x5a: '.getBytes:(Ljava/nio/charset/Charset;)[B',
                              0x5e: f'iput-object v4, v3, {request}.c:[B'},
        (request, 'r'): {0x78: f'const/4 {tag}, #int 3',
                         0x8f if old else 0x90: f'iget-object v6, v8, {request}.c:[B',
                         0x91 if old else 0x92: f'invoke-static {{{tag}, v6}}, {tlv}.k:(I[B)[B'},
    }


def check(tool, apk, record):
    version = record['version']
    wanted = markers(version)
    with tempfile.TemporaryDirectory() as work, apk.open('rb') as handle:
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
        if digest.hexdigest() != record['sha256']:
            raise ValueError(f'{version} APK did not match the research inventory')
        dex = Path(work) / ('classes2.dex' if version.startswith('15.') else 'classes3.dex')
        with zipfile.ZipFile(handle) as archive:
            dex.write_bytes(archive.read(dex.name))
        with subprocess.Popen([tool, '-d', dex], stdout=subprocess.PIPE, text=True, errors='replace') as proc:
            owner, current = None, {}
            for line in proc.stdout:
                if 'Class descriptor' in line and '|' not in line:
                    owner = line.split("'")[1]
                    current = {}
                elif 'name          :' in line and '|' not in line:
                    current = wanted.get((owner, line.split("'")[1]), {})
                elif current and '|' in line:
                    offset, _, instruction = line.partition('|')[2].partition(':')
                    if re.fullmatch(r'[0-9a-f]{4}', offset):
                        index = int(offset, 16)
                        if index in current and current[index] in instruction:
                            del current[index]
            if proc.wait():
                raise RuntimeError('dexdump failed')
    for (owner, method), remaining in wanted.items():
        if remaining:
            raise ValueError(f'{version} missing evidence at {owner}.{method}+{min(remaining):04x}')
    print(f'HnNearby {version} verified: discovery DeviceId and WLAN field 3 share a source (static only)')


if __name__ == '__main__':
    sdk = Path(os.environ.get('ANDROID_HOME') or Path.home() / 'Library/Android/sdk')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dexdump', type=Path, default=sdk / 'build-tools/36.0.0/dexdump')
    args = parser.parse_args()
    for path, evidence in samples():
        check(args.dexdump, path, evidence)
