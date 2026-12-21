# SPDX-License-Identifier: GPL-3.0-only
"""Offline guest wire contracts from anDrop PR #4, f964409.

Fixtures use only synthetic names and bytes. See test_lyra_pr4_interop_live
for the optional run with the original PR modules at the peer endpoint.
"""

import asyncio
import base64
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import engine
import lyra_receive as rx
import lyra_transfer as tx
from lyra_advertise import _txt
from lyra_discovery import lyra_wlan_candidate
from lyra_receive import _completion_id, manifest
from lyra_transfer import _Message, incoming_frame, read_chunk
from test_lyra_advertise import DEVICE, PORT, reply
from test_lyra_channel import pair


NAME = b'Sample.txt'
DATA = b'anDrop interoperability fixture\n'
TASK = b'1700000000000'
APP = 'com.takeruf.anDrop.test'

# lyra_listen.advertisement(bytes.fromhex(DEVICE), PORT, b'anDrop').
PR4_TXT = b'(AppData=AAAVAQIDqwEBgAIGYW5Ecm9wCgMBEjQ=\x0eMediumType=128\x04CH=0'
# Express.send, Inbox.transfer hello and Inbox.respond, synthetic inputs.
PR4_OFFER = bytes.fromhex(
    '0101ffff0000009c00020100000200000092000300000000000400000001000500010000'
    '0075080112710801120a616e44726f70204d61631a0d313730303030303030303030302a'
    '1d0a0a53616d706c652e74787410201a01312a0a746578742f706c61696e3a1a616e6472'
    '6f69642e696e74656e742e616374696f6e2e53454e445217636f6d2e74616b657275662e'
    '616e44726f702e74657374000100020000000100'
)
PR4_STREAM_HEADER = bytes.fromhex(
    '0101ffff000000550003010000030000004b000300000000000400000000000300010000'
    '000400000001000400020000000800000000000000200005000300000000000500040000'
    '000a53616d706c652e747874000500050000000131'
)
PR4_COMPLETE = bytes.fromhex(
    '0101ffff0000003c00020100000200000032000300000000000400000002000500010000'
    '0015080712110802120d31373030303030303030303030000100020000000100'
)
PR4_STREAM = bytes.fromhex(
    '00000000000000000080000000000000000000000000dd6634f25081d5d380a1c75a5838'
    'fb6228b8c321f6eb86e58dfd1f1a0ff1d5efd8cf42425d1ebb1836344e2ae9c5995c3162'
    '49200a2cdb8a841250d2c769d1bf9bb2998c64728141405e23de9f1cd01bd45afc5268a8'
    'afeec1d029e7a14a1662b9322f19c62b38eabedb2bd3e67f1319a504c72f000000000000'
    '00000060000000000000000000000001359487a161f5a8ad080d9f5daba37193bbd4509c'
    'cde9ca144f4445fc22a50e24dc87693ef75707d7bed019c92ad3a53249a7b6d73f03bcbf'
    '41614ac58f54510a59162f9ad77888185145e6e337d236bb1ec989cd'
)
PR4_HELLO = bytes.fromhex(
    '0101ffff000000640001010000010000005a000300000000000400000000000300010000'
    '000400000001000300020000000400000000000300030000000400001388000500040000'
    '0010000102030405060708090a0b0c0d0e0f000100050000000101000100060000000100'
)
PR4_APPROVAL = bytes.fromhex(
    '0101ffff0000003100020100000200000027000300000000000400000001000500010000'
    '000a08021204080118001801000100020000000100'
)
PR4_DECLINE = bytes.fromhex(
    '0101ffff0000003100020100000200000027000300000000000400000002000500010000'
    '000a08021204080118011801000100020000000100'
)
PR4_RECEIPT = bytes.fromhex(
    '0101ffff0000003100020100000200000027000300000000000400000004000500010000'
    '000a08081204080218001801000100020000000100'
)
PR4_RECEIPT_FOR_1 = bytes.fromhex(
    '0101ffff0000003100020100000200000027000300000000000400000005000500010000'
    '000a08081204080118001801000100020000000100'
)


