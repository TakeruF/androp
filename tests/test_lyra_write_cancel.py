# SPDX-License-Identifier: GPL-3.0-only
"""Local KCP write stalls on authenticated, in-memory Lyra channels."""
import asyncio
from contextlib import asynccontextmanager
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_ordering import REQUEST, RECEIPT, channels, tx
else:
    from test_lyra_ordering import REQUEST, RECEIPT, channels, tx

import lyra_kcp as kcp


def retry(link):
    # Advance only the KCP retry, leaving the request deadline intact.
    for part in link._pending.values():
        part.sent -= kcp._RTO
    link._timer.cancel()
    link._retry()


@asynccontextmanager
async def stalled(raw, *, last=False, permanent=False, wait_reply=False):
    async with channels() as (link, peer, control, phone):
        await asyncio.gather(link.drain(), peer.drain())
        blocked = asyncio.Event()
        attempts = []
        send = link._sock.send
        dispatch = control.channel.send

        async def slow_return(data):
            await dispatch(data)
            await asyncio.shield(control.pending)

        def write(packet):
            if packet[4] == kcp._PUSH and (not last or not packet[5]):
                attempts.append(packet)
                if permanent or len(attempts) == 1:
                    blocked.set()
                    raise BlockingIOError
            return send(packet)

        with (patch.object(link._sock, 'send', write),
              patch.object(control.channel, 'send', slow_return if wait_reply else dispatch)):
            task = asyncio.create_task(control.request(raw))
            try:
                await blocked.wait()
                yield link, peer, control, phone, task, attempts
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class WriteCancel(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_before_offer_retry_or_permanent_stall(self):
        offer = tx.business(1, 1, (1, 1), (5, tx.pb((1, b'example.txt'))))
        for permanent in (False, True):
            with self.subTest(permanent=permanent):
                async with stalled(offer, permanent=permanent) as (link, peer, c, phone, task, attempts):
                    await phone.send(tx.business(2, 3, (1, 1)))
                    await asyncio.shield(c.pending)
                    with self.assertRaises(tx.Declined):
                        await task
                    self.assertEqual(len(attempts), 1)
                    self.assertFalse(peer._messages or link._pending)
                    self.assertTrue(link._timer.cancelled())

    async def test_cancel_at_retry_of_last_fragment(self):
        raw = tx.frame(3, tx.node(5, 4, b'x' * kcp._MSS))
        for tag in (4, 5):
            with self.subTest(tag=tag):
                async with stalled(raw, last=True) as (link, peer, c, phone, task, attempts):
                    self.assertTrue(peer._partial)
                    await phone.send(tx.business(2, tag, (1, 1)))
                    # Run the timer as soon as the reader finishes, even if
                    # the waiting sender has not been scheduled again yet.
                    while not c.pending.done():
                        await asyncio.sleep(0)
                    retry(link)
                    with self.assertRaises(tx.Declined):
                        await task
                    self.assertEqual(len(attempts), 1)
                    self.assertFalse(peer._messages or link._pending)

    async def test_reply_after_successful_retry_before_send_returns(self):
        for reply in (RECEIPT, tx.business(2, 3, (1, 1))):
            with self.subTest(cancel=reply != RECEIPT):
                async with stalled(REQUEST, wait_reply=True) as (link, _, c, phone, task, attempts):
                    retry(link)
                    self.assertEqual(await phone.receive(), REQUEST)
                    await phone.send(reply)
                    await task  # The entire request was already submitted.
                    if reply == RECEIPT:
                        self.assertEqual(await c.message(8), {1: 1})
                    else:
                        with self.assertRaises(tx.Declined):
                            await c.message(8)
                    self.assertEqual(len(attempts), 2)

    async def test_unanswered_write_still_times_out(self):
        async with stalled(REQUEST, permanent=True) as (link, _, _, _, task, attempts):
            for _ in range(kcp._ATTEMPTS):
                retry(link)
            with self.assertRaisesRegex(TimeoutError, 'lyra_kcp_ack'):
                await task
            self.assertEqual(len(attempts), kcp._ATTEMPTS)


if __name__ == '__main__':
    unittest.main()
