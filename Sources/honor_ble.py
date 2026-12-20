# SPDX-License-Identifier: GPL-3.0-only
"""HONOR non-MTA BLE channel framing, before session encryption.

This module does no I/O. Feed a separate decoder per connection and direction.
CRC protects against transmission errors only. A decoded frame cannot establish
identity, authorize a transfer or select a lower encryption level.
"""

from dataclasses import dataclass, field


MAX_VALUE = 1 << 21
_HEADER = b'\x7f'
_PLAIN = b'\x80\x80'  # mode 0, zero bytes of parameters
_MAX_FRAME = 1 + 4 + len(_PLAIN) + 4 + MAX_VALUE + 2


def _crc_entry(x):
    for _ in range(8):
        x = (x >> 1) ^ (0xa001 if x & 1 else 0)
    return x


_CRC = tuple(map(_crc_entry, range(256)))


def _checksum(data):
    crc = 0
    for x in data:
        crc = (crc >> 8) ^ _CRC[(crc ^ x) & 255]
    return crc.to_bytes(2, 'little')


def encode_number(n):
    # Little-endian 7-bit groups. Bit 7 marks the *last* group.
    if type(n) is not int or not 0 <= n <= MAX_VALUE:
        raise ValueError('channel integer out of range')
    out = bytearray()
    while n >= 128:
        out.append(n & 127)
        n >>= 7
    out.append(n | 128)
    return bytes(out)


class _Incomplete(Exception):
    pass


def _read_number(data, offset):
    n = 0
    for shift in range(0, 28, 7):
        if offset == len(data):
            raise _Incomplete
        b = data[offset]
        offset += 1
        n |= (b & 127) << shift
        if b & 128:
            if (shift and b == 128) or n > MAX_VALUE:
                raise ValueError('invalid channel integer')
            return n, offset
    raise ValueError('unterminated channel integer')


def decode_number(data, offset=0):
    """Read a complete channel integer and the offset of the next byte."""
    if type(offset) is not int or not 0 <= offset < len(data):
        raise ValueError('missing channel integer')
    try:
        return _read_number(data, offset)
    except _Incomplete:
        raise ValueError('incomplete channel integer') from None


def encode_field(tag, value):
    return encode_number(tag) + encode_number(len(value)) + value


def decode_fields(data, *, limit=256):
    """Preserve field order and duplicate tags. Leave values opaque."""
    if len(data) > MAX_VALUE:
        raise ValueError('fields too large')
    fields = []
    offset = 0
    while offset < len(data):
        if len(fields) >= limit:
            raise ValueError('too many channel fields')
        try:
            tag, offset = _read_number(data, offset)
            size, offset = _read_number(data, offset)
        except _Incomplete:
            raise ValueError('incomplete field header') from None
        if size > len(data) - offset:
            raise ValueError('incomplete field value')
        fields.append((tag, bytes(data[offset:offset + size])))
        offset += size
    return tuple(fields)


@dataclass(frozen=True)
class Frame:
    module: int
    data: bytes = field(repr=False)

    def encode(self):
        if not self.data:
            raise ValueError('empty channel frame')
        body = _HEADER + encode_number(self.module) + _PLAIN + encode_number(len(self.data)) + self.data
        return body + _checksum(body)

    def fragments(self, capacity):
        """Split at the negotiated characteristic value size, excluding ATT overhead."""
        if type(capacity) is not int or not 1 <= capacity <= 512:
            raise ValueError('invalid GATT capacity')
        wire = self.encode()
        for pos in range(0, len(wire), capacity):
            yield wire[pos:pos + capacity]


def _read_frame(buf, offset):
    if buf[offset] != _HEADER[0]:
        raise ValueError('wrong channel marker')
    module, pos = _read_number(buf, offset + 1)
    mode, pos = _read_number(buf, pos)
    if mode != 0:
        raise ValueError('encrypted channel requires a session')
    params, pos = _read_number(buf, pos)
    if params:
        raise ValueError('unexpected channel parameters')
    size, pos = _read_number(buf, pos)
    if not size:
        raise ValueError('empty channel frame')
    end = pos + size
    if end + 2 > len(buf):
        raise _Incomplete
    if _checksum(buf[offset:end]) != buf[end:end + 2]:
        raise ValueError('channel CRC mismatch')
    return Frame(module, bytes(buf[pos:end])), end + 2


class FrameStream:
    """Reassemble BLE values. Malformed data invalidates this stream permanently."""

    def __init__(self):
        self._buf = bytearray()
        self._closed = False

    def feed(self, chunk):
        if self._closed:
            raise ValueError('closed channel')
        offset = 0
        frames = []
        try:
            if len(chunk) > 512:
                raise ValueError('oversized GATT value')
            self._buf.extend(chunk)
            while offset < len(self._buf):
                frame, offset = _read_frame(self._buf, offset)
                frames.append(frame)
        except _Incomplete:
            pass
        except ValueError:
            self._closed = True
            self._buf.clear()
            raise
        del self._buf[:offset]
        if len(self._buf) >= _MAX_FRAME:
            self._closed = True
            self._buf.clear()
            raise ValueError('excessive pending channel data')
        return frames

    def finish(self):
        self._closed = True
        if self._buf:
            self._buf.clear()
            raise ValueError('truncated channel frame')
