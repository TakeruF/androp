# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Lyra feedback ordering. No sockets, discovery or user files."""
import asyncio
from contextlib import asynccontextmanager
import ipaddress
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if __package__:
    from . import test_lyra_night_order as doc
    from .test_lyra_channel import ShareClient, pair
    from .test_lyra_ordering import REQUEST, RECEIPT, channels
else:
    import test_lyra_night_order as doc
    from test_lyra_channel import ShareClient, pair
    from test_lyra_ordering import REQUEST, RECEIPT, channels

from network_routes import LANAddress

tx, rx = doc.tx, doc.rx
BEAT = tx.pb((1, 17))


@asynccontextmanager
async def stalled_request(link, peer, control):
    await asyncio.gather(link.drain(), peer.drain())
    link._remote_window = 0
    waiting = asyncio.Event()
    space = link._space

    async def wait_for_space():
        waiting.set()
        await space()

    with patch.object(link, '_space', wait_for_space):
        task = asyncio.create_task(control.request(REQUEST))
        try:
            await waiting.wait()
            yield task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Feedback(unittest.IsolatedAsyncioTestCase):
    async def test_heartbeat_reopens_window_before_valid_receipt(self):
        async with channels() as (link, peer, control, phone):
            async with stalled_request(link, peer, control) as request:
                await phone._physical(4, BEAT)
                self.assertEqual(await phone.receive(), REQUEST)
                await phone.send(RECEIPT)
                await request
                self.assertEqual(await control.message(8), {1: 1})

    async def test_reordered_early_input_keeps_first_arrival_across_gap(self):
        for split in ('heartbeat', 'mesh', 'kcp'):
            with self.subTest(split=split):
                async with channels() as (link, peer, control, phone):
                    async with stalled_request(link, peer, control) as request:
                        held = []
                        with patch.object(peer._sock, 'send', held.append):
                            if split == 'heartbeat':
                                await phone._physical(4, BEAT)
                                await phone.send(RECEIPT)
                            elif split == 'mesh':
                                records = []
                                with patch.object(peer, 'send', side_effect=records.append):
                                    await phone.send(RECEIPT)
                                await peer.send(records[0][:3])
                                await peer.send(records[0][3:])
                            else:
                                await phone.send(tx.business(2, 8, (1, 1), (2, b'a' * 1200)))
                        first, last = held
                        link._input(last)  # reopens the window, still missing first
                        self.assertTrue(link._incoming)
                        self.assertEqual(await phone.receive(), REQUEST)
                        link._input(last)  # a duplicate cannot change the arrival
                        link._input(first)
                        with self.assertRaisesRegex(ValueError, 'Premature'):
                            await request

    async def test_request_only_partially_submitted_cannot_have_a_reply(self):
        async with channels() as (link, peer, control, phone):
            await asyncio.gather(link.drain(), peer.drain())
            link._remote_window = 1
            first = asyncio.Event()
            held = []

            def hold(raw):
                held.append(raw)
                first.set()

            with patch.object(link._sock, 'send', hold):
                request = asyncio.create_task(control.request(tx.frame(3, tx.node(5, 1, b'x' * 1200))))
                try:
                    await first.wait()
                    self.assertEqual(len(held), 1)
                    self.assertFalse(request.done())
                    await phone.send(tx.frame(4, tx.integer(1, 1), tx.integer(2, 2)))
                    with self.assertRaisesRegex(ValueError, 'Premature'):
                        await request
                finally:
                    request.cancel()
                    await asyncio.gather(request, return_exceptions=True)

    async def test_socket_backpressure_uses_first_successful_submission(self):
        async with channels() as (link, peer, control, phone):
            await asyncio.gather(link.drain(), peer.drain())
            blocked = asyncio.Event()

            def busy(raw):
                blocked.set()
                raise BlockingIOError

            request = asyncio.create_task(control.request(REQUEST))
            try:
                with patch.object(link._sock, 'send', busy):
                    await blocked.wait()
                self.assertFalse(request.done())
                await phone.send(RECEIPT)
                await peer.drain()
                # Advance just the outstanding datagram to its ordinary retry.
                part, = link._pending.values()
                part.sent -= 1
                link._timer.cancel()
                link._retry()
                self.assertEqual(await phone.receive(), REQUEST)
                with self.assertRaisesRegex(ValueError, 'Premature'):
                    await request
            finally:
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)

    async def test_close_before_reader_starts_wakes_ready(self):
        async with channels() as (_, _, control, _):
            waiter = asyncio.create_task(control.ready())
            await asyncio.sleep(0)  # ready scheduled its reader behind this task
            self.assertIsNotNone(control.pending)
            await control.close()
            self.assertTrue(control.pending.cancelled())
            self.assertTrue(await waiter)

    async def test_queue_dequeue_is_not_a_new_wait(self):
        a, b = pair()
        phone, mac = await asyncio.gather(tx.LyraChannel.open(a), tx.LyraChannel.accept(b))
        taken, resume = asyncio.Event(), asyncio.Event()
        receive, inbox = b.receive, b.inbox

        async def delayed():
            raw = await receive()
            taken.set()
            await resume.wait()
            return raw

        async with asyncio.timeout(3):
            with patch.object(b, 'receive', delayed):
                async with tx.control(mac) as control:
                    self.assertFalse(await control.ready())
                    await phone.send(RECEIPT)
                    await taken.wait()
                    self.assertFalse(control.blocked())
                    resume.set()
                    self.assertTrue(await control.ready())
                    self.assertEqual(await control.message(8), {1: 1})
            self.assertIs(b.inbox, inbox)
            self.assertIs(mac._kcp, b)

    async def test_bound_queue_reader_wakes_on_input(self):
        inbox = asyncio.Queue()
        link = SimpleNamespace(inbox=inbox, receive=inbox.get)
        async with asyncio.timeout(3), tx.control(link) as control:
            self.assertFalse(await control.ready())
            inbox.put_nowait(RECEIPT)
            self.assertTrue(await control.ready())
            self.assertEqual(await control.message(8), {1: 1})
        self.assertIs(link.inbox, inbox)


