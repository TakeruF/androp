# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Lyra sessions only. No radio, network, credentials or user files."""

import asyncio
from pathlib import Path
import plistlib
import secrets
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Sources"))
from lyra_channel import MAX_PAYLOAD, LyraChannel, LyraChannelError, bundle_id, fields, pb, valid_opening


SERVICE = b"com.miui.mishare.connectivity:miLyraShareTransfer"
APPLE_SERVICE = b"com.xiaomi.hyperConnect:miLyraShareTransfer"
DESTINATIONS = ((SERVICE, "lan_lyra_dest_android"), (APPLE_SERVICE, "lan_lyra_dest_apple"))
TRACE = ["lyra_sync", "lyra_negotiate", "lyra_key_agree", "lyra_service",
         "lyra_proxy", "lyra_channel"]


class MemoryLink:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.sent = []
        self.split = False

    async def send(self, data):
        self.sent.append(data)
        if self.split:
            self.peer.inbox.put_nowait(data[:2])
            data = data[2:]
        self.peer.inbox.put_nowait(data)

    async def receive(self):
        return await self.inbox.get()


def pair():
    left, right = MemoryLink(), MemoryLink()
    left.peer, right.peer = right, left
    return left, right


def mesh(prefix, body):
    return bytes([prefix, 4]) + struct.pack(">H", len(body) + 4) + body


def physical(op, payload):
    return mesh(9, pb((2, pb((2, pb((2, op), (op + 2, payload)))))))


def logical(slot, peer, full, body, encrypted=0):
    return mesh(17, pb((2, pb((1, pb((1, slot), (2, peer), (3, full),
                                      (4, encrypted), (5, body)))))))


def outer(message):
    return fields(fields(fields(message[4:])[2])[1])


class ShareClient(LyraChannel):
    """Synthetic sender that addresses a chosen service on the receiver."""
    destination = APPLE_SERVICE
    platform = 1

    async def _negotiate(self, server):
        await self._write_logical(5, pb((2, 48), (4, self.destination)))
        self.negotiated = await self._logical(5)

    async def _service(self, server, identity):
        info = fields(identity)
        info[1] = self.platform
        request = pb((1, 1), (2, self.destination), (3, pb(*info.items())),
                     (4, 48), (5, 10000), (6, 128))
        await self._write_logical(1, request)
        self.service_reply = await self._logical(2)
        await self._write_logical(3, pb((1, 0)))


class ProtobufTests(unittest.TestCase):
    def test_read_host_identity_from_embedded_engine(self):
        with tempfile.TemporaryDirectory() as temp:
            host = Path(temp) / "Contents"
            host.mkdir()
            exe = host / "Resources" / "Engine" / "anDropEngine"
            with patch.object(sys, "executable", str(exe)), patch.object(sys, "frozen", True, create=True):
                path = host / "Info.plist"
                path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.takeruf.anDrop.beta"}))
                self.assertEqual(bundle_id(), "com.takeruf.anDrop.beta")
                path.write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.unrelated.app"}))
                with self.assertRaises(ValueError):
                    bundle_id()

    def test_message_and_repeated_files(self):
        encoded = pb((1, 300), (2, b"one"), (2, b"two"), (3, None))
        self.assertEqual(encoded, b"\x08\xac\x02\x12\x03one\x12\x03two")
        self.assertEqual(fields(encoded, repeated=(2,)), {1: 300, 2: [b"one", b"two"]})
        self.assertRaises(ValueError, fields, encoded)

    def test_truncation_overflow_and_invalid_wires(self):
        for bad in (b"\x08", b"\x12\x04xy", b"\x08\x80\x00", b"\0\0",
                    b"\x08" + b"\xff" * 9 + b"\x02", b"\x0b", b"\x09", b"\x0d",
                    pb((1, 1), (1, 2)), b"\x08\0" * 1025, bytes(65536)):
            self.assertRaises(ValueError, fields, bad)
        self.assertRaises(ValueError, fields, b"\x08\0" * 1025, repeated=(1,))
        self.assertRaises(ValueError, pb, (1, -1))
        self.assertRaises(ValueError, pb, (1, 1 << 64))

    def test_first_segment_filter(self):
        head = bytes.fromhex("0904002912")
        self.assertTrue(valid_opening(head))
        for bad in (head[:4], b"\x11" + head[1:], head[:-1] + b"\x0a",
                    bytes.fromhex("0904000012"), bytes.fromhex("0904ffff12")):
            self.assertFalse(valid_opening(bad))


class ChannelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.left, self.right = pair()

    async def connect(self):
        tx, rx = [], []
        channels = await asyncio.wait_for(asyncio.gather(
            LyraChannel.open(self.left, device_id="01020304", on_stage=tx.append),
            LyraChannel.accept(self.right, on_stage=rx.append)), 2)
        self.assertEqual(tx, TRACE)
        self.assertEqual(rx, TRACE)
        return channels

    async def test_full_duplex_fragmented_and_joined_kcp(self):
        self.left.split = self.right.split = True
        sender, receiver = await self.connect()
        self.left.split = self.right.split = False
        self.assertTrue(valid_opening(self.left.sent[0]))
        self.assertIn(b"01020304", self.left.sent[0])
        self.assertIn(b"anDrop", self.left.sent[0])
        self.assertFalse(any(b"com.takeruf.anDrop" in p for p in self.left.sent))
        data = b"invitation only after acceptance"
        await sender.send(data)
        await sender.send(b"second")
        first, second = await self.right.receive(), await self.right.receive()
        self.assertNotIn(data, first)
        self.right.inbox.put_nowait(first + second)
        self.assertEqual(await receiver.receive(), data)
        self.assertEqual(await receiver.receive(), b"second")
        for size in (1, 32768, MAX_PAYLOAD):
            await receiver.send(bytes(size))
            self.assertEqual(await sender.receive(), bytes(size))
        for invalid in (b"", bytes(MAX_PAYLOAD + 1), "not bytes"):
            with self.assertRaises(LyraChannelError):
                await sender.send(invalid)

    async def test_heartbeat_and_replay_fail_closed(self):
        sender, receiver = await self.connect()
        await self.left.send(physical(4, pb((1, 123), (2, 9))))
        await sender.send(b"once")
        packet = self.left.sent[-1]
        self.assertEqual(await receiver.receive(), b"once")
        ack = fields(fields(fields(self.right.sent[-1][4:])[2])[2])
        self.assertEqual(ack[2], 5)
        self.assertEqual(fields(ack[7])[3], 123)
        await self.left.send(packet)
        with self.assertRaisesRegex(LyraChannelError, "^lyra_channel$"):
            await receiver.receive()
        with self.assertRaisesRegex(LyraChannelError, "^lyra_closed$"):
            await receiver.send(b"stop")

    async def test_unprotected_or_modified_payload_rejected(self):
        for change in ("plaintext", "tag", "slot", "truncated"):
            self.left, self.right = pair()
            sender, receiver = await self.connect()
            await sender.send(b"fixture")
            packet = await self.right.receive()
            if change == "plaintext":
                packet = mesh(41, packet[4:5] + b"\0" + packet[5:])
            elif change == "slot":
                packet = packet[:4] + b"\x7f" + packet[5:]
            elif change == "tag":
                packet = packet[:-1] + bytes([packet[-1] ^ 1])
            else:
                packet = mesh(33, packet[4:6])
            await self.left.send(packet)
            with self.assertRaisesRegex(LyraChannelError, "^lyra_channel$"):
                await receiver.receive()

    async def reject_negotiation(self, packet, expected):
        left, right = pair()
        device = pb((2, b"ABCD0123"), (5, 1))
        await left.send(physical(1, pb((1, 22), (2, device), (3, 128))))
        await left.send(packet)
        stages, details = [], []
        with self.assertRaisesRegex(LyraChannelError, "^lyra_negotiate$"):
            await asyncio.wait_for(LyraChannel.accept(right, on_stage=stages.append, on_diagnostic=details.append), 1)
        self.assertEqual(stages, ["lyra_sync", "lyra_negotiate"])
        self.assertEqual(details, expected)
        self.assertEqual(len(right.sent), 1)  # Only the physical sync response.

    async def test_service_mode_and_endpoint_binding(self):
        for service, detail in DESTINATIONS:
            for trust in (None, 16, 64):
                sync = pb((2, trust), (4, service))
                await self.reject_negotiation(logical(3, 0, 7, pb((1, 5), (6, sync))),
                                              [detail, "lan_lyra_trust_mismatch"])
        for service in (None, b"", b"unused", APPLE_SERVICE.lower(), APPLE_SERVICE + b"\0",
                        SERVICE + b".other", SERVICE.split(b":")[1]):
            sync = pb((2, 48), (4, service))
            detail = "lan_lyra_dest_other" if service else "lan_lyra_dest_missing"
            await self.reject_negotiation(logical(3, 0, 7, pb((1, 5), (6, sync))), [detail])

    async def test_networking_is_only_a_rejected_logical_sync_destination(self):
        networking = b"00150323"

        async def reject(sync, detail):
            await self.reject_negotiation(logical(3, 0, 7, pb((1, 5), (6, sync))), [detail])

        for trust in (16, 48):
            await reject(pb((2, trust), (4, networking)), "lan_lyra_dest_networking")
        for other in (b"00150322", networking[1:], networking + b"\0", b" " + networking,
                      networking + networking, APPLE_SERVICE + networking, networking + SERVICE):
            with self.subTest(other=other):
                await reject(pb((2, 16), (4, other)), "lan_lyra_dest_other")
        await reject(pb((2, 16), (5, networking)), "lan_lyra_dest_missing")
        await reject(pb((2, 16), (4, 150323)), "lan_lyra_negotiation_invalid")
        await reject(pb((2, 16), (4, networking), (4, networking)), "lan_lyra_negotiation_invalid")
        request = pb((2, networking), (4, 48), (6, 128))
        await self.reject_negotiation(logical(3, 0, 7, pb((1, 1), (2, request))), ["lan_lyra_frame_mismatch"])

    async def test_malformed_negotiation_diagnostics(self):
        sync = pb((2, 48), (4, APPLE_SERVICE))
        body = pb((1, 5), (6, sync))
        for packet in (logical(0, 0, 7, body), logical(3, 9, 7, body), logical(3, 0, 0, body)):
            await self.reject_negotiation(packet, ["lan_lyra_slot_mismatch"])
        for packet in (mesh(33, body), logical(3, 0, 7, body, 1),
                       logical(3, 0, 7, pb((1, 6), (7, sync)))):
            await self.reject_negotiation(packet, ["lan_lyra_frame_mismatch"])
        for invalid in (b"\x08", sync + pb((4, SERVICE)), pb((2, 48), (4, 1))):
            await self.reject_negotiation(logical(3, 0, 7, pb((1, 5), (6, invalid))),
                                          ["lan_lyra_negotiation_invalid"])

    async def test_early_service_request_only_at_first_logical_frame(self):
        for service, detail in DESTINATIONS:
            request = pb((1, 1), (2, service), (3, b"private"), (4, 48), (5, 10000), (6, 128), (7, 1))
            body = pb((2, request), (1, 1))  # Field order is immaterial.
            packet = logical(255, 0, 0xffffffff, body)
            expected = ["lan_lyra_before_logical_sync_service_request", "lan_lyra_frame_mismatch"]
            await self.reject_negotiation(packet, expected)
            minimal = pb((1, 1), (2, pb((2, service), (4, 48), (6, 128))))
            await self.reject_negotiation(logical(1, None, 1, minimal, None), expected)
            for invalid in (logical(0, 0, 7, body), logical(256, 0, 7, body), logical(3, 1, 7, body),
                            logical(3, 0, 0, body), logical(3, 0, 1 << 32, body)):
                await self.reject_negotiation(invalid, ["lan_lyra_slot_mismatch"])
            await self.reject_negotiation(logical(3, 0, 7, body, 1), ["lan_lyra_frame_mismatch"])
            for broken in (body[:-1], body + pb((1, 1)), body + pb((2, request))):
                await self.reject_negotiation(logical(3, 0, 7, broken), ["lan_lyra_negotiation_invalid"])

            # Neither physical sync nor the later key-agreement step expects LogicalSync.
            for after_sync in (False, True):
                left, right = pair()
                if after_sync:
                    await left.send(physical(1, pb((1, 22), (2, pb((5, 1))), (3, 128))))
                    await left.send(logical(255, 0, 0xffffffff, pb((1, 5), (6, pb((2, 48), (4, service))))))
                await left.send(logical(255, 128 if after_sync else 0, 0xffffffff, body))
                details = []
                with self.assertRaises(LyraChannelError) as raised:
                    await asyncio.wait_for(LyraChannel.accept(right, on_diagnostic=details.append), 1)
                self.assertEqual(raised.exception.stage, "lyra_key_agree" if after_sync else "lyra_sync")
                prior = [detail] if after_sync else []
                self.assertEqual(details, prior + ["lan_lyra_frame_mismatch"])
                self.assertEqual(len(right.sent), 2 if after_sync else 0)

    async def test_ambiguous_early_payloads_keep_original_error(self):
        valid = {2: SERVICE, 4: 48, 5: 15000, 6: 128}
        request = pb(*valid.items())
        bodies = [pb((1, 1), (2, pb(*(valid | change).items()))) for change in (
            {1: b"wrong wire"}, {1: 2}, {2: None}, {2: b""}, {2: b"private"}, {3: 1}, {4: None},
            {4: 16}, {4: 1 << 32}, {5: b"wrong wire"}, {6: None}, {6: 256}, {7: 0}, {7: b"wrong wire"}, {8: 1})]
        bodies.extend(pb((1, 1), (2, value)) for value in (
            7, request[:-1], request + pb((4, 48)), request + b"\x0d" + bytes(4), b"\x08\x80\x00"))
        bodies.extend((
            pb((1, b"\x01"), (2, request)), pb((1, 1), (2, request), (6, b"")),
            pb((1, 2), (3, pb((1, b"private")))), pb((1, 3), (4, pb((1, 1 << 32)))),
            pb((1, 4), (5, pb((1, 1), (2, b"private")))), pb((1, 6), (7, pb((1, 1), (2, 2)))),
            pb((1, 6), (7, pb((1, 1), (2, b"")))), pb((1, 99), (100, request))))
        for index, body in enumerate(bodies):
            with self.subTest(index=index):
                await self.reject_negotiation(logical(1, 0, 1, body), ["lan_lyra_frame_mismatch"])

        body = pb((1, 1), (2, request))
        extra = pb((9, 1))
        frame = pb((1, 1), (3, 1), (5, body))
        for wire in (pb((2, pb((1, frame + extra)))), pb((2, pb((1, frame)) + extra)),
                     pb((2, pb((1, frame)))) + extra):
            await self.reject_negotiation(mesh(17, wire), ["lan_lyra_frame_mismatch"])

    async def test_receiver_rechecks_service_capability_and_route_after_key_agreement(self):
        class AlternateClient(ShareClient):
            async def _service(self, server, identity):
                envelope = {1: 1, 2: self.destination, 3: identity, 4: 48, 5: 10000, 6: 128}
                envelope.update(change)
                await self._write_logical(1, pb(*envelope.items()))
                raise RuntimeError("test client done")

        for service, detail in DESTINATIONS:
            AlternateClient.destination = service
            other = SERVICE if service == APPLE_SERVICE else APPLE_SERVICE
            for change, errors in (
                    ({2: other}, ["lan_lyra_service_mismatch"]),
                    ({2: None}, ["lan_lyra_service_mismatch"]),
                    ({2: b"00150323"}, ["lan_lyra_service_mismatch"]),
                    ({2: b"unexpected-service"}, ["lan_lyra_service_mismatch"]),
                    ({4: 16}, ["lan_lyra_trust_mismatch"]), ({6: 32}, []),
                    ({3: pb((1, 1), (2, b"synthetic"), (5, b"unknown"))}, [])):
                left, right = pair()
                details = []
                async with asyncio.timeout(2):
                    client, server = await asyncio.gather(
                        AlternateClient.open(left), LyraChannel.accept(right, on_diagnostic=details.append),
                        return_exceptions=True)
                self.assertIsInstance(client, RuntimeError)
                self.assertIsInstance(server, LyraChannelError)
                self.assertEqual(server.stage, "lyra_service")
                self.assertEqual(details, [detail, *errors])
                self.assertEqual(len(right.sent), 3)

    async def test_phone_and_desktop_platforms_can_negotiate_same_wlan_proxy(self):
        class CompatibleClient(ShareClient):
            pass

        for service, detail in DESTINATIONS:
            CompatibleClient.destination = service
            for platform in (1, 2, 5):
                CompatibleClient.platform = platform
                left, right = pair()
                details = []
                async with asyncio.timeout(2):
                    sender, receiver = await asyncio.gather(
                        CompatibleClient.open(left),
                        LyraChannel.accept(right, bundle_id="com.takeruf.anDrop.beta",
                                           on_diagnostic=details.append))
                    self.assertEqual(sender.negotiated, {1: 10000, 2: 48, 4: service, 5: b""})
                    self.assertEqual(fields(sender.service_reply[2])[2], b"com.takeruf.anDrop.beta")
                    self.assertEqual(details, [detail])
                    await sender.send(b"test")
                    self.assertEqual(await receiver.receive(), b"test")

    async def test_sender_rejects_apple_destination_in_reply(self):
        async with asyncio.timeout(2):
            attempt = asyncio.create_task(LyraChannel.open(self.left))
            await self.right.receive()
            await self.right.send(physical(2, pb((2, pb((5, 1))), (3, 128))))
            request = outer(await self.right.receive())
            self.assertEqual(fields(fields(request[5])[6])[4], SERVICE)
            reply = pb((1, 5), (6, pb((2, 48), (4, APPLE_SERVICE))))
            await self.right.send(logical(143, 1, request[3], reply))
            with self.assertRaisesRegex(LyraChannelError, "^lyra_negotiate$"):
                await attempt
            self.assertEqual(len(self.left.sent), 2)

    async def test_invalid_app_identity_never_sent(self):
        for options in ({"device_id": "00000000"}, {"name": "line\nbreak"},
                        {"signing_digest": b""}, {"bundle_id": "com.miui.mishare.connectivity"},
                        {"bundle_id": "com.xiaomi.hyperConnect"}):
            with self.assertRaisesRegex(LyraChannelError, "^lyra_sync$"):
                await asyncio.wait_for(LyraChannel.open(self.left, **options), 1)
            self.assertFalse(self.left.sent)

    async def scripted_negotiation(self):
        """An independent single phone-side handshake, no LyraChannel.accept."""
        physical_request = fields(fields(fields((await self.right.receive())[4:])[2])[2])
        self.assertEqual(physical_request[2], 1)
        message = fields(physical_request[3])
        self.assertEqual(message[5], 128)
        self.assertEqual(fields(message[2])[5], 14)
        device = pb((2, b"0815223F"), (5, 1), (6, b"Phone"))
        await self.right.send(physical(2, pb((1, message[1]), (2, device), (3, 128))))
        logical_request = outer(await self.right.receive())
        full = logical_request[3]
        sync = fields(fields(logical_request[5])[6])
        self.assertEqual(sync[4], SERVICE)
        self.assertEqual(sync[2], 48)
        self.assertEqual(sync[5], b"")
        await self.right.send(logical(143, 1, full, pb((1, 5), (6, pb((2, 48))))))
        auth = outer(await self.right.receive())
        inner = fields(auth[5])
        exchange = fields(inner[7])
        packet = fields(exchange[2])
        self.assertEqual((inner[1], exchange[1], packet[1], packet[2]), (6, 1, 5, 6))
        hello = fields(packet[8])
        self.assertEqual(hello[1], 1)
        suite = fields(fields(hello[2])[1])
        self.assertEqual((suite[1], suite[3], suite[4]), (1, 32, 2))
        local = ec.generate_private_key(ec.SECP256R1())
        public = local.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), fields(suite[5])[2])
        nonce = secrets.token_bytes(32)
        session = HKDF(hashes.SHA256(), 32,
                       bytes.fromhex("5ed5a3f836f6b54f7b1efad02714d5177b8a1f0f19e369cc0be8d98ba6297317"),
                       suite[2] + nonce).derive(local.exchange(ec.ECDH(), peer))
        response = pb((1, 1), (2, nonce), (3, 32), (4, 2), (5, pb((1, 1), (2, public))))
        handshake = pb((1, 2), (3, pb((1, response))))
        payload = pb((1, 5), (2, 6), (8, handshake))
        agreement = pb((1, 6), (7, pb((1, 1), (2, payload))))
        await self.right.send(logical(143, 1, full, agreement))
        request = outer(await self.right.receive())
        self.assertEqual((request[1], request[2], request[3], request[4]), (1, 143, full, 1))
        aes = AESGCM(session)
        service = fields(fields(aes.decrypt(request[5][:12], request[5][12:], None))[2])
        self.assertEqual((service[2], service[4], service[6]), (SERVICE, 48, 128))
        identity = fields(service[3])
        self.assertEqual(identity[1], 5)
        self.assertEqual(identity[2], b"com.takeruf.anDrop.beta")
        self.assertNotIn(3, identity)  # Ad hoc app: no invented certificate.
        self.assertEqual(identity[5], bytes.fromhex("0100ffff0000001500030000000000040000ff00000600010000000101"))
        return full, aes

    async def test_scripted_peer_encrypted_extended_slot(self):
        task = asyncio.create_task(LyraChannel.open(self.left, bundle_id="com.takeruf.anDrop.beta"))
        async with asyncio.timeout(2):
            full, aes = await self.scripted_negotiation()

            def seal(plain):
                iv = secrets.token_bytes(12)
                return iv + aes.encrypt(iv, plain, None)

            async def sdk(kind, data):
                plain = struct.pack("!BBBBH10x", 16, 0, kind, 16, 16 + len(data)) + data
                await self.right.send(mesh(41, b"\x01\x01" + seal(plain)))

            reply = pb((1, 2), (3, pb((3, 1))))  # proto default for status = 0
            await self.right.send(logical(143, 1, full, seal(reply), 1))
            ack = outer(await self.right.receive())[5]
            self.assertEqual(fields(aes.decrypt(ack[:12], ack[12:], None))[1], 3)
            proxy = await self.right.receive()
            self.assertEqual(proxy[:2], b"\x21\x04")
            self.assertEqual(proxy[4], 143)
            request = aes.decrypt(proxy[5:17], proxy[17:], None)
            self.assertEqual(fields(request[16:]), {1: 1, 2: full, 3: 128})
            await sdk(6, pb((1, 1), (2, 123)))
            chan = await task
            await sdk(1, struct.pack("!IBBHHH", full, 130, 56, 11, 0, 1) + b"abc")
            self.assertEqual(await chan.receive(), b"abc")
            await sdk(1, struct.pack("!IBBHHH", full + 1, 130, 56, 11, 0, 1) + b"xyz")
            with self.assertRaisesRegex(LyraChannelError, "^lyra_channel$"):
                await chan.receive()

    async def test_independent_service_refusal_is_final(self):
        for mode in ("rejected", "plaintext", "wrong_session", "invalid_tag"):
            self.left, self.right = pair()
            attempt = asyncio.create_task(LyraChannel.open(self.left, bundle_id="com.takeruf.anDrop.beta"))
            async with asyncio.timeout(2):
                full, aes = await self.scripted_negotiation()
                reply = pb((1, 2), (3, pb((1, int(mode == "rejected")))))
                if mode != "plaintext":
                    iv = secrets.token_bytes(12)
                    reply = iv + aes.encrypt(iv, reply, None)
                if mode == "invalid_tag":
                    reply = reply[:-1] + bytes([reply[-1] ^ 1])
                await self.right.send(logical(143, 1, full + (mode == "wrong_session"),
                                              reply, int(mode != "plaintext")))
                with self.assertRaisesRegex(LyraChannelError, "^lyra_service$"):
                    await attempt
                self.assertEqual(len(self.left.sent), 4)  # No ACK or data proxy.

    async def test_no_connection_after_bad_public_key(self):
        await self.left.send(physical(1, pb((1, 1), (2, pb((5, 1))), (3, 128))))
        negotiation = pb((1, 5), (6, pb((2, 48), (4, SERVICE))))
        await self.left.send(logical(2, 0, 12, negotiation))
        public = pb((1, 1), (2, b"\x04" + bytes(64)))
        suite = pb((1, 1), (2, secrets.token_bytes(32)), (3, 32), (4, 2), (5, public))
        client = pb((1, 1), (2, pb((1, suite))))
        envelope = pb((1, 5), (2, 6), (8, client))
        await self.left.send(logical(2, 128, 12, pb((1, 6), (7, pb((1, 1), (2, envelope))))))
        with self.assertRaisesRegex(LyraChannelError, "^lyra_key_agree$"):
            await asyncio.wait_for(LyraChannel.accept(self.right), 1)
        self.assertEqual(len(self.right.sent), 2)


if __name__ == "__main__":
    unittest.main()
