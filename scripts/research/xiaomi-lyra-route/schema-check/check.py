# SPDX-License-Identifier: GPL-3.0-only
"""Offline HyperClix proto2 oracle for anDrop's Lyra and MiExpress records."""
import asyncio
from contextlib import redirect_stdout
import hashlib
import io
import ipaddress
import json
from pathlib import Path
import re
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[4]
WORK = ROOT / "build/overnight-1219/job54"
INTEROP = ROOT / "build/lyra-kcp-interop"
IDL = ROOT / "build/native-13910/HyperClix/crates/hyperclix-proto/proto"

sys.path.insert(0, str(ROOT / "Sources"))
import engine
import lyra_channel as channel
import lyra_receive as rx
import lyra_transfer as tx
from network_routes import LANAddress
sys.path.pop(0)

# The application venv does not need protobuf installed.
sys.path.append(str(ROOT / "build/mi-union-lab/env/lib/python3.14/site-packages"))
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError
sys.path.pop()


def schema():
    """Check the cached descriptor against the two flat, proto2 IDLs before use."""
    files = descriptor_pb2.FileDescriptorSet.FromString((INTEROP / "wire_peer.pb").read_bytes())
    if sorted(f.name for f in files.file) != ["features.proto", "lyra.proto"]:
        raise ValueError("expected only features.proto and lyra.proto")
    pool = descriptor_pool.DescriptorPool()
    types = {}
    for file in files.file:
        text = (IDL / file.name).read_text(encoding="utf-8")
        declarations = ['syntax = "proto2";', f"package {file.package};"]
        if file.syntax not in ("", "proto2"):
            raise ValueError(file.name)
        pool.Add(file)
        for msg in file.message_type:
            declarations.append(f"message {msg.name} {{")
            for field in msg.field:
                label = field.Label.Name(field.label).removeprefix("LABEL_").lower()
                kind = field.type_name.removeprefix(f".{file.package}.")
                kind = kind or field.Type.Name(field.type).removeprefix("TYPE_").lower()
                declarations.append(f"{label} {kind} {field.name} = {field.number};")
            declarations.append("}")
            desc = pool.FindMessageTypeByName(f"{file.package}.{msg.name}")
            types[msg.name] = message_factory.GetMessageClass(desc)
        if re.sub(r"//[^\n]*|\s+", "", text) != re.sub(r"\s+", "", "".join(declarations)):
            raise ValueError(f"descriptor differs from {file.name}, review the local snapshot")
    return SimpleNamespace(**types)


def tlv_helpers():
    """Use only a separate copy of the reviewed, pure TLV functions."""
    source = (INTEROP / "wire_peer.py").read_bytes()
    if hashlib.sha256(source).hexdigest() != "cdae3df88a1d90273463abf40d2f61fbe231b353ab48b7b7a8c103270e3bb580":
        raise ValueError("review changed wire_peer.py before extracting helpers")
    # Never import the original. Its top level invokes protoc and writes wire_peer.pb.
    helpers = source[source.index(b"def u("):source.index(b"def envelope(")]
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        copy = Path(folder) / "wire_tlv.py"
        copy.write_bytes(b"import io\n" + helpers)
        code = runpy.run_path(str(copy))
    return SimpleNamespace(packet=code["packet"], unpack=code["unpack"])


P = schema()
TLV = tlv_helpers()
APPLE = "com.xiaomi.hyperConnect:miLyraShareTransfer"
ANDROID = "com.miui.mishare.connectivity:miLyraShareTransfer"
MAC = P.PhysicalDevice(short_id=b"01020304", device_type=14, name="anDrop")
PHONE = P.PhysicalDevice(short_id=b"11223344", device_type=1, name="Fixture")
BEAT = P.PhysicalFrameInner(kind=4, heartbeat=P.PhysicalHeartbeat(uptime_ms=123, status=7))
OPEN = P.PhysicalFrameInner(id=8, kind=1, sync_request=P.PhysicalSync(
    timestamp=1234, device=PHONE, medium=256, medium_dup=128))
REPLY = P.PhysicalFrameInner(id=8, kind=2, sync_reply=P.PhysicalSyncReply(
    timestamp=1234, device=MAC, medium=128))


