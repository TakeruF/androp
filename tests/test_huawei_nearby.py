# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual Bleak decoder with a local substitute for Apple's radio."""
import base64
import json
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_runtime import Engine, LOCAL, huawei_runtime
from engine import FE35_UUID


SENDER = bytes.fromhex('0e50f8 010001 000000 06') + b'abcdef'
RECEIVER = bytes.fromhex('0e50f8 000000 010001 0001 27') + b'1234567' + b'\x06abcdef'


class Nearby(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = Engine()
        self.engine.discovering = True
        self.engine.scan_token = object()
        self.runtime = self.engine.huawei
        self.runtime.emit = Mock()
        self.runtime.enabled = True
        self.runtime.local = LOCAL
        self.runtime.listener = object()
        self.runtime.port = 12345
        self.runtime.identity = 'fixture'
        self.found = self.engine.nearby_callback(self.engine.scan_token)
        self.events = patch('engine.emit').start()
        self.addCleanup(patch.stopall)

    def packets(self):
        output = []
        for call in self.runtime.emit.call_args_list:
            self.assertEqual(call.args, ('huawei_datagram',))
            self.assertEqual(call.kwargs['host'], 'broadcast')
            data = base64.b64decode(call.kwargs['data'])
            start = data.index(b'\xff', 4 + (data[0] & 15)) + 1
            value = json.loads(data[start:].rstrip(b'\0'))
            output.append((value['bType'], value['mode']))
        return output

    def test_nearby_is_only_a_timing_hint_and_never_a_transfer_endpoint(self):
        for data in (None, 'sender', SENDER[:-1], SENDER+b'\x06abcdef', SENDER+b'\x27',
                     b'\x0e\x00' + SENDER[2:],
                     SENDER[:3]+b'\1\0\2'+SENDER[6:], RECEIVER[:-1], b'\x0f'+SENDER[1:]):
            self.assertFalse(huawei_runtime.nearby_roles(data))
        with patch('huawei_runtime.time.monotonic', return_value=10) as clock:
            self.found(SENDER, service=b'\x0f')
            self.found(SENDER, service=b'\x0f')
            self.assertEqual(self.packets(), [(5, 10), (0, 10)])
            self.found(RECEIVER, service=b'\x0f')
            self.found(RECEIVER, service=b'\x0f')
            self.assertEqual(self.packets(), [(5, 10), (0, 10), (5, 1), (0, 1)])
            clock.return_value = 13
            self.found(SENDER, service=b'\x0f')
            self.assertEqual(len(self.packets()), 6)
        self.assertEqual(self.engine.scan_facts, {'ble_fe35_manufacturer','ble_fe35_service_data',
                         'ble_nearby_sender','ble_nearby_receiver','huawei_nearby_announce'})
        self.assertFalse(self.engine.peers or self.engine.devices or self.runtime.peers)
        for field in ('abcdef', '1234567'):
            self.assertNotIn(field, str(self.events.call_args_list) + str(self.runtime.emit.call_args_list))

    def test_business_masks_are_per_direction(self):
        for fields, expected in [
                ('038003 000000', ('sender',)), ('000000 010003', ('receiver',)),
                ('010001 030101', ('sender','receiver')), ('020001 010100', ()),
                ('010002 020001', ()), ('020000 010002', ())]:
            raw = SENDER[:3] + bytes.fromhex(fields) + SENDER[9:]
            self.assertEqual(huawei_runtime.nearby_roles(raw), expected)

    def test_listed_adva_in_either_field_without_pair_or_address_inference(self):
        from types import SimpleNamespace
        for data, manufacturer in (({FE35_UUID: RECEIVER}, {}), ({}, {0x027D: SENDER})):
            ad = SimpleNamespace(service_uuids=[FE35_UUID], service_data=data,
                                 manufacturer_data=manufacturer, local_name=None)
            self.engine.discovered(Mock(), ad)
        self.assertEqual(self.packets(), [(5, 1), (0, 1), (5, 10), (0, 10)])
        self.assertFalse(self.engine.peers or self.engine.devices or self.runtime.peers)
        self.assertIn('ble_nearby_service_adva', self.engine.scan_facts)
        self.assertNotIn('ble_fe35_manufacturer', self.engine.scan_facts)
        self.assertNotIn('ble_nearby_company_only', self.engine.scan_facts)

    def test_picker_only_shows_a_live_receiver_signal_never_a_recipient(self):
        with patch('engine.time.monotonic', return_value=10) as clock:
            self.found(SENDER)
            self.engine.publish_peers()
            self.assertEqual(self.events.call_args.kwargs['brand_hints'], [])
            self.assertTrue(self.events.call_args.kwargs['huawei_sender_visible'])
            self.assertEqual(self.events.call_args.kwargs['peers'], [])
            self.found(None, service=RECEIVER)
            self.engine.publish_peers()
            self.assertEqual(self.events.call_args.kwargs['brand_hints'], ['Huawei'])
            self.assertFalse(self.events.call_args.kwargs['peers'])
            clock.return_value = 20
            self.engine.publish_peers()
            self.assertEqual(self.events.call_args.kwargs['brand_hints'], [])
            self.assertFalse(self.events.call_args.kwargs.get('huawei_sender_visible'))

    def test_cancel_and_option_changes_drop_observations(self):
        for field in ('scan_enabled', 'discovering', 'huawei_enabled'):
            with patch.object(self.engine, field, False):
                self.found(SENDER, has_hash=True, connectable=True)
        self.engine.scan_token = object()
        self.found(SENDER)
        self.assertFalse(self.engine.scan_facts)
        self.runtime.emit.assert_not_called()

    @unittest.skipUnless(sys.platform == 'darwin', 'CoreBluetooth decoder')
    async def test_service_data_without_service_list_reaches_nearby_before_bleak_filter(self):
        from CoreBluetooth import CBUUID
        from Foundation import NSData, NSDictionary
        from discovery import LiveScannerCoreBluetooth
        for enabled in (False, True):
            manager = Mock(callbacks={}, wait_until_ready=AsyncMock(), start_scan=AsyncMock(), stop_scan=AsyncMock())
            received = Mock()
            with patch('bleak.backends.corebluetooth.scanner.CentralManagerDelegate', return_value=manager):
                scanner = LiveScannerCoreBluetooth(received, [FE35_UUID], 'active', cb={},
                                                    nearby_callback=self.found if enabled else None)
            await scanner.start()
            args = manager.central_manager.scanForPeripheralsWithServices_options_.call_args.args
            self.assertEqual(args[0] is None, enabled)
            deliver = manager.callbacks[id(scanner)]
            company = b'\x7d\x02' + SENDER
            key = CBUUID.UUIDWithString_('FE35')
            data = {'kCBAdvDataServiceData': {key: b'\x0f'},
                    'kCBAdvDataManufacturerData': NSData.dataWithBytes_length_(company, len(company))}
            deliver(None, {'kCBAdvDataServiceData': {key: SENDER[:9]}}, -60)
            deliver(None, {'kCBAdvDataManufacturerData': b'\x7e\x02' + SENDER}, -60)
            deliver(None, {'kCBAdvDataServiceData': {key: RECEIVER * 10}}, -60)
            self.assertFalse(self.engine.scan_facts)
            deliver(None, {'kCBAdvDataManufacturerData': data['kCBAdvDataManufacturerData']}, -60)
            self.assertEqual('ble_nearby_company_only' in self.engine.scan_facts, enabled)
            service = NSData.dataWithBytes_length_(RECEIVER, len(RECEIVER))
            deliver(None, NSDictionary.dictionaryWithDictionary_({'kCBAdvDataServiceData': {key: service}}), -60)
            self.assertEqual('ble_nearby_service_adva' in self.engine.scan_facts, enabled)
            self.assertEqual(self.packets(), [(5, 10), (0, 10), (5, 1), (0, 1)] if enabled else [])
            self.assertNotIn('ble_fe35_manufacturer', self.engine.scan_facts)
            deliver(None, NSDictionary.dictionaryWithDictionary_(data), -60)
            self.assertEqual(bool(self.packets()), enabled)
            self.assertFalse(scanner.seen_devices)
            received.assert_not_called()
            # An ordinary FE35 service list continues through Bleak unchanged.
            peripheral = Mock()
            peripheral.identifier.return_value.UUIDString.return_value = 'test'
            deliver(peripheral, dict(data, kCBAdvDataServiceUUIDs=[key]), -63)
            received.assert_called_once()
            self.assertEqual(received.call_args.args[1].manufacturer_data, {0x027D: SENDER})
            if enabled:
                self.engine.scan_facts.clear()
                other = Mock()
                adv = {'kCBAdvDataManufacturerData': data['kCBAdvDataManufacturerData']}
                response = {'kCBAdvDataServiceData': data['kCBAdvDataServiceData']}
                with patch('discovery.time.monotonic', return_value=100) as clock:
                    deliver(peripheral, adv, -50)
                    deliver(other, response, -50)
                    self.assertIn('ble_nearby_company_only', self.engine.scan_facts)
                    self.assertNotIn('ble_nearby_split', self.engine.scan_facts)
                    clock.return_value = 101
                    deliver(peripheral, response, -50)
                    self.assertNotIn('ble_nearby_split', self.engine.scan_facts)
                    deliver(peripheral, adv, -50)
                    self.assertIn('ble_nearby_split', self.engine.scan_facts)
                    self.assertIn('ble_nearby_sender', self.engine.scan_facts)
                    self.assertNotIn('ble_fe35_manufacturer', self.engine.scan_facts)
                    self.engine.scan_facts.clear()
                    hash_packet = b'\x1e\xf4' + b'private hash payload'
                    self.assertTrue(huawei_runtime.nearby_hash_shape(hash_packet))
                    self.assertTrue(huawei_runtime.nearby_hash_shape(b'\x1f\xf0' + bytes(16)))
                    self.assertFalse(huawei_runtime.nearby_hash_shape(hash_packet[:-1]))
                    extra = {'kCBAdvDataServiceData': {key: hash_packet}, 'kCBAdvDataIsConnectable': True}
                    clock.return_value = 104
                    deliver(other, extra, -51)
                    deliver(peripheral, dict(adv, kCBAdvDataIsConnectable=False), -51)
                    self.assertIn('ble_nearby_nonconnectable', self.engine.scan_facts)
                    self.assertNotIn('ble_nearby_hash_shape', self.engine.scan_facts)
                    self.assertNotIn('ble_nearby_connectable', self.engine.scan_facts)
                    clock.return_value = 104.9
                    deliver(other, dict(adv, kCBAdvDataIsConnectable=True), -51)
                    self.assertIn('ble_nearby_hash_shape', self.engine.scan_facts)
                    self.assertIn('ble_nearby_connectable', self.engine.scan_facts)
                    self.assertNotIn('private hash', str(self.events.call_args_list))
                    self.engine.scan_facts.clear()
                    clock.return_value = 105.9
                    deliver(other, extra, -51)
                    self.assertNotIn('ble_nearby_hash_shape', self.engine.scan_facts)
            await scanner.stop()
            self.assertNotIn(id(scanner), manager.callbacks)
