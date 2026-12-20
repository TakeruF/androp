# SPDX-License-Identifier: GPL-3.0-only
"""Both post-handoff roles on a private in-memory control/data pair."""
import asyncio
import errno
import hashlib
import sys
import tempfile
import unittest
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import WSCloseCode, WSMsgType
from multidict import MultiDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import parse_wire, wire
from android_files import receive_vivo_pc_archive
from test_vivo_pc_archive import pc_zip
from vivo_pc import ApprovalTimeout, receive_pc_offer, send_pc_offer


class Control:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.sent = []

    async def send_str(self, text):
        self.sent.append(parse_wire(text))
        await self.peer.inbox.put(SimpleNamespace(type=WSMsgType.TEXT, data=text))

    async def receive(self):
        return await self.inbox.get()


class Data:
    def __init__(self):
        self.requests = asyncio.Queue()
        self.data = asyncio.Queue()
        self.closed = asyncio.Event()
        self.delay = 0

    @asynccontextmanager
    async def get(self, params):
        await self.requests.put(params)
        yield SimpleNamespace(status=200, history=(), content=self)

    @asynccontextmanager
    async def serve(self):
        try:
            yield await self.requests.get(), self
        finally:
            self.closed.set()

    async def write(self, chunk):
        await asyncio.sleep(self.delay)
        await self.data.put(chunk)

    async def write_eof(self):
        await self.data.put(None)

    async def iter_chunked(self, size):
        while (chunk := await self.data.get()) is not None:
            yield chunk


