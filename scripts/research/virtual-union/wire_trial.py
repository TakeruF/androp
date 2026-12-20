# SPDX-License-Identifier: GPL-3.0-only
"""Loopback integration test. Called only from oem.py after guest and APK checks."""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import re
import ssl
import struct
import sys
from types import SimpleNamespace
from unittest.mock import patch
import uuid
import zipfile
from stream_unzip import TruncatedDataError

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'Sources'))
import android_files
import engine as eng
from transfer_trial import DATA, DIGEST, NAME, TransferTrial
from trial_samples import samples

PACKAGE = 'local.androp.wire'
HOST = '127.0.0.1'
REVERSE = 'tcp:38626'
BRANDS = {'xiaomi': 'Xiaomi', 'vivo': 'vivo', 'honor': 'HONOR'}
TYPES = {'anDrop.pdf': 'application/pdf', 'anDrop.jpg': 'image/jpeg', 'anDrop.png': 'image/png'}
CARDS = {'pdf': 'application/pdf', 'photo': 'image/jpeg', 'images': 'image/*',
         'mixed': 'file/*', 'pdf_first': 'file/*'}


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


async def wait_state(guest, target):
    for _ in range(85):
        state = await asyncio.to_thread(guest, 'exec-out', 'run-as', PACKAGE, 'cat',
                                        'files/state', allow_error=True)
        if state == target:
            return
        if re.fullmatch('failed_[a-zA-Z0-9_]{1,120}', state):
            raise RuntimeError(state)
        await asyncio.sleep(.35)
    raise TimeoutError('guest did not reach ' + target)


def verify_media(report, profile, sample, task, stages):
    """Compare only values actually read back after MediaStore publication."""
    files = [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
              'mimeType': TYPES[name]} for name, data in samples(sample)]
    preview = ''
    if sample in ('photo', 'images') or (profile == 'vivo' and sample == 'mixed'):
        preview = 'image/png' if profile == 'xiaomi' else 'image/jpeg'
    require(report == dict(task=task, profile=profile, sample=sample, files=files, preview=preview,
                           rollbacks=2 if sample == 'pdf_first' else 0),
            'Android MediaStore verification mismatch')
    expected = ['union_lan_offered', 'union_lan_transferring', 'union_lan_confirming', 'union_lan_complete']
    if preview:
        expected.insert(1, 'union_lan_thumbnail')
    require([event for event in stages if event in expected or event == 'union_lan_thumbnail'] == expected,
            'unexpected media stages')
    return len(files), bool(preview)


