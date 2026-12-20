# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic mDNS replies and the picker on a virtual clock. No network I/O."""
import asyncio
import unittest
from unittest.mock import patch

if __package__:
    from . import test_lyra_timing as timing, test_lyra_wlan as wlan
else:
    import test_lyra_timing as timing, test_lyra_wlan as wlan
from lyra_discovery import classify_lyra_mdns, lyra_wlan_candidate, lyra_wlan_withdrawal


def share(ttl, **options):
    return wlan.response(wlan.BITMAP, wlan.CONNECT, wlan.label(b'phone'), ttl=ttl, **options)


LIVE = wlan.packet(answers=[share(120)])
GOODBYE = wlan.packet(answers=[share(0)])
OTHER = ('192.168.1.4', 5353)


class LyraPickerFixture(unittest.TestCase):
    def setUp(self):
        # Reuse the in-memory sockets, selector and six real picker windows.
        self.net = timing.LyraTimingTests()
        self.addCleanup(self.net.doCleanups)
        self.net.setUp()
        self.addCleanup(self.net.tearDown)
        self.net.now = 100
        self.net.links.append(timing.LINK)
        self.picker = self.net.picker()
        self.published = []
        self.picker.engine.publish_peers.side_effect = lambda: self.published.append(
            (self.net.now, self.picker.rows()))
        self.picker.sync()
        self.addCleanup(self.close)
        self.advance(0)

    def close(self):
        owner = self.picker._active.get('lyra')
        self.picker.engine.discovering = False
        self.picker.sync()
        if owner:
            with self.assertRaises(asyncio.CancelledError):
                self.net.run_async(owner)

    def advance(self, seconds):
        self.net.run_async(asyncio.sleep(seconds))

    def inject(self, packet, peer=timing.PEER4, link=timing.LAN):
        self.net.inboxes[link].put_nowait((packet, peer))
        self.advance(0)


