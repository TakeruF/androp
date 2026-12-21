# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""One MiShare file channel per WLAN KCP connection.

Wire profile from scripts/research/xiaomi-lyra-route, HyperConnectivity
(bd948157, LyraSender, LyraProtocol, LyraAuth) and HyperClix's lyra.proto.
The accountless agreement protects records in this session. It does not
establish device ownership. Peer selection and file consent are separate.
"""

import asyncio
import hashlib
from pathlib import Path
import plistlib
import re
import secrets
import struct
import sys
import time
from xml.parsers.expat import ExpatError

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


_SERVICE = b"com.miui.mishare.connectivity:miLyraShareTransfer"
# MiShare targets a distinct service on Apple hosts (discovery.md, J1.s.e).
# These are inbound destinations only, independent of either peer's identity.
_RECEIVE_SERVICES = {
    _SERVICE: "lan_lyra_dest_android",
    b"com.xiaomi.hyperConnect:miLyraShareTransfer": "lan_lyra_dest_apple",
}
_TRUST, _WLAN = 48, 128
GUEST_NAME = "anDrop Mac"
# PR #4 (f964409), lyra_session: public single-file LAN sender profile.
_GUEST_CONNECTION, _GUEST_DEVICE, _GUEST_PLATFORM = 0x170002, 21, 2
# macOS micontinuity_sdk 4.0: BuildEnvDarwin::GetPlatform returns 5.
# ToNtbsAppInfo maps it to 5, serialized as UserInfo field 1. Device type
# is independent, and must match the MacBook advertisement in lyra_advertise.
_DARWIN, _MACBOOK = 5, 14
_KEY_SALT = bytes.fromhex("5ed5a3f836f6b54f7b1efad02714d5177b8a1f0f19e369cc0be8d98ba6297317")
_EXPRESS = bytes.fromhex("0100ffff0000001500030000000000040000ff00000600010000000101")
_MESH = struct.Struct("!BBH")
_SDK = struct.Struct("!BBBBH10x")
_RTM = struct.Struct("!IBBHHH")
MAX_PAYLOAD = 65535 - _MESH.size - 2 - 28 - _SDK.size - _RTM.size


class LyraChannelError(Exception):
    """Only report a local stage. Never include packet contents in diagnostics."""

    def __init__(self, stage, *, service_negative=False):
        self.stage = stage
        self.service_negative = service_negative
        super().__init__(stage)


class _HandshakeMismatch(ValueError):
    """A fixed local diagnostic, never a value or message from the peer."""

    def __init__(self, detail):
        self.detail = detail


def _check(ok, detail=None):
    if not ok:
        if detail is not None:
            raise _HandshakeMismatch(detail)
        raise ValueError("invalid Lyra record")


def valid_opening(data: bytes) -> bool:
    """Cheap first-segment filter. Only _sync can validate a complete request."""
    if len(data) < 5 or data[:2] != b"\x09\x04":
        return False
    size = int.from_bytes(data[2:4], "big")
    return 12 <= size <= 8192 and data[4] == 0x12


def _varint(n):
    _check(0 <= n < 1 << 64)
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def pb(*fields):
    """Encode (tag, integer or bytes) pairs in order, skipping None values."""
    out = bytearray()
    for field, value in fields:
        _check(0 < field < 1 << 29)
        if value is None:
            continue
        if type(value) is int:
            out.extend(_varint(field << 3))
            out.extend(_varint(value))
        else:
            _check(isinstance(value, bytes))
            out.extend(_varint((field << 3) | 2))
            out.extend(_varint(len(value)))
            out.extend(value)
    return bytes(out)


def fields(data, *, repeated=()):
    """Decode one bounded protobuf record. Reject ambiguous singular fields."""
    _check(isinstance(data, bytes) and len(data) <= 65535)
    pos = 0

    def integer():
        nonlocal pos
        result = 0
        for shift in range(0, 64, 7):
            _check(pos < len(data))
            b = data[pos]
            pos += 1
            result |= (b & 127) << shift
            if b < 128:
                _check(result < 1 << 64 and (not shift or b))
                return result
        raise ValueError("invalid integer")

    record = {}
    while pos < len(data):
        tag, wire = divmod(integer(), 8)
        _check(0 < tag < 1 << 29 and (tag not in record or tag in repeated))
        _check(tag in record or len(record) < 64)
        if wire == 0:
            value = integer()
        else:
            _check(wire in (1, 2, 5))
            size = integer() if wire == 2 else (8 if wire == 1 else 4)
            _check(pos + size <= len(data))
            # Ignore unknown fixed-width fields without treating them as bytes.
            value = data[pos:pos + size] if wire == 2 else None
            pos += size
        if tag in repeated:
            values = record.setdefault(tag, [])
            _check(len(values) < 1024)
            values.append(value)
        else:
            record[tag] = value
    return record


def _check_network_info(raw):
    """K90 physical sync metadata only. Never use it to select a connection."""
    info = fields(raw)
    for tag in (1, 2):
        value = info.get(tag, 0)
        _check(type(value) is int and value < 1 << 32)
    _check(info.get(3, 0) in (0, 1))
    if 5 in info:  # OptionalBool, including an empty message for false.
        _check(fields(info[5]).get(1, 0) in (0, 1))


def _known_service_response(body):
    return (body.keys() <= {1, 2, 3} and type(body.get(1)) is int
            and isinstance(body.get(2, b""), bytes) and body.get(3, 1) == 1)


def _before_logical_sync(inner):
    """Recognize only unambiguous shapes in an already mismatched LogicalInner.

    The payload fields marked bytes in lyra.proto stay opaque. No peer value
    becomes a label, and a malformed nested message keeps the original error.
    """
    kind = inner.get(1)
    if kind not in (1, 2, 3, 4, 6) or inner.keys() != {1, kind + 1}:
        return None
    try:
        body = fields(inner[kind + 1])
    except ValueError:
        return None
    if kind == 1:
        # Limit this clue to the known WLAN sharing profile (schema-check).
        if (body.keys() <= {1, 2, 3, 4, 5, 6, 7} and body.get(1, 1) == 1
                and body.get(2) in _RECEIVE_SERVICES and isinstance(body.get(3, b""), bytes)
                and body.get(4) == _TRUST and type(body.get(5, 0)) is int
                and body.get(6) == _WLAN and body.get(7, 1) == 1):
            return "lan_lyra_before_logical_sync_service_request"
    elif kind == 2:
        if _known_service_response(body):
            return "lan_lyra_before_logical_sync_service_response"
    elif kind == 3:
        if (body.keys() <= {1, 2} and type(body.get(1)) is int and body[1] < 1 << 32
                and isinstance(body.get(2, b""), bytes)):
            return "lan_lyra_before_logical_sync_ack"
    elif kind == 4:
        if body.keys() == {1} and type(body[1]) is int:
            return "lan_lyra_before_logical_sync_close"
    elif kind == 6:
        if body.keys() == {1, 2} and body[1] == 1 and isinstance(body[2], bytes) and body[2]:
            return "lan_lyra_before_logical_sync_auth"
    return None


def bundle_id(app_id=None):
    """A frozen engine must use its host's ID, even with an explicit ID."""
    if getattr(sys, "frozen", False):
        binary = Path(sys.executable)
        _check(binary.is_absolute() and binary.parts[-4:] == (
            "Contents", "Resources", "Engine", "anDropEngine"))
        try:
            with (binary.parents[2] / "Info.plist").open("rb") as source:
                info = plistlib.load(source)
        except (OSError, ExpatError):
            raise ValueError("invalid Lyra host") from None
        _check(isinstance(info, dict))
        value = info.get("CFBundleIdentifier")
        _check(app_id is None or app_id == value)
    else:
        value = "com.takeruf.anDrop" if app_id is None else app_id
    # K90 MiConnect copies at most 127 bytes of UserInfo.appId (peer-id.md).
    # The local ID grammar is ASCII. Never truncate it to fit.
    _check(isinstance(value, str) and len(value) <= 127
           and re.fullmatch(r"com\.takeruf\.anDrop(?:\.[A-Za-z0-9-]+)*", value))
    return value


