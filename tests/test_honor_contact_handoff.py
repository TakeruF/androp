# SPDX-License-Identifier: GPL-3.0-only
"""One discovery approval, an empty TCP connection and a retried opening."""
import asyncio
from io import BytesIO
import ipaddress
import socket
import unittest
from unittest.mock import Mock, patch

from test_honor_native import lan, query
from test_honor_opening import hello
import honor_contact as contact
import honor_native as native
from network_routes import LANAddress


class HonorHandoff(unittest.IsolatedAsyncioTestCase):
    phone = '192.168.1.9'
    link = lan(1)

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.udp = Mock()
        self.udp.sendto.side_effect = lambda packet, _: len(packet)
        self.events = []
        self.session = contact.HonorContact(self.emit, lambda: True)
        self.enterContext(patch.object(native, 'wifi_channel', return_value=None))
        self.enterContext(patch.object(native, 'interfaces', lambda: [self.link]))
        self.enterContext(patch.object(contact, 'interfaces', lambda: [self.link]))

    def emit(self, event, **fields):
        self.events.append((event, fields))

    def select(self, *, known=True):
        packet = query(flags=b'\0', token=b'selected')
        if known:
            # Replace the fixture's unknown record with a compact public ID.
            primary = b'\x10\x0e\x80\x01' + bytes(6) + b'\x06' + bytes.fromhex('020000000042')
            packet = packet.replace(b'050e01010101', primary.hex().encode(), 1)
        self.session.responder.observe(packet, (self.phone, 49001), self.link, [self.link], self.udp)
        row, = self.events[-1][1]['candidates']
        self.udp.sendto.assert_not_called()
        return dict(command='honor_accept', id=row['id'], confirmed=True)

    def check_result(self, *result):
        self.udp.sendto.assert_called_once()
        packet, dest = self.udp.sendto.call_args.args
        self.assertEqual((packet[4:12], dest), (b'selected', (self.phone, 49001)))
        self.assertEqual(native.classify_honor_lan(packet), 'apple_response')
        self.assertIsNone(self.session.listener)
        self.assertIsNone(self.session.job)
        self.assertEqual([d['code'] for e, d in self.events if e == 'honor_progress'],
                         ['sent', 'contact', *result])
        self.assertEqual({e for e, _ in self.events}, {'honor_candidates', 'honor_progress', 'diagnostic'})
        self.assertEqual(sum(d['detail'] == 'honor_native_origin_consistent'
                             for e, d in self.events if e == 'diagnostic'), int(result == ('hello',)))

    def simulate(self, *connections, waiting=None):
        listener = self.enterContext(patch.object(contact, 'socket')).socket.return_value
        self.enterContext(patch.object(contact, 'bind_interface'))
        queue = list(connections)

        async def accept(sock):
            self.assertIs(sock, listener)
            self.assertFalse(listener.close.called)
            if not queue and waiting is not None:
                waiting.set()
                await asyncio.Future()
            stream, address = queue.pop(0)
            return stream, (address, 50000 + len(queue))

        self.enterContext(patch.object(self.loop, 'sock_accept', accept))
        self.enterContext(patch.object(self.loop, 'sock_recv', side_effect=lambda conn, n: conn.read(n)))
        self.addCleanup(lambda: self.assertTrue(listener.close.called))

    async def test_empty_then_unrelated_then_selected_opening(self):
        empty, other, retry = BytesIO(), BytesIO(hello()), BytesIO(hello())
        self.simulate((empty, self.phone), (other, '192.168.1.10'), (retry, self.phone))
        await self.session.accept(self.select())
        self.check_result('hello')
        self.assertTrue(empty.closed and other.closed and retry.closed)

    async def test_retry_must_match_original_advertisement(self):
        wrong = BytesIO(hello(summary=b'020000000043'))
        self.simulate((BytesIO(), self.phone), (wrong, self.phone))
        await self.session.accept(self.select())
        self.check_result('origin_changed')

    async def test_reset_before_first_byte_keeps_the_same_read_deadline(self):
        reset = BytesIO()
        reset.read = Mock(side_effect=ConnectionResetError)
        self.simulate((reset, self.phone), (BytesIO(hello()), self.phone))
        with patch.object(asyncio, 'timeout_at', wraps=asyncio.timeout_at) as timer:
            await self.session.accept(self.select())
        self.check_result('hello')
        # Both reads and the intervening accept share one absolute limit.
        self.assertEqual(len({call.args[0] for call in timer.call_args_list[-3:]}), 1)

    async def test_route_lost_before_retry_read(self):
        retry = BytesIO(hello())
        retry.read = Mock(side_effect=AssertionError('read after route loss'))
        self.simulate((BytesIO(), self.phone), (retry, self.phone))
        with patch.object(contact, 'interfaces', side_effect=[[self.link], [self.link], []]):
            await self.session.accept(self.select())
        self.check_result('stopped')
        self.assertTrue(retry.closed)

    async def test_route_recheck_cannot_extend_retry_window(self):
        retry = BytesIO(hello())
        retry.read = Mock(side_effect=AssertionError('read after deadline'))
        self.simulate((BytesIO(), self.phone), (retry, self.phone))
        clock = self.loop.time
        checks = 0

        def routes():
            nonlocal checks
            checks += 1
            return [self.link]

        def now():
            return clock() + (contact._OPEN_WAIT if checks >= 3 else 0)

        with (patch.object(contact, 'interfaces', routes), patch.object(self.loop, 'time', now),
              patch.object(self.loop, 'slow_callback_duration', 5)):
            await self.session.accept(self.select())
        self.check_result()
        self.assertTrue(retry.closed)

    async def test_partial_frame_is_terminal(self):
        self.simulate((BytesIO(hello()[:1]), self.phone))
        await self.session.accept(self.select())
        self.check_result('unrecognized')

    async def test_unknown_origin_cannot_retry(self):
        self.simulate((BytesIO(), self.phone))
        await self.session.accept(self.select(known=False))
        self.check_result()

    async def test_second_empty_connection_is_terminal(self):
        retry = BytesIO()
        self.simulate((BytesIO(), self.phone), (retry, self.phone))
        await self.session.accept(self.select())
        self.check_result()
        self.assertTrue(retry.closed)

    async def test_stop_while_waiting_for_retry(self):
        waiting = asyncio.Event()
        self.simulate((BytesIO(), self.phone), waiting=waiting)
        async with asyncio.timeout(2):
            job = asyncio.create_task(self.session.accept(self.select()))
            await waiting.wait()
            self.session.stop()
            with self.assertRaises(asyncio.CancelledError):
                await job
        self.check_result('stopped')

    async def test_no_retry_preserves_contact_without_restarting_wait(self):
        waiting = asyncio.Event()
        self.simulate((BytesIO(), self.phone), waiting=waiting)
        with patch.object(contact, '_OPEN_WAIT', 0.1):
            async with asyncio.timeout(1):
                await self.session.accept(self.select())
        self.assertTrue(waiting.is_set())
        self.check_result()

    async def test_loopback_two_queued_connections_on_one_reply(self):
        # Only the TCP connections are real. Bind an ephemeral loopback port.
        self.phone = '127.0.0.1'
        self.link = LANAddress('lo0', self.phone, ipaddress.ip_network('127.0.0.0/8'))
        for module in (contact, native):
            self.enterContext(patch.object(module, '_link', return_value=self.link))
            self.enterContext(patch.object(module, '_source', lambda ip, *_: ip == self.phone))
        self.enterContext(patch.object(contact, '_CONTROL_PORT', 0))
        with socket.socket() as first, socket.socket() as retry:
            try:
                first.bind((self.phone, 0))
            except PermissionError:
                self.skipTest('loopback bind denied by sandbox')

            def on_reply(packet, dest):
                endpoint = self.session.listener.getsockname()
                self.assertEqual(endpoint[0], self.phone)
                for sock in (first, retry):
                    sock.settimeout(2)
                    sock.connect(endpoint)
                    if sock is first:
                        sock.shutdown(socket.SHUT_WR)
                    else:
                        sock.sendall(hello())
                return len(packet)

            self.udp.sendto.side_effect = on_reply
            async with asyncio.timeout(3):
                await self.session.accept(self.select())
            self.check_result('hello')
            self.assertEqual(first.recv(1), b'')
            self.assertEqual(retry.recv(1), b'')
