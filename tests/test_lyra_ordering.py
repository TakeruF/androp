# SPDX-License-Identifier: GPL-3.0-only
"""Control ordering with real Lyra framing and KCP queues, without sockets."""
import asyncio
from contextlib import asynccontextmanager
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import test_lyra_receipt_compat as fixture
else:
    import test_lyra_receipt_compat as fixture

tx = fixture.tx
REQUEST = tx.business(2, 7, (1, 1), (2, b'job'))
RECEIPT = fixture.packet(bytes.fromhex('080812020801'))
END = tx.frame(5, tx.integer(1, 1), tx.integer(2, 1))


@asynccontextmanager
async def channels():
    # No OS descriptors. Feed datagrams only to the other in-memory KCP.
    loop = asyncio.get_running_loop()
    with patch.object(loop, 'add_reader'), patch.object(loop, 'remove_reader'):
        a, b = [tx.LyraKCP(Mock(fileno=Mock(return_value=i))) for i in (10, 11)]
        a._sock.send.side_effect = lambda raw: loop.call_soon(b._input, raw)
        b._sock.send.side_effect = lambda raw: loop.call_soon(a._input, raw)
        try:
            async with asyncio.timeout(3):
                mac, phone = await asyncio.gather(tx.LyraChannel.open(a), tx.LyraChannel.accept(b))
                async with tx.control(mac) as control:
                    yield a, b, control, phone
                assert mac._kcp is a
        finally:
            a.close()
            b.close()


class Ordering(unittest.IsolatedAsyncioTestCase):
    async def test_coalesced_end_and_receipt_already_in_channel(self):
        async with channels() as (link, peer, control, phone):
            records = []
            with patch.object(peer, 'send', side_effect=records.append):
                await phone.send(END)
                await phone.send(RECEIPT)
            await peer.send(b''.join(records))
            await control.receive(5)
            self.assertTrue(control.channel._buf)
            self.assertFalse(link._messages)
            sent = link._send_next
            with self.assertRaisesRegex(ValueError, 'Premature'):
                await control.request(REQUEST)
            self.assertEqual(link._send_next, sent)

    async def test_queued_receipt_after_heartbeat_and_suspended_dequeue(self):
        async with channels() as (link, peer, control, phone):
            await phone._physical(4, tx.pb((1, 10)))
            await phone.send(RECEIPT)
            await peer.drain()
            self.assertEqual(len(link._messages), 2)
            read = link.receive
            entered, release = asyncio.Event(), asyncio.Event()

            async def hold():
                raw = await read()
                if not link._messages:
                    entered.set()
                    await release.wait()
                return raw

            with patch.object(link, 'receive', hold):
                task = asyncio.create_task(control.request(REQUEST))
                try:
                    await entered.wait()
                    self.assertFalse(task.done())
                    self.assertFalse(control.blocked())
                    release.set()
                    with self.assertRaisesRegex(ValueError, 'Premature'):
                        await task
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertEqual(len(peer._messages), 1)  # heartbeat reply only

    async def test_incomplete_channel_record_cannot_straddle_request(self):
        async with channels() as (link, peer, control, phone):
            records = []
            with patch.object(peer, 'send', side_effect=records.append):
                await phone.send(RECEIPT)
            raw, = records
            await peer.send(raw[:2])
            await peer.drain()
            sent = link._send_next
            task = asyncio.create_task(control.request(REQUEST))
            try:
                while not control.channel._buf and not task.done():
                    await asyncio.sleep(0)
                self.assertEqual(control.channel._buf, raw[:2])
                self.assertFalse(control.blocked())
                await peer.send(raw[2:])
                with self.assertRaisesRegex(ValueError, 'Premature'):
                    await task
                self.assertEqual(link._send_next, sent)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_response_after_dispatch_before_send_returns(self):
        async with channels() as (_, _, control, phone):
            send = control.channel.send

            async def slow_return(raw):
                await send(raw)
                self.assertEqual(await phone.receive(), REQUEST)
                await phone.send(RECEIPT)
                await asyncio.shield(control.pending)

            with patch.object(control.channel, 'send', slow_return):
                await control.request(REQUEST)
                self.assertEqual(await control.message(8), {1: 1})

    async def test_heartbeat_alone_does_not_prevent_request(self):
        async with channels() as (_, peer, control, phone):
            await phone._physical(4, tx.pb((1, 10)))
            await peer.drain()
            await control.request(REQUEST)
            self.assertEqual(await phone.receive(), REQUEST)
            await phone.send(RECEIPT)
            self.assertEqual(await control.message(8), {1: 1})

    async def test_woken_reader_is_not_idle_even_after_kcp_queue_empties(self):
        async with channels() as (link, _, control, phone):
            read = link.receive
            dequeued, resume = asyncio.Event(), asyncio.Event()

            async def hold():
                raw = await read()
                dequeued.set()
                await resume.wait()
                return raw

            with patch.object(link, 'receive', hold):
                self.assertFalse(await control.ready())
                await phone.send(RECEIPT)
                await dequeued.wait()
                self.assertFalse(link._messages)
                self.assertFalse(control.pending.done())
                self.assertFalse(control.blocked())
                resume.set()
                with self.assertRaisesRegex(ValueError, 'Premature'):
                    await control.request(REQUEST)

    async def test_input_while_kcp_send_window_closed_is_early(self):
        async with channels() as (link, _, control, phone):
            await link.drain()
            link._remote_window = 0
            space = link._space
            entered = asyncio.Event()

            async def blocked():
                entered.set()
                await space()

            with patch.object(link, '_space', blocked):
                task = asyncio.create_task(control.request(REQUEST))
                try:
                    await entered.wait()
                    await phone.send(RECEIPT)
                    with self.assertRaisesRegex(ValueError, 'Premature'):
                        await task
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_peer_cancel_stays_declined(self):
        async with channels() as (_, peer, control, phone):
            await phone.send(fixture.packet(fixture.SMALL.cancel[0]))
            await peer.drain()
            with self.assertRaises(tx.Declined):
                await control.request(REQUEST)

    async def test_cancel_during_preflight_leaves_no_reader(self):
        async with channels() as (link, peer, control, phone):
            await phone.send(RECEIPT)
            await peer.drain()
            entered = asyncio.Event()
            read = link.receive

            async def hold():
                await read()
                entered.set()
                await asyncio.Event().wait()

            with patch.object(link, 'receive', hold):
                task = asyncio.create_task(control.request(REQUEST))
                await entered.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                pending = control.pending
        self.assertTrue(pending.cancelled())
