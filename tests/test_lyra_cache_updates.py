# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic mDNS cache updates through the real picker on a virtual clock."""
from unittest.mock import patch

if __package__:
    from . import test_lyra_withdrawal as fixture
else:
    import test_lyra_withdrawal as fixture
from lyra_discovery import lyra_wlan_candidate, lyra_wlan_withdrawal

w = fixture.wlan
timing = fixture.timing
ALIAS = w.name(b'private', b'_mi-connect', b'_udp', b'local')
PRINTER = w.name(b'private', b'_ipp', b'_tcp', b'local')
UNRELATED = w.txt(b'txtvers=1', b'note=printer', owner=PRINTER, rrclass=0x8001)
MEDIA = (w.WLAN, w.MEDIUM_256)


def rr(medium=w.WLAN, *, owner=w.INSTANCE, port=4660, share=True, kind=3,
       ttl=120, rrclass=0x8001, extra=b''):
    connect = b'' if port is None else w.CONNECT[:3] + port.to_bytes(2, 'big')
    header = w.HEADER[:2] + bytes([kind]) + w.HEADER[3:]
    return w.response(w.BITMAP if share else b'', connect, w.label(b'phone'), extra,
                      medium=(medium,), owner=owner, header=header, ttl=ttl, rrclass=rrclass)


def wire(*records):
    return w.packet(answers=records[:1], additional=records[1:])