def _own_build_digest():
    path = sys.executable if getattr(sys, "frozen", False) else __file__
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


class _Agreement:
    """One ephemeral P-256 key pair. Client nonce always precedes server nonce."""

    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.point = self.private.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint)
        self.nonce = secrets.token_bytes(32)

    def notify(self, role):
        key = pb((1, 1), (2, self.point))
        suite = pb((1, 1), (2, self.nonce), (3, 32), (4, 2), (5, key))
        handshake = pb((1, role), (role + 1, pb((1, suite))))
        envelope = pb((1, 5), (2, 6), (8, handshake))
        return pb((1, 1), (2, envelope))

    def derive(self, message, role):
        _check(message[1] == 1)
        envelope = fields(message[2])
        _check(envelope[1] == 5 and envelope[2] == 6)
        agreement = fields(envelope[8])
        _check(agreement[1] == role)
        suite = fields(fields(agreement[role + 1])[1])
        _check(suite[1] == 1 and suite[3] == 32 and suite[4] == 2)
        other = suite[2]
        _check(isinstance(other, bytes) and len(other) == 32 and other != self.nonce)
        key = fields(suite[5])
        point = key[2]
        _check(key[1] == 1 and isinstance(point, bytes) and len(point) == 65
               and point[0] == 4 and point != self.point)
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
        shared = self.private.exchange(ec.ECDH(), public)
        info = other + self.nonce if role == 1 else self.nonce + other
        return AESGCM(HKDF(hashes.SHA256(), 32, _KEY_SALT, info).derive(shared))


