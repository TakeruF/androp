# SPDX-License-Identifier: GPL-3.0-only
"""Successive one-shot HONOR replies on one TCP port. Only TCP uses loopback."""
import asyncio
import ipaddress
import socket
import unittest
from unittest.mock import Mock, patch

from test_honor_native import query
from test_honor_opening import hello
import honor_contact as contact
import honor_native as native
from network_routes import LANAddress


class HonorContactLifecycle(unittest.IsolatedAsyncioTestCase):
    host = '127.0.0.1'

    def setUp(self):
        self.link = LANAddress('lo0', self.host, ipaddress.ip_network('127.0.0.0/8'))
        for module in (contact, native):
            self.enterContext(patch.object(module, 'interfaces', return_value=[self.link]))
            self.enterContext(patch.object(module, '_link', return_value=self.link))
            self.enterContext(patch.object(module, '_source', lambda ip, *_: ip == self.host))
        self.enterContext(patch.object(contact, 'bind_interface'))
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
            phone.settimeout(2)

            def on_reply(packet, target):
                self.assertEqual(target, (self.host, 49001))
                self.assertEqual(packet[4:4 + len(token)], token)
                endpoint = self.session.listener.getsockname()
                self.assertEqual(endpoint[0], self.host)
                if port:
                    self.assertEqual(endpoint[1], port)
                phone.connect(endpoint)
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

    async def test_live_listener_still_blocks_the_discovery_reply(self):
        with socket.socket() as owner:
            owner.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            owner.bind((self.host, 0))
            owner.listen(1)
            with patch.object(contact, '_CONTROL_PORT', owner.getsockname()[1]):
                await self.session.accept(self.discover(b'ABCDEF', b'one'))
            self.assertEqual(self.progress, ['port_busy'])
            self.udp.sendto.assert_not_called()
            self.assertIsNone(self.session.listener)
            self.assertIsNone(self.session.job)
