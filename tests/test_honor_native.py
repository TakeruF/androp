# SPDX-License-Identifier: GPL-3.0-only
"""Offline recipient discovery. All reads use local synthetic packets."""
import asyncio
import errno
import ipaddress
from itertools import product
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import honor_native as native
from network_routes import LANAddress


def query(*, token=b'', flags=b'\x04', extra=b'', brand=b'HONOR', wlan=1, reply=False,
          empty_name=False, primary=b'\x06ABCDEF', names=b'\x63Lab'):
    fields = bytes([0x71, 1, wlan, 0x70, 1, 0, 0x72, 5]) + brand + extra + b'\x74\x01' + flags
    if reply:
        # DiscoverAdvertiser.e0: compact DeviceId, BtName and Device_Hash.
        names = b'' if empty_name else names
        name_record = b'' if names is None else bytes([1 + len(names), 15]) + names
        records = (bytes([9 + len(primary), 14, 128, 129]) + bytes(6) + primary
                   + name_record + b'\x16\x1e\xf4' + bytes(20))
    else:
        # Deliberately unknown origin for the receiver's compatibility tests.
        name_record = b'\x01\x0f\x16\x1e\xf4' + bytes(20) if empty_name else b'\x08\x0fprivate'
        records = b'\x05\x0e\x01\x01\x01\x01' + name_record
    body = records + bytes([len(fields) + 1, 0x7f]) + fields
    header = bytes([0x50 + len(token), 0x45 if reply else 1, 0xff, 0x11])
    return header + token + (b'' if reply else b'\xbd\x01share_discover') + b'\xff' + body.hex().encode()


def lan(index):
    return LANAddress('en' + str(index), f'192.168.{index}.3', ipaddress.ip_network(f'192.168.{index}.0/24'))


class HonorNativeSignals(unittest.TestCase):
    def test_active_query_matches_mac_shape_and_uses_only_per_picker_identity(self):
        for invalid in (False, 2, 3, -1, 256, '1', None):
            with self.assertRaises(ValueError):
                native.mac_advertisement(wlan=invalid)
        adv = native.mac_advertisement()
        self.assertEqual(adv[:22], bytes.fromhex('7f195700000170010271010172054170706c65730602'))
        self.assertEqual(adv[27:], b'anDrop')
        self.assertNotEqual(adv, native.mac_advertisement())
        first, token = native.discovery_request(adv)
        second, next_token = native.discovery_request(adv)
        self.assertEqual(len(token), 8)
        self.assertEqual(first[:2], b'\x58\x01')
        self.assertEqual(first[4:12], token)
        self.assertEqual(first[12:], b'\xbd\x01share_discover\xff' + adv.hex().upper().encode())
        self.assertNotEqual(token, next_token)
        self.assertEqual(first[12:], second[12:])
        self.assertEqual(native.signals(first, token), ('lan_honor_apple_query',))
        apple_reply = b'\x58\x45' + first[2:12] + b'\xff' + adv.hex().encode() + b'\0'
        self.assertEqual(native.signals(apple_reply, token), ('lan_honor_apple_response',))

    def test_phone_response_requires_full_token_exact_fields_and_known_scope(self):
        token = b'\xff\x00secret'
        packet = query(reply=True, token=token, flags=b'\0', extra=b'\x75\x03abc')
        plain = ('lan_honor_response',)
        self.assertEqual(native.signals(packet + b'\0', token), plain + ('lan_honor_peer',))
        self.assertEqual(native.signals(query(reply=True, token=token), token), plain + ('lan_honor_limited',))
        for other in [None, token[1:], token[::-1]]:
            self.assertEqual(native.signals(packet, other), plain)
        for change in ({'flags': b'\x05'}, {'wlan': 4}, {'brand': b'Other'}, {'extra': b'\x73\x01!'}):
            self.assertEqual(native.signals(query(reply=True, token=token, **change), token), plain)
        self.assertEqual(native.signals(query(reply=True, token=token[:7]), token), plain)
        for n in range(len(packet)):
            self.assertFalse(native.signals(packet[:n], token))

    def test_bounded_search_expires_on_close_reopen_and_route_change(self):
        sock = Mock()
        sock.sendto.side_effect = lambda packet, dest: len(packet)
        current = None
        search = native._Search(lambda: current)
        self.assertFalse(search.sync(lan(1), 1))
        current = 1
        for now in (2, 7, 12):
            self.assertTrue(search.sync(lan(1), now))
            self.assertIsNone(search.token)
            search.send(sock, now, lambda _: None)
            self.assertIsNotNone(search.token)
            self.assertFalse(search.sync(lan(1), now + 4.5))
        self.assertFalse(search.sync(lan(1), 17))
        self.assertFalse(search.sync(lan(1), 80))
        self.assertIsNone(search.token)
        self.assertIsNone(search.advertisement)
        self.assertEqual(sock.sendto.call_count, 3)
        self.assertEqual(len({c.args[0][12:] for c in sock.sendto.call_args_list}), 1)
        current = 2
        self.assertTrue(search.sync(lan(1), 81))
        search.send(sock, 81, lambda _: None)
        self.assertNotEqual(sock.sendto.call_args_list[0].args[0][12:], sock.sendto.call_args.args[0][12:])
        current = 3
        self.assertTrue(search.sync(lan(1), 82))
        self.assertIsNone(search.token)
        search.send(sock, 82, lambda _: None)
        self.assertFalse(search.sync(lan(2), 83))
        self.assertIsNone(search.token)
        self.assertFalse(search.sync(lan(1), 88))
        current = None
        self.assertFalse(search.sync(lan(1), 89))

    def test_limited_scope_requires_exact_android_fields(self):
        limited = ('lan_honor_query', 'lan_honor_only_shared', 'lan_honor_phone_search')
        for length in range(9):
            self.assertEqual(native.signals(query(token=b'\xff' * length)), limited)
        self.assertEqual(native.signals(query(extra=b'\x75\x07private')), limited)
        for wlan in (0, 1):
            self.assertEqual(native.signals(query(wlan=wlan, flags=b'\0')),
                             ('lan_honor_query', 'lan_honor_phone_search'))
        for wlan in (2, 3):
            self.assertEqual(native.signals(query(wlan=wlan)), limited[:2])
        for change in ({'flags': b'\x05'}, {'wlan': 4}, {'brand': b'Other'},
                       {'extra': b'\x73\x01\x00'}, {'extra': b'\x75\x01!\x75\x01!'}):
            self.assertEqual(native.signals(query(**change)), ('lan_honor_query',))
        self.assertEqual(native.signals(query(reply=True)), ('lan_honor_response',))

    def test_truncated_unknown_or_embedded_data_does_not_count(self):
        raw = query(token=b'\xff\x00')
        for n in range(len(raw)):
            self.assertFalse(native.signals(raw[:n]))
        for bad in (None, b'\xff' + raw, raw + b'00', raw.replace(b'share_discover', b'other_discover')):
            self.assertFalse(native.signals(bad))

    def test_socket_is_exclusive_bound_to_selected_interface_and_never_sends(self):
        with patch.object(native.socket, 'socket') as make, patch.object(native, 'bind_interface') as bind:
            sock = native._listener(lan(1))
            bind.assert_called_once_with(sock, 'en1')
            sock.bind.assert_called_once_with(('', 5700))
            sock.setsockopt.assert_not_called()
            sock.sendto.assert_not_called()
            sock.setblocking.assert_called_once_with(False)
            make.return_value.bind.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                native._listener(lan(1))
            sock.close.assert_called_once()


