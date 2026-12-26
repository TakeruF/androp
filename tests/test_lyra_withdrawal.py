# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import base64
from dataclasses import FrozenInstanceError
import ipaddress
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import dns.exception
import dns.flags
import dns.message
from dns.rdtypes.ANY.TXT import TXT
import dns.rrset

from lyra_discovery import Candidate, Withdrawal, _advertisements, candidates, observe, parse_txt
from network_routes import LANAddress


LINK = SimpleNamespace(address='192.168.1.2', network=ipaddress.ip_network('192.168.1.0/24'),
                       interface='en0')
SENDER = ('192.168.1.3', 5353)
LOCAL = {LINK.address, '192.168.1.4'}
SHARE_ON = b'\x01\x01\x80'
SHARE_OFF = b'\x01\x01\x00'
PORT = b'\x0a\x03\x01\x13\x88'


def txt(*, instance='1234abcd', app_instance=None, kind=1, name=None, share=SHARE_ON,
        port=5000, medium=b'256', ttl=120, fields=None, extra=(), padding=b'', rdclass=1):
    body = bytes((0, 0, kind)) + bytes.fromhex(app_instance or instance)
    if fields is None:
        fields = share + b'\x0a\x03\x01' + port.to_bytes(2, 'big')
    if name is not None:
        fields += bytes((2, len(name))) + name
    strings = [b'AppData=' + base64.b64encode(body + fields) + padding,
               b'MediumType=' + medium, *extra]
    return dns.rrset.from_rdata(f'{instance}._lyra-mdns._udp.local.', ttl,
                                TXT(rdclass, dns.rdatatype.TXT, strings))


def packet(*answers, additional=(), authority=(), flags=dns.flags.QR):
    reply = dns.message.Message(id=0)
    reply.flags = flags
    reply.answer.extend(answers)
    reply.authority.extend(authority)
    reply.additional.extend(additional)
    return reply.to_wire()


def events(raw, sender=SENDER, link=LINK):
    return list(_advertisements(raw, sender, link, LOCAL))


class AccountRouteTests(unittest.TestCase):
    def test_nonpublic_route_is_withdrawn_from_public_discovery(self):
        raw = packet(txt(share=SHARE_OFF))
        self.assertEqual(list(candidates(raw, SENDER, LINK, LOCAL)), [])
        withdrawal, = events(raw)
        self.assertIsInstance(withdrawal, Withdrawal)
        self.assertIsInstance(withdrawal.account_candidate, Candidate)
        goodbye, = events(packet(txt(ttl=0, share=SHARE_OFF)))
        self.assertIsNone(goodbye.account_candidate)


def record_orders(first, second):
    for leading, trailing in ((first, second), (second, first)):
        yield packet(leading, trailing)
        yield packet(leading, additional=[trailing])


