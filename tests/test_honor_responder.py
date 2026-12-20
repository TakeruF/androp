# SPDX-License-Identifier: GPL-3.0-only
"""Local-only checks for the opt-in reply to a native HONOR Share search."""
import asyncio
import ipaddress
import socket
import unittest
from unittest.mock import Mock, patch

from test_honor_native import lan, query
import honor_native as native
from network_routes import LANAddress


class HonorReply(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.link = lan(1)
        self.addr = ('192.168.1.9', 49321)
        self.allowed = True
        self.messages = []
        self.clock = self.enterContext(patch.object(native, 'time'))
        self.clock.monotonic.return_value = 100.0
        self.routes = self.enterContext(patch.object(native, 'interfaces', return_value=[self.link]))
        self.enterContext(patch.object(native, 'wifi_channel', return_value=(36, 2)))
        self.reply = native.HonorResponder(self.emit, allowed=lambda: self.allowed)
        self.sock = Mock()
        self.sock.sendto.side_effect = lambda data, target: len(data)

    def emit(self, event, **data):
        self.messages.append((event, data))

    def rows(self):
        return [d['candidates'] for name, d in self.messages if name == 'honor_candidates']

    def results(self):
        return [d['code'] for name, d in self.messages if name == 'honor_progress']

    def observe(self, addr=None, **fields):
        packet = query(**(dict(flags=b'\0', token=b'\xffexample') | fields))
        self.reply.observe(packet, addr or self.addr, self.link, [self.link], self.sock)

    async def test_only_corresponding_confirmed_handle_replies_to_latest_query_once(self):
        self.observe()
        row, = self.rows()[-1]
        self.assertEqual(set(row), {'id', 'address'})
        self.assertEqual(row['address'], self.addr[0])
        self.assertRegex(row['id'], '^[a-f0-9]{32}$')
        self.assertFalse(await self.reply.accept('wrong'))
        self.clock.monotonic.return_value += 12
        self.observe(token=b'\x00\xffnew')
        self.assertEqual(len(self.rows()), 1)
        self.sock.sendto.assert_not_called()
        self.clock.monotonic.return_value += 5
        def before(link, address, advertised):
            self.assertIsNone(advertised)
            self.assertEqual((link, address), (self.link, self.addr[0]))
            self.sock.sendto.assert_not_called()
            self.assertEqual(self.rows()[-1], [])
        self.assertTrue(await self.reply.accept(row['id'], before_send=before))
        data, dest = self.sock.sendto.call_args.args
        self.assertEqual(dest, self.addr)
        self.sock.setsockopt.assert_called_once_with(socket.IPPROTO_IP, socket.IP_TTL, 1)
        self.assertEqual(native.signals(data), ('lan_honor_apple_response',))
        self.assertEqual(data[:2], b'\x55\x45')
        self.assertEqual(data[4:10], b'\x00\xffnew\xff')
        self.assertEqual(data[-1:], b'\0')
        adv = bytes.fromhex(data[10:-1].decode('ascii'))
        self.assertEqual(adv[11], 0)
        self.assertEqual(adv[27:], b'anDrop')
        self.observe()
        self.assertEqual(self.rows()[-1], [])
        self.assertFalse(await self.reply.accept(row['id']))
        self.sock.sendto.assert_called_once()
        self.assertEqual(self.results(), ['expired', 'sent', 'expired'])
        self.assertNotIn('private', str(self.messages))
        logged = str([data for name, data in self.messages if name != 'honor_candidates'])
        for secret in (self.addr[0], row['id'], 'example', 'new', str(self.addr[1])):
            self.assertNotIn(secret, logged)

    async def test_excludes_restricted_stations_unrelated_sources_and_replies(self):
        for change in ({'flags': b'\x04'}, {'flags': b'\x05'}, {'wlan': 2}, {'wlan': 3},
                       {'brand': b'Other'}, {'reply': True}, {'extra': b'\x76\x01\x01'}):
            self.observe(**change)
        for address in ('192.168.1.3', '192.168.1.0', '192.168.1.255', '192.168.2.9'):
            self.observe((address, 49321))
        for port in (0, 53, 8080, 32767):
            self.observe((self.addr[0], port))
        self.allowed = False
        self.observe()
        self.assertEqual(self.messages, [])
        self.sock.sendto.assert_not_called()

    async def test_restriction_or_changed_address_context_revokes_handle(self):
        self.observe()
        for change in ({'flags': b'\4'}, {'wlan': 2}, {'extra': b'\x75\x03abc'},
                       {'addr': (self.addr[0], 49322)}):
            old = self.rows()[-1][0]['id']
            self.observe(**change)
            self.assertFalse(await self.reply.accept(old))
            self.observe()
        old = self.rows()[-1][0]['id']
        self.clock.monotonic.return_value += 15
        self.assertFalse(await self.reply.accept(old))
        self.assertEqual(self.rows()[-1], [])
        self.sock.sendto.assert_not_called()

    async def test_no_send_after_route_change_clear_or_consent_revocation(self):
        for mode in ('clear', 'disabled', 'new_route', 'ambiguous', 'detached'):
            self.allowed = True
            self.observe()
            handle = self.rows()[-1][0]['id']
            def switch():
                if mode == 'clear':
                    self.reply.clear()
                if mode == 'disabled':
                    self.allowed = False
                if mode == 'detached':
                    self.reply._detach(self.sock)
                return [lan(2)] if mode == 'new_route' else [self.link, lan(2)] if mode == 'ambiguous' else [self.link]
            async def lookup(fn, *args):
                return switch() if fn is self.routes else None
            with patch.object(asyncio, 'to_thread', side_effect=lookup):
                before = Mock()
                self.assertFalse(await self.reply.accept(handle, before_send=before))
                before.assert_not_called()
                self.assertEqual(self.results()[-1], 'expired')
        self.sock.sendto.assert_not_called()

    async def test_no_reply_on_failed_listener_and_no_concurrent_approval(self):
        self.observe()
        handle = self.rows()[-1][0]['id']
        for error, status in ((OSError('private'), 'unavailable'), (PermissionError('private'), 'permission')):
            fail = Mock(side_effect=error)
            entered, resume = asyncio.Event(), asyncio.Event()
            async def lookup(fn, *args):
                entered.set()
                await resume.wait()
                return fn(*args)
            with patch.object(asyncio, 'to_thread', side_effect=lookup):
                job = asyncio.create_task(self.reply.accept(handle, before_send=fail))
                await asyncio.wait_for(entered.wait(), 2)
                self.assertFalse(await self.reply.accept(handle))
                resume.set()
                self.assertFalse(await job)
            self.assertEqual(self.results()[-2:], ['busy', status])
            self.assertEqual(self.rows()[-1], [])
            self.clock.monotonic.return_value += 16
            self.reply._expire()
            self.observe()
            handle = self.rows()[-1][0]['id']
        self.sock.sendto.assert_not_called()
        self.assertNotIn('private', str(self.messages))

    async def test_bounded_handles_and_sender_detach(self):
        for i in range(10, 21):
            self.observe((f'192.168.1.{i}', 5700))
        self.assertEqual(len(self.rows()[-1]), 8)
        self.reply._detach(Mock())
        self.assertEqual(len(self.rows()[-1]), 8)
        self.reply._detach(self.sock)
        self.assertEqual(self.rows()[-1], [])
        self.sock.sendto.assert_not_called()

    async def test_approval_cannot_follow_a_redirect_while_checking_interface(self):
        self.observe()
        first = self.rows()[-1][0]['id']
        async def change_port(fn, *args):
            if fn is self.routes:
                self.observe(addr=(self.addr[0], 51001))
            return fn(*args)
        with patch.object(asyncio, 'to_thread', side_effect=change_port):
            self.assertFalse(await self.reply.accept(first))
        self.assertEqual(self.results(), ['expired'])
        self.assertNotEqual(self.rows()[-1][0]['id'], first)
        self.sock.sendto.assert_not_called()

    async def test_send_error_is_terminal_for_that_confirmation(self):
        self.observe()
        self.sock.sendto.side_effect = lambda data, origin: len(data) - 1
        handle = self.rows()[-1][0]['id']
        self.assertFalse(await self.reply.accept(handle))
        self.assertFalse(await self.reply.accept(handle))
        self.assertEqual(self.results(), ['unavailable', 'expired'])
        self.sock.sendto.assert_called_once()

    async def test_user_field_and_band_variants_match_only_unrestricted_stations(self):
        for wlan in range(4):
            for extra in (b'', b'\x75\x08' + bytes(8)):
                for scope in (0, 4):
                    with self.subTest(wlan=wlan, extra=bool(extra), scope=scope):
                        self.messages.clear()
                        self.observe(wlan=wlan, flags=bytes([scope]), extra=extra)
                        self.assertEqual(bool(self.rows()), wlan in (0, 1) and not scope)
                        self.reply.clear()
        self.sock.sendto.assert_not_called()

    async def test_loopback_observer_non_get_and_single_content_reply(self):
        # Loopback only. Substitute adapter selection and the listener to
        # avoid LAN broadcast and avoid binding any shared system port.
        host = '127.0.0.1'
        loop = asyncio.get_running_loop()
        link = LANAddress('lo0', '127.0.0.3', ipaddress.ip_network('127.0.0.0/8'))
        def endpoint():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.addCleanup(sock.close)
            sock.setblocking(False)
            sock.bind((host, 0))
            return sock
        listener, phone = endpoint(), endpoint()
        self.routes.return_value = [link]
        self.enterContext(patch.object(native, '_link', return_value=link))
        self.enterContext(patch.object(native, '_listener', return_value=listener))
        found = asyncio.Event()
        def record(code):
            if code == 'lan_honor_phone_search':
                found.set()
        job = asyncio.create_task(native.observe_honor_lan(record, responder=self.reply))
        try:
            request = query(flags=b'\0', wlan=0, token=b'external')
            phone.sendto(request, listener.getsockname())
            await asyncio.wait_for(found.wait(), 2)
            row, = self.rows()[-1]
            with self.assertRaises(BlockingIOError):
                phone.recv(256)
            self.assertTrue(await self.reply.accept(row['id']))
            packet, origin = await asyncio.wait_for(loop.sock_recvfrom(phone, 256), 2)
            self.assertEqual(origin, listener.getsockname())
            self.assertEqual(len(packet), 80)
            self.assertEqual(packet[4:12], b'external')
            self.assertEqual(native.classify_honor_lan(packet), 'apple_response')
            self.assertFalse(await self.reply.accept(row['id']))
            with self.assertRaises(BlockingIOError):
                phone.recv(256)
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    def test_reply_framing(self):
        for n in range(9):
            token = bytes([0xff]) * n
            packet = native.discovery_response(token)
            self.assertEqual(len(packet), 72 + n)
            self.assertEqual(packet[4:4+n], token)
            self.assertEqual(native.classify_honor_lan(packet), 'apple_response')
        for token in ('data', b'123456789', None):
            with self.assertRaises(ValueError):
                native.discovery_response(token)
        with self.assertRaises(ValueError):
            native.discovery_response(b'', wlan=2)
