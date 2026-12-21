# SPDX-License-Identifier: GPL-3.0-only
"""Everyone-mode receiver adapted from PR #4 f964409 (Receiver, Inbox, Lane).
Wire reference there: TabletConnect ee07bd5. Keep the existing anDrop session
checks, KCP ordering and file consent machinery for both transport variants.
"""
import asyncio
import secrets
import socket
import struct
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import lyra_kcp
from lyra_advertise import guest_label
from lyra_channel import (LyraChannel, _EXPRESS, _SDK, _check, _check_network_info,
                          fields, pb)
from lyra_transfer import check, frame, integer, node, number, parse_frame, value


_LIMIT = 1024**2
_FRAGMENT = struct.Struct('!HHHH')


def offer_fields(raw, *, repeated=()):
    """Only multi-part invitations can exceed a single control record."""
    if not isinstance(raw, bytes) or len(raw) <= 65535:
        return fields(raw, repeated=repeated)
    check(len(raw) <= _LIMIT)
    pos = 0

    def varint():
        nonlocal pos
        result = 0
        for shift in range(0, 64, 7):
            check(pos < len(raw))
            octet = raw[pos]
            pos += 1
            result |= (octet & 127) << shift
            if octet < 128:
                check(result < 1 << 64 and (not shift or octet))
                return result
        raise ValueError('Invalid invitation integer')

    record = {}
    while pos < len(raw):
        tag, wire = divmod(varint(), 8)
        check(0 < tag < 1 << 29 and (tag not in record or tag in repeated))
        check(tag in record or len(record) < 64)
        if wire == 0:
            item = varint()
        else:
            check(wire in (1, 2, 5))
            size = varint() if wire == 2 else (8 if wire == 1 else 4)
            check(pos + size <= len(raw))
            item = raw[pos:pos + size] if wire == 2 else None
            pos += size
        if tag in repeated:
            items = record.setdefault(tag, [])
            check(len(items) < 1024)
            items.append(item)
        else:
            record[tag] = item
    return record


class _Invitation(dict):
    def __init__(self, row):
        envelope = offer_fields(value(row, 1))
        check(envelope.get(1) == 1)
        super().__init__(offer_fields(envelope[2], repeated=(5,)))
        self.version = envelope.get(3, 0)
        self.offer_frame = row if envelope.keys() == {1, 2} else None


def _event_fields(raw):
    if len(raw) <= 65535:
        return parse_frame(raw)
    # Only the invitation payload may exceed the ordinary TLV limit.
    size = len(raw) - 47
    check(raw[:26] == struct.pack('!HHIHHHIHHI', 257, 65535, len(raw) - 8,
                                  2, 256, 2, len(raw) - 18, 3, 0, 4))
    check(raw[30:38] == struct.pack('!HHI', 5, 1, size)
          and raw[-9:-1] == struct.pack('!HHI', 1, 2, 1))
    return 2, {0: (3, raw[26:30]), 1: (5, raw[38:-9]), 2: (1, raw[-1:])}


def port_parameters(info, connection, inline):
    """Bind the separate SDK session to both protected requests when present."""
    key, request = info.get(4), info.get(1)
    check(isinstance(key, bytes) and len(key) == 32)
    check(type(request) is int and 0 < request < 1 << 32 and info.get(2, 1) == 1)
    session = info.get(3, connection)
    check(type(session) is int and 0 < session < 1 << 32)
    if inline is not None or session != connection:
        check(isinstance(inline, bytes) and 0 < len(inline) <= 96)
        other = fields(inline)
        check(other.get(1) == request and other.get(2, 1) == 1
              and other.get(3, connection) == session and other.get(4) == key)
    return key, request


