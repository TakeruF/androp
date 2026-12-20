# SPDX-License-Identifier: GPL-3.0-only
import asyncio
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from lyra_control import Control, CONVERSATION, PUSH, HEADER, ProtocolError, fields, message, envelope
from lyra_session import Agreement, Session
from lyra_express import Express, chunk, value, parse, node, number, choice, business
from lyra_sender import open_source


class LyraTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_control_fields(self):
        for data in (b'\x00', b'\x0a\x05x', b'\x08\x80', b'\x08\x01\x08\x02', b'\x80'*20):
            with self.assertRaises(ProtocolError):
                fields(data)
        self.assertEqual(fields(message((1, 0), (2, b'abc'), (99, 32000))),
                         {1: 0, 2: b'abc', 99: 32000})

    async def test_udp_loopback_duplicate_reordering_and_ack(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as a, socket.socket(
                socket.AF_INET, socket.SOCK_DGRAM) as b:
            for s in (a, b):
                s.bind(('127.0.0.1', 0))
                s.setblocking(False)
            a.connect(b.getsockname())
            b.connect(a.getsockname())
            control = Control(a)
            reply = envelope(9, message((2, 2)))
            for seq, part in ((1, reply[3:]), (1, reply[3:]), (0, reply[:3])):
                b.send(HEADER.pack(CONVERSATION, PUSH, 1-seq, 128, 1, seq, 1, len(part)) + part)
            self.assertEqual(await control.exchange(envelope(9, message((2, 1)))), (9, {2: 2}))
            self.assertFalse(control.pending)
            self.assertFalse(control.unacked)
            with self.assertRaises(TimeoutError):
                await control.read(0.01)

    def test_peer_agreement_and_integrity(self):
        a, b = Agreement(), Agreement()
        def response(peer):
            offer = fields(fields(peer.offer())[8])[2]
            return message((1, 5), (2, 6), (8, message((1, 2), (3, offer))))
        b_key = fields(fields(fields(response(b))[8])[3])[1]
        suite = fields(b_key)
        self.assertEqual(suite[2], b.nonce)
        cipher = a.finish(response(b))
        iv = bytes(12)
        sealed = cipher.encrypt(iv, b'file', None)
        with self.assertRaises(InvalidTag):
            cipher.decrypt(iv, sealed[:-1] + bytes([sealed[-1]^1]), None)
        with self.assertRaises(ProtocolError):
            a.finish(b.offer())

    async def test_service_requires_protected_reply(self):
        control = AsyncMock()
        control.exchange.return_value = (17, {1: 7, 5: message((1, 2), (3, b''))})
        session = Session(control)
        session.remote = 7
        session.cipher = AESGCM(bytes(32))
        with self.assertRaisesRegex(ProtocolError, 'protection_mismatch'):
            await session.open_service('local.test', bytes(32), Mock())

    def test_block_and_eof(self):
        cipher = AESGCM(bytes(16))
        for block in (b'', bytes(262144)):
            raw = chunk(cipher, 101, block)
            self.assertEqual(struct.unpack_from('!I', raw, 6)[0], len(raw)-10)
            plain = cipher.decrypt(raw[10:22], raw[38:] + raw[22:38], None)
            n = int.from_bytes(plain[-2:], 'big')
            self.assertEqual(plain[:-(n+2)], block)
            row = parse(plain[-(n+2):-2], 256)
            self.assertEqual(value(row, 3, 3), len(block))
            self.assertEqual(int.from_bytes(value(row, 2, 4), 'big'), 101)

    async def test_reject_stale_receipt(self):
        sender = Express(None)
        sender.event = AsyncMock(return_value=parse(business(1, 2, message((1, 5))), 2))
        with self.assertRaisesRegex(ProtocolError, 'not_accepted'):
            await sender.receipt(2, 1)

    def test_bounded_regular_input(self):
        with tempfile.TemporaryDirectory() as root:
            f = Path(root)/'input'
            f.write_bytes(b'abc')
            with open_source(f) as source:
                self.assertEqual(source.read_block(0), b'abc')
                f.write_bytes(b'updated')
                with self.assertRaisesRegex(ProtocolError, 'changed'):
                    source.read_block(3)
            alias = Path(root)/'alias'
            alias.symlink_to(f)
            with self.assertRaises(OSError):
                with open_source(alias): pass
            with f.open('wb') as stream:
                stream.truncate(2**32 + 1)
            with open_source(f) as source:
                self.assertEqual(len(source), 2**32 + 1)
                source.stream.seek(2**32)
                self.assertEqual(source.read_block(2**32), bytes(1))

    async def test_decline_blocks_body_and_closes_tcp(self):
        conn = SimpleNamespace(sock=Mock())
        conn.sock.getpeername.return_value = ('192.168.1.3', 1234)
        conn.sock.getsockname.return_value = ('192.168.1.2', 4567)
        client = Express(SimpleNamespace(control=conn))
        client.start = AsyncMock(return_value=(AESGCM(bytes(16)), 1, 1234))
        client.post = AsyncMock()
        decline = business(1, 2, message((1, 1), (3, 1)))
        client.event = AsyncMock(return_value=parse(decline, 2))
        writer = Mock()
        with patch('asyncio.open_connection', new=AsyncMock(return_value=(None, writer))):
            with self.assertRaisesRegex(ProtocolError, 'not_accepted'):
                await client.send(b'test.txt', b'test', 'local.test', Mock())
        writer.write.assert_not_called()
        writer.close.assert_called_once()
        client.post.assert_awaited_once()

    async def test_cancel_during_invitation(self):
        ctrl = SimpleNamespace(sock=Mock())
        ctrl.sock.getpeername.return_value = ('192.168.1.3', 1234)
        ctrl.sock.getsockname.return_value = ('192.168.1.2', 4567)
        client = Express(SimpleNamespace(control=ctrl))
        client.start = AsyncMock(return_value=(AESGCM(bytes(16)), 1, 1234))
        client.post = AsyncMock()
        client.receipt = AsyncMock(side_effect=asyncio.CancelledError)
        writer = Mock()
        with patch('asyncio.open_connection', new=AsyncMock(return_value=(None, writer))):
            with self.assertRaises(asyncio.CancelledError):
                await client.send(b'test.txt', b'test', 'local.test', Mock())
        writer.write.assert_not_called()
        writer.close.assert_called_once()
