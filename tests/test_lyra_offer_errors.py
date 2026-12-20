# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the sender's user-facing detail with in-memory control messages."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

if __package__:
    from .test_lyra_channel import pair
else:
    from test_lyra_channel import pair

import engine
import lyra_transfer as tx


class OfferErrors(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'sample.txt'
        self.path.write_bytes(b'sample')
        self.model = engine.Engine()
        self.model.discovering = True
        self.model.native_discovery = Mock()
        self.model.native_discovery.select.return_value = SimpleNamespace(
            name='fixture', handle='fixture', host='memory', port=12345, interface='memory', scope=0)
        self.enterContext(patch.object(engine, 'LANG', 'en'))

    async def attempt(self, *, initial=None, reply=None, begin=None, change_file=False, duplicate=False):
        link, peer = pair()
        link.close = Mock()
        lane = Mock(drain=AsyncMock())
        events = []

        def record(event, **data):
            if event == 'transfer':
                events.append(data)

        async def receive():
            raw = await link.inbox.get()
            if isinstance(raw, BaseException):
                raise raw
            return raw

        async def send(raw):
            branch, _ = tx.parse_frame(raw)
            if branch == 2:
                await peer.send(reply)
            else:
                self.assertEqual(branch, 3)
                if change_file:
                    self.path.write_bytes(b'changed size')
                await peer.send(begin)

        link.send, link.receive = send, receive
        if initial is None:
            initial = tx.frame(1, tx.integer(3, 12345), tx.node(5, 4, bytes(16)), tx.node(1, 5, b'\1'))
        await peer.send(initial)
        with (patch.object(engine, 'emit', record), patch.object(tx, 'emit', record),
              patch.object(tx.LyraKCP, 'connect', return_value=link) as connect,
              patch.object(tx.LyraChannel, 'open', return_value=link),
              patch.object(tx, 'open_stream', return_value=lane)):
            async with asyncio.timeout(2):
                await self.model.send('lyra:fixture', [self.path] * (2 if duplicate else 1),
                                      preserve_originals=True)
        self.assertEqual(connect.await_count, int(not duplicate))
        self.assertFalse(self.model.outgoing)
        lane.write.assert_not_called()
        self.assertEqual(events[-1]['state'], 'cancelled' if isinstance(reply, asyncio.CancelledError) else 'failed')
        return events[-1].get('detail')

    async def test_bad_frame_order_and_stream_reply(self):
        for args in (dict(initial=b''), dict(initial=tx.frame(1)), dict(reply=tx.frame(4)),
                     dict(reply=tx.business(1, 8, (1, 1))),
                     dict(reply=tx.business(1, 2, (1, 1)), begin=tx.frame(4, tx.integer(1, 2), tx.integer(2, 1)))):
            with self.subTest():
                self.assertEqual(await self.attempt(**args),
                                 'Could not verify the other device’s response. Choose “Show Logs”.')

    async def test_transport_and_local_errors_keep_their_detail(self):
        for error in (TimeoutError(), OSError(), ConnectionResetError(), ValueError('Invalid MiShare message')):
            with self.subTest(kind=type(error).__name__):
                self.assertEqual(await self.attempt(reply=error), engine.transfer_error_detail(error, receiving=False))
        self.assertIsNone(await self.attempt(reply=asyncio.CancelledError()))

    async def test_duplicate_and_changed_source_keep_file_detail(self):
        expected = engine.transfer_error_detail(ValueError(), receiving=False)
        self.assertEqual(await self.attempt(duplicate=True), expected)
        self.assertEqual(await self.attempt(reply=tx.business(1, 2, (1, 1)), change_file=True,
                                            begin=tx.frame(4, tx.integer(1, 1), tx.integer(2, 1))), expected)
