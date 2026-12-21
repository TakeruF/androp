# SPDX-License-Identifier: GPL-3.0-only
"""Guest main-proxy receive with real control framing and in-memory TCP."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import ipaddress
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import engine
import lyra_receive as rx
import lyra_transfer as tx
from network_routes import LANAddress
from test_lyra_channel import pair


LOCAL = '192.168.70.1'
PEER = '192.168.70.2'
LINK = LANAddress('en0', LOCAL, ipaddress.ip_network('192.168.70.0/24'))
DATA = b'anDrop test file'
JOB = b'fixture-job'
TAG = b'fixture-file'
NAME = 'fixture.txt'
COMPOSED = 'caf\u00e9.txt'
DECOMPOSED = 'cafe\u0301.txt'


class ProxyReceive(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = engine.Engine()
        self.model.destination = str(self.folder)
        self.model.discovering = True
        self.model.trusted_only = False
        self.session = dict(id='fixture', direction='receive', protocol='lyra', central='')
        self.model.session = self.session
        self.states = []
        self.prompt = asyncio.Event()
        self.lanes = asyncio.Queue()
        self.accepting = asyncio.Event()
        self.accept_stopped = asyncio.Event()
        self.server = Mock()
        self.server.getsockname.return_value = (LOCAL, 12345)
        self.reader = asyncio.StreamReader()
        self.writer = Mock()
        self.connection = Mock()
        self.connection.getsockname.return_value = (LOCAL, 12345)
        self.mac, self.phone = pair()
        self.mac.drain = AsyncMock()
        self.mac.close = Mock()

        def observe(event, **payload):
            if event == 'transfer':
                self.states.append(payload['state'])
                if payload['state'] == 'request':
                    self.prompt.set()
                if payload['state'] == 'complete':
                    self.saved_name = Path(payload['files'][0]['path']).name

        async def accept(_server):
            self.assertGreater(len(self.mac.sent), self.hello_records,
                               'approval reply must be sent before TCP accept')
            self.accepting.set()
            try:
                return await self.lanes.get()
            finally:
                self.accept_stopped.set()

        self.accept = AsyncMock(side_effect=accept)
        self.open_connection = AsyncMock(return_value=(self.reader, self.writer))
        self.enterContext(patch.object(engine, 'emit', side_effect=observe))
        self.enterContext(patch.object(rx, 'interfaces', return_value=[LINK]))
        self.enterContext(patch.object(rx, 'mark_download'))
        self.enterContext(patch.object(rx, 'bind_interface'))
        self.enterContext(patch.object(rx.socket, 'socket', return_value=self.server))
        self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_accept', self.accept))
        self.enterContext(patch.object(asyncio, 'open_connection', self.open_connection))

    @asynccontextmanager
    async def connected(self):
        task = asyncio.create_task(rx.receive(self.model, Mock(), LINK, PEER, '01020304',
                                              self.mac, self.session))
        self.session['task'] = task
        try:
            async with asyncio.timeout(3):
                channel = await tx.LyraChannel.open(self.phone, medium=128)
                async with tx.control(channel) as peer:
                    hello = await peer.receive(1)
                    self.cipher = AESGCM(tx.value(hello, 4))
                    self.hello_records = len(self.mac.sent)
                    self.server.listen.assert_called_once()
                    self.accept.assert_not_called()
                    yield peer, task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def connect_tcp(self):
        self.lanes.put_nowait((self.connection, (PEER, 12346)))

    async def send_offer(self, peer, name, *, batch=False):
        digest = hashlib.sha256(DATA).hexdigest().encode()
        item = tx.pb((1, name.encode()), (2, len(DATA)), (3, TAG), (4, digest))
        items = [(1, 1), (3, JOB), (5, item)]
        if batch:
            items.append((5, tx.pb((1, b'extra.txt'), (3, b'extra'))))
        await peer.send(tx.business(1, 1, *items))

    async def offer(self, peer, name=NAME, *, batch=False):
        await self.send_offer(peer, name, batch=batch)
        await self.prompt.wait()
        self.accept.assert_not_called()
        self.assertFalse(any(self.folder.iterdir()))

    async def decide(self, peer, accepted):
        await self.model.command(dict(command='decision', id='fixture', accept=accepted))
        self.assertEqual(await peer.message(2), {1: 1, 3: int(not accepted)})

    async def stream_header(self, peer, name):
        await peer.send(tx.frame(3, tx.integer(0, 0), tx.integer(1, 19), tx.length(2, len(DATA)),
                                 tx.node(5, 4, name), tx.node(5, 5, TAG)))

    async def finish(self, peer, task, name):
        await self.stream_header(peer, name.encode())
        mode = await peer.receive(4)
        self.assertEqual([tx.number(mode, k) for k in (1, 2)], [19, 2])
        self.reader.feed_data(tx.encode_chunk(self.cipher, 19, 0, DATA))
        self.reader.feed_data(tx.encode_chunk(self.cipher, 19, len(DATA), b''))
        self.assertEqual(tx.number(await peer.receive(5), 2), 1)
        await peer.send(tx.business(2, 7, (1, 1), (2, JOB)))
        self.assertEqual(await peer.message(8), {1: 1})
        await task
        self.assertEqual(self.states.count('request'), 1)
        self.assertEqual(self.states[-1], 'complete')
        self.open_connection.assert_awaited_once_with(sock=self.connection)
        self.writer.close.assert_called_once()
        self.server.close.assert_called()

    async def test_peer_connects_after_approval(self):
        async with self.connected() as (peer, task):
            await self.offer(peer)
            await self.decide(peer, True)
            await self.accepting.wait()
            self.open_connection.assert_not_called()
            self.connect_tcp()
            await self.finish(peer, task, NAME)
        self.assertTrue((self.folder / NAME).read_bytes() == DATA, 'saved file contents')

    async def test_peer_connects_before_offer(self):
        async with self.connected() as (peer, task):
            self.connect_tcp()
            await self.offer(peer)
            await self.decide(peer, True)
            await self.finish(peer, task, NAME)
        self.assertTrue((self.folder / NAME).read_bytes() == DATA, 'saved file contents')

    async def test_decline_does_not_accept_queued_tcp(self):
        async with self.connected() as (peer, task):
            self.connect_tcp()
            await self.offer(peer)
            await self.decide(peer, False)
            await task
        self.assertEqual(self.states[-1], 'declined')
        self.accept.assert_not_called()
        self.open_connection.assert_not_called()
        self.server.close.assert_called()
        self.assertFalse(any(self.folder.iterdir()))

    async def test_trusted_only_does_not_prompt_or_accept_tcp(self):
        async with self.connected() as (peer, task):
            self.connect_tcp()
            self.model.trusted_only = True
            await self.send_offer(peer, NAME)
            self.assertEqual(await peer.message(2), {1: 1, 3: 1})
            await task
        self.assertFalse(self.prompt.is_set())
        self.assertEqual(self.states[-1], 'declined')
        self.accept.assert_not_called()
        self.assertFalse(any(self.folder.iterdir()))

    async def test_cancel_closes_pending_accept(self):
        async with self.connected() as (peer, task):
            await self.offer(peer)
            await self.decide(peer, True)
            await self.accepting.wait()
            await self.model.command(dict(command='cancel', id='fixture'))
            await task
        self.assertEqual(self.states[-1], 'cancelled')
        self.assertTrue(self.accept_stopped.is_set())
        self.open_connection.assert_not_called()
        self.server.close.assert_called()
        self.assertFalse(any(self.folder.iterdir()))

    async def test_peer_withdrawal_closes_pending_accept(self):
        async with self.connected() as (peer, task):
            await self.offer(peer)
            await self.decide(peer, True)
            await self.accepting.wait()
            await peer.send(tx.business(2, 3, (1, 1)))
            await task
        self.assertEqual(self.states[-1], 'cancelled')
        self.assertTrue(self.accept_stopped.is_set())
        self.open_connection.assert_not_called()
        self.server.close.assert_called()
        self.assertFalse(any(self.folder.iterdir()))

    async def test_rejects_other_peer_and_local_address(self):
        wrong_peer = Mock(getsockname=Mock(return_value=(LOCAL, 12345)))
        wrong_local = Mock(getsockname=Mock(return_value=('192.168.71.1', 12345)))
        async with self.connected() as (peer, task):
            self.lanes.put_nowait((wrong_peer, ('192.168.70.3', 12346)))
            self.lanes.put_nowait((wrong_local, (PEER, 12346)))
            self.connect_tcp()
            await self.offer(peer)
            await self.decide(peer, True)
            await self.finish(peer, task, NAME)
        wrong_peer.close.assert_called_once()
        wrong_local.close.assert_called_once()

    async def test_normalization_difference_saves_using_approved_name(self):
        async with self.connected() as (peer, task):
            self.connect_tcp()
            await self.offer(peer, DECOMPOSED)
            await self.decide(peer, True)
            await self.finish(peer, task, COMPOSED)
        self.assertEqual(self.saved_name, DECOMPOSED)
        self.assertTrue((self.folder / DECOMPOSED).read_bytes() == DATA, 'saved file contents')

    async def reject_stream_name(self, name, *, approved=DECOMPOSED, batch=False):
        async with self.connected() as (peer, task):
            self.connect_tcp()
            await self.offer(peer, approved, batch=batch)
            await self.decide(peer, True)
            await self.stream_header(peer, name)
            await task
        self.assertEqual(self.states[-1], 'failed')
        self.assertFalse(any(self.folder.iterdir()))

    async def test_rejects_alternate_name(self):
        await self.reject_stream_name(COMPOSED.upper().encode())

    async def test_rejects_path_in_stream_name(self):
        await self.reject_stream_name(b'../' + COMPOSED.encode())

    async def test_rejects_invalid_utf8_in_stream_name(self):
        await self.reject_stream_name(b'\xff')

    async def test_rejects_overlong_normalization_equivalent_name(self):
        await self.reject_stream_name(('e\u0301' * 110 + '.txt').encode(),
                                      approved='\u00e9' * 110 + '.txt')

    async def test_batch_rejects_normalization_difference(self):
        await self.reject_stream_name(COMPOSED.encode(), batch=True)
