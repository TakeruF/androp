# SPDX-License-Identifier: GPL-3.0-only
"""No devices, sockets, account data or network switching. Synthetic inputs."""

from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_ble import decode_number, encode_field, encode_number
from honor_route import (
    Endpoint, Offer, Route, inspect_response, route_after_attempts,
    same_subnet, select_version, version_request,
)


MASK = '255.255.255.0'
HALF = '255.255.255.128'
ZERO = '0.0.0.0'
WIFI = ('192.0.2.20', MASK)
AP = ('198.51.100.20', MASK)
OFFER = Offer(Endpoint('192.0.2.10', MASK, 53442), Endpoint('198.51.100.10', MASK, 53442))


class HonorRouteTests(unittest.TestCase):
    def test_ccmp_intersection_and_full_response(self):
        self.assertEqual(version_request(), bytes.fromhex('8b850102030406'))
        for offered, version in [([4, 6, 5, 1], 6), ([5, 4, 3], 4), ([3, 2, 1], 3),
                                 ([5, 7], None), ([4, 6, 4, 255], 6)]:
            result = select_version(encode_field(11, bytes(offered)), reply=False)
            self.assertEqual(result, (version, bytes.fromhex('8c850102030406') if version else b''))
            reply = encode_field(12, bytes(offered))
            if version in (4, 6):
                self.assertEqual(select_version(reply, reply=True), (version, b''))
            else:
                with self.assertRaises(ValueError):
                    select_version(reply, reply=True)

    def test_invalid_or_mixed_versions(self):
        request = version_request()
        for payload in (b'', b'\x8b', request[:-1], request * 2, encode_field(12, b'\4'),
                        encode_field(11, b''), encode_field(11, b'\6' * 257)):
            with self.assertRaises(ValueError):
                select_version(payload, reply=False)

    def test_subnet_vectors(self):
        a, b, c = '192.0.2.10', '192.0.2.20', '192.0.2.130'
        cases = [(a, MASK, b, MASK), (a, MASK, '192.0.3.20', MASK), (a, HALF, b, MASK),
                 (a, HALF, c, MASK), (a, MASK, c, HALF), (ZERO, MASK, b, MASK), (a, ZERO, b, ZERO)]
        self.assertEqual(''.join(str(int(same_subnet(*case))) for case in cases), '1011000')

    def test_oem_channel5_vector_and_all_truncations(self):
        wire = OFFER.encode()
        self.assertEqual(len(wire), 76)
        self.assertEqual(sha256(wire).hexdigest(),
                         'bf387e7a174e82abf34fc3f43cfdc28616e35183dc5f2427234dd04148f2c144')
        for size in range(len(wire)):
            with self.assertRaises(ValueError):
                Offer.decode(wire[:size])
        for offer in (OFFER, Offer(), Offer(wifi=OFFER.wifi, heif=True), Offer(ap=OFFER.ap)):
            self.assertEqual(Offer.decode(offer.encode()), offer)
            self.assertNotIn('192.0.2', repr(offer))

    def test_reject_invalid_endpoints_and_commands(self):
        for ip, mask in [(ZERO, MASK), ('local.test', MASK), ('::1', MASK), ('192.0.2.1', ZERO),
                         ('192.0.2.1', '255.0.255.0'), ('192.0.2.1', '24')]:
            with self.assertRaises(ValueError):
                Endpoint(ip, mask, 53442)
        for port in (0, -1, 65536, True, 12.5):
            with self.assertRaises(ValueError):
                Endpoint(*WIFI, port)
        with self.assertRaises(ValueError):
            Offer(OFFER.wifi, Endpoint(*AP, 53443))
        wifi, ap = OFFER.wifi.field(8), OFFER.ap.field(9)
        for value in (wifi + wifi, ap + wifi, encode_field(7, b'foo'), encode_field(8, b'\xff'),
                      wifi.replace(b'53442', b'00005'), wifi.replace(b'53442', b'-1234')):
            with self.assertRaises(ValueError):
                Offer.decode(encode_field(1, bytes.fromhex('e56d158685') + encode_field(5, value)))
        wire = OFFER.encode()
        for corrupt in (wire + wire, wire.replace(b'\x85\x85', b'\x83\x85'),
                        wire.replace(b'\xe5', b'\xe6'), wire.replace(b'\x6d', b'\x6e')):
            with self.assertRaises(ValueError):
                Offer.decode(corrupt)

    def test_only_tcp_success_selects_the_existing_network(self):
        self.assertEqual(list(OFFER.candidates(wifi=WIFI, ap=AP)),
                         [(OFFER.wifi, WIFI[0]), (OFFER.ap, AP[0])])
        same = ('192.0.2.21', MASK)
        self.assertEqual(list(OFFER.candidates(wifi=WIFI, ap=same)), [(OFFER.wifi, WIFI[0])])
        for outcomes, expected in [([False, True], Route.WLAN), ([True], Route.WLAN),
                                   ([False, False], Route.AP_STA)]:
            self.assertEqual(route_after_attempts(OFFER, wifi=WIFI, ap=AP, connected=outcomes), expected)
        self.assertEqual(route_after_attempts(OFFER, connected=[]), Route.AP_STA)
        for invalid in ([], [True, False], [1], [False]):
            with self.assertRaises(ValueError):
                route_after_attempts(OFFER, wifi=WIFI, ap=AP, connected=invalid)

    def test_response_and_optional_echo(self):
        ok = encode_field(5, encode_number(12) + encode_number(1500))
        echo = OFFER.encode()[6:] + OFFER.encode()[2:6]
        for suffix in (b'', echo):
            self.assertEqual(inspect_response(encode_field(2, b'\x85' + ok + suffix), OFFER), Route.WLAN)
        fallback = encode_field(5, encode_number(13) + encode_number(0))
        self.assertEqual(inspect_response(encode_field(2, b'\x85' + fallback), OFFER), Route.AP_STA)
        for reason in (2, 15, 16, 255):
            response = encode_field(2, b'\x85' + encode_number(reason))
            self.assertEqual(inspect_response(response, OFFER), reason)
        for bad in (b'\x85' + ok + echo[:-1], b'\x85' + ok[:-1], b'\x83' + ok, b'\x85\x8c',
                    b'\x85' + encode_field(5, b'\x8c'), b'\x85' + ok + echo.replace(b'53442', b'53443')):
            with self.assertRaises(ValueError):
                inspect_response(encode_field(2, bad), OFFER)

    def test_complete_resource_integer_required(self):
        for wire in (b'', b'\x00', b'\x00\x80', b'\x01\x02\x03\x04'):
            with self.assertRaises(ValueError):
                decode_number(wire)