def txt_rows(txt):
    rows = {}
    while txt:
        size = txt[0]
        key, value = txt[1:1 + size].split(b'=', 1)
        rows[key] = value
        txt = txt[1 + size:]
    return rows


class GuestFixtures(unittest.IsolatedAsyncioTestCase):
    def test_public_advertisement_matches_pr4_device_class_and_port(self):
        expected = txt_rows(PR4_TXT)
        actual = txt_rows(_txt(PORT, DEVICE, 'anDrop'))
        self.assertEqual(actual[b'MediumType'], expected[b'MediumType'])
        expected_data = base64.b64decode(expected[b'AppData'])
        actual_data = base64.b64decode(actual[b'AppData'])
        # Compare the PR4 device class, ID, capability, label and port.
        # Bonjour may add current channel/time and optional capability data.
        self.assertEqual(actual_data[2], expected_data[2], 'guest device class')
        self.assertTrue(actual_data.startswith(expected_data), 'guest AppData fields')

    def test_guest_advertisement_also_resolves_with_existing_discovery(self):
        candidate = lyra_wlan_candidate(reply(PR4_TXT))
        self.assertIsNotNone(candidate)
        self.assertEqual((candidate.port, candidate.name, candidate.deviceType), (PORT, 'anDrop', 21))

    def test_pr4_completion_correlates_job_and_uses_next_request(self):
        _, _, offer = incoming_frame(PR4_OFFER)
        offer = _Message(offer)
        _, _, end = incoming_frame(PR4_COMPLETE, offer[1])
        request, _, files, size = manifest(offer)
        self.assertEqual((request, size, len(files)), (1, len(DATA), 1))
        self.assertEqual(_completion_id(offer, _Message(end)), 2)

    async def test_pr4_authenticated_chunk_and_terminator(self):
        # Produced by lyra_express.chunk with a synthetic test key and nonces.
        cipher = AESGCM(bytes(range(16)))
        reader = asyncio.StreamReader()
        reader.feed_data(PR4_STREAM)
        reader.feed_eof()
        self.assertTrue(await read_chunk(reader, cipher, 1, 0) == DATA, 'file contents')
        self.assertEqual(await read_chunk(reader, cipher, 1, len(DATA)), b'')
        self.assertTrue(reader.at_eof())


STREAM_KEY = bytes(range(16))


