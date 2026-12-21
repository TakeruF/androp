# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the picker with a virtual asyncio clock and in-memory datagrams."""
import asyncio
import base64
from contextlib import closing
import ipaddress
from pathlib import Path
import selectors
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import native_discovery
import vendor_lan
from lyra_discovery import LYRA_PTR_QUERIES, LyraWLAN
from network_routes import LANAddress
from vendor_lan import LinkLocal
if __package__:
    from . import test_lyra_wlan as wlan
else:
    import test_lyra_wlan as wlan


LAN = LANAddress('en0', '192.168.1.2', ipaddress.ip_network('192.168.1.0/24'))
LINK = LinkLocal('en0', 'fe80::2', 12)
QU = LYRA_PTR_QUERIES[0][:-2] + b'\x80\x01'
PEER4 = ('192.168.1.3', 5353)
PEER6 = ('fe80::3%en0', 5353, 0, LINK.index)


class LyraTimingTests(unittest.TestCase):
    def setUp(self):
        # Advance directly to the next asyncio timer. Keep the real task group,
        # timer ordering, cancellation and socket lifetime code under test.
        self.now = 0
        selector = selectors.DefaultSelector()
        self.enterContext(patch.object(selector, 'select', self.advance))
        self.loop = asyncio.SelectorEventLoop(selector)
        self.loop.time = lambda: self.now
        self.enterContext(patch.object(sys, '_androp_xiaomi_beta', True, create=True))
        self.enterContext(patch.object(native_discovery, 'time', SimpleNamespace(monotonic=self.loop.time)))
        self.links = [LAN]
        self.sockets, self.sent, self.hints = [], [], []
        self.inboxes = {}
        self.responders = {}

        async def inline(fn):
            return fn()

        self.enterContext(patch.object(asyncio, 'to_thread', inline))
        self.snapshot = self.enterContext(patch.object(vendor_lan, 'interfaces', return_value=self.links))
        self.enterContext(patch.object(vendor_lan, 'listener', self.listen))
        self.enterContext(patch.object(vendor_lan, '_shared_udp', self.socket))
        self.enterContext(patch.object(vendor_lan, '_udp', self.socket))
        self.loop.sock_recvfrom = self.receive
        self.loop.sock_sendto = self.send
        self.enterContext(asyncio.Runner(loop_factory=lambda: self.loop))
        self.run_async = self.loop.run_until_complete

    def advance(self, timeout):
        if timeout is None:
            self.fail('no timer left to wake the observer')
        self.now += timeout
        return []

    def socket(self, link, *, shared=True):
        sock = Mock(link=link, shared=shared)
        self.sockets.append(sock)
        return closing(sock)

    def listen(self, group, port, link):
        self.inboxes[link] = asyncio.Queue()
        return self.socket(link)

    async def receive(self, sock, size):
        if not sock.shared:
            await asyncio.Future()  # No direct replies in this group-only fixture.
        item = await self.inboxes[sock.link].get()
        if isinstance(item, OSError):
            raise item
        return item

    async def send(self, sock, packet, destination):
        link = sock.link
        self.sent.append((self.now, link, packet, destination))
        # No unsolicited announcements. A phone answers its own service only
        # while visible, with one live WLAN record on the requesting link.
        if link in self.responders:
            start, stop, service, peer = self.responders[link]
            if start <= self.now < stop and packet == LYRA_PTR_QUERIES[service]:
                answer = wlan.response(wlan.BITMAP, wlan.CONNECT, wlan.label(b'phone'),
                                       owner=(wlan.INSTANCE, wlan.MI)[service], ttl=30)
                self.inboxes[link].put_nowait((wlan.packet(answers=[answer]), peer))

    def observe(self, duration=20, active=True, *, on_result=None):
        return vendor_lan.observe(duration, families=('lyra',), active_lyra=active, on_result=on_result,
                                  on_lyra=lambda *args: self.hints.append((self.now, *args)))

    def rounds(self, link=LAN):
        return [t for t, source, data, _ in self.sent if source == link and data in (LYRA_PTR_QUERIES[0], QU)]

    def tearDown(self):
        for sock in self.sockets:
            sock.close.assert_called_once_with()

    def test_query_only_phone_mid_window_vs_original_two_rounds(self):
        self.links.append(LINK)
        self.responders = {LAN: (3, 10, 0, PEER4), LINK: (11, 17, 1, PEER6)}
        with patch.object(sys, '_androp_xiaomi_beta', False):
            self.run_async(self.observe())
        for link in self.links:
            self.assertEqual(self.rounds(link), [0, 2])
        self.assertEqual(self.hints, [])
        self.sent.clear()
        # Same visibility intervals relative to the new window.
        self.responders = {LAN: (23, 30, 0, PEER4), LINK: (31, 37, 1, PEER6)}
        result = self.run_async(self.observe())
        candidate = LyraWLAN(0x1234, 'phone', 30, 3)
        self.assertEqual(self.hints, [(28, candidate, PEER4[0], 'en0', 0),
                                      (34, candidate, 'fe80::3', 'en0', LINK.index)])
        self.assertEqual(result.count('lan_lyra_search'), 1)
        for link, dest in ((LAN, ('224.0.0.251', 5353)), (LINK, ('ff02::fb', 5353, 0, LINK.index))):
            self.assertEqual([item for item in self.sent if item[1] == link],
                             [(t, link, q, dest) for t in (20, 22, 28, 34)
                              for q in ((QU, LYRA_PTR_QUERIES[1]) if t == 22 else LYRA_PTR_QUERIES)])

    def test_passive_and_exclusive_deadlines(self):
        for active in (False, 1):
            self.run_async(self.observe(active=active))
        self.assertFalse(self.sent)
        for duration, expected in ((-1, []), (0, []), (2, [0]), (8, [0, 2]),
                                   (14, [0, 2, 8]), (14.01, [0, 2, 8, 14]), (3600, [0, 2, 8, 14])):
            with self.subTest(duration=duration):
                self.sent.clear()
                start = self.now
                self.run_async(self.observe(duration))
                self.assertEqual(self.rounds(), [start + offset for offset in expected])
                self.assertEqual(len(self.sent), 2 * len(expected))

    def test_stalled_loop_never_catches_up_or_sends_at_deadline(self):
        self.loop.call_later(1, setattr, self, 'now', 13)
        self.run_async(self.observe())
        self.assertEqual(self.rounds(), [0, 13, 19])
        self.sent.clear()
        self.loop.call_later(1, setattr, self, 'now', 40)
        self.run_async(self.observe())
        self.assertEqual(self.rounds(), [20])

    def test_deadline_or_cancel_during_first_datagram_stops_the_second(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                self.sent.clear()

                async def interrupted(*args):
                    await self.send(*args)
                    if cancel:
                        owner.cancel()
                    else:
                        self.now += 20

                self.loop.sock_sendto = interrupted
                owner = self.loop.create_task(self.observe())
                if cancel:
                    with self.assertRaises(asyncio.CancelledError):
                        self.run_async(owner)
                else:
                    self.assertNotIn('lan_lyra_search', self.run_async(owner))
                self.assertEqual(len(self.sent), 1)

    def observe_link_failures(self, on_result=None):
        self.links.append(LINK)
        denied = []

        async def failing(sock, packet, destination):
            if sock.link == LAN and self.now == 2:
                denied.append((sock.shared, packet))
                raise PermissionError('private')
            if sock.link == LINK and packet == QU:
                # Both timers fire at 2 s. Complete IPv6 after the IPv4 error.
                await asyncio.sleep(0)
            await self.send(sock, packet, destination)

        self.loop.sock_sendto = failing
        self.loop.call_later(9, lambda: self.inboxes[LINK].put_nowait(OSError('private')))
        wire = wlan.packet(answers=[wlan.response(wlan.BITMAP, wlan.CONNECT)])
        self.loop.call_later(10, lambda: self.inboxes[LAN].put_nowait((wire, PEER4)))
        result = self.run_async(self.observe(on_result=on_result))
        self.assertEqual(denied, [(False, QU), (True, LYRA_PTR_QUERIES[1])])
        self.assertEqual([(link, packet) for t, link, packet, _ in self.sent if t == 2],
                         [(LINK, LYRA_PTR_QUERIES[1]), (LINK, QU)])
        self.assertEqual(self.rounds(), [0])
        self.assertEqual(self.rounds(LINK), [0, 2, 8])
        self.assertEqual([hint[0] for hint in self.hints], [10])
        return result

    def test_failed_send_and_lost_listener_stop_only_their_own_search(self):
        result = self.observe_link_failures()
        self.assertEqual(result, ['lan_lyra_listening', 'lan_lyra_partial_denied',
                                  'lan_lyra_search', 'lan_lyra_share_wlan', 'lan_lyra_txt_lyra'])

    def test_failed_send_and_lost_listener_with_live_diagnostics(self):
        events = []
        result = self.observe_link_failures(lambda code: events.append((self.now, code)))
        self.assertEqual(events, [(0, 'lan_lyra_listening'), (0, 'lan_lyra_search'),
                                  (2, 'lan_lyra_qu_unavailable'), (2, 'lan_lyra_qu_sent'),
                                  (10, 'lan_lyra_txt_lyra'), (10, 'lan_lyra_share_wlan'),
                                  (20, 'lan_lyra_partial_denied')])
        self.assertEqual(result, ['lan_lyra_listening', 'lan_lyra_partial_denied',
                                  'lan_lyra_qu_sent', 'lan_lyra_qu_unavailable',
                                  'lan_lyra_search', 'lan_lyra_share_wlan', 'lan_lyra_txt_lyra'])

    def picker(self, *, lyra_only=True):
        engine = SimpleNamespace(_observe_enabled=True, scan_enabled=True, discovering=True,
                                 _observer_sleep=False, _observer_handoffs=0, busy=False,
                                 lan_check=None, trial=None, huawei_enabled=True, trusted_only=False,
                                 launch=self.loop.create_task, scan_diagnostic=Mock(), publish_peers=Mock())
        return native_discovery.NativeDiscovery(engine, Mock(), lyra_only=lyra_only)

    def test_pr4_phone_reply_discovered_in_later_window_by_both_betas(self):
        # Construct from the independent PR #4 f964409 test_lyra_lan vector:
        # matching eight-hex-digit instance, type 1, no label, and AppData
        # supplying the port. The TXT alone is valid in the additional section.
        query = (b'\x00\x00\x00\x00\x00\x01' + bytes(6)
                 + b'\x0a_lyra-mdns\x04_udp\x05local\x00\x00\x0c\x00\x01')
        appdata = b'AppData=' + base64.b64encode(bytes.fromhex('0000011234abcd 010180 0a03011388'))
        owner = wlan.name(b'1234ABCD', b'_lyra-mdns', b'_udp', b'local')

        for xiaomi, medium, expected_rounds in ((False, 256, (0, 4, 8, 12, 16, 20, 24, 28)),
                                                 (True, 128, (0, 2, 8, 14, 20, 22, 28))):
            with (self.subTest(xiaomi=xiaomi),
                  patch.object(sys, '_androp_xiaomi_beta', xiaomi),
                  patch.object(sys, '_androp_xiaomi_account_beta', False, create=True),
                  patch.object(sys, '_androp_vendor_beta', not xiaomi, create=True)):
                fields = (appdata, b'MediumType=%d\0' % medium)
                txt = b''.join(bytes([len(field)]) + field for field in fields)
                wire = wlan.packet(additional=[wlan.record(owner, 16, txt, ttl=30)], flags=0x8000)
                start = self.now
                replied = False
                self.sent.clear()

                async def reply(sock, question, destination):
                    nonlocal replied
                    await self.send(sock, question, destination)
                    if not replied and self.now - start >= 24 and question == query:
                        replied = True
                        inbox = self.inboxes[sock.link]
                        inbox.put_nowait((wire, ('192.168.2.3', 5353)))
                        inbox.put_nowait((wire, (PEER4[0], 9999)))
                        inbox.put_nowait((wire, PEER4))

                self.loop.sock_sendto = reply
                picker = self.picker(lyra_only=xiaomi)
                picker.engine.huawei_enabled = False
                picker.sync()
                try:
                    self.run_async(asyncio.sleep(31))
                    self.assertEqual(self.rounds(), [start + t for t in expected_rounds])
                    row, = picker.rows()
                    target = picker.select(row['id'])
                finally:
                    picker.engine.discovering = False
                    picker.sync()
                    self.run_async(asyncio.sleep(1))
                self.assertEqual((target.name, target.port, target.medium), ('Xiaomi Share', 5000, medium))
                self.assertIs(type(target.medium), int)
                self.assertTrue(target.host == PEER4[0] and target.interface == LAN.interface and target.scope == 0)
                self.assertEqual(self.rounds(), [start + t for t in expected_rounds])

    def test_actual_six_windows_limit_with_duplicate_links_and_refresh(self):
        links = [LANAddress(f'en{i}', f'192.168.{i}.2', ipaddress.ip_network(f'192.168.{i}.0/24'))
                 for i in range(6)] + [LinkLocal(f'en{i}', f'fe80::{i + 2}', 12 + i) for i in range(6)]
        self.links[:] = links * 10
        picker = self.picker()
        picker.sync()
        self.loop.call_later(4, picker.refresh_lyra)
        self.run_async(picker._active['lyra'])
        picker.sync()
        self.assertTrue(picker._active['lyra'].done())
        self.assertEqual((self.snapshot.call_count, self.now), (6, 120))
        self.assertEqual(len(self.sent), 6 * 8 * 4 * 2)
        for link in links[:4] + links[6:10]:
            self.assertEqual(self.rounds(link), [t + dt for t in range(0, 120, 20) for dt in (0, 2, 8, 14)])

    def test_final_gap_stays_silent_until_explicit_refresh_and_suspension_stops_it(self):
        # Both phones become visible after the last scheduled round at 114.
        # Only one is still listening when the user explicitly retries.
        self.links.append(LINK)
        self.responders = {LAN: (115, 119, 0, PEER4), LINK: (115, 150, 1, PEER6)}
        picker = self.picker()
        picker.sync()
        self.run_async(asyncio.sleep(125))
        self.assertFalse(picker.rows())
        self.assertEqual([self.rounds(link)[-1] for link in self.links], [114, 114])
        picker.refresh_lyra()
        self.run_async(asyncio.sleep(1))
        row, = picker.rows()
        self.assertEqual(picker.select(row['id']).scope, LINK.index)
        picker.engine._observer_sleep = True
        picker.sync()
        self.run_async(asyncio.sleep(120))
        self.assertFalse(picker.rows())
        self.assertEqual(self.snapshot.call_count, 7)
        for link in self.links:
            self.assertEqual(self.rounds(link)[-2:], [114, 125])

    def test_early_failure_waits_then_picker_close_cancels_remaining_rounds_and_windows(self):
        self.snapshot.side_effect = [PermissionError('private'), self.links]
        self.responders[LAN] = (25, 32, 0, PEER4)
        picker = self.picker()
        picker.sync()
        owner = picker._active['lyra']
        self.run_async(asyncio.sleep(29))
        self.assertEqual([row['name'] for row in picker.rows()], ['phone'])
        picker.engine.discovering = False
        picker.sync()
        self.run_async(asyncio.sleep(120))
        self.assertTrue(owner.cancelled())
        self.assertFalse(picker.rows())
        self.assertEqual(self.snapshot.call_count, 2)
        self.assertEqual(self.rounds(), [20, 22, 28])
