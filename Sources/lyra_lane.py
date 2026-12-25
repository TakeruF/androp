# SPDX-License-Identifier: GPL-3.0-only
"""Lyra encrypted Express event lane. Reference: TabletConnect SdkFileLane."""
import asyncio
import secrets
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from lyra_control import Control, CONVERSATION, HEADER, PUSH, fields, message
from lyra_express import choice, node, number, parse, value
from lyra_session import require


def port_parameters(info, connection, inline):
    key, request = info.get(4), info.get(1)
    require(isinstance(key, bytes) and len(key) == 32, 'port_key_length')
    require(isinstance(request, int) and request, 'port_request_id')
    require(info.get(2, 1) == 1, 'port_version')
    if info.get(3, connection) != connection:
        # The SDK may negotiate a separate ID in the encrypted service request.
        # It must be confirmed by the independently encrypted port message.
        require(isinstance(inline, bytes) and 0 < len(inline) <= 96, 'port_session')
        announced = fields(inline)
        require(announced.get(2, 1) == 1 and announced.get(3) == info[3]
                and isinstance(info[3], int) and announced.get(1) == request
                and announced.get(4) == key, 'port_conflict')
    return key, request


class Lane(Control):
    def __init__(self, sock, *, account=False):
        super().__init__(sock)
        self.account = account

    async def associate(self, session):
        self.account = hasattr(session, 'read_sdk')
        if self.account:
            info = await session.read_sdk(2)
            require(info.keys() == {1, 2, 3, 4} and info[3] == session.full, 'port_session')
            key, request = port_parameters(info, session.full, None)
            require(request < 2**32, 'port_request_id')
        else:
            packet = await session.control.read()
            require(len(packet) >= 50 and packet[:2] == b'\x29\x04' and packet[4:6] == b'\1\1',
                    'port_packet')
            data = session.cipher.decrypt(packet[6:18], packet[18:], None)
            require(len(data) >= 16 and data[:4] == b'\x10\0\2\x10' and
                    int.from_bytes(data[4:6], 'big') == len(data), 'port_request')
            info = fields(data[16:])
            key, request = port_parameters(info, session.connection, session.inline_port)
        self.cipher = AESGCM(key)
        token = secrets.randbelow(0x3fffffff) + 1
        reply = message((1, request), (2, token), (3, self.sock.getsockname()[1]), (5, 1))
        if self.account:
            await session.write_sdk(3, reply)
        else:
            frame = struct.pack('!BBBBH10x', 16, 0, 3, 16, len(reply)+16) + reply
            iv = secrets.token_bytes(12)
            sealed = iv + session.cipher.encrypt(iv, frame, None)
            await session.control.write(struct.pack('!BBHBB', 41, 4, len(sealed)+6, session.remote, 1) + sealed)
        peer = session.control.sock.getpeername()[0]
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(6):
            while True:
                pkt, addr = await loop.sock_recvfrom(self.sock, 65535)
                if addr[0] != peer or addr[1] < 1024 or len(pkt) < HEADER.size:
                    continue
                conv, cmd, frag, _, _, seq, una, size = HEADER.unpack_from(pkt)
                if (conv, cmd, frag, seq, una) != (CONVERSATION, PUSH, 0, 0, 0) or size > 256:
                    continue
                if value(parse(pkt[HEADER.size:HEADER.size+size], 0), 0, 3) != token:
                    continue
                self.sock.connect(addr)
                await self.input(pkt)
                del self.buffer[:size]
                break
        await self.write(choice(4, number(0, token), number(1, 0xff00)))
        await self.drain()

    async def drain(self):
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(4):
            while self.unacked:
                await self.flush()
                try:
                    await self.input(await asyncio.wait_for(loop.sock_recv(self.sock, 65535), .35))
                except TimeoutError:
                    continue

    async def post(self, data, *, compact=False):
        iv = secrets.token_bytes(12)
        sealed = iv + self.cipher.encrypt(iv, choice(1, node(5, 0, data)), None)
        # Mi Clip file_transport.rs uses a four-byte envelope for one
        # authenticated event. Only the account sender emits this variant.
        if compact:
            require(self.account, 'lane_header')
            header = struct.pack('!HH', 0x8104, len(sealed)+4)
        else:
            header = struct.pack('!HHI', 0x8258, len(sealed)+8, 1)
        await self.write(header + sealed)

    async def event(self, expected, timeout=8):
        assembled = bytearray()
        index = 0
        async with asyncio.timeout(timeout):
            while True:
                packet = await self.read(timeout)
                if self.account:
                    # Only these complete header variants have a known
                    # nonce position. Do not infer it from arbitrary flags.
                    require(packet[:2] in (b'\x81\x04', b'\x82\x18', b'\x82\x58'), 'lane_header')
                    offset = 4 if packet[0] == 0x81 else 8
                    require(len(packet) > offset + 12 + 16, 'lane_header')
                else:
                    require(len(packet) >= 36 and packet[0] == 0x82, 'lane_header')
                    offset = packet[1] & 15
                    require(offset in (4, 8), 'lane_offset')
                at, count = struct.unpack_from('!HH', packet, 4) if offset == 8 else (0, 1)
                if index == 0:
                    total = count
                require(at == index and count == total and 1 <= count <= 128, 'lane_fragment')
                plain = self.cipher.decrypt(packet[offset:offset+12], packet[offset+12:], None)
                require(plain and len(assembled)+len(plain) <= 1048576, 'lane_size')
                assembled.extend(plain)
                index += 1
                if index == total:
                    break
        return parse(value(parse(bytes(assembled), 1), 0, 5), expected)
