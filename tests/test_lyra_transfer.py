# SPDX-License-Identifier: GPL-3.0-only
"""Accountless Lyra through the ordinary beta engine, in memory or on loopback."""
import asyncio
from contextlib import redirect_stdout
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import lyra_receive as rx
import lyra_transfer as tx
from lyra_channel import fields, pb
from lyra_discovery import LyraWLAN
from lyra_kcp import LyraListener
from native_discovery import NativeDiscovery
from network_routes import LANAddress

if __package__:
    from .test_lyra_channel import ShareClient, logical, pair, physical
else:
    from test_lyra_channel import ShareClient, logical, pair, physical


class Codec(unittest.IsolatedAsyncioTestCase):
    def test_strict_express_shape(self):
        ack = tx.frame(5, tx.integer(0, 3), tx.integer(1, 1), tx.integer(2, 1))
        self.assertEqual(ack.hex(), '0101ffff0000002e00050100000500000024'
                         '000300000000000400000003000300010000000400000001000300020000000400000001')
        branch, data = tx.parse_frame(ack)
        self.assertEqual((branch, tx.number(data, 1)), (5, 1))
        for bad in (ack + b'x', ack[:-1], ack[1:], tx.frame(5, tx.integer(1, 1), tx.integer(1, 1))):
            with self.assertRaises(ValueError):
                tx.parse_frame(bad)

    def test_manifest_with_original_packet_fixture_and_unsafe_inputs(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research/xiaomi-lyra-route'))
        self.addCleanup(sys.path.pop, 0)
        import xiaomi_fixture
        sample = xiaomi_fixture.SMALL
        original = fields(fields(sample.offer)[2], repeated=(5,))
        request, job, files, size = rx.manifest(original)
        self.assertEqual((request, job, size), (sample.request, sample.job.encode(), sample.size))
        self.assertEqual(files[sample.file_id.encode()].digest, sample.sha256)
        for name in (b'../hidden', b'a/b', b'/abs', b'bad:', b'.hidden', b'a\0', 'test\u202Etxt'.encode()):
            bad = pb((1, name), (2, 1), (3, b'1'))
            with self.assertRaises(ValueError):
                rx.manifest({**original, 5: [bad]})
        for bad in ([], original[5] * 2, [pb((1, b'x'), (2, rx.MAX_BYTES + 1), (3, b'1'))]):
            with self.assertRaises(ValueError):
                rx.manifest({**original, 5: bad})

    async def test_authenticated_chunks_reject_bad_tag_offset_length_and_early_eof(self):
        cipher = AESGCM(os.urandom(16))
        raw = tx.encode_chunk(cipher, 42, 0, b'test payload')
        for wire, sid, pos, error in ((raw[:-1] + bytes([raw[-1] ^ 1]), 42, 0, InvalidTag),
                                      (raw, 2, 0, ValueError), (raw, 42, 3, ValueError),
                                      (raw[:6] + bytes([255])*4, 42, 0, ValueError),
                                      (raw[:-1], 42, 0, asyncio.IncompleteReadError)):
            reader = asyncio.StreamReader()
            reader.feed_data(wire)
            reader.feed_eof()
            with self.assertRaises(error):
                await tx.read_chunk(reader, cipher, sid, pos)

    async def test_size_and_digest_before_publish(self):
        cipher = AESGCM(os.urandom(16))
        for actual, declared, digest in ((b'ab', 3, None), (b'ab', 1, None), (b'ab', 2, '0'*64)):
            with tempfile.TemporaryDirectory() as directory:
                reader = asyncio.StreamReader()
                reader.feed_data(tx.encode_chunk(cipher, 1, 0, actual) +
                                 tx.encode_chunk(cipher, 1, len(actual), b''))
                item = rx.File('f.txt', declared, digest, 'text/plain')
                with self.assertRaises(ValueError):
                    await rx._save(reader, cipher, 1, item, Path(directory)/'staged', lambda n: None)
                self.assertFalse((Path(directory)/item.name).exists())


class ReceiveDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_networking_and_unknown_only_differ_in_the_fixed_diagnostic(self):
        link = LANAddress('en7', '192.168.7.1', ipaddress.ip_network('192.168.7.0/24'))
        traces = []
        for service, code in ((b'00150323', 'lan_lyra_dest_networking'),
                              (b'00150323:private', 'lan_lyra_dest_other')):
            session = dict(id='01' * 16, protocol='lyra', direction='receive')
            model = SimpleNamespace(session=session, name='Fixture', destination=None, scan_enabled=True,
                                    trusted_only=False, _observer_sleep=False, reset=AsyncMock())
            model.update = engine.Engine.update.__get__(model)
            left, right = pair()
            right.close = Mock()
            await left.send(physical(1, pb((1, 22), (2, pb((5, 1))), (3, 128))))
            sync = pb((2, 16), (4, service))
            await left.send(logical(1, 0, 9, pb((1, 5), (6, sync))))
            capture = io.StringIO()
            with (patch.object(rx, 'interfaces', return_value=[link]),
                  patch.object(sys, '_androp_xiaomi_beta', True, create=True), redirect_stdout(capture)):
                async with asyncio.timeout(2):
                    await rx.receive(model, engine.emit, link, '192.168.7.2', '01020304', right, session)
            self.assertEqual(len(right.sent), 1)
            text = capture.getvalue()
            self.assertNotIn('00150323', text)
            self.assertNotIn('private', text)
            events = [json.loads(line) for line in text.splitlines()]
            self.assertEqual(len(events), 8)
            destination, failed, error, end = events[4:]
            self.assertEqual(destination, dict(event='diagnostic', detail=code,
                                               transfer_id=session['id'], phase='verifying'))
            self.assertEqual((failed['lan_step'], failed['lan_outcome']), ('lyra_negotiate', 'failed'))
            self.assertEqual((error['detail'], end['state']), ('receive_failed', 'failed'))
            for failure in (failed, error):
                self.assertEqual((failure['error_type'], failure['failure_kind']), ('OtherError', 'other'))
            traces.append(events[:4] + events[5:])
        self.assertEqual(traces[0], traces[1])


class Loopback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / 'destination'
        self.dest.mkdir()
        self.src = self.root / 'private-Han-写真.pdf'
        self.src.write_bytes(os.urandom(524289))
        self.empty = self.root / 'empty.txt'
        self.empty.touch()
        self.send, self.recv = engine.Engine(), engine.Engine()
        self.recv.destination = str(self.dest)
        self.recv._observe_enabled = True
        self.recv.trusted_only = False
        self.send.discovering = True
        self.events = []
        self.accept = True
        self.invited = asyncio.Event()

        def capture(event, **params):
            self.events.append((event, params))
            if event == 'transfer' and params['state'] == 'request':
                self.invited.set()
                if self.accept is not None:
                    self.recv.decisions[params['id']].set_result(self.accept)
        for module in (tx, engine):
            self.enterContext(patch.object(module, 'emit', capture))
        self.receiver = rx.LyraReceiver(self.recv, capture)
        self.recv.lyra_receiver = self.receiver
        self.send.native_discovery = NativeDiscovery(self.send, capture)

        # Override only interface selection and discovery. Both transports,
        # key agreement, control, per-file acceptance and readback are real.
        host = '127.0.0.1'
        link = LANAddress('lo0', host, ipaddress.ip_network('127.0.0.0/8'))
        self.ready = asyncio.Event()
        self.enterContext(patch.object(rx, 'interfaces', return_value=[link]))
        self.enterContext(patch.object(rx, '_link', return_value=link))
        self.enterContext(patch.object(rx, '_source', return_value=True))
        self.enterContext(patch('vendor_lan.interfaces', return_value=[link]))
        self.enterContext(patch('lyra_kcp._on_subnet', return_value=True))
        self.enterContext(patch.object(LyraListener, '_opening', self.opening))
        async def route(address, port, interface, scope):
            self.assertEqual((address, interface, scope), (host, 'lo0', 0))
            return link, (address, port)
        self.enterContext(patch('lyra_kcp._route', side_effect=route))

        async def announce(ifname, address, port, device_id, name, callback):
            self.assertEqual(address, host)
            callback('lyra_advertising')
            self.send.native_discovery._found(LyraWLAN(port, 'Not-a-log-value', 60), host, ifname, 0)
            self.ready.set()
            await asyncio.Future()
        self.enterContext(patch.object(rx, 'advertise', announce))

    @staticmethod
    def opening(*args):
        return args[-1][0] == '127.0.0.1'

    async def asyncTearDown(self):
        for model in (self.recv, self.send):
            model._observe_enabled = False
            model._sync_receive_observer()
            jobs = list(model.jobs)
            for task in jobs:
                task.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    async def initiate(self, batch):
        self.receiver.sync()
        await asyncio.wait_for(self.ready.wait(), 3)
        handle = self.send.native_discovery.rows()[0]['id']
        self.assertTrue(handle.startswith('lyra:'))
        return self.send.launch(self.send.send(handle, [str(x) for x in batch],
                                               preserve_originals=True))

    def states(self, direction):
        return [d['state'] for e, d in self.events if e == 'transfer' and d['direction'] == direction]

    def assert_destination(self, expected):
        transfer_id = next(d['id'] for e, d in self.events if e == 'transfer' and d['direction'] == 'receive')
        records = [d for e, d in self.events if e == 'diagnostic' and d['detail'].startswith('lan_lyra_dest_')]
        self.assertEqual(records, [dict(detail=expected, transfer_id=transfer_id, phase='verifying')])

    async def run_batch(self, batch):
        sender = await self.initiate(batch)
        async with asyncio.timeout(25):
            await sender
            while self.recv.busy:
                await asyncio.sleep(.01)
        self.assertFalse(self.send.busy)
        diagnostics = str([d for e, d in self.events if e == 'diagnostic'])
        for forbidden in ('Not-a-log-value', self.src.name, '127.0.0.1', 'lyra:', str(self.dest),
                          'com.xiaomi.hyperConnect', 'com.miui.mishare', 'miLyraShareTransfer'):
            self.assertNotIn(forbidden, diagnostics)

    async def test_send_and_receive_mixed_batch_no_overwrite(self):
        existing = self.dest / self.src.name
        existing.write_bytes(b'keep')
        with patch.object(tx, 'business', wraps=tx.business) as wire:
            await self.run_batch([self.src, self.empty])
        offer, complete = [call.args for call in wire.call_args_list]
        self.assertEqual((offer[:2], complete[:2]), ((1, 1), (2, 7)))
        self.assertEqual(offer[2], complete[2])
        self.assertEqual(offer[4][1], complete[3][1])
        self.assertEqual(self.states('send')[-1], 'complete', self.events[-8:])
        self.assertEqual(self.states('receive')[-1], 'complete')
        self.assert_destination('lan_lyra_dest_android')
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual((self.dest / (self.src.stem + ' (1).pdf')).read_bytes(), self.src.read_bytes())
        self.assertEqual((self.dest / self.empty.name).read_bytes(), b'')
        self.assertTrue(self.invited.is_set())
        self.assertEqual(len(list(self.dest.iterdir())), 3)
        steps = {d.get('lan_step') for e, d in self.events if e == 'diagnostic'}
        self.assertTrue({'lyra_service', 'lyra_stream', 'lyra_save', 'receipt'} <= steps)

    async def test_apple_destination_requires_approval_and_saves(self):
        with patch.object(tx, 'LyraChannel', ShareClient):
            await self.run_batch([self.src])
        self.assert_destination('lan_lyra_dest_apple')
        self.assertIn('request', self.states('receive'))
        self.assertEqual(self.states('receive')[-1], 'complete')
        self.assertEqual((self.dest / self.src.name).read_bytes(), self.src.read_bytes())

    async def check_refusal(self, detail):
        self.accept = False
        with patch.object(tx, '_stream') as stream:
            await self.run_batch([self.src])
            stream.assert_not_called()
        self.assert_destination(detail)
        self.assertTrue(self.invited.is_set())
        self.assertEqual(self.states('send')[-1], 'declined')
        self.assertEqual(self.states('receive')[-1], 'declined')
        self.assertFalse(list(self.dest.iterdir()))

    async def test_explicit_refusal_sends_no_data(self):
        await self.check_refusal('lan_lyra_dest_android')

    async def test_apple_explicit_refusal_sends_no_data(self):
        with patch.object(tx, 'LyraChannel', ShareClient):
            await self.check_refusal('lan_lyra_dest_apple')

    async def test_unknown_destination_preserves_generic_failure_and_privacy(self):
        class UnknownClient(ShareClient):
            destination = b'Not-a-log-value:miLyraShareTransfer'

        with patch.object(tx, 'LyraChannel', UnknownClient):
            sender = await self.initiate([self.src])
            try:
                async with asyncio.timeout(4):
                    while 'failed' not in self.states('receive'):
                        await asyncio.sleep(.01)
            finally:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
        self.assert_destination('lan_lyra_dest_other')
        self.assertFalse(self.invited.is_set())
        self.assertFalse(list(self.dest.iterdir()))
        records = [d for e, d in self.events if e == 'diagnostic']
        self.assertNotIn('Not-a-log-value', str(records))
        self.assertNotIn('miLyraShareTransfer', str(records))
        failure = next(d for d in records if d['detail'] == 'receive_failed')
        self.assertEqual(failure['error_type'], 'OtherError')
        self.assertTrue(any(d.get('transfer_id') == failure['transfer_id'] and
                            d.get('lan_step') == 'lyra_negotiate' and d.get('lan_outcome') == 'failed'
                            and d.get('error_type') == 'OtherError' for d in records))

    async def test_large_transfer_and_readback(self):
        block = os.urandom(1024**2)
        proof = hashlib.sha256()
        with self.src.open('wb') as output:
            for _ in range(100):
                output.write(block)
                proof.update(block)
        await self.run_batch([self.src])
        for direction in ('send', 'receive'):
            self.assertEqual(self.states(direction)[-1], 'complete')
        with (self.dest / self.src.name).open('rb') as source:
            self.assertEqual(hashlib.file_digest(source, 'sha256').digest(), proof.digest())

    async def test_visibility_revocation_ends_pending_offer(self):
        self.accept = None
        sender = await self.initiate([self.src])
        await asyncio.wait_for(self.invited.wait(), 4)
        self.recv.trusted_only = True
        task = self.recv.session['task']
        self.recv._sync_receive_observer()
        await asyncio.wait_for(task, 2)
        self.assertFalse(self.recv.busy)
        self.assertEqual(self.states('receive')[-1], 'cancelled')
        self.assertFalse(list(self.dest.iterdir()))
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)

    async def test_interrupted_tcp_discards_private_partial(self):
        encode = tx.encode_chunk
        def damaged(*args):
            packet = encode(*args)
            return packet if args[2] == 0 else packet[:-1] + bytes([packet[-1] ^ 1])
        with patch.object(tx, 'encode_chunk', damaged):
            sender = await self.initiate([self.src])
            async with asyncio.timeout(6):
                await self.invited.wait()
                while self.recv.busy:
                    await asyncio.sleep(.01)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        self.assertEqual(self.states('receive')[-1], 'failed')
        self.assertNotIn('complete', self.states('send'))
        self.assertFalse(list(self.dest.iterdir()))

    async def test_wrong_final_receipt_is_not_success(self):
        def invalid(serial, tag, *items):
            return tx.business(serial, tag, *(((1, 718),) if tag == 8 else items))
        with patch.object(rx, 'business', invalid):
            await self.run_batch([self.src])
        self.assertEqual(self.states('send')[-1], 'failed')
        self.assertNotIn('complete', self.states('send'))

    async def test_restrictions_prevent_publication(self):
        with patch.object(rx, 'advertise') as advertise:
            for name, value in (('trusted_only', True), ('scan_enabled', False),
                                ('_observer_sleep', True), ('discovering', True),
                                ('huawei_enabled', False), ('_observer_handoffs', 1),
                                ('session', {'id': 'unrelated'})):
                with patch.object(self.recv, name, value):
                    self.receiver.sync()
                    self.assertIsNone(self.receiver._task)
            advertise.assert_not_called()
