# SPDX-License-Identifier: GPL-3.0-only
"""Virtual Union sender -> Mac 9954/9953 -> virtual Wi-Fi adapter -> anDrop receive."""
import asyncio
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

from bumble import gatt, hci
from bumble.att import ATT_Error
from bumble.core import AdvertisingData
from bumble.device import Device
from bumble.transport.android_netsim import open_android_netsim_transport

from handoff_trial import BRANDS, CLIENT, OWNER, contents, isolated, owner, wait_owner
from oem import MANIFEST, CODECS
from union_handoff import IncomingTrial
from union_netsim import UNION
import wire_trial as wire
from wire_trial import require


def native_session(brand):
    return brand in ('HONOR', 'vivo') and os.environ.get('ANDROP_NATIVE_TRIAL') == '1'


def check_native_packet(session, packet):
    # Feed the exact same simulated 9953 write into the standalone decoder.
    # Keep the original guest-only digest verification mandatory before join.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'native-union'))
    try:
        import native_receive
    finally:
        sys.path.pop(0)
    replay = native_receive.Exchange()
    replay._key = session._private  # same one-shot virtual key, never exported
    return replay.consume(packet)


async def advertise(brand, session, digest):
    ready = asyncio.get_running_loop().create_future()
    started = None

    def status(peer):
        nonlocal started
        try:
            result = session.status(peer)
            started = time.monotonic()
            print(brand, 'sender read Mac 9954', flush=True)
            return result
        except ValueError:
            raise ATT_Error(0x0e) from None

    def offer(peer, value):
        try:
            replay = check_native_packet(session, bytes(value)) if native_session(brand) else None
            group = session.accept(peer, bytes(value), expected_digest=digest)
            require(group.port == 38627, 'bad fixture port')
            if replay is not None:
                require((replay.ssid, replay.password, replay.port) == (group.ssid, group.psk, group.port),
                        'native decoder disagreed with verified fixture')
        except Exception:
            if not ready.done():
                ready.set_exception(RuntimeError('invalid sender group or commitment'))
            raise ATT_Error(0x0e) from None
        print(brand, '9953 verified:', len(value), 'bytes,',
              round((time.monotonic()-started)*1000), 'ms', flush=True)
        if native_session(brand):
            print(brand, 'pinned advertisement parser matched before 9953', flush=True)
        ready.set_result(group)

    async with await open_android_netsim_transport('127.0.0.1:0,name=androp-receiver') as t:
        device = Device.with_hci('anDrop lab', hci.Address('F1:10:00:00:00:43'), t.source, t.sink)
        device.gatt_server.max_mtu = 517
        char = gatt.Characteristic
        device.add_service(gatt.Service('9955', [
            char('9954', char.Properties.READ, char.Permissions.READABLE,
                 gatt.CharacteristicValue(read=status)),
            char('9953', char.Properties.WRITE, char.Permissions.WRITEABLE,
                 gatt.CharacteristicValue(write=offer))]))
        await device.power_on()
        if native_session(brand):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'native-union'))
            try:
                from bumble_radio import _records
            finally:
                sys.path.pop(0)
            adv, response = _records('anDrop-ABCD', '1234567890abcd')
            print(brand, 'Native Lab 02ff + ffff advertisement', flush=True)
        else:
            adv = AdvertisingData([(1, b'\x06'), (7, UNION.bytes[::-1]), (22, b'\xfe\x02VTLAB1')])
            response = AdvertisingData([(22, b'\0\0'+b'23456789VTVirtual Fixture'.ljust(26,b'\0')+b'\x01')])
        await device.start_advertising(advertising_data=bytes(adv), scan_response_data=bytes(response))
        try:
            group = await asyncio.wait_for(ready, 32)
            # Leave HCI attached until Android confirms the write response.
            await asyncio.to_thread(wait_owner, 'serving')
            return group
        finally:
            session.close()
            await device.stop_advertising()


async def run(guest, work, samples, received):
    # The same samples passed signature and codec checks on the client.
    # Recheck their bytes before installing on the owner.
    manifest = json.loads(MANIFEST.read_text())
    for name in CODECS:
        sample = samples/name
        require(hashlib.sha256(sample.read_bytes()).hexdigest() == manifest[name]['sha256'],
                'unexpected sender APK hash')
        result = owner('install','--no-incremental',str(sample), allow_error=True)
        if 'Success' not in result.splitlines():
            failure = re.search(r'INSTALL_[A-Z_]+', result)
            raise RuntimeError(f"sender install failed: {name} {failure[0] if failure else 'adb'}")
    require('Success' in owner('install','--no-incremental',str(work/'app.apk')).splitlines(),
            'codec install failed')
    failures = []
    for brand in BRANDS:
        require(isolated(owner) and isolated(guest), 'unexpected external route')
        try:
            await trial(guest, received, brand)
        except (RuntimeError, TimeoutError) as exc:
            from handoff_trial import state
            print(brand, 'incomplete:', type(exc).__name__, state(owner, OWNER),
                  state(guest, CLIENT), flush=True)
            failures.append(exc)
    if failures:
        raise ExceptionGroup('Incomplete Android-initiated transfers', failures)


async def trial(guest, work, brand):
    profile = brand.lower()
    for adb, package in ((owner,OWNER), (guest,CLIENT)):
        adb('shell','am','force-stop',package)
        adb('shell','run-as',package,'rm','-f','files/state')
    session = IncomingTrial(brand)
    result = owner('shell','am','start','-W','-n', OWNER+'/.Owner','--es','receiverHash',session.key_hash,
                   '--es','profile',profile, '--ez', 'nativeAd', str(native_session(brand)).lower())
    require('Status: ok' in result, 'sender launch failed')
    await asyncio.to_thread(wait_owner, 'scanning')
    digest = contents(owner, OWNER, 'commitment')
    require(re.fullmatch('[0-9a-f]{64}', digest), 'no group commitment')
    print(brand, 'sender scanning for virtual Mac', flush=True)
    group = await advertise(brand, session, digest)
    # This guest acts as the Mac's lab Wi-Fi adapter. It learns the group
    # only after Mac-side verification. Keep transient credentials off argv.
    require(isolated(owner) and isolated(guest), 'external route')
    guest('shell','run-as',CLIENT,'mkdir','-p','files')
    guest('shell','-T','run-as', CLIENT, 'dd', 'of=files/selected',
          stdin=json.dumps(asdict(group), separators=(',',':')))
    result = guest('shell','am','start','-W','-n',CLIENT+'/.Join','--ez','incoming','true',
                   '--es','brand',brand)
    require('Status: ok' in result, 'adapter launch failed')
    await wire.wait_state(guest, 'serving')
    require(contents(guest,CLIENT,'route') == 'p2p_client_'+brand, 'missing P2P route')
    if native_session(brand):
        await wire.receive_native(guest, profile)
    else:
        await wire.receive(guest, work, profile)
    await asyncio.to_thread(wait_owner, 'complete')
    require(isolated(owner) and isolated(guest), 'unexpected external route')
    print(brand, '-> Mac: group verified, Wi-Fi Direct, TLS and SHA-256 matched', flush=True)
