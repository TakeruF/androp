# SPDX-License-Identifier: GPL-3.0-only
"""Offline CoAP fixtures. No real names, tokens, identifiers or radio traffic."""

import contextlib
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_discovery import classify_honor_lan, is_honor_discovery_request


PATH = b'\xbd\x01share_discover'
PHONE = bytes.fromhex('050e00000000 047f710101')
CONTROL = bytes.fromhex('57004142')
PLATFORM = bytes.fromhex('700102 710103 7205') + b'Apple'
OPTIONAL = b'\x75\x04test'
OPAQUE = b'\x73\x03xyz'


def mac(fields=PLATFORM + OPAQUE, *, control=CONTROL, name=b'Lab'):
    return bytes([0x7f, len(control + fields)]) + control + fields + name


def packet(body, *, reply=False, token=b'', upper=False):
    header = bytes([0x50 + len(token), 0x45 if reply else 1, 0x12, 0x34])
    payload = body.hex().encode('ascii')
    return (header + token + (b'' if reply else PATH) + b'\xff'
            + (payload.upper() if upper else payload))


class HonorAppleLanTests(unittest.TestCase):
    def test_both_directions_and_legacy_predicate(self):
        for body, query, response in ((PHONE, 'query', 'response'),
                                      (mac(), 'apple_query', 'apple_response'),
                                      (mac(PLATFORM + OPTIONAL + OPAQUE),
                                       'apple_query', 'apple_response')):
            for length in range(9):
                token = b'\xff' * length
                req = packet(body, token=token, upper=True)
                resp = packet(body, reply=True, token=token)
                self.assertEqual(classify_honor_lan(req), query)
                self.assertEqual(classify_honor_lan(resp), response)
                self.assertEqual(classify_honor_lan(resp + b'\0'), response)
                self.assertIs(is_honor_discovery_request(req), query == 'query')
                self.assertFalse(is_honor_discovery_request(resp))

    def test_control_wlan_and_utf8_boundaries(self):
        for wlan in range(6):
            fields = PLATFORM[:5] + bytes([wlan]) + PLATFORM[6:] + OPAQUE
            body = mac(fields, control=b'\x57\x01\x7f\x00', name=('例' * 6 + 'ab').encode())
            self.assertEqual(classify_honor_lan(packet(body)), 'apple_query')
        for name in (b'', b' ', b'\0', b'a\0b', b'\xff', ('例' * 7).encode()):
            self.assertIsNone(classify_honor_lan(packet(mac(name=name))))
        for control in ('17004142', '56004142', '57024142', '57008042', '570041ff'):
            self.assertIsNone(classify_honor_lan(packet(mac(control=bytes.fromhex(control)))))

    def test_wrong_tags_lengths_and_non_apple_tlvs(self):
        for fields in (b'', PLATFORM, PLATFORM + OPTIONAL,
                       PLATFORM + OPAQUE + OPTIONAL, PLATFORM + OPTIONAL * 2 + OPAQUE,
                       PLATFORM + b'\x75\x00' + OPAQUE, PLATFORM + OPAQUE * 2,
                       PLATFORM + b'\x73\x00', PLATFORM + b'\x73\x04xyz',
                       PLATFORM + b'\x75\xff', PLATFORM + b'\x74\x01a',
                       PLATFORM.replace(b'Apple', b'APPLE') + OPAQUE,
                       PLATFORM.replace(b'\x72\x05', b'\x72\x04') + OPAQUE,
                       PLATFORM.replace(b'\x71\x01\x03', b'\x71\x01\x06') + OPAQUE,
                       PLATFORM.replace(b'\x70\x01\x02', b'\x70\x01\x01') + OPAQUE):
            for reply in (False, True):
                self.assertIsNone(classify_honor_lan(packet(mac(fields), reply=reply)))
        body = mac()
        for size in (0, body[1] - 1, body[1] + 1, len(body) - 2, 255):
            self.assertIsNone(classify_honor_lan(packet(bytes([0x7f, size]) + body[2:])))
        self.assertIsNone(classify_honor_lan(packet(bytes.fromhex('7f04170141424c6162'))))

    def test_every_truncation_with_one_byte_name(self):
        for reply in (False, True):
            full = packet(mac(name=b'A'), token=b'\xffab', reply=reply)
            for end in range(len(full)):
                self.assertIsNone(classify_honor_lan(full[:end]))

    def test_strict_coap_and_hex_boundaries(self):
        req = packet(mac())
        resp = packet(mac(), reply=True)
        for data in (None, '', bytearray(req), req + b'\0', req + b'\n',
                     resp + b'\0\0', resp + b'00', resp + b'\n', resp + b' ',
                     resp + b'ff' * 1024, resp[:5] + b'\0' + resp[5:],
                     req[:4] + resp[4:], resp[:4] + req[4:],
                     req.replace(PATH, b'\xbd\x02device_discover'), b'\x50\x02' + req[2:],
                     resp.replace(b'\xff', b'\xc0\xff'), b'\x50\x44' + resp[2:],
                     b'\x60' + resp[1:], b'\x40' + resp[1:], b'\x90' + req[1:],
                     packet(mac(), token=b'a' * 9), packet(mac(), token=b'a' * 9, reply=True)):
            self.assertIsNone(classify_honor_lan(data))

    def test_returns_only_fixed_code_without_logging(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            data = packet(mac(PLATFORM + OPTIONAL + OPAQUE, name=b'Synthetic'),
                          reply=True, token=b'Sample')
            self.assertEqual(classify_honor_lan(data), 'apple_response')
            self.assertIsNone(classify_honor_lan(data + b'?'))
        self.assertEqual(output.getvalue(), '')


if __name__ == '__main__':
    unittest.main()
