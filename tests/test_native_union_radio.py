# SPDX-License-Identifier: GPL-3.0-only
"""Only in-memory Bumble controllers. Never open USB or use macOS Bluetooth."""
import asyncio
import base64
import contextlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'scripts/research/native-union')]
from peer_metadata import UNION_UUID, union_metadata

HAVE_BUMBLE = importlib.util.find_spec('bumble') and importlib.util.find_spec('usb1')
if HAVE_BUMBLE:
    from bumble import att, hci
    from bumble.controller import Controller
    from bumble.device import Device, Peer
    from bumble.link import LocalLink
    from bumble.transport.common import AsyncPipeSink, Transport
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    import bumble_radio as radio


def _encoded(raw):
    return base64.b64encode(raw).decode('ascii')


def _fixture():
    def public(key):
        return _encoded(key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo))

    receiver = ec.generate_private_key(ec.SECP256R1())
    sender = ec.generate_private_key(ec.SECP256R1())
    secret = sender.exchange(ec.ECDH(), receiver.public_key())

    def field(raw):
        return _encoded(Cipher(algorithms.AES(secret), modes.CTR(b'0102030405060708')).encryptor().update(raw))

    status = dict(state=0, key=public(receiver), mac='02:00:00:00:00:42')
    offer = dict(id='5678', port=39521, freq=2412, key=public(sender),
                 mac=field(b'02:00:00:00:00:43'), ssid=field(b'DIRECT-AB-Fixture'), psk=field(b'lab-only-data'))
    return json.dumps(status).encode(), json.dumps(offer).encode()