class LyraWithdrawalTests(unittest.TestCase):
    def test_negative_records_stay_out_of_positive_helpers(self):
        for rr in (txt(share=SHARE_OFF), txt(ttl=0)):
            with self.subTest(ttl=rr.ttl):
                self.assertIsNone(parse_txt(rr.name.labels[0], rr[0].strings, rr.ttl,
                                            SENDER, LINK, LOCAL))
                self.assertEqual(list(candidates(packet(rr), SENDER, LINK, LOCAL)), [])
                event, = events(packet(rr))
                self.assertIsInstance(event, Withdrawal)

    def test_unnamed_off_matches_only_the_same_route(self):
        off, = events(packet(txt(instance='1234ABCD', share=SHARE_OFF)))
        target, = events(packet(txt(name=b'Phone')))
        self.assertTrue(off.matches(target))
        with self.assertRaises(FrozenInstanceError):
            off.port = 6000
        self.assertNotIn(SENDER[0], repr(off))

        other_link = SimpleNamespace(address=LINK.address, network=LINK.network, interface='en1')
        for rr, sender, link in (
                (txt(instance='1234abce'), SENDER, LINK), (txt(kind=2), SENDER, LINK),
                (txt(medium=b'128'), SENDER, LINK), (txt(port=6000), SENDER, LINK),
                (txt(), ('192.168.1.5', 5353), LINK), (txt(), SENDER, other_link)):
            with self.subTest(rr=rr, sender=sender, interface=link.interface):
                other, = events(packet(rr), sender, link)
                self.assertFalse(off.matches(other))

    def test_same_interface_with_different_binding_is_a_separate_group(self):
        on = packet(txt(name=b'Phone'))
        off = packet(txt(share=SHARE_OFF))
        original, = events(on)
        old_withdrawal, = events(off)
        for address, network in (('192.168.1.6', LINK.network),
                                 (LINK.address, ipaddress.IPv4Network('192.168.1.0/25'))):
            with self.subTest(address=address, network=network):
                link = SimpleNamespace(address=address, network=network, interface=LINK.interface)
                current, = events(on, link=link)
                sibling, = events(packet(txt(name=b'Phone', medium=b'128')), link=link)
                withdrawal, = events(off, link=link)
                self.assertEqual((current.local_address, current.network), (address, network))
                self.assertNotIn(address, repr(current))
                self.assertEqual(current.peer_id, original.peer_id)
                self.assertEqual(current.lyra_group, sibling.lyra_group)
                self.assertNotEqual(current.lyra_group, original.lyra_group)
                self.assertTrue(withdrawal.matches(current))
                self.assertFalse(withdrawal.matches(original))
                self.assertFalse(old_withdrawal.matches(current))

    def test_malformed_or_incomplete_txt_cannot_withdraw(self):
        bad_fields = (
            ('missing share', PORT), ('missing port', SHARE_OFF),
            ('empty share', b'\x01\x00' + PORT), ('truncated port', SHARE_OFF + PORT[:-1]),
            ('duplicate share', SHARE_OFF + SHARE_ON + PORT),
            ('duplicate port', SHARE_OFF + PORT + PORT[:-1] + b'\x89'),
            ('bad label size', SHARE_OFF + PORT + b'\x02\x02X'),
            ('trailing tag', SHARE_OFF + PORT + b'\x23'),
        )
        for reason, fields in bad_fields:
            for ttl in (0, 120):
                with self.subTest(reason=reason, ttl=ttl):
                    self.assertEqual(events(packet(txt(fields=fields, ttl=ttl))), [])

        for options in (
                {'app_instance': '1234abce'}, {'kind': 0}, {'port': 1023},
                {'medium': b'384'}, {'extra': (b'mediumTYPE=128',)},
                {'extra': (b'appdata=AAAA',)}, {'padding': b'===='},
                {'ttl': 0x80000000}, {'rdclass': 3}):
            with self.subTest(options=options):
                self.assertEqual(events(packet(txt(share=SHARE_OFF, **options))), [])
        self.assertEqual(events(packet(txt(ttl=0x80000000))), [])

    def test_withdrawals_require_a_valid_on_link_response(self):
        goodbye = txt(ttl=0)
        raw = packet(goodbye)
        for sender in ((SENDER[0], 5354), ('192.168.2.3', 5353), ('192.168.1.4', 5353),
                       ('192.168.1.255', 5353), ('::1', 5353)):
            with self.subTest(sender=sender):
                self.assertEqual(events(raw, sender), [])
        for invalid in (raw[:-1], packet(goodbye, flags=0),
                        packet(goodbye, flags=dns.flags.QR | dns.flags.TC),
                        packet(authority=[goodbye])):
            self.assertEqual(events(invalid), [])

    def test_goodbye_ttl_does_not_affect_a_different_advertised_port(self):
        goodbye = txt(ttl=0, rdclass=0x8001)
        sibling = txt(port=6000, rdclass=0x8001)
        withdrawal, live = events(packet(additional=[goodbye, sibling]))
        self.assertIsInstance(withdrawal, Withdrawal)
        self.assertIsInstance(live, Candidate)
        self.assertEqual((live.port, live.ttl), (6000, 120))
        self.assertFalse(withdrawal.matches(live))

    def test_incomplete_or_mismatched_wire_ttls_drop_the_entire_packet(self):
        raw = packet(txt(ttl=0), txt(port=6000))
        for ttls in ((0,), (0, 120, 120), dns.exception.FormError()):
            with self.subTest(ttls=ttls):
                with patch('lyra_discovery._wire_txt_ttls', side_effect=[ttls]):
                    self.assertEqual(events(raw), [])

    def test_explicit_off_overrides_an_old_on_for_the_same_route(self):
        on = txt(name=b'Phone')
        live, = events(packet(on))
        for ttl in (0, 120):
            for order, raw in enumerate(record_orders(txt(share=SHARE_OFF, ttl=ttl), on)):
                with self.subTest(ttl=ttl, order=order):
                    off, = events(raw)
                    self.assertIsInstance(off, Withdrawal)
                    self.assertTrue(off.matches(live))
                    self.assertEqual(list(candidates(raw, SENDER, LINK, LOCAL)), [])

    def test_goodbye_with_sharing_on_keeps_the_same_route_readvertisement(self):
        on = txt(name=b'Phone', ttl=30)
        live, = events(packet(on))
        for order, raw in enumerate(record_orders(txt(ttl=0), on)):
            with self.subTest(order=order):
                self.assertEqual(events(raw), [live])
                self.assertEqual(list(candidates(raw, SENDER, LINK, LOCAL)), [live])

    def test_explicit_off_for_a_different_port_keeps_the_live_route(self):
        on = txt(name=b'Phone')
        off = txt(share=SHARE_OFF, port=6000)
        live, = events(packet(on))
        withdrawal, = events(packet(off))
        self.assertFalse(withdrawal.matches(live))
        for order, raw in enumerate(record_orders(off, on)):
            with self.subTest(order=order):
                self.assertCountEqual(events(raw), [live, withdrawal])

    def test_malformed_off_does_not_override_a_live_route(self):
        on = txt(name=b'Phone')
        live, = events(packet(on))
        for off in (txt(share=SHARE_OFF, padding=b'===='), txt(fields=SHARE_OFF + PORT[:-1])):
            for order, raw in enumerate(record_orders(off, on)):
                with self.subTest(order=order, off=off):
                    self.assertEqual(events(raw), [live])


