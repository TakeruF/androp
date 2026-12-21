# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic MiShare order probes. No sockets or positive consent decisions."""
import asyncio
import base64
import hashlib
from itertools import repeat
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/research/xiaomi-lyra-route"), str(ROOT / "Sources")]
try:
    import engine
    import lyra_advertise
    import lyra_receive as rx
    import lyra_transfer as tx
    from lyra_channel import LyraChannel, fields
    from xiaomi_fixture import _fields as proto
finally:
    del sys.path[:2]

if __package__:
    from .test_lyra_channel import ShareClient, pair
else:
    from test_lyra_channel import ShareClient, pair


APPLE = b"com.xiaomi.hyperConnect:miLyraShareTransfer"
ANDROID = b"com.miui.mishare.connectivity:miLyraShareTransfer"
JOB = b"00000000-0000-4000-8000-000000000022"
TAG = b"00000000-0000-4000-8000-000000000023"
PHONE = proto((2, b"12345678"), (5, 1), (6, b"Fixture"))


def offer(*, name=b"doc.pdf", size=13, mime=b"application/pdf", request=1, job=JOB):
    # T1.H.a(false): neither preview nor hash for this ordinary document.
    item = proto((1, name), (2, size), (3, TAG), (5, mime), (6, 123), (7, 456))
    body = proto((1, request), (2, b"Fixture"), (3, job), (5, item))
    return proto((1, 1), (2, body))  # P1.d.c omits the outer version.


def packet(serial, envelope):
    return tx.frame(2, tx.integer(0, serial), tx.node(5, 1, envelope), tx.node(1, 2, b"\0"))


def stream():
    # Packet.fromFileStream declares -1. Stream index and file UUID are distinct.
    return tx.frame(3, tx.integer(0, 3), tx.integer(1, 19), tx.length(2, 2**64 - 1),
                    tx.node(5, 3, b""), tx.node(5, 4, b"doc.pdf"), tx.node(5, 5, TAG))


class PhoneSync:
    async def _sync(self, server, device):
        await super()._sync(server, PHONE)


class PhoneSender(PhoneSync, ShareClient):
    async def _negotiate(self, server):
        # The API timeout is 15 s on K90. Projection onto field 1 is synthetic.
        request = proto((1, 15000), (2, 48), (4, self.destination))
        await self._write_logical(5, request)
        self.negotiated = await self._logical(5)


class PhoneReceiver(PhoneSync, LyraChannel):
    """Only the sync device type changes. No claim to a vendor app identity."""


