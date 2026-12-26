# SPDX-License-Identifier: GPL-3.0-only
"""Short, sequential Lyra control exchanges over a connected UDP socket.

Wire format reference: TabletConnect contributors (2026), revision ee07bd5,
LyraProtocol and LyraSender. No file data or long-lived connections here.
"""
import asyncio
import struct
import time

HEADER = struct.Struct('<IBBHIIII')
CONVERSATION = 0x12345678
PUSH, ACK = 81, 82
MAX_FRAME = 65535


class ProtocolError(ValueError):
    """Only fixed diagnostic codes, never peer-supplied text."""


def varint(n):
    if not 0 <= n < (1 << 64):
        raise ProtocolError('integer_range')
    result = bytearray()
    while n >= 128:
        result.append(128 | (n & 127))
        n >>= 7
    result.append(n)
    return bytes(result)


def message(*items):
    result = bytearray()
    for tag, value in items:
        if isinstance(value, int):
            result += varint(tag << 3) + varint(value)
        else:
            result += varint(tag << 3 | 2) + varint(len(value)) + value
    return bytes(result)


def fields(data, *, limit=MAX_FRAME):
    """Decode bounded control messages. Only scalar and byte fields are used."""
    if not isinstance(data, bytes) or len(data) > limit:
        raise ProtocolError('message_size')
    pos = 0

    def integer():
        nonlocal pos
        value = 0
        for shift in range(0, 64, 7):
            if pos >= len(data):
                break
            octet = data[pos]
            pos += 1
            value |= (octet & 127) << shift
            if octet < 128 and value < (1 << 64):
                return value
        raise ProtocolError('bad_varint')

    result = {}
    while pos < len(data):
        tag, wire = divmod(integer(), 8)
        if not 0 < tag < (1 << 29) or tag in result or len(result) >= 128:
            raise ProtocolError('bad_tag')
        if wire == 0:
            result[tag] = integer()
        elif wire in (1, 2, 5):
            size = integer() if wire == 2 else (8 if wire == 1 else 4)
            if size > len(data) - pos:
                raise ProtocolError('field_size')
            result[tag] = data[pos:pos + size]
            pos += size
        else:
            raise ProtocolError('wire_type')
    return result


def envelope(kind, payload):
    body = message((2, message((2 if kind == 9 else 1, payload))))
    if len(body) + 4 > MAX_FRAME:
        raise ProtocolError('frame_size')
    return struct.pack('!BBH', kind, 4, len(body) + 4) + body


def unpack(frame):
    if len(frame) < 4:
        raise ProtocolError('short_frame')
    kind, version, size = struct.unpack_from('!BBH', frame)
    if version != 4 or size != len(frame) or kind not in (9, 17):
        raise ProtocolError('frame_header')
    body = fields(fields(frame[4:]).get(2))
    return kind, fields(body.get(2 if kind == 9 else 1))


class Control:
    """KCP subset for small requests. One outstanding request at a time."""
    def __init__(self, sock):
        self.sock = sock
        self.received_packet = False
        self.heard = time.monotonic()
        self.send_next = self.recv_next = 0
        self.unacked = {}
        self.pending = {}
        self.parts = bytearray()
        self.remaining = None
        self.buffer = bytearray()
        self.writing = asyncio.Lock()  # A frame may need several segments.

    async def send(self, command, seq, stamp, data=b''):
        header = HEADER.pack(CONVERSATION, command, 0, 128, stamp, seq,
                             self.recv_next, len(data))
        await asyncio.get_running_loop().sock_sendall(self.sock, header + data)

    async def input(self, packet):
        # Even an ACK or an incomplete frame rules out a silent endpoint.
        self.received_packet = True
        self.heard = time.monotonic()
        pos = 0
        while pos < len(packet):
            if len(packet) - pos < HEADER.size:
                raise ProtocolError('short_segment')
            conv, cmd, frag, _, ts, seq, una, size = HEADER.unpack_from(packet, pos)
            pos += HEADER.size
            if conv != CONVERSATION or size > len(packet) - pos or una > self.send_next:
                raise ProtocolError('segment_header')
            data = packet[pos:pos + size]
            pos += size
            if cmd not in (ACK, PUSH) or (cmd == ACK and size):
                raise ProtocolError('segment_command')
            for sent in list(self.unacked):
                if sent < una or (cmd == ACK and seq == sent):
                    del self.unacked[sent]
            if cmd != PUSH or seq >= self.recv_next + 64:
                continue
            if not 0 < size <= 1400 or frag >= 64:
                raise ProtocolError('segment_size')
            if seq >= self.recv_next:
                self.pending.setdefault(seq, (frag, data))
            while self.recv_next in self.pending:
                left, piece = self.pending.pop(self.recv_next)
                if self.remaining is not None and left != self.remaining:
                    raise ProtocolError('fragment_order')
                self.recv_next += 1
                self.parts.extend(piece)
                self.remaining = left - 1 if left else None
                if len(self.parts) > MAX_FRAME:
                    raise ProtocolError('message_size')
                if not left:
                    self.buffer.extend(self.parts)
                    self.parts.clear()
                    if len(self.buffer) > MAX_FRAME * 2:
                        raise ProtocolError('buffer_full')
            await self.send(ACK, seq, ts)

    async def write(self, frame):
        if not 0 < len(frame) <= 1100 or len(self.unacked) >= 16:
            raise ProtocolError('request_size')
        seq = self.send_next
        self.send_next += 1
        self.unacked[seq] = (frame, 0)
        await self.flush()

    async def flush(self):
        now = time.monotonic()
        for seq, (frame, retry) in list(self.unacked.items()):
            if now >= retry:
                await self.send(PUSH, seq, int(now * 1000) & 0xffffffff, frame)
                if seq in self.unacked:  # Another task may have read its ACK.
                    self.unacked[seq] = (frame, now + 0.35)

    async def read(self, timeout=5):
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(timeout):
            while True:
                if len(self.buffer) >= 4:
                    size = int.from_bytes(self.buffer[2:4], 'big')
                    if size < 4:
                        raise ProtocolError('invalid_length')
                    if len(self.buffer) >= size:
                        reply = bytes(self.buffer[:size])
                        del self.buffer[:size]
                        if reply[0] == 9:
                            _, physical = unpack(reply)
                            if physical.get(2) == 4 and isinstance(physical.get(6), bytes):
                                async with self.writing:
                                    await self.write(envelope(9, message((2, 5), (7, physical[6]))))
                                continue
                        return reply
                await self.flush()
                try:
                    # Only poll while something may need resending. A lasting
                    # connection would otherwise wake the Mac all day.
                    packet = await asyncio.wait_for(loop.sock_recv(self.sock, 65535),
                                                    0.35 if self.unacked else None)
                except TimeoutError:
                    continue
                await self.input(packet)

    async def exchange(self, frame):
        await self.write(frame)
        return unpack(await self.read())
