# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the ordinary sender with local files and an in-memory transport."""
import asyncio
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import lyra_transfer as tx


PRODUCT = 'com.takeruf.anDrop'
BETA = PRODUCT + '.beta'


class OfferPreflight(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = engine.Engine()
        self.model.name = 'anDrop'
        self.model.discovering = True
        self.model.native_discovery = Mock()
        self.model.native_discovery.select.return_value = SimpleNamespace(
            name='fixture', handle='fixture', host='memory', port=12345, interface='memory', scope=0)

    def selection(self, longer):
        # With 256 one-byte PDFs and the product ID, 150 names of 226 bytes
        # and the rest of 225 bytes exactly fill the real Express payload.
        paths = []
        for index in range(256):
            path = self.folder / (f'{index:03}' + 'a' * (218 + (index < longer)) + '.pdf')
            if not path.exists():
                path.write_bytes(b'x')
            paths.append(path)
        return paths

    async def attempt(self, paths, app_id, expected_size=None, *, prepared=None):
        frames, events = [], Mock()
        frame = tx.frame

        def capture(*args):
            raw = frame(*args)
            frames.append((connect.called, raw))
            return raw

        params = tx.frame(1, tx.integer(3, 12345), tx.node(5, 4, bytes(16)), tx.node(1, 5, b'\1'))
        with (patch.object(engine, 'emit', events), patch.object(tx, 'emit', events),
              patch.object(tx, 'bundle_id', return_value=tx.lyra_channel.bundle_id(app_id)),
              patch.object(tx, 'prepare_send', wraps=tx.prepare_send) as prepare,
              patch.object(tx, 'frame', side_effect=capture),
              patch.object(tx.LyraKCP, 'connect', return_value=Mock()) as connect,
              patch.object(tx.LyraChannel, 'open') as channel,
              patch.object(tx, 'open_stream', return_value=Mock()) as stream,
              patch.object(tx, 'control') as control):
            exchange = control.return_value.__aenter__.return_value
            exchange.receive.return_value = tx.parse_frame(params)[1]
            exchange.message.side_effect = asyncio.CancelledError
            if prepared is not None:
                prepare.return_value = prepared
            await self.model.send('lyra:fixture', paths)

        self.assertFalse(self.model.outgoing)
        transfers = [c.kwargs for c in events.call_args_list if c.args == ('transfer',)]
        states = [e['state'] for e in transfers]
        self.assertEqual(len(frames), 1)
        connected, raw = frames[0]
        if expected_size is not None:
            self.assertEqual(len(raw), expected_size)
        if expected_size is not None and expected_size > tx.MAX_PAYLOAD:
            connect.assert_not_called()
            channel.assert_not_called()
            stream.assert_not_called()
            exchange.request.assert_not_called()
            self.assertEqual(states, ['preparing', 'failed'])
            self.assertEqual(transfers[-1]['detail'], tx.t(
                'Select fewer files for Xiaomi Share.', '请减少本次小米互传的文件数量。'))
            traces = [c.kwargs for c in events.call_args_list if c.kwargs.get('detail') == 'lan_trace']
            self.assertEqual([(e['lan_step'], e['lan_outcome']) for e in traces], [('prepare', 'failed')])
        else:
            connect.assert_awaited_once()
            self.assertEqual(states, ['preparing', 'connecting', 'waiting', 'cancelled'])
            exchange.request.assert_awaited_once()
            self.assertIs(exchange.request.await_args.args[0], raw)
            stream.return_value.write.assert_not_called()
        self.assertFalse(connected)
        offer = tx.fields(tx.incoming_frame(raw)[2][2], repeated=(5,))
        self.assertEqual(offer[10], app_id.encode())
        self.assertEqual(len(offer[5]), len(prepared if prepared is not None else paths))
        return offer

    async def test_exact_wire_boundaries(self):
        for app_id in (PRODUCT, BETA):
            for delta in (-1, 0, 1):
                with self.subTest(app_id=app_id, delta=delta):
                    paths = self.selection(150 + delta - (len(app_id) - len(PRODUCT)))
                    await self.attempt(paths, app_id, tx.MAX_PAYLOAD + delta)

    async def test_same_selection_fits_product_but_exceeds_beta(self):
        paths = self.selection(150)
        await self.attempt(paths, PRODUCT, tx.MAX_PAYLOAD)
        await self.attempt(paths, BETA, tx.MAX_PAYLOAD + 5)

    async def test_file_size_varint_crosses_limit_without_renaming(self):
        paths = self.selection(150)
        for size, delta in ((127, 0), (128, 1)):
            with self.subTest(size=size):
                paths[0].write_bytes(b'x' * size)
                await self.attempt(paths, PRODUCT, tx.MAX_PAYLOAD + delta)

    async def test_single_file(self):
        path = self.folder / 'note.pdf'
        path.write_bytes(b'x')
        for app_id in (PRODUCT, BETA):
            with self.subTest(app_id=app_id):
                offer = await self.attempt([path], app_id)
                self.assertEqual(tx.fields(offer[5][0])[5], b'application/pdf')

    async def test_single_prepared_file_replaces_oversized_selection(self):
        path = self.folder / '画像.jpg'
        path.write_bytes(b'x')
        offer = await self.attempt(self.selection(256), BETA, prepared=[path])
        self.assertEqual(tx.fields(offer[5][0])[1], path.name.encode())