class LyraChannel:
    """The caller closes KCP. Only a successful open/accept yields Express I/O."""

    def __init__(self, kcp, server, on_stage, on_diagnostic=None):
        self._kcp = kcp
        self._buf = bytearray()
        self._chunk_at = self._frame_at = 0
        # Local input positions for authenticated Express records only.
        self.received_at = self.sent_at = 0
        self._report = on_stage
        self._diagnostic = on_diagnostic
        self._service_negative = False
        self._destination = None
        self._stage = "lyra_sync"
        self._slot = 128 if server else 1
        self._full = None if server else secrets.randbelow(0x7ffffffe) + 2
        self._peer = None
        self._cipher = None
        self._nonces = set()
        self._outgoing = None
        self._incoming = None
        self._sync_medium = 256
        self._pr4_guest = False

    @classmethod
    async def open(cls, kcp, *, name="anDrop", bundle_id=None, signing_digest=None,
                   on_stage=None, device_id=None, medium=256, pr4_guest=False):
        chan = cls(kcp, False, on_stage)
        chan._sync_medium = medium
        chan._pr4_guest = pr4_guest
        if pr4_guest:
            chan._full = _GUEST_CONNECTION
        await chan._start(False, name, bundle_id, signing_digest, device_id)
        return chan

    @classmethod
    async def accept(cls, kcp, *, name="anDrop", bundle_id=None, signing_digest=None,
                     on_stage=None, device_id=None, on_diagnostic=None):
        chan = cls(kcp, True, on_stage, on_diagnostic)
        await chan._start(True, name, bundle_id, signing_digest, device_id)
        return chan

    def _mark(self, stage):
        self._stage = stage
        if self._report is not None:
            self._report(stage)

    async def _start(self, server, name, app_id, signing_digest, device_id):
        try:
            async with asyncio.timeout(15):
                self._mark("lyra_sync")
                _check(isinstance(name, str) and name.isprintable() and 0 < len(name.encode()) <= 64)
                short = device_id if device_id is not None else f"{secrets.randbelow(0xffffffff) + 1:08X}"
                _check(re.fullmatch(r"[a-fA-F0-9]{8}", short) and int(short, 16))
                device = pb((2, short.encode()), (5, _GUEST_DEVICE if self._pr4_guest else _MACBOOK),
                            (6, name.encode()))
                bundle = bundle_id(app_id)
                if self._pr4_guest:
                    # Use the local build's own digest and bundle identity.
                    _check(signing_digest is None)
                    signing_digest = await asyncio.to_thread(_own_build_digest)
                digest = None
                if signing_digest is not None:
                    _check(isinstance(signing_digest, bytes) and len(signing_digest) == 32)
                    digest = signing_digest.hex(":").upper().encode()
                identity = pb((1, _GUEST_PLATFORM if self._pr4_guest else _DARWIN),
                              (2, bundle.encode()), (3, digest), (5, _EXPRESS))
                await self._sync(server, device)
                self._mark("lyra_negotiate")
                await self._negotiate(server)
                self._mark("lyra_key_agree")
                await self._agree(server)
                self._mark("lyra_service")
                await self._service(server, identity)
                self._mark("lyra_proxy")
                await self._proxy(server)
                self._mark("lyra_channel")
        except (KeyError, TypeError, ValueError, InvalidTag, struct.error,
                plistlib.InvalidFileException) as error:
            self._cipher = None
            if server and self._diagnostic is not None:
                if isinstance(error, _HandshakeMismatch):
                    self._diagnostic(error.detail)
                elif self._stage == "lyra_negotiate":
                    self._diagnostic("lan_lyra_negotiation_invalid")
            raise LyraChannelError(self._stage, service_negative=self._service_negative) from None

    async def _write(self, kind, body):
        return await self._kcp.send(_MESH.pack((kind << 3) | 1, 4, 4 + len(body)) + body)

    async def _frame(self):
        # Any tail left by the previous frame belongs to its last KCP
        # message. A split frame inherits the earliest of all its inputs.
        first = self._chunk_at if self._buf else None
        while True:
            if len(self._buf) >= 4:
                kind, head, size = _MESH.unpack_from(self._buf)
                _check(kind & 7 == 1 and head == 4 and size > 4, "lan_lyra_frame_mismatch")
                if len(self._buf) >= size:
                    payload = bytes(self._buf[4:size])
                    del self._buf[:size]
                    self._frame_at = first
                    return kind >> 3, payload
            chunk = await self._kcp.receive()
            _check(isinstance(chunk, bytes) and 0 < len(chunk) <= 65535)
            self._chunk_at = getattr(self._kcp, "received_at", 0)
            if first is None or self._chunk_at < first:
                first = self._chunk_at
            self._buf.extend(chunk)

    async def _physical(self, kind, content, net=None):
        packet = pb((1, net), (2, kind), (kind + 2, content))
        await self._write(1, pb((2, pb((2, packet)))))

    async def _read(self, *expected):
        # A long TCP stream can legitimately have many heartbeats between
        # Express frames. Bound bursts rather than the total per file.
        second, beats = 0, 0
        while True:
            kind, raw = await self._frame()
            if kind == 1:
                frame = fields(fields(fields(raw)[2])[2])
                now = time.monotonic_ns() // 1_000_000_000
                if second != now:
                    second, beats = now, 0
                beats += 1
                _check(beats <= 64)
                if frame[2] == 4:
                    beat = fields(frame[6])
                    _check(type(beat.get(1, 0)) is int and type(beat.get(2, 0)) is int)
                    reply = pb((1, time.monotonic_ns() // 1_000_000),
                               (2, beat.get(2, 0)), (3, beat.get(1, 0)))
                    await self._physical(5, reply)
                    continue
                if frame[2] == 5:
                    continue
                raw = frame
            _check(kind in expected, "lan_lyra_frame_mismatch")
            return kind, raw

    async def _sync(self, server, device):
        if not server:
            _check(type(self._sync_medium) is int and self._sync_medium in (_WLAN, 256))
            message = pb((1, time.time_ns() // 1_000_000), (2, device),
                         (3, self._sync_medium), (5, _WLAN))
            await self._physical(1, message, self._full - 1)
        _, frame = await self._read(1)
        _check(frame[2] == (1 if server else 2))
        # K90 PhysConnSyncDeviceInfoRequestFrame and ResponseFrame both
        # serialize repeated NetworkInfo at tag 6. Older peers omit it.
        sync = fields(frame[3 if server else 4], repeated=(6,))
        medium = sync.get(3)
        _check(medium in (_WLAN, 256))
        if server:
            # Request field 5 is the medium group. Legacy WLAN used 3 alone.
            _check(sync.get(5, medium) == _WLAN and type(sync[1]) is int)
            _check(type(frame.get(1, 0)) is int)
        else:
            # Reply field 5 is a result code. Zero is normally omitted.
            _check(sync.get(5, 0) == 0)
        for info in sync.get(6, ()):
            _check_network_info(info)
        peer = fields(sync[2])
        _check(peer[5] in (1, 2, 13, 14, 15, 16, 17, 21))
        if server:
            reply = pb((1, sync[1]), (2, device), (3, _WLAN))
            await self._physical(2, reply, frame.get(1))

    def _nonce(self, nonce):
        _check(len(self._nonces) < 65536 and nonce not in self._nonces)
        self._nonces.add(nonce)

    def _seal(self, data):
        nonce = secrets.token_bytes(12)
        self._nonce(nonce)
        return nonce + self._cipher.encrypt(nonce, data, None)

    def _unseal(self, data):
        _check(isinstance(data, bytes) and len(data) > 28)
        self._nonce(data[:12])
        return self._cipher.decrypt(data[:12], data[12:], None)

    async def _write_logical(self, kind, payload):
        body = pb((1, kind), (kind + 1, payload))
        protected = self._cipher is not None
        if protected:
            body = self._seal(body)
        outer = pb((1, self._slot), (2, self._peer), (3, self._full),
                   (4, 1 if protected else None), (5, body))
        await self._write(2, pb((2, pb((1, outer)))))

    async def _logical(self, expected):
        _, wire = await self._read(2)
        outer = fields(wire)
        envelope = fields(outer[2])
        frame = fields(envelope[1])
        peer, full = frame.get(1), frame.get(3)
        _check(type(peer) is int and 0 < peer < 256 and type(full) is int and 0 < full < 1 << 32,
               "lan_lyra_slot_mismatch")
        if self._full is None:
            _check(expected == 5 and frame.get(2, 0) == 0, "lan_lyra_slot_mismatch")
            self._full = full
        else:
            _check(self._full == full and frame.get(2) == self._slot, "lan_lyra_slot_mismatch")
        if self._peer is None:
            self._peer = peer
        _check(peer == self._peer, "lan_lyra_slot_mismatch")
        protected = self._cipher is not None
        _check(frame.get(4, 0) == int(protected), "lan_lyra_frame_mismatch")
        inner = fields(self._unseal(frame[5]) if protected else frame[5])
        known_frame = (outer.keys() == {2} and envelope.keys() == {1}
                       and frame.keys() <= {1, 2, 3, 4, 5})
        # An initial request has no remote slot. Replies address our slot.
        # Keep the original mismatch even when the ordering is identifiable.
        if (self._diagnostic is not None and expected == 5 and not protected
                and frame.get(2, 0) == 0 and inner.get(1) != expected and known_frame):
            detail = _before_logical_sync(inner)
            if detail is not None:
                self._diagnostic(detail)
        _check(inner.get(1) == expected and set(inner) == {1, expected + 1}, "lan_lyra_frame_mismatch")
        body = fields(inner[expected + 1])
        if expected == 2 and protected and known_frame:
            # Diagnostic only. _service still decides whether to acknowledge.
            self._service_negative = _known_service_response(body) and body[1] != 0
        return body

    async def _negotiate(self, server):
        if server:
            request = await self._logical(5)
            destination = request.get(4, b"")
            _check(isinstance(destination, bytes))
            _check(destination, "lan_lyra_dest_missing")
            # Networking is a distinct logical destination, never a file service.
            _check(destination in _RECEIVE_SERVICES,
                   "lan_lyra_dest_networking" if destination == b"00150323" else "lan_lyra_dest_other")
            if self._diagnostic is not None:
                self._diagnostic(_RECEIVE_SERVICES[destination])
            _check(request.get(2) == _TRUST, "lan_lyra_trust_mismatch")
            self._destination = destination
        else:
            destination = _SERVICE
        sync = pb((1, 10000), (2, _TRUST), (4, destination), (5, b""))
        await self._write_logical(5, sync)
        if not server:
            reply = await self._logical(5)
            _check(reply[2] == _TRUST and reply.get(4, _SERVICE) == _SERVICE)

    async def _agree(self, server):
        agreement = _Agreement()
        if not server:
            await self._write_logical(6, agreement.notify(1))
        session = agreement.derive(await self._logical(6), 1 if server else 2)
        if server:
            await self._write_logical(6, agreement.notify(2))
        self._cipher = session

    async def _service(self, server, identity):
        if server:
            request = await self._logical(1)
            _check(self._destination is not None and request.get(2) == self._destination,
                   "lan_lyra_service_mismatch")
            _check(request.get(4) == _TRUST, "lan_lyra_trust_mismatch")
            _check(request[1] == 1 and request[6] == _WLAN)
            peer = fields(request[3])
            _check(peer[1] in (1, 2, _DARWIN) and isinstance(peer[2], bytes) and 0 < len(peer[2]) <= 128)
            _check(peer[5] == _EXPRESS)
            await self._write_logical(2, pb((1, 0), (2, identity), (3, 1)))
            ack = await self._logical(3)
            # Plain WLAN allows only success and optional opaque user data.
            # Keep field 3 (tunnel options) unsupported, including an empty message.
            _check(ack.keys() <= {1, 2} and ack.get(1, 0) == 0
                   and isinstance(ack.get(2, b""), bytes))
        else:
            request = pb((1, 1), (2, _SERVICE), (3, identity), (4, _TRUST),
                         (5, 10000), (6, _WLAN))
            await self._write_logical(1, request)
            result = await self._logical(2)
            _check(result.get(1, 0) == 0 and result.get(3, 1) == 1)
            await self._write_logical(3, pb((1, 0)))

    async def _write_sdk(self, kind, data):
        header = _SDK.pack(16, 0, kind, 16, len(data) + _SDK.size)
        return await self._write(4, bytes([self._peer]) + self._seal(header + data))

    async def _sdk(self, expected):
        kind, packet = await self._read(4, 5)
        _check(packet and packet[0] == self._slot)
        if kind == 5:
            _check(packet[1:2] == b"\x01")
        plain = self._unseal(packet[1 if kind == 4 else 2:])
        version, _, opcode, size, length = _SDK.unpack_from(plain)
        _check(version == 16 and opcode == expected and size == _SDK.size and length == len(plain))
        return plain[_SDK.size:]

    async def _proxy(self, server):
        if server:
            request = fields(await self._sdk(5))
            _check(request[1] == 1 and request[2] == self._full and request[3] == _WLAN)
            self._outgoing = request[2]
            self._incoming = secrets.randbelow(0x7fffffff) + 1
            await self._write_sdk(6, pb((1, 1), (2, self._incoming), (3, 0)))
        else:
            self._incoming = self._full
            await self._write_sdk(5, pb((1, 1), (2, self._incoming), (3, _WLAN)))
            response = fields(await self._sdk(6))
            _check(response[1] == 1 and response.get(3, 0) == 0
                   and type(response[2]) is int and 0 < response[2] < 1 << 32)
            self._outgoing = response[2]

    async def send(self, data):
        if self._stage != "lyra_channel" or not isinstance(data, bytes) or not 0 < len(data) <= MAX_PAYLOAD:
            raise LyraChannelError(self._stage)
        packet = _RTM.pack(self._outgoing, 0x82, 0x38, len(data) + 8, 0, 1)
        try:
            # Physical heartbeat writes must never move this boundary.
            self.sent_at = await self._write_sdk(1, packet + data)
        except (ValueError, struct.error):
            self._cipher = None
            self._stage = "lyra_closed"
            raise LyraChannelError("lyra_channel") from None

    async def receive(self):
        if self._stage != "lyra_channel":
            raise LyraChannelError(self._stage)
        try:
            packet = await self._sdk(1)
            channel, magic, _, length, index, count = _RTM.unpack_from(packet)
            _check(channel == self._incoming and magic == 0x82 and length == len(packet) - 4
                   and index == 0 and count == 1 and len(packet) > _RTM.size)
            self.received_at = self._frame_at
            return packet[_RTM.size:]
        except (KeyError, TypeError, ValueError, InvalidTag, struct.error):
            self._cipher = None
            self._stage = "lyra_closed"
            raise LyraChannelError("lyra_channel") from None