class VivoTransfer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.source, self.pc, self.link = Control(), Control(), Data()
        self.source.peer, self.pc.peer = self.pc, self.source
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = root / 'saved'
        self.dest.mkdir()
        self.files = [root / 'スマホ.bin', root / 'empty.txt']
        self.files[0].write_bytes(bytes(range(256)) * 4096)
        self.files[1].write_bytes(b'')
        self.saved, self.progress = [], []
        self.approve = AsyncMock(return_value=True)

    def send(self):
        return send_pc_offer(self.source, self.files, self.link.serve,
                             lambda done, size: self.progress.append((done, size)))

    def receive(self):
        return receive_pc_offer(self.pc, self.link.get, self.dest,
                                self.approve, lambda *_: None, self.saved)

    async def test_multi_file_slow_progress(self):
        self.link.delay = .035  # 17 chunks take longer than one idle interval.
        self.enterContext(patch('vivo_pc.SEND_IDLE_TIMEOUT', .3))
        async with asyncio.timeout(4):
            self.assertEqual(await asyncio.gather(self.send(), self.receive()), [True, True])
        expected = tuple((p.name, p.stat().st_size) for p in self.files)
        self.approve.assert_awaited_once_with(expected)
        self.assertEqual(self.source.sent[0], ('action', 0, 'versionNegotiation', {'versions': [1]}))
        offer = self.source.sent[1][3]
        self.assertEqual(offer['file'][1], {'name':'empty.txt', 'size':0, 'mimeType':'text/plain'})
        self.assertNotIn(str(self.dest.parent), str(offer))
        self.assertEqual(self.pc.sent[-1][3], {'taskId': offer['id'], 'type': '1'})
        self.assertEqual(self.progress[-1][0], self.progress[-1][1])
        self.assertTrue(self.link.closed.is_set())
        for file, saved in zip(self.files, self.saved, strict=True):
            self.assertEqual((self.dest/file.name).read_bytes(), file.read_bytes())
            self.assertEqual(saved['sha256'], hashlib.sha256(file.read_bytes()).hexdigest())

    async def test_refusal_releases_route_without_get(self):
        self.approve.return_value = False
        async with asyncio.timeout(2):
            self.assertEqual(await asyncio.gather(self.send(), self.receive()), [False, False])
        self.assertTrue(self.link.closed.is_set())
        self.assertTrue(self.link.requests.empty())
        self.assertEqual(self.progress, [])
        self.assertEqual(self.pc.sent[-1][3]['reason'], 'user refuse')

    async def test_approval_deadline_expires_without_get(self):
        async def pending(files):
            await asyncio.Future()

        self.approve.side_effect = pending
        self.enterContext(patch('vivo_pc.PC_APPROVAL_TIMEOUT', .05))
        async with asyncio.timeout(2):
            source = asyncio.create_task(self.send())
            with self.assertRaises(ApprovalTimeout):
                await self.receive()
            self.assertFalse(await source)
        self.assertTrue(self.link.closed.is_set())
        self.assertTrue(self.link.requests.empty())
        self.assertEqual(self.progress, [])
        self.assertEqual(self.pc.sent[-1][3]['reason'], 'timeout')

    async def test_phone_interrupt_during_download(self):
        self.link.delay = 60
        async with asyncio.timeout(2):
            source = asyncio.create_task(self.send())
            receiver = asyncio.create_task(self.receive())
            while not self.progress:
                await asyncio.sleep(.005)
            source.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await source
            self.assertFalse(await receiver)
        self.assertEqual(self.source.sent[-1][3]['type'], 3)
        self.assertEqual(self.source.sent[-1][3]['reason'], 'user interrupt')
        self.assertEqual(self.pc.sent[-1], ('ack', 2, 'status', {}))
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertTrue(self.link.closed.is_set())

    async def phone_offer(self):
        await self.source.send_str(wire('action', 0, 'versionNegotiation', {'versions': [1]}))
        await self.source.send_str(wire('action', 1, 'sendRequest', {
            'id': 'x300', 'fileCount': 1, 'totalSize': 4, 'file': [{'name': '媒体.txt', 'size': 4}]}))
        await self.link.data.put(pc_zip([('content://media/external/downloads/1/媒体.txt', b'data')]))

    async def during_verification(self, frame, *, corrupt=False):
        await self.phone_offer()
        await self.link.write_eof()

        async def slow_check(chunks, *args, **kwargs):
            # Hold the validated HTTP EOF apart from ZIP verification so the
            # phone's last frame arrives while the local work is still pending.
            body = bytearray().join([chunk async for chunk in chunks])
            if corrupt:
                body[body.index(b'data')] ^= 1
            await self.pc.inbox.put(frame)
            await asyncio.sleep(.03)
            async def replay():
                yield body
            return await receive_vivo_pc_archive(replay(), *args, **kwargs)

        with patch('vivo_pc.receive_vivo_pc_archive', slow_check):
            async with asyncio.timeout(2):
                return await self.receive()

    async def test_normal_close_after_http_eof_still_requires_verified_publication(self):
        frame = SimpleNamespace(type=WSMsgType.CLOSE, data=WSCloseCode.OK)
        self.assertTrue(await self.during_verification(frame))
        self.approve.assert_awaited_once_with((('媒体.txt', 4),))
        self.assertEqual((self.dest / '媒体.txt').read_bytes(), b'data')
        self.assertEqual(self.saved[0]['sha256'], hashlib.sha256(b'data').hexdigest())
        self.assertEqual([m[2] for m in self.pc.sent], ['versionNegotiation', 'sendRequest'])

    async def test_normal_close_after_http_eof_never_masks_corrupt_archive(self):
        frame = SimpleNamespace(type=WSMsgType.CLOSE, data=WSCloseCode.OK)
        with self.assertRaises(zipfile.BadZipFile):
            await self.during_verification(frame, corrupt=True)
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual([m[2] for m in self.pc.sent], ['versionNegotiation', 'sendRequest'])

    async def test_insufficient_space_reports_the_native_reason_without_get(self):
        await self.phone_offer()
        with patch('vivo_pc.shutil.disk_usage', return_value=SimpleNamespace(free=0)):
            async with asyncio.timeout(2):
                with self.assertRaises(OSError) as failure:
                    await self.receive()
        self.assertEqual(failure.exception.errno, errno.ENOSPC)
        self.assertEqual(self.pc.sent[-1], ('action', 2, 'status', {
            'taskId': 'x300', 'type': '3', 'reason': 'no enough space'}))
        self.assertTrue(self.link.requests.empty())
        self.assertFalse(self.saved)

    async def test_close_before_http_eof_is_a_failure_even_if_zip_bytes_arrived(self):
        await self.phone_offer()
        async with asyncio.timeout(2):
            result = asyncio.create_task(self.receive())
            await self.link.requests.get()
            while not self.link.data.empty():
                await asyncio.sleep(0)
            await self.pc.inbox.put(SimpleNamespace(type=WSMsgType.CLOSE, data=WSCloseCode.OK))
            with self.assertRaises(ConnectionResetError):
                await result
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])

    async def test_other_controls_during_verification_still_stop_publication(self):
        for frame, error in (
                (SimpleNamespace(type=WSMsgType.CLOSE, data=WSCloseCode.PROTOCOL_ERROR), ConnectionResetError),
                (SimpleNamespace(type=WSMsgType.CLOSED, data=None), ConnectionResetError),
                (SimpleNamespace(type=WSMsgType.ERROR, data=ConnectionError()), ConnectionError),
                (SimpleNamespace(type=WSMsgType.TEXT, data='invalid'), ValueError),
                (SimpleNamespace(type=WSMsgType.TEXT, data=wire(
                    'action', 2, 'status', {'taskId': 'other', 'type': 3})), ValueError)):
            with self.subTest(frame=frame), self.assertRaises(error):
                await self.during_verification(frame)
            self.assertFalse(self.saved)
            self.assertEqual(list(self.dest.iterdir()), [])
        interrupt = wire('action', 2, 'status', {'taskId': 'x300', 'type': 3, 'reason': 'user interrupt'})
        self.assertFalse(await self.during_verification(SimpleNamespace(type=WSMsgType.TEXT, data=interrupt)))
        self.assertEqual(self.pc.sent[-1], ('ack', 2, 'status', {}))
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])

    async def test_pc_cancel_during_approval(self):
        waiting = asyncio.Event()

        async def pending(files):
            waiting.set()
            await asyncio.Future()

        self.approve.side_effect = pending
        async with asyncio.timeout(2):
            source = asyncio.create_task(self.send())
            receiver = asyncio.create_task(self.receive())
            await waiting.wait()
            receiver.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await receiver
            self.assertFalse(await source)
        self.assertEqual(self.pc.sent[-1][3]['type'], '3')
        self.assertEqual(self.pc.sent[-1][3]['reason'], 'user interrupt')
        self.assertEqual(self.progress, [])

    async def test_stalled_transfer_times_out_and_cleans_up(self):
        self.link.delay = 60
        self.enterContext(patch('vivo_pc.SEND_IDLE_TIMEOUT', .15))
        async with asyncio.timeout(2):
            outcomes = await asyncio.gather(self.send(), self.receive(), return_exceptions=True)
        self.assertIsInstance(outcomes[0], (TimeoutError, ConnectionAbortedError))
        self.assertIsInstance(outcomes[1], TimeoutError)
        self.assertEqual(self.pc.sent[-1][3]['type'], '2')
        self.assertTrue(self.link.closed.is_set())
        self.assertEqual(list(self.dest.iterdir()), [])

    async def negotiate(self):
        await self.pc.receive()
        await self.pc.send_str(wire('ack', 0, 'versionNegotiation', {'version':1, 'threadLimit':5}))
        offer = parse_wire((await self.pc.receive()).data)[3]
        await self.pc.send_str(wire('ack', 1, 'sendRequest', {'versions':[1]}))
        return offer['id']

    async def test_reject_duplicate_query_before_first_byte(self):
        async with asyncio.timeout(2):
            source = asyncio.create_task(self.send())
            task = await self.negotiate()
            query = MultiDict(taskId=task, name='pcsuit', vtime='true')
            query.add('taskId', task)
            await self.link.requests.put(query)
            with self.assertRaisesRegex(ValueError, 'download request'):
                await source
        self.assertEqual(self.progress, [])

    async def test_completion_cannot_mask_failed_eof(self):
        async def broken_eof():
            await self.pc.send_str(wire('action', 2, 'status', {'taskId': task, 'type': '1'}))
            await asyncio.sleep(.01)
            raise BrokenPipeError

        self.link.write_eof = broken_eof
        async with asyncio.timeout(2):
            source = asyncio.create_task(self.send())
            task = await self.negotiate()
            await self.link.requests.put(dict(taskId=task, name='pcsuit', vtime='true'))
            with self.assertRaises(BrokenPipeError):
                await source
        self.assertTrue(self.link.closed.is_set())

    async def test_premature_or_unrelated_success_does_not_release_data(self):
        for mismatch in (True, False):
            async with asyncio.timeout(2):
                source = asyncio.create_task(self.send())
                task = await self.negotiate()
                await self.pc.send_str(wire('action', 2, 'status', {
                    'taskId': 'unknown' if mismatch else task, 'type': '1'}))
                with self.assertRaisesRegex(ValueError, 'status task' if mismatch else 'completion'):
                    await source
            self.assertEqual(self.progress, [])
