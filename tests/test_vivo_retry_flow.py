# SPDX-License-Identifier: GPL-3.0-only
"""Offline regression tests for a selected vivo PC receive session."""
import asyncio
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import WSMsgType
from engine import wire
import android_files
from test_vivo_pc_archive import pc_zip
from test_vivo_pc_transfer import Control, Data
from vivo_pc import receive_pc_offer


class VivoRetryFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.phone, self.mac, self.link = Control(), Control(), Data()
        self.phone.peer, self.mac.peer = self.mac, self.phone
        self.dest = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.saved = []
        self.approve = AsyncMock(return_value=True)
        self.enterContext(patch('vivo_pc.SEND_IDLE_TIMEOUT', .06))

    async def offer(self, task='first'):
        await self.phone.send_str(wire('action', 0, 'versionNegotiation', {'versions': [1]}))
        await self.phone.send_str(wire('action', 1, 'sendRequest', {
            'id': task, 'fileCount': 1, 'totalSize': 4,
            'file': [{'name': 'sample.txt', 'size': 4}]}))
        await self.link.data.put(pc_zip([('sample.txt', b'data')]))

    def receive(self):
        return receive_pc_offer(self.mac, self.link.get, self.dest, self.approve,
                                lambda *_: None, self.saved)

    async def test_complete_download_can_finish_slow_local_verification(self):
        await self.offer()
        await self.link.write_eof()

        save = android_files._save_vivo_pc

        def slow_verification(*args, **kwargs):
            # The real spool worker has consumed EOF before entering here.
            time.sleep(.15)
            return save(*args, **kwargs)

        with patch.object(android_files, '_save_vivo_pc', slow_verification):
            async with asyncio.timeout(2):
                self.assertTrue(await self.receive())
        self.approve.assert_awaited_once_with((('sample.txt', 4),))
        self.assertEqual((self.dest / 'sample.txt').read_bytes(), b'data')
        self.assertEqual(self.mac.sent[-1][3], {'taskId': 'first', 'type': '1'})

    async def test_stalled_before_eof_still_fails_and_next_selection_can_succeed(self):
        await self.offer()
        async with asyncio.timeout(2):
            with self.assertRaises(TimeoutError):
                await self.receive()
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.mac.sent[-1][3], {'taskId': 'first', 'type': '2'})
        # A new selection has its own channel, task and explicit approval.
        self.phone, self.mac, self.link = Control(), Control(), Data()
        self.phone.peer, self.mac.peer = self.mac, self.phone
        await self.offer('second')
        await self.link.write_eof()
        async with asyncio.timeout(2):
            self.assertTrue(await self.receive())
        self.assertEqual(self.approve.await_count, 2)
        self.assertEqual((self.dest / 'sample.txt').read_bytes(), b'data')
        self.assertEqual(self.mac.sent[-1][3], {'taskId': 'second', 'type': '1'})

    async def test_phone_interrupt_during_local_verification_cancels(self):
        await self.offer()
        await self.link.write_eof()
        verifying = asyncio.Event()

        async def slow_verification(chunks, *args, **kwargs):
            _ = [chunk async for chunk in chunks]
            verifying.set()
            await asyncio.Future()

        with patch('vivo_pc.receive_vivo_pc_archive', slow_verification):
            async with asyncio.timeout(2):
                receiver = asyncio.create_task(self.receive())
                await verifying.wait()
                await self.mac.inbox.put(SimpleNamespace(type=WSMsgType.TEXT, data=wire(
                    'action', 2, 'status', {'taskId': 'first', 'type': 3})))
                self.assertFalse(await receiver)
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.mac.sent[-1], ('ack', 2, 'status', {}))
