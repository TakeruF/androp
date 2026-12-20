# SPDX-License-Identifier: GPL-3.0-only
"""One incoming Lyra LAN connection in public sharing mode."""
import asyncio
import hashlib
import os
import secrets
import socket
import sys
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from android_files import safe_name
from lyra_lane import Lane
from lyra_express import choice, node, number, parse, value
from network_routes import lan_socket
from lyra_control import envelope, fields, message, unpack
from lyra_session import Agreement, EVERYONE, Session, require


class Receiver(Session):
    async def logical_request(self, kind, tag):
        family, outer = unpack(await self.control.read())
        require(family == 17 and outer.get(4, 0) == int(self.cipher is not None), 'logical_header')
        if self.remote is None:
            self.remote, self.connection = outer.get(1), outer.get(3)
            require(isinstance(self.remote, int) and 1 <= self.remote <= 255 and
                    isinstance(self.connection, int) and 0 < self.connection <= 0xffffffff
                    and outer.get(2, 0) == 0, 'logical_id')
        else:
            require((outer.get(1), outer.get(2), outer.get(3)) ==
                    (self.remote, 1, self.connection), 'logical_changed')
        data = outer.get(5)
        require(isinstance(data, bytes), 'payload')
        if self.cipher:
            require(len(data) >= 28, 'ciphertext')
            data = self.cipher.decrypt(data[:12], data[12:], None)
        inner = fields(data)
        require(inner.get(1) == kind, 'request_type')
        return fields(inner.get(tag))

    async def reply(self, kind, tag, payload):
        body = message((1, kind), (tag, payload))
        header = [(1, 1), (2, self.remote), (3, self.connection)]
        if self.cipher:
            iv = secrets.token_bytes(12)
            body = iv + self.cipher.encrypt(iv, body, None)
            header.append((4, 1))
        await self.control.write(envelope(17, message(*header, (5, body))))

    async def accept_service(self, ident, name, stage):
        stage('sync')
        family, physical = unpack(await self.control.read())
        require(family == 9 and physical.get(2) == 1, 'sync_request')
        info = fields(physical.get(3))
        medium = info.get(3)
        require(medium in (128, 256), 'medium')
        device = message((2, ident.hex().upper().encode()), (5, 21), (6, name))
        reply = message((1, time.time_ns() // 1000000), (2, device), (3, medium))
        await self.control.write(envelope(9, message((1, 0x170001), (2, 2), (4, reply))))
        stage('negotiation')
        query = await self.logical_request(5, 6)
        service = query.get(4)
        require(isinstance(service, bytes) and service.endswith(b':miLyraShareTransfer')
                and len(service) <= 128, 'service')
        require(query.get(2) == EVERYONE, 'trust_mode')
        await self.reply(5, 6, message((1, 10000), (2, EVERYONE), (5, b'')))
        stage('agreement')
        auth = await self.logical_request(6, 7)
        agreement = Agreement()
        cipher = agreement.finish(auth.get(2), responder=True)
        await self.reply(6, 7, message((1, 1), (2, agreement.offer(responder=True))))
        self.cipher = cipher
        stage('service')
        request = await self.logical_request(1, 2)
        require(request.get(2) == service and request.get(4) == EVERYONE, 'service_mismatch')
        self.inline_port = fields(request.get(3)).get(10)
        identity = message((1, 2), (2, os.environ.get('ANDROP_BUNDLE_ID', 'local.androp.lyra').encode('ascii')), (6, 1))
        await self.reply(2, 3, message((2, identity), (3, 1)))
        stage('ack')
        ack = await self.logical_request(3, 4)
        require(ack.get(1, 0) == 0, 'ack_failed')
        stage('express')


async def read_block(reader, cipher, stream, pos, remaining):
    header = await reader.readexactly(10)
    length = int.from_bytes(header[6:], 'big')
    require(48 <= length <= min(4194304, remaining) + 1024, 'block_length')
    packet = await reader.readexactly(length)
    data = cipher.decrypt(packet[:12], packet[28:] + packet[12:28], None)
    end = len(data) - 2
    n = end - int.from_bytes(data[end:], 'big')
    require(0 <= n <= remaining and (n or not remaining), 'block_size')
    row = parse(data[n:end], 256)
    require(value(row, 1, 3) == stream and value(row, 2, 4) == pos.to_bytes(8, 'big')
            and value(row, 3, 3) == n, 'block_metadata')
    return data[:n]


def manifest(offer):
    entry = fields(offer.get(5), limit=1024**2)
    raw = entry.get(1)
    require(isinstance(raw, bytes) and 0 < len(raw) <= 240, 'file_name')
    name = raw.decode()
    require(name == name.strip() and not name.startswith('.') and name.isprintable()
            and name == safe_name(name), 'file_name')
    size, identity = entry.get(2, 0), entry.get(3)
    # Swift progress and macOS file offsets use signed 64-bit byte counts.
    require(isinstance(size, int) and 0 <= size <= sys.maxsize, 'invalid_size')
    require(isinstance(identity, bytes) and 0 < len(identity) <= 256, 'file_id')
    return name, size, identity, entry.get(4)


class Inbox:
    def __init__(self, session):
        self.session = session

    async def request(self, kind):
        parts = bytearray()
        limit = 1024**2
        async with asyncio.timeout(20):
            for index in range(128):
                event = await self.lane.event(2, 20)
                sequence = value(event, 0, 3)
                if not index:
                    serial = sequence
                flag = value(event, 2, 1)
                piece = value(event, 1, 5)
                require(sequence == serial and flag in (b'\0', b'\1') and piece
                        and len(parts) + len(piece) <= limit, 'multipart')
                parts.extend(piece)
                if flag == b'\0':
                    break
            else:
                require(False, 'too_many_parts')
        env = fields(bytes(parts), limit=limit)
        require(env.get(1) == kind, 'business_request')
        return fields(env.get(2, b''), limit=limit)

    async def respond(self, kind, request, result):
        serial = request.get(1, 0)
        require(isinstance(serial, int), 'serial')
        body = message((1, serial), (3, result))
        payload = message((1, kind), (2, body), (3, 1))
        await self.lane.post(choice(2, number(0, self.serial), node(5, 1, payload), node(1, 2, b'\0')))
        self.serial += 1

    async def receive(self, approve, save, stage, progress):
        sock = self.session.control.sock
        with lan_socket(sock.getsockname()[0], socket.SOCK_DGRAM) as udp:
            lane = Lane(udp)
            await lane.associate(self.session)
            self.lane = lane
            stage('associated')
            # Keep the main channel responsive while the user decides.
            heartbeat = asyncio.create_task(self.session.control.read(None))
            try:
                result = await self.transfer(sock, approve, save, stage, progress)
                await lane.drain()
                return result
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    async def transfer(self, sock, approve, save, stage, progress):
        with lan_socket(sock.getsockname()[0]) as server:
            server.listen(1)
            port = server.getsockname()[1]
            key = secrets.token_bytes(16)
            await self.lane.post(choice(1, number(0, 0), number(1, 1), number(2, 0), number(3, port),
                                   node(5, 4, key), node(1, 5, b'\1'), node(1, 6, b'\0')))
            self.serial = 1
            stage('invitation')
            offer = await self.request(1)
            name, size, identity, digest = manifest(offer)
            stage('approval')
            if not await approve(name, size):
                await self.respond(2, offer, 1)
                return False
            await self.respond(2, offer, 0)
            stage('tcp')
            async with asyncio.timeout(10):
                lane, addr = await asyncio.get_running_loop().sock_accept(server)
        try:
            require(addr[0] == sock.getpeername()[0], 'lane_address')
            reader, writer = await asyncio.open_connection(sock=lane)
        except BaseException:
            lane.close()
            raise
        try:
            stage('stream')
            row = await self.lane.event(3)
            stream = value(row, 1, 3)
            require(value(row, 5, 5) == identity and value(row, 2, 4) in
                    (size.to_bytes(8, 'big'), b'\xff'*8), 'stream_manifest')
            await self.lane.post(choice(4, number(0, self.serial), number(1, stream), number(2, 1)))
            self.serial += 1
            stage('blocks')
            pos = 0
            hasher = hashlib.sha256()
            cipher = AESGCM(key)
            while True:
                async with asyncio.timeout(15):
                    block = await read_block(reader, cipher, stream, pos, size-pos)
                if not block:
                    break
                await save(name, block, None)
                hasher.update(block)
                pos += len(block)
                progress(pos, size)
            if isinstance(digest, bytes) and len(digest) == 64:
                require(hasher.hexdigest().encode() == digest.lower(), 'digest')
            await self.lane.post(choice(5, number(0, self.serial), number(1, stream), number(2, 1)))
            self.serial += 1
            stage('finish')
            end = await self.request(7)
            require(2 not in end or end[2] == offer.get(3), 'task_id')
            stage('save')
            await save(name, None, hasher.hexdigest())
            await self.respond(8, end, 0)
            stage('complete')
            return True
        finally:
            writer.close()
