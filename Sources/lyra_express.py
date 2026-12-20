# SPDX-License-Identifier: GPL-3.0-only
"""Single-file Lyra Express sender. See TabletConnect ee07bd5 LyraExpress."""
import asyncio
import secrets
import struct
import time
from contextlib import AsyncExitStack
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from lyra_control import fields, message
from lyra_session import LOCAL, require


def node(kind, tag, data):
    return struct.pack('!HHI', kind, tag, len(data)) + data


def number(tag, value):
    return node(3, tag, struct.pack('!I', value))


def offset(tag, value):
    return node(4, tag, struct.pack('!Q', value))


def choice(branch, *values):
    inside = node(256, branch, b''.join(values))
    return node(257, 65535, struct.pack('!H', branch) + inside)


def business(serial, kind, data):
    payload = message((1, kind), (2, data))
    return choice(2, number(0, serial), node(5, 1, payload), node(1, 2, b'\0'))


def parse(data, expected):
    require(len(data) >= 18, 'short_express')
    head = struct.unpack_from('!HHIHHHI', data)
    require(head == (257, 65535, len(data)-8, expected, 256, expected, len(data)-18),
            'express_phase')
    result = {}
    pos = 18
    while pos < len(data):
        require(len(data) - pos >= 8, 'short_node')
        kind, tag, size = struct.unpack_from('!HHI', data, pos)
        pos += 8
        require(size <= len(data)-pos and tag not in result and len(result) < 64, 'invalid_node')
        result[tag] = (kind, data[pos:pos + size])
        pos += size
    return result


def value(row, tag, kind):
    actual, data = row.get(tag, (None, None))
    require(actual == kind, 'field_type')
    if kind == 3:
        require(len(data) == 4, 'integer_size')
        return int.from_bytes(data, 'big')
    return data


def chunk(cipher, position, data):
    metadata = choice(256, node(5, 0, b''), number(1, 1), offset(2, position), number(3, len(data)))
    iv = secrets.token_bytes(12)
    sealed = cipher.encrypt(iv, data + metadata + struct.pack('!H', len(metadata)), None)
    return struct.pack('!6xI', len(sealed)+12) + iv + sealed[-16:] + sealed[:-16]


class Express:
    def __init__(self, session):
        self.session = session

    async def write(self, kind, body):
        channel = struct.pack('!BBBBH10x', 16, 0, kind, 16, 16+len(body)) + body
        iv = secrets.token_bytes(12)
        sealed = iv + self.session.cipher.encrypt(iv, channel, None)
        await self.session.control.write(struct.pack('!BBHB', 33, 4, len(sealed)+5,
                                                     self.session.remote & 255) + sealed)

    async def read(self, expected, timeout=8):
        packet = await self.session.control.read(timeout)
        require(len(packet) >= 33 and packet[:2] == bytes([33, 4]), 'expected_proxy')
        data = self.session.cipher.decrypt(packet[5:17], packet[17:], None)
        require(len(data) >= 16 and data[2] == expected, 'proxy_kind')
        return data[16:]

    async def start(self):
        session = self.session
        await session.control.write(session.logical(3, 4, message((1, 0))))
        await self.write(5, message((1, 1), (2, LOCAL), (3, 128)))
        reply = fields(await self.read(6))
        self.channel = reply.get(2)
        require(reply.get(3, 0) == 0 and isinstance(self.channel, int)
                and 0 < self.channel <= 0xffffffff, 'proxy_rejected')
        hello = await self.event(1)
        key, count = value(hello, 4, 5), value(hello, 5, 1)
        port = value(hello, 3, 3)
        require(len(key) == 16 and len(count) == 1 and 1 <= count[0] <= 8
                and 1024 <= port <= 65535, 'invalid_stream')
        return AESGCM(key), count[0], port

    async def event(self, expected, timeout=8):
        body = await self.read(1, timeout)
        require(len(body) >= 12 and body[4] == 0x82 and
                struct.unpack_from('!HHH', body, 6) == (len(body)-4, 0, 1), 'rtm_header')
        return parse(body[12:], expected)

    async def post(self, data):
        await self.write(1, struct.pack('!IBBHHH', self.channel, 0x82, 0x38, len(data)+8, 0, 1) + data)

    async def receipt(self, kind, serial):
        response = fields(value(await self.event(2, 40), 1, 5))
        require(response.get(1) == kind, 'business_phase')
        result = fields(response.get(2))
        require(result.get(1) == serial and result.get(3, 0) == 0, 'not_accepted')

    async def send(self, name, data, app_id, stage, mime=b'text/plain', progress=None):
        stage('express')
        cipher, count, port = await self.start()
        sock = self.session.control.sock
        task = str(time.time_ns() // 1000000).encode()
        async with AsyncExitStack() as stack:
            lanes = []
            for _ in range(count):
                _, writer = await asyncio.wait_for(asyncio.open_connection(
                    sock.getpeername()[0], port, local_addr=(sock.getsockname()[0], 0)), 5)
                stack.callback(writer.close)
                lanes.append(writer)
            stage('invitation')
            info = message((1, name), (2, len(data)), (3, b'1'), (5, mime))
            invitation = message((1, 1), (2, b'anDrop Mac'), (3, task), (5, info),
                                 (7, b'android.intent.action.SEND'), (10, app_id.encode()))
            await self.post(business(1, 1, invitation))
            await self.receipt(2, 1)
            stage('accepted')
            await self.post(choice(3, number(0, 0), number(1, 1), offset(2, len(data)),
                                   node(5, 3, b''), node(5, 4, name), node(5, 5, b'1')))
            mode = await self.event(4)
            parallel = value(mode, 2, 3)
            require(value(mode, 1, 3) == 1 and parallel in (1, 2), 'stream_mode')
            stage('stream')
            pos = index = 0
            while True:
                block = (data[pos:pos + 262144] if isinstance(data, bytes)
                         else await asyncio.to_thread(data.read_block, pos))
                writer = lanes[index % count if parallel == 2 else 0]
                writer.write(chunk(cipher, pos, block))
                await asyncio.wait_for(writer.drain(), 10)
                if not block:
                    break
                pos += len(block)
                index += 1
                if progress:
                    progress(pos)
            done = await self.event(5)
            require(value(done, 1, 3) == 1 and value(done, 2, 3) == 1, 'stream_failed')
            stage('confirming')
            await self.post(business(2, 7, message((1, 2), (2, task))))
            await self.receipt(8, 2)
            stage('complete')
