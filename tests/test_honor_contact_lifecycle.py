# SPDX-License-Identifier: GPL-3.0-only
"""Successive one-shot HONOR replies on one TCP port. Only TCP uses loopback."""
import asyncio
import errno
import ipaddress
import socket
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

from test_honor_native import query
from test_honor_opening import hello
import honor_contact as contact
import honor_native as native
from network_routes import LANAddress, bind_interface


class LoopbackTCP(socket.socket):
    """Check the real production interface pin before any Darwin bind."""

    def check_pin(self):
        if sys.platform == 'darwin':
            index = socket.if_nametoindex('lo0')
            if (not index or socket.if_indextoname(index) != 'lo0'
                    or self.getsockopt(socket.IPPROTO_IP, 25) != index
                    or self.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT)):
                raise AssertionError('expected an exclusive lo0 socket')

    def bind(self, endpoint):
        host, port = endpoint
        if host != '127.0.0.1' and not (sys.platform == 'darwin' and host == '0.0.0.0'):
            raise AssertionError('unexpected bind address')
        if port and (port == 5700 or port != contact._CONTROL_PORT):
            raise AssertionError('expected the test-assigned port')
        self.check_pin()
        super().bind(endpoint)
        self.check_pin()

    def listen(self, backlog):
        self.check_pin()
        if self.getsockname()[0] != '127.0.0.1' and not getattr(self, 'wildcard_owner', False):
            raise AssertionError('the reservation must never listen')
        super().listen(backlog)
        self.check_pin()


