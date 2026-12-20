# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual trial IPC, selection and service resolution with fake BLE.

Call only inside an isolated test with the sender's BleakClient and LAN
addresses replaced by the local fixture. The scanner never uses a radio.
"""
import asyncio
import json
import secrets
from types import SimpleNamespace
from unittest.mock import patch

import engine as eng
from union_probe import UNION_UUID, UnionProbe


LAYOUTS = {
    'Xiaomi': ('011e', 'ffff'), 'REDMI': ('011f', '2210'), 'POCO': ('011f', '0a0f'),
    'vivo': ('0214', '0000'), 'iQOO': ('0715', '0000'), 'JOVI': ('0316', '0000'),
    'HONOR': ('038c', '0000'),
}


def advertisement(brand):
    code, model = LAYOUTS[brand]
    if code in ('011e', '011f'):
        head, tail = b'\x12\xab' + bytes(4), bytes(8) + b'\x12\xab'
    else:
        head, tail = b'QTAxMD', b'ExQjJDM0Q0'
    return SimpleNamespace(service_uuids=[UNION_UUID], service_data={
        eng.bu(code): head, eng.bu(model): tail + b'Fixture'.ljust(16, b'\0') + b'\1'})


async def choose_sample(engine, selected, brand, sample, services, *, status_read=None, timeout=8):
    """Select the second of two identically named devices in a fresh trial."""
    other = 'HONOR' if brand != 'HONOR' else 'vivo'
    command = {'command': 'trial', 'session': secrets.token_hex(16)}
    messages = []
    ready = asyncio.Event()
    emit = eng.emit
    scan = UnionProbe.scan

    def observe(event, **data):
        emit(event, **data)
        if event == 'trial':
            messages.append(data)
            if data.get('choices') or data.get('finished'):
                ready.set()

    with (patch('union_probe.BleakScanner') as scanner,
          patch('union_probe.BleakClient') as client,
          patch.object(UnionProbe, 'scan', lambda probe: scan(probe, seconds=0)),
          patch.object(eng, 'emit', observe)):
        async def advertise():
            discover = scanner.call_args.kwargs['detection_callback']
            discover(SimpleNamespace(address='other'), advertisement(other))
            discover(selected, advertisement(brand))

        scanner.return_value.__aenter__.side_effect = advertise
        connection = client.return_value.__aenter__.return_value
        connection.services = services
        if status_read is not None:
            connection.read_gatt_char.return_value = json.dumps({
                'state': 0, 'mac': '12:34:56:78:90:ab', 'key': eng.Keys().public}).encode()
        await engine.command(dict(command, action='scan'))
        try:
            await asyncio.wait_for(ready.wait(), 2)
            client.assert_not_called()
            choices = messages[-1].get('choices', [])
            if [(c['brand'], c['name']) for c in choices] != [(other, 'Fixture'), (brand, 'Fixture')]:
                raise AssertionError('Unexpected trial candidates')
            # A caller cannot override the selected manufacturer's format.
            await engine.command(dict(command, action='select', send=True, id=choices[1]['id'],
                                      sample=sample, brand=other, mimeType='invalid'))
            await asyncio.wait_for(engine.trial.job, timeout)
        finally:
            if not engine.trial.job.done():
                engine.trial.job.cancel()
                await asyncio.gather(engine.trial.job, return_exceptions=True)
        client.assert_called_once_with(selected, timeout=10)
        if status_read is None:
            connection.read_gatt_char.assert_not_called()
        else:
            connection.read_gatt_char.assert_awaited_once_with(status_read)
        connection.write_gatt_char.assert_not_called()

    # The final UI dismissal repeats the last stage. It is not a second receipt.
    if (sum(bool(m.get('finished')) for m in messages) != 1 or not messages[-1].get('finished')
            or messages[-1]['code'] != messages[-2]['code'] or engine.trial.probe is not None
            or any(m['session'] != command['session'] for m in messages)):
        raise AssertionError('Unexpected trial lifecycle')
    codes = [m['code'] for m in messages[:-1]]
    if codes[:3] != ['union_scanning', 'union_choose', 'union_connecting']:
        raise AssertionError('Unexpected selection sequence')
    return codes
