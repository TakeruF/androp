# SPDX-License-Identifier: GPL-3.0-only
"""Offline control for HONOR discovery direction. See honor-lan-entry.md."""
from ipaddress import ip_network
from itertools import product
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from honor_native import _Search, signals
from network_routes import LANAddress


def synthetic_body(device, band, wlan, scope):
    # DiscoverAdvertiser.e0, plain variant with no optional capabilities.
    # All values are synthetic. Both business masks start empty.
    flags = bytes((0x80 | device, band | 1))
    primary = flags + bytes(6) + b'\x06' + bytes(range(1, 7))
    name = b'\x63Lab'
    digest = b'\xf4' + bytes(range(20))
    fields = b'\x71\x01' + bytes([wlan]) + b'\x70\x01\0\x72\x05HONOR\x74\x01' + bytes([scope])
    records = ((14, primary), (15, name), (30, digest), (127, fields))
    raw = b''.join(bytes((1 + len(data), tag)) + data for tag, data in records)
    return raw.hex().upper().encode('ascii')


class DiscoveryDirection(unittest.TestCase):
    def test_outgoing_get_uses_local_band_even_with_overlapping_channel_numbers(self):
        link = LANAddress('en0', '192.168.88.4', ip_network('192.168.88.0/24'))
        for channel, expected in ((None, 1), ((5, 0), 1), ((5, 1), 1),
                                  ((36, 2), 0), ((5, 3), 0)):
            with self.subTest(channel=channel):
                sock = Mock(spec=['sendto', 'setsockopt'])
                sock.sendto.side_effect = lambda packet, target: len(packet)
                search = _Search(lambda: 1)
                self.assertTrue(search.sync(link, 0))
                search.send(sock, 0, lambda _: None, [link], channel=channel)
                packet, target = sock.sendto.call_args.args
                self.assertEqual(target, ('192.168.88.255', 5700))
                self.assertEqual(packet[:2], b'\x58\x01')
                self.assertEqual(packet[12:29], b'\xbd\x01share_discover\xff')
                body = bytes.fromhex(packet[29:].decode('ascii'))
                self.assertEqual(body[9:12], bytes((0x71, 1, expected)))
                self.assertEqual(signals(packet), ('lan_honor_apple_query',))

    def test_identical_body_for_query_and_response(self):
        token = b'\xffsample!'
        for device, band, wlan, scope in product((0, 4, 5), (0, 128), range(4), (0, 4)):
            with self.subTest(device=device, band=band, wlan=wlan, scope=scope):
                body = synthetic_body(device, band, wlan, scope)
                query = b'\x58\x01\x00\x01' + token + b'\xbd\x01share_discover\xff' + body
                reply = b'\x58\x45\x00\x02' + token + b'\xff' + body
                # Even a matching token in a GET does not make it a reply.
                expected = ('lan_honor_query',)
                if scope:
                    expected += ('lan_honor_only_shared',)
                if wlan in (0, 1):
                    expected += ('lan_honor_phone_search',)
                self.assertEqual(signals(query, token), expected)
                self.assertEqual(signals(query), expected)
                self.assertEqual(signals(reply, token), ('lan_honor_response',
                                 'lan_honor_limited' if scope else 'lan_honor_peer'))
                self.assertEqual(signals(reply, token[::-1]), ('lan_honor_response',))
                self.assertEqual(signals(reply), ('lan_honor_response',))
                self.assertFalse(signals(query[:-2], token))
                self.assertFalse(signals(reply[:-2], token))

    def test_only_an_unrestricted_station_reply_can_prompt_a_recheck(self):
        link = LANAddress('en0', '192.168.88.4', ip_network('192.168.88.0/24'))
        phone = '192.168.88.5'
        for wlan, scope, reply in product(range(4), (0, 4), (False, True)):
            with self.subTest(wlan=wlan, scope=scope, reply=reply):
                sock = Mock(spec=['sendto', 'setsockopt'])
                sock.sendto.side_effect = lambda packet, target: len(packet)
                events = []
                search = _Search(lambda: 1)
                self.assertTrue(search.sync(link, 0))
                search.send(sock, 0, events.append, [link])
                body = synthetic_body(0, 128, wlan, scope)
                header = b'\x58\x45' if reply else b'\x58\x01'
                path = b'' if reply else b'\xbd\x01share_discover'
                packet = header + b'\x00\x02' + search.token + path + b'\xff' + body
                search.receive(packet, phone, 0.1, events.append)
                if search.sync(link, 1):
                    search.send(sock, 1, events.append, [link])
                recheck = reply and not scope and wlan in (0, 1)
                self.assertEqual(sock.sendto.call_count, 2 if recheck else 1)
                self.assertEqual('lan_honor_recheck' in events, recheck)
                self.assertEqual('honor_limited' in search.visible, bool(scope))
                self.assertNotIn('lan_honor_rechecked', events)


if __name__ == '__main__':
    unittest.main()