class HonorVisibility(unittest.TestCase):
    def setUp(self):
        self.session = 1
        self.events, self.views = [], []
        self.sock = Mock()
        self.sock.sendto.side_effect = lambda request, dest: len(request)
        self.search = native._Search(lambda: self.session, lambda s, labels: self.views.append((s, labels)))
        self.a, self.b = '192.168.1.8', '192.168.1.9'
        self.tick(0)
        self.first = self.search.token

    def tick(self, now, links=None):
        if self.search.sync(lan(1), now, self.events.append):
            self.search.send(self.sock, now, self.events.append, [lan(1)] if links is None else links)

    def phone(self, address, now, *, token=None, limited=False, **extra):
        self.search.sync(lan(1), now, self.events.append)
        packet = query(token=token if token is not None else self.search.token, reply=True,
                       flags=b'\x04' if limited else b'\x00', **extra)
        self.search.receive(packet, address, now, self.events.append)

    def test_followup_changes_visibility_only_for_current_source_and_token(self):
        self.phone(self.a, .1, limited=True)
        self.phone(self.a, .2)  # same round cannot lift the restriction
        self.tick(1)
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.assertEqual(self.views, [(1, {'honor_limited'})])
        self.tick(5)
        self.phone(self.a, 5.1)
        self.phone(self.b, 5.2, limited=True)
        self.assertIn('lan_honor_scope_opened', self.events)
        self.assertEqual(self.views[-1], (1, {'honor_limited', 'honor'}))
        self.tick(6)
        direct, destination = self.sock.sendto.call_args.args
        token = direct[4:12]
        self.assertEqual(destination, (self.a, 5700))
        self.assertEqual(direct[12:], self.sock.sendto.call_args_list[0].args[0][12:])
        self.assertNotIn(token, (self.first, self.search.token))
        for address, wrong in [(self.b, token), (self.a, self.first), (self.a, token[:-1])]:
            self.phone(address, 6.1, token=wrong)
        self.assertNotIn('lan_honor_rechecked', self.events)
        self.phone(self.a, 6.2, token=token)
        self.assertEqual(self.views[-1], (1, {'honor_limited', 'honor', 'honor_rechecked'}))
        self.phone(self.a, 6.3, limited=True)
        self.phone(self.a, 6.4, token=token)
        self.assertEqual(self.views[-1], (1, {'honor_limited'}))
        self.assertIn('lan_honor_scope_limited', self.events)
        self.tick(10)
        self.phone(self.a, 10.1)
        self.phone(self.b, 10.2)
        self.tick(11)
        self.assertEqual(self.sock.sendto.call_args.args[1], (self.b, 5700))
        self.assertEqual(self.events.count('lan_honor_recheck'), 2)
        self.tick(15)
        self.assertEqual(self.events.count('lan_honor_search'), 3)
        self.assertEqual(self.views[-1], (1, set()))
        self.assertNotIn('192.168', repr((self.events, self.views)))

    def test_query_can_restrict_but_never_triggers_a_direct_check_or_opens_visibility(self):
        self.phone(self.a, .1)
        self.search.receive(query(), self.a, .2, self.events.append)
        self.search.receive(query(flags=b'\0'), self.a, .3, self.events.append)
        for now in (1, 5, 10, 15, 20, 24.9):
            self.tick(now)
            self.assertEqual(self.views[-1], (1, {'honor_limited'}))
        self.tick(25)
        self.tick(40)
        self.assertEqual(self.views[-1], (1, set()))
        self.assertFalse(self.search.sources)
        self.assertEqual(self.events.count('lan_honor_search'), 5)
        self.assertEqual(self.sock.sendto.call_count, 5)

    def test_phone_query_during_picker_open_does_not_require_our_broadcast(self):
        for flag, expected in ((b'\0', 'honor_searching'), (b'\x04', 'honor_limited')):
            with self.subTest(flag=flag):
                self.session += 1
                self.assertTrue(self.search.sync(lan(1), 1))
                self.assertIsNone(self.search.advertisement)
                self.phone(self.a, 1.1, token=self.first)
                self.assertFalse(self.search.visible)
                self.search.receive(query(flags=flag), self.a, 1.2, self.events.append)
                self.assertEqual(self.search.visible, {expected})
                self.assertIsNone(self.search._next_recheck())
                self.search.stop()
                self.search.receive(query(flags=flag), self.a, 1.3, self.events.append)
                self.assertFalse(self.search.visible)

    def test_phone_search_only_is_passive_even_with_matching_token(self):
        for wlan in (0, 1):
            packet = query(token=self.first, flags=b'\0', wlan=wlan)
            self.search.receive(packet, self.a, .2, self.events.append)
        self.tick(1)
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.assertFalse(self.search.sources)
        self.assertEqual(self.views, [(1, {'honor_searching'})])
        self.phone(self.a, 1.1, wlan=0)
        self.assertEqual(self.views[-1], (1, {'honor'}))
        self.tick(2)
        request, dest = self.sock.sendto.call_args.args
        self.assertEqual(dest, (self.a, 5700))
        self.phone(self.b, 2.1, token=request[4:12], wlan=0)
        self.assertNotIn('lan_honor_rechecked', self.events)
        self.phone(self.a, 2.2, token=request[4:12], wlan=0)
        self.assertEqual(self.views[-1], (1, {'honor', 'honor_rechecked'}))
        self.session = 2
        self.tick(3)
        self.assertFalse(self.search.phone_search)
        self.assertFalse(self.search.visible)

    def test_switching_from_phone_sender_to_receiver_after_last_normal_broadcast(self):
        # The picker tells a searching phone to close its send screen. An
        # unsolicited GET does not itself answer the Mac's earlier request.
        self.tick(5)
        self.tick(10)
        previous = self.search.token
        self.search.receive(query(flags=b'\0', wlan=0), self.a, 14.8, self.events.append)
        self.assertEqual(self.search.visible, {'honor_searching'})
        self.tick(14.9)
        self.assertEqual(self.sock.sendto.call_count, 3)
        self.tick(15)
        self.assertEqual(self.sock.sendto.call_count, 4)
        request, target = self.sock.sendto.call_args.args
        self.assertEqual(target, ('192.168.1.255', 5700))
        self.assertNotEqual(request[4:12], previous)
        self.phone(self.a, 15.1, token=previous)
        self.assertEqual(self.search.visible, {'honor_searching'})
        # A nameless response is visible as traffic. Only a subsequent
        # named response can enter HonorConnect's new-device table.
        self.phone(self.a, 15.2, token=request[4:12], wlan=0, empty_name=True)
        self.assertEqual(self.search.visible, {'honor'})
        self.tick(16)
        self.assertEqual(self.sock.sendto.call_count, 4)
        self.phone(self.a, 16.1, token=request[4:12], wlan=0)
        self.tick(17)
        direct, target = self.sock.sendto.call_args.args
        self.assertEqual(target, (self.a, 5700))
        self.phone(self.a, 17.1, token=direct[4:12], wlan=0)
        self.assertEqual(self.search.visible, {'honor', 'honor_rechecked'})
        self.tick(20)
        self.tick(25)
        self.assertEqual(self.events.count('lan_honor_search'), 4)
        self.assertEqual(self.events.count('lan_honor_recheck'), 1)
        self.assertFalse(self.search.visible)

    def test_nameless_or_ambiguous_records_leave_the_recheck_budget_for_named_phones(self):
        for index, change in enumerate((
            dict(names=None), dict(empty_name=True), dict(names=b'\x43Lab'), dict(names=b'\x43\x62AB'),
            dict(names=b'\x64Lab'), dict(names=b'\x61A\x61B'), dict(names=b'\x61A\x60'),
            dict(names=b'\x61A\x41B'), dict(names=b'\x81A\x60'), dict(names=b'\x61A\x06ABCDEF'),
            dict(primary=b'\x05ABCDE'), dict(primary=b'\x06ABCDEF\x06ABCDEF'),
        )):
            self.phone(f'192.168.1.{20 + index}', .1, **change)
        for now in (1, 1.1, 1.2, 1.3):
            self.tick(now)
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.assertEqual(self.search.visible, {'honor'})
        self.phone(self.a, 2, primary=b'\x23abc\x06ABCDEF',
                   names=b'\x82AA\xa6ABCDEF\x43XYZ\x61A')
        self.tick(2.5)
        packet, target = self.sock.sendto.call_args.args
        self.assertEqual(target, (self.a, 5700))
        self.phone(self.a, 2.6, token=packet[4:12], primary=b'\x06ABCDEF\x82AB',
                   names=b'\x63' + '名'.encode())
        self.assertIn('honor_rechecked', self.search.visible)
        self.assertNotIn('ABCDEF', repr((self.search.sources, self.events, self.views)))

    def test_same_id_can_recover_an_unsent_check_when_bt_name_returns(self):
        shapes = (None, b'', b'\x43Lab', b'\x82AB\xa6ABCDEF\x41N')
        for names, wlan, count, stage in product(shapes, (0, 1), (0, 15, 16, 17, 64, 128), range(3)):
            with self.subTest(names=names, wlan=wlan, count=count, stage=stage):
                self.session += 1
                self.events.clear()
                self.tick(0)
                # Other nameless sources arrive before, during or after the gap.
                def burst(index, now):
                    if index == stage:
                        for i in range(count):
                            self.phone(f'192.168.1.{20 + i}', now, names=names, wlan=wlan,
                                       primary=b'\x06' + i.to_bytes(6, 'big'))

                burst(0, .05)
                self.phone(self.a, .1, wlan=wlan)
                self.phone(self.a, .2, names=names, wlan=wlan)
                burst(1, .3)
                self.tick(.7)
                self.assertIsNone(self.search._next_recheck())
                self.assertFalse(self.search.attempted)
                self.assertEqual(self.search.visible, {'honor'})
                self.phone(self.a, .8, token=self.first)
                self.assertIsNone(self.search._next_recheck())
                self.phone(self.a, 1, primary=b'\x23abc\x06ABCDEF', names=b'\x63New', wlan=wlan)
                self.phone(self.a, 1.2, wlan=wlan)  # repeat must not postpone the check
                burst(2, 1.3)
                self.assertLessEqual(len(self.search.sources), 16)
                self.tick(1.49)
                self.assertFalse(self.search.attempted)
                self.tick(1.5)
                packet, target = self.sock.sendto.call_args.args
                self.assertEqual(target, (self.a, 5700))
                token = packet[4:12]
                self.assertNotEqual(token, self.search.token)
                self.phone(self.b, 1.6, token=token)
                self.assertEqual(self.search.visible, {'honor'})
                self.phone(self.a, 1.7, token=token, wlan=wlan)
                self.assertEqual(self.views[-1], (self.session, {'honor', 'honor_rechecked'}))
                self.phone(self.a, 1.8, names=names)
                self.phone(self.a, 1.9)
                self.phone(self.a, 2, token=token)
                self.tick(3)
                self.assertEqual(self.search.visible, {'honor'})
                self.assertEqual(self.events.count('lan_honor_recheck'), 1)
                self.assertEqual(self.events.count('lan_honor_rechecked'), 1)

    def test_name_gap_does_not_hide_an_id_change_or_invalid_station(self):
        other = b'\x06ABCDEX'
        for change in (dict(primary=other), dict(primary=other, names=None),
                       dict(primary=b'\x05ABCDE'), dict(names=b'\x61A\x61B'), dict(wlan=2)):
            with self.subTest(change=change):
                self.session += 1
                self.tick(0)
                old = self.search.token
                self.phone(self.a, .1)
                self.phone(self.a, .2, empty_name=True)
                self.phone(self.a, .3, **change)
                self.assertIsNone(self.search._next_recheck())
                self.phone(self.a, .4)
                self.assertIsNone(self.search._next_recheck())
                self.phone(self.a, .5, primary=other)
                self.tick(1)
                self.assertFalse(self.search.attempted)
                self.assertEqual(self.search.visible, {'honor'})
                self.tick(5)
                self.phone(self.a, 5.1, token=old)
                self.assertIsNone(self.search._next_recheck())
                self.phone(self.a, 5.2, primary=other)
                self.tick(6)
                packet, target = self.sock.sendto.call_args.args
                self.assertEqual(target, (self.a, 5700))
                self.phone(self.a, 6.1, token=packet[4:12], primary=other)
                self.assertIn('honor_rechecked', self.search.visible)

    def test_nameless_sources_leave_room_for_four_named_stations(self):
        for i in range(64):
            self.phone(f'192.168.1.{20 + i}', .1, primary=b'\x06' + i.to_bytes(6, 'big'),
                       names=(None, b'', b'\x41N', b'\x64Lab')[i % 4])
        self.assertEqual(self.views, [(1, {'honor'})])
        self.assertIsNone(self.search._next_recheck())
        self.assertLessEqual(len(self.search.sources), 16)
        for i in range(20):
            self.phone(f'192.168.1.{100 + i}', .2, primary=b'\x06' + i.to_bytes(6, 'big'))
        self.assertEqual(len(self.search.sources), 16)
        for i in range(4):
            self.tick(1 + i / 10)
            packet, target = self.sock.sendto.call_args.args
            self.assertEqual(target, (f'192.168.1.{100 + i}', 5700))
            self.phone(target[0], 1.01 + i / 10, token=packet[4:12],
                       primary=b'\x06' + i.to_bytes(6, 'big'))
        self.tick(2)
        self.assertEqual(self.events.count('lan_honor_recheck'), 4)
        self.assertEqual(self.events.count('lan_honor_rechecked'), 4)
        self.assertEqual(self.views[-1], (1, {'honor', 'honor_rechecked'}))
        self.assertIsNone(self.search._next_recheck())
        self.assertEqual(self.sock.sendto.call_count, 5)

    def test_full_table_preserves_restrictions_and_id_conflicts(self):
        for i in range(16):
            self.phone(f'192.168.1.{30 + i}', .1, empty_name=True)
        self.search.receive(query(), self.a, .2, self.events.append)
        self.assertEqual(self.search.visible, {'honor_limited', 'honor'})
        self.phone(self.b, .3)
        self.phone(self.b, .4, primary=b'\x06ABCDEX', names=None)
        for i in range(24):
            self.phone(f'192.168.1.{60 + i}', .5, limited=True)
        self.phone(self.a, .6)
        self.phone(self.b, .7)
        self.tick(2)
        self.assertEqual(len(self.search.sources), 16)
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.assertEqual(self.search.visible, {'honor_limited', 'honor'})
        self.tick(5)
        self.phone(self.a, 5.1)
        self.phone(self.b, 5.2)
        self.tick(6)
        self.tick(6.1)
        self.assertEqual([c.args[1] for c in self.sock.sendto.call_args_list[-2:]],
                         [(self.a, 5700), (self.b, 5700)])
        self.assertEqual(self.events.count('lan_honor_scope_opened'), 1)

    def test_gap_while_in_flight_revokes_token_and_does_not_refund_attempt(self):
        self.phone(self.a, .1)
        self.tick(1)
        token = self.sock.sendto.call_args.args[0][4:12]
        self.phone(self.a, 1.1, names=None)
        self.phone(self.a, 1.2)
        self.phone(self.a, 1.3, token=token)
        self.tick(2)
        self.tick(5)
        self.phone(self.a, 5.1)
        self.tick(6)
        self.assertEqual(self.search.visible, {'honor'})
        self.assertEqual(self.events.count('lan_honor_recheck'), 1)
        self.assertNotIn('lan_honor_rechecked', self.events)

    def test_address_limit_includes_attempts_after_scope_changes(self):
        self.phone(self.a, .1)
        self.tick(.7)
        self.phone(self.a, .8, limited=True)
        self.tick(5)
        self.phone(self.a, 5.1, names=None)
        for i in range(16):
            self.phone(f'192.168.1.{20 + i}', 5.2)
        self.assertEqual(len(set(self.search.sources) | self.search.attempted), 16)
        self.assertEqual(self.search.attempted, {self.a})
        self.phone(self.a, 5.3)
        for i in range(5):
            self.tick(6 + i / 10)
        self.assertEqual(self.events.count('lan_honor_recheck'), 4)
        self.assertEqual([c.args[1] for c in self.sock.sendto.call_args_list].count((self.a, 5700)), 1)

    def test_recovered_checks_expire_at_two_seconds_and_reset_on_reopen(self):
        for address in (self.a, self.b):
            self.phone(address, .1)
            self.phone(address, .2, names=None)
            self.phone(address, .3)
        self.tick(1)
        first = self.sock.sendto.call_args.args[0][4:12]
        self.tick(1.5)
        second = self.sock.sendto.call_args.args[0][4:12]
        self.phone(self.a, 3, token=first)
        self.assertEqual(self.events.count('lan_honor_recheck_timeout'), 1)
        self.assertEqual(self.search.visible, {'honor'})
        self.phone(self.b, 3.499, token=second)
        self.assertIn('honor_rechecked', self.search.visible)
        self.session = None
        self.tick(3.5)
        self.assertFalse(self.search.sources)
        self.assertFalse(self.search.attempted)
        self.assertEqual(self.views[-1], (1, set()))
        self.session = 2
        self.tick(4)
        self.phone(self.a, 4.1, token=self.first)
        self.phone(self.b, 4.2, token=second)
        self.assertFalse(self.search.visible)
        self.phone(self.a, 4.3, primary=b'\x06ABCDEX')
        self.tick(5)
        fresh = self.sock.sendto.call_args.args[0][4:12]
        self.phone(self.a, 5.1, token=first, primary=b'\x06ABCDEX')
        self.assertEqual(self.views[-1], (2, {'honor'}))
        self.phone(self.a, 5.2, token=fresh, primary=b'\x06ABCDEX')
        self.assertEqual(self.views[-1], (2, {'honor', 'honor_rechecked'}))

    def test_name_recovery_cannot_extend_the_picker_deadline(self):
        self.phone(self.a, .1, limited=True)
        for now in (5, 10, 15, 20):
            self.tick(now)
        self.phone(self.a, 22)
        self.phone(self.a, 22.1, empty_name=True)
        self.phone(self.a, 22.5)
        self.phone(self.b, 22.501)
        self.tick(23)
        packet, target = self.sock.sendto.call_args.args
        self.assertEqual(target, (self.a, 5700))
        self.tick(23.001)
        self.phone(self.a, 24.999, token=packet[4:12])
        self.assertIn('honor_rechecked', self.search.visible)
        self.tick(25)
        self.assertEqual(self.views[-1], (1, set()))
        self.assertFalse(self.search.sources)
        self.assertEqual(self.events.count('lan_honor_recheck'), 1)

    def test_direct_reply_must_still_identify_the_same_named_phone(self):
        for i, change in enumerate((dict(primary=b'\x06ABCDEX'), dict(empty_name=True),
                                    dict(primary=b'\x05ABCDE'), dict(names=b'\x43Lab'))):
            with self.subTest(change=change):
                address = f'192.168.1.{20 + i}'
                self.phone(address, i + .1)
                self.tick(i + .7)
                packet, target = self.sock.sendto.call_args.args
                self.assertEqual(target, (address, 5700))
                self.phone(address, i + .8, token=packet[4:12], **change)
                self.phone(address, i + .9, token=packet[4:12])
                self.assertNotIn('honor_rechecked', self.search.visible)
                self.assertNotIn('lan_honor_rechecked', self.events)

    def test_changed_public_id_revokes_pending_and_completed_rechecks(self):
        self.phone(self.a, .1)
        self.phone(self.b, .1)
        self.tick(.6)
        packet, target = self.sock.sendto.call_args.args
        self.assertEqual(target, (self.a, 5700))
        self.phone(self.a, .7, token=packet[4:12])
        self.assertIn('honor_rechecked', self.search.visible)
        for address in (self.a, self.b):
            self.phone(address, .8, primary=b'\x06ABCDEX')
            self.phone(address, .9)  # a delayed repeat cannot undo this round's conflict
        self.tick(1.5)
        self.assertEqual(self.sock.sendto.call_count, 2)
        self.assertEqual(self.search.visible, {'honor'})
        self.tick(5)
        self.phone(self.b, 5.1, primary=b'\x06ABCDEX')
        self.tick(6)
        self.assertEqual(self.sock.sendto.call_args.args[1], (self.b, 5700))

    def test_in_flight_change_needs_a_matching_broadcast_token_to_revoke(self):
        self.phone(self.a, .1)
        self.phone(self.b, .1)
        for now, address in ((.6, self.a), (.7, self.b)):
            self.tick(now)
            token = self.sock.sendto.call_args.args[0][4:12]
            wrong = bytes([self.first[0] ^ 1]) + self.first[1:]
            self.phone(address, now + .01, token=wrong, primary=b'\x06ABCDEX')
            if address == self.a:
                self.phone(address, now + .02, token=self.first, primary=b'\x06ABCDEX')
            self.phone(address, now + .03, token=token)
            self.assertEqual('honor_rechecked' in self.search.visible, address == self.b)
        self.assertEqual(self.events.count('lan_honor_rechecked'), 1)

    def test_unanswered_station_queries_use_only_remaining_broadcast_budget(self):
        for now in (5, 10, 15, 20, 25, 30):
            self.search.receive(query(flags=b'\0'), self.a, now - .1, self.events.append)
            self.tick(now)
        self.assertFalse(self.search.visible)
        self.assertEqual([call.args[1] for call in self.sock.sendto.call_args_list],
                         [('192.168.1.255', 5700)] * 5)

    def test_unrecognized_or_hotspot_query_does_not_extend_search(self):
        for extra in ({'brand': b'Other'}, {'wlan': 2}, {'wlan': 3}):
            self.search.receive(query(flags=b'\0', **extra), self.a, 1, self.events.append)
        for now in (5, 10, 15, 20, 25):
            self.tick(now)
        self.assertEqual(self.sock.sendto.call_count, 3)

    def test_closing_picker_drops_remaining_search_after_phone_get(self):
        self.tick(5)
        self.tick(10)
        self.search.receive(query(flags=b'\0', empty_name=True), self.a, 12, self.events.append)
        self.assertEqual(self.search.visible, {'honor_searching'})
        self.session = None
        self.tick(15)
        self.assertFalse(self.search.visible)
        self.assertIsNone(self.search.token)
        self.assertEqual(self.sock.sendto.call_count, 3)

    def test_token_and_station_wlan_required_for_direct_check(self):
        self.phone(self.a, .1, token=self.first[::-1])
        self.phone(self.a, .2, brand=b'OTHER')
        self.phone(self.a, .3, extra=b'\x73\x01!')
        self.assertFalse(self.views)
        for index in (2, 3):
            self.phone(self.a, .4, wlan=index)
        self.tick(1)
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.phone(self.a, 1.1)
        self.tick(2)
        token = self.sock.sendto.call_args.args[0][4:12]
        self.phone(self.a, 2.1, token=token, wlan=2)
        self.phone(self.a, 2.2, token=token)
        self.assertNotIn('lan_honor_rechecked', self.events)

    def test_attempts_are_bounded_even_on_failure_or_timeout(self):
        for addr in range(10, 32):
            self.phone(f'192.168.1.{addr}', .1)
        self.assertEqual(len(self.search.sources), 16)
        self.tick(1, links=[lan(1), lan(1)])  # ambiguous route
        self.sock.sendto.side_effect = PermissionError('private')
        self.tick(1.1)
        self.sock.sendto.side_effect = lambda request, dest: len(request)
        for i in range(8):
            self.tick(1.2 + i/10)
        direct, dest = self.sock.sendto.call_args.args
        self.phone(dest[0], 3.5, token=direct[4:12])
        self.tick(4)
        self.assertEqual(self.events.count('lan_honor_recheck_failed'), 2)
        self.assertEqual(self.events.count('lan_honor_recheck_timeout'), 2)
        self.assertEqual(self.events.count('lan_honor_recheck'), 2)
        self.assertNotIn('lan_honor_rechecked', self.events)
        self.assertNotIn('private', str(self.events))

    def test_last_reply_is_visible_but_does_not_renew_the_search(self):
        self.tick(5)
        self.tick(10)
        self.phone(self.a, 14.9)
        self.tick(15)
        self.tick(15.4)
        token = self.sock.sendto.call_args.args[0][4:12]
        self.phone(self.a, 15.5, token=token)
        self.tick(19)
        self.assertEqual(self.views[-1], (1, {'honor', 'honor_rechecked'}))
        self.assertIsNone(self.search.token)
        self.tick(20.5)
        self.assertEqual(self.views[-1], (1, set()))
        self.assertEqual(self.sock.sendto.call_count, 4)

    def test_never_starts_a_direct_check_without_time_for_a_reply(self):
        self.phone(self.a, 1, limited=True)
        for now in (5, 10, 15, 20):
            self.tick(now)
        self.phone(self.a, 24.2)
        self.tick(24.8)
        self.tick(25)
        self.assertEqual(self.sock.sendto.call_count, 5)
        self.assertNotIn('lan_honor_recheck', self.events)
        self.assertEqual(self.views[-1], (1, set()))

    def test_route_change_and_reopening_discard_the_direct_check(self):
        self.phone(self.a, .1)
        self.assertFalse(self.search.sync(lan(2), .9))
        self.tick(1)
        self.assertEqual(self.views[-1], (1, set()))
        self.assertEqual(self.sock.sendto.call_count, 1)
        self.session = 2
        self.tick(2)
        self.phone(self.a, 2.1)
        self.tick(3)
        token = self.sock.sendto.call_args.args[0][4:12]
        self.session = 3
        self.tick(3.1)
        self.phone(self.a, 3.2, token=token)
        self.assertEqual(self.views[-1], (2, set()))
        self.assertFalse(self.search.sources)
        self.assertNotIn('lan_honor_rechecked', self.events)


