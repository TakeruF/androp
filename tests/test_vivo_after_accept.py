# SPDX-License-Identifier: GPL-3.0-only
"""A phone may still be reading when it returns the PC Suite decision."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_vivo_connbase import PC, PHONE, SUITE, fixture
from test_vivo_native import IP, LINK, mobile_reply
from vivo_connbase import pc_connection_request
from vivo_discovery import picker_reply
import vivo_native
import vivo_request


class AfterAccept(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = SimpleNamespace(busy=False, trusted_only=False, publish_peers=Mock())
        self.receiver = vivo_native.VivoReceiver(engine, Mock(), searching=lambda: 1)
        self.receiver.sync(enabled=False)
        identity = picker_reply(mobile_reply(services=SUITE))[2]
        self.receiver._record_target(identity, IP, LINK, 1, PC)
        self.addCleanup(self.receiver._reset_targets)
        self.command = dict(command='vivo_request', id=self.receiver.rows()[0]['id'],
                            confirmed=True, attempt='a' * 32)
        self.events = []
        self.requester = vivo_request.VivoRequester(
            self.receiver, lambda name, **data: self.events.append((name, data)))
        self.enterContext(patch.object(vivo_native, 'interfaces', return_value=[LINK]))
        self.reader = asyncio.StreamReader()
        self.writer = Mock(drain=AsyncMock())
        self.connect = self.enterContext(patch.object(
            vivo_request, '_connect', return_value=(self.reader, self.writer)))
        self.accept = fixture(service_id=SUITE, target_id=PHONE, bytes=[1],
                              extra_info='{"connbaseVersion":3111,"mobilePcsuiteVersion":60011}')

    def check_end(self, code):
        self.connect.assert_awaited_once()
        self.writer.write.assert_called_once_with(pc_connection_request(PC))
        self.writer.drain.assert_awaited_once()
        self.writer.close.assert_called_once()
        self.assertIsNone(self.requester.job)
        expected = []
        for status in ('connecting', 'sent', code):
            expected.append(('diagnostic', dict(detail='vivo_request_' + status, phase='discovery')))
            expected.append(('vivo_request_status', dict(attempt=self.command['attempt'], code=status)))
        self.assertEqual(self.events, expected)

    async def test_peer_waiting_for_header_does_not_require_eof_or_another_write(self):
        # No EOF and no subsequent bytes. A second read would deadlock with
        # the phone's transport reader. Count calls even if a read is cancelled.
        def decision():
            self.reader.feed_data(self.accept[:-1])
            asyncio.get_running_loop().call_soon(self.reader.feed_data, self.accept[-1:])

        self.writer.drain.side_effect = decision
        with patch.object(self.reader, 'readexactly', wraps=self.reader.readexactly) as read:
            async with asyncio.timeout(2):
                await self.requester.request(self.command)
            self.assertEqual([c.args for c in read.await_args_list], [(14,), (len(self.accept) - 14,)])
        self.assertFalse(self.reader.at_eof())
        self.check_end('accepted')

    async def test_cancel_after_decoding_before_route_confirmation_wins(self):
        # Hold the real route check only after wait_for_reply has decoded
        # the first frame. A second, already queued frame must stay untouched.
        checking = asyncio.Event()
        tail = fixture(service_id=SUITE, bytes=[3])
        original = self.receiver._valid_route

        async def validate(target, current):
            if self.writer.drain.await_count:
                checking.set()
                await asyncio.Future()
            return await original(target, current)

        self.writer.drain.side_effect = lambda: self.reader.feed_data(self.accept + tail)
        with patch.object(self.receiver, '_valid_route', validate):
            async with asyncio.timeout(2), asyncio.TaskGroup() as group:
                job = group.create_task(self.requester.request(self.command))
                await checking.wait()
                self.requester.cancel(self.command['attempt'])
        self.assertTrue(job.cancelled())
        self.check_end('cancelled')
        self.assertEqual(await asyncio.wait_for(self.reader.readexactly(len(tail)), 1), tail)
