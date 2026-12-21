# SPDX-License-Identifier: GPL-3.0-only
"""PR #4 f964409 Receiver/Inbox/Lane fixtures. All endpoints are in memory."""
import asyncio
from contextlib import asynccontextmanager
import ipaddress
from pathlib import Path
import secrets
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import engine
import lyra_guest_receive as guest
import lyra_kcp as kcp
import lyra_receive as rx
import lyra_transfer as tx
from lyra_channel import fields, pb
from network_routes import LANAddress
if __package__:
    from . import test_lyra_reoffer as doc
else:
    import test_lyra_reoffer as doc


LINK = LANAddress('en7', '192.168.42.1', ipaddress.ip_network('192.168.42.0/24'))
PEER = ('192.168.42.2', 23456)


def packet(cipher, raw, index=0, count=1, short=False):
    nonce = secrets.token_bytes(12)
    body = nonce + cipher.encrypt(nonce, raw, None)
    header = (struct.pack('!HH', 0x8254, len(body) + 4) if short else
              struct.pack('!HHHH', 0x8258, len(body) + 8, index, count))
    return header + body


def wrap(raw):
    return tx.frame(1, tx.node(5, 0, raw))


class Phone(doc.fixture.PhoneSender):
    async def _service(self, server, identity):
        self.key = secrets.token_bytes(32)
        self.params = pb((1, 13), (2, 1), (3, 777), (4, self.key))
        user = pb((1, 1), (2, b'local.fixture'), (6, 1), (10, self.params))
        await self._write_logical(1, pb((1, 1), (2, self.destination), (3, user),
                                        (4, 48), (5, 10000), (6, 128)))
        self.reply = await self._logical(2)
        await self._write_logical(3, b'')

    async def _proxy(self, server):
        data = struct.pack('!BBBBH10x', 16, 0, 2, 16, len(self.params) + 16) + self.params
        await self._write(5, b'\1\1' + self._seal(data))
        _, reply = await self._read(5)
        self.prefix = reply[:2]
        payload = self._unseal(reply[2:])
        self.header = payload[:16] == struct.pack('!BBBBH10x', 16, 0, 3, 16, len(payload))
        self.port = fields(payload[16:])


