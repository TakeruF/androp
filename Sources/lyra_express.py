# SPDX-License-Identifier: GPL-3.0-only
"""Lyra Express sender. See TabletConnect ee07bd5 LyraExpress."""
import asyncio
import secrets
import struct
import time
from contextlib import AsyncExitStack
from itertools import cycle, repeat
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from lyra_control import fields, message
from lyra_session import LOCAL, require

MAX_BATCH_FILES = 256
# Control.write allows 1100 bytes. Proxy, RTM and business headers use 108.
BUSINESS_PART_SIZE = 992
MAX_BUSINESS_PARTS = 128
_last_batch_ms = 0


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
    return business_part(serial, message((1, kind), (2, data)), False)


def business_part(serial, payload, more):
    return choice(2, number(0, serial), node(5, 1, payload), node(1, 2, bytes([more])))


def tap_source(app_id):
    """Optional tap-share fields. Same-account senders omit them, like Mi Clip."""
    if app_id is None:
        return ()
    return (7, b'android.intent.action.SEND'), (10, app_id.encode())


def batch_task():
    global _last_batch_ms
    _last_batch_ms = max(_last_batch_ms + 1, time.time_ns() // 1000000)
    return str(_last_batch_ms).encode()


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


def chunk(cipher, position, data, stream=1):
    metadata = choice(256, node(5, 0, b''), number(1, stream), offset(2, position), number(3, len(data)))
    iv = secrets.token_bytes(12)
    sealed = cipher.encrypt(iv, data + metadata + struct.pack('!H', len(metadata)), None)
    return struct.pack('!6xI', len(sealed)+12) + iv + sealed[-16:] + sealed[:-16]


class Express:
    part_size = BUSINESS_PART_SIZE

    def __init__(self, session):
        self.session = session

    @property
    def event_control(self):
        return self.session.control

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
        return await self.hello()

    async def hello(self):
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

    async def receipt(self, kind, serial, task=None, *, timeout=40):
        event = await self.event(2, timeout)
        if task is not None:
            require(value(event, 2, 1) == b'\0', 'multipart')
        response = fields(value(event, 1, 5))
        require(response.get(1) == kind, 'business_phase')
        result = fields(response.get(2))
        if task is not None:
            require(result.get(2, task) == task, 'task_id')
        require(result.get(1) == serial and result.get(3, 0) == 0, 'not_accepted')

    async def accept_single(self, task):
        await self.receipt(2, 1)

    async def finish(self, task, *, batch=False, timeout=40):
        await self.post(business(2, 7, message((1, 2), (2, task))))
        if batch:
            await self.receipt(8, 2, task, timeout=timeout)
        else:
            await self.receipt(8, 2)

    async def open_lanes(self, stack, count, port):
        sock = self.session.control.sock
        lanes = []
        for _ in range(count):
            _, writer = await asyncio.wait_for(asyncio.open_connection(
                sock.getpeername()[0], port, local_addr=(sock.getsockname()[0], 0)), 5)
            stack.callback(writer.close)
            lanes.append(writer)
        return lanes

    async def send(self, name, data, app_id, stage, mime=b'text/plain', progress=None):
        stage('express')
        cipher, count, port = await self.start()
        task = str(time.time_ns() // 1000000).encode()
        async with AsyncExitStack() as stack:
            lanes = await self.open_lanes(stack, count, port)
            stage('invitation')
            info = message((1, name), (2, len(data)), (3, b'1'), (5, mime))
            invitation = message((1, 1), (2, b'anDrop Mac'), (3, task), (5, info),
                                 *tap_source(app_id))
            await self.post(business(1, 1, invitation))
            await self.accept_single(task)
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
            await self.finish(task)
            stage('complete')

    async def post_invitation(self, payload):
        pieces = range(0, len(payload), self.part_size)
        require(0 < len(pieces) <= MAX_BUSINESS_PARTS, 'file_limit')
        control = self.event_control
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(20):
            for pos in pieces:
                # ACKs free the existing control send window without consuming a reply.
                while len(control.unacked) >= 16:
                    await control.flush()
                    try:
                        packet = await asyncio.wait_for(loop.sock_recv(control.sock, 65535), .35)
                    except TimeoutError:
                        continue
                    await control.input(packet)
                end = pos + self.part_size
                await self.post(business_part(1, payload[pos:end], end < len(payload)))

    async def send_batch(self, files, app_id, stage, progress=None):
        require(2 <= len(files) <= MAX_BATCH_FILES, 'file_limit')
        task = batch_task()
        entries = []
        for stream, file in enumerate(files, 1):
            identity = str(stream).encode()
            info = message((1, file.name), (2, file.size), (3, identity), (5, file.mime))
            entries.append((5, info))
        invitation = message((1, 1), (2, b'anDrop Mac'), (3, task), *entries,
                             *tap_source(app_id))
        payload = message((1, 1), (2, invitation))

        stage('express')
        cipher, count, port = await self.start()
        async with AsyncExitStack() as stack:
            lanes = await self.open_lanes(stack, count, port)
            stage('invitation')
            await self.post_invitation(payload)
            await self.receipt(2, 1, task)
            stage('accepted')
            done = 0
            striped = cycle(lanes)
            for stream, file in enumerate(files, 1):
                identity = str(stream).encode()
                with file.open() as source:
                    await self.post(choice(3, number(0, 0), number(1, stream), offset(2, file.size),
                                           node(5, 3, b''), node(5, 4, file.name), node(5, 5, identity)))
                    mode = await self.event(4)
                    parallel = value(mode, 2, 3)
                    require(value(mode, 1, 3) == stream and parallel in (1, 2), 'stream_mode')
                    stage('stream')
                    writers = striped if parallel == 2 else repeat(lanes[0])
                    pos = 0
                    if progress and stream == 1:
                        progress(0)
                    while pos < file.size:
                        block = await asyncio.to_thread(source.read_block, pos)
                        require(0 < len(block) <= file.size - pos, 'changed')
                        writer = next(writers)
                        writer.write(chunk(cipher, pos, block, stream))
                        await asyncio.wait_for(writer.drain(), 10)
                        pos += len(block)
                        if progress:
                            progress(done + pos)
                writer = next(writers)
                writer.write(chunk(cipher, pos, b'', stream))
                await asyncio.wait_for(writer.drain(), 10)
                result = await self.event(5)
                require(value(result, 1, 3) == stream and value(result, 2, 3) == 1, 'stream_failed')
                done += file.size
            stage('confirming')
            # Allow time for the receiver to save the batch, with a five-minute ceiling.
            receipt_timeout = min(300, 60 + done / (16 * 1024 * 1024))
            await self.finish(task, batch=True, timeout=receipt_timeout)
            stage('complete')
