# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic, offline checks: no captured data, network or device required."""

import contextlib
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_discovery import HONOR_DISCOVERY_PORT, is_honor_discovery_request


# CoAP v1 NON GET, message ID 0x1234, zero-byte token, 14-byte Uri-Path.
HEADER = b'\x50\x01\x12\x34'
PATH = b'\xbd\x01share_discover'
PHONE = b'050E00000000'
EXTRA = b'030F0000031E0000'
LAN = b'047F710101'


def request(body=PHONE + LAN, *, options=PATH, token=b''):
    header = bytes([0x50 + len(token)]) + HEADER[1:]
    return header + token + options + b'\xff' + body


class HonorDiscoveryTests(unittest.TestCase):
    def test_phone_request_with_optional_advertisements_and_tokens(self):
        self.assertEqual(HONOR_DISCOVERY_PORT, 5700)
        for length in range(9):
            token = b'\xff' * length
            for body in (PHONE + LAN, (PHONE + EXTRA + LAN).lower(),
                         PHONE + b'087F70010071020304'):
                with self.subTest(length=length, body=body):
                    self.assertIs(is_honor_discovery_request(request(body, token=token)), True)

    def test_no_identifiers_or_payload_are_returned_or_printed(self):
        # Tag 0x0f holds opaque data. Its value is irrelevant for detection.
        body = PHONE + b'0A0F' + b'synthetic'.hex().encode() + LAN
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertIs(is_honor_discovery_request(request(body)), True)
            self.assertIs(is_honor_discovery_request(request(body + b'!')), False)
        self.assertEqual(output.getvalue(), '')

    def test_empty_name_record_followed_by_device_record(self):
        # DiscoverAdvertiser f0 (BKQ) / e0 (FAP) with no BT name or extras.
        device = b'161EF4' + b'00' * 20
        packet = request(PHONE + b'010F' + device + LAN)
        self.assertTrue(is_honor_discovery_request(packet))
        for n in range(len(packet)):
            self.assertFalse(is_honor_discovery_request(packet[:n]))
        for records in (b'010F', b'010F011E', b'010F021E00', b'010F010F' + device,
                        b'020F00' + device, b'000F' + device, device + b'010F', b'017F'):
            with self.subTest(records=records):
                self.assertFalse(is_honor_discovery_request(request(PHONE + records + LAN)))

    def test_reject_every_truncation(self):
        full = request(PHONE + EXTRA + LAN, token=b'\x10\x11')
        for end in range(len(full)):
            with self.subTest(end=end):
                self.assertFalse(is_honor_discovery_request(full[:end]))

    def test_reject_wrong_message_and_coap_response(self):
        for lead in (b'\x10\x01', b'\x90\x01', b'\x40\x01', b'\x60\x01',
                     b'\x70\x01', b'\x50\x00', b'\x50\x02', b'\x50\x45'):
            with self.subTest(lead=lead):
                self.assertFalse(is_honor_discovery_request(lead + request()[2:]))
        self.assertFalse(is_honor_discovery_request(request(token=b'012345678')))
        self.assertFalse(is_honor_discovery_request(None))

    def test_reject_options_outside_the_known_request_shape(self):
        for options in (b'', b'\xbd', b'\xbd\x02device_discover',
                        b'\xbd\x01share_discover\x00', b'\xbd\x01SHARE_DISCOVER',
                        b'\xad\x01share_discover', b'\xbfshare_discover',
                        PATH + b'\x0d\x01share_discover', PATH + b'\x41a',
                        b'\x00' + PATH):
            with self.subTest(options=options):
                self.assertFalse(is_honor_discovery_request(request(options=options)))
        self.assertFalse(is_honor_discovery_request(HEADER + PATH + PHONE + LAN))
        self.assertFalse(is_honor_discovery_request(HEADER + b'\xff' + request()))

    def test_reject_bad_advertisements_and_pc_direction(self):
        for body in (b'', b'not hex', PHONE + b' ' + LAN, PHONE + LAN + b'00',
                     bytes.fromhex((PHONE + LAN).decode()), b'7F0457000000',
                     b'040E000000' + LAN, b'060E00000000' + LAN, b'FF0E' + LAN,
                     PHONE + PHONE + LAN, PHONE + b'000F' + LAN,
                     PHONE + b'03330000' + LAN, PHONE + b'037F7101',
                     PHONE + EXTRA + EXTRA + LAN, PHONE + b'037F7100',
                     PHONE + b'047FF10100', PHONE + b'047F710001',
                     PHONE + b'047F710200', PHONE + b'047F010101',
                     PHONE + b'047F710100' + LAN, PHONE + EXTRA * 140 + LAN):
            with self.subTest(prefix=body[:24]):
                self.assertFalse(is_honor_discovery_request(request(body)))


class HonorAppleTests(unittest.TestCase):
    def test_apple_name_needs_both_service_and_supported_layout(self):
        from honor_discovery import HONOR_UUID, classify_honor_ble
        raw = bytes.fromhex('7f04170141424c6162').decode()
        self.assertEqual(classify_honor_ble([HONOR_UUID.upper()], raw), 'ble_honor_fcf8_name')
        mobile = bytes.fromhex('7f04120141424c6162').decode()
        self.assertEqual(classify_honor_ble([HONOR_UUID], mobile), 'ble_honor_fcf8_name')
        self.assertEqual(classify_honor_ble([HONOR_UUID], mobile[:6]), 'ble_honor_fcf8')
        self.assertIsNone(classify_honor_ble([], mobile))
        self.assertIsNone(classify_honor_ble([], raw))
        for value in (None, '', raw[:6], raw[:6] + ' ', raw + '\x00', raw[1:], raw + '\ud800',
                      raw.replace('\x17', '\x16'), raw.replace('\x04', '\x05'), raw[:6] + '米'*90):
            self.assertEqual(classify_honor_ble([HONOR_UUID], value), 'ble_honor_fcf8')


if __name__ == '__main__':
    unittest.main()
