# SPDX-License-Identifier: GPL-3.0-only
"""Local-only checks for the opt-in reply to a native HONOR Share search."""
import asyncio
from io import BytesIO
import ipaddress
import socket
import unittest
from unittest.mock import MagicMock, Mock, patch

from test_honor_native import lan, query
from test_honor_opening import hello
import honor_contact as contact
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

    def observe(self, addr=None, *, mid=None, **fields):
        packet = query(**(dict(flags=b'\0', token=b'\xffexample') | fields))
        if mid is not None:
            packet = packet[:2] + mid.to_bytes(2, 'big') + packet[4:]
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

    async def test_delayed_duplicate_during_approval_cannot_replace_latest_get(self):
        other = ('192.168.1.10', self.addr[1])
        self.observe(mid=65535, token=b'old')
        row, = self.rows()[-1]
        self.observe(other, mid=0, token=b'current')

        async def lookup(fn, *args):
            if fn is self.routes:
                # Message IDs can wrap. The other phone uses the same header.
                self.observe(mid=0, token=b'current')
                self.observe(mid=65535, token=b'old')
            return fn(*args)

        with patch.object(asyncio, 'to_thread', side_effect=lookup):
            self.assertTrue(await self.reply.accept(row['id']))
        self.sock.sendto.assert_called_once()
        data, dest = self.sock.sendto.call_args.args
        self.assertEqual(dest, self.addr)
        self.assertEqual(data[4:4 + (data[0] & 15)], b'current')
        self.assertEqual([r['address'] for r in self.rows()[-1]], [other[0]])
        self.assertFalse(await self.reply.accept(row['id']))
        self.sock.sendto.assert_called_once()

    async def accept_during(self, chosen, *updates, before_send=None):
        async def lookup(fn, *args):
            if fn is self.routes:
                for fields in updates:
                    self.observe(**fields)
            return fn(*args)

        with patch.object(asyncio, 'to_thread', side_effect=lookup):
            return await self.reply.accept(chosen['id'], before_send=before_send)

    async def test_replaced_get_cannot_cancel_new_selection_during_approval(self):
        old = dict(mid=10, token=b'old')
        for change in ({'addr': (self.addr[0], 49322)}, {'wlan': 0}):
            with self.subTest(change=change):
                self.reply.clear()
                self.messages.clear()
                self.sock.reset_mock()
                self.clock.monotonic.return_value = 100
                self.observe(**old)
                self.clock.monotonic.return_value = 100.5
                self.observe(mid=11, token=b'new', **change)
                (first,), (chosen,) = self.rows()
                self.assertNotEqual(first, chosen)
                self.assertFalse(await self.reply.accept(first['id']))

                self.clock.monotonic.return_value = 100.6
                self.assertTrue(await self.accept_during(chosen, old))
                self.assertEqual(self.rows(), [[first], [chosen], []])
                self.assertFalse(await self.reply.accept(chosen['id']))
                self.sock.sendto.assert_called_once()
                data, dest = self.sock.sendto.call_args.args
                self.assertEqual((data[4:7], dest), (b'new', change.get('addr', self.addr)))

    async def test_replaced_get_requires_exact_match_and_never_masks_restrictions(self):
        old = dict(mid=10, token=b'old')
        for change, revoked in (({'mid': 12}, False), ({'token': b'other'}, False),
                                ({'addr': (self.addr[0], 49323)}, False), ({'wlan': 0}, False),
                                ({'flags': b'\x04'}, True), ({'reply': True, 'flags': b'\x04'}, True),
                                ({'wlan': 2}, True), ({'addr': (self.addr[0], 53)}, True)):
            with self.subTest(change=change):
                self.reply.clear()
                self.observe(**old)
                first, = self.rows()[-1]
                self.observe((self.addr[0], 49322), mid=11, token=b'new')
                chosen, = self.rows()[-1]

                before = Mock()
                self.assertFalse(await self.accept_during(chosen, old, old | change, before_send=before))
                before.assert_not_called()
                if revoked:
                    self.assertEqual(self.rows()[-1], [])
                else:
                    replacement, = self.rows()[-1]
                    self.assertNotIn(replacement, (first, chosen))
        self.sock.sendto.assert_not_called()

    async def test_replaced_get_expires_without_renewal_or_listener_handoff(self):
        for switch, end, new_listener in ((100.5, 101.5, False), (114.75, 115, False),
                                          (100.5, 100.7, True)):
            with self.subTest(switch=switch, new_listener=new_listener):
                self.reply.clear()
                self.clock.monotonic.return_value = 100
                self.observe(mid=10)
                self.clock.monotonic.return_value = switch
                self.observe(mid=11, wlan=0)
                chosen, = self.rows()[-1]
                self.clock.monotonic.return_value = switch + 0.1
                self.observe(mid=10)
                self.assertEqual(self.rows()[-1], [chosen])
                if new_listener:
                    self.sock = Mock()
                self.clock.monotonic.return_value = end
                self.observe(mid=10)
                self.assertFalse(await self.reply.accept(chosen['id']))
                self.sock.sendto.assert_not_called()

    async def test_duplicate_does_not_renew_the_15_second_prompt(self):
        self.observe(mid=10, token=b'')
        row, = self.rows()[-1]
        self.clock.monotonic.return_value = 114.999
        self.observe(mid=10, token=b'')
        self.assertEqual(self.rows(), [[row]])
        self.clock.monotonic.return_value = 115
        self.assertFalse(await self.reply.accept(row['id']))
        self.assertEqual(self.results(), ['expired'])
        self.assertEqual(self.rows()[-1], [])
        self.sock.sendto.assert_not_called()

    async def test_new_message_id_with_reused_empty_token_renews_prompt(self):
        self.observe(mid=10, token=b'')
        row, = self.rows()[-1]
        self.clock.monotonic.return_value = 114.999
        self.observe(mid=11, token=b'')
        self.clock.monotonic.return_value = 115
        self.assertTrue(await self.reply.accept(row['id']))
        self.sock.sendto.assert_called_once()
        data, dest = self.sock.sendto.call_args.args
        self.assertEqual((data[:2], dest), (b'\x50\x45', self.addr))

    async def test_duplicate_burst_keeps_one_reply_and_rejects_wrong_opening(self):
        session = contact.HonorContact(self.emit, lambda: True)
        # The phone uses the same advertisement for GET and 2.05. Use the
        # fixture with a known public ID so a different opening must stop.
        body = query(reply=True, wlan=0, flags=b'\0')[5:]

        def receive(i):
            packet = (b'\x58\x01' + i.to_bytes(2, 'big') + i.to_bytes(8, 'big')
                      + b'\xbd\x01share_discover\xff' + body)
            session.responder.observe(packet, self.addr, self.link, [self.link], self.sock)

        for i in range(30):
            self.clock.monotonic.return_value = 100 + i / 2
            receive(i)
        for i in reversed(range(30)):
            receive(i)
        (row,), = self.rows()
        self.sock.sendto.assert_not_called()

        loop = asyncio.get_running_loop()
        unrelated, selected = Mock(), MagicMock()
        self.enterContext(patch.object(contact, 'socket'))
        self.enterContext(patch.object(contact, 'bind_interface'))
        self.enterContext(patch.object(contact, 'interfaces', self.routes))
        self.enterContext(patch.object(loop, 'sock_accept', side_effect=[
            (unrelated, ('192.168.1.10', 40000)), (selected, (self.addr[0], 40001))]))
        opening = BytesIO(hello())

        def read(conn, limit):
            self.assertIs(conn, selected)
            return opening.read(limit)

        self.enterContext(patch.object(loop, 'sock_recv', side_effect=read))
        write = self.enterContext(patch.object(loop, 'sock_sendall'))
        await session.accept(dict(command='honor_accept', id=row['id'], confirmed=True))
        self.sock.sendto.assert_called_once()
        data, dest = self.sock.sendto.call_args.args
        self.assertEqual((data[4:12], dest), ((29).to_bytes(8, 'big'), self.addr))
        unrelated.close.assert_called_once()
        self.assertEqual(self.results(), ['sent', 'contact', 'origin_changed'])
        write.assert_not_called()
        selected.send.assert_not_called()
        selected.sendall.assert_not_called()
        self.assertIsNone(session.listener)
        self.assertFalse(any(event == 'transfer' for event, _ in self.messages))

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
