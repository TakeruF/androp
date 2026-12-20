# SPDX-License-Identifier: GPL-3.0-only
"""Recheck HONOR's Android sharing entry points in five pinned APKs, offline.

Run with Android build-tools 36.0.0 and the archived research samples.
Reads manifests, AppFunctions metadata, and picker branch markers only.
This does not run an APK, register a device, or test a real Mac connection.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile


HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1] / 'build'
SHARE = 'com.hihonor.android.hwshare.'
ACCESS = 'com.hihonor.instantshare.permission.ACCESS_INSTANTSHARE'
CROSS = 'com.hihonor.crossdeviceserviceshare.permission.BIND_SERVICE'
WIDGET = 'Lcom/hihonor/android/hwshare/service/WidgetService;'
UI = 'Lcom/hihonor/android/hwshare/ui/'
# Dispatcher, picker callback helper, consent check, API rejection block, exported service count.
SAMPLES = {
    '16.0.0.110': ('g1', 'L0', 'T0', 0x12c, 8),
    '17.0.0.24': ('f1', 'K0', 'S0', 0x12b, 9),
    '17.0.0.33': ('o1', 'S0', 'b1', 0x12c, 11),
}


def samples():
    rom = json.loads((HERE / 'rom-share-evidence.json').read_text())
    union = json.loads((HERE / 'union-apk-evidence.json').read_text())
    for name in ('HonorShare.apk', 'HnCrossDeviceServiceShare.apk'):
        for directory in ('honor', 'hnfap'):
            if name in rom[directory]['apks']:
                yield BUILD / 'rom-compare-14020' / directory / name, rom[directory]['apks'][name]
        yield BUILD / 'beta-checks/honor-visibility-1219' / ('BKQ-' + name), union['BKQ-' + name]


def require(condition, detail):
    if not condition:
        raise ValueError('Missing or changed evidence: ' + detail)


def manifest(tool, apk):
    """Preserve element nesting so attributes from adjacent services cannot match."""
    output = subprocess.check_output([tool, 'dump', 'xmltree', '--file', 'AndroidManifest.xml', apk],
                                     text=True)
    stack = [(-1, ET.Element('root'))]
    for raw in output.splitlines():
        line = raw.lstrip()
        indent = len(raw) - len(line)
        if line.startswith('E: '):
            while stack[-1][0] >= indent:
                stack.pop()
            stack.append((indent, ET.SubElement(stack[-1][1], line.split()[1])))
        elif line.startswith('A: '):
            key, _, value = line[3:].partition('=')
            key = key.rsplit(':', 1)[-1].split('(')[0]
            stack[-1][1].set(key, value.partition(' (Raw:')[0].strip('"'))
    return stack[0][1].find('manifest')


def check_services(root, permission, names):
    declaration = root.find(f"permission[@name='{permission}']")
    require(declaration is not None and int(declaration.get('protectionLevel'), 0) == 3, permission)
    exported = root.findall("application/service[@exported='true']")
    for name in names:
        require(any(s.get('name') == name and s.get('permission') == permission for s in exported), name)
    return exported


def check_share(root, archive, version):
    services = check_services(root, ACCESS, [SHARE + 'service.' + name
                                             for name in ('WidgetService', 'ReceiveService', 'HnsyncService')])
    require(len(services) == SAMPLES[version][-1] and all(s.get('permission') for s in services),
            'permissions on exported services')
    entry = root.find(f"application/activity[@name='{SHARE}ui.ThirdShareActivity']")
    require(entry is not None and entry.get('exported') == 'true' and not entry.get('permission')
            and not root.find('application').get('permission'), 'Android share target')
    for action in ('SEND', 'SEND_MULTIPLE'):
        require(any(f.find(f"action[@name='android.intent.action.{action}']") is not None
                    and f.find("category[@name='android.intent.category.DEFAULT']") is not None
                    and f.find("data[@mimeType='*/*']") is not None
                    for f in entry.findall('intent-filter')), action)
    for name, field in [('app_functions.xml', 'function_id'), ('app_functions_v2.xml', 'functionId')]:
        path = 'assets/' + name
        if version != '17.0.0.33':
            require(path not in archive.namelist(), path)
            continue
        functions = ET.fromstring(archive.read(path)).findall('appfunction')
        methods = [fn.findtext(field).rsplit('#', 1)[-1] for fn in functions]
        require(sorted(methods) == ['disableShareSwitch', 'enableShareSwitch', 'getShareSwitchState'], path)
    return len(services)


def check_picker(tool, archive, version):
    """Check code-unit offsets in WidgetService. The type 7 exclusion is after the UI path."""
    dispatch, notify, consent, reject, _ = SAMPLES[version]
    old = int(version == '16.0.0.110')
    reg = 'v3' if old else 'v1'
    wanted = {
        'onDeviceFound': {
            0x7f: f'{WIDGET}.{dispatch}:(Lcom/hihonor/nearbysdk/NearbyDevice;)',
            0x8d: '"HONOR"', 0x8f: '.getShareProtocol:', 0x93: 'Landroid/text/TextUtils;.equals:',
            0x97 + old: f'if-eqz v0, {reject:04x}',
            0x99 + old: '.getDeviceType:()I', 0x9d + old: f'const/4 {reg}, #int 6 ',
            0x9e + old: f'if-eq v0, {reg}, {reject:04x}',
            0xa0 + old: '.getDeviceType:()I', 0xa4 + old: f'const/4 {reg}, #int 7 ',
            0xa5 + old: f'if-ne v0, {reg}, {0xa9 + old:04x}',
            0xa7 + old: f'goto/16 {reject:04x}',
            reject + 2 + 2 * old: 'shareapi device is not honor device',
        },
        dispatch: {0xe: f'{WIDGET}.{notify}:(Lcom/hihonor/android/hwshare/common/NearByDeviceEx;)'},
        notify: {7: f'{WIDGET}.{consent}:()Z', 0x13 if old else 0xf: '"share is disable"',
                 0x44 if old else 0x41: '/ui/IWidgetCallback;.onDeviceFound:'},
        consent: {0: '"instantshare_pref"', 7: '"user_agree_permissions"', 9: '.getBoolean:'},
    }
    targets = {WIDGET: wanted}
    if version == '17.0.0.24':
        # Only this version is used in the optional, isolated display test.
        # This links the pure helpers it exercises to the stock UI call sites.
        targets.update({
            UI + 'g0$h;': {
                'onDeviceFound': {0x13: '.getNearbyDevice:', 0x19: 'g0$h;.h2:'},
                'h2': {0xa: '#int 2 ', 0xf: 'Message;.sendToTarget:'},
            },
            UI + 'g0$d;': {'handleMessage': {0xef: 'InstantshareView;.j:'}},
            UI + 'InstantshareView;': {'j': {
                0x6b: '.getIsFileCirculation:', 0x6f: 'if-eqz v1, 00c4', 0xc6: '/W;.d:',
            }},
            UI + 'ContentUsersListView;': {'d': {
                0x5f: 'ContentUsersItemView;.z:', 0x64: '.setItemClickListener:',
                0xd5: 'ViewGroup;.addView:',
            }},
            UI + 'ContentUsersItemView;': {
                'z': {0x12: '.setSendDevice:'},
                'setSendDevice': {2: 'LO0/z;.h:', 6: '.setTitle:', 0xd: '.getDeviceType:', 0x20: '.v:'},
                'v': {6: '#int 7 ', 7: 'if-ne v4, v0, 000a', 9: 'goto 0021',
                      0x21: '.L:', 0x24: '#int -2 ', 0x26: '.H:'},
                'L': {0x69: '.isConnectedWithLocalDevice:'},
                'H': {0x1e: 'Lw0/c;.b:', 0x73: '#int 7 ', 0x74: 'if-eq v4, v5, 00bd',
                      0xbf: 'LP0/d;.g1:I', 0xc1: '.findViewById:'},
            },
        })
    with tempfile.TemporaryDirectory() as directory:
        dex = Path(directory) / 'classes.dex'
        dex.write_bytes(archive.read(dex.name))
        with subprocess.Popen([tool, '-d', dex], stdout=subprocess.PIPE, text=True, errors='replace') as proc:
            methods, current = {}, {}
            for line in proc.stdout:
                if 'Class descriptor' in line and '|' not in line:
                    methods, current = targets.get(line.split("'")[1], {}), {}
                elif methods and 'name          :' in line and '|' not in line:
                    current = methods.get(line.split("'")[1], {})
                elif current and '|' in line:
                    offset, _, instruction = line.partition('|')[2].partition(':')
                    if re.fullmatch('[0-9a-f]{4}', offset):
                        index = int(offset, 16)
                        if index in current and current[index] in instruction:
                            del current[index]
            require(proc.wait() == 0, 'dexdump')
    for cls, methods in targets.items():
        for method, remaining in methods.items():
            if remaining:
                raise ValueError(f'{version} missing evidence at {cls}.{method}+{min(remaining):04x}')


def check(tools, apk, record):
    require(hashlib.sha256(apk.read_bytes()).hexdigest() == record['sha256'], str(apk))
    root = manifest(tools / 'aapt2', apk)
    version = record['version']
    require(root.get('package') == record['package'] and root.get('versionName') == version, str(apk))
    label = f'{apk.name} {version}'
    if apk.name.endswith('HnCrossDeviceServiceShare.apk'):
        check_services(root, CROSS, ['com.hihonor.deviceserviceshare.DeviceServiceShareService'])
        print(f'{label}: service sharing requires permission with protection level 3')
        return
    with zipfile.ZipFile(apk) as archive:
        count = check_share(root, archive, version)
        check_picker(tools / 'dexdump', archive, version)
    if version == '17.0.0.24':
        resources = subprocess.check_output([tools / 'aapt2', 'dump', 'resources', apk], text=True)
        require('resource 0x7f0802b2 drawable/icon_logo_apple' in resources
                and 'resource 0x7f090198 id/icon_pc' in resources, 'Apple and PC resource names')
        print('HonorShare picker: type 7 title, connection label, brand and PC view markers verified')
    functions = ', AppFunctions limited to switch' if version == '17.0.0.33' else ''
    print(f'{label}: SEND and SEND_MULTIPLE, {count} exported services with permissions{functions}, '
          'picker dispatch with local consent check precedes Share API exclusion of types 6 and 7')


if __name__ == '__main__':
    sdk = Path(os.environ.get('ANDROID_HOME') or Path.home() / 'Library/Android/sdk')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-tools', type=Path, default=sdk / 'build-tools/36.0.0')
    args = parser.parse_args()
    for path, evidence in samples():
        check(args.build_tools, path, evidence)
