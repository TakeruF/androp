# SPDX-License-Identifier: GPL-3.0-only
"""CoreBluetooth dictionary fixtures over the private emulator HCI transport only."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
from honor_discovery import HONOR_UUID, classify_honor_ble
from honor_ble import Frame, FrameStream, encode_field
from lyra_discovery import XIAOMI_UUID, classify_xiaomi_ble
from handoff_trial import isolated, state
from wire_trial import require

PACKAGE = 'local.androp.apple'


def packets(fixtures):
    # Android netsim is given a possible legacy packing, not a capture of
    # Apple's controller. No Service Data or manufacturer data is provided.
    from bumble.core import AdvertisingData
    plain, split = fixtures['xiaomi']
    for sample, record in [('short', plain), ('split', split), ('honor', fixtures['honor']),
                            ('honorMobile', fixtures['honorMobile'])]:
        name = record['name'].encode('utf-8')
        fields = [(1, b'\x06')]
        ids = record['uuids']
        if sample.startswith('honor'):
            expected = '7f04170141424c6162' if sample == 'honor' else '7f04120141424c6162'
            require(ids == ['FCF8'] and name.hex() == expected, 'unexpected HONOR name')
            require(classify_honor_ble([HONOR_UUID], record['name']) == 'ble_honor_fcf8_name',
                    'HONOR fixture not recognized')
        else:
            raw = bytes.fromhex(ids[1])
            expected = bytes(range(1,10)).ljust(15, b'\x00')+b'\x48' if sample == 'short' else bytes(range(1,16))+b'\x21'
            require(ids[0] == 'FC66' and len(ids) == 2 and raw == expected, 'unexpected Lyra service')
            require(name == (b'Lab' if sample == 'short' else b'EBES'), 'unexpected Lyra name')
            require(classify_xiaomi_ble([XIAOMI_UUID, str(UUID(bytes=raw))], {}, record['name'])
                    == 'ble_lyra_uuid_name', 'Lyra fixture not recognized')
        fields.append((3, bytes.fromhex(ids[0])[::-1]))
        if len(ids) == 2:
            fields.append((7, raw[::-1]))
        packet = bytes(AdvertisingData(fields + [(9, name)]))
        require(len(packet) <= 31, 'legacy BLE payload too long')
        yield sample, packet, b''
        if sample == 'honorMobile':
            # Both services were present in the host log. Neither the UUID
            # order nor the position of the name was captured over the air.
            for label, ids_le in [('honorCo', 'f8fc8188'), ('honorCoReverse', '8188f8fc')]:
                primary = bytes(AdvertisingData([(1, b'\x06'), (3, bytes.fromhex(ids_le))]))
                reply = bytes(AdvertisingData([(9, name)]))
                yield label, primary, reply


def honor_service(device, negotiate, opening):
    """Fixed framing and opening messages over virtual ATT. No authentication."""
    from bumble import gatt
    received = asyncio.get_running_loop().create_future()
    decoder = FrameStream()
    char = gatt.Characteristic
    rx = char('2A01', char.Properties.NOTIFY | char.Properties.INDICATE,
              char.Permissions.READABLE, b'')
    expected = Frame(1, encode_field(127, bytes(range(2, 129))))
    reply = Frame(128, encode_field(128, bytes(range(2, 130))))
    if opening:
        def initial(offset, summary):
            return Frame(0, encode_field(1+offset, bytes([4])) + encode_field(3+offset, summary)
                         + encode_field(5+offset, bytes([2])))
        expected = initial(0, b'010203040506')
        reply = initial(1, b'0A0B0C0D0E0F')
    if negotiate:
        device.gatt_server.max_mtu = 517
        expected = Frame(2097152, encode_field(1, bytes((i + 2) % 256 for i in range(16384))))
        reply = Frame(16384, encode_field(241, bytes((i + 2) % 256 for i in range(257))))
    subscriber = None
    writes = 0

    @rx.on('subscription')
    def subscribe(conn, notifications, indications):
        nonlocal subscriber
        subscriber = conn if notifications and not indications else None

    def write(conn, value):
        nonlocal writes
        if received.done():
            return
        try:
            capacity = min(conn.att_mtu - 3, 503) if negotiate else 20
            require(conn is subscriber and 0 < len(value) <= capacity, 'unexpected GATT writer')
            if negotiate:
                require(capacity >= 500, 'MTU negotiation failed')
            writes += 1
            frames = decoder.feed(value)
            if frames:
                decoder.finish()
                require(writes == (33 if negotiate else 2 if opening else 7) and frames == [expected], 'wrong GATT write vector')
                received.set_result(conn)
        except Exception as exc:
            received.set_exception(exc)

    tx = char('2A00', char.Properties.READ | char.Properties.WRITE,
              char.Permissions.READABLE | char.Permissions.WRITEABLE,
              gatt.CharacteristicValue(read=lambda _: b'', write=write))
    device.add_service(gatt.Service('FCF8', [tx, rx]))

    async def respond():
        conn = await asyncio.wait_for(received, 14)
        capacity = min(conn.att_mtu - 3, 503) if negotiate else 20
        for chunk in reply.fragments(capacity):
            await device.notify_subscriber(conn, rx, chunk)
        return capacity
    return respond


async def trial(guest, work):
    from bumble import hci
    from bumble.device import Device
    from bumble.transport.android_netsim import open_android_netsim_transport

    async def wait(target):
        for _ in range(70):
            observed = await asyncio.to_thread(state, guest, PACKAGE)
            if observed == target:
                return
            require(not observed.startswith('failed_'), observed)
            await asyncio.sleep(.25)
        raise TimeoutError('Apple fixture did not reach ' + target)

    # Space out each group of five scan starts. Otherwise the sixth test
    # may hit the Android scan rate limit even after stopping each scan.
    last_batch = time.monotonic()
    samples = packets(json.loads((work/'apple.json').read_text()))
    for index, (sample, payload, reply) in enumerate(samples):
        if index and index % 5 == 0:
            await asyncio.sleep(max(0, last_batch + 33 - time.monotonic()))
            last_batch = time.monotonic()
        # A fresh process releases the APK's class loader and native CoAP
        # library. It also prevents discovery state leaking between samples.
        guest('shell','am','force-stop','local.androp.codec')
        guest('shell','am','force-stop',PACKAGE)
        guest('shell','run-as',PACKAGE,'rm','-f','files/state')
        channel = sample in ('honorMobile', 'honorCo', 'honorCoReverse')
        launched = guest('shell','am','start','-W','-n',PACKAGE+'/.Receiver','--es','sample',sample,
                         '--ez','channel', 'true' if channel else 'false')
        require('Status: ok' in launched, 'could not start fixture receiver')
        await wait('ready')
        async with await open_android_netsim_transport('127.0.0.1:0,name=androp-apple') as transport:
            # Distinct synthetic peer per connection avoids reconnecting to
            # a just-closed peripheral while Android is clearing its GATT cache.
            address = {'honorCo': 'F1:10:00:00:00:56', 'honorCoReverse': 'F1:10:00:00:00:57'}.get(
                sample, 'F1:10:00:00:00:55')
            device = Device.with_hci('anDrop lab', hci.Address(address),
                                     transport.source, transport.sink)
            if channel:
                respond = honor_service(device, sample == 'honorCoReverse', sample == 'honorCo')
            await device.power_on()
            await device.start_advertising(advertising_data=payload, scan_response_data=reply)
            try:
                if channel:
                    _, capacity = await asyncio.gather(wait('complete'), respond())
                    counts = '7 writes and 8 notifications' if capacity == 20 else '33 writes and 1 notification'
                    if sample == 'honorCo':
                        counts = 'CCMP fixture, 2 writes and 2 notifications'
                    print('HONOR virtual GATT:', capacity, 'bytes, subscribed,', counts, 'verified', flush=True)
                else:
                    await wait('complete')
            finally:
                await device.stop_advertising()
        detail = 'Android ScanRecord + Mi Connect parseFromBytes / BtUtils.asBytes'
        if sample.startswith('honor'):
            detail = ('HnNearby IOS type 7, missing PC key' if sample == 'honor' else
                      'HnNearby IOS type 2, discovery off/on, one callback on repeat, no account match')
        print(sample, len(payload), '+', len(reply), 'bytes, verified', detail, flush=True)


def run(guest, work):
    require(os.environ.get('TMPDIR') == str(work/'tmp') and
            os.environ.get('ANDROID_AVD_HOME') == str(work/'avd') and isolated(guest),
            'requires isolated lab')
    logging.disable(logging.CRITICAL)
    os.environ['GRPC_ENABLE_FORK_SUPPORT'] = '0'
    os.environ['no_grpc_proxy'] = '127.0.0.1'
    guest('shell','svc','bluetooth','enable')
    for _ in range(20):
        if 'enabled: true' in guest('shell','dumpsys','bluetooth_manager').lower():
            break
        guest('shell','cmd','bluetooth_manager','enable',allow_error=True)
        time.sleep(.5)
    require(isolated(guest), 'unexpected guest route')
    asyncio.run(trial(guest, work))
    require(isolated(guest), 'unexpected guest route')