def mesh(frame):
    physical = isinstance(frame, P.PhysicalFrameInner)
    outer = P.PhysicalOuter() if physical else P.LogicalOuter()
    outer.envelope.frame.CopyFrom(frame)
    body = outer.SerializeToString()
    return (b"\x09\x04" if physical else b"\x11\x04") + (4 + len(body)).to_bytes(2, "big") + body


def logical(service=APPLE, *, local=1, remote=None, full=9, trust=48, timeout=15000,
            uid=None, inner=None, encrypted=None):
    if inner is None:
        inner = P.LogicalInner(kind=5, sync=P.LogicalSync(
            timeout_ms=timeout, trust=trust, service=service, uid_feature=uid))
    return P.LogicalFrameMsg(local=local, remote=remote, full=full, encrypted=encrypted,
                             body=inner.SerializeToString())


class BeforeAgreement(Exception):
    """Stop the test at the stage boundary. No opened channel is returned."""


async def receive_trace(first):
    """Capture the normal receiver's JSON lines with an in-memory link and a synthetic LAN."""
    session = {"id": "0123456789abcdef0123456789abcdef", "direction": "receive"}
    model = SimpleNamespace(session=session, name="anDrop", destination=WORK,
                            scan_enabled=True, _observer_sleep=False, trusted_only=False,
                            reset=AsyncMock())
    model.update = engine.Engine.update.__get__(model)
    link = LANAddress("en123", "192.168.123.1", ipaddress.ip_network("192.168.123.0/24"))
    kcp = SimpleNamespace(receive=AsyncMock(side_effect=[mesh(OPEN), mesh(logical(inner=first))]),
                          send=AsyncMock(), close=Mock())
    output = io.StringIO()
    with patch.object(rx, "interfaces", return_value=[link]), redirect_stdout(output):
        await rx.receive(model, engine.emit, link, "192.168.123.2", "01020304", kcp, session)
    kcp.send.assert_awaited_once_with(mesh(REPLY))
    kcp.close.assert_called_once_with()
    model.reset.assert_awaited_once_with(session)
    return output.getvalue()


