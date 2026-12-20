# SPDX-License-Identifier: GPL-3.0-only
"""One native Union handoff via a user-selected external USB HCI adapter.

The two records use a third-party ID with encrypted MTA handoff. The encrypted
write is an untrusted proposal. Only the caller may decrypt it or decide to join.
"""
import asyncio
import base64
import contextlib
import json
import logging
import re
import secrets
from collections.abc import Callable
from uuid import UUID

from bumble import att, gatt, hci
from bumble.core import AdvertisingData
from bumble.device import Device
from bumble.transport.usb import open_usb_transport

from peer_metadata import UNION_UUID


def _advertisement(name):
    return _records(name, secrets.token_hex(7))


def _records(name, seed):
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        raise ValueError('invalid radio name')
    label = name.encode('utf-8')
    if len(label) > 15:
        label = label[:15].decode('utf-8', 'ignore').encode('utf-8') + b'\t'
    if not re.fullmatch('[0-9a-f]{14}', seed):
        raise ValueError('invalid fixture seed')
    tag = (seed + seed[:2]).encode('ascii')
    # Brand ff, flags 02. Both phones use bit 1 to decide whether to
    # encrypt the 9953 write. Do not request 5 GHz for this test.
    primary = AdvertisingData([
        (0x01, b'\x06'), (0x07, UUID(UNION_UUID).bytes[::-1]),
        (0x16, b'\xff\x02' + tag[:6]),
    ])
    reply = AdvertisingData([
        (0x16, b'\xff\xff' + tag[6:] + label.ljust(16, b'\0') + b'\x01'),
    ])
    return bytes(primary), bytes(reply)


def _object(data):
    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError
        return fields

    try:
        if isinstance(data, bytes) and 0 < len(data) <= 512:
            obj = json.loads(data.decode('utf-8'), object_pairs_hook=unique)
            if isinstance(obj, dict):
                return obj
    except (ValueError, RecursionError):
        pass
    return {}


def _size(value):
    try:
        return len(base64.b64decode(value, validate=True))
    except (ValueError, TypeError):
        return 0


class _Handoff:
    def __init__(self, status):
        # Only ephemeral public fields may be read by an unpaired central.
        fields = _object(status)
        if (set(fields) != {'key', 'mac', 'state'} or type(fields['state']) is not int
                or fields['state'] != 0 or _size(fields['key']) != 91
                or not isinstance(fields['mac'], str)
                or not re.fullmatch(r'02(:[0-9a-fA-F]{2}){5}', fields['mac'])):
            raise ValueError('invalid public status')
        self.status = status
        self.central = None
        self.read_started = asyncio.Event()
        self.finished = asyncio.Event()
        self.offer = None
        self.deadline = None

    def read(self, central):
        # ATT Read Blob can read the same value several times at a small MTU.
        if self.finished.is_set() or central is None:
            raise att.ATT_Error(att.ATT_READ_NOT_PERMITTED_ERROR)
        if self.central is None:
            self.central = central
            self.deadline = asyncio.get_running_loop().time() + 20
            self.read_started.set()
        if central is not self.central:
            raise att.ATT_Error(att.ATT_INSUFFICIENT_AUTHORIZATION_ERROR)
        return self.status

    def write(self, central, value):
        if (self.finished.is_set() or self.central is None or central is not self.central
                or asyncio.get_running_loop().time() >= self.deadline):
            raise att.ATT_Error(att.ATT_WRITE_NOT_PERMITTED_ERROR)
        # Check framing here. Exchange.consume validates the actual group.
        fields = _object(value)
        if (not {'id', 'port'} <= fields.keys() or _size(fields.get('key')) != 91
                or _size(fields.get('mac')) != 17 or not 9 <= _size(fields.get('ssid')) <= 32
                or not 8 <= _size(fields.get('psk')) <= 63):
            raise att.ATT_Error(att.ATT_UNLIKELY_ERROR_ERROR)
        self.offer = value
        self.finished.set()

    def service(self):
        # Bumble 0.0.236 doesn't check simple read/write permissions for every ATT opcode.
        def deny_write(*_):
            raise att.ATT_Error(att.ATT_WRITE_NOT_PERMITTED_ERROR)

        def deny_read(*_):
            raise att.ATT_Error(att.ATT_READ_NOT_PERMITTED_ERROR)

        char = gatt.Characteristic
        return gatt.Service('9955', [
            char('9954', char.Properties.READ, char.Permissions.READABLE,
                 gatt.CharacteristicValue(read=self.read, write=deny_write)),
            char('9953', char.Properties.WRITE, char.Permissions.WRITEABLE,
                 gatt.CharacteristicValue(read=deny_read, write=self.write)),
        ])


async def _serve(device, handoff, records, on_stage):
    def disconnected(*_):
        handoff.finished.set()
        handoff.read_started.set()

    device.on('connection', lambda peer: peer.once('disconnection', disconnected))
    device.gatt_server.max_mtu = 517
    device.add_service(handoff.service())
    try:
        async with asyncio.timeout(10):
            await device.power_on()
            await device.start_advertising(advertising_data=records[0], scan_response_data=records[1],
                                           advertising_interval_min=50, advertising_interval_max=100)
        on_stage('advertising')
        await asyncio.wait_for(handoff.read_started.wait(), 45)
        if handoff.central is None:
            raise ConnectionError('radio disconnected')
        on_stage('read')
        async with asyncio.timeout_at(handoff.deadline):
            await handoff.finished.wait()
        if handoff.offer is None:
            raise ConnectionError('radio disconnected')
        on_stage('write')
        # Allow the ATT write/execute response to leave the controller.
        await asyncio.sleep(0.25)
        return handoff.offer
    finally:
        handoff.finished.set()
        try:
            async with asyncio.timeout(3):
                await device.stop_advertising()
                for connection in list(device.connections.values()):
                    await connection.disconnect()
        finally:
            async with asyncio.timeout(2):
                await device.power_off()


@contextlib.contextmanager
def _quiet_radio():
    # Keep Bumble's low-level packet and device traces out of Lab logs.
    logger = logging.getLogger('bumble')
    previous = logger.propagate
    handler = logging.NullHandler()
    logger.addHandler(handler)
    logger.propagate = False
    try:
        yield
    finally:
        logger.propagate = previous
        logger.removeHandler(handler)


async def exchange(transport: str, name: str, status: bytes, on_stage: Callable[[str], None]) -> bytes:
    """Use only usb:VID:PID. Never enumerate by index, force an interface or use CoreBluetooth."""
    if (not isinstance(transport, str) or not re.fullmatch('usb:[a-fA-F0-9]{4}:[a-fA-F0-9]{4}', transport)
            or transport[4:8].lower() == '05ac'):
        raise ValueError('external USB HCI adapter required')
    handoff = _Handoff(status)
    records = _advertisement(name)
    # Open USB directly, without the generic transport's environment-driven snooper.
    with _quiet_radio():
        try:
            async with await open_usb_transport(transport[4:]) as radio:
                device = Device.with_hci(name, hci.Address.generate_static_address(), radio.source, radio.sink)
                return await _serve(device, handoff, records, on_stage)
        except TimeoutError:
            raise TimeoutError('radio timeout') from None
        except Exception:
            raise RuntimeError('radio exchange failed') from None