class LyraCacheUpdateTests(fixture.LyraPickerFixture):
    def handle(self):
        row, = self.picker.rows()
        return row['id']

    def test_flush_without_a_usable_phone_retires_but_never_creates(self):
        self.advance(.0625)  # Keep injections clear of the 20 s listener handoff.
        for medium in MEDIA:
            for owner in (w.INSTANCE, ALIAS):
                for change in (dict(port=None), dict(port=0), dict(port=1023), dict(port=65535),
                               dict(port=None, extra=b'\x0a\x03\x00\x12\x34'), dict(share=False),
                               dict(share=False, port=None), dict(kind=14)):
                    with self.subTest(medium=medium, owner=owner, change=change):
                        stop = wire(rr(medium, owner=owner.upper(), **change))
                        self.inject(stop)
                        self.assertFalse(self.picker.rows())
                        self.inject(wire(rr(medium, owner=owner)))
                        old = self.handle()
                        self.advance(1.25)
                        self.picker.engine.scan_diagnostic.reset_mock()
                        self.inject(stop)
                        self.assertIsNone(self.picker.select(old))
                        self.advance(.75)
                        self.inject(stop)
                        self.assertEqual(self.handle(), old)
                        self.advance(.25)
                        self.assertEqual(self.published[-1], (self.net.now, []))
                        self.assertFalse(self.picker.rows())
                        self.assertNotIn('lan_lyra_peer', [c.args[0] for c in
                                         self.picker.engine.scan_diagnostic.call_args_list])

    def test_flush_age_uses_last_receipt_and_goodbye_has_no_age_exemption(self):
        live = wire(rr(ttl=12))
        stop = wire(rr(port=None))
        self.inject(live)
        old = self.handle()
        self.advance(4)
        self.inject(live)
        for elapsed in (0, .999, .001):
            self.advance(elapsed)
            self.inject(stop)
            self.assertEqual(self.picker.select(old).expires, 116)
        self.advance(.001)
        self.inject(stop)
        self.assertIsNone(self.picker.select(old))
        self.advance(.99)
        self.inject(live)
        self.assertEqual(self.picker.select(old).expires, self.net.now + 12)
        self.inject(wire(rr(ttl=0)))
        self.assertIsNone(self.picker.select(old))
        self.advance(1)
        self.assertFalse(self.picker.rows())

    def test_flush_rescue_across_windows_and_new_port_never_retargets(self):
        self.inject(wire(rr()))
        old = self.handle()
        self.advance(19.5)
        self.inject(w.packet(questions=[w.question(w.INSTANCE.upper(), 16)],
                             additional=[rr(owner=w.pointer(12), port=None)]))
        self.assertIsNone(self.picker.select(old))
        self.advance(.75)
        self.inject(wire(rr(ttl=3)))
        self.assertEqual(self.picker.select(old).expires, 123.25)
        self.assertEqual(len(self.published), 1)
        self.advance(1.25)
        self.inject(wire(rr(port=0)))
        self.advance(.25)
        self.inject(wire(rr(port=4661)))
        self.advance(1)
        self.assertIsNone(self.picker.select(old))
        self.assertEqual(self.picker.select(self.handle()).port, 4661)

    def test_bad_or_non_flushing_updates_cannot_change_a_route(self):
        self.inject(wire(rr(ttl=5)))
        old = self.handle()
        self.advance(2)
        stop = rr(port=None)
        other = w.name(b'privat2', b'_lyra-mdns', b'_udp', b'local')
        for peer in (fixture.OTHER, (timing.PEER4[0], 5354), ('192.168.2.3', 5353)):
            self.inject(wire(stop), peer)
        for invalid in (
            rr(port=0, rrclass=1), rr(kind=14, rrclass=1), rr(port=None, rrclass=0x8003),
            rr(port=None, owner=other), rr(port=None, owner=ALIAS), rr(port=None, ttl=0),
            rr(port=0, extra=w.CONNECT), rr(port=None, extra=w.label(b'duplicate')),
            rr(port=None, extra=b'\x25\x03x'), rr(port=None, extra=b'\x0a\x02\x01\xff'),
            w.response(w.BITMAP, medium=(w.WLAN, w.MEDIUM_256), rrclass=0x8001),
            w.response(header=b'\0\x07' + w.HEADER[2:], rrclass=0x8001),
            w.txt(b'AppData=!', w.WLAN, rrclass=0x8001), w.txt(w.WLAN, rrclass=0x8001),
        ):
            self.inject(wire(invalid))
        for packet in (wire(stop)[:-1], wire(stop) + b'\0', w.packet(authority=[stop]),
                       w.packet(answers=[stop], flags=0), w.packet(answers=[stop], flags=0x8600),
                       wire(stop, rr()), wire(rr(), stop), wire(stop, rr(port=0)),
                       wire(stop, w.record(PRINTER, 16, b'\x05oops')), wire(stop, rr(owner=other))):
            self.inject(packet)
        self.advance(1)
        self.assertEqual(self.picker.select(old).expires, 105)
        self.assertEqual(len(self.published), 1)

    def test_only_the_sending_host_and_ipv6_zone_can_flush_or_rescue(self):
        other_link = timing.LinkLocal('en1', 'fe80::9', 13)
        self.net.links.append(other_link)
        self.advance(21)
        other_v6 = ('fe80::3%en1', 5353, 0, 13)
        live, stop = wire(rr()), wire(rr(share=False))
        self.inject(live)
        self.inject(live, fixture.OTHER)
        self.inject(live, timing.PEER6, timing.LINK)
        self.inject(live, other_v6, other_link)
        first, second, third, fourth = self.picker.rows()
        self.advance(2)
        self.inject(stop)
        self.inject(stop, timing.PEER6, timing.LINK)
        self.inject(live, fixture.OTHER)
        self.inject(live, other_v6, other_link)
        for row in (first, third):
            self.assertIsNone(self.picker.select(row['id']))
        self.advance(1)
        self.assertEqual(self.picker.rows(), [second, fourth])
        for row in (second, fourth):
            self.assertEqual(self.picker.select(row['id']).expires, 183)

    def test_dual_goodbyes_together_and_apart_in_either_order(self):
        self.advance(.0625)  # Keep injections clear of the 20 s listener handoff.
        for medium in MEDIA:
            dual = wire(rr(medium), rr(medium, owner=ALIAS))
            for first, last in ((w.INSTANCE, ALIAS), (ALIAS, w.INSTANCE)):
                a, b = (rr(medium, ttl=0, owner=o) for o in (first, last))
                for gap in (None, 0, .75, 1.25):
                    with self.subTest(medium=medium, first=first, gap=gap):
                        self.inject(dual)
                        old = self.handle()
                        if gap is None:
                            with patch('lyra_discovery._display_name', side_effect=AssertionError):
                                self.inject(wire(a, b))
                        else:
                            self.inject(wire(a))
                            self.advance(gap)
                            self.inject(wire(a))
                            self.assertEqual(self.picker.select(old).port, 4660)
                            self.inject(wire(b))
                        self.assertIsNone(self.picker.select(old))
                        self.advance(.875)
                        self.assertEqual(self.handle(), old)
                        self.advance(.125)
                        self.assertFalse(self.picker.rows())

    def test_refresh_and_expiry_are_per_owner_even_when_display_is_shared(self):
        self.inject(wire(rr(ttl=4), rr(owner=ALIAS)))
        old = self.handle()
        self.assertEqual(self.picker.select(old).expires, 104)
        self.advance(2)
        self.inject(wire(rr(ttl=15)))
        self.advance(.5)
        # Only the first owner was refreshed in the preceding second.
        self.inject(wire(rr(port=None), rr(port=None, owner=ALIAS)))
        self.advance(1)
        self.assertEqual(self.picker.select(old).expires, 117)
        self.inject(wire(rr(ttl=0)))
        self.assertIsNone(self.picker.select(old))
        self.advance(1)
        self.assertFalse(self.picker.rows())

    def test_rescue_of_one_service_does_not_revive_the_other(self):
        self.inject(wire(rr(), rr(owner=ALIAS)))
        old = self.handle()
        self.inject(wire(rr(ttl=0), rr(owner=ALIAS, ttl=0)))
        self.advance(.5)
        self.inject(wire(rr(owner=ALIAS, ttl=10)))
        self.advance(.5)
        self.assertEqual(self.picker.select(old).expires, 110.5)
        self.inject(wire(rr(owner=ALIAS, ttl=0)))
        self.assertIsNone(self.picker.select(old))
        self.advance(1)
        self.assertFalse(self.picker.rows())

    def test_partial_goodbye_never_extends_a_shorter_live_lease(self):
        self.inject(wire(rr(), rr(owner=ALIAS)))
        old = self.handle()
        self.inject(wire(rr(ttl=1)))
        self.advance(.5)
        self.inject(wire(rr(owner=ALIAS, ttl=0)))
        self.assertEqual(self.picker.select(old).expires, 101)
        self.advance(.5)
        self.assertIsNone(self.picker.select(old))
        self.advance(.5)
        self.assertEqual(self.published[-1], (101.5, []))

    def test_mixed_replacement_can_only_retire_the_exact_old_record(self):
        for medium in MEDIA:
            for reverse in (False, True):
                bye, new = rr(medium, ttl=0), rr(medium, port=4661)
                mixed = wire(new, bye) if reverse else wire(bye, new)
                self.assertIsNone(lyra_wlan_candidate(mixed))
                self.inject(mixed)
                self.assertFalse(self.picker.rows())
                self.inject(wire(rr(medium)))
                old = self.handle()
                self.advance(2)
                for conflict in (wire(bye, rr(medium)), wire(bye, new, rr(medium)),
                                 wire(bye, rr(medium, port=4661, rrclass=1)),
                                 wire(bye, rr(medium, owner=ALIAS, port=4661)),
                                 wire(rr(medium, port=4662, ttl=0), new)):
                    self.inject(conflict)
                    self.assertEqual(self.picker.select(old).port, 4660)
                self.inject(mixed)
                self.assertIsNone(self.picker.select(old))
                self.advance(1)
                self.assertFalse(self.picker.rows())
                self.inject(wire(new))
                self.assertEqual(self.picker.select(self.handle()).port, 4661)
                self.inject(mixed)
                self.assertEqual(self.picker.select(self.handle()).port, 4661)
                self.inject(wire(rr(medium, port=4661, ttl=0)))
                self.advance(1)

    def test_unrelated_live_txt_cannot_contribute_or_hide_an_sdk_conflict(self):
        for medium in MEDIA:
            live = rr(medium)
            for packet in (wire(UNRELATED, live), wire(live, UNRELATED)):
                self.assertEqual(lyra_wlan_candidate(packet).port, 4660)
                self.inject(packet)
                self.assertEqual(self.picker.select(self.handle()).port, 4660)
            self.assertIsNone(lyra_wlan_candidate(wire(rr(medium, port=None), rr(medium, owner=PRINTER))))
            for extra in (rr(medium, port=4661), rr(medium, owner=w.MI),
                          rr(medium, owner=ALIAS, share=False), rr(medium, ttl=0),
                          w.record(PRINTER, 16, b'\x05oops')):
                packet = wire(live, UNRELATED, extra)
                self.assertIsNone(lyra_wlan_candidate(packet))
                self.assertIsNone(lyra_wlan_withdrawal(packet))
            self.advance(2)
            self.inject(wire(UNRELATED, rr(medium, port=None)))
            self.assertIsNone(self.picker.select(self.handle()))
            self.advance(1)
            self.assertFalse(self.picker.rows())