class Ordinary(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def connected(self):
        loop = asyncio.get_running_loop()
        rx_sock = Mock(fileno=Mock(return_value=21), getsockname=Mock(return_value=(LINK.address, 12346)))
        rx_sock.close.side_effect = lambda: setattr(rx_sock.fileno, 'return_value', -1)
        rx_sock.getpeername.return_value = PEER
        tx_sock = Mock(fileno=Mock(return_value=22))
        incoming = asyncio.Queue()
        mac = None

        def register(fd, read):
            nonlocal mac
            if fd == 21:
                mac = read.__self__

        def deliver(raw):
            if mac is None:
                incoming.put_nowait((raw, PEER))
            else:
                loop.call_soon(mac._input, raw)

        left, right = doc.fixture.pair()
        right._peer = PEER
        right._sock = Mock()
        right._sock.getpeername.return_value = PEER
        right._sock.getsockname.return_value = (LINK.address, 12345)
        right.close, right._check = Mock(), Mock()
        self.links = [LINK]
        self.model = engine.Engine()
        self.model.name = 'anDrop'
        self.session = self.model.session = dict(id='local', direction='receive', protocol='lyra', central='')
        self.states = []
        self.prompt = asyncio.Event()
        self.reader = asyncio.StreamReader()
        server, conn, writer = Mock(), Mock(), Mock()
        server.getsockname.return_value = (LINK.address, 12347)
        conn.getsockname.return_value = server.getsockname.return_value
        self.accept = AsyncMock(return_value=(conn, PEER))
        sockets = SimpleNamespace(socket=Mock(return_value=server), AF_INET=2, SOCK_STREAM=1)

        def event(kind, **data):
            if kind == 'transfer':
                self.states.append(data)
                if data['state'] == 'request':
                    self.prompt.set()

        async def datagram(*args):
            return await incoming.get()

        with (tempfile.TemporaryDirectory() as dest, patch.object(engine, 'emit', event),
              patch.object(rx, 'interfaces', return_value=self.links),
              patch.object(kcp, '_bound', return_value=rx_sock) as bound,
              patch.object(loop, 'add_reader', register), patch.object(loop, 'remove_reader'),
              patch.object(loop, 'sock_recvfrom', datagram), patch.object(rx, 'socket', sockets),
              patch.object(rx, 'bind_interface'), patch.object(loop, 'sock_accept', self.accept),
              patch.object(asyncio, 'open_connection', AsyncMock(return_value=(self.reader, writer)))):
            self.dest = Path(dest)
            self.model.destination = dest
            self.media = kcp.LyraKCP(tx_sock)
            tx_sock.send.side_effect = deliver
            rx_sock.send.side_effect = lambda raw: loop.call_soon(self.media._input, raw)
            self.task = asyncio.create_task(rx.receive(self.model, event, LINK, PEER[0],
                                                       '01020304', right, self.session))
            try:
                phone = await Phone.open(left)
                self.phone = phone
                sync = fields(fields(fields(right.sent[0][4:])[2])[2])
                self.assertEqual((sync[1], sync[2]), (0x170001, 2))
                info = fields(sync[4])
                self.assertEqual(info[3], 256)
                self.assertEqual(fields(info[2]), {2: b'01020304', 5: 21, 6: b'anDrop'})
                self.assertEqual(phone.negotiated, {1: 10000, 2: 48, 5: b''})
                self.assertEqual(phone.reply, {2: pb((1, 2), (2, b'com.takeruf.anDrop'), (6, 1)), 3: 1})
                self.assertTrue(phone.header)
                self.assertEqual(phone.prefix, b'\1\1')
                token = phone.port[2]
                self.assertTrue(0 < token <= 0x3fffffff)
                self.assertEqual(phone.port, {1: 13, 2: token, 3: 12346, 5: 1})
                bound.assert_called_once_with(LINK, guest.socket.SOCK_DGRAM)
                self.cipher = AESGCM(phone.key)
                await self.media.send(tx.frame(0, tx.integer(0, token), tx.integer(1, 1),
                                               tx.integer(2, 0xff00)))
                self.assertTrue(await self.media.receive() ==
                                tx.frame(4, tx.integer(0, token), tx.integer(1, 0xff00)))
                rx_sock.connect.assert_called_once_with(PEER)
                hello = await self.event(1)
                self.assertEqual([tx.number(hello, i) for i in range(4)], [0, 1, 0, 12347])
                self.assertEqual((tx.number(hello, 5, 1), tx.number(hello, 6, 1)), (1, 0))
                self.file_cipher = AESGCM(tx.value(hello, 4))
                self.accept.assert_not_called()
                yield
                await self.task
                right.close.assert_called_once()
                rx_sock.close.assert_called_once()
                self.assertFalse(self.model.decisions)
                self.assertIsNone(self.model.session)
            finally:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
                self.media.close()

    async def post(self, raw):
        await self.media.send(packet(self.cipher, wrap(raw)))

    async def event(self, expected):
        data = await self.media.receive()
        self.assertTrue(data[:8] == struct.pack('!HHI', 0x8258, len(data), 1))
        plain = self.cipher.decrypt(data[8:20], data[20:], None)
        branch, outer = tx.parse_frame(plain)
        self.assertEqual(branch, 1)
        kind, row = tx.parse_frame(tx.value(outer, 0))
        self.assertEqual(kind, expected)
        return row

    async def decide(self, accept):
        await self.prompt.wait()
        self.accept.assert_not_called()
        self.model.decisions['local'].set_result(accept)
        choice = await self.event(2)
        self.assertEqual(tx.number(choice, 0), 1)
        self.assertEqual(fields(tx.value(choice, 1)),
                         {1: 2, 2: pb((1, 1), (3, int(not accept))), 3: 1})

    async def stream(self, start, stream_id, data, serial):
        await self.post(start)
        mode = await self.event(4)
        self.assertEqual([tx.number(mode, n) for n in range(3)], [serial, stream_id, 1])
        if data:
            self.reader.feed_data(tx.encode_chunk(self.file_cipher, stream_id, 0, data))
        self.reader.feed_data(tx.encode_chunk(self.file_cipher, stream_id, len(data), b''))
        end = await self.event(5)
        self.assertEqual([tx.number(end, n) for n in range(3)], [serial + 1, stream_id, 1])

    async def test_batch_reoffer_and_receipt(self):
        async with asyncio.timeout(4), self.connected():
            offer = doc.manifest(doc.item(), doc.item(b'two.pdf', 0, b'2'))
            await self.post(doc.packet(1, offer))
            await self.decide(True)
            await self.post(doc.packet(2, offer))
            await self.stream(doc.stream(), 19, b'anDropFixture', 2)
            await self.stream(doc.start(b'2', b'two.pdf', 0, 20), 20, b'', 4)
            self.assertFalse(list(self.dest.glob('*.pdf')))
            await self.post(doc.finish())
            reply = await self.event(2)
            self.assertEqual(tx.number(reply, 0), 6)
            self.assertEqual(fields(tx.value(reply, 1)), {1: 8, 2: pb((1, 1), (3, 0)), 3: 1})
            await self.task
            self.assertEqual([r['state'] for r in self.states].count('request'), 1)
            self.assertEqual(self.states[-1]['state'], 'complete')
            self.assertEqual((self.dest / 'doc.pdf').read_bytes(), b'anDropFixture')
            self.assertEqual((self.dest / 'two.pdf').read_bytes(), b'')
            self.accept.assert_awaited_once()

    async def test_withdraw_during_manual_approval(self):
        async with asyncio.timeout(4), self.connected():
            await self.post(doc.packet(1, doc.offer()))
            await self.prompt.wait()
            beat = pb((1, 17), (2, 23))
            await self.phone._physical(4, beat)
            kind, reply = await self.phone._frame()
            self.assertEqual(kind, 1)
            self.assertEqual(fields(fields(fields(reply)[2])[2]), {2: 5, 7: beat})
            await self.post(tx.business(2, 3, (1, 1)))
            await self.task
            self.assertEqual(self.states[-1]['state'], 'cancelled')
            self.assertFalse(self.media._messages)
            self.accept.assert_not_called()
            self.assertFalse(list(self.dest.iterdir()))

    async def test_decline_never_accepts_tcp(self):
        async with asyncio.timeout(4), self.connected():
            await self.post(doc.packet(1, doc.offer()))
            await self.decide(False)
            await self.task
            self.assertEqual(self.states[-1]['state'], 'declined')
            self.accept.assert_not_called()

    async def test_physical_close_withdraws_outstanding_prompt(self):
        async with asyncio.timeout(4), self.connected():
            await self.post(doc.packet(1, doc.offer()))
            await self.prompt.wait()
            await self.phone._write_logical(4, pb((1, 1)))
            await self.task
            self.assertEqual(self.states[-1]['state'], 'failed')
            self.assertFalse(self.model.decisions)
            self.accept.assert_not_called()
            self.assertFalse(list(self.dest.iterdir()))

    async def test_trusted_only_before_offer_prevents_prompt(self):
        async with asyncio.timeout(4), self.connected():
            self.model.trusted_only = True
            await self.post(doc.packet(1, doc.offer()))
            await self.task
            self.assertFalse(self.prompt.is_set())
            self.assertEqual(self.states[-1]['state'], 'cancelled')
            self.accept.assert_not_called()
            self.assertFalse(list(self.dest.iterdir()))

    async def test_withdraw_while_tcp_is_pending(self):
        async with asyncio.timeout(4), self.connected():
            started = asyncio.Event()

            async def wait(*args):
                started.set()
                await asyncio.Event().wait()

            self.accept.side_effect = wait
            await self.post(doc.packet(1, doc.offer()))
            await self.decide(True)
            await started.wait()
            await self.post(tx.business(2, 3, (1, 1)))
            await self.task
            self.assertEqual(self.states[-1]['state'], 'cancelled')
            self.assertFalse(list(self.dest.iterdir()))

    async def test_loss_after_publish_keeps_verified_file(self):
        async with asyncio.timeout(4), self.connected():
            await self.post(doc.packet(1, doc.offer()))
            await self.decide(True)
            await self.stream(doc.stream(), 19, b'anDropFixture', 2)
            with patch.object(guest.GuestLane, 'drain', side_effect=ConnectionError):
                await self.post(doc.finish())
                await self.task
            self.assertEqual(self.states[-1]['state'], 'failed')
            self.assertEqual(len(self.states[-1]['files']), 1)
            self.assertEqual((self.dest / 'doc.pdf').read_bytes(), b'anDropFixture')

    async def test_route_change_before_decision(self):
        async with asyncio.timeout(4), self.connected():
            await self.post(doc.packet(1, doc.offer()))
            await self.prompt.wait()
            self.links.clear()
            self.model.decisions['local'].set_result(True)
            await self.task
            self.assertEqual(self.states[-1]['state'], 'failed')
            self.accept.assert_not_called()
            self.assertFalse(self.media._messages)


class LaneTests(unittest.IsolatedAsyncioTestCase):
    def test_sdk_session_binding(self):
        info = {1: 123, 2: 1, 3: 456, 4: bytes(32)}
        self.assertTrue(guest.port_parameters(info, 456, None) == (bytes(32), 123))
        self.assertTrue(guest.port_parameters(info, 999, pb(*info.items())) == (bytes(32), 123))
        bad = [None, b'', b'x' * 97]
        for change in ({1: 321}, {2: 2}, {3: 987}, {4: bytes([1]) * 32}):
            bad.append(pb(*(info | change).items()))
        for inline in bad:
            with self.assertRaises(ValueError):
                guest.port_parameters(info, 999, inline)
        for change in ({1: 0}, {2: 2}, {3: 0}, {4: bytes(31)}):
            with self.assertRaises(ValueError):
                guest.port_parameters(info | change, 456, None)

    async def test_association_filters_source_port_token_and_first_segment(self):
        def hello(token, seq=0):
            data = tx.frame(0, tx.integer(0, token))
            return kcp._HEADER.pack(kcp._CONV, 81, 0, 128, 0, seq, 0, len(data)) + data

        valid = hello(10)
        events = [(valid, (LINK.address, 54321)), (valid, (PEER[0], 80)),
                  (hello(11), PEER), (hello(10, 1), PEER), (valid[:-1], PEER), (valid, PEER)]
        read = AsyncMock(side_effect=events)
        with patch.object(asyncio.get_running_loop(), 'sock_recvfrom', read):
            raw, sender, _ = await guest._association(Mock(), PEER[0], 10)
        self.assertTrue(raw == valid and sender == PEER)
        self.assertEqual(read.await_count, len(events))

    def lane(self, packets, cipher):
        link = Mock(receive=AsyncMock(side_effect=packets), received_at=3)
        physical = SimpleNamespace(_frame=asyncio.Event().wait, _destination=doc.fixture.APPLE)
        lane = guest.GuestLane(link, cipher, physical)
        self.addAsyncCleanup(lane.close)
        return lane

    async def test_fragment_order_authentication_and_short_header(self):
        cipher = AESGCM(secrets.token_bytes(32))
        data = wrap(doc.stream())
        a = packet(cipher, data[:15], 0, 2)
        b = packet(cipher, data[15:], 1, 2)
        c = packet(cipher, data, short=True)
        lane = self.lane([a[:2], a[2:] + b + c], cipher)
        self.assertTrue(await lane.receive() == doc.stream())
        self.assertTrue(await lane.receive() == doc.stream())
        for bad in ([b], [a, packet(cipher, data[15:], 1, 3)], [a, a],
                    [c[:-1] + bytes([c[-1] ^ 1])]):
            with self.assertRaises((ValueError, InvalidTag)):
                await self.lane(bad, cipher).receive()

    async def test_photo_multipart_and_large_nested_preview(self):
        cipher = AESGCM(secrets.token_bytes(32))
        preview = pb((1, bytes(90000)))
        item = doc.item(b'photo.jpg', 123, b'id', b'image/jpeg', pb((10, preview)))
        raw = doc.manifest(item)

        def part(serial, piece, more):
            msg = tx.frame(2, tx.integer(0, serial), tx.node(5, 1, piece),
                           tx.node(1, 2, bytes([more])))
            return packet(cipher, wrap(msg))

        a, b = part(8, raw[:60000], 1), part(8, raw[60000:], 0)
        offer = await self.lane([a, b], cipher).invitation()
        _, _, files, total = rx.manifest(offer)
        self.assertTrue(files[b'id'].has_preview)
        self.assertEqual(total, 123)
        with self.assertRaises(ValueError):
            await self.lane([a, part(9, raw[60000:], 0)], cipher).invitation()
        with self.assertRaises(ValueError):
            guest.offer_fields(raw + pb((1, 1)))
        with self.assertRaises(ValueError):
            guest.offer_fields(bytes(1024**2 + 1))