class Negotiation(unittest.IsolatedAsyncioTestCase):
    async def drive(self, server, inputs, *, failure=None):
        stages, details, events = [], [], []
        pending = iter(inputs)

        def stage(name):
            stages.append(name)
            if name == "lyra_key_agree":
                raise BeforeAgreement

        async def receive():
            item = next(pending, None)
            self.assertIsNotNone(item, "unexpected extra read")
            data = item(events) if callable(item) else item
            events.append("read")
            return data

        async def send(raw):
            cls = {b"\x09\x04": P.PhysicalOuter, b"\x11\x04": P.LogicalOuter}[raw[:2]]
            self.assertEqual(int.from_bytes(raw[2:4], "big"), len(raw))
            outer = cls.FromString(raw[4:])
            self.assertTrue(outer.HasField("envelope") and outer.envelope.HasField("frame"))
            events.append(outer.envelope.frame)

        start = channel.LyraChannel.accept if server else channel.LyraChannel.open
        options = dict(on_diagnostic=details.append) if server else {}
        with self.assertRaises(channel.LyraChannelError if failure else BeforeAgreement) as raised:
            await start(SimpleNamespace(send=send, receive=receive), device_id="01020304",
                        bundle_id="com.takeruf.anDrop", on_stage=stage, **options)
        self.assertIsNone(next(pending, None), "expected another read")
        expected = ["lyra_sync", "lyra_negotiate", "lyra_key_agree"]
        if failure:
            self.assertEqual(raised.exception.stage, failure)
            expected = expected[:expected.index(failure) + 1]
        self.assertEqual(stages, expected)
        return events, details

    def check_sync(self, actual, expected):
        # proto2 equality includes explicit zero / empty fields, unlike scalar access.
        self.assertEqual(P.LogicalInner.FromString(actual.body), P.LogicalInner.FromString(expected.body))
        expected.body = actual.body  # Ignore field ordering within the embedded message.
        self.assertEqual(actual, expected)

    def check_heartbeat(self, frame):
        now = frame.heartbeat_ack.uptime_ms
        self.assertGreater(now, 0)
        self.assertEqual(frame, P.PhysicalFrameInner(kind=5, heartbeat_ack=P.PhysicalHeartbeatAck(
            uptime_ms=now, request_status=7, request_uptime_ms=123)))

    async def test_to_mac(self):
        for service, detail in ((APPLE, "lan_lyra_dest_apple"), (ANDROID, "lan_lyra_dest_android")):
            for options in ({}, dict(local=255, remote=0, full=0xffffffff, uid=b"", encrypted=False),
                            dict(timeout=None, full=1)):
                with self.subTest(service=service, options=options):
                    request = logical(service, **options)
                    self.assertTrue(channel.valid_opening(mesh(OPEN)[:5]))
                    # Split the first header and coalesce heartbeat + logical request.
                    events, details = await self.drive(True, [
                        mesh(OPEN)[:5], mesh(OPEN)[5:], mesh(BEAT) + mesh(request)])
                    self.assertEqual(details, [detail])
                    self.assertEqual(events[:4], ["read", "read", REPLY, "read"])
                    self.assertEqual(len(events), 6)
                    self.check_heartbeat(events[4])
                    self.check_sync(events[5], logical(service, local=128, remote=request.local,
                                                      full=request.full, timeout=10000, uid=b""))

    async def test_first_type_and_rejections(self):
        events, details = await self.drive(True, [mesh(logical())], failure="lyra_sync")
        self.assertEqual((events, details), (["read"], ["lan_lyra_frame_mismatch"]))
        for options, diagnostic in (
                (dict(service=None), "dest_missing"), (dict(service=""), "dest_missing"),
                (dict(service=APPLE.lower()), "dest_other"), (dict(service=ANDROID + "."), "dest_other"),
                (dict(service="miLyraShareTransfer"), "dest_other"),
                (dict(local=0), "slot_mismatch"), (dict(local=256), "slot_mismatch"),
                (dict(remote=1), "slot_mismatch"), (dict(full=0), "slot_mismatch"),
                (dict(trust=None), "trust_mismatch"), (dict(trust=16), "trust_mismatch")):
            with self.subTest(options=options):
                events, details = await self.drive(True, [mesh(OPEN), mesh(logical(**options))],
                                                   failure="lyra_negotiate")
                self.assertEqual(events, ["read", REPLY, "read"])
                prefix = ["lan_lyra_dest_apple"] if diagnostic == "trust_mismatch" else []
                self.assertEqual(details, prefix + ["lan_lyra_" + diagnostic])

    async def test_before_logical_sync(self):
        for service in (APPLE, ANDROID):
            with self.subTest(first="ServiceRequest", service=service):
                first = P.LogicalInner(kind=1, service_request=P.ServiceRequest(
                    service=service, trust=48, timeout_ms=15000, medium=128))
                events, details = await self.drive(True, [mesh(OPEN), mesh(logical(inner=first))],
                                                   failure="lyra_negotiate")
                self.assertEqual(events, ["read", REPLY, "read"])
                self.assertEqual(details, ["lan_lyra_before_logical_sync_service_request",
                                           "lan_lyra_frame_mismatch"])

        for first, code in (
                (P.LogicalInner(kind=2, service_response=P.ServiceResponse(status=0)),
                 "lan_lyra_before_logical_sync_service_response"),
                (P.LogicalInner(kind=3, ack=P.LogicalAck(status_code=0xffffffff)),
                 "lan_lyra_before_logical_sync_ack"),
                (P.LogicalInner(kind=4, close=P.LogicalClose(reason=0xffffffffffffffff)),
                 "lan_lyra_before_logical_sync_close"),
                (P.LogicalInner(kind=6, auth=P.AuthExchange(kind=1, payload=b"opaque")),
                 "lan_lyra_before_logical_sync_auth")):
            with self.subTest(code=code):
                packet = mesh(logical(inner=first, local=255, remote=0, full=0xffffffff, encrypted=False))
                events, details = await self.drive(True, [mesh(OPEN), mesh(BEAT) + packet[:3], packet[3:]],
                                                   failure="lyra_negotiate")
                self.assertEqual(events[:3], ["read", REPLY, "read"])
                self.check_heartbeat(events[3])
                self.assertEqual(events[4:], ["read"])
                self.assertEqual(details, [code, "lan_lyra_frame_mismatch"])

    async def test_ambiguous_first_message(self):
        request = P.ServiceRequest(service=APPLE, trust=48, timeout_ms=15000, medium=128)
        for first in (
                P.LogicalInner(kind=1),
                P.LogicalInner(kind=1, service_request=P.ServiceRequest()),
                P.LogicalInner(kind=2, service_request=request),
                P.LogicalInner(kind=1, service_request=request, sync=P.LogicalSync(trust=48)),
                P.LogicalInner(kind=1, service_request=request, upgrade=b"opaque"),
                P.LogicalInner(kind=2, service_response=P.ServiceResponse(version=1)),
                P.LogicalInner(kind=3, ack=P.LogicalAck()),
                P.LogicalInner(kind=3, ack=P.LogicalAck(status_code=0, options=P.LogicalAckOptions())),
                P.LogicalInner(kind=4, close=P.LogicalClose()),
                P.LogicalInner(kind=6, auth=P.AuthExchange(kind=1)),
                P.LogicalInner(kind=6, auth=P.AuthExchange(kind=2, payload=b"private")),
                P.LogicalInner(kind=7, upgrade=b"opaque"),
                P.LogicalInner(kind=999, service_request=request)):
            with self.subTest(kind=first.kind, fields=[f.name for f, _ in first.ListFields()]):
                events, details = await self.drive(True, [mesh(OPEN), mesh(logical(inner=first))],
                                                   failure="lyra_negotiate")
                self.assertEqual(events, ["read", REPLY, "read"])
                self.assertEqual(details, ["lan_lyra_frame_mismatch"])

    async def test_receive_trace(self):
        first = P.LogicalInner(kind=1, service_request=P.ServiceRequest(
            service=APPLE, trust=48, medium=128, timeout_ms=15000, user_data=b"private"))
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                if mixed:
                    first.sync.trust = 48
                log = await receive_trace(first)
                events = [json.loads(line) for line in log.splitlines()]
                self.assertEqual([e["state"] for e in events if e["event"] == "transfer"],
                                 ["verifying", "failed"])
                self.assertEqual([(e["lan_step"], e["lan_outcome"]) for e in events
                                  if e.get("detail") == "lan_trace"],
                                 [("lyra_kcp", "start"), ("lyra_sync", "start"),
                                  ("lyra_negotiate", "start"), ("lyra_negotiate", "failed")])
                codes = [] if mixed else ["lan_lyra_before_logical_sync_service_request"]
                codes.append("lan_lyra_frame_mismatch")
                self.assertEqual([e for e in events if e.get("detail", "").startswith("lan_lyra_")],
                                 [dict(event="diagnostic", detail=code, phase="verifying",
                                       transfer_id="0123456789abcdef0123456789abcdef") for code in codes])
                for value in ("private", APPLE, "192.168.123.", "15000"):
                    self.assertNotIn(value, log)

    async def test_truncated_logical_body(self):
        for service in (APPLE, ANDROID):
            with self.subTest(service=service):
                request = logical(service)
                request.body = request.body[:-1]
                with self.assertRaises(DecodeError):
                    P.LogicalInner.FromString(request.body)
                # Rebuild intact outer lengths to isolate the inner protobuf error.
                events, details = await self.drive(True, [mesh(OPEN), mesh(request)],
                                                   failure="lyra_negotiate")
                self.assertEqual(events, ["read", REPLY, "read"])
                self.assertEqual(details, ["lan_lyra_negotiation_invalid"])

    async def test_mac_to_android(self):
        def physical_reply(events):
            first, read, ack = events
            self.assertEqual(read, "read")
            self.check_heartbeat(ack)
            stamp = first.sync_request.timestamp
            self.assertGreater(stamp, 0)
            self.assertGreater(first.id, 0)
            self.assertEqual(first, P.PhysicalFrameInner(id=first.id, kind=1, sync_request=P.PhysicalSync(
                timestamp=stamp, device=MAC, medium=256, medium_dup=128)))
            return mesh(P.PhysicalFrameInner(id=first.id, kind=2, sync_reply=P.PhysicalSyncReply(
                timestamp=stamp, device=PHONE, medium=128)))

        def logical_reply(events):
            first, _, _, read, request = events
            self.assertEqual(read, "read")
            self.check_sync(request, logical(ANDROID, full=first.id + 1, timeout=10000, uid=b""))
            response = dict(service=ANDROID, local=130, remote=1, full=first.id + 1, timeout=10000)
            response.update(options)
            return mesh(logical(**response))

        for options, failure in (
                ({}, None), (dict(service=None), None), (dict(uid=b""), None),
                (dict(service=""), "lyra_negotiate"), (dict(service=APPLE), "lyra_negotiate"),
                (dict(trust=16), "lyra_negotiate"), (dict(remote=2), "lyra_negotiate"),
                (dict(full=1), "lyra_negotiate"),
                (dict(inner=P.LogicalInner(kind=2, service_response=P.ServiceResponse(status=0))),
                 "lyra_negotiate")):
            with self.subTest(options=options):
                events, _ = await self.drive(False, [mesh(BEAT), physical_reply, logical_reply],
                                             failure=failure)
                self.assertEqual((len(events), events[-1]), (6, "read"))