class HonorContactLifecycle(unittest.IsolatedAsyncioTestCase):
    host = '127.0.0.1'

    def setUp(self):
        self.link = LANAddress('lo0', self.host, ipaddress.ip_network('127.0.0.0/8'))
        for module in (contact, native):
            self.enterContext(patch.object(module, 'interfaces', return_value=[self.link]))
            self.enterContext(patch.object(module, '_link', return_value=self.link))
            self.enterContext(patch.object(module, '_source', lambda ip, *_: ip == self.host))
        self.enterContext(patch.object(socket, 'socket', LoopbackTCP))
        self.enterContext(patch.object(native, 'wifi_channel', return_value=None))
        self.clock = self.enterContext(patch.object(native, 'time'))
        self.clock.monotonic.return_value = 100
        self.udp = Mock()
        self.candidates = []
        self.progress = []
        self.diagnostics = []
        self.session = contact.HonorContact(self.emit, lambda: True)

    def emit(self, event, **fields):
        if event == 'honor_candidates':
            self.candidates = fields['candidates']
        elif event == 'honor_progress':
            self.progress.append(fields['code'])
        elif event == 'diagnostic':
            self.diagnostics.append(fields['detail'])
        else:
            self.fail('unexpected event during contact')

    def discover(self, device, token):
        primary = b'\x10\x0e\x80\x01' + bytes(6) + b'\x06' + device
        packet = query(flags=b'\0', token=token).replace(b'050e01010101', primary.hex().encode(), 1)
        self.session.responder._expire()
        self.session.responder.observe(packet, (self.host, 49001), self.link, [self.link], self.udp)
        if self.candidates:
            row, = self.candidates
            return dict(command='honor_accept', id=row['id'], confirmed=True)

    async def exchange(self, request, port, token, device, expected):
        self.progress.clear()
        self.diagnostics.clear()
        replies = self.udp.sendto.call_count
        with socket.socket() as phone, patch.object(contact, '_CONTROL_PORT', port):
            bind_interface(phone, 'lo0')
            phone.bind((self.host, 0))
            phone.settimeout(2)

            def on_reply(packet, target):
                self.assertEqual(target, (self.host, 49001))
                self.assertEqual(packet[4:4 + len(token)], token)
                endpoint = self.session.listener.getsockname()
                self.assertEqual(endpoint[0], self.host)
                self.assertGreater(endpoint[1], 0)
                if port:
                    self.assertEqual(endpoint[1], port)
                self.session.listener.check_pin()
                phone.check_pin()
                phone.connect(endpoint)
                phone.check_pin()
                phone.sendall(hello(summary=device.hex().encode()))
                return len(packet)

            self.udp.sendto.side_effect = on_reply
            async with asyncio.timeout(3):
                await self.session.accept(request)
            self.assertEqual(self.progress, ['sent', 'contact', expected])
            self.assertEqual(self.udp.sendto.call_count, replies + 1)
            self.assertEqual('honor_native_origin_consistent' in self.diagnostics, expected == 'hello')
            self.assertIsNone(self.session.listener)
            self.assertIsNone(self.session.job)
            # The Mac must close first, without writing. Closing the phone
            # first would leave TIME_WAIT on the wrong end for this regression.
            self.assertEqual(phone.recv(1), b'')
            return phone.getpeername()[1]

    async def test_fresh_approval_after_mac_closes_first(self):
        first = self.discover(b'ABCDEF', b'one')
        port = await self.exchange(first, 0, b'one', b'ABCDEF', 'hello')

        # Advance the discovery cooldown only, leaving the TCP clock alone.
        self.clock.monotonic.return_value = 114.999
        self.assertIsNone(self.discover(b'ABCDEF', b'two'))
        self.clock.monotonic.return_value = 115
        second = self.discover(b'ABCDEF', b'two')
        self.assertNotEqual(first['id'], second['id'])
        await self.session.accept(first)
        await self.session.accept(second | {'confirmed': False})
        self.assertEqual(self.progress[-1], 'expired')
        self.udp.sendto.assert_called_once()
        await self.exchange(second, port, b'two', b'ABCDEF', 'hello')

    async def test_prior_id_cannot_follow_the_port_into_a_new_selection(self):
        first = self.discover(b'ABCDEF', b'one')
        port = await self.exchange(first, 0, b'one', b'ABCDEF', 'hello')
        self.clock.monotonic.return_value = 115
        second = self.discover(b'UVWXYZ', b'two')
        await self.exchange(second, port, b'two', b'ABCDEF', 'origin_changed')
        self.clock.monotonic.return_value = 130
        third = self.discover(b'UVWXYZ', b'three')
        await self.exchange(third, port, b'three', b'UVWXYZ', 'hello')

    async def assert_occupied(self, host, reuse):
        with socket.socket() as owner:
            bind_interface(owner, 'lo0')
            owner.wildcard_owner = host == '0.0.0.0'
            owner.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, int(reuse))
            owner.bind((host, 0))
            owner.listen(1)
            endpoint = owner.getsockname()
            self.assertGreater(endpoint[1], 0)
            with patch.object(contact, '_CONTROL_PORT', endpoint[1]):
                await self.session.accept(self.discover(b'ABCDEF', b'one'))
            self.assertEqual(self.udp.sendto.call_count, 0)
            self.assertEqual(self.progress, ['port_busy'])
            owner.check_pin()
            self.assertEqual(owner.getsockname(), endpoint)
            self.assertIsNone(self.session.listener)
            self.assertIsNone(self.session.job)

    async def test_live_listener_still_blocks_the_discovery_reply(self):
        await self.assert_occupied(self.host, True)

    @unittest.skipUnless(sys.platform == 'darwin', 'requires Darwin IP_BOUND_IF')
    async def test_wildcard_listener_blocks_the_discovery_reply(self):
        await self.assert_occupied('0.0.0.0', False)

    @unittest.skipUnless(sys.platform == 'darwin', 'requires Darwin IP_BOUND_IF')
    async def test_reusable_wildcard_listener_blocks_the_discovery_reply(self):
        await self.assert_occupied('0.0.0.0', True)

    async def test_darwin_wildcard_conflict_never_reaches_listen(self):
        # Model the observed Darwin asymmetry. A specific bind with reuse
        # would succeed and divert connections from the existing wildcard.
        listener, guard = Mock(), MagicMock()
        guard.__enter__.return_value = guard
        guard.bind.side_effect = OSError(errno.EADDRINUSE, 'wildcard occupied')

        def bind(endpoint):
            if endpoint[0] != self.host or not listener.setsockopt.called:
                raise OSError(errno.EADDRINUSE, 'occupied')

        listener.bind.side_effect = bind
        with (patch.object(sys, 'platform', 'darwin'), patch.object(contact, 'bind_interface'),
              patch.object(socket, 'socket', side_effect=[listener, guard])):
            await self.session.accept(self.discover(b'ABCDEF', b'one'))
        self.assertEqual(self.udp.sendto.call_count, 0)
        self.assertEqual(self.progress, ['port_busy'])
        listener.listen.assert_not_called()
        listener.close.assert_called_once()
        guard.bind.assert_called_once_with(('0.0.0.0', contact._CONTROL_PORT))
        guard.listen.assert_not_called()
        guard.__exit__.assert_called_once()

    async def test_darwin_reservation_held_until_listen_failure(self):
        listener, guard = Mock(), MagicMock()
        guard.__enter__.return_value = guard
        listener.bind.side_effect = [OSError(errno.EADDRINUSE, 'busy'), None]

        def fail_listen(backlog):
            guard.bind.assert_called_once_with(('0.0.0.0', contact._CONTROL_PORT))
            guard.__exit__.assert_not_called()
            guard.close.assert_not_called()
            raise OSError(errno.EADDRINUSE, 'busy')

        listener.listen.side_effect = fail_listen
        with (patch.object(sys, 'platform', 'darwin'), patch.object(contact, 'bind_interface') as pin,
              patch.object(socket, 'socket', side_effect=[listener, guard])):
            await self.session.accept(self.discover(b'ABCDEF', b'one'))
        pin.assert_any_call(guard, 'lo0')
        listener.listen.assert_called_once()
        listener.close.assert_called_once()
        guard.listen.assert_not_called()
        guard.__exit__.assert_called_once()
        self.udp.sendto.assert_not_called()
        self.assertEqual(self.progress, ['port_busy'])