class LocalShare(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine, "emit"))
        self.engine = engine.Engine()
        self.engine.destination = str(self.folder)

    async def test_phone_sync_to_both_destinations_stops_at_real_decision(self):
        txt = lyra_advertise._txt(12345, "01020304", "Lab")
        ad = base64.b64decode(txt[1:1 + txt[0]].removeprefix(b"AppData="), validate=True)
        self.assertEqual(ad[2:7], bytes.fromhex("1501020304"))
        for destination, detail in ((APPLE, "lan_lyra_dest_apple"), (ANDROID, "lan_lyra_dest_android")):
            with self.subTest(destination=destination):
                class Client(PhoneSender):
                    """Scope the destination to one synthetic session."""

                Client.destination = destination
                left, right = pair()
                diagnostics = []
                async with asyncio.timeout(3):
                    phone, mac = await asyncio.gather(
                        Client.open(left), LyraChannel.accept(right, device_id="01020304",
                                                             on_diagnostic=diagnostics.append))
                    self.assertEqual(diagnostics, [detail])
                    self.assertEqual(phone.negotiated[4], destination)
                    sync = fields(fields(fields(right.sent[0][4:])[2])[2])[4]
                    device = fields(fields(sync)[2])
                    # This synthetic session uses the independent legacy channel.
                    # Its original type remains 14; the guest responder advertises 21.
                    self.assertEqual(device[5], 14)
                    self.assertEqual(int(device[2], 16), int.from_bytes(ad[3:7]))
                    session = dict(protocol="lyra", id="local", direction="receive", central="fixture")
                    self.engine.session = session
                    verify = AsyncMock(side_effect=AssertionError("unexpected approval"))
                    async with tx.control(mac) as incoming, tx.control(phone) as outgoing:
                        await outgoing.send(packet(1, offer()))
                        task = asyncio.create_task(rx.receive_files(
                            self.engine, session, incoming, None, None, tx.Stages(session), [], verify))
                        try:
                            while not self.engine.decisions and not task.done():
                                await asyncio.sleep(0)
                            self.assertEqual((session["state"], session["count"], session["total"]),
                                             ("request", 1, 13))
                            self.assertTrue(left.inbox.empty())
                            self.engine.decisions["local"].set_result(False)
                            with self.assertRaises(tx.Declined):
                                await task
                            self.assertEqual(await outgoing.message(2), {1: 1, 3: 1})
                        finally:
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                    verify.assert_not_awaited()
                    self.assertFalse(self.engine.decisions)
                    self.assertEqual(list(self.folder.iterdir()), [])

    async def test_mac_sender_rejects_early_completion_and_wrong_request_before_data(self):
        path = self.folder / "doc.pdf"
        path.write_bytes(b"anDropFixture")
        # Native proto3 bodies, independently encoded. No positive response.
        for response, error in (("0802120408011801", tx.Declined), ("0802120408021801", ValueError),
                                ("080812020801", ValueError)):
            with self.subTest(response=response):
                left, right = pair()
                async with asyncio.timeout(3):
                    mac, phone = await asyncio.gather(LyraChannel.open(left), PhoneReceiver.accept(right))
                    self.assertEqual(phone._destination, ANDROID)
                    lane = Mock()
                    lane.write.side_effect = AssertionError("no bytes before consent")
                    target = SimpleNamespace(host="memory", interface="memory", scope=0)
                    session = dict(id="local", direction="send")
                    stage = tx.Stages(session)
                    params = tx.frame(1, tx.integer(3, 12345), tx.node(5, 4, AESGCM.generate_key(128)),
                                      tx.node(1, 5, b"\1"))
                    with patch.object(tx, "open_stream", new=AsyncMock(return_value=lane)):
                        async with tx.control(phone) as peer:
                            await peer.send(params)
                            task = asyncio.create_task(tx.send_files(
                                self.engine, session, target, mac, tx.sources([path]), stage))
                            try:
                                body = await peer.message(1)
                                self.assertEqual((body[1], body[7]), (1, b"android.intent.action.SEND"))
                                self.assertEqual(fields(body[5][0]), {1: b"doc.pdf", 2: 13, 3: b"1",
                                                                     5: b"application/pdf"})
                                await peer.send(packet(1, bytes.fromhex(response)))
                                with self.assertRaises(error):
                                    await task
                            finally:
                                task.cancel()
                                await asyncio.gather(task, return_exceptions=True)
                    self.assertEqual((stage.step, session["state"]), ("approval", "waiting"))
                    lane.write.assert_not_called()
                    lane.close.assert_called_once()

    async def test_stream_terminator_at_zero_exact_chunk_and_one_byte_over(self):
        # Only the stream codecs operate here, outside any share session.
        for size in (0, tx.CHUNK, tx.CHUNK + 1):
            with self.subTest(size=size):
                path = self.folder / f"sample-{size}.bin"
                content = (bytes(range(256)) * (size // 256 + 1))[:size]
                path.write_bytes(content)
                source, = tx.sources([path])
                cipher = AESGCM(AESGCM.generate_key(128))
                reader = asyncio.StreamReader()
                writer = SimpleNamespace(write=reader.feed_data, drain=AsyncMock())
                pending = asyncio.get_running_loop().create_future()
                try:
                    await tx._stream(source, 19, repeat(writer), cipher, lambda _: None, pending)
                finally:
                    pending.cancel()
                reader.feed_eof()
                digest = hashlib.sha256(content).hexdigest()
                item = rx.File(path.name, size, digest, "application/octet-stream")
                saved = self.folder / f"readback-{size}.bin"
                self.assertEqual(await rx._save(reader, cipher, 19, item, saved, lambda _: None), digest)
                self.assertEqual(saved.read_bytes(), content)
                self.assertTrue(reader.at_eof())
                self.assertEqual(writer.drain.await_count, (size + tx.CHUNK - 1) // tx.CHUNK + 1)


class NativeOrder(unittest.IsolatedAsyncioTestCase):
    async def test_generic_stream_read_cannot_authorize_a_second_offer(self):
        # Only receive_files can opt in after consent (test_lyra_reoffer).
        for label, second in (("direct", None), ("repeat", offer()), ("size", offer(size=14)),
                              ("name", offer(name=b"other.pdf")), ("request", offer(request=2)),
                              ("job", offer(job=b"other")), ("mime", offer(mime=b"text/plain"))):
            with self.subTest(case=label):
                source, sink = pair()
                initial = packet(1, offer())
                trace = [stream()] if second is None else [packet(2, second), stream()]
                for raw in [initial, *trace]:
                    await source.send(raw)
                async with tx.control(sink) as control:
                    first = rx.manifest(await control.message(1))
                    self.assertEqual((first[0], first[1], list(first[2]), first[3]), (1, JOB, [TAG], 13))
                    if second is not None:
                        with self.assertRaisesRegex(ValueError, "Invalid MiShare message"):
                            await control.receive(3)
                        self.assertEqual(sink.inbox.qsize(), 1)
                    else:
                        self.assertEqual(tx.value(await control.receive(3), 5), TAG)
                self.assertFalse(sink.sent)

    def test_file_info_repeated_thumbnails_are_distinct_from_repeated_files(self):
        # FileInfo.thumbInfo is repeated (field 10). An ordinary document has none.
        item = proto((1, b"doc.pdf"), (2, 13), (3, TAG))
        thumb = proto((10, proto((1, b"fixture"), (2, 1))))
        for count in range(4):
            raw = item + thumb * count
            schema = fields(raw, repeated=(10,))
            self.assertEqual(len(schema.pop(10, [])), count)
            self.assertEqual(schema, {1: b"doc.pdf", 2: 13, 3: TAG})
            body = {1: 1, 3: JOB, 5: [raw]}
            self.assertEqual(rx.manifest(body)[3], 13)
            if count > 1:
                # The generic singular parser must stay strict. FileInfo can opt
                # in to repeated tag 10 without relaxing size or ID validation.
                with self.assertRaises(ValueError):
                    fields(raw)
                with self.assertRaises(ValueError):
                    rx.manifest({**body, 5: [raw + proto((3, b"other"))]})