class HonorNativeListener(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.channel = self.enterContext(patch.object(native, 'wifi_channel', return_value=(36, 2)))
        self.link = self.enterContext(patch.object(native, 'interfaces', return_value=[lan(1)]))
        self.listener = self.enterContext(patch.object(native, '_listener'))
        self.read = self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_recvfrom'))
        self.reports = []
        self.done = asyncio.Event()

    async def run_to(self, target, searching=None):
        def report(code):
            self.reports.append(code)
            if code == target:
                self.done.set()
        task = asyncio.create_task(native.observe_honor_lan(report, searching=searching))
        try:
            await asyncio.wait_for(self.done.wait(), timeout=2)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_picker_broadcast_matches_only_on_link_and_ignores_self(self):
        sock = self.listener.return_value
        sock.sendto.side_effect = lambda packet, dest: len(packet)
        sources = iter(('192.168.1.3', '192.168.1.255', '192.168.2.9', '192.168.1.8'))

        async def stream(*_):
            ip = next(sources, None)
            if ip is None:
                await asyncio.Event().wait()
            token = sock.sendto.call_args.args[0][4:12]
            return query(token=token, reply=True, flags=b'\0'), (ip, 5700)
        self.read.side_effect = stream
        await self.run_to('lan_honor_peer', lambda: 1)
        self.assertEqual(self.read.call_count, 4)
        self.assertEqual(self.reports, ['lan_honor_listening', 'lan_honor_search',
                                        'lan_honor_response', 'lan_honor_peer'])
        sock.sendto.assert_called_once()
        self.channel.assert_called_once_with('en1')
        self.assertEqual(bytes.fromhex(sock.sendto.call_args.args[0][29:].decode('ascii'))[11], 0)
        self.assertEqual(sock.sendto.call_args.args[1], ('192.168.1.255', 5700))
        sock.setsockopt.assert_any_call(native.socket.IPPROTO_IP, native.socket.IP_TTL, 1)
        sock.setsockopt.assert_any_call(native.socket.SOL_SOCKET, native.socket.SO_BROADCAST, 1)

    async def test_real_observer_rechecks_declared_port_only_after_link_refresh(self):
        sock = self.listener.return_value
        sock.sendto.side_effect = lambda packet, dest: len(packet)
        sent = 0

        async def stream(*_):
            nonlocal sent
            if sock.sendto.call_count == sent:
                await asyncio.Event().wait()
            sent += 1
            token = sock.sendto.call_args.args[0][4:12]
            return query(token=token, reply=True, flags=b'\0'), ('192.168.1.8', 42888)

        self.read.side_effect = stream
        with patch.object(native, '_POLL', .02):
            await self.run_to('lan_honor_rechecked', lambda: 1)
        self.assertEqual(self.link.call_count, 3)
        self.assertEqual([call.args[1] for call in sock.sendto.call_args_list],
                         [('192.168.1.255', 5700), ('192.168.1.8', 5700)])
        self.assertEqual(self.reports[-2:], ['lan_honor_recheck', 'lan_honor_rechecked'])

    async def test_closing_before_reply_excludes_correlation(self):
        session = 1
        sock = self.listener.return_value
        sock.sendto.side_effect = lambda packet, dest: len(packet)

        async def stream(*_):
            nonlocal session
            session = None
            return query(token=sock.sendto.call_args.args[0][4:12], reply=True), ('192.168.1.9', 5700)
        self.read.side_effect = stream
        await self.run_to('lan_honor_response', lambda: session)
        self.assertEqual(self.reports, ['lan_honor_listening', 'lan_honor_search', 'lan_honor_response'])

    async def test_reopening_resets_diagnostics_and_rejects_stale_tokens(self):
        session = 1
        sock = self.listener.return_value
        sock.sendto.side_effect = lambda packet, dest: len(packet)

        async def stream(*_):
            nonlocal session
            if self.read.call_count == 3:
                # Picker changes while waiting for an old, limited reply.
                session = 2
                flags = b'\x04'
            elif self.read.call_count > 4:
                await asyncio.Event().wait()
            else:
                flags = b'\0'
            token = sock.sendto.call_args.args[0][4:12]
            return query(token=token, reply=True, flags=flags), ('192.168.1.9', 5700)

        def report(code):
            self.reports.append(code)
            if self.reports.count('lan_honor_peer') == 2:
                self.done.set()

        self.read.side_effect = stream
        task = asyncio.create_task(native.observe_honor_lan(report, searching=lambda: session))
        try:
            await asyncio.wait_for(self.done.wait(), timeout=2)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(sock.sendto.call_count, 2)
        self.assertEqual(self.reports.count('lan_honor_search'), 2)
        self.assertEqual(self.reports.count('lan_honor_response'), 2)
        self.assertNotIn('lan_honor_limited', self.reports)

    async def test_picker_closed_during_interface_refresh_never_broadcasts(self):
        session = iter((1, None))
        self.read.return_value = query(), ('192.168.1.8', 4321)
        await self.run_to('lan_honor_query', lambda: next(session, None))
        self.listener.return_value.sendto.assert_not_called()

    async def test_broadcast_failure_keeps_ordinary_receive_passive(self):
        self.listener.return_value.sendto.side_effect = PermissionError('private')
        self.read.return_value = query(), ('192.168.1.8', 4321)
        await self.run_to('lan_honor_query', lambda: 1)
        self.assertEqual(self.reports, ['lan_honor_listening', 'lan_honor_search_failed',
                                        'lan_honor_query', 'lan_honor_only_shared', 'lan_honor_phone_search'])
        self.listener.return_value.sendto.assert_called_once()

    async def test_reports_only_on_link_and_rate_limits_duplicate_observations(self):
        async def stream(*_):
            if not packets:
                await asyncio.Event().wait()
            return packets.pop(0)
        packets = [(query(), (s, 1234)) for s in ('192.168.1.3', '192.168.1.255', '192.168.2.8', '127.0.0.1')]
        packets.extend((query(), ('192.168.1.4', 1234)) for _ in range(7))
        packets.append((query(reply=True), ('192.168.1.4', 54830)))
        self.read.side_effect = stream
        await self.run_to('lan_honor_response')
        self.channel.assert_not_called()
        self.assertEqual(self.reports, ['lan_honor_listening', 'lan_honor_query', 'lan_honor_only_shared',
                                        'lan_honor_phone_search', 'lan_honor_response'])
        self.assertEqual(self.read.call_count, 12)
        self.listener.return_value.close.assert_called_once()
        self.listener.return_value.sendto.assert_not_called()

    async def test_external_and_local_sources_ignored(self):
        packets = [(query(), (ip, 4321)) for ip in ('192.168.1.3', '192.168.1.255', '192.168.2.8')]
        self.read.side_effect = [*packets, OSError('private')]
        await self.run_to('lan_honor_unavailable')
        self.assertEqual(self.reports, ['lan_honor_listening', 'lan_honor_unavailable'])
        self.listener.return_value.close.assert_called_once()

    async def test_interface_change_closes_before_rebinding(self):
        a, b = Mock(), Mock()
        self.link.side_effect = [[lan(1)], [lan(2)], [lan(2)]]
        self.listener.side_effect = [a, b]

        async def stream(sock, limit):
            if sock is a:
                await asyncio.Event().wait()
            a.close.assert_called_once()
            return (query(flags=b'\0'), ('192.168.2.6', 1234))
        self.read.side_effect = stream
        with patch.object(native, '_REFRESH', 0.05):
            await self.run_to('lan_honor_query')
        self.assertEqual(self.listener.call_args_list[-1].args, (lan(2),))
        b.close.assert_called_once()

    async def test_ambiguous_and_unavailable_links_cannot_listen(self):
        for links in ([], [lan(1), lan(2)], subprocess.TimeoutExpired('private', 1)):
            self.link.side_effect = [links]
            self.done.clear()
            await self.run_to('lan_honor_unavailable')
        self.listener.assert_not_called()

    async def test_no_exception_text_or_address_in_busy_and_permission_labels(self):
        for exc, label in ((PermissionError('private'), 'lan_honor_denied'),
                           (OSError(errno.EADDRINUSE, 'private'), 'lan_honor_port_busy')):
            self.listener.side_effect = exc
            self.done.clear()
            await self.run_to(label)
            self.assertEqual(self.reports[-1], label)
        self.read.assert_not_called()
