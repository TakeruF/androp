# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic CoreBluetooth packets only. Never create a live central manager."""
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))

SENDER = bytes.fromhex('0e5080 010001 000000 06') + b'ABCDEF'
RECEIVER = bytes.fromhex('0e40c0 000000 010001 0001 27') + b'PRIVATE' + b'\x06ABCDEF'
RESPONSE = b'\x0f\x47private\x65Phone'
HASH = b'\x1e\xf4' + b'private hash payload'


@unittest.skipUnless(sys.platform == 'darwin', 'CoreBluetooth decoder')
class NearbyShapes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from CoreBluetooth import CBUUID
        from discovery import _nearby_callback
        self.key = CBUUID.UUIDWithString_('FE35')
        self.other = CBUUID.UUIDWithString_('FFF0')
        self.shapes = []
        self.device = Mock()
        self.clock = self.enterContext(patch('discovery.time'))
        self.clock.monotonic.return_value = 0
        self.callback = _nearby_callback(None, [], None, shape=self.shapes.append)

    def test_vivo_picker_observes_unlisted_service_without_releasing_frames(self):
        from Foundation import NSData
        from discovery import _nearby_callback, _vivo_callback
        original, observe, labels = Mock(), Mock(), []
        deliver = _vivo_callback(_nearby_callback(original, [self.key], observe), labels.append)
        packet = b'\x37\x08\x85\x6012abCF\x10\x04\x06Device\x04' + bytes(5) + b'\x01'
        for raw in (packet, packet[:-1] + b'\0', b'\x08\x37' + packet[2:], packet[:-1],
                    packet[:-1] + b'\x09', packet[:-1] + b'\x18' + bytes(14), packet[:-1] + b'\x11'):
            deliver(self.device, {'kCBAdvDataManufacturerData': NSData.dataWithBytes_length_(raw, len(raw))}, -60)
        self.assertEqual(labels, ['ble_vivo_apple_on', 'ble_vivo_apple_off'] * 2)
        original.assert_not_called()
        observe.assert_not_called()
        data = {'kCBAdvDataServiceUUIDs': [self.key]}
        deliver(self.device, data, -60)
        original.assert_called_once_with(self.device, data, -60)

    def send(self, company=None, service=None, *, device=None):
        from Foundation import NSData, NSDictionary
        def raw(packet):
            return NSData.dataWithBytes_length_(packet, len(packet))
        data = {'kCBAdvDataLocalName': 'private name'}
        if company is not None:
            data['kCBAdvDataManufacturerData'] = raw(b'\x7d\x02' + company)
        if service is not None:
            data['kCBAdvDataServiceData'] = {self.key: raw(service)}
        self.callback(self.device if device is None else device, NSDictionary.dictionaryWithDictionary_(data), -33)

    def test_exact_schema_with_extended_header_unknown_tags_and_no_values(self):
        self.send(RECEIVER, RESPONSE + b'\xe3XYZ\xc1!')
        self.send(HASH, b'\x1f\xf0' + b'X' * 16)
        self.send(service=b'\x99unknown')
        self.assertEqual(self.shapes, [
            dict(source='027d', kind='adva', length=26, headerBytes=11, layout='complete',
                 fields=[dict(tag=1, bytes=7), dict(tag=0, bytes=6)]),
            dict(source='fe35', kind='advb', length=21, headerBytes=1, layout='complete',
                 fields=[dict(tag=2, bytes=7), dict(tag=3, bytes=5), dict(tag=7, bytes=3), dict(tag=6, bytes=1)]),
            dict(source='027d', kind='hash20', length=22, layout='complete', fields=[]),
            dict(source='fe35', kind='hash16', length=18, layout='complete', fields=[]),
            dict(source='fe35', kind='other', length=8, layout='opaque', fields=[])])
        self.device.identifier.assert_not_called()

    def test_malformed_and_partial_fields_never_resynchronize_inside_values(self):
        self.send(service=SENDER[:-1])
        self.send(service=SENDER[:9] + b'\x01X\x63XYZ')
        self.send(b'\x0f\x61X\x61Y', b'\x0f\x61X\x00\x61Y')
        self.send(service=b'\x0f\x61X\x7f\x61Z')
        self.send(service=b'\x0f')
        self.send(service=b'\x0f' + b'\x61x' * 15)
        field = dict(tag=3, bytes=1)
        self.assertEqual([(s['layout'], s['fields']) for s in self.shapes], [
            ('truncated', []), ('invalid', [dict(tag=0, bytes=1)]),
            ('invalid', [field, field]), ('invalid', [field]),
            ('truncated', [field]), ('truncated', []), ('invalid', [field] * 15)])
        self.assertEqual(self.shapes[0]['headerBytes'], 9)

    def test_unrelated_radios_oversized_and_nonshare_packets_are_ignored(self):
        self.callback(self.device, {'kCBAdvDataManufacturerData': b'\x7e\x02' + SENDER,
                                    'kCBAdvDataServiceData': {self.other: RECEIVER}}, -40)
        self.send(SENDER * 2, SENDER * 2)
        self.send(SENDER[:-1])  # A company code alone needs a recognized primary.
        self.send(b'\x0e\x00' + SENDER[2:], SENDER[:3] + b'\x01\0\0\0\0\x01' + SENDER[9:])
        self.send(HASH, RESPONSE)
        self.send(b'\x88bad', b'\x99unknown')
        self.assertFalse(self.shapes)
        self.send(SENDER, device=object())
        self.assertEqual(self.shapes, [dict(source='027d', kind='adva', length=16, headerBytes=9,
                                            layout='complete', fields=[dict(tag=0, bytes=6)])])

    def test_match_split_packets_in_either_order_without_extending_older_deadlines(self):
        self.send(RESPONSE)
        self.clock.monotonic.return_value = 1
        self.send(service=HASH)
        self.clock.monotonic.return_value = 9
        self.send(SENDER)
        self.assertEqual([s['kind'] for s in self.shapes], ['hash20', 'adva'])
        self.clock.monotonic.return_value = 17
        self.send(service=RESPONSE)
        self.clock.monotonic.return_value = 17.01
        self.send(HASH)
        self.assertEqual([s['source'] for s in self.shapes], ['fe35', '027d', 'fe35'])
        self.callback(None, {'kCBAdvDataServiceData': {self.key: RECEIVER}}, -33)
        self.callback(None, {'kCBAdvDataServiceData': {self.key: b'\x99unknown'}}, -33)
        self.assertEqual(len(self.shapes), 4)

    def test_pending_cache_is_bounded_by_packets_and_radios(self):
        self.send(RESPONSE)
        for _ in range(64):
            self.send(service=RESPONSE, device=object())
        self.send(SENDER)
        self.assertEqual([s['kind'] for s in self.shapes], ['adva'])
        self.clock.monotonic.return_value = 9
        for length in range(1, 6):
            self.send(service=b'\x0f' + bytes([0x60 + length]) + b'X' * length)
        self.send(SENDER)
        self.assertEqual([s['length'] for s in self.shapes], [16, 4, 5, 6, 7])

    def test_rate_limit_deduplicates_across_radios_and_packet_values(self):
        for count in range(128):
            self.send(SENDER[:-6] + bytes([count]) * 6, RESPONSE, device=object())
        self.assertEqual(len(self.shapes), 2)
        for length in range(1, 30):
            self.send(SENDER, b'\x0f' + bytes([0x60 + length]) + b'X' * length)
        self.assertEqual(len(self.shapes), 12)
        self.clock.monotonic.return_value = 59.99
        self.send(RECEIVER, HASH)
        self.assertEqual(len(self.shapes), 12)
        self.clock.monotonic.return_value = 60
        self.send(SENDER, RESPONSE)
        self.assertEqual(self.shapes[12:], self.shapes[:2])

    def test_existing_picker_delivery_is_unchanged_and_shape_is_opt_in(self):
        from discovery import _nearby_callback
        packet = {'kCBAdvDataServiceUUIDs': [self.key], 'kCBAdvDataManufacturerData': b'\x7d\x02' + SENDER,
                  'kCBAdvDataServiceData': {self.key: RESPONSE}}
        for enabled in (False, True):
            original, observe = Mock(), Mock()
            deliver = _nearby_callback(original, [self.key], observe,
                                       shape=self.shapes.append if enabled else None)
            deliver(self.device, packet, -40)
            original.assert_called_once_with(self.device, packet, -40)
            observe.assert_not_called()
            self.assertEqual(len(self.shapes), 2 if enabled else 0)

    async def test_handler_does_not_expand_scan_and_only_receive_observer_coalesces(self):
        from CoreBluetooth import CBCentralManagerScanOptionAllowDuplicatesKey
        from discovery import LiveScannerCoreBluetooth
        for picker, listen in ((False, False), (False, True), (True, True), (True, False)):
            manager = Mock(callbacks={}, wait_until_ready=AsyncMock(), start_scan=AsyncMock(), stop_scan=AsyncMock())
            with patch('bleak.backends.corebluetooth.scanner.CentralManagerDelegate', return_value=manager):
                scanner = LiveScannerCoreBluetooth(
                    None, ['FE35'], 'active', cb={}, nearby_shape=self.shapes.append,
                    nearby_diagnostic=Mock() if listen else None, nearby_callback=Mock() if picker else None)
                await scanner.start()
                await scanner.stop()
            services, options = manager.central_manager.scanForPeripheralsWithServices_options_.call_args.args
            self.assertEqual(services, None if listen or picker else [self.key])
            self.assertEqual(options[CBCentralManagerScanOptionAllowDuplicatesKey], picker or not listen)
        self.assertFalse(self.shapes)