@unittest.skipUnless(HAVE_BUMBLE, 'requires the isolated Bumble lab environment')
class NativeUnionRadio(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.status, self.offer = _fixture()
        self.stages = []
        self.advertising = asyncio.Event()

    def stage(self, name):
        self.stages.append(name)
        if name == 'advertising':
            self.advertising.set()

    def check_records(self, primary, reply, label):
        self.assertEqual(len(primary), 31)
        self.assertEqual(len(reply), 31)
        self.assertEqual(primary[:5], b'\x02\x01\x06\x11\x07')
        self.assertEqual(UUID(bytes=primary[5:21][::-1]), UUID(UNION_UUID))
        self.assertEqual(primary[21:25], b'\x09\x16\xff\x02')
        self.assertEqual(reply[:4], b'\x1e\x16\xff\xff')
        self.assertRegex(primary[25:] + reply[4:14], rb'^[0-9a-f]{16}$')
        self.assertEqual(reply[12:14], primary[25:27])
        self.assertEqual(reply[14:30].rstrip(b'\0').decode(), label)
        self.assertEqual(reply[30], 1)
        fields = {f'0000{int.from_bytes(record[2:4], "little"):04x}-0000-1000-8000-00805f9b34fb': record[4:]
                  for record in (primary[21:], reply)}
        self.assertEqual(union_metadata([UNION_UUID], fields), ('full', None))

    def test_name_and_brand(self):
        primary, reply = radio._records('anDrop-ABCD', '1234567890abcd')
        self.check_records(primary, reply, 'anDrop-ABCD')
        self.assertEqual(primary[25:], b'123456')
        self.assertEqual(reply[4:], b'7890abcd12anDrop-ABCD' + bytes(5) + b'\x01')
        self.check_records(*radio._advertisement('anDrop'), 'anDrop')
        self.check_records(*radio._advertisement('あ' * 6), 'あ' * 5 + '\t')
        self.check_records(*radio._advertisement('12345678901234中'), '12345678901234\t')
        for bad in ('', '  ', 'lab\v', '\tname', None):
            with self.assertRaises(ValueError):
                radio._advertisement(bad)

    async def test_transport_and_public_status_checked_before_usb(self):
        with patch.object(radio, 'open_usb_transport', new_callable=AsyncMock) as opener:
            for candidate in ('usb:0', 'usb:05AC:1000', 'usb:1111:2222!', 'usb:1111:2222#2',
                              'usb:[driver=rtk]0', 'usb:0001:0002\n', 'tcp:localhost:9999', '', None):
                with self.assertRaises(ValueError):
                    await radio.exchange(candidate, 'Lab', self.status, self.stage)
            for status in (self.offer, self.status+b'\0', b'{}', b'x'*513,
                           self.status.replace(b'{', b'{"psk":"private",'),
                           self.status.replace(b'{', b'{"state":0,')):
                with self.assertRaises(ValueError):
                    await radio.exchange('usb:1111:2222', 'Lab', status, self.stage)
            opener.assert_not_awaited()
            opener.side_effect = OSError('private identifiers')
            with self.assertRaisesRegex(RuntimeError, '^radio exchange failed$'):
                await radio.exchange('usb:1111:2222', 'Lab', self.status, self.stage)
            self.assertEqual(self.stages, [])

    async def test_same_connection_once_only(self):
        first, other = object(), object()
        incoming = radio._Handoff(self.status)
        with self.assertRaises(att.ATT_Error):
            incoming.write(first, self.offer)
        self.assertEqual(incoming.read(first), self.status)
        deadline = incoming.deadline
        self.assertGreater(deadline - asyncio.get_running_loop().time(), 19)
        self.assertEqual(incoming.read(first), self.status)
        self.assertEqual(incoming.deadline, deadline)
        with self.assertRaises(att.ATT_Error):
            incoming.read(other)
        with self.assertRaises(att.ATT_Error):
            incoming.write(other, self.offer)
        for invalid in (b'', b'x'*513, self.offer.replace(b'{', b'{"id":1,'),
                        json.dumps(dict(json.loads(self.offer), mac='02:00:00:00:00:43')).encode()):
            with self.assertRaises(att.ATT_Error):
                incoming.write(first, invalid)
        self.assertIsNone(incoming.offer)
        incoming.write(first, self.offer)
        self.assertEqual(incoming.offer, self.offer)
        with self.assertRaises(att.ATT_Error):
            incoming.write(first, self.offer)
        expired = radio._Handoff(self.status)
        expired.read(first)
        expired.deadline = asyncio.get_running_loop().time() - 1
        with self.assertRaises(att.ATT_Error):
            expired.write(first, self.offer)

    @contextlib.asynccontextmanager
    async def loopback(self, extended_hci=False):
        link = LocalLink()
        receiver = Controller('receiver', link=link, public_address='11:22:33:44:55:66')
        if not extended_hci:
            receiver.le_features &= ~hci.LeFeatureMask.LE_EXTENDED_ADVERTISING
        sender = Controller('sender', link=link, public_address='22:33:44:55:66:77')
        device = Device.with_hci('sender', hci.Address.generate_static_address(), sender, AsyncPipeSink(sender))
        await device.power_on()
        transport = Transport(receiver, AsyncPipeSink(receiver))
        transport.close = AsyncMock()
        with patch.object(radio, 'open_usb_transport', return_value=transport) as opener:
            task = asyncio.create_task(radio.exchange('usb:1111:2222', 'Lab', self.status, self.stage))
            try:
                await asyncio.wait_for(self.advertising.wait(), 3)
                opener.assert_awaited_once_with('1111:2222')
                # LocalLink 0.0.236 repeats primary data in the scan report. Check
                # the actual two HCI controller buffers before connecting over BLE.
                if extended_hci:
                    adv, = receiver.advertising_sets.values()
                    primary = bytes(adv.data)
                else:
                    adv = receiver.le_legacy_advertiser
                    primary = adv.advertising_data
                self.assertTrue(adv.enabled)
                self.check_records(primary, bytes(adv.scan_response_data), 'Lab')
                yield device, adv.address, task
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await device.power_off()
                transport.close.assert_awaited_once_with()
                self.assertFalse(receiver.le_legacy_advertiser.enabled)
                self.assertFalse(any(item.enabled for item in receiver.advertising_sets.values()))
                self.assertFalse(receiver.le_connections)

    async def test_virtual_controller_exchange(self):
        for mtu in (23, 64, 517):
            with self.subTest(mtu=mtu):
                self.stages.clear()
                self.advertising.clear()
                async with asyncio.timeout(8), self.loopback(extended_hci=mtu == 517) as (phone, address, task):
                    peer = Peer(await phone.connect(address, timeout=2))
                    self.assertEqual(await peer.request_mtu(mtu), mtu)
                    service, = await peer.discover_service('9955')
                    chars = await peer.discover_characteristics(['9954','9953'], service)
                    read = next(c for c in chars if c.uuid.to_hex_str() == '9954')
                    write = next(c for c in chars if c.uuid.to_hex_str() == '9953')
                    with self.assertRaises(att.ATT_Error):
                        await write.write_value(self.offer, with_response=True)
                    with self.assertRaises(att.ATT_Error):
                        await write.read_value()
                    self.assertEqual(await read.read_value(), self.status)
                    await write.write_value(self.offer, with_response=True)
                    self.assertEqual(await task, self.offer)
                    self.assertEqual(self.stages, ['advertising','read','write'])

    async def test_disconnect_without_offer(self):
        async with asyncio.timeout(6), self.loopback() as (phone, address, task):
            connection = await phone.connect(address, timeout=2)
            await connection.disconnect()
            with self.assertRaisesRegex(RuntimeError, '^radio exchange failed$'):
                await task
            self.assertEqual(self.stages, ['advertising'])

    async def test_cancel_stops_radio(self):
        async with self.loopback() as (_, _, task):
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.stages, ['advertising'])