class GuestReplay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = engine.Engine()
        self.model.destination = str(self.folder)
        self.model.trusted_only = False
        self.model.discovering = True
        self.events = []
        self.requested = asyncio.Event()

        def observe(event, **payload):
            if event == 'transfer':
                self.events.append(payload['state'])
                if payload['state'] == 'request':
                    self.requested.set()

        self.enterContext(patch.object(engine, 'emit', side_effect=observe))
        self.mac, self.peer = pair()

    async def test_receive_pr4_express_requires_decision_then_saves_before_receipt(self):
        session = dict(id='fixture', direction='receive', protocol='lyra', central='')
        self.model.session = session
        reader = asyncio.StreamReader()
        cipher = AESGCM(STREAM_KEY)
        saved = []
        async with tx.control(self.mac) as incoming:
            transfer = asyncio.create_task(rx.receive_files(
                self.model, session, incoming, reader, cipher, tx.Stages(session), saved, AsyncMock()))
            try:
                async with asyncio.timeout(3), tx.control(self.peer) as peer:
                    await peer.send(PR4_OFFER)
                    await self.requested.wait()
                    self.assertTrue(self.peer.inbox.empty(), 'approval must precede response')
                    self.assertFalse(any(self.folder.iterdir()), 'approval must precede staging')
                    await self.model.command(dict(command='decision', id='fixture', accept=True))
                    self.assertEqual((await peer.message(2)).get(3), 0)
                    await peer.send(PR4_STREAM_HEADER)
                    self.assertEqual(tx.number(await peer.receive(4), 1), 1)
                    reader.feed_data(PR4_STREAM)
                    reader.feed_eof()
                    self.assertEqual(tx.number(await peer.receive(5), 2), 1)
                    result = self.folder / NAME.decode()
                    self.assertFalse(result.exists(), 'publication must follow completion request')
                    await peer.send(PR4_COMPLETE)
                    receipt = await peer.message(8)
                    self.assertEqual(receipt.get(1), 2)
                    self.assertTrue(result.read_bytes() == DATA, 'saved file contents')
                    await transfer
            finally:
                transfer.cancel()
                await asyncio.gather(transfer, return_exceptions=True)

    async def test_send_pr4_express_requires_and_accepts_pr4_receipt(self):
        await self.send_pr4_express(PR4_RECEIPT, 'complete')

    async def test_send_pr4_express_rejects_receipt_for_invitation(self):
        await self.send_pr4_express(PR4_RECEIPT_FOR_1, 'failed')

    async def test_send_pr4_express_rejects_unsuccessful_receipt(self):
        receipt = tx.business(2, 8, (1, 2), (3, 1), version=None)
        await self.send_pr4_express(receipt, 'failed')

    async def send_pr4_express(self, receipt, outcome):
        path = self.folder / NAME.decode()
        path.write_bytes(DATA)
        target = SimpleNamespace(name='Synthetic peer', handle='lyra:fixture',
                                 host='memory', port=5000, interface='memory', scope=0)
        session = dict(id='fixture', direction='send', protocol='lyra')
        reader = asyncio.StreamReader()
        writer = Mock(write=Mock(side_effect=reader.feed_data), drain=AsyncMock())
        cipher = AESGCM(STREAM_KEY)

        async def phone():
            async with tx.control(self.peer) as peer:
                await peer.send(PR4_HELLO)
                offer = await peer.message(1)
                self.assertEqual(offer[1], 1)
                self.assertEqual(len(offer[5]), 1)
                self.assertIsNotNone(offer.offer_frame, 'PR4 business envelope without version')
                self.assertEqual(tx.number(offer.offer_frame, 0), 1)
                self.assertFalse(writer.write.called, 'bytes before approval')
                await peer.send(PR4_APPROVAL)
                header = await peer.receive(3)
                self.assertEqual(tx.number(header, 1), 1)
                await peer.send(tx.frame(4, tx.integer(0, 2), tx.integer(1, 1), tx.integer(2, 1)))
                self.assertTrue(await read_chunk(reader, cipher, 1, 0) == DATA, 'file contents')
                self.assertEqual(await read_chunk(reader, cipher, 1, len(DATA)), b'')
                await peer.send(tx.frame(5, tx.integer(0, 3), tx.integer(1, 1), tx.integer(2, 1)))
                complete = await peer.receive(2)
                self.assertEqual(tx.number(complete, 0), 2)
                envelope = tx.fields(tx.value(complete, 1))
                self.assertEqual(set(envelope), {1, 2})
                self.assertEqual(envelope[1], 7)
                request = tx.fields(envelope[2])
                self.assertEqual(request.get(1), 2)
                self.assertTrue(request.get(2) == offer[3], 'task correlation')
                self.assertEqual(session['state'], 'confirming')
                await peer.send(receipt)

        self.mac.close = Mock()
        # Replace the transport and handshake for the static Express fixtures.
        # OriginalPR4 exercises that handshake with the original receiver.
        with (patch.object(tx, 'emit'),
              patch.object(tx.LyraKCP, 'connect', new=AsyncMock(return_value=self.mac)),
              patch.object(tx.LyraChannel, 'open', new=AsyncMock(return_value=self.mac)),
              patch.object(tx, 'open_stream', new=AsyncMock(return_value=writer))):
            async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                tasks.create_task(phone())
                tasks.create_task(tx.send_selected(self.model, session, target, [str(path)], True))
        self.assertEqual(self.events[-2:], ['confirming', outcome])