DATA = b"synthetic PDF"
JOB = "fixture-job"
NAME = "試験.pdf"


def envelope(tag, body=None, version=None):
    data = None if body is None else body.SerializeToString()
    return P.FileSendEnvelope(tag=tag, body=data, version=version).SerializeToString()


def offer(*, request=42, version=None, size=len(DATA), mime="application/pdf", digest=None):
    doc = P.WireFileInfo(name=NAME, size=size, id="X", mime_type=mime, hash=digest)
    return envelope(1, P.FileSendRequestBody(
        request_id=request, device_name="Fixture", job_id=JOB, files=[doc]), version)


def packet(serial, encoded):
    return TLV.packet(2, serial, encoded, (1, b"\0"))


async def parse(encoded, tag):
    q = asyncio.Queue()
    q.put_nowait(packet(1, encoded))
    async with tx.control(SimpleNamespace(inbox=q, receive=q.get)) as control:
        return await control.message(tag)


class Documents(unittest.IsolatedAsyncioTestCase):
    """Exercise individual message handlers, without a session or approval decision."""

    async def test_reoffer(self):
        start = TLV.packet(3, 3, 19, (4, (2**64 - 1).to_bytes(8, "big")), b"", NAME.encode(), b"X")
        original = offer()
        again = packet(2, original)
        for case, service, first, extra, allowed in (
                ("direct", APPLE, original, [], True),
                ("once", APPLE, original, [again], True),
                ("twice", APPLE, original, [again, packet(3, original)], False),
                ("serial gap", APPLE, original, [packet(3, original)], False),
                ("changed size", APPLE, original, [packet(2, offer(size=len(DATA) + 1))], False),
                ("changed id", APPLE, original, [packet(2, offer(request=43))], False),
                ("changed encoding", APPLE, original, [packet(2, offer(version=0))], False),
                ("explicit version", APPLE, offer(version=0), [packet(2, offer(version=0))], False),
                ("Android", ANDROID, original, [again], False),
                ("media", APPLE, offer(mime="image/jpeg"), [packet(2, offer(mime="image/jpeg"))], False),
                ("generic reader", APPLE, original, [again], False),
                ("early completion", APPLE, original, [packet(2, envelope(7))], False)):
            with self.subTest(case=case):
                q = asyncio.Queue()
                q.put_nowait(packet(1, first))
                link = SimpleNamespace(inbox=q, receive=q.get, _destination=service.encode())
                async with tx.control(link) as control:
                    initial = await control.message(1)
                    request, job, files, total = rx.manifest(initial)
                    self.assertEqual((request, job, list(files), total), (42, JOB.encode(), [b"X"], len(DATA)))

                    async def check_record(data):
                        rx._check_document_repeat(link, initial, files.values(), data)

                    callback = None if case == "generic reader" else check_record
                    for raw in extra:
                        q.put_nowait(raw)
                    q.put_nowait(start)
                    if allowed:
                        header = await control.receive(3, 1, on_repeat=callback)
                        self.assertEqual((tx.number(header, 1), tx.number(header, 2, 4),
                                          tx.value(header, 4), tx.value(header, 5)),
                                         (19, 2**64 - 1, NAME.encode(), b"X"))
                        self.assertTrue(q.empty())
                    else:
                        with self.assertRaises(ValueError):
                            await control.receive(3, 1, on_repeat=callback)
                        self.assertEqual(q.get_nowait(), start)

    async def test_completion_and_reply_codec(self):
        def finish(request, job=JOB, version=None):
            return envelope(7, P.FileSendCompleteRequestBody(request_id=request, job_id=job), version)

        for case, first, last, result in (
                ("matching", offer(), finish(42), 42),
                ("id only", offer(), finish(42, None), 42),
                ("stale", offer(), finish(43), None),
                ("legacy", offer(request=1), finish(2), 2),
                ("v1 next", offer(version=1), finish(43, version=1), 43),
                ("v1 tag only", offer(version=1), envelope(7), 42),
                ("unversioned tag only", offer(), envelope(7), ValueError),
                ("wrong job", offer(), finish(42, "elsewhere"), ValueError),
                ("missing id", offer(), finish(None), ValueError),
                ("zero", offer(), finish(0), ValueError),
                ("negative", offer(), finish(-1), ValueError),
                ("int32 max", offer(request=2147483647), finish(2147483647), 2147483647)):
            with self.subTest(case=case):
                initial, complete = await parse(first, 1), await parse(last, 7)
                rx.manifest(initial)
                if result is ValueError:
                    with self.assertRaises(ValueError):
                        rx._completion_id(initial, complete)
                    continue
                echo = rx._completion_id(initial, complete)
                self.assertEqual(echo, result)
                if echo is None:
                    continue
                # Codec only. The isolated reader has no send method or publication path.
                branch, items = TLV.unpack(tx.business(4, 8, (1, echo)))
                self.assertEqual((branch, items[0], items[2]), (2, 4, 0))
                reply = P.FileSendEnvelope.FromString(items[1])
                self.assertEqual((reply.tag, reply.version), (8, 1))
                self.assertEqual(P.FileSendCompleteResponseBody.FromString(reply.body),
                                 P.FileSendCompleteResponseBody(request_id=result))

    async def test_corrupt_protobuf(self):
        original = offer()
        parsed = P.FileSendEnvelope.FromString(original)
        for name, cls, data in (("envelope", P.FileSendEnvelope, original),
                                ("body", P.FileSendRequestBody, parsed.body)):
            with self.subTest(part=name):
                with self.assertRaises(DecodeError):
                    cls.FromString(data[:-1])
                if name == "body":
                    parsed.body = data[:-1]
                with self.assertRaises(ValueError):
                    await parse(data[:-1] if name == "envelope" else parsed.SerializeToString(), 1)
        for digest in ("a" * 63, "z" * 64, "a" * 65):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                rx.manifest(await parse(offer(digest=digest), 1))

    async def test_receipt_presence(self):
        # Check preservation on input, without treating an arbitrary tag 8 as success.
        for action in (None, "", "wifi"):
            for version in (None, 1):
                with self.subTest(action=action, version=version):
                    body = P.FileSendCompleteResponseBody(request_id=42, action=action)
                    record = await parse(envelope(8, body, version), 8)
                    self.assertEqual(record.version, version or 0)
                    self.assertEqual(record, {1: 42} if action is None else {1: 42, 3: action.encode()})

    async def test_file_metadata(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder) / NAME
            for content in (b"", DATA):
                path.write_bytes(content)
                source, = tx.sources([path])
                self.assertEqual(P.WireFileInfo.FromString(source.metadata()),
                                 P.WireFileInfo(name=NAME, size=len(content), id="1",
                                                mime_type="application/pdf"))
        for size in (0, 2**34, 2**34 + 1):
            with self.subTest(size=size):
                initial = await parse(offer(size=size), 1)
                if size > 2**34:
                    with self.assertRaises(ValueError):
                        rx.manifest(initial)
                else:
                    self.assertEqual(rx.manifest(initial)[3], size)

    async def test_declared_digest_and_eof(self):
        # Only the manifest is independent here. Use the normal stream codecs unchanged.
        for expected, content, eof, error in (
                (b"", b"", True, None), (DATA, DATA, True, None),
                (DATA, DATA[:-1] + b"!", True, ValueError),
                (DATA, DATA[:-1], True, ValueError),
                (DATA, DATA, False, asyncio.IncompleteReadError)):
            with self.subTest(content=content, eof=eof), tempfile.TemporaryDirectory(dir=WORK) as folder:
                digest = hashlib.sha256(expected).hexdigest()
                initial = await parse(offer(size=len(expected), digest=digest), 1)
                item = rx.manifest(initial)[2][b"X"]
                cipher = tx.AESGCM(tx.AESGCM.generate_key(128))
                reader = asyncio.StreamReader()
                if content:
                    reader.feed_data(tx.encode_chunk(cipher, 19, 0, content))
                if eof:
                    reader.feed_data(tx.encode_chunk(cipher, 19, len(content), b""))
                reader.feed_eof()
                path = Path(folder) / "staging"
                save = rx._save(reader, cipher, 19, item, path, lambda _: None)
                if error:
                    with self.assertRaises(error):
                        await save
                else:
                    self.assertEqual(await save, digest)
                    self.assertEqual(path.read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