async def send(guest, profile, *, handoff=None, sample=None):
    if sample is not None:
        require(profile in BRANDS and sample in CARDS and handoff is None, 'invalid media trial')
    decline = profile == 'decline'
    guest('shell', 'am', 'force-stop', PACKAGE)
    guest('shell', 'run-as', PACKAGE, 'rm', '-f', 'files/state', 'files/verified.json')
    keys = eng.Keys()
    engine = eng.Engine()
    task_id = None
    device = SimpleNamespace(address='00000000-0000-0000-0000-000000000001')
    steps, downloads, errors, connections = [], [], [], []
    pin = None
    linked = False
    load_cert = ssl.SSLContext.load_cert_chain

    def remember_cert(context, certfile, *args, **kwargs):
        nonlocal pin
        load_cert(context, certfile, *args, **kwargs)
        pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(Path(certfile).read_text())).hexdigest()

    def event(kind, **fields):
        if kind == 'trial' and not fields.get('finished'):
            steps.append(fields['code'])
        if fields.get('detail', '').startswith('Download request:'):
            downloads.append(fields['detail'])
        if fields.get('detail') == 'send_failed':
            errors.append(fields['error_type'])

    class LocalGatt:
        # Only a test adapter to reach the real Union LAN sender. No BLE hardware.
        services = [SimpleNamespace(uuid=eng.bu('9999'), characteristics=[
            SimpleNamespace(uuid=eng.bu(short), properties=[prop]) for short, prop in
            [('9896', 'write'), ('9897', 'read'), ('9898', 'notify')]])]
        is_connected = False

        def __init__(self, selected, *args, **kwargs):
            require(selected is device, 'unexpected LAN destination')
            connections.append(selected)

        async def connect(self):
            self.is_connected = True

        async def disconnect(self):
            self.is_connected = False

        async def read_gatt_char(self, char):
            return json.dumps({'state': 0, 'key': keys.public}).encode()

        async def start_notify(self, char, callback):
            self.notify = callback

        async def write_gatt_char(self, char, data, **kwargs):
            nonlocal linked, task_id
            if data == b'cancel':
                return
            p = json.loads(data)
            if 'key' in p:
                keys.derive(p['key'])
                if sample is not None:
                    task_id, = engine.outgoing
                    require(keys.decrypt(p['type']) == CARDS[sample]
                            and keys.decrypt(p['number']) == str(len(samples(sample))), 'wrong BLE card')
                response = {'wlan': 'wlan', 'ip': keys.encrypt('192.168.49.1')}
            else:
                require(keys.decrypt(p['ip']) == HOST and pin and not linked, 'bad local endpoint')
                port = int(keys.decrypt(p['port']))
                await asyncio.to_thread(guest, 'reverse', '--no-rebind', REVERSE, 'tcp:' + str(port))
                linked = True
                if handoff is not None:
                    await handoff(pin)
                else:
                    extras = ['--es', 'sample', sample] if sample else []
                    start = await asyncio.to_thread(guest, 'shell', 'am', 'start', '-W', '-n', PACKAGE+'/.Link',
                                                    '--es', 'pin', pin, '--es', 'profile', profile, *extras)
                    require('Status: ok' in start, 'transport did not start')
                response = {'wlan': 'wlan', 'wlan_accept': True, 'ip': keys.encrypt(HOST)}
            self.notify(None, json.dumps(response).encode())

    async def transmit():
        engine.name = 'Local Mac'
        if sample:
            from selection import choose_sample
            observed = await choose_sample(engine, device, BRANDS[profile], sample,
                                           LocalGatt.services, timeout=45)
            require(steps == observed and steps[:3] == ['union_scanning', 'union_choose', 'union_connecting']
                    and not engine.devices and not engine.peers, 'unexpected selection state')
        else:
            await TransferTrial(engine, event).native_send(device)
        expected = 'union_lan_declined' if decline else 'union_lan_complete'
        require(connections == [device] and linked and steps and steps[-1] == expected and 'union_lan_offered' in steps
                and not engine.busy, 'unexpected sender result')
        require(len(downloads) == int(not decline), 'unexpected download count')

    try:
        with patch.object(eng, 'BleakClient', LocalGatt), patch.object(eng, 'emit', event), \
             patch.object(eng, 'lan_addresses', return_value=[HOST]), \
             patch.object(eng, 'private_ipv4', side_effect=lambda ip: ip == HOST), \
             patch.object(ssl.SSLContext, 'load_cert_chain', remember_cert):
            target = 'media_complete' if sample else 'declined' if decline else 'serving'
            tasks = [asyncio.create_task(transmit()), asyncio.create_task(wait_state(guest, target))]
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), 50)
            except BaseException:
                print('sender stages:', steps, 'errors:', errors, 'GETs:', len(downloads), flush=True)
                raise
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if linked:
            guest('reverse', '--remove', REVERSE)
    if sample:
        raw = guest('exec-out', 'run-as', PACKAGE, 'cat', 'files/verified.json')
        result = verify_media(json.loads(raw), profile, sample, task_id, steps)
        print(profile, sample, 'selected, SHA-256 + MediaStore + cleanup:', result[0],
              'preview:', result[1], 'status ACK', flush=True)
        return result
    if decline:
        print('Decline: 3 offer checks, type 3 acknowledged, no GET or file', flush=True)
    else:
        saved = guest('exec-out', 'run-as', PACKAGE, 'cat', 'files/' + NAME)
        require(saved.encode() == DATA, 'Android fixture mismatch')
        print('Mac -> Android: 3 offer checks, HONOR + vivo ZIP, fixture saved, status ACK', flush=True)


async def baseline(raw, work):
    """Replay the exact same bytes with the unchanged normal ZIP receiver."""
    folder = work/'baseline'
    folder.mkdir()
    saved = []

    async def chunks():
        yield raw

    try:
        await android_files.receive_archive(chunks(), folder/'incoming.zip', folder, 1,
                                            len(DATA), lambda *_: None, saved)
    except TruncatedDataError as exc:
        require(len(saved) == 1 and (folder/NAME).read_bytes() == DATA, 'baseline publication changed')
        print('Normal ZIP reader rejected', len(raw), 'bytes:', type(exc).__name__,
              'published:', len(saved), flush=True)
    else:
        raise RuntimeError('unexpected normal ZIP success')


