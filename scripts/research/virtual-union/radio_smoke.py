# SPDX-License-Identifier: GPL-3.0-only
"""Smoke the manual Android receiver with virtual ads and separate scan responses."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from xml.etree import ElementTree

from handoff_trial import isolated
from wire_trial import require

PACKAGE = 'local.androp.radio'
OUTPUT = Path(__file__).resolve().parents[3] / 'build/apple-radio-13907'


def ui(guest):
    tree = guest('exec-out', 'uiautomator', 'dump', '/dev/tty')
    root = ElementTree.fromstring(tree[tree.index('<hierarchy'):tree.index('</hierarchy>')+12])
    return [node for node in root.iter('node') if node.get('package') == PACKAGE]


async def send(fixtures, combined, long_first):
    from bumble import hci
    from bumble.core import AdvertisingData
    from bumble.device import Device
    from bumble.transport.android_netsim import open_android_netsim_transport

    async with await open_android_netsim_transport('127.0.0.1:0,name=androp-radio') as channel:
        device = Device.with_hci('Lab', hci.Address('F1:10:00:00:00:58'), channel.source, channel.sink)
        await device.power_on()
        for sample in [*fixtures['xiaomi'], fixtures['honor']]:
            ids = sample['uuids']
            require(ids[0] == 'FFF0' and len(ids) in (1, 2), 'lab fixture required')
            # The physical Mac logged 8881 together with FFF0 for all three.
            # Exercise both possible orders without assuming which went on air.
            short = bytes.fromhex('f0ff8188' if combined else 'f0ff')
            fields = [(1, b'\x06'), (3, short)]
            if len(ids) == 2:
                fields.insert(1 if long_first else 2, (7, bytes.fromhex(ids[1])[::-1]))
            name = bytes(AdvertisingData([(9, sample['name'].encode())]))
            await device.start_advertising(advertising_data=bytes(AdvertisingData(fields)),
                                           scan_response_data=name)
            try:
                await asyncio.sleep(3)
            finally:
                await device.stop_advertising()
            await asyncio.sleep(.5)


def run(guest, work):
    require(os.environ.get('ANDROID_AVD_HOME') == str(work/'avd') and isolated(guest)
            and guest('shell', 'getprop', 'ro.hardware') == 'ranchu', 'offline guest only')
    if os.environ.get('RADIO_SMOKE') == 'native':
        apk = OUTPUT/'RadioReceiver-0.4.apk'
        require('Success' in guest('install', '--no-incremental', '-g', str(apk)),
                'native lab receiver not installed')
        start_scan(guest)
        fixtures = json.loads((work/'apple.json').read_text())
        asyncio.run(native_frames(guest, fixtures['honorMobile']))
        guest('shell', 'am', 'force-stop', PACKAGE)
        require(isolated(guest), 'guest route changed')
        return
    fixtures = json.loads((OUTPUT/'fixtures.json').read_text())
    if os.environ.get('RADIO_BASELINE') == '1':
        legacy = OUTPUT/'RadioReceiver.apk'
        require(hashlib.sha256(legacy.read_bytes()).hexdigest() ==
                '70e99a847481dcfefea198aed1f32e6cc732e901b30eaeed24a90764e6537db7',
                'baseline must be the original 0.1-beta APK')
        require('Success' in guest('install', '--no-incremental', '-g', str(legacy)),
                'baseline receiver not installed')
        exercise(guest, fixtures, combined=True, baseline=True)
    apk = OUTPUT/'RadioReceiver-0.2.apk'
    require('Success' in guest('install', '--no-incremental', '-r', '-g', str(apk)),
            'lab receiver not installed')
    exercise(guest, fixtures, combined=True)
    exercise(guest, fixtures, combined=True, long_first=True)
    exercise(guest, fixtures, combined=False)
    require(isolated(guest), 'guest route changed')


async def native_frames(guest, honor):
    from bumble import hci
    from bumble.device import Device
    from bumble.transport.android_netsim import open_android_netsim_transport
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'native-union'))
    try:
        from bumble_radio import _records
    finally:
        sys.path.pop(0)
    primary, response = _records('anDrop-ABCD', '1234567890abcd')
    async with await open_android_netsim_transport('127.0.0.1:0,name=androp-native') as channel:
        device = Device.with_hci('Lab', hci.Address('F1:10:00:00:00:59'), channel.source, channel.sink)
        await device.power_on()
        # UUID and local name alone must not pass, even if reported together.
        for want, ad, reply in (('部分一致', primary[:21], b'\x0c\x09anDrop-ABCD'),
                                ('広告一致', primary, response)):
            await device.start_advertising(advertising_data=ad, scan_response_data=reply)
            try:
                await asyncio.sleep(3)
                rows = await asyncio.to_thread(ui, guest)
                label = next((n.get('text', '') for n in rows if '3331 ' in n.get('text', '')), '')
                require(label.startswith(want), 'unexpected scan result for ' + want)
                require('anDrop-ABCD' not in label and '1234567890abcd12' not in label, 'fixture exposed')
                print('Native Radio 0.4 UI:', want, flush=True)
            finally:
                await device.stop_advertising()
            await asyncio.sleep(.5)
        name = honor['name'].encode()
        require(honor['uuids'] == ['FCF8'] and name.hex() == '7f04120141424c6162',
                'unexpected HONOR trial')
        for expected, payload in [('HONOR 部分一致・規定名なし', name[:2] + b'\x17' + name[3:]),
                                  ('HONOR 広告一致', name)]:
            await device.start_advertising(advertising_data=bytes.fromhex('0201060503f8fc8188'),
                                           scan_response_data=b'\x0a\x09' + payload)
            try:
                await asyncio.sleep(3)
                rows = await asyncio.to_thread(ui, guest)
                label = next((n.get('text', '') for n in rows if n.get('text','').startswith('HONOR ')), '')
                print('Radio 0.4 UI:', label if label in (expected, 'HONOR 未検出') else 'unmatched', flush=True)
                require(label == expected, 'unexpected HONOR discovery indication')
            finally:
                await device.stop_advertising()
            await asyncio.sleep(.5)


def start_scan(guest):
    guest('shell', 'am', 'force-stop', PACKAGE)
    result = guest('shell', 'am', 'start', '-W', '-n', PACKAGE + '/.MainActivity')
    require('Status: ok' in result, 'lab receiver did not start')
    buttons = [node for node in ui(guest) if node.get('text') == '45秒間スキャン']
    require(len(buttons) == 1, 'manual start button missing')
    x, y, right, bottom = map(int, re.findall(r'\d+', buttons[0].get('bounds')))
    guest('shell', 'input', 'tap', str((x + right)//2), str((y + bottom)//2))
    require(any(node.get('text') == '停止' for node in ui(guest)), 'lab scan did not start')


def exercise(guest, fixtures, combined, baseline=False, long_first=False):
    start_scan(guest)
    asyncio.run(send(fixtures, combined, long_first))
    rows = ui(guest)
    count = sum(node.get('text') == '完全一致' for node in rows)
    print('RadioReceiver', '0.1' if baseline else '0.2',
          'FFF0+8881' if combined else 'FFF0', '128 first' if long_first else '16 first',
          'UI exact matches:', count, '/ 3', flush=True)
    if baseline:
        require(count == 0 and sum(n.get('text') == '未検出' for n in rows) == 3,
                '0.1 did not reproduce the observed failure')
    else:
        require(count == 3, 'scan response did not round-trip')
        details = next((node.get('text') for node in rows
                        if '試料の追加UUID' in node.get('text', '')), '')
        require(('試料の追加UUID' + ('あり' if combined else 'なし')) in details,
                'incorrect additional UUID indication')
        order = '順序違い' if long_first else '一致'
        require('① ' + order in details and '② ' + order in details,
                'unexpected ordering in Android ScanRecord')
    guest('shell', 'input', 'keyevent', 'KEYCODE_HOME')
    guest('shell', 'am', 'start', '-W', '-n', PACKAGE + '/.MainActivity')
    require(any(node.get('text') == '45秒間スキャン' for node in ui(guest)), 'scan still active')
    require(isolated(guest), 'guest route changed')
