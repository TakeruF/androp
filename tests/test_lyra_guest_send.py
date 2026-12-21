# SPDX-License-Identifier: GPL-3.0-only
"""PR #4 sender sequence through Engine.send using synthetic local peers."""
import asyncio
import hashlib
from pathlib import Path
import plistlib
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import engine
import lyra_channel as lc
import lyra_transfer as tx
from test_lyra_channel import outer, pair


class GuestSend(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = folder / 'sample.bin'
        self.source.write_bytes(b'fixture')
        self.build = folder / 'Contents' / 'Resources' / 'Engine' / 'anDropEngine'
        self.build.parent.mkdir(parents=True)
        self.build.write_bytes(b'synthetic build')
        self.bundle = 'com.takeruf.anDrop.beta'
        (self.build.parents[2] / 'Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': self.bundle,
        }))

    async def attempt(self, beta, medium, *, receipt_id=2, status=None, approve=True):
        with patch.multiple(engine.sys, _androp_vendor_beta=beta == 'vendor',
                            _androp_xiaomi_beta=beta == 'xiaomi',
                            _androp_xiaomi_account_beta=False, create=True):
            model = engine.Engine()
        model.name = 'Local fixture name'
        model.discovering = True
        target = SimpleNamespace(name='Fixture', handle='fixture', host='memory',
                                 port=12345, interface='memory', scope=0)
        if medium is not None:
            target.medium = medium
        model.native_discovery = Mock()
        model.native_discovery.select.return_value = target
        sender, receiver = pair()
        sender.close = Mock()
        reader = asyncio.StreamReader()
        lane = Mock(write=Mock(side_effect=reader.feed_data), drain=AsyncMock())
        service = []
        app_id = self.bundle.encode()

        class Phone(lc.LyraChannel):
            async def _logical(self, expected):
                body = await super()._logical(expected)
                service.append((expected, body))
                return body

            async def _sdk(self, expected):
                body = await super()._sdk(expected)
                if expected == 5:
                    service.append((expected + 10, lc.fields(body)))
                return body

        def business(raw, serial, phase):
            branch, row, envelope = tx.incoming_frame(raw)
            self.assertEqual((branch, tx.number(row, 0), envelope[1]), (2, serial, phase))
            self.assertEqual(set(envelope), {1, 2})
            return lc.fields(envelope[2], repeated=(5,) if phase == 1 else ())

        async def respond():
            phone = await Phone.accept(receiver)
            async with tx.control(phone) as control:
                await control.send(tx.frame(1, tx.integer(3, 12346),
                                            tx.node(5, 4, bytes(16)), tx.node(1, 5, b'\x01')))
                control.listen()
                offer = business(await control.pending, 1, 1)
                control.pending = None
                task = offer[3]
                self.assertTrue(task.isdigit())
                self.assertEqual((offer[1], offer[2], offer[7], offer[10]),
                                 (1, b'anDrop Mac', b'android.intent.action.SEND', app_id))
                self.assertEqual(set(offer), {1, 2, 3, 5, 7, 10})
                self.assertEqual(lc.fields(offer[5][0]),
                                 {1: b'sample.bin', 2: 7, 3: b'1', 5: b'file/*'})
                self.assertEqual(len(offer[5]), 1)
                self.assertTrue(receiver.inbox.empty())
                lane.write.assert_not_called()
                self.assertEqual(states[-1], 'waiting')
                await control.send(tx.business(1, 2, (1, 1), (3, None if approve else 1), version=None))
                if not approve:
                    return
                begin = await control.receive(3)
                self.assertEqual((tx.number(begin, 0), tx.number(begin, 1), tx.number(begin, 2, 4),
                                  tx.value(begin, 3), tx.value(begin, 4), tx.value(begin, 5)),
                                 (0, 1, 7, b'', b'sample.bin', b'1'))
                await control.send(tx.frame(4, tx.integer(1, 1), tx.integer(2, 1)))
                cipher = tx.AESGCM(bytes(16))
                self.assertTrue(await tx.read_chunk(reader, cipher, 1, 0) == b'fixture')
                self.assertTrue(await tx.read_chunk(reader, cipher, 1, 7) == b'')
                self.assertTrue(receiver.inbox.empty())
                await control.send(tx.frame(5, tx.integer(1, 1), tx.integer(2, 1)))
                control.listen()
                completion = business(await control.pending, 2, 7)
                control.pending = None
                self.assertEqual(completion.get(1), 2)
                self.assertTrue(completion.get(2) == task)
                self.assertEqual(set(completion), {1, 2})
                self.assertEqual(states[-1], 'confirming')
                await control.send(tx.business(2, 8, (1, receipt_id), (3, status), version=None))

        states = []

        def capture(event, **data):
            if event == 'transfer':
                states.append(data['state'])

        with (patch.object(engine, 'emit', capture), patch.object(tx, 'emit'),
              patch.object(lc, 'sys', SimpleNamespace(frozen=True, executable=str(self.build))),
              patch.object(tx.LyraKCP, 'connect', return_value=sender) as connect,
              patch.object(tx, 'open_stream', return_value=lane) as open_stream):
            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                group.create_task(respond())
                group.create_task(model.send('lyra:fixture', [self.source], preserve_originals=True))

        connect.assert_awaited_once()
        open_stream.assert_awaited_once_with(target.host, 12346, target.interface, target.scope)
        sender.close.assert_called_once()
        lane.close.assert_called_once()
        self.assertFalse(model.outgoing)
        self.assertTrue(receiver.inbox.empty())
        self.assertEqual(len(sender.sent), 9 if approve else 7)
        self.assertEqual(lane.write.call_count, 2 if approve else 0)

        mesh = lc.fields(lc.fields(lc.fields(sender.sent[0][4:])[2])[2])
        sync = lc.fields(mesh[3])
        device = lc.fields(sync[2])
        self.assertEqual((mesh[1], mesh[2], sync[3], sync[5], device[5], device[6]),
                         (0x170001, 1, medium or 128, 128, 21, b'anDrop Mac'))
        self.assertRegex(device[2], rb'^[A-F0-9]{8}$')
        logical = [outer(packet) for packet in sender.sent[1:5]]
        self.assertEqual([(row[1], row.get(2), row[3], row.get(4, 0)) for row in logical], [
            (1, None, 0x170002, 0), (1, 128, 0x170002, 0),
            (1, 128, 0x170002, 1), (1, 128, 0x170002, 1),
        ])
        self.assertEqual([kind for kind, _ in service], [5, 6, 1, 3, 15])
        query, request = service[0][1], service[2][1]
        destination = b'com.miui.mishare.connectivity:miLyraShareTransfer'
        self.assertEqual(query, {1: 10000, 2: 48, 4: destination, 5: b''})
        self.assertEqual({tag: request[tag] for tag in request.keys() - {3}},
                         {1: 1, 2: destination, 4: 48, 5: 10000, 6: 128})
        identity = lc.fields(request[3])
        express = bytes.fromhex('0100ffff0000001500030000000000040000ff00000600010000000101')
        self.assertEqual(set(identity), {1, 2, 3, 5})
        self.assertEqual((identity[1], identity[2], identity[5]), (2, app_id, express))
        digest = hashlib.sha256(b'synthetic build').digest().hex(':').upper().encode()
        self.assertTrue(identity[3] == digest)
        self.assertEqual(service[3:], [(3, {1: 0}), (15, {1: 1, 2: 0x170002, 3: 128})])
        return states

    async def test_public_single_file_in_both_betas(self):
        for beta, medium in (('vendor', 256), ('xiaomi', 128), ('xiaomi', None)):
            with self.subTest(beta=beta, medium=medium):
                states = await self.attempt(beta, medium)
                self.assertEqual(states[-2:], ['confirming', 'complete'])

    async def test_stale_onehop_id_or_nonzero_status_cannot_complete(self):
        for receipt_id, status in ((1, None), (2, 1)):
            with self.subTest(receipt_id=receipt_id, status=status):
                states = await self.attempt('xiaomi', 128, receipt_id=receipt_id, status=status)
                self.assertEqual(states[-2:], ['confirming', 'failed'])

    async def test_refusal_prevents_stream_and_completion(self):
        states = await self.attempt('xiaomi', 128, approve=False)
        self.assertEqual(states, ['preparing', 'connecting', 'waiting', 'declined'])

    async def test_restricted_negotiation_never_reaches_service(self):
        sender, receiver = pair()

        class RestrictedPhone(lc.LyraChannel):
            async def _negotiate(self, server):
                await self._logical(5)
                await self._write_logical(5, lc.pb((2, 16)))

        phone = RestrictedPhone(receiver, True, None)

        async def respond():
            await phone._sync(True, lc.pb((5, 21)))
            await phone._negotiate(True)

        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            group.create_task(respond())
            with self.assertRaisesRegex(lc.LyraChannelError, '^lyra_negotiate$'):
                await lc.LyraChannel.open(sender, name='anDrop Mac', medium=128, pr4_guest=True)
        self.assertEqual(len(sender.sent), 2)
