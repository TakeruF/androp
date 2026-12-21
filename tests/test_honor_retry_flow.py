# SPDX-License-Identifier: GPL-3.0-only
"""Offline HONOR invitation expiry and retry using synthetic packets only."""
import asyncio
import errno
import unittest
from unittest.mock import Mock, patch

import honor_contact as contact
import honor_native as native
from test_honor_native import lan, query


class HonorRetryFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.link = lan(1)
        self.clock = self.enterContext(patch.object(native, 'time'))
        self.clock.monotonic.return_value = 100
        self.enterContext(patch.object(native, 'interfaces', return_value=[self.link]))
        self.enterContext(patch.object(native, 'wifi_channel', return_value=None))
        self.events = []
        self.responder = native.HonorResponder(
            lambda name, **data: self.events.append((name, data)), allowed=lambda: True)
        self.sock = Mock()
        self.sock.sendto.side_effect = lambda data, target: len(data)

    def observe(self, ip='192.168.1.9', mid=1, port=49321):
        packet = query(flags=b'\0', token=b'test')
        packet = packet[:2] + mid.to_bytes(2, 'big') + packet[4:]
        self.responder.observe(packet, (ip, port), self.link, [self.link], self.sock)

    def rows(self):
        return [data['candidates'] for name, data in self.events if name == 'honor_candidates'][-1]

    async def test_pre_send_failure_allows_new_request_with_new_confirmation(self):
        for failure in (OSError(errno.EADDRINUSE, 'occupied'), PermissionError('denied')):
            with self.subTest(failure=type(failure).__name__):
                self.responder.clear()
                self.observe()
                old = self.rows()[0]['id']
                self.assertFalse(await self.responder.accept(old, before_send=Mock(side_effect=failure)))
                self.assertEqual(self.rows(), [])
                self.sock.sendto.assert_not_called()
                self.observe(mid=2)
                self.assertEqual(len(self.rows()), 1)
                new, = self.rows()
                self.assertNotEqual(old, new['id'])
                self.assertFalse(await self.responder.accept(old))
                self.assertTrue(await self.responder.accept(new['id']))
                self.sock.sendto.assert_called_once()
                self.sock.reset_mock()

    async def test_expired_entries_do_not_block_new_query_at_capacity(self):
        for i in range(native._MAX_INVITATIONS):
            self.observe(ip=f'192.168.1.{10 + i}')
        self.assertEqual(len(self.rows()), native._MAX_INVITATIONS)
        self.clock.monotonic.return_value = 115
        self.observe(ip='192.168.1.99')
        self.assertEqual(len(self.rows()), 1)
        new, = self.rows()
        self.assertEqual(new['address'], '192.168.1.99')
        self.sock.sendto.assert_not_called()

    async def test_failure_after_send_attempt_still_requires_cooldown(self):
        self.observe()
        old = self.rows()[0]['id']
        self.sock.sendto.side_effect = OSError('uncertain send')
        self.assertFalse(await self.responder.accept(old))
        self.observe(mid=2)
        self.assertEqual(self.rows(), [])
        self.assertFalse(await self.responder.accept(old))
        self.sock.sendto.assert_called_once()

    async def test_expired_cooldowns_do_not_consume_capacity(self):
        for i in range(native._MAX_INVITATIONS):
            self.observe(ip=f'192.168.1.{10 + i}')
            handle = self.responder._pending[f'192.168.1.{10 + i}'].handle
            self.assertTrue(await self.responder.accept(handle))
        self.clock.monotonic.return_value = 115
        self.observe(ip='192.168.1.99')
        self.assertEqual(len(self.rows()), 1)
        row, = self.rows()
        self.assertEqual(row['address'], '192.168.1.99')

    async def test_replaced_endpoint_needs_its_own_confirmation(self):
        self.observe(port=49321)
        old = self.rows()[0]['id']
        self.observe(mid=2, port=49322)
        new = self.rows()[0]['id']
        self.assertNotEqual(old, new)
        self.assertFalse(await self.responder.accept(old))
        self.sock.sendto.assert_not_called()
        self.assertTrue(await self.responder.accept(new))
        self.assertEqual(self.sock.sendto.call_args.args[1], ('192.168.1.9', 49322))

    async def test_stop_after_reply_allows_fresh_request_with_confirmation(self):
        started = asyncio.Event()
        listener = Mock()
        session = contact.HonorContact(lambda name, **data: self.events.append((name, data)),
                                       lambda: True)
        self.responder = session.responder
        self.observe()
        old = self.rows()[0]['id']

        async def wait_for_contact(*args):
            started.set()
            await asyncio.Event().wait()

        with (patch.object(contact, 'socket', Mock(socket=Mock(return_value=listener))),
              patch.object(contact, '_listen'),
              patch.object(session, '_observe', side_effect=wait_for_contact)):
            job = asyncio.create_task(session.accept(
                dict(command='honor_accept', id=old, confirmed=True)))
            await started.wait()
            self.assertEqual(self.sock.sendto.call_count, 1)
            session.stop()
            with self.assertRaises(asyncio.CancelledError):
                await job
        listener.close.assert_called_once()
        self.assertIsNone(session.job)
        self.assertIsNone(session.listener)
        self.observe(mid=2)
        self.assertEqual(len(self.rows()), 1)
        new, = self.rows()
        self.assertNotEqual(old, new['id'])
        await session.accept(dict(command='honor_accept', id=old, confirmed=True))
        await session.accept(dict(command='honor_accept', id=new['id'], confirmed=False))
        self.assertEqual(self.sock.sendto.call_count, 1)