class Approval(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def offering(self, expected):
        # The outbound factory can be specialized while the regular receiver
        # accepts an Apple-destination document on the very same event loop.
        loop = asyncio.get_running_loop()
        link = LANAddress('en7', '192.168.7.1', ipaddress.ip_network('192.168.7.0/24'))
        model = doc.engine.Engine()
        session = dict(id='incoming', direction='receive', protocol='lyra', central='')
        model.session = session
        reader = asyncio.StreamReader()
        cipher = AESGCM(AESGCM.generate_key(128))
        prompt = asyncio.Event()

        def event(kind, **data):
            if kind == 'transfer' and data['state'] == 'request':
                prompt.set()

        @asynccontextmanager
        async def lane(link, host, control):
            self.control = control
            yield reader, cipher

        with (tempfile.TemporaryDirectory() as dest, patch.object(loop, 'add_reader'),
              patch.object(loop, 'remove_reader'), patch.object(tx, 'LyraChannel', ShareClient),
              patch.object(rx, 'interfaces', return_value=[link]), patch.object(rx, 'tcp_lane', lane),
              patch.object(doc.engine, 'emit', event)):
            model.destination = dest
            a, b = [tx.LyraKCP(Mock(fileno=Mock(return_value=n))) for n in (10, 11)]
            a._sock.send.side_effect = lambda raw: loop.call_soon(b._input, raw)
            b._sock.send.side_effect = lambda raw: loop.call_soon(a._input, raw)
            receiving = asyncio.create_task(rx.receive(
                model, event, link, '192.168.7.2', '01020304', b, session))
            session['task'] = receiving
            try:
                async with asyncio.timeout(3):
                    phone = await tx.LyraChannel.open(a)
                    await phone.send(doc.packet(1, doc.offer()))
                    await prompt.wait()
                    await a.drain()
                    self.assertFalse(await self.control.ready())
                    self.assertEqual(list(Path(dest).iterdir()), [])
                    yield model, a, b, phone, reader, cipher
                    await asyncio.shield(receiving)
                    self.assertEqual(session['state'], expected)
                    files = {p.name: p.read_bytes() for p in Path(dest).iterdir()}
                    self.assertEqual(files, {'doc.pdf': b'anDropFixture'} if expected == 'complete' else {})
                    self.assertIs(self.control.channel._kcp, b)
            finally:
                receiving.cancel()
                await asyncio.gather(receiving, return_exceptions=True)
                a.close()
                b.close()

    async def test_heartbeat_at_approval_or_window_reopen_allows_repeat(self):
        for stalled in (False, True):
            with self.subTest(stalled=stalled):
                async with self.offering('complete') as (model, a, b, phone, reader, cipher):
                    entered = asyncio.Event()
                    send = self.control.channel.send

                    async def write(raw):
                        entered.set()
                        if not stalled:
                            with patch.object(a._sock, 'send', b._input):
                                await phone._physical(4, BEAT)
                            self.assertTrue(b._messages)
                        await send(raw)

                    if stalled:
                        b._remote_window = 0
                    async with tx.control(phone) as peer:
                        with patch.object(self.control.channel, 'send', write):
                            await model.command(dict(command='decision', id='incoming', accept=True))
                            await entered.wait()
                            if stalled:
                                await phone._physical(4, BEAT)
                            self.assertEqual(await peer.message(2), {1: 1, 3: 0})
                        await peer.send(doc.packet(2, doc.offer()))
                        await peer.send(doc.stream())
                        self.assertEqual(tx.number(await peer.receive(4), 1), 19)
                        reader.feed_data(tx.encode_chunk(cipher, 19, 0, b'anDropFixture'))
                        reader.feed_data(tx.encode_chunk(cipher, 19, 13, b''))
                        self.assertEqual(tx.number(await peer.receive(5), 1), 19)
                        await peer.send(tx.business(4, 7, (1, 1), (2, doc.JOB)))
                        self.assertEqual(await peer.message(8), {1: 1})

    async def test_reoffer_seen_before_consent_cannot_cross_gap(self):
        async with self.offering('failed') as (model, a, b, phone, _, _):
            held = []
            with patch.object(a._sock, 'send', held.append):
                await phone._physical(4, BEAT)
                await phone.send(doc.packet(2, doc.offer()))
            heartbeat, repeat = held
            b._input(repeat)
            self.assertTrue(b._incoming)
            await model.command(dict(command='decision', id='incoming', accept=True))
            async with tx.control(phone) as peer:
                self.assertEqual(await peer.message(2), {1: 1, 3: 0})
                b._input(heartbeat)
                await peer.send(doc.stream())
