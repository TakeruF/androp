# SPDX-License-Identifier: GPL-3.0-only
"""Control/data ordering on an already selected in-memory vivo PC channel."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from test_vivo_pc_transfer import Control, Data
from test_vivo_pc_withdraw import queue_offer
from engine import SEND_CHUNK_SIZE, parse_wire, wire
from vivo_pc import receive_pc_offer, send_pc_offer


class ControlOrder(unittest.IsolatedAsyncioTestCase):
    async def test_close_reply_pending_before_prompt(self):
        ws = Control()
        ws.peer = Control()
        queue_offer(ws.inbox)

        async def read():
            if not ws.inbox.empty():
                return ws.inbox.get_nowait()
            ws.closed = True  # aiohttp is still writing the CLOSE reply.
            await asyncio.Future()

        ws.receive = read
        approve, download = AsyncMock(return_value=False), Mock()
        async with asyncio.timeout(2):
            with self.assertRaises(ConnectionResetError):
                await receive_pc_offer(ws, download, None, approve, None, [])
        approve.assert_not_awaited()
        download.assert_not_called()

    async def send(self, stage, code):
        source, peer, link = Control(), Control(), Data()
        source.peer, peer.peer = peer, source
        self.writes, self.progress = [], []

        async def status():
            await peer.send_str(wire('action', 2, 'status', {'taskId': task, 'type': code}))

        async def write(chunk):
            self.writes.append(len(chunk))
            if stage == 'body' and len(self.writes) == 1:
                await status()
                await asyncio.sleep(0)  # Status read before the first write returns.

        async def eof():
            self.writes.append('EOF')
            if stage == 'eof':
                await status()
                await asyncio.sleep(0)

        link.write, link.write_eof = write, eof
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'two-chunks.txt'
            path.write_bytes(bytes(SEND_CHUNK_SIZE))
            async with asyncio.timeout(2):
                sending = asyncio.create_task(send_pc_offer(
                    source, [path], link.serve, lambda n, _: self.progress.append(n)))
                try:
                    await peer.receive()
                    await peer.send_str(wire('ack', 0, 'versionNegotiation', {'version': 1}))
                    task = parse_wire((await peer.receive()).data)[3]['id']
                    await peer.send_str(wire('ack', 1, 'sendRequest', {'versions': [1]}))
                    if stage == 'queued':
                        await status()
                    link.requests.put_nowait(dict(taskId=task, name='pcsuit', vtime='true'))
                    return await sending
                finally:
                    sending.cancel()
                    await asyncio.gather(sending, return_exceptions=True)

    async def test_status_before_get_sends_nothing(self):
        for code, error in (('1', ValueError), ('2', ConnectionAbortedError),
                            ('3', None), (1, ValueError)):
            with self.subTest(code=code):
                if error:
                    with self.assertRaises(error):
                        await self.send('queued', code)
                else:
                    self.assertIs(await self.send('queued', code), False)
                self.assertEqual((self.writes, self.progress), ([], []))

    async def test_status_during_write_stops_before_next_chunk(self):
        for code, error in (('1', ValueError), ('2', ConnectionAbortedError)):
            with self.subTest(code=code):
                with self.assertRaises(error):
                    await self.send('body', code)
                self.assertEqual((self.writes, self.progress), ([SEND_CHUNK_SIZE], [0]))

    async def test_completion_during_successful_eof(self):
        self.assertIs(await self.send('eof', '1'), True)
        first, last, eof = self.writes
        self.assertEqual((first, eof), (SEND_CHUNK_SIZE, 'EOF'))
        self.assertEqual(self.progress, [0, first, first + last])
