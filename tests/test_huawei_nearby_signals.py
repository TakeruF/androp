# SPDX-License-Identifier: GPL-3.0-only
"""Exercise ordinary beta discovery through synthetic CoreBluetooth callbacks."""
import asyncio
import errno
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import Engine, NEARBY_REFRESH_SECONDS, ble_failure_code
from bleak.exc import BleakBluetoothNotAvailableReason as Reason, BleakBluetoothNotAvailableError, BleakError

SENDER = bytes.fromhex('0e5080 010001 000000 06') + b'ABCDEF'
RECEIVER = bytes.fromhex('0e40c0 000000 010001 06') + b'Xxxxxx'
RESPONSE = b'\x0f\x47private\x65Phone'
HASH = b'\x1e\xf4' + b'private hash payload'
V9 = b'\x0e\x90\x82' + SENDER[3:]
V9_TAIL = b'\xf4' + b'private hash payload'
V9_SERVICE = b'\x2f\x00\x00\x01' + b'private!'


@unittest.skipUnless(sys.platform == 'darwin', 'CoreBluetooth decoder')
class NearbySignals(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from CoreBluetooth import CBUUID
        self.key = CBUUID.UUIDWithString_('FE35')
        self.device = Mock()
        self.device.identifier.return_value.UUIDString.return_value = 'private device'
        self.engine = Engine()
        self.engine.huawei.emit = Mock()
        self.emit = self.enterContext(patch('engine.emit'))
        self.client = self.enterContext(patch('engine.BleakClient'))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.managers = []
        def create():
            manager = Mock(callbacks={}, wait_until_ready=AsyncMock(), start_scan=AsyncMock(), stop_scan=AsyncMock())
            self.managers.append(manager)
            return manager
        self.make = self.enterContext(patch('bleak.backends.corebluetooth.scanner.CentralManagerDelegate',
                                            side_effect=create))
        self.task = asyncio.create_task(self.engine.scanning())

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.client.assert_not_called()
        for manager in self.managers:
            self.assertFalse(manager.callbacks)

    def facts(self):
        return [call.kwargs['detail'] for call in self.emit.call_args_list
                if call.args == ('diagnostic',) and call.kwargs['detail'] != 'ble_nearby_shape']

    def shapes(self):
        return [call.kwargs['ble_shape'] for call in self.emit.call_args_list
                if call.kwargs.get('detail') == 'ble_nearby_shape']

    async def wait(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                if self.task.done():
                    self.task.result()
                await asyncio.sleep(.001)

    async def enable(self, value=True):
        await self.engine.command({'command': 'enabled', 'value': value})

    async def listener(self):
        await self.enable()
        await self.wait(lambda: 'ble_nearby_listening' in self.facts())
        return next(iter(self.managers[-1].callbacks.values()))

    def packet(self, company=None, service=None, listed=False, flag=None):
        from Foundation import NSData, NSDictionary
        def raw(data):
            return NSData.dataWithBytes_length_(data, len(data))
        data = {}
        if company:
            data['kCBAdvDataManufacturerData'] = raw(b'\x7d\x02'+company)
        if service:
            data['kCBAdvDataServiceData'] = {self.key: raw(service)}
        if listed:
            data['kCBAdvDataServiceUUIDs'] = [self.key]
        if flag is not None:
            data['kCBAdvDataIsConnectable'] = flag
        return NSDictionary.dictionaryWithDictionary_(data)

    async def test_listen_only_ignores_names_addresses_and_unrelated_radios(self):
        callback = await self.listener()
        other = Mock()
        callback(self.device, self.packet(SENDER, RESPONSE, True, True), -37)
        callback(other, self.packet(HASH), -38)
        self.assertNotIn('ble_nearby_companion', self.facts())
        for _ in range(3):
            callback(self.device, self.packet(service=HASH), -39)
            callback(self.device, self.packet(RESPONSE, SENDER, True, True), -40)
        callback(self.device, {'kCBAdvDataLocalName': 'private name'}, -40)
        self.assertCountEqual(self.facts(), [
            'ble_nearby_listening', 'ble_nearby_adva', 'ble_nearby_advb', 'ble_nearby_v5', 'ble_nearby_sender',
            'ble_nearby_connectable', 'ble_nearby_name', 'ble_nearby_pair', 'ble_nearby_hash20',
            'ble_nearby_companion'])
        self.assertFalse(self.engine.peers or self.engine.devices or self.engine.brand_hints or self.engine.scan_facts)
        self.assertIsNone(self.engine.huawei_sender_at)
        self.assertTrue(all(call.args == ('diagnostic',) for call in self.emit.call_args_list))
        self.device.identifier.assert_not_called()
        self.engine.huawei.emit.assert_not_called()
        self.assertIn(len(SENDER), {shape['length'] for shape in self.shapes()})
        for secret in ('ABCDEF', 'private', 'Phone', 'Xxxxxx', '-37', '-40'):
            self.assertNotIn(secret, str(self.emit.call_args_list))

    async def test_short_or_malformed_packets_and_older_versions(self):
        callback = await self.listener()
        for invalid in (SENDER[:-1], SENDER*3, RESPONSE[:-1], HASH[:-1], HASH+b'x'):
            callback(self.device, self.packet(invalid, invalid), -35)
        self.assertEqual(self.facts(), ['ble_nearby_listening'])
        callback(self.device, self.packet(RECEIVER, b'\x0f\x47private', flag=False), -35)
        callback(self.device, self.packet(b'\x1f\xf0'+b'x'*16), -35)
        callback(self.device, self.packet(service=b'\x0e\x30'+RECEIVER[2:]), -35)
        self.assertCountEqual(self.facts(), [
            'ble_nearby_listening', 'ble_nearby_adva', 'ble_nearby_advb', 'ble_nearby_v4', 'ble_nearby_receiver',
            'ble_nearby_no_ble', 'ble_nearby_nonconnectable', 'ble_nearby_pair', 'ble_nearby_hash16',
            'ble_nearby_other_version', 'ble_nearby_connect_unknown'])
        self.assertFalse(self.engine.huawei.peers)

    async def test_v9_short_form_retains_existing_role_and_pair_signals(self):
        callback = await self.listener()
        callback(self.device, self.packet(V9, RESPONSE, flag=True), -41)
        self.assertCountEqual(self.facts(), [
            'ble_nearby_listening', 'ble_nearby_adva', 'ble_nearby_v9', 'ble_nearby_sender',
            'ble_nearby_connectable', 'ble_nearby_advb', 'ble_nearby_name', 'ble_nearby_pair'])

    async def test_v9_extended_is_a_fixed_diagnostic_only(self):
        callback = await self.listener()
        full = (b'\x0e\x95\x02' + RECEIVER[3:9] + b'\x27private' + V9[9:] +
                b'\x81x\xa6abcdef' + RESPONSE[1:] + V9_TAIL)
        callback(self.device, self.packet(full, V9_SERVICE, flag=True), -41)
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_v9_extended'])
        callback(self.device, self.packet(V9 + V9_TAIL, V9_SERVICE, flag=True), -42)
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_v9_extended'])
        self.assertEqual(self.shapes(), [])
        self.assertFalse(self.engine.huawei.peers or self.engine.peers or self.engine.devices)
        self.assertIsNone(self.engine.huawei_sender_at)
        self.device.identifier.assert_not_called()
        self.engine.huawei.emit.assert_not_called()
        for secret in ('ABCDEF', 'private', 'Phone', 'abcdef', '-41', '-42'):
            self.assertNotIn(secret, str(self.emit.call_args_list))

    async def test_v9_extended_rejects_incomplete_unrelated_or_split_evidence(self):
        callback = await self.listener()
        valid = V9 + V9_TAIL
        for invalid in (valid[:-1], valid + b'\x61x', b'\x0f' + valid[1:], b'\x0e\x50' + valid[2:],
                        V9[:2] + b'\x80' + valid[3:], V9[:3] + bytes.fromhex('010000 000001') + valid[9:],
                        V9[:9] + b'\x66ABCDEF' + V9_TAIL, V9 + V9[9:] + V9_TAIL,
                        V9 + b'\x61x\x41x' + V9_TAIL, V9 + b'\xc1x' + V9_TAIL,
                        V9 + b'\x50' + b'a'*16 + b'\x7f' + b'b'*31 + V9_TAIL,
                        V9 + b'\xf3' + V9_TAIL[1:], b'x'*512):
            callback(self.device, self.packet(invalid, V9_SERVICE), -41)
        for invalid in (None, V9_SERVICE[:-1], V9_SERVICE[:4], V9_SERVICE + b'x', b'\x2f\0\0\2' + V9_SERVICE[4:]):
            callback(self.device, self.packet(valid, invalid, listed=True), -41)
        callback(self.device, self.packet(service=V9_SERVICE), -41)
        callback(self.device, self.packet(company=valid), -41)
        callback(self.device, {'kCBAdvDataManufacturerData': b'\x7e\x02' + valid,
                               'kCBAdvDataServiceData': {self.key: V9_SERVICE}}, -41)
        self.assertEqual(self.facts(), ['ble_nearby_listening'])

    async def test_v9_extended_does_not_route_company_data_to_picker(self):
        await self.engine.command({'command': 'scan', 'value': True})
        await self.wait(lambda: 'ble_scan_started' in self.facts())
        picker = next(iter(self.managers[-1].callbacks.values()))
        picker(self.device, self.packet(V9 + V9_TAIL, V9_SERVICE, flag=True), -41)
        self.assertIn('ble_nearby_v9_extended', self.facts())
        self.assertNotIn('ble_nearby_sender', self.facts())
        self.assertNotIn('ble_nearby_adva', self.facts())
        self.assertIsNone(self.engine.huawei_sender_at)
        self.assertFalse(self.engine.huawei.peers or self.engine.peers or self.engine.devices)

    def test_fragments_use_separate_deadlines_and_never_merge_different_devices(self):
        from discovery import _nearby_signals
        facts = []
        record = _nearby_signals(facts.append)
        other = object()
        with patch('discovery.time') as clock:
            clock.monotonic.return_value = 0
            record(self.device, SENDER, None, True)
            record(other, RESPONSE, None, None)
            self.assertNotIn('ble_nearby_pair_split', facts)
            clock.monotonic.return_value = 1
            record(self.device, None, RESPONSE, None)
            self.assertNotIn('ble_nearby_pair_split', facts)
            clock.monotonic.return_value = 1.1
            record(self.device, SENDER, None, True)
            record(self.device, HASH, None, None)
            self.assertIn('ble_nearby_pair_split', facts)
            self.assertNotIn('ble_nearby_pair', facts)
            self.assertNotIn('ble_nearby_companion', facts)
            clock.monotonic.return_value = 9.1
            record(self.device, SENDER, RESPONSE, True)
            self.assertEqual(facts.count('ble_nearby_companion'), 1)
            clock.monotonic.return_value = 15
            record(self.device, SENDER, None, True)
            clock.monotonic.return_value = 17.11
            record(self.device, HASH, None, None)
            self.assertEqual(facts.count('ble_nearby_companion'), 1)
            for _ in range(64):
                record(object(), SENDER, None, True)
            record(self.device, RESPONSE, SENDER, True)
            self.assertEqual(facts.count('ble_nearby_companion'), 1)

    async def test_listener_yields_to_picker_and_late_events_are_ignored(self):
        listen = await self.listener()
        await self.engine.command({'command': 'scan', 'value': True})
        await self.wait(lambda: 'ble_scan_started' in self.facts())
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_listen_end', 'ble_scan_started'])
        self.assertEqual(len(self.managers), 2)
        self.managers[0].stop_scan.assert_awaited_once()
        listen(self.device, self.packet(RECEIVER, RESPONSE), -35)
        self.assertNotIn('ble_nearby_receiver', self.facts())
        picker = next(iter(self.managers[1].callbacks.values()))
        picker(self.device, self.packet(HASH), -35)
        picker(self.device, self.packet(SENDER, RESPONSE, True, True), -35)
        self.assertIn('ble_nearby_companion', self.facts())
        self.assertEqual(self.facts().count('ble_nearby_sender'), 1)
        self.assertIn(len(SENDER), {shape['length'] for shape in self.shapes()})
        self.assertIsNotNone(self.engine.huawei_sender_at)
        self.assertFalse(self.engine.devices or self.engine.peers)
        await self.engine.command({'command': 'scan', 'value': False})
        before = self.facts()
        picker(self.device, self.packet(RECEIVER, RESPONSE), -35)
        self.assertEqual(self.facts(), before)
        await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)
        self.managers[1].stop_scan.assert_awaited_once()

    async def test_renewal_reobserves_same_phone_without_repeating_start_end(self):
        self.assertEqual(NEARBY_REFRESH_SECONDS, 120)
        with patch('engine.NEARBY_REFRESH_SECONDS', .06):
            old = await self.listener()
            old(self.device, self.packet(SENDER, RESPONSE), -35)
            await self.wait(lambda: len(self.managers) >= 2 and self.managers[-1].callbacks)
        before = len(self.shapes())
        old(self.device, self.packet(RECEIVER, RESPONSE), -35)
        self.assertEqual(len(self.shapes()), before)
        self.assertNotIn('ble_nearby_receiver', self.facts())
        callback = next(iter(self.managers[-1].callbacks.values()))
        callback(self.device, self.packet(SENDER, RESPONSE), -35)
        self.assertEqual(self.facts().count('ble_nearby_sender'), 2)
        self.assertEqual(self.facts().count('ble_nearby_listening'), 1)
        self.assertNotIn('ble_nearby_listen_failed', self.facts())
        self.assertNotIn('ble_nearby_listen_end', self.facts())
        self.managers[0].stop_scan.assert_awaited_once()

    async def test_waiting_for_radio_does_not_hold_up_the_picker(self):
        began = asyncio.Event()
        async def waiting():
            began.set()
            await asyncio.Future()
        make = self.make.side_effect
        def first_busy():
            manager = make()
            if len(self.managers) == 1:
                manager.wait_until_ready.side_effect = waiting
            return manager
        self.make.side_effect = first_busy
        await self.enable()
        await asyncio.wait_for(began.wait(), 2)
        await self.engine.command({'command': 'scan', 'value': True})
        await self.wait(lambda: 'ble_scan_started' in self.facts())
        self.managers[0].start_scan.assert_not_called()
        self.assertEqual(self.facts(), ['ble_scan_started'])
        self.assertEqual(len(self.managers), 2)

    async def test_repeated_enable_does_not_duplicate_a_scanner(self):
        await self.listener()
        for _ in range(3):
            await self.enable()
        self.assertEqual(len(self.managers), 1)
        await self.engine.command({'command': 'configure', 'huawei_enabled': False})
        await self.wait(lambda: 'ble_nearby_listen_end' in self.facts())
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_listen_end'])
        await self.engine.command({'command': 'configure', 'huawei_enabled': True})
        await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)

    async def test_off_and_ordinary_build_do_not_start_an_observer(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            await self.enable()
            await asyncio.sleep(.01)
        await self.enable(False)
        await self.engine.command({'command': 'configure', 'huawei_enabled': False})
        await self.enable()
        await asyncio.sleep(.01)
        self.make.assert_not_called()
        self.assertFalse(self.facts())

    async def test_stopping_reception_stops_observation(self):
        callback = await self.listener()
        await self.enable(False)
        await self.wait(lambda: 'ble_nearby_listen_end' in self.facts())
        callback(self.device, self.packet(RECEIVER, RESPONSE), -35)
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_listen_end'])
        await self.enable()
        await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)

    async def test_starting_transfer_stops_observation(self):
        await self.listener()
        self.engine.session = {'id': 'simulated'}
        self.engine.read_state()
        await self.wait(lambda: 'ble_nearby_listen_end' in self.facts())
        self.assertEqual(self.facts(), ['ble_nearby_listening', 'ble_nearby_listen_end'])
        self.engine.session = None
        self.engine.read_state()
        await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)

    async def test_listener_start_failure_is_fixed_code_only(self):
        self.make.side_effect = RuntimeError('private-address')
        await self.enable()
        await self.wait(lambda: 'ble_nearby_listen_failed' in self.facts())
        await self.enable()
        await asyncio.sleep(.01)
        self.assertEqual(self.facts(), ['ble_nearby_listen_failed', 'ble_failure_other'])
        self.assertNotIn('private-address', str(self.emit.call_args_list))

    async def test_sleep_wake_and_sleeping_engine_restart(self):
        await self.engine.command({'command':'configure', 'observer_sleep': True})
        await self.enable()
        await asyncio.sleep(.01)
        self.make.assert_not_called()
        await self.engine.command({'command':'observer_sleep', 'value':False})
        await self.wait(lambda: 'ble_nearby_listening' in self.facts())
        await self.engine.command({'command':'observer_sleep', 'value':True})
        await self.wait(lambda: 'ble_nearby_listen_end' in self.facts())
        await self.enable()
        await asyncio.sleep(.01)
        self.assertEqual(len(self.managers), 1)
        await self.engine.command({'command':'observer_sleep', 'value':False})
        await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)

    async def test_lan_and_lab_take_priority_then_return_the_radio(self):
        await self.listener()
        for i, command in enumerate(({'command':'lan_check'},
                                    {'command':'trial','action':'nearby','session':'a'*32}), start=1):
            ready = asyncio.Event()
            done = asyncio.Event()
            had_callbacks = []
            async def exercise(*args):
                had_callbacks.append(bool(self.managers[-1].callbacks))
                ready.set()
                await done.wait()
            with patch.object(self.engine, 'check_vendor_lan', exercise), patch('transfer_trial.TransferTrial.run', exercise):
                await self.engine.command(command)
                await asyncio.wait_for(ready.wait(), 2)
                await self.wait(lambda: self.facts().count('ble_nearby_listen_end') == i)
                done.set()
                await self.wait(lambda: self.facts().count('ble_nearby_listening') == i+1)
                self.assertEqual(had_callbacks, [False])

    async def test_picker_permission_denied_does_not_disclose_backend_error(self):
        self.make.side_effect = BleakBluetoothNotAvailableError('private-address', Reason.DENIED_BY_USER)
        await self.engine.command({'command': 'scan', 'value': True})
        await self.wait(lambda: 'ble_scan_failed' in self.facts())
        self.assertEqual(self.facts(), ['ble_scan_failed','ble_failure_denied'])
        self.assertNotIn('private-address', str(self.emit.call_args_list))

    async def test_receiver_uses_backoff_and_deduplicates_failures_then_recovers(self):
        create = self.make.side_effect
        faults = [PermissionError('private'), PermissionError('private'), OSError(errno.EBUSY, 'private')]
        def retry():
            if faults:
                raise faults.pop(0)
            return create()
        self.make.side_effect = retry
        with patch('engine.BLE_RETRY_SECONDS', .01):
            await self.listener()
        self.assertEqual(self.facts(), ['ble_nearby_listen_failed','ble_failure_denied',
                                        'ble_nearby_listen_failed','ble_failure_busy','ble_nearby_listening'])
        self.assertNotIn('private', str(self.emit.call_args_list))

    async def test_receiver_reports_adapter_power_change(self):
        create = self.make.side_effect
        def with_event():
            manager = create()
            manager.did_update_state_event = asyncio.Event()
            return manager
        self.make.side_effect = with_event
        with patch('engine.BLE_RETRY_SECONDS', .01):
            await self.listener()
            manager = self.managers[-1]
            manager.wait_until_ready.side_effect = BleakBluetoothNotAvailableError('secret', Reason.POWERED_OFF)
            manager.did_update_state_event.set()
            await self.wait(lambda: self.facts().count('ble_nearby_listening') == 2)
        self.assertEqual(self.facts(), ['ble_nearby_listening','ble_nearby_listen_end',
                                        'ble_nearby_listen_failed','ble_failure_powered_off','ble_nearby_listening'])
        self.assertNotIn('secret',str(self.emit.call_args_list))

    async def test_permission_prompt_timeout_is_diagnosed_and_picker_preempts_backoff(self):
        create = self.make.side_effect
        async def pending():
            await asyncio.Future()
        def delayed():
            manager = create()
            if len(self.managers) == 1:
                manager.wait_until_ready.side_effect = pending
            return manager
        self.make.side_effect = delayed
        with patch('engine.BLE_START_TIMEOUT', .02):
            await self.enable()
            await self.wait(lambda: 'ble_failure_timeout' in self.facts())
        await self.engine.command({'command':'scan','value':True})
        await self.wait(lambda: 'ble_scan_started' in self.facts())
        self.assertEqual(self.facts(), ['ble_nearby_listen_failed','ble_failure_timeout','ble_scan_started'])


class FailureClassification(unittest.TestCase):
    def test_ble_error_categories_are_structured(self):
        for reason, expected in [(Reason.DENIED_BY_SYSTEM, 'denied'), (Reason.DENIED_BY_UNKNOWN, 'denied'),
                                 (Reason.DENIED_BY_USER, 'denied'), (Reason.POWERED_OFF, 'powered_off'),
                                 (Reason.NO_BLUETOOTH, 'unsupported'), (Reason.NO_BLE_CENTRAL_ROLE, 'unsupported'),
                                 (Reason.UNKNOWN, 'unavailable')]:
            self.assertEqual(ble_failure_code(BleakBluetoothNotAvailableError('private',reason)),
                             'ble_failure_'+expected)
        for err, expected in [(TimeoutError(), 'timeout'), (PermissionError(), 'denied'),
                              (OSError(errno.EBUSY,'private'), 'busy'), (OSError(errno.ENODEV,'private'), 'unavailable'),
                              (BleakError('permission denied'), 'unavailable'), (ValueError('private'), 'other')]:
            self.assertEqual(ble_failure_code(err), 'ble_failure_'+expected)
