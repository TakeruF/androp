# SPDX-License-Identifier: GPL-3.0-only
"""Offline regressions for publication, discovery and DTCP 901 cancellation."""
import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import android_files
import huawei_dtcp as dtcp
import test_honor_retry_flow as honor_fixture
from test_huawei_dtcp_retry import Stream, FILES, HELLO
from aiohttp import WSMsgType
from types import SimpleNamespace
from test_vivo_pc_archive import pc_zip
from test_vivo_pc_transfer import Control, Data
from vivo_pc import receive_pc_offer
from engine import wire


class PublicationCancellation(unittest.IsolatedAsyncioTestCase):
    async def run_cancel_while_preparing_publication(self, peer):
        phone, mac, link = Control(), Control(), Data()
        phone.peer, mac.peer = mac, phone
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            started, release = threading.Event(), threading.Event()
            saved = []

            def delayed_mark(_path):
                started.set()
                if not release.wait(3):
                    raise RuntimeError('test timed out')

            await phone.send_str(wire('action', 0, 'versionNegotiation', {'versions': [1]}))
            await phone.send_str(wire('action', 1, 'sendRequest', {
                'id': 'fixture', 'fileCount': 1, 'totalSize': 4,
                'file': [{'name': 'sample.txt', 'size': 4}]}))
            await link.data.put(pc_zip([('sample.txt', b'data')]))
            await link.write_eof()
            with patch.object(android_files, 'mark_download', delayed_mark):
                task = asyncio.create_task(receive_pc_offer(
                    mac, link.get, dest, AsyncMock(return_value=True), lambda *_: None, saved))
                try:
                    async with asyncio.timeout(2):
                        while not started.is_set():
                            await asyncio.sleep(.001)
                        if peer:
                            await mac.inbox.put(SimpleNamespace(type=WSMsgType.TEXT, data=wire(
                                'action', 2, 'status', {'taskId': 'fixture', 'type': 3})))
                        else:
                            task.cancel()
                        # Give the cancellation handler time to signal the disk worker.
                        await asyncio.sleep(.03)
                finally:
                    release.set()
                if peer:
                    self.assertFalse(await task)
                    self.assertEqual(mac.sent[-1], ('ack', 2, 'status', {}))
                else:
                    with self.assertRaises(asyncio.CancelledError):
                        await task
            self.assertEqual(saved, [])
            self.assertEqual(list(dest.iterdir()), [])

    async def test_local_cancel_while_preparing_publication(self):
        await self.run_cancel_while_preparing_publication(False)

    async def test_peer_cancel_while_preparing_publication(self):
        await self.run_cancel_while_preparing_publication(True)


class DTCPModes(unittest.TestCase):
    def test_peer_cancel_before_ready_in_both_modes(self):
        cases = ((False, b'', (b'cancel\n', b'previewOK\ncancel\n',
                              b'previewOK\nconfirm\ncancel\n')),
                 (True, b'checkCapability#1#3\n',
                  (b'cancel\n', b'previewOK\ncancel\n',
                   b'previewOK\nconfirm\ncancel\n',
                   b'previewOK\nconfirm\nNegotiate#49179\ncancel\n')))
        for coap, capabilities, timings in cases:
            for commands in timings:
                with self.subTest(coap=coap, commands=commands):
                    cmd = Stream(HELLO + b'42\n' + capabilities + commands)
                    data = Stream(bytes(4))
                    transfer = Mock(return_value=True)
                    self.assertFalse(dtcp.send_901(cmd, data, FILES, authenticated=True,
                        user_approved=True, transfer=transfer, coap_dfile_tcp=coap))
                    self.assertEqual(cmd.writes[-1], b'cancelOK\n')
                    self.assertNotIn(b'DfileFinishOk\n', cmd.writes)
                    transfer.assert_not_called()


class HonorDuplicates(honor_fixture.HonorRetryFlow):
    async def test_one_confirmation_consumed_and_duplicate_does_not_rearm(self):
        self.observe()
        handle = self.rows()[0]['id']
        self.observe()
        self.assertEqual(self.rows()[0]['id'], handle)
        self.assertTrue(await self.responder.accept(handle))
        self.observe(mid=2)
        self.assertEqual(self.rows(), [])
        self.assertFalse(await self.responder.accept(handle))
        self.sock.sendto.assert_called_once()
