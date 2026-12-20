# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HwNearby advertisements and one solicited GATT exchange. No radio."""
import asyncio
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_gatt import connected, profile
from test_huawei_ccmp import HELLO
import huawei_nearby_probe as hw
from honor_ble import _checksum, encode_number
from engine import Engine

PRIMARY = bytes.fromhex('0e5080 010001 000000 06') + b'abcdef'
NAME = bytes.fromhex('0f65') + b'Phone'
HASH = bytes.fromhex('1ef4') + b'K' * 20
DEVICE = SimpleNamespace(address='private-device')


def report(primary=PRIMARY, response=NAME, connectable=True, device=DEVICE):
    return device, SimpleNamespace(
        service_data={hw._FE35: primary}, manufacturer_data={0x027d: response},
        platform_data=(None, {'kCBAdvDataIsConnectable': connectable}, -55))


def envelope(size=40):
    head = bytes.fromhex('7f80818a8188') + bytes(range(8)) + encode_number(size) + b'X' * size
    return head + _checksum(head)


async def nearby_host_trace(*, valid):
    """Run the beta trial through engine IPC for replay in the Swift host."""
    client = connected(profile())
    client.connect, client.disconnect = AsyncMock(), AsyncMock()
    client.start_notify, client.stop_notify = AsyncMock(), AsyncMock()
    events = []
    async def send(char, chunk, *, response):
        if len(chunk) == 7:
            source, callback = client.start_notify.call_args.args
            packet = envelope()
            if not valid:
                packet = packet[:-1] + bytes([packet[-1] ^ 1])
            for start in range(0, len(packet), 20):
                callback(source, packet[start:start+20])
    client.write_gatt_char = AsyncMock(side_effect=send)
    session = 'ab' * 16
    engine = Engine()
    def capture(event, **fields):
        events.append(dict(event=event, **fields))
    async def action(name, **fields):
        await engine.command(dict(command='trial', session=session, action=name, **fields))
    with patch('engine.emit', side_effect=capture), patch.object(hw, '_SETTLE', 0), \
            patch.object(sys, '_androp_vendor_beta', True, create=True), \
            patch.object(hw, 'BleakClient', return_value=client), patch.object(hw, 'BleakScanner') as scanner:
        async def deliver():
            callback = scanner.call_args.kwargs['detection_callback']
            callback(*report())
            callback(*report(HASH, None))
        scanner.return_value.__aenter__.side_effect = deliver
        await action('nearby')
        async with asyncio.timeout(2):
            while not engine.trial.job.done() and engine.trial.last != 'nearby_choose':
                await asyncio.sleep(0)
            choice, = events[-1]['choices']
            await action('nearby_select', id=choice['id'], opening=True)
            await engine.trial.job
        client.disconnect.assert_awaited_once()
        return events


class NearbyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.probe = hw.NearbyProbe()
        self.stages = []
        self.client = connected(profile())
        self.client.connect = AsyncMock()
        self.client.disconnect = AsyncMock()
        self.client.stop_notify = AsyncMock()
        self.client.start_notify = AsyncMock()
        self.client.write_gatt_char = AsyncMock()
        self.create = self.enterContext(patch.object(hw, 'BleakClient', return_value=self.client))
        self.enterContext(patch.object(hw, '_REPLY_SECONDS', 0.01))
        self.scanner = self.enterContext(patch.object(hw, 'BleakScanner'))
        self.reports = [report(), report(HASH, None)]

        async def deliver():
            for device, ad in self.reports:
                self.scanner.call_args.kwargs['detection_callback'](device, ad)
        self.scanner.return_value.__aenter__.side_effect = deliver

    async def scan(self, *reports):
        if reports:
            self.reports = reports
        return await self.probe.scan(seconds=0)

    async def choose(self, *, opening=True):
        choice, = await self.scan()
        return await self.probe.check(choice['id'], self.stages.append, opening=opening)

    def test_name_uses_only_bt_name_and_rejects_broken_tlvs(self):
        self.assertEqual(hw.advertised_name(b'\x0f\x43joe\x66' + '华为'.encode()), '华为')
        for value in (None, b'', b'\x0f\x42hi', NAME[1:], NAME[:-1], NAME+b'\x61x',
                      b'\x0f\x61\xff', b'\x0f\x63\xe2\x80\xae', b'\x0f\x62  ', b'\x0f\x61\0',
                      b'\x0f\x7a'+b'x'*26, NAME+b'\x00', NAME+b'\xe1x'):
            self.assertIsNone(hw.advertised_name(value))

    def test_reply_framing_including_split_length_and_trailing_data(self):
        self.assertEqual(hw.opening_frame(b'001122334455'), HELLO)
        for size in (40, 145, 256):
            data = envelope(size)
            for cut in range(1, len(data)):
                parser = hw.FirstReply()
                self.assertFalse(parser.feed(data[:cut]))
                self.assertTrue(parser.feed(bytearray(data[cut:])))
                with self.assertRaises(hw.CcmpError):
                    parser.feed(data)
        for packet in (b'', None, HELLO, b'?'*513, envelope()+b'0', envelope(0), envelope(500),
                       envelope()[:14]+b'\0\0', envelope()[:-2]+b'00'):
            parser = hw.FirstReply()
            with self.assertRaises(hw.CcmpError):
                parser.feed(packet)
            with self.assertRaises(hw.CcmpError):
                parser.feed(envelope())

    async def test_unambiguous_recent_pair_required(self):
        other = SimpleNamespace(address='second')
        for reports, reason in [
                ([report(None, None)], 'nearby_none'),
                ([report(None, NAME)], 'nearby_incomplete'),
                ([report(PRIMARY, None), report(None, NAME, device=other)], 'nearby_no_name'),
                ([report(), report(response=b'\x0f\x65phone', device=other)], 'nearby_duplicate'),
                ([report(), report(PRIMARY[:-1]+b'x')], 'nearby_changed'),
                ([report(), report(response=b'\x0f\x65Other')], 'nearby_changed'),
                ([report(connectable=False)], 'nearby_not_connectable'),
                ([report(PRIMARY[:2]+b'\xc0'+PRIMARY[3:])], 'nearby_not_connectable'),
                ([report(device=SimpleNamespace(address=str(i))) for i in range(65)], 'nearby_overflow')]:
            self.assertEqual(await self.scan(*reports), [])
            self.assertEqual(self.probe.empty_reason, reason)
        self.create.assert_not_called()

    async def test_short_sender_burst_ends_scan_early_but_late_conflict_still_blocks(self):
        with patch.object(hw, '_SETTLE', 0.01):
            choice, = await asyncio.wait_for(self.probe.scan(seconds=20), 1)
            self.assertEqual(choice['opening'], 'yes')
            async def conflict():
                callback = self.scanner.call_args.kwargs['detection_callback']
                for device, info in self.reports:
                    callback(device, info)
                asyncio.get_running_loop().call_soon(callback, *report(device=SimpleNamespace(address='other')))
            self.scanner.return_value.__aenter__.side_effect = conflict
            self.assertEqual(await asyncio.wait_for(self.probe.scan(seconds=20), 1), [])
            self.assertEqual(self.probe.empty_reason, 'nearby_duplicate')
        self.create.assert_not_called()

    async def test_receiver_alone_does_not_shorten_sender_scan(self):
        receiver = PRIMARY[:3] + bytes.fromhex('000000 010001') + PRIMARY[9:]
        self.reports = [report(receiver), report(HASH, None)]
        with patch.object(hw, '_SETTLE', 0):
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(self.probe.scan(seconds=20), 0.03)
        self.create.assert_not_called()

    async def test_companion_age_and_no_reuse_after_split_advertisements(self):
        row = hw._Observation(DEVICE, pair_at=9, hash_at=1)
        self.assertTrue(row.has_companion(9))
        row.hash_at = 0.99
        self.assertFalse(row.has_companion(9))
        row.hash_at = 9
        self.assertFalse(row.has_companion(16))
        row.add(PRIMARY, True, 15.9)
        row.add(NAME, True, 16)
        self.assertFalse(row.has_companion(16))
        self.assertEqual(row.reason(23), 'nearby_expired')
        row.add(PRIMARY, True, 23)
        self.assertEqual(row.reason(23), 'nearby_no_name')

    async def test_incomplete_advertisements_cannot_trigger_opening(self):
        for reports, outcome in [
                ([report(), report(HASH, None, device=SimpleNamespace(address='other'))], 'nearby_incomplete'),
                ([report(), report(b'\x1f\xf0'+b'F'*16, None)], 'nearby_incomplete'),
                ([report(PRIMARY, None), report(None, NAME), report(HASH, None)], 'nearby_incomplete'),
                ([report(b'\x0e\x30'+PRIMARY[2:]), report(HASH, None)], 'nearby_other_version')]:
            choice, = await self.scan(*reports)
            self.assertEqual(choice['opening'], 'no')
            self.assertEqual(await self.probe.check(choice['id'], self.stages.append, opening=True), outcome)
        self.create.assert_not_called()

    async def test_no_writes_without_explicit_selection_and_opening(self):
        choice, = await self.scan()
        self.assertEqual(choice['opening'], 'yes')
        self.create.assert_not_called()
        self.assertEqual(await self.probe.check('private-device', self.stages.append), 'nearby_expired')
        self.assertEqual(await self.probe.check(choice['id'], self.stages.append), 'nearby_expired')
        choice, = await self.scan()
        self.probe._expiry = 0
        self.assertEqual(await self.probe.check(choice['id'], self.stages.append), 'nearby_expired')
        self.create.assert_not_called()
        self.assertEqual(await self.choose(opening=False), 'nearby_profile_ready')
        self.assertIs(self.create.call_args.args[0], DEVICE)
        self.assertEqual(self.create.call_args.kwargs['services'], [hw._FE35, hw._OLD])
        self.client.start_notify.assert_not_called()
        self.client.write_gatt_char.assert_not_called()
        self.client.disconnect.assert_awaited_once()

    async def test_mismatched_service_stops_before_subscription(self):
        self.client.services[0].characteristics[1].properties = ['notify']
        self.assertEqual(await self.choose(), 'nearby_profile_mismatch')
        self.assertEqual(self.probe.details['gatt'], 'notify_properties')
        self.client.start_notify.assert_not_called()
        self.client.write_gatt_char.assert_not_called()
        self.client.disconnect.assert_awaited_once()

    async def test_cleanup_failure_does_not_mask_result_or_export_exception_text(self):
        self.client.stop_notify.side_effect = ConnectionError('private-device')
        self.client.disconnect.side_effect = ConnectionError('private-device')
        self.assertEqual(await self.choose(), 'nearby_no_reply')
        self.assertEqual(self.probe.details['cleanup'], 'disconnected')
        self.assertNotIn('private-device', str(self.probe.details))

    async def test_cancellation_during_connect_waits_for_disconnect_without_writing(self):
        connecting, finish = asyncio.Event(), asyncio.Event()
        async def connect():
            connecting.set()
            await finish.wait()
        self.client.connect.side_effect = connect
        task = asyncio.create_task(self.choose())
        await asyncio.wait_for(connecting.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        self.client.disconnect.assert_not_called()
        finish.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.client.disconnect.assert_awaited_once()
        self.client.start_notify.assert_not_called()
        self.client.write_gatt_char.assert_not_called()

    @unittest.skipUnless(sys.platform == 'darwin', 'CoreBluetooth decoder')
    async def test_real_bleak_callback_path_with_synthetic_mac_dictionaries(self):
        from CoreBluetooth import CBUUID, CBAdvertisementDataIsConnectable
        from Foundation import NSData, NSDictionary
        from discovery import LiveScannerCoreBluetooth
        manager = Mock(callbacks={}, wait_until_ready=AsyncMock(), start_scan=AsyncMock(), stop_scan=AsyncMock())
        key = CBUUID.UUIDWithString_('FE35')
        def ns(value):
            return NSData.dataWithBytes_length_(value, len(value))

        async def deliver():
            with patch('bleak.backends.corebluetooth.scanner.CentralManagerDelegate', return_value=manager):
                scanner = LiveScannerCoreBluetooth(self.scanner.call_args.kwargs['detection_callback'],
                                                   None, 'active', cb={})
            await scanner.start()
            peripheral = Mock()
            peripheral.identifier.return_value.UUIDString.return_value = DEVICE.address
            callback = manager.callbacks[id(scanner)]
            for packet in [
                    {'kCBAdvDataServiceData': {key: ns(HASH)}},
                    {'kCBAdvDataServiceData': {key: ns(NAME)}, CBAdvertisementDataIsConnectable: True,
                     'kCBAdvDataManufacturerData': ns(bytes.fromhex('7d02')+PRIMARY)}]:
                callback(peripheral, NSDictionary.dictionaryWithDictionary_(packet), -62)
            await scanner.stop()
        self.scanner.return_value.__aenter__.side_effect = deliver
        choice, = await self.scan()
        self.assertEqual((choice['name'], choice['opening']), ('Phone', 'yes'))
        self.assertEqual(self.probe.details['paired'], 1)
        self.create.assert_not_called()

    async def test_opening_uses_mtu_and_checks_notification(self):
        write, notify = self.client.services[0].characteristics
        self.reports.reverse()
        async def send(target, part, *, response):
            self.assertIs(target, write)
            self.assertTrue(response)
            if len(part) == 7:
                source, callback = self.client.start_notify.call_args.args
                self.assertIs(source, notify)
                data = envelope(140)
                for i in range(0, len(data), 20):
                    callback(source, bytearray(data[i:i+20]))
        self.client.write_gatt_char.side_effect = send
        with patch('secrets.token_hex', return_value='001122334455'):
            self.assertEqual(await self.choose(), 'nearby_mode_one')
        self.assertEqual([c.args[1] for c in self.client.write_gatt_char.await_args_list], [HELLO[:20], HELLO[20:]])
        self.assertEqual(self.stages, ['nearby_connecting', 'nearby_profile', 'nearby_subscribing',
                                       'nearby_opening', 'nearby_waiting'])
        self.client.stop_notify.assert_awaited_once_with(notify)
        self.client.disconnect.assert_awaited_once()
        for token in ('Phone', 'abcdef', 'private-device', '001122334455', 'KKKK'):
            self.assertNotIn(token, json.dumps(self.probe.details))

    async def test_early_or_corrupt_or_missing_reply_is_not_a_match(self):
        self.client.start_notify.side_effect = lambda src, callback: callback(src, envelope())
        self.assertEqual(await self.choose(), 'nearby_unexpected')
        self.client.write_gatt_char.assert_not_called()
        self.client.start_notify.side_effect = None
        self.client.mtu_size = 503
        for data, outcome in [(None, 'nearby_no_reply'), (envelope()[:4], 'nearby_partial'),
                              (envelope()[:-1]+b'0', 'nearby_unexpected')]:
            async def send(*args, **kwargs):
                src, callback = self.client.start_notify.call_args.args
                if data:
                    callback(src, data)
            self.client.write_gatt_char.side_effect = send
            self.assertEqual(await self.choose(), outcome)
        self.assertEqual(self.client.write_gatt_char.await_count, 3)
        self.assertEqual(self.client.stop_notify.await_count, 4)
        self.assertEqual(self.client.disconnect.await_count, 4)

    async def test_cancel_disconnects_and_discards_late_notifications(self):
        writing = asyncio.Event()
        async def send(*args, **kwargs):
            writing.set()
            await asyncio.Future()
        self.client.write_gatt_char.side_effect = send
        task = asyncio.create_task(self.choose())
        await asyncio.wait_for(writing.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.client.stop_notify.assert_awaited_once()
        self.client.disconnect.assert_awaited_once()
        self.probe.clear()
        src, callback = self.client.start_notify.call_args.args
        callback(src, envelope())
        self.assertFalse(self.probe.details)

    async def test_engine_commands_are_beta_only_and_cannot_offer_files(self):
        engine = Engine()
        session = 'a'*32
        async def command(action, **fields):
            await engine.command(dict({'command':'trial', 'session':session, 'action':action}, **fields))
        scan = hw.NearbyProbe.scan
        with patch.object(sys, '_androp_vendor_beta', False, create=True), patch('engine.emit') as emit, \
                patch.object(hw.NearbyProbe, 'scan', lambda probe: scan(probe, 0)):
            await command('nearby')
            self.assertIsNone(engine.trial.job)
            sys._androp_vendor_beta = True
            await command('nearby')
            for _ in range(10):
                if engine.trial.last == 'nearby_choose':
                    break
                await asyncio.sleep(0)
            self.assertEqual(engine.trial.last, 'nearby_choose')
            choice, = emit.call_args.kwargs['choices']
            await command('select', id=choice['id'], send=True)
            await command('nearby_select', id=choice['id'], opening=True, session='b'*32)
            await command('nearby_select', id=choice['id'], opening=1)
            self.assertFalse(engine.trial.choice.done())
            await command('nearby_select', id=choice['id'], opening=False)
            await engine.trial.job
            self.assertEqual(emit.call_args.kwargs['code'], 'nearby_profile_ready')
            self.assertTrue(emit.call_args.kwargs['finished'])
            self.assertNotIn('Phone', str(emit.call_args.kwargs))
            self.assertNotIn(choice['id'], str(emit.call_args.kwargs))
            self.assertEqual(emit.call_args.kwargs['probe']['role'], 'sender')
            self.assertIsNone(engine.trial.probe)
            self.assertFalse(engine.outgoing)
            self.client.write_gatt_char.assert_not_called()
