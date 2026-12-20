# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic listener changes between TCP accept and Huawei Share discovery."""
import asyncio
import errno
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import direct
from test_huawei_native_compat import active_sender_reply, record
from test_huawei_onehop import EXT, ID, START, announce
from test_huawei_runtime import packet
from huawei_tcp import TCPStream
from network_routes import LANAddress


class LegacyRouting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.now = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.now.return_value = 10
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False, busy=False,
                           trusted_only=False, _observer_sleep=False, brand_hints={}, session=None,
                           destination=self.folder, launch=asyncio.create_task, reset=AsyncMock())
        self.engine.name = 'Mac'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.identity = LOCAL, 'fixture'
        self.share.receiver = Mock()
        self.read = self.share.receiver.transfer.auth.read_frame
        self.read.side_effect = EOFError  # Stop before authentication or offer handling.
        self.listen(12345)
        self.addAsyncCleanup(self.share._stop_incoming)

    def listen(self, port):
        self.share.listener, self.share.port, self.share.enabled = Mock(), port, True
        self.share.announce()

    def accept(self):
        connection = Mock()
        connection.getpeername.return_value = (HOST, 50000)
        stream = TCPStream(connection)
        self.share.listener.accept_stream.return_value = stream
        self.share._accept_ready(self.share.listener)
        return stream, self.share._incoming

    def replace(self):
        # A failed accept can race the next successful interface poll, with
        # no change to en0. Unlike a subnet change, this has no 1 s pause.
        previous = self.share.listener
        previous.accept_stream.side_effect = OSError(errno.ENETDOWN, 'synthetic')
        self.share._accept_ready(previous)
        self.assertIsNone(self.share.listener)
        self.now.return_value += .05
        self.listen(23456)

    def assert_stopped(self):
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.approve_receive.assert_not_called()
        self.engine.complete_received_files.assert_not_called()
        self.assertFalse(self.engine.session or self.share.active or self.share._awaiting_discovery)
        self.assertEqual(list(Path(self.folder).iterdir()), [])

    async def finish(self, first, second):
        await asyncio.gather(first, return_exceptions=True)
        await second
        self.assertTrue(first.cancelled())
        self.assert_stopped()

    async def accept_at_poll_return(self, outcome, *, start_wait=False):
        # By default, deliver accept and the interface result in one loop
        # turn, before receive() has run its first instruction.
        to_thread = asyncio.to_thread
        accepted = []

        async def worker(fn, *args):
            if fn is runtime.interfaces:
                accepted.extend(self.accept())
                if start_wait:
                    await asyncio.sleep(0)
                    self.assertIsNotNone(self.share._awaiting_discovery)
                return fn()
            return await to_thread(fn, *args)

        with (patch.object(runtime, 'interfaces', side_effect=[outcome]),
              patch.object(asyncio, 'to_thread', worker)):
            runner = asyncio.create_task(self.share.run())
            try:
                await asyncio.sleep(0)
                stream, task = accepted
                await asyncio.gather(task, return_exceptions=True)
                if not task.cancelled():
                    task.result()
                self.assertFalse(runner.done())
                self.assertFalse(self.share.enabled)
                self.assertIsNone(self.share.listener)
                self.assertEqual(stream.poll(), 0)
                self.assert_stopped()
                return stream, task
            finally:
                runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)

    async def test_ordinary_accepted_peer_survives_transient_interface_poll_failure(self):
        sys._androp_vendor_beta = False
        self.share._close_listener()
        self.listen(12346)
        self.share.datagram(record(packet()))
        stream, task = await self.accept_at_poll_return(OSError(errno.EAGAIN, 'synthetic'))
        self.read.assert_called_once_with(stream, 4)
        self.assertFalse(task.cancelled())

    async def test_legacy_accepted_peer_survives_transient_interface_poll_failure(self):
        self.share.datagram(record(mobile(mode=10, serviceData='port:2468,')))
        stream, task = await self.accept_at_poll_return(subprocess.TimeoutExpired('ifconfig', 3))
        self.read.assert_called_once_with(stream, 4)
        self.assertFalse(task.cancelled())

    async def test_transient_poll_failure_does_not_revive_expired_discovery(self):
        self.share.datagram(record(packet()))
        self.now.return_value += runtime.PEER_LIFETIME
        await self.accept_at_poll_return(OSError(errno.EAGAIN, 'synthetic'))
        self.read.assert_not_called()

    async def test_transient_poll_failure_retires_pending_source_check(self):
        _, task = await self.accept_at_poll_return(OSError(errno.EAGAIN, 'synthetic'), start_wait=True)
        self.assertTrue(task.cancelled())
        self.read.assert_not_called()

    async def test_network_down_error_stops_accepted_peer_before_read(self):
        self.share.datagram(record(packet()))
        _, task = await self.accept_at_poll_return(OSError(errno.ENETDOWN, 'synthetic'))
        self.assertTrue(task.cancelled())
        self.read.assert_not_called()

    async def test_eagain_after_successful_poll_still_retires_queued_stream(self):
        self.share.datagram(record(packet()))
        with patch.object(self.share, 'announce', side_effect=OSError(errno.EAGAIN, 'synthetic')) as announce:
            _, task = await self.accept_at_poll_return([LOCAL])
        announce.assert_called_once()
        self.assertTrue(task.cancelled())
        self.read.assert_not_called()

    async def test_missing_interface_stops_accepted_peer_before_read(self):
        self.share.datagram(record(packet()))
        _, task = await self.accept_at_poll_return([])
        self.assertTrue(task.cancelled())
        self.read.assert_not_called()

    async def test_changed_subnet_stops_accepted_peer_before_read(self):
        self.share.datagram(record(packet()))
        changed = LANAddress('en0', LOCAL.address, LOCAL.network.supernet())
        _, task = await self.accept_at_poll_return([changed])
        self.assertTrue(task.cancelled())
        self.read.assert_not_called()

    async def test_fresh_direct_reply_reaches_only_the_replacement_stream(self):
        old, first = self.accept()
        await asyncio.sleep(0)
        waiting = self.share._awaiting_discovery
        self.assertIsNotNone(waiting.check_started)
        self.replace()
        new, second = self.accept()
        await asyncio.sleep(0)
        # An HBN shared port and OneHop receipt never qualify either socket.
        for raw in (announce(serviceData='port:33651,'), START.post(ID, LOCAL.address),
                    direct(serviceData='port:33651,')):
            self.share.datagram(record(raw))
        self.assertFalse(self.share._awaiting_discovery.event.is_set())
        self.now.return_value += .02
        self.share.datagram(record(mobile(mode=10, extendServiceData=EXT, serviceData='port:2468,')))
        await self.finish(first, second)
        self.read.assert_called_once_with(new, 4)
        self.assertFalse(waiting.event.is_set())
        self.assertEqual((old.poll(), new.poll()), (0, 0))
        self.assertEqual(self.share._incoming_candidates(HOST)[0]['port'], 2468)

    async def test_replacement_before_first_task_turn_preserves_ordinary_route(self):
        self.share.datagram(record(direct(seqNo=0, serviceData='port:2468,')))
        old, first = self.accept()
        self.replace()
        new, second = self.accept()
        await self.finish(first, second)
        self.read.assert_called_once_with(new, 4)
        self.assertEqual((old.poll(), new.poll()), (0, 0))
        self.assertEqual(self.share._incoming_candidates(HOST)[0]['last'], 10)

    async def test_queued_one_shot_reply_does_not_carry_over_to_new_listener(self):
        old, first = self.accept()
        await asyncio.sleep(0)
        waiting = self.share._awaiting_discovery
        self.share.datagram(record(active_sender_reply()))
        self.assertTrue(waiting.event.is_set())
        # Replace after validation but before receive() resumes.
        self.replace()
        with patch.object(runtime, 'DISCOVERY_GRACE', .02):
            new, second = self.accept()
            await asyncio.sleep(0)
            self.share.datagram(record(direct(serviceData='port:33651,')))
            await self.finish(first, second)
        self.assertIsNone(waiting.response)
        self.read.assert_not_called()
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase='huawei_hbn_no_tcp_route')
        self.assertEqual((old.poll(), new.poll()), (0, 0))
        self.assertFalse(self.share._incoming_candidates(HOST))

    async def test_new_listener_hbn_record_does_not_label_old_queued_stream(self):
        old, task = self.accept()
        # A transient poll may preserve a queued stream before its first turn.
        self.share._close_listener(keep_queued=True)
        self.listen(23456)
        self.share.datagram(record(direct(serviceData='port:33651,')))
        with patch.object(runtime, 'DISCOVERY_GRACE', .01):
            await task
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected',
                                        phase='undiscovered_peer')
        self.assertNotIn('huawei_hbn_no_tcp_route', [c.kwargs.get('phase')
                         for c in self.share.emit.call_args_list])
        self.read.assert_not_called()
        self.assertEqual(old.poll(), 0)
        self.assert_stopped()

    async def test_busy_precedes_hbn_diagnostic(self):
        self.share.datagram(record(direct(serviceData='port:33651,')))
        self.engine.busy = True
        stream = Mock()
        stream.peer_address.return_value = HOST
        children = runtime.Processes()
        children.append(stream)
        await self.share.receive(stream, children)
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase='busy')
        self.assertNotIn('huawei_hbn_no_tcp_route', [c.kwargs.get('phase')
                         for c in self.share.emit.call_args_list])
        self.read.assert_not_called()
        self.assertTrue(children.stopped.is_set())

    async def test_listener_failure_does_not_interrupt_an_active_stream(self):
        loop = asyncio.get_running_loop()
        reading, release = asyncio.Event(), threading.Event()

        def hold_read(*args):
            loop.call_soon_threadsafe(reading.set)
            release.wait(3)
            raise EOFError

        self.read.side_effect = hold_read
        self.share.datagram(record(mobile(mode=10, serviceData='port:2468,')))
        stream, first = self.accept()
        try:
            await asyncio.wait_for(reading.wait(), 3)
            self.replace()
            extra, current = self.accept()
            self.assertIs(current, first)
            self.assertFalse(first.cancelling())
            self.assertIsNone(stream.poll())
            self.assertEqual(extra.poll(), 0)
        finally:
            release.set()
            await first
        self.read.assert_called_once_with(stream, 4)
        self.assertEqual(stream.poll(), 0)
        self.assert_stopped()