class LyraWithdrawalTests(LyraPickerFixture):
    def test_goodbye_in_additional_expires_even_without_another_packet(self):
        self.inject(LIVE)
        row, = self.picker.rows()
        self.advance(1)
        # A live PTR/SRV is not a positive TXT refresh.
        srv = wlan.record(wlan.INSTANCE, 33, bytes(6) + wlan.name(b'host', b'local'))
        wire = wlan.packet(answers=[wlan.record()], additional=[srv, share(0, rrclass=0x8001)])
        self.inject(wire)
        self.advance(.75)
        self.assertEqual(self.picker.rows(), [row])
        self.assertIsNone(self.picker.select(row['id']))  # No new dial during grace.
        self.inject(GOODBYE)  # Cannot restart the grace period.
        self.advance(.25)
        self.assertEqual(self.published, [(100, [row]), (102, [])])
        self.advance(57)
        self.assertIsNone(self.picker.select(row['id']))
        self.inject(LIVE)
        new, = self.picker.rows()
        self.assertNotEqual(new['id'], row['id'])
        self.assertIsNone(self.picker.select(row['id']))

    def test_goodbye_does_not_decode_a_display_name_or_report_a_new_peer(self):
        self.picker.engine.scan_diagnostic.reset_mock()
        sent = list(self.net.sent)
        with patch('lyra_discovery._display_name', side_effect=AssertionError):
            self.assertIsNone(lyra_wlan_withdrawal(GOODBYE).name)
            self.inject(GOODBYE)
            desktop = share(0, header=wlan.HEADER[:2] + b'\x0e' + wlan.HEADER[3:])
            self.inject(wlan.packet(answers=[desktop]))
        self.picker.engine.scan_diagnostic.assert_not_called()
        self.assertEqual(self.net.sent, sent)
        self.assertEqual(self.published, [])

    def test_same_medium_and_port_rules_for_live_and_goodbye(self):
        def wire(medium, port, ttl):
            field = wlan.CONNECT[:3] + port.to_bytes(2, 'big')
            rr = wlan.response(wlan.BITMAP, field, wlan.label(b'phone'),
                               medium=(medium,), ttl=ttl, rrclass=0x8001)
            return wlan.packet(additional=[rr])

        for medium in (wlan.WLAN, wlan.MEDIUM_256, b'mEdIuMtYpE=00256\0', b'MediumType=512'):
            for port in (0, 1023, 1024, 65534, 65535):
                with self.subTest(medium=medium, port=port):
                    live = lyra_wlan_candidate(wire(medium, port, 1))
                    with patch('lyra_discovery._display_name', side_effect=AssertionError):
                        goodbye = lyra_wlan_withdrawal(wire(medium, port, 0))
                    if medium == b'MediumType=512' or port not in (1024, 65534):
                        self.assertIsNone(live)
                        self.assertIsNone(goodbye)
                    else:
                        self.assertEqual((live.port, live.name, live.ttl), (port, 'phone', 1))
                        self.assertEqual((goodbye.port, goodbye.name, goodbye.ttl), (port, None, 0))
                        self.assertIsNotNone(live.record_tag)
                        self.assertEqual(live.record_tag, goodbye.record_tag)

    def test_primary_wifi_withdrawal_is_bound_to_exact_source_and_txt(self):
        live = wlan.packet(answers=[share(5, medium=(wlan.MEDIUM_256,))])
        goodbye = wlan.packet(answers=[share(0, medium=(wlan.MEDIUM_256,))])
        self.inject(live)
        row, = self.picker.rows()
        for peer in (OTHER, (timing.PEER4[0], 5354), ('192.168.2.3', 5353)):
            self.inject(goodbye, peer)
        self.inject(GOODBYE)
        self.inject(wlan.packet(answers=[share(0, medium=(b'MediumType=0256',))]))
        self.inject(wlan.packet(answers=[share(0, medium=(wlan.MEDIUM_256,))], additional=[share(0)]))
        self.assertEqual(self.picker.select(row['id']).expires, 105)
        self.inject(goodbye)
        self.assertIsNone(self.picker.select(row['id']))
        self.advance(.5)
        self.inject(live)
        self.assertEqual(self.picker.select(row['id']).expires, 105.5)
        self.inject(goodbye)
        self.advance(1)
        self.assertEqual(self.picker.rows(), [])

    def test_repeated_primary_wifi_replies_cannot_evict_or_reuse_a_selection(self):
        rr = share(120, medium=(wlan.MEDIUM_256,))
        live = wlan.packet(answers=[rr])
        peers = [(f'192.168.1.{i}', 5353) for i in range(3, 20)]
        for peer in peers[:16]:
            self.inject(live, peer)
        rows = self.picker.rows()
        self.assertEqual(len({row['id'] for row in rows}), 16)
        old = rows[0]['id']
        self.inject(wlan.packet(answers=[share(0, medium=(wlan.MEDIUM_256,))]), peers[0])
        # A conflicting last TXT invalidates the whole refresh, even at capacity.
        mixed = wlan.packet(answers=[rr] * 64, additional=[share(120)])
        self.assertLessEqual(len(mixed), 9000)
        for _ in range(3):
            self.inject(mixed, peers[0])
            self.inject(live, peers[-1])
        self.assertEqual(self.picker.rows(), rows)
        self.assertIsNone(self.picker.select(old))
        self.advance(1)
        self.assertEqual(self.picker.rows(), rows[1:])
        self.inject(live, peers[-1])
        new = self.picker.rows()[-1]['id']
        self.assertEqual(self.picker.select(new).host, peers[-1][0])
        self.assertIsNone(self.picker.select(old))

    def test_positive_rescue_before_but_not_at_deadline(self):
        self.inject(LIVE)
        row, = self.picker.rows()
        self.advance(1)
        self.inject(GOODBYE)
        self.advance(.5)
        self.inject(wlan.packet(answers=[share(4, owner=wlan.INSTANCE.upper())]))
        self.advance(.5)
        self.assertEqual(self.picker.select(row['id']).expires, 105.5)
        self.assertEqual(self.published, [(100, [row])])
        self.inject(GOODBYE)
        self.net.now += 1  # Selection must be safe before the timer dispatches.
        self.assertIsNone(self.picker.select(row['id']))
        self.assertEqual(self.picker.rows(), [])
        self.inject(LIVE)
        self.assertNotEqual(self.picker.rows()[0]['id'], row['id'])

    def test_short_ttl_and_same_name_peers_are_independent(self):
        self.inject(wlan.packet(answers=[share(1)]))
        self.inject(LIVE, OTHER)
        self.inject(LIVE, timing.PEER6, timing.LINK)
        first, second, third = self.picker.rows()
        self.advance(.75)
        self.inject(GOODBYE)
        self.advance(.25)
        self.assertEqual(self.published[-1], (101, [second, third]))
        self.assertIsNone(self.picker.select(first['id']))
        self.inject(GOODBYE, timing.PEER6, timing.LINK)
        self.advance(1)
        self.assertEqual(self.picker.rows(), [second])
        self.assertEqual(self.picker.select(second['id']).expires, 160)

    def test_rescuing_second_peer_cannot_cancel_an_expiry_already_due(self):
        self.inject(LIVE)
        self.inject(LIVE, OTHER)
        first, second = self.picker.rows()
        self.inject(GOODBYE)
        self.advance(.5)
        self.inject(GOODBYE, OTHER)
        self.net.now += .5  # A queued read runs before the due timer.
        self.inject(LIVE, OTHER)
        self.advance(1)
        self.assertEqual(self.published[-1], (101, [second]))
        self.assertIsNone(self.picker.select(first['id']))
        self.assertIsNotNone(self.picker.select(second['id']))

    def test_ipv6_scope_and_interface_must_both_match(self):
        second = timing.LinkLocal('en1', 'fe80::9', 13)
        self.net.links.append(second)
        self.advance(21)  # Next window takes a new interface snapshot.
        self.inject(LIVE, timing.PEER6, timing.LINK)
        row, = self.picker.rows()
        self.inject(GOODBYE, ('fe80::3%en1', 5353, 0, 13), second)
        self.inject(GOODBYE, ('fe80::3%en1', 5353, 0, 12), timing.LINK)
        self.inject(GOODBYE, ('fe80::3%en0', 5353, 0, 13), timing.LINK)
        self.advance(1)
        self.assertEqual(self.picker.select(row['id']).expires, 181)
        self.inject(GOODBYE, ('fe80::3%12', 5353, 0, 12), timing.LINK)
        self.advance(1)
        self.assertEqual(self.published[-1], (123, []))

    def test_mixed_txt_cannot_create_rescue_or_withdraw(self):
        unrelated = wlan.name(b'private', b'_other', b'_udp', b'local')
        for owner in (wlan.INSTANCE, unrelated):
            with self.subTest(owner=owner):
                mixed = wlan.packet(answers=[share(60)], additional=[share(0, owner=owner)])
                self.inject(mixed)
                self.assertFalse(self.picker.rows())
                self.inject(LIVE)
                row, = self.picker.rows()
                self.inject(wlan.packet(answers=[share(0)], additional=[share(60, owner=owner)]))
                self.assertIsNotNone(self.picker.select(row['id']))
                self.inject(GOODBYE)
                self.inject(mixed)
                self.advance(1)
                self.assertFalse(self.picker.rows())

    def test_same_display_and_port_do_not_retarget_an_old_selection(self):
        self.inject(LIVE)
        old, = self.picker.rows()
        self.inject(GOODBYE)
        self.advance(.5)
        self.inject(wlan.packet(answers=[share(10, header=wlan.HEADER[:-1] + b'\x01')]))
        new, = self.picker.rows()
        self.assertNotEqual(old['id'], new['id'])
        self.inject(GOODBYE)
        self.advance(1)
        self.assertIsNone(self.picker.select(old['id']))
        self.assertEqual(self.picker.select(new['id']).expires, 110.5)

    def test_compressed_owner_and_cross_window_rescue(self):
        upper = wlan.MI.upper()
        self.inject(wlan.packet(answers=[share(60, owner=wlan.MI)]))
        row, = self.picker.rows()
        self.advance(19.5)
        wire = wlan.packet(questions=[wlan.question(upper, 16)],
                           answers=[share(0, owner=wlan.pointer(12))])
        self.inject(wire)
        self.assertIsNone(self.picker.select(row['id']))
        self.advance(.75)
        self.inject(wlan.packet(answers=[share(8, owner=upper)]))
        self.advance(.5)
        self.assertEqual(self.picker.select(row['id']).expires, 128.25)
        self.assertEqual(self.published, [(100, [row])])

    def test_unmatched_and_malformed_packets_never_change_a_route(self):
        self.assertIsNone(lyra_wlan_candidate(GOODBYE))
        self.assertIsNone(classify_lyra_mdns(GOODBYE, detailed=True, picker=True))
        self.inject(GOODBYE)
        self.assertEqual(self.published, [])
        self.inject(wlan.packet(answers=[share(5)]))
        row, = self.picker.rows()
        self.advance(1)
        for peer in (OTHER, (timing.PEER4[0], 5354), ('192.168.2.3', 5353)):
            self.inject(GOODBYE, peer)
        other_service = wlan.name(b'private', b'_mi-connect', b'_udp', b'local')
        for rr in (share(0, owner=other_service), share(0, owner=wlan.INSTANCE.replace(b'private', b'privat2')),
                   share(0, header=wlan.HEADER[:-1] + b'\x01'),
                   share(0, medium=(wlan.WLAN.lower(),)), share(0, medium=(wlan.WLAN, b'TS=0')),
                   share(0, rrclass=3), share(0, medium=(wlan.WLAN, wlan.WLAN)),
                   wlan.response(wlan.BITMAP, ttl=0), wlan.response(wlan.CONNECT, ttl=0),
                   wlan.response(wlan.BITMAP, wlan.CONNECT[:-1] + b'5', wlan.label(b'phone'), ttl=0),
                   wlan.record(ttl=0), wlan.record(wlan.INSTANCE, 16, b'\x05oops', ttl=0)):
            self.inject(wlan.packet(answers=[rr]))
        for wire in (GOODBYE[:-1], GOODBYE + b'\0', wlan.packet(authority=[share(0)]),
                     wlan.packet(answers=[share(0)], flags=0), wlan.packet(answers=[share(0)], flags=0x8600),
                     wlan.packet(answers=[share(0), share(0)]),
                     wlan.packet(answers=[share(0)], additional=[share(60)]),
                     wlan.packet(answers=[share(60)], additional=[share(0)]),
                     wlan.packet(answers=[share(0)], authority=[share(60)]),
                     wlan.packet(answers=[share(60)], authority=[share(0)]),
                     wlan.packet(answers=[share(0)], additional=[wlan.txt(wlan.WLAN)]),
                     wlan.packet(answers=[share(0)], additional=[wlan.record(value=wlan.pointer(0))])):
            self.inject(wire)
        self.advance(1)
        self.assertEqual(self.published, [(100, [row])])
        self.assertEqual(self.picker.select(row['id']).expires, 105)
        self.advance(3)
        self.assertIsNone(self.picker.select(row['id']))

    def test_closing_or_sleeping_cancels_pending_removal(self):
        for attr, disabled in (('discovering', False), ('_observer_sleep', True)):
            with self.subTest(attr=attr):
                self.inject(LIVE)
                old, = self.picker.rows()
                self.inject(GOODBYE)
                setattr(self.picker.engine, attr, disabled)
                self.picker.sync()
                self.assertEqual(self.picker.rows(), [])
                setattr(self.picker.engine, attr, not disabled)
                self.picker.sync()
                self.advance(0)
                self.inject(GOODBYE)
                self.assertFalse(self.picker.rows())
                self.inject(LIVE)
                new, = self.picker.rows()
                self.published.clear()
                self.advance(1)
                self.assertFalse(self.published)
                self.assertIsNone(self.picker.select(old['id']))
                self.assertIsNotNone(self.picker.select(new['id']))