async def receive(guest, work, profile):
    folder = work/profile
    vivo = profile.startswith('vivo')
    folder.mkdir()
    engine = eng.Engine()
    engine.name = 'Local Mac'
    engine.destination = str(folder)
    session = {'id': uuid.uuid4().hex, 'direction': 'receive', 'central': str(uuid.uuid4()).upper(),
               'count': 1, 'peer': 'Lab', 'local_address': HOST}
    engine.session = session
    raw = bytearray()
    approvals, completed, errors = [], [], []

    def event(kind, **fields):
        if kind == 'transfer' and fields.get('state') == 'request':
            approved = (fields['name'], fields['count'], fields['total']) == (NAME, 1, len(DATA))
            approvals.append(approved)
            engine.decisions[session['id']].set_result(approved)
        if kind == 'transfer' and fields.get('state') == 'complete':
            completed.extend(fields['files'])
        if fields.get('error_type'):
            errors.append((fields.get('phase'), fields['error_type']))

    reader = 'receive_vivo_union_archive' if vivo else 'receive_archive'
    original = getattr(eng, reader)

    async def observe_reader(chunks, *args, **kwargs):
        # Capture these same bytes for the control, without changing any decoder inputs.
        async def observed():
            async for chunk in chunks:
                require(len(raw) + len(chunk) <= 4096, 'oversize fixture')
                raw.extend(chunk)
                yield chunk
        require(approvals == [True], 'unapproved download')
        return await original(observed(), *args, **kwargs)

    port = guest('forward', '--no-rebind', 'tcp:0', 'tcp:38627')
    require(port.isdigit() and 0 < int(port) < 65536, 'invalid forward')
    try:
        with patch.object(eng, 'emit', event), patch.object(eng, reader, observe_reader):
            await asyncio.wait_for(engine.receive(session, HOST, int(port), None, union=True,
                                                  vivo_union=vivo, honor_union=profile == 'honor'), 45)
        print(profile, 'Mac receive:', session.get('state'), 'bytes:', len(raw), 'errors:', errors, flush=True)
        if vivo:
            expected_label, expected_extra = {
                'vivo': (NAME, b''),
                'vivo_file': ('/storage/emulated/0/Download/' + NAME, b'1700000000000'),
                'vivo_uri': ('content://media/external/file/42', b''),
            }[profile]
            namesize, extra = struct.unpack_from('<HH', raw, 26)
            require(raw[30:30+namesize] == expected_label.encode(), 'vivo entry label changed')
            require(raw[30+namesize:30+namesize+extra] == expected_extra,
                    'unexpected vivo extra length ' + str(extra))
            require(raw[30+namesize+extra:] == DATA, 'unexpected vivo stream shape')
        require(session.get('state') == 'complete' and len(completed) == 1 and not engine.busy,
                'return did not complete')
        require(completed[0]['sha256'] == DIGEST and (folder/NAME).read_bytes() == DATA, 'bad return')
        await wait_state(guest, 'complete')
    finally:
        guest('forward', '--remove', 'tcp:' + port)
    if profile == 'vivo':
        await baseline(bytes(raw), work)
    elif not vivo:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entry, = archive.infolist()
            name = '0/' + NAME if profile == 'xiaomi' else NAME
            require(entry.compress_type == zipfile.ZIP_DEFLATED and archive.read(name) == DATA,
                    'unexpected Android ZIP')
    writer = 'vivo writer' if vivo else 'Android standard ZIP replay'
    print('Android -> Mac:', writer, 'approved, status ACK, saved SHA-256 matches', flush=True)


async def receive_native(guest, profile):
    # Fresh Android return session. No CoreBluetooth or real Wi-Fi association.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'native-union'))
    try:
        import native_receive
    finally:
        sys.path.pop(0)
    port = guest('forward', '--no-rebind', 'tcp:0', 'tcp:38627')
    require(port.isdigit() and 0 < int(port) < 65536, 'invalid forward')
    try:
        stages = []
        await native_receive.receive(HOST, int(port), HOST, 'vivo' if profile.startswith('vivo') else 'HONOR',
                                     stages.append)
        require(stages == ['connected', 'request', 'verified', 'ack'], 'native receive incomplete')
        await wait_state(guest, 'complete')
        print(profile, 'Native Lab: SHA-256 and final status ACK matched', flush=True)
    finally:
        guest('forward', '--remove', 'tcp:' + port)


async def main(guest, work):
    media = os.environ.get('WIRE_MEDIA', '0')
    require(media in ('0', '1', 'only'), 'WIRE_MEDIA must be 0, 1 or only')
    if media == 'only':
        await check_media(guest)
        return
    await send(guest, 'decline')
    for profile in ('oppo_union', 'vivo', 'xiaomi', 'honor', 'vivo_file', 'vivo_uri'):
        await send(guest, profile)
        await receive(guest, work, profile)
    for profile in ('vivo', 'honor', 'vivo_file', 'vivo_uri'):
        await send(guest, profile)
        await receive_native(guest, profile)
    if media == '1':
        await check_media(guest)


async def check_media(guest):
    results = []
    for profile in BRANDS:
        for sample in CARDS:
            print('Testing media', profile, sample, flush=True)
            results.append(await send(guest, profile, sample=sample))
    require((len(results), sum(n for n, _ in results), sum(p for _, p in results)) == (15, 24, 7),
            'incomplete media run')
    print('Android media: 15 offers, 24 files reopened and removed, 7 previews decoded, 6 rollbacks', flush=True)


def run(guest, work):
    asyncio.run(main(guest, work))