class GuestReceiver(LyraChannel):
    """Use the advertised type and PR responder slot on the original KCP."""

    async def _sync(self, server, device):
        self._slot = 1
        _, physical = await self._read(1)
        check(physical[2] == 1 and type(physical.get(1, 0)) is int)
        sync = fields(physical[3], repeated=(6,))
        medium = sync.get(3)
        check(medium in (128, 256) and sync.get(5, medium) == 128 and type(sync[1]) is int)
        for info in sync.get(6, ()):
            _check_network_info(info)
        check(fields(sync[2])[5] in (1, 2, 13, 14, 15, 16, 17, 21))
        local = fields(device)
        label = guest_label(local[6].decode('utf-8')).encode('utf-8')
        identity = pb((2, local[2].upper()), (5, 21), (6, label))
        await self._physical(2, pb((1, time.time_ns() // 1000000), (2, identity),
                                   (3, medium)), 0x170001)

    async def _write_logical(self, kind, payload):
        if kind == 5:
            # _negotiate already validated and retained the exact destination.
            payload = pb((1, 10000), (2, 48), (5, b''))
        await super()._write_logical(kind, payload)

    async def _service(self, server, identity):
        request = await self._logical(1)
        _check(self._destination is not None and request.get(2) == self._destination,
               'lan_lyra_service_mismatch')
        _check(request.get(4) == 48, 'lan_lyra_trust_mismatch')
        check(request[1] == 1 and request[6] == 128)
        peer = fields(request[3])
        check(peer[1] in (1, 2, 5) and isinstance(peer[2], bytes) and 0 < len(peer[2]) <= 128)
        self.inline = peer.get(10)
        self.proxy_profile = peer.get(5) == _EXPRESS
        # The SDK also has a port-based UserInfo variant. Never use that
        # variant to open the older single-connection Express proxy.
        check(self.proxy_profile or (5 not in peer and (peer.get(6) == 1 or 10 in peer)))
        if 10 in peer:
            check(isinstance(self.inline, bytes) and 0 < len(self.inline) <= 96)
        # The host ID came from bundle_id() in the shared handshake.
        local = pb((1, 2), (2, fields(identity)[2]), (6, 1))
        await self._write_logical(2, pb((2, local), (3, 1)))
        ack = await self._logical(3)
        check(ack.keys() <= {1, 2} and ack.get(1, 0) == 0 and isinstance(ack.get(2, b''), bytes))

    async def _proxy(self, server):
        family, packet = await self._read(4, 5)
        check(packet[:1] == bytes([self._slot]) and (family == 4 or packet[1:2] == b'\1'))
        plain = self._unseal(packet[1 if family == 4 else 2:])
        version, reserved, opcode, size, length = _SDK.unpack_from(plain)
        check((version, reserved, size, length) == (16, 0, _SDK.size, len(plain)))
        request = fields(plain[size:])
        if opcode == 2:
            check(family == 5)
            self.port = port_parameters(request, self._full, self.inline)
            self.inline = None
            return
        check(opcode == 5 and self.proxy_profile and self.inline is None)
        check(request[1] == 1 and request[2] == self._full and request[3] == 128)
        self.port = None
        self._outgoing = self._full
        self._incoming = secrets.randbelow(0x7fffffff) + 1
        await self._write_sdk(6, pb((1, 1), (2, self._incoming), (3, 0)))

    async def associate(self, link, host, verify):
        if self.port is None:
            return self
        key, request = self.port
        self.port = None
        await verify()
        control = self._kcp
        control._check()
        check(control._sock.getpeername() == control._peer and control._peer[0] == host
              and control._sock.getsockname()[0] == link.address)
        sock = lyra_kcp._bound(link, socket.SOCK_DGRAM)
        media = None
        try:
            port = sock.getsockname()[1]
            check(1024 <= port <= 65535 and port != control._sock.getsockname()[1])
            token = secrets.randbelow(0x3fffffff) + 1
            reply = pb((1, request), (2, token), (3, port), (5, 1))
            header = _SDK.pack(16, 0, 3, 16, len(reply) + _SDK.size)
            async with asyncio.timeout(6):
                await self._write(5, bytes([self._peer, 1]) + self._seal(header + reply))
                packet, sender, hello = await _association(sock, host, token)
                await verify()
                control._check()
                sock.connect(sender)
                media = lyra_kcp.LyraKCP(sock)
                media._input(packet)
                check(await media.receive() == hello)
                await media.send(frame(4, integer(0, token), integer(1, 0xff00)))
                await media.drain()
            return GuestLane(media, AESGCM(key), self)
        except BaseException:
            (media if media is not None else sock).close()
            raise


async def _association(sock, host, token):
    loop = asyncio.get_running_loop()
    while True:
        packet, sender = await loop.sock_recvfrom(sock, 65535)
        if sender[0] != host or sender[1] < 1024:
            continue
        try:
            first = next(lyra_kcp._segments(packet))
            command, frag, _, _, seq, una, hello = first
            if (command, frag, seq, una) != (lyra_kcp._PUSH, 0, 0, 0) or len(hello) > 256:
                continue
            branch, row = parse_frame(hello)
            if branch == 0 and number(row, 0) == token:
                return packet, sender, hello
        except (StopIteration, ValueError):
            continue


class GuestLane(LyraChannel):
    """An independent encrypted KCP lane, with the physical connection kept alive."""

    def __init__(self, media, cipher, physical):
        super().__init__(media, True, None)
        self._media = media
        self._cipher = cipher
        self._destination = physical._destination
        self.assembling = False
        self._monitor = asyncio.create_task(self._watch(physical))

    async def _watch(self, physical):
        second, beats = 0, 0
        try:
            while True:
                kind, raw = await physical._frame()
                check(kind == 1)
                message = fields(fields(fields(raw)[2])[2])
                now = time.monotonic_ns() // 1_000_000_000
                if second != now:
                    second, beats = now, 0
                beats += 1
                check(beats <= 64 and message[2] in (4, 5))
                if message[2] == 4:
                    beat = fields(message[6])
                    check(type(beat.get(1, 0)) is int and type(beat.get(2, 0)) is int)
                    # PR #4 Control.read echoes the original heartbeat body.
                    await physical._physical(5, message[6])
        except Exception:
            self._media.close()

    def check_active(self):
        self._media._check()

    async def close(self):
        self._monitor.cancel()
        self._media.close()
        self._cipher = None
        await asyncio.gather(self._monitor, return_exceptions=True)

    async def drain(self):
        await self._media.drain()

    async def send(self, data):
        sealed = self._seal(frame(1, node(5, 0, data)))
        self.sent_at = await self._kcp.send(_FRAGMENT.pack(0x8258, len(sealed) + 8, 0, 1) + sealed)

    async def _packet(self):
        first = self._chunk_at if self._buf else None
        while True:
            if len(self._buf) >= 4:
                offset = self._buf[1] & 15
                size = int.from_bytes(self._buf[2:4], 'big')
                check(self._buf[0] == 0x82 and offset in (4, 8) and size > offset + 28)
                if len(self._buf) >= size:
                    packet = bytes(self._buf[:size])
                    del self._buf[:size]
                    index, count = struct.unpack_from('!HH', packet, 4) if offset == 8 else (0, 1)
                    return index, count, self._unseal(packet[offset:]), first
            chunk = await self._kcp.receive()
            check(isinstance(chunk, bytes) and 0 < len(chunk) <= 65535)
            self._chunk_at = self._kcp.received_at
            first = self._chunk_at if first is None else min(first, self._chunk_at)
            self._buf.extend(chunk)

    async def _event(self):
        assembled = bytearray()
        first = None
        for index in range(128):
            at, count, part, arrived = await self._packet()
            self.assembling = True
            first = arrived if first is None else min(first, arrived)
            if not index:
                total = count
            check(at == index and count == total and 1 <= count <= 128)
            check(part and len(assembled) + len(part) <= _LIMIT)
            assembled.extend(part)
            if index + 1 == total:
                break
        # Express application_data is exactly one bytes node inside choice 1.
        size = len(assembled)
        check(size > 26 and struct.unpack_from('!HHIHHHIHHI', assembled) ==
              (257, 65535, size - 8, 1, 256, 1, size - 18, 5, 0, size - 26))
        return bytes(assembled[26:]), first

    async def receive(self):
        raw = await self._message()
        self.assembling = False
        return raw

    async def invitation(self):
        async with asyncio.timeout(20):
            branch, row = _event_fields(await self.receive())
            check(branch == 2)
            return _Invitation(row)

    async def _message(self):
        parts = bytearray()
        for index in range(128):
            raw, arrived = await self._event()
            self.received_at = min(self.received_at, arrived) if index else arrived
            branch, row = _event_fields(raw)
            if branch != 2:
                check(not index)
                return raw
            if not index:
                serial = number(row, 0)
            marker, piece = number(row, 2, 1), value(row, 1)
            check(number(row, 0) == serial and marker in (0, 1)
                  and piece and len(parts) + len(piece) <= _LIMIT)
            if not index and not marker:
                return raw
            check(tuple(row) == (0, 1, 2))
            parts.extend(piece)
            if not marker:
                return frame(2, integer(0, serial), node(5, 1, bytes(parts)), node(1, 2, b'\0'))
        raise ValueError('Invalid multipart invitation')