class LyraObserveWithdrawalTests(unittest.IsolatedAsyncioTestCase):
    async def test_callback_delivers_off_goodbye_and_renewed_advertisement(self):
        on = packet(txt(name=b'Phone'))
        goodbye_packet = packet(txt(ttl=0))
        received = [(raw, SENDER) for raw in (on, goodbye_packet[:-1], packet(txt(share=SHARE_OFF)),
                                               on, goodbye_packet, on)]
        delivered = []
        loop = asyncio.get_running_loop()
        with (patch('network_routes.interfaces', return_value=[LINK]),
              patch('network_routes.bind_interface'), patch('lyra_discovery.socket.socket'),
              patch.object(loop, 'sock_sendto', new_callable=AsyncMock),
              patch.object(loop, 'sock_recvfrom', side_effect=[*received, OSError()]),
              patch('lyra_discovery.asyncio.sleep', side_effect=asyncio.CancelledError)):
            with self.assertRaises(asyncio.CancelledError):
                await observe(delivered.append)

        first, off, restarted, goodbye, final = delivered
        self.assertIsInstance(first, Candidate)
        self.assertIsInstance(off, Withdrawal)
        self.assertIsInstance(restarted, Candidate)
        self.assertIsInstance(goodbye, Withdrawal)
        self.assertIsInstance(final, Candidate)
        self.assertTrue(off.matches(first))
        self.assertTrue(goodbye.matches(restarted))
        self.assertEqual((first.peer_id, first.lyra_group), (restarted.peer_id, restarted.lyra_group))
        self.assertEqual(restarted, final)

    async def test_shared_interface_uses_one_binding_for_each_overlapping_sender(self):
        alias = LANAddress('en0', '192.168.1.10', LINK.network)
        narrower = LANAddress('en0', '192.168.1.130', ipaddress.IPv4Network('192.168.1.128/25'))
        disjoint = LANAddress('en0', '192.168.2.2', ipaddress.IPv4Network('192.168.2.0/24'))
        other_interface = LANAddress('en1', '192.168.1.1', LINK.network)
        common = [('192.168.1.3', LINK), ('192.168.1.128', LINK), ('192.168.1.200', narrower)]
        for fourth, extra in ((disjoint, [('192.168.2.3', disjoint)]),
                              (other_interface, [(host, other_interface) for host, _ in common])):
            with self.subTest(fourth=fourth):
                links = [alias, narrower, LINK, fourth]
                routes = common + extra
                on, off = packet(txt()), packet(txt(share=SHARE_OFF))
                received = [(raw, (host, 5353)) for host in sorted({host for host, _ in routes})
                            for raw in (on, off)]
                sockets = [MagicMock() for _ in links]
                incoming = {sock.__enter__.return_value: iter(received) for sock in sockets}

                def receive(sock, _size):
                    item = next(incoming[sock], None)
                    if item is None:
                        raise OSError
                    return item

                delivered = []
                loop = asyncio.get_running_loop()
                with (patch('network_routes.interfaces', return_value=links),
                      patch('network_routes.bind_interface'),
                      patch('lyra_discovery.socket.socket', side_effect=sockets),
                      patch.object(loop, 'sock_sendto', new_callable=AsyncMock),
                      patch.object(loop, 'sock_recvfrom', side_effect=receive),
                      patch('lyra_discovery.asyncio.sleep', side_effect=asyncio.CancelledError)):
                    with self.assertRaises(asyncio.CancelledError):
                        await observe(delivered.append)

                self.assertCountEqual(
                    [(type(event), event.host, event.interface, event.local_address) for event in delivered],
                    [(event, host, link.interface, link.address) for host, link in routes
                     for event in (Candidate, Withdrawal)])
